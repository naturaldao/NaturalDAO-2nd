"""Deterministic Round 5 feature-closure review packaging.

Round 5 keeps the 139 unresolved Round 4 records and asks for one verdict per
frozen feature. It does not reuse prior review dispositions and never mutates
the sealed Round 4 artifacts.
"""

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
    parse_span,
    read_json,
    read_jsonl,
    sha256_bytes,
    sha256_file,
    sha256_text,
    sha_without,
)


ROUND5_VERSION = "pol2-round5-feature-closure-v1"
CONTRACT_ID = "pol2-round5-feature-closure-review-v1"
SELECTION_POLICY = "round4-hold-139-feature-closure-v1"

EXPECTED_SELECTED_COUNT = 139
EXPECTED_ROUND4_PACKAGE_COUNT = 157
EXPECTED_FEATURE_COUNT = 7

ROUND4_ADJUDICATION_SHA256 = (
    "3a234f85e92ab8eb722cabfefeca2cbc1ec1fabd00996a74096ed2f3475ab82d"
)
ROUND4_CONTEXT_MANIFEST_FILE_SHA256 = (
    "f2fdbd6bb85e48e71e17af492159fd32c9342159cea2069ae76e9ca02f97007e"
)
ROUND4_CONTEXT_MANIFEST_INTERNAL_SHA256 = (
    "d559ae6136ee3e1e034303fa613ecce8772aadba6c71ea8339e4236dcfc547a0"
)
ROUND4_CONTEXT_PACKAGES_SHA256 = (
    "6b980d05fc8dc49a13125c138b928e27edb3453a8f601df4d2eff3dcbc56a4c9"
)
FEATURE_DEFINITIONS_SHA256 = (
    "0080309e2220c07e3d31a69f182757a4954b115ce2c116fe158acaef367f89b9"
)
ROUND5_CONTEXT_MANIFEST_FILE_SHA256 = (
    "1753423d576936aaedc15cc3e71c9b91cb350b94536693834ca69eb1ae356cc4"
)
ROUND5_CONTEXT_MANIFEST_INTERNAL_SHA256 = (
    "ba674e0676a91b0f919d14bc31a8db05057434ef40d51d13df111e8996318df1"
)
ROUND5_CONTEXT_PACKAGES_SHA256 = (
    "a0eb39f4b4fa3c3497a6ebbdab812ca1733b83d224b95065e984106d8b74f474"
)
ROUND5_INPUT_HASHES = {
    "a": "8d27d2eea48142fb1f92210d7ec39712a08b3dd2c5b53de0d04090af35bfb763",
    "b": "a078a79c561ff2a4e4957ff933d7af54cc326f9b70fcb9c10df45561cf65d208",
    "c": "1adcc11d24b640e500f47afaf5357706eaf6089dc067fd3a5cc5151d0de647b8",
}
ROUND5_REVIEW_HASHES = {
    "a": "db7b4d644849f3eec49b7dc66890581932f8bebed6e3e875a1ebb7f3ed554ee4",
    "b": "d663b107088ba8dff775d4c4039a0202054b67603b20aee97a2b7dd5c361c867",
    "c": "347af0f39e0691cdedc1650110949c6c4386c2c615c424f8df53b7c6254f823b",
}
ROUND5_REVIEW_CONTRACT_SHA256 = (
    "4ea9ffe6ab66a9ba39f71b72721969e1c5248a5cdc947973008ce0c90083de66"
)
ROUND5_REVIEW_OUTPUT_SCHEMA_SHA256 = (
    "a8cd92534d97ae3fb9d81b55d340c837d281df4b6016b6ef500b3cd7d8cb7441"
)
ROUND5_REVIEW_PROMPT_SHA256 = (
    "6950c9b6e95f9c30d76938e7f92dc95a626a2263bb14db743e191949c4789732"
)
FROZEN_ROUND5_AGGREGATION_OUTPUT_HASHES = {
    "round5_feature_matrix.jsonl": "8e6aa84d72a505e93be980aa96b009cd34e71991d63a8fedcf1a13eaea0ed03d",
    "round5_source_proposals.jsonl": "0f62bc6263e23960f57e59593b341dfb9c31076f069ca89d0005aada516de830",
    "round5_review_validation.json": "fe61a0c3d9434895d853db0f62f1203a17343d8d68d35cee6195ea71b9f25a97",
}

REVIEWER_SLOTS = ("a", "b", "c")
REVIEW_PERSPECTIVES = {
    "a": {
        "id": "strict_executor",
        "summary": "严格执行者：逐特征核对 target 内的主体、行为和可核对事实，宁可 ambiguous 也不补词。",
    },
    "b": {
        "id": "counterexample_auditor",
        "summary": "反例/过度标签审计：主动寻找反证、否定、单向传播和名词枚举，阻止过度标签。",
    },
    "c": {
        "id": "context_exception_auditor",
        "summary": "上下文/例外边界审计：只在目标不能独立解释时使用最小上下文，并显式处理保护性例外。",
    },
}

VERDICTS = {"supported", "not_supported", "ambiguous"}
TARGET_BINDINGS = {"direct", "context_resolved", "navigation_only", "unresolved"}
TIERS = {"local", "section"}
EVIDENCE_SCOPES = {"target", "adjacent", "section"}
DEPENDENCY_KINDS = {
    "direct",
    "antecedent",
    "continuation",
    "cross_reference",
    "list_parent",
    "scope_exception",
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
    "feature_assessments",
    "not_feature_reason",
    "decision_sha256",
}
ASSESSMENT_FIELDS = {
    "feature_id",
    "verdict",
    "evidence",
    "required_facts",
    "exception_scope",
    "rationale",
}
EVIDENCE_FIELDS = {
    "excerpt",
    "span",
    "sha256",
    "scope",
    "target_bridge",
}
TARGET_BRIDGE_FIELDS = {
    "dependency_kind",
    "target_span",
    "target_sha256",
    "bridge_excerpt",
    "bridge_span",
    "bridge_sha256",
}

FORBIDDEN_INPUT_KEYS = {
    "status",
    "final_status",
    "disposition",
    "final_disposition",
    "candidate_feature_ids",
    "proposed_feature_ids",
    "review_decision_sha256",
    "reviewer_target_bindings",
    "reviewer_tiers",
    "round3_evidence",
    "round4_evidence",
    "adjudication_sha256",
    "rationale",
}

DEFAULT_ROUND4_ADJUDICATION = Path("data/theory/extraction/adjudication_round4.jsonl")
DEFAULT_ROUND4_CONTEXT = Path("artifacts/theory/round4_context")
DEFAULT_OUTPUT = Path("artifacts/theory/round5_context")


@dataclass(frozen=True)
class Round5ContextBundle:
    packages: list[dict[str, Any]]
    inputs: dict[str, list[dict[str, Any]]]
    features: list[dict[str, Any]]
    contract: dict[str, Any]
    schema: dict[str, Any]
    prompt: str
    manifest: dict[str, Any]
    files: dict[str, bytes]


@dataclass(frozen=True)
class Round5AggregationBundle:
    feature_matrix: list[dict[str, Any]]
    proposals: list[dict[str, Any]]
    validation: dict[str, Any]
    files: dict[str, bytes]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise Round5Error(message)


def _require_file_hash(path: Path, expected: str, label: str) -> None:
    _require(path.is_file(), f"missing Round5 input: {label}: {path}")
    actual = sha256_file(path)
    _require(
        actual == expected,
        f"frozen Round5 input hash mismatch: {label} expected={expected} actual={actual}",
    )


class Round5Error(Round4Error):
    def __init__(self, errors: str | Iterable[str]) -> None:
        items = [errors] if isinstance(errors, str) else [str(item) for item in errors]
        self.errors = items
        super().__init__("\n".join(items))


def _read_bytes(path: Path, label: str) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise Round5Error(f"cannot read {label} {path}: {exc}") from exc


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
    if actual != fields:
        raise Round5Error(
            f"{label} fields mismatch: missing={sorted(fields - actual)} extra={sorted(actual - fields)}"
        )


