import unittest
from types import SimpleNamespace
from autopilot.weekly_map import anchor

def hits(points):
    return [SimpleNamespace(box=[x-17,y-17,34,34]) for x,y in points]

class MapGeometry(unittest.TestCase):
    def test_failed_frame_before_pan(self):
        self.assertEqual(anchor(hits([(697,638),(813,562),(977,369)])),(813,562))
    def test_failed_frame_after_pan(self):
        self.assertEqual(anchor(hits([(261,536),(691,465),(855,271)])),(691,465))
    def test_unrelated_nodes_do_not_authorize_deployment(self):
        with self.assertRaises(ValueError):anchor(hits([(200,200),(500,400),(800,600)]))
    def test_incomplete_constellation_does_not_authorize_deployment(self):
        with self.assertRaises(ValueError):anchor(hits([(691,465),(855,271)]))
    def test_ambiguous_constellations_fail(self):
        with self.assertRaises(ValueError):
            anchor(hits([(697,638),(813,562),(977,369),(297,638),(413,562),(577,369)]))

if __name__=='__main__':unittest.main()
