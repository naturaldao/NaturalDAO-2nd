"""Fail-closed versioned finalization of the Round 6 adjudication."""

from __future__ import annotations

import copy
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
from .round5b_context import Round5BError
from .round6_context import (
    ROUND6_CONTRACT_ID,
    Round6Error,
    validate_round6_aggregation_artifacts,
    validate_round6_context_artifacts,
)


ROUND6_FINALIZE_VERSION = "pol2-round6-finalize-v1"
ROUND6_EVIDENCE_SCHEMA = "pol2-round6-evidence-v1"
ROUND6_DIFF_SCHEMA = "pol2-round6-diff-report-v1"
ROUND6_SEMANTIC_AUDIT_SCHEMA = "pol2-round6-semantic-audit-v1"

EXPECTED_COVERAGE = 428
EXPECTED_BASELINE_RESOLVED = 348
EXPECTED_BASELINE_HOLD = 80
EXPECTED_ELIGIBLE = 37
EXPECTED_CANDIDATE_PROPOSALS = 8
EXPECTED_NOT_FEATURE_PROPOSALS = 29
EXPECTED_ACCEPT = 7
EXPECTED_CANDIDATE_ACCEPT = 4
EXPECTED_NOT_FEATURE_ACCEPT = 3
EXPECTED_ACCEPTED_FEATURES = 5
EXPECTED_SUSPECT = 26
EXPECTED_REJECT = 4
EXPECTED_PROMOTED = EXPECTED_ACCEPT
EXPECTED_SEMANTIC_BLOCKED = EXPECTED_SUSPECT + EXPECTED_REJECT
EXPECTED_PROPOSAL_HOLD = EXPECTED_BASELINE_HOLD - EXPECTED_ELIGIBLE
EXPECTED_FINAL_HOLD = EXPECTED_BASELINE_HOLD - EXPECTED_PROMOTED
EXPECTED_FINAL_RESOLVED = EXPECTED_BASELINE_RESOLVED + EXPECTED_PROMOTED

REVIEWER_SLOTS = ("a", "b", "c")
SEMANTIC_VERDICTS = {"ACCEPT", "SUSPECT", "REJECT"}

DEFAULT_ROUND5B_ADJUDICATION = Path("data/theory/extraction/adjudication_round5b.jsonl")
DEFAULT_ROUND6_CONTEXT = Path("artifacts/theory/round6_context")
DEFAULT_REVIEWS_DIR = DEFAULT_ROUND6_CONTEXT / "reviews"
DEFAULT_NORMALIZATION_LEDGER = Path(
    "data/theory/extraction/round6/review_normalization.json"
)
DEFAULT_SEMANTIC_AUDIT = Path("data/theory/extraction/round6/semantic_audit.json")
DEFAULT_SEMANTIC_REPORT = Path("reports/round6_semantic_audit.md")
DEFAULT_ADJUDICATION = Path("data/theory/extraction/adjudication_round6.jsonl")
DEFAULT_EVIDENCE = Path("data/theory/extraction/round6/round6_evidence.json")
DEFAULT_DIFF = Path("data/theory/extraction/round6/diff_report.json")

FROZEN_INPUT_HASHES = {
    "round5b_adjudication": (
        "data/theory/extraction/adjudication_round5b.jsonl",
        "a7fd406c07fa041de9f211797a05b16ee482f224eb905a60b8b6c111a007c3d0",
    ),
    "round6_context_manifest": (
        "artifacts/theory/round6_context/manifest.json",
        "c51f4997bfc6ba94638e4bfab5dc688ae3b311e9198eba14bcc293f2c3c8a716",
    ),
    "round6_context_packages": (
        "artifacts/theory/round6_context/context_packages.jsonl",
        "0a7b88cce224f371565fff4a14dd85704c26bf28cf4440d2a0a520d343db5a27",
    ),
    "round6_input_a": (
        "artifacts/theory/round6_context/inputs_agent_a.jsonl",
        "e5f08ffa9eac69ede5f018cbf9ed247d1f2884c89a3920999f00c88d3ae2bb2e",
    ),
    "round6_input_b": (
        "artifacts/theory/round6_context/inputs_agent_b.jsonl",
        "dafe7b63d93acf99cbb11a5d265641cfec0265cefc6492fc9910a11d7710f80c",
    ),
    "round6_input_c": (
        "artifacts/theory/round6_context/inputs_agent_c.jsonl",
        "6542bab3e8477f2eb08ad3a5de6734aa620e4ad7375f1daa361096ae10f2a5b0",
    ),
    "round6_review_a": (
        "artifacts/theory/round6_context/reviews/reviews_agent_a.jsonl",
        "477acd5d508ecd8fd9456ddc9631bfc411dffcbded6dabed49980768f8225bb8",
    ),
    "round6_review_b": (
        "artifacts/theory/round6_context/reviews/reviews_agent_b.jsonl",
        "c56afe2c75d6e53311e02fdae6a94ced0ac79cd0d8e5b3b6c7b9785a617b0b46",
    ),
    "round6_review_c": (
        "artifacts/theory/round6_context/reviews/reviews_agent_c.jsonl",
        "51c37181881a783c505f63aebd15830966a4d30e87850ca70573160fa269ebea",
    ),
    "round6_review_normalization": (
        "data/theory/extraction/round6/review_normalization.json",
        "1645ff46d672a25f554e2565faaeb3865409dff96a6da73bd7b6ff55a01c3217",
    ),
    "round6_review_contract": (
        "artifacts/theory/round6_context/review_contract.json",
        "ec3a4736e124e4f23863ab9c91068ffbdf2cb6e85c8c40a1e99d6f60e51ccdc9",
    ),
    "round6_review_schema": (
        "artifacts/theory/round6_context/review_output.schema.json",
        "c0cd2ed0a145a3259ec5d3116e4c0ae3aa51319ff6da24d851196c97a8c50a4f",
    ),
    "round6_review_prompt": (
        "artifacts/theory/round6_context/review_prompt.md",
        "c0d4172cd6c6d55ad3432713cbecb9580696b5981b0c679956ad537682cc71a0",
    ),
    "round6_source_proposals": (
        "artifacts/theory/round6_context/round6_source_proposals.jsonl",
        "bee7d943a4214332ab04e7ad7821b1dd45bbe35142c5372313fb17bfead20ae4",
    ),
    "round6_feature_matrix": (
        "artifacts/theory/round6_context/round6_feature_matrix.jsonl",
        "daf3e9ad19217381d3c456c52794472b80d85b59fdad70fedb0f8577b306b95c",
    ),
    "round6_review_validation": (
        "artifacts/theory/round6_context/round6_review_validation.json",
        "5c679f93b5cd255d8ec7c0ca0a07bd3e1a0377385fe7390ad0632b8b271b260b",
    ),
    "round6_semantic_audit": (
        "data/theory/extraction/round6/semantic_audit.json",
        "a68c776acc602bb685b09350fd33bb23e42f1e312c84ea3d9b31479819daf130",
    ),
    "round6_semantic_report": (
        "reports/round6_semantic_audit.md",
        "cab0e791b722c29ab1f481f296b25b41563ffbb284b06c979b6e535cdd73955a",
    ),
}

