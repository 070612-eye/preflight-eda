"""检查器集合。

每个检查器都是纯函数式的：输入一个 `Project`，输出一串 `Finding`。
它们**不做**严重度判定（那是 judge 的事），也**不碰**大模型（那是 explain 的事）。

这样拆的好处：
- 每个检查器可以单独跑、单独测（`preflight scan --only <name>`）
- 单个检查器崩了，只影响它自己，整份报告照常产出
- 检查器数量可以随比赛时间增长而增加，不影响其他部分

命名约定：一个检查器 = 一个文件 = 一个 `check` id。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .base import CheckOutcome, Collector, register
from .board_outline import BoardOutlineCheck
from .designator import DesignatorCheck
from .drc import DrcCheck
from .footprint import PinPadCountCheck
from .unconnected import UnconnectedPadCheck

if TYPE_CHECKING:  # pragma: no cover
    pass

# 注册顺序 = 报告里的展示顺序（同级内）
ALL_CHECKS: list[Collector] = [
    BoardOutlineCheck(),
    DesignatorCheck(),
    PinPadCountCheck(),
    UnconnectedPadCheck(),
    DrcCheck(),
]

for _c in ALL_CHECKS:
    register(_c)


def get_check(check_id: str) -> Collector | None:
    for c in ALL_CHECKS:
        if c.check_id == check_id:
            return c
    return None


def check_ids() -> list[str]:
    return [c.check_id for c in ALL_CHECKS]


__all__ = [
    "ALL_CHECKS",
    "CheckOutcome",
    "Collector",
    "check_ids",
    "get_check",
    "register",
]
