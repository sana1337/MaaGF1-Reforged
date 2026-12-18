"""Out-of-process supervision. No MAA calls or desktop input."""
import os
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from .core import atomic_json,load_json,CN
from .selection import LONG_TASKS

from .failures import Code,Failure,legacy_code
from .limits import (HEARTBEAT_LIMIT,PROGRESS_LIMIT,RETRY_DELAYS,ROUTINE_LIMIT,
                     RESTART_WINDOW,ESCALATION_WINDOW,stop_requested,GUARD_POLL,DISPATCH_RETRY)

ROUTINES=('train','fusion','camp','pool','dormitory','weekly','chess','orders')


def routine(b):
    name=getattr(b,'auto_routine',None)
    return name if name in ROUTINES else None


def health(b,session):
    if not session or not session.long:return {}
    task=b.progress.task
    safe=(session.phase=='running' and not session.once and not b.recorder.private
          and (task in (*LONG_TASKS,'navigation','logistics') or routine(b)))
    return {'job_id':session.request['id'],'safe':bool(safe),'once':bool(session.once),
            'game_pid':b.game_process.pid,'game_created':b.game_process.create_time(),'routine':routine(b),
            'stalled':int(time.monotonic()-b.progress.advanced) if b.progress.active else 0}


def supervise(root,request):
    # Keep a process handle. If the guard dies before us, replace only our own guard.
    def spawn():
        try:
            return launch(root,request)
        except OSError:
            print('看护进程暂未启动，稍后重试',flush=True)
    guard=spawn()
    finished=threading.Event()
    def check():
        nonlocal guard
        while not finished.wait(GUARD_POLL):
            if guard is None or guard.poll() is not None:
                guard=spawn()
    threading.Thread(target=check,name='guard-monitor',daemon=True).start()
    return finished


def retry_initialization(root,request):
    # Before Bridge exists we cannot use Bridge.fail. Never override a decision
    # already made by a live session (including an embedded one-off).
    from .limits import stop_requested
    path=root/'state/paused.json'
    if request['kind']!='long' or path.exists() or stop_requested(root):return
    job=load_json(root/'state/job.json',{})
    if job.get('id')!=request['id'] or job.get('status')!='running':return
    atomic_json(path,{'retry_job':request['id'],'failure_code':Code.STARTUP.value,
        'recheck_startup':True,'reason':'初始化未完成，稍后重新核对启动环境'})


def retry_marker(b,session,reason):
    if not session or not session.long or session.once or session.phase!='running':
        return {}
    root=getattr(b,'root',None)
    if isinstance(root,Path) and stop_requested(root):
        return {}
    task=b.progress.task
    side=routine(b)
    code=reason.code if isinstance(reason,Failure) else legacy_code(reason)
    result={'retry_job':session.request['id']}
    if code in (Code.STOP,Code.PROTECTED,Code.BINDING,Code.HOLD):
        return {}
    if getattr(b,'auth_pending',False) is True or getattr(b,'manual_rejoin',False) is True and b.recorder.private:
        return {}
    if (task=='startup' or b.recorder.private and getattr(b,'observing_startup',False) is True):
        # An interrupted login, credential prompt or manual rejoin is never retried.
        if getattr(b,'observing_startup',False) is True and code in (Code.STALLED,Code.STARTUP,Code.PIPELINE,Code.CAPTURE,Code.UNKNOWN,Code.EXITED):
            return {**result,'recheck_startup':True}
        return result if code==Code.STARTUP and session.request.get('native_recovery') else {}
    if b.recorder.private or (task not in (*LONG_TASKS,'navigation','logistics') and not side):
        return {}
    if code==Code.PID_MISSING:
        return result if task in LONG_TASKS and not side else {}
    if side:
        return {**result,'routine':side}
    if code==Code.DIALOG:
        return {**result,'recheck_dialog':True} if task=='134' else {}
    if code==Code.DEPLOYMENT:
        return {**result,'recheck_deployment':True}
    if code==Code.UNKNOWN:
        # Re-enter through verified navigation, never escalate an unclassified
        # scene to a forced game restart just because it happened twice.
        return {**result,'recheck_scene':True}
    return result


def stall_reason(owner,job_id,pid,now):
    if owner.get('pid')!=pid or owner.get('job_id')!=job_id or not owner.get('safe'):return
    if now-owner.get('at',now)>=HEARTBEAT_LIMIT:
        return f'执行器心跳中断 {HEARTBEAT_LIMIT} 秒'
    if owner.get('routine') in ROUTINES:
        if owner.get('stalled',0)>=ROUTINE_LIMIT:return f'日常任务连续 {ROUTINE_LIMIT} 秒没有有效进展'
    elif owner.get('task') in (*LONG_TASKS,'navigation','logistics') and owner.get('stalled',0)>=PROGRESS_LIMIT:
        return f'主流程连续 {PROGRESS_LIMIT} 秒没有有效进展'


