#!/usr/bin/env python3
"""Verify v6 candidate manifest hashes, git state, hold release and adapter binding."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from pol2_ir.v6.release_evidence import verify_candidate_manifest


ROOT = Path(__file__).resolve().parents[1]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--skip-git-check", action="store_true")
    parser.add_argument("--require-release-ready", action="store_true")
    args = parser.parse_args(argv)

    report = verify_candidate_manifest(
        args.manifest,
        root=args.root,
        check_git=not args.skip_git_check,
    )
    rendered = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    if not report["valid"]:
        return 1
    if args.require_release_ready and not report["release_ready"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
