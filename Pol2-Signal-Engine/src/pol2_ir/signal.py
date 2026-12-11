from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .proof import case_type_proof_complete, relation_feature_proof_complete


SIMPLE_STRATEGY_ACTIONS = {
    "love2_signal": "pass",
    "neutral": "pass",
    "absent": "pass_with_note",
    "unknown": "review",
    "not_covered": "review",
    "hate2_signal": "block",
}

ACTION_SEVERITY = {
    "pass": 0,
    "pass_with_note": 1,
    "not_covered": 2,
    "review": 3,
    "block": 4,
}


class StrategyRelaxationError(ValueError):
    pass


class EffectiveActionReasonRequired(ValueError):
    pass


@dataclass(frozen=True)
class EffectiveActionContract:
    policy_action: str | None
    strategy_action: str | None
    hard_boundary_action: str | None
    effective_action: str | None
    strategy_delta_reason: str | None
    hard_boundary_reason: str | None
    strategy_stricter: bool
    strategy_relaxed_policy: bool

    def to_payload(self) -> dict[str, Any]:
        return {
            "policy_action": self.policy_action,
            "strategy_action": self.strategy_action,
            "hard_boundary_action": self.hard_boundary_action,
            "effective_action": self.effective_action,
            "strategy_delta_reason": self.strategy_delta_reason,
            "hard_boundary_reason": self.hard_boundary_reason,
            "strategy_stricter": self.strategy_stricter,
            "strategy_relaxed_policy": self.strategy_relaxed_policy,
        }


def action_severity(action: str) -> int:
    if action not in ACTION_SEVERITY:
        raise ValueError(f"unknown action: {action}")
    return ACTION_SEVERITY[action]


def max_effective_action(*actions: str | None) -> str | None:
    values = [str(action) for action in actions if action is not None]
    if not values:
        return None
    return max(values, key=action_severity)


def resolve_effective_action(
    policy_action: str,
    strategy_action: str,
    *,
    hard_boundary_action: str | None = None,
    strategy_reason: str | None = None,
    hard_boundary_reason: str | None = None,
) -> EffectiveActionContract:
    policy_severity = action_severity(policy_action)
    strategy_severity = action_severity(strategy_action)
    strategy_relaxed = strategy_severity < policy_severity
    if strategy_relaxed:
        raise StrategyRelaxationError(
            f"strategy action {strategy_action} relaxes policy action {policy_action}"
        )
    strategy_stricter = strategy_severity > policy_severity
    if strategy_stricter and not (strategy_reason and strategy_reason.strip()):
        raise EffectiveActionReasonRequired(
            "a stricter strategy action requires strategy_reason"
        )
    if hard_boundary_action is not None:
        action_severity(hard_boundary_action)
        if action_severity(hard_boundary_action) > max(policy_severity, strategy_severity):
            if not (hard_boundary_reason and hard_boundary_reason.strip()):
                raise EffectiveActionReasonRequired(
                    "a harder hard-boundary action requires hard_boundary_reason"
                )
    effective = max_effective_action(
        policy_action,
        strategy_action,
        hard_boundary_action,
    )
    return EffectiveActionContract(
        policy_action=policy_action,
        strategy_action=strategy_action,
        hard_boundary_action=hard_boundary_action,
        effective_action=effective,
        strategy_delta_reason=strategy_reason,
        hard_boundary_reason=hard_boundary_reason,
        strategy_stricter=strategy_stricter,
        strategy_relaxed_policy=False,
    )


def aggregate_effective_actions(actions: list[str]) -> str | None:
    return max_effective_action(*actions)


def _signal_reason(
    signal: str,
    coverage_state: str,
    findings: list[str],
    context: str,
) -> str:
    if coverage_state == "not_covered":
        return "not_covered"
    if context == "unknown":
        return "context_unknown"
    if signal == "neutral":
        return "not_in_pol2_scope"
    if signal == "love2_signal":
        return "love2_supported"
    if signal == "absent":
        return "absent_with_note"
    if signal == "hate2_signal":
        return "hate2_signal"
    if coverage_state == "partially_covered":
        return "policy_review"
    if "mixed_evidence" in findings:
        return "mixed_evidence"
    return "insufficient_relation_evidence"


def _relation_feature_proof_complete(result: Any) -> bool:
    return any(
        relation_feature_proof_complete(proof)
        for proof in getattr(result, "relation_feature_proofs", [])
    )


