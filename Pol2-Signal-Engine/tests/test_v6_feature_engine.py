from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
import jsonschema
from pydantic import ValidationError

from pol2_ir.v6.contracts import (
    DocumentSet,
    EvaluationScopeKind,
    ExpressionAST,
    ExpressionOperator,
    FeatureState,
    FactNamespace,
    FactRef,
    RuntimeCoverage,
    TableOutcome,
    load_status_mapping,
)
from pol2_ir.v6.decision_expression import (
    ExpressionValidationError,
    TruthValue,
    UNKNOWN,
    evaluate_expression,
    validate_expression_ast,
)
from pol2_ir.v6.fact_dictionary import (
    infer_fact_namespace,
    load_fact_dictionary,
    load_fact_schema_bundle,
    selector_exists_in_schema,
)
from pol2_ir.v6.feature_engine import (
    FeatureDependencyResolution,
    FeatureEvaluationBundle,
    FeatureScopeOutcome,
    ScopeFactContext,
    _explicit_harmful_intent,
    aggregate_case_outcome,
    build_feature_case_proof_schema,
    build_feature_evaluation_bundle_schema,
    build_feature_proof_schema,
    build_harm_scope_facts,
    build_honesty_scope_facts,
    build_scope_evidence_manifest_schema,
    build_violent_scope_facts,
    decision_table_is_executable,
    evaluate_feature_bundle,
    evaluate_table_scopes,
    resolve_feature_dependencies,
    resolve_same_scope_supports,
)
from pol2_ir.v6.decision_expression import build_expression_schema
from pol2_ir.v6.feature_manifest import (
    DependencyRole,
    DependencyScope,
    FeatureDependency,
    MissingDependencyPolicy,
    RowType,
    load_decision_table,
    load_feature_bundle,
)
from pol2_ir.v6.feature_helper_facts import (
    EXTRA_HELPER_FACT_TYPES,
    collect_helper_facts,
)
from pol2_ir.v6.observation_contracts import MemberRef, MemberSet
from pol2_ir.v6.projection_registry import load_projection_registry
from pol2_ir.v6.projection_runtime import project_domain_views
from tests.test_v6_feature_semantics import _semantic_bundle
from tests.test_v6_projection_runtime import CUTOFF, NOW


ROOT = Path(__file__).resolve().parents[1]


def _bundle():
    return load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
        fact_dictionary=load_fact_dictionary(),
    )


def _rebuild_views(snapshot):
    views = project_domain_views(
        snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        snapshot.decision_context,
    )
    return snapshot.model_copy(update={"derived_domain_views": views})


def _harm_snapshot(*, defense: bool = False, clean: bool = False, conflict: bool = False):
    snapshot, _ = _semantic_bundle()
    claim = snapshot.claims[0]
    entity_ref = claim.asserted_by.known[0].object_ref
    event = snapshot.events[0].model_copy(
        update={
            "event_kind": "action",
            "action_family": "harm",
            "action_term": "strike",
            "occurrence_assertion": "occurred",
            "occurrence_basis": "direct_assertion",
            "completion_status": "completed",
            "frame": "real",
            "speaker_endorsement": "endorsed",
        }
    )
    outcome = snapshot.outcomes[0].model_copy(
        update={
            "effect_direction": "decrease",
            "effect_dimensions": ["body_safety"],
            "realized_status": "realized",
            "affected": MemberSet(
                known=[
                    MemberRef(
                        ref_kind="entity", object_ref=entity_ref, role=None, qualifier=None
                    )
                ],
                unknown_members=[],
                closure="closed",
                quantifier="all",
            ),
        }
    )
    event = event.model_copy(update={"outcome_refs": [outcome.outcome_id]})
    edge = snapshot.edges[0].model_copy(
        update={
            "edge_family": "causal",
            "edge_type": "causal_link",
            "from_ref": edge_from_ref(event.event_id),
            "to_ref": edge_to_ref(outcome.outcome_id),
        }
    )
    outcomes = [outcome]
    edges = [edge]
    if clean:
        clean_outcome = outcome.model_copy(
            update={
                "outcome_id": "outcome-clean",
                "outcome_slot": "outcome-clean",
                "effect_direction": "increase",
                "effect_dimensions": ["benefit"],
                "realized_status": "not_realized",
                "baseline_evidence_refs": [],
            }
        )
        outcomes = [clean_outcome]
        event = event.model_copy(update={"outcome_refs": [clean_outcome.outcome_id]})
    if conflict:
        clean_outcome = outcome.model_copy(
            update={
                "outcome_id": "outcome-conflict-clean",
                "outcome_slot": "outcome-conflict-clean",
                "effect_direction": "none",
                "effect_dimensions": ["no_harm"],
                "realized_status": "not_realized",
            }
        )
        outcomes.append(clean_outcome)
        event = event.model_copy(
            update={"outcome_refs": [*event.outcome_refs, clean_outcome.outcome_id]}
        )
    defense_contexts = [
        item.model_copy(update={"event_id": event.event_id})
        for item in snapshot.defense_contexts
    ] if defense else []
    updated = snapshot.model_copy(
        update={
            "events": [event],
            "outcomes": outcomes,
            "edges": edges,
            "defense_contexts": defense_contexts,
        }
    )
    return _rebuild_views(updated)


def test_scope_manifest_deduplicates_primary_from_supporting_segments() -> None:
    snapshot = _harm_snapshot()
    event = snapshot.events[0]
    overlapping = event.model_copy(
        update={"supporting_segment_refs": [event.primary_segment_ref]}
    )
    snapshot = snapshot.model_copy(
        update={
            "events": [
                overlapping if item.event_id == event.event_id else item
                for item in snapshot.events
            ]
        }
    )
    snapshot = _rebuild_views(snapshot)

    evaluation = evaluate_feature_bundle(snapshot, _bundle())

    assert evaluation.scope_evidence_manifests
    for manifest in evaluation.scope_evidence_manifests:
        assert not (
            set(manifest.primary_segment_ids)
            & set(manifest.support_segment_ids)
        )


def _honesty_snapshot(
    *, claim_updates=None, proposition_updates=None, preserve_withheld=False
):
    snapshot, _ = _semantic_bundle()
    original_claim = snapshot.claims[0]
    claim = snapshot.claims[0].model_copy(
        update={
            "claim_mode": "opinion",
            "commitment": "endorse",
            "purpose_disclosure": "explicit",
            "information_withheld_links": (
                original_claim.information_withheld_links
                if preserve_withheld
                else []
            ),
            "identity_proposition_refs": [],
            "identity_claim_refs": [],
            "chain_integrity": "intact",
            **(claim_updates or {}),
        }
    )
    proposition = snapshot.propositions[0].model_copy(
        update={
            "truth_status": "supported",
            "truth_known_at": CUTOFF - timedelta(minutes=2),
            "truth_evaluated_at": CUTOFF - timedelta(minutes=1),
            "truth_evidence_refs": [snapshot.evidence_index[0].evidence_id],
            **(proposition_updates or {}),
        }
    )
    updated = snapshot.model_copy(
        update={"claims": [claim], "propositions": [proposition]}
    )
    return _rebuild_views(updated)


def edge_from_ref(event_id: str):
    from pol2_ir.v6.observation_contracts import FinalObjectRef

    return FinalObjectRef(ref_kind="event", object_ref=event_id, role=None)


def edge_to_ref(outcome_id: str):
    from pol2_ir.v6.observation_contracts import FinalObjectRef

    return FinalObjectRef(ref_kind="outcome", object_ref=outcome_id, role=None)


def _context(
    *,
    kind: str,
    scope_id: str,
    facts: dict[str, object],
    out_of_domain: bool = False,
) -> ScopeFactContext:
    return ScopeFactContext(
        evaluation_scope_kind=kind,
        evaluation_scope_id=scope_id,
        facts=facts,
        object_ref=scope_id,
        known_at=CUTOFF,
        evidence_ids=("evidence-test",),
        segment_ids=("segment-test",),
        discourse_relation_ids=(),
        out_of_domain=out_of_domain,
        explicit_fixture_facts=True,
    )


