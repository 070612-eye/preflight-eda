"""测试案例 1：位号重号与缺号。

位号是原理图/PCB/BOM/贴片坐标的唯一连接键，重号和缺号都会让板子直接废掉，
所以这两条规则必须是致命级，且必须精确报出是哪个位号。
"""

from __future__ import annotations

import unittest

from preflight.models import Severity

from .helpers import codes, problems_of, scan_fixture


class DesignatorTests(unittest.TestCase):
    def test_duplicate_designator_detected(self) -> None:
        report = scan_fixture("dup_refdes", only=["designator"])

        dups = problems_of(report, "DUPLICATE_DESIGNATOR")
        self.assertEqual(len(dups), 1, f"应检出 1 组重号，实际 {len(dups)}：{codes(report)}")
        dup = dups[0]
        self.assertEqual(dup.subject, "R1")
        self.assertEqual(dup.facts["count"], 2)
        self.assertEqual(dup.severity, Severity.FATAL)
        self.assertEqual(len(dup.facts["component_ids"]), 2)

    def test_missing_designator_detected(self) -> None:
        report = scan_fixture("dup_refdes", only=["designator"])

        missing = problems_of(report, "MISSING_DESIGNATOR")
        self.assertEqual(len(missing), 1, f"应检出 1 个缺号器件，实际 {len(missing)}")
        self.assertEqual(missing[0].severity, Severity.FATAL)
        self.assertIn("C-0603", missing[0].subject)

    def test_clean_board_has_no_designator_problems(self) -> None:
        report = scan_fixture("clean", only=["designator"])
        self.assertEqual(codes(report), [], f"干净板不应报位号问题：{codes(report)}")

    def test_every_problem_carries_evidence(self) -> None:
        report = scan_fixture("dup_refdes", only=["designator"])
        self.assertTrue(report.problems)
        for p in report.problems:
            ev = p.finding.evidence
            self.assertIsNotNone(ev, f"{p.code} 缺少证据")
            self.assertIn("preflight scan", ev.command)
            self.assertIn("--json", ev.command)
            self.assertTrue(
                ev.response_excerpt,
                f"{p.code} 的证据里没有探针返回摘要，无法复核",
            )


if __name__ == "__main__":
    unittest.main()
