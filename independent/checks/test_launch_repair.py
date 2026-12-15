import json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from autopilot.core import atomic_json,load_json
from autopilot.launcher import recover_launch_state,dispatch

class LaunchRepairTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.state=self.root/'state'
        self.state.mkdir()

    def test_bad_status_is_archived_and_progress_preserved(self):
        atomic_json(self.state/'state.json',{'daily':7})
        atomic_json(self.state/'speed.json',{'pid':9})
        for name,data in [('job.json',b'\0'*369),('paused.json',b'{'),('owner.json',b'\xff'),
                          ('startup-error.json',b''),('latest-diagnostic.json',b'null')]:
            (self.state/name).write_bytes(data)
        recover_launch_state(self.root)
        recover_launch_state(self.root)
        folder,=list((self.state/'corrupt').iterdir())
        self.assertEqual(len(list(folder.iterdir())),5)
        self.assertEqual((folder/'job.json').read_bytes(),b'\0'*369)
        self.assertFalse((self.state/'job.json').exists())
        self.assertEqual(load_json(self.state/'state.json'),{'daily':7})
        self.assertEqual(load_json(self.state/'speed.json'),{'pid':9})

    def test_bad_progress_fails_closed(self):
        (self.state/'state.json').write_bytes(b'\0')
        with self.assertRaises(json.JSONDecodeError):recover_launch_state(self.root)
        self.assertEqual((self.state/'state.json').read_bytes(),b'\0')

    def test_watch_does_not_bypass_pause(self):
        (self.state/'paused.json').write_bytes(b'\0')
        with patch('autopilot.launcher.ensure_available'),self.assertRaisesRegex(RuntimeError,'暂停'):
            dispatch(self.root,dict(kind='long',task='advance',native_recovery=True))
        self.assertTrue((self.state/'paused.json').exists())

    def test_write_failure_does_not_replace(self):
        p=self.state/'job.json'
        atomic_json(p,{'old':True})
        with patch('autopilot.core.os.fsync',side_effect=OSError),self.assertRaises(OSError):
            atomic_json(p,{'new':True})
        self.assertEqual(load_json(p),{'old':True})
        self.assertFalse(list(self.state.glob('*.tmp')))

from unittest.mock import Mock,call
from autopilot.interrupted import resume_settlement
from autopilot.farm_profiles import prepare_advance

class SettlementTests(unittest.TestCase):
    def test_dialog_before_zoom_and_deploy(self):
        graph=prepare_advance({},False)
        for name in ('ad_retry_reset','ad逃亡_战斗Spot滑动'):
            self.assertEqual(graph[name]['next'][0],'值守_已有作战')
        self.assertEqual(graph['值守_已有作战']['next'],[])
        self.assertEqual(graph['值守_已有作战']['action'],'DoNothing')

    def bridge(self,frames):
        b=Mock()
        b.fail.side_effect=RuntimeError
        b.screen.side_effect=frames
        b.ocr.side_effect=lambda pattern,roi,frame: pattern in frame
        b.template.return_value=False
        return b

    @patch('autopilot.interrupted.time.sleep')
    def test_only_dismiss_confirmed_results(self,_):
        b=self.bridge([['不能同时进行多个作战','确定'],[],['战斗回合','歼灭敌人'],
                       ['GENERAL|RARE|EPOCHAL|SPECIAL|EXTRA|LEGENDARY','枪种'],['获得战利品'],['回合后变化']])
        resume_settlement(b)
        self.assertEqual(b.click.call_args_list,[call(750,495)]+[call(1100,660)]*3)
        b.home.assert_called_once()

    @patch('autopilot.interrupted.time.sleep')
    def test_unknown_sortie_is_left_alone(self,_):
        b=self.bridge([['不能同时进行多个作战','确定']]+[['终止作战','战斗回合']]*24)
        with self.assertRaises(RuntimeError):resume_settlement(b)
        b.click.assert_called_once_with(750,495)
        b.home.assert_not_called()

    def test_changed_prompt(self):
        b=self.bridge([['确定']])
        with self.assertRaises(RuntimeError):resume_settlement(b)
        b.click.assert_not_called()