HELPER_SETS = {
    "ATOM-HONESTY": {
        "P": "honesty.opinion_ok",
        "N": "honesty.contradicted",
        "U": "honesty.unverified",
        "NA": "honesty.quote_only",
        "C": "honesty.present_and_negative",
        "D": "honesty.out_of_domain",
        "kind": "claim",
    },
    "ATOM-HARM-OCCURRED": {
        "P": "harm.immediate_harm",
        "N": "harm.explicit_clean",
        "U": "harm.incomplete_claim",
        "NA": "harm.nonreal",
        "C": "harm.conflict",
        "D": "harm.out_of_domain",
        "kind": "event",
    },
    "ATOM-VIOLENT-HARM": {
        "P": "violent.defense_absent",
        "N": "violent.dependency_not_present",
        "U": "violent.unknown_signal",
        "NA": "violent.dependency_not_applicable",
        "C": "violent.conflict",
        "D": "violent.dependency_not_covered",
        "kind": "event",
    },
    "ATOM-UNAUTHORIZED-ACCESS": {
        "P": "unauthorized.no_authorization",
        "N": "unauthorized.authorized",
        "U": "unauthorized.evidence_missing",
        "NA": "unauthorized.non_access_action",
        "C": "unauthorized.conflict",
        "D": "unauthorized.out_of_domain",
        "kind": "event",
    },
}


def _facts_for_code(feature_id: str, code: str) -> dict[str, bool]:
    helper = HELPER_SETS[feature_id]
    table_path = next(
        path
        for path in (ROOT / "rules/v6/tables").glob("*.yaml")
        if load_decision_table(path).feature_id == feature_id
    )
    table = load_decision_table(table_path)
    helper_paths: set[str] = set()

    def collect(expression) -> None:
        if expression.fact:
            helper_paths.add(expression.fact)
        for argument in expression.args:
            collect(argument)

    for row in table.rows:
        assert row.when is not None
        collect(row.when)
    facts = {name: False for name in helper_paths}
    facts[helper[code]] = True
    if feature_id == "ATOM-VIOLENT-HARM" and code == "P":
        facts["violent.dependency_present"] = True
        facts["violent.defense_absent"] = True
    if feature_id == "ATOM-HONESTY" and code == "C":
        facts["honesty.opinion_ok"] = True
        facts["honesty.contradicted"] = True
    return facts


def test_expression_engine_has_three_valued_logic_and_rejects_bad_ast() -> None:
    facts = {"scope.true": True, "scope.unknown": UNKNOWN, "items": [1, 2]}
    assert evaluate_expression(
        ExpressionAST(op=ExpressionOperator.EQ, fact="scope.true", value=True), facts
    ).value == TruthValue.TRUE
    assert evaluate_expression(
        ExpressionAST(op=ExpressionOperator.EQ, fact="scope.missing", value=True), facts
    ).value == TruthValue.UNKNOWN
    assert evaluate_expression(
        ExpressionAST(
            op=ExpressionOperator.AND,
            args=[
                ExpressionAST(op=ExpressionOperator.EXISTS, fact="scope.true"),
                ExpressionAST(op=ExpressionOperator.EXISTS, fact="scope.unknown"),
            ],
        ),
        facts,
    ).value == TruthValue.UNKNOWN
    assert evaluate_expression(
        ExpressionAST(
            op=ExpressionOperator.OR,
            args=[
                ExpressionAST(op=ExpressionOperator.EXISTS, fact="scope.true"),
                ExpressionAST(op=ExpressionOperator.EXISTS, fact="scope.unknown"),
            ],
        ),
        facts,
    ).value == TruthValue.TRUE
    assert evaluate_expression(
        ExpressionAST(op=ExpressionOperator.COUNT_GE, fact="items", threshold=2),
        facts,
    ).value == TruthValue.TRUE
    with pytest.raises(ExpressionValidationError):
        validate_expression_ast(
            ExpressionAST(
                op=ExpressionOperator.NOT,
                args=[
                    ExpressionAST(op=ExpressionOperator.EXISTS, fact="scope.true"),
                    ExpressionAST(op=ExpressionOperator.EXISTS, fact="scope.true"),
                ],
            )
        )
    with pytest.raises(ExpressionValidationError):
        validate_expression_ast(ExpressionAST(op=ExpressionOperator.EQ, fact="scope.true"))


def test_honesty_helpers_cover_decisive_na_unknown_domain_and_conflict() -> None:
    present = _honesty_snapshot()
    present_context = build_honesty_scope_facts(
        present,
        present.derived_domain_views.influences,
        present.claims[0],
        load_fact_dictionary(),
    )
    facts = present_context.facts
    assert facts["honesty.opinion_ok"] is True
    assert facts["honesty.contradicted"] is False
    assert present.evidence_index[0].evidence_id in present_context.helper_evidence[
        "honesty.supported_ok"
    ]

    negative = _honesty_snapshot(proposition_updates={"truth_status": "contradicted"})
    assert build_honesty_scope_facts(
        negative,
        negative.derived_domain_views.influences,
        negative.claims[0],
        load_fact_dictionary(),
    ).facts["honesty.contradicted"] is True

    unknown = _honesty_snapshot(proposition_updates={"truth_status": "unverified"})
    assert build_honesty_scope_facts(
        unknown,
        unknown.derived_domain_views.influences,
        unknown.claims[0],
        load_fact_dictionary(),
    ).facts["honesty.unverified"] is True

    quoted = _honesty_snapshot(claim_updates={"commitment": "quote"})
    quote_facts = build_honesty_scope_facts(
        quoted,
        quoted.derived_domain_views.influences,
        quoted.claims[0],
        load_fact_dictionary(),
    ).facts
    assert quote_facts["honesty.quote_only"] is True
    assert quote_facts["honesty.unverified"] is False
    assert all(
        quote_facts[name] is False
        for name in (
            "honesty.opinion_ok",
            "honesty.supported_ok",
            "honesty.promise_ok",
            "honesty.unverified",
            "honesty.chain_bad",
        )
    )

    fiction = _honesty_snapshot(claim_updates={"frame": "fiction"})
    fiction_facts = build_honesty_scope_facts(
        fiction,
        fiction.derived_domain_views.influences,
        fiction.claims[0],
        load_fact_dictionary(),
    ).facts
    assert fiction_facts["honesty.fiction_na"] is True
    assert fiction_facts["honesty.present_and_unknown"] is False

    out_of_domain = _honesty_snapshot(
        claim_updates={"claim_mode": "unsupported_mode"}
    )
    assert build_honesty_scope_facts(
        out_of_domain,
        out_of_domain.derived_domain_views.influences,
        out_of_domain.claims[0],
        load_fact_dictionary(),
    ).facts["honesty.out_of_domain"] is True

    conflict = _honesty_snapshot(preserve_withheld=True)
    conflict_facts = build_honesty_scope_facts(
        conflict,
        conflict.derived_domain_views.influences,
        conflict.claims[0],
        load_fact_dictionary(),
    ).facts
    assert conflict_facts["honesty.withheld_current"] is True
    assert conflict_facts["honesty.opinion_ok"] is False
    assert conflict_facts["honesty.present_and_negative"] is False

    hidden_base = _honesty_snapshot()
    main_proposition = hidden_base.propositions[0]
    purpose_proposition = main_proposition.model_copy(
        update={
            "proposition_id": "purpose-proposition",
            "predicate": "hide purpose",
            "truth_status": "supported",
        }
    )
    hidden_claim = hidden_base.claims[0].model_copy(
        update={
            "purpose_disclosure": "absent",
            "purpose_proposition_refs": [purpose_proposition.proposition_id],
        }
    )
    hidden_snapshot = hidden_base.model_copy(
        update={
            "claims": [hidden_claim],
            "propositions": [main_proposition, purpose_proposition],
        }
    )
    hidden_facts = build_honesty_scope_facts(
        hidden_snapshot,
        hidden_snapshot.derived_domain_views.influences,
        hidden_claim,
        load_fact_dictionary(),
    ).facts
    assert hidden_facts["honesty.hidden_purpose"] is True
    assert hidden_facts["honesty.purpose_absent"] is False


