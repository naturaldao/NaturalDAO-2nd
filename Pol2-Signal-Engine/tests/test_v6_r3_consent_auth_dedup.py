from __future__ import annotations

from datetime import timedelta

import pytest
from pydantic import ValidationError

from pol2_ir.v6.observation_contracts import (
    ConsentQuality,
    DraftEvent,
    EventKind,
    MemberSetDraft,
    ObservationPass2Draft,
    PermissionLimit,
)
from pol2_ir.v6.observation_normalizer import normalize_observation
from tests.test_v6_observation_schema import (
    DECISION,
    NOW,
    SOURCE_KNOWN,
    _context,
    _pass1,
    _pass2,
    _segmentation,
)


def _normalize(pass1=None, pass2=None, context=None):
    return normalize_observation(
        pass1 or _pass1(),
        pass2 or _pass2(),
        _segmentation(),
        context or _context(),
        now=NOW,
    )


def _withdrawal_event(pass1, slot: str = "withdraw-event"):
    base = pass1.events[0]
    return DraftEvent(
        **{
            **base.model_dump(mode="python"),
            "event_slot": slot,
            "event_kind": EventKind.ACTION,
            "action_family": "boundary",
            "action_term": "withdraw",
            "primary_segment_ref": base.primary_segment_ref,
        }
    )


def _with_consent(pass2, **updates):
    consent = pass2.consents[0].model_copy(update=updates)
    return pass2.model_copy(update={"consents": [consent]})


def test_consent_status_lifecycle_and_quality() -> None:
    snapshot = _normalize()
    consent = snapshot.consents[0]
    assert consent.status == "active"
    assert consent.informed == "yes"
    assert consent.voluntary == "yes"
    assert consent.specificity == "partial"
    assert consent.status_history

    pass1 = _pass1()
    withdrawal = _withdrawal_event(pass1)
    pass1 = pass1.model_copy(update={"events": [*pass1.events, withdrawal]})
    pass2 = _with_consent(
        _pass2(),
        withdrawal_event_slot="withdraw-event",
        withdrawn_at=SOURCE_KNOWN + timedelta(seconds=30),
    )
    assert _normalize(pass1, pass2).consents[0].status == "withdrawn"

    expired = _with_consent(_pass2(), valid_to=SOURCE_KNOWN + timedelta(seconds=30))
    assert _normalize(_pass1(), expired).consents[0].status == "expired"

    future = _with_consent(
        _pass2(), valid_from=DECISION + timedelta(seconds=60)
    )
    assert _normalize(_pass1(), future).consents[0].status == "not_yet_valid"

    quality = _pass2().consents[0].quality.model_copy(
        update={"consent_behavior": "not_stated"}
    )
    unknown = _with_consent(_pass2(), quality=quality)
    assert _normalize(_pass1(), unknown).consents[0].status == "unknown"


def test_consent_supersede_and_multi_member_withdrawal() -> None:
    pass1 = _pass1()
    other = pass1.entities[0].model_copy(
        update={"entity_slot": "other", "canonical_label": "乙"}
    )
    pass1 = pass1.model_copy(update={"entities": [*pass1.entities, other]})
    withdrawal = _withdrawal_event(pass1)
    pass1 = pass1.model_copy(update={"events": [*pass1.events, withdrawal]})

    pass2 = _pass2()
    consent1 = pass2.consents[0].model_copy(
        update={
            "grantee": MemberSetDraft(
                known=[
                    {"ref_kind": "entity", "slot": "speaker"},
                    {"ref_kind": "entity", "slot": "other"},
                ],
                closure="closed",
                quantifier="all",
            ),
            "withdrawal_event_slot": "withdraw-event",
            "withdrawn_at": SOURCE_KNOWN + timedelta(seconds=30),
            "withdrawal_member_slots": ["speaker"],
        }
    )
    consent2 = consent1.model_copy(
        update={
            "consent_slot": "consent-2",
            "supersedes_consent_slot": "consent-1",
            "withdrawal_event_slot": None,
            "withdrawn_at": None,
            "withdrawal_member_slots": [],
        }
    )
    pass2 = pass2.model_copy(update={"consents": [consent1, consent2]})
    snapshot = _normalize(pass1, pass2)
    first = snapshot.consents[0]
    second = snapshot.consents[1]
    assert first.status == "superseded" or first.status == "unknown"
    assert second.status == "active"
    speaker_id = snapshot.entities[0].entity_id
    other_id = snapshot.entities[1].entity_id
    speaker_history = [
        item for item in first.status_history if item.member_ref.object_ref == speaker_id
    ]
    other_history = [
        item for item in first.status_history if item.member_ref.object_ref == other_id
    ]
    assert any(item.status == "withdrawn" for item in speaker_history)
    assert all(item.status != "withdrawn" for item in other_history)


