import unittest
from unittest.mock import Mock,patch
from types import SimpleNamespace
from autopilot.runtime import Bridge,Halt

class ContinuousWaitTests(unittest.TestCase):
    def bridge(self):
        b=object.__new__(Bridge)
        b.check=Mock()
        b.fail=Mock(side_effect=Halt('timeout'))
        return b

    def test_continuous_job_survives_many_hours(self):
        b=self.bridge()
        class Job:
            checks=0
            succeeded=True
            @property
            def done(self):
                self.checks+=1
                return self.checks>5
        with patch('autopilot.runtime.time.monotonic',side_effect=[0,3601,7201,86401,172801]),patch('autopilot.runtime.time.sleep'):
            b.wait(Job(),timeout=None)
        self.assertEqual(b.check.call_count,5)
        b.fail.assert_not_called()

    def test_bounded_operations_keep_timeout(self):
        b=self.bridge()
        with patch('autopilot.runtime.time.monotonic',side_effect=[0,21]),self.assertRaises(Halt):
            b.wait(SimpleNamespace(done=False),timeout=20)
        b.fail.assert_called_once()

    def test_continuous_wait_still_checks_guard(self):
        b=self.bridge();b.check.side_effect=Halt('no progress')
        with self.assertRaisesRegex(Halt,'no progress'):
            b.wait(SimpleNamespace(done=False),timeout=None)

if __name__=='__main__':unittest.main()
