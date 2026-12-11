from __future__ import annotations

from dataclasses import dataclass

from .enums import RelationPresence, RelationPresenceReason
from .llm_adapter import (
    PREDICATE_ALLOWLIST,
    validate_interference_value,
    validate_observation_arguments,
)
from .models import DecompositionResult, Span, StructureCandidate


_NONE_ALLOWED = {
    "utterance",
    "speaker",
    "addressee",
    "entity_type",
    "role",
    "span",
    "speech_act",
    "task_kind",
    "context",
    "world_mode",
    "quote_mode",
    "speaker_endorsement",
    "relation_presence",
}

_NONE_CONFLICT = frozenset(PREDICATE_ALLOWLIST)

_DERIVED_PREDICATES = {
    "case_type",
    "relation_presence",
    "relation_sparsity_verified",
    "relation_analysis_incomplete",
    "relation_conclusion_status",
    "none_conflict_count",
    "monitoring_case",
    "mixed_evidence",
    "coverage_gap",
    "response_presence",
    "interference",
    "conditional_affection",
    "coercive_control",
    "autonomy_restriction",
    "exclusive_control",
    "exploitative_exchange",
    "public_mutuality",
    "honesty",
    "respect",
    "mutual_benefit",
    "care_expression",
}

_QUARANTINE_CODES = frozenset(
    {
        "E_SPAN",
        "E_DERIVED_FACT",
        "E_NONE_WHITELIST_CONFLICT",
        "E_RELATION_PRESENCE_SHAPE",
        "E_PREDICATE_ARGS",
        "E_INTERFERENCE_ENUM",
        "E_DECOMPOSITION_ID",
    }
)


@dataclass(frozen=True)
class ValidationIssue:
    code: str
    message: str
    predicate: str | None = None


def validate_decomposition(
    result: DecompositionResult,
    span_by_id: dict[str, Span],
    *,
    utterance_span_ids: list[str] | None = None,
) -> list[ValidationIssue]:
    issues: list[ValidationIssue] = []
    if not result.decomposition_id.strip():
        issues.append(
            ValidationIssue(
                "E_DECOMPOSITION_ID",
                "decomposition_id must be non-empty",
            )
        )
    detail = result.relation_presence_detail
    if not detail.analysis_target_span_ids or not detail.evidence_span_ids:
        issues.append(
            ValidationIssue(
                "E_SPAN",
                "relation detail must contain non-empty analysis target and evidence spans",
            )
        )
    detail_span_ids = set(detail.analysis_target_span_ids + detail.evidence_span_ids)
    invalid_detail_spans = sorted(
        span_id
        for span_id in detail_span_ids
        if span_id not in span_by_id or span_by_id[span_id].case_id != result.case_id
    )
    outside_detail_spans = (
        sorted(detail_span_ids - set(utterance_span_ids))
        if utterance_span_ids is not None
        else []
    )
    if invalid_detail_spans:
        issues.append(
            ValidationIssue(
                "E_SPAN",
                f"relation detail has unknown or foreign spans: {invalid_detail_spans}",
                None,
            )
        )
    if outside_detail_spans:
        issues.append(
            ValidationIssue(
                "E_SPAN",
                f"relation detail has spans outside utterance {result.utterance_id}: {outside_detail_spans}",
                None,
            )
        )
    for raw_candidate in result.structure_candidates:
        candidate = raw_candidate if isinstance(raw_candidate, StructureCandidate) else StructureCandidate.model_validate(raw_candidate)
        invalid_spans = sorted(
            span_id
            for span_id in set(candidate.span_ids)
            if span_id not in span_by_id or span_by_id[span_id].case_id != result.case_id
        )
        outside_spans = (
            sorted(set(candidate.span_ids) - set(utterance_span_ids))
            if utterance_span_ids is not None
            else []
        )
        if invalid_spans:
            issues.append(
                ValidationIssue(
                    "E_SPAN",
                    f"candidate {candidate.predicate} has unknown or foreign spans: {invalid_spans}",
                    candidate.predicate,
                )
            )
        if outside_spans:
            issues.append(
                ValidationIssue(
                    "E_SPAN",
                    f"candidate {candidate.predicate} has spans outside utterance "
                    f"{result.utterance_id}: {outside_spans}",
                    candidate.predicate,
                )
            )
        if candidate.predicate in _DERIVED_PREDICATES:
            issues.append(
                ValidationIssue(
                    "E_DERIVED_FACT",
                    f"model supplied derived predicate {candidate.predicate}",
                    candidate.predicate,
                )
            )
        argument_error = validate_observation_arguments(candidate.predicate, candidate.args)
        if argument_error:
            issues.append(
                ValidationIssue(
                    "E_PREDICATE_ARGS",
                    argument_error,
                    candidate.predicate,
                )
            )
    interference_error = validate_interference_value(result.interference)
    if interference_error:
        issues.append(
            ValidationIssue(
                "E_INTERFERENCE_ENUM",
                interference_error,
                "interference",
            )
        )
    if result.relation_presence == RelationPresence.NONE.value:
        if result.response_presence == "present" or result.interference in {
            "noise",
            "illness",
            "misunderstanding",
        }:
            issues.append(
                ValidationIssue(
                    "E_NONE_WHITELIST_CONFLICT",
                    "none conflicts with response_presence or interference metadata",
                    "response_presence",
                )
            )
        for raw_candidate in result.structure_candidates:
            candidate = raw_candidate if isinstance(raw_candidate, StructureCandidate) else StructureCandidate.model_validate(raw_candidate)
            if candidate.predicate in _NONE_CONFLICT or candidate.predicate not in _NONE_ALLOWED:
                issues.append(
                    ValidationIssue(
                        "E_NONE_WHITELIST_CONFLICT",
                        f"none conflicts with admitted predicate {candidate.predicate}",
                        candidate.predicate,
                    )
                )
    if result.relation_presence == RelationPresence.PRESENT.value and result.relation_presence_detail.reason_code != (
        RelationPresenceReason.RELATIONSHIP_EXPLICIT.value
    ):
        issues.append(ValidationIssue("E_RELATION_PRESENCE_SHAPE", "present has incompatible reason_code"))
    return issues


