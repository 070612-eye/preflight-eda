"""测试公用工具。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from preflight.models import Report, Severity
from preflight.scanner import scan

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURES = PROJECT_ROOT / "fixtures"
RUN_PY = PROJECT_ROOT / "run.py"

ALL_FILE_CHECKS = ["board_outline", "designator", "footprint", "unconnected"]


def fixture(name: str) -> Path:
    path = FIXTURES / name
    if not path.exists():
        raise FileNotFoundError(
            f"测试样本不存在：{path}\n请先运行：python fixtures/make_fixtures.py"
        )
    return path


def scan_fixture(name: str, only: list[str] | None = None, provider=None) -> Report:
    return scan(
        fixture(name),
        only=only or ALL_FILE_CHECKS,
        mode="file",
        provider=provider,
    )


def codes(report: Report) -> list[str]:
    return [p.code for p in report.problems]


def problems_of(report: Report, code: str):
    return [p for p in report.problems if p.code == code]


def findings_sorted(report: Report) -> list[tuple[str, str, str]]:
    return sorted((p.finding.check, p.code, p.subject) for p in report.problems)


def severity_of(report: Report, code: str) -> list[Severity]:
    return [p.severity for p in report.problems if p.code == code]


def run_cli(*args: str) -> subprocess.CompletedProcess:
    """以子进程方式调用 run.py，验证「用户照着证据里的命令敲」真的能跑。"""
    return subprocess.run(
        [sys.executable, str(RUN_PY), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(PROJECT_ROOT),
        timeout=180,
    )


def run_cli_json(*args: str) -> dict:
    proc = run_cli(*args)
    if proc.returncode != 0:
        raise AssertionError(
            f"CLI 退出码 {proc.returncode}\n"
            f"stdout:\n{proc.stdout[:2000]}\nstderr:\n{proc.stderr[:2000]}"
        )
    text = proc.stdout.strip()
    if not text:
        raise AssertionError(f"CLI 没有输出 JSON。stderr:\n{proc.stderr[:2000]}")
    return json.loads(text)
