"""Read-only predicates. All evidence for one decision comes from one frame."""

def deployment_134(b, frame):
    return (b.ocr('^开始作战$', (944,571,335,148), frame)
            and b.ocr('^任务选择$', (0,0,155,95), frame)
            and b.template('134部署_部署梯队', frame))


def active_battle(b, frame):
    return (b.ocr('^终止作战$', (180,0,220,110), frame)
            and b.ocr('结束回合|执行', (1080,600,200,120), frame))


def battle_or_result(b, frame):
    return active_battle(b, frame) or b.ocr('^战斗结算$', (0,0,360,110), frame)


def deployment_button(b, frame):
    return b.ocr('全体出征', (900,580,380,140), frame)


def logistics_title(b, frame):
    return b.ocr('后勤支援', (0,0,400,100), frame)


def logistics_receipt(b, frame):
    return deployment_button(b, frame) and logistics_title(b, frame)
