from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Iterable, Literal, Mapping

from pydantic import Field, field_validator, model_validator

from .contracts import (
    AnalysisContext,
    AnalysisPacket,
    CorrectionReason,
    CorrectionRequest,
    RecomputeStage,
    SegmentationCorrectionPlan,
    SegmentationCorrectionRequest,
    SemanticSegmentationSnapshot,
    StructureCorrectionRequest,
    V6Model,
    canonical_hash,
)


class UnknownReason(StrEnum):
    NOT_MENTIONED = "not_mentioned"
    UNRESOLVED_REFERENCE = "unresolved_reference"
    AMBIGUOUS_REFERENCE = "ambiguous_reference"
    EVIDENCE_MISSING = "evidence_missing"
    SOURCE_CONFLICT = "source_conflict"
    FUTURE_EVIDENCE = "future_evidence"
    MODEL_FAILURE = "model_failure"
    OUT_OF_SCOPE = "out_of_scope"
    UNKNOWN = "unknown"


class NotApplicableReason(StrEnum):
    DOMAIN_IRRELEVANT = "domain_irrelevant"
    RULE_NOT_APPLICABLE = "rule_not_applicable"
    ENTITY_KIND_EXCLUDED = "entity_kind_excluded"
    TEMPORAL_SCOPE_OUTSIDE = "temporal_scope_outside"
    UNKNOWN = "unknown"


class ReviewStage(StrEnum):
    SEGMENTATION = "segmentation"
    PASS1 = "pass1"
    NORMALIZATION = "normalization"
    PASS2 = "pass2"
    PROJECTION = "projection"
    FEATURE_EVALUATION = "feature_evaluation"


class ReviewStatus(StrEnum):
    OPEN = "open"
    BLOCKED = "blocked"
    RESOLVED = "resolved"
    RECOMPUTED = "recomputed"
    REJECTED = "rejected"
    SUPERSEDED = "superseded"


class ReviewGateState(StrEnum):
    CLEAR = "clear"
    OPEN = "open"
    BLOCKED = "blocked"
    RECOMPUTE_REQUIRED = "recompute_required"


class SourceFactState(StrEnum):
    PRESENT = "present"
    MISSING = "missing"
    UNKNOWN = "unknown"
    CONFLICT = "conflict"


class CoverageConflictKind(StrEnum):
    SAME_SCOPE = "same_scope"
    SOURCE = "source"
    SCHEMA = "schema"
    REFERENCE = "reference"
    EXECUTION = "execution"
    VIEW = "view"


class ReviewSeverity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    BLOCKING = "blocking"


class RuntimeCoverage(StrEnum):
    COVERED = "covered"
    PARTIALLY_COVERED = "partially_covered"
    NOT_COVERED = "not_covered"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"


class UnknownField(V6Model):
    path: str = Field(min_length=1)
    reason: UnknownReason
    evidence_refs: list[str] = Field(default_factory=list)
    review_required: bool = True

    @field_validator("review_required", mode="before")
    @classmethod
    def _force_review(cls, _value: Any) -> bool:
        """An unknown observation is always a program-controlled review case."""

        return True

    @model_validator(mode="after")
    def _unknown_contract(self) -> "UnknownField":
        if self.path != self.path.strip():
            raise ValueError("unknown field path must not have surrounding whitespace")
        # A model can legitimately report an unresolved reference before it has
        # an evidence id (for example, a first-person speaker whose identity is
        # not present in the window).  Keep the record and force review rather
        # than rejecting the whole observation pass.
        return self


class NotApplicableField(V6Model):
    path: str = Field(min_length=1)
    reason: NotApplicableReason

    @model_validator(mode="after")
    def _not_applicable_contract(self) -> "NotApplicableField":
        if self.path != self.path.strip():
            raise ValueError(
                "not-applicable field path must not have surrounding whitespace"
            )
        return self


class FieldEvidenceBinding(V6Model):
    object_path: str = Field(min_length=1)
    evidence_ids: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _binding_contract(self) -> "FieldEvidenceBinding":
        if len(self.evidence_ids) != len(set(self.evidence_ids)):
            raise ValueError("field evidence ids must be unique")
        return self


def validate_field_evidence(
    bindings: Iterable[FieldEvidenceBinding],
    *,
    available_evidence_ids: Iterable[str],
) -> dict[str, list[str]]:
    available = set(available_evidence_ids)
    result: dict[str, list[str]] = {}
    for binding in bindings:
        if binding.object_path in result:
            raise ValueError(f"duplicate field evidence path: {binding.object_path}")
        missing = [ref for ref in binding.evidence_ids if ref not in available]
        if missing:
            raise ValueError(
                f"field evidence references unknown evidence ids: {sorted(missing)}"
            )
        result[binding.object_path] = sorted(binding.evidence_ids)
    return dict(sorted(result.items()))


