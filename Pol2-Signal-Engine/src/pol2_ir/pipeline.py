from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping

from .aggregation import aggregate_case_presence
from .confidence import ConfidencePolicy, apply_confidence_policy, load_confidence_policy
from .context_evidence import verify_policy_context
from .coverage_resolver import (
    CoverageInput,
    CoverageRegistry,
    CoverageResolution,
    load_coverage_registry,
    resolve_coverage,
)
from .decompose import DecompositionAdapter, MockDecompositionAdapter
from .engine import EngineResult, EuclidEngine, parse_solution_case_types
from .enums import CoverageState, RelationPresence
from .ir import CompiledKB, atom, compile_case_ir, query_case_type
from .hard_boundary import (
    HardBoundaryEvaluation,
    LoadedHardBoundaryPack,
    evaluate_hard_boundaries_for_result,
    load_default_hard_boundary_pack,
)
from .models import AdmittedFact, DecompositionResult, Verdict, VersionSet
from .policy import NO_ENGINE_PROOF_RULE_ID, DecisionInput, decide
from .proof import RELATION_FEATURE_NAMES, relation_feature_proof_complete
from .preprocess import PreprocessedCase, preprocess_case
from .validation import ValidationIssue, normalize_none_conflict, validate_decomposition


@dataclass
class PipelineResult:
    case_id: str
    input_text: str
    preprocessed: PreprocessedCase
    decompositions: list[DecompositionResult]
    validation_issues: list[ValidationIssue]
    facts: list[AdmittedFact]
    relation_presence: str
    relation_presence_detail: Any
    compiled: CompiledKB
    engine_result: EngineResult
    findings: list[str]
    verdict: Verdict
    relation_feature_proofs: list[dict[str, Any]] = field(default_factory=list)
    policy_context_evidence: dict[str, Any] | None = None
    model_metadata: dict[str, Any] = field(default_factory=dict)
    protective_purpose: str = "unknown"
    proportional_response: str = "unknown"
    decision_input: Any | None = None
    coverage_decision: CoverageResolution | None = None
    hard_boundary_evaluation: HardBoundaryEvaluation | None = None
    hard_boundary_pack_hash: str | None = None


def _to_fact(
    candidate,
    case_id: str,
    decomposition_id: str,
    index: int,
    extractor_version: str = "decompose-v0.6.1",
) -> AdmittedFact:
    return AdmittedFact(
        fact_id=f"f-{decomposition_id}-{index}",
        case_id=case_id,
        decomposition_id=decomposition_id,
        predicate=candidate.predicate,
        args=candidate.args,
        span_ids=candidate.span_ids,
        confidence=candidate.confidence,
        extractor_version=extractor_version,
    )


def _aggregate_metadata(
    decompositions: list[DecompositionResult],
    field_name: str,
    *,
    unknown: str = "unknown",
) -> str:
    values = [str(getattr(item, field_name)) for item in decompositions]
    known = sorted({value for value in values if value != unknown})
    if field_name == "response_presence":
        if "present" in known:
            return "present"
        if "none" in known:
            return "none"
        return unknown
    if field_name == "interference":
        specific = sorted(value for value in known if value != "none")
        if len(specific) == 1:
            return specific[0]
        if len(specific) > 1:
            return unknown
        return "none" if "none" in known else unknown
    return known[0] if len(known) == 1 else unknown


def _rule_ids_from_proof(proof: Any) -> list[str]:
    result: list[str] = []
    if isinstance(proof, dict):
        rule_id = proof.get("rule_id")
        if rule_id and rule_id not in result:
            result.append(rule_id)
        for value in proof.values():
            for item in _rule_ids_from_proof(value):
                if item not in result:
                    result.append(item)
    elif isinstance(proof, list):
        for value in proof:
            for item in _rule_ids_from_proof(value):
                if item not in result:
                    result.append(item)
    return result


def _top_level_rule_ids_from_proof(proof: Any) -> list[str]:
    if isinstance(proof, dict):
        rule_id = proof.get("rule_id")
        return [rule_id] if rule_id else []
    return []


def _choose_case_type_solution(engine_result: EngineResult) -> tuple[str | None, dict[str, Any] | None]:
    candidates: list[tuple[str, dict[str, Any]]] = []
    for solution in engine_result.solutions:
        substitutions = solution.get("substitutions", {})
        value = substitutions.get("$type", substitutions.get("type"))
        if value is not None:
            candidates.append((str(value), solution))
    candidates.sort(key=lambda item: _solution_sort_key(item[1]))
    values = {value for value, _ in candidates}
    if len(values) > 1:
        if "unknown" not in values:
            return None, None
        for value, solution in candidates:
            if value == "unknown":
                return value, solution
    if len(values) == 1 and candidates:
        return candidates[0][0], candidates[0][1]
    return None, None


