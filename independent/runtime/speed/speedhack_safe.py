#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""MAA 安全版变速脚本：注入前先确认游戏进程/管道归属，异常时可重试注入。

自动模式：
    读取 speedog.conf，从文件末尾开始监控 MAA 的 maa.log。
    仅响应 MAA 实际进入/完成 pipeline 节点的日志，不会响应启动时
    对全部节点定义的解析日志。

手动模式：
    使用命令 s / r / i / q 随时设置、重置和查看游戏速度。

运行中可用 m 在自动模式和手动模式之间切换。

安全策略（2026.10.11 调整，解决"变速器打开了但变速不生效"）：
    1. 复用已有管道前先核对：目标进程里是否加载了 speedhack DLL、管道服务端
       是不是这个进程。只有都对上才复用，避免把倍速写进旧游戏进程残留的管道。
    2. 同一 PID + 进程创建时间最多注入 max_injection_attempts 次（默认 3），
       两次注入之间至少间隔 injection_retry_interval 秒（默认 60），
       不同进程之间还有 injection_cooldown 秒（默认 3）的全局冷却。
    3. 自动模式下每 status_interval 秒（默认 10）自检一次：进程换了 / DLL 掉了
       / 管道断了都会自动重连、必要时重新注入，不用等下一个节点命中。
    4. 有多个同名游戏进程时优先选"拥有可见窗口"的那个，并打印警告。
