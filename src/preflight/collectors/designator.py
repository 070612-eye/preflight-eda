"""检查器：位号完整性与唯一性。

位号（Designator）是原理图、PCB、BOM、贴片坐标之间的**唯一连接键**。
重号 → 贴片厂贴错位置；空号 → 该器件在 BOM/坐标文件里定位不到，直接漏贴。
两个后果都是"板子做出来就是废的"，所以这里的两条规则都是致命级。

以原理图侧为准（位号的权威来源）；若工程里没有原理图，退回 PCB 侧。
"""

from __future__ import annotations

from collections import defaultdict

from ..eprj3 import ComponentInfo, Project
from ..errors import CheckSkipped
from ..models import Finding
from .base import CheckContext


class DesignatorCheck:
    check_id = "designator"
    title = "位号完整性与唯一性"

    def collect(self, project: Project, ctx: CheckContext) -> list[Finding]:
        comps = project.schematic_components() or project.pcb_components()
        if not comps:
            raise CheckSkipped("工程里没有找到任何器件实例")

        findings: list[Finding] = []
        findings.extend(self._duplicates(project, ctx, comps))
        findings.extend(self._missing(project, ctx, comps))
        return findings

    # -- 重号 ---------------------------------------------------------------

    def _duplicates(
        self, project: Project, ctx: CheckContext, comps: list[ComponentInfo]
    ) -> list[Finding]:
        by_des: dict[str, list[ComponentInfo]] = defaultdict(list)
        for c in comps:
            des = c.designator
            if des:
                by_des[des].append(c)

        out: list[Finding] = []
        for des, group in sorted(by_des.items()):
            if len(group) < 2:
                continue
            first = group[0]
            out.append(
                Finding(
                    check=self.check_id,
                    code="DUPLICATE_DESIGNATOR",
                    subject=des,
                    detail=f"位号 {des} 被 {len(group)} 个器件同时使用",
                    facts={
                        "designator": des,
                        "count": len(group),
                        "component_ids": [c.cid for c in group],
                        "devices": [c.device_name for c in group],
                    },
                    evidence=ctx.make_evidence(
                        self.check_id,
                        probe="designator",
                        locator={
                            "file": str(first.doc.file.relative_to(project.root)),
                            "line": first.doc.start_line,
                            "doc": first.doc.uuid,
                            "record_id": first.cid,
                        },
                        response_excerpt={
                            "designator": des,
                            "occurrences": [
                                {
                                    "component_id": c.cid,
                                    "device": c.device_name,
                                    "doc": c.doc.doc_type,
                                }
                                for c in group
                            ],
                        },
                    ),
                )
            )
        return out

    # -- 空号 ---------------------------------------------------------------

    def _missing(
        self, project: Project, ctx: CheckContext, comps: list[ComponentInfo]
    ) -> list[Finding]:
        out: list[Finding] = []
        for c in comps:
            if c.designator:
                continue
            out.append(
                Finding(
                    check=self.check_id,
                    code="MISSING_DESIGNATOR",
                    subject=f"{c.device_name or '未知器件'}[{c.cid[-6:]}]",
                    detail="器件没有位号（Designator 属性为空）",
                    facts={
                        "component_id": c.cid,
                        "device": c.device_name,
                        "doc": c.doc.doc_type,
                        "attrs_present": sorted(c.attrs.keys()),
                    },
                    evidence=ctx.make_evidence(
                        self.check_id,
                        probe="designator",
                        locator={
                            "file": str(c.doc.file.relative_to(project.root)),
                            "line": c.doc.start_line,
                            "doc": c.doc.uuid,
                            "record_id": c.cid,
                        },
                        response_excerpt={
                            "component_id": c.cid,
                            "device": c.device_name,
                            "designator": "",
                        },
                    ),
                )
            )
        return out
