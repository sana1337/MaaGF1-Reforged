"""One control session per locked GFL worker. Never replay an interrupted node."""
import os
import threading
import time
from .core import atomic_json,load_json
from .selection import LONG_TASKS,MENU_TASKS
from .live import emit

current=None
RATES=(None,1,2,5,7,10)

def input_stamp():
    import ctypes
    data=(ctypes.c_uint32*2)(8,0)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(data)):
        return data[1]


class Idle:
    def __init__(self):
        self.last=None
        self.since=None

    def sample(self,stamp,now):
        if stamp is None:
            self.since=self.last=None
            return None
        if self.since is None or stamp!=self.last:
            self.last=stamp
            self.since=now
        return max(0,300-int(now-self.since))


class Session:
    def __init__(self,root,request,status):
        self.root,self.request,self.status=root,request,status
        self.stop_path=root/'state/stop.request'
        self.marker=root/'state/paused.json'
        self.long=request['kind']=='long'
        self.phase='starting'
        self.speed=None
        self.rate=None
        self.resume_requested=threading.Event()
        self.original_game=None
        self.note=''
        self.pending=None
        self.switch_target=None
        self.switch_from=None
        self.interrupted_once=None
        self.once=None
        self.left=None
        self.auto_stamp=None
        self.reconnect=False
        self.lock=threading.RLock()

    def submit(self,task):
        with self.lock:
            if not self.long or self.phase not in ('paused','running') or self.once or self.pending:return False
            if task not in MENU_TASKS or self.resume_requested.is_set():return False
            self.pending=task
            if self.phase=='paused':self.resume_requested.set()
            emit('单次','已选择'+MENU_TASKS[task])
            return True

    def leaving(self):
        return self.phase=='stopping' or self.stop_path.exists() or (self.root/'state/pause.request').exists()

    def switch(self,task):
        with self.lock:
            if (self.phase!='paused' or self.leaving() or self.once or self.pending
                    or self.resume_requested.is_set() or self.switch_target
                    or task not in LONG_TASKS or task==self.request['task']):
                return False
            self.switch_target=task
            self.resume_requested.set()
            return True

    def commit_switch(self):
        # Only the worker, after the parked native task has fully detached.
        with self.lock:
            if self.leaving() or self.phase!='resuming':
                self.phase='stopping'
                return False
            target=self.switch_target
            path=self.root/'state/request.json'
            if load_json(path,{}).get('id')!=self.request['id']:
                self.phase='stopping'
                return False
            new={**self.request,'kind':'long','task':target}
            for key in ('interrupted_game','recover_battle','restart_game','defer_routine','native_recovery'):
                new.pop(key,None)
            atomic_json(path,new)
            emit('切换',self.request['task']+' → '+LONG_TASKS[target])
            self.switch_from=self.request['task']
            self.request.update(new)
            for key in set(self.request)-set(new):self.request.pop(key)
            self.long=True
            self.switch_target=None
            self.status('starting')
            return True

    def cancel_once(self):
        with self.lock:
            if self.leaving() or self.phase not in ('running','pausing','resuming'):return
            self.pending=None
            self.rate=None
            self.note='单次已中断'
            self.phase='pausing'
            self.pause_since=time.monotonic()
            last=load_json(self.marker,{})
            atomic_json(self.marker,{'reason':self.note,'manual':self.request['id'],
                                    'diagnostic':last.get('diagnostic')})
            emit('单次','已结束本次操作，保留控制窗口')

    def run_pending(self,single):
        with self.lock:
            if self.phase!='running' or not self.pending:return
            self.once,self.pending=self.pending,None
        # On error the scheduler needs the original task through diagnostic capture.
        single(self.once)
        self.once=None

    def handle_failure(self,b,exc):
        task=self.once or (None if self.long else self.request['task'])
        try:
            b.fail(str(exc),raise_error=False)
        finally:
            if task in MENU_TASKS and self.speed is not None and not self.leaving():
                self.interrupted_once=task
                self.cancel_once()
                self.once=None

    def interrupted(self):
        return self.phase in ('pausing','paused','stopping')

    def pause(self):
        with self.lock:self._pause()

    def _pause(self):
        if self.phase!='running':return
        self.pending=None
        self.rate=None
        self.pause_since=time.monotonic()
        self.phase='pausing'
        emit('等待','正在停止自动输入，恢复 1 倍速')
        atomic_json(self.marker,{'reason':'手动接管','manual':self.request['id']})

    def stop(self):
        from .launcher import request_stop
        with self.lock:self.phase='stopping'
        emit('状态','收到停止请求，保留游戏窗口')
        request_stop(self.root,True)

    def resume(self):
        with self.lock:
            if self.phase=='paused' and self.long and not self.pending and not self.switch_target:
                self.resume_requested.set()

    def attach(self,b):
        if self.phase=='resuming':
            self.verify_process(b)
            b.manual_rejoin=True
            if self.auto_stamp is not None and input_stamp()!=self.auto_stamp:
                self.note='检测到操作'
                self.phase='pausing'
                raise RuntimeError(self.note)
            b.switch_from=self.switch_from
            b.interrupted_once=self.interrupted_once
            self.switch_from=self.interrupted_once=None
            if not self.once:
                self.running('正在从当前页面重新定位')
        if self.interrupted():raise RuntimeError('已停止')
        self.speed=b.speed
        if self.phase in ('starting','resuming'):self.phase='running'

    def verify_process(self,b):
        if not self.original_game.is_running() or b.game_process.pid!=self.original_game.pid:
            self.phase='stopping'
            raise RuntimeError('原游戏进程已退出')

    def running(self,message):
        with self.lock:
            if self.phase!='resuming' or self.stop_path.exists():
                raise RuntimeError('已停止')
            self.auto_stamp=None
            self.marker.unlink(missing_ok=True)
            self.status('running')
            self.note=''
            self.phase='running'
            emit('恢复',message)

    def finish_once(self):
        if self.phase=='running':
            self.note='单次任务已结束'
            self.phase='pausing'

    def detach(self,b,drained):
        self.speed=None
        if self.phase=='pausing' and not self.stop_path.exists():
            if not drained or not b.game_process.is_running():
                raise RuntimeError('自动输入尚未结束，无法安全接管')
            b.speed.reset()
            self.original_game=b.game_process
            self.speed=b.speed
            self.rate=None
            return True
        if self.reconnect and self.phase=='resuming' and not drained:
            self.reconnect=False
            raise RuntimeError('原任务尚未完全停止，取消切换')
        if self.phase=='running':self.phase='starting'
        return False

    def idle(self,held=False):
        speed=self.speed
        if not speed:raise RuntimeError('未确认自动输入已停止')
        try:
            atomic_json(self.root/'state/owner.json',{'pid':os.getpid(),'at':time.time(),
                        'paused':True,'task':self.request['task'],'node':'手动接管'})
            self.status('paused',self.note or '手动接管')
            clock=Idle()
            self.touched=False
            initial=input_stamp() if held else None
            self.auto_stamp=None
            self.left=300 if self.long else None
            with self.lock:
                self.resume_requested.clear()
                if self.phase!='stopping':self.phase='paused'
            while self.phase=='paused' and not self.stop_path.exists() and not (self.root/'state/pause.request').exists():
                if not self.original_game.is_running():
                    self.phase='stopping'
                    break
                speed.select((self.rate or 1) if held else self.rate)
                if self.long:
                    stamp=input_stamp()
                    if held and (stamp is None or stamp!=initial):
                        import ctypes
                        if not getattr(self,'window',None) or ctypes.windll.user32.GetForegroundWindow()!=self.window:
                            self.touched=True
                        initial=stamp
                    self.left=clock.sample(stamp,time.monotonic())
                if self.resume_requested.wait(.15) or self.left==0:
                    with self.lock:
                        if self.stop_path.exists() or self.phase!='paused' or (self.root/'state/pause.request').exists():break
                        if not self.resume_requested.is_set():
                            if clock.sample(input_stamp(),time.monotonic())!=0:continue
                            self.auto_stamp=clock.last
                            emit('恢复','GFL 连续五分钟无操作，准备恢复长期任务')
                        self.once,self.pending=self.pending,None
                        self.phase='resuming'
                        self.resume_requested.clear()
                        self.rate=None
                        return
        finally:
            if not held:
                self.speed=None
                speed.close()

    def execute(self,run):
        while True:
            try:
                if self.switch_target and not self.commit_switch():
                    raise RuntimeError('取消切换')
                if self.once:
                    from runner import run_job
                    try:
                        run_job(self.root,{'kind':'once','task':self.once,'embedded':True})
                    finally:
                        self.once=None
                else:run()
            except Exception:
                if self.reconnect and self.phase=='resuming' and not self.leaving():
                    self.reconnect=False
                    continue
                if self.leaving():self.phase='stopping'
                if not self.interrupted():raise
            if self.phase=='pausing' and not self.stop_path.exists():
                self.idle()
                if self.phase=='resuming' and not self.stop_path.exists():continue
            if self.interrupted() or self.stop_path.exists():
                self.marker.unlink(missing_ok=True)
                self.status('stopped','手动停止')
            else:self.status('completed')
            return


def controlled(root,request,status,run):
    global current
    from .control_window import build
    session=Session(root,request,status)
    window=build(session)
    errors=[]
    def execute():
        try:session.execute(run)
        except Exception as exc:errors.append(exc)
    thread=threading.Thread(target=execute,name='GFL worker')
    def poll():
        if not thread.is_alive():
            window.destroy()
            return
        window.refresh()
        window.after(150,poll)
    current=session
    try:
        thread.start()
        window.after(10,poll)
        window.mainloop()
        if thread.is_alive():session.stop()
        thread.join()
        if errors:raise errors[0]
    finally:
        current=None
