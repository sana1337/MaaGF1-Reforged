import time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from autopilot.logistics_sidebar import parse_row,HomeLogistics
from autopilot.logistics import Logistics

def hit(text,x):return SimpleNamespace(text=text,box=[x,100,80,30])
CATALOG={'0-2':{'id':'0-2','duration_minutes':180}}

class SidebarTests(unittest.TestCase):
    def test_scroll_occupied_teams_and_skipped_anchor_positions(self):
        import numpy as np
        from autopilot.logistics_sidebar import drawer_rows
        missions=['0-2','7-1','12-2','13-4']
        catalog={m:{'duration_minutes':720} for m in missions}
        def make(first,offset,count):
            frame=np.zeros((720,1280,3),dtype=np.uint8)
            frame[325:389,739:775]=[0,177,255]
            for i in range(count):
                y=offset+i*140
                frame[y:y+122,157:212]=[0,177,255]
                frame[y+60,200,0]=first+i
            return frame
        def recognize(pattern,roi,frame):
            t=int(frame[roi[1]+63,200,0])
            if t<=10:
                return [hit(str(t),151),hit(['训练中','待命','作战中','临时占用'][t%4],245)]
            return [hit(str(t),151),hit('后勤支援中',245),hit(missions[t-11],242),
                    hit('2/6',437),hit('04:33:10',540)]
        b=Mock();b.ocr.side_effect=recognize;b.state={}
        h=HomeLogistics(b,catalog)
        pages=[make(1,68,5),make(4,71,4),make(7,82,4),make(10,32,5)]
        self.assertEqual(drawer_rows(pages[-1]),[29,169,309,449,589])
        b.screen.side_effect=pages
        self.assertEqual([r['echelon'] for r in h.sample()],[11,12,13,14])
        self.assertEqual(b.swipe.call_count,3)
        b.screen.side_effect=[make(8,68,5),make(11,64,4)]
        self.assertEqual([r['mission'] for r in h.sample()],missions)
        b.screen.side_effect=[make(8,68,5)]*15
        with self.assertRaises(ValueError):h.sample()
        b.click.assert_not_called()

    @patch('autopilot.logistics_sidebar.time.sleep')
    @patch('autopilot.logistics_sidebar.closed_arrow',return_value=False)
    def test_open_battle_drawer_falls_back_before_another_click(self,arrow,_):
        b=Mock()
        b.ocr.side_effect=[[],[],[hit('后勤支援中',241)]]
        region=(145,65,580,560)
        HomeLogistics(b,CATALOG).open_drawer(region)
        self.assertEqual([c.args[1] for c in b.ocr.call_args_list],
                         [(220,100,195,75)]*2+[region])
        b.click.assert_not_called()
        b.fail.assert_not_called()

    @patch('autopilot.logistics_sidebar.time.sleep')
    def test_retry_only_when_closed_arrow_is_still_visible(self,_):
        import numpy as np
        closed=np.zeros((720,1280,3),dtype=np.uint8)
        for y in range(322,396):
            closed[y,:max(0,43-abs(y-359))]=[0,175,255]
        opened=np.zeros_like(closed)
        from autopilot.logistics_sidebar import closed_arrow
        self.assertTrue(closed_arrow(closed))
        self.assertFalse(closed_arrow(opened))
        for frame,count in ((closed,2),(opened,1)):
            b=Mock()
            b.screen.side_effect=[closed,frame,frame,frame,opened]
            b.ocr.side_effect=[[],[],[],[],[hit('后勤支援中',240)]]
            b.fail.side_effect=AssertionError
            HomeLogistics(b,CATALOG).open_drawer((145,65,580,560))
            self.assertEqual([c.args for c in b.click.call_args_list],[(20,360)]*count)

    @patch('autopilot.logistics_sidebar.time.sleep')
    @patch('autopilot.logistics_sidebar.closed_arrow',return_value=True)
    def test_no_more_than_three_clicks_if_drawer_stays_closed(self,arrow,_):
        b=Mock()
        b.ocr.return_value=[]
        b.fail.side_effect=RuntimeError
        with self.assertRaises(RuntimeError):
            HomeLogistics(b,CATALOG).open_drawer((145,65,580,560))
        self.assertEqual(b.click.call_count,3)

    def test_battle_pushes_fourth_logistics_team_into_partial_fifth_row(self):
        missions=['0-2','7-1','12-2','13-4']
        catalog={m:{'duration_minutes':180} for m in missions}
        teams=[[hit(str(i),150),hit('后勤支援中',240),hit(m,240),hit('0/6',430),
                hit('02:42:37',540)] for i,m in enumerate(missions,11)]
        battle=[hit('梯队',150),hit('1',150),hit('普通13-4',240),hit('作战中',240)]
        b=Mock()
        reader=HomeLogistics(b,catalog)
        b.ocr.side_effect=[battle,*teams]
        self.assertEqual([r['echelon'] for r in reader.sample()],[11,12,13,14])
        self.assertEqual(b.ocr.call_args.args[1],(145,625,580,95))
        b.ocr.side_effect=[battle,*teams[:3],[]]
        with self.assertRaises(ValueError):reader.sample()
        training=[hit('梯队',150),hit('10',150),hit('训练中',226),hit('08:01:43',226),hit('待命',322)]
        b.ocr.side_effect=[training,*teams]
        self.assertEqual([r['echelon'] for r in reader.sample()],[11,12,13,14])
        b.ocr.side_effect=[training,*teams[:3],[]]
        with self.assertRaises(ValueError):reader.sample()
        with self.assertRaises(ValueError):parse_row([hit('11',150),hit('训练中',226)],catalog)
        b.ocr.side_effect=teams
        self.assertEqual(len(reader.sample()),4)
        self.assertEqual(b.ocr.call_args.args[1],(145,485,580,135))

    def test_ambiguous_combat_rows_never_treated_as_free(self):
        for extra in ([],[hit('11',150)],[hit('1',150),hit('11',150)],
                      [hit('4',150),hit('02:42:37',540)]):
            with self.assertRaises(ValueError):parse_row([hit('作战中',240),*extra],CATALOG)

    def test_parses_team_mission_remaining_not_repeat_count(self):
        row=parse_row([hit('11',150),hit('后勤支援中',240),hit('0-2',240),hit('0/1',430),hit('02:42:37',540)],CATALOG)
        self.assertEqual(row,{'echelon':11,'mission':'0-2','remaining':9757,'completed':0,'repeats':1})
    def test_map_pin_and_six_repeat_total(self):
        row=parse_row([hit('11',150),hit('后勤支援中',240),hit('©0-2',240),hit('0/6',430),hit('17:59:57',540)],CATALOG)
        self.assertEqual((row['mission'],row['repeats'],row['remaining']),('0-2',6,64797))
    def test_missing_or_invalid_counter_rejected(self):
        for counter in ('','7/6','6/1'):
            with self.assertRaises(ValueError):parse_row([hit('11',150),hit('后勤支援中',240),hit('0-2',240),hit(counter,430),hit('00:00:00',540)],CATALOG)
    def test_single_run_return_upgrades_without_recurring_single_dispatch(self):
        from autopilot.logistics_receipt import handle_receipt
        b=Mock();b.state={'logistics':[{'echelon':12,'mission':'0-2','repeats':1}]};b.cfg={'logistics':{}}
        b.root=Path('.');b.ocr.return_value=[hit('第十二梯队',500)]
        with patch('autopilot.logistics_receipt.load_json',return_value={'missions':list(CATALOG.values())}),patch('autopilot.logistics_receipt.save'):
            handle_receipt(b,None)
        self.assertEqual(b.state['logistics_replan_due'],[12]);b.run.assert_not_called();b.click.assert_called_once_with(34,38)
    def test_six_repeat_return_keeps_config_and_batch_countdown(self):
        from autopilot.logistics_receipt import handle_receipt,finish_continuation
        b=Mock();b.state={'logistics':[{'echelon':12,'mission':'0-2','repeats':6,'completed':6}]};b.cfg={'logistics':{}}
        b.root=Path('.');b.ocr.return_value=[hit('第十二梯队',500)]
        with patch('autopilot.logistics_receipt.load_json',return_value={'missions':list(CATALOG.values())}),patch('autopilot.logistics_receipt.save'),patch('autopilot.logistics_receipt.time.time',return_value=1000):
            handle_receipt(b,None);finish_continuation(b)
        b.run.assert_called_once();b.click.assert_not_called()
        self.assertEqual(b.state['logistics'][0]['due'],1000+6*10800)
    def test_three_digit_batch_duration(self):
        from autopilot.core import seconds
        self.assertEqual(seconds('144:00:00'),518400)
    def test_single_gray_test_requires_a_settlement(self):
        from autopilot.scheduler import Scheduler
        scheduler=object.__new__(Scheduler);scheduler.root=None;scheduler.cfg={'farm_tasks':{'gray':'gray'}}
        scheduler.b=Mock()
        def finish(*args,**kwargs):scheduler.b.yielded=True
        scheduler.b.run.side_effect=finish
        with patch('autopilot.scheduler.task_options',return_value=('entry',{})):
            scheduler.farm('gray',one_round=True)
        overrides=scheduler.b.run.call_args.args[1]
        self.assertIsNone(scheduler.b.run.call_args.kwargs['timeout'])
        for name in ('自动值守_灰域边界','自动值守_刷新边界'):
            self.assertEqual(overrides[name]['custom_action_param']['required_nodes_any'],['灰域_结算检测'])
    def test_finished_batch_refreshes_base_without_clicking_team(self):
        from autopilot.logistics import ReceiptArrived
        b=Mock();state={'logistics':[]};obj=Logistics(b,list(CATALOG.values()),state,Mock());obj.enter=Mock()
        with patch('autopilot.logistics_sidebar.HomeLogistics.read',return_value=[{'echelon':11,'mission':'0-2','due':time.time(),'completed':1,'repeats':1}]):
            with self.assertRaises(ReceiptArrived):obj.synchronize()
        obj.enter.assert_called_once();b.home.assert_called_once();b.click.assert_not_called()
    @patch('autopilot.logistics.time.sleep')
    def test_repeat_selector_verifies_total_and_stops_at_six(self,_):
        b=Mock();b.ocr.side_effect=[[hit('03:00:00',1100),hit('15:00:00',1100)],[hit('5',1200)],
            [hit('03:00:00',1100),hit('18:00:00',1100)],[hit('6',1200)]]
        Logistics(b,[],{},Mock()).set_repeat_runs(10800)
        b.click.assert_called_once_with(1212,556)
    def test_unknown_status_not_assumed_idle(self):
        with self.assertRaises(ValueError):parse_row([hit('梯队',150),hit('11',150),hit('已完成',240)],CATALOG)
    def test_duplicate_or_bad_timer_rejected(self):
        for additions in ([hit('11',150),hit('12',160)],[hit('11',150),hit('09:00:00',540)]):
            with self.assertRaises(ValueError):parse_row([hit('后勤支援中',240),hit('0-2',240),hit('02:42:37',540)]+additions,CATALOG)
    @patch('autopilot.logistics_sidebar.closed_arrow',side_effect=[True,False,True])
    @patch('autopilot.logistics_sidebar.time.sleep')
    def test_read_opens_drawer_and_closes_it_without_battle_navigation(self,_,arrow):
        b=Mock();b.template.return_value=True;b.ocr.side_effect=[[],[hit('后勤支援中',240)],[]]
        reader=HomeLogistics(b,CATALOG)
        row={'echelon':11,'mission':'0-2','remaining':100,'due':time.time()+100}
        reader.sample=Mock(return_value=[row])
        with patch('autopilot.logistics_sidebar.open_arrow',side_effect=[False,False,True]):
            result=reader.read()
        self.assertEqual([c.args for c in b.click.call_args_list],[(20,360),(760,360)])
        b.run.assert_not_called();self.assertEqual(result[0]['echelon'],11)
    @patch('autopilot.logistics_sidebar.HomeLogistics.read')
    def test_full_sync_never_enters_chapters_or_inspects_missions(self,read):
        b=Mock();state={'logistics':[{'echelon':i,'mission':m,'due':time.time()+100} for i,m in enumerate(['0-2','7-1','12-2','13-4'],11)]}
        read.return_value=state['logistics']
        obj=Logistics(b,list(CATALOG.values()),state,Mock());obj.enter=Mock();obj.inspect=Mock();obj.count=Mock()
        obj.synchronize()
        obj.enter.assert_not_called();obj.inspect.assert_not_called();obj.count.assert_not_called()
    def test_zero_team_check_for_explicit_all_returned_replacement(self):
        b=Mock();state={'logistics':[{'echelon':11,'mission':'0-2','due':time.time()-30}],
            'logistics_replan_due':[11]}
        obj=Logistics(b,list(CATALOG.values()),state,Mock());obj.enter=Mock();obj.count=Mock(return_value=0);obj.inspect=Mock()
        self.assertEqual(obj.synchronize(),[])
        obj.enter.assert_called_once();obj.inspect.assert_not_called()

if __name__=='__main__':unittest.main()
