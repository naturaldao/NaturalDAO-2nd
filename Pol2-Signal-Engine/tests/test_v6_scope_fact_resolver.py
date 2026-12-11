from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from datetime import timedelta
from types import SimpleNamespace

from pol2_ir.v6.contracts import (
    DiscourseCueType,
    DiscourseDirection,
    DiscourseRelation,
    DiscourseRelationType,
    ExpressionAST,
    FactNamespace,
    FactRef,
    FeatureInputFact,
)
from pol2_ir.v6.decision_expression import (
    ExpressionRuntimeContext,
    TruthValue,
    UNKNOWN,
    evaluate_expression,
)
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.fact_dictionary import parse_selector
from pol2_ir.v6.feature_manifest import load_feature_bundle
from pol2_ir.v6.feature_engine import resolve_feature_dependencies
from pol2_ir.v6.scope_fact_resolver import (
    overlay_scope_facts,
    resolve_scope_fact_contract,
)
from tests.test_v6_feature_engine import (
    _context,
    _facts_for_code,
    _harm_snapshot,
    _honesty_snapshot,
)
from tests.test_v6_projection_runtime import CUTOFF


ROOT = Path(__file__).resolve().parents[1]


def _bundle():
    return load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
    )


def _manifest_with_single_fact(feature_id: str, fact: FeatureInputFact):
    manifest = next(
        item for item in _bundle().manifests if item.feature_id == feature_id
    )
    contract = manifest.required_fact_sets[0].model_copy(
        update={"facts": [fact]}
    )
    return manifest.model_copy(
        update={"required_fact_sets": [contract]}
    )


def _fact(
    *,
    selector: str,
    fact_type: str,
    cardinality: str,
    quantifier: str = "exists",
    selection_predicate: ExpressionAST | None = None,
    count_threshold: int | None = None,
    source_object_refs: list[FactRef] | None = None,
) -> FeatureInputFact:
    return FeatureInputFact(
        fact_id="F-TEST",
        selector=selector,
        source_layer="shared",
        type=fact_type,
        cardinality=cardinality,
        quantifier=quantifier,
        required=True,
        missing_policy="unknown",
        conflict_policy="to_unknown",
        evidence_threshold="present",
        known_at_gate="evidence_cutoff",
        source_object_refs=source_object_refs or [],
        allowed_values=None,
        selection_predicate=selection_predicate,
        count_threshold=count_threshold,
    )


def test_contract_resolution_reads_known_empty_view_collections() -> None:
    snapshot = _honesty_snapshot()
    manifest = next(
        item for item in _bundle().manifests if item.feature_id == "ATOM-HONESTY"
    )
    context = _context(
        kind="claim",
        scope_id=snapshot.claims[0].claim_id,
        facts=_facts_for_code("ATOM-HONESTY", "P"),
    )
    resolutions = resolve_scope_fact_contract(
        snapshot,
        manifest,
        context,
        load_fact_dictionary(),
    )
    withheld = next(
        item
        for item in resolutions
        if item.fact_id == "DV-INFLUENCES-INFORMATION_WITHHELD_LINKS"
    )
    assert withheld.state == "available"
    assert withheld.value == []
    assert withheld.source_refs
    assert withheld.evidence_ids


def test_required_helper_fact_missing_forces_unknown() -> None:
    snapshot = _harm_snapshot()
    bundle = _bundle()
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-CARE"
    )
    dictionary = load_fact_dictionary()
    entries = {
        key: entry
        for entry in dictionary.entries
        for key in (entry.fact_id, entry.selector)
    }
    facts: dict[str, bool] = {}
    for fact in manifest.required_fact_sets[0].facts:
        parsed = parse_selector(entries[fact.selector].selector)
        facts[".".join(parsed.tokens)] = True
    missing_path = "care.support_event"
    facts.pop(missing_path)
    context = _context(
        kind="event",
        scope_id=snapshot.events[0].event_id,
        facts=facts,
    )
    resolutions = resolve_scope_fact_contract(
        snapshot,
        manifest,
        context,
        dictionary,
    )
    resolved_fact = next(
        item for item in resolutions if item.runtime_path == missing_path
    )
    assert resolved_fact.state == "missing"
    overlaid, missing, conflicts = overlay_scope_facts(facts, resolutions)
    assert missing_path in missing
    assert overlaid[missing_path] == "unknown"
    assert not conflicts


