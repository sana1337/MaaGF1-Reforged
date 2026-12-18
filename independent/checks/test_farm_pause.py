"""Native pause regression tests. No Win32 controller or desktop inputs."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
import numpy as np
from maa.controller import CustomController
from maa.toolkit import Toolkit
from autopilot import manual
from autopilot.runtime import Bridge,Halt
from autopilot.selection import MENU_TASKS,LONG_TASKS

ROOT=Path(__file__).resolve().parents[1]


class Screens(CustomController):
    def connect(self):return True
    def connected(self):return True
    def request_uuid(self):return 'pause-fixture'
    def get_features(self):return 0
    def screencap(self):return self.image


class TestPause(unittest.TestCase):
    def test_menu(self):
        self.assertEqual(tuple(MENU_TASKS),('pool','dormitory','chess','retire'))
        s=manual.Session(ROOT,{'kind':'long','task':'gray','id':'test'},Mock())
        s.phase='running'
        self.assertFalse(s.submit('fusion'))
        self.assertFalse(s.submit('train'))

    def exercise(self,mode,wait=False,action='resume'):
        cfg=json.loads((ROOT/'config/settings.json').read_text('utf-8'))
        temporary=tempfile.TemporaryDirectory(dir=ROOT/'checks')
        self.addCleanup(temporary.cleanup)
        root=Path(temporary.name)
        s=manual.Session(root,{'kind':'long','task':mode,'id':'test'},Mock())
        init=Toolkit.init_option
        with patch.object(Toolkit,'init_option',side_effect=lambda _:init(ROOT/'checks/generated/native-release')):
            b=Bridge(ROOT,cfg,connect=False)
        b.root=root
        c=b.controller=Screens()
        c.image=np.zeros((720,1280,3),dtype='uint8')
        self.assertTrue(c.post_connection().wait().succeeded)
        self.assertTrue(b.tasker.bind(b.resource,c))
        b.monitor_thread=Mock()
        b.monitor_thread.is_alive.return_value=False
        b.game_process=Mock(pid=2)
        b.speed=Mock()
        b.check=Mock()
        s.attach(b)
        target='Node.NextList.Failed' if wait else 'Node.PipelineNode.Succeeded'
        seen=[]
        def event(msg,details,*_):
            if msg=='Node.Action.Succeeded':seen.append(details['name'])
            if msg==target and not s.marker.exists() and not s.status.called:s.pause()
        b.trace.event=event
        def drive():
            if s.phase=='paused':
                if wait:
                    time.sleep(.45)
                    c.image[1:25,1:25]=255
                if action=='change':c.image[:]=255
                if action=='switch':s.switch('advance')
                elif action=='once':s.submit('pool')
                elif action=='stop':s.stop()
                else:s.resume()
            return 55
        after={'post_delay':0,'pre_delay':0}
        if wait:after.update(recognition='ColorMatch',lower=[245,245,245],upper=[255,255,255],
                             count=20,method=4,roi=[0,0,35,35])
        graph={'before':{'post_delay':0,'pre_delay':0,'next':['after'],'timeout':300},'after':after}
        with patch.object(manual,'current',s),patch.object(manual,'input_stamp',side_effect=drive):
            try:
                if action=='resume':
                    b.run('before',graph,mode,timeout=None)
                    self.assertEqual(s.phase,'running')
                    self.assertEqual([v for v in seen if v in graph],['before','after'])
                    self.assertFalse(s.marker.exists())
                    self.assertEqual([call.args[0] for call in s.status.call_args_list],['paused','running'])
                else:
                    with self.assertRaises(Halt):b.run('before',graph,mode,timeout=None)
                    self.assertNotIn('after',seen)
                    self.assertEqual(s.reconnect,action!='stop')
                    self.assertEqual(s.once,'pool' if action=='once' else None)
            finally:b.close()

    def test_same_graph_all_modes(self):
        for mode in LONG_TASKS:
            with self.subTest(mode=mode):self.exercise(mode)

    def test_timeout_is_not_a_failed_farm(self):
        self.exercise('134',True)

    def test_never_dispatch_stale_node(self):
        for action in ['change','once','switch','stop']:
            with self.subTest(action=action):self.exercise('gray',action=action)
