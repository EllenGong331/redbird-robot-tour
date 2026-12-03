#!/usr/bin/env python3
"""Drive the supplied Astribot through actual W1-F6 public corridors in MuJoCo."""
import argparse
import json
import math
import subprocess
import sys
import time

import mujoco
import numpy as np

from follow_sim import ROOT, AstribotDrive, read_motion_signal
from guide_core import atomic_json
from w1_map import FloorNavigation, OUTPUT, export_model


def angle_error(a,b):
    return (a-b+math.pi)%(2*math.pi)-math.pi


class RoadDrive(AstribotDrive):
    def __init__(self, model_path, route, speed=0.5):
        super().__init__(model_path,speed)
        self.route=np.asarray(route,float)
        self.initial_position=self.data.xpos[self.base,:2].copy()
        self.basis=self.data.xaxis[self.joints[:2],:2].T.copy()
        self.initial_heading=math.atan2(self.basis[1,0],self.basis[0,0])
        self.index=1
        self.finished=False
        self.distance=0.0
        self.contacts=0
        self.halted=False
        self.max_error=0.0
        self.start_time=self.data.time
        self.last_sim_time=self.data.time
        self.obstacle_ids={i for i in range(self.model.ngeom) if (mujoco.mj_id2name(self.model,mujoco.mjtObj.mjOBJ_GEOM,i) or '').startswith('map_obstacle_')}

    @property
    def xy(self):
        return self.initial_position+self.basis@self.data.qpos[self.qadr[:2]]

    def step_route(self, enabled=True):
        m,d=self.model,self.data
        # The viewer's Reset command must reset the controller as well.
        if d.time < self.last_sim_time - 1e-6:
            self.target[:]=d.qpos[self.qadr]
            self.moving=False
            self.index=1;self.finished=False;self.halted=False
            self.distance=0.0;self.contacts=0;self.max_error=0.0
        self.last_sim_time=d.time
        old=self.xy.copy()
        if self.finished or not enabled or self.halted:
            super().step(False)
            return
        destination=self.route[self.index]
        delta=destination-self.xy
        distance=np.linalg.norm(delta)
        if distance<0.025:
            if self.index+1==len(self.route):
                self.finished=True
                super().step(False)
                return
            self.index+=1
            destination=self.route[self.index]
            delta=destination-self.xy
            distance=np.linalg.norm(delta)
        heading=math.atan2(delta[1],delta[0])-self.initial_heading
        current_heading=d.qpos[self.qadr[2]]
        error=angle_error(heading,current_heading)
        yaw_step=np.clip(angle_error(heading,self.target[2]),-0.8*m.opt.timestep,0.8*m.opt.timestep)
        self.target[2]+=yaw_step
        # Rotate before translation at corners. Targets never jump to a waypoint.
        if abs(error)<0.18:
            target_world=self.initial_position+self.basis@self.target[:2]
            target_delta=destination-target_world
            target_distance=np.linalg.norm(target_delta)
            desired=target_world+target_delta/max(target_distance,1e-9)*min(target_distance,self.speed*m.opt.timestep)
            self.target[:2]=self.basis.T@(desired-self.initial_position)
            self.moving=True
        else:
            if self.moving:self.target[:2]=d.qpos[self.qadr[:2]]
            self.moving=False
        d.ctrl[self.actuators]=self.target
        mujoco.mj_step(m,d)
        self.distance+=float(np.linalg.norm(self.xy-old))
        a,b=self.route[self.index-1],self.route[self.index]
        ab=b-a;t=np.clip(np.dot(self.xy-a,ab)/max(1e-9,np.dot(ab,ab)),0,1)
        deviation=float(np.linalg.norm(self.xy-(a+t*ab)))
        self.max_error=max(self.max_error,deviation)
        for contact in d.contact:
            if contact.geom1 in self.obstacle_ids or contact.geom2 in self.obstacle_ids:
                self.contacts+=1
                self.halted=True
        if not np.isfinite(d.qpos).all():
            raise RuntimeError('仿真出现非有限状态，已停止')


