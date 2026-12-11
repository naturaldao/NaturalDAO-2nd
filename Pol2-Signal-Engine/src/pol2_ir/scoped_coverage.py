"""Build an explicit partial-coverage freeze without rewriting adjudication."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

import yaml


SCHEMA = "pol2-scoped-coverage-freeze-v1"
SCOPE_SCHEMA = "pol2-coverage-scope-v1"
GAP_SCHEMA = "pol2-coverage-gap-v1"
EXPECTED_TOTAL = 428
EXPECTED_RESOLVED = 357
EXPECTED_GAPS = 71
EXPECTED_FEATURES = 7
EXPECTED_RULES = 31
EXPECTED_FIXTURES = 165

ROUND7_ADJUDICATION_SHA256 = "63b111cc1af50a8df2f01d56434ab6c86b4a516044b930ac69875bec3a9b832b"
ROUND7_FEATURE_MATRIX_SHA256 = "c8e2ff4f2c96b6cd59a6be920719362b5db78cac8ef2152517784b384845b6a0"
ROUND7_SEMANTIC_AUDIT_SHA256 = "901e161d9583323489dcbe9760da2d0687a583760153b6d8076026f79cb3ebab"
ROUND7_EVIDENCE_SHA256 = "f7bd161e920a830bbfb8049ef88ac7d6ae7260eeac45765b0f2bba6ba1f8cc70"
ROUND7_DIFF_SHA256 = "671b93a51cbb750b6323ead2f85443353613d2b2e33f1c53f1de4d2b90747918"
RULE_REGISTRY_SHA256 = "88c90058fda5a263cf175ac695a71680a18b66e7e095433bf9bb7525c3bb60d2"
FIXTURE_BUNDLE_SHA256 = "da6eb8a152869474fda3e34416645ce656e8b54d20f224f613edcc7860bdcc1d"
SNAPSHOT_MANIFEST_FILE_SHA256 = "b89806684318d7503029795372942ea68359b241bdaa297614f055e51a953c8f"
LATEST_POL_IMPACT_SHA256 = "cf780acf1790a068868499ba44685be5b7703e4fd4cfb54d47f591a5a91ebed8"


class ScopedCoverageError(ValueError):
    pass


class _ArgParser(argparse.ArgumentParser):
    pass


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def sha_without(record: dict[str, Any], field: str) -> str:
    return sha256_text(canonical_json({key: value for key, value in record.items() if key != field}))


def json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def jsonl_bytes(rows: Iterable[dict[str, Any]]) -> bytes:
    return b"".join((canonical_json(row) + "\n").encode("utf-8") for row in rows)


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise ScopedCoverageError(message)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    _require(path.is_file(), f"missing JSONL input: {path}")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _read_json(path: Path) -> dict[str, Any]:
    _require(path.is_file(), f"missing JSON input: {path}")
    value = json.loads(path.read_text(encoding="utf-8"))
    _require(isinstance(value, dict), f"JSON root must be an object: {path}")
    return value


def _pinned(path: Path, expected: str, label: str) -> None:
    _require(path.is_file(), f"missing pinned {label}: {path}")
    actual = sha256_file(path)
    _require(actual == expected, f"pinned {label} hash mismatch: expected={expected} actual={actual}")


def _record_hash(record: dict[str, Any]) -> str:
    return sha256_text(canonical_json(record))


def build_scoped_coverage(
    root: Path,
    *,
    out_dir: Path | None = None,
    check: bool = False,
) -> dict[str, Any]:
    root = root.resolve()
    out_dir = (out_dir or root / "data/theory/extraction/scoped/v0_6_1").resolve()
    adjudication_path = root / "data/theory/extraction/adjudication_round7.jsonl"
    feature_matrix_path = root / "artifacts/theory/round7_context/round7_feature_matrix.jsonl"
    semantic_audit_path = root / "data/theory/extraction/round7/semantic_audit.json"
    round7_evidence_path = root / "data/theory/extraction/round7/round7_evidence.json"
    round7_diff_path = root / "data/theory/extraction/round7/diff_report.json"
    registry_path = root / "rules/v0_6/rule_registry.yaml"
    fixtures_path = root / "fixtures/theory/rule_cases.jsonl"
    snapshot_manifest_path = root / "data/theory/snapshots/github-333faa58/snapshot_manifest.json"
    latest_impact_path = root / "reports/latest_pol_round7_impact.md"

    for path, digest, label in (
        (adjudication_path, ROUND7_ADJUDICATION_SHA256, "Round7 adjudication"),
        (feature_matrix_path, ROUND7_FEATURE_MATRIX_SHA256, "Round7 feature matrix"),
        (semantic_audit_path, ROUND7_SEMANTIC_AUDIT_SHA256, "Round7 semantic audit"),
        (round7_evidence_path, ROUND7_EVIDENCE_SHA256, "Round7 evidence"),
        (round7_diff_path, ROUND7_DIFF_SHA256, "Round7 diff"),
        (registry_path, RULE_REGISTRY_SHA256, "v0.6 rule registry"),
        (fixtures_path, FIXTURE_BUNDLE_SHA256, "rule fixture bundle"),
        (snapshot_manifest_path, SNAPSHOT_MANIFEST_FILE_SHA256, "published PoL snapshot manifest"),
        (latest_impact_path, LATEST_POL_IMPACT_SHA256, "latest PoL impact report"),
    ):
        _pinned(path, digest, label)

    records = _read_jsonl(adjudication_path)
    _require(len(records) == EXPECTED_TOTAL, "Round7 adjudication must contain 428 records")
    _require(len({row["source_id"] for row in records}) == EXPECTED_TOTAL, "duplicate Round7 source IDs")
    status_counts = Counter(row["status"] for row in records)
    _require(status_counts == {"resolved": EXPECTED_RESOLVED, "hold": EXPECTED_GAPS}, "Round7 status counts must be 357/71")
    resolved = [row for row in records if row["status"] == "resolved"]
    excluded = [row for row in records if row["status"] == "hold"]
    _require(len(resolved) == EXPECTED_RESOLVED and len(excluded) == EXPECTED_GAPS, "scoped partition mismatch")
    for row in records:
        _require(row.get("adjudication_sha256") == sha_without(row, "adjudication_sha256"), f"record hash mismatch: {row['source_id']}")

    matrix = {row["source_id"]: row for row in _read_jsonl(feature_matrix_path)}
    excluded_ids = {row["source_id"] for row in excluded}
    _require(excluded_ids <= set(matrix), "Round7 feature matrix does not cover the excluded set")
    packages = {
        row["source_id"]: row
        for row in _read_jsonl(root / "artifacts/theory/round7_context/context_packages.jsonl")
    }
    semantic = _read_json(semantic_audit_path)
    semantic_by_id = {row["source_id"]: row for row in semantic["decisions"]}

    gap_rows: list[dict[str, Any]] = []
    for record in excluded:
        source_id = record["source_id"]
        _require(source_id in packages and source_id in matrix, f"excluded source lacks Round7 context: {source_id}")
        features = matrix[source_id]["features"]
        unresolved: list[str] = []
        missing_by_feature: dict[str, list[str]] = {}
        for feature in features:
            if feature["consensus_verdict"] == "ambiguous":
                unresolved.append(feature["feature_id"])
                missing: list[str] = []
                for reviewer in ("a", "b", "c"):
                    payload = feature.get("reviewers", {}).get(reviewer, {})
                    for item in payload.get("missing_required_facts", []):
                        if item not in missing:
                            missing.append(item)
                missing_by_feature[feature["feature_id"]] = missing
        _require(unresolved, f"excluded source has no unresolved feature: {source_id}")
        semantic_row = semantic_by_id.get(source_id)
        gap: dict[str, Any] = {
            "schema": GAP_SCHEMA,
            "source_id": source_id,
            "scope_status": "coverage_gap",
            "target_role": packages[source_id]["target_role"],
            "source_file": packages[source_id]["source_file"],
            "target_span": packages[source_id]["target"]["span"],
            "target_sha256": packages[source_id]["target"]["sha256"],
            "adjudication_record_sha256": _record_hash(record),
            "unresolved_feature_ids": unresolved,
            "missing_required_facts": missing_by_feature,
            "semantic_audit_verdict": semantic_row.get("verdict") if semantic_row else None,
            "semantic_risk_codes": semantic_row.get("risk_codes", []) if semantic_row else [],
            "reason": "target evidence did not close all required facts after Round7 and latest published PoL review",
        }
        gap["gap_sha256"] = sha_without(gap, "gap_sha256")
        gap_rows.append(gap)

    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    rule_ids = sorted(row["rule_id"] for row in registry.get("rules", []))
    _require(len(rule_ids) == EXPECTED_RULES, "rule registry must contain 31 inference rules")
    fixture_count = len(_read_jsonl(fixtures_path))
    _require(fixture_count == EXPECTED_FIXTURES, "fixture bundle must contain 165 fixtures")

    included_bytes = jsonl_bytes(resolved)
    gap_bytes = jsonl_bytes(gap_rows)
    scope = {
        "schema": SCOPE_SCHEMA,
        "scope_kind": "partial_explicit_coverage_gap",
        "total_source_count": EXPECTED_TOTAL,
        "included_resolved_count": EXPECTED_RESOLVED,
        "coverage_gap_count": EXPECTED_GAPS,
        "included_source_ids": [row["source_id"] for row in resolved],
        "coverage_gap_source_ids": [row["source_id"] for row in excluded],
        "source_snapshot": {
            "repository": "https://github.com/naturaldao/NaturalDAO",
            "commit": "333faa58908813eff64062a8c49ef44499e649e8",
            "manifest_path": "data/theory/snapshots/github-333faa58/snapshot_manifest.json",
            "manifest_sha256": SNAPSHOT_MANIFEST_FILE_SHA256,
            "latest_review_conclusion": "no new source closure",
        },
        "scope_policy": {
            "excluded_units_may_supply_positive_feature_evidence": False,
            "excluded_units_may_be_silently_resolved": False,
            "repeat_same_evidence_review_allowed": False,
            "runtime_unknown_coverage_bucket": "not_covered",
        },
    }
    scope["scope_sha256"] = sha_without(scope, "scope_sha256")
    scope_bytes = json_bytes(scope)

    report: dict[str, Any] = {
        "schema": SCHEMA,
        "freeze_id": "pol2-v0.6.1-scoped-2026-11-28",
        "scope_kind": "partial_explicit_coverage_gap",
        "gate_state": "pass",
        "production_release_approved": False,
        "core_adjudication_gate_state": "hold",
        "coverage": {
            "total_source_count": EXPECTED_TOTAL,
            "included_resolved_count": EXPECTED_RESOLVED,
            "coverage_gap_count": EXPECTED_GAPS,
        },
        "features": {"count": EXPECTED_FEATURES, "status": "tested"},
        "rules": {"count": EXPECTED_RULES, "fixture_count": EXPECTED_FIXTURES},
        "input_hashes": {
            "round7_adjudication_sha256": ROUND7_ADJUDICATION_SHA256,
            "round7_feature_matrix_sha256": ROUND7_FEATURE_MATRIX_SHA256,
            "round7_semantic_audit_sha256": ROUND7_SEMANTIC_AUDIT_SHA256,
            "round7_evidence_sha256": ROUND7_EVIDENCE_SHA256,
            "round7_diff_sha256": ROUND7_DIFF_SHA256,
            "rule_registry_sha256": RULE_REGISTRY_SHA256,
            "fixture_bundle_sha256": FIXTURE_BUNDLE_SHA256,
            "snapshot_manifest_sha256": SNAPSHOT_MANIFEST_FILE_SHA256,
            "latest_pol_impact_sha256": LATEST_POL_IMPACT_SHA256,
        },
        "limitations": [
            "71 source units are explicit coverage gaps and are excluded from the frozen evidence scope",
            "the historical core adjudication remains on hold",
            "default theory freeze is not switched to this scoped view",
            "external immutable storage and signatures remain deployment concerns",
        ],
    }
    report["report_sha256"] = sha_without(report, "report_sha256")

    expected_files = {
        "included_adjudication.jsonl": included_bytes,
        "coverage_gaps.jsonl": gap_bytes,
        "coverage_scope.json": scope_bytes,
        "freeze_report.json": json_bytes(report),
    }
    if check:
        for name, content in expected_files.items():
            path = out_dir / name
            _require(path.is_file() and path.read_bytes() == content, f"scoped output drift: {name}")
        return {
            "status": "validated",
            "included": EXPECTED_RESOLVED,
            "coverage_gaps": EXPECTED_GAPS,
            "report_sha256": report["report_sha256"],
        }
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, content in expected_files.items():
        (out_dir / name).write_bytes(content)
    return build_scoped_coverage(root, out_dir=out_dir, check=True)


def main(argv: list[str] | None = None) -> int:
    parser = _ArgParser(description="Build or validate the explicit partial-coverage freeze")
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = build_scoped_coverage(args.root, out_dir=args.out, check=args.check)
    except ScopedCoverageError as exc:
        print(f"Scoped coverage error: {exc}")
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
