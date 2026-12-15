"""A small, allowlisted operation stream shared by the worker log and startup CMD."""
import re
import sys
import threading
import time
from .core import load_json

_lock=threading.Lock()
_line=re.compile(r'^\d\d:\d\d:\d\d \[[^\]]{1,6}\] ')

def emit(tag,text):
    if not sys.stdout:return
    text=' '.join(str(text).split())[:240]
    with _lock:
        print(f'{time.strftime("%H:%M:%S")} [{tag}] {text}',flush=True)

def label(name):
    if not isinstance(name,str) or name.startswith(('action/','recognition/')):return ''
    return re.sub(r'^\[.*?\]','',name).replace('_',' · ').lstrip('!')[:60]

def probe(pattern,roi):
    if roi==(926,488,351,127):return '主菜单右下角的未完成作战'
    if roi[1]==23 and roi[-1]==32:return '资源数量'
    if roi[0]==145 and roi[2]==580 and roi[3]<=135:return f'后勤栏可见第 {roi[1]//140+1} 行'
    if not isinstance(pattern,str) or re.search(r'账号|密码|[a-zA-Z0-9]{8,}',pattern):return '界面文字'
    if pattern in ('.+','.*') or '\\d' in pattern:return '界面文字'
    return pattern.strip('^$').replace('|',' / ')[:56]

class Trace:
    def __init__(self):
        self.lock=threading.RLock()
        self.last=''
        self.since=self.tick=time.monotonic()
        self.recent={}

    def say(self,tag,text,repeat=False):
        with self.lock:
            now=time.monotonic()
            # Repeated recognition polls are still one wait. Preserve its start.
            if tag=='等待' and self.last==text:return
            if not repeat and now-self.recent.get((tag,text),-100)<4:return
            if len(self.recent)>128:self.recent.clear()
            self.recent[tag,text]=now
            self.last=text
            self.since=self.tick=now
            emit(tag,text)

    def heartbeat(self):
        with self.lock:
            now=time.monotonic()
            if self.last and now-self.tick>=8:
                self.tick=now
                emit('等待',f'{self.last} · 已等待 {int(now-self.since)} 秒')

    def event(self,msg,d,private=False):
        # Never forward recognition results, credential field actions, or SDK payloads.
        if private and not str(d.get('name','')).startswith('重启初始化_'):return
        if msg=='Node.NextList.Starting':
            names=[label(x.get('name') if isinstance(x,dict) else x) for x in d.get('list',[])]
            names=[n for n in names if n]
            if names:self.say('等待',' / '.join(names[:4])+(' 等' if len(names)>4 else ''))
        elif msg=='Node.Recognition.Succeeded':
            r=d.get('reco_details') or {}
            name=label(r.get('name') or d.get('name'))
            if name and r.get('algorithm')!='DirectHit':self.say('命中',name)
        elif msg=='Node.Action.Succeeded':
            a=d.get('action_details') or {}
            kind=a.get('action')
            info=a.get('detail') if isinstance(a.get('detail'),dict) else {}
            name=label(a.get('name'))
            if kind in ('Click','LongPress'):
                p=info.get('point')
                point=f'({p[0]}, {p[1]})' if isinstance(p,list) and len(p)==2 and all(isinstance(v,int) for v in p) else ''
                if name or point:self.say('点击',f'{name} {point}'.strip(),True)
            elif kind in ('Swipe','Scroll','MultiSwipe'):
                self.say('滑动',name or '移动页面',True)
            elif kind in ('ClickKey','LongPressKey'):
                self.say('按键',name or ('Esc' if info.get('key') in (27,[27]) else '功能键'),True)
            elif name=='自动值守 · 等待代理':
                self.say('等待','开始检查代理结算，尚未确认战斗结束')
        elif msg=='Node.Action.Starting' and d.get('name')=='自动值守_等待代理':
            self.say('等待','灰域代理战斗结束')

def follow(root,request,process=None):
    """Tail only this job. A slow console never blocks the game controller."""
    state=root/'state'
    job_id=request['id']
    path=None
    offset=0
    deadline=time.monotonic()+180
    attached=False
    def drain():
        nonlocal path,offset
        if path is None:
            path=max((state/'logs').glob('*-'+job_id[:8]+'.log'),default=None)
        if path is None:return
        with path.open('rb') as stream:
            stream.seek(offset)
            for raw in stream:
                if not raw.endswith(b'\n'):break
                offset+=len(raw)
                line=raw.decode('utf-8','replace').rstrip()
                if _line.match(line):print(line,flush=True)
    emit('启动','等待 GFL 执行器接收任务')
    while True:
        job=load_json(state/'job.json',{})
        done=process is not None and process.poll() is not None
        if job.get('id')==job_id:
            attached=True
            if process is None:
                done=job.get('status') in ('completed','stopped','failed')
                if not done:
                    from .launcher import file_lock
                    try:
                        with file_lock(state/'run.lock'):done=True
                    except RuntimeError:pass
        elif attached:
            if job.get('parent_id')==job_id and job.get('native_recovery'):
                drain()
                emit('保活','已接入恢复后的执行器')
                return follow(root,job)
            break
        elif process is None and time.monotonic()>deadline:
            raise RuntimeError('GFL 未在 180 秒内接收启动请求')
        try:drain()
        except PermissionError:pass
        if done:
            if request.get('kind')=='long' and job.get('status') in ('running','failed'):
                from .worker_watch import retry_allowed
                pending=load_json(state/'request.json',{})
                if pending.get('parent_id')==job_id or retry_allowed(root,job_id,time.time()):
                    until=time.monotonic()+20
                    while time.monotonic()<until:
                        new=load_json(state/'job.json',{})
                        if new.get('id')!=job_id:
                            if new.get('parent_id')==job_id and new.get('native_recovery'):
                                emit('保活','已接入恢复后的执行器')
                                return follow(root,new)
                            break
                        if any((state/f).exists() for f in ('pause.request','stop.request')):break
                        time.sleep(.25)
            break
        time.sleep(.25)
    code=process.wait() if process is not None else 0
    final=load_json(state/'job.json',{})
    if final.get('id')==job_id and final.get('status')=='failed':
        from .diagnostics import scrub
        raise RuntimeError('执行器已停止，'+str(scrub(final.get('reason','请查看故障现场')))[:180])
    if code:raise RuntimeError('执行器已停止，请查看 state/job.json 与故障现场')
