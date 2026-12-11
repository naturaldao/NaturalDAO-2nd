from __future__ import annotations

import math
import os
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Iterable, Literal, Mapping

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator

from ..io import canonical_json, sha256_text
from ..runtime_assets import default_runtime_root


CONTRACT_VERSION = "6.0.0"
SEGMENTATION_DRAFT_CONTRACT_VERSION = "pol2-v6-segmentation-draft-v1"
DEFAULT_REGISTRY_DIR = default_runtime_root() / "rules" / "v6" / "registry"

DecisionRequestId = Annotated[str, StringConstraints(min_length=1, pattern=r"^dr-[A-Za-z0-9_.:-]+$")]
GovernanceDecisionId = Annotated[str, StringConstraints(min_length=1, pattern=r"^gd-[A-Za-z0-9_.:-]+$")]


class V6Model(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True, frozen=True)


class StrictDraftModel(V6Model):
    # Pydantic strict mode rejects string values for StrEnum members. The draft
    # is instead validated strictly against its JSON Schema before this model.
    model_config = ConfigDict(extra="forbid", use_enum_values=True, frozen=True)


class FactNamespace(StrEnum):
    SHARED = "shared"
    SEGMENTATION = "segmentation"
    DERIVED = "derived"
    DOMAIN_VIEW = "domain_view"
    FEATURE_SUPPORT = "feature_support"
    FEATURE_OUTCOME = "feature_outcome"
    PROOF = "proof"
    EVIDENCE = "evidence"


class FeatureInputSourceLayer(StrEnum):
    SHARED = "shared"
    DERIVED = "derived"
    DOMAIN_VIEW = "domain_view"
    AUXILIARY_DERIVATION = "auxiliary_derivation"
    FEATURE_OUTCOME = "feature_outcome"


class FeatureState(StrEnum):
    PRESENT = "present"
    NOT_PRESENT = "not_present"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class SupportState(StrEnum):
    PRESENT = "present"
    NOT_PRESENT = "not_present"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class TableOutcome(StrEnum):
    PRESENT = "present"
    NOT_PRESENT = "not_present"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"
    NOT_COVERED = "not_covered"


class RuntimeCoverage(StrEnum):
    COVERED = "covered"
    PARTIALLY_COVERED = "partially_covered"
    NOT_COVERED = "not_covered"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"


class TableCoverage(StrEnum):
    DRAFT = "draft"
    PARTIAL = "partial"
    FULL = "full"
    VERIFIED = "verified"
    BLOCKED = "blocked"


class PrincipleCoverage(StrEnum):
    COVERED = "covered"
    PARTIAL = "partial"
    EXTERNAL_POLICY = "external_policy"
    NOT_ASSESSABLE = "not_assessable"
    GAP = "gap"


class ViewStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"
    FAILED = "failed"


class SegmentationBlockKind(StrEnum):
    SENTENCE_GROUP = "sentence_group"
    PARAGRAPH = "paragraph"
    DIALOGUE = "dialogue"
    HEADING = "heading"
    LIST_ITEM = "list_item"
    METADATA = "metadata"
    OTHER = "other"
    UNKNOWN = "unknown"


class FrameKind(StrEnum):
    REAL = "real"
    FICTION = "fiction"
    HYPOTHETICAL = "hypothetical"
    SATIRE = "satire"
    HISTORICAL = "historical"
    SECURITY_EXERCISE = "security_exercise"
    UNKNOWN = "unknown"


class FrameBasis(StrEnum):
    EXPLICIT = "explicit"
    INHERITED = "inherited"
    UNKNOWN = "unknown"


class PresentationMode(StrEnum):
    DIRECT_QUOTE = "direct_quote"
    NESTED_QUOTE = "nested_quote"
    REPORTED = "reported"
    PARAPHRASE = "paraphrase"
    NONE = "none"
    UNKNOWN = "unknown"


class AssertionStatus(StrEnum):
    ASSERTED = "asserted"
    DENIED = "denied"
    REPORTED = "reported"
    QUOTED = "quoted"
    HYPOTHETICAL = "hypothetical"
    UNKNOWN = "unknown"


class SpeakerResolution(StrEnum):
    EXPLICIT = "explicit"
    INHERITED = "inherited"
    HOST_METADATA = "host_metadata"
    PRONOUN_UNRESOLVED = "pronoun_unresolved"
    UNKNOWN = "unknown"


class AddresseeResolution(StrEnum):
    EXPLICIT = "explicit"
    INHERITED = "inherited"
    NOT_STATED = "not_stated"
    UNKNOWN = "unknown"


class UtteranceKind(StrEnum):
    OWN_SPEECH = "own_speech"
    DIRECT_QUOTE = "direct_quote"
    REPORTED_SPEECH = "reported_speech"
    NARRATIVE = "narrative"
    WRITTEN_RECORD = "written_record"
    METADATA = "metadata"
    OTHER = "other"
    UNKNOWN = "unknown"


class SpeakerEndorsement(StrEnum):
    ENDORSED = "endorsed"
    QUOTED_ONLY = "quoted_only"
    REPORTED_ONLY = "reported_only"
    UNKNOWN = "unknown"


class DiscourseRelationType(StrEnum):
    SAME_REFERENT = "same_referent"
    SAME_DISCOURSE_THREAD = "same_discourse_thread"
    ELABORATION = "elaboration"
    CONDITION_CONSEQUENCE_CANDIDATE = "condition_consequence_candidate"
    CONTRAST = "contrast"
    CORRECTION_OF = "correction_of"
    REPAIR_TOPIC_LINK = "repair_topic_link"
    NEGATION_SCOPE = "negation_scope"
    QUOTE_OF = "quote_of"
    REPORTED_CONTENT_OF = "reported_content_of"
    FRAME_APPLIES_TO = "frame_applies_to"
    TOPIC_SHIFT = "topic_shift"
    NO_RELATION = "no_relation"
    OTHER = "other"
    UNKNOWN = "unknown"


class DiscourseDirection(StrEnum):
    FORWARD = "forward"
    BACKWARD = "backward"
    BIDIRECTIONAL = "bidirectional"
    UNKNOWN = "unknown"


class DiscourseCueType(StrEnum):
    LEXICAL = "lexical"
    PUNCTUATION = "punctuation"
    LAYOUT = "layout"
    IMPLICIT = "implicit"
    UNKNOWN = "unknown"


class DiscourseRoleType(StrEnum):
    STATEMENT = "statement"
    CONDITION = "condition"
    CONSEQUENCE = "consequence"
    ELABORATION = "elaboration"
    CONTRAST = "contrast"
    REPAIR_TOPIC = "repair_topic"
    TOPIC_MARKER = "topic_marker"
    QUOTE_CONTENT = "quote_content"
    ATTRIBUTION = "attribution"
    OTHER = "other"
    UNKNOWN = "unknown"


class MentionKind(StrEnum):
    PERSON = "person"
    GROUP = "group"
    ORGANIZATION = "organization"
    COMMUNITY = "community"
    AI = "ai"
    RESOURCE = "resource"
    UNKNOWN = "unknown"


class AudienceScope(StrEnum):
    PRIVATE = "private"
    GROUP = "group"
    COMMUNITY = "community"
    PUBLIC = "public"
    GLOBAL = "global"
    UNKNOWN = "unknown"


class WindowMergeStatus(StrEnum):
    ACCEPTED = "accepted"
    MERGED = "merged"
    REVIEW = "review"
    REJECTED = "rejected"


class DomainViewId(StrEnum):
    RELATIONSHIPS = "relationships"
    HARM_RIGHTS = "harm_rights"
    INFLUENCES = "influences"
    GOVERNANCE = "governance"
    AI_ROLES = "ai_roles"
    PRODUCTIONS = "productions"
    ECOLOGIES = "ecologies"
    REPAIRS = "repairs"
    POSITIVE_CONNECTIONS = "positive_connections"


class EmptySetValue(StrEnum):
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"
    EXPLICIT_CUSTOM = "explicit_custom"


class AggregationModeName(StrEnum):
    ANY_PRESENT = "any_present"
    ALL_PRESENT = "all_present"
    ANY_VIOLATION = "any_violation"
    EXPLICIT_CUSTOM = "explicit_custom"


class ConflictCondition(StrEnum):
    ONLY_NOT_APPLICABLE = "only_not_applicable"
    SINGLE_NON_CONFLICTING_STATE = "single_non_conflicting_state"
    PRESENT_AND_NOT_PRESENT = "present_and_not_present"
    PRESENT_AND_UNKNOWN = "present_and_unknown"
    NOT_PRESENT_AND_UNKNOWN = "not_present_and_unknown"
    NOT_APPLICABLE_AND_OTHER_STATE = "not_applicable_and_other_state"
    MULTIPLE_ROWS_SAME_STATE = "multiple_rows_same_state"
    MULTIPLE_ROWS_DIFFERENT_STATES = "multiple_rows_different_states"
    NO_SUPPORT_IN_DOMAIN = "no_support_in_domain"
    OUT_OF_DOMAIN = "out_of_domain"


class ConflictAction(StrEnum):
    OUTPUT_STATE = "output_state"
    PASSTHROUGH_STATE = "passthrough_state"


