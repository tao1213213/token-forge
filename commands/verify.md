---
description: 校验压缩卡与 L0 原文是否字节级一致（exit 0 过 / 2 挂）
argument-hint: <doc_id>
---
> 说明：本机 Qoder 不把 `commands/*.md` 扫描成斜杠命令；真正入口是技能 `/token-forge:token-forge` + 动作词。本文件仅作动作规格参考。

# /token-forge:verify

对已在 token-forge 里的文档运行确定性校验：卡片是否逐字来自 L0、指针是否可解析、必留信号是否齐全、覆盖是否完整、是否有凭空数字。

## 用法

```
/token-forge:verify <doc_id>
```

## 执行步骤

1. 运行：
   ```bash
   python <plugin>/scripts/verify_lossless.py <doc_id>
   ```
2. 退出码：`0` = PASS，`2` = FAIL。
3. 读输出里的 `mismatches` / `checks`，把 FAIL 的项逐条告诉用户（中文标签：结构/指针/逐字/信号/覆盖/凭空数字）。
4. **FAIL 时不许继续用这份压缩结果**：回退重压 `compress.py`，或修卡后重验；不要绕过校验器。
