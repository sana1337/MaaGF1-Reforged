"""Separate normal 13-4 timings from wall time between consecutive plans."""
import json
import re
import statistics
from collections import Counter
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]


def timing(lines):
    cycles=[]
    elapsed=Counter()
    counts=Counter()
    previous_plan=None
    activity='farm'
    start=replay=prev=None
    day=0
    zoom=0
    first_home=first_farm=None
    for line in lines:
        if '游戏句柄维护完成' in line:
            activity='maintenance'
            continue
        m=re.match(r'^(\d\d):(\d\d):(\d\d) \[(.*?)\] (.*)',line)
        if not m:continue
        h,minute,sec,kind,text=m.groups()
        t=int(h)*3600+int(minute)*60+int(sec)
        if prev is not None and prev-t>43200:day+=86400
        prev=t
        t+=day
        if kind=='命中' and text=='已确认游戏主菜单' and first_home is None:first_home=t
        if kind=='运行' and first_farm is None:first_farm=t
        if kind in ('运行','入口','状态','事项','恢复','启动'):
            start=replay=None
            if kind=='事项' and activity!='maintenance':
                activity='routine'
            elif activity=='farm':
                activity='transition'
        if kind in ('命中','点击') and '拆人形' in text and activity=='farm':
            activity='recycling'
        if kind=='滑动' and text=='134一体 · 地图':zoom+=1
        if kind!='点击':continue
        if text.startswith('134重置 · 再次作战 ') and start is not None and replay is None:replay=t
        if text.startswith('134战斗 · 执行计划 '):
            if previous_plan is not None and t>previous_plan:
                bucket=activity if activity!='farm' or replay is not None else 'unverified'
                elapsed[bucket]+=t-previous_plan
                counts[bucket]+=1
            if activity=='farm' and start is not None and replay is not None and start<=replay<=t:
                cycles.append((t-start,replay-start,t-replay,zoom))
            previous_plan=t
            activity='farm'
            start,replay,zoom=t,None,0

    report={'cycles':len(cycles)}
    if elapsed:
        report['intervals']={k:{'count':counts[k],'seconds':v} for k,v in elapsed.items()}
        report['plans_per_hour']=round(3600*sum(counts.values())/sum(elapsed.values()),2)
    if first_home is not None and first_farm is not None:
        report['home_to_farm_s']=first_farm-first_home
    if cycles:
        report['full_zoom_cycles']=sum(c[3]>0 for c in cycles)
        for index,key in enumerate(('total_s','battle_s','prepare_s')):
            values=[c[index] for c in cycles]
            report[key]={'median':statistics.median(values),'mean':round(statistics.mean(values),1),
                         'min':min(values),'max':max(values)}
    return report


if __name__=='__main__':
    results={}
    for file in sorted((ROOT/'state/logs').glob('*.log')):
        with file.open(encoding='utf8',errors='replace') as stream:
            report=timing(stream)
        if 'intervals' in report or 'home_to_farm_s' in report:results[file.name]=report
    print(json.dumps(results,ensure_ascii=False))
