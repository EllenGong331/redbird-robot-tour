#!/usr/bin/env python3
"""Cropped W1 guided tour with explicit interaction stops and camera gating."""
import argparse
import json
import subprocess
import sys
import time

import mujoco
import numpy as np

from follow_sim import ROOT, read_motion_signal
from guide_core import atomic_json
from w1_tour import prepare_tour, TOUR_OUTPUT
from w1_patrol import RoadDrive


class TourDrive(RoadDrive):
    def __init__(self, model, route, stops, speed=.4):
        super().__init__(model,route,speed)
        self.stops=stops
        self.completed=[]
        self.holding=None
        self.stable_since=None
        self.ready=False
        self.stop_records=[]

    def step_route(self,enabled=True):
        if self.data.time<self.last_sim_time-1e-6:
            self.completed=[];self.holding=None;self.ready=False;self.stable_since=None;self.stop_records=[]
        if self.holding is None:
            for stop in self.stops:
                if stop['id'] not in self.completed and self.index==stop['route_index']:
                    if np.linalg.norm(self.xy-self.route[self.index])<.035:
                        self.holding=stop;self.stable_since=None
                        break
        if self.holding is not None:
            super().step_route(False)
            stable=np.linalg.norm(self.data.qvel[self.dadr])<.005
            if stable and self.stable_since is None:self.stable_since=self.data.time
            if not stable:self.stable_since=None
            self.ready=self.stable_since is not None and self.data.time-self.stable_since>=.3
            return
        self.ready=False
        super().step_route(enabled)

    def confirm_continue(self):
        if self.holding is None or not self.ready:return False
        self.stop_records.append({'id':self.holding['id'],'arrival_time':float(self.stable_since),
            'confirmed_time':float(self.data.time),'position_m':self.xy.tolist(),
            'position_error_m':float(np.linalg.norm(self.xy-self.route[self.index])),
            'speed_at_confirm_mps':float(np.linalg.norm(self.data.qvel[self.dadr[:2]]))})
        self.completed.append(self.holding['id'])
        self.holding=None;self.stable_since=None;self.ready=False
        return True


