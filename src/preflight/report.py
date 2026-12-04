"""报告层：把 Report 渲染成给人看的 HTML / Markdown，以及给机器看的 JSON。

HTML 里每一条结论下面都有一个可展开的「证据」区块，里面是：

- 产生这条结论的**可复现命令**（复制到终端就能自己验一遍）
- 探针返回的 **JSON 片段**
- 证据文件的路径

这是本工具和其他"体检工具"最大的区别：
不是让你相信我，而是让你能自己验证我。
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path
from typing import Any

from .models import Problem, Report, SEVERITY_ORDER, Severity

# ---------------------------------------------------------------------------
# HTML
# ---------------------------------------------------------------------------

_CSS = """
:root{--bg:#0f1115;--card:#171a21;--fg:#e6e8ee;--dim:#9aa3b2;--line:#252a34;
--fatal:#ff5c5c;--yield:#ffb020;--hint:#6b7a90;--ok:#3ecf8e;--accent:#4a8cff}
*{box-sizing:border-box}
body{margin:0;padding:32px 20px;background:var(--bg);color:var(--fg);
font:15px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:920px;margin:0 auto}
h1{font-size:26px;margin:0 0 6px}
.sub{color:var(--dim);font-size:13px;margin-bottom:26px}
.cards{display:flex;gap:12px;margin:0 0 8px;flex-wrap:wrap}
.card{flex:1;min-width:130px;background:var(--card);border:1px solid var(--line);
border-radius:12px;padding:16px 18px}
.card .n{font-size:30px;font-weight:700;line-height:1.1}
.card .l{font-size:12px;color:var(--dim);margin-top:4px}
.card.fatal .n{color:var(--fatal)}.card.yield .n{color:var(--yield)}
.card.hint .n{color:var(--hint)}.card.ok .n{color:var(--ok)}
.verdict{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:14px 18px;margin:18px 0 26px;font-size:14px}
.verdict b{color:var(--fatal)}
h2{font-size:17px;margin:30px 0 12px;padding-bottom:8px;border-bottom:1px solid var(--line)}
.item{background:var(--card);border:1px solid var(--line);border-left-width:4px;
border-radius:10px;padding:14px 16px;margin:10px 0}
.item.fatal{border-left-color:var(--fatal)}
.item.yield{border-left-color:var(--yield)}
.item.hint{border-left-color:var(--hint)}
.head{display:flex;gap:10px;align-items:baseline;flex-wrap:wrap}
.badge{font-size:11px;padding:2px 8px;border-radius:20px;font-weight:600;white-space:nowrap}
.badge.fatal{background:rgba(255,92,92,.15);color:var(--fatal)}
.badge.yield{background:rgba(255,176,32,.15);color:var(--yield)}
.badge.hint{background:rgba(107,122,144,.2);color:var(--hint)}
.title{font-weight:600}
.meta{font-size:12px;color:var(--dim);margin-top:6px;font-family:ui-monospace,Consolas,monospace}
p{margin:8px 0}
.fix{color:var(--ok)}
details{margin-top:10px;border-top:1px dashed var(--line);padding-top:8px}
summary{cursor:pointer;font-size:12px;color:var(--accent);outline:none}
pre{background:#0b0d11;border:1px solid var(--line);border-radius:8px;padding:10px;
overflow:auto;font-size:12px;line-height:1.5;color:#c8d0dc}
.tag{display:inline-block;font-size:11px;color:var(--dim);border:1px solid var(--line);
border-radius:6px;padding:1px 7px;margin-right:6px}
.skipped{background:rgba(255,176,32,.08);border:1px solid rgba(255,176,32,.3);
border-radius:10px;padding:12px 16px;margin:10px 0;font-size:13px}
table.checks{width:100%;border-collapse:collapse;font-size:13px;
background:var(--card);border:1px solid var(--line);border-radius:10px;overflow:hidden}
table.checks th{text-align:left;padding:9px 12px;background:#12151b;color:var(--dim);
font-weight:600;font-size:12px;border-bottom:1px solid var(--line)}
table.checks td{padding:9px 12px;border-bottom:1px solid var(--line);vertical-align:top}
table.checks tr:last-child td{border-bottom:none}
table.checks td.num{text-align:right;color:var(--dim);font-family:ui-monospace,Consolas,monospace}
.chip{display:inline-block;font-size:11px;padding:2px 9px;border-radius:20px;font-weight:600}
.chip.ok{background:rgba(62,207,142,.15);color:var(--ok)}
.chip.fatal{background:rgba(255,92,92,.15);color:var(--fatal)}
.badge.label{background:rgba(74,140,255,.18);color:var(--accent)}
.chip.hint{background:rgba(107,122,144,.2);color:var(--hint)}
.dual{margin:8px 0 2px;padding:7px 11px;border-radius:8px;
background:rgba(74,140,255,.08);border:1px solid rgba(74,140,255,.25);font-size:13px}
.dual b{color:var(--fg)}
.dual b.sug{color:var(--accent)}
.dual .hint-text{color:var(--dim);font-size:12px}
.incomplete{background:rgba(255,92,92,.08);border:1px solid rgba(255,92,92,.35);
border-radius:10px;padding:14px 18px;margin:18px 0;font-size:14px}
.incomplete b{color:var(--fatal)}
.foot{margin-top:34px;padding-top:14px;border-top:1px solid var(--line);
color:var(--dim);font-size:12px}
"""

_VERDICT = {
    "fatal": "先别下单：有致命问题，改完再打样。",
    "yield": "可以打样，但下面这些问题建议先处理，能少一次返工。",
    "hint": "没有发现致命问题，可以直接打样。",
}


def conclusion(report: Report) -> tuple[str, str]:
    """整体结论（单一来源）。

    历史上 HTML 模板与命令行摘要各写了一份判定逻辑，结果改了报告没改终端，
    终端还显示「先别下单」而报告已经显示「结论不完整」。这里收敛成一处。

    优先级（立项书第五节）：跳过 > 致命 > 影响良率 > 通过。
    「存在跳过项时必须显著标注结论不完整，禁止给出整体通过结论」——
    所以跳过优先于一切，哪怕同时发现了致命问题。
    """
    counts = report.counts()
    skipped_n = len(report.skipped)

    if skipped_n:
        if counts["fatal"]:
            return (
                f"结论不完整：已发现 {counts['fatal']} 条致命问题，"
                f"且仍有 {skipped_n} 项检查未执行",
                "fatal",
            )
        return (
            f"结论不完整：{skipped_n} 项检查未执行，不能给出整体通过结论",
            "hint",
        )
    if counts["fatal"]:
        return (
            f"整体结论：不建议下单 —— 存在 {counts['fatal']} 条致命问题。",
            "fatal",
        )
    if counts["yield"]:
        return (
            f"整体结论：可下单但有风险 —— 存在 {counts['yield']} 条影响良率的问题。",
            "yield",
        )
    return ("整体结论：通过 —— 本次启用的检查项均未发现问题。", "ok")


def _esc(x: Any) -> str:
    return html.escape("" if x is None else str(x))


def _json_block(obj: Any, limit: int = 2400) -> str:
    text = json.dumps(obj, ensure_ascii=False, indent=2)
    if len(text) > limit:
        text = text[:limit] + "\n… （已截断，完整内容见证据文件）"
    return _esc(text)


def _check_status_rows(report: Report) -> list[dict[str, Any]]:
    """汇总每个检查项的执行情况。

    这张表解决一个很容易被误解的问题：
    「报告里没有 DRC 相关问题」到底是**DRC 通过了**，还是**DRC 根本没跑**？
    必须让读者一眼分清 通过 / 有问题 / 跳过 三种状态。
    """
    stats = report.stats or {}
    counts: dict[str, int] = {}
    for p in report.problems:
        counts[p.finding.check] = counts.get(p.finding.check, 0) + 1

    skipped = {s.check: s.reason for s in report.skipped}
    meta = stats.get("check_meta") or {}
    timings = stats.get("check_timings") or {}

    rows: list[dict[str, Any]] = []
    for check in stats.get("checks_run", []):
        if check in skipped:
            status = "跳过"
            tone = "hint"
            detail = skipped[check]
        elif counts.get(check):
            status = "发现问题"
            tone = "fatal"
            detail = f"{counts[check]} 条"
        else:
            status = "通过"
            tone = "ok"
            detail = "—"

        if check == "drc":
            drc = meta.get("drc") or {}
            boards = drc.get("boards") or []
            if boards:
                b = boards[0]
                detail = (
                    f"state={b.get('state')}　违规 {b.get('totalCount')} 条"
                    f"　规则失败 {b.get('failedItems')} 条"
                )
            elif drc.get("schematic"):
                sch = drc["schematic"]
                detail = f"原理图 DRC 通过={sch.get('passed')}"

        rows.append({
            "check": check,
            "status": status,
            "tone": tone,
            "detail": detail,
            "seconds": timings.get(check),
        })
    return rows


def _render_check_table_html(report: Report) -> str:
    rows = _check_status_rows(report)
    if not rows:
        return ""
    body = []
    for r in rows:
        secs = f"{r['seconds']:.2f}s" if isinstance(r["seconds"], (int, float)) else "—"
        body.append(
            f"<tr><td><code>{_esc(r['check'])}</code></td>"
            f'<td><span class="chip {r["tone"]}">{_esc(r["status"])}</span></td>'
            f"<td>{_esc(r['detail'])}</td><td class='num'>{_esc(secs)}</td></tr>"
        )
    return (
        "<h2>检查项执行情况</h2>"
        '<table class="checks"><thead><tr>'
        "<th>检查项</th><th>状态</th><th>说明</th><th>耗时</th>"
        "</tr></thead><tbody>" + "".join(body) + "</tbody></table>"
    )


def _render_item(p: Problem) -> str:
    sev = p.severity.value
    ev = p.finding.evidence
    degraded = (
        f'<span class="tag">未解读 · {_esc(p.degrade_reason)}</span>' if p.degraded else ""
    )
    # 双轨展示：规则判定与模型建议不一致时，并列显示，不改变结论
    dual = ""
    if p.has_disagreement and p.model_suggestion is not None:
        dual = (
            f'<div class="dual">规则判定：<b>{_esc(p.severity.label)}</b>'
            f'　｜　模型建议：<b class="sug">{_esc(p.model_suggestion.label)}</b>'
            f'　<span class="hint-text">（仅建议，不改判）</span></div>'
        )
    labels_html = "".join(
        f'<span class="badge label">{_esc(x)}</span>' for x in p.labels
    )
    evidence_html = ""
    if ev is not None:
        evidence_html = f"""
    <details>
      <summary>证据：这条结论是怎么算出来的（可自行复跑）</summary>
      <p><span class="tag">来源 {_esc(ev.source)}</span><span class="tag">探针 {_esc(ev.probe)}</span></p>
      <pre>{_esc(ev.command)}</pre>
      <p style="color:var(--dim);font-size:12px">探针返回摘要：</p>
      <pre>{_json_block(ev.response_excerpt)}</pre>
      <p class="meta">定位：{_esc(json.dumps(ev.locator, ensure_ascii=False))}</p>
    </details>"""

    return f"""
  <div class="item {sev}">
    <div class="head">
      <span class="badge {sev}">{_esc(p.severity.label)}</span>{labels_html}
      <span class="title">{_esc(p.title)}</span>
    </div>
    <div class="meta">{_esc(p.code)} · {_esc(p.subject)}{degraded}</div>
    {dual}
    <p>{_esc(p.explain)}</p>
    <p class="fix"><b>怎么改：</b>{_esc(p.fix)}</p>{evidence_html}
  </div>"""


def render_html(report: Report, title: str | None = None) -> str:
    counts = report.counts()
    total = len(report.problems)
    headline = title or f"打样安检报告 · {report.project_name}"

    skipped_n = len(report.skipped)
    verdict, vclass = conclusion(report)

    incomplete_html = ""
    if skipped_n:
        incomplete_html = (
            '<div class="incomplete"><b>⚠️ 结论不完整：</b>'
            f"本次有 <b>{skipped_n}</b> 项检查未执行（原因见下方「已跳过」）。"
            "这些项的结果未知，不能据此推断工程没问题。</div>"
        )

    sections = []
    for sev in SEVERITY_ORDER:
        group = [p for p in report.sorted_problems() if p.severity == sev]
        if not group:
            continue
        sections.append(f"<h2>{sev.emoji} {sev.label} · {len(group)} 条</h2>")
        sections.extend(_render_item(p) for p in group)

    if not total:
        if skipped_n:
            title = f"已执行的 {len(report.stats.get('checks_run', [])) - skipped_n} 项检查未发现问题"
            note = (
                "但仍有检查项未执行，结果未知。**这不等于工程没问题**，"
                "请先解决「已跳过」列表里的环境问题后重跑。"
            )
        else:
            title = "本次检查未发现问题"
            note = "注意：这只代表本次启用的检查项都通过了，不代表工程一定没问题。"
        sections.append(
            '<div class="item hint"><div class="head">'
            f'<span class="badge hint">{"结论不完整" if skipped_n else "通过"}</span>'
            f'<span class="title">{_esc(title)}</span></div>'
            f"<p>{_esc(note)}</p></div>"
        )

    skipped_html = ""
    if report.skipped:
        rows = "".join(
            f"<div><b>{_esc(s.check)}</b>：{_esc(s.reason)}</div>" for s in report.skipped
        )
        skipped_html = (
            f'<h2>⚠️ 已跳过 {len(report.skipped)} 项检查</h2>'
            f'<div class="skipped">{rows}</div>'
        )

    stats = report.stats or {}
    explain_meta = stats.get("explain") or {}
    provider_line = (
        f"{_esc(explain_meta.get('provider'))} / {_esc(explain_meta.get('model'))}"
        if explain_meta.get("provider")
        else "未启用（规则兜底文案）"
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{_esc(headline)}</title><style>{_CSS}</style></head>
<body><div class="wrap">
  <h1>{_esc(headline)}</h1>
  <div class="sub">
    工程：{_esc(report.project_path)} · 生成时间：{_esc(report.generated_at)}
    · 后端：{_esc(report.mode)} · 耗时 {report.duration_s:.2f}s
  </div>

  <div class="cards">
    <div class="card fatal"><div class="n">{counts["fatal"]}</div><div class="l">🔴 致命</div></div>
    <div class="card yield"><div class="n">{counts["yield"]}</div><div class="l">🟡 影响良率</div></div>
    <div class="card hint"><div class="n">{counts["hint"]}</div><div class="l">⚪ 建议</div></div>
    <div class="card ok"><div class="n">{total}</div><div class="l">问题总计</div></div>
  </div>

  <div class="verdict"><b>{_esc(verdict)}</b></div>
  {incomplete_html}

  {_render_check_table_html(report)}

  {''.join(sections)}
  {skipped_html}

  <div class="foot">
    检查项：{_esc("、".join(stats.get("checks_run", [])) or "—")}<br>
    解释模型：{provider_line}<br>
    降级条目：{report.degraded_count()} / {total}
    （降级=未经过模型解读，使用规则兜底文案，不影响结论本身）<br>
    工具：preflight {_esc(report.tool_version)} ·
    本报告由确定性检查生成，每条结论均附可复现命令。
  </div>
</div></body></html>
"""


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------


def render_markdown(report: Report) -> str:
    counts = report.counts()
    lines: list[str] = []
    lines.append(f"# 打样安检报告 · {report.project_name}")
    lines.append("")
    lines.append(f"- 工程：`{report.project_path}`")
    lines.append(f"- 生成时间：{report.generated_at}")
    lines.append(f"- 后端：`{report.mode}`　耗时：{report.duration_s:.2f}s")
    lines.append("")
    lines.append("| 致命 | 影响良率 | 建议 | 总计 |")
    lines.append("|---:|---:|---:|---:|")
    lines.append(
        f"| {counts['fatal']} | {counts['yield']} | {counts['hint']} | {len(report.problems)} |"
    )
    lines.append("")

    if report.skipped:
        lines.append(
            f"> ⚠️ **结论不完整**：本次有 {len(report.skipped)} 项检查未执行"
            "（原因见文末），这些项结果未知，不能据此推断工程没问题。"
        )
        lines.append("")

    # 整体结论（与 HTML / 命令行共用同一实现，避免分叉）
    verdict, _tone = conclusion(report)
    lines.append(f"**{verdict}**")
    lines.append("")

    rows = _check_status_rows(report)
    if rows:
        lines.append("## 检查项执行情况")
        lines.append("")
        lines.append("| 检查项 | 状态 | 说明 |")
        lines.append("|---|---|---|")
        for r in rows:
            lines.append(f"| `{r['check']}` | {r['status']} | {r['detail']} |")
        lines.append("")
        lines.append("> 「跳过」不等于「通过」：环境不具备时检查没有执行，不能推断工程没问题。")
        lines.append("")

    for sev in SEVERITY_ORDER:
        group = [p for p in report.sorted_problems() if p.severity == sev]
        if not group:
            continue
        lines.append(f"## {sev.emoji} {sev.label}（{len(group)}）")
        lines.append("")
        for p in group:
            lines.append(f"### {p.title}")
            lines.append("")
            lines.append(f"`{p.code}` · 对象 `{p.subject}`")
            if p.degraded:
                lines.append("")
                lines.append(f"> 未解读：{p.degrade_reason}")
            if p.has_disagreement and p.model_suggestion is not None:
                lines.append("")
                lines.append(
                    f"> 规则判定：**{p.severity.label}**　｜　"
                    f"模型建议：**{p.model_suggestion.label}**（仅建议，不改判）"
                )
            lines.append("")
            lines.append(p.explain)
            lines.append("")
            lines.append(f"**怎么改：** {p.fix}")
            ev = p.finding.evidence
            if ev is not None:
                lines.append("")
                lines.append("<details><summary>证据</summary>")
                lines.append("")
                lines.append("```bash")
                lines.append(ev.command)
                lines.append("```")
                lines.append("")
                lines.append("```json")
                lines.append(json.dumps(ev.response_excerpt, ensure_ascii=False, indent=2))
                lines.append("```")
                lines.append("")
                lines.append("</details>")
            lines.append("")

    if report.skipped:
        lines.append(f"## ⚠️ 已跳过的检查（{len(report.skipped)}）")
        lines.append("")
        for s in report.skipped:
            lines.append(f"- **{s.check}**：{s.reason}")
        lines.append("")

    if not report.problems:
        lines.append("## ✅ 本次检查未发现问题")
        lines.append("")
        lines.append("注意：这只代表本次启用的检查项都通过了，不代表工程一定没问题。")
        lines.append("")

    lines.append("---")
    lines.append(
        f"检查项：{', '.join(report.stats.get('checks_run', [])) or '—'}　"
        f"降级条目：{report.degraded_count()}/{len(report.problems)}"
    )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 敏感信息脱敏
# ---------------------------------------------------------------------------

#: 公开仓库的硬要求（立项目标 11）：报告里不得出现本地绝对路径、账号目录、密钥。
_SENSITIVE_PATTERNS: tuple[tuple[str, str], ...] = (
    (r"C:\\+Users\\+[^\"'\\\s]+", "<USER_HOME>"),
    (r"[A-Za-z]:\\+(?:Program Files|Windows|ProgramData)[^\"'\s]*", "<SYSTEM_PATH>"),
    (r"/Users/[^\"'/\s]+", "<USER_HOME>"),
    (r"/home/[^\"'/\s]+", "<USER_HOME>"),
    (r"sk-[A-Za-z0-9_\-]{16,}", "<REDACTED_KEY>"),
    (r"(?i)(api[_-]?key\s*[:=]\s*)[\"'][^\"']{12,}[\"']", r"\1\"<REDACTED_KEY>\""),
)


def scrub_sensitive(text: str) -> str:
    """把报告文本里的本地路径与密钥替换成占位符。

    这是"入库前最后一道闸"：即使前面某处漏了，写盘前也会被替换掉。
    对应立项书第十节的风险应对「公开仓库泄露本地路径或模型密钥」。
    """
    out = text
    for pattern, repl in _SENSITIVE_PATTERNS:
        out = re.sub(pattern, repl, out)
    return out


# ---------------------------------------------------------------------------
# 落盘
# ---------------------------------------------------------------------------


def write_report(
    report: Report,
    out_dir: Path,
    formats: tuple[str, ...] = ("html", "md", "json"),
    json_path: Path | None = None,
) -> dict[str, Path]:
    """写出报告，返回 {格式: 路径}。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, Path] = {}
    stem = _safe_stem(report.project_name)

    if "html" in formats:
        path = out_dir / f"{stem}.html"
        path.write_text(scrub_sensitive(render_html(report)), encoding="utf-8", newline="\n")
        written["html"] = path
    if "md" in formats:
        path = out_dir / f"{stem}.md"
        path.write_text(
            scrub_sensitive(render_markdown(report)), encoding="utf-8", newline="\n"
        )
        written["md"] = path
    if "json" in formats:
        path = json_path or (out_dir / f"{stem}.json")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            scrub_sensitive(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        written["json"] = path

    return written


def write_evidence(report: Report, evidence_dir: Path) -> list[Path]:
    """把每条结论的证据单独落盘，方便逐条核查与归档。"""
    evidence_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    for idx, p in enumerate(report.sorted_problems(), start=1):
        ev = p.finding.evidence
        if ev is None:
            continue
        payload = {
            "index": idx,
            "code": p.code,
            "subject": p.subject,
            "severity": p.severity.value,
            "evidence": ev.to_dict(),
            "command": ev.command,
            "locator": ev.locator,
        }
        safe = _safe_stem(f"{idx:02d}_{p.code}_{p.subject}")[:80]
        path = evidence_dir / f"{safe}.json"
        path.write_text(
            scrub_sensitive(json.dumps(payload, ensure_ascii=False, indent=2)) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        paths.append(path)
    return paths


def _safe_stem(text: str) -> str:
    keep = []
    for ch in text:
        if ch.isalnum() or ch in "-_.":
            keep.append(ch)
        elif "\u4e00" <= ch <= "\u9fff":
            keep.append(ch)
        else:
            keep.append("_")
    out = "".join(keep).strip("_")
    return out or "report"
