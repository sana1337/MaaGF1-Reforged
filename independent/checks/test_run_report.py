import runpy
import unittest
from pathlib import Path

timing=runpy.run_path(str(Path(__file__).resolve().parents[1]/'tools/run_report.py'))['timing']
PLAN=' [点击] 134战斗 · 执行计划 (1220, 660)'
REPLAY=' [点击] 134重置 · 再次作战 (380, 625)'


class TimingTests(unittest.TestCase):
    def test_midnight_and_maintenance_count_towards_wall_time(self):
        result=timing(['23:59:00'+PLAN,'23:59:50'+REPLAY,'00:00:40'+PLAN,
                       '00:01:30'+REPLAY,'00:01:40 [点击] public拆人形 · 人形回收 (0, 0)',
                       '00:05:40'+PLAN,'00:06:40 [入口] 重启初始化',
                       '游戏句柄维护完成，已重新登录主菜单，继续值守。',
                       '00:08:30 [运行] 13-4','00:09:00'+PLAN])
        self.assertEqual(result['cycles'],1)
        self.assertEqual(result['total_s']['median'],100)
        self.assertEqual(result['intervals']['recycling']['seconds'],300)
        self.assertEqual(result['intervals']['maintenance']['seconds'],200)
        self.assertEqual(result['plans_per_hour'],18)

    def test_incomplete_and_interrupted_rounds(self):
        result=timing(['10:00:01'+PLAN,'10:00:50'+REPLAY,'10:01:30 [事项] 前进营地',
                       '10:02:00 [运行] 13-4','10:03:01'+PLAN,'10:04:01'+REPLAY])
        self.assertEqual(result['cycles'],0)
        self.assertEqual(result['intervals'],{'routine':{'count':1,'seconds':180}})

    def test_no_unobserved_interval(self):
        self.assertEqual(timing(['01:00:00'+PLAN]),{'cycles':0})
