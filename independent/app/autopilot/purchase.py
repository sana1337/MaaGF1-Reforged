"""At most one 10-coin procurement per week; never buys currency."""
from .failures import Code, Failure
import time
from .core import next_reset
from .quests import needed


def skip_unboxing(b,image):
    # Only called with a persisted purchase pending. The skip control
    # sits in the top strip, outside the old result-text ROI.
    if not b.ocr('^跳过',(1140,0,140,74),image):return False
    if b.ocr(r'采购币|采购\s*[xX×]',(650,500,620,200),image):return False
    b.click(1230,20)
    return True

class Purchase:
    def __init__(self,b,state,save):
        self.b,self.state,self.save=b,state,save

    def open(self):
        self.b.home()
        self.b.run('日训_基地战斗',{'日训_基地战斗':{'next':[]}})
        self.b.run('收归_展开导航',{'收归_展开导航':{'next':[]}})
        self.b.progress.begin('purchase')
        self.b.click_text('第[1一]宿舍',(850,320,360,115))
        deadline=time.monotonic()+120
        while time.monotonic()<deadline:
            if self.b.click_text('采购',(820,620,230,100),required=False):
                break
            if self.b.ocr('第[1一]宿舍',(850,320,360,115)):
                self.b.click(1008,364)
            time.sleep(1)
        else:
            self.b.fail('未找到宿舍采购入口')
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            if self.b.ocr(r'采购\s*[xX×]\s*1$',(690,580,240,65)):
                return
            time.sleep(1)
        self.b.fail('单次采购按钮未加载')

    def verify_price(self):
        from maa.pipeline import JTemplateMatch
        result=self.b.wait(self.b.tasker.post_recognition('TemplateMatch',JTemplateMatch(
            template=['Routine/purchase-coin.png'],roi=[797,530,50,45],threshold=[.94]),self.b.screen()),30).get()
        if not result or not any(n.recognition and n.recognition.hit for n in result.nodes):
            self.b.fail(Failure(Code.HOLD,'未确认单次采购使用采购币，禁止购买'))
        price=self.b.ocr('^10$',(845,535,60,35),only_rec=True)
        balance=self.b.ocr(r'^\d+$',(765,8,125,45),only_rec=True)
        if len(price)!=1 or len(balance)!=1:
            self.b.fail('未确认采购币余额或单次 10 币价格')
        return int(balance[0].text)

    def service(self,weekly,preview=False):
        record=self.state.setdefault('purchase',{})
        week=next_reset(time.time(),True)
        if record.get('week')!=week:
            record.clear()
            record.update(week=week)
        if not preview:
            missing=needed(weekly,'purchase')
            if missing==0:
                record.update(done=True,verified_by='weekly quest')
                record.pop('pending',None)
                self.save()
                return
            if missing is None:
                record['deferred']='未读取到装扮采购周任务，待下次扫描'
                self.save()
                return
            if record.get('done'):
                return
            if record.get('pending'):
                record['deferred']='上次采购结果未确认，禁止再次消费'
                self.save()
                print(record['deferred'],flush=True)
                return
        self.open()
        balance=self.verify_price()
        record['balance']=balance
        if preview or balance<10:
            if balance<10:
                record['deferred']='采购币不足 10，跳过且不购买货币'
            self.save()
            self.b.home()
            print(f'采购预检：余额 {balance}，单次 10 采购币；未消费',flush=True)
            return
        record['pending']={'balance_before':balance,'at':time.time(),'cost':10}
        self.save()
        self.b.click_text(r'采购\s*[xX×]\s*1$',(690,580,240,65))
        # Some versions ask for confirmation. Only the exact coin-and-quantity
        # prompt may be accepted; an insufficient-currency shop is never entered.
        for _ in range(15):
            if skip_unboxing(self.b,self.b.screen()):
                time.sleep(1)
                break
            prompt=self.b.ocr(r'10.*采购币|采购币.*10',(220,210,850,220))
            if prompt:
                self.b.click_text('^(确定|确认)$',(650,420,420,150))
                break
            if self.b.ocr('获得|恭喜|跳过',(0,100,1280,200)):
                break
            time.sleep(1)
        self.b.home()
        from .quests import Quests
        result=Quests(self.b,self.state,self.save).scan()
        if needed(result,'purchase')!=0:
            record['deferred']='采购后未确认周任务完成，保留待核对记录并禁止再次消费'
            self.save()
            print(record['deferred'],flush=True)
            return
        record.update(done=True,verified_by='weekly quest after purchase')
        record.pop('pending',None)
        record.pop('deferred',None)
        self.save()
