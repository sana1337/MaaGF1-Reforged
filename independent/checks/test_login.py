"""Cold-start replays use fake frames and never open a game or real credentials."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch, Mock
import numpy as np
import runner
from autopilot import login, startup
from autopilot.diagnostics import Recorder
from autopilot.runtime import Halt

ROOT=Path(__file__).resolve().parents[1]


class Replay:
    def __init__(self, root, pages):
        self.root=root
        self.pages=list(pages)
        self.current=self.pages.pop(0)
        self.progress=Mock()
        self.recorder=Recorder(root,self.progress)
        self.recorder.private=True
        self.clicks=[]
        self.fields={260:'prefilled',340:''}
        self.checked=False
        self.submissions=0
        self.closed=False
        self.home_verified=False
        self.focus=None
        self.selected=False
        self.blink=False
        self.pastes=0

    def start_agent(self):pass
    def check(self):pass
    def close(self):self.closed=True
    def fail(self,why,raise_error=True):
        if raise_error:raise Halt(why)
    def screen(self):
        im=np.zeros((720,1280,3),dtype=np.uint8)
        if self.current=='recent':
            im[250:338,346:932]=246
            im[398:458,346:932]=(36,55,217)
        elif self.current=='form':
            for y,value in self.fields.items():
                im[y-30:y+30,346:932]=246
                if self.focus==y and self.selected:
                    im[y-13:y+13,420:420+len(value)*8]=(244,210,170)
                im[y-6:y+6,420:420+len(value)*8]=30
                if y==340:
                    im[y-6:y+6,426:420+len(value)*8:8]=246
                if self.focus==340 and y==340 and not self.selected:
                    self.blink=not self.blink
                    if self.blink:
                        x=420+len(value)*8
                        im[y-12:y+12,x:x+2]=45
            im[440:500,346:932]=(36,55,217)
            if self.checked:im[395:418,350:374]=(36,55,217)
        self.recorder.frame(im)
        return im

    def click(self,x,y):
        self.selected=False
        self.clicks.append((x,y))
        if y in (600,428,470):
            if y==470:self.submissions+=1
            self.current=self.pages.pop(0)
        elif y==407:self.checked=not self.checked
        elif y in self.fields:self.focus=y
        else:raise AssertionError('unexpected action')

    def template(self,name,frame):
        return (self.current,name) in [('home','日训_返回基地'),('start','重启初始化_点击游戏开始位置')]
    def ocr(self,pattern,roi,image):
        if self.current in ('form','recent') and roi[1]<390:
            raise AssertionError('input fields must not be OCRed')
        return self.current in ('recent','form') or (self.current=='splash' and pattern=='点击屏幕开始')
    def run(self,entry,overrides,kind,timeout):
        assert self.current=='start' and entry=='重启初始化_点击游戏开始位置'
        self.current=self.pages.pop(0)
    def home(self):
        assert self.current=='home'
        self.home_verified=True


class LoginTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory(dir=ROOT/'checks')
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        (self.root/'登录配置').mkdir()
        (self.root/'config').mkdir()
        (self.root/'config/recipes.json').write_bytes((ROOT/'config/recipes.json').read_bytes())
        self.file=self.root/'登录配置/账号密码.txt'
        self.file.write_text('账号=dummy@example.invalid\n密码=Fake=# fixture!\n',encoding='utf-8-sig')
        self.clock=0

    def sleep(self,seconds):
        self.clock+=seconds

    def simulate(self,b):
        wd=Mock()
        wd.process_pids.return_value=[]
        wd.find_window.side_effect=[None,100,100,100]
        def send(target,value):
            target.pastes+=1
            if target.selected:target.fields[target.focus]=''
            target.fields[target.focus]+=value
            target.selected=False
        with patch('autopilot.startup.time.sleep',self.sleep), \
             patch('autopilot.startup.time.monotonic',lambda:self.clock), \
             patch('autopilot.gameboot.load_game_config',wd.load_game_config), \
             patch('autopilot.gameboot.find_window',wd.find_window), \
             patch('autopilot.gameboot.process_pids',wd.process_pids), \
             patch('autopilot.gameboot.start_game',wd.start_game), \
             patch('autopilot.runtime.Bridge',return_value=b), \
             patch('autopilot.scheduler.Scheduler'),patch('autopilot.overlay.launch'), \
             patch('autopilot.login._paste',send), \
             patch('maa.tasker.Tasker.set_save_on_error'),patch('maa.tasker.Tasker.set_save_draw'):
            (self.root/'config/settings.json').write_text('{}')
            runner.run_job(self.root,{'kind':'once','task':'login'})
        wd.start_game.assert_called_once()
        self.assertTrue(b.closed and b.home_verified)
        self.assertFalse(b.recorder.private)
        self.assertFalse((self.root/'state/recent-frame.png').exists())

    def test_cold_cached_does_not_read_credentials(self):
        for pages in (['splash','start','home'],['splash','recent','start','home']):
            b=Replay(self.root,pages)
            with patch('autopilot.login.credentials',side_effect=AssertionError):
                self.simulate(b)
            self.assertEqual(b.submissions,0)

    def test_cold_expired_keep_game_account_and_only_one_submit(self):
        b=Replay(self.root,['splash','recent','form','start','home'])
        self.simulate(b)
        self.assertEqual(b.clicks,[(640,600),(640,428),(362,407),(620,340),(640,470)])
        self.assertEqual(b.fields,{260:'prefilled',340:'Fake=# fixture!'})
        self.assertEqual(b.submissions,1)
        self.assertEqual(b.pastes,1)

    def test_already_checked_direct_form(self):
        b=Replay(self.root,['form','home'])
        b.checked=True
        self.simulate(b)
        self.assertNotIn((362,407),b.clicks)

    def test_recent_delayed_then_second_splash_after_password(self):
        b=Replay(self.root,['splash','recent','recent','form','splash','start','home'])
        self.simulate(b)
        self.assertEqual(b.clicks.count((640,428)),2)
        self.assertEqual(b.clicks.count((640,600)),2)
        self.assertEqual((b.pastes,b.submissions),(1,1))

    def test_password_only_file_and_initially_selected_account(self):
        self.file.write_text('密码=DummyOnly',encoding='utf8')
        b=Replay(self.root,['form','home'])
        b.focus=260
        b.selected=True
        b.checked=True
        self.simulate(b)
        self.assertEqual(b.fields,{260:'prefilled',340:'DummyOnly'})
        self.assertEqual(b.clicks,[(620,340),(640,470)])

    def test_no_saved_account_refuses_to_type(self):
        b=Replay(self.root,['form','home'])
        b.fields[260]=''
        with self.assertRaisesRegex(Halt,'预填'):self.simulate(b)
        self.assertEqual(b.clicks,[])
        self.assertEqual(b.fields[340],'')

    def test_wrong_focus_blocks_password(self):
        b=Replay(self.root,['form','home'])
        b.focus=260
        click=b.click
        b.click=lambda x,y:None if y==340 else click(x,y)
        with self.assertRaisesRegex(Halt,'密码框光标'):self.simulate(b)
        self.assertEqual(b.pastes,0)
        self.assertEqual(b.submissions,0)
        self.assertTrue(b.recorder.private)
        self.assertEqual(b.fields[260],'prefilled')
        self.assertNotIn('Fake',str(b.fields))

    def test_bad_password_stops_without_repeat_or_logging(self):
        b=Replay(self.root,['form','form'])
        with self.assertRaisesRegex(Halt,'不会重复提交') as exc:self.simulate(b)
        self.assertEqual(b.submissions,1)
        self.assertNotIn('Fake',str(exc.exception))
        self.assertTrue(b.recorder.private)
        self.assertFalse((self.root/'state/recent-frame.png').exists())

    def test_empty_or_invalid_config_never_submits(self):
        for data in ('账号=\n密码=','账号=test\n密码=','账号=A\n账号=B\n密码=secret'):
            self.file.write_text(data,encoding='utf8')
            b=Replay(self.root,['form'])
            with self.assertRaises(Halt):self.simulate(b)
            self.assertEqual(b.clicks,[])

    def test_stop_preempts_all_fields(self):
        (self.root/'state').mkdir()
        (self.root/'state/stop.request').touch()
        b=Replay(self.root,['form'])
        with self.assertRaises(login.LoginError):login.login(b,'form')
        self.assertFalse(b.clicks)

    def test_incomplete_selection_must_not_replace(self):
        b=Replay(self.root,['form'])
        b.focus=260
        b.selected=True
        image=b.screen()
        self.assertTrue(login._selected(image,260))
        image[247:273,456:492]=30
        self.assertFalse(login._selected(image,260))
        self.assertFalse(login._selected(image,340))

    def test_no_append_to_old_password(self):
        b=Replay(self.root,['form','home'])
        b.fields[340]='old'
        with self.assertRaisesRegex(Halt,'已有内容'):self.simulate(b)
        self.assertEqual((b.pastes,b.submissions),(0,0))

    def test_mask_count_requires_exact_match(self):
        b=Replay(self.root,['form'])
        for contents,expected in (('','empty'),('vv','short'),('vvv','matched'),('vvvv','extra')):
            b.fields[340]=contents
            self.assertEqual(login._mask_state(b.screen(),'abc'),expected)

    def test_shortcut_only_contains_ctrl_v(self):
        from contextlib import nullcontext
        import win32api,win32con as vk
        b=Mock()
        events=[]
        def record(code,scan,flags,extra):
            events.append((code,flags))
        with patch('autopilot.login._foreground'),patch('autopilot.login.time.sleep'), \
             patch.object(win32api,'keybd_event',side_effect=record), \
             patch.object(win32api,'GetAsyncKeyState',side_effect=lambda k:0x8000 if events and k==17 else 0), \
             patch('autopilot.login_clipboard.temporary_text',return_value=nullcontext()) as ctx:
            login._paste(b,'dummy-only')
        ctx.assert_called_once_with('dummy-only')
        self.assertEqual(events,[(17,0),(86,0),(86,vk.KEYEVENTF_KEYUP),(17,vk.KEYEVENTF_KEYUP)])
        b.tasker.post_action.assert_not_called()

    def test_never_send_v_if_ctrl_did_not_register_or_focus_lost(self):
        import win32api,win32con as vk
        for after in (None,login.LoginError('lost focus')):
            with patch('autopilot.login._foreground',side_effect=[None,after]), \
                 patch('autopilot.login.time.sleep'),patch.object(win32api,'keybd_event') as key, \
                 patch.object(win32api,'GetAsyncKeyState',return_value=0):
                with self.assertRaises(login.LoginError):
                    login._ctrl_v(Mock())
                self.assertEqual([(c.args[0],c.args[2]) for c in key.call_args_list],
                                 [(17,0),(17,vk.KEYEVENTF_KEYUP)])

    def test_clipboard_cleanup_even_after_failed_shortcut(self):
        from autopilot import login_clipboard as clip
        with patch.object(clip,'cb') as cb,patch.object(clip,'win32gui') as gui:
            gui.CreateWindowEx.return_value=22
            cb.GetClipboardOwner.return_value=22
            cb.IsClipboardFormatAvailable.side_effect=lambda fmt:fmt==cb.CF_UNICODETEXT
            cb.GetClipboardData.return_value='prior'
            with self.assertRaises(TimeoutError):
                with clip.temporary_text('dummy-only'):
                    raise TimeoutError()
            self.assertEqual([c.args[0] for c in cb.SetClipboardText.call_args_list],['dummy-only','prior'])
            self.assertEqual(cb.SetClipboardData.call_count,6)
            self.assertEqual(cb.CloseClipboard.call_count,2)
            gui.DestroyWindow.assert_called_once_with(22)

    def test_clipboard_concurrent_copy_is_preserved(self):
        from autopilot import login_clipboard as clip
        with patch.object(clip,'cb') as cb,patch.object(clip,'win32gui') as gui:
            gui.CreateWindowEx.return_value=22
            cb.GetClipboardOwner.side_effect=[22,44]
            cb.IsClipboardFormatAvailable.return_value=False
            with patch.object(clip,'_format_count',return_value=0):
                with clip.temporary_text('dummy-only'):pass
            cb.EmptyClipboard.assert_called_once()

    def test_blue_selection_is_still_the_same_form(self):
        image=Replay(self.root,['form']).screen()
        image[248:272,420:730]=[235,195,155]
        self.assertEqual(login.layout(image),'form')
        image[440:500,346:932]=0
        self.assertIsNone(login.layout(image))

    def test_waiter_ignores_old_completion_and_reports_current_failure(self):
        jobs=[dict(id='old',status='completed'),dict(id='new',status='running',stage='等待窗口'),
              dict(id='new',status='failed',reason='未找到表单')]
        import dev_cli
        with patch('dev_cli.load_json',side_effect=jobs),patch('dev_cli.time.sleep'),patch('builtins.print') as out:
            self.assertEqual(dev_cli.wait_for_login(self.root,'new'),1)
            self.assertIn('未找到表单',str(out.call_args))
            self.assertIn('等待窗口',str(out.call_args_list))

    def test_conflict_scan_ignores_unrelated_services_but_blocks_old_worker(self):
        from autopilot.launcher import ensure_available
        (self.root/'state').mkdir()
        innocent=Mock(pid=90,info={'name':'unrelated.exe'})
        worker=Mock(pid=91,info={'name':'pythonw.exe'})
        worker.username.return_value='MACHINE\\GFL'
        worker.cmdline.return_value=['pythonw.exe','watchdog.py']
        with patch('win32ts.WTSEnumerateProcesses',return_value=[]),patch('psutil.Process',return_value=worker), \
             patch('psutil.process_iter',return_value=[innocent,worker]),patch('autopilot.launcher.game_user',return_value='GFL'):
            with self.assertRaisesRegex(RuntimeError,'旧看门狗'):
                ensure_available(self.root)
        innocent.cmdline.assert_not_called()
        innocent.username.assert_not_called()

    def test_fast_scan_checks_owner_without_name_resolution(self):
        import os
        from autopilot.launcher import candidates
        snapshot=[(6,os.getpid(),'python.exe','mine'),(1,80,'python.exe','other'),
                  (6,81,'pythonw.exe','mine'),(6,82,'unrelated.exe','mine')]
        with patch('win32ts.WTSEnumerateProcesses',return_value=snapshot), \
             patch('autopilot.launcher.current_user',return_value='gfl'):
            self.assertEqual(list(candidates('gfl')),[(81,'pythonw.exe',True)])
