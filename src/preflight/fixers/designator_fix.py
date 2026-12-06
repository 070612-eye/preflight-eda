"""位号修复：重号与未标注。

做法：**保留已唯一且合法的位号，只给冲突/为空的重新分配**。
不做"全部重排"，因为位号在原理图、PCB、BOM、贴片坐标里都被引用，
无谓的重排会让人找不着北。
"""

from __future__ import annotations

from collections import defaultdict

from ..eprj3 import Project, Record
from ..writer import Patch
from .base import FixAction, infer_prefix, patch_for_record


def _designator_record(comp, records: list[Record]) -> Record | None:
    """找到某器件的 `Designator` 属性记录。"""
    for rec in records:
        if rec.type != "ATTR":
            continue
        payload = rec.payload
        if str(payload.get("key") or "") != "Designator":
            continue
        if str(payload.get("parentId") or "") == comp.cid:
            return rec
    return None


def plan(project: Project) -> list[FixAction]:
    comps = [c for c in project.schematic_components() if not c.is_annotation]
    if not comps:
        return []

    # 1) 统计现有位号，找出"唯一且合法"的——这些保持不动
    counts: dict[str, int] = defaultdict(int)
    for c in comps:
        if c.is_annotated:
            counts[c.designator] += 1

    keep: set[str] = set()
    for c in comps:
        if c.is_annotated and counts[c.designator] == 1:
            keep.add(c.cid)

    used: set[str] = {c.designator for c in comps if c.cid in keep}

    # 2) 给冲突/空的重新分配
    patches: list[Patch] = []
    manual: list[str] = []
    notes: list[str] = []
    counter: dict[str, int] = defaultdict(int)

    for comp in comps:
        if comp.cid in keep:
            continue

        old = comp.designator
        prefix = infer_prefix(comp)
        if not prefix:
            manual.append(
                f"{old or '(空)'} / {comp.device_name or comp.cid}：无法判断器件类别，位号前缀需人工指定"
            )
            continue

        n = counter[prefix] + 1
        while f"{prefix}{n}" in used:
            n += 1
        counter[prefix] = n
        new = f"{prefix}{n}"
        used.add(new)

        rec = _designator_record(comp, comp.doc.records)
        if rec is None:
            manual.append(
                f"{old or '(空)'} / {comp.device_name or comp.cid}：找不到 Designator 属性记录，需人工处理"
            )
            continue

        if new == old:
            # 分配的正好就是它现在的位号：本来就该保留，不算需要处理的问题
            continue

        payload = dict(rec.payload)
        payload["value"] = new
        why = f"位号 {old or '(空)'} 重号或未标注，改为 {new}"
        patch = patch_for_record(rec, payload, why, comp.doc.file)
        if patch is None:
            manual.append(f"{old or '(空)'} → {new}：属性行改写后无变化，需人工确认")
            continue
        patches.append(patch)

    if not patches and not manual:
        return []

    if patches:
        notes.append(
            f"已保留 {len(keep)} 个唯一位号不动，只重排 {len(patches)} 个冲突/未标注的"
        )
    if manual:
        notes.append(f"{len(manual)} 个无法自动处理，已列为需人工")

    actions = [
        FixAction(
            code="DUPLICATE_DESIGNATOR",
            title="重新分配冲突/未标注的位号",
            patches=patches,
            note="；".join(notes),
        )
    ]
    if manual:
        actions.append(
            FixAction(
                code="UNANNOTATED_DESIGNATOR",
                title="以下位号需人工指定",
                manual_reason="；".join(manual),
            )
        )
    return actions
