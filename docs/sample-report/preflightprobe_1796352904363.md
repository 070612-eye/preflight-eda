# 打样安检报告 · preflightprobe_1796352904363

- 工程：`fixtures/PreFlightReal_Faults`
- 生成时间：2026-12-04T12:04:37+08:00
- 后端：`file`　耗时：0.01s

| 致命 | 影响良率 | 建议 | 总计 |
|---:|---:|---:|---:|
| 3 | 1 | 0 | 4 |

> ⚠️ **结论不完整**：本次有 2 项检查未执行（原因见文末），这些项结果未知，不能据此推断工程没问题。

**结论不完整：已发现 3 条致命问题，且仍有 2 项检查未执行**

## 检查项执行情况

| 检查项 | 状态 | 说明 |
|---|---|---|
| `board_outline` | 发现问题 | 1 条 |
| `designator` | 发现问题 | 2 条 |
| `footprint` | 发现问题 | 1 条 |
| `unconnected` | 跳过 | 工程里没有 PCB 器件实例，无法检查焊盘网络 |
| `drc` | 跳过 | 需要嘉立创EDA专业版桌面客户端：本检查通过 `lceda-pro invoke` 调用编辑器内置的 DRC。未启用 CLI 后端时跳过（跳过 ≠ 通过，不代表工程没问题） |

> 「跳过」不等于「通过」：环境不具备时检查没有执行，不能推断工程没问题。

## 🔴 致命（3）

### 缺少板框，板厂无法生产

`BOARD_OUTLINE_MISSING` · 对象 `pcb1.epcb2`

> 未解读：未启用大模型（规则兜底文案）

PCB 里找不到板框（外形轮廓），也就没有「要切多大一块板」的信息。板厂收到这样的文件会直接拒单，或者按最外缘胡乱裁切，做出来的板子形状不对。

**怎么改：** 在 PCB 编辑器里切到『板框/Board Outline』层，用折线工具画一个闭合外框；或选中已有图形右键『转换为板框』。

<details><summary>证据</summary>

```bash
preflight scan "fixtures/PreFlightReal_Faults" --only board_outline --json --no-llm
```

```json
{
  "outline_polys": 0,
  "searched": "POLY with layerId==11"
}
```

</details>

### 位号 R1 被 2 个器件重复使用

`DUPLICATE_DESIGNATOR` · 对象 `R1`

> 未解读：未启用大模型（规则兜底文案）

位号是原理图、PCB、BOM、贴片坐标之间的唯一连接键。R1 重号后，贴片程序无法判断该给哪个位置贴哪颗料，结果是其中一个位置贴错料或直接漏贴——而且是**必然发生**，不是概率问题。

**怎么改：** 在原理图里执行『标注/Annotate』重新分配位号；或者手工把其中一个 R1 改成未使用的编号（如 R1_B）。改完重新同步到 PCB。

<details><summary>证据</summary>

```bash
preflight scan "fixtures/PreFlightReal_Faults" --only designator --json --no-llm
```

```json
{
  "designator": "R1",
  "occurrences": [
    {
      "component_id": "9accc7f8248e33b7",
      "device": "0603WAF1001T5E",
      "doc": "SCH_PAGE"
    },
    {
      "component_id": "3d00f578eff4a8b9",
      "device": "0603WAF1002T5E",
      "doc": "SCH_PAGE"
    }
  ]
}
```

</details>

### R1 的符号有 2 脚，封装只有 8 个焊盘

`PIN_PAD_COUNT_MISMATCH` · 对象 `R1`

> 未解读：未启用大模型（规则兜底文案）

符号与封装的引脚数对不上：多出来的引脚在 PCB 上没有落点，少掉的焊盘会让编号整体错位。这种板子画出来 DRC 可能都不报错，但焊上去一定不通，属于典型的『打回来才发现』的错。

**怎么改：** 确认该器件的实际封装型号（看数据手册的 Pin/Pad 数量），在器件属性里换成引脚数匹配的封装；如果封装是自己画的，补齐缺失焊盘或改正编号。

<details><summary>证据</summary>

```bash
preflight scan "fixtures/PreFlightReal_Faults" --only footprint --json --no-llm
```

```json
{
  "designator": "R1",
  "symbol_pins": 2,
  "footprint_pads": 8,
  "pin_records": [
    "e3",
    "e7"
  ],
  "pad_records": [
    "e25",
    "e26",
    "e27",
    "e28",
    "e29",
    "e30",
    "e31",
    "e32"
  ]
}
```

</details>

## 🟡 影响良率（1）

### 位号未标注：C?（CC0603KRX7R9BB104）

`UNANNOTATED_DESIGNATOR` · 对象 `C?（CC0603KRX7R9BB104）`

> 未解读：未启用大模型（规则兜底文案）

这个器件还停留在器件库给的默认位号（末尾带问号），说明全图『标注』没做过。未标注的器件在导出 BOM 与贴片坐标文件时无法定位，贴片厂会直接报错或漏贴。

**怎么改：** 在原理图里执行『标注 / Annotate』（工具菜单），让它自动获得唯一编号，再把变更同步到 PCB。**打样前必须做这一步**。

<details><summary>证据</summary>

```bash
preflight scan "fixtures/PreFlightReal_Faults" --only designator --json --no-llm
```

```json
{
  "component_id": "208151d5a1d8b50c",
  "device": "CC0603KRX7R9BB104",
  "value": "100nF",
  "designator": "C?",
  "component_type": "SCH_PAGE"
}
```

</details>

## ⚠️ 已跳过的检查（2）

- **unconnected**：工程里没有 PCB 器件实例，无法检查焊盘网络
- **drc**：需要嘉立创EDA专业版桌面客户端：本检查通过 `lceda-pro invoke` 调用编辑器内置的 DRC。未启用 CLI 后端时跳过（跳过 ≠ 通过，不代表工程没问题）

---
检查项：board_outline, designator, footprint, unconnected, drc　降级条目：4/4
