"""回归测试：真实编辑器生成的工程（fixtures/real_blank）。

这个样本由**嘉立创EDA专业版 4.1.123 的 CLI 真实创建**（`dmt_Project.createProject`），
不是手写的。它的价值在于：能挡住"只在自造样本上跑得通"的假阳性。

它校准出了三个真实格式差异，本文件逐条锁死：

1. 文件**最后一行没有结尾的 `|`** —— 早期正则会把整行丢掉
2. **A4 图框本身是一条 COMPONENT 记录**（`Drawing-Symbol_A4`）—— 不排除就会
   把每个工程都误报"器件没有位号"
3. 空 PCB 里没有任何 POLY —— 板框缺失应当被正确报出
"""

from __future__ import annotations

import unittest

from preflight.collectors import ALL_CHECKS
from preflight.eprj3 import Project
from preflight.judge import judge
from preflight.models import Severity
from preflight.scanner import scan

from .helpers import fixture


class RealProjectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.root = fixture("real_blank")
        cls.project = Project.load(cls.root)

    def test_parses_without_warnings(self) -> None:
        """真实文件的写法（末行缺 `|`、空负载 `|||`）都必须能解析。"""
        self.assertEqual(
            self.project.warnings,
            [],
            f"真实工程不应产生解析警告：{[w.to_dict() for w in self.project.warnings]}",
        )

    def test_finds_design_files(self) -> None:
        suffixes = {p.suffix.lower() for p in self.project.files}
        self.assertIn(".esch2", suffixes)
        self.assertIn(".epcb2", suffixes)

    def test_documents_recognised(self) -> None:
        doc_types = self.project.doc_type_counts()
        for expected in ("SCH_PAGE", "PCB", "SYMBOL", "DEVICE", "BLOB"):
            self.assertIn(expected, doc_types, f"缺少文档类型 {expected}：{doc_types}")

    def test_sheet_frame_is_excluded(self) -> None:
        """A4 图框是装饰件，不能算器件。"""
        annotations = self.project.annotation_components()
        self.assertEqual(len(annotations), 1, "应识别出 1 个装饰件（A4 图框）")
        self.assertIn("Drawing-Symbol", annotations[0].device_name)
        self.assertEqual(
            self.project.schematic_components(), [], "排除装饰件后不应剩下任何器件"
        )

    def test_frame_does_not_trigger_missing_designator(self) -> None:
        """这是最关键的回归点：图框没有位号，但不该被报成"缺位号"。"""
        report = scan(self.root, only=["designator"], mode="file")
        codes = [p.code for p in report.problems]
        self.assertNotIn(
            "MISSING_DESIGNATOR", codes, f"图框被误报成缺位号：{codes}"
        )

    def test_empty_pcb_reports_missing_outline_as_fatal(self) -> None:
        report = scan(self.root, only=["board_outline"], mode="file")
        self.assertEqual(len(report.problems), 1)
        self.assertEqual(report.problems[0].code, "BOARD_OUTLINE_MISSING")
        self.assertEqual(report.problems[0].severity, Severity.FATAL)

    def test_full_file_scan_is_clean_apart_from_outline(self) -> None:
        report = scan(self.root, mode="file")
        codes = {p.code for p in report.problems}
        self.assertEqual(
            codes, {"BOARD_OUTLINE_MISSING"},
            f"空工程除板框外不应报别的问题：{codes}",
        )

    def test_drc_without_editor_is_skipped_not_passed(self) -> None:
        report = scan(self.root, mode="file")
        skipped = {s.check for s in report.skipped}
        self.assertIn("drc", skipped)


class DrcSeverityMappingTests(unittest.TestCase):
    """DRC 的 violation 没有 severity 字段，靠 ruleName 映射，这里锁死规则。"""

    def _finding(self, rule_name: str):
        from preflight.models import Finding

        return Finding(
            check="drc",
            code="DRC_VIOLATION",
            subject="R1",
            detail="test",
            facts={"rule_name": rule_name},
        )

    def test_connection_error_is_fatal(self) -> None:
        self.assertEqual(judge(self._finding("Connection Error")).severity, Severity.FATAL)

    def test_netlist_error_is_fatal(self) -> None:
        self.assertEqual(judge(self._finding("Netlist Error")).severity, Severity.FATAL)

    def test_clearance_error_is_yield(self) -> None:
        self.assertEqual(
            judge(self._finding("Clearance Error")).severity, Severity.YIELD
        )

    def test_unknown_rule_defaults_to_yield(self) -> None:
        self.assertEqual(
            judge(self._finding("Some New Rule")).severity, Severity.YIELD
        )


class CheckRegistryTests(unittest.TestCase):
    def test_all_checks_have_unique_ids(self) -> None:
        ids = [c.check_id for c in ALL_CHECKS]
        self.assertEqual(len(ids), len(set(ids)), f"检查器 id 重复：{ids}")

    def test_expected_checks_registered(self) -> None:
        ids = {c.check_id for c in ALL_CHECKS}
        self.assertEqual(
            ids, {"board_outline", "designator", "footprint", "unconnected", "drc"}
        )


if __name__ == "__main__":
    unittest.main()