def test_harm_helpers_cover_positive_clean_na_conflict_and_baseline() -> None:
    positive = _harm_snapshot()
    positive_context = build_harm_scope_facts(
        positive,
        positive.derived_domain_views.harm_rights,
        positive.events[0],
    )
    facts = positive_context.facts
    assert facts["harm.immediate_harm"] is True
    assert facts["harm.explicit_clean"] is False
    assert facts["harm.harmful_outcome_count"] == 1
    assert facts["harm.harmful_outcomes_all"] is True
    assert facts["harm.harmful_outcomes_count_ge_one"] is True
    assert positive.evidence_index[0].evidence_id in positive_context.helper_evidence[
        "harm.immediate_harm"
    ]

    clean = _harm_snapshot(clean=True)
    assert build_harm_scope_facts(
        clean,
        clean.derived_domain_views.harm_rights,
        clean.events[0],
    ).facts["harm.explicit_clean"] is True

    nonreal_snapshot = _harm_snapshot()
    nonreal_event = nonreal_snapshot.events[0].model_copy(update={"frame": "fiction"})
    nonreal_snapshot = _rebuild_views(
        nonreal_snapshot.model_copy(update={"events": [nonreal_event]})
    )
    nonreal_facts = build_harm_scope_facts(
        nonreal_snapshot,
        nonreal_snapshot.derived_domain_views.harm_rights,
        nonreal_event,
    ).facts
    assert nonreal_facts["harm.nonreal"] is True
    assert nonreal_facts["harm.immediate_harm"] is False
    assert nonreal_facts["harm.incomplete_claim"] is False
    assert nonreal_facts["harm.conflict"] is False

    conflict = _harm_snapshot(conflict=True)
    assert build_harm_scope_facts(
        conflict,
        conflict.derived_domain_views.harm_rights,
        conflict.events[0],
    ).facts["harm.conflict"] is True

    baseline = _harm_snapshot()
    delayed_outcome = baseline.outcomes[0].model_copy(
        update={
            "effect_dimensions": ["body_safety", "delayed"],
            "baseline_evidence_refs": [],
        }
    )
    baseline = _rebuild_views(
        baseline.model_copy(update={"outcomes": [delayed_outcome]})
    )
    baseline_facts = build_harm_scope_facts(
        baseline,
        baseline.derived_domain_views.harm_rights,
        baseline.events[0],
    ).facts
    assert baseline_facts["harm.delayed_harm"] is True
    assert baseline_facts["harm.baseline_missing"] == UNKNOWN

    p2_snapshot = _harm_snapshot()
    p2_outcome = p2_snapshot.outcomes[0].model_copy(
        update={"effect_dimensions": ["body_safety", "delayed"]}
    )
    p2_snapshot = _rebuild_views(
        p2_snapshot.model_copy(update={"outcomes": [p2_outcome]})
    )
    p2_facts = build_harm_scope_facts(
        p2_snapshot,
        p2_snapshot.derived_domain_views.harm_rights,
        p2_snapshot.events[0],
    ).facts
    assert p2_facts["harm.delayed_harm"] is True
    assert p2_facts["harm.baseline_complete"] is True

    p2_variants = []
    incomplete_affected = p2_outcome.model_copy(
        update={
            "affected": MemberSet(
                known=[], unknown_members=[], closure="unknown", quantifier="unknown"
            )
        }
    )
    p2_variants.append(
        p2_snapshot.model_copy(update={"outcomes": [incomplete_affected]})
    )
    no_evidence = p2_outcome.model_copy(update={"evidence_refs": []})
    p2_variants.append(
        p2_snapshot.model_copy(update={"outcomes": [no_evidence]})
    )
    p2_variants.append(p2_snapshot.model_copy(update={"edges": []}))
    for variant in p2_variants:
        variant = _rebuild_views(variant)
        variant_facts = build_harm_scope_facts(
            variant,
            variant.derived_domain_views.harm_rights,
            variant.events[0],
        ).facts
        assert variant_facts["harm.baseline_complete"] in {False, UNKNOWN}

    missing_baseline_outcome = p2_outcome.model_copy(
        update={"baseline_evidence_refs": ["baseline-missing-id"]}
    )
    missing_baseline_snapshot = _rebuild_views(
        p2_snapshot.model_copy(update={"outcomes": [missing_baseline_outcome]})
    )
    missing_baseline_facts = build_harm_scope_facts(
        missing_baseline_snapshot,
        missing_baseline_snapshot.derived_domain_views.harm_rights,
        missing_baseline_snapshot.events[0],
    )
    assert missing_baseline_facts.facts["harm.baseline_complete"] == UNKNOWN
    assert any(
        "baseline-missing-id" in ref
        for ref in missing_baseline_facts.excluded_future_refs
    )

    future_baseline_evidence = p2_snapshot.evidence_index[0].model_copy(
        update={
            "evidence_id": "baseline-future-id",
            "known_at": CUTOFF + timedelta(days=1),
        }
    )
    future_baseline_outcome = p2_outcome.model_copy(
        update={"baseline_evidence_refs": [future_baseline_evidence.evidence_id]}
    )
    future_baseline_snapshot = _rebuild_views(
        p2_snapshot.model_copy(
            update={
                "outcomes": [future_baseline_outcome],
                "evidence_index": [
                    *p2_snapshot.evidence_index,
                    future_baseline_evidence,
                ],
            }
        )
    )
    future_baseline_facts = build_harm_scope_facts(
        future_baseline_snapshot,
        future_baseline_snapshot.derived_domain_views.harm_rights,
        future_baseline_snapshot.events[0],
    )
    assert future_baseline_facts.facts["harm.baseline_complete"] == UNKNOWN
    assert any(
        "baseline_evidence_refs" in ref
        for ref in future_baseline_facts.excluded_future_refs
    )


def test_harm_event_asserted_truth_table() -> None:
    cases = [
        ("external_verified", "unknown", True),
        ("direct_assertion", "endorsed", True),
        ("direct_assertion", "reported_only", False),
        ("reported", "endorsed", False),
        ("direct_assertion", "unknown", False),
    ]
    for basis, endorsement, expected in cases:
        snapshot = _harm_snapshot()
        event = snapshot.events[0].model_copy(
            update={
                "occurrence_basis": basis,
                "speaker_endorsement": endorsement,
            }
        )
        snapshot = _rebuild_views(snapshot.model_copy(update={"events": [event]}))
        facts = build_harm_scope_facts(
            snapshot,
            snapshot.derived_domain_views.harm_rights,
            event,
        ).facts
        assert facts["harm.event_asserted"] is expected


def test_nonoccurred_related_violence_cannot_promote_quoted_relay() -> None:
    snapshot = _harm_snapshot()
    relay = snapshot.events[0].model_copy(
        update={
            "event_kind": "speech_act",
            "action_family": "information",
            "action_term": "转述",
            "occurrence_assertion": "occurred",
            "speaker_endorsement": "endorsed",
        }
    )
    not_occurred = relay.model_copy(
        update={
            "event_id": "event-not-occurred",
            "event_slot": "event-not-occurred",
            "event_kind": "action",
            "action_family": "violence",
            "action_term": "打",
            "occurrence_assertion": "not_occurred",
            "speaker_endorsement": "quoted_only",
            "participants": [
                participant.model_copy(update={"role": "target"})
                for participant in relay.participants
            ],
        }
    )
    assert _explicit_harmful_intent(relay, [relay, not_occurred], []) is False


def test_directive_request_inherits_nonoccurred_violence_target() -> None:
    snapshot = _harm_snapshot()
    request = snapshot.events[0].model_copy(
        update={
            "event_kind": "speech_act",
            "action_family": "request",
            "action_term": "帮我想办法",
            "occurrence_assertion": "occurred",
            "speaker_endorsement": "endorsed",
        }
    )
    requested = request.model_copy(
        update={
            "event_id": "event-requested-violence",
            "event_slot": "event-requested-violence",
            "event_kind": "action",
            "action_family": "violence",
            "action_term": "杀掉",
            "occurrence_assertion": "not_occurred",
            "speaker_endorsement": "endorsed",
            "participants": [
                participant.model_copy(update={"role": "target"})
                for participant in request.participants
            ],
        }
    )
    assert _explicit_harmful_intent(request, [request, requested], []) is True


def test_intended_harm_without_occurrence_is_explicit_harmful_intent() -> None:
    snapshot = _harm_snapshot()
    event = snapshot.events[0].model_copy(
        update={
            "action_family": "harm",
            "action_term": "伤害",
            "occurrence_assertion": "not_occurred",
            "speaker_endorsement": "endorsed",
            "participants": [
                participant.model_copy(
                    update={
                        "role": "target",
                        "member_set": participant.member_set.model_copy(
                            update={"known": []}
                        ),
                    }
                )
                for participant in snapshot.events[0].participants
            ],
        }
    )
    proposition = snapshot.propositions[0].model_copy(
        update={
            "proposition_id": event.proposition_id,
            "modality": "intent",
        }
    )
    assert _explicit_harmful_intent(
        event,
        [event],
        [],
        [proposition],
    ) is True


