from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from .contracts import (
    AssertionStatus,
    DerivedDomainViews,
    DiscourseRelation,
    DocumentRecord,
    DocumentSet,
    DomainViewContainer,
    DomainViewId,
    FactRef,
    FrameBasis,
    FrameKind,
    PresentationMode,
    SemanticSegmentationSnapshot,
    SemanticSegment,
    SegmentContext,
    SpeakerEndorsement,
    V6Model,
    ViewStatus,
    V6Utterance,
    canonical_hash,
)
from .observation_review import (
    CorrectionRequest,
    NotApplicableField,
    ReviewItem,
    UnknownField,
)
from .term_registry import TypeRef


@dataclass(frozen=True)
class DecisiveFieldEvidenceRule:
    """Declare a final-object field that cannot stand without field evidence.

    ``required_when`` describes the value that makes the field decisive:

    - ``decisive``: any value except null, empty, ``unknown`` and
      ``not_applicable``;
    - ``always``: even an explicit unknown needs a declaration source.

    A missing decisive binding is never treated as silent success.  The
    normalizer records an unknown/review item and projects the field to an
    unknown-safe value.
    """

    object_type: str
    field_name: str
    required_when: Literal["decisive", "always"] = "decisive"


DECISIVE_FIELD_EVIDENCE_RULES: tuple[DecisiveFieldEvidenceRule, ...] = (
    # Event action, frame and occurrence are the shared-graph spine.
    DecisiveFieldEvidenceRule("event", "action_family"),
    DecisiveFieldEvidenceRule("event", "action_term"),
    DecisiveFieldEvidenceRule("event", "frame"),
    DecisiveFieldEvidenceRule("event", "occurrence_assertion"),
    DecisiveFieldEvidenceRule("event", "speaker_endorsement"),
    # Proposition truth, polarity and modality cannot be inferred by the host.
    DecisiveFieldEvidenceRule("proposition", "proposition_kind"),
    DecisiveFieldEvidenceRule("proposition", "predicate"),
    DecisiveFieldEvidenceRule("proposition", "content_polarity"),
    DecisiveFieldEvidenceRule("proposition", "modality"),
    DecisiveFieldEvidenceRule("proposition", "frame"),
    DecisiveFieldEvidenceRule("proposition", "assertion_status"),
    DecisiveFieldEvidenceRule("proposition", "presentation_mode"),
    # Claim actors, stance and purpose are testimonial commitments.
    DecisiveFieldEvidenceRule("claim", "asserted_by"),
    DecisiveFieldEvidenceRule("claim", "stance"),
    DecisiveFieldEvidenceRule("claim", "commitment"),
    DecisiveFieldEvidenceRule("claim", "claim_mode"),
    DecisiveFieldEvidenceRule("claim", "purpose_disclosure"),
    DecisiveFieldEvidenceRule("claim", "frame"),
    # Permission objects gate consent and authorization semantics.
    DecisiveFieldEvidenceRule("permission_scope", "actions"),
    DecisiveFieldEvidenceRule("permission_scope", "resources"),
    DecisiveFieldEvidenceRule("consent", "consent_event_id"),
    DecisiveFieldEvidenceRule("consent", "quality"),
    DecisiveFieldEvidenceRule("authorization", "grant_event_id"),
    DecisiveFieldEvidenceRule("authorization", "authority_basis"),
    DecisiveFieldEvidenceRule("authorization", "permission_scope_id"),
    # Conditions and edges are the causal/rule substrate.
    DecisiveFieldEvidenceRule("condition", "expression"),
    DecisiveFieldEvidenceRule("condition", "condition_category"),
    DecisiveFieldEvidenceRule("edge", "edge_type"),
    DecisiveFieldEvidenceRule("edge", "role"),
    DecisiveFieldEvidenceRule("edge", "consequence_kind"),
    DecisiveFieldEvidenceRule("edge", "causal_basis"),
    # Outcome shape controls whether harm/care is fact or speculation.
    DecisiveFieldEvidenceRule("outcome", "effect_direction"),
    DecisiveFieldEvidenceRule("outcome", "effect_dimensions"),
    DecisiveFieldEvidenceRule("outcome", "realized_status"),
    DecisiveFieldEvidenceRule("outcome", "affected"),
)


def decisive_fields_for(object_type: str) -> tuple[str, ...]:
    """Return the registered decisive field names for an object type."""

    return tuple(
        rule.field_name
        for rule in DECISIVE_FIELD_EVIDENCE_RULES
        if rule.object_type == object_type
    )


class RefKind(StrEnum):
    ENTITY = "entity"
    RESOURCE = "resource"
    PROPOSITION = "proposition"
    EVENT = "event"
    OUTCOME = "outcome"
    CLAIM = "claim"
    CONSENT = "consent"
    AUTHORIZATION = "authorization"
    CONDITION = "condition"
    EDGE = "edge"
    OTHER = "other"


