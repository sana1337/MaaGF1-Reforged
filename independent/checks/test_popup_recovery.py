"""Offline regression for the December 17 post-release incidents."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,call,patch
import re,tempfile,unittest
from autopilot.blocking_dialog import DISCONNECT,EMPTY_HQ,PICKER,identify
from autopilot.daily_base import DailyBase,navigation_loading
from autopilot.farm_profiles import prepare_134
from autopilot.runtime import Halt,task_options
from autopilot.scheduler import Scheduler
from autopilot.startup import _enter_home
from autopilot.worker_watch import retry_marker,recover
from autopilot.core import atomic_json

ROOT=Path(__file__).resolve().parents[1]

class PopupRecovery(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory(dir=ROOT/'checks')
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        (self.root/'state').mkdir()
        self.b=b=Mock(root=self.root,manual_rejoin=False,state={'mode':'134'},auto_routine=None)
        def fail(reason):raise Halt(reason)
        b.fail.side_effect=fail
        b.progress.task='134'
        b.recorder.private=False
        b.template.side_effect=lambda key,f: (key,f) in (
            ('日训_返回基地','home'),('134部署_部署梯队','map'))
        pages={'offline':['已断开与服务器的链接。','关闭'],
               'hq':['我方总部必须部署小队！','关闭','开始作战'],
               'picker':['选择梯队','选择重装部队','确定','取消'],
               'map':['任务选择','开始作战'],'home':[],
               'unknown':['其他提示','关闭','开始作战'],
               'unverified':['我方总部必须部署小队！','关闭'],
               'no_button':['已断开与服务器的连接。']}
        b.ocr.side_effect=lambda p,roi,f:any(re.search(p,s) for s in pages[f])
        self.session=SimpleNamespace(long=True,once=None,phase='running',request={'id':'test-job'})
        layout=patch('autopilot.login.layout',return_value=None)
        pause=patch('autopilot.startup.time.sleep')
        layout.start()
        pause.start()
        self.addCleanup(layout.stop)
        self.addCleanup(pause.stop)

    def test_dialog_needs_exact_body_and_close(self):
        for frame in ['unknown','no_button','unverified','map']:
            self.assertIsNone(identify(self.b,frame))
        self.assertEqual(identify(self.b,'offline'),DISCONNECT)
        self.assertEqual(identify(self.b,'hq'),EMPTY_HQ)

    def test_offline_rechecks_once_and_never_double_clicks(self):
        self.b.screen.side_effect=['offline','offline','offline','home']
        _enter_home(self.b,True)
        self.b.click.assert_called_once_with(640,518)
        self.b.home.assert_called_once()
        self.b.progress.checkpoint.assert_called_once()

    def test_recovery_only_cancels_verified_stale_picker(self):
        self.assertIsNone(identify(self.b,'picker'))
        self.b.screen.side_effect=['picker','picker','home']
        _enter_home(self.b,True)
        self.b.click.assert_called_once_with(975,636)

    def test_modal_changed_no_click(self):
        self.b.screen.side_effect=['offline','unknown','home']
        _enter_home(self.b,True)
        self.b.click.assert_not_called()

    def test_empty_hq_fresh_start_returns_from_verified_map(self):
        self.b.screen.side_effect=['hq','hq','map','home']
        with patch('autopilot.interrupted.advance_predeploy',return_value=False),patch(
                'autopilot.interrupted.advance_map',return_value=False),patch(
                'autopilot.interrupted.gray_proxy_visible',return_value=False),patch(
                'autopilot.dorm_friends.visit_screen',return_value=False):
            _enter_home(self.b)
        self.assertEqual(self.b.click.call_args_list,[call(640,518),call(65,48)])
        self.b.home.assert_called_once()

    def test_hq_unrelated_task_never_dismissed(self):
        self.b.state={'mode':'gray'}
        self.b.screen.side_effect=['hq']
        with self.assertRaises(Halt):_enter_home(self.b)
        self.b.click.assert_not_called()

    def test_interrupt_wins_before_closing(self):
        for flag in ('pause.request','stop.request'):
            p=self.root/'state'/flag
            p.touch()
            self.b.screen.side_effect=['hq','hq']
            with self.assertRaises(Halt):_enter_home(self.b,True)
            self.b.click.assert_not_called()
            p.unlink()

    def test_job_reacquires_without_restart_even_after_recent_attempt(self):
        job={'id':'test-job','kind':'long','task':'134','status':'failed'}
        s=self.root/'state'
        atomic_json(s/'job.json',job)
        atomic_json(s/'request.json',job)
        atomic_json(s/'owner.json',{'job_id':'test-job','pid':44,'game_pid':77,'game_created':100,'task':'134'})
        atomic_json(s/'worker-recovery.json',{'attempts':[1100]})
        reason='134 现场中断：'+DISCONNECT
        marker=retry_marker(self.b,self.session,reason)
        self.assertTrue(marker['recheck_dialog'])
        atomic_json(s/'paused.json',dict(marker,reason=reason,diagnostic='sample'))
        send=Mock()
        self.assertTrue(recover(self.root,'test-job',44,now=1200,dispatch_fn=send))
        request=send.call_args.args[1]
        self.assertTrue(request['recover_battle'])
        self.assertNotIn('restart_game',request)
        self.session.once='retire'
        self.assertFalse(retry_marker(self.b,self.session,reason))
        self.session.once=None
        self.b.recorder.private=True
        self.assertFalse(retry_marker(self.b,self.session,reason))

    def test_interruption_not_counted_as_round(self):
        scheduler=Scheduler.__new__(Scheduler)
        scheduler.root=ROOT
        scheduler.b=self.b
        scheduler.cfg={'farm_tasks':{'134':'13-4倍速适配'}}
        for name in [DISCONNECT,EMPTY_HQ]:
            self.b.run.return_value=SimpleNamespace(nodes=[SimpleNamespace(name=name)])
            with self.assertRaisesRegex(Halt,'现场中断：'+name):
                scheduler.farm('134',one_round=True)

    def test_guards_preserve_normal_route_and_limit_reselection(self):
        graph=prepare_134(task_options(ROOT,'13-4倍速适配')[1],False)
        for name in [DISCONNECT,EMPTY_HQ]:
            self.assertEqual(graph[name]['action'],'StopTask')
        self.assertIn(DISCONNECT,graph['134战斗_执行计划']['next'])
        self.assertIn('134重置_再次作战',graph['134战斗_执行计划']['next'])
        self.assertIn(EMPTY_HQ,graph['134战斗_开始作战']['on_error'])
        self.assertIn(EMPTY_HQ,graph['134保护_重试开战']['on_error'])
        pick=graph['134部署_部署2队_点击2队']
        confirm=graph[pick['next'][0]]
        self.assertEqual([c['recognition'] for c in confirm['all_of']],['OCR','ColorMatch','OCR'])
        self.assertEqual(confirm['all_of'][1]['roi'],confirm['all_of'][0]['sub_name'])
        retry=graph[pick['on_error'][-1]]
        self.assertEqual(retry['next'],pick['next'])
        self.assertEqual(retry['on_error'],['134部署_部署2队确定',PICKER])

    def test_loading_ring_shape(self):
        import numpy as np
        image=np.zeros((720,1280,3),dtype=np.uint8)
        self.assertFalse(navigation_loading(image))
        y,x=np.ogrid[:720,:1280]
        r=(x-1220)**2+(y-608)**2
        image[(r>=45**2)&(r<=52**2)]=255
        self.assertTrue(navigation_loading(image))

    def test_navigation_waits_for_load_rechecks_before_retry(self):
        b=self.b
        b.screen.side_effect=['loading','loading','button','button','menu']
        b.template.side_effect=lambda key,f:(key,f) in [('收归_展开导航','button'),('收归_移动导航','menu')]
        with patch('autopilot.daily_base.navigation_loading',side_effect=lambda f:f=='loading'):
            DailyBase(b,{},Mock()).open_navigation()
        self.assertEqual([c.args[0] for c in b.run.call_args_list],
                         ['日训_基地战斗','收归_展开导航','收归_展开导航'])
        self.assertFalse(any(c.args[1]=='loading' for c in b.template.call_args_list))

    def test_permanent_loading_never_swipes(self):
        with patch('autopilot.daily_base.navigation_loading',return_value=True):
            with self.assertRaises(Halt):DailyBase(self.b,{},Mock()).open_chess()
        self.b.run.assert_called_once()
        self.b.click_text.assert_not_called()
