"""修复器端到端测试：修完之后，问题必须真的消失。

这是「不只是查，还能改」这一能力的回归测试。
每个用例都在**临时副本**上做，绝不碰仓库里的样本工程。
"""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from preflight.collectors.base import CheckContext
from preflight.collectors.board_outline import BoardOutlineCheck
from preflight.collectors.designator import DesignatorCheck
from preflight.eprj3 import Project
from preflight.fixers import plan_all
from preflight.writer import apply, unified_diff

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


class RepairTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _copy(self, name: str) -> Path:
        dst = self.tmp / name
        shutil.copytree(FIXTURES / name, dst)
        return dst

    def _check(self, root: Path, cls) -> list:
        project = Project.load(root)
        ctx = CheckContext(project=project, project_arg=str(root), mode="file")
        return cls().collect(project, ctx)

    def test_duplicate_designator_is_fixed(self) -> None:
        root = self._copy("dup_refdes")
        self.assertTrue(self._check(root, DesignatorCheck), "样本本身应当有问题")

        project = Project.load(root)
        patches = [p for a in plan_all(project, ["designator"]) for p in a.patches]
        self.assertTrue(patches, "应当生成补丁")
        apply(patches, project.root, dry_run=False)

        self.assertEqual(self._check(root, DesignatorCheck), [])

        # 位号必须仍然唯一
        after = Project.load(root)
        des = [c.designator for c in after.schematic_components() if not c.is_annotation]
        self.assertEqual(len(des), len(set(des)), f"位号仍然重复：{des}")

    def test_designator_repair_keeps_unique_ones(self) -> None:
        """已唯一的位号不该被无谓改动。"""
        root = self._copy("dup_refdes")
        before = {
            c.cid: c.designator
            for c in Project.load(root).schematic_components()
            if not c.is_annotation and c.is_annotated
        }
        project = Project.load(root)
        patches = [p for a in plan_all(project, ["designator"]) for p in a.patches]
        touched = {p.lineno for p in patches}
        apply(patches, project.root, dry_run=False)

        after = {
            c.cid: c.designator
            for c in Project.load(root).schematic_components()
            if not c.is_annotation
        }
        # U1 和 C2 本来唯一，必须原样保留
        kept = [cid for cid, des in before.items() if des in ("U1", "C2")]
        for cid in kept:
            self.assertEqual(after[cid], before[cid])
        self.assertTrue(touched)

    def test_missing_board_outline_is_fixed(self) -> None:
        root = self._copy("PreFlightReal_Faults")
        found = self._check(root, BoardOutlineCheck)
        self.assertTrue(any(f.code == "BOARD_OUTLINE_MISSING" for f in found))

        project = Project.load(root)
        patches = [p for a in plan_all(project, ["board_outline"]) for p in a.patches]
        self.assertTrue(patches)
        apply(patches, project.root, dry_run=False)

        self.assertEqual(self._check(root, BoardOutlineCheck), [])

    def test_backup_dir_is_not_parsed_as_project(self) -> None:
        """备份目录在工程内部，绝不能被当成工程文件再解析一遍。

        这个 bug 真的发生过：修复后文档数翻倍、问题数也翻倍，
        看起来像"修了没用"。
        """
        root = self._copy("dup_refdes")
        before = len(Project.load(root).documents)

        project = Project.load(root)
        patches = [p for a in plan_all(project) for p in a.patches]
        result = apply(patches, project.root, dry_run=False)
        self.assertIsNotNone(result.backup_dir)
        self.assertTrue(result.backup_dir.exists(), "备份目录应当存在")

        after = Project.load(root)
        self.assertEqual(len(after.documents), before, "文档数不应因备份而翻倍")
        self.assertFalse(
            any(".preflight_backup" in str(d.file) for d in after.documents),
            "备份目录里的文件不应被解析",
        )

    def test_dry_run_leaves_project_untouched(self) -> None:
        root = self._copy("dup_refdes")
        snapshot = {p: p.read_bytes() for p in root.rglob("*") if p.is_file()}

        project = Project.load(root)
        plan_all(project)  # 只生成方案，不 apply

        for path, data in snapshot.items():
            self.assertEqual(path.read_bytes(), data, f"{path} 被意外修改")
        self.assertFalse((root / ".preflight_backup").exists())

    def test_every_action_explains_itself(self) -> None:
        """每条方案要么给出补丁理由，要么给出不能自动修的原因。"""
        for name in ("dup_refdes", "PreFlightReal_Faults"):
            root = self._copy(name)
            project = Project.load(root)
            for action in plan_all(project):
                self.assertTrue(action.code)
                self.assertTrue(action.title)
                if action.auto:
                    for patch in action.patches:
                        self.assertTrue(patch.reason, f"{action.code} 缺理由")
                        self.assertIn("理由", unified_diff(patch))
                else:
                    self.assertTrue(action.manual_reason, f"{action.code} 缺人工原因")


if __name__ == "__main__":
    unittest.main()
