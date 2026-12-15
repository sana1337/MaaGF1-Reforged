"""Pure planning logic. Importing this module never connects to the game."""
from __future__ import annotations
import itertools
import json
import math
import os
import re
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

KEYS = ('manpower', 'ammo', 'rations', 'parts')
CN = timezone(timedelta(hours=8))

def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Windows readers (including the dashboard) may briefly hold a handle
    # without FILE_SHARE_DELETE. Preserve the old complete file and retry.
    # A unique temporary file also prevents concurrent writers sharing .tmp.
    temp=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,
                prefix=path.name+'.',suffix='.tmp',delete=False) as stream:
            temp=Path(stream.name)
            json.dump(value,stream,ensure_ascii=False,indent=2)
            if path.parent.name=='state':
                stream.flush()
                os.fsync(stream.fileno())
        for attempt in range(21):
            try:
                os.replace(temp,path)
                return
            except PermissionError:
                if attempt==20:raise
                time.sleep(.05)
    finally:
        if temp is not None:temp.unlink(missing_ok=True)

def load_json(path, default=None):
    path = Path(path)
    return json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else default

def seconds(text):
    m = re.search(r'(?<!\d)(\d{1,3})[:：](\d{2})[:：](\d{2})(?!\d)', text)
    if not m:
        return None
    h, minute, sec = map(int, m.groups())
    return h*3600 + minute*60 + sec if minute < 60 and sec < 60 else None

def pulse_countdown(text, two_fields='ms'):
    # Two-field UI timers can mean hours/minutes or minutes/seconds.
    # Reserve pulses appear after '+' and must never be treated as a countdown.
    text=re.sub(r'\s+','',text).replace('：',':')
    match=re.search(r'(?<!\d)(\d{1,2}:\d{2}(?::\d{2})?)(?!\d)',text)
    if not match:
        return None
    parts=list(map(int,match[1].split(':')))
    if any(p>=60 for p in parts[1:]):
        return None
    value=(parts[0]*3600+parts[1]*60 if two_fields=='hm' else parts[0]*60+parts[1]) if len(parts)==2 else parts[0]*3600+parts[1]*60+parts[2]
    return value if value<=12*3600 else None

def pulse_timer_unit(first,second,elapsed):
    """Observe at 1x: seconds change over a few seconds, minutes barely do."""
    def fields(text):
        m=re.search(r'(?<!\d)(\d{1,2}:\d{2}(?::\d{2})?)(?!\d)',text.replace('：',':'))
        return list(map(int,m[1].split(':'))) if m else []
    before,after=fields(first),fields(second)
    if len(after)==3:
        return 'hms'
    if len(before)!=2 or len(after)!=2 or elapsed<2:
        return None
    if after[0]>12:
        return 'ms'
    change=(before[0]*60+before[1])-(after[0]*60+after[1])
    if 2<=change<=elapsed+3:
        return 'ms'
    if change in (0,1):
        return 'hm'
    return None

def next_reset(now, weekly=False):
    dt = datetime.fromtimestamp(now, CN)
    days = 7-dt.weekday() if weekly else 1
    return (dt+timedelta(days=days)).replace(hour=0, minute=0, second=5, microsecond=0).timestamp()


def daily_time(now, cfg, tomorrow=False):
    value=cfg.get('daily_start','00:05')
    if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',value):
        raise ValueError('daily_start 必须为 HH:MM，例如 00:05')
    hour,minute=map(int,value.split(':'))
    dt=datetime.fromtimestamp(now,CN)+timedelta(days=int(tomorrow))
    return dt.replace(hour=hour,minute=minute,second=0,microsecond=0).timestamp()


def chess_quota(text):
    text=re.sub(r'\s+','',text)
    match=re.search(r'活跃对局.*?获取(\d{1,3})张',text)
    if not match or not 0<=int(match[1])<=700:
        raise ValueError('未识别到 0–700 的兵棋可获取额度')
    return int(match[1])


def chess_quota_decreased(before, after, started, ended):
    days=(datetime.fromtimestamp(ended,CN).date()-datetime.fromtimestamp(started,CN).date()).days
    return after < min(700,before+max(0,days)*100)

