---
description: 把一次错误/教训/成功记成规则；或检查当前上下文是否命中已有规则
argument-hint: ["add <一句话>" | "check <文本>"]
---
> 说明：本机 Qoder 不把 `commands/*.md` 扫描成斜杠命令；真正入口是技能 `/token-forge:token-forge` + 动作词。本文件仅作动作规格参考。

# /token-forge:lesson

两种用法，按第一个词区分：

## 用法

```
/token-forge:lesson add "<教训/错误/成功的一句话>" [--kind mistake|lesson|success]
/token-forge:lesson check "<当前任务上下文或待检查的文本>"
```

## 执行步骤

**add**（任务结束或刚踩坑时）：
1. 运行：`python <plugin>/scripts/forge.py lesson add "<一句话>" --kind mistake`
2. 规则会自动蒸馏并自检；返回的 `rule` / `state`（active|candidate）告诉你是已生效还是仅候选。
3. 输出行文一句话：记下的是什么、规则版本号。

**check**（开工前 / 照规则办事）：
1. 运行：`python <plugin>/scripts/forge.py rule check "<文本>"`
2. `exit 0` = 命中，输出命中的规则 → 照规则办，并在回复里说明“按规则 N 执行”。
3. `exit 1` = 没命中，正常干活。

## 其他子命令

- `python <plugin>/scripts/forge.py rule list [--state active]`
- `python <plugin>/scripts/forge.py rule retire <id>`
- `python <plugin>/scripts/forge.py rule rollback --to <version>`
- `python <plugin>/scripts/forge.py status`
