"""嘉立创EDA CLI 会话层。

CLI 的本质是「往正在运行的编辑器里注入一段 JavaScript」，所以：

- 必须先有编辑器窗口（`open` 会顺手开一个）
- 每条命令走本地 bridge，返回统一 JSON 信封 `{ok, value, logs, durationMs}`
- 只认最外层 `ok`

这一层把上述细节全部包住，向上只暴露 `open / invoke / close` 三个动作。
找不到可执行文件时抛 `CliNotAvailableError`，调用方据此把检查标记为「跳过」
而不是「失败」——跳过和失败必须区分，否则报告会撒谎。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import CliNotAvailableError, InvokeError

IS_WINDOWS = sys.platform.startswith("win")

# 国内版 / 国际版可执行文件名
EXE_NAMES = ("lceda-pro", "easyeda-pro")

CANDIDATE_PATHS = [
    r"C:\Program Files\lceda-pro\lceda-pro.exe",
    r"C:\Program Files\EasyEDA-Pro\easyeda-pro.exe",
    r"C:\Program Files (x86)\lceda-pro\lceda-pro.exe",
    r"C:\Program Files (x86)\EasyEDA-Pro\easyeda-pro.exe",
    "/Applications/EasyEDA Pro.app/Contents/MacOS/easyeda-pro",
    "/usr/bin/lceda-pro",
    "/usr/local/bin/lceda-pro",
    "/opt/lceda-pro/lceda-pro",
]


@dataclass
class InvokeResult:
    ok: bool
    value: Any = None
    logs: list[Any] = field(default_factory=list)
    duration_ms: float = 0.0
    error: dict[str, Any] | None = None
    raw: dict[str, Any] = field(default_factory=dict)


def _windows_install_locations() -> list[str]:
    """从注册表的卸载项里找出嘉立创EDA的安装目录。

    比写死一堆候选路径可靠：用户把客户端装到 D 盘、改过安装目录都能找到。
    """
    if not IS_WINDOWS:
        return []
    try:
        import winreg  # type: ignore[import-not-found]
    except ImportError:  # pragma: no cover
        return []

    roots = [
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE,
         r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_CURRENT_USER,
         r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]

    out: list[str] = []
    for hive, path in roots:
        try:
            with winreg.OpenKey(hive, path) as key:
                count = winreg.QueryInfoKey(key)[0]
                for i in range(count):
                    try:
                        sub_name = winreg.EnumKey(key, i)
                        with winreg.OpenKey(key, sub_name) as sub:
                            def _q(name: str) -> str:
                                try:
                                    return str(winreg.QueryValueEx(sub, name)[0])
                                except OSError:
                                    return ""

                            display = _q("DisplayName")
                            upper = display.upper()
                            hit = (
                                "LCEDA" in upper
                                or "EASYEDA" in upper
                                or "嘉立创EDA" in display
                                or "立创EDA" in display
                            )
                            if hit:
                                loc = _q("InstallLocation").strip()
                                if loc:
                                    out.append(loc)
                    except OSError:
                        continue
        except OSError:
            continue
    return out


def _exe_in_dir(directory: str | Path) -> str | None:
    """在目录（含一层子目录）里找可执行文件。"""
    base = Path(directory)
    if not base.exists():
        return None
    for name in EXE_NAMES:
        direct = base / f"{name}.exe"
        if direct.exists():
            return str(direct)
    for name in EXE_NAMES:
        for candidate in base.glob(f"*/{name}.exe"):
            return str(candidate)
    return None


def find_executable() -> str | None:
    """按 环境变量 -> PATH -> 注册表安装目录 -> 常见安装路径 的顺序找 CLI。"""
    override = os.environ.get("PREFLIGHT_LCEDA_EXE", "").strip()
    if override and Path(override).exists():
        return override

    for name in EXE_NAMES:
        found = shutil.which(name)
        if found:
            return found

    # 注册表里记录的真实安装目录（用户可能装在 D 盘等任意位置）
    for loc in _windows_install_locations():
        found = _exe_in_dir(loc)
        if found:
            return found

    local_appdata = os.environ.get("LOCALAPPDATA", "")
    extra = []
    if local_appdata:
        extra = [
            str(Path(local_appdata) / "Programs" / "lceda-pro"),
            str(Path(local_appdata) / "Programs" / "EasyEDA-Pro"),
        ]

    for candidate in extra:
        found = _exe_in_dir(candidate)
        if found:
            return found

    for candidate in CANDIDATE_PATHS:
        if candidate and Path(candidate).exists():
            return candidate
    return None


class LcedaCli:
    """对 `lceda-pro` 的薄封装。"""

    def __init__(self, exe: str | None = None) -> None:
        self.exe = exe or find_executable()
        if not self.exe:
            raise CliNotAvailableError(
                "找不到嘉立创EDA专业版命令行客户端（lceda-pro / easyeda-pro）。\n"
                "请确认：\n"
                "  1. 已安装『嘉立创EDA专业版』**桌面客户端**（不是网页版），版本 4.1.60+\n"
                "  2. 或通过环境变量 PREFLIGHT_LCEDA_EXE 指定可执行文件路径"
            )

    # -- 底层 ---------------------------------------------------------------

    def _run(self, args: list[str], timeout: float = 120.0) -> dict[str, Any]:
        cmd = [self.exe, *args]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                timeout=timeout,
                check=False,
            )
        except FileNotFoundError as exc:  # pragma: no cover - 环境相关
            raise CliNotAvailableError(f"无法执行 {self.exe}：{exc}") from exc
        except subprocess.TimeoutExpired as exc:
            raise InvokeError(f"命令超时（{timeout}s）：{' '.join(cmd)}") from exc

        stdout = proc.stdout.decode("utf-8", errors="replace").strip()
        stderr = proc.stderr.decode("utf-8", errors="replace").strip()
        if not stdout:
            raise InvokeError(
                f"命令没有输出 JSON。\n退出码 {proc.returncode}\nstderr: {stderr[:800]}"
            )
        try:
            return json.loads(stdout)
        except json.JSONDecodeError as exc:
            raise InvokeError(
                f"输出不是合法 JSON（可能版本不匹配）。\n原始输出头：{stdout[:500]}"
            ) from exc

    # -- 高层动作 -----------------------------------------------------------

    def doctor(self) -> dict[str, Any]:
        return self._run(["doctor"], timeout=60)

    def version(self) -> str:
        raw = self._run(["--help"], timeout=60)
        # --help 不走 JSON 信封，这里只在上层做容错
        return str(raw.get("value") or "")

    def open(self, project: Path | str | None = None, headless: bool | None = None) -> str:
        args = ["open"]
        if project is not None:
            args += ["--path", str(project)]
        if headless:
            args += ["--headless", "true"]
        env = self._run(args)
        if not env.get("ok"):
            raise InvokeError(f"open 失败：{env.get('error')}")
        session = (env.get("value") or {}).get("sessionId")
        if not session:
            raise InvokeError(f"open 没有返回 sessionId：{env}")
        return str(session)

    def invoke(
        self,
        session: str,
        code: str | None = None,
        code_file: Path | str | None = None,
        timeout_ms: int = 60_000,
        args: dict[str, Any] | None = None,
    ) -> InvokeResult:
        """执行一段 JS。

        新版 CLI 默认已放开权限；旧版需要 `--ext-uuid eda`。
        这里先按新版试，失败且像权限问题时自动补 `--ext-uuid eda` 重试一次。

        `args` 会被序列化成 JSON 传给探针，探针里用 `__CLI__.args` 读取。
        """
        base = ["invoke", "--session", session, "--timeout", str(timeout_ms)]
        if args is not None:
            base += ["--args", json.dumps(args, ensure_ascii=False)]
        if code_file is not None:
            base += ["--code-file", str(code_file)]
        else:
            base += ["--code", code or "return null;"]

        env = self._run(base, timeout=timeout_ms / 1000 + 30)
        result = self._to_result(env)
        if result.ok:
            return result

        msg = json.dumps(result.error or {}, ensure_ascii=False).lower()
        if any(k in msg for k in ("permission", "ext", "authoriz", "权限")):
            retry = self._run(base + ["--ext-uuid", "eda"], timeout=timeout_ms / 1000 + 30)
            return self._to_result(retry)
        return result

    def close(self, session: str, destroy: bool = True) -> None:
        args = ["session", "close", "--session", session]
        if destroy:
            args.append("--destroy")
        try:
            self._run(args, timeout=60)
        except Exception:  # noqa: BLE001 —— 关闭失败不应影响主流程
            pass

    @staticmethod
    def _to_result(env: dict[str, Any]) -> InvokeResult:
        return InvokeResult(
            ok=bool(env.get("ok")),
            value=env.get("value"),
            logs=env.get("logs") or [],
            duration_ms=float(env.get("durationMs") or 0.0),
            error=env.get("error"),
            raw=env,
        )


def probe_script(name: str) -> Path:
    """返回内置探针脚本的路径。"""
    path = Path(__file__).resolve().parent / "probes" / f"{name}.js"
    if not path.exists():
        raise InvokeError(f"内置探针不存在：{path}")
    return path
