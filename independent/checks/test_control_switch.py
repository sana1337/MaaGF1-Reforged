"""No desktop input. Exercise task handoff and irreversible selection guards."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch,call
import numpy as np
from autopilot import manual,retire
from autopilot.core import atomic_json,load_json
from autopilot.selection import LONG_TASKS
from autopilot.worker_watch import retry_allowed

class Controls(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root=Path(d.name)
        self.path=self.root/'state/request.json'
        self.req={'id':'demo','kind':'long','task':'134'}
        self.s=manual.Session(self.root,self.req,self.status)
        self.b=Mock()
        self.s.attach(self.b)

    def status(self,status,reason=''):
        atomic_json(self.root/'state/job.json',{**self.req,'status':status})

    def test_six_directions_and_watchdog(self):
        for origin in LONG_TASKS:
            for target in LONG_TASKS:
                if origin==target:continue
                s=self.s
                self.req.update(task=origin,native_recovery=True,restart_game=[12,24])
                atomic_json(self.path,self.req)
                self.assertFalse(s.switch(target))
                s.pause()
                self.assertTrue(s.detach(self.b,True))
                def choose(rate):
                    self.assertFalse(s.switch(origin))
                    self.assertFalse(s.switch('retire'))
                    self.assertTrue(s.switch(target))
                    self.assertFalse(s.switch(target))
                    self.assertFalse(s.submit('pool'))
                self.b.speed.select.side_effect=choose
                with patch('autopilot.manual.input_stamp',return_value=5):s.idle()
                self.assertEqual(self.req['task'],origin)
                self.assertTrue(s.commit_switch())
                s.attach(self.b)
                self.assertEqual(self.req['task'],target)
                self.assertEqual(self.b.switch_from,origin)
                self.assertNotIn('restart_game',self.req)
                self.assertEqual(load_json(self.path,{}),self.req)
                self.assertEqual(load_json(self.root/'state/job.json',{})['task'],target)
                self.assertTrue(retry_allowed(self.root,'demo',0))

    def test_stop_or_new_request_wins(self):
        self.s.phase='paused'
        atomic_json(self.path,dict(self.req,id='different'))
        self.assertTrue(self.s.switch('gray'))
        self.s.phase='resuming'
        self.assertFalse(self.s.commit_switch())
        self.assertEqual(load_json(self.path,{})['id'],'different')
        self.s.phase='resuming'
        atomic_json(self.path,self.req)
        self.s.stop()
        self.assertFalse(self.s.commit_switch())
        self.assertEqual(self.req['task'],'134')

    def test_no_switch_if_cancel_not_drained(self):
        self.s.phase='resuming'
        self.s.reconnect=True
        with self.assertRaises(RuntimeError):self.s.detach(self.b,False)
        self.assertFalse(self.s.reconnect)

    def test_fault_at_boundary_keeps_session(self):
        from autopilot.scheduler import Scheduler
        s=self.s
        state={'timers':{},'rates':{},'logistics':[]}
        scheduler=Scheduler.__new__(Scheduler)
        scheduler.state=state
        scheduler.root=self.root
        scheduler.cfg={}
        scheduler.catalog=[]
        scheduler.cleanup_logs=Mock()
        scheduler.single=Mock(side_effect=RuntimeError('blocked'))
        s.submit('retire')
        self.b.close.side_effect=lambda:s.detach(self.b,True)
        called=[]
        def run():
            called.append(self.req['task'])
            if len(called)==1:scheduler.run(fixed_mode='134')
            else:s.attach(self.b)
        def resume(rate):
            self.assertEqual(s.phase,'paused')
            self.assertIsNone(s.once)
            self.assertFalse(retry_allowed(self.root,'demo',0))
            s.resume()
        self.b.speed.select.side_effect=resume
        with patch('autopilot.manual.current',s),patch('autopilot.manual.input_stamp',return_value=1),patch('autopilot.scheduler.Bridge',return_value=self.b):
            s.execute(run)
        self.assertEqual(called,['134','134'])
        scheduler.single.assert_called_once_with('retire')
        self.assertEqual(self.b.interrupted_once,'retire')
        self.b.fail.assert_called_once_with('blocked',raise_error=False)

    def test_failure_from_paused_run_job_keeps_window(self):
        import runner
        s=self.s
        s.original_game=self.b.game_process
        s.phase='resuming'
        s.once='retire'
        self.b.start_agent.side_effect=lambda:s.attach(self.b)
        self.b.close.side_effect=lambda:s.detach(self.b,True)
        self.b.speed.select.side_effect=lambda rate:s.resume()
        scheduler=Mock()
        scheduler.single.side_effect=RuntimeError('preview changed')
        def main():s.attach(self.b)
        with patch('autopilot.manual.current',s),patch('autopilot.manual.input_stamp',return_value=1),patch('autopilot.overlay.launch'),patch('autopilot.startup.enter_home'),patch('autopilot.scheduler.Scheduler',return_value=scheduler),patch('autopilot.runtime.Bridge',return_value=self.b):
            s.execute(main)
        scheduler.single.assert_called_once_with('retire')
        self.assertEqual(self.b.interrupted_once,'retire')
        self.assertEqual(self.req['task'],'134')
        self.b.speed.reset.assert_called_once()

    def test_standalone_without_parent_no_automatic_replay(self):
        self.req.update(kind='once',task='retire')
        s=manual.Session(self.root,self.req,self.status)
        s.attach(self.b)
        s.handle_failure(self.b,ValueError('no confirm'))
        self.assertTrue(s.detach(self.b,True))
        s.phase='paused'
        s.resume()
        self.assertFalse(s.resume_requested.is_set())
        self.assertTrue(s.switch('advance'))

    def test_rejoin_exits_only_by_cancel(self):
        from autopilot.startup import _enter_home
        b=self.b
        b.state={}
        b.manual_rejoin=True
        b.interrupted_once='retire'
        b.screen.side_effect=['warning','list','preview','home']
        b.template.side_effect=lambda key,f:f=='home'
        pages={'warning':['存在高星级的稀有单位','^取消$'],
               'list':['工厂','排序方式'],'preview':['工厂','回收预览','^取消$']}
        b.ocr.side_effect=lambda text,roi,f:text in pages[f]
        with patch('autopilot.login.layout',return_value=None):
            _enter_home(b)
        self.assertEqual(b.click.call_args_list,[call(552,622),call(105,51),call(1135,521)])
        b.home.assert_called_once()

    def test_target_cleans_old_battle_only_on_explicit_switch(self):
        from autopilot.startup import _enter_home
        b=self.b
        b.manual_rejoin=True
        b.interrupted_once=None
        b.template.return_value=False
        b.ocr.side_effect=lambda text,*args:text in ('^终止作战$','结束回合|执行')
        with patch('autopilot.login.layout',return_value=None),patch('autopilot.interrupted.finish_battle') as battle,patch('autopilot.interrupted.collect_result') as collect:
            for mode in ('134','advance'):
                b.state={'farm_in_progress':mode}
                b.switch_from=mode
                _enter_home(b)
            battle.assert_called_once_with(b)
            collect.assert_called_once_with(b,advance=True)

def image():
    return np.zeros((720,1280,3),np.uint8)

def grid(*stars):
    im=image()
    for col,n in enumerate(stars):
        x,y=31+175*col,116
        im[y:y+33,x:x+66]={2:(255,255,255),3:(230,214,30),4:(80,216,120)}.get(n,(0,170,255))
        for i in range(n):
            right=x+153-i*14
            im[y+3:y+11,right-11:right-4]=(0,188,255)
    return im

def detail(stars,warning=False):
    im=image()
    for i,n in enumerate(stars):
        x,y=(272 if warning else 241)+190*(i%4),(299 if warning else 161)+120*(i//4)
        im[y+50:y+73,x+5:x+141]=(0,188,255)
        for j in range(n):
            right=x+173-j*16
            im[y+4:y+12,right-12:right-5]=255
    return im

class Retire(unittest.TestCase):
    def setUp(self):
        self.b=Mock()
        self.b.ocr.return_value=True
        self.b.fail.side_effect=RuntimeError('blocked')
        def wait(b,test,message,*args):
            frame=b.screen()
            if not test(frame):b.fail(message)
            return frame
        p=patch.object(retire,'wait_for',side_effect=wait)
        p.start()
        self.addCleanup(p.stop)

    def test_smart_then_individual(self):
        for cards,expected,clicks in [
            ((2,3,4),(2,None),[(1185,650)]),
            ((3,4,3),(3,2),[(109,256),(459,256)]),
            ((4,5,4),(4,2),[(109,256),(459,256)])]:
            im=grid(*cards)
            self.b.screen.return_value=im
            self.b.click.reset_mock()
            self.assertEqual(retire.select_batch(self.b,im),expected)
            self.assertEqual(self.b.click.call_args_list,[call(*pt) for pt in clicks]+[call(1188,654)])

    def test_locked_and_five_star_skipped(self):
        im=grid(4,5,6)
        im[294:327,41:67]=(0,188,255)
        self.assertIsNone(retire.select_batch(self.b,im))
        self.b.click.assert_not_called()

    def test_all_eligible_batches(self):
        for n,k in [(2,16),(3,8),(4,8)]:
            im=detail([n]*k)
            warn=detail([n]*k,True)
            self.b.screen.side_effect=[im,im]+([warn,warn] if n>2 else [])+[image()]
            self.b.click.reset_mock()
            with patch.object(retire,'ready',return_value=True):
                retire.confirm_batch(self.b,n,None if n==2 else k)
            self.assertEqual(self.b.click.call_count,1 if n==2 else 2)

    def test_bad_preview_never_recycles(self):
        for n,k,seen in [(2,None,[2,3]),(3,1,[4]),(4,2,[4]),(4,1,[5]),(4,1,[4,5])]:
            self.b.screen.return_value=detail(seen)
            with self.assertRaises(RuntimeError):retire.confirm_batch(self.b,n,k)
        self.b.click.assert_not_called()

    def test_warning_must_match_twice(self):
        im=detail([4])
        warn=detail([4],True)
        self.b.screen.side_effect=[im,im,warn,detail([5],True)]
        with self.assertRaises(RuntimeError):retire.confirm_batch(self.b,4,1)
        self.b.click.assert_called_once_with(1148,604)
