# 多模型兼容性实测结果

同一作品版本 + 同一组测试用例 + 同一套 schema 校验。
「验证通过」= schema 合法率 100% 且 用例通过率 ≥ 90%。

**实测通过的厂商：1 / 1**

| 厂商 | 模型 | 验证通过 | 通过/总数 | 通过率 | schema 合法率 | 平均耗时 |
|---|---|:---:|---:|---:|---:|---:|
| DeepSeek | deepseek-chat | ✅ | 20/20 | 100% | 100% | 2.72s |

## 复现命令

```bash
# DeepSeek deepseek-chat
preflight bench --providers deepseek
```
