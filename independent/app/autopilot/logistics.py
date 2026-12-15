"""Bounded, OCR-verified logistics navigation; failures preserve the scene."""
import re
import time
from .core import seconds, atomic_json
from .logistics_sidebar import RosterUncertain

CHAPTERS = ['零','一','二','三','四','五','六','七','八','九','十','十一','十二','十三']

class ReceiptArrived(Exception):
    """Restart the inventory read after a real return interrupts the page."""

class Logistics:
    def __init__(self, bridge, catalog, state, save):
        self.b, self.rows, self.state, self.save = bridge, catalog, state, save
        self.by_id = {r['id']:r for r in catalog}
        self.current_chapter = None

    def receipt_interrupt(self):
        image=self.b.screen()
        if (self.b.ocr('全体出征',(900,580,380,140),image)
                and self.b.ocr('后勤支援',(0,0,400,100),image)):
            self.b.home()
            self.current_chapter=None
            raise ReceiptArrived()

    def enter(self):
        self.b.home()
        for attempt in range(3):
            self.b.run('日训_基地战斗', {'日训_基地战斗':{
                'next':[], 'target':[935,425,1,1], 'duration':160, 'post_delay':1500}})
            self.b.progress.begin('logistics')
            for _ in range(5):
                if self.b.click_text('后勤支援', (30,175,165,110), required=False):
                    self.current_chapter = None
                    return
                time.sleep(1)
            if not self.b.template('日训_返回基地'):
                self.b.fail('战斗入口点击后页面未确认')
        self.b.fail('战斗入口三次点击后仍停留在主菜单')

    def chapter(self, chapter):
        if self.current_chapter == chapter:
            return  # inspect() still verifies the mission card's name below.
        pattern = '第'+CHAPTERS[chapter]+'战役|^(?:EP[.．]?\\s*)?0?'+str(chapter)+'$'
        for _ in range(9):
            self.receipt_interrupt()
            hits = self.b.ocr(pattern,(180,100,195,615))
            if hits:
                # Number and title may both be recognized; they belong to the same chapter.
                y_values=[r.box[1]+r.box[3]/2 for r in hits]
                if max(y_values)-min(y_values)>90:
                    self.b.fail('章节识别冲突：'+str(chapter))
                # Prefer the chapter title; the number is lower on the tile.
                r=next((r for r in hits if '战役' in r.text),hits[0]); x,y,w,h=r.box
                self.b.click(x+w/2,y+h/2)
                expected=self.by_id[f'{chapter}-1']['name']
                if not self.b.ocr(re.escape(expected),(385,140,220,125)):
                    time.sleep(1)
                    continue  # Scroll inertia or a dropped click; re-read before retry.
                self.current_chapter = chapter
                self.b.progress.checkpoint('已确认后勤章节 '+str(chapter))
                return
            if chapter < (self.current_chapter if self.current_chapter is not None else 7):
                self.b.swipe(265,200,265,650)
            else:
                self.b.swipe(265,630,265,300)
            time.sleep(1)  # Let the scrolling list settle before locating a tile.
        self.b.fail('找不到后勤章节：'+str(chapter))

    def inspect(self, mission):
        row=self.by_id[mission]
        self.chapter(row['chapter'])
        x=385+(row['mission']-1)*220
        roi=(x,135,min(215,1280-x),580)
        hits=self.b.ocr('.+',roi)
        texts=[r.text for r in hits]
        text=' '.join(texts)
        if row['name'] not in text.replace(' ',''):
            self.receipt_interrupt()
            self.b.fail('任务卡片名称未确认：'+mission)
        if '任务待机中' in text.replace(' ',''):
            return {'status':'idle','roi':roi, 'text':text}
        times=[seconds(t) for t in texts if seconds(t) is not None]
        if len(times)!=1 or times[0]>row['duration_minutes']*60*6+15:
            self.receipt_interrupt()
            self.b.fail('后勤倒计时不明确：'+mission)
        return {'status':'active', 'remaining':times[0], 'roi':roi,'text':text}

    def count(self):
        image=self.b.screen()
        hits=self.b.ocr(r'[0-4]\s*[/／]\s*4',(1100,90,135,45),image)
        if len(hits)!=1:
            self.receipt_interrupt()
            numerator=self.b.ocr(r'^[0-4]$',(1160,100,25,35),image,only_rec=True)
            denominator=self.b.ocr(r'^[/／]?4$',(1185,98,35,40),image,only_rec=True)
            if len(numerator)==1 and len(denominator)==1:
                return int(numerator[0].text)
            raise RosterUncertain('无法确认已出征梯队数')
        return int(re.search(r'([0-4])\s*[/／]',hits[0].text).group(1))

    def synchronize(self,full=True):
        from .logistics_sidebar import HomeLogistics
        active=self.state.get('logistics',[])
        cancelled=set(self.state.get('logistics_replan_due',[]))
        if active and cancelled=={a['echelon'] for a in active} and all(a['due']<=time.time()+5 for a in active):
            refreshed=[]
        else:
            refreshed=HomeLogistics(self.b,self.by_id).read()
        if any(a.get('completed')==a.get('repeats') and a.get('repeats') and a['due']<=time.time()+5 for a in refreshed):
            # Trigger the pending receipt without selecting a running echelon.
            self.state['logistics']=refreshed
            self.save()
            self.enter()
            self.b.home()
            raise ReceiptArrived()
        if len(refreshed)<4:
            # Old timers may survive manual cancellation or a game restart.
            # Only accept missing rows after two independent count reads.
            receipts=getattr(self.b,'receipts',0)
            self.enter()
            if receipts!=getattr(self.b,'receipts',0):raise ReceiptArrived()
            for _ in range(2):
                count=self.count()
                if count!=len(refreshed):
                    raise RosterUncertain(f'侧栏 {len(refreshed)} 队与后勤页 {count}/4 不符，不补派')
                time.sleep(.35)
            print(f'已核实后勤 {count}/4，只补派缺少的指定梯队',flush=True)
        pending=self.state.get('dispatch_pending')
        if pending:
            found=next((a for a in refreshed if a['echelon']==pending['echelon']),None)
            if not found:
                raise RosterUncertain('上次派遣尚未确认，不重复提交')
            if found['mission']!=pending['mission']:
                self.b.fail('上次派遣记录与主菜单后勤关卡不一致')
            self.state.pop('dispatch_pending',None)
        for a in refreshed:self.state.setdefault('last_logistics',{})[str(a['echelon'])]=a['mission']
        self.state['logistics']=refreshed
        self.state['logistics_timer_source']='主菜单左侧展开栏'
        self.state.pop('logistics_replan_due',None)
        if full:
            self.state.pop('logistics_continue_pending',None)
        self.save()
        return refreshed

    def dispatch(self, echelon, mission):
        if echelon not in (11,12,13,14):
            raise ValueError('只允许 11–14 梯队')
        info=self.inspect(mission)
        if info['status']!='idle':
            self.b.fail('后勤任务已被占用：'+mission)
        x,y,w,h=info['roi']
        self.b.click_text('行动开始',(x,590,w,125))
        self.confirm_storage_warning()
        if not self.b.ocr('选择梯队',(150,35,450,120)):
            self.receipt_interrupt()
            self.b.fail('未进入后勤梯队选择页')
        # The game's echelon picker scrolls independently of the mission list.
        pattern=rf'^(?:第\s*)?{echelon}\s*(?:梯队)?$|^梯队\s*{echelon}$'
        chosen=False
        for _ in range(9):
            if self.select_echelon(echelon,pattern):
                chosen=True
                break
            self.b.swipe(90,615,90,280)
        if not chosen:
            self.b.fail('未找到后勤梯队 '+str(echelon))
        self.set_repeat_runs(self.by_id[mission]['duration_minutes']*60)
        self.state['dispatch_pending']={'echelon':echelon,'mission':mission,'repeats':6,'at':time.time()}
        self.save()
        self.b.click_text('确定|确认|出征',(850,540,430,180))
        self.confirm_storage_warning()
        time.sleep(1)
        info=self.inspect(mission)
        if info['status']!='active':
            self.b.fail('派遣后未出现倒计时：'+mission)
        if not self.matches_echelon(info['text'],echelon):
            self.b.fail('派遣后梯队身份校验失败：'+mission)
        self.state['logistics'].append({'echelon':echelon,'mission':mission,'repeats':6,'completed':0,'due':time.time()+info['remaining']})
        self.state.pop('dispatch_pending',None)
        self.state.setdefault('last_logistics',{})[str(echelon)]=mission
        self.save()
        self.b.progress.checkpoint('后勤派遣确认 '+mission)

    @staticmethod
    def matches_echelon(text,echelon):
        chinese=['零','一','二','三','四','五','六','七','八','九','十','十一','十二','十三','十四'][echelon]
        compact=re.sub(r'\s+','',text)
        return bool(re.search(r'(?<![0-9一二三四五六七八九十])第?(?:'+chinese+'|'+str(echelon)+r')梯队',compact))

    def select_echelon(self, echelon, pattern):
        image=self.b.screen()
        hits=self.b.ocr(pattern,(20,0,140,720),image)
        if len(hits)==1:
            x,y,w,h=hits[0].box
            self.b.click(x+w/2,y+h/2)
            return True
        # Thin digits such as 11 are missed by the text detector. Locate each
        # visible label, then recognize its digit area without text detection.
        labels=self.b.ocr('^梯队$',(20,0,80,720),image)
        matches=[]
        for label in labels:
            y=max(0,label.box[1]-17)
            if y+72>720:
                continue
            digits=self.b.ocr('^'+str(echelon)+'$',(85,y,60,72),image,only_rec=True)
            if len(digits)==1:
                matches.append((110,y+36))
        if len(matches)==1:
            self.b.click(*matches[0])
            return True
        return False

    def confirm_storage_warning(self):
        if self.b.ocr('当前有资源.*存储上限|是否继续后勤支援',(240,210,800,220)):
            self.b.click_text('确定',(650,450,210,90))

    def set_repeat_runs(self, expected_seconds):
        for _ in range(7):
            frame=self.b.screen()
            hits=self.b.ocr(r'\d{1,3}[:：]\d{2}[:：]\d{2}',(1050,250,225,145),frame)
            durations=[seconds(h.text) for h in hits]
            if len(durations)!=2 or None in durations:
                self.b.fail('无法校验后勤单次时长与合计时长')
            count=self.b.ocr(r'^[1-6]$',(1190,480,65,55),frame,only_rec=True)
            if len(count)!=1:self.b.fail('后勤再次次数未明确识别')
            repeats=int(count[0].text)
            if sorted(durations)!=sorted([expected_seconds,expected_seconds*repeats]):
                self.b.fail('后勤次数、单次时长与合计时长不一致')
            if repeats==6:
                self.b.progress.checkpoint('后勤六次与合计时长已核对')
                return
            self.b.click(1212,556)
        self.b.fail('后勤次数未能设为六次执行')

    def service(self, stock, rates, cfg,full=True):
        receipts=getattr(self.b,'receipts',0)
        for retry in range(5):
            try:
                dispatched=self._service(stock,rates,cfg,full)
                return bool(dispatched or retry or getattr(self.b,'receipts',0)!=receipts)
            except ReceiptArrived:
                # The settled roster/count may have changed. Re-read it rather
                # than using the partially collected snapshot.
                continue
        self.b.fail('后勤归队连续中断核对，已保存现场')

    def _service(self, stock, rates, cfg,full=True):
        active=self.synchronize(full=full)
        free=[e for e in (11,12,13,14) if e not in {a['echelon'] for a in active}]
        from .logistics_policy import replacement_plan,resource_focus
        focus=resource_focus(self.state.get('logistics_focus'),stock,cfg)
        self.state['logistics_focus']=focus
        plan=replacement_plan(self.rows,stock,rates,active,free,self.state.get('last_logistics',{}),time.time(),cfg,focus)
        atomic_json(self.b.root/'state/latest-plan.json',plan)
        print('后勤方案：'+str(plan['assignments']),flush=True)
        # synchronize() already opened the logistics page for a short roster.
        for a in plan['assignments']:
            self.dispatch(a['echelon'],a['mission'])
        if plan['assignments']:
            self.b.home()
            verified=self.synchronize(full=False)
            for assignment in plan['assignments']:
                record=next((r for r in verified if r['echelon']==assignment['echelon']),None)
                if not record or record['mission']!=assignment['mission'] or record.get('repeats')!=6:
                    self.b.fail('主菜单未确认六次后勤派遣成功')
        self.state['logistics_checked']=time.time()
        self.save()
        return bool(plan['assignments'])