_ANTECEDENT_RELATION_TYPES = {
    "same_referent",
    "same_discourse_thread",
    "quote_of",
    "reported_content_of",
    "correction_of",
    "negation_scope",
}


def _context_depth(
    context_id: str,
    contexts_by_id: Mapping[str, Any],
) -> int:
    depth = 0
    seen: set[str] = set()
    current: str | None = context_id
    while current is not None and current not in seen:
        seen.add(current)
        context = contexts_by_id.get(current)
        if context is None:
            break
        current = context.parent_context_id
        if current is not None:
            depth += 1
    return depth


def build_analysis_packet(
    segmentation: SemanticSegmentationSnapshot,
) -> AnalysisPacket:
    """Build the pass1 read boundary from an accepted segmentation snapshot.

    The packet names target segments, discourse relations, context ancestry,
    antecedents and the source spans that pass1 may use.  The full segmentation
    envelope (window merge ledger, coverage internals, model provenance) stays
    outside the prompt.
    """

    target_segment_refs = [segment.segment_id for segment in segmentation.segments]
    target_segment_set = set(target_segment_refs)
    contexts_by_id = {
        context.context_id: context for context in segmentation.contexts
    }
    context_chain = sorted(
        contexts_by_id,
        key=lambda context_id: (
            _context_depth(context_id, contexts_by_id),
            context_id,
        ),
    )
    discourse_relation_refs = sorted(
        relation.relation_id for relation in segmentation.discourse_relations
    )
    segments_by_id = {segment.segment_id: segment for segment in segmentation.segments}
    utterances_by_id = {
        utterance.utterance_id: utterance for utterance in segmentation.utterances
    }
    mentions_by_id = {mention.mention_id: mention for mention in segmentation.mentions}

    def endpoint_segment(endpoint: Any) -> str | None:
        object_ref = endpoint.object_ref
        if object_ref in segments_by_id:
            return object_ref
        if object_ref in utterances_by_id:
            return utterances_by_id[object_ref].segment_id
        if object_ref in mentions_by_id:
            return mentions_by_id[object_ref].segment_id
        return None

    antecedent_segment_refs: set[str] = set()
    for relation in segmentation.discourse_relations:
        for endpoint in (relation.from_fact_ref, relation.to_fact_ref):
            if str(relation.relation_type) in _ANTECEDENT_RELATION_TYPES:
                segment_id = endpoint_segment(endpoint)
                if segment_id is not None:
                    antecedent_segment_refs.add(segment_id)
    parent_utterance_segment_refs: set[str] = set()
    for utterance in segmentation.utterances:
        if utterance.parent_utterance_id is None:
            continue
        parent = utterances_by_id.get(utterance.parent_utterance_id)
        if parent is not None:
            antecedent_segment_refs.add(parent.segment_id)
            parent_utterance_segment_refs.add(parent.segment_id)
    source_spans: set[str] = set()
    for segment in segmentation.segments:
        source_spans.add(segment.source_span.span_id)
    for context in segmentation.contexts:
        source_spans.update(context.anchor_span_refs)
    for utterance in segmentation.utterances:
        source_spans.update(utterance.source_span_ids)
        source_spans.update(utterance.reported_content_span_ids)
    for mention in segmentation.mentions:
        source_spans.add(mention.source_span.span_id)
    for relation in segmentation.discourse_relations:
        source_spans.update(relation.relation_scope_span_refs)
    return AnalysisPacket(
        target_segment_refs=target_segment_refs,
        discourse_relation_refs=discourse_relation_refs,
        context_chain=context_chain,
        antecedent_segment_refs=sorted(antecedent_segment_refs),
        source_spans=sorted(source_spans),
        # Every accepted segment is an analysis target in a whole-document
        # pass1 run.  Prior-window overlap is already consumed by pass0, so it
        # cannot be reintroduced as context-only content here.
        context_only_segment_refs=[],
    )


