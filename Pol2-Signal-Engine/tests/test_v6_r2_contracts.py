from __future__ import annotations

from typing import Any, Mapping

import pytest

from pol2_ir.v6.e2e import V6Adapters, default_case_context, mock_adapters, run_v6_case
from pol2_ir.v6.observation_contracts import (
    DECISIVE_FIELD_EVIDENCE_RULES,
    MemberSetDraft,
    ObservationPass1Draft,
    ObservationPass2Draft,
)
from pol2_ir.v6.observation_normalizer import normalize_observation
from pol2_ir.v6.observation_review import (
    NotApplicableField,
    NotApplicableReason,
    UnknownField,
    UnknownReason,
)
from tests.test_v6_observation_schema import (
    CUTOFF,
    NOW,
    _context,
    _member,
    _pass1,
    _pass2,
    _segmentation,
)


def _snapshot(pass1: ObservationPass1Draft, pass2: ObservationPass2Draft, context=None):
    return normalize_observation(
        pass1,
        pass2,
        _segmentation(),
        context or _context(),
        now=NOW,
    )


_OBJECT_SLOTS = {
    "event": "speech-event",
    "proposition": "speech-prop",
    "permission_scope": "scope-1",
    "claim": "claim-1",
    "consent": "consent-1",
    "authorization": "grant-1",
    "outcome": "outcome-1",
    "condition": "condition-1",
    "edge": "edge-1",
}
_PASS2_OBJECT_TYPES = {
    "permission_scope",
    "claim",
    "consent",
    "authorization",
}


def _decision_graph_pass1() -> ObservationPass1Draft:
    payload = _pass1().model_dump(mode="json")
    payload["propositions"][0]["modality"] = "actual"
    payload["events"][0]["outcome_slots"] = ["outcome-1"]
    payload["conditions"] = [
        {
            "condition_slot": "condition-1",
            "expression": {
                "operator": "all",
                "terms": [
                    {
                        "term_kind": "literal",
                        "value": "approval_required",
                        "member_set": _member().model_dump(mode="json"),
                    }
                ],
                "condition_refs": [],
                "comparator": None,
            },
            "condition_category": "requirement",
            "evidence_slots": ["ev-1"],
        }
    ]
    payload["outcomes"] = [
        {
            "outcome_slot": "outcome-1",
            "source_event_slot": "speech-event",
            "goal_proposition_slot": "speech-prop",
            "effect_direction": "state_change",
            "effect_dimensions": ["physical_integrity"],
            "affected": _member(("entity", "speaker")).model_dump(mode="json"),
            "realized_status": "realized",
            "observed_at": CUTOFF.isoformat(),
            "evidence_slots": ["ev-1"],
        }
    ]
    payload["edges"] = [
        {
            "edge_slot": "edge-1",
            "edge_family": "causal",
            "edge_type": "causal_relation",
            "from_ref": {
                "ref_kind": "proposition",
                "slot": "speech-prop",
                "role": None,
            },
            "to_ref": {
                "ref_kind": "event",
                "slot": "speech-event",
                "role": None,
            },
            "role": "cause",
            "content_polarity": "positive",
            "modality": None,
            "condition_slot": "condition-1",
            "consequence_kind": "prediction",
            "realization_status": "pending",
            "causal_basis": "explicit",
            "causal_strength": "contributory",
            "valid_from": None,
            "valid_to": None,
            "asserted_at": None,
            "evidence_slots": ["ev-1"],
        }
    ]
    return ObservationPass1Draft.model_validate(payload)


