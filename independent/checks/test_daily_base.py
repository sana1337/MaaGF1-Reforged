import time
import unittest
from datetime import datetime
from unittest.mock import Mock
from autopilot.daily_base import DailyBase
from autopilot.core import CN,daily_time,chess_quota,chess_quota_decreased
from autopilot.scheduler import Scheduler

class DailyBaseTests(unittest.TestCase):
    def make(self,values):
        b=Mock()
        b.cfg={'daily_start':'00:05','routine':{'chess':{'stop_quota':100,'max_games_per_check':20}}}
        b.fail.side_effect=RuntimeError
        state={'timers':{}}
        d=DailyBase(b,state,lambda:None)
        d.open_chess=Mock()
        d.read_chess_quota=Mock(side_effect=values)
        d.play_chess_game=Mock()
        return d,b,state

    def test_zero_and_exactly_100_never_start(self):
        for quota in (0,100):
            d,b,s=self.make([quota])
            d.chess()
            d.play_chess_game.assert_not_called()
            self.assertGreater(s['timers']['chess'],time.time())

    def test_resume_in_progress_checks_remaining_quota_before_new_game(self):
        d,b,s=self.make([35])
        s['chess']={'phase':'playing','before_game':135,'started_at':time.time()-120}
        b.ocr.side_effect=lambda pattern,*args: pattern=='资料|持有'
        self.assertTrue(d.resume_chess(object()))
        d.open_chess.assert_not_called()
        d.play_chess_game.assert_called_once()
        d.read_chess_quota.assert_called_once()
        self.assertNotIn('before_game',s['chess'])
        self.assertGreater(s['timers']['chess'],time.time())

    def test_resume_requires_both_saved_game_and_matching_screen(self):
        d,b,s=self.make([])
        self.assertFalse(d.resume_chess(object()))
        b.ocr.assert_not_called()
        s['chess']={'phase':'playing','before_game':135}
        b.ocr.return_value=[]
        self.assertFalse(d.resume_chess(object()))
        d.play_chess_game.assert_not_called()

    def test_rechecks_actual_quota_after_every_variable_reward(self):
        d,b,s=self.make([600,450,200,100])
        d.chess()
        self.assertEqual(d.play_chess_game.call_count,3)
        self.assertEqual(d.read_chess_quota.call_count,4)
        self.assertNotIn('before_game',s['chess'])

    def test_no_income_stops_instead_of_wasting_games(self):
        d,b,s=self.make([600,600])
        with self.assertRaises(RuntimeError): d.chess()
        self.assertEqual(d.play_chess_game.call_count,1)
        self.assertNotIn('chess',s['timers'])

    def test_old_one_game_completed_record_does_not_skip_quota_check(self):
        d,b,s=self.make([200,100])
        s['chess']={'complete_until':time.time()+86400}
        d.chess()
        d.play_chess_game.assert_called_once()

    def test_restart_after_reward_rechecks_before_another_game(self):
        d,b,s=self.make([100])
        s['chess']={'phase':'reward','before_game':200,'started_at':time.time()-60}
        d.finish_chess=Mock()
        d.chess()
        d.finish_chess.assert_called_once()
        d.play_chess_game.assert_not_called()

    def test_quota_parser_rejects_wallet_and_out_of_range(self):
        self.assertEqual(chess_quota('今日还可以通过活跃对局获取600张扭蛋券'),600)
        for value in ('117/9999','活跃对局获取701张','活跃对局获取?张'):
            with self.assertRaises(ValueError): chess_quota(value)

    def test_midnight_recovery_is_not_mistaken_for_no_reward(self):
        start=datetime(2026,12,10,23,59,tzinfo=CN).timestamp()
        end=datetime(2026,12,11,0,20,tzinfo=CN).timestamp()
        self.assertTrue(chess_quota_decreased(150,150,start,end))
        self.assertFalse(chess_quota_decreased(150,250,start,end))

    def test_daily_maintenance_waits_until_configured_time(self):
        s=object.__new__(Scheduler)
        s.cfg={'daily_start':'00:05'}
        s.state={'timers':{}}
        before=datetime(2026,12,11,0,1,tzinfo=CN).timestamp()
        after=datetime(2026,12,11,0,6,tzinfo=CN).timestamp()
        self.assertGreater(s.routine_due('train',before),before)
        self.assertLess(s.routine_due('train',after),after)
        self.assertEqual(s.routine_due('camp',before),0)
        self.assertEqual(datetime.fromtimestamp(daily_time(after,s.cfg,True),CN).day,12)

if __name__=='__main__': unittest.main()
