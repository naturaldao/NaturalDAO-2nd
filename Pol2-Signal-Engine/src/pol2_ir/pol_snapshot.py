"""Versioned import of the published PoL source without rewriting history."""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any, Iterable


SCHEMA = "pol2-pol-snapshot-manifest-v1"
DIFF_SCHEMA = "pol2-pol-snapshot-diff-v1"


class PolSnapshotError(ValueError):
    pass


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def sha_without(record: dict[str, Any], field: str) -> str:
    return sha256_text(canonical_json({key: value for key, value in record.items() if key != field}))


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def jsonl_bytes(rows: Iterable[dict[str, Any]]) -> bytes:
    return b"".join((canonical_json(row) + "\n").encode("utf-8") for row in rows)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise PolSnapshotError(message)


def _files(directory: Path) -> dict[str, Path]:
    _require(directory.is_dir(), f"source directory missing: {directory}")
    result = {path.name: path for path in sorted(directory.glob("*.md")) if path.is_file()}
    _require(bool(result), f"source directory has no Markdown files: {directory}")
    return result


def _relative_paragraph(text: str, start_marker: str, end_marker: str) -> tuple[int, int]:
    start = text.find(start_marker)
    _require(start >= 0, f"new-unit start marker not found: {start_marker}")
    end = text.find(end_marker, start)
    _require(end > start, f"new-unit end marker not found after {start_marker}")
    while end > start and text[end - 1] in " \t\r\n":
        end -= 1
    return start, end


def _new_units(snapshot_dir: Path) -> list[dict[str, Any]]:
    chapter = snapshot_dir / "1. 爱2、恨2、爱2证明、恨2证明、富爱文明.md"
    _require(chapter.is_file(), "chapter 1 source file is missing")
    text = chapter.read_text(encoding="utf-8")
    definitions = [
        {
            "unit_id": "POL-333FAA58-PUBLIC-PRIVATE",
            "start_marker": "由此可见，如果要我们极简地概括富恨文明和富爱文明的区别",
            "end_marker": "为了治理的需要，我们有必要新增一个叫爱1.0",
            "mapped_feature_ids": ["FEAT-PUBLIC-MUTUALITY", "FEAT-PRIVATE-EXCLUSION"],
            "adjudication_effect": "context_definition_only",
        },
        {
            "unit_id": "POL-333FAA58-LOVE1-EQUALITY-NONEXPLOITATION",
            "start_marker": "为了治理的需要，我们有必要新增一个叫爱1.0",
            "end_marker": "“爱2证明”（Proof of Love2，PoL2）这样的命名方式",
            "mapped_feature_ids": [
                "FEAT-PUBLIC-MUTUALITY",
                "FEAT-PRIVATE-EXCLUSION",
                "FEAT-RESPECT",
            ],
            "adjudication_effect": "context_definition_only",
        },
    ]
    rows: list[dict[str, Any]] = []
    for definition in definitions:
        start, end = _relative_paragraph(text, definition.pop("start_marker"), definition.pop("end_marker"))
        excerpt = text[start:end]
        row: dict[str, Any] = {
            "schema": "pol2-pol-snapshot-source-unit-v1",
            **definition,
            "source_file": chapter.name,
            "span": f"{start}:{end}",
            "text": excerpt,
            "sha256": sha256_text(excerpt),
        }
        row["unit_sha256"] = sha_without(row, "unit_sha256")
        rows.append(row)
    return rows