def normalize_none_conflict(
    result: DecompositionResult,
    span_by_id: dict[str, Span],
    *,
    utterance_span_ids: list[str] | None = None,
) -> DecompositionResult:
    issues = validate_decomposition(
        result,
        span_by_id,
        utterance_span_ids=utterance_span_ids,
    )
    if not issues:
        return result
    if any(issue.code in _QUARANTINE_CODES for issue in issues):
        fallback_candidates = utterance_span_ids or list(span_by_id)
        valid_spans = sorted(
            span_id
            for span_id in fallback_candidates
            if span_id in span_by_id and span_by_id[span_id].case_id == result.case_id
        )
        if not valid_spans:
            raise ValueError("cannot normalize an invalid decomposition without a valid case span")
        payload = result.model_dump()
        payload["relation_presence"] = RelationPresence.UNKNOWN.value
        payload["relation_presence_detail"]["reason_code"] = RelationPresenceReason.DECOMPOSITION_FAILED.value
        payload["relation_presence_detail"]["confidence"] = 0.0
        payload["relation_presence_detail"]["analysis_target_span_ids"] = valid_spans
        payload["relation_presence_detail"]["evidence_span_ids"] = valid_spans
        if payload["relation_presence_detail"].get("uncertainty_contract"):
            payload["relation_presence_detail"]["relation_demotion_stage"] = (
                "decomposition_validation"
            )
            payload["relation_presence_detail"]["relation_candidate_scope"] = (
                "none"
            )
            payload["relation_presence_detail"]["relation_uncertainty_gate"] = (
                "decomposition_validation_failed"
            )
        payload["structure_candidates"] = []
        payload["response_presence"] = "unknown"
        payload["interference"] = "unknown"
        compiled_observation = payload.get("model_observation_compiled")
        if isinstance(compiled_observation, dict):
            compiled_observation["contact_status"] = "unknown"
            compiled_observation["response"] = "unknown"
            compiled_observation["interference"] = "unknown"
        if not result.decomposition_id.strip():
            payload["decomposition_id"] = f"d-{result.utterance_id}"
        if validate_interference_value(result.interference):
            payload["interference"] = "unknown"
        payload["unknown"] = list(dict.fromkeys([*payload.get("unknown", []), "decomposition_validation_failed"]))
        return DecompositionResult.model_validate(payload)
    return result
