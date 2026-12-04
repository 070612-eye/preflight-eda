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
            # 未标注的位号（形如 `R?`）不算重号，它们归 UNANNOTATED_DESIGNATOR
            if des and not des.endswith("?"):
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

    # -- 空号 / 未标注 -------------------------------------------------------

    def _missing(
        self, project: Project, ctx: CheckContext, comps: list[ComponentInfo]
    ) -> list[Finding]:
        """区分两种真实情况：

        - **完全没有位号**（属性为空，也没有器件默认值）-> MISSING_DESIGNATOR
        - **未标注**（位号形如 `R?`，来自器件默认前缀）-> UNANNOTATED_DESIGNATOR

        两者都会让 BOM/贴片坐标无法定位，但修复动作不同：
        前者要补属性，后者只要执行一次「标注」。
        """
        out: list[Finding] = []
        for c in comps:
            des = c.designator
            if des and not des.endswith("?"):
                continue

            label = c.device_name or c.cid
            code = "UNANNOTATED_DESIGNATOR" if des else "MISSING_DESIGNATOR"
            detail = (
                f"位号未标注（当前显示为 {des}）" if des
                else "器件没有位号（Designator 属性为空）"
            )
            if not des:
                subject = f"{label}[{c.cid[-6:]}]"
            else:
                subject = f"{des}（{label}）"

            out.append(
                Finding(
                    check=self.check_id,
                    code=code,
                    subject=subject,
                    detail=detail,
                    facts={
                        "component_id": c.cid,
                        "device": c.device_name,
                        "value": c.value,
                        "designator_raw": des,
                        "doc": c.doc.doc_type,
                        "device_uuid": c.device_uuid,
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
                            "value": c.value,
                            "designator": des,
                            "component_type": c.doc.doc_type,
                        },
                    ),
                )
            )
        return out
