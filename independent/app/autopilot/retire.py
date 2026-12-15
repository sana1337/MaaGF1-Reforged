"""Explicit single job. Never enter the farming bundle's unrestricted recycle graph."""
import time
from .live import emit
from .fusion import wait_for

def golden(a):
    b,g,r=a[:,:,0],a[:,:,1],a[:,:,2]
    return (r>210)&(g>120)&(b<80)

def count_stars(mask,width):
    sizes=[int(mask[:,mask.shape[1]-(i+1)*width:mask.shape[1]-i*width].sum()) for i in range(6)]
    for count in (2,3,4):
        if all(38<=s<=96 for s in sizes[:count]) and sum(sizes[count:])<=3:
            return count
    return None

def candidates(im):
    out=[]
    for y in (116,416):
        for col in range(6):
            x=31+175*col
            stars=count_stars(golden(im[y:y+22,x+67:x+153]),14)
            if not stars:continue
            # Secondary rarity color and absence of the yellow padlock.
            tag=im[y:y+33,x:x+66]
            if stars==2 and (tag.min(axis=2)>228).sum()<600:continue
            if stars==3 and ((tag[:,:,0]>156)&(tag[:,:,1]>170)&(tag[:,:,2]<150)).sum()<600:continue
            if stars==4 and ((tag[:,:,1]>156)&(tag[:,:,2]<172)&(tag[:,:,0]<175)).sum()<600:continue
            if golden(im[y+178:y+211,x+10:x+36]).sum()>230:continue
            out.append((x,y,stars))
    return out

def preview(im,warning=False):
    seen=[]
    for row in range(2 if warning else 4):
        for col in range(4):
            x,y=(272 if warning else 241)+190*col,(299 if warning else 161)+120*row
            # Every occupied slot must contain the yellow name strip and white stars.
            strip=im[y+50:y+73,x+5:x+141]
            if golden(strip).sum()<1100 and golden(strip[:,108:]).sum()<70:
                if (im[y+2:y+29,x+77:x+173].min(axis=2)>190).sum()>28:return None
                continue
            if row*4+col!=len(seen):return None
            stars=count_stars(im[y+2:y+29,x+77:x+173].min(axis=2)>190,16)
            if not stars:return None
            seen.append(stars)
    return seen

def warning_matches(b,im,rarity,n):
    return (rarity in (3,4) and 1<=n<=8 and preview(im,True)==[rarity]*n
            and b.ocr('存在高星级的稀有单位',(238,112,774,106),im)
            and b.ocr('也要回收',(238,112,774,106),im)
            and b.ocr('^确定$',(684,585,180,86),im))

def clean(im):
    return (int(golden(im[177:249,258:331]).sum())>2200
            and (im[192:458,1017:1250].min(axis=2)>200).sum()<40)

def ready(b,a):
    return bool(b.ocr('回收预览',(1010,140,210,65),a) and clean(a))

BUTTON=(1090,595,185,119)

def select_batch(b,image):
    cards=candidates(image)
    if not cards:return None
    rarity=min(stars for _,_,stars in cards)
    if rarity==2:
        emit('拆解','智能选择二星人形')
        if not b.ocr('智能选择',BUTTON,b.screen()):b.fail('智能选择入口变化，未操作')
        b.click(1185,650)
        count=None
    else:
        # Only one rarity per batch. Revalidate before each individual tap.
        picks=[card for card in cards if card[2]==rarity][:8]
        emit('拆解',f'逐一选择 {rarity} 星人形')
        for i,(x,y,n) in enumerate(picks):
            frame=b.screen()
            if ((x,y,n) not in candidates(frame)
                    or not b.ocr('^确定$' if i else '智能选择',BUTTON,frame)):
                b.fail('回收列表或星级发生变化，未继续选择')
            b.click(x+78,y+140)
        count=len(picks)
    wait_for(b,lambda a:b.ocr('^确定$',BUTTON,a),'没有确认选中人形',5)
    b.click(1188,654)
    return rarity,count

def confirm_batch(b,rarity,count):
    def valid(a):
        seen=preview(a)
        if not seen or rarity not in (2,3,4) or any(n!=rarity for n in seen):return False
        if rarity==2:
            if count is not None or len(seen)>16:return False
        elif not count or count>8 or len(seen)!=count:return False
        return bool(b.ocr('回收预览',(1010,140,210,65),a)
                    and b.ocr('^回收$',(1050,565,202,82),a))
    first=wait_for(b,valid,'预览星级或数量不匹配，禁止回收',6)
    second=b.screen()
    if not valid(second) or preview(first)!=preview(second):b.fail('二次核对回收预览失败')
    emit('拆解',f'预览复核通过，{rarity} 星 {len(preview(second))} 个可见')
    b.click(1148,604)
    if rarity in (3,4):
        wait_for(b,lambda a:warning_matches(b,a,rarity,count),'高星提示与回收预览不一致，未确认',6)
        if not warning_matches(b,b.screen(),rarity,count):b.fail('回收提示发生变化，未确认')
        emit('拆解',f'已复核提示内仅有 {count} 个 {rarity} 星')
        b.click(777,628)
    wait_for(b,lambda a:ready(b,a),'回收后出现未知提示，未自动确认',12)

def service(b):
    b.home()
    b.progress.begin('retire')
    if not b.template('日训_返回基地',b.screen()):b.fail('未确认主菜单')
    b.click(1124,296)
    wait_for(b,lambda a:b.ocr('工厂',(260,0,190,94),a)
             and b.ocr('资源回收',(36,380,148,69),a),'未确认工厂资源回收入口')
    b.click(106,418)
    for batch in range(150):
        wait_for(b,lambda a:ready(b,a),'未确认空白回收预览')
        emit('拆解','检查可回收角色')
        b.click(294,213)
        def empty(a):return b.ocr('没有可供回收的角色',(380,155,536,130),a)
        def list_page(a):return b.ocr('智能选择',(1090,595,185,119),a)
        a=wait_for(b,lambda a:empty(a) or list_page(a),'未确认回收列表或空仓提示')
        if empty(a):break
        if not list_page(a):b.fail('回收列表已变化')
        chosen=select_batch(b,a)
        if not chosen:
            emit('拆解','当前页无可核实的二至四星人形')
            b.click(105,51)
            break
        confirm_batch(b,*chosen)
        b.progress.checkpoint('已确认回收并返回空白预览')
    else:b.fail('拆解批次超过上限')
    emit('拆解',f'已核实完成 {batch} 批回收')
    b.home()