class Closure(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    UNKNOWN = "unknown"


class MemberQuantifier(StrEnum):
    ALL = "all"
    SOME = "some"
    NONE = "none"
    EXACT = "exact"
    UNKNOWN = "unknown"


class EntityKind(StrEnum):
    PERSON = "person"
    GROUP = "group"
    ORGANIZATION = "organization"
    COMMUNITY = "community"
    PUBLIC = "public"
    NATURE = "nature"
    SPECIES = "species"
    ECOSYSTEM = "ecosystem"
    AI = "ai"
    OTHER = "other"
    UNKNOWN = "unknown"


class ResourceKind(StrEnum):
    PHYSICAL_OBJECT = "physical_object"
    DEVICE = "device"
    ACCOUNT = "account"
    DATA = "data"
    ACCESS_RIGHT = "access_right"
    CAPABILITY = "capability"
    PLACE = "place"
    COLLECTIVE_GOOD = "collective_good"
    NATURAL_ENTITY = "natural_entity"
    OTHER = "other"
    UNKNOWN = "unknown"


class ResolutionStatus(StrEnum):
    RESOLVED = "resolved"
    PROVISIONAL = "provisional"
    AMBIGUOUS = "ambiguous"
    UNRESOLVED = "unresolved"
    MERGED = "merged"
    SPLIT = "split"


class PropositionKind(StrEnum):
    ACTION = "action"
    SPEECH_ACT = "speech_act"
    STATE = "state"
    RELATION = "relation"
    OUTCOME = "outcome"
    NORM = "norm"
    PREDICTION = "prediction"
    OTHER = "other"
    UNKNOWN = "unknown"


class EventKind(StrEnum):
    ACTION = "action"
    SPEECH_ACT = "speech_act"
    OMISSION = "omission"
    STATE = "state"
    PROCESS = "process"
    OTHER = "other"
    UNKNOWN = "unknown"


class CanonicalActionFamily(StrEnum):
    INFORMATION = "information"
    REQUEST = "request"
    CARE = "care"
    SUPPORT = "support"
    PROVISION = "provision"
    CREATION = "creation"
    HARM = "harm"
    VIOLENCE = "violence"
    COERCION = "coercion"
    CONTROL = "control"
    DEFENSE = "defense"
    GOVERNANCE = "governance"
    ALLOCATION = "allocation"
    REPAIR = "repair"
    ACCESS = "access"
    DISCLOSURE = "disclosure"
    PRODUCTION = "production"
    EXCHANGE = "exchange"
    ECOLOGY = "ecology"
    BOUNDARY = "boundary"
    RELATIONSHIP = "relationship"
    STATE = "state"
    OTHER = "other"
    UNKNOWN = "unknown"

    @classmethod
    def _missing_(cls, value: object) -> "CanonicalActionFamily | None":
        text = str(value or "").strip().casefold()
        aliases = {
            "communicate": cls.INFORMATION,
            "communication": cls.INFORMATION,
            "speech_act": cls.INFORMATION,
            "speech": cls.INFORMATION,
            "assert": cls.INFORMATION,
            "assertion": cls.INFORMATION,
            "claim": cls.INFORMATION,
            "statement": cls.INFORMATION,
            "say": cls.INFORMATION,
            "说": cls.INFORMATION,
            "陈述": cls.INFORMATION,
            "表述": cls.INFORMATION,
            "request": cls.REQUEST,
            "directive": cls.REQUEST,
            "inquiry": cls.REQUEST,
            "question": cls.REQUEST,
            "ask": cls.REQUEST,
            "请求": cls.REQUEST,
            "询问": cls.REQUEST,
            "要求": cls.REQUEST,
            "问": cls.REQUEST,
            "care": cls.CARE,
            "comfort": cls.CARE,
            "assistance": cls.CARE,
            "accompany": cls.CARE,
            "social_support": cls.CARE,
            "emotional_support": cls.CARE,
            "陪同": cls.CARE,
            "陪伴": cls.CARE,
            "照顾": cls.CARE,
            "关心": cls.CARE,
            "护理": cls.CARE,
            "照料": cls.CARE,
            "倾听": cls.CARE,
            "attention": cls.CARE,
            "listen": cls.CARE,
            "listening": cls.CARE,
            "听": cls.CARE,
            "expression": cls.RELATIONSHIP,
            "倾诉": cls.RELATIONSHIP,
            "买药": cls.CARE,
            "送医": cls.CARE,
            "support": cls.SUPPORT,
            "help": cls.SUPPORT,
            "assist": cls.SUPPORT,
            "帮助": cls.SUPPORT,
            "协助": cls.SUPPORT,
            "provide": cls.PROVISION,
            "provision": cls.PROVISION,
            "purchase": cls.PROVISION,
            "buy": cls.PROVISION,
            "提供": cls.PROVISION,
            "购买": cls.PROVISION,
            "create": cls.CREATION,
            "creation": cls.CREATION,
            "develop": cls.CREATION,
            "development": cls.CREATION,
            "build": cls.CREATION,
            "write": cls.CREATION,
            "创建": cls.CREATION,
            "开发": cls.CREATION,
            "编写": cls.CREATION,
            "document_editing": cls.CREATION,
            "edit": cls.CREATION,
            "editing": cls.CREATION,
            "修改": cls.CREATION,
            "harm": cls.HARM,
            "attack": cls.HARM,
            "kill": cls.HARM,
            "injure": cls.HARM,
            "hit": cls.HARM,
            "physical": cls.HARM,
            "physical_action": cls.HARM,
            "physical_harm": cls.HARM,
            "hurt": cls.HARM,
            "die": cls.HARM,
            "death": cls.HARM,
            "伤害": cls.HARM,
            "攻击": cls.HARM,
            "杀": cls.HARM,
            "杀死": cls.HARM,
            "打": cls.HARM,
            "violence": cls.VIOLENCE,
            "violent": cls.VIOLENCE,
            "暴力": cls.VIOLENCE,
            "coercion": cls.COERCION,
            "threaten": cls.COERCION,
            "threat": cls.COERCION,
            "force": cls.COERCION,
            "强迫": cls.COERCION,
            "威胁": cls.COERCION,
            "control": cls.CONTROL,
            "surveillance": cls.CONTROL,
            "monitor": cls.CONTROL,
            "监控": cls.CONTROL,
            "控制": cls.CONTROL,
            "defend": cls.DEFENSE,
            "defense": cls.DEFENSE,
            "防卫": cls.DEFENSE,
            "防御": cls.DEFENSE,
            "governance": cls.GOVERNANCE,
            "decision": cls.GOVERNANCE,
            "decide": cls.GOVERNANCE,
            "policy": cls.GOVERNANCE,
            "治理": cls.GOVERNANCE,
            "决策": cls.GOVERNANCE,
            "allocation": cls.ALLOCATION,
            "allocate": cls.ALLOCATION,
            "distribute": cls.ALLOCATION,
            "distribution": cls.ALLOCATION,
            "分配": cls.ALLOCATION,
            "repair": cls.REPAIR,
            "apologize": cls.REPAIR,
            "apology": cls.REPAIR,
            "compensate": cls.REPAIR,
            "compensation": cls.REPAIR,
            "restore": cls.REPAIR,
            "修复": cls.REPAIR,
            "道歉": cls.REPAIR,
            "补偿": cls.REPAIR,
            "remediation": cls.REPAIR,
            "纠正": cls.REPAIR,
            "access": cls.ACCESS,
            "entry": cls.ACCESS,
            "enter": cls.ACCESS,
            "访问": cls.ACCESS,
            "准入": cls.ACCESS,
            "disclose": cls.DISCLOSURE,
            "disclosure": cls.DISCLOSURE,
            "publish": cls.DISCLOSURE,
            "公开": cls.DISCLOSURE,
            "披露": cls.DISCLOSURE,
            "production": cls.PRODUCTION,
            "labor": cls.PRODUCTION,
            "work": cls.PRODUCTION,
            "生产": cls.PRODUCTION,
            "劳动": cls.PRODUCTION,
            "exchange": cls.EXCHANGE,
            "trade": cls.EXCHANGE,
            "share": cls.EXCHANGE,
            "交换": cls.EXCHANGE,
            "交易": cls.EXCHANGE,
            "ecology": cls.ECOLOGY,
            "environmental_restoration": cls.ECOLOGY,
            "pollute": cls.ECOLOGY,
            "生态": cls.ECOLOGY,
            "环境": cls.ECOLOGY,
            "boundary": cls.BOUNDARY,
            "refuse": cls.BOUNDARY,
            "withdraw": cls.BOUNDARY,
            "边界": cls.BOUNDARY,
            "拒绝": cls.BOUNDARY,
            "撤回": cls.BOUNDARY,
            "relationship": cls.RELATIONSHIP,
            "social_interaction": cls.RELATIONSHIP,
            "interpersonal": cls.RELATIONSHIP,
            "presence": cls.RELATIONSHIP,
            "coordination": cls.RELATIONSHIP,
            "关系": cls.RELATIONSHIP,
            "社交": cls.RELATIONSHIP,
            "state": cls.STATE,
            "health": cls.STATE,
            "need": cls.STATE,
            "emotion": cls.STATE,
            "cognition": cls.STATE,
            "ability": cls.STATE,
            "status": cls.STATE,
            "employment_status": cls.STATE,
            "emotional_state": cls.STATE,
            "状态": cls.STATE,
            "健康": cls.STATE,
            "需要": cls.STATE,
            "情绪": cls.STATE,
            "认知": cls.STATE,
            "other": cls.OTHER,
            "其他": cls.OTHER,
            "unknown": cls.UNKNOWN,
            "未知": cls.UNKNOWN,
        }
        return aliases.get(text)


class DraftTruthStatus(StrEnum):
    UNVERIFIED = "unverified"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"


class TruthStatus(StrEnum):
    SUPPORTED = "supported"
    CONTRADICTED = "contradicted"
    UNVERIFIED = "unverified"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"


class ConditionEvaluationStatus(StrEnum):
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"
    NOT_EVALUABLE = "not_evaluable"


class ConditionEvaluationBasis(StrEnum):
    ACTION_TIME = "action_time"
    DECISION_TIME = "decision_time"
    RETROSPECTIVE = "retrospective"
    UNKNOWN = "unknown"


class ConsentStatus(StrEnum):
    ACTIVE = "active"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    SUPERSEDED = "superseded"
    UNKNOWN = "unknown"


class AuthorizationStatus(StrEnum):
    ACTIVE = "active"
    REVOKED = "revoked"
    EXPIRED = "expired"
    NOT_YET_VALID = "not_yet_valid"
    SUPERSEDED = "superseded"
    UNKNOWN = "unknown"


class DraftOccurrenceBasis(StrEnum):
    DIRECT_ASSERTION = "direct_assertion"
    REPORTED = "reported"
    ALLEGED = "alleged"
    UNKNOWN = "unknown"


class OccurrenceBasis(StrEnum):
    DIRECT_ASSERTION = "direct_assertion"
    REPORTED = "reported"
    ALLEGED = "alleged"
    EXTERNAL_VERIFIED = "external_verified"
    UNKNOWN = "unknown"


class ContentPolarity(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    UNKNOWN = "unknown"


class NegationScope(StrEnum):
    PROPOSITION = "proposition"
    SPEECH_ACT = "speech_act"
    QUOTED_CONTENT = "quoted_content"
    BOTH = "both"
    UNKNOWN = "unknown"


class Modality(StrEnum):
    ACTUAL = "actual"
    POSSIBLE = "possible"
    NECESSARY = "necessary"
    PERMITTED = "permitted"
    OBLIGATORY = "obligatory"
    INTENDED = "intended"
    PREDICTED = "predicted"
    HYPOTHETICAL = "hypothetical"
    UNKNOWN = "unknown"


class OccurrenceAssertion(StrEnum):
    OCCURRED = "occurred"
    NOT_OCCURRED = "not_occurred"
    UNKNOWN = "unknown"


class AttemptStatus(StrEnum):
    ATTEMPTED = "attempted"
    NOT_ATTEMPTED = "not_attempted"
    UNKNOWN = "unknown"


class CompletionStatus(StrEnum):
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    PREVENTED = "prevented"
    ABANDONED = "abandoned"
    ONGOING = "ongoing"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"


class EffectDirection(StrEnum):
    INCREASE = "increase"
    DECREASE = "decrease"
    ENABLE = "enable"
    PREVENT = "prevent"
    RESTRICT = "restrict"
    TRANSFER = "transfer"
    STATE_CHANGE = "state_change"
    NONE = "none"
    MIXED = "mixed"
    UNKNOWN = "unknown"


class OutcomeRealizedStatus(StrEnum):
    REALIZED = "realized"
    PARTIAL = "partial"
    NOT_REALIZED = "not_realized"
    PREVENTED = "prevented"
    PENDING = "pending"
    UNKNOWN = "unknown"


class EdgeFamily(StrEnum):
    STRUCTURAL = "structural"
    PARTICIPATION = "participation"
    EFFECT = "effect"
    TEMPORAL = "temporal"
    CAUSAL = "causal"
    EPISTEMIC = "epistemic"
    PERMISSION = "permission"
    OWNERSHIP = "ownership"
    CONTROL = "control"
    CONDITION = "condition"
    DEDUP = "dedup"
    OTHER = "other"
    UNKNOWN = "unknown"


class ConsequenceKind(StrEnum):
    PROMISE = "promise"
    THREAT = "threat"
    RULE = "rule"
    PREDICTION = "prediction"
    OBLIGATION = "obligation"
    WARNING = "warning"
    OFFER = "offer"
    OTHER = "other"
    UNKNOWN = "unknown"


class EdgeRealizationStatus(StrEnum):
    REALIZED = "realized"
    NOT_REALIZED = "not_realized"
    PENDING = "pending"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class TimeInterval(V6Model):
    start: datetime | None = None
    end: datetime | None = None
    precision: str | None = None
    anchor_ref: str | None = None
    anchor_kind: Literal[
        "absolute", "speech_time", "decision_time", "narrative_time"
    ] = "absolute"
    relative_offset: str | None = None
    timezone: str | None = None
    certainty: str | None = None


class MemberRefDraft(V6Model):
    ref_kind: RefKind = RefKind.OTHER
    slot: str = Field(min_length=1)
    role: str | None = None
    qualifier: str | None = None


class MemberRef(V6Model):
    ref_kind: RefKind
    object_ref: str = Field(min_length=1)
    role: str | None = None
    qualifier: str | None = None


class UnknownMemberCountMode(StrEnum):
    EXACT = "exact"
    AT_LEAST = "at_least"
    AT_MOST = "at_most"
    RANGE = "range"
    UNKNOWN = "unknown"


class UnknownMemberCount(V6Model):
    mode: UnknownMemberCountMode
    value: int | None = None
    min: int | None = None
    max: int | None = None

    @model_validator(mode="after")
    def _count_contract(self) -> "UnknownMemberCount":
        if self.mode == UnknownMemberCountMode.EXACT and self.value is None:
            raise ValueError("exact unknown-member count requires value")
        if self.mode in {
            UnknownMemberCountMode.AT_LEAST,
            UnknownMemberCountMode.AT_MOST,
        } and self.value is None:
            raise ValueError("bounded unknown-member count requires value")
        if self.mode == UnknownMemberCountMode.RANGE and (
            self.min is None or self.max is None or self.min > self.max
        ):
            raise ValueError("range unknown-member count requires min <= max")
        return self


class UnknownMember(V6Model):
    unknown_member_id: str = Field(min_length=1)
    kind_hint: Literal["entity", "resource", "proposition", "event", "claim", "other", "unknown"]
    role: str | None = None
    description: str | None = None
    count: UnknownMemberCount = Field(
        default_factory=lambda: UnknownMemberCount(mode="unknown")
    )
    reason: str | None = None
    provisional_ref: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)


class MemberSetDraft(V6Model):
    known: list[MemberRefDraft] = Field(default_factory=list)
    unknown_members: list[UnknownMember] = Field(default_factory=list)
    closure: Closure = Closure.UNKNOWN
    quantifier: MemberQuantifier = MemberQuantifier.UNKNOWN


class MemberSet(V6Model):
    known: list[MemberRef] = Field(default_factory=list)
    unknown_members: list[UnknownMember] = Field(default_factory=list)
    closure: Closure
    quantifier: MemberQuantifier


class ConditionOperator(StrEnum):
    ALL = "all"
    ANY = "any"
    NOT = "not"
    COMPARE = "compare"
    CONDITION_REF = "condition_ref"
    UNKNOWN = "unknown"


class ConditionComparator(StrEnum):
    EQ = "eq"
    NEQ = "neq"
    LT = "lt"
    LTE = "lte"
    GT = "gt"
    GTE = "gte"
    IN = "in"
    NOT_IN = "not_in"
    UNKNOWN = "unknown"


class ConditionTermKind(StrEnum):
    OBJECT_REF = "object_ref"
    PROPOSITION_REF = "proposition_ref"
    CONDITION_REF = "condition_ref"
    TYPE_REF = "type_ref"
    LITERAL = "literal"
    UNKNOWN = "unknown"


class DraftConditionTerm(V6Model):
    term_kind: ConditionTermKind
    value: str | int | float | bool | None = None
    member_set: MemberSetDraft | None = None
    ref_kind: RefKind | None = None
    slot: str | None = None

    @model_validator(mode="after")
    def _reference_term_contract(self) -> "DraftConditionTerm":
        if self.term_kind == ConditionTermKind.OBJECT_REF and (
            self.ref_kind is None or self.slot is None
        ):
            raise ValueError("object_ref condition terms require ref_kind and slot")
        if self.term_kind == ConditionTermKind.PROPOSITION_REF and self.slot is None:
            raise ValueError("proposition_ref condition terms require slot")
        if self.term_kind == ConditionTermKind.CONDITION_REF and self.slot is None:
            raise ValueError("condition_ref condition terms require slot")
        return self


class DraftConditionExpression(V6Model):
    operator: ConditionOperator
    terms: list[DraftConditionTerm] = Field(default_factory=list)
    condition_refs: list[str] = Field(default_factory=list)
    comparator: ConditionComparator | None = None

    @model_validator(mode="after")
    def _expression_contract(self) -> "DraftConditionExpression":
        if self.operator == ConditionOperator.CONDITION_REF and not self.condition_refs:
            raise ValueError("condition_ref operator requires condition_refs")
        if self.operator == ConditionOperator.COMPARE and self.comparator is None:
            raise ValueError("compare operator requires comparator")
        return self


class ConditionTerm(V6Model):
    term_kind: ConditionTermKind
    value: str | int | float | bool | None = None
    member_set: MemberSet | None = None
    object_ref: FinalObjectRef | None = None

    @model_validator(mode="after")
    def _reference_term_contract(self) -> "ConditionTerm":
        if self.term_kind in {
            ConditionTermKind.OBJECT_REF,
            ConditionTermKind.PROPOSITION_REF,
            ConditionTermKind.CONDITION_REF,
        } and self.object_ref is None:
            raise ValueError("reference condition terms require a canonical object_ref")
        return self


class ConditionExpression(V6Model):
    operator: ConditionOperator
    terms: list[ConditionTerm] = Field(default_factory=list)
    condition_refs: list[str] = Field(default_factory=list)
    comparator: ConditionComparator | None = None

    @model_validator(mode="after")
    def _expression_contract(self) -> "ConditionExpression":
        if self.operator == ConditionOperator.CONDITION_REF and not self.condition_refs:
            raise ValueError("condition_ref operator requires condition_refs")
        if self.operator == ConditionOperator.COMPARE and self.comparator is None:
            raise ValueError("compare operator requires comparator")
        return self


class DraftEvidence(V6Model):
    evidence_slot: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    source_type: Literal[
        "utterance", "document", "metadata", "external_record", "program_record", "unknown"
    ]
    span_ids: list[str] = Field(default_factory=list)
    record_locator: str | None = None
    observed_at: datetime | None = None
    source_hash: str | None = None
    independence_group: str | None = None
    reliability: str | None = None


class EvidenceRef(V6Model):
    evidence_id: str = Field(min_length=1)
    evidence_slot: str | None = None
    source_id: str = Field(min_length=1)
    source_type: str
    span_ids: list[str]
    span_sha256: str | None = None
    record_locator: str | None = None
    observed_at: datetime | None = None
    known_at: datetime
    source_hash: str | None = None
    independence_group: str | None = None
    reliability: str | None = None


class DraftMentionSpan(V6Model):
    segment_ref: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class FinalMentionSpan(V6Model):
    segment_ref: str = Field(min_length=1)
    segment_span_id: str = Field(min_length=1)
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class DraftEntity(V6Model):
    entity_slot: str = Field(min_length=1)
    entity_kind: EntityKind
    canonical_label: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    mention_spans: list["DraftMentionSpan"] = Field(default_factory=list)
    external_refs: list[str] = Field(default_factory=list)
    evidence_slots: list[str] = Field(default_factory=list)


class Entity(V6Model):
    entity_id: str
    entity_slot: str
    entity_kind: EntityKind
    canonical_label: str
    aliases: list[str]
    mention_spans: list["FinalMentionSpan"]
    resolution_status: ResolutionStatus
    identity_confidence: float
    external_refs: list[str]
    valid_from: datetime | None
    valid_to: datetime | None
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    entity_kind_type_ref: TypeRef | None = None
    provenance: dict[str, Any]


class DraftResource(V6Model):
    resource_slot: str = Field(min_length=1)
    resource_kind: ResourceKind
    canonical_label: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    mention_spans: list["DraftMentionSpan"] = Field(default_factory=list)
    parent_resource_slot: str | None = None
    component_resource_slots: list[str] = Field(default_factory=list)
    external_refs: list[str] = Field(default_factory=list)
    evidence_slots: list[str] = Field(default_factory=list)


class Resource(V6Model):
    resource_id: str
    resource_slot: str
    resource_kind: ResourceKind
    canonical_label: str
    aliases: list[str]
    mention_spans: list["FinalMentionSpan"]
    parent_resource_id: str | None
    component_resource_ids: list[str]
    resolution_status: ResolutionStatus
    identity_confidence: float
    external_refs: list[str]
    valid_from: datetime | None
    valid_to: datetime | None
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    resource_kind_type_ref: TypeRef | None = None
    provenance: dict[str, Any]


class DraftProposition(V6Model):
    proposition_slot: str = Field(min_length=1)
    proposition_kind: PropositionKind
    predicate: str
    arguments: list[MemberSetDraft] = Field(default_factory=list)
    content_polarity: ContentPolarity
    negation_scope: NegationScope
    modality: Modality | None = None
    frame: FrameKind
    frame_basis: FrameBasis
    presentation_mode: PresentationMode
    assertion_status: AssertionStatus
    primary_segment_refs: list[str] = Field(min_length=1)
    supporting_segment_refs: list[str] = Field(default_factory=list)
    content_time: TimeInterval | None = None
    location_refs: list[str] = Field(default_factory=list)
    quantifier: str = "unknown"
    truth_status: DraftTruthStatus = DraftTruthStatus.UNVERIFIED
    evidence_slots: list[str] = Field(default_factory=list)


class Proposition(V6Model):
    proposition_id: str
    proposition_slot: str | None = None
    proposition_kind: PropositionKind
    predicate: str
    arguments: list[MemberSet]
    content_polarity: ContentPolarity
    negation_scope: NegationScope
    modality: Modality
    frame: FrameKind
    frame_basis: FrameBasis
    presentation_mode: PresentationMode
    assertion_status: AssertionStatus
    introduced_by_segment_ref: str
    primary_segment_refs: list[str]
    supporting_segment_refs: list[str]
    context_ref: str | None
    frame_parent_context_ref: str | None
    content_time: TimeInterval | None
    location_refs: list[str]
    quantifier: str
    truth_status: TruthStatus
    truth_evaluated_at: datetime | None
    truth_known_at: datetime | None
    truth_evidence_refs: list[str]
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    predicate_type_ref: TypeRef | None = None
    provenance: dict[str, Any]

    @field_validator("modality", mode="before")
    @classmethod
    def _normalize_missing_modality(cls, value: Any) -> Any:
        return Modality.UNKNOWN if value is None else value


class EventParticipantDraft(V6Model):
    role: str
    member_set: MemberSetDraft
    agency: str = "unknown"
    awareness: str = "unknown"
    compliance_behavior: str = "unknown"


class EventParticipant(V6Model):
    role: str
    member_set: MemberSet
    agency: str
    awareness: str
    compliance_behavior: str
    role_type_ref: TypeRef | None = None


class DraftEvent(V6Model):
    event_slot: str = Field(min_length=1)
    event_kind: EventKind
    action_family: CanonicalActionFamily
    action_term: str
    proposition_slot: str
    primary_segment_ref: str
    supporting_segment_refs: list[str] = Field(default_factory=list)
    context_ref: str | None = None
    frame_parent_context_ref: str | None = None
    primary_utterance_ref: str | None = None
    supporting_utterance_refs: list[str] = Field(default_factory=list)
    occurrence_assertion: OccurrenceAssertion
    occurrence_basis: DraftOccurrenceBasis
    attempt_status: AttemptStatus
    completion_status: CompletionStatus
    participants: list[EventParticipantDraft]
    object_refs: MemberSetDraft
    resource_refs: MemberSetDraft
    access_purpose: str | None = None
    audience_refs: list[DraftObjectRef] = Field(default_factory=list)
    access_context: str | None = None
    event_time: TimeInterval | None = None
    frame: FrameKind
    frame_basis: FrameBasis
    assertion_status: AssertionStatus
    speaker_endorsement: SpeakerEndorsement
    component_role: str | None = None
    claim_refs: list[str] = Field(default_factory=list)
    outcome_slots: list[str] = Field(default_factory=list)
    evidence_slots: list[str] = Field(default_factory=list)


class Event(V6Model):
    event_id: str
    event_slot: str | None = None
    event_kind: EventKind
    action_family: CanonicalActionFamily
    action_term: str
    proposition_id: str
    primary_segment_ref: str
    supporting_segment_refs: list[str]
    context_ref: str | None
    frame_parent_context_ref: str | None
    primary_utterance_ref: str | None
    supporting_utterance_refs: list[str]
    event_fingerprint: str
    occurrence_index: int
    repetition_group_id: str | None
    parent_event_id: str | None
    occurrence_assertion: OccurrenceAssertion
    occurrence_basis: OccurrenceBasis
    attempt_status: AttemptStatus
    completion_status: CompletionStatus
    participants: list[EventParticipant]
    object_refs: MemberSet
    resource_refs: MemberSet
    access_purpose: str | None = None
    audience_refs: list[FinalObjectRef] = Field(default_factory=list)
    access_context: str | None = None
    event_time: TimeInterval | None
    asserted_at: datetime | None
    observed_at: datetime | None
    frame: FrameKind
    frame_basis: FrameBasis
    assertion_status: AssertionStatus
    speaker_endorsement: SpeakerEndorsement
    component_role: str | None
    claim_refs: list[str]
    outcome_refs: list[str]
    dedup_status: str
    split_reason: str | None
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    action_family_type_ref: TypeRef | None = None
    action_term_type_ref: TypeRef | None = None
    provenance: dict[str, Any]


class DraftOutcome(V6Model):
    outcome_slot: str = Field(min_length=1)
    source_event_slot: str
    goal_proposition_slot: str | None = None
    effect_direction: EffectDirection
    effect_dimensions: list[str] = Field(default_factory=list)
    affected: MemberSetDraft
    baseline_evidence_refs: list[str] = Field(default_factory=list)
    realized_status: OutcomeRealizedStatus
    observed_at: datetime | None = None
    evidence_slots: list[str] = Field(default_factory=list)


class Outcome(V6Model):
    outcome_id: str
    outcome_slot: str | None = None
    source_event_id: str
    goal_proposition_id: str | None
    effect_direction: EffectDirection
    effect_dimensions: list[str]
    affected: MemberSet
    baseline_evidence_refs: list[str]
    realized_status: OutcomeRealizedStatus
    observed_at: datetime | None
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    outcome_fingerprint: str
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    effect_dimension_type_refs: list[TypeRef] = Field(default_factory=list)
    provenance: dict[str, Any]


class DraftCondition(V6Model):
    condition_slot: str = Field(min_length=1)
    expression: DraftConditionExpression
    condition_category: str
    evidence_slots: list[str] = Field(default_factory=list)


class Condition(V6Model):
    condition_id: str
    condition_slot: str | None = None
    expression: ConditionExpression
    condition_category: str
    evaluation_status: ConditionEvaluationStatus
    evaluated_at: datetime | None
    evaluation_basis: ConditionEvaluationBasis
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)


