from __future__ import annotations

from pol2_ir.v6.contracts import canonical_hash
from pol2_ir.v6.feature_contract import load_all_contracts
from pol2_ir.v6.feature_engine import FeatureEvaluationBundle, evaluate_feature_bundle
from pol2_ir.v6.observation_normalizer import bind_domain_views
from pol2_ir.v6.observation_review import ReviewGateSummary, aggregate_review_state
from pol2_ir.v6.proof_replay import verify_feature_evaluation_replay
from tests.test_v6_domain_views import _bundle, _care_snapshot, _project
from tests.test_v6_feature_engine import _harm_snapshot, _honesty_snapshot
from tests.test_v6_unauthorized_access import _snapshot as _unauthorized_snapshot


def _evaluation():
    snapshot = _care_snapshot()
    snapshot = snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )
    bundle = evaluate_feature_bundle(snapshot, _bundle())
    return snapshot, bundle, load_all_contracts()


def _replace_first_proof(bundle: FeatureEvaluationBundle, proof) -> FeatureEvaluationBundle:
    proofs = [proof if item.proof_id == proof.proof_id else item for item in bundle.feature_proofs]
    updated = bundle.model_copy(update={"feature_proofs": proofs})
    fingerprint = canonical_hash(
        updated.model_dump(
            mode="json", exclude={"bundle_fingerprint", "bundle_id"}
        )
    )
    return updated.model_copy(
        update={
            "bundle_id": f"feature-evaluation-{fingerprint[:24]}",
            "bundle_fingerprint": fingerprint,
        }
    )


def _refresh_proof(proof):
    return proof.model_copy(
        update={
            "proof_fingerprint": canonical_hash(
                proof.model_dump(mode="json", exclude={"proof_fingerprint"})
            )
        }
    )


def _unauthorized_evaluation():
    snapshot = _unauthorized_snapshot()
    grant = snapshot.authorizations[0]
    conflict_evaluation = grant.permission_scope_evaluation[0].model_copy(
        update={
            "per_member_results": [
                member.model_copy(update={"result": "unauthorized"})
                for member in grant.permission_scope_evaluation[
                    0
                ].per_member_results
            ]
        }
    )
    grant = grant.model_copy(
        update={"permission_scope_evaluation": [conflict_evaluation]}
    )
    snapshot = snapshot.model_copy(
        update={"authorizations": [grant]}
    )
    snapshot = bind_domain_views(snapshot, _project(snapshot))
    bundle = evaluate_feature_bundle(snapshot, _bundle())
    return snapshot, bundle, load_all_contracts()


def _refresh_bundle(bundle: FeatureEvaluationBundle) -> FeatureEvaluationBundle:
    fingerprint = canonical_hash(
        bundle.model_dump(
            mode="json", exclude={"bundle_fingerprint", "bundle_id"}
        )
    )
    return bundle.model_copy(
        update={
            "bundle_id": f"feature-evaluation-{fingerprint[:24]}",
            "bundle_fingerprint": fingerprint,
        }
    )


def _refresh_coverage_input(item):
    return item.model_copy(
        update={
            "coverage_input_fingerprint": canonical_hash(
                item.model_dump(
                    mode="json",
                    exclude={"coverage_input_id", "coverage_input_fingerprint"},
                )
            )
        }
    )


def _refresh_coverage_result(item):
    return item.model_copy(
        update={
            "coverage_result_fingerprint": canonical_hash(
                item.model_dump(
                    mode="json",
                    exclude={"coverage_result_id", "coverage_result_fingerprint"},
                )
            )
        }
    )


def _replace_one_proof(bundle, replacement):
    replaced = False
    proofs = []
    for proof in bundle.feature_proofs:
        if not replaced and proof.proof_id == replacement.proof_id:
            proofs.append(replacement)
            replaced = True
        else:
            proofs.append(proof)
    return _refresh_bundle(bundle.model_copy(update={"feature_proofs": proofs}))


def test_proof_replay_resolves_view_fields_rows_rules_and_evidence() -> None:
    snapshot, bundle, contracts = _evaluation()
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=bundle,
        contracts=contracts,
    )
    assert report.ok, report.issues
    assert report.inspected_proofs == len(bundle.feature_proofs)
    assert report.inspected_field_refs > 0


