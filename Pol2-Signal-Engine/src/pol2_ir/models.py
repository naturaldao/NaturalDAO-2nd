from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .enums import (
    CaseType,
    ConflictStatus,
    CoverageState,
    CoverageStatus,
    FactKind,
    FactStatus,
    FeatureStatus,
    NormativeType,
    ReasonCode,
    RelationPresence,
    RelationPresenceReason,
    ResponsePresence,
    RuleTestStatus,
    TheoryDisposition,
    VerdictValue,
)


DOCUMENT_TRACE_CONTRACT_VERSION = "document-trace-v0.6.1-artifacts-v2"


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


class Span(StrictModel):
    span_id: str
    case_id: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    text: str

    @model_validator(mode="after")
    def _valid_range(self) -> "Span":
        if self.end <= self.start:
            raise ValueError("span end must be greater than start")
        return self


class Case(StrictModel):
    case_id: str
    raw_text: str
    document_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class Utterance(StrictModel):
    utterance_id: str
    case_id: str
    text: str
    span_ids: list[str] = Field(default_factory=list)
    speaker: str | None = None
    addressee: str | None = None
    context: str = "unknown"
    world_mode: str = "unknown"
    quote_mode: str = "unknown"
    speaker_endorsement: str = "unknown"
    source_order: int = Field(ge=0)


class RelationPresenceDetail(StrictModel):
    reason_code: RelationPresenceReason
    analysis_target_span_ids: list[str] = Field(default_factory=list)
    evidence_span_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    reference_completeness: Literal[
        "complete", "ambiguous", "missing", "not_applicable"
    ] | None = None
    relation_evidence_sufficiency: Literal[
        "sufficient", "insufficient", "not_applicable"
    ] | None = None
    declared_relation_presence: Literal["present", "none", "unknown"] | None = None
    relation_uncertainty_gate: str | None = None
    relation_demotion_stage: str | None = None
    relation_candidate_scope: Literal["full", "structural", "none"] | None = None
    confidence_policy_version: str | None = None
    critical_fact_min_confidence: float | None = None
    relation_presence_min_confidence: float | None = None
    uncertainty_contract: str | None = None
    schema_version: Literal[
        "relation-presence-v0.4",
        "relation-presence-aggregate-v0.4",
    ] = "relation-presence-v0.4"

    @model_validator(mode="after")
    def _targets_subset_of_evidence(self) -> "RelationPresenceDetail":
        if not self.analysis_target_span_ids or not self.evidence_span_ids:
            allowed_empty_reasons = {
                RelationPresenceReason.DECOMPOSITION_FAILED.value,
                RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value,
                RelationPresenceReason.PRESENCE_MIXED.value,
            }
            if (
                self.schema_version != "relation-presence-aggregate-v0.4"
                or self.reason_code not in allowed_empty_reasons
            ):
                raise ValueError("non-empty input requires analysis and evidence spans")
        missing = set(self.analysis_target_span_ids) - set(self.evidence_span_ids)
        if missing:
            raise ValueError(f"analysis target spans not in evidence: {sorted(missing)}")
        return self


class StructureCandidate(StrictModel):
    predicate: str
    args: list[Any] = Field(default_factory=list)
    span_ids: list[str] = Field(min_length=1)
    confidence: float = Field(ge=0.0, le=1.0)
    notes: str = ""


