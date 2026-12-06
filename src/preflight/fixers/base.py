"""修复器公共设施。

一个「修复动作」要么能自动做（带若干行级补丁），要么明确说明为什么只能人工。
**不允许"猜着改"**：拿不准就标人工，宁可少修也不写错。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ..eprj3 import ComponentInfo, Record
from ..writer import Patch, read_lines


@dataclass
class FixAction:
    """一条修复方案。"""

    code: str  # 对应的 Finding.code
    title: str
    #: 能自动修时给出的行级补丁
    patches: list[Patch] = field(default_factory=list)
    #: 只能人工时给出的原因（非空表示不可自动修）
    manual_reason: str = ""
    #: 附加说明，会显示在报告里
    note: str = ""

    @property
    def auto(self) -> bool:
        return bool(self.patches) and not self.manual_reason


def split_record(line: str) -> tuple[str, dict | None, bool]:
    """把一行记录拆成 (左半 JSON 文本, 右半 payload, 是否有结尾竖线)。

    左半（含 `type` / `ticket` / `id`）原样保留，只重写右半，
    这样即使我们对字段理解有偏差，也不会破坏记录的标识部分。
    """
    body = line[:-1] if line.endswith("|") else line
    had_pipe = line.endswith("|")
    if "||" not in body:
        return body, None, had_pipe
    left, right = body.split("||", 1)
    try:
        payload = json.loads(right)
    except json.JSONDecodeError:
        return left, None, had_pipe
    if not isinstance(payload, dict):
        return left, None, had_pipe
    return left, payload, had_pipe


def join_record(left: str, payload: dict, had_pipe: bool) -> str:
    """按原格式重新拼回一行。"""
    right = json.dumps(payload, ensure_ascii=False)
    return f"{left}||{right}" + ("|" if had_pipe else "")


def read_line(rec: Record, file: Path) -> str:
    """取出该记录在源文件里的原始行（去掉行尾 `\\r`）。

    注意：`Record` 本身不记文件，文件信息在它所属的 `Document` 上，
    所以这里要求调用方显式传入，避免"从错误的文件里读同一行号"。
    """
    if not file.exists():
        return ""
    lines = read_lines(file)
    if 1 <= rec.lineno <= len(lines):
        return lines[rec.lineno - 1].rstrip("\r")
    return ""


def patch_for_record(rec: Record, payload: dict, reason: str, file: Path) -> Patch | None:
    """为某条记录生成"改右半 payload"的补丁。"""
    before = read_line(rec, file)
    if not before:
        return None
    left, _, had_pipe = split_record(before)
    after = join_record(left, payload, had_pipe)
    if after == before:
        return None
    return Patch(file=file, lineno=rec.lineno, before=before, after=after, reason=reason)


#: 器件名前缀 → 位号前缀。只收录**能确定**的，其余一律判人工。
DEVICE_PREFIX_HINTS: tuple[tuple[str, str], ...] = (
    ("led", "D"),
    ("diode", "D"),
    ("resistor", "R"),
    ("capacitor", "C"),
    ("inductor", "L"),
    ("crystal", "Y"),
    ("xtal", "Y"),
    ("oscillator", "Y"),
    ("switch", "SW"),
    ("button", "SW"),
    ("connector", "J"),
    ("header", "J"),
    ("transistor", "Q"),
    ("mosfet", "Q"),
    ("fuse", "F"),
    ("regulator", "U"),
    ("ldo", "U"),
    ("opamp", "U"),
    ("mcu", "U"),
    ("ic", "U"),
    ("555", "U"),
)


def infer_prefix(comp: ComponentInfo) -> str:
    """推断位号前缀（R/C/U…）。推不出来返回空串，由调用方判人工。"""
    # 1) 器件自带的默认位号最可靠（真实器件库里就是 `R?` 这种）
    if comp.device is not None:
        default = comp.device.default_designator
        if default:
            head = default.rstrip("?").rstrip("0123456789")
            if head:
                return head.upper()

    # 2) 现有位号里的字母前缀
    cur = comp.designator
    if cur:
        head = cur.rstrip("?").rstrip("0123456789")
        if head and head.isalpha():
            return head.upper()

    # 3) 按器件名猜（有明确对应关系才用）
    name = comp.device_name.lower()
    for token, prefix in DEVICE_PREFIX_HINTS:
        if token in name:
            return prefix

    # 4) 器件名开头的字母（如 `R-0603` → R）
    m = name[:1]
    if m.isalpha():
        return m.upper()
    return ""
