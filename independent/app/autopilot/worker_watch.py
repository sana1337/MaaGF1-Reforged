"""Out-of-process supervision. No MAA calls or desktop input."""
import os
import shutil
import subprocess
import time
from datetime import datetime
from pathlib import Path
from .core import atomic_json,load_json,CN
from .selection import LONG_TASKS

HEARTBEAT_LIMIT=90
PROGRESS_LIMIT=180
RESTART_LIMIT=2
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


def retry_marker(b,session,reason):
    if not session or not session.long or session.once or session.phase!='running':return {}
    task=b.progress.task
    if task=='startup':
        if not (session.request.get('native_recovery') and reason.startswith('启动后未识别到主菜单')):return {}
    elif b.recorder.private or (task not in (*LONG_TASKS,'navigation','logistics') and not routine(b)):return {}
    elif task in LONG_TASKS and not routine(b) and reason in ("倍速联动失败：'pid'", "看护线程异常：'pid'"):
        # A missing metadata key is a failed lookup, not a conflicting game.
        # A new worker revalidates the window and its process before any input.
        return {'retry_job':session.request['id']}
    elif not routine(b) and not any(t in reason for t in ('流程失败：入口','没有有效节点推进','疑似节点循环',
            '画面长期静止','游戏窗口无响应','MAA 操作等待超时','绑定的游戏进程已退出',
            '无法取得截图','无法返回主菜单','刷图流程结束但没有到达预期结算边界',
            '逻辑循环：','游戏句柄达到硬阈值')):return {}
    if any(t in reason for t in ('用户','已请求停止','收到停止','收到暂停','不重跑',
            '最小化','失去前台','MAA 面板','倍速联动失败','禁止购买','禁止确认','人工核对')):return {}
    return {'retry_job':session.request['id'],**({'routine':routine(b)} if routine(b) else {})}


def stall_reason(owner,job_id,pid,now):
    if owner.get('pid')!=pid or owner.get('job_id')!=job_id or not owner.get('safe'):return
    if now-owner.get('at',now)>=HEARTBEAT_LIMIT:
        return f'执行器心跳中断 {HEARTBEAT_LIMIT} 秒'
    if owner.get('routine') in ROUTINES:
        if owner.get('stalled',0)>=360:return '日常任务连续 360 秒没有有效进展'
    elif owner.get('task') in (*LONG_TASKS,'navigation','logistics') and owner.get('stalled',0)>=PROGRESS_LIMIT:
        return f'主流程连续 {PROGRESS_LIMIT} 秒没有有效进展'


def launch(root,request):
    import psutil
    subprocess.Popen([str(root/'runtime/python/Scripts/pythonw.exe'),'-B','-E','-s','-X','utf8',
        str(root/'app/runner.py'),'worker-watch','--job-id',request['id'],
        '--worker-pid',str(os.getpid()),'--worker-created',str(psutil.Process().create_time())],
        cwd=root,creationflags=subprocess.CREATE_NO_WINDOW)


def retry_allowed(root,job_id,now):
    job=load_json(root/'state/job.json',{})
    if job.get('id')!=job_id or job.get('kind')!='long' or job.get('task') not in LONG_TASKS:return False
    if any((root/'state'/name).exists() for name in ('stop.request','pause.request')):return False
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


def recover(root,job_id,pid,now=None,dispatch_fn=None,reason=None):
    now=time.time() if now is None else now
    if not retry_allowed(root,job_id,now):return False
    job=load_json(root/'state/job.json')
    marker=load_json(root/'state/paused.json',{})
    reason=reason or marker.get('reason') or '执行器进程异常退出'
    folder=marker.get('diagnostic') or save_crash(root,job_id,pid,reason)
    record=load_json(root/'state/worker-recovery.json',{})
    recent=[t for t in record.get('attempts',[]) if now-t<3600]
    if len(recent)>=RESTART_LIMIT:
        if not retry_allowed(root,job_id,now):return False
        reason='执行器一小时内已自动恢复两次，停止重启并保留崩溃现场'
        atomic_json(root/'state/job.json',{**job,'status':'failed','reason':reason,'at':now})
        atomic_json(root/'state/paused.json',{'reason':reason,'diagnostic':str(folder)})
        return False
    # Check again after saving evidence: a user stop always wins the race.
    if not retry_allowed(root,job_id,now):return False
    owner=load_json(root/'state/owner.json',{})
    request={'kind':job['kind'],'task':job['task'],'native_recovery':True,'parent_id':job_id,
        'recover_battle':job['task']=='134' and owner.get('task')=='134'}
    escalate=(any(now-t<900 for t in recent) or '游戏窗口无响应' in reason or '硬阈值' in reason)
    side=marker.get('routine') or (owner.get('routine') if owner.get('job_id')==job_id else None)
    if side in ROUTINES:
        request['defer_routine']=side
        escalate=True
    if (escalate and owner.get('pid')==pid and owner.get('job_id')==job_id
            and owner.get('game_pid') and owner.get('game_created')):
        request['restart_game']=[owner['game_pid'],owner['game_created']]
    recent.append(now)
    atomic_json(root/'state/worker-recovery.json',{'attempts':recent,'last_diagnostic':str(folder),
        'job_id':job_id,'cause':reason,'restart_game':bool(request.get('restart_game'))})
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
        if reason:recover(root,job_id,pid,reason=reason)
        else:recover(root,job_id,pid)
    return 0
