"""Deterministic Round 6 targeted closure context.

Round 6 reopens only the unresolved cells left by the versioned Round 5b
adjudication. It creates reviewer inputs and policy artifacts, never reviewer
answers or a final adjudication.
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
    DEPENDENCY_KINDS,
    EVIDENCE_FIELDS,
    EVIDENCE_SCOPES,
    FEATURE_DEFINITIONS_SHA256,
    FORBIDDEN_INPUT_KEYS,
    REVIEWER_SLOTS,
    TARGET_BINDINGS,
    TARGET_BRIDGE_FIELDS,
    TIERS,
    Round5Error,
    _validate_evidence,
    _walk_keys,
)


ROUND6_VERSION = "pol2-round6-targeted-closure-v1"
ROUND6_CONTRACT_ID = "pol2-round6-targeted-closure-review-v1"
SELECTION_POLICY = "round5b-final-hold-targeted-closure-v1"

EXPECTED_SOURCE_COUNT = 80
EXPECTED_PROPOSAL_HOLD_COUNT = 49
EXPECTED_SEMANTIC_BLOCKED_COUNT = 31
EXPECTED_SPLIT_CELL_COUNT = 75
EXPECTED_SEMANTIC_OPEN_CELL_COUNT = 217
EXPECTED_OPEN_CELL_COUNT = 292
EXPECTED_FIXED_CELL_COUNT = 268
EXPECTED_SUSPECT_COUNT = 27
EXPECTED_REJECT_COUNT = 4
EXPECTED_TARGET_LEVEL_FEATURE_PRESENT_COUNT = 4
EXPECTED_CLOSED_CELL_COUNT = 239
EXPECTED_UNRESOLVED_CELL_COUNT = 53
EXPECTED_UNANIMOUS_SUPPORTED_CELLS = 22
EXPECTED_UNANIMOUS_NOT_SUPPORTED_CELLS = 217
EXPECTED_CANDIDATE_SOURCE_COUNT = 8
EXPECTED_NOT_FEATURE_SOURCE_COUNT = 29
EXPECTED_HOLD_SOURCE_COUNT = 43
EXPECTED_INVALID_ASSESSMENT_COUNT = 1

DEFAULT_ROUND5_CONTEXT = Path("artifacts/theory/round5_context")
DEFAULT_ROUND5B_CONTEXT = Path("artifacts/theory/round5b_context")
DEFAULT_ROUND5B_ADJUDICATION = Path(
    "data/theory/extraction/adjudication_round5b.jsonl"
)
DEFAULT_SEMANTIC_AUDIT = Path("data/theory/extraction/round5b/semantic_audit.json")
DEFAULT_SEMANTIC_REPORT = Path("reports/round5b_semantic_audit.md")
DEFAULT_NORMALIZATION_LEDGER = Path(
    "data/theory/extraction/round5b/review_normalization.json"
)
DEFAULT_REVIEW_NORMALIZATION_LEDGER = Path(
    "data/theory/extraction/round6/review_normalization.json"
)
DEFAULT_OUTPUT = Path("artifacts/theory/round6_context")

UNIFIED_DECISION_HASH_SCOPE = "review_record_without_decision_sha256"
LEGACY_REVIEW_C_DECISION_HASH_SCOPE = "cell_decisions_canonical_json"
ROUND6_REVIEW_C_ORIGINAL_SHA256 = (
    "a6e1577534bf1cb4a3dcf0149c4fa8333821497937a6b846881192a3cc11ad85"
)
ROUND6_REVIEW_C_NORMALIZED_SHA256 = (
    "51c37181881a783c505f63aebd15830966a4d30e87850ca70573160fa269ebea"
)
ROUND6_REVIEW_NORMALIZATION_LEDGER_SHA256 = (
    "1645ff46d672a25f554e2565faaeb3865409dff96a6da73bd7b6ff55a01c3217"
)
ROUND6_REVIEW_NORMALIZATION_LEDGER_INTERNAL_SHA256 = (
    "77005e38c36af74fdb93a9f8cf47c7e00440be1f858beefc48fe58485d0cbc17"
)

FROZEN_INPUT_HASHES = {
    "round5b_adjudication": (
        "data/theory/extraction/adjudication_round5b.jsonl",
        "a7fd406c07fa041de9f211797a05b16ee482f224eb905a60b8b6c111a007c3d0",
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
    "round5_context_manifest": (
        "artifacts/theory/round5_context/manifest.json",
        "1753423d576936aaedc15cc3e71c9b91cb350b94536693834ca69eb1ae356cc4",
    ),
    "round5_context_packages": (
        "artifacts/theory/round5_context/context_packages.jsonl",
        "a0eb39f4b4fa3c3497a6ebbdab812ca1733b83d224b95065e984106d8b74f474",
    ),
    "round5_feature_matrix": (
        "artifacts/theory/round5_context/round5_feature_matrix.jsonl",
        "8e6aa84d72a505e93be980aa96b009cd34e71991d63a8fedcf1a13eaea0ed03d",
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
}

FROZEN_INTERNAL_HASHES = {
    "round5b_context_manifest": "74125a13fd84b00975bccbd13fe9e77cd61e539535c1f337614559899c934788",
    "round5b_review_validation": "98f6da64cb469420db3b277716dc6a879fa2be3cd42c319225b9d6e7a4ab2a85",
    "round5b_review_normalization": "3cbdfefc27e1469ac11ae0d94d74f2409ff29ab62e3eacfd4981b764286f7410",
    "round5b_semantic_decision_ledger": "a731d3074fb074c1408fe7ba6d939242df94790df02f175a4b0b8a7490dc46e7",
    "round5_context_manifest": "ba674e0676a91b0f919d14bc31a8db05057434ef40d51d13df111e8996318df1",
}

FROZEN_REVIEW_HASHES = {
    "a": "477acd5d508ecd8fd9456ddc9631bfc411dffcbded6dabed49980768f8225bb8",
    "b": "c56afe2c75d6e53311e02fdae6a94ced0ac79cd0d8e5b3b6c7b9785a617b0b46",
    "c": "51c37181881a783c505f63aebd15830966a4d30e87850ca70573160fa269ebea",
}

DECISION_HASH_SCOPES = {
    slot: UNIFIED_DECISION_HASH_SCOPE for slot in REVIEWER_SLOTS
}

FROZEN_AGGREGATION_OUTPUT_HASHES = {
    "round6_feature_matrix.jsonl": "daf3e9ad19217381d3c456c52794472b80d85b59fdad70fedb0f8577b306b95c",
    "round6_source_proposals.jsonl": "bee7d943a4214332ab04e7ad7821b1dd45bbe35142c5372313fb17bfead20ae4",
    "round6_review_validation.json": "5c679f93b5cd255d8ec7c0ca0a07bd3e1a0377385fe7390ad0632b8b271b260b",
}

PERSPECTIVES = {
    "a": {
        "id": "evidence_closure_audit",
        "summary": "证据闭合审计：从 target 与最小 bridge 重验七特征所需事实是否真正闭合。",
    },
    "b": {
        "id": "two_to_one_dissent_prosecutor",
        "summary": "2:1 分歧反方审查：同时审查少数票与多数票，专门攻击多数票可能遗漏的反例和过度标签。",
    },
    "c": {
        "id": "semantic_blocker_specialist",
        "summary": "语义阻断专审：聚焦 public mutuality 过标、partial target relation 与四条 target-level feature present。",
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
FORBIDDEN_6_INPUT_KEYS = FORBIDDEN_INPUT_KEYS - {"rationale"}


class Round6Error(ValueError):
    def __init__(self, errors: str | Iterable[str]) -> None:
        items = [errors] if isinstance(errors, str) else [str(item) for item in errors]
        self.errors = items
        super().__init__("\n".join(items))


@dataclass(frozen=True)
class Round6ContextBundle:
    packages: list[dict[str, Any]]
    inputs: dict[str, list[dict[str, Any]]]
    contract: dict[str, Any]
    schema: dict[str, Any]
    prompt: str
    manifest: dict[str, Any]
    files: dict[str, bytes]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise Round6Error(message)


def _read_bytes(path: Path, label: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Round6Error(f"cannot read {label} {path}: {exc}") from exc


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


def _verify_frozen_inputs(root: Path, paths: dict[str, Path]) -> None:
    for label, (relative, expected) in FROZEN_INPUT_HASHES.items():
        path = paths.get(label)
        _require(path is not None, f"frozen input path missing: {label}")
        _require(path.is_file(), f"frozen input missing: {label}: {path}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            "frozen Round6 input hash mismatch: "
            f"{label} path={_relative(path, root)} expected={expected} actual={actual}",
        )


def _r5b_raw_consensus(feature: dict[str, Any]) -> str:
    reviewers = feature.get("reviewers", {})
    if set(reviewers) != set(REVIEWER_SLOTS):
        return feature["round5_raw_consensus_verdict"]
    verdicts = [reviewers[slot]["verdict"] for slot in REVIEWER_SLOTS]
    return verdicts[0] if len(set(verdicts)) == 1 else "ambiguous"


def _round5b_prior_feature(feature: dict[str, Any]) -> dict[str, Any]:
    reviewers: dict[str, dict[str, Any]] = {}
    for slot, item in feature.get("reviewers", {}).items():
        decision = item.get("decision", {})
        reviewers[slot] = {
            "verdict": item["verdict"],
            "rationale": decision.get("rationale"),
            "evidence": copy.deepcopy(item.get("evidence", [])),
            "origin": decision.get("review_source", "round5b_review"),
        }
    return {
        "source": feature["source"],
        "raw_consensus_verdict": _r5b_raw_consensus(feature),
        "effective_consensus_verdict": feature["final_verdict"],
        "reviewed_in_round5b": (
            feature["source"] == "round5b_open_cell" and bool(reviewers)
        ),
        "reviewers": reviewers,
    }


def _package(
    source: dict[str, Any],
    open_feature_ids: list[str],
    open_cell_basis: str,
) -> dict[str, Any]:
    package: dict[str, Any] = {
        "schema": "pol2-round6-context-package-v1",
        "allowed_use": "round6_context_review_only",
        "selection_policy": SELECTION_POLICY,
        "round5b_package_sha256": source["package_sha256"],
        "source_id": source["source_id"],
        "source_file": source["source_file"],
        "source_file_sha256": source["source_file_sha256"],
        "source_order": source["source_order"],
        "target_role": source["target_role"],
        "dependency_flags": copy.deepcopy(source["dependency_flags"]),
        "section_path": copy.deepcopy(source["section_path"]),
        "target": copy.deepcopy(source["target"]),
        "previous_unit": copy.deepcopy(source.get("previous_unit")),
        "next_unit": copy.deepcopy(source.get("next_unit")),
        "views": copy.deepcopy(source["views"]),
        "open_feature_ids": copy.deepcopy(open_feature_ids),
        "open_cell_basis": open_cell_basis,
        "package_sha256": "",
    }
    _require(
        set(package["views"]) == {"local", "section"},
        f"Round6 source views invalid: {source['source_id']}",
    )
    package["package_sha256"] = sha_without(package, "package_sha256")
    return package


def _feature_cases(
    feature_ids: list[str],
    features_by_id: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    return [
        {
            "feature_id": feature_id,
            "definition": features_by_id[feature_id].get("definition", ""),
            "required_facts": copy.deepcopy(
                features_by_id[feature_id].get("required_facts", [])
            ),
            "exceptions": copy.deepcopy(
                features_by_id[feature_id].get("exceptions", [])
            ),
        }
        for feature_id in feature_ids
    ]


def _contract(features: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": "pol2-round6-review-contract-v1",
        "contract_id": ROUND6_CONTRACT_ID,
        "version": ROUND6_VERSION,
        "round": "6",
        "selection_policy": SELECTION_POLICY,
        "expected_source_count": EXPECTED_SOURCE_COUNT,
        "expected_open_cell_count": EXPECTED_OPEN_CELL_COUNT,
        "reviewer_slots": list(REVIEWER_SLOTS),
        "reviewer_perspectives": copy.deepcopy(PERSPECTIVES),
        "feature_definitions": copy.deepcopy(features),
        "allowed_verdicts": sorted(VERDICTS),
        "allowed_target_bindings": sorted(TARGET_BINDINGS),
        "allowed_tiers": sorted(TIERS),
        "allowed_evidence_scopes": sorted(EVIDENCE_SCOPES),
        "allowed_dependency_kinds": sorted(DEPENDENCY_KINDS),
        "required_review_fields": sorted(REVIEW_FIELDS),
        "required_decision_fields": sorted(DECISION_FIELDS),
        "required_evidence_fields": sorted(EVIDENCE_FIELDS),
        "required_target_bridge_fields": sorted(TARGET_BRIDGE_FIELDS),
        "open_cells": "binary_supported_or_not_supported",
        "no_ambiguous_verdict": True,
        "structural_policy": {
            "applies_to": ["title", "lead_in"],
            "section_inheritance_allowed": False,
            "supported_requires_target_level_predicate": True,
        },
        "prior_packet_policy": {
            "use": "correction_only",
            "includes_round5_and_round5b": True,
            "includes_semantic_verdict_and_risk": True,
            "old_round_dispositions_included": False,
            "prior_votes_are_not_evidence": True,
        },
        "aggregation": {
            "final_adjudication_write_allowed": False,
            "reviewer_answer_generation_in_this_step": False,
            "open_cell_required_agreement": "3_of_3_exact",
        },
        "blocker_focus": {
            "public_mutuality_overlabel": True,
            "partial_target_relation": True,
            "target_level_feature_present_count": EXPECTED_TARGET_LEVEL_FEATURE_PRESENT_COUNT,
        },
    }


def _target_bridge_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "dependency_kind": {"enum": sorted(DEPENDENCY_KINDS)},
            "target_span": {"type": "string"},
            "target_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "bridge_excerpt": {"type": ["string", "null"]},
            "bridge_span": {"type": ["string", "null"]},
            "bridge_sha256": {"type": ["string", "null"]},
        },
        "required": sorted(TARGET_BRIDGE_FIELDS),
    }


def _schema(feature_ids: list[str]) -> dict[str, Any]:
    evidence_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "excerpt": {"type": "string", "minLength": 1},
            "span": {"type": "string"},
            "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "scope": {"enum": sorted(EVIDENCE_SCOPES)},
            "target_bridge": _target_bridge_schema(),
        },
        "required": sorted(EVIDENCE_FIELDS),
    }
    decision_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "feature_id": {"enum": feature_ids},
            "verdict": {"enum": sorted(VERDICTS)},
            "evidence": {"type": "array", "items": evidence_schema},
            "missing_required_facts": {"type": "array", "items": {"type": "string"}},
            "required_facts": {"type": "array", "items": {"type": "string"}, "minItems": 1},
            "exception_scope": {"type": ["string", "null"]},
            "rationale": {"type": "string", "minLength": 1, "maxLength": 1000},
        },
        "required": sorted(DECISION_FIELDS),
        "allOf": [
            {
                "if": {"properties": {"verdict": {"const": "supported"}}},
                "then": {
                    "properties": {
                        "evidence": {"minItems": 1},
                        "missing_required_facts": {"maxItems": 0},
                    }
                },
            },
            {
                "if": {"properties": {"verdict": {"const": "not_supported"}}},
                "then": {
                    "properties": {
                        "evidence": {"maxItems": 0},
                        "missing_required_facts": {"minItems": 1},
                    }
                },
            },
        ],
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "pol2-round6-review-output-v1",
        "type": "object",
        "additionalProperties": False,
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
            "cell_decisions": {"type": "array", "minItems": 1, "items": decision_schema},
            "decision_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        },
        "required": sorted(REVIEW_FIELDS),
    }


def _prompt_text() -> str:
    return """# Round 6 定向闭合审查