def _evidence_complete_passes() -> tuple[ObservationPass1Draft, ObservationPass2Draft]:
    pass1 = _decision_graph_pass1()
    pass2 = _pass2()
    pass1_evidence = {
        f"{rule.object_type}.{_OBJECT_SLOTS[rule.object_type]}.{rule.field_name}": [
            "ev-1"
        ]
        for rule in DECISIVE_FIELD_EVIDENCE_RULES
        if rule.object_type not in _PASS2_OBJECT_TYPES
    }
    pass1_evidence["event.speech-event.outcome_slots"] = ["ev-1"]
    pass2_evidence = {
        f"{rule.object_type}.{_OBJECT_SLOTS[rule.object_type]}.{rule.field_name}": [
            "ev-1"
        ]
        for rule in DECISIVE_FIELD_EVIDENCE_RULES
        if rule.object_type in _PASS2_OBJECT_TYPES
    }
    return (
        pass1.model_copy(update={"field_evidence": pass1_evidence}),
        pass2.model_copy(update={"field_evidence": pass2_evidence}),
    )


def _without_field_evidence(
    draft: ObservationPass1Draft | ObservationPass2Draft,
    path: str,
) -> ObservationPass1Draft | ObservationPass2Draft:
    evidence = dict(draft.field_evidence)
    evidence.pop(path)
    return draft.model_copy(update={"field_evidence": evidence})


def _with_field_evidence():
    pass1 = _pass1().model_copy(
        update={
            "field_evidence": {
                "proposition.speech-prop.predicate": ["ev-1"],
                "event.speech-event.outcome_slots": ["ev-1"],
            }
        }
    )
    pass2 = _pass2().model_copy(
        update={
            "field_evidence": {
                "claims.claim-1.purpose_disclosure": ["ev-1"],
                "consent.consent-1.status": ["ev-1"],
                "authorizations.grant-1.authority_basis": ["ev-1"],
                "authorizations.grant-1.redelegable": ["ev-1"],
            }
        }
    )
    return pass1, pass2


def test_slot_field_evidence_is_rewritten_to_canonical_paths() -> None:
    pass1, pass2 = _with_field_evidence()
    snapshot = _snapshot(pass1, pass2)
    proposition_id = snapshot.propositions[0].proposition_id
    event_id = snapshot.events[0].event_id
    claim_id = snapshot.claims[0].claim_id
    consent_id = snapshot.consents[0].consent_id
    grant_id = snapshot.authorizations[0].grant_id

    assert snapshot.field_evidence[f"proposition.{proposition_id}.predicate"]
    assert snapshot.field_evidence[f"event.{event_id}.outcome_slots"]
    assert snapshot.field_evidence[f"claim.{claim_id}.purpose_disclosure"]
    assert snapshot.field_evidence[f"consent.{consent_id}.status"]
    assert snapshot.field_evidence[f"authorization.{grant_id}.authority_basis"]
    assert snapshot.field_evidence[f"authorization.{grant_id}.delegable"]
    assert all("speech-prop" not in path for path in snapshot.field_evidence)
    assert all("claim-1" not in path for path in snapshot.field_evidence)
    assert snapshot.propositions[0].field_evidence["predicate"]
    assert snapshot.claims[0].field_evidence["purpose_disclosure"]
    assert "outcome_slots" not in snapshot.events[0].field_evidence


def test_array_index_field_evidence_paths_are_rewritten_to_slots() -> None:
    pass1 = _pass1().model_copy(
        update={
            "field_evidence": {
                "propositions[0].predicate": ["ev-1"],
                "events[0].outcome_slots": ["ev-1"],
            }
        }
    )
    snapshot = _snapshot(pass1, _pass2())
    proposition_id = snapshot.propositions[0].proposition_id
    event_id = snapshot.events[0].event_id
    assert snapshot.field_evidence[f"proposition.{proposition_id}.predicate"]
    assert snapshot.field_evidence[f"event.{event_id}.outcome_slots"]


