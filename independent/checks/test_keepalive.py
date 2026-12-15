"""All failure injection uses a disposable worker with no game connection."""
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
import psutil
from autopilot.core import atomic_json,load_json
from autopilot.launcher import recovery_blocked,take_request
from autopilot.worker_watch import recover,watch,retry_allowed,retry_marker,stall_reason,restart_bound_game

class KeepaliveTests(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(folder.cleanup)
        self.root=Path(folder.name)
        self.state=self.root/'state'
        self.job=dict(kind='long',task='gray',id='A',status='running',created_at=time.time())
        self.owner=dict(pid=42,job_id='A',safe=True,task='gray',game_pid=55,game_created=200,at=100,stalled=0)
        atomic_json(self.state/'job.json',self.job)
        atomic_json(self.state/'owner.json',self.owner)
        atomic_json(self.state/'request.json',self.job)

    def fault(self):
        b=Mock()
        b.recorder.private=False
        b.progress.task='gray'
        session=Mock(long=True,once=None,phase='running',request=self.job)
        reason='gray 流程失败：入口 !开始打灰，停在 灰域_结算检测'
        marker=retry_marker(b,session,reason)
        self.assertEqual(marker,{'retry_job':'A'})
        atomic_json(self.state/'paused.json',dict(marker,reason=reason,diagnostic='test'))
        atomic_json(self.state/'job.json',dict(self.job,status='failed',reason=reason))
        self.assertFalse(retry_marker(b,session,'游戏窗口失效或最小化，停止输入'))
        session.once='pool'
        self.assertFalse(retry_marker(b,session,reason))

    def test_reported_failure_can_be_received_by_next_worker(self):
        self.fault()
        sent=[]
        self.assertTrue(recover(self.root,'A',42,dispatch_fn=lambda r,j:sent.append(j)))
        req=dict(sent[0],id='B',created_at=time.time())
        self.assertNotIn('restart_game',req)
        atomic_json(self.state/'request.json',req)
        self.assertEqual(take_request(self.root),req)
        self.assertFalse(retry_allowed(self.root,'A',time.time()))
        (self.state/'stop.request').touch()
        with self.assertRaises(RuntimeError):take_request(self.root)

    def test_wrong_marker_and_manual_pause_win(self):
        self.fault()
        atomic_json(self.state/'paused.json',{'manual':'A'})
        self.assertTrue(recovery_blocked(self.root,dict(parent_id='A')))
        self.assertFalse(retry_allowed(self.root,'A',time.time()))
        atomic_json(self.state/'paused.json',{'retry_job':'B'})
        self.assertFalse(retry_allowed(self.root,'A',time.time()))

    def test_second_fault_escalates_only_with_bound_game(self):
        self.fault()
        atomic_json(self.state/'worker-recovery.json',{'attempts':[499]})
        calls=[]
        self.assertTrue(recover(self.root,'A',42,500,lambda r,j:calls.append(j)))
        self.assertEqual(calls[0]['restart_game'],[55,200])
        with patch('psutil.Process') as process:
            process.return_value.create_time.return_value=201
            restart_bound_game(self.root,calls[0])
            process.return_value.terminate.assert_not_called()

    def test_weekly_timeout_defers_only_weekly_and_recovers_gray(self):
        from autopilot.scheduler import Scheduler
        b=Mock(auto_routine='weekly')
        b.progress.task='weekly'
        b.recorder.private=False
        session=Mock(long=True,once=None,phase='running',request=self.job)
        reason='weekly 流程失败：入口 5-4e_部署打捞队，停在 5-4e点击boss'
        marker=retry_marker(b,session,reason)
        atomic_json(self.state/'paused.json',dict(marker,reason=reason,diagnostic='test'))
        atomic_json(self.state/'job.json',dict(self.job,status='failed',reason=reason))
        calls=[]
        self.assertTrue(recover(self.root,'A',42,500,lambda r,j:calls.append(j)))
        self.assertEqual(calls[0]['task'],'gray')
        self.assertEqual(calls[0]['defer_routine'],'weekly')
        self.assertEqual(calls[0]['restart_game'],[55,200])
        s=object.__new__(Scheduler)
        s.state={'defer_check':{'weekly':4100},'timers':{'weekly':10,'pool':350}}
        self.assertEqual(s.routine_due('weekly',500),4100)
        self.assertEqual(s.routine_due('pool',500),350)
        self.assertTrue(stall_reason(dict(self.owner,task='weekly',routine='weekly',stalled=360),'A',42,120))
        self.assertFalse(retry_marker(b,session,'未确认单次采购使用采购币，禁止购买'))

    def test_unknown_daily_failure_does_not_disable_farming(self):
        b=Mock(auto_routine='orders')
        b.progress.task='orders'
        b.recorder.private=False
        session=Mock(long=True,once=None,phase='running',request=self.job)
        self.assertEqual(retry_marker(b,session,'无法确认批量制造数量'),{'retry_job':'A','routine':'orders'})
        for reason in ('游戏失去前台','游戏窗口失效或最小化','倍速联动失败','收到暂停请求'):
            self.assertFalse(retry_marker(b,session,reason))
        self.assertFalse(stall_reason(dict(self.owner,routine='orders',stalled=180),'A',42,120))
        self.assertTrue(stall_reason(dict(self.owner,task='logistics',stalled=180),'A',42,120))

    @patch('autopilot.orders.time.sleep')
    def test_order_slider_readback(self,sleep):
        from autopilot.orders import Orders
        b=Mock()
        order=Orders(b,{},Mock())
        order.quantity=Mock(side_effect=[8,2,8,1,2,8,1,1])
        self.assertEqual(order.set_quantity(2),2)
        b.controller.post_swipe.assert_called_once_with(1030,263,449,263,1500)
        self.assertEqual(order.set_quantity(2),2)
        self.assertIsNone(order.set_quantity(2))

    def test_order_failure_no_commit(self):
        from autopilot.orders import Orders
        b=Mock()
        state={'timers':{}}
        order=Orders(b,state,Mock())
        order.open=Mock()
        order.slots=Mock(return_value=(8,None))
        order.list=Mock(return_value=12)
        order.select=Mock()
        order.set_quantity=Mock(return_value=None)
        with patch('autopilot.orders.plan_settings',return_value={'夜战装备':10}):
            order.service()
        b.click_text.assert_not_called()
        b.home.assert_called_once()
        self.assertNotIn('pending',state['orders'])
        self.assertGreater(state['timers']['orders'],time.time()+3500)

    def test_deadlines_and_scope(self):
        self.assertFalse(stall_reason(self.owner,'A',42,189))
        self.assertTrue(stall_reason(self.owner,'A',42,190))
        self.assertFalse(stall_reason(dict(self.owner,stalled=179),'A',42,110))
        self.assertTrue(stall_reason(dict(self.owner,stalled=180),'A',42,110))
        for attrs in ({'safe':False},{'pid':43},{'job_id':'B'}):
            self.assertFalse(stall_reason(dict(self.owner,**attrs),'A',42,500))

    def test_worker_accepts_deferred_routine_recovery(self):
        import runner
        from autopilot.launcher import current_user
        atomic_json(self.root/'config/session.json',{'game_user':current_user()})
        atomic_json(self.state/'state.json',{'timers':{'weekly':1}})
        self.fault()
        req=dict(self.job,kind='long',id='B',parent_id='A',native_recovery=True,
                 restart_game=[55,200],defer_routine='weekly')
        atomic_json(self.state/'request.json',req)
        with patch('autopilot.launcher.ensure_available'),patch('autopilot.worker_watch.launch'), \
             patch('autopilot.worker_watch.restart_bound_game') as restart, \
             patch('autopilot.manual.controlled') as controlled:
            self.assertEqual(runner.worker(self.root),0)
            restart.assert_called_once()
            controlled.assert_called_once()
        saved=load_json(self.state/'state.json')
        self.assertGreater(saved['defer_check']['weekly'],time.time()+3500)
        self.assertEqual(saved['timers']['weekly'],1)
        self.assertFalse((self.state/'paused.json').exists())

    def test_unverified_purchase_never_repeats(self):
        from autopilot.purchase import Purchase
        from autopilot.core import next_reset
        record={'week':next_reset(time.time(),True),'pending':{'balance_before':526}}
        b=Mock()
        p=Purchase(b,{'purchase':record},Mock())
        p.service({'rows':{'purchase':{'complete':False,'target':1,'current':0}}})
        self.assertIn('pending',record)
        self.assertFalse(b.mock_calls)

    def test_real_hung_child_is_replaced_without_input(self):
        # No real game or application files in this directory.
        app=self.root/'app'
        app.mkdir()
        fake=app/'runner.py'
        fake.write_text('import time;time.sleep(25)',encoding='utf-8')
        child=subprocess.Popen([sys.executable,str(fake),'worker'],cwd=self.root,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            created=psutil.Process(child.pid).create_time()
            atomic_json(self.state/'owner.json',dict(self.owner,pid=child.pid,at=time.time()-100))
            with patch('autopilot.launcher.dispatch') as send:
                watch(self.root,'A',child.pid,created)
                self.assertNotEqual(child.wait(2),0)
                send.assert_called_once()
                self.assertEqual(send.call_args.args[1]['parent_id'],'A')
                self.assertEqual(send.call_args.args[1]['task'],'gray')
            self.assertIn('心跳',load_json(self.state/'worker-recovery.json')['cause'])
        finally:
            if child.poll() is None:child.terminate()
            child.wait(5)