def build_analysis_context(
    segmentation: SemanticSegmentationSnapshot,
    packet: AnalysisPacket,
) -> AnalysisContext:
    """Return the trimmed segmentation facts referenced by ``packet``."""

    selected_segment_ids = set(
        [
            *packet.target_segment_refs,
            *packet.context_only_segment_refs,
            *packet.antecedent_segment_refs,
        ]
    )
    segments_by_id = {segment.segment_id: segment for segment in segmentation.segments}
    utterances_by_id = {
        utterance.utterance_id: utterance for utterance in segmentation.utterances
    }
    mentions_by_id = {mention.mention_id: mention for mention in segmentation.mentions}

    selected_relation_ids = set(packet.discourse_relation_refs)
    selected_relations = [
        relation
        for relation in segmentation.discourse_relations
        if relation.relation_id in selected_relation_ids
    ]

    def resolve_endpoint(endpoint_ref: str) -> None:
        if endpoint_ref in segments_by_id:
            selected_segment_ids.add(endpoint_ref)
        elif endpoint_ref in utterances_by_id:
            utterance = utterances_by_id[endpoint_ref]
            selected_segment_ids.add(utterance.segment_id)
        elif endpoint_ref in mentions_by_id:
            mention = mentions_by_id[endpoint_ref]
            selected_segment_ids.add(mention.segment_id)

    relation_endpoint_refs = sorted(
        {
            relation.from_fact_ref.object_ref
            for relation in selected_relations
        }
        | {
            relation.to_fact_ref.object_ref
            for relation in selected_relations
        }
    )
    for endpoint_ref in relation_endpoint_refs:
        resolve_endpoint(endpoint_ref)
    for relation in selected_relations:
        resolve_endpoint(relation.from_fact_ref.object_ref)
        resolve_endpoint(relation.to_fact_ref.object_ref)

    selected_utterance_ids = {
        utterance.utterance_id
        for utterance in segmentation.utterances
        if utterance.segment_id in selected_segment_ids
    }
    selected_utterance_ids.update(
        ref for ref in relation_endpoint_refs if ref in utterances_by_id
    )
    # Preserve parents needed to resolve quoted/reported antecedents.
    pending = [
        utterance.parent_utterance_id
        for utterance in utterances_by_id.values()
        if utterance.utterance_id in selected_utterance_ids
        and utterance.parent_utterance_id is not None
    ]
    while pending:
        utterance_id = pending.pop()
        if utterance_id in selected_utterance_ids or utterance_id not in utterances_by_id:
            continue
        selected_utterance_ids.add(utterance_id)
        parent = utterances_by_id[utterance_id]
        selected_segment_ids.add(parent.segment_id)
        if parent.parent_utterance_id is not None:
            pending.append(parent.parent_utterance_id)
    selected_utterances = [
        utterance
        for utterance in segmentation.utterances
        if utterance.utterance_id in selected_utterance_ids
    ]
    selected_context_ids = set(packet.context_chain)
    selected_context_ids.update(
        segments_by_id[segment_id].context_id
        for segment_id in selected_segment_ids
        if segment_id in segments_by_id and segments_by_id[segment_id].context_id
    )
    contexts_by_id = {context.context_id: context for context in segmentation.contexts}
    pending_contexts = list(selected_context_ids)
    while pending_contexts:
        context_id = pending_contexts.pop()
        context = contexts_by_id.get(context_id)
        if context is None or context.parent_context_id is None:
            continue
        if context.parent_context_id not in selected_context_ids:
            selected_context_ids.add(context.parent_context_id)
            pending_contexts.append(context.parent_context_id)
    selected_mentions = [
        mention
        for mention in segmentation.mentions
        if mention.segment_id in selected_segment_ids
        or mention.mention_id in relation_endpoint_refs
    ]
    parent_utterance_segment_refs = sorted(
        {
            parent.segment_id
            for utterance in selected_utterances
            if utterance.parent_utterance_id is not None
            for parent in [utterances_by_id.get(utterance.parent_utterance_id)]
            if parent is not None
        }
    )
    return AnalysisContext(
        packet=packet,
        segmentation_id=segmentation.segmentation_id,
        status=segmentation.status,
        case_id=segmentation.case_id,
        document_id=segmentation.document_id,
        decision_request_id=segmentation.decision_request_id,
        source_sha256=segmentation.source_sha256,
        review_flags=list(segmentation.review_flags),
        segments=sorted(
            (
                segments_by_id[segment_id]
                for segment_id in selected_segment_ids
                if segment_id in segments_by_id
            ),
            key=lambda item: (item.ordinal, item.segment_id),
        ),
        contexts=sorted(
            (
                contexts_by_id[context_id]
                for context_id in selected_context_ids
                if context_id in contexts_by_id
            ),
            key=lambda item: item.context_id,
        ),
        utterances=sorted(
            selected_utterances,
            key=lambda item: (item.segment_id, item.utterance_id),
        ),
        discourse_relations=sorted(
            selected_relations,
            key=lambda item: item.relation_id,
        ),
        mentions=sorted(
            selected_mentions,
            key=lambda item: (item.segment_id, item.mention_id),
        ),
        relation_endpoint_refs=relation_endpoint_refs,
        parent_utterance_segment_refs=parent_utterance_segment_refs,
    )


