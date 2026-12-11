from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import Any, Mapping

from pydantic import Field, ValidationError

from ..segmentation import scan_quotes
from .contracts import (
    FactRef,
    RecomputeStage,
    SemanticSegmentationSnapshot,
    StructureCorrectionPlan,
    StructureCorrectionRequest,
    V6Model,
    canonical_hash,
    deep_freeze_model,
    raw_span_hash,
    raw_source_hash,
)


class BoundaryHintKind(StrEnum):
    PARAGRAPH = "paragraph"
    SENTENCE_CANDIDATE = "sentence_candidate"
    QUOTE = "quote"
    HEADING = "heading"
    LIST_ITEM = "list_item"
    LINE = "line"


class BoundaryHint(V6Model):
    kind: BoundaryHintKind
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    text_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @property
    def span(self) -> tuple[int, int]:
        return self.start, self.end


class SegmentationErrorCode(StrEnum):
    SCHEMA = "E_SEGMENTATION_SCHEMA"
    SOURCE_HASH = "E_SEGMENTATION_SOURCE_HASH"
    SPAN_RANGE = "E_SEGMENTATION_SPAN_RANGE"
    SPAN_TEXT = "E_SEGMENTATION_SPAN_TEXT"
    OVERLAP = "E_SEGMENTATION_OVERLAP"
    CONTENT_GAP = "E_SEGMENTATION_CONTENT_GAP"
    ORDER = "E_SEGMENTATION_ORDER"
    CONTEXT_PARENT = "E_SEGMENTATION_CONTEXT_PARENT"
    RELATION_ENDPOINT = "E_SEGMENTATION_RELATION_ENDPOINT"
    QUOTE_UNBOUND = "E_SEGMENTATION_QUOTE_UNBOUND"
    FRAME_CONFLICT = "E_SEGMENTATION_FRAME_CONFLICT"
    FUTURE_REF = "E_SEGMENTATION_FUTURE_REF"
    AMBIGUOUS = "E_SEGMENTATION_AMBIGUOUS"
    REFERENCE = "E_SEGMENTATION_REFERENCE"
    DUPLICATE_ID = "E_SEGMENTATION_DUPLICATE_ID"
    GROUP = "E_SEGMENTATION_GROUP"


class SegmentationValidationIssue(V6Model):
    code: SegmentationErrorCode
    message: str
    object_ref: str | None = None


class SegmentationValidationReport(V6Model):
    ok: bool
    errors: list[SegmentationValidationIssue]
    segment_count: int = 0
    computed_non_whitespace_covered: bool = False
    source_sha256: str | None = None


_LIST_ITEM = re.compile(r"^\s*(?:[-*+•]|\d+[.、)])\s+")
_HEADING = re.compile(r"^\s*(?:#{1,6}\s+|第.{1,12}[章节篇]\s*)")
_SENTENCE_END = set("。！？!?；;")


def scan_boundary_hints(text: str) -> list[BoundaryHint]:
    """Return deterministic boundary hints without creating cases or utterances."""

    if not isinstance(text, str):
        raise TypeError("boundary scan input must be a string")
    hints: dict[tuple[str, int, int], BoundaryHint] = {}

    def add(kind: BoundaryHintKind, start: int, end: int) -> None:
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if start >= end:
            return
        key = (kind.value, start, end)
        hints[key] = BoundaryHint(
            kind=kind,
            start=start,
            end=end,
            text_sha256=raw_span_hash(text[start:end]),
        )

    for quote in scan_quotes(text).spans:
        add(BoundaryHintKind.QUOTE, quote.start, quote.end)

    paragraph_start: int | None = None
    offset = 0
    for raw_line in text.splitlines(keepends=True):
        line_end_with_newline = offset + len(raw_line)
        content_end = line_end_with_newline
        while content_end > offset and text[content_end - 1] in "\r\n":
            content_end -= 1
        line = text[offset:content_end]
        if line.strip():
            if paragraph_start is None:
                paragraph_start = offset
            add(BoundaryHintKind.LINE, offset, content_end)
            if _HEADING.match(line):
                add(BoundaryHintKind.HEADING, offset, content_end)
            if _LIST_ITEM.match(line):
                add(BoundaryHintKind.LIST_ITEM, offset, content_end)
        elif paragraph_start is not None:
            add(BoundaryHintKind.PARAGRAPH, paragraph_start, offset)
            paragraph_start = None
        offset = line_end_with_newline
    if paragraph_start is not None:
        add(BoundaryHintKind.PARAGRAPH, paragraph_start, len(text))

    sentence_start = 0
    for index, char in enumerate(text):
        if char in _SENTENCE_END:
            add(BoundaryHintKind.SENTENCE_CANDIDATE, sentence_start, index + 1)
            sentence_start = index + 1
        elif char == "\n":
            sentence_start = index + 1
    if sentence_start < len(text):
        add(BoundaryHintKind.SENTENCE_CANDIDATE, sentence_start, len(text))

    return sorted(hints.values(), key=lambda hint: (hint.start, hint.end, str(hint.kind)))


