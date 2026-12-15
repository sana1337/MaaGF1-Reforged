import sys,unittest,tempfile
from pathlib import Path
from unittest.mock import Mock,patch
from autopilot.scheduler import Scheduler

class MaintenanceTests(unittest.TestCase):
    @patch('autopilot.interrupted.recover_previous')
    def test_closes_only_bound_game_after_safe_home_then_reconnects(self,recover):
        s=object.__new__(Scheduler);s.root=Path(tempfile.gettempdir())/'maintenance-test'
        s.cfg={};s.state={'maintenance_needed':'handles'};s.save=Mock();s.b=Mock()
        old=s.b;new=Mock();sequence=Mock()
        sequence.attach_mock(old.home,'home');sequence.attach_mock(old.close,'close')
        sequence.attach_mock(old.game_process.terminate,'terminate')
        old.game_process.is_running.return_value=True
        with patch.dict(sys.modules,{'watchdog':Mock()}),patch('autopilot.startup.check_stop'),patch('autopilot.startup.wait_game') as wait,patch('autopilot.startup.enter_home') as enter,patch('autopilot.scheduler.Bridge',return_value=new):
            s.restart_for_maintenance()
        self.assertEqual([c[0] for c in sequence.mock_calls],['home','close','terminate'])
        old.game_process.wait.assert_called_once_with(20)
        enter.assert_called_once_with(new);wait.assert_called_once()
        recover.assert_called_once_with(new)
        self.assertNotIn('maintenance_needed',s.state)
        self.assertIn('maintenance_last_completed',s.state)

if __name__=='__main__':unittest.main()
