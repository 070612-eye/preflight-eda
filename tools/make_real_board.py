#!/usr/bin/env python3
"""用**真实客户端**造一块板子，并可选注入已知缺陷。

为什么需要这个工具？

我们自己构造的 fixtures（`fixtures/make_fixtures.py`）是按文档格式手写的，
容易"照着自己的理解写、照着自己的理解验"。而这个工具：

1. 通过 `lceda-pro invoke` 让**编辑器自己**创建工程、从系统库搜器件、放置器件、
   保存——产出的 `.eprj3` 是客户端的真实输出；
2. 再在文件层面**注入已知缺陷**（重号、空位号、封装错配），用来验证检查器。

这样检查器面对的就是真实数据，而不是我的想象。

用法：

    python tools/make_real_board.py --name ProbeA
    python tools/make_real_board.py --name ProbeB --faults
    python tools/make_real_board.py --name ProbeC --faults --out-dir fixtures

注意：需要已安装嘉立创EDA专业版，运行时会短暂弹出编辑器窗口。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from preflight.eprj3 import Project  # noqa: E402
from preflight.errors import PreflightError  # noqa: E402
from preflight.session import LcedaCli, probe_script  # noqa: E402

#: 要放置的器件。优先用立创有货的常规阻容 + 一颗 8 脚器件
DEVICE_KEYWORDS = [
    "0603WAF1001T5E",     # 1kΩ 0603 电阻
    "0603WAF1002T5E",     # 10kΩ 0603 电阻
    "CC0603KRX7R9BB104",  # 100nF 0603 电容
    "NE555",              # 8 脚定时器，用来覆盖多引脚器件
]


def _invoke(cli: LcedaCli, session: str, code: str, timeout_ms: int = 120_000) -> Any:
    res = cli.invoke(session, code=code, timeout_ms=timeout_ms)
    if not res.ok:
        raise PreflightError(f"invoke 失败：{res.error}")
    return res.value


def wait_for_project(cli: LcedaCli, session: str, attempts: int = 20) -> dict[str, Any]:
    """跨 invoke 轮询，直到工程树填充完成（单次 invoke 内等待无效）。"""
    last = None
    for _ in range(attempts):
        try:
            res = cli.invoke(session, code_file=probe_script("project"), timeout_ms=60_000)
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {exc}"
            time.sleep(1.5)
            continue
        if res.ok:
            value = res.value or {}
            boards = value.get("boards") or []
            if any(b.get("pcbUuid") for b in boards):
                return value
            last = f"boards={len(boards)}"
        else:
            last = str(res.error)
        time.sleep(1.5)
    raise PreflightError(f"等待工程就绪超时（最近状态：{last}）")


def create_project(cli: LcedaCli, session: str, name: str) -> dict[str, Any]:
    code = f"""
    const name = {json.dumps(name)};
    const uuid = await eda.dmt_Project.createProject(
      name, undefined, undefined, undefined, 'preflight 真实工程样本'
    );
    if (!uuid) return {{ ok: false, stage: 'createProject' }};
    const opened = await eda.dmt_Project.openProject(uuid);
    return {{ ok: true, uuid: uuid, opened: opened }};
    """
    result = _invoke(cli, session, code, timeout_ms=180_000)
    if not result.get("ok"):
        raise PreflightError(f"创建工程失败：{result}")
    return result


def place_components(cli: LcedaCli, session: str, page_uuid: str) -> list[dict[str, Any]]:
    """在原理图上放置若干器件，返回它们的位号与图元 id。"""
    open_code = f"""
    const tabId = await eda.dmt_EditorControl.openDocument({json.dumps(page_uuid)});
    await eda.dmt_EditorControl.waitForDocumentReady(tabId);
    return {{ tabId: tabId }};
    """
    _invoke(cli, session, open_code)

    search_code = f"""
    const keywords = {json.dumps(DEVICE_KEYWORDS, ensure_ascii=False)};
    const out = [];
    for (const kw of keywords) {{
      try {{
        const items = await eda.lib_Device.search(kw, undefined, undefined, undefined, 3, 1);
        out.push({{ keyword: kw, count: (items || []).length,
                    first: items && items[0] ? {{
                      name: items[0].name, uuid: items[0].uuid,
                      supplierId: items[0].supplierId || ''
                    }} : null }});
      }} catch (e) {{
        out.push({{ keyword: kw, error: String(e) }});
      }}
    }}
    return out;
    """
    searched = _invoke(cli, session, search_code, timeout_ms=180_000)
    print("  搜索器件:")
    for s in searched or []:
        if s.get("first"):
            print(f"    {s['keyword']:22} -> {s['first']['name']}  (LCSC {s['first'].get('supplierId','')})")
        else:
            print(f"    {s['keyword']:22} -> 未找到 ({s.get('error') or '空结果'})")

    placed: list[dict[str, Any]] = []
    counters = {"R": 0, "C": 0, "L": 0, "D": 0, "Q": 0, "U": 0}
    for idx, s in enumerate(searched or []):
        first = s.get("first")
        if not first:
            continue
        kw = s["keyword"]
        x = 1200 + idx * 900
        y = 1800

        # 按器件类型分配位号前缀，模仿真实标注结果
        upper = kw.upper()
        if "WAF" in upper or "RES" in upper:
            prefix = "R"
        elif "CC0" in upper or "CAP" in upper or "MLCC" in upper:
            prefix = "C"
        elif upper.startswith("NE") or "555" in upper:
            prefix = "U"
        else:
            prefix = "U"
        counters[prefix] += 1
        designator = f"{prefix}{counters[prefix]}"

        code = f"""
        const keyword = {json.dumps(kw)};
        const designator = {json.dumps(designator)};
        const items = await eda.lib_Device.search(keyword, undefined, undefined, undefined, 1, 1);
        if (!items || !items.length) return {{ ok: false, reason: '搜索无结果' }};
        const comp = await eda.sch_PrimitiveComponent.create(
          items[0], {x}, {y}, undefined, 0, false, true, true
        );
        if (!comp) return {{ ok: false, reason: 'create 返回空' }};
        const pid = comp.getState_PrimitiveId();
        await eda.sch_PrimitiveComponent.modify(pid, {{ designator: designator }});
        const refreshed = await eda.sch_PrimitiveComponent.get(pid);
        return {{
          ok: true,
          primitiveId: pid,
          designator: refreshed ? refreshed.getState_Designator() : designator,
          name: refreshed ? refreshed.getState_Name() : '',
          footprint: refreshed ? refreshed.getState_Footprint() : '',
          pins: refreshed && refreshed.getAllPins ? (refreshed.getAllPins() || []).length : 0
        }};
        """
        try:
            r = _invoke(cli, session, code, timeout_ms=180_000)
        except PreflightError as exc:
            print(f"    放置 {kw} 失败：{exc}")
            continue
        if not r.get("ok"):
            print(f"    放置 {kw} 失败：{r.get('reason')}")
            continue
        placed.append(r)
        print(
            f"    放置 {r.get('designator') or '(空位号)':8} "
            f"{kw:22} 引脚 {r.get('pins')}"
        )
    return placed


def save_project(cli: LcedaCli, session: str) -> None:
    _invoke(cli, session, "await eda.sch_Document.save(); return true;", timeout_ms=120_000)
    _invoke(
        cli, session,
        "try { await eda.pcb_Document.save(); } catch (e) {} return true;",
        timeout_ms=120_000,
    )


def import_changes_to_pcb(cli: LcedaCli, session: str, pcb_uuid: str) -> dict[str, Any]:
    """把原理图变更导入 PCB。

    这一步是**未连接焊盘检查能在真实工程上生效的前提**：
    器件只放在原理图、没有导入 PCB 时，PCB 里根本没有 COMPONENT 与 PAD_NET 记录，
    检查器只能报「工程里没有 PCB 器件实例」而跳过。
    """
    code = f"""
    const pcbUuid = {json.dumps(pcb_uuid)};
    const out = {{ opened: false, imported: null, error: '' }};
    try {{
      const tabId = await eda.dmt_EditorControl.openDocument(pcbUuid);
      await eda.dmt_EditorControl.waitForDocumentReady(tabId);
      out.opened = true;
      await new Promise((r) => setTimeout(r, 1500));
    }} catch (e) {{
      out.error = 'open: ' + String(e);
      return out;
    }}
    try {{
      out.imported = await eda.pcb_Document.importChanges();
    }} catch (e) {{
      out.error = 'importChanges: ' + String(e);
    }}
    try {{ await eda.pcb_Document.save(); }} catch (e) {{ }}
    return out;
    """
    return _invoke(cli, session, code, timeout_ms=300_000)


def find_project_dir(project_root: Path, friendly: str) -> Path | None:
    """在客户端工程目录里找到刚创建的那个工程文件夹。"""
    if not project_root.exists():
        return None
    candidates = [
        d for d in project_root.iterdir()
        if d.is_dir() and friendly.lower() in d.name.lower()
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda p: p.stat().st_mtime)


# ---------------------------------------------------------------------------
# 缺陷注入（文件层面，可复现）
# ---------------------------------------------------------------------------


def _rewrite_attr(path: Path, parent_id: str, key: str, new_value: str) -> int:
    """把某条 ATTR 记录的 value 改掉。返回修改行数。"""
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    changed = 0
    out: list[str] = []
    for line in lines:
        idx = line.find("||")
        if idx == -1:
            out.append(line)
            continue
        try:
            shell = json.loads(line[:idx])
            payload_text = line[idx + 2 :].strip()
            if payload_text.endswith("|"):
                payload_text = payload_text[:-1]
            payload = json.loads(payload_text) if payload_text else {}
        except json.JSONDecodeError:
            out.append(line)
            continue

        if (
            shell.get("type") == "ATTR"
            and isinstance(payload, dict)
            and payload.get("parentId") == parent_id
            and payload.get("key") == key
        ):
            payload["value"] = new_value
            new_line = (
                json.dumps(shell, ensure_ascii=False)
                + "||"
                + json.dumps(payload, ensure_ascii=False)
                + "|"
            )
            out.append(new_line)
            changed += 1
        else:
            out.append(line)

    if changed:
        path.write_text("\n".join(out) + "\n", encoding="utf-8", newline="\n")
    return changed


def inject_faults(project_dir: Path) -> dict[str, Any]:
    """注入三类已知缺陷，并返回注入清单（供测试断言）。"""
    project = Project.load(project_dir)
    comps = [c for c in project.schematic_components() if not c.is_annotation]
    if len(comps) < 3:
        raise PreflightError(f"器件太少（{len(comps)} 个），无法注入三类缺陷")

    esch2 = sorted(project_dir.glob("sch/**/*.esch2"))[0]
    actions: list[dict[str, Any]] = []

    # 缺陷 1：两个器件同号（都改成 R1）
    a, b = comps[0], comps[1]
    for c in (a, b):
        n = _rewrite_attr(esch2, c.cid, "Designator", "R1")
        actions.append({"fault": "duplicate_designator", "component": c.cid,
                        "old": c.designator, "new": "R1", "lines": n})

    # 缺陷 2：一个器件位号为空
    c0 = comps[2]
    n = _rewrite_attr(esch2, c0.cid, "Designator", "")
    actions.append({"fault": "missing_designator", "component": c0.cid,
                    "old": c0.designator, "new": "", "lines": n})

    # 缺陷 3：封装错配（把一个器件的封装指向焊盘数不同的另一个封装）
    footprints = {d.uuid: len(d.of_type("PAD")) for d in project.documents_of("FOOTPRINT")}
    symbols = {d.uuid: len(d.of_type("PIN")) for d in project.documents_of("SYMBOL")}
    target = None
    for comp in comps:
        fw = comp.footprint_uuid
        own_pads = footprints.get(fw, 0)
        for fuuid, pads in footprints.items():
            if pads and own_pads and pads != own_pads:
                target = (comp, fuuid, own_pads, pads)
                break
        if target:
            break
    if target:
        comp, fuuid, own_pads, new_pads = target
        n = _rewrite_attr(esch2, comp.cid, "Footprint", fuuid)
        actions.append({
            "fault": "pin_pad_mismatch", "component": comp.cid,
            "designator": comp.designator, "from_pads": own_pads,
            "to_pads": new_pads, "to_footprint": fuuid, "lines": n,
        })
    else:
        actions.append({"fault": "pin_pad_mismatch", "skipped": "没有焊盘数不同的封装可替换"})

    return {"file": str(esch2), "actions": actions, "symbols": symbols}


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------


def client_projects_dir(cli: LcedaCli) -> Path:
    """取客户端认可的工程根目录。

    实测：`lceda-pro open --path` 只能打开客户端工程目录（APP_PROJECT_DIR）里的工程，
    放在 TEMP 里的工程会「打开成功但工作区没有板子」。所以造板必须先落在那里。
    """
    session = None
    try:
        session = cli.open()
        res = cli.invoke(
            session,
            code="return await eda.sys_FileSystem.getProjectsPaths();",
            timeout_ms=60_000,
        )
        if res.ok and res.value:
            return Path(str(res.value[0]))
    finally:
        if session:
            cli.close(session, destroy=True)

    fallback = Path.home() / "Documents" / "LCEDA-Pro" / "projects"
    return fallback


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="用真实客户端造板子（可选注入缺陷）")
    ap.add_argument("--name", default=f"PreFlightReal_{int(time.time())}", help="输出工程名")
    ap.add_argument("--from", dest="src", default=str(ROOT / "fixtures" / "real_blank"),
                    help="用作底板的已有工程（会被复制，不会被修改）")
    ap.add_argument("--out-dir", default=str(ROOT / "fixtures"), help="最终复制到哪个目录")
    ap.add_argument("--faults", action="store_true", help="注入三类已知缺陷")
    args = ap.parse_args(argv)

    src = Path(args.src)
    if not src.exists():
        print(f"[错误] 底板工程不存在：{src}", file=sys.stderr)
        return 2

    cli = LcedaCli()
    print(f"CLI: {cli.exe}")

    # ---- 1. 先在客户端工程目录里落一份（否则打不开） ----
    projects_root = client_projects_dir(cli)
    print(f"客户端工程目录: {projects_root}")
    work = projects_root / args.name
    if work.exists():
        shutil.rmtree(work)
    shutil.copytree(src, work)
    index = sorted(work.glob("*.eprj3"))
    if not index:
        print(f"[错误] 复制后找不到 .eprj3 索引：{work}", file=sys.stderr)
        return 2
    index_file = index[0].resolve()
    print(f"工作副本: {work}")

    # ---- 2. 用 --path 打开（绝对路径，实测必须） ----
    session = None
    try:
        session = cli.open(index_file)
        print(f"会话: {session}")

        print("等待工程就绪（跨调用轮询）…")
        ready = wait_for_project(cli, session)
        boards = ready.get("boards") or []
        print(f"  板子: {[b.get('name') for b in boards]}")
        page_uuid = next((b.get("pageUuid") for b in boards if b.get("pageUuid")), "")
        if not page_uuid:
            raise PreflightError("没有拿到原理图页面 uuid")

        print("放置器件…")
        placed = place_components(cli, session, page_uuid)
        print(f"  共放置 {len(placed)} 个器件")

        pcb_uuid = next((b.get("pcbUuid") for b in boards if b.get("pcbUuid")), "")
        if pcb_uuid:
            print("把原理图变更导入 PCB（让焊盘网络真实存在）…")
            imported = import_changes_to_pcb(cli, session, pcb_uuid)
            print(f"  importChanges: {imported}")

        print("保存…")
        save_project(cli, session)
    except PreflightError as exc:
        print(f"[失败] {exc}", file=sys.stderr)
        return 1
    finally:
        if session:
            cli.close(session, destroy=True)

    # ---- 3. 复制回项目仓库 ----
    out_root = Path(args.out_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    dest = out_root / args.name
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(work, dest)
    print(f"已复制到: {dest}")

    if args.faults:
        print("注入缺陷…")
        report = inject_faults(dest)
        for a in report["actions"]:
            print(f"  {a}")
        (dest / "_injected_faults.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8", newline="\n",
        )
        print("缺陷清单已写入 _injected_faults.json")

    print("\n完成。用下面的命令查看结果：")
    print(f'  python run.py inspect "{dest}"')
    print(f'  python run.py scan "{dest}" --mode file')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
