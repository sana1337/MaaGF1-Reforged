"""Exercise the real native lifecycle with an input-less controller only."""
import gc
import json
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch
from maa.controller import CustomController
from maa.tasker import Tasker
from maa.toolkit import Toolkit
from autopilot.runtime import Bridge

ROOT=Path(__file__).resolve().parents[1]

class NoGameController(CustomController):
    def connect(self):return True
    def connected(self):return True
    def request_uuid(self):return 'offline-resource-release'
    def get_features(self):return 0
    def screencap(self):raise AssertionError('No screen access in lifecycle test')

class NativeReleaseTests(unittest.TestCase):
    def test_stopped_bridge_releases_python_callback_and_resource_cycle(self):
        cfg=json.loads((ROOT/'config/settings.json').read_text('utf-8'))
        initial=set(Tasker._sink_holder)
        init=Toolkit.init_option
        with patch.object(Toolkit,'init_option',side_effect=lambda _:init(ROOT/'checks/generated/native-release')):
            bridge=Bridge(ROOT,cfg,connect=False)
        controller=NoGameController()
        self.assertTrue(controller.post_connection().wait().succeeded)
        self.assertTrue(bridge.tasker.bind(bridge.resource,controller))
        reference=weakref.ref(bridge)
        self.assertIsNotNone(bridge.sink_id)
        bridge.close()
        self.assertEqual(set(Tasker._sink_holder),initial)
        bridge.close() # Closing twice must not remove another instance's sink.
        del bridge
        gc.collect()
        self.assertIsNone(reference())

if __name__=='__main__':unittest.main()
