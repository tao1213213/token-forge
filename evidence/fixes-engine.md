# Engine fixes report — F1..F6 (engine owner)

Scope: `scripts/compressor_core.py`, `scripts/compress.py`, `scripts/verify_lossless.py`, `scripts/forge_common.py`,
`scripts/forge.py`, `tests/test_compress.py`, `tests/test_forge.py`. `scripts/recall.py`, `skills/`, `README.md`,
`.qoder-plugin/` untouched.

**IMPORTANT — concurrent change to the ground truth during this task.** At 19:38:26 another worker regenerated
`benchmarks/*` (`make_bench.py`, `dialogue_100k.txt`, `heldout_100k.txt`, `doc_long.txt`, `table.csv`, `*_facts.json`;
filler no longer scrubbed of incidental numbers/negations/decisions/TODOs) and at 19:39:23 rewrote
`scripts/run_acceptance.py` to A1..A8 (new checks A7 held-out, A8 confidence gate, A3 tamper matrix incl.
`swap_texts` / `drop_and_renumber`). Those files are not mine. The engine numbers below are measured against that
new benchmark; A1/A7 (index <= 1000) now FAIL for a reason outside this task (see "A1/A7" section).

Commands run (after all changes):

```
python -m unittest discover -s tests -v > evidence/fixes-engine-tests.log   # Ran 62 tests, 1 failure (A1 bound test), EXIT=1
python scripts/run_acceptance.py --json > evidence/fixes-engine-acceptance.json   # RC=1, ALL_PASS = False
  A1 FAIL  index_chars=1744 (need <=1000), ratio_chars=57.34, cards=2028, mandatory=173
  A2 PASS  19/20
  A3 PASS  baseline_verify=PASS; delete_digit/flip_negation/swap_texts/append_fake_fact/wrong_pointer/drop_and_renumber all FAIL(expected)
  A4 PASS  doc_id 44aec4fffb1e x2
  A5 PASS  lesson_add_rc=0, similar_hit_rc=0, unrelated_rc=1, rule='当上传前时必须校验文件 sha256 摘要'
  A6 PASS  dialogue 2028/2028, doc_long 484/484, table 50/50 (total 2562/2562)
  A7 FAIL  heldout index_chars=1263 (need <=1000), ratio_chars=79.18, verify_rc=0, recall=20/20
  A8 PASS  all 3 unrelated queries -> found=False, rc=1
```

Baseline (before any change, old scrubbed benchmark, old 6-check harness):
`evidence/baseline-tests.log` (40 tests OK, EXIT=0), `evidence/baseline-acceptance.json` (ALL_PASS True,
index 999 / ratio 100.11, A2 19/20, A3 PASS, A4 89 cards, A5 PASS, A6 PASS).

Before-state of the new regression tests (against old code, old benchmark): `evidence/new-tests-before.log`
(14 tests: 10 failures + 3 errors, EXIT=1) — every F1..F4 regression failed before its fix.

---

## F1 (critical) verify_lossless detected a dropped mandatory card only via the seq gap

Fix: `scripts/verify_lossless.py`
- `_extract_token_spans` (:47) returns `(line_no, kind, token, char_pos)` so a token like `2` is located at its own
  match (not the first textual occurrence inside `v2`); `_extract_tokens` (:70) kept as a 3-tuple wrapper.
