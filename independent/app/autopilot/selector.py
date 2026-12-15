"""Settings UI; constructing it never launches a controller, game or scheduled task."""
import os
import threading
import time
from .core import load_json,atomic_json
from .selection import LONG_TASKS,SHORT_TASKS,MENU_TASKS

def build(root):
    import tkinter as tk
    from tkinter import ttk,messagebox
    from .launcher import dispatch,request_stop
    window=tk.Tk();window.title('少女前线 · 单次任务')
    window.option_add('*TCombobox*Listbox.font',('Microsoft YaHei UI',12))
    window.geometry('800x465');window.minsize(740,440)
    style=ttk.Style(window);style.theme_use('clam')
    style.configure('.',font=('Microsoft YaHei UI',12))
    style.configure('Title.TLabel',font=('Microsoft YaHei UI',20,'bold'))
    style.configure('Sub.TLabel',foreground='#56677b')
    style.configure('TButton',padding=(12,8))
    body=ttk.Frame(window,padding=24);body.pack(fill='both',expand=True)
    ttk.Label(body,text='单次任务',style='Title.TLabel').pack(anchor='w')
    ttk.Label(body,text='打开本窗口不会启动游戏。游戏与脚本固定在 GFL 用户运行。',style='Sub.TLabel').pack(anchor='w',pady=(8,18))
    status=tk.StringVar(value='尚未启动')
    buttons=[]
    def submit(job):
        for button in buttons:button.configure(state='disabled')
        status.set('正在提交启动请求…')
        result={}
        def work():
            try:result['id']=dispatch(root,job)
            except Exception as exc:result['error']=str(exc)
        threading.Thread(target=work,daemon=True).start()
        def poll():
            if not result:window.after(100,poll);return
            for button in buttons:button.configure(state='normal')
            if 'error' in result:
                status.set('启动未完成：'+result['error'])
                messagebox.showerror('启动未完成',result['error'],parent=window)
            else:status.set('已提交，等待 GFL 执行；本窗口可以关闭')
        poll()
    once=ttk.LabelFrame(body,text='选择要执行的任务',padding=16);once.pack(fill='x',pady=18)
    chosen=tk.StringVar(value=next(iter(MENU_TASKS.values())))
    combo=ttk.Combobox(once,textvariable=chosen,values=list(MENU_TASKS.values()),state='readonly',width=30,font=('Microsoft YaHei UI',12))
    combo.pack(side='left',fill='x',expand=True,padx=(0,14))
    run_once=ttk.Button(once,text='运行一次',command=lambda:submit({'kind':'once','task':next(k for k,v in MENU_TASKS.items() if v==chosen.get())}))
    run_once.pack(side='right');buttons.append(run_once)
    ttk.Label(body,text='小任务沿用次数、已完成记录和消费限制；结束后退出，不接着刷长期任务。',style='Sub.TLabel').pack(anchor='w')
    tools=ttk.Frame(body);tools.pack(fill='x',pady=(20,12))
    ttk.Button(tools,text='特殊订单设置',command=lambda:order_window(window,root)).pack(side='left')
    ttk.Button(tools,text='打开状态窗口',command=lambda:open_dashboard(window,root)).pack(side='left',padx=10)
    ttk.Button(tools,text='日志与故障现场',command=lambda:os.startfile(root/'state')).pack(side='left')
    controls=ttk.Frame(body);controls.pack(fill='x',pady=(0,12))
    def stop(immediate=False):
        request_stop(root,immediate);status.set('已请求立即停止' if immediate else '已请求在安全切换点暂停')
    ttk.Button(controls,text='结算后暂停',command=stop).pack(side='left')
    ttk.Button(controls,text='立即停止',command=lambda:stop(True)).pack(side='left',padx=10)
    ttk.Label(body,textvariable=status,wraplength=740).pack(anchor='w',pady=(8,0))
    last=None
    def tick():
        nonlocal last
        record=load_json(root/'state/job.json',{})
        marker=(record.get('id'),record.get('status'),record.get('reason'))
        if record and marker!=last:
            last=marker
            names={**LONG_TASKS,**SHORT_TASKS}
            stages={'starting':'准备启动','running':'正在运行','completed':'已结束','failed':'已停止',
                    'paused':'已暂停','stopped':'已停止'}
            status.set(stages.get(record.get('status'),'等待中')+'：'+names.get(record.get('task'),'')+
                (' · '+record['reason'] if record.get('reason') else ''))
        pending=load_json(root/'state/request.json',{})
        if pending and pending.get('id')!=record.get('id') and time.time()-pending.get('created_at',0)>180:
            status.set('启动请求未被接收，请检查 GFL 登录状态；可以重新点击启动')
        window.after(1000,tick)
    tick()
    return window

def order_window(parent,root):
    import tkinter as tk
    from tkinter import ttk,messagebox
    spec=load_json(root/'config/recipes.json')['特殊订单设置']['overrides']['特殊订单_配置']['attach']
    window=tk.Toplevel(parent);window.title('每周特殊订单');window.transient(parent)
    frame=ttk.Frame(window,padding=20);frame.pack(fill='both',expand=True)
    first=tk.StringVar(value=spec['first']);second=tk.StringVar(value=spec['second'])
    count=tk.StringVar(value=str(spec['first_count']))
    for row,label,value in ((0,'第一种',first),(1,'第二种',second)):
        ttk.Label(frame,text=label).grid(row=row,column=0,padx=8,pady=8)
        ttk.Combobox(frame,values=['夜战装备','状态弹'],textvariable=value,state='readonly').grid(row=row,column=1)
    ttk.Label(frame,text='第一种数量').grid(row=2,column=0,padx=8,pady=8)
    ttk.Spinbox(frame,from_=0,to=20,textvariable=count,width=8).grid(row=2,column=1,sticky='w')
    ttk.Label(frame,text='第二种数量 = 20 − 第一种数量；已完成的订单不会重做。').grid(row=3,column=0,columnspan=2,pady=12)
    def save():
        try:
            quantity=int(count.get())
            if not 0<=quantity<=20:raise ValueError('数量必须为 0–20')
            recipes=load_json(root/'config/recipes.json')
            recipes['特殊订单设置']['overrides']['特殊订单_配置']['attach'].update(
                first=first.get(),second=second.get(),first_count=quantity)
            atomic_json(root/'config/recipes.json',recipes);window.destroy()
        except Exception as exc:messagebox.showerror('保存失败',str(exc),parent=window)
    ttk.Button(frame,text='保存订单设置',command=save).grid(row=4,column=0,columnspan=2)

def open_dashboard(parent,root):
    from tkinter import messagebox
    from .overlay import launch,primary
    from .launcher import current_user
    launch(root)
    if current_user()!=primary(root):
        messagebox.showinfo('状态窗口','状态窗口仅显示在 Administrator 用户；请在主用户打开“3-查看状态.cmd”。',parent=parent)

def show(root):build(root).mainloop()
