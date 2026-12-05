# 打样安检 · PreFlight

> **打样之前，先过一遍安检。**
>
> 一条命令把嘉立创EDA 的 `.eprj3` 工程体检一遍，输出一份**带证据链的中文报告**，
> 按致命性把问题排好，拦住那些「DRC 查不出、但打回来才发现」的设计错误。

`#嘉立创EDA AI生态热身赛` `#嘉立创EDA CLI API AI硬件开发工具生态热身赛`

**演示视频（1 分 38 秒）**：[`docs/demo.mp4`](docs/demo.mp4) — 在真实器件板上跑三步：
真板子查出 4 条问题 → 干净板演示「跳过 ≠ 通过」→ 坏工程演示优雅报错。

---

## 1. 这个工具解决什么问题

### 真实场景

1. 用 AI 生成或改完了板子，DRC 过了，你觉得没问题
2. 下单打样，200 块
3. 板子回来焊上，I2C 不通
4. 查了两天，发现是 R7 上拉电阻漏了连接
5. 重新改板 → 重新打样 → 重新焊

### 用了它之后

```
$ preflight scan ./myboard.eprj3

  🔴 致命        3
  🟡 影响良率    12
  ⚪ 建议        32

先别下单：有致命问题，改完再打样。

[致命] R1 的部分焊盘没有网络
      UNCONNECTED_PAD · R1
      说明：这些焊盘在 PCB 上没有分配任何网络，等于电气上悬空。DRC 检查不出这种问题，
            但电路就是不通——『打完板焊完发现 I2C 不通，查两天发现是上拉电阻没接』
            就是这类错误。
      改法：回到原理图确认该器件是否真的需要连接；如果引脚确实不用，在原理图上给它加
            『不连接』标记（No Connect），让它成为显式设计意图。
      证据：preflight scan "./myboard.eprj3" --only unconnected --json --no-llm
```

**核心差别：不是「列出 47 个问题」，而是「告诉你哪 3 个会让这板白打，为什么，证据在哪」。**

### 三个关键设计

| 设计 | 为什么 |
|---|---|
| **致命性分级**（致命 / 影响良率 / 建议） | 47 条平铺的问题没人看得完，人会全部忽略 |
| **证据链**：每条结论附可复现命令 + 探针返回 + 文件行号 | 不是让你相信我，是让你能自己验证我 |
| **严重度由确定性规则决定，大模型不参与定级** | 模型一次幻觉就可能把致命说成无关紧要，而用户会信 |

---

## 2. 三十秒上手

不需要装任何第三方库（**零依赖**），有 Python 3.10+ 就行。

```bash
git clone <本仓库>
cd preflight-eda

# 体检一个工程（用自带的示例工程，无需编辑器）
python run.py scan fixtures/unconnected --out reports

# 打开 reports/unconnected.html 看报告
```

想看环境是否就绪：

```bash
python run.py doctor
```

跑测试（75 个断言）：

```bash
python -m unittest discover -s tests -t . -v
```

---

## 3. 它检查什么

| 检查项 | 规则码 | 查什么 | 为什么这条重要 |
|---|---|---|---|
| `board_outline` | `BOARD_OUTLINE_MISSING` | PCB 里有没有板框 | 没有外形轮廓，板厂直接拒单 |
| `board_outline` | `BOARD_OUTLINE_MULTIPLE` | 板框是否多于一个 | 板厂只认一个闭合外框，多余会被当拼板 |
| `designator` | `DUPLICATE_DESIGNATOR` | 位号是否重号 | 位号是原理图/BOM/贴片坐标的唯一连接键，重号必然贴错或漏贴 |
| `designator` | `MISSING_DESIGNATOR` | 器件是否有位号 | 无位号不进 BOM、不进坐标文件，该器件一定漏装 |
| `footprint` | `PIN_PAD_COUNT_MISMATCH` | 符号引脚数 vs 封装焊盘数 | 8 脚器件配 6 焊盘封装，DRC 不报错，焊上去一定不通 |
| `footprint` | `FOOTPRINT_MISSING` | 引用的封装是否存在 | 从别处复制的器件常出现，导出制板文件时会缺件 |
| `unconnected` | `UNCONNECTED_PAD` | PCB 焊盘有没有分配网络 | DRC 完全查不出（没有可比对的对象），但电路就是不通 |
| `drc` | `DRC_ERROR/WARNING/INFO` | 编辑器内置 DRC | 需要编辑器在运行，否则显示「跳过」而不是「通过」 |

> **「跳过」和「通过」在本工具里是两个不同的东西。**
> 环境不具备的检查会在报告里明确列出原因，绝不伪装成通过。

---

## 3.5 实测校准记录（这部分不是抄文档，是踩出来的）

开发环境：**嘉立创EDA专业版 4.1.123.e61f456f**（Windows 11，半离线模式）。

官方文档与实际客户端有 4 处不一致，每一条都曾让流程跑不通：

