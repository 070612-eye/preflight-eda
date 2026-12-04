"""评测框架自测（不打真实 API）。

用 MockProvider 模拟"好模型"和"坏模型"，验证评测器本身是诚实的：
- 好模型 -> 记为通过
- 坏模型 -> 记为不通过，且 schema_ok=False
- 结果表能把"实测通过几家"算对
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

from preflight.bench import load_cases, render_markdown, run_provider
from preflight.providers import MockProvider

CASES = Path(__file__).resolve().parent.parent / "benchmark" / "cases.jsonl"


def _good(severity: str, text: str) -> str:
    return json.dumps(
        {
            "severity": severity,
            "title": text[:30],
            "explain": text,
            "fix": "请按提示修改后重新同步。",
        },
        ensure_ascii=False,
    )


class BenchTests(unittest.TestCase):
    def test_cases_file_is_valid(self) -> None:
        cases = load_cases(CASES)
        self.assertGreaterEqual(len(cases), 20, f"评测集应至少 20 条，实际 {len(cases)}")
        ids = [c["id"] for c in cases]
        self.assertEqual(len(ids), len(set(ids)), "用例 id 不能重复")
        for c in cases:
            self.assertIn("code", c)
            self.assertIn("expect_severity_one_of", c)

    def test_good_model_passes_first_case(self) -> None:
        cases = load_cases(CASES)[:1]
        provider = MockProvider(
            name="好模型", responses=[_good("fatal", "该焊盘没有分配网络，电气上悬空。")]
        )
        result = run_provider(provider, None, cases)
        self.assertEqual(result.passed, 1, result.cases[0].reason)
        self.assertTrue(result.verified, "schema 全过且全中，应判定为验证通过")

    def test_bad_model_fails_and_is_not_verified(self) -> None:
        cases = load_cases(CASES)[:3]
        provider = MockProvider(name="坏模型", responses=["我不知道。"])
        result = run_provider(provider, None, cases)
        self.assertEqual(result.passed, 0)
        self.assertFalse(result.verified)
        self.assertTrue(all(not c.schema_ok for c in result.cases))

    def test_wrong_severity_fails(self) -> None:
        """规则判为"影响良率"、用例要求"致命"、模型也没升级 -> 判为不通过。

        （注意：因为本项目规定"模型只能升级、不能降级"，所以这里不能用
        fatal 的用例去测"模型给 hint"——那种情况会被安全机制拦掉，结果仍是 fatal。）
        """
        case = {
            "id": "sev-01",
            "check": "unconnected",
            "code": "UNCONNECTED_PAD",
            "subject": "U2",
            "facts": {"total_pads": 8, "all_floating": False, "floating_count": 1},
            "expect_severity_one_of": ["fatal"],
            "expect_keywords": ["网络"],
        }
        provider = MockProvider(
            name="保守模型", responses=[_good("yield", "该焊盘没有网络，电气上悬空。")]
        )
        result = run_provider(provider, None, [case])
        self.assertFalse(result.cases[0].passed)
        self.assertFalse(result.cases[0].severity_ok)
        self.assertTrue(result.cases[0].schema_ok, "结构本身是合法的，问题在严重度不达标")

    def test_result_table_marks_verified(self) -> None:
        good = run_provider(
            MockProvider(name="甲", responses=[_good("fatal", "焊盘没有网络，悬空。")]),
            None,
            load_cases(CASES)[:1],
        )
        bad = run_provider(
            MockProvider(name="乙", responses=["垃圾输出"]),
            None,
            load_cases(CASES)[:1],
        )
        md = render_markdown([good, bad])
        self.assertIn("实测通过的厂商：1 / 2", md)
        self.assertIn("✅", md)
        self.assertIn("❌", md)


if __name__ == "__main__":
    unittest.main()