FROZEN_INTERNAL_HASHES = {
    "round6_context_manifest": "bda84d38ded108881439296d530112517fdb4ca02a1c2a096d4f2af9d16f33b2",
    "round6_review_validation": "e29446168ae4980674ae79f61eabaa429bfc49c988fbb08c16bab7cdd41e1f7c",
    "round6_review_normalization": "77005e38c36af74fdb93a9f8cf47c7e00440be1f858beefc48fe58485d0cbc17",
    "round6_semantic_decision_ledger": "debab76c0c555ba1ac7c5245641c2af1cda2418618181d6ac402d341fea37046",
}

FROZEN_OUTPUT_HASHES = {
    "adjudication_round6.jsonl": "875431632e872101e0b2140f9975a4acecfbb312cdd4dbe04026c4b2acbcaf9f",
    "round6/round6_evidence.json": "4fa9143745feb3f1cd8539f7805cc407b78ad6fbfa46b2413c245d583778112d",
    "round6/diff_report.json": "973de7ee4442a1626512794733cbd633d72a23c30a2b402169b1a0abb93665bd",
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


class Round6FinalizeError(ValueError):
    def __init__(self, errors: str | Iterable[str]) -> None:
        items = [errors] if isinstance(errors, str) else [str(item) for item in errors]
        self.errors = items
        super().__init__("\n".join(items))


@dataclass(frozen=True)
class Round6FinalizeBundle:
    adjudication: list[dict[str, Any]]
    evidence: dict[str, Any]
    diff_report: dict[str, Any]
    files: dict[str, bytes]
    summary: dict[str, Any]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise Round6FinalizeError(message)


def _read_bytes(path: Path, label: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Round6FinalizeError(f"cannot read {label} {path}: {exc}") from exc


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


def _exact_keys(value: dict[str, Any], fields: set[str], label: str) -> None:
    actual = set(value)
    _require(
        actual == fields,
        f"{label} fields mismatch: missing={sorted(fields - actual)} extra={sorted(actual - fields)}",
    )


def _verify_frozen_inputs(root: Path, input_paths: dict[str, Path]) -> None:
    for label, (relative, expected) in FROZEN_INPUT_HASHES.items():
        path = input_paths[label]
        _require(path.is_file(), f"frozen input missing: {label}: {path}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            "frozen Round6 input hash mismatch: "
            f"{label} path={_relative(path, root)} expected={expected} actual={actual}",
        )


def _load_normalization_receipts(
    path: Path,
    selected_ids: set[str],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    ledger = read_json(path)
    _require(ledger["schema"] == "pol2-round6-review-normalization-v1", "Round6 normalization schema mismatch")
    _require(ledger["reviewer_slot"] == "c", "Round6 normalization slot mismatch")
    _require(
        ledger["ledger_sha256"] == sha_without(ledger, "ledger_sha256")
        == FROZEN_INTERNAL_HASHES["round6_review_normalization"],
        "Round6 normalization internal hash mismatch",
    )
    _require(
        ledger["normalized"]["sha256"] == FROZEN_INPUT_HASHES["round6_review_c"][1],
        "Round6 normalization output hash mismatch",
    )
    rows = ledger["rows"]
    _require(len(rows) == EXPECTED_BASELINE_HOLD, "Round6 normalization receipt count mismatch")
    by_source: dict[str, dict[str, Any]] = {}
    for ordinal, row in enumerate(rows):
        source_id = row["source_id"]
        _require(source_id in selected_ids and source_id not in by_source, f"Round6 normalization source mismatch: {source_id}")
        _require(row["ordinal"] == ordinal, f"Round6 normalization order mismatch: {source_id}")
        _require(
            row["previous_decision_sha256"]
            == row["recomputed_legacy_cell_decisions_sha256"]
            and row["normalized_full_row_sha256"]
            == row["non_decision_payload_sha256_before"]
            == row["non_decision_payload_sha256_after"],
            f"Round6 normalization receipt mismatch: {source_id}",
        )
        by_source[source_id] = copy.deepcopy(row)
    _require(set(by_source) == selected_ids, "Round6 normalization coverage mismatch")
    return ledger, by_source


def _parse_semantic_report(
    root: Path,
    report_path: Path,
    decisions: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    text = _read_bytes(report_path, "Round6 semantic report").decode("utf-8")
    headings = list(re.finditer(r"(?m)^###\s+(\d+)\.\s+(\S+)\s*$", text))
    _require(len(headings) == EXPECTED_ELIGIBLE, "Round6 semantic report section count mismatch")
    verdict_pattern = re.compile(r"(?m)^- 结论：\*\*(ACCEPT|SUSPECT|REJECT)\*\*[ \t]*$")
    risk_pattern = re.compile(r"(?m)^- risk_codes:\s*(.+?)\s*$")
    reason_pattern = re.compile(r"(?m)^- 理由：(.+?)\s*$")
    sections: dict[str, dict[str, Any]] = {}
    for index, (heading, decision) in enumerate(zip(headings, decisions)):
        ordinal = int(heading.group(1))
        source_id = heading.group(2)
        _require(ordinal == index + 1 and source_id == decision["source_id"], f"Round6 report order mismatch: {source_id}")
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        tail = re.search(r"(?m)^##\s+", text[heading.end():end])
        if tail is not None:
            end = heading.end() + tail.start()
        section = text[heading.start():end]
        verdicts = verdict_pattern.findall(section)
        risks = risk_pattern.findall(section)
        reasons = reason_pattern.findall(section)
        _require(verdicts == [decision["verdict"]], f"Round6 report verdict mismatch: {source_id}")
        _require(len(risks) == 1 and len(reasons) == 1, f"Round6 report detail missing: {source_id}")
        report_risks = [] if risks[0].strip() == "none" else [x.strip() for x in risks[0].split(",")]
        _require(report_risks == decision["risk_codes"], f"Round6 report risk mismatch: {source_id}")
        _require(f"- target_role: {decision['target_role']}" in section, f"Round6 report role mismatch: {source_id}")
        _require(f"- proposed: {decision['proposed_disposition']}" in section, f"Round6 report proposal mismatch: {source_id}")
        sections[source_id] = {
            "path": _relative(report_path, root),
            "sha256": FROZEN_INPUT_HASHES["round6_semantic_report"][1],
            "ordinal": ordinal,
            "start_char": heading.start(),
            "end_char": end,
            "excerpt": section,
            "excerpt_sha256": sha256_text(section),
            "reason": reasons[0].strip(),
            "risk_codes": report_risks,
        }
    return sections


def _load_semantic_audit(
    root: Path,
    audit_path: Path,
    report_path: Path,
    proposals: list[dict[str, Any]],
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
        "normalization",
        "not_feature_counts",
        "review_validation_ledger",
        "risk_code_catalog",
        "schema",
        "sealed",
        "source_proposals",
        "target_role_counts",
    }
    _exact_keys(audit, expected_fields, "Round6 semantic audit")
    _require(audit["schema"] == ROUND6_SEMANTIC_AUDIT_SCHEMA, "Round6 semantic audit schema mismatch")
    _require(audit["sealed"] is True and audit["binding_status"] == "sealed", "Round6 semantic audit is not sealed")
    _require(audit["finalizer_active"] is True, "Round6 semantic finalizer is inactive")
    _require(
        audit["finalizer_policy"]
        == {
            "active": True,
            "block_verdicts": ["SUSPECT", "REJECT"],
            "consume_rule": "verdict == ACCEPT",
            "consumes_verdicts": ["ACCEPT"],
        },
        "Round6 semantic policy mismatch",
    )
    eligible = [row for row in proposals if row["eligible"] is True]
    eligible_ids = {row["source_id"] for row in eligible}
    _require(len(eligible) == EXPECTED_ELIGIBLE, "Round6 eligible proposal count mismatch")
    _require(audit["eligible_source_id_count"] == EXPECTED_ELIGIBLE, "Round6 audit eligible count mismatch")
    _require(
        audit["audit_report"] == {"path": _relative(report_path, root), "sha256": FROZEN_INPUT_HASHES["round6_semantic_report"][1]},
        "Round6 audit report binding mismatch",
    )
    _require(
        audit["source_proposals"]
        == {"path": FROZEN_INPUT_HASHES["round6_source_proposals"][0], "sha256": FROZEN_INPUT_HASHES["round6_source_proposals"][1]},
        "Round6 semantic proposal binding mismatch",
    )
    _require(
        audit["feature_matrix"]
        == {"path": FROZEN_INPUT_HASHES["round6_feature_matrix"][0], "sha256": FROZEN_INPUT_HASHES["round6_feature_matrix"][1]},
        "Round6 semantic matrix binding mismatch",
    )
    _require(
        audit["review_validation_ledger"]
        == {
            "path": FROZEN_INPUT_HASHES["round6_review_validation"][0],
            "sha256": FROZEN_INPUT_HASHES["round6_review_validation"][1],
            "internal_ledger_sha256": FROZEN_INTERNAL_HASHES["round6_review_validation"],
        },
        "Round6 semantic validation binding mismatch",
    )
    _require(
        audit["normalization"]
        == {
            "path": FROZEN_INPUT_HASHES["round6_review_normalization"][0],
            "sha256": FROZEN_INPUT_HASHES["round6_review_normalization"][1],
            "internal_ledger_sha256": FROZEN_INTERNAL_HASHES["round6_review_normalization"],
        },
        "Round6 semantic normalization binding mismatch",
    )
    _require(
        audit["decision_ledger_sha256"] == FROZEN_INTERNAL_HASHES["round6_semantic_decision_ledger"],
        "Round6 semantic decision ledger pin mismatch",
    )
    _require(
        audit["decision_ledger_sha256"]
        == sha256_text(canonical_json({"audit_version": audit["audit_version"], "decisions": audit["decisions"]})),
        "Round6 semantic decision ledger hash mismatch",
    )
    proposals_by_id = {row["source_id"]: row for row in proposals}
    eligible_proposals = [row for row in proposals if row["eligible"] is True]
    decisions = audit["decisions"]
    _require(len(decisions) == EXPECTED_ELIGIBLE, "Round6 semantic decision count mismatch")
    _require([x.get("source_id") for x in decisions] == [x["source_id"] for x in eligible_proposals], "Round6 semantic order mismatch")
    by_source: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        _exact_keys(decision, SEMANTIC_DECISION_FIELDS, "Round6 semantic decision")
        source_id = decision["source_id"]
        _require(source_id in eligible_ids and source_id not in by_source, f"Round6 semantic source invalid: {source_id}")
        proposal = proposals_by_id[source_id]
        _require(decision["audit_report_path"] == _relative(report_path, root), f"Round6 report path mismatch: {source_id}")
        _require(decision["audit_report_sha256"] == FROZEN_INPUT_HASHES["round6_semantic_report"][1], f"Round6 report hash mismatch: {source_id}")
        _require(decision["proposal_sha256"] == proposal["proposal_sha256"], f"Round6 semantic proposal hash mismatch: {source_id}")
        _require(decision["proposed_disposition"] == proposal["proposed_disposition"], f"Round6 semantic disposition mismatch: {source_id}")
        _require(decision["target_role"] == proposal["target_role"], f"Round6 semantic target mismatch: {source_id}")
        _require(decision["proposed_feature_ids"] == proposal["supported_feature_ids"], f"Round6 semantic feature mismatch: {source_id}")
        _require(decision["not_supported_feature_ids"] == proposal["not_supported_feature_ids"], f"Round6 semantic negative features mismatch: {source_id}")
        verdict = decision["verdict"]
        _require(verdict in SEMANTIC_VERDICTS, f"Round6 semantic verdict invalid: {source_id}")
        _require(decision["finalizer_consumable"] is (verdict == "ACCEPT"), f"Round6 semantic consume flag mismatch: {source_id}")
        _require([x.get("feature_id") for x in decision["feature_audit"]] == feature_ids, f"Round6 feature audit order mismatch: {source_id}")
        for item in decision["feature_audit"]:
            _require(set(item) == {"audit_verdict", "feature_id", "proposal_verdict"}, f"Round6 feature audit fields mismatch: {source_id}")
            _require(item["proposal_verdict"] == proposal["feature_verdicts"][item["feature_id"]], f"Round6 feature audit proposal mismatch: {source_id}")
            _require(item["audit_verdict"] in {"confirmed_supported", "confirmed_not_supported", "needs_review"}, f"Round6 audit feature verdict invalid: {source_id}")
        risks = decision["risk_codes"]
        catalog = audit["risk_code_catalog"]
        _require(isinstance(risks, list) and risks and len(risks) == len(set(risks)), f"Round6 risk list invalid: {source_id}")
        _require(set(risks) <= set(catalog), f"Round6 risk code unknown: {source_id}")
        blocking = any(catalog[code].get("blocking") is True for code in risks)
        if verdict == "ACCEPT":
            _require(not blocking, f"Round6 ACCEPT has blocking risk: {source_id}")
            audit_by_feature = {
                item["feature_id"]: item for item in decision["feature_audit"]
            }
            if decision["proposed_disposition"] == "candidate":
                accepted = set(decision["proposed_feature_ids"])
                for feature_id in feature_ids:
                    expected = (
                        "confirmed_supported"
                        if feature_id in accepted
                        else "confirmed_not_supported"
                    )
                    _require(
                        audit_by_feature[feature_id]["audit_verdict"] == expected,
                        f"Round6 ACCEPT candidate audit mismatch: {source_id}/{feature_id}",
                    )
            else:
                _require(
                    all(
                        item["audit_verdict"] == "confirmed_not_supported"
                        for item in decision["feature_audit"]
                    ),
                    f"Round6 ACCEPT not-feature audit mismatch: {source_id}",
                )
        else:
            _require(blocking, f"Round6 blocked verdict lacks blocking risk: {source_id}")
        enriched = copy.deepcopy(decision)
        enriched["decision_sha256"] = sha256_text(canonical_json(decision))
        enriched["semantic_audit_file_sha256"] = FROZEN_INPUT_HASHES["round6_semantic_audit"][1]
        by_source[source_id] = enriched
    _require(set(by_source) == eligible_ids, "Round6 semantic coverage mismatch")
    verdict_counts = Counter(x["verdict"] for x in decisions)
    _require(verdict_counts == {"ACCEPT": 7, "SUSPECT": 26, "REJECT": 4}, "Round6 semantic verdict counts mismatch")
    _require(audit["audit_counts"] == {"ACCEPT": 7, "SUSPECT": 26, "REJECT": 4, "blocked": 30}, "Round6 audit counts mismatch")
    _require(audit["candidate_counts"] == {"ACCEPT": 4, "SUSPECT": 4, "REJECT": 0}, "Round6 candidate counts mismatch")
    _require(audit["not_feature_counts"] == {"ACCEPT": 3, "SUSPECT": 22, "REJECT": 4}, "Round6 not-feature counts mismatch")
    accepted_ids = [x["source_id"] for x in decisions if x["verdict"] == "ACCEPT"]
    blocked_ids = [x["source_id"] for x in decisions if x["verdict"] != "ACCEPT"]
    _require(audit["finalizer_consumable_source_ids"] == accepted_ids, "Round6 consumable ID order mismatch")
    _require(audit["blocked_source_ids"] == blocked_ids, "Round6 blocked ID order mismatch")
    _require(audit["blocked_count"] == len(blocked_ids) == 30, "Round6 blocked count mismatch")
    _require(audit["target_role_counts"] == dict(sorted(Counter(row["target_role"] for row in eligible_proposals).items())), "Round6 target role counts mismatch")
    sections = _parse_semantic_report(root, report_path, decisions)
    for source_id, decision in by_source.items():
        decision["report_section"] = sections[source_id]
    return audit, by_source


def _accepted_feature_evidence(
    proposal: dict[str, Any],
    matrix_row: dict[str, Any],
) -> dict[str, dict[str, list[dict[str, Any]]]]:
    by_feature = {row["feature_id"]: row for row in matrix_row["features"]}
    accepted: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for feature_id in proposal["supported_feature_ids"]:
        feature = by_feature[feature_id]
        _require(feature["final_verdict"] == "supported", f"Round6 accepted feature not final supported: {feature_id}")
        evidence = feature["supported_evidence"]
        _require(set(evidence) == set(REVIEWER_SLOTS), f"Round6 accepted feature reviewer coverage mismatch: {feature_id}")
        _require(evidence == proposal["supported_evidence"][feature_id], f"Round6 accepted feature evidence drift: {feature_id}")
        for slot in REVIEWER_SLOTS:
            reviewer = feature["reviewers"][slot]
            _require(reviewer["verdict"] == "supported", f"Round6 accepted reviewer verdict mismatch: {feature_id}/{slot}")
            _require(bool(evidence[slot]), f"Round6 accepted reviewer evidence empty: {feature_id}/{slot}")
        accepted[feature_id] = copy.deepcopy(evidence)
    return accepted


def _input_hashes(root: Path, input_paths: dict[str, Path]) -> dict[str, Any]:
    counts = {
        "round5b_adjudication": EXPECTED_COVERAGE,
        "round6_context_packages": EXPECTED_BASELINE_HOLD,
        "round6_input_a": EXPECTED_BASELINE_HOLD,
        "round6_input_b": EXPECTED_BASELINE_HOLD,
        "round6_input_c": EXPECTED_BASELINE_HOLD,
        "round6_review_a": EXPECTED_BASELINE_HOLD,
        "round6_review_b": EXPECTED_BASELINE_HOLD,
        "round6_review_c": EXPECTED_BASELINE_HOLD,
        "round6_review_normalization": EXPECTED_BASELINE_HOLD,
        "round6_source_proposals": EXPECTED_BASELINE_HOLD,
        "round6_feature_matrix": EXPECTED_BASELINE_HOLD,
        "round6_semantic_audit": EXPECTED_ELIGIBLE,
        "round6_semantic_report": EXPECTED_ELIGIBLE,
    }
    files = {label: _file_binding(root, input_paths[label], count=counts.get(label)) for label in FROZEN_INPUT_HASHES}
    files["round6_context_manifest"]["manifest_sha256"] = FROZEN_INTERNAL_HASHES["round6_context_manifest"]
    files["round6_review_validation"]["ledger_sha256"] = FROZEN_INTERNAL_HASHES["round6_review_validation"]
    files["round6_review_normalization"]["ledger_sha256"] = FROZEN_INTERNAL_HASHES["round6_review_normalization"]
    files["round6_semantic_audit"]["decision_ledger_sha256"] = FROZEN_INTERNAL_HASHES["round6_semantic_decision_ledger"]
    return files


def _verify_output_hash(name: str, content: bytes) -> None:
    expected = FROZEN_OUTPUT_HASHES[name]
    if expected == "__PENDING__":
        return
    actual = sha256_bytes(content)
    _require(actual == expected, f"frozen Round6 output hash mismatch: {name} expected={expected} actual={actual}")


def build_round6_finalization(
    root: Path,
    *,
    round5b_adjudication_path: Path | None = None,
    round6_dir: Path | None = None,
    reviews_dir: Path | None = None,
    normalization_ledger_path: Path | None = None,
    semantic_audit_path: Path | None = None,
    semantic_report_path: Path | None = None,
) -> Round6FinalizeBundle:
    root = root.resolve()
    round5b_adjudication_path = (round5b_adjudication_path or root / DEFAULT_ROUND5B_ADJUDICATION).resolve()
    round6_dir = (round6_dir or root / DEFAULT_ROUND6_CONTEXT).resolve()
    reviews_dir = (reviews_dir or round6_dir / "reviews").resolve()
    normalization_ledger_path = (normalization_ledger_path or root / DEFAULT_NORMALIZATION_LEDGER).resolve()
    semantic_audit_path = (semantic_audit_path or root / DEFAULT_SEMANTIC_AUDIT).resolve()
    semantic_report_path = (semantic_report_path or root / DEFAULT_SEMANTIC_REPORT).resolve()
    input_paths = {
        "round5b_adjudication": round5b_adjudication_path,
        "round6_context_manifest": round6_dir / "manifest.json",
        "round6_context_packages": round6_dir / "context_packages.jsonl",
        "round6_input_a": round6_dir / "inputs_agent_a.jsonl",
        "round6_input_b": round6_dir / "inputs_agent_b.jsonl",
        "round6_input_c": round6_dir / "inputs_agent_c.jsonl",
        "round6_review_a": reviews_dir / "reviews_agent_a.jsonl",
        "round6_review_b": reviews_dir / "reviews_agent_b.jsonl",
        "round6_review_c": reviews_dir / "reviews_agent_c.jsonl",
        "round6_review_normalization": normalization_ledger_path,
        "round6_review_contract": round6_dir / "review_contract.json",
        "round6_review_schema": round6_dir / "review_output.schema.json",
        "round6_review_prompt": round6_dir / "review_prompt.md",
        "round6_source_proposals": round6_dir / "round6_source_proposals.jsonl",
        "round6_feature_matrix": round6_dir / "round6_feature_matrix.jsonl",
        "round6_review_validation": round6_dir / "round6_review_validation.json",
        "round6_semantic_audit": semantic_audit_path,
        "round6_semantic_report": semantic_report_path,
    }
    _verify_frozen_inputs(root, input_paths)
    try:
        validate_round6_context_artifacts(root, round6_dir)
        validate_round6_aggregation_artifacts(root, round6_dir, reviews_dir)
    except (Round6Error, Round5BError, Round5Error, Round4Error) as exc:
        raise Round6FinalizeError(exc.errors) from exc

    baseline = read_jsonl(round5b_adjudication_path)
    _require(len(baseline) == EXPECTED_COVERAGE, "Round5b baseline count mismatch")
    baseline_by = {row["source_id"]: row for row in baseline}
    _require(len(baseline_by) == EXPECTED_COVERAGE, "Round5b baseline duplicate source")
    _require(Counter(row["status"] for row in baseline) == {"resolved": 348, "hold": 80}, "Round5b baseline status mismatch")
    _require(all(row["adjudication_sha256"] == sha_without(row, "adjudication_sha256") for row in baseline), "Round5b baseline record hash mismatch")

    proposals = read_jsonl(input_paths["round6_source_proposals"])
    proposals_by = {row["source_id"]: row for row in proposals}
    _require(len(proposals) == EXPECTED_BASELINE_HOLD, "Round6 proposal count mismatch")
    hold_ids = {row["source_id"] for row in baseline if row["status"] == "hold"}
    _require(set(proposals_by) == hold_ids, "Round6 proposal set differs from Round5b hold set")
    eligible = [row for row in proposals if row["eligible"] is True]
    _require(len(eligible) == EXPECTED_ELIGIBLE, "Round6 eligible count mismatch")
    _require(Counter(row["proposed_disposition"] for row in eligible) == {"candidate": 8, "not_feature_with_reason": 29}, "Round6 proposal disposition counts mismatch")

    matrix = read_jsonl(input_paths["round6_feature_matrix"])
    matrix_by = {row["source_id"]: row for row in matrix}
    _require(set(matrix_by) == hold_ids, "Round6 matrix coverage mismatch")
    packages = {row["source_id"]: row for row in read_jsonl(input_paths["round6_context_packages"])}
    _require(set(packages) == hold_ids, "Round6 package coverage mismatch")
    reviews = {
        slot: {row["source_id"]: row for row in read_jsonl(reviews_dir / f"reviews_agent_{slot}.jsonl")}
        for slot in REVIEWER_SLOTS
    }
    _require(all(set(rows) == hold_ids for rows in reviews.values()), "Round6 review coverage mismatch")
    validation_ledger = read_json(input_paths["round6_review_validation"])
    _require(validation_ledger["ledger_sha256"] == FROZEN_INTERNAL_HASHES["round6_review_validation"], "Round6 validation ledger hash mismatch")
    invalid_by_source: dict[str, list[dict[str, Any]]] = {}
    for item in validation_ledger["invalid_assessments"]:
        invalid_by_source.setdefault(item["source_id"], []).append(item)
    _require(len(validation_ledger["invalid_assessments"]) == 1, "Round6 invalid assessment count mismatch")

    round6_contract = read_json(input_paths["round6_review_contract"])
    feature_ids = [
        item["feature_id"]
        for item in round6_contract["feature_definitions"]
    ]
    _require(len(feature_ids) == 7, "Round6 feature definition count mismatch")
    for matrix_row in matrix:
        _require(
            {item["feature_id"] for item in matrix_row["features"]}
            == set(feature_ids),
            f"Round6 matrix feature coverage mismatch: {matrix_row['source_id']}",
        )
    semantic_audit, semantic_by = _load_semantic_audit(
        root, semantic_audit_path, semantic_report_path, proposals, feature_ids
    )
    accepted_ids = {source_id for source_id, item in semantic_by.items() if item["verdict"] == "ACCEPT"}
    blocked_ids = set(semantic_by) - accepted_ids
    _require(len(accepted_ids) == 7, "Round6 accepted count mismatch")
    _require(len(blocked_ids) == 30, "Round6 blocked count mismatch")
    accepted_dispositions = Counter(proposals_by[sid]["proposed_disposition"] for sid in accepted_ids)
    _require(accepted_dispositions == {"candidate": 4, "not_feature_with_reason": 3}, "Round6 accepted dispositions mismatch")
    accepted_feature_count = sum(
        len(proposals_by[sid]["supported_feature_ids"])
        for sid in accepted_ids
        if proposals_by[sid]["proposed_disposition"] == "candidate"
    )
    _require(accepted_feature_count == EXPECTED_ACCEPTED_FEATURES, "Round6 accepted feature count mismatch")

    normalization_ledger, normalization_by = _load_normalization_receipts(
        normalization_ledger_path, hold_ids
    )
    review_hashes = {
        slot: FROZEN_INPUT_HASHES[f"round6_review_{slot}"][1]
        for slot in REVIEWER_SLOTS
    }
    input_hashes = _input_hashes(root, input_paths)
    final_rows: list[dict[str, Any]] = []
    evidence_rows: list[dict[str, Any]] = []
    evidence_by: dict[str, dict[str, Any]] = {}
    preserved_rows: list[dict[str, Any]] = []
    promoted_rows: list[dict[str, Any]] = []
    hold_rows: list[dict[str, Any]] = []
    promoted_ids: set[str] = set()

    for baseline_row in baseline:
        source_id = baseline_row["source_id"]
        if baseline_row["status"] == "resolved":
            evidence = {
                "schema": ROUND6_EVIDENCE_SCHEMA,
                "version": ROUND6_FINALIZE_VERSION,
                "source_id": source_id,
                "category": "preserved_round5b_resolved",
                "round6_reviewed": False,
                "status": "resolved",
                "final_disposition": baseline_row["final_disposition"],
                "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                "reason": "Round5b resolved record preserved; Round6 did not reopen it.",
                "round6_evidence_sha256": "",
            }
            evidence["round6_evidence_sha256"] = sha_without(evidence, "round6_evidence_sha256")
            final_rows.append(copy.deepcopy(baseline_row))
            preserved_rows.append(
                {
                    "source_id": source_id,
                    "status": "resolved",
                    "final_disposition": baseline_row["final_disposition"],
                    "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                    "round6_reviewed": False,
                    "exact_record_copy": True,
                }
            )
        else:
            proposal = proposals_by[source_id]
            matrix_row = matrix_by[source_id]
            package = packages[source_id]
            review_rows = {slot: reviews[slot][source_id] for slot in REVIEWER_SLOTS}
            semantic = semantic_by.get(source_id)
            if source_id in accepted_ids:
                disposition = proposal["proposed_disposition"]
                if disposition == "not_feature_with_reason":
                    _require(
                        proposal["supported_feature_ids"] == []
                        and all(
                            value == "not_supported"
                            for value in proposal["feature_verdicts"].values()
                        ),
                        f"Round6 accepted not-feature proposal is not closed: {source_id}",
                    )
                accepted_evidence = (
                    _accepted_feature_evidence(proposal, matrix_row)
                    if disposition == "candidate"
                    else {}
                )
                evidence = {
                    "schema": ROUND6_EVIDENCE_SCHEMA,
                    "version": ROUND6_FINALIZE_VERSION,
                    "source_id": source_id,
                    "category": "promoted_round6",
                    "round6_reviewed": True,
                    "status": "resolved",
                    "final_disposition": disposition,
                    "accepted_feature_ids": list(proposal["supported_feature_ids"]),
                    "accepted_feature_evidence": accepted_evidence,
                    "reason": semantic["report_section"]["reason"],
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
                            "file_sha256": review_hashes[slot],
                            "review_record_sha256": sha256_text(canonical_json(review_rows[slot])),
                            "decision_sha256": review_rows[slot]["decision_sha256"],
                            "row": copy.deepcopy(review_rows[slot]),
                        }
                        for slot in REVIEWER_SLOTS
                    },
                    "c_normalization": {
                        "path": FROZEN_INPUT_HASHES["round6_review_normalization"][0],
                        "sha256": FROZEN_INPUT_HASHES["round6_review_normalization"][1],
                        "ledger_sha256": FROZEN_INTERNAL_HASHES["round6_review_normalization"],
                        "hash_scope_change": copy.deepcopy(normalization_ledger["hash_scope_change"]),
                        "unchanged_checks": copy.deepcopy(normalization_ledger["unchanged_checks"]),
                        "source_row_receipt": copy.deepcopy(normalization_by[source_id]),
                    },
                    "semantic_audit": {
                        "path": FROZEN_INPUT_HASHES["round6_semantic_audit"][0],
                        "file_sha256": FROZEN_INPUT_HASHES["round6_semantic_audit"][1],
                        "decision_ledger_sha256": FROZEN_INTERNAL_HASHES["round6_semantic_decision_ledger"],
                        "decision": copy.deepcopy(semantic),
                        "decision_sha256": semantic["decision_sha256"],
                        "report_section": copy.deepcopy(semantic["report_section"]),
                    },
                    "invalid_assessments": copy.deepcopy(invalid_by_source.get(source_id, [])),
                }
                evidence["round6_evidence_sha256"] = ""
                evidence["round6_evidence_sha256"] = sha_without(evidence, "round6_evidence_sha256")
                record = copy.deepcopy(baseline_row)
                model_versions = sorted({review_rows[slot]["model_version"] for slot in REVIEWER_SLOTS})
                record.update(
                    {
                        "status": "resolved",
                        "agreement": True,
                        "difference_type": "none",
                        "final_disposition": disposition,
                        "round": 6,
                        "round6_status": "resolved",
                        "round6_outcome": "promoted_round6_semantic_accept",
                        "round6_reviewed": True,
                        "round6_semantic_audit_verdict": semantic["verdict"],
                        "round6_semantic_audit_sha256": FROZEN_INPUT_HASHES["round6_semantic_audit"][1],
                        "round6_semantic_decision_ledger_sha256": FROZEN_INTERNAL_HASHES["round6_semantic_decision_ledger"],
                        "round6_semantic_decision_sha256": semantic["decision_sha256"],
                        "round6_proposal_sha256": proposal["proposal_sha256"],
                        "round6_accepted_feature_ids": list(proposal["supported_feature_ids"]),
                        "round6_evidence": copy.deepcopy(evidence),
                        "round6_evidence_sha256": evidence["round6_evidence_sha256"],
                        "round6_context_manifest_sha256": FROZEN_INTERNAL_HASHES["round6_context_manifest"],
                        "round6_feature_matrix_sha256": FROZEN_INPUT_HASHES["round6_feature_matrix"][1],
                        "round6_review_validation_sha256": FROZEN_INPUT_HASHES["round6_review_validation"][1],
                        "round6_review_validation_ledger_sha256": FROZEN_INTERNAL_HASHES["round6_review_validation"],
                        "round6_review_normalization_sha256": FROZEN_INPUT_HASHES["round6_review_normalization"][1],
                        "round6_review_normalization_ledger_sha256": FROZEN_INTERNAL_HASHES["round6_review_normalization"],
                        "round6_model_versions": model_versions,
                        "resolver_kind": "round6_semantic_accept_finalizer",
                        "resolver_agent_run_id": "round6-finalizer-" + FROZEN_INTERNAL_HASHES["round6_semantic_decision_ledger"][:16],
                        "resolver_context_id": ROUND6_CONTRACT_ID,
                        "resolution": f"Round6 sealed semantic audit ACCEPT；以 {disposition} 晋升。",
                        "adjudication_sha256": "",
                    }
                )
                if disposition == "candidate":
                    record["accepted_feature_ids"] = list(proposal["supported_feature_ids"])
                else:
                    record["not_feature_reason"] = proposal["not_feature_reason"]
                record["adjudication_sha256"] = sha_without(record, "adjudication_sha256")
                final_rows.append(record)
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
                        "round6_evidence_sha256": evidence["round6_evidence_sha256"],
                        "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                        "final_adjudication_sha256": record["adjudication_sha256"],
                    }
                )
            else:
                reason = f"Round6 semantic audit {semantic['verdict']} blocks promotion" if semantic is not None else "Round6 source proposal remains hold"
                evidence = {
                    "schema": ROUND6_EVIDENCE_SCHEMA,
                    "version": ROUND6_FINALIZE_VERSION,
                    "source_id": source_id,
                    "category": "remain_hold",
                    "hold_subtype": "semantic_blocked" if semantic is not None else "proposal_remain_hold",
                    "round6_reviewed": True,
                    "status": "hold",
                    "final_disposition": "hold",
                    "reason": reason,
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
                            "file_sha256": review_hashes[slot],
                            "review_record_sha256": sha256_text(canonical_json(review_rows[slot])),
                            "decision_sha256": review_rows[slot]["decision_sha256"],
                            "row": copy.deepcopy(review_rows[slot]),
                        }
                        for slot in REVIEWER_SLOTS
                    },
                    "c_normalization": {
                        "path": FROZEN_INPUT_HASHES["round6_review_normalization"][0],
                        "sha256": FROZEN_INPUT_HASHES["round6_review_normalization"][1],
                        "ledger_sha256": FROZEN_INTERNAL_HASHES["round6_review_normalization"],
                        "hash_scope_change": copy.deepcopy(normalization_ledger["hash_scope_change"]),
                        "unchanged_checks": copy.deepcopy(normalization_ledger["unchanged_checks"]),
                        "source_row_receipt": copy.deepcopy(normalization_by[source_id]),
                    },
                    "semantic_audit": (
                        {
                            "path": FROZEN_INPUT_HASHES["round6_semantic_audit"][0],
                            "file_sha256": FROZEN_INPUT_HASHES["round6_semantic_audit"][1],
                            "decision_ledger_sha256": FROZEN_INTERNAL_HASHES["round6_semantic_decision_ledger"],
                            "decision": copy.deepcopy(semantic),
                            "decision_sha256": semantic["decision_sha256"],
                            "report_section": copy.deepcopy(semantic["report_section"]),
                        }
                        if semantic is not None
                        else None
                    ),
                    "invalid_assessments": copy.deepcopy(invalid_by_source.get(source_id, [])),
                }
                evidence["round6_evidence_sha256"] = ""
                evidence["round6_evidence_sha256"] = sha_without(evidence, "round6_evidence_sha256")
                final_rows.append(copy.deepcopy(baseline_row))
                hold_rows.append(
                    {
                        "source_id": source_id,
                        "hold_subtype": "semantic_blocked" if semantic is not None else "proposal_remain_hold",
                        "status": "hold",
                        "final_disposition": "hold",
                        "reason": reason,
                        "semantic_verdict": semantic["verdict"] if semantic is not None else None,
                        "proposal_sha256": proposal["proposal_sha256"],
                        "round6_evidence_sha256": evidence["round6_evidence_sha256"],
                        "baseline_adjudication_sha256": baseline_row["adjudication_sha256"],
                        "exact_record_copy": True,
                    }
                )
        evidence_rows.append(evidence)
        evidence_by[source_id] = evidence

    _require(len(final_rows) == EXPECTED_COVERAGE, "Round6 final record count mismatch")
    _require(len(promoted_ids) == EXPECTED_PROMOTED, "Round6 promoted count mismatch")
    _require(Counter(row["status"] for row in final_rows) == {"resolved": 355, "hold": 73}, "Round6 final status mismatch")
    _require(len(preserved_rows) == EXPECTED_BASELINE_RESOLVED, "Round6 preserved diff mismatch")
    _require(len(hold_rows) == EXPECTED_FINAL_HOLD, "Round6 hold diff mismatch")
    _require(Counter(row["hold_subtype"] for row in hold_rows) == {"proposal_remain_hold": 43, "semantic_blocked": 30}, "Round6 hold subtype mismatch")
    for baseline_row, final_row in zip(baseline, final_rows):
        _require(final_row["adjudication_sha256"] == sha_without(final_row, "adjudication_sha256"), f"Round6 final record hash mismatch: {baseline_row['source_id']}")
        if final_row["source_id"] not in promoted_ids:
            _require(final_row == baseline_row, f"Round6 non-promoted record changed: {final_row['source_id']}")
        else:
            _require(final_row["round6_evidence"] == evidence_by[final_row["source_id"]], f"Round6 promoted evidence mismatch: {final_row['source_id']}")
            _require(final_row["source_id"] not in preserved_rows, f"Round6 promoted source was preserved: {final_row['source_id']}")

    summary = {
        "coverage": 428,
        "baseline_statuses": {"resolved": 348, "hold": 80},
        "categories": {"preserved_resolved": 348, "promoted_round6": 7, "remain_hold": 73},
        "hold_breakdown": {"proposal_remain_hold": 43, "semantic_blocked": 30},
        "semantic_audit": {"ACCEPT": 7, "SUSPECT": 26, "REJECT": 4},
        "promoted_dispositions": {"candidate": 4, "not_feature_with_reason": 3},
        "accepted_feature_evidence": {"total": EXPECTED_ACCEPTED_FEATURES, "reviewer_slots_per_feature": 3},
        "final_statuses": {"resolved": 355, "hold": 73},
    }
    evidence_artifact = {
        "artifact": "round6_evidence",
        "schema": ROUND6_EVIDENCE_SCHEMA,
        "version": ROUND6_FINALIZE_VERSION,
        "input_hashes": input_hashes,
        "semantic_audit_summary": summary["semantic_audit"],
        "c_normalization_summary": {
            "path": FROZEN_INPUT_HASHES["round6_review_normalization"][0],
            "sha256": FROZEN_INPUT_HASHES["round6_review_normalization"][1],
            "ledger_sha256": FROZEN_INTERNAL_HASHES["round6_review_normalization"],
        },
        "summary": summary,
        "records": evidence_rows,
        "record_count": 428,
    }
    evidence_artifact["artifact_sha256"] = sha_without(evidence_artifact, "artifact_sha256")
    adjudication_bytes = jsonl_bytes(final_rows)
    evidence_bytes = json_bytes(evidence_artifact)
    output_hashes = {
        "adjudication_round6": {"count": 428, "sha256": sha256_bytes(adjudication_bytes)},
        "round6_evidence": {"count": 428, "sha256": sha256_bytes(evidence_bytes)},
    }
    diff_report = {
        "schema": ROUND6_DIFF_SCHEMA,
        "version": ROUND6_FINALIZE_VERSION,
        "record_count": 428,
        "summary": summary,
        "input_hashes": copy.deepcopy(input_hashes),
        "output_hashes": output_hashes,
        "preserved_resolved": preserved_rows,
        "promoted_round6": promoted_rows,
        "remain_hold": hold_rows,
    }
    diff_report["report_sha256"] = sha_without(diff_report, "report_sha256")
    diff_bytes = json_bytes(diff_report)
    files = {
        "adjudication_round6.jsonl": adjudication_bytes,
        "round6/round6_evidence.json": evidence_bytes,
        "round6/diff_report.json": diff_bytes,
    }
    for name, content in files.items():
        _verify_output_hash(name, content)
    return Round6FinalizeBundle(
        adjudication=final_rows,
        evidence=evidence_artifact,
        diff_report=diff_report,
        files=files,
        summary={
            **summary,
            "adjudication_round6_sha256": output_hashes["adjudication_round6"]["sha256"],
            "round6_evidence_sha256": output_hashes["round6_evidence"]["sha256"],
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


def _output_paths(root: Path, adjudication: Path | None, evidence: Path | None, diff: Path | None) -> tuple[Path, Path, Path]:
    adjudication = (adjudication or root / DEFAULT_ADJUDICATION).resolve()
    evidence = (evidence or root / DEFAULT_EVIDENCE).resolve()
    diff = (diff or root / DEFAULT_DIFF).resolve()
    _require(adjudication.name == "adjudication_round6.jsonl", "Round6 adjudication filename mismatch")
    _require(evidence.name == "round6_evidence.json", "Round6 evidence filename mismatch")
    _require(diff.name == "diff_report.json", "Round6 diff filename mismatch")
    _require(len({adjudication, evidence, diff}) == 3, "Round6 output paths must be distinct")
    return adjudication, evidence, diff


def _verify_output_file_pins(paths: dict[str, Path]) -> None:
    for name, path in paths.items():
        _require(path.is_file(), f"missing Round6 output: {path}")
        expected = FROZEN_OUTPUT_HASHES[name]
        _require(expected != "__PENDING__", f"Round6 output pin not configured: {name}")
        actual = sha256_file(path)
        _require(actual == expected, f"frozen Round6 output hash mismatch: {name} expected={expected} actual={actual}")


def write_round6_outputs(root: Path, bundle: Round6FinalizeBundle, *, adjudication_path: Path | None = None, evidence_path: Path | None = None, diff_path: Path | None = None) -> dict[str, Any]:
    root = root.resolve()
    adjudication_path, evidence_path, diff_path = _output_paths(root, adjudication_path, evidence_path, diff_path)
    for name, content in bundle.files.items():
        _verify_output_hash(name, content)
    _atomic_write(adjudication_path, bundle.files["adjudication_round6.jsonl"])
    _atomic_write(evidence_path, bundle.files["round6/round6_evidence.json"])
    _atomic_write(diff_path, bundle.files["round6/diff_report.json"])
    return validate_round6_outputs(root, bundle, adjudication_path=adjudication_path, evidence_path=evidence_path, diff_path=diff_path)


def validate_round6_outputs(root: Path, bundle: Round6FinalizeBundle, *, adjudication_path: Path | None = None, evidence_path: Path | None = None, diff_path: Path | None = None) -> dict[str, Any]:
    root = root.resolve()
    adjudication_path, evidence_path, diff_path = _output_paths(root, adjudication_path, evidence_path, diff_path)
    paths = {
        "adjudication_round6.jsonl": adjudication_path,
        "round6/round6_evidence.json": evidence_path,
        "round6/diff_report.json": diff_path,
    }
    _verify_output_file_pins(paths)
    for name, content in bundle.files.items():
        _require(paths[name].read_bytes() == content, f"Round6 output failed deterministic validation: {name}")
    rows = read_jsonl(adjudication_path)
    _require(len(rows) == EXPECTED_COVERAGE, "Round6 output coverage mismatch")
    _require(all(row["adjudication_sha256"] == sha_without(row, "adjudication_sha256") for row in rows), "Round6 output record hash mismatch")
    evidence = read_json(evidence_path)
    _require(evidence["artifact_sha256"] == sha_without(evidence, "artifact_sha256"), "Round6 evidence artifact hash mismatch")
    diff = read_json(diff_path)
    _require(diff["report_sha256"] == sha_without(diff, "report_sha256"), "Round6 diff artifact hash mismatch")
    return {"status": "validated", **bundle.summary, "adjudication_path": _relative(adjudication_path, root), "evidence_path": _relative(evidence_path, root), "diff_path": _relative(diff_path, root)}


def finalize_round6(root: Path, *, adjudication_path: Path | None = None, evidence_path: Path | None = None, diff_path: Path | None = None, check: bool = False) -> dict[str, Any]:
    root = root.resolve()
    resolved = _output_paths(root, adjudication_path, evidence_path, diff_path)
    if check:
        _verify_output_file_pins({
            "adjudication_round6.jsonl": resolved[0],
            "round6/round6_evidence.json": resolved[1],
            "round6/diff_report.json": resolved[2],
        })
    bundle = build_round6_finalization(root)
    if check:
        return validate_round6_outputs(root, bundle, adjudication_path=resolved[0], evidence_path=resolved[1], diff_path=resolved[2])
    return write_round6_outputs(root, bundle, adjudication_path=resolved[0], evidence_path=resolved[1], diff_path=resolved[2])
