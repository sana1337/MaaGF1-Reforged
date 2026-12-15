"""Game launch helpers retained from the tested bundle; no old GUI/watchdog loop."""

from __future__ import annotations

import psutil

_EPIC_ENTRIES_CACHE: list[dict] | None = None

import argparse

import configparser

import ctypes

import json

from collections import deque

import logging

import os

import re

import subprocess

import sys

import time

from ctypes import wintypes

from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[2]

DEFAULT_GAME_PROCESS = "GrilsFrontLine.exe"

DEFAULT_GAME_ARCH = "x64"

DEFAULT_WINDOW_TITLE = "少女前线"

DEFAULT_STEAM_URI = "steam://rungameid/3347970"

DEFAULT_EPIC_PROCESS = "GirlsFrontLine.exe"

EPIC_LAUNCHER_MANIFEST = (
    Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData"))
    / "Epic"
    / "UnrealEngineLauncher"
    / "LauncherInstalled.dat"
)

_GAME_EXE_SKIP = (
    "unins",
    "vcredist",
    "vc_redist",
    "dxsetup",
    "dxwebsetup",
    "ue4prereq",
    "ue4ss",
    "crashreport",
    "crashhandler",
    "dumpanalyzer",
    "browser",
    "cef",
    "proxyweb",
    "epic",
    "launcher",
    "setup",
    "redist",
    "helper",
)

_GAME_EXE_SKIP_DIRS = (
    ".egstore",
    "engine",
    "_commonredist",
    "directx",
    "redist",
    "tools",
    "crashreport",
)

CONFIG_PATH = SCRIPT_DIR / "config/game.ini"

def load_config() -> configparser.RawConfigParser:
    """读取 config/game.ini，禁用 % 插值以免节点名里的特殊字符报错。"""
    parser = configparser.RawConfigParser()
    try:
        parser.read(CONFIG_PATH, encoding="utf-8-sig")
    except (configparser.Error, OSError) as exc:
        logging.warning("读取配置文件失败: %s (%s)", CONFIG_PATH, exc)
    return parser

def _config_get(parser, section: str, option: str, default: str = "") -> str:
    try:
        return parser.get(section, option).strip()
    except (configparser.Error, KeyError):
        return default

def resolve_config_path(value: str) -> Path:
    """把配置里的相对路径按 config/game.ini 所在目录解析成绝对路径。"""
    value = value.strip().strip("'\"")
    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if not path.is_absolute():
        path = CONFIG_PATH.parent / path
    return path.resolve()

class GameConfig:
    """当前要用的游戏版本参数（config/game.ini 的 [Game] 段）。"""

    def __init__(self) -> None:
        self.version = "steam"
        self.process_name = DEFAULT_GAME_PROCESS
        self.arch = DEFAULT_GAME_ARCH
        self.window_title = DEFAULT_WINDOW_TITLE
        self.launch = DEFAULT_STEAM_URI
        # 主启动方式没拉起游戏时用的备用方式（Epic 版会退到 Epic 协议）
        self.launch_fallback = ""
        self.exe_path: Path | None = None
        self.install_dir: Path | None = None

def epic_launcher_entries() -> list[dict]:
    """读 Epic 启动器的 LauncherInstalled.dat，返回已安装条目。"""
    global _EPIC_ENTRIES_CACHE
    if _EPIC_ENTRIES_CACHE is not None:
        return _EPIC_ENTRIES_CACHE

    entries: list[dict] = []
    try:
        if EPIC_LAUNCHER_MANIFEST.is_file():
            data = json.loads(
                EPIC_LAUNCHER_MANIFEST.read_text(encoding="utf-8-sig", errors="ignore")
            )
            for item in data.get("InstallationList") or []:
                if isinstance(item, dict) and item.get("InstallLocation"):
                    entries.append(item)
    except (OSError, ValueError) as exc:
        logging.warning("读取 Epic 启动器清单失败: %s", exc)

    _EPIC_ENTRIES_CACHE = entries
    return entries

def guess_epic_install(process_name: str) -> tuple[Path | None, str]:
    """从 Epic 清单里猜这款游戏的安装目录，顺便返回 AppName（用于协议启动）。"""
    entries = epic_launcher_entries()
    if not entries:
        return None, ""

    # 1) 目录里已经有对应进程名的 exe
    for item in entries:
        location = Path(str(item["InstallLocation"]))
        if process_name and (location / process_name).is_file():
            return location, str(item.get("AppName") or "")

    # 2) 路径里带 girls / frontline 关键字
    for item in entries:
        location = Path(str(item["InstallLocation"]))
        text = str(location).lower()
        if "frontline" in text or "girls" in text or "grils" in text:
            return location, str(item.get("AppName") or "")

    # 3) 只装了一个 Epic 游戏就直接用它
    if len(entries) == 1:
        item = entries[0]
        return Path(str(item["InstallLocation"])), str(item.get("AppName") or "")

    return None, ""

