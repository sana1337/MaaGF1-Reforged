"""Ordinary read-only dashboard, hosted exclusively in the primary user's session."""
import ctypes,getpass,json,msvcrt,subprocess,time,uuid
from pathlib import Path
from .overlay_model import snapshot
from .core import atomic_json

def read(path):
    try:return json.loads(path.read_text('utf-8-sig'))
    except (OSError,ValueError):return {}

def primary(root):
    return read(Path(root)/'config/dashboard.json').get('user','Administrator').casefold()


def live_metrics(root):
    return game_snapshot(root)[1]

def game_snapshot(root):
    """Read process counters only; never connect a controller or change speed."""
    import psutil
    root=Path(root)
    speed=read(root/'state/speed.json')
    threshold=read(root/'config/settings.json').get('guard',{}).get('handle_soft')
    result={'speed':None,'handles':None,'threshold':threshold}
    try:
        pid=speed.get('pid')
        if not isinstance(pid,int) or pid<=0:return None,result
        process=psutil.Process(pid)
        started=process.create_time()
        if started>speed.get('at',0):return None,result
        if process.name().casefold() not in ('girlsfrontline.exe','grilsfrontline.exe'):return None,result
        if not process.is_running():return None,result
        result['handles']=process.num_handles()
        value=speed.get('multiplier')
        if isinstance(value,(int,float)) and value>0 and speed.get('connected'):
            result['speed']=value
        return started,result
    except (psutil.Error,OSError):return None,result

def spawn(root,command):
    root=Path(root)
    python=root/'runtime/python/Scripts/pythonw.exe'
    if not python.exists():python=root/'runtime/python/Scripts/python.exe'
    subprocess.Popen([str(python),'-E','-s','-X','utf8',str(root/'app/runner.py'),command],
        cwd=root,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW)

def launch(root):
    root=Path(root)
    if read(root/'config/settings.json').get('overlay',{}).get('enabled',True) is False:return
    state=root/'state';state.mkdir(exist_ok=True)
    (state/'overlay.stop').unlink(missing_ok=True)
    atomic_json(state/'overlay-open.json',{'id':uuid.uuid4().hex,'at':time.time()})
    # A live Administrator host already polls overlay-open.json. GFL does
    # not need to register a second user's scheduled task on every launch.
    host_lock=acquire(state/'overlay-watch.lock')
    if host_lock is None:return
    host_lock.close()
    if ensure_host(root):return
    if getpass.getuser().casefold()==primary(root):spawn(root,'overlay-watch')


def ensure_host(root):
    """Both GFL and the primary user can start the primary-user display host."""
    helper=Path(root)/'app/install_dashboard_host.ps1'
    if not helper.is_file():return False
    from .launcher import task_name
    try:
        result=subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',
            str(helper),'-BundleRoot',str(root),'-TaskName',task_name(Path(root))+'-Dashboard'],
            capture_output=True,timeout=30,creationflags=subprocess.CREATE_NO_WINDOW)
        if result.returncode:raise OSError(result.stderr.decode('utf-8','replace')[-1000:])
        atomic_json(Path(root)/'state/dashboard-host-status.json',{'ok':True,'at':time.time(),'user':primary(root)})
        return True
    except (OSError,subprocess.TimeoutExpired) as exc:
        atomic_json(Path(root)/'state/dashboard-host-status.json',{'ok':False,'at':time.time(),'reason':str(exc)})
        print('主用户状态窗口启动未完成：'+str(exc),flush=True)
        return False

def acquire(path):
    handle=path.open('a+b');handle.seek(0)
    try:msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:handle.close();return None
    return handle

def watch(root):
    root=Path(root)
    if getpass.getuser().casefold()!=primary(root):return
    state=root/'state';state.mkdir(exist_ok=True)
    lock=acquire(state/'overlay-watch.lock')
    if lock is None:return
    last=None
    try:
        while True:
            request=read(state/'overlay-open.json').get('id')
            if request and request!=last:
                last=request;spawn(root,'overlay')
            time.sleep(1)
    finally:lock.close()

