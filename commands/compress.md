---
description: 把长对话/长上下文压进 token-forge 三层无损存储，拿回 doc_id 与 L2 索引
argument-hint: <file | ->
---
> 说明：本机 Qoder 不把 `commands/*.md` 扫描成斜杠命令；真正入口是技能 `/token-forge:token-forge` + 动作词。本文件仅作动作规格参考。

# /token-forge:compress

调用 token-forge 的确定性压缩引擎，把长对话/文档压成「L2 极简索引 + L1 压缩卡 + L0 原文库」，拿回 `doc_id`。

## 用法

```
/token-forge:compress <文件路径>
```

`<file>` 可以是文件路径，也可以是 `-`（从 stdin 读）。先用 `list` 看是否已压过同一内容。

## 执行步骤

1. 运行插件的压缩脚本（脚本在插件的 `scripts/` 下，如 `~/.qoder-cn/plugins/cache/local/token-forge/<版本>/scripts/compress.py`；不确定位置时先跑 `selfcheck` 打印路径）：
   ```bash
   python <plugin>/scripts/compress.py <file> --json
   ```
2. 读取返回 JSON：`doc_id`、`input_chars`、`index_chars`、`ratio_chars`、`ratio_tokens`、`cards_count`、`mandatory_count`。
3. **必须**再跑校验，exit 0 才允许使用；exit 2 表示压缩结果有问题，回退重压或修卡，不许绕过：
   ```bash
   python <plugin>/scripts/verify_lossless.py <doc_id>
   ```
4. 告诉用户：`doc_id`、L2 索引文件路径、压缩比；上下文里只保留 L2 索引，细节按 `recall` 回捞。

## 不变量

- 数字、专名、否定、条件、引用、命令、路径永不丢。
- 不确定是否冗余就保留。
- 校验 FAIL 必须回退，不允许带病使用。