def main():
    p=argparse.ArgumentParser(description='W1 六楼真实走廊 MuJoCo 巡航演示')
    p.add_argument('--speed',type=float,default=.5)
    p.add_argument('--headless',action='store_true',help='无窗口跑完整条路线并输出验收结果')
    p.add_argument('--camera-gate',action='store_true',help='启用人脸大小停走，并自动启动摄像头')
    p.add_argument('--external-camera',action='store_true',help='复用已经运行的 follower.py，不占用第二路摄像头')
    p.add_argument('--camera',type=int,default=0)
    p.add_argument('--near-ratio',type=float,default=.10)
    p.add_argument('--far-ratio',type=float,default=.08)
    p.add_argument('--max-steps',type=int,default=100000)
    args=p.parse_args()
    if not math.isfinite(args.speed) or not 0<args.speed<=1:p.error('速度须在 0 到 1 米/秒之间')
    if not 0<args.far_ratio<args.near_ratio<=1:p.error('比例需要满足 0 < far-ratio < near-ratio <= 1')
    if args.headless and args.camera_gate and not args.external_camera:
        p.error('无窗口测试读取外部信号时请同时使用 --external-camera')
    nav=FloorNavigation();pixels=nav.demo_route();model_path,info=export_model(nav,pixels)
    # The physical footprint is 0.39 m; planning uses 0.46 m for tracking margin.
    footprint_check=FloorNavigation(radius=.40)
    drive=RoadDrive(model_path,[nav.world(point) for point in pixels],args.speed)
    print(f'W1-F6：路线 {info["length_m"]:.1f} 米，{len(pixels)} 个路线节点。',flush=True)
    print('空格暂停/继续，F 跟随视角，O 俯视 W1。'+('已启用摄像头人脸大小停走。' if args.camera_gate else '本次为无摄像头道路演示。'),flush=True)
    camera=None
    if args.camera_gate and not args.external_camera:
        from follower import write_status
        write_status(ROOT/'follower_status.json','starting',[],None)
        camera=subprocess.Popen([sys.executable,str(ROOT/'follower.py'),'--camera',str(args.camera),
                    '--near-ratio',str(args.near_ratio),'--far-ratio',str(args.far_ratio)],cwd=ROOT)
    state={'paused':False,'follow':True,'camera':args.camera_gate}
    def key(code):
        if code==32:state['paused']=not state['paused']
        elif code in (ord('F'),ord('f')):state['follow']=True
        elif code in (ord('O'),ord('o')):state['follow']=False
    samples=[];failures=0
    def step():
        nonlocal failures
        allowed=not state['paused'] and (not state['camera'] or read_motion_signal(ROOT/'follower_status.json'))
        drive.step_route(allowed)
        pixel=nav.pixel(drive.xy)
        if not footprint_check.segment_safe(pixel,pixel):
            failures+=1;drive.halted=True
        if len(samples)==0 or drive.data.time-samples[-1]['time']>=.5:
            samples.append({'time':float(drive.data.time),'x':float(drive.xy[0]),'y':float(drive.xy[1]),'heading':float(drive.initial_heading+drive.data.qpos[drive.qadr[2]])})
        return allowed
    if args.headless:
        for _ in range(args.max_steps):
            step()
            if drive.finished or drive.halted:break
        for _ in range(100):drive.step_route(False)
    else:
        import mujoco.viewer
        try:
            with mujoco.viewer.launch_passive(drive.model,drive.data,key_callback=key) as viewer:
                viewer.cam.azimuth=90;viewer.cam.elevation=-55;viewer.cam.distance=12
                previous=''
                while viewer.is_running():
                    started=time.monotonic()
                    if camera is not None and camera.poll() is not None:
                        print('摄像头窗口已关闭，结束联动演示。',flush=True)
                        break
                    with viewer.lock():
                        allowed=step()
                        if state['follow']:
                            viewer.cam.lookat[:]=[*drive.xy,.55]
                        else:
                            viewer.cam.lookat[:]=[5,-72,0];viewer.cam.distance=95;viewer.cam.elevation=-88
                        label='碰撞/越界停车' if drive.halted else ('路线完成' if drive.finished else ('巡航中 MOVING' if allowed else ('手动暂停' if state['paused'] else '等待访客 WAITING')))
                        running=allowed and not drive.finished and not drive.halted
                        viewer.user_scn.ngeom=1
                        mujoco.mjv_initGeom(viewer.user_scn.geoms[0],mujoco.mjtGeom.mjGEOM_SPHERE,
                            np.array([.09,.09,.09]),np.array([*drive.xy,2.0]),np.eye(3).ravel(),
                            np.array([.1,.9,.2,1] if running else [.95,.15,.1,1]))
                        if label!=previous:print(label,flush=True);previous=label
                    viewer.sync()
                    atomic_json(OUTPUT/'live_status.json',{'updated_at_unix':time.time(),'state':label,'position_m':drive.xy.tolist(),
                                'position_px':nav.pixel(drive.xy).tolist(),'waypoint':drive.index,'distance_m':drive.distance,
                                'camera_gate':state['camera'],'can_move':bool(running)})
                    remaining=drive.model.opt.timestep-(time.monotonic()-started)
                    if remaining>0:time.sleep(remaining)
        except KeyboardInterrupt:
            pass
        finally:
            if camera is not None:
                if camera.poll() is None:camera.terminate()
                try:camera.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    camera.kill();camera.wait()
                from follower import write_status
                write_status(ROOT/'follower_status.json','stopped',[],None)
    result={'finished':drive.finished,'halted':drive.halted,'source_scene':nav.scene['id'],'floor':nav.scene['floor'],
            'planned_length_m':info['length_m'],'actual_distance_m':drive.distance,'simulation_seconds':float(drive.data.time),
            'obstacle_contacts':drive.contacts,'off_corridor_samples':failures,'max_cross_track_error_m':drive.max_error,
            'final_speed_mps':float(np.linalg.norm(drive.data.qvel[drive.dadr[:2]])),
            'reached_waypoint':drive.index,'total_waypoints':len(drive.route),'samples':samples}
    atomic_json(OUTPUT/('validation.json' if args.headless else 'session.json'),result)
    print(json.dumps({k:v for k,v in result.items() if k!='samples'},ensure_ascii=False,indent=2),flush=True)
    if args.headless and (not drive.finished or drive.halted):raise SystemExit(1)


if __name__=='__main__':main()
