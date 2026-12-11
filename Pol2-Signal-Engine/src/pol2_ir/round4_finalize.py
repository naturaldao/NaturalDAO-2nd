"""Fail-closed finalization of the Round 4 three-reviewer adjudication.

The finalizer treats ``adjudication.jsonl`` and every Round 4 review artifact as
immutable inputs. It independently recomputes proposal eligibility from the
three review envelopes, requires a matching semantic audit verdict of ACCEPT,
then overlays only those accepted decisions onto a separate Round 4 adjudication
view. Historical resolved and retained-hold rows remain byte-for-byte equivalent
to their baseline JSON records.
"""

from __future__ import annotations

import copy
import csv
import json
import os
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .round4_context import (
    CONTRACT_ID,
    CONTRACT_SCHEMA,
    EXPECTED_HOLD_COUNT,
    REVIEWER_SLOTS,
    Round4Error,
    _validate_review,
    canonical_json,
    json_bytes,
    jsonl_bytes,
    parse_span,
    read_json,
    read_jsonl,
    sha256_bytes,
    sha256_file,
    sha256_text,
    sha_without,
    validate_context_artifacts,
)


FINALIZE_VERSION = "pol2-round4-finalize-v1"
EVIDENCE_SCHEMA = "pol2-round4-evidence-v1"
DIFF_SCHEMA = "pol2-round4-diff-report-v1"

EXPECTED_COVERAGE = 428
EXPECTED_BASELINE_RESOLVED = 271
EXPECTED_ELIGIBLE = 27
EXPECTED_ACCEPT = 18
EXPECTED_SUSPECT = 8
EXPECTED_REJECT = 1
EXPECTED_PROMOTED = EXPECTED_ACCEPT
EXPECTED_REMAIN_HOLD = EXPECTED_HOLD_COUNT - EXPECTED_PROMOTED
EXPECTED_NOT_FEATURE = 3
EXPECTED_CANDIDATE = EXPECTED_PROMOTED - EXPECTED_NOT_FEATURE

DEFAULT_CONTEXT_DIR = Path("artifacts/theory/round4_context")
DEFAULT_BASELINE = Path("data/theory/extraction/adjudication.jsonl")
DEFAULT_PROPOSALS = DEFAULT_CONTEXT_DIR / "round4_proposals.jsonl"
DEFAULT_REVIEWS_DIR = DEFAULT_CONTEXT_DIR / "reviews"
DEFAULT_ADJUDICATION = Path("data/theory/extraction/adjudication_round4.jsonl")
DEFAULT_EVIDENCE = Path("data/theory/extraction/round4/round4_evidence.json")
DEFAULT_SEMANTIC_AUDIT = Path("data/theory/extraction/round4/semantic_audit.json")
DEFAULT_DIFF = Path("data/theory/extraction/round4/diff_report.json")
DEFAULT_SEMANTIC_AUDIT_REPORT = Path("reports/round4_eligible_semantic_audit.md")

SEMANTIC_AUDIT_SCHEMA = "pol2-round4-semantic-audit-v1"
SEMANTIC_VERDICTS = {"ACCEPT", "SUSPECT", "REJECT"}

# BEGIN FROZEN_ROUND4_TRUST_ANCHORS
# This block is replaced with a fixed marker when computing the implementation
# digest. Changing a pinned value therefore cannot change the digest of the
# executable verification logic recursively.
FROZEN_IMPLEMENTATION_SHA256 = "1e9c0a6895e72e993281de1c7a8b6fbea14757b83b64c25fb1f5ae1160825898"
EXPECTED_SEMANTIC_AUDIT_REPORT_SHA256 = (
    "91bf956270e7fd6cd7759d86bd595c3d31835d4816794c1b111bdfdf4a3b1d3a"
)
FROZEN_INPUT_HASHES = {
    "baseline_adjudication": (
        "data/theory/extraction/adjudication.jsonl",
        "92994c647ba5175aa0cdeff095032deb5b6e84d8b95f23eeb934876cc472f33b",
    ),
    "source_catalog": (
        "data/theory/source_catalog.csv",
        "0eda5577aa383b7e2eaa9e2a7511de850f9fffe10d042b3bf9a6c2796dc20ba2",
    ),
    "context_manifest": (
        "artifacts/theory/round4_context/manifest.json",
        "f2fdbd6bb85e48e71e17af492159fd32c9342159cea2069ae76e9ca02f97007e",
    ),
    "context_packages": (
        "artifacts/theory/round4_context/context_packages.jsonl",
        "6b980d05fc8dc49a13125c138b928e27edb3453a8f601df4d2eff3dcbc56a4c9",
    ),
    "reviewer_input_a": (
        "artifacts/theory/round4_context/inputs_agent_a.jsonl",
        "b767af2b1fccdf4c78d392da96fff4e554441a6803ff71a4e9093f84768658e8",
    ),
    "reviewer_input_b": (
        "artifacts/theory/round4_context/inputs_agent_b.jsonl",
        "1b1abb64cd0dfcba5def7316d887b1547147458434da7263b599f865b9eb57dd",
    ),
    "reviewer_input_c": (
        "artifacts/theory/round4_context/inputs_agent_c.jsonl",
        "5695520fd82d04c6386c207ff8c92c9a9ef54cac8f2112dbf90ed5c93e997eb2",
    ),
    "review_a": (
        "artifacts/theory/round4_context/reviews/reviews_agent_a.jsonl",
        "cff032a9d825ade6be7ae5a68ff944c29226505696bb668a5e522a157f119796",
    ),
    "review_b": (
        "artifacts/theory/round4_context/reviews/reviews_agent_b.jsonl",
        "3e9d5f9ee682978949f467b3e3cd87a0c7f824f5637ae5c6973da8f757fd6bdc",
    ),
    "review_c": (
        "artifacts/theory/round4_context/reviews/reviews_agent_c.jsonl",
        "f3fea5711fcae79465483fa46048ee6fbd71454d8b249af29c1982bdc957678a",
    ),
    "proposals": (
        "artifacts/theory/round4_context/round4_proposals.jsonl",
        "fd8da21eb59108deb2f5139ab6441cbcf26039bd93edef37c5e757258763c29e",
    ),
    "semantic_audit": (
        "data/theory/extraction/round4/semantic_audit.json",
        "6000af1cd9550e5581ec6d53934f5b71b8047db08fc8d6276dfc41adbd935fc2",
    ),
    "semantic_audit_report": (
        "reports/round4_eligible_semantic_audit.md",
        "91bf956270e7fd6cd7759d86bd595c3d31835d4816794c1b111bdfdf4a3b1d3a",
    ),
    "normalization_ledger": (
        "artifacts/theory/round4_context/round4_review_normalization.json",
        "4660a8aaaa85f63b8384e91917330a5b97b1d7d7235348bd0968998f2b69fb9b",
    ),
    "round4_validation_report": (
        "artifacts/theory/round4_context/round4_validation_report.json",
        "0a50dc044434f69773f265c60ce4e8c45b4ce016a955a38f83d7093daf1134a1",
    ),
    "review_contract": (
        "artifacts/theory/round4_context/review_contract.json",
        "63bc56e12f43af84c8d6ce461187dd8a160880537b7c20647d65d1c1e2b8de60",
    ),
    "review_output_schema": (
        "artifacts/theory/round4_context/review_output.schema.json",
        "9c43fcb799b11882063f08ad816e94eb326ab6cc57d34436ce88782f71b7d1e8",
    ),
    "review_prompt": (
        "artifacts/theory/round4_context/review_prompt.md",
        "189b9e5b261a7811e85802c04c5f64f8651d7fc38606865a4d773e6d4e06ebba",
    ),
    "feature_definitions": (
        "artifacts/theory/round4_context/feature_definitions.json",
        "0080309e2220c07e3d31a69f182757a4954b115ce2c116fe158acaef367f89b9",
    ),
    "finalizer_cli": (
        "scripts/finalize_round4.py",
        "337f45454e1294f17258f68718712d4be6589c4c8b3cf0ef4d23174da99b0c50",
    ),
    "rule_registry": (
        "rules/rule_registry.yaml",
        "a82a7fd09c9fe40c950b86b78a56f7a88dedb55249808bc0d6f7fbf49da9d1cf",
    ),
    "rule_pol2": (
        "rules/pol2_rules.euclid",
        "a413f4ae48655c3861164aa2e2b6079fbb8e04e24b6046089ee1e44a5fead5e3",
    ),
    "rule_semantic": (
        "rules/semantic_rules.euclid",
        "8ee47c3205f1e43a5f96fe4f14e3fd20424834dfb5b7caf5106590a2c0965890",
    ),
    "rule_vocabulary": (
        "rules/vocabulary.euclid",
        "feea20af235f32cbdbaa4f9c87e404f7e2105861a5d6e00095ac9103fbc584d0",
    ),
}
FROZEN_INTERNAL_HASHES = {
    "context_manifest": "d559ae6136ee3e1e034303fa613ecce8772aadba6c71ea8339e4236dcfc547a0",
}
FROZEN_SOURCE_FILE_HASHES = {
    "0. 前言.md": "b400699d0e65af1304f2dea8d91fd7bd3e2aba2e0ee25bdee72dd809a89d62ef",
    "1. 爱2、恨2、爱2证明、恨2证明、富爱文明.md": "fe001c8f566391471472b7ae2262a9489c0ccc6f896cb57ce446debb5eae0ea5",
    "2. 爱语.md": "32ab420e9b518319aaec82bb28b8657985a9d09e02ef7e9b6fef554de4011e72",
    "3. PoL2之冥想智慧公理.md": "4891cfeb2ac290533fcf9e9e7b1551d3caa4f5e05f540b142052bed1d46073ab",
    "4. PoL2之伦理对齐协议.md": "1996c703220182ae6a6ddb6bbb58a6246d8dac7811dd58dd0431c988af8e350c",
    "5. AI和人类文明的治理：从恨2证明到爱2证明.md": "3ba936047a9f403dc553980bb38428f39cd5f16be016a54c88478a73c4157c46",
    "6. 富爱文明生产公共化协议.md": "c5d39883a706ac71d6d0e53ed660d0647224168ea0f5b9246f064be9327f8ac6",
    "7. 人类公共福利的治理协议.md": "1865119c289bf578fc4efa22482618852d8dbe5650dfe311cde8434b5dde1fcf",
    "8. 总结.md": "e537a2f086df5e66f6dcc852cd42b1254b78418997701eead3defb6101a991b8",
    "Readme.md": "0990507a9515bc1bb5fc0203d01fdae976510ef532863a57708b50fe79c5945e",
}
FROZEN_OUTPUT_HASHES = {
    "adjudication_round4.jsonl": "3a234f85e92ab8eb722cabfefeca2cbc1ec1fabd00996a74096ed2f3475ab82d",
    "round4/round4_evidence.json": "4bdc392c3af67796ccf0e9bd995e64fcd6028d7dc211cc058c22edc5cd885a84",
    "round4/semantic_audit.json": "6000af1cd9550e5581ec6d53934f5b71b8047db08fc8d6276dfc41adbd935fc2",
    "round4/diff_report.json": "ddd2c6bacaeb512c2146bf744a1932d3cd3a605f91f20570ef3c2543b0713e6a",
}
# END FROZEN_ROUND4_TRUST_ANCHORS