def _ensure_pinned_file(path: Path, expected: str, label: str) -> None:
    _require(path.is_file(), f"missing pinned {label}: {path}")
    actual = sha256_file(path)
    _require(
        actual == expected,
        f"pinned {label} hash mismatch: path={path} expected={expected} actual={actual}",
    )


def _validate_feature_records(value: Any) -> list[dict[str, Any]]:
    _require(isinstance(value, list), "feature definitions must be an array")
    _require(len(value) == EXPECTED_FEATURE_COUNT, "feature definitions must contain seven records")
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, row in enumerate(value):
        _require(isinstance(row, dict), f"feature definition {index} must be an object")
        feature_id = row.get("feature_id")
        _require(isinstance(feature_id, str) and bool(feature_id), f"feature definition {index} has no ID")
        _require(feature_id not in seen, f"duplicate feature definition: {feature_id}")
        required = row.get("required_facts")
        exceptions = row.get("exceptions")
        _require(
            isinstance(required, list)
            and required
            and all(isinstance(item, str) and item for item in required),
            f"feature required_facts invalid: {feature_id}",
        )
        _require(
            isinstance(exceptions, list)
            and all(isinstance(item, str) and item for item in exceptions),
            f"feature exceptions invalid: {feature_id}",
        )
        rows.append(copy.deepcopy(row))
        seen.add(feature_id)
    return rows


def _validate_package_units(package: dict[str, Any], source_text: str) -> None:
    source_id = package["source_id"]
    _require(package["target"]["source_id"] == source_id, f"target source mismatch: {source_id}")
    for key in ("target", "previous_unit", "next_unit"):
        unit = package.get(key)
        if unit is None:
            continue
        start, end, _ = parse_span(unit["span"], with_hash=False)
        _require(0 <= start < end <= len(source_text), f"{key} span invalid: {source_id}")
        excerpt = source_text[start:end]
        _require(excerpt == unit["text"], f"{key} excerpt drift: {source_id}")
        _require(unit["sha256"] == sha256_text(excerpt), f"{key} excerpt hash mismatch: {source_id}")
    for tier, view in package["views"].items():
        start, end, _ = parse_span(view["span"], with_hash=False)
        _require(0 <= start < end <= len(source_text), f"{tier} view span invalid: {source_id}")
        excerpt = source_text[start:end]
        _require(excerpt == view["text"], f"{tier} view drift: {source_id}")
        _require(view["sha256"] == sha256_text(excerpt), f"{tier} view hash mismatch: {source_id}")


def _load_inputs(
    root: Path,
    round4_adjudication_path: Path,
    round4_context_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    _ensure_pinned_file(
        round4_adjudication_path,
        ROUND4_ADJUDICATION_SHA256,
        "Round4 adjudication",
    )
    manifest_path = round4_context_dir / "manifest.json"
    packages_path = round4_context_dir / "context_packages.jsonl"
    definitions_path = round4_context_dir / "feature_definitions.json"
    _ensure_pinned_file(
        manifest_path, ROUND4_CONTEXT_MANIFEST_FILE_SHA256, "Round4 context manifest"
    )
    _ensure_pinned_file(
        packages_path, ROUND4_CONTEXT_PACKAGES_SHA256, "Round4 context packages"
    )
    _ensure_pinned_file(
        definitions_path, FEATURE_DEFINITIONS_SHA256, "feature definitions"
    )

    manifest = read_json(manifest_path)
    _require(
        manifest.get("manifest_sha256") == ROUND4_CONTEXT_MANIFEST_INTERNAL_SHA256,
        "Round4 context manifest internal hash mismatch",
    )
    features = _validate_feature_records(
        json.loads(_read_bytes(definitions_path, "feature definitions").decode("utf-8"))
    )
    adjudication = read_jsonl(round4_adjudication_path)
    _require(len(adjudication) == 428, "Round4 adjudication must contain 428 records")
    hold_rows = [row for row in adjudication if row.get("status") == "hold"]
    _require(len(hold_rows) == EXPECTED_SELECTED_COUNT, "Round4 hold count must be 139")
    selected_ids = [row.get("source_id") for row in hold_rows]
    _require(
        all(isinstance(source_id, str) and source_id for source_id in selected_ids),
        "Round4 hold record has no source_id",
    )
    _require(len(set(selected_ids)) == EXPECTED_SELECTED_COUNT, "Round4 hold source IDs are not unique")

    packages = read_jsonl(packages_path)
    _require(len(packages) == EXPECTED_ROUND4_PACKAGE_COUNT, "Round4 package count must be 157")
    package_by_id = {package.get("source_id"): package for package in packages}
    _require(len(package_by_id) == EXPECTED_ROUND4_PACKAGE_COUNT, "Round4 packages contain duplicate IDs")
    selected_packages = [package_by_id[source_id] for source_id in selected_ids]

    source_cache: dict[str, str] = {}
    for package in selected_packages:
        _require(
            package.get("package_sha256") == sha_without(package, "package_sha256"),
            f"Round4 package hash mismatch: {package['source_id']}",
        )
        source_file = package["source_file"]
        if source_file not in source_cache:
            source_cache[source_file] = _read_bytes(
                root / "data/theory/PoL" / source_file, "Round4 source file"
            ).decode("utf-8")
        _require(
            package["source_file_sha256"] == sha256_text(source_cache[source_file]),
            f"Round4 source file hash mismatch: {package['source_id']}",
        )
        _validate_package_units(package, source_cache[source_file])
    return selected_packages, features


def _prompt_text() -> str:
    return """# Round 5 逐特征闭合审查

你只审查 package target 及经过明确 bridge 的最小上下文。七个 frozen feature 必须逐项给出 `supported`、`not_supported` 或 `ambiguous`。不要输出 candidate 集合，不要引用或猜测 Round3/Round4 的 disposition、candidate 标签或旧 reviewer 结论。

## 共同规则

- target 是唯一主审查单元。title 和 lead_in 不得通过 section 继承 supported。
- 使用 target 时，evidence 必须逐字匹配绝对 span 和 SHA-256，并在 target_bridge 指向 target。
- 使用 adjacent 或 section 时，必须给出 dependency_kind 和完整 target_bridge；section-only evidence 强制 target_binding=context_resolved、tier_used=section。
- supported 至少需要一条与 feature 直接相关的证据。not_supported 或 ambiguous 可以不引用 evidence，但必须写 rationale。
- required_facts 必须原样复制冻结 feature 定义。exception_scope 写明保护性例外、否定或监测作用域；不适用时填 null。
- not_feature_reason 只在整条 target 没有任何 supported feature 时说明理由，否则填 null。

## Slot A：严格执行者

逐项检查 actor、target、claim、beneficiary、choice impact 等 required facts。只要证据不能直接闭合成 predicate，就填 ambiguous 或 not_supported；不要用章节标题补足。

## Slot B：反例/过度标签审计

先主动寻找反证、否定、保护性例外、单向传播、资源锁定、公共性不等于互惠、名词枚举不等于关系等风险，再判断是否 supported。对模板化 rationale 和整段复制保持警惕。

## Slot C：上下文/例外边界审计

只有当 target 自身存在代词、列表容器、前件/后件或明确例外依赖时才使用最小上下文。任何 section-only 支撑都必须证明它如何回指 target；标题、导语和相邻主题不能扩大作用域。

## 输出

严格按 `review_output.schema.json` 返回：七个 feature_assessments、每条 assessment 的 verdict/evidence/required_facts/exception_scope/rationale，以及 decision_sha256。
"""


def _review_contract(features: list[dict[str, Any]]) -> dict[str, Any]:
    feature_ids = [row["feature_id"] for row in features]
    return {
        "schema": "pol2-round5-review-contract-v1",
        "contract_id": CONTRACT_ID,
        "version": ROUND5_VERSION,
        "round": 5,
        "selection_policy": SELECTION_POLICY,
        "expected_source_count": EXPECTED_SELECTED_COUNT,
        "reviewer_slots": list(REVIEWER_SLOTS),
        "reviewer_perspectives": copy.deepcopy(REVIEW_PERSPECTIVES),
        "feature_ids": feature_ids,
        "feature_definitions": copy.deepcopy(features),
        "allowed_verdicts": sorted(VERDICTS),
        "allowed_target_bindings": sorted(TARGET_BINDINGS),
        "allowed_tiers": sorted(TIERS),
        "allowed_evidence_scopes": sorted(EVIDENCE_SCOPES),
        "allowed_dependency_kinds": sorted(DEPENDENCY_KINDS),
        "required_review_fields": sorted(REVIEW_FIELDS),
        "required_feature_assessment_fields": sorted(ASSESSMENT_FIELDS),
        "required_evidence_fields": sorted(EVIDENCE_FIELDS),
        "required_target_bridge_fields": sorted(TARGET_BRIDGE_FIELDS),
        "target_scope_rules": {
            "title": "supported_forbidden_without_target_level_predicate",
            "lead_in": "supported_forbidden_without_target_level_predicate",
            "section_only": "context_resolution_and_target_bridge_required",
            "quoted_example": "author_endorsement_required",
        },
        "aggregation": {
            "verdict_scope": "one_of_seven_features",
            "supported_requires": "3_of_3_supported",
            "ambiguous_or_split_remains_open": True,
            "proposal_only": True,
            "final_adjudication_write_allowed": False,
        },
    }


def _target_bridge_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(TARGET_BRIDGE_FIELDS),
        "properties": {
            "dependency_kind": {"enum": sorted(DEPENDENCY_KINDS)},
            "target_span": {"type": "string"},
            "target_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "bridge_excerpt": {"type": ["string", "null"]},
            "bridge_span": {"type": ["string", "null"]},
            "bridge_sha256": {"type": ["string", "null"]},
        },
    }


