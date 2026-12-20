#!/usr/bin/env python3
"""token-forge verify_lossless CLI.

Usage: python verify_lossless.py <doc_id> [--json] [--home DIR]

Exit 0 = PASS, exit 2 = FAIL (mismatches printed with Chinese labels).

Checks, all against L0 (source of truth):
  1. structure : L0 exists, sha of stored L0 is consistent; L1 is valid JSON;
                 card seqs are 1..N in order; every pointer is well-formed,
                 names this doc_id and resolves to existing L0 lines.
  2. verbatim  : every card text is a verbatim substring of its pointer range
                 in L0 (multi-line cards: each line verbatim, same order;
                 a declared normalisation of surrounding whitespace is noted
                 and only accepted when the stripped text matches).
  3. signals   : every occurrence of every required token (numbers, dates,
                 URLs, paths, commands, negations, conditionals, quotes,
                 decisions, TODO markers) in L0 appears in at least one card;
                 and per-token coverage: a card whose pointer range covers that
                 L0 line exists and its text contains the token (independent of
                 seq contiguity — catches a mandatory card dropped + renumbered).
  4. tamper    : a token that sits inside a card's pointer range but is absent
                 from the card text is a mismatch (detects 100->101 / 不->必).
  5. manifest  : L1/<id>.manifest.json (written by compress) pins card_count and
                 the sha256 of the canonical L1 JSON; a mismatch means cards were
                 added/removed/edited (catches dropping a non-mandatory card and
                 renumbering seqs, which the per-token coverage cannot see).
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

KIND_ZH = {
    "num": "数字/日期/金额/百分比", "neg": "否定词", "cond": "条件词", "dec": "决定词",
    "quote": "引号内容", "cmd": "命令/路径/URL/文件名", "todo": "待办标记",
    "lesson": "教训标记", "prop": "专名", "missing_structure": "结构",
}


def _extract_token_spans(lines: list[str]) -> list[tuple[int, str, str, int]]:
    """(1-based line no, kind, token, char position in line) for every required-token
    occurrence in L0 (shared with compressor_core so manifest and verifier agree)."""
    return cc.signal_token_spans(lines)


def _extract_tokens(lines: list[str]) -> list[tuple[int, str, str]]:
    """(1-based line no, kind, token) for every required-token occurrence in L0."""
    return [(ln, kind, tok) for ln, kind, tok, _ in _extract_token_spans(lines)]


def verify(doc_id: str, home=None) -> dict:
    home = home or fc.data_home()
    report: dict = {"doc_id": doc_id, "pass": False, "checks": {}, "mismatches": {}, "notes": []}

    def fail(section: str, item: str) -> None:
        report["mismatches"].setdefault(section, []).append(item)

    # ---- load
    l0_path = fc.l0_dir(home) / f"{doc_id}.txt"
    if not l0_path.exists():
        fail("structure", f"L0 文件不存在: {l0_path}")
        return report
    lines = cc.l0_lines_from_disk(doc_id, home)
    original_text = "\n".join(lines) if lines is not None else ""
    cards = fc.load_cards(doc_id, home)
    if cards is None:
        fail("structure", f"L1 卡片文件不存在或为空: {fc.l1_dir(home) / (doc_id + '.json')}")
        return report
    if not isinstance(cards, list):
        fail("structure", "L1 不是 JSON 列表")
        return report

    # ---- 1. structure
    n = len(cards)
    seqs_ok = True
    for i, c in enumerate(cards):
        if not isinstance(c, dict) or not all(k in c for k in ("seq", "kind", "text", "pointer")):
            fail("structure", f"卡片 #{i + 1} 缺字段: {c!r:.80}")
            seqs_ok = False
            continue
        if c["seq"] != i + 1:
            seqs_ok = False
            fail("structure", f"卡片序号不连续: 期望 {i + 1}，实际 {c['seq']}")
        if not isinstance(c["text"], str) or c["text"] == "":
            fail("structure", f"卡片 #{c['seq']} text 为空")
    report["checks"]["structure"] = seqs_ok and "structure" not in report["mismatches"]

    # ---- 2 + 4. verbatim + tamper, per card
    verbatim_ok = True
    pointer_ok = True
    normalised = 0
    for c in cards:
        if not isinstance(c, dict) or "pointer" not in c or "text" not in c:
            continue
        seq, text, ptr = c.get("seq"), c.get("text", ""), c.get("pointer", "")
        parsed = cc.parse_pointer(ptr)
        if parsed is None:
            pointer_ok = False
            fail("structure", f"卡片 #{seq} 指针格式非法: {ptr!r}")
            continue
        pid, s, e = parsed
        if pid != doc_id:
            pointer_ok = False
            fail("structure", f"卡片 #{seq} 指针 doc_id 不符: {ptr}")
            continue
        if not (1 <= s <= e <= len(lines)):
            pointer_ok = False
            fail("structure", f"卡片 #{seq} 指针越界: L{s}-L{e}（L0 共 {len(lines)} 行）")
            continue
        region = "\n".join(lines[s - 1:e])
        # exact match anywhere in region, or after stripping surrounding whitespace
        if text in region:
            pass
        elif text.strip() and text.strip() in region:
            normalised += 1
            report["notes"].append(f"卡片 #{seq} 做了首尾空白归一化后匹配")
        else:
            verbatim_ok = False
            fail("verbatim", f"卡片 #{seq} 文本不是 L0 L{s}-L{e} 的逐字子串: {text[:50]!r}")
            # tamper hints: numbers / negations in the region that the card does not carry
            reg_nums, card_nums = cc.numbers_in(region), cc.numbers_in(text)
            reg_negs, card_negs = cc.negations_in(region), cc.negations_in(text)
            for tok in sorted(reg_nums - card_nums):
                fail("tamper", f"卡片 #{seq} 疑似篡改数字: 原文含 {tok!r}，卡片没有（卡片={text[:40]!r}）")
            for tok in sorted(reg_negs - card_negs):
                fail("tamper", f"卡片 #{seq} 疑似篡改/遗漏否定词: 原文含 {tok!r}，卡片没有（卡片={text[:40]!r}）")
        # kind/text consistency: a card's kind must agree with the signals carried by
        # its text. Catches two cards on the same line whose texts were swapped
        # (both texts stay verbatim in the line, only kind and text disagree).
        kind = c.get("kind")
        if kind in cc.KIND_PRIORITY and kind not in ("gist", "ptr"):
            sig = cc.find_signals(text)
            if sig.primary and sig.primary != kind and not (sig.has_number and sig.has_negation):
                fail("tamper", f"卡片 #{seq} 类型与文本不符: kind={kind} 但文本最硬信号是"
                               f" {sig.primary}（{text[:40]!r}），疑似互换/篡改")
                verbatim_ok = False
            elif sig.primary and sig.has_number and sig.has_negation and kind not in ("num", "neg"):
                fail("tamper", f"卡片 #{seq} 类型与文本不符: kind={kind} 但文本含数字+否定"
                               f"（{text[:40]!r}），疑似互换/篡改")
                verbatim_ok = False
    report["checks"]["pointer"] = pointer_ok
    report["checks"]["verbatim"] = verbatim_ok
    report["checks"]["normalised_cards"] = normalised

    # ---- 1b. manifest: the L1 cards must be exactly the set compress produced.
    # The per-token checks below only protect mandatory signals; a dropped gist/dec/
    # todo/prop card with seqs renumbered leaves every token covered, so the manifest
    # (sha256 of the canonical L1 JSON + card count) is what makes ANY card loss fail.
    manifest = fc.load_manifest(doc_id, home)
    l1_raw_text = fc.l1_dir(home).joinpath(doc_id + ".json").read_text(encoding="utf-8")
    manifest_ok = True
    if manifest is None:
        manifest_ok = False
        fail("manifest", f"缺少卡片清单 L1/{doc_id}.manifest.json（无法证明 L1 卡片集合完整）")
    else:
        exp_count, exp_sha = manifest.get("card_count"), manifest.get("cards_sha256")
        actual_sha = fc.sha256_text(l1_raw_text)
        if exp_count != n:
            manifest_ok = False
            fail("manifest", f"卡片数量与清单不符: 清单 {exp_count} 张，实际 {n} 张（疑似丢卡/增卡）")
        if exp_sha != actual_sha:
            manifest_ok = False
            fail("manifest", f"L1 卡片内容与清单 sha256 不符: 清单 {str(exp_sha)[:16]}…，实际 {actual_sha[:16]}…"
                             "（卡片被删改或序号被重排）")
        canon = json.dumps(cards, ensure_ascii=False, indent=None)
        report["checks"]["manifest_canonical"] = (fc.sha256_text(canon) == exp_sha)
    report["checks"]["manifest"] = manifest_ok

    # ---- 3. signals: every required token in L0 must be in some card text
    card_texts = [c.get("text", "") for c in cards if isinstance(c, dict)]
    all_cards_text = "\n".join(card_texts)
    tokens = _extract_tokens(lines)
    token_spans = _extract_token_spans(lines)
    # pointer ranges of every well-formed card (1-based inclusive L0 line range)
    card_ranges: list[tuple[str, int, int, str]] = []
    for c in cards:
        if not isinstance(c, dict) or "pointer" not in c or "text" not in c:
            continue
        parsed = cc.parse_pointer(c.get("pointer", ""))
        if parsed is None or parsed[0] != doc_id:
            continue
        _, s, e = parsed
        if 1 <= s <= e <= len(lines):
            card_ranges.append((str(c.get("seq")), s, e, str(c.get("text", ""))))
    card_nums = cc.numbers_in(all_cards_text)
    card_negs = cc.negations_in(all_cards_text)
    # doc-level coverage, independent of seq contiguity: for every mandatory
    # signal occurrence at L0 line L, either a card whose pointer range covers L
    # carries the token, or the L0 sentence containing the token is itself the
    # text carried (verbatim) by some card elsewhere in L1 (the compressor
    # dedupes repeated sentences: the first copy keeps the card, the repeats
    # stay byte-exact recoverable from L0 by line range). This is what catches
    # a dropped mandatory card hidden by renumbering, even if the whole L1 is
    # shortened.
    unique_card_texts = sorted({t for t in card_texts if t}, key=len, reverse=True)

    def _sentence_span(line: str, pos: int) -> str:
        for s, e in cc.split_sentences(line):
            if s <= pos < e:
                return line[s:e]
        return line

    # leading parenthetical / speaker-prefix fragments a card text may glue in front of a
    # sentence ('（午休回来继续）上周五的会纪要还没整理', '用户: 第 4 季度…'): an exact twin
    # only counts when the prefix is the same kind of decoration, not arbitrary text.
    _BRACKET_LEAD_RE = re.compile(r"^(?:[（(][^（()）\n]{0,16}[）)]\s*)+")
    _SPEAKER_LEAD_RE = re.compile(r"^[^\s:：，。；,;]{1,12}[:：]\s*")

    def _strip_lead(s: str) -> tuple[str, str]:
        """(text without leading brackets/speaker-prefix, kind of lead stripped)."""
        m = _BRACKET_LEAD_RE.match(s)
        if m and m.end() < len(s):
            return s[m.end():], "bracket"
        m = _SPEAKER_LEAD_RE.match(s)
        if m and m.end() < len(s):
            return s[m.end():], "speaker"
        return s, "none"

    def _covered_at_line(ln_no: int, tok: str, pos: int) -> bool:
        if any(s <= ln_no <= e and tok in text for _, s, e, text in card_ranges):
            return True
        line = lines[ln_no - 1]
        spans = cc.split_sentences(line)
        span = next(((s, e) for s, e in spans if s <= pos < e), (0, len(line)))
        s, e = span
        sent = line[s:e]
        # candidate card texts for this sentence: the raw sentence and the texts the
        # compressor's own tightener / first-sentence speaker-prefix handling produce
        cands: set[str] = {sent.rstrip(cc.TRAIL_PUNCT).strip(), sent.strip()}
        for (s0, e0) in ((s, e), (0, e)):
            if e0 <= s0:
                continue
            st, en = cc._strip_span(line, s0, e0)
            if 0 <= st < en <= len(line):
                cands.add(line[st:en].rstrip(cc.TRAIL_PUNCT).strip())
        cands.discard("")
        # dedupe: the compressor stores the first copy of a repeated sentence as a
        # card and skips later identical copies. Such a repeat is covered only by
        # an EXACT twin card — a card whose text is this sentence (modulo trailing
        # punctuation, the tightener's stripped lead-in, or the same bracketed /
        # speaker decoration) and carries the token. A different variant or a tiny
        # substring card ("产品") never counts, so dropping the only card of a
        # sentence is still a failure.
        core_sent = sent.rstrip(cc.TRAIL_PUNCT).strip()
        for ct in unique_card_texts:
            if tok not in ct:
                continue
            c_core = ct.rstrip(cc.TRAIL_PUNCT).strip()
            # exact twin (dedupe of a repeated sentence) or tightener-equivalent ...
            if c_core in cands or ct in cands:
                return True
            # ... with only a bracketed/speaker decoration stripped by the tightener
            body, lead = _strip_lead(c_core)
            if lead != "none" and (body == core_sent or body in cands):
                return True
            # ... or the sentence is the opening part of a card that merges
            # consecutive sentences of the same L0 line (same-line absorption)
            if core_sent and ct.startswith(core_sent) and ct in lines[ln_no - 1]:
                return True
        return False

    missing: dict[str, list[str]] = {}
    uncovered: list[str] = []
    seen_uncovered: set[tuple[int, str, str]] = set()
    for ln_no, kind, tok, pos in token_spans:
        if kind == "num":
            # a number like 2026-11-08 also covers its parts (2026, 11, 08): the
            # card holding the full date has byte-exact 8 inside it
            covered = tok in card_nums or any(tok in bigger for bigger in card_nums)
        elif kind == "neg":
            covered = tok in all_cards_text or tok in card_negs
        else:
            covered = tok in all_cards_text
        if not covered:
            missing.setdefault(kind, []).append(f"L{ln_no} {tok!r}")
        if not _covered_at_line(ln_no, tok, pos):
            key = (ln_no, kind, tok)
            if key not in seen_uncovered:
                seen_uncovered.add(key)
                uncovered.append(f"[{KIND_ZH.get(kind, kind)}] L{ln_no} {tok!r} 所在行 L{ln_no} 没有卡片覆盖该 token")
    for kind, items in missing.items():
        for it in items:
            fail("missing_signal", f"[{KIND_ZH.get(kind, kind)}] {it} 未出现在任何卡片中")
    for it in uncovered:
        fail("coverage", it)
    report["checks"]["signals"] = not missing
    report["checks"]["coverage"] = not uncovered
    report["stats"] = {
        "l0_lines": len(lines), "l0_chars": len(original_text), "cards": n,
        "cards_hard": sum(1 for c in cards if isinstance(c, dict) and c.get("kind") not in ("gist", "ptr")),
        "cards_gist": sum(1 for c in cards if isinstance(c, dict) and c.get("kind") == "gist"),
        "required_tokens": len(token_spans),
        "required_tokens_missing": sum(len(v) for v in missing.values()),
        "required_tokens_uncovered": len(uncovered),
        "l0_sha256": fc.sha256_text(l0_path.read_text(encoding="utf-8")),
        "l1_sha256": fc.sha256_text(fc.l1_dir(home).joinpath(doc_id + ".json").read_text(encoding="utf-8")),
    }
    # defensive: cards must never add numeric tokens absent from L0
    l0_nums = cc.numbers_in(original_text)
    extra_nums = sorted(n for n in (card_nums - l0_nums)
                        if not any(n in bigger for bigger in l0_nums))
    if extra_nums:
        for tok in extra_nums:
            fail("tamper", f"卡片中出现 L0 原文没有的数字: {tok!r}")
    report["checks"]["no_invented_numbers"] = not extra_nums

    report["pass"] = not report["mismatches"]
    return report


def format_report(rep: dict) -> str:
    lines = []
    status = "PASS" if rep["pass"] else "FAIL"
    lines.append(f"[{status}] doc={rep['doc_id']}  checks={json.dumps(rep.get('checks', {}), ensure_ascii=False)}")
    st = rep.get("stats")
    if st:
        lines.append(f"  L0 共 {st['l0_lines']} 行 / {st['l0_chars']} 字；卡片 {st['cards']} 张（硬事实 {st['cards_hard']}，"
                     f"gist {st['cards_gist']}）；必检 token {st['required_tokens']} 个，缺失 {st['required_tokens_missing']} 个")
    for section, items in rep.get("mismatches", {}).items():
        label = {"structure": "结构错误", "verbatim": "非逐字子串", "tamper": "疑似篡改",
                 "missing_signal": "必检 token 缺失", "coverage": "必检 token 无卡片覆盖",
                 "manifest": "卡片清单不符"}.get(section, section)
        lines.append(f"  ✗ {label} ({len(items)}):")
        for it in items[:20]:
            lines.append(f"      - {it}")
        if len(items) > 20:
            lines.append(f"      ... 其余 {len(items) - 20} 条省略")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Verify token-forge cards are lossless against L0")
    ap.add_argument("doc_id")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--home", default=None, help="override TOKEN_FORGE_HOME")
    args = ap.parse_args(argv)
    rep = verify(args.doc_id, home=args.home)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print(format_report(rep))
    return 0 if rep["pass"] else 2


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
