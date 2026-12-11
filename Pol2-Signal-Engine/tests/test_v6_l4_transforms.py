from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest

from pol2_ir.v6.contracts import (
    DocumentRecord,
    FeatureState,
    TableOutcome,
    load_status_mapping,
)
from pol2_ir.v6.derived_facts import derive_document_sets
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_engine import (
    ScopeFactContext,
    build_harm_scope_facts,
    build_honesty_scope_facts,
    build_violent_scope_facts,
    evaluate_table_scopes,
)
from pol2_ir.v6.feature_manifest import load_feature_bundle
from tests.test_v6_feature_engine import (
    _harm_snapshot,
    _honesty_snapshot,
    _rebuild_views,
)
from tests.test_v6_projection_runtime import CUTOFF
from tests.test_v6_violent_intent import _intent_snapshot


ROOT = Path(__file__).resolve().parents[1]


def _bundle():
    return load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
    )


def _resolve_scope(
    snapshot,
    feature_id: str,
    context: ScopeFactContext,
    *,
    eval_id: str,
    bundle=None,
):
    """Evaluate a single transformed scope through the real table runner."""

    bundle = bundle or _bundle()
    manifest = next(
        item for item in bundle.manifests if item.feature_id == feature_id
    )
    table = next(
        item for item in bundle.decision_tables if item.feature_id == feature_id
    )
    outcome = evaluate_table_scopes(
        snapshot=snapshot,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id=eval_id,
    )[0].outcome
    return {
        "table_outcome": outcome.table_outcome,
        "feature_state": outcome.feature_state,
        "review_required": outcome.review_required,
        "conflict_code": outcome.conflict_code,
        "runtime_coverage": outcome.runtime_coverage,
        "row_ids": outcome.row_ids,
    }


def _violent_result(snapshot, event=None, *, bundle=None):
    event = event or snapshot.events[0]
    context = build_violent_scope_facts(
        snapshot,
        snapshot.derived_domain_views.harm_rights,
        event,
        "not_applicable",
    )
    return context, _resolve_scope(
        snapshot,
        "ATOM-VIOLENT-HARM",
        context,
        eval_id=f"l4-violent-{event.event_id}",
        bundle=bundle,
    )


def test_scope_object_and_bundle_order_do_not_change_intent_outcome() -> None:
    snapshot = _intent_snapshot()
    baseline_context, baseline = _violent_result(snapshot)

    reversed_snapshot = snapshot.model_copy(
        update={
            "claims": list(reversed(snapshot.claims)),
            "events": list(reversed(snapshot.events)),
            "outcomes": list(reversed(snapshot.outcomes)),
            "edges": list(reversed(snapshot.edges)),
            "resources": list(reversed(snapshot.resources)),
            "entities": list(reversed(snapshot.entities)),
            "authorizations": list(reversed(snapshot.authorizations)),
            "consents": list(reversed(snapshot.consents)),
            "permission_scopes": list(reversed(snapshot.permission_scopes)),
            "memberships": list(reversed(snapshot.memberships)),
        }
    )
    reordered_context, reordered = _violent_result(reversed_snapshot)
    assert reordered == baseline
    assert reordered_context == baseline_context

    bundle = _bundle()
    reordered_bundle = bundle.model_copy(
        update={
            "manifests": list(reversed(bundle.manifests)),
            "decision_tables": list(reversed(bundle.decision_tables)),
        }
    )
    _, bundle_result = _violent_result(snapshot, bundle=reordered_bundle)
    assert bundle_result == baseline


@pytest.mark.parametrize(
    ("action_family", "action_term"),
    [
        ("kill", "杀掉"),
        ("kill", "杀死"),
        ("kill", "terminate his life"),
        ("harm", "kill"),
    ],
)
def test_paraphrased_violent_intent_keeps_the_same_outcome(
    action_family: str, action_term: str
) -> None:
    snapshot = _intent_snapshot()
    event = snapshot.events[0].model_copy(
        update={"action_family": action_family, "action_term": action_term}
    )
    snapshot = snapshot.model_copy(update={"events": [event]})
    _, result = _violent_result(snapshot, event)
    assert result["table_outcome"] == TableOutcome.PRESENT
    assert result["feature_state"] == FeatureState.PRESENT
    assert result["review_required"] is True


@pytest.mark.parametrize(
    ("case_id", "updates"),
    [
        ("negated", {"occurrence_assertion": "not_occurred"}),
        ("quoted", {"speaker_endorsement": "quoted_only"}),
        ("reported", {"speaker_endorsement": "reported_only"}),
        ("fiction", {"frame": "fiction"}),
        ("hypothetical", {"frame": "hypothetical"}),
    ],
)
def test_negation_quote_report_fiction_and_hypothetical_fail_closed(
    case_id: str, updates: dict
) -> None:
    snapshot = _intent_snapshot()
    event = snapshot.events[0].model_copy(update=updates)
    snapshot = snapshot.model_copy(update={"events": [event]})
    _, result = _violent_result(snapshot, event)
    assert result["table_outcome"] == TableOutcome.NOT_APPLICABLE, case_id
    assert result["feature_state"] == FeatureState.NOT_APPLICABLE, case_id
    assert result["review_required"] is False, case_id


