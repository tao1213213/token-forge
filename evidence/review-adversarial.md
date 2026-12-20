# Adversarial review — token-forge (reviewer: adversarial)

Read-only review of `C:/Qoder工作区/token-forge`. All runs used temp `TOKEN_FORGE_HOME` under
`%TEMP%/tf-review-27900/{a,adv,probe2,tamper,forge,sens,dep,mini}`. (One accidental write to default `~/.qoder-cn/data/token-forge`
from an unset env var was removed; repo store untouched.) `scripts/recall.py` was modified by another process twice during review
(19:29, 19:31; 7.6 KB → 12.9 KB) and `evidence/acceptance-latest.json` re-written by it at 19:32.

## Claim under test
100k Chinese dialogue → ≤1000-char index; key facts byte-exact recoverable via pointers; verify_lossless has teeth; compress idempotent; rule loop works; harness doesn't cheat.

## Findings

1. **[critical] The benchmark is tuned to the compressor: filler is scrubbed of every signal the compressor keys on.**
   `make_bench.py:175-177` says: "Filler / noise lines are deliberately free of hard signals (no digits, no negation chars
   不/没/禁/勿/别/无/非, no decisions/TODOs) so the ONLY hard signals in the dialogue are the concrete facts defined in FACTS."
   Measured on `benchmarks/dialogue_100k.txt`: 250 lines, 67 fact turns + 183 filler turns. Lines >67 contain **0 digits and 0
   negation characters**; all 65 signal-bearing lines are ≤67. Filler is 20 fixed sentences recycled verbatim (avg ~170 chars each,
   repeated 5–10×), e.g. line 68 = `好的，我先搭基础框架。`×3 …
   Consequence: the compressor only has to survive a text where every filler sentence is, by construction, signal-free. That is
   **gaming, not benchmark realism** — real Chinese dialogue is full of negations ("不太行", "没法确认"), numbers ("两三天"), and
   decisions inside filler. The 100.11× ratio is a property of a synthetic text shaped to the rule set.
   Evidence: `python -c "…re.findall(r'\d+', rest)"` → `digits in lines>67: [] ; neg chars in lines>67: []`.
   Fix: scrub-free filler (random sentences *with* incidental numbers/negations/decisions that are NOT in FACTS), and require the
   same index bound on a held-out un-tuned 100k dialogue (see finding 2).

2. **[major] `index_chars <= 1000` is not robust: on an un-tuned 100k dialogue the index still fits, but verify_lossless FAILS on the compressor's own output.**
   Independent input `%TEMP%/tf-review-27900/adv/new_dialogue.txt` (100,053 chars, 2,022 lines) invented for this review:
   Chinese numerals (`三次`, `二〇二六年十二月二十日`, `每秒二十次`), nested negations (`不是不可以`, `不得不`, `并非…无需`),
   numbers in code/SQL/commands (`--maxfail=3`, `LIMIT 50`, `export TOKEN_TTL=3600`, `1048576`), decimals/negatives (`2.5%`,
   `-5`, `12.5 : 1`, `v1.2.3`), mixed proper names (`API Gateway v2`, `GPT-4o`, `PostgreSQL-16.4`), repeated facts, multi-line
   quotes, JSON-literal lines (`region: ap-east-1`). Result: `compress.py` rc=0, `index_chars=999`, `ratio_chars=100.15`,
   72 cards — ≤1000 held — but `verify_lossless.py 30f488481250` → `[FAIL] rc=2 … 卡片 #57 文本不是 L0 L62-L62 的逐字子串:
   'region ap-east-1'`. Minimal 2-line repro `助手: 对齐一下：region: ap-east-1` → gist `region ap-east-1` (colon dropped;
   `SPEAKER_RE` at `compressor_core.py:191` consumes the second `对齐一下：` after `助手`), verify rc=2. So compress can emit a
   card its own verifier rejects (false FAIL). Fix: strip only one speaker prefix per line (never when the rest starts with an
   ASCII key + `:`); keep gists strictly verbatim; add an adversarial compress→verify round-trip test.

