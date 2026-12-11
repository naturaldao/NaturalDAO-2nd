from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import yaml

from .enums import (
    CaseType,
    ConflictStatus,
    CoverageStatus,
    FeatureStatus,
    RelationPresence,
    RuleTestStatus,
    TheoryDisposition,
)
from .errors import FreezeError, MatrixError
from .io import (
    canonical_json,
    decode_list,
    decode_object,
    read_csv_raw,
    read_jsonl,
    read_model_rows,
    sha256_file,
    sha256_text,
    write_csv,
)
from .models import (
    ConflictRow,
    CoverageRow,
    FeatureRow,
    FreezeReport,
    RuleTestRow,
    SourceCatalogRow,
    TheoryUnitRow,
)


SOURCE_FIELDS = ["source_id", "source_span", "source_hash", "chapter_path", "source_order"]
THEORY_FIELDS = ["source_id", "source_span", "normative_type", "relation_dimensions", "candidate_feature_ids", "disposition", "reason"]
FEATURE_FIELDS = ["feature_id", "definition", "source_refs", "relation_dimensions", "required_facts", "positive_conditions", "negative_conditions", "unknown_conditions", "exceptions", "rule_ids", "test_refs", "status"]
RULE_TEST_FIELDS = ["rule_id", "feature_id", "case_kind", "fixture_id", "expected_state", "expected_case_type", "engine", "proof_requirement", "status"]
CONFLICT_FIELDS = ["feature_a", "feature_b", "relation", "priority", "resolution", "test_refs", "status"]
COVERAGE_FIELDS = ["theory_unit_id", "candidate_feature_id", "rule_id", "test_id", "status"]

LIST_FIELDS = {
    "relation_dimensions",
    "candidate_feature_ids",
    "source_refs",
    "required_facts",
    "positive_conditions",
    "negative_conditions",
    "unknown_conditions",
    "exceptions",
    "rule_ids",
    "test_refs",
}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DEFAULT_THEORY_VERSION = "v0.6"
DEFAULT_MATRIX_BUNDLE_VERSION = "matrices-v0.6"
DEFAULT_RULE_REGISTRY = Path("rules/v0_6/rule_registry.yaml")


@dataclass
class MatrixBundle:
    source_catalog: list[SourceCatalogRow]
    theory_units: list[TheoryUnitRow]
    features: list[FeatureRow]
    rule_tests: list[RuleTestRow]
    conflicts: list[ConflictRow]
    coverage: list[CoverageRow]


@dataclass
class ValidationReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


