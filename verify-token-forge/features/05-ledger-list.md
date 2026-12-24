# 05 账本（forge list）

列出已压文档：doc_id、标题、压缩比、时间等，让用户一眼看到“压了什么、省了多少”。

## Sub-features

- `forge.py list` 列全部已压文档。
- 每行含 `doc_id` 与压缩信息（`input_chars / index_chars / ratio_chars`）。

## How to get to it (user POV)

用户在会话里说「账本 / list」，或 `python scripts/forge.py list`。

## Driving it with CLI

```bash
cd C:\Qoder工作区\token-forge
env TOKEN_FORGE_HOME=<tmp> python scripts/forge.py list
rc=$?; echo "EXIT=$rc"
```

稳定句柄：退出码 0；输出含刚压缩的 `doc_id`。

## 可观察终态

rc 0；列表里出现本次 `compress` 得到的 `doc_id` 及对应字数/比。

## Gotchas

- 账本是按当前 `TOKEN_FORGE_HOME` 的 store 读；换 home 看不到别处的文档。
- 空 store（还没压过）应显示空列表，不报错。
