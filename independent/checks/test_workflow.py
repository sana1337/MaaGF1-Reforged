"""Replay safety, scheduler accounting, and bounded diagnostic work."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import numpy as np
from autopilot import diagnostics
from autopilot.runtime import task_options
from autopilot.farm_profiles import PROFILES
from autopilot.scheduler import Scheduler
from autopilot.core import load_json

ROOT=Path(__file__).resolve().parents[1]


class WorkflowTests(unittest.TestCase):
    def test_134_batch_ocr_preserves_labels_and_avoids_clipped_rows(self):
        _,nodes=task_options(ROOT,'13-4倍速适配')
        tuned=PROFILES['134'](nodes,False)
        card=tuned['134重置_关闭角色展示']
        self.assertEqual(card['recognition'],'And')
        first,second=card['all_of']
        self.assertEqual([first['expected'],second['expected']],['GENERAL|RARE|EPOCHAL|SPECIAL|EXTRA|LEGENDARY','枪种'])
        loot=tuned['134重置_关闭战利品']
        self.assertEqual(loot['expected'],'获得战利品|领取奖励')
        replay=tuned['134重置_再次作战']
        self.assertEqual(replay['expected'],'再次作战')
        self.assertIs(replay['target'],True)
        for node,bounds in ((first,(790,84,1074,272)),(first,(837,423,1132,491)),(second,(37,161,272,209)),
                            (replay,(277,572,465,645)),
                            (loot,(0,150,450,300))):
            x,y,w,h=node['roi']
            left,top,right,bottom=bounds
            self.assertTrue(x<=left and y<=top and x+w>=right and y+h>=bottom)
        for node,top,bottom in ((first,19,51),(first,377,408),(second,248,268),(loot,299,327),
                                (replay,547,573),(replay,644,676)):
            _,y,_,h=node['roi']
            overlap=min(y+h,bottom)-max(y,top)
            self.assertTrue(overlap<=0 or overlap>=10)

    def test_replay_checks_anchor_before_repeating_zoom(self):
        _,nodes=task_options(ROOT,'13-4倍速适配')
        tuned=PROFILES['134'](nodes,False)
        self.assertEqual(tuned['134重置_地图待开始']['next'],['134一体_确认对齐','134一体_地图'])
        self.assertEqual(tuned['134一体_确认对齐']['threshold'],.85)
        self.assertEqual(tuned['134一体_地图']['repeat'],60)
        self.assertEqual(tuned['134部署_布置完成']['custom_action_param']['required_nodes_any'],['134战斗_执行计划'])

    def test_each_profile_has_its_own_real_boundary(self):
        config=load_json(ROOT/'config/settings.json')
        for mode,key in [('gray','自动值守_灰域边界'),('134','134部署_布置完成'),('advance','ad逃亡_计算时间')]:
            _,nodes=task_options(ROOT,config['farm_tasks'][mode])
            built=PROFILES[mode](nodes,False)
            self.assertEqual(built[key]['custom_action'],'autopilot_boundary')
            self.assertTrue(built[key]['custom_action_param']['next'])

    def scheduler(self):
        obj=object.__new__(Scheduler)
        obj.root=ROOT
        obj.cfg={'logistics':{}}
        obj.b=Mock()
        obj.state={'rates':{},'logistics':[{'due':time.time()+999} for _ in range(4)]}
        obj.routines=Mock(return_value=False)
        return obj

    def test_idle_logistics_check_does_not_read_stocks_twice(self):
        s=self.scheduler()
        service=Mock()
        service.service.return_value=False
        s.prepare_farm(service,'134',True,None)
        s.b.stock.assert_called_once()
        service.service.assert_called_once_with(s.b.stock.return_value,{},{},full=True)

    def test_new_receipt_requires_fresh_stock_even_if_no_dispatch(self):
        s=self.scheduler()
        service=Mock()
        service.service.return_value=True
        s.prepare_farm(service,'advance',True,None)
        self.assertEqual(s.b.stock.call_count,2)

    def test_logistics_due_during_chore_not_delayed_by_another_farm(self):
        s=self.scheduler()
        def work():
            s.state['logistics'][0]['due']=time.time()-1
            return True
        s.routines.side_effect=work
        service=Mock()
        service.service.return_value=False
        s.prepare_farm(service,'gray',False,{'ammo':1000})
        s.b.stock.assert_called_once()
        service.service.assert_called_once_with(s.b.stock.return_value,{},{},full=False)

    def test_recorder_retains_independent_copies_without_recompressing(self):
        with tempfile.TemporaryDirectory(dir=ROOT/'checks') as tmp:
            recorder=diagnostics.Recorder(tmp,Mock())
            frame=np.zeros((50,60,3),dtype=np.uint8)
            with patch.object(diagnostics,'png_bytes',wraps=diagnostics.png_bytes) as compress:
                for value in range(20):
                    frame[:]=value
                    recorder.frame(frame)
                recorder.private=True
                frame[:]=251
                recorder.frame(frame)
                self.assertEqual(compress.call_count,1)
                self.assertEqual([int(im[0,0,0]) for _,im in recorder.frames],list(range(8,20)))
