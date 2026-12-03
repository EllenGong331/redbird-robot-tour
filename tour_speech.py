"""Nonblocking cloud dialogue, playback and voice activity recording for tour stops."""
from collections import deque
import queue
import selectors
import signal
import subprocess
import sys
import threading
import time
import wave

import numpy as np

from guide_core import ROOT, atomic_json
from tour_dialogue import TourConversation, explicit_departure


class SpeechInteraction:
    def __init__(self,client,upper,style='生动易懂',vad_threshold=250,barge_in=False):
        self.conversation=TourConversation(client,style);self.client=client;self.upper=upper
        self.vad_threshold=vad_threshold
        self.closed=threading.Event();self.cancel=threading.Event();self.jobs=queue.Queue();self.inputs=queue.Queue()
        self.lock=threading.RLock();self.station=None;self.phase='cruising';self.text='';self.heard='';self.error=''
        self.pending_confirm=False;self.narrated=False;self.depart_ready=False
        self.player=None;self.recorder=None;self.generation=0
        self.microphone_enabled=True
        self.journal=[]
        self.voice=None
        if barge_in:
            from voice_interrupt import InterruptMicrophone
            self.voice=InterruptMicrophone(self)
        threading.Thread(target=self._worker,daemon=True).start()

    def snapshot(self):
        with self.lock:
            return {'station':self.station,'phase':self.phase,'speech':self.text,'heard':self.heard,
                    'error':self.error,'depart_ready':self.depart_ready,'narrated':self.narrated,
                    'voice_interruptions':bool(self.voice and self.voice.audio.ready),
                    'voice_error':self.voice.audio.error if self.voice else ''}

    def _set(self,phase,generation=None,**values):
        if self.cancel.is_set() or self.closed.is_set():return
        with self.lock:
            if generation is not None and generation!=self.generation:return False
            self.phase=phase
            for k,v in values.items():setattr(self,k,v)
            data=dict(updated_at_unix=time.time(),station=self.station,phase=phase,speech=self.text,
                      heard=self.heard,error=self.error,model=self.client.model)
        atomic_json(ROOT/'runtime/tour_speech_status.json',data)
        return True

    def voice_token_current(self,token,station):
        return not self.closed.is_set() and token==self.generation and station==self.station and self.microphone_enabled

    def begin_voice_input(self):
        with self.lock:
            if not self.station or self.phase in ('cruising','depart_ready'):return None
            self.generation+=1;token=self.generation;self.depart_ready=False
            if self.player is not None and self.player.poll() is None:
                try:self.player.terminate()
                except ProcessLookupError:pass
            self.upper.relax()
            self._set('interrupting',generation=token,text='听到你说话，已暂停讲解，正在聆听…',error='')
            return token

    def finish_voice_input(self,token,text):
        with self.lock:
            if token!=self.generation or self.closed.is_set() or not self.station:return False
            if not isinstance(text,str) or not text.strip():return self.voice_input_failed(token)
            self._set('generating',generation=token,text='收到你的要求，正在调整讲解和动作…',heard=text.strip(),error='')
            self.jobs.put(('question:'+text.strip(),self.station,token));return True

    def voice_input_failed(self,token):
        if token!=self.generation or self.closed.is_set():return False
        self._set('listening',generation=token,text='刚才没有听清，请再说一次，或输入文字。',error='')
        self.jobs.put(('listen',self.station,token));return False

    def start(self,station):
        if self.station==station:return
        self.generation+=1
        self.station=station;self.narrated=False;self.pending_confirm=False;self.depart_ready=False
        self.cancel.clear();self.inputs=queue.Queue()
        self._set('generating',text='正在生成本站讲解及上肢动作…',heard='',error='')
        self.jobs.put(('intro',station,self.generation))

    def submit(self,text):
        text=text.strip()
        if text and self.station and self.phase not in ('cruising','depart_ready') and (self.voice or self.phase not in ('listening','error')):
            token=self.begin_voice_input()
            return token is not None and self.finish_voice_input(token,text)
        if not text or self.phase not in ('listening','error'):return False
        if self.phase=='error':
            self.error='';self.cancel.clear();self._set('generating',text='正在生成回答及动作…')
            self.jobs.put(('question:'+text,self.station,self.generation))
        else:self.inputs.put(text)
        return True

    def retry(self):
        if self.phase!='error' or not self.station:return
        self.error='';self.cancel.clear()
        self._set('generating',text='正在重试，机器人保持停车。')
        self.jobs.put(('listen' if self.narrated else 'intro',self.station,self.generation))

    def finish_departure(self):
        self.station=None;self.depart_ready=False
        self._set('cruising',text='本站交互结束，沿路线前往下一站。',heard='',error='')

    def manual_continue(self):
        # Manual confirmation still goes through the model's farewell response.
        return self.submit('没有其他问题了，去下一站吧。')

    def replay(self):
        if self.phase=='listening':
            self.inputs.put({'command':'repeat_intro'});return True
        if self.phase=='error' and self.station:
            self.cancel.clear();self._set('generating',text='正在重新生成本站讲解…')
            self.jobs.put(('intro',self.station,self.generation));return True
        return False

    def reset(self):
        self.cancel.set();self.generation+=1;self.upper.relax()
        for process in (self.player,self.recorder):
            if process is not None and process.poll() is None:process.terminate()
        self.station=None;self.phase='cruising';self.depart_ready=False;self.narrated=False

    def close(self):
        self.closed.set();self.reset()
        if self.voice:self.voice.close()

    def _check(self,generation):
        if self.closed.is_set() or self.cancel.is_set() or generation!=self.generation:raise InterruptedError()

    def _wait_rest(self,generation):
        self.upper.relax();deadline=time.monotonic()+8
        while not self.upper.done:
            self._check(generation)
            if time.monotonic()>deadline:raise RuntimeError('上肢尚未回到静止姿态，继续保持停车。')
            self.closed.wait(.05)

    def _prepare(self,station,question,generation):
        reply=self.conversation.reply(station,question,self.pending_confirm)
        self._check(generation)
        try:compiled=[self.upper.compile(s['motion']) for s in reply['segments']]
        except ValueError as exc:
            reply=self.conversation.reply(station,question,self.pending_confirm,feedback=str(exc))
            compiled=[self.upper.compile(s['motion']) for s in reply['segments']]
        self._check(generation)
        return reply,compiled

    def _play(self,reply,compiled,generation):
        audio_dir=ROOT/'runtime/tour_audio';audio_dir.mkdir(parents=True,exist_ok=True)
        for i,(segment,motion) in enumerate(zip(reply['segments'],compiled)):
            self._check(generation)
            path=audio_dir/f'{self.station}_{i}.wav'
            self._set('synthesizing',generation=generation,text=segment['speech'])
            try:self.client.synthesize(segment['speech'],path)
            except (RuntimeError,ValueError):
                self._check(generation)
                self._set('synthesizing',generation=generation,error='云端语音暂不可用，使用本机语音朗读大模型的同一段回答。')
                subprocess.run([sys.executable,str(ROOT/'local_speech.py'),str(path)],
                    input=segment['speech'],text=True,check=True,timeout=30)
            self._check(generation)
            with wave.open(str(path),'rb') as f:
                channels,width,rate=f.getnchannels(),f.getsampwidth(),f.getframerate()
                pcm=f.readframes(rate*120)
            duration=len(pcm)/(channels*width*rate)
            if not .1<=duration<=120:raise RuntimeError('语音文件不完整，保持本站等待重试。')
            # Normalise streaming WAV headers before local playback.
            with wave.open(str(path),'wb') as f:
                f.setparams((channels,width,rate,0,'NONE','not compressed'));f.writeframes(pcm)
            with self.lock:
                self._check(generation)
                self.upper.play(motion,duration)
                self._set('speaking',generation=generation,text=segment['speech'])
                self.journal.append({'role':'robot','station':self.station,'text':segment['speech'],
                                     'motion':segment['motion'],'time':time.time()})
                audio_args=['--device='+self.voice.audio.sink] if self.voice and self.voice.audio.ready else []
                self.player=subprocess.Popen(['paplay',*audio_args,str(path)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            while self.player.poll() is None:
                self._check(generation);self.closed.wait(.03)
            if self.player.returncode:raise RuntimeError('扬声器播放失败，请检查系统输出设备后重试。')
            # A very short sentence must not be cut off before its motion returns.
            deadline=time.monotonic()+max(0,2.5-duration)
            while time.monotonic()<deadline:
                self._check(generation);self.closed.wait(.03)
            self._wait_rest(generation)
        atomic_json(ROOT/'runtime/tour_dialogue_log.json',self.journal)

    def _listen(self,generation):
        self._set('listening',generation=generation,text='正在聆听。可以提问，或说“没有其他问题了，继续吧”。',error='')
        if self.voice and self.voice.audio.ready:
            while True:
                self._check(generation)
                try:return self.inputs.get(timeout=.1)
                except queue.Empty:pass
        while not self.microphone_enabled:
            self._check(generation)
            try:return self.inputs.get(timeout=.1)
            except queue.Empty:pass
        self.closed.wait(.35)
        self._check(generation)
        self.recorder=subprocess.Popen(['parecord','--raw','--format=s16le','--rate=16000','--channels=1'],
                                       stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,bufsize=0)
        selector=selectors.DefaultSelector();selector.register(self.recorder.stdout,selectors.EVENT_READ)
        start=time.monotonic();last_voice=start;voiced=False;active=0;pre=deque(maxlen=4);chunks=[];pending=b''
        try:
            while time.monotonic()-start<18:
                self._check(generation)
                if not self.microphone_enabled:return None
                try:return self.inputs.get_nowait()
                except queue.Empty:pass
                if self.recorder.poll() is not None:raise RuntimeError('麦克风采集退出，请检查系统输入设备，或在字幕窗口输入问题。')
                events=selector.select(.05)
                if not events:
                    if not voiced and time.monotonic()-start>10:return None
                    continue
                data=self.recorder.stdout.read(3200)
                if not data:continue
                pending+=data
                while len(pending)>=3200:
                    chunk,pending=pending[:3200],pending[3200:]
                    values=np.frombuffer(chunk,dtype='<i2').astype(float)
                    rms=float(np.sqrt(np.mean(values*values)))
                    pre.append(chunk)
                    if rms>self.vad_threshold:
                        active+=1;last_voice=time.monotonic()
                        if not voiced and active>=2:voiced=True;chunks.extend(list(pre))
                    else:active=0
                    if voiced:chunks.append(chunk)
                if voiced and time.monotonic()-last_voice>.9:break
                if not voiced and time.monotonic()-start>10:return None
        finally:
            selector.close()
            if self.recorder.poll() is None:
                self.recorder.send_signal(signal.SIGINT)
                try:self.recorder.wait(timeout=2)
                except subprocess.TimeoutExpired:self.recorder.kill();self.recorder.wait()
            self.recorder.stdout.close()
        if not voiced or not chunks:return None
        path=ROOT/'runtime/tour_audio/question.wav'
        with wave.open(str(path),'wb') as f:
            f.setparams((1,2,16000,0,'NONE','not compressed'));f.writeframes(b''.join(chunks))
        self._set('transcribing',text='正在识别参访者的问题…')
        text=self.client.transcribe(path)
        self._check(generation)
        return text

    def _run(self,mode,station,generation):
        question=None if mode=='intro' else (mode.split(':',1)[1] if mode.startswith('question:') else '')
        while True:
            self._check(generation)
            if question=='':
                question=self._listen(generation)
                if question is None:question='';continue
            if isinstance(question,dict) and question.get('command')=='repeat_intro':question=None
            intro=question is None
            if question:
                self.heard=question
                self.journal.append({'role':'visitor','station':station,'text':question,'time':time.time()})
            self._set('generating',generation=generation,text='正在生成回答及对应上肢动作…',heard=question or '',error='')
            reply,motions=self._prepare(station,question,generation)
            departing=reply['action']=='depart'
            if departing and not explicit_departure(question or '',self.pending_confirm):
                # The model may interpret intent, but motion must await explicit confirmation.
                self.pending_confirm=True
                reply,motions=self._prepare(station,'请先向我询问：是否确认前往下一站？不要现在离站。',generation)
                departing=False
            elif reply['action']=='clarify_departure':self.pending_confirm=True
            elif not departing:self.pending_confirm=False
            self._play(reply,motions,generation)
            self._check(generation)
            self.narrated=True
            if departing:
                self._set('depart_ready',generation=generation,text='本站语音和上肢动作已结束，准备前往下一站。',depart_ready=True)
                return
            question=''

    def _worker(self):
        while not self.closed.is_set():
            try:mode,station,generation=self.jobs.get(timeout=.2)
            except queue.Empty:continue
            if generation!=self.generation or station!=self.station:continue
            try:self._run(mode,station,generation)
            except InterruptedError:pass
            except Exception as exc:
                self.upper.relax()
                if generation==self.generation:
                    message=str(exc) if isinstance(exc,(RuntimeError,ValueError)) else '讲解或语音链路失败，请重试或输入问题。'
                    self._set('error',generation=generation,text='本站未结束，保持停车。按 R 重试，或在字幕窗口输入问题。',error=message)