def test_helper_unknown_value_remains_unknown_after_resolution() -> None:
    snapshot = _harm_snapshot()
    manifest = _manifest_with_single_fact(
        "ATOM-BOUNDARY-RESPECTED",
        _fact(
            selector="ref(feature_helper_facts, field=$.boundary.declared)",
            fact_type="boolean",
            cardinality="one",
        ),
    )
    context = _context(
        kind="relationship",
        scope_id="relationship-test",
        facts={"boundary.declared": UNKNOWN},
    )

    resolution = next(
        item
        for item in resolve_scope_fact_contract(
            snapshot,
            manifest,
            context,
            load_fact_dictionary(),
        )
        if item.runtime_path == "boundary.declared"
    )

    assert resolution.state == "unknown"
    assert resolution.value == "unknown"
    assert resolution.source_refs[0].fact_id == (
        "derived.helper.boundary.declared"
    )


def test_not_applicable_view_fact_yields_to_typed_scope_fallback() -> None:
    snapshot = _harm_snapshot()
    ai_roles = snapshot.derived_domain_views.ai_roles.model_copy(
        update={"view_status": "not_applicable", "facts": []}
    )
    snapshot = snapshot.model_copy(
        update={
            "derived_domain_views": snapshot.derived_domain_views.model_copy(
                update={"ai_roles": ai_roles}
            )
        }
    )
    bundle = _bundle()
    ai_manifest = next(
        item
        for item in bundle.manifests
        if item.feature_id == "ATOM-AI-FAKE-INTIMACY"
    )
    view_fact = next(
        fact
        for fact in ai_manifest.required_fact_sets[0].facts
        if fact.selector == "domain_view.ai_roles.relationship_claim_refs"
    )
    fallback_context = replace(
        _context(
            kind="event",
            scope_id=snapshot.events[0].event_id,
            facts={"ai_intimacy.relationship_claim": True},
        ),
        typed_fallback_allowed=True,
    )
    fallback = next(
        item
        for item in resolve_scope_fact_contract(
            snapshot,
            ai_manifest,
            fallback_context,
            load_fact_dictionary(),
        )
        if item.fact_id == view_fact.fact_id
    )
    assert fallback.state == "optional_missing"

    no_fallback = next(
        item
        for item in resolve_scope_fact_contract(
            snapshot,
            ai_manifest,
            replace(
                _context(
                    kind="event",
                    scope_id=snapshot.events[0].event_id,
                    facts={"unrelated.flag": False},
                ),
                typed_fallback_allowed=True,
            ),
            load_fact_dictionary(),
        )
        if item.fact_id == view_fact.fact_id
    )
    assert no_fallback.state == "missing"


def test_selection_predicate_filters() -> None:
    snapshot = _harm_snapshot(conflict=True)
    event = snapshot.events[0]
    predicate = ExpressionAST(
        op="in",
        fact="item.effect_direction",
        value=["decrease", "none"],
    )
    manifest = _manifest_with_single_fact(
        "ATOM-HARM-OCCURRED",
        _fact(
            selector="shared.outcome.outcome_id",
            fact_type="object_ref",
            cardinality="one_or_more",
            selection_predicate=predicate,
        ),
    )
    resolution = resolve_scope_fact_contract(
        snapshot,
        manifest,
        _context(
            kind="event",
            scope_id=event.event_id,
            facts={},
        ),
        load_fact_dictionary(),
    )[0]
    assert resolution.state == "available"
    assert resolution.value == sorted(item.outcome_id for item in snapshot.outcomes)
    assert {ref.object_ref for ref in resolution.source_refs} == {
        item.outcome_id for item in snapshot.outcomes
    }

    one_sided = _manifest_with_single_fact(
        "ATOM-HARM-OCCURRED",
        _fact(
            selector="shared.outcome.outcome_id",
            fact_type="object_ref",
            cardinality="one_or_more",
            selection_predicate=ExpressionAST(
                op="eq", fact="item.effect_direction", value="decrease"
            ),
        ),
    )
    selected = resolve_scope_fact_contract(
        snapshot,
        one_sided,
        _context(kind="event", scope_id=event.event_id, facts={}),
        load_fact_dictionary(),
    )[0]
    assert selected.value == [snapshot.outcomes[0].outcome_id]
    assert [ref.object_ref for ref in selected.source_refs] == [
        snapshot.outcomes[0].outcome_id
    ]