class EvaluationScopeKind(StrEnum):
    CLAIM = "claim"
    EVENT = "event"
    RELATIONSHIP = "relationship"
    DECISION = "decision"
    ENTITY = "entity"
    PRODUCTION = "production"
    ECOLOGY = "ecology"
    CASE = "case"
    DOCUMENT = "document"
    DOCUMENT_SET = "document_set"


class FactRef(V6Model):
    fact_namespace: FactNamespace
    fact_id: str = Field(min_length=1)
    object_ref: str = Field(min_length=1)
    schema_version: str = Field(min_length=1)


class ExpressionOperator(StrEnum):
    AND = "and"
    OR = "or"
    NOT = "not"
    EQ = "eq"
    NEQ = "neq"
    IN = "in"
    GT = "gt"
    GTE = "gte"
    LT = "lt"
    LTE = "lte"
    EXISTS = "exists"
    ABSENT = "absent"
    MEMBER = "member"
    COUNT_EQ = "count_eq"
    COUNT_GE = "count_ge"
    COUNT_LE = "count_le"
    SAME_SCOPE = "same_scope"
    RELATION_EXISTS = "relation_exists"
    TIME_BEFORE = "time_before"
    TIME_AFTER = "time_after"


ScalarValue = str | int | float | bool | None


class ExpressionAST(V6Model):
    op: ExpressionOperator
    args: list["ExpressionAST"] = Field(default_factory=list)
    fact: str | None = None
    value: ScalarValue | list[ScalarValue] | None = None
    threshold: int | None = Field(default=None, ge=0)


class FeatureInputFact(V6Model):
    fact_id: str = Field(min_length=1)
    selector: str = Field(min_length=1)
    source_layer: FeatureInputSourceLayer
    type: Literal["enum", "string", "integer", "number", "object_ref", "object", "member_set", "boolean"]
    cardinality: Literal["one", "zero_or_one", "one_or_more", "zero_or_more"]
    quantifier: Literal["exists", "all", "count_ge", "count_eq", "none", "explicit_custom"]
    required: bool
    missing_policy: Literal["unknown", "not_applicable", "review", "explicit_custom"]
    conflict_policy: Literal["to_unknown", "priority", "explicit_custom"]
    evidence_threshold: str = Field(min_length=1)
    known_at_gate: Literal["evidence_cutoff"]
    source_object_refs: list[FactRef]
    allowed_values: list[str] | None
    selection_predicate: ExpressionAST | None = None
    count_threshold: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _quantifier_threshold_contract(self) -> "FeatureInputFact":
        if self.quantifier in {"count_ge", "count_eq"} and self.count_threshold is None:
            raise ValueError("count quantifiers require count_threshold")
        if (
            self.quantifier in {"count_ge", "count_eq"}
            and self.cardinality != "one_or_more"
            and self.type not in {"integer", "number"}
        ):
            raise ValueError("count quantifiers require one_or_more cardinality")
        if self.quantifier not in {"count_ge", "count_eq"}:
            if self.count_threshold is not None:
                raise ValueError("count_threshold is only valid for count quantifiers")
        return self

    def fact_namespace(self, mapping: dict[str, str]) -> str:
        return mapping[self.source_layer]


class PermissionScope(V6Model):
    permission_scope_id: str = Field(min_length=1)
    actions: list[str]
    resources: list[FactRef]
    purposes: list[str]
    audiences: list[FactRef]
    contexts: list[str]
    limits: list[dict[str, Any]]
    exclusions: list[FactRef]
    conditions: list[FactRef]
    closure: Literal["closed", "open", "unknown"]
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]]
    evidence_slots: list[str] | None = None


class SpanRef(V6Model):
    span_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    excerpt: str
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _range(self) -> "SpanRef":
        if self.end <= self.start:
            raise ValueError("span end must be greater than start")
        return self


class SemanticSegment(V6Model):
    segment_id: str
    case_id: str
    document_id: str
    ordinal: int = Field(ge=0)
    source_span_id: str
    source_span: SpanRef
    span_sha256: str
    block_kind: SegmentationBlockKind
    discourse_roles: list[dict[str, Any]]
    analysis_group_id: str | None
    context_id: str
    utterance_ids: list[str]
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]

    segment_slot: str | None = None
    context_slot: str | None = None
    utterance_slots: list[str] | None = None
    field_evidence: dict[str, list[str]] | None = None
    confidence: float | None = None
    unknown_refs: list[str] | None = None


class SegmentContext(V6Model):
    context_id: str
    parent_context_id: str | None
    covers_segment_ids: list[str]
    anchor_span_refs: list[str]
    frame: FrameKind
    frame_basis: FrameBasis
    presentation_mode: PresentationMode
    assertion_status: AssertionStatus
    audience_scope: AudienceScope
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]

    context_slot: str | None = None
    parent_context_slot: str | None = None
    covers_segment_slots: list[str] | None = None
    field_evidence: dict[str, list[str]] | None = None
    confidence: float | None = None
    unknown_refs: list[str] | None = None


class DiscourseRelation(V6Model):
    relation_id: str
    from_fact_ref: FactRef
    to_fact_ref: FactRef
    relation_type: DiscourseRelationType
    direction: DiscourseDirection
    cue_type: DiscourseCueType
    relation_scope_span_refs: list[str]
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]

    discourse_relation_slot: str | None = None
    from_ref: dict[str, Any] | None = None
    to_ref: dict[str, Any] | None = None
    field_evidence: dict[str, list[str]] | None = None
    confidence: float | None = None
    unknown_refs: list[str] | None = None


class DraftMention(StrictDraftModel):
    mention_slot: str
    segment_slot: str
    source_span: "DraftSourceSpan"
    label: str
    kind_hint: MentionKind
    field_evidence: dict[str, list[str]]


class Mention(V6Model):
    mention_id: str
    segment_id: str
    source_span: SpanRef
    label: str
    kind_hint: MentionKind
    field_evidence: dict[str, list[str]]


class V6Utterance(V6Model):
    utterance_id: str
    segment_id: str
    context_id: str
    source_span_ids: list[str]
    speaker_entity_ref: FactRef | None
    addressee_entity_refs: list[FactRef]
    utterance_kind: UtteranceKind
    parent_utterance_id: str | None
    presentation_mode: PresentationMode
    reported_content_span_ids: list[str]
    frame: FrameKind
    frame_parent_context_ref: str | None
    assertion_status: AssertionStatus
    speaker_endorsement: SpeakerEndorsement
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]

    speaker_mention_slot: str | None = None
    addressee_mention_slots: list[str] | None = None
    parent_utterance_slot: str | None = None
    reported_content_span_refs: list[str] | None = None
    evidence_slots: list[str] | None = None
    field_evidence: dict[str, list[str]] | None = None
    confidence: float | None = None
    unknown_refs: list[str] | None = None


class SegmentationCoverage(V6Model):
    span_partition_ok: bool
    non_whitespace_covered: bool
    overlap_span_ids: list[str]
    content_gap_spans: list[SpanRef]
    unbound_quote_span_ids: list[str]
    future_evidence_refs: list[str]


class SemanticSegmentationSnapshot(V6Model):
    segmentation_id: str
    status: Literal["complete", "partial", "unknown", "failed"]
    case_id: str
    document_id: str
    decision_request_id: str
    decision_time: datetime
    evidence_cutoff: datetime
    source_sha256: str
    segments: list[SemanticSegment]
    contexts: list[SegmentContext]
    utterances: list[V6Utterance]
    discourse_relations: list[DiscourseRelation]
    mentions: list[Mention]
    window_merge_ledger: list["WindowMergeLedger"]
    coverage: SegmentationCoverage
    review_flags: list[str]
    excluded_future_refs: list[str]
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    segmentation_fingerprint: str

    schema_version: str | None = None
    prompt_version: str | None = None
    prompt_sha256: str | None = None
    model_profile: str | None = None
    input_sha256: str | None = None
    raw_model_output_sha256: str | None = None
    normalized_output_sha256: str | None = None
    created_at: datetime | None = None
    provenance: dict[str, Any] | None = None


class SegmentationWindow(V6Model):
    window_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    overlap_prior_window_ids: list[str]


class WindowOverlap(V6Model):
    previous_window_id: str
    next_window_id: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class WindowMergeLedger(V6Model):
    window_id: str
    global_start: int = Field(ge=0)
    global_end: int = Field(gt=0)
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    overlap_prior_window_ids: list[str]
    accepted_segment_ids: list[str]
    duplicate_segment_ids: list[str]
    conflict_object_ids: list[str]
    review_flags: list[str]
    status: WindowMergeStatus

    @model_validator(mode="after")
    def _window_range(self) -> "WindowMergeLedger":
        if self.global_end <= self.global_start:
            raise ValueError("window ledger end must be after start")
        return self


class SegmentationBoundaryHintInput(V6Model):
    kind: Literal["paragraph", "sentence_candidate", "quote", "heading", "list_item", "line"]
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class SegmentationContextHints(V6Model):
    default_frame: FrameKind
    default_assertion_status: AssertionStatus
    speaker_mention: str | None
    addressee_mentions: list[str]
    audience_scope: AudienceScope
    structural_context: str | None


class PriorContextManifest(V6Model):
    segment_ref: str | None
    utterance_ref: str | None
    context_ref: str | None
    excerpt: str
    span_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    known_at: datetime