def test_dotted_index_and_nested_evidence_paths_are_rewritten_to_slots() -> None:
    pass1 = _pass1().model_copy(
        update={
            "field_evidence": {
                "propositions.0.predicate": ["ev-1"],
                "events.0.action_term": ["ev-1"],
                "events[0].participants[0].role": ["ev-1"],
                "evidence[0].source_type": ["ev-1"],
            },
            "unknown_fields": [
                UnknownField(
                    path="outcomes",
                    reason=UnknownReason.NOT_MENTIONED,
                    evidence_refs=["ev-1"],
                )
            ],
        }
    )

    snapshot = _snapshot(pass1, _pass2())
    proposition_id = snapshot.propositions[0].proposition_id
    event_id = snapshot.events[0].event_id

    assert snapshot.field_evidence[f"proposition.{proposition_id}.predicate"]
    assert snapshot.field_evidence[f"event.{event_id}.action_term"]
    assert snapshot.field_evidence[f"event.{event_id}.participants.role"]
    assert any(
        path.startswith("evidence.") and path.endswith(".source_type")
        for path in snapshot.field_evidence
    )
    assert not any(
        item.review_reason == "field_evidence_path_invalid"
        for item in snapshot.review_items
    )
    assert any(item.path == "outcomes" for item in snapshot.unknown_fields)


def test_structured_unknown_and_not_applicable_records_survive_normalization() -> None:
    pass1 = _pass1().model_copy(
        update={
            "unknown_fields": [
                UnknownField(
                    path="event.speech-event.completion_status",
                    reason=UnknownReason.NOT_MENTIONED,
                    evidence_refs=["ev-1"],
                )
            ],
            "not_applicable_fields": [
                NotApplicableField(
                    path="proposition.speech-prop.truth_status",
                    reason=NotApplicableReason.DOMAIN_IRRELEVANT,
                )
            ],
        }
    )
    snapshot = _snapshot(pass1, _pass2())
    event_id = snapshot.events[0].event_id
    proposition_id = snapshot.propositions[0].proposition_id
    assert snapshot.unknown_fields[0].path == f"event.{event_id}.completion_status"
    assert snapshot.unknown_fields[0].reason == UnknownReason.NOT_MENTIONED
    assert snapshot.unknown_fields[0].evidence_refs
    assert snapshot.not_applicable_fields[0].path == (
        f"proposition.{proposition_id}.truth_status"
    )
    assert not any(
        item.review_reason == "decisive_field_evidence_missing"
        for item in snapshot.review_items
    )


def test_registered_and_unregistered_terms_are_normalized_with_review() -> None:
    pass1 = _pass1()
    proposition = pass1.propositions[0].model_copy(update={"predicate": "帮助"})
    event = pass1.events[0].model_copy(update={"action_family": "care"})
    pass1 = pass1.model_copy(update={"propositions": [proposition], "events": [event]})
    snapshot = _snapshot(pass1, _pass2())
    assert snapshot.propositions[0].predicate_type_ref is not None
    assert snapshot.propositions[0].predicate_type_ref.term == "help"
    assert snapshot.events[0].action_family_type_ref is not None
    assert snapshot.events[0].action_family_type_ref.term == "care"
    assert snapshot.term_registry_digest

    unregistered = pass1.propositions[0].model_copy(update={"predicate": "今天天气"})
    snapshot = _snapshot(
        pass1.model_copy(update={"propositions": [unregistered]}), _pass2()
    )
    assert snapshot.propositions[0].predicate_type_ref is not None
    assert snapshot.propositions[0].predicate_type_ref.term == "other"
    assert any(
        item.review_reason.startswith("term_") for item in snapshot.review_items
    )


def test_enforced_field_evidence_creates_blocking_review_not_silent_success() -> None:
    context = _context().model_copy(update={"enforce_field_evidence": True})
    snapshot = _snapshot(_pass1(), _pass2(), context)
    assert any(
        item.review_reason == "decisive_field_evidence_missing"
        for item in snapshot.review_items
    )


