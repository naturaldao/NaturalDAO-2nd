from __future__ import annotations

import pytest

from pol2_ir.v6.atom_specs import load_atom_specs
from pol2_ir.v6.contracts import EvaluationScopeKind
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_engine import ScopeFactContext, _scope_segment_roles
from pol2_ir.v6.generic_atoms import (
    _relationship_event_groups,
    build_generic_scope_facts,
    relationship_scope_id,
)
from pol2_ir.v6.observation_contracts import ObservationSnapshot
from pol2_ir.v6.projection_registry import load_projection_registry
from pol2_ir.v6.projection_runtime import project_domain_views
from tests.test_v6_projection_runtime import _snapshot
from tests.test_v6_segmentation import _build_snapshot, _fixture_rows


def _thread_snapshot(
    *, relation_type: str | None
) -> tuple[ObservationSnapshot, str, str]:
    fixture = next(
        item
        for item in _fixture_rows()
        if item["fixture_id"] == "user-original-control-thread"
    )
    segmentation = _build_snapshot(fixture)
    if relation_type is None:
        relations = []
    else:
        relations = [
            relation.model_copy(update={"relation_type": relation_type})
            for relation in segmentation.discourse_relations
        ]
    segmentation = segmentation.model_copy(
        update={"discourse_relations": relations}
    )

    snapshot = _snapshot()
    original = snapshot.events[0]
    speaker = original.participants[0]
    target_entity = snapshot.entities[0].model_copy(
        update={
            "entity_id": "entity-target",
            "entity_slot": "target",
            "canonical_label": "乙",
        }
    )
    target_member = speaker.member_set.known[0].model_copy(
        update={"object_ref": target_entity.entity_id}
    )
    target_participant = speaker.model_copy(
        update={
            "role": "target",
            "member_set": speaker.member_set.model_copy(
                update={"known": [target_member]}
            ),
        }
    )
    care = original.model_copy(
        update={
            "event_id": "event-care-first",
            "event_kind": "action",
            "action_family": "care",
            "action_family_type_ref": None,
            "action_term": "comfort",
            "action_term_type_ref": None,
            "primary_segment_ref": "s1",
            "supporting_segment_refs": [],
            "context_ref": "ctx-main",
            "participants": [speaker],
            "frame": "real",
        }
    )
    control = original.model_copy(
        update={
            "event_id": "event-control-second",
            "event_kind": "action",
            "action_family": "control",
            "action_family_type_ref": None,
            "action_term": "monitor",
            "action_term_type_ref": None,
            "primary_segment_ref": "s2",
            "supporting_segment_refs": [],
            "context_ref": "ctx-main",
            "participants": [speaker, target_participant],
            "frame": "real",
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "segmentation_snapshot": segmentation,
            "semantic_segments": segmentation.segments,
            "segment_contexts": segmentation.contexts,
            "utterances": segmentation.utterances,
            "discourse_relations": relations,
            "events": [care, control],
            "entities": [*snapshot.entities, target_entity],
            "claims": [],
            "outcomes": [],
            "edges": [],
            "conditions": [],
            "consents": [],
            "authorizations": [],
        }
    )
    return snapshot, care.event_id, control.event_id


def _project(snapshot):
    views = project_domain_views(
        snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        snapshot.decision_context,
    )
    return snapshot.model_copy(update={"derived_domain_views": views})


@pytest.mark.parametrize(
    "relation_type",
    [
        "same_discourse_thread",
        "condition_consequence_candidate",
        "negation_scope",
        "quote_of",
        "reported_content_of",
        "correction_of",
        "repair_topic_link",
    ],
)
def test_explicit_relation_merges_relationship_scope(relation_type: str) -> None:
    snapshot, first_event_id, second_event_id = _thread_snapshot(
        relation_type=relation_type
    )

    groups = _relationship_event_groups(snapshot)
    assert len(groups) == 1
    group = groups[0]
    assert {event.event_id for event in group.events} == {
        first_event_id,
        second_event_id,
    }
    assert group.segment_ids == ("s1", "s2")
    assert group.object_ref == relationship_scope_id(
        "ctx-main",
        sorted(
            {
                member.object_ref
                for event in group.events
                for participant in event.participants
                for member in participant.member_set.known
            }
        ),
    )

    snapshot = _project(snapshot)
    relationship_facts = snapshot.derived_domain_views.relationships.facts
    assert len(relationship_facts) == 1
    relationship_fact = relationship_facts[0]
    assert relationship_fact.payload["relationship_id"] == group.object_ref
    assert set(relationship_fact.payload["event_refs"]) == {
        first_event_id,
        second_event_id,
    }

    feature_scopes = build_generic_scope_facts(
        snapshot,
        load_atom_specs()["ATOM-COERCIVE-CONTROL"],
    )
    assert len(feature_scopes) == 2
    assert {scope.segment_ids for scope in feature_scopes} == {
        ("s1",),
        ("s2",),
    }
    assert set(event.event_id for event in group.events) == set(
        relationship_fact.payload["event_refs"]
    )

    fact_ref_ids = {
        ref.fact_id
        for scope in feature_scopes
        for ref in scope.view_fact_refs
    }
    assert relationship_fact.fact_id in fact_ref_ids

    scope_context = ScopeFactContext(
        evaluation_scope_kind=EvaluationScopeKind.RELATIONSHIP,
        evaluation_scope_id=group.object_ref,
        facts={},
        object_ref=group.object_ref,
        known_at=group.known_at,
        evidence_ids=group.evidence_ids,
        segment_ids=group.segment_ids,
        discourse_relation_ids=tuple(
            relation.relation_id
            for relation in snapshot.discourse_relations
            if relation.relation_type == relation_type
        ),
        view_fact_refs=(),
    )
    primary, supporting, context_only = _scope_segment_roles(
        snapshot,
        scope_context,
    )
    assert primary == ["s1", "s2"]
    assert supporting == []
    assert context_only == []


def test_same_context_without_relation_keeps_scopes_separate() -> None:
    snapshot, first_event_id, second_event_id = _thread_snapshot(
        relation_type=None
    )

    groups = _relationship_event_groups(snapshot)
    assert len(groups) == 2
    assert {
        frozenset(event.event_id for event in group.events)
        for group in groups
    } == {
        frozenset({first_event_id}),
        frozenset({second_event_id}),
    }
    assert len({group.object_ref for group in groups}) == 2

    snapshot = _project(snapshot)
    relationship_facts = snapshot.derived_domain_views.relationships.facts
    assert len(relationship_facts) == 2
    assert {
        frozenset(fact.payload["event_refs"])
        for fact in relationship_facts
    } == {
        frozenset({first_event_id}),
        frozenset({second_event_id}),
    }

    feature_scopes = build_generic_scope_facts(
        snapshot,
        load_atom_specs()["ATOM-COERCIVE-CONTROL"],
    )
    assert len(feature_scopes) == 2
    assert {scope.segment_ids for scope in feature_scopes} == {
        ("s1",),
        ("s2",),
    }
