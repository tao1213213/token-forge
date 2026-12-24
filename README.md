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
| L2 | 极简索引（`<seq>.<类型字母> <短头>`；超预算时自动合并为 `<起>-<终>.<类型>` 区间，预算 ≤1000 字） | `store/L2/<id>.jsonl` | 日常只加载它 |

数据目录默认 `~/.qoder-cn/data/token-forge/`，可用环境变量 `TOKEN_FORGE_HOME` 覆盖。

## 安装（Qoder 插件）

```text
install_extension(source="local", kind="plugin", filePath="<...>/token-forge-0.1.3.zip")
```

装完新开一个会话，技能目录里应出现 `token-forge:token-forge`。本机 Qoder 只加载插件的 `skills`，`commands/*.md` 不会注册成斜杠命令。

**脚本在哪**：安装后脚本在插件缓存目录 `~/.qoder-cn/plugins/cache/local/token-forge/<版本>/scripts/`。不确定时跑 `python <plugin>/scripts/selfcheck.py`，它会打印 `scripts_dir` 和 store 路径。

## 怎么用（Qoder 里）

**入口是技能**：在会话里说 `/token-forge:token-forge 压缩 长对话.txt`，或直接说动作词（压缩 / 校验 / 回捞 / 记教训 / 账本 / 自检），技能会路由到对应脚本。

> 本机 Qoder 只加载插件的 `skills`（`commands/*.md` 不会被扫描成斜杠命令），所以不依赖 commands。

| 动作 | 做什么 |
|---|---|
| 压缩 `<file>` / `compress` | 压进三层存储，拿回 `doc_id` 与 L2 索引 |
| 校验 `<doc_id>` / `verify` | 校验压缩卡 vs L0（exit 0 过 / 2 挂） |
| 回捞 `<doc_id> <query>` / `recall` | 按指针回捞事实 |
| 记教训 / `lesson` | 记教训成规则 / 查规则命中 |
| 账本 / `list` | 列已压文档 |
| 自检 / `selfcheck` | 安装自检（打印 `scripts_dir`） |

## 命令行

```bash
python <plugin>/scripts/compress.py   <file|-> [--json]   # 压原文 → L0/L1/L2
python <plugin>/scripts/verify_lossless.py <id>           # 校验压缩卡 vs L0 原文
python <plugin>/scripts/recall.py     <id> <query> [--json] # 按指针回捞
python <plugin>/scripts/forge.py      list                # 已压文档账本（doc_id/标题/字数/比/时间）
python <plugin>/scripts/forge.py      lesson add|rule check|rule list|rule retire|rule rollback --to N|status
python <plugin>/scripts/selfcheck.py  [--json]            # 安装自检（路径/存储/后端）
```

## 上手三步

```bash
# 1) 把一段长对话压进去（拿回 doc_id 与 L2 索引）
python <plugin>/scripts/compress.py 长对话.txt --json
# 2) 校验必过（exit 0），再把 L2 索引当上下文用
python <plugin>/scripts/verify_lossless.py <doc_id>
# 3) 需要细节时回捞；做完记一条教训
python <plugin>/scripts/recall.py <doc_id> "超时是多少"
python <plugin>/scripts/forge.py lesson add "上传前必须校验文件 sha256 摘要" --kind mistake
```

详见 `skills/token-forge/SKILL.md`。

## v0.1.3

- 长文档必留卡过多时，L2 自动改用区间索引；L1 卡片与零损失校验不减少。
- 修复“索引字数上限”被“单卡字数上限”等同模板召回顶掉的问题。
- 插件包排除维护用 `verify-token-forge` 与打包脚本自身。

## 回滚

状态在 `store/forge.db`（SQLite）+ `store/L0|L1|L2`。回滚规则：`forge.py rule rollback --to <rule-version>`。清空：删数据目录即可，不影响仓库。

## License

MIT