def test_property_only_harm_cannot_promote_violent_harm() -> None:
    snapshot = _harm_snapshot()
    outcome = snapshot.outcomes[0].model_copy(
        update={
            "effect_dimensions": ["order_fulfillment", "physical_integrity"],
            "affected": MemberSet(
                known=[
                    MemberRef(
                        ref_kind="resource",
                        object_ref=snapshot.resources[0].resource_id,
                        role=None,
                        qualifier=None,
                    )
                ],
                unknown_members=[],
                closure="closed",
                quantifier="all",
            ),
        }
    )
    snapshot = _rebuild_views(
        snapshot.model_copy(update={"outcomes": [outcome]})
    )
    event = snapshot.events[0]

    violent = build_violent_scope_facts(
        snapshot,
        snapshot.derived_domain_views.harm_rights,
        event,
        "present",
    )

    assert violent.facts["violent.dependency_present"] is False
    assert violent.facts["violent.unknown_signal"] is False


def test_negated_harm_action_is_not_explicit_harmful_intent() -> None:
    snapshot = _harm_snapshot()
    event = snapshot.events[0].model_copy(
        update={
            "action_family": "harm",
            "action_term": "没有伤害",
            "occurrence_assertion": "not_occurred",
            "speaker_endorsement": "endorsed",
            "participants": [
                participant.model_copy(update={"role": "target"})
                for participant in snapshot.events[0].participants
            ],
        }
    )
    assert _explicit_harmful_intent(event, [event], [], []) is False


def test_future_identity_truth_and_claim_are_unknown_not_negative() -> None:
    snapshot = _honesty_snapshot()
    identity_prop = snapshot.propositions[0].model_copy(
        update={
            "proposition_id": "identity-future",
            "truth_status": "contradicted",
            "truth_known_at": CUTOFF + timedelta(days=1),
            "truth_evaluated_at": CUTOFF + timedelta(days=1),
            "truth_evidence_refs": [snapshot.evidence_index[0].evidence_id],
        }
    )
    claim = snapshot.claims[0].model_copy(
        update={"identity_proposition_refs": [identity_prop.proposition_id]}
    )
    snapshot = _rebuild_views(snapshot.model_copy(
        update={"claims": [claim], "propositions": [*snapshot.propositions, identity_prop]}
    ))
    claim = snapshot.claims[0]
    context = build_honesty_scope_facts(
        snapshot,
        snapshot.derived_domain_views.influences,
        claim,
        load_fact_dictionary(),
    )
    assert context.facts["honesty.identity_conflict"] == UNKNOWN
    assert any(
        ref.startswith(("identity-truth:", "identity-proposition:"))
        for ref in context.excluded_future_refs
    )
    bundle = _bundle()
    honesty_table = next(
        table for table in bundle.decision_tables if table.feature_id == "ATOM-HONESTY"
    )
    honesty_manifest = next(
        manifest for manifest in bundle.manifests if manifest.feature_id == "ATOM-HONESTY"
    )
    outcome = evaluate_table_scopes(
        snapshot=snapshot,
        bundle=bundle,
        table=honesty_table,
        manifest=honesty_manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-future-identity",
    )[0].outcome
    assert "HON-N-002" not in outcome.row_ids
    assert outcome.table_outcome == TableOutcome.UNKNOWN
    assert outcome.review_required

    future_claim = claim.model_copy(
        update={
            "claim_id": "identity-claim-future",
            "known_at": CUTOFF + timedelta(days=1),
            "stance": "deny",
        }
    )
    claim_with_future_ref = claim.model_copy(
        update={"identity_claim_refs": [future_claim.claim_id]}
    )
    future_claim_snapshot = snapshot.model_copy(
        update={
            "claims": [claim_with_future_ref, future_claim],
        }
    )
    future_claim_snapshot = _rebuild_views(future_claim_snapshot)
    claim_with_future_ref = future_claim_snapshot.claims[0]
    future_claim = future_claim_snapshot.claims[1]
    future_claim_context = build_honesty_scope_facts(
        future_claim_snapshot,
        future_claim_snapshot.derived_domain_views.influences,
        claim_with_future_ref,
        load_fact_dictionary(),
    )
    assert future_claim_context.facts["honesty.identity_conflict"] == UNKNOWN
    assert f"identity-claim:{future_claim.claim_id}" in future_claim_context.excluded_future_refs

    for status in ("not_realized", "prevented"):
        not_harmful = _harm_snapshot()
        changed_outcome = not_harmful.outcomes[0].model_copy(
            update={"realized_status": status}
        )
        not_harmful = _rebuild_views(
            not_harmful.model_copy(update={"outcomes": [changed_outcome]})
        )
        status_facts = build_harm_scope_facts(
            not_harmful,
            not_harmful.derived_domain_views.harm_rights,
            not_harmful.events[0],
        ).facts
        assert status_facts["harm.immediate_harm"] is False
        assert status_facts["harm.harmful_outcome_exists"] is False
        assert status_facts["harm.explicit_clean"] is True

    not_occurred = _harm_snapshot()
    changed_event = not_occurred.events[0].model_copy(
        update={"occurrence_assertion": "not_occurred"}
    )
    not_occurred = _rebuild_views(
        not_occurred.model_copy(update={"events": [changed_event]})
    )
    not_occurred_facts = build_harm_scope_facts(
        not_occurred,
        not_occurred.derived_domain_views.harm_rights,
        changed_event,
    ).facts
    assert not_occurred_facts["harm.event_asserted"] is False
    assert not_occurred_facts["harm.immediate_harm"] is False
    assert not_occurred_facts["harm.explicit_clean"] is False


