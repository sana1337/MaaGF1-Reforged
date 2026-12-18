from __future__ import annotations
from collections import deque
from datetime import datetime
from .failures import Code, Failure
import json
import re
import threading
import time
import traceback
import struct
import zlib
from pathlib import Path
from .core import atomic_json, CN
from .loop_guard import LoopGuard

SECRET = re.compile(r'password|passwd|token|secret|input_text|账号|密码', re.I)

def png_bytes(image):
    """Encode the MAA BGR array with stdlib, without another imaging runtime."""
    height,width=image.shape[:2]
    rgb=image[:,:,:3][:,:,::-1].astype('uint8')
    raw=b''.join(b'\0'+row.tobytes() for row in rgb)
    def chunk(kind,data):
        return struct.pack('!I',len(data))+kind+data+struct.pack('!I',zlib.crc32(kind+data)&0xffffffff)
    return b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('!2I5B',width,height,8,2,0,0,0))+chunk(b'IDAT',zlib.compress(raw,3))+chunk(b'IEND',b'')

def scrub(value):
    if isinstance(value, dict):
        return {k: ('<redacted>' if SECRET.search(k) else scrub(v)) for k,v in value.items()}
    if isinstance(value, (tuple,list)):
        return [scrub(v) for v in value]
    if isinstance(value, str):
        if SECRET.search(value):
            return '<redacted line containing credential field>'
        return value[:12000]
    if value is None or isinstance(value, (bool,int,float)):
        return value
    return repr(value)[:4000]

class Progress:
    """Logs and repeated clicks cannot indefinitely reset the progress clock."""
    def __init__(self, cfg, now=None):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.events = deque(maxlen=500)
        self.begin('idle', now)

    def begin(self, task, now=None):
        with self.lock:
            now = time.monotonic() if now is None else now
            self.task, self.started, self.advanced, self.round_at = task, now, now, now
            self.node, self.seen, self.next_nodes = '', set(), []
            self.loop = LoopGuard(task, self.cfg)
            self.shop_closed=False
            self.board_played=False
            self.active = task != 'idle'
            self.last_image_change = now
            self.last_image = None

    def event(self, msg, detail, now=None):
        with self.lock:
            now = time.monotonic() if now is None else now
            self.events.append({'at': time.time(), 'event': msg, 'detail': scrub(detail)})
            name = detail.get('name', '')
            if msg == 'Node.NextList.Starting':
                self.node, self.next_nodes = name, detail.get('list', [])
            if msg == 'Node.PipelineNode.Succeeded':
                name=(detail.get('action_details') or {}).get('name') or (detail.get('node_details') or {}).get('name') or name
                if name.startswith(('action/','recognition/')):
                    return  # Generated UUIDs are probes, not real flow progress.
                previous = self.node
                self.node = name
                if self.task=='chess':
                    if name=='兵棋战斗_结束购买点击':
                        self.shop_closed=True
                    elif self.shop_closed and name in ('兵棋战斗_中间识别区','兵棋战斗_右下识别区'):
                        self.board_played=True
                    elif name=='兵棋战斗_进入买卡' and self.board_played:
                        # A new shop after a completed shopping and board phase
                        # starts another turn, without extending the match limit.
                        self.loop.checkpoint()
                        self.advanced=now
                        self.shop_closed=self.board_played=False
                self.loop.record(name, detail, now)
                if name in ('收归_结算', '日训_四周关闭奖励', '周常5-4E_第二次结算',
                            '兵棋重置_领取奖励', '134重置_地图待开始'):
                    self.loop.checkpoint()
                if name not in self.seen:
                    self.advanced = now
                    self.seen.add(name)
                shop=self.task=='chess' and name=='兵棋战斗_进入买卡'
                if not shop and name in self.cfg['milestones'] and previous != name and len(self.seen) >= 3:
                    self.advanced = self.round_at = now
                    self.seen = {name}

    def checkpoint(self, label):
        with self.lock:
            self.advanced = self.round_at = time.monotonic()
            self.loop.checkpoint()
            self.seen.clear()
            self.events.append({'at':time.time(), 'event':'checkpoint', 'detail':{'name':label}})

    def image(self, frame, now=None):
        if frame is None:
            return
        import numpy as np
        # Exclude header currencies/clocks; animations alone do not count as progress.
        small = frame[100:650:8, ::8, :3].astype('float32')
        with self.lock:
            now = time.monotonic() if now is None else now
            if self.last_image is None or np.mean(np.abs(small-self.last_image)) > 3:
                self.last_image_change = now
                self.last_image = small

    def reason(self, now=None, include_loop=True):
        with self.lock:
            if not self.active:
                return None
            if include_loop and self.loop.incident:
                return self.loop.message()
            now = time.monotonic() if now is None else now
            limit = self.cfg['task_no_progress_seconds'].get(self.task, self.cfg['no_progress_seconds'])
            if now-self.advanced >= limit:
                return Failure(Code.STALLED,f'{self.task} 连续 {int(now-self.advanced)} 秒没有有效节点推进，最近节点 {self.node}')
            if now-self.round_at >= self.cfg['round_timeout_seconds'].get(self.task, 1200):
                return Failure(Code.STALLED,f'{self.task} 超过本轮完成时限，疑似节点循环')
            if now-self.last_image_change >= limit and now-self.advanced >= min(180, limit):
                return Failure(Code.STALLED,'画面长期静止且流程未推进')
            return None

    def snapshot(self):
        with self.lock:
            return {'task':self.task, 'node':self.node, 'next_nodes':self.next_nodes,
                    'logic_loop':self.loop.incident,
                    'no_progress_seconds':round(time.monotonic()-self.advanced,1), 'events':list(self.events)}

