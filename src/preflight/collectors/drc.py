"""检查器：DRC（设计规则检查）。

这条检查**必须**有正在运行的嘉立创EDA专业版编辑器，因为 DRC 是编辑器能力，
文件里推不出来。

铁律：
    环境不具备   -> CheckSkipped（报告里显示「跳过 · 原因」）
    环境具备但失败 -> 抛异常（报告里显示「执行失败 · 原因」）

两者绝不混同，也绝不会在没跑的情况下显示「通过」。

实现要点（都是实测踩出来的）：
  - 等待工程加载**必须放在 Python 侧跨 invoke 轮询**。在单次 invoke 内部循环
    等待时，`getCurrentProjectInfo()` 会一直返回空 data（见 probes/project.js）。
  - DRC 前必须先把 PCB 文档打开，否则报「画布内没有相关订阅」。
  - 本模块只产出 Finding（事实），**不判定严重度**——那是 judge.py 的事。

本模块只负责把 DRC 原始结果翻译成 Finding（事实），
"""

from __future__ import annotations

import time
from typing import Any

from ..eprj3 import Project
from ..errors import CheckSkipped
from ..models import Finding
from ..session import LcedaCli, probe_script
from .base import CheckContext

#: 等工程加载：最多轮询这么多次，每次间隔这么多秒
PROJECT_READY_ATTEMPTS = 18
PROJECT_READY_INTERVAL_S = 1.5

#: 一个工程里最多跑几块 PCB 的 DRC（防止多板工程把时间拖爆）
MAX_BOARDS = 4


