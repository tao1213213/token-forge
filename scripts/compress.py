#!/usr/bin/env python3
"""token-forge compress CLI.

Usage:
  python compress.py <file|-> [--max-index-chars 1000] [--json] [--no-tokens]
  python compress.py --text "..." [--max-index-chars 1000] [--json]

Writes L0 (store/L0/<id>.txt), L1 (store/L1/<id>.json), L2 (store/L2/<id>.jsonl)
under TOKEN_FORGE_HOME (default ~/.qoder-cn/data/token-forge) and prints a JSON
summary on stdout.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import compressor_core as cc  # noqa: E402
import forge_common as fc  # noqa: E402


def _read_input(args: argparse.Namespace) -> tuple[str, str | None]:
    if args.text is not None:
        return args.text, None
    src = args.src
    if src is None or src == "-":
        data = sys.stdin.buffer.read()
        return data.decode("utf-8", errors="replace"), None
    with open(src, "rb") as f:
        data = f.read()
    try:
        return data.decode("utf-8-sig"), os.path.abspath(src)
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace"), os.path.abspath(src)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Compress text into token-forge L0/L1/L2")
    ap.add_argument("src", nargs="?", help="input file, or - for stdin")
    ap.add_argument("--text", default=None, help="inline input text")
    ap.add_argument("--max-index-chars", type=int, default=1000)
    ap.add_argument("--json", action="store_true", help="print full JSON summary (always JSON anyway)")
    ap.add_argument("--no-tokens", action="store_true",
                    help="skip tiktoken counting (input_tokens/index_tokens become 0, ratios null) - for huge inputs")
    args = ap.parse_args(argv)

    if args.src is None and args.text is None:
        ap.error("give a file, '-' for stdin, or --text")
    if args.max_index_chars < 1:
        ap.error("--max-index-chars must be >= 1")

    raw, source_path = _read_input(args)
    res = cc.compress_text(raw, source_path=source_path, max_index_chars=args.max_index_chars)
    summary = res.as_dict()
    if args.no_tokens:
        summary["input_tokens"] = 0
        summary["index_tokens"] = 0
        summary["ratio_tokens"] = None
        summary["token_backend"] = "skipped"
    else:
        summary["token_backend"] = fc.token_backend()
    summary["index_fits"] = res.index_chars <= args.max_index_chars
    if res.index_mode == "ranges":
        fit_txt = "fits" if summary["index_fits"] else "still exceeds"
        summary["note"] = (f"adaptive range index used: 连续必留卡已按 <start>-<end>.<kind-letter> 区间行压缩；"
                           f"L1 未删卡（保留全部 {res.cards_count} 张卡片）；"
                           f"index_chars={res.index_chars} {fit_txt} --max-index-chars={args.max_index_chars}")
    elif not summary["index_fits"]:
        summary["note"] = (f"index_chars={res.index_chars} exceeds --max-index-chars={args.max_index_chars}: "
                           f"{res.mandatory_count} cards carry a number or negation (never dropped) and cannot be "
                           f"shortened further without losing facts")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.exit(main())
