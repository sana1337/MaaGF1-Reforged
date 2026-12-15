def navigation_retry(prefix):
    retry=prefix+'_重试展开导航'
    menu=[prefix+'_导航目的地',prefix+'_移动导航']
    return {
        prefix+'_展开导航':{'timeout':45000,'on_error':[*menu,retry]},
        retry:{'recognition':'And','all_of':[
            {'recognition':'TemplateMatch','template':'Routine/nav-button.png',
             'threshold':.83,'roi':[125,5,155,105]},
            {'recognition':'ColorMatch','roi':[180,22,64,64],
             'lower':[[219,219,219]],'upper':[[255,255,255]],'count':80},
            {'recognition':'OCR','expected':'战斗','roi':[270,0,210,97]}],
            'action':'LongPress','target':[208,55,1,1],'duration':120,
            'post_delay':1000,'timeout':30000,'max_hit':1,'next':menu},
    }


CAMP={
    '营地_页面':{'next':['营地_立即出发','营地_验证探索中','营地_结算','营地_控制台']},
    '营地_验证探索中':{'recognition':'TemplateMatch','template':'Routine/exploring.png',
        'roi':[1148,650,106,59],'threshold':.9,'next':['营地_读取倒计时']},
    '营地_立即出发':{'duration':150,'post_delay':1200,
        'next':['营地_确认出发','营地_验证探索中','营地_面板出发','营地_奖励']},
    '营地_面板出发':{'duration':150,'post_delay':1200,
        'next':['营地_确认出发','营地_验证探索中','营地_面板出发','营地_关闭面板']},
    '营地_确认出发':{'next':['营地_验证探索中','营地_关闭面板']},
    '营地_关闭面板':{'next':['营地_验证探索中']}}
