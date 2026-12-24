"""Regression tests for the plugin command layer and ledger/selfcheck."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
COMMANDS = ROOT / "commands"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import build_and_package as bp  # noqa: E402


class TestCommands(unittest.TestCase):
    def test_manifest_declares_commands(self):
        m = json.loads((ROOT / ".qoder-plugin" / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(m.get("commands"), "./commands")

    def test_every_command_md_has_frontmatter_description(self):
        files = sorted(COMMANDS.glob("*.md"))
        self.assertGreaterEqual(len(files), 5, "expected compress/recall/verify/lesson/list")
        for f in files:
            text = f.read_text(encoding="utf-8")
            self.assertTrue(text.lstrip().startswith("---"), f"{f.name} must start with frontmatter")
            head = text.split("---", 2)[1]
            self.assertIn("description:", head, f"{f.name} missing description")

    def test_skill_routes_action_words(self):
        """Hosts that do not register plugin commands rely on the skill: SKILL.md
        must map the six action words to scripts."""
        text = (ROOT / "skills" / "token-forge" / "SKILL.md").read_text(encoding="utf-8")
        for word in ("compress", "verify", "recall", "lesson", "list", "selfcheck"):
            self.assertIn(word, text, f"SKILL.md missing action word {word}")
        for script in ("compress.py", "verify_lossless.py", "recall.py", "forge.py", "selfcheck.py"):
            self.assertIn(script, text, f"SKILL.md missing script {script}")

    def test_commands_mention_real_scripts(self):
        joined = "\n".join(p.read_text(encoding="utf-8") for p in COMMANDS.glob("*.md"))
        for name in ("compress.py", "verify_lossless.py", "recall.py", "forge.py", "selfcheck.py"):
            self.assertIn(name, joined, f"no command references {name}")


class TestLedgerAndSelfcheck(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="tf-cmd-")
        self.env = dict(os.environ, TOKEN_FORGE_HOME=self.home)

    def tearDown(self):
        shutil.rmtree(self.home, ignore_errors=True)

    def _run(self, *args, env=None):
        return subprocess.run([sys.executable, *args], capture_output=True, text=True,
                              env=env or self.env, cwd=str(ROOT))

    def test_list_empty(self):
        r = self._run(str(SCRIPTS / "forge.py"), "list")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["count"], 0)
        self.assertEqual(out["documents"], [])

    def test_list_after_compress(self):
        bench = ROOT / "benchmarks" / "heldout_100k.txt"
        r = self._run(str(SCRIPTS / "compress.py"), str(bench), "--no-tokens", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc_id = json.loads(r.stdout)["doc_id"]
        r = self._run(str(SCRIPTS / "forge.py"), "list")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["count"], 1)
        doc = out["documents"][0]
        self.assertEqual(doc["doc_id"], doc_id)
        self.assertTrue(doc["title"])
        self.assertGreater(doc["input_chars"], 100000)
        self.assertGreater(doc["ratio_chars"], 100)

    def test_selfcheck_passes_and_reports_paths(self):
        r = self._run(str(SCRIPTS / "selfcheck.py"), "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertTrue(out["ok"])
        self.assertIn("scripts_dir", out["checks"]["layout"])
        self.assertIn("home", out["checks"]["store"])
        self.assertIn("backend", out["checks"]["token_backend"])


class TestPackageContents(unittest.TestCase):
    def test_package_excludes_maintenance_skill_and_builder(self):
        rels = {p.relative_to(ROOT).as_posix() for p in bp.collected_files()}
        self.assertFalse(any(r.startswith("verify-token-forge/") for r in rels), rels)
        self.assertNotIn("build_and_package.py", rels)


if __name__ == "__main__":
    unittest.main()
