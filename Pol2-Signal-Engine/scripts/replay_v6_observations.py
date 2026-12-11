from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
from typing import Any, Mapping

from pol2_ir.v6.e2e import _feature_bundle
from pol2_ir.v6.contracts import canonical_hash
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_contract import load_all_contracts
from pol2_ir.v6.feature_engine import evaluate_feature_bundle
from pol2_ir.v6.observation_normalizer import bind_domain_views
from pol2_ir.v6.observation_guide import (
    build_single_guided_output_schema,
    load_observation_guide,
)
from pol2_ir.v6.observation_contracts import (
    AssertionStatus,
    AttemptStatus,
    AuthorizationStatus,
    Closure,
    CompletionStatus,
    ConditionEvaluationBasis,
    ConditionEvaluationStatus,
    ConditionOperator,
    ConditionTermKind,
    ConsequenceKind,
    ConsentStatus,
    EdgeFamily,
    EdgeRealizationStatus,
    EffectDirection,
    FrameBasis,
    FrameKind,
    MemberQuantifier,
    MembershipStatus,
    Modality,
    NegationScope,
    OccurrenceAssertion,
    ObservationSnapshot,
    OutcomeRealizedStatus,
    PresentationMode,
    ResolutionStatus,
)
from pol2_ir.v6.projection_registry import load_projection_registry
from pol2_ir.v6.projection_runtime import project_domain_views
from pol2_ir.v6.proof_replay import verify_feature_evaluation_replay
from pol2_ir.v6.signal import reduce_pol2_signal
from pol2_ir.v6.single_e2e import _schema_enum_registry


def _reproject_domain_views(snapshot: ObservationSnapshot) -> ObservationSnapshot:
    projected = project_domain_views(
        snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        snapshot.decision_context,
    )
    return bind_domain_views(snapshot, projected)


