# 03 无损校验（verify_lossless）

确定性校验器：压缩卡逐条核对是否与 L0 原文逐字一致、指针是否有效；不签字不许继续。

## Sub-features

- 结构/指针/逐字/覆盖/无捏造数字等检查项全 true。
- rc 0 = 过；rc 2 = 挂（FAIL 必须回退重压）。
- 负控：篡改 L1（删数字/翻否定/换文本/塞假事实/错指针/删卡重编号）必须 FAIL。

## How to get to it (user POV)

用户在会话里说「校验 <doc_id> / verify」，或 `python scripts/verify_lossless.py <doc_id>`。

## Driving it with CLI

```bash
cd C:\Qoder工作区\token-forge
env TOKEN_FORGE_HOME=<tmp> python scripts/verify_lossless.py <doc_id>
rc=$?; echo "EXIT=$rc"
```

稳定句柄：`[PASS]` 行 + `checks={...}` 各为 true；退出码 0。

## 可观察终态

rc 0；输出 `[PASS] doc=<id> checks={...}` 且 `L0 共 N 行 ... 缺失 0 个`。

## Gotchas

- 负控样本必须真的报 FAIL；若篡改后仍 PASS 说明校验器有洞（真 bug，不是测试问题）。
- 校验对象是 L1 卡 vs L0 原文，不是重新压缩。