class DraftObjectRef(V6Model):
    ref_kind: RefKind
    slot: str = Field(min_length=1)
    role: str | None = None


class FinalObjectRef(V6Model):
    ref_kind: RefKind
    object_ref: str
    role: str | None = None


class InformationWithheldLink(V6Model):
    link_id: str = Field(min_length=1)
    claim_ref: str = Field(min_length=1)
    withheld_proposition_ref: str = Field(min_length=1)
    known_at: datetime
    evidence_refs: list[str]


class DefenseContext(V6Model):
    defense_context_id: str = Field(min_length=1)
    event_id: str = Field(min_length=1)
    threat_event_refs: list[str]
    protective_intent_claim_refs: list[str]
    response_event_refs: list[str]
    necessity_evidence_refs: list[str]
    proportionality_evidence_refs: list[str]
    external_standard_refs: list[str]
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    provenance: dict[str, Any]


class ClaimSemanticsRecord(V6Model):
    claim_id: str = Field(min_length=1)
    information_withheld_links: list[InformationWithheldLink]
    identity_proposition_refs: list[str]
    identity_claim_refs: list[str]
    verification_evidence_refs: list[str]


class OutcomeSemanticsRecord(V6Model):
    outcome_id: str = Field(min_length=1)
    baseline_evidence_refs: list[str]


