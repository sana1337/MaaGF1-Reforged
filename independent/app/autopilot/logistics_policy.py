"""Keep existing logistics until a resource actually crosses a low threshold."""
from .core import KEYS,plan_logistics

def resource_focus(previous,stock,cfg):
    low=cfg['low_threshold']
    if previous in KEYS and stock[previous]<cfg['recovered_threshold'][previous]:
        return previous
    shortages=[k for k in KEYS if stock[k]<low[k]]
    return min(shortages,key=lambda k:stock[k]/max(1,low[k])) if shortages else None

def ranked_missions(rows,focus,cfg):
    return sorted((r for r in rows if r['id'] not in cfg.get('exclude',[])),
        key=lambda r:(-r['rewards_per_hour'][focus],-sum(r['rewards_per_hour'].values()),r['duration_minutes']))

def continuation_groups(rows,active,returned,focus,cfg):
    """Only returned echelons can be changed; never recall an ongoing mission."""
    desired={r['id'] for r in ranked_missions(rows,focus,cfg)[:4]} if focus else None
    by_echelon={a['echelon']:a for a in active}
    if not returned or not set(returned)<=set(by_echelon):
        raise ValueError('后勤归队身份与记录不一致')
    keep=[e for e in returned if desired is None or by_echelon[e]['mission'] in desired]
    return keep,[e for e in returned if e not in keep]

def replacement_plan(rows,stock,rates,active,free,previous,now,cfg,focus):
    if not free:
        return {'assignments':[],'reason':'无需改派'}
    if any(e not in (11,12,13,14) for e in free):
        raise ValueError('只允许 11–14 梯队')
    used={a['mission'] for a in active}
    candidates={r['id']:r for r in rows if r['id'] not in cfg.get('exclude',[])}
    assignments=[]
    for echelon in sorted(free):
        old=previous.get(str(echelon))
        if not focus and old in candidates and old not in used:
            choice=old
        elif focus:
            choice=next(r['id'] for r in ranked_missions(rows,focus,cfg) if r['id'] not in used)
        else:
            return plan_logistics(rows,stock,rates,active,free,now,cfg)
        used.add(choice)
        assignments.append({'echelon':echelon,'mission':choice})
    return {'assignments':assignments,'reason':'低资源补给：'+focus if focus else '沿用原方案','focus':focus}

def resource_check_delay(stock,rates,mode,cfg):
    """A long guard interval, shortened only by a predicted resource boundary."""
    delay=cfg['resource_check_seconds'] if rates else cfg['initial_resource_check_seconds']
    thresholds=cfg['resources']['reserve']
    for key in KEYS:
        rate=rates.get(key,0)
        if mode in ('gray','134') and rate<0 and stock[key]>thresholds[key]:
            available=stock[key]-thresholds[key]
            delay=min(delay,max(60,available/(-rate*1.25)*3600-120))
    return delay
