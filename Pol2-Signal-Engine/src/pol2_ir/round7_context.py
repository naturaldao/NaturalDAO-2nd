"""Deterministic Round 7 source-only evidence closure context.

Round 7 reopens all seven features for the 73 records still held by the
sealed Round 6 adjudication. It prepares reviewer inputs and validation /
aggregation primitives only. It never generates reviewer answers or a final
adjudication.
"""

from __future__ import annotations

import copy
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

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
    REVIEWER_SLOTS,
    TARGET_BINDINGS,
    TARGET_BRIDGE_FIELDS,
    TIERS,
    Round5Error,
    _exact_keys,
    _validate_evidence,
)


ROUND7_VERSION = "pol2-round7-source-only-evidence-closure-v1"
ROUND7_CONTRACT_ID = "pol2-round7-source-only-review-v1"
SELECTION_POLICY = "round6-final-hold-full-feature-reopen-v1"

EXPECTED_SOURCE_COUNT = 73
EXPECTED_PROPOSAL_HOLD_COUNT = 43
EXPECTED_SEMANTIC_BLOCKED_COUNT = 30
EXPECTED_OPEN_CELL_COUNT = 511
EXPECTED_TARGET_ROLE_COUNTS = {
    "body": 32,
    "lead_in": 1,
    "list_item": 15,
    "title": 25,
}
EXPECTED_CANDIDATE_FEATURE_IDS = {
    "TU-776249-32ab42-0023": (
        "FEAT-PUBLIC-MUTUALITY",
        "FEAT-RESPECT",
        "FEAT-HONESTY",
        "FEAT-CARE-EXPRESSION",
    ),
    "TU-776249-32ab42-0035": (
        "FEAT-PUBLIC-MUTUALITY",
        "FEAT-RESPECT",
        "FEAT-CARE-EXPRESSION",
    ),
}
EXPECTED_CONSENSUS_COUNTS = {
    "ambiguous": 180,
    "not_supported": 287,
    "supported": 44,
}
EXPECTED_PROPOSAL_COUNTS = {
    "eligible_candidate": 2,
    "remain_hold": 71,
}

EXPECTED_SOURCE_IDS = (
    "TU-a4b4de-b40069-0002",
    "TU-a4b4de-b40069-0003",
    "TU-db86a6-fe001c-0009",
    "TU-db86a6-fe001c-0029",
    "TU-db86a6-fe001c-0031",
    "TU-db86a6-fe001c-0033",
    "TU-db86a6-fe001c-0049",
    "TU-db86a6-fe001c-0051",
    "TU-db86a6-fe001c-0055",
    "TU-776249-32ab42-0008",
    "TU-776249-32ab42-0010",
    "TU-776249-32ab42-0011",
    "TU-776249-32ab42-0012",
    "TU-776249-32ab42-0016",
    "TU-776249-32ab42-0021",
    "TU-776249-32ab42-0022",
    "TU-776249-32ab42-0023",
    "TU-776249-32ab42-0025",
    "TU-776249-32ab42-0026",
    "TU-776249-32ab42-0027",
    "TU-776249-32ab42-0030",
    "TU-776249-32ab42-0031",
    "TU-776249-32ab42-0032",
    "TU-776249-32ab42-0035",
    "TU-776249-32ab42-0036",
    "TU-776249-32ab42-0042",
    "TU-776249-32ab42-0048",
    "TU-776249-32ab42-0050",
    "TU-776249-32ab42-0052",
    "TU-776249-32ab42-0057",
    "TU-776249-32ab42-0058",
    "TU-776249-32ab42-0060",
    "TU-776249-32ab42-0061",
    "TU-776249-32ab42-0062",
    "TU-776249-32ab42-0063",
    "TU-776249-32ab42-0065",
    "TU-776249-32ab42-0067",
    "TU-776249-32ab42-0068",
    "TU-776249-32ab42-0070",
    "TU-776249-32ab42-0073",
    "TU-776249-32ab42-0077",
    "TU-776249-32ab42-0081",
    "TU-987b9a-4891cf-0012",
    "TU-dd5266-1996c7-0023",
    "TU-dd5266-1996c7-0028",
    "TU-dd5266-1996c7-0029",
    "TU-dd5266-1996c7-0031",
    "TU-dd5266-1996c7-0048",
    "TU-dd5266-1996c7-0051",
    "TU-dd5266-1996c7-0053",
    "TU-dd5266-1996c7-0057",
    "TU-967d16-3ba936-0022",
    "TU-967d16-3ba936-0025",
    "TU-967d16-3ba936-0026",
    "TU-967d16-3ba936-0055",
    "TU-967d16-3ba936-0069",
    "TU-e545b0-c5d398-0004",
    "TU-e545b0-c5d398-0009",
    "TU-e545b0-c5d398-0034",
    "TU-e545b0-c5d398-0036",
    "TU-e545b0-c5d398-0038",
    "TU-982153-186511-0003",
    "TU-982153-186511-0007",
    "TU-982153-186511-0009",
    "TU-982153-186511-0013",
    "TU-982153-186511-0016",
    "TU-982153-186511-0023",
    "TU-982153-186511-0025",
    "TU-982153-186511-0028",
    "TU-982153-186511-0030",
    "TU-982153-186511-0033",
    "TU-81ab3e-e537a2-0009",
    "TU-81ab3e-e537a2-0013",
)

FEATURE_IDS = (
    "FEAT-PUBLIC-MUTUALITY",
    "FEAT-PRIVATE-EXCLUSION",
    "FEAT-RESPECT",
    "FEAT-HONESTY",
    "FEAT-CARE-EXPRESSION",
    "FEAT-COERCIVE-CONTROL",
    "FEAT-AUTONOMY-RESTRICTION",
)
VERDICTS = {"supported", "not_supported", "ambiguous"}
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
DECISION_FIELDS = {
    "feature_id",
    "verdict",
    "evidence",
    "required_facts",
    "missing_required_facts",
    "exception_scope",
    "rationale",
}
UNIFIED_DECISION_HASH_SCOPE = "review_record_without_decision_sha256"

PERSPECTIVES = {
    "a": {
        "id": "evidence_closure_extractor",
        "summary": "证据闭包提取：逐 required fact 核对 target 与最小上下文连接，只有原文闭包才支持。",
    },
    "b": {
        "id": "counterexample_scope_auditor",
        "summary": "反例与作用域审计：主动寻找否定、例外、相邻段落错绑和过度标签。",
    },
    "c": {
        "id": "text_integrity_indeterminacy_auditor",
        "summary": "文本完整性与不可判定审计：检查引用、标题/列表结构、跨段依赖和证据是否足以裁定。",
    },
}

DEFAULT_ROUND6_CONTEXT = Path("artifacts/theory/round6_context")
DEFAULT_ROUND5_CONTEXT = Path("artifacts/theory/round5_context")
DEFAULT_ROUND5B_CONTEXT = Path("artifacts/theory/round5b_context")
DEFAULT_ROUND6_ADJUDICATION = Path("data/theory/extraction/adjudication_round6.jsonl")
DEFAULT_ROUND6_EVIDENCE = Path("data/theory/extraction/round6/round6_evidence.json")
DEFAULT_ROUND6_DIFF = Path("data/theory/extraction/round6/diff_report.json")
DEFAULT_ROUND6_SEMANTIC_AUDIT = Path("data/theory/extraction/round6/semantic_audit.json")
DEFAULT_ROUND6_SEMANTIC_REPORT = Path("reports/round6_semantic_audit.md")
DEFAULT_OUTPUT = Path("artifacts/theory/round7_context")