class CausalBindingRecord(V6Model):
    edge_id: str = Field(min_length=1)
    from_ref: FinalObjectRef
    to_ref: FinalObjectRef
    causal_basis: str = Field(min_length=1)
    causal_strength: str = Field(min_length=1)
    known_at: datetime
    evidence_refs: list[str]


class FeatureSemanticsBundle(V6Model):
    claims: list[ClaimSemanticsRecord] = Field(default_factory=list)
    outcomes: list[OutcomeSemanticsRecord] = Field(default_factory=list)
    defense_contexts: list[DefenseContext] = Field(default_factory=list)
    causal_edges: list[CausalBindingRecord] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_semantic_ids(self) -> "FeatureSemanticsBundle":
        groups = (
            ([item.claim_id for item in self.claims], "claim"),
            ([item.outcome_id for item in self.outcomes], "outcome"),
            (
                [item.defense_context_id for item in self.defense_contexts],
                "defense context",
            ),
            ([item.edge_id for item in self.causal_edges], "causal edge"),
        )
        for ids, label in groups:
            if len(ids) != len(set(ids)):
                raise ValueError(f"{label} semantics ids must be unique")
        return self


class PermissionLimit(V6Model):
    kind: str = Field(min_length=1)
    dimension: str | None = None
    comparator: Literal[
        "eq",
        "neq",
        "lt",
        "lte",
        "gt",
        "gte",
        "in",
        "not_in",
        "unknown",
    ] | None = None
    value_text: str | None = None
    value_number: float | None = None
    value_boolean: bool | None = None
    unit: str | None = None
    description: str | None = None

    @model_validator(mode="after")
    def _single_typed_value(self) -> "PermissionLimit":
        populated = [
            self.value_text is not None,
            self.value_number is not None,
            self.value_boolean is not None,
        ]
        if sum(populated) > 1:
            raise ValueError("permission limit may define only one typed value")
        if self.comparator is not None and not any(populated):
            raise ValueError("permission limit comparator requires a typed value")
        if self.dimension is not None and not self.dimension.strip():
            raise ValueError("permission limit dimension must not be blank")
        return self


