from __future__ import annotations

import copy
from datetime import timedelta

from pol2_ir.v6.contracts import DocumentRecord, canonical_hash
from pol2_ir.v6.derived_facts import (
    ConsentQualityFact,
    MembershipFact,
    OwnershipFact,
    PermissionScopeEvaluationFact,
    derive_document_summaries,
    derive_document_sets,
    derive_fact_records,
)
from pol2_ir.v6.e2e import (
    DeterministicMockAdapter,
    V6Adapters,
    default_case_context,
    run_v6_case,
)
from pol2_ir.v6.observation_contracts import (
    DraftEdge,
    EventParticipantDraft,
    MembershipStatus,
    MemberSetDraft,
)
from pol2_ir.v6.observation_normalizer import normalize_observation
from tests.test_v6_observation_schema import (
    NOW,
    _context,
    _member,
    _pass1,
    _pass2,
    _segmentation,
)


def _snapshot(pass1):
    return normalize_observation(
        pass1,
        _pass2(),
        _segmentation(),
        _context(),
        now=NOW,
    )


def test_membership_is_derived_from_admission_and_removal_events() -> None:
    pass1 = _pass1()
    speaker = pass1.events[0].participants[0]
    actor = speaker.model_copy(update={"role": "actor"})
    group = pass1.entities[0].model_copy(
        update={
            "entity_slot": "community-1",
            "entity_kind": "community",
            "canonical_label": "社区",
        }
    )
    community_participant = EventParticipantDraft(
        role="community",
        member_set=_member(("entity", "community-1")),
    )
    removal = pass1.events[0].model_copy(
        update={
            "event_slot": "membership-remove",
            "action_family": "governance",
            "action_term": "remove member 移除成员",
            "event_kind": "action",
            "participants": [actor, community_participant],
        }
    )
    snapshot = _snapshot(
        pass1.model_copy(
                update={
                    "entities": [*pass1.entities, group],
                    "events": [*pass1.events, removal],
                }
        )
    )
    assert len(snapshot.memberships) == 1
    membership = snapshot.memberships[0]
    assert membership.status == MembershipStatus.EXPELLED
    assert membership.group_ref.object_ref.startswith("entity-")
    removal_id = next(
        event.event_id for event in snapshot.events if event.event_slot == "membership-remove"
    )
    assert membership.exit_event_refs == [removal_id]
    assert snapshot.derived_facts
    assert any(
        item.startswith("derived.membership_fact.")
        for item in (ref.fact_id for ref in snapshot.derived_facts)
    )
    assert any(
        item.startswith("derived.consent_quality_fact.")
        for item in (ref.fact_id for ref in snapshot.derived_facts)
    )


def test_defense_context_is_derived_from_threat_and_response_events() -> None:
    pass1 = _pass1()
    speaker = pass1.events[0].participants[0]
    target = speaker.model_copy(update={"role": "target"})
    threat = pass1.events[0].model_copy(
        update={
            "event_slot": "threat-1",
            "action_family": "coercion",
            "action_term": "威胁",
            "event_kind": "action",
            "participants": [speaker, target],
        }
    )
    response = pass1.events[0].model_copy(
        update={
            "event_slot": "defense-1",
            "action_family": "defense",
            "action_term": "反击",
            "event_kind": "action",
            "participants": [target, speaker.model_copy(update={"role": "target"})],
        }
    )
    snapshot = _snapshot(
        pass1.model_copy(update={"events": [*pass1.events, threat, response]})
    )
    assert snapshot.defense_contexts
    context = snapshot.defense_contexts[0]
    event_ids = {event.event_slot: event.event_id for event in snapshot.events}
    assert context.event_id == event_ids["defense-1"]
    assert context.threat_event_refs == [event_ids["threat-1"]]
    assert context.response_event_refs == [event_ids["defense-1"]]