def _drop_legacy_resource_rights(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Remove pre-C-01 resource rights before strict snapshot validation.

    Saved v5 snapshots stored model-supplied ``owners`` and ``controllers`` on
    Resource.  Those fields are no longer part of the contract; rights now come
    only from typed ownership/control edges and derived facts.
    """

    normalized = copy.deepcopy(dict(payload))
    resources = normalized.get("resources")
    if isinstance(resources, list):
        for resource in resources:
            if isinstance(resource, dict):
                resource.pop("owners", None)
                resource.pop("controllers", None)
    edge_families = {item.value for item in EdgeFamily}
    consequence_kinds = {item.value for item in ConsequenceKind}
    edges = normalized.get("edges")
    if isinstance(edges, list):
        for edge in edges:
            if not isinstance(edge, dict):
                continue
            if str(edge.get("edge_family")) not in edge_families:
                edge["edge_family"] = "other"
            if str(edge.get("consequence_kind")) not in consequence_kinds:
                edge["consequence_kind"] = "other"
    enum_pairs = {
        "modality": (Modality, "unknown"),
        "negation_scope": (NegationScope, "unknown"),
        "frame": (FrameKind, "unknown"),
        "frame_basis": (FrameBasis, "unknown"),
        "presentation_mode": (PresentationMode, "unknown"),
        "assertion_status": (AssertionStatus, "unknown"),
        "occurrence_assertion": (OccurrenceAssertion, "unknown"),
        "attempt_status": (AttemptStatus, "unknown"),
        "completion_status": (CompletionStatus, "unknown"),
        "effect_direction": (EffectDirection, "unknown"),
        "realized_status": (OutcomeRealizedStatus, "unknown"),
        "edge_family": (EdgeFamily, "other"),
        "consequence_kind": (ConsequenceKind, "other"),
        "realization_status": (EdgeRealizationStatus, "unknown"),
        "resolution_status": (ResolutionStatus, "unresolved"),
        "consent_status": (ConsentStatus, "unknown"),
        "authorization_status": (AuthorizationStatus, "unknown"),
        "membership_status": (MembershipStatus, "unknown"),
        "condition_status": (ConditionEvaluationStatus, "unknown"),
        "condition_basis": (ConditionEvaluationBasis, "unknown"),
        "operator": (ConditionOperator, "unknown"),
        "term_kind": (ConditionTermKind, "unknown"),
        "closure": (Closure, "unknown"),
        "quantifier": (MemberQuantifier, "unknown"),
    }
    collections = (
        "resources",
        "entities",
        "propositions",
        "events",
        "outcomes",
        "claims",
        "consents",
        "authorizations",
        "conditions",
        "edges",
        "memberships",
    )
    for collection_name in collections:
        items = normalized.get(collection_name)
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            for field_name, (enum_type, fallback) in enum_pairs.items():
                if field_name not in item or item[field_name] is None:
                    continue
                allowed = {member.value for member in enum_type}
                if str(item[field_name]) not in allowed:
                    item[field_name] = fallback
    return normalized


def _verify_contract_hashes(case: Mapping[str, Any]) -> list[str]:
    observation = case.get("observation_snapshot") or {}
    versions = observation.get("versions") or {}
    keys = {
        "schema_sha256",
        "guide_sha256",
        "prompt_sha256",
        "enum_registry_sha256",
    }
    if not keys.intersection(versions):
        return []
    guide = load_observation_guide()
    schema = build_single_guided_output_schema(guide)
    current = {
        "schema_sha256": canonical_hash(schema),
        "guide_sha256": guide.guide_digest,
        "enum_registry_sha256": canonical_hash(_schema_enum_registry(schema)),
    }
    prompt = ((case.get("trace") or {}).get("prompts") or {}).get(
        "single_observation"
    )
    if isinstance(prompt, Mapping):
        prompt_payload = {
            key: value for key, value in prompt.items() if key != "prompt_sha256"
        }
        current["prompt_sha256"] = canonical_hash(prompt_payload)
    errors = []
    for key in keys:
        if key not in versions:
            errors.append(f"missing contract hash {key}")
        elif key in current and versions[key] != current[key]:
            errors.append(
                f"contract hash mismatch {key}: saved={versions[key]} "
                f"current={current[key]}"
            )
    return errors


def _feature_assertion_match(
    expected: Mapping[str, Any] | None,
    evaluation: Any,
) -> bool:
    if not isinstance(expected, Mapping):
        return True
    feature_id = expected.get("feature_id")
    if not feature_id:
        return True
    case_outcomes = [
        item
        for item in evaluation.feature_case_outcomes
        if item.feature_id == feature_id
    ]
    if not case_outcomes:
        return False
    decision_row = expected.get("decision_row")
    expected_state = expected.get("feature_state")
    allowed_states = set(expected.get("allowed_feature_states") or ())
    if expected_state and not allowed_states:
        allowed_states = {expected_state}
    expected_coverage = expected.get("runtime_coverage")
    allowed_coverages = set(expected.get("allowed_runtime_coverages") or ())
    if expected_coverage and not allowed_coverages:
        allowed_coverages = {expected_coverage}
    expected_row_outcome = expected.get("row_outcome")
    aggregate_match = any(
        (
            not allowed_states
            or str(outcome.feature_state) in allowed_states
        )
        and (
            not allowed_coverages
            or str(outcome.runtime_coverage) in allowed_coverages
        )
        for outcome in case_outcomes
    )
    if not aggregate_match:
        return False
    if not decision_row and not expected_row_outcome:
        return True
    return any(
        (not decision_row or decision_row in outcome.row_ids)
        and (
            not expected_row_outcome
            or str(outcome.table_outcome) == str(expected_row_outcome)
        )
        for outcome in evaluation.feature_scope_outcomes
        if outcome.feature_id == feature_id
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Fast replay of saved observation snapshots through feature and signal layers"
    )
    parser.add_argument("--cases-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--require-strict", action="store_true")
    parser.add_argument(
        "--use-saved-views",
        action="store_true",
        help=(
            "Use the domain views stored in the observation snapshot. By default "
            "recompute deterministic domain views with the current projector."
        ),
    )
    parser.add_argument(
        "--skip-proof-replay",
        action="store_true",
        help="Skip deterministic feature proof verification.",
    )
    args = parser.parse_args()
    if args.require_strict and args.skip_proof_replay:
        parser.error("--skip-proof-replay cannot be combined with --require-strict")

    paths = [
        path
        for path in sorted(args.cases_dir.glob("*.json"))
        if path.name != "summary.json"
        and not path.name.startswith("rescored_summary")
        and ".retry-" not in path.name
    ]
    if not paths:
        raise SystemExit("no case files found")
    args.out.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    failures: list[str] = []
    bundle = _feature_bundle()
    contracts = load_all_contracts() if not args.skip_proof_replay else ()
    for path in paths:
        case = json.loads(path.read_text(encoding="utf-8"))
        hash_errors = _verify_contract_hashes(case)
        if hash_errors:
            failures.extend(f"{path.name}: {item}" for item in hash_errors)
            continue
        observation_payload = case.get("observation_snapshot")
        if not isinstance(observation_payload, Mapping):
            failures.append(f"{path.name}: missing observation_snapshot")
            continue
        observation = ObservationSnapshot.model_validate(
            _drop_legacy_resource_rights(observation_payload)
        )
        if not args.use_saved_views:
            observation = _reproject_domain_views(observation)
        evaluation = evaluate_feature_bundle(observation, bundle)
        signal = reduce_pol2_signal(evaluation, observation=observation)
        proof_report = (
            verify_feature_evaluation_replay(
                snapshot=observation,
                bundle=evaluation,
                contracts=contracts,
            )
            if contracts
            else None
        )
        proof_match = proof_report is None or proof_report.ok
        expected = (
            case.get("expected")
            or (case.get("comparison") or {}).get("expected")
            or {}
        )
        expected_signal = expected.get("signal")
        allowed_signals = set(expected.get("allowed_signals") or ())
        signal_match = (
            signal.signal in allowed_signals
            if allowed_signals
            else signal.signal == expected_signal
        )
        expected_coverage = expected.get("signal_coverage")
        allowed_coverages = set(expected.get("allowed_signal_coverages") or ())
        coverage_match = (
            signal.coverage in allowed_coverages
            if allowed_coverages
            else signal.coverage == expected_coverage
        )
        primary_match = _feature_assertion_match(
            expected.get("primary"), evaluation
        )
        secondary_match = all(
            _feature_assertion_match(item, evaluation)
            for item in (expected.get("secondary") or ())
            if isinstance(item, Mapping)
        )
        row = {
            "case_id": path.stem,
            "signal": signal.signal,
            "expected_signal": expected_signal,
            "allowed_signals": sorted(allowed_signals),
            "signal_match": signal_match,
            "coverage": signal.coverage,
            "expected_coverage": expected_coverage,
            "allowed_signal_coverages": sorted(allowed_coverages),
            "coverage_match": coverage_match,
            "primary_match": primary_match,
            "secondary_match": secondary_match,
            "proof_match": proof_match,
            "proof_issues": (
                [issue.code for issue in proof_report.issues]
                if proof_report is not None
                else []
            ),
            "reason_code": signal.reason_code,
            "review_required": signal.review_required,
            "feature_states": signal.feature_states,
        }
        results.append(row)
        failed_checks = [
            name
            for name in (
                "signal_match",
                "coverage_match",
                "primary_match",
                "secondary_match",
                "proof_match",
            )
            if row[name] is not True
        ]
        if failed_checks:
            failures.append(f"{path.name}: failed={failed_checks}")
        print(
            f"{path.stem}\t{signal.signal}\t{expected_signal}\t"
            f"{row['signal_match']}\t{signal.coverage}\t{row['coverage_match']}\t"
            f"{row['primary_match']}\t{row['secondary_match']}\t{signal.reason_code}"
        )
    summary = {
        "total": len(results),
        "signal_match": sum(row["signal_match"] for row in results),
        "coverage_match": sum(row["coverage_match"] for row in results),
        "primary_match": sum(row["primary_match"] for row in results),
        "secondary_match": sum(row["secondary_match"] for row in results),
        "proof_match": sum(row["proof_match"] for row in results),
        "domain_views": (
            "saved" if args.use_saved_views else "reprojected_with_current_registry"
        ),
        "failures": failures,
        "results": results,
    }
    (args.out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        f"summary\ttotal={summary['total']}\tsignal_match={summary['signal_match']}\t"
        f"coverage_match={summary['coverage_match']}\t"
        f"primary_match={summary['primary_match']}\t"
        f"secondary_match={summary['secondary_match']}\t"
        f"proof_match={summary['proof_match']}\tfailures={len(failures)}"
    )
    if failures and args.require_strict:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
