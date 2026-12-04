"""核心数据模型。

三个对象贯穿全流程：

    Finding  —— 检查器从工程里"取到的事实"。纯机械，不含判断。
    Problem  —— Finding 经过判定层（严重度规则）和解释层（LLM 说人话）之后的结果。
    Report   —— 一次扫描的完整产物，可直接序列化成 JSON / HTML。

`Finding` 里带 `probe` / `command` / `response` 三件套，这就是"证据链"。
"""

from __future__ import annotations

import dataclasses
import datetime as _dt
import hashlib
import json
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Severity(str, Enum):
    """致命性分级。顺序即排序优先级。"""

    FATAL = "fatal"  # 致命：这板子做出来一定不能用
    YIELD = "yield"  # 影响良率/可制造性：能用但会返工或降良率
    HINT = "hint"  # 建议：不影响功能，影响可维护性

    @property
    def label(self) -> str:
        return {"fatal": "致命", "yield": "影响良率", "hint": "建议"}[self.value]

    @property
    def rank(self) -> int:
        return {"fatal": 0, "yield": 1, "hint": 2}[self.value]

    @property
    def emoji(self) -> str:
        return {"fatal": "🔴", "yield": "🟡", "hint": "⚪"}[self.value]


SEVERITY_ORDER = (Severity.FATAL, Severity.YIELD, Severity.HINT)


def utc_now_iso() -> str:
    """带本地时区的 ISO 时间戳。"""
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class Evidence:
    """一条结论的证据。

    `command` 是**可以直接复制到终端把这条结论重算一遍**的命令。
    `source` 说明取证走的是哪条后端：file（直接读 .eprj3）或 cli（调编辑器）。
    """

    source: str  # "file" | "cli" | "snapshot"
    probe: str  # 探针名，例如 "designator" / "drc"
    command: str  # 可复现命令
    locator: dict[str, Any] = field(default_factory=dict)  # 定位信息：文件 / 文档 / 行号
    response_excerpt: Any = None  # 探针返回的原始片段（截断后）
    payload_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = dataclasses.asdict(self)
        if self.response_excerpt is not None and not self.payload_sha256:
            raw = json.dumps(self.response_excerpt, ensure_ascii=False, sort_keys=True)
            d["payload_sha256"] = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return d


@dataclass
class Finding:
    """检查器产出的一条原始事实（未经严重度判定、未解释）。"""

    check: str  # 检查器 id，例如 "designator"
    code: str  # 规则码，例如 "DUPLICATE_DESIGNATOR"
    subject: str  # 被检对象：位号 / 网络名 / 文档名
    detail: str  # 机器可读的短描述（英文 key-value 风格也行）
    facts: dict[str, Any] = field(default_factory=dict)
    evidence: Evidence | None = None

    def key(self) -> str:
        """稳定标识，用于去重和"两次扫描结果是否一致"的比对。"""
        return f"{self.check}:{self.code}:{self.subject}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "check": self.check,
            "code": self.code,
            "subject": self.subject,
            "detail": self.detail,
            "facts": self.facts,
            "evidence": self.evidence.to_dict() if self.evidence else None,
        }