def test_standard_special_fixtures_replay_without_fake_view_refs() -> None:
    contracts = load_all_contracts()
    for snapshot in (
        _harm_snapshot(defense=True),
        _honesty_snapshot(preserve_withheld=True),
        _unauthorized_snapshot(),
    ):
        bound = bind_domain_views(snapshot, _project(snapshot))
        bundle = evaluate_feature_bundle(bound, _bundle())
        report = verify_feature_evaluation_replay(
            snapshot=bound,
            bundle=bundle,
            contracts=contracts,
        )
        assert report.ok, report.issues


def test_proof_replay_maps_segmentation_span_to_runtime_evidence() -> None:
    snapshot = _care_snapshot()
    span_id = snapshot.semantic_segments[0].source_span_id
    event = snapshot.events[0].model_copy(
        update={"field_evidence": {"action_term": [span_id]}}
    )
    snapshot = snapshot.model_copy(update={"events": [event]})
    snapshot = snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )
    bundle = evaluate_feature_bundle(snapshot, _bundle())
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=bundle,
        contracts=load_all_contracts(),
    )
    assert report.ok, report.issues
    assert all(
        span_id not in field_ref.evidence_ids
        for proof in bundle.feature_proofs
        for field_ref in proof.field_refs
    )


def test_proof_replay_rejects_unresolved_view_field() -> None:
    snapshot, bundle, contracts = _evaluation()
    proof = next(
        item
        for item in bundle.feature_proofs
        if any(field_ref.fact_source == "view" for field_ref in item.field_refs)
    )
    field_refs = list(proof.field_refs)
    index = next(index for index, item in enumerate(field_refs) if item.fact_source == "view")
    view_ref = field_refs[index]
    view_id = str(view_ref.view_id)
    field_refs[index] = view_ref.model_copy(
        update={"field_paths": [f"domain_view.{view_id}.missing_field"]}
    )
    broken = _refresh_proof(proof.model_copy(update={"field_refs": field_refs}))
    bundle = _replace_first_proof(bundle, broken)

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=bundle,
        contracts=contracts,
    )
    assert "view_field_path_unresolved" in {issue.code for issue in report.issues}


def test_proof_replay_rejects_missing_field_evidence() -> None:
    snapshot, bundle, contracts = _evaluation()
    proof = next(
        item
        for item in bundle.feature_proofs
        if any(field_ref.fact_source == "view" for field_ref in item.field_refs)
    )
    field_refs = list(proof.field_refs)
    index = next(index for index, item in enumerate(field_refs) if item.fact_source == "view")
    field_refs[index] = field_refs[index].model_copy(
        update={"evidence_ids": ["evidence-does-not-exist"]}
    )
    broken = _refresh_proof(proof.model_copy(update={"field_refs": field_refs}))
    bundle = _replace_first_proof(bundle, broken)

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=bundle,
        contracts=contracts,
    )
    assert "field_evidence_missing" in {issue.code for issue in report.issues}


def test_proof_replay_rejects_rule_version_drift() -> None:
    snapshot, bundle, contracts = _evaluation()
    proof = next(item for item in bundle.feature_proofs if item.row_ids and item.rule_versions)
    broken = _refresh_proof(
        proof.model_copy(update={"rule_versions": [proof.rule_versions[0] + 1]})
    )
    bundle = _replace_first_proof(bundle, broken)

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=bundle,
        contracts=contracts,
    )
    assert "proof_rule_version_mismatch" in {issue.code for issue in report.issues}


