"""Build the Windows download from a committed tree, never from local state."""
import argparse
import hashlib
import io
from pathlib import Path
import subprocess
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[2]
URL = 'https://github.com/sana1337/MaaGF1-Reforged'


def git(*args):
    return subprocess.check_output(['git', *args], cwd=ROOT)


def build(revision, output):
    tree = git('rev-parse', '--verify', revision + '^{tree}').decode().strip()
    files = {}
    source = git('archive', '--format=zip', tree, 'assets/resource', 'independent',
                 'LICENSE', 'docs/disclaimer.md')
    with ZipFile(io.BytesIO(source)) as archive:
        for member in sorted(archive.namelist()):
            if member.endswith('/'):
                continue
            path = member.removeprefix('independent/')
            data = archive.read(member)
            if path.startswith(('assets/resource/', 'overrides/')):
                name = path.removeprefix('assets/resource/').removeprefix('overrides/')
                if 'v5_zh_cn_backup/' in name or name.endswith('mfa_layout.json'):
                    continue
                if name.endswith(('.json', '.png', '.onnx', '/keys.txt', '/README.md')):
                    files['resources/' + name] = data
            elif path in ('app/runner.py', 'app/install_dashboard_host.ps1', 'app/start_in_gfl.ps1',
                          'runtime/speed/speedhack_safe.py', 'LICENSE', 'licenses/MaaCommonAssets.txt',
                          'licenses/PaddleOCR.txt'):
                files[path] = data
            elif path.startswith('app/autopilot/') and path.endswith(('.py', '.json')):
                if path not in ('app/autopilot/observer.py', 'app/autopilot/offline_check.py'):
                    files[path] = data
            elif path.startswith(('1-', '2-', '3-', '4-', '5-')) and path.endswith('.cmd'):
                files[path] = data
            elif path in ('defaults/settings.json', 'defaults/logistics.json',
                          'defaults/recipes.json', 'defaults/game.ini'):
                files[path.replace('defaults/', 'config/')] = data
            elif path == 'NOTICE.md':
                notice = data.decode().replace('../LICENSE', 'LICENSE').replace('../docs/', 'licenses/')
                notice = notice.replace('../assets/resource/', 'resources/')
                notice = notice.replace('../', URL + '/blob/main/')
                files[path] = notice.encode()
            else:
                dest = {'defaults/speedog.conf': 'runtime/speed/speedog.conf',
                        'requirements.txt': 'app/requirements.txt',
                        'tools/windows/setup.cmd': '0-首次安装.cmd',
                        'tools/windows/first_run.py': 'app/first_run.py',
                        'docs/disclaimer.md': 'licenses/disclaimer.md'}.get(path)
                if dest:
                    files[dest] = data
    required = {'LICENSE', 'NOTICE.md', 'licenses/MaaCommonAssets.txt', 'licenses/PaddleOCR.txt',
                'app/runner.py', 'app/first_run.py', 'app/requirements.txt', 'app/install_dashboard_host.ps1',
                'app/autopilot/overlay.py', 'app/autopilot/control_window.py', 'app/autopilot/login.py',
                'resources/model/ocr/rec.onnx', 'resources/model/ocr/det.onnx',
                'config/game.ini', 'config/logistics.json', 'config/recipes.json', 'config/settings.json',
                'runtime/speed/speedog.conf', 'runtime/speed/speedhack_safe.py'}
    commands = {'0-首次安装.cmd', '1-单次任务.cmd', '2-1-灰域探查.cmd', '2-2-13-4.cmd',
                '2-3-0元购.cmd', '3-查看状态.cmd', '4-结算后暂停.cmd', '5-立即停止.cmd'}
    actual = {name for name in files if name.endswith('.cmd')}
    if required - files.keys() or actual != commands:
        raise ValueError((required - files.keys(), actual ^ commands))
    output.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(output, 'x') as archive:
        for name, data in sorted(files.items()):
            if name.endswith(('.cmd', '.ps1')):
                data = data.replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
            if name.endswith('.py'):
                compile(data, name, 'exec')
            archive.writestr(ZipInfo('MaaGF1-Reforged/' + name), data, ZIP_DEFLATED, compresslevel=9)
    print(len(files), 'files', output.stat().st_size, 'bytes', hashlib.sha256(output.read_bytes()).hexdigest())


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    parser.add_argument('--revision', default='HEAD')
    args = parser.parse_args()
    build(args.revision, args.output)