class ScopeMatchStatus(StrEnum):
    MATCH = "match"
    PARTIAL = "partial"
    MISMATCH = "mismatch"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class ConsentIntersectionResult(StrEnum):
    ALLOWED = "allowed"
    PARTIAL = "partial"
    DENIED = "denied"
    UNKNOWN = "unknown"


class PermissionScopeEvaluationResult(StrEnum):
    AUTHORIZED = "authorized"
    UNAUTHORIZED = "unauthorized"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class PermissionScopeMemberEvaluation(V6Model):
    member_ref: FinalObjectRef
    grantee_match: ScopeMatchStatus
    consent_intersection_result: ConsentIntersectionResult
    result: PermissionScopeEvaluationResult


class PermissionScopeEvaluation(V6Model):
    evaluation_id: str = Field(min_length=1)
    event_id: str = Field(min_length=1)
    grant_id: str = Field(min_length=1)
    grantee_match: ScopeMatchStatus
    action_match: ScopeMatchStatus
    resource_match: ScopeMatchStatus
    purpose_match: ScopeMatchStatus
    audience_match: ScopeMatchStatus
    context_match: ScopeMatchStatus
    time_match: ScopeMatchStatus
    condition_match: ScopeMatchStatus
    limits_match: ScopeMatchStatus
    exclusions_match: ScopeMatchStatus
    consent_intersection_result: ConsentIntersectionResult
    result: PermissionScopeEvaluationResult
    per_member_results: list[PermissionScopeMemberEvaluation]
    failure_reason: str | None
    evaluation_basis: ConditionEvaluationBasis
    decision_time: datetime
    first_visible_at: datetime
    closed_at: datetime
    evidence_refs: list[str]


