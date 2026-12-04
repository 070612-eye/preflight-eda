"""解释层：让大模型把「已经定好级的结构化事实」讲成人话。

三条铁律（也是本项目的核心设计声明）：

1. **严重度不由模型决定。** 模型可以建议「更严重」，但**不能**把致命降级成建议。
   降级只发生在一种情况下：模型自己失败了——这时退回规则兜底文案，并显式标注
   `degraded=True`，报告里会显示「未解读」。
2. **模型输出必须过 schema 校验。** 字段缺失、类型不对、枚举越界一律拒收。
3. **模型失败不能拖垮报告。** 单条失败只影响那一条，其余照常。

这三点合起来，就是"AI 参与但系统仍然可复现"的实现方式。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from .eprj3 import Project
from .errors import ProviderError, SchemaError
from .models import Problem, Severity, validate_llm_explanation
from .providers import Provider

#: 单条解释最多尝试几次（首次 + 一次带纠正提示的重试）。
#: 模型输出有抖动，一次失败就降级会让「合法率」变成运气指标。
MAX_ATTEMPTS = 2

SYSTEM_PROMPT = """你是一名有十年经验的硬件工程师，正在帮同行解读一份 PCB 工程体检报告。
你的读者是电子专业的学生和初级工程师，他们能看懂术语，但没时间逐条查资料。

要求：
1. 只输出一个 JSON 对象，不要任何解释性文字，不要 markdown 代码块围栏。
2. JSON 必须有且只有这四个字段：severity、title、explain、fix。
3. severity 只能取 "fatal" / "yield" / "hint" 三个值之一。
   - fatal：板子做出来一定不能用
   - yield：能用，但会返工、降良率或增加成本
   - hint：不影响功能，影响可维护性
