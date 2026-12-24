# 02 压缩（三层无损存储）

把一段长文本压进 L0 原文 / L1 压缩卡 / L2 极简索引，拿回 `doc_id` 与压缩比。

## Sub-features

- 压缩基准 `benchmarks/dialogue_100k.txt`（~100k 字符）→ `index_chars<=1000`、`ratio_chars>=100`。
- 未调参留出集 `benchmarks/heldout_100k.txt` → `verify_lossless` rc 0、`index_chars<=1000`、`ratio_chars>=100`。
- 长文档 `benchmarks/doc_long.txt`（474 卡 / 416 必留）→ 逐卡 marker 超预算时自动用 `<起>-<终>.<类型>` 区间索引：`index_chars=766<=1000`、`index_fits=true`、`index_mode="ranges"`；L1 仍保留 474 张卡，verify rc 0。
- 产出 `doc_id`，落 `store/L0/<id>.txt`、`store/L1/<id>.json`、`store/L2/<id>.jsonl`。
- 幂等：同输入两次压缩 → 同 `doc_id`、同 DB 行数。

## How to get to it (user POV)

用户在会话里说「压缩 <文件> / compress」，或 `python scripts/compress.py <file|-> --json`。

## Driving it with CLI

```bash
cd C:\Qoder工作区\token-forge
env TOKEN_FORGE_HOME=<tmp> python scripts/compress.py benchmarks/dialogue_100k.txt --json
rc=$?; echo "EXIT=$rc"
```

稳定句柄：JSON 里的 `doc_id`、`input_chars`、`index_chars`、`ratio_chars`、`ratio_tokens`、`cards_count`、`mandatory_count`。

## 可观察终态

rc 0；JSON 含 `doc_id`；`index_chars<=1000` 且 `ratio_chars>=100`（基准基准值实测 `999 / 100.1x`，token 比 `169.12x`）。

## Gotchas

- 阈值是验收门槛，别为凑 PASS 放宽；基准数字以本次实跑的 JSON 为准，不引用历史快照。
- `TOKEN_FORGE_HOME` 不设会写进真实账本。
