from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from autopilot.live import Trace,follow
from autopilot.core import atomic_json

class LiveTests(unittest.TestCase):
    def test_polling_same_entry_keeps_elapsed_time(self):
        output=StringIO()
        with patch('autopilot.live.time.monotonic',side_effect=[0,0,6,12]),redirect_stdout(output):
            trace=Trace()
            trace.say('等待','再次作战')
            trace.say('等待','再次作战')
            trace.heartbeat()
        self.assertIn('已等待 12 秒',output.getvalue())

    def test_recognition_click_and_redaction(self):
        trace=Trace()
        output=StringIO()
        with redirect_stdout(output):
            for _ in range(3):
                trace.event('Node.NextList.Starting',{'list':[{'name':'134一体_入口'}]})
            trace.event('Node.Recognition.Succeeded',{'name':'134一体_入口','reco_details':{'detail':'private-raw'}})
            trace.event('Node.Action.Succeeded',{'action_details':{'name':'action/LongPress/id','action':'LongPress','detail':{'point':[20,360]}}})
            trace.event('Node.Action.Succeeded',{'action_details':{'name':'login','action':'Click','detail':{'point':[33,333]}}},True)
            trace.event('Node.Action.Succeeded',{'action_details':{'action':'InputText','detail':{'text':'private-raw'}}})
            trace.since-=10
            trace.tick-=10
            trace.heartbeat()
        lines=output.getvalue()
        self.assertEqual(lines.count('[等待] 134一体'),1)
        self.assertIn('[命中] 134一体',lines)
        self.assertIn('[点击] (20, 360)',lines)
        self.assertIn('已等待',lines)
        for secret in ('private-raw','333','login','action/'):self.assertNotIn(secret,lines)

    def test_follows_live_job_only_including_partial_utf8(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as folder:
            root=Path(folder)
            logs=root/'state/logs'
            logs.mkdir(parents=True)
            req={'id':'abcdef12ffff'}
            atomic_json(root/'state/job.json',{**req,'status':'running'})
            (logs/'other-ffffffff.log').write_text('11:22:33 [等待] 旧任务\n',encoding='utf8')
            stream=logs/'this-abcdef12.log'
            first='11:22:33 [点击] 主菜单\n'
            second='11:22:34 [等待] 进入战役\n'.encode()
            stream.write_bytes(b'private\n'+first.encode()+second[:-2])
            process=Mock()
            process.poll.side_effect=[None,0]
            process.wait.return_value=0
            out=StringIO()
            def append(_):
                self.assertIn(first,out.getvalue())
                with stream.open('ab') as f:f.write(second[-2:])
            with patch('autopilot.live.time.sleep',side_effect=append),redirect_stdout(out):
                follow(root,req,process)
            self.assertEqual(out.getvalue().splitlines()[1:],[first.strip(),second.decode().strip()])
