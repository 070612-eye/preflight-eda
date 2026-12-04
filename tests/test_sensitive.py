"""交付安全测试：报告与证据里不得出现本地绝对路径、账号目录或密钥。

对应立项书：
  - 目标 11：报告内嵌的可复现命令统一使用仓库相对路径与占位符，不含用户绝对路径、
    账号目录、任何模型 API Key；
  - 第十节风险应对：「公开仓库泄露本地路径或模型密钥 → 入库前跑一次敏感串扫描」。

这条测试就是那把扫描刀，而且它是自动跑的——不依赖人记得去做。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from preflight.collectors.base import PROJECT_PLACEHOLDER, display_project_arg
from preflight.report import scrub_sensitive, write_evidence, write_report

from .helpers import PROJECT_ROOT, scan_fixture

#: 绝对路径 / 账号目录 / 密钥的特征串
SENSITIVE_PATTERNS = (
    "C:\\Users\\",
    "C:\\Windows\\",
    "/Users/",
    "/home/",
    "sk-",
    "D:\\lceda",
)


def _assert_clean(testcase: unittest.TestCase, text: str, where: str) -> None:
    for pat in SENSITIVE_PATTERNS:
        testcase.assertNotIn(pat, text, f"{where} 里出现了敏感串 {pat!r}")


class DisplayPathTests(unittest.TestCase):
    def test_relative_path_kept_runnable(self) -> None:
        self.assertEqual(display_project_arg("fixtures/clean"), "fixtures/clean")

    def test_absolute_path_becomes_placeholder(self) -> None:
        self.assertEqual(display_project_arg(r"C:\Users\someone\proj"), PROJECT_PLACEHOLDER)
        self.assertEqual(display_project_arg("/home/someone/proj"), PROJECT_PLACEHOLDER)

    def test_windows_backslashes_normalised_for_relative(self) -> None:
        self.assertEqual(display_project_arg("fixtures\\clean"), "fixtures/clean")

    def test_empty_becomes_placeholder(self) -> None:
        self.assertEqual(display_project_arg(""), PROJECT_PLACEHOLDER)


class ScrubTests(unittest.TestCase):
    def test_user_home_is_replaced(self) -> None:
        out = scrub_sensitive(r'路径：C:\Users\zhangsan\Documents\LCEDA-Pro\projects')
        self.assertNotIn("zhangsan", out)
        self.assertIn("<USER_HOME>", out)

    def test_api_key_is_replaced(self) -> None:
        out = scrub_sensitive("key = sk-abcdefghijklmnopqrstuvwxyz123456")
        self.assertNotIn("sk-abc", out)
        self.assertIn("<REDACTED_KEY>", out)

    def test_posix_home_is_replaced(self) -> None:
        self.assertNotIn("/home/bob", scrub_sensitive("/home/bob/proj/x.eprj3"))


class GeneratedReportTests(unittest.TestCase):
    """真正生成一遍报告，再扫全文。"""

    def test_reports_and_evidence_are_clean(self) -> None:
        report = scan_fixture("unconnected")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            written = write_report(report, out, ("html", "md", "json"))
            ev_paths = write_evidence(report, out / "evidence")

            for fmt, path in written.items():
                _assert_clean(self, path.read_text(encoding="utf-8"), f"{fmt} 报告")
            for path in ev_paths:
                _assert_clean(self, path.read_text(encoding="utf-8"), "证据文件")

    def test_absolute_project_arg_does_not_leak(self) -> None:
        """即使用户传的是绝对路径，落盘报告里也只能看到占位符。"""
        from preflight.scanner import scan

        abs_path = str((PROJECT_ROOT / "fixtures" / "unconnected").resolve())
        report = scan(abs_path, mode="file")
        with tempfile.TemporaryDirectory() as tmp:
            written = write_report(report, Path(tmp), ("md", "json"))
            for fmt, path in written.items():
                content = path.read_text(encoding="utf-8")
                _assert_clean(self, content, f"{fmt} 报告（绝对路径输入）")
                self.assertIn(PROJECT_PLACEHOLDER, content, "应出现工程路径占位符")


if __name__ == "__main__":
    unittest.main()