def _review_schema(contract: dict[str, Any]) -> dict[str, Any]:
    feature_items = {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(ASSESSMENT_FIELDS),
        "properties": {
            "feature_id": {"enum": contract["feature_ids"]},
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
                        "scope": {"enum": sorted(EVIDENCE_SCOPES)},
                        "target_bridge": _target_bridge_schema(),
                    },
                },
            },
            "required_facts": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
            },
            "exception_scope": {"type": ["string", "null"]},
            "rationale": {"type": "string", "minLength": 1, "maxLength": 1000},
        },
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "pol2-round5-review-output-v1",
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
            "feature_assessments": {
                "type": "array",
                "minItems": EXPECTED_FEATURE_COUNT,
                "maxItems": EXPECTED_FEATURE_COUNT,
                "items": feature_items,
            },
            "not_feature_reason": {"type": ["string", "null"]},
            "decision_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        },
    }


def _manifest_payload(
    root: Path,
    round4_adjudication_path: Path,
    round4_context_dir: Path,
    packages: list[dict[str, Any]],
    contract_bytes: bytes,
    schema_bytes: bytes,
    prompt_bytes: bytes,
    package_bytes: bytes,
    input_bytes: dict[str, bytes],
    feature_sha: str,
) -> dict[str, Any]:
    manifest: dict[str, Any] = {
        "schema": "pol2-round5-context-manifest-v1",
        "build_version": ROUND5_VERSION,
        "selection_policy": SELECTION_POLICY,
        "expected_selected_count": EXPECTED_SELECTED_COUNT,
        "actual_selected_count": len(packages),
        "selected_source_ids": [package["source_id"] for package in packages],
        "source_bindings": {
            "adjudication_round4": {
                "path": _relative(round4_adjudication_path, root),
                "sha256": sha256_file(round4_adjudication_path),
            },
            "round4_context_manifest": {
                "path": _relative(round4_context_dir / "manifest.json", root),
                "sha256": sha256_file(round4_context_dir / "manifest.json"),
                "manifest_sha256": ROUND4_CONTEXT_MANIFEST_INTERNAL_SHA256,
            },
            "round4_context_packages": {
                "path": _relative(round4_context_dir / "context_packages.jsonl", root),
                "sha256": sha256_file(round4_context_dir / "context_packages.jsonl"),
            },
            "feature_definitions": {
                "path": _relative(round4_context_dir / "feature_definitions.json", root),
                "sha256": feature_sha,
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
                    "perspective": REVIEW_PERSPECTIVES[slot]["id"],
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
        "policy": {
            "reviewer_count_per_source": 3,
            "feature_count_per_review": EXPECTED_FEATURE_COUNT,
            "allowed_verdicts": sorted(VERDICTS),
            "proposal_only": True,
            "final_adjudication_write_allowed": False,
            "old_review_labels_forbidden_in_inputs": True,
            "title_and_lead_section_inheritance": "forbidden",
        },
    }
    manifest["manifest_sha256"] = sha_without(manifest, "manifest_sha256")
    return manifest


def build_round5_context_artifacts(
    root: Path,
    output_dir: Path | None = None,
    *,
    round4_adjudication_path: Path | None = None,
    round4_context_dir: Path | None = None,
) -> Round5ContextBundle:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    round4_adjudication_path = (
        round4_adjudication_path or root / DEFAULT_ROUND4_ADJUDICATION
    ).resolve()
    round4_context_dir = (
        round4_context_dir or root / DEFAULT_ROUND4_CONTEXT
    ).resolve()
    _require(output_dir != root, "Round5 output directory cannot be the repository root")

    packages, features = _load_inputs(
        root, round4_adjudication_path, round4_context_dir
    )
    contract = _review_contract(features)
    schema = _review_schema(contract)
    prompt = _prompt_text()

    contract_bytes = json_bytes(contract)
    schema_bytes = json_bytes(schema)
    prompt_bytes = prompt.encode("utf-8")
    contract_sha = sha256_bytes(contract_bytes)
    feature_sha = sha256_bytes(
        _read_bytes(round4_context_dir / "feature_definitions.json", "feature definitions")
    )

    inputs: dict[str, list[dict[str, Any]]] = {}
    for slot in REVIEWER_SLOTS:
        rows: list[dict[str, Any]] = []
        for ordinal, package in enumerate(packages):
            envelope: dict[str, Any] = {
                "schema": "pol2-round5-review-input-v1",
                "review_contract_id": CONTRACT_ID,
                "review_contract_sha256": contract_sha,
                "feature_definitions_sha256": feature_sha,
                "reviewer_slot": slot,
                "review_perspective": REVIEW_PERSPECTIVES[slot]["id"],
                "ordinal": ordinal,
                "package": copy.deepcopy(package),
                "feature_definitions": copy.deepcopy(features),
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
        round4_adjudication_path,
        round4_context_dir,
        packages,
        contract_bytes,
        schema_bytes,
        prompt_bytes,
        package_bytes,
        input_bytes,
        feature_sha,
    )

    files = {
        "context_packages.jsonl": package_bytes,
        **{f"inputs_agent_{slot}.jsonl": input_bytes[slot] for slot in REVIEWER_SLOTS},
        "review_contract.json": contract_bytes,
        "review_output.schema.json": schema_bytes,
        "review_prompt.md": prompt_bytes,
        "manifest.json": json_bytes(manifest),
    }
    bundle = Round5ContextBundle(
        packages=packages,
        inputs=inputs,
        features=features,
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
    validate_round5_context_artifacts(
        root,
        output_dir,
        round4_adjudication_path=round4_adjudication_path,
        round4_context_dir=round4_context_dir,
    )
    return bundle


def _walk_keys(value: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            keys.add(key)
            keys |= _walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            keys |= _walk_keys(item)
    return keys


def _validate_input_envelopes(bundle: Round5ContextBundle) -> None:
    expected_keys = {
        "schema",
        "review_contract_id",
        "review_contract_sha256",
        "feature_definitions_sha256",
        "reviewer_slot",
        "review_perspective",
        "ordinal",
        "package",
        "feature_definitions",
        "package_sha256",
        "input_sha256",
    }
    selected_ids = [package["source_id"] for package in bundle.packages]
    for slot in REVIEWER_SLOTS:
        rows = bundle.inputs[slot]
        _require(len(rows) == EXPECTED_SELECTED_COUNT, f"reviewer input count mismatch: {slot}")
        _require([row["package"]["source_id"] for row in rows] == selected_ids, f"reviewer input order mismatch: {slot}")
        for ordinal, row in enumerate(rows):
            _exact_keys(row, expected_keys, f"input {slot}[{ordinal}]")
            _require(row["schema"] == "pol2-round5-review-input-v1", f"input schema mismatch: {slot}")
            _require(row["reviewer_slot"] == slot, f"input reviewer slot mismatch: {slot}")
            _require(row["review_perspective"] == REVIEW_PERSPECTIVES[slot]["id"], f"input perspective mismatch: {slot}")
            _require(row["ordinal"] == ordinal, f"input ordinal mismatch: {slot}")
            _require(row["package"] == bundle.packages[ordinal], f"input package mismatch: {slot}")
            _require(row["feature_definitions"] == bundle.features, f"input feature definitions mismatch: {slot}")
            _require(row["package_sha256"] == row["package"]["package_sha256"], f"input package hash mismatch: {slot}")
            _require(row["input_sha256"] == sha_without(row, "input_sha256"), f"input self-hash mismatch: {slot}")
            forbidden = _walk_keys(row) & FORBIDDEN_INPUT_KEYS
            _require(not forbidden, f"reviewer input contains old labels: {slot}: {sorted(forbidden)}")


def validate_round5_context_artifacts(
    root: Path,
    output_dir: Path | None = None,
    *,
    round4_adjudication_path: Path | None = None,
    round4_context_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    round4_adjudication_path = (
        round4_adjudication_path or root / DEFAULT_ROUND4_ADJUDICATION
    ).resolve()
    round4_context_dir = (
        round4_context_dir or root / DEFAULT_ROUND4_CONTEXT
    ).resolve()
    packages, features = _load_inputs(
        root, round4_adjudication_path, round4_context_dir
    )
    contract = _review_contract(features)
    schema = _review_schema(contract)
    expected_packages = jsonl_bytes(packages)
    expected_contract = json_bytes(contract)
    expected_schema = json_bytes(schema)
    expected_prompt = _prompt_text().encode("utf-8")
    contract_sha = sha256_bytes(expected_contract)
    feature_sha = sha256_bytes(
        _read_bytes(round4_context_dir / "feature_definitions.json", "feature definitions")
    )
    expected_inputs: dict[str, bytes] = {}
    for slot in REVIEWER_SLOTS:
        rows: list[dict[str, Any]] = []
        for ordinal, package in enumerate(packages):
            row: dict[str, Any] = {
                "schema": "pol2-round5-review-input-v1",
                "review_contract_id": CONTRACT_ID,
                "review_contract_sha256": contract_sha,
                "feature_definitions_sha256": feature_sha,
                "reviewer_slot": slot,
                "review_perspective": REVIEW_PERSPECTIVES[slot]["id"],
                "ordinal": ordinal,
                "package": package,
                "feature_definitions": features,
                "package_sha256": package["package_sha256"],
                "input_sha256": "",
            }
            row["input_sha256"] = sha_without(row, "input_sha256")
            rows.append(row)
        expected_inputs[slot] = jsonl_bytes(rows)

    manifest = read_json(output_dir / "manifest.json")
    expected_manifest = _manifest_payload(
        root,
        round4_adjudication_path,
        round4_context_dir,
        packages,
        expected_contract,
        expected_schema,
        expected_prompt,
        expected_packages,
        expected_inputs,
        feature_sha,
    )
    if manifest != expected_manifest:
        raise Round5Error("Round5 manifest does not match deterministic rebuild")
    if manifest.get("manifest_sha256") != sha_without(manifest, "manifest_sha256"):
        raise Round5Error("Round5 manifest self-hash mismatch")
    expected_files = {
        "context_packages.jsonl": expected_packages,
        **{f"inputs_agent_{slot}.jsonl": expected_inputs[slot] for slot in REVIEWER_SLOTS},
        "review_contract.json": expected_contract,
        "review_output.schema.json": expected_schema,
        "review_prompt.md": expected_prompt,
    }
    for name, content in expected_files.items():
        path = output_dir / name
        if not path.is_file():
            raise Round5Error(f"missing Round5 artifact: {name}")
        if path.read_bytes() != content:
            raise Round5Error(f"Round5 artifact failed deterministic validation: {name}")
    _validate_input_envelopes(
        Round5ContextBundle(
            packages=packages,
            inputs={
                slot: [json.loads(line) for line in expected_inputs[slot].splitlines() if line]
                for slot in REVIEWER_SLOTS
            },
            features=features,
            contract=contract,
            schema=schema,
            prompt=_prompt_text(),
            manifest=manifest,
            files=expected_files,
        )
    )
    return {
        "status": "validated",
        "output_dir": str(output_dir),
        "selected_count": len(packages),
        "feature_count": len(features),
        "reviewer_input_per_slot": EXPECTED_SELECTED_COUNT,
        "manifest_sha256": manifest["manifest_sha256"],
    }


def _parse_span(value: Any, label: str) -> tuple[int, int]:
    if not isinstance(value, str):
        raise Round5Error(f"{label} must use start:end span")
    start, end, _ = parse_span(value, with_hash=False)
    if start >= end:
        raise Round5Error(f"{label} has invalid bounds")
    return start, end


def _verify_round5_review_inputs(
    output_dir: Path,
    reviews_dir: Path,
) -> None:
    _require_file_hash(
        output_dir / "manifest.json",
        ROUND5_CONTEXT_MANIFEST_FILE_SHA256,
        "Round5 context manifest",
    )
    _require(
        read_json(output_dir / "manifest.json").get("manifest_sha256")
        == ROUND5_CONTEXT_MANIFEST_INTERNAL_SHA256,
        "frozen Round5 internal context manifest hash mismatch",
    )
    _require_file_hash(
        output_dir / "context_packages.jsonl",
        ROUND5_CONTEXT_PACKAGES_SHA256,
        "Round5 context packages",
    )
    for slot in REVIEWER_SLOTS:
        _require_file_hash(
            output_dir / f"inputs_agent_{slot}.jsonl",
            ROUND5_INPUT_HASHES[slot],
            f"Round5 reviewer input {slot}",
        )
        _require_file_hash(
            reviews_dir / f"reviews_agent_{slot}.jsonl",
            ROUND5_REVIEW_HASHES[slot],
            f"Round5 review {slot}",
        )
    _require_file_hash(
        output_dir / "review_contract.json",
        ROUND5_REVIEW_CONTRACT_SHA256,
        "Round5 review contract",
    )
    _require_file_hash(
        output_dir / "review_output.schema.json",
        ROUND5_REVIEW_OUTPUT_SCHEMA_SHA256,
        "Round5 review output schema",
    )
    _require_file_hash(
        output_dir / "review_prompt.md",
        ROUND5_REVIEW_PROMPT_SHA256,
        "Round5 review prompt",
    )


def _validate_quote(
    source: str,
    span: Any,
    excerpt: Any,
    digest: Any,
    label: str,
) -> tuple[int, int]:
    if not isinstance(excerpt, str) or not excerpt:
        raise Round5Error(f"{label} excerpt is empty")
    if digest != sha256_text(excerpt):
        raise Round5Error(f"{label} excerpt hash mismatch")
    start, end = _parse_span(span, label)
    if end > len(source) or source[start:end] != excerpt:
        raise Round5Error(f"{label} excerpt is not bound to its absolute span")
    return start, end


def _within(bounds: tuple[int, int], inner: tuple[int, int]) -> bool:
    return inner[0] >= bounds[0] and inner[1] <= bounds[1]


def _validate_evidence(
    evidence: dict[str, Any],
    *,
    package: dict[str, Any],
    source_text: str,
    tier: str,
    label: str,
) -> str:
    _exact_keys(evidence, EVIDENCE_FIELDS, label)
    start, end = _validate_quote(
        source_text, evidence["span"], evidence["excerpt"], evidence["sha256"], label
    )
    scope = evidence["scope"]
    _require(scope in EVIDENCE_SCOPES, f"{label} has invalid scope")
    view = package["views"][tier]
    view_bounds = (view["start"], view["end"])
    _require(_within(view_bounds, (start, end)), f"{label} lies outside tier {tier}")
    the_target = package["target"]
    target_bounds = (the_target["start"], the_target["end"])
    if scope == "target":
        _require(_within(target_bounds, (start, end)), f"{label} target scope mismatch")
    elif scope == "adjacent":
        neighbors = [
            (unit["start"], unit["end"])
            for unit in (package.get("previous_unit"), package.get("next_unit"))
            if unit is not None
        ]
        _require(any(_within(bounds, (start, end)) for bounds in neighbors), f"{label} adjacent scope mismatch")
    else:
        _require(tier == "section", f"{label} section evidence requires tier_used=section")

    bridge = evidence["target_bridge"]
    _exact_keys(bridge, TARGET_BRIDGE_FIELDS, f"{label} target_bridge")
    _require(bridge["dependency_kind"] in DEPENDENCY_KINDS, f"{label} bridge dependency invalid")
    _require(bridge["target_span"] == the_target["span"], f"{label} bridge target span mismatch")
    _require(bridge["target_sha256"] == the_target["sha256"], f"{label} bridge target hash mismatch")
    if scope == "target":
        _require(bridge["dependency_kind"] == "direct", f"{label} target evidence must use direct bridge")
        _require(
            bridge["bridge_excerpt"] is None
            and bridge["bridge_span"] is None
            and bridge["bridge_sha256"] is None,
            f"{label} direct bridge must not carry a context quote",
        )
    else:
        _require(
            bridge["dependency_kind"] in package["dependency_flags"],
            f"{label} bridge dependency is not declared by package",
        )
        bridge_bounds = _validate_quote(
            source_text,
            bridge["bridge_span"],
            bridge["bridge_excerpt"],
            bridge["bridge_sha256"],
            f"{label} bridge",
        )
        _require(
            _within(view_bounds, bridge_bounds),
            f"{label} bridge lies outside sealed {tier} view",
        )
        _require(
            bridge_bounds[1] <= target_bounds[0] or bridge_bounds[0] >= target_bounds[1],
            f"{label} bridge overlaps target",
        )
        if scope == "adjacent":
            _require(
                any(_within(bounds, bridge_bounds) for bounds in neighbors),
                f"{label} adjacent bridge does not point to a neighboring unit",
            )
    return scope


def _validate_assessment(
    assessment: dict[str, Any],
    *,
    feature: dict[str, Any],
    package: dict[str, Any],
    source_text: str,
    tier: str,
    label: str,
) -> tuple[str, set[str]]:
    _exact_keys(assessment, ASSESSMENT_FIELDS, label)
    _require(assessment["feature_id"] == feature["feature_id"], f"{label} feature order mismatch")
    verdict = assessment["verdict"]
    _require(verdict in VERDICTS, f"{label} verdict invalid")
    _require(assessment["required_facts"] == feature["required_facts"], f"{label} required_facts drift")
    exception_scope = assessment["exception_scope"]
    _require(exception_scope is None or isinstance(exception_scope, str), f"{label} exception_scope invalid")
    rationale = assessment["rationale"]
    _require(isinstance(rationale, str) and 1 <= len(rationale) <= 1000, f"{label} rationale invalid")
    evidence = assessment["evidence"]
    _require(isinstance(evidence, list), f"{label} evidence must be an array")
    if verdict == "supported":
        _require(bool(evidence), f"{label} supported verdict lacks evidence")
    scopes: set[str] = set()
    for index, item in enumerate(evidence):
        if not isinstance(item, dict):
            raise Round5Error(f"{label} evidence[{index}] must be an object")
        scopes.add(
            _validate_evidence(
                item,
                package=package,
                source_text=source_text,
                tier=tier,
                label=f"{label} evidence[{index}]",
            )
        )
    return verdict, scopes


def _cell_error_code(message: str) -> str:
    if "target evidence must use direct bridge" in message or "direct bridge must not" in message:
        return "target_evidence_bridge_not_direct"
    if "adjacent scope mismatch" in message:
        return "adjacent_scope_crosses_target_or_non_neighbor"
    if "supported verdict lacks evidence" in message:
        return "supported_without_evidence"
    if "required_facts drift" in message:
        return "required_facts_mismatch"
    if "excerpt" in message or "span" in message or " scope" in message or "bridge" in message:
        return "evidence_binding_invalid"
    return "assessment_invalid"


def _invalid_cell(
    *,
    source_id: str,
    reviewer_slot: str,
    feature_id: str,
    reason_code: str,
    reason: str,
    assessment: Any = None,
) -> dict[str, Any]:
    verdict = assessment.get("verdict") if isinstance(assessment, dict) else None
    assessment_hash = sha256_text(canonical_json(assessment)) if isinstance(assessment, dict) else None
    return {
        "source_id": source_id,
        "reviewer_slot": reviewer_slot,
        "feature_id": feature_id,
        "verdict": verdict,
        "reason_code": reason_code,
        "reason": reason,
        "assessment_sha256": assessment_hash,
    }


def _validate_review_row_header(
    review: dict[str, Any],
    *,
    source_id: str,
    slot: str,
    envelope: dict[str, Any],
    package: dict[str, Any],
    prompt_sha: str,
) -> None:
    _exact_keys(review, REVIEW_FIELDS, f"review {slot}/{source_id}")
    _require(review["source_id"] == source_id, f"review source mismatch: {source_id}")
    _require(review["reviewer_slot"] == slot, f"review slot mismatch: {slot}/{source_id}")
    _require(review["input_sha256"] == envelope["input_sha256"], f"review input hash mismatch: {source_id}")
    _require(review["package_sha256"] == package["package_sha256"], f"review package hash mismatch: {source_id}")
    _require(review["prompt_sha256"] == prompt_sha, f"review prompt hash mismatch: {source_id}")
    _require(review["decision_sha256"] == sha_without(review, "decision_sha256"), f"review decision hash mismatch: {source_id}")
    _require(isinstance(review["model_version"], str) and review["model_version"], f"review model missing: {source_id}")
    _require(isinstance(review["runtime_context_id"], str) and review["runtime_context_id"], f"review runtime missing: {source_id}")
    _require(review["target_binding"] in TARGET_BINDINGS, f"review target binding invalid: {source_id}")
    _require(review["tier_used"] in TIERS, f"review tier invalid: {source_id}")
    _require(isinstance(review["feature_assessments"], list), f"review feature_assessments invalid: {source_id}")
    reason = review["not_feature_reason"]
    _require(reason is None or isinstance(reason, str), f"review not_feature_reason invalid: {source_id}")


def _review_cells(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
) -> tuple[
    dict[str, dict[str, dict[str, dict[str, Any]]]],
    list[dict[str, Any]],
    dict[str, dict[str, Any]],
    dict[str, Any],
]:
    validate_round5_context_artifacts(root, output_dir)
    contract = read_json(output_dir / "review_contract.json")
    prompt_sha = sha256_file(output_dir / "review_prompt.md")
    packages = read_jsonl(output_dir / "context_packages.jsonl")
    package_by = {package["source_id"]: package for package in packages}
    feature_order = [row["feature_id"] for row in contract["feature_definitions"]]
    feature_by = {row["feature_id"]: row for row in contract["feature_definitions"]}
    inputs = {
        slot: {
            row["package"]["source_id"]: row
            for row in read_jsonl(output_dir / f"inputs_agent_{slot}.jsonl")
        }
        for slot in REVIEWER_SLOTS
    }
    cells: dict[str, dict[str, dict[str, dict[str, Any]]]] = {
        source_id: {
            feature_id: {} for feature_id in feature_order
        }
        for source_id in package_by
    }
    invalid_cells: list[dict[str, Any]] = []
    review_stats: dict[str, dict[str, Any]] = {}
    source_cache: dict[str, str] = {}

    for slot in REVIEWER_SLOTS:
        path = reviews_dir / f"reviews_agent_{slot}.jsonl"
        file_hash: str | None = None
        row_count = 0
        by_source: dict[str, list[dict[str, Any]]] = {}
        if path.is_file():
            file_hash = sha256_file(path)
            rows = read_jsonl(path)
            row_count = len(rows)
            for row in rows:
                source_id = row.get("source_id")
                if isinstance(source_id, str) and source_id:
                    by_source.setdefault(source_id, []).append(row)
        unknown_ids = sorted(set(by_source) - set(package_by))
        _require(
            not unknown_ids,
            f"reviewer {slot} contains unknown source_id: {unknown_ids[:5]}",
        )
        review_stats[slot] = {
            "path": _relative(path, output_dir),
            "sha256": file_hash,
            "row_count": row_count,
            "exists": path.is_file(),
            "valid_cells": 0,
            "invalid_cells": 0,
        }
        for source_id in package_by:
            package = package_by[source_id]
            rows = by_source.get(source_id, [])
            if not path.is_file():
                for feature_id in feature_order:
                    reason = "missing_review_file"
                    invalid = _invalid_cell(
                        source_id=source_id,
                        reviewer_slot=slot,
                        feature_id=feature_id,
                        reason_code=reason,
                        reason=f"reviewer file is missing: {path.name}",
                    )
                    cells[source_id][feature_id][slot] = {"valid": False, **invalid}
                    invalid_cells.append(invalid)
                continue
            if not rows:
                for feature_id in feature_order:
                    invalid = _invalid_cell(
                        source_id=source_id,
                        reviewer_slot=slot,
                        feature_id=feature_id,
                        reason_code="missing_review_row",
                        reason="reviewer row is missing",
                    )
                    cells[source_id][feature_id][slot] = {"valid": False, **invalid}
                    invalid_cells.append(invalid)
                continue
            if len(rows) > 1:
                for feature_id in feature_order:
                    invalid = _invalid_cell(
                        source_id=source_id,
                        reviewer_slot=slot,
                        feature_id=feature_id,
                        reason_code="duplicate_review_row",
                        reason="multiple reviewer rows exist for this source",
                    )
                    cells[source_id][feature_id][slot] = {"valid": False, **invalid}
                    invalid_cells.append(invalid)
                continue
            review = rows[0]
            try:
                _validate_review_row_header(
                    review,
                    source_id=source_id,
                    slot=slot,
                    envelope=inputs[slot][source_id],
                    package=package,
                    prompt_sha=prompt_sha,
                )
            except Round5Error as exc:
                detail = exc.errors[0]
                for feature_id in feature_order:
                    invalid = _invalid_cell(
                        source_id=source_id,
                        reviewer_slot=slot,
                        feature_id=feature_id,
                        reason_code="review_row_invalid",
                        reason=detail,
                    )
                    cells[source_id][feature_id][slot] = {"valid": False, **invalid}
                    invalid_cells.append(invalid)
                continue

            source_file = package["source_file"]
            if source_file not in source_cache:
                source_cache[source_file] = _read_bytes(
                    root / "data/theory/PoL" / source_file, "Round5 source file"
                ).decode("utf-8")
            source_text = source_cache[source_file]
            assessments = review["feature_assessments"]
            grouped: dict[str, list[Any]] = {feature_id: [] for feature_id in feature_order}
            unexpected = False
            for assessment in assessments:
                if not isinstance(assessment, dict) or assessment.get("feature_id") not in grouped:
                    unexpected = True
                    continue
                grouped[assessment["feature_id"]].append(assessment)
            if unexpected:
                for feature_id in feature_order:
                    invalid = _invalid_cell(
                        source_id=source_id,
                        reviewer_slot=slot,
                        feature_id=feature_id,
                        reason_code="assessment_structure_invalid",
                        reason="feature_assessments contains an unknown or non-object item",
                    )
                    cells[source_id][feature_id][slot] = {"valid": False, **invalid}
                    invalid_cells.append(invalid)
                continue

            raw_supported = any(
                isinstance(item, dict) and item.get("verdict") == "supported"
                for item in assessments
            )
            reason = review["not_feature_reason"]
            if raw_supported:
                _require(
                    reason is None,
                    f"not_feature_reason must be null when a feature is supported: {source_id}",
                )
            else:
                _require(
                    isinstance(reason, str) and bool(reason.strip()),
                    f"no-feature review lacks reason: {source_id}",
                )

            for feature_id in feature_order:
                candidates = grouped[feature_id]
                if not candidates:
                    invalid = _invalid_cell(
                        source_id=source_id,
                        reviewer_slot=slot,
                        feature_id=feature_id,
                        reason_code="missing_feature_assessment",
                        reason="the seven-feature assessment is missing this feature",
                    )
                    cells[source_id][feature_id][slot] = {"valid": False, **invalid}
                    invalid_cells.append(invalid)
                    continue
                if len(candidates) > 1:
                    invalid = _invalid_cell(
                        source_id=source_id,
                        reviewer_slot=slot,
                        feature_id=feature_id,
                        reason_code="duplicate_feature_assessment",
                        reason="multiple assessments exist for this feature",
                        assessment=candidates[0],
                    )
                    cells[source_id][feature_id][slot] = {"valid": False, **invalid}
                    invalid_cells.append(invalid)
                    continue
                assessment = candidates[0]
                try:
                    verdict, scopes = _validate_assessment(
                        assessment,
                        feature=feature_by[feature_id],
                        package=package,
                        source_text=source_text,
                        tier=review["tier_used"],
                        label=f"assessment {slot}/{source_id}/{feature_id}",
                    )
                    if verdict == "supported":
                        if review["target_binding"] not in {"direct", "context_resolved"}:
                            raise Round5Error("supported assessment row has an unusable target binding")
                        if scopes - {"target"} and review["target_binding"] != "context_resolved":
                            raise Round5Error("context evidence lacks context_resolved target binding")
                except Round5Error as exc:
                    detail = exc.errors[0]
                    invalid = _invalid_cell(
                        source_id=source_id,
                        reviewer_slot=slot,
                        feature_id=feature_id,
                        reason_code=_cell_error_code(detail),
                        reason=detail,
                        assessment=assessment,
                    )
                    cells[source_id][feature_id][slot] = {"valid": False, **invalid}
                    invalid_cells.append(invalid)
                    continue
                cells[source_id][feature_id][slot] = {
                    "valid": True,
                    "verdict": verdict,
                    "assessment_sha256": sha256_text(canonical_json(assessment)),
                    "evidence": copy.deepcopy(assessment["evidence"]),
                    "rationale": assessment["rationale"],
                    "exception_scope": assessment["exception_scope"],
                    "not_feature_reason": review["not_feature_reason"],
                }

    for feature_id in feature_order:
        for source_id in package_by:
            for slot in REVIEWER_SLOTS:
                cell = cells[source_id][feature_id][slot]
                if cell["valid"]:
                    review_stats[slot]["valid_cells"] += 1
                else:
                    review_stats[slot]["invalid_cells"] += 1
    invalid_cells.sort(
        key=lambda item: (
            list(package_by).index(item["source_id"]),
            REVIEWER_SLOTS.index(item["reviewer_slot"]),
            feature_order.index(item["feature_id"]),
        )
    )
    invalid_counts = Counter(item["reason_code"] for item in invalid_cells)
    return cells, invalid_cells, review_stats, {
        "contract": contract,
        "packages": packages,
        "feature_order": feature_order,
        "invalid_count_by_reason": dict(sorted(invalid_counts.items())),
    }


def _aggregation_input_hashes(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
    review_stats: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    manifest_path = output_dir / "manifest.json"
    manifest = read_json(manifest_path)
    return {
        "context_manifest": {
            "path": _relative(manifest_path, output_dir),
            "sha256": sha256_file(manifest_path),
            "manifest_sha256": manifest["manifest_sha256"],
        },
        "context_packages": {
            "path": "context_packages.jsonl",
            "sha256": sha256_file(output_dir / "context_packages.jsonl"),
        },
        "reviewer_inputs": {
            slot: {
                "path": f"inputs_agent_{slot}.jsonl",
                "sha256": sha256_file(output_dir / f"inputs_agent_{slot}.jsonl"),
            }
            for slot in REVIEWER_SLOTS
        },
        "review_contract": {
            "path": "review_contract.json",
            "sha256": sha256_file(output_dir / "review_contract.json"),
        },
        "review_output_schema": {
            "path": "review_output.schema.json",
            "sha256": sha256_file(output_dir / "review_output.schema.json"),
        },
        "review_prompt": {
            "path": "review_prompt.md",
            "sha256": sha256_file(output_dir / "review_prompt.md"),
        },
        "reviews": {
            slot: {
                "path": _relative(reviews_dir / f"reviews_agent_{slot}.jsonl", output_dir),
                "sha256": review_stats[slot]["sha256"],
                "row_count": review_stats[slot]["row_count"],
                "exists": review_stats[slot]["exists"],
            }
            for slot in REVIEWER_SLOTS
        },
    }


def _feature_consensus(
    cells: dict[str, dict[str, dict[str, Any]]],
    *,
    source_id: str,
    feature_id: str,
    target_role: str,
) -> dict[str, Any]:
    slot_cells = cells[source_id][feature_id]
    invalid_slots = [slot for slot in REVIEWER_SLOTS if not slot_cells[slot]["valid"]]
    reviewer_status: dict[str, Any] = {}
    for slot in REVIEWER_SLOTS:
        cell = slot_cells[slot]
        if cell["valid"]:
            reviewer_status[slot] = {
                "valid": True,
                "verdict": cell["verdict"],
                "assessment_sha256": cell["assessment_sha256"],
                "rationale": cell["rationale"],
                "exception_scope": cell["exception_scope"],
            }
        else:
            reviewer_status[slot] = {
                "valid": False,
                "verdict": cell.get("verdict"),
                "reason_code": cell["reason_code"],
                "reason": cell["reason"],
                "assessment_sha256": cell.get("assessment_sha256"),
            }

    if invalid_slots:
        verdict = "ambiguous"
        reason = "invalid review cell present"
    else:
        valid_verdicts = [slot_cells[slot]["verdict"] for slot in REVIEWER_SLOTS]
        if any(item == "ambiguous" for item in valid_verdicts):
            verdict = "ambiguous"
            reason = "at least one reviewer returned ambiguous"
        elif all(item == "supported" for item in valid_verdicts):
            verdict = "supported"
            reason = "3_of_3_supported"
        elif all(item == "not_supported" for item in valid_verdicts):
            verdict = "not_supported"
            reason = "3_of_3_not_supported"
        else:
            verdict = "ambiguous"
            reason = "reviewer verdict split"
    supported_evidence = {
        slot: copy.deepcopy(slot_cells[slot].get("evidence", []))
        for slot in REVIEWER_SLOTS
    } if verdict == "supported" else {}
    raw_verdict = verdict
    policy_override = None
    if target_role in {"title", "lead_in"}:
        verdict = "not_supported"
        reason = "structural_navigation_no_feature"
        supported_evidence = {}
        policy_override = {
            "id": "structural_navigation_no_feature",
            "revision": "round5-adjudication-policy-2026-11-27-v1",
            "provisional": True,
        }
    return {
        "feature_id": feature_id,
        "effective_consensus_verdict": verdict,
        "raw_consensus_verdict": raw_verdict,
        "closed": verdict in {"supported", "not_supported"},
        "reason": reason,
        "valid_reviewer_count": len(REVIEWER_SLOTS) - len(invalid_slots),
        "invalid_reviewer_slots": invalid_slots,
        "reviewers": reviewer_status,
        "supported_evidence": supported_evidence,
        "policy_override": policy_override,
    }


def _build_feature_matrix(
    packages: list[dict[str, Any]],
    cells: dict[str, dict[str, dict[str, Any]]],
    feature_order: list[str],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for package in packages:
        source_id = package["source_id"]
        features = [
            _feature_consensus(
                cells,
                source_id=source_id,
                feature_id=feature_id,
                target_role=package["target_role"],
            )
            for feature_id in feature_order
        ]
        counts = Counter(item["effective_consensus_verdict"] for item in features)
        row: dict[str, Any] = {
            "schema": "pol2-round5-feature-matrix-row-v1",
            "source_id": source_id,
            "target_role": package["target_role"],
            "feature_ids": feature_order,
            "features": features,
            "consensus_counts": {
                "supported": counts.get("supported", 0),
                "not_supported": counts.get("not_supported", 0),
                "ambiguous": counts.get("ambiguous", 0),
            },
            "all_features_closed": counts.get("ambiguous", 0) == 0,
        }
        row["feature_matrix_row_sha256"] = sha_without(row, "feature_matrix_row_sha256")
        rows.append(row)
    return rows


def _build_source_proposals(
    matrix_rows: list[dict[str, Any]],
    cells: dict[str, dict[str, dict[str, dict[str, Any]]]],
) -> list[dict[str, Any]]:
    proposals: list[dict[str, Any]] = []
    for matrix in matrix_rows:
        verdicts = {item["feature_id"]: item["effective_consensus_verdict"] for item in matrix["features"]}
        supported = [feature_id for feature_id, verdict in verdicts.items() if verdict == "supported"]
        not_supported = [feature_id for feature_id, verdict in verdicts.items() if verdict == "not_supported"]
        ambiguous = [feature_id for feature_id, verdict in verdicts.items() if verdict == "ambiguous"]
        if not ambiguous and supported:
            proposal = "eligible_for_separate_finalization"
            disposition = "candidate"
            reason = "all_features_closed_with_supported"
        elif not ambiguous and not supported:
            proposal = "eligible_for_separate_finalization"
            disposition = "not_feature_with_reason"
            reason = "all_features_not_supported"
        else:
            proposal = "remain_hold"
            disposition = "hold"
            reason = "ambiguous_or_invalid_features"
        structural_policy = matrix["target_role"] in {"title", "lead_in"}
        if structural_policy:
            reason = "structural_navigation_no_feature"
        supported_evidence = {
            item["feature_id"]: item["supported_evidence"]
            for item in matrix["features"]
            if item["effective_consensus_verdict"] == "supported"
        }
        reviewer_not_feature_reasons: dict[str, str | None] = {}
        for slot in REVIEWER_SLOTS:
            values = {
                cell.get("not_feature_reason")
                for feature_id in verdicts
                for cell in [cells[matrix["source_id"]][feature_id][slot]]
                if cell["valid"] and isinstance(cell.get("not_feature_reason"), str)
            }
            reviewer_not_feature_reasons[slot] = (
                values.pop() if len(values) == 1 else None
            )
        row: dict[str, Any] = {
            "schema": "pol2-round5-source-proposal-v1",
            "proposal_id": f"R5-PROP-{matrix['source_id']}",
            "source_id": matrix["source_id"],
            "target_role": matrix["target_role"],
            "proposal": proposal,
            "proposed_disposition": disposition,
            "reason": reason,
            "feature_verdicts": verdicts,
            "supported_feature_ids": supported,
            "not_supported_feature_ids": not_supported,
            "ambiguous_feature_ids": ambiguous,
            "closed_feature_count": len(supported) + len(not_supported),
            "eligible": proposal == "eligible_for_separate_finalization",
            "provisional": structural_policy and proposal == "eligible_for_separate_finalization",
            "requires_semantic_audit": structural_policy,
            "policy_override": (
                "structural_navigation_no_feature" if structural_policy else None
            ),
            "supported_evidence": supported_evidence,
            "not_feature_reasons": reviewer_not_feature_reasons,
        }
        row["proposal_sha256"] = sha_without(row, "proposal_sha256")
        proposals.append(row)
    return proposals


def _verify_round5_output_bytes(files: dict[str, bytes]) -> None:
    for name, expected in FROZEN_ROUND5_AGGREGATION_OUTPUT_HASHES.items():
        if expected == "__PENDING__":
            continue
        actual = sha256_bytes(files[name])
        _require(
            actual == expected,
            f"frozen Round5 output hash mismatch: {name} expected={expected} actual={actual}",
        )


def _aggregate_round5_reviews_core(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> Round5AggregationBundle:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    cells, invalid_cells, review_stats, metadata = _review_cells(
        root, output_dir, reviews_dir
    )
    contract = metadata["contract"]
    packages = metadata["packages"]
    feature_order = metadata["feature_order"]
    matrix = _build_feature_matrix(packages, cells, feature_order)
    proposals = _build_source_proposals(matrix, cells)
    matrix_bytes = jsonl_bytes(matrix)
    proposal_bytes = jsonl_bytes(proposals)

    feature_counts: dict[str, dict[str, int]] = {
        feature_id: {"supported": 0, "not_supported": 0, "ambiguous": 0}
        for feature_id in feature_order
    }
    raw_feature_counts: dict[str, dict[str, int]] = {
        feature_id: {"supported": 0, "not_supported": 0, "ambiguous": 0}
        for feature_id in feature_order
    }
    for row in matrix:
        for item in row["features"]:
            feature_counts[item["feature_id"]][item["effective_consensus_verdict"]] += 1
            raw_feature_counts[item["feature_id"]][item["raw_consensus_verdict"]] += 1
    proposal_counts = Counter(row["proposed_disposition"] for row in proposals)
    valid_cells = sum(stat["valid_cells"] for stat in review_stats.values())
    invalid_total = sum(stat["invalid_cells"] for stat in review_stats.values())
    input_hashes = _aggregation_input_hashes(
        root, output_dir, reviews_dir, review_stats
    )
    source_counts = Counter(item["effective_consensus_verdict"] for row in matrix for item in row["features"])
    raw_source_counts = Counter(item["raw_consensus_verdict"] for row in matrix for item in row["features"])
    validation: dict[str, Any] = {
        "schema": "pol2-round5-review-validation-v1",
        "version": ROUND5_VERSION,
        "status": "validated" if invalid_total == 0 else "validated_with_invalid_cells",
        "input_hashes": input_hashes,
        "source_count": len(packages),
        "feature_count": len(feature_order),
        "reviewer_count": len(REVIEWER_SLOTS) * len(packages),
        "reviewer_slot_count": len(REVIEWER_SLOTS),
        "cell_count": len(packages) * len(feature_order) * len(REVIEWER_SLOTS),
        "valid_cell_count": valid_cells,
        "invalid_cell_count": invalid_total,
        "invalid_count_by_reason": metadata["invalid_count_by_reason"],
        "review_files": review_stats,
        "invalid_assessments": invalid_cells,
        "feature_consensus": feature_counts,
        "feature_consensus_raw": raw_feature_counts,
        "feature_consensus_totals": {
            "supported": source_counts.get("supported", 0),
            "not_supported": source_counts.get("not_supported", 0),
            "ambiguous": source_counts.get("ambiguous", 0),
        },
        "feature_consensus_totals_raw": {
            "supported": raw_source_counts.get("supported", 0),
            "not_supported": raw_source_counts.get("not_supported", 0),
            "ambiguous": raw_source_counts.get("ambiguous", 0),
        },
        "policy_override": {
            "id": "structural_navigation_no_feature",
            "revision": "round5-adjudication-policy-2026-11-27-v1",
            "applies_to": ["title", "lead_in"],
            "rule": "all seven features are structural_not_applicable/not_supported",
            "effect": "provisional_eligible_not_feature_with_reason",
            "requires_independent_semantic_audit": True,
        },
        "source_proposal_counts": {
            "candidate": proposal_counts.get("candidate", 0),
            "not_feature_with_reason": proposal_counts.get("not_feature_with_reason", 0),
            "hold": proposal_counts.get("hold", 0),
            "closed": proposal_counts.get("candidate", 0)
            + proposal_counts.get("not_feature_with_reason", 0),
            "provisional": sum(
                1 for row in proposals if row.get("provisional") is True
            ),
        },
        "output_hashes": {
            "feature_matrix": {
                "path": "round5_feature_matrix.jsonl",
                "count": len(matrix),
                "sha256": sha256_bytes(matrix_bytes),
            },
            "source_proposals": {
                "path": "round5_source_proposals.jsonl",
                "count": len(proposals),
                "sha256": sha256_bytes(proposal_bytes),
            },
        },
    }
    validation["ledger_sha256"] = sha_without(validation, "ledger_sha256")
    validation_bytes = json_bytes(validation)
    files = {
        "round5_feature_matrix.jsonl": matrix_bytes,
        "round5_source_proposals.jsonl": proposal_bytes,
        "round5_review_validation.json": validation_bytes,
    }
    return Round5AggregationBundle(
        feature_matrix=matrix,
        proposals=proposals,
        validation=validation,
        files=files,
    )


def aggregate_round5_reviews(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> Round5AggregationBundle:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    reviews_dir = (reviews_dir or output_dir / "reviews").resolve()
    _verify_round5_review_inputs(output_dir, reviews_dir)
    bundle = _aggregate_round5_reviews_core(root, output_dir, reviews_dir)
    _verify_round5_output_bytes(bundle.files)
    return bundle


def validate_round5_reviews(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    return aggregate_round5_reviews(root, output_dir, reviews_dir).validation


def write_round5_aggregation_artifacts(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    bundle = aggregate_round5_reviews(root, output_dir, reviews_dir)
    for name, content in bundle.files.items():
        _write_atomic(output_dir / name, content)
    validate_round5_aggregation_artifacts(root, output_dir, reviews_dir)
    return {
        "status": "written",
        "source_count": bundle.validation["source_count"],
        "valid_cell_count": bundle.validation["valid_cell_count"],
        "invalid_cell_count": bundle.validation["invalid_cell_count"],
        "source_proposal_counts": bundle.validation["source_proposal_counts"],
        "ledger_sha256": bundle.validation["ledger_sha256"],
        "feature_matrix_sha256": bundle.validation["output_hashes"]["feature_matrix"]["sha256"],
        "source_proposals_sha256": bundle.validation["output_hashes"]["source_proposals"]["sha256"],
    }


def validate_round5_aggregation_artifacts(
    root: Path,
    output_dir: Path | None = None,
    reviews_dir: Path | None = None,
) -> dict[str, Any]:
    root = root.resolve()
    output_dir = (output_dir or root / DEFAULT_OUTPUT).resolve()
    bundle = aggregate_round5_reviews(root, output_dir, reviews_dir)
    for name, expected in FROZEN_ROUND5_AGGREGATION_OUTPUT_HASHES.items():
        if expected == "__PENDING__":
            continue
        path = output_dir / name
        _require(path.is_file(), f"missing Round5 aggregation artifact: {name}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            f"frozen Round5 output hash mismatch: {name} expected={expected} actual={actual}",
        )
    for name, content in bundle.files.items():
        path = output_dir / name
        if not path.is_file():
            raise Round5Error(f"missing Round5 aggregation artifact: {name}")
        if path.read_bytes() != content:
            raise Round5Error(f"Round5 aggregation artifact failed deterministic validation: {name}")
    ledger = read_json(output_dir / "round5_review_validation.json")
    if ledger.get("ledger_sha256") != sha_without(ledger, "ledger_sha256"):
        raise Round5Error("Round5 aggregation ledger self-hash mismatch")
    return {
        "status": "validated",
        "source_count": bundle.validation["source_count"],
        "valid_cell_count": bundle.validation["valid_cell_count"],
        "invalid_cell_count": bundle.validation["invalid_cell_count"],
        "source_proposal_counts": bundle.validation["source_proposal_counts"],
        "ledger_sha256": bundle.validation["ledger_sha256"],
    }