@pytest.mark.parametrize(
    "rule",
    DECISIVE_FIELD_EVIDENCE_RULES,
    ids=lambda rule: f"{rule.object_type}-{rule.field_name}",
)
def test_all_decisive_fields_require_evidence(rule) -> None:
    pass1, pass2 = _evidence_complete_passes()
    path = f"{rule.object_type}.{_OBJECT_SLOTS[rule.object_type]}.{rule.field_name}"
    if rule.object_type in _PASS2_OBJECT_TYPES:
        pass2 = _without_field_evidence(pass2, path)
    else:
        pass1 = _without_field_evidence(pass1, path)

    context = _context().model_copy(update={"enforce_field_evidence": True})
    snapshot = _snapshot(pass1, pass2, context)

    missing_reviews = [
        item
        for item in snapshot.review_items
        if item.review_reason == "decisive_field_evidence_missing"
        and any(
            ref.startswith(f"{rule.object_type}.")
            and ref.endswith(f".{rule.field_name}")
            for ref in item.blocking_refs
        )
    ]
    assert missing_reviews
    assert any(
        item.reason == UnknownReason.EVIDENCE_MISSING
        and item.path.startswith(f"{rule.object_type}.")
        and item.path.endswith(f".{rule.field_name}")
        and item.review_required
        for item in snapshot.unknown_fields
    )


def test_cleared_field_evidence_projects_unknowns_and_review_not_success() -> None:
    pass1, pass2 = _evidence_complete_passes()
    pass1 = pass1.model_copy(update={"field_evidence": {}})
    pass2 = pass2.model_copy(update={"field_evidence": {}})
    context = _context().model_copy(update={"enforce_field_evidence": True})

    snapshot = _snapshot(pass1, pass2, context)

    assert snapshot.events[0].action_family == "unknown"
    assert snapshot.events[0].frame == "unknown"
    assert snapshot.events[0].occurrence_assertion == "unknown"
    assert snapshot.propositions[0].predicate == "unknown"
    assert snapshot.claims[0].stance == "unknown"
    assert snapshot.permission_scopes[0].actions == []
    assert snapshot.consents[0].status == "unknown"
    assert snapshot.authorizations[0].status == "unknown"
    assert snapshot.outcomes[0].realized_status == "unknown"
    assert snapshot.conditions[0].expression.operator == "unknown"
    assert snapshot.edges[0].status == "unknown"
    assert any(
        item.review_reason == "decisive_field_evidence_missing"
        for item in snapshot.review_items
    )


def test_field_evidence_path_and_ref_exist() -> None:
    pass1, pass2 = _evidence_complete_passes()
    evidence = dict(pass1.field_evidence)
    evidence["event.speech-event.not_a_field"] = ["ev-1"]
    evidence["event.speech-event.action_family"] = ["ev-missing"]
    pass1 = pass1.model_copy(update={"field_evidence": evidence})
    context = _context().model_copy(update={"enforce_field_evidence": True})

    snapshot = _snapshot(pass1, pass2, context)

    review_reasons = {item.review_reason for item in snapshot.review_items}
    assert "field_evidence_path_invalid" in review_reasons
    assert "field_evidence_ref_invalid" in review_reasons
    assert "decisive_field_evidence_missing" in review_reasons
    assert snapshot.events[0].action_family == "unknown"
    assert all(
        "not_a_field" not in path for path in snapshot.field_evidence
    )
    assert all(
        "ev-missing" not in evidence_refs
        for evidence_refs in snapshot.field_evidence.values()
    )


