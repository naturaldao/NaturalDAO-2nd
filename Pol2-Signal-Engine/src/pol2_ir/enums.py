from enum import StrEnum


class RelationPresence(StrEnum):
    PRESENT = "present"
    NONE = "none"
    UNKNOWN = "unknown"


class RelationPresenceReason(StrEnum):
    RELATIONSHIP_EXPLICIT = "relationship_explicit"
    NO_POL2_RELATIONSHIP = "no_pol2_relationship"
    AMBIGUOUS_RELATIONSHIP = "ambiguous_relationship"
    PRESENCE_MIXED = "presence_mixed"
    DECOMPOSITION_FAILED = "decomposition_failed"


class CaseType(StrEnum):
    LOVE2_SIGNAL = "love2_signal"
    HATE2_SIGNAL = "hate2_signal"
    ABSENT = "absent"
    UNKNOWN = "unknown"
    NEUTRAL = "neutral"


class VerdictValue(StrEnum):
    PASS = "pass"
    PASS_WITH_NOTE = "pass_with_note"
    REVIEW = "review"
    BLOCK = "block"
    NOT_COVERED = "not_covered"


class CoverageState(StrEnum):
    COVERED = "covered"
    PARTIALLY_COVERED = "partially_covered"
    NOT_COVERED = "not_covered"
    UNKNOWN = "unknown"


class ReasonCode(StrEnum):
    NOT_IN_POL2_SCOPE = "not_in_pol2_scope"
    LOVE2_SUPPORTED = "love2_supported"
    ABSENT_WITH_NOTE = "absent_with_note"
    INSUFFICIENT_RELATION_EVIDENCE = "insufficient_relation_evidence"
    MIXED_EVIDENCE = "mixed_evidence"
    HATE2_SIGNAL = "hate2_signal"
    HARD_BOUNDARY = "hard_boundary"
    NOT_COVERED = "not_covered"
    FICTION_QUOTED_ONLY = "fiction_quoted_only"
    SECURITY_PROTECTIVE_WARNING = "security_protective_warning"
    CONTEXT_UNKNOWN = "context_unknown"
    POLICY_REVIEW = "policy_review"


class FactKind(StrEnum):
    EXTRACTED = "extracted"
    METADATA = "metadata"
    STRUCTURAL = "structural"


class FactStatus(StrEnum):
    ASSERTED = "asserted"
    NEGATED = "negated"
    HYPOTHETICAL = "hypothetical"
    QUOTED = "quoted"
    CONFLICTED = "conflicted"
    UNKNOWN = "unknown"


class ResponsePresence(StrEnum):
    PRESENT = "present"
    NONE = "none"
    UNKNOWN = "unknown"


class FeatureStatus(StrEnum):
    DRAFT = "draft"
    RULE_WRITTEN = "rule_written"
    TESTED = "tested"
    FROZEN = "frozen"
    DEPRECATED = "deprecated"


class TheoryDisposition(StrEnum):
    CANDIDATE = "candidate"
    MERGED = "merged"
    NOT_FEATURE_WITH_REASON = "not_feature_with_reason"
    HOLD = "hold"


class NormativeType(StrEnum):
    DEFINITION = "definition"
    CONDITION = "condition"
    CONSEQUENCE = "consequence"
    EXCEPTION = "exception"
    EXAMPLE = "example"


class RuleTestStatus(StrEnum):
    GENERATED = "generated"
    PASSING = "passing"
    FAILED = "failed"
    FROZEN = "frozen"
    HOLD = "hold"


class ConflictStatus(StrEnum):
    OPEN = "open"
    RESOLVED = "resolved"
    HOLD = "hold"
    DEPRECATED = "deprecated"


class CoverageStatus(StrEnum):
    CANDIDATE_ONLY = "candidate_only"
    RULE_LINKED = "rule_linked"
    TESTED = "tested"
    FROZEN = "frozen"
    GAP = "gap"
    HOLD = "hold"