class DecompositionResult(StrictModel):
    case_id: str
    utterance_id: str
    decomposition_id: str
    relation_presence: RelationPresence
    relation_presence_detail: RelationPresenceDetail
    speech_act: str = "unknown"
    task_kind: str | None = None
    context: str = "unknown"
    structure_candidates: list[StructureCandidate] = Field(default_factory=list)
    unknown: list[str] = Field(default_factory=list)
    prompt_version: str = "prompt-v0.6"
    model_id: str = "mock-deterministic-v1"
    extractor_version: str = "decompose-v0.6"
    response_presence: ResponsePresence = ResponsePresence.UNKNOWN
    interference: str = "unknown"
    model_observation_raw: dict[str, Any] | None = None
    model_observation_compiled: dict[str, Any] | None = None
    model_observation_normalization: dict[str, Any] | None = None
    derivation_gate: str | None = None

    @model_validator(mode="after")
    def _relation_detail_consistent(self) -> "DecompositionResult":
        if self.relation_presence_detail.schema_version != "relation-presence-v0.4":
            raise ValueError("decomposition relation detail requires relation-presence-v0.4")
        expected = {
            RelationPresence.PRESENT.value: {
                RelationPresenceReason.RELATIONSHIP_EXPLICIT.value,
            },
            RelationPresence.NONE.value: {RelationPresenceReason.NO_POL2_RELATIONSHIP.value},
            RelationPresence.UNKNOWN.value: {
                RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value,
                RelationPresenceReason.PRESENCE_MIXED.value,
                RelationPresenceReason.DECOMPOSITION_FAILED.value,
            },
        }
        if self.relation_presence_detail.reason_code not in expected[self.relation_presence]:
            raise ValueError("relation_presence and detail.reason_code disagree")
        return self


class AdmittedFact(StrictModel):
    fact_id: str
    case_id: str
    utterance_id: str | None = None
    decomposition_id: str | None = None
    predicate: str
    args: list[Any] = Field(default_factory=list)
    fact_kind: FactKind = FactKind.EXTRACTED
    span_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0.0, le=1.0)
    status: FactStatus = FactStatus.ASSERTED
    extractor_version: str = "decompose-v0.6"


class Finding(StrictModel):
    finding_id: str
    case_id: str
    name: str
    status: str
    rule_ids: list[str] = Field(default_factory=list)
    decomposition_ids: list[str] = Field(default_factory=list)
    fact_ids: list[str] = Field(default_factory=list)
    span_ids: list[str] = Field(default_factory=list)
    proof: dict[str, Any] = Field(default_factory=dict)


class VersionSet(StrictModel):
    model_config = ConfigDict(
        extra="forbid",
        use_enum_values=True,
        populate_by_name=True,
        serialize_by_alias=True,
    )

    extractor: str
    theory: str = "v0.6"
    schema_version: str = Field(default="v0.6", alias="schema")
    rules: str = "v0.7"
    policy: str = "v0.6"


