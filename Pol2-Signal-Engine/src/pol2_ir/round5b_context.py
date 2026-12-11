"""Deterministic Round 5b dispute-closure package.

Round 5b reopens only the ambiguous feature cells from the 110 Round 5 source
proposals that remain hold. Closed cells are carried forward as immutable facts.
No adjudication is written by this module.
"""

from __future__ import annotations

import copy
import json
import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .round4_context import (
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
    EVIDENCE_FIELDS,
    FORBIDDEN_INPUT_KEYS,
    FEATURE_DEFINITIONS_SHA256,
    REVIEWER_SLOTS,
    TARGET_BINDINGS,
    TARGET_BRIDGE_FIELDS,
    TIERS,
    Round5Error,
    _validate_evidence,
    _walk_keys,
    validate_round5_aggregation_artifacts,
    validate_round5_context_artifacts,
)


ROUND5B_VERSION = "pol2-round5b-dispute-closure-v1"
CONTRACT_ID = "pol2-round5b-dispute-closure-review-v1"
SELECTION_POLICY = "round5-remain-hold-open-cells-v1"
EXPECTED_SOURCE_COUNT = 111
EXPECTED_OPEN_CELL_COUNT = 449
EXPECTED_FIXED_CELL_COUNT = 328

UNIFIED_DECISION_HASH_SCOPE = "review_record_without_decision_sha256"
LEGACY_REVIEW_B_DECISION_HASH_SCOPE = "cell_decisions_canonical_json"
ROUND5B_REVIEW_B_ORIGINAL_SHA256 = (
    "80fbfe11b5a1d88cf2e176ef0c1fe99d52ed162981eb5a6f6e160bb13317e2e4"
)
ROUND5B_REVIEW_B_NORMALIZED_SHA256 = (
    "ea2c19295afb344d8273b1887d246fe87274d896a08e87193e29837ce1ec8ec7"
)
ROUND5B_REVIEW_NORMALIZATION_LEDGER_SHA256 = (
    "fa927dca8349a61a10f6ce4cbb4ec67c3599945ceaebec7161d136da2105cdc0"
)
ROUND5B_REVIEW_NORMALIZATION_LEDGER_INTERNAL_SHA256 = (
    "3cbdfefc27e1469ac11ae0d94d74f2409ff29ab62e3eacfd4981b764286f7410"
)

DEFAULT_ROUND5_DIR = Path("artifacts/theory/round5_context")
DEFAULT_OUTPUT = Path("artifacts/theory/round5b_context")
DEFAULT_REVIEW_NORMALIZATION_LEDGER = Path(
    "data/theory/extraction/round5b/review_normalization.json"
)

ROUND5_SOURCE_PROPOSALS_SHA256 = (
    "0f62bc6263e23960f57e59593b341dfb9c31076f069ca89d0005aada516de830"
)
ROUND5_FEATURE_MATRIX_SHA256 = (
    "8e6aa84d72a505e93be980aa96b009cd34e71991d63a8fedcf1a13eaea0ed03d"
)
ROUND5_REVIEW_VALIDATION_SHA256 = (
    "fe61a0c3d9434895d853db0f62f1203a17343d8d68d35cee6195ea71b9f25a97"
)
ROUND5_REVIEW_VALIDATION_INTERNAL_SHA256 = (
    "92357737391595a39ec5b3f2e3547f5417e5065edda0ff48a00a55e7aa82d9df"
)
ROUND5_ADJUDICATION_SHA256 = (
    "dfffa4dcabbf850b05e2fb4055c97a657a94755974ceeefd4f9527b191c7b3dc"
)
ROUND5_SEMANTIC_AUDIT_SHA256 = (
    "68cf0ebacf2339dd79ebbe656d1ad5d0e815c907bd8bb5232826fb9afd4aa17b"
)
ROUND5_SEMANTIC_REPORT_SHA256 = (
    "0ded8b022ca6defb4ace4adf390ac4c01325ee92db8e4c684da34d10c4bd7ffa"
)
ROUND5_INPUTS_SHA256 = {
    "a": "8d27d2eea48142fb1f92210d7ec39712a08b3dd2c5b53de0d04090af35bfb763",
    "b": "a078a79c561ff2a4e4957ff933d7af54cc326f9b70fcb9c10df45561cf65d208",
    "c": "1adcc11d24b640e500f47afaf5357706eaf6089dc067fd3a5cc5151d0de647b8",
}
ROUND5_REVIEW_CONTRACT_SHA256 = (
    "4ea9ffe6ab66a9ba39f71b72721969e1c5248a5cdc947973008ce0c90083de66"
)
ROUND5_REVIEW_SCHEMA_SHA256 = (
    "a8cd92534d97ae3fb9d81b55d340c837d281df4b6016b6ef500b3cd7d8cb7441"
)
ROUND5_REVIEW_PROMPT_SHA256 = (
    "6950c9b6e95f9c30d76938e7f92dc95a626a2263bb14db743e191949c4789732"
)
ROUND5_CONTEXT_MANIFEST_SHA256 = (
    "1753423d576936aaedc15cc3e71c9b91cb350b94536693834ca69eb1ae356cc4"
)
ROUND5_CONTEXT_MANIFEST_INTERNAL_SHA256 = (
    "ba674e0676a91b0f919d14bc31a8db05057434ef40d51d13df111e8996318df1"
)
ROUND5_CONTEXT_PACKAGES_SHA256 = (
    "a0eb39f4b4fa3c3497a6ebbdab812ca1733b83d224b95065e984106d8b74f474"
)
ROUND5_REVIEWS_SHA256 = {
    "a": "db7b4d644849f3eec49b7dc66890581932f8bebed6e3e875a1ebb7f3ed554ee4",
    "b": "d663b107088ba8dff775d4c4039a0202054b67603b20aee97a2b7dd5c361c867",
    "c": "347af0f39e0691cdedc1650110949c6c4386c2c615c424f8df53b7c6254f823b",
}
ROUND5B_CONTEXT_MANIFEST_SHA256 = (
    "5d892ce25e50010e5c042dffef3437852dbe218e3dd29f2de8b777173d961992"
)
ROUND5B_CONTEXT_MANIFEST_INTERNAL_SHA256 = (
    "74125a13fd84b00975bccbd13fe9e77cd61e539535c1f337614559899c934788"
)
ROUND5B_CONTEXT_PACKAGES_SHA256 = (
    "d675276b3a926df9039f25db5f8856c86c7474d3a62129b7e932392980fdd6c0"
)
ROUND5B_INPUTS_SHA256 = {
    "a": "7579cd99a3255533218ec1bb5bf5478b96b0efcbca990f0d25d0585819233ab2",
    "b": "7e248072f253eb451d55a050ba874b258a031d1481e17a77ddecfaae07011647",
    "c": "32a0ca21755839783f8d638a8b5ac88adea6f44eb26a713fb2ade247a99ee09a",
}
ROUND5B_REVIEWS_SHA256 = {
    "a": "b9667a47d93b5a9593d378c71a9aef4521fd84363044aef4f85e2d1afa3edc9b",
    "b": "ea2c19295afb344d8273b1887d246fe87274d896a08e87193e29837ce1ec8ec7",
    "c": "3a94fb385969cf31d80b3f614170160e8e16407c6288db615b671d5246e6ced7",
}
ROUND5B_REVIEW_CONTRACT_SHA256 = (
    "6d568fefeb74a668204b443f7d4ebe6b23a3c9a379fe12238b1f1fbc7d5c7278"
)
ROUND5B_REVIEW_SCHEMA_SHA256 = (
    "f58d75b9ca39329708d15c478e9ac4a79db8b620bf6f342730942abf682530cf"
)
ROUND5B_REVIEW_PROMPT_SHA256 = (
    "e4a5c13fa74490c02ba9408baaf640f1ed927b48b58d59afb88df69f2fcb9a1a"
)
FROZEN_AGGREGATION_OUTPUT_HASHES = {
    "round5b_feature_matrix.jsonl": "d7ba2de2befea2e854ad645ef114ff3b3ce596c33256c75b4d9d2d1c7cc9eee4",
    "round5b_source_proposals.jsonl": "18ac6018849e37dea26676bed8e949f38099c49a552daad02138f1bca619c9b0",
    "round5b_review_validation.json": "04f7a4bd9d6896d02505d26de91f2e6950980533a8284f905822d40d6bfd1921",
}

PERSPECTIVES = {
    "a": {
        "id": "required_fact_checklist",
        "summary": "逐 required fact 打卡：只按缺少或已出现的必要事实判断。",
    },
    "b": {
        "id": "overlabel_prosecutor",
        "summary": "反例/过度标签 prosecutor：主动寻找否定、单向关系和名词枚举风险。",
    },
    "c": {
        "id": "context_minimality_exception",
        "summary": "上下文最小性与例外裁决：只接受能明确回指 target 的最小 bridge，并处理保护性例外。",
    },
}

VERDICTS = {"supported", "not_supported"}
DECISION_FIELDS = {
    "feature_id",
    "verdict",
    "evidence",
    "missing_required_facts",
    "required_facts",
    "exception_scope",
    "rationale",
}
REVIEW_FIELDS = {
    "source_id",
    "reviewer_slot",
    "input_sha256",
    "package_sha256",
    "prompt_sha256",
    "model_version",
    "runtime_context_id",
    "target_binding",
    "tier_used",
    "cell_decisions",
    "decision_sha256",
}
FORBIDDEN_5B_INPUT_KEYS = FORBIDDEN_INPUT_KEYS - {"rationale"}
DECISION_HASH_SCOPES = {
    slot: UNIFIED_DECISION_HASH_SCOPE for slot in REVIEWER_SLOTS
}


class Round5BError(ValueError):
    def __init__(self, errors: str | Iterable[str]) -> None:
        items = [errors] if isinstance(errors, str) else [str(item) for item in errors]
        self.errors = items
        super().__init__("\n".join(items))


@dataclass(frozen=True)
class Round5BContextBundle:
    packages: list[dict[str, Any]]
    inputs: dict[str, list[dict[str, Any]]]
    contract: dict[str, Any]
    schema: dict[str, Any]
    prompt: str
    manifest: dict[str, Any]
    files: dict[str, bytes]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise Round5BError(message)


