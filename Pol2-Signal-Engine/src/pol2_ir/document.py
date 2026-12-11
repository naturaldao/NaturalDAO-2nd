from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from .aggregation import aggregate_document_result
from .confidence import ConfidencePolicy
from .context_resolver import resolve_case_context
from .decompose import DecompositionAdapter
from .engine import EuclidEngine
from .io import canonical_json, sha256_text
from .models import DOCUMENT_TRACE_CONTRACT_VERSION, DocumentResult
from .pipeline import PipelineResult, run_case
from .segmentation import SegmentationResult, segment_document
from .signal import action_severity, max_effective_action
from .trace import trace_from_result


@dataclass
class DocumentAnalysis:
    document_id: str
    segmentation: SegmentationResult
    case_results: list[PipelineResult]
    document_result: DocumentResult

    def payload(self) -> dict[str, Any]:
        return {
            "document_id": self.document_id,
            "segmentation": {
                "warnings": list(self.segmentation.warnings),
                "suggested_relation_presence": self.segmentation.suggested_relation_presence,
                "suggested_case_type": self.segmentation.suggested_case_type,
                "suggested_verdict": self.segmentation.suggested_verdict,
                "suggested_reason_code": self.segmentation.suggested_reason_code,
                "case_units": [
                    {
                        "case_id": unit.case_id,
                        "start": unit.start,
                        "end": unit.end,
                        "paragraph_index": unit.paragraph_index,
                        "sentence_index": unit.sentence_index,
                    }
                    for unit in self.segmentation.case_units
                ],
            },
            "cases": [
                {
                    "case_id": item.case_id,
                    "relation_presence": item.relation_presence,
                    "case_type": item.verdict.case_type,
                    "coverage_state": item.verdict.coverage_state,
                    "verdict": item.verdict.verdict,
                    "reason_code": item.verdict.reason_code,
                    "relation_feature_proofs": item.relation_feature_proofs,
                    "case_type_proof": item.verdict.case_type_proof,
                    "validation_issues": [issue.__dict__ for issue in item.validation_issues],
                }
                for item in self.case_results
            ],
            "document": self.document_result.model_dump(mode="json"),
        }


def analyze_document(
    text: str,
    *,
    document_id: str,
    metadata: Mapping[str, Any] | None = None,
    case_id_prefix: str | None = None,
    adapter: DecompositionAdapter | None = None,
    engine: EuclidEngine | None = None,
    confidence_policy: ConfidencePolicy | None = None,
    speaker: str | None = None,
    addressee: str | None = None,
    quote_mode: str | None = None,
    speaker_endorsement: str | None = None,
    protective_purpose: str = "unknown",
    proportional_response: str = "unknown",
) -> DocumentAnalysis:
    resolved_metadata = dict(metadata or {})
    if speaker is not None:
        resolved_metadata["speaker"] = speaker
    if addressee is not None:
        resolved_metadata["addressee"] = addressee
    segmentation = segment_document(
        text,
        document_id=document_id,
        case_id_prefix=case_id_prefix,
        metadata=resolved_metadata,
    )
    case_results: list[PipelineResult] = []
    case_artifacts: list[dict[str, Any]] = []
    all_span_ids: list[str] = []
    for unit in segmentation.case_units:
        resolved = resolve_case_context(unit, metadata=resolved_metadata)
        result = run_case(
            case_id=unit.case_id,
            text=unit.text,
            context=resolved.context,
            world_mode=resolved.world_mode,
            speaker=resolved.speaker,
            addressee=resolved.addressee,
            adapter=adapter,
            engine=engine,
            quote_mode=quote_mode or resolved.quote_mode,
            speaker_endorsement=speaker_endorsement or resolved.speaker_endorsement,
            protective_purpose=protective_purpose,
            proportional_response=proportional_response,
            confidence_policy=confidence_policy,
        )
        case_results.append(result)
        all_span_ids.extend(span.span_id for span in result.preprocessed.spans)
        trace = trace_from_result(result)
        case_artifacts.append(
            {
                "case_id": result.case_id,
                "trace_id": trace["trace_id"],
                "case_trace_sha256": sha256_text(canonical_json(trace)),
                "trace_contract_version": trace.get("trace_contract_version"),
                "source_start": unit.start,
                "source_end": unit.end,
                "source_text_sha256": sha256_text(unit.text),
                "relation_presence": result.relation_presence,
                "relation_presence_detail": result.relation_presence_detail.model_dump(mode="json"),
                "relations": result.findings,
                "relation_feature_proofs": result.relation_feature_proofs,
                "case_type": result.verdict.case_type,
                "coverage_state": result.verdict.coverage_state,
                "coverage_decision": (
                    result.coverage_decision.to_payload()
                    if result.coverage_decision is not None
                    else None
                ),
                "hard_boundary_evaluation": (
                    result.hard_boundary_evaluation.to_payload()
                    if result.hard_boundary_evaluation is not None
                    else None
                ),
                "hard_boundary_pack_hash": result.hard_boundary_pack_hash,
                "case_type_rule_ids": result.verdict.case_type_rule_ids,
                "case_type_proof": result.verdict.case_type_proof,
                "verdict_rule_ids": result.verdict.verdict_rule_ids,
                "verdict": result.verdict.verdict,
                "reason_code": result.verdict.reason_code,
                "evidence_span_ids": result.verdict.evidence_span_ids,
                "versions": result.verdict.versions.model_dump(mode="json"),
            }
        )
    document_result = aggregate_document_result(
        [item.verdict for item in case_results],
        document_id=document_id,
        fallback_span_ids=all_span_ids,
        case_artifacts=case_artifacts,
        document_trace_contract_version=DOCUMENT_TRACE_CONTRACT_VERSION,
    )
    hard_boundary_actions = [
        evaluation.effective_action
        for evaluation in (
            item.hard_boundary_evaluation for item in case_results
        )
        if evaluation is not None and evaluation.effective_action is not None
    ]
    base_verdict = str(document_result.document_verdict)
    effective_action = max_effective_action(base_verdict, *hard_boundary_actions)
    reason_code = document_result.reason_code
    reason_detail = document_result.reason_detail
    if effective_action is not None and action_severity(str(effective_action)) > action_severity(base_verdict):
        reason_code = "hard_boundary" if effective_action == "block" else "policy_review"
        reason_detail = "document-level effective action cannot dilute a stricter case action"
    document_result = document_result.model_copy(
        update={
            "document_verdict": effective_action or base_verdict,
            "reason_code": reason_code,
            "reason_detail": reason_detail,
            "document_effective_action": effective_action or base_verdict,
            "hard_boundary_actions": list(dict.fromkeys(hard_boundary_actions)),
        }
    )
    return DocumentAnalysis(
        document_id=document_id,
        segmentation=segmentation,
        case_results=case_results,
        document_result=document_result,
    )
