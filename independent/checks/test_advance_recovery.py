import unittest,re
from pathlib import Path
from unittest.mock import Mock,patch
from autopilot.farm_profiles import prepare_advance
from autopilot.runtime import task_options
from autopilot.legacy_math import _MatlabEngine
from autopilot.startup_recovery import Recovery,Step

ROOT=Path(__file__).resolve().parents[1]


class AdvanceTests(unittest.TestCase):
    def graph(self,once=False):
        return prepare_advance(task_options(ROOT,'3.资源 - Advanced0元购')[1],once)

    def test_round_taps_do_not_consume_entry_budget(self):
        for once in [True,False]:
            engine=_MatlabEngine()
            graph=self.graph(once)
            engine.execute_command('ad_entry_fail_count = 0')
            def syntax(n):
                return graph[n]['custom_action_param']['syntax']
            init=graph['ad逃亡_开始作战']['next'][0]
            self.assertIn('[JumpBack]ad逃亡_结束回合',graph[init]['next'])
            engine.execute_command(syntax(init))
            for _ in range(8):engine.execute_command(syntax('ad逃亡_结束回合'))
            for _ in range(2):engine.execute_command('ad_entry_fail_count = ad_entry_fail_count + 1')
            self.assertEqual(engine.get_variable('ad_entry_fail_count'),2)
            self.assertEqual(engine.get_variable('ad_turn_count'),8)
            self.assertFalse(engine.evaluate_condition(syntax('ad逃亡_结束回合_检查')))
            for _ in range(52):engine.execute_command(syntax('ad逃亡_结束回合'))
            self.assertTrue(engine.evaluate_condition(syntax('ad逃亡_结束回合_检查')))
            engine.execute_command(syntax(init))
            self.assertEqual(engine.get_variable('ad_turn_count'),0)
            self.assertEqual(engine.get_variable('ad_entry_fail_count'),2)

    def test_hoc_requires_both_roster_and_level(self):
        n=self.graph()['ad逃亡_选择重装']
        self.assertEqual(n['recognition'],'And')
        name,level=[rule['expected'][0] for rule in n['all_of']]
        for item in ('mnAun','L','A','Ammmn'):
            self.assertIsNone(re.search(name,item))
        for item in ('BGM-71','AGS-30','2B14','M2'):
            self.assertTrue(re.search(name,item))
        self.assertTrue(re.search(level,'等级100'))
        self.assertFalse(re.search(level,'开始作战'))

    @patch('autopilot.startup_recovery.time.sleep')
    def test_134_rechecks_before_second_exit(self,_):
        b=Mock(root=ROOT)
        r=Recovery(b,True)
        with patch('autopilot.startup_recovery.screens.deployment_134',return_value=True):
            r.battle_page('map','134',True)
            r.battle_page('map','134',True)
            b.click.assert_called_once_with(65,48)
            r.deployment_retry_at=0
            r.battle_page('map','134',True)
            r.battle_page('map','134',True)
            self.assertEqual(b.click.call_count,2)

    @patch('autopilot.startup_recovery.time.sleep')
    def test_134_changed_screen_is_not_clicked(self,_):
        b=Mock(root=ROOT)
        r=Recovery(b,True)
        r.left_deployment=True
        r.deployment_retry_at=0
        with patch('autopilot.startup_recovery.screens.deployment_134',side_effect=[True,False]):
            self.assertIs(r.battle_page('map','134',True),Step.RECHECK)
        b.click.assert_not_called()
