"""Interactive controls hosted by the GFL worker, separate from the dashboard."""
from .selection import LONG_TASKS,SHORT_TASKS,MENU_TASKS
from .manual import RATES


def build(session):
    import ctypes
    import tkinter as tk
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    w=tk.Tk()
    w.withdraw()
    w.title('少女前线 · 控制')
    w.resizable(False,False)
    w.protocol('WM_DELETE_WINDOW',w.iconify)
    bg='#111c2b'
    white='#f1f6fc'
    mint='#65e2c3'
    muted='#a6b9cf'
    gold='#ffd083'
    w.configure(bg=bg,padx=12,pady=10)
    font=('Microsoft YaHei UI',10,'bold')
    title={**LONG_TASKS,**SHORT_TASKS}[session.request['task']]
    top=tk.Frame(w,bg=bg)
    top.pack(fill='x')
    label=tk.Label(top,text=title,bg=bg,fg=white,font=font)
    label.pack(side='left')
    state=tk.Label(top,bg=bg,fg=mint,font=font)
    state.pack(side='right')
    def button(parent,text,cmd):
        return tk.Button(parent,text=text,font=font,command=cmd,relief='flat',
                         cursor='hand2',borderwidth=0,padx=7,pady=5,
                         activebackground='#405774',activeforeground=white,
                         disabledforeground='#71849d',highlightthickness=0)
    row=tk.Frame(w,bg=bg)
    row.pack(fill='x',pady=(9,8))
    rates={}
    for i,value in enumerate(RATES):
        key=button(row,'自动' if value is None else f'{value}×',
                   lambda v=value:setattr(session,'rate',v))
        row.columnconfigure(i,weight=1,uniform='rate')
        key.grid(row=0,column=i,sticky='ew',padx=(0 if not i else 3,0),ipadx=2)
        rates[value]=key
    actions=tk.Frame(w,bg=bg)
    actions.pack(fill='x')
    def toggle():
        if session.phase=='paused':session.resume()
        else:session.pause()
    pause=button(actions,'暂停接管',toggle)
    pause.pack(side='left',fill='x',expand=True,padx=(0,8))
    stop=button(actions,'停止脚本',session.stop)
    stop.configure(bg='#452b39',fg='#ffadad')
    stop.pack(side='right',fill='x',expand=True)
    switches={}
    if session.long or session.request['task'] in MENU_TASKS:
        modes=tk.Frame(w,bg=bg)
        modes.pack(fill='x',pady=(9,0))
        for i,(key,caption) in enumerate((('gray','灰域探查'),('134','13-4'),('advance','0 元购'))):
            modes.columnconfigure(i,weight=1,uniform='mode')
            btn=button(modes,caption,lambda target=key:session.switch(target))
            btn.grid(row=0,column=i,sticky='ew',padx=(3 if i else 0,0))
            switches[key]=btn
    if switches:
        from tkinter import ttk
        short=tk.Frame(w,bg=bg)
        short.pack(fill='x',pady=(9,0))
        tasks=list(MENU_TASKS)
        combo=ttk.Combobox(short,values=list(MENU_TASKS.values()),font=font,width=24,state='readonly')
        combo.current(0)
        combo.pack(side='left',fill='x',expand=True,padx=(0,8))
        def submit():
            if combo.current()>=0 and session.submit(tasks[combo.current()]):refresh()
        once=button(short,'运行一次',submit)
        once.configure(bg='#235048',fg=mint)
        once.pack(side='right')
    names={'starting':'连接中','running':'运行中','pausing':'正在暂停',
           'paused':'可接管','resuming':'继续中','stopping':'正在停止'}
    def refresh():
        phase=session.phase
        manual=phase=='paused'
        speed=session.speed
        actual=speed.actual if speed else None
        active=phase in ('running','paused') and actual is not None
        message=(session.note or names[phase]) if manual else names[phase]
        if switches:
            main=session.request['task']
            for key,btn in switches.items():
                selected=key==main
                enabled=manual and not selected and not session.resume_requested.is_set()
                btn.configure(state='normal' if enabled else 'disabled',
                              bg='#235048' if selected else '#233449',fg=white,
                              disabledforeground=mint if selected else '#71849d')
            task=session.once or session.pending
            label.configure(text=SHORT_TASKS[task] if task else LONG_TASKS.get(main,title))
            if session.switch_target:message='正在切换'
            elif session.pending:message='等待本局结束'
            elif session.once and phase=='running':message='单次运行中'
            elif manual:
                left=session.left
                message=('已暂停' if left is None else f'{left//60:02}:{left%60:02} 后恢复')
                if session.note and session.note!='单次任务已结束':
                    message=session.note+(f' {left//60:02}:{left%60:02}' if left is not None else '')
            ready=session.long and active and not task and not session.resume_requested.is_set()
            once.configure(state='normal' if ready else 'disabled')
            combo.configure(state='readonly' if ready else 'disabled')
        if actual is not None:message+=f'  ·  {actual:g}×'
        state.configure(text=message,fg=gold if manual else mint)
        for value,key in rates.items():
            on=active and value==(session.rate or (1 if manual else None))
            enabled=active and (not manual or value is not None)
            key.configure(bg=mint if on else '#233449',fg=bg if on else muted,
                          state='normal' if enabled else 'disabled')
        pause.configure(text=('继续运行' if session.long else '已暂停') if manual else ('结束单次' if session.once or (switches and not session.long) else '暂停接管'),
                        state='normal' if active and (not manual or session.long) else 'disabled',
                        fg=bg,bg=(mint if manual else gold) if active and (not manual or session.long) else '#233449')
        stop.configure(state='disabled' if phase=='stopping' else 'normal')
    w.refresh=refresh
    refresh()
    w.update_idletasks()
    w.geometry(f'{max(w.winfo_reqwidth(),round(400*w.winfo_fpixels("1i")/96))}x{w.winfo_reqheight()}-14+14')
    w.deiconify()
    session.window=ctypes.windll.user32.GetAncestor(w.winfo_id(),2)
    return w
