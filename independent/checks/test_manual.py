import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from autopilot.manual import Session
from autopilot.speed import Speed
from autopilot.worker_watch import retry_allowed
from autopilot.core import atomic_json


class ManualTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.request={'kind':'long','task':'gray','id':'test'}
        self.status=Mock()
        self.session=Session(self.root,self.request,self.status)
        self.b=Mock()
        self.session.attach(self.b)

    def test_automatic_tracks_latest_node_under_fixed_speed(self):
        speed=Speed.__new__(Speed)
        speed.lock=threading.RLock()
        speed.override=None
        speed._write=Mock()
        speed.rules={'fight':10,'ready':2}
        speed.node('fight')
        speed.select(5)
        speed.node('ready')
        speed.select(5)
        speed.select(None)
        speed.select(7)
        speed.reset()
        self.assertEqual([c.args[0] for c in speed._write.call_args_list],[10,5,2,7,1])
        self.assertIsNone(speed.override)

    def test_pausing_blocks_crash_recovery_before_input_drains(self):
        atomic_json(self.root/'state/job.json',{**self.request,'status':'running'})
        self.assertTrue(retry_allowed(self.root,'test',0))
        self.session.pause()
        self.assertFalse(retry_allowed(self.root,'test',0))
        with self.assertRaises(RuntimeError):self.session.detach(self.b,False)
        self.assertNotEqual(self.session.phase,'paused')

    def test_stop_during_pause_never_resumes_or_terminates_game(self):
        def run():
            self.session.pause()
            self.assertTrue(self.session.detach(self.b,True))
            self.b.speed.select.side_effect=lambda _:self.session.stop()
        self.session.execute(run)
        self.status.assert_called_with('stopped','手动停止')
        self.b.speed.reset.assert_called_once()
        self.b.speed.close.assert_called_once()
        self.b.game_process.terminate.assert_not_called()
        self.assertFalse(self.session.marker.exists())

    def test_resume_refuses_replaced_game_before_screen_access(self):
        self.session.original_game=self.b.game_process
        self.session.original_game.is_running.return_value=False
        self.session.phase='resuming'
        with self.assertRaises(RuntimeError):self.session.attach(self.b)
        self.b.screen.assert_not_called()
        self.assertTrue(self.session.interrupted())

    def test_no_replay_of_one_off(self):
        session=Session(self.root,{'kind':'once','task':'orders','id':'once'},self.status)
        session.phase='paused'
        session.resume()
        self.assertFalse(session.resume_requested.is_set())

    def test_fault_not_misclassified_as_manual_pause(self):
        with self.assertRaisesRegex(ValueError,'fault'):
            self.session.execute(Mock(side_effect=ValueError('fault')))
        self.status.assert_not_called()
