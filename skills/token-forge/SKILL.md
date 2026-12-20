---
name: token-forge
description: "把长对话/长上下文压到极致、关键信息一个不丢的持久压缩引擎：L0 原文库 + L1 带指针压缩卡 + L2 极简索引三层无损存储，校验器强制通过后才允许继续，教训→规则闭环越用越准。用于 压缩上下文、省token、长对话压缩、10万字变1千字、回忆历史、教训规则闭环，以及动作词 compress/verify/recall/lesson/list/selfcheck 触发的压缩、校验、回捞、记教训、查账本、自检 等场景；当对话变长、上下文窗口吃紧、需要\"上下文只装索引、细节按需回捞\"或想把踩过的坑沉淀成规则时使用。何时不用：逐字法务/医疗文本、代码文件本身、短文本无冗余——这三类不要压。"
license: MIT
---

# Token Forge：极致压缩 · 无损回捞 · 规则闭环

把「长对话/长上下文」换成「一行一条的极简索引」，索引里每条都带指针；需要细节时按指针回捞原文，字节级还原、关键信息一个不丢。
确定性校验器不签字，就不许继续——FAIL 一律回退重压，不允许绕过。

## 何时触发 / 何时不用

**触发**：压缩上下文、省 token、长对话压缩、10 万字变 1 千字、回忆历史对话、把教训沉淀成规则、上下文窗口快满了、想把原文存档后只留索引。
**不用**：逐字法务/医疗文本（一个字都不能改）、代码文件本身（要原样用）、短文本无冗余（压了不省还添风险）。

## 怎么调用（Qoder 里用技能触发；宿主不认 commands 斜杠命令）

**入口就是这个技能**：`/token-forge:token-forge` 后面跟一个动作词，或直接在消息里说动作 + 参数。收到下列任一词，直接走对应步骤，不要再问“你要干嘛”。

| 动作词（中/英） | 做什么 | 脚本 |
|---|---|---|
| `compress <文件或->` / 压缩 / 压上下文 | 落库压缩，拿 `doc_id` + 索引 | `compress.py` |
| `verify <doc_id>` / 校验 | 校验压缩卡 vs L0（0 过 / 2 挂） | `verify_lossless.py` |
| `recall <doc_id> <query>` / 回捞 / 回忆 | 按指针回捞事实 | `recall.py` |
| `lesson add\|check "<文本>"` / 记教训 / 查规则 | 记教训成规则 / 查命中 | `forge.py` |
| `list` / 账本 | 列已压文档 | `forge.py list` |
| `selfcheck` / 自检 | 安装自检 | `selfcheck.py` |

**`<plugin>` 指插件安装目录**：脚本在 `~/.qoder-cn/plugins/cache/local/token-forge/<版本>/scripts/`。第一次用先跑一次 `python <plugin>/scripts/selfcheck.py`，它会打印 `scripts_dir`；之后直接用这个路径。

**三步上手**（照抄）：
```bash
# 1) 压缩（拿 doc_id + L2 索引）
python <plugin>/scripts/compress.py 长对话.txt --json
# 2) 校验必过（exit 0 才用）；上下文只放 L2 索引
python <plugin>/scripts/verify_lossless.py <doc_id>
# 3) 需要细节回捞；做完记教训
python <plugin>/scripts/recall.py <doc_id> "超时是多少"
python <plugin>/scripts/forge.py lesson add "上传前必须校验文件 sha256 摘要" --kind mistake
```

## 工作流（决策点）

- **Step 0 · 判断对象**：对话→按轮次/发言抽卡；文档→按段落抽卡；表格→按行/列抽卡。先确认是「长且有冗余」才压，短文本直接跳过。
- **Step 1 · 落库压缩**：`python <plugin>/scripts/compress.py <file|->`（`-` 从 stdin 读）。产出 L0 原文库 + L1 压缩卡 + L2 极简索引，拿回 `doc_id`。忘了压过什么先查账本：`python <plugin>/scripts/forge.py list`。
- **Step 2 · 校验必过**：`python <plugin>/scripts/verify_lossless.py <doc_id>`，**exit 0 = PASS 才继续**；exit 2 = FAIL 必须回退重压或修卡，**不许绕过**。
- **Step 3 · 只装 L2 索引**：上下文里只放 L2（一行一条：`<seq>.<类型字母> <短头>`，如 `12.n 超时 120 秒`）。需要细节时再查：`python <plugin>/scripts/recall.py <doc_id> <query>` → JSON `{found, gate, card, pointer, l0_excerpt, exact, route}`，按 `pointer` 回捞 L0 原文，`exact=true` 即可引用；`found=false` 表示没有足够证据的卡，别硬答。
- **Step 4 · 沉淀规则**：任务结束把错误/教训/成功记下来：`python <plugin>/scripts/forge.py lesson add "<一句话>" --kind mistake|lesson|success`（自动蒸馏成规则并自检）。
- **Step 5 · 下次先查规则**：`python <plugin>/scripts/forge.py rule check "<本次上下文>"`（exit 0 命中 / exit 1 未命中），命中就照规则办。

## 不变量（不可违反）

1. **硬信号永不丢**：数字、专有名词、否定、条件、引用原文、命令、路径——永远保留，宁可多留不可错删。
2. **指针必可回 L0**：每条 L1 卡都带 `p▸L0#行号`，必须能字节级还原到原文。
3. **不确定就保留**：无法判断是否冗余的，按「保留」处理。
4. **校验 FAIL 不许绕过**：`verify_lossless.py` 返回 2 时只能重压/修卡，不得跳过继续。

## 三层存储

| 层 | 内容 | 位置（默认 `~/.qoder-cn/data/token-forge/`，可用 `TOKEN_FORGE_HOME` 覆盖） | 作用 |
|---|---|---|---|
| L0 | 原文逐行存档（只读） | `store/L0/<doc_id>.txt` | 永不删，回捞真源 |
| L1 | 压缩卡（每条带指针） | `store/L1/<doc_id>.json` | 结构化的「回忆」 |
| L2 | 极简索引（`<seq>.<类型字母> <短头>`，预算 ≤1000 字） | `store/L2/<doc_id>.jsonl` | 日常只加载它 |

**回滚**：状态在 `store/forge.db`（SQLite）。规则回滚 `python <plugin>/scripts/forge.py rule rollback --to <版本号>`；清空删数据目录即可，不影响仓库。验收留证：`python <plugin>/scripts/run_acceptance.py`。

## 参考索引

- `references/compression-rules.md` — **压卡前必读**：硬保留/可丢判据、卡片优先级、受保护 token 正则、歧义检查。
- `references/loop-protocol.md` — **做教训/规则闭环时读**：candidate/active/retired 生命周期、命中测试、去重、回滚、「永不放弃」机制。

## 示例：10 万字对话 → 压缩 → 回捞

```bash
python <plugin>/scripts/compress.py benchmarks/dialogue_100k.txt
# -> doc_id=3f9a1c...（10 万字入 L0，L2 索引 ≤1000 字；实测基准 100,001 字→999 字，100.1x 字符 / 169x token）
python <plugin>/scripts/verify_lossless.py 3f9a1c...
# -> PASS (exit 0)
python <plugin>/scripts/recall.py 3f9a1c... "超时是多少"
# -> {"found":true,"card":"超时 120 秒","pointer":"p▸L0#412","l0_excerpt":"...超时为 120 秒...","exact":true}
```

问「超时是多少」时，上下文里只有 L2 索引，`recall.py` 按 `p▸L0#412` 回捞到 `超时 120 秒` 和原文第 412 行，`exact=true`——省掉整段对话，事实依然可逐字引用。
