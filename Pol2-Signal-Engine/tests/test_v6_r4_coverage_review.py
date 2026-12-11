from __future__ import annotations

from pol2_ir.v6.contracts import RuntimeCoverage, TableOutcome, load_status_mapping
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_engine import (
    _build_scope_manifest,
    _coverage_conflict_refs,
    _coverage_failed_refs,
    _coverage_review_items,
    _coverage_status,
    _selector_leaf,
    _view_fact_states,
    build_violent_scope_facts,
    evaluate_feature_bundle,
    evaluate_table_scopes,
)
from pol2_ir.v6.observation_review import (
    ReviewGateState,
    ReviewStatus,
    SourceFactState,
    SourceFactStateRecord,
    UnknownField,
    UnknownReason,
    aggregate_review_state,
)
from tests.test_v6_feature_engine import (
    _bundle,
    _context,
    _facts_for_code,
    _harm_snapshot,
)
from tests.test_v6_feature_fixtures import _evaluate_snapshot_context


def test_bundle_coverage_results_reviews_and_manifests_are_linked() -> None:
    snapshot = _harm_snapshot()
    bundle = evaluate_feature_bundle(snapshot, _bundle())
    assert bundle.coverage_inputs
    assert bundle.coverage_results
    assert len(bundle.coverage_inputs) == len(bundle.feature_scope_outcomes)
    assert len(bundle.coverage_results) == len(bundle.feature_scope_outcomes)
    review_ids = {item.review_id for item in bundle.review_items}
    input_ids = {item.coverage_input_id for item in bundle.coverage_inputs}
    result_ids = {item.coverage_result_id for item in bundle.coverage_results}
    assert all(item.coverage_input_id in input_ids for item in bundle.feature_scope_outcomes)
    assert all(item.coverage_result_id in result_ids for item in bundle.feature_scope_outcomes)
    for result in bundle.coverage_results:
        assert set(result.review_item_ids).issubset(review_ids)
    coverage_review_ids = {
        review_id
        for result in bundle.coverage_results
        for review_id in result.review_item_ids
    }
    assert coverage_review_ids.issubset(review_ids)
    assert all(
        any(item.review_id == upstream.review_id for item in bundle.review_items)
        for upstream in snapshot.review_items
    )
    outcome_by_scope = {
        (item.feature_id, item.evaluation_scope_id): item
        for item in bundle.feature_scope_outcomes
    }
    for proof in bundle.feature_proofs:
        outcome = outcome_by_scope[(proof.feature_id, proof.evaluation_scope_id)]
        assert proof.coverage_result_id == outcome.coverage_result_id
        assert proof.review_item_ids == outcome.review_item_ids
    assert bundle.scope_evidence_manifests
    for manifest in bundle.scope_evidence_manifests:
        assert isinstance(manifest.primary_segment_ids, list)
        assert set(manifest.segment_ids) == set(
            manifest.primary_segment_ids
            + manifest.support_segment_ids
            + manifest.context_only_segment_ids
        )
        assert manifest.decision_time is not None
        assert manifest.evidence_cutoff is not None
        assert all(ref.fact_id for ref in manifest.fact_refs)
        assert manifest.manifest_status in {
            "complete",
            "partial",
            "unknown",
            "failed",
            "not_applicable",
            "not_covered",
        }
    fingerprints = [
        manifest.manifest_fingerprint for manifest in bundle.scope_evidence_manifests
    ]
    assert len(fingerprints) == len(set(fingerprints))


def test_coverage_input_source_states_cover_required_facts() -> None:
    bundle = evaluate_feature_bundle(_harm_snapshot(), _bundle())
    assert bundle.coverage_inputs
    for coverage_input in bundle.coverage_inputs:
        assert coverage_input.source_states
        for state in coverage_input.source_states:
            assert state.fact_id
            assert state.selector
            assert state.source
            assert state.state in {
                "available",
                "present",
                "missing",
                "unknown",
                "conflict",
                "not_available",
            }