def build_snapshot(
    *,
    baseline_dir: Path,
    source_dir: Path,
    output_dir: Path,
    commit: str,
    repository: str = "https://github.com/naturaldao/NaturalDAO",
    check: bool = False,
) -> dict[str, Any]:
    baseline_dir = baseline_dir.resolve()
    source_dir = source_dir.resolve()
    output_dir = output_dir.resolve()
    baseline = _files(baseline_dir)
    source = _files(source_dir)
    _require(set(baseline) == set(source), "baseline and published source file sets differ")
    _require(len(commit) == 40 and all(c in "0123456789abcdef" for c in commit), "commit must be a lowercase 40-character SHA")

    files: list[dict[str, Any]] = []
    diff_records: list[dict[str, Any]] = []
    for name in sorted(source):
        old = baseline[name].read_bytes()
        new = source[name].read_bytes()
        old_sha = sha256_bytes(old)
        new_sha = sha256_bytes(new)
        changed = old != new
        files.append(
            {
                "name": name,
                "baseline_sha256": old_sha,
                "published_sha256": new_sha,
                "bytes": len(new),
                "changed": changed,
            }
        )
        if changed:
            old_lines = old.decode("utf-8").splitlines()
            new_lines = new.decode("utf-8").splitlines()
            patch = list(
                difflib.unified_diff(
                    old_lines,
                    new_lines,
                    fromfile=f"baseline/{name}",
                    tofile=f"published/{name}",
                    lineterm="",
                )
            )
            diff_records.append(
                {
                    "name": name,
                    "baseline_sha256": old_sha,
                    "published_sha256": new_sha,
                    "added_lines": sum(line.startswith("+") and not line.startswith("+++") for line in patch),
                    "removed_lines": sum(line.startswith("-") and not line.startswith("---") for line in patch),
                    "patch": "\n".join(patch) + "\n",
                }
            )

    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "repository": repository.rstrip("/"),
        "commit": commit,
        "baseline_label": "frozen-working-policy-v0.5",
        "published_file_count": len(files),
        "changed_file_count": len(diff_records),
        "changed_files": [row["name"] for row in diff_records],
        "files": files,
        "policy": {
            "historical_working_tree_rewritten": False,
            "source_offsets_retroactively_rewritten": False,
            "new_units_change_existing_adjudication": False,
        },
    }
    manifest["manifest_sha256"] = sha_without(manifest, "manifest_sha256")
    diff_report: dict[str, Any] = {
        "schema": DIFF_SCHEMA,
        "commit": commit,
        "changed_file_count": len(diff_records),
        "files": diff_records,
    }
    diff_report["report_sha256"] = sha_without(diff_report, "report_sha256")

    if check:
        expected = {
            "snapshot_manifest.json": json_bytes(manifest),
            "diff_report.json": json_bytes(diff_report),
        }
        for name, content in expected.items():
            path = output_dir / name
            _require(path.is_file() and path.read_bytes() == content, f"snapshot artifact drift: {name}")
        for name, path in source.items():
            target = output_dir / "PoL" / name
            _require(target.is_file() and target.read_bytes() == path.read_bytes(), f"snapshot source drift: {name}")
        for name, path in baseline.items():
            if name in source:
                continue
            _require(not (output_dir / "PoL" / name).exists(), f"unexpected source copy: {name}")
        _require((output_dir / "source_updates.jsonl").is_file(), "source update ledger missing")
        return {"status": "validated", "manifest_sha256": manifest["manifest_sha256"]}

    target_pol = output_dir / "PoL"
    if target_pol.exists():
        for path in target_pol.glob("*.md"):
            path.unlink()
    target_pol.mkdir(parents=True, exist_ok=True)
    for name, path in source.items():
        shutil.copy2(path, target_pol / name)
    (output_dir / "snapshot_manifest.json").write_bytes(json_bytes(manifest))
    (output_dir / "diff_report.json").write_bytes(json_bytes(diff_report))
    (output_dir / "source_updates.jsonl").write_bytes(jsonl_bytes(_new_units(target_pol)))
    validate_snapshot(output_dir)
    return {
        "status": "built",
        "manifest_sha256": manifest["manifest_sha256"],
        "published_file_count": len(files),
        "changed_file_count": len(diff_records),
    }


def validate_snapshot(output_dir: Path) -> dict[str, Any]:
    manifest = json.loads((output_dir / "snapshot_manifest.json").read_text(encoding="utf-8"))
    _require(manifest.get("schema") == SCHEMA, "snapshot manifest schema mismatch")
    _require(manifest.get("manifest_sha256") == sha_without(manifest, "manifest_sha256"), "snapshot manifest self-hash mismatch")
    files = manifest["files"]
    _require(len(files) == manifest["published_file_count"], "snapshot file count mismatch")
    for row in files:
        path = output_dir / "PoL" / row["name"]
        _require(path.is_file(), f"snapshot file missing: {row['name']}")
        _require(sha256_bytes(path.read_bytes()) == row["published_sha256"], f"snapshot file hash mismatch: {row['name']}")
        _require(path.stat().st_size == row["bytes"], f"snapshot file size mismatch: {row['name']}")
    diff_report = json.loads((output_dir / "diff_report.json").read_text(encoding="utf-8"))
    _require(diff_report.get("schema") == DIFF_SCHEMA, "snapshot diff schema mismatch")
    _require(diff_report.get("report_sha256") == sha_without(diff_report, "report_sha256"), "snapshot diff self-hash mismatch")
    _require(diff_report["changed_file_count"] == manifest["changed_file_count"], "snapshot diff count mismatch")
    updates = [json.loads(line) for line in (output_dir / "source_updates.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    _require(len(updates) == 2, "snapshot update-unit count mismatch")
    for row in updates:
        _require(row.get("unit_sha256") == sha_without(row, "unit_sha256"), f"update unit hash mismatch: {row.get('unit_id')}")
        source = (output_dir / "PoL" / row["source_file"]).read_text(encoding="utf-8")
        start, end = (int(item) for item in row["span"].split(":"))
        _require(source[start:end] == row["text"], f"update unit span mismatch: {row.get('unit_id')}")
        _require(sha256_text(row["text"]) == row["sha256"], f"update unit excerpt hash mismatch: {row.get('unit_id')}")
    return {
        "status": "validated",
        "manifest_sha256": manifest["manifest_sha256"],
        "published_file_count": len(files),
        "changed_file_count": manifest["changed_file_count"],
        "update_unit_count": len(updates),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import and validate a published PoL source snapshot")
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--repository", default="https://github.com/naturaldao/NaturalDAO")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.check:
            result = validate_snapshot(args.out)
        else:
            result = build_snapshot(
                baseline_dir=args.baseline,
                source_dir=args.source,
                output_dir=args.out,
                commit=args.commit,
                repository=args.repository,
            )
    except PolSnapshotError as exc:
        print(f"Pol snapshot error: {exc}")
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
