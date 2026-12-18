"""Weekly equipment orders; actual quota and a persisted intent prevent repeats."""
from .failures import Code, Failure
import re
import time
from .core import next_reset, seconds
from .runtime import task_options

TASK='特殊订单设置'
TYPES=('夜战装备','状态弹')

def plan_settings(root):
    _,override=task_options(root,TASK)
    data=override['特殊订单_配置']['attach']
    first,second=data['first'],data['second']
    count=int(data['first_count'])
    if first not in TYPES or second not in TYPES or not 0<=count<=20:
        raise ValueError('特殊订单类型或数量无效，第一种数量必须为 0–20')
    result={first:count}
    result[second]=result.get(second,0)+20-count
    return result

def choose_order(plan,done,remaining):
    if not 0<=remaining<=20:
        raise ValueError('本周订单余量必须为 0–20')
    for kind,count in plan.items():
        deficit=max(0,count-done.get(kind,0))
        if deficit:
            return kind,min(deficit,remaining)
    return None,0

def reconcile(record,remaining):
    pending=record.get('pending')
    if not pending:
        return
    delta=pending['before']-remaining
    if delta not in (0,pending['quantity']):
        raise ValueError('特殊订单余量变化与待确认批次不一致，请核对后再恢复')
    if delta:
        done=record.setdefault('done',{})
        done[pending['type']]=done.get(pending['type'],0)+delta
    record.pop('pending',None)