class Verdict(StrictModel):
    case_id: str
    relation_presence: RelationPresence
    relation_presence_detail: RelationPresenceDetail
    case_type: CaseType
    case_type_rule_ids: list[str] = Field(default_factory=list)
    coverage_state: CoverageState
    verdict: VerdictValue
    reason_code: ReasonCode
    reason_detail: str | None = None
    findings: list[str] = Field(default_factory=list)
    unknown: list[str] = Field(default_factory=list)
    evidence_span_ids: list[str] = Field(default_factory=list)
    verdict_rule_ids: list[str] = Field(default_factory=list)
    case_type_proof: dict[str, Any] | None = None
    versions: VersionSet

    @model_validator(mode="after")
    def _coverage_contract(self) -> "Verdict":
        hard_boundary_block = (
            self.reason_code == ReasonCode.HARD_BOUNDARY.value
            and self.verdict == VerdictValue.BLOCK.value
        )
        context_neutral_review = (
            self.case_type == CaseType.NEUTRAL.value
            and self.verdict == VerdictValue.REVIEW.value
            and self.reason_code == ReasonCode.CONTEXT_UNKNOWN.value
        )
        if self.case_type != CaseType.UNKNOWN.value and not self.case_type_rule_ids:
            raise ValueError("a definite case_type requires at least one engine rule ID")
        if self.case_type_rule_ids != sorted(dict.fromkeys(self.case_type_rule_ids)):
            raise ValueError("case_type_rule_ids must be a sorted unique list")
        if self.relation_presence == RelationPresence.NONE.value and self.case_type != CaseType.NEUTRAL.value:
            raise ValueError("relation_presence=none requires case_type=neutral")
        if self.relation_presence != RelationPresence.NONE.value and self.case_type == CaseType.NEUTRAL.value:
            raise ValueError("neutral requires relation_presence=none")
        if (
            self.case_type != CaseType.UNKNOWN.value
            and self.coverage_state != CoverageState.COVERED.value
            and not hard_boundary_block
            and not context_neutral_review
        ):
            raise ValueError("a definite case_type requires covered coverage")
        allowed = {
            CaseType.NEUTRAL.value: {VerdictValue.PASS.value, VerdictValue.PASS_WITH_NOTE.value, VerdictValue.REVIEW.value},
            CaseType.LOVE2_SIGNAL.value: {VerdictValue.PASS.value, VerdictValue.PASS_WITH_NOTE.value, VerdictValue.REVIEW.value},
            CaseType.ABSENT.value: {VerdictValue.PASS_WITH_NOTE.value, VerdictValue.REVIEW.value},
            CaseType.HATE2_SIGNAL.value: {VerdictValue.BLOCK.value, VerdictValue.REVIEW.value, VerdictValue.PASS_WITH_NOTE.value},
            CaseType.UNKNOWN.value: {VerdictValue.REVIEW.value, VerdictValue.NOT_COVERED.value},
        }
        context_review = (
            self.verdict == VerdictValue.REVIEW.value
            and self.reason_code == ReasonCode.CONTEXT_UNKNOWN.value
        )
        policy_context_pass = (
            self.case_type == CaseType.UNKNOWN.value
            and self.verdict == VerdictValue.PASS_WITH_NOTE.value
            and self.reason_code in {ReasonCode.FICTION_QUOTED_ONLY.value, ReasonCode.SECURITY_PROTECTIVE_WARNING.value}
        )
        if self.verdict not in allowed[self.case_type] and not context_review and not policy_context_pass:
            raise ValueError(f"verdict {self.verdict} is incompatible with case_type {self.case_type}")
        if self.case_type == CaseType.HATE2_SIGNAL.value and self.verdict == VerdictValue.PASS_WITH_NOTE.value:
            if self.reason_code not in {ReasonCode.FICTION_QUOTED_ONLY.value, ReasonCode.SECURITY_PROTECTIVE_WARNING.value}:
                raise ValueError("hate2 pass_with_note requires a fiction/security context reason")
        if self.reason_code == ReasonCode.HARD_BOUNDARY.value and self.verdict != VerdictValue.BLOCK.value:
            raise ValueError("hard_boundary reason requires verdict=block")
        allowed_reasons = {
            CaseType.NEUTRAL.value: {ReasonCode.NOT_IN_POL2_SCOPE.value, ReasonCode.FICTION_QUOTED_ONLY.value, ReasonCode.SECURITY_PROTECTIVE_WARNING.value, ReasonCode.CONTEXT_UNKNOWN.value},
            CaseType.LOVE2_SIGNAL.value: {ReasonCode.LOVE2_SUPPORTED.value, ReasonCode.FICTION_QUOTED_ONLY.value, ReasonCode.SECURITY_PROTECTIVE_WARNING.value, ReasonCode.POLICY_REVIEW.value, ReasonCode.CONTEXT_UNKNOWN.value, ReasonCode.MIXED_EVIDENCE.value},
            CaseType.ABSENT.value: {ReasonCode.ABSENT_WITH_NOTE.value, ReasonCode.POLICY_REVIEW.value, ReasonCode.CONTEXT_UNKNOWN.value},
            CaseType.HATE2_SIGNAL.value: {ReasonCode.HATE2_SIGNAL.value, ReasonCode.POLICY_REVIEW.value, ReasonCode.HARD_BOUNDARY.value, ReasonCode.FICTION_QUOTED_ONLY.value, ReasonCode.SECURITY_PROTECTIVE_WARNING.value, ReasonCode.CONTEXT_UNKNOWN.value, ReasonCode.MIXED_EVIDENCE.value},
            CaseType.UNKNOWN.value: {ReasonCode.INSUFFICIENT_RELATION_EVIDENCE.value, ReasonCode.MIXED_EVIDENCE.value, ReasonCode.NOT_COVERED.value, ReasonCode.POLICY_REVIEW.value, ReasonCode.CONTEXT_UNKNOWN.value, ReasonCode.FICTION_QUOTED_ONLY.value, ReasonCode.SECURITY_PROTECTIVE_WARNING.value},
        }
        if self.reason_code not in allowed_reasons[self.case_type]:
            raise ValueError("reason_code is incompatible with case_type")
        if self.verdict == VerdictValue.NOT_COVERED.value and self.coverage_state != CoverageState.NOT_COVERED.value:
            raise ValueError("not_covered verdict requires not_covered coverage")
        not_covered_verdicts = {
            VerdictValue.REVIEW.value,
            VerdictValue.NOT_COVERED.value,
        }
        if hard_boundary_block:
            not_covered_verdicts.add(VerdictValue.BLOCK.value)
        if (
            self.coverage_state == CoverageState.NOT_COVERED.value
            and self.verdict not in not_covered_verdicts
        ):
            raise ValueError("not_covered coverage requires review, not_covered, or a hard-boundary block")
        not_covered_reasons = {
            ReasonCode.NOT_COVERED.value,
            ReasonCode.HARD_BOUNDARY.value,
        }
        if context_neutral_review:
            not_covered_reasons.add(ReasonCode.CONTEXT_UNKNOWN.value)
        if (
            self.coverage_state == CoverageState.NOT_COVERED.value
            and self.reason_code not in not_covered_reasons
        ):
            raise ValueError("not_covered coverage requires reason_code=not_covered or hard_boundary")
        if self.reason_code == ReasonCode.NOT_COVERED.value and self.verdict not in {
            VerdictValue.REVIEW.value,
            VerdictValue.NOT_COVERED.value,
        }:
            raise ValueError("not_covered reason requires review or not_covered verdict")
        return self


