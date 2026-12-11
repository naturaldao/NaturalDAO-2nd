from __future__ import annotations

from collections.abc import Iterable

from .enums import CaseType, ReasonCode, RelationPresence, RelationPresenceReason, VerdictValue
from .models import (
    DecompositionResult,
    DocumentRelationAggregationProof,
    DocumentResult,
    RelationPresenceDetail,
    Verdict,
)


_VERDICT_PRIORITY = {
    VerdictValue.PASS.value: 0,
    VerdictValue.PASS_WITH_NOTE.value: 1,
    VerdictValue.NOT_COVERED.value: 2,
    VerdictValue.REVIEW.value: 3,
    VerdictValue.BLOCK.value: 4,
}


def aggregate_case_presence(
    results: Iterable[DecompositionResult],
    *,
    fallback_span_ids: list[str],
    case_id: str,
    failures: list[str] | None = None,
) -> tuple[str, RelationPresenceDetail]:
    items = list(results)
    failures = failures or []
    target_spans: list[str] = []
    evidence_spans: list[str] = []
    confidences = []
    for item in items:
        target_spans.extend(item.relation_presence_detail.analysis_target_span_ids)
        evidence_spans.extend(item.relation_presence_detail.evidence_span_ids)
        confidences.append(item.relation_presence_detail.confidence)
    targets = list(dict.fromkeys(target_spans)) or fallback_span_ids
    evidence = list(dict.fromkeys(evidence_spans)) or fallback_span_ids
    if failures:
        confidences.append(0.0)
    values = [item.relation_presence for item in items]
    if RelationPresence.PRESENT.value in values:
        value = RelationPresence.PRESENT.value
        reason = (
            RelationPresenceReason.PRESENCE_MIXED.value
            if any(v != RelationPresence.PRESENT.value for v in values) or failures
            else RelationPresenceReason.RELATIONSHIP_EXPLICIT.value
        )
    elif failures or RelationPresence.UNKNOWN.value in values:
        value = RelationPresence.UNKNOWN.value
        if not values and failures:
            reason = RelationPresenceReason.DECOMPOSITION_FAILED.value
        elif RelationPresence.NONE.value in values:
            reason = RelationPresenceReason.PRESENCE_MIXED.value
        else:
            reason = RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value
    elif not items:
        value = RelationPresence.UNKNOWN.value
        reason = RelationPresenceReason.DECOMPOSITION_FAILED.value
    else:
        value = RelationPresence.NONE.value
        reason = RelationPresenceReason.NO_POL2_RELATIONSHIP.value
    detail = RelationPresenceDetail(
        reason_code=reason,
        analysis_target_span_ids=targets,
        evidence_span_ids=evidence,
        confidence=min(confidences) if confidences else 0.0,
        schema_version="relation-presence-aggregate-v0.4",
    )
    return value, detail


def aggregate_document_presence(
    case_results: Iterable[dict],
    *,
    document_id: str,
    fallback_span_ids: list[str],
    failed_case_ids: Iterable[str] = (),
) -> tuple[str, RelationPresenceDetail, DocumentRelationAggregationProof]:
    rows = list(case_results)
    inputs = [{"case_id": row["case_id"], "relation_presence": row["relation_presence"]} for row in rows]
    failures = [row.get("error", "") for row in rows if row.get("error")]
    failures.extend(item for item in failed_case_ids if item)
    values = [row["relation_presence"] for row in rows]
    if RelationPresence.PRESENT.value in values:
        output = RelationPresence.PRESENT.value
        reason = RelationPresenceReason.PRESENCE_MIXED.value if any(v != RelationPresence.PRESENT.value for v in values) else RelationPresenceReason.RELATIONSHIP_EXPLICIT.value
    elif failures or RelationPresence.UNKNOWN.value in values:
        output = RelationPresence.UNKNOWN.value
        reason = RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value
    elif not rows:
        output = RelationPresence.UNKNOWN.value
        reason = RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value
    else:
        output = RelationPresence.NONE.value
        reason = RelationPresenceReason.NO_POL2_RELATIONSHIP.value
    target_spans: list[str] = []
    evidence_spans: list[str] = []
    for row in rows:
        target_spans.extend(str(item) for item in row.get("analysis_target_span_ids", []))
        evidence_spans.extend(str(item) for item in row.get("evidence_span_ids", []))
    targets = list(dict.fromkeys(target_spans)) or fallback_span_ids
    evidence = list(dict.fromkeys(evidence_spans)) or fallback_span_ids
    detail = RelationPresenceDetail(
        reason_code=reason,
        analysis_target_span_ids=targets,
        evidence_span_ids=evidence,
        confidence=(
            0.0
            if failures or not rows
            else min(float(row.get("confidence", 0.99)) for row in rows)
        ),
        schema_version="relation-presence-aggregate-v0.4",
    )
    proof = DocumentRelationAggregationProof(rule_id="POL2-AGG-002", inputs=inputs, output=output, failures=failures)
    return output, detail, proof


def aggregate_document_result(
    case_verdicts: Iterable[Verdict],
    *,
    document_id: str,
    fallback_span_ids: list[str],
    failed_case_ids: Iterable[str] = (),
    case_artifacts: Iterable[dict] = (),
    document_trace_contract_version: str | None = None,
) -> DocumentResult:
    """Aggregate complete case verdicts into one fail-closed document result."""
    verdicts = list(case_verdicts)
    failures = list(dict.fromkeys(item for item in failed_case_ids if item))
    rows = [
        {
            "case_id": verdict.case_id,
            "relation_presence": verdict.relation_presence,
            "confidence": verdict.relation_presence_detail.confidence,
            "analysis_target_span_ids": verdict.relation_presence_detail.analysis_target_span_ids,
            "evidence_span_ids": verdict.relation_presence_detail.evidence_span_ids,
        }
        for verdict in verdicts
    ]
    presence, detail, presence_proof = aggregate_document_presence(
        rows,
        document_id=document_id,
        fallback_span_ids=fallback_span_ids,
        failed_case_ids=failures,
    )
    summaries = [
        {
            "case_id": verdict.case_id,
            "relation_presence": verdict.relation_presence,
            "case_type": verdict.case_type,
            "coverage_state": verdict.coverage_state,
            "case_type_rule_ids": verdict.case_type_rule_ids,
            "verdict": verdict.verdict,
            "reason_code": verdict.reason_code,
            "reason_detail": verdict.reason_detail,
        }
        for verdict in verdicts
    ]
    case_types = list(dict.fromkeys(verdict.case_type for verdict in verdicts))

    document_verdict = (
        max(
            [verdict.verdict for verdict in verdicts]
            + ([VerdictValue.REVIEW.value] if failures else []),
            key=lambda value: _VERDICT_PRIORITY[value],
        )
        if verdicts or failures
        else VerdictValue.REVIEW.value
    )
    reason_source = next(
        (verdict for verdict in verdicts if verdict.verdict == document_verdict),
        None,
    )
    reason_code = (
        reason_source.reason_code
        if reason_source is not None
        else ReasonCode.POLICY_REVIEW.value
    )
    reason_detail = (
        "文档中存在拆解或分析失败案件，至少进入复核。"
        if failures
        else None
    )
    return DocumentResult(
        document_id=document_id,
        relation_presence=presence,
        relation_presence_detail=detail,
        document_relation_presence_aggregation_proof=presence_proof,
        case_verdict_summaries=summaries,
        case_types=case_types,
        document_verdict=document_verdict,
        reason_code=reason_code,
        reason_detail=reason_detail,
        case_artifacts=[dict(item) for item in case_artifacts],
        document_trace_contract_version=document_trace_contract_version,
    )
