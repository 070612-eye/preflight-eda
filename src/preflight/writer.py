"""安全写回 `.eprj3` 工程文件。

这一层的全部职责是**只改该改的那一行，其它一个字节都不许动**。

为什么要这么小心：`.eprj3` 是嘉立创EDA 的工程文件，里面除了我们关心的
器件属性，还有用户画的图、走线、封装、板框、叠层、规则。写坏一个字符，
用户的工程就打不开了——这比"不修"严重得多。

所以这里定下四条硬规矩：

1. **行级手术**：补丁只声明「第几行、原来是什么、改成什么」。
2. **原文比对**：写之前必须确认该行内容与预期**逐字符相同**，否则整体放弃。
   这防止"解析时第 3 行，写时因为文件被别人改过变成第 4 行"的错位。
3. **强制备份**：任何写入前，先把原文件完整复制到 `.preflight_backup/<时间戳>/`。
4. **原子替换**：先写临时文件，再 `os.replace` 换名。中途断电也不会留下半个文件。
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .errors import PreflightError


class PatchError(PreflightError):
    """补丁与文件实际内容不一致，拒绝写入。"""


@dataclass
class Patch:
    """一处待修改的行。

    `before` 必须是**完整的原始行内容**（含行尾 `|`，不含换行符），
    它会被逐字符比对；比对不通过就整体中止。

    `insert_after=True` 时表示"在 `before` 那一行之后插入 `after` 这一行"，
    原行保持不变。两种模式共用同一套原文比对，安全性一致。
    """

    file: Path
    lineno: int
    before: str
    after: str
    reason: str = ""
    insert_after: bool = False

    def describe(self) -> str:
        verb = "插入" if self.insert_after else "修改"
        return f"{verb} {self.file.name}:{self.lineno} {self.reason}".strip()


@dataclass
class ApplyResult:
    applied: list[Patch] = field(default_factory=list)
    backup_dir: Path | None = None
    changed_files: list[Path] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.applied)


def read_lines(path: Path) -> list[str]:
    """按 `\\n` 切行，保留每行原有的 `\\r`（若原文件是 CRLF）。

    必须用 `newline=""` 打开：默认的通用换行模式会把 `\\r\\n` 归一化成 `\\n`，
    于是同一个文件读出来的**行号与磁盘上不一致**，补丁就会打到错的行上。
    这个坑由 `test_crlf_is_preserved` 兜住。
    """
    with open(path, "r", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        text = fh.read()
    if text == "":
        return []
    lines = text.split("\n")
    # split 后末元素是空串（文件以换行结尾）时，去掉它以免多写一行
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _write_lines(path: Path, lines: list[str]) -> None:
    """原子写入：先写同目录临时文件，再 replace。"""
    payload = "\n".join(lines)
    if payload and not payload.endswith("\n"):
        payload += "\n"
    tmp = path.with_name(path.name + ".preflight-tmp")
    with open(tmp, "w", encoding="utf-8", errors="surrogateescape", newline="") as fh:
        fh.write(payload)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def verify(patches: list[Patch]) -> list[str]:
    """只校验不写入，返回问题列表（空表示可以安全应用）。"""
    problems: list[str] = []
    grouped: dict[Path, list[Patch]] = {}
    for p in patches:
        grouped.setdefault(p.file, []).append(p)

    for file, items in grouped.items():
        if not file.exists():
            problems.append(f"{file} 不存在")
            continue
        lines = read_lines(file)
        seen: set[int] = set()
        for p in items:
            if p.lineno in seen:
                problems.append(
                    f"{file.name}:{p.lineno} 同一行出现多个补丁，无法确定最终结果"
                )
                continue
            seen.add(p.lineno)
            if p.lineno < 1 or p.lineno > len(lines):
                problems.append(
                    f"{file.name}:{p.lineno} 超出文件范围（共 {len(lines)} 行）"
                )
                continue
            actual = lines[p.lineno - 1].rstrip("\r")
            if actual != p.before.rstrip("\r"):
                problems.append(
                    f"{file.name}:{p.lineno} 内容与预期不符，拒绝写入\n"
                    f"    预期：{p.before[:120]}\n"
                    f"    实际：{actual[:120]}"
                )
    return problems


def apply(
    patches: list[Patch],
    project_root: Path,
    *,
    dry_run: bool = True,
    backup_root: Path | None = None,
) -> ApplyResult:
    """应用补丁。

    `dry_run=True`（默认）时只校验、不写盘——这是刻意的默认值。
    """
    if not patches:
        return ApplyResult()

    problems = verify(patches)
    if problems:
        raise PatchError(
            "补丁校验未通过，已放弃写入（原文件未被修改）：\n" + "\n".join(problems)
        )

    if dry_run:
        return ApplyResult(applied=list(patches))

    grouped: dict[Path, list[Patch]] = {}
    for p in patches:
        grouped.setdefault(p.file, []).append(p)

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    root = backup_root or (project_root / ".preflight_backup")
    backup_dir = root / stamp

    result = ApplyResult(backup_dir=backup_dir)
    for file, items in grouped.items():
        # 1) 备份
        try:
            rel = file.relative_to(project_root)
        except ValueError:
            rel = Path(file.name)
        dest = backup_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(file, dest)

        # 2) 逐行替换
        lines = read_lines(file)
        for p in items:
            raw = lines[p.lineno - 1]
            had_cr = raw.endswith("\r")
            if p.insert_after:
                # 插入：保留锚点行，其后追加新行
                anchor = raw.rstrip("\r")
                lines[p.lineno - 1] = anchor + "\n" + p.after
            else:
                lines[p.lineno - 1] = p.after + ("\r" if had_cr else "")

        # 3) 原子写回
        _write_lines(file, lines)
        result.changed_files.append(file)
        result.applied.extend(items)

    return result


def unified_diff(patch: Patch, context: int = 0) -> str:
    """生成一条人类可读的差异片段，用于 dry-run 展示。"""
    before = patch.before
    after = patch.after
    # 只展示到第一处不同与最后一处不同之间，避免整行噪音
    i = 0
    while i < min(len(before), len(after)) and before[i] == after[i]:
        i += 1
    j = 0
    while (
        j < min(len(before), len(after)) - i
        and before[len(before) - 1 - j] == after[len(after) - 1 - j]
    ):
        j += 1

    start = max(0, i - 20)
    end_b = len(before) - j + 20
    end_a = len(after) - j + 20

    seg_b = before[start:end_b]
    seg_a = after[start:end_a]

    return (
        f"--- {patch.file.name}:{patch.lineno}\n"
        f"- {('…' if start else '') + seg_b + ('…' if end_b < len(before) else '')}\n"
        f"+ {('…' if start else '') + seg_a + ('…' if end_a < len(after) else '')}\n"
        f"  理由：{patch.reason}"
    )
