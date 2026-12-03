#!/usr/bin/env python3
"""Local web platform backed by the real MuJoCo, camera and audio devices."""
import argparse
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit

import mujoco
import numpy as np

from follow_sim import ROOT, read_motion_signal
from guide_core import fresh_json
from llm_upper import GeneratedUpperBody
from platform_audio import AudioDevices
from platform_scene import export_scene, vector_map
from tour_dialogue import load_tour_stations
from tour_speech import SpeechInteraction
from tour_ui import configure_client
from user_tour import TourDrive
from w1_tour import prepare_tour


class TourPlatform:
    def __init__(self,client,resume=False,camera=True,camera_index=0):
        self.client=client;self.closed=threading.Event();self.lock=threading.RLock()
        self.tour=prepare_tour();self.nav=self.tour['nav']
        self.footprint=prepare_tour(radius=.40,export=False)['nav']
        self.drive=TourDrive(self.tour['model_path'],[self.nav.world(p) for p in self.tour['route']],self.tour['stops'],.4)
        self.initial_qpos=self.drive.data.qpos.copy()
        self.initial_ctrl=self.drive.data.ctrl.copy()
        self.run_id=0
        self.stations=load_tour_stations()
        if resume:
            saved=ROOT/'runtime/platform_resume.json'
            try:
                sid=json.loads(saved.read_text()).get('active_stop')
                stop=next(s for s in self.drive.stops if s['id']==sid)
                xy=self.nav.world(stop['position_px'])
                # Set the initial simulation state once, retaining the same world coordinates.
                self.drive.data.qpos[self.drive.qadr[:2]]=self.drive.basis.T@(xy-self.drive.initial_position)
                self.drive.target[:]=self.drive.data.qpos[self.drive.qadr]
                self.drive.index=stop['route_index'];self.drive.holding=stop
                self.drive.completed=[s['id'] for s in self.drive.stops if s['route_index']<stop['route_index']]
                mujoco.mj_forward(self.drive.model,self.drive.data)
            except (OSError,ValueError,TypeError,StopIteration):pass
        self.upper=GeneratedUpperBody(self.drive)
        self.interaction=SpeechInteraction(client,self.upper,barge_in=True)
        self.audio=AudioDevices()
        self.paused=True;self.camera_gate=camera;self.camera_process=None
        self.commands=[];self.off_route=0
        self.scene=export_scene(self.drive,self.tour);self.scene['map']=vector_map(self.tour)
        self.scene['station_topics']=[{'id':s['id'],'title':s['title']} for s in self.stations.values()]
        if camera:
            self.camera_process=subprocess.Popen([sys.executable,str(ROOT/'follower.py'),'--no-window','--camera',str(camera_index),
                '--preview-file',str(ROOT/'runtime/platform_camera.jpg')],cwd=ROOT,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        threading.Thread(target=self._physics,daemon=True).start()

    def _physics(self):
        while not self.closed.is_set():
            tick=time.monotonic()
            with self.lock:
                d=self.drive
                self.upper.step(bool(d.holding and d.ready))
                enabled=not self.paused and (not self.camera_gate or read_motion_signal(ROOT/'follower_status.json'))
                d.step_route(enabled)
                if d.holding and d.ready and not self.paused:
                    self.interaction.start(d.holding['id'])
                    if self.interaction.depart_ready and self.upper.done:
                        if d.confirm_continue():self.interaction.finish_departure()
                pixel=self.nav.pixel(d.xy)
                if not self.footprint.segment_safe(pixel,pixel):self.off_route+=1;d.halted=True
            self.closed.wait(max(0,self.drive.model.opt.timestep-(time.monotonic()-tick)))

    def status(self):
        devices=self.audio.status()
        with self.lock:
            d=self.drive;dialogue=self.interaction.snapshot()
            camera=fresh_json(ROOT/'follower_status.json') or {'state':'stale','face_widths_px':[]}
            can_move=not self.paused and not d.holding and not d.finished and not d.halted and (not self.camera_gate or read_motion_signal(ROOT/'follower_status.json'))
            geoms=[{'id':i,'p':np.round(d.data.geom_xpos[i],5).tolist(),'r':np.round(d.data.geom_xmat[i],6).tolist()} for i in self.scene['dynamic_ids']]
            phase='paused' if self.paused else ('error' if d.halted else ('finished' if d.finished else ('interacting' if d.holding else ('moving' if can_move else 'waiting'))))
            active=d.holding['id'] if d.holding else None
            journal=[{'role':e['role'],'station':e['station'],'text':e['text'],'time':e['time']} for e in self.interaction.journal[-30:]]
            return {'updated_at':time.time(),'phase':phase,'paused':self.paused,'can_move':bool(can_move),
                'robot_position':[*d.xy.tolist(),.097],'robot_heading':float(d.initial_heading+d.data.qpos[d.qadr[2]]),
                'robot_pixels':self.nav.pixel(d.xy).tolist(),'geometries':geoms,
                'active_stop':active,'completed_stops':d.completed,'distance_m':round(d.distance,1),
                'route_length_m':round(self.tour['info']['length_m'],1),'ready_for_interaction':d.ready,
                'dialogue':dialogue,'journal':journal,'camera':camera,'camera_gate':self.camera_gate,
                'audio':devices,'model':self.client.model,'api_configured':bool(self.client.key),
                'physics':'MuJoCo','route_revision':self.tour['spec'].get('revision',1),'run_id':self.run_id}

    def reset_tour(self):
        """A new page starts a fresh simulation, without leaving old speech jobs alive."""
        with self.lock:
            self.paused=True
            interaction=self.interaction
            with interaction.lock:
                interaction.reset()
                interaction.text='已回到路线起点，点击开始导览。'
                interaction.heard='';interaction.error='';interaction.pending_confirm=False
                interaction.journal=[];interaction.conversation.histories={}
            d=self.drive
            mujoco.mj_resetData(d.model,d.data)
            d.data.qpos[:]=self.initial_qpos;d.data.ctrl[:]=self.initial_ctrl
            mujoco.mj_forward(d.model,d.data)
            d.target[:]=d.data.qpos[d.qadr];d.moving=False
            d.index=1;d.finished=False;d.halted=False
            d.distance=0.;d.contacts=0;d.max_error=0.;d.start_time=0.;d.last_sim_time=0.
            d.completed=[];d.holding=None;d.ready=False;d.stable_since=None;d.stop_records=[]
            with self.upper.lock:
                self.upper.current[:]=self.upper.rest
                self.upper.motion={'type':'rest'};self.upper.done=True
            self.off_route=0;self.run_id+=1
            return {'ok':True,'run_id':self.run_id}

    def action(self,data):
        action=data.get('action')
        if action=='restart':return self.reset_tour()
        if action=='speaker_test':return {'ok':self.audio.speaker_test(self.client,self.interaction)}
        if action=='microphone':
            enabled=bool(data.get('enabled'));self.audio.set_enabled(enabled);self.interaction.microphone_enabled=enabled
            if not enabled and self.interaction.phase in ('interrupting','transcribing'):
                self.interaction.voice_input_failed(self.interaction.generation)
            return {'ok':True,'enabled':enabled}
        with self.lock:
            if action=='toggle_pause':self.paused=not self.paused;return {'ok':True,'paused':self.paused}
            if action=='question':return {'ok':self.interaction.submit(str(data.get('text',''))[:2000])}
            if action=='continue':return {'ok':self.interaction.manual_continue()}
            if action=='retry':self.interaction.retry();return {'ok':True}
            if action=='replay':return {'ok':self.interaction.replay()}
            if action=='camera_gate':self.camera_gate=bool(data.get('enabled'));return {'ok':True}
        raise ValueError('未知操作')

    def close(self):
        self.paused=True;self.closed.set();self.interaction.close();self.audio.close()
        if self.camera_process and self.camera_process.poll() is None:
            self.camera_process.terminate()
            try:self.camera_process.wait(timeout=3)
            except subprocess.TimeoutExpired:self.camera_process.kill();self.camera_process.wait()


def handler_for(platform,port):
    root=ROOT/'platform/dist'
    three=ROOT/'platform/vendor/three'
    if not three.exists():three=ROOT/'maps/USTValley/node_modules/three'
    compressed_scene=gzip.compress(json.dumps(platform.scene,separators=(',',':')).encode())
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def respond(self,data,status=200,content_type='application/json',gzip_data=False):
            if not isinstance(data,bytes):data=json.dumps(data,ensure_ascii=False).encode()
            self.send_response(status);self.send_header('Content-Type',content_type)
            self.send_header('Content-Length',str(len(data)));self.send_header('Cache-Control','no-store')
            self.send_header('X-Content-Type-Options','nosniff')
            if gzip_data:self.send_header('Content-Encoding','gzip')
            self.end_headers();self.wfile.write(data)
        def do_GET(self):
            path=urlsplit(self.path).path
            try:
                if path=='/api/state':return self.respond(platform.status())
                if path=='/api/scene':return self.respond(compressed_scene,gzip_data=True)
                if path=='/api/camera':
                    p=ROOT/'runtime/platform_camera.jpg'
                    return self.respond(p.read_bytes(),content_type='image/jpeg') if p.exists() else self.respond({},404)
                if path.startswith('/vendor/three/'):
                    target=(three/path.removeprefix('/vendor/three/')).resolve()
                    if not target.is_relative_to(three.resolve()):return self.respond({},403)
                else:
                    target=(root/('index.html' if path=='/' else path.lstrip('/'))).resolve()
                    if not target.is_relative_to(root.resolve()):return self.respond({},403)
                return self.respond(target.read_bytes(),content_type=mimetypes.guess_type(str(target))[0] or 'application/octet-stream')
            except FileNotFoundError:self.respond({'error':'not found'},404)
            except (BrokenPipeError,ConnectionResetError):pass
        def do_POST(self):
            origin=self.headers.get('Origin')
            if origin and origin not in (f'http://127.0.0.1:{port}',f'http://localhost:{port}'):return self.respond({'error':'origin denied'},403)
            if urlsplit(self.path).path!='/api/action':return self.respond({},404)
            if 'application/json' not in self.headers.get('Content-Type',''):return self.respond({'error':'JSON required'},415)
            try:
                length=int(self.headers.get('Content-Length',0))
                if not 0<length<20000:return self.respond({},413)
                payload=json.loads(self.rfile.read(length))
                if not isinstance(payload,dict):raise ValueError('无效请求')
                self.respond(platform.action(payload))
            except (ValueError,TypeError):self.respond({'ok':False,'error':'无效操作或数据'},400)
    return Handler


def main():
    p=argparse.ArgumentParser(description='本机机器人导览平台')
    p.add_argument('--port',type=int,default=8092);p.add_argument('--no-camera',action='store_true')
    p.add_argument('--camera',type=int,default=0,help='摄像头设备编号，默认 0')
    start=p.add_mutually_exclusive_group()
    start.add_argument('--from-start',dest='resume',action='store_false',help='从路线起点开始（默认）')
    start.add_argument('--resume',dest='resume',action='store_true',help='恢复到已保存的讲解点')
    p.set_defaults(resume=False);args=p.parse_args()
    client=configure_client()
    if client is None:return
    platform=TourPlatform(client,resume=args.resume,camera=not args.no_camera,camera_index=args.camera)
    server=ThreadingHTTPServer(('127.0.0.1',args.port),handler_for(platform,args.port))
    print(f'Local robot platform: http://127.0.0.1:{args.port}',flush=True)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();platform.close()


if __name__=='__main__':main()
