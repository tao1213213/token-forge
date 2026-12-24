#!/usr/bin/env python3
"""token-forge compression core: deterministic, lossless dialogue/context
compression into a 3-tier store (L0 raw, L1 cards, L2 index).

compress.py / verify_lossless.py / recall.py all import signal definitions
from here so they always agree on what a "hard fact" is.
"""
from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Iterable

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import forge_common as fc  # noqa: E402

ENGINE_VERSION = "0.1.0"

# --------------------------------------------------------------------------- kinds
KINDS = ("num", "neg", "cond", "dec", "quote", "cmd", "todo", "lesson", "prop", "gist", "ptr")
KIND_PRIORITY = {k: i for i, k in enumerate(KINDS)}  # lower = more important
MANDATORY_KINDS = {"num", "neg"}
KIND_LABEL_ZH = {
    "num": "数字", "neg": "否定", "cond": "条件", "dec": "决定", "quote": "引文",
    "cmd": "命令/路径", "todo": "待办", "lesson": "教训", "prop": "专名",
    "gist": "要点", "ptr": "指针",
}

# --------------------------------------------------------------------------- regexes
# A date like 2027-03-01 is a number even when glued to CJK (二期在2027-03-01启动) or to a
# letter prefix (v2027-03-01), so it is matched without the \w lookbehind the bare-digit
# pattern needs; it must win over the bare-digit match at the same position.
DATE_RE = re.compile(r"(?<!\d)\d{4}[-/.]\d{1,2}[-/.]\d{1,2}(?!\d)")
# CJK-numeral dates: 二〇二七年五月九日 / 二〇二六年十月十七日 / 二〇二七-05-09 (R2)
_CN_NUM = r"[〇零一二三四五六七八九十两]{1,4}"
CJK_DATE_RE = re.compile(rf"{_CN_NUM}年{_CN_NUM}月{_CN_NUM}[日号]")
# Signed number (optionally with a decimal and a unit): -3, -3.5%, +2, 负3 -> '负3' is CJK, see CJK_NEG_NUM_RE
SIGNED_NUM_RE = re.compile(r"[+\-−]\d+(?:\.\d+)?%?")
# A negative sign glued to CJK without a space: 下限是-3度 / 耗时-5毫秒 / 偏移-12.5.
# (CJK neighbours are allowed here; ASCII-glued forms like a-3 / 200-3 stay non-facts.)
CJK_GLUE_NEG_RE = re.compile(r"-(?:\d+(?:\.\d+)?%?)")
# 负三度 / 负 3 度 style negative quantities written in CJK
CJK_NEG_NUM_RE = re.compile(r"负[零一二三四五六七八九十百几\d]+(?:[百千万亿]?[点]?[零一二三四五六七八九十\d]*)?")
SIGNAL_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("num", re.compile(DATE_RE.pattern + r"|" + CJK_DATE_RE.pattern
                       + r"|" + SIGNED_NUM_RE.pattern
                       + r"|" + CJK_NEG_NUM_RE.pattern
                       + r"|(?<![\w\-])\d+(?:[\.\-]\d+)*%?")),
    ("neg", re.compile(r"不|没|没有|禁止|勿|别|无|非")),
    ("cond", re.compile(r"如果|除非|否则|若|前提|要是|假如|一旦|只要")),
    ("dec", re.compile(r"决定|采用|定为|改为|确定|拍板|敲定|选定|定在|就这么定")),
    ("quote", re.compile(r"「[^」\n]+」|『[^』\n]+』|“[^”\n]+”|‘[^’\n]+’|\"[^\"\n]+\"")),
    ("todo", re.compile(r"待办|TODO|TBD|下一步|需要|待定")),
    ("lesson", re.compile(r"教训|踩坑|失败|错误|教训|根因")),
    ("cmd", re.compile(
        r"https?://[^\s，。；、）」』”\]>]+"
        r"|`[^`\n]+`"
        r"|(?<![\w/.])/(?:[\w.\-]+/)+[\w.\-]*"
        r"|[A-Za-z]:\\[^\s，。；]+"
        r"|\b[\w.\-/]+\.(?:py|ts|tsx|js|mjs|json|jsonl|md|txt|csv|yaml|yml|toml|db|log|sh|cmd|ps1|rs|go|java|html|css|sql|env|ini|zip)\b"
        r"|\b(?:python|pip|npm|npx|node|git|cargo|go|pytest|unittest|sqlite3|curl|bash|make|docker|cmd|powershell)\s+[\w\-./\\=][^\n，。；]*"
    )),
    ("prop", re.compile(
        r"\b[A-Z][A-Za-z0-9_\-]{2,}\b"
        r"|\b[A-Za-z][a-z0-9]+[A-Z][A-Za-z0-9]*\b"
        r"|[A-Z][A-Z0-9_]{3,}"
        # CJK personal-name cues, conservative: 负责人(是)X / 由X负责 / (名字)叫X.
        # The regex only anchors the cue position; find_signals replaces these raw
        # matches with the validated name spans from _cjk_name_spans (2-3 CJK chars,
        # non-name candidates rejected).
        r"|(?:负责人|责任人|联系人|经办人|对接人)\s*[:：是]?\s*[\u4e00-\u9fff]{2,3}"
        r"|由\s*[\u4e00-\u9fff]{2,3}"
        r"|[叫名为]\s*[\u4e00-\u9fff]{2,3}"
    )),
]
_CJK_RUN_ANY_RE = re.compile(r"[\u4e00-\u9fff]+")
# prop / cmd false positives that carry no factual weight
STOP_WORDS = {"TODO", "TBD", "OK", "API", "PR", "URL", "ID", "UI", "UX", "QA", "VS", "HTTP", "HTTPS", "CPU", "GPU", "QPS"}

NUMBER_RE = re.compile(DATE_RE.pattern + r"|" + CJK_DATE_RE.pattern + r"|" + SIGNED_NUM_RE.pattern
                       + r"|" + CJK_NEG_NUM_RE.pattern + r"|(?<![\w\-])\d+(?:[\.\-]\d+)*%?")
# Required-token extraction shared with verify_lossless: prop / lesson are nice-to-have,
# not required. Quotes contribute the whole token plus its inner text (>= 2 chars).
REQUIRED_TOKEN_SKIP = ("prop", "lesson")


def signal_token_spans(lines: Iterable[str]) -> list[tuple[int, str, str, int]]:
    """(1-based line no, kind, token, char position in line) for every required-token
    occurrence in L0. The position is the match's own span start, so a token like '2'
    in 'v2 ... 第 2 个' is located at the standalone occurrence, not the first '2'."""
    out: list[tuple[int, str, str, int]] = []
    for ln_no, line in enumerate(lines, start=1):
        for kind, pat in SIGNAL_PATTERNS:
            if kind in REQUIRED_TOKEN_SKIP:
                continue
            for m in pat.finditer(line):
                if not _classified(kind, m):
                    continue
                tok = m.group(0)
                if kind == "quote":
                    inner = tok[1:-1]
                    if len(inner) < 2:
                        continue
                    out.append((ln_no, kind, tok, m.start()))
                    out.append((ln_no, kind, inner, m.start() + 1))
                else:
                    out.append((ln_no, kind, tok, m.start()))
    return out
_CLAUSE_RE = re.compile(r"[^\s，,。；;：:！？!?、（）()\[\]《》「」“”'`]+")
NEGATION_CHARS = "不没禁勿别无"
_NEG_CHAR_RE = re.compile(r"[不没禁勿别无非]")


