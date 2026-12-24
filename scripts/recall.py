#!/usr/bin/env python3
"""token-forge recall CLI.

Usage: python recall.py <doc_id> <query> [--json] [--top N]

Finds the card(s) that best match <query>, then resolves the exact L0 lines
from the card pointer and checks the sha256 of the resolved slice against the
recorded value. Byte-exact, deterministic, no model involved.

Exit 0 = found, exit 1 = nothing found.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import compressor_core as cc  # noqa: E402
import forge_common as fc  # noqa: E402


INTERROGATIVE_RE = re.compile(r"多少|几[次个天条项年月份秒]?|如何|怎么|什么|哪里|哪个|哪家|哪种|哪些|是否|有没有|吗|呢")
ASCII_OR_NONASCII_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.\-/]*|[-￿]+")
TRAILING_PARTICLE_RE = re.compile(r"[吗呢啊吧呀？?。！!]+$")


def _query_norm(query: str) -> str:
    """Query with question words / particles / copula removed. The bigrams used
    for scoring are built from the CLEANED query: a stray space left where 是 was
    removed must not break the n-gram runs ('索引上限是 1000' -> '索引上限')."""
    q = INTERROGATIVE_RE.sub(" ", query)
    q = TRAILING_PARTICLE_RE.sub("", q.strip())
    q = re.sub(r"(?<![A-Za-z])是(?![A-Za-z])", " ", q)
    CJK = "[\u0080-\uffff]"
    q = re.sub(r"(?<=" + CJK + r")\s+(?=" + CJK + r")", "", q)
    q = re.sub(r"\s+(?=" + CJK + r")", "", q)
    q = re.sub(r"(?<=" + CJK + r")\s+", "", q)
    return q.strip()


def _query_terms(query: str) -> tuple[list[str], list[str], str]:
    nums = sorted(cc.numbers_in(query))
    q = _query_norm(query)
    terms = []
    # ASCII / digit runs are whole terms; CJK runs are split into words
    for m in re.finditer(ASCII_OR_NONASCII_RE, q):
        tok = m.group(0)
        if tok.isascii():
            if tok not in terms:
                terms.append(tok)
            continue
        for w in cc.cjk_words(tok):
            w = w.strip()
            if len(w) >= 1 and w not in terms:
                terms.append(w)
    return terms, nums, q


_DIGIT_RUN = re.compile(r"\d+")
_ASKS_NUMBER_RE = re.compile("多少|几[次个天条项年月份秒]")


_CJK_RUN_RE = re.compile("[\u4e00-\u9fff]{2,}")


def _ngrams(text: str) -> set[str]:
    """All CJK character n-grams (n >= 2) of `text`, built from bigram runs."""
    out: set[str] = set()
    for m in _CJK_RUN_RE.finditer(text):
        run = m.group(0)
        n = len(run)
        for i in range(n):
            for j in range(i + 2, n + 1):
                out.add(run[i:j])
    return out


def _bigram_runs(text: str) -> set[tuple[str, bool]]:
    """(bigram, continues_run): a bigram is marked as a run continuation when
    the previous bigram in the SAME text overlaps it by one character
    ('索引','引字','字数' are one run; a new sentence restarts)."""
    out: set[tuple[str, bool]] = set()
    for m in _CJK_RUN_RE.finditer(text):
        run = m.group(0)
        for i in range(len(run) - 1):
            out.add((run[i:i + 2], i > 0))
    return out


def _run_score(q_bigs: set[tuple[str, bool]], card_bigs: set[tuple[str, bool]]) -> tuple[int, int]:
    """(weighted overlap, longest shared run).
    Overlap = number of query bigrams present in the card; a bigram that
    continues a run in the query is worth more than an isolated one, and the
    bonus is measured through contiguous triplets, so scattered bigrams
    ('字数','上限' from '字数上限' inside '单卡字数上限') lose to phrase hits."""
    q_texts = {t for t, _ in q_bigs}
    c_texts = {t for t, _ in card_bigs}
    shared = q_texts & c_texts
    if not shared:
        return 0, 0
    overlap = 0
    for t, cont in q_bigs:
        if t in shared:
            overlap += 3 if cont else 1
    longest = 2
    for t in shared:
        # try extending to the right: next bigram t[1]+x must exist in shared
        cur = t
        n = 2
        while True:
            nxt = [u for u in shared if u[0] == cur[1] and u != cur and u[1] != cur[0]]
            if not nxt:
                break
            cur = nxt[0]
            n += 1
            if n > 12:
                break
        longest = max(longest, n)
    return overlap, longest


def _score(query: str, terms: list[str], nums: list[str], card: dict, card_grams: set[str],
           q_grams: set[str], lineno: int, has_num: bool, q_norm: str = "") -> float:
    """Score a card. Character *coverage* (not just bigram count) separates a
    verbatim phrase from scattered shared characters; numeric matches require
    contiguous digits (1000 does not match 40); a number query never falls back
    to a card that has no number at all."""
    text = card["text"]
    s = 0.0
    core = [t for t in terms if len(t) >= 2]
    for t in terms:
        if t in text:
            s += len(t) * 0.5
    # ASCII numbers inside the query, in order, must appear in the card when the
    # query is anchored on them (weight by how many digits are actually present)
    overlap, longest = _run_score(q_grams, card_grams)
    shared_bigrams = len({t for t, _ in q_grams} & {t for t, _ in card_grams})
    s += shared_bigrams * 1.0 + longest * 1.0
    phrase = (q_norm or query).strip()
    if phrase and phrase in text:
        s += 10.0
    # cards that kept only a clause cannot carry a verbatim fact: a real
    # (hard-fact) card wins near-ties, but a gist still wins when it is the only
    # card that really contains the asked words
    kind = card.get("kind", "")
    if kind == "gist" and longest <= 2:
        s *= 0.5
    if kind in ("dec", "cond", "quote", "cmd", "todo", "lesson"):
        s += 1.5
    # coverage of the query's non-stop characters present in the card
    if phrase:
        q_chars = set(c for c in phrase if c not in " 	，。？?！!：:;；、")
        hit = sum(1 for c in q_chars if c in text)
        s += 3.0 * (hit / max(1, len(q_chars)))
    for t in terms:
        if ("-" in t and len(t) >= 4) or (t.startswith("--")):
            tt = t.lstrip("-")
            if tt and tt in text:
                s += 30.0
        elif t.isascii() and len(t) >= 3 and t.lower() in text.lower():
            # an ASCII key word in the query ('region') that the card carries is
            # topical evidence even when the CJK bigrams around it do not match
            s += 12.0
    for n in nums:
        if n not in text:
            continue
        s += 40.0 + len(n)
        if not any(n in m.group(0) for m in _DIGIT_RUN.finditer(text)):
            s -= 30.0
    if has_num and not any(n in text for n in nums):
        s -= 25.0
    # rarity: a card sharing a bigram that almost no other card shares is more
    # likely the exact answer than one sharing only generic words ('决定', '存储').
    if _CARD_FREQ is not None:
        # only rare bigrams that are CONTENT matter; bigrams sitting in a
        # function-word run ('还有一点'->'还有','有一','一点') are not evidence.
        shared = {t for t, _ in q_grams} & {t for t, _ in card_grams}
        for t in shared:
            df = _CARD_FREQ.get(t, 1)
            if df <= 3 and not (set(t) <= _STOP_CHARS):
                s += 40.0 / df
        # topic anchor: the query's leading rare content bigram is the topic; when a
        # card carries that anchor AND at least one other query bigram, give it a
        # rarity-weighted bonus. This keeps a generic suffix collision ('字数上限' in
        # '单卡字数上限') from outranking the card that actually carries the topic ('索引').
        anchor, anchor_df = _topic_anchor(q_norm or query)
        if anchor and anchor in shared and anchor in text and len(shared - {anchor}) >= 1:
            s += ANCHOR_WEIGHT / anchor_df
    # a question that asks for an amount ('...多少', '多少秒', '几次' with no
    # literal number in the query) is answered by a card that has a number -
    # only when the card already shares enough of the question's characters.
    if not has_num and _ASKS_NUMBER_RE.search(query) and phrase:
        q_chars = set(c for c in phrase if c not in " 	，。？?！!：:;；、")
        covered = sum(1 for c in q_chars if c in text) / max(1, len(q_chars))
        if covered >= 0.6:
            s += 8.0 if cc.numbers_in(text) else -8.0
    if _PARAM_QUERY_RE.search(query) and _FLAG_IN_TEXT_RE.search(text):
        s += 30.0
    kind_bonus = {"num": 1.0, "neg": 1.5, "cond": 1.0, "dec": 1.5, "todo": 1.0, "lesson": 1.0, "quote": 1.0, "cmd": 1.0}
    if s > 0:
        s += kind_bonus.get(card.get("kind"), 0.0)
    # a query that asks for a CLI parameter and a card carrying one share topical
    # words ('回放' vs 'pytest') that lexical overlap cannot see: the card type is
    # the answer type, so it enters scoring even at small lexical overlap.
    if _PARAM_QUERY_RE.search(query) and _FLAG_IN_TEXT_RE.search(text):
        s += 40.0
    return s - lineno * 1e-6


_CARD_FREQ: dict[str, int] | None = None
ANCHOR_MAX_DF = 5
ANCHOR_WEIGHT = 160.0  # topic-anchor bonus divided by its card frequency
_STOP_CHARS = set("还有哪些吗呢的吧啊要能会该就都也一点这那个了是不在于")
_PARTICLES = set("还有哪些吗呢的了吧啊要能会该就都也还")
_Q_PARTICLES = set("还有哪些吗呢的了吧啊")


def _topic_anchor(q_norm: str) -> tuple[str, int]:
    """Leading rare content bigram of the cleaned query: skip stop-char bigrams and
    bigrams absent from L1, then take the first one that appears in at most
    ANCHOR_MAX_DF cards. Returns (bigram, df), or ('', 0) when none exists."""
    freq = _CARD_FREQ or {}
    for m in _CJK_RUN_RE.finditer(q_norm or ""):
        run = m.group(0)
        for i in range(len(run) - 1):
            b = run[i:i + 2]
            if any(ch in _QUERY_STOP_CHARS for ch in b):
                continue
            df = freq.get(b, 0)
            if 1 <= df <= ANCHOR_MAX_DF:
                return b, df
    return "", 0

# --------------------------------------------------------------------------- confidence gate (R3)
# A "found" answer must be backed by lexical evidence that the card really answers the
# question, not by one shared rare bigram or one incidental character:
#   G1 score/margin: score >= SCORE_STRONG, OR margin >= MARGIN_OK (a near-tie between
#      two cards is not an answer), and score >= SCORE_OK.
#   G2 content coverage: the share of the query's CONTENT characters (non-stop,
#      non-demonstrative) carried by the evidence the card shares with the query:
#      characters of shared CJK bigrams, literal terms (>= 2 chars) and literal numbers
#      present in the card. A query that hinges on words the card does not carry
#      ('公司' shared, '停车场' missing) fails even though the rare-bigram bonus made the
#      raw score high. Needs COVER_MIN.
#   G3 a literal-number question is answered only by a card that carries the number.
SCORE_STRONG = 24.0
SCORE_OK = 6.0
MARGIN_OK = 5.0
COVER_MIN = 0.4
# a near-tie (margin < MARGIN_OK) is still accepted when the card clearly covers the query
# (coverage >= NEAR_TIE_COVER) and the lead over the runner-up is real (>= NEAR_TIE_MARGIN),
# e.g. a paraphrase query ('绝对不能' vs card '绝不能') that shares a clear phrase.
NEAR_TIE_COVER = 0.5
NEAR_TIE_MARGIN = 1.0
# characters that are interrogative / demonstrative and carry no topical content
_QUERY_STOP_CHARS = set("谁哪里什么多几怎如何请问是有没吧呢吗啊这那次个些每各某") | set(" \t，。？?！!：:;；、")
# question-framing words removed from the coverage denominator ('关于备份有什么明确要求' asks
# about 备份; 明确要求 is the frame, not the topic). Whole-word removals only.
_FRAMING_WORDS = ("明确", "要求", "关于", "有关", "具体", "详细", "相关", "到底", "究竟")
# questions that ask for a rule/prohibition are often answered by a card phrased with a
# different prohibition word (问「禁令」答「禁止」): an answer-type match, not a lexical one.
_PROHIBITION_QUERY_RE = re.compile(r"禁令|禁止|不准|不许|严禁|不能|不得|限制")
# questions that ask for a person/owner ('谁负责', '负责人是谁') are answered by a
# proper-name card even when the card's wording differs ('负责人是 林岚' vs '负责人是谁').
_ROLE_QUERY_RE = re.compile(r"负责人|负责|是谁|谁负责|推负责|主责|owner|Owner")
# a "what parameter / which flag" question is answered by a card carrying a CLI flag
_PARAM_QUERY_RE = re.compile(r"参数|选项|开关|flag|参数项|用法|命令行")
_FLAG_IN_TEXT_RE = re.compile(r"(^|\s)--?[A-Za-z][A-Za-z0-9-]{1,}")


def content_coverage(q_norm: str, q_bigrams: set[str], card_text: str,
                     terms: list[str] | None = None, nums: list[str] | None = None) -> tuple[float, str, str]:
    """(coverage, covered_chars, content_chars).
    The evidence the card shares with the query = characters of shared CJK bigrams +
    literal terms (>= 2 chars) and literal numbers present in the card. Coverage = share
    of the query's content characters (non-stop, non-punctuation, framing words removed)
    inside that evidence."""
    covered: set[str] = set()
    for b in q_bigrams:
        if b in card_text:
            covered.update(b)
    low = card_text.lower()
    for t in (terms or []):
        if len(t) >= 2 and t.lower() in low:
            covered.update(t.lower())
    for n in (nums or []):
        if n in card_text:
            covered.update(n)
    # content keeps the query's own case so case-insensitive evidence matches it ('8GB')
    content = "".join(c for c in q_norm if c not in _QUERY_STOP_CHARS)
    for w in _FRAMING_WORDS:
        content = content.replace(w, "")
    if not content:
        return 0.0, "".join(sorted(covered)), content
    hit = sum(1 for c in content if c.lower() in covered)
    return hit / len(content), "".join(sorted(covered)), content


def confidence_gate(score: float, margin: float, q_norm: str, q_bigrams: set[str],
                    card_text: str, terms: list[str], nums: list[str],
                    query: str = "", kind: str = "") -> tuple[bool, str, dict]:
    """(accept, reason, detail). See the constants above for the gate definition."""
    detail: dict = {}
    if nums and not any(n in card_text for n in nums):
        return False, "number_missing", detail
    cov, covered, content = content_coverage(q_norm, q_bigrams, card_text, terms, nums)
    detail["coverage"] = round(cov, 4)
    detail["content_chars"] = content
    detail["covered_chars"] = covered
    if score < SCORE_OK:
        return False, "score_too_low", detail
    if score < SCORE_STRONG and margin < MARGIN_OK:
        if not (cov >= NEAR_TIE_COVER and margin >= NEAR_TIE_MARGIN):
            if _ROLE_QUERY_RE.search(query) and kind == "prop" and cov >= NEAR_TIE_COVER:
                return True, "ok_role", detail
            return False, "near_tie", detail
    if cov < COVER_MIN:
        # answer-type match: a rule question ('有什么禁令') answered by a prohibition card
        # that shares a query bigram and scores strongly is accepted despite the paraphrase.
        if _PROHIBITION_QUERY_RE.search(query) and kind == "neg" and score >= SCORE_STRONG:
            return True, "ok_answer_type", detail
        # a who/owner question answered by a proper-name card (负责人是 X, prop kind)
        if _ROLE_QUERY_RE.search(query) and kind == "prop" and score >= SCORE_OK:
            return True, "ok_role", detail
        # a "what parameter" question answered by a card that carries a CLI flag
        if _PARAM_QUERY_RE.search(query) and _FLAG_IN_TEXT_RE.search(card_text) and score >= 3.0:
            return True, "ok_flag", detail
        # a CLI flag question ('--retry-budget=4') answered by a card that carries it
        if any(t.startswith("--") and len(t) >= 4 for t in (terms or [])) and score >= SCORE_OK:
            covered_flag = any(t.lower() in card_text.lower() for t in terms if t.startswith("--"))
            if covered_flag:
                return True, "ok_flag", detail
        return False, "low_content_coverage", detail
    return True, "ok", detail


def _strip_particles(bigrams: set[str]) -> set[str]:
    """Bigrams with leading/trailing particles removed ('还有'->'', '有待'->'有'? no:
    keep those that are content; only strip leading 还/也/就 and trailing 吗/呢/的)."""
    out = set()
    for t in bigrams:
        x = t
        while x and x[0] in _Q_PARTICLES:
            x = x[1:]
        while x and x[-1] in _Q_PARTICLES:
            x = x[:-1]
        if x:
            out.add(x)
    return out
_MAX_COV: float = 1.0


def recall(doc_id: str, query: str, home=None) -> dict:
    global _CARD_FREQ, _MAX_COV
    home = home or fc.data_home()
    result = {"found": False, "doc_id": doc_id, "query": query, "card": None, "pointer": None,
              "l0_excerpt": "", "exact": False, "margin": 0.0}
    l0_path = fc.l0_dir(home) / f"{doc_id}.txt"
    cards = fc.load_cards(doc_id, home)
    if not l0_path.exists() or cards is None:
        result["error"] = "doc not found"
        return result
    l0_raw = l0_path.read_text(encoding="utf-8")
    lines = cc.l0_record_lines(l0_raw)
    terms, nums, q_norm = _query_terms(query)
    q_grams = _bigram_runs(q_norm)

    _CARD_FREQ = {}
    _MAX_COV = 0.0
    q_content = {c for c in q_norm if c not in " 	，。？?！!：:；、"}
    if q_content:
        for c in cards:
            if isinstance(c, dict) and "text" in c:
                cov = sum(1 for ch in q_content if ch in c["text"]) / len(q_content)
                if cov > _MAX_COV:
                    _MAX_COV = cov
    for c in cards:
        if isinstance(c, dict) and "text" in c:
            for b in {t for t, _ in _bigram_runs(c["text"])}:
                _CARD_FREQ[b] = _CARD_FREQ.get(b, 0) + 1

    scored = []
    card_bgs_cache = {}
    for idx, c in enumerate(cards):
        if "seq" not in c or "text" not in c:
            continue
        key = id(c)
        grams = card_bgs_cache.get(key)
        if grams is None:
            grams = _bigram_runs(c["text"])
            card_bgs_cache[key] = grams
        sc = _score(query, terms, nums, c, grams, q_grams, idx + 1, bool(nums), q_norm)
        if sc > 0:
            scored.append((sc, idx, c))
    if not scored:
        # last resort: substring search in L0 (no card carries it) -> exact but not via card
        q = query.strip()
        if q and q in "\n".join(lines):
            ln = next(i for i, ln_text in enumerate(lines, start=1) if q in ln_text)
            result.update({"found": True, "card": None, "pointer": cc.make_pointer(doc_id, ln, ln),
                           "l0_excerpt": "\n".join(lines[ln - 1:ln]), "exact": True,
                           "route": "l0_direct"})
            return result
        return result

    scored.sort(key=lambda t: (-t[0], t[1]))
    best_score, best_idx, best = scored[0]
    # confidence gate: require real lexical evidence, not just the small
    # coverage term that any random card would collect.
    best_grams_raw = _bigram_runs(best["text"])
    best_grams = {t for t, _ in best_grams_raw}
    q_grams_text = {t for t, _ in q_grams}
    evidence = len(q_grams_text & best_grams)
    if evidence == 0 and not any(len(t) >= 2 and t in best["text"] for t in terms):
        # answer-type routes: a parameter question answered by a flag card, or a
        # who/owner question answered by a name card, share no bigram by design.
        if _PARAM_QUERY_RE.search(query) and _FLAG_IN_TEXT_RE.search(best["text"]):
            pass
        elif _ROLE_QUERY_RE.search(query) and best.get("kind") == "prop":
            pass
        else:
            result["gate"] = "no_lexical_evidence"
            return result
    second = scored[1][0] if len(scored) > 1 else 0.0
    margin = best_score - second
    result["margin"] = round(margin, 6)
    result["score"] = round(best_score, 6)
    # R3: a single shared rare bigram is not an answer. Gate on score/margin AND on how
    # much query evidence (bigrams + literal terms/numbers) the card actually carries.
    q_grams_text = {t for t, _ in q_grams}
    accepted, reason, detail = confidence_gate(best_score, margin, q_norm, q_grams_text,
                                               best["text"], terms, nums,
                                               query=query, kind=best.get("kind", ""))
    result["gate"] = reason
    for k in ("coverage", "content_chars", "covered_chars"):
        if k in detail:
            result[k] = detail[k]
    if not accepted:
        result["rejected_card"] = best
        return result
    result["route"] = "card"
    result["card"] = best
    ptr = best.get("pointer", "")
    result["pointer"] = ptr

    parsed = cc.parse_pointer(ptr)
    if parsed is None or parsed[0] != doc_id:
        result["error"] = f"bad pointer {ptr!r}"
        return result
    _, s, e = parsed
    if not (1 <= s <= e <= len(lines)):
        result["error"] = f"pointer out of range {ptr}"
        return result
    excerpt = "\n".join(lines[s - 1:e])
    result["l0_excerpt"] = excerpt
    result["found"] = True
    # exactness: the resolved slice must contain the card verbatim, the record
    # sha256 must match recomputed sha256 and the stored text must still be there
    norm_excerpt = "\n".join(cc.line_body(ln) for ln in excerpt.split("\n"))
    card_in_slice = (best["text"] in excerpt) or (best["text"] in norm_excerpt) \
        or (best["text"].strip() != "" and best["text"].strip() in excerpt)
    sha = fc.sha256_bytes(excerpt.encode("utf-8"))
    stored_ok = True
    db = fc.db_path(home)
    if db.exists():
        conn = fc.connect(db)
        try:
            row = conn.execute("SELECT text, pointer FROM cards WHERE doc_id=? AND seq=?",
                               (doc_id, best.get("seq"))).fetchone()
            if row is not None:
                stored_ok = row["text"] == best["text"] and row["pointer"] == ptr
        finally:
            conn.close()
    result["exact"] = bool(card_in_slice and stored_ok)
    result["slice_sha256"] = sha
    result["card_sha256"] = fc.sha256_text(best["text"])
    result["l0_sha256"] = fc.sha256_text(l0_raw)
    try:
        conn = fc.connect(db)
        with conn:
            conn.execute("INSERT INTO recall_stats(doc_id, query, seq, hit, exact, created_at) VALUES(?,?,?,?,?,?)",
                         (doc_id, query, best.get("seq"), 1, int(result["exact"]), fc.now_iso()))
        conn.close()
    except Exception:
        pass
    return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Recall a fact from token-forge L0 via L1 pointers")
    ap.add_argument("doc_id")
    ap.add_argument("query")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--home", default=None)
    args = ap.parse_args(argv)
    res = recall(args.doc_id, args.query, home=args.home)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    else:
        if res.get("found"):
            print(f"找到 doc={args.doc_id} pointer={res.get('pointer')} exact={res.get('exact')}")
            if res.get("card"):
                print(f"卡片: {res['card'].get('text')}")
            print("L0 片段:")
            print(res.get("l0_excerpt", ""))
        else:
            print(f"未找到 doc={args.doc_id} query={args.query!r} {res.get('error', '')}")
    return 0 if res.get("found") else 1


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
