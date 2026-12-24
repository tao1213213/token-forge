# 04 按指针回捞（recall）

给定 `doc_id` 与问题，按压缩卡指针回捞对应 L0 原文，返回逐字摘录与命中判定。

## Sub-features

- 相关查询 → `found:true`、`exact:true`，返回 `pointer` 与 `l0_excerpt`（逐字来自 L0）。
- 无关查询 → `found:false`、退出码 1（置信门，防乱答）。
- 命中带分数/边际 `score/margin`，便于判断是否过门。
- 主题锚点回归：`dialogue_100k` 查询“索引字数上限”必须命中“索引上限 1000 字，后面就按这个来”，不能命中“单卡字数上限 40 字”。

## How to get to it (user POV)

用户在会话里说「回捞 <doc_id> <问题> / recall」，或 `python scripts/recall.py <doc_id> "<query>" --json`。

## Driving it with CLI

```bash
cd C:\Qoder工作区\token-forge
env TOKEN_FORGE_HOME=<tmp> python scripts/recall.py <doc_id> "超时是多少" --json
rc=$?; echo "EXIT=$rc"
# 负控：
env TOKEN_FORGE_HOME=<tmp> python scripts/recall.py <doc_id> "今天天气怎么样" --json
rc=$?; echo "EXIT=$rc"
```

稳定句柄：JSON 的 `found`、`exact`、`pointer`、`card.text`；退出码。

## 可观察终态

正例：rc 0、`found:true`、`exact:true`、`l0_excerpt` 含答案（实测 `请求超时 120 秒`，`pointer=p▸<id>#L15-15`）。负例：rc 1、`found:false`。

## Gotchas

- 负控必须被判 `found:false`；若无关问题也 found=true，说明置信门失效（真 bug）。
- 基准集 A2 要求 ≥19/20 命中（留出 A7 ≥18/20），别把标准降到凑数。
