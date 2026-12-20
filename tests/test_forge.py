"""Tests for scripts/forge.py — rule/lesson feedback loop (stdlib unittest, temp TOKEN_FORGE_HOME)."""
from __future__ import annotations

import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import forge  # noqa: E402

MISTAKE = "教训: 文件路径含空格时未加引号导致失败"
MISTAKE_PARAPHRASE = "打开 C:\\My Docs\\a b.txt 时文件路径有空格没加引号报错"
UNRELATED = "今天天气不错，出去散步"
NON_RULE_LESSON = "第一次跑通就用它"
# Candidate flow fixture (R5): a non-rule-like lesson whose distilled rule has a single
# matching term (部署) whose covered length is below the self-test coverage floor -> candidate.
# A second lesson for the "happy" non-rule-like case.
CANDIDATE_LESSON = "Docker 部署"
# Rule-like text used to construct an active rule that cannot match its own text (replay demotion).
CANDIDATE_SOURCE = "必须始终端到端自测再发布"


class ForgeTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="forge-test-")
        self.home = Path(self._tmp.name)
        self._old_home = os.environ.get("TOKEN_FORGE_HOME")
        os.environ["TOKEN_FORGE_HOME"] = str(self.home)

    def tearDown(self) -> None:
        if self._old_home is None:
            os.environ.pop("TOKEN_FORGE_HOME", None)
        else:
            os.environ["TOKEN_FORGE_HOME"] = self._old_home
        self._tmp.cleanup()

    # -- helpers -----------------------------------------------------------
    def cli(self, *argv: str) -> tuple[int, object]:
        buf = io.StringIO()
        with redirect_stdout(buf):
            try:
                code = forge.main(list(argv))
            except SystemExit as exc:  # argparse errors / explicit exits
                code = exc.code if isinstance(exc.code, int) else 1
        out = buf.getvalue().strip()
        try:
            return code, json.loads(out) if out else None
        except json.JSONDecodeError:
            return code, out

    def db(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.home / "store" / "forge.db"))
        conn.row_factory = sqlite3.Row
        return conn

    def count(self, table: str) -> int:
        conn = self.db()
        try:
            return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
        finally:
            conn.close()

    def rule(self, rule_id: int) -> sqlite3.Row:
        conn = self.db()
        try:
            return conn.execute("SELECT * FROM rules WHERE id=?", (rule_id,)).fetchone()
        finally:
            conn.close()


class TestLessonToRule(ForgeTestBase):
    """(a) add mistake lesson -> rule created active, has pattern, listed."""

    def test_a_mistake_lesson_creates_active_rule_with_pattern(self) -> None:
        code, res = self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        self.assertEqual(code, 0)
        self.assertFalse(res["duplicate"])
        self.assertEqual(res["state"], "active")
        self.assertEqual(self.count("lessons"), 1)
        self.assertEqual(self.count("rules"), 1)

        row = self.rule(res["rule_id"])
        self.assertEqual(row["version"], 1)
        self.assertEqual(row["state"], "active")
        self.assertEqual(row["source_lesson"], res["lesson_id"])
        self.assertEqual(row["hits"], 0)
        self.assertTrue(row["pattern"])
        self.assertEqual(row["pattern"], res["pattern"])
        # one-line actionable rule, <= 60 chars
        self.assertLessEqual(len(row["text"]), forge.RULE_MAX_LEN)
        self.assertTrue(row["text"].strip())
        self.assertNotIn("\n", row["text"])
        self.assertFalse(row["text"].startswith(MISTAKE))

        code, listed = self.cli("rule", "list", "--state", "active")
        self.assertEqual(code, 0)
        self.assertEqual([r["id"] for r in listed], [res["rule_id"]])
        self.assertEqual(listed[0]["pattern"], res["pattern"])

        code, st = self.cli("status")
        self.assertEqual(code, 0)
        self.assertEqual(st["lessons"], 1)
        self.assertEqual(st["rules_active"], 1)
        self.assertEqual(st["latest_version"], 1)

    def test_rule_like_text_is_kept_verbatim(self) -> None:
        d = forge.distill("当命令含中文路径时必须加引号")
        self.assertEqual(d["rule"], "当命令含中文路径时必须加引号")
        self.assertTrue(d["pattern"])