def main():
    p=argparse.ArgumentParser(description='橙圈裁剪区域、红线顺序、六个黄点停车交互')
    p.add_argument('--headless',action='store_true',help='自动逐站确认，仅用于物理验收')
    p.add_argument('--no-camera',action='store_true',help='只查看路线，不启用摄像头')
    p.add_argument('--external-camera',action='store_true')
    p.add_argument('--camera',type=int,default=0)
    p.add_argument('--speed',type=float,default=.4)
    p.add_argument('--max-steps',type=int,default=160000)
    p.add_argument('--speech',action='store_true',help='到站自动调用 DeepSeek 讲解、生成上肢动作并进行语音问答')
    p.add_argument('--style',choices=['生动易懂','专业深入'],default='生动易懂')
    p.add_argument('--no-captions',action='store_true')
    p.add_argument('--vad-threshold',type=float,default=250,help='麦克风语音活动 RMS 阈值')
    args=p.parse_args()
    if not np.isfinite(args.speed) or not 0<args.speed<=1:p.error('速度需要在 0 到 1 米/秒之间')
    if not np.isfinite(args.vad_threshold) or args.vad_threshold<=0:p.error('语音阈值必须为正数')
    if args.headless and args.speech:p.error('物理自动验收不调用真实云端语音服务')
    client=None
    if args.speech:
        from tour_ui import configure_client
        client=configure_client()
        if client is None:return
    tour=prepare_tour();nav=tour['nav'];route=tour['route'];output=TOUR_OUTPUT
    footprint=prepare_tour(radius=.40,export=False)['nav']
    drive=TourDrive(tour['model_path'],[nav.world(point) for point in route],tour['stops'],args.speed)
    upper=interaction=captions=None
    if args.speech:
        from llm_upper import GeneratedUpperBody
        from tour_speech import SpeechInteraction
        upper=GeneratedUpperBody(drive)
        interaction=SpeechInteraction(client,upper,args.style,args.vad_threshold,barge_in=True)
        if not args.no_captions:
            from tour_ui import TourCaptions
            captions=TourCaptions(interaction)
    camera=None
    if not args.headless and not args.no_camera and not args.external_camera:
        from follower import write_status
        write_status(ROOT/'follower_status.json','starting',[],None)
        camera=subprocess.Popen([sys.executable,str(ROOT/'follower.py'),'--camera',str(args.camera)],cwd=ROOT)
    state={'paused':False,'follow':True,'confirm':False}
    violations=0;samples=[]
    print(f"已载入用户路线：{tour['info']['length_m']:.1f} 米，交互点 P1 → P2 → P3 → P4 → P5 → P6。",flush=True)
    print('到站自动讲解并聆听问题；明确说没有其他问题后继续。按 R 重试。' if interaction else '黄点停稳后按 N 或 Enter 确认交互结束。',flush=True)
    print('空格暂停；F 跟随；O 俯视裁剪区域。',flush=True)
    def key(code):
        if code==32:state['paused']=not state['paused']
        elif code in (ord('F'),ord('f')):state['follow']=True
        elif code in (ord('O'),ord('o')):state['follow']=False
        elif code in (ord('N'),ord('n'),257):state['confirm']=True
        elif code in (ord('R'),ord('r')) and interaction:interaction.retry()
        elif code in (ord('T'),ord('t')) and captions:captions.root.deiconify()
    def step():
        nonlocal violations
        if interaction and drive.data.time<drive.last_sim_time-1e-6:interaction.reset()
        if upper:upper.step(bool(drive.holding and drive.ready))
        allowed=not state['paused'] and (args.headless or args.no_camera or read_motion_signal(ROOT/'follower_status.json'))
        drive.step_route(allowed)
        if interaction and drive.holding and drive.ready:
            interaction.start(drive.holding['id'])
            if interaction.depart_ready and upper.done:
                if drive.confirm_continue():interaction.finish_departure()
        if not footprint.segment_safe(nav.pixel(drive.xy),nav.pixel(drive.xy)):
            violations+=1;drive.halted=True
        if state['confirm']:
            if interaction:interaction.manual_continue()
            else:drive.confirm_continue()
            state['confirm']=False
        if len(samples)==0 or drive.data.time-samples[-1]['time']>=.5:
            samples.append({'time':float(drive.data.time),'position':drive.xy.tolist(),'stop':drive.holding['id'] if drive.holding else None})
        return allowed
    try:
        if args.headless:
            for _ in range(args.max_steps):
                step()
                if drive.ready and drive.data.time-drive.stable_since>=1.0:drive.confirm_continue()
                if drive.finished or drive.halted:break
            for _ in range(100):drive.step_route(False)
        else:
            import mujoco.viewer
            bounds=tour['region'].bounds
            center=nav.world(((bounds[0]+bounds[2])/2,(bounds[1]+bounds[3])/2))
            with mujoco.viewer.launch_passive(drive.model,drive.data,key_callback=key) as viewer:
                viewer.cam.distance=11;viewer.cam.azimuth=90;viewer.cam.elevation=-55
                last_label=''
                while viewer.is_running():
                    started=time.monotonic()
                    if camera is not None and camera.poll() is not None:break
                    with viewer.lock():
                        allowed=step()
                        if state['follow']:viewer.cam.lookat[:]=[*drive.xy,.55]
                        else:
                            viewer.cam.lookat[:]=[*center,0];viewer.cam.distance=155;viewer.cam.elevation=-88
                        if drive.halted:label='安全停车：碰撞或超出通行区域'
                        elif drive.holding:
                            if interaction and drive.ready:label=f"{drive.holding['id']} · {interaction.snapshot()['phase']}"
                            else:label=f"{drive.holding['id']}：等待讲解 / 交互，结束后按 N" if drive.ready else f"{drive.holding['id']}：正在停稳"
                        elif drive.finished:label='导览路线结束'
                        else:label='沿红线前进 MOVING' if allowed else '等待访客 WAITING'
                        running=allowed and not drive.holding and not drive.finished and not drive.halted
                        rgba=[1,.8,.05,1] if drive.holding else ([.1,.9,.2,1] if running else [.95,.15,.1,1])
                        if interaction and drive.holding:
                            phase=interaction.snapshot()['phase']
                            if phase=='listening':rgba=[.05,.75,1,1]
                            elif phase=='speaking':rgba=[.7,.25,1,1]
                        viewer.user_scn.ngeom=1
                        mujoco.mjv_initGeom(viewer.user_scn.geoms[0],mujoco.mjtGeom.mjGEOM_SPHERE,
                            np.array([.09,.09,.09]),np.array([*drive.xy,2.0]),np.eye(3).ravel(),np.array(rgba))
                        if label!=last_label:print(label,flush=True);last_label=label
                    viewer.sync()
                    if captions:captions.update()
                    atomic_json(output/'live_status.json',{'updated_at_unix':time.time(),'state':label,
                        'camera_gate':not args.no_camera,'can_move':bool(running),'position_px':nav.pixel(drive.xy).tolist(),
                        'position_m':drive.xy.tolist(),'active_stop':drive.holding['id'] if drive.holding else None,
                        'ready_for_interaction':drive.ready,'completed_stops':drive.completed,
                        'knowledge_status':'six_station_topics_configured' if interaction else 'awaiting_user_exhibit_material',
                        'dialogue':interaction.snapshot() if interaction else None})
                    remaining=drive.model.opt.timestep-(time.monotonic()-started)
                    if remaining>0:time.sleep(remaining)
    except KeyboardInterrupt:pass
    finally:
        if interaction:interaction.close()
        if captions:captions.close()
        if camera is not None:
            if camera.poll() is None:camera.terminate()
            try:camera.wait(timeout=3)
            except subprocess.TimeoutExpired:camera.kill();camera.wait()
            from follower import write_status
            write_status(ROOT/'follower_status.json','stopped',[],None)
    result={'finished':drive.finished,'halted':drive.halted,'length_m':tour['info']['length_m'],
        'simulation_seconds':float(drive.data.time),'completed_stops':drive.completed,'stop_records':drive.stop_records,
        'obstacle_contacts':drive.contacts,'off_route_samples':violations,'max_cross_track_error_m':drive.max_error,
        'samples':samples}
    atomic_json(output/('validation.json' if args.headless else 'session.json'),result)
    print(json.dumps({k:v for k,v in result.items() if k!='samples'},ensure_ascii=False,indent=2),flush=True)
    if args.headless and (not drive.finished or drive.halted or len(drive.completed)!=6):raise SystemExit(1)


if __name__=='__main__':main()