def validate_catalog(data):
    rows = data['missions']
    if len(rows) != 56 or len({r['id'] for r in rows}) != 56:
        raise ValueError('后勤数据必须包含 56 个不同任务')
    if data['logistics_echelons'] != [11, 12, 13, 14]:
        raise ValueError('后勤梯队必须为 11–14')
    for r in rows:
        if r['duration_minutes'] <= 0:
            raise ValueError('后勤时长无效')
        for k in KEYS:
            if r['rewards_per_run'][k] < 0 or not math.isfinite(r['rewards_per_run'][k]):
                raise ValueError('后勤奖励无效')
            if abs(r['rewards_per_hour'][k] - r['rewards_per_run'][k]*60/r['duration_minutes']) > 1e-6:
                raise ValueError('后勤效率换算不一致')
    return rows

def learn_rates(old, before, after, elapsed, known_income=None):
    """Call only around a farming segment, not around daily or collection actions."""
    if elapsed < 30:
        return old
    known_income = known_income or {}
    sample = {k: (after[k]-before[k]-known_income.get(k, 0))*3600/elapsed for k in KEYS}
    return {k: sample[k] if k not in old else .25*sample[k]+.75*old[k] for k in KEYS}

def plan_logistics(rows, stock, rates, active, free_echelons, now, cfg):
    """Enumerate compatible combinations; committed missions stay fixed.

    Evaluate both first-arrival rewards and steady hourly income over the horizon.
    The saturating utility stops a surplus resource overwhelming another shortage.
    """
    if not free_echelons:
        return {'assignments': [], 'score': 0, 'reason': '没有空闲后勤梯队'}
    if any(e not in (11,12,13,14) for e in free_echelons):
        raise ValueError('拒绝占用非后勤梯队')
    catalog = {r['id']: r for r in rows}
    busy_ids = {a['mission'] for a in active}
    candidates = [r for r in rows if r['id'] not in busy_ids and r['id'] not in cfg.get('exclude', [])]
    horizon = cfg['horizon_hours']
    projected = {k: stock[k] + min(0, rates.get(k,0))*horizon for k in KEYS}
    for a in active:
        if a['due'] <= now + horizon*3600:
            for k in KEYS:
                projected[k] += catalog[a['mission']]['rewards_per_run'][k]
    need = {k: max(cfg['target'][k]-projected[k], cfg['target'][k]*.03) for k in KEYS}
    urgency = {k: min(12, max(.01, need[k]/cfg['target'][k])) for k in KEYS}
    # Normalize resource units by target inventory, not by absolute stock.
    vectors = []
    for r in candidates:
        cycle = r['duration_minutes']/60 + cfg['dispatch_overhead_seconds']/3600
        first = r['duration_minutes']/60
        # Account for expected late pickup at the next safe farming boundary.
        first += cfg['pickup_delay_seconds']/3600
        returns = max(0, 1 + int((horizon-first)//cycle)) if horizon >= first else 0
        vectors.append([r['rewards_per_run'][k]*(returns*.75 + horizon/cycle*.25) for k in KEYS])
    capacity={k:max(0,cfg.get('storage_cap',{}).get(k,float('inf'))-max(0,projected[k])) for k in KEYS}
    best = None
    for indices in itertools.combinations(range(len(candidates)), len(free_echelons)):
        totals = [sum(vectors[i][j] for i in indices) for j in range(4)]
        score = sum(urgency[k]*math.log1p(min(totals[j],capacity[k])/cfg['target'][k]) for j,k in enumerate(KEYS))
        # Small dispatch cost breaks near ties in favor of fewer menu visits.
        score -= cfg['visit_penalty']*sum(horizon/(candidates[i]['duration_minutes']/60) for i in indices)
        if best is None or score > best[0]:
            best = score, indices
    if best is None:
        raise ValueError('可用后勤不足以分配空闲梯队')
    assignments = [{'echelon': e, 'mission': candidates[i]['id']} for e,i in zip(sorted(free_echelons), best[1])]
    totals = {k: sum(catalog[a['mission']]['rewards_per_hour'][k] for a in assignments) for k in KEYS}
    return {'assignments': assignments, 'score': best[0], 'hourly_income': totals,
            'resource_need': need, 'resource_weight': urgency, 'active_unchanged': active}
