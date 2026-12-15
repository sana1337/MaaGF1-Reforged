"""Due tasks share the scheduler state and the current live bridge."""
import time
from .core import daily_time,load_json,next_reset,seconds,pulse_countdown,pulse_timer_unit
from .live import emit
from .quests import Quests,needed
from .routine_overrides import CAMP,navigation_retry
from .runtime import merge
from .selection import SHORT_TASKS

# Keep the normal page recognizers. End each inspection before any action
# that could start training, dispatch an expedition or use a pulse.
def stop_on(*names):
    return {name:{'action':'DoNothing','next':[]} for name in names}

# The OCR box touches the navigation hot zone on the left. Allow the
# panel to settle, then press only the interior of the matched tab.
POOL_ENTRY={
    '收归_选择区域':{'target_offset':[55,8,-110,-16],'duration':150},
    '收归_导航目的地':{'post_delay':1600},
}
INSPECT={
    'train':stop_on('日训_已用完','日训_选择高级'),
    'pool':{**POOL_ENTRY,**stop_on('收归_已耗尽','收归_有自然脉冲')},
    'camp':{**stop_on('营地_立即出发','营地_结算','营地_控制台'),
            '营地_页面':CAMP['营地_页面'],
            '营地_验证探索中':CAMP['营地_验证探索中']},
}