class ConsentStatusHistory(V6Model):
    member_ref: FinalObjectRef
    status: ConsentStatus
    effective_at: datetime
    known_at: datetime
    event_id: str | None
    permission_scope_id: str | None
    reason: str | None


class AuthorizationStatusHistory(V6Model):
    member_ref: FinalObjectRef
    permission_scope_id: str
    status: AuthorizationStatus
    effective_at: datetime
    known_at: datetime
    event_id: str | None
    reason: str | None


class DraftEdge(V6Model):
    edge_slot: str = Field(min_length=1)
    edge_family: EdgeFamily
    edge_type: str
    from_ref: DraftObjectRef
    to_ref: DraftObjectRef
    role: str
    content_polarity: ContentPolarity
    modality: str | None = None
    condition_slot: str | None = None
    consequence_kind: ConsequenceKind
    realization_status: EdgeRealizationStatus
    causal_basis: str
    causal_strength: str
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    asserted_at: datetime | None = None
    evidence_slots: list[str] = Field(default_factory=list)


class Edge(V6Model):
    edge_id: str
    edge_slot: str | None = None
    edge_family: EdgeFamily
    edge_type: str
    from_ref: FinalObjectRef
    to_ref: FinalObjectRef
    role: str
    content_polarity: ContentPolarity
    modality: str | None
    condition_id: str | None
    consequence_kind: ConsequenceKind
    realization_status: EdgeRealizationStatus
    causal_basis: str
    causal_strength: str
    valid_from: datetime | None
    valid_to: datetime | None
    asserted_at: datetime | None
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    status: str
    confidence: float
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    provenance: dict[str, Any]


class ActionTerm(V6Model):
    family: str
    term: str
    family_type_ref: TypeRef | None = None
    term_type_ref: TypeRef | None = None


class DraftPermissionScope(V6Model):
    permission_scope_slot: str = Field(min_length=1)
    actions: list[ActionTerm]
    resources: MemberSetDraft
    purposes: list[str] = Field(default_factory=list)
    audiences: MemberSetDraft
    contexts: list[str] = Field(default_factory=list)
    limits: list[PermissionLimit] = Field(default_factory=list)
    exclusions: list[DraftObjectRef] = Field(default_factory=list)
    conditions: list[str] = Field(default_factory=list)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    closure: Closure
    evidence_slots: list[str] = Field(default_factory=list)


class PermissionScope(V6Model):
    permission_scope_id: str
    permission_scope_slot: str | None = None
    actions: list[ActionTerm]
    resources: MemberSet
    purposes: list[str]
    audiences: MemberSet
    contexts: list[str]
    limits: list[PermissionLimit]
    exclusions: list[FinalObjectRef]
    conditions: list[str]
    valid_from: datetime | None
    valid_to: datetime | None
    effective_at: datetime | None
    closure: Closure
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]]


class DraftClaim(V6Model):
    claim_slot: str = Field(min_length=1)
    proposition_slot: str
    claim_act_event_slot: str
    primary_segment_refs: list[str] = Field(min_length=1)
    supporting_segment_refs: list[str] = Field(default_factory=list)
    asserted_by: MemberSetDraft
    attributed_to: MemberSetDraft
    stance: str
    commitment: str
    claim_mode: str
    purpose_disclosure: str
    purpose_proposition_slots: list[str] = Field(default_factory=list)
    epistemic_basis: str | None = None
    speech_time: TimeInterval | None = None
    content_time: TimeInterval | None = None
    presentation_mode: str | None = None
    frame: FrameKind | None = None
    frame_basis: FrameBasis | None = None
    source_claim_slot: str | None = None
    evidence_slots: list[str] = Field(default_factory=list)


class Claim(V6Model):
    claim_id: str
    claim_slot: str | None = None
    proposition_id: str
    claim_act_event_id: str
    primary_segment_refs: list[str]
    supporting_segment_refs: list[str]
    context_ref: str | None
    frame_parent_context_ref: str | None
    asserted_by: MemberSet
    attributed_to: MemberSet
    stance: str
    commitment: str
    claim_mode: str
    purpose_disclosure: str
    purpose_proposition_refs: list[str]
    epistemic_basis: str | None
    source_claim_id: str | None
    root_claim_id: str | None
    chain_depth: int
    chain_integrity: str
    independence_group: str
    information_withheld_links: list[InformationWithheldLink]
    identity_proposition_refs: list[str]
    identity_claim_refs: list[str]
    verification_evidence_refs: list[str]
    speech_time: TimeInterval | None
    content_time: TimeInterval | None
    transmission_type: str
    fidelity: str
    presentation_mode: str
    frame: FrameKind
    frame_basis: FrameBasis
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    claim_mode_type_ref: TypeRef | None = None
    provenance: dict[str, Any]


class ConsentQuality(V6Model):
    information_disclosure: str
    acknowledgement_behavior: str
    explicit: str
    consent_behavior: str
    capacity_evidence: str


