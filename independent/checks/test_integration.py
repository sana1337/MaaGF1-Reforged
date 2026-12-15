import copy
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from autopilot.core import load_json,atomic_json
from autopilot.selection import validate_job,LONG_TASKS,SHORT_TASKS
from autopilot.launcher import file_lock,take_request,dispatch
from autopilot.scheduler import Scheduler
import runner

ROOT=Path(__file__).resolve().parents[1]

class SelectionTests(unittest.TestCase):
    def test_fixed_entries(self):
        for mode in LONG_TASKS:
            with patch('autopilot.launcher.dispatch') as launch:
                self.assertEqual(runner.main(['start-'+mode]),0)
                launch.assert_called_once_with(runner.ROOT,{'kind':'long','task':mode},wait=True)
            matches=[p for p in ROOT.glob('2-*.cmd') if ('start-'+mode) in p.read_text('utf8')]
            self.assertEqual(len(matches),1)
        with patch('sys.stderr'), self.assertRaises(SystemExit):runner.main(['start'])

    def test_short_jobs_and_long_jobs_are_distinct(self):
        for task in SHORT_TASKS:validate_job({'kind':'once','task':task})
        with self.assertRaises(ValueError):validate_job({'kind':'once','task':'gray'})
        with self.assertRaises(ValueError):validate_job({'kind':'long','task':'automatic'})

    def test_duplicate_lock_refuses_second_controller(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'checks') as d:
            p=Path(d)/'run.lock'
            with file_lock(p),self.assertRaises(RuntimeError):
                with file_lock(p):pass
            with file_lock(p):pass

    def test_stale_or_replayed_requests_cannot_launch(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'checks') as d:
            root=Path(d)
            req={'kind':'once','task':'pool','id':'abc','created_at':time.time()-190}
            atomic_json(root/'state/request.json',req)
            with self.assertRaises(RuntimeError):take_request(root)
            req['created_at']=time.time();atomic_json(root/'state/request.json',req)
            self.assertEqual(take_request(root),req)
            atomic_json(root/'state/job.json',{**req,'status':'completed'})
            with self.assertRaises(RuntimeError):take_request(root)

    def test_cross_session_launch_only_submits_explicit_job_without_preferences(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'checks') as d:
            root=Path(d)
            atomic_json(root/'config/session.json',{'game_user':'GFL'})
            with patch('autopilot.launcher.ensure_available'),patch('autopilot.launcher.current_user',return_value='administrator'),\
                 patch('win32ts.WTSEnumerateSessions',return_value=[{'SessionId':6}]),\
                 patch('win32ts.WTSQuerySessionInformation',return_value='GFL'),\
                 patch('autopilot.launcher.subprocess.run',return_value=Mock(returncode=0)) as start,\
                 patch('autopilot.overlay.launch'):
                dispatch(root,{'kind':'once','task':'dormitory'})
                with self.assertRaises(RuntimeError):dispatch(root,{'kind':'once','task':'pool'})
            self.assertEqual(start.call_count,1)
            self.assertIn('start_in_gfl.ps1',' '.join(start.call_args.args[0]))
            self.assertFalse((root/'config/preferences.json').exists())

