# 多模型兼容性评测

## 为什么有这一块

赛事规则原文：

> 「鼓励适配**全球**主流模型厂商，挑战兼容十余家。
> **实测通过的厂商越多，获得的兼容性加分越多。**」
>
> 「使用**同一作品版本和同一组测试样例**验证不同厂商。
> 只统计**实测通过**的厂商，同一家厂商只计一次。」
>
> 「每家通过验证的厂商均须注明模型名称及版本，并附测试样例、预期结果及运行命令。」

所以这里的目标不是"跑得越多越好"，而是**每一家都留下可复现的证据**。

## 用例集

`cases.jsonl` 共 20 条，覆盖全部 5 类规则码，外加规模/方向不同的边界情形：

| 前缀 | 覆盖 | 条数 |
|---|---|---|
| `u` | 未连接焊盘（2 脚器件 / 全部悬空 / IC 单脚 / 排阻多脚 / 电感） | 5 |
| `p` | 符号-封装不符（引脚多于/少于焊盘、LQFP48→32、封装缺失） | 5 |
| `d` | 位号问题（重号 2 件/3 件、跨器件类型重号、缺号原理图侧/PCB 侧） | 5 |
| `b` | 板框（缺失、多个） | 2 |
| `x` | 其它边界（6 脚按键 4 脚悬空、LED 2 脚符号 3 焊盘、电感重号） | 3 |

每条用例的字段：

```json
{
  "id": "u01",
  "check": "unconnected",
  "code": "UNCONNECTED_PAD",
  "subject": "R1",
  "detail": "R1 有 1/2 个焊盘没有网络",
  "facts": { "...": "与生产环境完全相同的 facts 结构" },
  "expect_severity_one_of": ["fatal"],
  "expect_keywords": ["网络", "悬空", "未连接", "net"]
}
```

## 判定「通过」

三条同时满足：

1. **结构合法**：四个字段齐全、`severity` 是 `fatal/yield/hint` 之一
2. **严重度达标**：落在 `expect_severity_one_of` 里
3. **关键词命中**：`expect_keywords` 里**出现任意一个**（语言模型措辞差异大，
   要求全中会变成对文风的考核，而不是对理解力的考核）

一家厂商被判定为「验证通过」的门槛：**schema 合法率 100% 且 用例通过率 ≥ 90%**。

## 跑分

```bash
export DEEPSEEK_API_KEY=sk-xxxx
export DASHSCOPE_API_KEY=sk-xxxx

python run.py bench --providers deepseek,qwen --out benchmark/results
```

产物：

```
benchmark/results/
├── RESULTS.md        # 人看的对比表
├── deepseek.json     # 逐条结果明细
└── qwen.json
```

## 当前状态

⏳ **尚未跑真实 API。** 评测框架本身有自测（`tests/test_bench.py`，用 MockProvider
模拟好/坏模型），框架逻辑已验证；真实厂商的数字等拿到 API key 后填入。

**不预先编数字。** 这一栏空着，比填一个假数字更符合本项目的设计原则。