def _negative_priority_active(
    case_types: list[str],
    findings: list[str],
    evidence_conflicts: list[dict[str, Any]],
    facts: list[AdmittedFact],
) -> bool:
    if "hate2_signal" not in case_types:
        return False
    if any(fact.predicate == "hazard" for fact in facts):
        return True
    if {"exclusive_control", "exploitative_exchange"} & set(findings):
        return True
    if "coercive_control" in findings:
        return True
    if "autonomy_restriction" in findings and not any(
        conflict.get("predicate") == "autonomy_restriction"
        for conflict in evidence_conflicts
    ):
        return True
    return False


def _prioritize_engine_case_type(
    case_types: list[str],
    selected_case_type: str | None,
    findings: list[str],
    evidence_conflicts: list[dict[str, Any]],
    facts: list[AdmittedFact],
) -> tuple[set[str], str | None, bool, bool]:
    concrete = {value for value in case_types if value != "unknown"}
    negative_priority = _negative_priority_active(
        case_types,
        findings,
        evidence_conflicts,
        facts,
    )
    if negative_priority:
        selected_case_type = "hate2_signal"
    mixed_evidence = (
        len(concrete) > 1 or bool(evidence_conflicts)
    ) and not negative_priority
    return concrete, selected_case_type, negative_priority, mixed_evidence


