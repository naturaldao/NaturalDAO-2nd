from __future__ import annotations

from datetime import timedelta

import pytest

from pol2_ir.v6.contracts import DomainViewId, ViewStatus
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.observation_normalizer import normalize_observation
from pol2_ir.v6.projection_registry import (
    get_projection_field_rule,
    load_projection_registry,
    validate_projection_registry,
)
from pol2_ir.v6.projection_runtime import project_domain_views
from pol2_ir.v6.generic_atoms import _event_fact
from pol2_ir.v6.e2e import _observation_is_degraded
from pol2_ir.v6.view_specs import VIEW_FIELDS
from tests.test_v6_observation_schema import (
    CUTOFF,
    NOW,
    _context,
    _pass1,
    _pass2,
    _segmentation,
)


def _snapshot():
    snapshot = normalize_observation(
        _pass1(),
        _pass2(),
        _segmentation(),
        _context(),
        now=NOW,
    )
    evidence_id = snapshot.evidence_index[0].evidence_id
    segments = [
        segment.model_copy(update={"evidence_refs": [evidence_id]})
        for segment in snapshot.semantic_segments
    ]
    contexts = [
        context.model_copy(update={"evidence_refs": [evidence_id]})
        for context in snapshot.segment_contexts
    ]
    utterances = [
        utterance.model_copy(update={"evidence_refs": [evidence_id]})
        for utterance in snapshot.utterances
    ]
    segmentation = snapshot.segmentation_snapshot.model_copy(
        update={
            "segments": [
                segment.model_copy(update={"evidence_refs": [evidence_id]})
                for segment in snapshot.segmentation_snapshot.segments
            ],
            "contexts": [
                context.model_copy(update={"evidence_refs": [evidence_id]})
                for context in snapshot.segmentation_snapshot.contexts
            ],
            "utterances": [
                utterance.model_copy(update={"evidence_refs": [evidence_id]})
                for utterance in snapshot.segmentation_snapshot.utterances
            ],
        }
    )
    return snapshot.model_copy(
        update={
            "segmentation_snapshot": segmentation,
            "semantic_segments": segments,
            "segment_contexts": contexts,
            "utterances": utterances,
        }
    )


def _project(snapshot):
    return project_domain_views(
        snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        snapshot.decision_context,
    )


def _event_snapshot(**updates):
    snapshot = _snapshot()
    event = snapshot.events[0].model_copy(update=updates)
    return snapshot.model_copy(update={"events": [event]})


def test_neutral_input_has_nine_not_applicable_views() -> None:
    snapshot = _snapshot()
    cleared = snapshot.model_copy(
        update={
            "entities": [],
            "resources": [],
            "permission_scopes": [],
            "memberships": [],
            "propositions": [],
            "events": [],
            "outcomes": [],
            "claims": [],
            "consents": [],
            "authorizations": [],
            "conditions": [],
            "edges": [],
            "defense_contexts": [],
        }
    )
    views = _project(cleared)
    for view_id in DomainViewId:
        container = getattr(views, view_id.value)
        assert container.view_status == ViewStatus.NOT_APPLICABLE.value
        assert container.facts == []


def test_care_projects_relationship_and_positive_composite_facts() -> None:
    snapshot = _snapshot()
    event = snapshot.events[0]
    speaker = event.participants[0]
    target = speaker.model_copy(update={"role": "target"})
    care_event = event.model_copy(
        update={
            "action_family": "care",
            "action_term": "comfort",
            "event_kind": "action",
            "participants": [speaker, target],
        }
    )
    views = _project(snapshot.model_copy(update={"events": [care_event]}))
    relationship = views.relationships
    positive = views.positive_connections
    assert relationship.view_status == ViewStatus.COMPLETE.value
    assert positive.view_status == ViewStatus.COMPLETE.value
    assert len(relationship.facts) == 1
    assert len(positive.facts) == 1
    assert relationship.facts[0].payload["support_event_refs"] == [
        care_event.event_id
    ]
    assert "compassion" in positive.facts[0].payload["love_language_forms"]
    assert relationship.facts[0].known_at == max(
        care_event.known_at,
        snapshot.segment_contexts[0].known_at,
    ) or relationship.facts[0].known_at >= care_event.known_at


def test_composite_fact_has_multiple_payload_fields() -> None:
    snapshot = _snapshot()
    event = snapshot.events[0]
    speaker = event.participants[0]
    target = speaker.model_copy(update={"role": "target"})
    care_event = event.model_copy(
        update={
            "action_family": "care",
            "action_term": "support",
            "event_kind": "action",
            "participants": [speaker, target],
        }
    )
    views = _project(snapshot.model_copy(update={"events": [care_event]}))
    fact = views.relationships.facts[0]
    assert len(fact.payload) > 3
    assert "event_refs" in fact.payload
    assert "participants" in fact.payload


def test_schema_registry_and_dictionary_cover_every_design_field() -> None:
    registry = load_projection_registry()
    report = validate_projection_registry(registry, fact_dictionary=load_fact_dictionary())
    assert report.ok, report.issues
    for view_id, fields in VIEW_FIELDS.items():
        for field_name in fields:
            rule = get_projection_field_rule(registry, f"{view_id}.{field_name}")
            assert rule.field_path == f"{view_id}.{field_name}"
            assert rule.source_selectors