def launch(root,request):
    import psutil
    return subprocess.Popen([str(root/'runtime/python/Scripts/pythonw.exe'),'-B','-E','-s','-X','utf8',
        str(root/'app/runner.py'),'worker-watch','--job-id',request['id'],
        '--worker-pid',str(os.getpid()),'--worker-created',str(psutil.Process().create_time())],
        cwd=root,creationflags=subprocess.CREATE_NO_WINDOW)


def retry_allowed(root,job_id,now):
    job=load_json(root/'state/job.json',{})
    if job.get('id')!=job_id or job.get('kind')!='long' or job.get('task') not in LONG_TASKS:return False
    if stop_requested(root):return False
    owner=load_json(root/'state/owner.json',{})
    if owner.get('job_id')==job_id and owner.get('once'):return False
    request=load_json(root/'state/request.json',{})
    if request and request.get('id')!=job_id:return False
    if (root/'state/paused.json').exists():
        marker=load_json(root/'state/paused.json',{})
        return job.get('status') in ('running','failed') and marker.get('retry_job')==job_id and not marker.get('manual')
    return job.get('status') in ('running','starting')


def save_crash(root,job_id,pid,reason='执行器进程异常退出，内部看护未能保存故障'):
    stamp=datetime.now(CN).strftime('%Y%m%d-%H%M%S-%f')+'-native'
    folder=root/'state/diagnostics'/stamp
    folder.mkdir(parents=True)
    report={'at':time.time(),'reason':reason,
        'worker_pid':pid,'job_id':job_id,'owner':load_json(root/'state/owner.json',{}),
        'job':load_json(root/'state/job.json',{})}
    atomic_json(folder/'report.json',report)
    for name in ('state.json','speed.json','recent-frame.png'):
        source=root/'state'/name
        if source.exists():
            try:shutil.copy2(source,folder/name)
            except OSError:pass
    source=root/'state/debug/maafw.log'
    if source.exists():
        with source.open('rb') as f:
            f.seek(max(0,source.stat().st_size-512_000))
            (folder/'maafw-tail.log').write_bytes(f.read())
    atomic_json(root/'state/latest-diagnostic.json',{'path':str(folder),'reason':report['reason']})
    return folder


def recent_by_task(record, task, now):
    # Older installations stored one unlabelled list. Adopt it only on upgrade.
    source=record.get('by_task')
    if not isinstance(source,dict):
        source={record.get('task',task):record.get('attempts',[])}
    return {key:[t for t in source.get(key,[]) if isinstance(t,(float,int))
                 and 0<=now-t<RESTART_WINDOW] for key in LONG_TASKS}


def wait_for_retry(root,job_id,delay):
    deadline=time.monotonic()+delay
    while True:
        if not retry_allowed(root,job_id,time.time()):
            return False
        remaining=deadline-time.monotonic()
        if remaining<=0:
            return True
        time.sleep(min(1,remaining))


def recover(root,job_id,pid,now=None,dispatch_fn=None,reason=None):
    now=time.time() if now is None else now
    if not retry_allowed(root,job_id,now):return False
    job=load_json(root/'state/job.json')
    marker=load_json(root/'state/paused.json',{})
    reason=reason or marker.get('reason') or '执行器进程异常退出'
    try:
        folder=marker.get('diagnostic') or save_crash(root,job_id,pid,reason)
    except OSError:
        folder=''
    record=load_json(root/'state/worker-recovery.json',{})
    task=job['task']
    history=recent_by_task(record,task,now)
    recent=history[task]
    delay=RETRY_DELAYS[min(len(recent),len(RETRY_DELAYS)-1)]
    if delay:
        if not retry_allowed(root,job_id,now):return False
        atomic_json(root/'state/worker-recovery.json',{
            'job_id':job_id,'task':task,'by_task':history,'attempts':recent,
            'cause':reason,'last_diagnostic':str(folder),'retry_at':now+delay})
        if not wait_for_retry(root,job_id,delay):return False
        now+=delay
        history=recent_by_task({'by_task':history},task,now)
        recent=history[task]
    # Check again after saving evidence: a user stop always wins the race.
    if not retry_allowed(root,job_id,now):return False
    owner=load_json(root/'state/owner.json',{})
    request={'kind':job['kind'],'task':job['task'],'native_recovery':True,'parent_id':job_id,
        'recover_battle':job['task']=='134' and owner.get('task')=='134'}
    code=marker.get('failure_code') if marker.get('retry_job')==job_id else None
    if code is None:
        code=legacy_code(reason)
    escalate=any(now-t<ESCALATION_WINDOW for t in recent) or code in (Code.HUNG,Code.HANDLES)
    side=marker.get('routine') or (owner.get('routine') if owner.get('job_id')==job_id else None)
    if side in ROUTINES:
        request['defer_routine']=side
        escalate=True
    if (marker.get('recheck_deployment') or marker.get('recheck_dialog')) and job['task']=='134':
        # Re-acquire the same game. Never terminate an unidentified scene.
        request['recover_battle']=True
        escalate=False
    if marker.get('recheck_scene'):
        escalate=False
    if marker.get('recheck_startup') or code==Code.STARTUP:
        request['recover_battle']=task=='134'
        escalate=False
    if (escalate and owner.get('pid')==pid and owner.get('job_id')==job_id
            and owner.get('game_pid') and owner.get('game_created')):
        request['restart_game']=[owner['game_pid'],owner['game_created']]
    recent.append(now)
    atomic_json(root/'state/worker-recovery.json',{'attempts':recent,'by_task':history,
        'task':task,'delay_seconds':delay,'last_diagnostic':str(folder),
        'job_id':job_id,'cause':reason,'restart_game':bool(request.get('restart_game'))})
    if not retry_allowed(root,job_id,now):return False
    if dispatch_fn is None:
        from .launcher import dispatch
        dispatch_fn=dispatch
    dispatch_fn(root,request)
    return True