class ExecutionTests(unittest.TestCase):
    def test_headless_gfl_entry_waits_for_worker_but_releases_launch_lock(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'checks') as d:
            root=Path(d);atomic_json(root/'config/session.json',{'game_user':'GFL'})
            process=Mock()
            def finish():
                with file_lock(root/'state/launch.lock'):pass
                return 0
            process.wait.side_effect=finish
            with patch('autopilot.launcher.ensure_available'),patch('autopilot.launcher.current_user',return_value='gfl'),\
                 patch('autopilot.launcher.subprocess.Popen',return_value=process):
                dispatch(root,{'kind':'long','task':'134'},wait=True)
            process.wait.assert_called_once()

    def scheduler(self,root):
        atomic_json(root/'config/logistics.json',load_json(ROOT/'config/logistics.json'))
        state={'mode':'gray','stock':{},'rates':{},'timers':{},'logistics':[
            {'echelon':e,'due':time.time()+9999,'mission':'0-2'} for e in (11,12,13,14)]}
        atomic_json(root/'state/state.json',state)
        s=Scheduler(root,load_json(ROOT/'config/settings.json'))
        s.cleanup_logs=Mock();s.routines=Mock(return_value=True);s.farm=Mock();s.save=Mock()
        return s

    def test_all_three_modes_survive_low_resources_and_maintenance_without_switching(self):
        # Simulate returns from routines with low stock: no old gray/advance decision survives.
        with tempfile.TemporaryDirectory(dir=ROOT/'checks') as d:
            root=Path(d)
            for mode in LONG_TASKS:
                s=self.scheduler(root);b=Mock()
                b.stock.return_value={'manpower':100,'ammo':100,'rations':100,'parts':100}
                with patch('autopilot.scheduler.Bridge',return_value=b),patch('autopilot.scheduler.Logistics'):
                    s.run(one_cycle=True,fixed_mode=mode)
                s.farm.assert_called_once_with(mode,one_round=True)
                self.assertEqual(s.state['mode'],mode)
                b.close.assert_called_once()

    def test_control_inserts_once_and_returns_to_same_mode(self):
        from autopilot.manual import Session
        with tempfile.TemporaryDirectory(dir=ROOT/'checks') as d:
            for mode in LONG_TASKS:
                s=self.scheduler(Path(d))
                b=Mock()
                b.stock.return_value={'manpower':100,'ammo':100,'rations':100,'parts':100}
                controller=Session(s.root,{'kind':'long','task':mode,'id':'demo'},Mock())
                controller.attach(b)
                events=[]
                def farm(current,one_round=False):
                    events.append(current)
                    if len(events)>1:raise StopIteration
                    self.assertTrue(controller.submit('chess'))
                s.farm=farm
                s.single=lambda task:events.append(task)
                with patch('autopilot.scheduler.Bridge',return_value=b),patch('autopilot.scheduler.Logistics'),\
                     patch('autopilot.manual.current',controller),self.assertRaises(StopIteration):
                    s.run(fixed_mode=mode)
                self.assertEqual(events,[mode,'chess',mode])
                self.assertIsNone(controller.pending)

    def test_startup_clears_interrupted_battle_before_logistics_in_all_modes(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'checks') as d:
            for mode in LONG_TASKS:
                s=self.scheduler(Path(d))
                b=Mock()
                b.stock.return_value={'manpower':100,'ammo':100,'rations':100,'parts':100}
                with patch('autopilot.scheduler.Bridge',return_value=b),patch('autopilot.scheduler.Logistics') as logistics, \
                     patch('autopilot.startup.enter_home') as home,patch('autopilot.interrupted.recover_previous') as recover:
                    events=Mock()
                    events.attach_mock(home,'home')
                    events.attach_mock(recover,'recover')
                    events.attach_mock(logistics.return_value.service,'service')
                    events.attach_mock(s.farm,'farm')
                    s.run(one_cycle=True,fixed_mode=mode,boot=True)
                self.assertEqual([call[0] for call in events.mock_calls],['home','recover','service','farm'])
                s.farm.assert_called_once_with(mode,one_round=True)

    def test_missing_fixed_mode_fails_before_game_connection(self):
        s=object.__new__(Scheduler)
        with patch('autopilot.scheduler.Bridge') as bridge,self.assertRaises(ValueError):s.run()
        bridge.assert_not_called()

    def test_once_tasks_boot_and_return_home_then_exit_without_farming(self):
        for task in SHORT_TASKS:
            s=Mock();s.state={'rates':{},'mode':'gray','timers':{}};s.cfg={}
            b=Mock();sequence=Mock()
            sequence.attach_mock(b.start_agent,'connect')
            with patch('autopilot.scheduler.Scheduler',return_value=s),patch('autopilot.runtime.Bridge',return_value=b),\
                 patch('autopilot.startup.prepare') as prepare,patch('autopilot.startup.enter_home') as enter,\
                 patch('autopilot.overlay.launch'),patch('autopilot.logistics.Logistics'),patch('autopilot.quests.Quests'):
                runner.run_job(ROOT,{'kind':'once','task':task})
            prepare.assert_called_once_with(ROOT);enter.assert_called_once_with(b)
            b.close.assert_called_once();s.run.assert_not_called();s.farm.assert_not_called()
            if task=='login':
                b.home.assert_not_called();s.routines.assert_not_called();s.save.assert_not_called()
                continue
            b.home.assert_called_once()
            if task not in ('logistics','quests'):s.routines.assert_called_once_with(only=task,force=True)

    def test_explicit_long_task_is_sent_unchanged_to_scheduler(self):
        for mode in LONG_TASKS:
            with patch('autopilot.scheduler.Scheduler') as factory,patch('autopilot.startup.prepare'),\
                 patch('autopilot.overlay.launch'),patch('autopilot.runtime.Bridge') as bridge:
                runner.run_job(ROOT,{'kind':'long','task':mode})
            factory.return_value.run.assert_called_once_with(fixed_mode=mode,boot=True)
            bridge.assert_not_called()

class CleanerTests(unittest.TestCase):
    def test_log_cleanup_cannot_touch_old_bundles_or_live_log(self):
        from autopilot.log_cleanup import run
        with tempfile.TemporaryDirectory(dir=ROOT/'checks') as d:
            root=Path(d);atomic_json(root/'config/settings.json',{})
            (root/'state/debug').mkdir(parents=True)
            current=root/'state/debug/maafw.log';current.write_text('keep')
            old=root/'state/debug/maafw.bak.1.log';old.write_text('remove')
            outside=root/'unowned.log';outside.write_text('keep')
            report=run(True,root,now=time.time()+9*86400)
            self.assertTrue(current.exists());self.assertTrue(outside.exists());self.assertFalse(old.exists())

if __name__=='__main__':unittest.main()