class SegmentationInput(V6Model):
    contract_version: str
    segmentation_request_id: str
    window_id: str
    window_start: int = Field(ge=0)
    window_end: int = Field(gt=0)
    window_source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    overlap_prior_window_ids: list[str]
    global_offset_basis: Literal["unicode_codepoint_half_open"]
    case_id: str
    document_id: str
    decision_request_id: str
    decision_time: datetime
    evidence_cutoff: datetime
    source_text: str
    offset_basis: Literal["unicode_codepoint_half_open"]
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_known_at: datetime
    locale: str | None
    boundary_hints: list[SegmentationBoundaryHintInput]
    context_hints: SegmentationContextHints
    prior_context_manifest: list[PriorContextManifest]

    @model_validator(mode="after")
    def _window_contract(self) -> "SegmentationInput":
        if self.window_start < 0 or self.window_end > len(self.source_text):
            raise ValueError("segmentation window is outside source_text")
        if self.window_end <= self.window_start:
            raise ValueError("segmentation window end must be after start")
        window_text = self.source_text[self.window_start : self.window_end]
        if self.window_source_sha256 != raw_span_hash(window_text):
            raise ValueError("window_source_sha256 does not match window text")
        if self.source_sha256 != raw_source_hash(self.source_text):
            raise ValueError("source_sha256 does not match source_text")
        if self.source_known_at > self.evidence_cutoff or self.evidence_cutoff > self.decision_time:
            raise ValueError("segmentation input has future evidence")
        return self


class DraftSourceSpan(StrictDraftModel):
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    excerpt: str


class DraftDiscourseRole(StrictDraftModel):
    role: DiscourseRoleType
    evidence_span_refs: list[str]


class DraftSegment(StrictDraftModel):
    segment_slot: str
    ordinal: int = Field(ge=0)
    source_span: DraftSourceSpan
    block_kind: SegmentationBlockKind
    discourse_roles: list[DraftDiscourseRole]
    context_slot: str
    utterance_slots: list[str]
    field_evidence: dict[str, list[str]]
    confidence: float
    unknown_refs: list[str]


class DraftUtterance(StrictDraftModel):
    utterance_slot: str
    segment_slot: str
    source_span_refs: list[str]
    utterance_kind: UtteranceKind
    speaker_mention_slot: str | None
    speaker_resolution: SpeakerResolution
    addressee_mention_slots: list[str]
    addressee_resolution: AddresseeResolution
    context_slot: str
    parent_utterance_slot: str | None
    presentation_mode: PresentationMode
    reported_content_span_refs: list[str]
    speaker_endorsement: SpeakerEndorsement
    field_evidence: dict[str, list[str]]
    confidence: float
    unknown_refs: list[str]


class DraftContext(StrictDraftModel):
    context_slot: str
    parent_context_slot: str | None
    covers_segment_slots: list[str]
    anchor_span_refs: list[str]
    frame: FrameKind
    frame_basis: FrameBasis
    assertion_status: AssertionStatus
    audience_scope: AudienceScope
    field_evidence: dict[str, list[str]]
    confidence: float
    unknown_refs: list[str]


class DraftFactEndpointKind(StrEnum):
    SEGMENT = "segment"
    UTTERANCE = "utterance"
    MENTION = "mention"


class DraftFactEndpoint(StrictDraftModel):
    kind: DraftFactEndpointKind
    slot: str = Field(min_length=1)


class DraftDiscourseRelation(StrictDraftModel):
    discourse_relation_slot: str
    from_ref: DraftFactEndpoint
    to_ref: DraftFactEndpoint
    relation_type: DiscourseRelationType
    direction: DiscourseDirection
    cue_type: DiscourseCueType
    relation_scope_span_refs: list[str]
    field_evidence: dict[str, list[str]]
    confidence: float
    unknown_refs: list[str]


class DeclaredUnknown(StrictDraftModel):
    unknown_slot: str
    object_ref: str
    path: str
    reason: str
    candidate_refs: list[str]
    review_required: bool


class DeclaredGap(StrictDraftModel):
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    reason: str


class SemanticSegmentationDraft(StrictDraftModel):
    contract_version: Literal[SEGMENTATION_DRAFT_CONTRACT_VERSION]
    case_id: str
    document_id: str
    decision_request_id: str
    segments: list[DraftSegment]
    mentions: list[DraftMention]
    utterances: list[DraftUtterance]
    contexts: list[DraftContext]
    discourse_relations: list[DraftDiscourseRelation]
    declared_unknowns: list[DeclaredUnknown]
    declared_gaps: list[DeclaredGap]


DraftMention.model_rebuild()
SemanticSegmentationSnapshot.model_rebuild()


class DocumentRecord(V6Model):
    document_id: str
    document_kind: str
    utterance_ids: list[str]
    input_source_refs: list[str]
    metadata: dict[str, Any]
    known_at: datetime
    provenance: dict[str, Any]


class DocumentSet(V6Model):
    document_set_id: str
    document_ids: list[str]
    purpose: str
    member_scope: Literal["closed", "open", "unknown"]
    membership_evidence_refs: list[str]
    external_baseline_refs: list[str]
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    provenance: dict[str, Any]


class CorrectionReason(StrEnum):
    OMITTED_RELATION = "omitted_relation"
    WRONG_BOUNDARY = "wrong_boundary"
    UNRESOLVED_ANTECEDENT = "unresolved_antecedent"
    FRAME_CONFLICT = "frame_conflict"
    MISSING_SPEECH_ACT_EVENT = "missing_speech_act_event"
    WRONG_ENTITY_RESOLUTION = "wrong_entity_resolution"
    WRONG_RESOURCE_BINDING = "wrong_resource_binding"
    WRONG_EVENT_DEDUP = "wrong_event_dedup"
    WRONG_CONDITION_LINK = "wrong_condition_link"
    WRONG_OUTCOME_ATTACHMENT = "wrong_outcome_attachment"
    SCHEMA_REFERENCE_CONFLICT = "schema_reference_conflict"
    MISSING_EVENT = "missing_event"
    MISSING_SPEECH_ACT = "missing_speech_act"
    WRONG_PARTICIPANT = "wrong_participant"
    WRONG_SLOT = "wrong_slot"
    INVALID_REFERENCE = "invalid_reference"
    CONFLICT = "conflict"
    OTHER = "other"
    UNKNOWN = "unknown"


