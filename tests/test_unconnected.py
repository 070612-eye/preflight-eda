"""测试案例 3：未连接焊盘（悬空脚）。

这是"打完板、焊完、发现 I2C 不通"这类事故的根因。
关键断言：
- 部分悬空 与 全部悬空 要能区分（影响严重度判定）
- 悬空焊盘号要精确列出
- 已连接的焊盘及其网络要一起给出，方便判断"这个脚该不该连"
"""

from __future__ import annotations

import unittest

from preflight.models import Severity

from .helpers import problems_of, scan_fixture


class UnconnectedPadTests(unittest.TestCase):
    def test_partial_floating_pads(self) -> None:
        report = scan_fixture("unconnected", only=["unconnected"])

        r1 = [p for p in problems_of(report, "UNCONNECTED_PAD") if p.subject == "R1"]
        self.assertEqual(len(r1), 1, "R1 应报未连接")
        p = r1[0]
        self.assertEqual(p.facts["floating_pads"], ["2"])
        self.assertEqual(p.facts["floating_count"], 1)
        self.assertFalse(p.facts["all_floating"])
        self.assertEqual(p.facts["connected"], {"1": "3V3"})
        # 两脚器件少接一个脚 = 电路断了 -> 致命
        self.assertEqual(p.severity, Severity.FATAL)

    def test_all_pads_floating(self) -> None:
        report = scan_fixture("unconnected", only=["unconnected"])

        c1 = [p for p in problems_of(report, "UNCONNECTED_PAD") if p.subject == "C1"]
        self.assertEqual(len(c1), 1)
        p = c1[0]
        self.assertTrue(p.facts["all_floating"], "C1 两个脚都悬空，应标记 all_floating")
        self.assertEqual(p.facts["floating_count"], p.facts["total_pads"])
        self.assertEqual(p.severity, Severity.FATAL)
        self.assertIn("全部", p.title)

    def test_connected_components_not_reported(self) -> None:
        report = scan_fixture("unconnected", only=["unconnected"])
        subjects = {p.subject for p in report.problems}
        self.assertEqual(subjects, {"R1", "C1"}, f"U1/R2 是连好的，不该报：{subjects}")

    def test_clean_board_no_floating(self) -> None:
        report = scan_fixture("clean", only=["unconnected"])
        self.assertEqual(report.problems, [])


class BoardOutlineTests(unittest.TestCase):
    """顺带覆盖板框检查（最便宜也最该先查的一项）。"""

    def test_clean_board_has_outline(self) -> None:
        report = scan_fixture("clean", only=["board_outline"])
        self.assertEqual(report.problems, [])

    def test_missing_outline_is_fatal(self) -> None:
        # pin_mismatch 样本带板框；这里直接构造一个无板框场景
        from preflight.collectors.board_outline import BoardOutlineCheck
        from preflight.collectors.base import CheckContext
        from preflight.eprj3 import Project

        from .helpers import fixture

        project = Project.load(fixture("clean"))
        for doc in project.documents_of("PCB"):
            doc.records = [r for r in doc.records if r.type != "POLY"]

        ctx = CheckContext(project=project, project_arg="fixtures/clean", mode="file")
        findings = BoardOutlineCheck().collect(project, ctx)
        self.assertEqual(len(findings), 1)
        self.assertEqual(findings[0].code, "BOARD_OUTLINE_MISSING")

        from preflight.judge import judge

        self.assertEqual(judge(findings[0]).severity, Severity.FATAL)


if __name__ == "__main__":
    unittest.main()
