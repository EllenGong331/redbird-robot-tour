import unittest
from follower import FollowGate


class GateTests(unittest.TestCase):
    def test_hysteresis_and_multiple_faces(self):
        g = FollowGate(100, 80)
        g.update([30, 110], 0.0)
        g.update([105], 0.31)
        self.assertEqual(g.status(0.31), 'moving')
        g.update([85], 0.5)
        self.assertEqual(g.status(0.5), 'moving')
        g.update([], 0.6)
        g.update([], 1.59)
        self.assertEqual(g.status(1.59), 'moving')
        g.update([], 1.61)
        self.assertEqual(g.status(1.61), 'waiting')

    def test_stale_resets_resume_timer(self):
        g = FollowGate(100, 80)
        g.update([100], 1.0)
        self.assertEqual(g.status(1.51), 'stale')
        g.update([100], 2.0)
        self.assertEqual(g.status(2.0), 'waiting')
        g.update([100], 2.31)
        self.assertEqual(g.status(2.31), 'moving')

    def test_invalid_calibration(self):
        with self.assertRaises(ValueError):
            FollowGate(80, 100)

if __name__ == '__main__':
    unittest.main()