@dataclass
class Problem:
    """判定 + 解释之后的一条问题。"""

    finding: Finding
    severity: Severity
    title: str  # 一行中文标题
    explain: str  # 中文说明：这意味着什么
    fix: str  # 修复建议
    degraded: bool = False  # True 表示 LLM 未参与，文案由规则模板兜底
    degrade_reason: str = ""
    #: 模型认为应当升级到哪一级。**只作展示，不改变 severity**。
    #: 立项目标里写明「模型可以提出建议升级，但没有改判权」，实现必须一致。
    model_suggestion: "Severity | None" = None
    #: 附加标签，例如 DRC 规则名未命中映射表时的「未分类」。
    #: 「未分类」不是严重度，只是提示该规则未被识别，不能被静默丢弃。
    labels: list[str] = field(default_factory=list)

    @property
    def has_disagreement(self) -> bool:
        """规则判定与模型建议是否不一致（报告双轨展示用）。"""
        return self.model_suggestion is not None and self.model_suggestion != self.severity

    @property
    def code(self) -> str:
        return self.finding.code

    @property
    def subject(self) -> str:
        return self.finding.subject

    @property
    def facts(self) -> dict[str, Any]:
        """便捷访问底层事实，测试与报告模板都会用到。"""
        return self.finding.facts

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "subject": self.subject,
            "severity": self.severity.value,
            "severity_label": self.severity.label,
            "model_suggestion": (
                self.model_suggestion.value if self.model_suggestion else None
            ),
            "has_disagreement": self.has_disagreement,
            "labels": list(self.labels),
            "title": self.title,
            "explain": self.explain,
            "fix": self.fix,
            "degraded": self.degraded,
            "degrade_reason": self.degrade_reason,
            "check": self.finding.check,
            "detail": self.finding.detail,
            "facts": self.finding.facts,
            "evidence": self.finding.evidence.to_dict() if self.finding.evidence else None,
        }


@dataclass
class SkippedCheck:
    """因环境限制而跳过的检查项。必须出现在报告里，不能静默吞掉。"""

    check: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"check": self.check, "reason": self.reason}


@dataclass
class Report:
    """一次扫描的完整结果。"""

    project_path: str
    project_name: str
    generated_at: str = field(default_factory=utc_now_iso)
    tool_version: str = ""
    mode: str = "file"  # file | cli | snapshot
    duration_s: float = 0.0
    problems: list[Problem] = field(default_factory=list)
    skipped: list[SkippedCheck] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    def sorted_problems(self) -> list[Problem]:
        return sorted(
            self.problems,
            key=lambda p: (p.severity.rank, p.finding.check, p.finding.subject),
        )

    def counts(self) -> dict[str, int]:
        c = {s.value: 0 for s in SEVERITY_ORDER}
        for p in self.problems:
            c[p.severity.value] += 1
        return c

    def degraded_count(self) -> int:
        return sum(1 for p in self.problems if p.degraded)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project": {"path": self.project_path, "name": self.project_name},
            "generated_at": self.generated_at,
            "tool_version": self.tool_version,
            "mode": self.mode,
            "duration_s": round(self.duration_s, 3),
            "counts": self.counts(),
            "stats": self.stats,
            "skipped": [s.to_dict() for s in self.skipped],
            "problems": [p.to_dict() for p in self.sorted_problems()],
        }

    def findings_signature(self) -> list[str]:
        """用于一致性校验：同一工程、同一模式，两次扫描签名必须一致。"""
        return sorted(p.finding.key() for p in self.problems)


# ---------------------------------------------------------------------------
# 轻量 schema 校验：替代 pydantic，保持零依赖
# ---------------------------------------------------------------------------

LLM_FIELDS = ("severity", "title", "explain", "fix")


def validate_llm_explanation(obj: Any) -> dict[str, str]:
    """校验大模型返回的解释对象。

    只接受严格的四字段结构，多余字段丢弃、缺字段抛错、类型不对抛错。
    这是防"模型幻觉"的第一道闸。
    """
    from .errors import SchemaError

    if not isinstance(obj, dict):
        raise SchemaError(f"解释结果必须是 JSON 对象，实际是 {type(obj).__name__}")

    missing = [k for k in LLM_FIELDS if k not in obj]
    if missing:
        raise SchemaError(f"缺少字段：{', '.join(missing)}")

    out: dict[str, str] = {}
    limits = {"severity": 16, "title": 80, "explain": 600, "fix": 400}
    for k in LLM_FIELDS:
        v = obj[k]
        if not isinstance(v, str):
            raise SchemaError(f"字段 {k} 必须是字符串，实际是 {type(v).__name__}")
        v = v.strip()
        if not v:
            raise SchemaError(f"字段 {k} 不能为空")
        if len(v) > limits[k]:
            v = v[: limits[k]]
        out[k] = v

    if out["severity"] not in {s.value for s in Severity}:
        raise SchemaError(
            f"severity 必须是 fatal/yield/hint 之一，实际是 {out['severity']!r}"
        )
    return out