def _read_bytes(path: Path, label: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Round5BError(f"cannot read {label} {path}: {exc}") from exc


def _relative(path: Path, root: Path) -> str:
    resolved = path.resolve()
    root = root.resolve()
    if resolved.is_relative_to(root):
        return resolved.relative_to(root).as_posix()
    return resolved.as_posix()


def _write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    os.replace(temporary, path)


def _exact_keys(value: dict[str, Any], fields: set[str], label: str) -> None:
    actual = set(value)
    _require(
        actual == fields,
        f"{label} fields mismatch: missing={sorted(fields - actual)} extra={sorted(actual - fields)}",
    )


def _ensure_hash(path: Path, expected: str, label: str) -> None:
    _require(path.is_file(), f"missing Round5b input: {label}: {path}")
    actual = sha256_file(path)
    _require(
        actual == expected,
        f"frozen input hash mismatch: {label} expected={expected} actual={actual}",
    )


def _review_decision_hash(review: dict[str, Any], slot: str) -> str:
    _require(slot in REVIEWER_SLOTS, f"unknown reviewer slot: {slot}")
    return sha_without(review, "decision_sha256")


def _review_normalization_fingerprints(
    rows: list[dict[str, Any]],
) -> dict[str, str]:
    dispositions = [
        {
            "source_id": row["source_id"],
            "decisions": [
                {
                    "feature_id": decision["feature_id"],
                    "verdict": decision["verdict"],
                }
                for decision in row["cell_decisions"]
            ],
        }
        for row in rows
    ]
    cell_decisions = [row["cell_decisions"] for row in rows]
    evidence = [
        [decision["evidence"] for decision in row["cell_decisions"]]
        for row in rows
    ]
    rationale = [
        [decision["rationale"] for decision in row["cell_decisions"]]
        for row in rows
    ]
    non_decision_fields = [
        {key: value for key, value in row.items() if key != "decision_sha256"}
        for row in rows
    ]
    payloads = {
        "disposition": dispositions,
        "cell_decisions": cell_decisions,
        "evidence": evidence,
        "rationale": rationale,
        "all_non_decision_fields": non_decision_fields,
    }
    return {
        name: sha256_text(canonical_json(payload))
        for name, payload in payloads.items()
    }


def _build_round5b_review_b_normalization(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
) -> dict[str, Any]:
    review_path = reviews_dir / "reviews_agent_b.jsonl"
    raw_before = _read_bytes(review_path, "legacy Round5b reviewer B output")
    actual_original_sha = sha256_bytes(raw_before)
    _require(
        actual_original_sha == ROUND5B_REVIEW_B_ORIGINAL_SHA256,
        "legacy Round5b reviewer B hash mismatch: "
        f"expected={ROUND5B_REVIEW_B_ORIGINAL_SHA256} actual={actual_original_sha}",
    )
    rows_before = [
        json.loads(line)
        for line in raw_before.decode("utf-8").splitlines()
        if line.strip()
    ]
    _require(
        len(rows_before) == EXPECTED_SOURCE_COUNT,
        f"legacy Round5b reviewer B row count mismatch: {len(rows_before)}",
    )
    seen_sources: set[str] = set()
    rows_after = copy.deepcopy(rows_before)
    row_receipts: list[dict[str, Any]] = []
    for ordinal, (before, after) in enumerate(zip(rows_before, rows_after)):
        source_id = before.get("source_id")
        _require(
            isinstance(source_id, str) and source_id,
            f"legacy Round5b reviewer B source missing: row={ordinal}",
        )
        _require(
            source_id not in seen_sources,
            f"legacy Round5b reviewer B duplicate source: {source_id}",
        )
        seen_sources.add(source_id)
        _exact_keys(before, REVIEW_FIELDS, f"legacy Round5b review b/{source_id}")
        _require(
            before["reviewer_slot"] == "b",
            f"legacy Round5b reviewer B slot mismatch: {source_id}",
        )
        recomputed_legacy = sha256_text(canonical_json(before["cell_decisions"]))
        _require(
            before["decision_sha256"] == recomputed_legacy,
            "legacy Round5b reviewer B cell-decisions hash mismatch: "
            f"{source_id} stored={before['decision_sha256']} "
            f"recomputed={recomputed_legacy}",
        )
        after["decision_sha256"] = sha_without(after, "decision_sha256")
        payload_before = sha_without(before, "decision_sha256")
        payload_after = sha_without(after, "decision_sha256")
        _require(
            payload_before == payload_after,
            f"Round5b reviewer B non-hash payload changed: {source_id}",
        )
        row_receipts.append(
            {
                "ordinal": ordinal,
                "source_id": source_id,
                "previous_decision_sha256": before["decision_sha256"],
                "recomputed_legacy_cell_decisions_sha256": recomputed_legacy,
                "normalized_full_row_sha256": after["decision_sha256"],
                "non_decision_payload_sha256_before": payload_before,
                "non_decision_payload_sha256_after": payload_after,
            }
        )
    fingerprints_before = _review_normalization_fingerprints(rows_before)
    fingerprints_after = _review_normalization_fingerprints(rows_after)
    unchanged_checks = {
        name: {
            "before_sha256": fingerprints_before[name],
            "after_sha256": fingerprints_after[name],
            "unchanged": fingerprints_before[name] == fingerprints_after[name],
        }
        for name in fingerprints_before
    }
    _require(
        all(item["unchanged"] for item in unchanged_checks.values()),
        "Round5b reviewer B normalization changed a non-hash field group",
    )
    other_reviews = {
        slot: sha256_file(reviews_dir / f"reviews_agent_{slot}.jsonl")
        for slot in ("a", "c")
    }
    _require(
        other_reviews["a"] == ROUND5B_REVIEWS_SHA256["a"],
        "Round5b reviewer A changed during reviewer B normalization",
    )
    _require(
        other_reviews["c"] == ROUND5B_REVIEWS_SHA256["c"],
        "Round5b reviewer C changed during reviewer B normalization",
    )
    normalized_bytes = jsonl_bytes(rows_after)
    ledger: dict[str, Any] = {
        "schema": "pol2-round5b-review-normalization-v1",
        "version": ROUND5B_VERSION,
        "reviewer_slot": "b",
        "original": {
            "path": _relative(review_path, output_dir),
            "sha256": actual_original_sha,
            "row_count": len(rows_before),
        },
        "normalized": {
            "path": _relative(review_path, output_dir),
            "sha256": sha256_bytes(normalized_bytes),
            "row_count": len(rows_after),
        },
        "hash_scope_change": {
            "from": LEGACY_REVIEW_B_DECISION_HASH_SCOPE,
            "to": UNIFIED_DECISION_HASH_SCOPE,
            "only_review_field_changed": "decision_sha256",
        },
        "unchanged_checks": unchanged_checks,
        "other_reviews": other_reviews,
        "rows": row_receipts,
        "ledger_sha256": "",
    }
    ledger["ledger_sha256"] = sha_without(ledger, "ledger_sha256")
    return {
        "normalized_bytes": normalized_bytes,
        "normalized_sha256": sha256_bytes(normalized_bytes),
        "ledger": ledger,
        "ledger_bytes": json_bytes(ledger),
        "ledger_sha256": ledger["ledger_sha256"],
    }


def _validate_round5b_review_b_normalization(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
    ledger_path: Path,
) -> dict[str, Any]:
    _require(
        ROUND5B_REVIEW_B_NORMALIZED_SHA256 != "__PENDING__"
        and ROUND5B_REVIEW_NORMALIZATION_LEDGER_SHA256 != "__PENDING__",
        "Round5b reviewer normalization pins are not finalized",
    )
    review_path = reviews_dir / "reviews_agent_b.jsonl"
    _ensure_hash(
        review_path,
        ROUND5B_REVIEW_B_NORMALIZED_SHA256,
        "normalized Round5b reviewer B output",
    )
    _ensure_hash(
        ledger_path,
        ROUND5B_REVIEW_NORMALIZATION_LEDGER_SHA256,
        "Round5b reviewer normalization ledger",
    )
    ledger = read_json(ledger_path)
    _require(
        ledger.get("schema") == "pol2-round5b-review-normalization-v1",
        "Round5b reviewer normalization ledger schema mismatch",
    )
    _require(
        ledger.get("version") == ROUND5B_VERSION,
        "Round5b reviewer normalization ledger version mismatch",
    )
    _require(
        ledger.get("reviewer_slot") == "b",
        "Round5b reviewer normalization ledger slot mismatch",
    )
    _require(
        ledger.get("ledger_sha256") == sha_without(ledger, "ledger_sha256"),
        "Round5b reviewer normalization internal ledger hash mismatch",
    )
    _require(
        ledger.get("ledger_sha256")
        == ROUND5B_REVIEW_NORMALIZATION_LEDGER_INTERNAL_SHA256,
        "Round5b reviewer normalization internal ledger pin mismatch",
    )
    original = ledger.get("original", {})
    normalized = ledger.get("normalized", {})
    _require(
        original.get("sha256") == ROUND5B_REVIEW_B_ORIGINAL_SHA256,
        "Round5b reviewer normalization original hash pin mismatch",
    )
    _require(
        original.get("row_count") == EXPECTED_SOURCE_COUNT,
        "Round5b reviewer normalization original count mismatch",
    )
    _require(
        normalized.get("sha256") == ROUND5B_REVIEW_B_NORMALIZED_SHA256,
        "Round5b reviewer normalization output hash pin mismatch",
    )
    _require(
        normalized.get("row_count") == EXPECTED_SOURCE_COUNT,
        "Round5b reviewer normalization output count mismatch",
    )
    _require(
        ledger.get("hash_scope_change")
        == {
            "from": LEGACY_REVIEW_B_DECISION_HASH_SCOPE,
            "to": UNIFIED_DECISION_HASH_SCOPE,
            "only_review_field_changed": "decision_sha256",
        },
        "Round5b reviewer normalization hash-scope receipt mismatch",
    )
    other_reviews = ledger.get("other_reviews", {})
    _require(
        other_reviews.get("a") == ROUND5B_REVIEWS_SHA256["a"],
        "Round5b reviewer A pin mismatch in normalization ledger",
    )
    _require(
        other_reviews.get("c") == ROUND5B_REVIEWS_SHA256["c"],
        "Round5b reviewer C pin mismatch in normalization ledger",
    )
    _ensure_hash(
        reviews_dir / "reviews_agent_a.jsonl",
        ROUND5B_REVIEWS_SHA256["a"],
        "Round5b reviewer A output",
    )
    _ensure_hash(
        reviews_dir / "reviews_agent_c.jsonl",
        ROUND5B_REVIEWS_SHA256["c"],
        "Round5b reviewer C output",
    )
    rows = read_jsonl(review_path)
    _require(
        len(rows) == EXPECTED_SOURCE_COUNT,
        f"normalized Round5b reviewer B row count mismatch: {len(rows)}",
    )
    receipts = ledger.get("rows")
    _require(
        isinstance(receipts, list) and len(receipts) == len(rows),
        "Round5b reviewer normalization row-receipt count mismatch",
    )
    seen_sources: set[str] = set()
    for ordinal, (row, receipt) in enumerate(zip(rows, receipts)):
        source_id = row.get("source_id")
        _require(
            isinstance(source_id, str) and source_id and source_id not in seen_sources,
            f"normalized Round5b reviewer B source invalid: row={ordinal}",
        )
        seen_sources.add(source_id)
        _exact_keys(row, REVIEW_FIELDS, f"normalized Round5b review b/{source_id}")
        _require(
            row["reviewer_slot"] == "b",
            f"normalized Round5b reviewer B slot mismatch: {source_id}",
        )
        full_row_hash = sha_without(row, "decision_sha256")
        _require(
            row["decision_sha256"] == full_row_hash,
            f"normalized Round5b reviewer B full-row hash mismatch: {source_id}",
        )
        legacy_hash = sha256_text(canonical_json(row["cell_decisions"]))
        _exact_keys(
            receipt,
            {
                "ordinal",
                "source_id",
                "previous_decision_sha256",
                "recomputed_legacy_cell_decisions_sha256",
                "normalized_full_row_sha256",
                "non_decision_payload_sha256_before",
                "non_decision_payload_sha256_after",
            },
            f"Round5b reviewer normalization receipt b/{source_id}",
        )
        _require(
            receipt["ordinal"] == ordinal and receipt["source_id"] == source_id,
            f"Round5b reviewer normalization receipt order mismatch: {source_id}",
        )
        _require(
            receipt["previous_decision_sha256"] == legacy_hash
            and receipt["recomputed_legacy_cell_decisions_sha256"] == legacy_hash,
            f"Round5b reviewer normalization legacy hash mismatch: {source_id}",
        )
        _require(
            receipt["normalized_full_row_sha256"] == full_row_hash
            and receipt["non_decision_payload_sha256_before"] == full_row_hash
            and receipt["non_decision_payload_sha256_after"] == full_row_hash,
            f"Round5b reviewer normalization payload mismatch: {source_id}",
        )
    fingerprints = _review_normalization_fingerprints(rows)
    unchanged = ledger.get("unchanged_checks", {})
    _require(
        set(unchanged) == set(fingerprints),
        "Round5b reviewer normalization unchanged-check coverage mismatch",
    )
    for name, actual_after in fingerprints.items():
        item = unchanged[name]
        _require(
            set(item) == {"before_sha256", "after_sha256", "unchanged"}
            and item["unchanged"] is True
            and item["before_sha256"] == item["after_sha256"] == actual_after,
            f"Round5b reviewer normalization unchanged-check failed: {name}",
        )
    return {
        "status": "validated",
        "reviewer_slot": "b",
        "row_count": len(rows),
        "original_sha256": ROUND5B_REVIEW_B_ORIGINAL_SHA256,
        "normalized_sha256": ROUND5B_REVIEW_B_NORMALIZED_SHA256,
        "ledger_sha256": ledger["ledger_sha256"],
        "ledger_file_sha256": ROUND5B_REVIEW_NORMALIZATION_LEDGER_SHA256,
    }


def normalize_round5b_review_b(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
    ledger_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    ledger_path = (
        ledger_path or root / DEFAULT_REVIEW_NORMALIZATION_LEDGER
    ).resolve()
    review_path = reviews_dir / "reviews_agent_b.jsonl"
    current_sha = sha256_file(review_path)
    if current_sha == ROUND5B_REVIEW_B_NORMALIZED_SHA256:
        summary = _validate_round5b_review_b_normalization(
            root, output_dir, reviews_dir, ledger_path
        )
        return {**summary, "status": "already_normalized"}
    built = _build_round5b_review_b_normalization(
        root, output_dir, reviews_dir
    )
    _require(
        built["normalized_sha256"] == ROUND5B_REVIEW_B_NORMALIZED_SHA256,
        "normalized Round5b reviewer B does not match the hard pin: "
        f"expected={ROUND5B_REVIEW_B_NORMALIZED_SHA256} "
        f"actual={built['normalized_sha256']}",
    )
    _require(
        sha256_bytes(built["ledger_bytes"])
        == ROUND5B_REVIEW_NORMALIZATION_LEDGER_SHA256,
        "Round5b reviewer normalization ledger file does not match the hard pin: "
        f"expected={ROUND5B_REVIEW_NORMALIZATION_LEDGER_SHA256} "
        f"actual={sha256_bytes(built['ledger_bytes'])}",
    )
    _require(
        built["ledger_sha256"]
        == ROUND5B_REVIEW_NORMALIZATION_LEDGER_INTERNAL_SHA256,
        "Round5b reviewer normalization ledger internal hash does not match the hard pin: "
        f"expected={ROUND5B_REVIEW_NORMALIZATION_LEDGER_INTERNAL_SHA256} "
        f"actual={built['ledger_sha256']}",
    )
    _write_atomic(ledger_path, built["ledger_bytes"])
    _write_atomic(review_path, built["normalized_bytes"])
    summary = _validate_round5b_review_b_normalization(
        root, output_dir, reviews_dir, ledger_path
    )
    return {**summary, "status": "normalized"}


def _verify_frozen_round5_inputs(root: Path, round5_dir: Path) -> None:
    files = {
        "Round5 adjudication": (root / "data/theory/extraction/adjudication_round5.jsonl", ROUND5_ADJUDICATION_SHA256),
        "Round5 source proposals": (round5_dir / "round5_source_proposals.jsonl", ROUND5_SOURCE_PROPOSALS_SHA256),
        "Round5 feature matrix": (round5_dir / "round5_feature_matrix.jsonl", ROUND5_FEATURE_MATRIX_SHA256),
        "Round5 review validation": (round5_dir / "round5_review_validation.json", ROUND5_REVIEW_VALIDATION_SHA256),
        "Round5 context manifest": (round5_dir / "manifest.json", ROUND5_CONTEXT_MANIFEST_SHA256),
        "Round5 context packages": (round5_dir / "context_packages.jsonl", ROUND5_CONTEXT_PACKAGES_SHA256),
        "Round5 semantic audit": (root / "data/theory/extraction/round5/semantic_audit.json", ROUND5_SEMANTIC_AUDIT_SHA256),
        "Round5 semantic report": (root / "reports/round5_not_feature_semantic_audit.md", ROUND5_SEMANTIC_REPORT_SHA256),
    }
    for slot in REVIEWER_SLOTS:
        files[f"Round5 input {slot}"] = (
            round5_dir / f"inputs_agent_{slot}.jsonl",
            ROUND5_INPUTS_SHA256[slot],
        )
        files[f"Round5 review {slot}"] = (
            round5_dir / "reviews" / f"reviews_agent_{slot}.jsonl",
            ROUND5_REVIEWS_SHA256[slot],
        )
    files["Round5 review contract"] = (
        round5_dir / "review_contract.json",
        ROUND5_REVIEW_CONTRACT_SHA256,
    )
    files["Round5 review schema"] = (
        round5_dir / "review_output.schema.json",
        ROUND5_REVIEW_SCHEMA_SHA256,
    )
    files["Round5 review prompt"] = (
        round5_dir / "review_prompt.md",
        ROUND5_REVIEW_PROMPT_SHA256,
    )
    for label, (path, expected) in files.items():
        _ensure_hash(path, expected, label)


def _verify_frozen_round5b_inputs(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
    round5_dir: Path,
) -> None:
    _verify_frozen_round5_inputs(root, round5_dir)
    files = {
        "Round5b context manifest": (output_dir / "manifest.json", ROUND5B_CONTEXT_MANIFEST_SHA256),
        "Round5b context packages": (output_dir / "context_packages.jsonl", ROUND5B_CONTEXT_PACKAGES_SHA256),
        "Round5b review contract": (output_dir / "review_contract.json", ROUND5B_REVIEW_CONTRACT_SHA256),
        "Round5b review schema": (output_dir / "review_output.schema.json", ROUND5B_REVIEW_SCHEMA_SHA256),
        "Round5b review prompt": (output_dir / "review_prompt.md", ROUND5B_REVIEW_PROMPT_SHA256),
    }
    for slot in REVIEWER_SLOTS:
        files[f"Round5b input {slot}"] = (
            output_dir / f"inputs_agent_{slot}.jsonl",
            ROUND5B_INPUTS_SHA256[slot],
        )
        files[f"Round5b review {slot}"] = (
            reviews_dir / f"reviews_agent_{slot}.jsonl",
            ROUND5B_REVIEWS_SHA256[slot],
        )
    normalization_ledger_path = root / DEFAULT_REVIEW_NORMALIZATION_LEDGER
    files["Round5b reviewer normalization ledger"] = (
        normalization_ledger_path,
        ROUND5B_REVIEW_NORMALIZATION_LEDGER_SHA256,
    )
    for label, (path, expected) in files.items():
        _ensure_hash(path, expected, label)
    _validate_round5b_review_b_normalization(
        root, output_dir, reviews_dir, normalization_ledger_path
    )
    _require(
        read_json(output_dir / "manifest.json").get("manifest_sha256")
        == ROUND5B_CONTEXT_MANIFEST_INTERNAL_SHA256,
        "frozen Round5b internal context manifest hash mismatch",
    )


def _prompt_text() -> str:
    return """# Round 5b 争议闭合审查

本轮只裁决 Round5 remain_hold source 的 open feature cell。fixed_feature_verdicts 已经锁定，不得重审。每个待裁决 cell 必须二选一：`supported` 或 `not_supported`，禁止 `ambiguous`。

- supported：至少一条 target 或明确 bridge 的逐字证据，必须匹配绝对 span 和 SHA-256，target_bridge 回指原 target。
- not_supported：missing_required_facts 必须列出未满足的 required fact，不能只写“证据不足”。
- title/lead_in 只有在 target 自身形成明确谓词时才可 supported；不能使用 section 继承，也不能把相邻章节主题带入。
- section-only evidence 必须使用 tier_used=section、target_binding=context_resolved，并给出 dependency_kind、bridge_excerpt、bridge_span、bridge_sha256。
- prior_decision_packet 只用于纠偏；不能把过去三票当事实，也不能引用更早轮次的标签。

## Slot A：逐 required fact 打卡

逐项核对 actor、target、claim、beneficiary、choice impact 等 required facts。缺哪项就在 missing_required_facts 中明确列出。

## Slot B：反例/过度标签 prosecutor

先攻击 proposed support：寻找否定、例外、单向传播、锁定不等于共享、公共性不等于互惠、名词列举不等于关系。不得因前轮两票支持而放行。

## Slot C：上下文最小性与例外裁决

只使用使 target 可解释所必需的上下文。任何跨 target 的 adjacent span、section 继承或标题外推都必须拒绝；同时明确写出保护性例外的作用域。

严格按 review_output.schema.json 返回本轮 open cell 的二元决定。
"""


def _contract(feature_definitions: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": "pol2-round5b-review-contract-v1",
        "contract_id": CONTRACT_ID,
        "version": ROUND5B_VERSION,
        "round": "5b",
        "selection_policy": SELECTION_POLICY,
        "expected_source_count": EXPECTED_SOURCE_COUNT,
        "reviewer_slots": list(REVIEWER_SLOTS),
        "reviewer_perspectives": copy.deepcopy(PERSPECTIVES),
        "allowed_verdicts": sorted(VERDICTS),
        "allowed_target_bindings": sorted(TARGET_BINDINGS),
        "allowed_tiers": sorted(TIERS),
        "required_review_fields": sorted(REVIEW_FIELDS),
        "required_decision_fields": sorted(DECISION_FIELDS),
        "required_evidence_fields": sorted(EVIDENCE_FIELDS),
        "required_target_bridge_fields": sorted(TARGET_BRIDGE_FIELDS),
        "feature_definitions": copy.deepcopy(feature_definitions),
        "fixed_cells": "immutable_and_not_reopened",
        "open_cells": "binary_supported_or_not_supported",
        "structural_policy": {
            "applies_to": ["title", "lead_in"],
            "supported_requires_target_level_predicate": True,
            "section_inheritance_allowed": False,
        },
        "aggregation": {
            "fixed_cells_are_not_reviewed": True,
            "open_cell_required_agreement": "3_of_3_exact",
            "split_or_missing_remains_ambiguous": True,
            "two_of_three_result": "remain_ambiguous",
            "final_adjudication_write_allowed": False,
        },
    }


def _target_bridge_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(TARGET_BRIDGE_FIELDS),
        "properties": {
            "dependency_kind": {
                "enum": ["direct", "antecedent", "continuation", "cross_reference", "list_parent", "scope_exception"]
            },
            "target_span": {"type": "string"},
            "target_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "bridge_excerpt": {"type": ["string", "null"]},
            "bridge_span": {"type": ["string", "null"]},
            "bridge_sha256": {"type": ["string", "null"]},
        },
    }


def _schema(feature_ids: list[str]) -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "pol2-round5b-review-output-v1",
        "type": "object",
        "additionalProperties": False,
        "required": sorted(REVIEW_FIELDS),
        "properties": {
            "source_id": {"type": "string"},
            "reviewer_slot": {"enum": list(REVIEWER_SLOTS)},
            "input_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "package_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "prompt_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "model_version": {"type": "string", "minLength": 1},
            "runtime_context_id": {"type": "string", "minLength": 1},
            "target_binding": {"enum": sorted(TARGET_BINDINGS)},
            "tier_used": {"enum": sorted(TIERS)},
            "cell_decisions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": sorted(DECISION_FIELDS),
                    "properties": {
                        "feature_id": {"enum": feature_ids},
                        "verdict": {"enum": sorted(VERDICTS)},
                        "evidence": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": sorted(EVIDENCE_FIELDS),
                                "properties": {
                                    "excerpt": {"type": "string", "minLength": 1},
                                    "span": {"type": "string"},
                                    "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                                    "scope": {"enum": ["target", "adjacent", "section"]},
                                    "target_bridge": _target_bridge_schema(),
                                },
                            },
                        },
                        "missing_required_facts": {"type": "array", "items": {"type": "string"}},
                        "required_facts": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                        "exception_scope": {"type": ["string", "null"]},
                        "rationale": {"type": "string", "minLength": 1, "maxLength": 1000},
                    },
                },
            },
            "decision_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        },
    }