def restart_bound_game(root,request):
    if not request.get('native_recovery') or not request.get('restart_game'):return
    import psutil,win32ts
    from .live import emit
    pid,created=request['restart_game']
    try:
        game=psutil.Process(pid)
        if (abs(game.create_time()-created)>.01 or game.name().casefold()!='girlsfrontline.exe'
                or win32ts.ProcessIdToSessionId(pid)!=win32ts.ProcessIdToSessionId(os.getpid())):return
        if any((root/'state'/f).exists() for f in ('stop.request','pause.request','paused.json')):
            raise RuntimeError('用户已暂停，取消维护重启')
        if load_json(root/'state/job.json',{}).get('id')!=request['id']:return
        emit('保活','游戏无响应或短时间内再次故障，重新启动当前游戏')
        game.terminate()
        game.wait(20)
    except psutil.NoSuchProcess:pass


def stop_stalled(root,job_id,process,created):
    # Recheck after a grace period. Never signal a process selected by name alone.
    import psutil
    try:
        if abs(process.create_time()-created)>.01:return
        args=process.cmdline()
        if not any(Path(a).name.lower()=='runner.py' for a in args) or args[-1:]!=['worker']:return
        owner=load_json(root/'state/owner.json',{})
        reason=stall_reason(owner,job_id,process.pid,time.time())
        if not reason or not retry_allowed(root,job_id,time.time()):return
        process.terminate()
        process.wait(15)
        return reason
    except (psutil.NoSuchProcess,psutil.TimeoutExpired,psutil.AccessDenied):return


def watch(root,job_id,pid,created):
    import psutil
    from .launcher import file_lock
    try:
        process=psutil.Process(pid)
        if abs(process.create_time()-created)>.01:return 0
    except psutil.NoSuchProcess:
        process=None
    # A guard belongs to one concrete worker. Recovery starts a fresh guard.
    with file_lock(root/'state'/f'worker-watch-{pid}.lock'):
        reason=None
        while process is not None and process.is_running():
            try:
                job=load_json(root/'state/job.json',{})
                if job.get('id')!=job_id:return 0
                owner=load_json(root/'state/owner.json',{})
                if job.get('status')=='running' and stall_reason(owner,job_id,pid,time.time()):
                    time.sleep(3)
                    reason=stop_stalled(root,job_id,process,created)
                    if reason:break
            except (OSError,ValueError):
                pass
            time.sleep(2)
        handoff(root,job_id,pid,reason)
    return 0


def handoff(root,job_id,pid,reason=None):
    # Retain ownership until the next worker accepts the request. Lock
    # contention, temporary I/O errors and failed spawns are not a user stop.
    while True:
        try:
            if reason is None:return recover(root,job_id,pid)
            return recover(root,job_id,pid,reason=reason)
        except Exception as exc:
            try:
                if not retry_allowed(root,job_id,time.time()):return False
                atomic_json(root/'state/dispatch-retry.json',{'job_id':job_id,
                    'error':type(exc).__name__,'retry_at':time.time()+DISPATCH_RETRY})
                if not wait_for_retry(root,job_id,DISPATCH_RETRY):return False
            except (OSError,ValueError):
                time.sleep(DISPATCH_RETRY)