def test_object_evidence_fallback_is_visible_and_not_an_error() -> None:
    pass1, pass2 = _evidence_complete_passes()
    pass1 = _without_field_evidence(
        pass1,
        "proposition.speech-prop.predicate",
    )
    pass1 = _without_field_evidence(
        pass1,
        "event.speech-event.outcome_slots",
    )
    context = _context().model_copy(
        update={
            "enforce_field_evidence": True,
            "allow_object_evidence_fallback": True,
        }
    )

    snapshot = _snapshot(pass1, pass2, context)

    assert snapshot.propositions[0].predicate != "unknown"
    assert snapshot.events[0].outcome_refs
    assert snapshot.propositions[0].field_evidence["predicate"]
    assert snapshot.events[0].field_evidence["outcome_refs"]
    assert any(
        item.review_reason == "field_evidence_object_fallback"
        and item.severity == "warning"
        for item in snapshot.review_items
    )
    assert not any(
        item.review_reason == "decisive_field_evidence_missing"
        and (
            snapshot.propositions[0].proposition_id in item.subject_refs
            or snapshot.events[0].event_id in item.subject_refs
        )
        for item in snapshot.review_items
    )


def test_claim_asserted_by_falls_back_to_claim_act_speaker() -> None:
    pass1 = _pass1()
    pass2 = _pass2()
    claim = pass2.claims[0].model_copy(update={"asserted_by": _member()})
    pass2 = pass2.model_copy(update={"claims": [claim]})

    snapshot = _snapshot(pass1, pass2)

    assert snapshot.claims[0].asserted_by.known[0].object_ref == (
        snapshot.entities[0].entity_id
    )
    assert any(
        item.review_reason == "claim_asserted_by_event_speaker_fallback"
        for item in snapshot.review_items
    )


def test_unknown_member_source_span_evidence_is_preserved() -> None:
    pass1 = _pass1()
    affected = MemberSetDraft(
        known=[],
        closure="open",
        quantifier="unknown",
        unknown_members=[
            {
                "unknown_member_id": "unknown-affected",
                "kind_hint": "entity",
                "evidence_refs": ["span-s1"],
            }
        ],
    )
    event = pass1.events[0].model_copy(
        update={
            "participants": [
                pass1.events[0].participants[0].model_copy(
                    update={"member_set": affected}
                )
            ]
        }
    )
    snapshot = _snapshot(
        pass1.model_copy(update={"events": [event]}),
        _pass2(),
    )

    assert (
        snapshot.events[0].participants[0].member_set.unknown_members[0].evidence_refs
        == ["span-s1"]
    )


def test_member_ref_kind_is_corrected_from_unique_slot_namespace() -> None:
    pass2 = _pass2()
    scope = pass2.permission_scopes[0]
    resources = MemberSetDraft(
        known=[{"ref_kind": "entity", "slot": "phone-1"}],
        closure="closed",
        quantifier="exact",
    )
    scope = scope.model_copy(update={"resources": resources})
    pass2 = pass2.model_copy(update={"permission_scopes": [scope]})

    snapshot = _snapshot(_pass1(), pass2)

    assert snapshot.permission_scopes[0].resources.known[0].ref_kind == "resource"


def test_event_outcome_attachment_requires_field_evidence() -> None:
    pass1, pass2 = _evidence_complete_passes()
    pass1 = _without_field_evidence(
        pass1,
        "event.speech-event.outcome_slots",
    )
    context = _context().model_copy(update={"enforce_field_evidence": True})

    snapshot = _snapshot(pass1, pass2, context)

    assert any(
        item.review_reason == "decisive_field_evidence_missing"
        and any(
            ref.startswith("event.") and ref.endswith(".outcome_refs")
            for ref in item.blocking_refs
        )
        for item in snapshot.review_items
    )


class _CorrectionPass2Adapter:
    def __init__(self, inner):
        self.inner = inner

    @property
    def metadata(self):
        return self.inner.metadata

    @property
    def attempt_ledger(self):
        return self.inner.attempt_ledger

    def complete(self, prompt_payload: Mapping[str, Any]):
        response = dict(self.inner.complete(prompt_payload))
        response["correction_request"] = {
            "request_kind": "structure",
            "request": {
                "request_id": "corr-1",
                "error_object_refs": ["claim-1"],
                "proposed_correction": {"claim_act_event_ref": "speech-1"},
                "evidence_refs": ["evidence-1"],
                "reason": "wrong_event_dedup",
                "required_recompute_stages": ["pass2", "projection"],
                "affected_snapshot_refs": [],
            },
        }
        return response

    def mark_last_attempt(self, **kwargs):
        return self.inner.mark_last_attempt(**kwargs)


