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

    def test_two_retries_per_hour_then_save_and_pause(self):
        atomic_json(self.root/'state/worker-recovery.json',{'attempts':[9900,9950]})
        self.assertFalse(recover(self.root,'old',123,10000,lambda *_:self.fail('restart')))
        self.assertEqual(load_json(self.root/'state/job.json')['status'],'failed')
        self.assertTrue((self.root/'state/paused.json').exists())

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
