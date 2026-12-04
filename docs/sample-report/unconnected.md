# 打样安检报告 · unconnected

- 工程：`fixtures/unconnected`
- 生成时间：2026-12-04T12:04:37+08:00
- 后端：`file`　耗时：0.00s

| 致命 | 影响良率 | 建议 | 总计 |
|---:|---:|---:|---:|
| 2 | 0 | 0 | 2 |

> ⚠️ **结论不完整**：本次有 1 项检查未执行（原因见文末），这些项结果未知，不能据此推断工程没问题。

**结论不完整：已发现 2 条致命问题，且仍有 1 项检查未执行**

## 检查项执行情况

| 检查项 | 状态 | 说明 |
|---|---|---|
| `board_outline` | 通过 | — |
| `designator` | 通过 | — |
| `footprint` | 通过 | — |
| `unconnected` | 发现问题 | 2 条 |
| `drc` | 跳过 | 需要嘉立创EDA专业版桌面客户端：本检查通过 `lceda-pro invoke` 调用编辑器内置的 DRC。未启用 CLI 后端时跳过（跳过 ≠ 通过，不代表工程没问题） |

> 「跳过」不等于「通过」：环境不具备时检查没有执行，不能推断工程没问题。

## 🔴 致命（2）

### C1 的全部焊盘没有网络

`UNCONNECTED_PAD` · 对象 `C1`

> 未解读：未启用大模型（规则兜底文案）

这些焊盘在 PCB 上没有分配任何网络，等于电气上悬空。DRC 检查不出这种问题（没有对象可比对），但电路就是不通——『打完板焊完发现 I2C 不通，查两天发现是上拉电阻没接』就是这类错误。

**怎么改：** 回到原理图确认该器件是否真的需要连接；如果引脚确实不用，在原理图上给它加『不连接』标记（No Connect），让它成为显式设计意图；如果需要连接，补上连线并重新同步到 PCB。

<details><summary>证据</summary>

```bash
preflight scan "fixtures/unconnected" --only unconnected --json --no-llm
```

```json
{
  "designator": "C1",
  "pads": [
    {
      "pad": "1",
      "net": null
    },
    {
      "pad": "2",
      "net": null
    }
  ]
}
```

</details>

### R1 的部分焊盘没有网络

`UNCONNECTED_PAD` · 对象 `R1`

> 未解读：未启用大模型（规则兜底文案）

这些焊盘在 PCB 上没有分配任何网络，等于电气上悬空。DRC 检查不出这种问题（没有对象可比对），但电路就是不通——『打完板焊完发现 I2C 不通，查两天发现是上拉电阻没接』就是这类错误。

**怎么改：** 回到原理图确认该器件是否真的需要连接；如果引脚确实不用，在原理图上给它加『不连接』标记（No Connect），让它成为显式设计意图；如果需要连接，补上连线并重新同步到 PCB。

<details><summary>证据</summary>

```bash
preflight scan "fixtures/unconnected" --only unconnected --json --no-llm
```

```json
{
  "designator": "R1",
  "pads": [
    {
      "pad": "1",
      "net": "3V3"
    },
    {
      "pad": "2",
      "net": null
    }
  ]
}
```

</details>

## ⚠️ 已跳过的检查（1）

- **drc**：需要嘉立创EDA专业版桌面客户端：本检查通过 `lceda-pro invoke` 调用编辑器内置的 DRC。未启用 CLI 后端时跳过（跳过 ≠ 通过，不代表工程没问题）

---
检查项：board_outline, designator, footprint, unconnected, drc　降级条目：2/2