def _manifest_payload(
    root: Path,
    round5_dir: Path,
    cases: list[dict[str, Any]],
    packages: list[dict[str, Any]],
    contract_bytes: bytes,
    schema_bytes: bytes,
    prompt_bytes: bytes,
    package_bytes: bytes,
    input_bytes: dict[str, bytes],
) -> dict[str, Any]:
    manifest = {
        "schema": "pol2-round5b-context-manifest-v1",
        "build_version": ROUND5B_VERSION,
        "selection_policy": SELECTION_POLICY,
        "expected_source_count": EXPECTED_SOURCE_COUNT,
        "actual_source_count": len(packages),
        "round5_status_counts": {"resolved": 317, "hold": 111},
        "selection_breakdown": {
            "proposal_remain_hold": sum(1 for row in cases if row["semantic_decision"] is None),
            "semantic_blocked_reset_all": sum(1 for row in cases if row["semantic_decision"] is not None),
        },
        "selected_source_ids": [row["source_id"] for row in packages],
        "source_bindings": {
            "adjudication_round5": {
                "path": "data/theory/extraction/adjudication_round5.jsonl",
                "sha256": ROUND5_ADJUDICATION_SHA256,
            },
            "round5_source_proposals": {
                "path": _relative(round5_dir / "round5_source_proposals.jsonl", root),
                "sha256": sha256_file(round5_dir / "round5_source_proposals.jsonl"),
            },
            "round5_feature_matrix": {
                "path": _relative(round5_dir / "round5_feature_matrix.jsonl", root),
                "sha256": sha256_file(round5_dir / "round5_feature_matrix.jsonl"),
            },
            "round5_review_validation": {
                "path": _relative(round5_dir / "round5_review_validation.json", root),
                "sha256": sha256_file(round5_dir / "round5_review_validation.json"),
                "ledger_sha256": ROUND5_REVIEW_VALIDATION_INTERNAL_SHA256,
            },
            "round5_context_packages": {
                "path": _relative(round5_dir / "context_packages.jsonl", root),
                "sha256": sha256_file(round5_dir / "context_packages.jsonl"),
            },
            "round5_feature_definitions": {
                "path": _relative(root / "artifacts/theory/round4_context/feature_definitions.json", root),
                "sha256": FEATURE_DEFINITIONS_SHA256,
            },
            "round5_review_contract": {
                "path": _relative(round5_dir / "review_contract.json", root),
                "sha256": sha256_file(round5_dir / "review_contract.json"),
            },
            "round5_review_prompt": {
                "path": _relative(round5_dir / "review_prompt.md", root),
                "sha256": sha256_file(round5_dir / "review_prompt.md"),
            },
            "round5_review_output_schema": {
                "path": _relative(round5_dir / "review_output.schema.json", root),
                "sha256": sha256_file(round5_dir / "review_output.schema.json"),
            },
            "round5_inputs": {
                slot: {
                    "path": _relative(round5_dir / f"inputs_agent_{slot}.jsonl", root),
                    "sha256": sha256_file(round5_dir / f"inputs_agent_{slot}.jsonl"),
                }
                for slot in REVIEWER_SLOTS
            },
            "round5_context_manifest": {
                "path": _relative(round5_dir / "manifest.json", root),
                "sha256": sha256_file(round5_dir / "manifest.json"),
                "manifest_sha256": ROUND5_CONTEXT_MANIFEST_INTERNAL_SHA256,
            },
            "round5_reviews": {
                slot: {
                    "path": _relative(round5_dir / "reviews" / f"reviews_agent_{slot}.jsonl", root),
                    "sha256": sha256_file(round5_dir / "reviews" / f"reviews_agent_{slot}.jsonl"),
                }
                for slot in REVIEWER_SLOTS
            },
            "round5_semantic_audit": {
                "path": "data/theory/extraction/round5/semantic_audit.json",
                "sha256": ROUND5_SEMANTIC_AUDIT_SHA256,
            },
            "round5_semantic_report": {
                "path": "reports/round5_not_feature_semantic_audit.md",
                "sha256": ROUND5_SEMANTIC_REPORT_SHA256,
            },
        },
        "outputs": {
            "context_packages": {
                "path": "context_packages.jsonl",
                "count": len(packages),
                "sha256": sha256_bytes(package_bytes),
            },
            "reviewer_inputs": {
                slot: {
                    "path": f"inputs_agent_{slot}.jsonl",
                    "count": len(packages),
                    "sha256": sha256_bytes(input_bytes[slot]),
                    "perspective": PERSPECTIVES[slot]["id"],
                }
                for slot in REVIEWER_SLOTS
            },
        },
        "bindings": {
            "review_contract": {
                "path": "review_contract.json",
                "sha256": sha256_bytes(contract_bytes),
            },
            "review_output_schema": {
                "path": "review_output.schema.json",
                "sha256": sha256_bytes(schema_bytes),
            },
            "review_prompt": {
                "path": "review_prompt.md",
                "sha256": sha256_bytes(prompt_bytes),
            },
        },
        "open_cell_count": sum(len(row["open_feature_ids"]) for row in cases),
        "fixed_cell_count": sum(len(row["fixed_feature_verdicts"]) for row in cases),
        "policy": {
            "fixed_cells_not_reopened": True,
            "open_cells_binary_only": True,
            "required_agreement": "3_of_3_exact",
            "proposal_only": True,
            "final_adjudication_write_allowed": False,
        },
    }
    manifest["manifest_sha256"] = sha_without(manifest, "manifest_sha256")
    return manifest


