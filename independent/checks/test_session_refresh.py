import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock,patch
from autopilot.core import CN
from autopilot.dorm_friends import POLICY
from autopilot.overlay_model import snapshot
from autopilot.routines import Routines

def at(day,hour=0):
    return datetime(2026,12,day,hour,tzinfo=CN).timestamp()

def state():
    return {
        'timers':{'camp':at(13,18)+3,'pool':at(13,20)+65,'train':at(14)+300},
        'pool_timer_source':'界面倒计时','pool_timer_unit':'hm',
        'dormitory':{'friends_policy':POLICY,'friends_until':at(14)+300,
                     'friends_audit':{'visited':86,'checked_at':at(13,8),'policy':POLICY}},
        'weekly':{'checked_at':at(12,9),'rows':{str(n):{'complete':True} for n in range(11)}},
        'chess':{'checked_at':at(13,8),'quota':65},
        'logistics':[{'echelon':e,'due':at(13,14),'mission':'12-2'} for e in range(11,15)],
        'logistics_checked':at(13,8),'routine_checked_at':{'camp':at(13,8),'pool':at(13,8)}
    }

class SessionTests(unittest.TestCase):
    def test_offline_and_restart_erase_every_old_live_field(self):
        s=state()
        for start in (None,at(13,10)):
            view=snapshot(s,{}, {},at(13,12),game_started=start)
            for i,row in enumerate(view['rows']):
                if i in (0,1,8):self.assertIn('已完成',row[1])
                else:self.assertEqual(row[1:3],('待确认',''))
            self.assertNotIn('12-2',str(view))
            self.assertEqual(view['logistics_checked'],'待确认')
        s['weekly']['rows']['2']['complete']=False
        self.assertEqual(snapshot(s,{}, {},at(13,12))['rows'][8][1],'待确认')
        self.assertTrue(all(r[1]=='待确认' for r in snapshot(state(),{}, {},at(14))['rows']))

    def test_session_refresh_updates_one_field_at_a_time(self):
        s=state()
        def rows():return snapshot(s,{}, {},at(13,12),game_started=at(13,10))['rows']
        s['logistics_checked']=at(13,11)
        self.assertEqual([r[1] for r in rows()[2:6]],['02:00:00']*4)
        self.assertEqual(rows()[6][1],'待确认')
        s['routine_checked_at']['camp']=at(13,11)
        self.assertEqual(rows()[6][1],'06:00:00')
        self.assertEqual(rows()[7][1],'待确认')
        s['routine_checked_at']['pool']=at(13,11)
        self.assertEqual(rows()[7][1],'08:00:00')
        s['chess']['checked_at']=at(13,11)
        self.assertEqual(rows()[9][1],'剩余 65 券')
        s['chess']['before_game']=65
        self.assertEqual(rows()[9][1],'待确认')

    @patch('autopilot.routines.time.sleep')
    def test_uncertain_pool_probe_never_delays_scheduled_action(self,sleep):
        s=state()
        cfg={'routine':{'pool':{'enabled':True,'entry':'收归_入口','check_seconds':3600}}}
        b=Mock()
        b.run.return_value.nodes=[SimpleNamespace(name='收归_已耗尽')]
        b.ocr.return_value=[]
        runner=Routines(SimpleNamespace(b=b,state=s,cfg=cfg,save=Mock(),routine_due=Mock(),root=None))
        runner.run(only='pool',inspect=True)
        self.assertEqual(s['timers']['pool'],at(13,20)+65)
        self.assertEqual(s['routine_checked_at']['pool'],0)
        self.assertEqual(snapshot(s,{}, {},at(13,12),game_started=at(13,10))['rows'][7][1],'待确认')
        b.fail.assert_not_called()

    def test_uncertain_quota_has_no_effect_on_farming_or_previous_result(self):
        from autopilot.daily_base import DailyBase
        s=state()
        b=Mock()
        b.ocr.side_effect=[[Mock()],[]]
        self.assertIsNone(DailyBase(b,s,Mock()).read_chess_quota(probe=True))
        b.fail.assert_not_called()
        self.assertEqual(s['chess'],state()['chess'])

    @patch('autopilot.routines.emit')
    @patch('autopilot.routines.Quests')
    @patch('autopilot.daily_base.DailyBase')
    def test_refresh_does_not_spend_or_repeat_completed_tasks(self,base,quests,emit):
        s=state()
        cfg={'routine':{k:{'enabled':True,'entry':k} for k in ('pool','camp','train','weekly','chess')}}
        b=Mock()
        def probe(entry,overrides,kind):
            node={'pool':'收归_有自然脉冲','camp':'营地_立即出发'}[kind]
            self.assertEqual(overrides[node],{'action':'DoNothing','next':[]})
            return SimpleNamespace(nodes=[SimpleNamespace(name=node)])
        b.run.side_effect=probe
        runner=Routines(SimpleNamespace(b=b,state=s,cfg=cfg,save=Mock(),routine_due=Mock(),root=None))
        start=at(13,10)
        with patch('autopilot.routines.time.time',return_value=at(13,12)):
            runner.refresh(start)
            self.assertEqual(b.run.call_count,2)
            self.assertEqual(s['routine_ready'],{'camp':True,'pool':True})
            self.assertEqual(s['timers'],state()['timers'])
            quests.assert_not_called()
            base.return_value.read_chess_quota.assert_called_once()
            base.return_value.play_chess_game.assert_not_called()
            s['chess']['checked_at']=at(13,12)
            s['weekly']['rows']['0']['complete']=False
            runner.refresh(start)
            self.assertEqual(b.run.call_count,2)
            base.return_value.read_chess_quota.assert_called_once()
            quests.return_value.scan.assert_called_once_with(claim=False)
