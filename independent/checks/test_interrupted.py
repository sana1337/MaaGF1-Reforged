import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from autopilot.interrupted import recover_previous, recovery_nodes, resume_134


ROOT=Path(__file__).resolve().parents[1]


def hits(*labels):
    return [SimpleNamespace(text=t) for t in labels]


class InterruptedTests(unittest.TestCase):
    def test_needs_both_stage_and_resume_action(self):
        self.assertTrue(resume_134(hits('EP.13 13-4','返回 作战')))
        self.assertTrue(resume_134(hits('EP.13','13-4','返回作战')))
        for labels in (('13-4','后勤支援中'),('返回作战',),('5-4','返回作战'),
                       ('13-4E','返回作战'),('113-4','返回作战')):
            self.assertFalse(resume_134(hits(*labels)))

    def test_no_pending_battle_no_input(self):
        b=Mock()
        b.ocr.return_value=[]
        self.assertFalse(recover_previous(b))
        b.click.assert_not_called()
        b.run.assert_not_called()

    @patch('autopilot.interrupted.time.sleep')
    def test_resume_then_wait_for_transition_and_verify_home(self,_):
        card=hits('13-4','返回作战')
        b=Mock(root=ROOT)
        b.fail.side_effect=AssertionError
        b.ocr.side_effect=[card,hits('作战中'),card,[]]
        b.template.side_effect=[True,True,False]
        b.run.return_value.nodes=[]
        self.assertTrue(recover_previous(b))
        self.assertEqual([c.args for c in b.click.call_args_list],[(760,360),(1180,549)])
        self.assertEqual(b.run.call_args.args[0],'134恢复_等待遗留作战')
        b.home.assert_called_once()
        b.progress.checkpoint.assert_called_once()

    @patch('autopilot.interrupted.time.sleep')
    def test_changed_card_or_failed_exit_never_retries_blindly(self,_):
        card=hits('13-4','返回作战')
        for second,clicks in (([],0),(card,1)):
            b=Mock(root=ROOT)
            b.ocr.side_effect=[card,[],second,card]
            b.template.side_effect=[True,False]
            b.fail.side_effect=RuntimeError
            with self.assertRaises(RuntimeError):recover_previous(b)
            self.assertEqual(b.click.call_count,clicks)
            b.progress.checkpoint.assert_not_called()

    def test_settlement_interrupting_termination_can_exit_without_refarming(self):
        nodes=recovery_nodes(ROOT)
        chain=['134恢复_等待遗留作战','134恢复_终止遗留作战','134恢复_战斗结算',
               '134重置_关闭角色展示','134恢复_战斗结算','134恢复_终止遗留作战',
               '134恢复_确认终止']
        for a,b in zip(chain,chain[1:]):
            self.assertIn(b,nodes[a]['next'])
        for terminal in (chain[-1],'134一体_主菜单','134一体_战斗列表'):
            self.assertEqual(nodes[terminal]['next'],[])
        for node in nodes.values():
            self.assertTrue(set(node['next']).issubset(nodes))
