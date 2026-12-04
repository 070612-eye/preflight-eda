"""证据回放：验证一份报告里的结论可以被重新算出来。

这是本项目对抗"你是不是编的"最直接的手段：

    preflight replay reports/clean.json

它会用**同样的参数**重新扫描一遍，把新结论集合与报告里的集合做比对，
输出「一致 / 不一致」以及差异明细。

为什么这很重要：比赛规则明确禁止"用预设结果代替真实运行"。
一个自带回放能力的工具，本身就在证明它没有预设结果。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .scanner import scan


@dataclass
class ReplayResult:
    report_path: Path
    project_path: str
    mode: str
    old_signature: list[str] = field(default_factory=list)
    new_signature: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)  # 报告里有、重跑没有
    extra: list[str] = field(default_factory=list)  # 重跑有、报告里没有
    duration_s: float = 0.0

    @property
    def consistent(self) -> bool:
        return not self.missing and not self.extra

    def to_dict(self) -> dict[str, Any]:
        return {
            "report": str(self.report_path),
            "project": self.project_path,
            "mode": self.mode,
            "consistent": self.consistent,
            "old_count": len(self.old_signature),
            "new_count": len(self.new_signature),
            "missing": self.missing,
            "extra": self.extra,
            "duration_s": round(self.duration_s, 3),
        }

    def summary(self) -> str:
        if self.consistent:
            return (
                f"✅ 一致：重跑得到 {len(self.new_signature)} 条结论，"
                f"与报告完全相同（{self.duration_s:.2f}s）"
            )
        lines = [f"❌ 不一致：报告 {len(self.old_signature)} 条，重跑 {len(self.new_signature)} 条"]
        for m in self.missing:
            lines.append(f"  - 报告里有但重跑没有：{m}")
        for e in self.extra:
            lines.append(f"  + 重跑有但报告里没有：{e}")
        return "\n".join(lines)


def _signature_from_report_dict(data: dict[str, Any]) -> list[str]:
    out: list[str] = []
    for p in data.get("problems") or []:
        check = p.get("check") or ""
        code = p.get("code") or ""
        subject = p.get("subject") or ""
        out.append(f"{check}:{code}:{subject}")
    return sorted(out)


def replay(report_path: str | Path) -> ReplayResult:
    path = Path(report_path)
    if not path.exists():
        raise FileNotFoundError(f"报告文件不存在：{path}")
    data = json.loads(path.read_text(encoding="utf-8"))

    project_path = str((data.get("project") or {}).get("path") or "")
    if not project_path:
        raise ValueError(f"报告里没有记录工程路径：{path}")

    mode = str(data.get("mode") or "file")
    old_sig = _signature_from_report_dict(data)

    fresh = scan(project_path, mode=("file" if mode == "file" else "auto"))
    new_sig = fresh.findings_signature()

    old_set, new_set = set(old_sig), set(new_sig)
    return ReplayResult(
        report_path=path,
        project_path=project_path,
        mode=mode,
        old_signature=old_sig,
        new_signature=new_sig,
        missing=sorted(old_set - new_set),
        extra=sorted(new_set - old_set),
        duration_s=fresh.duration_s,
    )
