"""Bound generated logs within this bundle. Never traverse another package."""
import re
import time
from pathlib import Path
from .core import atomic_json,load_json

ROOT=Path(__file__).resolve().parents[2]

def owned(path,root):
    return path.resolve().is_relative_to(root.resolve()) and not path.is_symlink()

def candidates(root,now=None):
    now=time.time() if now is None else now
    base=root/'state'
    if not (root/'config/settings.json').is_file():raise ValueError('值守目录校验失败')
    groups=[(base/'logs',r'\d{8}-\d{6}-[a-f0-9]{8}\.log',7,15,30,1)]
    for folder in (base/'debug',base/'debug/debug',base/'observer/debug'):
        groups += [(folder,r'maafw\.bak\..*\.log',3,3,100,0),
                   (folder/'on_error',r'.*\.(png|jpg|jpeg)',3,30,60,3)]
    result=[]
    for folder,pattern,days,count,mib,minimum in groups:
        if not folder.exists() or not owned(folder,base):continue
        files=sorted([p for p in folder.iterdir() if p.is_file() and owned(p,base) and re.fullmatch(pattern,p.name)],
            key=lambda p:p.stat().st_mtime,reverse=True)
        total=0
        for i,p in enumerate(files):
            stat=p.stat();total+=stat.st_size
            if i>=minimum and (i>=count or now-stat.st_mtime>days*86400 or total>mib*1024**2):result.append(p)
    return result

def run(apply=False,root=ROOT,now=None):
    now=time.time() if now is None else now
    removed=[];skipped=[]
    for path in candidates(root,now):
        try:
            if apply:path.unlink()
            removed.append(str(path.relative_to(root)))
        except OSError:skipped.append(str(path.relative_to(root)))
    base=root/'state/diagnostics'
    latest=load_json(root/'state/latest-diagnostic.json',{}).get('path')
    if base.exists() and owned(base,root):
        folders=sorted([p for p in base.iterdir() if p.is_dir() and owned(p,base)
            and re.fullmatch(r'\d{8}-\d{6}-\d{6}',p.name) and (p/'report.json').is_file()],reverse=True)
        total=0
        for i,p in enumerate(folders):
            files=list(p.iterdir())
            if any(not f.is_file() or not owned(f,base) for f in files):continue
            total+=sum(f.stat().st_size for f in files)
            if i<3 or str(p)==latest:continue
            if i>=20 or now-p.stat().st_mtime>7*86400 or total>300*1024**2:
                try:
                    if apply:
                        for f in files:f.unlink()
                        p.rmdir()
                    removed.append(str(p.relative_to(root)))
                except OSError:skipped.append(str(p.relative_to(root)))
    report={'at':now,'apply':apply,'removed':removed,'skipped':skipped}
    atomic_json(root/'state/log-cleanup.json',report)
    return report