class TestRuleCheck(ForgeTestBase):
    """(b) paraphrase hits & increments hits, exit 0; (c) unrelated -> exit 1."""

    def test_b_paraphrase_hits_and_increments(self) -> None:
        _, add = self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        code, res = self.cli("rule", "check", MISTAKE_PARAPHRASE)
        self.assertEqual(code, 0)
        self.assertTrue(res["hit"])
        self.assertEqual(res["rule_id"], add["rule_id"])
        self.assertGreaterEqual(res["score"], 1)
        self.assertEqual(self.rule(add["rule_id"])["hits"], 1)

        code, res2 = self.cli("rule", "check", "我又忘了给含空格的路径加引号，文件不存在")
        self.assertEqual(code, 0)
        self.assertTrue(res2["hit"])
        self.assertEqual(self.rule(add["rule_id"])["hits"], 2)

        _, st = self.cli("status")
        self.assertEqual(st["total_hits"], 2)

    def test_c_unrelated_text_misses_exit_1(self) -> None:
        self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        code, res = self.cli("rule", "check", UNRELATED)
        self.assertEqual(code, 1)
        self.assertFalse(res["hit"])
        self.assertIsNone(res["rule_id"])
        _, st = self.cli("status")
        self.assertEqual(st["total_hits"], 0)

    def test_retired_rule_is_not_matched(self) -> None:
        _, add = self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        code, rr = self.cli("rule", "retire", str(add["rule_id"]))
        self.assertEqual(code, 0)
        self.assertEqual(rr["previous_state"], "active")
        code, res = self.cli("rule", "check", MISTAKE_PARAPHRASE)
        self.assertEqual(code, 1)
        self.assertFalse(res["hit"])


class TestDuplicateAndIdempotency(ForgeTestBase):
    """(d) duplicate handling; (g) idempotent re-add."""

    def test_g_readd_is_idempotent(self) -> None:
        code1, r1 = self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        code2, r2 = self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        self.assertEqual((code1, code2), (0, 0))
        self.assertFalse(r1["duplicate"])
        self.assertTrue(r2["duplicate"])
        self.assertEqual(r1["lesson_id"], r2["lesson_id"])
        self.assertEqual(r1["rule_id"], r2["rule_id"])
        self.assertEqual(r2["state"], "active")
        self.assertEqual(self.count("lessons"), 1)
        self.assertEqual(self.count("rules"), 1)

    def test_d_duplicate_again_after_retire_creates_fresh_rule(self) -> None:
        _, r1 = self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        code, _ = self.cli("rule", "retire", str(r1["rule_id"]))
        self.assertEqual(code, 0)

        _, r2 = self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        self.assertTrue(r2["duplicate"])
        self.assertEqual(r2["lesson_id"], r1["lesson_id"])
        self.assertNotEqual(r2["rule_id"], r1["rule_id"])
        self.assertEqual(r2["state"], "active")
        self.assertEqual(self.count("lessons"), 1)  # no duplicate lesson row
        self.assertEqual(self.count("rules"), 2)   # fresh rule (new version)
        self.assertEqual(self.rule(r1["rule_id"])["state"], "retired")
        self.assertEqual(self.rule(r2["rule_id"])["version"], 2)

        _, st = self.cli("status")
        self.assertEqual((st["rules_active"], st["rules_retired"], st["latest_version"]), (1, 1, 2))

    def test_d_duplicate_again_when_own_rule_was_demoted(self) -> None:
        _, r1 = self.cli("lesson", "add", CANDIDATE_LESSON, "--kind", "lesson")
        self.assertEqual(r1["state"], "candidate")
        # re-submitting an identical lesson re-distills it into a fresh rule (new version); the old
        # candidate is left untouched, and still no duplicate lesson row is created
        _, r2 = self.cli("lesson", "add", CANDIDATE_LESSON, "--kind", "lesson")
        self.assertTrue(r2["duplicate"])
        self.assertEqual(self.count("lessons"), 1)
        self.assertEqual(self.count("rules"), 2)
        self.assertEqual(self.rule(r1["rule_id"])["state"], "candidate")
        self.assertNotEqual(r1["rule_id"], r2["rule_id"])
        self.assertEqual(self.rule(r2["rule_id"])["version"], 2)

    def test_no_apply_flag_only_stores_lesson(self) -> None:
        code, res = self.cli("lesson", "add", MISTAKE, "--kind", "lesson", "--no-apply")
        self.assertEqual(code, 0)
        self.assertIsNone(res["rule_id"])
        self.assertEqual(self.count("lessons"), 1)
        self.assertEqual(self.count("rules"), 0)


