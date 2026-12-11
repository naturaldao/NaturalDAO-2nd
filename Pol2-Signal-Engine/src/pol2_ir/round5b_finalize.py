"""Fail-closed versioned finalization of the Round 5b adjudication.

Round 5b promotes only sealed semantic-audit ACCEPT proposals. The 317 Round 5
resolved records and the 80 non-promoted Round 5 hold records remain exact
copies of the separately versioned Round 5 adjudication view.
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
from .round5_context import Round5Error
from .round5b_context import (
    CONTRACT_ID as ROUND5B_REVIEW_CONTRACT_ID,
    ROUND5B_CONTEXT_MANIFEST_INTERNAL_SHA256,
    ROUND5B_REVIEW_NORMALIZATION_LEDGER_INTERNAL_SHA256,
    ROUND5B_REVIEWS_SHA256,
    Round5BError,
    validate_round5b_aggregation_artifacts,
    validate_round5b_context_artifacts,
)


ROUND5B_FINALIZE_VERSION = "pol2-round5b-finalize-v1"
ROUND5B_EVIDENCE_SCHEMA = "pol2-round5b-evidence-v1"
ROUND5B_DIFF_SCHEMA = "pol2-round5b-diff-report-v1"
ROUND5B_SEMANTIC_AUDIT_SCHEMA = "pol2-round5b-semantic-audit-v1"

EXPECTED_COVERAGE = 428
EXPECTED_BASELINE_RESOLVED = 317
EXPECTED_BASELINE_HOLD = 111
EXPECTED_ELIGIBLE = 62
EXPECTED_CANDIDATE_PROPOSALS = 14
EXPECTED_NOT_FEATURE_PROPOSALS = 48
EXPECTED_ACCEPT = 31
EXPECTED_CANDIDATE_ACCEPT = 10
EXPECTED_NOT_FEATURE_ACCEPT = 21
EXPECTED_ACCEPTED_FEATURES = 17
EXPECTED_FIXED_SUPPORTED_ACCEPTED = 9
EXPECTED_OPEN_SUPPORTED_ACCEPTED = 8
EXPECTED_SUSPECT = 27
EXPECTED_REJECT = 4
EXPECTED_PROMOTED = EXPECTED_ACCEPT
EXPECTED_NON_ELIGIBLE_HOLD = EXPECTED_BASELINE_HOLD - EXPECTED_ELIGIBLE
EXPECTED_SEMANTIC_BLOCKED = EXPECTED_SUSPECT + EXPECTED_REJECT
EXPECTED_FINAL_HOLD = EXPECTED_BASELINE_HOLD - EXPECTED_PROMOTED
EXPECTED_FINAL_RESOLVED = EXPECTED_BASELINE_RESOLVED + EXPECTED_PROMOTED

REVIEWER_SLOTS = ("a", "b", "c")
SEMANTIC_VERDICTS = {"ACCEPT", "SUSPECT", "REJECT"}
AUDIT_FEATURE_VERDICTS = {
    "confirmed_supported",
    "confirmed_not_supported",
    "needs_review",
}

DEFAULT_ROUND5_ADJUDICATION = Path("data/theory/extraction/adjudication_round5.jsonl")
DEFAULT_ROUND5B_CONTEXT = Path("artifacts/theory/round5b_context")
DEFAULT_REVIEWS_DIR = DEFAULT_ROUND5B_CONTEXT / "reviews"
DEFAULT_NORMALIZATION_LEDGER = Path(
    "data/theory/extraction/round5b/review_normalization.json"
)
DEFAULT_SEMANTIC_AUDIT = Path("data/theory/extraction/round5b/semantic_audit.json")
DEFAULT_SEMANTIC_REPORT = Path("reports/round5b_semantic_audit.md")
DEFAULT_ADJUDICATION = Path("data/theory/extraction/adjudication_round5b.jsonl")
DEFAULT_EVIDENCE = Path("data/theory/extraction/round5b/round5b_evidence.json")
DEFAULT_DIFF = Path("data/theory/extraction/round5b/diff_report.json")

# BEGIN FROZEN_ROUND5B_TRUST_ANCHORS
FROZEN_IMPLEMENTATION_SHA256 = "079954664a5dcc2858f48bad70749271ebbbc479a5905ee3d3f97e46494f50ce"
FROZEN_INPUT_HASHES = {
    "round5_adjudication": (
        "data/theory/extraction/adjudication_round5.jsonl",
        "dfffa4dcabbf850b05e2fb4055c97a657a94755974ceeefd4f9527b191c7b3dc",
    ),
    "round5b_context_manifest": (
        "artifacts/theory/round5b_context/manifest.json",
        "5d892ce25e50010e5c042dffef3437852dbe218e3dd29f2de8b777173d961992",
    ),
    "round5b_context_packages": (
        "artifacts/theory/round5b_context/context_packages.jsonl",
        "d675276b3a926df9039f25db5f8856c86c7474d3a62129b7e932392980fdd6c0",
    ),
    "round5b_input_a": (
        "artifacts/theory/round5b_context/inputs_agent_a.jsonl",
        "7579cd99a3255533218ec1bb5bf5478b96b0efcbca990f0d25d0585819233ab2",
    ),
    "round5b_input_b": (
        "artifacts/theory/round5b_context/inputs_agent_b.jsonl",
        "7e248072f253eb451d55a050ba874b258a031d1481e17a77ddecfaae07011647",
    ),
    "round5b_input_c": (
        "artifacts/theory/round5b_context/inputs_agent_c.jsonl",
        "32a0ca21755839783f8d638a8b5ac88adea6f44eb26a713fb2ade247a99ee09a",
    ),
    "round5b_review_a": (
        "artifacts/theory/round5b_context/reviews/reviews_agent_a.jsonl",
        "b9667a47d93b5a9593d378c71a9aef4521fd84363044aef4f85e2d1afa3edc9b",
    ),
    "round5b_review_b": (
        "artifacts/theory/round5b_context/reviews/reviews_agent_b.jsonl",
        "ea2c19295afb344d8273b1887d246fe87274d896a08e87193e29837ce1ec8ec7",
    ),
    "round5b_review_c": (
        "artifacts/theory/round5b_context/reviews/reviews_agent_c.jsonl",
        "3a94fb385969cf31d80b3f614170160e8e16407c6288db615b671d5246e6ced7",
    ),
    "round5b_review_contract": (
        "artifacts/theory/round5b_context/review_contract.json",
        "6d568fefeb74a668204b443f7d4ebe6b23a3c9a379fe12238b1f1fbc7d5c7278",
    ),
    "round5b_review_schema": (
        "artifacts/theory/round5b_context/review_output.schema.json",
        "f58d75b9ca39329708d15c478e9ac4a79db8b620bf6f342730942abf682530cf",
    ),
    "round5b_review_prompt": (
        "artifacts/theory/round5b_context/review_prompt.md",
        "e4a5c13fa74490c02ba9408baaf640f1ed927b48b58d59afb88df69f2fcb9a1a",
    ),
    "round5b_source_proposals": (
        "artifacts/theory/round5b_context/round5b_source_proposals.jsonl",
        "18ac6018849e37dea26676bed8e949f38099c49a552daad02138f1bca619c9b0",
    ),
    "round5b_feature_matrix": (
        "artifacts/theory/round5b_context/round5b_feature_matrix.jsonl",
        "d7ba2de2befea2e854ad645ef114ff3b3ce596c33256c75b4d9d2d1c7cc9eee4",
    ),
    "round5b_review_validation": (
        "artifacts/theory/round5b_context/round5b_review_validation.json",
        "04f7a4bd9d6896d02505d26de91f2e6950980533a8284f905822d40d6bfd1921",
    ),
    "round5b_review_normalization": (
        "data/theory/extraction/round5b/review_normalization.json",
        "fa927dca8349a61a10f6ce4cbb4ec67c3599945ceaebec7161d136da2105cdc0",
    ),
    "round5b_semantic_audit": (
        "data/theory/extraction/round5b/semantic_audit.json",
        "2b3387d1462caab112ffcd17e1a03934ff1e4ede09159e08e55594cdd42acf5e",
    ),
    "round5b_semantic_report": (
        "reports/round5b_semantic_audit.md",
        "d644d76a70628dc71896b8a6c959c65046f610a6b690e57f83763508fdacf0ee",
    ),
}
FROZEN_INTERNAL_HASHES = {
    "round5b_context_manifest": "74125a13fd84b00975bccbd13fe9e77cd61e539535c1f337614559899c934788",
    "round5b_review_validation": "98f6da64cb469420db3b277716dc6a879fa2be3cd42c319225b9d6e7a4ab2a85",
    "round5b_review_normalization": "3cbdfefc27e1469ac11ae0d94d74f2409ff29ab62e3eacfd4981b764286f7410",
    "round5b_semantic_decision_ledger": "a731d3074fb074c1408fe7ba6d939242df94790df02f175a4b0b8a7490dc46e7",
}
FROZEN_OUTPUT_HASHES = {
    "adjudication_round5b.jsonl": "a7fd406c07fa041de9f211797a05b16ee482f224eb905a60b8b6c111a007c3d0",
    "round5b/round5b_evidence.json": "bac4301ffcf6f05d7242c86837af14d31d42f2f1ad2e1c8baab75391f2aa2570",
    "round5b/diff_report.json": "436894e3ffde6fb136991f094aab0976194802f05a2222b8252785b5af1658da",
}
# END FROZEN_ROUND5B_TRUST_ANCHORS

PROPOSAL_FIELDS = {
    "ambiguous_feature_ids",
    "eligible",
    "feature_reasons",
    "feature_verdicts",
    "not_feature_reason",
    "not_supported_feature_ids",
    "proposal",
    "proposal_sha256",
    "proposed_disposition",
    "reason",
    "schema",
    "source_id",
    "supported_evidence",
    "supported_feature_ids",
    "target_role",
}
MATRIX_FIELDS = {
    "all_features_closed",
    "counts",
    "features",
    "fixed_feature_verdicts",
    "matrix_row_sha256",
    "open_feature_ids",
    "schema",
    "source_id",
    "target_role",
}
REVIEW_FIELDS = {
    "cell_decisions",
    "decision_sha256",
    "input_sha256",
    "model_version",
    "package_sha256",
    "prompt_sha256",
    "reviewer_slot",
    "runtime_context_id",
    "source_id",
    "target_binding",
    "tier_used",
}
SEMANTIC_DECISION_FIELDS = {
    "audit_report_path",
    "audit_report_sha256",
    "feature_audit",
    "finalizer_consumable",
    "not_supported_feature_ids",
    "proposal_sha256",
    "proposed_disposition",
    "proposed_feature_ids",
    "risk_codes",
    "source_id",
    "target_role",
    "verdict",
}


class Round5BFinalizeError(ValueError):
    def __init__(self, errors: str | Iterable[str]) -> None:
        items = [errors] if isinstance(errors, str) else [str(item) for item in errors]
        self.errors = items
        super().__init__("\n".join(items))


@dataclass(frozen=True)
class Round5BFinalizeBundle:
    adjudication: list[dict[str, Any]]
    evidence: dict[str, Any]
    diff_report: dict[str, Any]
    files: dict[str, bytes]
    summary: dict[str, Any]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise Round5BFinalizeError(message)


def _read_bytes(path: Path, label: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Round5BFinalizeError(f"cannot read {label} {path}: {exc}") from exc


def _relative(path: Path, root: Path) -> str:
    resolved = path.resolve()
    root = root.resolve()
    if resolved.is_relative_to(root):
        return resolved.relative_to(root).as_posix()
    return resolved.as_posix()


def _file_binding(
    root: Path,
    path: Path,
    *,
    count: int | None = None,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "path": _relative(path, root),
        "sha256": sha256_file(path),
    }
    if count is not None:
        value["count"] = count
    return value


def _normalized_implementation_text(path: Path | None = None) -> str:
    path = (path or Path(__file__)).resolve()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise Round5BFinalizeError(
            f"cannot read finalizer implementation {path}: {exc}"
        ) from exc
    begin = "# BEGIN FROZEN_ROUND5B_TRUST_ANCHORS\n"
    end = "# END FROZEN_ROUND5B_TRUST_ANCHORS\n"
    _require(
        text.count(begin) == 1 and text.count(end) == 1,
        "Round5b finalizer trust-anchor marker mismatch",
    )
    start_index = text.index(begin)
    end_index = text.index(end, start_index) + len(end)
    trust_block = text[start_index:end_index]
    implementation_pattern = re.compile(
        r'(?m)^FROZEN_IMPLEMENTATION_SHA256 = "[0-9a-f]{64}"$'
    )
    _require(
        len(implementation_pattern.findall(trust_block)) == 1,
        "Round5b finalizer implementation hash anchor mismatch",
    )
    trust_block = implementation_pattern.sub(
        'FROZEN_IMPLEMENTATION_SHA256 = "<NORMALIZED>"', trust_block
    )
    output_pattern = re.compile(r"(?ms)^FROZEN_OUTPUT_HASHES = \{.*?^\}\n")
    _require(
        len(output_pattern.findall(trust_block)) == 1,
        "Round5b finalizer output hash anchor mismatch",
    )
    trust_block = output_pattern.sub(
        "FROZEN_OUTPUT_HASHES = <NORMALIZED>\n", trust_block
    )
    return text[:start_index] + trust_block + text[end_index:]


def implementation_sha256(path: Path | None = None) -> str:
    return sha256_text(_normalized_implementation_text(path))


def _verify_implementation_hash() -> str:
    actual = implementation_sha256()
    _require(
        FROZEN_IMPLEMENTATION_SHA256 == actual,
        "Round5b finalizer implementation hash mismatch: "
        f"expected={FROZEN_IMPLEMENTATION_SHA256} actual={actual}",
    )
    return actual


def _expected_keys(value: dict[str, Any], fields: set[str], label: str) -> None:
    actual = set(value)
    _require(
        actual == fields,
        f"{label} fields mismatch: missing={sorted(fields - actual)} "
        f"extra={sorted(actual - fields)}",
    )


def _verify_frozen_inputs(root: Path, input_paths: dict[str, Path]) -> None:
    for label, (relative_path, expected) in FROZEN_INPUT_HASHES.items():
        path = input_paths.get(label)
        _require(path is not None, f"frozen input path is not configured: {label}")
        _require(path.is_file(), f"frozen input is missing: {label}: {path}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            "frozen Round5b input hash mismatch: "
            f"{label} path={_relative(path, root)} "
            f"expected={expected} actual={actual}",
        )


def _load_normalization_ledger(
    path: Path,
    selected_ids: set[str],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    ledger = read_json(path)
    expected_fields = {
        "schema",
        "version",
        "reviewer_slot",
        "original",
        "normalized",
        "hash_scope_change",
        "unchanged_checks",
        "other_reviews",
        "rows",
        "ledger_sha256",
    }
    _expected_keys(ledger, expected_fields, "Round5b review normalization ledger")
    _require(
        ledger["schema"] == "pol2-round5b-review-normalization-v1",
        "Round5b review normalization schema mismatch",
    )
    _require(ledger["reviewer_slot"] == "b", "Round5b normalization slot mismatch")
    _require(
        ledger["ledger_sha256"] == sha_without(ledger, "ledger_sha256"),
        "Round5b review normalization internal hash mismatch",
    )
    _require(
        ledger["ledger_sha256"]
        == FROZEN_INTERNAL_HASHES["round5b_review_normalization"],
        "Round5b review normalization internal pin mismatch",
    )
    _require(
        ledger["normalized"]["sha256"] == ROUND5B_REVIEWS_SHA256["b"],
        "Round5b reviewer B normalized hash mismatch",
    )
    _require(
        ledger["other_reviews"]
        == {"a": ROUND5B_REVIEWS_SHA256["a"], "c": ROUND5B_REVIEWS_SHA256["c"]},
        "Round5b reviewer A/C normalization binding mismatch",
    )
    rows = ledger["rows"]
    _require(
        isinstance(rows, list) and len(rows) == EXPECTED_BASELINE_HOLD,
        "Round5b normalization receipt count mismatch",
    )
    by_source: dict[str, dict[str, Any]] = {}
    for ordinal, row in enumerate(rows):
        source_id = row.get("source_id")
        _require(
            isinstance(source_id, str) and source_id in selected_ids,
            f"Round5b normalization unknown source: {source_id}",
        )
        _require(source_id not in by_source, f"duplicate normalization source: {source_id}")
        _require(row.get("ordinal") == ordinal, f"normalization order mismatch: {source_id}")
        _require(
            row.get("previous_decision_sha256")
            == row.get("recomputed_legacy_cell_decisions_sha256"),
            f"normalization legacy hash mismatch: {source_id}",
        )
        _require(
            row.get("normalized_full_row_sha256")
            == row.get("non_decision_payload_sha256_before")
            == row.get("non_decision_payload_sha256_after"),
            f"normalization full-row receipt mismatch: {source_id}",
        )
        by_source[source_id] = copy.deepcopy(row)
    _require(set(by_source) == selected_ids, "Round5b normalization coverage mismatch")
    for name, item in ledger["unchanged_checks"].items():
        _require(
            set(item) == {"before_sha256", "after_sha256", "unchanged"}
            and item["unchanged"] is True
            and item["before_sha256"] == item["after_sha256"],
            f"Round5b normalization unchanged check failed: {name}",
        )
    return ledger, by_source


def _parse_semantic_report(
    root: Path,
    report_path: Path,
    decisions: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    text = _read_bytes(report_path, "Round5b semantic report").decode("utf-8")
    heading_pattern = re.compile(r"(?m)^###\s+(\d+)\.\s+([^\s]+)\s*$")
    headings = list(heading_pattern.finditer(text))
    _require(len(headings) == EXPECTED_ELIGIBLE, "Round5b report section count mismatch")
    conclusion_pattern = re.compile(
        r"(?m)^- 结论：\*\*(ACCEPT|SUSPECT|REJECT)\*\*[ \t]*$"
    )
    risk_pattern = re.compile(r"(?m)^- risk_codes:\s*(.+?)\s*$")
    reason_pattern = re.compile(r"(?m)^- 理由：(.+?)\s*$")
    sections: dict[str, dict[str, Any]] = {}
    for index, (heading, decision) in enumerate(zip(headings, decisions)):
        ordinal = int(heading.group(1))
        source_id = heading.group(2)
        _require(
            ordinal == index + 1 and source_id == decision["source_id"],
            f"Round5b report order mismatch: {source_id}",
        )
        section_end = (
            headings[index + 1].start()
            if index + 1 < len(headings)
            else len(text)
        )
        trailing_heading = re.search(r"(?m)^##\s+", text[heading.end():section_end])
        if trailing_heading is not None:
            section_end = heading.end() + trailing_heading.start()
        section = text[heading.start():section_end]
        conclusions = conclusion_pattern.findall(section)
        _require(
            conclusions == [decision["verdict"]],
            f"Round5b report verdict mismatch: {source_id}",
        )
        risks = risk_pattern.findall(section)
        _require(len(risks) == 1, f"Round5b report risk line missing: {source_id}")
        report_risks = (
            [] if risks[0].strip() == "none" else [item.strip() for item in risks[0].split(",")]
        )
        _require(
            report_risks == decision["risk_codes"],
            f"Round5b report risk mismatch: {source_id}",
        )
        reasons = reason_pattern.findall(section)
        _require(len(reasons) == 1, f"Round5b report reason missing: {source_id}")
        _require(
            f"- target_role: {decision['target_role']}" in section,
            f"Round5b report target-role mismatch: {source_id}",
        )
        _require(
            f"- proposed_disposition: {decision['proposed_disposition']}" in section,
            f"Round5b report disposition mismatch: {source_id}",
        )
        sections[source_id] = {
            "path": _relative(report_path, root),
            "sha256": sha256_bytes(text.encode("utf-8")),
            "ordinal": ordinal,
            "start_char": heading.start(),
            "end_char": section_end,
            "excerpt": section,
            "excerpt_sha256": sha256_text(section),
            "reason": reasons[0].strip(),
            "risk_codes": report_risks,
        }
    _require(set(sections) == {item["source_id"] for item in decisions}, "Round5b report coverage mismatch")
    return sections


def _load_semantic_audit(
    root: Path,
    audit_path: Path,
    report_path: Path,
    proposals: list[dict[str, Any]],
    eligible_ids: set[str],
    feature_ids: list[str],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    audit = read_json(audit_path)
    expected_fields = {
        "audit_counts",
        "audit_report",
        "audit_version",
        "binding_status",
        "blocked_count",
        "blocked_source_ids",
        "candidate_counts",
        "decision_ledger_sha256",
        "decisions",
        "eligible_source_id_count",
        "feature_matrix",
        "finalizer_active",
        "finalizer_consumable_source_ids",
        "finalizer_policy",
        "not_feature_counts",
        "review_validation_ledger",
        "risk_code_catalog",
        "schema",
        "sealed",
        "source_proposals",
        "target_role_counts",
    }
    _expected_keys(audit, expected_fields, "Round5b semantic audit")
    _require(
        audit["schema"] == ROUND5B_SEMANTIC_AUDIT_SCHEMA,
        "Round5b semantic audit schema mismatch",
    )
    _require(
        audit["sealed"] is True and audit["binding_status"] == "sealed",
        "Round5b semantic audit is not sealed",
    )
    _require(audit["finalizer_active"] is True, "Round5b semantic finalizer is inactive")
    _require(
        audit["finalizer_policy"]
        == {
            "active": True,
            "block_verdicts": ["SUSPECT", "REJECT"],
            "consume_rule": "verdict == ACCEPT",
            "consumes_verdicts": ["ACCEPT"],
        },
        "Round5b semantic finalizer policy mismatch",
    )
    _require(
        audit["eligible_source_id_count"] == EXPECTED_ELIGIBLE,
        "Round5b semantic eligible count mismatch",
    )
    _require(
        audit["audit_report"]
        == {
            "path": _relative(report_path, root),
            "sha256": FROZEN_INPUT_HASHES["round5b_semantic_report"][1],
        },
        "Round5b semantic report binding mismatch",
    )
    _require(
        audit["source_proposals"]
        == {
            "path": FROZEN_INPUT_HASHES["round5b_source_proposals"][0],
            "sha256": FROZEN_INPUT_HASHES["round5b_source_proposals"][1],
        },
        "Round5b semantic proposal binding mismatch",
    )
    _require(
        audit["feature_matrix"]
        == {
            "path": FROZEN_INPUT_HASHES["round5b_feature_matrix"][0],
            "sha256": FROZEN_INPUT_HASHES["round5b_feature_matrix"][1],
        },
        "Round5b semantic matrix binding mismatch",
    )
    _require(
        audit["review_validation_ledger"]
        == {
            "path": FROZEN_INPUT_HASHES["round5b_review_validation"][0],
            "sha256": FROZEN_INPUT_HASHES["round5b_review_validation"][1],
            "internal_ledger_sha256": FROZEN_INTERNAL_HASHES["round5b_review_validation"],
        },
        "Round5b semantic validation-ledger binding mismatch",
    )
    _require(
        audit["decision_ledger_sha256"]
        == FROZEN_INTERNAL_HASHES["round5b_semantic_decision_ledger"],
        "Round5b semantic decision-ledger pin mismatch",
    )
    _require(
        audit["decision_ledger_sha256"]
        == sha256_text(
            canonical_json(
                {"audit_version": audit["audit_version"], "decisions": audit["decisions"]}
            )
        ),
        "Round5b semantic decision-ledger hash mismatch",
    )
    proposals_by_id = {row["source_id"]: row for row in proposals}
    eligible_proposals = [row for row in proposals if row["eligible"] is True]
    decisions = audit["decisions"]
    _require(
        isinstance(decisions, list) and len(decisions) == EXPECTED_ELIGIBLE,
        "Round5b semantic decision count mismatch",
    )
    _require(
        [item.get("source_id") for item in decisions]
        == [row["source_id"] for row in eligible_proposals],
        "Round5b semantic decision order/coverage mismatch",
    )
    risk_catalog = audit["risk_code_catalog"]
    by_source: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        _expected_keys(decision, SEMANTIC_DECISION_FIELDS, "Round5b semantic decision")
        source_id = decision["source_id"]
        _require(source_id in eligible_ids, f"unknown semantic source: {source_id}")
        _require(source_id not in by_source, f"duplicate semantic source: {source_id}")
        proposal = proposals_by_id[source_id]
        _require(
            decision["audit_report_path"]
            == _relative(report_path, root),
            f"semantic report path mismatch: {source_id}",
        )
        _require(
            decision["audit_report_sha256"]
            == FROZEN_INPUT_HASHES["round5b_semantic_report"][1],
            f"semantic report hash mismatch: {source_id}",
        )
        _require(
            decision["proposal_sha256"] == proposal["proposal_sha256"],
            f"semantic proposal hash mismatch: {source_id}",
        )
        _require(
            decision["proposed_disposition"] == proposal["proposed_disposition"],
            f"semantic disposition mismatch: {source_id}",
        )
        _require(
            decision["target_role"] == proposal["target_role"],
            f"semantic target role mismatch: {source_id}",
        )
        _require(
            decision["proposed_feature_ids"] == proposal["supported_feature_ids"],
            f"semantic proposed feature mismatch: {source_id}",
        )
        _require(
            decision["not_supported_feature_ids"]
            == proposal["not_supported_feature_ids"],
            f"semantic not-supported feature mismatch: {source_id}",
        )
        feature_audit = decision["feature_audit"]
        _require(
            isinstance(feature_audit, list) and len(feature_audit) == 7,
            f"semantic feature audit count mismatch: {source_id}",
        )
        _require(
            [item.get("feature_id") for item in feature_audit] == feature_ids,
            f"semantic feature audit order mismatch: {source_id}",
        )
        audit_by_feature: dict[str, dict[str, Any]] = {}
        for item in feature_audit:
            _expected_keys(
                item,
                {"audit_verdict", "feature_id", "proposal_verdict"},
                f"semantic feature audit {source_id}",
            )
            fid = item["feature_id"]
            _require(
                item["proposal_verdict"] == proposal["feature_verdicts"][fid],
                f"semantic proposal verdict mismatch: {source_id}/{fid}",
            )
            _require(
                item["audit_verdict"] in AUDIT_FEATURE_VERDICTS,
                f"semantic feature verdict invalid: {source_id}/{fid}",
            )
            audit_by_feature[fid] = item
        verdict = decision["verdict"]
        _require(verdict in SEMANTIC_VERDICTS, f"invalid semantic verdict: {source_id}")
        _require(
            decision["finalizer_consumable"] is (verdict == "ACCEPT"),
            f"semantic consume flag mismatch: {source_id}",
        )
        risks = decision["risk_codes"]
        _require(
            isinstance(risks, list)
            and risks
            and len(risks) == len(set(risks)),
            f"semantic risk list invalid: {source_id}",
        )
        _require(set(risks) <= set(risk_catalog), f"unknown semantic risk: {source_id}")
        blocking = any(risk_catalog[code].get("blocking") is True for code in risks)
        if verdict == "ACCEPT":
            _require(not blocking, f"ACCEPT has blocking risk: {source_id}")
            if decision["proposed_disposition"] == "candidate":
                accepted = set(decision["proposed_feature_ids"])
                for fid in feature_ids:
                    expected = (
                        "confirmed_supported"
                        if fid in accepted
                        else "confirmed_not_supported"
                    )
                    _require(
                        audit_by_feature[fid]["audit_verdict"] == expected,
                        f"ACCEPT candidate feature audit mismatch: {source_id}/{fid}",
                    )
            else:
                _require(
                    all(
                        item["audit_verdict"] == "confirmed_not_supported"
                        for item in feature_audit
                    ),
                    f"ACCEPT not-feature feature audit mismatch: {source_id}",
                )
        else:
            _require(blocking, f"blocked semantic decision lacks blocking risk: {source_id}")
        enriched = copy.deepcopy(decision)
        enriched["decision_sha256"] = sha256_text(canonical_json(decision))
        enriched["semantic_audit_file_sha256"] = FROZEN_INPUT_HASHES["round5b_semantic_audit"][1]
        by_source[source_id] = enriched
    _require(set(by_source) == eligible_ids, "Round5b semantic coverage mismatch")
    total = Counter(item["verdict"] for item in decisions)
    candidate = Counter(
        item["verdict"]
        for item in decisions
        if item["proposed_disposition"] == "candidate"
    )
    not_feature = Counter(
        item["verdict"]
        for item in decisions
        if item["proposed_disposition"] == "not_feature_with_reason"
    )
    _require(
        total
        == {"ACCEPT": EXPECTED_ACCEPT, "SUSPECT": EXPECTED_SUSPECT, "REJECT": EXPECTED_REJECT},
        "Round5b semantic verdict counts mismatch",
    )
    _require(
        dict(candidate)
        == {"ACCEPT": EXPECTED_CANDIDATE_ACCEPT, "SUSPECT": 4},
        "Round5b candidate semantic counts mismatch",
    )
    _require(
        dict(not_feature)
        == {"ACCEPT": EXPECTED_NOT_FEATURE_ACCEPT, "SUSPECT": 23, "REJECT": EXPECTED_REJECT},
        "Round5b not-feature semantic counts mismatch",
    )
    expected_audit_counts = {
        "ACCEPT": EXPECTED_ACCEPT,
        "SUSPECT": EXPECTED_SUSPECT,
        "REJECT": EXPECTED_REJECT,
        "blocked": EXPECTED_SEMANTIC_BLOCKED,
    }
    _require(audit["audit_counts"] == expected_audit_counts, "Round5b audit counts mismatch")
    _require(
        audit["candidate_counts"]
        == {"ACCEPT": EXPECTED_CANDIDATE_ACCEPT, "SUSPECT": 4, "REJECT": 0},
        "Round5b candidate counts mismatch",
    )
    _require(
        audit["not_feature_counts"]
        == {"ACCEPT": EXPECTED_NOT_FEATURE_ACCEPT, "SUSPECT": 23, "REJECT": EXPECTED_REJECT},
        "Round5b not-feature counts mismatch",
    )
    accepted_ids = [item["source_id"] for item in decisions if item["verdict"] == "ACCEPT"]
    blocked_ids = [item["source_id"] for item in decisions if item["verdict"] != "ACCEPT"]
    _require(
        audit["finalizer_consumable_source_ids"] == accepted_ids,
        "Round5b semantic consumable ID order mismatch",
    )
    _require(
        audit["blocked_source_ids"] == blocked_ids,
        "Round5b semantic blocked ID order mismatch",
    )
    _require(
        audit["blocked_count"] == len(blocked_ids) == EXPECTED_SEMANTIC_BLOCKED,
        "Round5b semantic blocked count mismatch",
    )
    _require(
        audit["target_role_counts"]
        == dict(sorted(Counter(row["target_role"] for row in eligible_proposals).items())),
        "Round5b semantic target-role counts mismatch",
    )
    sections = _parse_semantic_report(root, report_path, decisions)
    for source_id, decision in by_source.items():
        decision["report_section"] = sections[source_id]
    return audit, by_source


def _context_evidence(package: dict[str, Any]) -> dict[str, Any]:
    views = package.get("views", {})
    _require(set(views) == {"local", "section"}, f"Round5b package views invalid: {package.get('source_id')}")
    return {
        "source_file": package["source_file"],
        "source_file_sha256": package["source_file_sha256"],
        "package_sha256": package["package_sha256"],
        "target_role": package["target_role"],
        "dependency_flags": copy.deepcopy(package["dependency_flags"]),
        "section_path": copy.deepcopy(package["section_path"]),
        "target": copy.deepcopy(package["target"]),
        "views": copy.deepcopy(views),
        "previous_unit": copy.deepcopy(package.get("previous_unit")),
        "next_unit": copy.deepcopy(package.get("next_unit")),
    }


def _review_evidence(
    reviews: dict[str, dict[str, Any]],
    review_hashes: dict[str, str],
) -> dict[str, Any]:
    return {
        slot: {
            "file_sha256": review_hashes[slot],
            "review_record_sha256": sha256_text(canonical_json(reviews[slot])),
            "decision_sha256": reviews[slot]["decision_sha256"],
            "row": copy.deepcopy(reviews[slot]),
        }
        for slot in REVIEWER_SLOTS
    }


def _normalization_evidence(
    ledger: dict[str, Any],
    receipt: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema": ledger["schema"],
        "version": ledger["version"],
        "path": FROZEN_INPUT_HASHES["round5b_review_normalization"][0],
        "sha256": FROZEN_INPUT_HASHES["round5b_review_normalization"][1],
        "ledger_sha256": ledger["ledger_sha256"],
        "original_sha256": ledger["original"]["sha256"],
        "normalized_sha256": ledger["normalized"]["sha256"],
        "row_count": ledger["normalized"]["row_count"],
        "hash_scope_change": copy.deepcopy(ledger["hash_scope_change"]),
        "unchanged_checks": copy.deepcopy(ledger["unchanged_checks"]),
        "source_row_receipt": copy.deepcopy(receipt),
    }


def _semantic_evidence(decision: dict[str, Any] | None) -> dict[str, Any] | None:
    if decision is None:
        return None
    return {
        "path": FROZEN_INPUT_HASHES["round5b_semantic_audit"][0],
        "file_sha256": FROZEN_INPUT_HASHES["round5b_semantic_audit"][1],
        "decision_ledger_sha256": FROZEN_INTERNAL_HASHES["round5b_semantic_decision_ledger"],
        "decision": copy.deepcopy(decision),
        "decision_sha256": decision["decision_sha256"],
        "report_section": copy.deepcopy(decision["report_section"]),
    }


def _accepted_feature_evidence(
    proposal: dict[str, Any],
    matrix_row: dict[str, Any],
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    accepted_feature_ids = list(proposal["supported_feature_ids"])
    feature_by_id = {
        feature["feature_id"]: feature for feature in matrix_row["features"]
    }
    accepted: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for feature_id in accepted_feature_ids:
        feature = feature_by_id.get(feature_id)
        _require(
            feature is not None and feature["final_verdict"] == "supported",
            f"accepted feature is not supported in matrix: {proposal['source_id']}/{feature_id}",
        )
        reviewers = feature.get("reviewers", {})
        evidence_by_slot = feature.get("supported_evidence", {})
        proposal_evidence = proposal.get("supported_evidence", {}).get(feature_id, {})
        _require(
            set(reviewers) == set(REVIEWER_SLOTS)
            and set(evidence_by_slot) == set(REVIEWER_SLOTS),
            "accepted feature reviewer coverage mismatch: "
            f"{proposal['source_id']}/{feature_id}",
        )
        _require(
            proposal_evidence == evidence_by_slot,
            "accepted feature proposal/matrix evidence mismatch: "
            f"{proposal['source_id']}/{feature_id}",
        )
        for slot in REVIEWER_SLOTS:
            reviewer = reviewers[slot]
            slot_evidence = evidence_by_slot[slot]
            _require(
                reviewer.get("verdict") == "supported"
                and reviewer.get("decision", {}).get("verdict") == "supported",
                "accepted feature reviewer verdict mismatch: "
                f"{proposal['source_id']}/{feature_id}/{slot}",
            )
            _require(
                isinstance(slot_evidence, list) and bool(slot_evidence),
                "accepted feature evidence is empty: "
                f"{proposal['source_id']}/{feature_id}/{slot}",
            )
            _require(
                reviewer.get("evidence") == proposal_evidence[slot],
                "accepted feature reviewer evidence mismatch: "
                f"{proposal['source_id']}/{feature_id}/{slot}",
            )
        accepted[feature_id] = copy.deepcopy(evidence_by_slot)
    _require(
        set(accepted) == set(accepted_feature_ids),
        f"accepted feature evidence coverage mismatch: {proposal['source_id']}",
    )
    return accepted


def _reviewed_evidence(
    *,
    source_id: str,
    baseline: dict[str, Any],
    category: str,
    status: str,
    final_disposition: str,
    proposal: dict[str, Any],
    matrix_row: dict[str, Any],
    package: dict[str, Any],
    reviews: dict[str, dict[str, Any]],
    review_hashes: dict[str, str],
    normalization_ledger: dict[str, Any],
    normalization_receipt: dict[str, Any],
    semantic_decision: dict[str, Any] | None,
    reason: str,
) -> dict[str, Any]:
    accepted_feature_ids = (
        list(proposal["supported_feature_ids"])
        if final_disposition == "candidate"
        else []
    )
    accepted_evidence = (
        _accepted_feature_evidence(proposal, matrix_row)
        if accepted_feature_ids
        else {}
    )
    evidence: dict[str, Any] = {
        "schema": ROUND5B_EVIDENCE_SCHEMA,
        "version": ROUND5B_FINALIZE_VERSION,
        "source_id": source_id,
        "category": category,
        "round5b_reviewed": True,
        "status": status,
        "final_disposition": final_disposition,
        "accepted_feature_ids": accepted_feature_ids,
        "reason": reason,
        "baseline_adjudication_sha256": baseline["adjudication_sha256"],
        "package_sha256": package["package_sha256"],
        "proposal_sha256": proposal["proposal_sha256"],
        "target_context": _context_evidence(package),
        "source_proposal": copy.deepcopy(proposal),
        "feature_matrix": copy.deepcopy(matrix_row),
        "reviews": _review_evidence(reviews, review_hashes),
        "normalization_ledger": _normalization_evidence(
            normalization_ledger, normalization_receipt
        ),
        "semantic_audit": _semantic_evidence(semantic_decision),
    }
    if accepted_feature_ids:
        evidence["accepted_feature_evidence"] = accepted_evidence
    if final_disposition == "not_feature_with_reason":
        evidence["not_feature_reason"] = proposal["not_feature_reason"]
    evidence["round5b_evidence_sha256"] = ""
    evidence["round5b_evidence_sha256"] = sha_without(
        evidence, "round5b_evidence_sha256"
    )
    return evidence


def _preserved_evidence(baseline: dict[str, Any]) -> dict[str, Any]:
    evidence: dict[str, Any] = {
        "schema": ROUND5B_EVIDENCE_SCHEMA,
        "version": ROUND5B_FINALIZE_VERSION,
        "source_id": baseline["source_id"],
        "category": "preserved_round5_resolved",
        "round5b_reviewed": False,
        "status": "resolved",
        "final_disposition": baseline["final_disposition"],
        "baseline_adjudication_sha256": baseline["adjudication_sha256"],
        "reason": "Round5 resolved record preserved; Round5b did not reopen it.",
        "round5b_evidence_sha256": "",
    }
    evidence["round5b_evidence_sha256"] = sha_without(
        evidence, "round5b_evidence_sha256"
    )
    return evidence


def _promoted_record(
    baseline: dict[str, Any],
    evidence: dict[str, Any],
    proposal: dict[str, Any],
    semantic_decision: dict[str, Any],
) -> dict[str, Any]:
    record = copy.deepcopy(baseline)
    accepted_feature_ids = (
        list(proposal["supported_feature_ids"])
        if proposal["proposed_disposition"] == "candidate"
        else []
    )
    model_versions = sorted(
        {
            evidence["reviews"][slot]["row"]["model_version"]
            for slot in REVIEWER_SLOTS
        }
    )
    record.update(
        {
            "status": "resolved",
            "agreement": True,
            "difference_type": "none",
            "final_disposition": proposal["proposed_disposition"],
            "round": 5,
            "round5b_status": "resolved",
            "round5b_outcome": "promoted_round5b_semantic_accept",
            "round5b_reviewed": True,
            "round5b_semantic_audit_verdict": semantic_decision["verdict"],
            "round5b_semantic_audit_sha256": FROZEN_INPUT_HASHES["round5b_semantic_audit"][1],
            "round5b_semantic_decision_ledger_sha256": FROZEN_INTERNAL_HASHES["round5b_semantic_decision_ledger"],
            "round5b_semantic_decision_sha256": semantic_decision["decision_sha256"],
            "round5b_proposal_sha256": proposal["proposal_sha256"],
            "round5b_accepted_feature_ids": accepted_feature_ids,
            "round5b_evidence": copy.deepcopy(evidence),
            "round5b_evidence_sha256": evidence["round5b_evidence_sha256"],
            "round5b_context_manifest_sha256": FROZEN_INTERNAL_HASHES["round5b_context_manifest"],
            "round5b_feature_matrix_sha256": FROZEN_INPUT_HASHES["round5b_feature_matrix"][1],
            "round5b_review_validation_sha256": FROZEN_INPUT_HASHES["round5b_review_validation"][1],
            "round5b_review_validation_ledger_sha256": FROZEN_INTERNAL_HASHES["round5b_review_validation"],
            "round5b_review_normalization_sha256": FROZEN_INPUT_HASHES["round5b_review_normalization"][1],
            "round5b_review_normalization_ledger_sha256": FROZEN_INTERNAL_HASHES["round5b_review_normalization"],
            "round5b_model_versions": model_versions,
            "resolver_kind": "round5b_semantic_accept_finalizer",
            "resolver_agent_run_id": (
                "round5b-finalizer-"
                + FROZEN_INTERNAL_HASHES["round5b_semantic_decision_ledger"][:16]
            ),
            "resolver_context_id": ROUND5B_REVIEW_CONTRACT_ID,
            "resolution": (
                "Round5b 三审按统一 full-row hash 校验，七特征状态与 sealed semantic audit 均为 ACCEPT；"
                f"以 {proposal['proposed_disposition']} 晋升。"
            ),
            "adjudication_sha256": "",
        }
    )
    if proposal["proposed_disposition"] == "candidate":
        record["accepted_feature_ids"] = accepted_feature_ids
    else:
        record["not_feature_reason"] = proposal["not_feature_reason"]
    record["adjudication_sha256"] = sha_without(record, "adjudication_sha256")
    return record


def _input_hashes(
    root: Path,
    input_paths: dict[str, Path],
) -> dict[str, Any]:
    counts = {
        "round5_adjudication": EXPECTED_COVERAGE,
        "round5b_context_packages": EXPECTED_BASELINE_HOLD,
        "round5b_input_a": EXPECTED_BASELINE_HOLD,
        "round5b_input_b": EXPECTED_BASELINE_HOLD,
        "round5b_input_c": EXPECTED_BASELINE_HOLD,
        "round5b_review_a": EXPECTED_BASELINE_HOLD,
        "round5b_review_b": EXPECTED_BASELINE_HOLD,
        "round5b_review_c": EXPECTED_BASELINE_HOLD,
        "round5b_source_proposals": EXPECTED_BASELINE_HOLD,
        "round5b_feature_matrix": EXPECTED_BASELINE_HOLD,
        "round5b_review_normalization": EXPECTED_BASELINE_HOLD,
        "round5b_semantic_audit": EXPECTED_ELIGIBLE,
        "round5b_semantic_report": EXPECTED_ELIGIBLE,
    }
    files = {
        label: _file_binding(root, input_paths[label], count=counts.get(label))
        for label in FROZEN_INPUT_HASHES
    }
    files["round5b_context_manifest"]["manifest_sha256"] = FROZEN_INTERNAL_HASHES[
        "round5b_context_manifest"
    ]
    files["round5b_review_validation"]["ledger_sha256"] = FROZEN_INTERNAL_HASHES[
        "round5b_review_validation"
    ]
    files["round5b_review_normalization"]["ledger_sha256"] = FROZEN_INTERNAL_HASHES[
        "round5b_review_normalization"
    ]
    files["round5b_semantic_audit"]["decision_ledger_sha256"] = FROZEN_INTERNAL_HASHES[
        "round5b_semantic_decision_ledger"
    ]
    files["round5b_semantic_report"]["section_count"] = EXPECTED_ELIGIBLE
    files["finalizer_implementation"] = {
        "path": _relative(Path(__file__), root),
        "sha256": FROZEN_IMPLEMENTATION_SHA256,
    }
    return files


def _verify_output_hash(name: str, content: bytes) -> None:
    expected = FROZEN_OUTPUT_HASHES[name]
    if expected == "__PENDING__":
        return
    actual = sha256_bytes(content)
    _require(
        actual == expected,
        f"frozen Round5b output hash mismatch: {name} expected={expected} actual={actual}",
    )


def build_round5b_finalization(
    root: Path,
    *,
    round5_adjudication_path: Path | None = None,
    round5b_context_dir: Path | None = None,
    reviews_dir: Path | None = None,
    normalization_ledger_path: Path | None = None,
    semantic_audit_path: Path | None = None,
    semantic_report_path: Path | None = None,
) -> Round5BFinalizeBundle:
    root = root.resolve()
    round5_adjudication_path = (
        round5_adjudication_path or root / DEFAULT_ROUND5_ADJUDICATION
    ).resolve()
    round5b_context_dir = (round5b_context_dir or root / DEFAULT_ROUND5B_CONTEXT).resolve()
    reviews_dir = (reviews_dir or round5b_context_dir / "reviews").resolve()
    normalization_ledger_path = (
        normalization_ledger_path or root / DEFAULT_NORMALIZATION_LEDGER
    ).resolve()
    semantic_audit_path = (semantic_audit_path or root / DEFAULT_SEMANTIC_AUDIT).resolve()
    semantic_report_path = (
        semantic_report_path or root / DEFAULT_SEMANTIC_REPORT
    ).resolve()
    input_paths = {
        "round5_adjudication": round5_adjudication_path,
        "round5b_context_manifest": round5b_context_dir / "manifest.json",
        "round5b_context_packages": round5b_context_dir / "context_packages.jsonl",
        "round5b_input_a": round5b_context_dir / "inputs_agent_a.jsonl",
        "round5b_input_b": round5b_context_dir / "inputs_agent_b.jsonl",
        "round5b_input_c": round5b_context_dir / "inputs_agent_c.jsonl",
        "round5b_review_a": reviews_dir / "reviews_agent_a.jsonl",
        "round5b_review_b": reviews_dir / "reviews_agent_b.jsonl",
        "round5b_review_c": reviews_dir / "reviews_agent_c.jsonl",
        "round5b_review_contract": round5b_context_dir / "review_contract.json",
        "round5b_review_schema": round5b_context_dir / "review_output.schema.json",
        "round5b_review_prompt": round5b_context_dir / "review_prompt.md",
        "round5b_source_proposals": round5b_context_dir / "round5b_source_proposals.jsonl",
        "round5b_feature_matrix": round5b_context_dir / "round5b_feature_matrix.jsonl",
        "round5b_review_validation": round5b_context_dir / "round5b_review_validation.json",
        "round5b_review_normalization": normalization_ledger_path,
        "round5b_semantic_audit": semantic_audit_path,
        "round5b_semantic_report": semantic_report_path,
    }
    _verify_implementation_hash()
    _verify_frozen_inputs(root, input_paths)
    try:
        validate_round5b_context_artifacts(root, round5b_context_dir)
        validate_round5b_aggregation_artifacts(root, round5b_context_dir, reviews_dir)
    except (Round5BError, Round5Error, Round4Error) as exc:
        raise Round5BFinalizeError(exc.errors) from exc

    baseline = read_jsonl(round5_adjudication_path)
    _require(len(baseline) == EXPECTED_COVERAGE, "Round5 baseline count must be 428")
    baseline_by = {row["source_id"]: row for row in baseline}
    _require(len(baseline_by) == EXPECTED_COVERAGE, "Round5 baseline has duplicate source IDs")
    _require(
        Counter(row["status"] for row in baseline)
        == {"resolved": EXPECTED_BASELINE_RESOLVED, "hold": EXPECTED_BASELINE_HOLD},
        "Round5 baseline status counts mismatch",
    )
    _require(
        all(row.get("adjudication_sha256") == sha_without(row, "adjudication_sha256") for row in baseline),
        "Round5 baseline adjudication hash mismatch",
    )

    proposals = read_jsonl(input_paths["round5b_source_proposals"])
    _require(len(proposals) == EXPECTED_BASELINE_HOLD, "Round5b proposal count mismatch")
    proposal_by = {row["source_id"]: row for row in proposals}
    _require(len(proposal_by) == len(proposals), "Round5b proposal duplicate source")
    selected_ids = set(proposal_by)
    _require(
        selected_ids
        == {row["source_id"] for row in baseline if row["status"] == "hold"},
        "Round5b proposal set differs from Round5 hold set",
    )
    for source_id, proposal in proposal_by.items():
        _expected_keys(proposal, PROPOSAL_FIELDS, f"Round5b proposal {source_id}")
        _require(
            proposal["proposal_sha256"] == sha_without(proposal, "proposal_sha256"),
            f"Round5b proposal row hash mismatch: {source_id}",
        )
        _require(
            isinstance(proposal["feature_verdicts"], dict)
            and len(proposal["feature_verdicts"]) == 7,
            f"Round5b proposal feature count invalid: {source_id}",
        )
    eligible = [row for row in proposals if row["eligible"] is True]
    non_eligible = [row for row in proposals if row["eligible"] is False]
    eligible_ids = {row["source_id"] for row in eligible}
    _require(len(eligible) == EXPECTED_ELIGIBLE, "Round5b eligible count mismatch")
    _require(len(non_eligible) == EXPECTED_NON_ELIGIBLE_HOLD, "Round5b non-eligible count mismatch")
    _require(
        Counter(row["proposed_disposition"] for row in eligible)
        == {
            "candidate": EXPECTED_CANDIDATE_PROPOSALS,
            "not_feature_with_reason": EXPECTED_NOT_FEATURE_PROPOSALS,
        },
        "Round5b eligible disposition counts mismatch",
    )
    _require(
        all(
            row["proposal"] == "eligible_for_separate_finalization"
            and row["proposed_disposition"] in {"candidate", "not_feature_with_reason"}
            for row in eligible
        ),
        "Round5b eligible proposal state mismatch",
    )
    _require(
        all(
            row["proposal"] == "remain_hold"
            and row["proposed_disposition"] == "hold"
            for row in non_eligible
        ),
        "Round5b non-eligible proposal state mismatch",
    )

    contract = read_json(input_paths["round5b_review_contract"])
    feature_defs = contract.get("feature_definitions")
    _require(isinstance(feature_defs, list) and len(feature_defs) == 7, "Round5b feature definition count mismatch")
    feature_ids = [item["feature_id"] for item in feature_defs]
    _require(len(set(feature_ids)) == 7, "Round5b feature definition duplicate")
    for proposal in proposals:
        _require(
            set(proposal["feature_verdicts"]) == set(feature_ids),
            f"Round5b proposal feature coverage mismatch: {proposal['source_id']}",
        )
        if proposal["eligible"] is True:
            _require(
                all(value in {"supported", "not_supported"} for value in proposal["feature_verdicts"].values()),
                f"Round5b eligible proposal is not closed: {proposal['source_id']}",
            )
            supported = set(proposal["supported_feature_ids"])
            not_supported = set(proposal["not_supported_feature_ids"])
            _require(
                supported
                == {fid for fid, value in proposal["feature_verdicts"].items() if value == "supported"},
                f"Round5b supported feature list mismatch: {proposal['source_id']}",
            )
            _require(
                not_supported
                == {fid for fid, value in proposal["feature_verdicts"].items() if value == "not_supported"},
                f"Round5b not-supported feature list mismatch: {proposal['source_id']}",
            )
            if proposal["proposed_disposition"] == "candidate":
                _require(bool(supported), f"candidate has no accepted feature: {proposal['source_id']}")
            else:
                _require(not supported, f"not-feature proposal supports features: {proposal['source_id']}")
                _require(bool(proposal["not_feature_reason"]), f"not-feature reason missing: {proposal['source_id']}")

    matrix = read_jsonl(input_paths["round5b_feature_matrix"])
    _require(len(matrix) == EXPECTED_BASELINE_HOLD, "Round5b feature matrix count mismatch")
    matrix_by = {row["source_id"]: row for row in matrix}
    _require(set(matrix_by) == selected_ids, "Round5b matrix coverage mismatch")
    for source_id, row in matrix_by.items():
        _expected_keys(row, MATRIX_FIELDS, f"Round5b matrix {source_id}")
        _require(
            row["matrix_row_sha256"] == sha_without(row, "matrix_row_sha256"),
            f"Round5b matrix row hash mismatch: {source_id}",
        )
        _require(len(row["features"]) == 7, f"Round5b matrix feature count mismatch: {source_id}")
        _require(
            {feature["feature_id"] for feature in row["features"]} == set(feature_ids),
            f"Round5b matrix feature coverage mismatch: {source_id}",
        )
        _require(
            set(row["fixed_feature_verdicts"]).isdisjoint(row["open_feature_ids"]),
            f"Round5b fixed/open overlap: {source_id}",
        )
        _require(
            set(row["fixed_feature_verdicts"]) | set(row["open_feature_ids"])
            == set(feature_ids),
            f"Round5b fixed/open coverage mismatch: {source_id}",
        )
        _require(
            {
                feature["feature_id"]: feature["final_verdict"]
                for feature in row["features"]
            }
            == proposal_by[source_id]["feature_verdicts"],
            f"Round5b matrix/proposal verdict mismatch: {source_id}",
        )
        for feature in row["features"]:
            if feature["feature_id"] in row["open_feature_ids"]:
                _require(
                    set(feature["reviewers"]) == set(REVIEWER_SLOTS),
                    "Round5b matrix reviewer coverage mismatch: "
                    f"{source_id}/{feature['feature_id']}",
                )
            else:
                if feature["final_verdict"] == "supported":
                    _require(
                        set(feature["reviewers"]) == set(REVIEWER_SLOTS)
                        and set(feature["supported_evidence"]) == set(REVIEWER_SLOTS),
                        "Round5b fixed supported cell lacks reviewer evidence: "
                        f"{source_id}/{feature['feature_id']}",
                    )
                else:
                    _require(
                        feature["reviewers"] == {},
                        "Round5b fixed non-supported cell unexpectedly has reviewers: "
                        f"{source_id}/{feature['feature_id']}",
                    )

    inputs_by_slot: dict[str, dict[str, dict[str, Any]]] = {}
    prompt_sha = FROZEN_INPUT_HASHES["round5b_review_prompt"][1]
    for slot, input_label in zip(REVIEWER_SLOTS, ("round5b_input_a", "round5b_input_b", "round5b_input_c")):
        rows = read_jsonl(input_paths[input_label])
        _require(len(rows) == EXPECTED_BASELINE_HOLD, f"Round5b input count mismatch: {slot}")
        slot_by = {row["package"]["source_id"]: row for row in rows}
        _require(set(slot_by) == selected_ids, f"Round5b input coverage mismatch: {slot}")
        for source_id, envelope in slot_by.items():
            _require(envelope["reviewer_slot"] == slot, f"Round5b input slot mismatch: {slot}/{source_id}")
            _require(envelope["input_sha256"] == sha_without(envelope, "input_sha256"), f"Round5b input row hash mismatch: {slot}/{source_id}")
            _require(
                envelope["open_feature_ids"] == matrix_by[source_id]["open_feature_ids"],
                f"Round5b input open-cell mismatch: {slot}/{source_id}",
            )
            _require(
                envelope["fixed_feature_verdicts"]
                == matrix_by[source_id]["fixed_feature_verdicts"],
                f"Round5b input fixed-cell mismatch: {slot}/{source_id}",
            )
        inputs_by_slot[slot] = slot_by

    packages = {row["source_id"]: row for row in read_jsonl(input_paths["round5b_context_packages"])}
    _require(set(packages) == selected_ids, "Round5b package coverage mismatch")
    for source_id, package in packages.items():
        _require(package["source_id"] == source_id, f"Round5b package source mismatch: {source_id}")
        _require(set(package["views"]) == {"local", "section"}, f"Round5b package views mismatch: {source_id}")
        _require(
            package["target"]["source_id"] == source_id,
            f"Round5b package target mismatch: {source_id}",
        )
        for slot in REVIEWER_SLOTS:
            _require(
                inputs_by_slot[slot][source_id]["package"] == package,
                f"Round5b input package mismatch: {slot}/{source_id}",
            )

    review_hashes = {slot: ROUND5B_REVIEWS_SHA256[slot] for slot in REVIEWER_SLOTS}
    reviews: dict[str, dict[str, dict[str, Any]]] = {}
    for slot, review_label in zip(REVIEWER_SLOTS, ("round5b_review_a", "round5b_review_b", "round5b_review_c")):
        rows = read_jsonl(input_paths[review_label])
        _require(len(rows) == EXPECTED_BASELINE_HOLD, f"Round5b review count mismatch: {slot}")
        slot_by = {row["source_id"]: row for row in rows}
        _require(set(slot_by) == selected_ids, f"Round5b review coverage mismatch: {slot}")
        for source_id, review in slot_by.items():
            _expected_keys(review, REVIEW_FIELDS, f"Round5b review {slot}/{source_id}")
            _require(review["reviewer_slot"] == slot, f"Round5b review slot mismatch: {slot}/{source_id}")
            _require(
                review["input_sha256"] == inputs_by_slot[slot][source_id]["input_sha256"],
                f"Round5b review input hash mismatch: {slot}/{source_id}",
            )
            _require(review["package_sha256"] == packages[source_id]["package_sha256"], f"Round5b review package hash mismatch: {slot}/{source_id}")
            _require(review["prompt_sha256"] == prompt_sha, f"Round5b review prompt mismatch: {slot}/{source_id}")
            _require(review["decision_sha256"] == sha_without(review, "decision_sha256"), f"Round5b review full-row hash mismatch: {slot}/{source_id}")
            _require(
                [item.get("feature_id") for item in review["cell_decisions"]]
                == matrix_by[source_id]["open_feature_ids"],
                f"Round5b review cell coverage mismatch: {slot}/{source_id}",
            )
        reviews[slot] = slot_by

    normalization_ledger, normalization_by = _load_normalization_ledger(
        input_paths["round5b_review_normalization"], selected_ids
    )
    _require(
        read_json(input_paths["round5b_review_validation"])["ledger_sha256"]
        == FROZEN_INTERNAL_HASHES["round5b_review_validation"],
        "Round5b validation ledger hash mismatch",
    )
    _require(
        read_json(input_paths["round5b_context_manifest"])["manifest_sha256"]
        == FROZEN_INTERNAL_HASHES["round5b_context_manifest"],
        "Round5b context manifest internal hash mismatch",
    )

    semantic_audit, semantic_by = _load_semantic_audit(
        root,
        input_paths["round5b_semantic_audit"],
        input_paths["round5b_semantic_report"],
        proposals,
        eligible_ids,
        feature_ids,
    )
    accepted_ids = {
        source_id
        for source_id, decision in semantic_by.items()
        if decision["verdict"] == "ACCEPT"
    }
    blocked_ids = set(semantic_by) - accepted_ids
    _require(len(accepted_ids) == EXPECTED_PROMOTED, "Round5b promoted count mismatch")
    _require(len(blocked_ids) == EXPECTED_SEMANTIC_BLOCKED, "Round5b semantic blocked count mismatch")
    accepted_dispositions = Counter(
        proposal_by[source_id]["proposed_disposition"] for source_id in accepted_ids
    )
    _require(
        accepted_dispositions
        == {
            "candidate": EXPECTED_CANDIDATE_ACCEPT,
            "not_feature_with_reason": EXPECTED_NOT_FEATURE_ACCEPT,
        },
        "Round5b accepted disposition counts mismatch",
    )
    accepted_feature_sources: Counter[str] = Counter()
    for source_id in accepted_ids:
        proposal = proposal_by[source_id]
        if proposal["proposed_disposition"] != "candidate":
            continue
        feature_by_id = {
            feature["feature_id"]: feature
            for feature in matrix_by[source_id]["features"]
        }
        for feature_id in proposal["supported_feature_ids"]:
            feature = feature_by_id[feature_id]
            accepted_feature_sources[feature["source"]] += 1
    _require(
        sum(accepted_feature_sources.values()) == EXPECTED_ACCEPTED_FEATURES,
        "Round5b accepted feature count mismatch",
    )
    _require(
        accepted_feature_sources
        == {
            "fixed_round5_effective": EXPECTED_FIXED_SUPPORTED_ACCEPTED,
            "round5b_open_cell": EXPECTED_OPEN_SUPPORTED_ACCEPTED,
        },
        "Round5b accepted feature source counts mismatch",
    )

    final_rows: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    evidence_by_id: dict[str, dict[str, Any]] = {}
    preserved_rows: list[dict[str, Any]] = []
    promoted_rows: list[dict[str, Any]] = []
    remain_rows: list[dict[str, Any]] = []
    promoted_ids: set[str] = set()
    for baseline_row in baseline:
        source_id = baseline_row["source_id"]
        if baseline_row["status"] == "resolved":
            evidence = _preserved_evidence(baseline_row)
            final_rows.append(copy.deepcopy(baseline_row))
            preserved_rows.append(
                {
                    "source_id": source_id,
                    "status": "resolved",
                    "final_disposition": baseline_row["final_disposition"],
                    "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                    "round5b_reviewed": False,
                    "exact_record_copy": True,
                }
            )
        else:
            _require(source_id in selected_ids, f"Round5 hold lacks Round5b package: {source_id}")
            proposal = proposal_by[source_id]
            matrix_row = matrix_by[source_id]
            package = packages[source_id]
            review_rows = {slot: reviews[slot][source_id] for slot in REVIEWER_SLOTS}
            semantic = semantic_by.get(source_id)
            if source_id in accepted_ids:
                _require(semantic is not None, f"accepted source lacks semantic decision: {source_id}")
                disposition = proposal["proposed_disposition"]
                evidence = _reviewed_evidence(
                    source_id=source_id,
                    baseline=baseline_row,
                    category="promoted_round5b",
                    status="resolved",
                    final_disposition=disposition,
                    proposal=proposal,
                    matrix_row=matrix_row,
                    package=package,
                    reviews=review_rows,
                    review_hashes=review_hashes,
                    normalization_ledger=normalization_ledger,
                    normalization_receipt=normalization_by[source_id],
                    semantic_decision=semantic,
                    reason=semantic["report_section"]["reason"],
                )
                final_row = _promoted_record(
                    baseline_row, evidence, proposal, semantic
                )
                promoted_ids.add(source_id)
                promoted_rows.append(
                    {
                        "source_id": source_id,
                        "baseline_status": "hold",
                        "status": "resolved",
                        "final_disposition": disposition,
                        "accepted_feature_ids": list(proposal["supported_feature_ids"])
                        if disposition == "candidate"
                        else [],
                        "semantic_verdict": semantic["verdict"],
                        "proposal_sha256": proposal["proposal_sha256"],
                        "semantic_decision_sha256": semantic["decision_sha256"],
                        "round5b_evidence_sha256": evidence["round5b_evidence_sha256"],
                        "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                        "final_adjudication_sha256": final_row["adjudication_sha256"],
                    }
                )
                final_rows.append(final_row)
            else:
                hold_subtype = (
                    "semantic_blocked" if semantic is not None else "proposal_remain_hold"
                )
                reason = (
                    f"Round5b semantic audit {semantic['verdict']} blocks promotion"
                    if semantic is not None
                    else "Round5b source proposal remains hold"
                )
                evidence = _reviewed_evidence(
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
                    normalization_ledger=normalization_ledger,
                    normalization_receipt=normalization_by[source_id],
                    semantic_decision=semantic,
                    reason=reason,
                )
                evidence["hold_subtype"] = hold_subtype
                evidence["round5b_evidence_sha256"] = ""
                evidence["round5b_evidence_sha256"] = sha_without(
                    evidence, "round5b_evidence_sha256"
                )
                final_rows.append(copy.deepcopy(baseline_row))
                remain_rows.append(
                    {
                        "source_id": source_id,
                        "hold_subtype": hold_subtype,
                        "status": "hold",
                        "final_disposition": "hold",
                        "reason": reason,
                        "semantic_verdict": semantic["verdict"] if semantic is not None else None,
                        "proposal_sha256": proposal["proposal_sha256"],
                        "round5b_evidence_sha256": evidence["round5b_evidence_sha256"],
                        "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                        "exact_record_copy": True,
                    }
                )
        evidence_rows.append(evidence)
        evidence_by_id[source_id] = evidence

    _require(len(final_rows) == EXPECTED_COVERAGE, "Round5b final record count mismatch")
    _require(len(evidence_rows) == EXPECTED_COVERAGE, "Round5b evidence record count mismatch")
    _require(len(promoted_ids) == EXPECTED_PROMOTED, "Round5b promoted record count mismatch")
    _require(
        Counter(row["status"] for row in final_rows)
        == {"resolved": EXPECTED_FINAL_RESOLVED, "hold": EXPECTED_FINAL_HOLD},
        "Round5b final status counts mismatch",
    )
    _require(len(preserved_rows) == EXPECTED_BASELINE_RESOLVED, "preserved-resolved diff count mismatch")
    _require(len(remain_rows) == EXPECTED_FINAL_HOLD, "remain-hold diff count mismatch")
    _require(
        Counter(row["hold_subtype"] for row in remain_rows)
        == {
            "proposal_remain_hold": EXPECTED_NON_ELIGIBLE_HOLD,
            "semantic_blocked": EXPECTED_SEMANTIC_BLOCKED,
        },
        "Round5b hold subtype counts mismatch",
    )
    for baseline_row, final_row in zip(baseline, final_rows):
        source_id = baseline_row["source_id"]
        _require(final_row["source_id"] == source_id, f"Round5b final order mismatch: {source_id}")
        _require(
            final_row["adjudication_sha256"] == sha_without(final_row, "adjudication_sha256"),
            f"Round5b final record hash mismatch: {source_id}",
        )
        if source_id not in promoted_ids:
            _require(final_row == baseline_row, f"Round5b non-promoted record changed: {source_id}")
        else:
            _require(
                final_row["round5b_evidence_sha256"]
                == sha_without(final_row["round5b_evidence"], "round5b_evidence_sha256"),
                f"Round5b embedded evidence hash mismatch: {source_id}",
            )
            _require(
                final_row["round5b_evidence"] == evidence_by_id[source_id],
                f"Round5b embedded evidence mismatch: {source_id}",
            )
    for evidence in evidence_rows:
        _require(
            evidence["round5b_evidence_sha256"]
            == sha_without(evidence, "round5b_evidence_sha256"),
            f"Round5b evidence record hash mismatch: {evidence['source_id']}",
        )

    input_hashes = _input_hashes(root, input_paths)
    summary = {
        "coverage": EXPECTED_COVERAGE,
        "baseline_statuses": {
            "resolved": EXPECTED_BASELINE_RESOLVED,
            "hold": EXPECTED_BASELINE_HOLD,
        },
        "categories": {
            "preserved_resolved": EXPECTED_BASELINE_RESOLVED,
            "promoted_round5b": EXPECTED_PROMOTED,
            "remain_hold": EXPECTED_FINAL_HOLD,
        },
        "hold_breakdown": {
            "proposal_remain_hold": EXPECTED_NON_ELIGIBLE_HOLD,
            "semantic_blocked": EXPECTED_SEMANTIC_BLOCKED,
        },
        "semantic_audit": {
            "ACCEPT": EXPECTED_ACCEPT,
            "SUSPECT": EXPECTED_SUSPECT,
            "REJECT": EXPECTED_REJECT,
        },
        "promoted_dispositions": {
            "candidate": EXPECTED_CANDIDATE_ACCEPT,
            "not_feature_with_reason": EXPECTED_NOT_FEATURE_ACCEPT,
        },
        "accepted_feature_evidence": {
            "total": EXPECTED_ACCEPTED_FEATURES,
            "fixed_round5_effective": EXPECTED_FIXED_SUPPORTED_ACCEPTED,
            "round5b_open_cell": EXPECTED_OPEN_SUPPORTED_ACCEPTED,
            "reviewer_slots_per_feature": 3,
        },
        "final_statuses": {
            "resolved": EXPECTED_FINAL_RESOLVED,
            "hold": EXPECTED_FINAL_HOLD,
        },
    }
    evidence_artifact = {
        "artifact": "round5b_evidence",
        "schema": ROUND5B_EVIDENCE_SCHEMA,
        "version": ROUND5B_FINALIZE_VERSION,
        "input_hashes": input_hashes,
        "semantic_audit_summary": copy.deepcopy(summary["semantic_audit"]),
        "normalization_summary": {
            "path": FROZEN_INPUT_HASHES["round5b_review_normalization"][0],
            "sha256": FROZEN_INPUT_HASHES["round5b_review_normalization"][1],
            "ledger_sha256": FROZEN_INTERNAL_HASHES["round5b_review_normalization"],
            "hash_scope_change": copy.deepcopy(normalization_ledger["hash_scope_change"]),
            "unchanged_checks": copy.deepcopy(normalization_ledger["unchanged_checks"]),
        },
        "summary": summary,
        "records": evidence_rows,
        "record_count": EXPECTED_COVERAGE,
    }
    evidence_artifact["artifact_sha256"] = sha_without(evidence_artifact, "artifact_sha256")
    adjudication_bytes = jsonl_bytes(final_rows)
    evidence_bytes = json_bytes(evidence_artifact)
    output_hashes = {
        "adjudication_round5b": {
            "count": EXPECTED_COVERAGE,
            "sha256": sha256_bytes(adjudication_bytes),
        },
        "round5b_evidence": {
            "count": EXPECTED_COVERAGE,
            "sha256": sha256_bytes(evidence_bytes),
        },
    }
    diff_report = {
        "schema": ROUND5B_DIFF_SCHEMA,
        "version": ROUND5B_FINALIZE_VERSION,
        "record_count": EXPECTED_COVERAGE,
        "summary": summary,
        "input_hashes": input_hashes,
        "output_hashes": output_hashes,
        "preserved_resolved": preserved_rows,
        "promoted_round5b": promoted_rows,
        "remain_hold": remain_rows,
    }
    diff_report["report_sha256"] = sha_without(diff_report, "report_sha256")
    diff_bytes = json_bytes(diff_report)
    files = {
        "adjudication_round5b.jsonl": adjudication_bytes,
        "round5b/round5b_evidence.json": evidence_bytes,
        "round5b/diff_report.json": diff_bytes,
    }
    for name, content in files.items():
        _verify_output_hash(name, content)
    return Round5BFinalizeBundle(
        adjudication=final_rows,
        evidence=evidence_artifact,
        diff_report=diff_report,
        files=files,
        summary={
            **summary,
            "adjudication_round5b_sha256": output_hashes["adjudication_round5b"]["sha256"],
            "round5b_evidence_sha256": output_hashes["round5b_evidence"]["sha256"],
            "diff_report_sha256": sha256_bytes(diff_bytes),
            "evidence_artifact_sha256": evidence_artifact["artifact_sha256"],
            "diff_artifact_sha256": diff_report["report_sha256"],
        },
    )


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def _output_paths(
    root: Path,
    adjudication: Path | None,
    evidence: Path | None,
    diff: Path | None,
) -> tuple[Path, Path, Path]:
    adjudication = (adjudication or root / DEFAULT_ADJUDICATION).resolve()
    evidence = (evidence or root / DEFAULT_EVIDENCE).resolve()
    diff = (diff or root / DEFAULT_DIFF).resolve()
    _require(
        adjudication.name == "adjudication_round5b.jsonl",
        "Round5b adjudication filename mismatch",
    )
    _require(evidence.name == "round5b_evidence.json", "Round5b evidence filename mismatch")
    _require(diff.name == "diff_report.json", "Round5b diff filename mismatch")
    _require(len({adjudication, evidence, diff}) == 3, "Round5b output paths must be distinct")
    return adjudication, evidence, diff


def _verify_output_file_pins(paths: dict[str, Path]) -> None:
    for name, path in paths.items():
        _require(path.is_file(), f"missing Round5b output: {path}")
        expected = FROZEN_OUTPUT_HASHES[name]
        _require(expected != "__PENDING__", f"Round5b output pin is not configured: {name}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            f"frozen Round5b output hash mismatch: {name} expected={expected} actual={actual}",
        )


def write_round5b_outputs(
    root: Path,
    bundle: Round5BFinalizeBundle,
    *,
    adjudication_path: Path | None = None,
    evidence_path: Path | None = None,
    diff_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    adjudication_path, evidence_path, diff_path = _output_paths(
        root, adjudication_path, evidence_path, diff_path
    )
    for name, content in bundle.files.items():
        _verify_output_hash(name, content)
    _atomic_write(adjudication_path, bundle.files["adjudication_round5b.jsonl"])
    _atomic_write(evidence_path, bundle.files["round5b/round5b_evidence.json"])
    _atomic_write(diff_path, bundle.files["round5b/diff_report.json"])
    return validate_round5b_outputs(
        root,
        bundle,
        adjudication_path=adjudication_path,
        evidence_path=evidence_path,
        diff_path=diff_path,
    )


def validate_round5b_outputs(
    root: Path,
    bundle: Round5BFinalizeBundle,
    *,
    adjudication_path: Path | None = None,
    evidence_path: Path | None = None,
    diff_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    adjudication_path, evidence_path, diff_path = _output_paths(
        root, adjudication_path, evidence_path, diff_path
    )
    paths = {
        "adjudication_round5b.jsonl": adjudication_path,
        "round5b/round5b_evidence.json": evidence_path,
        "round5b/diff_report.json": diff_path,
    }
    _verify_output_file_pins(paths)
    for name, content in bundle.files.items():
        path = paths[name]
        _require(
            path.read_bytes() == content,
            f"Round5b output failed deterministic validation: {name}",
        )
    rows = read_jsonl(adjudication_path)
    _require(len(rows) == EXPECTED_COVERAGE, "Round5b output coverage mismatch")
    _require(
        all(row["adjudication_sha256"] == sha_without(row, "adjudication_sha256") for row in rows),
        "Round5b output record hash mismatch",
    )
    evidence = read_json(evidence_path)
    _require(
        evidence["artifact_sha256"] == sha_without(evidence, "artifact_sha256"),
        "Round5b evidence artifact hash mismatch",
    )
    diff = read_json(diff_path)
    _require(
        diff["report_sha256"] == sha_without(diff, "report_sha256"),
        "Round5b diff artifact hash mismatch",
    )
    return {
        "status": "validated",
        **bundle.summary,
        "adjudication_path": _relative(adjudication_path, root),
        "evidence_path": _relative(evidence_path, root),
        "diff_path": _relative(diff_path, root),
    }


def finalize_round5b(
    root: Path,
    *,
    adjudication_path: Path | None = None,
    evidence_path: Path | None = None,
    diff_path: Path | None = None,
    check: bool = False,
) -> dict[str, Any]:
    root = root.resolve()
    resolved_outputs = _output_paths(
        root, adjudication_path, evidence_path, diff_path
    )
    output_map = {
        "adjudication_round5b.jsonl": resolved_outputs[0],
        "round5b/round5b_evidence.json": resolved_outputs[1],
        "round5b/diff_report.json": resolved_outputs[2],
    }
    if check:
        _verify_output_file_pins(output_map)
    bundle = build_round5b_finalization(root)
    if check:
        return validate_round5b_outputs(
            root,
            bundle,
            adjudication_path=resolved_outputs[0],
            evidence_path=resolved_outputs[1],
            diff_path=resolved_outputs[2],
        )
    return write_round5b_outputs(
        root,
        bundle,
        adjudication_path=resolved_outputs[0],
        evidence_path=resolved_outputs[1],
        diff_path=resolved_outputs[2],
    )
