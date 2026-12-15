import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock,patch
from datetime import datetime
import numpy as np
from autopilot.core import CN
from autopilot.manual import Idle,Session
from autopilot.overlay_model import snapshot
from autopilot.fusion import confirm,stage
from autopilot.retire import count_stars,preview,candidates,warning_matches

class ControlTests(TestCase):
    def test_activity_resets_whole_five_minutes(self):
        idle=Idle()
        self.assertEqual(idle.sample(123,0),300)
        self.assertEqual(idle.sample(123,299.99),1)
        self.assertEqual(idle.sample(10,300),300)
        self.assertEqual(idle.sample(10,599.99),1)
        self.assertEqual(idle.sample(10,600),0)
        self.assertIsNone(idle.sample(None,610))
        self.assertEqual(idle.sample(10,611),300)

    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.s=Session(Path(d.name),{'kind':'long','task':'gray','id':'test'},Mock())
        self.b=Mock()
        self.s.attach(self.b)

    def test_only_one_pending_at_boundary(self):
        self.assertTrue(self.s.submit('retire'))
        self.assertFalse(self.s.submit('chess'))
        f=Mock()
        self.s.run_pending(f)
        self.s.run_pending(f)
        f.assert_called_once_with('retire')
        self.assertEqual(self.s.phase,'running')
        self.assertEqual(self.s.request['task'],'gray')

    def test_pause_cancels_queue_and_stop_wins(self):
        self.assertTrue(self.s.submit('chess'))
        self.s.pause()
        self.assertIsNone(self.s.pending)
        self.assertFalse(self.s.submit('orders'))
        self.s.stop()
        self.s.resume()
        self.assertFalse(self.s.resume_requested.is_set())

    def test_pause_is_restored_after_embedded(self):
        self.s.phase='paused'
        self.assertTrue(self.s.submit('chess'))
        self.assertTrue(self.s.resume_requested.is_set())
        self.assertFalse(self.s.submit('orders'))
        self.s.phase='running'
        self.s.finish_once()
        self.assertTrue(self.s.detach(self.b,True))
        self.assertEqual(self.s.phase,'pausing')

    def test_activity_during_reconnect_prevents_resume(self):
        self.s.phase='resuming'
        self.s.original_game=self.b.game_process
        self.s.auto_stamp=123
        self.b.template.return_value=True
        with patch('autopilot.manual.input_stamp',return_value=456),self.assertRaises(RuntimeError):
            self.s.attach(self.b)
        self.b.home.assert_not_called()
        self.assertEqual(self.s.phase,'pausing')

class DailyTests(TestCase):
    def test_sunday_and_all_weekdays(self):
        self.assertEqual([stage(datetime(2026,12,n,12,tzinfo=CN).timestamp()) for n in range(7,14)],
                         [0,1,2,0,1,2,2])

    def test_ordinary_energy_only(self):
        for n in range(1,5):
            self.assertTrue(confirm(f'是否要花费{3*n}点基础势能，来进行{n}次战役',n))
        for text in ('是否要花费3点超导势能，来进行1次战役','是否要花费6点基础势能，来进行1次战役',
                     '是否要花费3点基础势能和钻石，来进行1次战役','是否要花费3点基础势能，来进行2次战役'):
            self.assertFalse(confirm(text,1))

    def test_daily_persistence_and_midnight(self):
        s={'fusion':{'day':'2026-12-13','remaining':0}}
        now=datetime(2026,12,13,23,59,tzinfo=CN).timestamp()
        def label(t):
            return dict((k,v) for k,v,*_ in snapshot(s,{}, {},t)['rows'])['融合演习']
        self.assertEqual(label(now),'今日已完成')
        self.assertEqual(label(now+61),'待确认')
        s['fusion']['remaining']=3
        self.assertEqual(label(now),'待确认')

class RetireTests(TestCase):
    def test_only_2_3_4(self):
        for n in range(7):
            mask=np.zeros((22,84),bool)
            for i in range(n):mask[3:10,84-14*(i+1):78-14*i]=True
            self.assertEqual(count_stars(mask,14),n if n in (2,3,4) else None)
            if n==3:
                mask[1:4,34:39]=True
                self.assertIsNone(count_stars(mask,14))

    def test_warning_never_accepts_other_rarities(self):
        b=Mock()
        for stars in ([4],[5],[3,4],[],[3,3],None):
            with patch('autopilot.retire.preview',return_value=stars):
                self.assertFalse(warning_matches(b,None,3,1))
        b.ocr.assert_not_called()

    def test_blank_no_candidates(self):
        frame=np.zeros((720,1280,3),np.uint8)
        self.assertEqual(candidates(frame),[])
        self.assertEqual(preview(frame),[])