class Recorder:
    def __init__(self, root, progress):
        self.root, self.progress = Path(root), progress
        self.frames = deque(maxlen=12)
        self.lock = threading.RLock()
        self.private = False

    def frame(self, image):
        if image is None or self.private:
            return
        # Keep a bounded copy. Only the periodic preview and actual incidents
        # need PNG compression, never every OCR/click round trip.
        sample=image[:,:,:3].copy()
        with self.lock:
            self.frames.append((time.time(),sample))
            if time.monotonic()-getattr(self,'last_disk_frame',0)>=30:
                target=self.root/'state/recent-frame.png'
                target.parent.mkdir(parents=True,exist_ok=True)
                temporary=target.with_suffix('.tmp')
                temporary.write_bytes(png_bytes(sample))
                temporary.replace(target)
                self.last_disk_frame=time.monotonic()
        self.progress.image(image)

    def save(self, reason, state=None, node_data=None):
        stamp = datetime.now(CN).strftime('%Y%m%d-%H%M%S-%f')
        folder = self.root/'state'/'diagnostics'/stamp
        folder.mkdir(parents=True)
        report = {'time':datetime.now(CN).isoformat(), 'reason':reason,
                  'progress':self.progress.snapshot(), 'state':scrub(state), 'node_definition':scrub(node_data)}
        atomic_json(folder/'report.json', report)
        with self.lock:
            frames = list(self.frames)
        for i,(when,sample) in enumerate(frames):
            (folder/f'{i:02d}-{int(when)}.png').write_bytes(png_bytes(sample))
        for source in (self.root/'state/debug/maafw.log',):
            if source.exists():
                try:
                    with source.open('rb') as f:
                        f.seek(max(0, source.stat().st_size-512_000))
                        tail = f.read().decode('utf-8', 'replace')
                    safe = '\n'.join(scrub(line) for line in tail.splitlines())
                    (folder/(source.parent.name+'-'+source.name)).write_text(safe, encoding='utf-8')
                except OSError:
                    pass
        (folder/'说明.txt').write_text('原因：'+reason+'\n先查看 report.json 的 progress.logic_loop、node、next_nodes、events 和 node_definition。\n按编号查看最近截图，区分页面没进入、识别不命中、点击没响应或循环跳转。\n没有截图表示尚未成功取得游戏画面。逻辑循环的恢复结果见执行日志。\n', encoding='utf-8')
        atomic_json(self.root/'state/latest-diagnostic.json', {'path':str(folder), 'reason':reason})
        return folder
