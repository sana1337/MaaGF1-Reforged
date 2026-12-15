"""Exercise metadata reads only. No connection to the live game."""
import importlib.util
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import psutil
from autopilot.speed import Speed
from autopilot.worker_watch import retry_marker
from autopilot.interrupted import advance_predeploy


class IdentityTests(unittest.TestCase):
    def test_name_scan_replaces_shared_info(self):
        path = Path(__file__).resolve().parents[1]/'runtime/speed/speedhack_safe.py'
        spec = importlib.util.spec_from_file_location('speed_identity_fixture', path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {spec.name:module}):
            spec.loader.exec_module(module)
            process = psutil.Process()
            target = SimpleNamespace(process_name=process.name())

            def overlapping_scan(attrs=None):
                # Reproduce the exact interleaving without thread timing.
                if attrs is not None:
                    process.info = process.as_dict(attrs=attrs)
                process.info = process.as_dict(attrs=['name'])
                yield process
            with patch.object(psutil,'process_iter',overlapping_scan):
                found = module.GameSpeedController.find_process_identities(target)
            self.assertEqual(found, [(process.pid,process.create_time())])

    def test_pid_reuse_and_process_exit_block_speed(self):
        speed = Speed.__new__(Speed)
        speed.lock = threading.RLock()
        speed.pid, speed.created = 321, 456
        speed.b, speed.controller = Mock(), Mock()
        for identity, alive in [((321,457),True),((321,456),False),((322,456),True),(None,True)]:
            speed.controller.find_process_identity.return_value = identity
            speed.b.game_process.is_running.return_value = alive
            with self.assertRaises(RuntimeError):
                speed.check()
            with self.assertRaises(RuntimeError):
                speed._write(7,'test')
        speed.controller.apply_speed.assert_not_called()
        speed.controller.self_check.assert_not_called()

    def test_pid_lookup_failure_is_not_a_speed_conflict(self):
        b=Mock(auto_routine=None)
        b.progress.task='advance'
        b.recorder.private=False
        s=SimpleNamespace(long=True,once=None,phase='running',request={'id':'A'})
        reason="倍速联动失败：'pid'"
        self.assertEqual(retry_marker(b,s,reason),{'retry_job':'A'})
        self.assertFalse(retry_marker(b,s,'倍速联动失败：游戏进程发生变化'))
        self.assertFalse(retry_marker(b,s,'倍速联动失败：设置倍速失败'))
        b.recorder.private=True
        self.assertFalse(retry_marker(b,s,reason))
        b.recorder.private=False
        s.once='pool'
        self.assertFalse(retry_marker(b,s,reason))
        s.once=None
        s.phase='paused'
        self.assertFalse(retry_marker(b,s,reason))

    def test_only_empty_advance_deployment_is_recoverable(self):
        import re
        b=Mock(state={'farm_in_progress':'advance'})
        b.ocr.side_effect=lambda pattern,roi,frame:any(re.search(pattern,x) for x in frame)
        frame=['任务选择','00','开始作战','点击指挥部进行部署']
        self.assertTrue(advance_predeploy(b,frame))
        for missing in frame:
            self.assertFalse(advance_predeploy(b,[v for v in frame if v!=missing]))
        b.state['farm_resume_until']=1
        self.assertFalse(advance_predeploy(b,frame))
        b.state={'farm_in_progress':'134'}
        self.assertFalse(advance_predeploy(b,frame))
        b.click.assert_not_called()