class TestRollback(ForgeTestBase):
    """(e) rollback --to 1 retires later rules, status reflects."""

    def test_e_rollback_to_version_1(self) -> None:
        _, r1 = self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        _, r2 = self.cli("lesson", "add", "错误：读取配置文件因为用了相对路径导致失败", "--kind", "mistake")
        _, r3 = self.cli("lesson", "add", "踩坑：写 SQL 前没备份，导致数据丢失", "--kind", "mistake")
        self.assertEqual([r1["rule_id"], r2["rule_id"], r3["rule_id"]], [1, 2, 3])
        _, st = self.cli("status")
        self.assertEqual((st["rules_active"], st["rules_retired"], st["latest_version"]), (3, 0, 3))

        code, rb = self.cli("rule", "rollback", "--to", "1")
        self.assertEqual(code, 0)
        self.assertEqual(rb["target_version"], 1)
        self.assertEqual(rb["retired"], 2)

        self.assertEqual(self.rule(1)["state"], "active")
        self.assertEqual(self.rule(2)["state"], "retired")
        self.assertEqual(self.rule(3)["state"], "retired")
        _, st = self.cli("status")
        self.assertEqual((st["rules_active"], st["rules_retired"], st["latest_version"]), (1, 2, 3))
        self.assertEqual(self.count("rollbacks"), 1)

        # idempotent: rolling back again retires nothing new
        code, rb2 = self.cli("rule", "rollback", "--to", "1")
        self.assertEqual(code, 0)
        self.assertEqual(rb2["retired"], 0)

        # rolled-back rules (2, 3) no longer participate: hit-test / list show only rule 1 active
        _, listed = self.cli("rule", "list", "--state", "active")
        self.assertEqual([r["id"] for r in listed], [1])
        # rule 1 still hits; hits are only attributed to active rules
        code, res = self.cli("rule", "check", MISTAKE_PARAPHRASE)
        self.assertEqual(code, 0)
        self.assertEqual(res["rule_id"], 1)
        self.assertEqual(self.rule(2)["hits"], 0)
        self.assertEqual(self.rule(3)["hits"], 0)


