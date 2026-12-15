"""Read-only dashboard model. All times are saved observations, never game probes."""
from datetime import datetime
from .core import CN

TASKS={'gray':'灰域探查','advance':'Advanced 0元购','134':'13-4','fusion':'融合演习','retire':'拆解二、三星人形',
       'train':'云图回廊','dormitory':'宿舍','chess':'兵棋','camp':'前进营地',
       'pool':'收归行动','weekly':'每周任务','orders':'装备制造',
       'navigation':'页面导航','idle':'等待任务','logistics':'后勤维护'}

def stamp(value):
    return datetime.fromtimestamp(value,CN).strftime('%m-%d %H:%M') if value else '尚未核对'

def countdown(due,now):
    if not due:return '待核对'
    if due<=now:return '已到期 · 待核对'
    seconds=int(due-now)
    hours,seconds=divmod(seconds,3600);minutes,seconds=divmod(seconds,60)
    return f'{hours:02}:{minutes:02}:{seconds:02}'

def snapshot(state,owner,paused,now,alive=False,stop=False,pause=False,game_started=None):
    from .session_state import completed,verified
    pending='待确认'
    done=completed(state,now)
    def fresh(kind):return verified(state,kind,game_started,now)
    timers=state.get('timers',{})
    running=bool(game_started and alive and game_started<=owner.get('at',0)<=now
                 and now-owner['at']<10 and not owner.get('paused'))
    if not game_started:
        status=detail=pending
        tone='muted'
    elif running:
        status='正在停止' if stop else ('等待安全点暂停' if pause else '运行中')
        detail=TASKS.get(owner.get('task'),owner.get('task')) or '运行中 · 等待详细状态'
        tone='ok'
    else:
        status='已暂停' if paused else ('连接中' if alive else '未运行')
        detail=paused.get('reason','等待值守启动' if not alive else '等待状态更新')
        tone='warn'
    rows=[]
    def add(label,value=pending,note='',color='muted'):rows.append((label,value,note,color))
    if done['train']:add('云图回廊','今日已完成','基础动能已处理','ok')
    elif fresh('train'):add('云图回廊','今日待完成','','warn')
    else:add('云图回廊')
    audit=state.get('dormitory',{}).get('friends_audit',{})
    if done['dormitory']:
        add('宿舍','今日已完成',f"全部好友已点赞 · {audit['visited']} 位" if audit.get('visited') else '全部好友已点赞','ok')
    elif fresh('dormitory'):
        add('宿舍','核对中',f"全部好友点赞 · 已核对 {audit.get('visited',0)} 位",'warn')
    else:add('宿舍')
    active={r['echelon']:r for r in state.get('logistics',[]) if 'echelon' in r} if fresh('logistics') else {}
    for echelon in (11,12,13,14):
        row=active.get(echelon,{})
        if row.get('mission') and row.get('due'):
            add(f'{echelon} 队  ·  {row["mission"]}',countdown(row['due'],now),
                '', 'warn' if row['due']<=now else 'text')
        else:add(f'{echelon} 队  ·  后勤')
    for kind,label in (('camp','前进营地'),('pool','收归行动')):
        if not fresh(kind):add(label)
        elif state.get('routine_ready',{}).get(kind):
            add(label,'可出发' if kind=='camp' else '可收归','','warn')
        elif kind=='camp' and timers.get(kind):
            add(label,countdown(timers[kind]-3,now),'预计远征结束','text')
        elif kind=='pool' and timers.get(kind) and state.get('pool_timer_source')=='界面倒计时':
            delay=65 if state.get('pool_timer_unit')=='hm' else 5
            add(label,countdown(timers[kind]-delay,now),'自然脉冲预计恢复','text')
        else:add(label)
    weekly=state.get('weekly',{})
    if done['weekly'] or (fresh('weekly') and weekly.get('rows')):
        total=sum(bool(r.get('complete')) for r in weekly['rows'].values())
        add('每周任务',f'{total} / 11 已完成','核对 '+stamp(weekly['checked_at']),
            'ok' if done['weekly'] else 'text')
    else:add('每周任务')
    chess=state.get('chess',{})
    if fresh('chess') and 'quota' in chess and chess.get('before_game') is None:
        add('兵棋可获取券',f'剩余 {chess["quota"]} 券',
            '核对 '+stamp(chess['checked_at'])+' · 大于 100 才开局',
            'ok' if chess['quota']<=100 else 'text')
    else:add('兵棋可获取券')
    if done['fusion']:add('融合演习','今日已完成','','ok')
    elif fresh('fusion'):add('融合演习','今日待完成','','warn')
    else:add('融合演习')
    return {'status':status,'detail':detail,'tone':tone,
            'main':TASKS.get(state.get('mode'),pending) if running else pending,
            'rows':rows,'running':running,
            'logistics_checked':stamp(state.get('logistics_checked')) if fresh('logistics') else pending}