本轮只处理 Round5b final adjudication 中 status=hold 的 80 个 source。不得新增 feature、规则、标签或轮次。每个输入给出 `open_feature_ids` 和 `fixed_feature_verdicts`。只对 open cells 作答，禁止重审 fixed cells。

共同要求：

- 每个 open cell 必须二选一：`supported` 或 `not_supported`，禁止 `ambiguous`。
- supported 必须给出 target 内逐字证据，或能明确回指 target 的最小上下文证据；excerpt、绝对 span、sha256 和 target_bridge 必须闭合。
- not_supported 必须在 missing_required_facts 中明确指出缺少的事实，不能只写“证据不足”。
- `title` / `lead_in` 只有在 target 自身形成明确谓词时才可 supported，禁止从 section、父列表或相邻单元继承关系谓词。
- prior_packet 只用于发现原先遗漏或过度标签，不能把历史票数、raw consensus 或 semantic verdict 当作事实证据。
- 七特征定义和 required_facts 只在输入中读取，不得自行扩展。

## Slot A：证据闭合审计

逐 required fact 检查同一 target 是否出现 actor、对象、行为和后果，以及 exceptions 是否被实际触发。证据不足时明确列出缺失事实。

## Slot B：2:1 分歧反方审查

对 Round5b 的 2:1 split cell，必须分别审视多数票与少数票。主动寻找否定、单向传播、名词列举、局部线索和 scope exception 等反例。多数票不是事实，少数票也不能因票数少而忽略。

## Slot C：语义阻断专审

专门复核 Round5b semantic audit 的 SUSPECT/REJECT：重点攻击 public mutuality 的公共/普惠过度标签、partial target relation 中尚未闭合的事实，以及四条 `TARGET_LEVEL_FEATURE_PRESENT`。必须回到 target 本身决定关系是否存在，不得用公共、善意、服务、治理等主题词补足。

