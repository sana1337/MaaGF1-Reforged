import unittest
from autopilot.speed import Speed, runtime_rules

class ReplaySpeedTests(unittest.TestCase):
    def replay_speed(self, entry):
        speed=Speed.__new__(Speed)
        speed.rules=runtime_rules({'134战斗_执行计划':10.0,'134部署_部署梯队':2.0},{})
        seen=[]
        speed.apply=lambda value,source:seen.append((value,source))
        speed.node('134战斗_执行计划')
        self.assertEqual(seen[-1][0],10.0)
        speed.node(entry)
        self.assertEqual(seen[-1][0],2.0)
        speed.node('134部署_点击2队new')
        self.assertEqual(seen[-1][0],2.0)
        speed.node('134战斗_执行计划')
        self.assertEqual(seen[-1][0],10.0)

    def test_replay_button_restores_preparation_speed(self):
        self.replay_speed('134重置_再次作战')

    def test_map_resume_without_button_restores_speed(self):
        self.replay_speed('134重置_地图待开始')

    def test_deployed_squads_do_not_skip_speed_restore(self):
        self.replay_speed('134部署_布置完成')

    def test_configured_preparation_speed_is_preserved(self):
        rules=runtime_rules({'134部署_部署梯队':1.5},{})
        self.assertEqual(rules['134重置_再次作战'],1.5)
        self.assertEqual(rules['134部署_点击2队new'],1.5)

if __name__=='__main__':unittest.main()