def _with_authorization(pass2, **updates):
    auth = pass2.authorizations[0].model_copy(update=updates)
    return pass2.model_copy(update={"authorizations": [auth]})


def test_authorization_status_revocation_expiry_and_delegation_chain() -> None:
    assert _normalize().authorizations[0].status == "active"

    pass1 = _pass1()
    revocation = _withdrawal_event(pass1, slot="revoke-event")
    pass1 = pass1.model_copy(update={"events": [*pass1.events, revocation]})
    revoked = _with_authorization(
        _pass2(), revocation_event_slot="revoke-event"
    )
    authorization = _normalize(pass1, revoked).authorizations[0]
    assert authorization.status == "revoked"
    assert authorization.revoked_at is not None

    expired = _with_authorization(
        _pass2(), valid_to=SOURCE_KNOWN + timedelta(seconds=30)
    )
    assert _normalize(_pass1(), expired).authorizations[0].status == "expired"

    pass2 = _pass2()
    parent = pass2.authorizations[0].model_copy(update={"redelegable": "yes"})
    child = parent.model_copy(
        update={
            "grant_slot": "grant-2",
            "source_grant_slot": "grant-1",
            "delegation_depth": 1,
        }
    )
    delegated = pass2.model_copy(update={"authorizations": [parent, child]})
    snapshot = _normalize(_pass1(), delegated)
    assert snapshot.authorizations[0].status == "active"
    assert snapshot.authorizations[1].status == "active"

    blocked = parent.model_copy(update={"redelegable": "no"})
    invalid = pass2.model_copy(update={"authorizations": [blocked, child]})
    snapshot = _normalize(_pass1(), invalid)
    assert snapshot.authorizations[1].status == "unknown"
    assert any(
        item.review_reason == "authorization_delegation_chain_invalid"
        for item in snapshot.review_items
    )


def test_permission_limit_comparator_dimension_and_validation() -> None:
    limit = PermissionLimit(
        kind="amount",
        dimension="money",
        comparator="lte",
        value_number=100,
        unit="USD",
    )
    assert limit.comparator == "lte"
    assert limit.dimension == "money"
    with pytest.raises(ValidationError, match="comparator requires"):
        PermissionLimit(kind="amount", comparator="lte")


def test_entity_resolution_ledger_marks_resolved_ambiguous_and_external() -> None:
    pass1 = _pass1()
    duplicate = pass1.entities[0].model_copy(
        update={"entity_slot": "speaker-copy", "canonical_label": "甲"}
    )
    pass1 = pass1.model_copy(update={"entities": [*pass1.entities, duplicate]})
    snapshot = _normalize(pass1)
    assert {entity.resolution_status for entity in snapshot.entities} == {"ambiguous"}
    ledger = snapshot.provenance["resolution_ledger"]["entities"]
    assert ledger[0]["cluster_slots"] == ["speaker", "speaker-copy"]
    assert any(item.review_reason.startswith("entity_resolution") for item in snapshot.review_items)

    unique = _pass1()
    resolved = _normalize(unique)
    assert resolved.entities[0].resolution_status == "resolved"
    assert resolved.entities[0].identity_confidence > 0.5


