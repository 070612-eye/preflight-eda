"""检查器：未连接焊盘（悬空脚）。

PCB 侧每个器件实例的每个焊盘，都应该有一条 `PAD_NET` 记录把它挂到某个网络上。
没有 `PAD_NET` 的焊盘 = 电气上悬空。

这类错误的可怕之处：DRC 不会报（没东西可检查），但电路就是不通。
"打完板、焊完、发现 I2C 上拉没接" 就是死在这里。

只查 PCB 侧。原理图侧的连接关系由 WIRE/LINE 的几何关系表达，
解析它需要完整坐标系推演，超出"打样前快检"的必要范围，故不做——
这一点在 README 的「已知限制」里会明确写出来。
"""

from __future__ import annotations

from ..eprj3 import Project
from ..errors import CheckSkipped
from ..models import Finding
from .base import CheckContext


class UnconnectedPadCheck:
    check_id = "unconnected"
    title = "未连接焊盘（悬空脚）"

    def collect(self, project: Project, ctx: CheckContext) -> list[Finding]:
        comps = project.pcb_components()
        if not comps:
            raise CheckSkipped("工程里没有 PCB 器件实例，无法检查焊盘网络")

        findings: list[Finding] = []
        for comp in comps:
            pads = project.pads_of_component(comp)
            if not pads:
                continue

            floating = sorted(p for p, net in pads.items() if not net)
            if not floating:
                continue

            total = len(pads)
            label = comp.designator or comp.device_name or comp.cid
            all_floating = len(floating) == total

            findings.append(
                Finding(
                    check=self.check_id,
                    code="UNCONNECTED_PAD",
                    subject=label,
                    detail=(
                        f"{label} 的全部 {total} 个焊盘都没有网络"
                        if all_floating
                        else f"{label} 有 {len(floating)}/{total} 个焊盘没有网络"
                    ),
                    facts={
                        "designator": label,
                        "component_id": comp.cid,
                        "device": comp.device_name,
                        "total_pads": total,
                        "floating_pads": floating,
                        "floating_count": len(floating),
                        "all_floating": all_floating,
                        "connected": {
                            p: n for p, n in sorted(pads.items()) if n
                        },
                    },
                    evidence=ctx.make_evidence(
                        self.check_id,
                        probe="unconnected",
                        locator={
                            "file": str(comp.doc.file.relative_to(project.root)),
                            "line": comp.doc.start_line,
                            "doc": comp.doc.uuid,
                            "record_id": comp.cid,
                        },
                        response_excerpt={
                            "designator": label,
                            "pads": [
                                {"pad": p, "net": pads[p] or None}
                                for p in sorted(pads, key=_pad_sort_key)
                            ],
                        },
                    ),
                )
            )

        return findings


def _pad_sort_key(pad: str) -> tuple[int, str]:
    """焊盘号排序：数字优先按数值，非数字排后面。"""
    return (int(pad), "") if pad.isdigit() else (10**9, pad)
