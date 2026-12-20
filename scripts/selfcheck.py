#!/usr/bin/env python3
"""Install sanity check for token-forge.

Usage: python selfcheck.py [--json]
Exit 0 when the install is usable; exit 2 when a required piece is missing.

Checks:
  1. plugin layout   -- scripts present next to this file, skill dir reachable
  2. python          -- this interpreter usable
  3. store           -- data home resolvable and L0/L1/L2 writable
  4. token backend   -- tiktoken optional (falls back to char count)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REQUIRED_SCRIPTS = ("compress.py", "verify_lossless.py", "recall.py", "forge.py")
SKILL_REL = "skills/token-forge/SKILL.md"


def _layout() -> dict:
    missing = [s for s in REQUIRED_SCRIPTS if not (HERE / s).is_file()]
    skill = HERE.parent / SKILL_REL
    return {
        "ok": not missing and skill.is_file(),
        "plugin_dir": str(HERE.parent),
        "scripts_dir": str(HERE),
        "missing_scripts": missing,
        "skill_md": str(skill) if skill.is_file() else None,
    }


def _store() -> dict:
    sys.path.insert(0, str(HERE))
    try:
        import forge_common as fc  # type: ignore
    except Exception as exc:  # pragma: no cover
        return {"ok": False, "error": f"cannot import forge_common: {exc}"}
    home = fc.data_home()
    try:
        fc.ensure_dirs(home)
        for sub in (fc.l0_dir(home), fc.l1_dir(home), fc.l2_dir(home)):
            probe = sub / ".selfcheck.tmp"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        return {"ok": True, "home": str(home), "writable": ["L0", "L1", "L2"]}
    except Exception as exc:  # pragma: no cover
        return {"ok": False, "home": str(home), "error": str(exc)}


def _token_backend() -> dict:
    sys.path.insert(0, str(HERE))
    try:
        import forge_common as fc  # type: ignore
        return {"ok": True, "backend": fc.token_backend()}
    except Exception as exc:  # pragma: no cover
        return {"ok": False, "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    checks = {
        "layout": _layout(),
        "python": {"ok": True, "version": sys.version.split()[0], "executable": sys.executable},
        "store": _store(),
        "token_backend": _token_backend(),
    }
    ok = all(c.get("ok") for c in checks.values())
    out = {"ok": ok, "checks": checks}
    if as_json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        print(f"token-forge selfcheck: {'PASS' if ok else 'FAIL'}")
        for name, c in checks.items():
            print(f"  [{'ok' if c.get('ok') else 'FAIL'}] {name}: {json.dumps({k: v for k, v in c.items() if k != 'ok'}, ensure_ascii=False)}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
