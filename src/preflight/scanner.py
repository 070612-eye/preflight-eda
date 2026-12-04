"""扫描编排：把解析、检查、判定、解释、汇总串成一条流水线。

它只负责"顺序"和"上下文"，具体能力都在各模块里。
这样 `preflight scan` 的命令行代码才能保持很薄。
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Iterable

from . import __version__
from .collectors import ALL_CHECKS, get_check
from .collectors.base import CheckContext, run_check
from .eprj3 import Project
from .errors import CliNotAvailableError, ProjectParseError
from .explain import Explainer
from .judge import judge_all
from .models import Report, SkippedCheck
from .providers import Provider
from .session import LcedaCli, find_executable


def resolve_mode(requested: str) -> tuple[str, str]:
    """决定用哪个后端，返回 (mode, 说明)。"""
    requested = (requested or "auto").strip().lower()
    if requested == "file":
        return "file", "按参数强制使用文件后端"

    exe = find_executable()
    if requested == "cli":
        if not exe:
            raise CliNotAvailableError(
                "指定了 --mode cli，但找不到 lceda-pro。"
                "请安装嘉立创EDA专业版桌面客户端，或用 --mode file。"
            )
        return "cli", f"使用 CLI 后端（{exe}）"

    # auto
    if exe:
        return "cli", f"自动选择 CLI 后端（{exe}）"
    return "file", "未检测到 lceda-pro，自动退回文件后端"


def scan(
    project_arg: str | Path,
    *,
    only: Iterable[str] | None = None,
    mode: str = "auto",
    provider: Provider | None = None,
    cli_exe: str | None = None,
) -> Report:
    started = time.perf_counter()

    project = Project.load(project_arg)
    resolved_mode, mode_note = resolve_mode(mode)

    cli: LcedaCli | None = None
    session_id: str | None = None
    skipped: list[SkippedCheck] = []

    if resolved_mode == "cli":
        try:
            cli = LcedaCli(cli_exe)
            # 直接 open 目标工程，拿到属于它的 session。
            # 注意两点：
            #   1. 不能靠 doctor 的 connected 判断——那只说明 bridge 存在
            #      （可能是别的窗口），并不代表我们拿到了可用 session。
            #   2. 必须传**绝对路径**：编辑器进程的工作目录不是我们的工程目录，
            #      相对路径会导致窗口打开但没有加载工程。
            index = (Path(project.root) / f"{project.name}.eprj3").resolve()
            target = index if index.exists() else Path(project.root).resolve()
            session_id = cli.open(target)
        except Exception as exc:  # noqa: BLE001
            # CLI 起不来 -> 退回文件后端，但必须在报告里说明
            skipped.append(
                SkippedCheck(
                    "drc",
                    f"CLI 后端不可用，已退回文件后端：{type(exc).__name__}: {exc}",
                )
            )
            resolved_mode = "file"
            cli = None
            session_id = None

    ctx = CheckContext(
        project=project,
        project_arg=str(project_arg),
        mode=resolved_mode,
        cli_available=resolved_mode == "cli",
        extra={"session_id": session_id, "cli": cli},
    )

    selected = list(only) if only else [c.check_id for c in ALL_CHECKS]
    unknown = [c for c in selected if get_check(c) is None]
    if unknown:
        raise ValueError(
            f"未知检查项：{', '.join(unknown)}；可选：{', '.join(c.check_id for c in ALL_CHECKS)}"
        )

    findings = []
    checks_run: list[str] = []
    check_timings: dict[str, float] = {}

    for collector in ALL_CHECKS:
        if collector.check_id not in selected:
            continue
        outcome = run_check(collector, ctx)
        checks_run.append(collector.check_id)
        check_timings[collector.check_id] = round(outcome.duration_s, 4)
        if outcome.skipped:
            skipped.append(SkippedCheck(collector.check_id, outcome.skipped_reason))
            continue
        if outcome.failed:
            skipped.append(
                SkippedCheck(collector.check_id, f"执行失败：{outcome.error}")
            )
            continue
        findings.extend(outcome.findings)

    if cli is not None and session_id:
        cli.close(session_id, destroy=True)

    # 同一个检查项可能被跳过多次（回退时一次、检查器自身一次），去重保留首条
    deduped: list[SkippedCheck] = []
    seen_checks: set[str] = set()
    for s in skipped:
        if s.check in seen_checks:
            continue
        seen_checks.add(s.check)
        deduped.append(s)
    skipped = deduped

    problems = judge_all(findings)
    explainer = Explainer(project, provider)
    problems = explainer.run(problems)

    duration = time.perf_counter() - started

    check_meta = dict(ctx.extra.get("check_meta") or {})

    report = Report(
        project_path=str(project_arg),
        project_name=project.name,
        tool_version=__version__,
        mode=resolved_mode,
        duration_s=duration,
        problems=problems,
        skipped=skipped,
        stats={
            "mode_note": mode_note,
            "checks_run": checks_run,
            "check_timings": check_timings,
            "explain": explainer.stats.to_dict(),
            "documents": project.doc_type_counts(),
            "records": project.record_type_counts(),
            "components": {
                "schematic": len(project.schematic_components()),
                "pcb": len(project.pcb_components()),
                "annotation_excluded": len(project.annotation_components()),
            },
            "parse_warnings": [w.to_dict() for w in project.warnings[:20]],
            "parse_warning_count": len(project.warnings),
            "check_meta": check_meta,
        },
    )
    return report


__all__ = ["scan", "resolve_mode", "ProjectParseError"]
