# 07 全量验收回归（A1-A8）

一条命令跑 8 项验收（压缩/召回/负控/幂等/规则闭环/L0 逐字/留出/置信门），全部 PASS 才 rc 0。

## Sub-features

- A1 压缩：`index_chars<=1000` 且 `ratio_chars>=100`。
- A2 召回：20 条事实命中 ≥19/20。
- A3 负控：篡改 L1 必须 FAIL verify。
- A4 幂等：压两次同 `doc_id`、同 DB 行数。
- A5 教训闭环：lesson add → 相似命中 → 无关不命中 → status 见规则。
- A6 L0 逐字：全部卡片是 L0 逐字子串（100%）。
- A7 留出：未调参留出 `verify_lossless` rc 0、`index_chars<=1000`、`ratio_chars>=100`、召回 ≥18/20。
- A8 置信门：3 条无关查询 `found:false`（rc 1）。

## How to get to it (user POV)

维护者/验证者的回归路径：`python scripts/run_acceptance.py --json`。

## Driving it with CLI

```bash
cd C:\Qoder工作区\token-forge
env TOKEN_FORGE_HOME=<tmp> python scripts/run_acceptance.py --json
rc=$?; echo "EXIT=$rc"
```

稳定句柄：输出表格的每个 `STATUS` 列（PASS/FAIL）与退出码。默认不写 `evidence/`（要写才加 `--write-evidence` 或 `--out`）。

## 可观察终态

rc 0；A1..A8 全部 `PASS`。基准实测：A1 `index_chars=999 ratio_chars=100.1 ratio_tokens=169.12`，A2 `20/20`，A6 `2500/2500`，A7 `index_chars=901 ratio_chars=111.0 recall=20/20`；另 doc_long `474/474` 逐字通过。

## Gotchas

- 默认不写 `evidence/`，免得覆盖历史快照；要留存用 `--out <dir>`。跑之前把 `TOKEN_FORGE_HOME` 设为一次性目录。
- 任一 check 非 PASS 时 rc 非 0；不要只看表格不看退出码。
