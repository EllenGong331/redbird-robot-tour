"""Continuous local echo-cancelled speech capture for tour interruptions."""
from collections import deque
import json
import queue
import selectors
import subprocess
import threading
import wave

import numpy as np

from guide_core import ROOT


class EchoAudio:
    source='redbird_voice_input'
    sink='redbird_voice_output'

    def __init__(self):
        self.module=None;self.ready=False;self.error=''

    def prepare(self):
        try:
            modules=json.loads(subprocess.check_output(['pactl','--format=json','list','modules'],text=True,timeout=5))
            existing=any(m['name']=='module-echo-cancel' and 'source_name='+self.source in m.get('argument','')
                         and 'sink_name='+self.sink in m.get('argument','') for m in modules)
            if not existing:
                master=subprocess.check_output(['pactl','get-default-sink'],text=True,timeout=5).strip()
                sources=subprocess.check_output(['pactl','get-default-source'],text=True,timeout=5).strip()
                sinks=json.loads(subprocess.check_output(['pactl','--format=json','list','sinks'],text=True,timeout=5))
                saved_volume=next(iter(next(s for s in sinks if s['name']==master)['volume'].values()))['value']
                self.module=int(subprocess.check_output(['pactl','load-module','module-echo-cancel',
                    'source_name='+self.source,'sink_name='+self.sink,'source_master='+sources,'sink_master='+master,
                    'aec_method=webrtc','rate=16000','channels=1'],
                    text=True,timeout=8).strip())
                # Flat-volume PulseAudio setups can otherwise raise the real speaker
                # to the virtual sink's initial 100% when it starts playing.
                for sink in (self.sink,master):
                    subprocess.run(['pactl','set-sink-volume',sink,str(saved_volume)],check=True,capture_output=True,timeout=5)
            self.ready=True;self.error=''
        except (OSError,ValueError,KeyError,StopIteration,TypeError,subprocess.SubprocessError):
            self.error='回声消除未连接，讲解中语音打断暂不可用；可用文字打断或讲完后提问。'
        return self.ready

    def close(self):
        if self.module is not None:
            try:subprocess.run(['pactl','unload-module',str(self.module)],capture_output=True,timeout=5)
            except (OSError,subprocess.SubprocessError):pass
            self.module=None
        self.ready=False


class UtteranceDetector:
    """20 ms frames, a short lead-in and sustained voice onset avoid clicks."""
    def __init__(self,threshold=250):
        self.threshold=threshold;self.noise=30.;self.reset()

    def reset(self):
        self.pre=deque(maxlen=15);self.chunks=[];self.active=0;self.silent=0;self.voiced=False

    def feed(self,chunk):
        samples=np.frombuffer(chunk,dtype='<i2').astype(float)
        rms=float(np.sqrt(np.mean(samples*samples)))
        threshold=max(self.threshold,self.noise*3.5)
        self.pre.append(chunk)
        onset=False
        if rms>threshold:
            self.active+=1;self.silent=0
            if not self.voiced and self.active>=9:
                self.voiced=True;self.chunks=list(self.pre);onset=True
            elif self.voiced:self.chunks.append(chunk)
        else:
            self.active=0
            if self.voiced:self.silent+=1;self.chunks.append(chunk)
            else:self.noise=.99*self.noise+.01*min(rms,self.threshold)
        complete=self.voiced and (self.silent>=40 or len(self.chunks)>=900)
        result=b''.join(self.chunks) if complete else None
        if complete:self.reset()
        return onset,result


class InterruptMicrophone:
    def __init__(self,interaction):
        self.engine=interaction;self.audio=EchoAudio();self.closed=threading.Event()
        self.audio.prepare()
        self.process=None;self.asr_jobs=queue.Queue(maxsize=1)
        threading.Thread(target=self._capture,daemon=True).start()
        threading.Thread(target=self._recognize,daemon=True).start()

    def _capture(self):
        e=self.engine
        while not self.closed.is_set():
            if not e.station or not e.microphone_enabled or e.phase in ('cruising','depart_ready'):
                self.closed.wait(.05);continue
            if not self.audio.ready and not self.audio.prepare():
                self.closed.wait(3);continue
            detector=UtteranceDetector(e.vad_threshold);selector=selectors.DefaultSelector()
            token=None;pending=b'';station=e.station
            try:
                self.process=subprocess.Popen(['parecord','--device='+self.audio.source,'--raw','--format=s16le',
                    '--rate=16000','--channels=1','--latency-msec=30'],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
                selector.register(self.process.stdout,selectors.EVENT_READ)
                while not self.closed.is_set() and e.microphone_enabled and e.station==station:
                    if self.process.poll() is not None:raise RuntimeError('麦克风采集退出')
                    if not selector.select(.05):continue
                    pending+=self.process.stdout.read(3200)
                    while len(pending)>=640:
                        chunk,pending=pending[:640],pending[640:]
                        onset,utterance=detector.feed(chunk)
                        if onset:token=e.begin_voice_input()
                        if utterance and token is not None:
                            item=(token,station,utterance)
                            try:self.asr_jobs.get_nowait()
                            except queue.Empty:pass
                            self.asr_jobs.put_nowait(item);token=None
            except (OSError,RuntimeError) as exc:
                self.audio.error=str(exc);self.closed.wait(.5)
            finally:
                selector.close()
                if self.process and self.process.poll() is None:
                    self.process.terminate()
                    try:self.process.wait(timeout=2)
                    except subprocess.TimeoutExpired:self.process.kill();self.process.wait()
                if self.process and self.process.stdout:self.process.stdout.close()

    def _recognize(self):
        e=self.engine
        while not self.closed.is_set():
            try:token,station,pcm=self.asr_jobs.get(timeout=.1)
            except queue.Empty:continue
            if not e.voice_token_current(token,station):continue
            try:
                path=ROOT/'runtime/tour_audio/interrupt.wav';path.parent.mkdir(parents=True,exist_ok=True)
                with wave.open(str(path),'wb') as f:
                    f.setparams((1,2,16000,0,'NONE','not compressed'));f.writeframes(pcm)
                if not e._set('transcribing',generation=token,text='讲解已暂停，正在识别你的要求…',error=''):continue
                text=e.client.transcribe(path)
                if e.voice_token_current(token,station):e.finish_voice_input(token,text)
            except Exception:
                if e.voice_token_current(token,station):e.voice_input_failed(token)

    def close(self):
        self.closed.set()
        if self.process and self.process.poll() is None:self.process.terminate()
        self.audio.close()
