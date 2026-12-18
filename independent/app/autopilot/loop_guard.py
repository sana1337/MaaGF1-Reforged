"""Detect repeated effective inputs, independent of frame changes and polling."""
from collections import deque
from . import screens,limits
import time


class LoopGuard:
    def __init__(self, task, cfg):
        self.task = task
        self.cfg = cfg.get('loop_guard', {})
        self.inputs = deque(maxlen=192)
        self.incident = None

    def checkpoint(self):
        # A real boundary clears history, but cannot undo an already raised alarm.
        self.inputs.clear()

    def record(self, name, detail, now):
        if self.incident:
            return
        if self.task == '134' and name == '134保护_开战未生效':
            self._trip('两次开战后仍在部署页', [name], 2, 0)
            return
        if self.task == '134' and name == '134部署_一队位置发现二队':
            self._trip('一队部署位置被二队占用', [name], 1, 0)
            return
        action = (detail.get('action_details') or {}).get('action')
        if action not in ('Click', 'LongPress', 'Swipe', 'MultiSwipe', 'Scroll',
                          'ClickKey', 'LongPressKey', 'InputText', 'TouchDown', 'KeyDown'):
            return
        self.inputs.append((now, name))
        history = list(self.inputs)
        names = [n for _, n in history]
        # Deployment has no legitimate reason to confirm the same slot four
        # times. Test both the old recipe and the explicit new team picker.
        for team in (1, 2):
            confirm = f'134部署_部署{team}队确定'
            if self.task == '134' and name == confirm:
                recent = [i for i, n in enumerate(names) if n == confirm]
                if len(recent) >= 4:
                    first = recent[-4]
                    if all(n.startswith('134部署_') for n in names[first:]):
                        self._trip('同一梯队重复确认', names[recent[-2]+1:], 4, now-history[first][0])
                        return
        # Use actual action timestamps. A normal long battle wait after a
        # short burst of taps must never turn that burst into a loop.
        seconds = self.cfg.get('repeat_seconds', 30)
        if self.task == 'chess':
            seconds = max(seconds, 120)
        for width in range(1, min(8, len(names)//5)+1):
            pattern = names[-width:]
            count = 1
            end = len(names)-width
            while end >= width and names[end-width:end] == pattern:
                count += 1
                end -= width
            burst = count >= 40 and self.task != 'chess'
            if count >= 5 and count*width >= 10 and (burst or now-history[end][0] >= seconds):
                self._trip('重复操作序列', pattern, count, now-history[end][0])
                return
        # Occasional missed clicks / popups can change the exact period.
        # Require a sustained, small group of repeatedly visited actions.
        group = {}
        for i in range(len(names)-1, -1, -1):
            n = names[i]
            group[n] = group.get(n, 0)+1
            if len(group) > 5:
                break
            elapsed = now-history[i][0]
            if (len(names)-i >= 20 and elapsed >= max(seconds*2, 60)
                    and min(group.values()) >= 2):
                self._trip('少量操作反复交替', list(reversed(group)), min(group.values()), elapsed)
                return

    def _trip(self, why, nodes, count, seconds):
        self.incident = dict(reason=why, nodes=nodes, repeats=count,
                             seconds=round(seconds, 1), recent=list(self.inputs)[-24:])

    def message(self):
        d = self.incident
        if d:
            return (f"{self.task} 逻辑循环：{d['reason']}，{d['seconds']} 秒内"
                    f"至少 {d['repeats']} 次，{' → '.join(d['nodes'])}")


def retry_from_known_page(b, kind, incident):
    """Only long farming tasks may restart, and only from a verified safe page."""
    if kind not in ('134', 'gray', 'advance'):
        return False
    def allowed():
        b.check()
        return not limits.stop_requested(b.root)
    if not allowed():
        return False
    frame = b.screen()
    if not b.template('日训_返回基地', frame):
        prebattle={'134战斗_开始作战','134战斗_开始作战假点击','134战斗_点击2队单vv准备补给',
                   '134保护_开战未生效','134保护_重试开战'}
        if kind != '134' or not incident['nodes'] or not all(
                n.startswith('134部署_') or n in prebattle for n in incident['nodes']):
            return False
        if not screens.deployment_134(b,frame):
            return False
        if not allowed():
            return False
        b.click(65,48)
        # Only use the battle list's back arrow once. No blind Escape sequence.
        returned = False
        for _ in range(10):
            if not allowed():
                return False
            frame = b.screen()
            if b.template('日训_返回基地', frame):
                break
            if (not returned and b.ocr('^战斗$', (280,4,161,88), frame)
                    and b.template('宿舍_点击返回',frame)):
                if not allowed():
                    return False
                b.click(108,52)
                returned = True
            time.sleep(.5)
        else:
            return False
    return allowed() and b.template('日训_返回基地', b.screen()) and allowed()
