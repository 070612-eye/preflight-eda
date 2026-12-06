"""写回器的安全测试。

这一层如果出错，用户的原工程会被写坏——比"功能没做"严重得多。
所以每条规则都单独测一遍：**该拒绝的时候必须拒绝，且不能留下半成品**。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from preflight.writer import Patch, PatchError, apply, unified_diff, verify


class WriterTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.file = self.root / "a.esch2"
        self.lines = [
            '{"type": "DOCHEAD", "ticket": 1, "id": "d1"}||{"docType": "SCH_PAGE"}|',
            '{"type": "ATTR", "ticket": 2, "id": "a1"}||{"key": "Designator", "value": "R1"}|',
            '{"type": "ATTR", "ticket": 3, "id": "a2"}||{"key": "Designator", "value": "R1"}|',
        ]
        self.file.write_text("\n".join(self.lines) + "\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_dry_run_does_not_touch_file(self) -> None:
        before = self.file.read_text(encoding="utf-8")
        patch = Patch(
            file=self.file, lineno=3,
            before=self.lines[2], after=self.lines[2].replace("R1", "R2"),
            reason="测试",
        )
        result = apply([patch], self.root, dry_run=True)
        self.assertEqual(result.count, 1)
        self.assertEqual(self.file.read_text(encoding="utf-8"), before)
        # dry-run 不产生备份
        self.assertFalse((self.root / ".preflight_backup").exists())

    def test_apply_replaces_only_target_line(self) -> None:
        patch = Patch(
            file=self.file, lineno=3,
            before=self.lines[2], after=self.lines[2].replace("R1", "R2"),
            reason="测试",
        )
        result = apply([patch], self.root, dry_run=False)
        self.assertEqual(result.count, 1)

        after = self.file.read_text(encoding="utf-8").split("\n")
        self.assertEqual(after[0], self.lines[0])  # 第 1 行未动
        self.assertEqual(after[1], self.lines[1])  # 第 2 行未动
        self.assertIn('"R2"', after[2])

    def test_backup_is_written_before_modifying(self) -> None:
        patch = Patch(
            file=self.file, lineno=2,
            before=self.lines[1], after=self.lines[1].replace("R1", "R9"),
            reason="测试",
        )
        result = apply([patch], self.root, dry_run=False)
        self.assertIsNotNone(result.backup_dir)
        backup = result.backup_dir / "a.esch2"
        self.assertTrue(backup.exists())
        # 备份里是原始内容
        self.assertEqual(backup.read_text(encoding="utf-8"),
                         "\n".join(self.lines) + "\n")

    def test_mismatched_before_aborts_without_writing(self) -> None:
        before = self.file.read_text(encoding="utf-8")
        patch = Patch(
            file=self.file, lineno=2,
            before='{"type": "完全不同的内容"}', after="x",
            reason="故意错位",
        )
        with self.assertRaises(PatchError):
            apply([patch], self.root, dry_run=False)
        # 关键：拒绝之后文件必须原封不动
        self.assertEqual(self.file.read_text(encoding="utf-8"), before)

    def test_verify_reports_out_of_range(self) -> None:
        patch = Patch(file=self.file, lineno=999, before="x", after="y")
        problems = verify([patch])
        self.assertTrue(problems)
        self.assertIn("超出文件范围", problems[0])

    def test_two_patches_on_same_line_rejected(self) -> None:
        a = Patch(file=self.file, lineno=2, before=self.lines[1], after="x")
        b = Patch(file=self.file, lineno=2, before=self.lines[1], after="y")
        problems = verify([a, b])
        self.assertTrue(any("同一行出现多个补丁" in p for p in problems))

    def test_insert_after_keeps_anchor_line(self) -> None:
        new_line = '{"type": "POLY", "ticket": 9, "id": "f1"}||{"layerId": 11}|'
        patch = Patch(
            file=self.file, lineno=1,
            before=self.lines[0], after=new_line,
            reason="插入板框", insert_after=True,
        )
        apply([patch], self.root, dry_run=False)
        after = self.file.read_text(encoding="utf-8").split("\n")
        self.assertEqual(after[0], self.lines[0])   # 锚点行保留
        self.assertEqual(after[1], new_line)        # 新行紧跟其后
        self.assertEqual(after[2], self.lines[1])   # 原第 2 行变成第 3 行
        self.assertEqual(len(after), len(self.lines) + 2)  # 末尾空串

    def test_crlf_is_preserved(self) -> None:
        self.file.write_text("\r\n".join(self.lines) + "\r\n", encoding="utf-8")
        patch = Patch(
            file=self.file, lineno=3,
            before=self.lines[2], after=self.lines[2].replace("R1", "R2"),
        )
        apply([patch], self.root, dry_run=False)
        raw = self.file.read_bytes().decode("utf-8")
        self.assertIn("\r\n", raw)
        self.assertEqual(raw.count("\r\n"), len(self.lines))

    def test_unified_diff_shows_change(self) -> None:
        patch = Patch(
            file=self.file, lineno=3,
            before=self.lines[2], after=self.lines[2].replace("R1", "R2"),
            reason="理由文字",
        )
        text = unified_diff(patch)
        self.assertIn("- ", text)
        self.assertIn("+ ", text)
        self.assertIn("理由文字", text)


if __name__ == "__main__":
    unittest.main()