"""

from __future__ import annotations

import argparse
import ctypes
import logging
import os
import re
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple


SCRIPT_DIR = Path(__file__).resolve().parent
VENDOR_DIR = SCRIPT_DIR / "_vendor"
PYWIN32_DIR = VENDOR_DIR / "pywin32_system32"
DEFAULT_PROCESS_NAME = "GrilsFrontLine.exe"
DEFAULT_PROCESS_ARCH = "x64"
DEFAULT_MANUAL_SPEED = 10.0
# 游戏版本：steam（默认）/ epic。Epic 版默认安装目录只用于提示，变速器依然按
# 进程名找游戏。
DEFAULT_GAME_VERSION = "steam"
DEFAULT_EPIC_INSTALL_DIR = r"C:\Program Files\Epic Games\GirlsFrontline"


def _ensure_vendor_paths() -> None:
    """仅当便携 Python 自带依赖缺失时，才启用 _vendor 回退。"""
    for candidate in (VENDOR_DIR, PYWIN32_DIR):
        if candidate.is_dir():
            candidate_text = str(candidate)
            if candidate_text not in sys.path:
                sys.path.insert(0, candidate_text)
    if PYWIN32_DIR.is_dir() and hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(str(PYWIN32_DIR))
        except OSError:
            pass


def _import_xspeedhack():
    """导入 xspeedhack；若本机未安装，则尝试从 speedog 的 _internal 目录导入。"""
    try:
        import xspeedhack  # type: ignore
        return xspeedhack
    except ModuleNotFoundError:
        candidates = [SCRIPT_DIR, SCRIPT_DIR.parent]
        try:
            candidates.append(
                SCRIPT_DIR.parents[3] / "speedog-win-x86_64" / "_internal"
            )
        except IndexError:
            pass
        for candidate in candidates:
            try:
                if (candidate / "xspeedhack" / "__init__.py").is_file():
                    sys.path.insert(0, str(candidate))
                    import xspeedhack  # type: ignore

                    return xspeedhack
            except IndexError:
                continue
        raise


try:
    import psutil
    import win32file
    xsh = _import_xspeedhack()
except ModuleNotFoundError:
    # 便携 Python 自带 site-packages 优先；只有缺包时才回退到 _vendor，
    # 避免同名的 psutil/pywin32/xspeedhack 在两套目录之间混用。
    _ensure_vendor_paths()
    try:
        import importlib
        psutil = importlib.import_module("psutil")
        win32file = importlib.import_module("win32file")
        xsh = importlib.import_module("xspeedhack")
    except ModuleNotFoundError as exc:
        print(f"缺少依赖: {exc.name}")
        print("请先安装依赖: python -m pip install psutil pywin32 xspeedhack")
        raise SystemExit(1)


# ---------------------------------------------------------------------------
# Windows 辅助：目标游戏进程里有没有变速 DLL、命名管道到底属于哪个进程
#
# 背景（2026.10.11 排查）：xspeedhack 的管道名是全局的
#     \\.\pipe\xspeedhackpipe
# 谁都能连。游戏重启后如果旧游戏进程没走干净（或它的管道句柄被子进程继承），
# 旧管道还在，脚本会"复用已有管道成功"，然后把倍速写进一条没人读的管道 ——
# 界面全绿但游戏不加速。所以复用之前先确认：
#   1) 当前游戏进程里确实加载了 speedhack DLL（说明管道大概率是它建的）；
#   2) 管道服务端进程 == 当前游戏进程（查不到就跳过，不影响旧行为）。
# ---------------------------------------------------------------------------
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
LIST_MODULES_ALL = 0x03
SPEEDHACK_DLL_PREFIX = "speedhack"

try:
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _psapi = ctypes.WinDLL("psapi", use_last_error=True)
    _psapi.EnumProcessModulesEx.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.c_ulong,
    ]
    _psapi.EnumProcessModulesEx.restype = ctypes.c_int
    _psapi.GetModuleBaseNameW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_wchar_p,
        ctypes.c_ulong,
    ]
    _psapi.GetModuleBaseNameW.restype = ctypes.c_ulong
except Exception:  # 非 Windows 或系统异常时退化成"未知"
    _kernel32 = None
    _psapi = None

try:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
except Exception:
    _user32 = None


def _process_module_names(pid: int) -> Optional[List[str]]:
    """列出目标进程已加载的模块名（小写）；查不到（权限不足等）返回 None。"""
    if _kernel32 is None or _psapi is None:
        return None

    handle = _kernel32.OpenProcess(
        PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, int(pid)
    )
    if not handle:
        return None

    try:
        buffer = (ctypes.c_void_p * 2048)()
        needed = ctypes.c_ulong(0)
        if not _psapi.EnumProcessModulesEx(
            ctypes.c_void_p(handle),
            ctypes.byref(buffer),
            ctypes.sizeof(buffer),
            ctypes.byref(needed),
            LIST_MODULES_ALL,
        ):
            return None

        count = min(len(buffer), needed.value // ctypes.sizeof(ctypes.c_void_p))
        names = []
        for index in range(count):
            name_buffer = ctypes.create_unicode_buffer(512)
            if _psapi.GetModuleBaseNameW(
                ctypes.c_void_p(handle),
                ctypes.c_void_p(buffer[index]),
                name_buffer,
                512,
            ):
                names.append(name_buffer.value.lower())
        return names
    finally:
        _kernel32.CloseHandle(ctypes.c_void_p(handle))


def is_speedhack_dll_loaded(pid: int) -> Optional[bool]:
    """目标进程里是否已加载 speedhack DLL（True/False；查不到返回 None）。"""
    names = _process_module_names(pid)
    if names is None:
        return None
    return any(
        name.startswith(SPEEDHACK_DLL_PREFIX) and name.endswith(".dll")
        for name in names
    )


_WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)


def visible_window_pids() -> Optional[Set[int]]:
    """当前桌面上所有"可见顶层窗口"所属进程的 PID；枚举不到返回 None。"""
    if _user32 is None:
        return None

    pids: Set[int] = set()

    def _callback(hwnd, _lparam):
        try:
            if not _user32.IsWindowVisible(hwnd):
                return True
            pid = ctypes.c_ulong(0)
            _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value:
                pids.add(int(pid.value))
        except Exception:
            pass
        return True

    try:
        _user32.EnumWindows(_WNDENUMPROC(_callback), None)
    except Exception:
        return None
    return pids


def pipe_server_pid(handle) -> Optional[int]:
    """尽力查询命名管道服务端进程；拿不到（句柄权限不够等）返回 None。"""
    if _kernel32 is None or handle is None:
        return None
    pid = ctypes.c_ulong(0)
    try:
        if _kernel32.GetNamedPipeServerProcessId(
            ctypes.c_void_p(int(handle)), ctypes.byref(pid)
        ):
            return int(pid.value)
    except Exception:
        return None
    return None


NODE_START_PATTERN = re.compile(
    r"\[pipeline_data\.name=(.*?)\]\s*\|\s*enter", re.IGNORECASE
)
NODE_COMPLETE_PATTERN = re.compile(
    r"\[pipeline_data\.name=(.*?)\]\s*\|\s*complete", re.IGNORECASE
)
NODE_GENERAL_PATTERN = re.compile(
    r"(?:node_name|pipeline_data\.name)=(.*?)(?:\]|\s|$)", re.IGNORECASE
)
NODE_PATTERNS = (
    NODE_START_PATTERN,
    NODE_COMPLETE_PATTERN,
    NODE_GENERAL_PATTERN,
)


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1].strip()
    return value


def _resolve_path(value: str, base_dir: Path) -> Optional[Path]:
    value = _unquote(value)
    if not value:
        return None

    path = Path(os.path.expandvars(os.path.expanduser(value)))
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def extract_node_name(line: str) -> Optional[str]:
    """从 MAA 日志行中提取实际运行的节点名。"""
    line = line.strip()
    if not line:
        return None

    lower_line = line.lower()
    if "pipeline_data.name" not in lower_line and "node_name" not in lower_line:
        return None

    for pattern in NODE_PATTERNS:
        match = pattern.search(line)
        if match:
            try:
                node_name = match.group(1).strip()
            except IndexError:
                continue
            if node_name:
                return node_name
    return None


@dataclass
class SpeedogConfig:
    version: str = DEFAULT_GAME_VERSION
    process_name: str = DEFAULT_PROCESS_NAME
    process_arch: str = DEFAULT_PROCESS_ARCH
    install_dir: Optional[Path] = None
    log_file_path: Optional[Path] = None
    monitor_interval: float = 1.0
    speed_rules: Dict[str, float] = field(default_factory=dict)


def normalize_game_version(raw: str) -> str:
    """把配置里的版本写法归一化成 steam / epic。"""
    value = (raw or "").strip().lower()
    if value.startswith("epic"):
        return "epic"
    if value.startswith("steam"):
        return "steam"
    if value:
        print(f"警告: 游戏版本 {raw!r} 无法识别，按 {DEFAULT_GAME_VERSION} 处理")
    return DEFAULT_GAME_VERSION


def load_speedog_config(
    config_path: Path,
    version: Optional[str] = None,
) -> Optional[SpeedogConfig]:
    """按原 speedog.conf 格式读取配置。

    [Game] 段新增：
        Version=steam|epic        # 默认 steam
        Steam_Process_Name / Steam_Arch
        Epic_Process_Name / Epic_Arch / Epic_Install_Dir
        Process_Name / Process_Arch   # 旧键，留空=按 Version 自动选；有值=手动覆盖

    version 参数用于命令行 --version 覆盖配置。
    """
    if not config_path.is_file():
        return None

    config = SpeedogConfig()
    current_section = ""

    # 先收集 [Game] 段的原始值，读完文件再统一解析版本
    game_raw: Dict[str, str] = {}

    try:
        with config_path.open("r", encoding="utf-8-sig") as file:
            for line_num, raw_line in enumerate(file, 1):
                line = raw_line.strip()
                if not line or line.startswith("#") or line.startswith(";"):
                    continue

                if line.startswith("[") and line.endswith("]"):
                    current_section = line[1:-1].strip().lower()
                    continue

                if "=" not in line:
                    continue

                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip()
                key_lower = key.lower()

                if current_section == "game":
                    game_raw[key_lower] = value

                elif current_section == "monitoring":
                    if key_lower == "log_file_path":
                        config.log_file_path = _resolve_path(value, config_path.parent)
                    elif key_lower == "monitor_interval":
                        try:
                            interval = float(value)
                            config.monitor_interval = interval if interval > 0 else 1.0
                        except ValueError:
                            print(f"警告: 第 {line_num} 行 Monitor_Interval 不是有效数字，已使用 1.0")

                elif current_section == "nodes":
                    raw_value = value
                    if raw_value.startswith("{") and raw_value.endswith("}"):
                        raw_value = raw_value[1:-1]
                    parts = [part.strip() for part in raw_value.split(",", 1)]
                    if len(parts) < 2:
                        print(f"警告: 第 {line_num} 行节点规则格式错误，已忽略")
                        continue
                    try:
                        speed = float(parts[1])
                    except ValueError:
                        print(f"警告: 第 {line_num} 行节点倍速不是有效数字，已忽略")
                        continue
                    if speed <= 0:
                        print(f"警告: 第 {line_num} 行节点倍速必须大于 0，已忽略")
                        continue
                    config.speed_rules[parts[0]] = speed

    except Exception as exc:
        logging.error("读取配置文件失败: %s", exc)
        return None

    _resolve_game_config(config, game_raw, version, config_path)
    return config


def _resolve_game_config(
    config: SpeedogConfig,
    game_raw: Dict[str, str],
    version: Optional[str],
    config_path: Path,
) -> None:
    """按 Version 选进程名/架构，并处理旧键的手动覆盖。"""
    config.version = normalize_game_version(version or game_raw.get("version", ""))

    if config.version == "epic":
        process_name = game_raw.get("epic_process_name", "").strip()
        arch = game_raw.get("epic_arch", "").strip().lower()
        install_raw = game_raw.get("epic_install_dir", "").strip()
        if install_raw:
            config.install_dir = _resolve_path(install_raw, config_path.parent)
        print(f"游戏版本: epic（进程 {process_name or '(未配置)'}）")
    else:
        process_name = game_raw.get("steam_process_name", "").strip()
        arch = game_raw.get("steam_arch", "").strip().lower()

    # 旧键留空 = 按版本自动选；有值 = 手动覆盖（兼容老配置）
    override_name = game_raw.get("process_name", "").strip()
    override_arch = game_raw.get("process_arch", "").strip().lower()
    config.process_name = override_name or process_name or DEFAULT_PROCESS_NAME
    config.process_arch = override_arch or arch or DEFAULT_PROCESS_ARCH


class ManagedSpeedHackClient(xsh.Client):
    """xspeedhack 客户端包装：构造时不会自动注入 DLL。"""

    def __init__(self, pid: int, arch: str):
        self.pid = pid
        self.arch = arch
        self.pipe = None

    def close_pipe(self) -> None:
        if self.pipe is not None:
            try:
                win32file.CloseHandle(self.pipe)
            except Exception:
                pass
            self.pipe = None

    def connect_pipe(self) -> None:
        self.close_pipe()
        self.pipe = self._connect_pipe()

    def inject_dll_once(self) -> None:
        self.inject_dll(self.pid)

    def server_pid(self) -> Optional[int]:
        """这条管道当前连到的服务端进程（拿不到返回 None）。"""
        return pipe_server_pid(self.pipe)


class GameSpeedController:
    """安全版 xspeedhack 控制器。

    规则：
    1. 同一个游戏进程身份（PID + 进程创建时间）只注入一次 DLL。
    2. 连接异常时优先复用游戏内已有的命名管道。
    3. 只有检测到新的游戏进程时才允许重新注入。
    4. 注入之间有冷却时间，避免进程反复重启时连续注入。
    """

    def __init__(
        self,
        process_name: str,
        arch: str,
        injection_cooldown: float = 3.0,
        pipe_connect_retries: int = 2,
        pipe_retry_delay: float = 0.3,
        injection_wait: float = 1.0,
        max_injection_attempts: int = 3,
        injection_retry_interval: float = 60.0,
    ):
        self.process_name = process_name
        self.arch = arch
        self.client: Optional[ManagedSpeedHackClient] = None
        self.current_speed = 1.0
        self.is_connected = False
        self.injection_cooldown = max(0.0, float(injection_cooldown))
        self.pipe_connect_retries = max(1, int(pipe_connect_retries))
        self.pipe_retry_delay = max(0.0, float(pipe_retry_delay))
        self.injection_wait = max(0.0, float(injection_wait))
        # 同一个游戏进程最多注入几次、两次注入之间至少间隔多少秒。
        # 旧版是"同一 PID 只注入一次"：第一次注入的时机不对（注入到了还没进入
        # 游戏主循环的进程、或者注入后进程被换掉）这一整局都不会再变速；
        # 现在改成有限次重试，并把失败原因打到控制台和 speedhack.log。
        self.max_injection_attempts = max(1, int(max_injection_attempts))
        self.injection_retry_interval = max(0.0, float(injection_retry_interval))
        self._lock = threading.RLock()
        self._client_identity: Optional[Tuple[int, float]] = None
        self._dll_ready_identities: Set[Tuple[int, float]] = set()
        self._inject_attempts: Dict[Tuple[int, float], List[float]] = {}
        self._last_injection_monotonic = 0.0
        self._last_multi_process_warning = ""

    def find_process_identities(self) -> List[Tuple[int, float]]:
        """列出所有同名游戏进程的 (PID, 进程创建时间)。"""
        found: List[Tuple[int, float]] = []
        # process_iter(attrs) overwrites the cached Process.info shared by
        # all threads. Read identity from the process itself, never that dict.
        for proc in psutil.process_iter():
            try:
                name = proc.name()
                if name and name.lower() == self.process_name.lower():
                    found.append((proc.pid, proc.create_time()))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        return found

    def find_process_identity(self) -> Optional[Tuple[int, float]]:
        """返回 (PID, 进程创建时间)，用于避免 PID 被系统复用后误判。

        重启瞬间可能同时存在两个 GrilsFrontLine.exe（旧进程还没走干净、Steam
        又拉起一个）。选"最新创建"的那个，并把多个实例这件事打到控制台/日志，
        方便定位"变速打到了另一个实例上"。
        """
        identities = self.find_process_identities()
        if not identities:
            return None

        if len(identities) > 1:
            identities.sort(key=lambda item: item[1])
            chosen = identities[-1]

            # 有窗口的那个才是 MAA 真正在操作的游戏（僵尸实例没有窗口）。
            window_pids = visible_window_pids() or set()
            owners = [item for item in identities if item[0] in window_pids]
            if len(owners) == 1:
                chosen = owners[0]

            message = "[变速] 发现 %d 个 %s 进程: %s（本次操作 PID=%d）" % (
                len(identities),
                self.process_name,
                ", ".join(
                    "PID=%d(创建于 %.0f)" % (pid, ctime) for pid, ctime in identities
                ),
                chosen[0],
            )
            if message != self._last_multi_process_warning:
                self._last_multi_process_warning = message
                print(message)
                logging.warning(message)
            return chosen

        self._last_multi_process_warning = ""
        return identities[0]

    def find_process_pid(self) -> Optional[int]:
        identity = self.find_process_identity()
        return identity[0] if identity else None

    def is_process_running(self) -> bool:
        return self.find_process_identity() is not None

    def _close_client(self) -> None:
        if self.client is not None:
            self.client.close_pipe()
        self.client = None
        self._client_identity = None
        self.is_connected = False

    def _create_client(self, identity: Tuple[int, float]) -> None:
        pid, _ = identity
        self._close_client()
        self.client = ManagedSpeedHackClient(pid, self.arch)
        self._client_identity = identity

    def _try_existing_pipe(
        self,
        identity: Tuple[int, float],
        reason: str,
    ) -> bool:
        """连接游戏进程内已经存在的 speedhack 管道，不执行注入。

        连上之后会核对管道服务端到底是不是当前游戏进程；不是（旧游戏进程残留
        的管道）就直接当失败处理，让调用方改为重新注入。
        """
        pid, _ = identity
        if self.client is None or self._client_identity != identity:
            self._create_client(identity)

        if self.client is None:
            return False

        last_error = None
        foreign_pid: Optional[int] = None
        for attempt in range(1, self.pipe_connect_retries + 1):
            try:
                self.client.connect_pipe()
                server_pid = self.client.server_pid()
                if server_pid is not None and server_pid != pid:
                    foreign_pid = server_pid
                    raise RuntimeError(
                        f"管道服务端是 PID={server_pid}，不是当前游戏进程 PID={pid}"
                    )
                self.is_connected = True
                self._dll_ready_identities.add(identity)
                message = (
                    f"[变速] 复用已有管道成功 PID={pid} "
                    f"({reason}, 第 {attempt} 次)"
                )
                print(message)
                logging.info(message)
                return True
            except Exception as exc:
                last_error = exc
                self.client.close_pipe()
                self.is_connected = False
                if attempt < self.pipe_connect_retries:
                    time.sleep(self.pipe_retry_delay)

        if foreign_pid is not None:
            self._report_foreign_pipe(pid, foreign_pid)

        logging.warning(
            "复用已有管道失败 PID=%s (%s): %s",
            pid,
            reason,
            last_error,
        )
        return False

    def _report_foreign_pipe(self, pid: int, foreign_pid: int) -> None:
        """管道属于别的进程时，把同时存在的同名游戏进程一起列出来。"""
        others = [item for item in self.find_process_identities() if item[0] != pid]
        detail = ", ".join("PID=%d" % item[0] for item in others) or "无"
        message = (
            f"[变速] 检测到残留管道：管道服务端是 PID={foreign_pid}，"
            f"当前游戏进程是 PID={pid}；其它同名进程: {detail}。已改为重新注入。"
        )
        print(message)
        logging.warning(message)
        if others:
            logging.warning(
                "[变速] 建议结束多余的游戏进程（或让监控重启流程清掉旧实例），"
                "否则变速可能打到错误的实例上"
            )

    def _cooldown_remaining(self) -> float:
        if self._last_injection_monotonic <= 0:
            return 0.0
        elapsed = time.monotonic() - self._last_injection_monotonic
        return max(0.0, self.injection_cooldown - elapsed)

    def _can_inject(self, identity: Tuple[int, float]) -> bool:
        """这次能不能给这个游戏进程注入 DLL。

        旧版是"同一 (PID, 创建时间) 只注入一次"，第一次注入没成功（时机不对、
        注入到了别的实例、注入后管道又被人占用）整局都不会再变速。现在改成：
          * 同一个进程最多注入 max_injection_attempts 次；
          * 同一进程两次注入之间至少间隔 injection_retry_interval 秒；
          * 不同进程之间还有 injection_cooldown 秒的全局冷却。
        """
        pid, _ = identity
        attempts = self._inject_attempts.get(identity, [])

        if len(attempts) >= self.max_injection_attempts:
            logging.warning(
                "PID=%s 已注入 %d 次仍未建立有效通道，本轮不再重试（等下一次重启）",
                pid,
                len(attempts),
            )
            return False

        remaining = self._cooldown_remaining()
        if remaining > 0:
            logging.info(
                "PID=%s 需要注入，但全局冷却中，剩余 %.1f 秒", pid, remaining
            )
            print(f"[变速] 注入冷却中，剩余 {remaining:.1f} 秒")
            return False

        if attempts:
            since_last = time.monotonic() - attempts[-1]
            if since_last < self.injection_retry_interval:
                logging.info(
                    "PID=%s 上次注入在 %.1f 秒前，重试间隔 %.0f 秒未到",
                    pid,
                    since_last,
                    self.injection_retry_interval,
                )
                return False

        return True

    def _inject_for_identity(self, identity: Tuple[int, float]) -> bool:
        pid, _ = identity
        if self.client is None or self._client_identity != identity:
            self._create_client(identity)

        if self.client is None:
            return False

        attempts = self._inject_attempts.setdefault(identity, [])
        attempts.append(time.monotonic())
        self._last_injection_monotonic = attempts[-1]
        message = f"[变速] 检测到游戏进程，注入 DLL PID={pid}（第 {len(attempts)} 次）"
        print(message)
        logging.info(message)

        try:
            self.client.inject_dll_once()
        except Exception as exc:
            self.is_connected = False
            self.client.close_pipe()
            logging.error("DLL 注入失败 PID=%s: %s", pid, exc)
            print(f"[变速] DLL 注入失败 PID={pid}: {exc}")
            return False

        if self.injection_wait > 0:
            time.sleep(self.injection_wait)

        dll_loaded = is_speedhack_dll_loaded(pid)
        if dll_loaded is False:
            logging.warning(
                "PID=%s 注入后仍未看到变速 DLL（可能是注入时机太早），稍后会重试",
                pid,
            )
            print(f"[变速] 注意: 注入后仍没在 PID={pid} 里发现变速 DLL，稍后会重试")
        elif dll_loaded is True:
            logging.info("PID=%s 已确认加载变速 DLL", pid)

        return self._try_existing_pipe(identity, "注入后连接")

    def connect(self) -> bool:
        with self._lock:
            identity = self.find_process_identity()
            if identity is None:
                self.is_connected = False
                return False

            if self.is_connected and self._client_identity == identity:
                return True

            pid, _ = identity
            # None = 查不到（权限不足等），按旧行为处理；False = 明确没加载。
            dll_loaded = is_speedhack_dll_loaded(pid)

            if dll_loaded is not False:
                # 进程里已经有 DLL：优先复用已有管道，避免重复注入。
                if self._try_existing_pipe(identity, "优先复用"):
                    return True
            else:
                # 明确没有 DLL：管道理应不属于这个进程，别复用（旧游戏进程残留的
                # 管道会让"复用成功"变成假象）。
                self._dll_ready_identities.discard(identity)

            if not self._can_inject(identity):
                self.is_connected = False
                return False

            return self._inject_for_identity(identity)

    def apply_speed(self, speed: float, force: bool = False) -> bool:
        with self._lock:
            if speed <= 0:
                print("倍速必须大于 0")
                return False

            identity = self.find_process_identity()
            if identity is None:
                self.is_connected = False
                return False

            if (
                not force
                and self.is_connected
                and self._client_identity == identity
                and self.current_speed == speed
            ):
                return True

            if not self.is_connected or self._client_identity != identity:
                if not self.connect():
                    print(
                        f"[变速] 暂时连不上游戏进程 PID={identity[0]}"
                        "（注入/管道未就绪），本次变速没生效，稍后会自动重试"
                    )
                    return False

            try:
                if self.client is None:
                    return False
                self.client.set_speed(speed)
                self.current_speed = speed
                print(f"[变速] 当前速度: {speed}x")
                return True
            except Exception as exc:
                logging.error("设置倍速失败: %s", exc)
                if self.client is not None:
                    self.client.close_pipe()
                self.is_connected = False

            # 写入异常后只重连管道；同一进程不会因为写入异常而重新注入。
            if self.connect():
                try:
                    if self.client is None:
                        return False
                    self.client.set_speed(speed)
                    self.current_speed = speed
                    print(f"[变速] 管道重连后设置速度: {speed}x")
                    return True
                except Exception as exc:
                    logging.error("管道重连后仍无法设置倍速: %s", exc)
                    if self.client is not None:
                        self.client.close_pipe()
                    self.is_connected = False
            return False

    def reset_speed(self) -> bool:
        return self.apply_speed(1.0)

    def probe_link(self) -> None:
        """自检用：只尝试连接已有管道，不注入、不改速度。

        对应 --check-link：用来判断"变速器连的到底是谁"。请在没开自动变速
        的时候运行。
        """
        with self._lock:
            identity = self.find_process_identity()
            if identity is None:
                print(f"[自检] 未找到游戏进程: {self.process_name}")
                return

            pid, _ = identity
            dll_loaded = is_speedhack_dll_loaded(pid)
            print(
                "[自检] 游戏进程 PID=%d，变速 DLL: %s"
                % (
                    pid,
                    {True: "已加载", False: "未加载", None: "查不到（权限不足）"}[
                        dll_loaded
                    ],
                )
            )

            reused = self._try_existing_pipe(identity, "自检")
            if reused:
                server_pid = self.client.server_pid() if self.client else None
                print(
                    f"[自检] 已连上管道，服务端 PID={server_pid}"
                    "（None=系统不给查，属正常）"
                )
                if server_pid is not None and server_pid != pid:
                    print("[自检] 警告: 管道不属于当前游戏进程，变速会无效")
                else:
                    print("[自检] 变速链路正常")
            else:
                print("[自检] 没有可复用的管道（游戏里还没有 DLL，或管道被占用）")
                print("[自检] 正常启动变速器时会自动注入 DLL。")

            if self.client is not None:
                self.client.close_pipe()
            self.is_connected = False

    def self_check(self) -> None:
        """定期自检（自动模式下每 status_interval 秒跑一次）。

        1. 游戏进程消失 -> 断开；
        2. 进程换了 / DLL 掉了 / 管道断了 -> 立刻重连，必要时重新注入；
        3. 重连成功后把当前倍速重新写一遍（新注入的 DLL 默认是 1.0x）。

        这样就不用等"下一个节点命中"才恢复变速。
        """
        with self._lock:
            identity = self.find_process_identity()
            if identity is None:
                if self.is_connected:
                    self.is_connected = False
                    print("[变速] 游戏进程已结束，已断开连接")
                return

            dll_loaded = is_speedhack_dll_loaded(identity[0])
            needs_relink = (
                not self.is_connected
                or self._client_identity != identity
                or dll_loaded is False
            )
            if not needs_relink:
                return

            if dll_loaded is False:
                self._dll_ready_identities.discard(identity)

            if not self.connect():
                return

            if self.current_speed != 1.0:
                self.apply_speed(self.current_speed, force=True)


class MaaLogMonitor:
    """监控 MAA 日志并按节点规则自动切换倍速。"""

    def __init__(self, config: SpeedogConfig, controller: GameSpeedController, exit_event: threading.Event):
        self.config = config
        self.controller = controller
        self.exit_event = exit_event
        self._lock = threading.Lock()
        self._stop_event: Optional[threading.Event] = None
        self._thread: Optional[threading.Thread] = None
        self._log_file = None
        self._is_running = False

    @property
    def is_running(self) -> bool:
        with self._lock:
            return self._is_running

    def start(self) -> bool:
        if not self.config.log_file_path:
            print("自动模式未配置 MAA 日志文件路径")
            return False

        with self._lock:
            if self._is_running:
                return True
            self._stop_event = threading.Event()
            self._is_running = True
            self._thread = threading.Thread(
                target=self._monitor_loop,
                name="MaaLogMonitor",
                daemon=True,
            )
            self._thread.start()
        return True

    def stop(self) -> None:
        with self._lock:
            thread = self._thread
            stop_event = self._stop_event
            self._is_running = False

        if stop_event:
            stop_event.set()
        if thread and thread.is_alive():
            thread.join(timeout=2.0)
        self._close_log_source()

    def _close_log_source(self) -> None:
        with self._lock:
            file = self._log_file
            self._log_file = None
        if file:
            try:
                file.close()
            except Exception:
                pass

    def _open_log_source(self) -> bool:
        path = self.config.log_file_path
        if not path or not path.exists():
            return False

        try:
            file = path.open("rb")
            file.seek(0, os.SEEK_END)
        except Exception as exc:
            logging.error("打开 MAA 日志失败: %s", exc)
            return False

        with self._lock:
            old_file = self._log_file
            self._log_file = file
        if old_file:
            try:
                old_file.close()
            except Exception:
                pass

        print(f"[自动模式] 正在监控日志: {path}")
        return True

    def _read_new_log_lines(self) -> list[str]:
        with self._lock:
            file = self._log_file

        if file is None:
            return []

        path = self.config.log_file_path
        if path and not path.exists():
            self._close_log_source()
            return []

        try:
            current_pos = file.tell()
            current_size = os.fstat(file.fileno()).st_size
            if current_size < current_pos:
                print("[自动模式] 日志文件被截断，已重置读取位置")
                file.seek(0)

            data = file.read()
            if not data:
                return []

            if not data.endswith(b"\n"):
                last_newline = data.rfind(b"\n")
                if last_newline == -1:
                    file.seek(file.tell() - len(data))
                    return []
                file.seek(file.tell() - (len(data) - last_newline - 1))
                data = data[: last_newline + 1]

            lines = []
            for raw_line in data.split(b"\n"):
                if not raw_line.strip():
                    continue
                lines.append(raw_line.decode("utf-8", errors="ignore").strip())
            return lines

        except Exception as exc:
            logging.error("读取 MAA 日志失败: %s", exc)
            self._close_log_source()
            return []
    def _process_log_line(self, line: str) -> None:
        node_name = extract_node_name(line)
        if not node_name:
            return

        target_speed = self.config.speed_rules.get(node_name)
        if target_speed is None:
            return

        if self.controller.is_connected and self.controller.current_speed == target_speed:
            return

        print(f"[自动模式] 命中节点: {node_name}，切换为 {target_speed}x")
        self.controller.apply_speed(target_speed)

    def _monitor_loop(self) -> None:
        print("[自动模式] 日志联动已启动")
        while not self.exit_event.is_set():
            stop_event = self._stop_event
            if not stop_event or stop_event.wait(self.config.monitor_interval):
                break

            if self._log_file is None and not self._open_log_source():
                if self.config.log_file_path and not self.config.log_file_path.exists():
                    print(f"[自动模式] 等待 MAA 日志文件: {self.config.log_file_path}")
                continue

            for line in self._read_new_log_lines():
                self._process_log_line(line)

        print("[自动模式] 日志联动已停止")


class SpeedhackApp:
    def __init__(
        self,
        config: SpeedogConfig,
        mode: str,
        manual_speed: float = DEFAULT_MANUAL_SPEED,
        status_interval: float = 10.0,
        injection_cooldown: float = 3.0,
        pipe_connect_retries: int = 2,
        pipe_retry_delay: float = 0.3,
        injection_wait: float = 1.0,
        max_injection_attempts: int = 3,
        injection_retry_interval: float = 60.0,
    ):
        self.config = config
        self.mode = mode
        self.manual_speed = manual_speed
        self.status_interval = status_interval
        self.controller = GameSpeedController(
            config.process_name,
            config.process_arch,
            injection_cooldown=injection_cooldown,
            pipe_connect_retries=pipe_connect_retries,
            pipe_retry_delay=pipe_retry_delay,
            injection_wait=injection_wait,
            max_injection_attempts=max_injection_attempts,
            injection_retry_interval=injection_retry_interval,
        )
        self.exit_event = threading.Event()
        self.mode_lock = threading.RLock()
        self.monitor = MaaLogMonitor(config, self.controller, self.exit_event)
        self.status_thread: Optional[threading.Thread] = None
        self.started_at = datetime.now()

    def run(self) -> int:
        print("=" * 60)
        print(f"游戏版本: {self.config.version}")
        print(f"进程: {self.config.process_name} ({self.config.process_arch})")
        print(f"模式: {self.mode}")
        print(
            f"DLL 策略: 同一游戏进程最多注入 {self.controller.max_injection_attempts} 次"
            "（失败可重试），复用管道前会核对管道归属"
        )
        if self.mode == "auto":
            print(f"MAA 日志: {self.config.log_file_path}")
            print(f"节点规则: {len(self.config.speed_rules)} 条")
            print(f"自检间隔: {self.status_interval:.0f} 秒")
        print("=" * 60)

        if not self.controller.connect():
            if self.mode == "auto":
                # 监控流程会先启动变速器、再启动 MFA，刚开始连不上很正常。
                # 这里不能直接退出：交给后台自检，等游戏进程/管道就绪后自己接上。
                print(f"暂时无法连接到游戏进程: {self.config.process_name}")
                print("自动模式继续运行，检测到游戏后会自动注入并变速。")
            else:
                print(f"无法连接到游戏进程: {self.config.process_name}")
                print("请先启动游戏，再运行本脚本。")
                return 1

        if not self._initialize_mode():
            self.controller.reset_speed()
            return 1

        if self.status_interval > 0:
            self.status_thread = threading.Thread(
                target=self._status_loop,
                name="SpeedStatus",
                daemon=True,
            )
            self.status_thread.start()

        self._print_commands()
        try:
            while not self.exit_event.is_set():
                try:
                    command = input(self._prompt()).strip().lower()
                except EOFError:
                    print("\n输入已结束，准备退出")
                    break
                self._handle_command(command)
        except KeyboardInterrupt:
            print("\n收到 Ctrl+C，准备退出")
        finally:
            self._cleanup()

        return 0

    def _initialize_mode(self) -> bool:
        """启动时按照已选择的模式完成首次设置。"""
        if self.mode == "auto":
            if not self.config.log_file_path:
                print("自动模式需要在 speedog.conf 中配置 Log_File_Path")
                return False
            self.controller.reset_speed()
            return self.monitor.start()

        self.controller.apply_speed(self.manual_speed)
        return True

    def _prompt(self) -> str:
        return f"[{self.mode}] 命令 (m/a/s/r/i/h/q): "

    def _print_commands(self) -> None:
        print("=" * 60)
        print("命令说明:")
        print("  m / 切换模式 : 自动模式 与 手动模式 相互切换")
        print("  a          : 切换到自动模式（监控 MAA 日志）")
        print("  s          : 设置倍速（仅手动模式）")
        print("  r          : 恢复 1.0x（仅手动模式）")
        print("  i          : 查看当前状态")
        print("  h          : 再次显示帮助")
        print("  q          : 退出并恢复 1.0x")
        print("=" * 60)

    def _handle_command(self, command: str) -> None:
        if command in ("q", "quit", "exit"):
            self.exit_event.set()
        elif command in ("m", "mode", "switch", "切换"):
            target = "manual" if self.mode == "auto" else "auto"
            self._switch_mode(target)
        elif command in ("a", "1", "auto", "自动"):
            self._switch_mode("auto")
        elif command in ("2", "manual", "手动"):
            self._switch_mode("manual")
        elif command in ("s", "speed", "倍速"):
            self._input_speed()
        elif command in ("r", "reset", "重置"):
            if self.mode != "manual":
                print("当前是自动模式。请先用 m 切换到手动模式。")
            elif self.controller.reset_speed():
                print("速度已恢复为 1.0x")
        elif command in ("i", "status", "状态"):
            self._print_status()
        elif command in ("h", "help", "?", "帮助"):
            self._print_commands()
        elif command:
            print("未知命令，请输入 m/a/s/r/i/h/q")

    def _input_speed(self) -> None:
        if self.mode != "manual":
            print("当前是自动模式。请先用 m 切换到手动模式。")
            return

        try:
            value = input("请输入新的速度倍数: ").strip()
            speed = float(value)
        except (EOFError, KeyboardInterrupt):
            print("\n已取消输入")
            return
        except ValueError:
            print("请输入有效数字")
            return

        if speed <= 0:
            print("速度必须大于 0")
            return
        if speed > 10:
            print("提示: 倍速超过 10 可能造成点击、识别或结算异常。")
        self.controller.apply_speed(speed)

    def _switch_mode(self, target: str, announce: bool = True) -> bool:
        target = target.lower()
        if target not in ("auto", "manual"):
            return False

        with self.mode_lock:
            if self.mode == target and self.monitor.is_running == (target == "auto"):
                if announce:
                    print(f"当前已经是{self._mode_name(target)}")
                return True

            old_mode = self.mode
            if old_mode == "auto":
                self.monitor.stop()

            self.mode = target

        if target == "auto":
            if not self.config.log_file_path:
                print("自动模式需要配置 [Monitoring] Log_File_Path")
                with self.mode_lock:
                    self.mode = "manual"
                self.controller.apply_speed(self.manual_speed)
                return False

            self.controller.reset_speed()
            if not self.monitor.start():
                with self.mode_lock:
                    self.mode = "manual"
                self.controller.apply_speed(self.manual_speed)
                return False
        else:
            self.monitor.stop()
            self.controller.apply_speed(self.manual_speed)

        if announce:
            print(f"已切换到{self._mode_name(target)}")
        return True

    @staticmethod
    def _mode_name(mode: str) -> str:
        return "自动模式" if mode == "auto" else "手动模式"

    def _status_loop(self) -> None:
        while not self.exit_event.wait(self.status_interval):
            elapsed = str(datetime.now() - self.started_at).split(".")[0]
            pid = self.controller.find_process_pid()
            process_status = "运行中" if pid else "未找到"
            connection_status = "已连接" if self.controller.is_connected else "未连接"
            print(
                f"\n[状态] 运行时间: {elapsed} | 模式: {self._mode_name(self.mode)} | "
                f"进程: {process_status} | 连接: {connection_status} | "
                f"当前速度: {self.controller.current_speed}x"
            )

            # 自检：自动模式下定期确认管道仍属于当前游戏进程。掉线/换进程/DLL
            # 丢失都会在这里自动重连甚至重新注入，不用等下一个节点命中。
            if self.mode == "auto":
                self.controller.self_check()

    def _print_status(self) -> None:
        pid = self.controller.find_process_pid()
        print("\n" + "=" * 50)
        print(f"进程名称: {self.config.process_name}")
        print(f"进程架构: {self.config.process_arch}")
        print(f"进程 PID : {pid if pid else '未找到'}")
        print(f"当前模式: {self._mode_name(self.mode)}")
        print(f"连接状态: {'已连接' if self.controller.is_connected else '未连接'}")
        print(f"当前速度: {self.controller.current_speed}x")
        if self.config.log_file_path:
            print(f"MAA 日志: {self.config.log_file_path}")
        print(f"节点规则: {len(self.config.speed_rules)} 条")
        print("=" * 50 + "\n")

    def _cleanup(self) -> None:
        print("正在退出...")
        self.exit_event.set()
        self.monitor.stop()
        if self.controller.is_connected:
            if self.controller.reset_speed():
                print("已恢复游戏速度到 1.0x")
            else:
                print("恢复速度失败，请手动确认")
        if self.status_thread and self.status_thread.is_alive():
            self.status_thread.join(timeout=2.0)
        print("已退出")


def choose_mode(mode: str) -> Optional[str]:
    if mode in ("auto", "manual"):
        return mode

    print("请选择运行模式:")
    print("  1. 自动模式（监控 MAA 日志自动变速）")
    print("  2. 手动模式（输入命令手动变速）")
    print("  q. 退出")
    while True:
        try:
            choice = input("请输入 1 / 2 (直接回车默认 2): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n未选择模式，已退出")
            return None

        if choice in ("1", "a", "auto", "自动"):
            return "auto"
        if choice in ("2", "m", "manual", "手动", ""):
            return "manual"
        if choice in ("q", "quit", "exit"):
            return None
        print("输入无效，请输入 1、2 或 q")


def setup_logging() -> None:
    handlers = [logging.StreamHandler()]
    try:
        handlers.insert(
            0,
            logging.FileHandler(
                SCRIPT_DIR / "speedhack.log",
                encoding="utf-8",
            ),
        )
    except Exception:
        pass

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        handlers=handlers,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="MAA 安全版变速脚本：同 PID 只注入一次，异常优先复用管道",
    )
    parser.add_argument(
        "--mode",
        choices=("menu", "auto", "manual"),
        default="menu",
        help="启动模式；menu 为显示模式选择菜单（默认）",
    )
    parser.add_argument(
        "-c",
        "--config",
        help="speedog.conf 路径，默认使用脚本同目录下的 speedog.conf",
    )
    parser.add_argument("--log", help="覆盖配置中的 MAA 日志文件路径")
    parser.add_argument(
        "--version",
        choices=("steam", "epic"),
        help="游戏版本，覆盖 speedog.conf [Game] Version（默认按配置，配置没写=steam）",
    )
    parser.add_argument("--process-name", help="覆盖游戏进程名（例如 Epic 版的主程序名）")
    parser.add_argument("--arch", help=f"覆盖进程架构 x86/x64（默认 {DEFAULT_PROCESS_ARCH}）")
    parser.add_argument(
        "--speed",
        type=float,
        default=DEFAULT_MANUAL_SPEED,
        help=f"手动模式初始倍速（默认 {DEFAULT_MANUAL_SPEED}）",
    )
    parser.add_argument(
        "--status-interval",
        type=float,
        default=10.0,
        help="状态输出间隔秒数，设为 0 可关闭（默认 10）",
    )
    parser.add_argument(
        "--injection-cooldown",
        type=float,
        default=3.0,
        help="不同游戏进程之间重新注入 DLL 的最短冷却秒数（默认 3）",
    )
    parser.add_argument(
        "--max-injections",
        type=int,
        default=3,
        help="同一个游戏进程最多注入几次（默认 3，失败后可重试）",
    )
    parser.add_argument(
        "--injection-retry-interval",
        type=float,
        default=60.0,
        help="同一个游戏进程两次注入之间的最短间隔秒数（默认 60）",
    )
    parser.add_argument(
        "--pipe-retries",
        type=int,
        default=2,
        help="复用已有管道时的尝试次数（默认 2）",
    )
    parser.add_argument(
        "--pipe-retry-delay",
        type=float,
        default=0.3,
        help="管道重连失败后的等待秒数（默认 0.3）",
    )
    parser.add_argument(
        "--injection-wait",
        type=float,
        default=1.0,
        help="DLL 注入后等待管道出现的秒数（默认 1.0）",
    )
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="只检查并显示配置，不连接游戏",
    )
    parser.add_argument(
        "--check-link",
        action="store_true",
        help="只做一次链路自检（游戏进程/DLL/管道归属），不注入、不改速度",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    setup_logging()

    config_path = (
        Path(args.config).expanduser().resolve()
        if args.config
        else (SCRIPT_DIR / "speedog.conf").resolve()
    )
    config = load_speedog_config(config_path, version=args.version)
    if config is None:
        if args.check_config or args.mode == "auto" or args.config:
            print(f"无法读取配置文件: {config_path}")
            return 1
        config = SpeedogConfig()
        config.version = normalize_game_version(args.version or "")

    # 命令行覆盖（监控程序启动变速器时会带上当前游戏版本/进程名）
    if args.process_name:
        config.process_name = args.process_name
    if args.arch:
        config.process_arch = args.arch.lower()
    if args.log:
        config.log_file_path = _resolve_path(args.log, Path.cwd())

    if args.speed <= 0:
        print("--speed 必须大于 0")
        return 1

    if args.check_config:
        print(f"Python: {sys.version.split()[0]} ({sys.executable})")
        print(f"psutil: {Path(psutil.__file__).resolve()}")
        print(f"win32file: {Path(win32file.__file__).resolve()}")
        print(f"xspeedhack: {Path(xsh.__file__).resolve()}")
        print(f"配置文件: {config_path}")
        print(f"游戏版本: {config.version}")
        print(f"游戏进程: {config.process_name} ({config.process_arch})")
        if config.version == "epic":
            install_dir = config.install_dir or _resolve_path(
                DEFAULT_EPIC_INSTALL_DIR, config_path.parent
            )
            exe = install_dir / config.process_name
            print(f"Epic 安装目录: {install_dir}")
            print(f"Epic 主程序: {exe} {'(存在)' if exe.is_file() else '(不存在，请核对文件名)'}")
            print("提示: 如果找不到游戏，用任务管理器确认 Epic 版实际进程名，")
            print("      然后改 speedog.conf 的 Epic_Process_Name 或 watchdog.conf 的 [Game] 段。")
        print(f"MAA 日志: {config.log_file_path or '未配置'}")
        print(f"监控间隔: {config.monitor_interval} 秒")
        print(f"节点规则: {len(config.speed_rules)} 条")
        for node_name, speed in config.speed_rules.items():
            print(f"  {node_name} => {speed}x")
        return 0

    if args.check_link:
        print(f"配置文件: {config_path}")
        print(f"游戏版本: {config.version}")
        print(f"游戏进程: {config.process_name} ({config.process_arch})")
        print(f"MAA 日志: {config.log_file_path or '未配置'}")
        GameSpeedController(
            config.process_name, config.process_arch
        ).probe_link()
        return 0

    mode = choose_mode(args.mode)
    if mode is None:
        return 0

    if mode == "auto":
        if not config.log_file_path:
            print("自动模式需要在 speedog.conf 中配置 Log_File_Path")
            return 1
        if not config.speed_rules:
            print("警告: 自动模式没有加载到任何节点规则，将不会自动变速。")

    app = SpeedhackApp(
        config=config,
        mode=mode,
        manual_speed=args.speed,
        status_interval=args.status_interval,
        injection_cooldown=args.injection_cooldown,
        pipe_connect_retries=args.pipe_retries,
        pipe_retry_delay=args.pipe_retry_delay,
        injection_wait=args.injection_wait,
        max_injection_attempts=args.max_injections,
        injection_retry_interval=args.injection_retry_interval,
    )
    return app.run()


if __name__ == "__main__":
    raise SystemExit(main())