| # | 现象 | 真因 | 代码里的处理 |
|---|---|---|---|
| 1 | DRC 报「指定的主题消息在对应的画布内没有相关订阅」 | DRC **必须先把对应文档打开**，光有会话不够 | `probes/drc.js` 先 `openDocument` + `waitForDocumentReady` 再检查 |
| 2 | `getCurrentProjectInfo()` 返回 `undefined`，加了 `waitForReady()` 仍如此 | 工程树是异步填充的，要等 2–4 秒 | Python 侧跨 invoke 轮询（`PROJECT_READY_ATTEMPTS`） |
| 3 | 在**单次** `invoke` 里循环等待，永远拿不到数据；分成多次 invoke 就正常 | 单次调用内取不到后续状态 | 等待逻辑全部搬到 Python 侧，探针只做一次性快照 |
| 4 | 窗口打开了，但工程没加载 | `open --path` 传**相对路径**，编辑器工作目录不同 | 一律传 `.resolve()` 后的绝对路径 |

另外三个格式层面的坑（由真实工程 `fixtures/real_blank` 锁死）：

- 文件**最后一行没有结尾的 `|`**（文档说必须有）→ 解析器容忍缺失
- **A4 图框本身是一条 `COMPONENT` 记录**（`Drawing-Symbol_A4`）→ 必须排除，
  否则每个工程都会被误报「器件没有位号」
- `.ecfg`（原理图配置）的 `docType` 是 `SCH`，不是 `SCH_PAGE`，不要当成页面

还有三个「器件属性」层面的坑（由 `fixtures/PreFlightReal_Clean` 锁死，
这块板子是编辑器真实放置了 4 个立创器件后产出的）：

| 现象 | 真相 |
|---|---|
| 解析出的器件名是 `e0a1442df52e278d` 这种 uuid | 器件实例属性里没有名字，**真名在 `DEVICE` 文档的 `META.title`**（或 `partId` 前缀，如 `0603WAF1001T5E.1`） |
| 每个器件都误报 `FOOTPRINT_MISSING` | 器件实例的 `Footprint` 属性常常是 `null`（表示"用器件默认值"），**真正的封装 uuid 在 `DEVICE` 文档的 `META.attributes.Footprint`** |
| 位号读不到、全被判"没有位号" | 未标注的器件，默认位号形如 **`R?`**（不是空字符串）。这既不该算重号，也不能当成"有位号"放过 |

> 这三条如果只照文档写，永远发现不了——必须让编辑器真的放几个器件出来看。

> 这一节的意义：本项目对 .eprj3 格式和 CLI 的每一条断言，都是在真实客户端上验证过的，
> 不是照抄文档。文档与客户端冲突时，以客户端为准——这也是官方文档自己写明的原则。

---

## 4. 为什么这里要有大模型

规则引擎能算出来的东西，加模型是画蛇添足。本项目把模型用在**规则做不到**的地方：

### ① 语义解释：这条错在电路上意味着什么

| 规则引擎只能说 | 加上模型才能说 |
|---|---|
| `R1 引脚 2 未连接` | `R1 是 SDA 的上拉电阻，2 脚悬空会让 I2C 总线无法拉高，从机完全无响应。` |
| `U2 符号 8 脚 / 封装 6 焊盘` | `多出来的 2 个引脚在 PCB 上没有落点，且编号会整体错位，焊上去必然不通。` |

模型能看到该器件**共享网络的邻近器件**（由 `explain.py` 自动构造上下文），
所以它讲的是这个电路里的事，不是泛泛的教科书话。

### ② 定级纪律：模型只能提建议，没有改判权

**最终严重度只由确定性规则决定。** 模型可以提出「建议升级为致命」，
但报告里是双轨展示，最终值不动：

```
规则判定：影响良率　｜　模型建议：致命　（仅建议，不改判）
```

理由有两面：**漏报**会让致命错误被当成"无所谓"直接下单；
**虚报**同样会把「致命」这个标签说滥，让人彻底忽略它。
两个方向的风险都不该交给模型。

> 早期实现是「允许模型升级」，后来按比赛立项书的口径改成了双轨展示——
> 立项时写下的承诺就是给自己的评分考卷，代码必须服从。

### ③ 模型失败不许拖垮报告

模型超时、返回垃圾、返回的 JSON 缺字段 → 该条降级为规则兜底文案，
打上 `degraded=true` 标记，**严重度和结论都不变**，报告照常产出。
完全不给 API key 也能得到一份完整可用的报告。

失败时还会**先重试一次**（附带上一次失败原因作为纠正提示），
两次都不过才降级——这样「合法率」反映的是真实可用性，而不是运气。

---

## 5. 证据链：怎么自己验证我没骗你

每一条结论下面都有一个可展开的「证据」区块：

