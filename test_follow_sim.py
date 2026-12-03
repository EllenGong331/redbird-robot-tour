import json
from pathlib import Path
import tempfile
import unittest

import numpy as np

from follow_sim import AstribotDrive, read_motion_signal


class SignalTests(unittest.TestCase):
    def test_fail_closed_for_missing_corrupt_stale_and_inconsistent_signals(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'status.json'
            self.assertFalse(read_motion_signal(path, now=100))
            path.write_text('{broken')
            self.assertFalse(read_motion_signal(path, now=100))
            base = dict(state='moving', can_move=True, updated_at_unix=100,
                        frame_age_seconds=0.01, error=None)
            path.write_text(json.dumps(base))
            self.assertTrue(read_motion_signal(path, now=100.1))
            self.assertFalse(read_motion_signal(path, now=100.6))
            for change in [dict(state='waiting'), dict(can_move=False),
                           dict(frame_age_seconds=0.6), dict(error='camera disconnected'),
                           dict(updated_at_unix=101), dict(updated_at_unix=float('nan'))]:
                path.write_text(json.dumps(base | change))
                self.assertFalse(read_motion_signal(path, now=100.1), change)


class PhysicsTests(unittest.TestCase):
    def test_forward_stop_resume_with_real_astribot_model(self):
        drive = AstribotDrive(speed=0.25)
        for _ in range(100):
            drive.step(False)
        start = drive.position
        for _ in range(400):
            drive.step(True)
        moving_end = drive.position
        self.assertGreater(np.linalg.norm(moving_end - start), 0.9)
        self.assertLess(np.linalg.norm(moving_end - start), 1.1)
        for _ in range(100):
            drive.step(False)
        stopped = drive.position
        self.assertLess(np.linalg.norm(stopped - moving_end), 0.01)
        self.assertLess(np.linalg.norm(drive.data.qvel[drive.dadr]), 0.001)
        for _ in range(200):
            drive.step(False)
        self.assertLess(np.linalg.norm(drive.position - stopped), 0.001)
        for _ in range(200):
            drive.step(True)
        self.assertGreater(np.linalg.norm(drive.position - stopped), 0.4)
        self.assertTrue(np.isfinite(drive.data.qpos).all())
        self.assertAlmostEqual(drive.data.time, 10, places=5)


if __name__ == '__main__':
    unittest.main()
