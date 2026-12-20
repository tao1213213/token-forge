# token-forge

把对话和上下文压到极致、同时关键信息一个不丢的持久压缩引擎。Qoder 本地插件（也可作为独立技能使用）。

## 它解决什么

- **省 token**：把长对话/长上下文压成「极简索引 + 指针」，上下文里只放索引，细节按指针回捞。
- **不丢信息**：原文永远留在本地 L0 库（SHA256 索引、只读），压缩卡逐条带指针 `p▸L0#行号`，回捞字节级还原。
- **越用越准**：每次出错、成功都沉淀成一条规则进入闭环；规则在真实失败样本上验证，失效就重写。

## 三层存储

| 层 | 内容 | 位置 | 作用 |
|---|---|---|---|
| L0 | 原文逐行存档 | `store/L0/<id>.txt` | 永不删，回捞真源 |
| L1 | 压缩卡（事实/数字/否定/决定/待办/教训，每条带指针） | `store/L1/<id>.json` | 结构化的「回忆」 |
| L2 | 极简索引（一行一条 ≤40 字） | `store/L2/index.jsonl` | 日常只加载它 |

数据目录默认 `~/.qoder-cn/data/token-forge/`，可用环境变量 `TOKEN_FORGE_HOME` 覆盖。

## 安装（Qoder 插件）

```text
install_extension(source="local", kind="plugin", filePath="<...>/token-forge-0.1.0.zip")
```

装完新开一个会话，技能目录里应出现 `token-forge:token-forge`。

## 命令

```bash
python scripts/compress.py   <file|->            # 压原文 → L0/L1/L2
python scripts/verify_lossless.py <id>           # 校验压缩卡 vs L0 原文
python scripts/recall.py     <id> <query>        # 按指针回捞
python scripts/forge.py      lesson add|rule check|rule list|rule retire|rule rollback --to N|status
```

详见 `skills/token-forge/SKILL.md`。

## 回滚

状态在 `store/forge.db`（SQLite）+ `store/L0|L1|L2`。回滚规则：`forge.py rule rollback --to <rule-version>`。清空：删数据目录即可，不影响仓库。

## License

MIT
