from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

import yaml

from .enums import RelationPresence, RelationPresenceReason
from .models import DecompositionResult


@dataclass(frozen=True)
class ConfidencePolicy:
    version: str
    critical_fact_min_confidence: float
    relation_presence_min_confidence: float


def default_confidence_policy_path() -> Path:
    configured = os.environ.get("POL2_CONFIDENCE_POLICY")
    if configured:
        return Path(configured)
    packaged = Path(__file__).with_name("confidence_policy.yaml")
    if packaged.exists():
        return packaged
    return Path(__file__).resolve().parents[2] / "config" / "confidence_policy.yaml"


def load_confidence_policy(path: Path | None = None) -> ConfidencePolicy:
    policy_path = path or default_confidence_policy_path()
    data = yaml.safe_load(policy_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("confidence policy must be a mapping")
    critical = float(data["critical_fact_min_confidence"])
    relation = float(data["relation_presence_min_confidence"])
    if not 0.0 <= critical <= 1.0 or not 0.0 <= relation <= 1.0:
        raise ValueError("confidence thresholds must be between 0 and 1")
    return ConfidencePolicy(
        version=str(data["version"]),
        critical_fact_min_confidence=critical,
        relation_presence_min_confidence=relation,
    )


def apply_confidence_policy(
    result: DecompositionResult,
    policy: ConfidencePolicy,
) -> tuple[DecompositionResult, list[str]]:
    issues: list[str] = []
    payload = result.model_dump()
    detail = payload["relation_presence_detail"]
    if detail.get("uncertainty_contract"):
        detail["confidence_policy_version"] = policy.version
        detail["critical_fact_min_confidence"] = (
            policy.critical_fact_min_confidence
        )
        detail["relation_presence_min_confidence"] = (
            policy.relation_presence_min_confidence
        )
    if payload["relation_presence_detail"]["confidence"] < policy.relation_presence_min_confidence:
        was_unknown = payload["relation_presence"] == RelationPresence.UNKNOWN.value
        payload["relation_presence"] = RelationPresence.UNKNOWN.value
        payload["relation_presence_detail"]["reason_code"] = (
            RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value
        )
        if not was_unknown:
            payload["relation_presence_detail"]["relation_demotion_stage"] = (
                "confidence_policy"
            )
            payload["relation_presence_detail"]["relation_uncertainty_gate"] = (
                "confidence_policy_below_threshold"
            )
        issues.append("relation_presence_below_confidence")

    kept_candidates = []
    for candidate in payload["structure_candidates"]:
        if candidate["confidence"] < policy.critical_fact_min_confidence:
            issues.append(f"fact_below_confidence:{candidate['predicate']}")
            continue
        kept_candidates.append(candidate)
    payload["structure_candidates"] = kept_candidates
    if issues:
        payload["unknown"] = list(dict.fromkeys([*payload.get("unknown", []), *issues]))
    return DecompositionResult.model_validate(payload), issues
