# token-forge 功能地图

本目录是 token-forge 用户可见行为的**维护中验证源**。驱动前先读本索引，再按对应 feature 文件操作。项目根：`C:\Qoder工作区\token-forge`。

## 基线前置条件

- 每个验证用一次性 `TOKEN_FORGE_HOME`（如 `C:\Users\78227\AppData\Local\Temp\tf-verify-<RUN_ID>`），**绝不碰默认 `~/.qoder-cn/data/token-forge`**。
- 先跑 `python scripts/selfcheck.py` 确认 rc 0（layout / store / token_backend 全 ok）。
- 项目根 `git status --short` 记基线，区分在途改动。
- 绝不驱动不是本次启动的实例/目录。

## 驱动约定

- 命令一律在项目根执行；`TOKEN_FORGE_HOME` 用 `env` 前缀或先 `set`。
- 退出码在同一次调用内 `rc=$?` 捕获；禁 `| tail` 与尾随 echo 洗码。
- 断言只用稳定句柄：脚本退出码、JSON 字段、`[PASS]` 行、`Ran N / OK`，不用屏幕坐标。
- 每个 journey 留证落 `evidence/<日期>-<journey>.log`，清理后必须存活。
- 清理只删本次一次性 home，不碰 `evidence/`、`benchmarks/`。

## 功能清单

| # | 功能 | 文件 | 用户入口 |
|---|---|---|---|
| 01 | 安装自检（Doctor） | [01-selfcheck.md](01-selfcheck.md) | `selfcheck.py` |
| 02 | 压缩（三层无损存储） | [02-compress.md](02-compress.md) | `compress.py <file>` |
| 03 | 无损校验 | [03-verify-lossless.md](03-verify-lossless.md) | `verify_lossless.py <id>` |
| 04 | 按指针回捞 | [04-recall.md](04-recall.md) | `recall.py <id> <q>` |
| 05 | 账本（list） | [05-ledger-list.md](05-ledger-list.md) | `forge.py list` |
| 06 | 教训→规则闭环 | [06-lesson-rule.md](06-lesson-rule.md) | `forge.py lesson/rule` |
| 07 | 全量验收回归（A1-A8） | [07-acceptance.md](07-acceptance.md) | `run_acceptance.py` |
