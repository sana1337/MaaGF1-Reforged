"""No input or disk captures during an unresolved login, transaction or scene."""
import time
from .core import atomic_json, load_json
from .failures import Code
from .limits import stop_requested
from .live import emit


def ready(b):
    import win32gui, win32process
    from .runtime import gui_running
    if not b.game_process.is_running() or not win32gui.IsWindow(b.hwnd):return False
    if win32process.GetWindowThreadProcessId(b.hwnd)[1]!=b.game_process.pid:return False
    if win32gui.IsIconic(b.hwnd) or gui_running():return False
    if b.cfg['guard'].get('pause_on_focus_loss') and win32gui.GetForegroundWindow()!=b.hwnd:return False
    return not (b.tasker.running or b.tasker.stopping)


def result(job, cancelled):
    deadline=time.monotonic()+15
    while not job.done:
        if cancelled() or time.monotonic()>=deadline:return None
        time.sleep(.1)
    return job.get() if job.succeeded else None


def home_frame(b,cancelled):
    from maa.pipeline import JTemplateMatch
    from .login import layout
    if not ready(b):return False
    image=result(b.controller.post_screencap(),cancelled)
    if image is None or cancelled() or layout(image):return False
    data=b.resource.get_node_data('日训_返回基地')
    rec=data['recognition']
    params=rec['param'] if isinstance(rec,dict) else data
    spec=JTemplateMatch(**{k:v for k,v in params.items() if k in JTemplateMatch.__dataclass_fields__})
    detail=result(b.tasker.post_recognition('TemplateMatch',spec,image),cancelled)
    return bool(detail and any(n.recognition and n.recognition.hit for n in detail.nodes))


def observe(b,session):
    from .worker_watch import routine
    if not session or not session.long or session.once or session.phase!='running':return
    code=getattr(b.failure,'code',None)
    if code in (Code.STOP,Code.BINDING,Code.PROTECTED):return
    if code!=Code.HOLD and getattr(b,'auth_pending',False) is not True:return
    state=b.root/'state'
    job_id=session.request['id']
    def cancelled():
        return (session.phase!='running' or stop_requested(b.root)
                or load_json(state/'job.json',{}).get('id')!=job_id)
    emit('保活','等待人工处理，仅核对原游戏主菜单，停止所有自动输入')
    good=0
    while not cancelled():
        try:
            good=good+1 if home_frame(b,cancelled) else 0
            if good>=2 and not cancelled() and ready(b):
                marker=load_json(state/'paused.json',{})
                if marker.get('manual') or marker.get('retry_job'):return
                marker.update(retry_job=job_id,recheck_scene=True)
                if routine(b):marker['routine']=routine(b)
                atomic_json(state/'paused.json',marker)
                emit('保活','已连续确认主菜单，重新接入长期任务')
                return
        except Exception:
            good=0
        for _ in range(2 if good else 10):
            if cancelled():return
            time.sleep(1)
