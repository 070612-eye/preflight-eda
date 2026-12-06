"""板框修复：给没有板框的 PCB 补一个矩形外框。

为什么这条最值得自动修：**没有板框，板厂直接拒单**，
而补一个矩形外框不涉及任何电气连接，是最安全的一类修改。

坐标单位：`.eprj3` 里用的是 0.1 mm（样本工程 360 个单位 ≈ 36 mm）。
没有器件可参考时用 100 mm × 80 mm 的默认板框，并在说明里讲清楚，
让用户自己按实际尺寸调整——**不假装知道板子多大**。
"""

from __future__ import annotations

import secrets

from ..eprj3 import Project, Record
from ..writer import Patch
from .base import FixAction, read_line

#: 找不到任何尺寸依据时的默认板框（0.1 mm 单位）
DEFAULT_WIDTH = 1000  # 100 mm
DEFAULT_HEIGHT = 800  # 80 mm
MARGIN = 100  # 器件包围盒外留 10 mm


def _existing_ids(project: Project) -> set[str]:
    ids: set[str] = set()
    for doc in project.documents:
        for rec in doc.records:
            if rec.id:
                ids.add(rec.id)
    return ids


def _new_id(existing: set[str]) -> str:
    while True:
        candidate = "f1" + secrets.token_hex(7)
        if candidate not in existing:
            return candidate


def _bbox(project: Project) -> tuple[float, float, float, float] | None:
    """PCB 器件的包围盒（0.1 mm 单位）；没有器件时返回 None。"""
    xs: list[float] = []
    ys: list[float] = []
    for comp in project.pcb_components():
        x = comp.payload.get("x")
        y = comp.payload.get("y")
        if isinstance(x, (int, float)) and isinstance(y, (int, float)):
            xs.append(float(x))
            ys.append(float(y))
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def _rect_path(x0: float, y0: float, x1: float, y1: float) -> list:
    """按样本工程的写法构造闭合路径：起点, "L", 后续点..., 回到起点。"""
    return [
        x0, y0,
        "L",
        x1, y0,
        x1, y1,
        x0, y1,
        x0, y0,
    ]


def plan(project: Project) -> list[FixAction]:
    if project.board_outlines():
        return []

    pcbs = project.documents_of("PCB")
    if not pcbs:
        return [
            FixAction(
                code="BOARD_OUTLINE_MISSING",
                title="补板框",
                manual_reason="工程里没有 PCB 文档，无法补板框",
            )
        ]

    doc = pcbs[0]
    box = _bbox(project)
    if box:
        minx, miny, maxx, maxy = box
        x0, y0 = minx - MARGIN, miny - MARGIN
        x1, y1 = maxx + MARGIN, maxy + MARGIN
        basis = "按 PCB 器件包围盒外扩 10 mm"
    else:
        x0, y0 = -DEFAULT_WIDTH / 2, -DEFAULT_HEIGHT / 2
        x1, y1 = DEFAULT_WIDTH / 2, DEFAULT_HEIGHT / 2
        basis = "工程里没有器件可参照，采用 100 mm × 80 mm 默认板框（请按实际尺寸调整）"

    existing = _existing_ids(project)
    max_ticket = max((r.ticket or 0) for r in doc.records) if doc.records else 0

    record = {
        "type": "POLY",
        "ticket": max_ticket + 1,
        "id": _new_id(existing),
    }
    payload = {
        "layerId": 11,
        "width": 10,
        "path": _rect_path(x0, y0, x1, y1),
        "locked": False,
        "zIndex": -1,
        "polyType": "NORMAL",
    }

    import json

    left = json.dumps(record, ensure_ascii=False)
    new_line = f"{left}||{json.dumps(payload, ensure_ascii=False)}|"

    head = next((r for r in doc.records if r.type == "DOCHEAD"), None)
    if head is None:
        return [
            FixAction(
                code="BOARD_OUTLINE_MISSING",
                title="补板框",
                manual_reason=f"{doc.file.name} 里找不到 DOCHEAD，无法安全定位插入点",
            )
        ]

    anchor = read_line(head, doc.file)
    if not anchor:
        return [
            FixAction(
                code="BOARD_OUTLINE_MISSING",
                title="补板框",
                manual_reason=f"{doc.file.name}:{head.lineno} 读不到原始行",
            )
        ]

    patch = Patch(
        file=doc.file,
        lineno=head.lineno,
        before=anchor,
        after=new_line,
        reason=f"在 PCB 文档头之后插入板框（layerId=11，{basis}）",
        insert_after=True,
    )
    return [
        FixAction(
            code="BOARD_OUTLINE_MISSING",
            title="补一个矩形板框",
            patches=[patch],
            note=f"{basis}；矩形四角坐标 ({x0:.0f}, {y0:.0f}) ~ ({x1:.0f}, {y1:.0f})，单位 0.1 mm",
        )
    ]