def _alnum_glued(match: re.Match, s: str) -> bool:
    """True when the number token sits directly against an ASCII letter/underscore
    (200GB, 800ms, v2, L0): a unit quantity / identifier, not a standalone fact.
    CJK neighbours do NOT count as glued: 二期在2027-03-01启动 is a date fact."""
    st, en = match.span()
    before = match.string[st - 1] if st > 0 else ""
    after = match.string[en] if en < len(match.string) else ""
    return (bool(before) and before.isascii() and (before.isalnum() or before == "_")) or \
        (bool(after) and after.isascii() and after.isalnum())


# Negative number inside a card: '-' glued to a digit (optionally with a decimal and a unit)
NEG_NUM_RE = re.compile(r"(?<![\w.])-(?:\d+(?:\.\d+)?%?)")
# A name cue before the candidate (负责人是林岚 / 由林岚负责 / 叫林岚 / 名为林岚)
_NAME_CUE_RE = re.compile(r"(?:负责人|责任人|联系人|经办人|对接人)\s*[:：是]?\s*|(?<!名)由\s*|名为\s*|叫\s*|(?<!名)为\s*")
_CJK_NAME_LEAD_RE = re.compile(r"负责人|责任人|联系人|经办人|对接人|由|[叫名为]")
# Things that look like a 2-3 char CJK run right after 叫/为/是 but are not names
_NON_NAME_PARTS = ("数据", "什么", "一个", "这个", "那个", "我们", "他们", "系统", "服务", "配置", "版本")


def _name_candidate_ok(text: str, start: int, end: int) -> bool:
    """Conservative check for a CJK name candidate that follows a cue (负责人是X / 叫X ...).
    Rejects obvious non-names (叫醒了 / 服务叫 PostgreSQL-16.4 集群) and 3-char runs that
    are really 2-char words + a trailing particle (负责人是要 / 叫林岚的)."""
    cand = text[start:end]
    # letters/digits glued right after the candidate: the cue matched an English/number name
    # (服务叫 PostgreSQL, 负责人是 Tom), not a CJK name -> not this signal.
    if end < len(text) and re.match(r"[A-Za-z0-9]", text[end]):
        return False
    if cand.endswith("了"):
        return False
    if len(cand) == 3 and cand[-1] in "的着呢吧吗啊":
        # '负责人是林岚的助理' -> the name is 2 chars '林岚'
        return False
    return not any(p in cand for p in _NON_NAME_PARTS)