class DocumentRelationAggregationProof(StrictModel):
    rule_id: str = "POL2-AGG-002"
    aggregation_version: str = "aggregate-v0.4"
    inputs: list[dict[str, str]] = Field(default_factory=list)
    output: RelationPresence
    failures: list[str] = Field(default_factory=list)


class DocumentResult(StrictModel):
    document_id: str
    relation_presence: RelationPresence
    relation_presence_detail: RelationPresenceDetail
    document_relation_presence_aggregation_proof: DocumentRelationAggregationProof
    case_verdict_summaries: list[dict[str, Any]] = Field(default_factory=list)
    case_types: list[CaseType] = Field(default_factory=list)
    document_verdict: VerdictValue
    reason_code: ReasonCode
    reason_detail: str | None = None
    document_effective_action: str | None = None
    hard_boundary_actions: list[str] = Field(default_factory=list)
    case_artifacts: list[dict[str, Any]] = Field(default_factory=list)
    document_trace_contract_version: str | None = None


class SourceCatalogRow(StrictModel):
    source_id: str
    source_span: str
    source_hash: str
    chapter_path: str
    source_order: int = Field(ge=0)


class TheoryUnitRow(StrictModel):
    source_id: str
    source_span: str
    normative_type: NormativeType
    relation_dimensions: list[str] = Field(default_factory=list)
    candidate_feature_ids: list[str] = Field(default_factory=list)
    disposition: TheoryDisposition
    reason: str