def test_count_quantifier() -> None:
    snapshot = _harm_snapshot(conflict=True)
    event = snapshot.events[0]
    predicate = ExpressionAST(
        op="in",
        fact="item.effect_direction",
        value=["decrease", "none"],
    )
    manifest = _manifest_with_single_fact(
        "ATOM-HARM-OCCURRED",
        _fact(
            selector="shared.outcome.outcome_id",
            fact_type="object_ref",
            cardinality="one_or_more",
            quantifier="count_eq",
            selection_predicate=predicate,
            count_threshold=2,
        ),
    )
    matched = resolve_scope_fact_contract(
        snapshot,
        manifest,
        _context(kind="event", scope_id=event.event_id, facts={}),
        load_fact_dictionary(),
    )[0]
    assert matched.state == "available"
    assert matched.value == 2

    too_high = _manifest_with_single_fact(
        "ATOM-HARM-OCCURRED",
        _fact(
            selector="shared.outcome.outcome_id",
            fact_type="object_ref",
            cardinality="one_or_more",
            quantifier="count_ge",
            selection_predicate=predicate,
            count_threshold=3,
        ),
    )
    unmet = resolve_scope_fact_contract(
        snapshot,
        too_high,
        _context(kind="event", scope_id=event.event_id, facts={}),
        load_fact_dictionary(),
    )[0]
    assert unmet.state == "conflict"
    assert unmet.value == 2
    assert unmet.reason == "quantifier_count_below_threshold"


def test_field_evidence_and_source_object_refs_are_consumed() -> None:
    snapshot = _harm_snapshot(conflict=True)
    event = snapshot.events[0]
    harm_outcome, clean_outcome = snapshot.outcomes
    field_evidence_id = snapshot.evidence_index[0].evidence_id
    field_evidence_outcome = harm_outcome.model_copy(
        update={
            "evidence_refs": [],
            "field_evidence": {"effect_direction": [field_evidence_id]},
        }
    )
    snapshot = snapshot.model_copy(
        update={"outcomes": [field_evidence_outcome, clean_outcome]}
    )
    field_manifest = _manifest_with_single_fact(
        "ATOM-HARM-OCCURRED",
        _fact(
            selector="shared.outcome.effect_direction",
            fact_type="enum",
            cardinality="one",
            source_object_refs=[
                FactRef(
                    fact_namespace=FactNamespace.SHARED,
                    fact_id="shared.outcome.effect_direction",
                    object_ref=harm_outcome.outcome_id,
                    schema_version=snapshot.schema_version,
                )
            ],
        ),
    )
    field_resolution = resolve_scope_fact_contract(
        snapshot,
        field_manifest,
        _context(kind="event", scope_id=event.event_id, facts={}),
        load_fact_dictionary(),
    )[0]
    assert field_resolution.state == "available"
    assert field_resolution.value == "decrease"
    assert field_resolution.evidence_ids == (field_evidence_id,)

    source_ref = FactRef(
        fact_namespace=FactNamespace.SHARED,
        fact_id="shared.outcome.outcome_id",
        object_ref=clean_outcome.outcome_id,
        schema_version=snapshot.schema_version,
    )
    source_manifest = _manifest_with_single_fact(
        "ATOM-HARM-OCCURRED",
        _fact(
            selector="shared.outcome.outcome_id",
            fact_type="object_ref",
            cardinality="one_or_more",
            source_object_refs=[source_ref],
        ),
    )
    source_resolution = resolve_scope_fact_contract(
        snapshot,
        source_manifest,
        _context(kind="event", scope_id=event.event_id, facts={}),
        load_fact_dictionary(),
    )[0]
    assert source_resolution.value == [clean_outcome.outcome_id]
    assert {ref.object_ref for ref in source_resolution.source_refs} == {
        clean_outcome.outcome_id
    }