class Orders:
    def __init__(self,b,state,save):
        self.b,self.state,self.save=b,state,save

    def escape(self):
        self.b.key(27)

    def template(self,name,roi,threshold=.9):
        from maa.pipeline import JTemplateMatch
        d=self.b.wait(self.b.tasker.post_recognition('TemplateMatch',JTemplateMatch(
            template=['Routine/'+name],roi=roi,threshold=[threshold]),self.b.screen()),30).get()
        return bool(d and any(n.recognition and n.recognition.hit for n in d.nodes))

    def open(self):
        for _ in range(12):
            if not self.template('equipment-result-banner.png',[35,5,540,90],.88):
                break
            self.b.click(950,620)
        self.b.home()
        self.b.progress.begin('orders')
        for _ in range(3):
            if self.b.template('日训_返回基地'):
                self.b.click(1124,296)
            if self.b.click_text('装备制造',(0,430,195,110),required=False):
                return
            time.sleep(1)
        self.b.fail('无法从主菜单进入装备制造')

    def slots(self,open_empty=True):
        """Collect completed equipment, read timers, leave at an empty slot."""
        earliest=None
        for _ in range(5):
            if self.b.ocr('制造完成|制造完毕',(400,160,300,560)):
                self.b.click(260,685)
                # If every slot has finished, the game goes directly to results.
                # The confirmation only appears when some items are unfinished.
                for wait in range(5):
                    if self.template('equipment-result-banner.png',[35,5,540,90],.88):
                        break
                    if self.b.ocr('领取全部需要进行',(400,280,560,90)):
                        break
                    time.sleep(1)
                if self.b.ocr('领取全部需要进行',(400,280,560,90)):
                    if not self.b.ocr('^0$',(708,305,48,50),only_rec=True):
                        self.b.click(316,514)
                    if not self.b.ocr('^0$',(708,305,48,50),only_rec=True):
                        self.b.fail(Failure(Code.HOLD,'领取装备未确认零次快速制造，禁止确认'))
                    self.b.click_text('确定',(840,460,200,90))
                elif not self.template('equipment-result-banner.png',[35,5,540,90],.88):
                    self.b.fail('装备领取未出现预期确认页，未继续操作')
                for _ in range(20):
                    if self.template('equipment-result-banner.png',[35,5,540,90],.88):
                        self.b.click(950,620)
                        self.b.progress.checkpoint('已领取一件完成装备')
                    elif self.b.ocr('制造栏位解锁',(230,100,290,50)):
                        break
                    else:
                        time.sleep(1)
                else:
                    self.b.fail('装备领取结果页未能关闭')
            hits=self.b.ocr('.+',(210,160,570,560))
            for h in hits:
                duration=seconds(h.text)
                if duration is not None:
                    earliest=max(earliest or 0,duration)  # Collect a completed batch together.
            starts=[h for h in hits if '开始' in h.text and h.box[1]+h.box[3]<710]
            if starts and open_empty:
                h=min(starts,key=lambda h:h.box[1])
                self.b.click(h.box[0]+h.box[2]/2,h.box[1]+h.box[3]/2)
                return True,earliest
            from maa.pipeline import JScroll
            self.b.wait(self.b.tasker.post_action('Scroll',JScroll(target=[710,500,1,1],dy=-600)),15)
            time.sleep(1)
        return False,earliest

    def list(self):
        if not self.b.click_text('特殊订单',(300,420,125,135),required=False):
            # Stylized vertical text: click only on a verified equipment recipe.
            if not self.b.ocr('开始制造',(220,600,240,110)):
                self.b.fail('未确认装备制造配方页')
            self.b.click(360,485)
        for _ in range(5):
            hits=self.b.ocr(r'\d+\s*[/／]\s*20',(405,90,160,60))
            if len(hits)==1:
                remaining=int(re.search(r'(\d+)\s*[/／]',hits[0].text)[1])
                if 0<=remaining<=20:
                    return remaining
            time.sleep(1)
        self.b.fail('未确认特殊订单本周剩余次数')

    def select(self,kind):
        for _ in range(8):
            hits=self.b.ocr('^'+kind+'$',(205,155,350,495))
            if len(hits)==1:
                y=hits[0].box[1]
                buttons=self.b.ocr('开始制造',(985,max(150,y-10),190,min(90,670-max(150,y-10))))
                if len(buttons)==1:
                    h=buttons[0]
                    self.b.click(h.box[0]+h.box[2]/2,h.box[1]+h.box[3]/2)
                    if self.b.ocr('批量制造栏位',(300,150,370,90)):
                        return
            self.b.wait(self.b.controller.post_swipe(760,620,760,310,1200),10)
            time.sleep(1)
        self.b.fail('未找到指定特殊订单：'+kind)

    def quantity(self):
        hits=self.b.ocr(r'^[1-8]$',(635,150,70,95),only_rec=True)
        if len(hits)!=1:
            self.b.fail('无法确认批量制造数量')
        return int(hits[0].text)

    def set_quantity(self,wanted):
        capacity=self.quantity()
        wanted=min(wanted,capacity)
        if wanted==capacity:
            return wanted
        # The left edge is zero. The first usable tick is one step to its right.
        def tick(count):
            return round(255+775*count/capacity)
        actual=capacity
        for attempt in range(2):
            adjust=0 if not attempt else (10 if actual<wanted else -10)
            self.b.wait(self.b.controller.post_swipe(tick(actual),263,tick(wanted)+adjust,263,1500),10)
            time.sleep(1)
            actual=self.quantity()
            if actual==wanted:
                return wanted
            if actual>capacity:
                break
        return None

    def no_quick(self):
        # Identify the off checkbox by a tightly bounded template before commit.
        from maa.pipeline import JTemplateMatch
        def off():
            d=self.b.wait(self.b.tasker.post_recognition('TemplateMatch',JTemplateMatch(
                template=['Routine/order-quick-off.png'],roi=[205,540,60,60],threshold=[.96]),self.b.screen()),30).get()
            return bool(d and any(n.recognition and n.recognition.hit for n in d.nodes))
        if not off():
            if not self.b.ocr('启用快速制造',(250,535,180,45)):
                self.b.fail('未识别快速制造开关')
            self.b.click(233,568)
        if not off():
            self.b.fail('未确认快速制造已关闭，未下单')

    def service(self,test_one=False):
        now=time.time()
        record=self.state.setdefault('orders',{})
        week=next_reset(now,True)
        if record.get('week')!=week:
            record.clear()
            record.update(week=week,done={})
        plan=plan_settings(self.b.root)
        self.open()
        free,duration=self.slots()
        if not free:
            record['deferred']='装备槽位忙碌，等待自然完成'
            self.state['timers']['orders']=time.time()+(duration or 1800)+5
            self.save()
            self.b.home()
            return
        remaining=self.list()
        try:
            reconcile(record,remaining)
        except ValueError as exc:
            self.b.fail(str(exc))
        record['remaining']=remaining
        record['checked_at']=time.time()
        self.save()
        for batch in range(3):
            kind,count=choose_order(plan,record['done'],remaining)
            if not count:
                # Keep collecting the last batch even after the weekly quota is used.
                self.open()
                _,duration=self.slots(open_empty=False)
                self.state['timers']['orders']=time.time()+duration+5 if duration is not None else week
                self.save()
                self.b.home()
                return
            self.select(kind)
            count=self.set_quantity(1 if test_one else count)
            if count is None:
                record['deferred']='特殊订单数量未核准，未下单，一小时后再检查'
                print(record['deferred'],flush=True)
                self.state['timers']['orders']=time.time()+3600
                self.save()
                self.b.home()
                return
            self.no_quick()
            record['pending']={'type':kind,'quantity':count,'before':remaining,'at':time.time()}
            self.save()
            for attempt in range(3):
                if not self.b.ocr('批量制造栏位',(300,150,370,90)):
                    break
                self.b.click_text('开始制造',(845,525,250,95))
                time.sleep(2)
            else:
                if self.b.ocr('批量制造栏位',(300,150,370,90)):
                    self.b.fail('特殊订单提交按钮连续点击未生效，保留待确认记录')
            self.b.progress.checkpoint('特殊订单已提交，核对余量')
            time.sleep(2)
            if not self.b.ocr('制造栏位解锁',(230,100,290,50)):
                self.b.fail('特殊订单提交后未返回装备槽位页')
            free,duration=self.slots()
            print(f'特殊订单：{kind} {count} 次已下单，等待自然完成',flush=True)
            if not free:
                break
            after=self.list()
            if after!=remaining-count:
                self.b.fail('特殊订单提交后额度变化不符，保留待确认记录')
            reconcile(record,after)
            remaining=record['remaining']=after
            self.save()
            if test_one:
                break
            # Fill the other type's quota during this same factory visit.
        else:
            self.b.fail('单次访问的特殊订单批数超过预期')
        record.pop('deferred',None)
        self.state['timers']['orders']=time.time()+(duration or 1800)+5
        self.save()
        self.b.home()