SEGMENTATION_RECOMPUTE_CLOSURE = [
    RecomputeStage.SEGMENTATION,
    RecomputeStage.PASS1,
    RecomputeStage.NORMALIZATION,
    RecomputeStage.PASS2,
    RecomputeStage.PROJECTION,
    RecomputeStage.FEATURE_EVALUATION,
    RecomputeStage.PROOF,
    RecomputeStage.COVERAGE,
    RecomputeStage.DOCUMENT_SUMMARY,
]


def _span_ranges_by_id(
    segmentation: SemanticSegmentationSnapshot,
) -> dict[str, tuple[int, int]]:
    ranges: dict[str, tuple[int, int]] = {}
    for segment in segmentation.segments:
        span = segment.source_span
        ranges[segment.segment_id] = (span.start, span.end)
        ranges[span.span_id] = (span.start, span.end)
    for mention in segmentation.mentions:
        span = mention.source_span
        ranges[span.span_id] = (span.start, span.end)
    return ranges


def prepare_segmentation_correction(
    request: SegmentationCorrectionRequest,
    segmentation: SemanticSegmentationSnapshot,
) -> tuple[SegmentationCorrectionRequest, SegmentationCorrectionPlan]:
    """Program-own request identity, affected refs and recompute closure."""

    request_payload = request.model_dump(
        mode="json",
        exclude={"request_id"},
    )
    request_id = "segcorr-" + canonical_hash(
        {
            "original_snapshot_id": segmentation.segmentation_id,
            "request": request_payload,
        }
    )[:24]
    prepared = request.model_copy(
        update={
            "request_id": request_id,
        }
    )
    ranges_by_id = _span_ranges_by_id(segmentation)
    target_ranges: dict[tuple[int, int], set[str]] = {}
    for source_ref in [*prepared.requested_segment_refs, *prepared.evidence_span_refs]:
        span_range = ranges_by_id.get(source_ref)
        if span_range is not None:
            target_ranges.setdefault(span_range, set()).add(source_ref)
    target_span_ranges = [
        (start, end, ",".join(sorted(source_refs)))
        for (start, end), source_refs in sorted(target_ranges.items())
    ]
    requested_set = set(prepared.requested_segment_refs)
    original_segment_span_ranges = sorted(
        {
            (
                segment.segment_id,
                segment.source_span.start,
                segment.source_span.end,
            )
            for segment in segmentation.segments
            if segment.segment_id in requested_set
            or any(
                segment.source_span.start < end
                and start < segment.source_span.end
                for start, end, _ in target_span_ranges
            )
        },
        key=lambda item: (item[1], item[2], item[0]),
    )
    original_relation_keys = sorted(
        {
            (
                str(relation.relation_type),
                relation.from_fact_ref.object_ref,
                relation.to_fact_ref.object_ref,
            )
            for relation in segmentation.discourse_relations
        }
    )
    affected_object_refs = sorted(
        {
            segmentation.segmentation_id,
            *prepared.requested_segment_refs,
            *prepared.evidence_span_refs,
        }
    )
    plan = SegmentationCorrectionPlan(
        request_id=request_id,
        original_snapshot_id=segmentation.segmentation_id,
        original_snapshot_fingerprint=segmentation.segmentation_fingerprint,
        reason=prepared.reason,
        requested_segment_refs=list(prepared.requested_segment_refs),
        proposed_relation_type=prepared.proposed_relation_type,
        evidence_span_refs=list(prepared.evidence_span_refs),
        target_span_ranges=target_span_ranges,
        original_segment_span_ranges=original_segment_span_ranges,
        original_relation_keys=original_relation_keys,
        affected_object_refs=affected_object_refs,
        affected_snapshot_refs=[segmentation.segmentation_id],
        recompute_stages=list(SEGMENTATION_RECOMPUTE_CLOSURE),
    )
    return prepared, plan


def _relation_endpoint_segment_ids(
    segmentation: SemanticSegmentationSnapshot,
    relation: Any,
) -> set[str]:
    segment_ids = {segment.segment_id for segment in segmentation.segments}
    utterance_segments = {
        utterance.utterance_id: utterance.segment_id
        for utterance in segmentation.utterances
    }
    mention_segments = {
        mention.mention_id: mention.segment_id
        for mention in segmentation.mentions
    }
    resolved: set[str] = set()
    for endpoint in (relation.from_fact_ref, relation.to_fact_ref):
        object_ref = endpoint.object_ref
        if object_ref in segment_ids:
            resolved.add(object_ref)
        elif object_ref in utterance_segments:
            resolved.add(utterance_segments[object_ref])
        elif object_ref in mention_segments:
            resolved.add(mention_segments[object_ref])
    return resolved


