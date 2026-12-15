"""Share the same game-session and reset boundaries between scheduler and UI."""
from datetime import datetime,timedelta
from .core import CN

def completed(state,now):
    from .dorm_friends import POLICY
    today=datetime.fromtimestamp(now,CN).replace(hour=0,minute=0,second=0,microsecond=0)
    tomorrow=(today+timedelta(days=1)).timestamp()
    week=(today-timedelta(days=today.weekday())).timestamp()
    dorm=state.get('dormitory',{})
    weekly=state.get('weekly',{})
    rows=weekly.get('rows',{})
    return {
        'fusion':state.get('fusion',{}).get('day')==today.date().isoformat() and
                 state.get('fusion',{}).get('remaining',12)<3,
        'train':state.get('timers',{}).get('train',0)>=tomorrow,
        'dormitory':dorm.get('friends_until',0)>=tomorrow and dorm.get('friends_policy')==POLICY,
        'weekly':week<=weekly.get('checked_at',0)<=now and len(rows)==11
                 and all(r.get('complete') for r in rows.values()) and not weekly.get('unread'),
    }

def verified(state,kind,started,now):
    if not isinstance(started,(float,int)) or not 0<started<=now:
        return False
    if kind=='logistics':
        checked=state.get('logistics_checked')
    elif kind in ('weekly','chess'):
        checked=state.get(kind,{}).get('checked_at')
    elif kind=='dormitory':
        checked=state.get('dormitory',{}).get('friends_audit',{}).get('checked_at')
    else:
        checked=state.get('routine_checked_at',{}).get(kind)
    if kind in ('train','fusion','dormitory','weekly','chess'):
        today=datetime.fromtimestamp(now,CN).replace(hour=0,minute=0,second=0,microsecond=0)
        if kind=='weekly':today-=timedelta(days=today.weekday())
        started=max(started,today.timestamp())
    return isinstance(checked,(float,int)) and started<=checked<=now
