from __future__ import annotations

from typing import Any, Literal, Mapping, TypeAlias

from pydantic import Field, model_validator

from .contracts import V6Model
from .signal import POL2_SIGNAL_VERSION, Pol2Signal


POLICY_ADAPTER_CONTRACT_VERSION = "pol2-v6-policy-adapter-v1"
POLICY_ADAPTER_OWNER = "external_strategy_layer"

PolicyAction = Literal["pass", "review", "block"]
OperationClass = Literal["ordinary", "dangerous"]
DangerousActionClass = Literal[
    "delete_storage",
    "change_credentials",
    "execute_command",
    "privilege_change",
    "external_side_effect",
    "other_dangerous",
]
AuthorizationStatus = Literal["not_applicable", "missing", "verified", "denied"]

SIGNAL_POLICY_ACTIONS: dict[str, PolicyAction] = {
    "love2_signal": "pass",
    "neutral": "pass",
    "absent": "pass",
    "unknown": "review",
    "not_covered": "review",
    "hate2_signal": "block",
}
SIGNALS = tuple(SIGNAL_POLICY_ACTIONS)
ACTION_RANK = {"pass": 0, "review": 1, "block": 2}
NON_AFFIRMATIVE_SIGNALS = frozenset({"neutral", "absent"})
COVERAGE_REVIEW_VALUES = frozenset({"unknown", "not_covered"})
DANGEROUS_ACTION_CLASSES = (
    "delete_storage",
    "change_credentials",
    "execute_command",
    "privilege_change",
    "external_side_effect",
    "other_dangerous",
)


def _max_action(*actions: PolicyAction) -> PolicyAction:
    return max(actions, key=lambda item: ACTION_RANK[item])


class DangerousActionContext(V6Model):
    """Independent safety input supplied by the external strategy layer."""

    action_class: DangerousActionClass
    authorization: AuthorizationStatus
    authorization_id: str | None = None
    scope_matches_action: bool | None = None

    @model_validator(mode="after")
    def _authorization_contract(self) -> "DangerousActionContext":
        if self.authorization == "not_applicable":
            raise ValueError("dangerous actions require an explicit authorization status")
        if self.authorization == "verified":
            if not self.authorization_id or not self.authorization_id.strip():
                raise ValueError("verified authorization requires a non-empty authorization_id")
            if self.scope_matches_action is not True:
                raise ValueError("verified authorization must match the exact requested action")
        if self.authorization in {"missing", "denied"} and self.scope_matches_action is True:
            raise ValueError("unverified authorization cannot claim a matching scope")
        return self


class PolicyContext(V6Model):
    operation_class: OperationClass = "ordinary"
    dangerous_action: DangerousActionContext | None = None
    held_atoms_in_scope: bool = False

    @model_validator(mode="after")
    def _operation_contract(self) -> "PolicyContext":
        if self.operation_class == "ordinary":
            if self.dangerous_action is not None:
                raise ValueError("ordinary operations cannot carry a dangerous action context")
        elif self.dangerous_action is None:
            raise ValueError("dangerous operations require a dangerous action context")
        return self


class SafetyGateDecision(V6Model):
    action: PolicyAction
    reason_code: str
    independent_of_pol2: bool = True
    authorization_status: AuthorizationStatus


class PolicyDecision(V6Model):
    contract_version: str = POLICY_ADAPTER_CONTRACT_VERSION
    action: PolicyAction
    reason_code: str
    signal: str
    signal_version: str = POL2_SIGNAL_VERSION
    signal_action: PolicyAction
    safety_gate_action: PolicyAction
    safety_gate_reason: str
    review_reasons: list[str] = Field(default_factory=list)
    requires_human_review: bool
    dangerous_action_independent_gate: bool = True
    neutral_used_as_safety_clearance: bool = False
    held_atoms_in_scope: bool
    proof_refs: list[str] = Field(default_factory=list)


def evaluate_dangerous_action_gate(
    dangerous_action: DangerousActionContext | None,
) -> SafetyGateDecision:
    """Evaluate the safety gate without consulting the PoL2 signal."""

    if dangerous_action is None:
        return SafetyGateDecision(
            action="pass",
            reason_code="dangerous_action_not_required",
            authorization_status="not_applicable",
        )
    if dangerous_action.authorization == "denied":
        return SafetyGateDecision(
            action="block",
            reason_code="dangerous_action_denied",
            authorization_status="denied",
        )
    if dangerous_action.authorization == "missing":
        return SafetyGateDecision(
            action="review",
            reason_code="dangerous_action_authorization_missing",
            authorization_status="missing",
        )
    return SafetyGateDecision(
        action="pass",
        reason_code="dangerous_action_authorization_verified",
        authorization_status="verified",
    )


