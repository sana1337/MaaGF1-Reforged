"""Build the independent resource tree from the checked-out fork. No game access."""
from pathlib import Path
import getpass
import json
import shutil

ROOT = Path(__file__).resolve().parent


def main():
    base = ROOT.parent / "assets/resource"
    if not (base / "model/ocr/rec.onnx").is_file():
        raise SystemExit("请在完整仓库中准备资源，未找到上游 OCR 模型。")
    target = ROOT / "resources"
    if target.exists():
        raise SystemExit("resources 已存在。更新时请先停止脚本并将该目录改名备份。")
    work = ROOT / "resources.build"
    shutil.copytree(base, work, ignore=shutil.ignore_patterns("mfa_layout.json", "v5_zh_cn_backup"))
    shutil.copytree(ROOT / "overrides", work, dirs_exist_ok=True)
    for folder in ("config", "登录配置", "state", "runtime/speed", "checks"):
        (ROOT / folder).mkdir(parents=True, exist_ok=True)
    for src in (ROOT / "defaults").iterdir():
        if not src.is_file():
            continue
        dest = ROOT / ("runtime/speed" if src.name == "speedog.conf" else "config") / src.name
        if not dest.exists():
            shutil.copyfile(src, dest)
    user = getpass.getuser()
    for filename, data in [
        ("session.json", {"game_user": user, "dashboard_user": user}),
        ("dashboard.json", {"user": user}),
    ]:
        config = ROOT / "config" / filename
        if not config.exists():
            config.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    work.rename(target)
    print("资源准备完成，已保留已有配置。请核对游戏版本、任务与用户设置。")


if __name__ == "__main__":
    main()