def segmentation_correction_landing_issues(
    plan: SegmentationCorrectionPlan,
    corrected: SemanticSegmentationSnapshot,
) -> list[str]:
    """Verify the requested semantic target, not merely a successful rerun."""

    issues: list[str] = []
    target_ranges = [
        (start, end) for start, end, _ in plan.target_span_ranges
    ]
    requested_set = set(plan.requested_segment_refs)
    corrected_segments = {
        segment.segment_id: segment for segment in corrected.segments
    }
    overlapping_segment_ids = {
        segment.segment_id
        for segment in corrected.segments
        if segment.segment_id in requested_set
        or any(
            segment.source_span.start < end
            and start < segment.source_span.end
            for start, end in target_ranges
        )
    }

    relation_landed = False
    if plan.proposed_relation_type:
        for relation in corrected.discourse_relations:
            if str(relation.relation_type) != plan.proposed_relation_type:
                continue
            endpoint_segments = _relation_endpoint_segment_ids(corrected, relation)
            if endpoint_segments & (overlapping_segment_ids | requested_set):
                relation_landed = True
                break
        if not relation_landed:
            issues.append(
                "requested relation did not land: "
                f"{plan.proposed_relation_type}"
            )

    corrected_signature = sorted(
        (
            corrected_segments[segment_id].segment_id,
            corrected_segments[segment_id].source_span.start,
            corrected_segments[segment_id].source_span.end,
        )
        for segment_id in overlapping_segment_ids
    )
    boundary_landed = corrected_signature != sorted(
        plan.original_segment_span_ranges
    )
    if plan.reason == CorrectionReason.WRONG_BOUNDARY and not boundary_landed:
        issues.append("requested boundary correction did not change segment spans")

    corrected_relation_keys = {
        (
            str(relation.relation_type),
            relation.from_fact_ref.object_ref,
            relation.to_fact_ref.object_ref,
        )
        for relation in corrected.discourse_relations
    }
    semantic_change = boundary_landed or (
        corrected_relation_keys != set(plan.original_relation_keys)
    )
    if (
        plan.reason
        not in {CorrectionReason.WRONG_BOUNDARY, CorrectionReason.OMITTED_RELATION}
        and not semantic_change
    ):
        issues.append("segmentation correction produced no verifiable semantic change")
    return issues


def complete_segmentation_correction_plan(
    plan: SegmentationCorrectionPlan,
    corrected: SemanticSegmentationSnapshot,
) -> SegmentationCorrectionPlan:
    issues = segmentation_correction_landing_issues(plan, corrected)
    return plan.model_copy(
        update={
            "new_snapshot_id": corrected.segmentation_id,
            "new_snapshot_fingerprint": corrected.segmentation_fingerprint,
            "verification_status": "failed" if issues else "passed",
            "verification_issues": issues,
            "plan_fingerprint": "",
        }
    )


class ReviewTransition(V6Model):
    from_status: ReviewStatus
    to_status: ReviewStatus
    transitioned_at: datetime
    actor: str = Field(min_length=1)
    reason: str = Field(min_length=1)
    evidence_refs: list[str] = Field(default_factory=list)
    recompute_result_refs: list[str] = Field(default_factory=list)
    successor_review_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _transition_contract(self) -> "ReviewTransition":
        if self.from_status == self.to_status:
            raise ValueError("review transition must change status")
        if self.actor != self.actor.strip():
            raise ValueError("review transition actor must not have surrounding whitespace")
        if self.reason != self.reason.strip():
            raise ValueError("review transition reason must not have surrounding whitespace")
        if len(self.evidence_refs) != len(set(self.evidence_refs)):
            raise ValueError("review transition evidence_refs must be unique")
        if len(self.recompute_result_refs) != len(set(self.recompute_result_refs)):
            raise ValueError("review transition recompute_result_refs must be unique")
        if len(self.successor_review_ids) != len(set(self.successor_review_ids)):
            raise ValueError("review transition successor_review_ids must be unique")
        if self.to_status == ReviewStatus.RECOMPUTED and not self.recompute_result_refs:
            raise ValueError("recomputed review transitions require recompute result refs")
        if self.to_status != ReviewStatus.RECOMPUTED and self.recompute_result_refs:
            raise ValueError("recompute result refs are only valid for recomputed transitions")
        if self.to_status == ReviewStatus.SUPERSEDED and not self.successor_review_ids:
            raise ValueError("superseded reviews require successor review ids")
        if self.to_status != ReviewStatus.SUPERSEDED and self.successor_review_ids:
            raise ValueError("successor review ids are only valid for superseded reviews")
        return self


