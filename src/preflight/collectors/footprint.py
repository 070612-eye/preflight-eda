"""检查器：符号引脚数 vs 封装焊盘数。

这是最典型的"DRC 抓不到、但一定炸板"的错误：
符号画了 8 个脚，封装却只有 6 个焊盘——原理图看着没问题，DRC 也可能过，
但板子做出来有 2 个脚无处可焊，或者编号错位。

判定方式：对原理图侧的每个器件，找到它的 SYMBOL 文档（数 PIN）和
FOOTPRINT 文档（数 PAD），两者数量不一致就报。
"""

from __future__ import annotations

from ..eprj3 import Document, Project
from ..errors import CheckSkipped
from ..models import Finding
from .base import CheckContext


def _count_pins(symbol_doc: Document) -> int:
    return len(symbol_doc.of_type("PIN"))


def _count_pads(footprint_doc: Document) -> int:
    return len(footprint_doc.of_type("PAD"))


class PinPadCountCheck:
    check_id = "footprint"
    title = "符号引脚 / 封装焊盘一致性"

    def collect(self, project: Project, ctx: CheckContext) -> list[Finding]:
        comps = project.schematic_components()
        if not comps:
            # 只有 PCB 侧时无法比对符号，但可以直接用封装文档自身自检
            if not project.documents_of("FOOTPRINT"):
                raise CheckSkipped("既没有原理图文档，也没有封装文档，无法比对")
            comps = []

        findings: list[Finding] = []
        for comp in comps:
            symbol_doc = project.symbol_doc_for(comp)
            footprint_doc = project.footprint_doc_for(comp)
            label = comp.designator or comp.device_name or comp.cid

            if footprint_doc is None:
                findings.append(
                    Finding(
                        check=self.check_id,
                        code="FOOTPRINT_MISSING",
                        subject=label,
                        detail="器件引用的封装文档在工程里找不到",
                        facts={
                            "component_id": comp.cid,
                            "footprint_uuid": comp.footprint_uuid,
                            "device": comp.device_name,
                        },
                        evidence=ctx.make_evidence(
                            self.check_id,
                            probe="footprint",
                            locator={
                                "file": str(comp.doc.file.relative_to(project.root)),
                                "line": comp.doc.start_line,
                                "record_id": comp.cid,
                            },
                            response_excerpt={
                                "designator": label,
                                "footprint_uuid": comp.footprint_uuid,
                                "found": False,
                            },
                        ),
                    )
                )
                continue

            if symbol_doc is None:
                # 符号找不到（可能是纯 PCB 工程），跳过比对但不算问题
                continue

            pins = _count_pins(symbol_doc)
            pads = _count_pads(footprint_doc)
            if pins == 0 or pads == 0:
                continue
            if pins == pads:
                continue

            findings.append(
                Finding(
                    check=self.check_id,
                    code="PIN_PAD_COUNT_MISMATCH",
                    subject=label,
                    detail=f"符号 {pins} 个引脚，封装只有 {pads} 个焊盘",
                    facts={
                        "designator": label,
                        "component_id": comp.cid,
                        "device": comp.device_name,
                        "symbol_pins": pins,
                        "footprint_pads": pads,
                        "delta": pins - pads,
                        "symbol_doc": symbol_doc.uuid,
                        "footprint_doc": footprint_doc.uuid,
                    },
                    evidence=ctx.make_evidence(
                        self.check_id,
                        probe="footprint",
                        locator={
                            "file": str(symbol_doc.file.relative_to(project.root)),
                            "line": symbol_doc.start_line,
                            "symbol_doc": symbol_doc.uuid,
                            "footprint_doc": footprint_doc.uuid,
                        },
                        response_excerpt={
                            "designator": label,
                            "symbol_pins": pins,
                            "footprint_pads": pads,
                            "pin_records": [r.id for r in symbol_doc.of_type("PIN")],
                            "pad_records": [r.id for r in footprint_doc.of_type("PAD")],
                        },
                    ),
                )
            )

        return findings
