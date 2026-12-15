"""Initialize the local Windows user names without launching the game."""
import getpass
import json
from pathlib import Path

import tkinter
import win32api
from maa.toolkit import Toolkit

root = Path(__file__).resolve().parents[1]
for name in ('state', '登录配置'):
    (root / name).mkdir(exist_ok=True)
user = getpass.getuser()
for name, fields in [('session.json', {'game_user': user, 'dashboard_user': user}),
                     ('dashboard.json', {'user': user})]:
    path = root / 'config' / name
    if not path.exists():
        with path.open('x', encoding='utf8') as fp:
            json.dump(fields, fp, ensure_ascii=False, indent=2)