def test_missing_required_fact_is_partially_covered_and_reviewed() -> None:
    bundle = _bundle()
    table = next(item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY")
    manifest = next(item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY")
    evaluation = evaluate_table_scopes(
        snapshot=_harm_snapshot(),
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[_context(kind="claim", scope_id="missing-scope", facts={})],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-missing-required",
    )[0]
    assert evaluation.outcome.runtime_coverage == RuntimeCoverage.PARTIALLY_COVERED
    assert evaluation.coverage_result is not None
    assert evaluation.coverage_result.runtime_coverage == "partially_covered"
    assert evaluation.coverage_result.missing_required
    assert evaluation.coverage_result.review_item_ids
    assert all(
        item.review_reason == "coverage_missing_required"
        for item in evaluation.review_items
    )


def test_view_unknown_is_traced_without_overblocking_decisive_support() -> None:
    snapshot = _harm_snapshot(defense=True)
    context = build_violent_scope_facts(
        snapshot,
        snapshot.derived_domain_views.harm_rights,
        snapshot.events[0],
        "present",
    )
    base = _evaluate_snapshot_context(snapshot, "ATOM-VIOLENT-HARM", context)
    assert base.outcome.runtime_coverage == RuntimeCoverage.COVERED
    assert base.review_items == ()

    governance = snapshot.derived_domain_views.governance.model_copy(
        update={"view_status": "unknown"}
    )
    governance_snapshot = snapshot.model_copy(
        update={
            "derived_domain_views": snapshot.derived_domain_views.model_copy(
                update={"governance": governance}
            )
        }
    )
    governance_result = _evaluate_snapshot_context(
        governance_snapshot, "ATOM-VIOLENT-HARM", context
    )
    assert governance_result.outcome.runtime_coverage == RuntimeCoverage.COVERED
    assert governance_result.review_items == ()

    harm_rights = snapshot.derived_domain_views.harm_rights.model_copy(
        update={"view_status": "unknown", "facts": []}
    )
    harm_snapshot = snapshot.model_copy(
        update={
            "derived_domain_views": snapshot.derived_domain_views.model_copy(
                update={"harm_rights": harm_rights}
            )
        }
    )
    harm_context = build_violent_scope_facts(
        harm_snapshot,
        harm_rights,
        harm_snapshot.events[0],
        "present",
    )
    harm_result = _evaluate_snapshot_context(
        harm_snapshot, "ATOM-VIOLENT-HARM", harm_context
    )
    assert harm_result.outcome.runtime_coverage == RuntimeCoverage.PARTIALLY_COVERED
    assert any(
        item.review_reason == "coverage_view_blocked"
        for item in harm_result.review_items
    )


def test_not_covered_and_conflict_helpers_create_reviews() -> None:
    snapshot = _harm_snapshot()
    bundle = _bundle()
    table = next(item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY")
    scope = _context(kind="claim", scope_id="coverage-helper", facts={})
    view_states = _view_fact_states(
        snapshot, scope, feature_id="ATOM-HONESTY"
    )
    not_covered = _coverage_status(
        table_outcome=TableOutcome.NOT_COVERED,
        base_runtime_coverage=RuntimeCoverage.COVERED,
        conflict_code=None,
        missing_paths=[],
        supports=[],
        view_states=view_states,
    )
    assert not_covered == RuntimeCoverage.NOT_COVERED
    not_covered_reviews = _coverage_review_items(
        snapshot=snapshot,
        feature_id="ATOM-HONESTY",
        scope=scope,
        table=table,
        table_outcome=TableOutcome.NOT_COVERED,
        runtime_coverage=not_covered,
        missing_paths=[],
        conflict_code=None,
        view_states=view_states,
    )
    assert [item.review_reason for item in not_covered_reviews] == [
        "coverage_not_covered"
    ]

    conflict = _coverage_status(
        table_outcome=TableOutcome.UNKNOWN,
        base_runtime_coverage=RuntimeCoverage.COVERED,
        conflict_code="TEST-CONFLICT",
        missing_paths=[],
        supports=[],
        view_states=view_states,
    )
    assert conflict == RuntimeCoverage.UNKNOWN
    conflict_reviews = _coverage_review_items(
        snapshot=snapshot,
        feature_id="ATOM-HONESTY",
        scope=scope,
        table=table,
        table_outcome=TableOutcome.UNKNOWN,
        runtime_coverage=conflict,
        missing_paths=[],
        conflict_code="TEST-CONFLICT",
        view_states=view_states,
    )
    assert any(item.review_reason == "coverage_conflict" for item in conflict_reviews)


def test_manifest_fingerprint_is_stable_and_fact_sensitive() -> None:
    snapshot = _harm_snapshot(defense=True)
    bundle = _bundle()
    manifest = next(item for item in bundle.manifests if item.feature_id == "ATOM-VIOLENT-HARM")
    scope = build_violent_scope_facts(
        snapshot,
        snapshot.derived_domain_views.harm_rights,
        snapshot.events[0],
        "present",
    )
    fact_refs = list(scope.view_fact_refs)
    first = _build_scope_manifest(
        snapshot=snapshot,
        manifest=manifest,
        scope=scope,
        fact_refs=fact_refs,
        eval_id="eval-manifest",
        missing_paths=[],
        conflict_code=None,
    )
    second = _build_scope_manifest(
        snapshot=snapshot,
        manifest=manifest,
        scope=scope,
        fact_refs=fact_refs,
        eval_id="eval-manifest",
        missing_paths=[],
        conflict_code=None,
    )
    assert first.manifest_fingerprint == second.manifest_fingerprint
    extra = fact_refs[0].model_copy(update={"fact_id": "domain-fact-extra"})
    changed = _build_scope_manifest(
        snapshot=snapshot,
        manifest=manifest,
        scope=scope,
        fact_refs=[*fact_refs, extra],
        eval_id="eval-manifest",
        missing_paths=[],
        conflict_code=None,
    )
    assert changed.manifest_fingerprint != first.manifest_fingerprint


def test_failed_dependent_view_with_unknown_outcome_is_unknown() -> None:
    snapshot = _harm_snapshot(defense=True)
    scope = build_violent_scope_facts(
        snapshot,
        snapshot.derived_domain_views.harm_rights,
        snapshot.events[0],
        "present",
    )
    view_states = _view_fact_states(
        snapshot, scope, feature_id="ATOM-VIOLENT-HARM"
    )
    failed_states = [
        {**item, "view_status": "failed"}
        if item.get("is_dependency")
        else item
        for item in view_states
    ]
    coverage = _coverage_status(
        table_outcome=TableOutcome.UNKNOWN,
        base_runtime_coverage=RuntimeCoverage.COVERED,
        conflict_code=None,
        missing_paths=[],
        supports=(),
        view_states=failed_states,
    )
    assert coverage == RuntimeCoverage.UNKNOWN


def test_coverage_failed_refs_all_types() -> None:
    bundle = _bundle()
    snapshot = _harm_snapshot()
    table = next(
        item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY"
    )
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY"
    )
    required_fact = manifest.required_fact_sets[0].facts[0]
    missing_field = UnknownField(
        path=f"claim.claim-1.{_selector_leaf(required_fact.selector)}",
        reason=UnknownReason.NOT_MENTIONED,
    )
    snapshot = snapshot.model_copy(
        update={"unknown_fields": [*snapshot.unknown_fields, missing_field]}
    )
    view_states = [
        {
            "view_id": "influences",
            "view_status": "failed",
            "is_dependency": True,
        }
    ]
    common = {
        "snapshot": snapshot,
        "manifest": manifest,
        "fact_dictionary": load_fact_dictionary(),
        "table": table,
        "table_outcome": TableOutcome.UNKNOWN,
        "conflict_code": None,
        "matched_rows": [],
        "view_states": view_states,
    }
    with_reference = _coverage_failed_refs(
        **common,
        missing_paths=["honesty.required_missing"],
    )
    refs = set(with_reference)
    assert {ref.split(":", 1)[0] for ref in refs} == {
        "schema",
        "reference",
        "view",
    }
    assert any(ref.startswith("schema:claim.claim-1.") for ref in with_reference)
    with_execution = _coverage_failed_refs(
        **common,
        missing_paths=[],
    )
    assert any(ref.startswith("execute:") for ref in with_execution)
    assert {ref.split(":", 1)[0] for ref in with_execution} == {
        "schema",
        "execute",
        "view",
    }
    assert _coverage_status(
        table_outcome=TableOutcome.UNKNOWN,
        base_runtime_coverage=RuntimeCoverage.COVERED,
        conflict_code=None,
        missing_paths=[],
        supports=[],
        view_states=[],
        failed_refs=["execute:table-1:no-matching-row"],
    ) == RuntimeCoverage.UNKNOWN
    assert _coverage_status(
        table_outcome=TableOutcome.UNKNOWN,
        base_runtime_coverage=RuntimeCoverage.COVERED,
        conflict_code=None,
        missing_paths=["honesty.required_missing"],
        supports=[],
        view_states=[],
        failed_refs=[
            "reference:missing:honesty.required_missing",
            "execute:table-1:no-matching-row",
        ],
    ) == RuntimeCoverage.UNKNOWN


def test_coverage_conflict_refs_use_input_state_and_scope_kind() -> None:
    refs = _coverage_conflict_refs(
        conflict_code="HONESTY-EVIDENCE-CONFLICT",
        failed_refs=[
            "schema:honesty.claim_mode:invalid",
            "reference:missing:honesty.resource",
        ],
        source_states=[
            SourceFactStateRecord(
                fact_id="honesty.source_conflict_unresolved",
                selector="honesty.source_conflict_unresolved",
                object_ref="claim-1",
                source="support",
                state=SourceFactState.CONFLICT,
            )
        ],
        scope_id="claim-1",
        table_id="dt-honesty-v1",
        support_row_ids=["HON-P-001"],
        support_evidence_refs=["ev-1"],
        view_states=[],
    )
    assert {ref.conflict_kind for ref in refs} == {
        "schema",
        "reference",
        "source",
    }
    assert all(ref.conflict_code == "HONESTY-EVIDENCE-CONFLICT" for ref in refs)
    assert all(ref.evidence_refs == ["ev-1"] for ref in refs)


def test_not_covered_runtime_uses_review_gate_until_recomputed() -> None:
    bundle = _bundle()
    table = next(
        item for item in bundle.decision_tables if item.feature_id == "ATOM-HONESTY"
    )
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY"
    )
    context = _context(
        kind="claim",
        scope_id="not-covered-scope",
        facts=_facts_for_code("ATOM-HONESTY", "D"),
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
        eval_id="eval-not-covered-review-gate",
    )[0]
    assert evaluation.outcome.table_outcome == TableOutcome.NOT_COVERED
    assert evaluation.outcome.runtime_coverage == RuntimeCoverage.NOT_COVERED
    assert evaluation.outcome.review_required is True
    assert evaluation.outcome.review_item_ids
    assert evaluation.review_items

    gate = aggregate_review_state(
        evaluation.review_items,
        required_review_ids=evaluation.outcome.review_item_ids,
    )
    assert gate.state == ReviewGateState.BLOCKED
    assert gate.review_required is True

    resolved_items = tuple(
        item.transition(
            status=ReviewStatus.RESOLVED,
            transitioned_at=item.created_at,
            actor="reviewer-1",
            reason="scope boundary confirmed",
            evidence_refs=["ev-review"],
        )
        for item in evaluation.review_items
    )
    recompute_gate = aggregate_review_state(
        resolved_items,
        required_review_ids=evaluation.outcome.review_item_ids,
    )
    assert recompute_gate.state == ReviewGateState.RECOMPUTE_REQUIRED


def test_bundle_exposes_review_gate_from_main_evaluation_flow() -> None:
    evaluated = evaluate_feature_bundle(_harm_snapshot(), _bundle())
    assert evaluated.review_items
    assert evaluated.review_gate.review_required is True
    expected = aggregate_review_state(
        evaluated.review_items,
        required_review_ids={
            review_id
            for result in evaluated.coverage_results
            for review_id in result.review_item_ids
        },
    )
    assert evaluated.review_gate == expected
