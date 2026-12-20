---
description: 从已压入 token-forge 的文档里按问题回捞事实，带 L0 原文指针
argument-hint: <doc_id> <query>
---
> 说明：本机 Qoder 不把 `commands/*.md` 扫描成斜杠命令；真正入口是技能 `/token-forge:token-forge` + 动作词。本文件仅作动作规格参考。

# /token-forge:recall

在已压缩文档上按问题检索压缩卡，返回卡片、指针 `p▸L0#行号`、L0 原文片段和 `exact` 标记。

## 用法

```
/token-forge:recall <doc_id> <query>
```

不知道 `doc_id` 时，先 `/token-forge:list` 或直接跑 `forge.py list` 查。

## 执行步骤

1. 运行：
   ```bash
   python <plugin>/scripts/recall.py <doc_id> "<query>" --json
   ```
2. 读 JSON：`found`、`gate`、`card`、`pointer`、`l0_excerpt`、`exact`、`route`。
3. 规则：
   - `found=true` 且 `exact=true` → 可以按 `l0_excerpt` 逐字引用，并给出 `pointer`。
   - `found=false` → **没有足够证据的卡，别硬答**；告诉用户“未命中（gate=…）”，可建议换关键词或直接看 L0。
4. 需要更多上下文时，用 `pointer` 去 L0 文件（`<store>/L0/<doc_id>.txt`）读对应行范围。

## 例子

```
/token-forge:recall 44aec4fffb1e 超时是多少
```

返回 `超时 120 秒` + `p▸44aec4fffb1e#L13-13` + 原文行。