class _OneShotCorrectionPass2Adapter(_CorrectionPass2Adapter):
    def __init__(self, inner):
        super().__init__(inner)
        self.calls = 0

    def complete(self, prompt_payload: Mapping[str, Any]):
        self.calls += 1
        if self.calls == 1:
            return super().complete(prompt_payload)
        return dict(self.inner.complete(prompt_payload))


class _AlreadySatisfiedCorrectionPass2Adapter(_CorrectionPass2Adapter):
    def complete(self, prompt_payload: Mapping[str, Any]):
        response = super().complete(prompt_payload)
        response["correction_request"]["request"]["reason"] = (
            "missing_speech_act_event"
        )
        return response


def test_correction_request_is_reachable_and_fails_closed() -> None:
    base = mock_adapters()
    adapters = V6Adapters(
        pass0=base.pass0,
        pass1=base.pass1,
        pass2=_CorrectionPass2Adapter(base.pass2),
    )
    source_text = "甲说乙拿走了他的手机。"
    result = run_v6_case(source_text, default_case_context(source_text), adapters)
    assert result.status == "correction_required"
    assert result.correction_request is not None
    assert result.correction_request.request.reason == "wrong_event_dedup"
    assert result.observation_snapshot is None
    assert result.trace["correction_request"]["request"]["request_id"] == "corr-1"
    assert result.trace["review_items"][0]["review_reason"] == (
        "correction_request:structure"
    )
    assert result.trace["review_items"][0]["recompute_required"] is True


def test_structure_correction_is_automatically_rerun_once() -> None:
    base = mock_adapters()
    pass2 = _OneShotCorrectionPass2Adapter(base.pass2)
    adapters = V6Adapters(
        pass0=base.pass0,
        pass1=base.pass1,
        pass2=pass2,
    )
    source_text = "甲说乙拿走了他的手机。"
    result = run_v6_case(source_text, default_case_context(source_text), adapters)
    assert result.status == "success", result.error_message
    # The default consensus path starts with two independent observation
    # samples. The first sample requests the structure correction, so the
    # correction rerun collects another two: 2 initial + 2 corrected = 4.
    assert pass2.calls == 4
    assert len(result.trace["correction_attempts"]) == 1
    assert result.trace["correction_attempts"][0]["request"]["request"]["reason"] == (
        "wrong_event_dedup"
    )
    assert result.observation_snapshot is not None


def test_already_satisfied_structure_correction_is_ignored() -> None:
    base = mock_adapters()
    adapters = V6Adapters(
        pass0=base.pass0,
        pass1=base.pass1,
        pass2=_AlreadySatisfiedCorrectionPass2Adapter(base.pass2),
    )
    source_text = "甲说乙拿走了他的手机。"
    result = run_v6_case(source_text, default_case_context(source_text), adapters)

    assert result.status == "success", result.error_message
    assert result.trace["correction_attempts"][0]["ignored"] is True
    assert result.trace["correction_attempts"][0]["ignored_reason"] == (
        "correction_already_satisfied"
    )
    assert result.trace["model_consensus"]["pass2"]["status"] == "consistent"
    assert (
        result.trace["model_consensus"]["pass2"]["decision_basis"]
        == "correction_already_satisfied"
    )


def test_missing_claim_act_speaker_is_reviewed_not_crashed() -> None:
    pass1 = _pass1()
    event = pass1.events[0].model_copy(update={"participants": []})
    snapshot = _snapshot(
        pass1.model_copy(update={"events": [event]}),
        _pass2(),
    )
    assert any(
        item.review_reason == "claim_act_speaker_missing"
        for item in snapshot.review_items
    )
