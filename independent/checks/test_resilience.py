"""Fault injection uses temporary state. No game, real desktop input or credentials."""
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock,patch

from autopilot import worker_watch as w, launcher, live, passive
from autopilot.core import atomic_json,load_json
from autopilot.failures import Code,Failure
from autopilot.logistics import Logistics,ReceiptArrived
from autopilot.runtime import Bridge,Halt
from autopilot.stock_reading import read_stock
from autopilot.scheduler import Scheduler


class Resilience(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.state=self.root/'state'
        self.job=dict(id='A',status='running',kind='long',task='advance',created_at=time.time())
        for name in ('job','request'):
            atomic_json(self.state/(name+'.json'),self.job)
        self.session=NS(long=True,once=None,phase='running',request=self.job)
        self.b=b=Bridge.__new__(Bridge)
        b.root=self.root
        b.progress=Mock(task='navigation',node='')
        b.abort=threading.Event()
        b.tasker=Mock()
        b.recorder=Mock(private=False)
        b.recorder.save.return_value='test'
        b.diagnostic_node=Mock()
        b.interrupt_requested=Mock(return_value=False)
        b.state={}
        b.screen=Mock()
        b.ocr=Mock(return_value=[])
        b.receipts=0
        b.auto_routine=None
        p=patch('autopilot.manual.current',self.session)
        p.start()
        self.addCleanup(p.stop)

    def marker(self):
        return load_json(self.state/'paused.json',{})

    def fault(self,fn):
        with self.assertRaises(Halt):fn()
        atomic_json(self.state/'job.json',dict(self.job,status='failed'))
        self.assertTrue(w.retry_allowed(self.root,'A',time.time()))
        self.assertTrue(self.marker()['recheck_scene'])

    def test_stock_and_receipt_all_farms(self):
        for task in w.LONG_TASKS:
            self.job['task']=task
            b=self.b
            b.abort.clear()
            b.progress.task='navigation'
            with patch('autopilot.stock_reading.time.sleep'):
                self.fault(lambda:read_stock(b))
            b.abort.clear()
            b.progress.task='logistics'
            lg=Logistics(b,[],{},Mock())
            lg._service=Mock(side_effect=ReceiptArrived())
            self.fault(lambda:lg.service({},{},{}))
            self.assertEqual(lg._service.call_count,5)

    def test_advance_duplicate_sortie_never_replays_settlement(self):
        s=Scheduler.__new__(Scheduler)
        s.cfg={'farm_tasks':{'advance':'test'}}
        s.root=self.root
        s.b=self.b
        s.b.progress.task='advance'
        s.due_at=lambda:time.time()+300
        s.b.run=Mock(return_value=NS(nodes=[NS(name='值守_已有作战')]))
        with patch('autopilot.scheduler.task_options',return_value=('test',{})),patch(
                'autopilot.scheduler.PROFILES',{'advance':lambda d,o:d}),patch(
                'autopilot.interrupted.resume_settlement') as settle:
            self.fault(lambda:s.farm('advance'))
            settle.assert_called_once()
            self.assertEqual(s.b.run.call_count,2)

    def test_init_error_never_overrides_user_or_once(self):
        w.retry_initialization(self.root,dict(self.job,kind='once'))
        self.assertFalse(self.marker())
        w.retry_initialization(self.root,self.job)
        self.assertTrue(self.marker()['recheck_startup'])
        atomic_json(self.state/'paused.json',{'manual':'A'})
        w.retry_initialization(self.root,self.job)
        self.assertEqual(self.marker(),{'manual':'A'})

    def test_failed_spawn_rolls_back_and_retries(self):
        with patch.object(launcher,'ensure_available'),patch.object(launcher,'game_user',return_value=launcher.current_user()),patch(
                'autopilot.launcher.subprocess.Popen',side_effect=OSError),self.assertRaises(OSError):
            launcher.dispatch(self.root,dict(kind='long',task='advance',native_recovery=True,parent_id='A'))
        self.assertEqual(load_json(self.state/'request.json'),self.job)
        self.assertEqual(load_json(self.state/'job.json'),self.job)
        with patch.object(w,'recover',side_effect=[OSError,RuntimeError,True]) as r,patch.object(w,'wait_for_retry',return_value=True):
            self.assertTrue(w.handoff(self.root,'A',1))
            self.assertEqual(r.call_count,3)

    def test_unaccepted_child_hands_back_to_guard(self):
        child=Mock()
        child.poll.return_value=1
        with patch.object(launcher,'ensure_available'),patch.object(launcher,'game_user',return_value=launcher.current_user()),patch(
                'autopilot.launcher.subprocess.Popen',return_value=child),self.assertRaises(RuntimeError):
            launcher.dispatch(self.root,dict(kind='long',task='advance',native_recovery=True,parent_id='A'))
        self.assertEqual(load_json(self.state/'request.json'),self.job)

    def test_manual_stop_while_dispatch_fails(self):
        def stop(*args):
            (self.state/'stop.request').touch()
            raise OSError
        with patch.object(w,'recover',side_effect=stop) as recovery:
            self.assertFalse(w.handoff(self.root,'A',1))
            recovery.assert_called_once()

    def test_replace_dead_guard(self):
        event=threading.Event()
        def spawn(*args):
            if spawn.seen:event.set()
            spawn.seen=True
            return Mock(poll=Mock(return_value=1))
        spawn.seen=False
        with patch.object(w,'GUARD_POLL',.01),patch.object(w,'launch',side_effect=spawn):
            done=w.supervise(self.root,self.job)
            try:self.assertTrue(event.wait(2))
            finally:done.set()

    def test_live_console_waits_through_cooldown(self):
        atomic_json(self.state/'job.json',dict(self.job,status='failed'))
        atomic_json(self.state/'paused.json',{'retry_job':'A'})
        hop=[]
        def advance(*args):
            hop.append(1)
            if len(hop)==65:
                atomic_json(self.state/'job.json',dict(self.job,id='B',parent_id='A',native_recovery=True,status='completed'))
            if len(hop)>70:raise AssertionError('did not exit')
        with patch.object(live.time,'sleep',side_effect=advance):
            live.follow(self.root,self.job)
        self.assertEqual(len(hop),65)

    def test_hold_requires_two_fresh_home_frames(self):
        self.b.failure=Failure(Code.HOLD,'test')
        self.b.auto_routine='orders'
        atomic_json(self.state/'paused.json',{'failure_code':Code.HOLD.value})
        with patch.object(passive,'home_frame',side_effect=[True,False,True,True]) as probe,patch.object(
                passive,'ready',return_value=True),patch.object(passive.time,'sleep'):
            passive.observe(self.b,self.session)
        self.assertEqual(probe.call_count,4)
        self.assertEqual(self.marker()['routine'],'orders')
        self.assertTrue(self.marker()['recheck_scene'])
        self.b.tasker.post_action.assert_not_called()

    def test_hold_yields_to_manual(self):
        self.b.failure=Failure(Code.HOLD,'test')
        def stop(*args):self.session.phase='pausing'
        with patch.object(passive,'home_frame',side_effect=stop):
            passive.observe(self.b,self.session)
        self.assertFalse(self.marker())

    def test_diagnostics_io_failure_does_not_discard_recovery(self):
        self.b.recorder.save.side_effect=OSError
        self.fault(lambda:self.b.fail('test'))

    def test_missing_window_requires_confirmed_process_exit(self):
        self.b.hwnd=1
        self.b.game_process=Mock()
        with patch('win32gui.IsWindow',return_value=False):
            for alive in (True,False):
                self.b.abort.clear()
                self.b.game_process.is_running.return_value=alive
                with self.assertRaises(Halt):self.b.check()
                self.assertEqual(bool(self.marker().get('retry_job')),not alive)

    def test_no_automatic_login_replay(self):
        self.b.progress.task='startup'
        self.b.observing_startup=True
        self.b.auth_pending=True
        self.b.fail('test',raise_error=False)
        self.assertEqual(self.marker()['failure_code'],Code.HOLD.value)
        self.assertNotIn('retry_job',self.marker())
