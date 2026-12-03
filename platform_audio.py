"""Actual PulseAudio speaker and microphone access for the local platform."""
import json
import selectors
import signal
import subprocess
import threading
import time
import numpy as np

from guide_core import ROOT


def command(*args):
    return subprocess.run(list(args),capture_output=True,text=True,check=True,timeout=5).stdout.strip()


class AudioDevices:
    def __init__(self):
        self.enabled=True;self.level=0.;self.peak=0.;self.closed=threading.Event();self.process=None
        self.cache={};self.cache_at=0;self.test_state='idle';self.test_message='';self.test_busy=False
        threading.Thread(target=self._meter,daemon=True).start()

    def status(self):
        if time.monotonic()-self.cache_at>2:
            try:
                sinks=json.loads(command('pactl','--format=json','list','sinks'))
                sources=json.loads(command('pactl','--format=json','list','sources'))
                sink_name=command('pactl','get-default-sink');source_name=command('pactl','get-default-source')
                sink=next(x for x in sinks if x['name']==sink_name);source=next(x for x in sources if x['name']==source_name)
                def volume(d):return round(np.mean([v['value'] for v in d['volume'].values()])/65536*100)
                self.cache={'speaker':sink['description'],'microphone':source['description'],'speaker_muted':sink['mute'],
                            'microphone_muted':source['mute'],'speaker_volume':volume(sink),'microphone_volume':volume(source),'available':True}
            except Exception:self.cache={'available':False,'speaker':'未连接','microphone':'未连接'}
            self.cache_at=time.monotonic()
        return dict(self.cache,microphone_enabled=self.enabled,level=round(self.level,3),peak=round(self.peak,3),
                    test_state=self.test_state,test_message=self.test_message)

    def _meter(self):
        while not self.closed.is_set():
            if not self.enabled:self.level=0;self.closed.wait(.1);continue
            selector=selectors.DefaultSelector()
            try:
                self.process=subprocess.Popen(['parecord','--raw','--format=s16le','--rate=16000','--channels=1'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
                selector.register(self.process.stdout,selectors.EVENT_READ)
                while self.enabled and not self.closed.is_set() and self.process.poll() is None:
                    if not selector.select(.1):continue
                    data=self.process.stdout.read(3200)
                    if len(data)<2:continue
                    samples=np.frombuffer(data[:len(data)//2*2],dtype='<i2').astype(float)
                    rms=float(np.sqrt(np.mean(samples*samples)))
                    self.level=min(1.,rms/2200);self.peak=max(self.level,self.peak*.985)
            except Exception:self.level=0;self.closed.wait(.3)
            finally:
                selector.close()
                if self.process and self.process.poll() is None:
                    self.process.terminate()
                    try:self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:self.process.kill();self.process.wait()
                if self.process and self.process.stdout:self.process.stdout.close()

    def set_enabled(self,enabled):
        self.enabled=bool(enabled)
        if not self.enabled and self.process and self.process.poll() is None:self.process.terminate()

    def speaker_test(self,client,interaction=None):
        if self.test_busy:return False
        if interaction and interaction.phase in ('speaking','synthesizing','generating'):return False
        self.test_busy=True;self.test_state='testing';self.test_message='正在通过电脑扬声器播放测试语音…'
        def work():
            previous=interaction.microphone_enabled if interaction else True
            try:
                if interaction:interaction.microphone_enabled=False
                command('pactl','set-sink-mute','@DEFAULT_SINK@','0')
                if self.status().get('speaker_volume',0)<10:command('pactl','set-sink-volume','@DEFAULT_SINK@','45%')
                path=ROOT/'runtime/platform_speaker_test.wav'
                client.synthesize('扬声器连接正常。讲解结束后，请直接通过麦克风向我提问。',path)
                subprocess.run(['paplay',str(path)],check=True,timeout=40)
                self.test_state='success';self.test_message='电脑扬声器测试语音已播放完成。'
            except Exception:
                self.test_state='error';self.test_message='测试播放失败，请检查输出设备或网络。'
            finally:
                time.sleep(.5)
                if interaction:interaction.microphone_enabled=previous
                self.cache_at=0;self.test_busy=False
        threading.Thread(target=work,daemon=True).start();return True

    def close(self):
        self.closed.set();self.set_enabled(False)
