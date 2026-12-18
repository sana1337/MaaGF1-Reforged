"""Read all logistics timers together in the home screen's left drawer."""
import re,time
from .screens import logistics_receipt
from .core import seconds
from .live import emit

def closed_arrow(frame):
    # BGR, normalized to 1280x720. Test the yellow wedge, not the white icon.
    if frame is None or frame.shape[:2]!=(720,1280):return False
    patch=frame[318:401,:48]
    yellow=(patch[:,:,2]>220)&(patch[:,:,1]>125)&(patch[:,:,0]<90)
    return (1200<=int(yellow.sum())<=1900 and yellow[32:50,:30].sum()>400
            and yellow[:,40:].sum()<60 and yellow[10:20,:10].sum()>75)

def parse_row(hits,catalog):
    clean=[(re.sub(r'\s+','',r.text),r.box) for r in hits]
    if not any('后勤支援中' in text for text,_ in clean):
        if any(text=='训练中' for text,_ in clean):
            ids=[int(t) for t,box in clean if box[0]<220 and re.fullmatch(r'[0-9]{1,2}',t)]
            if len(ids)==1 and 1<=ids[0]<=10 and not any('完成次数' in t or '剩余时间' in t for t,_ in clean):
                return None
            raise ValueError('训练中的梯队不明确，不推断空闲')
        if any(text=='作战中' for text,_ in clean):
            ids=[int(t) for t,box in clean if box[0]<220 and re.fullmatch(r'[0-9]{1,2}',t)]
            if len(ids)==1 and 1<=ids[0]<=10 and not any(seconds(t) is not None for t,_ in clean):
                return None
            raise ValueError('作战中的梯队或状态不明确，不推断空闲')
        if any('梯队' in text or seconds(text) is not None for text,_ in clean):
            raise ValueError('展开栏有未识别的梯队状态，不能当成空闲')
        return None
    teams=[int(text) for text,box in clean if box[0]<220 and re.fullmatch(r'1[1-4]',text)]
    missions=[]
    for text,box in clean:
        if 220<=box[0]<415:
            # The location pin is sometimes recognized as ©, O or Q.
            match=re.fullmatch(r'[©ⓒ◎○OoQ]?([0-9]{1,2})[-－·]([1-4])',text)
            if match:missions.append(str(int(match[1]))+'-'+match[2])
    timers=[seconds(text) for text,box in clean if box[0]>=510 and seconds(text) is not None]
    if len(teams)!=1 or len(missions)!=1 or len(timers)!=1:
        raise ValueError('展开栏梯队、关卡或剩余时间不唯一')
    mission=missions[0]
    counters=[re.fullmatch(r'([0-6])[/／]([1-6])',text) for text,box in clean if 415<=box[0]<510]
    counters=[m for m in counters if m]
    if len(counters)!=1:raise ValueError('展开栏后勤完成次数与总次数不明确')
    completed,repeats=map(int,counters[0].groups())
    if completed>repeats:raise ValueError('后勤完成次数超过派遣次数')
    if mission not in catalog or timers[0]>catalog[mission]['duration_minutes']*60*repeats+15:
        raise ValueError('展开栏关卡或倒计时不符合后勤数据')
    return {'echelon':teams[0],'mission':mission,'remaining':timers[0],
            'completed':completed,'repeats':repeats}

class RosterUncertain(RuntimeError):
    """Read-only check failed. No assignment may be inferred from this result."""


class ReceiptArrived(RosterUncertain):
    """Restart the inventory read after a real return interrupts the page."""


def open_arrow(frame):
    if getattr(frame,'shape',None)!=(720,1280,3):return False
    patch=frame[316:404,724:782]
    return int(((patch[:,:,2]>220)&(patch[:,:,1]>125)&(patch[:,:,0]<90)).sum())>=1150