class ReviewItem(V6Model):
    review_id: str = Field(min_length=1)
    review_reason: str = Field(min_length=1)
    subject_refs: list[str] = Field(min_length=1)
    stage: ReviewStage
    severity: ReviewSeverity
    blocking_refs: list[str] = Field(default_factory=list)
    evidence_refs: list[str] = Field(default_factory=list)
    candidate_values: list[Any] = Field(default_factory=list)
    status: ReviewStatus = ReviewStatus.OPEN
    recompute_required: bool
    created_at: datetime
    resolved_at: datetime | None = None
    transition_history: list[ReviewTransition] = Field(default_factory=list)

    @model_validator(mode="after")
    def _review_contract(self) -> "ReviewItem":
        if len(self.subject_refs) != len(set(self.subject_refs)):
            raise ValueError("review subject_refs must be unique")
        active_statuses = {ReviewStatus.OPEN, ReviewStatus.BLOCKED}
        if self.status in active_statuses and self.resolved_at is not None:
            raise ValueError("an active review item cannot have resolved_at")
        if self.status not in active_statuses and self.resolved_at is None:
            raise ValueError("a closed review item must have resolved_at")
        if self.resolved_at is not None and self.resolved_at < self.created_at:
            raise ValueError("review resolved_at cannot precede created_at")
        transition_times = [item.transitioned_at for item in self.transition_history]
        if len(transition_times) != len(set(transition_times)):
            raise ValueError("review transition timestamps must be unique")
        if self.transition_history:
            last = self.transition_history[-1]
            if last.to_status != self.status:
                raise ValueError("review transition history must end at current status")
            if any(
                current.from_status != previous.to_status
                for previous, current in zip(
                    self.transition_history, self.transition_history[1:]
                )
            ):
                raise ValueError("review transition history must be contiguous")
            if self.resolved_at is not None and last.transitioned_at != self.resolved_at:
                raise ValueError(
                    "closed review resolved_at must match its final transition"
                )
        return self

    def transition(
        self,
        *,
        status: ReviewStatus,
        resolved_at: datetime | None = None,
        transitioned_at: datetime | None = None,
        actor: str | None = None,
        reason: str | None = None,
        evidence_refs: Iterable[str] = (),
        recompute_result_refs: Iterable[str] = (),
        successor_review_ids: Iterable[str] = (),
    ) -> "ReviewItem":
        """Return an auditable review version without mutating the original."""

        target = ReviewStatus(status)
        allowed = {
            ReviewStatus.OPEN: {
                ReviewStatus.BLOCKED,
                ReviewStatus.RESOLVED,
                ReviewStatus.REJECTED,
                ReviewStatus.SUPERSEDED,
            },
            ReviewStatus.BLOCKED: {
                ReviewStatus.OPEN,
                ReviewStatus.RESOLVED,
                ReviewStatus.REJECTED,
                ReviewStatus.SUPERSEDED,
            },
            ReviewStatus.RESOLVED: {
                ReviewStatus.RECOMPUTED,
                ReviewStatus.SUPERSEDED,
            },
            ReviewStatus.RECOMPUTED: {ReviewStatus.SUPERSEDED},
            ReviewStatus.REJECTED: {ReviewStatus.SUPERSEDED},
            ReviewStatus.SUPERSEDED: set(),
        }
        if target not in allowed[self.status]:
            raise ValueError(
                f"illegal review transition: {self.status} -> {target}"
            )
        if not actor or not actor.strip():
            raise ValueError("auditable review transitions require an actor")
        if not reason or not reason.strip():
            raise ValueError("auditable review transitions require a reason")

        active_statuses = {ReviewStatus.OPEN, ReviewStatus.BLOCKED}
        at = transitioned_at or resolved_at
        if at is None:
            raise ValueError("review transition requires transitioned_at")
        if target in active_statuses:
            if resolved_at is not None and resolved_at != at:
                raise ValueError("active review transitions cannot set a different resolved_at")
            resolved_at = None
        else:
            if resolved_at is None:
                resolved_at = at
            if resolved_at != at:
                raise ValueError(
                    "closed review resolved_at must match transitioned_at"
                )
        evidence = sorted(set(evidence_refs))
        recompute_refs = sorted(set(recompute_result_refs))
        successor_ids = sorted(set(successor_review_ids))
        if self.review_id in successor_ids:
            raise ValueError("a review cannot supersede itself")
        if target in {ReviewStatus.RESOLVED, ReviewStatus.RECOMPUTED} and not evidence:
            raise ValueError(
                "resolved or recomputed review transitions require evidence refs"
            )
        audit = ReviewTransition(
            from_status=self.status,
            to_status=target,
            transitioned_at=at,
            actor=actor,
            reason=reason,
            evidence_refs=evidence,
            recompute_result_refs=recompute_refs,
            successor_review_ids=successor_ids,
        )
        return ReviewItem.model_validate(
            {
                **self.model_dump(mode="python"),
                "status": target,
                "resolved_at": resolved_at,
                "transition_history": [*self.transition_history, audit],
            }
        )


