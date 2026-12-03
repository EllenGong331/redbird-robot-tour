import unittest
import cv2
import numpy as np
from shapely.geometry import Point

from w1_tour import prepare_tour
from w1_map import surface_mask
from user_tour import TourDrive


class UserTourTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tour=prepare_tour()

    def test_six_yellow_points_kept_in_order_and_crop(self):
        t=self.tour;n=t['nav']
        self.assertEqual([p['id'] for p in t['stops']],['P1','P2','P3','P4','P5','P6'])
        self.assertTrue(all(p['snap_m']<.1 for p in t['stops'] if p['id'] in ('P1','P3')))
        self.assertTrue(all(p['snap_m']<1.5 for p in t['stops']))
        for point in t['route']:self.assertTrue(t['region'].covers(Point(point)))
        indices=[p['route_index'] for p in t['stops']]
        self.assertEqual(indices,sorted(indices))
        for a,b in zip(t['route'],t['route'][1:]):self.assertTrue(n.segment_safe(a,b))

    def test_revision_two_has_straight_corridors_and_no_old_p2_room_branch(self):
        t=self.tour
        self.assertEqual(t['spec']['revision'],2)
        self.assertLessEqual(len(t['route']),24)
        references=t['spec']['corridor_reference_lines_px']
        for name,ids in [('north',['P2']),('west',['P4']),('south',['P5','P6'])]:
            a,b=np.array(references[name]);v=b-a
            for stop in t['stops']:
                if stop['id'] in ids:
                    p=np.array(stop['position_px'])
                    cross=v[0]*(p-a)[1]-v[1]*(p-a)[0]
                    self.assertLess(abs(cross)/np.linalg.norm(v),1e-8)
        p2=next(p for p in t['stops'] if p['id']=='P2')
        self.assertLess(p2['position_px'][1],1030)

    def test_only_documented_door_openings_are_cleared(self):
        n=self.tour['nav']
        self.assertGreater(n.open_door_mask.sum(),0)
        walls=np.zeros(n.shape,np.uint8)
        for surface in n.scene['surfaces']:
            if surface['kind'] in ('wall','stairs','lift'):
                walls |= surface_mask(surface,n.shape)
        self.assertFalse(np.any(walls & n.open_door_mask))
        self.assertTrue(np.any(n.obstacles))

    def test_interaction_holds_until_explicit_confirmation_even_with_faces(self):
        t=self.tour;n=t['nav']
        d=TourDrive(t['model_path'],[n.world(p) for p in t['route']],t['stops'],.7)
        for _ in range(20000):
            d.step_route(True)
            if d.holding:break
        self.assertIsNotNone(d.holding)
        self.assertEqual(d.holding['id'],'P1')
        self.assertFalse(d.confirm_continue())
        for _ in range(200):d.step_route(True)
        self.assertTrue(d.ready)
        stopped=d.xy.copy()
        for _ in range(500):d.step_route(True)
        self.assertLess(np.linalg.norm(d.xy-stopped),.005)
        self.assertEqual(d.completed,[])
        self.assertTrue(d.confirm_continue())
        self.assertEqual(d.completed,['P1'])
        for _ in range(200):d.step_route(False)
        self.assertLess(np.linalg.norm(d.xy-stopped),.005)
        for _ in range(600):d.step_route(True)
        self.assertGreater(np.linalg.norm(d.xy-stopped),.2)
        self.assertEqual(d.contacts,0)
        self.assertFalse(d.halted)


if __name__=='__main__':unittest.main()
