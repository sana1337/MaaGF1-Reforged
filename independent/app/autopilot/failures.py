"""Failure classification is independent of the localized message."""
from enum import Enum


class Code(str, Enum):
    UNKNOWN = 'unknown'
    HOLD = 'observe_only'
    STOP = 'stop'
    PROTECTED = 'protected'
    BINDING = 'binding'
    PID_MISSING = 'pid_missing'
    STARTUP = 'startup_unknown'
    PIPELINE = 'pipeline'
    STALLED = 'stalled'
    HUNG = 'window_hung'
    HANDLES = 'handles'
    EXITED = 'game_exited'
    CAPTURE = 'capture'
    HOME = 'home'
    BOUNDARY = 'boundary'
    LOOP = 'loop'
    DEPLOYMENT = 'deployment'
    DIALOG = 'dialog'


class Failure(str):
    """Keep the existing message and Halt API. Persist code separately in JSON."""
    def __new__(cls, code, message):
        obj = super().__new__(cls,message)
        obj.code = Code(code)
        return obj

    def __reduce__(self):
        return (Failure, (self.code, str(self)))


def binding_error(exc, message):
    missing = isinstance(exc, KeyError) and exc.args == ('pid',)
    return Failure(Code.PID_MISSING if missing else Code.BINDING, message)


def legacy_code(message):
    """Only callers without a failure code use the older worker protocol."""
    from .blocking_dialog import DIALOGS
    if message in ("倍速联动失败：'pid'", "看护线程异常：'pid'"):
        return Code.PID_MISSING
    if any(t in message for t in ('用户','已请求停止','收到停止','收到暂停','不重跑',
            '最小化','失去前台','MAA 面板','倍速联动失败','禁止购买','禁止确认','人工核对')):
        return Code.PROTECTED
    if message in {'134 现场中断：'+name for name in DIALOGS}:
        return Code.DIALOG
    if message.startswith('启动后未识别到主菜单'):
        return Code.STARTUP
    if message.startswith('134 逻辑循环：') and '未确认安全入口' in message:
        return Code.DEPLOYMENT
    if '游戏窗口无响应' in message:
        return Code.HUNG
    if '硬阈值' in message:
        return Code.HANDLES
    if any(t in message for t in ('流程失败：入口','没有有效节点推进','疑似节点循环',
            '画面长期静止','MAA 操作等待超时','绑定的游戏进程已退出','无法取得截图',
            '无法返回主菜单','刷图流程结束但没有到达预期结算边界','逻辑循环：')):
        return Code.PIPELINE
    return Code.UNKNOWN