def _crosses_cutoff(value: datetime, cutoff: datetime) -> bool:
    try:
        return value > cutoff
    except TypeError:
        return True


def compute_global_coverage_proof(
    *,
    source_sha256: str,
    segments: list[Any],
    window_merge_ledger: list[Any],
    global_offset_basis: str = "unicode_codepoint_half_open",
) -> str:
    return canonical_hash(
        {
            "source_sha256": source_sha256,
            "global_offset_basis": global_offset_basis,
            "segment_span_hashes": sorted(
                (segment.source_span.start, segment.source_span.end, segment.span_sha256)
                for segment in segments
            ),
            "window_merge_ledger": sorted(
                (
                    entry.window_id,
                    entry.global_start,
                    entry.global_end,
                    entry.source_sha256,
                    tuple(sorted(entry.overlap_prior_window_ids)),
                    tuple(sorted(entry.accepted_segment_ids)),
                    tuple(sorted(entry.duplicate_segment_ids)),
                    entry.status,
                )
                for entry in window_merge_ledger
            ),
        }
    )


_RECOMPUTE_ORDER = (
    RecomputeStage.SEGMENTATION,
    RecomputeStage.PASS1,
    RecomputeStage.NORMALIZATION,
    RecomputeStage.PASS2,
    RecomputeStage.PROJECTION,
    RecomputeStage.FEATURE_EVALUATION,
    RecomputeStage.PROOF,
    RecomputeStage.COVERAGE,
    RecomputeStage.DOCUMENT_SUMMARY,
)


def _first_recompute_stage(error_ref: str) -> RecomputeStage:
    normalized = error_ref.lower()
    if any(token in normalized for token in ("segment", "utterance", "mention", "context", "relation", "seg-", "utt-", "ctx-", "rel-", "men-")):
        return RecomputeStage.SEGMENTATION
    if any(token in normalized for token in ("entity", "resource", "proposition", "event", "outcome")):
        return RecomputeStage.PASS1
    if any(token in normalized for token in ("claim", "permission", "consent", "grant", "authorization", "condition", "edge")):
        return RecomputeStage.NORMALIZATION
    if any(token in normalized for token in ("view", "domain")):
        return RecomputeStage.PROJECTION
    if any(token in normalized for token in ("feature", "support")):
        return RecomputeStage.FEATURE_EVALUATION
    if "proof" in normalized:
        return RecomputeStage.PROOF
    if "coverage" in normalized:
        return RecomputeStage.COVERAGE
    if any(token in normalized for token in ("summary", "document")):
        return RecomputeStage.DOCUMENT_SUMMARY
    return RecomputeStage.SEGMENTATION


def derive_recompute_closure(request: StructureCorrectionRequest) -> list[RecomputeStage]:
    earliest_index = min(
        _RECOMPUTE_ORDER.index(_first_recompute_stage(ref))
        for ref in request.error_object_refs
    )
    requested = set(request.required_recompute_stages)
    closure = set(_RECOMPUTE_ORDER[earliest_index:])
    for stage in requested:
        stage_index = _RECOMPUTE_ORDER.index(stage)
        closure.update(_RECOMPUTE_ORDER[stage_index:])
    return [stage for stage in _RECOMPUTE_ORDER if stage in closure]


