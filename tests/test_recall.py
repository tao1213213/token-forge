#!/usr/bin/env python3
"""token-forge recall confidence-gate tests (R3).

Run from the token-forge directory:
    python -m unittest discover -s tests

Every test uses a fresh temp TOKEN_FORGE_HOME (never the real store).
"""
from __future__ import annotations

import json
import os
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
import recall  # noqa: E402


def _run(script: str, *args: str, env: dict, timeout: int = 180) -> subprocess.CompletedProcess:
    e = dict(os.environ)
    e.update(env)
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=e, timeout=timeout, cwd=str(ROOT))


class RecallEnv(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.mkdtemp(prefix="tf_recall_")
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

    def compress_file(self, path: Path) -> dict:
        p = _run("compress.py", str(path), "--json", "--no-tokens", env=self.env)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def compress_text(self, text: str) -> dict:
        p = subprocess.run([sys.executable, str(SCRIPTS / "compress.py"), "-", "--json", "--no-tokens"],
                           input=text.encode("utf-8"), capture_output=True, env={**os.environ, **self.env},
                           timeout=300, cwd=str(ROOT))
        self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))
        return json.loads(p.stdout.decode("utf-8"))

    def recall_cli(self, doc_id: str, query: str) -> tuple[int, dict]:
        p = _run("recall.py", doc_id, query, "--json", env=self.env)
        return p.returncode, json.loads(p.stdout)

    def recall(self, doc_id: str, query: str) -> dict:
        return recall.recall(doc_id, query, home=self.home)


class TestRegressionR3(RecallEnv):
    """R3: unrelated natural queries must not be answered; real facts must still hit;
    every card hit carries route='card'."""

    def test_unrelated_natural_queries_are_gated_on_the_100k_benchmark(self):
        res = self.compress_file(BENCH / "dialogue_100k.txt")
        doc_id = res["doc_id"]
        # queries from review2-adversarial.md that were false positives before the gate
        for q in ("公司的停车场在哪里", "下季度团建去哪", "仓库库存盘点流程",
                  "测试环境地址是什么", "基准测试用的是什么工具", "回滚流程第一步做什么",
                  "会议在哪里开"):
            code, r = self.recall_cli(doc_id, q)
            self.assertEqual(code, 1, (q, r))
            self.assertFalse(r["found"], (q, r))

    def test_unrelated_queries_are_gated_on_a_fresh_10k_dialogue(self):
        # an independently worded dialogue (not a benchmark): unrelated queries must be gated too
        lines = [
            "用户: 请求超时设为 45 秒，别再改了。",
            "研发: 节点池的下限是 -3 度，低于这个就停。",
            "用户: 备案信息的日期是二〇二七年五月九日。",
            "运维: 生产环境禁止直接改配置。",
            "产品: 灰度批次每批最多 LIMIT 75 条。",
            "测试: 回放脚本的参数用 --retry-budget=4。",
            "研发: 缓存淘汰策略拍板为 LRU。",
            "用户: 负责人是林岚。",
        ] * 40
        res = self.compress_text("\n".join(lines) + "\n")
        doc_id = res["doc_id"]
        for q in ("公司的停车场在哪里", "仓库库存盘点流程", "基准测试用的是什么工具",
                  "回滚流程第一步做什么", "今天天气怎么样"):
            r = self.recall(doc_id, q)
            self.assertFalse(r["found"], (q, r))
        for q in ("请求超时是多少秒？", "节点池的下限温度是多少？", "备案信息的日期是哪天？"):
            r = self.recall(doc_id, q)
            self.assertTrue(r["found"], (q, r))

    def test_gate_helpers_tradeoff(self):
        # a lone shared rare bigram with low content coverage is rejected
        qn = recall._query_norm("公司的停车场在哪里")
        qg = {t for t, _ in recall._bigram_runs(qn)}
        ok, reason, detail = recall.confidence_gate(
            score=44.86, margin=41.86, q_norm=qn, q_bigrams=qg,
            card_text="公司叫 Mercury Labs", terms=["公司", "停"], nums=[])
        self.assertFalse(ok, (reason, detail))
        self.assertEqual(reason, "low_content_coverage")
        # a high-score, high-margin card that covers the query is accepted
        qn = recall._query_norm("请求超时时间是多少秒？")
        qg = {t for t, _ in recall._bigram_runs(qn)}
        ok, reason, _ = recall.confidence_gate(
            score=141.0, margin=138.0, q_norm=qn, q_bigrams=qg,
            card_text="请求超时 120 秒", terms=["120", "秒"], nums=[])
        self.assertTrue(ok, reason)
        # a near-tie (margin ~ 0) on a weak score is rejected
        ok, reason, _ = recall.confidence_gate(
            score=6.3, margin=0.0002, q_norm=recall._query_norm("下季度团建去哪"),
            q_bigrams={t for t, _ in recall._bigram_runs(recall._query_norm("下季度团建去哪"))},
            card_text="第 4 季度要不要加人还没定", terms=[], nums=[])
        self.assertFalse(ok, reason)

    def test_benchmark_recall_threshold_still_holds(self):
        facts = json.loads((BENCH / "dialogue_facts.json").read_text(encoding="utf-8"))["facts"]
        res = self.compress_file(BENCH / "dialogue_100k.txt")
        doc_id = res["doc_id"]
        hits = 0
        for f in facts:
            r = self.recall(doc_id, f["question"])
            if r["found"] and str(f["key"]) in r.get("l0_excerpt", ""):
                hits += 1
        self.assertGreaterEqual(hits, 19, f"only {hits}/20 benchmark facts recalled")

    def test_heldout_recall_threshold_still_holds(self):
        facts = json.loads((BENCH / "heldout_facts.json").read_text(encoding="utf-8"))["facts"]
        res = self.compress_file(BENCH / "heldout_100k.txt")
        doc_id = res["doc_id"]
        hits = 0
        for f in facts:
            r = self.recall(doc_id, f["question"])
            if r["found"] and str(f["key"]) in r.get("l0_excerpt", ""):
                hits += 1
        self.assertGreaterEqual(hits, 18, f"only {hits}/20 heldout facts recalled")

    def test_topic_anchor_breaks_index_char_limit_collision(self):
        # "索引字数上限" shares the generic suffix "字数上限" with the wrong
        # "单卡字数上限 40 字" card; the rare topic anchor "索引" must win.
        res = self.compress_file(BENCH / "dialogue_100k.txt")
        r = self.recall(res["doc_id"], "索引字数上限")
        self.assertTrue(r["found"], r)
        card_text = r["card"]["text"]
        self.assertIn("索引上限", card_text)
        self.assertIn("1000", card_text)
        self.assertNotIn("单卡", card_text)
        self.assertIn("索引上限 1000", r["l0_excerpt"])

    def test_card_hits_always_carry_route_card(self):
        text = ("用户: 请求超时 120 秒。\n"
                "用户: 负责人是林岚。\n"
                "用户: 备案信息的日期是二〇二七年五月九日。\n")
        res = self.compress_text(text)
        doc_id = res["doc_id"]
        for q in ("请求超时时间是多少秒？", "负责人是谁", "备案信息的日期是哪天？"):
            r = self.recall(doc_id, q)
            self.assertTrue(r["found"], (q, r))
            self.assertEqual(r.get("route"), "card", (q, r))
            self.assertIsNotNone(r.get("card"))


if __name__ == "__main__":
    unittest.main()
