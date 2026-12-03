import json
from pathlib import Path
import tempfile
import time
import unittest

import numpy as np

from w1_map import FloorNavigation, OUTPUT, merged_rectangles, export_model
from w1_patrol import RoadDrive
from follower import FollowGate
from follow_sim import read_motion_signal
from guide_core import atomic_json
import mujoco


class MapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.nav=FloorNavigation()
        cls.route=cls.nav.demo_route()
        # A fresh extraction has no generated outputs from the development PC.
        export_model(cls.nav,cls.route)

    def test_correct_sixth_floor_and_metric_round_trip(self):
        n=self.nav
        self.assertEqual(n.scene['floor']['key'],'5')
        self.assertEqual(n.scene['floor']['name'],'F6')
        for point in self.route:
            np.testing.assert_allclose(n.pixel(n.world(point)),point,atol=1e-10)
        self.assertAlmostEqual(n.ppm,6.512878075897428)

    def test_entire_route_has_robot_clearance_on_public_corridors(self):
        n=self.nav
        self.assertGreater(len(self.route),3)
        self.assertGreater(np.linalg.norm(np.diff(self.route,axis=0),axis=1).sum()/n.ppm,100)
        self.assertTrue(np.all(self.route[:,1]>=970))
        for a,b in zip(self.route,self.route[1:]):
            self.assertTrue(n.segment_safe(a,b))
        self.assertFalse(n.segment_safe((0,0),(1,1)))
        with self.assertRaises(ValueError):n.path((0,0),self.route[0])

    def test_collision_rectangle_export_preserves_every_cell(self):
        mask=self.nav.obstacles[::4,::4]
        recovered=np.zeros_like(mask)
        for x,y,x1,h in merged_rectangles(mask):
            recovered[y:y+h,x:x1]=1
        np.testing.assert_array_equal(mask,recovered)

    def test_physical_controller_stops_and_resumes_without_teleporting(self):
        drive=RoadDrive(OUTPUT/'scene.xml',[self.nav.world(p) for p in self.route],.5)
        start=drive.xy.copy()
        for _ in range(600):drive.step_route(True)
        before_pause=drive.xy.copy()
        self.assertGreater(np.linalg.norm(before_pause-start),.1)
        for _ in range(100):drive.step_route(False)
        stopped=drive.xy.copy()
        for _ in range(100):drive.step_route(False)
        self.assertLess(np.linalg.norm(drive.xy-stopped),.005)
        for _ in range(600):drive.step_route(True)
        self.assertGreater(np.linalg.norm(drive.xy-stopped),.1)
        self.assertEqual(drive.contacts,0)
        self.assertFalse(drive.halted)

    def test_camera_face_size_signal_stops_and_resumes_on_the_same_route(self):
        drive=RoadDrive(OUTPUT/'scene.xml',[self.nav.world(p) for p in self.route],.5)
        gate=FollowGate(64,51.2)
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'camera.json'
            t=0
            def frames(widths,count):
                nonlocal t
                for _ in range(count):
                    t+=.01
                    gate.update(widths,t)
                    state=gate.status(t)
                    atomic_json(path,{'state':state,'can_move':state=='moving',
                        'updated_at_unix':100+t,'frame_age_seconds':0,'error':None})
                    drive.step_route(read_motion_signal(path,now=100+t))
            start=drive.xy.copy()
            frames([],100)
            self.assertLess(np.linalg.norm(drive.xy-start),.005)
            frames([75],700)
            self.assertGreater(np.linalg.norm(drive.xy-start),.1)
            frames([],300)
            stopped=drive.xy.copy();waypoint=drive.index
            frames([],100)
            self.assertLess(np.linalg.norm(drive.xy-stopped),.005)
            self.assertEqual(drive.index,waypoint)
            frames([75],600)
            self.assertGreater(np.linalg.norm(drive.xy-stopped),.1)
            self.assertFalse(drive.halted)
            self.assertEqual(drive.contacts,0)

    def test_viewer_reset_also_resets_route_controller(self):
        drive=RoadDrive(OUTPUT/'scene.xml',[self.nav.world(p) for p in self.route],.5)
        for _ in range(600):drive.step_route(True)
        mujoco.mj_resetData(drive.model,drive.data)
        drive.step_route(False)
        self.assertEqual(drive.index,1)
        self.assertFalse(drive.finished)
        np.testing.assert_allclose(drive.target,0,atol=.001)
        self.assertLess(np.linalg.norm(drive.xy-drive.initial_position),.005)


if __name__=='__main__':unittest.main()