# Fixed byte and internal fingerprints for the sealed Round 6 state and its
# direct upstream context. Any coordinated rewrite changes at least one pin.
FROZEN_INPUT_HASHES = {
    "round6_adjudication": (
        "data/theory/extraction/adjudication_round6.jsonl",
        "875431632e872101e0b2140f9975a4acecfbb312cdd4dbe04026c4b2acbcaf9f",
    ),
    "round6_evidence": (
        "data/theory/extraction/round6/round6_evidence.json",
        "4fa9143745feb3f1cd8539f7805cc407b78ad6fbfa46b2413c245d583778112d",
    ),
    "round6_diff": (
        "data/theory/extraction/round6/diff_report.json",
        "973de7ee4442a1626512794733cbd633d72a23c30a2b402169b1a0abb93665bd",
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
    "round6_feature_matrix": (
        "artifacts/theory/round6_context/round6_feature_matrix.jsonl",
        "daf3e9ad19217381d3c456c52794472b80d85b59fdad70fedb0f8577b306b95c",
    ),
    "round6_source_proposals": (
        "artifacts/theory/round6_context/round6_source_proposals.jsonl",
        "bee7d943a4214332ab04e7ad7821b1dd45bbe35142c5372313fb17bfead20ae4",
    ),
    "round6_review_validation": (
        "artifacts/theory/round6_context/round6_review_validation.json",
        "5c679f93b5cd255d8ec7c0ca0a07bd3e1a0377385fe7390ad0632b8b271b260b",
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
    "round6_semantic_audit": (
        "data/theory/extraction/round6/semantic_audit.json",
        "a68c776acc602bb685b09350fd33bb23e42f1e312c84ea3d9b31479819daf130",
    ),
    "round6_semantic_report": (
        "reports/round6_semantic_audit.md",
        "cab0e791b722c29ab1f481f296b25b41563ffbb284b06c979b6e535cdd73955a",
    ),
    "round5_context_manifest": (
        "artifacts/theory/round5_context/manifest.json",
        "1753423d576936aaedc15cc3e71c9b91cb350b94536693834ca69eb1ae356cc4",
    ),
    "round5_context_packages": (
        "artifacts/theory/round5_context/context_packages.jsonl",
        "a0eb39f4b4fa3c3497a6ebbdab812ca1733b83d224b95065e984106d8b74f474",
    ),
    "round5b_context_manifest": (
        "artifacts/theory/round5b_context/manifest.json",
        "5d892ce25e50010e5c042dffef3437852dbe218e3dd29f2de8b777173d961992",
    ),
    "round5b_context_packages": (
        "artifacts/theory/round5b_context/context_packages.jsonl",
        "d675276b3a926df9039f25db5f8856c86c7474d3a62129b7e932392980fdd6c0",
    ),
    "round5_adjudication": (
        "data/theory/extraction/adjudication_round5.jsonl",
        "dfffa4dcabbf850b05e2fb4055c97a657a94755974ceeefd4f9527b191c7b3dc",
    ),
    "round5b_adjudication": (
        "data/theory/extraction/adjudication_round5b.jsonl",
        "a7fd406c07fa041de9f211797a05b16ee482f224eb905a60b8b6c111a007c3d0",
    ),
    "feature_matrix": (
        "data/theory/matrices/feature_matrix.csv",
        "8bb269cdad950e1fc32e86ea414501b8814b0b67006e3ceacaeee03e2fff74aa",
    ),
    "round4_feature_definitions": (
        "artifacts/theory/round4_context/feature_definitions.json",
        "0080309e2220c07e3d31a69f182757a4954b115ce2c116fe158acaef367f89b9",
    ),
}

FROZEN_INTERNAL_HASHES = {
    "round6_context_manifest": "bda84d38ded108881439296d530112517fdb4ca02a1c2a096d4f2af9d16f33b2",
    "round6_evidence": "14c8490afd619212c80ea296bb38c82f03144466c88feb9749ade13f1126b1c7",
    "round6_diff": "b8fa6ebbe8b2aabbfe654cca9da4e1d6a9462d6c54a2ded6f0e6f5a6143ebfa5",
}

FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES = {
    "context_packages.jsonl": "836206ba83a55d7f45d4cc2b97033f95fc89fe377500dac0dd4a814f03beb601",
    "inputs_agent_a.jsonl": "8259a9b2a152c9445e5c8867df1e34dadd25faa549c8bda05b0649e051f82cb2",
    "inputs_agent_b.jsonl": "f1b91cee03cc23315ad39719306fcc523491e5f1f6c85b9798c4cd0628422e35",
    "inputs_agent_c.jsonl": "16fbce725d908a126d39c86348881d1f4b328a88e39f50f805e91fbbe363d3a9",
    "review_contract.json": "8846094e82fab4ba7f6d28652518f85da28663d8022856134564ff2ccd1b369b",
    "review_output.schema.json": "be4bc800241491d96e9405b58d2b5e8ac7e80c25b0d0c961e0a1528c0ff49185",
    "review_prompt.md": "554461acc42c685e397d90fcfbab1b5c46c575bf17497f531806e11b5696eebd",
    "manifest.json": "068d25ae9a684083b4f217f2759d4e6ad4cfb219026f92c28a0b563cd1e9b456",
}

FROZEN_ROUND7_REVIEW_HASHES = {
    "a": "3bcbb6d38e99b05f107851cd3723b2d3565e94c71c8fb1ca99ecfd75a07b9a3f",
    "b": "8c1b13125e34693f1611df1f9dc6c4ba53399c5c8b2f87da9c732571053bf28e",
    "c": "720339d6dba8c0a89f55b566b47c01ce1dd55095016559b624a3e548fe527538",
}

FROZEN_RULE_INPUT_HASHES = {
    "rules/v0_6/vocabulary.euclid": "94cba8b0ef014a5afb1ae142d13ae0cb961d72b957c90c57907d46460a141d53",
    "rules/v0_6/semantic_rules.euclid": "ea5b65a6187941d7d17191bf5e50a2c662967a0169b020302fa65c31e1de2c43",
    "rules/v0_6/pol2_rules.euclid": "843466ea60493446a7a5aff3c005593cdba373ce777eaa89c089d5393edcf123",
    "rules/v0_6/rule_registry.yaml": "88c90058fda5a263cf175ac695a71680a18b66e7e095433bf9bb7525c3bb60d2",
}

# Filled after the deterministic writer creates the versioned Round7 outputs.
FROZEN_ROUND7_AGGREGATION_OUTPUT_HASHES = {
    "round7_feature_matrix.jsonl": "c8e2ff4f2c96b6cd59a6be920719362b5db78cac8ef2152517784b384845b6a0",
    "round7_source_proposals.jsonl": "06dce2a56b7b2aefe2486eaaba341ab79fea3ee80f823f6f7573a93f6058032f",
    "round7_review_validation.json": "e794cb273ab18c56e7ae99e447aee12a07cf62803d672d636b8ab3cbf673fa27",
}


class Round7Error(ValueError):
    """Raised when Round 7 context or reviews violate the sealed contract."""


@dataclass(frozen=True)
class Round7ContextBundle:
    packages: list[dict[str, Any]]
    inputs: dict[str, list[dict[str, Any]]]
    contract: dict[str, Any]
    schema: dict[str, Any]
    prompt: str
    manifest: dict[str, Any]
    files: dict[str, bytes]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise Round7Error(message)


def _relative(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())


def _write_atomic(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(path)


def _verify_frozen_inputs(root: Path) -> None:
    for key, (relative_path, expected) in FROZEN_INPUT_HASHES.items():
        path = root / relative_path
        _require(path.is_file(), f"missing frozen Round7 input: {relative_path}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            f"frozen Round7 input hash mismatch: {key} expected={expected} actual={actual}",
        )
    manifest = read_json(root / FROZEN_INPUT_HASHES["round6_context_manifest"][0])
    evidence = read_json(root / FROZEN_INPUT_HASHES["round6_evidence"][0])
    diff = read_json(root / FROZEN_INPUT_HASHES["round6_diff"][0])
    _require(
        sha_without(manifest, "manifest_sha256") == FROZEN_INTERNAL_HASHES["round6_context_manifest"],
        "frozen Round6 manifest internal hash mismatch",
    )
    _require(
        sha_without(evidence, "artifact_sha256") == FROZEN_INTERNAL_HASHES["round6_evidence"],
        "frozen Round6 evidence internal hash mismatch",
    )
    _require(
        sha_without(diff, "report_sha256") == FROZEN_INTERNAL_HASHES["round6_diff"],
        "frozen Round6 diff internal hash mismatch",
    )


def _verify_context_output_pins(output_dir: Path) -> None:
    for name, expected in FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES.items():
        path = output_dir / name
        _require(path.is_file(), f"missing pinned Round7 context output: {name}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            f"frozen Round7 context output hash mismatch: {name} expected={expected} actual={actual}",
        )


def _verify_rule_inputs(root: Path) -> None:
    for relative_path, expected in FROZEN_RULE_INPUT_HASHES.items():
        path = root / relative_path
        _require(path.is_file(), f"missing pinned Round7 rule input: {relative_path}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            f"frozen Round7 rule input hash mismatch: {relative_path} expected={expected} actual={actual}",
        )


def _verify_review_pins(reviews_dir: Path) -> None:
    for slot, expected in FROZEN_ROUND7_REVIEW_HASHES.items():
        path = reviews_dir / f"reviews_agent_{slot}.jsonl"
        _require(path.is_file(), f"missing pinned Round7 review: {slot}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            f"frozen Round7 review hash mismatch: {slot} expected={expected} actual={actual}",
        )


def _index_by_source(rows: Iterable[dict[str, Any]], label: str) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for row in rows:
        source_id = row.get("source_id")
        _require(isinstance(source_id, str) and source_id, f"{label} row lacks source_id")
        _require(source_id not in indexed, f"duplicate {label} source_id: {source_id}")
        indexed[source_id] = row
    return indexed


def _feature_cases(contract: Mapping[str, Any]) -> list[dict[str, Any]]:
    return copy.deepcopy(list(contract["feature_definitions"]))


def _package(
    package6: dict[str, Any],
    package5: dict[str, Any],
    package5b: dict[str, Any],
    selection_class: str,
) -> dict[str, Any]:
    _require(package6.get("target") == package5.get("target") == package5b.get("target"), "target bytes changed across sealed contexts")
    _require(package6.get("views") == package5.get("views") == package5b.get("views"), "view bytes changed across sealed contexts")
    package = {
        "schema": "pol2-round7-source-only-package-v1",
        "allowed_use": "round7_source_only_review_only",
        "selection_policy": SELECTION_POLICY,
        "selection_class": selection_class,
        "open_cell_basis": "round7_full_feature_reopen",
        "open_feature_ids": list(FEATURE_IDS),
        "source_id": package6["source_id"],
        "source_file": package6["source_file"],
        "source_file_sha256": package6["source_file_sha256"],
        "source_order": package6["source_order"],
        "target_role": package6["target_role"],
        "target": copy.deepcopy(package6["target"]),
        "views": copy.deepcopy(package6["views"]),
        "previous_unit": copy.deepcopy(package6.get("previous_unit")),
        "next_unit": copy.deepcopy(package6.get("next_unit")),
        "section_path": copy.deepcopy(package6.get("section_path") or []),
        "dependency_flags": list(package6.get("dependency_flags") or []),
        "lineage": {
            "round5_package_sha256": package5["package_sha256"],
            "round5b_package_sha256": package5b["package_sha256"],
            "round6_package_sha256": package6["package_sha256"],
        },
    }
    package["package_sha256"] = sha_without(package, "package_sha256")
    return package


def _prior_packet(
    source_id: str,
    *,
    selection_class: str,
    feature_matrix_row: dict[str, Any],
    proposal: dict[str, Any],
    reviews: dict[str, dict[str, Any]],
    semantic_decision: dict[str, Any] | None,
) -> dict[str, Any]:
    consensus: dict[str, Any] = {}
    for feature in feature_matrix_row.get("features", []):
        feature_id = str(feature.get("feature_id"))
        consensus[feature_id] = {
            "final_verdict": feature.get("final_verdict"),
            "closed": bool(feature.get("closed")),
            "invalid_assessments": copy.deepcopy(feature.get("invalid_assessments") or []),
        }
    prior_reviews: dict[str, Any] = {}
    for slot in REVIEWER_SLOTS:
        row = reviews[slot]
        prior_reviews[slot] = {
            "target_binding": row.get("target_binding"),
            "tier_used": row.get("tier_used"),
            "cell_decisions": copy.deepcopy(row.get("cell_decisions") or []),
        }
    packet = {
        "round6": {
            "source_id": source_id,
            "selection_class": selection_class,
            "proposed_disposition": proposal.get("proposed_disposition"),
            "proposal_reason": proposal.get("reason"),
            "feature_consensus": consensus,
            "reviewers": prior_reviews,
        },
        "semantic_audit": None if semantic_decision is None else {
            "verdict": semantic_decision.get("verdict"),
            "risk_codes": list(semantic_decision.get("risk_codes") or []),
        },
        "policy": {
            "prior_is_correction_context_only": True,
            "prior_votes_are_not_evidence": True,
            "old_round_dispositions_included": False,
        },
    }
    return packet


def _contract(feature_cases: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "schema": "pol2-round7-review-contract-v1",
        "contract_id": ROUND7_CONTRACT_ID,
        "version": ROUND7_VERSION,
        "round": "7",
        "selection_policy": SELECTION_POLICY,
        "expected_source_count": EXPECTED_SOURCE_COUNT,
        "expected_open_cell_count": EXPECTED_OPEN_CELL_COUNT,
        "feature_count": len(FEATURE_IDS),
        "feature_definitions": feature_cases,
        "reviewer_slots": list(REVIEWER_SLOTS),
        "reviewer_perspectives": PERSPECTIVES,
        "allowed_verdicts": sorted(VERDICTS),
        "allowed_tiers": sorted(TIERS),
        "allowed_evidence_scopes": sorted(EVIDENCE_SCOPES),
        "allowed_target_bindings": sorted(TARGET_BINDINGS),
        "allowed_dependency_kinds": sorted(DEPENDENCY_KINDS),
        "required_evidence_fields": sorted(EVIDENCE_FIELDS),
        "required_target_bridge_fields": sorted(TARGET_BRIDGE_FIELDS),
        "required_decision_fields": sorted(DECISION_FIELDS),
        "required_review_fields": sorted(REVIEW_FIELDS),
        "decision_hash_scope": UNIFIED_DECISION_HASH_SCOPE,
        "evidence_policy": {
            "source_bytes_are_authoritative": True,
            "supported_requires_exact_evidence": True,
            "ambiguous_requires_exact_evidence": True,
            "context_evidence_requires_target_bridge": True,
            "section_inheritance_cannot_support_title_or_lead": True,
        },
        "prior_packet_policy": {
            "includes_round6_reviewer_and_decision_context": True,
            "includes_round6_semantic_verdict_and_risk": True,
            "old_round3_or_round4_labels_included": False,
            "prior_votes_are_not_evidence": True,
            "use": "correction_context_only",
        },
        "scope_policy": {
            "reopen_all_seven_features_for_every_source": True,
            "reuse_previous_fixed_verdicts": False,
            "new_features_allowed": False,
            "new_rules_allowed": False,
        },
        "aggregation_policy": {
            "reviewer_answer_generation_in_this_step": False,
            "final_adjudication_write_allowed": False,
            "unanimous_supported": "supported",
            "unanimous_not_supported": "not_supported",
            "otherwise": "ambiguous",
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
            "bridge_span": {"type": ["string", "null"]},
            "bridge_sha256": {"type": ["string", "null"]},
            "bridge_excerpt": {"type": ["string", "null"]},
        },
    }


def _schema() -> dict[str, Any]:
    evidence = {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(EVIDENCE_FIELDS),
        "properties": {
            "excerpt": {"type": "string", "minLength": 1},
            "scope": {"enum": sorted(EVIDENCE_SCOPES)},
            "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
            "span": {"type": "string"},
            "target_bridge": _target_bridge_schema(),
        },
    }
    decision = {
        "type": "object",
        "additionalProperties": False,
        "required": sorted(DECISION_FIELDS),
        "properties": {
            "feature_id": {"enum": list(FEATURE_IDS)},
            "verdict": {"enum": sorted(VERDICTS)},
            "evidence": {"type": "array", "items": evidence},
            "required_facts": {"type": "array", "minItems": 1, "items": {"type": "string"}},
            "missing_required_facts": {"type": "array", "items": {"type": "string"}},
            "exception_scope": {"type": ["string", "null"]},
            "rationale": {"type": "string", "minLength": 1, "maxLength": 1200},
        },
        "allOf": [
            {
                "if": {"properties": {"verdict": {"const": "supported"}}},
                "then": {"properties": {"evidence": {"minItems": 1}, "missing_required_facts": {"maxItems": 0}}},
            },
            {
                "if": {"properties": {"verdict": {"const": "ambiguous"}}},
                "then": {"properties": {"evidence": {"minItems": 1}}},
            },
            {
                "if": {"properties": {"verdict": {"const": "not_supported"}}},
                "then": {"properties": {"evidence": {"maxItems": 0}, "missing_required_facts": {"minItems": 1}}},
            },
        ],
    }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "pol2-round7-source-only-review-v1",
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
            "cell_decisions": {"type": "array", "minItems": len(FEATURE_IDS), "maxItems": len(FEATURE_IDS), "items": decision},
            "decision_sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        },
    }


def _prompt_text() -> str:
    return f"""# Round 7 source-only evidence closure review

你是独立 reviewer。只依据输入包中的 source bytes、target、local/section view 和 exact span 判断。
每个 source 必须重新判断全部 7 个 features。上一轮 fixed 结果不沿用。

## 共同规则

- 不新增 feature，不新增 rule，不执行 finalizer。
- 每个 feature 只能输出 `supported`、`not_supported` 或 `ambiguous`。
- `supported` 和 `ambiguous` 都必须给至少一条逐字证据、绝对 span、SHA-256 和 rationale。
- `not_supported` 必须说明缺少哪些 required facts。
- context 证据必须提供 target_bridge，bridge 必须位于声明 tier view 内且不能与 target 重叠。
- title/lead_in 不得依靠 section 继承；supported 必须有 target 自身或直接 target bridge 的谓词证据。
- prior_packet 只用于纠偏，不是证据来源。不得复制 Round3/4 disposition。

## Slot A — Evidence closure extractor

逐 feature 建立 required-fact checklist。先找 target 内直接证据，再检查 adjacent/section 是否能通过明确 bridge 补齐。哪些 fact 真的在原文闭合，哪些只是主题相邻，必须分开写清。

## Slot B — Counterexample and scope auditor

主动攻击正向标签。检查否定、条件、例外、引用、相邻段错绑、局部谓词被扩大成整体关系。即使发现反例，也要判断它是否真正否定该 feature 在该 target 中的结论。

## Slot C — Text integrity and indeterminacy auditor

检查文本完整性、标题/lead/list 的结构位置、跨段指代、引用归属与证据是否足以排除另一种解释。证据不足时输出 ambiguous，并给出最能说明不可判定边界的 exact quote。

## Output

严格输出 review JSON。`cell_decisions` 必须恰好包含七个 feature，顺序与 contract 一致。`decision_sha256` 使用去字段后的整条 canonical review JSON。
"""


def _manifest_payload(
    *,
    selected_ids: list[str],
    packages: list[dict[str, Any]],
    feature_cases: list[dict[str, Any]],
    inputs: dict[str, list[dict[str, Any]]],
    files: dict[str, bytes],
    selection_classes: dict[str, str],
) -> dict[str, Any]:
    output_hashes = {
        "context_packages": {"path": "context_packages.jsonl", "count": len(packages), "sha256": sha256_bytes(files["context_packages.jsonl"])},
        "review_contract": {"path": "review_contract.json", "sha256": sha256_bytes(files["review_contract.json"])},
        "review_output_schema": {"path": "review_output.schema.json", "sha256": sha256_bytes(files["review_output.schema.json"])},
        "review_prompt": {"path": "review_prompt.md", "sha256": sha256_bytes(files["review_prompt.md"])},
        "reviewer_inputs": {
            slot: {"path": f"inputs_agent_{slot}.jsonl", "count": len(rows), "perspective": PERSPECTIVES[slot]["id"], "sha256": sha256_bytes(files[f"inputs_agent_{slot}.jsonl"])}
            for slot, rows in inputs.items()
        },
    }
    manifest = {
        "schema": "pol2-round7-context-manifest-v1",
        "build_version": ROUND7_VERSION,
        "expected_source_count": EXPECTED_SOURCE_COUNT,
        "actual_source_count": len(selected_ids),
        "feature_ids": list(FEATURE_IDS),
        "feature_definitions_sha256": sha256_text(canonical_json(feature_cases)),
        "selected_source_ids": selected_ids,
        "selection_policy": SELECTION_POLICY,
        "selection_breakdown": {
            "proposal_hold_2_to_1": sum(value == "proposal_hold_2_to_1" for value in selection_classes.values()),
            "semantic_blocked": sum(value == "semantic_blocked" for value in selection_classes.values()),
        },
        "target_role_counts": dict(sorted(Counter(package["target_role"] for package in packages).items())),
        "open_cell_count": len(selected_ids) * len(FEATURE_IDS),
        "open_cell_breakdown": {
            "all_features_reopened": len(selected_ids) * len(FEATURE_IDS),
            "fixed_cells_reused": 0,
        },
        "policy": {
            "reviewer_answers_generated": False,
            "final_adjudication_write_allowed": False,
            "all_seven_features_reopened": True,
            "previous_fixed_verdicts_reused": False,
            "new_features_allowed": False,
            "new_rules_allowed": False,
        },
        "outputs": output_hashes,
        "frozen_inputs": {
            key: {
                "path": relative_path,
                "sha256": expected,
                **(
                    {"internal_sha256": FROZEN_INTERNAL_HASHES[key]}
                    if key in FROZEN_INTERNAL_HASHES
                    else {}
                ),
            }
            for key, (relative_path, expected) in FROZEN_INPUT_HASHES.items()
        },
        "source_hashes": {
            "round6_adjudication_sha256": FROZEN_INPUT_HASHES["round6_adjudication"][1],
            "round6_context_manifest_sha256": FROZEN_INPUT_HASHES["round6_context_manifest"][1],
            "round6_evidence_sha256": FROZEN_INPUT_HASHES["round6_evidence"][1],
            "round6_diff_sha256": FROZEN_INPUT_HASHES["round6_diff"][1],
        },
    }
    manifest["manifest_sha256"] = sha_without(manifest, "manifest_sha256")
    return manifest


def _build_bundle(root: Path) -> Round7ContextBundle:
    _verify_frozen_inputs(root)
    _verify_rule_inputs(root)
    round6_dir = root / DEFAULT_ROUND6_CONTEXT
    round5_dir = root / DEFAULT_ROUND5_CONTEXT
    round5b_dir = root / DEFAULT_ROUND5B_CONTEXT

    packages6 = _index_by_source(read_jsonl(round6_dir / "context_packages.jsonl"), "Round6 packages")
    packages5 = _index_by_source(read_jsonl(round5_dir / "context_packages.jsonl"), "Round5 packages")
    packages5b = _index_by_source(read_jsonl(round5b_dir / "context_packages.jsonl"), "Round5b packages")
    adjudication = read_jsonl(root / DEFAULT_ROUND6_ADJUDICATION)
    holds = [row for row in adjudication if row.get("status") == "hold"]
    _require(len(holds) == EXPECTED_SOURCE_COUNT, f"expected {EXPECTED_SOURCE_COUNT} Round6 holds, got {len(holds)}")
    hold_ids = {row["source_id"] for row in holds}
    _require(len(hold_ids) == EXPECTED_SOURCE_COUNT, "Round6 hold IDs are not unique")
    _require(hold_ids <= set(packages6), "Round6 holds miss context packages")
    _require(hold_ids <= set(packages5), "Round7 sources miss Round5 packages")
    _require(hold_ids <= set(packages5b), "Round7 sources miss Round5b packages")

    audit = read_json(root / DEFAULT_ROUND6_SEMANTIC_AUDIT)
    audit_by_source = {row["source_id"]: row for row in audit.get("decisions", [])}
    blocked_ids = {
        source_id
        for source_id, row in audit_by_source.items()
        if row.get("verdict") in {"SUSPECT", "REJECT"}
    }
    blocked_ids &= hold_ids
    proposal_ids = hold_ids - blocked_ids
    _require(len(proposal_ids) == EXPECTED_PROPOSAL_HOLD_COUNT, "proposal hold count drift")
    _require(len(blocked_ids) == EXPECTED_SEMANTIC_BLOCKED_COUNT, "semantic blocked count drift")

    contract6 = read_json(round6_dir / "review_contract.json")
    feature_cases = _feature_cases(contract6)
    _require([case["feature_id"] for case in feature_cases] == list(FEATURE_IDS), "feature definition order drift")
    feature_matrix = _index_by_source(read_jsonl(round6_dir / "round6_feature_matrix.jsonl"), "Round6 feature matrix")
    proposals = _index_by_source(read_jsonl(round6_dir / "round6_source_proposals.jsonl"), "Round6 proposals")
    reviews_by_source: dict[str, dict[str, dict[str, Any]]] = {}
    for slot in REVIEWER_SLOTS:
        for row in read_jsonl(round6_dir / "reviews" / f"reviews_agent_{slot}.jsonl"):
            source_id = row["source_id"]
            reviews_by_source.setdefault(source_id, {})[slot] = row

    packages: list[dict[str, Any]] = []
    selection_classes: dict[str, str] = {}
    for source_id in sorted(hold_ids, key=lambda item: (packages6[item]["source_order"], item)):
        selection_class = "semantic_blocked" if source_id in blocked_ids else "proposal_hold_2_to_1"
        selection_classes[source_id] = selection_class
        packages.append(_package(packages6[source_id], packages5[source_id], packages5b[source_id], selection_class))
    _require(len(packages) == EXPECTED_SOURCE_COUNT, "Round7 package count drift")
    role_counts = Counter(package["target_role"] for package in packages)
    _require(dict(role_counts) == EXPECTED_TARGET_ROLE_COUNTS, f"target role count drift: {dict(role_counts)}")

    contract = _contract(feature_cases)
    schema = _schema()
    prompt = _prompt_text()
    contract_bytes = json_bytes(contract)
    schema_bytes = json_bytes(schema)
    prompt_bytes = prompt.encode("utf-8")
    contract_sha = sha256_bytes(contract_bytes)
    prompt_sha = sha256_bytes(prompt_bytes)
    feature_definitions_sha = sha256_text(canonical_json(feature_cases))

    inputs: dict[str, list[dict[str, Any]]] = {}
    for slot in REVIEWER_SLOTS:
        rows: list[dict[str, Any]] = []
        for ordinal, package in enumerate(packages):
            source_id = package["source_id"]
            _require(set(reviews_by_source.get(source_id, {})) == set(REVIEWER_SLOTS), f"incomplete Round6 reviews for {source_id}")
            row = {
                "schema": "pol2-round7-source-only-input-v1",
                "ordinal": ordinal,
                "source_id": source_id,
                "reviewer_slot": slot,
                "review_perspective": PERSPECTIVES[slot]["id"],
                "review_contract_id": ROUND7_CONTRACT_ID,
                "review_contract_sha256": contract_sha,
                "feature_definitions_sha256": feature_definitions_sha,
                "package": copy.deepcopy(package),
                "package_sha256": package["package_sha256"],
                "open_feature_ids": list(FEATURE_IDS),
                "open_feature_cases": copy.deepcopy(feature_cases),
                "prior_packet": _prior_packet(
                    source_id,
                    selection_class=selection_classes[source_id],
                    feature_matrix_row=feature_matrix[source_id],
                    proposal=proposals[source_id],
                    reviews=reviews_by_source[source_id],
                    semantic_decision=audit_by_source.get(source_id) if source_id in blocked_ids else None,
                ),
            }
            row["input_sha256"] = sha_without(row, "input_sha256")
            rows.append(row)
        inputs[slot] = rows

    files = {
        "context_packages.jsonl": jsonl_bytes(packages),
        "inputs_agent_a.jsonl": jsonl_bytes(inputs["a"]),
        "inputs_agent_b.jsonl": jsonl_bytes(inputs["b"]),
        "inputs_agent_c.jsonl": jsonl_bytes(inputs["c"]),
        "review_contract.json": contract_bytes,
        "review_output.schema.json": schema_bytes,
        "review_prompt.md": prompt_bytes,
    }
    manifest = _manifest_payload(
        selected_ids=[package["source_id"] for package in packages],
        packages=packages,
        feature_cases=feature_cases,
        inputs=inputs,
        files=files,
        selection_classes=selection_classes,
    )
    files["manifest.json"] = json_bytes(manifest)
    return Round7ContextBundle(packages, inputs, contract, schema, prompt, manifest, files)


def _walk_keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return {str(key) for key in value} | {
            key for item in value.values() for key in _walk_keys(item)
        }
    if isinstance(value, list):
        return {key for item in value for key in _walk_keys(item)}
    return set()


def _validate_bundle(bundle: Round7ContextBundle) -> None:
    _require(len(bundle.packages) == EXPECTED_SOURCE_COUNT, "Round7 package count mismatch")
    package_ids = [package["source_id"] for package in bundle.packages]
    _require(len(package_ids) == len(set(package_ids)), "duplicate Round7 source IDs")
    _require(bundle.manifest["selected_source_ids"] == package_ids, "manifest selected IDs drift")
    _require(bundle.manifest["manifest_sha256"] == sha_without(bundle.manifest, "manifest_sha256"), "manifest self-hash mismatch")
    _require(bundle.manifest["selection_breakdown"] == {
        "proposal_hold_2_to_1": EXPECTED_PROPOSAL_HOLD_COUNT,
        "semantic_blocked": EXPECTED_SEMANTIC_BLOCKED_COUNT,
    }, "selection_class counts drift")
    _require(bundle.manifest["target_role_counts"] == EXPECTED_TARGET_ROLE_COUNTS, "target role counts drift")
    _require(bundle.manifest["open_cell_count"] == EXPECTED_OPEN_CELL_COUNT, "open cell count drift")
    for package in bundle.packages:
        _require(package["package_sha256"] == sha_without(package, "package_sha256"), f"package hash mismatch: {package['source_id']}")
        _require(package["open_feature_ids"] == list(FEATURE_IDS), f"features not fully reopened: {package['source_id']}")
    for slot in REVIEWER_SLOTS:
        rows = bundle.inputs[slot]
        _require(len(rows) == EXPECTED_SOURCE_COUNT, f"input count mismatch for slot {slot}")
        _require([row["source_id"] for row in rows] == package_ids, f"input source order mismatch for slot {slot}")
        for row in rows:
            _require(row["input_sha256"] == sha_without(row, "input_sha256"), f"input hash mismatch: {row['source_id']}/{slot}")
            _require(row["open_feature_ids"] == list(FEATURE_IDS), f"input does not reopen all features: {row['source_id']}/{slot}")
            forbidden = {key for key in _walk_keys(row["prior_packet"]) if "round3" in key.lower() or "round4" in key.lower()}
            _require(not forbidden, f"prior packet contains old round labels: {sorted(forbidden)}")
    expected_outputs = {
        "context_packages": {"path": "context_packages.jsonl", "count": len(bundle.packages), "sha256": sha256_bytes(bundle.files["context_packages.jsonl"])},
        "review_contract": {"path": "review_contract.json", "sha256": sha256_bytes(bundle.files["review_contract.json"])},
        "review_output_schema": {"path": "review_output.schema.json", "sha256": sha256_bytes(bundle.files["review_output.schema.json"])},
        "review_prompt": {"path": "review_prompt.md", "sha256": sha256_bytes(bundle.files["review_prompt.md"])},
        "reviewer_inputs": {
            slot: {
                "path": f"inputs_agent_{slot}.jsonl",
                "count": len(bundle.inputs[slot]),
                "perspective": PERSPECTIVES[slot]["id"],
                "sha256": sha256_bytes(bundle.files[f"inputs_agent_{slot}.jsonl"]),
            }
            for slot in REVIEWER_SLOTS
        },
    }
    _require(bundle.manifest["outputs"] == expected_outputs, "manifest output hashes drift")


def build_round7_context_artifacts(root: str | Path, output_dir: str | Path | None = None) -> dict[str, Any]:
    root_path = Path(root).resolve()
    out = (root_path / (output_dir or DEFAULT_OUTPUT)).resolve()
    bundle = _build_bundle(root_path)
    _validate_bundle(bundle)
    for name, content in bundle.files.items():
        _write_atomic(out / name, content)
    validate_round7_context_artifacts(root_path, out)
    return {
        "status": "built",
        "source_count": len(bundle.packages),
        "open_cell_count": len(bundle.packages) * len(FEATURE_IDS),
        "selection_breakdown": bundle.manifest["selection_breakdown"],
        "target_role_counts": bundle.manifest["target_role_counts"],
        "manifest_sha256": bundle.manifest["manifest_sha256"],
        "output_hashes": {name: sha256_file(out / name) for name in bundle.files},
    }


def validate_round7_context_artifacts(root: str | Path, output_dir: str | Path | None = None) -> dict[str, Any]:
    root_path = Path(root).resolve()
    out = (root_path / (output_dir or DEFAULT_OUTPUT)).resolve()
    bundle = _build_bundle(root_path)
    _validate_bundle(bundle)
    for name, expected in bundle.files.items():
        path = out / name
        _require(path.is_file(), f"missing Round7 artifact: {name}")
        actual = path.read_bytes()
        _require(actual == expected, f"Round7 artifact failed deterministic validation: {name}")
    _verify_context_output_pins(out)
    return {
        "status": "validated",
        "source_count": len(bundle.packages),
        "open_cell_count": len(bundle.packages) * len(FEATURE_IDS),
        "selection_breakdown": bundle.manifest["selection_breakdown"],
        "target_role_counts": bundle.manifest["target_role_counts"],
        "manifest_sha256": bundle.manifest["manifest_sha256"],
        "output_hashes": {name: sha256_file(out / name) for name in bundle.files},
    }


def _review_rows(path: Path) -> list[dict[str, Any]]:
    _require(path.is_file(), f"missing Round7 reviews: {path}")
    return read_jsonl(path)


def aggregate_round7_reviews(
    root: str | Path,
    output_dir: str | Path | None = None,
    reviews_dir: str | Path | None = None,
    *,
    enforce_review_pins: bool = True,
) -> dict[str, Any]:
    """Validate future Round7 reviews and return an in-memory aggregation.

    This foundation deliberately writes no feature matrix, proposal ledger or
    final adjudication. A later versioned aggregator must add output pins.
    """
    root_path = Path(root).resolve()
    out = (root_path / (output_dir or DEFAULT_OUTPUT)).resolve()
    reviews_path = (root_path / (reviews_dir or out / "reviews")).resolve()
    validate_round7_context_artifacts(root_path, out)
    if enforce_review_pins:
        _verify_review_pins(reviews_path)
    packages = _index_by_source(read_jsonl(out / "context_packages.jsonl"), "Round7 packages")
    _require(tuple(packages) == EXPECTED_SOURCE_IDS, "pinned Round7 source ID order drift")
    inputs_by_slot = {
        slot: _index_by_source(read_jsonl(out / f"inputs_agent_{slot}.jsonl"), f"Round7 input {slot}")
        for slot in REVIEWER_SLOTS
    }
    prompt_sha = sha256_file(out / "review_prompt.md")
    contract = read_json(out / "review_contract.json")
    features = _feature_cases(contract)
    features_by_id = {feature["feature_id"]: feature for feature in features}
    source_texts: dict[str, str] = {}
    reviews: dict[str, dict[str, dict[str, Any]]] = {}
    invalid: list[dict[str, Any]] = []
    for slot in REVIEWER_SLOTS:
        rows = _review_rows(reviews_path / f"reviews_agent_{slot}.jsonl")
        _require(len(rows) == EXPECTED_SOURCE_COUNT, f"review count mismatch for {slot}")
        for row in rows:
            try:
                _exact_keys(row, REVIEW_FIELDS, f"review {slot}")
                source_id = row["source_id"]
                _require(source_id in packages, f"unknown review source: {source_id}")
                _require(row["reviewer_slot"] == slot, f"review slot mismatch: {source_id}")
                input_row = inputs_by_slot[slot][source_id]
                _require(row["input_sha256"] == input_row["input_sha256"], f"review input hash mismatch: {source_id}/{slot}")
                _require(row["package_sha256"] == packages[source_id]["package_sha256"], f"review package hash mismatch: {source_id}/{slot}")
                _require(row["prompt_sha256"] == prompt_sha, f"review prompt hash mismatch: {source_id}/{slot}")
                _require(row["target_binding"] in TARGET_BINDINGS, f"invalid target binding: {source_id}/{slot}")
                tier = row["tier_used"]
                _require(tier in TIERS, f"invalid tier: {source_id}/{slot}")
                package = packages[source_id]
                source_file = root_path / "data" / "theory" / "PoL" / package["source_file"]
                if source_id not in source_texts:
                    _require(source_file.is_file(), f"missing source file for {source_id}")
                    source_text = source_file.read_text(encoding="utf-8")
                    _require(sha256_text(source_text) == package["source_file_sha256"], f"source file hash mismatch: {source_id}")
                    source_texts[source_id] = source_text
                _require(isinstance(row["model_version"], str) and row["model_version"], f"model_version missing: {source_id}/{slot}")
                _require(isinstance(row["runtime_context_id"], str) and row["runtime_context_id"], f"runtime_context_id missing: {source_id}/{slot}")
                decisions = row["cell_decisions"]
                _require(isinstance(decisions, list) and len(decisions) == len(FEATURE_IDS), f"review must contain seven decisions: {source_id}/{slot}")
                _require([item.get("feature_id") for item in decisions] == list(FEATURE_IDS), f"decision feature order mismatch: {source_id}/{slot}")
                for decision in decisions:
                    _exact_keys(decision, DECISION_FIELDS, f"decision {source_id}/{slot}")
                    feature = features_by_id[decision["feature_id"]]
                    verdict = decision["verdict"]
                    _require(verdict in VERDICTS, f"invalid verdict: {source_id}/{slot}/{decision['feature_id']}")
                    _require(decision["required_facts"] == feature["required_facts"], f"required facts drift: {source_id}/{slot}/{decision['feature_id']}")
                    _require(isinstance(decision["missing_required_facts"], list), f"missing facts must be array: {source_id}/{slot}")
                    _require(isinstance(decision["rationale"], str) and 1 <= len(decision["rationale"]) <= 1200, f"invalid rationale: {source_id}/{slot}")
                    _require(decision["exception_scope"] is None or isinstance(decision["exception_scope"], str), f"invalid exception scope: {source_id}/{slot}")
                    evidence = decision["evidence"]
                    _require(isinstance(evidence, list), f"evidence must be array: {source_id}/{slot}")
                    if verdict in {"supported", "ambiguous"}:
                        _require(bool(evidence), f"{verdict} verdict requires exact evidence: {source_id}/{slot}/{decision['feature_id']}")
                    if verdict == "not_supported":
                        _require(
                            not evidence,
                            f"not_supported verdict must not carry evidence: {source_id}/{slot}",
                        )
                        _require(bool(decision["missing_required_facts"]), f"not_supported verdict requires missing facts: {source_id}/{slot}")
                    if verdict == "supported":
                        _require(not decision["missing_required_facts"], f"supported verdict has missing facts: {source_id}/{slot}")
                    scopes: set[str] = set()
                    for index, item in enumerate(evidence):
                        try:
                            scopes.add(_validate_evidence(
                                item,
                                package=packages[source_id],
                                source_text=source_texts[source_id],
                                tier=tier,
                                label=f"{source_id}/{slot}/{decision['feature_id']} evidence[{index}]",
                            ))
                        except Round5Error as exc:
                            raise Round7Error(str(exc)) from exc
                    if verdict == "supported" and packages[source_id]["target_role"] in {"title", "lead_in"}:
                        _require("target" in scopes, f"structural target support lacks target evidence: {source_id}/{slot}/{decision['feature_id']}")
                _require(row["decision_sha256"] == sha_without(row, "decision_sha256"), f"review decision hash mismatch: {source_id}/{slot}")
                reviews.setdefault(source_id, {})[slot] = row
            except (Round5Error, KeyError, TypeError, ValueError) as exc:
                invalid.append({"reviewer_slot": slot, "source_id": row.get("source_id"), "reason": str(exc)})
    _require(not invalid, f"invalid Round7 review cells: {invalid[:3]}")
    _require(set(reviews) == set(packages), "Round7 review source coverage mismatch")

    matrix: list[dict[str, Any]] = []
    proposals: list[dict[str, Any]] = []
    for source_id in packages:
        features_out: list[dict[str, Any]] = []
        for feature in features:
            reviewer_cells = {
                slot: next(
                    item
                    for item in reviews[source_id][slot]["cell_decisions"]
                    if item["feature_id"] == feature["feature_id"]
                )
                for slot in REVIEWER_SLOTS
            }
            verdicts = [reviewer_cells[slot]["verdict"] for slot in REVIEWER_SLOTS]
            if all(item == "supported" for item in verdicts):
                final = "supported"
            elif all(item == "not_supported" for item in verdicts):
                final = "not_supported"
            else:
                final = "ambiguous"
            features_out.append({
                "feature_id": feature["feature_id"],
                "reviewer_verdicts": dict(zip(REVIEWER_SLOTS, verdicts)),
                "reviewers": copy.deepcopy(reviewer_cells),
                "consensus_verdict": final,
                "closed": final != "ambiguous",
            })
        counts = Counter(item["consensus_verdict"] for item in features_out)
        supported_feature_ids = [item["feature_id"] for item in features_out if item["consensus_verdict"] == "supported"]
        not_supported_feature_ids = [item["feature_id"] for item in features_out if item["consensus_verdict"] == "not_supported"]
        ambiguous_feature_ids = [item["feature_id"] for item in features_out if item["consensus_verdict"] == "ambiguous"]
        all_features_closed = not ambiguous_feature_ids
        matrix_row = {
            "schema": "pol2-round7-feature-matrix-v1",
            "round": "7",
            "source_id": source_id,
            "target_role": packages[source_id]["target_role"],
            "selection_class": packages[source_id]["selection_class"],
            "features": features_out,
            "counts": {
                "ambiguous": counts["ambiguous"],
                "not_supported": counts["not_supported"],
                "supported": counts["supported"],
            },
            "supported_feature_ids": supported_feature_ids,
            "not_supported_feature_ids": not_supported_feature_ids,
            "ambiguous_feature_ids": ambiguous_feature_ids,
            "all_features_closed": all_features_closed,
        }
        matrix_row["matrix_row_sha256"] = sha_without(matrix_row, "matrix_row_sha256")
        matrix.append(matrix_row)

        if all_features_closed and not supported_feature_ids:
            status = "eligible_not_feature_with_reason"
            candidate_feature_ids: list[str] = []
            reason = "all_seven_features_closed_without_support"
        elif all_features_closed and supported_feature_ids:
            status = "eligible_candidate"
            candidate_feature_ids = supported_feature_ids
            reason = "all_seven_features_closed_with_support"
        else:
            status = "remain_hold"
            candidate_feature_ids = []
            reason = "at_least_one_feature_ambiguous"
        proposal = {
            "schema": "pol2-round7-source-proposal-v1",
            "round": "7",
            "source_id": source_id,
            "target_role": packages[source_id]["target_role"],
            "selection_class": packages[source_id]["selection_class"],
            "status": status,
            "eligible": status != "remain_hold",
            "candidate_feature_ids": candidate_feature_ids,
            "supported_feature_ids": supported_feature_ids,
            "not_supported_feature_ids": not_supported_feature_ids,
            "ambiguous_feature_ids": ambiguous_feature_ids,
            "reason": reason,
            "feature_matrix_row_sha256": matrix_row["matrix_row_sha256"],
        }
        proposal["proposal_sha256"] = sha_without(proposal, "proposal_sha256")
        proposals.append(proposal)

    consensus_counts = Counter(
        feature["consensus_verdict"]
        for row in matrix
        for feature in row["features"]
    )
    proposal_counts = Counter(row["status"] for row in proposals)
    candidate_features = {
        row["source_id"]: tuple(row["candidate_feature_ids"])
        for row in proposals
        if row["status"] == "eligible_candidate"
    }
    if enforce_review_pins:
        _require(dict(sorted(consensus_counts.items())) == EXPECTED_CONSENSUS_COUNTS, "pinned Round7 consensus counts drift")
        _require(dict(sorted(proposal_counts.items())) == EXPECTED_PROPOSAL_COUNTS, "pinned Round7 proposal counts drift")
        _require(candidate_features == EXPECTED_CANDIDATE_FEATURE_IDS, "pinned Round7 candidate feature set drift")
    return {
        "validation": {
            "source_count": len(packages),
            "reviewer_count": len(REVIEWER_SLOTS),
            "cell_count": len(packages) * len(FEATURE_IDS),
            "valid_cell_count": len(packages) * len(FEATURE_IDS),
            "invalid_cell_count": 0,
            "decision_hash_scope": UNIFIED_DECISION_HASH_SCOPE,
            "prompt_sha256": prompt_sha,
            "review_files": {
                slot: {
                    "path": f"reviews/reviews_agent_{slot}.jsonl",
                    "sha256": sha256_file(reviews_path / f"reviews_agent_{slot}.jsonl"),
                }
                for slot in REVIEWER_SLOTS
            },
            "reviewer_verdict_counts": {
                slot: dict(sorted(Counter(
                    decision["verdict"]
                    for row in reviews.values()
                    for decision in row[slot]["cell_decisions"]
                ).items()))
                for slot in REVIEWER_SLOTS
            },
            "consensus_verdict_counts": dict(sorted(consensus_counts.items())),
            "source_proposal_counts": dict(sorted(proposal_counts.items())),
            "closed_source_count": sum(row["all_features_closed"] for row in matrix),
            "candidate_feature_ids": candidate_features,
        },
        "feature_matrix": matrix,
        "source_proposals": proposals,
        "writes_performed": False,
    }


def validate_round7_reviews(
    root: str | Path,
    output_dir: str | Path | None = None,
    reviews_dir: str | Path | None = None,
    *,
    enforce_review_pins: bool = True,
) -> dict[str, Any]:
    return aggregate_round7_reviews(
        root,
        output_dir,
        reviews_dir,
        enforce_review_pins=enforce_review_pins,
    )["validation"]


ROUND7_AGGREGATION_FILES = (
    "round7_feature_matrix.jsonl",
    "round7_source_proposals.jsonl",
    "round7_review_validation.json",
)


def _build_round7_aggregation_files(
    root: Path,
    output_dir: Path,
    reviews_dir: Path,
) -> tuple[dict[str, bytes], dict[str, Any]]:
    aggregate = aggregate_round7_reviews(
        root,
        output_dir,
        reviews_dir,
        enforce_review_pins=True,
    )
    matrix_bytes = jsonl_bytes(aggregate["feature_matrix"])
    proposal_bytes = jsonl_bytes(aggregate["source_proposals"])
    context_hashes = {
        name: {
            "path": name,
            "sha256": sha256_file(output_dir / name),
        }
        for name in FROZEN_ROUND7_CONTEXT_OUTPUT_HASHES
    }
    review_files = aggregate["validation"]["review_files"]
    ledger = {
        "schema": "pol2-round7-review-validation-v1",
        "version": "pol2-round7-aggregation-v1",
        "round": "7",
        "selected_source_ids": list(EXPECTED_SOURCE_IDS),
        "source_count": aggregate["validation"]["source_count"],
        "reviewer_count": aggregate["validation"]["reviewer_count"],
        "cell_count": aggregate["validation"]["cell_count"],
        "valid_cell_count": aggregate["validation"]["valid_cell_count"],
        "invalid_cell_count": aggregate["validation"]["invalid_cell_count"],
        "decision_hash_scope": aggregate["validation"]["decision_hash_scope"],
        "prompt_sha256": aggregate["validation"]["prompt_sha256"],
        "review_files": review_files,
        "reviewer_verdict_counts": aggregate["validation"]["reviewer_verdict_counts"],
        "consensus_verdict_counts": aggregate["validation"]["consensus_verdict_counts"],
        "source_proposal_counts": aggregate["validation"]["source_proposal_counts"],
        "closed_source_count": aggregate["validation"]["closed_source_count"],
        "candidate_feature_ids": {
            source_id: list(feature_ids)
            for source_id, feature_ids in aggregate["validation"]["candidate_feature_ids"].items()
        },
        "context_hashes": context_hashes,
        "rule_input_hashes": {
            path: {"path": path, "sha256": digest}
            for path, digest in FROZEN_RULE_INPUT_HASHES.items()
        },
        "upstream_inputs": {
            key: {
                "path": path,
                "sha256": digest,
                **(
                    {"internal_sha256": FROZEN_INTERNAL_HASHES[key]}
                    if key in FROZEN_INTERNAL_HASHES
                    else {}
                ),
            }
            for key, (path, digest) in FROZEN_INPUT_HASHES.items()
        },
        "output_hashes": {
            "round7_feature_matrix.jsonl": {
                "path": "round7_feature_matrix.jsonl",
                "count": len(aggregate["feature_matrix"]),
                "sha256": sha256_bytes(matrix_bytes),
            },
            "round7_source_proposals.jsonl": {
                "path": "round7_source_proposals.jsonl",
                "count": len(aggregate["source_proposals"]),
                "sha256": sha256_bytes(proposal_bytes),
            },
        },
        "policy": {
            "finalizer_started": False,
            "semantic_audit_started": False,
            "semantic_audit_output_written": False,
            "reviewer_answers_regenerated": False,
            "pinned_reviewer_answers_only": True,
        },
    }
    ledger["ledger_sha256"] = sha_without(ledger, "ledger_sha256")
    files = {
        "round7_feature_matrix.jsonl": matrix_bytes,
        "round7_source_proposals.jsonl": proposal_bytes,
        "round7_review_validation.json": json_bytes(ledger),
    }
    return files, aggregate


def _verify_round7_output_pins(output_dir: Path) -> None:
    for name, expected in FROZEN_ROUND7_AGGREGATION_OUTPUT_HASHES.items():
        if expected == "__PENDING__":
            continue
        path = output_dir / name
        _require(path.is_file(), f"missing pinned Round7 aggregation output: {name}")
        actual = sha256_file(path)
        _require(
            actual == expected,
            f"frozen Round7 aggregation output hash mismatch: {name} expected={expected} actual={actual}",
        )


def write_round7_aggregation_artifacts(
    root: str | Path,
    output_dir: str | Path | None = None,
    reviews_dir: str | Path | None = None,
) -> dict[str, Any]:
    root_path = Path(root).resolve()
    out = (root_path / (output_dir or DEFAULT_OUTPUT)).resolve()
    reviews_path = (root_path / (reviews_dir or out / "reviews")).resolve()
    validate_round7_context_artifacts(root_path, out)
    _verify_review_pins(reviews_path)
    files, _aggregate = _build_round7_aggregation_files(root_path, out, reviews_path)
    for name, content in files.items():
        expected = FROZEN_ROUND7_AGGREGATION_OUTPUT_HASHES[name]
        if expected != "__PENDING__":
            actual = sha256_bytes(content)
            _require(
                actual == expected,
                f"Round7 aggregation output drift before write: {name} expected={expected} actual={actual}",
            )
    for name, content in files.items():
        _write_atomic(out / name, content)
    return validate_round7_aggregation_artifacts(root_path, out, reviews_path)


def validate_round7_aggregation_artifacts(
    root: str | Path,
    output_dir: str | Path | None = None,
    reviews_dir: str | Path | None = None,
) -> dict[str, Any]:
    root_path = Path(root).resolve()
    out = (root_path / (output_dir or DEFAULT_OUTPUT)).resolve()
    reviews_path = (root_path / (reviews_dir or out / "reviews")).resolve()
    validate_round7_context_artifacts(root_path, out)
    _verify_review_pins(reviews_path)
    expected_files, aggregate = _build_round7_aggregation_files(root_path, out, reviews_path)
    for name, expected in expected_files.items():
        path = out / name
        _require(path.is_file(), f"missing Round7 aggregation artifact: {name}")
        _require(
            path.read_bytes() == expected,
            f"Round7 aggregation artifact failed deterministic validation: {name}",
        )
    _verify_round7_output_pins(out)
    ledger = read_json(out / "round7_review_validation.json")
    _require(
        ledger.get("ledger_sha256") == sha_without(ledger, "ledger_sha256"),
        "Round7 validation ledger self-hash mismatch",
    )
    return {
        "status": "validated",
        "source_count": aggregate["validation"]["source_count"],
        "cell_count": aggregate["validation"]["cell_count"],
        "consensus_verdict_counts": aggregate["validation"]["consensus_verdict_counts"],
        "source_proposal_counts": aggregate["validation"]["source_proposal_counts"],
        "closed_source_count": aggregate["validation"]["closed_source_count"],
        "candidate_feature_ids": {
            source_id: list(feature_ids)
            for source_id, feature_ids in aggregate["validation"]["candidate_feature_ids"].items()
        },
        "ledger_sha256": ledger["ledger_sha256"],
        "output_hashes": {
            name: sha256_file(out / name)
            for name in ROUND7_AGGREGATION_FILES
        },
    }