def epic_app_name_for(install_dir: Path | None) -> str:
    """按安装目录反查 Epic AppName。"""
    if install_dir is None:
        return ""
    target = os.path.normcase(str(install_dir))
    for item in epic_launcher_entries():
        if os.path.normcase(str(Path(str(item["InstallLocation"])))) == target:
            return str(item.get("AppName") or "")
    return ""

def find_game_exe(install_dir: Path, process_name: str = "") -> Path | None:
    """在安装目录里猜主程序。

    优先选与 process_name 同名的 exe；否则跳过常见的安装器/组件/内置浏览器/
    崩溃上报，取最大的那个 exe。
    """
    if not install_dir or not install_dir.is_dir():
        return None

    candidates: list[Path] = []
    try:
        for root, dirs, files in os.walk(install_dir):
            depth = len(Path(root).relative_to(install_dir).parts)
            if depth >= 2:
                dirs[:] = []
            dirs[:] = [d for d in dirs if d.lower() not in _GAME_EXE_SKIP_DIRS]
            for name in files:
                if not name.lower().endswith(".exe"):
                    continue
                lowered = name.lower()
                if any(token in lowered for token in _GAME_EXE_SKIP):
                    continue
                candidates.append(Path(root) / name)
    except OSError as exc:
        logging.warning("扫描 Epic 安装目录失败: %s (%s)", install_dir, exc)
        return None

    if not candidates:
        return None

    if process_name:
        want = process_name.lower()
        same_name = [path for path in candidates if path.name.lower() == want]
        if same_name:
            return same_name[0]

    try:
        candidates.sort(key=lambda path: path.stat().st_size, reverse=True)
    except OSError:
        pass
    return candidates[0]

