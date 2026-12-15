"""Commands for source checkouts only. Not shipped in the Windows release."""
import os
import time
from pathlib import Path
from autopilot.core import load_json

DEV_COMMANDS = ('capture','diagnose','open-diagnostics','check','login-check')
LOGIN_LABEL = '仅验证登录（到主菜单即停止）'


def wait_for_login(root, job_id):
    start=time.monotonic()
    previous=None
    last_print=-10
    while True:
        elapsed=int(time.monotonic()-start)
        job=load_json(root/'state/job.json',{})
        if job.get('id')==job_id:
            status=job.get('status')
            if status=='completed':
                print('登录验证成功，已到达主菜单。脚本已退出。',flush=True)
                return 0
            if status=='failed':
                print('登录验证停止：'+(job.get('reason') or '请查看运行日志'),flush=True)
                return 1
            stage=job.get('stage') or 'GFL 已接收，正在初始化'
        else:
            stage='等待 GFL 接收启动请求'
            if elapsed>=180 or previous not in (None,stage):
                print('本次请求未被接收或已被替换，请查看运行状态。',flush=True)
                return 1
        if stage!=previous or elapsed-last_print>=10:
            print(f'[{elapsed} 秒] {stage}',flush=True)
            previous=stage
            last_print=elapsed
        if elapsed>=600:
            print('等待验证结果超时，请查看运行状态，勿重复启动。',flush=True)
            return 1
        time.sleep(.5)


def run(ROOT,args):
    if args.command=='login-check':
        from autopilot.launcher import dispatch
        print('正在检查已有值守实例并提交登录验证，请勿重复打开。',flush=True)
        started=time.monotonic()
        job_id=dispatch(ROOT,{'kind':'once','task':'login'})
        print(f'启动检查及提交耗时 {time.monotonic()-started:.1f} 秒。',flush=True)
        return wait_for_login(ROOT,job_id)
    if args.command=='capture':
        if not args.output:raise ValueError('缺少诊断截图路径')
        path=Path(args.output).resolve()
        if path.parent!=(ROOT/'state').resolve() or path.suffix!='.npy':raise ValueError('无效的诊断截图路径')
        from autopilot.observer import capture_once
        import numpy as np
        image=capture_once(ROOT)
        if image is None:return 1
        np.save(path,image,allow_pickle=False);return 0
    if args.command=='diagnose':
        from autopilot.observer import manual_report
        manual_report(ROOT,load_json(ROOT/'config/settings.json'));return 0
    if args.command=='open-diagnostics':
        folder=ROOT/'state';folder.mkdir(exist_ok=True);os.startfile(folder);return 0
    if args.command=='check':
        from autopilot.offline_check import check
        check(ROOT);return 0