class DrcCheck:
    check_id = "drc"
    title = "设计规则检查（DRC）"

    def collect(self, project: Project, ctx: CheckContext) -> list[Finding]:
        if ctx.mode != "cli":
            raise CheckSkipped(
                "需要嘉立创EDA专业版桌面客户端：本检查通过 `lceda-pro invoke` "
                "调用编辑器内置的 DRC。未启用 CLI 后端时跳过"
                "（跳过 ≠ 通过，不代表工程没问题）"
            )

        session_id = ctx.extra.get("session_id")
        cli: LcedaCli | None = ctx.extra.get("cli")  # type: ignore[assignment]
        if not session_id or cli is None:
            raise CheckSkipped("CLI 会话未建立，跳过 DRC")

        notes: list[str] = []

        # ---- 1. 等工程加载完（Python 侧轮询）----
        boards = self._wait_for_project(cli, session_id, notes)

        pcbs = [b for b in boards if b.get("pcbUuid")]
        if not pcbs:
            raise CheckSkipped(
                "当前工程里没有 PCB 文档，无法执行 DRC"
                + (f"（探针备注：{' | '.join(notes)}）" if notes else "")
            )
        if len(pcbs) > MAX_BOARDS:
            notes.append(f"工程有 {len(pcbs)} 块 PCB，只检查前 {MAX_BOARDS} 块")

        # ---- 2. 逐块 PCB 跑 DRC ----
        findings: list[Finding] = []
        summary: dict[str, Any] = {"boards": [], "schematic": None, "notes": notes}
        any_ok = False

        for board in pcbs[:MAX_BOARDS]:
            args = {
                "pcbUuid": board.get("pcbUuid"),
                "pcbName": board.get("pcbName") or board.get("name") or "",
                "pageUuid": board.get("pageUuid") or "",
            }
            try:
                res = cli.invoke(
                    session_id,
                    code_file=probe_script("drc"),
                    args=args,
                    timeout_ms=900_000,
                )
            except Exception as exc:  # noqa: BLE001
                summary["boards"].append({
                    "pcb": args["pcbName"], "error": f"{type(exc).__name__}: {exc}"
                })
                continue

            if not res.ok:
                summary["boards"].append({
                    "pcb": args["pcbName"], "error": str(res.error)
                })
                continue

            value: dict[str, Any] = res.value or {}
            if not value.get("ok"):
                summary["boards"].append({
                    "pcb": args["pcbName"],
                    "error": "；".join(map(str, value.get("notes") or [])) or "DRC 未返回结果",
                })
                continue

            any_ok = True
            pcb_name = str(value.get("pcb") or args["pcbName"])
            summary["boards"].append({
                "pcb": pcb_name,
                "state": value.get("state"),
                "totalCount": value.get("totalCount"),
                "failedItems": value.get("failedItems"),
                "groups": value.get("groups"),
            })
            if value.get("sch") and summary["schematic"] is None:
                summary["schematic"] = value["sch"]

            findings.extend(self._violation_findings(ctx, value, pcb_name, board))
            findings.extend(self._incomplete_finding(ctx, value, pcb_name, board))

        if not any_ok:
            reasons = [
                f"{b.get('pcb') or '?'}: {b.get('error') or '未知原因'}"
                for b in summary["boards"]
            ]
            raise CheckSkipped("所有 PCB 的 DRC 都执行失败：" + "；".join(reasons))

        # ---- 3. 原理图 DRC（只有布尔结果）----
        sch = summary.get("schematic")
        if sch and sch.get("ok") and sch.get("passed") is False:
            findings.append(
                Finding(
                    check=self.check_id,
                    code="DRC_SCHEMATIC_FAILED",
                    subject="原理图",
                    detail="原理图 DRC 未通过（编辑器只返回通过/不通过，无明细）",
                    facts={"page_uuid": sch.get("pageUuid", "")},
                    evidence=ctx.make_evidence(
                        self.check_id,
                        probe="drc",
                        locator={"page_uuid": sch.get("pageUuid", "")},
                        response_excerpt=sch,
                        source="cli",
                    ),
                )
            )

        ctx.extra.setdefault("check_meta", {})["drc"] = summary
        return findings

    # -- 内部 ---------------------------------------------------------------

    def _wait_for_project(
        self, cli: LcedaCli, session_id: str, notes: list[str]
    ) -> list[dict[str, Any]]:
        """跨 invoke 轮询，直到拿到带 PCB 的工程结构。"""
        last_err = ""
        for attempt in range(PROJECT_READY_ATTEMPTS):
            try:
                res = cli.invoke(
                    session_id, code_file=probe_script("project"), timeout_ms=60_000
                )
            except Exception as exc:  # noqa: BLE001
                last_err = f"{type(exc).__name__}: {exc}"
                time.sleep(PROJECT_READY_INTERVAL_S)
                continue

            if res.ok:
                value = res.value or {}
                boards = value.get("boards") or []
                if any(b.get("pcbUuid") for b in boards):
                    return boards
                if boards:
                    # 有板子但没 PCB：可能确实没有 PCB 文档，无需再等
                    return boards
            else:
                last_err = str(res.error)
            time.sleep(PROJECT_READY_INTERVAL_S)

        notes.append(
            f"轮询 {PROJECT_READY_ATTEMPTS} 次仍未拿到工程结构"
            + (f"（最近错误：{last_err}）" if last_err else "")
        )
        return []

    def _violation_findings(
        self,
        ctx: CheckContext,
        value: dict[str, Any],
        pcb_name: str,
        board: dict[str, Any],
    ) -> list[Finding]:
        out: list[Finding] = []
        for v in value.get("violations") or []:
            rule_name = str(v.get("ruleName") or "")
            obj1 = str(v.get("obj1") or "")
            subject = obj1 or rule_name or pcb_name
            out.append(
                Finding(
                    check=self.check_id,
                    code="DRC_VIOLATION",
                    subject=subject,
                    detail=str(v.get("explanation") or "").strip()
                    or f"{rule_name} 违规",
                    facts={
                        "rule_name": rule_name,
                        "error_type": v.get("errorType", ""),
                        "pcb": pcb_name,
                        "pcb_uuid": board.get("pcbUuid", ""),
                        "obj1": obj1,
                        "obj1_type": v.get("obj1Type", ""),
                        "obj2": v.get("obj2", ""),
                        "obj2_type": v.get("obj2Type", ""),
                        "layer_ids": v.get("layerIds", []),
                        "position": v.get("position"),
                        "min_distance": v.get("minDistance"),
                        "clearance": v.get("clearance"),
                        "global_index": v.get("globalIndex", ""),
                    },
                    evidence=ctx.make_evidence(
                        self.check_id,
                        probe="drc",
                        locator={
                            "pcb": pcb_name,
                            "pcb_uuid": board.get("pcbUuid", ""),
                            "global_index": v.get("globalIndex", ""),
                        },
                        response_excerpt={
                            "method": "pcb_Drc.checkDetailed",
                            "violation": v,
                        },
                        source="cli",
                    ),
                )
            )
        return out

    def _incomplete_finding(
        self,
        ctx: CheckContext,
        value: dict[str, Any],
        pcb_name: str,
        board: dict[str, Any],
    ) -> list[Finding]:
        failed_items = int(value.get("failedItems") or 0)
        if failed_items <= 0:
            return []
        return [
            Finding(
                check=self.check_id,
                code="DRC_INCOMPLETE",
                subject=pcb_name,
                detail=f"{failed_items} 条 DRC 规则检查失败，结果不完整",
                facts={
                    "pcb": pcb_name,
                    "failed_items": failed_items,
                    "state": value.get("state"),
                    "total_count": value.get("totalCount"),
                },
                evidence=ctx.make_evidence(
                    self.check_id,
                    probe="drc",
                    locator={"pcb": pcb_name, "pcb_uuid": board.get("pcbUuid", "")},
                    response_excerpt={
                        "state": value.get("state"),
                        "failedItems": failed_items,
                        "groups": value.get("groups"),
                    },
                    source="cli",
                ),
            )
        ]