class TestCandidateFlow(ForgeTestBase):
    """(f) non-rule-like lesson still produces a rule; self-miss ends candidate."""

    def test_f_non_rule_like_lesson_produces_rule(self) -> None:
        self.assertFalse(forge.is_rule_like(NON_RULE_LESSON))
        code, res = self.cli("lesson", "add", NON_RULE_LESSON, "--kind", "mistake")
        self.assertEqual(code, 0)
        self.assertIsNotNone(res["rule_id"])
        row = self.rule(res["rule_id"])
        self.assertEqual(row["state"], "active")
        self.assertTrue(row["text"])
        # R5: no template applies to this lesson, so the rule is the lesson text itself
        # (no more garbled '遇到…时先核对再执行' wrapper)
        self.assertEqual(row["text"], NON_RULE_LESSON)
        self.assertNotIn("遇到", row["text"])
        self.assertLessEqual(len(row["text"]), forge.RULE_MAX_LEN)
        self.assertTrue(row["pattern"])
        self.assertTrue(forge.match_ok(row["pattern"], row["text"]))

    def test_f_rule_that_misses_own_lesson_is_candidate(self) -> None:
        code, res = self.cli("lesson", "add", CANDIDATE_LESSON, "--kind", "lesson")
        self.assertEqual(code, 0)
        self.assertEqual(res["state"], "candidate")
        row = self.rule(res["rule_id"])
        self.assertEqual(row["state"], "candidate")
        self.assertTrue(row["text"])
        self.assertTrue(row["pattern"])
        self.assertEqual(forge._rule_state(row["pattern"], row["text"], CANDIDATE_LESSON), "candidate")
        # candidate does not participate in checks
        code, chk = self.cli("rule", "check", row["text"])
        self.assertEqual(code, 1)
        self.assertFalse(chk["hit"])
        _, cand = self.cli("rule", "list", "--state", "candidate")
        self.assertEqual([r["id"] for r in cand], [res["rule_id"]])

    def test_f_replay_reports_hit_rate_and_demotes_self_miss(self) -> None:
        self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        _, good = self.cli("lesson", "add", NON_RULE_LESSON, "--kind", "mistake")
        self.assertEqual(good["state"], "active")
        # force a corrupted pattern: active rule whose pattern cannot match its own lesson
        conn = self.db()
        bad_id = conn.execute(
            "INSERT INTO rules (version, text, source_lesson, state, hits, created_at, pattern, norm_text) "
            "VALUES (99, 'x', 2, 'active', 0, 'now', ?, ?)",
            (forge.build_pattern(forge.extract_terms("完全不相关的术语集合")), CANDIDATE_SOURCE),
        ).lastrowid
        conn.commit()
        conn.close()

        code, rep = self.cli("replay")
        self.assertEqual(code, 0)
        self.assertEqual(rep["lessons"], 2)
        self.assertIn(bad_id, rep["demoted_rules"])
        self.assertGreater(rep["hit_rate"], 0.0)
        self.assertLessEqual(rep["hit_rate"], 1.0)
        self.assertEqual(self.rule(bad_id)["state"], "candidate")
        self.assertEqual(self.rule(good["rule_id"])["state"], "active")


class TestRuleAdmin(ForgeTestBase):
    def test_rule_add_is_idempotent_candidate_and_listed(self) -> None:
        code, r1 = self.cli("rule", "add", "禁止把密钥写进仓库")
        self.assertEqual(code, 0)
        self.assertFalse(r1["duplicate"])
        self.assertEqual(r1["state"], "candidate")
        code, r2 = self.cli("rule", "add", "禁止把密钥写进仓库")
        self.assertEqual((r2["rule_id"], r2["duplicate"]), (r1["rule_id"], True))
        self.assertEqual(self.count("rules"), 1)
        _, listed = self.cli("rule", "list", "--state", "candidate")
        self.assertEqual([r["text"] for r in listed], ["禁止把密钥写进仓库"])
        # candidates never match
        code, chk = self.cli("rule", "check", "禁止把密钥写进仓库")
        self.assertEqual(code, 1)

    def test_rule_add_active_and_retire_unknown(self) -> None:
        code, r = self.cli("rule", "add", "一律加引号", "--state", "active")
        self.assertEqual(code, 0)
        code, chk = self.cli("rule", "check", "一律加引号")
        self.assertEqual(code, 0)
        self.assertEqual(chk["rule_id"], r["rule_id"])
        code, miss = self.cli("rule", "retire", "999")
        self.assertEqual(code, 1)
        self.assertFalse(miss["ok"])

    def test_fallback_without_forge_common(self) -> None:
        # local fallback uses the same paths/schema when forge_common is not importable
        saved = forge.forge_common
        try:
            forge.forge_common = None
            self.assertEqual(forge.db_path(), self.home / "store" / "forge.db")
            code, res = self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
            self.assertEqual(code, 0)
            self.assertEqual(res["state"], "active")
        finally:
            forge.forge_common = saved


