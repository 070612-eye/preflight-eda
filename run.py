#!/usr/bin/env python3
"""零安装启动器。

不想 `pip install -e .` 的话，直接：

    python run.py scan fixtures/dup_refdes --out reports

它会把 `src/` 加进 sys.path，然后交给真正的命令行入口。
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from preflight.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