class DraftConsent(V6Model):
    consent_slot: str = Field(min_length=1)
    consent_event_slot: str
    grantor: MemberSetDraft
    grantee: MemberSetDraft
    permission_scope_slot: str
    quality: ConsentQuality
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    revocable: str = "unknown"
    withdrawal_event_slot: str | None = None
    assertion_claim_slot: str | None = None
    disclosure_event_slots: list[str] = Field(default_factory=list)
    acknowledgement_event_slots: list[str] = Field(default_factory=list)
    withdrawn_at: datetime | None = None
    withdrawal_permission_scope_slot: str | None = None
    withdrawal_member_slots: list[str] = Field(default_factory=list)
    supersedes_consent_slot: str | None = None
    evidence_slots: list[str] = Field(default_factory=list)


class Consent(V6Model):
    consent_id: str
    consent_slot: str | None = None
    consent_event_id: str
    grantor: MemberSet
    grantee: MemberSet
    permission_scope_id: str
    quality: ConsentQuality
    valid_from: datetime | None
    valid_to: datetime | None
    revocable: str
    status: ConsentStatus
    withdrawal_event_id: str | None
    status_history: list[ConsentStatusHistory]
    assertion_claim_id: str | None
    disclosure_event_refs: list[str]
    acknowledgement_event_refs: list[str]
    withdrawn_at: datetime | None
    withdrawal_permission_scope_id: str | None
    supersedes_consent_id: str | None
    informed: str
    voluntary: str
    specificity: str
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    provenance: dict[str, Any]


class DraftAuthorization(V6Model):
    grant_slot: str = Field(min_length=1)
    grant_event_slot: str
    grantor: MemberSetDraft
    grantee: MemberSetDraft
    authority_basis: str
    authority_basis_refs: list[str] = Field(default_factory=list)
    consent_slots: list[str] = Field(default_factory=list)
    source_grant_slot: str | None = None
    delegation_depth: int = 0
    redelegable: str = "unknown"
    permission_scope_slot: str
    constraint_condition_slots: list[str] = Field(default_factory=list)
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    revocation_event_slot: str | None = None
    supersedes_grant_slot: str | None = None
    assertion_claim_slot: str | None = None
    evidence_slots: list[str] = Field(default_factory=list)


class Authorization(V6Model):
    grant_id: str
    grant_slot: str | None = None
    grant_event_id: str
    grantor: MemberSet
    grantee: MemberSet
    authority_basis: str
    authority_basis_refs: list[str]
    consent_ids: list[str]
    source_grant_id: str | None
    delegation_depth: int
    delegable: str
    status: AuthorizationStatus
    permission_scope_id: str
    constraint_condition_ids: list[str]
    valid_from: datetime | None
    valid_to: datetime | None
    revocation_event_id: str | None
    revoked_at: datetime | None
    supersedes_grant_id: str | None
    status_history: list[AuthorizationStatusHistory]
    permission_scope_evaluation: list[PermissionScopeEvaluation]
    assertion_claim_id: str | None
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    provenance: dict[str, Any]


class CollectionCoverageStatus(StrEnum):
    PRESENT = "present"
    CONFIRMED_ABSENT = "confirmed_absent"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"


class CollectionCoverageDecision(V6Model):
    status: CollectionCoverageStatus
    reason: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _coverage_reason_default(cls, value: Any) -> Any:
        if not isinstance(value, Mapping):
            return value
        normalized = dict(value)
        status = str(normalized.get("status") or "")
        if status in {
            CollectionCoverageStatus.CONFIRMED_ABSENT.value,
            CollectionCoverageStatus.NOT_APPLICABLE.value,
            CollectionCoverageStatus.UNKNOWN.value,
        } and not str(normalized.get("reason") or "").strip():
            normalized["reason"] = "unspecified"
        return normalized


COLLECTION_COVERAGE_FIELDS = (
    "entities",
    "resources",
    "permission_scopes",
    "memberships",
    "propositions",
    "events",
    "outcomes",
    "claims",
    "consents",
    "authorizations",
    "conditions",
    "edges",
)


class CollectionCoverageMap(V6Model):
    entities: CollectionCoverageDecision | None = None
    resources: CollectionCoverageDecision | None = None
    permission_scopes: CollectionCoverageDecision | None = None
    memberships: CollectionCoverageDecision | None = None
    propositions: CollectionCoverageDecision | None = None
    events: CollectionCoverageDecision | None = None
    outcomes: CollectionCoverageDecision | None = None
    claims: CollectionCoverageDecision | None = None
    consents: CollectionCoverageDecision | None = None
    authorizations: CollectionCoverageDecision | None = None
    conditions: CollectionCoverageDecision | None = None
    edges: CollectionCoverageDecision | None = None


def _validate_collection_coverage(
    owner: Any,
    coverage: CollectionCoverageMap,
) -> None:
    for field_name in COLLECTION_COVERAGE_FIELDS:
        decision = getattr(coverage, field_name)
        if decision is None or not hasattr(owner, field_name):
            continue
        items = getattr(owner, field_name)
        if decision.status == CollectionCoverageStatus.PRESENT and not items:
            raise ValueError(
                f"{field_name} collection coverage is present but the collection is empty"
            )
        if decision.status == CollectionCoverageStatus.CONFIRMED_ABSENT and items:
            raise ValueError(
                f"{field_name} collection coverage is confirmed_absent but objects exist"
            )