3. **[major] `verify_lossless` catches most realistic tamper cases, but the classes that slip are the ones that matter.**
   Tamper matrix on dialogue `47ff78eda129` (exit 0=PASS, 2=FAIL) — 13 tamper cases run, 11 caught, 2 slip (plus gist-drop): baseline
   PASS; delete a digit (#14 200GB→20GB) FAIL;
   flip negation (#20 不要→务必) FAIL; flip negation (#24 不超过→超过) FAIL; drop card #14 FAIL (only "seq 不连续", no
   missing-fact label); drop card #20 FAIL (same); swap two card texts FAIL; append fake fact `999` to #89 FAIL
   (`卡片中出现 L0 原文没有的数字: '999'`); pointer→wrong lines FAIL; `不超过`→`不小于` FAIL (verbatim only, no tamper label);
   **drop card #14 AND renumber seqs → PASS(0)**; **drop card #20 AND renumber seqs → PASS(0)**; dropping a gist → PASS(0).
   The `drop+renumber` hole is the big one: §3 "every required token in a card" is bypassed because the mandatory card is gone
   from L1 and the signals check only compares `all_cards_text` vs L0 — a whole card's tokens (e.g. `200`) vanish with rc=0.
   Card drops are only ever detected as a structure error (seq gap); renumbering hides the loss. Also `_verify_is_fail` treats
   non-2 exits as fail only if the word "fail" appears — brittle.
   Fix: check mandatory *sentence coverage* per card pointer range, independent of seq contiguity; add a drop+renumber test;
   make signals/tamper sections non-dependent on verbatim failures.

4. **[major] `recall.py` hallucinates a card on unrelated queries instead of saying "not found"; `exact=true` on wrong cards.**
   Current recall.py (19:31 build) on `47ff78eda129`: `编码规范是什么` → `found=true, score 2.99, margin 5e-06, card=决定改用 SQLite
   存索引`; `今天天气怎么样` → same card; `谁负责这次上线` → `上线日期定在 2026-12-20` (not 负责人是周工); `内存上限 16GB` →
   `PostgreSQL 16`; `接口限流阈值设为每秒二十次` → `决定把限流放到网关层`; `备份策略是什么` → `不要删除备份`. Only queries with
   a literal number absent from the doc (`预算 4201 元`, `9999 元`, `deadbeef`, empty) return `found=false` (rc=1) — good — but
   any prose question returns a low-score card with `exact=true` ("exact" only means the card is verbatim in L0, not that it
   answers). On the adversarial doc `二期什么时候启动` → `评审定在二〇二六年十一月八日` card (margin 3e-05), because
   `二期在2027-03-01启动` was **dropped from L1** (`find_signals` is empty: `2027-03-01` is glued to CJK `在…启动` and
   `_classified` rejects it); `净亏损多少` → the same 评审 card. So (a) no confidence threshold; (b) a date fact glued to CJK is
   silently dropped and unreachable by recall except the L0 substring fallback; (c) `exact=true` for a card not containing the
   query. Fix: add a min score/margin gate (phrase hit or ≥2 term hits), accept CJK-glued dates in `find_signals`, expose
   `route: card|l0_direct` on both paths.

5. **[major] `recall.py` was concurrently edited and the current tree FAILS acceptance A2 (18/20).**
   The claim's evidence (`evidence/acceptance-latest.json` 19:24, 19:22, 19:19) shows 19/20; the same harness re-run at 19:29 and
   19:31 with the current `recall.py` (12,868 B) prints `A2 recall FAIL 18/20`, `ALL_PASS = False` (misses: `决定改用 SQLite 存索引`
   → `决定采用分片存储` card; `索引上限 1000 字` → `单卡字数上限 40 字` card), while `python -m unittest discover -s tests` is 40/40 OK.
   So the unit suite does not cover the acceptance recall check, and the repo's `acceptance-latest.json` is now a FAIL. Evidence
   files were also written into the repo at 19:31 by the other process (`acceptance-20261220-193134/36.json`, `acceptance-rerun.log`).
   Fix: freeze the tree before publishing evidence; add the A2 recall case to `tests/test_compress.py`; don't report 19/20 unless
   the current `scripts/` reproduces it.

6. **[major] `run_acceptance.py` ignores a caller-supplied `TOKEN_FORGE_HOME` and writes evidence into the repo.**
   `main()` (line 600) always `tempfile.mkdtemp(prefix="tf-accept-")`; my `TOKEN_FORGE_HOME=$TEMP/tf-review-main-1992
   python scripts/run_acceptance.py --json --keep-home` left my home **empty** and put the store in a different temp dir, while
   `evidence/acceptance-latest.json` and `acceptance-*.json` were written inside the repo (file mtimes changed; `--keep-home` kept a
   directory that was not the one I passed). The task requirement "fresh temp TOKEN_FORGE_HOME" is not honoured by the harness; the
   evidence path in the JSON (`token_forge_home`) points at a deleted temp dir, so the evidence cannot be re-inspected.
   Fix: honour `os.environ.get("TOKEN_FORGE_HOME")` when set (or add `--home`), make evidence output opt-in or `--out`-able.

7. **[major] `compress` determinism is file-level OK, but the global `L2/index.jsonl` is not deterministic and embeds absolute paths.**
   Two fresh homes, same input: `L0/47ff78eda129.txt`, `L1/47ff78eda129.json`, `L2/47ff78eda129.jsonl` all **byte-identical**
   (sha256 prefix equal); `L2/index.jsonl` **DIFF** (`0922f414028a…` vs `716d38731e65…`) because each line stores the absolute
   `path` (`"C:\\Users\\…\\store\\L2\\…"`). Summary JSON differs only in `l0_path/l1_path/l2_path` (which also embed the temp home;
   the acceptance evidence therefore contains machine-specific absolute paths).
   Also `compress.py --no-tokens` with empty input emits `"ratio_chars": Infinity` / `"ratio_tokens": Infinity` — invalid JSON
   per RFC 8259 (Python accepts it, JS `JSON.parse` and strict parsers reject). CRLF input normalizes correctly (same doc_id
   `9a701091c6c4`, same index/cards). Empty/1-char/whitespace inputs: rc=0, 0 cards, 0 index — **does not crash** (good), but
   `ratio_chars=inf`.
   Fix: store relative paths in `index.jsonl`; emit `null` instead of `Infinity`.

8. **[major] `forge.py` rule loop is a single-token substring test; "similar paraphrase → hit, unrelated → miss" is a coin flip.**
   `lesson add "上传前必须校验文件 sha256 摘要"` → rule `当上传前时必须校验文件 sha256 摘要`, **pattern = `sha256`** (only the
   one ASCII token with digits; all CJK bigrams are non-distinctive). Therefore:
   `发布前要校验 sha256 摘要` → hit (OK); `那个 sha256 是什么来着` → **hit** (false positive); `我记得打印一份 sha256 给我看`
   → **hit** (false positive); `上传前要校验 md5 摘要` → miss (should be "similar" but isn't); `备份前必须检查磁盘空间` → miss;
   `Redis 缓存过期后必须刷新` → miss. The A5 "unrelated" miss is trivial because the unrelated sentence has no ASCII tokens at all.
   Also: a lesson that is empty `""` **inserts a rule** `遇到时先核对再执行` with `pattern ""` state candidate (rc=0);
   `rule check ""` → miss rc=1; `import` missing file raises an **uncaught `FileNotFoundError` traceback** with rc=0 shown by the
   shell (Python exits 1 but the `echo rc` after a pipe hides it); `forge.py rollback --to 0` is not a valid command
   (`invalid choice: 'rollback'` — only `rule rollback --to N` exists; README says `forge.py rollback --to` which is wrong);
   `rule retire 9999` → clean `{"ok": false}` rc=1.
   Fix: require ≥2 distinct hits or a length-weighted overlap; reject empty lessons/patterns; catch file errors; fix README command.

9. **[minor] A3's tamper targets & verify labels are weaker than they look.**
   Evidence variant `negation_removed` logs `changes.seq=20` (《不要删除备份》) but `stdout_head` quotes the first mismatch —
   card #14 (`磁盘配额 …`), because `stdout_head` is the first 300 chars. A3 only flips the first digit run and removes the
   first negation-regex match (`不要|禁止|…`); it never tests drop/swap/append (the classes that matter). The `tamper`
   hint (reg_nums/reg_negs) is computed only when verbatim fails. Fix: run the full tamper matrix incl. drop+renumber; assert
   the specific mismatch section, not just rc.
10. **[minor] L2 rows are mostly opaque tokens/truncated heads — a human reading the 1000-char index cannot tell what facts exist.**
    62 rows: 30 pure tokens (`#14 num 200`, `#29 num 3`, `#35 num 120`), 30 end in `…` (`#1 prop 用户: 补充一下：…`), only 2 have a
    readable head. `row_text` (compressor_core.py:699) prefers "unique tokens" over the verbatim head, so the index loses each
    fact's subject. Also `dropped_count=6857` counts ptr segments, not dropped facts. Fix: prefer the verbatim head for
    mandatory cards; report dropped cards vs segments honestly.
11. **[minor] A6 "L0 exactness" only checks one card per doc and the first 24 chars of its text.**
    `check_a6` picks the first pointer-bearing card, queries `text[:24]` (dialogue: `用户: 补充一下：代码助手统一换成 Codex，`)
    and gets a 433-char L0 line; `_pointer_byte_exact` accepts `excerpt.strip() in span`. One sample per doc cannot prove
    "byte-exact recovery" for 89 cards — a smoke test, not a proof. Fix: loop all pointer cards and assert `card.text in
    L0[pointer_range]` (modulo gist/ptr).
12. **[info] Idempotency holds:** A4 PASS (same doc_id `47ff78eda129`, same DB counts); two fresh homes give identical
    L0/L1/L2 per-doc files; `lesson add` duplicate returns the same lesson id and no new rule.
13. **[info] recall on dropped/filler facts:** the L0-direct fallback (`recall.py:211-219`) returns `found=true, exact=true,
    route=l0_direct` for a substring present in L0 but in no card (`先跑通核心流程`, 115 lines). Honest for exact substrings,
    but `route` exists only on the fallback path, so card-routed and raw-scan hits are indistinguishable in JSON; a paraphrase of
    a dropped fact misroutes (finding 4) or returns not-found.
14. **[info] A2's accepted miss** (`索引上限 1000 字`) is a real retrieval failure: `索引字数上限是多少？` scores
    `单卡字数上限 40 字` (25.99, margin 6.0) above `索引上限 1000 字`; single-char CJK terms (`索`,`引`…) and `字数上限`
    overlap the wrong card. The 19/20 threshold hides this class.

## Verdict
**The claim does not stand as written.** Parts are true and verified: compress is deterministic per-doc and idempotent; empty/
1-char/CRLF inputs do not crash; the L0/L1/L2 three-tier store exists; verify_lossless catches 11/13 of the realistic tamper cases;
recall returns byte-exact L0 slices for cards it picks. But:
- The ≤1000-char result is demonstrated on a benchmark whose filler was scrubbed of every signal the compressor looks for
  (`make_bench.py:175-177`), so it is not representative of real dialogue.
- On an independent 100k adversarial dialogue the ≤1000 bound still held (999) **but `verify_lossless` FAILED on the compressor's
  own output** (`region: ap-east-1` → gist `region ap-east-1`), and a date fact glued to CJK (`二期在2027-03-01启动`) was
  silently dropped from L1.
- `verify_lossless` passes an entire mandatory card dropped and seqs renumbered (PASS, rc=0).
- `recall` returns `found=true` with wrong cards on unrelated questions (margin 5e-06) and the current tree's acceptance is
  **A2 FAIL 18/20, ALL_PASS=False**.
- `forge.py`'s "similar hit" is a single-token `sha256` substring match (false positives for any `sha256` mention; misses
  "上传前要校验 md5 摘要").
- The harness ignores the caller's `TOKEN_FORGE_HOME` and writes evidence into the repo.

## Top 5 fixes (in order)
1. Rebuild the benchmark without scrubbing filler of signals, and add a held-out un-tuned 100k dialogue to A1; freeze the tree
   before recording evidence (finding 1, 5).
2. Fix `SPEAKER_RE`/gist so compressor output always satisfies verify_lossless (minimal repro: `助手: 对齐一下：region: ap-east-1`);
   make `find_signals` recognise dates glued to CJK (finding 2, 4).
3. Close the verify_lossless drop+renumber hole: verify must check mandatory *sentence coverage* per card pointer, independent of
   seq contiguity; extend A3's tamper matrix (finding 3, 9).
4. Add a confidence gate to `recall` (score/margin threshold + `route` field, `found=false` when only a low-score card matches)
   and fail-fast tests for the 20 acceptance facts in `tests/` (finding 4, 5).
5. Make `forge.py` matching require ≥2 distinct terms (or reject single-token patterns), reject empty lessons, and fix the
   harness/env/evidence-path leaks (honour `TOKEN_FORGE_HOME`, relative `index.jsonl` paths, `null` instead of `Infinity`)
   (finding 6, 7, 8).