ENVELOPE_FIELDS = {
    "schema",
    "review_contract_id",
    "review_contract_sha256",
    "feature_definitions_sha256",
    "reviewer_slot",
    "ordinal",
    "package",
    "package_sha256",
    "input_sha256",
}


@dataclass(frozen=True)
class Round4FinalizeBundle:
    adjudication: list[dict[str, Any]]
    semantic_audit: dict[str, Any]
    evidence: dict[str, Any]
    diff_report: dict[str, Any]
    files: dict[str, bytes]
    summary: dict[str, Any]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise Round4Error(message)


def _relative_path(path: Path, root: Path) -> str:
    resolved = path.resolve()
    root = root.resolve()
    if resolved.is_relative_to(root):
        return resolved.relative_to(root).as_posix()
    return resolved.as_posix()


def _read_bytes(path: Path, label: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Round4Error(f"cannot read {label} {path}: {exc}") from exc


def _normalized_implementation_text(path: Path | None = None) -> str:
    path = (path or Path(__file__)).resolve()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise Round4Error(f"cannot read finalizer implementation {path}: {exc}") from exc
    begin = "# BEGIN FROZEN_ROUND4_TRUST_ANCHORS\n"
    end = "# END FROZEN_ROUND4_TRUST_ANCHORS\n"
    if text.count(begin) != 1 or text.count(end) != 1:
        raise Round4Error("finalizer trust-anchor marker mismatch")
    start_index = text.index(begin)
    end_index = text.index(end, start_index)
    end_index += len(end)
    trust_block = text[start_index:end_index]
    implementation_pattern = re.compile(
        r'(?m)^FROZEN_IMPLEMENTATION_SHA256 = "[0-9a-f]{64}"$'
    )
    if len(implementation_pattern.findall(trust_block)) != 1:
        raise Round4Error("finalizer implementation hash anchor mismatch")
    trust_block = implementation_pattern.sub(
        'FROZEN_IMPLEMENTATION_SHA256 = "<NORMALIZED>"', trust_block
    )
    output_pattern = re.compile(
        r"(?ms)^FROZEN_OUTPUT_HASHES = \{.*?^\}\n"
    )
    if len(output_pattern.findall(trust_block)) != 1:
        raise Round4Error("finalizer output hash anchor mismatch")
    trust_block = output_pattern.sub(
        "FROZEN_OUTPUT_HASHES = <NORMALIZED>\n", trust_block
    )
    return text[:start_index] + trust_block + text[end_index:]


def implementation_sha256(path: Path | None = None) -> str:
    return sha256_text(_normalized_implementation_text(path))


def _verify_implementation_hash(
    path: Path | None = None,
    *,
    expected: str | None = None,
) -> str:
    actual = implementation_sha256(path)
    pinned = FROZEN_IMPLEMENTATION_SHA256 if expected is None else expected
    _require(
        pinned == actual,
        f"finalizer implementation hash mismatch: expected={pinned} actual={actual}",
    )
    return actual


def _verify_frozen_inputs(
    root: Path,
    paths: dict[str, Path],
    *,
    source_dir: Path,
) -> None:
    for label, (_, expected) in FROZEN_INPUT_HASHES.items():
        path = paths.get(label)
        _require(path is not None, f"frozen input path is not configured: {label}")
        _require(path.is_file(), f"frozen input is missing: {label}: {path}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            "frozen input hash mismatch: "
            f"{label} path={_relative_path(path, root)} expected={expected} actual={actual}",
        )
    for file_name, expected in FROZEN_SOURCE_FILE_HASHES.items():
        path = source_dir / file_name
        _require(path.is_file(), f"frozen source file is missing: {file_name}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            "frozen input hash mismatch: "
            f"source_file path={_relative_path(path, root)} expected={expected} actual={actual}",
        )


def _record_sha256(record: dict[str, Any]) -> str:
    return sha256_text(canonical_json(record))


def adjudication_sha256(record: dict[str, Any]) -> str:
    return sha_without(record, "adjudication_sha256")


def evidence_sha256(record: dict[str, Any]) -> str:
    return sha_without(record, "round4_evidence_sha256")


def artifact_sha256(record: dict[str, Any], field: str) -> str:
    return sha_without(record, field)


def _verify_pinned_output(name: str, content: bytes) -> None:
    expected = FROZEN_OUTPUT_HASHES.get(name)
    if expected == "__PENDING__":
        return
    _require(
        isinstance(expected, str) and re.fullmatch(r"[0-9a-f]{64}", expected) is not None,
        f"frozen output hash is not configured: {name}",
    )
    actual = sha256_bytes(content)
    _require(
        actual == expected,
        f"frozen output hash mismatch: {name} expected={expected} actual={actual}",
    )


def _utf8_span(text: str, start: int, end: int) -> str:
    return f"{len(text[:start].encode('utf-8'))}:{len(text[:end].encode('utf-8'))}"


def _load_semantic_audit(
    root: Path,
    report_path: Path,
    audit_path: Path,
    proposal_path: Path,
    *,
    eligible_ids: set[str],
    proposals_by_id: dict[str, dict[str, Any]],
    packages_by_id: dict[str, dict[str, Any]],
    reviews: dict[str, dict[str, dict[str, Any]]],
    baseline_by_id: dict[str, dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    report_bytes = _read_bytes(report_path, "semantic audit report")
    report_sha256 = sha256_bytes(report_bytes)
    _require(
        report_sha256 == EXPECTED_SEMANTIC_AUDIT_REPORT_SHA256,
        "semantic audit report hash does not match the sealed report",
    )
    try:
        report_text = report_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Round4Error(f"semantic audit report is not UTF-8: {exc}") from exc

    heading_pattern = re.compile(r"(?m)^###\s+\d+\.\s+([^\s]+)\s*$")
    matches = list(heading_pattern.finditer(report_text))
    _require(len(matches) == EXPECTED_ELIGIBLE, f"semantic audit must contain {EXPECTED_ELIGIBLE} decisions")
    verdict_pattern = re.compile(r"(?m)^- 判定：\*\*(ACCEPT|SUSPECT|REJECT)\*\*。[ \t]*$")
    proposed_pattern = re.compile(
        r"(?m)^- Proposed：(candidate|not_feature_with_reason|merged|hold)(?:；.*)?[ \t]*$"
    )
    report_sections: dict[str, dict[str, Any]] = {}
    report_verdicts: dict[str, str] = {}
    report_proposals: dict[str, str] = {}
    for index, match in enumerate(matches):
        source_id = match.group(1)
        _require(source_id in eligible_ids, f"semantic audit contains an unknown eligible source: {source_id}")
        _require(source_id not in report_sections, f"semantic audit contains duplicate source: {source_id}")
        next_decision = matches[index + 1].start() if index + 1 < len(matches) else len(report_text)
        next_top_level = re.search(r"(?m)^##\s+", report_text[match.end():])
        top_level_end = (
            match.end() + next_top_level.start()
            if next_top_level is not None
            else len(report_text)
        )
        end = min(next_decision, top_level_end)
        section = report_text[match.start():end]
        verdicts = verdict_pattern.findall(section)
        _require(len(verdicts) == 1, f"semantic audit section must contain one verdict: {source_id}")
        proposed = proposed_pattern.findall(section)
        _require(len(proposed) == 1, f"semantic audit section must contain one proposal: {source_id}")
        verdict = verdicts[0]
        _require(verdict in SEMANTIC_VERDICTS, f"invalid semantic verdict: {source_id}")
        proposal = proposals_by_id[source_id]
        _require(proposal["proposal"] == "eligible_for_separate_finalization", f"semantic audit source is not eligible: {source_id}")
        _require(proposed[0] == proposal["proposed_disposition"], f"semantic audit proposal drift: {source_id}")
        report_verdicts[source_id] = verdict
        report_proposals[source_id] = proposed[0]
        report_sections[source_id] = {
            "path": _relative_path(report_path, root),
            "sha256": report_sha256,
            "span": _utf8_span(report_text, match.start(), end),
            "offset_unit": "utf8_bytes",
            "excerpt": section,
            "excerpt_sha256": sha256_text(section),
        }
    _require(set(report_sections) == eligible_ids, "semantic report does not cover every eligible proposal exactly")

    verdict_counts = Counter(report_verdicts.values())
    _require(verdict_counts.get("ACCEPT") == EXPECTED_ACCEPT, "semantic ACCEPT count mismatch")
    _require(verdict_counts.get("SUSPECT") == EXPECTED_SUSPECT, "semantic SUSPECT count mismatch")
    _require(verdict_counts.get("REJECT") == EXPECTED_REJECT, "semantic REJECT count mismatch")

    summary_pattern = re.compile(
        r"(?m)^\| (ACCEPT|SUSPECT|REJECT) \| (\d+) \| ([^|]+) \|$"
    )
    summary_rows = summary_pattern.findall(report_text)
    _require(len(summary_rows) == 3, "semantic audit summary table is incomplete")
    summary_ids: dict[str, set[str]] = {}
    for verdict, count_text, id_text in summary_rows:
        _require(verdict not in summary_ids, f"duplicate semantic summary verdict: {verdict}")
        ids = {item.strip() for item in re.split(r"[；;]", id_text) if item.strip()}
        _require(int(count_text) == len(ids), f"semantic summary count mismatch: {verdict}")
        summary_ids[verdict] = ids
    _require(set(summary_ids) == SEMANTIC_VERDICTS, "semantic summary lacks a verdict")
    for verdict in SEMANTIC_VERDICTS:
        detailed = {source_id for source_id, value in report_verdicts.items() if value == verdict}
        _require(detailed == summary_ids[verdict], f"semantic summary IDs mismatch: {verdict}")

    artifact_bytes = _read_bytes(audit_path, "semantic audit artifact")
    try:
        artifact = json.loads(artifact_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise Round4Error(f"cannot parse semantic audit artifact: {exc}") from exc
    _require(isinstance(artifact, dict), "semantic audit artifact root must be an object")
    expected_keys = {
        "audit_counts",
        "audit_date",
        "audit_report",
        "audit_version",
        "blocked_source_ids",
        "decisions",
        "eligible_source_id_count",
        "finalizer_consumable_source_ids",
        "finalizer_policy",
        "report_content_binding",
        "report_ledger_sha256",
        "risk_code_catalog",
        "schema",
        "source_proposals",
    }
    _require(set(artifact) == expected_keys, "semantic audit artifact fields mismatch")
    _require(artifact["schema"] == SEMANTIC_AUDIT_SCHEMA, "semantic audit artifact schema mismatch")
    _require(isinstance(artifact["audit_version"], str) and bool(artifact["audit_version"]), "semantic audit version is empty")
    _require(re.fullmatch(r"\d{4}-\d{2}-\d{2}", artifact["audit_date"]) is not None, "semantic audit date is invalid")
    _require(
        artifact["audit_report"]
        == {"path": _relative_path(report_path, root), "sha256": report_sha256},
        "semantic audit artifact report binding mismatch",
    )
    _require(artifact["eligible_source_id_count"] == EXPECTED_ELIGIBLE, "semantic audit eligible count mismatch")
    _require(
        artifact["audit_counts"]
        == {
            "ACCEPT": EXPECTED_ACCEPT,
            "REJECT": EXPECTED_REJECT,
            "SUSPECT": EXPECTED_SUSPECT,
            "blocked": EXPECTED_SUSPECT + EXPECTED_REJECT,
        },
        "semantic audit artifact counts mismatch",
    )
    _require(
        artifact["source_proposals"]
        == {
            "path": _relative_path(proposal_path, root),
            "sha256": sha256_file(proposal_path),
        },
        "semantic audit proposal binding mismatch",
    )
    expected_content_binding = {
        "canonicalization": "json.dumps(ensure_ascii=False,sort_keys=True,separators=(',',':'))",
        "scope": ["audit_version", "decisions"],
        "self_file_hash_bound": False,
    }
    _require(
        artifact["report_content_binding"] == expected_content_binding,
        "semantic audit report content binding mismatch",
    )
    decisions = artifact["decisions"]
    _require(isinstance(decisions, list) and len(decisions) == EXPECTED_ELIGIBLE, "semantic audit decisions count mismatch")
    expected_order = [
        source_id for source_id in proposals_by_id if source_id in eligible_ids
    ]
    _require(
        [decision.get("source_id") for decision in decisions] == expected_order,
        "semantic audit decision order mismatch",
    )
    _require(
        list(report_sections) == expected_order,
        "semantic audit report order mismatch",
    )
    decision_fields = {
        "audit_report_path",
        "audit_report_sha256",
        "finalizer_consumable",
        "proposal_sha256",
        "proposed_disposition",
        "proposed_feature_ids",
        "risk_codes",
        "source_id",
        "verdict",
    }
    by_source: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        _require(isinstance(decision, dict), "semantic audit decision must be an object")
        _require(set(decision) == decision_fields, "semantic audit decision fields mismatch")
        source_id = decision["source_id"]
        _require(source_id in eligible_ids and source_id not in by_source, f"unknown or duplicate semantic audit source: {source_id}")
        verdict = decision["verdict"]
        _require(verdict in SEMANTIC_VERDICTS, f"invalid semantic verdict: {source_id}")
        _require(verdict == report_verdicts[source_id], f"semantic artifact/report verdict mismatch: {source_id}")
        _require(
            decision["proposed_disposition"] == report_proposals[source_id],
            f"semantic artifact/report proposal mismatch: {source_id}",
        )
        proposal = proposals_by_id[source_id]
        _require(decision["proposal_sha256"] == proposal["proposal_sha256"], f"semantic audit proposal hash mismatch: {source_id}")
        _require(decision["proposed_disposition"] == proposal["proposed_disposition"], f"semantic audit disposition drift: {source_id}")
        _require(decision["proposed_feature_ids"] == proposal["proposed_feature_ids"], f"semantic audit feature drift: {source_id}")
        _require(decision["audit_report_path"] == _relative_path(report_path, root), f"semantic audit report path mismatch: {source_id}")
        _require(decision["audit_report_sha256"] == report_sha256, f"semantic audit report hash mismatch: {source_id}")
        _require(decision["finalizer_consumable"] is (verdict == "ACCEPT"), f"semantic audit consume flag mismatch: {source_id}")
        risk_codes = decision["risk_codes"]
        _require(isinstance(risk_codes, list) and risk_codes == sorted(set(risk_codes)), f"semantic audit risk codes invalid: {source_id}")
        risk_catalog = artifact["risk_code_catalog"]
        _require(set(risk_codes) <= set(risk_catalog), f"semantic audit contains unknown risk code: {source_id}")
        blocking = any(risk_catalog[code]["blocking"] is True for code in risk_codes)
        if verdict == "ACCEPT":
            _require(not blocking, f"ACCEPT has a blocking semantic risk: {source_id}")
        else:
            _require(blocking, f"blocked semantic verdict lacks a blocking risk: {source_id}")
        enriched = copy.deepcopy(decision)
        enriched.update(
            {
                "semantic_audit_file_sha256": sha256_bytes(artifact_bytes),
                "baseline_adjudication_sha256": baseline_by_id[source_id]["adjudication_sha256"],
                "package_sha256": packages_by_id[source_id]["package_sha256"],
                "review_decision_sha256": {
                    slot: reviews[slot][source_id]["decision_sha256"] for slot in REVIEWER_SLOTS
                },
                "review_evidence_sha256": {
                    slot: sha256_text(canonical_json(reviews[slot][source_id]["evidence"]))
                    for slot in REVIEWER_SLOTS
                },
                "target_span": packages_by_id[source_id]["target"]["span"],
                "target_sha256": packages_by_id[source_id]["target"]["sha256"],
                "report_section": report_sections[source_id],
            }
        )
        enriched["round4_semantic_audit_sha256"] = sha_without(
            enriched, "round4_semantic_audit_sha256"
        )
        by_source[source_id] = enriched
    _require(set(by_source) == eligible_ids, "semantic audit artifact coverage mismatch")

    accepted_order = [
        decision["source_id"] for decision in decisions if decision["verdict"] == "ACCEPT"
    ]
    blocked_order = [
        decision["source_id"] for decision in decisions if decision["verdict"] != "ACCEPT"
    ]
    _require(artifact["finalizer_consumable_source_ids"] == accepted_order, "semantic audit consumable IDs mismatch")
    _require(artifact["blocked_source_ids"] == blocked_order, "semantic audit blocked IDs mismatch")
    _require(artifact["finalizer_policy"] == {
        "block_verdicts": ["SUSPECT", "REJECT"],
        "consume_rule": "verdict == ACCEPT",
        "consumes_verdicts": ["ACCEPT"],
    }, "semantic audit finalizer policy mismatch")
    ledger_payload = {
        "audit_version": artifact["audit_version"],
        "decisions": decisions,
    }
    _require(
        artifact["report_ledger_sha256"] == sha256_text(canonical_json(ledger_payload)),
        "semantic audit report ledger hash mismatch",
    )
    return artifact, by_source


def _file_binding(root: Path, path: Path, *, count: int | None = None) -> dict[str, Any]:
    content = _read_bytes(path, "input file")
    value: dict[str, Any] = {
        "path": _relative_path(path, root),
        "sha256": sha256_bytes(content),
    }
    if count is not None:
        value["count"] = count
    return value


def _validate_baseline(
    root: Path,
    baseline_path: Path,
    source_catalog_path: Path,
    source_dir: Path,
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, str]]:
    rows = read_jsonl(baseline_path)
    _require(len(rows) == EXPECTED_COVERAGE, f"baseline count must be {EXPECTED_COVERAGE}")
    by_source: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(rows, 1):
        source_id = row.get("source_id")
        _require(isinstance(source_id, str) and bool(source_id), f"baseline row {index} has no source_id")
        _require(source_id not in by_source, f"duplicate baseline source_id: {source_id}")
        _require(row.get("status") in {"resolved", "hold"}, f"invalid baseline status: {source_id}")
        _require(
            row.get("adjudication_sha256") == adjudication_sha256(row),
            f"baseline adjudication hash mismatch: {source_id}",
        )
        if row["status"] == "resolved":
            _require(row.get("agreement") is True, f"resolved baseline lacks agreement: {source_id}")
            _require(row.get("final_disposition") != "hold", f"resolved baseline is hold: {source_id}")
        else:
            _require(row.get("agreement") is False, f"hold baseline has agreement: {source_id}")
            _require(row.get("final_disposition") == "hold", f"hold baseline has non-hold disposition: {source_id}")
        by_source[source_id] = row

    with source_catalog_path.open(encoding="utf-8", newline="") as handle:
        catalog_rows = list(csv.DictReader(handle))
    _require(len(catalog_rows) == EXPECTED_COVERAGE, f"source catalog count must be {EXPECTED_COVERAGE}")
    catalog_by_id = {row["source_id"]: row for row in catalog_rows}
    _require(len(catalog_by_id) == EXPECTED_COVERAGE, "source catalog has duplicate source_id")
    _require(set(catalog_by_id) == set(by_source), "baseline and source catalog IDs differ")
    catalog_hash = sha256_file(source_catalog_path)

    source_cache: dict[str, str] = {}
    source_hashes: dict[str, str] = {}
    for source_id, row in by_source.items():
        catalog = catalog_by_id[source_id]
        _require(row.get("source_span") == catalog["source_span"], f"source span drift: {source_id}")
        _require(row.get("source_snapshot_sha256") == catalog_hash, f"source snapshot drift: {source_id}")
        file_name = catalog["chapter_path"].split("#", 1)[0]
        if file_name not in source_cache:
            content = _read_bytes(source_dir / file_name, "source file")
            source_cache[file_name] = content.decode("utf-8")
            source_hashes[file_name] = sha256_bytes(content)
        source_text = source_cache[file_name]
        start, end, span_hash = parse_span(row["source_span"])
        _require(start < end <= len(source_text), f"baseline source span invalid: {source_id}")
        _require(span_hash == source_hashes[file_name], f"baseline source file hash mismatch: {source_id}")
    return rows, by_source, source_hashes


def _validate_package_units(package: dict[str, Any], source_text: str) -> None:
    source_id = package.get("source_id")
    _require(isinstance(source_id, str) and bool(source_id), "context package has no source_id")
    _require(package.get("package_sha256") == sha_without(package, "package_sha256"), f"package hash mismatch: {source_id}")
    target = package.get("target")
    _require(isinstance(target, dict), f"package target missing: {source_id}")
    _require(target.get("source_id") == source_id, f"package target source mismatch: {source_id}")
    start, end, _ = parse_span(target.get("span"), with_hash=False)
    _require(start < end <= len(source_text), f"target span invalid: {source_id}")
    target_text = target.get("text")
    _require(isinstance(target_text, str) and target_text, f"target text missing: {source_id}")
    _require(source_text[start:end] == target_text, f"target excerpt not bound to absolute span: {source_id}")
    _require(target.get("sha256") == sha256_text(target_text), f"target excerpt hash mismatch: {source_id}")

    for unit_key in ("previous_unit", "next_unit"):
        unit = package.get(unit_key)
        if unit is None:
            continue
        unit_start, unit_end, _ = parse_span(unit.get("span"), with_hash=False)
        _require(0 <= unit_start < unit_end <= len(source_text), f"{unit_key} span invalid: {source_id}")
        unit_text = unit.get("text")
        _require(source_text[unit_start:unit_end] == unit_text, f"{unit_key} excerpt drift: {source_id}")
        _require(unit.get("sha256") == sha256_text(unit_text), f"{unit_key} excerpt hash mismatch: {source_id}")

    views = package.get("views")
    _require(isinstance(views, dict) and set(views) == {"local", "section"}, f"package views invalid: {source_id}")
    for tier, view in views.items():
        view_start, view_end, _ = parse_span(view.get("span"), with_hash=False)
        _require(0 <= view_start < view_end <= len(source_text), f"{tier} view span invalid: {source_id}")
        view_text = view.get("text")
        _require(source_text[view_start:view_end] == view_text, f"{tier} view drift: {source_id}")
        _require(view.get("sha256") == sha256_text(view_text), f"{tier} view hash mismatch: {source_id}")


def _validate_envelopes(
    inputs_by_slot: dict[str, list[dict[str, Any]]],
    packages: list[dict[str, Any]],
    manifest: dict[str, Any],
) -> None:
    package_by_id = {package["source_id"]: package for package in packages}
    contract_sha = manifest["bindings"]["review_contract"]["sha256"]
    feature_sha = manifest["bindings"]["feature_definitions"]["sha256"]
    for slot in REVIEWER_SLOTS:
        rows = inputs_by_slot[slot]
        _require(len(rows) == EXPECTED_HOLD_COUNT, f"reviewer input count mismatch: {slot}")
        seen: set[str] = set()
        ordinals: set[int] = set()
        for envelope in rows:
            _require(set(envelope) == ENVELOPE_FIELDS, f"reviewer input fields mismatch: {slot}")
            _require(envelope.get("schema") == "pol2-round4-review-input-v1", f"reviewer input schema mismatch: {slot}")
            _require(envelope.get("review_contract_id") == CONTRACT_ID, f"reviewer input contract ID mismatch: {slot}")
            _require(envelope.get("review_contract_sha256") == contract_sha, f"reviewer input contract hash mismatch: {slot}")
            _require(envelope.get("feature_definitions_sha256") == feature_sha, f"reviewer input feature hash mismatch: {slot}")
            _require(envelope.get("reviewer_slot") == slot, f"reviewer input slot mismatch: {slot}")
            _require(envelope.get("input_sha256") == sha_without(envelope, "input_sha256"), f"reviewer input hash mismatch: {slot}")
            package = envelope.get("package")
            _require(isinstance(package, dict), f"reviewer input package missing: {slot}")
            source_id = package.get("source_id")
            _require(isinstance(source_id, str) and source_id not in seen, f"duplicate reviewer input source: {slot}")
            ordinal = envelope.get("ordinal")
            _require(isinstance(ordinal, int) and ordinal not in ordinals, f"duplicate reviewer input ordinal: {slot}")
            _require(0 <= ordinal < EXPECTED_HOLD_COUNT, f"reviewer input ordinal out of range: {slot}")
            _require(package == packages[ordinal], f"reviewer input package is not the sealed package: {source_id}")
            _require(envelope.get("package_sha256") == package.get("package_sha256"), f"reviewer input package hash mismatch: {source_id}")
            seen.add(source_id)
            ordinals.add(ordinal)
        _require(seen == set(package_by_id), f"reviewer input coverage mismatch: {slot}")
        _require(ordinals == set(range(EXPECTED_HOLD_COUNT)), f"reviewer input ordinals are not contiguous: {slot}")


def _expected_proposal(
    baseline: dict[str, Any],
    package: dict[str, Any],
    reviews: list[dict[str, Any]],
) -> dict[str, Any]:
    source_id = package["source_id"]
    proposal: dict[str, Any] = {
        "schema": "pol2-round4-proposal-v1",
        "source_id": source_id,
        "baseline_status": baseline.get("status"),
        "baseline_adjudication_sha256": baseline.get("adjudication_sha256"),
        "package_sha256": package["package_sha256"],
        "proposal": "remain_hold",
        "reason": "not_evaluated",
    }
    answers = {(row["disposition"], tuple(row["candidate_feature_ids"])) for row in reviews}
    hold_count = sum(row["disposition"] == "hold" for row in reviews)
    if hold_count == len(REVIEWER_SLOTS):
        proposal["reason"] = "reviewer_hold"
    elif hold_count:
        proposal["reason"] = "two_of_three_not_sufficient"
    elif len(answers) != 1:
        proposal["reason"] = "review_disagreement"
    else:
        disposition, candidates = next(iter(answers))
        proposal.update(
            {
                "proposal": "eligible_for_separate_finalization",
                "reason": "3_of_3_exact_non_hold",
                "proposed_disposition": disposition,
                "proposed_feature_ids": list(candidates),
                "reviewer_tiers": [row["tier_used"] for row in reviews],
                "reviewer_target_bindings": [row["target_binding"] for row in reviews],
                "review_decision_sha256": {
                    slot: reviews[index]["decision_sha256"]
                    for index, slot in enumerate(REVIEWER_SLOTS)
                },
            }
        )
    # round4_context.py's sealed v1 ledger hashes remain-hold proposals before
    # the review-specific reason is filled in, and only rehashes eligible rows.
    # The full proposal is still compared below, so this compatibility rule does
    # not let a reason or status mutation bypass review recomputation.
    if proposal["proposal"] == "remain_hold":
        hash_payload = dict(proposal)
        hash_payload["reason"] = "not_evaluated"
        proposal["proposal_sha256"] = sha_without(hash_payload, "proposal_sha256")
    else:
        proposal["proposal_sha256"] = sha_without(proposal, "proposal_sha256")
    return proposal


def _validate_promoted_decision(
    proposal: dict[str, Any],
    reviews: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    _require(proposal["proposal"] == "eligible_for_separate_finalization", f"proposal is not eligible: {proposal['source_id']}")
    _require(proposal["reason"] == "3_of_3_exact_non_hold", f"proposal reason mismatch: {proposal['source_id']}")
    answers = {(row["disposition"], tuple(row["candidate_feature_ids"])) for row in reviews}
    _require(len(answers) == 1, f"proposal is not unanimous: {proposal['source_id']}")
    _require(all(row["disposition"] != "hold" for row in reviews), f"hold blocks promotion: {proposal['source_id']}")
    disposition, features = next(iter(answers))
    _require(disposition == proposal["proposed_disposition"], f"proposal disposition drift: {proposal['source_id']}")
    _require(list(features) == proposal["proposed_feature_ids"], f"proposal feature drift: {proposal['source_id']}")
    if disposition in {"candidate", "merged"}:
        _require(bool(features), f"candidate promotion has no features: {proposal['source_id']}")
    else:
        _require(disposition == "not_feature_with_reason", f"unsupported non-hold disposition: {proposal['source_id']}")
        _require(not features, f"not-feature promotion carries features: {proposal['source_id']}")
        _require(all(row["evidence"] for row in reviews), f"not-feature promotion lacks evidence: {proposal['source_id']}")
    return disposition, list(features)


def _review_hash_block(
    source_id: str,
    package: dict[str, Any],
    reviews: dict[str, dict[str, Any]],
    review_files: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    return {
        "review_files": {
            slot: copy.deepcopy(review_files[f"reviews_agent_{slot}.jsonl"])
            for slot in REVIEWER_SLOTS
        },
        "review_record_sha256": {
            slot: sha256_text(canonical_json(reviews[slot])) for slot in REVIEWER_SLOTS
        },
        "review_decision_sha256": {
            slot: reviews[slot]["decision_sha256"] for slot in REVIEWER_SLOTS
        },
        "review_input_sha256": {
            slot: reviews[slot]["input_sha256"] for slot in REVIEWER_SLOTS
        },
        "package_sha256": package["package_sha256"],
        "prompt_sha256": manifest["bindings"]["review_prompt"]["sha256"],
        "review_contract_sha256": manifest["bindings"]["review_contract"]["sha256"],
        "review_output_schema_sha256": manifest["bindings"]["review_output_schema"]["sha256"],
        "feature_definitions_sha256": manifest["bindings"]["feature_definitions"]["sha256"],
        "manifest_sha256": manifest["manifest_sha256"],
        "source_id": source_id,
    }


def _review_bundle(
    reviews: dict[str, dict[str, Any]],
    review_files: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    return {
        slot: {
            "review_file_sha256": review_files[f"reviews_agent_{slot}.jsonl"]["sha256"],
            "review_record_sha256": sha256_text(canonical_json(reviews[slot])),
            "review": copy.deepcopy(reviews[slot]),
        }
        for slot in REVIEWER_SLOTS
    }


def _review_summary(
    reviews: dict[str, dict[str, Any]],
    review_files: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    summaries: dict[str, Any] = {}
    for slot in REVIEWER_SLOTS:
        review = reviews[slot]
        summaries[slot] = {
            "review_file_sha256": review_files[f"reviews_agent_{slot}.jsonl"]["sha256"],
            "review_record_sha256": sha256_text(canonical_json(review)),
            "decision_sha256": review["decision_sha256"],
            "disposition": review["disposition"],
            "candidate_feature_ids": copy.deepcopy(review["candidate_feature_ids"]),
            "target_binding": review["target_binding"],
            "tier_used": review["tier_used"],
            "rationale": review["rationale"],
            "evidence_sha256": sha256_text(canonical_json(review["evidence"])),
            "context_resolution_sha256": sha256_text(canonical_json(review["context_resolution"])),
        }
    return summaries


def _target_context_bridge(
    package: dict[str, Any],
    reviews: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    return {
        "source_file": package["source_file"],
        "source_file_sha256": package["source_file_sha256"],
        "package_sha256": package["package_sha256"],
        "target_role": package["target_role"],
        "target": copy.deepcopy(package["target"]),
        "dependency_flags": copy.deepcopy(package["dependency_flags"]),
        "section_path": copy.deepcopy(package["section_path"]),
        "views": copy.deepcopy(package["views"]),
        "reviewer_resolutions": {
            slot: copy.deepcopy(reviews[slot]["context_resolution"])
            for slot in REVIEWER_SLOTS
        },
    }


def _semantic_reason(reviews: dict[str, dict[str, Any]]) -> str:
    rationales: list[str] = []
    for slot in REVIEWER_SLOTS:
        rationale = reviews[slot]["rationale"]
        if rationale not in rationales:
            rationales.append(rationale)
    return " | ".join(rationales)


def _hashed_evidence_record(record: dict[str, Any]) -> dict[str, Any]:
    value = copy.deepcopy(record)
    value["round4_evidence_sha256"] = ""
    value["round4_evidence_sha256"] = evidence_sha256(value)
    return value


def _preserved_evidence(baseline: dict[str, Any]) -> dict[str, Any]:
    return _hashed_evidence_record(
        {
            "schema": EVIDENCE_SCHEMA,
            "version": FINALIZE_VERSION,
            "source_id": baseline["source_id"],
            "category": "preserved_resolved",
            "round4_reviewed": False,
            "status": baseline["status"],
            "final_disposition": baseline["final_disposition"],
            "baseline_adjudication_sha256": baseline["adjudication_sha256"],
            "reason": "Historical Round3 resolved record preserved; no Round4 semantic review is claimed.",
        }
    )


def _hold_evidence(
    baseline: dict[str, Any],
    package: dict[str, Any],
    proposal: dict[str, Any],
    reviews: dict[str, dict[str, Any]],
    review_files: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
    semantic_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "schema": EVIDENCE_SCHEMA,
        "version": FINALIZE_VERSION,
        "source_id": baseline["source_id"],
        "category": "remain_hold",
        "round4_reviewed": True,
        "status": "hold",
        "final_disposition": "hold",
        "reason": (
            f"semantic_gate_{semantic_audit['verdict']}"
            if semantic_audit is not None
            else proposal["reason"]
        ),
        "baseline_adjudication_sha256": baseline["adjudication_sha256"],
        "package_sha256": package["package_sha256"],
        "proposal_sha256": proposal["proposal_sha256"],
        "target": copy.deepcopy(package["target"]),
        "reviews": _review_summary(reviews, review_files),
        "review_hashes": _review_hash_block(
            baseline["source_id"], package, reviews, review_files, manifest
        ),
    }
    if semantic_audit is not None:
        value["semantic_audit"] = copy.deepcopy(semantic_audit)
    return _hashed_evidence_record(value)


def _promoted_evidence(
    baseline: dict[str, Any],
    package: dict[str, Any],
    proposal: dict[str, Any],
    reviews: dict[str, dict[str, Any]],
    review_files: dict[str, dict[str, Any]],
    manifest: dict[str, Any],
    disposition: str,
    features: list[str],
    semantic_audit: dict[str, Any],
) -> dict[str, Any]:
    return _hashed_evidence_record(
        {
            "schema": EVIDENCE_SCHEMA,
            "version": FINALIZE_VERSION,
            "source_id": baseline["source_id"],
            "category": "promoted_round4",
            "round4_reviewed": True,
            "status": "resolved",
            "final_disposition": disposition,
            "candidate_feature_ids": features,
            "reason": _semantic_reason(reviews),
            "proposal_reason": proposal["reason"],
            "semantic_audit_verdict": semantic_audit["verdict"],
            "baseline_adjudication_sha256": baseline["adjudication_sha256"],
            "package_sha256": package["package_sha256"],
            "proposal_sha256": proposal["proposal_sha256"],
            "target_context": _target_context_bridge(package, reviews),
            "reviews": _review_bundle(reviews, review_files),
            "semantic_audit": copy.deepcopy(semantic_audit),
            "review_hashes": _review_hash_block(
                baseline["source_id"], package, reviews, review_files, manifest
            ),
        }
    )


def _promoted_record(
    baseline: dict[str, Any],
    evidence: dict[str, Any],
    contract: dict[str, Any],
) -> dict[str, Any]:
    record = copy.deepcopy(baseline)
    review_models = sorted(
        {
            review["review"]["model_version"]
            for review in evidence["reviews"].values()
        }
    )
    record.update(
        {
            "status": "resolved",
            "agreement": True,
            "difference_type": "none",
            "final_disposition": evidence["final_disposition"],
            "round": 4,
            "round4_status": "resolved",
            "round4_outcome": "promoted_round4",
            "round4_reviewed": True,
            "round4_baseline_adjudication_sha256": baseline["adjudication_sha256"],
            "round4_evidence": copy.deepcopy(evidence),
            "round4_evidence_sha256": evidence["round4_evidence_sha256"],
            "round4_manifest_sha256": evidence["review_hashes"]["manifest_sha256"],
            "round4_proposal_sha256": evidence["proposal_sha256"],
            "round4_semantic_audit_sha256": evidence["semantic_audit"][
                "round4_semantic_audit_sha256"
            ],
            "round4_semantic_audit_file_sha256": evidence["semantic_audit"][
                "semantic_audit_file_sha256"
            ],
            "round4_semantic_audit_verdict": evidence["semantic_audit_verdict"],
            "round4_context_id": contract["contract_id"],
            "round4_model_versions": review_models,
            "resolver_kind": "round4_unanimous_semantic_audited_finalizer",
            "resolver_agent_run_id": f"round4-finalizer-{evidence['proposal_sha256'][:16]}",
            "resolver_context_id": CONTRACT_ID,
            "resolution": "Round4 三份独立 review 完全一致，且语义审计为 ACCEPT；目标、上下文、证据和各层哈希已重新校验。",
            "adjudication_sha256": "",
        }
    )
    record["adjudication_sha256"] = adjudication_sha256(record)
    return record


def _build_input_hashes(
    root: Path,
    baseline_path: Path,
    context_dir: Path,
    reviews_dir: Path,
    proposal_path: Path,
    semantic_audit_report_path: Path,
    semantic_audit_path: Path,
    normalization_ledger_path: Path,
    implementation_hash: str,
    source_catalog_path: Path,
    source_hashes: dict[str, str],
) -> dict[str, Any]:
    review_files = {
        f"reviews_agent_{slot}.jsonl": _file_binding(
            root,
            reviews_dir / f"reviews_agent_{slot}.jsonl",
            count=EXPECTED_HOLD_COUNT,
        )
        for slot in REVIEWER_SLOTS
    }
    manifest_path = context_dir / "manifest.json"
    manifest = read_json(manifest_path)
    return {
        "baseline_adjudication": _file_binding(
            root, baseline_path, count=EXPECTED_COVERAGE
        ),
        "context_manifest": {
            **_file_binding(root, manifest_path),
            "manifest_sha256": manifest["manifest_sha256"],
        },
        "proposals": _file_binding(root, proposal_path, count=EXPECTED_HOLD_COUNT),
        "semantic_audit_report": _file_binding(root, semantic_audit_report_path),
        "semantic_audit_gate": _file_binding(
            root, semantic_audit_path, count=EXPECTED_ELIGIBLE
        ),
        "normalization_ledger": _file_binding(root, normalization_ledger_path),
        "round4_validation_report": _file_binding(
            root, context_dir / "round4_validation_report.json"
        ),
        "reviews": review_files,
        "context_packages": _file_binding(
            root, context_dir / "context_packages.jsonl", count=EXPECTED_HOLD_COUNT
        ),
        "reviewer_inputs": {
            slot: _file_binding(
                root,
                context_dir / f"inputs_agent_{slot}.jsonl",
                count=EXPECTED_HOLD_COUNT,
            )
            for slot in REVIEWER_SLOTS
        },
        "review_contract": _file_binding(root, context_dir / "review_contract.json"),
        "review_output_schema": _file_binding(
            root, context_dir / "review_output.schema.json"
        ),
        "review_prompt": _file_binding(root, context_dir / "review_prompt.md"),
        "feature_definitions": _file_binding(
            root, context_dir / "feature_definitions.json"
        ),
        "source_catalog": _file_binding(
            root, source_catalog_path, count=EXPECTED_COVERAGE
        ),
        "source_files": [
            {
                "path": _relative_path(root / "data/theory/PoL" / file_name, root),
                "sha256": digest,
            }
            for file_name, digest in sorted(source_hashes.items())
        ],
        "finalizer_cli": _file_binding(
            root, root / "scripts/finalize_round4.py"
        ),
        "finalizer_implementation": {
            "path": _relative_path(Path(__file__), root),
            "sha256": implementation_hash,
            "digest_scope": "utf8_source_with_frozen_trust_anchor_block_normalized",
        },
    }


def _validate_final_records(
    baseline: list[dict[str, Any]],
    baseline_by_id: dict[str, dict[str, Any]],
    final_records: list[dict[str, Any]],
    promoted_ids: set[str],
    evidence_by_id: dict[str, dict[str, Any]],
) -> None:
    _require(len(final_records) == EXPECTED_COVERAGE, "final record count mismatch")
    _require([row["source_id"] for row in final_records] == [row["source_id"] for row in baseline], "final record order changed")
    seen: set[str] = set()
    for record in final_records:
        source_id = record["source_id"]
        _require(source_id not in seen, f"duplicate final source_id: {source_id}")
        _require(record.get("adjudication_sha256") == adjudication_sha256(record), f"final adjudication hash mismatch: {source_id}")
        seen.add(source_id)
        if source_id in promoted_ids:
            _require(record["status"] == "resolved", f"promoted record remains unresolved: {source_id}")
            _require(record.get("round4_reviewed") is True, f"promoted record lacks Round4 attestation: {source_id}")
            evidence = evidence_by_id[source_id]
            _require(record.get("round4_evidence") == evidence, f"promoted evidence artifact mismatch: {source_id}")
            _require(record.get("round4_evidence_sha256") == evidence_sha256(evidence), f"promoted evidence hash mismatch: {source_id}")
            _require(len(evidence.get("reviews", {})) == len(REVIEWER_SLOTS), f"promoted review evidence incomplete: {source_id}")
        else:
            _require(record == baseline_by_id[source_id], f"non-promoted record changed: {source_id}")


def _build_output_hashes(files: dict[str, bytes]) -> dict[str, Any]:
    return {
        "adjudication_round4": {
            "count": EXPECTED_COVERAGE,
            "sha256": sha256_bytes(files["adjudication_round4.jsonl"]),
        },
        "round4_evidence": {
            "count": EXPECTED_COVERAGE,
            "sha256": sha256_bytes(files["round4/round4_evidence.json"]),
        },
        "semantic_audit": {
            "count": EXPECTED_ELIGIBLE,
            "sha256": sha256_bytes(files["round4/semantic_audit.json"]),
        },
    }


def build_round4_finalization(
    root: Path,
    *,
    context_dir: Path | None = None,
    reviews_dir: Path | None = None,
    proposal_path: Path | None = None,
    baseline_path: Path | None = None,
    semantic_audit_report_path: Path | None = None,
    semantic_audit_path: Path | None = None,
    normalization_ledger_path: Path | None = None,
    source_catalog_path: Path | None = None,
    source_dir: Path | None = None,
) -> Round4FinalizeBundle:
    root = root.resolve()
    context_dir = (context_dir or root / DEFAULT_CONTEXT_DIR).resolve()
    reviews_dir = (reviews_dir or context_dir / "reviews").resolve()
    proposal_path = (proposal_path or context_dir / "round4_proposals.jsonl").resolve()
    baseline_path = (baseline_path or root / DEFAULT_BASELINE).resolve()
    semantic_audit_report_path = (
        semantic_audit_report_path or root / DEFAULT_SEMANTIC_AUDIT_REPORT
    ).resolve()
    semantic_audit_path = (
        semantic_audit_path or root / DEFAULT_SEMANTIC_AUDIT
    ).resolve()
    normalization_ledger_path = (
        normalization_ledger_path
        or context_dir / "round4_review_normalization.json"
    ).resolve()
    source_catalog_path = (source_catalog_path or root / "data/theory/source_catalog.csv").resolve()
    source_dir = (source_dir or root / "data/theory/PoL").resolve()

    implementation_hash_at_start = _verify_implementation_hash()
    frozen_paths = {
        "baseline_adjudication": baseline_path,
        "source_catalog": source_catalog_path,
        "context_manifest": context_dir / "manifest.json",
        "context_packages": context_dir / "context_packages.jsonl",
        "reviewer_input_a": context_dir / "inputs_agent_a.jsonl",
        "reviewer_input_b": context_dir / "inputs_agent_b.jsonl",
        "reviewer_input_c": context_dir / "inputs_agent_c.jsonl",
        "review_a": reviews_dir / "reviews_agent_a.jsonl",
        "review_b": reviews_dir / "reviews_agent_b.jsonl",
        "review_c": reviews_dir / "reviews_agent_c.jsonl",
        "proposals": proposal_path,
        "semantic_audit": semantic_audit_path,
        "semantic_audit_report": semantic_audit_report_path,
        "normalization_ledger": normalization_ledger_path,
        "round4_validation_report": context_dir / "round4_validation_report.json",
        "review_contract": context_dir / "review_contract.json",
        "review_output_schema": context_dir / "review_output.schema.json",
        "review_prompt": context_dir / "review_prompt.md",
        "feature_definitions": context_dir / "feature_definitions.json",
        "finalizer_cli": root / "scripts/finalize_round4.py",
        "rule_registry": root / "rules/rule_registry.yaml",
        "rule_pol2": root / "rules/pol2_rules.euclid",
        "rule_semantic": root / "rules/semantic_rules.euclid",
        "rule_vocabulary": root / "rules/vocabulary.euclid",
    }
    _verify_frozen_inputs(root, frozen_paths, source_dir=source_dir)

    baseline_before = _read_bytes(baseline_path, "baseline adjudication")
    baseline, baseline_by_id, source_hashes = _validate_baseline(
        root, baseline_path, source_catalog_path, source_dir
    )
    baseline_counts = Counter(row["status"] for row in baseline)
    _require(
        dict(baseline_counts)
        == {"resolved": EXPECTED_BASELINE_RESOLVED, "hold": EXPECTED_HOLD_COUNT},
        "baseline status counts are not the frozen 271/157 split",
    )

    validate_context_artifacts(root, context_dir)
    manifest = read_json(context_dir / "manifest.json")
    contract = read_json(context_dir / "review_contract.json")
    review_schema = read_json(context_dir / "review_output.schema.json")
    _require(contract.get("schema") == CONTRACT_SCHEMA, "review contract schema mismatch")
    _require(contract.get("contract_id") == CONTRACT_ID, "review contract ID mismatch")
    _require(review_schema.get("$id") == "pol2-round4-review-output-v1", "review output schema ID mismatch")
    _require(manifest.get("manifest_sha256") == sha_without(manifest, "manifest_sha256"), "manifest self-hash mismatch")
    _require(
        manifest.get("manifest_sha256") == FROZEN_INTERNAL_HASHES["context_manifest"],
        "frozen internal manifest hash mismatch: "
        f"expected={FROZEN_INTERNAL_HASHES['context_manifest']} "
        f"actual={manifest.get('manifest_sha256')}",
    )

    packages = read_jsonl(context_dir / "context_packages.jsonl")
    _require(len(packages) == EXPECTED_HOLD_COUNT, "context package count mismatch")
    packages_by_id = {package["source_id"]: package for package in packages}
    _require(len(packages_by_id) == EXPECTED_HOLD_COUNT, "duplicate context package source_id")
    baseline_hold_ids = {source_id for source_id, row in baseline_by_id.items() if row["status"] == "hold"}
    _require(set(packages_by_id) == baseline_hold_ids, "context package set is not the baseline hold set")
    _require(set(manifest["hold_source_ids"]) == baseline_hold_ids, "manifest hold set mismatch")

    source_cache: dict[str, str] = {}
    for package in packages:
        file_name = package["source_file"]
        if file_name not in source_cache:
            source_cache[file_name] = _read_bytes(source_dir / file_name, "source file").decode("utf-8")
        _require(package["source_file_sha256"] == sha256_text(source_cache[file_name]), f"package source file hash mismatch: {package['source_id']}")
        _validate_package_units(package, source_cache[file_name])

    inputs_by_slot = {
        slot: read_jsonl(context_dir / f"inputs_agent_{slot}.jsonl")
        for slot in REVIEWER_SLOTS
    }
    _validate_envelopes(inputs_by_slot, packages, manifest)

    review_files: dict[str, dict[str, Any]] = {}
    reviews: dict[str, dict[str, dict[str, Any]]] = {}
    for slot in REVIEWER_SLOTS:
        path = reviews_dir / f"reviews_agent_{slot}.jsonl"
        rows = read_jsonl(path)
        _require(len(rows) == EXPECTED_HOLD_COUNT, f"reviewer output count mismatch: {slot}")
        review_files[path.name] = _file_binding(root, path, count=EXPECTED_HOLD_COUNT)
        by_source: dict[str, dict[str, Any]] = {}
        for row in rows:
            source_id = row.get("source_id")
            _require(isinstance(source_id, str) and bool(source_id), f"reviewer {slot} has a row without source_id")
            _require(source_id not in by_source, f"reviewer {slot} has duplicate source_id: {source_id}")
            by_source[source_id] = row
        _require(set(by_source) == set(packages_by_id), f"reviewer {slot} coverage mismatch")
        for source_id, review in by_source.items():
            package = packages_by_id[source_id]
            _validate_review(
                review,
                inputs_by_slot[slot][next(
                    index for index, envelope in enumerate(inputs_by_slot[slot])
                    if envelope["package"]["source_id"] == source_id
                )],
                source_text=source_cache[package["source_file"]],
                feature_ids=set(contract["feature_ids"]),
                prompt_sha256=manifest["bindings"]["review_prompt"]["sha256"],
            )
        reviews[slot] = by_source

    reviewed_by_source = {
        source_id: [reviews[slot][source_id] for slot in REVIEWER_SLOTS]
        for source_id in packages_by_id
    }
    proposal_rows = read_jsonl(proposal_path)
    _require(len(proposal_rows) == EXPECTED_HOLD_COUNT, "proposal count mismatch")
    proposals_by_id = {row.get("source_id"): row for row in proposal_rows}
    _require(len(proposals_by_id) == EXPECTED_HOLD_COUNT, "duplicate proposal source_id")
    _require(set(proposals_by_id) == set(packages_by_id), "proposal coverage mismatch")
    for source_id, proposal in proposals_by_id.items():
        expected = _expected_proposal(
            baseline_by_id[source_id], packages_by_id[source_id], reviewed_by_source[source_id]
        )
        _require(proposal == expected, f"proposal does not recompute from reviews: {source_id}")
        _require(
            proposal.get("proposal_sha256") == expected["proposal_sha256"],
            f"proposal hash mismatch: {source_id}",
        )

    eligible_ids = {
        source_id
        for source_id, proposal in proposals_by_id.items()
        if proposal["proposal"] == "eligible_for_separate_finalization"
    }
    not_yet_accepted_ids = set(packages_by_id) - eligible_ids
    _require(len(eligible_ids) == EXPECTED_ELIGIBLE, f"eligible proposal count must be {EXPECTED_ELIGIBLE}")
    _require(
        len(not_yet_accepted_ids) == EXPECTED_HOLD_COUNT - EXPECTED_ELIGIBLE,
        "non-unanimous hold count mismatch",
    )

    decisions: dict[str, tuple[str, list[str]]] = {}
    for source_id in eligible_ids:
        decisions[source_id] = _validate_promoted_decision(
            proposals_by_id[source_id], reviewed_by_source[source_id]
        )
    semantic_audit, semantic_audit_by_id = _load_semantic_audit(
        root,
        semantic_audit_report_path,
        semantic_audit_path,
        proposal_path,
        eligible_ids=eligible_ids,
        proposals_by_id=proposals_by_id,
        packages_by_id=packages_by_id,
        reviews=reviews,
        baseline_by_id=baseline_by_id,
    )
    accepted_ids = {
        source_id
        for source_id, record in semantic_audit_by_id.items()
        if record["verdict"] == "ACCEPT"
    }
    _require(len(accepted_ids) == EXPECTED_PROMOTED, "ACCEPT gate count mismatch")
    disposition_counts = Counter(
        decisions[source_id][0] for source_id in accepted_ids
    )
    _require(disposition_counts.get("candidate") == EXPECTED_CANDIDATE, "promoted candidate count mismatch")
    _require(disposition_counts.get("not_feature_with_reason") == EXPECTED_NOT_FEATURE, "promoted not-feature count mismatch")
    _require(set(disposition_counts) == {"candidate", "not_feature_with_reason"}, "unexpected promoted disposition")
    _require(
        len(set(packages_by_id) - accepted_ids) == EXPECTED_REMAIN_HOLD,
        "remaining hold count must be 139 after semantic gating",
    )
    semantic_audit_bytes = _read_bytes(semantic_audit_path, "semantic audit artifact")

    input_hashes = _build_input_hashes(
        root,
        baseline_path,
        context_dir,
        reviews_dir,
        proposal_path,
        semantic_audit_report_path,
        semantic_audit_path,
        normalization_ledger_path,
        implementation_hash_at_start,
        source_catalog_path,
        source_hashes,
    )
    _require(input_hashes["context_manifest"]["sha256"] == sha256_file(context_dir / "manifest.json"), "manifest input hash mismatch")
    _require(input_hashes["baseline_adjudication"]["sha256"] == sha256_file(baseline_path), "baseline input hash mismatch")

    evidence_records: list[dict[str, Any]] = []
    evidence_by_id: dict[str, dict[str, Any]] = {}
    final_records: list[dict[str, Any]] = []
    promoted_ids: set[str] = set()
    for baseline_record in baseline:
        source_id = baseline_record["source_id"]
        if baseline_record["status"] == "resolved":
            evidence = _preserved_evidence(baseline_record)
            evidence_records.append(evidence)
            evidence_by_id[source_id] = evidence
            final_records.append(copy.deepcopy(baseline_record))
            continue
        if source_id in accepted_ids:
            disposition, features = decisions[source_id]
            evidence = _promoted_evidence(
                baseline_record,
                packages_by_id[source_id],
                proposals_by_id[source_id],
                {slot: reviews[slot][source_id] for slot in REVIEWER_SLOTS},
                review_files,
                manifest,
                disposition,
                features,
                semantic_audit_by_id[source_id],
            )
            final_record = _promoted_record(baseline_record, evidence, contract)
            promoted_ids.add(source_id)
        else:
            semantic_record = semantic_audit_by_id.get(source_id)
            evidence = _hold_evidence(
                baseline_record,
                packages_by_id[source_id],
                proposals_by_id[source_id],
                {slot: reviews[slot][source_id] for slot in REVIEWER_SLOTS},
                review_files,
                manifest,
                semantic_record,
            )
            final_record = copy.deepcopy(baseline_record)
        evidence_records.append(evidence)
        evidence_by_id[source_id] = evidence
        final_records.append(final_record)

    _validate_final_records(
        baseline, baseline_by_id, final_records, promoted_ids, evidence_by_id
    )
    final_counts = Counter(row["status"] for row in final_records)
    _require(
        dict(final_counts)
        == {"resolved": EXPECTED_BASELINE_RESOLVED + EXPECTED_PROMOTED, "hold": EXPECTED_REMAIN_HOLD},
        "final status counts do not equal 289/139",
    )

    not_feature_ids = {
        source_id
        for source_id in accepted_ids
        if decisions[source_id][0] == "not_feature_with_reason"
    }
    for source_id in not_feature_ids:
        evidence = evidence_by_id[source_id]
        _require(bool(evidence["reason"]), f"unanimous not-feature reason missing: {source_id}")
        _require(bool(evidence["reviews"]), f"unanimous not-feature review evidence missing: {source_id}")
        _require(all(item["review"]["evidence"] for item in evidence["reviews"].values()), f"unanimous not-feature source evidence missing: {source_id}")

    summary = {
        "coverage": EXPECTED_COVERAGE,
        "baseline_statuses": {
            "resolved": EXPECTED_BASELINE_RESOLVED,
            "hold": EXPECTED_HOLD_COUNT,
        },
        "categories": {
            "preserved_resolved": EXPECTED_BASELINE_RESOLVED,
            "promoted_round4": EXPECTED_PROMOTED,
            "remain_hold": EXPECTED_REMAIN_HOLD,
        },
        "promoted_dispositions": {
            "candidate": EXPECTED_CANDIDATE,
            "not_feature_with_reason": EXPECTED_NOT_FEATURE,
        },
        "eligible_unanimous": EXPECTED_ELIGIBLE,
        "semantic_gate": {
            "ACCEPT": EXPECTED_ACCEPT,
            "SUSPECT": EXPECTED_SUSPECT,
            "REJECT": EXPECTED_REJECT,
        },
        "final_statuses": {
            "resolved": EXPECTED_BASELINE_RESOLVED + EXPECTED_PROMOTED,
            "hold": EXPECTED_REMAIN_HOLD,
        },
        "round4_reviewed": EXPECTED_HOLD_COUNT,
        "round4_unchanged_historical_resolved": EXPECTED_BASELINE_RESOLVED,
    }

    evidence_artifact: dict[str, Any] = {
        "artifact": "round4_evidence",
        "schema": EVIDENCE_SCHEMA,
        "version": FINALIZE_VERSION,
        "input_hashes": input_hashes,
        "summary": summary,
        "semantic_audit_artifact_sha256": sha256_bytes(semantic_audit_bytes),
        "records": evidence_records,
        "record_count": EXPECTED_COVERAGE,
    }
    evidence_artifact["artifact_sha256"] = artifact_sha256(
        evidence_artifact, "artifact_sha256"
    )

    adjudication_bytes = jsonl_bytes(final_records)
    evidence_bytes = json_bytes(evidence_artifact)
    files_without_diff: dict[str, bytes] = {
        "adjudication_round4.jsonl": adjudication_bytes,
        "round4/round4_evidence.json": evidence_bytes,
        "round4/semantic_audit.json": semantic_audit_bytes,
    }
    output_hashes = _build_output_hashes(files_without_diff)

    preserved_rows: list[dict[str, Any]] = []
    promoted_rows: list[dict[str, Any]] = []
    remain_rows: list[dict[str, Any]] = []
    final_by_id = {row["source_id"]: row for row in final_records}
    for baseline_record in baseline:
        source_id = baseline_record["source_id"]
        final_record = final_by_id[source_id]
        if baseline_record["status"] == "resolved":
            preserved_rows.append(
                {
                    "source_id": source_id,
                    "status": "resolved",
                    "final_disposition": baseline_record["final_disposition"],
                    "baseline_adjudication_sha256": baseline_record["adjudication_sha256"],
                    "final_adjudication_sha256": final_record["adjudication_sha256"],
                    "round4_reviewed": False,
                    "exact_record_copy": True,
                }
            )
        elif source_id in accepted_ids:
            evidence = evidence_by_id[source_id]
            promoted_rows.append(
                {
                    "source_id": source_id,
                    "baseline_status": "hold",
                    "status": "resolved",
                    "final_disposition": final_record["final_disposition"],
                    "candidate_feature_ids": final_record.get("round4_evidence", {}).get("candidate_feature_ids", []),
                    "baseline_adjudication_sha256": baseline_record["adjudication_sha256"],
                    "final_adjudication_sha256": final_record["adjudication_sha256"],
                    "round4_evidence_sha256": final_record["round4_evidence_sha256"],
                    "package_sha256": evidence["package_sha256"],
                    "proposal_sha256": evidence["proposal_sha256"],
                    "semantic_audit_verdict": evidence["semantic_audit_verdict"],
                    "semantic_audit_sha256": evidence["semantic_audit"][
                        "round4_semantic_audit_sha256"
                    ],
                    "semantic_audit_file_sha256": evidence["semantic_audit"][
                        "semantic_audit_file_sha256"
                    ],
                    "review_hashes": copy.deepcopy(evidence["review_hashes"]),
                }
            )
        else:
            evidence = evidence_by_id[source_id]
            semantic_record = evidence.get("semantic_audit")
            remain_rows.append(
                {
                    "source_id": source_id,
                    "status": "hold",
                    "final_disposition": "hold",
                    "baseline_adjudication_sha256": baseline_record["adjudication_sha256"],
                    "final_adjudication_sha256": final_record["adjudication_sha256"],
                    "package_sha256": evidence["package_sha256"],
                    "proposal_sha256": evidence["proposal_sha256"],
                    "reason": evidence["reason"],
                    "semantic_audit_verdict": (
                        semantic_record["verdict"] if semantic_record is not None else None
                    ),
                    "semantic_audit_sha256": (
                        semantic_record["round4_semantic_audit_sha256"]
                        if semantic_record is not None
                        else None
                    ),
                    "semantic_audit_file_sha256": (
                        semantic_record["semantic_audit_file_sha256"]
                        if semantic_record is not None
                        else None
                    ),
                    "review_hashes": copy.deepcopy(evidence["review_hashes"]),
                }
            )

    _require(len(preserved_rows) == EXPECTED_BASELINE_RESOLVED, "preserved diff count mismatch")
    _require(len(promoted_rows) == EXPECTED_PROMOTED, "promoted diff count mismatch")
    _require(len(remain_rows) == EXPECTED_REMAIN_HOLD, "remain-hold diff count mismatch")

    diff_report: dict[str, Any] = {
        "artifact": "round4_diff_report",
        "schema": DIFF_SCHEMA,
        "version": FINALIZE_VERSION,
        "record_count": EXPECTED_COVERAGE,
        "summary": summary,
        "input_hashes": input_hashes,
        "output_hashes": output_hashes,
        "preserved_resolved": preserved_rows,
        "promoted_round4": promoted_rows,
        "remain_hold": remain_rows,
    }
    diff_report["report_sha256"] = artifact_sha256(diff_report, "report_sha256")
    diff_bytes = json_bytes(diff_report)
    files = {
        "adjudication_round4.jsonl": adjudication_bytes,
        "round4/round4_evidence.json": evidence_bytes,
        "round4/semantic_audit.json": semantic_audit_bytes,
        "round4/diff_report.json": diff_bytes,
    }

    _require(_read_bytes(baseline_path, "baseline adjudication") == baseline_before, "baseline changed during finalization")
    for name, content in files.items():
        _verify_pinned_output(name, content)
    implementation_hash_at_end = implementation_sha256()
    _require(
        implementation_hash_at_end == implementation_hash_at_start,
        "finalizer implementation hash mismatch during execution: "
        f"startup={implementation_hash_at_start} end={implementation_hash_at_end}",
    )
    return Round4FinalizeBundle(
        adjudication=final_records,
        semantic_audit=semantic_audit,
        evidence=evidence_artifact,
        diff_report=diff_report,
        files=files,
        summary={
            **summary,
            "adjudication_round4_sha256": output_hashes["adjudication_round4"]["sha256"],
            "round4_evidence_sha256": output_hashes["round4_evidence"]["sha256"],
            "semantic_audit_sha256": output_hashes["semantic_audit"]["sha256"],
            "diff_report_sha256": sha256_bytes(diff_bytes),
            "evidence_artifact_sha256": evidence_artifact["artifact_sha256"],
            "semantic_audit_artifact_sha256": sha256_bytes(semantic_audit_bytes),
            "diff_artifact_sha256": diff_report["report_sha256"],
        },
    )


def _atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def _resolve_output_paths(
    root: Path,
    adjudication_path: Path | None,
    evidence_path: Path | None,
    semantic_audit_path: Path | None,
    diff_path: Path | None,
) -> tuple[Path, Path, Path, Path]:
    adjudication_path = (adjudication_path or root / DEFAULT_ADJUDICATION).resolve()
    evidence_path = (evidence_path or root / DEFAULT_EVIDENCE).resolve()
    semantic_audit_path = (
        semantic_audit_path or root / DEFAULT_SEMANTIC_AUDIT
    ).resolve()
    diff_path = (diff_path or root / DEFAULT_DIFF).resolve()
    paths = (adjudication_path, evidence_path, semantic_audit_path, diff_path)
    _require(len(set(paths)) == 4, "output paths must be distinct")
    for path in paths:
        _require(path.name in {"adjudication_round4.jsonl", "round4_evidence.json", "semantic_audit.json", "diff_report.json"}, f"unexpected output filename: {path.name}")
    _require(adjudication_path.name == "adjudication_round4.jsonl", "adjudication output filename mismatch")
    _require(evidence_path.name == "round4_evidence.json", "evidence output filename mismatch")
    _require(semantic_audit_path.name == "semantic_audit.json", "semantic audit output filename mismatch")
    _require(diff_path.name == "diff_report.json", "diff output filename mismatch")
    return adjudication_path, evidence_path, semantic_audit_path, diff_path


def write_round4_outputs(
    root: Path,
    bundle: Round4FinalizeBundle,
    *,
    adjudication_path: Path | None = None,
    evidence_path: Path | None = None,
    semantic_audit_path: Path | None = None,
    diff_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    for name, content in bundle.files.items():
        _verify_pinned_output(name, content)
    adjudication_path, evidence_path, semantic_audit_path, diff_path = _resolve_output_paths(
        root, adjudication_path, evidence_path, semantic_audit_path, diff_path
    )
    _atomic_write(adjudication_path, bundle.files["adjudication_round4.jsonl"])
    _atomic_write(evidence_path, bundle.files["round4/round4_evidence.json"])
    _atomic_write(semantic_audit_path, bundle.files["round4/semantic_audit.json"])
    _atomic_write(diff_path, bundle.files["round4/diff_report.json"])
    return validate_round4_outputs(
        root,
        bundle,
        adjudication_path=adjudication_path,
        evidence_path=evidence_path,
        semantic_audit_path=semantic_audit_path,
        diff_path=diff_path,
    )


def validate_round4_outputs(
    root: Path,
    bundle: Round4FinalizeBundle,
    *,
    adjudication_path: Path | None = None,
    evidence_path: Path | None = None,
    semantic_audit_path: Path | None = None,
    diff_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    adjudication_path, evidence_path, semantic_audit_path, diff_path = _resolve_output_paths(
        root, adjudication_path, evidence_path, semantic_audit_path, diff_path
    )
    expected = {
        adjudication_path: bundle.files["adjudication_round4.jsonl"],
        evidence_path: bundle.files["round4/round4_evidence.json"],
        semantic_audit_path: bundle.files["round4/semantic_audit.json"],
        diff_path: bundle.files["round4/diff_report.json"],
    }
    names_by_path = {
        adjudication_path: "adjudication_round4.jsonl",
        evidence_path: "round4/round4_evidence.json",
        semantic_audit_path: "round4/semantic_audit.json",
        diff_path: "round4/diff_report.json",
    }
    for path, name in names_by_path.items():
        _require(path.is_file(), f"missing finalized output: {path}")
        actual = sha256_file(path)
        pinned = FROZEN_OUTPUT_HASHES.get(name)
        _require(
            isinstance(pinned, str) and re.fullmatch(r"[0-9a-f]{64}", pinned) is not None,
            f"frozen output hash is not configured: {name}",
        )
        _require(
            actual == pinned,
            f"frozen output hash mismatch: {name} expected={pinned} actual={actual}",
        )
    for path, content in expected.items():
        _require(path.read_bytes() == content, f"finalized output failed deterministic validation: {path}")

    rows = read_jsonl(adjudication_path)
    _require(len(rows) == EXPECTED_COVERAGE, "written adjudication count mismatch")
    seen: set[str] = set()
    for row in rows:
        source_id = row["source_id"]
        _require(source_id not in seen, f"written adjudication duplicate: {source_id}")
        _require(row.get("adjudication_sha256") == adjudication_sha256(row), f"written adjudication hash mismatch: {source_id}")
        seen.add(source_id)

    evidence = read_json(evidence_path)
    _require(evidence.get("artifact_sha256") == artifact_sha256(evidence, "artifact_sha256"), "evidence artifact hash mismatch")
    _require(evidence.get("record_count") == EXPECTED_COVERAGE, "evidence artifact count mismatch")
    semantic_audit = read_json(semantic_audit_path)
    _require(
        semantic_audit.get("report_ledger_sha256")
        == sha256_text(canonical_json({
            "audit_version": semantic_audit.get("audit_version"),
            "decisions": semantic_audit.get("decisions"),
        })),
        "semantic audit report ledger hash mismatch",
    )
    _require(
        semantic_audit.get("eligible_source_id_count") == EXPECTED_ELIGIBLE,
        "semantic audit artifact count mismatch",
    )
    diff = read_json(diff_path)
    _require(diff.get("report_sha256") == artifact_sha256(diff, "report_sha256"), "diff report hash mismatch")
    _require(diff.get("record_count") == EXPECTED_COVERAGE, "diff report count mismatch")
    return {
        "status": "validated",
        **bundle.summary,
        "adjudication_path": _relative_path(adjudication_path, root),
        "evidence_path": _relative_path(evidence_path, root),
        "semantic_audit_path": _relative_path(semantic_audit_path, root),
        "diff_path": _relative_path(diff_path, root),
    }


def finalize_round4(
    root: Path,
    *,
    context_dir: Path | None = None,
    reviews_dir: Path | None = None,
    proposal_path: Path | None = None,
    baseline_path: Path | None = None,
    semantic_audit_report_path: Path | None = None,
    adjudication_path: Path | None = None,
    evidence_path: Path | None = None,
    semantic_audit_path: Path | None = None,
    diff_path: Path | None = None,
    check: bool = False,
) -> dict[str, Any]:
    root = root.resolve()
    bundle = build_round4_finalization(
        root,
        context_dir=context_dir,
        reviews_dir=reviews_dir,
        proposal_path=proposal_path,
        baseline_path=baseline_path,
        semantic_audit_report_path=semantic_audit_report_path,
        semantic_audit_path=semantic_audit_path,
    )
    if check:
        return validate_round4_outputs(
            root,
            bundle,
            adjudication_path=adjudication_path,
            evidence_path=evidence_path,
            semantic_audit_path=semantic_audit_path,
            diff_path=diff_path,
        )
    return write_round4_outputs(
        root,
        bundle,
        adjudication_path=adjudication_path,
        evidence_path=evidence_path,
        semantic_audit_path=semantic_audit_path,
        diff_path=diff_path,
    )