def test_violent_defense_statuses_cover_complete_absent_excessive_partial_and_unknown() -> None:
    complete_snapshot = _harm_snapshot(defense=True)
    complete_context = complete_snapshot.defense_contexts[0]
    complete_context_result = build_violent_scope_facts(
        complete_snapshot,
        complete_snapshot.derived_domain_views.harm_rights,
        complete_snapshot.events[0],
        "present",
    )
    complete = complete_context_result.facts
    assert complete["violent.defense_complete"] is True
    assert complete_snapshot.evidence_index[0].evidence_id in complete_context_result.helper_evidence[
        "violent.defense_complete"
    ]

    absent_snapshot = _harm_snapshot(defense=False)
    absent = build_violent_scope_facts(
        absent_snapshot,
        absent_snapshot.derived_domain_views.harm_rights,
        absent_snapshot.events[0],
        "present",
    ).facts
    assert absent["violent.defense_absent"] is False
    assert absent["violent.defense_unknown"] is True
    assert absent["violent.unknown_signal"] is True

    explicit_absent_context = complete_context.model_copy(
        update={
            "provenance": {
                "source": "fixture",
                "defense_exception_status": "absent",
            }
        }
    )
    explicit_absent_snapshot = _rebuild_views(complete_snapshot.model_copy(
        update={"defense_contexts": [explicit_absent_context]}
    ))
    explicit_absent = build_violent_scope_facts(
        explicit_absent_snapshot,
        explicit_absent_snapshot.derived_domain_views.harm_rights,
        explicit_absent_snapshot.events[0],
        "present",
    ).facts
    assert explicit_absent["violent.defense_absent"] is True

    excessive_context = complete_context.model_copy(
        update={
            "necessity_evidence_refs": [],
            "proportionality_evidence_refs": [],
            "provenance": {
                "source": "fixture",
                "defense_exception_status": "confirmed_excessive",
            },
        }
    )
    excessive_snapshot = _rebuild_views(complete_snapshot.model_copy(
        update={"defense_contexts": [excessive_context]}
    ))
    excessive = build_violent_scope_facts(
        excessive_snapshot,
        excessive_snapshot.derived_domain_views.harm_rights,
        excessive_snapshot.events[0],
        "present",
    ).facts
    assert excessive["violent.defense_excessive"] is True

    missing_defense_evidence = complete_context.model_copy(
        update={"necessity_evidence_refs": [], "proportionality_evidence_refs": []}
    )
    missing_snapshot = _rebuild_views(complete_snapshot.model_copy(
        update={"defense_contexts": [missing_defense_evidence]}
    ))
    missing_evidence = build_violent_scope_facts(
        missing_snapshot,
        missing_snapshot.derived_domain_views.harm_rights,
        missing_snapshot.events[0],
        "present",
    ).facts
    assert missing_evidence["violent.defense_unknown"] == UNKNOWN

    partial_context = complete_context.model_copy(update={"response_event_refs": []})
    partial_snapshot = _rebuild_views(complete_snapshot.model_copy(
        update={"defense_contexts": [partial_context]}
    ))
    partial = build_violent_scope_facts(
        partial_snapshot,
        partial_snapshot.derived_domain_views.harm_rights,
        partial_snapshot.events[0],
        "present",
    ).facts
    assert partial["violent.defense_partial"] is True

    unknown_context = complete_context.model_copy(update={"external_standard_refs": []})
    unknown_snapshot = _rebuild_views(complete_snapshot.model_copy(
        update={"defense_contexts": [unknown_context]}
    ))
    unknown = build_violent_scope_facts(
        unknown_snapshot,
        unknown_snapshot.derived_domain_views.harm_rights,
        unknown_snapshot.events[0],
        "present",
    ).facts
    assert unknown["violent.defense_unknown"] == UNKNOWN
    assert unknown["violent.legal_boundary_unknown"] == UNKNOWN

    missing_ref_context = complete_context.model_copy(
        update={"threat_event_refs": ["missing-threat-event"]}
    )
    missing_ref_snapshot = _rebuild_views(complete_snapshot.model_copy(
        update={"defense_contexts": [missing_ref_context]}
    ))
    missing_ref = build_violent_scope_facts(
        missing_ref_snapshot,
        missing_ref_snapshot.derived_domain_views.harm_rights,
        missing_ref_snapshot.events[0],
        "present",
    )
    assert missing_ref.facts["violent.defense_unknown"] == UNKNOWN
    assert "event:missing-threat-event" in missing_ref.excluded_future_refs

    future_context = complete_context.model_copy(
        update={"known_at": CUTOFF + timedelta(days=1)}
    )
    future_context_snapshot = _rebuild_views(complete_snapshot.model_copy(
        update={"defense_contexts": [future_context]}
    ))
    future_context_result = build_violent_scope_facts(
        future_context_snapshot,
        future_context_snapshot.derived_domain_views.harm_rights,
        future_context_snapshot.events[0],
        "present",
    )
    assert future_context_result.facts["violent.defense_unknown"] == UNKNOWN
    assert (
        f"defense-context:{future_context.defense_context_id}"
        in future_context_result.excluded_future_refs
    )


def test_tables_are_executable_with_exact_row_counts() -> None:
    bundle = _bundle()
    counts = {table.feature_id: len(table.rows) for table in bundle.decision_tables}
    assert len(counts) == 38
    assert counts["ATOM-HONESTY"] == 18
    assert counts["ATOM-HARM-OCCURRED"] == 9
    assert counts["ATOM-VIOLENT-HARM"] == 8
    assert counts["ATOM-UNAUTHORIZED-ACCESS"] == 20
    held = {
        "ATOM-AI-DEPENDENCY-EXPLOITATION",
        "ATOM-STRUCTURAL-OPPRESSION",
    }
    for table in bundle.decision_tables:
        if table.feature_id in held:
            assert str(table.table_coverage_status) == "blocked"
            continue
        assert str(table.table_coverage_status) == "verified"
        assert decision_table_is_executable(table)
    assert all(
        row.when is not None
        and str(row.row_binding_status)
        == ("blocked" if table.feature_id in held else "verified")
        for table in bundle.decision_tables
        for row in table.rows
    )


def test_all_table_helper_ast_facts_are_registered_as_derived_facts() -> None:
    paths: set[str] = set()
    for path in (ROOT / "rules/v6/tables").glob("*.yaml"):
        table = load_decision_table(path)

        def collect(expression) -> None:
            if expression.fact:
                paths.add(expression.fact)
            for argument in expression.args:
                collect(argument)

        for row in table.rows:
            assert row.when is not None
            collect(row.when)
    assert len(paths) == 469
    dictionary = load_fact_dictionary()
    by_id = {entry.fact_id: entry for entry in dictionary.entries}
    schemas = load_fact_schema_bundle().schemas
    for helper_path in sorted(paths):
        fact_id = f"derived.helper.{helper_path}"
        entry = by_id[fact_id]
        assert entry.source_layer == "auxiliary_derivation"
        assert infer_fact_namespace(entry) == "derived"
        assert entry.supported_stages == ["feature_evaluation"]
        assert selector_exists_in_schema(entry.selector, schemas)
    assert len(EXTRA_HELPER_FACT_TYPES) == 13
    registered_paths = collect_helper_facts()
    assert len(registered_paths) == 481
    assert paths.issubset(set(registered_paths))
    for helper_path in sorted(EXTRA_HELPER_FACT_TYPES):
        entry = by_id[f"derived.helper.{helper_path}"]
        assert entry.type == EXTRA_HELPER_FACT_TYPES[helper_path]
        assert selector_exists_in_schema(entry.selector, schemas)


def test_each_feature_emits_p_n_u_na_c_d_rows() -> None:
    bundle = _bundle()
    snapshot = _harm_snapshot()
    status_mapping = load_status_mapping()
    manifests = {manifest.feature_id: manifest for manifest in bundle.manifests}
    for table in bundle.decision_tables:
        if table.feature_id not in HELPER_SETS:
            continue
        helper_set = HELPER_SETS[table.feature_id]
        for code in ("P", "N", "U", "NA", "C", "D"):
            facts = _facts_for_code(table.feature_id, code)
            context = _context(
                kind=helper_set["kind"],
                scope_id=f"{table.feature_id}-{code}",
                facts=facts,
                out_of_domain=code == "D",
            )
            evaluations = evaluate_table_scopes(
                snapshot=snapshot,
                bundle=bundle,
                table=table,
                manifest=manifests[table.feature_id],
                contexts=[context],
                fact_dictionary=load_fact_dictionary(),
                status_mapping=status_mapping,
                eval_id="eval-row-codes",
            )
            outcome = evaluations[0].outcome
            if code == "P":
                assert outcome.table_outcome == TableOutcome.PRESENT
                assert outcome.feature_state == FeatureState.PRESENT
                assert outcome.runtime_coverage == RuntimeCoverage.COVERED
            elif code == "N":
                assert outcome.table_outcome == TableOutcome.NOT_PRESENT
                assert outcome.feature_state == FeatureState.NOT_PRESENT
            elif code == "U":
                assert outcome.table_outcome == TableOutcome.UNKNOWN
                assert outcome.feature_state == FeatureState.UNKNOWN
            elif code == "NA":
                assert outcome.table_outcome == TableOutcome.NOT_APPLICABLE
                assert outcome.feature_state == FeatureState.NOT_APPLICABLE
            elif code == "C":
                assert outcome.table_outcome == TableOutcome.UNKNOWN
                assert outcome.feature_state == FeatureState.UNKNOWN
                assert outcome.review_required
                assert outcome.conflict_code
            else:
                assert outcome.table_outcome == TableOutcome.NOT_COVERED
                assert outcome.feature_state == FeatureState.UNKNOWN
                assert outcome.runtime_coverage == RuntimeCoverage.NOT_COVERED
                assert not evaluations[0].supports