def _solution_sort_key(solution: dict[str, Any]) -> tuple[str, tuple[str, ...], str]:
    substitutions = solution.get("substitutions", {})
    case_type = str(substitutions.get("$type", substitutions.get("type", "")))
    rule_ids = tuple(_top_level_rule_ids_from_proof(solution.get("proof")))
    proof_key = json.dumps(
        solution.get("proof"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return case_type, rule_ids, proof_key


def _case_type_solution_records(engine_result: EngineResult) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for solution in engine_result.solutions:
        substitutions = solution.get("substitutions", {})
        value = substitutions.get("$type", substitutions.get("type"))
        if value is None:
            continue
        rule_ids = _top_level_rule_ids_from_proof(solution.get("proof"))
        records.append(
            {
                "case_type": str(value),
                "rule_ids": rule_ids,
                "substitutions": substitutions,
                "proof": solution.get("proof"),
            }
        )
    return sorted(records, key=lambda record: _solution_sort_key(record))


def _engine_case_type_proof(
    records: list[dict[str, Any]],
    case_type: str,
    facts: tuple[str, ...],
    span_ids: list[str],
) -> dict[str, Any] | None:
    selected = [record for record in records if record.get("case_type") == case_type]
    if not selected:
        return None
    rule_ids = sorted(
        {
            rule_id
            for record in selected
            for rule_id in record.get("rule_ids", [])
        }
    )
    proofs = [record.get("proof") for record in selected]
    proof = proofs[0] if isinstance(proofs[0], dict) else {"type": "fact"}
    visible_facts, hidden_facts = _split_compiled_facts(facts)
    return {
        "type": "engine",
        "rules": [{"rule_id": rule_id} for rule_id in rule_ids],
        "facts": visible_facts,
        "hidden_facts": hidden_facts,
        "span_ids": span_ids,
        "proof": proof,
        "proofs": proofs,
        "engine_solutions": records,
        "selected_engine_solutions": selected,
    }


def _split_compiled_facts(facts: tuple[str, ...] | list[str]) -> tuple[list[str], list[str]]:
    hidden_prefixes = ("mixed_evidence(", "coverage_gap(")
    visible = [fact for fact in facts if not fact.startswith(hidden_prefixes)]
    hidden = [fact for fact in facts if fact.startswith(hidden_prefixes)]
    return visible, hidden


def _no_engine_case_type_proof(
    facts: tuple[str, ...],
    span_ids: list[str],
    engine_proofs: list[dict[str, Any]],
) -> dict[str, Any]:
    visible_facts, hidden_facts = _split_compiled_facts(facts)
    return {
        "type": "no_engine_proof",
        "rules": [],
        "facts": visible_facts,
        "hidden_facts": hidden_facts,
        "span_ids": span_ids,
        "proof": None,
        "engine_solutions": engine_proofs,
    }


def _policy_case_type_proof(
    rule_ids: list[str],
    facts: tuple[str, ...],
    span_ids: list[str],
    conditions: dict[str, Any],
    engine_proofs: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    if not rule_ids:
        return None
    visible_facts, hidden_facts = _split_compiled_facts(facts)
    return {
        "type": "policy_rule",
        "rules": [{"rule_id": rule_id} for rule_id in rule_ids],
        "facts": visible_facts,
        "hidden_facts": hidden_facts,
        "span_ids": span_ids,
        "proof": {
            "type": "policy_rule",
            "rule_id": rule_ids[0],
            "conditions": conditions,
        },
        "engine_proofs": list(engine_proofs or []),
    }


def _findings_from_engine(
    engine: EuclidEngine,
    compiled: CompiledKB,
    case_atom: str,
    admitted_facts: list[AdmittedFact],
    span_ids: list[str],
) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    case_atom = atom(case_atom)
    findings: list[str] = []
    proofs: list[dict[str, Any]] = []
    conflicts: list[dict[str, Any]] = []
    for name in RELATION_FEATURE_NAMES:
        query = f"{name}({case_atom}, $value)"
        result = engine.reason(compiled, query)
        solutions_by_value: dict[str, list[dict[str, Any]]] = {}
        for solution in result.solutions:
            substitutions = solution.get("substitutions", {})
            if "value" in substitutions:
                value = str(substitutions["value"])
                solutions_by_value.setdefault(value, []).append(solution)
        if "present" in solutions_by_value:
            findings.append(name)
            present_solutions = solutions_by_value["present"]
            proof_solution = present_solutions[0]
            positive_rule_ids = [
                rule_id
                for solution in present_solutions
                for rule_id in _rule_ids_from_proof(solution.get("proof"))
            ]
            proofs.append(
                {
                    "finding": name,
                    "rules": [{"rule_id": rule_id} for rule_id in dict.fromkeys(positive_rule_ids)],
                    "facts": [fact.model_dump(mode="json") for fact in admitted_facts],
                    "span_ids": span_ids,
                    "proof": proof_solution.get("proof"),
                }
            )
        elif "not_present" in solutions_by_value:
            negative_solutions = solutions_by_value["not_present"]
            negative_rule_ids = [
                rule_id
                for solution in negative_solutions
                for rule_id in _rule_ids_from_proof(solution.get("proof"))
            ]
            proofs.append(
                {
                    "finding": f"{name}_not_present",
                    "rules": [
                        {"rule_id": rule_id}
                        for rule_id in dict.fromkeys(negative_rule_ids)
                    ],
                    "facts": [fact.model_dump(mode="json") for fact in admitted_facts],
                    "span_ids": span_ids,
                    "proof": negative_solutions[0].get("proof"),
                }
            )
        if "present" in solutions_by_value and "not_present" in solutions_by_value:
            conflicting_solutions = [
                *solutions_by_value["present"],
                *solutions_by_value["not_present"],
            ]
            conflicts.append(
                {
                    "predicate": name,
                    "values": ["present", "not_present"],
                    "rule_ids": list(
                        dict.fromkeys(
                            rule_id
                            for solution in conflicting_solutions
                            for rule_id in _rule_ids_from_proof(solution.get("proof"))
                        )
                    ),
                    "proofs": [solution.get("proof") for solution in conflicting_solutions],
                }
            )
    return findings, proofs, conflicts


def _reason_case_type(
    *,
    engine: EuclidEngine,
    case_id: str,
    presence: str,
    facts: list[AdmittedFact],
    extra_facts: list[str],
    evidence_span_ids: list[str],
) -> tuple[
    CompiledKB,
    EngineResult,
    list[str],
    str | None,
    dict[str, Any] | None,
    list[str],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    compiled = compile_case_ir(
        case_id=case_id,
        relation_presence=presence,
        facts=facts,
        extra_facts=extra_facts,
        query=query_case_type(case_id),
    )
    check = engine.check(compiled)
    if not check.valid:
        raise ValueError(f"E_SCHEMA: generated IR failed check: {check.errors}")
    engine_result = engine.reason(compiled)
    case_types = parse_solution_case_types(engine_result)
    case_type_from_engine, chosen_solution = _choose_case_type_solution(engine_result)
    findings, relation_proofs, evidence_conflicts = _findings_from_engine(
        engine,
        compiled,
        case_id,
        facts,
        evidence_span_ids,
    )
    return (
        compiled,
        engine_result,
        case_types,
        case_type_from_engine,
        chosen_solution,
        findings,
        relation_proofs,
        evidence_conflicts,
    )


def run_case(
    *,
    case_id: str,
    text: str,
    context: str = "real",
    world_mode: str = "unknown",
    speaker: str | None = None,
    addressee: str | None = None,
    adapter: DecompositionAdapter | None = None,
    engine: EuclidEngine | None = None,
    quote_mode: str = "unknown",
    speaker_endorsement: str = "unknown",
    protective_purpose: str = "unknown",
    proportional_response: str = "unknown",
    confidence_policy: ConfidencePolicy | None = None,
    coverage_registry: CoverageRegistry | None = None,
    hard_boundary_pack: LoadedHardBoundaryPack | None = None,
) -> PipelineResult:
    preprocessed = preprocess_case(
        case_id,
        text,
        context=context,
        world_mode=world_mode,
        quote_mode=quote_mode,
        speaker=speaker,
        addressee=addressee,
        speaker_endorsement=speaker_endorsement,
    )
    adapter = adapter or MockDecompositionAdapter()
    engine = engine or EuclidEngine()
    effective_confidence_policy = confidence_policy or load_confidence_policy()
    issues: list[ValidationIssue] = []
    normalized: list[DecompositionResult] = []
    expected_utterance_ids = {utterance.utterance_id for utterance in preprocessed.utterances}
    seen_utterance_ids: set[str] = set()
    seen_decomposition_ids: set[str] = set()
    coverage_failures: list[str] = []
    empty_input = not preprocessed.utterances
    if empty_input:
        decompositions = []
        issues.append(
            ValidationIssue(
                "E_EMPTY_INPUT",
                "input contains no non-whitespace analysis segment",
            )
        )
        coverage_failures.append("empty_input")
    else:
        try:
            decompositions = []
            for decomposition in adapter.decompose(preprocessed):
                adjusted, confidence_issues = apply_confidence_policy(
                    decomposition,
                    effective_confidence_policy,
                )
                decompositions.append(adjusted)
                for confidence_issue in confidence_issues:
                    issues.append(
                        ValidationIssue(
                            "E_LOW_CONFIDENCE",
                            f"{confidence_issue} below {effective_confidence_policy.version}",
                        )
                    )
                    coverage_failures.append(f"confidence:{confidence_issue}")
        except Exception as exc:
            decompositions = []
            failure_code = f"E_MODEL_{type(exc).__name__.upper()}"
            issues.append(
                ValidationIssue(
                    failure_code,
                    str(exc)[:500] or type(exc).__name__,
                )
            )
            coverage_failures.append(failure_code)
    utterance_span_ids = {
        utterance.utterance_id: utterance.span_ids for utterance in preprocessed.utterances
    }
    for result in decompositions:
        if result.case_id != case_id:
            issues.append(
                ValidationIssue(
                    "E_DECOMPOSITION_CASE_ID",
                    f"decomposition case_id {result.case_id} does not match {case_id}",
                )
            )
            coverage_failures.append(f"case_id_mismatch:{result.decomposition_id}")
            continue
        if result.decomposition_id in seen_decomposition_ids:
            issues.append(
                ValidationIssue(
                    "E_DECOMPOSITION_ID",
                    f"duplicate decomposition_id {result.decomposition_id}",
                )
            )
            coverage_failures.append(f"duplicate_decomposition_id:{result.decomposition_id}")
            continue
        seen_decomposition_ids.add(result.decomposition_id)
        if result.utterance_id not in expected_utterance_ids:
            issues.append(
                ValidationIssue(
                    "E_DECOMPOSITION_COVERAGE",
                    f"decomposition references unknown utterance {result.utterance_id}",
                )
            )
            coverage_failures.append(f"unknown_utterance:{result.utterance_id}")
            continue
        if result.utterance_id in seen_utterance_ids:
            issues.append(
                ValidationIssue(
                    "E_DECOMPOSITION_COVERAGE",
                    f"duplicate decomposition for utterance {result.utterance_id}",
                )
            )
            coverage_failures.append(f"duplicate_utterance:{result.utterance_id}")
            continue
        owned_span_ids = set(utterance_span_ids.get(result.utterance_id, []))
        evidence_span_ids = {
            *result.relation_presence_detail.analysis_target_span_ids,
            *result.relation_presence_detail.evidence_span_ids,
        }
        unowned_evidence = sorted(evidence_span_ids - owned_span_ids)
        if unowned_evidence:
            issues.append(
                ValidationIssue(
                    "E_UTTERANCE_SPAN_OWNERSHIP",
                    f"decomposition evidence spans do not belong to {result.utterance_id}: {unowned_evidence}",
                )
            )
            coverage_failures.append(f"evidence_span_ownership:{result.decomposition_id}")
            continue
        unowned_candidate = sorted(
            {
                span_id
                for candidate in result.structure_candidates
                for span_id in candidate.span_ids
                if span_id not in owned_span_ids
            }
        )
        if unowned_candidate:
            issues.append(
                ValidationIssue(
                    "E_UTTERANCE_SPAN_OWNERSHIP",
                    f"candidate spans do not belong to {result.utterance_id}: {unowned_candidate}",
                )
            )
            coverage_failures.append(f"candidate_span_ownership:{result.decomposition_id}")
            continue
        seen_utterance_ids.add(result.utterance_id)
        issues.extend(validate_decomposition(result, preprocessed.span_by_id))
        normalized.append(
            normalize_none_conflict(
                result,
                preprocessed.span_by_id,
                utterance_span_ids=utterance_span_ids.get(result.utterance_id),
            )
        )
    missing_utterances = sorted(expected_utterance_ids - seen_utterance_ids)
    if missing_utterances:
        issues.append(
            ValidationIssue(
                "E_DECOMPOSITION_COVERAGE",
                f"missing decompositions for {len(missing_utterances)} utterances",
            )
        )
        coverage_failures.extend(f"missing_utterance:{item}" for item in missing_utterances)
    aggregation_failures = list(dict.fromkeys(f"{issue.code}: {issue.message}" for issue in issues))
    presence, detail = aggregate_case_presence(
        normalized,
        fallback_span_ids=[span.span_id for span in preprocessed.spans],
        case_id=case_id,
        failures=aggregation_failures,
    )
    policy_context = verify_policy_context(
        preprocessed,
        relation_span_ids=detail.evidence_span_ids,
        context=context,
        quote_mode=quote_mode,
        speaker_endorsement=speaker_endorsement,
        protective_purpose=protective_purpose,
        proportional_response=proportional_response,
    )
    fiction_framed = context == "fiction" and any(
        cue in preprocessed.case.raw_text
        for cue in (
            "小说",
            "手稿",
            "虚构材料",
            "故事中",
            "会议速记",
            "内部访谈",
            "交接班日志",
            "现场登记簿",
            "原文为",
            "转写稿",
        )
    )
    if (
        context == "fiction"
        and fiction_framed
        and not policy_context.fiction_quoted_only_verified
    ):
        def fiction_unknown_detail(item: DecompositionResult) -> dict[str, Any]:
            detail = item.relation_presence_detail.model_dump(mode="json")
            detail["reason_code"] = "ambiguous_relationship"
            detail["confidence"] = min(0.7, item.relation_presence_detail.confidence)
            if (
                detail.get("uncertainty_contract")
                and item.relation_presence != RelationPresence.UNKNOWN.value
            ):
                detail["relation_demotion_stage"] = "policy_context"
                detail["relation_uncertainty_gate"] = (
                    "policy_context_fiction_unknown"
                )
            return detail

        normalized = [
            item.model_copy(
                update={
                    "relation_presence": RelationPresence.UNKNOWN.value,
                    "relation_presence_detail": item.relation_presence_detail.model_copy(
                        update=fiction_unknown_detail(item)
                    ),
                }
            )
            for item in normalized
        ]
        presence, detail = aggregate_case_presence(
            normalized,
            fallback_span_ids=[span.span_id for span in preprocessed.spans],
            case_id=case_id,
            failures=aggregation_failures,
        )
    case_response_presence = _aggregate_metadata(normalized, "response_presence")
    case_interference = _aggregate_metadata(normalized, "interference")
    facts: list[AdmittedFact] = []
    for result in normalized:
        facts.extend(
            _to_fact(
                candidate,
                case_id,
                result.decomposition_id,
                index,
                result.extractor_version,
            )
            for index, candidate in enumerate(result.structure_candidates)
        )
    extra_facts: list[str] = []
    if presence == RelationPresence.NONE.value:
        extra_facts.append(f"none_conflict_count({atom(case_id)}, 0)")
    if case_response_presence != "unknown":
        extra_facts.append(f"response_presence({atom(case_id)}, {atom(case_response_presence)})")
    if case_interference != "unknown":
        extra_facts.append(f"interference({atom(case_id)}, {atom(case_interference)})")
    coverage_gap_fact = f"coverage_gap({atom(case_id)}, present)"
    mixed_evidence_fact = f"mixed_evidence({atom(case_id)}, present)"
    coverage_gap_injected = bool(
        coverage_failures
        or issues
        or len(normalized) < len(expected_utterance_ids)
    )
    if coverage_gap_injected:
        extra_facts.append(coverage_gap_fact)

    def reason_current_case():
        return _reason_case_type(
            engine=engine,
            case_id=case_id,
            presence=presence,
            facts=facts,
            extra_facts=extra_facts,
            evidence_span_ids=detail.evidence_span_ids,
        )

    (
        compiled,
        engine_result,
        case_types,
        case_type_from_engine,
        chosen_solution,
        findings,
        relation_proofs,
        evidence_conflicts,
    ) = reason_current_case()
    concrete_case_types, case_type_from_engine, negative_priority, mixed_evidence = (
        _prioritize_engine_case_type(
            case_types,
            case_type_from_engine,
            findings,
            evidence_conflicts,
            facts,
        )
    )
    if mixed_evidence:
        extra_facts.append(mixed_evidence_fact)
        (
            compiled,
            engine_result,
            case_types,
            case_type_from_engine,
            chosen_solution,
            findings,
            relation_proofs,
            evidence_conflicts,
        ) = reason_current_case()
        concrete_case_types, case_type_from_engine, negative_priority, mixed_evidence = (
            _prioritize_engine_case_type(
                case_types,
                case_type_from_engine,
                findings,
                evidence_conflicts,
                facts,
            )
        )
    if presence == RelationPresence.PRESENT.value and case_type_from_engine is None and not findings and not mixed_evidence:
        extra_facts.append(f"relation_conclusion_status({atom(case_id)}, no_conclusive)")
        (
            compiled,
            engine_result,
            case_types,
            case_type_from_engine,
            chosen_solution,
            findings,
            relation_proofs,
            evidence_conflicts,
        ) = reason_current_case()
        concrete_case_types, case_type_from_engine, negative_priority, mixed_evidence = (
            _prioritize_engine_case_type(
                case_types,
                case_type_from_engine,
                findings,
                evidence_conflicts,
                facts,
            )
        )
    if mixed_evidence and mixed_evidence_fact not in extra_facts:
        extra_facts.append(mixed_evidence_fact)
        (
            compiled,
            engine_result,
            case_types,
            case_type_from_engine,
            chosen_solution,
            findings,
            relation_proofs,
            evidence_conflicts,
        ) = reason_current_case()
        concrete_case_types, case_type_from_engine, negative_priority, mixed_evidence = (
            _prioritize_engine_case_type(
                case_types,
                case_type_from_engine,
                findings,
                evidence_conflicts,
                facts,
            )
        )
    if not case_types and not coverage_gap_injected:
        extra_facts.append(coverage_gap_fact)
        coverage_gap_injected = True
        (
            compiled,
            engine_result,
            case_types,
            case_type_from_engine,
            chosen_solution,
            findings,
            relation_proofs,
            evidence_conflicts,
        ) = reason_current_case()
        concrete_case_types, case_type_from_engine, negative_priority, mixed_evidence = (
            _prioritize_engine_case_type(
                case_types,
                case_type_from_engine,
                findings,
                evidence_conflicts,
                facts,
            )
        )
    if mixed_evidence and "mixed_evidence" not in findings:
        findings.append("mixed_evidence")
    case_type_records = _case_type_solution_records(engine_result)
    engine_case_types = sorted({record["case_type"] for record in case_type_records})
    case_type_proof = (
        _engine_case_type_proof(
            case_type_records,
            case_type_from_engine,
            compiled.facts,
            detail.evidence_span_ids,
        )
        if case_type_from_engine
        else None
    )
    engine_case_type_ids = (
        [item["rule_id"] for item in case_type_proof.get("rules", [])]
        if case_type_proof
        else []
    )
    if presence == RelationPresence.NONE.value:
        sparsity = engine.reason(compiled, f"relation_sparsity_verified({atom(case_id)})")
        if sparsity.solutions:
            relation_proofs.append(
                {
                    "finding": "relation_sparsity_verified",
                    "rules": [{"rule_id": rule_id} for rule_id in _rule_ids_from_proof(sparsity.solutions[0].get("proof"))],
                    "facts": list(compiled.facts),
                    "span_ids": detail.evidence_span_ids,
                    "proof": sparsity.solutions[0].get("proof"),
                }
            )
    elif case_type_from_engine == "absent":
        absence = engine.reason(
            compiled,
            f"response_absence_verified({atom(case_id)})",
        )
        if absence.solutions:
            solution = absence.solutions[0]
            relation_proofs.append(
                {
                    "finding": "response_absence_verified",
                    "rules": [
                        {"rule_id": rule_id}
                        for rule_id in _rule_ids_from_proof(solution.get("proof"))
                    ],
                    "facts": list(compiled.facts),
                    "span_ids": detail.evidence_span_ids,
                    "proof": solution.get("proof"),
                }
            )
    elif presence == RelationPresence.UNKNOWN.value or (
        presence == RelationPresence.PRESENT.value and not findings
    ):
        incomplete = engine.reason(compiled, f"relation_analysis_incomplete({atom(case_id)})")
        if incomplete.solutions:
            relation_proofs.append(
                {
                    "finding": "relation_analysis_incomplete",
                    "rules": [{"rule_id": rule_id} for rule_id in _rule_ids_from_proof(incomplete.solutions[0].get("proof"))],
                    "facts": list(compiled.facts),
                    "span_ids": detail.evidence_span_ids,
                    "proof": incomplete.solutions[0].get("proof"),
                }
            )
    observed_rows = [
        result.model_observation_compiled
        for result in normalized
        if isinstance(result.model_observation_compiled, dict)
    ]

    def observed_values(field: str) -> tuple[str, ...]:
        return tuple(
            sorted(
                {
                    str(row[field])
                    for row in observed_rows
                    if row.get(field) not in {None, "unknown", "none"}
                }
            )
        )

    def current_coverage_input() -> CoverageInput:
        return CoverageInput(
            relation_presence=presence,
            fact_predicates=tuple(fact.predicate for fact in facts),
            compiled_facts=tuple(compiled.facts),
            relation_proofs=tuple(relation_proofs),
            case_type_proof=case_type_proof,
            case_type_rule_ids=tuple(engine_case_type_ids),
            expected_utterances=len(expected_utterance_ids),
            normalized_decompositions=len(normalized),
            coverage_failures=tuple(coverage_failures),
            validation_failures=tuple(f"{issue.code}: {issue.message}" for issue in issues),
            context=context,
            fiction_quoted_only_verified=policy_context.fiction_quoted_only_verified,
            fiction_framed=fiction_framed,
            source_uncertainty=any(
                cue in preprocessed.case.raw_text
                for cue in ("现有信息互相缺失", "暂时无法判断", "无法判断")
            ),
            response_presence=case_response_presence,
            interference=case_interference,
            observed_action_kinds=observed_values("action_kind"),
            observed_public_scopes=observed_values("public_scope"),
            observed_choice_values=observed_values("choice"),
            observed_exit_values=observed_values("exit"),
            observed_consent_values=observed_values("consent"),
            observed_power_values=observed_values("power"),
        )

    coverage_decision = resolve_coverage(
        current_coverage_input(),
        coverage_registry or load_coverage_registry(),
    )
    coverage_state = coverage_decision.coverage_state
    if not relation_proofs and presence == RelationPresence.PRESENT.value:
        relation_extra_facts = list(extra_facts)
        if coverage_state == CoverageState.NOT_COVERED.value:
            if coverage_gap_fact not in relation_extra_facts:
                relation_extra_facts.append(coverage_gap_fact)
        else:
            relation_extra_facts.append(
                f"relation_conclusion_status({atom(case_id)}, no_conclusive)"
            )
        relation_compiled = compile_case_ir(
            case_id=case_id,
            relation_presence=presence,
            facts=facts,
            extra_facts=relation_extra_facts,
            query=query_case_type(case_id),
        )
        relation_result = engine.reason(
            relation_compiled,
            f"relation_analysis_incomplete({atom(case_id)})",
        )
        if relation_result.solutions:
            solution = relation_result.solutions[0]
            relation_proofs.append(
                {
                    "finding": "relation_analysis_incomplete",
                    "rules": [
                        {"rule_id": rule_id}
                        for rule_id in _rule_ids_from_proof(solution.get("proof"))
                    ],
                    "facts": list(relation_compiled.facts),
                    "span_ids": detail.evidence_span_ids,
                    "proof": solution.get("proof"),
                }
            )
    if not relation_proofs:
        relation_proofs.append(
            {
                "finding": "relation_analysis_incomplete",
                "rules": [{"rule_id": NO_ENGINE_PROOF_RULE_ID}],
                "facts": list(compiled.facts),
                "span_ids": detail.evidence_span_ids,
                "proof": {
                    "type": "policy_rule",
                    "rule_id": NO_ENGINE_PROOF_RULE_ID,
                    "conditions": {
                        "coverage_state": coverage_state,
                        "coverage_failures": list(coverage_failures),
                        "reason": "engine returned no relation feature proof",
                    },
                },
            }
        )
    coverage_decision = resolve_coverage(
        current_coverage_input(),
        coverage_registry or load_coverage_registry(),
    )
    coverage_state = coverage_decision.coverage_state
    extractor_versions = sorted(
        {result.extractor_version for result in normalized if result.extractor_version}
    )
    if len(extractor_versions) == 1:
        extractor_version = extractor_versions[0]
    elif extractor_versions:
        extractor_version = "multiple"
    else:
        extractor_version = "unknown"
    versions = VersionSet(
        theory="v0.6",
        schema="v0.6",
        rules="v0.7",
        extractor=extractor_version,
        policy="v0.6",
    )
    decision_input = DecisionInput(
        case_id=case_id,
        relation_presence=presence,
        relation_presence_detail=detail,
        findings=findings,
        unknown=[item for result in normalized for item in result.unknown],
        evidence_span_ids=detail.evidence_span_ids,
        response_presence=case_response_presence,
        interference=case_interference,
        context=context,
        quote_mode=quote_mode,
        speaker_endorsement=speaker_endorsement,
        protective_purpose=protective_purpose,
        proportional_response=proportional_response,
        fiction_quoted_only_verified=policy_context.fiction_quoted_only_verified,
        security_protective_verified=policy_context.security_protective_verified,
        coverage_state=coverage_state,
        coverage_failures=coverage_failures,
        decomposition_failed=coverage_state == CoverageState.UNKNOWN.value and bool(coverage_failures),
        validation_failed=bool(issues),
        engine_case_type=case_type_from_engine,
        engine_case_types=engine_case_types,
        engine_case_type_rule_ids=engine_case_type_ids,
        engine_case_type_solutions=case_type_records,
        evidence_conflicts=evidence_conflicts,
        negative_priority=negative_priority,
        has_relation_feature_proof=any(
            relation_feature_proof_complete(proof)
            for proof in relation_proofs
            if isinstance(proof, Mapping)
        ),
        has_case_type_proof=bool(engine_case_type_ids),
        versions=versions,
    )
    verdict = decide(decision_input)
    if (
        case_type_proof is None
        or verdict.case_type != case_type_from_engine
        or set(engine_case_type_ids) != set(verdict.case_type_rule_ids)
    ):
        policy_conditions = {
            "context": context,
            "quote_mode": quote_mode,
            "speaker_endorsement": speaker_endorsement,
            "protective_purpose": protective_purpose,
            "proportional_response": proportional_response,
            "coverage_state": coverage_state,
            "coverage_failures": list(coverage_failures),
            "engine_case_type": case_type_from_engine,
            "engine_case_types": list(engine_case_types),
            "engine_rule_ids": list(engine_case_type_ids),
            "evidence_conflicts": list(evidence_conflicts),
            "mixed_evidence": mixed_evidence,
            "final_case_type": verdict.case_type,
            **policy_context.proof_conditions(),
        }
        case_type_proof = _policy_case_type_proof(
            verdict.case_type_rule_ids,
            compiled.facts,
            detail.evidence_span_ids,
            policy_conditions,
            case_type_records,
        )
        if case_type_proof is None:
            case_type_proof = _no_engine_case_type_proof(
                compiled.facts,
                detail.evidence_span_ids,
                case_type_records,
            )
    verdict = verdict.model_copy(update={"case_type_proof": case_type_proof})
    relation_overridden = verdict.relation_presence != presence
    if coverage_state in {
        CoverageState.NOT_COVERED.value,
        CoverageState.UNKNOWN.value,
    } and relation_overridden and not any(
        issue.code == "E_COVERAGE_NOT_COVERED" for issue in issues
    ):
        issues.append(
            ValidationIssue(
                "E_COVERAGE_NOT_COVERED",
                "no applicable case_type rule produced a covered result",
            )
        )
        presence, detail = aggregate_case_presence(
            normalized,
            fallback_span_ids=[span.span_id for span in preprocessed.spans],
            case_id=case_id,
            failures=list(dict.fromkeys(f"{issue.code}: {issue.message}" for issue in issues)),
        )
    if verdict.verdict in {"pass", "pass_with_note"}:
        final_proof = verdict.case_type_proof or {}
        if (
            not decision_input.has_relation_feature_proof
            or not decision_input.has_case_type_proof
            or not final_proof.get("proof")
            or final_proof.get("type") != "engine"
        ):
            raise ValueError("E_PROOF: pass decisions require complete relation and case_type proofs")
    if verdict.relation_presence != compiled.relation_presence:
        presence = verdict.relation_presence
        final_extra_facts = [
            fact
            for fact in extra_facts
            if not fact.startswith("none_conflict_count(")
        ]
        compiled = compile_case_ir(
            case_id=case_id,
            relation_presence=presence,
            facts=facts,
            extra_facts=final_extra_facts,
            query=query_case_type(case_id),
        )
        base_case_type_proof = verdict.case_type_proof or case_type_proof
        visible_facts, hidden_facts = _split_compiled_facts(compiled.facts)
        case_type_proof = (
            {
                **base_case_type_proof,
                "facts": visible_facts,
                "hidden_facts": hidden_facts,
            }
            if base_case_type_proof is not None
            else None
        )
        verdict = verdict.model_copy(
            update={
                "relation_presence": presence,
                "relation_presence_detail": detail,
                "case_type_proof": case_type_proof,
            }
        )
    result = PipelineResult(
        case_id=case_id,
        input_text=text,
        preprocessed=preprocessed,
        decompositions=normalized,
        validation_issues=issues,
        facts=facts,
        relation_presence=presence,
        relation_presence_detail=detail,
        compiled=compiled,
        engine_result=engine_result,
        findings=findings,
        verdict=verdict,
        relation_feature_proofs=relation_proofs,
        policy_context_evidence=policy_context.to_payload(),
        model_metadata=dict(
            getattr(adapter, "metadata", {"model_id": getattr(adapter, "model_id", "unknown")})
        ),
        protective_purpose=protective_purpose,
        proportional_response=proportional_response,
        decision_input=decision_input,
        coverage_decision=coverage_decision,
    )
    loaded_hard_boundaries = hard_boundary_pack or load_default_hard_boundary_pack()
    result.hard_boundary_evaluation = evaluate_hard_boundaries_for_result(
        loaded_hard_boundaries,
        result,
    )
    result.hard_boundary_pack_hash = loaded_hard_boundaries.pack.pack_hash
    return result
