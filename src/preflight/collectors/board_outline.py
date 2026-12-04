"""检查器：板框。

没有板框，板厂根本没法开工——这是最便宜也最值得先查的一项。
"""

from __future__ import annotations

from ..eprj3 import Project
from ..errors import CheckSkipped
from ..models import Finding
from .base import CheckContext


class BoardOutlineCheck:
    check_id = "board_outline"
    title = "板框完整性"

    def collect(self, project: Project, ctx: CheckContext) -> list[Finding]:
        if not project.documents_of("PCB"):
            raise CheckSkipped("工程里没有 PCB 文档，跳过板框检查")

        outlines = project.board_outlines()
        findings: list[Finding] = []

        if not outlines:
            first_pcb = project.documents_of("PCB")[0]
            findings.append(
                Finding(
                    check=self.check_id,
                    code="BOARD_OUTLINE_MISSING",
                    subject=first_pcb.file.name,
                    detail="PCB 中找不到板框（layerId=11 的 POLY 记录）",
                    facts={"pcb_doc": first_pcb.uuid, "pcb_file": first_pcb.file.name},
                    evidence=ctx.make_evidence(
                        self.check_id,
                        probe="board_outline",
                        locator={
                            "file": str(first_pcb.file.relative_to(project.root)),
                            "doc": first_pcb.uuid,
                            "line": first_pcb.start_line,
                        },
                        response_excerpt={
                            "outline_polys": 0,
                            "searched": "POLY with layerId==11",
                        },
                    ),
                )
            )
        elif len(outlines) > 1:
            findings.append(
                Finding(
                    check=self.check_id,
                    code="BOARD_OUTLINE_MULTIPLE",
                    subject="PCB",
                    detail=f"找到 {len(outlines)} 个板框，板厂通常只接受一个闭合外框",
                    facts={"count": len(outlines), "records": [r.id for r in outlines]},
                    evidence=ctx.make_evidence(
                        self.check_id,
                        probe="board_outline",
                        locator={
                            "file": str(outlines[0].file.relative_to(project.root)),
                            "line": outlines[0].lineno,
                        },
                        response_excerpt={
                            "outline_polys": len(outlines),
                            "ids": [r.id for r in outlines],
                        },
                    ),
                )
            )

        return findings
