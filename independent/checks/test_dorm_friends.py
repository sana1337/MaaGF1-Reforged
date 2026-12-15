import tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from autopilot.dorm_friends import DormFriends,POLICY
from autopilot.daily_base import DailyBase

def bridge():
    b=Mock();b.fail.side_effect=lambda reason:(_ for _ in ()).throw(RuntimeError(reason))
    b.ocr.return_value=[]
    return b

class SimulatedFriends(DormFriends):
    def enter(self,entry=None):pass
    def __init__(self,liked):
        super().__init__(bridge(),{})
        self.rooms=[{'name':chr(65+i),'count':10+i,'liked':flag} for i,flag in enumerate(liked)]
        self.index=0;self.cared=[]
    def read_identity(self):
        room=self.rooms[self.index];return room['name'],room['count']
    def care(self):
        room=self.rooms[self.index];self.cared.append(room['name']);was=room['liked']
        room['liked']=True
        if not was:room['count']+=1
        return {'liked':int(not was),'already_liked':int(was),'batteries':0}
    def next_friend(self,current):
        self.index=(self.index+1)%len(self.rooms);return self.read_identity()

class DormFriendsTests(unittest.TestCase):
    def test_blank_name_requires_visit_screen_and_stable_nonempty_signature(self):
        import numpy as np
        b=bridge()
        f=DormFriends(b,{})
        frame=np.zeros((720,1280,3),dtype=np.uint8)
        fields={'.+':'的宿舍 123赞','参观':'参观','^(点赞|留言)$':'点赞'}
        b.ocr.side_effect=lambda p,*a,**k:[SimpleNamespace(text=fields[p])] if p in fields else []
        self.assertIsNone(f.identity(frame))
        frame[54:66,890:941]=255
        key=f.identity(frame)
        self.assertTrue(key[0].startswith('blank:'))
        fields['.+']='的宿舍124赞'
        fields['^(点赞|留言)$']='留言'
        self.assertEqual(f.identity(frame),(key[0],124))
        frame[56:60,949:961]=255
        self.assertNotEqual(key[0],f.identity(frame)[0])
        fields.pop('参观')
        self.assertIsNone(f.identity(frame))
        b.click.assert_not_called()

    def test_blank_first_room_requires_an_independent_roster_count(self):
        f=SimulatedFriends([True,True,True])
        f.rooms[0]['name']='blank:abc'
        with self.assertRaisesRegex(RuntimeError,'名单人数'):f.visit('entry')
        f.expected_friends=3
        self.assertTrue(f.visit('entry')['complete'])

    def test_cross_midnight_cannot_mark_new_day_complete(self):
        f=SimulatedFriends([True,True])
        with patch('autopilot.dorm_friends.time.time',side_effect=[0,86400]):
            with self.assertRaisesRegex(RuntimeError,'零点'):f.visit('entry')
    @patch('autopilot.dorm_friends.time.sleep')
    def test_cached_title_with_numeric_nickname_uses_actual_praise(self,_):
        b=bridge();b.ocr.side_effect=lambda pattern,*a,**k:[] if '请勿' in pattern else [SimpleNamespace(text='玩家123的宿舍5911赞')]
        self.assertEqual(DormFriends(b,{}).read_identity(),('玩家123',5911))
    def test_second_friend_liked_does_not_skip_third(self):
        f=SimulatedFriends([False,True,False])
        result=f.visit('entry')
        self.assertEqual(f.cared,['A','B','C'])
        self.assertEqual((result['visited'],result['liked'],result['already_liked']),(3,2,1))
        self.assertTrue(result['complete'])
    def test_first_friend_already_liked_still_walks_cycle(self):
        f=SimulatedFriends([True,False,False]);f.visit('entry')
        self.assertEqual(f.cared,['A','B','C'])
    def test_all_liked_no_extra_likes_but_full_cycle_checked(self):
        f=SimulatedFriends([True,True,True]);result=f.visit('entry')
        self.assertEqual((result['visited'],result['liked']),(3,0))
    def test_other_visitors_liking_first_friend_does_not_break_completed_cycle(self):
        f=SimulatedFriends([True,True,True]);original=f.next_friend
        def next_room(current):
            key=original(current)
            return (key[0],key[1]+1) if f.index==0 else key
        f.next_friend=next_room
        self.assertTrue(f.visit('entry')['complete'])
    def test_roster_count_mismatch_cannot_mark_all_friends_complete(self):
        f=SimulatedFriends([True,True,True]);f.expected_friends=4
        with self.assertRaisesRegex(RuntimeError,'人数'):f.visit('entry')
    def test_repeated_middle_room_is_not_success(self):
        f=SimulatedFriends([False,True,False]);f.next_friend=Mock(return_value=('B',11))
        with self.assertRaises(RuntimeError):f.visit('entry')
    def test_max_visit_limit_cannot_mark_complete(self):
        f=SimulatedFriends([False,True,False])
        with self.assertRaises(RuntimeError):f.visit('entry',max_friends=2)
    @patch('autopilot.dorm_friends.time.sleep')
    def test_failed_switch_never_claims_completed_cycle(self,_):
        f=DormFriends(bridge(),{});f.read_identity=Mock(return_value=('same',10))
        with self.assertRaises(RuntimeError):f.next_friend(('same',10))
    @patch('autopilot.dorm_friends.time.sleep')
    def test_ambiguous_buttons_are_failure_not_already_liked(self,_):
        b=bridge();b.template.return_value=False;b.ocr.return_value=[]
        with self.assertRaises(RuntimeError):DormFriends(b,{}).care()
        b.run.assert_not_called()
    def test_comment_only_skips_like_and_keeps_battery_action(self):
        b=bridge();b.template.return_value=True;b.ocr.side_effect=lambda pattern,*a,**k:[SimpleNamespace(text='留言')] if pattern=='留言' else []
        f=DormFriends(b,{});f.read_identity=Mock(return_value=('A',10))
        f.last_frame=object();f.last_identity=('A',10)
        result=f.care()
        self.assertEqual(result,{'liked':0,'already_liked':1,'batteries':1,'identity':('A',10)})
        self.assertEqual([call.args[0] for call in b.run.call_args_list],['宿舍_偷电'])
    def test_chat_guard_stops_without_any_input(self):
        b=bridge();b.ocr.return_value=[SimpleNamespace(text='请勿输入个人隐私信息')]
        with self.assertRaisesRegex(RuntimeError,'聊天'):DormFriends(b,{}).safe_frame()
        b.click.assert_not_called();b.run.assert_not_called()
    @patch('autopilot.dorm_friends.time.sleep')
    def test_daily_quota_does_not_prevent_liking_friend(self,_):
        b=bridge();b.template.return_value=False
        def ocr(pattern,*args,**kwargs):
            if '友情点数' in pattern:return [SimpleNamespace(text='友情点数：10/10次')]
            if pattern=='留言' and b.run.called:return [SimpleNamespace(text='留言')]
            if '点赞|' in pattern:return [SimpleNamespace(text='点赞')]
            return []
        b.ocr.side_effect=ocr
        f=DormFriends(b,{});f.read_identity=Mock(return_value=('A',10))
        f.last_frame=object();f.last_identity=('A',10);f.identity=Mock(return_value=('A',11))
        self.assertEqual(f.care()['liked'],1)
        b.run.assert_called_once()
    def test_full_roster_is_checked_beyond_ten_friends(self):
        f=SimulatedFriends([True]*18+[False]*68)
        result=f.visit('entry')
        self.assertEqual((result['visited'],result['liked'],result['already_liked']),(86,68,18))
    @patch('autopilot.dorm_friends.time.sleep')
    def test_entry_stops_after_missing_list_without_clicking_again(self,_):
        b=bridge();b.ocr.side_effect=lambda p,*a,**k:[SimpleNamespace(text='好友')] if p=='好友' else []
        with self.assertRaisesRegex(RuntimeError,'好友列表'):DormFriends(b,{}).enter()
        b.click.assert_called_once_with(712,676)
    def test_failed_visit_invalidates_old_success_without_touching_hearts(self):
        b=bridge();b.root=Path(tempfile.gettempdir());b.cfg={'daily_start':'00:05'}
        old=time.time()+3600
        state={'timers':{'dormitory':old},'dormitory':{'friends_until':old,'hearts_until':old}}
        with patch('autopilot.daily_base.task_options',return_value=('entry',{})),patch('autopilot.dorm_friends.DormFriends.visit',side_effect=RuntimeError('switch failed')):
            with self.assertRaises(RuntimeError):DailyBase(b,state,lambda:None).dormitory()
        self.assertNotIn('friends_until',state['dormitory'])
        self.assertNotIn('dormitory',state['timers'])
        self.assertEqual(state['dormitory']['hearts_until'],old)
    def test_verified_cycle_is_required_before_daily_completion(self):
        b=bridge();b.root=Path(tempfile.gettempdir());b.cfg={'daily_start':'00:05'}
        state={'timers':{},'dormitory':{'hearts_until':time.time()+3600}}
        with patch('autopilot.daily_base.task_options',return_value=('entry',{})),patch('autopilot.dorm_friends.DormFriends.visit',return_value={'complete':True,'visited':3}):
            DailyBase(b,state,lambda:None).dormitory()
        self.assertEqual(state['dormitory']['friends_policy'],POLICY)
        self.assertEqual(state['dormitory']['friends_audit']['visited'],3)
        self.assertNotIn('hearts_until',state['dormitory'])
        b.run.assert_not_called()

if __name__=='__main__':unittest.main()