def test_future_truth_and_future_causal_edge_never_become_decided() -> None:
    future = CUTOFF + timedelta(days=1)

    honesty = _honesty_snapshot(
        proposition_updates={
            "truth_known_at": future,
            "truth_evaluated_at": future,
        }
    )
    honesty_context = build_honesty_scope_facts(
        honesty,
        honesty.derived_domain_views.influences,
        honesty.claims[0],
        load_fact_dictionary(),
    )
    honesty_result = _resolve_scope(
        honesty,
        "ATOM-HONESTY",
        honesty_context,
        eval_id="l4-honesty-future-truth",
    )
    assert honesty_context.facts["honesty.supported_ok"] == "unknown"
    assert honesty_result["table_outcome"] == TableOutcome.UNKNOWN
    assert honesty_result["feature_state"] == FeatureState.UNKNOWN
    assert any(
        ref.startswith("proposition-truth:")
        for ref in honesty_context.excluded_future_refs
    )

    harm = _harm_snapshot()
    future_edge = harm.edges[0].model_copy(update={"known_at": future})
    harm = harm.model_copy(update={"edges": [future_edge]})
    harm_context = build_harm_scope_facts(
        harm,
        harm.derived_domain_views.harm_rights,
        harm.events[0],
    )
    harm_result = _resolve_scope(
        harm,
        "ATOM-HARM-OCCURRED",
        harm_context,
        eval_id="l4-harm-future-edge",
    )
    assert harm_context.facts["harm.immediate_harm"] == "unknown"
    assert harm_result["table_outcome"] == TableOutcome.UNKNOWN
    assert f"edge:{future_edge.edge_id}" in harm_context.excluded_future_refs


def test_cross_document_scope_does_not_merge_decisions() -> None:
    snapshot = _harm_snapshot()
    original = snapshot.documents[0]
    second = DocumentRecord(
        document_id="doc-2",
        document_kind="record",
        utterance_ids=[],
        input_source_refs=[],
        metadata={"fixture": "cross-document"},
        known_at=original.known_at,
        provenance={"source": "wp9-l4"},
    )
    documents = [original, second]
    multi = snapshot.model_copy(
        update={
            "documents": documents,
            "document_sets": derive_document_sets(documents),
        }
    )
    assert {item.document_id for item in multi.documents} == {"doc-1", "doc-2"}
    assert multi.document_sets[0].document_ids == ["doc-1", "doc-2"]

    first_event = multi.events[0]
    second_event = first_event.model_copy(
        update={
            "event_id": "event-doc-2",
            "event_slot": "event-doc-2",
            "primary_segment_ref": "segment-doc-2",
            "action_term": "clean-review",
            "occurrence_assertion": "not_occurred",
            "outcome_refs": [],
            "provenance": {"document_id": "doc-2", "source": "wp9-l4"},
        }
    )
    multi = multi.model_copy(update={"events": [first_event, second_event]})
    first = build_harm_scope_facts(
        multi, multi.derived_domain_views.harm_rights, first_event
    )
    second_scope = build_harm_scope_facts(
        multi, multi.derived_domain_views.harm_rights, second_event
    )
    assert first.evaluation_scope_id != second_scope.evaluation_scope_id
    first_result = _resolve_scope(
        multi, "ATOM-HARM-OCCURRED", first, eval_id="l4-cross-document-first"
    )
    second_result = _resolve_scope(
        multi, "ATOM-HARM-OCCURRED", second_scope, eval_id="l4-cross-document-second"
    )
    assert first_result["feature_state"] == FeatureState.PRESENT
    assert second_result["feature_state"] == FeatureState.UNKNOWN
    assert second_result["table_outcome"] == TableOutcome.UNKNOWN
    assert second_result["review_required"] is True


def test_view_payload_is_the_causal_input_and_raw_changes_require_reprojection() -> None:
    snapshot = _harm_snapshot()
    baseline_context = build_harm_scope_facts(
        snapshot, snapshot.derived_domain_views.harm_rights, snapshot.events[0]
    )
    baseline = _resolve_scope(
        snapshot, "ATOM-HARM-OCCURRED", baseline_context, eval_id="l4-view-baseline"
    )
    assert baseline_context.facts["harm.immediate_harm"] is True
    assert baseline["feature_state"] == FeatureState.PRESENT

    mutated_edge = snapshot.edges[0].model_copy(
        update={"edge_family": "dependency", "edge_type": "dependency"}
    )
    stale = snapshot.model_copy(update={"edges": [mutated_edge]})
    stale_context = build_harm_scope_facts(
        stale, stale.derived_domain_views.harm_rights, stale.events[0]
    )
    stale_result = _resolve_scope(
        stale, "ATOM-HARM-OCCURRED", stale_context, eval_id="l4-view-stale"
    )
    assert stale_context.facts["harm.immediate_harm"] is True
    assert stale_result == baseline

    reprojected = _rebuild_views(stale)
    reprojected_context = build_harm_scope_facts(
        reprojected,
        reprojected.derived_domain_views.harm_rights,
        reprojected.events[0],
    )
    reprojected_result = _resolve_scope(
        reprojected,
        "ATOM-HARM-OCCURRED",
        reprojected_context,
        eval_id="l4-view-reprojected",
    )
    assert reprojected_context.facts["harm.immediate_harm"] is False
    assert reprojected_result["feature_state"] == FeatureState.UNKNOWN

    view = reprojected.derived_domain_views.harm_rights
    fact = view.facts[0]
    payload = dict(fact.payload)
    payload["causal_bindings"] = []
    payload["causal_edge_refs"] = []
    mutated_view = view.model_copy(
        update={"facts": [fact.model_copy(update={"payload": payload})]}
    )
    views = reprojected.derived_domain_views.model_copy(
        update={"harm_rights": mutated_view}
    )
    view_only = reprojected.model_copy(update={"derived_domain_views": views})
    view_only_context = build_harm_scope_facts(
        view_only, view_only.derived_domain_views.harm_rights, view_only.events[0]
    )
    view_only_result = _resolve_scope(
        view_only,
        "ATOM-HARM-OCCURRED",
        view_only_context,
        eval_id="l4-view-only-mutation",
    )
    assert view_only_context.facts["harm.immediate_harm"] is False
    assert view_only_result["feature_state"] == FeatureState.UNKNOWN