def plan_structure_correction(
    request: StructureCorrectionRequest,
    *,
    original_snapshot_id: str,
    original_snapshot_fingerprint: str | None = None,
) -> StructureCorrectionPlan:
    """Plan affected downstream recomputation without mutating the old snapshot."""

    if original_snapshot_id not in request.affected_snapshot_refs:
        raise ValueError("original snapshot must be listed in affected_snapshot_refs")
    recompute_stages = derive_recompute_closure(request)
    old_fingerprint = original_snapshot_fingerprint or canonical_hash(
        {"original_snapshot_id": original_snapshot_id}
    )
    correction_payload = {
        "original_snapshot_id": original_snapshot_id,
        "original_snapshot_fingerprint": old_fingerprint,
        "request": request.model_dump(mode="json"),
        "recompute_stages": recompute_stages,
    }
    correction_fingerprint = canonical_hash(correction_payload)
    return StructureCorrectionPlan(
        request_id=request.request_id,
        original_snapshot_id=original_snapshot_id,
        original_snapshot_fingerprint=old_fingerprint,
        write_mode="new_immutable_snapshot",
        new_snapshot_id=f"segmentation-corrected-{correction_fingerprint[:24]}",
        new_snapshot_version="pol2-v6-semantic-segmentation-correction-v1",
        new_snapshot_fingerprint=correction_fingerprint,
        recompute_stages=recompute_stages,
        affected_object_refs=request.error_object_refs,
        preserved_snapshot_refs=[original_snapshot_id],
    )


def create_structure_correction_snapshot(
    snapshot: SemanticSegmentationSnapshot,
    request: StructureCorrectionRequest,
    *,
    now: datetime,
) -> tuple[StructureCorrectionPlan, SemanticSegmentationSnapshot]:
    """Create a new immutable envelope while preserving the original snapshot."""

    plan = plan_structure_correction(
        request,
        original_snapshot_id=snapshot.segmentation_id,
        original_snapshot_fingerprint=snapshot.segmentation_fingerprint,
    )
    payload = snapshot.model_dump(mode="json")
    payload.update(
        {
            "segmentation_id": plan.new_snapshot_id,
            "schema_version": plan.new_snapshot_version,
            "segmentation_fingerprint": plan.new_snapshot_fingerprint,
            "created_at": now.isoformat(),
            "provenance": {
                **(snapshot.provenance or {}),
                "structure_correction": plan.model_dump(mode="json"),
            },
            "review_flags": sorted(set(snapshot.review_flags) | {"structure_correction_recorded"}),
        }
    )
    corrected = SemanticSegmentationSnapshot.model_validate(payload)
    return plan, deep_freeze_model(corrected)