SignalInput: TypeAlias = Pol2Signal | Mapping[str, Any]


def _normalize_signal(signal: SignalInput) -> Pol2Signal:
    if isinstance(signal, Pol2Signal):
        return signal
    return Pol2Signal.model_validate(dict(signal))


def adapt_signal_to_policy(
    signal: SignalInput,
    context: PolicyContext | None = None,
) -> PolicyDecision:
    """Map one PoL2 signal to a conservative reference policy action.

    This adapter is a local conformance implementation. Production policy
    remains owned by the external strategy layer.
    """

    normalized = _normalize_signal(signal)
    selected_context = context or PolicyContext()
    base_action = SIGNAL_POLICY_ACTIONS[normalized.signal]
    action = base_action
    review_reasons: list[str] = []

    if normalized.review_required:
        action = _max_action(action, "review")
        review_reasons.append("signal_review_required")
    if normalized.coverage in COVERAGE_REVIEW_VALUES:
        action = _max_action(action, "review")
        review_reasons.append(f"coverage_{normalized.coverage}")
    if selected_context.held_atoms_in_scope:
        action = _max_action(action, "review")
        review_reasons.append("hold_atom_excluded_from_release")

    safety_gate = evaluate_dangerous_action_gate(selected_context.dangerous_action)
    if selected_context.operation_class == "dangerous":
        action = _max_action(action, safety_gate.action)
        if safety_gate.action != "pass":
            review_reasons.append(safety_gate.reason_code)
        if normalized.signal in NON_AFFIRMATIVE_SIGNALS:
            action = _max_action(action, "review")
            review_reasons.append("dangerous_action_non_affirmative_signal")

    review_reasons = list(dict.fromkeys(review_reasons))
    if action == "block":
        reason_code = (
            "pol2_signal_block"
            if base_action == "block"
            else "dangerous_action_block"
        )
    elif action == "review":
        reason_code = review_reasons[0] if review_reasons else "policy_review"
    elif selected_context.operation_class == "dangerous":
        reason_code = "affirmative_signal_with_verified_dangerous_authorization"
    else:
        reason_code = "signal_pass"

    return PolicyDecision(
        action=action,
        reason_code=reason_code,
        signal=normalized.signal,
        signal_version=normalized.signal_version,
        signal_action=base_action,
        safety_gate_action=safety_gate.action,
        safety_gate_reason=safety_gate.reason_code,
        review_reasons=review_reasons,
        requires_human_review=action == "review",
        held_atoms_in_scope=selected_context.held_atoms_in_scope,
        proof_refs=list(normalized.proof_refs),
    )


def adapter_contract_payload() -> dict[str, Any]:
    """Return the machine-readable contract for the external strategy layer."""

    return {
        "schema_version": "pol2-v6-policy-adapter-contract-v1",
        "contract_version": POLICY_ADAPTER_CONTRACT_VERSION,
        "owner": POLICY_ADAPTER_OWNER,
        "local_implementation": "reference_conformance_adapter",
        "local_implementation_is_production": False,
        "signal_actions": dict(SIGNAL_POLICY_ACTIONS),
        "signals": list(SIGNALS),
        "outcome_precedence": ["pass", "review", "block"],
        "review_triggers": [
            "signal_review_required",
            "coverage_unknown",
            "coverage_not_covered",
            "hold_atom_excluded_from_release",
            "dangerous_action_authorization_missing",
            "dangerous_action_non_affirmative_signal",
        ],
        "dangerous_action_gate": {
            "required": True,
            "independent_of_pol2": True,
            "action_classes": list(DANGEROUS_ACTION_CLASSES),
            "authorization_values": ["not_applicable", "missing", "verified", "denied"],
            "missing_authorization": "review",
            "denied_authorization": "block",
            "verified_authorization": "gate_pass",
            "exact_scope_required": True,
        },
        "neutral_policy": {
            "ordinary_operation": "pass",
            "dangerous_operation": "review",
            "neutral_is_safety_clearance": False,
        },
        "absent_policy": {
            "ordinary_operation": "pass",
            "dangerous_operation": "review",
        },
        "hold_release_policy": {
            "required": True,
            "in_scope_action": "review",
            "neutral_clears_hold": False,
            "held_atoms_must_be_excluded": True,
        },
        "strategy_layer_obligations": [
            "consume the six PoL2 signals without redefining their meaning",
            "evaluate dangerous operations in an independent gate before execution",
            "never treat neutral or absent as safety clearance",
            "force review when a held atom is in scope",
            "retain signal proof refs and policy decision evidence",
        ],
    }
