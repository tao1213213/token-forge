# 06 教训→规则闭环（lesson / rule）

把踩过的坑沉淀成一条可执行规则，相似错误能命中、无关问题不误命中。

## Sub-features

- `forge.py lesson add "<文本>" --kind mistake` → 存教训并蒸馏规则（命中自检→active / candidate）。
- `forge.py rule check "<错误文本>"` → 相似命中 rc 0 / 无关 rc 1。
- `forge.py rule list` / `status` / `rule retire|rollback --to N` → 生命周期管理。

## How to get to it (user POV)

用户在会话里说「记教训 / lesson」存一条，或「查规则 / rule check」验证；`python scripts/forge.py ...`。

## Driving it with CLI

```bash
cd C:\Qoder工作区\token-forge
env TOKEN_FORGE_HOME=<tmp> python scripts/forge.py lesson add "上传前必须校验文件 sha256 摘要" --kind mistake
rc=$?; echo "EXIT=$rc"
env TOKEN_FORGE_HOME=<tmp> python scripts/forge.py rule check "上传文件前要校验 sha256"
rc=$?; echo "EXIT=$rc"     # 相似 → 0 命中
env TOKEN_FORGE_HOME=<tmp> python scripts/forge.py rule check "今天天气怎么样"
rc=$?; echo "EXIT=$rc"     # 无关 → 1 不命中
env TOKEN_FORGE_HOME=<tmp> python scripts/forge.py status
```

稳定句柄：各命令退出码；`status` 输出含规则文本与 `rule_count`。

## 可观察终态

`lesson add` rc 0；相似 `rule check` rc 0（命中）；无关 rc 1（不命中）；`status` 里能看到该规则。

## Gotchas

- 相似命中/无关不命中两个方向都要测；只测命中会把“什么都命中”的坏规则当好规则。
- 规则 rollback 需要历史 rule 版本号；空 store 没版本别瞎试。
