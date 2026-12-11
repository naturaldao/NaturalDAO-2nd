from __future__ import annotations

from dataclasses import replace

from pol2_ir.v6.contracts import RuntimeCoverage, TableOutcome, load_status_mapping
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_manifest import load_feature_bundle
from pol2_ir.v6.feature_engine import (
    build_honesty_scope_facts,
    evaluate_table_scopes,
)
from tests.test_v6_feature_engine import _bundle, _honesty_snapshot


def test_missing_required_fact_unknown() -> None:
    snapshot = _honesty_snapshot()
    claim = snapshot.claims[0]
    context = build_honesty_scope_facts(
        snapshot,
        snapshot.derived_domain_views.influences,
        claim,
        load_fact_dictionary(),
    )
    production_context = replace(context, explicit_fixture_facts=False)
    stripped = snapshot.model_copy(update={"claims": [], "propositions": []})
    evaluation = _evaluate_honesty(stripped, production_context)
    assert evaluation.outcome.table_outcome == TableOutcome.UNKNOWN
    assert evaluation.outcome.review_required is True
    assert evaluation.outcome.runtime_coverage == RuntimeCoverage.PARTIALLY_COVERED
    assert not evaluation.outcome.support_ids
    assert any(
        item.state == "missing" and item.source_layer in {"shared", "domain_view"}
        for item in evaluation.fact_resolutions
    )


def test_optional_missing_fact_does_not_block() -> None:
    snapshot = _honesty_snapshot()
    bundle = load_feature_bundle()
    table = next(
        item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY"
    )
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY"
    )
    base_fact = manifest.required_fact_sets[0].facts[0]
    optional_fact = base_fact.model_copy(
        update={
            "fact_id": "F-OPTIONAL-MISSING",
            "selector": "shared.resource.resource_id",
            "type": "object_ref",
            "cardinality": "zero_or_more",
            "quantifier": "exists",
            "required": False,
            "selection_predicate": None,
            "count_threshold": None,
        }
    )
    contract = manifest.required_fact_sets[0].model_copy(
        update={"facts": [*manifest.required_fact_sets[0].facts, optional_fact]}
    )
    manifest = manifest.model_copy(
        update={"required_fact_sets": [contract]}
    )
    claim = snapshot.claims[0]
    context = build_honesty_scope_facts(
        snapshot,
        snapshot.derived_domain_views.influences,
        claim,
        load_fact_dictionary(),
    )
    snapshot = snapshot.model_copy(update={"resources": []})
    evaluation = evaluate_table_scopes(
        snapshot=snapshot,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="optional-missing",
    )[0]
    optional = next(
        item
        for item in evaluation.fact_resolutions
        if item.fact_id == "F-OPTIONAL-MISSING"
    )
    assert optional.state == "optional_missing"
    assert evaluation.outcome.table_outcome == TableOutcome.PRESENT


def _evaluate_honesty(snapshot, context):
    bundle = _bundle()
    table = next(
        item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY"
    )
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY"
    )
    return evaluate_table_scopes(
        snapshot=snapshot,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="required-resolution",
    )[0]


def test_missing_required_shared_facts_force_unknown_and_review() -> None:
    snapshot = _honesty_snapshot()
    claim = snapshot.claims[0]
    context = build_honesty_scope_facts(
        snapshot,
        snapshot.derived_domain_views.influences,
        claim,
        load_fact_dictionary(),
    )
    stripped = snapshot.model_copy(update={"claims": [], "propositions": []})
    evaluation = _evaluate_honesty(stripped, context)
    assert evaluation.outcome.table_outcome == TableOutcome.UNKNOWN
    assert evaluation.outcome.review_required is True
    assert evaluation.outcome.runtime_coverage == RuntimeCoverage.PARTIALLY_COVERED
    assert any(
        item.source_layer == "shared" and item.state == "missing"
        for item in evaluation.fact_resolutions
    )


def test_missing_required_domain_view_facts_force_unknown_and_review() -> None:
    snapshot = _honesty_snapshot()
    claim = snapshot.claims[0]
    context = build_honesty_scope_facts(
        snapshot,
        snapshot.derived_domain_views.influences,
        claim,
        load_fact_dictionary(),
    )
    context = replace(
        context,
        facts={
            **context.facts,
            "domain_view.influences.claim_mode": "raw-fallback-must-not-win",
        },
    )
    influences = snapshot.derived_domain_views.influences.model_copy(
        update={"facts": []}
    )
    stripped = snapshot.model_copy(
        update={
            "derived_domain_views": snapshot.derived_domain_views.model_copy(
                update={"influences": influences}
            )
        }
    )
    evaluation = _evaluate_honesty(stripped, context)
    assert evaluation.outcome.table_outcome == TableOutcome.UNKNOWN
    assert evaluation.outcome.review_required is True
    assert any(
        item.source_layer == "domain_view" and item.state == "missing"
        for item in evaluation.fact_resolutions
    )
    missing_view = next(
        item
        for item in evaluation.fact_resolutions
        if item.source_layer == "domain_view" and item.state == "missing"
    )
    assert missing_view.value == "unknown"
