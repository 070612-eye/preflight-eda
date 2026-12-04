"""检查器的公共基类与工具。

一个检查器只需要实现两件事：

    check_id / title          —— 它是谁
    collect(project, ctx)     —— 返回 list[Finding]，或抛出 CheckSkipped

框架会负责：捕获异常、把异常转成报告里的「跳过」条目、收集耗时。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..eprj3 import Project
from ..errors import CheckSkipped
from ..models import Evidence, Finding


@dataclass
class CheckContext:
    """检查器运行时上下文。"""

    project: Project
    project_arg: str  # 用户在命令行里给的原样路径，用于拼可复现命令
    mode: str = "file"  # file | cli
    cli_available: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def evidence_command(self, check_id: str) -> str:
        """生成一条可复现的命令（不带 LLM，保证确定性）。"""
        return f'preflight scan "{self.project_arg}" --only {check_id} --json --no-llm'

    def make_evidence(
        self,
        check_id: str,
        probe: str,
        locator: dict[str, Any],
        response_excerpt: Any,
        source: str | None = None,
    ) -> Evidence:
        return Evidence(
            source=source or self.mode,
            probe=probe,
            command=self.evidence_command(check_id),
            locator=locator,
            response_excerpt=response_excerpt,
        )


@dataclass
class CheckOutcome:
    """单个检查器的执行结果。"""

    check_id: str
    title: str
    findings: list[Finding] = field(default_factory=list)
    skipped_reason: str = ""
    duration_s: float = 0.0
    error: str = ""

    @property
    def skipped(self) -> bool:
        return bool(self.skipped_reason)

    @property
    def failed(self) -> bool:
        return bool(self.error)


class Collector(Protocol):
    check_id: str
    title: str

    def collect(self, project: Project, ctx: CheckContext) -> list[Finding]: ...


_REGISTRY: dict[str, Collector] = {}


def register(collector: Collector) -> Collector:
    _REGISTRY[collector.check_id] = collector
    return collector


def run_check(collector: Collector, ctx: CheckContext) -> CheckOutcome:
    """执行一个检查器，把任何异常都收敛成结果对象。

    这是「错误隔离」规则的落地点：单个检查器无论抛什么，都不会中断扫描。
    """
    outcome = CheckOutcome(check_id=collector.check_id, title=collector.title)
    started = time.perf_counter()
    try:
        outcome.findings = collector.collect(ctx.project, ctx)
    except CheckSkipped as exc:
        outcome.skipped_reason = str(exc)
    except Exception as exc:  # noqa: BLE001 —— 故意兜底，错误隔离是设计目标
        outcome.error = f"{type(exc).__name__}: {exc}"
    finally:
        outcome.duration_s = time.perf_counter() - started
    return outcome
