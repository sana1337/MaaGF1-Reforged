"""Read-only observer for the ordinary MAA panel; never sends input/hotkeys."""
import ctypes
import json
import os
import re
import time
import subprocess
import sys
import uuid
from pathlib import Path
from .core import atomic_json
from .diagnostics import Progress, Recorder

def capture_once(root):
    """Finite wait, screenshots only. Works with MAA's UI open."""
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    from maa.toolkit import Toolkit
    from maa.controller import Win32Controller
    from maa.define import MaaWin32ScreencapMethodEnum, MaaWin32InputMethodEnum
    Toolkit.init_option(root/'state/observer')
    windows=[w for w in Toolkit.find_desktop_windows() if w.window_name=='少女前线' and w.class_name=='UnityWndClass']
    if len(windows)!=1:
        return None
    c=Win32Controller(windows[0].hwnd,MaaWin32ScreencapMethodEnum.PrintWindow,MaaWin32InputMethodEnum.Seize)
    for job in (c.post_connection(),):
        deadline=time.monotonic()+8
        while not job.done and time.monotonic()<deadline:
            time.sleep(.1)
        if not job.done or not job.succeeded:
            return None
    job=c.post_screencap()
    deadline=time.monotonic()+8
    while not job.done and time.monotonic()<deadline:
        time.sleep(.1)
    return job.get() if job.done and job.succeeded else None

def isolated_capture(root):
    # A stuck native capture/destructor must not hang incident collection.
    import numpy as np
    path=root/'state'/('capture-'+uuid.uuid4().hex+'.npy')
    path.parent.mkdir(exist_ok=True)
    try:
        result=subprocess.run([sys.executable,'-X','utf8',str(root/'app/runner.py'),
            'capture','--output',str(path)],cwd=str(root),stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,timeout=20,creationflags=subprocess.CREATE_NO_WINDOW)
        return np.load(path,allow_pickle=False) if result.returncode==0 and path.exists() else None
    except (subprocess.TimeoutExpired,OSError):
        return None
    finally:
        path.unlink(missing_ok=True)

def manual_report(root,cfg):
    p=Progress(cfg['guard'])
    r=Recorder(root,p)
    # Persist the textual evidence before trying to capture the hung application.
    folder=r.save('手动采集现场', {'scheduler_state': __import__('autopilot.core',fromlist=['load_json']).load_json(root/'state/state.json',{})})
    from .diagnostics import png_bytes
    image=isolated_capture(root)
    if image is not None:
        (folder/'现场.png').write_bytes(png_bytes(image))
    else:
        (folder/'截图未取得.txt').write_text('截图进程失败或超过 20 秒，文字现场和日志已保留。',encoding='utf-8')
    print(folder,flush=True)
    return folder
