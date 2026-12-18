"""Daily wrappers around the bundle's dormitory and chess pipelines."""
import time
from . import limits
from .core import daily_time,chess_quota,chess_quota_decreased
from .runtime import task_options,merge
from .base_overrides import chess_overrides,dormitory_overrides

def navigation_loading(image):
    # Rotating white ring at the bottom right of the dimmed battle page.
    if getattr(image,'shape',None)!=(720,1280,3):return False
    import numpy as np
    patch=image[540:682,1150:1280,:]
    y,x=np.ogrid[540:682,1150:1280]
    radius=(x-1220)**2+(y-608)**2
    white=patch.min(axis=2)>230
    return int((white & (radius>=38**2) & (radius<=62**2)).sum())>1050


class DailyBase:
    def __init__(self,b,state,save):
        self.b,self.state,self.save=b,state,save

    def open_navigation(self):
        b=self.b
        b.home()
        b.run('日训_基地战斗',{'日训_基地战斗':{'next':[]}})
        from .live import emit
        attempts=0
        # A visible navigation button is not clickable while combat data loads.
        for tick in range(limits.NAVIGATION_POLLS):
            b.check()
            frame=b.screen()
            if navigation_loading(frame):
                if tick%10==0:emit('等待','战役数据加载中，暂不操作导航')
            elif b.template('收归_移动导航',frame):
                return
            elif attempts<limits.NAVIGATION_ATTEMPTS and b.template('收归_展开导航',frame):
                b.run('收归_展开导航',{'收归_展开导航':{'next':[]}})
                attempts+=1
                time.sleep(limits.NAVIGATION_INTERVAL)
                continue
            time.sleep(limits.NAVIGATION_INTERVAL)
        b.fail('战役导航未确认展开，未滑动或选择目标')

    def open_dorm(self):
        b=self.b
        self.open_navigation()
        for _ in range(5):
            if b.ocr('收纳库',(1030,625,250,95)):
                return
            b.click_text('第[1一]宿舍',(850,320,360,115),required=False)
            time.sleep(1)
        b.fail('未从主菜单进入第 1 宿舍')

    def open_chess(self):
        b=self.b
        self.open_navigation()
        for _ in range(4):
            if b.click_text('咖啡厅',(0,220,1280,110),required=False):
                break
            b.run('收归_移动导航',{'收归_移动导航':{'next':[]}})
        else:
            b.fail('导航中未找到咖啡厅')
        for _ in range(8):
            if b.ocr('创建房间',(250,590,170,110)):
                return
            if b.ocr('咖啡厅',(380,10,180,75)):
                b.click(1058,546)
            time.sleep(1)
        b.fail('未从咖啡馆进入兵棋大厅')

    def dormitory(self):
        from .dorm_friends import DormFriends,POLICY
        b=self.b
        record=self.state.setdefault('dormitory',{})
        if record.get('friends_policy')!=POLICY or record.get('friends_until',0)<=time.time():
            # Remove the former unverified success before attempting any actions.
            record.pop('friends_until',None)
            self.state['timers'].pop('dormitory',None)
            self.save()
            entry,o=task_options(b.root,'2.基地 - 宿舍任务')
            o=merge(o,dormitory_overrides(b.root))
            def progress(counts):
                record['friends_audit']={**counts,'checked_at':time.time()}
                self.save()
            result=DormFriends(b,o).visit(entry,on_progress=progress)
            if not result or not result.get('complete'):
                b.fail('宿舍好友遍历未确认结束')
            record['friends_policy']=POLICY
            record['friends_audit']=result
            record['friends_until']=daily_time(time.time(),b.cfg,tomorrow=True)
            self.save()
        record.pop('hearts_until',None)
        self.state['timers']['dormitory']=record['friends_until']
        self.save()
        b.home()

    def read_chess_quota(self,probe=False):
        b=self.b
        # This is the remaining earning allowance, never the wallet balance.
        for _ in range(5):
            if b.ocr('活跃对局',(110,525,560,55)):
                break
            b.click_text('扭蛋机',(1160,20,115,80),required=False)
            time.sleep(1)
        samples=[]
        for attempt in range(2):
            hits=b.ocr('活跃对局',(110,525,560,55))
            try:
                if len(hits)!=1:
                    raise ValueError('额度行不唯一')
                samples.append(chess_quota(hits[0].text))
            except ValueError:
                if probe:return None
                b.fail('扭蛋机可获取券额度识别失败；没有启动兵棋或扭蛋')
            if attempt==0:time.sleep(.5)
        if samples[0]!=samples[1]:
            if probe:return None
            b.fail('兵棋可获取额度两次识别不一致')
        record=self.state.setdefault('chess',{})
        record.update(quota=samples[-1],checked_at=time.time(),quota_text=hits[0].text)
        self.save()
        # Back arrow only: no gacha purchase buttons are used.
        for _ in range(5):
            if not b.ocr('活跃对局',(110,525,560,55)) and b.ocr('创建房间',(250,590,170,110)):
                return samples[-1]
            b.click(140,125)
        b.fail('读取兵棋额度后未退出扭蛋机')

    def resume_chess(self,frame):
        b=self.b
        record=self.state.get('chess',{})
        if record.get('before_game') is None or record.get('phase') not in ('playing','reward','check'):
            return False
        if b.ocr('领取奖励|活跃对局',(381,198,530,288),frame):
            record['phase']='reward'
        elif b.ocr('游戏结束',(110,0,250,100),frame) or b.ocr('创建房间',(250,590,170,110),frame):
            record['exit_pending']=True
        elif record['phase']!='playing' or not b.ocr('资料|持有',(919,11,263,126),frame):
            return False
        from .live import emit
        emit('恢复','兵棋对局待核对，接回当前进度')
        b.recorder.private=False
        self.chess()
        return True

    def chess(self):
        b=self.b
        record=self.state.setdefault('chess',{})
        # Migrate the former fixed-one-game record; it is not quota evidence.
        record.pop('complete_until',None)
        if record.get('exit_pending'):
            self.leave_chess()
        elif record.get('phase')=='reward':
            self.finish_chess()
        elif record.get('phase')=='playing':
            if b.ocr('领取奖励|活跃对局',(381,198,530,288)):
                self.finish_chess()
            elif b.ocr('资料|持有',(919,11,263,126)):
                self.play_chess_game()
            else:
                b.fail('上次兵棋对局结果不明，请根据诊断确认后再恢复，避免重复开局')
        else:
            self.open_chess()
        spec=b.cfg['routine']['chess']
        for _ in range(spec.get('max_games_per_check',20)+1):
            quota=self.read_chess_quota()
            previous=record.get('before_game')
            if previous is not None:
                if not chess_quota_decreased(previous,quota,record['started_at'],time.time()):
                    b.fail('兵棋结算后可获取额度没有下降，停止重复开局')
                record.pop('before_game',None)
                record.pop('phase',None)
                self.save()
            if quota<=spec.get('stop_quota',100):
                record['next_check']=daily_time(time.time(),b.cfg,tomorrow=True)
                self.state['timers']['chess']=record['next_check']
                self.save()
                b.home()
                return
            if _==spec.get('max_games_per_check',20):
                b.fail('兵棋连续对局达到保护上限，请检查额度记录')
            record.update(before_game=quota,started_at=time.time(),phase='playing')
            record.pop('reward_seen_at',None)
            self.save()
            self.play_chess_game()

    def play_chess_game(self):
        b=self.b
        entry,o=task_options(b.root,'2.基地 - 兵棋挂机')
        o=merge(o,chess_overrides(b.root))
        # Keep original game strategy, stop at the reward screen for verification.
        o=merge(o,{'兵棋重置_领取奖励':{'action':'DoNothing','next':[]}})
        d=b.run(entry,o,'chess',timeout=1800)
        if not d or '兵棋重置_领取奖励' not in {n.name for n in d.nodes}:
            b.fail('兵棋原脚本未到达奖励页')
        self.finish_chess()

    def finish_chess(self):
        b=self.b
        record=self.state.setdefault('chess',{})
        # Persist the visible reward before dismissing it, so interruption at
        # acknowledgement cannot cause another daily game.
        if b.ocr('领取奖励|活跃对局',(381,198,530,288)):
            record['reward_seen_at']=time.time()
            record['phase']='reward'
            self.save()
        elif not record.get('reward_seen_at'):
            b.fail('兵棋没有已核对的奖励证据')
        for _ in range(4):
            if b.ocr('领取奖励|活跃对局',(381,198,530,288)):
                b.run('兵棋重置_领取奖励',{'兵棋重置_领取奖励':{
                    'duration':150,'next':[]}},timeout=30)
            elif b.ocr('游戏结束',(110,0,250,100)):
                record['exit_pending']=True
                self.save()
                self.leave_chess()
                return
            time.sleep(1)
        b.fail('兵棋奖励确认后未出现游戏结束页')

    def leave_chess(self):
        b=self.b
        for _ in range(10):
            if b.ocr('创建房间',(250,590,170,110)):
                self.state.setdefault('chess',{}).pop('exit_pending',None)
                self.state['chess']['phase']='check'
                self.save()
                return
            if b.template('日训_返回基地'):
                self.open_chess()
                continue
            if b.ocr('是否退出房间',(420,265,440,100)):
                b.click_text('确定',(650,450,200,100))
            elif b.ocr('游戏结束',(110,0,250,100)) or b.ocr('开始游戏',(1070,621,156,76)):
                b.click(70,60)
            else:
                time.sleep(1)
        b.fail('兵棋已结算，但未能退出房间')