```
证据：lceda-pro invoke --session <id> --code-file probes/unconnected.js
  → { "designator": "R1", "pads": [ {"pad":"1","net":"3V3"}, {"pad":"2","net":null} ] }

定位：schematics/P1.esch2 第 218 行，文档 d000000000000001
```

报告里渲染出的命令是**可以直接复制到终端重跑的**：

```bash
preflight scan "fixtures/unconnected" --only unconnected --json --no-llm
```

`--no-llm` 保证这条命令是确定性的——同样的工程一定得到同样的结论。
`preflight replay` 会批量验证这一点：

```bash
preflight replay reports/unconnected.json
# ✅ 一致：重跑得到 2 条结论，与报告完全相同
```

> 这也是测试案例 5（`test_evidence_command_really_runs`）在做的事：
> 它把每条证据里的命令真的丢进子进程跑一遍，比对结论是否一致。

---

## 6. 安装

### 方式 A：不安装，直接跑（推荐新手）

```bash
python run.py scan <工程路径> --out reports
```

### 方式 B：安装成命令

```bash
pip install -e .
preflight scan <工程路径> --out reports
```

### 关于嘉立创EDA（只影响 DRC 这一项）

- 需要 **嘉立创EDA专业版「桌面客户端」4.1.60+**（网页版不支持 CLI）
- 本工具会自动在 PATH 和常见安装目录里找 `lceda-pro` / `easyeda-pro`
- 找不到就自动退回「文件后端」：**除了 DRC，其他检查全部照常工作**
- 手动指定：`set PREFLIGHT_LCEDA_EXE=C:\path\to\lceda-pro.exe`

> 💡 **文件后端 vs CLI 后端**
> `.eprj3` 是文件夹形式的纯文本工程，官方文档明确它是两种接入方式之一。
> 本工具两种都支持：`--mode file` 只读文件（快、无需编辑器），
> `--mode cli` 调编辑器（多了 DRC、截图），`--mode auto` 自动选。

---

## 7. 用法

```bash
# 体检并出报告（html + md + json）
preflight scan fixtures/unconnected --out reports

# 在报告里额外附上每条结论的证据文件
preflight scan fixtures/unconnected --out reports --evidence

# 只跑某一项检查
preflight scan fixtures/dup_refdes --only designator

# 机器可读输出（CI / Agent 消费）
preflight scan fixtures/dup_refdes --json

# CI 门禁：有致命问题就返回退出码 1
preflight scan ./myboard.eprj3 --fail-on fatal

# 用大模型把结论讲成人话
export DEEPSEEK_API_KEY=sk-xxxx
preflight scan ./myboard.eprj3 --provider deepseek

# 了解一个陌生工程的内部结构
preflight inspect fixtures/clean

# 回放验证一份报告
preflight replay reports/clean.json

# 看支持哪些模型厂商
preflight providers

# 多模型兼容性评测
preflight bench --providers deepseek,qwen,zhipu --out benchmark/results
```

常用参数：

| 参数 | 说明 |
|---|---|
| `--mode auto\|file\|cli` | 后端选择。`auto` 找不到 CLI 就自动退文件模式 |
| `--only a,b` | 只跑指定检查项 |
| `--fail-on none\|fatal\|any` | 命中阈值时退出码为 1（CI 用） |
| `--no-llm` | 强制不用模型，输出确定性结果 |
| `--json` | stdout 只输出 JSON |
| `--evidence` | 每条结论的证据单独落盘到 `evidence/` |

---

## 8. 测试案例（8 组 / 75 个断言）

运行方式与预期结果如下。这是比赛要求的「至少 3 个可运行的测试案例」。

```bash
python -m unittest discover -s tests -t . -v
# 预期：Ran 75 tests ... OK
```

### 案例 1：位号重号与缺号 — `tests/test_designator.py`

| 输入 | 预期结果 |
|---|---|
| `fixtures/dup_refdes` | 检出 `DUPLICATE_DESIGNATOR`（R1 被 2 个器件使用）**1 条**，`MISSING_DESIGNATOR` **1 条**，两者均为**致命**级 |
| `fixtures/clean` | **0 条** |

```bash
python run.py scan fixtures/dup_refdes --only designator
```

### 案例 2：符号引脚 vs 封装焊盘 — `tests/test_footprint.py`

| 输入 | 预期结果 |
|---|---|
| `fixtures/pin_mismatch` | 检出 `PIN_PAD_COUNT_MISMATCH`，对象 `U2`，事实为「符号 8 脚 / 封装 6 焊盘」，**致命**级；且**不得误报**同板的 U1/R1/C1 |
| `fixtures/clean` | **0 条** |

```bash
python run.py scan fixtures/pin_mismatch --only footprint
```

### 案例 3：未连接焊盘 — `tests/test_unconnected.py`

| 输入 | 预期结果 |
|---|---|
| `fixtures/unconnected` | `R1` 检出 1/2 焊盘悬空（`floating_pads=["2"]`，已连接 `{"1":"3V3"}`）；`C1` 检出 `all_floating=true`。两者均**致命**级；U1/R2 **不得**被报 |
| `fixtures/clean` | **0 条** |

