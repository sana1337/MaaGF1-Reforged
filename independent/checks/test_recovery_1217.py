import tempfile
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
from types import SimpleNamespace
from autopilot.core import load_json
from autopilot.farm_profiles import prepare_134
from autopilot.runtime import task_options,Bridge,Halt
from autopilot.loop_guard import LoopGuard,retry_from_known_page
from autopilot.worker_watch import retry_marker
from autopilot.logistics import ReceiptArrived
from autopilot.logistics_sidebar import HomeLogistics

ROOT=Path(__file__).resolve().parents[1]

class Recovery1217(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory(dir=ROOT/'checks')
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        (self.root/'state').mkdir()
        self.b=Mock(root=self.root)
        self.b.progress.task='navigation'
        self.b.recorder.private=False
        self.session=SimpleNamespace(long=True,once=None,phase='running',request={'id':'134-test'})

    def profile(self):
        task=load_json(ROOT/'config/settings.json')['farm_tasks']['134']
        return prepare_134(task_options(ROOT,task)[1],False)

    def test_no_supply_until_started(self):
        graph=self.profile()
        start=graph['134战斗_开始作战']
        self.assertEqual(start['next'],['134战斗_确认开始作战'])
        self.assertIn('终止作战',str(graph[start['next'][0]]))
        retry=graph[start['on_error'][-1]]
        self.assertIn('开始作战',str(retry['all_of']))
        self.assertEqual(retry['next'],start['next'])
        self.assertEqual(retry['on_error'][-1],'134保护_开战未生效')
        self.assertNotIn('134战斗_开始作战假点击',graph['134战斗_点击2队单vv准备补给']['next'])

    def test_supply_in_flight_cannot_trigger_retreat_or_resupply(self):
        graph=self.profile()
        check=graph['134倍速适配_检测补给成功']
        self.assertGreaterEqual(check['timeout'],15000)
        self.assertEqual(check['on_error'],[])
        step=graph['134倍速适配_点击2队单VV准备撤离']
        gate=graph[check['next'][0]]
        self.assertTrue(gate['inverse'])
        self.assertIn('请求补给',gate['expected'])
        self.assertIn('终止作战',str(step['all_of']))
        self.assertNotIn('134战斗_点击补给',step['on_error'])
        retry=graph[step['on_error'][-1]]
        self.assertTrue(retry['inverse'])
        self.assertEqual(graph[retry['next'][-1]]['on_error'],[])

    def test_failed_start_and_old_cycle_exit_deployment_once(self):
        guard=LoopGuard('134',{})
        guard.record('134保护_开战未生效',{},0)
        for incident in (guard.incident,{'nodes':['134战斗_开始作战','134战斗_点击2队单vv准备补给','134战斗_开始作战假点击']}):
            self.b.template.side_effect=[False,True,True,True]
            self.b.ocr.return_value=['hit']
            self.assertTrue(retry_from_known_page(self.b,'134',incident))
            self.b.click.assert_called_once_with(65,48)
            self.b.click.reset_mock()

    def test_loop_unknown_page_vs_real_stop(self):
        for flag in (None,'pause.request','stop.request'):
            if flag:(self.root/'state'/flag).touch()
            b=Bridge.__new__(Bridge)
            b.root=self.root;b.cfg={'guard':{}};b.state={};b.speed=None
            b.progress=Mock();b.progress.loop.incident={'nodes':['134保护_开战未生效']}
            b.tasker=Mock();b.check=Mock();b.wait=Mock();b.recorder=Mock()
            b.recorder.save.return_value='test';b.diagnostic_node=Mock()
            b.fail=Mock(side_effect=lambda reason,**kw:(_ for _ in ()).throw(Halt(reason)))
            with patch('autopilot.loop_guard.retry_from_known_page',return_value=False),self.assertRaises(Halt) as err:
                b.recover_loop('134','134 逻辑循环：开战异常')
            marker=retry_marker(self.b,self.session,str(err.exception))
            if flag:
                self.assertEqual(marker,{})
                (self.root/'state'/flag).unlink()
            else:self.assertEqual(marker.get('retry_job'),'134-test')

    @patch('autopilot.logistics_sidebar.time.sleep')
    def test_popup_interrupts_drawer_read_without_blind_click(self,_):
        b=self.b;b.ocr.return_value=['hit']
        b.receipts=0
        def home():b.receipts+=1
        b.home.side_effect=home
        with patch('autopilot.logistics_sidebar.closed_arrow',side_effect=[False,True]),patch('autopilot.logistics_sidebar.open_arrow',return_value=False):
            with self.assertRaises(ReceiptArrived):HomeLogistics(b,{}).close_drawer()
        b.home.assert_called_once()
        b.click.assert_not_called()

    @patch('autopilot.logistics_sidebar.time.sleep')
    def test_unknown_overlay_never_clicks(self,_):
        b=self.b;b.ocr.return_value=[]
        b.fail.side_effect=Halt
        with patch('autopilot.logistics_sidebar.closed_arrow',return_value=False),patch('autopilot.logistics_sidebar.open_arrow',return_value=False):
            with self.assertRaises(Halt):HomeLogistics(b,{}).close_drawer()
        b.click.assert_not_called()
        b.home.assert_not_called()

    def test_user_stop_beats_auto_retry_even_if_reason_is_recoverable(self):
        reason='134 逻辑循环：开战异常；未确认安全入口，保留现场待重新识别'
        for flag in ('stop.request','pause.request'):
            path=self.root/'state'/flag
            path.touch()
            self.assertEqual(retry_marker(self.b,self.session,reason),{})
            path.unlink()
        self.session.once='retire'
        self.assertEqual(retry_marker(self.b,self.session,reason),{})

    def test_automatic_recheck_preserves_scene_and_original_task(self):
        from autopilot.worker_watch import recover
        from autopilot.core import atomic_json
        state=self.root/'state'
        reason='134 逻辑循环：开战异常；未确认安全入口，保留现场待重新识别'
        job={'id':'134-test','kind':'long','task':'134','status':'failed'}
        atomic_json(state/'job.json',job)
        atomic_json(state/'request.json',job)
        atomic_json(state/'owner.json',dict(job_id=job['id'],pid=44,task='navigation',game_pid=11,game_created=300))
        atomic_json(state/'paused.json',dict(retry_marker(self.b,self.session,reason),reason=reason,diagnostic='test'))
        atomic_json(state/'worker-recovery.json',{'attempts':[1100]})
        send=Mock()
        self.assertTrue(recover(self.root,job['id'],44,now=1200,dispatch_fn=send))
        job=send.call_args.args[1]
        self.assertTrue(job['recover_battle'])
        self.assertEqual(job['task'],'134')
        self.assertNotIn('restart_game',job)

    def test_service_reloads_on_return_and_limits_retries(self):
        from autopilot.logistics import Logistics
        lg=Logistics(self.b,[],{},Mock())
        lg._service=Mock(side_effect=[ReceiptArrived(),False])
        self.assertTrue(lg.service({}, {}, {}))
        self.assertEqual(lg._service.call_count,2)
        lg._service=Mock(side_effect=ReceiptArrived())
        self.b.fail.side_effect=Halt
        with self.assertRaises(Halt):
            lg.service({}, {}, {})
        self.assertEqual(lg._service.call_count,5)
