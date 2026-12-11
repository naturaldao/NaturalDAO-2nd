"""Versioned Round 7 per-feature pruning finalizer.

Round 7 promotes only the sealed semantic-audit accepted feature subsets.
No reviewer answer or semantic-audit decision is generated here.
"""

from __future__ import annotations

import copy
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .round4_context import json_bytes, jsonl_bytes, read_json, read_jsonl, sha256_bytes, sha256_file, sha256_text, sha_without
from .round7_context import (
    EXPECTED_CANDIDATE_FEATURE_IDS,
    EXPECTED_CONSENSUS_COUNTS,
    EXPECTED_PROPOSAL_COUNTS,
    EXPECTED_SOURCE_IDS,
    FROZEN_INPUT_HASHES as ROUND7_CONTEXT_INPUT_HASHES,
    FROZEN_INTERNAL_HASHES as ROUND7_CONTEXT_INTERNAL_HASHES,
    FROZEN_ROUND7_AGGREGATION_OUTPUT_HASHES,
    FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES,
    FROZEN_ROUND7_REVIEW_HASHES,
    FROZEN_RULE_INPUT_HASHES,
    REVIEWER_SLOTS,
    validate_round7_aggregation_artifacts,
)


ROUND7_FINALIZE_VERSION = "pol2-round7-per-feature-finalize-v1"
ROUND7_EVIDENCE_SCHEMA = "pol2-round7-evidence-v1"
ROUND7_DIFF_SCHEMA = "pol2-round7-diff-report-v1"

EXPECTED_COVERAGE = 428
EXPECTED_BASELINE_RESOLVED = 355
EXPECTED_BASELINE_HOLD = 73
EXPECTED_PROMOTED = 2
EXPECTED_FINAL_RESOLVED = 357
EXPECTED_FINAL_HOLD = 71
EXPECTED_ACCEPTED_FEATURES = 5
EXPECTED_PRUNED_FEATURE_COUNT = 2
EXPECTED_SUSPECT = 2
EXPECTED_ACCEPT = 0
EXPECTED_REJECT = 0
EXPECTED_ACCEPTED_FEATURE_IDS = {
    "TU-776249-32ab42-0023": (
        "FEAT-RESPECT",
        "FEAT-HONESTY",
        "FEAT-CARE-EXPRESSION",
    ),
    "TU-776249-32ab42-0035": (
        "FEAT-RESPECT",
        "FEAT-CARE-EXPRESSION",
    ),
}

DEFAULT_ROUND6_ADJUDICATION = Path("data/theory/extraction/adjudication_round6.jsonl")
DEFAULT_ROUND7_CONTEXT = Path("artifacts/theory/round7_context")
DEFAULT_SEMANTIC_AUDIT = Path("data/theory/extraction/round7/semantic_audit.json")
DEFAULT_SEMANTIC_REPORT = Path("reports/round7_semantic_audit.md")
DEFAULT_OUTPUT_ADJUDICATION = Path("data/theory/extraction/adjudication_round7.jsonl")
DEFAULT_OUTPUT_EVIDENCE = Path("data/theory/extraction/round7/round7_evidence.json")
DEFAULT_OUTPUT_DIFF = Path("data/theory/extraction/round7/diff_report.json")