def validate_semantic_segmentation_snapshot(
    source_text: str,
    snapshot: SemanticSegmentationSnapshot | Mapping[str, Any],
    *,
    source_known_at: datetime | None = None,
    decision_time: datetime | None = None,
    evidence_cutoff: datetime | None = None,
    coverage_start: int | None = None,
    coverage_end: int | None = None,
) -> SegmentationValidationReport:
    """Validate canonical segmentation structure without mutating or rerunning the model."""

    errors: list[SegmentationValidationIssue] = []

    def issue(code: SegmentationErrorCode, message: str, object_ref: str | None = None) -> None:
        errors.append(SegmentationValidationIssue(code=code, message=message, object_ref=object_ref))

    if not isinstance(source_text, str):
        issue(SegmentationErrorCode.SCHEMA, "source_text must be a string")
        return SegmentationValidationReport(ok=False, errors=errors)

    if isinstance(snapshot, SemanticSegmentationSnapshot):
        model = snapshot
    else:
        try:
            model = SemanticSegmentationSnapshot.model_validate(snapshot)
        except ValidationError as exc:
            issue(SegmentationErrorCode.SCHEMA, str(exc))
            return SegmentationValidationReport(ok=False, errors=errors)

    source_sha = raw_source_hash(source_text)
    range_start = coverage_start if coverage_start is not None else 0
    range_end = coverage_end if coverage_end is not None else len(source_text)
    if range_start < 0 or range_end > len(source_text) or range_end <= range_start:
        issue(SegmentationErrorCode.SCHEMA, "validation coverage range is outside source text")
        return SegmentationValidationReport(ok=False, errors=errors)
    if model.source_sha256 != source_sha:
        issue(SegmentationErrorCode.SOURCE_HASH, "snapshot source hash does not match source_text")

    cutoff = evidence_cutoff or model.evidence_cutoff
    decision = decision_time or model.decision_time
    if evidence_cutoff is not None and evidence_cutoff != model.evidence_cutoff:
        issue(SegmentationErrorCode.SCHEMA, "evidence_cutoff argument differs from snapshot")
    if decision_time is not None and decision_time != model.decision_time:
        issue(SegmentationErrorCode.SCHEMA, "decision_time argument differs from snapshot")
    if cutoff > decision:
        issue(SegmentationErrorCode.FUTURE_REF, "evidence_cutoff is later than decision_time")
    if source_known_at is not None and source_known_at > cutoff:
        issue(
            SegmentationErrorCode.FUTURE_REF,
            "source_known_at is later than evidence_cutoff",
            "source_text",
        )

    segment_ids: set[str] = set()
    segment_slots: dict[str, str] = {}
    segment_by_id: dict[str, Any] = {}
    ordinals: list[int] = []
    span_ids: set[str] = set()
    span_ranges: list[tuple[int, int, str]] = []
    intervals: list[tuple[int, int]] = []
    previous_start = -1

    for segment in model.segments:
        sid = segment.segment_id
        if sid in segment_ids:
            issue(SegmentationErrorCode.DUPLICATE_ID, "duplicate segment ID", sid)
        segment_ids.add(sid)
        segment_by_id[sid] = segment
        ordinals.append(segment.ordinal)
        if segment.segment_slot:
            segment_slots[segment.segment_slot] = sid
        else:
            segment_slots[sid] = sid

        span = segment.source_span
        if span.span_id in span_ids:
            issue(SegmentationErrorCode.DUPLICATE_ID, "duplicate span ID", span.span_id)
        span_ids.add(span.span_id)
        if span.start < 0 or span.end > len(source_text) or span.end <= span.start:
            issue(SegmentationErrorCode.SPAN_RANGE, "segment span is outside source text", sid)
            continue
        if span.start < range_start or span.end > range_end:
            issue(SegmentationErrorCode.SPAN_RANGE, "segment span crosses the validation window", sid)
            continue
        if segment.source_span_id != span.span_id:
            issue(SegmentationErrorCode.REFERENCE, "source_span_id does not match source_span.span_id", sid)
        excerpt = source_text[span.start : span.end]
        span_hash = raw_span_hash(excerpt)
        if span.excerpt != excerpt:
            issue(SegmentationErrorCode.SPAN_TEXT, "segment excerpt does not match source text", sid)
        if span.text_sha256 != span_hash or segment.span_sha256 != span_hash:
            issue(SegmentationErrorCode.SPAN_TEXT, "segment span hash does not match source text", sid)
        if span.start <= previous_start:
            issue(SegmentationErrorCode.ORDER, "segments are not ordered by start", sid)
        previous_start = span.start
        intervals.append((span.start, span.end))
        span_ranges.append((span.start, span.end, sid))
        if segment.known_at > cutoff or segment.first_visible_at > cutoff:
            issue(SegmentationErrorCode.FUTURE_REF, "segment was not visible at evidence_cutoff", sid)

    intervals.sort()
    for left, right in zip(intervals, intervals[1:]):
        if right[0] < left[1]:
            issue(SegmentationErrorCode.OVERLAP, "segment spans overlap")
    if len(ordinals) != len(set(ordinals)):
        issue(SegmentationErrorCode.ORDER, "segment ordinals are not unique")
    ordered_by_start = sorted(
        model.segments,
        key=lambda item: (item.source_span.start, item.source_span.end),
    )
    if [item.ordinal for item in ordered_by_start] != sorted(ordinals):
        issue(SegmentationErrorCode.ORDER, "segment ordinals do not follow global start order")

    covered = [False] * len(source_text)
    for start, end, _ in span_ranges:
        if start < 0 or end > len(source_text):
            continue
        for index in range(start, end):
            covered[index] = True
    non_whitespace_covered = all(
        covered[index] or source_text[index].isspace()
        for index in range(range_start, range_end)
    )
    if not non_whitespace_covered:
        issue(SegmentationErrorCode.CONTENT_GAP, "non-whitespace source content is missing from segments")
    if model.coverage.span_partition_ok != (not any(e.code == SegmentationErrorCode.OVERLAP for e in errors)):
        issue(SegmentationErrorCode.AMBIGUOUS, "coverage.span_partition_ok disagrees with validator")
    if model.coverage.non_whitespace_covered != non_whitespace_covered:
        issue(SegmentationErrorCode.AMBIGUOUS, "coverage.non_whitespace_covered disagrees with validator")

    context_ids: set[str] = set()
    for context in model.contexts:
        if context.context_id in context_ids:
            issue(SegmentationErrorCode.DUPLICATE_ID, "duplicate context ID", context.context_id)
        context_ids.add(context.context_id)
        for covered_id in context.covers_segment_ids:
            if covered_id not in segment_ids:
                issue(
                    SegmentationErrorCode.CONTEXT_PARENT,
                    "context covers an unknown segment",
                    covered_id,
                )
        if context.known_at > cutoff or context.first_visible_at > cutoff:
            issue(SegmentationErrorCode.FUTURE_REF, "context was not visible at evidence_cutoff", context.context_id)

    context_by_id = {context.context_id: context for context in model.contexts}
    for segment in model.segments:
        if segment.context_id not in context_ids:
            issue(SegmentationErrorCode.CONTEXT_PARENT, "segment context is missing", segment.segment_id)
    for context in model.contexts:
        seen: set[str] = set()
        current = context.context_id
        while current in context_by_id and context_by_id[current].parent_context_id:
            if current in seen:
                issue(SegmentationErrorCode.CONTEXT_PARENT, "context parent cycle", context.context_id)
                break
            seen.add(current)
            current = context_by_id[current].parent_context_id or ""
        if current and current not in context_by_id:
            issue(SegmentationErrorCode.CONTEXT_PARENT, "context parent is missing", context.context_id)
        for span_id in context.anchor_span_refs:
            if span_id not in span_ids:
                issue(SegmentationErrorCode.REFERENCE, "context anchor span is missing", span_id)

    utterance_ids: set[str] = set()
    for utterance in model.utterances:
        if utterance.utterance_id in utterance_ids:
            issue(SegmentationErrorCode.DUPLICATE_ID, "duplicate utterance ID", utterance.utterance_id)
        utterance_ids.add(utterance.utterance_id)
        if utterance.segment_id not in segment_ids:
            issue(SegmentationErrorCode.REFERENCE, "utterance segment is missing", utterance.utterance_id)
        if utterance.context_id not in context_ids:
            issue(SegmentationErrorCode.CONTEXT_PARENT, "utterance context is missing", utterance.utterance_id)
        for span_id in utterance.source_span_ids:
            if span_id not in span_ids:
                issue(SegmentationErrorCode.REFERENCE, "utterance source span is missing", span_id)
        for span_id in utterance.reported_content_span_ids:
            if span_id not in span_ids:
                issue(SegmentationErrorCode.REFERENCE, "reported content span is missing", span_id)
        if utterance.frame_parent_context_ref and utterance.frame_parent_context_ref not in context_ids:
            issue(SegmentationErrorCode.FRAME_CONFLICT, "utterance frame parent is missing", utterance.utterance_id)
        if utterance.known_at > cutoff or utterance.first_visible_at > cutoff:
            issue(SegmentationErrorCode.FUTURE_REF, "utterance was not visible at evidence_cutoff", utterance.utterance_id)

    mention_ids: set[str] = set()
    for mention in model.mentions:
        if mention.mention_id in mention_ids:
            issue(SegmentationErrorCode.DUPLICATE_ID, "duplicate mention ID", mention.mention_id)
        mention_ids.add(mention.mention_id)
        if mention.segment_id not in segment_ids:
            issue(SegmentationErrorCode.REFERENCE, "mention segment is missing", mention.mention_id)
            continue
        segment_span = segment_by_id[mention.segment_id].source_span
        mention_span = mention.source_span
        if (
            mention_span.start < range_start
            or mention_span.end > range_end
            or mention_span.end <= mention_span.start
        ):
            issue(SegmentationErrorCode.SPAN_RANGE, "mention span is outside the validation window", mention.mention_id)
            continue
        if mention_span.start < segment_span.start or mention_span.end > segment_span.end:
            issue(SegmentationErrorCode.SPAN_TEXT, "mention span is outside its segment", mention.mention_id)
        excerpt = source_text[mention_span.start : mention_span.end]
        if mention_span.excerpt != excerpt or mention_span.text_sha256 != raw_span_hash(excerpt):
            issue(SegmentationErrorCode.SPAN_TEXT, "mention span does not match source text", mention.mention_id)

    known_refs = (segment_ids | context_ids | utterance_ids | mention_ids)
    for relation in model.discourse_relations:
        for endpoint in (relation.from_fact_ref, relation.to_fact_ref):
            if endpoint.object_ref not in known_refs:
                issue(
                    SegmentationErrorCode.RELATION_ENDPOINT,
                    "discourse relation endpoint is missing",
                    relation.relation_id,
                )
        for span_ref in relation.relation_scope_span_refs:
            if span_ref not in span_ids:
                issue(SegmentationErrorCode.REFERENCE, "relation scope span is missing", relation.relation_id)
        if relation.known_at > cutoff or relation.first_visible_at > cutoff:
            issue(SegmentationErrorCode.FUTURE_REF, "relation was not visible at evidence_cutoff", relation.relation_id)

    if not model.window_merge_ledger:
        issue(SegmentationErrorCode.GROUP, "window merge ledger is empty")
    window_ids: set[str] = set()
    window_by_id = {}
    accepted_ids: list[str] = []
    for ledger in model.window_merge_ledger:
        if ledger.window_id in window_ids:
            issue(SegmentationErrorCode.DUPLICATE_ID, "duplicate window ID", ledger.window_id)
        window_ids.add(ledger.window_id)
        window_by_id[ledger.window_id] = ledger
        if (
            ledger.global_start < 0
            or ledger.global_end > len(source_text)
            or ledger.global_end <= ledger.global_start
        ):
            issue(SegmentationErrorCode.SPAN_RANGE, "window ledger is outside source text", ledger.window_id)
            continue
        if ledger.source_sha256 != raw_span_hash(source_text[ledger.global_start : ledger.global_end]):
            issue(SegmentationErrorCode.SOURCE_HASH, "window ledger source hash mismatch", ledger.window_id)
        for prior_id in ledger.overlap_prior_window_ids:
            if (
                coverage_start is None
                and coverage_end is None
                and prior_id not in window_ids
                and prior_id not in {item.window_id for item in model.window_merge_ledger}
            ):
                issue(SegmentationErrorCode.REFERENCE, "overlap prior window is missing", prior_id)
        duplicate_set = set(ledger.duplicate_segment_ids)
        accepted_set = set(ledger.accepted_segment_ids)
        if duplicate_set & accepted_set:
            issue(SegmentationErrorCode.DUPLICATE_ID, "window accepted and duplicated the same segment", ledger.window_id)
        unknown_accepted = accepted_set - segment_ids
        if unknown_accepted:
            issue(SegmentationErrorCode.REFERENCE, "window accepted an unknown segment", ledger.window_id)
        accepted_ids.extend(ledger.accepted_segment_ids)
        if ledger.status in {"review", "rejected"} and model.status == "complete":
            issue(SegmentationErrorCode.AMBIGUOUS, "window review or rejection cannot produce complete status", ledger.window_id)
    if len(accepted_ids) != len(set(accepted_ids)):
        issue(SegmentationErrorCode.DUPLICATE_ID, "segment is accepted by more than one window")
    if set(accepted_ids) != segment_ids:
        issue(SegmentationErrorCode.GROUP, "accepted window segments do not match snapshot segments")
    for ledger in model.window_merge_ledger:
        for prior_id in ledger.overlap_prior_window_ids:
            prior = window_by_id.get(prior_id)
            if prior is None:
                continue
            if not (
                prior.global_end > ledger.global_start
                and ledger.global_end > prior.global_start
            ):
                issue(SegmentationErrorCode.AMBIGUOUS, "declared prior window does not overlap", ledger.window_id)

    return SegmentationValidationReport(
        ok=not errors,
        errors=errors,
        segment_count=len(model.segments),
        computed_non_whitespace_covered=non_whitespace_covered,
        source_sha256=source_sha,
    )