class AnalysisPacket(V6Model):
    """The single analysis read boundary shared by contract and runtime."""

    target_segment_refs: list[str]
    discourse_relation_refs: list[str]
    context_chain: list[str]
    antecedent_segment_refs: list[str]
    source_spans: list[str]
    context_only_segment_refs: list[str]

    @model_validator(mode="before")
    @classmethod
    def _runtime_defaults(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            return value
        normalized = dict(value)
        for field_name in (
            "target_segment_refs",
            "discourse_relation_refs",
            "context_chain",
            "antecedent_segment_refs",
            "source_spans",
            "context_only_segment_refs",
        ):
            normalized.setdefault(field_name, [])
        return normalized

    @model_validator(mode="after")
    def _analysis_packet_contract(self) -> "AnalysisPacket":
        for name in (
            "target_segment_refs",
            "context_only_segment_refs",
            "discourse_relation_refs",
            "context_chain",
            "antecedent_segment_refs",
            "source_spans",
        ):
            values = getattr(self, name)
            if len(values) != len(set(values)):
                raise ValueError(f"{name} must not contain duplicates")
        overlap = set(self.target_segment_refs) & set(self.context_only_segment_refs)
        if overlap:
            raise ValueError(
                f"target and context-only segments must be disjoint: {sorted(overlap)}"
            )
        return self


class AnalysisContext(V6Model):
    """Resolvable runtime payload supplied to pass1 after packet selection."""

    packet: AnalysisPacket
    segmentation_id: str
    status: str
    case_id: str
    document_id: str
    decision_request_id: str
    source_sha256: str
    review_flags: list[str] = Field(default_factory=list)
    segments: list[SemanticSegment] = Field(default_factory=list)
    contexts: list[SegmentContext] = Field(default_factory=list)
    utterances: list[V6Utterance] = Field(default_factory=list)
    discourse_relations: list[DiscourseRelation] = Field(default_factory=list)
    mentions: list[Mention] = Field(default_factory=list)
    relation_endpoint_refs: list[str] = Field(default_factory=list)
    parent_utterance_segment_refs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _analysis_context_resolves(self) -> "AnalysisContext":
        segment_ids = {item.segment_id for item in self.segments}
        context_ids = {item.context_id for item in self.contexts}
        relation_ids = {item.relation_id for item in self.discourse_relations}
        utterance_by_id = {item.utterance_id: item for item in self.utterances}
        mention_by_id = {item.mention_id: item for item in self.mentions}
        missing_segments = sorted(
            (
                set(self.packet.target_segment_refs)
                | set(self.packet.context_only_segment_refs)
                | set(self.packet.antecedent_segment_refs)
            )
            - segment_ids
        )
        if missing_segments:
            raise ValueError(
                f"analysis packet segment refs are unresolved: {missing_segments}"
            )
        missing_contexts = sorted(set(self.packet.context_chain) - context_ids)
        if missing_contexts:
            raise ValueError(
                f"analysis packet context refs are unresolved: {missing_contexts}"
            )
        missing_relations = sorted(
            set(self.packet.discourse_relation_refs) - relation_ids
        )
        if missing_relations:
            raise ValueError(
                f"analysis packet relation refs are unresolved: {missing_relations}"
            )

        endpoint_ids: set[str] = set()
        span_ids: set[str] = set()
        for segment in self.segments:
            if segment.context_id and segment.context_id not in context_ids:
                raise ValueError(
                    f"analysis segment context is unresolved: {segment.context_id}"
                )
            for utterance_id in segment.utterance_ids:
                if utterance_id not in utterance_by_id:
                    raise ValueError(
                        "analysis segment utterance is unresolved: "
                        f"{utterance_id}"
                    )
            span_ids.add(segment.source_span_id)
            span_ids.add(segment.source_span.span_id)
        for context in self.contexts:
            if (
                context.parent_context_id is not None
                and context.parent_context_id not in context_ids
            ):
                raise ValueError(
                    "analysis parent context is unresolved: "
                    f"{context.parent_context_id}"
                )
            missing_covered = sorted(
                set(context.covers_segment_ids) - segment_ids
            )
            if missing_covered:
                raise ValueError(
                    f"analysis context segments are unresolved: {missing_covered}"
                )
            span_ids.update(context.anchor_span_refs)
        for utterance in self.utterances:
            if utterance.segment_id not in segment_ids:
                raise ValueError(
                    f"analysis utterance points outside included segments: {utterance.utterance_id}"
                )
            if (
                utterance.parent_utterance_id is not None
                and utterance.parent_utterance_id not in utterance_by_id
            ):
                raise ValueError(
                    "analysis parent utterance is unresolved: "
                    f"{utterance.parent_utterance_id}"
                )
            if utterance.context_id not in context_ids:
                raise ValueError(
                    f"analysis utterance context is unresolved: {utterance.context_id}"
                )
            span_ids.update(utterance.source_span_ids)
            span_ids.update(utterance.reported_content_span_ids)
        for mention in self.mentions:
            if mention.segment_id not in segment_ids:
                raise ValueError(
                    f"analysis mention points outside included segments: {mention.mention_id}"
                )
            span_ids.add(mention.source_span.span_id)
        relation_span_refs: set[str] = set()
        for relation in self.discourse_relations:
            relation_span_refs.update(relation.relation_scope_span_refs)
            endpoint_ids.update(
                {relation.from_fact_ref.object_ref, relation.to_fact_ref.object_ref}
            )
        resolvable_objects = segment_ids | set(utterance_by_id) | set(mention_by_id)
        missing_endpoints = sorted(endpoint_ids - resolvable_objects)
        if missing_endpoints:
            raise ValueError(
                f"analysis relation endpoints are unresolved: {missing_endpoints}"
            )
        missing_relation_spans = sorted(relation_span_refs - span_ids)
        if missing_relation_spans:
            raise ValueError(
                "analysis relation scope spans are unresolved: "
                f"{missing_relation_spans}"
            )
        missing_packet_endpoints = sorted(
            set(self.relation_endpoint_refs) - endpoint_ids
        )
        if missing_packet_endpoints:
            raise ValueError(
                "analysis packet relation endpoints are unresolved: "
                f"{missing_packet_endpoints}"
            )
        missing_parent_segments = sorted(
            set(self.parent_utterance_segment_refs) - segment_ids
        )
        if missing_parent_segments:
            raise ValueError(
                "analysis parent utterance segments are unresolved: "
                f"{missing_parent_segments}"
            )
        missing_spans = sorted(set(self.packet.source_spans) - span_ids)
        if missing_spans:
            raise ValueError(
                f"analysis packet source spans are unresolved: {missing_spans}"
            )
        return self


class SegmentationCorrectionRequest(V6Model):
    request_id: str = Field(min_length=1)
    requested_segment_refs: list[str] = Field(min_length=1)
    proposed_relation_type: str | None
    evidence_span_refs: list[str] = Field(min_length=1)
    reason: CorrectionReason

    @model_validator(mode="before")
    @classmethod
    def _optional_relation_type(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            return value
        normalized = dict(value)
        normalized.setdefault("proposed_relation_type", None)
        return normalized

    @model_validator(mode="after")
    def _segmentation_reason(self) -> "SegmentationCorrectionRequest":
        allowed = {
            CorrectionReason.OMITTED_RELATION,
            CorrectionReason.WRONG_BOUNDARY,
            CorrectionReason.UNRESOLVED_ANTECEDENT,
            CorrectionReason.FRAME_CONFLICT,
            CorrectionReason.OTHER,
            CorrectionReason.UNKNOWN,
        }
        if self.reason not in allowed:
            raise ValueError(
                f"correction reason {self.reason} is not valid for segmentation requests"
            )
        if len(self.requested_segment_refs) != len(
            set(self.requested_segment_refs)
        ):
            raise ValueError("requested_segment_refs must be unique")
        if len(self.evidence_span_refs) != len(set(self.evidence_span_refs)):
            raise ValueError("evidence_span_refs must be unique")
        return self


class StructureCorrectionRequest(V6Model):
    request_id: str = Field(min_length=1)
    error_object_refs: list[str] = Field(min_length=1)
    proposed_correction: dict[str, Any]
    evidence_refs: list[str] = Field(min_length=1)
    reason: CorrectionReason
    required_recompute_stages: list[str] = Field(min_length=1)
    affected_snapshot_refs: list[str]

    @model_validator(mode="before")
    @classmethod
    def _runtime_defaults(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            return value
        normalized = dict(value)
        normalized.setdefault("affected_snapshot_refs", [])
        return normalized

    @model_validator(mode="after")
    def _structure_reason(self) -> "StructureCorrectionRequest":
        allowed = {
            CorrectionReason.MISSING_SPEECH_ACT_EVENT,
            CorrectionReason.WRONG_ENTITY_RESOLUTION,
            CorrectionReason.WRONG_RESOURCE_BINDING,
            CorrectionReason.WRONG_EVENT_DEDUP,
            CorrectionReason.WRONG_CONDITION_LINK,
            CorrectionReason.WRONG_OUTCOME_ATTACHMENT,
            CorrectionReason.SCHEMA_REFERENCE_CONFLICT,
            CorrectionReason.MISSING_EVENT,
            CorrectionReason.MISSING_SPEECH_ACT,
            CorrectionReason.WRONG_PARTICIPANT,
            CorrectionReason.WRONG_SLOT,
            CorrectionReason.INVALID_REFERENCE,
            CorrectionReason.CONFLICT,
            CorrectionReason.OTHER,
            CorrectionReason.UNKNOWN,
        }
        if self.reason not in allowed:
            raise ValueError(
                f"correction reason {self.reason} is not valid for structure requests"
            )
        aliases = {
            "observation_pass1": "pass1",
            "observation_pass2": "pass2",
            "pass1_observation": "pass1",
            "pass2_observation": "pass2",
            "observation_normalization": "normalization",
        }
        normalized_stages = [
            aliases.get(str(stage), str(stage))
            for stage in self.required_recompute_stages
        ]
        object.__setattr__(
            self, "required_recompute_stages", normalized_stages
        )
        stages = {
            "pass1",
            "normalization",
            "pass2",
            "projection",
            "feature_evaluation",
            "proof",
            "coverage",
            "document_summary",
        }
        unknown = set(normalized_stages) - stages
        if unknown:
            raise ValueError(f"unknown recompute stages: {sorted(unknown)}")
        if not self.proposed_correction:
            raise ValueError("proposed_correction must not be empty")
        return self


class CorrectionRequest(V6Model):
    request_kind: Literal["segmentation", "structure"]
    request: SegmentationCorrectionRequest | StructureCorrectionRequest

    @model_validator(mode="after")
    def _request_kind_matches(self) -> "CorrectionRequest":
        expected = {
            "segmentation": SegmentationCorrectionRequest,
            "structure": StructureCorrectionRequest,
        }
        if not isinstance(self.request, expected[self.request_kind]):
            raise ValueError(
                f"correction request kind {self.request_kind!r} does not match its payload"
            )
        return self

    def fingerprint(self) -> str:
        return canonical_hash(self.model_dump(mode="json"))


class StructureCorrectionReason(StrEnum):
    MISSING_EVENT = "missing_event"
    MISSING_SPEECH_ACT = "missing_speech_act"
    WRONG_PARTICIPANT = "wrong_participant"
    WRONG_SLOT = "wrong_slot"
    INVALID_REFERENCE = "invalid_reference"
    CONFLICT = "conflict"
    OTHER = "other"
    UNKNOWN = "unknown"


class RecomputeStage(StrEnum):
    SEGMENTATION = "segmentation"
    PASS1 = "pass1"
    NORMALIZATION = "normalization"
    PASS2 = "pass2"
    PROJECTION = "projection"
    FEATURE_EVALUATION = "feature_evaluation"
    PROOF = "proof"
    COVERAGE = "coverage"
    DOCUMENT_SUMMARY = "document_summary"


class StructureCorrectionPlan(V6Model):
    request_id: str
    original_snapshot_id: str
    original_snapshot_fingerprint: str
    write_mode: Literal["new_immutable_snapshot"]
    new_snapshot_id: str
    new_snapshot_version: str
    new_snapshot_fingerprint: str
    recompute_stages: list[RecomputeStage]
    affected_object_refs: list[str]
    preserved_snapshot_refs: list[str]


class SegmentationCorrectionPlan(V6Model):
    schema_version: Literal["pol2-v6-segmentation-correction-plan-v1"] = (
        "pol2-v6-segmentation-correction-plan-v1"
    )
    request_id: str = Field(min_length=1)
    original_snapshot_id: str = Field(min_length=1)
    original_snapshot_fingerprint: str = Field(min_length=1)
    new_snapshot_id: str | None = None
    new_snapshot_fingerprint: str | None = None
    write_mode: Literal["new_immutable_snapshot"] = "new_immutable_snapshot"
    reason: CorrectionReason
    requested_segment_refs: list[str] = Field(min_length=1)
    proposed_relation_type: str | None = None
    evidence_span_refs: list[str] = Field(min_length=1)
    target_span_ranges: list[tuple[int, int, str]] = Field(default_factory=list)
    original_segment_span_ranges: list[tuple[str, int, int]] = Field(
        default_factory=list
    )
    original_relation_keys: list[tuple[str, str, str]] = Field(default_factory=list)
    affected_object_refs: list[str] = Field(min_length=1)
    affected_snapshot_refs: list[str] = Field(min_length=1)
    recompute_stages: list[RecomputeStage] = Field(min_length=1)
    verification_status: Literal["pending", "passed", "failed"] = "pending"
    verification_issues: list[str] = Field(default_factory=list)
    plan_fingerprint: str = ""

    @model_validator(mode="after")
    def _segmentation_plan_contract(self) -> "SegmentationCorrectionPlan":
        if self.original_snapshot_id not in self.affected_snapshot_refs:
            raise ValueError(
                "original snapshot must be listed in affected_snapshot_refs"
            )
        expected = canonical_hash(
            self.model_dump(mode="json", exclude={"plan_fingerprint"})
        )
        if self.plan_fingerprint and self.plan_fingerprint != expected:
            raise ValueError("segmentation correction plan fingerprint is invalid")
        object.__setattr__(self, "plan_fingerprint", expected)
        return self


class CaseVerdict(V6Model):
    case_ref: str = Field(min_length=1)
    feature_case_outcome_refs: list[str]
    verdict: str = Field(min_length=1)
    reason_codes: list[str]
    reason_refs: list[str]
    feature_evaluation_bundle_ref: str = Field(min_length=1)
    feature_case_proof_ref: str = Field(min_length=1)


class DocumentSummary(V6Model):
    document_id: str
    document_set_id: str | None
    case_refs: list[str]
    case_verdicts: list[CaseVerdict]
    feature_evaluation_bundle_refs: list[str]
    case_proof_refs: list[str]
    relation_summaries: list[dict[str, Any]]
    verdict: str
    reason_codes: list[str]
    reason_refs: list[str]
    decision_time: datetime
    evidence_cutoff: datetime
    versions: dict[str, str]
    summary_fingerprint: str


class DomainFactEnvelope(V6Model):
    fact_id: str = Field(min_length=1)
    view_id: DomainViewId
    view_status: ViewStatus
    fact_fingerprint: str = Field(min_length=1)
    source_object_refs: list[FactRef]
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    effective_at: datetime | None
    payload: dict[str, Any]
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]]
    confidence: float


class DomainViewContainer(V6Model):
    view_id: DomainViewId
    view_status: ViewStatus
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    source_object_refs: list[FactRef]
    facts: list[DomainFactEnvelope]
    unknown_refs: list[str]
    evidence_refs: list[str]
    projection_fingerprint: str = Field(min_length=1)


class DerivedDomainViews(V6Model):
    relationships: DomainViewContainer
    harm_rights: DomainViewContainer
    influences: DomainViewContainer
    governance: DomainViewContainer
    ai_roles: DomainViewContainer
    productions: DomainViewContainer
    ecologies: DomainViewContainer
    repairs: DomainViewContainer
    positive_connections: DomainViewContainer

    @model_validator(mode="after")
    def _view_identity_and_fact_resolution(self) -> "DerivedDomainViews":
        expected = {view_id.value for view_id in DomainViewId}
        seen_fact_ids: set[str] = set()
        for view_id in expected:
            container = getattr(self, view_id)
            if container.view_id != view_id:
                raise ValueError(
                    f"domain view container field {view_id!r} has view_id {container.view_id!r}"
                )
            for fact in container.facts:
                if fact.view_id != view_id:
                    raise ValueError(
                        f"domain fact {fact.fact_id!r} references {fact.view_id!r} "
                        f"inside container {view_id!r}"
                    )
                if fact.fact_id in seen_fact_ids:
                    raise ValueError(f"duplicate domain fact ID: {fact.fact_id!r}")
                seen_fact_ids.add(fact.fact_id)
        return self


class EvaluationScope(V6Model):
    evaluation_scope_kind: EvaluationScopeKind
    evaluation_scope_id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    document_ids: list[str] = Field(default_factory=list)
    document_set_id: str | None = None

    @model_validator(mode="after")
    def _document_set_identity(self) -> "EvaluationScope":
        if self.evaluation_scope_kind == EvaluationScopeKind.DOCUMENT_SET.value:
            if not self.document_set_id:
                raise ValueError("document_set EvaluationScope requires document_set_id")
            if not self.document_ids:
                raise ValueError("document_set EvaluationScope requires document_ids")
        return self


class CanonicalNameEntry(V6Model):
    canonical_name: str = Field(min_length=1)
    canonical_field: str = Field(min_length=1)
    purpose: str = Field(min_length=1)
    legacy_aliases: list[str] = Field(default_factory=list)


class ObjectContract(V6Model):
    required_fields: list[str] = Field(min_length=1)
    optional_fields: list[str] = Field(default_factory=list)
    owners: dict[str, list[str] | str]
    conditional_requirements: list["ConditionalRequirement"] = Field(default_factory=list)

    @property
    def all_fields(self) -> set[str]:
        return set(self.required_fields) | set(self.optional_fields)

    def owner_for(self, field: str) -> str | None:
        matches: list[str] = []
        for owner, fields in self.owners.items():
            if fields == "all" and field in self.all_fields:
                matches.append(owner)
            elif isinstance(fields, list) and field in fields:
                matches.append(owner)
        if len(matches) > 1:
            raise ValueError(f"field {field!r} has multiple owners: {matches}")
        return matches[0] if matches else None


class ConditionalRequirement(V6Model):
    when_field: str = Field(min_length=1)
    equals: str = Field(min_length=1)
    required_fields: list[str] = Field(min_length=1)


class EnumContract(V6Model):
    values: list[str] = Field(min_length=1)
    note: str | None = None


class SourceLayerContract(V6Model):
    values: list[str] = Field(min_length=1)
    fact_ref_namespace_map: dict[str, str]


class ContractRegistry(V6Model):
    schema_version: str
    contract_version: str
    status: str
    canonical_names: dict[str, CanonicalNameEntry]
    forbidden_machine_fields: list[str]
    fact_ref_namespaces: list[str]
    feature_input_source_layers: SourceLayerContract
    object_contracts: dict[str, ObjectContract]
    enums: dict[str, EnumContract]
    time_contract: dict[str, Any]
    core_invariants: dict[str, bool]
    version_policy: dict[str, bool]

    def enum_values(self, name: str) -> tuple[str, ...]:
        return tuple(self.enums[name].values)


class SupportStateDimension(V6Model):
    values: list[SupportState]
    note: str | None = None


class TableOutcomeDimension(V6Model):
    values: list[TableOutcome]
    note: str | None = None


class FeatureStateDimension(V6Model):
    values: list[FeatureState]
    note: str | None = None


class RuntimeCoverageDimension(V6Model):
    values: list[RuntimeCoverage]
    note: str | None = None


class ReviewRequiredDimension(V6Model):
    type: Literal["boolean"]
    note: str | None = None


class StatusDimensions(V6Model):
    support_state: SupportStateDimension
    table_outcome: TableOutcomeDimension
    feature_state: FeatureStateDimension
    runtime_coverage: RuntimeCoverageDimension
    review_required: ReviewRequiredDimension


class TableCoverageDimension(V6Model):
    values: list[TableCoverage]
    scope: Literal["decision_table_implementation"]


class RuntimeCoverageNameDimension(V6Model):
    values: list[RuntimeCoverage]
    scope: Literal["single_feature_evaluation"]


class PrincipleCoverageDimension(V6Model):
    values: list[PrincipleCoverage]
    scope: Literal["theory_principle_ledger"]


class CoverageNames(V6Model):
    table_coverage: TableCoverageDimension
    runtime_coverage: RuntimeCoverageNameDimension
    principle_coverage: PrincipleCoverageDimension


class OutcomeMapping(V6Model):
    support_state: SupportState | None
    support_generated: StrictBool
    feature_state: FeatureState
    review_required: StrictBool | None
    review_policy_id: str | None
    review_reason_policy_id: str | None = None
    runtime_coverage: RuntimeCoverage


class ConflictRule(V6Model):
    condition: ConflictCondition
    action: ConflictAction
    state: TableOutcome | None
    review_required: StrictBool
    review_policy_id: str | None
    preserve_all_row_ids: StrictBool = False
    create_support: StrictBool | None = None


class ConflictPolicy(V6Model):
    policy_id: Literal["fixed-v1"]
    evaluation: Literal["all_matching_rows_are_evaluated"]
    priority_affects_semantics: StrictBool
    rules: list[ConflictRule]


class AggregationModeRule(V6Model):
    precedence: list[SupportState] | None = None
    empty_set: EmptySetValue | None = None
    valence: Literal["negative_violation"] | None = None
    requires_complete_truth_table: StrictBool = False
    requires_empty_set_rule: StrictBool = False


class CrossScopeAggregationPolicy(V6Model):
    filter_order: list[
        Literal[
            "remove_not_applicable_scopes",
            "exclude_not_covered_scopes_from_truth_aggregation",
            "aggregate_applicable_scope_outcomes",
        ]
    ]
    modes: dict[AggregationModeName, AggregationModeRule]


class EmptySetPolicy(V6Model):
    allowed_values: list[EmptySetValue]
    default: EmptySetValue


class ViewStatusPolicy(V6Model):
    values: list[ViewStatus]
    severity_order: list[ViewStatus]
    fact_to_support: dict[
        ViewStatus,
        Literal[
            "usable",
            "usable_when_consumed_fields_complete",
            "does_not_change_feature_to_not_present",
            "dependent_support_unknown",
            "dependent_support_review",
        ],
    ]


class TimeViolationPolicy(V6Model):
    support_state: SupportState
    review_required: StrictBool
    runtime_coverage: RuntimeCoverage
    record: Literal["excluded_future_refs"]


class TimeGatePolicy(V6Model):
    required_relationship: Literal["evidence_cutoff <= decision_time"]
    visible_fact_rule: Literal["known_at <= evidence_cutoff"]
    truth_rule: Literal["truth_known_at <= evidence_cutoff <= decision_time"]
    truth_evaluation_rule: Literal[
        "truth_evaluated_at <= decision_time when supported or contradicted is used"
    ]
    ordering: Literal["truth_known_at <= evidence_cutoff <= decision_time"]
    on_violation: TimeViolationPolicy


class MissingFactRule(V6Model):
    default_state: Literal["unknown", "partial_context", "review"]
    may_use_not_present: StrictBool
    review_required: StrictBool


class MissingFactPolicy(V6Model):
    required_fact: MissingFactRule
    optional_fact: MissingFactRule


class ReviewPolicy(V6Model):
    review_required: StrictBool
    blocking: StrictBool


class UnknownReviewReason(StrEnum):
    MISSING_REQUIRED_FACT = "missing_required_fact"
    CONFLICT = "conflict"
    SCHEMA_OR_REFERENCE_FAILURE = "schema_or_reference_failure"
    NON_DECISIVE_UNKNOWN = "non_decisive_unknown"
    OPTIONAL_SOURCE_MISSING = "optional_source_missing"


class UnknownReviewDecision(V6Model):
    review_required: StrictBool
    blocking: StrictBool
    runtime_coverage: RuntimeCoverage


class UnknownReviewPolicy(V6Model):
    policy_id: Literal["unknown_review_v1"]
    default_reason: UnknownReviewReason
    decisions: dict[UnknownReviewReason, UnknownReviewDecision]


class StatusMapping(V6Model):
    schema_version: str
    contract_version: str
    status: str
    dimensions: StatusDimensions
    table_outcome_mapping: dict[str, OutcomeMapping]
    same_scope_conflict: ConflictPolicy
    cross_scope_aggregation: CrossScopeAggregationPolicy
    empty_set_policy: EmptySetPolicy
    view_status: ViewStatusPolicy
    coverage_names: CoverageNames
    time_gate: TimeGatePolicy
    missing_fact: MissingFactPolicy
    forbidden_shortcuts: list[str]
    review_policies: dict[str, ReviewPolicy]
    unknown_review: UnknownReviewPolicy


class ErrorCodeEntry(V6Model):
    severity: str
    default_disposition: str
    description: str


class ErrorCodeRegistry(V6Model):
    schema_version: str
    contract_version: str
    status: str
    severities: dict[str, list[str]]
    default_dispositions: dict[str, list[str]]
    codes: dict[str, dict[str, ErrorCodeEntry]]


class TheoryAnchor(V6Model):
    source_id: str
    chapter_path: str
    stable_anchor: str
    quote: str | None
    quote_sha256: str | None
    status: Literal["pending_quote_verification", "verified"]
    source_file: str | None = None


class TheorySourceCatalog(V6Model):
    schema_version: str
    catalog_id: str
    contract_version: str
    status: str
    source_document: dict[str, Any]
    allowed_quote_statuses: list[str]
    anchors: list[TheoryAnchor]
    not_assessable: list[dict[str, str]]


class ContractArtifact(V6Model):
    artifact_id: str
    design_object: str
    artifact_kind: Literal["json_schema", "yaml_registry", "markdown_spec"]
    artifact_path: str
    nested_path: str
    generation_stage: str
    acceptance_gate: str
    status: Literal["defined", "skeleton", "pending_generation"]


class ContractArtifactRegistry(V6Model):
    schema_version: str
    registry_id: str
    contract_version: str
    status: str
    artifacts: list[ContractArtifact] = Field(min_length=1)


class ContractBundle(V6Model):
    contract_registry: ContractRegistry
    status_mapping: StatusMapping
    errors: ErrorCodeRegistry
    theory_catalog: TheorySourceCatalog
    artifacts: ContractArtifactRegistry


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader: yaml.SafeLoader, node: yaml.Node, deep: bool = False) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in mapping:
            raise ValueError(f"duplicate YAML key: {key!r}")
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def _registry_dir(path: str | Path | None = None) -> Path:
    configured = path or os.environ.get("POL2_V6_REGISTRY_DIR") or DEFAULT_REGISTRY_DIR
    registry_dir = Path(configured)
    if not registry_dir.exists():
        raise FileNotFoundError(f"v6 registry directory does not exist: {registry_dir}")
    return registry_dir


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.load(handle, Loader=_UniqueKeyLoader)
    if not isinstance(data, dict):
        raise ValueError(f"registry document must be a mapping: {path}")
    return data