def _cjk_name_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) spans of CJK name candidates: a cue (负责人[:：是]? / 由 / 叫 / 名为)
    followed by 2-3 CJK chars that pass _name_candidate_ok, found with _NAME_CUE_RE."""
    out: list[tuple[int, int]] = []
    for cue in _NAME_CUE_RE.finditer(text):
        run = _CJK_RUN_ANY_RE.match(text, cue.end())
        if run is None:
            continue
        full = run.group(0)
        for size in (3, 2):
            if len(full) >= size and _name_candidate_ok(text, cue.end(), cue.end() + size):
                out.append((cue.end(), cue.end() + size))
                break
    return out


def _classified(kind: str, match: re.Match) -> bool:
    """Filter obvious false positives of the coarse regexes."""
    s = match.group(0)
    if kind == "num":
        if s.endswith("%"):
            return True
        if DATE_RE.fullmatch(s):
            return True  # dates carry '-' and are always numbers, even CJK-glued
        if CJK_DATE_RE.fullmatch(s):
            return True  # 二〇二七年五月九日
        if SIGNED_NUM_RE.fullmatch(s) or CJK_NEG_NUM_RE.fullmatch(s):
            # -3 度 / -3.5% / -5 毫秒 / 负三度: a signed quantity is a fact wherever it sits,
            # even when glued to CJK (下限是-3度) or to a number (12-5 -> only with CJK after)
            st, en = match.span()
            before = match.string[st - 1] if st > 0 else ""
            after = match.string[en] if en < len(match.string) else ""
            if s[0] in "+-−" and before and before.isascii() and (before.isalnum() or before == "-"):
                return False  # 'a-3' / '12-5': a range or identifier, not a sign
            if s[0] in "+-−" and after and after.isascii() and after.isalpha():
                return False  # -3x / -5ms: glued ASCII unit, treat like 800ms
            return True
        st, en = match.span()
        before = match.string[st - 1] if st > 0 else ""
        after = match.string[en] if en < len(match.string) else ""
        plain = s.replace(".", "").replace("-", "").isdigit()
        if before and (before.isalnum() or before == "_") and not before.isdigit():
            return False  # inside an identifier like L0 / v2 / M3
        if not plain:
            return True  # dates like 2026-12-20 carry '-' and are always numbers
        # digits directly glued to letters/underscore are unit quantities: 200GB, 800ms, 64K
        if after and (after.isalpha() or after in "_%") and len(s) >= 2:
            return True
        if len(s) == 1:
            # a lone digit directly followed by an ASCII letter (8GB, 5x) is a unit
            # quantity; followed by CJK (2步, 3楼) it is a filler count -> not a fact
            if after and (after.isascii() and (after.isalpha() or after == "_")):
                return True
            if after and not after.isascii() and after not in " 	%.,:：/]})":
                return False
            # a lone digit is a number only as a standalone value ("共 4 项", "= 3"), not in 楼/月/周/个/次...
            nxt = match.string[en] if en < len(match.string) else ""
            prev = match.string[st - 1] if st > 0 else ""
            if nxt and not nxt.isdigit() and nxt not in " \t%.,:：/]})":
                return False
            if prev and not prev.isdigit() and prev not in " \t(=:：,，[{" and prev not in "共约第超":
                return False
        return True
    if kind == "prop":
        if s not in STOP_WORDS and not s.isdigit():
            return True
        return False
    if kind == "cmd":
        return len(s.strip()) > 1 and not s.startswith("--")
    return True


@dataclass
class Signals:
    kinds: list[str] = field(default_factory=list)
    matches: list[str] = field(default_factory=list)
    has_number: bool = False
    has_negation: bool = False

    @property
    def empty(self) -> bool:
        return not self.kinds

    @property
    def primary(self) -> str | None:
        if self.has_negation:
            return "neg"
        for k in ("num", "cond", "dec", "quote", "cmd", "todo", "lesson", "prop"):
            if k in self.kinds:
                return k
        return self.kinds[0] if self.kinds else None


def find_signals(text: str) -> Signals:
    sig = Signals()
    seen: set[tuple[str, int]] = set()
    cjk_name_cue = False
    prop_raw: list[tuple[int, int]] = []  # char spans of raw ASCII prop matches
    for kind, pat in SIGNAL_PATTERNS:
        for m in pat.finditer(text):
            if kind == "prop" and _CJK_NAME_LEAD_RE.match(m.group(0)):
                cjk_name_cue = True  # raw cue match: replaced by validated name spans below
                continue
            if not _classified(kind, m):
                continue
            key = (kind, m.start())
            if key in seen:
                continue
            seen.add(key)
            if kind not in sig.kinds:
                sig.kinds.append(kind)
            sig.matches.append(m.group(0))
            if kind == "prop":
                prop_raw.append(m.span())
            if kind == "num":
                sig.has_number = True
            if kind == "neg":
                sig.has_negation = True
    name_spans = _cjk_name_spans(text)
    if cjk_name_cue and name_spans:
        # an ASCII prop match overlapping a validated name span (名为张伟 -> 为张伟 covers
        # 张伟) is incidental, not a second name
        drop = {i for i, (a, b) in enumerate(prop_raw)
                if any(a <= ns and ne <= b for ns, ne in name_spans)}
        if drop:
            kept_props = [prop_raw[i] for i in range(len(prop_raw)) if i not in drop]
            sig.matches = [text[a:b] for a, b in kept_props]
            if not kept_props and "prop" in sig.kinds:
                sig.kinds.remove("prop")
    for st, en in name_spans:
        if "prop" not in sig.kinds:
            sig.kinds.append("prop")
        sig.matches.append(text[st:en])
    # a number found by another pattern (e.g. inside a path) still counts
    if not sig.has_number:
        for m in NUMBER_RE.finditer(text):
            if _classified("num", m):
                sig.has_number = True
                if "num" not in sig.kinds:
                    sig.kinds.append("num")
                break
    if not sig.has_negation and _NEG_CHAR_RE.search(text):
        sig.has_negation = True
        if "neg" not in sig.kinds:
            sig.kinds.append("neg")
    sig.kinds.sort(key=lambda k: KIND_PRIORITY.get(k, 99))
    return sig


def numbers_in(text: str) -> set[str]:
    return {m.group(0) for m in NUMBER_RE.finditer(text)}


def negations_in(text: str) -> set[str]:
    return {m.group(0) for m in _NEG_CHAR_RE.finditer(text)}


# --------------------------------------------------------------------------- tokenisation helpers
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]")
_CJK_STOP = set("的了是在和与及或就也还都而把被让给对从到向于为以之其这那此该个们吗呢吧啊呀哦嗯么着过得地很挺太更最再又已经将要会能可可以但因所则即")
_FUNCTION_CHARS = set("的了是在和与及或就也还都而把被让给对从到向于为以之其这那此该个们吗呢吧啊呀哦嗯么着过得地很挺太更最再又已经将要会能可可以但因所则即不没")
_PUNCT_RE = re.compile(r"[\s\W_]+", re.UNICODE)


def cjk_words(text: str) -> list[str]:
    return [w for w in _WORD_RE.findall(text) if not (_CJK_RE.match(w) and w in _CJK_STOP)]


def clean_punct(text: str) -> str:
    return _PUNCT_RE.sub("", text)


def short_hash(text: str, n: int = 4) -> str:
    import hashlib
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:n]

# --------------------------------------------------------------------------- line helpers
SPEAKER_RE = re.compile(r"^[ \t]{0,3}([^\s:：]{1,16})[:：][ \t]?")
LIST_RE = re.compile(r"^[ \t]{0,8}(?:[-*+•·▪]|\d+[.)、]|[（(]\d+[）)])\s+")
SENT_END = "。！？!?；;…"
CLOSERS = "”’」』）)】》\"'"
ABBREV_RE = re.compile(r"(?:\b[A-Za-z]{1,6}\.|\.{2,}|e\.g\.|i\.e\.)$")


def display_width(text: str) -> int:
    """Width in terminal cells: CJK / fullwidth = 2, else 1."""
    import unicodedata
    w = 0
    for ch in text:
        w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    return w


def is_structural_line(line: str) -> bool:
    return bool(re.match(r"^\s*(#|```|\||---)", line))


# An ASCII key:value fragment ("region: ap-east-1", "a: 1") is data, not a speaker prefix.
_KV_RE = re.compile(r"^[A-Za-z_][\w.\-]*\s*:\s")


def _speaker_match(line: str) -> re.Match | None:
    """Speaker prefix at the start of `line`, or None for structural lines."""
    if is_structural_line(line):
        return None
    m = SPEAKER_RE.match(line)
    if not m or m.group(1) in ("http", "https", "ftp", "file"):
        return None
    return m


def line_body(line: str) -> str:
    """Strip exactly one speaker prefix for dialogue lines (returns whole line otherwise).
    Never strips when the rest of the line is an ASCII key:value fragment."""
    m = _speaker_match(line)
    if m is None:
        return line
    rest = line[m.end():]
    if _KV_RE.match(rest):
        return line
    return rest


def has_speaker(line: str) -> bool:
    return _speaker_match(line) is not None


# --------------------------------------------------------------------------- segmentation
@dataclass
class Sent:
    line_idx: int        # 0-based index into L0 lines
    start: int           # 0-based char offset in the line
    end: int
    text: str
    sig: Signals


@dataclass
class Group:
    """A run of sentences inside one line that map onto one card."""
    line_idx: int
    start: int
    end: int
    text: str
    sentences: list[Sent]
    speaker: str | None = None


_URL_SPAN_RE = re.compile(r"https?://[^\s，。；、）」』”]+")


def split_sentences(line: str) -> list[tuple[int, int]]:
    """Return (start, end) spans of sentences; never splits inside backticks,
    quotes or URLs (a URL's ? / : ; are not sentence ends). Always covers the
    whole line (concatenation == line)."""
    spans: list[tuple[int, int]] = []
    n = len(line)
    i = 0
    start = 0
    in_tick = False
    in_q = None
    # character positions that belong to a URL: a sentence must not end there
    url_mask = [False] * n
    for m in _URL_SPAN_RE.finditer(line):
        for k in range(m.start(), m.end()):
            url_mask[k] = True
    while i < n:
        ch = line[i]
        if ch == "`":
            in_tick = not in_tick
        elif not in_tick and ch in "「『“‘":
            if in_q is None:
                in_q = ch
            elif in_q == ch:
                in_q = None
        elif ch == "」" or ch == "』" or ch == "”" or ch == "’":
            if in_q is not None and in_q in "「『“‘":
                in_q = None
        if not in_tick and in_q is None and ch in SENT_END and not url_mask[i]:
            j = i + 1
            while j < n and line[j] in SENT_END:
                j += 1
            while j < n and line[j] in CLOSERS:
                j += 1
            spans.append((start, j))
            start = j
            i = j
            continue
        # ASCII '.' terminates only when followed by space/CJK and not an abbreviation
        if not in_tick and in_q is None and ch == "." and i > 0 and not url_mask[i]:
            nxt = line[i + 1] if i + 1 < n else ""
            prev_chunk = line[start:i + 1]
            if (nxt == "" or nxt == " " or _CJK_RE.match(nxt)) and not ABBREV_RE.search(prev_chunk):
                j = i + 1
                while j < n and line[j] in CLOSERS:
                    j += 1
                spans.append((start, j))
                start = j
                i = j
                continue
        i += 1
    if start < n:
        spans.append((start, n))
    # merge whitespace-only trailing pieces into previous span
    out: list[tuple[int, int]] = []
    for s, e in spans:
        if out and not line[s:e].strip():
            out[-1] = (out[-1][0], e)
        else:
            out.append((s, e))
    return out


def _make_sent(line_idx: int, line: str, s: int, e: int) -> Sent:
    body = line[s:e]
    # leading spaces belong to the previous sentence visually; signal on body
    return Sent(line_idx, s, e, body, find_signals(body))


def classify_line(line_idx: int, line: str) -> list[Sent]:
    """Sentence list for a dialogue line (speaker prefix prepended to the first
    sentence so a raw card is self-contained)."""
    spans = split_sentences(line)
    sents = [_make_sent(line_idx, line, s, e) for s, e in spans]
    if sents and has_speaker(line):
        m = SPEAKER_RE.match(line)
        first = sents[0]
        if first.start == m.end() or first.start < m.end():
            first.text = line[:first.end]
            first.sig = find_signals(first.text)
    return sents


# --------------------------------------------------------------------------- card planning
@dataclass
class Plan:
    kind: str
    text: str          # verbatim substring of L0 line text
    line_idx: int      # 0-based
    start: int
    end: int
    sent: Sent
    mandatory: bool = False
    priority: int = 99


LEAD_CONNECTORS = re.compile(r"^[ \t]*(?:但是|不过|而且|另外|此外|同时|因此|所以|然后|并且|而是|可是|以及|但|而|且|也|还|又|再)[，, ]*")
TRAIL_PUNCT = " \t。！？!?；;….,，"


def _has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


def _strip_span(line: str, start: int, end: int) -> tuple[int, int]:
    """Tighten a span: drop the speaker/lead-in prefix (left: connector, or the opening
    clause up to its colon/：), trailing punctuation, and a short trailing lead-in clause
    ('先记着') after the last comma that the fact sentence does not need. Falls back to
    the original span if the tightened text would lose any signal (the card must stay a
    verbatim, complete carrier of its numbers/negations)."""
    orig = line[start:end]
    o = find_signals(orig)
    o_ms = sorted(o.matches)

    def same(t: str) -> bool:
        n = find_signals(t)
        return sorted(n.matches) == o_ms and (n.has_number, n.has_negation) == (o.has_number, o.has_negation)

    # 1) left: trailing punctuation first
    s2, e2 = start, end
    while e2 > s2 and line[e2 - 1] in TRAIL_PUNCT:
        e2 -= 1
    # 2) right: a short trailing lead-in clause after the last comma ('，先记着')
    t = line[s2:e2]
    for sep in ("，", ","):
        idx = t.rfind(sep)
        if idx > 0:
            tail = clean_punct(t[idx + 1:].strip())
            if 2 <= len(tail) <= 6 and all(ch in TRAIL_LEADIN_CHARS for ch in tail):
                cand_e = s2 + idx
                if same(line[s2:cand_e]):
                    e2 = cand_e
                    break
    # 3) left: strip (a) leading connectors, (b) the ASCII speaker prefix ('研发: '),
    #    (c) a lead-in clause ending in a full-width colon ('对齐一下：'), in that order,
    #    repeating while it helps. An ASCII 'key: value' colon is never cut: the value
    #    must stay attached to its key ('region: 2 副本').
    for _ in range(4):
        body = line[s2:e2]
        m = LEAD_CONNECTORS.match(body)
        if m and m.end() < len(body) - 1 and same(body[m.end():]):
            s2 += m.end()
            continue
        sm = SPEAKER_RE.match(body)
        if sm and sm.end() < len(body):
            rest = body[sm.end():]
            # an ASCII 'key: value' fragment ('region: 2 副本') is data, not a speaker prefix
            if not _KV_RE.match(body) and same(rest):
                s2 += sm.end()
                continue
        cut = body.find("：")
        if 0 <= cut <= 16 and same(body[cut + 1:].lstrip()):
            tail_part = body[cut + 1:]
            s2 += cut + 1 + (len(tail_part) - len(tail_part.lstrip()))
            continue
        break
    if s2 >= e2:
        return start, end
    if same(line[s2:e2]):
        return s2, e2
    return start, end


TRAIL_LEADIN_CHARS = set("先记着这么定下回头以后来看一下再说吧")


def _raw_plan(sent: Sent, kind: str, line: str | None = None, tighten: bool = True) -> Plan:
    st, en = sent.start, sent.end
    if tighten and line is not None:
        st, en = _strip_span(line, st, en)
    text = line[st:en] if line is not None else sent.text
    sig = find_signals(text)
    return Plan(kind=kind, text=text, line_idx=sent.line_idx, start=st, end=en,
                sent=sent, mandatory=sig.has_number or sig.has_negation,
                priority=KIND_PRIORITY.get(kind, 99))


def _gist_text(text: str, max_words: int = 14) -> str:
    """Best-effort gist: a short verbatim slice of `text` holding the most distinct
    content words. Candidate slices are runs of whole clauses cut at punctuation /
    whitespace boundaries, so any candidate (and the returned gist) is a verbatim
    substring of `text`. Returns '' when nothing useful."""
    spans = [(m.start(), m.end()) for m in _CLAUSE_RE.finditer(text)]
    if not spans:
        return ""
    cands: list[str] = []
    i = 0
    while i < len(spans):
        # a run of ASCII clauses ("region", "ap-east-1") is one candidate; the
        # slice from the first to the last clause keeps the source's own separators
        if text[spans[i][0]:spans[i][1]].isascii():
            j = i
            while j + 1 < len(spans) and text[spans[j + 1][0]:spans[j + 1][1]].isascii() \
                    and text[spans[j][1]:spans[j + 1][0]].strip() == "":
                j += 1
            cands.append(text[spans[i][0]:spans[j][1]])
            i = j + 1
            continue
        c = text[spans[i][0]:spans[i][1]]
        if len(c) >= 2:
            cands.append(c)
        i += 1
    scored = []
    for c in cands:
        if not _is_verbatim(c, text):
            continue
        words = cjk_words(c)
        if len(set(words)) < 2:
            continue
        # prefer clauses that are not pure stopword runs and are not too long
        score = len(set(words)) - (len(c) / 400.0)
        scored.append((score, -len(c), c))
    if not scored:
        return ""
    scored.sort(reverse=True)
    return scored[0][2]


def _is_verbatim(candidate: str, source: str) -> bool:
    """A card text must be a verbatim substring of its source L0 line (or lines)."""
    return bool(candidate) and candidate in source


def _trailing_clause(text: str) -> str:
    """Verbatim trailing clause (after the last comma-like separator), <= 12 chars."""
    idx = max(text.rfind(c) for c in "，,；;：:")
    tail = text[idx + 1:].rstrip("。！？!?；;… ") if idx >= 0 else ""
    if 2 <= len(clean_punct(tail)) <= 12:
        return tail
    return ""


def plan_line(line_idx: int, line: str, structure: str) -> list[Plan]:
    """Plan cards for a single L0 line.

    structure: 'dialogue' | 'para' | 'list' | 'code' | 'blank'
    Every character of `line` is covered by exactly one plan (raw / gist / ptr);
    plans are meant to be fed to `finalize_plans` which turns gists into either
    a verbatim gist card or a pointer-only drop.
    """
    if structure == "blank" or not line.strip():
        e = len(line)
        s = Sent(line_idx, 0, e, line, find_signals(line))
        return [Plan("ptr", line, line_idx, 0, e, s, priority=KIND_PRIORITY["ptr"])]

    if structure == "code":
        s = Sent(line_idx, 0, len(line), line, find_signals(line))
        kind = s.sig.primary or "ptr"
        return [_raw_plan(s, kind, line=None, tighten=False)]

    sents = classify_line(line_idx, line)
    if not sents:
        e = len(line)
        s = Sent(line_idx, 0, e, line, Signals())
        return [Plan("ptr", line, line_idx, 0, e, s, priority=KIND_PRIORITY["ptr"])]

    n = len(sents)
    hard = [bool(s.sig.primary) for s in sents]
    # long segments keep the opening/closing window as gist; the middle is ptr
    if n <= (10 if structure in ("dialogue", "list") else 8) or n > 160:
        window = 0
    else:
        window = 2 if structure in ("dialogue", "list") else 1

    plans: list[Plan] = []
    for i, s in enumerate(sents):
        if hard[i]:
            # tighten the fact sentence itself (strip the speaker/lead-in prefix, trailing
            # lead-in clause) - exact-signal-preserving, so the card stays verbatim + complete
            plans.append(_raw_plan(s, s.sig.primary, line, tighten=True))
            continue
        if window and (i < window or i >= n - window):
            txt = s.text
            if i > 0:
                st, en = _strip_span(line, s.start, s.end)
                txt = line[st:en]
            plans.append(Plan("gist", txt, line_idx, s.start, s.end, s, priority=KIND_PRIORITY["gist"]))
        else:
            plans.append(Plan("ptr", s.text, line_idx, s.start, s.end, s, priority=KIND_PRIORITY["ptr"]))

    absorb_delims = set(",，、;；:")
    i = 0
    while i < len(plans):
        p = plans[i]
        if p.mandatory:
            # absorb comma-separated neighbours in the SAME line; stop at a
            # sentence that itself carries a signal, never cross sentence end
            while i + 1 < len(plans) and not plans[i + 1].mandatory and not plans[i + 1].sent.sig.primary:
                q = plans[i + 1]
                gap = line[p.end:q.start]
                if gap and all(ch in absorb_delims or ch.isspace() for ch in gap):
                    p.end = q.end
                    p.text = line[p.start:p.end]
                    plans.pop(i + 1)
                else:
                    break
            while i - 1 >= 0 and not plans[i - 1].mandatory and not plans[i - 1].sent.sig.primary:
                q = plans[i - 1]
                gap = line[q.end:p.start]
                if gap and all(ch in absorb_delims or ch.isspace() for ch in gap):
                    p.start = q.start
                    p.text = line[p.start:p.end]
                    plans.pop(i - 1)
                    i -= 1
                else:
                    break
        i += 1
    return plans


def _finalize_group(plans: list[Plan], lines: list[str]) -> None:
    """In place: gists -> verbatim card (if they keep their signals) or ptr;
    pointers -> gist card when most content words can be kept, else ptr."""
    for p in plans:
        sig = find_signals(p.text)
        p.mandatory = sig.has_number or sig.has_negation
        if p.kind == "gist":
            if p.mandatory:
                p.kind = "num" if sig.has_number else "neg"
                p.priority = KIND_PRIORITY[p.kind]
                continue
            g = _gist_text(p.text)
            if not g:
                p.kind = "ptr"
                p.priority = KIND_PRIORITY["ptr"]
            else:
                p.text = g
        elif p.kind == "ptr":
            if p.mandatory:
                p.kind = "num" if sig.has_number else "neg"
                p.priority = KIND_PRIORITY[p.kind]
                continue
            words = cjk_words(p.text)
            all_chars = clean_punct(p.text)
            if len(words) <= 3:
                continue  # tiny fragment: inherits its group pointer
            core = [w for w in words if not (len(w) == 1 and w in _FUNCTION_CHARS)]
            # keep a gist only if the clause encodes a real proportion of the
            # sentence (a sentence that is just "a bit of filler" is a drop)
            distinct_chars = {c for c in all_chars if c not in _FUNCTION_CHARS}
            if len(core) >= 3 and len(all_chars) >= 8 and len(distinct_chars) / max(1, len(all_chars)) >= 0.75:
                g = _gist_text(p.text)
                if g and _is_verbatim(g, p.text) and len(g) <= 0.7 * len(p.text) and len(g) >= 4 \
                        and clean_punct(g) != all_chars \
                        and len(clean_punct(g)) / max(1, len(all_chars)) >= 0.35:
                    p.kind = "gist"
                    p.text = g
                    p.priority = KIND_PRIORITY["gist"]
                else:
                    p.kind = "ptr"
        # last line of defence: a card text that is not verbatim in its source line
        # would be rejected by verify_lossless; drop the non-verbatim card entirely
        # (text="" -> filtered out by finalize_plans; a mandatory one must never
        # get here, so this only ever catches a gist bug)
        if p.kind != "ptr" and not p.mandatory and lines and p.line_idx < len(lines) \
                and not _is_verbatim(p.text, lines[p.line_idx]):
            p.text = ""


def finalize_plans(plans: list[Plan], lines: list[str]) -> list[Plan]:
    """Cross-line continuation absorption, then gist/ptr finalization."""
    out: list[Plan] = []
    i = 0
    while i < len(plans):
        p = plans[i]
        if p.mandatory and i + 1 < len(plans) and not plans[i + 1].mandatory:
            q = plans[i + 1]
            ql = lines[q.line_idx]
            pl = lines[p.line_idx]
            ok_len = len(pl) + len(ql) <= 160
            if ok_len and q.line_idx == p.line_idx and q.start >= p.end and pl[p.end:q.start].strip() == "":
                merged = Plan(p.kind, pl[p.start:q.end], p.line_idx, p.start, q.end, p.sent,
                              mandatory=True, priority=p.priority)
                out.append(merged)
                i += 2
                continue
            if ok_len and q.line_idx == p.line_idx + 1 and has_speaker(ql) and has_speaker(pl):
                pm, qm = SPEAKER_RE.match(pl), SPEAKER_RE.match(ql)
                body_start = qm.end()
                if pm.group(1) == qm.group(1) and q.start <= body_start + 1 and p.start <= pm.end() + 1:
                    body_next = ql[body_start:]
                    if _has_cjk(pl[pm.end():]) and _has_cjk(body_next) and \
                            body_next.lstrip().startswith(("而且", "并且", "同时", "另外", "但", "而", "也", "还", "再")):
                        merged = Plan(p.kind, p.text + "\n" + body_next, p.line_idx, p.start, len(body_next), p.sent,
                                      mandatory=True, priority=p.priority)
                        merged.end = q.end
                        out.append(merged)
                        i += 2
                        continue
        out.append(p)
        i += 1
    _finalize_group(out, lines)
    return [p for p in out if p.text]


# --------------------------------------------------------------------------- document planning
def line_structure(lines: list[str], i: int) -> str:
    """'fence' | 'code' | 'heading' | 'dialogue' | 'list' | 'table' | 'para' | 'blank'."""
    line = lines[i]
    stripped = line.strip()
    if not stripped:
        return "blank"
    if stripped.startswith("```"):
        return "fence"
    if in_code_block(lines, i):
        return "code"
    if has_speaker(line):
        return "dialogue"
    if stripped.startswith("|"):
        return "table"
    if LIST_RE.match(line):
        return "list"
    if stripped.startswith("#"):
        return "heading"
    return "para"


def in_code_block(lines: list[str], i: int) -> bool:
    """True if line i is inside a ``` fenced block (fence lines excluded)."""
    fences = 0
    for j in range(i):
        if lines[j].strip().startswith("```"):
            fences += 1
    return fences % 2 == 1


def plan_document(text: str) -> tuple[list[Plan], list[str]]:
    """Plan cards for the whole document. Returns (final plans in doc order, l0_lines)."""
    l0_lines = text.split("\n")
    plans: list[Plan] = []
    for i, line in enumerate(l0_lines):
        st = line_structure(l0_lines, i)
        if st == "code":
            sent = Sent(i, 0, len(line), line, find_signals(line))
            if sent.sig.empty:
                continue  # pointer-only line: implicit, not indexed
            kind = sent.sig.primary
            plans.append(Plan(kind, line, i, 0, len(line), sent,
                              mandatory=sent.sig.has_number or sent.sig.has_negation,
                              priority=KIND_PRIORITY.get(kind, 99)))
            continue
        if st in ("fence", "heading", "table"):
            st = "para"
        if st == "blank":
            continue
        plans.extend(plan_line(i, line, st))
    raw = finalize_plans(plans, l0_lines)

    # ---- cross-line continuation absorption: a mandatory carrier on the last
    # line of a turn absorbs the first non-signal card of the next (same-speaker)
    # line when that card is the line's opening body and starts with a continuation
    # word. Only ONE card is merged (the absorbed plan is removed from `raw`), so the
    # absorbed L0 text never produces a second card.
    merged: list[Plan] = []
    i = 0
    while i < len(raw):
        p = raw[i]
        if p.mandatory and i + 1 < len(raw):
            q = raw[i + 1]
            if q.line_idx == p.line_idx + 1 and not q.mandatory and q.sent.sig.empty \
                    and q.kind not in ("num", "neg") and q.kind != "ptr":
                pl, ql = l0_lines[p.line_idx], l0_lines[q.line_idx]
                pm, qm = SPEAKER_RE.match(pl), SPEAKER_RE.match(ql)
                if pm and qm and pm.group(1) == qm.group(1) and q.start <= qm.end() + 1:
                    body_next = ql[qm.end():]
                    if _has_cjk(pl[pm.end():]) and _has_cjk(body_next) and \
                            body_next.lstrip().startswith(("而且", "并且", "同时", "另外", "但", "而", "也", "还", "再", "对此", "此外")) \
                            and len(p.text) + len(body_next) <= 60:
                        merged.append(Plan(p.kind, p.text + "\n" + body_next.strip(), p.line_idx, p.start, len(body_next),
                                           p.sent, mandatory=True, priority=p.priority))
                        i += 2
                        continue
        merged.append(p)
        i += 1
    return merged, l0_lines


# --------------------------------------------------------------------------- L2 index builder
# One-letter kind marker so every L2 row says what it is (R4: bare "<seq>." carried no meaning)
KIND_LETTER = {
    "num": "n", "neg": "g", "cond": "c", "dec": "d", "quote": "q", "cmd": "m", "todo": "t",
    "lesson": "l", "prop": "p", "gist": "s", "ptr": "x",
}


def index_prefix(seq: int, kind: str) -> str:
    """Compact row marker `<seq>.<kind-letter>` (e.g. `12.n`). The seq resolves to the L1 card;
    the letter says what kind of fact it is without costing a full word."""
    return f"{seq}.{KIND_LETTER.get(kind, '?')}"


def _oneline(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\t", " ")).strip()


def _head_text(text: str) -> str:
    """Semantic head of a card for its L2 row: the card text without its speaker prefix,
    single line. Verbatim content of the card (so the row still reads like the fact)."""
    return _oneline(line_body(text.split("\n")[0]) if text.startswith(" ") else line_body(text))


def row_head(text: str, cap: int) -> str:
    """Head of `text` that fits in `cap` chars (0 = no head). Never splits an ASCII token:
    when truncation is needed and the cut lands inside an ASCII word the token is dropped
    (the ellipsis marks the cut)."""
    if cap <= 0:
        return ""
    s = _oneline(text).strip("，,。；;：: ")
    if len(s) <= cap:
        return s
    if cap < 2:
        return s[:cap]
    cut = cap - 1
    body = s[:cut]
    nxt = s[cut:cut + 1]
    prev = body[-1:] if body else ""
    if prev.isascii() and prev.isalnum() and nxt and nxt.isascii() and nxt.isalnum():
        # cut landed inside an ASCII word: back off to the word start
        j = len(body)
        while j > 0 and body[j - 1].isascii() and (body[j - 1].isalnum() or body[j - 1] in "_./-"):
            j -= 1
        body = body[:j]
        if not body.strip():
            return ""  # the very first token is longer than the cap: no head
    return body.rstrip(" ,;:：，；、") + "…"


def index_row_text(seq: int, kind: str, text: str, short_len: int | None = None) -> str:
    """Row text `<seq>.<kind-letter> <head>`, at most 40 chars, single line. short_len = max
    head chars (None -> as much as fits, 0 -> marker only)."""
    base = index_prefix(seq, kind)
    cap = max(0, 40 - len(base) - 1)
    if short_len is not None:
        cap = min(cap, max(0, short_len))
    head = row_head(_head_text(text), cap)
    return (base + " " + head) if head else base


# Range index fallback: when the per-card mandatory marker floor exceeds the budget,
# consecutive mandatory seqs are grouped into `<start>-<end>.<kind-letter>` rows.
# Mixed-kind groups use `*`. Larger groups (16/32) are only tried for non-tiny budgets;
# below RANGE_ESCALATION_MIN_BUDGET we keep the 8-card resolution and report index_fits=false.
RANGE_GROUP_SIZES = (8, 16, 32)
RANGE_ESCALATION_MIN_BUDGET = 200


def _range_index_rows(by_seq: dict[int, dict], chosen: set[int], group_size: int) -> tuple[list[dict], str]:
    """Build range rows for consecutive mandatory seqs in chunks of at most group_size."""
    rows: list[dict] = []
    seqs = sorted(chosen)
    i = 0
    while i < len(seqs):
        j = i
        while j + 1 < len(seqs) and seqs[j + 1] == seqs[j] + 1:
            j += 1
        run = seqs[i:j + 1]
        for k in range(0, len(run), group_size):
            chunk = run[k:k + group_size]
            start, end = chunk[0], chunk[-1]
            kinds = {by_seq[q]["kind"] for q in chunk}
            if len(kinds) == 1:
                kind = next(iter(kinds))
                letter = KIND_LETTER.get(kind, "?")
            else:
                kind = "*"
                letter = "*"
            rows.append({
                "seq": start,
                "kind": kind,
                "text": f"{start}-{end}.{letter}",
                "pointer": by_seq[start]["pointer"],
            })
        i = j + 1
    return rows, "\n".join(r["text"] for r in rows)


def build_index(cards: list[dict], max_chars: int, mandatory_seq: set[int] | None = None,
                min_short: int = 10) -> tuple[list[dict], str, list[int]]:
    """Select cards for the L2 index.

    cards: [{seq, kind, text, pointer, ...}] in doc order.
    Returns (index_rows, index_text, dropped_seqs).

    Budget-aware (R4):
      1. every card in mandatory_seq gets a marker-only row `<seq>.<kind-letter>` first;
         if that per-card floor exceeds max_chars, consecutive mandatory seqs are
         compressed into range rows `<start>-<end>.<kind-letter>` (same-kind letter or
         `*` when mixed), starting at 8 cards per range and trying 16/32 only when the
         budget is not tiny. If even the coarsest range floor exceeds max_chars, the
         floor wins and the caller reports index_fits=false honestly. L1 cards are never
         touched: L2 is an index, not the source of truth.
      2. optional cards are not added: they stay in L1 and are reachable via recall.
      3. when the per-card floor fits, the existing format is unchanged: leftover budget
         buys a verbatim semantic head (card text minus speaker prefix), assigned
         round-robin one char at a time in priority order (mandatory by kind, then
         optional by kind) so every row present gets something before any row is
         lengthened further. Heads are returned verbatim (possibly + '…').
      4. rows are emitted sorted by seq; index_text is their newline join (<= max_chars
         whenever the marker/range floor itself is <= max_chars).
    """
    mandatory_seq = set(mandatory_seq or ())
    by_seq = {c["seq"]: c for c in cards}
    chosen: set[int] = set(mandatory_seq & set(by_seq))
    max_head = {s: max(0, 40 - len(index_prefix(s, by_seq[s]["kind"])) - 1) for s in by_seq}

    def render(head: dict[int, int]) -> str:
        return "\n".join(index_row_text(s, by_seq[s]["kind"], by_seq[s]["text"], head.get(s, 0))
                         for s in sorted(chosen))

    head = {s: 0 for s in chosen}
    # optional cards: nothing is added here (a 2000-card document has ~1800 optional cards
    # whose markers alone would blow a 1000-char budget; adding them one by one with a
    # full re-render is O(n^2)). The mandatory marker floor + semantic heads are what the
    # index is for; optional cards stay in L1 and are reachable via recall.
    floor_text = render(head)
    if len(floor_text) > max_chars and chosen:
        rows: list[dict] = []
        index_text = floor_text
        for group_size in RANGE_GROUP_SIZES:
            if group_size > RANGE_GROUP_SIZES[0] and max_chars < RANGE_ESCALATION_MIN_BUDGET:
                break
            rows, index_text = _range_index_rows(by_seq, chosen, group_size)
            if len(index_text) <= max_chars:
                break
        return rows, index_text, [s for s in by_seq if s not in chosen]
    _add_semantic_heads(by_seq, chosen, mandatory_seq, max_chars, max_head, head, render)
    index_text = render(head)
    # defensive: the per-step accounting above must keep the bound; if a row text ever
    # renders longer than its predicted length, fall back to marker-only rows
    while len(index_text) > max_chars and any(head.values()):
        for s in head:
            head[s] = 0
        index_text = render(head)
    rows = [{"seq": s, "kind": by_seq[s]["kind"],
             "text": index_row_text(s, by_seq[s]["kind"], by_seq[s]["text"], head.get(s, 0)),
             "pointer": by_seq[s]["pointer"]} for s in sorted(chosen)]
    return rows, index_text, [s for s in by_seq if s not in chosen]


def _add_semantic_heads(by_seq: dict[int, dict], chosen: set[int], mandatory_seq: set[int],
                        max_chars: int, max_head: dict[int, int], head: dict[int, int],
                        render) -> None:
    """Raise head lengths within max_chars. Rows are visited round-robin in priority
    order (mandatory first, then by kind, then seq); each row gets the largest head
    whose rendered row length still fits the remaining budget. Lengths are tracked
    exactly (len of the rendered row text), so the total never exceeds max_chars while
    any head is being added."""
    if not chosen:
        return
    rows_head = {s: _head_text(by_seq[s]["text"]) for s in chosen}
    order = sorted(chosen, key=lambda s: (0 if s in mandatory_seq else 1,
                                          KIND_PRIORITY.get(by_seq[s]["kind"], 99), s))

    def rendered_len(s: int, n: int) -> int:
        return len(index_row_text(s, by_seq[s]["kind"], by_seq[s]["text"], n))

    row_len = {s: rendered_len(s, head[s]) for s in chosen}
    total = sum(row_len.values()) + (len(chosen) - 1)  # newlines between rows
    progressed = True
    while progressed:
        progressed = False
        for s in order:
            if not rows_head[s] or head[s] >= max_head[s]:
                continue
            lo, hi, best = head[s] + 1, max_head[s], head[s]
            while lo <= hi:
                mid = (lo + hi) // 2
                if total + rendered_len(s, mid) - row_len[s] <= max_chars:
                    best = mid
                    lo = mid + 1
                else:
                    hi = mid - 1
            if best > head[s]:
                total += rendered_len(s, best) - row_len[s]
                head[s] = best
                row_len[s] = rendered_len(s, best)
                progressed = True


def cc_tokens(text: str) -> list[str]:
    """Fact tokens carried by a card: numbers and negation words (in text order)."""
    found: list[tuple[int, str]] = []
    for m in NUMBER_RE.finditer(text):
        if _classified("num", m):
            found.append((m.start(), m.group(0)))
    for m in re.finditer(r"不需要|不要|不能|不可|不得|不会|不是|没有|不要|禁止|勿|别|无|非|不|没", text):
        found.append((m.start(), m.group(0)))
    found.sort()
    return [t for _, t in found]


def _truncate_tokens(toks: list[str], limit: int) -> str:
    """Longest prefix of tokens joined by spaces that fits in `limit` chars."""
    out = ""
    for t in toks:
        cand = (out + " " + t).strip()
        if len(cand) > limit:
            break
        out = cand
    return out


# --------------------------------------------------------------------------- engine
POINTER_RE = re.compile(r"^p▸([0-9a-f]{12})#L(\d+)(?:-L?(\d+))?$")


def make_pointer(doc_id: str, start_line: int, end_line: int) -> str:
    """1-based inclusive L0 line range."""
    if end_line < start_line:
        end_line = start_line
    return f"p▸{doc_id}#L{start_line}-{end_line}"


def parse_pointer(pointer: str) -> tuple[str, int, int] | None:
    m = POINTER_RE.match(pointer or "")
    if not m:
        return None
    a = int(m.group(2))
    b = int(m.group(3) or a)
    return m.group(1), a, b


def l0_record_lines(l0_text: str) -> list[str]:
    """L0 file text -> list of stored lines (without the `<n>\t` prefix)."""
    out = []
    for i, raw in enumerate(l0_text.split("\n"), start=1):
        # stored format: f"{n}\t{line}"; line itself never contains \n or \r
        prefix = f"{i}\t"
        if raw.startswith(prefix):
            out.append(raw[len(prefix):])
        else:
            out.append(raw)
    return out


def l0_lines_from_disk(doc_id: str, home=None) -> list[str] | None:
    p = fc.l0_dir(home) / f"{doc_id}.txt"
    if not p.exists():
        return None
    return l0_record_lines(p.read_text(encoding="utf-8"))


@dataclass
class CompressResult:
    doc_id: str
    input_chars: int
    input_tokens: int
    index_chars: int
    index_tokens: int
    cards_count: int
    kept_hard_count: int
    dropped_count: int
    l0_path: str
    l1_path: str
    l2_path: str
    ratio_chars: float | None
    ratio_tokens: float | None
    mandatory_count: int = 0
    lines: int = 0
    dropped_cards: int = 0
    dropped_segments: int = 0
    dropped_meaning: str = ""
    index_mode: str = "cards"

    def as_dict(self) -> dict:
        d = self.__dict__.copy()
        d["ratio_chars"] = round(self.ratio_chars, 2) if self.ratio_chars is not None else None
        d["ratio_tokens"] = round(self.ratio_tokens, 2) if self.ratio_tokens is not None else None
        return d


def compress_text(raw_text: str, source_path: str | None = None, max_index_chars: int = 1000,
                  home=None) -> CompressResult:
    home = home or fc.data_home()
    fc.ensure_dirs(home)
    raw_sha = fc.sha256_bytes(raw_text.encode("utf-8"))
    text = fc.normalize_eol(raw_text)
    doc_id = fc.doc_id_for(text)
    l0_lines = text.split("\n")

    # ---- plan cards
    plans, _ = plan_document(text)
    all_cards: list[dict] = []
    for p in plans:
        if p.kind == "ptr":
            continue  # pointer-only drop: implicit (L0 slice by line range), never indexed
        n_lines = p.text.count("\n")
        all_cards.append({"seq": 0, "kind": p.kind, "text": p.text,
                          "pointer": make_pointer(doc_id, p.line_idx + 1, p.line_idx + 1 + n_lines)})

    # ---- dedupe: gist cards only. A gist is a verbatim clause with no unique
    # fact; when the same clause was already kept, the later copy is not stored
    # again (its L0 text stays byte-exact recoverable by line range).
    seen_gist: dict[str, int] = {}
    deduped: list[dict] = []
    dup_gist = 0
    for c in all_cards:
        if c["kind"] == "gist":
            key = clean_punct(c["text"])
            if key in seen_gist:
                dup_gist += 1
                continue
            seen_gist[key] = 1
        deduped.append(c)

    # ---- word-level repetition: a mandatory carrier that has no unique fact of
    # its own (no unique number token, no unique negation word) and whose
    # verbatim text was already kept as a card is not stored again; the first
    # occurrence keeps the full text. Carriers with unique facts are all kept.
    # NOTE: the drop is by TEXT, independent of line: verify's coverage check accepts an
    # exact-twin card at another line for a repeated sentence (the dedupe rule in
    # _covered_at_line), so dropping a repeat never creates an uncovered token.
    tok_owner: dict[str, int] = {}
    for i, c in enumerate(deduped):
        for t in cc_tokens(c["text"]):
            tok_owner[t] = i if t not in tok_owner else -1
    seen_mand: set[str] = set()
    cards: list[dict] = []
    dup_mand = 0
    for i, c in enumerate(deduped):
        sig = find_signals(c["text"])
        # a hard fact is a number or a negation; dec/todo/prop cards are kept in
        # L1 verbatim and get index priority, but cannot force the L2 budget.
        c["mandatory"] = sig.has_number or sig.has_negation or ("cond" in sig.kinds)
        if c["mandatory"]:
            unique = [t for t in cc_tokens(c["text"]) if tok_owner.get(t) == i]
            if not unique and c["text"] in seen_mand:
                dup_mand += 1
                continue
            seen_mand.add(c["text"])
        c["seq"] = len(cards) + 1
        cards.append(c)
    for c in cards:
        c.pop("_line", None)

    mandatory = {c["seq"] for c in cards if c["mandatory"]}
    hard_kinds = {"num", "neg", "cond", "dec", "quote", "cmd", "todo", "lesson", "prop"}
    kept_hard = sum(1 for c in cards if c["kind"] in hard_kinds)
    ptr_segments = sum(1 for p in plans if p.kind == "ptr")
    # honest drop accounting: dropped_cards = cards that never made it into L1
    # (deduped gist copies + deduped mandatory repeats); dropped_segments = L0
    # pieces that were folded into a pointer instead of a card. The legacy
    # dropped_count = dropped_cards + dropped_segments (what the DB column always held).
    dropped_cards = dup_gist + dup_mand
    dropped_segments = ptr_segments
    dropped = dropped_cards + dropped_segments
    dropped_meta = {
        "dropped_cards": dropped_cards,
        "dropped_segments": dropped_segments,
        "dropped_meaning": ("dropped_cards = cards that never made it into L1 (deduped gists + "
                            "repeated mandatory carriers); dropped_segments = L0 pieces folded into a "
                            "pointer; dropped_count (legacy/DB) = dropped_cards + dropped_segments. "
                            "Dropped text is still byte-exact recoverable from L0 via pointers."),
    }

    # ---- L2 index
    if text == "":
        index_rows, index_text, _ = [], "", []
        index_mode = "cards"
    else:
        index_rows, index_text, _ = build_index(cards, max_index_chars, mandatory)
        index_mode = "ranges" if any("-" in r["text"].split(".", 1)[0] for r in index_rows) else "cards"

    # ---- persist L0 / L1 / L2
    l0_path = fc.l0_dir(home) / f"{doc_id}.txt"
    l1_path = fc.l1_dir(home) / f"{doc_id}.json"
    l2_path = fc.l2_dir(home) / f"{doc_id}.jsonl"
    l0_text = "".join(f"{i}\t{ln}\n" for i, ln in enumerate(l0_lines, start=1))
    # drop the extra trailing newline for empty final line handling: split("\n") of
    # l0_text yields exactly the stored lines plus '' at the end only if the
    # original ended with \n, which a record format cannot distinguish - fine.
    fc.atomic_write_text(l0_path, l0_text)
    l1_text = json.dumps(cards, ensure_ascii=False, indent=None)
    fc.atomic_write_text(l1_path, l1_text)
    # expected-card manifest (R1): pins the exact L1 cards that were produced. verify_lossless
    # compares the on-disk L1 sha256 + card count against it, so dropping ANY card (even a
    # non-mandatory gist/dec/todo/prop, even with seqs renumbered) is a manifest mismatch.
    manifest = {
        "doc_id": doc_id,
        "card_count": len(cards),
        "cards_sha256": fc.sha256_text(l1_text),
        # signals_digest: sha256 over the doc's required-token table (every non-prop
        # signal occurrence, in L0 order): pins the signals the cards had to cover
        "signals_digest": fc.sha256_text("\n".join(
            f"{ln}\t{kind}\t{tok}\t{pos}" for ln, kind, tok, pos in signal_token_spans(l0_lines))),
        "engine_version": ENGINE_VERSION,
    }
    fc.atomic_write_text(fc.l1_manifest_path(doc_id, home),
                         json.dumps(manifest, ensure_ascii=False, indent=None, sort_keys=True))
    l2_text = index_text
    fc.atomic_write_text(l2_path, l2_text)

    # ---- DB (idempotent replace)
    input_tokens = fc.count_tokens(text)
    index_tokens = fc.count_tokens(index_text)
    conn = fc.connect(fc.db_path(home))
    try:
        with conn:
            conn.execute("DELETE FROM cards WHERE doc_id=?", (doc_id,))
            conn.execute("DELETE FROM index_rows WHERE doc_id=?", (doc_id,))
            conn.executemany("INSERT INTO cards(doc_id, seq, kind, text, pointer) VALUES(?,?,?,?,?)",
                             [(doc_id, c["seq"], c["kind"], c["text"], c["pointer"]) for c in cards])
            conn.executemany("INSERT INTO index_rows(doc_id, seq, text, pointer) VALUES(?,?,?,?)",
                             [(doc_id, r["seq"], r["text"], r["pointer"]) for r in index_rows])
            conn.execute(
                "INSERT INTO documents(id, sha256, source_path, chars, token_count, created_at, raw_sha256, raw_chars,"
                " l0_sha256, l1_sha256, index_chars, index_tokens, cards_count, kept_hard_count, dropped_count,"
                " token_backend, max_index_chars, engine_version)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(id) DO UPDATE SET sha256=excluded.sha256, source_path=excluded.source_path,"
                " chars=excluded.chars, token_count=excluded.token_count, raw_sha256=excluded.raw_sha256,"
                " raw_chars=excluded.raw_chars, l0_sha256=excluded.l0_sha256, l1_sha256=excluded.l1_sha256,"
                " index_chars=excluded.index_chars, index_tokens=excluded.index_tokens,"
                " cards_count=excluded.cards_count, kept_hard_count=excluded.kept_hard_count,"
                " dropped_count=excluded.dropped_count, token_backend=excluded.token_backend,"
                " max_index_chars=excluded.max_index_chars, engine_version=excluded.engine_version",
                (doc_id, fc.sha256_text(text), source_path, len(text), input_tokens, fc.now_iso(), raw_sha,
                 len(raw_text), fc.sha256_text(l0_text), fc.sha256_text(l1_text), len(index_text), index_tokens,
                 len(cards), kept_hard, dropped, fc.token_backend(), max_index_chars, ENGINE_VERSION))
        # append to the global L2 index (idempotent: one line per doc). The path is
        # stored relative to the store dir (L2/<id>.jsonl) so two fresh homes
        # produce a byte-identical index.jsonl.
        fc.append_jsonl(fc.l2_dir(home) / "index.jsonl",
                        json.dumps({"doc_id": doc_id, "chars": len(text), "index_chars": len(index_text),
                                    "path": f"L2/{doc_id}.jsonl"}, ensure_ascii=False))
    finally:
        conn.close()

    # a non-positive index means nothing was compressed: no ratio exists -> None
    # (JSON null), never float("inf") which serialises as the invalid JSON `Infinity`
    ratio_chars = (len(text) / len(index_text)) if index_text and text else None
    ratio_tokens = (input_tokens / index_tokens) if index_tokens and input_tokens else None
    return CompressResult(doc_id=doc_id, input_chars=len(text), input_tokens=input_tokens,
                          index_chars=len(index_text), index_tokens=index_tokens, cards_count=len(cards),
                          kept_hard_count=kept_hard, dropped_count=dropped, l0_path=str(l0_path),
                          l1_path=str(l1_path), l2_path=str(l2_path), ratio_chars=ratio_chars,
                          ratio_tokens=ratio_tokens, mandatory_count=len(mandatory), lines=len(l0_lines),
                          index_mode=index_mode, **dropped_meta)
