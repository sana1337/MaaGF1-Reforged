"""Independent entry points. No game connection or startup happens on import."""
import argparse
import contextlib
import os
import sys
import time
import traceback
from pathlib import Path
from autopilot.core import load_json,atomic_json
from autopilot.selection import LONG_TASKS,SHORT_TASKS,validate_job,DEV_COMMANDS

ROOT=Path(__file__).resolve().parents[1]

def login_stage(root, request, stage):
    from autopilot.live import emit
    emit('启动',stage)
    if request.get('task')!='login' or not request.get('id'):
        return
    job=load_json(root/'state/job.json',{})
    if job.get('id')==request['id'] and job.get('status')=='running':
        atomic_json(root/'state/job.json',{**job,'stage':stage,'at':time.time()})


def run_job(root,request):
    from autopilot.startup import prepare,enter_home
    from autopilot.scheduler import Scheduler
    from autopilot.runtime import Bridge
    cfg=load_json(root/'config/settings.json')
    scheduler=Scheduler(root,cfg)
    # Validate data before launching the game.
    validate_job(request)
    login_stage(root,request,'启动游戏，等待窗口就绪')
    from autopilot import manual
    resuming=manual.current is not None and manual.current.phase=='resuming'
    embedded=resuming and request['kind']=='once' and manual.current.once==request['task']
    if not resuming:prepare(root)
    login_stage(root,request,'游戏窗口已出现，加载识别资源')
    from autopilot.overlay import launch
    launch(root)
    if request['kind']=='long':
        from autopilot.live import emit
        emit('任务',LONG_TASKS[request['task']])
        recovery={'recover_battle':True} if request.get('native_recovery') and request.get('recover_battle') else {}
        if request.get('interrupted_game'):
            recovery={'recover_battle':request['interrupted_game']}
        if resuming:recovery={}
        scheduler.run(fixed_mode=request['task'],boot=True,**recovery)
        return
    b=Bridge(root,cfg)
    scheduler.b=b;b.state=scheduler.state
    try:
        if request['task']=='login':
            b.login_stage=lambda stage:login_stage(root,request,stage)
            login_stage(root,request,'已连接游戏，等待登录画面')
        b.start_agent();enter_home(b)
        task=request['task']
        if embedded:
            scheduler.single(task)
            manual.current.finish_once()
            return
        if task=='login':
            print('已核对登录成功并到达主菜单，登录验证结束。',flush=True)
            return
        if task=='logistics':
            from autopilot.logistics import Logistics
            Logistics(b,scheduler.catalog,scheduler.state,scheduler.save).service(
                b.stock(),scheduler.state['rates'].get(scheduler.state['mode'],{}),cfg['logistics'],full=True)
        elif task=='quests':
            from autopilot.quests import Quests
            Quests(b,scheduler.state,scheduler.save).scan()
        else:
            scheduler.routines(only=task,force=True)
        b.home();scheduler.save()
        if task not in ('fusion','retire'):scheduler.refresh_dashboard(short=True)
    except Exception as exc:
        if manual.current and (embedded or not manual.current.long):
            manual.current.handle_failure(b,exc)
        else:b.fail(str(exc),raise_error=False)
        raise
    finally:b.close()

