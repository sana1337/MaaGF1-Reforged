"""Handle a leftover farm before home chores, independently of the next mode."""
import re
import time
from .failures import Code,Failure
from .runtime import task_options
from .live import emit


def gray_proxy_visible(b,frame):
    return (b.ocr('^代理作战$',(914,590,191,130),frame)
            and b.ocr('^结束回合$',(1080,600,200,120),frame)
            and b.ocr('^终止作战$',(240,0,146,95),frame)
            and b.ocr('^友方梯队$',(0,95,1280,501),frame))


def finish_gray(b,frame=None):
    from .farm_profiles import prepare_gray
    from .gray_entry import preview_visible
    emit('恢复','接回中断的灰域战斗，等本局结算后切换任务')
    b.progress.begin('startup')
    _,graph=task_options(b.root,b.cfg['farm_tasks']['gray'])
    graph=prepare_gray(graph,False)
    # End at the first verified map. Never start another encounter here.
    graph['自动值守_灰域边界']={'recognition':'OCR','roi':[744,61,443,113],
        'expected':'变化','action':'DoNothing','next':[]}
    graph['灰域_入口奖励']['next']=list(graph['灰域_结算检测']['next'])
    for _ in range(25):
        b.check()
        image=frame if frame is not None else b.screen()
        frame=None
        if gray_proxy_visible(b,image):
            b.recorder.private=False
            if not gray_proxy_visible(b,b.screen()):continue
            b.click(1000,660)
            entry='灰域_代理确认'
        elif b.ocr('代理介入中',(480,8,330,95),image):
            entry='自动值守_等待代理'
        elif b.ocr('歼灭敌人',(158,276,118,73),image) and b.ocr('战斗回合',(0,200,550,300),image):
            entry='灰域_加速结算检测'
        elif preview_visible(b,image):
            entry='自动值守_关闭结算预览'
        elif b.ocr('^领取奖励$',(33,182,310,103),image) and b.ocr('^REWARD$',(1070,190,168,98),image):
            entry='灰域_入口奖励'
        elif b.ocr('回合后变化',(744,61,443,113),image):
            b.home()
            return
        else:
            time.sleep(.6)
            continue
        b.recorder.private=False
        detail=b.run(entry,graph,'gray',timeout=165)
        if not detail or '自动值守_灰域边界' not in {n.name for n in detail.nodes}:
            b.fail('中断的灰域作战未确认结算，停止切换')
        b.home()
        emit('恢复','灰域遗留作战已结算，已返回主菜单')
        return
    b.fail(Failure(Code.HOLD,'未能核对中断的灰域作战页面，未操作未知战局'))


def advance_map(b,image):
    return (b.ocr('卷积核',(5,470,410,244),image)
            and b.ocr('章节总进度',(810,0,360,100),image))


def advance_predeploy(b,image):
    # 0-cost collection can leave the next round at the empty deployment
    # screen. A real battle or an already deployed squad must never match.
    return (previous_mode(getattr(b,'state',None))=='advance'
            and b.ocr('^任务选择$',(0,0,155,95),image)
            and b.ocr('^00$',(406,22,79,64),image)
            and b.ocr('^开始作战$',(990,590,290,130),image)
            and b.ocr('^点击指挥部进行部署$',(990,590,290,130),image))


def resume_settlement(b):
    # Only enter the existing sortie and collect a completed result. Never
    # terminate an active sortie or send map controls to an unknown screen.
    b.progress.begin('startup')
    frame=b.screen()
    if not (b.ocr('不能同时进行多个作战',(285,245,710,135),frame)
            and b.ocr('确定',(660,455,180,85),frame)):
        b.fail(Failure(Code.HOLD,'已有作战提示发生变化，停止并保留现场'))
    b.click(750,495)
    collect_result(b)


