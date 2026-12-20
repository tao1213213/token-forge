# Adversarial review 2 — token-forge (fresh reviewer, re-test after fixes)

Read-only on `C:/Qoder工作区/token-forge` except this file. All runs used temp `TOKEN_FORGE_HOME`:
`%TEMP%/tf-r2/{home,phome,phome2,phome3,fhome,fhome2}`; repo `store/` untouched, `evidence/` untouched.
Probe input (invented for this review, not derived from benchmarks): `%TEMP%/tf-r2/probe/new_dialogue.txt`
(99,978 chars / 2,755 lines): per-fact response lines + 40 noisy filler sentences (incidental digits/negations/
decisions), code/SQL/curl/pytest lines, `region: eu-west-2`, CJK-glued `2027-04-18`, decimals `2.5%`/`-3 度`/
`v2.4.1`, multi-line quotes `「…」`/`“…”`, CJK-numeral date `二〇二七年五月九日`, plain name `林岚`.
Trees compared: `scripts/` and `dist/token-forge-0.1.0.zip` are byte-identical (cmp, 12/12 files).

## Claims re-tested

1. `python scripts/run_acceptance.py --json` — **honest, reproduces**: rc=0, `ALL_PASS=True`, 8/8 PASS, `evidence/acceptance-latest.json` (20:06) matches my 20:07 re-run 1:1.
   A1 `index_chars=999`, `ratio_chars=100.1`, `ratio_tokens=218.09`, `input_chars=100001`, cards 2028, mandatory 173.
   A2 19/20 (miss `索引字数上限是多少？` → card `单卡字数上限 40 字`, still a real miss; threshold 19 hides it).
   A3 6/6 tamper variants exit 2 (baseline rc 0), all `is_fail_strict2=True`. A4 same doc_id `44aec4fffb1e`, counts equal.
   A5 add rc 0, similar hit rc 0, unrelated rc 1, status shows rule. A6 2552/2552 cards verbatim in pointer range.
   A7 heldout 999/100.11, verify rc 0, recall 20/20. A8 3/3 unrelated gated rc 1.
   Filler scrub is fixed: 230/230 non-fact lines in `dialogue_100k.txt` carry digits+negations, 227 carry decisions (previous review: 0).
   But see #1 below: the 8 checks all use the *same two* synthetic generators as `make_bench.py`, so A7 is not an un-tuned probe.
2. Independent probe → compress: rc 0, `index_chars=3917` (**ratio_chars 25.52, ratio_tokens 63.79**), `index_fits=false`,
   1181 cards, 775 mandatory. verify rc 0 (coverage 6841 tokens, 0 missing). Recall 20: **16/20** (threshold 19/18 → would FAIL A2/A7).
   Misses: (a) `节点池的下限是多少度` key `-3 度` → **no card** (L0-absent in cards; `find_signals("节点池的下限是 -3 度")` → empty);
   (b) `备案信息的日期` key `二〇二七年五月九日` → **no card** (CJK-numeral date not a `num`); (c) `负责人是谁` key `林岚` → found=True but
   **wrong card** `用户: 提一句：没有不得不停的理由…` (score 5.9999, margin 5.6e-05); (d) `回放脚本用的参数是什么` key `--retry-budget=4`
   → found=True but **wrong card** `决定下周把旧脚本下线` (score 8.62, margin 1.7e-04). Second generated draft (`draft3.txt`, 100k, facts mid-sentence):
   `index_chars=3261` (ratio 30.66), verify rc 0, recall **18/20** — same two facts (`二〇二七年五月九日`, `林岚`) have **zero cards** in L1.
   So on any 100k input with ~90 hard-signal lines per 1k the "≤1000 chars" bound **fails by 3–4×** — this is not a paper bound; it is
   arithmetic of the mandatory floor.
3. Tamper matrix (probe doc, baseline rc 0) — every case exits **2**: delete digit (rc 2: verbatim+tamper+missing_signal+coverage),
   flip negation `不要→务必` (rc 2), `不超过→超过` (rc 2), `禁止→允许` (rc 2), swap texts (rc 2), append fake fact `999888` (rc 2: `no invented numbers`),
   wrong pointer range +1 line (rc 2: verbatim), drop **mandatory** card + renumber (rc 2: coverage; drops the only `45 秒` card → 10 missing_signal, 20 coverage),
   drop `4096` card + renumber (rc 2), drop `不是不可以` card + renumber (rc 2).
   **Two holes remain**: (i) drop a **gist** card + renumber → **rc 0 PASS** (probe: `大约五成流量落在旧集群`; also A3's own
   `test_drop_gist_card_is_allowed` asserts rc 0 by design); (ii) drop a **`dec`/`todo`/`prop`** card (non-mandatory) + renumber → **rc 0 PASS**
   (probe: `拍板先按最小版本走`, seq 8 dropped → rc 0, sections `{}`). Both are legitimate losses the verifier does not see.
   Also T7 `4096→214` (214 exists elsewhere in L0) passes `no_invented_numbers` but is caught via verbatim — fine; change of proper noun `ColdVault→OldVault` rc 2 (verbatim only, no tamper label).
