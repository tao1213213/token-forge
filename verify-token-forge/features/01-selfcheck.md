# 01 安装自检（Doctor / selfcheck）

证明插件布局完整、存储可写、后端可用——任何驱动前的只读体检。

## Sub-features

- 插件布局检查：`scripts/` 下 `compress.py`、`verify_lossless.py`、`recall.py`、`forge.py` 齐全，且 `skills/token-forge/SKILL.md` 可达。
- Python 解释器可用。
- store 可写：`store/L0|L1|L2` 三个目录能解析并写入。
- token 后端：tiktoken 可选，缺则字符兜底。

## How to get to it (user POV)

用户在会话里说「自检 / selfcheck」，或直接跑 `python scripts/selfcheck.py`。

## Driving it with CLI

```bash
cd C:\Qoder工作区\token-forge
env TOKEN_FORGE_HOME=<一次性临时目录> python scripts/selfcheck.py --json
rc=$?; echo "EXIT=$rc"
```

稳定句柄：退出码 0 且输出含 `[ok] layout`、`[ok] store`、`[ok] token_backend`。

## 可观察终态

rc 0；输出列出 `scripts_dir` 与 store home，无 `missing_scripts`。

## Gotchas

- 不带 `TOKEN_FORGE_HOME` 会以默认真账本 home 检查（只读体检不写，但仍建议隔离）。
- tiktoken 缺失不算失败，`token_backend` 会回退字符计数。