def worker(root):
    from autopilot.launcher import file_lock,take_request,game_user,current_user,ensure_available
    if current_user()!=game_user(root).casefold():
        raise RuntimeError('执行器只能在 GFL 用户运行；请使用外层启动入口')
    ensure_available(root)
    with file_lock(root/'state/run.lock'):
        request=take_request(root)
        if request['kind']=='long':
            paused=load_json(root/'state/paused.json',{})
            speed=load_json(root/'state/speed.json',{})
            if (paused.get('task')=='startup' and str(paused.get('node','')).startswith('134恢复_')
                    and speed.get('pid') and 0<=time.time()-speed.get('at',0)<900):
                request['interrupted_game']={'pid':speed['pid'],'at':speed['at']}
        def status(value,reason=''):
            atomic_json(root/'state/job.json',{**request,'status':value,'reason':reason,'at':time.time()})
            from autopilot.live import emit
            if value in ('stopped','completed','paused'):
                emit('状态',{'stopped':'脚本已停止','completed':'任务已完成','paused':'已暂停，可手动接管'}[value])
        status('starting')
        logs=root/'state/logs';logs.mkdir(parents=True,exist_ok=True)
        log=logs/(time.strftime('%Y%m%d-%H%M%S')+'-'+request['id'][:8]+'.log')
        guard=None
        with log.open('a',encoding='utf-8',buffering=1) as stream,contextlib.redirect_stdout(stream),contextlib.redirect_stderr(stream):
            try:
                from autopilot.launcher import clear_start_flags
                clear_start_flags(root,request)
                state=load_json(root/'state/state.json',{})
                state.pop('maintenance_needed',None)
                if request.get('native_recovery') and request.get('defer_routine'):
                    kind=request['defer_routine']
                    state.setdefault('defer_check',{})[kind]=time.time()+3600
                    from autopilot.live import emit
                    emit('保活',SHORT_TASKS[kind]+'异常中断，一小时后重新核对进度')
                if state:atomic_json(root/'state/state.json',state)
                status('running')
                from autopilot.worker_watch import supervise,restart_bound_game
                if request['kind']=='long':guard=supervise(root,request)
                if request.get('native_recovery'):
                    from autopilot.live import emit
                    emit('保活','重新接管长期任务 '+LONG_TASKS[request['task']])
                    restart_bound_game(root,request)
                from autopilot.manual import controlled
                controlled(root,request,status,lambda:run_job(root,request))
                return 0
            except Exception as exc:
                traceback.print_exc()
                from autopilot.worker_watch import retry_initialization
                retry_initialization(root,request)
                status('failed',str(exc))
                atomic_json(root/'state/startup-error.json',{'reason':str(exc),'at':time.time()})
                return 1
            finally:
                if guard is not None:guard.set()

def main(argv=None):
    p=argparse.ArgumentParser(description='少女前线独立值守')
    p.add_argument('command',choices=['select',*('start-'+key for key in LONG_TASKS),'worker','worker-watch','pause','stop','overlay','overlay-watch',*DEV_COMMANDS])
    if DEV_COMMANDS:p.add_argument('--output',help=argparse.SUPPRESS)
    p.add_argument('--job-id',help=argparse.SUPPRESS)
    p.add_argument('--worker-pid',type=int,help=argparse.SUPPRESS)
    p.add_argument('--worker-created',type=float,help=argparse.SUPPRESS)
    args=p.parse_args(argv)
    if args.command in DEV_COMMANDS:
        from dev_cli import run
        return run(ROOT,args)
    if args.command=='select':
        from autopilot.selector import show
        show(ROOT);return 0
    if args.command.startswith('start-'):
        from autopilot.launcher import dispatch
        mode=args.command.removeprefix('start-')
        print('启动 '+LONG_TASKS[mode],flush=True)
        dispatch(ROOT,{'kind':'long','task':mode},wait=True)
        return 0
    if args.command=='worker':return worker(ROOT)
    if args.command=='worker-watch':
        if not args.job_id or not args.worker_pid or args.worker_created is None:p.error('无效的执行器看护参数')
        from autopilot.worker_watch import watch
        return watch(ROOT,args.job_id,args.worker_pid,args.worker_created)
    if args.command in ('pause','stop'):
        from autopilot.launcher import request_stop
        request_stop(ROOT,args.command=='stop');return 0
    if args.command in ('overlay','overlay-watch'):
        from autopilot.overlay import run,watch
        (run if args.command=='overlay' else watch)(ROOT);return 0
if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as exc:
        path=ROOT/'state/entry-error.json'
        atomic_json(path,{'reason':str(exc),'at':time.time()})
        if len(sys.argv)>1 and sys.argv[1]=='worker':
            request=load_json(ROOT/'state/request.json',{})
            previous=load_json(ROOT/'state/job.json',{})
            if request.get('id') and not request.get('native_recovery') and previous.get('id')!=request['id']:
                atomic_json(ROOT/'state/job.json',{**request,'status':'failed','reason':str(exc),'at':time.time()})
        print(str(exc),file=sys.stderr)
        if sys.stdout is None and len(sys.argv)>1 and sys.argv[1]=='select':
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,str(exc),'少女前线独立值守',0x10)
        raise SystemExit(1)