FROZEN_INPUT_HASHES = {
    "round6_adjudication": (
        "data/theory/extraction/adjudication_round6.jsonl",
        "875431632e872101e0b2140f9975a4acecfbb312cdd4dbe04026c4b2acbcaf9f",
    ),
    "round7_context_manifest": (
        "artifacts/theory/round7_context/manifest.json",
        FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES["manifest.json"],
    ),
    "round7_context_packages": (
        "artifacts/theory/round7_context/context_packages.jsonl",
        FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES["context_packages.jsonl"],
    ),
    "round7_input_a": (
        "artifacts/theory/round7_context/inputs_agent_a.jsonl",
        FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES["inputs_agent_a.jsonl"],
    ),
    "round7_input_b": (
        "artifacts/theory/round7_context/inputs_agent_b.jsonl",
        FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES["inputs_agent_b.jsonl"],
    ),
    "round7_input_c": (
        "artifacts/theory/round7_context/inputs_agent_c.jsonl",
        FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES["inputs_agent_c.jsonl"],
    ),
    "round7_review_contract": (
        "artifacts/theory/round7_context/review_contract.json",
        FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES["review_contract.json"],
    ),
    "round7_review_schema": (
        "artifacts/theory/round7_context/review_output.schema.json",
        FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES["review_output.schema.json"],
    ),
    "round7_review_prompt": (
        "artifacts/theory/round7_context/review_prompt.md",
        FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES["review_prompt.md"],
    ),
    "round7_review_a": (
        "artifacts/theory/round7_context/reviews/reviews_agent_a.jsonl",
        FROZEN_ROUND7_REVIEW_HASHES["a"],
    ),
    "round7_review_b": (
        "artifacts/theory/round7_context/reviews/reviews_agent_b.jsonl",
        FROZEN_ROUND7_REVIEW_HASHES["b"],
    ),
    "round7_review_c": (
        "artifacts/theory/round7_context/reviews/reviews_agent_c.jsonl",
        FROZEN_ROUND7_REVIEW_HASHES["c"],
    ),
    "round7_feature_matrix": (
        "artifacts/theory/round7_context/round7_feature_matrix.jsonl",
        FROZEN_ROUND7_AGGREGATION_OUTPUT_HASHES["round7_feature_matrix.jsonl"],
    ),
    "round7_source_proposals": (
        "artifacts/theory/round7_context/round7_source_proposals.jsonl",
        FROZEN_ROUND7_AGGREGATION_OUTPUT_HASHES["round7_source_proposals.jsonl"],
    ),
    "round7_review_validation": (
        "artifacts/theory/round7_context/round7_review_validation.json",
        FROZEN_ROUND7_AGGREGATION_OUTPUT_HASHES["round7_review_validation.json"],
    ),
    "round7_semantic_audit": (
        "data/theory/extraction/round7/semantic_audit.json",
        "901e161d9583323489dcbe9760da2d0687a583760153b6d8076026f79cb3ebab",
    ),
    "round7_semantic_report": (
        "reports/round7_semantic_audit.md",
        "3c4467b76fc8d0eb84b435d073af299a2191b25d8c1defea874bc24a0884404f",
    ),
    "round7_semantic_test": (
        "tests/test_round7_semantic_audit.py",
        "609ef458da88cdb5b0087111065f6c4037cad093fb937a4f8ac39cc6839536a4",
    ),
    "rule_vocabulary": next((path, digest) for path, digest in FROZEN_RULE_INPUT_HASHES.items() if path.endswith("vocabulary.euclid")),
    "rule_semantic": next((path, digest) for path, digest in FROZEN_RULE_INPUT_HASHES.items() if path.endswith("semantic_rules.euclid")),
    "rule_pol2": next((path, digest) for path, digest in FROZEN_RULE_INPUT_HASHES.items() if path.endswith("pol2_rules.euclid")),
    "rule_registry": next((path, digest) for path, digest in FROZEN_RULE_INPUT_HASHES.items() if path.endswith("rule_registry.yaml")),
}

FROZEN_INTERNAL_HASHES = {
    "round7_context_manifest": "81780adc91130a2fc33b3d0752a5838f96ed06d7d9d08ec82c1dc9ffaa9da20b",
    "round7_review_validation": "18ac5def89eb0a8ee4e46b4645f9245b1deeac4008b6d5f2046cd0b444863f08",
    "round7_semantic_decision_ledger": "4eadc8af764502c26c2789fdbef64bf60ed3fc87d2eb94578fb6551a8c7928f0",
    "round7_semantic_review_bundle": "1381b11373c233fd12376b7e31ddd985de176ed4dc477bcc25bf69077a25d263",
}

FROZEN_OUTPUT_HASHES = {
    "adjudication_round7.jsonl": "63b111cc1af50a8df2f01d56434ab6c86b4a516044b930ac69875bec3a9b832b",
    "round7_evidence.json": "f7bd161e920a830bbfb8049ef88ac7d6ae7260eeac45765b0f2bba6ba1f8cc70",
    "diff_report.json": "671b93a51cbb750b6323ead2f85443353613d2b2e33f1c53f1de4d2b90747918",
}

SEMANTIC_DECISION_FIELDS = {
    "accepted_feature_ids",
    "accepted_feature_subset_consumable",
    "accepted_feature_unresolved_risk_codes",
    "audit_report_path",
    "audit_report_sha256",
    "feature_audit",
    "finalizer_action",
    "finalizer_consumable",
    "not_supported_feature_ids",
    "package_sha256",
    "proposal_sha256",
    "proposed_feature_ids",
    "rationale",
    "rejected_feature_ids",
    "review_records",
    "risk_codes",
    "source_id",
    "suspect_feature_ids",
    "target_role",
    "target_sha256",
    "target_span",
    "verdict",
}
FEATURE_AUDIT_FIELDS = {
    "audit_verdict",
    "evidence",
    "feature_id",
    "missing_required_facts",
    "proposal_verdict",
    "rationale",
    "required_facts",
    "risk_codes",
}


class Round7FinalizeError(ValueError):
    """Raised when Round 7 finalization violates a frozen input or invariant."""


@dataclass(frozen=True)
class Round7FinalizeBundle:
    adjudication: list[dict[str, Any]]
    evidence: dict[str, Any]
    diff_report: dict[str, Any]
    files: dict[str, bytes]
    summary: dict[str, Any]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise Round7FinalizeError(message)


def _exact_keys(value: dict[str, Any], fields: set[str], label: str) -> None:
    actual = set(value)
    _require(actual == fields, f"{label} fields mismatch: missing={sorted(fields - actual)} extra={sorted(actual - fields)}")


def _relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())


