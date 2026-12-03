"""Small local credential dialog and speech subtitles; no API key in logs."""
import json
import os
import queue
import threading
import tkinter as tk
from tkinter import ttk

from guide_core import ROOT, DeepSeek, atomic_json


def load_client():
    key=os.environ.get('DEEPSEEK_API_KEY','')
    model=os.environ.get('DEEPSEEK_MODEL','deepseek-flash')
    path=ROOT/'runtime/deepseek_config.json'
    if not key and path.exists():
        data=json.loads(path.read_text());key=data.get('api_key','');model=data.get('model',model)
    return DeepSeek(key,model)


def configure_client(client=None):
    client=client or load_client()
    if client.key:return client
    root=tk.Tk();root.title('连接 DeepSeek · 机器人语音导览');root.geometry('600x330');root.resizable(False,False)
    root.configure(bg='#f5f7fa')
    panel=ttk.Frame(root,padding=24);panel.pack(fill='both',expand=True)
    ttk.Label(panel,text='连接 DeepSeek，开始六点语音导览',font=('sans-serif',17,'bold')).pack(anchor='w')
    ttk.Label(panel,text='在本机粘贴开放平台 API Key。默认只保留在本次进程中。').pack(anchor='w',pady=(10,8))
    value=tk.StringVar();entry=ttk.Entry(panel,textvariable=value,show='•',width=64);entry.pack(fill='x');entry.focus_set()
    remember=tk.BooleanVar(value=False)
    ttk.Checkbutton(panel,text='记住 Key（仅当前用户可读的本机文件）',variable=remember).pack(anchor='w',pady=8)
    status=tk.StringVar(value='模型：deepseek-flash。问答、语音识别和合成使用 DeepSeek 云端服务。')
    ttk.Label(panel,textvariable=status,wraplength=540).pack(anchor='w',pady=8)
    events=queue.Queue();result=[]
    def connect():
        key=value.get().strip()
        if not key:status.set('请先填写 API Key。');return
        button.configure(state='disabled');status.set('正在测试连接…')
        def work():
            c=DeepSeek(key,client.model)
            try:
                response=c.post('/chat/completions',json={'model':c.model,'messages':[{'role':'user','content':'请只回复：连接成功'}],
                    'max_tokens':30,'thinking':{'type':'disabled'}}).json()
                if not response.get('choices'):raise ValueError('服务没有返回有效回复')
                events.put(('ok',c))
            except Exception as exc:
                events.put(('error',str(exc) if isinstance(exc,(RuntimeError,ValueError)) else '连接测试失败，请检查网络或 Key。'))
        threading.Thread(target=work,daemon=True).start()
    def poll():
        try:
            kind,data=events.get_nowait()
            if kind=='ok':
                if remember.get():
                    p=ROOT/'runtime/deepseek_config.json';atomic_json(p,{'api_key':data.key,'model':data.model});p.chmod(0o600)
                result.append(data);root.destroy();return
            status.set(data);button.configure(state='normal')
        except queue.Empty:pass
        root.after(100,poll)
    button=ttk.Button(panel,text='测试连接并开始',command=connect);button.pack(anchor='e',pady=8)
    root.after(100,poll);root.mainloop()
    return result[0] if result else None


class TourCaptions:
    def __init__(self,interaction):
        self.interaction=interaction;self.root=tk.Tk();self.root.title('导览字幕与提问')
        self.root.geometry('720x300');self.root.configure(bg='#f5f7fa')
        outer=ttk.Frame(self.root,padding=18);outer.pack(fill='both',expand=True)
        self.heading=tk.StringVar(value='沿路线前往讲解点')
        ttk.Label(outer,textvariable=self.heading,font=('sans-serif',16,'bold')).pack(anchor='w')
        self.text=tk.StringVar(value='到点停稳后自动讲解；讲完自动聆听问题。')
        ttk.Label(outer,textvariable=self.text,wraplength=670,font=('sans-serif',13)).pack(anchor='w',pady=(10,8))
        self.heard=tk.StringVar();ttk.Label(outer,textvariable=self.heard,wraplength=670,foreground='#52716a').pack(anchor='w')
        row=ttk.Frame(outer);row.pack(fill='x',side='bottom',pady=6)
        self.input=tk.StringVar();self.entry=ttk.Entry(row,textvariable=self.input,font=('sans-serif',12))
        self.entry.pack(side='left',fill='x',expand=True);self.entry.bind('<Return>',lambda event:self.send())
        self.send_button=ttk.Button(row,text='发送文字问题',command=self.send);self.send_button.pack(side='left',padx=8)
        self.retry_button=ttk.Button(row,text='重试',command=interaction.retry);self.retry_button.pack(side='left')
        self.root.protocol('WM_DELETE_WINDOW',self.hide)
        self.closed=False

    def hide(self):self.root.withdraw()

    def send(self):
        if self.interaction.submit(self.input.get()):self.input.set('')

    def update(self):
        s=self.interaction.snapshot();station=s['station']
        titles=self.interaction.conversation.stations
        phase={'generating':'生成讲解和动作','synthesizing':'准备语音','speaking':'讲解中','listening':'正在聆听',
               'transcribing':'识别问题','error':'保持停车 · 等待重试','depart_ready':'本站结束','cruising':'巡航中'}.get(s['phase'],s['phase'])
        self.heading.set((station+' · '+titles[station]['title']+'  |  ' if station else '')+phase)
        self.text.set(s['speech']+ ('\n'+s['error'] if s['error'] else ''))
        self.heard.set('参访者：'+s['heard'] if s['heard'] else '')
        self.send_button.configure(state='normal' if s['phase'] in ('listening','error') else 'disabled')
        self.retry_button.configure(state='normal' if s['phase']=='error' else 'disabled')
        self.root.update_idletasks();self.root.update()

    def close(self):
        try:self.root.destroy()
        except tk.TclError:pass