class ReviewGateSummary(V6Model):
    state: ReviewGateState = ReviewGateState.CLEAR
    review_required: bool = False
    blocking: bool = False
    open_review_ids: list[str] = Field(default_factory=list)
    blocking_review_ids: list[str] = Field(default_factory=list)
    recompute_required_review_ids: list[str] = Field(default_factory=list)
    resolved_review_ids: list[str] = Field(default_factory=list)
    missing_required_review_ids: list[str] = Field(default_factory=list)
    dangling_superseded_review_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _review_gate_contract(self) -> "ReviewGateSummary":
        if self.state == ReviewGateState.CLEAR and self.review_required:
            raise ValueError("clear review gate cannot require review")
        if self.state != ReviewGateState.CLEAR and not self.review_required:
            raise ValueError("non-clear review gate must require review")
        if self.blocking and not self.blocking_review_ids:
            raise ValueError("blocking review gate requires blocking review ids")
        return self


def aggregate_review_state(
    review_items: Iterable[ReviewItem],
    *,
    required_review_ids: Iterable[str] = (),
) -> ReviewGateSummary:
    """Compute a deterministic review gate from immutable review versions."""

    items = list(review_items)
    ids = [item.review_id for item in items]
    if len(ids) != len(set(ids)):
        raise ValueError("review gate input review ids must be unique")

    required = sorted(set(required_review_ids))
    present = set(ids)
    missing = sorted(set(required) - present)
    open_ids = sorted(
        item.review_id
        for item in items
        if item.status in {ReviewStatus.OPEN, ReviewStatus.BLOCKED}
    )
    blocking_ids = sorted(
        item.review_id
        for item in items
        if item.status == ReviewStatus.BLOCKED
        or (
            item.status == ReviewStatus.OPEN
            and item.severity == ReviewSeverity.BLOCKING
        )
    )
    recompute_ids = sorted(
        item.review_id
        for item in items
        if item.status == ReviewStatus.RESOLVED and item.recompute_required
    )
    resolved_ids = sorted(
        item.review_id
        for item in items
        if item.status in {ReviewStatus.RESOLVED, ReviewStatus.RECOMPUTED}
    )
    dangling_superseded_ids = sorted(
        item.review_id
        for item in items
        if item.status == ReviewStatus.SUPERSEDED
        and (
            not item.transition_history
            or not item.transition_history[-1].successor_review_ids
            or not set(item.transition_history[-1].successor_review_ids).issubset(present)
        )
    )
    blocking_ids = sorted({*blocking_ids, *dangling_superseded_ids})

    if blocking_ids:
        state = ReviewGateState.BLOCKED
    elif open_ids or missing:
        state = ReviewGateState.OPEN
    elif recompute_ids:
        state = ReviewGateState.RECOMPUTE_REQUIRED
    else:
        state = ReviewGateState.CLEAR
    return ReviewGateSummary(
        state=state,
        review_required=state != ReviewGateState.CLEAR,
        blocking=state == ReviewGateState.BLOCKED,
        open_review_ids=open_ids,
        blocking_review_ids=blocking_ids,
        recompute_required_review_ids=recompute_ids,
        resolved_review_ids=resolved_ids,
        missing_required_review_ids=missing,
        dangling_superseded_review_ids=dangling_superseded_ids,
    )


class CoverageConflictRef(V6Model):
    conflict_code: str = Field(min_length=1)
    conflict_kind: CoverageConflictKind = CoverageConflictKind.SAME_SCOPE
    subject_refs: list[str] = Field(min_length=1)
    evidence_refs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _coverage_conflict_contract(self) -> "CoverageConflictRef":
        if len(self.subject_refs) != len(set(self.subject_refs)):
            raise ValueError("coverage conflict subject_refs must be unique")
        if len(self.evidence_refs) != len(set(self.evidence_refs)):
            raise ValueError("coverage conflict evidence_refs must be unique")
        return self


class SourceFactStateRecord(V6Model):
    fact_id: str = Field(min_length=1)
    selector: str = Field(min_length=1)
    object_ref: str = Field(min_length=1)
    source: str = Field(min_length=1)
    state: SourceFactState
    fact_fingerprint: str = ""

    @model_validator(mode="after")
    def _source_fact_state_contract(self) -> "SourceFactStateRecord":
        expected = canonical_hash(
            self.model_dump(mode="json", exclude={"fact_fingerprint"})
        )
        if self.fact_fingerprint and self.fact_fingerprint != expected:
            raise ValueError("source fact fingerprint does not cover its full record")
        object.__setattr__(self, "fact_fingerprint", expected)
        return self


