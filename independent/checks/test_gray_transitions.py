import unittest
from pathlib import Path
from autopilot.farm_profiles import prepare_gray
from autopilot.runtime import task_options
from autopilot.core import load_json

ROOT=Path(__file__).resolve().parents[1]


class GrayTransitions(unittest.TestCase):
    def test_score_never_clicks_through_preview(self):
        from autopilot.gray_entry import BLANK,preview_visible
        from types import SimpleNamespace
        import re
        for one in (True,False):
            _,raw=task_options(ROOT,'灰域探查倍速适配')
            graph=prepare_gray(raw,one)
            self.assertEqual(graph['灰域_结算检测']['action'],'DoNothing')
            for key in ('灰域_结算检测','灰域_领取奖励','自动值守_关闭结算预览'):
                after=graph[key]['next']
                self.assertIn('灰域_领取奖励',after)
                self.assertIn('自动值守_关闭结算预览',after)
                self.assertIn('自动值守_灰域边界',after)
            for key in ('灰域_加速结算','灰域_领取奖励','自动值守_关闭结算预览'):
                self.assertEqual(graph[key]['target'],[*BLANK,1,1])
        b=SimpleNamespace(ocr=lambda pat,roi,image:any(re.search(pat,line) for line in image))
        for title in ('火力小队点位','战斗点位'):
            self.assertTrue(preview_visible(b,[title,'点击空白处关闭']))
            self.assertFalse(preview_visible(b,[title]))
        self.assertFalse(preview_visible(b,['确认出击','点击空白处关闭']))

    def test_settlement_keeps_original_timeout_after_interruptible_delay(self):
        for single in (False,True):
            name=load_json(ROOT/'config/settings.json')['farm_tasks']['gray']
            _,graph=task_options(ROOT,name)
            delay=graph['灰域_代理确认']['post_delay']
            graph=prepare_gray(graph,single)
            wait=graph['自动值守_等待代理']
            self.assertEqual(wait['custom_action_param']['ms'],delay)
            self.assertEqual(wait['timeout'],90000)
            self.assertEqual(wait['next'],['灰域_加速结算检测','灰域_代理确认'])
            self.assertEqual(graph['灰域_代理确认']['post_delay'],0)

    def test_reward_requires_both_labels_and_rechecks_map(self):
        graph=prepare_gray({'灰域_代理确认':{'post_delay':18000,'timeout':115000}},False)
        self.assertEqual(graph['自动值守_等待代理']['timeout'],115000)
        reward=graph['灰域_入口奖励']
        self.assertEqual(reward['recognition'],'And')
        self.assertEqual([n['expected'] for n in reward['all_of']],['^领取奖励$','^REWARD$'])
        self.assertLessEqual(reward['max_hit'],3)
        self.assertIn('灰域_灰域检测',reward['next'])
        self.assertNotIn('自动值守_灰域边界',reward['next'])
