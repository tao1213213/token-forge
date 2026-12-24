"""Build token-forge-<version>.zip and validate its structure.

Run from anywhere:  python build_and_package.py
Optional:          python build_and_package.py --no-push
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PLUGIN_NAME = "token-forge"
EXCLUDE_DIRS = {".git", "__pycache__", "evidence", "tests", "benchmarks", "dist", "verify-token-forge"}
EXCLUDE_FILES = {".gitignore", "build_and_package.py"}
EXCLUDE_SUFFIXES = {".pyc", ".pyo"}
GIT = ["git", "-c", "core.quotepath=false"]


def version() -> str:
    data = json.loads((ROOT / ".qoder-plugin" / "plugin.json").read_text(encoding="utf-8"))
    return data["version"]


def collected_files() -> list[Path]:
    files: list[Path] = []
    for p in sorted(ROOT.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(ROOT)
        if any(part in EXCLUDE_DIRS for part in rel.parts):
            continue
        if p.name in EXCLUDE_FILES or p.suffix in EXCLUDE_SUFFIXES:
            continue
        files.append(p)
    return files


def validate_plugin_dir() -> list[str]:
    errs: list[str] = []
    manifest = ROOT / ".qoder-plugin" / "plugin.json"
    if not manifest.is_file():
        return ["missing .qoder-plugin/plugin.json"]
    m = json.loads(manifest.read_text(encoding="utf-8"))
    for key in ("name", "version", "skills"):
        if not m.get(key):
            errs.append(f"manifest missing '{key}'")
    if m.get("name") != PLUGIN_NAME:
        errs.append(f"manifest name {m.get('name')!r} != {PLUGIN_NAME!r}")
    cmd_dir = m.get("commands")
    if cmd_dir:
        target = (ROOT / cmd_dir).resolve()
        if not target.is_dir():
            errs.append(f"commands dir missing: {cmd_dir}")
        else:
            cmds = sorted(target.glob("*.md"))
            if not cmds:
                errs.append(f"commands dir has no *.md: {cmd_dir}")
            for c in cmds:
                if not c.read_text(encoding="utf-8").lstrip().startswith("---"):
                    errs.append(f"command frontmatter must be first line: {c.name}")
    for skill in m.get("skills", []):
        target = (ROOT / skill).resolve()
        if not target.is_dir():
            errs.append(f"skill dir missing: {skill}")
        elif not (target / "SKILL.md").is_file():
            errs.append(f"SKILL.md missing in {skill}")
        elif not (target / "SKILL.md").read_text(encoding="utf-8").lstrip().startswith("---"):
            errs.append(f"SKILL.md frontmatter must be the first line in {skill}")
    return errs


def build_zip() -> Path:
    out = ROOT / "dist"
    out.mkdir(exist_ok=True)
    zip_path = out / f"{PLUGIN_NAME}-{version()}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in collected_files():
            zf.write(f, f.relative_to(ROOT).as_posix())
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        bad = [n for n in names if n.endswith((".pyc", ".env")) or "evidence/" in n or "/tests/" in n]
        if bad:
            raise SystemExit(f"unexpected files in zip: {bad}")
        if ".qoder-plugin/plugin.json" not in names:
            raise SystemExit("plugin.json not in zip")
    return zip_path


def push_to_github(zip_path: Path) -> int:
    repo = "token-forge"
    env = None
    subprocess.run(GIT + ["add", "-A"], cwd=ROOT, check=True)
    status = subprocess.run(GIT + ["status", "--porcelain"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if status:
        msg = f"feat: token-forge v{version()} (plugin, engine, rule loop, acceptance)"
        subprocess.run(GIT + ["commit", "-m", msg], cwd=ROOT, check=True)
    exists = subprocess.run(["gh", "repo", "view", f"tao1213213/{repo}"], capture_output=True, text=True).returncode == 0
    if not exists:
        subprocess.run(["gh", "repo", "create", f"tao1213213/{repo}", "--public", "--source", ".", "--remote", "origin",
                        "--description", "Qoder 插件 · 极致压缩 Token Forge：三层无损存储 + 校验器 + 教训规则闭环"], cwd=ROOT, check=True)
    else:
        subprocess.run(GIT + ["remote", "add", "origin", f"https://github.com/tao1213213/{repo}.git"], cwd=ROOT, capture_output=True)
    push = subprocess.run(GIT + ["push", "-u", "origin", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    if push.returncode != 0:
        print(push.stdout[-2000:], push.stderr[-2000:])
        return push.returncode
    subprocess.run(["gh", "release", "create", f"v{version()}", str(zip_path), "--repo", f"tao1213213/{repo}",
                    "--title", f"token-forge v{version()}", "--notes", "Qoder 本地插件 zip：极致压缩 · 三层无损存储 · 校验器 · 教训规则闭环"], cwd=ROOT)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-push", action="store_true")
    args = ap.parse_args()
    errs = validate_plugin_dir()
    if errs:
        print("VALIDATION FAIL:", *errs, sep="\n  ")
        return 1
    zp = build_zip()
    print(f"VALIDATION PASS; zip: {zp} ({zp.stat().st_size} bytes)")
    if args.no_push:
        return 0
    return push_to_github(zp)


if __name__ == "__main__":
    sys.exit(main())
