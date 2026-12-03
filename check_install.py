#!/usr/bin/env python3
"""Check relocated release assets and optionally run real MuJoCo/HTTP without a Key."""
import argparse
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import urllib.request

ROOT=Path(__file__).resolve().parent


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--smoke-test',action='store_true',help='实际加载地图和机器人，并验证本机 HTTP 接口；不调用云 API')
    parser.add_argument('--devices',action='store_true',help='额外检查摄像头、扬声器、麦克风与回声消除')
    args=parser.parse_args();failures=[]
    def check(ok,message):
        print(('OK   ' if ok else 'FAIL ')+message)
        if not ok:failures.append(message)
    check(sys.version_info>=(3,12),'Python >= 3.12（迁移包固定使用 3.13）')
    for module in ['numpy','cv2','mujoco','requests','mapbox_earcut','shapely','tkinter']:
        try:importlib.import_module(module);check(True,'导入 '+module)
        except Exception as exc:check(False,'导入 '+module+'：'+str(exc))
    for file in ['platform/dist/index.html','platform/dist/app.js','platform/dist/style.css',
                 'platform/vendor/three/build/three.module.js','platform/vendor/three/build/three.core.js',
                 'platform/vendor/three/examples/jsm/controls/OrbitControls.js',
                 'maps/USTValley/public/maps/world.json','maps/USTValley/public/maps/floor-west-f6.png',
                 'robot/astribot_descriptions/mjcf/astribot_s1_mjcf/astribot_s1_with_gripper.xml',
                 'models/face_detection_yunet_2023mar.onnx','routes/w1_user_tour.json','exhibits/tour/stations.json']:
        check((ROOT/file).is_file(),'资源 '+file)
    for command in ['pactl','paplay','parecord']:
        check(bool(shutil.which(command)),'音频工具 '+command+'（缺失时运行 bash setup_ubuntu.sh --system-deps）')
    if failures:return 1
    if args.devices:
        import cv2
        from voice_interrupt import EchoAudio
        camera=cv2.VideoCapture(0)
        try:ok,frame=camera.read();check(ok and frame is not None,'摄像头 0 可读；请先关闭其他占用程序')
        finally:camera.release()
        for kind in ['sink','source']:
            result=subprocess.run(['pactl','get-default-'+kind],capture_output=True,text=True)
            check(result.returncode==0,'默认音频 '+kind+'：'+result.stdout.strip())
        audio=EchoAudio()
        try:check(audio.prepare(),'语音打断回声消除：'+audio.error)
        finally:audio.close()
    if args.smoke_test:
        from guide_core import DeepSeek
        from platform_runtime import TourPlatform,handler_for
        from http.server import ThreadingHTTPServer
        platform=TourPlatform(DeepSeek(''),resume=False,camera=False)
        server=None
        try:
            platform.reset_tour()
            state=platform.status()
            check(state['active_stop'] is None and state['distance_m']==0,'真实仿真位于路线起点')
            server=ThreadingHTTPServer(('127.0.0.1',0),handler_for(platform,0))
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            url=f'http://127.0.0.1:{server.server_port}'
            for route in ['/','/app.js','/api/state','/vendor/three/build/three.module.js',
                          '/vendor/three/build/three.core.js','/vendor/three/examples/jsm/controls/OrbitControls.js']:
                with urllib.request.urlopen(url+route,timeout=20) as response:
                    content=response.read();check(response.status==200 and bool(content),'HTTP '+route)
            print('模型几何体：',platform.drive.model.ngeom,'路线节点：',len(platform.drive.route),'点位：',len(platform.drive.stops))
        finally:
            if server:server.shutdown();server.server_close()
            platform.close()
    print('检查完成：'+('全部通过' if not failures else str(len(failures))+' 项失败'))
    return int(bool(failures))


if __name__=='__main__':raise SystemExit(main())