严格按 review_output.schema.json 返回本轮 open cells 的二元决定。
"""


def _manifest_payload(
    root: Path,
    input_paths: dict[str, Path],
    selected_ids: list[str],
    feature_ids: list[str],
    files_without_manifest: dict[str, bytes],
    *,
    semantic_verdict_counts: dict[str, int],
    semantic_risk_counts: dict[str, int],
) -> dict[str, Any]:
    bindings: dict[str, Any] = {}
    counts = {
        "round5b_adjudication": 428,
        "round5b_context_packages": 111,
        "round5b_input_a": 111,
        "round5b_input_b": 111,
        "round5b_input_c": 111,
        "round5b_review_a": 111,
        "round5b_review_b": 111,
        "round5b_review_c": 111,
        "round5b_source_proposals": 111,
        "round5b_feature_matrix": 111,
        "round5b_review_normalization": 111,
        "round5b_semantic_audit": 62,
        "round5b_semantic_report": 62,
        "round5_context_packages": 139,
        "round5_feature_matrix": 139,
        "round5_review_a": 139,
        "round5_review_b": 139,
        "round5_review_c": 139,
    }
    for label in FROZEN_INPUT_HASHES:
        value: dict[str, Any] = {
            "path": _relative(input_paths[label], root),
            "sha256": FROZEN_INPUT_HASHES[label][1],
        }
        if label in counts:
            value["count"] = counts[label]
        bindings[label] = value
    bindings["round5b_context_manifest"]["manifest_sha256"] = FROZEN_INTERNAL_HASHES[
        "round5b_context_manifest"
    ]
    bindings["round5b_review_validation"]["ledger_sha256"] = FROZEN_INTERNAL_HASHES[
        "round5b_review_validation"
    ]
    bindings["round5b_review_normalization"]["ledger_sha256"] = FROZEN_INTERNAL_HASHES[
        "round5b_review_normalization"
    ]
    bindings["round5b_semantic_audit"]["decision_ledger_sha256"] = FROZEN_INTERNAL_HASHES[
        "round5b_semantic_decision_ledger"
    ]
    bindings["round5_context_manifest"]["manifest_sha256"] = FROZEN_INTERNAL_HASHES[
        "round5_context_manifest"
    ]
    output_hashes = {
        "context_packages": {
            "path": "context_packages.jsonl",
            "count": EXPECTED_SOURCE_COUNT,
            "sha256": sha256_bytes(files_without_manifest["context_packages.jsonl"]),
        },
        "reviewer_inputs": {
            slot: {
                "path": f"inputs_agent_{slot}.jsonl",
                "count": EXPECTED_SOURCE_COUNT,
                "perspective": PERSPECTIVES[slot]["id"],
                "sha256": sha256_bytes(
                    files_without_manifest[f"inputs_agent_{slot}.jsonl"]
                ),
            }
            for slot in REVIEWER_SLOTS
        },
        "review_contract": {
            "path": "review_contract.json",
            "sha256": sha256_bytes(files_without_manifest["review_contract.json"]),
        },
        "review_output_schema": {
            "path": "review_output.schema.json",
            "sha256": sha256_bytes(files_without_manifest["review_output.schema.json"]),
        },
        "review_prompt": {
            "path": "review_prompt.md",
            "sha256": sha256_bytes(files_without_manifest["review_prompt.md"]),
        },
    }
    manifest: dict[str, Any] = {
        "schema": "pol2-round6-context-manifest-v1",
        "build_version": ROUND6_VERSION,
        "selection_policy": SELECTION_POLICY,
        "expected_source_count": EXPECTED_SOURCE_COUNT,
        "actual_source_count": len(selected_ids),
        "selected_source_ids": copy.deepcopy(selected_ids),
        "feature_ids": copy.deepcopy(feature_ids),
        "selection_breakdown": {
            "proposal_remain_hold_2_to_1": EXPECTED_PROPOSAL_HOLD_COUNT,
            "semantic_blocked_reset_all": EXPECTED_SEMANTIC_BLOCKED_COUNT,
        },
        "open_cell_breakdown": {
            "proposal_hold_split_cells": EXPECTED_SPLIT_CELL_COUNT,
            "semantic_blocked_all_features": EXPECTED_SEMANTIC_OPEN_CELL_COUNT,
            "total": EXPECTED_OPEN_CELL_COUNT,
        },
        "fixed_cell_count": EXPECTED_FIXED_CELL_COUNT,
        "semantic_verdict_counts": semantic_verdict_counts,
        "semantic_risk_counts": semantic_risk_counts,
        "target_level_feature_present_count": EXPECTED_TARGET_LEVEL_FEATURE_PRESENT_COUNT,
        "reviewer_perspectives": copy.deepcopy(PERSPECTIVES),
        "source_bindings": bindings,
        "outputs": output_hashes,
        "policy": {
            "open_cells_binary_only": True,
            "no_ambiguous_verdict": True,
            "fixed_cells_not_reopened": True,
            "reviewer_answers_generated": False,
            "final_adjudication_write_allowed": False,
            "title_lead_section_inheritance_allowed": False,
        },
        "manifest_sha256": "",
    }
    manifest["manifest_sha256"] = sha_without(manifest, "manifest_sha256")
    return manifest


def _build_round6_snapshot(
    root: Path,
    *,
    round5b_dir: Path,
    round5b_adjudication_path: Path,
    semantic_audit_path: Path,
    semantic_report_path: Path,
    normalization_ledger_path: Path,
    round5_context_dir: Path,
) -> Round6ContextBundle:
    input_paths = {
        "round5b_adjudication": round5b_adjudication_path,
        "round5b_context_manifest": round5b_dir / "manifest.json",
        "round5b_context_packages": round5b_dir / "context_packages.jsonl",
        "round5b_input_a": round5b_dir / "inputs_agent_a.jsonl",
        "round5b_input_b": round5b_dir / "inputs_agent_b.jsonl",
        "round5b_input_c": round5b_dir / "inputs_agent_c.jsonl",
        "round5b_review_a": round5b_dir / "reviews/reviews_agent_a.jsonl",
        "round5b_review_b": round5b_dir / "reviews/reviews_agent_b.jsonl",
        "round5b_review_c": round5b_dir / "reviews/reviews_agent_c.jsonl",
        "round5b_review_contract": round5b_dir / "review_contract.json",
        "round5b_review_schema": round5b_dir / "review_output.schema.json",
        "round5b_review_prompt": round5b_dir / "review_prompt.md",
        "round5b_source_proposals": round5b_dir / "round5b_source_proposals.jsonl",
        "round5b_feature_matrix": round5b_dir / "round5b_feature_matrix.jsonl",
        "round5b_review_validation": round5b_dir / "round5b_review_validation.json",
        "round5b_review_normalization": normalization_ledger_path,
        "round5b_semantic_audit": semantic_audit_path,
        "round5b_semantic_report": semantic_report_path,
        "round5_context_manifest": round5_context_dir / "manifest.json",
        "round5_context_packages": round5_context_dir / "context_packages.jsonl",
        "round5_feature_matrix": round5_context_dir / "round5_feature_matrix.jsonl",
        "round5_review_a": round5_context_dir / "reviews/reviews_agent_a.jsonl",
        "round5_review_b": round5_context_dir / "reviews/reviews_agent_b.jsonl",
        "round5_review_c": round5_context_dir / "reviews/reviews_agent_c.jsonl",
    }
    _verify_frozen_inputs(root, input_paths)

    final_rows = read_jsonl(round5b_adjudication_path)
    _require(len(final_rows) == 428, "Round5b adjudication count mismatch")
    final_by = {row["source_id"]: row for row in final_rows}
    _require(len(final_by) == 428, "Round5b adjudication duplicate source")
    _require(
        Counter(row["status"] for row in final_rows) == {"resolved": 348, "hold": 80},
        "Round5b final status counts mismatch",
    )
    hold_ids = [row["source_id"] for row in final_rows if row["status"] == "hold"]
    _require(len(hold_ids) == EXPECTED_SOURCE_COUNT, "Round5b hold count mismatch")

    proposals_rows = read_jsonl(input_paths["round5b_source_proposals"])
    proposals = {row["source_id"]: row for row in proposals_rows}
    _require(len(proposals) == 111, "Round5b proposal count mismatch")
    matrix_rows = read_jsonl(input_paths["round5b_feature_matrix"])
    matrix = {row["source_id"]: row for row in matrix_rows}
    _require(len(matrix) == 111, "Round5b matrix count mismatch")
    packages = {
        row["source_id"]: row
        for row in read_jsonl(input_paths["round5b_context_packages"])
    }
    _require(len(packages) == 111, "Round5b package count mismatch")
    prior_rows = {
        row["package"]["source_id"]: row
        for row in read_jsonl(input_paths["round5b_input_a"])
    }
    _require(len(prior_rows) == 111, "Round5b prior input count mismatch")
    audit = read_json(input_paths["round5b_semantic_audit"])
    _require(audit["sealed"] is True, "Round5b semantic audit is not sealed")
    _require(
        audit["decision_ledger_sha256"]
        == FROZEN_INTERNAL_HASHES["round5b_semantic_decision_ledger"],
        "Round5b semantic ledger pin mismatch",
    )
    semantic = {row["source_id"]: row for row in audit["decisions"]}
    eligible_ids = set(semantic)
    _require(len(eligible_ids) == 62, "Round5b semantic eligible count mismatch")

    proposal_hold_ids = {
        source_id
        for source_id in hold_ids
        if proposals[source_id]["eligible"] is False
        and proposals[source_id]["proposed_disposition"] == "hold"
    }
    semantic_blocked_ids = {
        source_id
        for source_id in hold_ids
        if source_id in semantic and semantic[source_id]["verdict"] in {"SUSPECT", "REJECT"}
    }
    _require(len(proposal_hold_ids) == EXPECTED_PROPOSAL_HOLD_COUNT, "Round6 proposal hold count mismatch")
    _require(len(semantic_blocked_ids) == EXPECTED_SEMANTIC_BLOCKED_COUNT, "Round6 semantic block count mismatch")
    _require(
        proposal_hold_ids.isdisjoint(semantic_blocked_ids)
        and proposal_hold_ids | semantic_blocked_ids == set(hold_ids),
        "Round6 hold partition mismatch",
    )
    verdict_counts = Counter(
        semantic[source_id]["verdict"] for source_id in semantic_blocked_ids
    )
    _require(
        verdict_counts
        == {"SUSPECT": EXPECTED_SUSPECT_COUNT, "REJECT": EXPECTED_REJECT_COUNT},
        "Round6 semantic verdict split mismatch",
    )
    risk_counts = Counter(
        code
        for source_id in semantic_blocked_ids
        for code in semantic[source_id]["risk_codes"]
    )
    _require(
        risk_counts.get("TARGET_LEVEL_FEATURE_PRESENT", 0)
        == EXPECTED_TARGET_LEVEL_FEATURE_PRESENT_COUNT,
        "Round6 target-level blocker count mismatch",
    )

    contract5b = read_json(input_paths["round5b_review_contract"])
    features = [
        {
            "feature_id": item["feature_id"],
            "definition": item.get("definition", ""),
            "required_facts": copy.deepcopy(item.get("required_facts", [])),
            "exceptions": copy.deepcopy(item.get("exceptions", [])),
        }
        for item in contract5b["feature_definitions"]
    ]
    _require(len(features) == 7, "Round6 feature count mismatch")
    feature_ids = [item["feature_id"] for item in features]
    features_by_id = {item["feature_id"]: item for item in features}

    cases: list[dict[str, Any]] = []
    for source_id in hold_ids:
        if source_id in proposal_hold_ids:
            selection_class = "proposal_remain_hold_2_to_1"
            open_cell_basis = "round5b_split_2_to_1"
            open_ids = copy.deepcopy(proposals[source_id]["ambiguous_feature_ids"])
            feature_map = {
                feature["feature_id"]: feature for feature in matrix[source_id]["features"]
            }
            for feature_id in open_ids:
                _require(
                    proposals[source_id]["feature_verdicts"].get(feature_id)
                    == "ambiguous",
                    f"Round6 proposal-open cell is not ambiguous: {source_id}/{feature_id}",
                )
                verdicts = [
                    feature_map[feature_id]["reviewers"][slot]["verdict"]
                    for slot in REVIEWER_SLOTS
                ]
                counts = Counter(verdicts)
                _require(
                    sorted(counts.values()) == [1, 2]
                    and set(counts) <= VERDICTS,
                    f"Round6 proposal-open cell is not 2:1: {source_id}/{feature_id}",
                )
            fixed = {
                feature_id: verdict
                for feature_id, verdict in proposals[source_id]["feature_verdicts"].items()
                if feature_id not in open_ids
            }
            _require(
                set(fixed.values()) <= VERDICTS,
                f"Round6 fixed cell is not closed: {source_id}",
            )
        else:
            selection_class = "semantic_blocked_reset_all"
            open_cell_basis = "round5b_semantic_block_reset_all"
            open_ids = list(feature_ids)
            fixed = {}
        _require(
            set(fixed).isdisjoint(open_ids)
            and set(fixed) | set(open_ids) == set(feature_ids),
            f"Round6 open/fixed coverage mismatch: {source_id}",
        )
        source_package = packages[source_id]
        package = _package(source_package, open_ids, open_cell_basis)
        prior_r5 = prior_rows[source_id]["prior_packet"]["round5"]
        r5b_feature_map = {
            feature["feature_id"]: feature for feature in matrix[source_id]["features"]
        }
        prior_packet = {
            "round5": copy.deepcopy(prior_r5),
            "round5b": {
                feature_id: _round5b_prior_feature(r5b_feature_map[feature_id])
                for feature_id in feature_ids
            },
            "semantic_audit": (
                {
                    "verdict": semantic[source_id]["verdict"],
                    "risk_codes": copy.deepcopy(semantic[source_id]["risk_codes"]),
                }
                if source_id in semantic_blocked_ids
                else None
            ),
            "selection": {
                "source_class": selection_class,
                "open_cell_basis": open_cell_basis,
            },
        }
        _require(
            set(prior_packet["round5"]) == set(feature_ids),
            f"Round6 Round5 prior feature coverage mismatch: {source_id}",
        )
        for feature_id in feature_ids:
            r5_reviewers = prior_packet["round5"][feature_id]["reviewers"]
            _require(
                set(r5_reviewers) == set(REVIEWER_SLOTS),
                f"Round6 Round5 reviewer coverage mismatch: {source_id}/{feature_id}",
            )
        cases.append(
            {
                "source_id": source_id,
                "selection_class": selection_class,
                "open_cell_basis": open_cell_basis,
                "open_feature_ids": open_ids,
                "fixed_feature_verdicts": fixed,
                "package": package,
                "prior_packet": prior_packet,
            }
        )

    open_count = sum(len(case["open_feature_ids"]) for case in cases)
    fixed_count = sum(len(case["fixed_feature_verdicts"]) for case in cases)
    split_count = sum(
        len(case["open_feature_ids"])
        for case in cases
        if case["selection_class"] == "proposal_remain_hold_2_to_1"
    )
    semantic_open_count = sum(
        len(case["open_feature_ids"])
        for case in cases
        if case["selection_class"] == "semantic_blocked_reset_all"
    )
    _require(open_count == EXPECTED_OPEN_CELL_COUNT, "Round6 open-cell count mismatch")
    _require(fixed_count == EXPECTED_FIXED_CELL_COUNT, "Round6 fixed-cell count mismatch")
    _require(split_count == EXPECTED_SPLIT_CELL_COUNT, "Round6 split-cell count mismatch")
    _require(
        semantic_open_count == EXPECTED_SEMANTIC_OPEN_CELL_COUNT,
        "Round6 semantic-open cell count mismatch",
    )

    packages_out = [case["package"] for case in cases]
    inputs: dict[str, list[dict[str, Any]]] = {}
    contract = _contract(features)
    contract_bytes = json_bytes(contract)
    prompt = _prompt_text()
    prompt_bytes = prompt.encode("utf-8")
    schema = _schema(feature_ids)
    schema_bytes = json_bytes(schema)
    for slot in REVIEWER_SLOTS:
        rows: list[dict[str, Any]] = []
        for ordinal, case in enumerate(cases):
            row: dict[str, Any] = {
                "schema": "pol2-round6-review-input-v1",
                "review_contract_id": ROUND6_CONTRACT_ID,
                "review_contract_sha256": sha256_bytes(contract_bytes),
                "feature_definitions_sha256": FEATURE_DEFINITIONS_SHA256,
                "reviewer_slot": slot,
                "review_perspective": PERSPECTIVES[slot]["id"],
                "ordinal": ordinal,
                "package": copy.deepcopy(case["package"]),
                "package_sha256": case["package"]["package_sha256"],
                "prior_packet": copy.deepcopy(case["prior_packet"]),
                "fixed_feature_verdicts": copy.deepcopy(case["fixed_feature_verdicts"]),
                "open_feature_ids": copy.deepcopy(case["open_feature_ids"]),
                "open_feature_cases": _feature_cases(
                    case["open_feature_ids"], features_by_id
                ),
                "input_sha256": "",
            }
            row["input_sha256"] = sha_without(row, "input_sha256")
            rows.append(row)
        inputs[slot] = rows

    files_without_manifest = {
        "context_packages.jsonl": jsonl_bytes(packages_out),
        **{
            f"inputs_agent_{slot}.jsonl": jsonl_bytes(inputs[slot])
            for slot in REVIEWER_SLOTS
        },
        "review_contract.json": contract_bytes,
        "review_output.schema.json": schema_bytes,
        "review_prompt.md": prompt_bytes,
    }
    manifest = _manifest_payload(
        root,
        input_paths,
        hold_ids,
        feature_ids,
        files_without_manifest,
        semantic_verdict_counts=dict(sorted(verdict_counts.items())),
        semantic_risk_counts=dict(sorted(risk_counts.items())),
    )
    files = {**files_without_manifest, "manifest.json": json_bytes(manifest)}
    bundle = Round6ContextBundle(
        packages=packages_out,
        inputs=inputs,
        contract=contract,
        schema=schema,
        prompt=prompt,
        manifest=manifest,
        files=files,
    )
    _validate_bundle(bundle)
    return bundle


def _validate_bundle(bundle: Round6ContextBundle) -> None:
    expected_input_fields = {
        "schema",
        "review_contract_id",
        "review_contract_sha256",
        "feature_definitions_sha256",
        "reviewer_slot",
        "review_perspective",
        "ordinal",
        "package",
        "package_sha256",
        "prior_packet",
        "fixed_feature_verdicts",
        "open_feature_ids",
        "open_feature_cases",
        "input_sha256",
    }
    _require(
        len(bundle.packages) == EXPECTED_SOURCE_COUNT,
        "Round6 package count mismatch",
    )
    source_ids = [package["source_id"] for package in bundle.packages]
    _require(len(set(source_ids)) == EXPECTED_SOURCE_COUNT, "Round6 duplicate source")
    feature_ids = bundle.manifest["feature_ids"]
    for package in bundle.packages:
        _require(
            package["package_sha256"] == sha_without(package, "package_sha256"),
            f"Round6 package hash mismatch: {package['source_id']}",
        )
        _require(
            set(package["views"]) == {"local", "section"}
            and package["target"]["source_id"] == package["source_id"],
            f"Round6 package target/views mismatch: {package['source_id']}",
        )
    for slot in REVIEWER_SLOTS:
        rows = bundle.inputs[slot]
        _require(len(rows) == EXPECTED_SOURCE_COUNT, f"Round6 input count mismatch: {slot}")
        _require(
            [row["package"]["source_id"] for row in rows] == source_ids,
            f"Round6 input order mismatch: {slot}",
        )
        for ordinal, row in enumerate(rows):
            _exact_keys(row, expected_input_fields, f"Round6 input {slot}[{ordinal}]")
            _require(row["reviewer_slot"] == slot, f"Round6 input slot mismatch: {slot}")
            _require(row["ordinal"] == ordinal, f"Round6 input ordinal mismatch: {slot}")
            _require(row["package"] == bundle.packages[ordinal], f"Round6 input package mismatch: {slot}")
            _require(
                row["package_sha256"] == row["package"]["package_sha256"],
                f"Round6 input package hash mismatch: {slot}",
            )
            _require(
                [case["feature_id"] for case in row["open_feature_cases"]]
                == row["open_feature_ids"],
                f"Round6 open feature case mismatch: {slot}",
            )
            _require(
                set(row["fixed_feature_verdicts"]).isdisjoint(row["open_feature_ids"])
                and set(row["fixed_feature_verdicts"]) | set(row["open_feature_ids"])
                == set(feature_ids),
                f"Round6 fixed/open coverage mismatch: {slot}",
            )
            _require(
                row["input_sha256"] == sha_without(row, "input_sha256"),
                f"Round6 input self-hash mismatch: {slot}",
            )
            forbidden = _walk_keys(row) & FORBIDDEN_6_INPUT_KEYS
            _require(
                not forbidden,
                f"Round6 input contains old labels: {slot}: {sorted(forbidden)}",
            )


def build_round6_context_artifacts(
    root: Path,
    output_dir: Path | None = None,
    *,
    round5b_dir: Path | None = None,
    round5b_adjudication_path: Path | None = None,
    semantic_audit_path: Path | None = None,
    semantic_report_path: Path | None = None,
    normalization_ledger_path: Path | None = None,
    round5_context_dir: Path | None = None,
) -> Round6ContextBundle:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    round5b_dir = (round5b_dir or root / DEFAULT_ROUND5B_CONTEXT).resolve()
    round5b_adjudication_path = (
        round5b_adjudication_path or root / DEFAULT_ROUND5B_ADJUDICATION
    ).resolve()
    semantic_audit_path = (semantic_audit_path or root / DEFAULT_SEMANTIC_AUDIT).resolve()
    semantic_report_path = (
        semantic_report_path or root / DEFAULT_SEMANTIC_REPORT
    ).resolve()
    normalization_ledger_path = (
        normalization_ledger_path or root / DEFAULT_NORMALIZATION_LEDGER
    ).resolve()
    round5_context_dir = (
        round5_context_dir or root / DEFAULT_ROUND5_CONTEXT
    ).resolve()
    bundle = _build_round6_snapshot(
        root,
        round5b_dir=round5b_dir,
        round5b_adjudication_path=round5b_adjudication_path,
        semantic_audit_path=semantic_audit_path,
        semantic_report_path=semantic_report_path,
        normalization_ledger_path=normalization_ledger_path,
        round5_context_dir=round5_context_dir,
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, content in bundle.files.items():
        _write_atomic(output_dir / name, content)
    validate_round6_context_artifacts(
        root,
        output_dir,
        round5b_dir=round5b_dir,
        round5b_adjudication_path=round5b_adjudication_path,
        semantic_audit_path=semantic_audit_path,
        semantic_report_path=semantic_report_path,
        normalization_ledger_path=normalization_ledger_path,
        round5_context_dir=round5_context_dir,
    )
    return bundle


def validate_round6_context_artifacts(
    root: Path,
    output_dir: Path | None = None,
    *,
    round5b_dir: Path | None = None,
    round5b_adjudication_path: Path | None = None,
    semantic_audit_path: Path | None = None,
    semantic_report_path: Path | None = None,
    normalization_ledger_path: Path | None = None,
    round5_context_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    round5b_dir = (round5b_dir or root / DEFAULT_ROUND5B_CONTEXT).resolve()
    round5b_adjudication_path = (
        round5b_adjudication_path or root / DEFAULT_ROUND5B_ADJUDICATION
    ).resolve()
    semantic_audit_path = (semantic_audit_path or root / DEFAULT_SEMANTIC_AUDIT).resolve()
    semantic_report_path = (
        semantic_report_path or root / DEFAULT_SEMANTIC_REPORT
    ).resolve()
    normalization_ledger_path = (
        normalization_ledger_path or root / DEFAULT_NORMALIZATION_LEDGER
    ).resolve()
    round5_context_dir = (
        round5_context_dir or root / DEFAULT_ROUND5_CONTEXT
    ).resolve()
    expected = _build_round6_snapshot(
        root,
        round5b_dir=round5b_dir,
        round5b_adjudication_path=round5b_adjudication_path,
        semantic_audit_path=semantic_audit_path,
        semantic_report_path=semantic_report_path,
        normalization_ledger_path=normalization_ledger_path,
        round5_context_dir=round5_context_dir,
    )
    for name, content in expected.files.items():
        path = output_dir / name
        _require(path.is_file(), f"missing Round6 artifact: {name}")
        _require(
            path.read_bytes() == content,
            f"Round6 artifact failed deterministic validation: {name}",
        )
    return {
        "status": "validated",
        "source_count": len(expected.packages),
        "open_cell_count": sum(
            len(row["open_feature_ids"]) for row in expected.inputs["a"]
        ),
        "fixed_cell_count": sum(
            len(row["fixed_feature_verdicts"]) for row in expected.inputs["a"]
        ),
        "split_cell_count": EXPECTED_SPLIT_CELL_COUNT,
        "semantic_open_cell_count": EXPECTED_SEMANTIC_OPEN_CELL_COUNT,
        "manifest_sha256": expected.manifest["manifest_sha256"],
    }


def _review_decision_hash(review: dict[str, Any], slot: str) -> str:
    _require(slot in REVIEWER_SLOTS, f"unknown reviewer slot: {slot}")
    if DECISION_HASH_SCOPES[slot] == "cell_decisions_canonical_json":
        return sha256_text(canonical_json(review["cell_decisions"]))
    return sha_without(review, "decision_sha256")


def _verify_frozen_reviews(reviews_dir: Path) -> None:
    for slot in REVIEWER_SLOTS:
        path = reviews_dir / f"reviews_agent_{slot}.jsonl"
        _require(path.is_file(), f"missing Round6 reviewer output: {slot}")
        actual = sha256_file(path)
        expected = FROZEN_REVIEW_HASHES[slot]
        _require(
            actual == expected,
            "frozen Round6 review hash mismatch: "
            f"{slot} expected={expected} actual={actual}",
        )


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
    payloads = {
        "disposition": dispositions,
        "cell_decisions": [row["cell_decisions"] for row in rows],
        "evidence": [
            [decision["evidence"] for decision in row["cell_decisions"]]
            for row in rows
        ],
        "rationale": [
            [decision["rationale"] for decision in row["cell_decisions"]]
            for row in rows
        ],
        "all_non_decision_fields": [
            {key: value for key, value in row.items() if key != "decision_sha256"}
            for row in rows
        ],
    }
    return {
        name: sha256_text(canonical_json(payload))
        for name, payload in payloads.items()
    }


def _build_round6_review_c_normalization(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
) -> dict[str, Any]:
    review_path = reviews_dir / "reviews_agent_c.jsonl"
    raw_before = _read_bytes(review_path, "legacy Round6 reviewer C output")
    actual_original_sha = sha256_bytes(raw_before)
    _require(
        actual_original_sha == ROUND6_REVIEW_C_ORIGINAL_SHA256,
        "legacy Round6 reviewer C hash mismatch: "
        f"expected={ROUND6_REVIEW_C_ORIGINAL_SHA256} actual={actual_original_sha}",
    )
    rows_before = [
        json.loads(line)
        for line in raw_before.decode("utf-8").splitlines()
        if line.strip()
    ]
    _require(
        len(rows_before) == EXPECTED_SOURCE_COUNT,
        f"legacy Round6 reviewer C row count mismatch: {len(rows_before)}",
    )
    rows_after = copy.deepcopy(rows_before)
    seen_sources: set[str] = set()
    row_receipts: list[dict[str, Any]] = []
    for ordinal, (before, after) in enumerate(zip(rows_before, rows_after)):
        source_id = before.get("source_id")
        _require(
            isinstance(source_id, str) and source_id and source_id not in seen_sources,
            f"legacy Round6 reviewer C source invalid: row={ordinal}",
        )
        seen_sources.add(source_id)
        _exact_keys(before, REVIEW_FIELDS, f"legacy Round6 review c/{source_id}")
        _require(
            before["reviewer_slot"] == "c",
            f"legacy Round6 reviewer C slot mismatch: {source_id}",
        )
        recomputed_legacy = sha256_text(canonical_json(before["cell_decisions"]))
        _require(
            before["decision_sha256"] == recomputed_legacy,
            "legacy Round6 reviewer C cell-decisions hash mismatch: "
            f"{source_id} stored={before['decision_sha256']} recomputed={recomputed_legacy}",
        )
        after["decision_sha256"] = sha_without(after, "decision_sha256")
        payload_before = sha_without(before, "decision_sha256")
        payload_after = sha_without(after, "decision_sha256")
        _require(
            payload_before == payload_after,
            f"Round6 reviewer C non-hash payload changed: {source_id}",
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
        "Round6 reviewer C normalization changed a non-hash field group",
    )
    other_reviews = {
        slot: sha256_file(reviews_dir / f"reviews_agent_{slot}.jsonl")
        for slot in ("a", "b")
    }
    _require(
        other_reviews
        == {"a": FROZEN_REVIEW_HASHES["a"], "b": FROZEN_REVIEW_HASHES["b"]},
        "Round6 reviewer A/B changed during reviewer C normalization",
    )
    normalized_bytes = jsonl_bytes(rows_after)
    ledger: dict[str, Any] = {
        "schema": "pol2-round6-review-normalization-v1",
        "version": ROUND6_VERSION,
        "reviewer_slot": "c",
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
            "from": LEGACY_REVIEW_C_DECISION_HASH_SCOPE,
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


def _validate_round6_review_c_normalization(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
    ledger_path: Path,
) -> dict[str, Any]:
    _require(
        ROUND6_REVIEW_C_NORMALIZED_SHA256 != "__PENDING__"
        and ROUND6_REVIEW_NORMALIZATION_LEDGER_SHA256 != "__PENDING__",
        "Round6 reviewer normalization pins are not finalized",
    )
    review_path = reviews_dir / "reviews_agent_c.jsonl"
    _require(review_path.is_file(), f"missing normalized Round6 reviewer C: {review_path}")
    _require(
        sha256_file(review_path) == ROUND6_REVIEW_C_NORMALIZED_SHA256,
        "normalized Round6 reviewer C hash mismatch",
    )
    _require(ledger_path.is_file(), f"missing Round6 normalization ledger: {ledger_path}")
    _require(
        sha256_file(ledger_path) == ROUND6_REVIEW_NORMALIZATION_LEDGER_SHA256,
        "Round6 reviewer normalization ledger file hash mismatch",
    )
    ledger = read_json(ledger_path)
    _require(
        ledger.get("schema") == "pol2-round6-review-normalization-v1",
        "Round6 reviewer normalization schema mismatch",
    )
    _require(ledger.get("version") == ROUND6_VERSION, "Round6 reviewer normalization version mismatch")
    _require(ledger.get("reviewer_slot") == "c", "Round6 reviewer normalization slot mismatch")
    _require(
        ledger.get("ledger_sha256") == sha_without(ledger, "ledger_sha256"),
        "Round6 reviewer normalization internal hash mismatch",
    )
    _require(
        ledger.get("ledger_sha256") == ROUND6_REVIEW_NORMALIZATION_LEDGER_INTERNAL_SHA256,
        "Round6 reviewer normalization internal pin mismatch",
    )
    _require(
        ledger.get("original", {}).get("sha256") == ROUND6_REVIEW_C_ORIGINAL_SHA256,
        "Round6 reviewer normalization original pin mismatch",
    )
    _require(
        ledger.get("normalized", {}).get("sha256") == ROUND6_REVIEW_C_NORMALIZED_SHA256,
        "Round6 reviewer normalization output pin mismatch",
    )
    _require(
        ledger.get("hash_scope_change")
        == {
            "from": LEGACY_REVIEW_C_DECISION_HASH_SCOPE,
            "to": UNIFIED_DECISION_HASH_SCOPE,
            "only_review_field_changed": "decision_sha256",
        },
        "Round6 reviewer normalization hash-scope receipt mismatch",
    )
    _require(
        ledger.get("other_reviews")
        == {"a": FROZEN_REVIEW_HASHES["a"], "b": FROZEN_REVIEW_HASHES["b"]},
        "Round6 reviewer normalization A/B binding mismatch",
    )
    rows = read_jsonl(review_path)
    receipts = ledger.get("rows")
    _require(
        len(rows) == EXPECTED_SOURCE_COUNT
        and isinstance(receipts, list)
        and len(receipts) == len(rows),
        "Round6 reviewer normalization row count mismatch",
    )
    for ordinal, (row, receipt) in enumerate(zip(rows, receipts)):
        source_id = row["source_id"]
        _require(row["reviewer_slot"] == "c", f"Round6 normalized reviewer slot mismatch: {source_id}")
        full_row_hash = sha_without(row, "decision_sha256")
        _require(
            row["decision_sha256"] == full_row_hash,
            f"Round6 normalized reviewer full-row hash mismatch: {source_id}",
        )
        legacy_hash = sha256_text(canonical_json(row["cell_decisions"]))
        _require(
            receipt.get("ordinal") == ordinal
            and receipt.get("source_id") == source_id
            and receipt.get("previous_decision_sha256") == legacy_hash
            and receipt.get("recomputed_legacy_cell_decisions_sha256") == legacy_hash
            and receipt.get("normalized_full_row_sha256") == full_row_hash
            and receipt.get("non_decision_payload_sha256_before") == full_row_hash
            and receipt.get("non_decision_payload_sha256_after") == full_row_hash,
            f"Round6 reviewer normalization receipt mismatch: {source_id}",
        )
    fingerprints = _review_normalization_fingerprints(rows)
    unchanged = ledger.get("unchanged_checks", {})
    _require(set(unchanged) == set(fingerprints), "Round6 normalization unchanged-check coverage mismatch")
    for name, actual in fingerprints.items():
        item = unchanged[name]
        _require(
            item.get("unchanged") is True
            and item.get("before_sha256") == item.get("after_sha256") == actual,
            f"Round6 reviewer normalization unchanged-check failed: {name}",
        )
    return {
        "status": "validated",
        "reviewer_slot": "c",
        "row_count": len(rows),
        "original_sha256": ROUND6_REVIEW_C_ORIGINAL_SHA256,
        "normalized_sha256": ROUND6_REVIEW_C_NORMALIZED_SHA256,
        "ledger_sha256": ledger["ledger_sha256"],
        "ledger_file_sha256": ROUND6_REVIEW_NORMALIZATION_LEDGER_SHA256,
    }


def normalize_round6_review_c(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
    ledger_path: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    ledger_path = (ledger_path or root / DEFAULT_REVIEW_NORMALIZATION_LEDGER).resolve()
    review_path = reviews_dir / "reviews_agent_c.jsonl"
    _require(review_path.is_file(), f"missing Round6 reviewer C: {review_path}")
    current_sha = sha256_file(review_path)
    if current_sha == ROUND6_REVIEW_C_NORMALIZED_SHA256:
        summary = _validate_round6_review_c_normalization(
            root, output_dir, reviews_dir, ledger_path
        )
        return {**summary, "status": "already_normalized"}
    built = _build_round6_review_c_normalization(root, output_dir, reviews_dir)
    _require(
        built["normalized_sha256"] == ROUND6_REVIEW_C_NORMALIZED_SHA256,
        "normalized Round6 reviewer C does not match the hard pin: "
        f"expected={ROUND6_REVIEW_C_NORMALIZED_SHA256} actual={built['normalized_sha256']}",
    )
    _require(
        sha256_bytes(built["ledger_bytes"])
        == ROUND6_REVIEW_NORMALIZATION_LEDGER_SHA256,
        "Round6 reviewer normalization ledger file does not match the hard pin: "
        f"expected={ROUND6_REVIEW_NORMALIZATION_LEDGER_SHA256} "
        f"actual={sha256_bytes(built['ledger_bytes'])}",
    )
    _require(
        built["ledger_sha256"]
        == ROUND6_REVIEW_NORMALIZATION_LEDGER_INTERNAL_SHA256,
        "Round6 reviewer normalization internal ledger pin mismatch",
    )
    _write_atomic(ledger_path, built["ledger_bytes"])
    _write_atomic(review_path, built["normalized_bytes"])
    summary = _validate_round6_review_c_normalization(
        root, output_dir, reviews_dir, ledger_path
    )
    return {**summary, "status": "normalized"}


def _fixed_reviewer_evidence(
    feature: dict[str, Any],
    prior_feature: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    if feature["final_verdict"] != "supported":
        return {}, {}
    evidence: dict[str, Any] = {}
    reviewers: dict[str, Any] = {}
    for slot in REVIEWER_SLOTS:
        reviewer = prior_feature["reviewers"][slot]
        _require(
            reviewer["verdict"] == "supported" and bool(reviewer["evidence"]),
            f"Round6 fixed supported evidence invalid: {feature['feature_id']}/{slot}",
        )
        evidence[slot] = copy.deepcopy(reviewer["evidence"])
        reviewers[slot] = copy.deepcopy(reviewer)
    return reviewers, evidence


def _validate_round6_reviews_core(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
) -> dict[str, Any]:
    validate_round6_context_artifacts(root, output_dir)
    _verify_frozen_reviews(reviews_dir)
    _validate_round6_review_c_normalization(
        root,
        output_dir,
        reviews_dir,
        root / DEFAULT_REVIEW_NORMALIZATION_LEDGER,
    )
    inputs: dict[str, dict[str, dict[str, Any]]] = {}
    source_order: list[str] | None = None
    prompt_sha = sha256_file(output_dir / "review_prompt.md")
    for slot in REVIEWER_SLOTS:
        rows = read_jsonl(output_dir / f"inputs_agent_{slot}.jsonl")
        _require(len(rows) == EXPECTED_SOURCE_COUNT, f"Round6 input count mismatch: {slot}")
        slot_by = {row["package"]["source_id"]: row for row in rows}
        _require(len(slot_by) == EXPECTED_SOURCE_COUNT, f"Round6 input duplicate source: {slot}")
        order = [row["package"]["source_id"] for row in rows]
        if source_order is None:
            source_order = order
        else:
            _require(order == source_order, f"Round6 input source order mismatch: {slot}")
        inputs[slot] = slot_by
    assert source_order is not None
    selected = set(source_order)
    totals = Counter()
    valid_totals = Counter()
    patterns = Counter()
    invalid_assessments: list[dict[str, Any]] = []
    source_cells: dict[str, dict[str, dict[str, Any]]] = {}
    for slot in REVIEWER_SLOTS:
        rows = read_jsonl(reviews_dir / f"reviews_agent_{slot}.jsonl")
        _require(len(rows) == EXPECTED_SOURCE_COUNT, f"Round6 reviewer count mismatch: {slot}")
        by_source: dict[str, dict[str, Any]] = {}
        for row in rows:
            source_id = row.get("source_id")
            _require(source_id in selected, f"Round6 review unknown source: {slot}/{source_id}")
            _require(source_id not in by_source, f"Round6 review duplicate source: {slot}/{source_id}")
            by_source[source_id] = row
        _require(set(by_source) == selected, f"Round6 review coverage mismatch: {slot}")
        for source_id in source_order:
            review = by_source[source_id]
            _exact_keys(review, REVIEW_FIELDS, f"Round6 review {slot}/{source_id}")
            _require(review["reviewer_slot"] == slot, f"Round6 review slot mismatch: {source_id}")
            envelope = inputs[slot][source_id]
            package = envelope["package"]
            _require(review["input_sha256"] == envelope["input_sha256"], f"Round6 review input hash mismatch: {source_id}")
            _require(review["package_sha256"] == package["package_sha256"], f"Round6 review package hash mismatch: {source_id}")
            _require(review["prompt_sha256"] == prompt_sha, f"Round6 review prompt hash mismatch: {source_id}")
            _require(
                review["decision_sha256"] == _review_decision_hash(review, slot),
                f"Round6 review decision hash mismatch: {slot}/{source_id}",
            )
            _require(isinstance(review["model_version"], str) and review["model_version"], f"Round6 review model missing: {source_id}")
            _require(isinstance(review["runtime_context_id"], str) and review["runtime_context_id"], f"Round6 review runtime missing: {source_id}")
            _require(review["target_binding"] in TARGET_BINDINGS, f"Round6 target binding invalid: {source_id}")
            _require(review["tier_used"] in TIERS, f"Round6 tier invalid: {source_id}")
            decisions = review["cell_decisions"]
            _require(isinstance(decisions, list), f"Round6 decisions invalid: {source_id}")
            _require(
                [item.get("feature_id") for item in decisions]
                == envelope["open_feature_ids"],
                f"Round6 open-cell coverage mismatch: {source_id}",
            )
            source_text = _read_bytes(
                root / "data/theory/PoL" / package["source_file"],
                "Round6 source",
            ).decode("utf-8")
            feature_cases = {
                item["feature_id"]: item for item in envelope["open_feature_cases"]
            }
            for decision in decisions:
                feature_id = decision.get("feature_id")
                label = f"Round6 decision {slot}/{source_id}/{feature_id}"
                _exact_keys(decision, DECISION_FIELDS, label)
                feature = feature_cases[feature_id]
                verdict = decision["verdict"]
                _require(verdict in VERDICTS, f"Round6 verdict must be binary: {source_id}/{feature_id}")
                _require(decision["required_facts"] == feature["required_facts"], f"Round6 required facts drift: {source_id}/{feature_id}")
                facts = decision["missing_required_facts"]
                _require(isinstance(facts, list), f"Round6 missing facts invalid: {source_id}/{feature_id}")
                if verdict == "supported":
                    _require(not facts, f"Round6 supported lists missing facts: {source_id}/{feature_id}")
                    _require(bool(decision["evidence"]), f"Round6 supported lacks evidence: {source_id}/{feature_id}")
                else:
                    _require(bool(facts), f"Round6 not_supported lacks missing fact: {source_id}/{feature_id}")
                    _require(set(facts) <= set(feature["required_facts"]), f"Round6 unknown missing fact: {source_id}/{feature_id}")
                    _require(decision["evidence"] == [], f"Round6 not_supported carries evidence: {source_id}/{feature_id}")
                _require(
                    decision["exception_scope"] is None
                    or isinstance(decision["exception_scope"], str),
                    f"Round6 exception scope invalid: {source_id}/{feature_id}",
                )
                _require(
                    isinstance(decision["rationale"], str)
                    and 1 <= len(decision["rationale"]) <= 1000,
                    f"Round6 rationale invalid: {source_id}/{feature_id}",
                )
                scopes: set[str] = set()
                evidence_errors: list[str] = []
                for index, evidence in enumerate(decision["evidence"]):
                    try:
                        scopes.add(
                            _validate_evidence(
                                evidence,
                                package=package,
                                source_text=source_text,
                                tier=review["tier_used"],
                                label=f"Round6 evidence {slot}/{source_id}/{index}",
                            )
                        )
                    except Round5Error as exc:
                        evidence_errors.extend(exc.errors)
                if verdict == "supported":
                    if package["target_role"] in {"title", "lead_in"}:
                        if not (
                            scopes == {"target"}
                            and review["tier_used"] == "local"
                            and review["target_binding"] == "direct"
                        ):
                            evidence_errors.append(
                                "structural supported requires target-level evidence"
                            )
                    else:
                        if review["target_binding"] not in {"direct", "context_resolved"}:
                            evidence_errors.append("supported binding invalid")
                        if scopes - {"target"}:
                            if review["target_binding"] != "context_resolved":
                                evidence_errors.append("context binding missing")
                invalid_reason = "; ".join(evidence_errors) if evidence_errors else None
                source_cells.setdefault(source_id, {}).setdefault(feature_id, {})[slot] = {
                    "reviewer_slot": slot,
                    "valid": invalid_reason is None,
                    "invalid_reason": invalid_reason,
                    "verdict": verdict,
                    "evidence": copy.deepcopy(decision["evidence"]),
                    "decision": copy.deepcopy(decision),
                }
                totals[verdict] += 1
                if invalid_reason is None:
                    valid_totals[verdict] += 1
    sources: list[dict[str, Any]] = []
    for source_id in source_order:
        envelope = inputs["a"][source_id]
        fixed = copy.deepcopy(envelope["fixed_feature_verdicts"])
        open_ids = envelope["open_feature_ids"]
        feature_ids = list(envelope["prior_packet"]["round5"])
        merged = copy.deepcopy(fixed)
        feature_details: dict[str, Any] = {}
        for feature_id in feature_ids:
            if feature_id in fixed:
                prior_feature = envelope["prior_packet"]["round5b"][feature_id]
                reviewers, evidence = _fixed_reviewer_evidence(
                    {"feature_id": feature_id, "final_verdict": fixed[feature_id]},
                    prior_feature,
                )
                feature_details[feature_id] = {
                    "source": "fixed_round5b_effective",
                    "round6_reviewed": False,
                    "verdict": fixed[feature_id],
                    "round5b_raw_consensus_verdict": prior_feature["raw_consensus_verdict"],
                    "round5b_effective_consensus_verdict": prior_feature["effective_consensus_verdict"],
                    "reviewers": reviewers,
                    "supported_evidence": evidence,
                    "prior_round5_reviewers": copy.deepcopy(
                        envelope["prior_packet"]["round5"][feature_id]["reviewers"]
                    ),
                }
                continue
            verdicts = [
                source_cells[source_id][feature_id][slot]["verdict"]
                for slot in REVIEWER_SLOTS
            ]
            pattern = "".join("S" if item == "supported" else "N" for item in verdicts)
            patterns[pattern] += 1
            invalid_items = [
                (slot, source_cells[source_id][feature_id][slot])
                for slot in REVIEWER_SLOTS
                if not source_cells[source_id][feature_id][slot]["valid"]
            ]
            for slot, item in invalid_items:
                invalid_assessments.append(
                    {
                        "source_id": source_id,
                        "feature_id": feature_id,
                        "reviewer_slot": slot,
                        "reason": item["invalid_reason"],
                        "raw_verdict": item["verdict"],
                        "raw_pattern": pattern,
                    }
                )
            final_verdict = (
                verdicts[0]
                if not invalid_items and len(set(verdicts)) == 1
                else "ambiguous"
            )
            merged[feature_id] = final_verdict
            feature_details[feature_id] = {
                "source": "round6_open_cell",
                "round6_reviewed": True,
                "verdict": final_verdict,
                "review_pattern": pattern,
                "invalid_assessments": [
                    {"reviewer_slot": slot, "reason": item["invalid_reason"]}
                    for slot, item in invalid_items
                ],
                "reviewers": {
                    slot: copy.deepcopy(source_cells[source_id][feature_id][slot])
                    for slot in REVIEWER_SLOTS
                },
                "supported_evidence": (
                    {
                        slot: copy.deepcopy(
                            source_cells[source_id][feature_id][slot]["evidence"]
                        )
                        for slot in REVIEWER_SLOTS
                    }
                    if final_verdict == "supported"
                    else {}
                ),
            }
        supported = [fid for fid, value in merged.items() if value == "supported"]
        not_supported = [fid for fid, value in merged.items() if value == "not_supported"]
        ambiguous = [fid for fid, value in merged.items() if value == "ambiguous"]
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
            reason = "split_or_ambiguous_cell"
        sources.append(
            {
                "source_id": source_id,
                "target_role": envelope["package"]["target_role"],
                "selection_class": envelope["prior_packet"]["selection"]["source_class"],
                "fixed_feature_verdicts": fixed,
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
    _require(sum(totals.values()) == EXPECTED_OPEN_CELL_COUNT * len(REVIEWER_SLOTS), "Round6 decision count mismatch")
    _require(
        patterns.get("SSS", 0) == EXPECTED_UNANIMOUS_SUPPORTED_CELLS,
        "Round6 unanimous supported cell count mismatch",
    )
    _require(
        patterns.get("NNN", 0) == EXPECTED_UNANIMOUS_NOT_SUPPORTED_CELLS,
        "Round6 unanimous not-supported cell count mismatch",
    )
    _require(
        patterns.get("SSS", 0) + patterns.get("NNN", 0) == EXPECTED_CLOSED_CELL_COUNT,
        "Round6 closed cell count mismatch",
    )
    _require(
        EXPECTED_OPEN_CELL_COUNT
        - patterns.get("SSS", 0)
        - patterns.get("NNN", 0)
        == EXPECTED_UNRESOLVED_CELL_COUNT,
        "Round6 unresolved cell count mismatch",
    )
    _require(
        len(invalid_assessments) == EXPECTED_INVALID_ASSESSMENT_COUNT,
        "Round6 invalid assessment count mismatch",
    )
    counts = Counter(row["proposed_disposition"] for row in sources)
    _require(
        counts
        == {
            "candidate": EXPECTED_CANDIDATE_SOURCE_COUNT,
            "not_feature_with_reason": EXPECTED_NOT_FEATURE_SOURCE_COUNT,
            "hold": EXPECTED_HOLD_SOURCE_COUNT,
        },
        "Round6 source proposal counts mismatch",
    )
    return {
        "status": "validated",
        "source_count": len(sources),
        "open_cell_count": sum(len(row["open_feature_ids"]) for row in sources),
        "fixed_cell_count": sum(len(row["fixed_feature_verdicts"]) for row in sources),
        "decision_count": sum(totals.values()),
        "decision_counts": dict(sorted(totals.items())),
        "valid_decision_counts": dict(sorted(valid_totals.items())),
        "review_pattern_counts": dict(sorted(patterns.items())),
        "invalid_assessments": invalid_assessments,
        "source_proposal_counts": {
            "candidate": counts.get("candidate", 0),
            "not_feature_with_reason": counts.get("not_feature_with_reason", 0),
            "hold": counts.get("hold", 0),
        },
        "sources": sources,
    }


def _build_round6_feature_matrix(
    report: dict[str, Any],
    envelopes: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for source in report["sources"]:
        source_id = source["source_id"]
        envelope = envelopes[source_id]
        features: list[dict[str, Any]] = []
        counts = Counter()
        for feature_id in envelope["prior_packet"]["round5"]:
            detail = source["feature_details"][feature_id]
            verdict = detail["verdict"]
            counts[verdict] += 1
            feature = {
                "feature_id": feature_id,
                "source": detail["source"],
                "round6_reviewed": detail["round6_reviewed"],
                "round5_raw_consensus_verdict": envelope["prior_packet"]["round5"][feature_id]["raw_consensus_verdict"],
                "round5_effective_consensus_verdict": envelope["prior_packet"]["round5"][feature_id]["effective_consensus_verdict"],
                "round5b_raw_consensus_verdict": (
                    detail.get("round5b_raw_consensus_verdict")
                    if not detail["round6_reviewed"]
                    else None
                ),
                "round5b_effective_consensus_verdict": (
                    detail.get("round5b_effective_consensus_verdict")
                    if not detail["round6_reviewed"]
                    else envelope["prior_packet"]["round5b"][feature_id]["effective_consensus_verdict"]
                ),
                "final_verdict": verdict,
                "closed": verdict in VERDICTS,
                "review_pattern": detail.get("review_pattern"),
                "invalid_assessments": copy.deepcopy(
                    detail.get("invalid_assessments", [])
                ),
                "reviewers": copy.deepcopy(detail["reviewers"]),
                "supported_evidence": copy.deepcopy(detail["supported_evidence"]),
            }
            if "prior_round5_reviewers" in detail:
                feature["prior_round5_reviewers"] = copy.deepcopy(
                    detail["prior_round5_reviewers"]
                )
            features.append(feature)
        row: dict[str, Any] = {
            "schema": "pol2-round6-feature-matrix-row-v1",
            "source_id": source_id,
            "target_role": source["target_role"],
            "selection_class": source["selection_class"],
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


def _build_round6_source_proposals(
    report: dict[str, Any],
    matrix: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    source_by = {row["source_id"]: row for row in report["sources"]}
    proposals: list[dict[str, Any]] = []
    for matrix_row in matrix:
        source = source_by[matrix_row["source_id"]]
        supported_evidence = {
            feature["feature_id"]: copy.deepcopy(feature["supported_evidence"])
            for feature in matrix_row["features"]
            if feature["final_verdict"] == "supported"
        }
        feature_reasons: dict[str, Any] = {}
        for feature in matrix_row["features"]:
            if feature["final_verdict"] != "not_supported":
                continue
            reviewer_reasons = {
                slot: {
                    "rationale": item.get("decision", {}).get("rationale", ""),
                    "missing_required_facts": copy.deepcopy(
                        item.get("decision", {}).get("missing_required_facts", [])
                    ),
                }
                for slot, item in feature["reviewers"].items()
            }
            if not reviewer_reasons:
                reviewer_reasons = {
                    slot: {
                        "rationale": item.get("rationale", ""),
                        "missing_required_facts": copy.deepcopy(
                            item.get("missing_required_facts", [])
                        ),
                    }
                    for slot, item in feature.get("prior_round5_reviewers", {}).items()
                }
            feature_reasons[feature["feature_id"]] = {
                "source": feature["source"],
                "reviewers": reviewer_reasons,
            }
        row = {
            "schema": "pol2-round6-source-proposal-v1",
            "source_id": matrix_row["source_id"],
            "target_role": matrix_row["target_role"],
            "selection_class": matrix_row["selection_class"],
            "proposal": source["proposal"],
            "proposed_disposition": source["proposed_disposition"],
            "eligible": source["proposal"] == "eligible_for_separate_finalization",
            "reason": source["reason"],
            "feature_verdicts": copy.deepcopy(source["feature_verdicts"]),
            "supported_feature_ids": copy.deepcopy(source["supported_feature_ids"]),
            "not_supported_feature_ids": copy.deepcopy(source["not_supported_feature_ids"]),
            "ambiguous_feature_ids": copy.deepcopy(source["ambiguous_feature_ids"]),
            "supported_evidence": supported_evidence,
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


def _aggregation_input_hashes(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
) -> dict[str, Any]:
    manifest = read_json(output_dir / "manifest.json")
    values = copy.deepcopy(manifest["source_bindings"])
    values["round6_context_manifest"] = {
        "path": _relative(output_dir / "manifest.json", output_dir),
        "sha256": sha256_file(output_dir / "manifest.json"),
        "manifest_sha256": manifest["manifest_sha256"],
    }
    for name in (
        "context_packages.jsonl",
        "inputs_agent_a.jsonl",
        "inputs_agent_b.jsonl",
        "inputs_agent_c.jsonl",
        "review_contract.json",
        "review_output.schema.json",
        "review_prompt.md",
    ):
        values[f"round6_{name.replace('.', '_')}"] = {
            "path": name,
            "sha256": sha256_file(output_dir / name),
        }
    values["round6_reviews"] = {
        slot: {
            "path": _relative(reviews_dir / f"reviews_agent_{slot}.jsonl", output_dir),
            "sha256": FROZEN_REVIEW_HASHES[slot],
            "count": EXPECTED_SOURCE_COUNT,
            "decision_hash_scope": DECISION_HASH_SCOPES[slot],
        }
        for slot in REVIEWER_SLOTS
    }
    normalization_ledger = root / DEFAULT_REVIEW_NORMALIZATION_LEDGER
    values["round6_review_normalization"] = {
        "path": DEFAULT_REVIEW_NORMALIZATION_LEDGER.as_posix(),
        "sha256": sha256_file(normalization_ledger),
        "ledger_sha256": read_json(normalization_ledger)["ledger_sha256"],
        "count": EXPECTED_SOURCE_COUNT,
    }
    return values


def _verify_aggregation_output_hash(name: str, content: bytes) -> None:
    expected = FROZEN_AGGREGATION_OUTPUT_HASHES[name]
    if expected == "__PENDING__":
        return
    actual = sha256_bytes(content)
    _require(
        actual == expected,
        f"frozen Round6 output hash mismatch: {name} expected={expected} actual={actual}",
    )


def aggregate_round6_reviews(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    report = _validate_round6_reviews_core(root, output_dir, reviews_dir)
    inputs = {
        row["package"]["source_id"]: row
        for row in read_jsonl(output_dir / "inputs_agent_a.jsonl")
    }
    matrix = _build_round6_feature_matrix(report, inputs)
    proposals = _build_round6_source_proposals(report, matrix)
    matrix_bytes = jsonl_bytes(matrix)
    proposal_bytes = jsonl_bytes(proposals)
    proposal_counts = Counter(row["proposed_disposition"] for row in proposals)
    decision_counts = report["decision_counts"]
    validation: dict[str, Any] = {
        "schema": "pol2-round6-review-validation-v1",
        "version": ROUND6_VERSION,
        "status": "validated",
        "input_hashes": _aggregation_input_hashes(root, output_dir, reviews_dir),
        "decision_hash_scopes": copy.deepcopy(DECISION_HASH_SCOPES),
        "source_count": report["source_count"],
        "open_cell_count": report["open_cell_count"],
        "fixed_cell_count": report["fixed_cell_count"],
        "reviewer_rows_per_slot": report["source_count"],
        "reviewer_row_count": report["source_count"] * len(REVIEWER_SLOTS),
        "cell_decision_count": report["decision_count"],
        "decision_counts": copy.deepcopy(decision_counts),
        "valid_decision_counts": copy.deepcopy(report["valid_decision_counts"]),
        "review_pattern_counts": copy.deepcopy(report["review_pattern_counts"]),
        "invalid_assessment_count": len(report["invalid_assessments"]),
        "invalid_assessments": copy.deepcopy(report["invalid_assessments"]),
        "feature_consensus_counts": {
            "supported": report["review_pattern_counts"].get("SSS", 0),
            "not_supported": report["review_pattern_counts"].get("NNN", 0),
            "ambiguous": EXPECTED_OPEN_CELL_COUNT
            - report["review_pattern_counts"].get("SSS", 0)
            - report["review_pattern_counts"].get("NNN", 0),
        },
        "source_proposal_counts": {
            "candidate": proposal_counts.get("candidate", 0),
            "not_feature_with_reason": proposal_counts.get("not_feature_with_reason", 0),
            "hold": proposal_counts.get("hold", 0),
        },
        "output_hashes": {
            "feature_matrix": {
                "path": "round6_feature_matrix.jsonl",
                "count": len(matrix),
                "sha256": sha256_bytes(matrix_bytes),
            },
            "source_proposals": {
                "path": "round6_source_proposals.jsonl",
                "count": len(proposals),
                "sha256": sha256_bytes(proposal_bytes),
            },
        },
    }
    validation["ledger_sha256"] = sha_without(validation, "ledger_sha256")
    files = {
        "round6_feature_matrix.jsonl": matrix_bytes,
        "round6_source_proposals.jsonl": proposal_bytes,
        "round6_review_validation.json": json_bytes(validation),
    }
    for name, content in files.items():
        _verify_aggregation_output_hash(name, content)
    return {
        "feature_matrix": matrix,
        "source_proposals": proposals,
        "validation": validation,
        "files": files,
    }


def validate_round6_reviews(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    return aggregate_round6_reviews(root, output_dir, reviews_dir)["validation"]


def write_round6_aggregation_artifacts(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    bundle = aggregate_round6_reviews(root, output_dir, reviews_dir)
    for name, content in bundle["files"].items():
        _verify_aggregation_output_hash(name, content)
    for name, content in bundle["files"].items():
        _write_atomic(output_dir / name, content)
    validate_round6_aggregation_artifacts(root, output_dir, reviews_dir)
    validation = bundle["validation"]
    return {
        "status": "written",
        "source_count": validation["source_count"],
        "open_cell_count": validation["open_cell_count"],
        "fixed_cell_count": validation["fixed_cell_count"],
        "cell_decision_count": validation["cell_decision_count"],
        "review_pattern_counts": validation["review_pattern_counts"],
        "source_proposal_counts": validation["source_proposal_counts"],
        "ledger_sha256": validation["ledger_sha256"],
        "feature_matrix_sha256": validation["output_hashes"]["feature_matrix"]["sha256"],
        "source_proposals_sha256": validation["output_hashes"]["source_proposals"]["sha256"],
    }


def validate_round6_aggregation_artifacts(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    bundle = aggregate_round6_reviews(root, output_dir, reviews_dir)
    for name, expected in FROZEN_AGGREGATION_OUTPUT_HASHES.items():
        _require(expected != "__PENDING__", f"Round6 output pin is not configured: {name}")
        path = output_dir / name
        _require(path.is_file(), f"missing Round6 aggregation artifact: {name}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            f"frozen Round6 output hash mismatch: {name} expected={expected} actual={actual}",
        )
        _require(
            path.read_bytes() == bundle["files"][name],
            f"Round6 aggregation artifact failed deterministic validation: {name}",
        )
    validation = read_json(output_dir / "round6_review_validation.json")
    _require(
        validation["ledger_sha256"] == sha_without(validation, "ledger_sha256"),
        "Round6 aggregation ledger hash mismatch",
    )
    return {
        "status": "validated",
        "source_count": validation["source_count"],
        "open_cell_count": validation["open_cell_count"],
        "fixed_cell_count": validation["fixed_cell_count"],
        "cell_decision_count": validation["cell_decision_count"],
        "review_pattern_counts": validation["review_pattern_counts"],
        "source_proposal_counts": validation["source_proposal_counts"],
        "ledger_sha256": validation["ledger_sha256"],
    }