def test_proof_replay_rejects_empty_or_partial_field_refs() -> None:
    snapshot, bundle, contracts = _evaluation()
    proof = bundle.feature_proofs[0]
    empty = _refresh_proof(proof.model_copy(update={"field_refs": []}))
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_first_proof(bundle, empty),
        contracts=contracts,
    )
    assert "proof_field_refs_empty" in {issue.code for issue in report.issues}

    partial = _refresh_proof(proof.model_copy(update={"field_refs": proof.field_refs[:-1]}))
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_first_proof(bundle, partial),
        contracts=contracts,
    )
    assert "proof_field_ref_coverage_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_unrelated_existing_view_field() -> None:
    snapshot, bundle, contracts = _evaluation()
    proof = next(
        item
        for item in bundle.feature_proofs
        if any(field_ref.fact_source == "view" for field_ref in item.field_refs)
    )
    field_refs = list(proof.field_refs)
    index = next(index for index, item in enumerate(field_refs) if item.fact_source == "view")
    view_ref = field_refs[index]
    view_id = str(view_ref.view_id)
    artifacts = snapshot.derived_domain_views
    fact = next(
        fact
        for fact in getattr(artifacts, view_id).facts
        if fact.fact_id == view_ref.fact_ref.fact_id
    )
    field_refs[index] = view_ref.model_copy(
        update={"field_paths": [f"domain_view.{view_id}.{next(iter(fact.payload))}"]}
    )
    broken = _refresh_proof(proof.model_copy(update={"field_refs": field_refs}))
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_first_proof(bundle, broken),
        contracts=contracts,
    )
    assert "view_field_not_contracted" in {issue.code for issue in report.issues}


def test_proof_replay_rejects_shared_fact_and_binding_drift() -> None:
    snapshot, bundle, contracts = _evaluation()
    proof = next(
        item
        for item in bundle.feature_proofs
        if any(field_ref.fact_source == "shared" for field_ref in item.field_refs)
    )
    field_refs = list(proof.field_refs)
    index = next(index for index, item in enumerate(field_refs) if item.fact_source == "shared")
    original = field_refs[index]
    replacement_ref = original.fact_ref.model_copy(
        update={"fact_id": "shared.claim.transmission_type"}
    )
    field_refs[index] = original.model_copy(
        update={
            "fact_ref": replacement_ref,
            "field_paths": ["shared.claim.transmission_type"],
        }
    )
    fact_refs = [replacement_ref if item == original.fact_ref else item for item in proof.fact_refs]
    broken = _refresh_proof(
        proof.model_copy(update={"field_refs": field_refs, "fact_refs": fact_refs})
    )
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_first_proof(bundle, broken),
        contracts=contracts,
    )
    assert "shared_field_not_contracted" in {issue.code for issue in report.issues}

    wrong_version = _refresh_proof(proof.model_copy(update={"feature_manifest_version": 999}))
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_first_proof(bundle, wrong_version),
        contracts=contracts,
    )
    assert "feature_manifest_version_mismatch" in {
        issue.code for issue in report.issues
    }

    bogus_ref = original.fact_ref.model_copy(
        update={"fact_id": "shared.bogus.nonexistent_field"}
    )
    bogus_fields = list(proof.field_refs)
    bogus_fields[index] = original.model_copy(
        update={
            "fact_ref": bogus_ref,
            "field_paths": ["shared.bogus.nonexistent_field"],
        }
    )
    bogus_fact_refs = [
        bogus_ref if item == original.fact_ref else item
        for item in proof.fact_refs
    ]
    bogus = _refresh_proof(
        proof.model_copy(
            update={"field_refs": bogus_fields, "fact_refs": bogus_fact_refs}
        )
    )
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_first_proof(bundle, bogus),
        contracts=contracts,
    )
    assert "shared_fact_not_registered" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_coverage_runtime_drift() -> None:
    snapshot, bundle, contracts = _evaluation()
    outcome = bundle.feature_scope_outcomes[0]
    changed_runtime = (
        "unknown"
        if str(outcome.runtime_coverage) != "unknown"
        else "covered"
    )
    changed = outcome.model_copy(update={"runtime_coverage": changed_runtime})
    outcomes = [
        changed if item.scope_outcome_id == outcome.scope_outcome_id else item
        for item in bundle.feature_scope_outcomes
    ]
    updated = bundle.model_copy(update={"feature_scope_outcomes": outcomes})
    fingerprint = canonical_hash(
        updated.model_dump(
            mode="json", exclude={"bundle_fingerprint", "bundle_id"}
        )
    )
    updated = updated.model_copy(
        update={
            "bundle_id": f"feature-evaluation-{fingerprint[:24]}",
            "bundle_fingerprint": fingerprint,
        }
    )
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=updated,
        contracts=contracts,
    )
    assert "proof_coverage_runtime_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_recomputes_bundle_review_gate() -> None:
    snapshot, bundle, contracts = _evaluation()
    updated = bundle.model_copy(update={"review_gate": ReviewGateSummary()})
    fingerprint = canonical_hash(
        updated.model_dump(
            mode="json", exclude={"bundle_fingerprint", "bundle_id"}
        )
    )
    updated = updated.model_copy(
        update={
            "bundle_id": f"feature-evaluation-{fingerprint[:24]}",
            "bundle_fingerprint": fingerprint,
        }
    )
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=updated,
        contracts=contracts,
    )
    assert "bundle_review_gate_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_deleting_a_complete_required_fact() -> None:
    snapshot, bundle, contracts = _evaluation()
    proof = next(
        item
        for item in bundle.feature_proofs
        if item.feature_id == "ATOM-CARE"
        and any(field_ref.fact_source == "view" for field_ref in item.field_refs)
    )
    removed_ref = next(
        field_ref.fact_ref
        for field_ref in proof.field_refs
        if field_ref.fact_source == "view"
    )
    broken = _refresh_proof(
        proof.model_copy(
            update={
                "fact_refs": [item for item in proof.fact_refs if item != removed_ref],
                "view_fact_refs": [
                    item for item in proof.view_fact_refs if item != removed_ref
                ],
                "field_refs": [
                    item
                    for item in proof.field_refs
                    if item.fact_ref != removed_ref
                ],
            }
        )
    )
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_first_proof(bundle, broken),
        contracts=contracts,
    )
    assert "required_fact_missing_from_proof" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_refreshed_feature_proof_state_tamper() -> None:
    snapshot, bundle, contracts = _evaluation()
    proof = next(
        item for item in bundle.feature_proofs if item.feature_state == "present"
    )
    broken = _refresh_proof(
        proof.model_copy(update={"feature_state": "not_present"})
    )

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_one_proof(bundle, broken),
        contracts=contracts,
    )

    assert not report.ok
    assert "feature_proof_state_replay_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_recomputes_rows_conflicts_and_case_aggregation() -> None:
    snapshot, bundle, contracts = _evaluation()
    scoped_snapshot, scoped_bundle, scoped_contracts = _unauthorized_evaluation()

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=bundle,
        contracts=contracts,
    )
    scoped_report = verify_feature_evaluation_replay(
        snapshot=scoped_snapshot,
        bundle=scoped_bundle,
        contracts=scoped_contracts,
    )

    assert report.ok, report.issues
    assert scoped_report.ok, scoped_report.issues
    assert any(proof.row_ids for proof in bundle.feature_proofs)
    assert any(
        outcome.conflict_code for outcome in scoped_bundle.feature_scope_outcomes
    )
    assert any(
        len(set(outcome.scope_outcome_ids)) > 1
        for outcome in scoped_bundle.feature_case_outcomes
    )