def _derived_fact_pass1():
    pass1 = _pass1()
    speaker = pass1.events[0].participants[0]
    actor = speaker.model_copy(update={"role": "actor"})
    group_entity = pass1.entities[0].model_copy(
        update={
            "entity_slot": "community-1",
            "entity_kind": "community",
            "canonical_label": "社区",
        }
    )
    target_entity = pass1.entities[0].model_copy(
        update={
            "entity_slot": "target-1",
            "canonical_label": "乙",
        }
    )
    resource = pass1.resources[0]
    group_participant = EventParticipantDraft(
        role="community",
        member_set=_member(("entity", "community-1")),
    )
    base_event = pass1.events[0]
    action_event = base_event.model_copy(
        update={
            "event_slot": "action-1",
            "event_kind": "action",
            "action_family": "access",
            "action_term": "speak",
            "participants": [actor],
            "resource_refs": _member(("resource", "phone-1")),
        }
    )
    admission = base_event.model_copy(
        update={
            "event_slot": "membership-admit",
            "event_kind": "action",
            "action_family": "governance",
            "action_term": "admit member terms",
            "participants": [actor, group_participant],
            "event_time": {
                "start": NOW - timedelta(minutes=3),
                "anchor_kind": "absolute",
            },
        }
    )
    removal = base_event.model_copy(
        update={
            "event_slot": "membership-remove",
            "event_kind": "action",
            "action_family": "governance",
            "action_term": "remove member 移除成员",
            "participants": [actor, group_participant],
            "event_time": {
                "start": NOW - timedelta(minutes=2),
                "anchor_kind": "absolute",
            },
        }
    )
    return pass1.model_copy(
        update={
            "entities": [*pass1.entities, group_entity, target_entity],
            "resources": [resource],
            "events": [base_event, action_event, admission, removal],
            "edges": [
                DraftEdge(
                    edge_slot="ownership-1",
                    edge_family="ownership",
                    edge_type="owns",
                    from_ref={
                        "ref_kind": "resource",
                        "slot": "phone-1",
                        "role": None,
                    },
                    to_ref={
                        "ref_kind": "entity",
                        "slot": "speaker",
                        "role": "owner",
                    },
                    role="owner",
                    content_polarity="positive",
                    consequence_kind="other",
                    realization_status="realized",
                    causal_basis="mechanism",
                    causal_strength="sufficient",
                    evidence_slots=["ev-1"],
                )
            ],
        }
    )


def test_derived_facts_materialized_with_typed_payloads_and_fingerprints() -> None:
    snapshot = _snapshot(_derived_fact_pass1())
    records = derive_fact_records(
        snapshot.consents,
        snapshot.authorizations,
        snapshot.resources,
        snapshot.memberships,
        snapshot.edges,
    )
    assert {type(record) for record in records} == {
        ConsentQualityFact,
        PermissionScopeEvaluationFact,
        OwnershipFact,
        MembershipFact,
    }
    assert len(snapshot.derived_facts) == len(records)
    assert {ref.fact_id for ref in snapshot.derived_facts} == {
        record.fact_id for record in records
    }
    for record in records:
        assert record.derivation_version
        assert record.evidence_refs
        assert len(record.fingerprint) == 64
        assert record.verify_fingerprint()


def test_membership_from_admission_exit_terms_and_conflict_review() -> None:
    snapshot = _snapshot(_derived_fact_pass1())
    membership = snapshot.memberships[0]
    assert membership.status == MembershipStatus.EXPELLED
    assert membership.entry_event_refs
    assert membership.exit_event_refs
    assert membership.terms_record_refs

    conflict_source = _derived_fact_pass1()
    admission = next(
        event
        for event in conflict_source.events
        if event.event_slot == "membership-admit"
    )
    removal = next(
        event
        for event in conflict_source.events
        if event.event_slot == "membership-remove"
    )
    conflicting_removal = removal.model_copy(
        update={"event_time": admission.event_time}
    )
    conflicting = conflict_source.model_copy(
        update={
            "events": [
                event if event.event_slot != "membership-remove" else conflicting_removal
                for event in conflict_source.events
            ]
        }
    )
    conflicted = _snapshot(conflicting)
    assert conflicted.memberships[0].status == MembershipStatus.UNKNOWN
    assert any(
        item.review_reason == "membership_status_conflict"
        for item in conflicted.review_items
    )
    assert any(
        item.path.startswith("membership.") for item in conflicted.unknown_fields
    )


