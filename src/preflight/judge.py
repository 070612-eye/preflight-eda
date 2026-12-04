"""判定层：把原始事实（Finding）变成有严重度、有中文说明的问题（Problem）。

**严重度由这里决定，大模型不参与定级。**

理由：如果让模型决定"这条算不算致命"，它一次幻觉就可能把"I2C 上拉没接"
说成"无影响"，而用户会信。定级必须是确定性的、可审计的。
模型只负责把已经定好级的事实**讲成人话**（见 explain.py）。

每个规则都自带一套兜底文案，所以在完全没有大模型的情况下，
报告依然是可读、可用的——这正是"降级不崩"的基础。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from .models import Finding, Problem, Severity

Bang = Callable[[Finding], str]


@dataclass(frozen=True)
class Rule:
    code: str
    severity: Severity | Callable[[Finding], Severity]
    title: Bang
    explain: Bang
    fix: Bang

    def resolve_severity(self, finding: Finding) -> Severity:
        return self.severity(finding) if callable(self.severity) else self.severity


# ---------------------------------------------------------------------------
# 规则表
# ---------------------------------------------------------------------------

RULES: dict[str, Rule] = {}


def rule(r: Rule) -> Rule:
    RULES[r.code] = r
    return r


# -- 板框 -------------------------------------------------------------------

rule(
    Rule(
        code="BOARD_OUTLINE_MISSING",
        severity=Severity.FATAL,
        title=lambda f: "缺少板框，板厂无法生产",
        explain=lambda f: (
            "PCB 里找不到板框（外形轮廓），也就没有「要切多大一块板」的信息。"
            "板厂收到这样的文件会直接拒单，或者按最外缘胡乱裁切，做出来的板子形状不对。"
        ),
        fix=lambda f: (
            "在 PCB 编辑器里切到『板框/Board Outline』层，用折线工具画一个闭合外框；"
            "或选中已有图形右键『转换为板框』。"
        ),
    )
)

rule(
    Rule(
        code="BOARD_OUTLINE_MULTIPLE",
        severity=Severity.YIELD,
        title=lambda f: f"存在 {f.facts.get('count', '多个')} 个板框",
        explain=lambda f: (
            "板厂只接受一个闭合的外框。多余的板框会被当成拼板或无效图形，"
            "轻则被要求返工改文件，重则切割路径错乱。"
        ),
        fix=lambda f: (
            "只保留最外圈那一个板框，删除其余；如果是拼板需求，请在拼板工具里做，"
            "不要在同一层叠多个外框。"
        ),
    )
)

# -- 位号 -------------------------------------------------------------------

rule(
    Rule(
        code="DUPLICATE_DESIGNATOR",
        severity=Severity.FATAL,
        title=lambda f: f"位号 {f.subject} 被 {f.facts.get('count', 2)} 个器件重复使用",
        explain=lambda f: (
            f"位号是原理图、PCB、BOM、贴片坐标之间的唯一连接键。"
            f"{f.subject} 重号后，贴片程序无法判断该给哪个位置贴哪颗料，"
            f"结果是其中一个位置贴错料或直接漏贴——而且是**必然发生**，不是概率问题。"
        ),
        fix=lambda f: (
            "在原理图里执行『标注/Annotate』重新分配位号；"
            f"或者手工把其中一个 {f.subject} 改成未使用的编号（如 {f.subject}_B）。"
            "改完重新同步到 PCB。"
        ),
    )
)

rule(
    Rule(
        code="MISSING_DESIGNATOR",
        severity=Severity.FATAL,
        title=lambda f: f"器件（{f.subject}）没有位号",
        explain=lambda f: (
            "没有位号的器件不会出现在 BOM 和贴片坐标文件里，"
            "板厂既买不到料，也不知道贴在哪。最终结果是这块器件被漏装，电路必然不通。"
        ),
        fix=lambda f: (
            "在原理图里给该器件补上位号（右键属性里填 Designator），"
            "或者执行全图『标注』让它自动获得编号，然后同步到 PCB。"
        ),
    )
)

rule(
    Rule(
        code="UNANNOTATED_DESIGNATOR",
        # 立项目标写明：仅"位号未分配"判影响良率，只有重号/缺号判致命。
        # 理由：未标注是一个正常的中间状态，嘉立创EDA 在导出时还会再拦一次；
        # 而重号/缺号是已经产生冲突，必然贴错或漏贴。
        severity=Severity.YIELD,
        title=lambda f: f"位号未标注：{f.subject}",
        explain=lambda f: (
            "这个器件还停留在器件库给的默认位号（末尾带问号），说明全图『标注』没做过。"
            "未标注的器件在导出 BOM 与贴片坐标文件时无法定位，贴片厂会直接报错或漏贴。"
        ),
        fix=lambda f: (
            "在原理图里执行『标注 / Annotate』（工具菜单），让它自动获得唯一编号，"
            "再把变更同步到 PCB。**打样前必须做这一步**。"
        ),
    )
)

# -- 封装 -------------------------------------------------------------------

rule(
    Rule(
        code="PIN_PAD_COUNT_MISMATCH",
        severity=Severity.FATAL,
        title=lambda f: (
            f"{f.subject} 的符号有 {f.facts.get('symbol_pins', '?')} 脚，"
            f"封装只有 {f.facts.get('footprint_pads', '?')} 个焊盘"
        ),
        explain=lambda f: (
            "符号与封装的引脚数对不上：多出来的引脚在 PCB 上没有落点，"
            "少掉的焊盘会让编号整体错位。这种板子画出来 DRC 可能都不报错，"
            "但焊上去一定不通，属于典型的『打回来才发现』的错。"
        ),
        fix=lambda f: (
            "确认该器件的实际封装型号（看数据手册的 Pin/Pad 数量），"
            "在器件属性里换成引脚数匹配的封装；"
            "如果封装是自己画的，补齐缺失焊盘或改正编号。"
        ),
    )
)

rule(
    Rule(
        code="FOOTPRINT_MISSING",
        severity=Severity.YIELD,
        title=lambda f: f"{f.subject} 引用的封装在工程里找不到",
        explain=lambda f: (
            "器件属性指向了一个封装 UUID，但工程里没有这个封装文档。"
            "常见于从别处复制器件、或封装库被清理过。导出制板文件时这个器件会缺失。"
        ),
        fix=lambda f: (
            "重新给该器件指定一个存在的封装（右键 → 封装 → 选择），"
            "或从器件库重新放置该器件。"
        ),
    )
)

# -- 未连接焊盘（严重度取决于器件规模）--------------------------------------


def _unconnected_severity(f: Finding) -> Severity:
    """两条判据：

    - 整个器件所有焊盘都悬空 -> 这个器件等于没接，必然失效 -> 致命
    - 焊盘总数 <= 4（电阻/电容/二极管这类两端或少数端器件），
      少接一个脚通常意味着电路断了 -> 致命
    - 引脚多的器件（IC），个别脚悬空可能是有意为之（NC）-> 先按影响良率处理
    """
    if f.facts.get("all_floating"):
        return Severity.FATAL
    if int(f.facts.get("total_pads") or 0) <= 4:
        return Severity.FATAL
    return Severity.YIELD


rule(
    Rule(
        code="UNCONNECTED_PAD",
        severity=_unconnected_severity,
        title=lambda f: (
            f"{f.subject} 的{'全部' if f.facts.get('all_floating') else '部分'}焊盘没有网络"
        ),
        explain=lambda f: (
            "这些焊盘在 PCB 上没有分配任何网络，等于电气上悬空。"
            "DRC 检查不出这种问题（没有对象可比对），但电路就是不通——"
            "『打完板焊完发现 I2C 不通，查两天发现是上拉电阻没接』就是这类错误。"
        ),
        fix=lambda f: (
            "回到原理图确认该器件是否真的需要连接；"
            "如果引脚确实不用，在原理图上给它加『不连接』标记（No Connect），"
            "让它成为显式设计意图；如果需要连接，补上连线并重新同步到 PCB。"
        ),
    )
)

# -- DRC --------------------------------------------------------------------

#: DRC 的 violation 里**没有严重度字段**（实测 4.1.123），只有 ruleName。
#:
#: 按规则名映射，分三档：
#:   Connection / Netlist            -> 电气连接层面错了，板子一定不通
#:   间距/物理/爬电/差分/拼板干涉     -> 可制造性或工艺问题，属良率范畴
#:   其余（未命中映射表）             -> 归「未分类」，**不静默丢弃**，
#:                                      严重度按影响良率计，报告显著标注并列出原始 ruleName
#:
#: 立项目标 2 明确要求「命中不到映射表的规则名单独归类为『未分类』」。
DRC_FATAL_RULES = {"connection error", "netlist error"}
DRC_YIELD_RULES = {
    "clearance error",
    "clearance error in the same footprint",
    "physical error",
    "differential pair error",
    "creepage error",
    "panel interference",
    "import changes",
}


def drc_rule_is_known(rule_name: str) -> bool:
    key = (rule_name or "").strip().lower()
    return key in DRC_FATAL_RULES or key in DRC_YIELD_RULES


def _drc_severity(f: Finding) -> Severity:
    rule = str(f.facts.get("rule_name") or "").strip().lower()
    return Severity.FATAL if rule in DRC_FATAL_RULES else Severity.YIELD


def _drc_title(f: Finding) -> str:
    rule = str(f.facts.get("rule_name") or "").strip()
    obj = f.subject or ""
    return f"DRC 违规：{rule or f.code}（{obj}）" if obj else f"DRC 违规：{rule or f.code}"


rule(
    Rule(
        code="DRC_VIOLATION",
        severity=_drc_severity,
        title=_drc_title,
        explain=lambda f: (
            f"编辑器 DRC 报出「{f.facts.get('rule_name') or '未知规则'}」违规。"
            "连接类与网表类违规意味着电气上就错了，做出来一定不通；"
            "间距/物理/爬电/差分等属可制造性问题，通常能被板厂工程审核挡下，"
            "但也可能造成返工或降良率。"
        ),
        fix=lambda f: (
            "在编辑器的 DRC 面板里定位该条（本报告的证据里带 globalIndex 与坐标），"
            "按提示调整走线/间距/规则后重跑 DRC。"
        ),
    )
)

rule(
    Rule(
        code="DRC_INCOMPLETE",
        severity=Severity.YIELD,
        title=lambda f: f"{f.subject} 的 DRC 结果不完整",
        explain=lambda f: (
            "DRC 有部分规则检查失败（failedItems > 0），说明这次检查没跑完。"
            "此时「没报错」不等于「没问题」——这是最容易被误读成通过的情况。"
        ),
        fix=lambda f: (
            "在编辑器里手动重跑一次 DRC，看底部面板是否提示规则加载失败；"
            "必要时恢复默认设计规则配置后重试。"
        ),
    )
)

rule(
    Rule(
        code="DRC_SCHEMATIC_FAILED",
        severity=Severity.YIELD,
        title=lambda f: "原理图 DRC 未通过",
        explain=lambda f: (
            "编辑器返回原理图 DRC 未通过，但没有提供明细（该接口只返回通过/不通过）。"
            "常见原因：引脚未连接、电源网络冲突、符号引脚与焊盘编号不匹配。"
        ),
        fix=lambda f: (
            "打开编辑器的原理图 DRC 面板逐条查看；"
            "本工具无法替代这一步，只能提前告诉你「要去看看」。"
        ),
    )
)


# ---------------------------------------------------------------------------
# 对外入口
# ---------------------------------------------------------------------------

_FALLBACK = Rule(
    code="__unknown__",
    severity=Severity.YIELD,
    title=lambda f: f"{f.code}：{f.subject}",
    explain=lambda f: f.detail,
    fix=lambda f: "请人工复核。",
)


def judge(finding: Finding) -> Problem:
    """把一条 Finding 判定成一个 Problem（使用规则兜底文案）。"""
    r = RULES.get(finding.code, _FALLBACK)
    problem = Problem(
        finding=finding,
        severity=r.resolve_severity(finding),
        title=r.title(finding),
        explain=r.explain(finding),
        fix=r.fix(finding),
        degraded=True,
        degrade_reason="未启用大模型（规则兜底文案）",
    )
    # DRC 规则名未命中映射表 -> 打「未分类」标签（不是严重度，只是提示）
    if finding.code == "DRC_VIOLATION":
        rule_name = str(finding.facts.get("rule_name") or "")
        if not drc_rule_is_known(rule_name):
            problem.labels.append("未分类")
            problem.title = f"未分类 DRC 规则：{rule_name or '(空)'}（{finding.subject}）"
    return problem


def judge_all(findings: list[Finding]) -> list[Problem]:
    return [judge(f) for f in findings]


def known_codes() -> list[str]:
    return sorted(RULES)
