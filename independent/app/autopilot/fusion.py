"""Daily Sangvis drills. Confirm only the exact basic-energy sweep."""
import re
import time
from datetime import datetime
from .core import CN,daily_time
from .live import emit

STAGES=('防卫构思集训','开发调节操练','解密算法练习')

def stage(now):
    return (0,1,2,0,1,2,2)[datetime.fromtimestamp(now,CN).weekday()]

def confirm(text,n):
    return 1<=n<=4 and bool(re.fullmatch(
        rf'是否要花费{3*n}点基础势能[，,]?来进行{n}次战役[？?]?',re.sub(r'\s+','',text)))

def wait_for(b,test,message,limit=14):
    until=time.monotonic()+limit
    while time.monotonic()<until:
        b.check()
        image=b.screen()
        if test(image):return image
        time.sleep(.35)
    b.fail(message)

def energy(b,im):
    if not b.ocr('融合演习',(420,120,300,100),im):return None
    hits=b.ocr(r'^(?:[0-9]|1[0-2]|0点发放)$',(930,110,74,41),im)
    if len(hits)==1:return 0 if hits[0].text=='0点发放' else int(hits[0].text)

def eligible(b,im,index):
    x=(609,903,1197)[index]
    region=im[261:286,x:x+60]
    return (int(((region[:,:,2]>200)&(region[:,:,1]<115)).sum())>130
            and b.ocr('[Xx×]3倍',(x-4,250,73,42),im)
            and b.ocr(STAGES[index],(400+295*index,288,277,43),im))

def advanced(b,im):
    return (int((im[413:443,1142:1172].min(axis=2)>224).sum())>=65
            and b.ocr('高级训练密钥',(988,373,200,34),im))

def service(b,state,save,cfg,inspect=False):
    b.home()
    b.run('日训_基地战斗',{'日训_模拟作战':{'next':['融合_选择']},
          '融合_选择':{'recognition':'OCR','expected':'融合演习','roi':[178,565,151,155],
                    'action':'LongPress','duration':110,'post_delay':850,'next':[]}},'fusion',timeout=65)
    day=datetime.fromtimestamp(time.time(),CN).date()
    index=stage(time.time())
    def same_day():return datetime.fromtimestamp(time.time(),CN).date()==day
    frame=wait_for(b,lambda im:energy(b,im) is not None,'未读到融合演习基础势能')
    before=energy(b,frame)
    if before is None or energy(b,b.screen())!=before:b.fail('融合演习势能两次读数不一致')
    n=before//3
    emit('融合演习',f'{STAGES[index]}，基础势能 {before}，可扫荡 {n} 次')
    remaining=before
    if n and not inspect:
        if not eligible(b,frame,index):b.fail('当天关卡不匹配三倍标识，未扫荡')
        if index==2 and not advanced(b,frame):
            b.click(1191,470)
            time.sleep(.5)
        im=b.screen()
        if not (same_day() and eligible(b,im,index) and energy(b,im)==before
                and (index!=2 or advanced(b,im))):
            b.fail('三倍关卡、基础势能或高级训练密钥未确认')
        b.click((550,836,1130)[index],600)
        def dialog(a):
            return (b.ocr(STAGES[index],(400,150,380,80),a)
                    and b.ocr('智能扫荡',(892,562,220,81),a))
        wait_for(b,dialog,'融合演习作战设置不匹配')
        for _ in range(n):
            b.click(1080,520)
            time.sleep(.32)
        im=b.screen()
        if not dialog(im) or im[566:576,973:1030,1].mean()<165:
            b.fail('智能扫荡未启用')
        b.click(1000,599)
        def valid(a):
            text=''.join(v.text for v in b.ocr('.+',(248,229,785,180),a))
            return confirm(text,n) and b.ocr('确定',(650,452,210,88),a)
        wait_for(b,valid,'消耗与基础势能不符，未确认扫荡',6)
        if not same_day() or not valid(b.screen()):b.fail('融合演习确认窗口变化')
        emit('融合演习',f'确认只使用 {3*n} 点基础势能，扫荡 {n} 次')
        b.click(748,491)
        wait_for(b,lambda a:b.ocr('领取奖励',(48,190,445,115),a)
                 and b.ocr(f'完成了{n}次扫荡',(48,190,445,115),a),'未确认扫荡奖励，禁止重复提交',35)
        b.click(1060,659)
        remaining=before-3*n
        wait_for(b,lambda a:energy(b,a)==remaining,'扫荡后基础势能未按预计扣减')
    if not same_day():b.fail('跨日，重新核对融合演习')
    now=time.time()
    state.setdefault('routine_checked_at',{})['fusion']=now
    state.setdefault('routine_ready',{})['fusion']=remaining>=3
    state['fusion']={'stage':STAGES[index],'remaining':remaining,'day':day.isoformat()}
    if remaining<3:state['timers']['fusion']=daily_time(now,cfg,tomorrow=True)
    else:state['timers'].pop('fusion',None)
    save()
    b.home()
