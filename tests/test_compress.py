#!/usr/bin/env python3
"""token-forge engine tests.

Run from the token-forge directory:
    python -m unittest discover -s tests

No hard-coded paths: the data home is a per-run temp dir passed through
TOKEN_FORGE_HOME, so the tests never touch the real ~/.qoder-cn data.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
BENCH = ROOT / "benchmarks"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import compressor_core as cc  # noqa: E402
import forge_common as fc  # noqa: E402


def _run(script: str, *args: str, env: dict | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    if env:
        e.update(env)
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=e, timeout=timeout, cwd=str(ROOT))


class ForgeEnv(unittest.TestCase):
    """Base class: fresh TOKEN_FORGE_HOME per test."""

    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="tf_test_")
        self.home = Path(self._tmp) / "forge-home"
        self._old_env = os.environ.get("TOKEN_FORGE_HOME")
        os.environ["TOKEN_FORGE_HOME"] = str(self.home)
        self.env = {"TOKEN_FORGE_HOME": str(self.home)}

    def tearDown(self) -> None:
        if self._old_env is None:
            os.environ.pop("TOKEN_FORGE_HOME", None)
        else:
            os.environ["TOKEN_FORGE_HOME"] = self._old_env
        shutil.rmtree(self._tmp, ignore_errors=True)

    # helpers
    def compress(self, text: str, *extra: str) -> dict:
        # stdin, not --text: Windows command lines cap at ~32k chars
        e = dict(os.environ)
        e.update(self.env)
        p = subprocess.run([sys.executable, str(SCRIPTS / "compress.py"), "-", "--json", *extra],
                           input=text.encode("utf-8"), capture_output=True, env=e, timeout=300, cwd=str(ROOT))
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        return json.loads(p.stdout.decode("utf-8"))

    def compress_file(self, path: Path, *extra: str) -> dict:
        p = _run("compress.py", str(path), "--json", *extra, env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def verify(self, doc_id: str) -> tuple[int, dict]:
        p = _run("verify_lossless.py", doc_id, "--json", env=self.env)
        return p.returncode, json.loads(p.stdout)

    def recall(self, doc_id: str, query: str) -> dict:
        p = _run("recall.py", doc_id, query, "--json", env=self.env)
        return json.loads(p.stdout)


DIALOGUE_SAMPLE = (
    "小王: 先把节奏对一下：明天 9:30 开评审会，地点 3 楼会议室。\n"
    "小李: 好的，我把草案准备好，下午发给你。\n"
    "小王: 如果接口延迟超过 200ms 就必须回滚，并且禁止直接改生产配置。\n"
    "小李: 明白，重试次数定在 3 次，不能超过 5 次。\n"
    "小王: 客户原话是「绝不能丢任何一条数据」，这句话一个字不能改。\n"
    "小李: TODO：周五前补 12 个回归用例。\n"
    "小王: 上次踩坑的教训是时区没处理，后来查了 8 小时才发现。\n"
    "小李: 决定改用 SQLite 存索引，文件在 /var/lib/tokenforge/index.db。\n"
)


class TestCompress(ForgeEnv):
    def test_a_100k_dialogue_index_and_ratio(self):
        text = (BENCH / "dialogue_100k.txt").read_text(encoding="utf-8")
        self.assertGreaterEqual(len(text), 100_000)
        res = self.compress(text, "--max-index-chars", "1000", "--no-tokens")
        self.assertEqual(res["input_chars"], len(text.replace("\r\n", "\n")))
        self.assertLessEqual(res["index_chars"], 1000)
        self.assertGreaterEqual(res["ratio_chars"], 100.0)
        self.assertTrue(res["index_fits"])
        # index file on disk matches the reported size and each line <= 40 chars
        idx_path = self.home / "store" / "L2" / f"{res['doc_id']}.jsonl"
        idx_text = idx_path.read_text(encoding="utf-8")
        self.assertEqual(len(idx_text), res["index_chars"])
        for line in idx_text.split("\n"):
            self.assertLessEqual(len(line), 40, line)
            # compact row: "<seq>." + optional short (the kind lives in L1)
            self.assertRegex(line, r"^\d+\. ?")
        # L0 exists and holds the original
        l0 = self.home / "store" / "L0" / f"{res['doc_id']}.txt"
        self.assertTrue(l0.exists())
        self.assertGreaterEqual(len(l0.read_text(encoding="utf-8")), len(text))

    def test_b_numbers_never_lost(self):
        text = (BENCH / "dialogue_100k.txt").read_text(encoding="utf-8")
        text = text.replace("\r\n", "\n")
        res = self.compress(text, "--no-tokens")
        cards = fc.load_cards(res["doc_id"], self.home)
        joined = "\n".join(c["text"] for c in cards)
        # every number token of the original (dates like 2026-11-08 stay whole) is in some card
        orig_nums = cc.numbers_in(text)
        card_nums = cc.numbers_in(joined)
        missing = sorted(n for n in orig_nums - card_nums if not any(n in big for big in card_nums))
        self.assertEqual(missing, [], f"numbers lost: {missing[:20]}")
        # and no plain regex digit run disappears either (single digits inside dates are covered)
        plain = re.compile(r"\d+(?:\.\d+)?%?")
        joined_plain = set(plain.findall(joined))
        missing_plain = sorted(set(plain.findall(text)) - joined_plain)
        self.assertEqual(missing_plain, [], f"plain digit runs lost: {missing_plain[:20]}")

    def test_c_negations_preserved(self):
        text = (BENCH / "dialogue_100k.txt").read_text(encoding="utf-8").replace("\r\n", "\n")
        res = self.compress(text, "--no-tokens")
        cards = fc.load_cards(res["doc_id"], self.home)
        joined = "\n".join(c["text"] for c in cards)
        for neg in ("禁止", "不要", "不得", "不"):
            self.assertIn(neg, joined)
        # every negation word occurrence of the original is in some card
        neg_re = re.compile(r"不|没|没有|禁止|勿|别|无|非|严禁")
        orig_negs = set(neg_re.findall(text))
        card_negs = set(neg_re.findall(joined))
        self.assertEqual(sorted(orig_negs - card_negs), [], "negation words lost")
        # full signal check via the verifier
        code, rep = self.verify(res["doc_id"])
        self.assertEqual(code, 0, rep["mismatches"])
        self.assertTrue(rep["checks"]["signals"])

    def test_d_idempotency(self):
        r1 = self.compress(DIALOGUE_SAMPLE)
        r2 = self.compress(DIALOGUE_SAMPLE)
        self.assertEqual(r1["doc_id"], r2["doc_id"])
        for k in ("input_chars", "input_tokens", "index_chars", "cards_count", "kept_hard_count", "dropped_count"):
            self.assertEqual(r1[k], r2[k], k)
        conn = fc.connect(fc.db_path(self.home))
        try:
            n_docs = conn.execute("SELECT COUNT(*) FROM documents WHERE id=?", (r1["doc_id"],)).fetchone()[0]
            n_cards = conn.execute("SELECT COUNT(*) FROM cards WHERE doc_id=?", (r1["doc_id"],)).fetchone()[0]
            n_idx = conn.execute("SELECT COUNT(*) FROM index_rows WHERE doc_id=?", (r1["doc_id"],)).fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(n_docs, 1)
        self.assertEqual(n_cards, r1["cards_count"])
        self.assertLessEqual(n_idx, r1["cards_count"])
        # global index.jsonl has one line for the doc
        gi = (self.home / "store" / "L2" / "index.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(sum(1 for ln in gi if r1["doc_id"] in ln), 1)
        # CRLF input normalizes to the same doc id
        r3 = self.compress(DIALOGUE_SAMPLE.replace("\n", "\r\n"))
        self.assertEqual(r3["doc_id"], r1["doc_id"])

    def test_e_verify_pass_and_tamper(self):
        res = self.compress(DIALOGUE_SAMPLE)
        doc_id = res["doc_id"]
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 0, rep["mismatches"])
        self.assertTrue(rep["pass"])
        self.assertTrue(rep["checks"]["verbatim"])
        l1 = self.home / "store" / "L1" / f"{doc_id}.json"
        original = l1.read_text(encoding="utf-8")
        cards = json.loads(original)

        # -- direction 1: remove a number (and a negation) -> FAIL
        tampered = [dict(c) for c in cards]
        hit = next(c for c in tampered if "200ms" in c["text"])
        hit["text"] = hit["text"].replace("200ms", "")
        l1.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 2, rep)
        self.assertFalse(rep["pass"])
        self.assertTrue(rep["mismatches"].get("missing_signal") or rep["mismatches"].get("verbatim"))

        # -- direction 2: non-verbatim + reversed number 100->101 style -> FAIL
        tampered = [dict(c) for c in cards]
        hit = next(c for c in tampered if "200ms" in c["text"])
        hit["text"] = hit["text"].replace("200ms", "201ms")
        l1.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 2)
        self.assertTrue(rep["mismatches"].get("verbatim"))
        self.assertTrue(rep["mismatches"].get("tamper"))

        # -- direction 3: flip a negation 不->必 (不 能 -> 必 能) -> FAIL
        tampered = [dict(c) for c in cards]
        hit = next(c for c in tampered if "不能" in c["text"])
        hit["text"] = hit["text"].replace("不能", "必能")
        l1.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 2)
        self.assertTrue(rep["mismatches"].get("tamper"))

        # -- direction 4: drop a whole card -> FAIL
        tampered = [c for c in cards if "时区" not in c["text"]]
        l1.write_text(json.dumps(tampered, ensure_ascii=False), encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 2)
        self.assertTrue(rep["mismatches"].get("missing_signal"))

        # restore -> PASS again
        l1.write_text(original, encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 0, rep["mismatches"])

    def test_f_recall_exact_bytes(self):
        res = self.compress(DIALOGUE_SAMPLE)
        doc_id = res["doc_id"]
        l0 = (self.home / "store" / "L0" / f"{doc_id}.txt").read_text(encoding="utf-8")
        lines = cc.l0_record_lines(l0)
        for query, expect in (("回滚 200ms", "200ms"), ("SQLite", "SQLite"), ("重试次数", "3 次"),
                              ("绝对不能", "绝不能"), ("会议 9:30", "9:30")):
            r = self.recall(doc_id, query)
            self.assertTrue(r["found"], (query, r))
            self.assertTrue(r["exact"], (query, r))
            self.assertIn(expect, r["l0_excerpt"], (query, r["l0_excerpt"]))
            self.assertIn(expect, r["card"]["text"], (query, r["card"]))
            ptr = cc.parse_pointer(r["pointer"])
            self.assertIsNotNone(ptr)
            _, s, e = ptr
            self.assertEqual(r["l0_excerpt"], "\n".join(lines[s - 1:e]))
            self.assertEqual(r["slice_sha256"], fc.sha256_bytes(r["l0_excerpt"].encode("utf-8")))

    def test_small_index_budget_is_honest(self):
        # a tiny budget cannot hold all numbers/negations: must report it, not pretend
        text = (BENCH / "doc_long.txt").read_text(encoding="utf-8")[:4000]
        res = self.compress(text, "--max-index-chars", "120", "--no-tokens")
        self.assertFalse(res["index_fits"])
        self.assertIn("note", res)
        self.assertIn("区间", res["note"])
        self.assertIn("L1", res["note"])
        self.assertGreater(res["index_chars"], 120)
        code, rep = self.verify(res["doc_id"])
        self.assertEqual(code, 0, rep["mismatches"])


# Adversarial corpus (review-adversarial.md finding 2): CJK-glued dates, nested negations, numbers in
# code/SQL/commands, decimals, JSON-literal lines, multi-line quotes, mixed proper names.
ADVERSARIAL_LINES = [
    "助手: 对齐一下：region: ap-east-1",
    "用户: 二期在2027-03-01启动，预算 4200 元。",
    "用户: 评审会在2027-03-01召开，二期随后启动。",
    '助手: 配置写成 {"region": "ap-east-1", "replicas": 3} 就行',
    "助手: 不是不可以，但不得不先确认，并非无需评审。",
    "用户: 三次重试，二〇二六年十二月二十日之前上线。",
    "助手: 跑 pytest --maxfail=3 -x；SQL 里 LIMIT 50；export TOKEN_TTL=3600",
    "用户: 内存 1048576 字节，失败率 2.5%，偏移 -5，比例 12.5 : 1，版本 v1.2.3",
    "助手: 组件用 API Gateway v2、GPT-4o、PostgreSQL-16.4。",
    "用户: 客户原话是「先验证，再发布。不要跳过。「嵌套」也不行」这句别改。",
    "助手: 决定：每次发布前都必须校验 sha256 摘要。",
    "用户: TODO: 补齐 region: us-west-2 的回归用例",
    "助手: 命令：git log --oneline -5 && python scripts/verify_lossless.py abc123",
    "用户: 路径 D:\\data\\a b\\file.txt 不能有空格问题。",
    "助手: 踩坑：时区没处理导致日期错位，根因是用了本地时间。",
    "用户: ok",
    "助手: 好的",
    "用户: 详见 https://example.com/docs?x=1&y=2，别漏了。",
    "助手: 备份文件 bak_2026-12-20.tar.gz 待定。",
    "用户: 如果超过 200ms 就回滚（否则直接告警）。",
]


class TestRegressionF1(ForgeEnv):
    """F1: verify_lossless must catch a dropped mandatory card even when seqs are renumbered."""

    def test_drop_mandatory_card_and_renumber_still_fails(self):
        # whole-document case: drop a card carrying a unique number AND renumber seqs 1..N,
        # so nothing is left for the seq-contiguity check to notice.
        # NOTE: '200' is also a substring of '4200' in another card, so the all-cards
        # token check cannot see it either — only the pointer-range coverage check can.
        text = (BENCH / "dialogue_100k.txt").read_text(encoding="utf-8")
        res = self.compress(text, "--no-tokens")
        doc_id = res["doc_id"]
        l1 = self.home / "store" / "L1" / f"{doc_id}.json"
        cards = json.loads(l1.read_text(encoding="utf-8"))
        victim = next(c for c in cards if "200GB" in c["text"])
        kept = [dict(c) for c in cards if c["seq"] != victim["seq"]]
        for i, c in enumerate(kept, 1):
            c["seq"] = i
        l1.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 2, rep)
        self.assertFalse(rep["pass"])
        self.assertIn("coverage", rep["mismatches"], rep["mismatches"])
        self.assertTrue(any("'200'" in it for it in rep["mismatches"]["coverage"]), rep["mismatches"])
        # structure is clean (seqs 1..N): only the pointer-range coverage check sees the loss
        self.assertTrue(rep["checks"]["structure"])

    def test_drop_mandatory_card_shared_token_still_fails(self):
        # a mandatory card whose only number also appears in ANOTHER card: the all-card
        # token check passes, so only the pointer-range coverage check can see the drop
        text = ("小王: 今天走了 3 次评审。\n"
                "小李: 3 次评审之后，禁止发布未验收版本。\n")
        res = self.compress(text)
        doc_id = res["doc_id"]
        l1 = self.home / "store" / "L1" / f"{doc_id}.json"
        cards = json.loads(l1.read_text(encoding="utf-8"))
        victim = next(c for c in cards if "禁止" in c["text"])
        kept = [dict(c) for c in cards if c["seq"] != victim["seq"]]
        for i, c in enumerate(kept, 1):
            c["seq"] = i
        l1.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 2, rep)
        self.assertFalse(rep["pass"])
        self.assertIn("coverage", rep["mismatches"], rep["mismatches"])
        self.assertTrue(any("'禁止'" in it for it in rep["mismatches"]["coverage"]), rep["mismatches"])

    def test_drop_gist_card_is_not_allowed_r1(self):
        # R1: dropping ANY card (even a non-mandatory gist) and renumbering seqs must FAIL.
        # The per-token coverage cannot see it (no required signal lives on the gist); the
        # manifest written by compress (card_count + sha256 of the canonical L1 JSON) can.
        text = (BENCH / "dialogue_100k.txt").read_text(encoding="utf-8")
        res = self.compress(text, "--no-tokens")
        doc_id = res["doc_id"]
        l1 = self.home / "store" / "L1" / f"{doc_id}.json"
        cards = json.loads(l1.read_text(encoding="utf-8"))
        gist = next((c for c in cards if c["kind"] == "gist"), None)
        self.assertIsNotNone(gist, "expected at least one gist card in the 100k benchmark")
        kept = [dict(c) for c in cards if c["seq"] != gist["seq"]]
        for i, c in enumerate(kept, 1):
            c["seq"] = i
        l1.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 2, rep)
        self.assertFalse(rep["pass"])
        self.assertIn("manifest", rep["mismatches"], rep["mismatches"])
        self.assertNotIn("coverage", rep["mismatches"])  # gist is not mandatory: structural checks are clean

    def test_manifest_roundtrip_and_tamper_detection(self):
        # R1: the manifest exists for every compressed doc, matches the pristine cards (PASS),
        # and a drop + renumber of a dec/todo/prop card is a manifest mismatch (FAIL).
        res = self.compress(DIALOGUE_SAMPLE)
        doc_id = res["doc_id"]
        manifest_path = self.home / "store" / "L1" / f"{doc_id}.manifest.json"
        self.assertTrue(manifest_path.exists())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        self.assertEqual(manifest["doc_id"], doc_id)
        l1 = self.home / "store" / "L1" / f"{doc_id}.json"
        cards = json.loads(l1.read_text(encoding="utf-8"))
        self.assertEqual(manifest["card_count"], len(cards))
        self.assertEqual(manifest["cards_sha256"], fc.sha256_text(l1.read_text(encoding="utf-8")))
        self.assertIn("signals_digest", manifest)
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 0, rep["mismatches"])
        self.assertTrue(rep["checks"]["manifest"])
        # drop a non-mandatory card (dec) and renumber -> manifest mismatch
        victim = next(c for c in cards if c["kind"] == "dec")
        kept = [dict(c) for c in cards if c["seq"] != victim["seq"]]
        for i, c in enumerate(kept, 1):
            c["seq"] = i
        l1.write_text(json.dumps(kept, ensure_ascii=False), encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 2, rep)
        self.assertIn("manifest", rep["mismatches"], rep["mismatches"])
        # a fresh compress rewrites the manifest (idempotent, verify PASS again)
        self.compress(DIALOGUE_SAMPLE)
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 0, rep["mismatches"])

    def test_realign_to_renumbered_logical_line_is_caught_as_line_drift(self):
        # a weak tamper: keep the card, renumber cards, but point #N at another line that lacks the token
        res = self.compress(DIALOGUE_SAMPLE)
        doc_id = res["doc_id"]
        l1 = self.home / "store" / "L1" / f"{doc_id}.json"
        cards = json.loads(l1.read_text(encoding="utf-8"))
        hit = next(c for c in cards if "200ms" in c["text"])
        hit["pointer"] = cc.make_pointer(doc_id, 1, 1)
        l1.write_text(json.dumps(cards, ensure_ascii=False), encoding="utf-8")
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 2)
        self.assertTrue(rep["mismatches"].get("verbatim") or rep["mismatches"].get("coverage"),
                        rep["mismatches"])


class TestRegressionF2(ForgeEnv):
    """F2/F2b: compressor output must always pass verify_lossless; CJK-glued dates are signals."""

    def test_speaker_prefix_colon_gist_is_verbatim(self):
        # old bug: gist emitted 'region ap-east-1' (second prefix stripped, colon dropped)
        # -> verify rejected the compressor's own L1 output. Now the line is either a
        # verbatim card or a pointer; verify must always pass.
        res = self.compress("助手: 对齐一下：region: ap-east-1")
        code, rep = self.verify(res["doc_id"])
        self.assertEqual(code, 0, rep["mismatches"])
        raw = (self.home / "store" / "L0" / f"{res['doc_id']}.txt").read_text(encoding="utf-8")
        line = raw.strip().split("\t", 1)[1]
        for c in fc.load_cards(res["doc_id"], self.home):
            self.assertIn(c["text"], line, c)
        # a line where the key:value fragment also carries a number still yields a
        # verbatim card carrying the colon (never 'region 2' without ':')
        res2 = self.compress("助手: 对齐一下：region: 2 副本")
        code, rep = self.verify(res2["doc_id"])
        self.assertEqual(code, 0, rep["mismatches"])
        cards = fc.load_cards(res2["doc_id"], self.home)
        self.assertTrue(cards, "expected the mandatory card for the number")
        for c in cards:
            self.assertIn(c["text"], "助手: 对齐一下：region: 2 副本", c)
        self.assertTrue(any("region:" in c["text"] for c in cards), cards)

    def test_compress_then_verify_fixpoint_on_adversarial_corpus(self):
        text = "\n".join(ADVERSARIAL_LINES) + "\n"
        res = self.compress(text)
        self.assertGreater(res["cards_count"], 0)
        code, rep = self.verify(res["doc_id"])
        self.assertEqual(code, 0, rep["mismatches"])
        # every card text is verbatim in the L0 line(s) its pointer names
        lines = cc.l0_lines_from_disk(res["doc_id"], self.home)
        for c in fc.load_cards(res["doc_id"], self.home):
            _, s, e = cc.parse_pointer(c["pointer"])
            region = "\n".join(lines[s - 1:e])
            self.assertIn(c["text"], region, c)

    def test_cjk_glued_date_is_a_signal_and_gets_a_mandatory_card(self):
        sig = cc.find_signals("二期在2027-03-01启动")
        self.assertTrue(sig.has_number, sig)
        self.assertIn("2027-03-01", sig.matches)
        text = "用户: 评审会在2027-03-01召开，二期随后启动。\n"
        res = self.compress(text)
        cards = fc.load_cards(res["doc_id"], self.home)
        hits = [c for c in cards if "2027-03-01" in c["text"]]
        self.assertTrue(hits, cards)
        self.assertTrue(any(c.get("kind") == "num" for c in hits), hits)
        # the verifier's own extractor finds the date and the coverage check confirms it is in a card
        lines = cc.l0_lines_from_disk(res["doc_id"], self.home)
        toks = [t for _, k, t in __import__("verify_lossless")._extract_tokens(lines) if k == "num"]
        self.assertEqual(toks, ["2027-03-01"])
        code, rep = self.verify(res["doc_id"])
        self.assertEqual(code, 0, rep["mismatches"])
        self.assertTrue(rep["checks"]["coverage"])


class TestRegressionF3(ForgeEnv):
    """F3: L2/index.jsonl is byte-identical across fresh homes; empty input emits strict JSON."""

    def test_index_jsonl_relative_and_identical_across_homes(self):
        table = BENCH / "table.csv"
        hashes = []
        lines = []
        homes = []
        for _ in range(2):
            h = Path(tempfile.mkdtemp(prefix="tf_f3_"))
            homes.append(h)
            p = _run("compress.py", str(table), "--json", env={"TOKEN_FORGE_HOME": str(h)})
            self.assertEqual(p.returncode, 0, p.stderr)
            idx = h / "store" / "L2" / "index.jsonl"
            raw = idx.read_bytes()
            hashes.append(hashlib.sha256(raw).hexdigest())
            row = json.loads(raw.decode("utf-8").strip())
            lines.append(row)
        try:
            self.assertEqual(hashes[0], hashes[1])
            self.assertEqual(lines[0]["path"], lines[1]["path"])
            self.assertFalse(os.path.isabs(lines[0]["path"]), lines[0]["path"])
            self.assertRegex(lines[0]["path"], r"^L2/[0-9a-f]{12}\.jsonl$")
            # the relative path resolves under the home
            self.assertTrue((homes[0] / "store" / lines[0]["path"]).exists())
            self.assertTrue((homes[1] / "store" / lines[1]["path"]).exists())
        finally:
            for h in homes:
                shutil.rmtree(h, ignore_errors=True)

    def test_empty_input_summary_is_strict_json(self):
        e = dict(os.environ)
        e.update(self.env)
        p = subprocess.run([sys.executable, str(SCRIPTS / "compress.py"), "--text", "", "--json", "--no-tokens"],
                           capture_output=True, env=e, timeout=120, cwd=str(ROOT))
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))

        def reject_constant(c):
            raise ValueError(f"non-standard JSON constant: {c}")

        summary = json.loads(p.stdout.decode("utf-8"), parse_constant=reject_constant)
        self.assertEqual(summary["input_chars"], 0)
        self.assertIsNone(summary["ratio_chars"])
        self.assertIsNone(summary["ratio_tokens"])

    def test_summary_reports_dropped_cards_and_segments(self):
        res = self.compress(DIALOGUE_SAMPLE)
        self.assertIn("dropped_cards", res)
        self.assertIn("dropped_segments", res)
        self.assertIn("dropped_meaning", res)
        self.assertIsInstance(res["dropped_cards"], int)
        self.assertIsInstance(res["dropped_segments"], int)
        # dropped_cards counts cards that did not make it into L1 (not pointer segments)
        self.assertLessEqual(res["dropped_cards"], res["dropped_segments"])


class TestRegressionR2(ForgeEnv):
    """R2: CJK-numeral dates, negative numbers glued to CJK, bare CJK names are signals
    that get a mandatory L1 card and are recallable."""

    R2_LINES = ("用户: 备案信息的日期是二〇二七年五月九日，错一个字都要重提。\n"
                "研发: 对齐一下：节点池的下限是 -3 度，低于这个就停。\n"
                "用户: 同步：负责人是林岚，出问题直接找她。\n")

    def test_signal_patterns_detect_cjk_date_signed_number_and_name(self):
        sig = cc.find_signals("备案信息的日期是二〇二七年五月九日")
        self.assertTrue(sig.has_number, sig)
        self.assertIn("二〇二七年五月九日", sig.matches)
        sig = cc.find_signals("节点池的下限是 -3 度")
        self.assertTrue(sig.has_number, sig)
        self.assertIn("-3", sig.matches)
        sig = cc.find_signals("节点池的下限是-3度")
        self.assertTrue(sig.has_number, sig)
        sig = cc.find_signals("负责人是林岚")
        self.assertIn("prop", sig.kinds, sig)
        self.assertIn("林岚", sig.matches)
        # a non-name after the cue is not a prop ('服务叫 EdgeGate-3.2' -> no CJK name)
        self.assertNotIn("EdgeGate", cc.find_signals("服务叫 EdgeGate-3.2").matches)

    def test_r2_facts_get_l1_cards_pass_verify_and_are_recallable(self):
        res = self.compress(self.R2_LINES)
        doc_id = res["doc_id"]
        cards = fc.load_cards(doc_id, self.home)
        # each fact keeps its key token on an L1 card
        for key, want_kind in (("二〇二七年五月九日", "num"), ("-3 度", "num"), ("林岚", "prop")):
            hits = [c for c in cards if key in c["text"]]
            self.assertTrue(hits, f"no card for {key!r}: {cards}")
            self.assertTrue(any(c.get("kind") == want_kind for c in hits), hits)
        self.assertTrue(any(c.get("mandatory") for c in cards if "二〇二七年五月九日" in c["text"]))
        self.assertTrue(any(c.get("mandatory") for c in cards if "-3 度" in c["text"]))
        code, rep = self.verify(doc_id)
        self.assertEqual(code, 0, rep["mismatches"])
        # recallable by question summary
        for query, key in (("备案信息的日期是哪天？", "二〇二七年五月九日"),
                           ("节点池的下限温度是多少？", "-3 度"),
                           ("负责人是谁", "林岚")):
            r = self.recall(doc_id, query)
            self.assertTrue(r["found"], (query, r))
            self.assertIn(key, r["l0_excerpt"], (query, r["l0_excerpt"]))
            self.assertEqual(r.get("route"), "card")


class TestRegressionR4(ForgeEnv):
    """R4: L2 rows keep a 1-letter kind marker and, when the budget allows, a verbatim
    CJK head; the <=1000-char budget still holds on the 100k benchmark."""

    def test_l2_rows_have_kind_marker_and_semantic_head(self):
        res = self.compress(DIALOGUE_SAMPLE)
        idx_text = (self.home / "store" / "L2" / f"{res['doc_id']}.jsonl").read_text(encoding="utf-8")
        rows = idx_text.split("\n")
        self.assertTrue(rows)
        for row in rows:
            # <seq>.<kind-letter>[ <head>], never a bare '<seq>.'
            self.assertRegex(row, r"^\d+\.[ngcdqtlmpsx]( |$)")
        # with a small doc the budget allows heads: at least one CJK head is present
        self.assertTrue(any(re.search(r"^\d+\.[a-z] [\u4e00-\u9fff]", row) for row in rows), rows)

    def test_doc_long_l2_rows_have_kind_letter(self):
        text = (BENCH / "doc_long.txt").read_text(encoding="utf-8")
        res = self.compress(text, "--max-index-chars", "4000", "--no-tokens")
        rows = (self.home / "store" / "L2" / f"{res['doc_id']}.jsonl").read_text(encoding="utf-8").split("\n")
        self.assertTrue(rows)
        for row in rows:
            self.assertRegex(row, r"^\d+\.[ngcdqtlmpsx]( |$)")
        # doc_long's mandatory floor exceeds a 1000 budget, but with --max-index-chars 4000
        # the leftover budget buys CJK heads
        self.assertTrue(any(re.search(r"^\d+\.[a-z] [\u4e00-\u9fff]", row) for row in rows), rows[:5])

    def test_dialogue_100k_index_budget_holds_with_kind_marked_rows(self):
        text = (BENCH / "dialogue_100k.txt").read_text(encoding="utf-8")
        res = self.compress(text, "--max-index-chars", "1000", "--no-tokens")
        self.assertLessEqual(res["index_chars"], 1000)
        idx_text = (self.home / "store" / "L2" / f"{res['doc_id']}.jsonl").read_text(encoding="utf-8")
        rows = idx_text.split("\n")
        self.assertEqual(len(idx_text), res["index_chars"])
        self.assertGreater(len(rows), 0)
        for row in rows:
            self.assertLessEqual(len(row), 40, row)
            # every row carries its kind letter; never the old bare "<seq>."
            self.assertRegex(row, r"^\d+\.[ngcdqtlmpsx]( |$)")
        # per-card floor fits this budget: the existing per-card format is unchanged
        self.assertEqual(res.get("index_mode"), "cards")

    def test_doc_long_adaptive_range_index_fits_1000_and_keeps_l1(self):
        text = (BENCH / "doc_long.txt").read_text(encoding="utf-8")
        res = self.compress(text, "--max-index-chars", "1000", "--no-tokens")
        self.assertTrue(res["index_fits"], res)
        self.assertLessEqual(res["index_chars"], 1000)
        self.assertEqual(res["cards_count"], 474)
        self.assertEqual(res["mandatory_count"], 416)
        self.assertEqual(res.get("index_mode"), "ranges")
        note = res.get("note", "")
        self.assertIn("区间", note)
        self.assertIn("L1", note)
        self.assertIn("未删卡", note)
        idx_text = (self.home / "store" / "L2" / f"{res['doc_id']}.jsonl").read_text(encoding="utf-8")
        self.assertEqual(len(idx_text), res["index_chars"])
        rows = idx_text.split("\n")
        self.assertTrue(rows)
        cards = fc.load_cards(res["doc_id"], self.home)
        self.assertEqual(len(cards), 474)
        by_seq = {c["seq"]: c for c in cards}
        mandatory = {c["seq"] for c in cards if c.get("mandatory")}
        covered = []
        for row in rows:
            m = re.match(r"^(\d+)-(\d+)\.([ngcdqtlmpsx*])$", row)
            self.assertIsNotNone(m, row)
            s, e, letter = int(m.group(1)), int(m.group(2)), m.group(3)
            self.assertTrue(1 <= s <= e, row)
            self.assertLessEqual(e - s + 1, 8, row)
            seqs = list(range(s, e + 1))
            covered.extend(seqs)
            self.assertTrue(all(q in mandatory for q in seqs), row)
            kinds = {by_seq[q]["kind"] for q in seqs}
            if letter == "*":
                self.assertGreater(len(kinds), 1, row)
            else:
                self.assertEqual(len(kinds), 1, row)
                self.assertEqual(cc.KIND_LETTER[next(iter(kinds))], letter, row)
        self.assertEqual(sorted(covered), sorted(mandatory))
        code, rep = self.verify(res["doc_id"])
        self.assertEqual(code, 0, rep["mismatches"])
        self.assertTrue(rep["pass"])
        self.assertTrue(rep["checks"]["manifest"])
        self.assertTrue(rep["checks"]["coverage"])
        # DB index_rows use the start seq and point at the first card of the range
        conn = fc.connect(fc.db_path(self.home))
        try:
            db_rows = conn.execute(
                "SELECT seq, text, pointer FROM index_rows WHERE doc_id=? ORDER BY seq",
                (res["doc_id"],)).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(db_rows), len(rows))
        for r in db_rows:
            start = int(r["text"].split("-")[0])
            self.assertEqual(r["seq"], start)
            self.assertEqual(r["pointer"], by_seq[start]["pointer"])
        # recall reads L1 cards, so it is unaffected by the range-only L2
        rec = self.recall(res["doc_id"], "单节点并发上限是多少？")
        self.assertTrue(rec["found"], rec)
        self.assertIn("904", rec["l0_excerpt"])

    def test_range_index_kind_letters_and_start_seq(self):
        kinds = {1: "num", 2: "neg", 3: "neg", 4: "num", 5: "gist", 6: "neg", 7: "neg"}
        cards = [
            {"seq": i, "kind": kinds[i], "text": f"事实 {i}",
             "pointer": f"p▸abcdef123456#L{i}-{i}"}
            for i in range(1, 8)
        ]
        mandatory = {1, 2, 3, 4, 6, 7}
        rows, index_text, dropped = cc.build_index(cards, max_chars=15, mandatory_seq=mandatory)
        self.assertEqual([r["text"] for r in rows], ["1-4.*", "6-7.g"])
        self.assertEqual([r["seq"] for r in rows], [1, 6])
        self.assertEqual([r["pointer"] for r in rows],
                         ["p▸abcdef123456#L1-1", "p▸abcdef123456#L6-6"])
        self.assertEqual(index_text, "1-4.*\n6-7.g")
        self.assertEqual(dropped, [5])

    def test_range_index_escalates_to_16_when_8_still_exceeds_budget(self):
        cards = [{"seq": i, "kind": "num", "text": f"数值事实 {i}",
                  "pointer": f"p▸abcdef123456#L{i}-{i}"} for i in range(1, 301)]
        rows, index_text, dropped = cc.build_index(cards, max_chars=200,
                                                   mandatory_seq=set(range(1, 301)))
        self.assertLessEqual(len(index_text), 200)
        self.assertTrue(rows)
        self.assertTrue(any(r["text"].count("-") == 1 for r in rows))
        spans = []
        for r in rows:
            m = re.match(r"^(\d+)-(\d+)\.n$", r["text"])
            self.assertIsNotNone(m, r["text"])
            spans.append(int(m.group(2)) - int(m.group(1)) + 1)
        self.assertTrue(any(span > 8 for span in spans), spans[:5])
        self.assertLessEqual(max(spans), 16)
        self.assertEqual(dropped, [])


if __name__ == "__main__":
    unittest.main()