class CoverageInput(V6Model):
    feature_input_contract_id: str = Field(min_length=1)
    contract_version: str = Field(min_length=1)
    eval_id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    feature_id: str = Field(min_length=1)
    decision_time: datetime
    evidence_cutoff: datetime
    observation_snapshot_id: str = Field(min_length=1)
    segmentation_id: str = Field(min_length=1)
    fact_graph_fingerprint: str = Field(min_length=1)
    projection_registry_digest: str = Field(min_length=1)
    evaluation_scope_kind: str = Field(min_length=1)
    evaluation_scope_id: str = Field(min_length=1)
    scope_evidence_manifest_id: str = Field(min_length=1)
    required_fact_set_refs: list[str] = Field(default_factory=list)
    source_states: list[SourceFactStateRecord] = Field(default_factory=list)
    view_fact_states: list[dict[str, Any]] = Field(default_factory=list)
    conflicts: list[CoverageConflictRef] = Field(default_factory=list)
    table_row_status: list[dict[str, Any]] = Field(default_factory=list)
    support_refs: list[str] = Field(default_factory=list)
    coverage_witness_refs: list[str] = Field(default_factory=list)
    coverage_input_id: str | None = None
    coverage_input_fingerprint: str = ""

    @model_validator(mode="after")
    def _coverage_input_contract(self) -> "CoverageInput":
        if self.evidence_cutoff > self.decision_time:
            raise ValueError("evidence_cutoff must not be later than decision_time")
        source_keys = [
            (item.fact_id, item.selector, item.object_ref, str(item.state))
            for item in self.source_states
        ]
        if len(source_keys) != len(set(source_keys)):
            raise ValueError("coverage source_states must be unique")
        expected = canonical_hash(
            self.model_dump(
                mode="json",
                exclude={"coverage_input_id", "coverage_input_fingerprint"},
            )
        )
        if (
            self.coverage_input_fingerprint
            and self.coverage_input_fingerprint != expected
        ):
            raise ValueError("coverage input fingerprint does not cover all fields")
        object.__setattr__(self, "coverage_input_fingerprint", expected)
        return self


class CoverageResult(V6Model):
    eval_id: str = Field(min_length=1)
    feature_id: str = Field(min_length=1)
    runtime_coverage: RuntimeCoverage
    missing_required: list[str] = Field(default_factory=list)
    failed_refs: list[str] = Field(default_factory=list)
    conflict_refs: list[CoverageConflictRef] = Field(default_factory=list)
    review_item_ids: list[str] = Field(default_factory=list)
    coverage_input_id: str | None = None
    coverage_input_fingerprint: str | None = None
    fact_graph_fingerprint: str = Field(min_length=1)
    projection_registry_digest: str = Field(min_length=1)
    derivation_version: str = Field(min_length=1)
    derivation_basis: str = Field(min_length=1)
    coverage_result_id: str | None = None
    coverage_result_fingerprint: str = ""

    @model_validator(mode="after")
    def _coverage_result_contract(self) -> "CoverageResult":
        if self.runtime_coverage == RuntimeCoverage.COVERED and (
            self.missing_required or self.failed_refs or self.conflict_refs
        ):
            raise ValueError(
                "covered runtime_coverage cannot carry missing, failed or conflict refs"
            )
        if self.runtime_coverage in {
            RuntimeCoverage.NOT_COVERED,
            RuntimeCoverage.UNKNOWN,
        } and not self.review_item_ids:
            raise ValueError(
                "not_covered or unknown coverage must reference at least one review item"
            )
        if len(self.missing_required) != len(set(self.missing_required)):
            raise ValueError("coverage missing_required must be unique")
        if len(self.failed_refs) != len(set(self.failed_refs)):
            raise ValueError("coverage failed_refs must be unique")
        if any(":" not in ref for ref in self.failed_refs):
            raise ValueError("coverage failed_refs must use typed prefixes")
        invalid_prefixes = [
            ref
            for ref in self.failed_refs
            if ref.split(":", 1)[0]
            not in {"schema", "reference", "execute", "execution", "view"}
        ]
        if invalid_prefixes:
            raise ValueError(
                "coverage failed_refs must use schema/reference/execute/view prefixes"
            )
        expected = canonical_hash(
            self.model_dump(
                mode="json",
                exclude={"coverage_result_id", "coverage_result_fingerprint"},
            )
        )
        if (
            self.coverage_result_fingerprint
            and self.coverage_result_fingerprint != expected
        ):
            raise ValueError("coverage result fingerprint does not cover all fields")
        object.__setattr__(self, "coverage_result_fingerprint", expected)
        return self
