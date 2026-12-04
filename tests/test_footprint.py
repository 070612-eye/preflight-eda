"""测试案例 2：符号引脚数 vs 封装焊盘数。

这是"DRC 查不出、但一定炸板"的典型错误，也是本项目最想证明的价值点：
规则检查能抓到人眼容易漏的结构性错配。
"""

from __future__ import annotations

import unittest

from preflight.models import Severity

from .helpers import problems_of, scan_fixture


class PinPadCountTests(unittest.TestCase):
    def test_mismatch_detected_with_exact_numbers(self) -> None:
        report = scan_fixture("pin_mismatch", only=["footprint"])

        problems = problems_of(report, "PIN_PAD_COUNT_MISMATCH")
        self.assertEqual(len(problems), 1, "应检出 1 个封装错配器件")
        p = problems[0]
        self.assertEqual(p.subject, "U2")
        self.assertEqual(p.facts["symbol_pins"], 8)
        self.assertEqual(p.facts["footprint_pads"], 6)
        self.assertEqual(p.facts["delta"], 2)
        self.assertEqual(p.severity, Severity.FATAL)
        # 证据里要能看到具体的引脚/焊盘记录，方便人工复核
        excerpt = p.finding.evidence.response_excerpt
        self.assertEqual(len(excerpt["pin_records"]), 8)
        self.assertEqual(len(excerpt["pad_records"]), 6)

    def test_matched_devices_are_not_reported(self) -> None:
        """同一个板里的 U1/R1/C1 是匹配的，不应被误报。"""
        report = scan_fixture("pin_mismatch", only=["footprint"])
        subjects = {p.subject for p in report.problems}
        self.assertEqual(subjects, {"U2"}, f"误报了匹配的器件：{subjects}")

    def test_clean_board_all_match(self) -> None:
        report = scan_fixture("clean", only=["footprint"])
        self.assertEqual(report.problems, [], "干净板所有器件封装都应匹配")


if __name__ == "__main__":
    unittest.main()
