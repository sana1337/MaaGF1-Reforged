"""One frame at a time. Never reuse a frame after input."""
from .failures import Code, Failure
import time
from enum import Enum, auto
from . import screens, limits
from .blocking_dialog import identify, EMPTY_HQ, PICKER
from .live import emit


class Step(Enum):
    UNKNOWN = auto()
    RECHECK = auto()
    DONE = auto()


class Recovery:
    def __init__(self, b, recover_battle):
        self.b = b
        self.battle = recover_battle
        self.handled = {}
        self.left_deployment = False
        self.deployment_retry_at = None

    def check_control(self):
        self.b.check()
        if limits.stop_requested(self.b.root):
            self.b.fail(Failure(Code.STOP,'恢复前收到暂停或停止请求'))

    def dialog(self, image):
        from .login import layout
        from .interrupted import previous_mode
        b = self.b
        modal = identify(b,image,allow_picker=bool(self.battle))
        if not modal:
            return Step.UNKNOWN
        if modal in self.handled:
            if time.monotonic()-self.handled[modal] > limits.DIALOG_CLOSE_LIMIT:
                b.fail('启动弹窗关闭未生效，保留现场：'+modal)
            time.sleep(.6)
            return Step.RECHECK
        state = getattr(b,'state',None)
        mode = state.get('mode') if isinstance(state,dict) else None
        if modal==EMPTY_HQ and not (self.battle or previous_mode(state)=='134' or mode=='134'):
            b.fail(Failure(Code.HOLD,'未核实 13-4 来源，不处理总部部署提示'))
        time.sleep(.3)
        follow = b.screen()
        if layout(follow) or identify(b,follow,allow_picker=bool(self.battle)) != modal:
            return Step.RECHECK
        self.check_control()
        emit('恢复','两次确认'+modal+'，关闭后重新识别页面')
        b.click(*((975,636) if modal==PICKER else (640,518)))
        self.handled[modal] = time.monotonic()
        if modal==EMPTY_HQ:
            self.left_deployment = False
        b.progress.checkpoint('已处理'+modal)
        time.sleep(.8)
        return Step.RECHECK

    def cancel_recycle(self, image):
        b = self.b
        if (b.ocr('存在高星级的稀有单位',(238,112,774,106),image)
                and b.ocr('^取消$',(455,575,210,100),image)):
            b.click(552,622)
            return Step.RECHECK
        if b.ocr('工厂',(260,0,190,94),image):
            if b.ocr('排序方式',(1090,101,182,68),image):
                b.click(105,51)
                return Step.RECHECK
            if b.ocr('回收预览',(1010,140,210,65),image):
                if b.ocr('^取消$',(1044,480,201,85),image):
                    b.click(1135,521)
                    return Step.RECHECK
                b.home()
                return Step.DONE
        return Step.UNKNOWN

    def battle_page(self, image, mode, allow_result):
        from . import interrupted
        b = self.b
        if mode=='134' and screens.deployment_134(b,image):
            if self.left_deployment:
                if self.deployment_retry_at is None or time.monotonic()<self.deployment_retry_at:
                    time.sleep(.6)
                    return Step.RECHECK
                self.deployment_retry_at=None
                time.sleep(.4)
                if not screens.deployment_134(b,b.screen()):
                    return Step.RECHECK
            else:
                self.deployment_retry_at=time.monotonic()+4
            self.check_control()
            b.click(65,48)
            self.left_deployment = True
            time.sleep(.6)
            return Step.RECHECK
        if allow_result and screens.battle_or_result(b,image):
            if mode=='134':
                interrupted.finish_battle(b)
            else:
                interrupted.collect_result(b,advance=True)
            return Step.DONE
        return Step.UNKNOWN

    def manual(self, image):
        from .interrupted import previous_mode,finish_gray
        b = self.b
        if getattr(b,'interrupted_once',None)=='retire':
            result = self.cancel_recycle(image)
            if result is not Step.UNKNOWN:
                return result
        source = previous_mode(b.state)
        if source in ('134','advance') and getattr(b,'switch_from',None)==source:
            result = self.battle_page(image, source, True)
            if result is not Step.UNKNOWN:
                return result
        if b.template('宿舍_点击返回',image) or screens.deployment_button(b,image):
            b.home()
            return Step.DONE
        if b.state.get('farm_in_progress')=='gray' and b.ocr('代理介入中',(480,8,330,95),image):
            finish_gray(b,image)
            return Step.DONE
        return Step.UNKNOWN

    def resume(self, image):
        from .interrupted import advance_predeploy,advance_map,gray_proxy_visible,finish_gray
        from .dorm_friends import visit_screen
        b = self.b
        state = getattr(b,'state',None)
        if not self.left_deployment and advance_predeploy(b,image):
            time.sleep(.4)
            if advance_predeploy(b,b.screen()):
                emit('恢复','确认 0 元购第 00 回合尚未部署，返回任务选择')
                b.click(65,52)
                self.left_deployment = True
                time.sleep(1.5)
            return Step.RECHECK
        if isinstance(state,dict):
            if advance_map(b,image):
                emit('恢复','确认卷积核章节地图，返回主菜单')
                b.recorder.private=False
                b.click(90,55)
                b.home()
                return Step.DONE
            if gray_proxy_visible(b,image):
                finish_gray(b,image)
                return Step.DONE
            if state.get('chess',{}).get('before_game') is not None:
                from .daily_base import DailyBase
                from .core import atomic_json
                daily=DailyBase(b,state,lambda:atomic_json(b.root/'state/state.json',state))
                if daily.resume_chess(image):
                    return Step.DONE
        if visit_screen(b,image) and b.ocr('的宿舍',(870,8,350,48),image):
            emit('恢复','确认好友宿舍，返回主菜单后重新核对今日进度')
            b.home()
            return Step.DONE
        if self.battle or EMPTY_HQ in self.handled:
            result = self.battle_page(image,'134',self.battle)
            if result is not Step.UNKNOWN:
                return result
        return self.results(image,state)

    def results(self, image, state):
        from .gray_entry import preview_visible,BLANK
        from .interrupted import previous_mode
        b = self.b
        if preview_visible(b,image):
            emit('恢复','已确认灰域点位预览，点击空白处关闭')
            b.click(*BLANK)
            time.sleep(1)
            return Step.RECHECK
        if (b.ocr('梯队编成',(280,0,300,110),image) and
                b.ocr('阵型编成',(1060,630,220,90),image)):
            b.home()
            return Step.DONE
        loot = b.ocr('获得战利品|领取奖励',(0,150,450,150),image)
        doll = not loot and b.ocr('GENERAL|RARE|EPOCHAL|SPECIAL|EXTRA|LEGENDARY',
                                 (700,50,550,510),image) and b.ocr('枪种',(0,100,450,150),image)
        if doll and previous_mode(state)=='134':
            self.battle=True
        if loot or doll or (b.ocr('战斗回合',(0,200,550,300),image)
                            and b.ocr('歼灭敌人',(0,200,550,300),image)):
            b.click(1100,660)
            time.sleep(2)
            return Step.RECHECK
        if (b.ocr('变化',(744,61,443,113),image) or
                b.ocr('战斗|后勤支援|咖啡厅|拉弗伯雷兵棋|好友',(0,0,560,150),image)):
            b.home()
            return Step.DONE
        return Step.UNKNOWN
