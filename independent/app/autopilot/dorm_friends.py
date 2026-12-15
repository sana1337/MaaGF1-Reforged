"""A liked friend is a skip, never proof that the whole visit loop is finished."""
import hashlib,re,time
from .runtime import merge

POLICY='guarded-profile-all-friends-v4'

def visit_screen(b,frame):
    # The friendship-points badge disappears when Like becomes Message.
    # Read the button label only. Never click the message control.
    return bool(b.ocr('参观',(0,620,180,92),frame) and
                b.ocr('^(点赞|留言)$',(1035,575,245,145),frame))

def anonymous_signature(frame):
    # A blank account name can still have a fixed line of bright text.
    # Ignore the animated room, the mutable likes and the user profile text itself.
    mask=frame[53:74,878:1168,:3].min(axis=2)>192
    if not 90<=int(mask.sum())<=3500:return None
    return 'blank:'+hashlib.sha256(mask.tobytes()).hexdigest()[:24]

class DormFriends:
    def __init__(self,b,overrides):self.b,self.overrides=b,overrides

    def safe_frame(self):
        frame=self.b.screen()
        if self.b.ocr('请勿输入个人隐私|遵守公序良俗',(190,480,900,100),frame):
            self.b.fail('宿舍意外进入聊天窗口；未点击、未输入，已保存现场')
        return frame

    def enter(self,entry=None):
        # Never open the sort menu. Its former click area overlaps chat buttons
        # when the dropdown closes. Each step has a distinct postcondition.
        b=self.b
        b.home()
        frame=self.safe_frame()
        if not b.ocr('好友',(570,595,220,125),frame):
            b.fail('主菜单好友入口未确认')
        b.click(712,676)
        for _ in range(20):
            frame=self.safe_frame()
            if b.ocr('好友列表',(0,90,210,130),frame):break
            time.sleep(.5)
        else:b.fail('好友列表未出现；没有继续点击')
        counters=b.ocr(r'\d+\s*[/／]\s*\d+',(0,0,1280,720),frame)
        totals=[]
        for hit in counters:
            match=re.search(r'(\d+)\s*[/／]\s*(\d+)',hit.text)
            if match and 1<=int(match[1])<=int(match[2])<=300:totals.append(int(match[1]))
        self.expected_friends=totals[0] if len(totals)==1 else None
        # Row centre, far from all right-hand chat icons.
        b.click(556,250)
        for _ in range(20):
            frame=self.safe_frame()
            if b.ocr('认证码',(1000,550,200,70),frame) and b.ocr('参观',(920,568,300,152),frame):break
            time.sleep(.5)
        else:b.fail('好友资料页及参观按钮未确认；没有继续点击')
        b.click(1060,650)
        self.read_identity()
        if b.speed:b.speed.task('dormitory')

    def read_identity(self):
        b=self.b;previous=None
        for _ in range(12):
            frame=self.safe_frame()
            key=self.identity(frame)
            if key is not None and key==previous:
                self.last_frame,self.last_identity=frame,key
                return key
            previous=key;time.sleep(.3)
        b.fail('宿舍好友昵称/点赞数未取得两次一致识别；不记录完成')

    def identity(self,frame):
        # One line recognition replaces three overlapping OCR requests.
        hits=self.b.ocr('.+',(870,8,350,48),frame,only_rec=True)
        text=re.sub(r'\s+','',hits[0].text) if len(hits)==1 else ''
        match=re.fullmatch(r'(.+)的宿舍(\d+)(?:赞)?',text)
        if match:return (match[1],int(match[2]))
        blank=re.fullmatch(r'的宿舍(\d+)赞',text)
        if blank and visit_screen(self.b,frame):
            signature=anonymous_signature(frame)
            if signature:return (signature,int(blank[1]))
        return None

    def care(self):
        b=self.b
        if not hasattr(self,'last_frame'):
            current=self.read_identity()
            frame=getattr(self,'last_frame',None)
            if frame is None:frame=self.safe_frame()
        else:
            current=self.last_identity;frame=self.last_frame
        battery=False
        if b.template('宿舍_偷电',frame):
            o=merge({},self.overrides)
            o=merge(o,{'宿舍_偷电成功':{'next':[]}})
            b.run('宿舍_偷电',o,'dormitory',timeout=45)
            battery=True
            if self.read_identity()[0]!=current[0]:b.fail('领取电池后好友身份发生变化')
            frame=self.last_frame
        clicked=False
        for _ in range(10):
            comment=b.ocr('留言',(1100,638,165,45),frame,only_rec=True)
            if comment:
                return {'liked':int(clicked),'already_liked':int(not clicked),'batteries':int(battery),
                        'identity':current}
            likes=b.ocr('点赞|(?i:like|ke)',(1035,575,245,145),frame)
            if likes and not clicked:
                o=merge({},self.overrides)
                o=merge(o,{'宿舍_点击点赞':{'next':[]}})
                b.run('宿舍_点击点赞',o,'dormitory',timeout=30)
                clicked=True
            time.sleep(.3)
            frame=self.safe_frame()
            after=self.identity(frame)
            if after is None:
                after=self.read_identity();frame=self.last_frame
            if after[0]!=current[0] or after[1]<current[1]:b.fail('点赞后好友身份或点赞数异常变化')
            current=after
            self.last_frame,self.last_identity=frame,current
        b.fail('当前好友没有确认已点赞状态；可能仍在加载，未记为整轮完成')

    def next_friend(self,current):
        b=self.b
        o=merge({},self.overrides)
        o=merge(o,{'宿舍_点击下一个宿舍':{'next':[]}})
        # A missed click/unchanged room must never look like a complete cycle.
        for _ in range(3):
            self.safe_frame()
            b.run('宿舍_点击下一个宿舍',o,'dormitory',timeout=30)
            for _ in range(3):
                key=self.read_identity()
                if key[0]!=current[0]:return key
                time.sleep(1)
        b.fail('切换好友后昵称与点赞数一直未变化；不能确认遍历完成')

    def visit(self,entry,max_friends=300,max_seconds=3600,on_progress=None):
        b=self.b
        self.enter(entry)
        key=getattr(self,'last_identity',None) or self.read_identity()
        first=None;seen=set();started=time.monotonic();deadline=started+max_seconds
        run_day=int((time.time()+8*3600)//86400)
        counts={'visited':0,'liked':0,'already_liked':0,'batteries':0,
                'expected_friends':getattr(self,'expected_friends',None)}
        while time.monotonic()<deadline:
            if int((time.time()+8*3600)//86400)!=run_day:
                b.fail('宿舍遍历跨过零点，之前好友的今日状态已失效；不记录完成')
            if first and key[0]==first[0] and len(seen)>=2:
                if first[0].startswith('blank:') and not counts['expected_friends']:
                    b.fail('首位好友无昵称且未确认名单人数，不能据此判定完成')
                if key[1]>=first[1] and (counts['expected_friends'] is None or counts['visited']==counts['expected_friends']):
                    counts.update(complete=True,policy=POLICY,checked_at=time.time(),basis='全部逐一确认已点赞并完整绕回起点')
                    return counts
                b.fail('回到起点但核对人数与好友总数不符，或点赞计数异常；不记录完成')
            if key in seen or any(key[0]==known[0] for known in seen):
                b.fail('好友访问发生重复，但未确认完整绕回起点；不记录完成')
            if counts['visited']>=max_friends:
                b.fail('宿舍访问达到保护上限，仍未确认完整一轮；不记录完成')
            result=self.care()
            after=result.get('identity') or self.read_identity()
            if after[0]!=key[0] or after[1]<key[1]:
                b.fail('处理点赞时好友身份或点赞数异常变化；不记录完成')
            if after in seen:b.fail('好友身份重复，无法可靠区分；不记录完成')
            seen.add(after)
            if first is None:first=after
            counts['visited']+=1
            for name in ('liked','already_liked','batteries'):counts[name]+=result[name]
            counts['elapsed_seconds']=round(time.monotonic()-started,1)
            counts['seconds_per_friend']=round(counts['elapsed_seconds']/counts['visited'],2)
            if on_progress:on_progress(dict(counts,complete=False,policy=POLICY))
            b.progress.checkpoint('宿舍已核对好友:'+str(counts['visited']))
            key=self.next_friend(after)
        b.fail('宿舍完整遍历超时；保留未完成状态及现场')
