import unittest,tempfile
from pathlib import Path
from unittest.mock import patch
from datetime import datetime
from autopilot.core import CN
from autopilot.overlay_model import snapshot,countdown

def at(day,hour=0,minute=0):return datetime(2026,12,day,hour,minute,tzinfo=CN).timestamp()

class OverlayTests(unittest.TestCase):
    def test_live_metrics_reads_exact_pid_and_configured_soft_threshold(self):
        from autopilot.overlay import live_metrics
        from autopilot.core import atomic_json
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            atomic_json(root/'state/speed.json',{'pid':123,'at':100,'multiplier':3,'connected':True})
            atomic_json(root/'config/settings.json',{'guard':{'handle_soft':60000}})
            process=Mock();process.create_time.return_value=90;process.name.return_value='GirlsFrontLine.exe'
            process.is_running.return_value=True;process.num_handles.return_value=4567
            with patch('psutil.Process',return_value=process) as factory:
                self.assertEqual(live_metrics(root),{'speed':3,'handles':4567,'threshold':60000})
                factory.assert_called_once_with(123)
                process.create_time.return_value=101
                self.assertEqual(live_metrics(root),{'speed':None,'handles':None,'threshold':60000})

    def test_disconnected_speed_is_not_reported_as_current(self):
        from autopilot.overlay import live_metrics
        from autopilot.core import atomic_json
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            atomic_json(root/'state/speed.json',{'pid':123,'at':100,'multiplier':10,'connected':False})
            process=Mock();process.create_time.return_value=90;process.name.return_value='GirlsFrontLine.exe'
            process.is_running.return_value=True;process.num_handles.return_value=1234
            with patch('psutil.Process',return_value=process):
                self.assertIsNone(live_metrics(root)['speed'])
                process.name.return_value='other.exe'
                self.assertIsNone(live_metrics(root)['handles'])

    def test_gfl_launch_starts_primary_host_without_local_dashboard(self):
        from autopilot.overlay import launch
        with tempfile.TemporaryDirectory() as folder,patch('autopilot.overlay.getpass.getuser',return_value='GFL'),patch('autopilot.overlay.ensure_host',return_value=True) as host,patch('autopilot.overlay.spawn') as spawn:
            launch(Path(folder))
            host.assert_called_once_with(Path(folder));spawn.assert_not_called()
            self.assertTrue((Path(folder)/'state/overlay-open.json').exists())

    def test_host_helper_only_runs_dashboard_installer(self):
        from autopilot.overlay import ensure_host
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);(root/'app').mkdir();(root/'app/install_dashboard_host.ps1').write_text('# fixture')
            with patch('autopilot.overlay.subprocess.run',return_value=SimpleNamespace(returncode=0)) as run:
                self.assertTrue(ensure_host(root))
            command=run.call_args.args[0]
            self.assertIn(str(root/'app/install_dashboard_host.ps1'),command)
            self.assertTrue(command[-1].endswith('-Dashboard'))
            self.assertNotIn('worker',command)

    def test_dorm_requires_all_friends_policy_and_no_hearts(self):
        from autopilot.dorm_friends import POLICY
        state={'dormitory':{'friends_until':at(11,0,5),'friends_policy':'guarded-profile-daily-quota-v3'}}
        self.assertNotEqual(self.view(state)['rows'][1][1],'今日已完成')
        state['dormitory'].update(friends_policy=POLICY,friends_audit={'policy':POLICY,'visited':86})
        row=self.view(state)['rows'][1]
        self.assertEqual(row[1],'今日已完成')
        self.assertIn('86',row[2]);self.assertNotIn('爱心',row[2])
    def view(self,state,now=None,**kwargs):
        kwargs.setdefault('game_started',at(10))
        return snapshot(state,kwargs.pop('owner',{}),kwargs.pop('paused',{}),now or at(10,22),**kwargs)
    def test_midnight_invalidates_previous_daily_before_maintenance(self):
        state={'timers':{'train':at(11,0,5)},'dormitory':{'friends_until':at(11,0,5),'hearts_until':at(11,0,5)}}
        self.assertEqual(self.view(state)['rows'][0][1],'今日已完成')
        self.assertNotEqual(self.view(state,at(11,0,1))['rows'][0][1],'今日已完成')
        self.assertNotEqual(self.view(state,at(11,0,1))['rows'][1][1],'今日已完成')
    def test_chess_never_confuses_yesterday_quota_with_today(self):
        state={'chess':{'quota':65,'checked_at':at(10,16)}}
        self.assertEqual(self.view(state)['rows'][9][1],'剩余 65 券')
        self.assertEqual(self.view(state,at(11))['rows'][9][1],'待确认')
    def test_week_reset_never_shows_old_completion(self):
        state={'weekly':{'checked_at':at(10),'rows':{str(n):{'complete':True} for n in range(11)}}}
        self.assertEqual(self.view(state)['rows'][8][1],'11 / 11 已完成')
        self.assertEqual(self.view(state,at(14))['rows'][8][1],'待确认')
    def test_expired_countdown_does_not_claim_collected(self):
        self.assertEqual(countdown(100,200),'已到期 · 待核对')
        self.assertEqual(countdown(3800,200),'01:00:00')
    def test_stale_heartbeat_not_reported_running(self):
        self.assertFalse(self.view({},owner={'at':at(10,20)},alive=True)['running'])
        view=self.view({},owner={'at':at(10,22),'task':'gray'},alive=True)
        self.assertTrue(view['running']);self.assertEqual(view['detail'],'灰域探查')
    def test_pause_reason_and_four_fixed_echelons(self):
        view=self.view({},paused={'reason':'识别失败，已保存现场'})
        self.assertEqual(view['detail'],'识别失败，已保存现场')
        self.assertEqual([r[0].split()[0] for r in view['rows'][2:6]],['11','12','13','14'])
        self.assertFalse(any('订单' in r[0] for r in view['rows']))
    def test_pool_fallback_not_labelled_actual_recovery(self):
        view=self.view({'timers':{'pool':at(11)},'routine_checked_at':{'pool':at(10,12)}})
        self.assertEqual(view['rows'][7][1:3],('待确认',''))
    def test_gfl_only_requests_ui_and_never_spawns_own_window(self):
        from autopilot.overlay import launch,run,watch
        with tempfile.TemporaryDirectory() as folder,patch('autopilot.overlay.getpass.getuser',return_value='GFL'),patch('autopilot.overlay.spawn') as spawn,patch('tkinter.Tk') as tk:
            launch(Path(folder));run(Path(folder));watch(Path(folder))
            self.assertTrue((Path(folder)/'state/overlay-open.json').exists())
            spawn.assert_not_called();tk.assert_not_called()
    def test_primary_user_launches_only_display_watcher(self):
        from autopilot.overlay import launch
        with tempfile.TemporaryDirectory() as folder,patch('autopilot.overlay.getpass.getuser',return_value='Administrator'),patch('autopilot.overlay.spawn') as spawn:
            launch(Path(folder));spawn.assert_called_once_with(Path(folder),'overlay-watch')
    def test_duplicate_dashboard_cannot_acquire_same_lock(self):
        from autopilot.overlay import acquire
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'ui.lock';first=acquire(path)
            try:self.assertIsNone(acquire(path))
            finally:first.close()

if __name__=='__main__':unittest.main()