4. title 用一句话说清"哪里错了"（不超过 30 字）。
5. explain 说清"这个错在电路上意味着什么后果"，要具体，不要套话。
6. fix 给出可操作的修改步骤，最好指明在软件的哪个界面操作。
7. 不要编造你从上下文里看不到的器件参数。信息不足时就说信息不足。
"""


@dataclass
class ExplainStats:
    total: int = 0
    explained: int = 0
    degraded: int = 0
    escalated: int = 0
    provider: str = ""
    model: str = ""
    errors: list[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.errors is None:
            self.errors = []

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "explained": self.explained,
            "degraded": self.degraded,
            # 规则判定与模型建议不一致的条数（只作展示，不改变判定）
            "disagreed": self.escalated,
            "provider": self.provider,
            "model": self.model,
            "errors": self.errors[:10],
        }


_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL)


def _extract_json(text: str) -> dict[str, Any]:
    """从模型输出里抠出第一个 JSON 对象。

    实测踩到的坑：模型经常返回「JSON + 一堆后续解释」或「两个 JSON 拼在一起」。
    早期实现取第一个 `{` 到最后一个 `}`，遇到后面还有内容时反而必然失败
    （`Extra data: line 1 column N`）。

    正确做法是用 `JSONDecoder.raw_decode`：它只解析开头那个完整的 JSON 值，
    后面的内容直接忽略。再配合逐个 `{` 位置尝试，能容忍前面有废话。
    """
    text = (text or "").strip()
    if not text:
        raise SchemaError("模型返回空内容")

    # 先试 markdown 围栏里的内容
    m = _FENCE_RE.search(text)
    candidates = [m.group(1)] if m else []
    candidates.append(text)

    decoder = json.JSONDecoder()
    for chunk in candidates:
        start = chunk.find("{")
        while start != -1:
            try:
                obj, _end = decoder.raw_decode(chunk, start)
            except json.JSONDecodeError:
                start = chunk.find("{", start + 1)
                continue
            if isinstance(obj, dict):
                return obj
            start = chunk.find("{", start + 1)

    raise SchemaError(f"模型返回里找不到合法 JSON 对象：{text[:200]}")


class Explainer:
    """把 Problem 列表补上人话解释。"""

    def __init__(
        self,
        project: Project | None,
        provider: Provider | None = None,
        max_context_neighbors: int = 6,
    ) -> None:
        self.project = project
        self.provider = provider
        self.max_context_neighbors = max_context_neighbors
        self._cache: dict[str, dict[str, str]] = {}
        self.stats = ExplainStats(
            provider=getattr(provider, "name", "") if provider else "",
            model=getattr(provider, "model", "") if provider else "",
        )

    # -- 对外 ---------------------------------------------------------------

    def run(self, problems: list[Problem]) -> list[Problem]:
        self.stats.total = len(problems)
        for problem in problems:
            if self.provider is None:
                problem.degraded = True
                problem.degrade_reason = "未启用大模型（规则兜底文案）"
                self.stats.degraded += 1
                continue
            self._explain_one(problem)
        return problems

    # -- 内部 ---------------------------------------------------------------

    def _explain_one(self, problem: Problem) -> None:
        key = problem.finding.key()
        if key in self._cache:
            self._apply(problem, self._cache[key], from_cache=True)
            return

        # 模型输出有抖动：偶尔漏字段或多了废话。给一次带纠正提示的重试，
        # 这既提升产物质量，也让「合法率」反映真实可用性而不是运气。
        last_reason = ""
        for attempt in range(MAX_ATTEMPTS):
            try:
                prompt = self._build_user_prompt(problem)
                if attempt > 0:
                    prompt += (
                        "\n\n注意：上一次返回不符合要求（" + last_reason + "）。"
                        "请只输出一个 JSON 对象，必须且只能包含 "
                        "severity / title / explain / fix 四个字段，"
                        "severity 只能取 fatal、yield、hint 之一。"
                    )
                raw = self.provider.complete(  # type: ignore[union-attr]
                    SYSTEM_PROMPT, prompt
                )
                data = validate_llm_explanation(_extract_json(raw))
            except (ProviderError, SchemaError) as exc:
                last_reason = f"{type(exc).__name__}: {exc}"
                continue
            except Exception as exc:  # noqa: BLE001 —— 模型层任何异常都不能拖垮报告
                last_reason = f"未知异常 {type(exc).__name__}: {exc}"
                continue

            self._cache[key] = data
            self._apply(problem, data, from_cache=False)
            return

        # 重试用尽 -> 降级为规则兜底文案，结论与严重度不变
        problem.degraded = True
        problem.degrade_reason = last_reason or "模型未返回可用结果"
        self.stats.degraded += 1
        self.stats.errors.append(f"{problem.code}/{problem.subject}: {last_reason}")

    def _apply(self, problem: Problem, data: dict[str, str], *, from_cache: bool) -> None:
        suggested = Severity(data["severity"])

        # 立项目标：「最终严重度只由确定性规则决定。模型可以提出建议升级为致命，
        # 但没有改判权；报告双轨展示。」
        # 因此这里**只记录建议，绝不修改 problem.severity**。
        # 漏报比误报危险，虚报同样会稀释「致命」这个标签——两个方向都不交给模型。
        problem.model_suggestion = suggested
        if suggested != problem.severity:
            self.stats.escalated += 1

        problem.title = data["title"]
        problem.explain = data["explain"]
        problem.fix = data["fix"]
        problem.degraded = False
        problem.degrade_reason = ""
        self.stats.explained += 1

    def _build_user_prompt(self, problem: Problem) -> str:
        f = problem.finding
        ctx = {
            "工程名": self.project.name if self.project else "(多模型评测)",
            "器件总数": len(self.project.components()) if self.project else 0,
            "问题类型": f.code,
            "检查项": f.check,
            "涉及对象": f.subject,
            "机器描述": f.detail,
            "事实": _trim_facts(f.facts),
            "规则初判严重度": problem.severity.value,
            "规则兜底解释": problem.explain,
            "周边拓扑": self._neighbor_context(f),
        }
        return (
            "下面是一条工程体检问题。请按系统提示的格式输出 JSON。\n\n"
            + json.dumps(ctx, ensure_ascii=False, indent=2)
        )

    def _neighbor_context(self, finding) -> list[dict[str, Any]]:
        """找出与该问题器件共享网络的邻近器件，给模型一点上下文。"""
        if self.project is None:
            return []
        facts = finding.facts or {}
        designator = str(facts.get("designator") or finding.subject or "")
        own_nets = set()
        own_id = str(facts.get("component_id") or "")

        comps = self.project.pcb_components()
        by_id = {c.cid: c for c in comps}
        target = by_id.get(own_id)
        if target is None and designator:
            for c in comps:
                if c.designator == designator:
                    target = c
                    break
        if target is None:
            return []

        pads = self.project.pads_of_component(target)
        own_nets = {n for n in pads.values() if n}
        if not own_nets:
            return []

        neighbours: list[dict[str, Any]] = []
        for other in comps:
            if other.cid == target.cid:
                continue
            other_pads = self.project.pads_of_component(other)
            shared = own_nets & {n for n in other_pads.values() if n}
            if not shared:
                continue
            neighbours.append({
                "位号": other.designator or other.cid,
                "器件": other.device_name,
                "共享网络": sorted(shared),
            })
            if len(neighbours) >= self.max_context_neighbors:
                break

        ctx: list[dict[str, Any]] = [{
            "本器件": {
                "位号": target.designator or target.cid,
                "器件": target.device_name,
                "已连接网络": {p: n for p, n in sorted(pads.items()) if n},
            }
        }]
        if neighbours:
            ctx.append({"共网络的邻近器件": neighbours})
        return ctx


def _trim_facts(facts: dict[str, Any], max_list: int = 12) -> dict[str, Any]:
    """截断过长的列表，控制 prompt 体积。"""
    out: dict[str, Any] = {}
    for k, v in (facts or {}).items():
        if isinstance(v, list) and len(v) > max_list:
            out[k] = v[:max_list] + [f"...共 {len(v)} 项"]
        else:
            out[k] = v
    return out
