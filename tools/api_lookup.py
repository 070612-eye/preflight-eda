#!/usr/bin/env python3
"""查询嘉立创EDA CLI 的 API 签名。

为什么需要这个工具？

官方文档明确写着「installed client's `--help` / `doc` 命令才是权威」，
而实际开发中我们已经踩到 5 处「文档与客户端不一致」的坑。所以每次要调用一个
不熟悉的 API，正确做法不是查网页，而是先用这个工具问客户端本身。

用法：

    python tools/api_lookup.py                      # 列出所有类
    python tools/api_lookup.py PCB_Drc               # 列出该类全部方法
    python tools/api_lookup.py PCB_Drc checkDetailed # 看某个方法的完整签名+示例
    python tools/api_lookup.py --search Drc          # 按关键词搜
    python tools/api_lookup.py --format TMSchComponent   # 查设计文件格式字段

不需要编辑器窗口，也不会打开它。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from preflight.errors import CliNotAvailableError  # noqa: E402
from preflight.session import LcedaCli  # noqa: E402


def _dump(obj: object, limit: int = 6000) -> str:
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    return text if len(text) <= limit else text[:limit] + "\n… （已截断）"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="查询嘉立创EDA CLI 的 API 签名")
    ap.add_argument("class_name", nargs="?", help="类名，如 PCB_Drc")
    ap.add_argument("method_name", nargs="?", help="方法名，如 checkDetailed")
    ap.add_argument("--search", help="按关键词搜索类与方法")
    ap.add_argument("--format", dest="fmt", help="查设计文件格式类型，如 TMSchComponent")
    ap.add_argument("--list", action="store_true", help="列出全部类/类型")
    ap.add_argument("--json", action="store_true", help="输出原始 JSON")
    args = ap.parse_args(argv)

    try:
        cli = LcedaCli()
    except CliNotAvailableError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 2

    try:
        if args.search:
            cmd = ["doc", "api", "--search", args.search]
        elif args.fmt:
            cmd = ["doc", "format", "--class-name", args.fmt]
        elif args.class_name and args.method_name:
            cmd = ["doc", "api", "--class-name", args.class_name,
                   "--method-name", args.method_name]
        elif args.class_name:
            cmd = ["doc", "api", "--class-name", args.class_name]
        else:
            cmd = ["doc", "api"]

        env = cli._run(cmd, timeout=120)
    except Exception as exc:  # noqa: BLE001
        print(f"[查询失败] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2

    if args.json or not env.get("ok"):
        print(_dump(env))
        return 0 if env.get("ok") else 1

    value = env.get("value")

    # --search / --list
    if args.search or args.list:
        types = (value or {}).get("types") if isinstance(value, dict) else value
        for t in (types or []):
            line = f"  {t.get('name', ''):32} {t.get('comment', '')}"
            matched = t.get("matchedMethods")
            if matched:
                line += f"   [命中方法: {', '.join(matched)}]"
            print(line)
        return 0

    if not isinstance(value, dict):
        print(_dump(value))
        return 0

    # 单个方法
    if value.get("params") is not None or value.get("returns") is not None:
        print(f"### {value.get('title', '')}")
        print(f"异步: {value.get('isAsync')}")
        print(f"返回: {json.dumps(value.get('returns'), ensure_ascii=False)}")
        print("参数:")
        for p in value.get("params") or []:
            print(
                f"  - {p.get('name'):22} {str(p.get('type')):34} "
                f"required={p.get('required')}  {p.get('description', '')}"
            )
        example = value.get("example")
        if example:
            print("\n示例:")
            print(example)
        return 0

    # 类的方法列表
    methods = value.get("methods")
    if methods is not None:
        print(f"### {value.get('title', '')}   callPath: {value.get('callPath', '')}")
        for m in methods:
            print(f"  {m.get('name', ''):34} {m.get('comment', '')}")
        return 0

    print(_dump(value))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