def load_contract_registry(path: str | Path | None = None) -> ContractRegistry:
    registry_dir = path if path is not None and Path(path).is_dir() else _registry_dir(path)
    return ContractRegistry.model_validate(_load_yaml(Path(registry_dir) / "contract_registry.yaml"))


def load_status_mapping(path: str | Path | None = None) -> StatusMapping:
    registry_dir = path if path is not None and Path(path).is_dir() else _registry_dir(path)
    return StatusMapping.model_validate(_load_yaml(Path(registry_dir) / "status_mapping.yaml"))


def load_error_codes(path: str | Path | None = None) -> ErrorCodeRegistry:
    registry_dir = path if path is not None and Path(path).is_dir() else _registry_dir(path)
    return ErrorCodeRegistry.model_validate(_load_yaml(Path(registry_dir) / "error_codes.yaml"))


def load_theory_catalog(path: str | Path | None = None) -> TheorySourceCatalog:
    registry_dir = path if path is not None and Path(path).is_dir() else _registry_dir(path)
    return TheorySourceCatalog.model_validate(_load_yaml(Path(registry_dir) / "theory_source_catalog.yaml"))


def load_contract_artifacts(path: str | Path | None = None) -> ContractArtifactRegistry:
    registry_dir = path if path is not None and Path(path).is_dir() else _registry_dir(path)
    return ContractArtifactRegistry.model_validate(
        _load_yaml(Path(registry_dir) / "contract_artifacts.yaml")
    )


