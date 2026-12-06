"""`.eprj3` 工程解析器（纯文本、零依赖）。

`.eprj3` 是**文件夹形式**的工程：一个目录 + 一堆 JSON 行文本文件，和编辑器双向同步。
这意味着我们可以不启动编辑器，直接把工程的"事实"读出来——这也是本工具
「文件后端」的基础，同时是官方认可的两种接入方式之一。

记录格式（每行一条）：

    {"type":"<类型>","ticket":<逻辑时钟>,"id":"<16位小写hex>"}||{<负载>}|

- `||` 分隔外壳与负载
- 行尾必须是 `|`（加换行）
- 一个文件可由多个文档拼接而成，每个文档以 `DOCHEAD` 记录开头

解析器的态度：**宽容**。遇到不认识的行只记一条 warning，绝不因为一行脏数据
就让整份报告崩掉。这也是"异常处理"能力的组成部分。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from .errors import ProjectParseError

SCHEMATIC_SUFFIXES = {".esch2"}
PCB_SUFFIXES = {".epcb2"}
PANEL_SUFFIXES = {".epan2"}
DESIGN_SUFFIXES = SCHEMATIC_SUFFIXES | PCB_SUFFIXES | PANEL_SUFFIXES


@dataclass
class Record:
    type: str
    id: str
    payload: dict[str, Any]
    ticket: int | None
    lineno: int


@dataclass
class Document:
    """一个 `DOCHEAD` 到下一个 `DOCHEAD` 之间的记录集合。"""

    doc_type: str
    uuid: str
    file: Path
    start_line: int
    records: list[Record] = field(default_factory=list)

    def of_type(self, *types: str) -> list[Record]:
        wanted = set(types)
        return [r for r in self.records if r.type in wanted]


@dataclass
class ParseWarning:
    file: Path
    lineno: int
    message: str
    raw: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": str(self.file),
            "line": self.lineno,
            "message": self.message,
            "raw": self.raw[:200],
        }


@dataclass
class DeviceDef:
    """一个器件定义（来自 `DEVICE` 文档的 `META.attributes`）。

    实测（客户端 4.1.123）：器件实例上的 `Designator` / `Footprint` 属性常常是
    `null`，表示"沿用器件默认值"；真正的定义在 DEVICE 文档里：

        META.attributes = {
            "Symbol": "<符号文档 uuid>",
            "Footprint": "<封装文档 uuid>",
            "Designator": "R?",          # 未标注时就是这种带问号的前缀
            "Value": "1kΩ",
            "Supplier Part": "C21190",
            ...
        }

    早期版本只看器件实例属性，结果对每个真实器件都误报"封装找不到"。
    """

    uuid: str
    title: str = ""
    attributes: dict[str, str] = field(default_factory=dict)
    doc: Document | None = None

    def attr(self, key: str, default: str = "") -> str:
        if key in self.attributes:
            return str(self.attributes[key] or "")
        low = key.lower()
        for k, v in self.attributes.items():
            if k.lower() == low:
                return str(v or "")
        return default

    @property
    def symbol_uuid(self) -> str:
        return self.attr("Symbol").strip()

    @property
    def footprint_uuid(self) -> str:
        return self.attr("Footprint").strip()

    @property
    def default_designator(self) -> str:
        return self.attr("Designator").strip()


#: 这些"器件"是图纸装饰，不是真实元器件，不能参与位号/封装检查。
#: 实测：A4 图框本身就是一个 COMPONENT，其 DeviceName 为 `Drawing-Symbol_A4`，
#: 若不排除，每个工程都会被误报"器件没有位号"。
ANNOTATION_PREFIXES = (
    "drawing-symbol",
    "netflag",
    "netport",
    "net-label",
    "netlabel",
    "title-block",
    "titleblock",
    "sheet",
    "frame",
)


@dataclass
class ComponentInfo:
    """一个器件实例（原理图或 PCB 侧的 COMPONENT 记录 + 它的 ATTR）。"""

    cid: str
    doc: Document
    doc_type: str  # "SCH_PAGE" | "PCB" | ...
    attrs: dict[str, str] = field(default_factory=dict)
    payload: dict[str, Any] = field(default_factory=dict)
    device: DeviceDef | None = None

    @property
    def is_annotation(self) -> bool:
        """是否为图纸装饰（图框/网络标识等），而非真实元器件。"""
        dev = self.device_name.strip().lower()
        if not dev:
            return False
        return any(dev.startswith(p) for p in ANNOTATION_PREFIXES)

    def get(self, key: str, default: str = "") -> str:
        """大小写不敏感地取属性。"""
        if key in self.attrs:
            return self.attrs[key]
        low = key.lower()
        for k, v in self.attrs.items():
            if k.lower() == low:
                return v
        return default

    @property
    def part_id(self) -> str:
        return str(self.payload.get("partId") or "")

    @property
    def designator(self) -> str:
        """生效位号：实例属性优先，缺省时回落器件默认值。

        注意：未标注的器件，默认位号形如 `R?`，这是真实存在且应当被拦下的情况。
        """
        for key in ("Designator", "designator", "Reference", "RefDes"):
            v = self.get(key).strip()
            if v and v.lower() != "null":
                return v
        if self.device is not None:
            return self.device.default_designator
        return ""

    @property
    def is_annotated(self) -> bool:
        """位号是否已真正分配（未分配时形如 `R?`）。"""
        des = self.designator
        return bool(des) and not des.endswith("?")

    @property
    def device_name(self) -> str:
        """器件名。优先取 DEVICE 文档标题，其次 DeviceName 属性，最后 partId 前缀。"""
        if self.device is not None and self.device.title:
            return self.device.title

        raw = (self.get("DeviceName") or self.get("Device") or "").strip()
        if raw.startswith("{"):
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict) and obj.get("name"):
                    return str(obj["name"]).strip()
            except json.JSONDecodeError:
                pass
        elif raw and not _looks_like_uuid(raw):
            return raw

        pid = self.part_id
        if pid:
            return pid.rsplit(".", 1)[0]
        return ""

    @property
    def device_uuid(self) -> str:
        if self.device is not None:
            return self.device.uuid
        raw = (self.get("DeviceName") or self.get("Device") or "").strip()
        if raw.startswith("{"):
            try:
                obj = json.loads(raw)
                if isinstance(obj, dict):
                    return str(obj.get("uuid") or "").strip()
            except json.JSONDecodeError:
                pass
            return ""
        return raw if not raw.startswith("{") else ""

    @property
    def footprint_uuid(self) -> str:
        """生效封装 uuid：实例属性优先，缺省时回落器件默认封装。"""
        raw = self.get("Footprint").strip()
        if not raw or raw.lower() == "null":
            raw = self.device.footprint_uuid if self.device else ""
        return raw

    @property
    def symbol_uuid(self) -> str:
        raw = self.get("Symbol").strip()
        if not raw or raw.lower() == "null":
            raw = self.device.symbol_uuid if self.device else ""
        return raw

    @property
    def footprint_name(self) -> str:
        raw = self.get("FootprintName")
        if raw:
            return raw
        return self.device.attr("FootprintName") if self.device else ""

    @property
    def value(self) -> str:
        """器件的"值"（1kΩ / 100nF / NE555 之类），解释层会用。"""
        if self.device is not None:
            v = self.device.attr("Value")
            if v:
                return v
        return self.get("Value")


class Project:
    """一个已解析的 `.eprj3` 工程。"""

    def __init__(self, root: Path, name: str) -> None:
        self.root = root
        self.name = name
        self.files: list[Path] = []
        self.documents: list[Document] = []
        self.warnings: list[ParseWarning] = []
        self._components: list[ComponentInfo] | None = None
        self._pad_nets: dict[tuple[str, str], str] | None = None
        self._devices: dict[str, DeviceDef] | None = None

    # -- 加载 ---------------------------------------------------------------

    @classmethod
    def load(cls, target: str | Path, name: str | None = None) -> "Project":
        target = Path(target).expanduser()
        if not target.exists():
            raise ProjectParseError(f"路径不存在：{target}")

        if target.is_file():
            if target.suffix.lower() != ".eprj3":
                raise ProjectParseError(
                    f"不是 .eprj3 工程文件：{target.name}（只支持文件夹形式的专业版工程）"
                )
            root = target.parent
            name = name or target.stem
        else:
            root = target
            index = sorted(root.glob("*.eprj3"))
            if not index:
                raise ProjectParseError(
                    f"目录里没有 .eprj3 索引文件：{root}\n"
                    "提示：请指向嘉立创EDA专业版『文件夹工程』的目录，"
                    "而不是标准版 .json/.zip 工程。"
                )
            name = name or index[0].stem

        proj = cls(root, name)
        proj._load_all()
        return proj

    def _load_all(self) -> None:
        # 只走 iter_project_files 一处实现，避免"跳过备份目录"的逻辑写两遍、
        # 改了一处漏另一处（这个坑真踩过：备份被当工程解析，文档数翻倍）。
        self.files = list(iter_project_files(self.root))
        for f in self.files:
            self._parse_file(f)
        if not self.documents:
            raise ProjectParseError(
                f"在 {self.root} 下没有解析到任何设计文档"
                f"（期望 sch/*.esch2、pcb/*.epcb2）"
            )

    def _parse_file(self, path: Path) -> None:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:  # 权限、占用等
            self.warnings.append(ParseWarning(path, 0, f"读取失败：{exc}"))
            return

        current: Document | None = None
        for idx, raw_line in enumerate(text.splitlines(), start=1):
            line = raw_line.rstrip("\r")
            if not line.strip():
                continue
            parsed = _parse_line(line)
            if parsed is None:
                self.warnings.append(
                    ParseWarning(path, idx, "无法解析的记录行（已跳过）", line)
                )
                continue
            rec = parsed
            rec.lineno = idx
            if rec.type == "DOCHEAD":
                doc_type = str(rec.payload.get("docType") or "UNKNOWN")
                doc_uuid = str(rec.payload.get("uuid") or rec.id or "")
                current = Document(
                    doc_type=doc_type,
                    uuid=doc_uuid,
                    file=path,
                    start_line=idx,
                )
                self.documents.append(current)
                current.records.append(rec)
                continue
            if current is None:
                # 没有 DOCHEAD 却出现了业务记录：宽容处理，挂到一个匿名文档上
                current = Document(
                    doc_type="UNKNOWN",
                    uuid="",
                    file=path,
                    start_line=idx,
                )
                self.documents.append(current)
            current.records.append(rec)

    # -- 查询 ---------------------------------------------------------------

    def documents_of(self, *doc_types: str) -> list[Document]:
        wanted = set(doc_types)
        return [d for d in self.documents if d.doc_type in wanted]

    def record_type_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for doc in self.documents:
            for rec in doc.records:
                counts[rec.type] = counts.get(rec.type, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))

    def doc_type_counts(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for doc in self.documents:
            counts[doc.doc_type] = counts.get(doc.doc_type, 0) + 1
        return dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))

    # -- 器件 ---------------------------------------------------------------

    def devices(self) -> dict[str, DeviceDef]:
        """索引所有 DEVICE 文档：uuid -> DeviceDef。"""
        if self._devices is not None:
            return self._devices

        out: dict[str, DeviceDef] = {}
        for doc in self.documents_of("DEVICE"):
            meta = doc.of_type("META")
            payload = meta[0].payload if meta else {}
            attrs = payload.get("attributes")
            out[doc.uuid] = DeviceDef(
                uuid=doc.uuid,
                title=str(payload.get("title") or ""),
                attributes={
                    str(k): ("" if v is None else str(v))
                    for k, v in (attrs.items() if isinstance(attrs, dict) else [])
                },
                doc=doc,
            )
        self._devices = out
        return out

    def components(self) -> list[ComponentInfo]:
        if self._components is not None:
            return self._components

        devices = self.devices()
        out: list[ComponentInfo] = []
        for doc in self.documents:
            if doc.doc_type not in {"SCH_PAGE", "PCB"}:
                continue
            attr_map = _attrs_by_parent(doc)
            for rec in doc.of_type("COMPONENT"):
                attrs = dict(attr_map.get(rec.id, {}))
                # 部分记录把 attrs 直接内联在 COMPONENT.payload.attrs 里
                inline = rec.payload.get("attrs")
                if isinstance(inline, dict):
                    for k, v in inline.items():
                        if isinstance(v, (str, int, float)) and k not in attrs:
                            attrs[k] = str(v)

                comp = ComponentInfo(
                    cid=rec.id,
                    doc=doc,
                    doc_type=doc.doc_type,
                    attrs=attrs,
                    payload=rec.payload,
                )
                # 关联器件定义（这是真实格式里 Symbol/Footprint/默认位号的来源）
                dev_uuid = _device_uuid_from(attrs)
                if dev_uuid:
                    comp.device = devices.get(dev_uuid)
                out.append(comp)
        self._components = out
        return out

    def schematic_components(self) -> list[ComponentInfo]:
        """原理图上的真实器件（已排除图框、网络标识等装饰）。"""
        return [
            c for c in self.components()
            if c.doc_type == "SCH_PAGE" and not c.is_annotation
        ]

    def pcb_components(self) -> list[ComponentInfo]:
        """PCB 上的真实器件（已排除装饰）。"""
        return [
            c for c in self.components()
            if c.doc_type == "PCB" and not c.is_annotation
        ]

    def annotation_components(self) -> list[ComponentInfo]:
        """被排除掉的装饰件，供 `inspect` 展示用。"""
        return [c for c in self.components() if c.is_annotation]

    # -- 焊盘网络 -----------------------------------------------------------

    def pad_nets(self) -> dict[tuple[str, str], str]:
        """(器件 id, 焊盘号) -> 网络名。

        PCB 侧的 `PAD_NET` 记录 id 形如 `["PAD_NET","<cid>","2","e7"]`，
        第 2 段是器件 id，第 3 段是焊盘号。
        """
        if self._pad_nets is not None:
            return self._pad_nets

        result: dict[tuple[str, str], str] = {}
        for doc in self.documents_of("PCB"):
            for rec in doc.of_type("PAD_NET"):
                cid, pad = _split_pad_net_id(rec.id)
                if not cid:
                    continue
                net = str(rec.payload.get("padNet") or "").strip()
                result[(cid, pad)] = net
        self._pad_nets = result
        return result

    def pads_of_component(self, component: ComponentInfo) -> dict[str, str]:
        """该器件所有焊盘号 -> 网络名（含空网络）。

        焊盘清单来自 FOOTPRINT 文档；如果找不到封装文档，则退回 PAD_NET 里
        出现过的焊盘号，并标记 `_partial`。
        """
        footprint = self.footprint_doc_for(component)
        pads: dict[str, str] = {}
        if footprint is not None:
            for rec in footprint.of_type("PAD"):
                pad_no = _pad_number_of(rec)
                if pad_no:
                    pads[pad_no] = ""
        pad_net_map = self.pad_nets()
        for (cid, pad), net in pad_net_map.items():
            if cid == component.cid:
                pads.setdefault(pad, "")
                pads[pad] = net
        return pads

    def footprint_doc_for(self, component: ComponentInfo) -> Document | None:
        """根据器件的 Footprint 属性找到对应 FOOTPRINT 文档。"""
        wanted = {component.footprint_uuid.strip()} - {""}
        if not wanted:
            return None
        for doc in self.documents_of("FOOTPRINT"):
            if doc.uuid in wanted:
                return doc
        return None

    def symbol_doc_for(self, component: ComponentInfo) -> Document | None:
        """原理图器件通过 `Symbol` 属性（或器件默认值）指向 SYMBOL 文档。"""
        wanted = {component.symbol_uuid.strip()} - {""}
        if not wanted:
            return None
        for doc in self.documents_of("SYMBOL"):
            if doc.uuid in wanted:
                return doc
        return None

    # -- 其他 ---------------------------------------------------------------

    def board_outlines(self) -> list[Record]:
        """板框：PCB 里 layerId=11 的 POLY 记录。"""
        out: list[Record] = []
        for doc in self.documents_of("PCB"):
            for rec in doc.of_type("POLY"):
                if int(rec.payload.get("layerId") or 0) == 11:
                    out.append(rec)
        return out

    def nets(self) -> list[str]:
        names: list[str] = []
        for doc in self.documents_of("PCB"):
            for rec in doc.of_type("NET"):
                name = _net_name_from_record(rec)
                if name:
                    names.append(name)
        return sorted(set(names))

    def tracks(self) -> list[Record]:
        out: list[Record] = []
        for doc in self.documents_of("PCB"):
            out.extend(doc.of_type("LINE"))
        return out


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------


def _parse_line(line: str) -> Record | None:
    """解析一行记录。

    真实客户端产出的文件有几个"不规整"之处，这里必须容忍：

    - 文件**最后一行常常没有结尾的 `|`**（不可能有——实测就是没有）
    - 负载可以为空，此时行是 `{"..."}|||`（双竖线后紧跟一个竖线）
    - 负载内部的 JSON 字符串里可能含转义引号，所以不能用正则切分

    因此实现改成：找**第一个** `||` 切分，再剥掉尾部可能存在的 `|`。
    """
    idx = line.find("||")
    if idx == -1:
        return None

    shell_text = line[:idx].strip()
    payload_text = line[idx + 2 :].strip()
    if payload_text.endswith("|"):
        payload_text = payload_text[:-1].strip()

    try:
        shell = json.loads(shell_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(shell, dict):
        return None

    payload: dict[str, Any] = {}
    if payload_text:
        try:
            obj = json.loads(payload_text)
        except json.JSONDecodeError:
            return None
        payload = obj if isinstance(obj, dict) else {"_value": obj}

    ticket = shell.get("ticket")
    try:
        ticket_val = int(ticket) if ticket is not None else None
    except (TypeError, ValueError):
        ticket_val = None

    return Record(
        type=str(shell.get("type") or "UNKNOWN"),
        id=str(shell.get("id") or ""),
        payload=payload,
        ticket=ticket_val,
        lineno=0,
    )


def _looks_like_uuid(text: str) -> bool:
    """判断是不是 16 位小写十六进制 uuid（用于区分"器件名"和"uuid"）。"""
    if len(text) != 16:
        return False
    return all(c in "0123456789abcdef" for c in text.lower())


def _device_uuid_from(attrs: dict[str, str]) -> str:
    """从器件实例属性里取出 DEVICE 文档 uuid。

    原理图上写在 `Device`（直接是 uuid），PCB 上写在 `Device` 或 `DeviceName`
    （后者是 JSON 字符串）。
    """
    raw = (attrs.get("Device") or attrs.get("DeviceName") or "").strip()
    if not raw:
        return ""
    if raw.startswith("{"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return str(obj.get("uuid") or "").strip()
        except json.JSONDecodeError:
            return ""
        return ""
    return raw


def _attrs_by_parent(doc: Document) -> dict[str, dict[str, str]]:
    """把 ATTR 记录按 parentId 聚合成 {器件id: {key: value}}。"""
    out: dict[str, dict[str, str]] = {}
    for rec in doc.of_type("ATTR"):
        parent = str(rec.payload.get("parentId") or "")
        key = str(rec.payload.get("key") or "")
        if not parent or not key:
            continue
        value = rec.payload.get("value")
        out.setdefault(parent, {})[key] = "" if value is None else str(value)
    return out


def _split_pad_net_id(raw_id: str) -> tuple[str, str]:
    """`["PAD_NET","<cid>","2","e7"]` -> ("<cid>", "2")。"""
    if not raw_id:
        return "", ""
    try:
        parts = json.loads(raw_id)
    except json.JSONDecodeError:
        return "", ""
    if isinstance(parts, list) and len(parts) >= 3:
        return str(parts[1]), str(parts[2])
    return "", ""


def _pad_number_of(rec: Record) -> str:
    for key in ("number", "padNumber", "num", "no", "name"):
        v = rec.payload.get(key)
        if v not in (None, ""):
            return str(v)
    return ""


def _net_name_from_record(rec: Record) -> str:
    for key in ("netName", "name", "net"):
        v = rec.payload.get(key)
        if v:
            return str(v)
    # NET 记录的 id 形如 ["NET","VCC"]
    try:
        parts = json.loads(rec.id)
        if isinstance(parts, list) and len(parts) >= 2:
            return str(parts[1])
    except json.JSONDecodeError:
        pass
    return ""


#: 解析时要跳过的目录名。
#:
#: `repair` 会在工程里留 `.preflight_backup/`，里面是**原文件的完整副本**。
#: 如果递归扫描把它也当工程文件解析，同一个文档会被读两遍——器件、问题、
#: 计数全部翻倍，而且"修完再扫描发现没修好"。这个坑踩过，所以显式排除。
SKIP_DIR_NAMES = frozenset({".preflight_backup", "__pycache__", ".git"})


def _is_skipped(path: Path) -> bool:
    return any(part in SKIP_DIR_NAMES or part.startswith(".preflight")
               for part in path.parts)


def iter_project_files(root: Path) -> Iterable[Path]:
    for suffix in sorted(DESIGN_SUFFIXES):
        for path in sorted(root.rglob(f"*{suffix}")):
            if _is_skipped(path.relative_to(root)):
                continue
            yield path
