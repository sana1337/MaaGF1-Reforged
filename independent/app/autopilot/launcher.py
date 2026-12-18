"""Explicit launch only. Opening the selector never submits a job."""
import contextlib
import getpass
import hashlib
import json
import msvcrt
import os
import subprocess
import time
import uuid
from pathlib import Path
from .core import atomic_json,load_json
from .selection import validate_job

def game_user(root):
    return load_json(root/'config/session.json')['game_user']

def current_user():return getpass.getuser().split('\\')[-1].casefold()

def is_python(name):
    return name.startswith(('python','pypy')) or name in ('py.exe','pyw.exe')

@contextlib.contextmanager
def file_lock(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    handle=path.open('a+b');handle.seek(0)
    try:
        try:msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:raise RuntimeError('已有实例运行或正在启动，请先停止它') from None
        yield
    finally:handle.close()

def candidates(target_user):
    import psutil,win32ts,pywintypes
    try:
        snapshot=win32ts.WTSEnumerateProcesses()
    except (OSError,pywintypes.error):
        snapshot=[]
    me=os.getpid()
    sid=next((s for _,pid,_,s in snapshot if pid==me),None)
    if sid is not None:
        own=current_user()==target_user
        for _,pid,exe,owner in snapshot:
            name=(exe or '').casefold()
            if pid==me or (name!='mfaavalonia.exe' and not is_python(name)):continue
            if own and owner is not None and owner!=sid:continue
            yield pid,name,own and owner is not None
        return
    # Some Windows sessions restrict WTS enumeration.
    for p in psutil.process_iter(['name']):
        name=(p.info.get('name') or '').casefold()
        if p.pid!=me and (name=='mfaavalonia.exe' or is_python(name)):
            yield p.pid,name,False

def ensure_available(root):
    # Check the actual locked handle, not a potentially stale heartbeat/PID file.
    with file_lock(root/'state/run.lock'):pass
    import psutil
    target_user=game_user(root).casefold()
    for pid,name,verified in candidates(target_user):
        try:
            p=psutil.Process(pid)
            if not verified and (p.username() or '').split('\\')[-1].casefold()!=target_user:continue
            if name=='mfaavalonia.exe':
                raise RuntimeError('GFL 用户中旧 MAA 窗口仍在运行，请先关闭')
            args=p.cmdline() or []
            scripts={Path(a).name.lower() for a in args if str(a).lower().endswith('.py')}
            if scripts & {'watchdog.py','routine_watch.py','speedhack_safe.py'}:
                raise RuntimeError('GFL 用户中旧看门狗或独立倍速仍在运行，请先停止')
            if 'autopilot_run.py' in scripts and set(args)&{'start','run','run-134','gray','advance','134','logistics','pool','camp','train','orders','weekly','dormitory','chess'}:
                raise RuntimeError('旧值守实例仍在运行，请先停止；新程序不会接管或修改旧目录')
        except (psutil.NoSuchProcess,psutil.ZombieProcess,psutil.AccessDenied):continue

def task_name(root):
    return 'GFL-Independent-'+hashlib.sha256(str(root.resolve()).encode()).hexdigest()[:10]

def recover_launch_state(root):
    """Only for a fresh launch under launch.lock, after the worker check."""
    state=root/'state'
    # Never discard progress, configuration, recovery limits or a pending request.
    load_json(state/'state.json',{})
    archive=state/'corrupt'/f'{time.time_ns()}-{os.getpid()}'
    for name in ('job.json','owner.json','speed.json','latest-diagnostic.json',
                 'startup-error.json','paused.json'):
        path=state/name
        try:
            value=load_json(path,{})
        except (json.JSONDecodeError,UnicodeDecodeError):
            value=None
        if not isinstance(value,dict):
            archive.mkdir(parents=True,exist_ok=True)
            path.rename(archive/name)
            print(f'已隔离损坏的运行状态：{archive/name}',flush=True)


def recovery_blocked(root,request):
    state=root/'state'
    if any((state/name).exists() for name in ('stop.request','pause.request')):return True
    previous=request.get('parent_id')
    if previous and load_json(state/'job.json',{}).get('id')!=previous:return True
    if not (state/'paused.json').exists():return False
    return not previous or load_json(state/'paused.json',{}).get('retry_job')!=previous


def dispatch(root, job, wait=False):
    validate_job(job)
    process=None
    with file_lock(root/'state/launch.lock'):
        ensure_available(root)
        if job.get('native_recovery') and recovery_blocked(root,job):
            raise RuntimeError('用户停止或已有故障暂停，取消执行器自动恢复')
        if current_user()!=game_user(root).casefold():
            import win32ts
            sessions=win32ts.WTSEnumerateSessions()
            logged_on=False
            for session in sessions:
                try:
                    name=win32ts.WTSQuerySessionInformation(None,session['SessionId'],win32ts.WTSUserName)
                    logged_on=logged_on or name.casefold()==game_user(root).casefold()
                except OSError:continue
            if not logged_on:raise RuntimeError('GFL 用户尚未登录，未启动游戏或脚本')
        old=load_json(root/'state/request.json',{})
        if not job.get('native_recovery'):
            recover_launch_state(root)
        status=load_json(root/'state/job.json',{})
        if old and time.time()-old.get('created_at',0)<180 and status.get('id')!=old.get('id'):
            raise RuntimeError('上一次启动请求仍在等待 GFL 接收，请稍后查看启动状态')
        request={**job,'id':uuid.uuid4().hex,'created_at':time.time()}
        atomic_json(root/'state/request.json',request)
        try:
            if current_user()==game_user(root).casefold():
                process=subprocess.Popen([str(root/'runtime/python/Scripts/pythonw.exe'),'-E','-s','-X','utf8',
                    str(root/'app/runner.py'),'worker'],cwd=root,creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                result=subprocess.run(['powershell.exe','-NoProfile','-ExecutionPolicy','Bypass','-File',
                    str(root/'app/start_in_gfl.ps1'),'-BundleRoot',str(root),'-TaskName',task_name(root),
                    '-GameUser',game_user(root)],capture_output=True,timeout=35,creationflags=subprocess.CREATE_NO_WINDOW)
                if result.returncode:
                    message=result.stderr.decode('utf-8','replace').strip()
                    raise RuntimeError('无法向 GFL 会话启动任务，请确认 GFL 已登录。'+message[-700:])
                from .overlay import launch
                launch(root)
            if job.get('native_recovery') and process is not None:
                # The child takes run.lock, never launch.lock. Do not release
                # the parent's ownership on Popen alone.
                deadline=time.monotonic()+60
                while load_json(root/'state/job.json',{}).get('id')!=request['id']:
                    if time.monotonic()>=deadline:
                        # Only the directly spawned child, before any job was
                        # accepted. Never kill an active job on a slow disk.
                        with file_lock(root/'state/run.lock'):
                            if load_json(root/'state/job.json',{}).get('id')==request['id']:break
                            process.terminate()
                            process.wait(timeout=10)
                        raise RuntimeError('执行器未接收启动请求')
                    if process.poll() is not None:
                        if load_json(root/'state/job.json',{}).get('id')!=request['id']:
                            raise RuntimeError('新执行器在接收请求前退出')
                        break
                    time.sleep(.2)
        except Exception as exc:
            if job.get('native_recovery'):
                if (load_json(root/'state/job.json',{}).get('id')==job.get('parent_id')
                        and load_json(root/'state/request.json',{}).get('id')==request['id']):
                    atomic_json(root/'state/request.json',old)
                raise
            atomic_json(root/'state/job.json',{**request,'status':'failed','reason':str(exc),'at':time.time()})
            raise
    # Release launch.lock before waiting. The worker owns run.lock for its lifetime.
    # A scheduled headless entry in GFL remains alive until its worker finishes.
    if wait:
        from .live import follow
        follow(root,request,process)
    return request['id']

def take_request(root):
    request=validate_job(load_json(root/'state/request.json',{}))
    if not request.get('id') or not 0<=time.time()-request.get('created_at',0)<=180:
        raise RuntimeError('启动请求已过期，请重新点击启动入口')
    previous=load_json(root/'state/job.json',{})
    if previous.get('id')==request['id']:
        raise RuntimeError('该启动请求已处理，拒绝重复执行')
    if request.get('native_recovery') and recovery_blocked(root,request):
        raise RuntimeError('暂停优先，取消执行器自动恢复')
    return request


def clear_start_flags(root,request):
    for name in ('pause.request','stop.request'):
        path=root/'state'/name
        if path.exists():
            if request.get('native_recovery') or path.stat().st_mtime>request['created_at']:
                raise RuntimeError('启动期间收到用户暂停，取消启动')
            path.unlink()
    for name in ('paused.json','startup-error.json'):
        (root/'state'/name).unlink(missing_ok=True)

def request_stop(root, immediate=False):
    path=root/'state'/('stop.request' if immediate else 'pause.request')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text('user request',encoding='utf-8')