def _validate_contract_bundle(bundle: ContractBundle) -> None:
    registry = bundle.contract_registry
    status = bundle.status_mapping
    errors = bundle.errors
    theory = bundle.theory_catalog
    artifacts = bundle.artifacts

    required_names = {
        "observation_snapshot",
        "permission_scope",
        "evaluation_scope",
        "evaluation_scope_id_selector",
        "decision_request_id",
        "governance_decision_id",
        "content_polarity",
        "feature_valence",
        "fact_ref",
        "semantic_segmentation_snapshot",
        "scope_evidence_manifest",
        "feature_evaluation_bundle",
        "feature_proof",
        "feature_case_proof",
    }
    if set(registry.canonical_names) != required_names:
        missing = sorted(required_names - set(registry.canonical_names))
        extra = sorted(set(registry.canonical_names) - required_names)
        raise ValueError(f"canonical name mismatch missing={missing} extra={extra}")

    forbidden = set(registry.forbidden_machine_fields)
    if len(registry.forbidden_machine_fields) != len(forbidden):
        raise ValueError("forbidden machine fields must be unique")
    if len(registry.fact_ref_namespaces) != len(set(registry.fact_ref_namespaces)):
        raise ValueError("fact ref namespaces must be unique")
    source_layers = registry.feature_input_source_layers
    expected_source_layers = {
        "shared",
        "derived",
        "domain_view",
        "auxiliary_derivation",
        "feature_outcome",
    }
    if set(source_layers.values) != expected_source_layers:
        raise ValueError("feature input source layer enum mismatch")
    if set(source_layers.fact_ref_namespace_map) != expected_source_layers:
        raise ValueError("feature input source layer mapping is incomplete")
    if "auxiliary_derivation" in registry.fact_ref_namespaces:
        raise ValueError("auxiliary_derivation belongs to source_layer, not FactRef namespace")
    if set(registry.fact_ref_namespaces) != {
        "shared",
        "segmentation",
        "derived",
        "domain_view",
        "feature_support",
        "feature_outcome",
        "proof",
        "evidence",
    }:
        raise ValueError("fact ref namespace enum mismatch")
    if any(namespace not in registry.fact_ref_namespaces for namespace in source_layers.fact_ref_namespace_map.values()):
        raise ValueError("source layer maps to an unknown FactRef namespace")
    canonical_fields = {item.canonical_field for item in registry.canonical_names.values()}
    overlap = sorted(forbidden & canonical_fields)
    if overlap:
        raise ValueError(f"canonical fields overlap forbidden aliases: {overlap}")

    for enum_name, enum in registry.enums.items():
        if len(enum.values) != len(set(enum.values)):
            raise ValueError(f"enum {enum_name} contains duplicate values")

    allowed_owners = {"host", "pass0_model", "pass1_model", "pass2_model", "program", "external_evidence"}
    for object_name, contract in registry.object_contracts.items():
        if len(contract.required_fields) != len(set(contract.required_fields)):
            raise ValueError(f"duplicate required field in {object_name}")
        if len(contract.optional_fields) != len(set(contract.optional_fields)):
            raise ValueError(f"duplicate optional field in {object_name}")
        overlap_required_optional = set(contract.required_fields) & set(contract.optional_fields)
        if overlap_required_optional:
            raise ValueError(
                f"required/optional overlap in {object_name}: {sorted(overlap_required_optional)}"
            )
        unknown_owners = sorted(set(contract.owners) - allowed_owners)
        if unknown_owners:
            raise ValueError(f"unknown ownership in {object_name}: {unknown_owners}")
        seen: dict[str, str] = {}
        for owner, fields in contract.owners.items():
            if fields == "all":
                    assigned = sorted(contract.all_fields)
            else:
                assigned = list(fields)
            for field in assigned:
                if field not in contract.all_fields:
                    raise ValueError(
                        f"owner field {object_name}.{field} is not in required or optional fields"
                    )
                if field in seen:
                    raise ValueError(f"field {object_name}.{field} assigned twice: {seen[field]} and {owner}")
                seen[field] = owner
        missing = [field for field in sorted(contract.all_fields) if field not in seen]
        if missing:
            raise ValueError(f"fields without ownership in {object_name}: {missing}")
        for conditional in contract.conditional_requirements:
            if conditional.when_field not in contract.all_fields:
                raise ValueError(
                    f"conditional field {object_name}.{conditional.when_field} is not declared"
                )
            undeclared = set(conditional.required_fields) - contract.all_fields
            if undeclared:
                raise ValueError(
                    f"conditional fields not declared in {object_name}: {sorted(undeclared)}"
                )
        if {"fact_namespace", "source_layer"}.issubset(contract.required_fields):
            raise ValueError(f"{object_name} mixes FactRef namespace with feature source_layer")

    if set(status.dimensions.table_outcome.values) != set(registry.enum_values("table_outcome")):
        raise ValueError("table outcome enum mismatch")
    if set(status.dimensions.feature_state.values) != set(registry.enum_values("feature_state")):
        raise ValueError("feature state enum mismatch")
    if set(status.dimensions.runtime_coverage.values) != set(registry.enum_values("runtime_coverage")):
        raise ValueError("runtime coverage enum mismatch")
    if set(status.dimensions.support_state.values) != set(registry.enum_values("support_state")):
        raise ValueError("support state enum mismatch")
    if status.dimensions.review_required.type != "boolean":
        raise ValueError("review_required must be declared as an independent boolean gate")
    if "not_covered" in status.dimensions.support_state.values:
        raise ValueError("not_covered cannot be a support_state")
    if set(status.coverage_names.table_coverage.values) != set(registry.enum_values("table_coverage")):
        raise ValueError("table coverage enum mismatch")
    if set(status.coverage_names.runtime_coverage.values) != set(registry.enum_values("runtime_coverage")):
        raise ValueError("runtime coverage name mismatch")
    if set(status.coverage_names.principle_coverage.values) != set(registry.enum_values("principle_coverage")):
        raise ValueError("principle coverage enum mismatch")

    if set(status.table_outcome_mapping) != set(registry.enum_values("table_outcome")):
        raise ValueError("table outcome mapping is incomplete")
    not_covered = status.table_outcome_mapping["not_covered"]
    if not_covered.feature_state != "unknown" or not_covered.runtime_coverage != "not_covered":
        raise ValueError("not_covered must map to feature_state=unknown and runtime_coverage=not_covered")
    if not_covered.support_generated:
        raise ValueError("not_covered must not generate feature support")
    for outcome_name, mapping in status.table_outcome_mapping.items():
        if mapping.support_state is None and mapping.support_generated:
            raise ValueError(f"{outcome_name} cannot generate support without a support state")
        if mapping.support_state is not None and not mapping.support_generated:
            raise ValueError(f"{outcome_name} has support state but does not generate support")
        if mapping.review_required is None:
            if mapping.review_policy_id is not None:
                raise ValueError(f"{outcome_name} cannot have both reason policy and fixed review policy")
            if mapping.review_reason_policy_id != status.unknown_review.policy_id:
                raise ValueError(f"{outcome_name} lacks unknown review reason policy")
        elif mapping.review_reason_policy_id is not None:
            raise ValueError(f"{outcome_name} fixed review_required cannot use reason policy")
        if mapping.review_policy_id is not None:
            if mapping.review_policy_id not in status.review_policies:
                raise ValueError(f"unknown review policy: {mapping.review_policy_id}")
            if status.review_policies[mapping.review_policy_id].review_required != mapping.review_required:
                raise ValueError(f"review policy mismatch for table outcome {outcome_name}")
        elif mapping.review_required:
            raise ValueError(f"review_required requires a policy reference: {outcome_name}")
    for rule in status.same_scope_conflict.rules:
        if rule.review_policy_id is not None:
            policy = status.review_policies.get(rule.review_policy_id)
            if policy is None:
                raise ValueError(f"unknown conflict review policy: {rule.review_policy_id}")
            if policy.review_required != rule.review_required:
                raise ValueError("conflict rule review policy mismatch")
        elif rule.review_required:
            raise ValueError("conflict rule review_required requires a policy reference")

    aggregation_modes = {"any_present", "all_present", "any_violation", "explicit_custom"}
    if set(status.cross_scope_aggregation.modes) != aggregation_modes:
        raise ValueError("cross-scope aggregation modes are incomplete")
    for mode_name, rule in status.cross_scope_aggregation.modes.items():
        if rule.empty_set is not None and rule.empty_set not in status.empty_set_policy.allowed_values:
            raise ValueError(f"{mode_name} uses an empty-set value outside policy")
        if mode_name == "explicit_custom" and not (
            rule.requires_complete_truth_table and rule.requires_empty_set_rule
        ):
            raise ValueError("explicit_custom aggregation must require truth table and empty-set rule")
    if status.empty_set_policy.default not in status.empty_set_policy.allowed_values:
        raise ValueError("default empty-set policy is not allowed")

    view_values = set(status.view_status.values)
    severity_values = set(status.view_status.severity_order)
    if view_values != set(registry.enum_values("view_status")) or severity_values != view_values:
        raise ValueError("view status enum or severity order is invalid")
    if set(status.view_status.fact_to_support) != view_values:
        raise ValueError("view status propagation is incomplete")

    if status.time_gate.required_relationship != "evidence_cutoff <= decision_time":
        raise ValueError("time gate relationship is invalid")
    violation = status.time_gate.on_violation
    if violation.support_state != "unknown" or violation.review_required is not True:
        raise ValueError("time violation must output unknown and require review")
    if violation.runtime_coverage != "unknown" or violation.record != "excluded_future_refs":
        raise ValueError("time violation coverage or record policy is invalid")

    if status.missing_fact.required_fact.default_state != "unknown":
        raise ValueError("required missing fact must default to unknown")
    if status.missing_fact.required_fact.may_use_not_present:
        raise ValueError("required missing fact cannot use not_present")
    if not status.missing_fact.required_fact.review_required:
        raise ValueError("required missing fact must require review")
    if status.missing_fact.optional_fact.may_use_not_present:
        raise ValueError("optional missing fact cannot use not_present")

    unknown = status.unknown_review
    expected_unknown_reasons = {
        "missing_required_fact",
        "conflict",
        "schema_or_reference_failure",
        "non_decisive_unknown",
        "optional_source_missing",
    }
    if set(unknown.decisions) != expected_unknown_reasons:
        raise ValueError("unknown review policy is incomplete")
    if unknown.default_reason != "non_decisive_unknown":
        raise ValueError("unknown review default reason must be non_decisive_unknown")
    if unknown.decisions["non_decisive_unknown"].review_required:
        raise ValueError("non-decisive unknown must not require review")
    for reason in ("missing_required_fact", "conflict", "schema_or_reference_failure"):
        if not unknown.decisions[reason].review_required:
            raise ValueError(f"{reason} must require review")
    if unknown.decisions["optional_source_missing"].review_required:
        raise ValueError("optional source missing must not require review")

    required_time_fields = {
        "truth_known_at",
        "truth_evaluated_at",
        "evidence_cutoff",
        "decision_time",
    }
    if not required_time_fields.issubset(set(registry.time_contract["required_fields"])):
        raise ValueError("time contract is missing truth or cutoff fields")
    invariants = set(registry.time_contract["invariants"])
    if "truth_known_at_lte_evidence_cutoff" not in invariants:
        raise ValueError("truth_known_at gate is not frozen")
    if "evidence_cutoff_lte_decision_time" not in invariants:
        raise ValueError("evidence cutoff gate is not frozen")
    if status.time_gate.truth_rule != "truth_known_at <= evidence_cutoff <= decision_time":
        raise ValueError("status mapping truth time gate is not frozen")

    required_error_categories = {
        "schema",
        "reference",
        "enum",
        "time",
        "evidence",
        "canonical_id",
        "segmentation",
        "projection",
        "registry",
        "rule",
        "proof",
        "coverage",
        "review",
        "fingerprint",
    }
    if not required_error_categories.issubset(errors.codes):
        raise ValueError("one or more required error categories are missing")
    all_codes: list[str] = []
    for codes in errors.codes.values():
        all_codes.extend(codes)
    if len(all_codes) != len(set(all_codes)):
        raise ValueError("error codes must be globally unique")
    if set(errors.default_dispositions["values"]) != set(registry.enum_values("disposition")):
        raise ValueError("error disposition enum does not match the contract registry")
    if set(errors.severities["values"]) != set(registry.enum_values("severity")):
        raise ValueError("error severity enum does not match the contract registry")
    for code_codes in errors.codes.values():
        for entry in code_codes.values():
            if entry.severity not in registry.enum_values("severity"):
                raise ValueError(f"invalid error severity: {entry.severity}")
            if entry.default_disposition not in registry.enum_values("disposition"):
                raise ValueError(f"invalid error disposition: {entry.default_disposition}")

    anchor_ids = [anchor.source_id for anchor in theory.anchors]
    if len(anchor_ids) != len(set(anchor_ids)):
        raise ValueError("theory source anchors must be unique")
    for anchor in theory.anchors:
        if anchor.status not in theory.allowed_quote_statuses:
            raise ValueError(f"invalid theory anchor status: {anchor.source_id}")
        if anchor.status == "verified" and (not anchor.quote or not anchor.quote_sha256):
            raise ValueError(f"verified theory anchor lacks quote: {anchor.source_id}")
        if anchor.status == "pending_quote_verification" and anchor.quote is not None:
            raise ValueError(f"pending theory anchor must not invent a quote: {anchor.source_id}")

    artifact_ids = [artifact.artifact_id for artifact in artifacts.artifacts]
    if len(artifact_ids) != len(set(artifact_ids)):
        raise ValueError("contract artifact IDs must be unique")
    allowed_stages = {
        "G0", "G1A", "G2A", "G2B", "G3A", "G3B", "G4", "G5", "G6", "G7", "G8", "G9"
    }
    for artifact in artifacts.artifacts:
        if artifact.generation_stage not in allowed_stages:
            raise ValueError(f"invalid artifact generation stage: {artifact.generation_stage}")
        if artifact.acceptance_gate not in allowed_stages:
            raise ValueError(f"invalid artifact acceptance gate: {artifact.acceptance_gate}")
        if not artifact.artifact_path or not artifact.nested_path:
            raise ValueError(f"artifact lacks path: {artifact.artifact_id}")
        if artifact.generation_stage == "G0" and artifact.status != "defined":
            raise ValueError(f"G0 artifact is not generated: {artifact.artifact_id}")
        if artifact.status == "defined":
            artifact_path = default_runtime_root() / artifact.artifact_path
            if not artifact_path.exists():
                raise ValueError(f"defined artifact path does not exist: {artifact.artifact_path}")
    required_objects = {
        "segmentation_input",
        "window_merge_ledger",
        "semantic_segmentation_snapshot",
        "semantic_segment",
        "segment_context",
        "discourse_relation",
        "utterance",
        "mention",
        "analysis_packet",
        "segmentation_correction_request",
        "structure_correction_request",
        "document",
        "document_set",
        "observation_pass1",
        "observation_pass2",
        "observation_snapshot",
        "derived_domain_views",
        "feature_manifest",
        "feature_input_contract",
        "fact_dictionary",
        "fact_dictionary_entry",
        "projection_field_rule",
        "decision_table",
        "expression_ast",
        "scope_evidence_manifest",
        "feature_proof",
        "feature_case_proof",
        "feature_evaluation_bundle",
        "coverage",
        "document_summary",
    }
    missing_objects = required_objects - {artifact.design_object for artifact in artifacts.artifacts}
    if missing_objects:
        raise ValueError(f"contract artifact map is missing objects: {sorted(missing_objects)}")


