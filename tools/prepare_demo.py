#!/usr/bin/env python3
"""准备演示视频用的环境。

做两件事：

1. 造一个**损坏的工程**，用于演示异常处理（这是评审明确要求的镜头）；
2. 把演示命令预热一遍，确认录屏时不会第一次卡住。

用法：

    python tools/prepare_demo.py
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from preflight.errors import ProjectParseError  # noqa: E402
from preflight.eprj3 import Project  # noqa: E402

BROKEN_DIR = Path(tempfile.gettempdir()) / "broken_board"


def make_broken_board(dest: Path = BROKEN_DIR) -> Path:
    """造一个"看起来像工程、实际是坏的"目录。

    故意做成真实会遇到的形态：目录结构对、`.eprj3` 索引在，
    但里面的设计文件是二进制垃圾（下载中断、U 盘拔早了都会这样）。
    """
    if dest.exists():
        shutil.rmtree(dest)
    (dest / "sch" / "Schematic1").mkdir(parents=True)
    (dest / "pcb").mkdir(parents=True)

    (dest / f"{dest.name}.eprj3").write_text(
        json.dumps({"name": dest.name, "format": "folder"}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    # 关键：设计文件写成一堆无效字节
    (dest / "sch" / "Schematic1" / "P1.esch2").write_bytes(
        bytes(range(256)) * 40
    )
    (dest / "pcb" / "PCB1.epcb2").write_bytes(b"\x00\x01\x02 not a real record \xff\xfe\n")
    return dest


def check_broken_board(dest: Path) -> str:
    """确认它确实会给出清晰的报错，而不是崩栈。"""
    try:
        Project.load(dest)
    except ProjectParseError as exc:
        return f"{type(exc).__name__}: {exc}"
    return "（意外：没有报错）"


def warm_up(commands: list[list[str]]) -> list[tuple[str, int]]:
    results: list[tuple[str, int]] = []
    for cmd in commands:
        proc = subprocess.run(
            [sys.executable, *cmd],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        results.append((" ".join(cmd), proc.returncode))
    return results


def main() -> int:
    print("=" * 60)
    print("1. 造损坏工程")
    dest = make_broken_board()
    print(f"   目录：{dest}")
    print(f"   预期报错：{check_broken_board(dest)}")

    print()
    print("=" * 60)
    print("2. 预热演示命令（确认录屏时一次就成）")
    cmds = [
        ["run.py", "scan", "fixtures/PreFlightReal_Faults", "--mode", "file"],
        ["run.py", "scan", "fixtures/PreFlightReal_Clean", "--mode", "file"],
        ["run.py", "scan", str(dest), "--mode", "file"],
        [
            "run.py", "scan", "fixtures/PreFlightReal_Faults",
            "--only", "designator", "--json", "--no-llm",
        ],
    ]
    for label, code in warm_up(cmds):
        # exit 0=无问题 / 1=发现致命(阈值) / 2=工具报错(损坏工程就是这种)
        # 演示里三种都可能出现，都属"命令跑通了"
        mark = "OK " if code in (0, 1, 2) else "FAIL"
        print(f"   [{mark}] exit={code}  {label}")

    print()
    print("=" * 60)
    print("3. 提示")
    print("   · 终端字号调到 18–20pt")
    print("   · 损坏工程路径（复制进视频里的命令）：")
    print(f"       {dest}")
    print("   · 若要演示大模型解释，先设 DEEPSEEK_API_KEY")
    print("   · 完整分镜见 docs/演示视频脚本.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
