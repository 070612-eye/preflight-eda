"""命令行入口。

    preflight scan <工程路径>        # 体检并出报告
    preflight inspect <工程路径>     # 只看解析结果（调试/了解格式用）
    preflight replay <报告.json>     # 回放验证报告结论
    preflight providers              # 列出支持的模型厂商
    preflight doctor                 # 环境自检

设计约定：
- 人看的输出走 stdout，用中文；机器看的输出走 --json。
- 退出码：0 正常，1 达到 --fail-on 阈值，2 工具自身出错。
- 任何"--json"模式下 stdout 只有 JSON，方便被其他程序/Agent 消费。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .collectors import ALL_CHECKS
from .errors import (
    CliNotAvailableError,
    InvokeError,
    PreflightError,
    ProjectParseError,
    ProviderError,
)
from .models import Report, Severity
from .providers import available_presets, build_provider
from .report import write_evidence, write_report
from .replay import replay
from .scanner import resolve_mode, scan
from .session import find_executable

EXIT_OK = 0
EXIT_THRESHOLD = 1
EXIT_ERROR = 2


# ---------------------------------------------------------------------------
# 公共参数
# ---------------------------------------------------------------------------


def _add_provider_args(p: argparse.ArgumentParser) -> None:
    g = p.add_argument_group("大模型（不填则退化为规则兜底文案，结论不受影响）")
    g.add_argument("--provider", default=None,
                   help=f"厂商预设名，可选：{', '.join(available_presets())}")
    g.add_argument("--model", default=None, help="覆盖预设里的模型名")
    g.add_argument("--base-url", default=None, help="覆盖预设里的接口地址")
    g.add_argument("--api-key", default=None, help="直接给 key（更推荐用环境变量）")
    g.add_argument("--no-llm", action="store_true", help="强制不使用大模型")


def _make_provider(args: argparse.Namespace):
    if getattr(args, "no_llm", False) or not getattr(args, "provider", None):
        return None
    try:
        return build_provider(
            args.provider,
            model=args.model,
            base_url=args.base_url,
            api_key=args.api_key,
        )
    except ProviderError as exc:
        print(f"[warn] 大模型不可用，改用规则兜底文案：{exc}", file=sys.stderr)
        return None


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------


def cmd_scan(args: argparse.Namespace) -> int:
    provider = _make_provider(args)

    only = None
    if args.only:
        only = [x.strip() for x in args.only.split(",") if x.strip()]

    report = scan(
        args.project,
        only=only,
        mode=args.mode,
        provider=provider,
        cli_exe=args.cli_exe,
    )

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        _print_summary(report, args)

    if args.out:
        formats = tuple(x.strip() for x in args.format.split(",") if x.strip())
        written = write_report(report, Path(args.out), formats, json_path=args.json_out)
        if args.evidence:
            ev_dir = Path(args.out) / "evidence"
            ev_paths = write_evidence(report, ev_dir)
            if not args.json:
                print(f"\n证据文件：{ev_dir}（{len(ev_paths)} 个）")
        if not args.json:
            print("\n报告已写入：")
            for fmt, path in written.items():
                print(f"  [{fmt}] {path}")

    return _threshold_exit(report, args.fail_on)


def cmd_repair(args: argparse.Namespace) -> int:
    """生成修复方案；只有显式 `--apply` 才写盘。

    这一步回答立项评审最关心的问题：**不只是"查出来"，还要"修好它"**。
    但"能动手"必须配"不乱动"：默认 dry-run、写前备份、逐行原文比对。
    """
    from .eprj3 import Project
    from .fixers import plan_all
    from .writer import PatchError
    from .writer import apply as apply_patches
    from .writer import unified_diff

    project = Project.load(args.project)
    only = args.only.split(",") if args.only else None
    actions = plan_all(project, only)

    auto = [a for a in actions if a.auto]
    manual = [a for a in actions if not a.auto]
    patches = [p for a in auto for p in a.patches]

    if args.json:
        payload = {
            "project": str(project.root),
            "applied": bool(args.apply),
            "auto_actions": [
                {
                    "code": a.code,
                    "title": a.title,
                    "note": a.note,
                    "patches": [
                        {
                            "file": p.file.name,
                            "line": p.lineno,
                            "reason": p.reason,
                            "insert": p.insert_after,
                        }
                        for p in a.patches
                    ],
                }
                for a in auto
            ],
            "manual_actions": [
                {"code": a.code, "title": a.title, "reason": a.manual_reason}
                for a in manual
            ],
        }
        if args.apply and patches:
            try:
                result = apply_patches(patches, project.root, dry_run=False)
            except PatchError as exc:
                print(str(exc))
                return 2
            payload["written"] = result.count
            payload["backup_dir"] = (
                str(result.backup_dir) if result.backup_dir else None
            )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"工程：{args.project}")
    print(f"模式：{'写入' if args.apply else '预览（dry-run，不修改任何文件）'}")
    print()

    if not actions:
        print("没有可修的项。")
        return 0

    for action in auto:
        print(f"[可自动修] {action.title}")
        if action.note:
            print(f"  {action.note}")
        for patch in action.patches:
            for line in unified_diff(patch).splitlines():
                print("  " + line)
        print()

    for action in manual:
        print(f"[需人工]   {action.title}")
        print(f"  {action.manual_reason}")
        print()

    print(f"小计：{len(patches)} 处可自动修改，{len(manual)} 项需人工")

    if not args.apply:
        if patches:
            print("\n这是预览，工程没有被改动。确认无误后加 --apply 才会真正写入。")
        return 0

    if not patches:
        print("\n没有可写入的改动。")
        return 0

    try:
        result = apply_patches(patches, project.root, dry_run=False)
    except PatchError as exc:
        print(f"\n{exc}")
        return 2

    print(f"\n已写入 {result.count} 处修改，涉及 {len(result.changed_files)} 个文件。")
    if result.backup_dir:
        print(f"原文件已备份到：{result.backup_dir}")
        print("如需回滚，把备份目录里的文件复制回去即可。")
    print("\n建议再跑一次 scan 确认问题已消失：")
    print(f'  preflight scan "{args.project}" --only designator,board_outline')
    return 0


def _print_summary(report: Report, args: argparse.Namespace) -> None:
    counts = report.counts()
    total = len(report.problems)
    print(f"工程：{report.project_path}")
    print(f"后端：{report.mode}（{report.stats.get('mode_note', '')}）")
    print(f"耗时：{report.duration_s:.2f}s")
    print()
    print(f"  🔴 致命        {counts['fatal']}")
    print(f"  🟡 影响良率    {counts['yield']}")
    print(f"  ⚪ 建议        {counts['hint']}")
    print(f"  合计           {total}")
    print()

    from .report import conclusion

    verdict, tone = conclusion(report)
    if tone == "fatal":
        print(verdict)
    elif tone == "yield":
        print(verdict)
    elif tone == "hint":
        print(verdict)
    else:
        print(verdict)
    print()

    for p in report.sorted_problems():
        tag = f"[{p.severity.label}]"
        print(f"{tag} {p.title}")
        print(f"      {p.code} · {p.subject}")
        if p.degraded and "未启用大模型" not in p.degrade_reason:
            print(f"      （未解读，已降级：{p.degrade_reason}）")
        print(f"      说明：{p.explain}")
        print(f"      改法：{p.fix}")
        ev = p.finding.evidence
        if ev is not None:
            print(f"      证据：{ev.command}")
        print()

    if report.skipped:
        print(f"⚠️  已跳过 {len(report.skipped)} 项检查（跳过 ≠ 通过）：")
        for s in report.skipped:
            print(f"    - {s.check}：{s.reason}")
        print()

    ex = report.stats.get("explain") or {}
    if ex.get("provider"):
        print(
            f"解释模型：{ex.get('provider')} / {ex.get('model')}　"
            f"已解读 {ex.get('explained')} 条，降级 {ex.get('degraded')} 条"
        )
    else:
        print("解释模型：未启用（规则兜底文案，结论不受影响）")


def _threshold_exit(report: Report, fail_on: str) -> int:
    fail_on = (fail_on or "none").lower()
    if fail_on == "none":
        return EXIT_OK
    if fail_on == "fatal" and report.counts()["fatal"] > 0:
        return EXIT_THRESHOLD
    if fail_on == "any" and len(report.problems) > 0:
        return EXIT_THRESHOLD
    return EXIT_OK


# ---------------------------------------------------------------------------
# inspect
# ---------------------------------------------------------------------------


def cmd_inspect(args: argparse.Namespace) -> int:
    from .eprj3 import Project

    project = Project.load(args.project)
    comps = project.components()
    pcb = project.pcb_components()
    payload: dict[str, Any] = {
        "project": {"path": str(project.root), "name": project.name},
        "files": [str(f.relative_to(project.root)) for f in project.files],
        "documents": project.doc_type_counts(),
        "records": project.record_type_counts(),
        "warnings": [w.to_dict() for w in project.warnings],
        "counts": {
            "components_total": len(comps),
            "components_schematic": len(project.schematic_components()),
            "components_pcb": len(pcb),
            "nets": len(project.nets()),
            "board_outlines": len(project.board_outlines()),
        },
        "components": [
            {
                "id": c.cid,
                "doc": c.doc.doc_type,
                "designator": c.designator,
                "device": c.device_name,
                "footprint_uuid": c.footprint_uuid,
                "pads": project.pads_of_component(c),
            }
            for c in comps
        ],
    }

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return EXIT_OK

    print(f"工程：{payload['project']['path']}（{payload['project']['name']}）")
    print(f"文件：{len(payload['files'])} 个")
    for f in payload["files"]:
        print(f"  - {f}")
    print()
    print("文档类型：")
    for k, v in payload["documents"].items():
        print(f"  {k:12} {v}")
    print()
    print("记录类型：")
    for k, v in payload["records"].items():
        print(f"  {k:12} {v}")
    print()
    print("统计：")
    for k, v in payload["counts"].items():
        print(f"  {k:26} {v}")
    print()
    print("器件：")
    for c in payload["components"]:
        pads = c["pads"]
        pad_str = ",".join(f"{p}={'∅' if not n else n}" for p, n in pads.items()) or "-"
        print(
            f"  [{c['doc']:8}] {c['designator'] or '(无位号)':8} "
            f"{c['device'] or '(未知器件)':22} 焊盘: {pad_str}"
        )
    if payload["warnings"]:
        print()
        print(f"⚠️  解析警告 {len(payload['warnings'])} 条：")
        for w in payload["warnings"][:10]:
            print(f"  - {w['file']}:{w['line']} {w['message']}")
    return EXIT_OK


# ---------------------------------------------------------------------------
# replay
# ---------------------------------------------------------------------------


def cmd_replay(args: argparse.Namespace) -> int:
    result = replay(args.report)
    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(result.summary())
    return EXIT_OK if result.consistent else EXIT_THRESHOLD


# ---------------------------------------------------------------------------
# providers / doctor
# ---------------------------------------------------------------------------


def cmd_providers(args: argparse.Namespace) -> int:
    from .providers import PRESETS

    if args.json:
        print(json.dumps({
            k: {"label": v.label, "model": v.model, "base_url": v.base_url,
                "key_env": v.key_env, "api": v.api}
            for k, v in PRESETS.items()
        }, ensure_ascii=False, indent=2))
        return EXIT_OK

    print("已收录的大模型厂商（加一家 = 加一行预设，不动业务代码）：")
    print()
    for key, p in PRESETS.items():
        print(f"  {key:10} {p.label:16} {p.model:28} key: {p.key_env}")
    print()
    print("用法：preflight scan <工程> --provider deepseek")
    print("未收录的厂商：同时给 --base-url / --model / --api-key 即可（OpenAI 兼容接口）。")
    return EXIT_OK


def cmd_doctor(args: argparse.Namespace) -> int:
    import platform

    ok = True
    print(f"preflight {__version__}")
    print(f"Python   {platform.python_version()}  ({sys.executable})")
    print(f"平台     {platform.platform()}")
    print()

    exe = find_executable()
    if exe:
        print(f"[✓] 嘉立创EDA CLI：{exe}")
    else:
        ok = False
        print("[×] 嘉立创EDA CLI：未找到（file 后端仍可用，DRC 检查会被跳过）")
        print("    → 安装『嘉立创EDA专业版』桌面客户端 4.1.60+，")
        print("      或设置 PREFLIGHT_LCEDA_EXE 指向可执行文件")

    mode, note = resolve_mode("auto")
    print(f"[i] 自动选择的后端：{mode}（{note}）")
    print()

    print("检查项：")
    for c in ALL_CHECKS:
        print(f"  - {c.check_id:14} {c.title}")
    print()

    print("大模型（可选，不配也能出完整报告）：")
    any_key = False
    for key in available_presets():
        import os

        from .providers import PRESETS
        env = PRESETS[key].key_env
        if os.environ.get(env):
            print(f"  [✓] {key:10} {env} 已设置")
            any_key = True
    if not any_key:
        print("  [ ] 没有检测到任何厂商 API key —— 报告会使用规则兜底文案")
        print("      例：set DEEPSEEK_API_KEY=sk-xxx   然后 --provider deepseek")
    print()

    print("结论：", "环境可用" if ok else "文件后端可用；装好编辑器后 DRC 会启用")
    return EXIT_OK


def cmd_bench(args: argparse.Namespace) -> int:
    """多模型兼容性评测：同一用例、同一提示词、同一校验，跑遍各家。"""
    from .bench import ProviderResult, load_cases, render_markdown, run_provider, write_results

    cases_path = Path(args.cases)
    cases = load_cases(cases_path)
    if args.limit:
        cases = cases[: args.limit]

    project = None
    if args.project:
        try:
            from .eprj3 import Project

            project = Project.load(args.project)
        except PreflightError as exc:
            print(f"[warn] 评测上下文工程加载失败，将不使用周边拓扑：{exc}", file=sys.stderr)

    names = [x.strip() for x in args.providers.split(",") if x.strip()]
    if not names:
        print("[错误] --providers 不能为空", file=sys.stderr)
        return EXIT_ERROR

    results: list[ProviderResult] = []
    for name in names:
        try:
            provider = build_provider(
                name, model=args.model, base_url=args.base_url, api_key=args.api_key
            )
        except ProviderError as exc:
            results.append(
                ProviderResult(provider=name, model="-", key=name, error=str(exc))
            )
            print(f"[skip] {name}：{exc}", file=sys.stderr)
            continue
        print(
            f"[run ] {provider.name} / {provider.model} —— {len(cases)} 条用例",
            file=sys.stderr,
        )
        results.append(run_provider(provider, project, cases, key=name))

    if args.out:
        written = write_results(results, Path(args.out), cases_path)
        if not args.json:
            print(f"\n结果已写入 {args.out}：", file=sys.stderr)
            for k, v in written.items():
                print(f"  [{k}] {v}", file=sys.stderr)

    if args.json:
        print(json.dumps([r.to_dict() for r in results], ensure_ascii=False, indent=2))
    else:
        print(render_markdown(results))
    return EXIT_OK


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="preflight",
        description="打样安检 PreFlight —— 打样前的嘉立创EDA工程体检与致命性分级",
        epilog="示例：preflight scan fixtures/dup_refdes --out reports",
    )
    ap.add_argument("--version", action="version", version=f"preflight {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("scan", help="体检一个 .eprj3 工程并出报告")
    p.add_argument("project", help="工程目录，或 .eprj3 索引文件")
    p.add_argument("--out", default=None, help="报告输出目录")
    p.add_argument("--format", default="html,md,json", help="报告格式，逗号分隔")
    p.add_argument("--json-out", default=None, help="单独指定 JSON 输出路径")
    p.add_argument("--only", default=None,
                   help=f"只跑指定检查项，逗号分隔：{', '.join(c.check_id for c in ALL_CHECKS)}")
    p.add_argument("--mode", default="auto", choices=["auto", "file", "cli"],
                   help="后端：file=只读工程文件(不需要编辑器)；cli=调编辑器(含DRC)；auto=自动")
    p.add_argument("--cli-exe", default=None, help="指定 lceda-pro 可执行文件路径")
    p.add_argument("--evidence", action="store_true", help="额外把每条结论的证据单独落盘")
    p.add_argument("--json", action="store_true", help="stdout 只输出 JSON")
    p.add_argument("--fail-on", default="none", choices=["none", "fatal", "any"],
                   help="命中阈值时退出码为 1（便于 CI）")
    _add_provider_args(p)
    p.set_defaults(func=cmd_scan)

    p = sub.add_parser("inspect", help="查看工程解析结果（了解 .eprj3 结构用）")
    p.add_argument("project")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_inspect)

    p = sub.add_parser("replay", help="回放验证一份报告里的结论")
    p.add_argument("report", help="scan 产出的 JSON 报告路径")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_replay)

    p = sub.add_parser("providers", help="列出支持的大模型厂商")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_providers)

    p = sub.add_parser("repair", help="生成修复方案并（可选）写回工程")
    p.add_argument("project", help="工程目录，或 .eprj3 索引文件")
    p.add_argument("--only", default=None,
                   help="只修某几类，逗号分隔：designator,board_outline")
    p.add_argument("--apply", action="store_true",
                   help="真正写入工程（默认只预览，不修改任何文件）")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_repair)

    p = sub.add_parser("bench", help="多模型兼容性评测（同一用例跑多家厂商）")
    p.add_argument("--providers", default="deepseek", help="逗号分隔的厂商名")
    p.add_argument("--cases", default="benchmark/cases.jsonl", help="评测用例文件")
    p.add_argument("--project", default="fixtures/clean", help="用于提供周边拓扑的工程")
    p.add_argument("--out", default=None, help="评测结果输出目录")
    p.add_argument("--limit", type=int, default=0, help="只跑前 N 条（0 = 全部）")
    p.add_argument("--model", default=None)
    p.add_argument("--base-url", default=None)
    p.add_argument("--api-key", default=None)
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_bench)

    p = sub.add_parser("doctor", help="环境自检")
    p.set_defaults(func=cmd_doctor)

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        return int(args.func(args))
    except ProjectParseError as exc:
        print(f"[工程解析失败] {exc}", file=sys.stderr)
        return EXIT_ERROR
    except CliNotAvailableError as exc:
        print(f"[CLI 不可用] {exc}", file=sys.stderr)
        return EXIT_ERROR
    except InvokeError as exc:
        print(f"[CLI 调用失败] {exc}", file=sys.stderr)
        return EXIT_ERROR
    except PreflightError as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return EXIT_ERROR
    except KeyboardInterrupt:
        print("\n已中断", file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":
    raise SystemExit(main())
