"""One-click startup; the coordinator owns monitoring and speed control."""
import time
from pathlib import Path
from .core import load_json
from .live import emit


def check_stop(root):
    from . import manual
    if manual.current and manual.current.interrupted():
        raise RuntimeError('用户接管或停止')
    if (Path(root)/'state/stop.request').exists():
        raise RuntimeError('用户已停止一键启动')


def wait_game(root,wd,timeout=150):
    game=wd.load_game_config()
    launched=False
    fallback=False
    stable=0
    previous=None
    start=time.monotonic()
    while time.monotonic()-start<timeout:
        check_stop(root)
        hwnd=wd.find_window(game.process_name,game.window_title)
        if hwnd:
            stable=stable+1 if hwnd==previous else 1
            previous=hwnd
            if stable>=3:
                return
        else:
            stable=0
            previous=None
            if not launched:
                if not wd.process_pids(game.process_name):
                    print('游戏未运行，按 config/game.ini 自动启动游戏。',flush=True)
                    wd.start_game(game.launch,game.exe_path)
                launched=True
            elif not fallback and time.monotonic()-start>=45 and game.launch_fallback and not wd.process_pids(game.process_name):
                wd.start_game(game.launch_fallback,None)
                fallback=True
        time.sleep(1)
    raise RuntimeError('等待游戏窗口超时，请检查 config/game.ini 中的游戏路径或启动器登录状态')


def prepare(root):
    from . import gameboot
    wait_game(root,gameboot)


def enter_home(b,recover_battle=False):
    from .login import LoginError
    try:
        _enter_home(b,recover_battle)
    except LoginError as exc:
        b.fail(str(exc))
        return
    # Never resume recording on a failed or interrupted authentication.
    from maa.tasker import Tasker
    opts=load_json(b.root/'state/config/maa_option.json',{})
    Tasker.set_save_on_error(opts.get('save_on_error',True))
    Tasker.set_save_draw(opts.get('save_draw',False))
    b.recorder.private=False
    emit('命中','已确认游戏主菜单')


