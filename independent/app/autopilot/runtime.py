"""MAA bridge. Only explicit run/diagnose commands connect to the game."""
from __future__ import annotations
from . import limits, screens
from .failures import Code, Failure, binding_error
import copy
import ctypes
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from .core import load_json, atomic_json
from .diagnostics import Progress, Recorder
from . import manual,live

def merge(dst, src):
    for k,v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            merge(dst[k], v)
        else:
            dst[k] = copy.deepcopy(v)
    return dst

def task_options(root, task_name):
    spec = load_json(root/'config/recipes.json')[task_name]
    return spec['entry'], copy.deepcopy(spec['overrides'])

def interruptible_wait(milliseconds,following):
    return {'recognition':'DirectHit','action':'Custom','custom_action':'gfl_wait',
            'custom_action_param':{'ms':milliseconds},'post_delay':0,'next':following}

class Halt(RuntimeError):
    pass

class NativeFailure(Halt):
    pass

class LogicLoop(Halt):
    pass

class Bridge:
    farm_pause = None
    def __init__(self, root, cfg, connect=True):
        self.root, self.cfg = Path(root), cfg
        self.state = {}
        self.abort = threading.Event()
        self.closed = threading.Event()
        self.progress = Progress(cfg['guard'])
        self.trace=live.Trace()
        self.recorder = Recorder(root, self.progress)
        self.recorder.private = connect
        self.failure = None
        self.agent_process = None
        self.client = None
        self.deadline = float('inf')
        self.yielded = False
        self.boundary_stop = False
        self.boundary_visits = {}
        self.completed_nodes = set()
        self.speed = None
        self.last_home = None
        self.receipts = 0
        self.next_panel_scan = 0
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        from maa.toolkit import Toolkit
        from maa.resource import Resource
        from maa.tasker import Tasker
        Toolkit.init_option(self.root/'state')
        if connect and not (Tasker.set_save_on_error(False) and Tasker.set_save_draw(False)):
            raise RuntimeError('无法暂停登录期间的原生截图')
        # Recorder retains the incident frames independently; avoid multi-GB native image history.
        if not Tasker.set_reco_image_cache_limit(64):
            raise RuntimeError('无法限制 MAA 识别图像缓存')
        self.resource = Resource()
        provider = cfg.get('inference_provider', 'auto')
        if provider not in ('cpu', 'auto'):
            raise ValueError('inference_provider 只能为 cpu 或 auto')
        if provider == 'cpu' and not self.resource.use_cpu():
            raise RuntimeError('无法设置 CPU 识别推理')
        if not self.resource.post_bundle(self.root/'resources').wait().succeeded:
            raise RuntimeError('资源加载失败')
        self.tasker = Tasker()
        if connect:
            from maa.controller import Win32Controller
            from maa.define import MaaWin32InputMethodEnum, MaaWin32ScreencapMethodEnum
            windows = [w for w in Toolkit.find_desktop_windows() if w.window_name == '少女前线' and w.class_name == 'UnityWndClass']
            if len(windows) != 1:
                raise RuntimeError('需要且只能有一个少女前线窗口')
            self.hwnd = windows[0].hwnd
            import psutil, win32process
            game_pid = win32process.GetWindowThreadProcessId(self.hwnd)[1]
            self.game_process = psutil.Process(game_pid)
            self.game_process.create_time()  # Bind the monitor to this process identity.
            # An explicitly launched runner owns the initial focus transition.
            # Optional strict focus protection is separate from Seize's per-input
            # foreground ownership; transient release between inputs is expected.
            import win32gui,win32con
            if win32gui.IsIconic(self.hwnd):
                win32gui.ShowWindow(self.hwnd,win32con.SW_RESTORE)
            try:
                win32gui.SetForegroundWindow(self.hwnd)
            except Exception:
                pass  # Seize retries window activation before each actual input.
            self.controller = Win32Controller(self.hwnd, MaaWin32ScreencapMethodEnum.PrintWindow, MaaWin32InputMethodEnum.Seize)
            if not self.controller.post_connection().wait().succeeded:
                raise RuntimeError('连接游戏窗口失败')
            if not self.tasker.bind(self.resource, self.controller):
                raise RuntimeError('MAA 资源和控制器绑定失败')
        self.install_sink()
        self.install_boundary()
        if connect:
            self.monitor_thread = threading.Thread(target=self.monitor, daemon=True)
            self.monitor_thread.start()

    def install_sink(self):
        from maa.context import ContextEventSink
        bridge = self
        class Sink(ContextEventSink):
            def on_raw_notification(self, context, msg, details):
                try:
                    bridge.progress.event(msg, details)
                    if msg == 'Node.PipelineNode.Succeeded':
                        name=(details.get('action_details') or {}).get('name') or (details.get('node_details') or {}).get('name') or details.get('name','')
                        if name and not name.startswith(('action/','recognition/')):
                            bridge.completed_nodes.add(name)
                    if msg == 'Node.Recognition.Succeeded':
                        if bridge.speed:
                            try:
                                bridge.speed.node(details.get('name',''))
                            except Exception as exc:
                                if not bridge.recorder.private:
                                    import traceback
                                    traceback.print_exc()
                                bridge.fail(binding_error(exc,'倍速联动失败：'+str(exc)),raise_error=False)
                                return
                        reco = context.tasker.get_recognition_detail(details['reco_id'])
                        if reco:
                            bridge.progress.event('recognition_result', {'name':details['name'], 'result':reco.raw_detail})
                    bridge.trace.event(msg,details,bridge.recorder.private)
                    gate=bridge.farm_pause
                    if gate and not bridge.boundary_stop:
                        gate.event(bridge,msg,details)
                except Exception as exc:
                    bridge.progress.event('sink_error', {'error':str(exc)})
        self.sink = Sink()
        self.sink_id = self.tasker.add_context_sink(self.sink)
        if self.sink_id is None:
            raise RuntimeError("无法注册 MAA 事件监听")

    def install_boundary(self):
        from maa.custom_action import CustomAction
        bridge = self
        class Boundary(CustomAction):
            def run(self, context, argv):
                try:
                    arg = json.loads(argv.custom_action_param or '{}')
                    bridge.boundary_visits[argv.node_name]=bridge.boundary_visits.get(argv.node_name,0)+1
                    enough=bridge.boundary_visits[argv.node_name]>=arg.get('min_visits',1)
                    required=arg.get('required_nodes_any',[])
                    enough=enough and (not required or bool(set(required)&bridge.completed_nodes))
                    if enough:
                        bridge.progress.checkpoint('安全切换点:'+argv.node_name)
                        bridge.completed_nodes.difference_update(required)
                    pending=manual.current and manual.current.pending
                    bridge.yielded = (enough and (time.time() >= bridge.deadline or bool(pending))) or (bridge.root/'state/pause.request').exists()
                    context.override_next(argv.node_name, [] if bridge.yielded else arg['next'])
                    if bridge.yielded:
                        # Empty next only returns to the caller inside JumpBack.
                        # Stop the whole native task at this verified boundary.
                        bridge.boundary_stop = True
                        context.tasker.post_stop()
                    return True
                except Exception as exc:
                    bridge.failure = str(exc)
                    return False
        self.boundary = Boundary()
        self.resource.register_custom_action('autopilot_boundary', self.boundary)
        class Wait(CustomAction):
            def run(self,context,argv):
                seconds=json.loads(argv.custom_action_param)['ms']/1000
                end=time.monotonic()+seconds
                while not bridge.abort.wait(min(.1,max(0,end-time.monotonic()))):
                    gate=bridge.farm_pause
                    if gate and gate.checkpoint(bridge):return not bridge.abort.is_set()
                    if time.monotonic()>=end:return True
                return False
        self.wait_action=Wait()
        if not self.resource.register_custom_action('gfl_wait',self.wait_action):
            raise Halt('可中断等待动作注册失败')

    def start_agent(self):
        if hasattr(self,'hwnd') and self.speed is None:
            from .speed import Speed
            self.speed=Speed(self)
        # Existing expression implementation, locally registered. No IPC or
        # Telegram/WeChat actions are needed by these farming tasks.
        from .legacy_math import _MatlabAction
        self.local_actions={'matlab_calculate':_MatlabAction()}
        if not self.resource.register_custom_action('matlab_calculate',self.local_actions['matlab_calculate']):
            raise Halt('计算动作注册失败')
        self.resource.register_custom_action('autopilot_boundary', self.boundary)
        if manual.current:
            manual.current.attach(self)

    def interrupt_requested(self):
        gate=self.farm_pause
        if gate and gate.handles() and gate.session.phase!='stopping':return False
        return manual.current is not None and manual.current.interrupted()

    def interrupt(self):
        if not self.abort.is_set():
            self.failure='用户接管或停止'
            self.abort.set()
            self.tasker.post_stop()

    def check(self):
        if self.interrupt_requested():self.interrupt()
        if self.abort.is_set():
            raise Halt(self.failure or '已暂停')
        import win32gui
        if not win32gui.IsWindow(self.hwnd):
            if not self.game_process.is_running():
                self.fail(Failure(Code.EXITED,'绑定的游戏进程已退出'))
            self.fail(Failure(Code.PROTECTED,'游戏窗口身份失效，停止输入'))
        if win32gui.IsIconic(self.hwnd):
            self.fail(Failure(Code.PROTECTED,'游戏窗口失效或最小化，停止输入'))
        foreground=win32gui.GetForegroundWindow()
        # Seize activates the bound HWND for each input and releases topmost
        # state afterwards. A foreground check during every native wait can
        # misclassify that lifecycle as user interruption. Strict mode is optional.
        if self.cfg['guard'].get('pause_on_focus_loss',False) and foreground != self.hwnd:
            self.progress.event('foreground_lost',{'game':self.hwnd,'foreground':foreground,
                'title':win32gui.GetWindowText(foreground)})
            self.fail(Failure(Code.PROTECTED,'游戏失去前台，停止输入以避免误操作'))
        if time.monotonic()>=self.next_panel_scan:
            if gui_running():
                self.fail(Failure(Code.PROTECTED,'检测到 MAA 面板运行，停止值守以避免同时控制'))
            self.next_panel_scan=time.monotonic()+.15

    def wait(self, job, timeout=180, accept_boundary_stop=False):
        started=time.monotonic() if timeout is not None else None
        until = None if timeout is None else started+timeout
        while True:
            gate=self.farm_pause
            if gate and gate.ready.is_set():
                gate.hold(self)
                if self.abort.is_set():raise Halt(self.failure or '已暂停')
            done = job.done
            if accept_boundary_stop and self.progress.loop.incident:
                raise LogicLoop(self.progress.loop.message())
            if done:
                break
            self.check()
            now=time.monotonic()
            if until is not None and now > until:
                self.fail(Failure(Code.STALLED,'MAA 操作等待超时'))
            # Native OCR and capture often finish within a few milliseconds.
            # Long-running pipelines still yield the CPU between checks.
            elapsed=now-started if started is not None else 1
            time.sleep(.012 if elapsed<.08 else .04 if elapsed<.4 else .12)
        if not job.succeeded and not (accept_boundary_stop and self.boundary_stop and self.yielded and not self.abort.is_set()):
            raise NativeFailure('MAA 操作失败')
        return job

    def monitor(self):
        last_capture = 0
        last_speed_check = 0
        hung_since = None
        capture = None
        heartbeat=0
        while not self.closed.wait(.15):
            try:
                if self.interrupt_requested():
                    self.interrupt()
                    continue
                gate=self.farm_pause
                if gate and gate.handles():
                    hung_since=None
                    continue
                if self.speed and manual.current and manual.current.speed is self.speed:
                    self.speed.select(manual.current.rate)
                if time.monotonic()<heartbeat:continue
                heartbeat=time.monotonic()+1
                self.trace.heartbeat()
                from .worker_watch import health
                atomic_json(self.root/'state/owner.json', {'pid':os.getpid(),'at':time.time(),
                    **health(self,manual.current),
                    'paused':self.abort.is_set(),'task':self.progress.task,'node':self.progress.node})
                if capture is not None and capture.done:
                    if capture.succeeded:
                        self.recorder.frame(capture.get())
                    capture = None
                if capture is None and not self.recorder.private and time.monotonic()-last_capture >= 10 and not self.abort.is_set():
                    capture = self.controller.post_screencap()
                    last_capture = time.monotonic()
                if self.abort.is_set():
                    continue
                if self.speed and time.monotonic()-last_speed_check>=10:
                    self.speed.check()
                    last_speed_check=time.monotonic()
                # The task owner stops a looping pipeline and waits for it to
                # drain before examining the screen. Keep other guards active.
                reason = self.progress.reason(include_loop=False)
                if (self.root/'state/stop.request').exists():
                    reason = Failure(Code.STOP,'用户请求立即暂停')
                if self.progress.active and ctypes.windll.user32.IsHungAppWindow(self.hwnd):
                    if hung_since is None:
                        hung_since = time.monotonic()
                    elif time.monotonic()-hung_since >= 30:
                        reason = Failure(Code.HUNG,'Windows 连续30秒报告游戏窗口无响应')
                else:
                    hung_since = None
                if not self.game_process.is_running():
                    self.fail(Failure(Code.EXITED,'绑定的游戏进程已退出'), raise_error=False)
                    continue
                handles = self.game_process.num_handles()
                if handles >= self.cfg['guard']['handle_hard']:
                    reason = Failure(Code.HANDLES,f'游戏句柄达到硬阈值：{handles}')
                elif handles >= self.cfg['guard']['handle_soft']:
                    self.deadline = min(self.deadline, time.time())
                    self.state['maintenance_needed'] = f'游戏句柄 {handles}，请重启游戏后恢复'
                if reason:
                    self.fail(reason, raise_error=False)
            except Exception as exc:
                if not self.abort.is_set():
                    self.fail(binding_error(exc,'看护线程异常：'+str(exc)), raise_error=False)

    def diagnostic_node(self):
        name = self.progress.node
        # Nodes introduced by a task override don't exist in the base bundle.
        data = {'base':None, 'override':getattr(self,'current_overrides',{}).get(name)}
        try:
            if name and name in self.resource.node_list:
                data['base'] = self.resource.get_node_data(name)
        except Exception as exc:
            data['read_error'] = str(exc)
        return data

    def fail(self, reason, raise_error=True, diagnostic=None):
        if self.interrupt_requested():self.interrupt()
        if not self.abort.is_set():
            if not isinstance(reason, Failure):
                reason = Failure(Code.UNKNOWN,reason)
            if getattr(self,'auth_pending',False) is True and reason.code not in (Code.STOP,Code.BINDING,Code.PROTECTED):
                reason=Failure(Code.HOLD,'登录结果未确认，等待人工处理')
            if reason.code==Code.BINDING and hasattr(self,'game_process') and not self.game_process.is_running():
                reason=Failure(Code.EXITED,'绑定的游戏进程已退出')
            self.failure = reason
            self.abort.set()
            try:
                self.tasker.post_stop()
            finally:
                # Drain inputs before spending time on incident screenshots.
                try:
                    folder = diagnostic or self.recorder.save(reason, self.state, self.diagnostic_node())
                except Exception:
                    folder = ''
                    print('诊断写入失败，保留故障分类',flush=True)
                from .worker_watch import retry_marker
                atomic_json(self.root/'state/paused.json', {'reason':reason,
                    'failure_code':reason.code.value, **retry_marker(self,manual.current,reason),
                    'task':self.progress.task,'node':self.progress.node,'diagnostic':str(folder)})
                print('已暂停：'+reason+'\n任务：'+self.progress.task+'；节点：'+self.progress.node+'\n诊断：'+str(folder), flush=True)
        if raise_error:
            raise Halt(reason)

    def run(self, entry, override=None, kind='navigation', timeout=3600):
        self.last_home=None
        self.check()
        if self.speed:
            self.speed.task(kind)
        common={}
        for node,destination in (
            ('日训_基地战斗','日训_模拟作战'),
            ('周常5-4E_基地','周常5-4E_打开作战任务'),
            ('营地_战斗入口','营地_展开导航'),
            ('收归_战斗入口','收归_展开导航')):
            common[node]={'target':[935,425,1,1],'duration':150,'post_delay':1500,
                          'next':[destination,node]}
        override=merge(common,override or {})
        self.current_overrides=override
        self.boundary_stop=False
        try:
            while True:
                self.progress.begin(kind)
                live.emit('入口',live.label(entry))
                self.progress.event('task', {'entry':entry, 'overrides':override})
                try:
                    return self.run_native(entry,override,kind,timeout)
                except LogicLoop as exc:
                    self.recover_loop(kind, str(exc))
                    self.current_overrides=override
                    self.boundary_stop=False
                    self.completed_nodes.clear()
                    self.boundary_visits.clear()
                    self.yielded=False
                    if self.speed:
                        self.speed.task(kind)
                    self.check()
                    if limits.stop_requested(self.root):
                        self.fail(Failure(Code.STOP,'恢复前收到暂停或停止请求'))
        except Halt as exc:
            if isinstance(exc,NativeFailure):
                self.fail(Failure(Code.PIPELINE,
                    f'{kind} 流程失败：入口 {entry}，停在 {self.progress.node}；已停止输入并保存现场'))
            self.fail(str(exc))
        finally:
            self.progress.active = False

    def run_native(self,entry,override,kind,timeout):
        from .farm_pause import FarmPause,retry_entry
        session=manual.current
        if (session and session.long and not session.once and timeout is None
                and kind==session.request['task'] and session.phase=='running'):
            self.farm_pause=FarmPause(session)
        try:
            while True:
                job=self.tasker.post_task(entry,override)
                try:
                    self.wait(job,timeout,accept_boundary_stop=True)
                    return job.get()
                except NativeFailure:
                    if not self.farm_pause or self.abort.is_set():raise
                    route=retry_entry(self.farm_pause.retry)
                    if not route:raise
                    self.farm_pause.retry=None
                    self.check()
                    entry='自动值守_恢复识别'
                    override={**override,entry:route}
                    live.emit('恢复','暂停期间等待超时，重新识别同一组节点')
        finally:
            gate=self.farm_pause
            self.farm_pause=None
            if gate:gate.release.set()

    def recover_loop(self, kind, reason):
        from .loop_guard import retry_from_known_page
        self.progress.active = False
        incident = self.progress.loop.incident
        self.wait(self.tasker.post_stop(), 10)
        self.check()
        if kind not in ('gray','advance','134'):
            self.fail(Failure(Code.STOP,reason+'；不重跑单次操作'))
        path = self.root/'state/loop-recovery.json'
        cooldown = self.cfg['guard'].get('loop_guard',{}).get('retry_cooldown_seconds',limits.LOOP_COOLDOWN)
        if time.time()-load_json(path,{}).get('attempt_at',0) < cooldown:
            self.fail(Failure(Code.LOOP,reason+'；恢复冷却期内再次异常，停止重试'))
        if limits.stop_requested(self.root):
            self.fail(Failure(Code.STOP,reason+'；收到停止或暂停请求'))
        folder = self.recorder.save(reason, self.state, self.diagnostic_node())
        record = {'attempt_at':time.time(),'task':kind,'diagnostic':str(folder),'result':'checking'}
        atomic_json(path, record)
        print(reason+'；已停止原流程并保存现场 '+str(folder), flush=True)
        self.progress.begin('navigation')
        if self.speed:
            self.speed.apply(1.0,'逻辑循环恢复')
        if not retry_from_known_page(self, kind, incident):
            requested=limits.stop_requested(self.root)
            record['result']='user_stop' if requested else 'unverified'
            atomic_json(path,record)
            detail='收到停止或暂停请求' if requested else '未确认安全入口，保留现场待重新识别'
            code=Code.STOP if requested else (Code.DEPLOYMENT if kind=='134' else Code.LOOP)
            self.fail(Failure(code,reason+'；'+detail),diagnostic=folder)
        record['result']='home_verified'
        atomic_json(path,record)
        print('已核对主菜单，重新进入原长期任务 '+kind, flush=True)

    def screen(self):
        im = self.wait(self.controller.post_screencap(), 20).get()
        if im is None:
            self.fail(Failure(Code.CAPTURE,'无法取得截图'))
        self.recorder.frame(im)
        return im

    def ocr(self, pattern='.+', roi=(0,0,1280,720), image=None, only_rec=False):
        from maa.pipeline import JOCR
        if not self.recorder.private:
            self.trace.say('识别',live.probe(pattern,roi))
        image = self.screen() if image is None else image
        detail = self.wait(self.tasker.post_recognition('OCR', JOCR(expected=[pattern],roi=roi,threshold=.65,only_rec=only_rec), image), 30).get()
        results = []
        if detail:
            for n in detail.nodes:
                if n.recognition:
                    results.extend(n.recognition.filtered_results)
        self.progress.event('ocr_probe', {'pattern':pattern, 'roi':roi, 'results':[{'text':getattr(r,'text',''), 'box':r.box,'score':r.score} for r in results]})
        return results

    def template(self, node, image=None):
        from maa.pipeline import JTemplateMatch
        if not self.recorder.private:
            self.trace.say('识别','主菜单' if node=='日训_返回基地' else live.label(node))
        data = self.resource.get_node_data(node)
        rec = data['recognition']
        params = rec['param'] if isinstance(rec,dict) else data
        keep = {k:v for k,v in params.items() if k in JTemplateMatch.__dataclass_fields__}
        detail = self.wait(self.tasker.post_recognition('TemplateMatch', JTemplateMatch(**keep), self.screen() if image is None else image),30).get()
        return bool(detail and any(n.recognition and n.recognition.hit for n in detail.nodes))

    def click(self, x, y):
        self.last_home=None
        self.check()
        from maa.pipeline import JLongPress
        # One action keeps Seize input ownership for the whole press/release.
        self.wait(self.tasker.post_action('LongPress',JLongPress(
            target=[int(x),int(y),1,1],duration=200)),15)
        time.sleep(.8)

    def click_text(self, pattern, roi=(0,0,1280,720), required=True):
        hits = self.ocr(pattern, roi)
        if len(hits) != 1:
            if required:
                self.fail('按钮未唯一识别：'+pattern)
            return False
        if not self.recorder.private:self.trace.say('命中',live.probe(pattern,roi))
        x,y,w,h = hits[0].box
        self.click(x+w/2,y+h/2)
        return True

    def swipe(self, x1,y1,x2,y2):
        self.last_home=None
        self.check()
        self.wait(self.controller.post_swipe(x1,y1,x2,y2,450),10)
        time.sleep(.7)

    def key(self,key):
        self.last_home=None
        self.check()
        from maa.pipeline import JLongPressKey
        if not self.recorder.private:self.trace.say('按键','Esc 返回' if key==27 else '功能键')
        self.wait(self.tasker.post_action('LongPressKey',JLongPressKey(key=[key],duration=150)),15)
        time.sleep(1)

    def normalize_map(self):
        self.run('自动值守_缩小地图', {'自动值守_缩小地图':{
            'recognition':'OCR','expected':'开始作战','roi':[940,570,340,150],
            'action':'Scroll','target':[640,360,1,1],'dy':-120,
            'repeat':60,'repeat_delay':120,'post_delay':1500,'next':[]}}, 'navigation')
        from maa.pipeline import JTemplateMatch
        from .weekly_map import anchor,TARGET
        aligned=0
        for _ in range(8):
            result=self.wait(self.tasker.post_recognition('TemplateMatch',
                JTemplateMatch(template=['Routine/weekly-question.png'],roi=[150,90,950,610],threshold=[.7]),self.screen()),30).get()
            hits=[h for n in result.nodes if n.recognition for h in n.recognition.filtered_results]
            try:x,y=anchor(hits)
            except ValueError as exc:self.fail(str(exc))
            dx,dy=TARGET[0]-x,TARGET[1]-y
            if abs(dx)<=8 and abs(dy)<=8:
                aligned+=1
                if aligned>=2:
                    self.progress.checkpoint('5-4E 地图位置确认')
                    return
                time.sleep(.5)
                continue
            aligned=0
            self.wait(self.controller.post_swipe(550,330,int(550+dx),int(330+dy),1200),10)
            time.sleep(1.3)
        self.fail('5-4E 地图定位未收敛')
        self.recorder.frame(self.screen())

    def home(self):
        # Only called before work or after a verified safe boundary.
        self.check()
        if self.speed:
            self.speed.apply(1.0,'返回主菜单处理到期事项')
        self.progress.begin('navigation')
        # With no intervening input a recent confirmation supplies the first
        # sample. Always get a fresh frame and handle any new return dialog.
        stable_home=self.last_home is not None and time.monotonic()-self.last_home<5
        self.last_home=None
        for _ in range(10):
            image=self.screen()
            # Keep existing assignments unless a low resource threshold requires change.
            if screens.deployment_button(self,image):
                stable_home=False
                if screens.logistics_title(self,image):
                    from .logistics_receipt import handle_receipt
                    handle_receipt(self,image)
                    self.receipts+=1
                elif not self.click_text('^(返回基地|返回|取消)$', (0,450,1280,270), required=False):
                    self.fail('后勤结算页缺少已识别的返回按钮，需要根据现场补充领取分支')
            elif self.template('日训_返回基地',image):
                if not stable_home:
                    stable_home=True
                    time.sleep(.65)
                    continue
                from .logistics_receipt import finish_continuation
                finish_continuation(self)
                self.last_home=time.monotonic()
                self.progress.active = False
                return
            elif self.template('宿舍_点击返回',image):
                stable_home=False
                self.run('宿舍_点击返回',{'宿舍_点击返回':{'duration':150,'next':[]}},timeout=30)
            else:
                stable_home=False
                self.check()
                self.key(27)
        self.fail(Failure(Code.HOME,'无法返回主菜单'))

    def stock(self):
        self.home()
        from .stock_reading import read_stock
        result=read_stock(self)
        from .logistics_policy import resource_focus
        self.state['stock']=result
        self.state['stock_at']=time.time()
        self.state['logistics_focus']=resource_focus(self.state.get('logistics_focus'),result,self.cfg['logistics'])
        return result

    def close(self):
        self.closed.set()
        if hasattr(self,'monitor_thread'):
            self.monitor_thread.join(3)
        if hasattr(self,'tasker'):
            job=self.tasker.post_stop()
            until=time.monotonic()+(65 if self.interrupt_requested() else 5)
            while (not job.done or self.tasker.running or self.tasker.stopping) and time.monotonic()<until:
                time.sleep(.05)
            drained=job.done and not self.tasker.running and not self.tasker.stopping
            if drained:
                # The bundled SDK clear_context_sinks() only clears C++ sinks;
                # remove by ID also releases its Python class-level holder.
                if getattr(self, 'sink_id', None) is not None:
                    self.tasker.remove_context_sink(self.sink_id)
                    self.sink_id = None
                self.tasker.clear_context_sinks()
                self.tasker.clear_sinks()
                self.tasker.clear_cache()
                self.resource.clear_custom_action()
                self.resource.clear_custom_recognition()
                self.sink = None
                self.boundary = None
                self.wait_action = None
        if self.speed:
            retained=False
            try:
                if manual.current:
                    retained=manual.current.detach(self,drained and not self.monitor_thread.is_alive())
            finally:
                if not retained:self.close_speed()
        if self.client:
            self.client.disconnect()
        if self.agent_process:
            try:
                self.agent_process.wait(3)
            except subprocess.TimeoutExpired:
                self.agent_process.terminate()
        if hasattr(self,'agent_log'):
            self.agent_log.close()

    def close_speed(self):
        try:
            self.speed.close()
        except Exception as exc:
            print('恢复 1 倍速失败，请核对变速器：'+str(exc),flush=True)
            if manual.current and manual.current.interrupted():raise

def gui_running():
    import psutil, win32ts
    sid=win32ts.ProcessIdToSessionId(os.getpid())
    for p in psutil.process_iter():
        try:
            if p.name().casefold()=='mfaavalonia.exe' and win32ts.ProcessIdToSessionId(p.pid)==sid:
                return True
        except (psutil.Error,OSError):
            pass
    return False
