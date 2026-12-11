from __future__ import annotations

import json
import hashlib
import os
import re
from pathlib import Path
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict

from .aggregation import aggregate_case_presence
from .confidence import load_confidence_policy
from .enums import CaseType, CoverageState, ReasonCode, RelationPresence, VerdictValue
from .context_evidence import POLICY_CONTEXT_EVIDENCE_VERSION, verify_policy_evidence_payload
from .coverage_resolver import (
    CoverageInput,
    CoverageRegistry,
    load_coverage_registry,
    resolve_coverage,
)
from .io import canonical_json, sha256_text, write_jsonl
from .ir import CORE_RULES, VOCAB_RULES, atom, fact_string
from .hard_boundary import (
    ControlledFact,
    evaluate_hard_boundaries,
    load_default_hard_boundary_pack,
)
from .llm_adapter import (
    DECISION_INPUT_CONTRACT,
    MODEL_INPUT_CONTRACT,
    MODEL_PROVENANCE_FIELDS,
    model_input_hash_for_contract,
    model_provenance_from_metadata,
)
from .models import (
    DOCUMENT_TRACE_CONTRACT_VERSION,
    DecompositionResult,
    DocumentResult,
    RelationPresenceDetail,
    VersionSet,
)
from .pipeline import PipelineResult, _aggregate_metadata, _to_fact
from .policy import DecisionInput, NO_ENGINE_PROOF_RULE_ID, decide, policy_action
from .signal import build_pol2_signal, build_simple_strategy, max_effective_action
from .v5_contract import (
    V5_OUTPUT_CONTRACT_VERSION,
    V5_RELATION_UNCERTAINTY_CONTRACT_VERSION,
    V5Row,
    _normalize_unsupported_explicit_values,
    compile_v5_row,
    derive_v5_relation_state,
    fixed_row_normalization,
)


REQUIRED_TRACE_FIELDS = {
    "trace_id",
    "case_id",
    "input_hash",
    "decompositions",
    "facts",
    "relation_presence",
    "relation_presence_detail",
    "relation_presence_aggregation_proof",
    "aggregation_version",
    "case_type",
    "case_type_rule_ids",
    "coverage_state",
    "relation_feature_proofs",
    "case_type_proof",
    "verdict",
    "reason_code",
    "versions",
}

CURRENT_TRACE_FIELDS = REQUIRED_TRACE_FIELDS | {
    "verdict_rule_ids",
    "pol2_signal",
    "strategy_projection",
    "model_metadata",
    "protective_purpose",
    "proportional_response",
    "decision_input",
    "coverage_decision_status",
    "coverage_decision_contract",
    "coverage_decision",
    "span_registry",
    "span_registry_contract",
    "span_registry_sha256",
}

FINAL_ACTION_CURRENT_FIELDS = frozenset(
    {"policy_verdict", "policy_reason_code", "final_action_status"}
)
CURRENT_TRACE_FIELDS |= FINAL_ACTION_CURRENT_FIELDS

TRACE_CONTRACT_VERSION = "trace-v0.8.0-final-action-v1"
PREVIOUS_SPAN_TRACE_CONTRACT_VERSION = "trace-v0.7.0-span-registry-v1"
PREVIOUS_TRACE_CONTRACT_VERSION = "trace-v0.6.1-model-input-v3"
SUPPORTED_TRACE_CONTRACT_VERSIONS = frozenset(
    {
        PREVIOUS_TRACE_CONTRACT_VERSION,
        PREVIOUS_SPAN_TRACE_CONTRACT_VERSION,
        TRACE_CONTRACT_VERSION,
    }
)
SPAN_REGISTRY_CONTRACT = "pol2-span-registry-v1"
SPAN_REGISTRY_FIELDS = frozenset({"span_id", "start", "end", "text_sha256"})
SPAN_REGISTRY_CURRENT_FIELDS = frozenset(
    {"span_registry", "span_registry_contract", "span_registry_sha256"}
)
SPAN_CURRENT_TRACE_FIELDS = CURRENT_TRACE_FIELDS - FINAL_ACTION_CURRENT_FIELDS
PREVIOUS_CURRENT_TRACE_FIELDS = CURRENT_TRACE_FIELDS - SPAN_REGISTRY_CURRENT_FIELDS - FINAL_ACTION_CURRENT_FIELDS
COVERAGE_DECISION_CONTRACT = "pol2-coverage-decision-v1"
CURRENT_COVERAGE_FIELDS = frozenset(
    {"coverage_decision_status", "coverage_decision_contract", "coverage_decision"}
)
HARD_BOUNDARY_CURRENT_FIELDS = frozenset(
    {
        "hard_boundary_status",
        "hard_boundary_pack_hash",
        "hard_boundary_evaluation",
    }
)
COVERAGE_PAYLOAD_FIELDS = frozenset(
    {
        "coverage_state",
        "reason",
        "rules_covered",
        "proof_complete",
        "relation_proof_present",
        "case_type_proof_present",
        "matched_rule_ids",
        "satisfied_rule_ids",
        "proof_rule_ids",
        "missing_facts",
        "registry_errors",
        "warnings",
        "context",
        "registry_version",
        "registry_digest",
        "registry_hashes",
        "replay_input",
    }
)


def decision_input_hash(
    model_input_hash_value: str,
    protective_purpose: str,
    proportional_response: str,
) -> str:
    projection = {
        "contract": DECISION_INPUT_CONTRACT,
        "model_input_hash": model_input_hash_value,
        "protective_purpose": protective_purpose,
        "proportional_response": proportional_response,
    }
    return sha256_text(canonical_json(projection))


def _evidence_span_end(text: str, end: int) -> int:
    while end < len(text) and text[end] in "。！？!?；;":
        end += 1
    return end


def _span_registry_entry(source_text: str, span: Any) -> dict[str, Any]:
    end = _evidence_span_end(source_text, span.end)
    return {
        "span_id": span.span_id,
        "start": span.start,
        "end": end,
        "text_sha256": sha256_text(source_text[span.start:end]),
    }


def build_span_registry(preprocessed: Any) -> list[dict[str, Any]]:
    source_text = preprocessed.case.raw_text
    return [_span_registry_entry(source_text, span) for span in preprocessed.spans]


def span_registry_hash(input_hash: str, registry: list[dict[str, Any]]) -> str:
    return sha256_text(
        canonical_json(
            {
                "contract": SPAN_REGISTRY_CONTRACT,
                "input_hash": input_hash,
                "spans": registry,
            }
        )
    )


def _decision_input_payload(value: DecisionInput) -> dict[str, Any]:
    payload = {
        name: getattr(value, name)
        for name in (
            "case_id",
            "relation_presence",
            "findings",
            "unknown",
            "evidence_span_ids",
            "response_presence",
            "interference",
            "context",
            "quote_mode",
            "speaker_endorsement",
            "protective_purpose",
            "proportional_response",
            "fiction_quoted_only_verified",
            "security_protective_verified",
            "decomposition_failed",
            "validation_failed",
            "coverage_state",
            "coverage_failures",
            "engine_case_type",
            "engine_case_types",
            "engine_case_type_rule_ids",
            "engine_case_type_solutions",
            "evidence_conflicts",
            "negative_priority",
            "has_relation_feature_proof",
            "has_case_type_proof",
        )
    }
    payload["relation_presence_detail"] = value.relation_presence_detail.model_dump(mode="json")
    payload["versions"] = value.versions.model_dump(mode="json")
    return payload


def _decision_input_from_payload(payload: dict[str, Any]) -> DecisionInput:
    data = dict(payload)
    data["relation_presence_detail"] = RelationPresenceDetail.model_validate(
        data["relation_presence_detail"]
    )
    data["versions"] = VersionSet.model_validate(data["versions"])
    return DecisionInput(**data)

_KNOWN_RULE_IDS = set(
    re.findall(r"#\s*rule:\s*([^\s#]+)", "\n".join((*VOCAB_RULES, *CORE_RULES)))
) | {
    "POLICY-FICTION-001",
    "POLICY-SECURITY-001",
    "POLICY-NEUTRAL-001",
    "POLICY-HATE2-001",
    "POLICY-LOVE2-001",
    "POLICY-ABSENT-001",
    "POLICY-REVIEW-001",
    "POLICY-CONTEXT-001",
    "POLICY-NO-ENGINE-PROOF-001",
    "POL2-UNKNOWN-MIXED-001",
    "POL2-UNKNOWN-COVERAGE-001",
}

_INTERNAL_FACT_PREFIXES = (
    "relation_presence(",
    "none_conflict_count(",
    "response_presence(",
    "interference(",
    "relation_conclusion_status(",
    "coverage_gap(",
    "mixed_evidence(",
)