def test_same_scope_and_relation_exists() -> None:
    segment_ref = lambda segment_id: FactRef(
        fact_namespace=FactNamespace.SEGMENTATION,
        fact_id="segment_ref",
        object_ref=segment_id,
        schema_version="pol2-v6-observation-snapshot-v1",
    )
    relation = DiscourseRelation(
        relation_id="relation-thread",
        from_fact_ref=segment_ref("segment-a"),
        to_fact_ref=segment_ref("segment-b"),
        relation_type=DiscourseRelationType.SAME_DISCOURSE_THREAD,
        direction=DiscourseDirection.FORWARD,
        cue_type=DiscourseCueType.IMPLICIT,
        relation_scope_span_refs=["segment-a", "segment-b"],
        first_visible_at=CUTOFF,
        closed_at=CUTOFF,
        known_at=CUTOFF,
        evidence_refs=["evidence-relation"],
    )
    runtime = ExpressionRuntimeContext(
        evaluation_scope_id="claim-current",
        object_ref="claim-current",
        segment_ids=frozenset({"segment-a"}),
        discourse_relation_ids=frozenset({relation.relation_id}),
        discourse_relations=(relation,),
    )
    same = evaluate_expression(
        ExpressionAST(op="same_scope", fact="candidate.scope_id"),
        {"candidate.scope_id": "claim-current"},
        runtime=runtime,
    )
    leaked = evaluate_expression(
        ExpressionAST(op="same_scope", fact="candidate.scope_id"),
        {"candidate.scope_id": ["claim-current", "claim-foreign"]},
        runtime=runtime,
    )
    related = evaluate_expression(
        ExpressionAST(op="relation_exists", fact="relation.requested"),
        {"relation.requested": "same_discourse_thread"},
        runtime=runtime,
    )
    absent_type = evaluate_expression(
        ExpressionAST(op="relation_exists", fact="relation.requested"),
        {"relation.requested": "contrast"},
        runtime=runtime,
    )
    wrong_scope = evaluate_expression(
        ExpressionAST(op="relation_exists", fact="relation.requested"),
        {"relation.requested": "same_discourse_thread"},
        runtime=ExpressionRuntimeContext(
            evaluation_scope_id="claim-current",
            object_ref="claim-current",
            segment_ids=frozenset({"segment-z"}),
            discourse_relation_ids=frozenset(),
            discourse_relations=(relation,),
        ),
    )
    assert same.value == TruthValue.TRUE
    assert leaked.value == TruthValue.FALSE
    assert related.value == TruthValue.TRUE
    assert absent_type.value == TruthValue.FALSE
    assert wrong_scope.value == TruthValue.FALSE


def test_missing_scope_owner_fails_closed_without_cross_scope_candidates() -> None:
    snapshot = _honesty_snapshot()
    manifest = next(
        item for item in _bundle().manifests if item.feature_id == "ATOM-HONESTY"
    )
    resolutions = resolve_scope_fact_contract(
        snapshot,
        manifest,
        _context(
            kind="claim",
            scope_id="claim-does-not-exist",
            facts={},
        ),
        load_fact_dictionary(),
    )
    assert not any(item.state == "available" for item in resolutions)
    assert any(item.state == "missing" for item in resolutions)


def test_missing_scope_owner_cannot_be_bypassed_by_pinned_view_refs() -> None:
    snapshot = _honesty_snapshot()
    view_fact = snapshot.derived_domain_views.influences.facts[0]
    fact = FeatureInputFact(
        fact_id="F-PINNED-VIEW",
        selector="domain_view.influences.identity_claim_refs",
        source_layer="domain_view",
        type="object_ref",
        cardinality="one_or_more",
        quantifier="exists",
        required=True,
        missing_policy="unknown",
        conflict_policy="to_unknown",
        evidence_threshold="present",
        known_at_gate="evidence_cutoff",
        source_object_refs=[
            FactRef(
                fact_namespace=FactNamespace.DOMAIN_VIEW,
                fact_id=view_fact.fact_id,
                object_ref=view_fact.source_object_refs[0].object_ref,
                schema_version=snapshot.schema_version,
            )
        ],
        allowed_values=None,
        selection_predicate=None,
        count_threshold=None,
    )
    manifest = _manifest_with_single_fact("ATOM-HONESTY", fact)
    resolution = resolve_scope_fact_contract(
        snapshot,
        manifest,
        _context(kind="claim", scope_id="claim-does-not-exist", facts={}),
        load_fact_dictionary(),
    )[0]
    assert resolution.state == "missing"


def test_integer_count_is_passed_to_the_decision_row_threshold() -> None:
    snapshot = _honesty_snapshot()
    claim = snapshot.claims[0].model_copy(update={"chain_depth": 1})
    snapshot = snapshot.model_copy(update={"claims": [claim]})
    manifest = _manifest_with_single_fact(
        "ATOM-HONESTY",
        _fact(
            selector="shared.claim.chain_depth",
            fact_type="integer",
            cardinality="one",
            quantifier="count_ge",
            count_threshold=2,
        ),
    )
    resolution = resolve_scope_fact_contract(
        snapshot,
        manifest,
        _context(kind="claim", scope_id=claim.claim_id, facts={}),
        load_fact_dictionary(),
    )[0]
    assert resolution.state == "available"
    assert resolution.value == 1