def _index(rows: Iterable[dict[str, Any]], label: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        source_id = row.get("source_id")
        _require(isinstance(source_id, str) and source_id, f"{label} row lacks source_id")
        _require(source_id not in result, f"duplicate {label} source_id: {source_id}")
        result[source_id] = row
    return result


def _verify_inputs(root: Path) -> None:
    for label, (relative_path, expected) in FROZEN_INPUT_HASHES.items():
        path = root / relative_path
        _require(path.is_file(), f"missing frozen Round7 finalizer input: {label}")
        actual = sha256_file(path)
        _require(actual == expected, f"frozen Round7 finalizer input hash mismatch: {label} expected={expected} actual={actual}")
    context_manifest = read_json(root / FROZEN_INPUT_HASHES["round7_context_manifest"][0])
    _require(sha_without(context_manifest, "manifest_sha256") == FROZEN_INTERNAL_HASHES["round7_context_manifest"], "Round7 context manifest internal hash mismatch")
    validation = read_json(root / FROZEN_INPUT_HASHES["round7_review_validation"][0])
    _require(validation["ledger_sha256"] == FROZEN_INTERNAL_HASHES["round7_review_validation"], "Round7 review validation ledger pin mismatch")


def _parse_report(root: Path, report_path: Path, decisions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    text = report_path.read_text(encoding="utf-8")
    headings = list(re.finditer(r"(?m)^##\s+(\d+)\.\s+(\S+)\s*$", text))
    _require(len(headings) == EXPECTED_SUSPECT, "Round7 semantic report section count mismatch")
    sections: dict[str, dict[str, Any]] = {}
    for index, (heading, decision) in enumerate(zip(headings, decisions)):
        ordinal = int(heading.group(1))
        source_id = heading.group(2)
        _require(ordinal == index + 1 and source_id == decision["source_id"], f"Round7 report order mismatch: {source_id}")
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        tail = re.search(r"(?m)^##\s+", text[heading.end():end])
        if tail is not None:
            end = heading.end() + tail.start()
        excerpt = text[heading.start():end]
        _require(f"- target_role: {decision['target_role']}" in excerpt, f"Round7 report role mismatch: {source_id}")
        _require(f"- target_span: {decision['target_span']}" in excerpt, f"Round7 report span mismatch: {source_id}")
        _require(decision["audit_report_sha256"] == FROZEN_INPUT_HASHES["round7_semantic_report"][1], f"Round7 report file pin mismatch: {source_id}")
        sections[source_id] = {
            "path": _relative(report_path, root),
            "sha256": FROZEN_INPUT_HASHES["round7_semantic_report"][1],
            "ordinal": ordinal,
            "start_char": heading.start(),
            "end_char": end,
            "excerpt": excerpt,
            "excerpt_sha256": sha256_text(excerpt),
        }
    return sections


def _load_semantic_audit(
    root: Path,
    audit_path: Path,
    report_path: Path,
    proposals: dict[str, dict[str, Any]],
    packages: dict[str, dict[str, Any]],
    matrix: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    audit = read_json(audit_path)
    _require(audit.get("schema") == "pol2-round7-semantic-audit-v1", "Round7 semantic audit schema mismatch")
    _require(audit.get("sealed") is True and audit.get("binding_status") == "sealed", "Round7 semantic audit is not sealed")
    _require(audit.get("finalizer_active") is True, "Round7 semantic finalizer inactive")
    _require(audit.get("eligible_source_id_count") == 2, "Round7 semantic eligible count mismatch")
    _require(audit.get("eligible_source_ids") == list(EXPECTED_CANDIDATE_FEATURE_IDS), "Round7 semantic eligible IDs mismatch")
    _require(audit.get("audit_counts") == {"ACCEPT": 0, "SUSPECT": 2, "REJECT": 0, "blocked": 2, "prune_and_promote": 2}, "Round7 audit counts mismatch")
    _require(audit.get("candidate_counts") == {"ACCEPT": 0, "SUSPECT": 2, "REJECT": 0}, "Round7 candidate counts mismatch")
    _require(audit.get("target_role_counts") == {"body": 1, "title": 1}, "Round7 audit target role counts mismatch")
    _require(audit.get("promotable_feature_sets") == {source_id: list(ids) for source_id, ids in EXPECTED_ACCEPTED_FEATURE_IDS.items()}, "Round7 promotable feature sets mismatch")
    _require(audit.get("promotable_feature_count") == EXPECTED_ACCEPTED_FEATURES, "Round7 promotable feature count mismatch")
    _require(audit.get("decision_ledger_sha256") == FROZEN_INTERNAL_HASHES["round7_semantic_decision_ledger"], "Round7 semantic decision ledger pin mismatch")
    review_bundle = audit.get("review_bundle") or {}
    _require(review_bundle.get("ledger_sha256") == FROZEN_INTERNAL_HASHES["round7_semantic_review_bundle"], "Round7 semantic review bundle pin mismatch")
    _require(sha_without(review_bundle, "ledger_sha256") == FROZEN_INTERNAL_HASHES["round7_semantic_review_bundle"], "Round7 semantic review bundle self-hash mismatch")
    expected_review_bundle = {
        "source_proposals": {"path": FROZEN_INPUT_HASHES["round7_source_proposals"][0], "sha256": FROZEN_INPUT_HASHES["round7_source_proposals"][1]},
        "feature_matrix": {"path": FROZEN_INPUT_HASHES["round7_feature_matrix"][0], "sha256": FROZEN_INPUT_HASHES["round7_feature_matrix"][1]},
        "review_validation": {
            "path": FROZEN_INPUT_HASHES["round7_review_validation"][0],
            "sha256": FROZEN_INPUT_HASHES["round7_review_validation"][1],
            "internal_ledger_sha256": FROZEN_INTERNAL_HASHES["round7_review_validation"],
        },
        "context_packages": {"path": FROZEN_INPUT_HASHES["round7_context_packages"][0], "sha256": FROZEN_INPUT_HASHES["round7_context_packages"][1]},
        "review_contract": {"path": FROZEN_INPUT_HASHES["round7_review_contract"][0], "sha256": FROZEN_INPUT_HASHES["round7_review_contract"][1]},
        "review_output_schema": {"path": FROZEN_INPUT_HASHES["round7_review_schema"][0], "sha256": FROZEN_INPUT_HASHES["round7_review_schema"][1]},
        "review_prompt": {"path": FROZEN_INPUT_HASHES["round7_review_prompt"][0], "sha256": FROZEN_INPUT_HASHES["round7_review_prompt"][1]},
    }
    for field, expected in expected_review_bundle.items():
        _require(review_bundle.get(field) == expected, f"Round7 review bundle binding mismatch: {field}")
    _require(review_bundle.get("review_files") == {
        slot: {"path": FROZEN_INPUT_HASHES[f"round7_review_{slot}"][0], "sha256": FROZEN_INPUT_HASHES[f"round7_review_{slot}"][1]}
        for slot in REVIEWER_SLOTS
    }, "Round7 review file binding mismatch")
    decisions = audit.get("decisions") or []
    _require(len(decisions) == 2, "Round7 semantic decision count mismatch")
    _require([row.get("source_id") for row in decisions] == list(EXPECTED_CANDIDATE_FEATURE_IDS), "Round7 semantic decision order mismatch")
    report_sections = _parse_report(root, report_path, decisions)
    by_source: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        _exact_keys(decision, SEMANTIC_DECISION_FIELDS, "Round7 semantic decision")
        source_id = decision["source_id"]
        proposal = proposals[source_id]
        package = packages[source_id]
        matrix_row = matrix[source_id]
        _require(decision["verdict"] == "SUSPECT", f"Round7 source verdict mismatch: {source_id}")
        _require(decision["finalizer_action"] == "prune_and_promote", f"Round7 action mismatch: {source_id}")
        _require(decision["accepted_feature_subset_consumable"] is True, f"Round7 accepted subset not consumable: {source_id}")
        _require(decision["accepted_feature_unresolved_risk_codes"] == [], f"Round7 accepted subset has blocking risk: {source_id}")
        _require(decision["finalizer_consumable"] is False, f"Round7 whole-source consumability mismatch: {source_id}")
        _require(decision["proposed_feature_ids"] == proposal["candidate_feature_ids"], f"Round7 proposed feature mismatch: {source_id}")
        _require(decision["proposed_feature_ids"] == list(EXPECTED_CANDIDATE_FEATURE_IDS[source_id]), f"Round7 full candidate feature set mismatch: {source_id}")
        _require(decision["accepted_feature_ids"] == list(EXPECTED_ACCEPTED_FEATURE_IDS[source_id]), f"Round7 accepted subset mismatch: {source_id}")
        _require(decision["suspect_feature_ids"] == ["FEAT-PUBLIC-MUTUALITY"], f"Round7 suspect feature mismatch: {source_id}")
        _require(decision["package_sha256"] == package["package_sha256"], f"Round7 package hash mismatch: {source_id}")
        _require(decision["target_role"] == package["target_role"], f"Round7 target role mismatch: {source_id}")
        _require(decision["target_span"] == package["target"]["span"], f"Round7 target span mismatch: {source_id}")
        _require(decision["target_sha256"] == package["target"]["sha256"], f"Round7 target hash mismatch: {source_id}")
        _require(decision["proposal_sha256"] == proposal["proposal_sha256"], f"Round7 proposal hash mismatch: {source_id}")
        _require(decision["audit_report_path"] == _relative(report_path, root), f"Round7 report path mismatch: {source_id}")
        _require(decision["audit_report_sha256"] == FROZEN_INPUT_HASHES["round7_semantic_report"][1], f"Round7 report hash mismatch: {source_id}")
        _require(len(decision["feature_audit"]) == len(FEATURE_ORDER), f"Round7 feature audit count mismatch: {source_id}")
        for audit_feature in decision["feature_audit"]:
            _exact_keys(audit_feature, FEATURE_AUDIT_FIELDS, f"Round7 feature audit {source_id}")
        review_records = decision["review_records"]
        _require(set(review_records) == set(REVIEWER_SLOTS), f"Round7 review record slots mismatch: {source_id}")
        for slot in REVIEWER_SLOTS:
            review_row = review_bundle["records"][source_id][slot]
            _require(review_records[slot] == review_row, f"Round7 review record mismatch: {source_id}/{slot}")
            _require(review_records[slot]["package"] == package["package_sha256"], f"Round7 review package mismatch: {source_id}/{slot}")
        _require(matrix_row["matrix_row_sha256"] == proposal["feature_matrix_row_sha256"], f"Round7 proposal/matrix mismatch: {source_id}")
        by_source[source_id] = {**decision, "report_section": report_sections[source_id]}
    _require(set(by_source) == set(EXPECTED_CANDIDATE_FEATURE_IDS), "Round7 semantic coverage mismatch")
    return audit, by_source, report_sections


FEATURE_ORDER = (
    "FEAT-PUBLIC-MUTUALITY",
    "FEAT-PRIVATE-EXCLUSION",
    "FEAT-RESPECT",
    "FEAT-HONESTY",
    "FEAT-CARE-EXPRESSION",
    "FEAT-COERCIVE-CONTROL",
    "FEAT-AUTONOMY-RESTRICTION",
)


def _file_binding(root: Path, path: Path, count: int | None = None) -> dict[str, Any]:
    value = {"path": _relative(path, root), "sha256": sha256_file(path)}
    if count is not None:
        value["count"] = count
    return value


def _input_hashes(root: Path) -> dict[str, Any]:
    counts = {
        "round6_adjudication": EXPECTED_COVERAGE,
        "round7_context_packages": len(EXPECTED_SOURCE_IDS),
        "round7_input_a": len(EXPECTED_SOURCE_IDS),
        "round7_input_b": len(EXPECTED_SOURCE_IDS),
        "round7_input_c": len(EXPECTED_SOURCE_IDS),
        "round7_feature_matrix": len(EXPECTED_SOURCE_IDS),
        "round7_source_proposals": len(EXPECTED_SOURCE_IDS),
        "round7_review_a": len(EXPECTED_SOURCE_IDS),
        "round7_review_b": len(EXPECTED_SOURCE_IDS),
        "round7_review_c": len(EXPECTED_SOURCE_IDS),
    }
    result = {
        label: _file_binding(root, root / relative_path, counts.get(label))
        for label, (relative_path, _digest) in FROZEN_INPUT_HASHES.items()
    }
    result["round7_context_manifest"]["manifest_sha256"] = FROZEN_INTERNAL_HASHES["round7_context_manifest"]
    result["round7_review_validation"]["ledger_sha256"] = FROZEN_INTERNAL_HASHES["round7_review_validation"]
    result["round7_semantic_audit"]["decision_ledger_sha256"] = FROZEN_INTERNAL_HASHES["round7_semantic_decision_ledger"]
    result["round7_semantic_audit"]["review_bundle_ledger_sha256"] = FROZEN_INTERNAL_HASHES["round7_semantic_review_bundle"]
    return result


def _accepted_feature_evidence(
    accepted_feature_ids: list[str],
    matrix_row: dict[str, Any],
    reviews: dict[str, dict[str, Any]],
    semantic: dict[str, Any],
) -> dict[str, Any]:
    audit_by_feature = {row["feature_id"]: row for row in semantic["feature_audit"]}
    matrix_by_feature = {row["feature_id"]: row for row in matrix_row["features"]}
    evidence: dict[str, Any] = {}
    for feature_id in accepted_feature_ids:
        _require(audit_by_feature[feature_id]["audit_verdict"] == "ACCEPT", f"accepted feature lacks semantic ACCEPT: {feature_id}")
        reviewer_evidence = {
            slot: copy.deepcopy(matrix_by_feature[feature_id]["reviewers"][slot])
            for slot in REVIEWER_SLOTS
        }
        _require(all(reviewer_evidence[slot]["verdict"] == "supported" and reviewer_evidence[slot]["evidence"] for slot in REVIEWER_SLOTS), f"accepted feature lacks three reviewer evidence cells: {feature_id}")
        evidence[feature_id] = {
            "semantic_audit": copy.deepcopy(audit_by_feature[feature_id]),
            "reviewers": reviewer_evidence,
        }
    return evidence


def build_round7_finalization(root: str | Path) -> Round7FinalizeBundle:
    root_path = Path(root).resolve()
    _verify_inputs(root_path)
    validate_round7_aggregation_artifacts(root_path)
    baseline = read_jsonl(root_path / DEFAULT_ROUND6_ADJUDICATION)
    _require(len(baseline) == EXPECTED_COVERAGE, "Round6 baseline count mismatch")
    _require(Counter(row["status"] for row in baseline) == {"resolved": EXPECTED_BASELINE_RESOLVED, "hold": EXPECTED_BASELINE_HOLD}, "Round6 baseline status mismatch")
    baseline_by = _index(baseline, "Round6 baseline")
    _require(len(baseline_by) == EXPECTED_COVERAGE, "Round6 baseline duplicate IDs")
    hold_ids = {row["source_id"] for row in baseline if row["status"] == "hold"}
    _require(hold_ids == set(EXPECTED_SOURCE_IDS), "Round6 holds do not match pinned Round7 source IDs")
    context = root_path / DEFAULT_ROUND7_CONTEXT
    packages = _index(read_jsonl(context / "context_packages.jsonl"), "Round7 packages")
    proposals = _index(read_jsonl(context / "round7_source_proposals.jsonl"), "Round7 proposals")
    matrix = _index(read_jsonl(context / "round7_feature_matrix.jsonl"), "Round7 feature matrix")
    reviews = {
        slot: _index(read_jsonl(context / "reviews" / f"reviews_agent_{slot}.jsonl"), f"Round7 reviews {slot}")
        for slot in REVIEWER_SLOTS
    }
    _require(set(packages) == set(EXPECTED_SOURCE_IDS), "Round7 package ID coverage mismatch")
    _require(set(proposals) == set(EXPECTED_SOURCE_IDS), "Round7 proposal ID coverage mismatch")
    _require(set(matrix) == set(EXPECTED_SOURCE_IDS), "Round7 matrix ID coverage mismatch")
    semantic_audit, semantic_by, report_sections = _load_semantic_audit(
        root_path,
        root_path / DEFAULT_SEMANTIC_AUDIT,
        root_path / DEFAULT_SEMANTIC_REPORT,
        proposals,
        packages,
        matrix,
    )
    accepted_feature_count = sum(len(row["accepted_feature_ids"]) for row in semantic_by.values())
    _require(accepted_feature_count == EXPECTED_ACCEPTED_FEATURES, "Round7 accepted feature count mismatch")
    input_hashes = _input_hashes(root_path)

    final_rows: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    preserved_rows: list[dict[str, Any]] = []
    promoted_rows: list[dict[str, Any]] = []
    hold_rows: list[dict[str, Any]] = []
    pruned_count = 0

    for baseline_row in baseline:
        source_id = baseline_row["source_id"]
        if baseline_row["status"] == "resolved":
            evidence = {
                "schema": ROUND7_EVIDENCE_SCHEMA,
                "version": ROUND7_FINALIZE_VERSION,
                "source_id": source_id,
                "category": "preserved_round6_resolved",
                "round7_reviewed": False,
                "status": "resolved",
                "final_disposition": baseline_row["final_disposition"],
                "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                "reason": "Round6 resolved record preserved; Round7 did not reopen it.",
                "round7_evidence_sha256": "",
            }
            evidence["round7_evidence_sha256"] = sha_without(evidence, "round7_evidence_sha256")
            final_rows.append(copy.deepcopy(baseline_row))
            preserved_rows.append({"source_id": source_id, "status": "resolved", "final_disposition": baseline_row["final_disposition"], "baseline_adjudication_sha256": baseline_row["adjudication_sha256"], "exact_record_copy": True})
        else:
            proposal = proposals[source_id]
            matrix_row = matrix[source_id]
            package = packages[source_id]
            review_rows = {slot: reviews[slot][source_id] for slot in REVIEWER_SLOTS}
            semantic = semantic_by.get(source_id)
            common_evidence = {
                "schema": ROUND7_EVIDENCE_SCHEMA,
                "version": ROUND7_FINALIZE_VERSION,
                "source_id": source_id,
                "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                "package_sha256": package["package_sha256"],
                "proposal_sha256": proposal["proposal_sha256"],
                "target_context": {
                    "source_file": package["source_file"],
                    "source_file_sha256": package["source_file_sha256"],
                    "target_role": package["target_role"],
                    "dependency_flags": copy.deepcopy(package["dependency_flags"]),
                    "section_path": copy.deepcopy(package["section_path"]),
                    "target": copy.deepcopy(package["target"]),
                    "views": copy.deepcopy(package["views"]),
                },
                "source_proposal": copy.deepcopy(proposal),
                "feature_matrix": copy.deepcopy(matrix_row),
                "reviews": {
                    slot: {
                        "file_sha256": FROZEN_INPUT_HASHES[f"round7_review_{slot}"][1],
                        "decision_sha256": review_rows[slot]["decision_sha256"],
                        "row": copy.deepcopy(review_rows[slot]),
                    }
                    for slot in REVIEWER_SLOTS
                },
                "input_hashes": copy.deepcopy(input_hashes),
            }
            if semantic is not None:
                common_evidence["semantic_audit"] = {
                    "path": FROZEN_INPUT_HASHES["round7_semantic_audit"][0],
                    "file_sha256": FROZEN_INPUT_HASHES["round7_semantic_audit"][1],
                    "decision_ledger_sha256": FROZEN_INTERNAL_HASHES["round7_semantic_decision_ledger"],
                    "review_bundle_ledger_sha256": FROZEN_INTERNAL_HASHES["round7_semantic_review_bundle"],
                    "decision": copy.deepcopy(semantic),
                    "report_section": copy.deepcopy(report_sections[source_id]),
                }
            if source_id in semantic_by:
                accepted_ids = list(semantic["accepted_feature_ids"])
                proposed_ids = list(proposal["candidate_feature_ids"])
                pruned_ids = [feature_id for feature_id in proposed_ids if feature_id not in accepted_ids]
                _require(pruned_ids == ["FEAT-PUBLIC-MUTUALITY"], f"unexpected pruned feature set: {source_id}")
                _require(proposal["status"] == "eligible_candidate", f"prune source is not candidate: {source_id}")
                _require(proposal["all_features_closed"] if "all_features_closed" in proposal else matrix_row["all_features_closed"], f"prune source not closed: {source_id}")
                accepted_evidence = _accepted_feature_evidence(accepted_ids, matrix_row, review_rows, semantic)
                audit_by_feature = {row["feature_id"]: row for row in semantic["feature_audit"]}
                evidence = {
                    **common_evidence,
                    "category": "promoted_round7_pruned",
                    "round7_reviewed": True,
                    "status": "resolved",
                    "final_disposition": "candidate",
                    "accepted_feature_ids": accepted_ids,
                    "pruned_feature_ids": pruned_ids,
                    "accepted_feature_evidence": accepted_evidence,
                    "pruned_feature_evidence": {feature_id: copy.deepcopy(audit_by_feature[feature_id]) for feature_id in pruned_ids},
                    "all_feature_audit_decisions": copy.deepcopy(semantic["feature_audit"]),
                    "reason": semantic["rationale"],
                    "round7_evidence_sha256": "",
                }
                evidence["round7_evidence_sha256"] = sha_without(evidence, "round7_evidence_sha256")
                record = copy.deepcopy(baseline_row)
                record.update({
                    "status": "resolved",
                    "final_disposition": "candidate",
                    "round": 7,
                    "round7_status": "resolved",
                    "round7_outcome": "pruned_feature_subset_promoted",
                    "round7_reviewed": True,
                    "round7_semantic_audit_verdict": semantic["verdict"],
                    "round7_semantic_audit_sha256": FROZEN_INPUT_HASHES["round7_semantic_audit"][1],
                    "round7_semantic_decision_ledger_sha256": FROZEN_INTERNAL_HASHES["round7_semantic_decision_ledger"],
                    "round7_semantic_review_bundle_sha256": FROZEN_INTERNAL_HASHES["round7_semantic_review_bundle"],
                    "round7_proposal_sha256": proposal["proposal_sha256"],
                    "accepted_feature_ids": accepted_ids,
                    "round7_accepted_feature_ids": accepted_ids,
                    "round7_pruned_feature_ids": pruned_ids,
                    "round7_evidence": copy.deepcopy(evidence),
                    "round7_evidence_sha256": evidence["round7_evidence_sha256"],
                    "resolver_kind": "round7_per_feature_prune_finalizer",
                    "resolver_context_id": "context-round7-source-only-evidence-closure-v1",
                    "resolution": "Round7 SUSPECT whole source pruned to sealed accepted feature subset.",
                    "adjudication_sha256": "",
                })
                record["adjudication_sha256"] = sha_without(record, "adjudication_sha256")
                final_rows.append(record)
                promoted_rows.append({
                    "source_id": source_id,
                    "baseline_status": "hold",
                    "status": "resolved",
                    "final_disposition": "candidate",
                    "proposed_feature_ids": proposed_ids,
                    "accepted_feature_ids": accepted_ids,
                    "pruned_feature_ids": pruned_ids,
                    "semantic_verdict": semantic["verdict"],
                    "proposal_sha256": proposal["proposal_sha256"],
                    "round7_evidence_sha256": evidence["round7_evidence_sha256"],
                    "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                    "final_adjudication_sha256": record["adjudication_sha256"],
                })
                pruned_count += len(pruned_ids)
            else:
                evidence = {
                    **common_evidence,
                    "category": "remain_hold",
                    "hold_subtype": "semantic_blocked" if semantic is not None else "proposal_remain_hold",
                    "round7_reviewed": True,
                    "status": "hold",
                    "final_disposition": "hold",
                    "reason": "Round7 source did not satisfy a consumable accepted subset.",
                    "round7_evidence_sha256": "",
                }
                evidence["round7_evidence_sha256"] = sha_without(evidence, "round7_evidence_sha256")
                final_rows.append(copy.deepcopy(baseline_row))
                hold_rows.append({"source_id": source_id, "status": "hold", "final_disposition": "hold", "baseline_adjudication_sha256": baseline_row["adjudication_sha256"], "round7_evidence_sha256": evidence["round7_evidence_sha256"], "exact_record_copy": True})
        evidence_rows.append(evidence)

    _require(len(final_rows) == EXPECTED_COVERAGE, "Round7 final record count mismatch")
    _require(Counter(row["status"] for row in final_rows) == {"resolved": EXPECTED_FINAL_RESOLVED, "hold": EXPECTED_FINAL_HOLD}, "Round7 final status mismatch")
    _require(len(promoted_rows) == EXPECTED_PROMOTED, "Round7 promoted count mismatch")
    _require(len(preserved_rows) == EXPECTED_BASELINE_RESOLVED, "Round7 preserved count mismatch")
    _require(len(hold_rows) == EXPECTED_FINAL_HOLD, "Round7 hold count mismatch")
    _require(pruned_count == EXPECTED_PRUNED_FEATURE_COUNT, "Round7 pruned feature count mismatch")

    evidence_payload = {
        "schema": ROUND7_EVIDENCE_SCHEMA,
        "version": ROUND7_FINALIZE_VERSION,
        "record_count": EXPECTED_COVERAGE,
        "input_hashes": input_hashes,
        "summary": {
            "baseline_statuses": {"resolved": EXPECTED_BASELINE_RESOLVED, "hold": EXPECTED_BASELINE_HOLD},
            "final_statuses": {"resolved": EXPECTED_FINAL_RESOLVED, "hold": EXPECTED_FINAL_HOLD},
            "categories": {"preserved_resolved": EXPECTED_BASELINE_RESOLVED, "promoted_round7": EXPECTED_PROMOTED, "remain_hold": EXPECTED_FINAL_HOLD},
            "accepted_feature_count": EXPECTED_ACCEPTED_FEATURES,
            "pruned_feature_count": EXPECTED_PRUNED_FEATURE_COUNT,
            "semantic_audit": {"ACCEPT": EXPECTED_ACCEPT, "SUSPECT": EXPECTED_SUSPECT, "REJECT": EXPECTED_REJECT},
        },
        "records": evidence_rows,
        "artifact_sha256": "",
    }
    evidence_payload["artifact_sha256"] = sha_without(evidence_payload, "artifact_sha256")
    diff_payload = {
        "schema": ROUND7_DIFF_SCHEMA,
        "version": ROUND7_FINALIZE_VERSION,
        "record_count": EXPECTED_COVERAGE,
        "input_hashes": input_hashes,
        "preserved_resolved": preserved_rows,
        "promoted_round7": promoted_rows,
        "remain_hold": hold_rows,
        "summary": {
            "baseline_statuses": {"resolved": EXPECTED_BASELINE_RESOLVED, "hold": EXPECTED_BASELINE_HOLD},
            "final_statuses": {"resolved": EXPECTED_FINAL_RESOLVED, "hold": EXPECTED_FINAL_HOLD},
            "categories": {"preserved_resolved": EXPECTED_BASELINE_RESOLVED, "promoted_round7": EXPECTED_PROMOTED, "remain_hold": EXPECTED_FINAL_HOLD},
            "accepted_feature_count": EXPECTED_ACCEPTED_FEATURES,
            "pruned_feature_count": EXPECTED_PRUNED_FEATURE_COUNT,
            "semantic_audit": {"ACCEPT": EXPECTED_ACCEPT, "SUSPECT": EXPECTED_SUSPECT, "REJECT": EXPECTED_REJECT},
        },
        "report_sha256": "",
    }
    diff_payload["report_sha256"] = sha_without(diff_payload, "report_sha256")
    files = {
        "adjudication_round7.jsonl": jsonl_bytes(final_rows),
        "round7_evidence.json": json_bytes(evidence_payload),
        "diff_report.json": json_bytes(diff_payload),
    }
    summary = evidence_payload["summary"]
    return Round7FinalizeBundle(final_rows, evidence_payload, diff_payload, files, summary)


def _verify_output_hashes(files: dict[str, bytes]) -> None:
    for name, content in files.items():
        expected = FROZEN_OUTPUT_HASHES[name]
        if expected == "__PENDING__":
            continue
        actual = sha256_bytes(content)
        _require(actual == expected, f"frozen Round7 output hash mismatch: {name} expected={expected} actual={actual}")


def write_round7_outputs(
    root: str | Path,
    bundle: Round7FinalizeBundle | None = None,
    *,
    adjudication_path: str | Path | None = None,
    evidence_path: str | Path | None = None,
    diff_path: str | Path | None = None,
) -> dict[str, Any]:
    root_path = Path(root).resolve()
    bundle = bundle or build_round7_finalization(root_path)
    _verify_output_hashes(bundle.files)
    targets = {
        "adjudication_round7.jsonl": Path(adjudication_path) if adjudication_path else root_path / DEFAULT_OUTPUT_ADJUDICATION,
        "round7_evidence.json": Path(evidence_path) if evidence_path else root_path / DEFAULT_OUTPUT_EVIDENCE,
        "diff_report.json": Path(diff_path) if diff_path else root_path / DEFAULT_OUTPUT_DIFF,
    }
    for name, path in targets.items():
        path = path if path.is_absolute() else root_path / path
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_bytes(bundle.files[name])
        temporary.replace(path)
    return validate_round7_outputs(root_path, adjudication_path, evidence_path, diff_path)


def validate_round7_outputs(
    root: str | Path,
    adjudication_path: str | Path | None = None,
    evidence_path: str | Path | None = None,
    diff_path: str | Path | None = None,
) -> dict[str, Any]:
    root_path = Path(root).resolve()
    bundle = build_round7_finalization(root_path)
    _verify_output_hashes(bundle.files)
    targets = {
        "adjudication_round7.jsonl": Path(adjudication_path) if adjudication_path else root_path / DEFAULT_OUTPUT_ADJUDICATION,
        "round7_evidence.json": Path(evidence_path) if evidence_path else root_path / DEFAULT_OUTPUT_EVIDENCE,
        "diff_report.json": Path(diff_path) if diff_path else root_path / DEFAULT_OUTPUT_DIFF,
    }
    for name, path in targets.items():
        path = path if path.is_absolute() else root_path / path
        _require(path.is_file(), f"missing Round7 finalizer output: {name}")
        _require(path.read_bytes() == bundle.files[name], f"Round7 finalizer output failed deterministic validation: {name}")
    return {
        "status": "validated",
        "coverage": EXPECTED_COVERAGE,
        "final_statuses": {"resolved": EXPECTED_FINAL_RESOLVED, "hold": EXPECTED_FINAL_HOLD},
        "promoted": EXPECTED_PROMOTED,
        "categories": bundle.summary["categories"],
        "output_hashes": {
            name: sha256_bytes(content)
            for name, content in bundle.files.items()
        },
    }


def finalize_round7(root: str | Path) -> dict[str, Any]:
    return write_round7_outputs(root)