class Routines:
    def __init__(self,scheduler):
        self.b=scheduler.b
        self.root,self.cfg=scheduler.root,scheduler.cfg
        self.state,self.save=scheduler.state,scheduler.save
        self.routine_due=scheduler.routine_due

    def refresh(self,started):
        from .session_state import verified,completed
        from .daily_base import DailyBase
        if not isinstance(started,(int,float)) or not 0<started<=time.time():return
        for kind in ('train','fusion','camp','pool','weekly','chess'):
            now=time.time()
            verify_purchase=kind=='weekly' and self.state.get('purchase',{}).get('pending')
            if self.state.get('defer_check',{}).get(kind,0)>now and not verify_purchase:continue
            if not self.cfg['routine'].get(kind,{}).get('enabled'):continue
            if completed(self.state,now).get(kind) or verified(self.state,kind,started,now):continue
            if kind=='chess' and self.state.get('chess',{}).get('before_game') is not None:
                continue  # The match recovery path owns the pending result.
            emit('核对','本次游戏启动 · '+SHORT_TASKS[kind])
            self.b.auto_routine=kind
            if kind=='weekly':
                status=Quests(self.b,self.state,self.save).scan(claim=False)
                if verify_purchase and status and needed(status,'purchase')==0:
                    self.state['purchase'].update(done=True,verified_by='weekly quest after recovery')
                    self.state['purchase'].pop('pending',None)
                    self.save()
            elif kind=='chess':
                base=DailyBase(self.b,self.state,self.save)
                base.open_chess()
                base.read_chess_quota(probe=True)
                self.b.home()
            else:
                self.run(only=kind,inspect=True)
            if not verified(self.state,kind,started,time.time()):
                emit('核对',SHORT_TASKS[kind]+' 本次读数不明确，窗口保留待确认')
            self.b.auto_routine=None

    def run(self, only=None, force=False, inspect=False):
        if only=='retire' and force and not inspect:
            from .retire import service
            service(self.b)
            return True
        did_work=False
        for kind,spec in self.cfg['routine'].items():
            if only and kind!=only:
                continue
            if inspect:
                if kind not in INSPECT and kind!='fusion':continue
            elif not force and (not spec['enabled'] or self.routine_due(kind,time.time())>time.time()):
                continue
            if not inspect:emit('事项',SHORT_TASKS.get(kind,kind))
            self.b.auto_routine=kind if not force else None
            did_work=True
            if kind=='fusion':
                from .fusion import service
                service(self.b,self.state,self.save,self.cfg,inspect)
                continue
            if kind in ('dormitory','chess'):
                from .daily_base import DailyBase
                getattr(DailyBase(self.b,self.state,self.save),kind)()
                continue
            if kind=='weekly':
                self.weekly(force=force)
                continue
            if kind=='orders':
                from .orders import Orders
                Orders(self.b,self.state,self.save).service()
                continue
            self.b.home()
            overrides={}
            if kind=='camp':
                overrides=CAMP
            elif kind=='pool':
                overrides={**POOL_ENTRY,**stop_on('收归_已耗尽')}
            if inspect:overrides=INSPECT[kind]
            if kind in ('camp','pool'):
                overrides={**navigation_retry('收归' if kind=='pool' else '营地'),**overrides}
            detail=self.b.run(spec['entry'],overrides,kind)
            names={n.name for n in detail.nodes}
            now=time.time()
            ready=False
            confirmed=True
            if kind=='train':
                if inspect and '日训_选择高级' in names:
                    ready=True
                elif '日训_已用完' not in names and not any('日训_确认'+str(i) in names for i in range(1,5)):
                    self.b.fail('日训流程退出但没有基础动能消耗或耗尽证据')
                else:self.state['timers'][kind]=daily_time(now,self.cfg,tomorrow=True)
            elif inspect and kind=='camp' and '营地_读取倒计时' not in names:
                ready=bool(names & {'营地_立即出发','营地_结算'})
                confirmed=ready
            elif inspect and kind=='pool' and '收归_有自然脉冲' in names:
                ready=True
            elif kind=='camp':
                duration=None
                for n in reversed(detail.nodes):
                    if n.name=='营地_读取倒计时' and n.recognition:
                        duration=seconds(getattr(n.recognition.best_result,'text',''))
                        if duration is not None:
                            break
                if duration is None:
                    if not inspect:self.b.fail('营地未取得出发后的倒计时')
                    confirmed=False
                else:self.state['timers'][kind]=now+duration+3
            elif kind=='pool':
                if '收归_已耗尽' not in names:
                    self.b.fail('收归未确认自然脉冲耗尽，停止以便核查池子状态')
                duration=None
                samples=[]
                unit=None
                for attempt in range(3):
                    hits=self.b.ocr(r'\d+[:：]\d{2}',(1155,35,105,45),only_rec=True)
                    if len(hits)==1:
                        samples.append((hits[0].text,time.monotonic()))
                        if len(samples)>=2:
                            unit=pulse_timer_unit(samples[-2][0],samples[-1][0],samples[-1][1]-samples[-2][1])
                            if unit:
                                duration=pulse_countdown(hits[0].text,unit)
                    if duration is not None:
                        break
                    if attempt<2:time.sleep(3)
                confirmed=duration is not None
                if confirmed:
                    self.state['timers'][kind]=time.time()+duration+(65 if unit=='hm' else 5)
                elif not inspect:
                    self.state['timers'][kind]=time.time()+spec['check_seconds']
                self.state['pool_timer_samples']=[text for text,_ in samples]
                self.state['pool_timer_unit']=unit
                self.state['pool_timer_source']='界面倒计时' if duration is not None else '倒计时未识别，使用备用检查间隔'
            self.state.setdefault('routine_ready',{})[kind]=ready
            self.state.setdefault('routine_checked_at',{})[kind]=time.time() if confirmed else 0
            self.save()
            self.b.home()
        self.b.auto_routine=None
        return did_work

    def weekly(self, force=False):
        quests=Quests(self.b,self.state,self.save)
        status=quests.scan()
        missing=[k for k in ('boss','enemies') if (needed(status,k) or 0)>0]
        if missing:
            self.weekly_battles()
            status=quests.scan()
            if (needed(status,'boss') or 0)>0:
                self.b.fail('5-4E 已结算但首领任务进度未增加')
        # Equipment special orders have their own weekly quota, even after
        # the ordinary manufacturing quest has already been completed.
        from .purchase import Purchase
        Purchase(self.b,self.state,self.save).service(status)
        status=self.state['weekly']
        self.state['weekly']['pending']={k:r for k,r in status['rows'].items() if not r['complete']}
        complete=not self.state['weekly']['pending'] and not status.get('unread')
        self.state['timers']['weekly']=status['reset_at'] if complete else min(next_reset(time.time()),status['reset_at'])
        self.save()

    def weekly_battles(self):
        overrides=load_json(self.root/'app/autopilot/weekly_override.json')
        self.b.home()
        enter=merge({},overrides)
        enter['5-4e_普通作战']['next']=[]
        self.b.run('周常5-4E_入口',enter,'weekly')
        self.b.normalize_map()
        detail=self.b.run('5-4e_部署打捞队',overrides,'weekly')
        if '周常5-4E_第二次结算' not in {n.name for n in detail.nodes}:
            self.b.fail('5-4E 未确认两次结算')
        self.b.home()
        return detail
