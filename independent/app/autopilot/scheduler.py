from __future__ import annotations
from .failures import Code, Failure
import time
import gc
from .core import load_json,atomic_json,validate_catalog,learn_rates,daily_time
from .runtime import Bridge,task_options
from .logistics import Logistics, RosterUncertain
from .routines import Routines
from .farm_profiles import PROFILES
from .logistics_policy import resource_check_delay

class Scheduler:
    def __init__(self, root, cfg):
        self.root,self.cfg=root,cfg
        self.state=load_json(root/'state/state.json',{'mode':'gray','timers':{},'rates':{},'logistics':[]})
        daily_time(time.time(),cfg)  # Reject an invalid schedule before controlling the game.
        chess=self.state.setdefault('chess',{})
        if chess.get('policy')!='quota-v1':
            self.state['timers'].pop('chess',None)
            chess.pop('complete_until',None)
            chess['policy']='quota-v1'
        self.catalog=validate_catalog(load_json(root/'config/logistics.json'))
        self.b=None
        from .dorm_friends import POLICY
        if self.state.get('dormitory',{}).get('friends_policy')!=POLICY:
            self.state.get('dormitory',{}).pop('friends_until',None)
            self.state['timers'].pop('dormitory',None)

    def save(self):
        atomic_json(self.root/'state/state.json',self.state)

    def cleanup_logs(self):
        now=time.time()
        if now-self.state.get('log_cleanup_at',0)<3600:
            return
        from . import log_cleanup
        try:
            log_cleanup.run(apply=True)
            self.state['log_cleanup_at']=now
            self.save()
        except OSError as exc:
            print('历史日志清理暂未完成，下个安全点重试：'+str(exc),flush=True)

    def routine_due(self,kind,now):
        due=max(self.state['timers'].get(kind,0),self.state.get('defer_check',{}).get(kind,0))
        if kind in ('train','fusion','dormitory','chess'):
            due=max(due,daily_time(now,self.cfg))
        return due

    def due_at(self):
        now=time.time()
        values=[now+resource_check_delay(self.state['stock'],self.state['rates'].get(self.state['mode'],{}),self.state['mode'],self.cfg)]
        retry=self.state.get('logistics_retry_at',0)
        if retry:values.append(retry)
        else:values += [a['due']+3 for a in self.state['logistics']]
        values += [self.routine_due(k,now) for k,v in self.cfg['routine'].items() if v['enabled']]
        return max(now, min(values))

    def routines(self,only=None,force=False):
        return Routines(self).run(only,force)

    def single(self,task):
        from .selection import SHORT_TASKS
        from .live import emit
        emit('单次',SHORT_TASKS[task])
        if task=='logistics':
            Logistics(self.b,self.catalog,self.state,self.save).service(
                self.b.stock(),self.state['rates'].get(self.state['mode'],{}),self.cfg['logistics'],full=True)
        elif task=='quests':
            from .quests import Quests
            Quests(self.b,self.state,self.save).scan()
        elif task!='login':
            self.routines(only=task,force=True)
        self.b.home()
        self.save()
        emit('单次',SHORT_TASKS[task]+'已结束')

    def refresh_dashboard(self,short=False):
        from .session_state import verified
        started=self.b.game_process.create_time()
        if short and not verified(self.state,'logistics',started,time.time()):
            from .logistics_sidebar import HomeLogistics
            try:
                rows=HomeLogistics(self.b,{r['id']:r for r in self.catalog}).read()
            except RosterUncertain as exc:
                print('单次任务后勤状态待核实：'+str(exc),flush=True)
            else:
                # A display-only refresh must not turn an incomplete list into free teams.
                if len(rows)==4:
                    self.state.update(logistics=rows,logistics_checked=time.time(),
                                      logistics_timer_source='主菜单左侧展开栏')
                    self.save()
        Routines(self).refresh(started)

    def logistics_due(self):
        if self.state.get('logistics_retry_at'):return time.time()>=self.state['logistics_retry_at']
        active=self.state['logistics']
        return (len(active)<4 or bool(self.state.get('logistics_replan_due'))
                or any(a['due']<=time.time()+3 for a in active))

    def prepare_farm(self,logistics,mode,initial,stock):
        if stock is None:
            stock=self.b.stock()
        rates=self.state['rates'].get(mode,{})
        def service(stock,full):
            try:
                changed=logistics.service(stock,rates,self.cfg['logistics'],full=full)
            except RosterUncertain as exc:
                # Only a verified return home can resume farming. Halt and user
                # stop propagate normally, including during the return itself.
                self.b.home()
                self.state.pop('logistics_checked',None)
                self.state['logistics_retry_at']=time.time()+300
                self.save()
                print(f'后勤核对暂缓：{exc}。继续主任务，五分钟后复查',flush=True)
                return self.b.stock()
            if self.state.pop('logistics_retry_at',None):self.save()
            return stock if changed is False else self.b.stock()
        if initial or self.logistics_due():
            stock=service(stock,initial)
        if self.routines():
            stock=self.b.stock()
        if initial:
            receipts=self.b.receipts
            self.refresh_dashboard()
            if self.b.receipts!=receipts:stock=self.b.stock()
        # A return can become due during a long routine or a fresh stock read.
        if self.logistics_due():
            stock=service(stock,False)
        self.state.update(mode=mode,stock=stock)
        return stock

    def farm(self, mode, one_round=False):
        task_name=self.cfg['farm_tasks'][mode]
        entry,overrides=task_options(self.root,task_name)
        self.b.deadline=time.time() if one_round else self.due_at()
        self.b.yielded=False
        self.b.boundary_visits={}
        self.b.completed_nodes=set()
        overrides=PROFILES[mode](overrides,one_round)
        resumed=False
        while True:
            # Farming is intentionally continuous. The no-progress/round guard
            # remains active; due maintenance yields at a verified safe boundary.
            detail=self.b.run(entry,overrides,mode,timeout=None)
            if self.b.yielded:
                break
            names={n.name for n in detail.nodes} if detail else set()
            if mode=='134':
                from .blocking_dialog import DIALOGS
                for modal in DIALOGS:
                    if modal in names:
                        self.b.fail(Failure(Code.DIALOG,'134 现场中断：'+modal))
            if mode=='advance' and '值守_已有作战' in names:
                from .interrupted import resume_settlement
                if resumed:
                    self.b.fail('结算后仍有未结束的作战，停止重复进入')
                resume_settlement(self.b)
                resumed=True
                if time.time()>=self.b.deadline:
                    break
                continue
            # Advanced task normally ends after a single collection cycle.
            if mode=='advance' and 'ad逃亡_开始作战1' in names:
                if time.time()>=self.b.deadline:
                    break
                continue
            self.b.fail(Failure(Code.BOUNDARY,'刷图流程结束但没有到达预期结算边界'))

    def restart_for_maintenance(self):
        from .startup import check_stop,wait_game,enter_home
        from . import gameboot
        now=time.time()
        history=[t for t in self.state.get('maintenance_restarts',[]) if now-t<3600]
        check_stop(self.root)
        self.b.home()  # Never interrupt a battle for a soft handle limit.
        if len(history)>=3:
            from .limits import RETRY_DELAYS,stop_requested
            remaining=min(RETRY_DELAYS[-1],max(0,history[-1]+RETRY_DELAYS[-1]-now))
            deadline=time.monotonic()+remaining
            if remaining:
                print(f'维护重启频繁，在主菜单等待 {remaining:.0f} 秒后继续',flush=True)
            while time.monotonic()<deadline:
                self.b.check()
                if stop_requested(self.root):
                    self.b.fail(Failure(Code.STOP,'维护等待期间收到用户停止请求'))
                time.sleep(max(0,min(1,deadline-time.monotonic())))
            now=time.time()
            check_stop(self.root)
        game=self.b.game_process
        self.b.close()
        check_stop(self.root)
        if game.is_running():
            game.terminate()
            game.wait(20)
        history.append(now)
        self.state['maintenance_restarts']=history
        self.state.pop('maintenance_needed',None)
        self.save()
        check_stop(self.root)
        wait_game(self.root,gameboot)
        self.b=Bridge(self.root,self.cfg)
        self.b.state=self.state
        self.b.start_agent()
        enter_home(self.b)
        from .interrupted import recover_previous
        recover_previous(self.b)
        self.state['maintenance_last_completed']=time.time()
        self.save()
        print('游戏句柄维护完成，已重新登录主菜单，继续值守。',flush=True)

    def run(self,one_cycle=False,fixed_mode=None,boot=False,startup_only=False,recover_battle=False):
        from .selection import LONG_TASKS
        if fixed_mode not in LONG_TASKS:
            raise ValueError('必须显式指定一个已确认的长期任务')
        self.state['mode']=fixed_mode
        self.b=Bridge(self.root,self.cfg)
        self.b.state=self.state
        try:
            self.b.start_agent()
            if boot:
                from .startup import enter_home
                enter_home(self.b,recover_battle=recover_battle)
                print('一键启动完成：主菜单已确认，倍速和内置看护已接管。',flush=True)
                if startup_only:
                    return
                from .interrupted import recover_previous
                recover_previous(self.b)
                self.state.pop('farm_in_progress',None)
                self.state.pop('farm_resume_until',None)
                self.save()
            logistics=Logistics(self.b,self.catalog,self.state,self.save)
            initial=True
            carried_stock=None
            while True:
                self.cleanup_logs()
                if (self.root/'state/pause.request').exists():
                    self.b.fail(Failure(Code.STOP,'已到达安全切换点，按用户请求暂停'))
                if self.state.get('maintenance_needed'):
                    self.restart_for_maintenance()
                    logistics=Logistics(self.b,self.catalog,self.state,self.save)
                    # The old Logistics held the previous Bridge until this assignment.
                    # Native allocations do not drive Python's cyclic-GC threshold.
                    collected=gc.collect()
                    print(f'维护旧连接回收完成：{collected} 个对象',flush=True)
                    initial=True
                    carried_stock=None
                mode=fixed_mode
                from . import manual
                control=manual.current
                if control and control.pending:
                    control.run_pending(self.single)
                    carried_stock=None
                before=self.prepare_farm(logistics,mode,initial,carried_stock)
                if control and control.pending:
                    control.run_pending(self.single)
                    before=self.b.stock()
                initial=False
                carried_stock=None
                started=time.time()
                scheduled_returns=[a['due'] for a in self.state['logistics']]
                self.state['farm_in_progress']=mode
                self.state['farm_resume_until']=self.due_at()+900
                self.save()
                from .live import emit
                emit('运行',LONG_TASKS[mode]+'，下一维护时间 '+time.strftime('%H:%M:%S',time.localtime(self.due_at())))
                self.farm(mode,one_round=one_cycle)
                after=self.b.stock()
                self.state.pop('farm_in_progress',None)
                self.state.pop('farm_resume_until',None)
                # A return may award logistics (possibly a great success). Do not
                # mistake that income for gray-zone/0-cost farming production.
                old=self.state['rates'].get(mode,{})
                if not any(started<=due<=time.time()+3 for due in scheduled_returns):
                    self.state['rates'][mode]=learn_rates(old,before,after,time.time()-started)
                self.state['stock']=after
                carried_stock=after
                self.save()
                if one_cycle:
                    print('单轮值守验证完成，已返回主菜单',flush=True)
                    break
        except KeyboardInterrupt:
            self.b.fail(Failure(Code.STOP,'用户按 Ctrl+C 暂停'),raise_error=False)
        except Exception as exc:
            from . import manual
            if manual.current and manual.current.once and not manual.current.reconnect:
                manual.current.handle_failure(self.b,exc)
            elif (manual.current and manual.current.long and manual.current.phase=='starting'
                    and not manual.current.once and not manual.current.leaving()):
                from .worker_watch import retry_initialization
                retry_initialization(self.root,manual.current.request)
            else:
                self.b.fail(str(exc),raise_error=False)
                from .passive import observe
                observe(self.b,manual.current)
            raise
        finally:
            self.b.close()
