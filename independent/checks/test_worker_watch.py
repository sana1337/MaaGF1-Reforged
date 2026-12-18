import os
import tempfile
import time
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
from autopilot.core import atomic_json,load_json
from autopilot.worker_watch import recover,retry_allowed,watch
from autopilot.launcher import clear_start_flags


class WorkerCrashGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);(self.root/'state').mkdir()
        self.job={'id':'old','kind':'long','task':'134','status':'running','created_at':time.time()}
        atomic_json(self.root/'state/job.json',self.job)
        atomic_json(self.root/'state/owner.json',{'pid':123,'task':'134','node':'battle'})

    def test_native_exit_preserves_task_and_saves_evidence(self):
        calls=[]
        self.assertTrue(recover(self.root,'old',123,10000,lambda r,j:calls.append(j)))
        self.assertEqual(calls,[{'kind':'long','task':'134','native_recovery':True,'parent_id':'old','recover_battle':True}])
        self.assertTrue(Path(load_json(self.root/'state/latest-diagnostic.json')['path']).is_dir())

    def test_each_user_stop_flag_prevents_restart(self):
        for flag in ('stop.request','pause.request','paused.json'):
            with self.subTest(flag=flag):
                p=self.root/'state'/flag;p.write_text('{}')
                self.assertFalse(recover(self.root,'old',123,10000,lambda *_:self.fail('restart')))
                p.unlink()

    def test_terminal_status_and_new_job_not_replayed(self):
        for status in ('failed','completed'):
            atomic_json(self.root/'state/job.json',{**self.job,'status':status})
            self.assertFalse(retry_allowed(self.root,'old',10000))
        atomic_json(self.root/'state/job.json',{**self.job,'id':'new'})
        self.assertFalse(retry_allowed(self.root,'old',10000))

    def test_one_off_not_replayed(self):
        atomic_json(self.root/'state/job.json',{**self.job,'kind':'once','task':'orders'})
        self.assertFalse(retry_allowed(self.root,'old',10000))

    def test_third_attempt_waits_then_automatically_resumes(self):
        atomic_json(self.root/'state/worker-recovery.json',{'attempts':[9900,9950]})
        calls=[]
        with patch('autopilot.worker_watch.wait_for_retry',return_value=True) as wait:
            self.assertTrue(recover(self.root,'old',123,10000,lambda r,j:calls.append(j)))
        wait.assert_called_once_with(self.root,'old',30)
        self.assertEqual(calls[0]['task'],'134')
        self.assertNotIn('retry_at',load_json(self.root/'state/worker-recovery.json'))
        self.assertFalse((self.root/'state/paused.json').exists())

    def test_many_failures_always_retry_with_bounded_wait(self):
        from autopilot.worker_watch import RETRY_DELAYS
        calls=[]
        with patch('autopilot.worker_watch.wait_for_retry',return_value=True) as wait:
            now=10000
            for i in range(14):
                self.assertTrue(recover(self.root,'old',123,now,lambda r,j:calls.append(j)))
                now=load_json(self.root/'state/worker-recovery.json')['attempts'][-1]+5
        self.assertEqual(len(calls),14)
        self.assertEqual([c.args[2] for c in wait.call_args_list],list(RETRY_DELAYS[2:])+[300]*7)

    def test_old_job_cannot_relaunch_during_cooldown(self):
        def cancel(_):
            atomic_json(self.root/'state/request.json',{'id':'new'})
        atomic_json(self.root/'state/worker-recovery.json',{'attempts':[9900,9950]})
        with patch('autopilot.worker_watch.time.sleep',side_effect=cancel):
            self.assertFalse(recover(self.root,'old',123,10000,lambda *_:self.fail('restart')))

    def test_stop_and_pause_while_waiting(self):
        for flag in ('stop.request','pause.request'):
            path=self.root/'state'/flag
            atomic_json(self.root/'state/worker-recovery.json',{'attempts':[9900,9950]})
            with patch('autopilot.worker_watch.time.sleep',side_effect=lambda _:path.touch()):
                self.assertFalse(recover(self.root,'old',123,10000,lambda *_:self.fail('restart')))
            self.assertTrue(path.exists())
            path.unlink()

    def test_cross_mode_history_does_not_spend_another_tasks_retries(self):
        atomic_json(self.root/'state/worker-recovery.json',{'task':'advance','attempts':[9998,9999]})
        atomic_json(self.root/'state/owner.json',{'job_id':'old','pid':123,'task':'134','game_pid':10,'game_created':100})
        calls=[]
        with patch('autopilot.worker_watch.wait_for_retry') as wait:
            self.assertTrue(recover(self.root,'old',123,10000,lambda r,j:calls.append(j)))
        wait.assert_not_called()
        self.assertNotIn('restart_game',calls[0])
        history=load_json(self.root/'state/worker-recovery.json')['by_task']
        self.assertEqual(history['advance'],[9998,9999])
        self.assertEqual(history['134'],[10000])

    def test_startup_recheck_does_not_kill_unverified_game(self):
        from autopilot.worker_watch import retry_marker
        from autopilot.failures import Failure,Code
        from unittest.mock import Mock
        b=Mock(root=self.root,auto_routine=None,observing_startup=True)
        b.progress.task='startup'
        b.recorder.private=True
        session=Mock(long=True,phase='running',once=None,request=self.job)
        reason=Failure(Code.STALLED,'例行检查')
        marker=retry_marker(b,session,reason)
        self.assertTrue(marker['recheck_startup'])
        b.observing_startup=False
        self.assertFalse(retry_marker(b,session,reason))
        atomic_json(self.root/'state/paused.json',dict(marker,reason=reason,diagnostic='test'))
        atomic_json(self.root/'state/worker-recovery.json',{'attempts':[9999]})
        atomic_json(self.root/'state/owner.json',{'job_id':'old','pid':123,'task':'startup','game_pid':10,'game_created':100})
        calls=[]
        self.assertTrue(recover(self.root,'old',123,10000,lambda r,j:calls.append(j)))
        self.assertNotIn('restart_game',calls[0])
        self.assertTrue(calls[0]['recover_battle'])

    def test_expired_budget_does_not_block(self):
        atomic_json(self.root/'state/worker-recovery.json',{'attempts':[1,2]})
        self.assertTrue(recover(self.root,'old',123,10000,lambda *_:None))
        self.assertEqual(load_json(self.root/'state/worker-recovery.json')['attempts'],[10000])

    def test_pid_reuse_not_treated_as_our_worker(self):
        with patch('psutil.Process') as process,patch('autopilot.worker_watch.recover') as recovery:
            process.return_value.create_time.return_value=200
            self.assertEqual(watch(self.root,'old',123,100),0)
            recovery.assert_not_called()

    def test_real_child_exit_reaches_recovery_without_touching_game(self):
        import psutil
        child=subprocess.Popen([sys.executable,'-c','import time,os; time.sleep(.2); os._exit(7)'])
        created=psutil.Process(child.pid).create_time()
        with patch('autopilot.worker_watch.recover',return_value=True) as recovery:
            watch(self.root,'old',child.pid,created)
            recovery.assert_called_once_with(self.root,'old',child.pid)
        self.assertEqual(child.wait(),7)

    def test_stop_arriving_during_start_is_not_erased(self):
        p=self.root/'state/stop.request';p.write_text('stop')
        with self.assertRaises(RuntimeError):
            clear_start_flags(self.root,{'created_at':p.stat().st_mtime-1})
        self.assertTrue(p.exists())

    def test_explicit_fresh_start_can_clear_old_stop(self):
        p=self.root/'state/stop.request';p.write_text('stop')
        clear_start_flags(self.root,{'created_at':p.stat().st_mtime+1})
        self.assertFalse(p.exists())

    def test_automatic_restart_never_clears_stop(self):
        p=self.root/'state/stop.request';p.write_text('stop')
        with self.assertRaises(RuntimeError):
            clear_start_flags(self.root,{'created_at':p.stat().st_mtime+1,'native_recovery':True})
        self.assertTrue(p.exists())


if __name__=='__main__':unittest.main()
