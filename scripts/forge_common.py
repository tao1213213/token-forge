#!/usr/bin/env python3
"""Shared helpers for token-forge: data home, SQLite schema, tokens, ids.

Zero third-party dependencies except an optional `tiktoken` (falls back to
character count when unavailable).
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import sqlite3
import tempfile
from pathlib import Path

APP_DIR_NAME = "token-forge"
DEFAULT_HOME_REL = Path(".qoder-cn") / "data" / APP_DIR_NAME

try:  # optional dependency
    import tiktoken  # type: ignore
except Exception:  # pragma: no cover - fallback path
    tiktoken = None

_ENCODER = None
_ENCODER_LOAD_FAILED = False


# --------------------------------------------------------------------------- paths
def data_home() -> Path:
    """TOKEN_FORGE_HOME env var, else ~/.qoder-cn/data/token-forge."""
    env = os.environ.get("TOKEN_FORGE_HOME")
    if env:
        return Path(env).expanduser()
    return Path.home() / DEFAULT_HOME_REL


def store_dir(home: Path | None = None) -> Path:
    return (home or data_home()) / "store"


def l0_dir(home: Path | None = None) -> Path:
    return store_dir(home) / "L0"


def l1_dir(home: Path | None = None) -> Path:
    return store_dir(home) / "L1"


def l2_dir(home: Path | None = None) -> Path:
    return store_dir(home) / "L2"


def db_path(home: Path | None = None) -> Path:
    return store_dir(home) / "forge.db"


def l1_manifest_path(doc_id: str, home: Path | None = None) -> Path:
    """L1 sidecar: the expected-card manifest written by compress (R1)."""
    return l1_dir(home) / f"{doc_id}.manifest.json"


def ensure_dirs(home: Path | None = None) -> None:
    for d in (l0_dir(home), l1_dir(home), l2_dir(home)):
        d.mkdir(parents=True, exist_ok=True)


# --------------------------------------------------------------------------- hashing / ids
def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_file(path: str | os.PathLike) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def normalize_eol(text: str) -> str:
    """CRLF / lone CR -> LF. All other bytes/chars are preserved as-is."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def doc_id_for(normalized_text: str) -> str:
    """12 hex chars of sha256 over the normalized (LF) source text."""
    return sha256_text(normalized_text)[:12]


# --------------------------------------------------------------------------- misc
def now_iso() -> str:
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def atomic_write_text(path: str | os.PathLike, text: str) -> None:
    """Write UTF-8 text with LF newlines, replacing atomically."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# --------------------------------------------------------------------------- tokens
def _encoder():
    global _ENCODER, _ENCODER_LOAD_FAILED
    if _ENCODER is not None or _ENCODER_LOAD_FAILED:
        return _ENCODER
    if tiktoken is None:
        _ENCODER_LOAD_FAILED = True
        return None
    try:
        _ENCODER = tiktoken.get_encoding("cl100k_base")
    except Exception:  # loads from cache offline, else raises
        _ENCODER_LOAD_FAILED = True
        _ENCODER = None
    return _ENCODER


def token_backend() -> str:
    return "tiktoken:cl100k_base" if _encoder() is not None else "chars-fallback"


def count_tokens(text: str) -> int:
    """tiktoken cl100k_base count; falls back to len(text) if unavailable."""
    enc = _encoder()
    if enc is None:
        return len(text)
    if not text:
        return 0
    return len(enc.encode(text, disallowed_special=()))


# --------------------------------------------------------------------------- schema
SCHEMA = """
CREATE TABLE IF NOT EXISTS documents(
    id          TEXT PRIMARY KEY,
    sha256      TEXT,
    source_path TEXT,
    chars       INTEGER,
    token_count INTEGER,
    created_at  TEXT
);
CREATE TABLE IF NOT EXISTS cards(
    doc_id  TEXT NOT NULL,
    seq     INTEGER NOT NULL,
    kind    TEXT NOT NULL,
    text    TEXT NOT NULL,
    pointer TEXT NOT NULL,
    PRIMARY KEY (doc_id, seq)
);
CREATE TABLE IF NOT EXISTS index_rows(
    doc_id  TEXT NOT NULL,
    seq     INTEGER NOT NULL,
    text    TEXT NOT NULL,
    pointer TEXT NOT NULL,
    PRIMARY KEY (doc_id, seq)
);
CREATE TABLE IF NOT EXISTS lessons(
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    text        TEXT,
    kind        TEXT,
    rule_id     INTEGER,
    created_at  TEXT
);
CREATE TABLE IF NOT EXISTS rules(
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    version       INTEGER,
    text          TEXT,
    source_lesson INTEGER,
    state         TEXT DEFAULT 'candidate' CHECK (state IN ('active', 'candidate', 'retired')),
    hits          INTEGER DEFAULT 0,
    created_at    TEXT
);
CREATE TABLE IF NOT EXISTS recall_stats(
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id     TEXT,
    query      TEXT,
    seq        INTEGER,
    hit        INTEGER,
    exact      INTEGER,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS meta(
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""

# extra columns that may be added to `documents` after v0.1 (added idempotently)
_DOC_EXTRA_COLUMNS = {
    "raw_sha256": "TEXT",          # sha256 of the raw input bytes (before CRLF->LF)
    "raw_chars": "INTEGER",        # len of raw input text (before normalization)
    "lines": "INTEGER",            # number of L0 lines
    "l0_sha256": "TEXT",           # sha256 of stored L0 file text
    "l1_sha256": "TEXT",
    "index_chars": "INTEGER",
    "index_tokens": "INTEGER",
    "cards_count": "INTEGER",
    "kept_hard_count": "INTEGER",
    "dropped_count": "INTEGER",
    "token_backend": "TEXT",
    "max_index_chars": "INTEGER",
    "engine_version": "TEXT",
}


def connect(path: str | os.PathLike | None = None) -> sqlite3.Connection:
    """Open (creating schema idempotently) the forge SQLite DB."""
    if path is None:
        path = db_path()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    # executescript() commits any open transaction first; harmless here.
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(documents)").fetchall()}
    for name, typ in _DOC_EXTRA_COLUMNS.items():
        if name not in cols:
            conn.execute(f"ALTER TABLE documents ADD COLUMN {name} {typ}")
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute("INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                 (key, value))


def load_cards(doc_id: str, home: Path | None = None) -> list[dict] | None:
    """Load L1 cards from disk (store/L1/<id>.json), falling back to DB rows."""
    p = l1_dir(home) / f"{doc_id}.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    db = db_path(home)
    if db.exists():
        conn = connect(db)
        try:
            rows = conn.execute("SELECT seq, kind, text, pointer FROM cards WHERE doc_id=? ORDER BY seq",
                                (doc_id,)).fetchall()
            if rows:
                return [dict(r) for r in rows]
        finally:
            conn.close()
    return None


def load_index(doc_id: str, home: Path | None = None) -> str | None:
    p = l2_dir(home) / f"{doc_id}.jsonl"
    if not p.exists():
        return None
    return p.read_text(encoding="utf-8")


def load_manifest(doc_id: str, home: Path | None = None) -> dict | None:
    """Expected-card manifest (store/L1/<id>.manifest.json) or None if absent/unreadable."""
    p = l1_manifest_path(doc_id, home)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def append_jsonl(path: Path, line: str) -> None:
    """Append one line if an identical line is not already present (idempotent)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = set()
    if path.exists():
        with open(path, "r", encoding="utf-8") as f:
            existing = {ln.rstrip("\n") for ln in f}
    if line in existing:
        return
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(line + "\n")
