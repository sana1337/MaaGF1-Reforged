import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from autopilot.core import KEYS
from autopilot.stock_reading import read_stock, ROIS

class StockReadingTests(unittest.TestCase):
    def bridge(self, frames):
        b=Mock()
        b.screen.side_effect=frames
        def ocr(pattern, roi, frame, *, only_rec):
            self.assertTrue(only_rec)
            value=frame[list(ROIS).index(roi)]
            return [] if value is None else [SimpleNamespace(text=str(value))]
        b.ocr.side_effect=ocr
        b.fail.side_effect=RuntimeError('unstable')
        return b

    def read(self, b):
        with patch('autopilot.stock_reading.time.sleep'):
            return read_stock(b)

    def test_two_complete_samples_return_latest_values(self):
        b=self.bridge([[10,20,30,40],[13,23,33,41]])
        self.assertEqual(self.read(b),dict(zip(KEYS,[13,23,33,41])))
        self.assertEqual(b.screen.call_count,2)

    def test_missing_number_retries_without_inventing_a_value(self):
        b=self.bridge([[100,None,300,400],[100,200,300,400],[100,200,300,400]])
        self.assertEqual(self.read(b)['ammo'],200)
        self.assertEqual(b.screen.call_count,3)

    def test_disagreement_requires_a_new_stable_pair(self):
        b=self.bridge([[1,2,3,4],[100,200,300,400],[100,200,300,400]])
        self.assertEqual(self.read(b)['rations'],300)
        self.assertEqual(b.screen.call_count,3)

    def test_missing_frame_breaks_consecutive_pair(self):
        good=[100,200,300,400]
        b=self.bridge([good,[None,None,None,None],good,good])
        self.read(b)
        self.assertEqual(b.screen.call_count,4)

    def test_continual_missing_data_stops_after_five_attempts(self):
        b=self.bridge([[None]*4 for _ in range(5)])
        with self.assertRaisesRegex(RuntimeError,'unstable'):
            self.read(b)
        self.assertEqual(b.screen.call_count,5)
        b.fail.assert_called_once()

    def test_unstable_numbers_never_return_partial_stock(self):
        b=self.bridge([[100*i]*4 for i in range(5)])
        with self.assertRaisesRegex(RuntimeError,'unstable'):
            self.read(b)
        b.fail.assert_called_once()

if __name__=='__main__': unittest.main()
