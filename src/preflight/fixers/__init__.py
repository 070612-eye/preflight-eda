"""修复器集合。

每个修复器只负责一类问题，输入是工程，输出是「修复方案」列表。
**方案不等于动作**：默认只预览，用户显式 `--apply` 才会写盘。
"""

from __future__ import annotations

from ..eprj3 import Project
from . import designator_fix, outline_fix
from .base import FixAction

#: 修复器注册表。加一类修复 = 加一行。
FIXERS = {
    "designator": designator_fix.plan,
    "board_outline": outline_fix.plan,
}


def plan_all(project: Project, only: list[str] | None = None) -> list[FixAction]:
    """生成全部（或指定）修复方案。"""
    names = only or list(FIXERS)
    actions: list[FixAction] = []
    for name in names:
        fn = FIXERS.get(name)
        if fn is None:
            continue
        actions.extend(fn(project))
    return actions


__all__ = ["FIXERS", "FixAction", "plan_all"]