def test_document_sets_auto_singleton_and_multi_document_boundary() -> None:
    snapshot = _snapshot(_derived_fact_pass1())
    assert len(snapshot.document_sets) == 1
    assert snapshot.document_sets[0].document_ids == ["doc-1"]
    assert snapshot.document_sets[0].provenance["singleton"] is True

    documents = [
        snapshot.documents[0],
        DocumentRecord(
            document_id="doc-2",
            document_kind="other",
            utterance_ids=[],
            input_source_refs=[],
            metadata={},
            known_at=snapshot.documents[0].known_at,
            provenance={"test": "multi_document"},
        ),
    ]
    multi = derive_document_sets(documents)
    assert len(multi) == 1
    assert multi[0].document_ids == ["doc-1", "doc-2"]
    assert multi[0].provenance["singleton"] is False


class DerivedRuntimeAdapter(DeterministicMockAdapter):
    def _pass1_response(self, prompt_payload):
        payload = super()._pass1_response(prompt_payload)
        segment_id = payload["events"][0]["primary_segment_ref"]
        source_known_at = prompt_payload["user"]["case_context"]["source_known_at"]
        payload["entities"].extend(
            [
                {
                    "entity_slot": "community-1",
                    "entity_kind": "community",
                    "canonical_label": "社区",
                },
                {
                    "entity_slot": "target-1",
                    "entity_kind": "person",
                    "canonical_label": "乙",
                },
            ]
        )
        payload["resources"] = [
            {
                "resource_slot": "phone-1",
                "resource_kind": "device",
                "canonical_label": "手机",
                "evidence_slots": ["evidence-1"],
            }
        ]
        payload["edges"] = [
            {
                "edge_slot": "ownership-1",
                "edge_family": "ownership",
                "edge_type": "owns",
                "from_ref": {
                    "ref_kind": "resource",
                    "slot": "phone-1",
                },
                "to_ref": {
                    "ref_kind": "entity",
                    "slot": "entity-1",
                },
                "role": "owner",
                "content_polarity": "positive",
                "consequence_kind": "other",
                "realization_status": "realized",
                "causal_basis": "mechanism",
                "causal_strength": "sufficient",
                "evidence_slots": ["evidence-1"],
            }
        ]
        base = copy.deepcopy(payload["events"][0])

        def participant(role, slot):
            return {
                "role": role,
                "member_set": {
                    "known": [{"ref_kind": "entity", "slot": slot}],
                    "closure": "closed",
                    "quantifier": "exact",
                },
            }

        def event(slot, family, term, participants, *, offset, kind="action", resources=None):
            item = copy.deepcopy(base)
            item.update(
                {
                    "event_slot": slot,
                    "event_kind": kind,
                    "action_family": family,
                    "action_term": term,
                    "primary_segment_ref": segment_id,
                    "participants": participants,
                    "resource_refs": resources or {"known": []},
                    "event_time": {
                        "start": source_known_at if offset == 0 else source_known_at,
                    },
                }
            )
            return item

        # Keep times distinct so simultaneous admission/removal is not treated as a conflict.
        from datetime import datetime

        source_time = datetime.fromisoformat(source_known_at)
        action_event = event(
            "action-1",
            "access",
            "speak",
            [participant("actor", "entity-1")],
            offset=0,
            resources={
                "known": [{"ref_kind": "resource", "slot": "phone-1"}],
            },
        )
        admission = event(
            "membership-admit",
            "governance",
            "admit member terms",
            [participant("actor", "entity-1"), participant("affected", "community-1")],
            offset=0,
        )
        admission["event_time"]["start"] = (source_time + timedelta(seconds=1)).isoformat()
        removal = event(
            "membership-remove",
            "governance",
            "remove member",
            [participant("actor", "entity-1"), participant("affected", "community-1")],
            offset=0,
        )
        removal["event_time"]["start"] = (source_time + timedelta(seconds=2)).isoformat()
        threat = event(
            "threat-1",
            "harm",
            "threaten",
            [participant("actor", "entity-1"), participant("target", "target-1")],
            offset=0,
        )
        defense = event(
            "defense-1",
            "defense",
            "defend protect",
            [participant("actor", "target-1"), participant("target", "entity-1")],
            offset=0,
        )
        necessity = event(
            "necessity-1",
            "information",
            "necessary minimum force",
            [participant("actor", "target-1")],
            offset=0,
        )
        proportionality = event(
            "proportionality-1",
            "information",
            "proportionate reasonable force",
            [participant("actor", "target-1")],
            offset=0,
        )
        for item, seconds in (
            (threat, 3),
            (defense, 4),
            (necessity, 5),
            (proportionality, 6),
        ):
            item["event_time"]["start"] = (
                source_time + timedelta(seconds=seconds)
            ).isoformat()
        payload["events"].extend(
            [action_event, admission, removal, threat, defense, necessity, proportionality]
        )
        field_evidence = payload.setdefault("field_evidence", {})
        for index, item in enumerate(payload["events"]):
            evidence_slots = list(item.get("evidence_slots") or ["ev-1"])
            for field in (
                "action_family",
                "action_term",
                "primary_segment_ref",
                "occurrence_assertion",
            ):
                field_evidence[f"events.{index}.{field}"] = evidence_slots
        payload.setdefault("unknown_fields", []).extend(
            [
                {"path": "outcomes", "reason": "unknown", "review_required": True},
                {"path": "edges", "reason": "unknown", "review_required": True},
            ]
        )
        return payload

    def _pass2_response(self, prompt_payload):
        payload = super()._pass2_response(prompt_payload)
        payload["permission_scopes"] = [
            {
                "permission_scope_slot": "scope-1",
                "actions": [{"family": "access", "term": "speak"}],
                "resources": {
                    "known": [{"ref_kind": "resource", "slot": "phone-1"}],
                },
                "audiences": {
                    "known": [{"ref_kind": "entity", "slot": "entity-1"}],
                },
                "closure": "closed",
                "evidence_slots": ["evidence-1"],
            }
        ]
        payload["consents"] = [
            {
                "consent_slot": "consent-1",
                "consent_event_slot": "speech-1",
                "grantor": {
                    "known": [{"ref_kind": "entity", "slot": "entity-1"}],
                },
                "grantee": {
                    "known": [{"ref_kind": "entity", "slot": "entity-1"}],
                },
                "permission_scope_slot": "scope-1",
                "quality": {
                    "information_disclosure": "disclosed",
                    "acknowledgement_behavior": "acknowledged",
                    "explicit": "explicit",
                    "consent_behavior": "accepted",
                    "capacity_evidence": "present",
                },
                "assertion_claim_slot": "claim-1",
                "evidence_slots": ["evidence-1"],
            }
        ]
        payload["authorizations"] = [
            {
                "grant_slot": "grant-1",
                "grant_event_slot": "action-1",
                "grantor": {
                    "known": [{"ref_kind": "entity", "slot": "entity-1"}],
                },
                "grantee": {
                    "known": [{"ref_kind": "entity", "slot": "entity-1"}],
                },
                "authority_basis": "consent",
                "consent_slots": ["consent-1"],
                "permission_scope_slot": "scope-1",
                "assertion_claim_slot": "claim-1",
                "evidence_slots": ["evidence-1"],
            }
        ]
        return payload