def run(root,close_after=None):
    import tkinter as tk
    import psutil
    root=Path(root)
    if getpass.getuser().casefold()!=primary(root):return
    state=root/'state';state.mkdir(exist_ok=True)
    lock=acquire(state/'overlay.lock')
    if lock is None:return
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    window=tk.Tk();window.withdraw();window.title('少女前线 · 独立值守状态（GFL）')
    scale=min(max(1.0,window.winfo_fpixels('1i')/96),(window.winfo_screenwidth()-100)/1440)
    width,height=round(1440*scale),round(200*scale)
    prefs=read(state/'dashboard-window.json')
    x=max(0,min(prefs.get('x',50),window.winfo_screenwidth()-width))
    y=max(0,min(prefs.get('y',80),window.winfo_screenheight()-height-60))
    window.geometry(f'{width}x{height}+{x}+{y}')
    window.minsize(width,height);window.maxsize(width,height)
    window.resizable(False,False)
    colors={'bg':'#131d2a','card':'#1e2b3c','text':'#e4edf8','muted':'#a0b2c9',
            'ok':'#75ddbb','warn':'#ffcd83','line':'#34475d'}
    window.configure(bg=colors['bg'])
    canvas=tk.Canvas(window,bg=colors['bg'],highlightthickness=0)
    canvas.pack(fill='both',expand=True)
    last=None;last_size=None
    def draw(view):
        canvas.delete('all')
        area_width=canvas.winfo_width()/scale
        area_height=canvas.winfo_height()/scale
        gap=12
        card_width=(area_width-5*gap)/4
        def text(x,y,value,size=18,color='text',anchor='nw'):
            canvas.create_text(x,y,text=value,anchor=anchor,fill=colors[color],
                font=('Microsoft YaHei UI',-max(8,round(size*scale))))
        positions=[gap+i*(card_width+gap) for i in range(4)]
        for x in positions:
            canvas.create_rectangle(x,8,x+card_width,area_height-44,fill=colors['card'],outline='')
        rows=view['rows']
        def row(x,y,r,with_note=True):
            label,value,note,color=r
            text(x+16,y,label)
            text(x+card_width-16,y,value,18,color,'ne')
            if note and with_note:text(x+16,y+32,note,14,'muted')
        for i,r in enumerate((rows[0],rows[10],rows[1])):row(positions[0],19+i*43,r,False)
        for i,r in enumerate(rows[2:6]):row(positions[1],24+i*32,r,False)
        row(positions[2],24,rows[6]);row(positions[2],94,rows[7])
        row(positions[3],24,rows[8]);row(positions[3],94,rows[9])
        metrics=view['metrics']
        multiplier=metrics['speed']
        speed_label=f'{multiplier:g}×' if multiplier is not None else '待确认'
        handles=metrics['handles'];threshold=metrics['threshold']
        handle_label=f'{handles:,}' if handles is not None else '待确认'
        threshold_label=f'{threshold:,}' if isinstance(threshold,(int,float)) else '未配置'
        text(28,area_height-32,'当前倍速  '+speed_label,18,'ok' if multiplier is not None else 'muted')
        warning=handles is not None and isinstance(threshold,(int,float)) and handles>=threshold
        value=handle_label+' / '+threshold_label if handles is not None else '待确认'
        text(area_width-28,area_height-32,'当前句柄 / 重启阈值  '+value,
             18,'warn' if warning else 'text','ne')
        canvas.scale('all',0,0,scale,scale)
    def close():
        atomic_json(state/'dashboard-window.json',{'layout':'cards-v4-compact','x':window.winfo_x(),'y':window.winfo_y(),
            'width':window.winfo_width(),'height':window.winfo_height()})
        window.destroy()
    window.protocol('WM_DELETE_WINDOW',close)
    def tick():
        nonlocal last,last_size
        if (state/'overlay.stop').exists():close();return
        owners=read(state/'owner.json');paused=read(state/'paused.json')
        pid=owners.get('pid',0)
        alive=bool(pid and psutil.pid_exists(pid))
        if alive:
            try:alive=psutil.Process(pid).create_time()<=owners.get('at',0)
            except psutil.AccessDenied:pass
            except psutil.Error:alive=False
        started,metrics=game_snapshot(root)
        view=snapshot(read(state/'state.json'),owners,paused,time.time(),alive,
            (state/'stop.request').exists(),(state/'pause.request').exists(),game_started=started)
        view['metrics']=metrics
        size=(canvas.winfo_width(),canvas.winfo_height())
        if view!=last or size!=last_size:draw(view);last=view;last_size=size
        window.after(1000,tick)
    window.deiconify();window.update_idletasks()
    if close_after:window.after(int(close_after*1000),close)
    try:tick();window.mainloop()
    finally:lock.close()