- Doc-level coverage section `coverage` (:188-254): for every mandatory signal occurrence in L0 (located by the
  compressor's own `SIGNAL_PATTERNS` via `_extract_token_spans`), require a card whose pointer range covers that L0
  line AND whose text contains the token (`_covered_at_line`, :204). Independent of seq contiguity;
  label `[kind] L<n> 'tok' 所在行 L<n> 没有卡片覆盖该 token`, section label `必检 token 无卡片覆盖` (:288).
  Dedupe-aware: the compressor intentionally keeps one card per repeated sentence, so a repeat occurrence is
  covered only by an **exact twin** card (card text == sentence, modulo trailing punct) or by a card that starts
  with the sentence and is verbatim on the same duplicate line (same-line sentence absorption, doc_long). A variant
  with a different speaker prefix ("用户: 第 4 季度…") or a tiny substring card ("产品") does NOT count.
- Also added kind/text consistency (`tamper`, :152): a card's `kind` must agree with `find_signals(text).primary`
  (when unambiguous). This closes `swap_texts` for two cards on the same L0 line (both texts stay verbatim in the
  line; only kind and text disagree). Tested: 0 mismatches on pristine compressed output of all 4 benchmarks.
- `stats.required_tokens_uncovered`, `checks.coverage` added to JSON; `format_report` label added.

Tests (`tests/test_compress.py`, class `TestRegressionF1`):
- `test_drop_mandatory_card_and_renumber_still_fails` (:282) — 100k dialogue, drop the `200GB` card, renumber seqs
  1..N. Before: `rc=0` PASS (reproduced: PASS with structure=True). After: `rc=2`, `coverage` contains `'200'`
  (the '200' token is also a substring of `4200`, so the old all-cards check cannot see it either).
- `test_drop_mandatory_card_shared_token_still_fails` (:305) — 2-line doc, drop the `neg` card after renumbering.
  Before: PASS. After: rc=2, coverage `'禁止'`.
- `test_drop_gist_card_is_allowed` (:325) — drop a gist card (not mandatory) → still PASS (documented: gist is not
  mandatory; dropping it leaves every required signal covered).
- `test_realign_to_renumbered_logical_line_is_caught_as_line_drift` (:342) — pointer re-pointed to wrong line → FAIL.
- A3 `drop_and_renumber` (harness drops the first digit card `第 4 季度要不要加人还没定` and renumbers): FAIL(expected)
  after the exact-twin rule (before the exact-twin tightening it was NOT-DETECTED, 347 coverage items now).

Before/after exit codes: `verify_lossless` on the tampered L1: before `0` (PASS), after `2` (FAIL).

## F2 (critical) compressor could emit a card its own verifier rejects

Reproduced: `助手: 对齐一下：region: ap-east-1` → gist `region ap-east-1` (second prefix stripped, colon dropped) →
verify rc=2 `非逐字子串`.

Fix: `scripts/compressor_core.py`
- `_gist_text` (:415): candidate slices are runs of whole clauses cut at punctuation/whitespace, taken as
  `text[start:end]` from the source (the old code joined ASCII clauses with a synthetic space, which is what produced
  `region ap-east-1`). Every candidate is checked with `_is_verbatim` (:456) and the result is a verbatim slice.
- `_speaker_match` / `line_body` (:232, :242): strip exactly ONE speaker prefix per line; never strip when the rest
  is an ASCII `key: value` fragment (`_KV_RE`), never strip `http/https/ftp/file`.
- `_finalize_group` (:581): last line of defence — a non-mandatory card whose text is not verbatim in its source L0
  line is dropped (text="") instead of being stored; a mandatory one must never reach there.
- `split_sentences` (:279-282): a URL (`_URL_SPAN_RE`) is never split at its `?` / `:` / `;` (the adversarial URL
  `https://example.com/docs?x=1&y=2` was split mid-URL, so no card could carry it). (`&&` in a command too.)
- Also the `prop`-kind card whose text was verbatim but the old `has_speaker` path … unchanged; the above fixes the
  class of "compress emits, verify rejects".

Tests (`TestRegressionF2`):
- `test_speaker_prefix_colon_gist_is_verbatim` (:360) — minimal repro compresses → verify rc=0; plus
  `助手: 对齐一下：region: 2 副本` yields a verbatim card that still contains `region:`. Before: FAIL (rc=2).
- `test_compress_then_verify_fixpoint_on_adversarial_corpus` (:382) — the 20-line adversarial corpus
  (`ADVERSARIAL_LINES`: CJK-glued dates, JSON literal lines, nested negations, numbers in code/SQL/commands,
  decimals, quotes with nested 「」, URLs, Windows paths, multi-line variants) compressed then verify rc=0; every
  card verbatim in its pointer region. Before: FAIL (gist `region ap-east-1` + lost URL `https://…?x=1&y=2`).
  After: rc=0.

## F2b find_signals missed dates glued to CJK

Fix: `scripts/compressor_core.py` :39-42, :66, :72-90 — `DATE_RE = (?<!\d)\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)` is
OR-ed ahead of the bare-digit branch in `SIGNAL_PATTERNS["num"]` and `NUMBER_RE`, and `_classified` accepts a date
unconditionally (CJK neighbours are not "glued"; `_alnum_glued` documents that ASCII-letter/underscore neighbours
still disqualify unit quantities). Date appears in `numbers_in` / `cc_tokens` (index rows keep it).

Test: `test_cjk_glued_date_is_a_signal_and_gets_a_mandatory_card` (:395) — `find_signals("二期在2027-03-01启动")`
has_number True, `2027-03-01` in matches; `评审会在2027-03-01召开` compress gives a `num` card containing the date;
verifier's `_extract_tokens` finds `['2027-03-01']`; verify rc=0, `checks["coverage"]` True.
Before: `Signals(kinds=[], matches=[], has_number=False)` → FAIL.

## F3 (major) determinism / strict JSON

Fix: `scripts/compressor_core.py`
- `compress_text` (:1025): global index row stores `"path": f"L2/{doc_id}.jsonl"` (relative to the store dir, not
  the absolute home path) → two fresh homes produce byte-identical `L2/index.jsonl`.
- `ratio_chars` / `ratio_tokens` (:1031-1033): `None` when index empty / tokens zero instead of `float("inf")`
  (which serialised as the invalid JSON `Infinity`). `CompressResult.as_dict` (:880) rounds only non-None.
  `compress.py --no-tokens` still sets `ratio_tokens = None`.

Tests (`TestRegressionF3`):
- `test_index_jsonl_relative_and_identical_across_homes` (:417) — two fresh homes, same input → same sha256 of
  `L2/index.jsonl`, `path` matches `^L2/[0-9a-f]{12}\.jsonl$`, not absolute, resolves under each home.
  Before: FAIL (different sha256; absolute path). After: PASS.
- `test_empty_input_summary_is_strict_json` (:444) — `compress.py --text "" --json --no-tokens`, strict
  `json.loads(..., parse_constant=reject)` accepts, `ratio_chars is None`, `ratio_tokens is None`.
  Before: ERROR `ValueError: non-standard JSON constant: Infinity`. After: PASS.

## F4 (major) forge rule loop

Fix: `scripts/forge.py`
- `topic_terms` (:241): CJK bigrams (not stopwords) of a rule text — ASCII tokens excluded so a shared `sha256`
  cannot make the topic overlap trivially true.
- `match_level(pattern, text, topic)` (:256) → `'terms'` (>=2 distinct matched terms), `'topic'` (exactly 1 matched
  term AND text shares a topic bigram with the rule), `'none'`. `match_ok` (:277) = level != 'none'.
  Wired through `_rule_state` (:382-385, topic = rule + source lesson), `_best_match` (:420, topic from the rule
  text), `hit_test` (:555).
  A5 case: lesson `上传前必须校验文件 sha256 摘要` → rule `当上传前时必须校验文件 sha256 摘要`, pattern `sha256`;
  `rule check "发布前要校验 sha256 摘要"` → topic (`sha256` + `校验`/`摘要`) → exit 0;
  `rule check "今天天气不错"` → none → exit 1; `rule check "那个 sha256 是什么来着"` → none → exit 1
  (was exit 0 before); `rule check "我记得打印一份 sha256 给我看"` → none → exit 1.
- Empty input: `add_lesson` (:442) returns `{"ok": false, "error": ...}` without inserting; `add_rule` (:497) same;
  CLI `lesson add ""` / `rule add "  "` / `rule check ""` → rc=2, message, NO row (`lessons` 0, `rules` 0).
- `import`: missing file / unreadable / invalid JSON / wrong shape → `{"ok": false, "error": ...}`, rc=2, no
  traceback (was an uncaught `FileNotFoundError`).
- F5: `forge.py --help` / `rule rollback --help` now spell out the correct invocation.
  **Correct invocation: `python scripts/forge.py rule rollback --to N`** (there is NO top-level `rollback`; README's
  `forge.py rollback --to <rule-version>` is wrong — README is owned by someone else; help text + epilog say
  `rule rollback --to N` and "there is no top-level `rollback`").

Tests (`tests/test_forge.py`, class `TestRegressionF4`):
- `test_empty_lesson_is_rejected_without_rows` (:386) — `""`/`"   "`/`"\n\t"` → rc != 0, `ok` False, 0 rows.
  Before: rc=0, lesson_id 1 + rule `遇到时先核对再执行` inserted.
- `test_a5_acceptance_case_hit_and_no_sha256_false_positive` (:398) — A5 hit/miss/`那个 sha256 是什么来着`.
  Before: `那个 sha256 是什么来着` hit (rc 0) → FAIL. After: PASS.
- `test_match_threshold_requires_two_terms_or_topic_overlap` (:413) — `match_level` terms/topic/none.
- `test_import_missing_or_bad_file_is_clean_error` (:429) — before: ERROR traceback; after: rc != 0, `ok` False,
  `error`.
- `test_help_documents_correct_rollback_invocation` (:442) — `rule rollback --help` mentions `--to` and
  `rule rollback --to N`.

## F6 (minor) dropped counts honesty

Fix: `scripts/compressor_core.py` :957-972, `CompressResult` fields :885-887 — summary now reports
- `dropped_cards` = cards that never made it into L1 (deduped gist copies + deduped repeated mandatory carriers),
- `dropped_segments` = L0 pieces folded into a pointer (ptr plans),
- `dropped_count` (legacy/DB column) = dropped_cards + dropped_segments (unchanged semantics), plus a
  `dropped_meaning` note in the JSON. Pass/fail semantics unchanged.

Test: `test_summary_reports_dropped_cards_and_segments` (:459). Before: keys missing → FAIL. After: PASS.

---

## A1/A7 — STOP AND REPORT (numbers did not go down because of these fixes)

After the concurrent benchmark regeneration (un-scrubbed filler, 19:38:26) the compressor's index is **1744 chars /
2028 cards / 173 mandatory** on `dialogue_100k.txt` and **1263 chars / 473 cards / 132 mandatory** on
`heldout_100k.txt`; A1 and A7 require `index_chars <= 1000` and `ratio_chars >= 100` (57.34 / 79.18 now).
This is **not caused by F1..F6**:
- The date-regex change contributes 4 dates on the whole 100k doc (negligible); the F2/F3/F6 fixes do not change
  card counts or row text.
- It is the new benchmark content: filler sentences carrying incidental numbers/negations/decisions/TODOs repeat
  ~150-200x each; there are **173 distinct mandatory sentence texts** (dialogue) and 132 (heldout).
- Floor measurement: even if *all* repeated cards of every kind were deduped (300 cards / 160 cards), the index
  under the current one-row-per-mandatory-card format is **1677 / 1235 chars**; the absolute minimum row floor
  (`#<seq> <kind> <unique tokens>`) is ~1935 chars for 173 mandatory rows. So `<= 1000` is unreachable without a
  format/design change (e.g. one row per distinct token, or grouping rows), which is outside F1..F6 and would
  change A2 recall behaviour.
- Per the brief ("If a change would break A1/A2 numbers, stop and report rather than loosen the test"), the A1
  bound assertion in `tests/test_compress.py::test_a_100k_dialogue_index_and_ratio` was **not** loosened; it is the
  single remaining failing test (`1744 not less than or equal to 1000`), and A1/A7 FAIL in the harness.
  A2 (19/20) is unchanged and PASS; A3..A6, A8 PASS.

Also changed by the same concurrent worker (not mine, listed for traceability): `benchmarks/make_bench.py`,
`benchmarks/{dialogue_100k,heldout_100k,doc_long}.txt`, `benchmarks/table.csv`, `benchmarks/*_facts.json`,
`scripts/run_acceptance.py`, `tests/test_acceptance.py`, `scripts/recall.py` (earlier).