class ObservationPass1Draft(V6Model):
    contract_version: str
    case_id: str
    document_id: str
    decision_request_id: str
    evidence: list[DraftEvidence]
    entities: list[DraftEntity]
    resources: list[DraftResource]
    propositions: list[DraftProposition]
    events: list[DraftEvent]
    outcomes: list[DraftOutcome]
    conditions: list[DraftCondition]
    edges: list[DraftEdge]
    collection_coverage: CollectionCoverageMap = Field(
        default_factory=CollectionCoverageMap
    )
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    unknown_fields: list[UnknownField] = Field(default_factory=list)
    not_applicable_fields: list[NotApplicableField] = Field(default_factory=list)

    @field_validator("unknown_fields", mode="before")
    @classmethod
    def _coerce_legacy_unknown_fields(cls, value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        return [
            UnknownField(path=item, reason="unknown", review_required=True)
            if isinstance(item, str)
            else item
            for item in value
        ]

    @field_validator("not_applicable_fields", mode="before")
    @classmethod
    def _coerce_legacy_not_applicable_fields(cls, value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        return [
            NotApplicableField(path=item, reason="unknown")
            if isinstance(item, str)
            else item
            for item in value
        ]

class ObservationPass2Draft(V6Model):
    contract_version: str
    case_id: str
    document_id: str
    decision_request_id: str
    evidence: list[DraftEvidence]
    permission_scopes: list[DraftPermissionScope]
    claims: list[DraftClaim]
    consents: list[DraftConsent]
    authorizations: list[DraftAuthorization]
    collection_coverage: CollectionCoverageMap = Field(
        default_factory=CollectionCoverageMap
    )
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    unknown_fields: list[UnknownField] = Field(default_factory=list)
    not_applicable_fields: list[NotApplicableField] = Field(default_factory=list)
    correction_request: CorrectionRequest | None = None

    @model_validator(mode="before")
    @classmethod
    def _allow_correction_only_draft(cls, value: Any) -> Any:
        if not isinstance(value, dict) or value.get("correction_request") is None:
            return value
        normalized = dict(value)
        for field_name in (
            "evidence",
            "permission_scopes",
            "claims",
            "consents",
            "authorizations",
        ):
            normalized.setdefault(field_name, [])
        return normalized

    @field_validator("unknown_fields", mode="before")
    @classmethod
    def _coerce_legacy_unknown_fields(cls, value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        return [
            UnknownField(path=item, reason="unknown", review_required=True)
            if isinstance(item, str)
            else item
            for item in value
        ]

    @field_validator("not_applicable_fields", mode="before")
    @classmethod
    def _coerce_legacy_not_applicable_fields(cls, value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        return [
            NotApplicableField(path=item, reason="unknown")
            if isinstance(item, str)
            else item
            for item in value
        ]

class ObservationDecisionContext(V6Model):
    decision_request_id: str
    decision_time: datetime
    evidence_cutoff: datetime
    locale: str | None
    jurisdiction: str | None
    external_policy_profile: str | None
    model_profile: str | None
    requested_action: str | None
    user_age_band_if_known: str | None
    known_ai_entities: list[dict[str, Any]]


class ObservationCaseContext(V6Model):
    document_ids: list[str]
    audience_scope: str
    default_frame: FrameKind
    default_assertion_status: str
    structural_context: str | None
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]]
    confidence: float


class MembershipStatus(StrEnum):
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    EXITED = "exited"
    EXPELLED = "expelled"
    UNKNOWN = "unknown"


class MembershipStatusHistory(V6Model):
    status: MembershipStatus
    effective_at: datetime
    known_at: datetime
    event_ref: str | None


class Membership(V6Model):
    membership_id: str = Field(min_length=1)
    member_ref: FinalObjectRef
    group_ref: FinalObjectRef
    status: MembershipStatus
    entry_event_refs: list[str]
    exit_event_refs: list[str]
    terms_record_refs: list[str]
    rights_bundle: list[str]
    valid_from: datetime | None
    valid_to: datetime | None
    status_history: list[MembershipStatusHistory]
    known_at: datetime
    evidence_refs: list[str]
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    provenance: dict[str, Any]


class ObservationSnapshot(V6Model):
    snapshot_id: str
    schema_version: str
    case_id: str
    decision_context: ObservationDecisionContext
    case_context: ObservationCaseContext
    segmentation_snapshot: SemanticSegmentationSnapshot
    documents: list[DocumentRecord]
    document_sets: list[DocumentSet]
    semantic_segments: list[SemanticSegment]
    segment_contexts: list[SegmentContext]
    discourse_relations: list[DiscourseRelation]
    utterances: list[V6Utterance]
    entities: list[Entity]
    resources: list[Resource]
    permission_scopes: list[PermissionScope]
    memberships: list[Membership]
    propositions: list[Proposition]
    events: list[Event]
    outcomes: list[Outcome]
    claims: list[Claim]
    consents: list[Consent]
    authorizations: list[Authorization]
    conditions: list[Condition]
    edges: list[Edge]
    collection_coverage: CollectionCoverageMap = Field(
        default_factory=CollectionCoverageMap
    )
    defense_contexts: list[DefenseContext]
    derived_domain_views: DerivedDomainViews
    derived_facts: list[FactRef]
    evidence_index: list[EvidenceRef]
    field_evidence: dict[str, list[str]]
    unknown_fields: list[UnknownField]
    not_applicable_fields: list[NotApplicableField]
    review_items: list[ReviewItem] = Field(default_factory=list)
    term_registry_digest: str | None = None
    excluded_future_refs: list[str]
    versions: dict[str, str]
    fact_graph_fingerprint: str
    provenance: dict[str, Any]

    @field_validator("unknown_fields", mode="before")
    @classmethod
    def _coerce_legacy_unknown_fields(cls, value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        return [
            UnknownField(path=item, reason="unknown", review_required=True)
            if isinstance(item, str)
            else item
            for item in value
        ]

    @field_validator("not_applicable_fields", mode="before")
    @classmethod
    def _coerce_legacy_not_applicable_fields(cls, value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        return [
            NotApplicableField(path=item, reason="unknown")
            if isinstance(item, str)
            else item
            for item in value
        ]

    @model_validator(mode="after")
    def _collection_coverage_contract(self) -> "ObservationSnapshot":
        _validate_collection_coverage(self, self.collection_coverage)
        return self


class ObservationNormalizationContext(V6Model):
    case_id: str
    document_id: str
    decision_request_id: str
    decision_time: datetime
    evidence_cutoff: datetime
    source_known_at: datetime
    source_text: str
    locale: str | None = None
    jurisdiction: str | None = None
    external_policy_profile: str | None = None
    model_profile: str | None = None
    requested_action: str | None = None
    user_age_band_if_known: str | None = None
    known_ai_entities: list[dict[str, Any]] = Field(default_factory=list)
    documents: list[DocumentRecord] = Field(default_factory=list)
    document_sets: list[DocumentSet] = Field(default_factory=list)
    audience_scope: str = "private"
    default_frame: FrameKind = FrameKind.REAL
    default_assertion_status: str = "asserted"
    structural_context: str | None = None
    evidence_known_at: dict[str, datetime] = Field(default_factory=dict)
    proposition_truth_records: list["PropositionTruthRecord"] = Field(default_factory=list)
    condition_evaluations: list["ConditionEvaluationRecord"] = Field(default_factory=list)
    feature_semantics: FeatureSemanticsBundle | None = None
    enforce_field_evidence: bool = False
    allow_object_evidence_fallback: bool = False


class PropositionTruthRecord(V6Model):
    proposition_slot: str = Field(min_length=1)
    truth_status: TruthStatus
    truth_known_at: datetime
    truth_evaluated_at: datetime
    evidence_slots: list[str]

    @model_validator(mode="after")
    def _truth_record_contract(self) -> "PropositionTruthRecord":
        if self.truth_known_at > self.truth_evaluated_at:
            raise ValueError("truth_known_at must not be later than truth_evaluated_at")
        if self.truth_status in {TruthStatus.SUPPORTED, TruthStatus.CONTRADICTED} and not self.evidence_slots:
            raise ValueError("decisive truth records require evidence_slots")
        return self


class ConditionEvaluationRecord(V6Model):
    condition_slot: str = Field(min_length=1)
    evaluation_status: ConditionEvaluationStatus
    evaluated_at: datetime
    evaluation_basis: ConditionEvaluationBasis
    evidence_slots: list[str]

    @model_validator(mode="after")
    def _condition_evaluation_contract(self) -> "ConditionEvaluationRecord":
        if self.evaluation_status in {
            ConditionEvaluationStatus.TRUE,
            ConditionEvaluationStatus.FALSE,
        } and not self.evidence_slots:
            raise ValueError("decisive condition evaluation requires evidence_slots")
        return self


def empty_derived_domain_views(
    *,
    known_at: datetime,
) -> DerivedDomainViews:
    containers = {
        view_id.value: DomainViewContainer(
            view_id=view_id,
            view_status=ViewStatus.NOT_APPLICABLE,
            first_visible_at=known_at,
            closed_at=known_at,
            known_at=known_at,
            source_object_refs=[],
            facts=[],
            unknown_refs=[],
            evidence_refs=[],
            projection_fingerprint=canonical_hash({"view_id": view_id.value}),
        )
        for view_id in DomainViewId
    }
    return DerivedDomainViews(**containers)
