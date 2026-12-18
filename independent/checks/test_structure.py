"""Offline contracts for recovery, privacy, login and generated artifacts."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from autopilot import limits, log_cleanup, screens, worker_watch
from autopilot.core import atomic_json
from autopilot.failures import Code, Failure
from autopilot.runtime import Bridge, Halt
from autopilot.startup import LoginFlow, _enter_home
from autopilot.login import LoginError
from autopilot.startup_recovery import Step

ROOT=Path(__file__).resolve().parents[1]


class StructureTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(dir=ROOT/'checks')
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.state=self.root/'state'
        self.state.mkdir()
        atomic_json(self.root/'config/settings.json',{})
        self.b=Mock(root=self.root,auto_routine=None,manual_rejoin=False)
        self.b.progress.task='134'
        self.b.recorder.private=False
        self.s=SimpleNamespace(long=True,once=None,phase='running',request={'id':'A'})

    def marker(self,code,text):
        return worker_watch.retry_marker(self.b,self.s,Failure(code,text))

    def test_same_message_different_codes(self):
        for msg in ('提示语已修改','流程失败：入口','用户已请求停止'):
            self.assertEqual(self.marker(Code.PIPELINE,msg),{'retry_job':'A'})
            self.assertFalse(self.marker(Code.STOP,msg))
            self.assertFalse(self.marker(Code.PROTECTED,msg))
            self.assertTrue(self.marker(Code.UNKNOWN,msg)['recheck_scene'])
            self.assertTrue(self.marker(Code.DIALOG,msg)['recheck_dialog'])

    def test_flags_and_takeover_outrank_retry(self):
        for flag in ('stop.request','pause.request'):
            p=self.state/flag
            p.touch()
            self.assertFalse(self.marker(Code.PIPELINE,''))
            p.unlink()
        self.s.once='retire'
        self.assertFalse(self.marker(Code.HUNG,''))
        self.s.once=None
        self.b.recorder.private=True
        self.assertFalse(self.marker(Code.PIPELINE,''))

    def test_startup_does_not_retry_unknown_authentication(self):
        self.b.progress.task='startup'
        self.b.recorder.private=True
        self.assertFalse(self.marker(Code.STARTUP,''))
        self.s.request['native_recovery']=True
        self.assertFalse(self.marker(Code.PROTECTED,'启动后未识别到主菜单'))
        self.assertFalse(self.marker(Code.STALLED,''))
        self.assertEqual(self.marker(Code.STARTUP,''),{'retry_job':'A'})

    def test_routine_cannot_override_protected_action(self):
        self.b.auto_routine='orders'
        self.assertFalse(self.marker(Code.PROTECTED,''))
        self.assertFalse(self.marker(Code.BINDING,''))
        self.assertEqual(self.marker(Code.PIPELINE,'')['routine'],'orders')

    def test_bridge_records_code_for_guard(self):
        b=Bridge.__new__(Bridge)
        b.root=self.root
        b.abort=Mock()
        b.abort.is_set.return_value=False
        b.interrupt_requested=Mock(return_value=False)
        b.tasker=Mock()
        b.recorder=self.b.recorder
        b.progress=self.b.progress
        b.progress.node='sample'
        with patch('autopilot.manual.current',self.s), self.assertRaises(Halt):
            b.fail(Failure(Code.HUNG,'测试'),diagnostic='sample')
        marker=json.loads((self.state/'paused.json').read_text('utf8'))
        self.assertEqual(marker['failure_code'],'window_hung')
        self.assertEqual(marker['retry_job'],'A')
        self.assertEqual(marker['reason'],'测试')

    def test_escalation_uses_code_and_bound_owner(self):
        job=dict(id='A',task='134',kind='long',status='failed')
        atomic_json(self.state/'job.json',job)
        atomic_json(self.state/'request.json',job)
        atomic_json(self.state/'owner.json',dict(job_id='A',pid=31,game_pid=42,game_created=100))
        for code,reason,restart in [(Code.HUNG,'新提示',True),(Code.PIPELINE,'硬阈值',False)]:
            atomic_json(self.state/'worker-recovery.json',{})
            atomic_json(self.state/'paused.json',dict(diagnostic='sample',reason=reason,
                        retry_job='A',failure_code=code.value))
            dispatch=Mock()
            self.assertTrue(worker_watch.recover(self.root,'A',31,200,dispatch))
            self.assertEqual('restart_game' in dispatch.call_args.args[1],restart)

    def test_login_retry_recent_once_never_resubmit_form(self):
        flow=LoginFlow(self.b)
        with patch('autopilot.login.layout',side_effect=['recent']*3+['form']*3), \
             patch('autopilot.login.login') as login,patch('autopilot.startup.time.sleep'), \
             patch('autopilot.startup.time.monotonic',return_value=10) as clock:
            for t in (10,17,24,25,27):
                clock.return_value=t
                self.assertTrue(flow.authenticate(None))
            clock.return_value=45
            with self.assertRaises(LoginError):flow.authenticate(None)
            self.assertEqual([c.args[1] for c in login.call_args_list],['recent','recent','form'])

    def test_no_recovery_on_pending_login(self):
        self.b.screen.side_effect=['auth','loading','home']
        self.b.template.side_effect=lambda key,f:f=='home'
        self.b.ocr.return_value=[]
        with patch('autopilot.login.layout',side_effect=['form',None,None]), \
             patch('autopilot.login.login'),patch('autopilot.startup.time.sleep'), \
             patch('autopilot.startup_recovery.identify') as dialog:
            _enter_home(self.b)
        dialog.assert_not_called()
        self.b.click.assert_not_called()
        self.b.home.assert_called_once()

    def test_splash_bounded(self):
        self.b.template.return_value=False
        self.b.ocr.return_value=True
        flow=LoginFlow(self.b)
        with patch('autopilot.startup.time.sleep'),patch('autopilot.startup.time.monotonic',return_value=0) as clock:
            for i in range(5):
                clock.return_value=i*limits.SPLASH_INTERVAL
                self.assertIs(flow.splash(None),Step.RECHECK)
        self.assertEqual(self.b.click.call_count,2)

    def test_deployment_needs_all_anchors_on_same_frame(self):
        b=self.b
        for missing in ('^任务选择$','^开始作战$','134部署_部署梯队',None):
            b.ocr.side_effect=lambda pattern,roi,frame:pattern!=missing and frame=='map'
            b.template.side_effect=lambda name,frame:name!=missing and frame=='map'
            self.assertEqual(bool(screens.deployment_134(b,'map')),missing is None)
        b.screen.assert_not_called()

    def test_cleanup_excludes_active_foreign_and_runtime_files(self):
        folder=self.root/'checks/generated/native/debug'
        folder.mkdir(parents=True)
        name='maafw.bak.2026.12.11-12.00.00.000.log'
        old=folder/name
        current=folder/'maafw.log'
        other=folder/'notes.log'
        foreign=folder.parent.parent/'other/debug'/name
        foreign.parent.mkdir(parents=True)
        for p in (old,current,other,foreign):
            p.write_text('x')
            os.utime(p,(1,1))
        now=4*86400
        self.assertEqual(log_cleanup.check_artifacts(self.root,now),[old])
        log_cleanup.run(False,self.root,now)
        self.assertTrue(old.exists())
        log_cleanup.run(True,self.root,now)
        self.assertFalse(old.exists())
        self.assertTrue(all(p.exists() for p in (current,other,foreign)))
        self.assertEqual(log_cleanup.check_artifacts(self.root,now),[])

    def test_cleanup_limits_across_generated_directories(self):
        paths=[]
        for i,name in enumerate(('native','native-release')):
            p=self.root/'checks/generated'/name/'debug'/'maafw.bak.2026.12.11-12.00.00.000.log'
            p.parent.mkdir(parents=True)
            with p.open('wb') as stream:
                stream.truncate(17*1024**2)
            os.utime(p,(100+i,100+i))
            paths.append(p)
        self.assertEqual(log_cleanup.check_artifacts(self.root,200),[paths[0]])

    def test_manual_control_excludes_popup_selection(self):
        self.b.manual_rejoin=True
        self.b.state={}
        self.b.screen.side_effect=['unidentified','home']
        self.b.template.side_effect=lambda key,f:f=='home'
        self.b.ocr.return_value=[]
        with patch('autopilot.login.layout',return_value=None),patch('autopilot.startup.time.sleep'), \
             patch('autopilot.startup_recovery.identify') as identify, \
             patch('autopilot.startup_recovery.Recovery.resume',return_value=Step.UNKNOWN):
            _enter_home(self.b,True)
        identify.assert_not_called()
        self.b.click.assert_not_called()
