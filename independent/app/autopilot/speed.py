"""Use this bundle's existing controller, driven by actual MAA recognition events."""
import importlib.util
import sys
import threading
import time
from .core import atomic_json

def runtime_rules(base, routine):
    rules = dict(base)
    preparation = rules.get('134部署_部署梯队', 2.0)
    rules.update({name: preparation for name in (
        '134重置_再次作战', '134重置_地图待开始',
        '134一体_地图', '134部署_布置完成', '134部署_点击2队new',
    )})
    rules.update({
        '周常5-4E_执行计划': rules.get('134战斗_执行计划', 10.0),
        '周常5-4E_首战再战': 2.0, '周常5-4E_第二次结算': 1.0,
        '兵棋进入_开始游戏': routine.get('chess', {}).get('speed', 1.0),
        '兵棋进入_战斗中': routine.get('chess', {}).get('speed', 1.0),
        '兵棋重置_领取奖励': 1.0,
    })
    return rules


class Speed:
    def __init__(self,b):
        self.b=b
        self.lock=threading.RLock()
        self.override=None
        self.actual=None
        path=b.root/'runtime/speed/speedhack_safe.py'
        name='autopilot_bundled_speedhack'
        spec=importlib.util.spec_from_file_location(name,path)
        module=importlib.util.module_from_spec(spec)
        sys.modules[name]=module
        spec.loader.exec_module(module)
        self.config=module.load_speedog_config(path.parent/'speedog.conf')
        if self.config is None:
            raise RuntimeError('无法读取整合包倍速配置')
        import psutil,win32process
        self.pid=win32process.GetWindowThreadProcessId(b.hwnd)[1]
        self.created=b.game_process.create_time()
        if (self.pid!=b.game_process.pid or not b.game_process.is_running()
                or b.game_process.name().casefold()!=self.config.process_name.casefold()):
            raise RuntimeError('变速配置的进程与 MAA 游戏窗口不一致')
        from .launcher import is_python
        import os
        for p in psutil.process_iter():
            try:
                if p.pid==os.getpid() or not is_python(p.name().casefold()):
                    continue
                if any(str(arg).endswith('speedhack_safe.py') for arg in (p.cmdline() or [])):
                    raise RuntimeError('已有独立变速器运行；请关闭它，新值守会自动接管倍速')
            except (psutil.NoSuchProcess,psutil.AccessDenied):
                pass
        self.controller=module.GameSpeedController(self.config.process_name,self.config.process_arch)
        self.rules=runtime_rules(self.config.speed_rules, b.cfg['routine'])
        self.apply(1.0,'值守接管')

    def apply(self,value,source):
        with self.lock:
            self.automatic=(value,source)
            if self.override is None:
                self._write(value,source)

    def select(self,value):
        with self.lock:
            if self.override==value:return
            if value is None:self._write(*self.automatic)
            else:self._write(value,'手动倍速')
            self.override=value

    def reset(self):
        with self.lock:
            self._write(1.0,'值守暂停或退出')
            self.override=None
            self.automatic=(1.0,'值守接管')

    def _verify_game(self):
        identity=self.controller.find_process_identity()
        if not identity or identity[0]!=self.pid or abs(identity[1]-self.created)>.01 or not self.b.game_process.is_running():
            raise RuntimeError('游戏进程发生变化，停止倍速和值守以便核对')

    def _write(self,value,source):
        from .live import emit,label
        self._verify_game()
        if not self.controller.apply_speed(value):
            raise RuntimeError('设置倍速失败：'+str(value)+'x')
        if getattr(self,'actual',None)!=value:emit('倍速',f'{value:g}× · {label(source)}')
        self.actual=value
        self.b.progress.event('speed',{'multiplier':value,'source':source,'pid':self.pid})
        atomic_json(self.b.root/'state/speed.json',{
            'multiplier':value,'source':source,'pid':self.pid,'at':time.time(),
            'connected':self.controller.is_connected})

    def task(self,kind):
        value=self.rules.get('134部署_部署梯队',2.0) if kind=='134' else 1.0
        if kind=='gray':
            value=self.rules.get('灰域_进入灰域',10.0)
        if kind=='dormitory':
            value=self.b.cfg['routine'].get('dormitory',{}).get('speed',1.0)
        self.apply(value,'任务:'+kind)

    def node(self,name):
        if name in self.rules:
            self.apply(self.rules[name],name)

    def check(self):
        with self.lock:
            self._verify_game()
            self.controller.self_check()
            if not self.controller.is_connected:
                raise RuntimeError('倍速管道断开，停止当前任务')

    def close(self):
        try:
            self.reset()
        finally:
            self.controller._close_client()
