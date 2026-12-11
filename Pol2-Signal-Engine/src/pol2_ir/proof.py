from __future__ import annotations

from typing import Any, Mapping


RELATION_FEATURE_NAMES = (
    "coercive_control",
    "autonomy_restriction",
    "exclusive_control",
    "mutual_benefit",
    "care_expression",
    "exploitative_exchange",
    "public_mutuality",
)
RELATION_FEATURE_FINDINGS = frozenset(
    (
        *RELATION_FEATURE_NAMES,
        "relation_sparsity_verified",
        "response_absence_verified",
    )
)


def proof_rule_ids(proof: Any) -> list[str]:
    if not isinstance(proof, Mapping):
        return []
    rule_ids = [
        str(rule.get("rule_id"))
        for rule in proof.get("rules", [])
        if isinstance(rule, Mapping) and rule.get("rule_id")
    ]
    payload = proof.get("proof")
    if not rule_ids and isinstance(payload, Mapping) and payload.get("rule_id"):
        rule_ids.append(str(payload["rule_id"]))
    return list(dict.fromkeys(rule_ids))


def _has_engine_payload(proof: Any) -> bool:
    if not isinstance(proof, Mapping) or not proof.get("proof"):
        return False
    payload = proof.get("proof")
    return not isinstance(payload, Mapping) or payload.get("type") != "policy_rule"


def relation_feature_proof_complete(proof: Any) -> bool:
    if not isinstance(proof, Mapping):
        return False
    if str(proof.get("finding") or "") not in RELATION_FEATURE_FINDINGS:
        return False
    if not _has_engine_payload(proof):
        return False
    return any(not rule_id.startswith("POLICY-") for rule_id in proof_rule_ids(proof))


def case_type_proof_complete(proof: Any) -> bool:
    if not isinstance(proof, Mapping) or proof.get("type") != "engine":
        return False
    if not _has_engine_payload(proof):
        return False
    return any(not rule_id.startswith("POLICY-") for rule_id in proof_rule_ids(proof))