def _enter_home(b,recover_battle=False):
    from .login import layout,login,LoginError
    if isinstance(recover_battle,dict):
        recover_battle=(b.game_process.pid==recover_battle['pid'] and
                        b.game_process.create_time()<=recover_battle['at'])
    b.progress.begin('startup')
    until=time.monotonic()+180
    submitted=set()
    recent_retried=False
    left_deployment=False
    last_submit=0
    start_clicks=0
    last_start=-100
    stage=getattr(b,'login_stage',lambda message:emit('登录',message))
    emit('等待','识别游戏开始画面、登录入口或主菜单')
    while time.monotonic()<until:
        b.check()
        image=b.screen()
        page=layout(image)
        if page:
            # Cold starts can display the recent-account button before it
            # accepts input. Retry only that button, never the password form.
            if (page=='recent' and submitted=={'recent'} and not recent_retried
                    and time.monotonic()-last_submit>6):
                recent_retried=True
                submitted.remove('recent')
            if page in submitted or 'form' in submitted:
                if time.monotonic()-last_submit>15:
                    raise LoginError('登录后未离开验证页，请手动检查凭据或验证码；不会重复提交')
                time.sleep(.6)
                continue
            stage('确认上次登录' if page=='recent' else '保留游戏预填账号，正在核对密码框')
            login(b,page)
            start_clicks=0
            last_start=-100
            submitted.add(page)
            last_submit=time.monotonic()
            b.progress.checkpoint('已处理上次登录页' if page=='recent' else '已提交登录表单')
            print('已点击上次登录' if page=='recent' else '已提交登录表单，等待进入游戏',flush=True)
            stage('等待登录结果' if page=='recent' else '已提交登录表单，等待游戏响应')
            time.sleep(1)
            continue
        if b.template('日训_返回基地',image):
            b.home()
            return
        if getattr(b,'manual_rejoin',False) is True:
            # Only back out of a confirmed interrupted recycle screen, never confirm it.
            if getattr(b,'interrupted_once',None)=='retire':
                if (b.ocr('存在高星级的稀有单位',(238,112,774,106),image)
                        and b.ocr('^取消$',(455,575,210,100),image)):
                    b.click(552,622)
                    continue
                if b.ocr('工厂',(260,0,190,94),image):
                    if b.ocr('排序方式',(1090,101,182,68),image):
                        b.click(105,51)
                        continue
                    if b.ocr('回收预览',(1010,140,210,65),image):
                        if b.ocr('^取消$',(1044,480,201,85),image):
                            b.click(1135,521)
                            continue
                        b.home()
                        return
            from .interrupted import previous_mode
            source=previous_mode(b.state)
            if source in ('134','advance') and getattr(b,'switch_from',None)==source:
                if source=='134' and not left_deployment and (
                    b.ocr('^任务选择$',(0,0,155,95),image)
                    and b.ocr('^开始作战$',(944,571,335,148),image)
                    and b.template('134部署_部署梯队',image)):
                    b.click(65,48)
                    left_deployment=True
                    continue
                active=(b.ocr('^终止作战$',(180,0,220,110),image)
                        and b.ocr('结束回合|执行',(1080,600,200,120),image))
                if active or b.ocr('^战斗结算$',(0,0,360,110),image):
                    from .interrupted import finish_battle,collect_result
                    if source=='134':finish_battle(b)
                    else:collect_result(b,advance=True)
                    return
            if b.template('宿舍_点击返回',image) or b.ocr('全体出征',(900,580,380,140),image):
                b.home()
                return
            if b.state.get('farm_in_progress')=='gray' and b.ocr('代理介入中',(480,8,330,95),image):
                from .interrupted import finish_gray
                finish_gray(b,image)
                return
        if b.template('重启初始化_点击游戏开始位置',image):
            stage('进入游戏，等待加载及签到完成')
            from .runtime import task_options,merge
            _,overrides=task_options(b.root,'重启后登录游戏至主界面')
            overrides=merge(overrides,{'重启初始化_全体出征':{'action':'DoNothing','next':[]}})
            b.run('重启初始化_点击游戏开始位置',overrides,'startup',timeout=240)
            b.home()
            return
        # The SDK can return to this very same splash screen after login.
        if b.ocr('点击屏幕开始',(480,580,320,100),image):
            if start_clicks<2 and time.monotonic()-last_start>=15:
                stage('已识别开始画面，等待游戏响应')
                b.click(640,600)
                start_clicks+=1
                last_start=time.monotonic()
            time.sleep(.6)
            continue
        if submitted:
            if time.monotonic()-last_submit>75:
                raise LoginError('未确认登录成功，请手动检查验证提示；未重复提交')
            time.sleep(.7)
            continue
        from .dorm_friends import visit_screen
        state=getattr(b,'state',None)
        from .interrupted import gray_proxy_visible,finish_gray,advance_map,advance_predeploy,previous_mode
        if not left_deployment and advance_predeploy(b,image):
            time.sleep(.4)
            if not advance_predeploy(b,b.screen()):
                continue
            emit('恢复','确认 0 元购第 00 回合尚未部署，返回任务选择')
            b.click(65,52)
            left_deployment=True
            time.sleep(1.5)
            continue
        if isinstance(state,dict) and advance_map(b,image):
            emit('恢复','确认卷积核章节地图，返回主菜单')
            b.recorder.private=False
            b.click(90,55)
            b.home()
            return
        if isinstance(state,dict) and gray_proxy_visible(b,image):
            finish_gray(b,image)
            return
        if isinstance(state,dict) and state.get('chess',{}).get('before_game') is not None:
            from .daily_base import DailyBase
            from .core import atomic_json
            daily=DailyBase(b,state,lambda:atomic_json(b.root/'state/state.json',state))
            if daily.resume_chess(image):return
        if visit_screen(b,image) and b.ocr('的宿舍',(870,8,350,48),image):
            emit('恢复','确认好友宿舍，返回主菜单后重新核对今日进度')
            b.home()
            return
        if recover_battle and (b.ocr('^战斗结算$',(0,0,360,110),image) or
                (b.ocr('^终止作战$',(180,0,220,110),image) and
                 b.ocr('结束回合|执行',(1080,600,200,120),image))):
            from .interrupted import finish_battle
            finish_battle(b)
            return
        from .gray_entry import preview_visible,BLANK
        if preview_visible(b,image):
            emit('恢复','已确认灰域点位预览，点击空白处关闭')
            b.click(*BLANK)
            time.sleep(1)
            continue
        if (b.ocr('梯队编成',(280,0,300,110),image) and
            b.ocr('阵型编成',(1060,630,220,90),image)):
            b.home()
            return
        if b.ocr('获得战利品|领取奖励',(0,150,450,150),image):
            b.click(1100,660)
            time.sleep(2)
            continue
        if (b.ocr('GENERAL|RARE|EPOCHAL|SPECIAL|EXTRA|LEGENDARY',(700,50,550,510),image) and
            b.ocr('枪种',(0,100,450,150),image)):
            if previous_mode(state)=='134':
                recover_battle=True
            b.click(1100,660)
            time.sleep(2)
            continue
        # A previous worker may have stopped after combat completed. Dismiss
        # only a positively identified result screen, then re-evaluate navigation.
        if (b.ocr('战斗回合',(0,200,550,300),image) and
            b.ocr('歼灭敌人',(0,200,550,300),image)):
            b.click(1100,660)
            time.sleep(2)
            continue
        if b.ocr('变化',(744,61,443,113),image):
            b.home()
            return
        if b.ocr('战斗|后勤支援|咖啡厅|拉弗伯雷兵棋|好友',(0,0,560,150),image):
            b.home()
            return
        time.sleep(2)
    b.fail('启动后未识别到主菜单或已有登录入口；需要登录或更新时请先处理该页面')