4. recall: unrelated queries — on benchmark doc `44aec4fffb1e`: `今天天气怎么样/编码规范是什么/deadbeef 不存在/降价策略最终选了啥/年会节目怎么排练` → **found=false rc 1** (gate works).
   But still false positives: `公司的停车场在哪里` → found=true `公司叫 Mercury Labs` (score 44.86, margin 41.86); `下季度团建去哪` → found=true
   card `第 4 季度要不要加人还没定` (score 6.36, margin 2.3e-04); `预算怎么分配` → found=true `预算 4200 元` (score 46.5).
   On probe doc: `仓库库存盘点流程` → found=true (card `密钥证书不要提交到主仓库…`, 46.36); `降价策略最终选了啥` → found=true (card `缓存淘汰策略 LRU`, 47.67);
   `基准测试用的是什么工具` → found=true (card `引用的原话是…`, 8.5); `回滚流程第一步做什么` → found=true (card `禁止直接改配置`, 46.25). **5/30** unrelated natural queries
   on the probe doc returned found=true. Root: a single shared rare bigram (`仓库`, `安排`, `降价`→`价策`… via rare-bigram bonus 40/df) clears the gate; no min-score/margin threshold.
   Paraphrase of a **dropped (no-card) fact**: `备案日期是哪一天` → rc 1 found=false (no card, no L0 fallback: fallback is exact substring only, and the paraphrase doesn't contain it);
   `负责人是谁`/`林岚` → rc 1 found=false. So a dropped fact is **unreachable by paraphrase** — the system silently returns "not found" for facts it never carded.
   `route` is still only emitted on the `l0_direct` path (card-routed hits have no `route` field) → card hit vs raw-scan hit indistinguishable.
5. forge: `lesson add "接口超时导致重试风暴, 上线前必须给单次调用设 800ms 超时预算"` → rule active, pattern `800|超时|重试`.
   Paraphrases: `发布前要给每次调用设 800ms 超时预算` rc 0 score 2; `上线前记得给单次调用加 800ms 超时上限` rc 0 score 2; `重试太多的时候先看超时` rc 0 score 2.
   Misses: `那个 800ms 是什么来着` rc 1; `800ms 下线了吗` rc 1; `今天天气很好适合出去散步` rc 1; `发布流程的审批人是谁` rc 1; `这个接口超时了怎么办` rc 1; `数据库连接池要不要重试` rc 1.
   Empty lesson `""` / `"   "` → rc 2 `{"ok": false, "error": "empty lesson text…"}`, empty `rule add` rc 2, empty `rule check` rc 2, `import missing.json` clean rc 2 JSON.
   BUT regression risk in matching: a pure-CJK lesson with no digits gets **one** generic bigram pattern and is `candidate`: `提交代码前必须先跑回归测试` →
   rule `当提交代码前时必须先跑回归测试`, pattern `测试`, state `candidate` → **all 5 probes miss rc 1** (`提交代码前要先跑回归测试` itself!). `数据库连接池超时设置过短会导致雪崩` →
   rule `遇到数据库连接池超时设置过短会时先核对再执行` (garbled), pattern `超时`, candidate → all miss. Only the sha256/800ms style (ASCII token + digit) becomes active.
   So the A5 "lesson loop" only demonstrates one hand-picked lesson type; the loop is non-functional for most real Chinese lessons.
6. L2 index — **semantic regression confirmed**. `index_prefix` now emits `"<seq>."` with the kind only in L1:
   - `dialogue_100k` L2: 182 rows, **173 are bare `<seq>.`** (84 of 999 chars carry any text; `120`, `周工`, `Harbor`, `SQLite` absent from L2).
   - `doc_long` L2: 416 rows, **416/416 bare `<seq>.`** — the 1,984-char index carries **0 CJK chars, 0 meaningful tokens**.
   - my probes: 775/775 rows bare (`3b8c03af8af2`), 632/632 bare (`9136b6f85f43`).
   - DB `index_rows.text` is `2.`, `3.`, `10.` … for every mandatory card; only `pointer` column links it to L1.
   Against `skills/token-forge/SKILL.md` (Step 3 "只装 L2 索引：一行一条 ≤40 字…需要细节时再查 recall"; "10 万字 → L2 索引约 1 千字")
   and `references/compression-rules.md` §6 ("L2 索引每行 ≤40 字，格式含 doc_id、pointer、摘要词") and §4 check ② ("只靠 L1+L2 能不能回答…"):
   **an agent that loads only L2 sees a column of `1.` `2.` `3.` with no doc_id, no pointer, no kind, no words**. It cannot know what any row is about;
   a human cannot tell which fact is which. This is a UX regression introduced by the compaction: the index is now pointers-without-pointer. L2 was the documented "daily load" artifact.
7. **Critical/major remaining**
   - [major] 1000-char bound is not robust: 3917 / 3261 chars on two fresh 100k dialogues (ratio 25.5× / 30.7×), `index_fits=false`,
     recall 16/20 / 18/20. The bound holds only because the two shipped benchmarks produce ~130–173 mandatory cards; realistic 100k dialogue with
     incidental numbers/negations (which finding H1 now demands) produces 630–775 mandatory cards. A1/A7 should be re-stated as workload-dependent, not as a property of the engine.
   - [major] Hard-format facts are silently dropped from L1: CJK-numeral dates (`二〇二七年五月九日`) and bare CJK names (`林岚`) produce
     `find_signals == []` → gist at best, 0 cards on both drafts → unreachable by recall (only exact-substring L0 fallback would find them, and the paraphrase doesn't).
     `-3 度` likewise (`_classified` rejects negative number glued to CJK). "关键信息一个不丢" is not true for these classes.
   - [major] Recall confidence gate has no score/margin threshold: 5/30 unrelated natural queries return found=true with high scores/margins;
     a found card is not evidence that the card answers the question; `exact=true` still only means verbatim-in-L0.
   - [major] lesson loop: most Chinese lessons (no ASCII+digit token) become `candidate` with a single generic bigram; paraphrases miss; rule text garbled (`遇到…会时先核对再执行`).
   - [major] verify_lossless cannot see loss of non-mandatory cards (gist / dec / todo / prop): drop + renumber → exit 0. A3 tests only mandatory cards.
   - [minor] `index_rows` / `index.jsonl` carry no semantic text; L2 "≤1000 chars" is bought by removing all information from L2.
   - [minor] A2 deliberately accepts 19/20 and A7 18/20 — the accepted misses are real retrieval failures; thresholds hide the class.
   - [minor] skill/reference drift: SKILL.md Step 3 says L2 rows are `≤40 字` with摘要词 and the recall JSON is `{found, card, pointer, l0_excerpt, exact}` (no `route`);
     compression-rules §6 says L2 rows contain doc_id/pointer/摘要词; actual L2 rows contain neither; actual recall JSON adds `score/margin/slice_sha256/card_sha256/l0_sha256` on hit only.
   - [minor] `run_acceptance.py` with `TOKEN_FORGE_HOME` set writes the store into that directory (good) but its output embeds that absolute path; `evidence/acceptance-latest.json` shows
     `temp\tf-accept-k2oq80p9` from the author's run (machine-specific absolute path in committed evidence).
   - [minor] `forge.py` `rule check "这个接口超时了怎么办"` → rc 1 even though 超时 is the lesson's only topic word: pattern `800|超时|重试`, one term `超时` with topic overlap `超时` should be a 'topic' hit; the text has `超时` and the rule text has `超时`, but `match_level` got `none` because pattern term `超时` matched and topic_terms(text)=[这个, 个接, 接口, 口超, 超时, 时了, 了怎, 怎么, 么办] ∩ topic_terms(rule) — the rule text `必须给单次调用设 800ms 超时预算` contains 超时. Verified: rc 1 → topic path not firing for ASCII-pattern terms. (Check `match_level` doc vs behaviour.)

## Evidence

- `run_acceptance.py --json` (my temp home): `%TEMP%/tf-r2/acc.out` — rc 0, ALL_PASS True, 8/8 PASS.
- Probe compress/verify/recall: `%TEMP%/tf-r2/probe/{new_dialogue.txt,c.json,docid.txt,c3.json,docid3.txt,facts.json,draft3_facts.json}`.
- L2 rows: `%TEMP%/tf-r2/phome/store/L2/{44aec4fffb1e,a3a249437877}.jsonl`, `phome3/.../9136b6f85f43.jsonl`.
- Tamper matrix: probe `3b8c03af8af2`, baseline rc 0; results in transcript above.

## Verdict
**FAIL for the publishing claim as written.** The acceptance harness itself is honest and now reproducible (A1–A8 PASS, evidence matches, filler scrub fixed, dist zip == tree),
and verify_lossless now catches the mandatory-card drop+renumber that was the prior review's headline hole. But on an independent un-tuned 100k Chinese dialogue the engine produces a 3,261–3,917-char index (not ≤1000; ratio 25–31×, not ≥100), verify passes, recall is 16–18/20 (below the 19/20 A2 bar), two hard facts are silently uncarded, L2 is 100% (doc_long: 416/416 rows) bare `"<seq>."` — the documented "load only L2" workflow now yields an unreadable pointer column — and non-mandatory cards (gist / dec / todo / prop) can be deleted with verify exit 0. `recall` still answers 5/30 unrelated natural queries with `found=true`, and the lesson loop only works for digit+ASCII lessons. These are not cosmetic: they hit the core promises ("10万字→1千字", "关键信息一个不丢", "校验器有牙", "只装 L2 索引"). Recommend holding publication until the 1000-char bound is stated per workload, L2 rows keep a semantic field (kind + head or pointer), non-mandatory card drops fail verify, and recall has a score/margin threshold; re-run A1–A8 with a third, reviewer-authored benchmark in the harness.
