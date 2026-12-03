#!/usr/bin/env python3
"""Local guide console: camera + MuJoCo + DeepSeek text, ASR and TTS."""
import argparse
import json
import os
from pathlib import Path
import queue
import signal
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk
import wave

from guide_core import (ROOT, STYLES, DeepSeek, atomic_json, departure_requested,
                        fresh_json, load_stations, opening)


class GuideApp:
    def __init__(self, root, args):
        self.root, self.args = root, args
        self.root.title('接待机器人 · DeepSeek 讲解控制台')
        self.root.geometry('1000x760')
        self.root.minsize(900, 650)
        self.stations = load_stations()
        self.index, self.history, self.completed = 0, [], set()
        self.phase, self.busy, self.opened = 'guiding', False, False
        self.closed = threading.Event()
        self.events = queue.Queue()
        self.command_path = ROOT / 'runtime/guide_control.json'
        self.robot_status = ROOT / 'runtime/robot_status.json'
        self.gesture, self.gesture_started, self.gesture_duration = 'none', 0, 0
        self.sim = self.audio = self.recorder = None
        self.client = DeepSeek()
        config = ROOT / 'runtime/deepseek_config.json'
        if config.exists():
            try:
                saved = json.loads(config.read_text())
                self.client = DeepSeek(saved.get('api_key', ''), saved.get('model', 'deepseek-flash'))
            except (ValueError, OSError):
                pass
        self.style = tk.StringVar(value='生动易懂')
        self.api_label = tk.StringVar(value='')
        self.status = tk.StringVar(value='正在启动仿真，底盘保持停车。')
        self.input = tk.StringVar()
        self._build()
        self._api_label()
        self._heartbeat_once()
        threading.Thread(target=self._heartbeat, daemon=True).start()
        if not args.no_sim:
            command = [sys.executable, str(ROOT / 'follow_sim.py'),
                       '--guide-control', str(self.command_path), '--robot-status', str(self.robot_status),
                       '--camera', str(args.camera)]
            if args.external_camera:
                command.append('--external-camera')
            self.sim = subprocess.Popen(command, cwd=ROOT)
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(100, self._poll)
        self.log('系统', '当前使用演示展点资料。请先配置 API Key，再点击“访客已就位，开始讲解”。讲解中底盘保持停车。\n'
                 '本版由你点击按钮确认已到讲解点；尚未实现坐标自动到站。问题可打字，或点击麦克风录音。')

    def _build(self):
        outer = ttk.Frame(self.root, padding=20)
        outer.pack(fill='both', expand=True)
        ttk.Label(outer, text='接待机器人讲解控制台', font=('sans-serif', 22, 'bold')).pack(anchor='w')
        ttk.Label(outer, text='DeepSeek 云端问答 · 中文语音 · MuJoCo 手势', font=('sans-serif', 11)).pack(anchor='w', pady=(4, 12))
        api = ttk.Frame(outer); api.pack(fill='x')
        ttk.Label(api, textvariable=self.api_label).pack(side='left')
        ttk.Button(api, text='配置 API Key', command=self.configure).pack(side='right')
        ttk.Button(api, text='测试连接', command=self.test_connection).pack(side='right', padx=8)
        self.station_label = ttk.Label(outer, text='当前展点：' + self.stations[0]['title'], font=('sans-serif', 15, 'bold'))
        self.station_label.pack(anchor='w', pady=(18, 8))
        line = ttk.Frame(outer); line.pack(fill='x')
        ttk.Label(line, text='讲解风格：').pack(side='left')
        self.style_box = ttk.Combobox(line, textvariable=self.style, values=list(STYLES), state='readonly', width=12)
        self.style_box.pack(side='left', padx=8)
        self.start_button = ttk.Button(line, text='访客已就位，开始讲解', command=self.start)
        self.start_button.pack(side='left', padx=8)
        self.fallback_button = ttk.Button(line, text='播放备用讲解（离线）', command=self.fallback)
        self.fallback_button.pack(side='left')
        ttk.Label(outer, textvariable=self.status, wraplength=900, foreground='#17684f').pack(anchor='w', pady=12)
        self.transcript = scrolledtext.ScrolledText(outer, wrap='word', font=('sans-serif', 12), height=18, state='disabled')
        self.transcript.pack(fill='both', expand=True)
        row = ttk.Frame(outer); row.pack(fill='x', pady=(12, 8))
        self.entry = ttk.Entry(row, textvariable=self.input, font=('sans-serif', 12))
        self.entry.pack(side='left', fill='x', expand=True)
        self.entry.bind('<Return>', lambda event: self.send())
        self.send_button = ttk.Button(row, text='发送问题', command=self.send)
        self.send_button.pack(side='left', padx=8)
        self.mic_button = ttk.Button(row, text='麦克风（录音 6 秒）', command=self.record)
        self.mic_button.pack(side='left')
        bottom = ttk.Frame(outer); bottom.pack(fill='x')
        self.leave_button = ttk.Button(bottom, text='确认本站结束，继续前进', command=self.depart)
        self.leave_button.pack(side='right')
        ttk.Label(bottom, text='讲解与问答时保持停车；沉默、超时、识别失败均不会自动离站。').pack(side='left')
        ttk.Label(outer, text='云端模式会将当前展点资料、对话、所录音频及待合成文本发送至 DeepSeek。Key 不显示在日志中。',
                  wraplength=900, foreground='#666666').pack(anchor='w', pady=(10, 0))

    def _api_label(self):
        self.api_label.set('DeepSeek：已配置 · ' + self.client.model if self.client.key else 'DeepSeek：未配置 Key（可先播放离线备用讲解）')

    def log(self, role, text):
        self.transcript.configure(state='normal')
        self.transcript.insert('end', f'【{role}】{text}\n\n')
        self.transcript.see('end')
        self.transcript.configure(state='disabled')

    def configure(self):
        if self.busy:
            return
        win = tk.Toplevel(self.root); win.title('本机配置 DeepSeek'); win.transient(self.root); win.grab_set()
        panel = ttk.Frame(win, padding=20); panel.pack(fill='both', expand=True)
        ttk.Label(panel, text='将开放平台的 API Key 粘贴到这里：').pack(anchor='w')
        key = tk.StringVar()
        field = ttk.Entry(panel, textvariable=key, show='•', width=58); field.pack(pady=10); field.focus_set()
        ttk.Label(panel, text='模型（默认与官方 chat-demo 一致）：').pack(anchor='w')
        model = tk.StringVar(value=self.client.model)
        ttk.Combobox(panel, textvariable=model, values=['deepseek-flash', 'deepseek-v4-pro'], width=30).pack(anchor='w', pady=8)
        remember = tk.BooleanVar(value=False)
        ttk.Checkbutton(panel, text='保存到本机，下次自动读取（权限仅当前用户）', variable=remember).pack(anchor='w')
        ttk.Label(panel, text='不勾选时 Key 只保留到本次关闭。API 使用按 DeepSeek 平台规则计费。').pack(anchor='w', pady=8)
        def save():
            value = key.get().strip()
            if not value:
                messagebox.showerror('未填写 Key', '请粘贴 API Key。', parent=win); return
            self.client = DeepSeek(value, model.get().strip() or 'deepseek-flash')
            config = ROOT / 'runtime/deepseek_config.json'
            if remember.get():
                atomic_json(config, {'api_key': value, 'model': self.client.model})
                config.chmod(0o600)
            else:
                config.unlink(missing_ok=True)
            self._api_label(); win.destroy()
            self.status.set('Key 已在本机配置，点击“测试连接”验证。')
        ttk.Button(panel, text='应用配置', command=save).pack(anchor='e', pady=8)

    def _heartbeat_once(self):
        atomic_json(self.command_path, {'updated_at_unix': time.time(), 'phase': self.phase,
                    'busy': self.busy, 'station_id': self.stations[self.index]['id'],
                    'gesture': self.gesture, 'gesture_started': self.gesture_started,
                    'gesture_duration': self.gesture_duration})

    def _heartbeat(self):
        while not self.closed.wait(0.05):
            self._heartbeat_once()

    def _ready(self):
        if self.args.no_sim:
            return True
        state = fresh_json(self.robot_status)
        return bool(state and state.get('stopped') and state.get('gesture_done'))

    def _idle_check(self):
        if self.busy or self.phase == 'finished':
            return False
        if not self._ready():
            messagebox.showinfo('等待停稳', '机器人尚未停稳或仿真未连接，请稍候。'); return False
        return True

    def _work(self, function, done='done'):
        if self.busy:
            return
        self.busy = True
        def run():
            try:
                result = function()
                self.events.put((done, result))
            except Exception as exc:
                # Deliberately omit raw server responses, headers and request URLs.
                message = str(exc) if isinstance(exc, (RuntimeError, ValueError)) else '操作失败，请检查网络、音频设备或终端日志。'
                self.events.put(('error', message))
        threading.Thread(target=run, daemon=True).start()

    def test_connection(self):
        if not self.client.key:
            self.configure(); return
        def job():
            r = self.client.post('/chat/completions', json={'model': self.client.model,
                'messages': [{'role': 'user', 'content': '请只回复：连接成功'}], 'max_tokens': 30,
                'thinking': {'type': 'disabled'}}).json()
            if not r.get('choices'):
                raise ValueError('API 没有返回有效回复')
            return 'DeepSeek 连接成功。可以开始讲解。'
        self.status.set('正在测试 DeepSeek 连接…')
        self._work(job, 'connection')

    def _enter(self):
        if self.busy or self.phase == 'finished':
            return False
        if self.phase == 'cruising':
            self.phase = 'guiding'; self.opened = False
            self._heartbeat_once()
            self.status.set('已请求到站停车；请等停稳后再次点击开始讲解。')
            return False
        return self._idle_check()

    def start(self):
        if not self._enter(): return
        if self.opened:
            messagebox.showinfo('本站已开始', '可以继续提问；需要重听时使用备用讲解。'); return
        self._ask('请向刚到本站的参访者做一段开场讲解。')

    def fallback(self):
        if not self._enter(): return
        station, style = self.stations[self.index], self.style.get()
        def job():
            segments = [{'speech': opening(station, style), 'gesture': 'wave' if 'wave' in station['allowed_gestures'] else 'nod'}]
            self._play(segments, offline=True,
                       prerecorded=station['audio_path'] if style == '生动易懂' else None)
            return segments
        self.status.set('正在播放离线备用讲解…')
        self._work(job, 'intro')

    def _ask(self, question):
        if not self.client.key:
            self.configure(); return
        station, style = self.stations[self.index], self.style.get()
        self.log('访客', question)
        self.status.set('正在请求 DeepSeek，机器人保持停车…')
        def job():
            segments = self.client.answer(station, style, self.history, question)
            # Commit conversation only after receiving a fully validated response.
            self.history += [{'role': 'user', 'content': question},
                             {'role': 'assistant', 'content': json.dumps({'segments': segments}, ensure_ascii=False)}]
            self.events.put(('reply', segments))
            self._play(segments)
            return segments
        self._work(job, 'intro' if not self.opened else 'done')

    def send(self):
        text = self.input.get().strip()
        if not text or not self._idle_check(): return
        if self.phase != 'guiding': return
        if departure_requested(text):
            self.depart(); return
        if not self.opened:
            messagebox.showinfo('先开始本站', '请先点击“访客已就位，开始讲解”，或播放备用讲解。'); return
        self.input.set('')
        self._ask(text)

    def _play(self, segments, offline=False, prerecorded=None):
        for number, segment in enumerate(segments):
            if self.closed.is_set(): return
            wav = ROOT / f'runtime/speech_{number}.wav'
            if offline:
                if prerecorded and Path(prerecorded).is_file():
                    shutil.copyfile(prerecorded, wav)
                else:
                    subprocess.run([sys.executable, str(ROOT / 'local_speech.py'), str(wav)],
                                   input=segment['speech'], text=True, check=True, timeout=30)
                self.events.put(('reply', [segment]))
            else:
                try:
                    self.client.synthesize(segment['speech'], wav)
                except (RuntimeError, ValueError):
                    self.events.put(('notice', '云端语音不可用，改用本机普通话语音播放本段。'))
                    subprocess.run([sys.executable, str(ROOT / 'local_speech.py'), str(wav)],
                                   input=segment['speech'], text=True, check=True, timeout=30)
            with wave.open(str(wav), 'rb') as f:
                duration = f.getnframes() / f.getframerate()
            # Keep gestures short; return-to-rest must finish before departure.
            self.gesture = segment['gesture']
            self.gesture_duration = min(duration, 5.0)
            self.gesture_started = time.time()
            self._heartbeat_once()
            self.events.put(('notice', '正在讲解：' + segment['speech']))
            self.audio = subprocess.Popen(['paplay', str(wav)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            while self.audio.poll() is None and not self.closed.wait(0.05): pass
            if self.closed.is_set(): return
            if self.audio.returncode:
                raise RuntimeError('扬声器播放失败，文本已保留，请检查系统输出设备。')
            self.gesture = 'none'
        # Wait for physical return-to-rest, never resume movement on timeout.
        self.gesture = 'none'
        self._heartbeat_once()
        deadline = time.monotonic() + 5
        while not self._ready() and not self.closed.wait(0.05):
            if time.monotonic() > deadline:
                raise RuntimeError('语音结束，但仿真动作尚未确认完成；继续保持停车。')

    def record(self):
        if not self._idle_check(): return
        if not self.client.key:
            self.configure(); return
        if not self.opened:
            messagebox.showinfo('先开始本站', '请先开始本站讲解。'); return
        self.status.set('正在录音，请在 6 秒内说话。识别结果会先放入输入框，确认后再发送。')
        def job():
            path = ROOT / 'runtime/question.wav'
            self.recorder = subprocess.Popen(['parecord', '--file-format=wav', '--format=s16le',
                                             '--rate=16000', '--channels=1', str(path)], stderr=subprocess.DEVNULL)
            self.closed.wait(6)
            if self.recorder.poll() is None:
                self.recorder.send_signal(signal.SIGINT)
            self.recorder.wait(timeout=3)
            if self.closed.is_set(): return ''
            return self.client.transcribe(path)
        self._work(job, 'transcribed')

    def depart(self):
        if not self._idle_check() or self.phase != 'guiding': return
        if not self.opened:
            messagebox.showinfo('本站尚未讲解', '请先开始讲解或播放备用讲解。'); return
        if not messagebox.askyesno('确认离站', '本站没有其他问题了吗？确认后恢复摄像头控制的巡航。'): return
        self.completed.add(self.stations[self.index]['id'])
        if self.index + 1 == len(self.stations):
            self.phase = 'finished'
            self.status.set('全部讲解结束，机器人保持停车。')
        else:
            self.index += 1
            self.history, self.opened = [], False
            self.phase = 'cruising'
            self.station_label.configure(text='下一展点：' + self.stations[self.index]['title'])
            self.status.set('已恢复巡航。演示到下一站时，点击“访客已就位，开始讲解”停车；停稳后再次点击。')
        self.log('系统', '本站完成，' + ('已恢复巡航。' if self.phase == 'cruising' else '本次参观结束。'))
        self._heartbeat_once()

    def _poll(self):
        if self.closed.is_set(): return
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == 'reply':
                    for segment in value: self.log('机器人', segment['speech'])
                elif kind == 'notice': self.status.set(value)
                elif kind == 'error':
                    self.busy = False; self.gesture = 'none'
                    self.status.set('操作未完成，继续保持本站。'); self.log('提示', value)
                elif kind == 'transcribed':
                    self.busy = False; self.input.set(value)
                    self.status.set('录音识别完成，请检查输入框并点击发送。')
                elif kind == 'connection':
                    self.busy = False; self.status.set(value); self.log('系统', value)
                else:
                    self.busy = False
                    if kind == 'intro': self.opened = True
                    self.status.set('讲解结束，可以继续提问。机器人保持停车。')
        except queue.Empty: pass
        state = 'disabled' if self.busy or self.phase == 'finished' else 'normal'
        for button in [self.start_button, self.fallback_button, self.send_button, self.mic_button, self.leave_button]:
            button.configure(state=state)
        if self.sim is not None and self.sim.poll() is not None:
            self.status.set('仿真程序已退出，请关闭控制台后重新启动。')
            for button in [self.start_button, self.fallback_button, self.send_button, self.mic_button, self.leave_button]:
                button.configure(state='disabled')
        self.root.after(100, self._poll)

    def close(self):
        self.phase = 'finished'; self.gesture = 'none'; self._heartbeat_once()
        self.closed.set()
        for process in (self.audio, self.recorder, self.sim):
            if process is not None and process.poll() is None:
                process.send_signal(signal.SIGINT)
                try: process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait()
        self.root.destroy()


def main():
    p = argparse.ArgumentParser(description='启动 DeepSeek 接待机器人讲解控制台')
    p.add_argument('--camera', type=int, default=0)
    p.add_argument('--external-camera', action='store_true')
    p.add_argument('--no-sim', action='store_true', help='只运行讲解控制台，不启动仿真/摄像头')
    args = p.parse_args()
    root = tk.Tk()
    app = GuideApp(root, args)
    if not app.client.key:
        root.after(500, app.configure)
    root.mainloop()


if __name__ == '__main__': main()
