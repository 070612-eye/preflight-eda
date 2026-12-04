"""检查器的公共基类与工具。

一个检查器只需要实现两件事：

    check_id / title          —— 它是谁
    collect(project, ctx)     —— 返回 list[Finding]，或抛出 CheckSkipped

框架会负责：捕获异常、把异常转成报告里的「跳过」条目、收集耗时。
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ..eprj3 import Project
from ..errors import CheckSkipped
from ..models import Evidence, Finding


#: 报告中绝对路径的占位符。
#:
#: 立项目标 11：报告内嵌的可复现命令**不得包含用户绝对路径、账号目录或任何密钥**，
#: 统一使用仓库相对路径或占位符——否则公开仓库会泄露本地目录结构。
PROJECT_PLACEHOLDER = "<PROJECT>"


def display_project_arg(arg: str) -> str:
    """把工程路径转成可以安全写进报告的形态。

    相对路径原样保留（这样命令仍然可直接运行，我们的样张都是这种）；
    绝对路径替换为占位符，避免泄露 `C:\\Users\\<用户名>\\...` 这类信息。

    注意：Windows 上 `Path("/home/x").is_absolute()` 是 False（没有盘符），
    但它明显是 rooted path，同样不能进报告。所以要额外检查前导分隔符与盘符。
    """
    if not arg:
        return PROJECT_PLACEHOLDER
    text = str(arg)
    try:
        path = Path(text)
    except (TypeError, ValueError):
        return PROJECT_PLACEHOLDER

    looks_absolute = (
        path.is_absolute()
        or bool(path.drive)
        or text.startswith(("/", "\\", "~"))
    )
    if looks_absolute:
        return PROJECT_PLACEHOLDER
    return text.replace("\\", "/")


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
        shown = display_project_arg(self.project_arg)
        return f'preflight scan "{shown}" --only {check_id} --json --no-llm'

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
