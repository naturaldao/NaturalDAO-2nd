"""Fail-closed Round 5 not-feature semantic finalizer.

Round 5 only promotes sealed semantic-audit ACCEPT decisions. Every upstream
file is checked against a frozen SHA before it is parsed, and final outputs are
checked against a second frozen SHA whitelist.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .round4_context import (
    Round4Error,
    canonical_json,
    json_bytes,
    jsonl_bytes,
    read_json,
    read_jsonl,
    sha256_bytes,
    sha256_file,
    sha256_text,
    sha_without,
)
from .round5_context import (
    ROUND5_REVIEW_HASHES,
    REVIEWER_SLOTS,
    validate_round5_aggregation_artifacts,
    validate_round5_context_artifacts,
)


ROUND5_FINALIZE_VERSION = "pol2-round5-finalize-v1"
ROUND5_EVIDENCE_SCHEMA = "pol2-round5-evidence-v1"
ROUND5_DIFF_SCHEMA = "pol2-round5-diff-report-v1"
SEMANTIC_AUDIT_SCHEMA = "pol2-round5-semantic-audit-v1"

EXPECTED_COVERAGE = 428
EXPECTED_ROUND4_RESOLVED = 289
EXPECTED_ROUND4_HOLD = 139
EXPECTED_ELIGIBLE = 60
EXPECTED_ACCEPT = 28
EXPECTED_SUSPECT = 14
EXPECTED_REJECT = 18
EXPECTED_PROMOTED = EXPECTED_ACCEPT
EXPECTED_FINAL_HOLD = EXPECTED_ROUND4_HOLD - EXPECTED_PROMOTED
EXPECTED_FINAL_RESOLVED = EXPECTED_ROUND4_RESOLVED + EXPECTED_PROMOTED

DEFAULT_ROUND4_ADJUDICATION = Path("data/theory/extraction/adjudication_round4.jsonl")
DEFAULT_ROUND4_CONTEXT = Path("artifacts/theory/round4_context")
DEFAULT_ROUND5_CONTEXT = Path("artifacts/theory/round5_context")
DEFAULT_SEMANTIC_AUDIT = Path("data/theory/extraction/round5/semantic_audit.json")
DEFAULT_SEMANTIC_REPORT = Path("reports/round5_not_feature_semantic_audit.md")
DEFAULT_ADJUDICATION = Path("data/theory/extraction/adjudication_round5.jsonl")
DEFAULT_EVIDENCE = Path("data/theory/extraction/round5/round5_evidence.json")
DEFAULT_DIFF = Path("data/theory/extraction/round5/diff_report.json")

FROZEN_INPUT_HASHES = {
    "round4_adjudication": (
        "data/theory/extraction/adjudication_round4.jsonl",
        "3a234f85e92ab8eb722cabfefeca2cbc1ec1fabd00996a74096ed2f3475ab82d",
    ),
    "round4_context_manifest": (
        "artifacts/theory/round4_context/manifest.json",
        "f2fdbd6bb85e48e71e17af492159fd32c9342159cea2069ae76e9ca02f97007e",
    ),
    "round4_context_packages": (
        "artifacts/theory/round4_context/context_packages.jsonl",
        "6b980d05fc8dc49a13125c138b928e27edb3453a8f601df4d2eff3dcbc56a4c9",
    ),
    "round5_context_manifest": (
        "artifacts/theory/round5_context/manifest.json",
        "1753423d576936aaedc15cc3e71c9b91cb350b94536693834ca69eb1ae356cc4",
    ),
    "round5_context_packages": (
        "artifacts/theory/round5_context/context_packages.jsonl",
        "a0eb39f4b4fa3c3497a6ebbdab812ca1733b83d224b95065e984106d8b74f474",
    ),
    "round5_input_a": (
        "artifacts/theory/round5_context/inputs_agent_a.jsonl",
        "8d27d2eea48142fb1f92210d7ec39712a08b3dd2c5b53de0d04090af35bfb763",
    ),
    "round5_input_b": (
        "artifacts/theory/round5_context/inputs_agent_b.jsonl",
        "a078a79c561ff2a4e4957ff933d7af54cc326f9b70fcb9c10df45561cf65d208",
    ),
    "round5_input_c": (
        "artifacts/theory/round5_context/inputs_agent_c.jsonl",
        "1adcc11d24b640e500f47afaf5357706eaf6089dc067fd3a5cc5151d0de647b8",
    ),
    "round5_review_a": (
        "artifacts/theory/round5_context/reviews/reviews_agent_a.jsonl",
        "db7b4d644849f3eec49b7dc66890581932f8bebed6e3e875a1ebb7f3ed554ee4",
    ),
    "round5_review_b": (
        "artifacts/theory/round5_context/reviews/reviews_agent_b.jsonl",
        "d663b107088ba8dff775d4c4039a0202054b67603b20aee97a2b7dd5c361c867",
    ),
    "round5_review_c": (
        "artifacts/theory/round5_context/reviews/reviews_agent_c.jsonl",
        "347af0f39e0691cdedc1650110949c6c4386c2c615c424f8df53b7c6254f823b",
    ),
    "round5_review_contract": (
        "artifacts/theory/round5_context/review_contract.json",
        "4ea9ffe6ab66a9ba39f71b72721969e1c5248a5cdc947973008ce0c90083de66",
    ),
    "round5_review_schema": (
        "artifacts/theory/round5_context/review_output.schema.json",
        "a8cd92534d97ae3fb9d81b55d340c837d281df4b6016b6ef500b3cd7d8cb7441",
    ),
    "round5_review_prompt": (
        "artifacts/theory/round5_context/review_prompt.md",
        "6950c9b6e95f9c30d76938e7f92dc95a626a2263bb14db743e191949c4789732",
    ),
    "round5_feature_matrix": (
        "artifacts/theory/round5_context/round5_feature_matrix.jsonl",
        "8e6aa84d72a505e93be980aa96b009cd34e71991d63a8fedcf1a13eaea0ed03d",
    ),
    "round5_source_proposals": (
        "artifacts/theory/round5_context/round5_source_proposals.jsonl",
        "0f62bc6263e23960f57e59593b341dfb9c31076f069ca89d0005aada516de830",
    ),
    "round5_review_validation": (
        "artifacts/theory/round5_context/round5_review_validation.json",
        "fe61a0c3d9434895d853db0f62f1203a17343d8d68d35cee6195ea71b9f25a97",
    ),
    "round5_semantic_audit": (
        "data/theory/extraction/round5/semantic_audit.json",
        "68cf0ebacf2339dd79ebbe656d1ad5d0e815c907bd8bb5232826fb9afd4aa17b",
    ),
    "round5_semantic_report": (
        "reports/round5_not_feature_semantic_audit.md",
        "0ded8b022ca6defb4ace4adf390ac4c01325ee92db8e4c684da34d10c4bd7ffa",
    ),
}

FROZEN_INTERNAL_HASHES = {
    "round4_manifest_sha256": "d559ae6136ee3e1e034303fa613ecce8772aadba6c71ea8339e4236dcfc547a0",
    "round5_manifest_sha256": "ba674e0676a91b0f919d14bc31a8db05057434ef40d51d13df111e8996318df1",
    "round5_validation_ledger_sha256": "92357737391595a39ec5b3f2e3547f5417e5065edda0ff48a00a55e7aa82d9df",
    "semantic_decision_ledger_sha256": "d7d394500635f8ffe1b193b1f9d651f78d7c7a2e40d00103672e5f2215525647",
}

FROZEN_OUTPUT_HASHES = {
    "adjudication_round5.jsonl": "dfffa4dcabbf850b05e2fb4055c97a657a94755974ceeefd4f9527b191c7b3dc",
    "round5/round5_evidence.json": "6a57a82f1ddc9efd05053fbfeb527974f63d7e681cbdadf7759a3892e36037c0",
    "round5/diff_report.json": "3ec20b20edfbffd614d51ff454164ee235213dc8a12b219bdc2040c860d1d998",
}


class Round5FinalizeError(ValueError):
    def __init__(self, errors: str | Iterable[str]) -> None:
        items = [errors] if isinstance(errors, str) else [str(item) for item in errors]
        self.errors = items
        super().__init__("\n".join(items))


@dataclass(frozen=True)
class Round5FinalizeBundle:
    adjudication: list[dict[str, Any]]
    evidence: dict[str, Any]
    diff_report: dict[str, Any]
    files: dict[str, bytes]
    summary: dict[str, Any]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise Round5FinalizeError(message)


def _read_bytes(path: Path, label: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Round5FinalizeError(f"cannot read {label} {path}: {exc}") from exc


def _relative(path: Path, root: Path) -> str:
    resolved = path.resolve()
    root = root.resolve()
    if resolved.is_relative_to(root):
        return resolved.relative_to(root).as_posix()
    return resolved.as_posix()


def _file_binding(root: Path, path: Path, *, count: int | None = None) -> dict[str, Any]:
    value: dict[str, Any] = {
        "path": _relative(path, root),
        "sha256": sha256_file(path),
    }
    if count is not None:
        value["count"] = count
    return value


def _verify_frozen_inputs(root: Path, input_paths: dict[str, Path]) -> None:
    for label, (relative_path, expected) in FROZEN_INPUT_HASHES.items():
        path = input_paths.get(label)
        _require(path is not None, f"frozen input path is not configured: {label}")
        _require(path.is_file(), f"frozen input is missing: {label}: {path}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            "frozen Round5 input hash mismatch: "
            f"{label} expected={expected} actual={actual}",
        )


def _utf8_span(text: str, start: int, end: int) -> str:
    return f"{len(text[:start].encode('utf-8'))}:{len(text[:end].encode('utf-8'))}"


def _load_semantic_audit(
    audit_path: Path,
    report_path: Path,
    eligible_ids: set[str],
    proposals_by_id: dict[str, dict[str, Any]],
    root: Path,
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    audit = read_json(audit_path)
    report_bytes = _read_bytes(report_path, "Round5 semantic audit report")
    report_sha = sha256_bytes(report_bytes)
    report_text = report_bytes.decode("utf-8")
    expected_keys = {
        "audit_counts",
        "audit_report",
        "audit_version",
        "binding_status",
        "blocked_count",
        "blocked_source_ids",
        "decision_ledger_sha256",
        "decisions",
        "eligible_source_id_count",
        "feature_matrix",
        "finalizer_active",
        "finalizer_consumable_source_ids",
        "finalizer_policy",
        "review_validation_ledger",
        "risk_code_catalog",
        "schema",
        "sealed",
        "source_proposals",
        "target_role_counts",
        "verdict_counts",
    }
    _require(set(audit) == expected_keys, "Round5 semantic audit fields mismatch")
    _require(audit["schema"] == SEMANTIC_AUDIT_SCHEMA, "Round5 semantic audit schema mismatch")
    _require(isinstance(audit["audit_version"], str) and bool(audit["audit_version"]), "Round5 audit version is empty")
    _require(audit["sealed"] is True and audit["binding_status"] == "sealed", "Round5 semantic audit is not sealed")
    _require(audit["finalizer_active"] is True, "Round5 semantic finalizer is not active")
    _require(
        audit["finalizer_policy"]
        == {
            "active": True,
            "block_verdicts": ["SUSPECT", "REJECT"],
            "consume_rule": "verdict == ACCEPT",
            "consumes_verdicts": ["ACCEPT"],
        },
        "Round5 semantic finalizer policy mismatch",
    )
    _require(audit["eligible_source_id_count"] == EXPECTED_ELIGIBLE, "Round5 audit eligible count mismatch")
    _require(
        audit["audit_report"]
        == {"path": _relative(report_path, root), "sha256": report_sha},
        "Round5 semantic audit report binding mismatch",
    )
    _require(
        audit["source_proposals"]
        == {
            "path": "artifacts/theory/round5_context/round5_source_proposals.jsonl",
            "sha256": FROZEN_INPUT_HASHES["round5_source_proposals"][1],
        },
        "Round5 semantic audit proposal binding mismatch",
    )
    _require(
        audit["feature_matrix"]
        == {
            "path": "artifacts/theory/round5_context/round5_feature_matrix.jsonl",
            "sha256": FROZEN_INPUT_HASHES["round5_feature_matrix"][1],
        },
        "Round5 semantic audit matrix binding mismatch",
    )
    _require(
        audit["review_validation_ledger"]
        == {
            "path": "artifacts/theory/round5_context/round5_review_validation.json",
            "sha256": FROZEN_INPUT_HASHES["round5_review_validation"][1],
            "internal_ledger_sha256": FROZEN_INTERNAL_HASHES["round5_validation_ledger_sha256"],
        },
        "Round5 semantic audit validation-ledger binding mismatch",
    )
    _require(
        audit["decision_ledger_sha256"]
        == sha256_text(canonical_json({"audit_version": audit["audit_version"], "decisions": audit["decisions"]})),
        "Round5 semantic audit decision ledger hash mismatch",
    )

    decisions = audit["decisions"]
    _require(isinstance(decisions, list) and len(decisions) == EXPECTED_ELIGIBLE, "Round5 semantic decision count mismatch")
    decision_fields = {
        "audit_report_path",
        "audit_report_sha256",
        "finalizer_consumable",
        "not_supported_feature_ids",
        "proposal_binding_status",
        "proposal_sha256",
        "proposed_disposition",
        "risk_codes",
        "source_id",
        "target_role",
        "verdict",
    }
    by_source: dict[str, dict[str, Any]] = {}
    risk_catalog = audit["risk_code_catalog"]
    for decision in decisions:
        _require(isinstance(decision, dict), "Round5 semantic decision must be an object")
        _require(set(decision) == decision_fields, "Round5 semantic decision fields mismatch")
        source_id = decision["source_id"]
        _require(source_id in eligible_ids and source_id not in by_source, f"unknown or duplicate semantic source: {source_id}")
        proposal = proposals_by_id[source_id]
        _require(decision["audit_report_path"] == _relative(report_path, root), f"semantic report path mismatch: {source_id}")
        _require(decision["audit_report_sha256"] == report_sha, f"semantic report hash mismatch: {source_id}")
        _require(decision["proposal_binding_status"] == "sealed", f"semantic proposal is not sealed: {source_id}")
        _require(decision["proposal_sha256"] == proposal["proposal_sha256"], f"semantic proposal hash mismatch: {source_id}")
        _require(decision["proposed_disposition"] == "not_feature_with_reason", f"Round5 semantic promotion must be not-feature: {source_id}")
        _require(decision["target_role"] == proposal["target_role"], f"semantic target role mismatch: {source_id}")
        _require(decision["not_supported_feature_ids"] == proposal["not_supported_feature_ids"], f"semantic feature list mismatch: {source_id}")
        verdict = decision["verdict"]
        _require(verdict in {"ACCEPT", "SUSPECT", "REJECT"}, f"invalid semantic verdict: {source_id}")
        _require(decision["finalizer_consumable"] is (verdict == "ACCEPT"), f"semantic consume flag mismatch: {source_id}")
        risk_codes = decision["risk_codes"]
        _require(isinstance(risk_codes, list) and risk_codes == sorted(set(risk_codes)), f"semantic risk codes invalid: {source_id}")
        _require(set(risk_codes) <= set(risk_catalog), f"unknown semantic risk code: {source_id}")
        blocking = any(risk_catalog[code]["blocking"] is True for code in risk_codes)
        if verdict == "ACCEPT":
            _require(not blocking, f"ACCEPT has blocking risk: {source_id}")
        else:
            _require(blocking, f"blocked semantic decision lacks blocking risk: {source_id}")
        enriched = copy.deepcopy(decision)
        enriched["semantic_audit_file_sha256"] = FROZEN_INPUT_HASHES["round5_semantic_audit"][1]
        by_source[source_id] = enriched
    _require(set(by_source) == eligible_ids, "semantic audit does not cover all eligible proposals")
    verdict_counts = Counter(decision["verdict"] for decision in decisions)
    _require(verdict_counts.get("ACCEPT") == EXPECTED_ACCEPT, "Round5 ACCEPT count mismatch")
    _require(verdict_counts.get("SUSPECT") == EXPECTED_SUSPECT, "Round5 SUSPECT count mismatch")
    _require(verdict_counts.get("REJECT") == EXPECTED_REJECT, "Round5 REJECT count mismatch")
    _require(
        audit["verdict_counts"] == {"ACCEPT": EXPECTED_ACCEPT, "SUSPECT": EXPECTED_SUSPECT, "REJECT": EXPECTED_REJECT},
        "Round5 audit verdict summary mismatch",
    )
    _require(
        audit["audit_counts"]
        == {"ACCEPT": EXPECTED_ACCEPT, "SUSPECT": EXPECTED_SUSPECT, "REJECT": EXPECTED_REJECT, "blocked": EXPECTED_SUSPECT + EXPECTED_REJECT},
        "Round5 audit counts mismatch",
    )
    _require(
        audit["target_role_counts"]
        == dict(sorted(Counter(proposal["target_role"] for proposal in proposals_by_id.values() if proposal["source_id"] in by_source).items())),
        "Round5 semantic target-role counts mismatch",
    )
    accepted_ids = [decision["source_id"] for decision in decisions if decision["verdict"] == "ACCEPT"]
    blocked_ids = [decision["source_id"] for decision in decisions if decision["verdict"] != "ACCEPT"]
    _require(audit["finalizer_consumable_source_ids"] == accepted_ids, "Round5 consumable ID list mismatch")
    _require(audit["blocked_source_ids"] == blocked_ids, "Round5 blocked ID list mismatch")
    _require(audit["blocked_count"] == len(blocked_ids) == EXPECTED_SUSPECT + EXPECTED_REJECT, "Round5 blocked count mismatch")

    # Parse the sealed report into source-specific sections.
    heading_pattern = re.compile(r"(?m)^###\s+\d+\.\s+([^\s]+)\s*$")
    matches = list(heading_pattern.finditer(report_text))
    _require(len(matches) == EXPECTED_ELIGIBLE, "Round5 semantic report section count mismatch")
    verdict_pattern = re.compile(r"(?m)^- 结论：\*\*(ACCEPT|SUSPECT|REJECT)\*\*[ \t]*$")
    report_sections: dict[str, dict[str, Any]] = {}
    for index, match in enumerate(matches):
        source_id = match.group(1)
        next_heading = matches[index + 1].start() if index + 1 < len(matches) else len(report_text)
        next_section = re.search(r"(?m)^##\s+", report_text[match.end():])
        section_end = next_heading
        if next_section is not None:
            section_end = min(section_end, match.end() + next_section.start())
        section = report_text[match.start():section_end]
        verdicts = verdict_pattern.findall(section)
        _require(len(verdicts) == 1, f"semantic report section verdict missing: {source_id}")
        _require(source_id in by_source, f"unknown semantic report source: {source_id}")
        _require(verdicts[0] == by_source[source_id]["verdict"], f"semantic artifact/report verdict mismatch: {source_id}")
        _require(source_id not in report_sections, f"duplicate semantic report source: {source_id}")
        report_sections[source_id] = {
            "path": _relative(report_path, root),
            "sha256": report_sha,
            "span": _utf8_span(report_text, match.start(), section_end),
            "offset_unit": "utf8_bytes",
            "excerpt": section,
            "excerpt_sha256": sha256_text(section),
        }
    _require(set(report_sections) == eligible_ids, "semantic report does not cover all eligible sources")
    return audit, {source_id: {**decision, "report_section": report_sections[source_id]} for source_id, decision in by_source.items()}


def _semantic_reason(source_proposal: dict[str, Any], decision: dict[str, Any]) -> str:
    reasons = [
        value
        for value in source_proposal.get("not_feature_reasons", {}).values()
        if isinstance(value, str) and value.strip()
    ]
    if reasons:
        return " | ".join(dict.fromkeys(reasons))
    return f"Round5 semantic audit {decision['verdict']} for not_feature_with_reason"


def _review_evidence(
    reviews: dict[str, dict[str, Any]],
    review_hashes: dict[str, str],
) -> dict[str, Any]:
    return {
        slot: {
            "file_sha256": review_hashes[slot],
            "row": copy.deepcopy(reviews[slot]),
            "decision_sha256": reviews[slot]["decision_sha256"],
        }
        for slot in REVIEWER_SLOTS
    }


def _review_cell_summary(matrix_row: dict[str, Any]) -> dict[str, Any]:
    cells: dict[str, Any] = {}
    for feature in matrix_row["features"]:
        cells[feature["feature_id"]] = {
            slot: copy.deepcopy(feature["reviewers"][slot])
            for slot in REVIEWER_SLOTS
        }
    return cells


def _record_context(package: dict[str, Any]) -> dict[str, Any]:
    return {
        "source_file": package["source_file"],
        "source_file_sha256": package["source_file_sha256"],
        "package_sha256": package["package_sha256"],
        "target_role": package["target_role"],
        "dependency_flags": copy.deepcopy(package["dependency_flags"]),
        "section_path": copy.deepcopy(package["section_path"]),
        "target": copy.deepcopy(package["target"]),
        "views": copy.deepcopy(package["views"]),
    }


def _evidence_record(
    *,
    source_id: str,
    baseline: dict[str, Any],
    category: str,
    status: str,
    final_disposition: str,
    proposal: dict[str, Any] | None,
    matrix_row: dict[str, Any] | None,
    package: dict[str, Any] | None,
    reviews: dict[str, dict[str, Any]] | None,
    review_hashes: dict[str, str],
    semantic_decision: dict[str, Any] | None,
    policy_override: dict[str, Any] | None,
    invalid_assessments: list[dict[str, Any]],
    reason: str,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "schema": ROUND5_EVIDENCE_SCHEMA,
        "version": ROUND5_FINALIZE_VERSION,
        "source_id": source_id,
        "category": category,
        "status": status,
        "final_disposition": final_disposition,
        "reason": reason,
        "baseline_adjudication_sha256": baseline["adjudication_sha256"],
        "round5_reviewed": category != "preserved_round4_resolved",
        "policy_override": copy.deepcopy(policy_override),
        "semantic_audit": copy.deepcopy(semantic_decision),
    }
    if package is not None:
        record["target_context"] = _record_context(package)
    if proposal is not None:
        record["source_proposal"] = copy.deepcopy(proposal)
    if matrix_row is not None:
        record["feature_matrix"] = copy.deepcopy(matrix_row)
        record["review_cells"] = _review_cell_summary(matrix_row)
    if reviews is not None:
        record["reviews"] = _review_evidence(reviews, review_hashes)
    if invalid_assessments:
        record["invalid_assessments"] = copy.deepcopy(invalid_assessments)
    record["round5_evidence_sha256"] = ""
    record["round5_evidence_sha256"] = sha_without(record, "round5_evidence_sha256")
    return record


def _promoted_record(
    baseline: dict[str, Any],
    evidence: dict[str, Any],
    decision: dict[str, Any],
) -> dict[str, Any]:
    record = copy.deepcopy(baseline)
    record.update(
        {
            "status": "resolved",
            "agreement": True,
            "difference_type": "none",
            "final_disposition": "not_feature_with_reason",
            "round": 5,
            "round5_status": "resolved",
            "round5_outcome": "promoted_semantic_accept",
            "round5_policy": "not_feature_with_reason",
            "round5_semantic_audit_verdict": decision["verdict"],
            "round5_semantic_audit_sha256": FROZEN_INPUT_HASHES["round5_semantic_audit"][1],
            "round5_proposal_sha256": evidence["source_proposal"]["proposal_sha256"],
            "round5_evidence": copy.deepcopy(evidence),
            "round5_evidence_sha256": evidence["round5_evidence_sha256"],
            "round5_context_manifest_sha256": FROZEN_INTERNAL_HASHES["round5_manifest_sha256"],
            "round5_feature_matrix_sha256": FROZEN_INPUT_HASHES["round5_feature_matrix"][1],
            "round5_review_validation_sha256": FROZEN_INPUT_HASHES["round5_review_validation"][1],
            "resolver_kind": "round5_semantic_accept_finalizer",
            "resolver_agent_run_id": "round5-finalizer-" + FROZEN_INTERNAL_HASHES["semantic_decision_ledger_sha256"][:16],
            "resolver_context_id": "pol2-round5-not-feature-semantic-audit-v1",
            "resolution": "Round5 七特征闭合、结构策略与独立语义审计均为 sealed ACCEPT；以 not_feature_with_reason 晋升。",
            "adjudication_sha256": "",
        }
    )
    record["adjudication_sha256"] = sha_without(record, "adjudication_sha256")
    return record


def _input_hashes(root: Path, input_paths: dict[str, Path]) -> dict[str, Any]:
    files = {
        label: _file_binding(root, input_paths[label], count=EXPECTED_ROUND4_HOLD if label == "round5_context_packages" else None)
        for label, (relative, _expected) in FROZEN_INPUT_HASHES.items()
    }
    for slot in REVIEWER_SLOTS:
        files[f"round5_review_{slot}"]["count"] = EXPECTED_ROUND4_HOLD
        files[f"round5_input_{slot}"]["count"] = EXPECTED_ROUND4_HOLD
    files["round5_context_manifest"]["manifest_sha256"] = FROZEN_INTERNAL_HASHES["round5_manifest_sha256"]
    files["round4_context_manifest"]["manifest_sha256"] = FROZEN_INTERNAL_HASHES["round4_manifest_sha256"]
    files["round5_review_validation"]["ledger_sha256"] = FROZEN_INTERNAL_HASHES["round5_validation_ledger_sha256"]
    files["round5_semantic_audit"]["decision_ledger_sha256"] = FROZEN_INTERNAL_HASHES["semantic_decision_ledger_sha256"]
    return files


def _verify_output_hash(name: str, content: bytes) -> None:
    expected = FROZEN_OUTPUT_HASHES[name]
    if expected == "__PENDING__":
        return
    actual = sha256_bytes(content)
    _require(
        actual == expected,
        f"frozen Round5 output hash mismatch: {name} expected={expected} actual={actual}",
    )


def build_round5_finalization(
    root: Path,
    *,
    round4_adjudication_path: Path | None = None,
    round4_context_dir: Path | None = None,
    round5_context_dir: Path | None = None,
    semantic_audit_path: Path | None = None,
    semantic_report_path: Path | None = None,
) -> Round5FinalizeBundle:
    root = root.resolve()
    round4_adjudication_path = (round4_adjudication_path or root / DEFAULT_ROUND4_ADJUDICATION).resolve()
    round4_context_dir = (round4_context_dir or root / DEFAULT_ROUND4_CONTEXT).resolve()
    round5_context_dir = (round5_context_dir or root / DEFAULT_ROUND5_CONTEXT).resolve()
    semantic_audit_path = (semantic_audit_path or root / DEFAULT_SEMANTIC_AUDIT).resolve()
    semantic_report_path = (semantic_report_path or root / DEFAULT_SEMANTIC_REPORT).resolve()
    input_paths = {
        "round4_adjudication": round4_adjudication_path,
        "round4_context_manifest": round4_context_dir / "manifest.json",
        "round4_context_packages": round4_context_dir / "context_packages.jsonl",
        "round5_context_manifest": round5_context_dir / "manifest.json",
        "round5_context_packages": round5_context_dir / "context_packages.jsonl",
        "round5_input_a": round5_context_dir / "inputs_agent_a.jsonl",
        "round5_input_b": round5_context_dir / "inputs_agent_b.jsonl",
        "round5_input_c": round5_context_dir / "inputs_agent_c.jsonl",
        "round5_review_a": round5_context_dir / "reviews/reviews_agent_a.jsonl",
        "round5_review_b": round5_context_dir / "reviews/reviews_agent_b.jsonl",
        "round5_review_c": round5_context_dir / "reviews/reviews_agent_c.jsonl",
        "round5_review_contract": round5_context_dir / "review_contract.json",
        "round5_review_schema": round5_context_dir / "review_output.schema.json",
        "round5_review_prompt": round5_context_dir / "review_prompt.md",
        "round5_feature_matrix": round5_context_dir / "round5_feature_matrix.jsonl",
        "round5_source_proposals": round5_context_dir / "round5_source_proposals.jsonl",
        "round5_review_validation": round5_context_dir / "round5_review_validation.json",
        "round5_semantic_audit": semantic_audit_path,
        "round5_semantic_report": semantic_report_path,
    }
    _verify_frozen_inputs(root, input_paths)
    validate_round5_context_artifacts(root, round5_context_dir)
    validate_round5_aggregation_artifacts(root, round5_context_dir)

    baseline = read_jsonl(round4_adjudication_path)
    _require(len(baseline) == EXPECTED_COVERAGE, "Round4 adjudication count must be 428")
    baseline_by = {row["source_id"]: row for row in baseline}
    _require(len(baseline_by) == EXPECTED_COVERAGE, "Round4 adjudication has duplicate source_id")
    _require(Counter(row["status"] for row in baseline) == {"resolved": EXPECTED_ROUND4_RESOLVED, "hold": EXPECTED_ROUND4_HOLD}, "Round4 status counts mismatch")
    _require(all(row.get("adjudication_sha256") == sha_without(row, "adjudication_sha256") for row in baseline), "Round4 adjudication hash mismatch")

    proposals = read_jsonl(round5_context_dir / "round5_source_proposals.jsonl")
    proposal_by = {row["source_id"]: row for row in proposals}
    _require(len(proposal_by) == len(proposals) == EXPECTED_ROUND4_HOLD, "Round5 proposal coverage mismatch")
    eligible = [row for row in proposals if row["eligible"] is True]
    _require(len(eligible) == EXPECTED_ELIGIBLE, "Round5 eligible count mismatch")
    _require(all(row["proposed_disposition"] == "not_feature_with_reason" for row in eligible), "Round5 eligible disposition mismatch")
    eligible_ids = {row["source_id"] for row in eligible}

    matrix = read_jsonl(round5_context_dir / "round5_feature_matrix.jsonl")
    matrix_by = {row["source_id"]: row for row in matrix}
    _require(len(matrix_by) == len(matrix) == EXPECTED_ROUND4_HOLD, "Round5 matrix coverage mismatch")
    _require(set(matrix_by) == set(proposal_by), "Round5 matrix and proposal source sets differ")
    for source_id, row in matrix_by.items():
        _require(len(row["features"]) == 7, f"Round5 matrix does not contain seven features: {source_id}")
        _require(len({feature["feature_id"] for feature in row["features"]}) == 7, f"Round5 matrix feature duplicate: {source_id}")
    semantic_audit, semantic_by = _load_semantic_audit(semantic_audit_path, semantic_report_path, eligible_ids, proposal_by, root)
    accepted = {source_id for source_id, item in semantic_by.items() if item["verdict"] == "ACCEPT"}
    blocked = set(semantic_by) - accepted
    _require(len(accepted) == EXPECTED_PROMOTED, "Round5 accepted count mismatch")
    _require(len(blocked) == EXPECTED_SUSPECT + EXPECTED_REJECT, "Round5 blocked count mismatch")

    validation_ledger = read_json(round5_context_dir / "round5_review_validation.json")
    _require(validation_ledger["ledger_sha256"] == FROZEN_INTERNAL_HASHES["round5_validation_ledger_sha256"], "Round5 validation ledger hash mismatch")
    policy_override = copy.deepcopy(validation_ledger.get("policy_override"))
    _require(policy_override and policy_override.get("id") == "structural_navigation_no_feature", "Round5 structural policy missing")

    reviews = {
        slot: {row["source_id"]: row for row in read_jsonl(round5_context_dir / "reviews" / f"reviews_agent_{slot}.jsonl")}
        for slot in REVIEWER_SLOTS
    }
    _require(all(len(rows) == EXPECTED_ROUND4_HOLD for rows in reviews.values()), "Round5 review coverage mismatch")
    _require(all(set(rows) == set(proposal_by) for rows in reviews.values()), "Round5 review source set mismatch")
    packages = {row["source_id"]: row for row in read_jsonl(round5_context_dir / "context_packages.jsonl")}
    _require(set(packages) == set(proposal_by), "Round5 context package source set mismatch")
    invalid_by_source: dict[str, list[dict[str, Any]]] = {}
    for item in validation_ledger["invalid_assessments"]:
        invalid_by_source.setdefault(item["source_id"], []).append(item)
    review_hashes = {slot: ROUND5_REVIEW_HASHES[slot] for slot in REVIEWER_SLOTS}

    final_rows: list[dict[str, Any]] = []
    evidence_records: list[dict[str, Any]] = []
    evidence_by_id: dict[str, dict[str, Any]] = {}
    preserved_rows: list[dict[str, Any]] = []
    promoted_rows: list[dict[str, Any]] = []
    blocked_rows: list[dict[str, Any]] = []
    remain_rows: list[dict[str, Any]] = []
    promoted_ids: set[str] = set()

    for baseline_row in baseline:
        source_id = baseline_row["source_id"]
        if baseline_row["status"] == "resolved":
            evidence = _evidence_record(
                source_id=source_id,
                baseline=baseline_row,
                category="preserved_round4_resolved",
                status="resolved",
                final_disposition=baseline_row["final_disposition"],
                proposal=None,
                matrix_row=None,
                package=None,
                reviews=None,
                review_hashes=review_hashes,
                semantic_decision=None,
                policy_override=policy_override,
                invalid_assessments=[],
                reason="Round4 resolved record preserved; Round5 did not reopen it.",
            )
            final_rows.append(copy.deepcopy(baseline_row))
            preserved_rows.append({
                "source_id": source_id,
                "status": "resolved",
                "final_disposition": baseline_row["final_disposition"],
                "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                "round5_reviewed": False,
                "exact_record_copy": True,
            })
        elif source_id not in proposal_by:
            raise Round5FinalizeError(f"Round4 hold missing Round5 proposal: {source_id}")
        else:
            proposal = proposal_by[source_id]
            matrix_row = matrix_by[source_id]
            package = packages[source_id]
            review_rows = {slot: reviews[slot][source_id] for slot in REVIEWER_SLOTS}
            semantic = semantic_by.get(source_id)
            if source_id in accepted:
                if semantic is None:
                    raise Round5FinalizeError(f"accepted source lacks semantic decision: {source_id}")
                reason = _semantic_reason(proposal, semantic)
                evidence = _evidence_record(
                    source_id=source_id,
                    baseline=baseline_row,
                    category="promoted_round5",
                    status="resolved",
                    final_disposition="not_feature_with_reason",
                    proposal=proposal,
                    matrix_row=matrix_row,
                    package=package,
                    reviews=review_rows,
                    review_hashes=review_hashes,
                    semantic_decision=semantic,
                    policy_override=policy_override,
                    invalid_assessments=invalid_by_source.get(source_id, []),
                    reason=reason,
                )
                final_row = _promoted_record(baseline_row, evidence, semantic)
                promoted_ids.add(source_id)
                promoted_rows.append({
                    "source_id": source_id,
                    "baseline_status": "hold",
                    "status": "resolved",
                    "final_disposition": "not_feature_with_reason",
                    "semantic_verdict": "ACCEPT",
                    "proposal_sha256": proposal["proposal_sha256"],
                    "round5_evidence_sha256": evidence["round5_evidence_sha256"],
                    "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                    "final_adjudication_sha256": final_row["adjudication_sha256"],
                })
                final_rows.append(final_row)
            else:
                hold_reason = (
                    f"semantic_{semantic['verdict']}" if semantic is not None else "round5_proposal_remain_hold"
                )
                evidence = _evidence_record(
                    source_id=source_id,
                    baseline=baseline_row,
                    category="remain_hold",
                    status="hold",
                    final_disposition="hold",
                    proposal=proposal,
                    matrix_row=matrix_row,
                    package=package,
                    reviews=review_rows,
                    review_hashes=review_hashes,
                    semantic_decision=semantic,
                    policy_override=policy_override,
                    invalid_assessments=invalid_by_source.get(source_id, []),
                    reason=(
                        f"Round5 semantic audit {semantic['verdict']} blocks not-feature promotion"
                        if semantic is not None
                        else "Round5 source proposal remains hold"
                    ),
                )
                final_rows.append(copy.deepcopy(baseline_row))
                row = {
                    "source_id": source_id,
                    "status": "hold",
                    "final_disposition": "hold",
                    "reason": hold_reason,
                    "semantic_verdict": semantic["verdict"] if semantic is not None else None,
                    "proposal_sha256": proposal["proposal_sha256"],
                    "round5_evidence_sha256": evidence["round5_evidence_sha256"],
                    "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                    "final_adjudication_sha256": final_rows[-1]["adjudication_sha256"],
                    "exact_record_copy": True,
                }
                if semantic is not None:
                    blocked_rows.append(row)
                else:
                    remain_rows.append(row)
        evidence_records.append(evidence)
        evidence_by_id[source_id] = evidence

    _require(len(final_rows) == EXPECTED_COVERAGE, "Round5 final record count mismatch")
    _require(len(promoted_ids) == EXPECTED_PROMOTED, "Round5 promoted record count mismatch")
    _require(Counter(row["status"] for row in final_rows) == {"resolved": EXPECTED_FINAL_RESOLVED, "hold": EXPECTED_FINAL_HOLD}, "Round5 final status count mismatch")
    assert len(blocked_rows) == EXPECTED_SUSPECT + EXPECTED_REJECT
    assert len(remain_rows) == EXPECTED_FINAL_HOLD - (EXPECTED_SUSPECT + EXPECTED_REJECT)
    for row in final_rows:
        _require(row["adjudication_sha256"] == sha_without(row, "adjudication_sha256"), f"Round5 adjudication hash mismatch: {row['source_id']}")
        if row["source_id"] in promoted_ids:
            _require(row["round5_evidence_sha256"] == sha_without(row["round5_evidence"], "round5_evidence_sha256"), f"Round5 embedded evidence hash mismatch: {row['source_id']}")
        else:
            _require(row == baseline_by[row["source_id"]], f"Round5 non-promoted record changed: {row['source_id']}")

    input_hashes = _input_hashes(root, input_paths)
    summary = {
        "coverage": EXPECTED_COVERAGE,
        "baseline_statuses": {"resolved": EXPECTED_ROUND4_RESOLVED, "hold": EXPECTED_ROUND4_HOLD},
        "categories": {"preserved_resolved": EXPECTED_ROUND4_RESOLVED, "promoted_round5": EXPECTED_PROMOTED, "remain_hold": EXPECTED_FINAL_HOLD},
        "round5_hold_breakdown": {"proposal_remain_hold": len(remain_rows), "semantic_blocked": EXPECTED_SUSPECT + EXPECTED_REJECT},
        "semantic_audit": {"ACCEPT": EXPECTED_ACCEPT, "SUSPECT": EXPECTED_SUSPECT, "REJECT": EXPECTED_REJECT},
        "final_statuses": {"resolved": EXPECTED_FINAL_RESOLVED, "hold": EXPECTED_FINAL_HOLD},
        "preserved_round4_resolved": EXPECTED_ROUND4_RESOLVED,
        "round5_promoted": EXPECTED_PROMOTED,
        "round4_hold_unchanged": len(remain_rows) + len(blocked_rows),
    }
    evidence_artifact = {
        "artifact": "round5_evidence",
        "schema": ROUND5_EVIDENCE_SCHEMA,
        "version": ROUND5_FINALIZE_VERSION,
        "input_hashes": input_hashes,
        "semantic_audit_summary": summary["semantic_audit"],
        "policy_override": policy_override,
        "summary": summary,
        "records": evidence_records,
        "record_count": EXPECTED_COVERAGE,
    }
    evidence_artifact["artifact_sha256"] = sha_without(evidence_artifact, "artifact_sha256")
    adjudication_bytes = jsonl_bytes(final_rows)
    evidence_bytes = json_bytes(evidence_artifact)
    output_hashes = {
        "adjudication_round5": {"count": EXPECTED_COVERAGE, "sha256": sha256_bytes(adjudication_bytes)},
        "round5_evidence": {"count": EXPECTED_COVERAGE, "sha256": sha256_bytes(evidence_bytes)},
    }
    diff_report = {
        "schema": ROUND5_DIFF_SCHEMA,
        "version": ROUND5_FINALIZE_VERSION,
        "record_count": EXPECTED_COVERAGE,
        "summary": summary,
        "input_hashes": input_hashes,
        "output_hashes": output_hashes,
        "preserved_resolved": preserved_rows,
        "promoted_round5": promoted_rows,
        "remain_hold": remain_rows + blocked_rows,
    }
    diff_report["report_sha256"] = sha_without(diff_report, "report_sha256")
    diff_bytes = json_bytes(diff_report)
    files = {
        "adjudication_round5.jsonl": adjudication_bytes,
        "round5/round5_evidence.json": evidence_bytes,
        "round5/diff_report.json": diff_bytes,
    }
    for name, content in files.items():
        _verify_output_hash(name, content)
    return Round5FinalizeBundle(
        adjudication=final_rows,
        evidence=evidence_artifact,
        diff_report=diff_report,
        files=files,
        summary={**summary, "adjudication_round5_sha256": output_hashes["adjudication_round5"]["sha256"], "round5_evidence_sha256": output_hashes["round5_evidence"]["sha256"], "diff_report_sha256": sha256_bytes(diff_bytes), "evidence_artifact_sha256": evidence_artifact["artifact_sha256"], "diff_artifact_sha256": diff_report["report_sha256"]},
    )


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def _output_paths(root: Path, adjudication: Path | None, evidence: Path | None, diff: Path | None) -> tuple[Path, Path, Path]:
    adjudication = (adjudication or root / DEFAULT_ADJUDICATION).resolve()
    evidence = (evidence or root / DEFAULT_EVIDENCE).resolve()
    diff = (diff or root / DEFAULT_DIFF).resolve()
    _require(adjudication.name == "adjudication_round5.jsonl", "Round5 adjudication filename mismatch")
    _require(evidence.name == "round5_evidence.json", "Round5 evidence filename mismatch")
    _require(diff.name == "diff_report.json", "Round5 diff filename mismatch")
    _require(len({adjudication, evidence, diff}) == 3, "Round5 output paths must be distinct")
    return adjudication, evidence, diff


def write_round5_outputs(
    root: Path,
    bundle: Round5FinalizeBundle,
    *,
    adjudication_path: Path | None = None,
    evidence_path: Path | None = None,
    diff_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    adjudication_path, evidence_path, diff_path = _output_paths(root, adjudication_path, evidence_path, diff_path)
    for name, content in bundle.files.items():
        _verify_output_hash(name, content)
    _atomic_write(adjudication_path, bundle.files["adjudication_round5.jsonl"])
    _atomic_write(evidence_path, bundle.files["round5/round5_evidence.json"])
    _atomic_write(diff_path, bundle.files["round5/diff_report.json"])
    return validate_round5_outputs(root, bundle, adjudication_path=adjudication_path, evidence_path=evidence_path, diff_path=diff_path)


def validate_round5_outputs(
    root: Path,
    bundle: Round5FinalizeBundle,
    *,
    adjudication_path: Path | None = None,
    evidence_path: Path | None = None,
    diff_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    adjudication_path, evidence_path, diff_path = _output_paths(root, adjudication_path, evidence_path, diff_path)
    paths = {
        "adjudication_round5.jsonl": adjudication_path,
        "round5/round5_evidence.json": evidence_path,
        "round5/diff_report.json": diff_path,
    }
    for name, path in paths.items():
        _require(path.is_file(), f"missing Round5 output: {path}")
        actual = sha256_file(path)
        expected = FROZEN_OUTPUT_HASHES[name]
        _require(expected != "__PENDING__", f"Round5 output hash is not configured: {name}")
        _require(actual == expected, f"frozen Round5 output hash mismatch: {name} expected={expected} actual={actual}")
        _require(path.read_bytes() == bundle.files[name], f"Round5 output failed deterministic validation: {name}")
    rows = read_jsonl(adjudication_path)
    _require(len(rows) == EXPECTED_COVERAGE, "Round5 output coverage mismatch")
    _require(all(row["adjudication_sha256"] == sha_without(row, "adjudication_sha256") for row in rows), "Round5 output record hash mismatch")
    evidence = read_json(evidence_path)
    _require(evidence["artifact_sha256"] == sha_without(evidence, "artifact_sha256"), "Round5 evidence artifact hash mismatch")
    diff = read_json(diff_path)
    _require(diff["report_sha256"] == sha_without(diff, "report_sha256"), "Round5 diff artifact hash mismatch")
    return {"status": "validated", **bundle.summary, "adjudication_path": _relative(adjudication_path, root), "evidence_path": _relative(evidence_path, root), "diff_path": _relative(diff_path, root)}


def finalize_round5(
    root: Path,
    *,
    adjudication_path: Path | None = None,
    evidence_path: Path | None = None,
    diff_path: Path | None = None,
    check: bool = False,
) -> dict[str, Any]:
    bundle = build_round5_finalization(root)
    if check:
        return validate_round5_outputs(root, bundle, adjudication_path=adjudication_path, evidence_path=evidence_path, diff_path=diff_path)
    return write_round5_outputs(root, bundle, adjudication_path=adjudication_path, evidence_path=evidence_path, diff_path=diff_path)
