"""Continue directly on the return screen; cancel only a required replacement."""
import time
from .core import load_json,atomic_json
from .logistics_policy import continuation_groups
from .logistics import Logistics

def save(b):
    atomic_json(b.root/'state/state.json',b.state)

def finish_continuation(b):
    pending=b.state.get('logistics_continue_pending')
    if not pending or not pending.get('confirmed'):
        return
    rows={r['id']:r for r in load_json(b.root/'config/logistics.json')['missions']}
    for a in b.state.get('logistics',[]):
        if a['echelon'] in pending['echelons']:
            a['completed']=0
            a['due']=time.time()+rows[a['mission']]['duration_minutes']*60*a.get('repeats',1)
    b.state.pop('logistics_continue_pending',None)
    save(b)
    b.progress.checkpoint('已直接续派原后勤')

def handle_receipt(b,image):
    hits=b.ocr('.+',(0,220,1280,370),image)
    returned={}
    for hit in hits:
        for echelon in range(1,15):
            if Logistics.matches_echelon(hit.text,echelon):
                returned[echelon]=hit
    pending=b.state.get('logistics_continue_pending')
    if pending and not set(pending['echelons']) & set(returned):
        finish_continuation(b)
    rows=load_json(b.root/'config/logistics.json')['missions']
    try:
        keep,change=continuation_groups(rows,b.state.get('logistics',[]),list(returned),
            b.state.get('logistics_focus'),b.cfg['logistics'])
    except ValueError as exc:
        b.fail(str(exc))
    # Existing single-run assignments are upgraded only after they return.
    old={a['echelon']:a for a in b.state.get('logistics',[])}
    upgrade=[e for e in keep if old[e].get('repeats',1)!=6]
    keep=[e for e in keep if e not in upgrade]
    change=list(dict.fromkeys(change+upgrade))
    if not keep:
        # Leaving this screen declines continuation for only the returned teams.
        # All other echelons remain on their existing missions.
        b.state['logistics_replan_due']=change
        save(b)
        b.click(34,38)
        b.progress.checkpoint('已领取归队后勤，准备改派或升级六次')
        return
    selected=keep if not change else keep[:1]
    b.state['logistics_continue_pending']={'echelons':selected,'at':time.time(),'confirmed':False}
    save(b)
    if not change:
        b.run('后勤',{
            '后勤':{'duration':150,'post_delay':1500,'next':['后勤_确认','后勤']},
            '后勤_确认':{'duration':150,'post_delay':1500,'next':[]}},'navigation')
    else:
        title=returned[selected[0]]
        buttons=b.ocr('^(?:再征|出征)$',(0,220,1280,400))
        tx,ty,tw,th=title.box
        nearby=[h for h in buttons if abs(h.box[0]+h.box[2]/2-(tx+tw/2))<200 and 0<h.box[1]-ty<130]
        if len(nearby)!=1:
            b.fail('未唯一识别该梯队的继续后勤按钮')
        h=nearby[0]
        b.click(h.box[0]+h.box[2]/2,h.box[1]+h.box[3]/2)
        b.run('后勤_确认',{'后勤_确认':{'duration':150,'post_delay':1500,'next':[]}},'navigation')
    b.state['logistics_continue_pending']['confirmed']=True
    save(b)
    # Commit only after the selected cards disappear or the home screen returns.
