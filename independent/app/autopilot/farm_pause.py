"""Hold the native farm between actions. Never block a controller input callback."""
import threading
import time
from . import manual
from .live import emit

# These transitions advance on their own at 1x. The next step performs
# fresh recognition of the map, battle results or loot, never a queued click.
TRANSITIONS={'灰域_确认切换','自动值守_等待代理','灰域_代理确认',
             '灰域_加速结算检测','134战斗_执行计划'}


class FarmPause:
    def __init__(self,session):
        self.session=session
        self.ready=threading.Event()
        self.release=threading.Event()
        self.retry=None

    def requested(self):
        s=self.session
        return s.phase=='pausing' and time.monotonic()-s.pause_since<5

    def checkpoint(self,b,failed=None):
        # Synchronous MAA task thread. No recognition result or mouse-down
        # is carried across the pause. The Python worker handles all controls.
        if not self.requested() or b.abort.is_set():return False
        self.retry=failed
        self.release.clear()
        self.ready.set()
        while not self.release.wait(.1):
            if b.abort.is_set() or b.closed.is_set():return False
        return True

    def handles(self):
        return self.ready.is_set() or self.requested()

    def event(self,b,msg,details):
        if msg=='Node.PipelineNode.Succeeded':
            self.retry=None
            self.checkpoint(b)
        elif msg=='Node.NextList.Failed':
            self.checkpoint(b,details.get('list'))
        elif msg=='Node.NextList.Starting':
            # A fresh scan means the native timeout did not expire.
            self.retry=None

    def hold(self,b):
        s=self.session
        try:
            if b.abort.is_set() or s.phase!='pausing':
                b.interrupt()
                return
            s.original_game=b.game_process
            b.speed.select(1)
            before=sample(b)
            touched=False
            while True:
                s.idle(held=True)
                touched=touched or s.touched
                if s.phase!='resuming' or s.stop_path.exists() or (b.root/'state/pause.request').exists():
                    s.phase='stopping'
                    b.interrupt()
                    return
                s.verify_process(b)
                b.check()
                if s.switch_target:
                    s.reconnect=True
                    b.interrupt()
                    return
                after=sample(b)
                if s.auto_stamp is not None and manual.input_stamp()!=s.auto_stamp:
                    s.phase='pausing'
                    continue
                animated=(not touched and b.progress.node in TRANSITIONS
                          and before is not None and after is not None)
                if s.once or not (animated or same_view(before,after)):
                    emit('恢复','切换到单次任务' if s.once else '画面已变化，重新识别当前页面')
                    s.reconnect=True
                    b.interrupt()
                    return
                b.speed.select(None)
                b.progress.checkpoint('手动接管结束')
                s.running('原地继续：'+(b.progress.node or b.progress.task))
                return
        except Exception:
            b.interrupt()
            raise
        finally:
            self.ready.clear()
            self.release.set()


def sample(b):
    # The native Tasker thread is parked, only the separate controller can run.
    job=b.controller.post_screencap()
    end=time.monotonic()+4
    while not job.done:
        if b.abort.is_set() or time.monotonic()>end:return None
        time.sleep(.01)
    image=job.get() if job.succeeded else None
    if image is not None:return image[::6,::6,:3].astype('int16')


def same_view(a,b):
    if a is None or b is None or a.shape!=b.shape:return False
    import numpy as np
    diff=np.max(np.abs(a-b),axis=2)>45
    return diff.mean()<.15 and all(part.mean()<.45 for row in np.array_split(diff,3)
                                  for part in np.array_split(row,4,axis=1))


def retry_entry(nodes):
    # NextList.Failed uses a wall-clock timeout in MAA. Retry its recognition
    # once only if the timeout fired before the next scan could start.
    if not nodes or any(n.get('anchor') or not n.get('name') for n in nodes):return None
    return {'recognition':'DirectHit','action':'DoNothing','post_delay':0,
            'next':[('[JumpBack]' if n.get('jump_back') else '')+n['name'] for n in nodes]}