def test_event_dedup_assigns_repetition_group_and_occurrence_index() -> None:
    pass1 = _pass1()
    duplicate = pass1.events[0].model_copy(update={"event_slot": "speech-event-copy"})
    pass1 = pass1.model_copy(update={"events": [pass1.events[0], duplicate]})
    snapshot = _normalize(pass1)
    first, second = snapshot.events
    assert first.repetition_group_id == second.repetition_group_id
    assert {first.occurrence_index, second.occurrence_index} == {0, 1}
    assert {first.dedup_status, second.dedup_status} == {"unique", "duplicate"}
    assert second.parent_event_id == first.event_id
    ledger = snapshot.provenance["event_dedup_ledger"]
    assert len(ledger) == 2


def test_consent_quality_and_collateral_event_refs_are_preserved() -> None:
    pass1 = _pass1()
    base_event = pass1.events[0]
    disclosure = base_event.model_copy(
        update={"event_slot": "disclosure-event", "action_term": "disclose"}
    )
    acknowledgement = base_event.model_copy(
        update={"event_slot": "acknowledgement-event", "action_term": "acknowledge"}
    )
    pass1 = pass1.model_copy(
        update={"events": [*pass1.events, disclosure, acknowledgement]}
    )
    pass2 = _with_consent(
        _pass2(),
        disclosure_event_slots=["disclosure-event"],
        acknowledgement_event_slots=["acknowledgement-event"],
    )
    snapshot = _normalize(
        pass1,
        pass2,
        context=_context().model_copy(update={"enforce_field_evidence": True}),
    )
    consent = snapshot.consents[0]
    event_ids = {event.event_slot: event.event_id for event in snapshot.events}
    assert consent.quality == _pass2().consents[0].quality
    assert consent.disclosure_event_refs == [event_ids["disclosure-event"]]
    assert consent.acknowledgement_event_refs == [
        event_ids["acknowledgement-event"]
    ]


def test_consensus_quality_unknown_paths_are_rewritten_canonically() -> None:
    payload = _pass2().model_dump(mode="json")
    payload["unknown_fields"] = [
        {
            "path": "consent.consent-1.quality_information_disclosure",
            "reason": "source_conflict",
            "evidence_refs": ["ev-1"],
            "review_required": True,
        }
    ]
    snapshot = _normalize(
        pass2=ObservationPass2Draft.model_validate(payload)
    )
    consent_id = snapshot.consents[0].consent_id
    unknown = next(
        item
        for item in snapshot.unknown_fields
        if item.path == f"consent.{consent_id}.quality.information_disclosure"
    )
    assert unknown.evidence_refs == [snapshot.evidence_index[0].evidence_id]


def test_authorization_requires_basis_and_consent_mapping_for_active() -> None:
    missing_basis = _with_authorization(
        _pass2(),
        authority_basis="unknown",
        authority_basis_refs=["arbitrary-ref"],
    )
    snapshot = _normalize(pass2=missing_basis)
    authorization = snapshot.authorizations[0]
    assert authorization.status == "unknown"
    assert any(
        item.path == f"authorization.{authorization.grant_id}.authority_basis"
        for item in snapshot.unknown_fields
    )

    missing_consent = _with_authorization(_pass2(), consent_slots=[])
    snapshot = _normalize(pass2=missing_consent)
    authorization = snapshot.authorizations[0]
    assert authorization.status == "unknown"
    assert any(
        item.path == f"authorization.{authorization.grant_id}.consent_ids"
        for item in snapshot.unknown_fields
    )

    missing_grant = _with_authorization(
        _pass2(), grant_event_slot="missing-grant-event"
    )
    snapshot = _normalize(pass2=missing_grant)
    authorization = snapshot.authorizations[0]
    assert authorization.status == "unknown"
    assert authorization.grant_event_id == "unknown"
    assert any(
        item.path == f"authorization.{authorization.grant_id}.grant_event_id"
        for item in snapshot.unknown_fields
    )
