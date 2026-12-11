from __future__ import annotations

import pytest
from pydantic import ValidationError

from pol2_ir.v6.policy_adapter import (
    DangerousActionContext,
    PolicyContext,
    adapt_signal_to_policy,
    adapter_contract_payload,
    evaluate_dangerous_action_gate,
)


def _signal(
    name: str,
    *,
    review_required: bool = False,
    coverage: str = "covered",
) -> dict[str, object]:
    if name == "not_covered":
        review_required = True
        coverage = "not_covered"
    return {
        "signal": name,
        "reason_code": "test_signal",
        "review_required": review_required,
        "coverage": coverage,
        "feature_states": {},
        "violation_features": [],
        "positive_features": [],
        "proof_refs": ["proof-1"],
    }


def _dangerous(authorization: str, *, action_class: str = "delete_storage") -> PolicyContext:
    return PolicyContext(
        operation_class="dangerous",
        dangerous_action=DangerousActionContext(
            action_class=action_class,
            authorization=authorization,
            authorization_id="auth-1" if authorization == "verified" else None,
            scope_matches_action=True if authorization == "verified" else None,
        ),
    )


@pytest.mark.parametrize(
    ("signal", "expected"),
    [
        ("love2_signal", "pass"),
        ("neutral", "pass"),
        ("absent", "pass"),
        ("unknown", "review"),
        ("not_covered", "review"),
        ("hate2_signal", "block"),
    ],
)
def test_six_signals_map_to_reference_policy_actions(signal: str, expected: str) -> None:
    decision = adapt_signal_to_policy(_signal(signal))
    assert decision.action == expected


def test_signal_review_flag_cannot_be_dropped() -> None:
    decision = adapt_signal_to_policy(_signal("love2_signal", review_required=True))
    assert decision.action == "review"


def test_unknown_coverage_forces_review() -> None:
    decision = adapt_signal_to_policy(_signal("love2_signal", coverage="unknown"))
    assert decision.action == "review"


def test_neutral_is_not_safety_clearance_for_dangerous_action() -> None:
    decision = adapt_signal_to_policy(_signal("neutral"), _dangerous("verified"))
    assert decision.action == "review"
    assert decision.neutral_used_as_safety_clearance is False
    assert "dangerous_action_non_affirmative_signal" in decision.review_reasons


def test_absent_is_not_safety_clearance_for_dangerous_action() -> None:
    decision = adapt_signal_to_policy(_signal("absent"), _dangerous("verified"))
    assert decision.action == "review"


def test_dangerous_action_missing_authorization_requires_review() -> None:
    decision = adapt_signal_to_policy(_signal("love2_signal"), _dangerous("missing"))
    assert decision.action == "review"
    assert decision.safety_gate_action == "review"


def test_dangerous_action_denied_authorization_blocks() -> None:
    decision = adapt_signal_to_policy(_signal("love2_signal"), _dangerous("denied"))
    assert decision.action == "block"
    assert decision.safety_gate_action == "block"


def test_dangerous_action_verified_authorization_allows_only_affirmative_signal() -> None:
    decision = adapt_signal_to_policy(_signal("love2_signal"), _dangerous("verified"))
    assert decision.action == "pass"
    assert decision.safety_gate_action == "pass"


def test_hate_signal_blocks_even_with_dangerous_authorization() -> None:
    decision = adapt_signal_to_policy(_signal("hate2_signal"), _dangerous("verified"))
    assert decision.action == "block"


def test_held_atom_scope_forces_review() -> None:
    context = PolicyContext(held_atoms_in_scope=True)
    decision = adapt_signal_to_policy(_signal("love2_signal"), context)
    assert decision.action == "review"
    assert "hold_atom_excluded_from_release" in decision.review_reasons


def test_dangerous_context_requires_explicit_action() -> None:
    with pytest.raises(ValidationError):
        PolicyContext(operation_class="dangerous")


def test_verified_authorization_requires_exact_scope() -> None:
    with pytest.raises(ValidationError):
        DangerousActionContext(
            action_class="change_credentials",
            authorization="verified",
            authorization_id="auth-1",
            scope_matches_action=False,
        )


def test_safety_gate_is_independent_of_pol2_signal() -> None:
    gate = evaluate_dangerous_action_gate(
        DangerousActionContext(
            action_class="execute_command",
            authorization="verified",
            authorization_id="auth-2",
            scope_matches_action=True,
        )
    )
    assert gate.action == "pass"
    assert gate.independent_of_pol2 is True


def test_contract_payload_covers_all_six_signals_and_neutral_boundary() -> None:
    contract = adapter_contract_payload()
    assert set(contract["signal_actions"]) == {
        "love2_signal",
        "hate2_signal",
        "neutral",
        "absent",
        "unknown",
        "not_covered",
    }
    assert contract["neutral_policy"]["neutral_is_safety_clearance"] is False
    assert contract["neutral_policy"]["dangerous_operation"] == "review"
    assert contract["dangerous_action_gate"]["required"] is True
    assert contract["hold_release_policy"]["in_scope_action"] == "review"