def drawer_rows(frame):
    """Find the yellow team labels even when a swipe ends between two rows."""
    if getattr(frame,'shape',None)!=(720,1280,3):return []
    import numpy as np
    def yellow(img):
        return (img[:,:,2]>220)&(img[:,:,1]>125)&(img[:,:,0]<90)
    if not open_arrow(frame):return []
    band=yellow(frame[:,157:212]).sum(axis=1)>=8
    edges=np.flatnonzero(np.diff(np.r_[False,band,False]))
    spans=[(int(start),int(end)) for start,end in edges.reshape(-1,2)
           if 112<=end-start<=128 or (end==720 and 91<=end-start<=128)]
    return [max(0,y-3) for y,_ in spans]


def read_team(hits):
    ids=[int(t) for h in hits if h.box[0]<220 and
         re.fullmatch(r'(?:[1-9]|1[0-4])',t:=re.sub(r'\s+','',h.text))]
    return ids[0] if len(ids)==1 else None


class HomeLogistics:
    def __init__(self,b,catalog):self.b,self.catalog=b,catalog

    def sample(self):
        frame=self.b.screen();at=time.time();rows=[]
        anchors=drawer_rows(frame)
        if anchors:
            return self.scan(frame,anchors,at)
        if open_arrow(frame):
            if self.b.ocr('梯队空闲中|ECHELONS *STANDING *BY',(287,340,289,105),frame):
                return []
            raise ValueError('侧栏无可读梯队且未识别空闲提示')
        battle=False
        for i in range(5):
            if i==4 and not battle:break
            y=65+140*i
            hits=self.b.ocr('.+',(145,y,580,min(135,720-y)),frame)
            row=parse_row(hits,self.catalog)
            if row:
                rows.append({**row,'due':at+row['remaining']})
            elif any(re.sub(r'\s+','',h.text) in ('作战中','训练中') for h in hits):
                battle=True
        if battle and len(rows)!=4:
            raise ValueError('作战或训练行遮挡了后勤列表，未确认四队状态，不推断空闲')
        if not rows or len({r['echelon'] for r in rows})!=len(rows) or len({r['mission'] for r in rows})!=len(rows):
            raise ValueError('主菜单展开栏未能确认有效且不重复的后勤列表')
        return rows

    def scan(self,frame,anchors,at):
        b=self.b
        found={}
        # A short roster is provisional until checked against the expedition counter.
        expected={11,12,13,14}
        moved=False
        unresolved=set()
        previous=None
        reverse=False
        for page in range(12):
            ids=[];unread=False
            if not anchors:raise ValueError('翻页时未确认主菜单侧栏，保留现有派遣')
            for y in anchors:
                hits=b.ocr('.+',(145,y,580,min(135,720-y)),frame)
                team=read_team(hits)
                if team is None:
                    unread=True
                    continue
                if team in ids:raise ValueError('侧栏同页出现重复队号，保留现有派遣')
                ids.append(team)
                if team<=10:
                    if any('后勤支援中' in h.text for h in hits):
                        raise ValueError('非指定梯队正在后勤，保留现有派遣')
                    continue
                if any(h.text.strip() in ('训练中','作战中') for h in hits):
                    raise ValueError(f'{team} 队正在执行其他任务，暂不补派')
                try:row=parse_row(hits,self.catalog)
                except ValueError:
                    unresolved.add(team)
                    unread=True
                    continue
                if not row or row['echelon']!=team:
                    unresolved.add(team)
                    unread=True
                    continue
                row['due']=at+row['remaining']
                old=found.get(team)
                if old and (old['mission']!=row['mission'] or old['repeats']!=row['repeats']
                            or abs(old['due']-row['due'])>5):
                    raise ValueError('后勤翻页期间关卡或倒计时变化，未改派')
                found[team]=row
                unresolved.discard(team)
            signature=(tuple(ids),tuple(anchors))
            if previous and signature!=previous:moved=True
            compact=(page==0 and len(anchors)<=4 and anchors[0]==65 and all(y==65+140*i for i,y in enumerate(anchors)))
            exhausted=(signature==previous and (moved or anchors[-1]+130<=720))
            if expected.issubset(found) or (not unresolved and not unread and ids and (compact or exhausted)):
                if len({r['mission'] for r in found.values()})!=len(found):
                    raise ValueError('后勤关卡重复，保留现有派遣')
                return [found[k] for k in sorted(found)]
            if signature==previous or (14 in ids and 11 not in found):
                if reverse and previous==signature:break
                reverse=True
            previous=signature
            if not b.template('日训_返回基地',frame):raise ValueError('侧栏翻页前主菜单已离开')
            emit('后勤',f'侧栏已核实 {sorted(found)}，继续寻找 {sorted(expected-found.keys())}')
            if reverse:b.swipe(493,230,493,615)
            else:b.swipe(493,615,493,230)
            frame=b.screen();at=time.time();anchors=drawer_rows(frame)
        raise ValueError(f'侧栏翻页未完整核实 {sorted(expected-found.keys())} 队，保留现有派遣')

    def open_drawer(self,region):
        b=self.b
        attempts=0
        for step in range(10):
            frame=b.screen()
            # The first label normally suffices. A battle can occupy that
            # row, so restore the full search before considering a retry.
            probe=(220,100,195,75) if step<2 else region
            if open_arrow(frame) or b.ocr('后勤支援中',probe,frame):
                emit('命中','后勤支援列表，开始核对梯队、剩余次数和倒计时')
                return
            if step in (0,3,6) and closed_arrow(frame) and b.template('日训_返回基地',frame):
                attempts+=1
                emit('后勤',f'确认左侧三角仍收起，展开后勤栏（第 {attempts}/3 次）')
                b.click(20,360)
            elif step==1:
                emit('等待','后勤支援列表展开')
            time.sleep(.4)
        raise RosterUncertain(f'未确认后勤支援列表，左侧三角已点击 {attempts} 次，保留现有派遣')

    def read(self):
        b=self.b;b.home();b.progress.begin('logistics')
        region=(145,65,580,560)
        if not b.template('日训_返回基地'):b.fail('核对后勤前未确认主菜单')
        try:
            self.open_drawer(region)
            for attempt in range(3):
                try:
                    second=self.read_pair()
                    break
                except ValueError as exc:
                    if attempt==2:raise RosterUncertain(str(exc)) from exc
                    emit('后勤',f'侧栏未稳定，等待遮罩消失再读：{exc}')
                    time.sleep(.9)
        except RosterUncertain:
            # Close only a positively identified drawer. A new popup is not a drawer.
            self.close_drawer()
            raise
        emit('后勤','两次读数一致，收起侧栏 · '+('  '.join(f"{r['echelon']}队 {r['mission']}" for r in second) or '无后勤行，待核对总数'))
        self.close_drawer()
        b.progress.checkpoint('主菜单集中核对后勤完成')
        return [{k:v for k,v in r.items() if k!='remaining'} for r in second]

    def read_pair(self):
        first=self.sample();time.sleep(1);second=self.sample()
        previous={r['echelon']:r for r in first}
        if set(previous)!={r['echelon'] for r in second}:raise ValueError('后勤核对期间梯队列表发生变化')
        for row in second:
            old=previous[row['echelon']]
            if (old['mission']!=row['mission'] or old.get('repeats')!=row.get('repeats')
                    or old.get('completed')!=row.get('completed') or abs(old['due']-row['due'])>5):
                raise ValueError('后勤关卡或倒计时两次识别不一致')
        return second

    def close_drawer(self):
        b=self.b
        clicked=False
        interrupted=False
        for _ in range(10):
            frame=b.screen()
            if closed_arrow(frame) and b.template('日训_返回基地',frame):
                if interrupted:
                    raise ReceiptArrived('核对中出现归队，丢弃旧读数并重新核对')
                return
            if open_arrow(frame) and b.template('日训_返回基地',frame):
                if not clicked:
                    b.click(760,360)
                    clicked=True
            elif logistics_receipt(b,frame):
                # The receipt covers both arrows. Let the existing home handler
                # verify the returning teams and apply the continuation policy.
                emit('后勤','归队弹窗中断侧栏核对，处理后重新读取')
                b.home()
                interrupted=True
                clicked=False
            time.sleep(.45)
        b.fail('核对后勤后主菜单展开栏未确认收起')
