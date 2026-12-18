"""One-click startup; the coordinator owns monitoring and speed control."""
from .failures import Code, Failure
import time
from pathlib import Path
from .core import load_json
from .live import emit
from . import limits


def check_stop(root):
    from . import manual
    if manual.current and manual.current.interrupted():
        raise RuntimeError('用户接管或停止')
    if (Path(root)/'state/stop.request').exists():
        raise RuntimeError('用户已停止一键启动')


def wait_game(root,wd,timeout=limits.LAUNCH_SECONDS):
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
        b.fail(Failure(Code.HOLD,str(exc)))
        return
    # Never resume recording on a failed or interrupted authentication.
    from maa.tasker import Tasker
    opts=load_json(b.root/'state/config/maa_option.json',{})
    Tasker.set_save_on_error(opts.get('save_on_error',True))
    Tasker.set_save_draw(opts.get('save_draw',False))
    b.observing_startup=False
    b.auth_pending=False
    b.manual_rejoin=False
    b.recorder.private=False
    emit('命中','已确认游戏主菜单')


class LoginFlow:
    """Attempt the recent-account button once more, never resubmit the form."""
    def __init__(self, b):
        self.b = b
        self.stage = getattr(b,'login_stage',lambda message:emit('登录',message))
        self.submitted = set()
        self.recent_retried = False
        self.last_submit = self.last_start = float('-inf')
        self.start_clicks = 0

    def authenticate(self, image):
        from .login import layout, login, LoginError
        page = layout(image)
        if not page:
            return False
        self.b.observing_startup=False
        self.b.auth_pending=True
        age = time.monotonic() - self.last_submit
        if (page == 'recent' and self.submitted == {'recent'} and
                not self.recent_retried and age > limits.LOGIN_RECENT_RETRY):
            self.recent_retried = True
            self.submitted.remove('recent')
        if page in self.submitted or 'form' in self.submitted:
            if age > limits.LOGIN_PAGE_LIMIT:
                raise LoginError('登录后未离开验证页，请手动检查凭据或验证码；不会重复提交')
            time.sleep(.6)
            return True
        self.stage('确认上次登录' if page=='recent' else '保留游戏预填账号，正在核对密码框')
        login(self.b,page)
        self.start_clicks = 0
        self.last_start = float('-inf')
        self.submitted.add(page)
        self.last_submit = time.monotonic()
        self.b.progress.checkpoint('已处理上次登录页' if page=='recent' else '已提交登录表单')
        self.stage('等待登录结果' if page=='recent' else '已提交登录表单，等待游戏响应')
        time.sleep(1)
        return True

    def splash(self, image):
        from .login import LoginError
        from .startup_recovery import Step
        b = self.b
        if b.template('重启初始化_点击游戏开始位置',image):
            from .runtime import task_options,merge
            self.stage('进入游戏，等待加载及签到完成')
            _,overrides=task_options(b.root,'重启后登录游戏至主界面')
            overrides=merge(overrides,{'重启初始化_全体出征':{'action':'DoNothing','next':[]}})
            b.run('重启初始化_点击游戏开始位置',overrides,'startup',timeout=240)
            b.home()
            return Step.DONE
        if b.ocr('点击屏幕开始',(480,580,320,100),image):
            if (self.start_clicks < limits.SPLASH_RETRIES and
                    time.monotonic()-self.last_start >= limits.SPLASH_INTERVAL):
                self.stage('已识别开始画面，等待游戏响应')
                b.click(640,600)
                self.start_clicks += 1
                self.last_start = time.monotonic()
            time.sleep(.6)
            return Step.RECHECK
        if self.submitted:
            if time.monotonic()-self.last_submit > limits.LOGIN_RESULT_LIMIT:
                raise LoginError('未确认登录成功，请手动检查验证提示；未重复提交')
            time.sleep(.7)
            return Step.RECHECK
        return Step.UNKNOWN


def _enter_home(b,recover_battle=False):
    from .startup_recovery import Recovery, Step
    if isinstance(recover_battle,dict):
        recover_battle=(b.game_process.pid==recover_battle['pid'] and
                        b.game_process.create_time()<=recover_battle['at'])
    b.observing_startup=getattr(b,'manual_rejoin',False) is not True
    b.progress.begin('startup')
    until = time.monotonic() + limits.STARTUP_SECONDS
    auth, recovery = LoginFlow(b), Recovery(b, recover_battle)
    emit('等待','识别游戏开始画面、登录入口或主菜单')
    while time.monotonic() < until:
        b.check()
        image = b.screen()
        if auth.authenticate(image):
            continue
        b.observing_startup=not auth.submitted and getattr(b,'manual_rejoin',False) is not True
        if b.template('日训_返回基地',image):
            b.home()
            return
        step = Step.UNKNOWN
        if not auth.submitted:
            if getattr(b,'manual_rejoin',False) is True:
                step = recovery.manual(image)
            else:
                step = recovery.dialog(image)
        if step is Step.UNKNOWN:
            step = auth.splash(image)
        if step is Step.UNKNOWN:
            step = recovery.resume(image)
        if step is Step.DONE:
            return
        if step is Step.UNKNOWN:
            b.observing_startup=not auth.submitted and getattr(b,'manual_rejoin',False) is not True
            time.sleep(2)
    code=Code.STARTUP if b.observing_startup else Code.PROTECTED
    b.fail(Failure(code,'启动后未识别到主菜单或已有登录入口；需要登录或更新时请先处理该页面'))