def test_proof_replay_rejects_refreshed_scope_conflict_tamper() -> None:
    snapshot, bundle, contracts = _unauthorized_evaluation()
    proof = next(
        item for item in bundle.feature_proofs if item.conflict_code is not None
    )
    broken = _refresh_proof(
        proof.model_copy(update={"conflict_code": None})
    )

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_one_proof(bundle, broken),
        contracts=contracts,
    )

    assert not report.ok
    assert "feature_proof_state_replay_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_refreshed_feature_proof_row_tamper() -> None:
    snapshot, bundle, contracts = _evaluation()
    proof = next(
        item
        for item in bundle.feature_proofs
        if item.feature_id == "ATOM-HONESTY" and item.row_ids
    )
    table = next(
        contract.decision_table
        for contract in contracts
        if contract.feature_id == proof.feature_id
    )
    replacement_row = next(
        row.row_id for row in table.rows if row.row_id not in proof.row_ids
    )
    broken = _refresh_proof(
        proof.model_copy(
            update={
                "row_ids": [replacement_row, *proof.row_ids[1:]]
            }
        )
    )

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_replace_one_proof(bundle, broken),
        contracts=contracts,
    )

    assert not report.ok
    assert "feature_proof_row_replay_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_refreshed_case_outcome_tamper() -> None:
    snapshot, bundle, contracts = _unauthorized_evaluation()
    outcome = next(
        item
        for item in bundle.feature_case_outcomes
        if item.feature_state == "unknown"
        and len(set(item.scope_outcome_ids)) > 1
    )
    broken = outcome.model_copy(update={"feature_state": "present"})
    broken = broken.model_copy(
        update={
            "outcome_fingerprint": canonical_hash(
                broken.model_dump(mode="json", exclude={"outcome_fingerprint"})
            )
        }
    )
    updated = bundle.model_copy(
        update={
            "feature_case_outcomes": [
                broken if item.feature_id == broken.feature_id else item
                for item in bundle.feature_case_outcomes
            ]
        }
    )

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(updated),
        contracts=contracts,
    )

    assert not report.ok
    assert "feature_case_outcome_semantic_mismatch" in {
        issue.code for issue in report.issues
    }
    assert "feature_case_aggregation_replay_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_refreshed_case_proof_tamper() -> None:
    snapshot, bundle, contracts = _unauthorized_evaluation()
    proof = next(
        item for item in bundle.feature_case_proofs if item.feature_state == "unknown"
    )
    broken = _refresh_proof(
        proof.model_copy(update={"feature_state": "present"})
    )
    updated = bundle.model_copy(
        update={
            "feature_case_proofs": [
                broken if item.feature_id == broken.feature_id else item
                for item in bundle.feature_case_proofs
            ]
        }
    )

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(updated),
        contracts=contracts,
    )

    assert not report.ok
    assert "feature_case_proof_semantic_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_refreshed_coverage_input_tamper() -> None:
    snapshot, bundle, contracts = _evaluation()
    target = bundle.coverage_inputs[0]
    tampered = _refresh_coverage_input(
        target.model_copy(
            update={
                "required_fact_set_refs": [
                    *target.required_fact_set_refs,
                    "tampered-fact-set",
                ]
            }
        )
    )
    updated = bundle.model_copy(
        update={
            "coverage_inputs": [
                tampered
                if item.coverage_input_id == target.coverage_input_id
                else item
                for item in bundle.coverage_inputs
            ]
        }
    )

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(updated),
        contracts=contracts,
    )

    assert not report.ok
    assert "coverage_input_semantic_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_refreshed_coverage_result_tamper() -> None:
    snapshot, bundle, contracts = _evaluation()
    target = bundle.coverage_results[0]
    tampered = _refresh_coverage_result(
        target.model_copy(
            update={"derivation_basis": target.derivation_basis + "|tampered"}
        )
    )
    updated = bundle.model_copy(
        update={
            "coverage_results": [
                tampered
                if item.coverage_result_id == target.coverage_result_id
                else item
                for item in bundle.coverage_results
            ]
        }
    )

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(updated),
        contracts=contracts,
    )

    assert not report.ok
    assert "coverage_result_semantic_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_missing_bundle_versions_after_bundle_refresh() -> None:
    snapshot, bundle, contracts = _evaluation()
    for version_key in ("feature_bundle", "engine", "contract"):
        versions = dict(bundle.versions)
        versions.pop(version_key)
        report = verify_feature_evaluation_replay(
            snapshot=snapshot,
            bundle=_refresh_bundle(bundle.model_copy(update={"versions": versions})),
            contracts=contracts,
        )
        codes = {issue.code for issue in report.issues}
        assert not report.ok, version_key
        assert "bundle_versions_semantic_mismatch" in codes, version_key
        if version_key == "feature_bundle":
            assert "feature_bundle_digest_missing" in codes, version_key
        else:
            assert "bundle_version_missing" in codes, version_key

    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(bundle.model_copy(update={"versions": {}})),
        contracts=contracts,
    )
    codes = {issue.code for issue in report.issues}
    assert not report.ok
    assert "feature_bundle_digest_missing" in codes
    assert "bundle_versions_semantic_mismatch" in codes