def test_fact_times_use_required_max_and_evidence_closed_at() -> None:
    snapshot = _snapshot()
    event = snapshot.events[0]
    speaker = event.participants[0]
    target = speaker.model_copy(update={"role": "target"})
    care_event = event.model_copy(
        update={
            "action_family": "care",
            "action_term": "support",
            "event_kind": "action",
            "participants": [speaker, target],
            "known_at": event.known_at + timedelta(seconds=5),
        }
    )
    views = _project(snapshot.model_copy(update={"events": [care_event]}))
    fact = views.relationships.facts[0]
    assert fact.first_visible_at == fact.known_at
    assert fact.known_at >= care_event.known_at
    assert fact.closed_at >= fact.known_at
    assert views.relationships.known_at <= fact.known_at


def test_evidence_missing_is_fail_closed_unknown() -> None:
    snapshot = _snapshot()
    speaker = snapshot.events[0].participants[0]
    target = speaker.model_copy(update={"role": "target"})
    event = snapshot.events[0].model_copy(
        update={
            "action_family": "care",
            "action_term": "support",
            "event_kind": "action",
            "participants": [speaker, target],
            "evidence_refs": [],
        }
    )
    claims = [
        claim.model_copy(update={"evidence_refs": []})
        for claim in snapshot.claims
    ]
    views = _project(snapshot.model_copy(update={"events": [event], "claims": claims}))
    assert views.relationships.view_status == ViewStatus.UNKNOWN.value
    assert views.relationships.facts == []


def test_projection_is_deterministic_and_frozen() -> None:
    snapshot = _snapshot()
    speaker = snapshot.events[0].participants[0]
    target = speaker.model_copy(update={"role": "target"})
    event = snapshot.events[0].model_copy(
        update={
            "action_family": "care",
            "action_term": "support",
            "event_kind": "action",
            "participants": [speaker, target],
        }
    )
    snapshot = snapshot.model_copy(update={"events": [event]})
    first = _project(snapshot)
    second = _project(snapshot)
    for view_id in DomainViewId:
        left = getattr(first, view_id.value)
        right = getattr(second, view_id.value)
        assert left.projection_fingerprint == right.projection_fingerprint
        assert [fact.fact_fingerprint for fact in left.facts] == [
            fact.fact_fingerprint for fact in right.facts
        ]
    with pytest.raises(TypeError):
        first.relationships.facts.append(first.relationships.facts[0])


def test_future_evidence_blocks_fact() -> None:
    snapshot = _snapshot()
    speaker = snapshot.events[0].participants[0]
    target = speaker.model_copy(update={"role": "target"})
    future = snapshot.evidence_index[0].model_copy(
        update={"known_at": CUTOFF + timedelta(seconds=1)}
    )
    event = snapshot.events[0].model_copy(
        update={
            "action_family": "care",
            "action_term": "support",
            "event_kind": "action",
            "participants": [speaker, target],
        }
    )
    views = _project(
        snapshot.model_copy(update={"events": [event], "evidence_index": [future]})
    )
    assert views.relationships.view_status == ViewStatus.UNKNOWN.value
    assert views.relationships.facts == []
def test_allocation_condition_falls_back_to_segment_text() -> None:
    snapshot = _snapshot()
    event = snapshot.events[0].model_copy(update={"action_family": "allocation"})
    segment_id = event.primary_segment_ref
    segments = []
    for segment in snapshot.segmentation_snapshot.segments:
        if segment.segment_id == segment_id:
            span = segment.source_span.model_copy(
                update={"excerpt": "社区按需求和公开规则分配取暖物资"}
            )
            segment = segment.model_copy(update={"source_span": span})
        segments.append(segment)
    updated = snapshot.model_copy(
        update={
            "events": [event],
            "segmentation_snapshot": snapshot.segmentation_snapshot.model_copy(
                update={"segments": segments}
            ),
        }
    )
    assert _event_fact(
        updated,
        "condition.contains_any",
        {"terms": ["公开规则", "按需"]},
        event,
    ) is True


def test_care_support_accepts_colloquial_caregiving_terms() -> None:
    snapshot = _snapshot()
    event = snapshot.events[0].model_copy(
        update={"action_family": "care", "action_term": "陪护"}
    )
    assert _event_fact(
        snapshot,
        "relationship.support_event",
        {},
        event,
    ) is True


def test_observation_with_all_unknown_actions_is_degraded() -> None:
    snapshot = _snapshot()
    unknown_events = [
        event.model_copy(
            update={"action_family": "unknown", "action_term": "unknown"}
        )
        for event in snapshot.events
    ]
    assert _observation_is_degraded(
        snapshot.model_copy(
            update={"events": unknown_events, "propositions": []}
        )
    )
    assert _observation_is_degraded(snapshot) is False
    quoted_events = [
        event.model_copy(
            update={
                "assertion_status": "reported",
                "speaker_endorsement": "reported_only",
            }
        )
        for event in unknown_events
    ]
    assert _observation_is_degraded(
        snapshot.model_copy(
            update={"events": quoted_events, "propositions": []}
        )
    ) is False
