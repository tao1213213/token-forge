# 教训→规则闭环协议（loop-protocol）

每次出错、踩坑、成功都当成原材料：**记一条教训 → 蒸馏成一行祈使规则 → 在真实样本上自检 → 进入 active/candidate → 下次任务前先用规则查一遍**。规则只增不删，永远可回滚。

## 一、生命周期：candidate / active / retired

| 状态 | 含义 | 何时进入 |
|---|---|---|
| `candidate` | 候选：已蒸馏成规则，但没在样本上自证命中 | 新规则模式无法命中自己的来源，或 `rule add` 默认 |
| `active` | 生效：能命中自己的来源教训 | 蒸馏后自检 `match_ok` 通过 |
| `retired` | 退役：失效/重复/被回滚，保留记录不删除 | 去重淘汰、命中测试降级、`rule retire`、`rollback` |

命令（`scripts/forge.py`）：

```bash
forge.py lesson add "<一句话教训>" --kind mistake|lesson|success   # 存教训+蒸馏+自检
forge.py rule add "<规则文本>" [--state candidate|active|retired]  # 手工补规则
forge.py rule check "<上下文>"        # 命中 active 规则 → exit 0，否则 exit 1
forge.py rule list [--state active]   # 看版本、状态、hits
forge.py rule retire <id>             # 单条退役（不删）
forge.py rule rollback --to <N>       # 回滚到版本 N：version>N 的一律退役
forge.py hit-test                     # 用全部历史教训重放 active 规则，算命中率
forge.py status                       # docs/lessons/rules 计数与最新版本
```

## 二、从教训到规则（蒸馏）

- 输入是自然语言句子；`distill()` 确定性地产出：一行祈使规则（≤60 字，`必须/禁止/一律/先…` 开头）、一个 `pattern`（ASCII 标识符+数字+CJK 二元组，去停用词）、`terms`。
- 已是规则句式（`一律/必须/禁止/绝不/先/始终` 开头）→ 直接采用，截断到 60 字。
- 含 `因为/由于` → 改写成 `当…时，必须避免：…`；含 `当…时…` → 规范成 `当…时，必须/禁止…`。
- 蒸馏后**自检**：pattern 能否命中自己的来源教训？能 → `active`，不能 → `candidate`。

## 三、命中测试（hit test）

- `rule check "<文本>"`：对 active 规则逐一 `match_ok`（至少一个 ≥2 字特征词，或 ≥2 个单字重叠），取分值最高者；命中则 `hits+1` 并写 `rule_hits` 日志。
- `hit-test`（别名 `replay`）：拿所有历史教训重放，统计命中率 `matched/lessons`；**某条规则连自己的来源教训都命中不了 → 降级为 `candidate`**（不删除）。
- 命中率低下说明规则在漂移：看 `missed_lessons`，决定补规则或改规则。

## 四、去重处理

- 同一条教训重复 `lesson add`：判重按 `norm(text)`（压空白后比较）。
- 重复时**不新增教训**；若已有某条 active 规则（非本教训自己）没能命中这条教训，就把那条失效规则 `retired`，再为重复教训重蒸馏一条新规则——用「重复出现」当失效信号。
- `rule add` 按规范化文本判重，重复直接返回已存在规则。

## 五、回滚与版本

- 每条规则有单调递增 `version`；`rollback --to N` 把 `version > N` 的非 retired 规则全部 `retired`，并写 `rollbacks` 审计记录。
- 规则**从不静默删除**：退役只改 `state`，记录、来源 `source_lesson`、`hits` 都在库里，可追溯；导出/导入用 `export` / `import`（幂等跳过已存在）。
- 隔离数据目录：设 `TOKEN_FORGE_HOME` 可把库放到临时位置做实验，不动默认库。

## 六、「永不放弃」机制

- **每个 FAIL 都回到 compress**：`verify_lossless.py` 返回 2 → 定位丢失项 → 回退重压或修卡，循环到 PASS，不允许绕过。
- **每个错误都变成规则**：任务结束后必跑 `lesson add`，错误转为 `mistake` 教训 → 蒸馏规则。
- **每条规则都要过验证**：规则必须命中自己的来源教训才 `active`；`hit-test` 定期重放，失效自动降回 `candidate`。
- **下次任务先查规则**：开工前 `rule check "<本次上下文>"`，命中就照规则办，未命中（exit 1）继续。
- **规则不删只退**：任何失效走 `retire`/`rollback`，保留历史，可审计、可恢复。