def collect_result(b,advance=False):
    collected=False
    turn_sent=False
    for _ in range(24):
        time.sleep(1)
        b.check()
        image=b.screen()
        if (b.ocr('战斗回合',(0,200,550,300),image)
                and b.ocr('歼灭敌人',(0,200,550,300),image)):
            collected=True
        elif advance_map(b,image) or (collected and (b.template('日训_返回基地',image)
                                      or b.ocr('回合后变化',(744,61,443,113),image))):
            b.home()
            b.progress.checkpoint('已结算遗留作战并返回主菜单')
            emit('恢复','已确认遗留作战结算，返回主菜单')
            return
        elif not collected:
            if (advance and not turn_sent and b.ocr('^结束回合$',(1080,600,200,120),image)
                    and b.ocr('^终止作战$',(240,0,146,95),image)
                    and b.ocr('^0?1$',(390,20,110,80),image)
                    and not b.ocr('代理作战',(914,590,191,130),image)):
                b.click(1190,671)
                turn_sent=True
            continue
        elif not (b.ocr('获得战利品',(0,150,450,150),image)
                  or (b.ocr('GENERAL|RARE|EPOCHAL|SPECIAL|EXTRA|LEGENDARY',(700,50,550,510),image)
                      and b.ocr('枪种',(0,110,450,125),image))):
            continue
        b.click(1100,660)
        time.sleep(1)
    b.fail('遗留作战尚未结算或未确认返回页面，已暂停，未终止作战')


def resume_134(hits):
    # This region is the bottom-right resume card, never the logistics list.
    text=[re.sub(r'\s+', '', h.text) for h in hits]
    return ('返回作战' in text and
            any(re.fullmatch(r'(?:EP[.．]?13)?13[-－–]4', t, re.I) for t in text))


def recovery_nodes(root):
    _,nodes=task_options(root,'13-4倍速适配')
    recovery={name:value for name,value in nodes.items() if name.startswith('134恢复_')}
    # Resuming mid-move can open a battle or its results instead of the
    # confirmation prompt. Every transition must re-evaluate the same states.
    results=['134恢复_战斗结算','134恢复_作战结算','134重置_关闭角色展示','134重置_关闭战利品']
    for name in results[2:]:
        recovery[name]=nodes[name]
    terminal=['134一体_战斗列表','134一体_主菜单']
    for name in terminal:
        recovery[name]={'action':'DoNothing','next':[]}
    for name in ['134恢复_等待遗留作战',*results,'134恢复_终止遗留作战']:
        recovery[name].update(timeout=65000,next=[
            '134恢复_确认终止',*results,'134恢复_终止遗留作战',*terminal])
    recovery['134恢复_终止遗留作战'].update(max_hit=4,post_delay=1800)
    recovery['134恢复_确认终止']['next']=[]
    return recovery


def finish_battle(b):
    detail=b.run('134恢复_等待遗留作战',recovery_nodes(b.root),'startup',timeout=145)
    b.home()
    if resume_134(b.ocr('.+', (926,488,351,127), b.screen())):
        b.fail('处理后主菜单仍有 13-4 作战，停止切换')
    b.progress.checkpoint('13-4 遗留作战已清理')
    print('遗留作战已处理，主菜单已复核。'+str([n.name for n in detail.nodes][-5:]),flush=True)


def previous_mode(state):
    if not isinstance(state,dict):return None
    until=state.get('farm_resume_until')
    if until is not None and (not isinstance(until,(float,int)) or time.time()>until):
        return None
    return state.get('farm_in_progress')


def recover_previous(b):
    roi=(926,488,351,127)
    state=getattr(b,'state',None)
    previous=previous_mode(state)
    def pending(frame):
        hits=b.ocr('.+',roi,frame)
        if resume_134(hits):return '134'
        labels=[re.sub(r'\s+','',h.text) for h in hits]
        if any(re.fullmatch(r'(?:EP[.．]?\d+)?\d+[-－–]\d+[Ee]?',x,re.I) for x in labels):
            return None
        if previous in ('gray','advance','134') and '返回作战' in labels:
            return previous
    frame=b.screen()
    mode=pending(frame)
    if not mode:
        return False
    if b.ocr('作战中|后勤支援中',(225,65,220,555),frame):
        b.click(760,360)
    time.sleep(.5)
    frame=b.screen()
    if not b.template('日训_返回基地',frame) or pending(frame)!=mode:
        b.fail(Failure(Code.HOLD,'主菜单遗留作战入口发生变化，未操作作战'))
    b.progress.begin('startup')
    name={'134':'13-4','gray':'灰域','advance':'0元购'}[mode]
    emit('恢复','主菜单已两次确认返回作战，先处理'+name+'遗留战局')
    b.click(1180,549)
    # A slow transition must not satisfy the return-to-home condition.
    for _ in range(12):
        time.sleep(.5)
        frame=b.screen()
        if not b.template('日训_返回基地',frame):
            break
    else:
        b.fail('点击返回作战后仍停留在主菜单')
    if mode=='gray':finish_gray(b)
    elif mode=='advance':collect_result(b,advance=True)
    else:finish_battle(b)
    return True