class TestExportImport(ForgeTestBase):
    def test_export_import_roundtrip_idempotent(self) -> None:
        self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        code, payload = self.cli("export")
        self.assertEqual(code, 0)
        self.assertEqual(len(payload["rules"]), 1)
        self.assertEqual(payload["schema"], "token-forge.rules.v1")
        path = self.home / "rules.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        code, first = self.cli("import", str(path))
        self.assertEqual(code, 0)
        self.assertEqual((first["imported"], first["skipped"]), (0, 1))  # same DB -> all skipped
        code, second = self.cli("import", str(path))
        self.assertEqual((second["imported"], second["skipped"]), (0, 1))

    def test_import_into_fresh_db(self) -> None:
        self.cli("lesson", "add", MISTAKE, "--kind", "mistake")
        _, payload = self.cli("export")
        src = self.home / "rules.json"
        src.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        # fresh home
        with tempfile.TemporaryDirectory(prefix="forge-test2-") as other:
            os.environ["TOKEN_FORGE_HOME"] = other
            code, res = self.cli("import", str(src))
            self.assertEqual(code, 0)
            self.assertEqual(res["imported"], 1)
            code, res2 = self.cli("import", str(src))
            self.assertEqual(res2["skipped"], 1)
            _, listed = self.cli("rule", "list")
            self.assertEqual(listed[0]["pattern"], payload["rules"][0]["pattern"])


