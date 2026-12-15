"""Build the effective MAA graph once per farming interval."""
from .runtime import merge


def prepare_gray(overrides,one_round):
    from .gray_entry import SAFE_GRAY_ENTRY,ENTRY_REWARD,close_preview,BLANK
    from .runtime import interruptible_wait
    # Maa's native post_delay sleeps through post_stop.
    proxy=overrides.get('灰域_代理确认',{})
    if proxy.get('post_delay',0)>0:
        overrides['自动值守_等待代理']=interruptible_wait(proxy['post_delay'],[
            '灰域_加速结算检测','灰域_代理确认'])
        # The timeout belongs to the node whose NEXT list waits for results.
        # Moving the delay into a custom action otherwise restores Maa's 20s default.
        overrides['自动值守_等待代理']['timeout']=proxy.get('timeout',90000)
        proxy.update(post_delay=0,next=['自动值守_等待代理'])
    overrides=merge(overrides,{
        '!开始打灰':{'next':['灰域_入口奖励','灰域_选择地图','灰域_进入灰域',
                           '灰域_灰域检测','灰域_奇遇代理','[JumpBack]灰域_领取奖励']},
        '灰域_进入灰域':SAFE_GRAY_ENTRY,
        '灰域_战斗页探查识图':{'next':['灰域_入口奖励','灰域_灰域检测','灰域_战斗页探查识图']},
        '灰域_入口奖励':ENTRY_REWARD,
    })
    overrides=merge(overrides,{
        '灰域_切换地图':{'target':[110,630,1,1],'duration':150,'post_delay':700,
            'next':['自动值守_关闭战斗预览','灰域_选择地图','灰域_切换地图']},
        '自动值守_关闭战斗预览':close_preview(['灰域_灰域检测']),
    })
    # The score is visible through both stacked overlays. It is a signal
    # to stop advancing results, never a reason to click the map.
    settlement=['自动值守_关闭结算预览','灰域_领取奖励','自动值守_灰域边界']
    overrides=merge(overrides,{
        '灰域_确认切换':{'duration':150,'post_delay':1000,'next':['灰域_检测','灰域_确认切换']},
        '灰域_加速结算检测':{'next':['灰域_加速结算检测','灰域_结算检测','灰域_加速结算']},
        '灰域_加速结算':{'target':[*BLANK,1,1]},
        '灰域_结算检测':{'action':'DoNothing','post_delay':1100,'next':settlement},
        '自动值守_关闭结算预览':close_preview(settlement),
        '灰域_领取奖励':{'target':[*BLANK,1,1],'duration':150,'post_delay':900,'next':settlement},
        '自动值守_灰域边界':{'recognition':'OCR','roi':[744,61,443,113],'expected':'变化',
            'action':'Custom','custom_action':'autopilot_boundary',
            'custom_action_param':{'next':['灰域_灰域检测']},'next':[]},
    })
    # A completed reroll is also a safe cycle boundary; no encounter
    # may appear for minutes, which must not delay resource protection.
    overrides=merge(overrides,{
        '灰域_检测':{'next':['自动值守_刷新边界']},
        '自动值守_刷新边界':{'recognition':'OCR','roi':[744,61,443,113],'expected':'变化',
            'action':'Custom','custom_action':'autopilot_boundary',
            'custom_action_param':{'next':['灰域_灰域检测']},'next':[]},
    })
    if one_round:
        # A map reroll alone cannot prove a farming cycle worked.
        for boundary in ('自动值守_灰域边界','自动值守_刷新边界'):
            overrides[boundary]['custom_action_param']['required_nodes_any']=['灰域_结算检测']
    return overrides


def prepare_134(overrides,one_round):
    # Batch OCR clips detected lines to each ROI before scaling. Keep the
    # edges between text rows to avoid expanding 1px slivers into huge inputs.
    rarity,category=overrides['134重置_关闭角色展示']['all_of']
    rarity['roi']=[700,60,550,470]
    category['roi']=[0,110,450,125]
    overrides['134重置_关闭战利品']['roi']=[0,150,450,170]
    overrides['134重置_再次作战']['roi']=[277,558,188,97]
    continuation=overrides['134部署_布置完成']['next']
    if isinstance(continuation,str):
        continuation=[continuation]
    overrides=merge(overrides,{'134部署_布置完成':{
        'action':'Custom','custom_action':'autopilot_boundary',
        'custom_action_param':{'next':continuation,'min_visits':2 if one_round else 1,
            'required_nodes_any':['134战斗_执行计划']},'next':[]}})
    # Replay normally preserves zoom. Only skip scrolling if the original
    # anchor is in its narrow, validated ROI and the start button was found.
    return merge(overrides,{
        '134重置_地图待开始':{'next':['134一体_确认对齐','134一体_地图']},
        '134恢复_终止遗留作战':{'post_delay':1800,'timeout':45000,
            'next':['134恢复_确认终止','134恢复_战斗结算','134恢复_作战结算',
                    '134一体_战斗列表','134一体_主菜单']},
        '134战斗_点击1队图标':{'post_delay':450,'post_wait_freezes':0},
        '134战斗_出现妖精技能释放':{'post_delay':100},
        '134战斗_点击计划模式':{'post_delay':600},
        '134部署_点击2队new':{'post_delay':550},
        '134编队_返回地图':{'post_delay':900},
        '134倍速适配_点击2队单VV准备撤离':{'pre_delay':450},
        '134战斗_点击2队单vv准备补给':{'pre_delay':650},
        '134重置_关闭角色展示':{'post_delay':450},
    })


def prepare_advance(overrides,one_round):
    overrides=merge(overrides,{
        'ad逃亡_计算时间':{'action':'Custom','custom_action':'autopilot_boundary',
            'custom_action_param':{'next':['ad逃亡_开始作战']},'next':[]},
        'ad_retry_esc':{'action':'StopTask','next':[]},
        # Stop the map graph before any blind scroll when an old sortie blocks entry.
        'ad_retry_reset':{'next':['值守_已有作战','ad逃亡_战斗Spot缩放','ad逃亡_进入卷积核关卡']},
        'ad逃亡_战斗Spot滑动':{'next':['值守_已有作战','ad逃亡_部署梯队','ad逃亡_战斗Spot缩放']},
        '值守_已有作战':{'recognition':'OCR','roi':[285,245,710,135],
            'expected':['不能同时进行多个作战'],'action':'DoNothing','next':[]},
    })
    if one_round:
        overrides['ad逃亡_计算时间']={
            'action':'DoNothing','next':['ad逃亡_开始作战']}
    # Wait for the existing selection OCR to verify the deployment panel.
    return merge(overrides,{'ad逃亡_部署梯队':{'post_delay':700}})


PROFILES={'gray':prepare_gray,'134':prepare_134,'advance':prepare_advance}
