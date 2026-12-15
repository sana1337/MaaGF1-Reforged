"""Read actual weekly counters; quest links are never used for navigation."""
import re
import time
from .core import atomic_json, next_reset

LABELS = {
    'boss':'首领单位', 'camp':'前进营地', 'enemies':'普通单位',
    'wins':'战斗胜利', 'gray':'灰域探查', 'manufacture':'军备扩建',
    'logistics':'后勤支援', 'train':'模拟作战', 'purchase':'装扮采购',
    'special':'特别任务', 'pool':'收归行动',
}

def parse_rows(hits):
    rows={}
    for hit in hits:
        text=re.sub(r'\s+','',hit.text)
        if '每周' not in text:
            continue
        key=next((k for k,v in LABELS.items() if v in text),None)
        if not key:
            continue
        y=hit.box[1]
        nearby=[h for h in hits if y-5<=h.box[1]<y+65]
        description=' '.join(h.text for h in nearby if h is not hit and h.box[0]<780)
        counters=[]
        for h in nearby:
            if h.box[0]<780:
                continue
            match=re.search(r'(\d+)\s*[/／]\s*(\d+)',h.text)
            if match and int(match[2])>0:
                counters.append((int(match[1]),int(match[2])))
        if len(counters)!=1:
            if any('已完成' in h.text and h.box[0]>=780 for h in nearby):
                rows[key]={'title':LABELS[key],'current':None,'target':None,'complete':True,'description':description}
            continue  # A clipped row will be read after the next scroll.
        current,target=counters[0]
        rows[key]={'title':LABELS[key],'current':current,'target':target,
                   'complete':current>=target,'description':description}
    return rows

class Quests:
    def __init__(self, bridge, state, save):
        self.b,self.state,self.save=bridge,state,save

    def open(self):
        self.b.home()
        self.b.progress.begin('navigation')
        for _ in range(3):
            self.b.click_text('任务',(520,635,125,75))
            for _ in range(4):
                if self.b.ocr('每周事务|每周任务',(0,105,195,100)):
                    return
                time.sleep(1)
        self.b.fail('任务入口未切换至每周任务页')

    def dismiss_reward(self):
        if self.b.ocr('获得|领取奖励|REWARD',(0,160,1280,210)):
            self.b.click(950,610)
            return True
        return False

    def claim(self):
        for _ in range(15):
            if self.dismiss_reward():
                continue
            if not self.b.click_text('任务结算',(1030,635,245,85),required=False):
                return
            time.sleep(1)
            if not self.dismiss_reward():
                return
        self.b.fail('任务奖励连续领取超过上限')

    def scan(self, claim=True):
        self.open()
        if claim:
            self.claim()
        # Returning to the page sorts unfinished/claimable rows first.
        rows={}
        previous=None
        unchanged=0
        for _ in range(25):
            hits=self.b.ocr('.+',(205,145,675,575))
            signature=tuple((h.text,round(h.box[1]/5)) for h in hits)
            old_count=len(rows)
            for key,row in parse_rows(hits).items():
                if key not in rows or row['current'] is not None:
                    rows[key]=row
            if len(rows)>old_count:
                self.b.progress.checkpoint('已读周任务 '+str(len(rows)))
            unchanged=unchanged+1 if signature==previous else 0
            if unchanged>=2 or len(rows)==len(LABELS):
                break
            previous=signature
            self.b.wait(self.b.controller.post_swipe(550,650,550,235,1200),10)
            time.sleep(1.5)
        if not rows:
            if not claim:
                self.b.home()
                return None
            self.b.fail('未读取到任何有效周任务计数')
        weekly={'reset_at':next_reset(time.time(),True),'checked_at':time.time(),
                'rows':rows,'unread':sorted(set(LABELS)-set(rows))}
        self.state['weekly']=weekly
        self.save()
        atomic_json(self.b.root/'state/weekly-status.json',weekly)
        print('周任务：'+str({k:(f"{r['current']}/{r['target']}" if r['current'] is not None else '已完成') for k,r in rows.items()}),flush=True)
        self.b.home()
        return weekly

def needed(weekly,key):
    row=weekly.get('rows',{}).get(key)
    if row and row['complete']:
        return 0
    return max(0,row['target']-row['current']) if row else None