def _load_selection(
    root: Path,
    round5_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    _verify_frozen_round5_inputs(root, round5_dir)
    validate_round5_context_artifacts(root, round5_dir)
    validate_round5_aggregation_artifacts(root, round5_dir)
    adjudication_path = root / "data/theory/extraction/adjudication_round5.jsonl"
    semantic_audit_path = root / "data/theory/extraction/round5/semantic_audit.json"
    semantic_report_path = root / "reports/round5_not_feature_semantic_audit.md"
    source_path = round5_dir / "round5_source_proposals.jsonl"
    matrix_path = round5_dir / "round5_feature_matrix.jsonl"
    validation_path = round5_dir / "round5_review_validation.json"
    manifest_path = round5_dir / "manifest.json"
    packages_path = round5_dir / "context_packages.jsonl"
    _ensure_hash(adjudication_path, ROUND5_ADJUDICATION_SHA256, "Round5 adjudication")
    _ensure_hash(source_path, ROUND5_SOURCE_PROPOSALS_SHA256, "Round5 source proposals")
    _ensure_hash(matrix_path, ROUND5_FEATURE_MATRIX_SHA256, "Round5 feature matrix")
    _ensure_hash(validation_path, ROUND5_REVIEW_VALIDATION_SHA256, "Round5 review validation")
    _ensure_hash(manifest_path, ROUND5_CONTEXT_MANIFEST_SHA256, "Round5 context manifest")
    _ensure_hash(packages_path, ROUND5_CONTEXT_PACKAGES_SHA256, "Round5 context packages")
    _ensure_hash(semantic_audit_path, ROUND5_SEMANTIC_AUDIT_SHA256, "Round5 semantic audit")
    _ensure_hash(semantic_report_path, ROUND5_SEMANTIC_REPORT_SHA256, "Round5 semantic report")
    manifest = read_json(manifest_path)
    _require(
        manifest.get("manifest_sha256") == ROUND5_CONTEXT_MANIFEST_INTERNAL_SHA256,
        "Round5 context manifest internal hash mismatch",
    )
    proposals = read_jsonl(source_path)
    matrix_rows = read_jsonl(matrix_path)
    matrix = {row["source_id"]: row for row in matrix_rows}
    packages = read_jsonl(packages_path)
    package_by = {row["source_id"]: row for row in packages}
    adjudication = read_jsonl(adjudication_path)
    _require(len(adjudication) == 428, "Round5 adjudication must contain 428 records")
    selected = [row for row in adjudication if row.get("status") == "hold"]
    _require(len(selected) == EXPECTED_SOURCE_COUNT, "Round5b must select exactly 111 Round5 hold records")
    ids = [row["source_id"] for row in selected]
    _require(len(set(ids)) == EXPECTED_SOURCE_COUNT, "Round5b selected source IDs are not unique")
    proposal_by = {row["source_id"]: row for row in proposals}
    _require(set(ids) <= set(proposal_by), "Round5b selected source missing Round5 proposal")
    _require(set(ids) <= set(package_by), "Round5b selected source missing Round5 package")
    _require(set(ids) <= set(matrix), "Round5b selected source missing Round5 matrix row")
    semantic = read_json(semantic_audit_path)
    _require(semantic.get("sealed") is True and semantic.get("binding_status") == "sealed", "Round5 semantic audit is not sealed")
    audit_by = {row["source_id"]: row for row in semantic["decisions"]}
    accepted_not_selected = {
        source_id
        for source_id, decision in audit_by.items()
        if decision["verdict"] == "ACCEPT" and source_id not in ids
    }
    _require(len(accepted_not_selected) == 28, "Unexpected accepted IDs outside Round5 hold set")
    accepted_in_hold = [source_id for source_id in ids if audit_by.get(source_id, {}).get("verdict") == "ACCEPT"]
    _require(not accepted_in_hold, "Round5 ACCEPT records must already be resolved")

    feature_order = [feature["feature_id"] for feature in matrix[ids[0]]["features"]]
    _require(len(feature_order) == 7, "Round5 feature order must contain seven features")
    cases: list[dict[str, Any]] = []
    for row in selected:
        source_id = row["source_id"]
        proposal = proposal_by[source_id]
        semantic_decision = audit_by.get(source_id)
        if proposal.get("eligible") is False:
            _require(semantic_decision is None, f"proposal remain-hold unexpectedly has semantic decision: {source_id}")
            open_ids = list(proposal["ambiguous_feature_ids"])
            fixed = {
                feature_id: verdict
                for feature_id, verdict in proposal["feature_verdicts"].items()
                if verdict != "ambiguous"
            }
        else:
            _require(semantic_decision is not None, f"semantic-blocked hold lacks semantic decision: {source_id}")
            _require(semantic_decision["verdict"] in {"SUSPECT", "REJECT"}, f"semantic-blocked hold has wrong verdict: {source_id}")
            open_ids = list(feature_order)
            fixed = {}
        _require(open_ids, f"Round5b selected source has no open feature cells: {source_id}")
        _require(len(set(open_ids)) == len(open_ids), f"Round5b duplicate open feature: {source_id}")
        _require(set(open_ids) <= set(feature_order), f"Round5b unknown open feature: {source_id}")
        cases.append(
            {
                "source_id": source_id,
                "package": copy.deepcopy(package_by[source_id]),
                "proposal": copy.deepcopy(proposal),
                "matrix": copy.deepcopy(matrix[source_id]),
                "open_feature_ids": open_ids,
                "fixed_feature_verdicts": fixed,
                "semantic_decision": copy.deepcopy(semantic_decision),
            }
        )
    _require(sum(len(case["open_feature_ids"]) for case in cases) == EXPECTED_OPEN_CELL_COUNT, "Round5b open-cell count must be 449")
    _require(sum(len(case["fixed_feature_verdicts"]) for case in cases) == EXPECTED_FIXED_CELL_COUNT, "Round5b fixed-cell count must be 328")
    _require(len(selected) == EXPECTED_SOURCE_COUNT, "Round5b selected count mismatch")
    return selected, proposals, cases


def _prior_packet(
    source_id: str,
    matrix_row: dict[str, Any],
    reviews: dict[str, dict[str, dict[str, Any]]],
    semantic_decision: dict[str, Any] | None,
) -> dict[str, Any]:
    round5: dict[str, Any] = {}
    for feature in matrix_row["features"]:
        feature_id = feature["feature_id"]
        reviewer_packet: dict[str, Any] = {}
        for slot in REVIEWER_SLOTS:
            review = reviews[slot].get(source_id)
            matches = [] if review is None else [
                item for item in review["feature_assessments"]
                if isinstance(item, dict) and item.get("feature_id") == feature_id
            ]
            if len(matches) != 1:
                reviewer_packet[slot] = {"verdict": None, "rationale": None, "evidence": []}
                continue
            assessment = matches[0]
            rationale = assessment.get("rationale")
            if isinstance(rationale, str) and len(rationale) > 600:
                rationale = rationale[:599] + "…"
            reviewer_packet[slot] = {
                "verdict": assessment.get("verdict"),
                "rationale": rationale,
                "evidence": copy.deepcopy(assessment.get("evidence", [])),
            }
        round5[feature_id] = {
            "raw_consensus_verdict": feature["raw_consensus_verdict"],
            "effective_consensus_verdict": feature["effective_consensus_verdict"],
            "policy_override": copy.deepcopy(feature.get("policy_override")),
            "reviewers": reviewer_packet,
        }
    return {
        "round5": round5,
        "semantic_audit": (
            {
                "verdict": semantic_decision["verdict"],
                "risk_codes": copy.deepcopy(semantic_decision["risk_codes"]),
            }
            if semantic_decision is not None
            else None
        ),
    }


def build_round5b_context_artifacts(
    root: Path,
    output_dir: Path | None = None,
    *,
    round5_dir: Path | None = None,
) -> Round5BContextBundle:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    round5_dir = (round5_dir or root / DEFAULT_ROUND5_DIR).resolve()
    _require(output_dir != root, "Round5b output directory cannot be the repository root")

    selected, proposals, cases = _load_selection(root, round5_dir)
    packages = [case["package"] for case in cases]
    contract = _contract(
        [
            {
                "feature_id": row["feature_id"],
                "definition": row.get("definition", ""),
                "required_facts": copy.deepcopy(row.get("required_facts", [])),
                "exceptions": copy.deepcopy(row.get("exceptions", [])),
            }
            for row in json.loads((round5_dir / "review_contract.json").read_text(encoding="utf-8"))["feature_definitions"]
        ]
    )
    schema = _schema([row["feature_id"] for row in contract["feature_definitions"]])
    prompt = _prompt_text()
    contract_bytes = json_bytes(contract)
    schema_bytes = json_bytes(schema)
    prompt_bytes = prompt.encode("utf-8")
    contract_sha = sha256_bytes(contract_bytes)
    prompt_sha = sha256_bytes(prompt_bytes)

    reviews = {
        slot: {
            row["source_id"]: row
            for row in read_jsonl(round5_dir / "reviews" / f"reviews_agent_{slot}.jsonl")
        }
        for slot in REVIEWER_SLOTS
    }
    for slot in REVIEWER_SLOTS:
        _ensure_hash(
            round5_dir / "reviews" / f"reviews_agent_{slot}.jsonl",
            ROUND5_REVIEWS_SHA256[slot],
            f"Round5 review {slot}",
        )

    inputs: dict[str, list[dict[str, Any]]] = {}
    for slot in REVIEWER_SLOTS:
        rows: list[dict[str, Any]] = []
        for ordinal, case in enumerate(cases):
            package = case["package"]
            source_id = case["source_id"]
            open_ids = case["open_feature_ids"]
            fixed = case["fixed_feature_verdicts"]
            open_cases = []
            for feature in contract["feature_definitions"]:
                feature_id = feature["feature_id"]
                if feature_id not in open_ids:
                    continue
                open_cases.append(
                    {
                        "feature_id": feature_id,
                        "definition": feature["definition"],
                        "required_facts": copy.deepcopy(feature["required_facts"]),
                        "exceptions": copy.deepcopy(feature["exceptions"]),
                    }
                )
            envelope: dict[str, Any] = {
                "schema": "pol2-round5b-review-input-v1",
                "review_contract_id": CONTRACT_ID,
                "review_contract_sha256": contract_sha,
                "feature_definitions_sha256": FEATURE_DEFINITIONS_SHA256,
                "reviewer_slot": slot,
                "review_perspective": PERSPECTIVES[slot]["id"],
                "ordinal": ordinal,
                "package": copy.deepcopy(package),
                "prior_packet": _prior_packet(
                    source_id,
                    case["matrix"],
                    reviews,
                    case["semantic_decision"],
                ),
                "fixed_feature_verdicts": fixed,
                "open_feature_ids": copy.deepcopy(open_ids),
                "open_feature_cases": open_cases,
                "package_sha256": package["package_sha256"],
                "input_sha256": "",
            }
            envelope["input_sha256"] = sha_without(envelope, "input_sha256")
            rows.append(envelope)
        inputs[slot] = rows

    package_bytes = jsonl_bytes(packages)
    input_bytes = {slot: jsonl_bytes(rows) for slot, rows in inputs.items()}
    manifest = _manifest_payload(
        root,
        round5_dir,
        cases,
        packages,
        contract_bytes,
        schema_bytes,
        prompt_bytes,
        package_bytes,
        input_bytes,
    )

    files = {
        "context_packages.jsonl": package_bytes,
        **{f"inputs_agent_{slot}.jsonl": input_bytes[slot] for slot in REVIEWER_SLOTS},
        "review_contract.json": contract_bytes,
        "review_output.schema.json": schema_bytes,
        "review_prompt.md": prompt_bytes,
        "manifest.json": json_bytes(manifest),
    }
    bundle = Round5BContextBundle(
        packages=packages,
        inputs=inputs,
        contract=contract,
        schema=schema,
        prompt=prompt,
        manifest=manifest,
        files=files,
    )
    _validate_input_envelopes(bundle)
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        _write_atomic(output_dir / name, content)
    validate_round5b_context_artifacts(root, output_dir, round5_dir=round5_dir)
    return bundle


def _validate_input_envelopes(bundle: Round5BContextBundle) -> None:
    expected_keys = {
        "schema",
        "review_contract_id",
        "review_contract_sha256",
        "feature_definitions_sha256",
        "reviewer_slot",
        "review_perspective",
        "ordinal",
        "package",
        "prior_packet",
        "fixed_feature_verdicts",
        "open_feature_ids",
        "open_feature_cases",
        "package_sha256",
        "input_sha256",
    }
    for slot in REVIEWER_SLOTS:
        rows = bundle.inputs[slot]
        _require(len(rows) == EXPECTED_SOURCE_COUNT, f"Round5b reviewer input count mismatch: {slot}")
        for ordinal, row in enumerate(rows):
            _exact_keys(row, expected_keys, f"Round5b input {slot}[{ordinal}]")
            _require(row["reviewer_slot"] == slot, f"Round5b input slot mismatch: {slot}")
            _require(row["review_perspective"] == PERSPECTIVES[slot]["id"], f"Round5b perspective mismatch: {slot}")
            _require(row["ordinal"] == ordinal, f"Round5b ordinal mismatch: {slot}")
            _require(row["package"] == bundle.packages[ordinal], f"Round5b package mismatch: {slot}")
            _require(row["package_sha256"] == row["package"]["package_sha256"], f"Round5b package hash mismatch: {slot}")
            _require(row["input_sha256"] == sha_without(row, "input_sha256"), f"Round5b input hash mismatch: {slot}")
            _require(row["open_feature_ids"] == [case["feature_id"] for case in row["open_feature_cases"]], f"Round5b open case mismatch: {slot}")
            _require(set(row["fixed_feature_verdicts"]).isdisjoint(row["open_feature_ids"]), f"Round5b fixed/open overlap: {slot}")
            _require(set(row["prior_packet"]) == {"round5", "semantic_audit"}, f"Round5b prior packet fields mismatch: {slot}")
            _require(set(row["prior_packet"]["round5"]) == set(row["fixed_feature_verdicts"]) | set(row["open_feature_ids"]), f"Round5b prior feature coverage mismatch: {slot}")
            for feature_id, prior in row["prior_packet"]["round5"].items():
                _require(set(prior) == {"raw_consensus_verdict", "effective_consensus_verdict", "policy_override", "reviewers"}, f"Round5b prior consensus fields mismatch: {slot}/{feature_id}")
                _require(set(prior["reviewers"]) == set(REVIEWER_SLOTS), f"Round5b prior packet slots mismatch: {slot}/{feature_id}")
                for item in prior["reviewers"].values():
                    _exact_keys(item, {"verdict", "rationale", "evidence"}, f"prior packet {slot}/{feature_id}")
            forbidden = _walk_keys(row) & FORBIDDEN_5B_INPUT_KEYS
            _require(not forbidden, f"Round5b input contains old labels: {slot}: {sorted(forbidden)}")


def validate_round5b_context_artifacts(
    root: Path,
    output_dir: Path | None = None,
    *,
    round5_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    round5_dir = (round5_dir or root / DEFAULT_ROUND5_DIR).resolve()
    selected, proposals, cases = _load_selection(root, round5_dir)
    packages = [case["package"] for case in cases]
    source_features = json.loads(
        (round5_dir / "review_contract.json").read_text(encoding="utf-8")
    )["feature_definitions"]
    features = [
        {
            "feature_id": row["feature_id"],
            "definition": row.get("definition", ""),
            "required_facts": copy.deepcopy(row.get("required_facts", [])),
            "exceptions": copy.deepcopy(row.get("exceptions", [])),
        }
        for row in source_features
    ]
    contract = _contract(features)
    schema = _schema([row["feature_id"] for row in features])
    prompt = _prompt_text()
    package_bytes = jsonl_bytes(packages)
    contract_bytes = json_bytes(contract)
    schema_bytes = json_bytes(schema)
    prompt_bytes = prompt.encode("utf-8")
    reviews = {
        slot: {
            row["source_id"]: row
            for row in read_jsonl(round5_dir / "reviews" / f"reviews_agent_{slot}.jsonl")
        }
        for slot in REVIEWER_SLOTS
    }
    expected_inputs: dict[str, bytes] = {}
    for slot in REVIEWER_SLOTS:
        rows: list[dict[str, Any]] = []
        for ordinal, case in enumerate(cases):
            package = case["package"]
            open_ids = case["open_feature_ids"]
            fixed = case["fixed_feature_verdicts"]
            feature_cases = [
                {
                    "feature_id": feature["feature_id"],
                    "definition": feature.get("definition", ""),
                    "required_facts": copy.deepcopy(feature.get("required_facts", [])),
                    "exceptions": copy.deepcopy(feature.get("exceptions", [])),
                }
                for feature in features
                if feature["feature_id"] in open_ids
            ]
            row: dict[str, Any] = {
                "schema": "pol2-round5b-review-input-v1",
                "review_contract_id": CONTRACT_ID,
                "review_contract_sha256": sha256_bytes(contract_bytes),
                "feature_definitions_sha256": FEATURE_DEFINITIONS_SHA256,
                "reviewer_slot": slot,
                "review_perspective": PERSPECTIVES[slot]["id"],
                "ordinal": ordinal,
                "package": copy.deepcopy(package),
                "prior_packet": _prior_packet(
                    package["source_id"],
                    case["matrix"],
                    reviews,
                    case["semantic_decision"],
                ),
                "fixed_feature_verdicts": fixed,
                "open_feature_ids": open_ids,
                "open_feature_cases": feature_cases,
                "package_sha256": package["package_sha256"],
                "input_sha256": "",
            }
            row["input_sha256"] = sha_without(row, "input_sha256")
            rows.append(row)
        expected_inputs[slot] = jsonl_bytes(rows)
    manifest = read_json(output_dir / "manifest.json")
    expected_manifest = _manifest_payload(
        root,
        round5_dir,
        cases,
        packages,
        contract_bytes,
        schema_bytes,
        prompt_bytes,
        package_bytes,
        expected_inputs,
    )
    if manifest != expected_manifest:
        raise Round5BError("Round5b manifest does not match deterministic rebuild")
    if manifest.get("manifest_sha256") != sha_without(manifest, "manifest_sha256"):
        raise Round5BError("Round5b manifest self-hash mismatch")
    expected_files = {
        "context_packages.jsonl": package_bytes,
        **{f"inputs_agent_{slot}.jsonl": expected_inputs[slot] for slot in REVIEWER_SLOTS},
        "review_contract.json": contract_bytes,
        "review_output.schema.json": schema_bytes,
        "review_prompt.md": prompt_bytes,
    }
    for name, content in expected_files.items():
        path = output_dir / name
        if not path.is_file():
            raise Round5BError(f"missing Round5b artifact: {name}")
        if path.read_bytes() != content:
            raise Round5BError(f"Round5b artifact failed deterministic validation: {name}")
    bundle = Round5BContextBundle(
        packages=packages,
        inputs={
            slot: [json.loads(line) for line in expected_inputs[slot].splitlines() if line]
            for slot in REVIEWER_SLOTS
        },
        contract=contract,
        schema=schema,
        prompt=prompt,
        manifest=manifest,
        files=expected_files,
    )
    _validate_input_envelopes(bundle)
    return {
        "status": "validated",
        "source_count": len(packages),
        "open_cell_count": sum(len(row["open_feature_ids"]) for row in cases),
        "fixed_cell_count": sum(len(row["fixed_feature_verdicts"]) for row in cases),
        "manifest_sha256": manifest["manifest_sha256"],
    }


def _validate_round5b_reviews_core(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    validate_round5b_context_artifacts(root, output_dir)
    inputs = {
        slot: {
            row["package"]["source_id"]: row
            for row in read_jsonl(output_dir / f"inputs_agent_{slot}.jsonl")
        }
        for slot in REVIEWER_SLOTS
    }
    packages = {
        row["source_id"]: row for row in read_jsonl(output_dir / "context_packages.jsonl")
    }
    selected = set(packages)
    prompt_sha = sha256_file(output_dir / "review_prompt.md")
    totals = Counter()
    source_cells: dict[str, dict[str, dict[str, Any]]] = {}
    for slot in REVIEWER_SLOTS:
        path = reviews_dir / f"reviews_agent_{slot}.jsonl"
        _require(path.is_file(), f"missing Round5b reviewer output: {slot}")
        rows = read_jsonl(path)
        _require(len(rows) == EXPECTED_SOURCE_COUNT, f"Round5b reviewer count mismatch: {slot}")
        by_source: dict[str, dict[str, Any]] = {}
        for row in rows:
            source_id = row.get("source_id")
            _require(isinstance(source_id, str) and source_id in selected, f"Round5b unknown source: {slot}")
            _require(source_id not in by_source, f"Round5b duplicate source: {slot}/{source_id}")
            by_source[source_id] = row
        _require(set(by_source) == selected, f"Round5b reviewer coverage mismatch: {slot}")
        for source_id, review in by_source.items():
            _exact_keys(review, REVIEW_FIELDS, f"Round5b review {slot}/{source_id}")
            _require(review["reviewer_slot"] == slot, f"Round5b review slot mismatch: {source_id}")
            envelope = inputs[slot][source_id]
            package = packages[source_id]
            _require(review["input_sha256"] == envelope["input_sha256"], f"Round5b input hash mismatch: {source_id}")
            _require(review["package_sha256"] == package["package_sha256"], f"Round5b package hash mismatch: {source_id}")
            _require(review["prompt_sha256"] == prompt_sha, f"Round5b prompt hash mismatch: {source_id}")
            _require(
                review["decision_sha256"] == _review_decision_hash(review, slot),
                f"Round5b decision hash mismatch: {source_id}",
            )
            _require(isinstance(review["model_version"], str) and review["model_version"], f"Round5b model missing: {source_id}")
            _require(isinstance(review["runtime_context_id"], str) and review["runtime_context_id"], f"Round5b runtime missing: {source_id}")
            _require(review["target_binding"] in TARGET_BINDINGS, f"Round5b target binding invalid: {source_id}")
            _require(review["tier_used"] in TIERS, f"Round5b tier invalid: {source_id}")
            open_ids = envelope["open_feature_ids"]
            decisions = review["cell_decisions"]
            _require(isinstance(decisions, list), f"Round5b cell decisions invalid: {source_id}")
            _require([item.get("feature_id") for item in decisions] == open_ids, f"Round5b open-cell coverage mismatch: {source_id}")
            source_file = package["source_file"]
            source_text = _read_bytes(root / "data/theory/PoL" / source_file, "Round5b source").decode("utf-8")
            for decision in decisions:
                _exact_keys(decision, DECISION_FIELDS, f"Round5b decision {slot}/{source_id}/{decision['feature_id']}")
                feature = next(item for item in envelope["open_feature_cases"] if item["feature_id"] == decision["feature_id"])
                _require(decision["verdict"] in VERDICTS, f"Round5b verdict must be binary: {source_id}/{decision['feature_id']}")
                _require(decision["required_facts"] == feature["required_facts"], f"Round5b required facts drift: {source_id}/{decision['feature_id']}")
                facts = decision["missing_required_facts"]
                _require(isinstance(facts, list), f"Round5b missing facts invalid: {source_id}/{decision['feature_id']}")
                if decision["verdict"] == "not_supported":
                    _require(bool(facts), f"Round5b not_supported lacks missing fact: {source_id}/{decision['feature_id']}")
                    _require(set(facts) <= set(feature["required_facts"]), f"Round5b unknown missing fact: {source_id}/{decision['feature_id']}")
                else:
                    _require(not facts, f"Round5b supported lists missing facts: {source_id}/{decision['feature_id']}")
                    _require(bool(decision["evidence"]), f"Round5b supported lacks evidence: {source_id}/{decision['feature_id']}")
                _require(decision["exception_scope"] is None or isinstance(decision["exception_scope"], str), f"Round5b exception scope invalid: {source_id}/{decision['feature_id']}")
                _require(isinstance(decision["rationale"], str) and 1 <= len(decision["rationale"]) <= 1000, f"Round5b rationale invalid: {source_id}/{decision['feature_id']}")
                scopes: set[str] = set()
                for index, evidence in enumerate(decision["evidence"]):
                    _exact_keys(evidence, EVIDENCE_FIELDS, f"Round5b evidence {slot}/{source_id}/{index}")
                    try:
                        scopes.add(_validate_evidence(evidence, package=package, source_text=source_text, tier=review["tier_used"], label=f"Round5b evidence {slot}/{source_id}"))
                    except Round5Error as exc:
                        raise Round5BError(exc.errors) from exc
                if decision["verdict"] == "supported":
                    if package["target_role"] in {"title", "lead_in"}:
                        _require(
                            scopes == {"target"}
                            and review["tier_used"] == "local"
                            and review["target_binding"] == "direct",
                            f"Round5b structural supported requires target-level evidence: {source_id}/{decision['feature_id']}",
                        )
                    else:
                        _require(review["target_binding"] in {"direct", "context_resolved"}, f"Round5b supported binding invalid: {source_id}")
                        if scopes - {"target"}:
                            _require(review["target_binding"] == "context_resolved", f"Round5b context binding missing: {source_id}")
                source_cells.setdefault(source_id, {}).setdefault(
                    decision["feature_id"], {}
                )[slot] = {
                    "reviewer_slot": slot,
                    "verdict": decision["verdict"],
                    "evidence": decision["evidence"],
                    "decision": copy.deepcopy(decision),
                }
                totals[decision["verdict"]] += 1
    # Aggregate in memory; this function deliberately writes no adjudication.
    source_rows: list[dict[str, Any]] = []
    for source_id in packages:
        envelope = inputs["a"][source_id]
        fixed = copy.deepcopy(envelope["fixed_feature_verdicts"])
        open_ids = envelope["open_feature_ids"]
        feature_order = list(envelope["prior_packet"]["round5"])
        merged = copy.deepcopy(fixed)
        feature_details: dict[str, Any] = {}
        for feature_id in feature_order:
            if feature_id in fixed:
                feature_details[feature_id] = {
                    "source": "fixed_round5_effective",
                    "verdict": fixed[feature_id],
                    "reviewers": {},
                    "supported_evidence": {},
                }
                continue
            verdicts = [
                source_cells[source_id][feature_id][slot]["verdict"]
                for slot in REVIEWER_SLOTS
            ]
            final_verdict = verdicts[0] if len(set(verdicts)) == 1 else "ambiguous"
            merged[feature_id] = final_verdict
            feature_details[feature_id] = {
                "source": "round5b_open_cell",
                "verdict": final_verdict,
                "reviewers": {
                    slot: copy.deepcopy(source_cells[source_id][feature_id][slot])
                    for slot in REVIEWER_SLOTS
                },
                "supported_evidence": (
                    {
                        slot: copy.deepcopy(source_cells[source_id][feature_id][slot]["evidence"])
                        for slot in REVIEWER_SLOTS
                    }
                    if final_verdict == "supported"
                    else {}
                ),
            }
        supported = [key for key, value in merged.items() if value == "supported"]
        not_supported = [key for key, value in merged.items() if value == "not_supported"]
        ambiguous = [key for key, value in merged.items() if value == "ambiguous"]
        if not ambiguous and supported:
            proposal_state = "eligible_for_separate_finalization"
            proposed_disposition = "candidate"
            reason = "all_seven_closed_with_supported"
        elif not ambiguous:
            proposal_state = "eligible_for_separate_finalization"
            proposed_disposition = "not_feature_with_reason"
            reason = "all_seven_closed_not_supported"
        else:
            proposal_state = "remain_hold"
            proposed_disposition = "hold"
            reason = "split_or_ambiguous_open_cell"
        source_rows.append(
            {
                "source_id": source_id,
                "target_role": envelope["package"]["target_role"],
                "packages_sha256": envelope["package"]["package_sha256"],
                "fixed_feature_verdicts": copy.deepcopy(fixed),
                "open_feature_ids": open_ids,
                "feature_verdicts": merged,
                "feature_details": feature_details,
                "supported_feature_ids": supported,
                "not_supported_feature_ids": not_supported,
                "ambiguous_feature_ids": ambiguous,
                "proposal": proposal_state,
                "proposed_disposition": proposed_disposition,
                "reason": reason,
            }
        )
    counts = Counter(row["proposed_disposition"] for row in source_rows)
    return {
        "status": "validated",
        "source_count": len(source_rows),
        "decision_count": sum(totals.values()),
        "decision_counts": dict(sorted(totals.items())),
        "source_proposal_counts": {
            "candidate": counts.get("candidate", 0),
            "not_feature_with_reason": counts.get("not_feature_with_reason", 0),
            "hold": counts.get("hold", 0),
        },
        "sources": source_rows,
    }


def _round5b_input_hashes(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
    round5_dir: Path,
) -> dict[str, Any]:
    return {
        "round5_adjudication": {
            "path": "data/theory/extraction/adjudication_round5.jsonl",
            "sha256": ROUND5_ADJUDICATION_SHA256,
        },
        "round5_context_manifest": {
            "path": _relative(round5_dir / "manifest.json", root),
            "sha256": ROUND5_CONTEXT_MANIFEST_SHA256,
            "manifest_sha256": ROUND5_CONTEXT_MANIFEST_INTERNAL_SHA256,
        },
        "round5_context_packages": {
            "path": _relative(round5_dir / "context_packages.jsonl", root),
            "sha256": ROUND5_CONTEXT_PACKAGES_SHA256,
        },
        "round5_inputs": {
            slot: {
                "path": _relative(round5_dir / f"inputs_agent_{slot}.jsonl", root),
                "sha256": ROUND5_INPUTS_SHA256[slot],
            }
            for slot in REVIEWER_SLOTS
        },
        "round5_reviews": {
            slot: {
                "path": _relative(round5_dir / "reviews" / f"reviews_agent_{slot}.jsonl", root),
                "sha256": ROUND5_REVIEWS_SHA256[slot],
            }
            for slot in REVIEWER_SLOTS
        },
        "round5_contract": {
            "path": _relative(round5_dir / "review_contract.json", root),
            "sha256": ROUND5_REVIEW_CONTRACT_SHA256,
        },
        "round5_schema": {
            "path": _relative(round5_dir / "review_output.schema.json", root),
            "sha256": ROUND5_REVIEW_SCHEMA_SHA256,
        },
        "round5_prompt": {
            "path": _relative(round5_dir / "review_prompt.md", root),
            "sha256": ROUND5_REVIEW_PROMPT_SHA256,
        },
        "round5_feature_matrix": {
            "path": _relative(round5_dir / "round5_feature_matrix.jsonl", root),
            "sha256": ROUND5_FEATURE_MATRIX_SHA256,
        },
        "round5_source_proposals": {
            "path": _relative(round5_dir / "round5_source_proposals.jsonl", root),
            "sha256": ROUND5_SOURCE_PROPOSALS_SHA256,
        },
        "round5_review_validation": {
            "path": _relative(round5_dir / "round5_review_validation.json", root),
            "sha256": ROUND5_REVIEW_VALIDATION_SHA256,
            "ledger_sha256": ROUND5_REVIEW_VALIDATION_INTERNAL_SHA256,
        },
        "round5_semantic_audit": {
            "path": "data/theory/extraction/round5/semantic_audit.json",
            "sha256": ROUND5_SEMANTIC_AUDIT_SHA256,
        },
        "round5_semantic_report": {
            "path": "reports/round5_not_feature_semantic_audit.md",
            "sha256": ROUND5_SEMANTIC_REPORT_SHA256,
        },
        "round5b_context_manifest": {
            "path": _relative(output_dir / "manifest.json", output_dir),
            "sha256": ROUND5B_CONTEXT_MANIFEST_SHA256,
            "manifest_sha256": ROUND5B_CONTEXT_MANIFEST_INTERNAL_SHA256,
        },
        "round5b_context_packages": {
            "path": "context_packages.jsonl",
            "sha256": ROUND5B_CONTEXT_PACKAGES_SHA256,
        },
        "round5b_inputs": {
            slot: {
                "path": f"inputs_agent_{slot}.jsonl",
                "sha256": ROUND5B_INPUTS_SHA256[slot],
            }
            for slot in REVIEWER_SLOTS
        },
        "round5b_contract": {
            "path": "review_contract.json",
            "sha256": ROUND5B_REVIEW_CONTRACT_SHA256,
        },
        "round5b_schema": {
            "path": "review_output.schema.json",
            "sha256": ROUND5B_REVIEW_SCHEMA_SHA256,
        },
        "round5b_prompt": {
            "path": "review_prompt.md",
            "sha256": ROUND5B_REVIEW_PROMPT_SHA256,
        },
        "round5b_reviews": {
            slot: {
                "path": _relative(reviews_dir / f"reviews_agent_{slot}.jsonl", output_dir),
                "sha256": ROUND5B_REVIEWS_SHA256[slot],
            }
            for slot in REVIEWER_SLOTS
        },
        "round5b_review_normalization": {
            "path": DEFAULT_REVIEW_NORMALIZATION_LEDGER.as_posix(),
            "sha256": ROUND5B_REVIEW_NORMALIZATION_LEDGER_SHA256,
            "ledger_sha256": ROUND5B_REVIEW_NORMALIZATION_LEDGER_INTERNAL_SHA256,
        },
    }


def _build_feature_matrix(
    report: dict[str, Any],
    envelopes: dict[str, dict[str, Any]],
    round5_matrix_by: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for source in report["sources"]:
        source_id = source["source_id"]
        envelope = envelopes[source_id]
        prior = envelope["prior_packet"]["round5"]
        features: list[dict[str, Any]] = []
        counts = Counter()
        for feature_id, prior_feature in prior.items():
            detail = source["feature_details"][feature_id]
            if detail["source"] == "fixed_round5_effective" and detail["verdict"] == "supported":
                upstream_row = round5_matrix_by.get(source_id)
                _require(upstream_row is not None, f"Round5 matrix missing fixed source: {source_id}")
                upstream_feature = next(
                    (item for item in upstream_row.get("features", []) if item.get("feature_id") == feature_id),
                    None,
                )
                _require(upstream_feature is not None, f"Round5 matrix missing fixed feature: {source_id}/{feature_id}")
                _require(
                    upstream_feature.get("effective_consensus_verdict") == "supported",
                    f"Round5 fixed supported verdict mismatch: {source_id}/{feature_id}",
                )
                upstream_reviewers = upstream_feature.get("reviewers", {})
                upstream_evidence = upstream_feature.get("supported_evidence", {})
                _require(
                    set(upstream_reviewers) == set(REVIEWER_SLOTS)
                    and set(upstream_evidence) == set(REVIEWER_SLOTS),
                    f"Round5 fixed supported reviewer coverage mismatch: {source_id}/{feature_id}",
                )
                reviewer_packet: dict[str, dict[str, Any]] = {}
                evidence_packet: dict[str, list[dict[str, Any]]] = {}
                for slot in REVIEWER_SLOTS:
                    reviewer = upstream_reviewers[slot]
                    evidence = copy.deepcopy(upstream_evidence[slot])
                    _require(
                        reviewer.get("valid") is True
                        and reviewer.get("verdict") == "supported",
                        f"Round5 fixed supported reviewer invalid: {source_id}/{feature_id}/{slot}",
                    )
                    _require(
                        isinstance(evidence, list) and bool(evidence),
                        f"Round5 fixed supported evidence missing: {source_id}/{feature_id}/{slot}",
                    )
                    evidence_packet[slot] = evidence
                    reviewer_packet[slot] = {
                        "reviewer_slot": slot,
                        "verdict": "supported",
                        "evidence": copy.deepcopy(evidence),
                        "decision": {
                            "feature_id": feature_id,
                            "verdict": "supported",
                            "evidence": copy.deepcopy(evidence),
                            "missing_required_facts": [],
                            "exception_scope": reviewer.get("exception_scope"),
                            "rationale": reviewer.get("rationale"),
                            "assessment_sha256": reviewer.get("assessment_sha256"),
                            "valid": True,
                            "review_source": "round5_feature_matrix",
                        },
                    }
                detail = {
                    "source": "fixed_round5_effective",
                    "verdict": "supported",
                    "reviewers": reviewer_packet,
                    "supported_evidence": evidence_packet,
                }
            verdict = detail["verdict"]
            counts[verdict] += 1
            features.append(
                {
                    "feature_id": feature_id,
                    "source": detail["source"],
                    "round5_raw_consensus_verdict": prior_feature["raw_consensus_verdict"],
                    "round5_effective_consensus_verdict": prior_feature["effective_consensus_verdict"],
                    "policy_override": copy.deepcopy(prior_feature["policy_override"]),
                    "final_verdict": verdict,
                    "closed": verdict in {"supported", "not_supported"},
                    "reviewers": copy.deepcopy(detail["reviewers"]),
                    "supported_evidence": copy.deepcopy(detail["supported_evidence"]),
                }
            )
        row: dict[str, Any] = {
            "schema": "pol2-round5b-feature-matrix-row-v1",
            "source_id": source_id,
            "target_role": source["target_role"],
            "fixed_feature_verdicts": copy.deepcopy(source["fixed_feature_verdicts"]),
            "open_feature_ids": copy.deepcopy(source["open_feature_ids"]),
            "features": features,
            "counts": {
                "supported": counts.get("supported", 0),
                "not_supported": counts.get("not_supported", 0),
                "ambiguous": counts.get("ambiguous", 0),
            },
            "all_features_closed": counts.get("ambiguous", 0) == 0,
        }
        row["matrix_row_sha256"] = sha_without(row, "matrix_row_sha256")
        rows.append(row)
    return rows


def _build_source_proposals(
    report: dict[str, Any],
    matrix: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    source_by = {row["source_id"]: row for row in report["sources"]}
    proposals: list[dict[str, Any]] = []
    for matrix_row in matrix:
        source = source_by[matrix_row["source_id"]]
        feature_evidence: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for feature in matrix_row["features"]:
            if feature["final_verdict"] != "supported":
                continue
            reviewers = feature.get("reviewers", {})
            evidence = feature.get("supported_evidence", {})
            _require(
                set(reviewers) == set(REVIEWER_SLOTS)
                and set(evidence) == set(REVIEWER_SLOTS),
                "Round5b supported reviewer coverage mismatch: "
                f"{matrix_row['source_id']}/{feature['feature_id']}",
            )
            for slot in REVIEWER_SLOTS:
                reviewer = reviewers[slot]
                slot_evidence = evidence[slot]
                _require(
                    reviewer.get("verdict") == "supported"
                    and reviewer.get("decision", {}).get("verdict") == "supported",
                    "Round5b supported reviewer verdict mismatch: "
                    f"{matrix_row['source_id']}/{feature['feature_id']}/{slot}",
                )
                _require(
                    isinstance(slot_evidence, list) and bool(slot_evidence),
                    "Round5b supported evidence missing: "
                    f"{matrix_row['source_id']}/{feature['feature_id']}/{slot}",
                )
                _require(
                    reviewer.get("evidence") == slot_evidence,
                    "Round5b supported evidence mismatch: "
                    f"{matrix_row['source_id']}/{feature['feature_id']}/{slot}",
                )
            feature_evidence[feature["feature_id"]] = copy.deepcopy(evidence)
        feature_reasons = {
            feature["feature_id"]: {
                "source": feature["source"],
                "reviewers": (
                    {
                        slot: {
                            "rationale": item["decision"]["rationale"],
                            "missing_required_facts": copy.deepcopy(item["decision"]["missing_required_facts"]),
                        }
                        for slot, item in feature["reviewers"].items()
                    }
                    if feature["reviewers"]
                    else {}
                ),
            }
            for feature in matrix_row["features"]
            if feature["final_verdict"] == "not_supported"
        }
        row = {
            "schema": "pol2-round5b-source-proposal-v1",
            "source_id": matrix_row["source_id"],
            "target_role": matrix_row["target_role"],
            "proposal": source["proposal"],
            "proposed_disposition": source["proposed_disposition"],
            "eligible": source["proposal"] == "eligible_for_separate_finalization",
            "reason": source["reason"],
            "feature_verdicts": copy.deepcopy(source["feature_verdicts"]),
            "supported_feature_ids": copy.deepcopy(source["supported_feature_ids"]),
            "not_supported_feature_ids": copy.deepcopy(source["not_supported_feature_ids"]),
            "ambiguous_feature_ids": copy.deepcopy(source["ambiguous_feature_ids"]),
            "supported_evidence": feature_evidence,
            "feature_reasons": feature_reasons,
            "not_feature_reason": (
                "all seven feature cells are closed not_supported; see feature_reasons"
                if source["proposed_disposition"] == "not_feature_with_reason"
                else None
            ),
        }
        row["proposal_sha256"] = sha_without(row, "proposal_sha256")
        proposals.append(row)
    return proposals


def aggregate_round5b_reviews(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
    *,
    round5_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    round5_dir = (round5_dir or root / DEFAULT_ROUND5_DIR).resolve()
    _verify_frozen_round5b_inputs(root, output_dir, reviews_dir, round5_dir)
    report = _validate_round5b_reviews_core(root, output_dir, reviews_dir)
    inputs = {
        row["package"]["source_id"]: row
        for row in read_jsonl(output_dir / "inputs_agent_a.jsonl")
    }
    round5_matrix_by = {
        row["source_id"]: row
        for row in read_jsonl(round5_dir / "round5_feature_matrix.jsonl")
    }
    matrix = _build_feature_matrix(report, inputs, round5_matrix_by)
    proposals = _build_source_proposals(report, matrix)
    matrix_bytes = jsonl_bytes(matrix)
    proposal_bytes = jsonl_bytes(proposals)
    proposal_counts = Counter(row["proposed_disposition"] for row in proposals)
    input_hashes = _round5b_input_hashes(root, output_dir, reviews_dir, round5_dir)
    validation = {
        "schema": "pol2-round5b-review-validation-v1",
        "version": ROUND5B_VERSION,
        "status": "validated",
        "input_hashes": input_hashes,
        "source_count": report["source_count"],
        "open_cell_count": sum(len(row["open_feature_ids"]) for row in report["sources"]),
        "fixed_cell_count": sum(len(row["fixed_feature_verdicts"]) for row in report["sources"]),
        "reviewer_rows_per_slot": report["source_count"],
        "reviewer_row_count": report["source_count"] * len(REVIEWER_SLOTS),
        "cell_decision_count": report["decision_count"],
        "decision_counts": report["decision_counts"],
        "decision_hash_scopes": copy.deepcopy(DECISION_HASH_SCOPES),
        "source_proposal_counts": {
            "candidate": proposal_counts.get("candidate", 0),
            "not_feature_with_reason": proposal_counts.get("not_feature_with_reason", 0),
            "hold": proposal_counts.get("hold", 0),
        },
        "output_hashes": {
            "feature_matrix": {"path": "round5b_feature_matrix.jsonl", "count": len(matrix), "sha256": sha256_bytes(matrix_bytes)},
            "source_proposals": {"path": "round5b_source_proposals.jsonl", "count": len(proposals), "sha256": sha256_bytes(proposal_bytes)},
        },
    }
    validation["ledger_sha256"] = sha_without(validation, "ledger_sha256")
    files = {
        "round5b_feature_matrix.jsonl": matrix_bytes,
        "round5b_source_proposals.jsonl": proposal_bytes,
        "round5b_review_validation.json": json_bytes(validation),
    }
    _verify_aggregation_output_pins(files)
    return {
        "feature_matrix": matrix,
        "source_proposals": proposals,
        "validation": validation,
        "files": files,
    }


def _verify_aggregation_output_pins(files: dict[str, bytes]) -> None:
    for name, expected in FROZEN_AGGREGATION_OUTPUT_HASHES.items():
        if expected == "__PENDING__":
            continue
        actual = sha256_bytes(files[name])
        _require(
            actual == expected,
            f"frozen Round5b output hash mismatch: {name} expected={expected} actual={actual}",
        )


def validate_round5b_reviews(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    return aggregate_round5b_reviews(root, output_dir, reviews_dir)["validation"]


def write_round5b_aggregation_artifacts(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    bundle = aggregate_round5b_reviews(root, output_dir, reviews_dir)
    _verify_aggregation_output_pins(bundle["files"])
    for name, content in bundle["files"].items():
        _write_atomic(output_dir / name, content)
    validate_round5b_aggregation_artifacts(root, output_dir, reviews_dir)
    validation = bundle["validation"]
    return {
        "status": "written",
        "source_count": validation["source_count"],
        "open_cell_count": validation["open_cell_count"],
        "fixed_cell_count": validation["fixed_cell_count"],
        "cell_decision_count": validation["cell_decision_count"],
        "source_proposal_counts": validation["source_proposal_counts"],
        "ledger_sha256": validation["ledger_sha256"],
        "feature_matrix_sha256": validation["output_hashes"]["feature_matrix"]["sha256"],
        "source_proposals_sha256": validation["output_hashes"]["source_proposals"]["sha256"],
    }


def validate_round5b_aggregation_artifacts(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    bundle = aggregate_round5b_reviews(root, output_dir, reviews_dir)
    for name, expected in FROZEN_AGGREGATION_OUTPUT_HASHES.items():
        if expected == "__PENDING__":
            continue
        path = output_dir / name
        _require(path.is_file(), f"missing Round5b aggregation artifact: {name}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            f"frozen Round5b output hash mismatch: {name} expected={expected} actual={actual}",
        )
    for name, content in bundle["files"].items():
        path = output_dir / name
        _require(path.is_file(), f"missing Round5b aggregation artifact: {name}")
        _require(path.read_bytes() == content, f"Round5b aggregation artifact failed deterministic validation: {name}")
    validation = read_json(output_dir / "round5b_review_validation.json")
    _require(
        validation["ledger_sha256"] == sha_without(validation, "ledger_sha256"),
        "Round5b aggregation ledger hash mismatch",
    )
    return {
        "status": "validated",
        "source_count": validation["source_count"],
        "open_cell_count": validation["open_cell_count"],
        "fixed_cell_count": validation["fixed_cell_count"],
        "cell_decision_count": validation["cell_decision_count"],
        "source_proposal_counts": validation["source_proposal_counts"],
        "ledger_sha256": validation["ledger_sha256"],
    }