def load_contract_bundle(path: str | Path | None = None) -> ContractBundle:
    registry_dir = path if path is not None and Path(path).is_dir() else _registry_dir(path)
    bundle = ContractBundle(
        contract_registry=load_contract_registry(registry_dir),
        status_mapping=load_status_mapping(registry_dir),
        errors=load_error_codes(registry_dir),
        theory_catalog=load_theory_catalog(registry_dir),
        artifacts=load_contract_artifacts(registry_dir),
    )
    _validate_contract_bundle(bundle)
    return bundle


class FrozenDict(dict):
    def __init__(self, value: Mapping[str, Any] | None = None) -> None:
        dict.__init__(self, value or {})

    def _immutable(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("snapshot mappings are immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable
    __ior__ = _immutable


class FrozenList(list):
    def __init__(self, value: Iterable[Any] | None = None) -> None:
        list.__init__(self, value or [])

    def _immutable(self, *args: Any, **kwargs: Any) -> None:
        raise TypeError("snapshot sequences are immutable")

    __setitem__ = _immutable
    __delitem__ = _immutable
    __iadd__ = _immutable
    __imul__ = _immutable
    append = _immutable
    clear = _immutable
    extend = _immutable
    insert = _immutable
    pop = _immutable
    remove = _immutable
    reverse = _immutable
    sort = _immutable


def _freeze_value(value: Any) -> Any:
    if isinstance(value, BaseModel):
        for field_name in value.__class__.model_fields:
            object.__setattr__(value, field_name, _freeze_value(getattr(value, field_name)))
        return value
    if isinstance(value, dict):
        return FrozenDict({key: _freeze_value(item) for key, item in value.items()})
    if isinstance(value, list):
        return FrozenList([_freeze_value(item) for item in value])
    if isinstance(value, tuple):
        return tuple(_freeze_value(item) for item in value)
    if isinstance(value, set):
        return frozenset(_freeze_value(item) for item in value)
    return value


def deep_freeze_model(model: V6Model) -> V6Model:
    """Return a deep-frozen copy safe for immutable snapshot publication."""

    payload = model.model_dump(mode="python")
    copy_of_model = model.__class__.model_validate(payload)
    return _freeze_value(copy_of_model)


def normalize_text(value: str) -> str:
    return unicodedata.normalize("NFC", value)


def normalize_payload(value: Any) -> Any:
    if isinstance(value, str):
        return normalize_text(value)
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("NaN and Infinity are forbidden in canonical hashes")
        return {"$number": _normalized_decimal(Decimal(str(value)))}
    if isinstance(value, Decimal):
        return {"$number": _normalized_decimal(value)}
    if isinstance(value, list):
        return [normalize_payload(item) for item in value]
    if isinstance(value, tuple):
        return [normalize_payload(item) for item in value]
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            normalized_key = normalize_text(key) if isinstance(key, str) else key
            if normalized_key == "$number":
                raise ValueError("reserved canonical key '$number' is forbidden in business payloads")
            if normalized_key in normalized:
                raise ValueError(f"NFC normalization creates duplicate key: {normalized_key!r}")
            normalized[normalized_key] = normalize_payload(item)
        return normalized
    return value


def _normalized_decimal(value: Decimal) -> str:
    if not value.is_finite():
        raise ValueError("NaN and Infinity are forbidden in canonical hashes")
    try:
        normalized = value.normalize()
    except InvalidOperation as exc:
        raise ValueError("invalid decimal value") from exc
    if normalized == 0:
        return "0"
    return format(normalized, "f")


def canonical_hash(payload: Any) -> str:
    return sha256_text(canonical_json(normalize_payload(payload)))


def raw_source_hash(text: str) -> str:
    """Hash raw source bytes without Unicode normalization."""

    if not isinstance(text, str):
        raise TypeError("raw source must be a string")
    return sha256_text(text)


def raw_span_hash(text: str) -> str:
    """Hash a raw source span without Unicode normalization."""

    return raw_source_hash(text)


def validate_evidence_window(*, evidence_cutoff: datetime, decision_time: datetime) -> None:
    if evidence_cutoff > decision_time:
        raise ValueError("evidence_cutoff must not be later than decision_time")


def validate_visible_fact(*, known_at: datetime, evidence_cutoff: datetime) -> None:
    if known_at > evidence_cutoff:
        raise ValueError("known_at must not be later than evidence_cutoff")


def validate_truth_time(
    *,
    truth_known_at: datetime,
    evidence_cutoff: datetime,
    decision_time: datetime,
    truth_evaluated_at: datetime | None = None,
) -> None:
    if truth_known_at > evidence_cutoff:
        raise ValueError("truth_known_at must not be later than evidence_cutoff")
    validate_evidence_window(evidence_cutoff=evidence_cutoff, decision_time=decision_time)
    if truth_evaluated_at is not None and truth_evaluated_at > decision_time:
        raise ValueError("truth_evaluated_at must not be later than decision_time")