def _case_type_proof_complete(proof: Any) -> bool:
    return case_type_proof_complete(proof)


def _coverage_proof_complete(result: Any) -> bool:
    coverage_decision = getattr(result, "coverage_decision", None)
    return bool(getattr(coverage_decision, "proof_complete", False))


def _coverage_reason(result: Any) -> str:
    coverage_decision = getattr(result, "coverage_decision", None)
    reason = getattr(coverage_decision, "reason", None)
    return str(reason) if reason else "coverage_unavailable"


def build_pol2_signal(result: Any) -> dict[str, Any]:
    verdict = result.verdict
    internal_signal = str(verdict.case_type)
    coverage_state = str(verdict.coverage_state)
    relation_proof_complete = _relation_feature_proof_complete(result)
    case_proof_complete = _case_type_proof_complete(verdict.case_type_proof)
    coverage_proof_complete = _coverage_proof_complete(result)
    proof_complete = bool(
        relation_proof_complete
        and case_proof_complete
        and coverage_proof_complete
    )
    coverage_incomplete = coverage_state in {
        "partially_covered",
        "not_covered",
        "unknown",
    }
    signal = "unknown" if coverage_incomplete else internal_signal
    context = (
        str(result.decision_input.context)
        if result.decision_input is not None
        else "unknown"
    )
    if coverage_state == "not_covered":
        effective_signal = "not_covered"
    else:
        effective_signal = (
            "unknown" if context == "unknown" or coverage_incomplete else signal
        )
    reason_code = _signal_reason(
        signal,
        coverage_state,
        list(result.findings),
        context,
    )
    if internal_signal == "neutral" and reason_code == "context_unknown":
        effective_signal = "unknown"
    if not proof_complete and effective_signal not in {"unknown", "not_covered"}:
        effective_signal = "unknown"
        reason_code = "policy_review"
    return {
        "case_type": signal,
        "effective_signal": effective_signal,
        "relation_presence": str(result.relation_presence),
        "coverage_state": coverage_state,
        "reason_code": reason_code,
        "findings": list(result.findings),
        "unknown": list(verdict.unknown),
        "evidence_span_ids": list(verdict.evidence_span_ids),
        "case_type_rule_ids": list(verdict.case_type_rule_ids),
        "proof": verdict.case_type_proof,
        "proof_complete": proof_complete,
        "relation_feature_proof_complete": relation_proof_complete,
        "case_type_proof_complete": case_proof_complete,
        "coverage_proof_complete": coverage_proof_complete,
        "coverage_reason": _coverage_reason(result),
        "context": context,
        "versions": verdict.versions.model_dump(mode="json"),
    }


def build_simple_strategy(
    signal: dict[str, Any],
    *,
    policy_action: str | None = None,
    hard_boundary_action: str | None = None,
    hard_boundary_reason: str | None = None,
    strategy_reason: str | None = None,
) -> dict[str, Any]:
    effective_signal = str(signal["effective_signal"])
    proof_complete = bool(signal.get("proof_complete"))
    requested_action = (
        SIMPLE_STRATEGY_ACTIONS.get(effective_signal, "review")
        if proof_complete or effective_signal in {"unknown", "not_covered"}
        else "review"
    )
    action = requested_action
    reason_code = signal["reason_code"]
    if effective_signal not in SIMPLE_STRATEGY_ACTIONS:
        reason_code = "policy_review"
    if not proof_complete and effective_signal not in {"unknown", "not_covered"}:
        reason_code = "policy_review"
    constrained_by_policy = False
    if policy_action is not None and action_severity(action) < action_severity(policy_action):
        action = policy_action
        reason_code = "policy_floor"
        constrained_by_policy = True
    result = {
        "profile": "simple-v0",
        "source_signal": effective_signal,
        "action": action,
        "requested_action": requested_action,
        "constrained_by_policy": constrained_by_policy,
        "monitor": effective_signal == "love2_signal",
        "reason_code": reason_code,
    }
    if policy_action is not None:
        delta_reason = strategy_reason
        if delta_reason is None and action_severity(action) > action_severity(policy_action):
            delta_reason = f"signal:{reason_code}"
        contract = resolve_effective_action(
            policy_action,
            action,
            hard_boundary_action=hard_boundary_action,
            strategy_reason=delta_reason,
            hard_boundary_reason=hard_boundary_reason,
        )
        result["effective_action"] = contract.effective_action
        result["effective_action_contract"] = contract.to_payload()
    return result
