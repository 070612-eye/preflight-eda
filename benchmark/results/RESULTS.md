# 多模型兼容性实测结果

同一作品版本 + 同一组测试用例 + 同一套 schema 校验。
「验证通过」= schema 合法率 ≥19/20（95%）且 用例通过率 ≥90%。
阈值对齐立项书目标 6——要求 20/20 会把「通过」变成运气游戏。

**实测通过的厂商：3 / 3**

| 厂商 | 模型 | 验证通过 | 通过/总数 | 通过率 | schema 合法率 | 平均耗时 |
|---|---|:---:|---:|---:|---:|---:|
| DeepSeek | deepseek-chat | ✅ | 20/20 | 100% | 100% | 2.28s |
| 智谱 GLM | glm-4-flash | ✅ | 20/20 | 100% | 100% | 5.17s |
| 字节豆包 | doubao-seed-2-1-lite-260915 | ✅ | 20/20 | 100% | 100% | 37.76s |

## 复现命令

```bash
# DeepSeek deepseek-chat
preflight bench --providers deepseek
# 智谱 GLM glm-4-flash
preflight bench --providers zhipu
# 字节豆包 doubao-seed-2-1-lite-260915
preflight bench --providers doubao
```