def load_game_config(version_override: str | None = None) -> GameConfig:
    """读 [Game] 段，返回当前要用的游戏版本参数。

    Version=steam（默认）/ epic。
      * Steam 版：用 Steam_Launch（默认 steam://rungameid/3347970）拉起。
      * Epic 版：优先用 Epic_Launch（com.epicgames.launcher://…，可留空），
        留空则直接启动 Epic_Exe；Epic_Exe 留空时用「Epic_Install_Dir 目录下的
        Epic_Process_Name」，文件不存在就在安装目录里自动找主程序。
    """
    game = GameConfig()
    parser = load_config()
    if not parser.has_section("Game"):
        if version_override:
            game.version = _normalize_game_version(version_override)
            if game.version == "epic":
                game.launch = ""
        return game

    raw_version = _config_get(parser, "Game", "Version", "steam")
    game.version = _normalize_game_version(version_override or raw_version)

    if game.version == "steam":
        game.process_name = (
            _config_get(parser, "Game", "Steam_Process_Name", DEFAULT_GAME_PROCESS)
            or DEFAULT_GAME_PROCESS
        )
        game.arch = _config_get(parser, "Game", "Steam_Arch", DEFAULT_GAME_ARCH) or DEFAULT_GAME_ARCH
        game.window_title = (
            _config_get(parser, "Game", "Steam_Window_Title", DEFAULT_WINDOW_TITLE)
            or DEFAULT_WINDOW_TITLE
        )
        game.launch = _config_get(parser, "Game", "Steam_Launch", DEFAULT_STEAM_URI)
        return game

    # ---- Epic 版 ----
    process_name = _config_get(parser, "Game", "Epic_Process_Name", DEFAULT_EPIC_PROCESS)
    process_name = process_name or DEFAULT_EPIC_PROCESS
    game.arch = _config_get(parser, "Game", "Epic_Arch", DEFAULT_GAME_ARCH) or DEFAULT_GAME_ARCH
    game.window_title = (
        _config_get(parser, "Game", "Epic_Window_Title", DEFAULT_WINDOW_TITLE)
        or DEFAULT_WINDOW_TITLE
    )
    launch_raw = _config_get(parser, "Game", "Epic_Launch", "").strip()

    # 安装目录：配置优先；没配或配错时从 Epic 启动器清单里自动找
    app_name = ""
    install_raw = _config_get(parser, "Game", "Epic_Install_Dir", "").strip()
    if install_raw:
        game.install_dir = resolve_config_path(install_raw)
    if game.install_dir is None or not game.install_dir.is_dir():
        guessed, app_name = guess_epic_install(process_name)
        if guessed is not None:
            if game.install_dir is not None:
                logging.warning(
                    "配置的 Epic 安装目录不可用（%s），改用 Epic 清单里的: %s",
                    game.install_dir,
                    guessed,
                )
            else:
                logging.info("从 Epic 启动器清单里找到安装目录: %s", guessed)
            game.install_dir = guessed
    if not app_name:
        app_name = epic_app_name_for(game.install_dir)

    # 主程序：Epic_Exe > 安装目录\进程名 > 自动找
    exe_raw = _config_get(parser, "Game", "Epic_Exe", "").strip()
    exe_path = resolve_config_path(exe_raw) if exe_raw else None
    if exe_path is None and game.install_dir and process_name:
        candidate = game.install_dir / process_name
        if candidate.is_file():
            exe_path = candidate
    if exe_path is None or not exe_path.is_file():
        found = find_game_exe(game.install_dir, process_name) if game.install_dir else None
        if found is not None:
            if exe_path is None or found.name.lower() != exe_path.name.lower():
                logging.warning("Epic 主程序未在默认位置找到，自动选中: %s", found)
            exe_path = found
    if exe_path is not None and not exe_path.is_file():
        logging.warning(
            "Epic 主程序不存在: %s（请在 config/game.ini [Game] 里改 Epic_Exe / Epic_Install_Dir）",
            exe_path,
        )
        exe_path = None
    game.exe_path = exe_path
    game.process_name = process_name

    if (
        exe_path is not None
        and game.install_dir is not None
        and not (game.install_dir / game.process_name).is_file()
    ):
        logging.warning(
            "提示: %s 里没有叫 %s 的文件，自动找到的主程序是 %s；"
            "如果进程名不对，请把 Epic_Process_Name 改成 %s",
            game.install_dir,
            game.process_name,
            exe_path.name,
            exe_path.name,
        )

    epic_uri = (
        f"com.epicgames.launcher://apps/{app_name}?action=launch&silent=true"
        if app_name
        else ""
    )

    if launch_raw:
        game.launch = launch_raw
        if exe_path is not None:
            # 协议拉不起来时，退回直接启动 exe
            game.launch_fallback = str(exe_path)
    elif exe_path is not None:
        # 默认直接启动安装目录里的主程序；万一被 EOS 权限拦住，
        # 重启流程会退回去用 Epic 启动器协议再拉一次。
        game.launch = ""
        game.launch_fallback = epic_uri
    elif epic_uri:
        game.launch = epic_uri
        logging.warning("没找到 Epic 主程序，改用 Epic 启动器协议拉起: %s", epic_uri)

    if not game.launch and exe_path is None:
        logging.warning(
            "Epic 版既没有可用的 Epic_Launch / 协议，也没找到 exe，重启流程无法启动游戏"
        )
    return game

def _normalize_game_version(raw: str) -> str:
    value = (raw or "").strip().lower()
    if value.startswith("epic"):
        return "epic"
    if value.startswith("steam"):
        return "steam"
    if value:
        logging.warning("配置项 [Game] Version=%r 无法识别，按 steam 处理", raw)
    return "steam"

user32 = ctypes.windll.user32

def process_pids(process_name: str) -> set[int]:
    import win32ts
    session = win32ts.ProcessIdToSessionId(os.getpid())
    pids: set[int] = set()
    for proc in psutil.process_iter():
        try:
            if proc.name().casefold() == process_name.casefold():
                if win32ts.ProcessIdToSessionId(proc.pid) == session:
                    pids.add(proc.pid)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return pids

def find_window(process_name: str, title_keyword: str) -> int | None:
    pids = process_pids(process_name)
    if not pids:
        return None

    found: list[int] = []
    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids or not user32.IsWindowVisible(hwnd):
            return True

        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buffer, length + 1)
        title = buffer.value
        if title_keyword.lower() in title.lower():
            found.append(int(hwnd))
            return False
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return found[0] if found else None

def start_game(steam_uri: str, game_exe: Path | None) -> None:
    """启动游戏。

    steam_uri 有值就按协议拉起（Steam 版是 steam://…，Epic 版可填
    com.epicgames.launcher://…），否则直接启动 exe（Epic 版默认走这条）。
    """
    if steam_uri:
        logging.info("通过启动器/协议拉起游戏: %s", steam_uri)
        os.startfile(steam_uri)
        return
    if game_exe and game_exe.is_file():
        logging.info("直接启动游戏程序: %s", game_exe)
        subprocess.Popen([str(game_exe)], cwd=str(game_exe.parent))
        return
    logging.error(
        "既没有启动 URI 也找不到游戏 exe（%s），请检查 config/game.ini [Game] 段",
        game_exe,
    )
