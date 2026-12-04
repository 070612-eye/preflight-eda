"""测试案例 4：大模型容错（schema 校验 + 只升不降 + 降级不崩）。

这一组测试是本项目「AI 参与但系统仍可复现」的证明：

- 模型返回格式合法 -> 采纳
- 模型返回一坨垃圾 -> 该条降级为规则文案，**严重度不变**，程序不崩
- 模型想把致命说成没事 -> 拒绝，保留致命
- 模型想把警告升级为致命 -> 允许
- 整套扫描里所有条目都失败 -> 报告仍然完整产出
"""

from __future__ import annotations

import json
import unittest

from preflight.explain import Explainer
from preflight.judge import judge
from preflight.models import Finding, Severity
from preflight.providers import MockProvider

from .helpers import fixture, scan_fixture
from preflight.eprj3 import Project


def _good(severity: str = "yield", title: str = "R1 上拉未连接") -> str:
    return json.dumps(
        {
            "severity": severity,
            "title": title,
            "explain": "R1 是 SDA 的上拉电阻，2 脚悬空会让 I2C 总线无法拉高。",
            "fix": "在原理图里把 R1 的 2 脚连到 3V3，然后同步到 PCB。",
        },
        ensure_ascii=False,
    )


class ExplainerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = Project.load(fixture("unconnected"))

    def _fatal_problem(self):
        """构造一条规则的致命问题（用于测"不允许降级"）。"""
        f = Finding(
            check="unconnected",
            code="UNCONNECTED_PAD",
            subject="R1",
            detail="R1 全部焊盘没有网络",
            facts={"total_pads": 2, "all_floating": True, "floating_count": 2},
        )
        p = judge(f)
        self.assertEqual(p.severity, Severity.FATAL)
        return p

    def _yield_problem(self):
        """构造一条规则的"影响良率"问题（用于测"允许升级"）。"""
        f = Finding(
            check="unconnected",
            code="UNCONNECTED_PAD",
            subject="U9",
            detail="U9 有 1/8 个焊盘没有网络",
            facts={"total_pads": 8, "all_floating": False, "floating_count": 1},
        )
        p = judge(f)
        self.assertEqual(p.severity, Severity.YIELD)
        return p

    # -- 正常路径 -----------------------------------------------------------

    def test_valid_response_is_applied(self) -> None:
        provider = MockProvider(responses=[_good("fatal", "R1 上拉没接")])
        explainer = Explainer(self.project, provider)
        problem = self._fatal_problem()

        explainer.run([problem])

        self.assertFalse(problem.degraded)
        self.assertEqual(problem.title, "R1 上拉没接")
        self.assertIn("I2C", problem.explain)
        self.assertEqual(problem.severity, Severity.FATAL)
        self.assertEqual(explainer.stats.explained, 1)

    # -- 坏数据 -------------------------------------------------------------

    def test_garbage_response_degrades_without_crash(self) -> None:
        provider = MockProvider(responses=["对不起，我无法回答这个问题。"])
        explainer = Explainer(self.project, provider)
        problem = self._fatal_problem()
        original_title = problem.title

        explainer.run([problem])  # 不得抛异常

        self.assertTrue(problem.degraded, "模型返回垃圾时必须标记为降级")
        self.assertIn("SchemaError", problem.degrade_reason)
        self.assertEqual(problem.title, original_title, "降级后应保留规则兜底文案")
        self.assertEqual(problem.severity, Severity.FATAL, "降级不得改变严重度")
        self.assertEqual(explainer.stats.degraded, 1)

    def test_missing_field_is_rejected(self) -> None:
        bad = json.dumps({"severity": "fatal", "title": "缺字段"}, ensure_ascii=False)
        provider = MockProvider(responses=[bad])
        explainer = Explainer(self.project, provider)
        problem = self._fatal_problem()

        explainer.run([problem])

        self.assertTrue(problem.degraded)
        self.assertIn("缺少字段", problem.degrade_reason)

    def test_illegal_severity_value_is_rejected(self) -> None:
        bad = _good("super-critical")
        provider = MockProvider(responses=[bad])
        explainer = Explainer(self.project, provider)
        problem = self._fatal_problem()

        explainer.run([problem])

        self.assertTrue(problem.degraded)
        self.assertIn("severity", problem.degrade_reason)

    def test_markdown_fence_is_tolerated(self) -> None:
        """模型爱把 JSON 包在 ```json 里，要能容忍。"""
        fenced = "好的，这是结果：\n```json\n" + _good("fatal") + "\n```\n"
        provider = MockProvider(responses=[fenced])
        explainer = Explainer(self.project, provider)
        problem = self._fatal_problem()

        explainer.run([problem])

        self.assertFalse(problem.degraded, f"应容忍围栏，实际降级原因：{problem.degrade_reason}")

    # -- 定级纪律 -----------------------------------------------------------

    def test_model_cannot_downgrade_fatal(self) -> None:
        provider = MockProvider(responses=[_good("hint", "没什么影响")])
        explainer = Explainer(self.project, provider)
        problem = self._fatal_problem()

        explainer.run([problem])

        self.assertEqual(problem.severity, Severity.FATAL, "模型无权把致命降级为建议")

    def test_model_suggestion_does_not_change_severity(self) -> None:
        """立项目标：模型可以提「建议升级为致命」，但**没有改判权**。

        最终严重度仍以规则判定为准，报告双轨展示。
        旧的实现会真的把 severity 改成 FATAL —— 那是与立项书冲突的，已修正。
        """
        provider = MockProvider(responses=[_good("fatal", "这个脚其实是主供电")])
        explainer = Explainer(self.project, provider)
        problem = self._yield_problem()

        explainer.run([problem])

        self.assertEqual(
            problem.severity, Severity.YIELD, "规则判定为影响良率，模型无权改判"
        )
        self.assertEqual(
            problem.model_suggestion, Severity.FATAL, "模型建议应被记录下来用于双轨展示"
        )
        self.assertTrue(problem.has_disagreement, "双轨不一致应可被报告识别")

    def test_model_cannot_downgrade_either(self) -> None:
        """降级同样无权：规则判致命，模型说"建议" → 严重度仍是致命。"""
        provider = MockProvider(responses=[_good("hint", "没什么影响")])
        explainer = Explainer(self.project, provider)
        problem = self._fatal_problem()

        explainer.run([problem])

        self.assertEqual(problem.severity, Severity.FATAL)
        self.assertEqual(problem.model_suggestion, Severity.HINT)
        self.assertTrue(problem.has_disagreement)

    # -- 整体不崩 -----------------------------------------------------------

    def test_all_explanations_fail_report_still_works(self) -> None:
        report = scan_fixture(
            "unconnected",
            only=["unconnected"],
            provider=MockProvider(responses=["完全不是 JSON"]),
        )
        self.assertTrue(report.problems, "所有解释都失败时，结论仍必须存在")
        self.assertEqual(report.degraded_count(), len(report.problems))
        self.assertEqual(report.counts()["fatal"], 2, "严重度不受模型失败影响")

    def test_no_provider_still_complete(self) -> None:
        report = scan_fixture("unconnected", only=["unconnected"], provider=None)
        self.assertEqual(report.degraded_count(), len(report.problems))
        for p in report.problems:
            self.assertTrue(p.title)
            self.assertTrue(p.explain)
            self.assertTrue(p.fix)


if __name__ == "__main__":
    unittest.main()
