"""多模型兼容性评测。

比赛明确写着：「使用同一作品版本和同一组测试样例验证不同厂商，
只统计实测通过的厂商，同一家只计一次。实测通过的厂商越多，兼容性加分越多。」

所以这一块的目标很朴素：**用同一份用例、同一段提示词、同一套校验，跑遍各家模型，
把结果如实记下来。**

判定一条用例「通过」需要同时满足：
    1. 模型输出能过 schema 校验（结构合法，四字段齐全，severity 枚举合法）
    2. severity 落在该用例允许的集合里
    3. 解释文本里出现了要求的关键词（证明它真的读懂了，而不是套模板）

用法：
    preflight bench --providers deepseek,qwen,zhipu --out benchmark/results
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .eprj3 import Project
from .explain import Explainer
from .judge import judge
from .models import Finding
from .providers import Provider


@dataclass
class CaseResult:
    case_id: str
    passed: bool
    schema_ok: bool
    severity_ok: bool
    keywords_ok: bool
    severity: str = ""
    title: str = ""
    duration_s: float = 0.0
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "passed": self.passed,
            "schema_ok": self.schema_ok,
            "severity_ok": self.severity_ok,
            "keywords_ok": self.keywords_ok,
            "severity": self.severity,
            "title": self.title,
            "duration_s": round(self.duration_s, 3),
            "reason": self.reason,
        }


@dataclass
class ProviderResult:
    provider: str          # 展示名，如「智谱 GLM」
    model: str
    key: str = ""          # 预设键，如 zhipu（用于复现命令与文件名，不能用中文标签）
    cases: list[CaseResult] = field(default_factory=list)
    total_duration_s: float = 0.0
    error: str = ""

    @property
    def passed(self) -> int:
        return sum(1 for c in self.cases if c.passed)

    @property
    def schema_rate(self) -> float:
        if not self.cases:
            return 0.0
        return sum(1 for c in self.cases if c.schema_ok) / len(self.cases)

    @property
    def pass_rate(self) -> float:
        if not self.cases:
            return 0.0
        return self.passed / len(self.cases)

    @property
    def avg_duration_s(self) -> float:
        if not self.cases:
            return 0.0
        return sum(c.duration_s for c in self.cases) / len(self.cases)

    @property
    def verified(self) -> bool:
        """是否判定为「该厂商验证通过」。

        口径对齐立项书：
          - 目标 6：模型直出结构化输出合法率 ≥19/20（= 95%）
          - 目标 7：实测通过（用例层面不能大面积失败）
        立项书写的是 ≥19/20 而不是 20/20，因为模型输出本身有抖动；
        要求 100% 会把「通过」变成运气游戏。
        """
        return bool(self.cases) and self.schema_rate >= 0.95 and self.pass_rate >= 0.90

    def to_dict(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "key": self.key,
            "model": self.model,
            "verified": self.verified,
            "passed": self.passed,
            "total": len(self.cases),
            "pass_rate": round(self.pass_rate, 4),
            "schema_rate": round(self.schema_rate, 4),
            "avg_duration_s": round(self.avg_duration_s, 3),
            "total_duration_s": round(self.total_duration_s, 3),
            "error": self.error,
            "cases": [c.to_dict() for c in self.cases],
        }


def load_cases(path: Path) -> list[dict[str, Any]]:
    cases: list[dict[str, Any]] = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}:{lineno} 不是合法 JSON：{exc}") from exc
        if not obj.get("id"):
            raise ValueError(f"{path}:{lineno} 缺少 id")
        cases.append(obj)
    return cases


def _build_problem(case: dict[str, Any]):
    finding = Finding(
        check=str(case.get("check") or "bench"),
        code=str(case["code"]),
        subject=str(case.get("subject") or case["id"]),
        detail=str(case.get("detail") or ""),
        facts=case.get("facts") or {},
    )
    return judge(finding)


def run_case(
    provider: Provider,
    project: Project,
    case: dict[str, Any],
) -> CaseResult:
    problem = _build_problem(case)
    explainer = Explainer(project, provider)

    started = time.perf_counter()
    try:
        explainer.run([problem])
    except Exception as exc:  # noqa: BLE001
        return CaseResult(
            case_id=case["id"], passed=False, schema_ok=False,
            severity_ok=False, keywords_ok=False,
            reason=f"调用异常：{type(exc).__name__}: {exc}",
            duration_s=time.perf_counter() - started,
        )
    elapsed = time.perf_counter() - started

    schema_ok = not problem.degraded
    allowed = [str(s).lower() for s in (case.get("expect_severity_one_of") or [])]
    severity_ok = (not allowed) or (problem.severity.value in allowed)
    keywords = [str(k) for k in (case.get("expect_keywords") or [])]
    haystack = f"{problem.title}\n{problem.explain}\n{problem.fix}".lower()
    # 关键词是「出现其一即可」：不同模型措辞差异大，要求全中会让评测变成
    # 对文风的考核而不是对理解力的考核。
    keywords_ok = (not keywords) or any(k.lower() in haystack for k in keywords)

    reason = ""
    if not schema_ok:
        reason = problem.degrade_reason
    elif not severity_ok:
        reason = f"severity={problem.severity.value}，期望 {allowed}"
    elif not keywords_ok:
        reason = f"未出现任一期望关键词：{keywords}"

    return CaseResult(
        case_id=case["id"],
        passed=schema_ok and severity_ok and keywords_ok,
        schema_ok=schema_ok,
        severity_ok=severity_ok,
        keywords_ok=keywords_ok,
        severity=problem.severity.value,
        title=problem.title,
        duration_s=elapsed,
        reason=reason,
    )


def run_provider(
    provider: Provider,
    project: Project,
    cases: list[dict[str, Any]],
    key: str = "",
) -> ProviderResult:
    result = ProviderResult(provider=provider.name, model=provider.model, key=key)
    started = time.perf_counter()
    for case in cases:
        result.cases.append(run_case(provider, project, case))
    result.total_duration_s = time.perf_counter() - started
    return result


def render_markdown(results: list[ProviderResult]) -> str:
    verified = sum(1 for r in results if r.verified)
    lines = [
        "# 多模型兼容性实测结果",
        "",
        "同一作品版本 + 同一组测试用例 + 同一套 schema 校验。",
        "「验证通过」= schema 合法率 ≥19/20（95%）且 用例通过率 ≥90%。",
        "阈值对齐立项书目标 6——要求 20/20 会把「通过」变成运气游戏。",
        "",
        f"**实测通过的厂商：{verified} / {len(results)}**",
        "",
        "| 厂商 | 模型 | 验证通过 | 通过/总数 | 通过率 | schema 合法率 | 平均耗时 |",
        "|---|---|:---:|---:|---:|---:|---:|",
    ]
    for r in results:
        lines.append(
            f"| {r.provider} | {r.model} | {'✅' if r.verified else '❌'} | "
            f"{r.passed}/{len(r.cases)} | {r.pass_rate:.0%} | "
            f"{r.schema_rate:.0%} | {r.avg_duration_s:.2f}s |"
        )
    lines.append("")

    for r in results:
        fails = [c for c in r.cases if not c.passed]
        if not fails:
            continue
        lines.append(f"## {r.provider} / {r.model} 未通过用例")
        lines.append("")
        for c in fails:
            lines.append(f"- `{c.case_id}`：{c.reason}")
        lines.append("")

    if verified:
        lines.append("## 复现命令")
        lines.append("")
        lines.append("```bash")
        for r in results:
            key = r.key or r.provider.lower().replace(" ", "")
            lines.append(f"# {r.provider} {r.model}")
            lines.append(f"preflight bench --providers {key}")
        lines.append("```")
        lines.append("")
    return "\n".join(lines)


def write_results(
    results: list[ProviderResult],
    out_dir: Path,
    cases_path: Path,
) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}

    for r in results:
        safe = (r.key or r.provider).lower().replace(" ", "_")
        path = out_dir / f"{safe}.json"
        path.write_text(
            json.dumps(r.to_dict(), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        written[safe] = path

    summary = out_dir / "RESULTS.md"
    summary.write_text(render_markdown(results), encoding="utf-8", newline="\n")
    written["summary"] = summary
    return written
