from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from pathlib import Path
from typing import Iterable


ROOT = Path(__file__).resolve().parents[1]
WHEEL_ASSET_PREFIX = "pol2_ir/runtime_assets"
ASSET_DIRECTORIES = (
    "config",
    "rules",
    "fixtures/theory",
    "fixtures/v6/feature_fixtures",
    "fixtures/v6/unauthorized-access",
    "reports/v6/G2A_04R_PROJECTION_RUNTIME_REPORT.md",
    "reports/v6/G3B_THREE_SLICE_CLOSURE_REPORT.md",
    "reports/v6/G6_END_TO_END_REPORT.md",
)
FORBIDDEN_WHEEL_DIRECTORIES = frozenset(
    {
        "release_cases",
        "release_dataset_v1",
        "release_dataset_v2",
        "real_batch",
        "wp9_release_dataset",
    }
)
FORBIDDEN_WHEEL_FILENAMES = frozenset(
    {
        "holdout.jsonl",
        "holdout_consumption.json",
        "pre_registration.json",
    }
)


def _sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _is_forbidden_wheel_member(name: str) -> bool:
    parts = Path(name).parts
    return any(part in FORBIDDEN_WHEEL_DIRECTORIES for part in parts) or (
        bool(parts) and parts[-1] in FORBIDDEN_WHEEL_FILENAMES
    )


def _source_assets(root: Path) -> dict[str, Path]:
    assets: dict[str, Path] = {}
    for relative in ASSET_DIRECTORIES:
        source_root = root / relative
        if source_root.is_file():
            assets[source_root.relative_to(root).as_posix()] = source_root
            continue
        if not source_root.is_dir():
            continue
        for path in sorted(source_root.rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts:
                assets[path.relative_to(root).as_posix()] = path
    return assets


def audit_wheel_assets(
    wheel_path: str | Path,
    *,
    root: str | Path = ROOT,
) -> dict[str, object]:
    wheel = Path(wheel_path).resolve()
    source_root = Path(root).resolve()
    errors: list[str] = []
    missing: list[str] = []
    mismatched: list[str] = []
    forbidden: list[str] = []
    expected = _source_assets(source_root)
    if not expected:
        errors.append("no runtime assets found under config, rules, or fixtures")

    with zipfile.ZipFile(wheel) as archive:
        names = set(archive.namelist())
        for relative, source_path in expected.items():
            packaged_name = f"{WHEEL_ASSET_PREFIX}/{relative}"
            if packaged_name not in names:
                missing.append(packaged_name)
                continue
            packaged_bytes = archive.read(packaged_name)
            if _sha256_bytes(packaged_bytes) != _sha256_bytes(source_path.read_bytes()):
                mismatched.append(packaged_name)
        forbidden = sorted(name for name in names if _is_forbidden_wheel_member(name))

    if missing:
        errors.append(f"wheel is missing {len(missing)} runtime assets")
    if mismatched:
        errors.append(f"wheel has {len(mismatched)} mismatched runtime assets")
    if forbidden:
        errors.append(f"wheel contains {len(forbidden)} forbidden holdout assets")
    return {
        "ok": not errors,
        "wheel": str(wheel),
        "source_root": str(source_root),
        "expected_asset_count": len(expected),
        "missing": missing,
        "mismatched": mismatched,
        "forbidden": forbidden,
        "errors": errors,
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Verify runtime config/rules/fixtures in a wheel")
    parser.add_argument("wheels", nargs="+")
    parser.add_argument("--root", default=str(ROOT))
    parser.add_argument("--out")
    return parser


def main(argv: Iterable[str] | None = None) -> int:
    args = _parser().parse_args(None if argv is None else list(argv))
    reports = [audit_wheel_assets(wheel, root=args.root) for wheel in args.wheels]
    report = {
        "ok": all(item["ok"] for item in reports),
        "wheels": reports,
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        output = Path(args.out)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
    print(rendered, end="")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
