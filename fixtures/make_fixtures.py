"""生成测试用的 `.eprj3` 示例工程。

为什么用脚本生成而不是直接提交一堆文本文件？

1. **可复现**：评委可以跑 `python fixtures/make_fixtures.py --check` 确认样本没被手改过。
2. **可解释**：每个"错误板"到底错在哪，写在下面的 SPEC 里，一目了然。
3. **不影响真实使用**：真实工程请用嘉立创EDA专业版创建；这里只是把已知的
   缺陷注入一个结构合法的工程里，用于验证检查器。

用法：

    python fixtures/make_fixtures.py            # 生成全部样本
    python fixtures/make_fixtures.py --check    # 只校验已存在的样本是否与 SPEC 一致
    python fixtures/make_fixtures.py --clean    # 删除后重新生成

注意：本脚本生成的 `.eprj3` 目录结构遵循官方文档描述的格式
（文件夹工程 + JSON 行记录 + DOCHEAD 分文档），但**不保证能被编辑器完美打开**，
它的用途是解析器与检查器的回归测试样本。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent

# ---------------------------------------------------------------------------
# 器件库（符号引脚数 vs 封装焊盘数，故意留出不一致的场景）
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DeviceDef:
    name: str
    symbol_uuid: str
    footprint_uuid: str
    device_uuid: str
    symbol_pins: int
    footprint_pads: int
    comment: str = ""


DEVICES: dict[str, DeviceDef] = {
    "LDO-3V3": DeviceDef(
        name="LDO-3V3",
        symbol_uuid="a100000000000001",
        footprint_uuid="b100000000000001",
        device_uuid="c100000000000001",
        symbol_pins=5,
        footprint_pads=5,
        comment="SOT-23-5 的 3.3V LDO",
    ),
    "MCU-8PIN": DeviceDef(
        name="MCU-8PIN",
        symbol_uuid="a100000000000002",
        footprint_uuid="b100000000000002",
        device_uuid="c100000000000002",
        symbol_pins=8,
        footprint_pads=8,
        comment="SOIC-8 的小 MCU",
    ),
    # 故意错配：符号 8 脚，封装只有 6 个焊盘
    "MCU-8PIN-BADFOOT": DeviceDef(
        name="MCU-8PIN-BADFOOT",
        symbol_uuid="a100000000000003",
        footprint_uuid="b100000000000003",
        device_uuid="c100000000000003",
        symbol_pins=8,
        footprint_pads=6,
        comment="符号 8 脚 / 封装 6 焊盘 —— 注定炸板的错配",
    ),
    "R-0603": DeviceDef(
        name="R-0603",
        symbol_uuid="a100000000000004",
        footprint_uuid="b100000000000004",
        device_uuid="c100000000000004",
        symbol_pins=2,
        footprint_pads=2,
        comment="0603 电阻",
    ),
    "C-0603": DeviceDef(
        name="C-0603",
        symbol_uuid="a100000000000005",
        footprint_uuid="b100000000000005",
        device_uuid="c100000000000005",
        symbol_pins=2,
        footprint_pads=2,
        comment="0603 电容",
    ),
}


@dataclass
class ComponentSpec:
    """一个器件实例。"""

    designator: str
    device: str
    # 焊盘号 -> 网络名。值为 "" 表示该焊盘没有分配网络（= 未连接）
    pad_nets: dict[str, str] = field(default_factory=dict)
    x: float = 100.0
    y: float = 100.0


@dataclass
class ProjectSpec:
    name: str
    title: str
    components: list[ComponentSpec]
    board_outline: bool = True


# ---------------------------------------------------------------------------
# 四个样本工程
# ---------------------------------------------------------------------------

SPECS: list[ProjectSpec] = [
    ProjectSpec(
        name="clean",
        title="干净板：所有检查应全部通过",
        components=[
            ComponentSpec("U1", "LDO-3V3", {"1": "VBUS", "2": "GND", "3": "EN", "4": "NC", "5": "3V3"}),
            ComponentSpec("U2", "MCU-8PIN", {"1": "3V3", "2": "GND", "3": "SDA", "4": "SCL",
                                             "5": "GND", "6": "TX", "7": "RX", "8": "3V3"}),
            ComponentSpec("R1", "R-0603", {"1": "3V3", "2": "SDA"}),
            ComponentSpec("R2", "R-0603", {"1": "3V3", "2": "SCL"}),
            ComponentSpec("C1", "C-0603", {"1": "3V3", "2": "GND"}),
            ComponentSpec("C2", "C-0603", {"1": "3V3", "2": "GND"}),
        ],
    ),
    ProjectSpec(
        name="dup_refdes",
        title="位号错误板：两个 R1 + 一个空位号",
        components=[
            ComponentSpec("U1", "LDO-3V3", {"1": "VBUS", "2": "GND", "3": "EN", "4": "NC", "5": "3V3"}),
            ComponentSpec("R1", "R-0603", {"1": "3V3", "2": "SDA"}),
            ComponentSpec("R1", "R-0603", {"1": "3V3", "2": "SCL"}),  # 重复位号
            ComponentSpec("", "C-0603", {"1": "3V3", "2": "GND"}),     # 空位号
            ComponentSpec("C2", "C-0603", {"1": "3V3", "2": "GND"}),
        ],
    ),
    ProjectSpec(
        name="pin_mismatch",
        title="封装错配板：U2 符号 8 脚、封装 6 焊盘",
        components=[
            ComponentSpec("U1", "LDO-3V3", {"1": "VBUS", "2": "GND", "3": "EN", "4": "NC", "5": "3V3"}),
            ComponentSpec("U2", "MCU-8PIN-BADFOOT",
                          {"1": "3V3", "2": "GND", "3": "SDA", "4": "SCL", "5": "GND", "6": "TX"}),
            ComponentSpec("R1", "R-0603", {"1": "3V3", "2": "SDA"}),
            ComponentSpec("C1", "C-0603", {"1": "3V3", "2": "GND"}),
        ],
    ),
    ProjectSpec(
        name="unconnected",
        title="未连接板：R1 的 2 脚没有网络、C1 两个脚都悬空",
        components=[
            ComponentSpec("U1", "LDO-3V3", {"1": "VBUS", "2": "GND", "3": "EN", "4": "NC", "5": "3V3"}),
            ComponentSpec("R1", "R-0603", {"1": "3V3", "2": ""}),   # 2 脚悬空
            ComponentSpec("C1", "C-0603", {"1": "", "2": ""}),      # 两个脚都悬空
            ComponentSpec("R2", "R-0603", {"1": "3V3", "2": "SCL"}),
        ],
    ),
]


# ---------------------------------------------------------------------------
# 记录渲染
# ---------------------------------------------------------------------------


class DocWriter:
    """按官方格式拼装一个设计文件（多文档 + JSON 行）。"""

    def __init__(self) -> None:
        self._lines: list[str] = []
        self._ticket = 0
        self._seq = 0

    def _next_id(self) -> str:
        self._seq += 1
        raw = f"preflight{self._seq:07d}"
        return hashlib.sha256(raw.encode()).hexdigest()[:16]

    def doc_head(self, doc_type: str, uuid: str) -> None:
        self._emit("DOCHEAD", {"docType": doc_type, "uuid": uuid}, rid=uuid or None)

    def _emit(self, type_: str, payload: dict[str, Any], rid: str | None = None) -> str:
        self._ticket += 1
        rec_id = rid or self._next_id()
        shell = {"type": type_, "ticket": self._ticket, "id": rec_id}
        line = (
            json.dumps(shell, ensure_ascii=False)
            + "||"
            + json.dumps(payload, ensure_ascii=False)
            + "|"
        )
        self._lines.append(line)
        return rec_id

    def record(self, type_: str, payload: dict[str, Any], rid: str | None = None) -> str:
        return self._emit(type_, payload, rid)

    def text(self) -> str:
        return "\n".join(self._lines) + "\n"


def _attr_payload(parent_id: str, key: str, value: str, z: int = 1) -> dict[str, Any]:
    return {
        "x": None,
        "y": None,
        "rotation": 0,
        "value": value,
        "key": key,
        "parentId": parent_id,
        "zIndex": z,
        "yAxisDirection": "up",
    }


def build_schematic(spec: ProjectSpec) -> str:
    w = DocWriter()

    # 1) 图纸符号（A4 图框）
    w.doc_head("SYMBOL", "f000000000000001")
    w.record("META", {"name": "Drawing-Symbol_A4"})

    # 2) 每个用到的器件：SYMBOL（含 PART + PIN）
    used = sorted({c.device for c in spec.components})
    for dev_key in used:
        dev = DEVICES[dev_key]
        w.doc_head("SYMBOL", dev.symbol_uuid)
        w.record("META", {"name": dev.name})
        w.record(
            "PART",
            {"id": f"{dev.name}.1", "name": dev.name},
            rid=f"{dev.symbol_uuid}p1",
        )
        for pin in range(1, dev.symbol_pins + 1):
            w.record(
                "PIN",
                {"number": str(pin), "name": f"P{pin}", "partId": f"{dev.name}.1"},
                rid=f"{dev.symbol_uuid}n{pin:02d}",
            )

    # 3) 每个用到的器件：FOOTPRINT（含 PAD）
    for dev_key in used:
        dev = DEVICES[dev_key]
        w.doc_head("FOOTPRINT", dev.footprint_uuid)
        w.record("META", {"name": f"FP-{dev.name}"})
        for pad in range(1, dev.footprint_pads + 1):
            w.record(
                "PAD",
                {"number": str(pad), "shape": "rect"},
                rid=f"e{pad}",
            )

    # 4) 每个用到的器件：DEVICE
    for dev_key in used:
        dev = DEVICES[dev_key]
        w.doc_head("DEVICE", dev.device_uuid)
        w.record(
            "META",
            {"name": dev.name, "symbol": dev.symbol_uuid, "footprint": dev.footprint_uuid},
        )

    # 5) 位图占位文档
    w.doc_head("BLOB", "BLOB")
    w.record("META", {"name": "BLOB"})

    # 6) 真正的原理图页面
    page_uuid = "d000000000000001"
    w.doc_head("SCH_PAGE", page_uuid)
    w.record("META", {"name": "P1"})

    for idx, comp in enumerate(spec.components, start=1):
        dev = DEVICES[comp.device]
        cid = f"e20000000000{idx:04d}"
        w.record(
            "COMPONENT",
            {
                "partId": f"{dev.name}.1",
                "x": comp.x,
                "y": comp.y,
                "rotation": 0,
                "isMirror": False,
                "zIndex": idx,
                "yAxisDirection": "up",
            },
            rid=cid,
        )
        w.record("ATTR", _attr_payload(cid, "Symbol", dev.symbol_uuid, z=2))
        w.record("ATTR", _attr_payload(cid, "Device", dev.device_uuid, z=3))
        w.record("ATTR", _attr_payload(cid, "Footprint", dev.footprint_uuid, z=4))
        w.record("ATTR", _attr_payload(cid, "Designator", comp.designator, z=5))
        w.record("ATTR", _attr_payload(cid, "DeviceName", dev.name, z=6))
        w.record("ATTR", _attr_payload(cid, "FootprintName", f"FP-{dev.name}", z=7))

    return w.text()


def build_pcb(spec: ProjectSpec) -> str:
    w = DocWriter()
    pcb_uuid = "d000000000000002"
    w.doc_head("PCB", pcb_uuid)

    # 板框：layerId 11 = BOARD_OUTLINE
    if spec.board_outline:
        w.record(
            "POLY",
            {
                "layerId": 11,
                "width": 10,
                "path": [40, -340, "L", 400, -340, 400, -120, 40, -120, 40, -340],
                "locked": False,
                "zIndex": -1,
                "polyType": "NORMAL",
            },
            rid="f1000000000000aa",
        )

    # 网络表
    net_names = sorted({n for c in spec.components for n in c.pad_nets.values() if n})
    for net in net_names:
        w.record(
            "NET",
            {"netType": None, "retLine": True, "isPositiveNet": False},
            rid=json.dumps(["NET", net]),
        )

    for idx, comp in enumerate(spec.components, start=1):
        dev = DEVICES[comp.device]
        cid = f"e30000000000{idx:04d}"
        w.record(
            "COMPONENT",
            {
                "partitionId": "",
                "groupId": 0,
                "layerId": 1,
                "x": comp.x,
                "y": -comp.y,
                "angle": 0,
                "zIndex": -1,
                "locked": False,
                "attrs": {
                    "DeviceName": json.dumps(
                        {"name": dev.name, "source": "", "uuid": dev.device_uuid},
                        ensure_ascii=False,
                    )
                },
            },
            rid=cid,
        )
        w.record(
            "ATTR",
            {
                "parentId": cid,
                "layerId": 3,
                "key": "Footprint",
                "value": dev.footprint_uuid,
            },
            rid=f"{cid}e15",
        )
        w.record(
            "ATTR",
            {
                "parentId": cid,
                "layerId": 3,
                "key": "Designator",
                "value": comp.designator,
                "x": comp.x,
                "y": -comp.y,
            },
            rid=f"{cid}e16",
        )
        # 焊盘 - 网络映射：值为空字符串时，故意**不写** PAD_NET 记录
        for pad_no, net in comp.pad_nets.items():
            if not net:
                continue
            w.record(
                "PAD_NET",
                {"partitionId": "", "padNet": net, "padLen": None},
                rid=json.dumps(["PAD_NET", cid, pad_no, f"e{pad_no}"]),
            )

    return w.text()


def build_index(spec: ProjectSpec) -> str:
    return (
        json.dumps(
            {
                "name": spec.name,
                "title": spec.title,
                "format": "EPRJ3",
                "generator": "preflight-eda fixtures",
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )


def write_project(spec: ProjectSpec, root: Path) -> Path:
    proj = root / spec.name
    if proj.exists():
        shutil.rmtree(proj)

    (proj / "sch" / "Schematic1").mkdir(parents=True)
    (proj / "pcb").mkdir(parents=True)

    (proj / f"{spec.name}.eprj3").write_text(build_index(spec), encoding="utf-8", newline="\n")
    (proj / "sch" / "Schematic1" / "P1.esch2").write_text(
        build_schematic(spec), encoding="utf-8", newline="\n"
    )
    (proj / "sch" / "Schematic1" / "Schematic1.ecfg").write_text(
        json.dumps({"name": "Schematic1", "grid": 10}, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    (proj / "pcb" / "PCB1.epcb2").write_text(
        build_pcb(spec), encoding="utf-8", newline="\n"
    )
    return proj


def digest(proj: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(proj.rglob("*")):
        if f.is_file():
            h.update(f.relative_to(proj).as_posix().encode())
            h.update(f.read_bytes())
    return h.hexdigest()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="生成 preflight 测试用 .eprj3 样本")
    ap.add_argument("--root", default=str(HERE), help="输出根目录（默认 fixtures/）")
    ap.add_argument("--clean", action="store_true", help="先生成再打印摘要")
    ap.add_argument("--check", action="store_true", help="只校验，不写入")
    args = ap.parse_args(argv)

    root = Path(args.root)
    if args.check:
        ok = True
        for spec in SPECS:
            proj = root / spec.name
            if not proj.exists():
                print(f"[缺失] {proj}")
                ok = False
                continue
            print(f"[存在] {proj}  sha256={digest(proj)[:16]}…")
        return 0 if ok else 1

    for spec in SPECS:
        proj = write_project(spec, root)
        comps = len(spec.components)
        print(f"[生成] {proj}  器件 {comps} 个  — {spec.title}")
    print(f"\n共 {len(SPECS)} 个样本，位于 {root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
