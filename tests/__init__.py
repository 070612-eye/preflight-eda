"""测试包。

把 `src/` 提前塞进 sys.path，这样不用 `pip install -e .` 也能直接跑：

    python -m unittest discover -s tests -t . -v
"""

from __future__ import annotations

import sys
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
