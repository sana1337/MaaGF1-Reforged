"""No controller/game connection: check shipped resources, choices and runtime."""
import ast
import importlib.util
import sys
import time
from .core import load_json,atomic_json,validate_catalog
from .selection import LONG_TASKS,validate_job

def check(root):
    results=[]
    for path in (root/'app').rglob('*.py'):ast.parse(path.read_text('utf-8-sig'),filename=str(path))
    results.append('所有应用 Python 文件语法通过')
    cfg=load_json(root/'config/settings.json')
    from .scheduler import Scheduler
    Scheduler(root,cfg)
    assert len(validate_catalog(load_json(root/'config/logistics.json')))==56
    results.append('56 项后勤数据及日常调度配置有效')
    for mode in LONG_TASKS: validate_job({'kind':'long','task':mode})
    from .orders import plan_settings
    assert sum(plan_settings(root).values())==20
    results.append('长期任务及每周 20 次订单配置有效')
    from .gameboot import load_game_config
    game=load_game_config()
    assert game.launch or game.exe_path and game.exe_path.is_file()
    results.append('游戏启动配置可解析；未启动游戏')
    import tkinter,psutil,win32gui,win32file,numpy
    interp=tkinter.Tcl();assert interp.eval('info patchlevel')
    spec=importlib.util.spec_from_file_location('speed_offline',root/'runtime/speed/speedhack_safe.py')
    module=importlib.util.module_from_spec(spec);sys.modules[spec.name]=module;spec.loader.exec_module(module)
    speed=module.load_speedog_config(root/'runtime/speed/speedog.conf')
    assert speed and speed.process_name.casefold()==game.process_name.casefold()
    results.append('Python、Tk、Windows 与倍速依赖可加载；未连接倍速进程')
    from maa.toolkit import Toolkit
    from maa.resource import Resource
    Toolkit.init_option(root/'checks/generated/native')
    from maa.tasker import Tasker
    assert Tasker.set_reco_image_cache_limit(64),'MAA 识别图像缓存限制失败'
    results.append('MAA 原生识别图像缓存上限 64 设置通过')
    resource=Resource()
    provider=cfg.get('inference_provider','auto')
    assert provider in ('cpu','auto'),'inference_provider 无效'
    if provider=='cpu':assert resource.use_cpu(),'CPU 识别推理设置失败'
    results.append('识别推理后端：'+provider)
    assert resource.post_bundle(root/'resources').wait().succeeded,'MAA 资源加载失败'
    from .runtime import task_options
    from .base_overrides import dormitory_overrides,chess_overrides
    for name,spec in load_json(root/'config/recipes.json').items():
        entry,overrides=task_options(root,name)
        assert resource.override_pipeline(overrides),name
        assert resource.get_node_data(entry),f'缺少入口 {entry}'
    from .farm_profiles import PROFILES
    for mode,name in cfg['farm_tasks'].items():
        entry,overrides=task_options(root,name)
        assert resource.override_pipeline(PROFILES[mode](overrides,False)),mode
        assert resource.get_node_data(entry),entry
        if mode=='gray':
            wait=resource.get_node_data('自动值守_等待代理')
            assert wait['timeout']==resource.get_node_data('灰域_代理确认')['timeout']>=90000
            for source in (entry,'灰域_进入灰域','灰域_战斗页探查识图'):
                assert resource.get_node_data(source)['next'][0]['name']=='灰域_入口奖励',source
    assert resource.override_pipeline(dormitory_overrides(root))
    assert resource.override_pipeline(chess_overrides(root))
    for filename in ('134_override.json','weekly_override.json'):
        assert resource.override_pipeline(load_json(root/'app/autopilot'/filename)),filename
    for name in ('日训_入口','收归_入口','营地_入口','周常5-4E_入口'):
        assert resource.get_node_data(name),name
    from .routines import INSPECT
    for kind,overrides in INSPECT.items():
        assert resource.override_pipeline(overrides),kind
        for name,node in overrides.items():
            if node.get('action')=='DoNothing':
                actual=resource.get_node_data(name)
                assert actual['action']['type']=='DoNothing' and not actual.get('next'),name
    results.append('游戏启动核对的训练、营地、收归入口和只读终点验证通过')
    results.append('MAA 原生资源、7 份任务配置及宿舍/兵棋/战斗覆盖加载通过；未创建游戏控制器')
    report={'at':time.time(),'kind':'offline-only','results':results,
        'not_tested':['新目录真实战斗','跨用户实际启动','长期连续实机运行']}
    atomic_json(root/'checks/offline-result.json',report)
    for line in results:print(line)
    return report