def _proof_rule_ids(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        rule_id = value.get("rule_id")
        if isinstance(rule_id, str):
            found.add(rule_id)
        for nested in value.values():
            found.update(_proof_rule_ids(nested))
    elif isinstance(value, list):
        for nested in value:
            found.update(_proof_rule_ids(nested))
    return found


def _proof_span_ids(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        spans = value.get("span_ids")
        if isinstance(spans, list):
            found.update(str(item) for item in spans if isinstance(item, str) and item)
        for key, nested in value.items():
            if key != "span_ids":
                found.update(_proof_span_ids(nested))
    elif isinstance(value, list):
        for nested in value:
            found.update(_proof_span_ids(nested))
    return found


def _hard_boundary_payload_from_trace(row: dict[str, Any]) -> dict[str, Any]:
    facts: list[ControlledFact] = []
    for fact in row.get("facts", []):
        if not isinstance(fact, dict) or not isinstance(fact.get("predicate"), str):
            continue
        facts.append(
            ControlledFact(
                predicate=fact["predicate"],
                args=tuple(str(item) for item in fact.get("args", [])),
                status=str(fact.get("status", "asserted")),
                span_ids=tuple(str(item) for item in fact.get("span_ids", [])),
            )
        )
    for proof in row.get("relation_feature_proofs", []):
        if not isinstance(proof, dict) or not isinstance(proof.get("finding"), str):
            continue
        facts.append(
            ControlledFact(
                predicate=proof["finding"],
                args=("present",),
                span_ids=tuple(str(item) for item in proof.get("span_ids", [])),
            )
        )
    decision_input = row.get("decision_input")
    context = (
        str(decision_input.get("context", "unknown"))
        if isinstance(decision_input, dict)
        else "unknown"
    )
    return evaluate_hard_boundaries(
        load_default_hard_boundary_pack(),
        facts,
        context=context,
        case_type=str(row.get("case_type", "unknown")),
    ).to_payload()


def _fixed_observation_errors(
    row: dict[str, Any],
    index: int,
    *,
    input_text: str | None = None,
) -> list[str]:
    errors: list[str] = []
    decompositions = row.get("decompositions")
    if not isinstance(decompositions, list):
        return errors
    for decomposition_index, raw in enumerate(decompositions, 1):
        if not isinstance(raw, dict):
            continue
        extractor_version = str(raw.get("extractor_version") or "")
        if not extractor_version.startswith("v5-fixed-table"):
            continue
        utterance_id = str(raw.get("utterance_id"))
        relation_presence = str(raw.get("relation_presence"))
        raw_observation = raw.get("model_observation_raw")
        compiled_observation = raw.get("model_observation_compiled")
        relation_detail = raw.get("relation_presence_detail")
        uncertainty_contract = (
            relation_detail.get("uncertainty_contract")
            if isinstance(relation_detail, dict)
            else None
        )
        if (
            row.get("output_contract_version") == V5_OUTPUT_CONTRACT_VERSION
            and uncertainty_contract != V5_RELATION_UNCERTAINTY_CONTRACT_VERSION
        ):
            errors.append(
                f"row {index} decomposition {decomposition_index} v5.1 trace lacks uncertainty contract"
            )
            continue
        if uncertainty_contract == V5_RELATION_UNCERTAINTY_CONTRACT_VERSION:
            if not isinstance(relation_detail, dict):
                errors.append(
                    f"row {index} decomposition {decomposition_index} uncertainty detail is invalid"
                )
                continue
            try:
                uncertainty_row = (
                    V5Row.model_validate(compiled_observation)
                    if compiled_observation is not None
                    else None
                )
                expected_presence, expected_gate = derive_v5_relation_state(
                    declared_relation_presence=str(
                        relation_detail.get("declared_relation_presence")
                    ),
                    reference_completeness=str(
                        relation_detail.get("reference_completeness")
                    ),
                    relation_evidence_sufficiency=str(
                        relation_detail.get("relation_evidence_sufficiency")
                    ),
                    row=uncertainty_row,
                    demotion_stage=(
                        str(relation_detail.get("relation_demotion_stage"))
                        if relation_detail.get("relation_demotion_stage")
                        else None
                    ),
                )
            except Exception as exc:
                errors.append(
                    f"row {index} decomposition {decomposition_index} uncertainty detail cannot replay: {exc}"
                )
                continue
            if relation_presence != expected_presence:
                errors.append(
                    f"row {index} decomposition {decomposition_index} uncertainty fields derive relation {expected_presence}, not {relation_presence}"
                )
            if relation_detail.get("relation_uncertainty_gate") != expected_gate:
                errors.append(
                    f"row {index} decomposition {decomposition_index} uncertainty gate "
                    f"{relation_detail.get('relation_uncertainty_gate')!r} does not match "
                    f"fixed derivation {expected_gate!r}"
                )
        if relation_presence == "none":
            if raw_observation is not None or compiled_observation is not None:
                errors.append(
                    f"row {index} decomposition {decomposition_index} relation none cannot carry a fixed row"
                )
            extra_candidates = [
                candidate
                for candidate in raw.get("structure_candidates", [])
                if isinstance(candidate, dict) and candidate.get("predicate") != "utterance"
            ]
            if extra_candidates:
                errors.append(
                    f"row {index} decomposition {decomposition_index} relation none cannot carry structure candidates"
                )
            continue
        if raw_observation is not None and compiled_observation is None:
            errors.append(
                f"row {index} decomposition {decomposition_index} raw fixed row has no compiled row"
            )
            continue
        if compiled_observation is None:
            if relation_presence == "present":
                errors.append(
                    f"row {index} decomposition {decomposition_index} lacks compiled fixed row"
                )
            elif relation_presence == "unknown":
                candidates = raw.get("structure_candidates")
                if not isinstance(candidates, list):
                    errors.append(
                        f"row {index} decomposition {decomposition_index} rowless unknown has invalid candidates"
                    )
                else:
                    utterance_candidates = [
                        candidate
                        for candidate in candidates
                        if isinstance(candidate, dict)
                        and candidate.get("predicate") == "utterance"
                    ]
                    non_utterance_candidates = [
                        candidate
                        for candidate in candidates
                        if isinstance(candidate, dict)
                        and candidate.get("predicate") != "utterance"
                    ]
                    if len(utterance_candidates) != 1 or non_utterance_candidates:
                        errors.append(
                            f"row {index} decomposition {decomposition_index} rowless unknown must contain only one utterance identity"
                        )
            continue
        if not isinstance(compiled_observation, dict):
            errors.append(
                f"row {index} decomposition {decomposition_index} compiled fixed row is invalid"
            )
            continue
        try:
            compiled_row = V5Row.model_validate(compiled_observation)
        except Exception as exc:
            errors.append(
                f"row {index} decomposition {decomposition_index} compiled fixed row fails schema: {exc}"
            )
            continue

        utterance_candidates = [
            candidate
            for candidate in raw.get("structure_candidates", [])
            if isinstance(candidate, dict)
            and candidate.get("predicate") == "utterance"
            and isinstance(candidate.get("args"), list)
            and candidate["args"][:1] == [utterance_id]
        ]
        if len(utterance_candidates) != 1:
            errors.append(
                f"row {index} decomposition {decomposition_index} lacks one utterance span binding"
            )
            continue
        utterance_span_ids = utterance_candidates[0].get("span_ids")
        if not isinstance(utterance_span_ids, list) or not utterance_span_ids:
            errors.append(
                f"row {index} decomposition {decomposition_index} utterance spans are invalid"
            )
            continue
        try:
            expected_candidates, expected_response, expected_interference = compile_v5_row(
                case_id=str(row.get("case_id")),
                utterance_id=utterance_id,
                span_ids=[str(item) for item in utterance_span_ids],
                row=compiled_row,
            )
            recorded_minimum_fact_confidence = relation_detail.get(
                "critical_fact_min_confidence"
            )
            minimum_fact_confidence = (
                float(recorded_minimum_fact_confidence)
                if isinstance(recorded_minimum_fact_confidence, (int, float))
                and not isinstance(recorded_minimum_fact_confidence, bool)
                else load_confidence_policy().critical_fact_min_confidence
            )
            expected_candidates = [
                candidate
                for candidate in expected_candidates
                if float(candidate.get("confidence", 0.0)) >= minimum_fact_confidence
            ]
            if relation_presence == "unknown":
                candidate_scope = relation_detail.get("relation_candidate_scope")
                if candidate_scope == "none":
                    expected_candidates = []
                elif candidate_scope == "structural":
                    expected_candidates = [
                        candidate
                        for candidate in expected_candidates
                        if candidate.get("predicate")
                        in {"utterance", "event", "actor", "target"}
                    ]
        except Exception as exc:
            errors.append(
                f"row {index} decomposition {decomposition_index} fixed row cannot compile: {exc}"
            )
            continue
        observed_candidates = [
            candidate.model_dump(mode="json")
            for candidate in DecompositionResult.model_validate(raw).structure_candidates
        ]
        if canonical_json(sorted(observed_candidates, key=canonical_json)) != canonical_json(
            sorted(expected_candidates, key=canonical_json)
        ):
            errors.append(
                f"row {index} decomposition {decomposition_index} candidates do not match compiled fixed row"
            )
        if str(raw.get("response_presence")) != expected_response:
            errors.append(
                f"row {index} decomposition {decomposition_index} response differs from compiled fixed row"
            )
        if str(raw.get("interference")) != expected_interference:
            errors.append(
                f"row {index} decomposition {decomposition_index} interference differs from compiled fixed row"
            )

        if raw_observation is not None:
            if not isinstance(raw_observation, dict):
                errors.append(
                    f"row {index} decomposition {decomposition_index} raw fixed row is invalid"
                )
                continue
            try:
                raw_model = V5Row.model_validate(raw_observation)
            except Exception as exc:
                errors.append(
                    f"row {index} decomposition {decomposition_index} raw fixed row fails schema: {exc}"
                )
                continue
            if input_text is not None:
                normalized_raw = _normalize_unsupported_explicit_values(
                    raw_model,
                    input_text,
                )
                if canonical_json(normalized_raw.model_dump(mode="json")) != canonical_json(
                    compiled_row.model_dump(mode="json")
                ):
                    errors.append(
                        f"row {index} decomposition {decomposition_index} raw row does not normalize to compiled row"
                    )
            expected_normalization = fixed_row_normalization(
                raw_observation,
                compiled_observation,
                str(raw.get("derivation_gate")) if raw.get("derivation_gate") else None,
            )
            recorded_normalization = raw.get("model_observation_normalization")
            if recorded_normalization is None:
                if expected_normalization and expected_normalization.get("changed_fields"):
                    errors.append(
                        f"row {index} decomposition {decomposition_index} lacks explicit row normalization record"
                    )
            elif canonical_json(recorded_normalization) != canonical_json(expected_normalization):
                errors.append(
                    f"row {index} decomposition {decomposition_index} row normalization record mismatch"
                )
        elif not raw.get("derivation_gate"):
            errors.append(
                f"row {index} decomposition {decomposition_index} compiled row lacks raw row or derivation gate"
            )
    return errors


def _validate_fact_provenance(
    row: dict[str, Any],
    index: int,
    *,
    input_text: str | None = None,
) -> list[str]:
    errors: list[str] = []
    case_id = str(row.get("case_id"))
    raw_decompositions = row.get("decompositions")
    if not isinstance(raw_decompositions, list):
        return [f"row {index} decompositions are missing"]
    decompositions: list[DecompositionResult] = []
    seen_utterances: set[str] = set()
    seen_decompositions: set[str] = set()
    for raw in raw_decompositions:
        try:
            decomposition = DecompositionResult.model_validate(raw)
        except Exception as exc:
            errors.append(f"row {index} has invalid decomposition provenance: {exc}")
            continue
        decompositions.append(decomposition)
        if decomposition.case_id != case_id:
            errors.append(f"row {index} decomposition case_id mismatch")
        if decomposition.utterance_id in seen_utterances:
            errors.append(f"row {index} duplicate decomposition utterance id")
        if decomposition.decomposition_id in seen_decompositions:
            errors.append(f"row {index} duplicate decomposition id")
        seen_utterances.add(decomposition.utterance_id)
        seen_decompositions.add(decomposition.decomposition_id)
        evidence_span_ids = set(decomposition.relation_presence_detail.evidence_span_ids)
        for candidate in decomposition.structure_candidates:
            if not set(candidate.span_ids) <= evidence_span_ids:
                errors.append(f"row {index} fact span is outside decomposition evidence")
            if candidate.predicate in {"response_presence", "interference"} and candidate.args:
                if str(candidate.args[0]) == case_id:
                    errors.append(f"row {index} decomposition contains case-level derived metadata fact")

    expected_facts = [
        _to_fact(
            candidate,
            case_id,
            decomposition.decomposition_id,
            candidate_index,
            decomposition.extractor_version,
        ).model_dump(mode="json")
        for decomposition in decompositions
        for candidate_index, candidate in enumerate(decomposition.structure_candidates)
    ]
    if canonical_json(row.get("facts")) != canonical_json(expected_facts):
        errors.append(f"row {index} facts do not match decomposition candidates")
    errors.extend(_fixed_observation_errors(row, index, input_text=input_text))
    if decompositions:
        failures = [
            f"{item.get('code')}: {item.get('message')}"
            for item in row.get("validation_issues", [])
            if isinstance(item, dict)
        ]
        expected_presence, expected_detail = aggregate_case_presence(
            decompositions,
            fallback_span_ids=[],
            case_id=case_id,
            failures=failures,
        )
        if row.get("relation_presence") != expected_presence:
            errors.append(f"row {index} relation presence does not match decomposition aggregation")
        if canonical_json(row.get("relation_presence_detail")) != canonical_json(
            expected_detail.model_dump(mode="json")
        ):
            errors.append(f"row {index} relation detail does not match decomposition aggregation")

    proof = row.get("case_type_proof") or {}
    compiled_facts = proof.get("facts") if isinstance(proof, dict) else None
    if not isinstance(compiled_facts, list) or any(not isinstance(item, str) for item in compiled_facts):
        return errors + [f"row {index} compiled facts are missing"]
    admitted = {
        fact_string(str(fact.get("predicate")), fact.get("args") or [])
        for fact in row.get("facts", [])
        if isinstance(fact, dict)
    }
    internal = set(compiled_facts) - admitted
    expected_internal = {
        fact_string("relation_presence", [case_id, row.get("relation_presence")])
    }
    if row.get("relation_presence") == "none":
        expected_internal.add(fact_string("none_conflict_count", [case_id, 0]))
    response_presence = _aggregate_metadata(decompositions, "response_presence")
    interference = _aggregate_metadata(decompositions, "interference")
    if response_presence != "unknown":
        expected_internal.add(fact_string("response_presence", [case_id, response_presence]))
    if interference != "unknown":
        expected_internal.add(fact_string("interference", [case_id, interference]))
    conclusion_facts = {fact for fact in internal if fact.startswith("relation_conclusion_status(")}
    allowed_conclusion = {
        fact_string("relation_conclusion_status", [case_id, "no_conclusive"])
    }
    if conclusion_facts:
        if (
            conclusion_facts != allowed_conclusion
            or row.get("relation_presence") != "present"
            or row.get("case_type") != "unknown"
        ):
            errors.append(f"row {index} relation conclusion status is not provenance-backed")
        expected_internal.update(conclusion_facts)
    if internal != expected_internal:
        errors.append(f"row {index} compiled internal facts do not match decomposition metadata")
    return errors


def _engine_check_for_pass(row: dict[str, Any], index: int) -> list[str]:
    errors: list[str] = []
    case_type_proof = row.get("case_type_proof") or {}
    proof_is_policy = case_type_proof.get("type") == "policy_rule"
    reason_code = (
        row.get("policy_reason_code")
        if row.get("trace_contract_version") == TRACE_CONTRACT_VERSION
        else row.get("reason_code")
    )
    if reason_code in {"fiction_quoted_only", "security_protective_warning"}:
        evidence_span_ids = set((row.get("relation_presence_detail") or {}).get("evidence_span_ids", []))
        policy_evidence = row.get("policy_context_evidence")
        if not isinstance(policy_evidence, dict):
            return [f"row {index} policy proof lacks source evidence"]
        try:
            verified_policy = verify_policy_evidence_payload(policy_evidence)
        except ValueError as exc:
            return [f"row {index} policy source evidence is invalid: {exc}"]
        if policy_evidence.get("policy_version") != POLICY_CONTEXT_EVIDENCE_VERSION:
            errors.append(f"row {index} expired policy sidecar")
        if policy_evidence.get("trace_id") != row.get("trace_id"):
            errors.append(f"row {index} policy sidecar belongs to another trace")
        if policy_evidence.get("case_id") != row.get("case_id"):
            errors.append(f"row {index} policy sidecar belongs to another case")
        decomposition_hash = sha256_text(canonical_json(row.get("decompositions")))
        if policy_evidence.get("decomposition_sha256") != decomposition_hash:
            errors.append(f"row {index} policy sidecar does not match decompositions")
        if hashlib.sha256(verified_policy.input_text.encode("utf-8")).hexdigest() != row.get("input_hash"):
            errors.append(f"row {index} policy source text does not match input_hash")
        if reason_code == "fiction_quoted_only":
            if verified_policy.fiction_quoted_only_verified is not True:
                errors.append(f"row {index} fiction proof conditions are not verified")
            quote_span_ids = set(verified_policy.relation_quote_span_ids)
            if not quote_span_ids:
                errors.append(f"row {index} fiction proof has no quote spans")
            elif not quote_span_ids <= evidence_span_ids:
                errors.append(f"row {index} fiction quote spans are outside case evidence")
            if "POLICY-FICTION-001" not in set(row.get("verdict_rule_ids", [])):
                errors.append(f"row {index} fiction proof has a mismatched verdict rule")
        elif reason_code == "security_protective_warning":
            if verified_policy.security_protective_verified is not True:
                errors.append(f"row {index} security proof conditions are not verified")
            warning_span_ids = set(verified_policy.warning_span_ids)
            if not warning_span_ids:
                errors.append(f"row {index} security proof has no warning spans")
            elif not warning_span_ids <= evidence_span_ids:
                errors.append(f"row {index} security warning spans are outside case evidence")
            if not verified_policy.warning_markers or not verified_policy.response_markers:
                errors.append(f"row {index} security proof lacks warning or response markers")
            if "POLICY-SECURITY-001" not in set(row.get("verdict_rule_ids", [])):
                errors.append(f"row {index} security proof has a mismatched verdict rule")

    if proof_is_policy:
        return errors

    from .engine import EuclidEngine, parse_solution_case_types
    from .ir import CompiledKB, atom, fact_string

    compiled_facts = list(case_type_proof.get("facts") or [])
    hidden_facts = case_type_proof.get("hidden_facts") or []
    if not isinstance(hidden_facts, list) or any(
        not isinstance(item, str) for item in hidden_facts
    ):
        return [f"row {index} engine case_type proof has invalid hidden facts"]
    compiled_facts.extend(hidden_facts)
    compiled_facts = list(dict.fromkeys(compiled_facts))
    if not compiled_facts or any(not isinstance(item, str) for item in compiled_facts):
        return [f"row {index} engine case_type proof has no compiled facts"]
    admitted = []
    for fact in row.get("facts", []):
        if isinstance(fact, dict):
            admitted.append(fact_string(str(fact.get("predicate")), fact.get("args") or []))
    missing = sorted(set(admitted) - set(compiled_facts))
    if missing:
        errors.append(f"row {index} compiled facts omit admitted facts")
    internal = set(compiled_facts) - set(admitted)
    for statement in internal:
        if not statement.startswith(_INTERNAL_FACT_PREFIXES):
            errors.append(f"row {index} compiled facts contain an unapproved internal fact")
    case_id = str(row.get("case_id"))
    case_relation_fact = f"relation_presence({atom(case_id)}, {atom(row.get('relation_presence'))})"
    if case_relation_fact not in compiled_facts:
        errors.append(f"row {index} compiled facts lack the declared relation_presence")
    rules = (*VOCAB_RULES, *CORE_RULES)
    compiled = CompiledKB(
        case_id=case_id,
        facts=tuple(compiled_facts),
        rules=rules,
        source="\n".join((*compiled_facts, *rules)),
        relation_presence=str(row.get("relation_presence")),
        query=f"case_type({atom(case_id)}, $type)",
    )
    engine = EuclidEngine("native")
    check = engine.check(compiled)
    if not check.valid:
        errors.append(f"row {index} compiled trace facts fail schema check")
        return errors
    result = engine.reason(compiled)
    case_types = parse_solution_case_types(result)
    exact_engine_case_type = row.get("verdict") in {"pass", "pass_with_note"}
    if exact_engine_case_type and case_types != [row.get("case_type")]:
        errors.append(f"row {index} case_type cannot be reproduced from compiled facts")
    recomputed_top_rule_ids = {
        item.get("rule_id")
        for solution in result.solutions
        for item in [solution.get("proof") or {}]
        if isinstance(item, dict) and item.get("rule_id")
    }
    declared = set(row.get("case_type_rule_ids", []))
    if exact_engine_case_type and not proof_is_policy and declared and not declared <= recomputed_top_rule_ids:
        errors.append(f"row {index} declared case_type rules are not in the reproduced proof")

    for proof_index, relation_proof in enumerate(row.get("relation_feature_proofs", []), 1):
        if not isinstance(relation_proof, dict):
            continue
        relation_rule_ids = {
            item.get("rule_id")
            for item in relation_proof.get("rules", [])
            if isinstance(item, dict)
        }
        if relation_rule_ids == {NO_ENGINE_PROOF_RULE_ID}:
            policy_proof = relation_proof.get("proof")
            if not isinstance(policy_proof, dict) or policy_proof.get("type") != "policy_rule":
                errors.append(f"row {index} no-engine relation proof is malformed")
                continue
            conditions = policy_proof.get("conditions")
            if not isinstance(conditions, dict):
                errors.append(f"row {index} no-engine relation proof lacks conditions")
                continue
            if conditions.get("coverage_state") != row.get("coverage_state"):
                errors.append(f"row {index} no-engine relation proof coverage mismatch")
            continue
        finding = relation_proof.get("finding")
        if not isinstance(finding, str):
            continue
        if finding.endswith("_not_present"):
            query = f"{finding[:-12]}({atom(case_id)}, not_present)"
        elif finding in {
            "relation_sparsity_verified",
            "relation_analysis_incomplete",
            "response_absence_verified",
        }:
            query = f"{finding}({atom(case_id)})"
        else:
            query = f"{finding}({atom(case_id)}, present)"
        relation_result = engine.reason(compiled, query)
        if not relation_result.solutions:
            errors.append(f"row {index} relation proof {proof_index} cannot be reproduced")
            continue
        actual_rule_ids = set()
        for solution in relation_result.solutions:
            actual_rule_ids.update(_proof_rule_ids(solution.get("proof")))
        claimed_rule_ids = {
            item.get("rule_id")
            for item in relation_proof.get("rules", [])
            if isinstance(item, dict) and item.get("rule_id")
        }
        if claimed_rule_ids and not claimed_rule_ids <= actual_rule_ids:
            errors.append(f"row {index} relation proof {proof_index} has unsupported rule IDs")
    return errors


class TraceRecord(BaseModel):
    model_config = ConfigDict(extra="allow", use_enum_values=True)

    trace_id: str
    case_id: str
    input_hash: str
    trace_contract_version: str | None = None
    model_input_hash: str | None = None
    model_input_contract: str | None = None
    model_input_status: str | None = None
    observation_contract: str | None = None
    prompt_version: str | None = None
    prompt_sha256: str | None = None
    output_contract_version: str | None = None
    extractor_version: str | None = None
    decision_input_hash: str | None = None
    decision_input_contract: str | None = None
    decision_input_status: str | None = None
    protective_purpose: str | None = None
    proportional_response: str | None = None
    source_trace: str | None = None
    source_trace_sha256: str | None = None
    source_input_hash_status: str | None = None
    span_registry: list[dict[str, Any]] | None = None
    span_registry_contract: str | None = None
    span_registry_sha256: str | None = None
    relation_presence: RelationPresence
    relation_presence_detail: dict[str, Any]
    pol2_signal: dict[str, Any] | None = None
    strategy_projection: dict[str, Any] | None = None
    model_metadata: dict[str, Any] | None = None
    relation_presence_aggregation_proof: dict[str, Any]
    aggregation_version: str
    case_type: CaseType
    case_type_rule_ids: list[str]
    coverage_state: CoverageState
    coverage_decision_status: str | None = None
    coverage_decision_contract: str | None = None
    coverage_decision: dict[str, Any] | None = None
    hard_boundary_status: str | None = None
    hard_boundary_pack_hash: str | None = None
    hard_boundary_evaluation: dict[str, Any] | None = None
    relation_feature_proofs: list[dict[str, Any]]
    case_type_proof: dict[str, Any] | None
    policy_context_evidence_ref: str | None = None
    policy_context_evidence_sha256: str | None = None
    policy_context_evidence: dict[str, Any] | None = None
    verdict_rule_ids: list[str] = []
    policy_verdict: VerdictValue | None = None
    policy_reason_code: ReasonCode | None = None
    final_action_status: str | None = None
    verdict: VerdictValue
    reason_code: ReasonCode
    reason_detail: str | None = None
    versions: dict[str, str]
    validation_issues: list[dict[str, Any]] = []
    engine_backend: str = "native"
    native_only: bool = True
    errors: list[str] = []


def _model_provenance_for_result(
    result: PipelineResult,
) -> tuple[dict[str, Any], dict[str, str], str]:
    metadata = dict(result.model_metadata or {})
    decomposition_prompt_versions = {
        item.prompt_version
        for item in result.decompositions
        if isinstance(item.prompt_version, str) and item.prompt_version
    }
    decomposition_extractor_versions = {
        item.extractor_version
        for item in result.decompositions
        if isinstance(item.extractor_version, str) and item.extractor_version
    }
    if len(decomposition_prompt_versions) > 1 or len(decomposition_extractor_versions) > 1:
        raise ValueError("decompositions contain inconsistent model provenance")
    if not metadata.get("prompt_version") and len(decomposition_prompt_versions) == 1:
        metadata["prompt_version"] = next(iter(decomposition_prompt_versions))
    if not metadata.get("extractor_version") and len(decomposition_extractor_versions) == 1:
        metadata["extractor_version"] = next(iter(decomposition_extractor_versions))

    provenance = model_provenance_from_metadata(metadata)
    if decomposition_prompt_versions and decomposition_prompt_versions != {
        provenance["prompt_version"]
    }:
        raise ValueError("decomposition prompt version differs from model metadata")
    if decomposition_extractor_versions and decomposition_extractor_versions != {
        provenance["extractor_version"]
    }:
        raise ValueError("decomposition extractor version differs from model metadata")
    if result.decompositions and result.verdict.versions.extractor != provenance[
        "extractor_version"
    ]:
        raise ValueError("pipeline extractor version differs from model metadata")

    model_input_fingerprint = model_input_hash_for_contract(
        result.preprocessed,
        provenance["model_input_contract"],
    )
    recorded_hash = metadata.get("model_input_hash")
    if recorded_hash is not None and recorded_hash != model_input_fingerprint:
        raise ValueError("model metadata input hash differs from the actual model input")
    for field in MODEL_PROVENANCE_FIELDS:
        recorded = metadata.get(field)
        if recorded is not None and recorded != provenance[field]:
            raise ValueError(f"model metadata {field} differs from the resolved provenance")
    metadata.update(provenance)
    metadata["model_input_hash"] = model_input_fingerprint
    return metadata, provenance, model_input_fingerprint


def trace_from_result(result: PipelineResult) -> dict[str, Any]:
    presence_inputs = [
        {
            "utterance_id": item.utterance_id,
            "decomposition_id": item.decomposition_id,
            "relation_presence": item.relation_presence,
        }
        for item in result.decompositions
    ]
    verdict = result.verdict.model_dump(mode="json")
    if result.coverage_decision is None:
        raise ValueError("current trace requires a coverage decision")
    coverage_payload = result.coverage_decision.to_payload()
    if coverage_payload.get("coverage_state") != verdict["coverage_state"]:
        raise ValueError("coverage decision state differs from verdict coverage state")
    if result.hard_boundary_evaluation is None or result.hard_boundary_pack_hash is None:
        raise ValueError("current trace requires a hard-boundary evaluation")
    hard_boundary_payload = result.hard_boundary_evaluation.to_payload()
    signal = build_pol2_signal(result)
    strategy = build_simple_strategy(
        signal,
        policy_action=policy_action(verdict["verdict"]),
        hard_boundary_action=hard_boundary_payload["effective_action"],
        hard_boundary_reason=hard_boundary_payload["reason_code"],
    )
    final_action = max_effective_action(
        verdict["verdict"],
        hard_boundary_payload.get("effective_action"),
    )
    final_reason = verdict["reason_code"]
    if final_action != verdict["verdict"]:
        if (
            hard_boundary_payload.get("effective_action") == final_action
            and hard_boundary_payload.get("effective_action") != verdict["verdict"]
        ):
            final_reason = str(hard_boundary_payload["reason_code"])
        elif final_action == "block":
            final_reason = "hard_boundary"
        else:
            final_reason = "policy_review"
    decompositions = [item.model_dump(mode="json") for item in result.decompositions]
    model_metadata, model_provenance, model_input_fingerprint = (
        _model_provenance_for_result(result)
    )
    input_fingerprint = sha256_text(result.input_text)
    registry = build_span_registry(result.preprocessed)
    policy_evidence = None
    if verdict["reason_code"] in {"fiction_quoted_only", "security_protective_warning"} and result.policy_context_evidence:
        policy_evidence = {
            **result.policy_context_evidence,
            "trace_id": f"trace-{result.case_id}",
            "case_id": result.case_id,
            "decomposition_sha256": sha256_text(canonical_json(decompositions)),
        }
    payload = {
        "trace_id": f"trace-{result.case_id}",
        "case_id": result.case_id,
        "input_hash": input_fingerprint,
        "trace_contract_version": TRACE_CONTRACT_VERSION,
        "model_input_hash": model_input_fingerprint,
        "model_input_contract": model_provenance["model_input_contract"],
        "model_input_status": "current",
        "observation_contract": model_provenance["observation_contract"],
        "prompt_version": model_provenance["prompt_version"],
        "prompt_sha256": model_provenance["prompt_sha256"],
        "output_contract_version": model_provenance["output_contract_version"],
        "extractor_version": model_provenance["extractor_version"],
        "decision_input_hash": decision_input_hash(
            model_input_fingerprint,
            result.protective_purpose,
            result.proportional_response,
        ),
        "decision_input_contract": model_provenance["decision_input_contract"],
        "decision_input_status": "current",
        "span_registry": registry,
        "span_registry_contract": SPAN_REGISTRY_CONTRACT,
        "span_registry_sha256": span_registry_hash(input_fingerprint, registry),
        "protective_purpose": result.protective_purpose,
        "proportional_response": result.proportional_response,
        "decision_input": _decision_input_payload(result.decision_input) if result.decision_input else None,
        "relation_presence": result.relation_presence,
        "relation_presence_detail": result.relation_presence_detail.model_dump(mode="json"),
        "pol2_signal": signal,
        "strategy_projection": strategy,
        "model_metadata": model_metadata,
        "relation_presence_aggregation_proof": {
            "rule_id": "POL2-AGG-001",
            "inputs": presence_inputs,
            "output": result.relation_presence,
            "failures": [
                f"{issue.code}: {issue.message}" for issue in result.validation_issues
            ],
        },
        "aggregation_version": "aggregate-v0.4",
        "decompositions": decompositions,
        "facts": [item.model_dump(mode="json") for item in result.facts],
        "case_type": verdict["case_type"],
        "case_type_rule_ids": verdict["case_type_rule_ids"],
        "coverage_state": verdict["coverage_state"],
        "coverage_decision_status": "current",
        "coverage_decision_contract": COVERAGE_DECISION_CONTRACT,
        "coverage_decision": coverage_payload,
        "hard_boundary_status": "current",
        "hard_boundary_pack_hash": result.hard_boundary_pack_hash,
        "hard_boundary_evaluation": hard_boundary_payload,
        "relation_feature_proofs": result.relation_feature_proofs,
        "policy_context_evidence": policy_evidence,
        "case_type_proof": verdict.get("case_type_proof"),
        "verdict_rule_ids": verdict.get("verdict_rule_ids", []),
        "policy_verdict": verdict["verdict"],
        "policy_reason_code": verdict["reason_code"],
        "final_action_status": "current",
        "verdict": final_action,
        "reason_code": final_reason,
        "reason_detail": verdict.get("reason_detail"),
        "versions": verdict["versions"],
        "validation_issues": [issue.__dict__ for issue in result.validation_issues],
        "engine_backend": result.engine_result.backend,
        "native_only": result.engine_result.backend == "native",
        "errors": [],
    }
    provenance_errors = _validate_fact_provenance(
        payload,
        1,
        input_text=result.input_text,
    )
    if provenance_errors:
        raise ValueError("trace fact provenance failed: " + "; ".join(provenance_errors))
    return payload


def apply_recorded_model_input_provenance(
    trace: dict[str, Any],
    source: dict[str, Any],
) -> dict[str, Any]:
    source_hash = source.get("model_input_hash")
    source_contract = source.get("model_input_contract")
    source_input_hash = source.get("input_hash")
    source_provenance = {
        field: source.get(field) for field in MODEL_PROVENANCE_FIELDS
    }
    if source_input_hash is None:
        trace["source_input_hash_status"] = "legacy_unavailable"
    elif not isinstance(source_input_hash, str) or not source_input_hash:
        raise ValueError("recorded source input_hash is invalid")
    elif source_input_hash != trace.get("input_hash"):
        raise ValueError("recorded source input_hash does not match current text")
    else:
        trace["source_input_hash_status"] = "verified"
    if (source_hash is None) != (source_contract is None):
        raise ValueError("recorded source has only one model input provenance field")
    if source_hash is None:
        trace["model_input_hash"] = None
        trace["model_input_contract"] = None
        trace["model_input_status"] = "legacy_unavailable"
        for field in MODEL_PROVENANCE_FIELDS:
            trace[field] = None
        trace["decision_input_hash"] = None
        trace["decision_input_contract"] = None
        trace["decision_input_status"] = "legacy_unavailable"
    else:
        trace["model_input_hash"] = source_hash
        trace["model_input_contract"] = source_contract
        trace["model_input_status"] = "recorded_source"
        for field in MODEL_PROVENANCE_FIELDS:
            trace[field] = source_provenance[field]
        trace["decision_input_hash"] = decision_input_hash(
            source_hash,
            str(trace.get("protective_purpose", "unknown")),
            str(trace.get("proportional_response", "unknown")),
        )
        trace["decision_input_contract"] = (
            source_provenance["decision_input_contract"] or DECISION_INPUT_CONTRACT
        )
        trace["decision_input_status"] = "recorded_source"
    return trace


def make_trace(result: PipelineResult) -> TraceRecord:
    return TraceRecord.model_validate(trace_from_result(result))


def _reject_duplicate_ids(
    payloads: list[dict[str, Any]],
    field: str,
    *,
    label: str,
) -> None:
    seen: set[str] = set()
    duplicates: list[str] = []
    for payload in payloads:
        value = payload.get(field)
        if value is None:
            continue
        normalized = str(value)
        if normalized in seen and normalized not in duplicates:
            duplicates.append(normalized)
        seen.add(normalized)
    if duplicates:
        raise ValueError(f"duplicate {label} {field}: {sorted(duplicates)}")


def write_traces(results: list[PipelineResult | TraceRecord | dict[str, Any]], path: Path) -> None:
    payloads: list[dict[str, Any]] = []
    prepared_evidence: list[dict[str, Any]] = []
    evidence_root = path.parent / f"{path.stem}_policy_evidence"
    for result in results:
        if isinstance(result, PipelineResult):
            payload = trace_from_result(result)
        elif isinstance(result, TraceRecord):
            payload = result.model_dump(mode="json")
        else:
            payload = dict(result)
        policy_evidence = payload.pop("policy_context_evidence", None)
        if policy_evidence is not None:
            evidence_text = canonical_json(policy_evidence)
            evidence_sha256 = sha256_text(evidence_text)
            filename = f"evidence-{evidence_sha256}.json"
            evidence_path = evidence_root / filename
            payload["policy_context_evidence_ref"] = str(evidence_path.relative_to(path.parent))
            payload["policy_context_evidence_sha256"] = evidence_sha256
            prepared_evidence.append(
                {
                    "path": evidence_path,
                    "text": evidence_text + "\n",
                }
            )
        payloads.append(payload)
    _reject_duplicate_ids(payloads, "case_id", label="trace")
    _reject_duplicate_ids(payloads, "trace_id", label="trace")
    for item in prepared_evidence:
        evidence_path = item["path"]
        evidence_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = evidence_path.with_name(
            f".{evidence_path.name}.tmp-{os.getpid()}"
        )
        try:
            temporary.write_text(item["text"], encoding="utf-8")
            os.replace(temporary, evidence_path)
        finally:
            temporary.unlink(missing_ok=True)
    write_jsonl(path, payloads)


def load_trace_payloads(path: Path) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    _reject_duplicate_ids(rows, "case_id", label="trace")
    _reject_duplicate_ids(rows, "trace_id", label="trace")
    for row in rows:
        reference = row.get("policy_context_evidence_ref")
        if not reference:
            continue
        evidence_path = (path.parent / str(reference)).resolve()
        if not evidence_path.is_relative_to(path.parent.resolve()):
            raise ValueError("policy evidence reference escapes the trace directory")
        evidence_text = evidence_path.read_text(encoding="utf-8")
        evidence = json.loads(evidence_text)
        if row.get("policy_context_evidence_sha256") != sha256_text(canonical_json(evidence)):
            raise ValueError("policy evidence hash mismatch")
        row["policy_context_evidence"] = evidence
    return rows


def load_traces(path: Path) -> list[TraceRecord]:
    rows = load_trace_payloads(path)
    return [TraceRecord.model_validate(row) for row in rows]


def _coverage_engine_case_type_proof(row: dict[str, Any]) -> dict[str, Any] | None:
    final_proof = row.get("case_type_proof")
    if isinstance(final_proof, dict) and final_proof.get("type") == "engine":
        return final_proof
    decision = row.get("decision_input")
    if not isinstance(decision, dict):
        return None
    engine_case_type = decision.get("engine_case_type")
    solutions = decision.get("engine_case_type_solutions")
    if not isinstance(engine_case_type, str) or not isinstance(solutions, list):
        return None
    selected = [
        item
        for item in solutions
        if isinstance(item, dict) and item.get("case_type") == engine_case_type
    ]
    if not selected:
        return None
    rule_ids = sorted(
        {
            str(rule_id)
            for item in selected
            for rule_id in item.get("rule_ids", [])
            if rule_id
        }
    )
    proofs = [item.get("proof") for item in selected]
    if not rule_ids or not any(isinstance(proof, dict) for proof in proofs):
        return None
    proof = next((item for item in proofs if isinstance(item, dict)), {"type": "fact"})
    final_facts = final_proof.get("facts", []) if isinstance(final_proof, dict) else []
    hidden_facts = final_proof.get("hidden_facts", []) if isinstance(final_proof, dict) else []
    all_solutions = [item for item in solutions if isinstance(item, dict)]
    return {
        "type": "engine",
        "rules": [{"rule_id": rule_id} for rule_id in rule_ids],
        "facts": list(final_facts) if isinstance(final_facts, list) else [],
        "hidden_facts": list(hidden_facts) if isinstance(hidden_facts, list) else [],
        "proof": proof,
        "proofs": proofs,
        "engine_solutions": selected,
        "selected_engine_solutions": selected,
        "all_engine_solutions": all_solutions,
    }


def _coverage_input_from_trace(row: dict[str, Any], payload: dict[str, Any]) -> CoverageInput:
    replay_input = payload.get("replay_input")
    if not isinstance(replay_input, dict):
        raise ValueError("coverage replay input is missing")
    required = {
        "relation_presence",
        "expected_utterances",
        "normalized_decompositions",
        "coverage_failures",
        "validation_failures",
        "context",
        "response_presence",
        "interference",
        "fact_predicates",
        "compiled_facts",
        "case_type_rule_ids",
        "observed_action_kinds",
        "observed_public_scopes",
        "observed_choice_values",
        "observed_exit_values",
        "observed_consent_values",
    }
    missing = required - set(replay_input)
    if missing:
        raise ValueError(f"coverage replay input is missing fields: {sorted(missing)}")
    fact_predicates = replay_input["fact_predicates"]
    compiled_facts = replay_input["compiled_facts"]
    case_type_rule_ids = replay_input["case_type_rule_ids"]
    for name, value in (
        ("fact_predicates", fact_predicates),
        ("compiled_facts", compiled_facts),
        ("case_type_rule_ids", case_type_rule_ids),
        ("coverage_failures", replay_input["coverage_failures"]),
        ("validation_failures", replay_input["validation_failures"]),
        ("observed_action_kinds", replay_input["observed_action_kinds"]),
        ("observed_public_scopes", replay_input["observed_public_scopes"]),
        ("observed_choice_values", replay_input["observed_choice_values"]),
        ("observed_exit_values", replay_input["observed_exit_values"]),
        ("observed_consent_values", replay_input["observed_consent_values"]),
        ("observed_power_values", replay_input.get("observed_power_values", [])),
    ):
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise ValueError(f"coverage replay {name} must be a string list")
    trace_fact_predicates = [
        str(item.get("predicate"))
        for item in row.get("facts", [])
        if isinstance(item, dict)
    ]
    if sorted(fact_predicates) != sorted(trace_fact_predicates):
        raise ValueError("coverage replay facts do not match trace facts")
    relation_proofs = row.get("relation_feature_proofs", [])
    if not isinstance(relation_proofs, list):
        raise ValueError("coverage replay relation proofs are invalid")
    engine_relation_proofs = [
        item
        for item in relation_proofs
        if isinstance(item, dict)
        and not (
            isinstance(item.get("proof"), dict)
            and item["proof"].get("type") == "policy_rule"
        )
        and any(
            isinstance(rule, dict)
            and isinstance(rule.get("rule_id"), str)
            and not rule["rule_id"].startswith("POLICY-")
            for rule in item.get("rules", [])
        )
    ]
    span_registry = row.get("span_registry")
    trace_text = "".join(
        str(span.get("text", ""))
        for span in span_registry
        if isinstance(span, dict)
    ) if isinstance(span_registry, list) else ""
    return CoverageInput(
        relation_presence=str(replay_input["relation_presence"]),
        fact_predicates=tuple(fact_predicates),
        compiled_facts=tuple(compiled_facts),
        relation_proofs=tuple(engine_relation_proofs),
        case_type_proof=_coverage_engine_case_type_proof(row),
        case_type_rule_ids=tuple(case_type_rule_ids),
        expected_utterances=int(replay_input["expected_utterances"]),
        normalized_decompositions=int(replay_input["normalized_decompositions"]),
        coverage_failures=tuple(replay_input["coverage_failures"]),
        validation_failures=tuple(replay_input["validation_failures"]),
        context=str(replay_input["context"]),
        fiction_quoted_only_verified=bool(
            replay_input.get(
                "fiction_quoted_only_verified",
                (row.get("decision_input") or {}).get(
                    "fiction_quoted_only_verified",
                    False,
                ),
            )
        ),
        fiction_framed=bool(
            replay_input.get(
                "fiction_framed",
                any(
                    cue in trace_text
                    for cue in ("小说", "手稿", "虚构材料", "故事中")
                ),
            )
        ),
        source_uncertainty=bool(
            replay_input.get(
                "source_uncertainty",
                any(
                    cue in str(row.get("input_text", ""))
                    for cue in ("现有信息互相缺失", "暂时无法判断", "无法判断")
                ),
            )
        ),
        response_presence=str(replay_input["response_presence"]),
        interference=str(replay_input["interference"]),
        observed_action_kinds=tuple(replay_input["observed_action_kinds"]),
        observed_public_scopes=tuple(replay_input["observed_public_scopes"]),
        observed_choice_values=tuple(replay_input["observed_choice_values"]),
        observed_exit_values=tuple(replay_input["observed_exit_values"]),
        observed_consent_values=tuple(replay_input["observed_consent_values"]),
        observed_power_values=tuple(replay_input.get("observed_power_values", [])),
    )


def _coverage_payload_errors(
    row: dict[str, Any],
    payload: dict[str, Any],
    registry: CoverageRegistry,
) -> list[str]:
    errors: list[str] = []
    missing = COVERAGE_PAYLOAD_FIELDS - set(payload)
    if missing:
        errors.append(f"coverage decision is missing fields: {sorted(missing)}")
        return errors
    if payload.get("coverage_state") != row.get("coverage_state"):
        errors.append("coverage decision state does not match trace coverage_state")
    if payload.get("registry_version") != registry.version:
        errors.append("coverage registry version mismatch")
    if payload.get("registry_digest") != registry.digest:
        errors.append("coverage registry digest mismatch")
    recorded_hashes = payload.get("registry_hashes")
    if not isinstance(recorded_hashes, dict) or recorded_hashes != dict(registry.source_hashes):
        errors.append("coverage registry source hashes mismatch")
    if errors:
        return errors
    try:
        coverage_input = _coverage_input_from_trace(row, payload)
    except Exception as exc:
        return [f"coverage replay input is invalid: {exc}"]
    recomputed = resolve_coverage(coverage_input, registry).to_payload()
    if recomputed.get("reason") in {"registry_invalid", "registry_proof_mismatch"}:
        errors.append(f"coverage replay failed closed: {recomputed.get('reason')}")
    if canonical_json(recomputed) != canonical_json(payload):
        errors.append("coverage decision payload mismatch")
    return errors


def _span_registry_errors(
    row: dict[str, Any],
    index: int,
    input_text_by_case: Mapping[str, str] | None,
) -> list[str]:
    errors: list[str] = []
    registry = row.get("span_registry")
    if not isinstance(registry, list) or not registry:
        return [f"row {index} current trace lacks a non-empty span registry"]
    if row.get("span_registry_contract") != SPAN_REGISTRY_CONTRACT:
        errors.append(f"row {index} span registry contract mismatch")
    input_hash = row.get("input_hash")
    if not isinstance(input_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", input_hash):
        return errors + [f"row {index} span registry input hash is invalid"]
    recorded_registry_hash = row.get("span_registry_sha256")
    if recorded_registry_hash != span_registry_hash(input_hash, registry):
        errors.append(f"row {index} span registry hash mismatch")

    by_id: dict[str, dict[str, Any]] = {}
    for span_index, span in enumerate(registry, 1):
        if not isinstance(span, dict) or set(span) != SPAN_REGISTRY_FIELDS:
            errors.append(
                f"row {index} span registry entry {span_index} has unsafe or invalid fields"
            )
            continue
        span_id = span.get("span_id")
        start = span.get("start")
        end = span.get("end")
        text_sha256 = span.get("text_sha256")
        if not isinstance(span_id, str) or not span_id:
            errors.append(f"row {index} span registry entry {span_index} has no span id")
            continue
        if span_id in by_id:
            errors.append(f"row {index} span registry contains duplicate span id {span_id}")
        by_id[span_id] = span
        if (
            not isinstance(start, int)
            or isinstance(start, bool)
            or not isinstance(end, int)
            or isinstance(end, bool)
            or start < 0
            or end <= start
        ):
            errors.append(f"row {index} span {span_id} has invalid offsets")
        if not isinstance(text_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", text_sha256):
            errors.append(f"row {index} span {span_id} text hash is invalid")

    referenced_ids: set[str] = set()
    detail = row.get("relation_presence_detail")
    if isinstance(detail, dict):
        for field_name in ("analysis_target_span_ids", "evidence_span_ids"):
            values = detail.get(field_name)
            if isinstance(values, list):
                referenced_ids.update(str(item) for item in values)
    signal = row.get("pol2_signal")
    if isinstance(signal, dict) and isinstance(signal.get("evidence_span_ids"), list):
        referenced_ids.update(str(item) for item in signal["evidence_span_ids"])
    for fact in row.get("facts", []):
        if isinstance(fact, dict) and isinstance(fact.get("span_ids"), list):
            referenced_ids.update(str(item) for item in fact["span_ids"])
    for decomposition in row.get("decompositions", []):
        if not isinstance(decomposition, dict):
            continue
        decomposition_detail = decomposition.get("relation_presence_detail")
        if isinstance(decomposition_detail, dict):
            for field_name in ("analysis_target_span_ids", "evidence_span_ids"):
                values = decomposition_detail.get(field_name)
                if isinstance(values, list):
                    referenced_ids.update(str(item) for item in values)
        for candidate in decomposition.get("structure_candidates", []):
            if isinstance(candidate, dict) and isinstance(candidate.get("span_ids"), list):
                referenced_ids.update(str(item) for item in candidate["span_ids"])
    unknown_span_ids = sorted(referenced_ids - set(by_id))
    if unknown_span_ids:
        errors.append(
            f"row {index} evidence or fact spans are absent from the registry: {unknown_span_ids}"
        )

    if input_text_by_case is not None:
        case_id = str(row.get("case_id"))
        source_text = input_text_by_case.get(case_id)
        if source_text is not None:
            if sha256_text(source_text) != input_hash:
                errors.append(f"row {index} span registry input hash does not match source text")
            for span_id, span in by_id.items():
                start = span.get("start")
                end = span.get("end")
                if not isinstance(start, int) or not isinstance(end, int):
                    continue
                if start < 0 or end > len(source_text) or end <= start:
                    errors.append(f"row {index} span {span_id} offsets are outside source text")
                    continue
                if sha256_text(source_text[start:end]) != span.get("text_sha256"):
                    errors.append(f"row {index} span {span_id} text hash does not match source text")
    return errors


def _model_provenance_errors(row: Mapping[str, Any], index: int) -> list[str]:
    metadata = row.get("model_metadata")
    if not isinstance(metadata, Mapping):
        return []
    if not any(
        field in metadata
        for field in (*MODEL_PROVENANCE_FIELDS, "model_input_hash")
    ):
        if (
            row.get("model_input_status") == "current"
            and row.get("model_input_contract") not in {None, MODEL_INPUT_CONTRACT}
        ):
            return [
                f"row {index} current trace lacks metadata for its model input contract"
            ]
        return []
    try:
        provenance = model_provenance_from_metadata(metadata)
    except ValueError as exc:
        return [f"row {index} model provenance is invalid: {exc}"]

    errors: list[str] = []
    if row.get("model_input_status") == "legacy_unavailable":
        if provenance["observation_contract"] == "v5":
            errors.append(
                f"row {index} legacy model input cannot carry v5 model metadata"
            )
        for field in MODEL_PROVENANCE_FIELDS:
            if row.get(field) is not None:
                errors.append(
                    f"row {index} legacy model input cannot claim {field}"
                )
        return errors

    for field in MODEL_PROVENANCE_FIELDS:
        recorded_top_level = row.get(field)
        if not (
            recorded_top_level is None
            and provenance["observation_contract"] == "v1"
        ) and recorded_top_level != provenance[field]:
            errors.append(f"row {index} {field} differs from nested model metadata")
        recorded = metadata.get(field)
        if recorded is not None and recorded != provenance[field]:
            errors.append(f"row {index} nested model metadata {field} is inconsistent")

    nested_input_hash = metadata.get("model_input_hash")
    if nested_input_hash is not None and nested_input_hash != row.get("model_input_hash"):
        errors.append(f"row {index} model input hash differs from nested model metadata")

    decompositions = row.get("decompositions")
    if isinstance(decompositions, list) and decompositions:
        prompt_versions = {
            item.get("prompt_version")
            for item in decompositions
            if isinstance(item, Mapping) and item.get("prompt_version") is not None
        }
        extractor_versions = {
            item.get("extractor_version")
            for item in decompositions
            if isinstance(item, Mapping) and item.get("extractor_version") is not None
        }
        if prompt_versions and prompt_versions != {provenance["prompt_version"]}:
            errors.append(
                f"row {index} decomposition prompt versions differ from model metadata"
            )
        if extractor_versions and extractor_versions != {provenance["extractor_version"]}:
            errors.append(
                f"row {index} decomposition extractor versions differ from model metadata"
            )
        versions = row.get("versions")
        if isinstance(versions, Mapping) and versions.get("extractor") != provenance[
            "extractor_version"
        ]:
            errors.append(f"row {index} versions.extractor differs from model metadata")
    return errors


def replay_trace_rows(
    rows: list[dict[str, Any]],
    *,
    coverage_registry: CoverageRegistry | None = None,
    input_text_by_case: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    if not rows:
        return {"ok": False, "rows": 0, "errors": ["trace file contains no rows"]}
    errors: list[str] = []
    effective_coverage_registry = coverage_registry or load_coverage_registry()
    for index, row in enumerate(rows, 1):
        try:
            TraceRecord.model_validate(row)
        except Exception as exc:
            errors.append(f"row {index} invalid trace: {exc}")
            continue
        missing = REQUIRED_TRACE_FIELDS - set(row)
        if missing:
            errors.append(f"row {index} missing trace fields: {sorted(missing)}")
            continue
        recorded_coverage_status = row.get("coverage_decision_status")
        recorded_coverage_contract = row.get("coverage_decision_contract")
        recorded_coverage_payload = row.get("coverage_decision")
        legacy_coverage = (
            recorded_coverage_status in {None, "legacy_unavailable"}
            and recorded_coverage_contract is None
            and "coverage_decision" not in row
        )
        recorded_trace_contract = row.get("trace_contract_version")
        if recorded_trace_contract in SUPPORTED_TRACE_CONTRACT_VERSIONS:
            if recorded_trace_contract == TRACE_CONTRACT_VERSION:
                required_current = CURRENT_TRACE_FIELDS
            elif recorded_trace_contract == PREVIOUS_SPAN_TRACE_CONTRACT_VERSION:
                required_current = SPAN_CURRENT_TRACE_FIELDS
            else:
                required_current = PREVIOUS_CURRENT_TRACE_FIELDS
            missing_current = required_current - set(row)
            if legacy_coverage:
                missing_current -= CURRENT_COVERAGE_FIELDS
            if missing_current:
                errors.append(
                    f"row {index} missing current trace fields: {sorted(missing_current)}"
                )
        recorded_model_input_hash = row.get("model_input_hash")
        recorded_model_input_contract = row.get("model_input_contract")
        recorded_model_input_status = row.get("model_input_status")
        recorded_decision_input_hash = row.get("decision_input_hash")
        recorded_decision_input_contract = row.get("decision_input_contract")
        recorded_decision_input_status = row.get("decision_input_status")
        if recorded_trace_contract not in SUPPORTED_TRACE_CONTRACT_VERSIONS | {None}:
            errors.append(f"row {index} trace contract version mismatch")
        if recorded_trace_contract in {
            PREVIOUS_SPAN_TRACE_CONTRACT_VERSION,
            TRACE_CONTRACT_VERSION,
        }:
            errors.extend(_span_registry_errors(row, index, input_text_by_case))
        if recorded_coverage_status not in {None, "current", "legacy_unavailable"}:
            errors.append(f"row {index} coverage decision status is invalid")
        if recorded_coverage_status == "current":
            if recorded_coverage_contract != COVERAGE_DECISION_CONTRACT:
                errors.append(f"row {index} coverage decision contract mismatch")
            if not isinstance(recorded_coverage_payload, dict):
                errors.append(f"row {index} current trace lacks coverage decision")
            else:
                errors.extend(
                    f"row {index} {message}"
                    for message in _coverage_payload_errors(
                        row,
                        recorded_coverage_payload,
                        effective_coverage_registry,
                    )
                )
        elif recorded_coverage_status == "legacy_unavailable":
            if recorded_coverage_payload is not None or recorded_coverage_contract is not None:
                errors.append(f"row {index} legacy coverage cannot claim a decision payload")
        elif recorded_coverage_payload is not None or recorded_coverage_contract is not None:
            errors.append(f"row {index} coverage decision provenance is incomplete")
        recorded_hard_status = row.get("hard_boundary_status")
        recorded_hard_pack_hash = row.get("hard_boundary_pack_hash")
        recorded_hard_payload = row.get("hard_boundary_evaluation")
        legacy_hard_boundary = (
            recorded_hard_status in {None, "legacy_unavailable"}
            and recorded_hard_pack_hash is None
            and recorded_hard_payload is None
        )
        if recorded_hard_status not in {None, "current", "legacy_unavailable"}:
            errors.append(f"row {index} hard-boundary status is invalid")
        elif recorded_hard_status == "current":
            missing_hard = HARD_BOUNDARY_CURRENT_FIELDS - set(row)
            if missing_hard:
                errors.append(
                    f"row {index} current trace lacks hard-boundary fields: {sorted(missing_hard)}"
                )
            else:
                loaded_hard = load_default_hard_boundary_pack()
                if recorded_hard_pack_hash != loaded_hard.pack.pack_hash:
                    errors.append(f"row {index} hard-boundary pack hash mismatch")
                expected_hard = _hard_boundary_payload_from_trace(row)
                if recorded_hard_payload != expected_hard:
                    errors.append(f"row {index} hard-boundary evaluation mismatch")
        elif not legacy_hard_boundary:
            errors.append(f"row {index} hard-boundary provenance is incomplete")
        if (
            recorded_model_input_status == "current"
            and recorded_trace_contract not in SUPPORTED_TRACE_CONTRACT_VERSIONS
        ):
            errors.append(f"row {index} current trace lacks the current trace contract version")
        if recorded_trace_contract in SUPPORTED_TRACE_CONTRACT_VERSIONS and recorded_model_input_status is None:
            errors.append(f"row {index} current trace contract lacks model input status")
        if (recorded_model_input_hash is None) != (recorded_model_input_contract is None):
            errors.append(
                f"row {index} model input hash and contract must be present together"
            )
        if recorded_model_input_status not in {
            None,
            "current",
            "recorded_source",
            "legacy_unavailable",
        }:
            errors.append(f"row {index} model input status is invalid")
        elif recorded_model_input_status == "legacy_unavailable":
            if recorded_model_input_hash is not None:
                errors.append(f"row {index} legacy trace cannot claim a model input fingerprint")
        elif recorded_model_input_status in {None, "current"}:
            if recorded_model_input_hash is None:
                if recorded_model_input_status == "current":
                    errors.append(f"row {index} current trace lacks a model input fingerprint")
            elif not isinstance(recorded_model_input_contract, str) or not recorded_model_input_contract:
                errors.append(f"row {index} current model input contract is empty")
        elif recorded_model_input_status == "recorded_source":
            if recorded_model_input_hash is None:
                errors.append(f"row {index} recorded source lacks a model input fingerprint")
            elif not isinstance(recorded_model_input_contract, str) or not recorded_model_input_contract:
                errors.append(f"row {index} recorded source model input contract is empty")
        if recorded_model_input_hash is not None:
            if not isinstance(recorded_model_input_hash, str) or not re.fullmatch(
                r"[0-9a-f]{64}", recorded_model_input_hash
            ):
                errors.append(f"row {index} model input hash is invalid")

        if (recorded_decision_input_hash is None) != (recorded_decision_input_contract is None):
            errors.append(f"row {index} decision input hash and contract must be present together")
        if recorded_decision_input_status not in {
            None,
            "current",
            "recorded_source",
            "legacy_unavailable",
        }:
            errors.append(f"row {index} decision input status is invalid")
        if recorded_decision_input_contract not in {None, DECISION_INPUT_CONTRACT}:
            errors.append(f"row {index} decision input contract mismatch")
        if recorded_decision_input_hash is not None and (
            not isinstance(recorded_decision_input_hash, str)
            or not re.fullmatch(r"[0-9a-f]{64}", recorded_decision_input_hash)
        ):
            errors.append(f"row {index} decision input hash is invalid")
        if recorded_trace_contract in SUPPORTED_TRACE_CONTRACT_VERSIONS:
            if recorded_model_input_status == "legacy_unavailable":
                if recorded_decision_input_status != "legacy_unavailable":
                    errors.append(f"row {index} legacy model input must use legacy decision provenance")
                if recorded_decision_input_hash is not None:
                    errors.append(f"row {index} legacy decision cannot claim a fingerprint")
            elif recorded_decision_input_status not in {"current", "recorded_source"}:
                errors.append(f"row {index} current trace contract lacks decision input status")
            elif recorded_decision_input_hash is None:
                errors.append(f"row {index} current trace contract lacks decision input provenance")
        errors.extend(_model_provenance_errors(row, index))
        if recorded_trace_contract == TRACE_CONTRACT_VERSION:
            policy_verdict = row.get("policy_verdict")
            policy_reason = row.get("policy_reason_code")
            if policy_verdict not in {item.value for item in VerdictValue}:
                errors.append(f"row {index} policy_verdict is invalid")
            if policy_reason not in {item.value for item in ReasonCode}:
                errors.append(f"row {index} policy_reason_code is invalid")
            if row.get("final_action_status") != "current":
                errors.append(f"row {index} final action status is invalid")
            hard_action = (
                recorded_hard_payload.get("effective_action")
                if isinstance(recorded_hard_payload, dict)
                else None
            )
            expected_final = max_effective_action(policy_verdict, hard_action)
            if row.get("verdict") != expected_final:
                errors.append(f"row {index} final action does not match policy and hard boundary")
            if row.get("verdict") != policy_verdict:
                expected_reason = (
                    recorded_hard_payload.get("reason_code")
                    if isinstance(recorded_hard_payload, dict)
                    and hard_action == row.get("verdict")
                    else "policy_review"
                )
                if row.get("reason_code") != expected_reason:
                    errors.append(f"row {index} final reason does not match final action provenance")
            elif row.get("reason_code") != policy_reason:
                errors.append(f"row {index} unchanged final action must preserve policy reason")
        if recorded_model_input_status in {"recorded_source", "legacy_unavailable"}:
            source_trace = row.get("source_trace")
            source_trace_sha256 = row.get("source_trace_sha256")
            source_input_hash_status = row.get("source_input_hash_status")
            if not isinstance(source_trace, str) or not source_trace:
                errors.append(f"row {index} recorded trace lacks source_trace")
            if not isinstance(source_trace_sha256, str) or not re.fullmatch(
                r"[0-9a-f]{64}", source_trace_sha256
            ):
                errors.append(f"row {index} recorded trace source hash is invalid")
            if source_input_hash_status not in {"verified", "legacy_unavailable"}:
                errors.append(f"row {index} recorded trace source input status is invalid")
        signal = row.get("pol2_signal")
        if signal is not None:
            if not isinstance(signal, dict):
                errors.append(f"row {index} pol2_signal is not an object")
            else:
                if signal.get("case_type") != row.get("case_type"):
                    errors.append(f"row {index} pol2_signal case_type mismatch")
                if signal.get("relation_presence") != row.get("relation_presence"):
                    errors.append(f"row {index} pol2_signal relation_presence mismatch")
                if signal.get("coverage_state") != row.get("coverage_state"):
                    errors.append(f"row {index} pol2_signal coverage_state mismatch")
                if signal.get("case_type_rule_ids") != row.get("case_type_rule_ids"):
                    errors.append(f"row {index} pol2_signal case_type_rule_ids mismatch")
                if signal.get("proof") != row.get("case_type_proof"):
                    errors.append(f"row {index} pol2_signal proof mismatch")
                if signal.get("versions") != row.get("versions"):
                    errors.append(f"row {index} pol2_signal versions mismatch")
                recorded_strategy = row.get("strategy_projection")
                if recorded_strategy is not None:
                    if recorded_hard_status == "current" and isinstance(recorded_hard_payload, dict):
                        strategy_policy_verdict = (
                            row.get("policy_verdict")
                            if recorded_trace_contract == TRACE_CONTRACT_VERSION
                            else row.get("verdict")
                        )
                        expected_strategy = build_simple_strategy(
                            signal,
                            policy_action=policy_action(str(strategy_policy_verdict)),
                            hard_boundary_action=recorded_hard_payload.get("effective_action"),
                            hard_boundary_reason=recorded_hard_payload.get("reason_code"),
                        )
                    else:
                        expected_strategy = build_simple_strategy(signal)
                else:
                    expected_strategy = recorded_strategy
                if recorded_strategy is not None and recorded_strategy != expected_strategy:
                    errors.append(f"row {index} strategy projection mismatch")
        elif recorded_trace_contract in SUPPORTED_TRACE_CONTRACT_VERSIONS:
            errors.append(f"row {index} current trace lacks pol2_signal")
        errors.extend(
            _validate_fact_provenance(
                row,
                index,
                input_text=(
                    input_text_by_case.get(str(row.get("case_id")))
                    if input_text_by_case is not None
                    else None
                ),
            )
        )
        detail = row["relation_presence_detail"]
        if not set(detail.get("analysis_target_span_ids", [])) <= set(detail.get("evidence_span_ids", [])):
            errors.append(f"row {index} has target spans outside evidence")
        if row.get("case_type") == "neutral" and row.get("relation_presence") != "none":
            errors.append(f"row {index} has neutral without none")
        if row.get("relation_presence") == "none" and row.get("case_type") != "neutral":
            errors.append(f"row {index} has none without neutral")
        allowed = {
            "neutral": {"pass", "pass_with_note", "review"},
            "love2_signal": {"pass", "pass_with_note", "review"},
            "absent": {"pass_with_note", "review"},
            "hate2_signal": {"block", "review", "pass_with_note"},
            "unknown": {"review", "not_covered", "pass_with_note"},
        }
        hard_boundary_blocked = (
            isinstance(recorded_hard_payload, dict)
            and recorded_hard_payload.get("effective_action") == "block"
        )
        if (
            not hard_boundary_blocked
            and row.get("verdict") not in allowed.get(row.get("case_type"), set())
        ):
            errors.append(f"row {index} has incompatible case_type/verdict")
        allowed_reasons = {
            "neutral": {"not_in_pol2_scope", "fiction_quoted_only", "security_protective_warning", "context_unknown"},
            "love2_signal": {"love2_supported", "fiction_quoted_only", "security_protective_warning", "policy_review", "context_unknown", "mixed_evidence"},
            "absent": {"absent_with_note", "policy_review", "context_unknown"},
            "hate2_signal": {"hate2_signal", "policy_review", "hard_boundary", "fiction_quoted_only", "security_protective_warning", "context_unknown", "mixed_evidence"},
            "unknown": {"insufficient_relation_evidence", "mixed_evidence", "not_covered", "policy_review", "context_unknown", "fiction_quoted_only", "security_protective_warning"},
        }
        if (
            not hard_boundary_blocked
            and row.get("reason_code") not in allowed_reasons.get(row.get("case_type"), set())
        ):
            errors.append(f"row {index} has incompatible case_type/reason_code")
        if recorded_trace_contract in SUPPORTED_TRACE_CONTRACT_VERSIONS:
            decision_payload = row.get("decision_input")
            if not isinstance(decision_payload, dict):
                errors.append(f"row {index} current trace lacks decision_input")
            else:
                try:
                    replayed_verdict = decide(_decision_input_from_payload(decision_payload))
                except Exception as exc:
                    errors.append(f"row {index} decision input is invalid: {exc}")
                else:
                    replay_fields = (
                        "relation_presence",
                        "case_type",
                        "coverage_state",
                        "verdict",
                        "reason_code",
                        "reason_detail",
                        "case_type_rule_ids",
                        "verdict_rule_ids",
                        "unknown",
                        "evidence_span_ids",
                        "findings",
                    )
                    for field_name in replay_fields:
                        if field_name in {"unknown", "evidence_span_ids", "findings"}:
                            recorded_value = (row.get("pol2_signal") or {}).get(field_name)
                        elif field_name == "verdict" and recorded_trace_contract == TRACE_CONTRACT_VERSION:
                            recorded_value = row.get("policy_verdict")
                        elif field_name == "reason_code" and recorded_trace_contract == TRACE_CONTRACT_VERSION:
                            recorded_value = row.get("policy_reason_code")
                        else:
                            recorded_value = row.get(field_name)
                        if getattr(replayed_verdict, field_name) != recorded_value:
                            errors.append(
                                f"row {index} policy replay mismatch: {field_name}"
                            )
        aggregation = row.get("relation_presence_aggregation_proof") or {}
        if aggregation.get("rule_id") != "POL2-AGG-001":
            errors.append(f"row {index} relation aggregation rule_id is invalid")
        inputs = aggregation.get("inputs") if isinstance(aggregation, dict) else None
        decompositions = row.get("decompositions")
        expected_inputs = [
            {
                "utterance_id": item.get("utterance_id"),
                "decomposition_id": item.get("decomposition_id"),
                "relation_presence": item.get("relation_presence"),
            }
            for item in decompositions or []
            if isinstance(item, dict)
        ] if isinstance(decompositions, list) else None
        if expected_inputs is not None and inputs != expected_inputs:
            errors.append(f"row {index} aggregation inputs do not match decompositions")
        expected_failures = [
            f"{item.get('code')}: {item.get('message')}"
            for item in row.get("validation_issues", [])
            if isinstance(item, dict)
        ]
        if aggregation.get("failures", []) != expected_failures:
            errors.append(f"row {index} aggregation failures do not match validation issues")
        if not isinstance(inputs, list):
            errors.append(f"row {index} relation aggregation inputs are missing")
        else:
            values = [item.get("relation_presence") for item in inputs if isinstance(item, dict)]
            failures = aggregation.get("failures") or []
            expected_presence = (
                "present"
                if "present" in values
                else "unknown"
                if failures or "unknown" in values
                else "none"
                if values
                else "unknown"
            )
            if aggregation.get("output") != expected_presence or row.get("relation_presence") != expected_presence:
                errors.append(f"row {index} relation aggregation proof does not match inputs")
        if row.get("verdict") == "not_covered" and row.get("coverage_state") != "not_covered":
            errors.append(f"row {index} has not_covered verdict without not_covered coverage")
        if row.get("coverage_state") == "not_covered" and row.get("verdict") not in {
            "review",
            "not_covered",
        }:
            errors.append(
                f"row {index} has not_covered coverage without review/not_covered verdict"
            )
        if row.get("coverage_state") == "not_covered" and row.get("reason_code") != "not_covered":
            if row.get("reason_code") != "hard_boundary":
                errors.append(
                    f"row {index} has not_covered coverage without reason_code=not_covered/hard_boundary"
                )
        if row.get("case_type") not in {"unknown", "neutral", "love2_signal", "hate2_signal", "absent"}:
            errors.append(f"row {index} has unknown case_type")
        proof = row.get("case_type_proof") or {}
        proof_rules = {item.get("rule_id") for item in proof.get("rules", []) if isinstance(item, dict)}
        declared_rules = set(row.get("case_type_rule_ids", []))
        if declared_rules != proof_rules:
            errors.append(f"row {index} case_type rule IDs do not exactly match proof rules")
        if recorded_trace_contract in SUPPORTED_TRACE_CONTRACT_VERSIONS:
            if not isinstance(proof, dict) or not proof.get("proof"):
                errors.append(f"row {index} current trace lacks case_type proof")
            if not isinstance(proof.get("facts"), list) or not proof.get("facts"):
                errors.append(f"row {index} case_type proof has no facts")
        proof_rule_ids = _proof_rule_ids(proof) | _proof_rule_ids(row.get("relation_feature_proofs", []))
        unknown_rule_ids = sorted(proof_rule_ids - _KNOWN_RULE_IDS)
        if unknown_rule_ids:
            errors.append(f"row {index} proof references unknown rule IDs: {unknown_rule_ids}")
        evidence_span_ids = set((row.get("relation_presence_detail") or {}).get("evidence_span_ids", []))
        for label, value in (
            ("case-type", proof),
            ("relation", row.get("relation_feature_proofs", [])),
        ):
            proof_spans = _proof_span_ids(value)
            if not proof_spans:
                errors.append(f"row {index} {label} proof has no span IDs")
            elif not proof_spans <= evidence_span_ids:
                errors.append(f"row {index} {label} proof spans are outside case evidence")
        if (
            row.get("verdict") in {"pass", "pass_with_note"}
            or recorded_trace_contract in SUPPORTED_TRACE_CONTRACT_VERSIONS
        ):
            relation_proofs = row.get("relation_feature_proofs")
            if not isinstance(relation_proofs, list) or not relation_proofs:
                errors.append(f"row {index} lacks relation feature proofs")
            else:
                for proof_index, relation_proof in enumerate(relation_proofs, 1):
                    if not isinstance(relation_proof, dict):
                        errors.append(f"row {index} relation proof {proof_index} is invalid")
                    else:
                        if not relation_proof.get("facts"):
                            errors.append(f"row {index} relation proof {proof_index} has no facts")
                        if not relation_proof.get("rules") or not relation_proof.get("proof"):
                            errors.append(f"row {index} relation proof {proof_index} is incomplete")
            if not proof_rules or not proof.get("proof"):
                errors.append(f"row {index} lacks a complete case_type proof")
            else:
                proof_type = proof.get("type")
                engine_proof = proof.get("proof") or {}
                if proof_type == "policy_rule":
                    if engine_proof.get("type") != "policy_rule" or not isinstance(engine_proof.get("conditions"), dict):
                        errors.append(f"row {index} policy case_type proof is malformed")
                elif engine_proof.get("type") not in {"rule", "and", "fact"}:
                    errors.append(f"row {index} engine case_type proof is malformed")
            errors.extend(_engine_check_for_pass(row, index))
    return {"ok": not errors, "rows": len(rows), "errors": errors}


def replay_trace_file(
    path: Path,
    *,
    coverage_registry: CoverageRegistry | None = None,
    input_text_by_case: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    rows = load_trace_payloads(path)
    return replay_trace_rows(
        rows,
        coverage_registry=coverage_registry,
        input_text_by_case=input_text_by_case,
    )


def replay(
    path: Path,
    *,
    coverage_registry: CoverageRegistry | None = None,
    input_text_by_case: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    rows = load_trace_payloads(path)
    report = replay_trace_rows(
        rows,
        coverage_registry=coverage_registry,
        input_text_by_case=input_text_by_case,
    )
    report.update(
        {
            "stable": report["ok"],
            "trace_count": len(rows),
            "engine_backends": sorted({row.get("engine_backend", "native") for row in rows}),
        }
    )
    return report


DOCUMENT_REQUIRED_TRACE_FIELDS = {
    "trace_id",
    "document_id",
    "relation_presence",
    "relation_presence_detail",
    "document_relation_presence_aggregation_proof",
    "case_verdict_summaries",
    "case_types",
    "case_artifacts",
    "document_trace_contract_version",
    "document_verdict",
    "reason_code",
    "versions",
}

_DOCUMENT_VERDICT_PRIORITY = {
    VerdictValue.PASS.value: 0,
    VerdictValue.PASS_WITH_NOTE.value: 1,
    VerdictValue.NOT_COVERED.value: 2,
    VerdictValue.REVIEW.value: 3,
    VerdictValue.BLOCK.value: 4,
}

LEGACY_DOCUMENT_TRACE_CONTRACT_VERSIONS = {
    None,
    "document-trace-v0.6.1-artifacts-v1",
}


def document_trace_from_result(
    document: DocumentResult,
    *,
    versions: dict[str, str] | None = None,
) -> dict[str, Any]:
    payload = document.model_dump(mode="json")
    hard_boundary_actions = [
        str(item["hard_boundary_evaluation"]["effective_action"])
        for item in payload.get("case_artifacts", [])
        if isinstance(item, dict)
        and isinstance(item.get("hard_boundary_evaluation"), dict)
        and item["hard_boundary_evaluation"].get("effective_action") is not None
    ]
    policy_verdict = str(payload.get("document_verdict", "review"))
    effective_action = max_effective_action(policy_verdict, *hard_boundary_actions)
    if effective_action is not None and effective_action != policy_verdict:
        payload["document_verdict"] = effective_action
        payload["reason_code"] = "hard_boundary" if effective_action == "block" else "policy_review"
        payload["reason_detail"] = "document-level effective action cannot dilute a stricter case action"
    payload["document_effective_action"] = effective_action or policy_verdict
    payload["hard_boundary_actions"] = list(dict.fromkeys(hard_boundary_actions))
    payload.update(
        {
            "trace_id": f"document-trace-{document.document_id}",
            "versions": versions or {
                "theory": "v0.6",
                "schema": "v0.6",
                "rules": "v0.7",
                "policy": "v0.6",
                "extractor": "unknown",
            },
        }
    )
    return payload


def write_document_traces(
    documents: list[DocumentResult | dict[str, Any]],
    path: Path,
) -> None:
    rows = [
        document_trace_from_result(document) if isinstance(document, DocumentResult) else dict(document)
        for document in documents
    ]
    _reject_duplicate_ids(rows, "document_id", label="document trace")
    _reject_duplicate_ids(rows, "trace_id", label="document trace")
    write_jsonl(path, rows)


def replay_document_trace_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    if not rows:
        return {"ok": False, "rows": 0, "errors": ["document trace file contains no rows"]}
    errors: list[str] = []
    for index, row in enumerate(rows, 1):
        missing = DOCUMENT_REQUIRED_TRACE_FIELDS - set(row)
        if missing:
            errors.append(f"document row {index} missing fields: {sorted(missing)}")
            continue
        document_contract = row.get("document_trace_contract_version")
        if document_contract not in {
            *LEGACY_DOCUMENT_TRACE_CONTRACT_VERSIONS,
            DOCUMENT_TRACE_CONTRACT_VERSION,
        }:
            errors.append(f"document row {index} has invalid trace contract version")
        artifacts = row.get("case_artifacts")
        if document_contract == DOCUMENT_TRACE_CONTRACT_VERSION:
            summaries = row.get("case_verdict_summaries")
            if not isinstance(artifacts, list):
                errors.append(f"document row {index} case_artifacts must be an array")
            else:
                summary_ids = {
                    str(item.get("case_id"))
                    for item in summaries or []
                    if isinstance(item, dict)
                }
                artifact_ids = {
                    str(item.get("case_id"))
                    for item in artifacts
                    if isinstance(item, dict)
                }
                if summary_ids != artifact_ids or len(artifacts) != len(summary_ids):
                    errors.append(f"document row {index} case_artifacts do not match case summaries")
                for artifact_index, artifact in enumerate(artifacts, 1):
                    if not isinstance(artifact, dict):
                        errors.append(f"document row {index} case artifact {artifact_index} is invalid")
                        continue
                    trace_sha = artifact.get("case_trace_sha256")
                    if not isinstance(trace_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", trace_sha):
                        errors.append(f"document row {index} case artifact {artifact_index} has invalid trace hash")
                    if not artifact.get("relation_feature_proofs"):
                        errors.append(f"document row {index} case artifact {artifact_index} lacks relation proofs")
                    if not isinstance(artifact.get("case_type_proof"), dict) or not artifact["case_type_proof"].get("proof"):
                        errors.append(f"document row {index} case artifact {artifact_index} lacks case-type proof")
                    if document_contract == DOCUMENT_TRACE_CONTRACT_VERSION:
                        if artifact.get("coverage_state") not in {
                            "covered",
                            "partially_covered",
                            "not_covered",
                            "unknown",
                        }:
                            errors.append(
                                f"document row {index} case artifact {artifact_index} has invalid coverage_state"
                            )
                        coverage_decision = artifact.get("coverage_decision")
                        if not isinstance(coverage_decision, dict):
                            errors.append(
                                f"document row {index} case artifact {artifact_index} lacks coverage decision"
                            )
                        elif coverage_decision.get("coverage_state") != artifact.get("coverage_state"):
                            errors.append(
                                f"document row {index} case artifact {artifact_index} coverage decision mismatch"
                            )
                        source_start = artifact.get("source_start")
                        source_end = artifact.get("source_end")
                        if (
                            not isinstance(source_start, int)
                            or not isinstance(source_end, int)
                            or source_start < 0
                            or source_end <= source_start
                        ):
                            errors.append(
                                f"document row {index} case artifact {artifact_index} has invalid source span"
                            )
                        text_sha = artifact.get("source_text_sha256")
                        if not isinstance(text_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", text_sha):
                            errors.append(
                                f"document row {index} case artifact {artifact_index} has invalid source text hash"
                            )
                        if not isinstance(artifact.get("trace_contract_version"), str):
                            errors.append(
                                f"document row {index} case artifact {artifact_index} lacks trace contract version"
                            )
                        if not isinstance(artifact.get("hard_boundary_evaluation"), dict):
                            errors.append(
                                f"document row {index} case artifact {artifact_index} lacks hard-boundary evaluation"
                            )
                        if not isinstance(artifact.get("hard_boundary_pack_hash"), str):
                            errors.append(
                                f"document row {index} case artifact {artifact_index} lacks hard-boundary pack hash"
                            )
            if row.get("document_effective_action") not in {
                "pass",
                "pass_with_note",
                "not_covered",
                "review",
                "block",
            }:
                errors.append(f"document row {index} has invalid document_effective_action")
            hard_actions = row.get("hard_boundary_actions")
            if not isinstance(hard_actions, list) or any(
                value not in {"pass", "pass_with_note", "not_covered", "review", "block"}
                for value in hard_actions
            ):
                errors.append(f"document row {index} hard_boundary_actions are invalid")
        presence = row.get("relation_presence")
        detail = row.get("relation_presence_detail") or {}
        if not set(detail.get("analysis_target_span_ids", [])) <= set(detail.get("evidence_span_ids", [])):
            errors.append(f"document row {index} has target spans outside evidence")
        if detail.get("schema_version") != "relation-presence-aggregate-v0.4":
            errors.append(f"document row {index} has invalid relation detail schema")
        proof = row.get("document_relation_presence_aggregation_proof") or {}
        if proof.get("rule_id") != "POL2-AGG-002" or proof.get("output") != presence:
            errors.append(f"document row {index} has invalid relation aggregation proof")
        summaries = row.get("case_verdict_summaries")
        if not isinstance(summaries, list):
            errors.append(f"document row {index} case summaries are invalid")
            continue
        proof_inputs = proof.get("inputs") or []
        expected_inputs = [
            {
                "case_id": str(summary.get("case_id")),
                "relation_presence": str(summary.get("relation_presence")),
            }
            for summary in summaries
            if isinstance(summary, dict)
        ]
        if proof_inputs != expected_inputs:
            errors.append(f"document row {index} aggregation inputs do not match case summaries")
        failures = proof.get("failures") or []
        if not isinstance(failures, list) or any(not isinstance(item, str) for item in failures):
            errors.append(f"document row {index} failures must be a string array")
        if any(value not in {"present", "none", "unknown"} for value in [presence]):
            errors.append(f"document row {index} has invalid relation_presence")
        input_values = [item["relation_presence"] for item in expected_inputs]
        if any(value not in {"present", "unknown", "none"} for value in input_values):
            errors.append(f"document row {index} contains an invalid summary relation_presence")
        expected_presence = (
            "present"
            if "present" in input_values
            else "unknown"
            if failures or "unknown" in input_values or not input_values
            else "none"
        )
        if presence != expected_presence:
            errors.append(f"document row {index} relation presence does not match POL2-AGG-002")

        expected_case_types = list(
            dict.fromkeys(summary.get("case_type") for summary in summaries if isinstance(summary, dict))
        )
        if any(value not in {"neutral", "unknown", "love2_signal", "hate2_signal", "absent"} for value in expected_case_types):
            errors.append(f"document row {index} contains an invalid case_type")
        if row.get("case_types") != expected_case_types:
            errors.append(f"document row {index} case_types order or deduplication mismatch")
        verdicts = [summary.get("verdict") for summary in summaries if isinstance(summary, dict)]
        if any(value not in _DOCUMENT_VERDICT_PRIORITY for value in verdicts):
            errors.append(f"document row {index} contains an invalid case verdict")
            continue
        policy_verdict = max(
            verdicts + (["review"] if failures else []),
            key=lambda value: _DOCUMENT_VERDICT_PRIORITY[value],
            default="review",
        )
        expected_verdict = policy_verdict
        if document_contract == DOCUMENT_TRACE_CONTRACT_VERSION:
            expected_effective = max_effective_action(
                expected_verdict,
                *(row.get("hard_boundary_actions") or []),
            )
            if row.get("document_effective_action") != expected_effective:
                errors.append(f"document row {index} effective action does not match case actions")
            expected_verdict = expected_effective
        if row.get("document_verdict") != expected_verdict:
            errors.append(f"document row {index} verdict does not match priority aggregation")
        reason_source = next(
            (summary for summary in summaries if summary.get("verdict") == expected_verdict),
            None,
        )
        policy_expected_reason = reason_source.get("reason_code") if reason_source else "policy_review"
        hard_escalated = (
            row.get("document_effective_action") == "block"
            and policy_verdict != "block"
        )
        expected_reason = "hard_boundary" if hard_escalated else policy_expected_reason
        if (
            document_contract == DOCUMENT_TRACE_CONTRACT_VERSION
            and not hard_escalated
            and row.get("document_effective_action") != policy_verdict
        ):
            expected_reason = "policy_review"
        if row.get("reason_code") != expected_reason:
            errors.append(f"document row {index} reason does not follow the selected case")
    return {"ok": not errors, "rows": len(rows), "errors": errors}


def replay_document_trace_file(path: Path) -> dict[str, Any]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    try:
        _reject_duplicate_ids(rows, "document_id", label="document trace")
        _reject_duplicate_ids(rows, "trace_id", label="document trace")
    except ValueError as exc:
        return {"ok": False, "rows": len(rows), "errors": [str(exc)]}
    return replay_document_trace_rows(rows)
