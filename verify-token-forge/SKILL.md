---
name: verify-token-forge
description: "验证 token-forge（Qoder 本地插件 · 极致压缩，零第三方依赖 Python CLI）——用真实脚本驱动 自检/压缩/校验/回捞/账本/教训规则 六条用户路径并留证。当改动 scripts/ 或 skills/ 后做回归验收，或需要证明压缩→校验→回捞闭环可用时使用。项目根 C:\\Qoder工作区\\token-forge。"
---

# verify-token-forge

项目根：`C:\Qoder工作区\token-forge`（以下命令均在此目录执行）。功能地图：`features/README.md`。
证据存放：`C:\Qoder工作区\token-forge\verify-token-forge\evidence\`（清理后必须存活）。

**隔离铁律**：每次验证都要设一个一次性 `TOKEN_FORGE_HOME`，绝不碰真实 store（默认 `~/.qoder-cn/data/token-forge/`）。推荐：
`TOKEN_FORGE_HOME=C:\Users\78227\AppData\Local\Temp\tf-verify-<RUN_ID>`。

## Launch

无服务常驻——token-forge 是一组短命 CLI 脚本，无需构建/安装。每条驱动都是「起一个隔离 home → 跑脚本 → 自退」：

- 隔离 home：`set TOKEN_FORGE_HOME=<一次性临时目录>`（Git Bash: `TOKEN_FORGE_HOME=/c/Users/78227/AppData/Local/Temp/tf-verify-$RANDOM`）。
- 就绪判据：`python scripts/selfcheck.py` 退出码 0 且 `[ok] layout / store / token_backend` 全过。
- 结束：删本次临时 home 目录即可；脚本本身自退，无进程要杀。

## Doctor

只读体检优先跑 `python scripts/selfcheck.py [--json]`：检查插件布局（必需脚本 + `skills/token-forge/SKILL.md`）、Python 可用、store 可写（L0/L1/L2）、token 后端（tiktoken 可选，缺则字符兜底）。退出码 0 可用 / 2 缺件。**Doctor 必须先于任何驱动**——它不写真实数据。

## Drive

全部命令都在隔离 home 下执行（`env TOKEN_FORGE_HOME=<tmp>`）。实测过的六条用户路径：

- **自检**：`python scripts/selfcheck.py --json`（rc 0，4 项 ok）。
- **压缩**：`python scripts/compress.py benchmarks/dialogue_100k.txt --json` → 拿 `doc_id`、`index_chars`、`ratio_chars`、`ratio_tokens`；再 `python scripts/compress.py benchmarks/heldout_100k.txt --json` 验证未调参泛化。
- **无损校验**：`python scripts/verify_lossless.py <doc_id>`（rc 0 过 / 2 挂）；输出 `[PASS] ... checks={structure,pointer,verbatim,coverage,...}`。
- **回捞**：`python scripts/recall.py <doc_id> "超时是多少" --json` → `found:true, exact:true, pointer, l0_excerpt`；无关查询应 `found:false`、rc 1（负控）。
- **账本**：`python scripts/forge.py list` → 列出已压文档（`doc_id/标题/字数/比/时间`）。
- **教训规则闭环**：`python scripts/forge.py lesson add "上传前必须校验文件 sha256 摘要" --kind mistake`，再 `python scripts/forge.py rule check "<相似错误>"`（rc 0 命中 / 1 不命中），`rule list` / `status`。
- **回归套件**：`python -m unittest discover -s tests`（90 测试，隔离或默认 store 均可；`test_acceptance` 的 A1-A8 也可 `python scripts/run_acceptance.py --json`）。
- **全量验收（最权威）**：`python scripts/run_acceptance.py --json` → 8 项 A1..A8 全 PASS 才 rc 0。

## Evidence

每次证明捕获（命令以**同一次调用**内的 `rc=$?` 捕获，禁止 `| tail` 或尾随 echo 重跑洗码）：
- `selfcheck --json` 的 4 项 ok 输出 + 退出码；
- `compress.py` 的 JSON（记 `input_chars/index_chars/ratio_chars/ratio_tokens`）；
- `verify_lossless.py` 的 `[PASS]` 行 + 退出码；
- `recall.py` 的 `found/exact/pointer` + 退出码（正例 found=true，负例 found=false rc=1）；
- `run_acceptance.py --json` 的 A1..A8 表 + 退出码；
- `unittest` 的 `Ran N tests / OK`。

落盘：`verify-token-forge\evidence\<日期>-<journey>.log`（例如 `20261221-compress-verify-recall.log`）。

## Cleanup

删本次一次性 `TOKEN_FORGE_HOME` 临时目录（记录路径后 `rm -rf` 或 `Remove-Item -Recurse`）；**绝不删默认 `~/.qoder-cn/data/token-forge`**——那是用户真实数据。脚本都是短命进程，卡住时只 `taskkill /PID <自己记的 pid>`，绝不按进程名杀 `python*`。清理不碰 `evidence/` 与 `benchmarks/`。

## Helpers

未附带脚本；上述命令即全部驱动面。唯一“等价助手”是 `scripts/run_acceptance.py --json`（8 项自动验收）与 `scripts/selfcheck.py`（Doctor），都已实测可跑。

## 完成条件

**(a) 必须跑到的用户路径**（改动哪块跑哪块；全量回归则全跑）：
- 改 `compress` / 压缩核心 → `compress.py`（基准 + 留出）+ `verify_lossless.py`；
- 改 `recall` → `recall.py`（正例 found=true + 负例 found=false rc 1）；
- 改 `forge` / 规则 → `forge.py lesson add` + `rule check` + `status`；
- 改 `forge_common` / 存储 / 后端 → `selfcheck.py` + `run_acceptance.py --json`；
- 任何改动 → 至少 `unittest discover -s tests` 全绿 + 相关路径留证。

**(b) 必须出现的输出**：`selfcheck` rc 0（4 项 ok）；`verify_lossless` `[PASS]`（checks 全 true）；`run_acceptance` A1..A8 全 PASS；`unittest` 的 `Ran 90 tests / OK`（或当前真实数）；`compress` 的 JSON 带 `doc_id/index_chars/ratio_chars`。

**(c) 不许出现的错误**：任何 `verify` 出 `[FAIL]` 或缺 token；负控查询被误判为 `found:true`；`run_acceptance` 任一项非 PASS；真实 store 被写入（隔离 home 应是一次性目录）；`ModuleNotFoundError` / 缺脚本 `missing dependency:`。

## 坑（全局）

- 先设 `TOKEN_FORGE_HOME` 再跑；不设会写进 `~/.qoder-cn/data/token-forge` 真账本。
- 退出码在同一次调用内 `rc=$?` 捕获；禁 `... | tail` 管道（会吞掉真 rc）。
- `benchmarks/dialogue_100k.txt` ~100k 字符、留出集 `heldout_100k.txt`；A2 阈值 19/20、A7 ≥18/20 是验收门槛，别把测试标准放宽去凑 PASS。
- 数字要带出处：`ratio_chars`/`ratio_tokens` 来自 `compress.py` JSON；`acceptance-latest` 之类快照是历史值不是当前态，引用前现跑。
- 工作区可能被其他会话并发编辑；验证前看 `git status --short` 区分在途改动。
