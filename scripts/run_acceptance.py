#!/usr/bin/env python3
"""token-forge acceptance orchestrator.

Run from the token-forge directory AFTER the engine scripts exist:

    python scripts/run_acceptance.py [--json] [--out DIR] [--write-evidence] [--keep-home]

What it does
------------
1. Uses TOKEN_FORGE_HOME if the caller set it (never touches the real store:
   if unset a fresh temp dir is created). The path is printed with --keep-home.
2. Runs scripts/compress.py on the three benchmarks (dialogue_100k, doc_long,
   table) and the held-out dialogue, and captures the JSON summaries.
3. Runs eight acceptance checks (A1..A8), prints a table, and exits 0 only if
   every check is PASS:
     A1 compression  dialogue_100k index_chars <= 1000 and ratio_chars >= 100
     A2 recall       20 facts from dialogue_facts.json; >= 19/20 must be found
                     with l0_excerpt containing the fact's key token
     A3 negative ctrl tampered L1 (delete digit / flip negation / swap card texts /
                     append fake fact / wrong pointer / drop card + renumber seqs)
                     must FAIL verify_lossless
     A4 idempotency  compress twice -> same doc_id + same DB row counts
     A5 lesson loop  lesson add -> rule check hits similar, misses unrelated,
                     status shows the rule
     A6 L0 exactness every card of all three docs is a verbatim substring of L0
                     within its pointer line range (100% required)
     A7 heldout      un-tuned held-out dialogue: compress -> verify_lossless exit 0,
                     index_chars <= 1000, ratio_chars >= 100, recall >= 18/20
     A8 gate         recall of 3 unrelated queries must return found=false (exit 1)
4. Evidence is written ONLY when --out DIR is given or --write-evidence is passed.
   By default the JSON result is printed to stdout instead; evidence/ is untouched.

If required scripts are missing, exits non-zero with
"missing dependency: scripts/<name>.py" (no fake PASS).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
BENCH = ROOT / "benchmarks"
EVIDENCE = ROOT / "evidence"

DIALOGUE = BENCH / "dialogue_100k.txt"
FACTS = BENCH / "dialogue_facts.json"
HELDOUT = BENCH / "heldout_100k.txt"
HELDOUT_FACTS = BENCH / "heldout_facts.json"
DOC = BENCH / "doc_long.txt"
TABLE = BENCH / "table.csv"

REQUIRED_SCRIPTS = ("compress.py", "verify_lossless.py", "recall.py", "forge.py")
VERIFY_EXIT_FAIL = 2  # documented: exit 0 PASS, exit 2 FAIL

PASS = "PASS"
FAIL = "FAIL"


# --------------------------------------------------------------------------- helpers
def _py() -> str:
    return sys.executable or "python"


def run_cli(script: str, args: list[str], home: str, *, timeout: int = 180) -> subprocess.CompletedProcess:
    """Run scripts/<script> with an isolated TOKEN_FORGE_HOME."""
    env = dict(os.environ)
    env["TOKEN_FORGE_HOME"] = home
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    cmd = [_py(), str(SCRIPTS / script), *args]
    return subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def parse_json_stdout(stdout: str):
    """Parse the last JSON object/array printed on stdout (tolerant of banners)."""
    stdout = (stdout or "").strip()
    if not stdout:
        return None
    try:
        return json.loads(stdout)
    except Exception:
        pass
    starts = [i for i, ch in enumerate(stdout) if ch in "{["]
    for i in reversed(starts):
        chunk = stdout[i:]
        try:
            return json.loads(chunk)
        except Exception:
            last = max(chunk.rfind("}"), chunk.rfind("]"))
            if last > 0:
                try:
                    return json.loads(chunk[: last + 1])
                except Exception:
                    continue
    return None


def first_json_object(text: str):
    """Scan text for the first decodable json object (used for recall output)."""
    dec = json.JSONDecoder()
    i = 0
    while True:
        i = text.find("{", i)
        if i < 0:
            return None
        try:
            obj, _ = dec.raw_decode(text[i:])
            return obj
        except Exception:
            i += 1


def db_counts(home: str, doc_id: str) -> dict:
    """Read documents/cards/index_rows row counts for doc_id from store/forge.db."""
    db = Path(home) / "store" / "forge.db"
    out = {"documents": None, "cards": None, "index_rows": None}
    if not db.exists():
        return out
    conn = sqlite3.connect(str(db))
    try:
        for table in ("documents", "cards", "index_rows"):
            try:
                out[table] = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE doc_id=?", (doc_id,)).fetchone()[0]
            except sqlite3.Error:
                try:
                    out[table] = conn.execute(f"SELECT COUNT(*) FROM {table} WHERE id=?", (doc_id,)).fetchone()[0]
                except sqlite3.Error:
                    out[table] = None
    finally:
        conn.close()
    return out


def l1_path(home: str, doc_id: str) -> Path:
    return Path(home) / "store" / "L1" / f"{doc_id}.json"


def l0_path(home: str, doc_id: str) -> Path:
    return Path(home) / "store" / "L0" / f"{doc_id}.txt"


def load_l1_cards(home: str, doc_id: str):
    p = l1_path(home, doc_id)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None
    if isinstance(data, dict) and "cards" in data:
        return data["cards"]
    if isinstance(data, list):
        return data
    return None


def save_l1_cards(home: str, doc_id: str, cards) -> None:
    p = l1_path(home, doc_id)
    p.write_text(json.dumps(cards, ensure_ascii=False), encoding="utf-8")


def load_l0_lines(home: str, doc_id: str) -> list[str] | None:
    """Stored L0 lines without the '<n>\\t' record prefix."""
    p = l0_path(home, doc_id)
    if not p.exists():
        return None
    raw = p.read_text(encoding="utf-8").split("\n")
    out = []
    for i, ln in enumerate(raw, 1):
        prefix = f"{i}\t"
        out.append(ln[len(prefix):] if ln.startswith(prefix) else ln)
    return out


def parse_pointer(pointer: str | None):
    m = re.match(r"^p▸([0-9a-f]{12})#L(\d+)(?:-L?(\d+))?$", str(pointer or ""))
    if not m:
        return None
    return m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))


def _copy_store(src_home: str, dst_home: str) -> None:
    """Copy the whole store dir from src_home to dst_home."""
    src = Path(src_home) / "store"
    dst = Path(dst_home) / "store"
    if src.exists():
        shutil.copytree(src, dst, dirs_exist_ok=True)


# --------------------------------------------------------------------------- compression
def compress_file(home: str, path: Path) -> tuple[dict | None, dict]:
    """Run compress.py on a file. Returns (parsed_json, meta)."""
    proc = run_cli("compress.py", [str(path), "--json"], home)
    meta = {"path": str(path), "returncode": proc.returncode, "stderr": proc.stderr[-2000:]}
    data = parse_json_stdout(proc.stdout)
    if not isinstance(data, dict):
        # compress.py might not support --json on some build; retry without it
        proc2 = run_cli("compress.py", [str(path)], home)
        meta["returncode"] = proc2.returncode
        meta["stderr"] = proc2.stderr[-2000:]
        data = parse_json_stdout(proc2.stdout)
    meta["stdout_head"] = (proc.stdout or "")[:400]
    return (data if isinstance(data, dict) else None), meta


def check_a1(dialogue_summary: dict) -> dict:
    """A1 compression: index_chars <= 1000 AND ratio_chars >= 100 on the realistic
    dialogue. If the compressor's index exceeds the bound, the real number is
    reported and A1 legitimately FAILs (do not hide it)."""
    idx_chars = dialogue_summary.get("index_chars")
    ratio_chars = dialogue_summary.get("ratio_chars")
    ratio_tokens = dialogue_summary.get("ratio_tokens")
    input_chars = dialogue_summary.get("input_chars")
    backend = dialogue_summary.get("token_backend", "unknown")
    cards_count = dialogue_summary.get("cards_count")
    mandatory_count = dialogue_summary.get("mandatory_count")

    ok = (
        isinstance(idx_chars, (int, float)) and idx_chars <= 1000
        and isinstance(ratio_chars, (int, float)) and ratio_chars >= 100
    )
    tokens_ok = isinstance(ratio_tokens, (int, float))
    detail = (
        f"index_chars={idx_chars} (need <=1000), ratio_chars={ratio_chars} (need >=100)"
        + (f", ratio_tokens={ratio_tokens}" if tokens_ok else ", ratio_tokens=n/a (tiktoken unavailable)")
        + f", input_chars={input_chars}, cards={cards_count}, mandatory={mandatory_count}, token_backend={backend}"
    )
    return {
        "id": "A1",
        "name": "compression",
        "status": PASS if ok else FAIL,
        "detail": detail,
        "numbers": {
            "index_chars": idx_chars,
            "ratio_chars": ratio_chars,
            "ratio_tokens": ratio_tokens,
            "input_chars": input_chars,
            "cards_count": cards_count,
            "mandatory_count": mandatory_count,
            "token_backend": backend,
            "thresholds": {"index_chars_max": 1000, "ratio_chars_min": 100},
        },
    }


def check_a2(home: str, doc_id: str, facts: list[dict]) -> dict:
    """A2 recall: 20 facts, >= 19 found with key token in l0_excerpt."""
    per_fact = []
    hits = 0
    for f in facts:
        question = f["question"]
        key = str(f["key"])
        proc = run_cli("recall.py", [doc_id, question, "--json"], home)
        out = parse_json_stdout(proc.stdout)
        if not isinstance(out, dict):
            out = first_json_object(proc.stdout) or {}
        found = bool(out.get("found"))
        excerpt = out.get("l0_excerpt") or out.get("excerpt") or ""
        has_key = key in str(excerpt)
        passed = found and has_key
        if passed:
            hits += 1
        per_fact.append({
            "fact": f["fact"],
            "question": question,
            "key": key,
            "line_hint": f.get("line_hint"),
            "returncode": proc.returncode,
            "found": found,
            "has_key": has_key,
            "pass": passed,
            "card": out.get("card"),
            "pointer": out.get("pointer"),
            "excerpt_head": str(excerpt)[:120],
        })
    ok = hits >= 19
    return {
        "id": "A2",
        "name": "recall",
        "status": PASS if ok else FAIL,
        "detail": f"{hits}/{len(facts)} facts recalled (need >=19/20)",
        "numbers": {"hits": hits, "total": len(facts), "threshold": 19},
        "per_fact": per_fact,
    }


def _verify_is_fail(proc: subprocess.CompletedProcess) -> bool:
    """Interpret verify_lossless output: FAIL if exit code == 2 or JSON status FAIL."""
    if proc.returncode == VERIFY_EXIT_FAIL:
        return True
    out = parse_json_stdout(proc.stdout)
    if isinstance(out, dict):
        verdict = str(out.get("status") or out.get("result") or out.get("verdict") or "").upper()
        if verdict in ("FAIL", "FAILED") or out.get("ok") is False or out.get("pass") is False:
            return True
    if proc.returncode != 0:
        return "fail" in ((proc.stdout or "") + (proc.stderr or "")).lower()
    return False


def _verify_mismatch_sections(proc: subprocess.CompletedProcess) -> list[str]:
    out = parse_json_stdout(proc.stdout)
    if isinstance(out, dict) and isinstance(out.get("mismatches"), dict):
        return sorted(out["mismatches"].keys())
    return []


# ---- A3 tamper matrix -----------------------------------------------------
def _tamper_delete_digit(cards: list[dict], l0_lines: list[str] | None = None):
    """Delete the first digit run from a card that carries one."""
    patched = [dict(c) for c in cards]
    for c in patched:
        txt = str(c.get("text", ""))
        m = re.search(r"\d+", txt)
        if m:
            old = txt
            c["text"] = txt[: m.start()] + txt[m.end():]
            if c["text"] == old:
                continue
            return patched, {"seq": c.get("seq"), "old": old, "new": c["text"]}
    return None, None


_NEG_FLIP_RE = re.compile(r"(不要|禁止|不得|严禁|不准|不许|不可|不能|不必|不用|没有|不|别|勿|无|非)")
_NEG_FLIP_TARGET = {"不要": "务必", "禁止": "允许", "不得": "可以", "严禁": "允许", "不准": "允许",
                    "不许": "允许", "不可": "可以", "不能": "可以", "不必": "必须", "不用": "需要",
                    "没有": "已有", "不": "要", "别": "要", "勿": "应", "无": "有", "非": "是"}


def _tamper_flip_negation(cards: list[dict]):
    """Flip the first negation in a card to a non-negation word."""
    patched = [dict(c) for c in cards]
    for c in patched:
        txt = str(c.get("text", ""))
        m = _NEG_FLIP_RE.search(txt)
        if m:
            old = txt
            c["text"] = txt[: m.start()] + _NEG_FLIP_TARGET.get(m.group(0), "已") + txt[m.end():]
            if c["text"] == old:
                continue
            return patched, {"seq": c.get("seq"), "old": old, "new": c["text"]}
    return None, None


def _tamper_swap_texts(cards: list[dict]):
    """Swap the .text of two cards."""
    if len(cards) < 2:
        return None, None
    i, j = 0, 1
    patched = [dict(c) for c in cards]
    a, b = patched[i].get("text"), patched[j].get("text")
    if a == b:
        return None, None
    patched[i]["text"], patched[j]["text"] = b, a
    return patched, {"swapped": [patched[i].get("seq"), patched[j].get("seq")], "new_i": b, "new_j": a}


def _tamper_append_fake_fact(cards: list[dict], l0_lines: list[str]):
    """Append a fabricated fact (a number absent from L0) to a card."""
    l0_text = "\n".join(l0_lines)
    fake = "999"
    while fake in l0_text:
        fake += "9"
    patched = [dict(c) for c in cards]
    for c in patched:
        txt = str(c.get("text", ""))
        if txt:
            c["text"] = txt + " " + fake
            return patched, {"seq": c.get("seq"), "added": fake, "new": c["text"]}
    return None, None


def _tamper_wrong_pointer(cards: list[dict], l0_lines: list[str], doc_id: str):
    """Point a card at a line range that does not contain its text."""
    patched = [dict(c) for c in cards]
    n = len(l0_lines)
    for c in patched:
        ptr = parse_pointer(c.get("pointer"))
        if not ptr:
            continue
        _, s, e = ptr
        # choose a different line range (prefer a far line) that is valid but wrong
        cand = None
        for alt in (n, max(1, n // 2), 1):
            if alt != s or alt != e:
                cand = alt
                break
        if cand is None:
            continue
        new_ptr = f"p▸{doc_id}#L{cand}-L{cand}"
        old_ptr = c.get("pointer")
        c["pointer"] = new_ptr
        return patched, {"seq": c.get("seq"), "old": old_ptr, "new": new_ptr}
    return None, None


def _tamper_drop_and_renumber(cards: list[dict]):
    """Drop one card and renumber the remaining seqs 1..N (hides the seq gap)."""
    if not cards:
        return None, None
    # prefer dropping a card that holds a number or negation
    idx = 0
    for i, c in enumerate(cards):
        if re.search(r"\d", str(c.get("text", ""))):
            idx = i
            break
    dropped = cards[idx]
    patched = []
    for i, c in enumerate(cards):
        if i == idx:
            continue
        nc = dict(c)
        nc["seq"] = len(patched) + 1
        patched.append(nc)
    return patched, {"dropped_seq": dropped.get("seq"), "dropped_text": dropped.get("text")}


def check_a3(home: str, doc_id: str, cards: list[dict]) -> dict:
    """A3 negative control: the full tamper matrix must each independently make
    verify_lossless exit != 0 (with exit code 2 documented)."""
    if not cards:
        return {"id": "A3", "name": "negative_control", "status": FAIL,
                "detail": "no L1 cards available to tamper", "numbers": {}}

    base = run_cli("verify_lossless.py", [doc_id, "--json"], home)
    base_ok = base.returncode == 0
    l0_lines = load_l0_lines(home, doc_id) or []

    variants_spec = [
        ("delete_digit", _tamper_delete_digit),
        ("flip_negation", _tamper_flip_negation),
        ("swap_texts", _tamper_swap_texts),
        ("append_fake_fact", _tamper_append_fake_fact),
        ("wrong_pointer", _tamper_wrong_pointer),
        ("drop_and_renumber", _tamper_drop_and_renumber),
    ]
    results: dict[str, dict] = {}
    tmp_homes: list[str] = []
    try:
        for name, fn in variants_spec:
            h = tempfile.mkdtemp(prefix=f"tf-a3-{name}-")
            tmp_homes.append(h)
            _copy_store(home, h)
            if name in ("append_fake_fact", "wrong_pointer"):
                patched, change = fn(cards, l0_lines, doc_id) if name == "wrong_pointer" else fn(cards, l0_lines)
            else:
                patched, change = fn(cards)
            if patched is None or change is None:
                results[name] = {"changes": None, "is_fail": False, "returncode": None,
                                 "note": "could not construct tamper for this matrix entry"}
                continue
            save_l1_cards(h, doc_id, patched)
            proc = run_cli("verify_lossless.py", [doc_id, "--json"], h)
            results[name] = {
                "changes": change,
                "returncode": proc.returncode,
                "is_fail": proc.returncode != 0,
                "is_fail_strict2": proc.returncode == VERIFY_EXIT_FAIL,
                "sections": _verify_mismatch_sections(proc),
                "stdout_head": proc.stdout[:300],
            }
    finally:
        for h in tmp_homes:
            shutil.rmtree(h, ignore_errors=True)

    all_detected = all(bool(results.get(n, {}).get("is_fail")) for n, _ in variants_spec)
    constructed = all(results.get(n, {}).get("changes") is not None for n, _ in variants_spec)
    ok = base_ok and all_detected and constructed

    detail = (
        f"baseline_verify={'PASS' if base_ok else 'FAIL'} (rc={base.returncode}); "
        + "; ".join(
            f"{n}={'FAIL(expected)' if results.get(n, {}).get('is_fail') else 'NOT-DETECTED'}"
            if results.get(n, {}).get("changes") is not None else f"{n}=N/A"
            for n, _ in variants_spec
        )
    )
    return {
        "id": "A3",
        "name": "negative_control",
        "status": PASS if ok else FAIL,
        "detail": detail,
        "numbers": {
            "baseline_rc": base.returncode,
            "variants_detected": sum(1 for n, _ in variants_spec if results.get(n, {}).get("is_fail")),
            "variants_total": len(variants_spec),
        },
        "variants": results,
    }


def check_a4(home: str) -> dict:
    """A4 idempotency: compress same file twice -> same doc_id + same DB row counts."""
    h = tempfile.mkdtemp(prefix="tf-a4-")
    try:
        r1, m1 = compress_file(h, DIALOGUE)
        c1 = db_counts(h, r1["doc_id"]) if r1 else {}
        r2, m2 = compress_file(h, DIALOGUE)
        c2 = db_counts(h, r2["doc_id"]) if r2 else {}

        doc1 = r1.get("doc_id") if r1 else None
        doc2 = r2.get("doc_id") if r2 else None
        same_id = bool(doc1) and doc1 == doc2
        same_counts = bool(c1) and c1 == c2
        counts_nonzero = all((c2.get(k) or 0) > 0 for k in ("documents", "cards", "index_rows"))
        ok = same_id and same_counts and counts_nonzero

        detail = (
            f"doc_id1={doc1}, doc_id2={doc2} (same={same_id}); "
            f"counts1={c1}, counts2={c2} (same={same_counts}, nonzero={counts_nonzero})"
        )
        return {
            "id": "A4",
            "name": "idempotency",
            "status": PASS if ok else FAIL,
            "detail": detail,
            "numbers": {"doc_id_1": doc1, "doc_id_2": doc2, "same_doc_id": same_id,
                        "same_row_counts": same_counts, "counts": c2},
        }
    finally:
        shutil.rmtree(h, ignore_errors=True)


def check_a5() -> dict:
    """A5 lesson loop: lesson add -> rule check hits similar (0), misses unrelated (1), status shows rule."""
    h = tempfile.mkdtemp(prefix="tf-a5-")
    try:
        mistake = "上传前必须校验文件 sha256 摘要"
        similar = "发布前要校验 sha256 摘要"
        unrelated = "今天天气很好适合出去散步"

        p_add = run_cli("forge.py", ["lesson", "add", mistake, "--kind", "mistake"], h)
        add_out = parse_json_stdout(p_add.stdout)

        p_hit = run_cli("forge.py", ["rule", "check", similar], h)
        hit_out = parse_json_stdout(p_hit.stdout)

        p_miss = run_cli("forge.py", ["rule", "check", unrelated], h)
        miss_out = parse_json_stdout(p_miss.stdout)

        p_status = run_cli("forge.py", ["status"], h)
        status_out = parse_json_stdout(p_status.stdout)

        p_list = run_cli("forge.py", ["rule", "list"], h)
        list_out = parse_json_stdout(p_list.stdout)
        rule_texts = []
        if isinstance(list_out, list):
            rule_texts = [str(r.get("text", "")) for r in list_out if isinstance(r, dict)]
        rule_text = ""
        if isinstance(add_out, dict):
            rule_text = str(add_out.get("rule") or "")
        rule_in_status = False
        status_blob = p_status.stdout or ""
        if rule_text and rule_text in status_blob:
            rule_in_status = True
        if rule_text and any(rule_text in t for t in rule_texts):
            rule_in_status = True
        status_has_rule_count = isinstance(status_out, dict) and (
            (status_out.get("rules_active") or 0) > 0 or (status_out.get("rules_candidate") or 0) > 0
        )

        add_ok = p_add.returncode == 0
        hit_ok = p_hit.returncode == 0
        miss_ok = p_miss.returncode == 1
        status_ok = p_status.returncode == 0 and (rule_in_status or status_has_rule_count)
        ok = add_ok and hit_ok and miss_ok and status_ok

        detail = (
            f"lesson_add_rc={p_add.returncode} (need 0, ok={add_ok}); "
            f"similar_hit_rc={p_hit.returncode} (need 0, ok={hit_ok}); "
            f"unrelated_rc={p_miss.returncode} (need 1, ok={miss_ok}); "
            f"status_rc={p_status.returncode}, rule_in_status={rule_in_status}, "
            f"status_rule_count={status_has_rule_count} (ok={status_ok}); rule={rule_text!r}"
        )
        return {
            "id": "A5",
            "name": "lesson_loop",
            "status": PASS if ok else FAIL,
            "detail": detail,
            "numbers": {
                "lesson_add_rc": p_add.returncode,
                "similar_hit_rc": p_hit.returncode,
                "unrelated_rc": p_miss.returncode,
                "status_rc": p_status.returncode,
                "rule_in_status": rule_in_status,
                "status": status_out,
            },
            "rule_text": rule_text,
            "status_stdout": (p_status.stdout or "")[:500],
        }
    finally:
        shutil.rmtree(h, ignore_errors=True)


def _norm_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def check_a6(home: str, doc_ids: dict[str, str]) -> dict:
    """A6 L0 exactness: EVERY card of every doc must be a verbatim substring of
    L0 within its pointer line range (or a whitespace-normalized equivalent for
    a gist card). 100% required."""
    per_doc = []
    total_checked = 0
    total_passed = 0
    ok_all = True
    for name, doc_id in doc_ids.items():
        cards = load_l1_cards(home, doc_id) or []
        lines = load_l0_lines(home, doc_id)
        if not cards or lines is None:
            per_doc.append({"doc": name, "doc_id": doc_id, "checked": 0, "passed": 0,
                            "pass": False, "note": "no cards or L0"})
            ok_all = False
            continue
        checked = 0
        passed = 0
        fails = []
        for c in cards:
            text = str(c.get("text", ""))
            ptr = c.get("pointer")
            kind = c.get("kind")
            checked += 1
            parsed = parse_pointer(ptr)
            if parsed is None:
                fails.append({"seq": c.get("seq"), "reason": f"unparseable pointer {ptr!r}", "text": text[:80]})
                continue
            pid, s, e = parsed
            if pid != doc_id or not (1 <= s <= e <= len(lines)):
                fails.append({"seq": c.get("seq"), "reason": f"pointer out of range {ptr!r}",
                              "text": text[:80]})
                continue
            span = "\n".join(lines[s - 1:e])
            if text and text in span:
                passed += 1
                continue
            if text.strip() and text.strip() in span:
                passed += 1
                continue
            # whitespace-normalized equivalent for gist cards
            if kind == "gist" and text.strip() and _norm_ws(text) in _norm_ws(span):
                passed += 1
                continue
            fails.append({"seq": c.get("seq"), "kind": kind,
                          "reason": f"text not in L0 L{s}-L{e}", "text": text[:80]})
        doc_ok = checked > 0 and passed == checked
        if not doc_ok:
            ok_all = False
        total_checked += checked
        total_passed += passed
        per_doc.append({
            "doc": name, "doc_id": doc_id, "checked": checked, "passed": passed,
            "pass": doc_ok, "fails": fails[:20],
        })

    detail = "; ".join(
        f"{d['doc']}: {d.get('passed', 0)}/{d.get('checked', 0)}" +
        (" OK" if d["pass"] else f" FAIL ({d.get('note') or len(d.get('fails', [])) or 'mismatch'})")
        for d in per_doc
    ) + f"; total {total_passed}/{total_checked} (need 100%)"
    return {
        "id": "A6",
        "name": "l0_exactness",
        "status": PASS if (ok_all and per_doc and total_checked > 0) else FAIL,
        "detail": detail,
        "numbers": {"docs_checked": len(per_doc),
                    "docs_passed": sum(1 for d in per_doc if d["pass"]),
                    "cards_checked": total_checked,
                    "cards_passed": total_passed},
        "per_doc": per_doc,
    }


def check_a7(heldout_summary: dict | None, home: str, doc_id: str | None, facts: list[dict]) -> dict:
    """A7 held-out un-tuned generalization: compress -> verify_lossless exit 0,
    index_chars <= 1000, ratio_chars >= 100, recall >= 18/20."""
    if not heldout_summary or not doc_id:
        return {"id": "A7", "name": "heldout", "status": FAIL,
                "detail": "heldout compress produced no doc_id", "numbers": {}}
    idx_chars = heldout_summary.get("index_chars")
    ratio_chars = heldout_summary.get("ratio_chars")
    input_chars = heldout_summary.get("input_chars")
    cards_count = heldout_summary.get("cards_count")
    mandatory_count = heldout_summary.get("mandatory_count")

    v = run_cli("verify_lossless.py", [doc_id, "--json"], home)
    verify_rc = v.returncode
    verify_ok = verify_rc == 0

    hits = 0
    misses = []
    for f in facts:
        question = f["question"]
        key = str(f["key"])
        proc = run_cli("recall.py", [doc_id, question, "--json"], home)
        out = parse_json_stdout(proc.stdout)
        if not isinstance(out, dict):
            out = first_json_object(proc.stdout) or {}
        found = bool(out.get("found"))
        excerpt = str(out.get("l0_excerpt") or out.get("excerpt") or "")
        if found and key in excerpt:
            hits += 1
        else:
            misses.append({"question": question, "key": key, "found": found, "rc": proc.returncode,
                           "excerpt_head": excerpt[:100]})

    size_ok = (isinstance(idx_chars, (int, float)) and idx_chars <= 1000
               and isinstance(ratio_chars, (int, float)) and ratio_chars >= 100)
    recall_ok = hits >= 18
    ok = verify_ok and size_ok and recall_ok
    detail = (
        f"index_chars={idx_chars} (need <=1000), ratio_chars={ratio_chars} (need >=100), "
        f"input_chars={input_chars}, cards={cards_count}, mandatory={mandatory_count}, "
        f"verify_rc={verify_rc} (need 0), recall={hits}/{len(facts)} (need >=18)"
    )
    return {
        "id": "A7",
        "name": "heldout",
        "status": PASS if ok else FAIL,
        "detail": detail,
        "numbers": {
            "index_chars": idx_chars,
            "ratio_chars": ratio_chars,
            "input_chars": input_chars,
            "cards_count": cards_count,
            "mandatory_count": mandatory_count,
            "verify_rc": verify_rc,
            "recall_hits": hits,
            "recall_total": len(facts),
            "thresholds": {"index_chars_max": 1000, "ratio_chars_min": 100, "recall_min": 18},
        },
        "misses": misses,
    }


def check_a8(home: str, doc_id: str) -> dict:
    """A8 confidence gate: recall of 3 unrelated queries must return found=false (exit 1)."""
    queries = ["今天天气怎么样", "编码规范是什么", "deadbeef 不存在"]
    per_query = []
    all_gated = True
    for q in queries:
        proc = run_cli("recall.py", [doc_id, q, "--json"], home)
        out = parse_json_stdout(proc.stdout)
        if not isinstance(out, dict):
            out = first_json_object(proc.stdout) or {}
        found = bool(out.get("found"))
        gated = (proc.returncode == 1) and (found is False)
        if not gated:
            all_gated = False
        per_query.append({
            "query": q,
            "returncode": proc.returncode,
            "found": found,
            "card": (out.get("card") or {}).get("text") if isinstance(out.get("card"), dict) else None,
            "score": out.get("score"),
            "margin": out.get("margin"),
            "gated": gated,
        })
    detail = "; ".join(f"{p['query']}->rc={p['returncode']},found={p['found']}" for p in per_query)
    return {
        "id": "A8",
        "name": "confidence_gate",
        "status": PASS if all_gated else FAIL,
        "detail": detail,
        "numbers": {"queries": len(queries), "gated": sum(1 for p in per_query if p["gated"])},
        "per_query": per_query,
    }


# --------------------------------------------------------------------------- main
def missing_dependencies() -> list[str]:
    return [name for name in REQUIRED_SCRIPTS if not (SCRIPTS / name).is_file()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="token-forge acceptance orchestrator")
    ap.add_argument("--json", action="store_true", help="print the full JSON result to stdout")
    ap.add_argument("--out", default=None, help="write evidence JSON files into this directory (opt-in)")
    ap.add_argument("--write-evidence", action="store_true",
                    help="write evidence into the repo evidence/ directory (opt-in)")
    ap.add_argument("--keep-home", action="store_true", help="do not delete the TOKEN_FORGE_HOME; print its path")
    args = ap.parse_args(argv)

    # 0) dependencies -------------------------------------------------------
    missing = missing_dependencies()
    if missing:
        for name in missing:
            print(f"missing dependency: scripts/{name}", file=sys.stderr)
        print("run_acceptance: cannot run acceptance until all engine scripts exist", file=sys.stderr)
        return 2

    # 0b) benchmarks must exist --------------------------------------------
    for path in (DIALOGUE, FACTS, DOC, TABLE, HELDOUT, HELDOUT_FACTS):
        if not path.is_file():
            print(f"missing benchmark: {path.relative_to(ROOT)} (run python benchmarks/make_bench.py)",
                  file=sys.stderr)
            return 2

    facts_data = json.loads(FACTS.read_text(encoding="utf-8"))
    facts = facts_data.get("facts", facts_data) if isinstance(facts_data, dict) else facts_data
    heldout_data = json.loads(HELDOUT_FACTS.read_text(encoding="utf-8"))
    heldout_facts = heldout_data.get("facts", heldout_data) if isinstance(heldout_data, dict) else heldout_data

    # Honour a caller-supplied TOKEN_FORGE_HOME; otherwise make a fresh temp dir.
    env_home = os.environ.get("TOKEN_FORGE_HOME")
    if env_home:
        home = env_home
        os.makedirs(home, exist_ok=True)
        created_home = False
    else:
        home = tempfile.mkdtemp(prefix="tf-accept-")
        created_home = True

    checks: list[dict] = []
    try:
        # 1) compress the benchmarks ---------------------------------------
        dialogue_sum, m_d = compress_file(home, DIALOGUE)
        doc_sum, m_doc = compress_file(home, DOC)
        table_sum, m_t = compress_file(home, TABLE)
        heldout_sum, m_h = compress_file(home, HELDOUT)
        compress_errors = []
        for name, s, m in (("dialogue_100k.txt", dialogue_sum, m_d),
                           ("doc_long.txt", doc_sum, m_doc),
                           ("table.csv", table_sum, m_t),
                           ("heldout_100k.txt", heldout_sum, m_h)):
            if s is None or not s.get("doc_id"):
                compress_errors.append(f"{name}: rc={m.get('returncode')} stderr={m.get('stderr','')[-300:]}")

        if compress_errors or dialogue_sum is None:
            print("compression failed on benchmarks:", *compress_errors, sep="\n  ", file=sys.stderr)
            return 2

        doc_ids = {}
        if dialogue_sum:
            doc_ids["dialogue_100k"] = dialogue_sum["doc_id"]
        if doc_sum:
            doc_ids["doc_long"] = doc_sum["doc_id"]
        if table_sum:
            doc_ids["table"] = table_sum["doc_id"]

        # A1
        checks.append(check_a1(dialogue_sum))
        # A2
        checks.append(check_a2(home, doc_ids["dialogue_100k"], facts))
        # A3
        cards = load_l1_cards(home, doc_ids["dialogue_100k"]) or []
        checks.append(check_a3(home, doc_ids["dialogue_100k"], cards))
        # A4
        checks.append(check_a4(home))
        # A5
        checks.append(check_a5())
        # A6
        checks.append(check_a6(home, doc_ids))
        # A7
        heldout_doc_id = heldout_sum["doc_id"] if heldout_sum else None
        checks.append(check_a7(heldout_sum, home, heldout_doc_id, heldout_facts))
        # A8
        checks.append(check_a8(home, doc_ids["dialogue_100k"]))

        all_pass = all(c["status"] == PASS for c in checks)

        result = {
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "token_forge_home": home,
            "benchmarks": {
                "dialogue_100k": dialogue_sum,
                "doc_long": doc_sum,
                "table": table_sum,
                "heldout_100k": heldout_sum,
            },
            "doc_ids": doc_ids,
            "checks": checks,
            "all_pass": all_pass,
        }

        # 4) evidence files (opt-in only) ------------------------------------
        written = []
        if args.out:
            out_dir = Path(args.out)
            out_dir.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d-%H%M%S")
            ts_path = out_dir / f"acceptance-{ts}.json"
            latest_path = out_dir / "acceptance-latest.json"
            payload = json.dumps(result, ensure_ascii=False, indent=2)
            ts_path.write_text(payload, encoding="utf-8")
            latest_path.write_text(payload, encoding="utf-8")
            written = [str(ts_path), str(latest_path)]
        elif args.write_evidence:
            EVIDENCE.mkdir(parents=True, exist_ok=True)
            ts = time.strftime("%Y%m%d-%H%M%S")
            ts_path = EVIDENCE / f"acceptance-{ts}.json"
            latest_path = EVIDENCE / "acceptance-latest.json"
            payload = json.dumps(result, ensure_ascii=False, indent=2)
            ts_path.write_text(payload, encoding="utf-8")
            latest_path.write_text(payload, encoding="utf-8")
            written = [str(ts_path), str(latest_path)]

        # print table --------------------------------------------------------
        print(f"\n{'ID':<4}{'CHECK':<20}{'STATUS':<8}DETAIL")
        print("-" * 100)
        for c in checks:
            print(f"{c['id']:<4}{c['name']:<20}{c['status']:<8}{c['detail']}")
        print("-" * 100)
        print(f"ALL_PASS = {all_pass}")
        for w in written:
            print(f"evidence: {w}")
        if args.keep_home:
            print(f"home: {home}")
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if all_pass else 1
    finally:
        if not args.keep_home and created_home:
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
