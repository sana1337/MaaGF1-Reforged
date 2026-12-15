import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch

import numpy as np
from autopilot.logistics import Logistics
from autopilot.logistics_sidebar import HomeLogistics, RosterUncertain
from autopilot.scheduler import Scheduler

MISSIONS=['0-2','7-1','12-2','13-4']
CAT={m:{'id':m,'duration_minutes':720} for m in MISSIONS}

def hit(text,x):
    return SimpleNamespace(text=text,box=[x,100,50,32])

def screen(ids):
    image=np.zeros((720,1280,3),dtype=np.uint8)
    image[325:389,739:775]=[0,177,255]
    for i,t in enumerate(ids):
        y=68+140*i
        image[y:y+122,157:212]=[0,177,255]
        image[y+60,200,0]=t
    return image

def recognize(pattern,region,frame,**kw):
    if not frame[68,157,2]:
        return [hit('梯队空闲中',332)]
    t=int(frame[region[1]+63,200,0])
    if t<11:return [hit(str(t),151),hit('训练中',242)]
    return [hit(str(t),151),hit('后勤支援中',245),hit(MISSIONS[t-11],242),
            hit('2/6',437),hit('04:33:10',540)]

class PartialTests(unittest.TestCase):
    def setUp(self):
        self.b=Mock(root=Path('.'),state={},receipts=0)
        self.b.ocr.side_effect=recognize
        self.b.fail.side_effect=AssertionError
        self.h=HomeLogistics(self.b,CAT)

    def test_idle_and_every_staffing_level(self):
        for ids in ([],[11],[13,14],[12,13,14],[11,12,13,14],[3,10],[2,12,14]):
            with self.subTest(ids=ids):
                self.b.screen.return_value=screen(ids)
                self.h.open_drawer((145,65,580,560))
                self.assertEqual([r['echelon'] for r in self.h.sample()],[i for i in ids if i>10])
        self.b.click.assert_not_called()

    def test_blank_or_unreadable_is_not_idle(self):
        self.b.ocr.side_effect=None
        self.b.ocr.return_value=[]
        for ids in ([],[11]):
            self.b.screen.return_value=screen(ids)
            with self.assertRaises(ValueError):self.h.sample()

    @patch('autopilot.logistics_sidebar.time.sleep')
    @patch('autopilot.logistics_sidebar.closed_arrow',side_effect=[False,True])
    def test_animation_retries_without_reopening(self,*_):
        self.h.open_drawer=Mock()
        self.b.screen.return_value=screen([12,13,14])
        self.h.sample=Mock(side_effect=[ValueError('遮罩'),[],[]])
        self.assertEqual(self.h.read(),[])
        self.h.open_drawer.assert_called_once()
        self.b.click.assert_called_once_with(760,360)

    @patch('autopilot.logistics.atomic_json')
    @patch('autopilot.logistics_sidebar.HomeLogistics.read')
    def test_fill_missing_once_even_with_stale_future_due(self,read,_):
        from autopilot.core import load_json
        root=Path(__file__).resolve().parents[1]
        cfg=load_json(root/'config/settings.json')['logistics']
        catalog=load_json(root/'config/logistics.json')['missions']
        for n in range(5):
            all_rows=[dict(echelon=i+11,mission=m,due=time.time()+500,repeats=6,completed=0)
                      for i,m in enumerate(MISSIONS)]
            rows=all_rows[4-n:]
            state={'logistics':list(all_rows),'last_logistics':{str(r['echelon']):r['mission'] for r in all_rows}}
            o=Logistics(self.b,catalog,state,Mock())
            read.side_effect=[rows,list(all_rows),list(all_rows)]
            o.enter=Mock()
            o.count=Mock(return_value=n)
            o.dispatch=Mock()
            self.assertEqual(o.service(cfg['target'],{},cfg),n<4)
            self.assertEqual([call.args[0] for call in o.dispatch.call_args_list],list(range(11,15-n)))
            self.assertEqual(o.enter.call_count,int(n<4))
            if n<4:self.assertFalse(o.service(cfg['target'],{},cfg))
            self.assertEqual(o.dispatch.call_count,4-n)

    @patch('autopilot.logistics_sidebar.HomeLogistics.read',return_value=[])
    def test_count_mismatch_does_not_commit_or_dispatch(self,_):
        state={'logistics':[dict(echelon=11,mission='0-2',due=time.time()+3600)]}
        o=Logistics(self.b,list(CAT.values()),state,Mock())
        o.enter=Mock();o.count=Mock(return_value=1);o.dispatch=Mock()
        with self.assertRaises(RosterUncertain):o.service({}, {}, {})
        self.assertEqual(len(state['logistics']),1)
        o.dispatch.assert_not_called()

    def test_defer_only_read_errors_and_preserve_stop(self):
        x=object.__new__(Scheduler)
        x.cfg={'logistics':{},'routine':{},'initial_resource_check_seconds':900,'resources':{'reserve':{}}}
        x.state={'rates':{},'mode':'advance','stock':{},'logistics':[{'due':time.time()-10}]}
        x.save=Mock();x.b=self.b
        x.routines=Mock(return_value=False)
        o=Mock()
        o.service.side_effect=RosterUncertain('未确认')
        x.prepare_farm(o,'advance',False,{})
        self.assertFalse(x.logistics_due())
        self.assertAlmostEqual(x.due_at()-time.time(),300,delta=3)
        o.service.assert_called_once()
        o.service.side_effect=RuntimeError('用户停止')
        with self.assertRaisesRegex(RuntimeError,'用户停止'):x.prepare_farm(o,'advance',True,{})

    def test_busy_reserved_team_is_not_idle(self):
        self.b.ocr.side_effect=None
        self.b.ocr.return_value=[hit('11',151),hit('训练中',245)]
        self.b.screen.return_value=screen([11])
        with self.assertRaisesRegex(ValueError,'执行其他任务'):self.h.sample()
        self.b.click.assert_not_called()

    @patch('autopilot.logistics_sidebar.HomeLogistics.read',return_value=[])
    def test_second_count_changed_or_old_dispatch_uncertain(self,read):
        for counts in ([0,1],[0,0]):
            state={'logistics':[],'dispatch_pending':{'echelon':11,'mission':'0-2'}}
            o=Logistics(self.b,list(CAT.values()),state,Mock())
            o.enter=Mock();o.count=Mock(side_effect=counts);o.dispatch=Mock()
            with self.assertRaises(RosterUncertain):o.service({}, {}, {})
            self.assertIn('dispatch_pending',state)
            o.dispatch.assert_not_called()