def test_future_evidence_cannot_satisfy_present_threshold() -> None:
    snapshot = _honesty_snapshot()
    evidence = snapshot.evidence_index[0].model_copy(
        update={"known_at": CUTOFF + timedelta(days=1)}
    )
    claim = snapshot.claims[0].model_copy(
        update={"evidence_refs": [evidence.evidence_id], "field_evidence": {}}
    )
    snapshot = snapshot.model_copy(
        update={"claims": [claim], "evidence_index": [evidence]}
    )
    manifest = _manifest_with_single_fact(
        "ATOM-HONESTY",
        _fact(
            selector="shared.claim.claim_id",
            fact_type="object_ref",
            cardinality="one",
        ),
    )
    resolution = resolve_scope_fact_contract(
        snapshot,
        manifest,
        _context(kind="claim", scope_id=claim.claim_id, facts={}),
        load_fact_dictionary(),
    )[0]
    assert resolution.state == "unknown"
    assert resolution.reason == "evidence_threshold_not_met"


def test_selection_predicate_rechecks_evidence_cutoff_after_filtering() -> None:
    snapshot = _harm_snapshot(conflict=True)
    event = snapshot.events[0]
    selected = snapshot.outcomes[0]
    future_evidence = snapshot.evidence_index[0].model_copy(
        update={
            "evidence_id": "selection-future-evidence",
            "known_at": CUTOFF + timedelta(days=1),
        }
    )
    selected = selected.model_copy(
        update={
            "evidence_refs": [future_evidence.evidence_id],
            "field_evidence": {},
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "outcomes": [selected, *snapshot.outcomes[1:]],
            "evidence_index": [*snapshot.evidence_index, future_evidence],
        }
    )
    manifest = _manifest_with_single_fact(
        "ATOM-HARM-OCCURRED",
        _fact(
            selector="shared.outcome.outcome_id",
            fact_type="object_ref",
            cardinality="one_or_more",
            selection_predicate=ExpressionAST(
                op="eq", fact="item.effect_direction", value="decrease"
            ),
        ),
    )
    resolution = resolve_scope_fact_contract(
        snapshot,
        manifest,
        _context(kind="event", scope_id=event.event_id, facts={}),
        load_fact_dictionary(),
    )[0]
    assert resolution.state == "unknown"
    assert resolution.reason == "evidence_threshold_not_met"


def test_not_applicable_missing_policy_is_not_silently_unknown() -> None:
    snapshot = _honesty_snapshot()
    manifest = next(
        item for item in _bundle().manifests if item.feature_id == "ATOM-HONESTY"
    )
    fact = _fact(
        selector="shared.claim.claim_id",
        fact_type="object_ref",
        cardinality="one",
    ).model_copy(update={"missing_policy": "not_applicable"})
    manifest = _manifest_with_single_fact("ATOM-HONESTY", fact)
    resolution = resolve_scope_fact_contract(
        snapshot,
        manifest,
        _context(kind="claim", scope_id="claim-does-not-exist", facts={}),
        load_fact_dictionary(),
    )[0]
    assert resolution.state == "not_applicable"


def test_dependency_scope_id_selector_is_consumed() -> None:
    snapshot = _harm_snapshot()
    bundle = _bundle()
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    dependency = manifest.feature_dependencies[0].model_copy(
        update={"dependency_scope_id_selector": "alias_event_id"}
    )
    manifest = manifest.model_copy(update={"feature_dependencies": [dependency]})
    resolved = resolve_feature_dependencies(
        manifest=manifest,
        snapshot=snapshot,
        evaluation_scope_kind="event",
        evaluation_scope_id="event-other",
        scope_facts={"event.alias_event_id": "event-selected"},
        scope_outcomes=[
            SimpleNamespace(
                feature_id="ATOM-HARM-OCCURRED",
                evaluation_scope_id="event-selected",
                feature_state="present",
            )
        ],
    )
    assert resolved[0].evaluation_scope_id == "event-selected"
    assert resolved[0].state == "present"

    missing = resolve_feature_dependencies(
        manifest=manifest,
        snapshot=snapshot,
        evaluation_scope_kind="event",
        evaluation_scope_id="event-other",
        scope_facts={},
        scope_outcomes=[
            SimpleNamespace(
                feature_id="ATOM-HARM-OCCURRED",
                evaluation_scope_id="event-other",
                feature_state="present",
            )
        ],
    )
    assert missing[0].evaluation_scope_id is None
    assert missing[0].state == "unknown"
    assert missing[0].blocking is True
