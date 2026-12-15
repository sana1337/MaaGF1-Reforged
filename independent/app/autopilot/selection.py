"""Explicit jobs. Starting a task never consults a previous choice."""
LONG_TASKS = {'gray':'灰域探查', '134':'13-4', 'advance':'Advanced 0 元购'}
SHORT_TASKS = {'logistics':'收取并续派后勤', 'pool':'收归行动（自然脉冲）',
    'dormitory':'宿舍好友点赞', 'train':'云图回廊高级训练', 'camp':'前进营地',
    'chess':'兵棋额度处理', 'weekly':'每周任务', 'orders':'特殊订单', 'quests':'检查并领取任务奖励',
    'fusion':'融合演习','retire':'拆解二、三、四星人形',
    'login':'仅验证登录（到主菜单即停止）'}

MENU_TASKS = {key:SHORT_TASKS[key] for key in ('pool','dormitory','chess','retire')}

def validate_job(job):
    if not isinstance(job,dict):raise ValueError('启动请求无效')
    kind,task=job.get('kind'),job.get('task')
    if kind=='long' and task in LONG_TASKS or kind=='once' and task in SHORT_TASKS:return job
    raise ValueError('启动请求不是已支持的长期任务或单次小任务')
