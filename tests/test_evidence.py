"""测试案例 5：证据链可复现（本项目的"杀手级"测试）。

比赛规则明确禁止「用预设结果代替真实运行」。这条测试就是反证：

1. 同一工程扫描两次，结论必须完全相同（确定性）
2. 报告里每条结论都带一句 `preflight scan ... --json --no-llm`，
   **这句命令真的能在子进程里跑起来**，并且产出同样的结论
3. `preflight replay` 能拿报告回放，并判定「一致」
4. 环境不具备的检查必须显示为「跳过」，绝不能显示为「通过」
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from preflight.models import Report
from preflight.replay import replay
from preflight.report import write_evidence, write_report

from .helpers import codes, findings_sorted, run_cli_json, scan_fixture


class EvidenceReproducibilityTests(unittest.TestCase):
    def test_two_scans_are_identical(self) -> None:
        a = scan_fixture("unconnected")
        b = scan_fixture("unconnected")
        self.assertEqual(findings_sorted(a), findings_sorted(b), "同一工程两次扫描必须一致")

    def test_evidence_command_really_runs(self) -> None:
        """把证据里的命令真的执行一遍，比对结论。"""
        fixture_name = "unconnected"
        report = scan_fixture(fixture_name)

        checks = sorted({p.finding.check for p in report.problems})
        self.assertTrue(checks, "样本应当有问题，否则无法验证证据")

        for check in checks:
            expected = sorted(
                p.code for p in report.problems if p.finding.check == check
            )
            payload = run_cli_json(
                "scan", f"fixtures/{fixture_name}",
                "--only", check, "--json", "--no-llm", "--mode", "file",
            )
            actual = sorted(p["code"] for p in payload["problems"])
            self.assertEqual(
                expected, actual,
                f"检查项 {check} 的证据命令复跑结果与报告不一致：{expected} vs {actual}",
            )

    def test_report_and_evidence_files_written(self) -> None:
        report = scan_fixture("dup_refdes")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "reports"
            written = write_report(report, out, ("html", "md", "json"))
            self.assertEqual(set(written), {"html", "md", "json"})
            for path in written.values():
                self.assertTrue(path.exists(), f"报告文件没写出来：{path}")
                self.assertGreater(path.stat().st_size, 100)

            html = written["html"].read_text(encoding="utf-8")
            self.assertIn("打样安检报告", html)
            self.assertIn("--json", html, "HTML 报告里应内嵌可复现命令")

            ev_paths = write_evidence(report, out / "evidence")
            self.assertEqual(len(ev_paths), len(report.problems))
            sample = json.loads(ev_paths[0].read_text(encoding="utf-8"))
            self.assertIn("command", sample)
            self.assertIn("evidence", sample)
            self.assertTrue(sample["evidence"]["payload_sha256"])

    def test_replay_reports_consistent(self) -> None:
        report: Report = scan_fixture("pin_mismatch")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text(
                json.dumps(report.to_dict(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            result = replay(path)
            self.assertTrue(
                result.consistent,
                f"回放不一致：missing={result.missing} extra={result.extra}",
            )
            self.assertEqual(len(result.new_signature), len(report.problems))
            self.assertIn("一致", result.summary())

    def test_skipped_is_not_passed(self) -> None:
        """没有编辑器时 DRC 必须报「跳过」，不能悄悄算通过。"""
        from preflight.scanner import scan

        from .helpers import fixture

        # 注意：这里故意不传 only，让 DRC 也进入执行队列
        report = scan(fixture("clean"), mode="file")
        skipped_ids = {s.check for s in report.skipped}
        self.assertIn("drc", skipped_ids, "没有 CLI 时 DRC 应出现在跳过列表里")
        reason = next(s.reason for s in report.skipped if s.check == "drc")
        self.assertIn("跳过", reason)
        # 跳过不该污染问题计数
        self.assertEqual(report.problems, [])

    def test_json_report_contains_counts_and_stats(self) -> None:
        report = scan_fixture("unconnected")
        data = report.to_dict()
        self.assertEqual(data["project"]["name"], "unconnected")
        self.assertIn("counts", data)
        self.assertEqual(data["counts"]["fatal"] + data["counts"]["yield"] + data["counts"]["hint"], len(report.problems))
        self.assertIn("checks_run", data["stats"])
        self.assertIn("components", data["stats"])
        self.assertEqual(data["stats"]["components"]["pcb"], 4)

    def test_unknown_check_name_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            scan_fixture("clean", only=["no_such_check"])


class CliSurfaceTests(unittest.TestCase):
    """命令行表面的最小契约测试。"""

    def test_doctor_runs(self) -> None:
        from .helpers import run_cli

        proc = run_cli("doctor")
        self.assertEqual(proc.returncode, 0, proc.stderr[:1500])
        self.assertIn("preflight", proc.stdout)
        self.assertIn("检查项", proc.stdout)

    def test_providers_json(self) -> None:
        payload = run_cli_json("providers", "--json")
        self.assertIn("deepseek", payload)
        self.assertIn("key_env", payload["deepseek"])

    def test_inspect_json(self) -> None:
        payload = run_cli_json("inspect", "fixtures/clean", "--json")
        self.assertEqual(payload["counts"]["components_pcb"], 6)
        self.assertEqual(payload["counts"]["board_outlines"], 1)

    def test_fail_on_fatal_exit_code(self) -> None:
        from .helpers import run_cli

        bad = run_cli("scan", "fixtures/dup_refdes", "--mode", "file", "--fail-on", "fatal")
        self.assertEqual(bad.returncode, 1, "有致命问题时 --fail-on fatal 应返回 1")
        good = run_cli("scan", "fixtures/clean", "--mode", "file", "--fail-on", "fatal")
        self.assertEqual(good.returncode, 0)

    def test_bad_path_gives_clear_error(self) -> None:
        from .helpers import run_cli

        proc = run_cli("scan", "fixtures/does_not_exist", "--mode", "file")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("工程解析失败", proc.stderr)


if __name__ == "__main__":
    unittest.main()