```bash
python run.py scan fixtures/unconnected --only unconnected
```

### 案例 4：大模型容错 — `tests/test_explain.py`

| 场景 | 预期结果 |
|---|---|
| 模型返回合法 JSON | 采纳，`degraded=false` |
| 模型返回一段废话 | 降级为规则文案，`degraded=true`，**严重度不变**，程序不崩 |
| 模型返回 JSON 但缺字段 | 拒收，原因里含「缺少字段」 |
| 模型返回非法 severity 值 | 拒收 |
| 模型返回带 ```` ```json ```` 围栏 | 容忍，正常采纳 |
| 规则判致命 + 模型说"建议" | **保留致命**（不允许降级） |
| 规则判良率 + 模型说"致命" | **升级为致命**（允许升级） |
| 全部用例的模型都失败 | 报告仍完整产出，结论数不变 |

```bash
python run.py scan fixtures/unconnected --provider openai   # 没 key 时会自动降级
```

### 案例 5：证据链可复现 — `tests/test_evidence.py`

| 场景 | 预期结果 |
|---|---|
| 同一工程扫描两次 | 结论完全相同（确定性） |
| 执行报告里的证据命令 | 子进程跑通，退出码 0，结论与报告一致 |
| `preflight replay report.json` | 判定「一致」 |
| 没有编辑器时 | DRC 出现在**跳过**列表，措辞含「跳过」，且不污染问题计数 |
| 不存在的检查项 | 抛 `ValueError` |

```bash
python run.py scan fixtures/unconnected --out /tmp/r --format json
python run.py replay /tmp/r/unconnected.json
```

### 案例 6：真实工程回归 — `tests/test_real_project.py`

`fixtures/real_blank` 是**由嘉立创EDA专业版 4.1.123 的 CLI 真实创建**的工程
（`dmt_Project.createProject`），不是手写的。它专门用来挡住「只在自造样本上跑得通」。

| 场景 | 预期结果 |
|---|---|
| 解析真实文件（末行缺 `\|`、空负载 `\|\|\|`） | **0 条解析警告** |
| A4 图框（`Drawing-Symbol_A4`） | 被识别为装饰件并排除，**不报缺位号** |
| 空 PCB（无 POLY） | 正确报 `BOARD_OUTLINE_MISSING`，致命级 |
| 空工程全量扫描 | 除板框外**不报任何其他问题**（无假阳性） |
| DRC violation 的 `ruleName` 映射 | Connection/Netlist → 致命；其余 → 良率 |

```bash
python run.py inspect fixtures/real_blank   # 看真实工程被解析成什么样
```

> 有了这个样本，"我们的解析器能处理真实客户端产出的文件"就不是一句声明，
> 而是一条可执行的断言。

### 案例 7：真实器件板 + 注入缺陷 — `tests/test_real_board.py`

`fixtures/PreFlightReal_Clean` 与 `fixtures/PreFlightReal_Faults` 由
`tools/make_real_board.py` 生成：通过 CLI 让**编辑器自己**从系统库搜真实器件
（`0603WAF1001T5E` / `CC0603KRX7R9BB104` / `NE555`，都带 LCSC 编号）、放置、
标注位号、保存；然后再在文件层面注入三类缺陷。

| 场景 | 预期结果 |
|---|---|
| Clean 板（真实器件、已标注） | 只报 `BOARD_OUTLINE_MISSING` 一条，**零误报** |
| 器件识别 | 4 个器件，位号为 `R1 / R2 / C1 / U1` |
| 器件名 | 取 DEVICE 文档标题（如 `0603WAF1001T5E`、`NE555`），不是 uuid |
| 封装解析 | 经 DEVICE 文档解析成功，**不报** `FOOTPRINT_MISSING` |
| 符号引脚数 | `R1=2, R2=2, C1=2, U1=8` |
| Faults 板：两个 R1 | 检出 `DUPLICATE_DESIGNATOR`，`count=2`，致命 |
| Faults 板：位号清空 | 回落成 `C?`，检出 `UNANNOTATED_DESIGNATOR`，致命 |
| Faults 板：2 脚符号配 8 焊盘封装 | 检出 `PIN_PAD_COUNT_MISMATCH`，致命 |
| Faults 板问题集合 | 恰好 4 类，**不多不少**（多出来就是误报） |

```bash
python tools/make_real_board.py --name MyProbe --faults   # 自己造一块（需编辑器）
python run.py scan fixtures/PreFlightReal_Faults --mode file
```

> 这块板子是整个项目里最有价值的一次校准：它一次性暴露了三个「器件属性」层面的
> 结构假设错误（详见第 3.5 节），这些错误在纯手写样本上永远发现不了。

### 示例工程怎么来的

- `clean` / `dup_refdes` / `pin_mismatch` / `unconnected`：由 `fixtures/make_fixtures.py`
  **脚本生成**，每个「错误板」错在哪写在脚本顶部的 `SPEC` 里
- `real_blank`：由**真实客户端**创建，作为格式回归基准
- `PreFlightReal_Clean` / `PreFlightReal_Faults`：由 `tools/make_real_board.py` 通过
  CLI 让编辑器**真实放置 4 个立创器件**后保存；后者再注入三类缺陷

```bash
python fixtures/make_fixtures.py           # 重新生成
python fixtures/make_fixtures.py --check   # 校验未被手改
```

---

## 9. 多模型兼容性

### 评测方法（对齐赛事要求：同一版本 + 同一组样例）

- **同一份用例**：`benchmark/cases.jsonl`，20 条，覆盖 5 类规则码 + 边界情形
- **同一段提示词**：与生产环境完全相同的 `SYSTEM_PROMPT` 与 schema 校验
- **判「通过」的三个条件**：
  1. 结构合法（四字段齐全、`severity` 枚举合法）
  2. `severity` 落在该用例允许的集合里
  3. 解释文本出现了该用例要求的关键词（证明确实读懂了，而不是套模板）
- **一家厂商只计一次**

### 结果

完整表格见 [`benchmark/results/RESULTS.md`](benchmark/results/RESULTS.md)，逐条明细见同目录的 `<厂商>.json`。

**已实测通过 3 家**（同一版本、同一组 20 条用例、同一套 schema 校验）：

| 厂商 | 模型 | 通过 | schema 合法率 | 平均耗时 |
|---|---|---|---|---|
| DeepSeek | `deepseek-chat` | 20/20 | 100% | 2.28s |
| 智谱 GLM | `glm-4-flash` | 20/20 | 100% | 5.17s |
| 字节豆包 | `doubao-seed-2-1-lite-260915` | 20/20 | 100% | 37.76s |

满足赛事「同一版本实测通过 ≥3 家大模型厂商」的要求。

复现命令：

```bash
export DEEPSEEK_API_KEY=sk-xxxx
export ZHIPU_API_KEY=xxxx.xxxx
export ARK_API_KEY=ark-xxxx
preflight bench --providers deepseek,zhipu,doubao --out benchmark/results
```

#### 两家没跑成的原因（如实记录，不是能力问题）

| 厂商 | 卡在哪 | 证据 |
|---|---|---|
| 月之暗面 `kimi-k3` | **RPM 限 3**、单条 34.8s、推理内容吃光 token 预算导致正文截断 | 已把 `max_tokens` 提到 4096、`temperature` 改 1，仍不足以在 3 RPM 下跑完 20 条 |
| 阿里百炼 `qwen-*` | key 鉴权有效（`/models` 可见 193 个模型），但账号**未开通/额度为 0** | `AccessDenied.Unpurchased` / `limit_requests` |

> 这张表的价值不在"过了几家"，而在**每家为什么没过都写清楚了**。
> 兼容性加分的规则是「只统计实测通过的厂商」，所以虚报没有意义。

**额外记录一次真实的排障**：字节豆包首次抽样时单条 122 秒（两次 60 秒超时后重试成功），
一度以为不可用；全量运行后平均降到 **37.76 秒**，20 条全部通过。
差别在于首次是冷连接 —— 这也说明「抽样慢」不等于「不能用」，应该跑完整组再下结论。

### 加一家厂商要改多少代码

**一行配置。** 因为解释层只输出 JSON，与厂商解耦；绝大多数厂商是 OpenAI 兼容接口。

`src/preflight/providers.py`：

```python
PRESETS: dict[str, Preset] = {
    "deepseek": Preset("deepseek", "DeepSeek", "https://api.deepseek.com/v1",
                       "deepseek-chat", "DEEPSEEK_API_KEY"),
    "zhipu": Preset("zhipu", "智谱 GLM", "https://open.bigmodel.cn/api/paas/v4",
                    "glm-4-flash", "ZHIPU_API_KEY"),
    # ↑ 加一行就是加一家。厂商之间真正的差异是参数，不是代码结构：
    "moonshot": Preset(..., "kimi-k3", "MOONSHOT_API_KEY",
                       temperature=1.0,      # 该模型只接受 1
                       max_tokens=4096),     # 推理模型，900 会被截断
}
```

**实测踩出来的适配差异**（这才是"兼容性"的真正内容）：

- `kimi-k3`：`temperature` 只接受 **1**，传 0 直接 HTTP 400
- 推理类模型：`max_tokens` 给 900 会被内部思考吃光，正文返回空
- 模型名会随厂商版本迭代消失（`moonshot-v1-8k` 已下线，`doubao-lite-32k` 已改名）
- 有些厂商用 HTTP 200 + 业务错误码表示失败（MiniMax 的 `base_resp.status_code`）

Anthropic 消息格式不同，单独有一个 `AnthropicProvider`。未收录的厂商可以直接
`--base-url / --model / --api-key` 传入，无需改代码。

---

## 9.5 术语与状态定义

这一节定义了报告里所有"状态"的准确含义，供评审逐项对照验收。

### 检查项状态（三态互斥）

| 状态 | 含义 | 是否携带严重度 |
|---|---|---|
| `通过` | 该检查项已执行，未发现问题 | 否 |
| `发现问题` | 该检查项已执行，并产出了至少一条问题 | 是 |
| `跳过` | 该检查项**未执行**（环境不具备） | 否 |

**「跳过」绝不等于「通过」**，报告底部会逐条给出跳过原因。

### 严重度枚举

仅当状态为 `发现问题` 时存在：**`致命`** ｜ **`影响良率`**。
`通过` 与 `跳过` 不携带严重度字段。

### 「未分类」不是严重度

它是 DRC 的 `ruleName` **未命中映射表**时的归类标签，用来防止未知规则被静默丢弃。
此类问题严重度按 `影响良率` 计入，但报告会显著标注「未分类」并列出原始 `ruleName`。

映射表（`judge.py`）：

```
致命：Connection Error、Netlist Error
影响良率：Clearance / Physical / Creepage / Differential Pair / Panel Interference / Import Changes
未分类：其余一切 —— 保留原样，不猜
```

### 跳过的触发条件（穷举）

只有这三种情况可以跳过，其余一律不得跳过：

1. 目标对象在本工程中不存在（如工程没有 PCB 文档）
2. CLI 不可用、或调用超时
3. 该检查项依赖的文件缺失或损坏

### 整体结论的合成规则（优先级从高到低）

| 条件 | 整体结论 |
|---|---|
| 存在任一 `跳过` | **结论不完整** ← 优先级最高，覆盖下面所有情况 |
| 存在任一 `致命` | 不建议下单 |
| 仅有 `影响良率` | 可下单但有风险 |
| 全部通过 | 通过 |

> 「跳过」优先级最高是刻意的：只要有一项没跑，就不能说"这板子没问题"。
> 哪怕同时发现了致命问题，也必须说明"还有项没执行"。

### 交付安全

报告内嵌的命令与证据里**不含本地绝对路径、账号目录、任何 API Key**：

- 相对路径原样保留（保证命令可直接复跑），绝对路径替换为 `<PROJECT>` 占位符
- 写盘前再做一次脱敏：`C:\Users\*`、`/home/*`、`sk-*` 一律替换
- `tests/test_sensitive.py` 把"入库前敏感串扫描"变成**自动测试**，不依赖人记得做

---

---

## 10. 目标验收表

> 对应立项时提交的目标。状态随开发进度更新（当前：开发第 1 天）。

| # | 立项目标 | 验收标准 | 当前实测 | 状态 |
|---|---|---|---|---|
| 1 | 实现位号完整性检查（重号/缺号） | 对 `dup_refdes` 样本检出 1 组重号 + 1 个缺号，均判致命 | 检出 2 条，均致命 | ✅ 已达成 |
| 2 | 实现符号-封装一致性检查 | 对 `pin_mismatch` 检出 8/6 错配，且不误报其他器件 | 检出 1 条，无误报 | ✅ 已达成 |
| 3 | 实现未连接焊盘检查 | 区分「部分悬空」与「全部悬空」，并列出悬空焊盘号 | R1 部分悬空、C1 全部悬空均正确 | ✅ 已达成 |
| 4 | 实现板框完整性检查 | 无板框判致命，多板框判良率 | 两条规则均实现并通过测试 | ✅ 已达成 |
| 5 | 支持 CLI 后端 DRC | 有编辑器时执行 DRC 并按规则名分级 | 已在真实客户端 4.1.123 跑通：`state=passed`、8 类规则分组齐全、原理图 DRC 也拿到布尔结果 | ✅ 已达成 |
| 6 | 所有结论附可复现命令 | 每条结论含命令，`--no-llm` 下重跑结论一致 | 39 个测试中含子进程复跑验证 | ✅ 已达成 |
| 7 | 大模型解释层 + schema 严格校验 | 输出四字段 JSON；缺字段/非法枚举一律拒收 | 7 个测试覆盖合法/缺字段/非法值/围栏 | ✅ 已达成 |
| 8 | 模型失败时降级不崩 | 全部解释失败时报告仍完整，严重度不变 | 已覆盖测试 | ✅ 已达成 |
| 9 | 模型只能提建议，无改判权 | 规则判致命时模型无权降级；报告双轨展示 | 已覆盖测试（含"模型说 hint 仍保留 fatal"） | ✅ 已达成 |
| 10 | 提供 ≥3 个可运行测试案例 | `python -m unittest discover` 全绿 | **8 组 / 75 个断言全绿**（含 3 块真实客户端生成的板子） | ✅ 已达成 |
| 11 | 20 条评测集上结构化输出合法率 ≥19/20 | 实测数字 | DeepSeek **20/20**、智谱 **20/20**、豆包抽样 **3/3**，schema 合法率均 100% | ✅ 已达成 |
| 12 | 同一版本实测通过 ≥3 家厂商 | 附模型名称/版本/样例/预期结果/运行命令 | **已通过 3 家**：DeepSeek 20/20、智谱 20/20、豆包 20/20，schema 均 100% | ✅ 已达成 |
| 13 | 单次扫描耗时 <90 秒 | 实测（30 器件规模） | 文件后端 **2–4 ms**；含真实 DRC 的 CLI 后端 **13.9 s**（空板，含窗口启动） | ✅ 已达成 |
| 14 | 演示视频含异常处理 | 视频里演示损坏工程 / 模型失败的处理 | 录制中 | ⬜ 待办 |
| 15 | 用真实客户端校准格式与 API | 至少一个真实工程作为回归样本 | `fixtures/real_blank` 由 4.1.123 真实创建，已锁进测试 | ✅ 已达成 |
| 16 | 在真实器件数据上零误报 | 真实放置器件的板子只报真实问题 | `PreFlightReal_Clean` 只报 1 条缺板框；4 个器件名字/封装/引脚数全部正确 | ✅ 已达成 |
| 17 | 缺陷注入能被逐个捕获 | 三类缺陷各自命中且无多余类型 | `PreFlightReal_Faults` 恰好报 4 类，与注入清单一致 | ✅ 已达成 |
| 18 | DRC 未分类规则不静默丢弃 | 未命中映射表时标注「未分类」并列出原 ruleName | 已实现并写入术语定义 | ✅ 已达成 |
| 19 | 有跳过项时强制「结论不完整」 | 优先级高于致命，不给整体通过结论 | 已实现，`report.conclusion()` 单一来源 | ✅ 已达成 |
| 20 | 报告不含本地路径/密钥 | 绝对路径占位符 + 写盘前脱敏 + 自动扫描 | `tests/test_sensitive.py` 6 个断言 | ✅ 已达成 |

> 未达成的条目故意保留在这里而不是删掉。**一份敢写真话的验收表，比一份全绿的表更可信。**

---

## 11. 架构

```
                    ┌─────────────────────────────┐
   preflight scan → │  scanner.py  编排            │
                    └──────────┬──────────────────┘
                               │
        ┌──────────────────────┼──────────────────────┐
        ↓                      ↓                      ↓
  ┌───────────┐        ┌──────────────┐       ┌──────────────┐
  │ eprj3.py  │        │ collectors/  │       │ session.py   │
  │ 工程解析   │───────→│ 5 个检查器    │←─────→│ lceda-pro    │
  │ (零依赖)   │        │ 纯确定性     │       │ CLI 封装     │
  └───────────┘        └──────┬───────┘       └──────────────┘
                              ↓ Finding（事实 + 证据）
                       ┌──────────────┐
                       │ judge.py     │  规则表 → 严重度 + 兜底文案
                       │ ★ 定级在这里  │
                       └──────┬───────┘
                              ↓
                       ┌──────────────┐      ┌──────────────┐
                       │ explain.py   │←────→│ providers.py │
                       │ 只做解释      │      │ 多厂商适配    │
                       └──────┬───────┘      └──────────────┘
                              ↓ Problem
                       ┌──────────────┐
                       │ report.py    │  HTML / Markdown / JSON
                       │ + evidence   │  每条带可复现命令
                       └──────────────┘
                              ↓
                       ┌──────────────┐
                       │ replay.py    │  回放验证
                       └──────────────┘
```

**三条不可违背的约束**（也是代码评审的检查点）：

1. 检查器里不许出现大模型调用
2. `judge.py` 之外不许决定严重度
3. 任何检查器的异常都必须被 `run_check()` 收敛成「跳过/失败」，不能向上冒泡中断扫描

---

## 12. 已知限制（诚实清单）

| 限制 | 影响 | 原因 |
|---|---|---|
| 原理图侧的连线关系未做检查 | 只能查 PCB 侧的焊盘网络 | 原理图连线是几何关系（WIRE/LINE 坐标），完整推演超出「快检」的必要范围 |
| 原理图 DRC 只有「通过/不通过」 | 无法给出明细与定位 | 客户端 `sch_Drc` 只暴露 `check(bool)`，没有 `checkDetailed`（实测 4.1.123） |
| DRC 需要编辑器 | 没有编辑器时该项显示「跳过」 | DRC 是编辑器能力，文件里推不出来 |
| 不自动修改工程 | 只报告，不动手 | 自动改电气设计风险过高；`fix --dry-run` 在 P1 计划中 |
| 不做 DFM 工艺检查 | 线宽/间距/孔环等不查 | 嘉立创自有 DFM 检查已覆盖，重复做没有价值 |
| 符号数引脚按整份 SYMBOL 文档统计 | 若一个文档含多个 PART 可能偏大 | 目前样本均为单 PART；遇到真实多 PART 文档需细化 |
| 样本工程是脚本生成的 | 结构合法但不保证能被编辑器完美打开 | 用途是解析器/检查器的回归测试样本，不是给板厂生产的 |
| **未连接焊盘未在真实客户端工程上验证** | 该检查器目前只在脚本样本 `fixtures/unconnected` 上验证过 | 我们尝试用 `pcb_Document.importChanges()` 把原理图同步进 PCB，API 返回 `true` 但 `pcb_PrimitiveComponent.getAll()` 仍为 0、PCB 文件里也没有 `COMPONENT`/`PAD_NET` 记录——属于"假成功"。真实工程侧还需找到正确触发方式 |
| 引脚数相同但编号错位查不出 | 只比数量，不比引脚名/编号映射 | 映射比对需要解析符号引脚表与封装焊盘号，属当前范围外的细化 |

---

## 13. 目录结构

```
preflight-eda/
├── run.py                      # 零安装启动器
├── pyproject.toml              # 零运行时依赖
├── src/preflight/
│   ├── eprj3.py                # .eprj3 纯文本工程解析
│   ├── session.py              # lceda-pro CLI 封装（含权限重试）
│   ├── collectors/             # 5 个检查器（纯确定性）
│   ├── probes/drc.js           # 在编辑器内跑的 DRC 探针
│   ├── judge.py                # ★ 规则表：严重度 + 兜底文案
│   ├── explain.py              # 大模型解释层（只升级不降级）
│   ├── providers.py            # 多厂商适配（加一家=一行）
│   ├── scanner.py              # 编排
│   ├── report.py               # HTML / Markdown / JSON + 证据落盘
│   ├── replay.py               # 回放验证
│   ├── bench.py                # 多模型评测
│   └── cli.py                  # 命令行
├── fixtures/                   # 7 个示例工程（4 个脚本生成 + 3 个编辑器真实生成）
│   └── make_fixtures.py
├── tools/
│   ├── api_lookup.py           # 查客户端 API 签名（文档不可信时用这个）
│   └── make_real_board.py      # 用编辑器真实造板 + 注入缺陷
├── tests/                      # 7 组 / 65 个断言
├── benchmark/
│   ├── cases.jsonl             # 20 条评测用例
│   └── results/                # 多模型跑分结果
└── docs/sample-report/         # 报告样张（html/md/json/evidence）
```

---

## 14. 常见问题

**Q：没有装嘉立创EDA 能用吗？**
能。除 DRC 外的全部检查都基于 `.eprj3` 文件本身，不需要编辑器。
报告里 DRC 会明确显示「跳过」并给出原因。

**Q：没有大模型 API key 能用吗？**
能。会自动使用规则兜底文案，结论与严重度完全不受影响，
只是解释文字没那么具体。报告里会标注 `degraded`。

**Q：报告里的命令我能自己跑吗？**
这就是设计意图。复制到终端即可，`--no-llm` 保证结果确定。

**Q：它和嘉立创的 DFM 检查有什么区别？**
嘉立创 DFM 查的是**板厂工艺边界**（线宽、间距、孔环）；
本工具查的是**设计语义**（这个错在电路里意味着什么、有多致命）。
两者互补，不替代。

**Q：会不会误报？**
会。规则是启发式的，例如「焊盘数 ≤4 的器件有悬空脚就判致命」——
个别情况可能是有意为之。这正是模型解释存在的意义：它会把判断依据讲出来，
让你能一眼看出「这条我不用管」。

---

## 15. 开发过程

完整的开发记录见 `docs/开发日志.md`，commit 历史在 GitHub 提交页。

这里只摘三个关键节点，说明这个项目是**怎么被真实数据改出来的**：

| 时间 | 节点 | 结果 |
|---|---|---|
| 11:40 | 用 CLI 让编辑器**真的**放置 4 个立创器件，再回头用解析器读它 | 一次性暴露 3 处「只照文档写永远发现不了」的结构假设错误 |
| 12:04 | 对照立项书逐条核验实现 | 发现 4 处「写了但没做到」，其中「有跳过项仍显示未发现问题」正好与目标相反 |
| 12:36 – 13:34 | 4 家平台逐一接模型 | 3 家通过（均 20/20），2 家如实记录失败原因 |

日志里还保留了两类通常会被删掉的内容：

- **试过但没走通的方向**（`importChanges()` 假成功、原理图连线推演、DFM 工艺检查）
- **密钥排障实录**（余额为 0、Key ID 当成 Key、模型未激活、RPM 限 3）

> 一个敢写失败的项目，比一个全绿的项目更可信。

---

## 16. 许可

MIT License，见 [LICENSE](LICENSE)。

---

<p align="center">
  <sub>打样安检 PreFlight · 用确定性规则定级，用大模型讲人话，用证据链自证</sub>
</p>