class TestRegressionF4(ForgeTestBase):
    """F4: empty lessons rejected, single-token false positives gone, import errors are clean."""

    def test_empty_lesson_is_rejected_without_rows(self) -> None:
        for bad in ("", "   ", "\n\t"):
            code, res = self.cli("lesson", "add", bad)
            self.assertNotEqual(code, 0, (bad, res))
            self.assertFalse(res["ok"])
        self.assertEqual(self.count("lessons"), 0)
        self.assertEqual(self.count("rules"), 0)
        # rule add of an empty text is rejected too
        code, res = self.cli("rule", "add", "  ")
        self.assertNotEqual(code, 0)
        self.assertEqual(self.count("rules"), 0)

    def test_a5_acceptance_case_hit_and_no_sha256_false_positive(self) -> None:
        code, add = self.cli("lesson", "add", "上传前必须校验文件 sha256 摘要", "--kind", "mistake")
        self.assertEqual(code, 0)
        self.assertEqual(add["state"], "active")
        code, hit = self.cli("rule", "check", "发布前要校验 sha256 摘要")
        self.assertEqual(code, 0, hit)
        self.assertTrue(hit["hit"])
        code, miss = self.cli("rule", "check", "今天天气不错")
        self.assertEqual(code, 1, miss)
        code, miss2 = self.cli("rule", "check", "那个 sha256 是什么来着")
        self.assertEqual(code, 1, miss2)
        self.assertFalse(miss2["hit"])
        code, miss3 = self.cli("rule", "check", "我记得打印一份 sha256 给我看")
        self.assertEqual(code, 1, miss3)

    def test_match_threshold_requires_two_terms_or_topic_overlap(self) -> None:
        # pattern derived from the sha256 lesson
        raw_pattern = forge.build_pattern(["sha256"])
        # a bare single distinctive token is not enough on its own ...
        self.assertEqual(forge.match_level(raw_pattern, "今天天气不错"), "none")
        self.assertEqual(forge.match_level(raw_pattern, "随便聊聊 sha256"), "none")
        self.assertEqual(forge.match_level(raw_pattern, "那个 sha256 是什么来着", None), "none")
        # ... unless the text also shares a topic word with the rule's topic words
        topic = forge.topic_terms("当上传前时必须校验文件 sha256 摘要")
        self.assertTrue(topic)
        self.assertEqual(forge.match_level(raw_pattern, "发布前要校验 sha256 摘要", topic), "topic")
        # >= 2 distinct matched terms is a full hit
        pat2 = forge.build_pattern(["sha256", "摘要"])
        self.assertEqual(forge.match_level(pat2, "发布前要校验 sha256 摘要"), "terms")
        self.assertTrue(forge.extract_terms("上传前必须校验文件 sha256 摘要"))

    def test_import_missing_or_bad_file_is_clean_error(self) -> None:
        missing = str(self.home / "nope.json")
        code, res = self.cli("import", missing)
        self.assertNotEqual(code, 0)
        self.assertFalse(res["ok"])
        self.assertIn("error", res)
        bad = self.home / "bad.json"
        bad.write_text("{not json", encoding="utf-8")
        code, res = self.cli("import", str(bad))
        self.assertNotEqual(code, 0)
        self.assertFalse(res["ok"])
        self.assertIn("error", res)

    def test_help_documents_correct_rollback_invocation(self) -> None:
        p = subprocess.run([sys.executable, str(SCRIPTS / "forge.py"), "rule", "rollback", "--help"],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("--to", p.stdout)
        self.assertIn("rule rollback --to N", p.stdout)


class TestRegressionR5(ForgeTestBase):
    """R5: pure-CJK lessons (no ASCII+digit token) get a multi-bigram pattern, become
    active, match paraphrases and miss unrelated text; no garbled 遇到…时 template."""

    def test_pure_cjk_lesson_is_active_and_matches_paraphrase(self) -> None:
        code, res = self.cli("lesson", "add", "提交代码前必须先跑回归测试")
        self.assertEqual(code, 0)
        self.assertEqual(res["state"], "active", res)
        terms = res["pattern"].split("|")
        self.assertGreaterEqual(len(terms), 2, res["pattern"])
        code, hit = self.cli("rule", "check", "提交代码前要先跑回归测试")
        self.assertEqual(code, 0, hit)
        self.assertTrue(hit["hit"])
        code, miss = self.cli("rule", "check", "今天天气不错")
        self.assertEqual(code, 1, miss)
        self.assertFalse(miss["hit"])

    def test_cjk_lesson_pattern_bigrams_and_no_garbled_template(self) -> None:
        d = forge.distill("数据库连接池超时设置过短会导致雪崩")
        self.assertNotIn("遇到", d["rule"])
        self.assertNotIn("会时", d["rule"])
        self.assertEqual(d["rule"], "数据库连接池超时设置过短会导致雪崩")
        self.assertGreaterEqual(len(d["terms"]), 2, d)
        self.assertIn("超时", d["terms"])
        code, add = self.cli("lesson", "add", "数据库连接池超时设置过短会导致雪崩")
        self.assertEqual(code, 0)
        self.assertEqual(add["state"], "active")
        code, hit = self.cli("rule", "check", "数据库连接池超时设置过短会导致雪崩")
        self.assertEqual(code, 0, hit)

    def test_match_ok_requires_two_terms_or_topic_overlap(self) -> None:
        d = forge.distill("提交代码前必须先跑回归测试")
        topic = forge.topic_terms(d["rule"])
        # a text sharing 2+ pattern terms is a hit
        self.assertEqual(forge.match_level(d["pattern"], "提交代码前要先跑回归测试", topic), "terms")
        # an unrelated sentence hits nothing
        self.assertEqual(forge.match_level(d["pattern"], "今天天气不错", topic), "none")
        self.assertEqual(forge._hits(d["pattern"], "今天天气不错"), [])

    def test_a5_lesson_loop_still_passes(self) -> None:
        code, add = self.cli("lesson", "add", "上传前必须校验文件 sha256 摘要", "--kind", "mistake")
        self.assertEqual(code, 0)
        self.assertEqual(add["state"], "active")
        code, hit = self.cli("rule", "check", "发布前要校验 sha256 摘要")
        self.assertEqual(code, 0, hit)
        code, miss = self.cli("rule", "check", "今天天气很好适合出去散步")
        self.assertEqual(code, 1, miss)


if __name__ == "__main__":
    unittest.main()
