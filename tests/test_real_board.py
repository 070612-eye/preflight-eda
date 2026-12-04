"""回归测试：用**真实客户端**造出来的板子（含器件与注入缺陷）。

这两个样本不是手写的，而是：

    python tools/make_real_board.py --name ... --faults

流程是——通过 `lceda-pro invoke` 让编辑器自己打开工程、从系统库搜真实器件
（0603WAF1001T5E / CC0603KRX7R9BB104 / NE555，都带 LCSC 编号）、放置、标注位号、
保存；然后 `--faults` 在文件层面注入三类已知缺陷。

它们的作用是挡住"只在自造样本上跑得通"。之前正是靠这块板子，才发现并修正了
三个真实结构假设错误：

  1. 器件实例上的 `Designator` / `Footprint` 属性常常是 null，
     真正的定义在 `DEVICE` 文档的 `META.attributes` 里
  2. 器件名应取 DEVICE 文档标题（或 partId 前缀），不是那个 uuid
  3. 未标注的位号形如 `R?`，既不是空字符串，也不该算重号
"""

from __future__ import annotations

import unittest

from preflight.eprj3 import Project
from preflight.models import Severity
from preflight.scanner import scan

from .helpers import fixture


class RealCleanBoardTests(unittest.TestCase):
    """一块真实、干净、已标注的板子 —— 不应该有任何误报。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = fixture("PreFlightReal_Clean")
        cls.project = Project.load(cls.root)

    def test_parses_without_warnings(self) -> None:
        self.assertEqual(
            self.project.warnings, [],
            f"真实工程不应产生解析警告：{[w.to_dict() for w in self.project.warnings]}",
        )

    def test_components_are_recognised(self) -> None:
        comps = self.project.schematic_components()
        self.assertEqual(len(comps), 4, f"应有 4 个真实器件，实际 {len(comps)}")
        self.assertEqual(
            sorted(c.designator for c in comps), ["C1", "R1", "R2", "U1"]
        )

    def test_device_name_comes_from_device_document(self) -> None:
        """器件名必须是器件型号，不能是 uuid。"""
        names = {c.device_name for c in self.project.schematic_components()}
        self.assertIn("0603WAF1001T5E", names)
        self.assertIn("NE555", names)
        for name in names:
            self.assertFalse(
                len(name) == 16 and name.isalnum(),
                f"器件名看起来像 uuid：{name}",
            )

    def test_footprints_resolve_through_device(self) -> None:
        """封装要通过 DEVICE 文档解析出来，不能误报 FOOTPRINT_MISSING。"""
        for comp in self.project.schematic_components():
            self.assertTrue(
                comp.footprint_uuid, f"{comp.designator} 没解析出封装 uuid"
            )
            doc = self.project.footprint_doc_for(comp)
            self.assertIsNotNone(doc, f"{comp.designator} 的封装文档找不到")

    def test_symbol_pin_counts(self) -> None:
        counts = {}
        for comp in self.project.schematic_components():
            sym = self.project.symbol_doc_for(comp)
            counts[comp.designator] = len(sym.of_type("PIN")) if sym else 0
        self.assertEqual(counts, {"R1": 2, "R2": 2, "C1": 2, "U1": 8})

    def test_only_board_outline_is_reported(self) -> None:
        report = scan(self.root, mode="file")
        codes = sorted(p.code for p in report.problems)
        self.assertEqual(
            codes, ["BOARD_OUTLINE_MISSING"],
            f"干净的真实板只该报缺板框，实际报了：{codes}",
        )

    def test_annotation_component_excluded(self) -> None:
        self.assertEqual(len(self.project.annotation_components()), 1)
        self.assertIn(
            "Drawing-Symbol", self.project.annotation_components()[0].device_name
        )


class RealFaultyBoardTests(unittest.TestCase):
    """同一块板子注入三类缺陷后，三种检查必须各自命中。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.root = fixture("PreFlightReal_Faults")
        cls.report = scan(cls.root, mode="file")
        cls.codes = {p.code for p in cls.report.problems}

    def test_duplicate_designator_detected(self) -> None:
        dups = [p for p in self.report.problems if p.code == "DUPLICATE_DESIGNATOR"]
        self.assertTrue(dups, "注入了两个 R1，未检出重号")
        self.assertEqual(dups[0].subject, "R1")
        self.assertEqual(dups[0].facts["count"], 2)
        self.assertEqual(dups[0].severity, Severity.FATAL)

    def test_unannotated_designator_detected(self) -> None:
        """位号被清空后会回落到器件默认值 `C?`，应报"未标注"而不是"没有位号"。

        严重度按立项书口径为**影响良率**：未标注是正常的中间状态，
        而重号/缺号才是必然冲突（那两条才是致命）。
        """
        unannotated = [
            p for p in self.report.problems if p.code == "UNANNOTATED_DESIGNATOR"
        ]
        self.assertTrue(unannotated, "注入的空位号未检出")
        self.assertEqual(unannotated[0].severity, Severity.YIELD)
        self.assertIn("?", unannotated[0].facts["designator_raw"])

    def test_pin_pad_mismatch_detected(self) -> None:
        mismatch = [
            p for p in self.report.problems if p.code == "PIN_PAD_COUNT_MISMATCH"
        ]
        self.assertTrue(mismatch, "注入了 2 脚符号 / 8 焊盘封装，未检出")
        facts = mismatch[0].facts
        self.assertEqual(facts["symbol_pins"], 2)
        self.assertEqual(facts["footprint_pads"], 8)
        self.assertEqual(mismatch[0].severity, Severity.FATAL)

    def test_exactly_expected_fault_set(self) -> None:
        """不该有意外的问题类型——多余的类型意味着误报。"""
        expected = {
            "BOARD_OUTLINE_MISSING",
            "DUPLICATE_DESIGNATOR",
            "UNANNOTATED_DESIGNATOR",
            "PIN_PAD_COUNT_MISMATCH",
        }
        self.assertEqual(self.codes, expected, f"问题集合不符：{self.codes}")

    def test_every_finding_has_evidence(self) -> None:
        for p in self.report.problems:
            ev = p.finding.evidence
            self.assertIsNotNone(ev, f"{p.code} 缺少证据")
            self.assertIn("preflight scan", ev.command)
            self.assertTrue(ev.response_excerpt, f"{p.code} 证据里没有返回摘要")


if __name__ == "__main__":
    unittest.main()
