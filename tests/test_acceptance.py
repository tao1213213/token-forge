"""Standalone self-tests for the token-forge acceptance harness pieces.

These tests only depend on benchmarks/* and the harness scripts in this repo.
Run:  python -m unittest tests.test_acceptance -v
"""
from __future__ import annotations

import csv
import importlib.util
import io
import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BENCH = ROOT / "benchmarks"
DIALOGUE = BENCH / "dialogue_100k.txt"
FACTS = BENCH / "dialogue_facts.json"
HELDOUT = BENCH / "heldout_100k.txt"
HELDOUT_FACTS = BENCH / "heldout_facts.json"
DOC = BENCH / "doc_long.txt"
TABLE = BENCH / "table.csv"
MAKE_BENCH = BENCH / "make_bench.py"

REQUIRED_FACT_KINDS = ("numbers", "dates", "names", "negations", "decisions", "todos")
NEG_CHARS = "不没禁勿别无非要别非"


def _load_make_bench():
    spec = importlib.util.spec_from_file_location("token_forge_make_bench", MAKE_BENCH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


class BenchmarkFilesExistTest(unittest.TestCase):
    def test_bench_files_exist(self):
        for path in (DIALOGUE, FACTS, DOC, TABLE, MAKE_BENCH, HELDOUT, HELDOUT_FACTS):
            self.assertTrue(path.is_file(), f"missing benchmark file: {path}")
            self.assertGreater(path.stat().st_size, 0, f"empty benchmark file: {path}")

    def test_dialogue_size_at_least_100k_chars(self):
        text = DIALOGUE.read_text(encoding="utf-8")
        self.assertGreaterEqual(len(text), 100_000, f"dialogue has only {len(text)} chars")

    def test_heldout_size_at_least_100k_chars(self):
        text = HELDOUT.read_text(encoding="utf-8")
        self.assertGreaterEqual(len(text), 100_000, f"heldout has only {len(text)} chars")

    def test_doc_size_about_20k_chars(self):
        text = DOC.read_text(encoding="utf-8")
        self.assertGreaterEqual(len(text), 15_000, f"doc has only {len(text)} chars")
        self.assertLessEqual(len(text), 40_000, f"doc too large: {len(text)} chars")

    def test_table_about_50_rows(self):
        rows = list(csv.reader(io.StringIO(TABLE.read_text(encoding="utf-8"))))
        self.assertGreaterEqual(len(rows) - 1, 50, "table.csv needs ~50 data rows")
        header = rows[0]
        self.assertIn("product", header)
        self.assertIn("monthly_cost_cny", header)
        ci = header.index("monthly_cost_cny")
        for r in rows[1:]:
            int(r[ci])


class DialogueQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = DIALOGUE.read_text(encoding="utf-8")
        cls.lines = cls.text.split("\n")
        cls.mod = _load_make_bench()

    def test_speaker_tags_and_turns(self):
        tagged = [ln for ln in self.lines if re.match(r"^[^\s:：]{1,8}[:：] ", ln)]
        self.assertGreaterEqual(len(tagged), 200, "expected ~250 turns")
        speakers = {re.match(r"^([^\s:：]{1,8})[:：] ", ln).group(1) for ln in tagged}
        self.assertGreaterEqual(len(speakers), 2)

    def test_at_least_60_distinct_facts_present(self):
        facts = [f["fact"] for f in self.mod.FACTS]
        self.assertGreaterEqual(len(set(facts)), 60, "generator must define >=60 distinct facts")
        present = [f for f in facts if f in self.text]
        self.assertEqual(len(present), len(facts), "every defined fact must appear verbatim in dialogue")
        self.assertGreaterEqual(len(set(present)), 60)

    def test_fact_kinds_covered(self):
        checks = {
            "numbers": re.findall(r"\d+\s*(?:次|秒|元|QPS|GB|条|天|字|K|ms|%|MB|分|人)", self.text),
            "dates": re.findall(r"\d{4}-\d{2}-\d{2}", self.text),
            "names": [n for n in ("Harbor", "Codex", "QuietAgent", "SQLite", "Redis") if n in self.text],
            "negations": [n for n in ("不要删除备份", "禁止外网访问", "禁止在生产环境执行 DROP 语句") if n in self.text],
            "decisions": [n for n in ("决定改用 SQLite 存索引", "决定放弃 Redis 方案", "决定采用双写灰度") if n in self.text],
            "todos": [n for n in ("待办：补端到端测试", "待办：更新部署文档", "待办：清理旧版缓存") if n in self.text],
        }
        for kind in REQUIRED_FACT_KINDS:
            self.assertGreaterEqual(len(checks[kind]), 1, f"no {kind} facts found in dialogue")
        self.assertGreaterEqual(len(set(checks["numbers"])), 20)
        self.assertGreaterEqual(len(set(checks["dates"])), 1)
        self.assertGreaterEqual(len(set(checks["names"])), 5)

    def test_contains_realistic_filler_noise(self):
        self.assertIn("方向是对的", self.text)
        self.assertIn("减少返工", self.text)

    def test_filler_is_not_scrubbed_of_signals(self):
        """H1: filler must carry incidental numbers, negations, decisions/TODOs."""
        fact_lines = {f["line_hint"] for f in
                      json.loads(FACTS.read_text(encoding="utf-8"))["facts"]}
        filler_lines = [ln for i, ln in enumerate(self.lines, 1) if i not in fact_lines]
        with_digits = [ln for ln in filler_lines if re.search(r"\d", ln)]
        with_negs = [ln for ln in filler_lines if re.search(f"[{re.escape(NEG_CHARS)}]", ln)]
        self.assertGreater(len(with_digits), len(filler_lines) * 0.5,
                           "filler should carry incidental numbers")
        self.assertGreater(len(with_negs), len(filler_lines) * 0.5,
                           "filler should carry incidental negations")
        # incidental phrases that are NOT in the fact list must exist
        for phrase in ("大概两三天", "不太行", "没法确认", "别急着上线"):
            self.assertIn(phrase, self.text, f"missing incidental filler phrase {phrase!r}")


class DialogueFactsJsonTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = json.loads(FACTS.read_text(encoding="utf-8"))
        cls.lines = DIALOGUE.read_text(encoding="utf-8").split("\n")

    def _facts(self):
        if isinstance(self.data, dict):
            return self.data.get("facts", [])
        return self.data

    def test_has_20_entries(self):
        facts = self._facts()
        self.assertEqual(len(facts), 20, f"expected 20 recall facts, got {len(facts)}")

    def test_each_entry_has_required_fields(self):
        for i, f in enumerate(self._facts()):
            for k in ("fact", "question", "line_hint", "key"):
                self.assertIn(k, f, f"entry {i} missing {k}")
            self.assertIsInstance(f["line_hint"], int)
            self.assertGreaterEqual(f["line_hint"], 1)
            self.assertLessEqual(f["line_hint"], len(self.lines))
            self.assertTrue(f["fact"].strip())
            self.assertTrue(f["question"].strip())
            self.assertTrue(str(f["key"]).strip())

    def test_line_hint_points_to_line_containing_fact_and_key(self):
        for f in self._facts():
            ln = self.lines[f["line_hint"] - 1]
            self.assertIn(f["fact"], ln, f"line {f['line_hint']} does not contain fact {f['fact']!r}")
            self.assertIn(str(f["key"]), ln, f"line {f['line_hint']} does not contain key {f['key']!r}")

    def test_fact_and_key_are_not_trivial_strings(self):
        for f in self._facts():
            self.assertGreaterEqual(len(f["fact"]), 3)
            self.assertGreaterEqual(len(str(f["key"])), 1)


class HeldoutBenchmarkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = HELDOUT.read_text(encoding="utf-8")
        cls.lines = cls.text.split("\n")
        cls.data = json.loads(HELDOUT_FACTS.read_text(encoding="utf-8"))

    def test_has_20_entries_and_hints_are_correct(self):
        facts = self.data.get("facts", []) if isinstance(self.data, dict) else self.data
        self.assertEqual(len(facts), 20)
        for f in facts:
            for k in ("fact", "question", "line_hint", "key"):
                self.assertIn(k, f)
            ln = self.lines[f["line_hint"] - 1]
            self.assertIn(f["fact"], ln, f"heldout line_hint wrong for {f['fact']!r}")
            self.assertIn(str(f["key"]), ln)

    def test_heldout_surface_forms_present(self):
        """H2: held-out uses forms the tuned dialogue never shows."""
        for needle in ("三次", "二〇二六年十一月八日", "不是不可以", "不得不",
                       "--maxfail=3", "LIMIT 50", "2.5%", "-5", "v1.2.3",
                       "PostgreSQL-16.4", "region: ap-east-1", "二期在2027-03-01启动"):
            self.assertIn(needle, self.text, f"heldout missing {needle!r}")

    def test_heldout_vocabulary_differs_from_dialogue(self):
        dialogue = DIALOGUE.read_text(encoding="utf-8")
        # held-out factual facts must not be copied from the tuned dialogue
        facts = self.data.get("facts", []) if isinstance(self.data, dict) else self.data
        for f in facts:
            self.assertNotIn(f["fact"], dialogue,
                             f"heldout fact {f['fact']!r} also appears in the tuned dialogue")


class HarnessScriptsTest(unittest.TestCase):
    """Compile-check the orchestrator so syntax errors never ship silently."""

    def test_run_acceptance_compiles(self):
        path = ROOT / "scripts" / "run_acceptance.py"
        self.assertTrue(path.is_file(), "scripts/run_acceptance.py missing")
        src = path.read_text(encoding="utf-8")
        compile(src, str(path), "exec")

    def test_run_acceptance_declares_checks(self):
        src = (ROOT / "scripts" / "run_acceptance.py").read_text(encoding="utf-8")
        for cid in ("A1", "A2", "A3", "A4", "A5", "A6", "A7", "A8"):
            self.assertIn(cid, src, f"orchestrator missing check id {cid}")

    def test_run_acceptance_honours_env_home_and_opt_in_evidence(self):
        src = (ROOT / "scripts" / "run_acceptance.py").read_text(encoding="utf-8")
        self.assertIn("TOKEN_FORGE_HOME", src)
        self.assertIn("--out", src)
        self.assertIn("--write-evidence", src)
        self.assertIn("--keep-home", src)


class DeterminismTest(unittest.TestCase):
    def test_generated_dialogue_matches_reference_structure(self):
        text = DIALOGUE.read_text(encoding="utf-8")
        self.assertTrue(text.endswith("\n") or text.endswith("。"))
        self.assertNotIn("\r\n", text, "use LF newlines")

    def test_generator_is_deterministic(self):
        mod = _load_make_bench()
        import random
        text, fact_line = mod.build_dialogue(random.Random(mod.SEED))
        self.assertEqual(text, DIALOGUE.read_text(encoding="utf-8"))
        htext, _ = mod.build_heldout_dialogue(random.Random(mod.HELDOUT_SEED))
        self.assertEqual(htext, HELDOUT.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
