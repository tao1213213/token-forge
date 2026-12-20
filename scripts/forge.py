#!/usr/bin/env python3
"""token-forge rule/lesson feedback loop.

Errors, lessons and successes are raw material:
  lesson add    -> store lesson -> distill a one-line imperative rule -> self-test the rule's
                   pattern against the rule text itself -> active (hit) | candidate (miss)
  rule check    -> match an error text against active rules (exit 0 hit / 1 miss), hits += 1
  hit-test      -> replay stored lessons against active rules, report hit-rate; a rule that
                   fails its own text is demoted to candidate
  rule add/list/retire/rollback, status, export/import -> lifecycle + JSON review

Stdlib only (sqlite3/json/re/hashlib). State lives in
  $TOKEN_FORGE_HOME/store/forge.db   (default ~/.qoder-cn/data/token-forge)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# --------------------------------------------------------------------------
# Shared contract: prefer forge_common, else a local compatible fallback.
# --------------------------------------------------------------------------
try:  # pragma: no cover - depends on sibling worker presence
    import forge_common  # type: ignore
except ImportError:  # pragma: no cover
    forge_common = None  # type: ignore

_FALLBACK_SCHEMA = """
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    kind TEXT NOT NULL,
    rule_id INTEGER,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rules (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    version INTEGER NOT NULL,
    text TEXT NOT NULL,
    source_lesson INTEGER,
    state TEXT NOT NULL,
    hits INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    pattern TEXT NOT NULL DEFAULT '',
    norm_text TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS documents (id TEXT PRIMARY KEY, sha256 TEXT, source_path TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS cards (doc_id TEXT, seq INTEGER, kind TEXT, text TEXT, pointer TEXT);
CREATE TABLE IF NOT EXISTS index_rows (doc_id TEXT, seq INTEGER, text TEXT, pointer TEXT);
CREATE TABLE IF NOT EXISTS recall_stats (id INTEGER PRIMARY KEY AUTOINCREMENT, doc_id TEXT, query TEXT,
    seq INTEGER, hit INTEGER, exact INTEGER, created_at TEXT);
CREATE TABLE IF NOT EXISTS rule_hits (id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id INTEGER, text TEXT,
    created_at TEXT);
CREATE TABLE IF NOT EXISTS rollbacks (id INTEGER PRIMARY KEY AUTOINCREMENT, target_version INTEGER,
    retired INTEGER, created_at TEXT);
"""


def _fallback_home() -> Path:
    env = os.environ.get("TOKEN_FORGE_HOME")
    return Path(env).expanduser() if env else Path.home() / ".qoder-cn" / "data" / "token-forge"


def _fallback_db_path() -> Path:
    return _fallback_home() / "store" / "forge.db"


def _fallback_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _fallback_connect() -> sqlite3.Connection:
    p = _fallback_db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p))
    conn.row_factory = sqlite3.Row
    conn.executescript(_FALLBACK_SCHEMA)
    conn.commit()
    return conn


def data_home() -> Path:
    """TOKEN_FORGE_HOME env var, else ~/.qoder-cn/data/token-forge (shared helper if present)."""
    return Path(forge_common.data_home()) if forge_common is not None else _fallback_home()


def db_path() -> Path:
    return Path(forge_common.db_path()) if forge_common is not None else _fallback_db_path()


def l0_dir(home: Path | None = None) -> Path:
    """L0 raw archive dir; forge_common owns the layout when present."""
    if forge_common is not None:
        return Path(forge_common.l0_dir(home)) if home is not None else Path(forge_common.l0_dir())
    return (home or data_home()) / "store" / "L0"


def now_iso() -> str:
    return str(forge_common.now_iso()) if forge_common is not None else _fallback_now_iso()


def _ensure_forge_columns(conn: sqlite3.Connection) -> None:
    """Idempotently add forge-only tables/columns not guaranteed by the shared schema."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS rule_hits (id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id INTEGER, "
        "text TEXT, created_at TEXT)"
    )
    conn.execute(
        "CREATE TABLE IF NOT EXISTS rollbacks (id INTEGER PRIMARY KEY AUTOINCREMENT, target_version INTEGER, "
        "retired INTEGER, created_at TEXT)"
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(rules)").fetchall()}
    for col, ddl in (("pattern", "TEXT NOT NULL DEFAULT ''"), ("norm_text", "TEXT NOT NULL DEFAULT ''")):
        if col not in cols:
            conn.execute(f"ALTER TABLE rules ADD COLUMN {col} {ddl}")
    conn.commit()


def connect() -> sqlite3.Connection:
    conn = forge_common.connect() if forge_common is not None else _fallback_connect()
    _ensure_forge_columns(conn)
    return conn


# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------
RULE_MAX_LEN = 60
RULE_STARTS = ("一律", "必须", "禁止", "绝不", "不得", "先", "始终")
BAD_OUTCOME = ("失败", "报错", "出错", "崩溃", "不生效", "无效", "乱码", "丢失", "超时", "找不到", "被拒")
# Tokens that carry no lesson on their own ("sql" is usually the prefix of "sqlite").
FORMAL_TOKENS = {"sql", "json", "api", "url", "utf8", "utf-8", "http", "https"}
# Generic noise words never used as matching terms.
STOPWORDS = {
    "然后", "因为", "所以", "导致", "失败", "错误", "问题", "时候", "需要", "应该", "我们",
    "这个", "那个", "一个", "没有", "不是", "可以", "如果", "但是", "以及", "出现", "直接",
    "进行", "使用", "已经", "还是", "什么", "怎么", "为什么", "之后", "之前",
    "教训", "踩坑", "成功", "最小", "样例", "回归",
}
# Topic groups: a CJK bigram is distinctive when it belongs to exactly one group, so a
# lesson about a path with spaces matches paraphrases about "路径"/"空格" but not "文件" talk.
TOPIC_PHRASES = (
    "路径", "目录", "空格", "引号", "编码", "乱码", "超时", "重试", "备份", "恢复", "丢失",
    "权限", "被拒", "缓存", "刷新", "缓冲", "日志", "依赖", "安装", "版本", "端口", "占用",
    "相对", "绝对", "测试", "回归", "验收", "磁盘", "产物", "自报", "断点", "续传",
)
_TOPIC_TERMS: dict[str, str] = {}
for _i, _w in enumerate(TOPIC_PHRASES):
    for _j in range(len(_w) - 1):
        _bg = _w[_j:_j + 2]
        _TOPIC_TERMS[_bg] = str(_i) if _bg not in _TOPIC_TERMS else "*"

_ASCII_TERM = re.compile(r"[A-Za-z_][A-Za-z0-9_./\\-]*|[0-9]+")
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]+")
# Bigrams that carry no topic on their own (function words / generic verbs); a CJK lesson
# with no ASCII+digit token gets its matching terms from its remaining content bigrams.
_GENERIC_BIGRAMS = {
    "这个", "那个", "一个", "我们", "你们", "他们", "需要", "必须", "可以", "应该",
    "然后", "因为", "所以", "如果", "但是", "而且", "以及", "或者", "就是", "还是",
    "已经", "正在", "没有", "不是", "不能", "不要", "不得", "直接", "进行", "使用",
    "出现", "导致", "之后", "之前", "时候", "什么", "怎么", "为什么", "一下", "一直",
    "第一", "第二", "最后", "其实", "比较", "非常", "特别", "包括", "通过", "对于",
    "由于", "关于", "根据", "按照", "为了", "作为", "开始", "结束", "完成", "结果",
    "先要", "还是", "只会", "会导", "导致", "进一", "一步", "都要", "都要", "不能",
    "未加", "不要", "之前", "一定是", "一定会", "必先", "前必", "先必", "掉进",
}
# Characters that terminate a bigram (function particles); a bigram containing one of
# these is not a content bigram.
_CJK_FUNCTION_CHARS = set("的了着过吗呢吧啊呀哦嗯么和与及或就也还都而把被让给对从到向于为以之其这那此该个们")
# A bigram starting or ending with one of these is a content edge, not a topic.
_CJK_EDGE_SKIP = set("不没未别勿无非要会能可应需该得地")


def _is_content_bigram(bg: str) -> bool:
    if len(bg) != 2 or bg in STOPWORDS or bg in _GENERIC_BIGRAMS:
        return False
    a, b = bg[0], bg[1]
    if a in _CJK_FUNCTION_CHARS or b in _CJK_FUNCTION_CHARS:
        return False
    if a in _CJK_EDGE_SKIP or b in _CJK_EDGE_SKIP:
        return False
    return True


def _cjk_content_bigrams(text: str) -> list[str]:
    """Content CJK bigrams of `text` in order (no stop/generic/function-edge bigrams).
    Used to give a pure-CJK lesson a real matching pattern (R5)."""
    out: list[str] = []
    # a run is split at generic/stop words first so a spurious cross-boundary bigram
    # (e.g. '码前' from '...代码前...' where 前 is a function edge) never becomes a term
    for run in _CJK_RUN.findall(text):
        seg = run
        for sw in sorted(STOPWORDS | _GENERIC_BIGRAMS, key=len, reverse=True):
            seg = seg.replace(sw, "|")
        for part in seg.split("|"):
            for i in range(len(part) - 1):
                bg = part[i:i + 2]
                if _is_content_bigram(bg) and bg not in out:
                    out.append(bg)
    return out


def _is_distinctive(term: str) -> bool:
    """Topic-specific term: ASCII token with a digit (version/flag), or a CJK bigram with a
    topic label. Generic bigrams ("文件", "失败") are not distinctive."""
    if term.isascii():
        return any(ch.isdigit() for ch in term)
    if len(term) != 2:
        return False
    tag = _TOPIC_TERMS.get(term)
    return tag is not None and tag != "*"


def norm(text: str) -> str:
    """Normalize whitespace for duplicate detection."""
    return re.sub(r"\s+", " ", text.strip())


def lesson_hash(text: str) -> str:
    return hashlib.sha256(norm(text).encode("utf-8")).hexdigest()


def extract_terms(text: str) -> list[str]:
    """Matching terms of text: distinctive ASCII tokens (with digits / formal tokens when
    they are the whole text) and topic-specific CJK bigrams. When no ASCII+digit token
    exists (a pure-CJK lesson) the terms are the top content CJK bigrams (R5): up to
    lesson_terms() of them, topic bigrams first, so a Chinese lesson gets a real multi-term
    pattern instead of one generic bigram."""
    raw = norm(text)
    terms: list[str] = []
    toks = [m.group(0).lower() for m in _ASCII_TERM.finditer(raw)]
    allow_formal = bool(toks) and set(toks) <= FORMAL_TOKENS
    for t in toks:
        if len(t) >= 2 and (t in FORMAL_TOKENS if allow_formal else _is_distinctive(t)) and t not in terms:
            terms.append(t)
    cjk = _CJK_RUN.findall(raw)
    for run in cjk:
        seg = run
        for sw in sorted(STOPWORDS, key=len, reverse=True):
            seg = seg.replace(sw, "|")
        for part in seg.split("|"):
            for i in range(len(part) - 1):
                bg = part[i:i + 2]
                if _is_distinctive(bg) and bg not in terms:
                    terms.append(bg)
    if not any(t.isascii() and any(ch.isdigit() for ch in t) for t in terms):
        # no ASCII+digit anchor: a pure-CJK lesson needs several content bigrams to match
        # paraphrases reliably (a lone topic bigram like '测试' hits almost anything)
        cjk_terms = lesson_terms(raw)
        ascii_terms = [t for t in terms if t.isascii()]
        terms = ascii_terms + [bg for bg in cjk_terms if bg not in ascii_terms]
        if not terms:
            for t in toks:
                if len(t) >= 2 and t not in terms:
                    terms.append(t)
            for run in cjk:
                for i in range(len(run) - 1):
                    bg = run[i:i + 2]
                    if bg not in terms:
                        terms.append(bg)
    return terms


def lesson_terms(text: str, limit: int = 4) -> list[str]:
    """Pattern terms for a CJK-only lesson: the most distinctive content bigrams (R5).
    Distinctive = not stop/generic and carrying a topic label if any exist; at most
    `limit` terms, kept in text order so the pattern reads like the lesson."""
    raw = norm(text)
    bgs = _cjk_content_bigrams(raw)
    distinctive = [bg for bg in bgs if _is_distinctive(bg)]
    picked = (distinctive + [bg for bg in bgs if bg not in distinctive])[:limit]
    return picked


def build_pattern(terms: list[str]) -> str:
    """Regex alternation of distinctive terms (longest first, escaped)."""
    uniq = sorted({t for t in terms if t}, key=lambda s: (-len(s), s))
    if not uniq:
        return ""
    return "|".join(re.escape(t) for t in uniq)


_UNESCAPE = re.compile(r"\\(.)")


def _hits(pattern: str, text: str) -> list[str]:
    """Distinct pattern terms found anywhere in text (case-insensitive)."""
    if not pattern:
        return []
    low = text.lower()
    found: list[str] = []
    for term in pattern.split("|"):
        if not term:
            continue
        raw_t = _UNESCAPE.sub(r"\1", term)
        if raw_t.lower() in low:
            found.append(raw_t)
    return found


def match_score(pattern: str, text: str) -> int:
    """Number of distinct matched terms (0 = no hit)."""
    return len({h.lower() for h in _hits(pattern, text)})


def topic_terms(text: str) -> list[str]:
    """Topic words of a rule/lesson: CJK bigrams (not stopwords) of the text.
    Used as the 'same subject' signal when exactly one distinctive term matched
    (e.g. a bare 'sha256' mention): the text must also share a CJK bigram with the
    rule (校验/摘要), so '那个 sha256 是什么来着' does not count. ASCII tokens are
    deliberately excluded — a shared token would make the check trivially true."""
    out: list[str] = []
    for run in _CJK_RUN.findall(text):
        for i in range(len(run) - 1):
            bg = run[i:i + 2]
            if bg not in STOPWORDS and bg not in out:
                out.append(bg)
    return out


def match_level(pattern: str, text: str, topic: list[str] | None = None) -> str:
    """How strongly `text` matches a rule's pattern.

    Returns one of:
      'terms'  - at least 2 distinct pattern terms matched (a real hit)
      'topic'  - exactly 1 pattern term matched AND the text shares a topic word
                 with the rule (same subject, e.g. "发布前要校验 sha256 摘要" for the
                 sha256 lessing: 'sha256' + 校验/摘要)
      'none'   - anything else (0 terms, or 1 bare term with no topic overlap:
                 "那个 sha256 是什么来着" is not a hit)
    """
    hits = {h.lower() for h in _hits(pattern, text)}
    if len(hits) >= 2:
        return "terms"
    if len(hits) == 1 and topic:
        text_topic = set(topic_terms(text))
        if text_topic & set(topic):
            return "topic"
    return "none"


def match_ok(pattern: str, text: str, topic: list[str] | None = None) -> bool:
    """Threshold: >=2 distinct matched terms, OR 1 matched term plus overlap with the
    rule's topic words. A single incidental token ("sha256") on an unrelated text is
    NOT a hit."""
    return match_level(pattern, text, topic) != "none"


# --------------------------------------------------------------------------
# Distillation: raw text -> one-line imperative Chinese rule
# --------------------------------------------------------------------------
_PREFIX = re.compile(r"^\s*(?:\[?(?:错误|失败|踩坑|教训|问题|成功|bug|BUG|note|NOTE|提示)\]?[:：]?\s*)+")
_BECAUSE = re.compile(r"，?\s*(?:因为|由于|原因是)\s*")
_CAUSE_TAIL = re.compile(r"[，,]?\s*(?:导致|结果|因而|于是)\s*")
_WHEN = re.compile(r"^(?:当|如果|若)\s*(.+?)\s*(?:时|的时候)[，,\s]*(.+)$")
_MUST = re.compile(r"(必须|一律|禁止|绝不|不得|应该|务必|切勿|不要)")
_VERB_PREFIX = re.compile(r"(?:未|没有|没|不|别|忘记|忘了|漏了)要?")
_NEGATION = re.compile(r"(?:^|(?<=时))(?:没有|未|没|不|别|忘记|忘了|漏了)要?")
# An explicit action clause inside the lesson narrative (not the rule's own leading "当…时先…").
_ACT = re.compile(r"(必须|一律|禁止|绝不|不得|应该|切勿|不要|务必|先|始终)(?!要?\s*(?:避免|重蹈))(.+)$")


def is_rule_like(text: str) -> bool:
    return norm(text).startswith(RULE_STARTS)


def _clip_rule(text: str, limit: int = RULE_MAX_LEN) -> str:
    text = re.sub(r"\s+", " ", text).strip("，,。.；;")
    text = text.replace("时时", "时")
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def distill(text: str) -> dict[str, Any]:
    """Return {'rule','pattern','terms'} deterministically.

    rule    = one-line imperative Chinese rule (<= RULE_MAX_LEN); a rule-like input is kept verbatim.
    pattern = regex of distinctive terms extracted from the raw lesson text (so error tails like
              "导致失败" contribute). The rule is self-tested by matching this pattern against the
              rule text: no match -> candidate.
    """
    raw = norm(text)
    if is_rule_like(raw):
        terms = extract_terms(raw)
        return {"rule": _clip_rule(raw), "pattern": build_pattern(terms), "terms": terms}

    body = _PREFIX.sub("", raw).strip()
    m = None if ("导致" in body or "因为" in body) else _WHEN.match(body)
    if m and not is_rule_like(m.group(1)):  # "当…时…" -> "当…时…必须/禁止…"
        cond, action = m.group(1).strip(), m.group(2).strip()
        action = _BECAUSE.split(action)[0].strip()
        if not _MUST.search(action):
            action = ("禁止" + _NEGATION.sub("", action)) if _NEGATION.search(action) else ("必须" + action)
        rule = _clip_rule(f"当{cond}时{action}")
    else:
        parts = _BECAUSE.split(body, maxsplit=1)
        if len(parts) == 2 and parts[0].strip() and parts[1].strip():
            # "A因为B" -> "当因B时，A" ("因为" → "→" as a cause clause)
            left, right = parts[0].strip(), parts[1].strip()
            left = _CAUSE_TAIL.split(left)[0].strip("，, ")
            right = _CAUSE_TAIL.split(right)[0].strip("，, ")
            rule = _clip_rule(f"当因{right}时，{left}")
        else:
            m_act = _ACT.search(body)
            if m_act and (m_act.start() == 0 or body[m_act.start() - 1] == "时"):
                m_act = None  # leading "先…" or narrative "…时先/时必" is not an action clause
            effect = body[: m_act.start()] if m_act else body
            effect = re.split(r"(?:因为|由于|导致|使得|造成|引起)", effect)[0]
            effect = re.sub(r"(失败|报错|出错|挂了|崩溃|不生效|无效|重复|丢失|错乱|乱码).*$", "", effect)
            effect = effect.strip("，,。.；;：: ") or body
            outcome = re.search(r"(导致|使得|造成|引起)(.+)", body)
            bad = bool(outcome and any(k in outcome.group(2) for k in BAD_OUTCOME))
            has_subject = bool(re.search(r"(我|他|她|你|同事|对方|脚本|程序)", body))
            if m_act and outcome and bad:
                # action mentioned but not taken ("必须加引号却未加") -> the rule is the action
                rule = m_act.group(1) + re.sub(r"(?:未|没|不|别|忘记|忘了|漏了)要?", "", m_act.group(2).strip("，,。. "))
            elif m_act:
                rule = f"当{effect}时{m_act.group(0)}"
            elif "时" in body and not has_subject and (bad or re.search(r"(未|没|不|别|忘记|忘了|漏了)", effect)):
                cond = effect.split("时", 1)[0]
                if bad:
                    cond = re.sub(r"(未|没|不|别|忘记|忘了|漏了|没有)+$", "", cond).strip() or effect
                rule = f"当{cond}时先核对再执行"
            else:
                # No template applies (not a '当…时…', not 'A因为B', no explicit action clause):
                # keep the lesson text itself as the rule instead of wrapping it in a
                # garbled '遇到…时先核对再执行' frame (R5).
                rule = body
            rule = _clip_rule(rule)

    terms = extract_terms(raw)
    return {"rule": rule, "pattern": build_pattern(terms), "terms": terms}


def _rule_state(pattern: str, rule_text: str, source_text: str = "") -> str:
    """Self-test: active only if the pattern hits the distilled rule text, else candidate.

    A rule that merely echoes its source ("遇到…(X)…时先核对再执行") would always match its own
    text; for such echo rules the pattern is also tested against the source lesson body, and
    only a match there keeps it active. A rule-like input that precedes its own definition
    ("必须始终检查磁盘产物") is rejected unless the pattern hits a substantial part of it.
    """
    clean_src = norm(source_text).strip("，,。.；; ")
    topic = topic_terms(rule_text) + (topic_terms(source_text) if source_text else [])
    if not match_ok(pattern, rule_text, topic):
        return "candidate"
    if clean_src and clean_src in rule_text and not match_ok(pattern, norm(source_text), topic):
        return "candidate"
    if not clean_src:
        return "active"
    # distinctiveness: the pattern must cover a meaningful share of the rule text (>=25% chars,
    # or at least 4 chars) - a single incidental bigram is not enough (e.g. "测试" in "当测试时…")
    rule_chars = len(re.sub(r"[\s，,。.；;：:、]", "", rule_text))
    hits = _hits(pattern, rule_text)
    covered = sum(len(h) for h in hits)
    if rule_chars >= 8 and covered < max(4, rule_chars // 4):
        return "candidate"
    return "active"


# --------------------------------------------------------------------------
# Storage operations (all idempotent; state in SQLite)
# --------------------------------------------------------------------------
def _next_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COALESCE(MAX(version), 0) FROM rules").fetchone()
    return int(row[0]) + 1


def _insert_rule(conn: sqlite3.Connection, text: str, source_lesson: int, state: str, pattern: str) -> int:
    cur = conn.execute(
        "INSERT INTO rules (version, text, source_lesson, state, hits, created_at, pattern, norm_text) "
        "VALUES (?,?,?,?,0,?,?,?)",
        (_next_version(conn), text, source_lesson, state, now_iso(), pattern, norm(text)),
    )
    return int(cur.lastrowid)


def _active_rules(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return list(conn.execute("SELECT * FROM rules WHERE state='active' ORDER BY version"))


def _best_match(conn: sqlite3.Connection, text: str) -> tuple[sqlite3.Row | None, int]:
    best, best_score = None, 0
    for r in _active_rules(conn):
        topic = topic_terms(r["text"])
        if not match_ok(r["pattern"], text, topic):
            continue
        score = match_score(r["pattern"], text)
        if score > best_score:
            best, best_score = r, score
    return best, best_score


def add_lesson(conn: sqlite3.Connection, text: str, kind: str, apply: bool = True) -> dict[str, Any]:
    """Add a lesson and (by default) distill it into a rule.

    Duplicate handling: identical normalized text returns the existing lesson id (no new row).
    If that lesson's own rule is still active, nothing changes. If its rule was retired (or the
    lesson has no rule), the lesson is re-distilled into a fresh rule (new version) - this also
    revives a candidate when it is re-submitted. A rule that fails its self-test is candidate.
    """
    n = norm(text)
    if not n:
        return {"ok": False, "error": "empty lesson text: nothing to store or distill",
                "lesson_id": None, "duplicate": False, "rule_id": None, "retired": None}
    existing = None
    for row in conn.execute("SELECT * FROM lessons WHERE kind=? ORDER BY id", (kind,)):
        if norm(row["text"]) == n:
            existing = row
            break

    if existing is not None:
        lid = int(existing["id"])
        own = conn.execute("SELECT * FROM rules WHERE id=?", (existing["rule_id"],)).fetchone()
        if own is not None and own["state"] == "active":
            return {"lesson_id": lid, "duplicate": True, "rule_id": int(own["id"]), "rule": own["text"],
                    "pattern": own["pattern"], "state": own["state"], "retired": None}
        if not apply:
            return {"lesson_id": lid, "duplicate": True, "rule_id": int(own["id"]) if own else None,
                    "rule": own["text"] if own else None, "state": own["state"] if own else None,
                    "pattern": own["pattern"] if own else "", "retired": None}
        dist = distill(n)
        state = _rule_state(dist["pattern"], dist["rule"], n)
        new_id = _insert_rule(conn, dist["rule"], lid, state, dist["pattern"])
        conn.execute("UPDATE lessons SET rule_id=? WHERE id=?", (new_id, lid))
        conn.commit()
        return {"lesson_id": lid, "duplicate": True, "rule_id": new_id, "rule": dist["rule"],
                "pattern": dist["pattern"], "state": state, "retired": None}

    cur = conn.execute(
        "INSERT INTO lessons (text, kind, rule_id, created_at) VALUES (?,?,NULL,?)", (n, kind, now_iso())
    )
    lesson_id = int(cur.lastrowid)
    result: dict[str, Any] = {"lesson_id": lesson_id, "duplicate": False, "rule_id": None, "retired": None}
    if apply:
        dist = distill(n)
        state = _rule_state(dist["pattern"], dist["rule"], n)
        rule_id = _insert_rule(conn, dist["rule"], lesson_id, state, dist["pattern"])
        conn.execute("UPDATE lessons SET rule_id=? WHERE id=?", (rule_id, lesson_id))
        result.update({"rule_id": rule_id, "rule": dist["rule"], "pattern": dist["pattern"], "state": state})
    conn.commit()
    return result


def check_rule(conn: sqlite3.Connection, text: str) -> dict[str, Any]:
    """Match text against active rules; best (highest distinct-term overlap) wins."""
    best, score = _best_match(conn, text)
    hit = best is not None
    if hit:
        conn.execute("UPDATE rules SET hits = hits + 1 WHERE id=?", (best["id"],))
    conn.execute("INSERT INTO rule_hits (rule_id, text, created_at) VALUES (?,?,?)",
                 (int(best["id"]) if hit else None, norm(text), now_iso()))
    conn.commit()
    return {"hit": hit, "rule_id": int(best["id"]) if hit else None,
            "version": int(best["version"]) if hit else None,
            "rule": best["text"] if hit else None, "score": score}


def add_rule(conn: sqlite3.Connection, text: str, state: str = "candidate") -> dict[str, Any]:
    n = norm(text)
    if not n:
        return {"ok": False, "error": "empty rule text", "rule_id": None, "duplicate": False}
    if state not in ("active", "candidate", "retired"):
        raise ValueError(f"invalid state: {state}")
    existing = conn.execute("SELECT * FROM rules WHERE norm_text=?", (n,)).fetchone()
    if existing is not None:
        return {"rule_id": int(existing["id"]), "version": int(existing["version"]), "text": existing["text"],
                "state": existing["state"], "duplicate": True}
    pattern = build_pattern(extract_terms(n)) or re.escape(n)
    rid = _insert_rule(conn, n, 0, state, pattern)
    conn.commit()
    row = conn.execute("SELECT * FROM rules WHERE id=?", (rid,)).fetchone()
    return {"rule_id": rid, "version": int(row["version"]), "text": row["text"], "state": row["state"],
            "pattern": pattern, "duplicate": False}


def retire_rule(conn: sqlite3.Connection, rule_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM rules WHERE id=?", (rule_id,)).fetchone()
    if row is None:
        return {"ok": False, "rule_id": rule_id, "error": "not found"}
    conn.execute("UPDATE rules SET state='retired' WHERE id=?", (rule_id,))
    conn.commit()
    return {"ok": True, "rule_id": rule_id, "previous_state": row["state"]}


def rollback_rules(conn: sqlite3.Connection, target_version: int) -> dict[str, Any]:
    cur = conn.execute(
        "UPDATE rules SET state='retired' WHERE version > ? AND state != 'retired'", (target_version,)
    )
    retired = int(cur.rowcount)
    conn.execute("INSERT INTO rollbacks (target_version, retired, created_at) VALUES (?,?,?)",
                 (target_version, retired, now_iso()))
    conn.commit()
    return {"ok": True, "target_version": target_version, "retired": retired}


def list_rules(conn: sqlite3.Connection, state: str | None = None) -> list[dict[str, Any]]:
    if state:
        rows = conn.execute("SELECT * FROM rules WHERE state=? ORDER BY version", (state,))
    else:
        rows = conn.execute("SELECT * FROM rules ORDER BY version")
    return [{"id": int(r["id"]), "version": int(r["version"]), "text": r["text"], "state": r["state"],
             "hits": int(r["hits"]), "source_lesson": r["source_lesson"], "pattern": r["pattern"],
             "created_at": r["created_at"]} for r in rows]


def hit_test(conn: sqlite3.Connection) -> dict[str, Any]:
    """Replay stored lessons against active rules. A rule that fails its own text becomes candidate."""
    lessons = list(conn.execute("SELECT * FROM lessons ORDER BY id"))
    active = {int(r["id"]): r for r in _active_rules(conn)}
    total, matched, demoted, missed = 0, 0, [], []
    for les in lessons:
        text = norm(les["text"])
        total += 1
        if _best_match(conn, text)[0] is not None:
            matched += 1
        else:
            missed.append(int(les["id"]))
        # every active rule whose own text it fails to match is demoted: source-less rules
        # (rule add) are covered too, not only lessons with a rule_id.
        for r in list(active.values()):
            if not match_ok(r["pattern"], r["text"], topic_terms(r["text"])):
                conn.execute("UPDATE rules SET state='candidate' WHERE id=?", (int(r["id"]),))
                demoted.append(int(r["id"]))
                del active[int(r["id"])]
    conn.commit()
    return {"lessons": total, "matched": matched, "hit_rate": round(matched / total, 4) if total else 0.0,
            "missed_lessons": missed, "demoted_rules": demoted}


def list_documents() -> dict[str, Any]:
    """Ledger of compressed documents: doc_id, a one-line title, sizes, ratio, time."""
    home = data_home()
    conn = connect()
    rows: list[dict[str, Any]] = []
    try:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)")}
        sel = "id, source_path, created_at"
        if "chars" in cols:
            sel += ", chars"
        if "index_chars" in cols:
            sel += ", index_chars"
        for row in conn.execute(f"SELECT {sel} FROM documents ORDER BY created_at DESC"):
            doc_id, source_path, created_at = row[0], row[1], row[2]
            chars = row[3] if "chars" in cols else None
            idx = row[4] if "index_chars" in cols else None
            title = ""
            l0 = l0_dir(home) / f"{doc_id}.txt"
            try:
                first = l0.read_text(encoding="utf-8").splitlines()[0]
                title = first.split("	", 1)[1] if "	" in first else first
            except (OSError, IndexError):
                pass
            title = title.strip()
            if len(title) > 30:
                title = title[:29] + "…"
            rows.append({
                "doc_id": doc_id,
                "title": title,
                "source_path": source_path,
                "input_chars": chars,
                "index_chars": idx,
                "ratio_chars": round(chars / idx, 1) if chars and idx else None,
                "created_at": created_at,
            })
    finally:
        conn.close()
    return {"count": len(rows), "documents": rows}


def status(conn: sqlite3.Connection) -> dict[str, Any]:
    def count(sql: str) -> int:
        return int(conn.execute(sql).fetchone()[0])
    return {
        "docs": count("SELECT COUNT(*) FROM documents"),
        "lessons": count("SELECT COUNT(*) FROM lessons"),
        "rules_active": count("SELECT COUNT(*) FROM rules WHERE state='active'"),
        "rules_candidate": count("SELECT COUNT(*) FROM rules WHERE state='candidate'"),
        "rules_retired": count("SELECT COUNT(*) FROM rules WHERE state='retired'"),
        "total_hits": count("SELECT COALESCE(SUM(hits),0) FROM rules"),
        "latest_version": count("SELECT COALESCE(MAX(version),0) FROM rules"),
    }


def export_rules(conn: sqlite3.Connection) -> dict[str, Any]:
    return {"schema": "token-forge.rules.v1", "exported_at": now_iso(), "rules": list_rules(conn)}


def import_rules(conn: sqlite3.Connection, payload: dict[str, Any]) -> dict[str, Any]:
    """Idempotent import: skip rules whose norm_text already exists."""
    added, skipped = 0, 0
    for r in payload.get("rules", []):
        text = norm(str(r.get("text", "")))
        if not text:
            continue
        if conn.execute("SELECT 1 FROM rules WHERE norm_text=?", (text,)).fetchone():
            skipped += 1
            continue
        state = r.get("state", "candidate")
        if state not in ("active", "candidate", "retired"):
            state = "candidate"
        pattern = r.get("pattern") or build_pattern(extract_terms(text))
        _insert_rule(conn, text, int(r.get("source_lesson") or 0), state, pattern)
        added += 1
    conn.commit()
    return {"imported": added, "skipped": skipped}


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _emit(obj: Any) -> None:
    print(json.dumps(obj, ensure_ascii=False))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="forge.py",
        description="token-forge rule/lesson feedback loop (errors -> lessons -> rules -> checked before reuse).",
        epilog=(
            "examples:  forge.py lesson add \"上传前必须校验文件 sha256 摘要\"   "
            "forge.py rule check \"发布前要校验 sha256 摘要\"   "
            "forge.py rule retire <id>   forge.py rule rollback --to <version>   "
            "forge.py import rules.json\n"
            "Note: rollback is `rule rollback --to N` (there is no top-level `rollback`)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = p.add_subparsers(dest="cmd", required=True, metavar="{lesson,rule,hit-test,replay,status,export,import}")

    s_lesson = sub.add_parser("lesson", help="lessons (raw error/success notes)")
    ls = s_lesson.add_subparsers(dest="lesson_cmd", required=True)
    la = ls.add_parser("add", help="store a lesson and distill it into a rule (rejects empty text)")
    la.add_argument("text")
    la.add_argument("--kind", choices=["mistake", "success", "lesson"], default="lesson")
    la.add_argument("--apply", action="store_true", default=True)
    la.add_argument("--no-apply", dest="apply", action="store_false")

    s_rule = sub.add_parser("rule", help="rule lifecycle")
    rs = s_rule.add_subparsers(dest="rule_cmd", required=True)
    rc = rs.add_parser("check", help="match a text against active rules (exit 0 hit / 1 miss)")
    rc.add_argument("text")
    ra = rs.add_parser("add", help="add a rule directly (rejects empty text)")
    ra.add_argument("text")
    ra.add_argument("--state", choices=["active", "candidate", "retired"], default="candidate")
    rl = rs.add_parser("list", help="list rules")
    rl.add_argument("--state")
    rr = rs.add_parser("retire", help="retire a rule by id")
    rr.add_argument("id", type=int)
    rb = rs.add_parser("rollback", help="retire all rules newer than --to VERSION: forge.py rule rollback --to N",
                       epilog="usage: forge.py rule rollback --to N   (retires every rule whose version > N)")
    rb.add_argument("--to", type=int, required=True, metavar="N",
                    help="target rule version; rules with version > N are retired")

    sub.add_parser("hit-test", help="replay stored lessons against active rules")
    sub.add_parser("replay", help="alias of hit-test")
    sub.add_parser("status", help="show counts")
    sub.add_parser("list", help="list compressed documents (doc_id, title, sizes, ratio, time)")
    sub.add_parser("export", help="export rules as JSON")
    im = sub.add_parser("import", help="import rules from a JSON export file")
    im.add_argument("path")

    args = p.parse_args(argv)
    conn = connect()
    try:
        if args.cmd == "lesson" and args.lesson_cmd == "add":
            if not norm(args.text):
                _emit({"ok": False, "error": "empty lesson text: nothing to store or distill"})
                return 2
            _emit(add_lesson(conn, args.text, args.kind, args.apply))
            return 0
        if args.cmd == "rule":
            if args.rule_cmd == "check":
                if not norm(args.text):
                    _emit({"hit": False, "rule_id": None, "version": None, "rule": None, "score": 0,
                           "ok": False, "error": "empty text"})
                    return 2
                res = check_rule(conn, args.text)
                _emit(res)
                return 0 if res["hit"] else 1
            if args.rule_cmd == "add":
                if not norm(args.text):
                    _emit({"ok": False, "error": "empty rule text"})
                    return 2
                _emit(add_rule(conn, args.text, args.state)); return 0
            if args.rule_cmd == "list":
                _emit(list_rules(conn, args.state)); return 0
            if args.rule_cmd == "retire":
                res = retire_rule(conn, args.id)
                _emit(res)
                return 0 if res["ok"] else 1
            if args.rule_cmd == "rollback":
                _emit(rollback_rules(conn, args.to)); return 0
        if args.cmd in ("hit-test", "replay"):
            _emit(hit_test(conn)); return 0
        if args.cmd == "status":
            _emit(status(conn)); return 0
        if args.cmd == "list":
            _emit(list_documents()); return 0
        if args.cmd == "export":
            _emit(export_rules(conn)); return 0
        if args.cmd == "import":
            try:
                with open(args.path, "r", encoding="utf-8") as fh:
                    payload = json.load(fh)
            except FileNotFoundError:
                _emit({"ok": False, "error": f"import file not found: {args.path}"})
                return 2
            except (OSError, UnicodeDecodeError) as exc:
                _emit({"ok": False, "error": f"cannot read import file {args.path}: {exc}"})
                return 2
            except json.JSONDecodeError as exc:
                _emit({"ok": False, "error": f"import file is not valid JSON: {exc}"})
                return 2
            if not isinstance(payload, dict) or not isinstance(payload.get("rules"), list):
                _emit({"ok": False, "error": "import file must be a JSON object with a 'rules' list"})
                return 2
            _emit(import_rules(conn, payload))
            return 0
    finally:
        conn.close()
    return 2


if __name__ == "__main__":
    sys.exit(main())