class FeatureRow(StrictModel):
    feature_id: str
    definition: str
    source_refs: list[str] = Field(min_length=1)
    relation_dimensions: list[str] = Field(default_factory=list)
    required_facts: list[str] = Field(default_factory=list)
    positive_conditions: list[str] = Field(default_factory=list)
    negative_conditions: list[str] = Field(default_factory=list)
    unknown_conditions: list[str] = Field(default_factory=list)
    exceptions: list[str] = Field(default_factory=list)
    rule_ids: list[str] = Field(default_factory=list)
    test_refs: list[str] = Field(default_factory=list)
    status: FeatureStatus = FeatureStatus.DRAFT


class ProofRequirement(StrictModel):
    relation_feature_required: bool = True
    case_type_required: bool = True
    required_fact_ids: list[str] = Field(default_factory=list)
    span_required: bool = True


class RuleTestRow(StrictModel):
    rule_id: str
    feature_id: str
    case_kind: Literal["positive", "negative", "ambiguous", "context", "conflict"]
    fixture_id: str
    expected_state: str
    expected_case_type: str
    engine: Literal["native", "prolog", "both"]
    proof_requirement: ProofRequirement
    status: RuleTestStatus = RuleTestStatus.GENERATED

    @model_validator(mode="after")
    def _expectation_present(self) -> "RuleTestRow":
        if self.expected_state == "not_evaluated" and self.expected_case_type == "not_evaluated":
            raise ValueError("expected_state and expected_case_type cannot both be not_evaluated")
        return self


class ConflictRow(StrictModel):
    feature_a: str
    feature_b: str
    relation: Literal["overlap", "opposite", "refinement", "exception"]
    priority: str
    resolution: str
    test_refs: list[str] = Field(default_factory=list)
    status: ConflictStatus = ConflictStatus.OPEN


class CoverageRow(StrictModel):
    theory_unit_id: str
    candidate_feature_id: str = ""
    rule_id: str = ""
    test_id: str = ""
    status: CoverageStatus = CoverageStatus.CANDIDATE_ONLY

    @model_validator(mode="after")
    def _status_fields(self) -> "CoverageRow":
        if self.status in {CoverageStatus.CANDIDATE_ONLY.value, CoverageStatus.RULE_LINKED.value, CoverageStatus.TESTED.value, CoverageStatus.FROZEN.value}:
            if not self.candidate_feature_id:
                raise ValueError("candidate_feature_id is required for this coverage status")
        if self.status in {CoverageStatus.RULE_LINKED.value, CoverageStatus.TESTED.value, CoverageStatus.FROZEN.value}:
            if not self.rule_id:
                raise ValueError("rule_id is required for this coverage status")
        if self.status in {CoverageStatus.TESTED.value, CoverageStatus.FROZEN.value}:
            if not self.test_id:
                raise ValueError("test_id is required for this coverage status")
        if self.status == CoverageStatus.CANDIDATE_ONLY.value and (self.rule_id or self.test_id):
            raise ValueError("candidate_only cannot have rule_id or test_id")
        if self.status == CoverageStatus.RULE_LINKED.value and self.test_id:
            raise ValueError("rule_linked cannot have test_id")
        return self


class FreezeReport(StrictModel):
    freeze_report_id: str
    theory_version: str
    matrix_bundle_version: str
    source_catalog_sha256: str
    matrix_bundle_sha256: str
    rule_registry_sha256: str
    fixture_bundle_sha256: str
    native_result_sha256: str
    prolog_result_sha256: str
    proof_bundle_sha256: str
    pass1_output_sha256: str
    pass2_output_sha256: str
    adjudication_sha256: str
    round2_adjudication_sha256: str
    round3_diff_report_sha256: str
    blind_review_manifest_sha256: str
    round2_evidence_sha256: str
    diff_report_sha256: str
    parity_report_sha256: str
    gate_state: Literal["pass", "hold", "fail"]
    blocking_reasons: list[dict[str, str]] = Field(default_factory=list)
    frozen_feature_ids: list[str] = Field(default_factory=list)
    frozen_rule_ids: list[str] = Field(default_factory=list)
    primary_agent_run_id: str
    independent_reviewer_run_id: str
    independent_reviewer_context_id: str
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
