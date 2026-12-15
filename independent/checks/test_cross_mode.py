from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch, call

from autopilot import interrupted as flow


class CrossModeTests(TestCase):
    def test_navigation_timeout_retries_only_menu_once(self):
        from autopilot.routine_overrides import navigation_retry
        for name in ('收归','营地'):
            graph=navigation_retry(name)
            retry=name+'_重试展开导航'
            menu=[name+'_导航目的地',name+'_移动导航']
            self.assertEqual(graph[name+'_展开导航']['on_error'],menu+[retry])
            self.assertEqual(graph[retry]['next'],menu)
            self.assertEqual(graph[retry]['max_hit'],1)
            self.assertEqual([v['recognition'] for v in graph[retry]['all_of']],
                             ['TemplateMatch','ColorMatch','OCR'])

    def setUp(self):
        sleep = patch.object(flow.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)
        self.b = Mock()
        self.b.fail.side_effect = RuntimeError
        self.b.template.side_effect = lambda name, image: "基地" in image
        self.b.ocr.side_effect = lambda name, roi, image: (
            [SimpleNamespace(text=x) for x in image] if name == ".+" else name in image)

    def test_unlabelled_card_requires_previous_run(self):
        self.b.state = {}
        self.b.screen.return_value = ["基地", "返回作战"]
        self.assertFalse(flow.recover_previous(self.b))
        self.b.click.assert_not_called()

    def test_recheck_after_home_animation(self):
        self.b.state = {"farm_in_progress": "gray"}
        self.b.screen.side_effect = [["基地", "返回作战"], ["基地"]]
        with self.assertRaises(RuntimeError):
            flow.recover_previous(self.b)
        self.b.click.assert_not_called()

    def test_expired_marker_or_other_stage_is_not_a_match(self):
        self.b.state = {"farm_in_progress":"134","farm_resume_until":1}
        self.b.screen.return_value = ["基地","返回作战"]
        self.assertFalse(flow.recover_previous(self.b))
        self.b.state.pop("farm_resume_until")
        self.b.screen.return_value = ["基地","5-4E","返回作战"]
        self.assertFalse(flow.recover_previous(self.b))
        self.b.click.assert_not_called()

    @patch.object(flow, "finish_gray")
    def test_use_previous_mode_before_next_task(self, gray):
        self.b.state = {"farm_in_progress": "gray", "mode": "advance"}
        card = ["基地", "返回作战"]
        self.b.screen.side_effect = [card, card, card, []]
        self.assertTrue(flow.recover_previous(self.b))
        self.b.click.assert_called_once_with(1180, 549)
        gray.assert_called_once_with(self.b)

    def test_advance_before_settlement_end_turn_only_once(self):
        turn = ["^结束回合$", "^终止作战$", "^0?1$"]
        self.b.screen.side_effect = [turn + ["代理作战"], turn, turn,
                                     ["战斗回合", "歼灭敌人"], ["卷积核"], ["卷积核", "章节总进度"]]
        flow.collect_result(self.b, advance=True)
        self.assertEqual(self.b.click.call_args_list, [call(1190, 671), call(1100, 660)])
        self.b.home.assert_called_once()

    def test_gray_proxy_requires_all_four_controls(self):
        markers = ["^代理作战$", "^结束回合$", "^终止作战$", "^友方梯队$"]
        self.assertTrue(flow.gray_proxy_visible(self.b, markers))
        for missing in markers:
            self.assertFalse(flow.gray_proxy_visible(self.b, [x for x in markers if x != missing]))