def test_proof_replay_rejects_tampered_feature_bundle_digest() -> None:
    snapshot, bundle, contracts = _evaluation()
    versions = dict(bundle.versions)
    versions["feature_bundle"] = "f" * 64
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(bundle.model_copy(update={"versions": versions})),
        contracts=contracts,
    )

    codes = {issue.code for issue in report.issues}
    assert not report.ok
    assert "feature_bundle_digest_mismatch" in codes
    assert "bundle_versions_semantic_mismatch" in codes


def test_proof_replay_rejects_missing_bundle_fingerprint() -> None:
    snapshot, bundle, contracts = _evaluation()
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=bundle.model_copy(update={"bundle_fingerprint": ""}),
        contracts=contracts,
    )

    codes = {issue.code for issue in report.issues}
    assert not report.ok
    assert "bundle_fingerprint_missing" in codes
    assert "bundle_fingerprint_semantic_mismatch" in codes


def test_proof_replay_rejects_deleted_support_after_bundle_refresh() -> None:
    snapshot, bundle, contracts = _evaluation()
    removed = bundle.feature_supports[0]
    remaining = [
        item
        for item in bundle.feature_supports
        if item.support_id != removed.support_id
    ]
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(
            bundle.model_copy(update={"feature_supports": remaining})
        ),
        contracts=contracts,
    )

    assert not report.ok
    assert "feature_support_semantic_count_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_refreshed_support_content_tamper() -> None:
    snapshot, bundle, contracts = _evaluation()
    target = bundle.feature_supports[0]
    tampered = target.model_copy(update={"confidence": 0.5})
    updated = bundle.model_copy(
        update={
            "feature_supports": [
                tampered if item.support_id == target.support_id else item
                for item in bundle.feature_supports
            ]
        }
    )
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(updated),
        contracts=contracts,
    )

    assert not report.ok
    assert "feature_support_semantic_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_deleted_review_item_after_bundle_refresh() -> None:
    snapshot, bundle, contracts = _evaluation()
    removed = bundle.review_items[0]
    remaining = [
        item for item in bundle.review_items if item.review_id != removed.review_id
    ]
    required_review_ids = {
        review_id
        for result in bundle.coverage_results
        for review_id in result.review_item_ids
    }
    gate = aggregate_review_state(
        remaining,
        required_review_ids=required_review_ids,
    )
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(
            bundle.model_copy(
                update={"review_items": remaining, "review_gate": gate}
            )
        ),
        contracts=contracts,
    )

    assert not report.ok
    assert "review_item_semantic_count_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_refreshed_review_content_tamper() -> None:
    snapshot, bundle, contracts = _evaluation()
    required_review_ids = {
        review_id
        for result in bundle.coverage_results
        for review_id in result.review_item_ids
    }
    target = next(
        (
            item
            for item in bundle.review_items
            if item.review_id not in required_review_ids
        ),
        bundle.review_items[0],
    )
    tampered = target.model_copy(
        update={"review_reason": target.review_reason + ":tampered"}
    )
    updated = bundle.model_copy(
        update={
            "review_items": [
                tampered if item.review_id == target.review_id else item
                for item in bundle.review_items
            ]
        }
    )
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(updated),
        contracts=contracts,
    )

    assert not report.ok
    assert "review_item_semantic_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_deleted_scope_manifest_after_bundle_refresh() -> None:
    snapshot, bundle, contracts = _evaluation()
    removed = bundle.scope_evidence_manifests[0]
    remaining = [
        item
        for item in bundle.scope_evidence_manifests
        if item.manifest_id != removed.manifest_id
    ]
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(
            bundle.model_copy(update={"scope_evidence_manifests": remaining})
        ),
        contracts=contracts,
    )

    assert not report.ok
    assert "scope_manifest_semantic_count_mismatch" in {
        issue.code for issue in report.issues
    }


def test_proof_replay_rejects_bundle_header_tamper_after_bundle_refresh() -> None:
    snapshot, bundle, contracts = _evaluation()
    report = verify_feature_evaluation_replay(
        snapshot=snapshot,
        bundle=_refresh_bundle(
            bundle.model_copy(
                update={
                    "decision_request_id": bundle.decision_request_id + "-tampered"
                }
            )
        ),
        contracts=contracts,
    )

    assert not report.ok
    assert "bundle_header_replay_mismatch" in {
        issue.code for issue in report.issues
    }