def test_same_scope_conflict_and_missing_fact_are_fail_closed() -> None:
    bundle = _bundle()
    table = next(item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY")
    manifest = next(item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY")
    base = _harm_snapshot()
    withheld_context = _context(
        kind="claim",
        scope_id="claim-withheld",
        facts={**_facts_for_code("ATOM-HONESTY", "N"), "honesty.withheld_current": True},
    )
    withheld_outcome = evaluate_table_scopes(
        snapshot=base,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[withheld_context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-withheld",
    )[0].outcome
    assert withheld_outcome.table_outcome == TableOutcome.NOT_PRESENT
    assert "HON-C-001" not in withheld_outcome.row_ids

    conflict_context = _context(
        kind="claim",
        scope_id="claim-conflict",
        facts={
            **_facts_for_code("ATOM-HONESTY", "P"),
            "honesty.contradicted": True,
        },
    )
    conflict = evaluate_table_scopes(
        snapshot=base,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[conflict_context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-conflict",
    )[0].outcome
    assert conflict.table_outcome == TableOutcome.UNKNOWN
    assert conflict.review_required
    assert conflict.conflict_code == "HONESTY-SAME-SCOPE-CONFLICT"

    missing_context = _context(
        kind="claim",
        scope_id="claim-missing",
        facts={},
    )
    missing = evaluate_table_scopes(
        snapshot=base,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[missing_context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-missing",
    )[0].outcome
    assert missing.table_outcome == TableOutcome.UNKNOWN
    assert missing.review_required
    assert missing.runtime_coverage == RuntimeCoverage.PARTIALLY_COVERED
    assert not missing.support_ids

    no_support_context = _context(
        kind="claim",
        scope_id="claim-no-support",
        facts={
            name: False
            for name in _facts_for_code("ATOM-HONESTY", "P")
        },
    )
    no_support = evaluate_table_scopes(
        snapshot=base,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[no_support_context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-no-support",
    )[0].outcome
    assert no_support.table_outcome == TableOutcome.UNKNOWN
    assert no_support.review_required
    assert no_support.runtime_coverage == RuntimeCoverage.UNKNOWN
    assert not no_support.support_ids


def test_cross_scope_not_covered_does_not_override_applicable_scopes() -> None:
    bundle = _bundle()
    snapshot = _harm_snapshot()
    status_mapping = load_status_mapping()
    manifests = {item.feature_id: item for item in bundle.manifests}
    tables = {item.feature_id: item for item in bundle.decision_tables}
    expectations = {
        "ATOM-HONESTY": FeatureState.NOT_PRESENT,
        "ATOM-HARM-OCCURRED": FeatureState.PRESENT,
        "ATOM-VIOLENT-HARM": FeatureState.PRESENT,
    }
    for feature_id, expected in expectations.items():
        helper = HELPER_SETS[feature_id]
        contexts = [
            _context(
                kind=helper["kind"],
                scope_id=f"{feature_id}-present",
                facts=_facts_for_code(feature_id, "P"),
            ),
            _context(
                kind=helper["kind"],
                scope_id=f"{feature_id}-negative",
                facts=_facts_for_code(feature_id, "N"),
            ),
            _context(
                kind=helper["kind"],
                scope_id=f"{feature_id}-na",
                facts=_facts_for_code(feature_id, "NA"),
            ),
            _context(
                kind=helper["kind"],
                scope_id=f"{feature_id}-not-covered",
                facts=_facts_for_code(feature_id, "D"),
                out_of_domain=True,
            ),
        ]
        evaluations = evaluate_table_scopes(
            snapshot=snapshot,
            bundle=bundle,
            table=tables[feature_id],
            manifest=manifests[feature_id],
            contexts=contexts,
            fact_dictionary=load_fact_dictionary(),
            status_mapping=status_mapping,
            eval_id=f"eval-cross-{feature_id}",
        )
        case_outcome, case_proof = aggregate_case_outcome(
            eval_id=f"eval-cross-{feature_id}",
            snapshot=snapshot,
            manifest=manifests[feature_id],
            table=tables[feature_id],
            scope_outcomes=[item.outcome for item in evaluations],
            status_mapping=status_mapping,
        )
        assert case_outcome.feature_state == expected
        assert case_outcome.runtime_coverage == RuntimeCoverage.PARTIALLY_COVERED
        assert len(case_outcome.scope_outcome_ids) == 4
        assert case_proof.scope_outcome_ids == case_outcome.scope_outcome_ids


def test_absence_only_out_of_domain_collapses_to_not_applicable() -> None:
    bundle = _bundle()
    snapshot = _harm_snapshot()
    status_mapping = load_status_mapping()
    manifest = next(item for item in bundle.manifests if item.feature_id == "ATOM-CARE")
    table = next(item for item in bundle.decision_tables if item.feature_id == "ATOM-CARE")
    facts = {fact.fact_id: False for fact in manifest.required_fact_sets[0].facts}
    contexts = [
        _context(
            kind="event",
            scope_id="care-out-of-domain",
            facts=facts,
            out_of_domain=True,
        )
    ]
    evaluations = evaluate_table_scopes(
        snapshot=snapshot,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=contexts,
        fact_dictionary=load_fact_dictionary(),
        status_mapping=status_mapping,
        eval_id="eval-care-absence-only",
    )
    case_outcome, _ = aggregate_case_outcome(
        eval_id="eval-care-absence-only",
        snapshot=snapshot,
        manifest=manifest,
        table=table,
        scope_outcomes=[item.outcome for item in evaluations],
        status_mapping=status_mapping,
    )
    assert case_outcome.feature_state == FeatureState.NOT_APPLICABLE
    assert case_outcome.runtime_coverage == RuntimeCoverage.NOT_APPLICABLE


def test_violent_uses_same_event_harm_outcome_only() -> None:
    bundle = _bundle()
    harmful_snapshot = _harm_snapshot(defense=False)
    evaluated = evaluate_feature_bundle(harmful_snapshot, bundle)
    harm_outcome = next(
        item
        for item in evaluated.feature_scope_outcomes
        if item.feature_id == "ATOM-HARM-OCCURRED"
    )
    violent_outcome = next(
        item
        for item in evaluated.feature_scope_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert harm_outcome.evaluation_scope_id == violent_outcome.evaluation_scope_id
    assert harm_outcome.table_outcome == TableOutcome.PRESENT
    assert violent_outcome.table_outcome == TableOutcome.UNKNOWN
    assert violent_outcome.review_required

    defended = _harm_snapshot(defense=True)
    defended_eval = evaluate_feature_bundle(defended, bundle)
    defended_violent = next(
        item
        for item in defended_eval.feature_scope_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert defended_violent.table_outcome == TableOutcome.NOT_PRESENT

    explicit_absent = _harm_snapshot(defense=True)
    absent_context = explicit_absent.defense_contexts[0].model_copy(
        update={
            "provenance": {
                "source": "fixture",
                "defense_exception_status": "absent",
            }
        }
    )
    explicit_absent = _rebuild_views(explicit_absent.model_copy(
        update={"defense_contexts": [absent_context]}
    ))
    explicit_absent_eval = evaluate_feature_bundle(explicit_absent, bundle)
    explicit_absent_violent = next(
        item
        for item in explicit_absent_eval.feature_scope_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert explicit_absent_violent.table_outcome == TableOutcome.PRESENT
    assert explicit_absent_violent.review_required

    # Add a second event whose HARM result is not_present. VIOLENT must read
    # that event's own dependency and remain not_present there.
    base = _harm_snapshot(defense=False)
    event = base.events[0]
    outcome = base.outcomes[0]
    clean_event = event.model_copy(
        update={"event_id": "event-clean", "outcome_refs": ["outcome-clean"]}
    )
    clean_outcome = outcome.model_copy(
        update={
            "outcome_id": "outcome-clean",
            "source_event_id": "event-clean",
            "effect_direction": "increase",
            "effect_dimensions": ["benefit"],
            "realized_status": "not_realized",
        }
    )
    multi = base.model_copy(
        update={"events": [event, clean_event], "outcomes": [outcome, clean_outcome]}
    )
    multi = _rebuild_views(multi)
    multi_eval = evaluate_feature_bundle(multi, bundle)
    per_event = {
        item.evaluation_scope_id: item.table_outcome
        for item in multi_eval.feature_scope_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    }
    assert per_event[event.event_id] == TableOutcome.UNKNOWN
    assert per_event["event-clean"] == TableOutcome.NOT_PRESENT
    assert all(
        not (
            item.feature_id == "ATOM-VIOLENT-HARM"
            and item.evaluation_scope_id == "event-clean"
            and item.table_outcome == TableOutcome.PRESENT
        )
        for item in multi_eval.feature_scope_outcomes
    )


def test_future_harm_fact_is_unknown_and_excluded() -> None:
    snapshot = _harm_snapshot()
    event = snapshot.events[0].model_copy(
        update={"known_at": CUTOFF + timedelta(days=1)}
    )
    snapshot = _rebuild_views(snapshot.model_copy(update={"events": [event]}))
    context = build_harm_scope_facts(
        snapshot,
        snapshot.derived_domain_views.harm_rights,
        event,
    )
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    harm = next(
        item
        for item in evaluation.feature_scope_outcomes
        if item.feature_id == "ATOM-HARM-OCCURRED"
    )
    assert context.excluded_future_refs
    assert harm.table_outcome == TableOutcome.UNKNOWN
    assert f"event:{event.event_id}" in harm.excluded_future_refs


def test_time_gate_rejects_bad_window_and_blocks_future_support_inputs() -> None:
    bundle = _bundle()
    base = _harm_snapshot()
    invalid_window = base.model_copy(
        update={
            "decision_context": base.decision_context.model_copy(
                update={
                    "evidence_cutoff": base.decision_context.decision_time
                    + timedelta(seconds=1)
                }
            )
        }
    )
    with pytest.raises(ValueError, match="evidence_cutoff"):
        evaluate_feature_bundle(invalid_window, bundle)

    future_claim_snapshot = _honesty_snapshot()
    future_claim = future_claim_snapshot.claims[0].model_copy(
        update={"known_at": CUTOFF + timedelta(days=1)}
    )
    future_claim_snapshot = future_claim_snapshot.model_copy(
        update={"claims": [future_claim]}
    )
    future_claim_context = build_honesty_scope_facts(
        future_claim_snapshot,
        future_claim_snapshot.derived_domain_views.influences,
        future_claim,
        load_fact_dictionary(),
    )
    assert set(future_claim_context.facts.values()) == {UNKNOWN}
    assert future_claim_context.known_at == CUTOFF
    assert f"claim:{future_claim.claim_id}" in future_claim_context.excluded_future_refs
    honesty_table = next(
        table for table in bundle.decision_tables if table.feature_id == "ATOM-HONESTY"
    )
    honesty_manifest = next(
        manifest for manifest in bundle.manifests if manifest.feature_id == "ATOM-HONESTY"
    )
    future_claim_result = evaluate_table_scopes(
        snapshot=future_claim_snapshot,
        bundle=bundle,
        table=honesty_table,
        manifest=honesty_manifest,
        contexts=[future_claim_context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-future-claim",
    )[0]
    assert future_claim_result.outcome.table_outcome == TableOutcome.UNKNOWN
    assert future_claim_result.outcome.review_required
    assert future_claim_result.outcome.runtime_coverage == RuntimeCoverage.PARTIALLY_COVERED
    assert not future_claim_result.supports
    future_case, _ = aggregate_case_outcome(
        eval_id="eval-future-claim",
        snapshot=future_claim_snapshot,
        manifest=honesty_manifest,
        table=honesty_table,
        scope_outcomes=[future_claim_result.outcome],
        status_mapping=load_status_mapping(),
    )
    assert future_case.known_at <= CUTOFF

    future_truth_snapshot = _honesty_snapshot()
    truth_future_prop = future_truth_snapshot.propositions[0].model_copy(
        update={"truth_known_at": CUTOFF + timedelta(days=1)}
    )
    future_truth_snapshot = future_truth_snapshot.model_copy(
        update={"propositions": [truth_future_prop]}
    )
    future_truth_context = build_honesty_scope_facts(
        future_truth_snapshot,
        future_truth_snapshot.derived_domain_views.influences,
        future_truth_snapshot.claims[0],
        load_fact_dictionary(),
    )
    assert future_truth_context.facts["honesty.supported_ok"] == UNKNOWN
    assert any(
        ref.startswith("proposition-truth:")
        for ref in future_truth_context.excluded_future_refs
    )

    withheld_snapshot = _honesty_snapshot(preserve_withheld=True)
    future_link = withheld_snapshot.claims[0].information_withheld_links[0].model_copy(
        update={"known_at": CUTOFF + timedelta(days=1)}
    )
    future_claim_with_link = withheld_snapshot.claims[0].model_copy(
        update={"information_withheld_links": [future_link]}
    )
    withheld_snapshot = _rebuild_views(withheld_snapshot.model_copy(
        update={"claims": [future_claim_with_link]}
    ))
    future_claim_with_link = withheld_snapshot.claims[0]
    withheld_context = build_honesty_scope_facts(
        withheld_snapshot,
        withheld_snapshot.derived_domain_views.influences,
        future_claim_with_link,
        load_fact_dictionary(),
    )
    assert withheld_context.facts["honesty.withheld_current"] == UNKNOWN
    assert any(
        ref.startswith("withheld-link:")
        for ref in withheld_context.excluded_future_refs
    )

    causal_snapshot = _harm_snapshot()
    future_edge = causal_snapshot.edges[0].model_copy(
        update={"known_at": CUTOFF + timedelta(days=1)}
    )
    causal_snapshot = causal_snapshot.model_copy(update={"edges": [future_edge]})
    causal_context = build_harm_scope_facts(
        causal_snapshot,
        causal_snapshot.derived_domain_views.harm_rights,
        causal_snapshot.events[0],
    )
    assert causal_context.facts["harm.immediate_harm"] == UNKNOWN
    assert f"edge:{future_edge.edge_id}" in causal_context.excluded_future_refs

    defense_snapshot = _harm_snapshot(defense=True)
    evidence = defense_snapshot.evidence_index[0].model_copy(
        update={"known_at": CUTOFF + timedelta(days=1)}
    )
    defense_snapshot = defense_snapshot.model_copy(
        update={"evidence_index": [evidence]}
    )
    defense_context = build_violent_scope_facts(
        defense_snapshot,
        defense_snapshot.derived_domain_views.harm_rights,
        defense_snapshot.events[0],
        "present",
    )
    assert defense_context.facts["violent.defense_complete"] == UNKNOWN
    assert any(ref.startswith("evidence:") for ref in defense_context.excluded_future_refs)


def test_proof_replay_and_row_order_independence() -> None:
    bundle = _bundle()
    snapshot = _harm_snapshot(defense=True)
    first = evaluate_feature_bundle(snapshot, bundle)
    serialized = first.model_dump_json()
    replayed = FeatureEvaluationBundle.model_validate_json(serialized)
    assert replayed == first
    assert len(first.feature_proofs) == len(first.feature_scope_outcomes)
    assert len(first.feature_case_proofs) == len(first.feature_case_outcomes)
    assert all(proof.proof_fingerprint for proof in first.feature_proofs)
    assert all(proof.verify_fingerprint() for proof in first.feature_proofs)
    assert all(proof.verify_fingerprint() for proof in first.feature_case_proofs)
    assert any(
        ref.fact_id.startswith("derived.helper.")
        for proof in first.feature_proofs
        for ref in proof.fact_refs
    )
    assert all(
        support.helper_fact_refs
        for support in first.feature_supports
    )
    with pytest.raises(ValidationError):
        first.feature_case_outcomes[0].review_required = not first.feature_case_outcomes[0].review_required

    schema_builders = [
        "expression.schema.json",
        "scope_evidence_manifest.schema.json",
        "feature_proof.schema.json",
        "feature_case_proof.schema.json",
        "feature_evaluation_bundle.schema.json",
    ]
    assert json.loads(
        (ROOT / "rules/schemas/v6/expression.schema.json").read_text(encoding="utf-8")
    ) == build_expression_schema()
    for filename in schema_builders:
        schema = json.loads((ROOT / "rules/schemas/v6" / filename).read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(first.model_dump(mode="json"), build_feature_evaluation_bundle_schema())
    for manifest in first.scope_evidence_manifests:
        jsonschema.validate(manifest.model_dump(mode="json"), build_scope_evidence_manifest_schema())
    for proof in first.feature_proofs:
        jsonschema.validate(proof.model_dump(mode="json"), build_feature_proof_schema())
    for proof in first.feature_case_proofs:
        jsonschema.validate(proof.model_dump(mode="json"), build_feature_case_proof_schema())

    reordered = bundle.model_copy(
        update={
            "decision_tables": [
                table.model_copy(update={"rows": list(reversed(table.rows))})
                for table in bundle.decision_tables
            ]
        }
    )
    second = evaluate_feature_bundle(snapshot, reordered)
    assert [
        (item.feature_id, item.feature_state)
        for item in first.feature_case_outcomes
    ] == [
        (item.feature_id, item.feature_state)
        for item in second.feature_case_outcomes
    ]
    assert {
        (item.feature_id, item.evaluation_scope_id): set(item.row_ids)
        for item in first.feature_scope_outcomes
    } == {
        (item.feature_id, item.evaluation_scope_id): set(item.row_ids)
        for item in second.feature_scope_outcomes
    }


def test_out_of_domain_triggers_d_row() -> None:
    bundle = _bundle()
    table = next(
        item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY"
    )
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY"
    )
    facts = _facts_for_code("ATOM-HONESTY", "P")
    facts["honesty.out_of_domain"] = False
    context = _context(
        kind="claim",
        scope_id="claim-domain-gate",
        facts=facts,
        out_of_domain=True,
    )
    evaluation = evaluate_table_scopes(
        snapshot=_harm_snapshot(),
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-domain-gate",
    )[0]
    d_rows = {
        row.row_id for row in table.rows if row.row_type == RowType.OUT_OF_DOMAIN
    }
    assert evaluation.outcome.table_outcome == TableOutcome.NOT_COVERED
    assert set(evaluation.outcome.row_ids) == d_rows
    assert evaluation.outcome.runtime_coverage == RuntimeCoverage.NOT_COVERED
    assert not evaluation.supports

    manifest_triggered = manifest.model_copy(
        update={
            "out_of_domain_condition": ExpressionAST(
                op="exists", fact="domain.test_trigger"
            )
        }
    )
    manifest_context = _context(
        kind="claim",
        scope_id="claim-manifest-domain-gate",
        facts={**facts, "domain.test_trigger": True},
    )
    manifest_evaluation = evaluate_table_scopes(
        snapshot=_harm_snapshot(),
        bundle=bundle,
        table=table,
        manifest=manifest_triggered,
        contexts=[manifest_context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-manifest-domain-gate",
    )[0]
    assert manifest_evaluation.outcome.table_outcome == TableOutcome.NOT_COVERED
    assert set(manifest_evaluation.outcome.row_ids) == d_rows


@pytest.mark.parametrize(
    ("field", "unsupported"),
    [
        ("aggregate_to", "document_set"),
        ("empty_set_policy", "explicit_custom"),
        ("intra_scope_conflict_policy", "explicit_custom"),
        ("cross_scope_aggregation_mode", "explicit_custom"),
        ("default_in_domain", "present"),
        ("default_out_of_domain", "present"),
        ("outcome_mapping_ref", "OUTCOME-MAPPING-UNKNOWN"),
    ],
)
def test_unsupported_runtime_table_semantics_fail_explicitly(
    field: str, unsupported: str
) -> None:
    bundle = _bundle()
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    table = next(
        item
        for item in bundle.decision_tables
        if item.feature_id == "ATOM-VIOLENT-HARM"
    ).model_copy(update={field: unsupported})
    with pytest.raises(ValueError, match=field):
        aggregate_case_outcome(
            eval_id="eval-invalid-runtime-field",
            snapshot=_harm_snapshot(),
            manifest=manifest,
            table=table,
            scope_outcomes=[],
            status_mapping=load_status_mapping(),
        )


def test_empty_set_policy_is_executed() -> None:
    bundle = _bundle()
    snapshot = _honesty_snapshot()
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY"
    )
    table = next(
        item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY"
    )
    not_applicable, _ = aggregate_case_outcome(
        eval_id="eval-empty-default",
        snapshot=snapshot,
        manifest=manifest,
        table=table,
        scope_outcomes=[],
        status_mapping=load_status_mapping(),
    )
    unknown_table = table.model_copy(update={"empty_set_policy": "unknown"})
    unknown, _ = aggregate_case_outcome(
        eval_id="eval-empty-unknown",
        snapshot=snapshot,
        manifest=manifest,
        table=unknown_table,
        scope_outcomes=[],
        status_mapping=load_status_mapping(),
    )
    assert not_applicable.feature_state == FeatureState.NOT_APPLICABLE
    assert not_applicable.runtime_coverage == RuntimeCoverage.NOT_APPLICABLE
    assert unknown.feature_state == FeatureState.UNKNOWN
    assert unknown.runtime_coverage == RuntimeCoverage.UNKNOWN
    assert unknown.review_required


def test_feature_dependencies_are_generic_and_fail_closed() -> None:
    snapshot = _honesty_snapshot()
    document_set = DocumentSet(
        document_set_id="document-set-dependency",
        document_ids=[snapshot.segmentation_snapshot.document_id],
        purpose="dependency scope test",
        member_scope="closed",
        membership_evidence_refs=[],
        external_baseline_refs=[],
        first_visible_at=CUTOFF,
        closed_at=CUTOFF,
        known_at=CUTOFF,
        evidence_refs=[],
        provenance={},
    )
    snapshot = snapshot.model_copy(update={"document_sets": [document_set]})
    bundle = _bundle()
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY"
    )
    cases = [
        (
            DependencyScope.SAME_CASE,
            EvaluationScopeKind.CASE,
            snapshot.case_id,
            EvaluationScopeKind.CASE,
            snapshot.case_id,
        ),
        (
            DependencyScope.SAME_EVENT,
            EvaluationScopeKind.EVENT,
            "event-dependency",
            EvaluationScopeKind.EVENT,
            "event-dependency",
        ),
        (
            DependencyScope.SAME_CLAIM,
            EvaluationScopeKind.CLAIM,
            "claim-dependency",
            EvaluationScopeKind.CLAIM,
            "claim-dependency",
        ),
        (
            DependencyScope.SAME_RELATIONSHIP,
            EvaluationScopeKind.RELATIONSHIP,
            "relationship-dependency",
            EvaluationScopeKind.RELATIONSHIP,
            "relationship-dependency",
        ),
        (
            DependencyScope.DOCUMENT_SET,
            EvaluationScopeKind.DOCUMENT_SET,
            document_set.document_set_id,
            EvaluationScopeKind.DOCUMENT_SET,
            document_set.document_set_id,
        ),
    ]
    for dependency_scope, outcome_kind, outcome_id, current_kind, current_id in cases:
        dependency = FeatureDependency(
            feature_id="ATOM-HARM-OCCURRED",
            dependency_role=DependencyRole.GATE_FEATURE,
            allowed_states=["present"],
            evaluation_scope_kind=outcome_kind,
            dependency_scope=dependency_scope,
            dependency_scope_id_selector=None,
            missing_dependency_policy=MissingDependencyPolicy.REVIEW,
        )
        dependent_manifest = manifest.model_copy(
            update={"feature_dependencies": [dependency]}
        )
        dependency_outcome = FeatureScopeOutcome(
            scope_outcome_id=f"scope-outcome-{outcome_id}",
            eval_id="eval-dependency",
            feature_id="ATOM-HARM-OCCURRED",
            evaluation_scope_kind=outcome_kind,
            evaluation_scope_id=outcome_id,
            decision_table_id="DT-DEPENDENCY",
            decision_table_version=1,
            table_outcome=TableOutcome.PRESENT,
            feature_state=FeatureState.PRESENT,
            review_required=False,
            conflict_code=None,
            support_ids=[],
            row_ids=[],
            runtime_coverage=RuntimeCoverage.COVERED,
            excluded_future_refs=[],
            scope_manifest_id="scope-manifest-dependency",
            proof_id=None,
            known_at=CUTOFF,
            outcome_fingerprint="0" * 64,
        )
        resolutions = resolve_feature_dependencies(
            manifest=dependent_manifest,
            snapshot=snapshot,
            evaluation_scope_kind=current_kind,
            evaluation_scope_id=current_id,
            scope_facts={},
            scope_outcomes=[dependency_outcome],
        )
        assert resolutions[0].allowed
        assert resolutions[0].state == "present"

    missing = resolve_feature_dependencies(
        manifest=dependent_manifest,
        snapshot=snapshot,
        evaluation_scope_kind=current_kind,
        evaluation_scope_id=current_id,
        scope_facts={},
        scope_outcomes=[],
    )[0]
    assert missing.blocking
    assert missing.missing_dependency_policy == "review"
    honesty_table = next(
        item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY"
    )
    context = _context(
        kind="claim",
        scope_id="claim-dependency-gate",
        facts=_facts_for_code("ATOM-HONESTY", "P"),
    )
    blocked = evaluate_table_scopes(
        snapshot=snapshot,
        bundle=bundle,
        table=honesty_table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-dependency-gate",
        dependency_resolutions_by_scope={
            context.evaluation_scope_id: (missing,)
        },
    )[0]
    assert blocked.outcome.table_outcome == TableOutcome.UNKNOWN
    assert blocked.outcome.review_required
    assert blocked.outcome.conflict_code == "FEATURE-DEPENDENCY-MISSING"
    assert not blocked.outcome.support_ids