def test_real_e2e_materializes_derived_facts_defense_and_document_summaries() -> None:
    text = "成员甲加入社区后被移除；乙受到威胁后作出必要且相称的防卫。"
    base = default_case_context(text)
    documents = [
        DocumentRecord(
            document_id=base.document_id,
            document_kind="record",
            utterance_ids=[],
            input_source_refs=[],
            metadata={},
            known_at=base.source_known_at,
            provenance={"test": "derived_runtime"},
        ),
        DocumentRecord(
            document_id="document-2",
            document_kind="record",
            utterance_ids=[],
            input_source_refs=[],
            metadata={},
            known_at=base.source_known_at,
            provenance={"test": "derived_runtime"},
        ),
    ]
    context = base.model_copy(update={"documents": documents})
    result = run_v6_case(
        text,
        context,
        V6Adapters(
            pass0=DerivedRuntimeAdapter(),
            pass1=DerivedRuntimeAdapter(),
            pass2=DerivedRuntimeAdapter(),
        ),
    )
    assert result.status == "success", result.error_message
    assert result.observation_snapshot is not None
    assert {type(item) for item in result.derived_facts} == {
        ConsentQualityFact,
        PermissionScopeEvaluationFact,
        OwnershipFact,
        MembershipFact,
    }
    assert result.observation_snapshot.defense_contexts
    assert set(result.observation_snapshot.document_sets[0].document_ids) == {
        "document-2",
        base.document_id,
    }
    assert len(result.document_summaries) == 2
    assert result.trace["derived_facts"]
    assert result.trace["document_summaries"]
    for summary in result.document_summaries:
        assert summary.summary_fingerprint == canonical_hash(
            summary.model_dump(mode="json", exclude={"summary_fingerprint"})
        )