def _paragraph_ranges(text: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    start = 0
    for match in re.finditer(r"\n\s*\n", text):
        _append_range(ranges, text, start, match.start())
        start = match.end()
    _append_range(ranges, text, start, len(text))
    return ranges


def _append_range(ranges: list[tuple[int, int]], text: str, start: int, end: int) -> None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if end > start:
        ranges.append((start, end))


def build_source_catalog(source_dir: Path, output: Path) -> list[SourceCatalogRow]:
    rows: list[SourceCatalogRow] = []
    files = sorted(source_dir.rglob("*.md"), key=lambda p: (str(p.relative_to(source_dir)), p.as_posix()))
    order = 0
    for path in files:
        text = path.read_text(encoding="utf-8")
        file_hash = sha256_text(text)
        rel = str(path.relative_to(source_dir))
        path_hash = sha256_text(rel)[:6]
        for paragraph_index, (start, end) in enumerate(_paragraph_ranges(text), 1):
            rows.append(
                SourceCatalogRow(
                    source_id=f"TU-{path_hash}-{file_hash[:6]}-{paragraph_index:04d}",
                    source_span=f"{start}:{end}#{file_hash}",
                    source_hash=file_hash,
                    chapter_path=f"{rel}#段{paragraph_index}",
                    source_order=order,
                )
            )
            order += 1
    write_csv(output, SOURCE_FIELDS, rows)
    return rows


def read_source_catalog(path: Path) -> list[SourceCatalogRow]:
    return read_model_rows(path, SOURCE_FIELDS, SourceCatalogRow)


def validate_source_catalog(rows: list[SourceCatalogRow], source_dir: Path) -> ValidationReport:
    report = ValidationReport()
    ids = [row.source_id for row in rows]
    if len(ids) != len(set(ids)):
        report.errors.append("source_catalog source_id values must be unique")
    orders = [row.source_order for row in rows]
    if sorted(orders) != list(range(len(rows))):
        report.errors.append("source_order must be a contiguous zero-based sequence")
    by_file: dict[str, list[SourceCatalogRow]] = {}
    for row in rows:
        file_name = row.chapter_path.split("#", 1)[0]
        by_file.setdefault(file_name, []).append(row)
    for file_name, items in by_file.items():
        source_root = source_dir.resolve()
        path = (source_dir / file_name).resolve()
        if not path.is_relative_to(source_root):
            report.errors.append(f"catalog chapter_path escapes source root: {file_name}")
            continue
        if not path.is_file():
            report.errors.append(f"catalog chapter_path does not exist: {file_name}")
            continue
        text = path.read_text(encoding="utf-8")
        actual_hash = sha256_text(text)
        ranges: list[tuple[int, int]] = []
        for row in items:
            if row.source_hash != actual_hash:
                report.errors.append(f"source hash mismatch: {row.source_id}")
            match = re.fullmatch(r"(\d+):(\d+)#([0-9a-f]{64})", row.source_span)
            if not match:
                report.errors.append(f"invalid source_span: {row.source_id}")
                continue
            start, end, span_hash = int(match.group(1)), int(match.group(2)), match.group(3)
            if span_hash != actual_hash or start >= end or end > len(text):
                report.errors.append(f"invalid source range/hash: {row.source_id}")
            ranges.append((start, end))
        ranges.sort()
        for (a_start, a_end), (b_start, b_end) in zip(ranges, ranges[1:]):
            if b_start < a_end:
                report.errors.append(f"overlapping source spans in {file_name}")
        non_whitespace = {i for i, char in enumerate(text) if not char.isspace()}
        covered = set()
        for start, end in ranges:
            covered.update(range(start, end))
        if non_whitespace - covered:
            report.errors.append(f"source_catalog leaves uncovered non-whitespace in {file_name}")
        if len({row.source_order for row in items}) != len(items):
            report.errors.append(f"source_order must be unique in {file_name}")
    return report


def validate_extraction_records(
    source_ids: set[str],
    pass2_records: list[dict],
    adjudication_records: list[dict],
    pass1_records: list[dict] | None = None,
    catalog_rows: list[SourceCatalogRow] | None = None,
    theory_units: list[TheoryUnitRow] | None = None,
) -> ValidationReport:
    report = ValidationReport()
    pass2_ids = {record.get("source_id") for record in pass2_records}
    adjudication_ids = {record.get("source_id") for record in adjudication_records}
    if pass2_ids != source_ids:
        report.errors.append("pass2_blind does not cover source_catalog exactly")
    if adjudication_ids != source_ids:
        report.errors.append("adjudication does not cover source_catalog exactly")
    if pass1_records is not None:
        pass1_ids = {record.get("source_id") for record in pass1_records}
        if not pass1_ids <= source_ids:
            report.errors.append("pass1_codex contains source IDs outside source_catalog")
        if theory_units is not None:
            by_unit = {row.source_id: set(row.candidate_feature_ids) for row in theory_units}
            for record in pass1_records:
                if set(record.get("candidate_feature_ids", [])) != by_unit.get(record.get("source_id"), set()):
                    report.errors.append(f"pass1 candidate mismatch: {record.get('source_id')}")
    if catalog_rows is not None:
        catalog_by_id = {row.source_id: row for row in catalog_rows}
        for record in pass2_records:
            row = catalog_by_id.get(record.get("source_id"))
            if row and record.get("source_span") != row.source_span:
                report.errors.append(f"pass2 source span mismatch: {record.get('source_id')}")
    required_pass2 = {
        "record_id", "agent_run_id", "context_id", "model_version", "prompt_sha256",
        "source_snapshot_sha256", "output_sha256", "source_id", "source_span",
        "normative_type", "proposed_feature_signature", "proposed_disposition", "reason",
    }
    required_adjudication = {
        "adjudication_id", "pass1_record_ids", "pass2_record_ids", "agreement",
        "difference_type", "resolver_kind", "resolution", "round", "final_disposition",
        "resolver_agent_run_id", "resolver_context_id", "round1_diff_ref",
        "round2_evidence_ref", "status", "adjudication_sha256",
    }
    if any(required_pass2 - set(record) for record in pass2_records):
        report.errors.append("pass2_blind record has missing required fields")
    if any(required_adjudication - set(record) for record in adjudication_records):
        report.errors.append("adjudication record has missing required fields")
    if any(record.get("status") not in {"resolved", "hold", "human_escalated"} for record in adjudication_records):
        report.errors.append("adjudication contains invalid status")
    if any(record.get("status") == "resolved" and record.get("agreement") is not True for record in adjudication_records):
        report.errors.append("adjudication resolved record lacks agreement=true")
    if any(record.get("status") == "hold" and record.get("agreement") is True for record in adjudication_records):
        report.errors.append("adjudication hold record has agreement=true")
    report.errors.extend(validate_round2_adjudication_records(adjudication_records))
    report.errors.extend(validate_round3_adjudication_records(adjudication_records))
    return report


def _payload_sha256(record: dict[str, Any], hash_field: str) -> str:
    payload = {key: value for key, value in record.items() if key != hash_field}
    return sha256_text(canonical_json(payload))


def validate_round2_adjudication_records(records: list[dict]) -> list[str]:
    """Validate round-2 evidence without affecting ordinary round-1 fixtures.

    A bundle opts into this stricter contract as soon as one adjudication row
    carries a round-2 marker.  In that mode every row must carry the evidence
    and hashes, so a caller cannot keep a few genuine rows while hand-editing
    the others.
    """
    marked = [
        record
        for record in records
        if "round2_evidence" in record
        or "round2_evidence_sha256" in record
        or "round2_outcome" in record
    ]
    if not marked:
        return []

    errors: list[str] = []
    if len(marked) != len(records):
        errors.append("round2 adjudication mixes marked and unmarked records")
    policy_hashes: set[str] = set()
    for record in records:
        source_id = record.get("source_id", "<unknown>")
        evidence = record.get("round2_evidence")
        if not isinstance(evidence, dict):
            errors.append(f"round2 adjudication record lacks evidence: {source_id}")
            continue
        policy_hash = evidence.get("policy_sha256")
        if not isinstance(policy_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", policy_hash):
            errors.append(f"round2 policy hash is invalid: {source_id}")
        else:
            policy_hashes.add(policy_hash)
        if record.get("round2_evidence_sha256") != _payload_sha256(evidence, "round2_evidence_sha256"):
            errors.append(f"round2 evidence hash mismatch: {source_id}")
        if record.get("adjudication_sha256") != _payload_sha256(record, "adjudication_sha256"):
            errors.append(f"adjudication hash mismatch: {source_id}")
        if evidence.get("source_id") != source_id:
            errors.append(f"round2 evidence source mismatch: {source_id}")
        round2_status = record.get("round2_status", record.get("status"))
        if evidence.get("final_status") != round2_status:
            errors.append(f"round2 final status mismatch: {source_id}")
        if record.get("round2_outcome") not in {
            "baseline_resolved_preserved",
            "promoted_to_resolved",
            "retained_hold",
        }:
            errors.append(f"round2 outcome is invalid: {source_id}")
        expected_status = (
            "hold"
            if record.get("round2_outcome") == "retained_hold"
            else "resolved"
            if record.get("round2_outcome") in {"baseline_resolved_preserved", "promoted_to_resolved"}
            else None
        )
        if expected_status is not None and round2_status != expected_status:
            errors.append(f"round2 outcome and status disagree: {source_id}")
        if record.get("round1_diff_ref") != "blind_reextract/diff_report.json":
            errors.append(f"round1 diff reference is invalid: {source_id}")
        if record.get("round2_evidence_ref") != "blind_reextract/round2_evidence.json":
            errors.append(f"round2 evidence reference is invalid: {source_id}")
        if record.get("round1_diff_record_id") != source_id:
            errors.append(f"round1 diff record key is invalid: {source_id}")
        if record.get("round2_evidence_record_id") != source_id:
            errors.append(f"round2 evidence record key is invalid: {source_id}")

        normalization = evidence.get("normalization")
        if not isinstance(normalization, dict) or not normalization.get("basis"):
            errors.append(f"round2 normalization basis is missing: {source_id}")
        canonical = evidence.get("canonical_feature_ids")
        if not isinstance(canonical, list) or not all(isinstance(item, str) for item in canonical):
            errors.append(f"round2 canonical feature list is invalid: {source_id}")

        if record.get("status") == "resolved":
            if record.get("agreement") is not True:
                errors.append(f"round2 resolved record lacks agreement: {source_id}")
            for side_name in ("pass1_evidence", "pass2_evidence"):
                side = evidence.get(side_name)
                if not isinstance(side, dict):
                    errors.append(f"round2 resolved record lacks {side_name}: {source_id}")
                    continue
                references = side.get("evidence_refs")
                if not isinstance(references, list) or not references:
                    errors.append(f"round2 resolved record has no {side_name} source: {source_id}")
                    continue
                for item in references:
                    if not isinstance(item, dict) or not item.get("excerpt"):
                        errors.append(f"round2 evidence excerpt is missing: {source_id}")
                        continue
                    if item.get("excerpt_sha256") != sha256_text(item["excerpt"]):
                        errors.append(f"round2 evidence excerpt hash mismatch: {source_id}")
        elif record.get("status") == "hold":
            if record.get("agreement") is not False:
                errors.append(f"round2 hold record has agreement=true: {source_id}")
            if record.get("final_disposition") != "hold":
                errors.append(f"round2 hold record has a non-hold disposition: {source_id}")

    if len(policy_hashes) > 1:
        errors.append("round2 adjudication mixes policy hashes")
    return errors


def validate_round3_adjudication_records(records: list[dict]) -> list[str]:
    marked = [record for record in records if "round3_evidence" in record or "round3_outcome" in record]
    if not marked:
        return []
    errors: list[str] = []
    if len(marked) != len(records):
        errors.append("round3 adjudication mixes marked and unmarked records")
    for record in records:
        source_id = record.get("source_id", "<unknown>")
        evidence = record.get("round3_evidence")
        if not isinstance(evidence, dict):
            errors.append(f"round3 adjudication record lacks evidence: {source_id}")
            continue
        if record.get("round3_evidence_sha256") != _payload_sha256(evidence, "round3_evidence_sha256"):
            errors.append(f"round3 evidence hash mismatch: {source_id}")
        if record.get("adjudication_sha256") != _payload_sha256(record, "adjudication_sha256"):
            errors.append(f"round3 adjudication hash mismatch: {source_id}")
        if evidence.get("source_id") != source_id:
            errors.append(f"round3 source mismatch: {source_id}")
        if evidence.get("final_status") != record.get("status"):
            errors.append(f"round3 final status mismatch: {source_id}")
        if evidence.get("final_disposition") != record.get("final_disposition"):
            errors.append(f"round3 final disposition mismatch: {source_id}")
        outcome = record.get("round3_outcome")
        expected_status = (
            "hold"
            if outcome in {"retained_hold", "reopened_resolved"}
            else "resolved"
            if outcome in {"confirmed_resolved", "promoted_hold"}
            else None
        )
        if expected_status is None:
            errors.append(f"round3 outcome is invalid: {source_id}")
        elif record.get("status") != expected_status:
            errors.append(f"round3 outcome and status disagree: {source_id}")
        matches_pass1 = evidence.get("matches_pass1") is True
        matches_pass2 = evidence.get("matches_pass2") is True
        if record.get("status") == "resolved":
            if record.get("agreement") is not True:
                errors.append(f"round3 resolved record lacks agreement: {source_id}")
            if evidence.get("blind_disposition") == "hold" or not (matches_pass1 or matches_pass2):
                errors.append(f"round3 resolved record lacks a matching source review: {source_id}")
        else:
            if record.get("agreement") is not False:
                errors.append(f"round3 hold record has agreement=true: {source_id}")
            if record.get("final_disposition") != "hold":
                errors.append(f"round3 hold record has a non-hold disposition: {source_id}")
        blind_evidence = evidence.get("blind_evidence")
        if not isinstance(blind_evidence, list):
            errors.append(f"round3 blind evidence is invalid: {source_id}")
            continue
        for item in blind_evidence:
            excerpt = item.get("excerpt") if isinstance(item, dict) else None
            if not isinstance(excerpt, str) or not excerpt:
                errors.append(f"round3 blind evidence excerpt is missing: {source_id}")
            elif item.get("excerpt_sha256") != sha256_text(excerpt):
                errors.append(f"round3 blind evidence hash mismatch: {source_id}")
    return errors


def validate_round3_recomputation(
    records: list[dict[str, Any]],
    *,
    theory_root: Path,
    source_catalog: list[SourceCatalogRow],
) -> list[str]:
    errors: list[str] = []
    if not any("round3_evidence" in record for record in records):
        return errors
    blind_root = theory_root / "blind_codex_round3"
    output_root = blind_root / "outputs"
    blind_by_source: dict[str, dict[str, Any]] = {}
    blind_file_hashes: dict[str, str] = {}
    for path in sorted(output_root.glob("agent_*.jsonl")):
        file_hash = sha256_file(path)
        blind_file_hashes[path.name] = file_hash
        for raw in read_jsonl(path):
            source_id = raw.get("source_id")
            if not isinstance(source_id, str) or source_id in blind_by_source:
                errors.append(f"invalid or duplicate blind source: {source_id}")
                continue
            raw_features = raw.get("candidate_feature_ids", [])
            aliases = {
                "FEAT-PUBLIC-MUTALITY": "FEAT-PUBLIC-MUTUALITY",
            }
            normalized_features = sorted({aliases.get(item, item) for item in raw_features if isinstance(item, str)})
            normalized_evidence = []
            for item in raw.get("evidence", []):
                excerpt = item.get("excerpt") if isinstance(item, dict) else None
                if isinstance(excerpt, str):
                    normalized_evidence.append(
                        {
                            "excerpt": excerpt,
                            "excerpt_sha256": sha256_text(excerpt),
                            "reason": str(item.get("reason", ""))[:1000],
                        }
                    )
            normalized = dict(raw)
            normalized["candidate_feature_ids"] = normalized_features
            normalized["evidence"] = normalized_evidence
            normalized["raw_output_sha256"] = file_hash
            normalized["reviewer_agent_id"] = path.stem.removeprefix("agent_")
            normalized["reviewer_model_version"] = "codex-subagent-runtime-unattested"
            normalized["reviewer_context_id"] = "source-only-codex-round3"
            normalized["normalization"] = [
                {"from": source, "to": target}
                for source, target in aliases.items()
                if source in raw_features
            ]
            blind_by_source[source_id] = normalized
    if set(blind_by_source) != {row.source_id for row in source_catalog}:
        errors.append("blind output does not cover source_catalog exactly")
    round2_path = theory_root / "extraction" / "adjudication_round2.jsonl"
    round2_by_source = {row["source_id"]: row for row in read_jsonl(round2_path)}
    with (theory_root / "matrices/theory_unit_matrix.csv").open(encoding="utf-8", newline="") as handle:
        matrix_by_source = {row["source_id"]: row for row in csv.DictReader(handle)}
    expected_input_hashes = {
        "source_catalog_sha256": sha256_file(theory_root / "source_catalog.csv"),
        "round2_adjudication_sha256": sha256_file(round2_path),
        "adjudicator_implementation_sha256": sha256_file(Path(__file__).parents[2] / "scripts/adjudicate_theory_round3.py"),
        "blind_files": blind_file_hashes,
    }
    catalog_by_source = {row.source_id: row for row in source_catalog}
    for record in records:
        source_id = record.get("source_id")
        blind = blind_by_source.get(source_id)
        round2 = round2_by_source.get(source_id)
        matrix = matrix_by_source.get(source_id)
        evidence = record.get("round3_evidence")
        if blind is None or round2 is None or matrix is None or not isinstance(evidence, dict):
            errors.append(f"round3 recomputation input missing: {source_id}")
            continue
        expected_evidence = {
            "round": 3,
            "reviewer_agent_id": blind["reviewer_agent_id"],
            "reviewer_model_version": blind["reviewer_model_version"],
            "runtime_attestation": False,
            "reviewer_context_id": blind["reviewer_context_id"],
            "source_id": source_id,
            "source_span": catalog_by_source[source_id].source_span,
            "blind_disposition": blind["disposition"],
            "blind_candidate_feature_ids": blind["candidate_feature_ids"],
            "blind_evidence": blind["evidence"],
            "blind_evidence_sha256": sha256_text(canonical_json(blind["evidence"])),
            "blind_record_sha256": sha256_text(canonical_json(blind)),
            "pass1_feature_ids": sorted(json.loads(matrix["candidate_feature_ids"])),
            "pass2_feature_ids": sorted(round2.get("candidate_comparison", {}).get("pass2_normalized", [])),
            "matches_pass1": set(blind["candidate_feature_ids"]) == set(json.loads(matrix["candidate_feature_ids"])),
            "matches_pass2": set(blind["candidate_feature_ids"]) == set(round2.get("candidate_comparison", {}).get("pass2_normalized", [])),
            "normalization": blind["normalization"],
            "input_hashes": expected_input_hashes,
        }
        can_resolve = (
            blind["disposition"] != "hold"
            and (expected_evidence["matches_pass1"] or expected_evidence["matches_pass2"])
        )
        expected_status = "resolved" if can_resolve else "hold"
        expected_outcome = (
            "confirmed_resolved"
            if can_resolve and round2.get("status") == "resolved"
            else "promoted_hold"
            if can_resolve
            else "reopened_resolved"
            if round2.get("status") == "resolved"
            else "retained_hold"
        )
        expected_evidence["final_status"] = expected_status
        expected_evidence["final_disposition"] = (
            "candidate" if can_resolve and blind["candidate_feature_ids"] else "not_feature_with_reason"
            if can_resolve
            else "hold"
        )
        expected_evidence["round3_evidence_sha256"] = _payload_sha256(
            expected_evidence, "round3_evidence_sha256"
        )
        if evidence != expected_evidence:
            errors.append(f"round3 evidence does not follow the sealed blind result: {source_id}")
        if record.get("status") != expected_status:
            errors.append(f"round3 status does not follow the sealed blind result: {source_id}")
        if record.get("round3_outcome") != expected_outcome:
            errors.append(f"round3 outcome does not follow the sealed blind result: {source_id}")
        if record.get("round2_status") != round2.get("status"):
            errors.append(f"round3 round2_status drift: {source_id}")
    return errors


def read_bundle(root: Path) -> MatrixBundle:
    return MatrixBundle(
        source_catalog=read_source_catalog(root / "source_catalog.csv"),
        theory_units=read_model_rows(root / "matrices" / "theory_unit_matrix.csv", THEORY_FIELDS, TheoryUnitRow, LIST_FIELDS),
        features=read_model_rows(root / "matrices" / "feature_matrix.csv", FEATURE_FIELDS, FeatureRow, LIST_FIELDS),
        rule_tests=read_model_rows(root / "matrices" / "rule_test_matrix.csv", RULE_TEST_FIELDS, RuleTestRow),
        conflicts=read_model_rows(root / "matrices" / "feature_conflict_matrix.csv", CONFLICT_FIELDS, ConflictRow, LIST_FIELDS),
        coverage=read_model_rows(root / "matrices" / "feature_coverage.csv", COVERAGE_FIELDS, CoverageRow),
    )


def write_bundle(root: Path, bundle: MatrixBundle) -> None:
    write_csv(root / "source_catalog.csv", SOURCE_FIELDS, bundle.source_catalog)
    write_csv(root / "matrices" / "theory_unit_matrix.csv", THEORY_FIELDS, bundle.theory_units)
    write_csv(root / "matrices" / "feature_matrix.csv", FEATURE_FIELDS, bundle.features)
    write_csv(root / "matrices" / "rule_test_matrix.csv", RULE_TEST_FIELDS, bundle.rule_tests)
    write_csv(root / "matrices" / "feature_conflict_matrix.csv", CONFLICT_FIELDS, bundle.conflicts)
    write_csv(root / "matrices" / "feature_coverage.csv", COVERAGE_FIELDS, bundle.coverage)


def sync_feature_test_refs(bundle: MatrixBundle) -> None:
    fixture_ids_by_feature: dict[str, list[str]] = {}
    for row in bundle.rule_tests:
        if row.feature_id:
            fixture_ids_by_feature.setdefault(row.feature_id, []).append(row.fixture_id)

    for feature in bundle.features:
        test_refs = sorted(set(fixture_ids_by_feature.get(feature.feature_id, [])))
        honesty_draft = (
            feature.feature_id == "FEAT-HONESTY"
            and feature.status == FeatureStatus.DRAFT.value
        )
        if not test_refs and not honesty_draft:
            raise MatrixError(
                f"feature {feature.feature_id} has no rule-test fixtures",
                code="E_FEATURE_TEST_REFS",
            )
        feature.test_refs = test_refs


def _unique(items: Iterable[str], label: str, report: ValidationReport) -> set[str]:
    values = list(items)
    if len(values) != len(set(values)):
        report.errors.append(f"duplicate {label}")
    return set(values)


def validate_bundle(bundle: MatrixBundle, source_dir: Path | None = None) -> ValidationReport:
    report = ValidationReport()
    if not bundle.features:
        report.errors.append("matrix bundle contains no feature rows")
    source_ids = _unique((row.source_id for row in bundle.source_catalog), "source_catalog.source_id", report)
    unit_ids = _unique((row.source_id for row in bundle.theory_units), "theory_unit_matrix.source_id", report)
    feature_ids = _unique((row.feature_id for row in bundle.features), "feature_matrix.feature_id", report)
    fixture_ids = _unique((row.fixture_id for row in bundle.rule_tests), "rule_test_matrix.fixture_id", report)
    conflict_keys = [(row.feature_a, row.feature_b, row.relation) for row in bundle.conflicts]
    if len(conflict_keys) != len(set(conflict_keys)):
        report.errors.append("duplicate feature_conflict_matrix primary key")
    if source_dir is not None:
        report.errors.extend(validate_source_catalog(bundle.source_catalog, source_dir).errors)
    if source_ids != unit_ids:
        report.errors.append("source_catalog and theory_unit_matrix source_id sets differ")
    catalog_by_id = {row.source_id: row for row in bundle.source_catalog}
    for unit in bundle.theory_units:
        catalog_row = catalog_by_id.get(unit.source_id)
        if catalog_row and unit.source_span != catalog_row.source_span:
            report.errors.append(f"theory unit source span mismatch: {unit.source_id}")
    for row in bundle.theory_units:
        if row.source_id not in source_ids:
            report.errors.append(f"orphan theory unit: {row.source_id}")
        if row.disposition in {TheoryDisposition.CANDIDATE.value, TheoryDisposition.MERGED.value}:
            if not row.candidate_feature_ids:
                report.errors.append(f"{row.source_id} has no candidate feature")
            for feature_id in row.candidate_feature_ids:
                if feature_id not in feature_ids:
                    report.errors.append(f"orphan candidate {feature_id} from {row.source_id}")
        if row.disposition in {TheoryDisposition.NOT_FEATURE_WITH_REASON.value, TheoryDisposition.HOLD.value} and not row.reason:
            report.errors.append(f"{row.source_id} missing disposition reason")
    by_feature = {row.feature_id: row for row in bundle.features}
    for row in bundle.features:
        if not set(row.source_refs) <= source_ids:
            report.errors.append(f"feature {row.feature_id} has orphan source refs")
        if row.status in {FeatureStatus.TESTED.value, FeatureStatus.FROZEN.value}:
            if not row.required_facts or not row.rule_ids or not row.test_refs:
                report.errors.append(f"tested/frozen feature {row.feature_id} incomplete")
    tests_by_rule: dict[str, list[RuleTestRow]] = {}
    for row in bundle.rule_tests:
        tests_by_rule.setdefault(row.rule_id, []).append(row)
        if row.feature_id and row.feature_id not in by_feature:
            report.errors.append(f"orphan rule test feature {row.feature_id}")
        if row.feature_id in by_feature and row.rule_id not in by_feature[row.feature_id].rule_ids:
            report.errors.append(f"test rule {row.rule_id} not linked from feature {row.feature_id}")
        if row.expected_state == "not_evaluated" and row.expected_case_type == "not_evaluated":
            report.errors.append(f"fixture {row.fixture_id} has no expectation")
    for feature in bundle.features:
        if feature.status not in {FeatureStatus.TESTED.value, FeatureStatus.FROZEN.value}:
            continue
        for rule_id in feature.rule_ids:
            kinds = {row.case_kind for row in tests_by_rule.get(rule_id, []) if row.status in {RuleTestStatus.PASSING.value, RuleTestStatus.FROZEN.value}}
            if not {"positive", "negative", "ambiguous", "context"} <= kinds:
                report.errors.append(f"frozen rule {rule_id} lacks four test kinds")
            if any(row.status in {RuleTestStatus.FAILED.value, RuleTestStatus.HOLD.value} for row in tests_by_rule.get(rule_id, [])):
                report.errors.append(f"frozen rule {rule_id} has failed/hold fixture")
    for conflict in bundle.conflicts:
        if conflict.feature_a not in feature_ids or conflict.feature_b not in feature_ids:
            report.errors.append("conflict references unknown feature")
        if conflict.status == ConflictStatus.RESOLVED.value and not conflict.test_refs:
            report.errors.append("resolved conflict has no test_refs")
        if conflict.status == ConflictStatus.OPEN.value:
            report.errors.append("open conflict blocks freeze")
    coverage_keys = [(row.theory_unit_id, row.candidate_feature_id, row.rule_id, row.test_id) for row in bundle.coverage]
    if len(coverage_keys) != len(set(coverage_keys)):
        report.errors.append("duplicate feature_coverage primary key")
    for row in bundle.coverage:
        if row.theory_unit_id not in source_ids:
            report.errors.append(f"orphan coverage theory unit {row.theory_unit_id}")
        if row.candidate_feature_id and row.candidate_feature_id not in feature_ids:
            report.errors.append(f"orphan coverage feature {row.candidate_feature_id}")
        if row.rule_id and row.rule_id not in {test.rule_id for test in bundle.rule_tests}:
            report.errors.append(f"orphan coverage rule {row.rule_id}")
        if row.test_id and row.test_id not in fixture_ids:
            report.errors.append(f"orphan coverage test {row.test_id}")
        if row.status in {CoverageStatus.TESTED.value, CoverageStatus.FROZEN.value}:
            if not row.rule_id or not row.test_id:
                report.errors.append(f"tested coverage row lacks rule/test: {row.theory_unit_id}")
        if row.status == CoverageStatus.CANDIDATE_ONLY.value and (row.rule_id or row.test_id):
            report.errors.append(f"candidate-only coverage row links a rule/test: {row.theory_unit_id}")
        if row.status == CoverageStatus.GAP.value and (
            row.candidate_feature_id or row.rule_id or row.test_id
        ):
            report.errors.append(f"gap coverage row contains links: {row.theory_unit_id}")
    coverage_by_unit: dict[str, set[str | None]] = {}
    for row in bundle.coverage:
        coverage_by_unit.setdefault(row.theory_unit_id, set()).add(row.candidate_feature_id or None)
    for unit in bundle.theory_units:
        if unit.source_id not in coverage_by_unit:
            report.errors.append(f"theory unit has no coverage row: {unit.source_id}")
        for feature_id in unit.candidate_feature_ids:
            if feature_id not in coverage_by_unit.get(unit.source_id, set()):
                report.errors.append(f"candidate feature has no coverage row: {unit.source_id}/{feature_id}")
    for row in bundle.coverage:
        if row.candidate_feature_id and row.rule_id:
            feature = by_feature.get(row.candidate_feature_id)
            if feature and row.rule_id not in feature.rule_ids:
                report.errors.append(f"coverage rule does not belong to feature: {row.rule_id}")
        if row.test_id:
            feature = by_feature.get(row.candidate_feature_id)
            if feature and row.test_id not in feature.test_refs:
                report.errors.append(f"coverage test does not belong to feature: {row.test_id}")
    return report


def _validate_rule_registry(
    document: Any,
    bundle: MatrixBundle,
    root: Path,
    eligible: list[FeatureRow],
) -> ValidationReport:
    report = ValidationReport()
    if not isinstance(document, dict):
        report.errors.append("rule registry must be a mapping")
        return report
    if not isinstance(document.get("version"), str) or not document["version"].strip():
        report.errors.append("rule registry version is missing")
    raw_rules = document.get("rules")
    if not isinstance(raw_rules, list) or not raw_rules:
        report.errors.append("rule registry contains no rules")
        return report
    registry_rules = {
        row.get("rule_id"): row
        for row in raw_rules
        if isinstance(row, dict) and isinstance(row.get("rule_id"), str)
    }
    if len(registry_rules) != len(raw_rules):
        report.errors.append("rule registry has malformed or duplicate rule entries")
    expected_rule_ids = {
        rule_id
        for feature in eligible
        for rule_id in feature.rule_ids
    }
    for rule_id in sorted(expected_rule_ids):
        row = registry_rules.get(rule_id)
        if row is None:
            report.errors.append(f"eligible feature rule missing from registry: {rule_id}")
            continue
        if row.get("status") not in {"tested_native", "frozen"}:
            report.errors.append(f"eligible rule is not tested in registry: {rule_id}")
        rule_file = row.get("file")
        if not isinstance(rule_file, str) or not (root / "rules" / rule_file).is_file():
            report.errors.append(f"eligible rule file is missing: {rule_id}")
    return report


def _validate_fixture_bundle(
    fixture_rows: list[dict[str, Any]],
    expected_fixtures: dict[str, RuleTestRow],
) -> ValidationReport:
    report = ValidationReport()
    if not fixture_rows:
        report.errors.append("fixture bundle contains no fixtures")
        return report
    seen: set[str] = set()
    for row in fixture_rows:
        fixture_id = row.get("fixture_id")
        if not isinstance(fixture_id, str) or not fixture_id:
            report.errors.append("fixture bundle contains a row without fixture_id")
            continue
        if fixture_id in seen:
            report.errors.append(f"fixture bundle contains duplicate fixture_id: {fixture_id}")
        seen.add(fixture_id)
        expected = expected_fixtures.get(fixture_id)
        if expected is None:
            report.errors.append(f"fixture bundle contains orphan fixture: {fixture_id}")
            continue
        if row.get("rule_id") != expected.rule_id:
            report.errors.append(f"fixture rule_id mismatch: {fixture_id}")
        if row.get("feature_id") != expected.feature_id:
            report.errors.append(f"fixture feature_id mismatch: {fixture_id}")
        if row.get("case_kind") != expected.case_kind:
            report.errors.append(f"fixture case_kind mismatch: {fixture_id}")
        if row.get("expected_state") != expected.expected_state:
            report.errors.append(f"fixture expected_state mismatch: {fixture_id}")
        if row.get("expected_case_type") != expected.expected_case_type:
            report.errors.append(f"fixture expected_case_type mismatch: {fixture_id}")
        if not isinstance(row.get("expected_present"), bool):
            report.errors.append(f"fixture expected_present must be boolean: {fixture_id}")
        if row.get("expected_state") not in {"present", "not_present", "unknown"}:
            report.errors.append(f"fixture expected_state is invalid: {fixture_id}")
        elif row.get("expected_present") != (row["expected_state"] == "present"):
            report.errors.append(f"fixture expected_present disagrees with expected_state: {fixture_id}")
        if row.get("expected_case_type") not in {value.value for value in CaseType}:
            report.errors.append(f"fixture expected_case_type is invalid: {fixture_id}")
        if row.get("relation_presence") not in {value.value for value in RelationPresence}:
            report.errors.append(f"fixture relation_presence is invalid: {fixture_id}")
        if not isinstance(row.get("query"), str) or not row["query"].strip():
            report.errors.append(f"fixture query is missing: {fixture_id}")
        if not isinstance(row.get("facts"), list) or any(not isinstance(fact, str) for fact in row["facts"]):
            report.errors.append(f"fixture facts must be string statements: {fixture_id}")
    missing = sorted(set(expected_fixtures) - seen)
    if missing:
        report.errors.append(f"fixture bundle is missing {len(missing)} referenced fixtures")
    return report


def _validate_parity_result(
    result: dict[str, Any],
    expected_fixtures: dict[str, RuleTestRow],
    bundle: MatrixBundle,
    evidence_paths: dict[str, Path],
) -> ValidationReport:
    report = ValidationReport()
    required_true = ("native_ok", "prolog_ok", "parity_ok", "backend_parity_verified")
    for field_name in required_true:
        if result.get(field_name) is not True:
            report.errors.append(f"native/prolog parity not verified: {field_name}=false")
    if result.get("status") != "pass":
        report.errors.append("native/prolog parity report status is not pass")
    if result.get("mismatches") or result.get("blocking_errors"):
        report.errors.append("native/prolog parity report contains blocking mismatches")
    for name in ("native_result_sha256", "prolog_result_sha256", "proof_bundle_sha256"):
        value = result.get(name)
        if not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
            report.errors.append(f"native/prolog parity report has invalid {name}")

    fixture_path = evidence_paths["fixture_bundle_sha256"]
    fixture_input = (result.get("inputs") or {}).get("fixtures") or {}
    if not fixture_path.is_file() or fixture_input.get("sha256") != sha256_file(fixture_path):
        report.errors.append("native/prolog parity did not consume the fixed fixture bundle")
    if not isinstance(result.get("rules"), dict) or result["rules"].get("consistent") is not True:
        report.errors.append("native/prolog parity rule manifest is inconsistent")
    else:
        bundle_rule_ids = {rule_id for feature in bundle.features for rule_id in feature.rule_ids}
        loaded_rule_ids = set(result["rules"].get("loaded_rule_ids", []))
        if not bundle_rule_ids <= loaded_rule_ids:
            report.errors.append("native/prolog parity did not load every bundle rule")

    fixture_rows = result.get("fixtures")
    if not isinstance(fixture_rows, list):
        report.errors.append("native/prolog parity fixture results are missing")
        fixture_rows = []
    result_ids = [row.get("fixture_id") for row in fixture_rows if isinstance(row, dict)]
    if len(result_ids) != len(set(result_ids)) or set(result_ids) != set(expected_fixtures):
        report.errors.append("native/prolog parity fixture coverage is not exact")
    if result.get("fixture_count") != len(expected_fixtures):
        report.errors.append("native/prolog parity fixture_count mismatch")
    proof_rows = result.get("proof_bundle")
    if not isinstance(proof_rows, list) or len(proof_rows) != len(expected_fixtures):
        report.errors.append("native/prolog proof bundle coverage is incomplete")
        proof_rows = []
    proof_by_id = {
        row.get("fixture_id"): row
        for row in proof_rows
        if isinstance(row, dict) and isinstance(row.get("fixture_id"), str)
    }

    for row in fixture_rows:
        if not isinstance(row, dict):
            continue
        fixture_id = row.get("fixture_id")
        expected = expected_fixtures.get(fixture_id)
        if expected is None:
            continue
        if row.get("rule_id") != expected.rule_id or row.get("case_kind") != expected.case_kind:
            report.errors.append(f"native/prolog fixture metadata mismatch: {fixture_id}")
        assertion = row.get("expected") or {}
        if assertion.get("native_matches") is not True or assertion.get("prolog_matches") is not True:
            report.errors.append(f"native/prolog expected-result mismatch: {fixture_id}")
        if row.get("parity") is not True or row.get("proof_parity") is not True:
            report.errors.append(f"native/prolog result or proof mismatch: {fixture_id}")
        if row.get("native_mismatches") or row.get("prolog_mismatches") or row.get("parity_mismatches"):
            report.errors.append(f"native/prolog recorded mismatches: {fixture_id}")
        for backend in ("native", "prolog"):
            backend_result = row.get(backend) or {}
            if not (backend_result.get("check") or {}).get("valid"):
                report.errors.append(f"{backend} fixture check failed: {fixture_id}")
            if backend_result.get("execution_error_code"):
                report.errors.append(f"{backend} fixture execution failed: {fixture_id}")
        proof_hash = (row.get("proof_hashes") or {}).get("native")
        proof_row = proof_by_id.get(fixture_id) or {}
        if proof_row.get("equal") is not True:
            report.errors.append(f"proof bundle marks mismatch: {fixture_id}")
        if proof_row.get("native") != proof_hash or proof_row.get("prolog") != proof_hash:
            report.errors.append(f"proof bundle hash mismatch: {fixture_id}")

    span_cases = result.get("span_cases")
    if not isinstance(span_cases, list) or not span_cases:
        report.errors.append("native/prolog span parity has no cases")
    elif any(
        row.get("parity") is not True
        or row.get("native_expected_match") is not True
        or row.get("prolog_expected_match") is not True
        for row in span_cases
        if isinstance(row, dict)
    ):
        report.errors.append("native/prolog span parity failed")
    error_codes = result.get("error_codes")
    if not isinstance(error_codes, list) or len(error_codes) < 3 or any(
        row.get("parity") is not True for row in error_codes if isinstance(row, dict)
    ):
        report.errors.append("native/prolog error-code parity failed")
    return report


def _parity_report_digest(result: dict[str, Any] | None) -> str:
    if result is None:
        return sha256_text(canonical_json({}))
    payload = {key: value for key, value in result.items() if key != "generated_at"}
    swipl = payload.get("swipl")
    if isinstance(swipl, dict):
        payload["swipl"] = {"version": swipl.get("version")}
    return sha256_text(canonical_json(payload))


def _blind_review_manifest_digest(theory_root: Path) -> str:
    base = theory_root / "blind_codex_round3"
    files = {
        str(path.relative_to(base)): sha256_file(path)
        for path in sorted(base.rglob("*"))
        if path.is_file()
    }
    return sha256_text(canonical_json(files))


def _canonical_hash_without(record: dict[str, Any], field_name: str) -> str:
    payload = {key: value for key, value in record.items() if key != field_name}
    return sha256_text(canonical_json(payload))


def validate_round2_adjudication_evidence(
    records: list[dict[str, Any]],
    *,
    theory_root: Path,
    source_dir: Path,
    source_catalog: list[SourceCatalogRow],
) -> ValidationReport:
    report = ValidationReport()
    catalog_by_id = {row.source_id: row for row in source_catalog}
    pass1_sha = sha256_file(theory_root / "extraction" / "pass1_codex.jsonl")
    pass2_sha = sha256_file(theory_root / "extraction" / "pass2_blind.jsonl")
    historical_matrix = theory_root / "extraction" / "round2_inputs" / "theory_unit_matrix.csv"
    matrix_path = (
        historical_matrix
        if historical_matrix.is_file()
        else theory_root / "matrices" / "theory_unit_matrix.csv"
    )
    matrix_sha = sha256_file(matrix_path)
    evidence_artifact_path = theory_root / "extraction" / "blind_reextract" / "round2_evidence.json"
    diff_report_path = theory_root / "extraction" / "blind_reextract" / "diff_report.json"
    try:
        evidence_artifact = json.loads(evidence_artifact_path.read_text(encoding="utf-8"))
        diff_report = json.loads(diff_report_path.read_text(encoding="utf-8"))
    except Exception as exc:
        report.errors.append(f"round2 audit artifacts cannot be parsed: {type(exc).__name__}")
        return report
    evidence_by_source = {
        item.get("source_id"): item
        for item in evidence_artifact.get("records", [])
        if isinstance(item, dict)
    }
    diff_by_source = {
        item.get("source_id"): item
        for item in diff_report.get("records", [])
        if isinstance(item, dict)
    }
    if set(evidence_by_source) != {record.get("source_id") for record in records}:
        report.errors.append("round2 evidence artifact does not cover adjudication exactly")
    if set(diff_by_source) != {record.get("source_id") for record in records}:
        report.errors.append("round2 diff artifact does not cover adjudication exactly")
    for record in records:
        source_id = record.get("source_id")
        catalog_row = catalog_by_id.get(source_id)
        if catalog_row is not None and record.get("source_span") != catalog_row.source_span:
            report.errors.append(f"adjudication source span mismatch: {source_id}")
        if record.get("adjudication_sha256") != _canonical_hash_without(record, "adjudication_sha256"):
            report.errors.append(f"adjudication record hash mismatch: {source_id}")
        if record.get("pass1_input_sha256") != pass1_sha:
            report.errors.append(f"adjudication pass1 input drift: {source_id}")
        if record.get("pass2_input_sha256") != pass2_sha:
            report.errors.append(f"adjudication pass2 input drift: {source_id}")
        if record.get("pass1_matrix_sha256") != matrix_sha:
            report.errors.append(f"adjudication matrix input drift: {source_id}")
        evidence = record.get("round2_evidence")
        if not isinstance(evidence, dict):
            report.errors.append(f"adjudication lacks round2 evidence object: {source_id}")
            continue
        if evidence.get("round2_evidence_sha256") != _canonical_hash_without(
            evidence, "round2_evidence_sha256"
        ):
            report.errors.append(f"round2 evidence hash mismatch: {source_id}")
        if record.get("round2_evidence_sha256") != evidence.get("round2_evidence_sha256"):
            report.errors.append(f"round2 evidence reference mismatch: {source_id}")
        if evidence.get("source_id") != source_id:
            report.errors.append(f"round2 evidence source mismatch: {source_id}")
        if catalog_row is not None and evidence.get("source_span") != catalog_row.source_span:
            report.errors.append(f"round2 evidence source span differs from catalog: {source_id}")
        if evidence_by_source.get(source_id) != evidence:
            report.errors.append(f"adjudication evidence differs from round2 artifact: {source_id}")
        source_file = evidence.get("source_file")
        if not isinstance(source_file, str) or Path(source_file).is_absolute():
            report.errors.append(f"round2 evidence source file is invalid: {source_id}")
            continue
        source_root = source_dir.resolve()
        source_file_path = (source_dir / source_file).resolve()
        if not source_file_path.is_relative_to(source_root):
            report.errors.append(f"round2 evidence source file escapes source root: {source_id}")
            continue
        if catalog_row is not None and source_file != catalog_row.chapter_path.split("#", 1)[0]:
            report.errors.append(f"round2 evidence source file differs from catalog: {source_id}")
        if not source_file_path.is_file():
            report.errors.append(f"round2 evidence source file is missing: {source_id}")
            continue
        source_file_text = source_file_path.read_text(encoding="utf-8")
        source_file_sha = sha256_text(source_file_text)
        if evidence.get("source_file_sha256") != source_file_sha:
            report.errors.append(f"round2 source file hash mismatch: {source_id}")
        span_text = str(evidence.get("source_span", ""))
        match = re.fullmatch(r"(\d+):(\d+)#([0-9a-f]{64})", span_text)
        if not match:
            report.errors.append(f"round2 source span is invalid: {source_id}")
            continue
        start, end, span_hash = int(match.group(1)), int(match.group(2)), match.group(3)
        if span_hash != source_file_sha or start >= end or end > len(source_file_text):
            report.errors.append(f"round2 source span is invalid: {source_id}")
            continue
        source_excerpt = source_file_text[start:end]
        if evidence.get("source_excerpt_sha256") != sha256_text(source_excerpt):
            report.errors.append(f"round2 source excerpt hash mismatch: {source_id}")
        round3 = record.get("round3_evidence")
        if isinstance(round3, dict):
            if catalog_row is not None and round3.get("source_span") != catalog_row.source_span:
                report.errors.append(f"round3 evidence source span differs from catalog: {source_id}")
            for item in round3.get("blind_evidence", []):
                excerpt = item.get("excerpt") if isinstance(item, dict) else None
                if not isinstance(excerpt, str) or excerpt not in source_excerpt:
                    report.errors.append(f"round3 blind evidence is not in source: {source_id}")
            actual_blind_files = {
                path.name: sha256_file(path)
                for path in sorted((theory_root / "blind_codex_round3/outputs").glob("agent_*.jsonl"))
            }
            if (round3.get("input_hashes") or {}).get("blind_files") != actual_blind_files:
                report.errors.append(f"round3 blind review artifact drift: {source_id}")
        if record.get("status") == "resolved":
            if record.get("agreement") is not True:
                report.errors.append(f"resolved adjudication lacks agreement: {source_id}")
            for side_name in ("pass1_evidence", "pass2_evidence"):
                side = evidence.get(side_name)
                refs = side.get("evidence_refs") if isinstance(side, dict) else None
                if not isinstance(refs, list) or not refs:
                    report.errors.append(f"resolved adjudication lacks {side_name}: {source_id}")
                    continue
                for item in refs:
                    excerpt = item.get("excerpt") if isinstance(item, dict) else None
                    if not isinstance(excerpt, str) or not excerpt:
                        report.errors.append(f"resolved adjudication has empty evidence: {source_id}")
                    elif item.get("excerpt_sha256") != sha256_text(excerpt):
                        report.errors.append(f"adjudication evidence hash mismatch: {source_id}")
                    elif item.get("source_file") != source_file or item.get("source_file_sha256") != source_file_sha:
                        report.errors.append(f"adjudication evidence source binding mismatch: {source_id}")
                    else:
                        excerpt_span = str(item.get("excerpt_span", ""))
                        excerpt_match = re.fullmatch(r"(\d+):(\d+)", excerpt_span)
                        if not excerpt_match:
                            report.errors.append(f"adjudication excerpt span is invalid: {source_id}")
                        else:
                            excerpt_start = int(excerpt_match.group(1))
                            excerpt_end = int(excerpt_match.group(2))
                            if (
                                excerpt_start >= excerpt_end
                                or excerpt_start < start
                                or excerpt_end > end
                                or excerpt_end > len(source_file_text)
                                or source_file_text[excerpt_start:excerpt_end].strip() != excerpt.strip()
                            ):
                                report.errors.append(f"adjudication excerpt is not bound to source text: {source_id}")
            normalization = evidence.get("normalization")
            if not isinstance(normalization, dict) or not normalization.get("basis"):
                report.errors.append(f"resolved adjudication lacks normalization basis: {source_id}")
        elif record.get("status") == "hold" and record.get("agreement") is not False:
            report.errors.append(f"held adjudication has agreement=true: {source_id}")
    return report


def _execute_parity(
    *,
    root: Path,
    bundle: MatrixBundle,
    fixtures: Path,
) -> dict[str, Any]:
    from .parity import run_backend_parity

    return run_backend_parity(root=root, bundle=bundle, fixtures=fixtures)


def build_freeze_report(
    bundle: MatrixBundle,
    *,
    freeze_report_id: str,
    root: Path,
    theory_version: str = DEFAULT_THEORY_VERSION,
    matrix_bundle_version: str = DEFAULT_MATRIX_BUNDLE_VERSION,
    primary_agent_run_id: str = "codex-primary",
    independent_reviewer_run_id: str = "codex-reviewer",
    independent_reviewer_context_id: str = "codex-reviewer-context",
    source_dir: Path | None = None,
    adjudication_records: list[dict] | None = None,
    rule_registry_path: Path | None = None,
) -> FreezeReport:
    """Run every deterministic freeze gate and build the only freeze receipt.

    Native/Prolog results are produced inside the gate.  Callers cannot supply
    booleans, result files, proof files, or hashes that merely claim execution.
    Unit tests replace the module-private ``_execute_parity`` function.  The
    public function has no parameter through which a caller can claim parity.
    """
    theory_root = root / "data" / "theory"
    source_dir = source_dir or (theory_root / "PoL")
    rule_registry_path = (
        rule_registry_path or root / DEFAULT_RULE_REGISTRY
    ).resolve()
    evidence_paths = {
        "rule_registry_sha256": rule_registry_path,
        "fixture_bundle_sha256": root / "fixtures" / "theory" / "rule_cases.jsonl",
        "pass1_output_sha256": theory_root / "extraction" / "pass1_codex.jsonl",
        "pass2_output_sha256": theory_root / "extraction" / "pass2_blind.jsonl",
        "adjudication_sha256": theory_root / "extraction" / "adjudication.jsonl",
        "round2_evidence_sha256": theory_root / "extraction" / "blind_reextract" / "round2_evidence.json",
        "diff_report_sha256": theory_root / "extraction" / "blind_reextract" / "diff_report.json",
        "round2_adjudication_sha256": theory_root / "extraction" / "adjudication_round2.jsonl",
        "round3_diff_report_sha256": theory_root / "extraction" / "blind_codex_round3" / "diff_report.json",
    }
    source_catalog_file = theory_root / "source_catalog.csv"
    report = validate_bundle(bundle, source_dir)
    eligible = [row for row in bundle.features if row.status in {FeatureStatus.TESTED.value, FeatureStatus.FROZEN.value}]
    if not eligible:
        report.errors.append("no tested or frozen feature is eligible for freeze")

    for name, path in evidence_paths.items():
        if not path.is_file():
            report.errors.append(f"missing fixed evidence file for {name}: {path}")
        elif path.stat().st_size == 0:
            report.errors.append(f"empty fixed evidence file for {name}: {path}")
    if not source_catalog_file.is_file():
        report.errors.append(f"source catalog file missing: {source_catalog_file}")

    expected_fixtures = {row.fixture_id: row for row in bundle.rule_tests}
    fixture_rows: list[dict[str, Any]] = []
    registry_document: Any = None
    if evidence_paths["rule_registry_sha256"].is_file():
        try:
            registry_document = yaml.safe_load(
                evidence_paths["rule_registry_sha256"].read_text(encoding="utf-8")
            )
        except Exception as exc:
            report.errors.append(f"rule registry cannot be parsed: {exc}")
    if evidence_paths["fixture_bundle_sha256"].is_file():
        try:
            fixture_rows = read_jsonl(evidence_paths["fixture_bundle_sha256"])
        except Exception as exc:
            report.errors.append(f"fixture bundle cannot be parsed: {exc}")

    report.errors.extend(
        _validate_rule_registry(registry_document, bundle, root, eligible).errors
    )
    report.errors.extend(
        _validate_fixture_bundle(fixture_rows, expected_fixtures).errors
    )

    parity_result: dict[str, Any] | None = None
    try:
        parity_result = _execute_parity(
            root=root,
            bundle=bundle,
            fixtures=evidence_paths["fixture_bundle_sha256"],
        )
    except Exception as exc:
        report.errors.append(f"native/prolog parity execution failed: {type(exc).__name__}")
    if parity_result is not None:
        report.errors.extend(
            _validate_parity_result(parity_result, expected_fixtures, bundle, evidence_paths).errors
        )

    result_hashes = {
        "native_result_sha256": (parity_result or {}).get("native_result_sha256"),
        "prolog_result_sha256": (parity_result or {}).get("prolog_result_sha256"),
        "proof_bundle_sha256": (parity_result or {}).get("proof_bundle_sha256"),
    }
    manifest_hash = _blind_review_manifest_digest(theory_root)
    required_hashes = {
        name: (sha256_file(path) if path.is_file() and path.stat().st_size else None)
        for name, path in evidence_paths.items()
    }
    required_hashes.update(result_hashes)
    required_hashes["blind_review_manifest_sha256"] = manifest_hash
    for name, value in required_hashes.items():
        if not value:
            report.errors.append(f"missing {name}")
        elif not isinstance(value, str) or not _SHA256_RE.fullmatch(value):
            report.errors.append(f"{name} is not a lowercase SHA-256 digest")

    pass1_rows = read_jsonl(evidence_paths["pass1_output_sha256"]) if evidence_paths["pass1_output_sha256"].is_file() else []
    pass2_rows = read_jsonl(evidence_paths["pass2_output_sha256"]) if evidence_paths["pass2_output_sha256"].is_file() else []
    measured_adjudication = read_jsonl(evidence_paths["adjudication_sha256"]) if evidence_paths["adjudication_sha256"].is_file() else []
    extraction_report = validate_extraction_records(
        {row.source_id for row in bundle.source_catalog},
        pass2_rows,
        measured_adjudication,
        pass1_rows,
        bundle.source_catalog,
        bundle.theory_units,
    )
    report.errors.extend(extraction_report.errors)
    evidence_report = validate_round2_adjudication_evidence(
        measured_adjudication,
        theory_root=theory_root,
        source_dir=source_dir or (theory_root / "PoL"),
        source_catalog=bundle.source_catalog,
    )
    report.errors.extend(evidence_report.errors)
    report.errors.extend(
        validate_round3_recomputation(
            measured_adjudication,
            theory_root=theory_root,
            source_catalog=bundle.source_catalog,
        )
    )
    if adjudication_records is None:
        adjudication_records = measured_adjudication
    else:
        if adjudication_records != measured_adjudication:
            report.errors.append("supplied adjudication differs from fixed evidence file")
    adjudication_ids = {record.get("source_id") for record in adjudication_records}
    if adjudication_ids != {row.source_id for row in bundle.source_catalog}:
        report.errors.append("adjudication does not cover source_catalog exactly")
    unresolved = [record.get("source_id") for record in adjudication_records if record.get("status") != "resolved"]
    if unresolved:
        report.errors.append(f"unresolved adjudication holds: {len(unresolved)}")
    if any(record.get("status") == "resolved" and record.get("agreement") is not True for record in adjudication_records):
        report.errors.append("resolved adjudication record lacks agreement=true")
    for error in validate_round2_adjudication_records(adjudication_records):
        if error not in report.errors:
            report.errors.append(error)

    state = "pass" if report.ok else ("hold" if unresolved and len(report.errors) == 1 else "fail")
    reasons = [{"code": "E_FREEZE_GATE", "scope_id": "bundle", "message": message} for message in report.errors]
    frozen_feature_ids = [row.feature_id for row in eligible if report.ok]
    frozen_rule_ids = sorted({
        rule_id
        for row in bundle.features
        if row.feature_id in frozen_feature_ids
        for rule_id in row.rule_ids
    })
    return FreezeReport(
        freeze_report_id=freeze_report_id,
        theory_version=theory_version,
        matrix_bundle_version=matrix_bundle_version,
        source_catalog_sha256=(
            sha256_file(source_catalog_file)
            if source_catalog_file is not None
            else sha256_text(canonical_json([row.model_dump(mode="json") for row in bundle.source_catalog]))
        ),
        matrix_bundle_sha256=sha256_text(canonical_json([row.model_dump(mode="json") for row in bundle.theory_units + bundle.features + bundle.rule_tests + bundle.conflicts + bundle.coverage])),
        rule_registry_sha256=required_hashes["rule_registry_sha256"] or "0" * 64,
        fixture_bundle_sha256=required_hashes["fixture_bundle_sha256"] or "0" * 64,
        native_result_sha256=required_hashes["native_result_sha256"] or "0" * 64,
        prolog_result_sha256=required_hashes["prolog_result_sha256"] or "0" * 64,
        proof_bundle_sha256=required_hashes["proof_bundle_sha256"] or "0" * 64,
        pass1_output_sha256=required_hashes["pass1_output_sha256"] or "0" * 64,
        pass2_output_sha256=required_hashes["pass2_output_sha256"] or "0" * 64,
        adjudication_sha256=required_hashes["adjudication_sha256"] or "0" * 64,
        round2_adjudication_sha256=required_hashes["round2_adjudication_sha256"] or "0" * 64,
        round3_diff_report_sha256=required_hashes["round3_diff_report_sha256"] or "0" * 64,
        blind_review_manifest_sha256=manifest_hash,
        round2_evidence_sha256=required_hashes["round2_evidence_sha256"] or "0" * 64,
        diff_report_sha256=required_hashes["diff_report_sha256"] or "0" * 64,
        parity_report_sha256=_parity_report_digest(parity_result),
        gate_state=state,
        blocking_reasons=reasons,
        frozen_feature_ids=frozen_feature_ids,
        frozen_rule_ids=frozen_rule_ids,
        primary_agent_run_id=primary_agent_run_id,
        independent_reviewer_run_id=independent_reviewer_run_id,
        independent_reviewer_context_id=independent_reviewer_context_id,
    )


def apply_freeze(
    bundle: MatrixBundle,
    report: FreezeReport,
    *,
    root: Path,
    rule_registry_path: Path | None = None,
) -> Path:
    """Apply a passing freeze receipt and materialize frozen matrices."""
    if report.gate_state != "pass":
        raise FreezeError("cannot apply a freeze report whose gate_state is not pass")
    frozen_feature_ids = set(report.frozen_feature_ids)
    frozen_rule_ids = set(report.frozen_rule_ids)
    if not frozen_feature_ids or not frozen_rule_ids:
        raise FreezeError("passing freeze report contains no frozen features or rules")

    for feature in bundle.features:
        if feature.feature_id in frozen_feature_ids:
            feature.status = FeatureStatus.FROZEN.value
    for test in bundle.rule_tests:
        if test.rule_id in frozen_rule_ids:
            test.status = RuleTestStatus.FROZEN.value

    theory_root = root / "data" / "theory"
    write_csv(theory_root / "matrices" / "feature_matrix.csv", FEATURE_FIELDS, bundle.features)
    write_csv(theory_root / "matrices" / "rule_test_matrix.csv", RULE_TEST_FIELDS, bundle.rule_tests)

    registry_path = (
        rule_registry_path or root / DEFAULT_RULE_REGISTRY
    ).resolve()
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    for row in registry.get("rules", []):
        if isinstance(row, dict) and row.get("rule_id") in frozen_rule_ids:
            row["status"] = "frozen"
    registry_path.write_text(
        yaml.safe_dump(registry, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )

    artifact_root = root / "artifacts" / "theory" / report.theory_version
    frozen_matrix_root = artifact_root / "frozen_matrices"
    frozen_matrix_root.mkdir(parents=True, exist_ok=True)
    write_csv(frozen_matrix_root / "source_catalog.csv", SOURCE_FIELDS, bundle.source_catalog)
    write_csv(frozen_matrix_root / "theory_unit_matrix.csv", THEORY_FIELDS, bundle.theory_units)
    write_csv(frozen_matrix_root / "feature_matrix.csv", FEATURE_FIELDS, bundle.features)
    write_csv(frozen_matrix_root / "rule_test_matrix.csv", RULE_TEST_FIELDS, bundle.rule_tests)
    write_csv(frozen_matrix_root / "feature_conflict_matrix.csv", CONFLICT_FIELDS, bundle.conflicts)
    write_csv(frozen_matrix_root / "feature_coverage.csv", COVERAGE_FIELDS, bundle.coverage)
    source_snapshot = theory_root / "source_snapshot.json"
    if source_snapshot.is_file():
        (artifact_root / "source_snapshot.json").write_bytes(source_snapshot.read_bytes())
    blind_root = artifact_root / "blind_reextract"
    blind_root.mkdir(parents=True, exist_ok=True)
    for path in (
        theory_root / "extraction" / "pass1_codex.jsonl",
        theory_root / "extraction" / "pass2_blind.jsonl",
        theory_root / "extraction" / "adjudication.jsonl",
        theory_root / "extraction" / "blind_reextract" / "round2_evidence.json",
        theory_root / "extraction" / "blind_reextract" / "diff_report.json",
    ):
        if path.is_file():
            shutil.copy2(path, blind_root / path.name)
    rules_snapshot = artifact_root / "rules"
    rules_snapshot.mkdir(parents=True, exist_ok=True)
    for path in sorted(registry_path.parent.glob("*.euclid")):
        shutil.copy2(path, rules_snapshot / path.name)
    shutil.copy2(registry_path, rules_snapshot / registry_path.name)
    return artifact_root
