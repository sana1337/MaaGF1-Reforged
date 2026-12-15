import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import unittest
from unittest.mock import Mock, call, patch

from autopilot.diagnostics import Progress, Recorder
from autopilot.loop_guard import retry_from_known_page
from autopilot.runtime import Bridge, Halt

ROOT = Path(__file__).resolve().parents[1]
CFG = json.loads((ROOT/'config/settings.json').read_text('utf-8'))


def action(progress, node, when, action_type='LongPress'):
    progress.event('Node.PipelineNode.Succeeded', {
        'name':'parent', 'action_details':{'name':node, 'action':action_type}}, when)


class LoopTests(unittest.TestCase):
    def test_chess_fresh_shop_after_board_play_starts_a_turn_not_a_match(self):
        self.p.begin('chess',0)
        for i in range(8):
            for offset,node in enumerate(('进入买卡','检查金币数量','买卡','结束购买点击',
                                         '右下识别区','中间识别区','右下识别区')):
                action(self.p,'兵棋战斗_'+node,60*i+offset*4,
                       'DoNothing' if offset==0 else 'LongPress')
        self.assertIsNone(self.p.loop.incident)
        self.assertEqual(self.p.round_at,0)
        self.assertIsNotNone(self.p.reason(1900))

    def test_chess_shop_without_board_play_still_trips(self):
        self.p.begin('chess',0)
        for i in range(22):
            action(self.p,'兵棋战斗_进入买卡',10*i,'DoNothing')
            action(self.p,'兵棋战斗_结束购买点击',10*i+1)
        self.assertTrue(self.p.loop.incident)

    def setUp(self):
        self.p = Progress(CFG['guard'])
        self.p.begin('134',0)

    def test_real_deployment_timing_stops_on_fourth_confirmation(self):
        for i, t in enumerate([0,.64,2.59,3.25,5.14,5.81,7.71,8.35]):
            self.assertIsNone(self.p.reason(t))
            action(self.p, '134部署_部署1队'+('确定' if i%2 else ''), t)
        self.assertIn('重复确认', self.p.reason(9))
        self.assertEqual(4,self.p.snapshot()['logic_loop']['repeats'])

    def test_milestone_animation_and_probes_cannot_hide_repeated_inputs(self):
        self.p.begin('gray',0)
        for i in range(20):
            action(self.p, ['开图','灰域_结算检测','退出'][i%3], i*3)
            action(self.p, 'recognition/'+str(i), i*3)
            self.p.last_image_change=i*3
        self.assertIn('重复操作序列',self.p.reason(60))

    def test_irregular_positioning_loop(self):
        for i, n in enumerate('abcabaacbbabcbcacabba'):
            action(self.p,n,4*i)
        self.assertIn('反复交替',self.p.reason(85))

    def test_quick_clicks_then_wait_are_not_a_loop(self):
        for i in range(12):
            action(self.p,'补给',i)
        for i in range(12,120):
            action(self.p,'等待战斗',i,'DoNothing')
        self.assertIsNone(self.p.reason(120))
        self.assertIn('没有有效节点推进',self.p.reason(500))

    def test_verified_round_and_friend_boundaries_allow_repetition(self):
        for kind in ('134','gray','advance','dormitory'):
            self.p.begin(kind,0)
            for i in range(86):
                action(self.p,'打开',i*10)
                action(self.p,'确认',i*10+3)
                self.p.checkpoint('核对成功')
                self.assertIsNone(self.p.loop.incident)

    def test_short_chess_turn_and_repeated_pool_results(self):
        self.p.begin('chess',0)
        for i in range(22):
            action(self.p,'买卡',3*i)
        self.assertIsNone(self.p.reason(75))
        self.p.begin('pool',0)
        for i in range(15):
            action(self.p,'收归_仅电子脉冲',i*11)
            action(self.p,'收归_结算',i*11+3)
        self.assertIsNone(self.p.loop.incident)

    def test_new_task_resets_alarm(self):
        for i in range(60):
            action(self.p,'原地点击',i*.1)
        self.assertIsNotNone(self.p.loop.incident)
        self.p.begin('navigation',10)
        self.assertIsNone(self.p.reason(11))


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory(dir=ROOT/'checks')
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        (self.root/'state').mkdir()
        self.b=Mock(root=self.root)
        self.incident={'nodes':['134部署_部署1队']}

    def test_unknown_or_in_combat_never_clicks(self):
        self.b.template.return_value=False
        self.assertFalse(retry_from_known_page(self.b,'134',self.incident))
        self.b.template.side_effect=[False,True]
        self.b.ocr.return_value=[]
        self.assertFalse(retry_from_known_page(self.b,'134',self.incident))
        self.b.click.assert_not_called()
        self.b.home.assert_not_called()

    def test_no_automatic_replay_of_routines_or_user_stop(self):
        for kind in ('pool','orders','weekly','dormitory','chess','train'):
            self.assertFalse(retry_from_known_page(self.b,kind,self.incident))
        for flag in ('pause.request','stop.request'):
            f=self.root/'state'/flag
            f.touch()
            self.assertFalse(retry_from_known_page(self.b,'134',self.incident))
            f.unlink()
        self.b.screen.assert_not_called()

    def test_map_exit_only_if_verified_then_double_check_home(self):
        self.b.template.side_effect=[False,True,True,True]
        self.b.ocr.return_value=['verified']
        self.assertTrue(retry_from_known_page(self.b,'134',self.incident))
        self.b.click.assert_called_once_with(65,48)

    @patch('autopilot.loop_guard.time.sleep',return_value=None)
    def test_stuck_battle_list_gets_only_one_back_click(self, sleep):
        self.b.template.side_effect=lambda name,frame:name!='日训_返回基地'
        self.b.ocr.return_value=['verified']
        self.assertFalse(retry_from_known_page(self.b,'134',self.incident))
        self.assertEqual(self.b.click.call_args_list,[call(65,48),call(108,52)])

    def test_stop_arriving_during_recognition_blocks_recovery_click(self):
        self.b.template.side_effect=[False,True]
        def stop(*args):
            (self.root/'state/stop.request').touch()
            return ['verified']
        self.b.ocr.side_effect=stop
        self.assertFalse(retry_from_known_page(self.b,'134',self.incident))
        self.b.click.assert_not_called()

    def test_repeated_loop_after_recovery_halts_with_evidence(self):
        b=Bridge.__new__(Bridge)
        b.root,b.cfg,b.state,b.current_overrides=self.root,CFG,{},{}
        b.completed_nodes,b.boundary_visits=set(),{}
        b.abort=threading.Event()
        b.progress=Progress(CFG['guard'])
        b.recorder=Recorder(self.root,b.progress)
        b.check=Mock()
        b.resource=Mock()
        b.resource.node_list=[]
        b.resource.get_node_data.return_value={}
        b.speed=None
        b.tasker=Mock()
        b.screen=Mock()
        b.template=Mock(return_value=True)
        def stuck(entry,override):
            action(b.progress,'134部署_一队位置发现二队',0,'DoNothing')
            return Mock(done=True,succeeded=True)
        b.tasker.post_task.side_effect=stuck
        with self.assertRaisesRegex(Halt,'冷却期'):
            b.run('134一体_入口',{},'134')
        self.assertEqual(b.tasker.post_task.call_count,2)
        self.assertTrue(b.abort.is_set())
        incident=json.loads((self.root/'state/paused.json').read_text('utf8'))
        report=json.loads((Path(incident['diagnostic'])/'report.json').read_text('utf8'))
        self.assertIn('占用',report['progress']['logic_loop']['reason'])
