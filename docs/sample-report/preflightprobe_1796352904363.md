# 打样安检报告 · preflightprobe_1796352904363

- 工程：`fixtures/real_blank`
- 生成时间：2026-12-04T11:03:58+08:00
- 后端：`cli`　耗时：13.67s

| 致命 | 影响良率 | 建议 | 总计 |
|---:|---:|---:|---:|
| 1 | 0 | 0 | 1 |

## 检查项执行情况

| 检查项 | 状态 | 说明 |
|---|---|---|
| `board_outline` | 发现问题 | 1 条 |
| `designator` | 跳过 | 工程里没有找到任何器件实例 |
| `footprint` | 跳过 | 既没有原理图文档，也没有封装文档，无法比对 |
| `unconnected` | 跳过 | 工程里没有 PCB 器件实例，无法检查焊盘网络 |
| `drc` | 通过 | state=passed　违规 0 条　规则失败 0 条 |

> 「跳过」不等于「通过」：环境不具备时检查没有执行，不能推断工程没问题。

## 🔴 致命（1）

### 缺少板框，板厂无法生产

`BOARD_OUTLINE_MISSING` · 对象 `pcb1.epcb2`

> 未解读：未启用大模型（规则兜底文案）

PCB 里找不到板框（外形轮廓），也就没有「要切多大一块板」的信息。板厂收到这样的文件会直接拒单，或者按最外缘胡乱裁切，做出来的板子形状不对。

**怎么改：** 在 PCB 编辑器里切到『板框/Board Outline』层，用折线工具画一个闭合外框；或选中已有图形右键『转换为板框』。

<details><summary>证据</summary>

```bash
preflight scan "fixtures/real_blank" --only board_outline --json --no-llm
```

```json
{
  "outline_polys": 0,
  "searched": "POLY with layerId==11"
}
```

</details>

## ⚠️ 已跳过的检查（3）

- **designator**：工程里没有找到任何器件实例
- **footprint**：既没有原理图文档，也没有封装文档，无法比对
- **unconnected**：工程里没有 PCB 器件实例，无法检查焊盘网络

---
检查项：board_outline, designator, footprint, unconnected, drc　降级条目：1/1
