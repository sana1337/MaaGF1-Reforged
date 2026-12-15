"""Offline checks only; does not create a game controller or scheduled task."""
import contextlib
import io
import json
import sys
import time
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.dont_write_bytecode=True
sys.path.insert(0,str(ROOT/'app'))
from autopilot.offline_check import check

check(ROOT)
stream=io.StringIO()
suite=unittest.defaultTestLoader.discover(str(ROOT/'checks'),pattern='test*.py')
with contextlib.redirect_stdout(stream):
    result=unittest.TextTestRunner(stream=stream,verbosity=2).run(suite)
(ROOT/'checks/regression.txt').write_text(stream.getvalue(),encoding='utf-8')
report={'at':time.time(),'tests':result.testsRun,'failures':len(result.failures),'errors':len(result.errors),
        'offline_only':True,'game_started':False,'new_scheduled_tasks_registered':False}
(ROOT/'checks/regression.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
print(json.dumps(report,ensure_ascii=False))
raise SystemExit(0 if result.wasSuccessful() else 1)
