---
description: 列出已压入 token-forge 的文档（doc_id、标题、字数、时间），并做一次环境自检
argument-hint: "[--selfcheck]"
---
> 说明：本机 Qoder 不把 `commands/*.md` 扫描成斜杠命令；真正入口是技能 `/token-forge:token-forge` + 动作词。本文件仅作动作规格参考。

# /token-forge:list

查看 token-forge 的账本：压过哪些文档、怎么找回 `doc_id`；顺带自检插件是否装好。

## 用法

```
/token-forge:list
/token-forge:list --selfcheck
```

## 执行步骤

1. 列文档：
   ```bash
   python <plugin>/scripts/forge.py list
   ```
   输出每条：`doc_id`、首行标题（≤30 字）、`input_chars`、`index_chars`、压缩比、时间。
2. 自检：
   ```bash
   python <plugin>/scripts/selfcheck.py
   ```
   返回 0 且列出：插件路径、store 目录、python 版本、tiktoken 是否可用、L0/L1/L2 是否可写。
3. 把结果用一小段话告诉用户；如果自检有 FAIL，指出哪一项和怎么修。
