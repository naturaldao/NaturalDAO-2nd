from __future__ import annotations

import copy
import json
from datetime import datetime
from typing import Any, Mapping, Protocol, Sequence, runtime_checkable

from jsonschema import Draft202012Validator
from pydantic import Field, ValidationError

from ..io import sha256_text
from .contracts import (
    ContractBundle,
    DiscourseRelation,
    DiscourseRelationType,
    DraftDiscourseRelation,
    DraftFactEndpoint,
    DraftSegment,
    DraftMention,
    DraftUtterance,
    FactRef,
    Mention,
    SemanticSegmentationDraft,
    SemanticSegmentationSnapshot,
    SemanticSegment,
    SegmentContext,
    SegmentationCoverage,
    SegmentationInput,
    SpanRef,
    SEGMENTATION_DRAFT_CONTRACT_VERSION,
    V6Model,
    V6Utterance,
    WindowMergeLedger,
    WindowMergeStatus,
    canonical_hash,
    deep_freeze_model,
    load_contract_bundle,
    raw_source_hash,
    raw_span_hash,
)
from .segmentation import (
    SegmentationErrorCode,
    SegmentationValidationIssue,
    SegmentationValidationReport,
    scan_quotes,
    validate_semantic_segmentation_snapshot,
)
from .segmentation_prompt import (
    PROMPT_VERSION,
    SegmentationPrompt,
    build_segmentation_prompt,
    load_draft_output_schema,
)


DRAFT_CONTRACT_VERSION = SEGMENTATION_DRAFT_CONTRACT_VERSION
SEGMENTATION_SCHEMA_VERSION = "pol2-v6-semantic-segmentation-v1"
_DRAFT_SCHEMA_VALIDATOR: Draft202012Validator | None = None


def _draft_schema_validator() -> Draft202012Validator:
    global _DRAFT_SCHEMA_VALIDATOR
    if _DRAFT_SCHEMA_VALIDATOR is None:
        _DRAFT_SCHEMA_VALIDATOR = Draft202012Validator(load_draft_output_schema())
    return _DRAFT_SCHEMA_VALIDATOR


class SegmentationProviderMetadata(V6Model):
    provider: str = "unspecified"
    model_profile: str = "unspecified"
    request_id: str | None = None
    response_id: str | None = None
    generated_at: datetime | None = None
    attributes: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class SegmentationModelAdapter(Protocol):
    def complete(self, prompt_payload: dict[str, Any]) -> str | dict[str, Any]:
        """Return one raw model response for the supplied prompt."""


class DeterministicStubSegmentationAdapter:
    """Fixture-only adapter. It performs no I/O and makes no network calls."""

    def __init__(
        self,
        response: str | Mapping[str, Any] | Sequence[str | Mapping[str, Any]] | None = None,
        *,
        responses: Sequence[str | Mapping[str, Any]] | None = None,
    ) -> None:
        if response is not None and responses is not None:
            raise ValueError("supply response or responses, not both")
        if responses is not None:
            self._responses = [copy.deepcopy(item) for item in responses]
        elif isinstance(response, (list, tuple)):
            self._responses = [copy.deepcopy(item) for item in response]
        elif response is not None:
            self._responses = [copy.deepcopy(response)]
        else:
            raise ValueError("a stub response is required")
        self.call_count = 0
        self.prompt_payloads: list[dict[str, Any]] = []

    def complete(self, prompt_payload: dict[str, Any]) -> str | dict[str, Any]:
        self.prompt_payloads.append(copy.deepcopy(prompt_payload))
        if self.call_count >= len(self._responses):
            raise RuntimeError("deterministic stub response sequence exhausted")
        response = copy.deepcopy(self._responses[self.call_count])
        self.call_count += 1
        return response


class _DraftFailure(Exception):
    def __init__(
        self,
        code: SegmentationErrorCode,
        message: str,
        *,
        object_ref: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = (
            code
            if isinstance(code, SegmentationErrorCode)
            else SegmentationErrorCode(code)
        )
        self.message = message
        self.object_ref = object_ref
        self.details = details or {}


class _CanonicalIdAllocator:
    def __init__(self) -> None:
        self.full_hash_by_id: dict[str, str] = {}

    def allocate(self, prefix: str, preimage: Mapping[str, Any]) -> str:
        digest = canonical_hash(preimage)
        canonical_id = f"{prefix}-{digest[:24]}"
        prior = self.full_hash_by_id.get(canonical_id)
        if prior is not None and prior != digest:
            raise _DraftFailure(
                SegmentationErrorCode.DUPLICATE_ID,
                "deterministic canonical ID collision",
                object_ref=canonical_id,
            )
        self.full_hash_by_id[canonical_id] = digest
        return canonical_id


def _strict_json_object(text: str) -> dict[str, Any]:
    def reject_constant(token: str) -> None:
        raise ValueError(f"non-finite JSON number is forbidden: {token}")

    def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key is forbidden: {key!r}")
            result[key] = value
        return result

    parsed = json.loads(
        text,
        parse_constant=reject_constant,
        object_pairs_hook=unique_object,
    )
    if not isinstance(parsed, dict):
        raise ValueError("model response JSON root must be an object")
    return parsed


def _raw_output_hash(raw_output: str | Mapping[str, Any]) -> str:
    if isinstance(raw_output, str):
        return sha256_text(raw_output)
    return canonical_hash(raw_output)


def _validate_draft_json_schema(payload: dict[str, Any]) -> None:
    errors = sorted(
        _draft_schema_validator().iter_errors(payload),
        key=lambda error: tuple(str(item) for item in error.absolute_path),
    )
    if errors:
        raise _DraftFailure(
            SegmentationErrorCode.SCHEMA,
            "model response does not match the semantic segmentation draft JSON schema",
            details={
                "schema_errors": [
                    {
                        "path": list(error.absolute_path),
                        "validator": error.validator,
                        "message": error.message,
                    }
                    for error in errors
                ]
            },
        )


def _issue(code: SegmentationErrorCode, message: str, object_ref: str | None = None) -> SegmentationValidationIssue:
    return SegmentationValidationIssue(code=code, message=message, object_ref=object_ref)


def _validation_dump(report: SegmentationValidationReport) -> dict[str, Any]:
    return report.model_dump(mode="json")


def _semantic_model_dump(model: V6Model, excluded: set[str]) -> dict[str, Any]:
    payload = model.model_dump(mode="json")
    for field in excluded:
        payload.pop(field, None)
    return payload


def _normalized_segmentation_payload(
    *,
    segments: list[SemanticSegment],
    contexts: list[SegmentContext],
    utterances: list[V6Utterance],
    relations: list[DiscourseRelation],
    mentions: list[Mention],
    window_merge_ledger: list[WindowMergeLedger],
    coverage: SegmentationCoverage,
    review_flags: list[str],
    excluded_future_refs: list[str],
) -> dict[str, Any]:
    segment_payloads = [
        _semantic_model_dump(
            segment,
            {"segment_slot", "context_slot", "utterance_slots"},
        )
        for segment in segments
    ]
    context_payloads = [
        _semantic_model_dump(
            context,
            {
                "context_slot",
                "parent_context_slot",
                "covers_segment_slots",
            },
        )
        for context in contexts
    ]
    utterance_payloads = [
        _semantic_model_dump(
            utterance,
            {
                "speaker_mention_slot",
                "addressee_mention_slots",
                "parent_utterance_slot",
                "reported_content_span_refs",
                "evidence_slots",
            },
        )
        for utterance in utterances
    ]
    relation_payloads = [
        _semantic_model_dump(
            relation,
            {
                "discourse_relation_slot",
                "from_ref",
                "to_ref",
            },
        )
        for relation in relations
    ]
    return {
        "segments": sorted(
            segment_payloads,
            key=lambda item: (
                item["source_span"]["start"],
                item["source_span"]["end"],
                item["segment_id"],
            ),
        ),
        "contexts": sorted(context_payloads, key=canonical_hash),
        "utterances": sorted(utterance_payloads, key=canonical_hash),
        "discourse_relations": sorted(relation_payloads, key=canonical_hash),
        "mentions": sorted(
            (mention.model_dump(mode="json") for mention in mentions),
            key=canonical_hash,
        ),
        "window_merge_ledger": sorted(
            (entry.model_dump(mode="json") for entry in window_merge_ledger),
            key=canonical_hash,
        ),
        "coverage": coverage.model_dump(mode="json"),
        "review_flags": sorted(set(review_flags)),
        "excluded_future_refs": sorted(set(excluded_future_refs)),
    }


def _segmentation_fingerprint(
    *,
    segmentation_input: SegmentationInput,
    prompt_version: str,
    prompt_sha256: str,
    model_profile: str,
    segments: list[SemanticSegment],
    contexts: list[SegmentContext],
    utterances: list[V6Utterance],
    relations: list[DiscourseRelation],
    mentions: list[Mention],
    window_merge_ledger: list[WindowMergeLedger],
    coverage: SegmentationCoverage,
    review_flags: list[str],
    excluded_future_refs: list[str],
) -> str:
    normalized = _normalized_segmentation_payload(
        segments=segments,
        contexts=contexts,
        utterances=utterances,
        relations=relations,
        mentions=mentions,
        window_merge_ledger=window_merge_ledger,
        coverage=coverage,
        review_flags=review_flags,
        excluded_future_refs=excluded_future_refs,
    )
    return canonical_hash(
        {
            "contract_version": segmentation_input.contract_version,
            "source_sha256": segmentation_input.source_sha256,
            "decision_request_id": segmentation_input.decision_request_id,
            "decision_time": segmentation_input.decision_time.isoformat(),
            "evidence_cutoff": segmentation_input.evidence_cutoff.isoformat(),
            "schema_version": SEGMENTATION_SCHEMA_VERSION,
            "prompt_version": prompt_version,
            "prompt_sha256": prompt_sha256,
            "model_profile": model_profile,
            "ordered_segments": normalized["segments"],
            "ordered_contexts": normalized["contexts"],
            "ordered_utterances": normalized["utterances"],
            "ordered_discourse_relations": normalized["discourse_relations"],
            "ordered_mentions": normalized["mentions"],
            "ordered_window_merge_ledger": normalized["window_merge_ledger"],
            "coverage": normalized["coverage"],
            "review_flags": normalized["review_flags"],
            "excluded_future_refs": normalized["excluded_future_refs"],
        }
    )


def _snapshot(
    *,
    segmentation_input: SegmentationInput,
    prompt: SegmentationPrompt,
    now: datetime,
    provider: SegmentationProviderMetadata,
    status: str,
    segments: list[SemanticSegment],
    contexts: list[SegmentContext],
    utterances: list[V6Utterance],
    relations: list[DiscourseRelation],
    mentions: list[Mention],
    window_merge_ledger: list[WindowMergeLedger],
    coverage: SegmentationCoverage,
    review_flags: list[str],
    excluded_future_refs: list[str],
    raw_output_sha256: str | None,
    provenance: dict[str, Any],
) -> SemanticSegmentationSnapshot:
    fingerprint = _segmentation_fingerprint(
        segmentation_input=segmentation_input,
        prompt_version=prompt.prompt_version,
        prompt_sha256=prompt.prompt_sha256,
        model_profile=provider.model_profile,
        segments=segments,
        contexts=contexts,
        utterances=utterances,
        relations=relations,
        mentions=mentions,
        window_merge_ledger=window_merge_ledger,
        coverage=coverage,
        review_flags=review_flags,
        excluded_future_refs=excluded_future_refs,
    )
    segmentation_id = f"segmentation-{fingerprint[:24]}"
    normalized_payload = _normalized_segmentation_payload(
        segments=segments,
        contexts=contexts,
        utterances=utterances,
        relations=relations,
        mentions=mentions,
        window_merge_ledger=window_merge_ledger,
        coverage=coverage,
        review_flags=review_flags,
        excluded_future_refs=excluded_future_refs,
    )
    snapshot = SemanticSegmentationSnapshot(
        segmentation_id=segmentation_id,
        status=status,
        case_id=segmentation_input.case_id,
        document_id=segmentation_input.document_id,
        decision_request_id=segmentation_input.decision_request_id,
        decision_time=segmentation_input.decision_time,
        evidence_cutoff=segmentation_input.evidence_cutoff,
        source_sha256=raw_source_hash(segmentation_input.source_text),
        segments=segments,
        contexts=contexts,
        utterances=utterances,
        discourse_relations=relations,
        mentions=mentions,
        window_merge_ledger=window_merge_ledger,
        coverage=coverage,
        review_flags=sorted(set(review_flags)),
        excluded_future_refs=sorted(set(excluded_future_refs)),
        first_visible_at=segmentation_input.source_known_at,
        closed_at=segmentation_input.source_known_at,
        known_at=segmentation_input.source_known_at,
        segmentation_fingerprint=fingerprint,
        schema_version=SEGMENTATION_SCHEMA_VERSION,
        prompt_version=prompt.prompt_version,
        prompt_sha256=prompt.prompt_sha256,
        model_profile=provider.model_profile,
        input_sha256=prompt.input_sha256,
        raw_model_output_sha256=raw_output_sha256,
        normalized_output_sha256=canonical_hash(normalized_payload),
        created_at=now,
        provenance=provenance,
    )
    return deep_freeze_model(snapshot)


def _failed_snapshot(
    *,
    segmentation_input: SegmentationInput,
    prompt: SegmentationPrompt,
    now: datetime,
    provider: SegmentationProviderMetadata,
    failure: _DraftFailure,
    attempts: list[dict[str, Any]],
    raw_output_sha256: str | None,
    raw_output: Any | None = None,
) -> SemanticSegmentationSnapshot:
    coverage = SegmentationCoverage(
        span_partition_ok=False,
        non_whitespace_covered=False,
        overlap_span_ids=[],
        content_gap_spans=[],
        unbound_quote_span_ids=[],
        future_evidence_refs=[],
    )
    report = SegmentationValidationReport(
        ok=False,
        errors=[_issue(failure.code, failure.message, failure.object_ref)],
        segment_count=0,
        computed_non_whitespace_covered=False,
        source_sha256=raw_source_hash(segmentation_input.source_text),
    )
    provenance = {
        "adapter": attempts[-1]["adapter"] if attempts else "pre_adapter_validation",
        "provider_metadata": provider.model_dump(mode="json"),
        "prompt_version": prompt.prompt_version,
        "schema_sha256": prompt.schema_sha256,
        "registry_digest": prompt.registry_digest,
        "attempts": attempts,
        "validation_report": _validation_dump(report),
        "failure": {
            "code": failure.code.value,
            "message": failure.message,
            "object_ref": failure.object_ref,
            "details": failure.details,
        },
        "raw_output": copy.deepcopy(raw_output),
    }
    window_ledger = WindowMergeLedger(
        window_id=segmentation_input.window_id,
        global_start=segmentation_input.window_start,
        global_end=segmentation_input.window_end,
        source_sha256=segmentation_input.window_source_sha256,
        overlap_prior_window_ids=segmentation_input.overlap_prior_window_ids,
        accepted_segment_ids=[],
        duplicate_segment_ids=[],
        conflict_object_ids=[],
        review_flags=[failure.code.value],
        status=WindowMergeStatus.REJECTED,
    )
    return _snapshot(
        segmentation_input=segmentation_input,
        prompt=prompt,
        now=now,
        provider=provider,
        status="failed",
        segments=[],
        contexts=[],
        utterances=[],
        relations=[],
        mentions=[],
        window_merge_ledger=[window_ledger],
        coverage=coverage,
        review_flags=[failure.code.value],
        excluded_future_refs=[],
        raw_output_sha256=raw_output_sha256,
        provenance=provenance,
    )


def _require_unique_slots(draft: SemanticSegmentationDraft) -> None:
    collections = {
        "segment_slot": [item.segment_slot for item in draft.segments],
        "context_slot": [item.context_slot for item in draft.contexts],
        "utterance_slot": [item.utterance_slot for item in draft.utterances],
        "mention_slot": [item.mention_slot for item in draft.mentions],
        "discourse_relation_slot": [
            item.discourse_relation_slot for item in draft.discourse_relations
        ],
    }
    for field, values in collections.items():
        if len(values) != len(set(values)):
            raise _DraftFailure(
                SegmentationErrorCode.DUPLICATE_ID,
                f"duplicate {field} values",
            )


def _validate_identity(segmentation_input: SegmentationInput, draft: SemanticSegmentationDraft) -> None:
    if draft.contract_version != DRAFT_CONTRACT_VERSION:
        raise _DraftFailure(
            SegmentationErrorCode.SCHEMA,
            "unexpected segmentation draft contract version",
            details={"expected": DRAFT_CONTRACT_VERSION, "actual": draft.contract_version},
        )
    expected = {
        "case_id": segmentation_input.case_id,
        "document_id": segmentation_input.document_id,
        "decision_request_id": segmentation_input.decision_request_id,
    }
    for field, value in expected.items():
        actual = getattr(draft, field)
        if actual != value:
            raise _DraftFailure(
                SegmentationErrorCode.SCHEMA,
                f"draft {field} does not match segmentation input",
                object_ref=field,
                details={"expected": value, "actual": actual},
            )


def _validate_declared_segment_ordinals(draft: SemanticSegmentationDraft) -> None:
    ordinals = [segment.ordinal for segment in draft.segments]
    if len(ordinals) != len(set(ordinals)):
        raise _DraftFailure(
            SegmentationErrorCode.ORDER,
            "draft segment ordinals are not unique",
        )
    ordered_by_source = sorted(
        draft.segments,
        key=lambda segment: (segment.source_span.start, segment.source_span.end),
    )
    if [segment.ordinal for segment in ordered_by_source] != sorted(ordinals):
        raise _DraftFailure(
            SegmentationErrorCode.ORDER,
            "draft segment ordinals do not follow source order",
        )


def _resolved_span_id(
    reference: str,
    *,
    segment_slots: set[str],
    span_id_by_segment_slot: Mapping[str, str],
    span_ids: set[str],
    owner_ref: str,
) -> str:
    if reference in segment_slots:
        return span_id_by_segment_slot[reference]
    if reference in span_ids:
        return reference
    raise _DraftFailure(
        SegmentationErrorCode.REFERENCE,
        "span reference cannot be resolved to a segment span",
        object_ref=owner_ref,
        details={"reference": reference},
    )


def _resolve_span_refs(
    references: list[str],
    *,
    segment_slots: set[str],
    span_id_by_segment_slot: Mapping[str, str],
    span_ids: set[str],
    owner_ref: str,
) -> list[str]:
    return [
        _resolved_span_id(
            reference,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=owner_ref,
        )
        for reference in references
    ]


def _resolve_evidence_map(
    field_evidence: Mapping[str, list[str]],
    *,
    segment_slots: set[str],
    span_id_by_segment_slot: Mapping[str, str],
    span_ids: set[str],
    owner_ref: str,
    span_id_by_mention_slot: Mapping[str, str] | None = None,
) -> dict[str, list[str]]:
    resolved: dict[str, list[str]] = {}
    for field, references in field_evidence.items():
        values: list[str] = []
        for reference in references:
            if (
                span_id_by_mention_slot is not None
                and reference in span_id_by_mention_slot
            ):
                values.append(span_id_by_mention_slot[reference])
                continue
            values.append(
                _resolved_span_id(
                    reference,
                    segment_slots=segment_slots,
                    span_id_by_segment_slot=span_id_by_segment_slot,
                    span_ids=span_ids,
                    owner_ref=f"{owner_ref}.{field}",
                )
            )
        resolved[field] = values
    return resolved


def _fact_ref(object_ref: str) -> FactRef:
    return FactRef(
        fact_namespace="segmentation",
        fact_id=f"ref-{object_ref}",
        object_ref=object_ref,
        schema_version=SEGMENTATION_SCHEMA_VERSION,
    )


def _resolve_endpoint(
    endpoint: DraftFactEndpoint,
    *,
    segment_ids: Mapping[str, str],
    utterance_ids: Mapping[str, str],
    mention_ids: Mapping[str, str],
    owner_ref: str,
) -> FactRef:
    mapping = {
        "segment": segment_ids,
        "utterance": utterance_ids,
        "mention": mention_ids,
    }[endpoint.kind]
    resolved = mapping.get(endpoint.slot)
    if resolved is None:
        raise _DraftFailure(
            SegmentationErrorCode.RELATION_ENDPOINT,
            "discourse relation endpoint cannot be resolved",
            object_ref=owner_ref,
            details={"kind": endpoint.kind, "slot": endpoint.slot},
        )
    return _fact_ref(resolved)


def _component_group_ids(
    *,
    case_id: str,
    document_id: str,
    segment_ids: Mapping[str, str],
    utterance_to_segment: Mapping[str, str],
    mention_to_segment: Mapping[str, str],
    relations: list[DraftDiscourseRelation],
    allocator: _CanonicalIdAllocator,
) -> dict[str, str]:
    parent = {segment_slot: segment_slot for segment_slot in segment_ids}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    connected_relation_types = {
        "same_referent",
        "same_discourse_thread",
        "elaboration",
        "condition_consequence_candidate",
        "contrast",
        "correction_of",
        "repair_topic_link",
        "negation_scope",
        "quote_of",
        "reported_content_of",
        "frame_applies_to",
    }
    for relation in relations:
        if relation.relation_type not in connected_relation_types:
            continue
        endpoint_segments: list[str] = []
        for endpoint in (relation.from_ref, relation.to_ref):
            if endpoint.kind == "segment" and endpoint.slot in segment_ids:
                endpoint_segments.append(endpoint.slot)
            elif endpoint.kind == "utterance" and endpoint.slot in utterance_to_segment:
                endpoint_segments.append(utterance_to_segment[endpoint.slot])
            elif endpoint.kind == "mention" and endpoint.slot in mention_to_segment:
                endpoint_segments.append(mention_to_segment[endpoint.slot])
        if len(endpoint_segments) == 2:
            union(endpoint_segments[0], endpoint_segments[1])

    components: dict[str, list[str]] = {}
    for segment_slot, segment_id in segment_ids.items():
        components.setdefault(find(segment_slot), []).append(segment_id)
    group_by_segment: dict[str, str] = {}
    for root, members in components.items():
        group_id = allocator.allocate(
            "grp",
            {
                "object_type": "analysis_group",
                "case_id": case_id,
                "document_id": document_id,
                "segment_ids": sorted(members),
            },
        )
        for segment_slot in [slot for slot in segment_ids if find(slot) == root]:
            group_by_segment[segment_slot] = group_id
    return group_by_segment


def _derive_context_presentation_modes(
    draft: SemanticSegmentationDraft,
) -> dict[str, str]:
    modes: dict[str, set[str]] = {context.context_slot: set() for context in draft.contexts}
    for utterance in draft.utterances:
        if utterance.context_slot in modes:
            modes[utterance.context_slot].add(utterance.presentation_mode)
    return {
        context_slot: next(iter(values)) if len(values) == 1 else ("unknown" if values else "none")
        for context_slot, values in modes.items()
    }


def _relocate_mention_span(
    source_text: str,
    *,
    segment_start: int,
    segment_end: int,
    raw_start: int,
    raw_end: int,
    excerpt: str,
    label: str,
) -> tuple[int, int] | None:
    """Recover a source-verified mention span from a slightly wrong offset."""

    if (
        segment_start <= raw_start < raw_end <= segment_end
        and source_text[raw_start:raw_end] == excerpt
    ):
        return raw_start, raw_end

    candidates: set[tuple[int, int]] = set()
    for anchor in dict.fromkeys((excerpt, label)):
        if not isinstance(anchor, str) or not anchor:
            continue
        search_start = segment_start
        while search_start < segment_end:
            index = source_text.find(anchor, search_start, segment_end)
            if index < 0:
                break
            end = index + len(anchor)
            if index >= segment_start and end <= segment_end:
                candidates.add((index, end))
            search_start = index + 1
    if not candidates:
        return None
    return min(candidates, key=lambda item: (abs(item[0] - raw_start), item[0]))


def _normalize_draft(
    segmentation_input: SegmentationInput,
    draft: SemanticSegmentationDraft,
) -> tuple[
    list[SemanticSegment],
    list[SegmentContext],
    list[V6Utterance],
    list[DiscourseRelation],
    list[Mention],
    dict[str, str],
]:
    _validate_identity(segmentation_input, draft)
    _require_unique_slots(draft)
    _validate_declared_segment_ordinals(draft)
    source_text = segmentation_input.source_text
    source_known_at = segmentation_input.source_known_at
    allocator = _CanonicalIdAllocator()

    segment_slots = {segment.segment_slot for segment in draft.segments}
    context_slots = {context.context_slot for context in draft.contexts}
    utterance_slots = {utterance.utterance_slot for utterance in draft.utterances}
    mention_slots = {mention.mention_slot for mention in draft.mentions}

    segment_ids: dict[str, str] = {}
    span_by_segment_slot: dict[str, SpanRef] = {}
    for segment in draft.segments:
        start = segment.source_span.start
        end = segment.source_span.end
        if start < 0 or end > len(source_text) or end <= start:
            raise _DraftFailure(
                SegmentationErrorCode.SPAN_RANGE,
                "draft segment span is outside source text",
                object_ref=segment.segment_slot,
            )
        if start < segmentation_input.window_start or end > segmentation_input.window_end:
            raise _DraftFailure(
                SegmentationErrorCode.SPAN_RANGE,
                "draft segment crosses the active window",
                object_ref=segment.segment_slot,
            )
        excerpt = source_text[start:end]
        if segment.source_span.excerpt != excerpt:
            raise _DraftFailure(
                SegmentationErrorCode.SPAN_TEXT,
                "draft segment excerpt does not match source text",
                object_ref=segment.segment_slot,
            )
        span_hash = raw_span_hash(excerpt)
        span_id = allocator.allocate(
            "span",
            {
                "object_type": "span",
                "case_id": segmentation_input.case_id,
                "document_id": segmentation_input.document_id,
                "start": start,
                "end": end,
                "text_sha256": span_hash,
            },
        )
        span_by_segment_slot[segment.segment_slot] = SpanRef(
            span_id=span_id,
            document_id=segmentation_input.document_id,
            start=start,
            end=end,
            excerpt=excerpt,
            text_sha256=span_hash,
        )
        segment_id = allocator.allocate(
            "seg",
            {
                "object_type": "semantic_segment",
                "case_id": segmentation_input.case_id,
                "document_id": segmentation_input.document_id,
                "start": start,
                "end": end,
                "span_sha256": span_hash,
                "block_kind": segment.block_kind,
                "discourse_roles": [
                    role.model_dump(mode="json") for role in segment.discourse_roles
                ],
            },
        )
        segment_ids[segment.segment_slot] = segment_id
    if len(set(segment_ids.values())) != len(segment_ids):
        raise _DraftFailure(
            SegmentationErrorCode.DUPLICATE_ID,
            "multiple draft segments normalize to the same canonical segment",
        )
    span_ids = {span.span_id for span in span_by_segment_slot.values()}
    span_id_by_segment_slot = {
        slot: span.span_id for slot, span in span_by_segment_slot.items()
    }

    for segment in draft.segments:
        if segment.context_slot not in context_slots:
            raise _DraftFailure(
                SegmentationErrorCode.CONTEXT_PARENT,
                "draft segment references a missing context",
                object_ref=segment.segment_slot,
            )

    context_ids: dict[str, str] = {}
    for context in draft.contexts:
        unknown_covered = set(context.covers_segment_slots) - segment_slots
        if unknown_covered:
            raise _DraftFailure(
                SegmentationErrorCode.CONTENT_GAP,
                "draft context covers missing segments",
                object_ref=context.context_slot,
                details={"missing": sorted(unknown_covered)},
            )
        context_ids[context.context_slot] = allocator.allocate(
            "ctx",
            {
                "object_type": "segment_context",
                "case_id": segmentation_input.case_id,
                "document_id": segmentation_input.document_id,
                "parent_context_slot": context.parent_context_slot,
                "covers_segment_ids": sorted({
                    segment_ids[slot] for slot in context.covers_segment_slots
                }),
                "frame": context.frame,
                "frame_basis": context.frame_basis,
                "assertion_status": context.assertion_status,
                "audience_scope": context.audience_scope,
            },
        )
    for context in draft.contexts:
        if context.parent_context_slot is not None and context.parent_context_slot not in context_ids:
            if context.frame_basis != "inherited":
                raise _DraftFailure(
                    SegmentationErrorCode.CONTEXT_PARENT,
                    "draft context parent does not exist",
                    object_ref=context.context_slot,
                )
    context_by_draft_slot = {context.context_slot: context for context in draft.contexts}
    for segment in draft.segments:
        if segment.segment_slot not in context_by_draft_slot[segment.context_slot].covers_segment_slots:
            raise _DraftFailure(
                SegmentationErrorCode.CONTENT_GAP,
                "segment is not covered by its declared context",
                object_ref=segment.segment_slot,
            )

    mention_ids: dict[str, str] = {}
    mention_segment_slot: dict[str, str] = {}
    span_id_by_mention_slot: dict[str, str] = {}
    normalized_mentions: list[Mention] = []
    for mention in draft.mentions:
        if mention.segment_slot not in segment_ids:
            raise _DraftFailure(
                SegmentationErrorCode.REFERENCE,
                "draft mention references a missing segment",
                object_ref=mention.mention_slot,
            )
        raw_start = mention.source_span.start
        raw_end = mention.source_span.end
        raw_excerpt = mention.source_span.excerpt
        resolved_segment_slot = mention.segment_slot
        segment_span = span_by_segment_slot[resolved_segment_slot]
        if (
            raw_start < segment_span.start
            or raw_end > segment_span.end
        ):
            containing_segments = [
                slot
                for slot, candidate_span in span_by_segment_slot.items()
                if raw_start >= candidate_span.start and raw_end <= candidate_span.end
            ]
            if len(containing_segments) == 1:
                resolved_segment_slot = containing_segments[0]
                segment_span = span_by_segment_slot[resolved_segment_slot]
        if (
            raw_start < segment_span.start
            or raw_end > segment_span.end
            or raw_end <= raw_start
            or source_text[raw_start:raw_end] != raw_excerpt
        ):
            relocated = _relocate_mention_span(
                source_text,
                segment_start=segment_span.start,
                segment_end=segment_span.end,
                raw_start=raw_start,
                raw_end=raw_end,
                excerpt=raw_excerpt,
                label=mention.label,
            )
            if relocated is None:
                raise _DraftFailure(
                    SegmentationErrorCode.SPAN_TEXT,
                    "draft mention span is outside its segment or does not match source text",
                    object_ref=mention.mention_slot,
                )
            raw_start, raw_end = relocated
            raw_excerpt = source_text[raw_start:raw_end]
        mention_span_hash = raw_span_hash(raw_excerpt)
        mention_id = allocator.allocate(
            "men",
            {
                "object_type": "mention",
                "case_id": segmentation_input.case_id,
                "document_id": segmentation_input.document_id,
                "segment_id": segment_ids[resolved_segment_slot],
                "start": raw_start,
                "end": raw_end,
                "text_sha256": mention_span_hash,
                "label": mention.label,
                "kind_hint": mention.kind_hint,
            },
        )
        mention_ids[mention.mention_slot] = mention_id
        mention_segment_slot[mention.mention_slot] = resolved_segment_slot
        mention_span_id = allocator.allocate(
            "span",
            {
                "object_type": "mention_span",
                "case_id": segmentation_input.case_id,
                "document_id": segmentation_input.document_id,
                "start": raw_start,
                "end": raw_end,
                "text_sha256": mention_span_hash,
                "label": mention.label,
            },
        )
        span_id_by_mention_slot[mention.mention_slot] = mention_span_id
        normalized_mentions.append(
            Mention(
                mention_id=mention_id,
                segment_id=segment_ids[resolved_segment_slot],
                source_span=SpanRef(
                    span_id=mention_span_id,
                    document_id=segmentation_input.document_id,
                    start=raw_start,
                    end=raw_end,
                    excerpt=raw_excerpt,
                    text_sha256=mention_span_hash,
                ),
                label=mention.label,
                kind_hint=mention.kind_hint,
                field_evidence=_resolve_evidence_map(
                    mention.field_evidence,
                    segment_slots=segment_slots,
                    span_id_by_segment_slot=span_id_by_segment_slot,
                    span_ids=span_ids,
                    owner_ref=mention.mention_slot,
                    span_id_by_mention_slot=span_id_by_mention_slot,
                ),
            )
        )
    normalized_mentions.sort(key=lambda item: item.mention_id)

    utterance_ids: dict[str, str] = {}
    utterance_segment_slot: dict[str, str] = {}
    for utterance in draft.utterances:
        if utterance.segment_slot not in segment_ids:
            raise _DraftFailure(
                SegmentationErrorCode.REFERENCE,
                "draft utterance references a missing segment",
                object_ref=utterance.utterance_slot,
            )
        if utterance.context_slot not in context_ids:
            raise _DraftFailure(
                SegmentationErrorCode.CONTEXT_PARENT,
                "draft utterance references a missing context",
                object_ref=utterance.utterance_slot,
            )
        if utterance.parent_utterance_slot is not None and utterance.parent_utterance_slot not in utterance_slots:
            raise _DraftFailure(
                SegmentationErrorCode.REFERENCE,
                "draft utterance parent does not exist",
                object_ref=utterance.utterance_slot,
            )
        if utterance.speaker_mention_slot is not None and utterance.speaker_mention_slot not in mention_ids:
            raise _DraftFailure(
                SegmentationErrorCode.REFERENCE,
                "draft speaker mention does not exist",
                object_ref=utterance.utterance_slot,
            )
        if utterance.speaker_resolution == "explicit" and utterance.speaker_mention_slot is None:
            raise _DraftFailure(
                SegmentationErrorCode.REFERENCE,
                "explicit speaker resolution requires a speaker mention",
                object_ref=utterance.utterance_slot,
            )
        missing_addressees = set(utterance.addressee_mention_slots) - mention_slots
        if missing_addressees:
            raise _DraftFailure(
                SegmentationErrorCode.REFERENCE,
                "draft addressee mention does not exist",
                object_ref=utterance.utterance_slot,
                details={"missing": sorted(missing_addressees)},
            )
        if utterance.addressee_resolution == "explicit" and not utterance.addressee_mention_slots:
            raise _DraftFailure(
                SegmentationErrorCode.REFERENCE,
                "explicit addressee resolution requires an addressee mention",
                object_ref=utterance.utterance_slot,
            )
        source_span_ids = _resolve_span_refs(
            utterance.source_span_refs,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=utterance.utterance_slot,
        )
        reported_span_ids = _resolve_span_refs(
            utterance.reported_content_span_refs,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=utterance.utterance_slot,
        )
        utterance_id = allocator.allocate(
            "utt",
            {
                "object_type": "utterance",
                "case_id": segmentation_input.case_id,
                "document_id": segmentation_input.document_id,
                "segment_id": segment_ids[utterance.segment_slot],
                "source_span_ids": sorted(set(source_span_ids)),
                "utterance_kind": utterance.utterance_kind,
                "speaker_mention_slot": utterance.speaker_mention_slot,
                "addressee_mention_slots": sorted(set(utterance.addressee_mention_slots)),
                "presentation_mode": utterance.presentation_mode,
                "reported_content_span_ids": sorted(set(reported_span_ids)),
                "speaker_endorsement": utterance.speaker_endorsement,
            },
        )
        utterance_ids[utterance.utterance_slot] = utterance_id
        utterance_segment_slot[utterance.utterance_slot] = utterance.segment_slot

    for segment in draft.segments:
        declared = set(segment.utterance_slots)
        unknown = declared - utterance_slots
        if unknown:
            raise _DraftFailure(
                SegmentationErrorCode.REFERENCE,
                "draft segment declares missing utterances",
                object_ref=segment.segment_slot,
                details={"missing": sorted(unknown)},
            )
        actual = {
            utterance.utterance_slot
            for utterance in draft.utterances
            if utterance.segment_slot == segment.segment_slot
        }
        if actual != declared:
            raise _DraftFailure(
                SegmentationErrorCode.REFERENCE,
                "draft segment utterance slots disagree with utterance records",
                object_ref=segment.segment_slot,
                details={"declared": sorted(declared), "actual": sorted(actual)},
            )

    relation_ids: dict[str, str] = {}
    normalized_relations: list[DiscourseRelation] = []
    for relation in draft.discourse_relations:
        from_ref = _resolve_endpoint(
            relation.from_ref,
            segment_ids=segment_ids,
            utterance_ids=utterance_ids,
            mention_ids=mention_ids,
            owner_ref=relation.discourse_relation_slot,
        )
        to_ref = _resolve_endpoint(
            relation.to_ref,
            segment_ids=segment_ids,
            utterance_ids=utterance_ids,
            mention_ids=mention_ids,
            owner_ref=relation.discourse_relation_slot,
        )
        scope_span_ids = _resolve_span_refs(
            relation.relation_scope_span_refs,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=relation.discourse_relation_slot,
        )
        relation_id = allocator.allocate(
            "rel",
            {
                "object_type": "discourse_relation",
                "case_id": segmentation_input.case_id,
                "document_id": segmentation_input.document_id,
                "from_ref": from_ref.model_dump(mode="json"),
                "to_ref": to_ref.model_dump(mode="json"),
                "relation_type": relation.relation_type,
                "direction": relation.direction,
                "cue_type": relation.cue_type,
                "relation_scope_span_refs": sorted(set(scope_span_ids)),
            },
        )
        relation_ids[relation.discourse_relation_slot] = relation_id
        field_evidence = _resolve_evidence_map(
            relation.field_evidence,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=relation.discourse_relation_slot,
        )
        normalized_relations.append(
            DiscourseRelation(
                relation_id=relation_id,
                from_fact_ref=from_ref,
                to_fact_ref=to_ref,
                relation_type=relation.relation_type,
                direction=relation.direction,
                cue_type=relation.cue_type,
                relation_scope_span_refs=sorted(set(scope_span_ids)),
                first_visible_at=source_known_at,
                closed_at=source_known_at,
                known_at=source_known_at,
                evidence_refs=sorted({ref for refs in field_evidence.values() for ref in refs}),
                discourse_relation_slot=relation.discourse_relation_slot,
                from_ref=relation.from_ref.model_dump(mode="json"),
                to_ref=relation.to_ref.model_dump(mode="json"),
                field_evidence=field_evidence,
                confidence=relation.confidence,
                unknown_refs=relation.unknown_refs,
            )
        )

    for object_type, mapping in {
        "segment": segment_ids,
        "context": context_ids,
        "utterance": utterance_ids,
        "mention": mention_ids,
        "discourse_relation": relation_ids,
    }.items():
        if len(mapping) != len(set(mapping.values())):
            raise _DraftFailure(
                SegmentationErrorCode.DUPLICATE_ID,
                f"duplicate canonical {object_type} objects after normalization",
            )

    group_by_segment_slot = _component_group_ids(
        case_id=segmentation_input.case_id,
        document_id=segmentation_input.document_id,
        segment_ids=segment_ids,
        utterance_to_segment=utterance_segment_slot,
        mention_to_segment=mention_segment_slot,
        relations=draft.discourse_relations,
        allocator=allocator,
    )
    presentation_mode_by_context = _derive_context_presentation_modes(draft)
    context_by_slot = {context.context_slot: context for context in draft.contexts}
    normalized_contexts: list[SegmentContext] = []
    for context in draft.contexts:
        field_evidence = _resolve_evidence_map(
            context.field_evidence,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=context.context_slot,
            span_id_by_mention_slot=span_id_by_mention_slot,
        )
        anchor_span_refs = _resolve_span_refs(
            context.anchor_span_refs,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=context.context_slot,
        )
        normalized_contexts.append(
            SegmentContext(
                context_id=context_ids[context.context_slot],
                parent_context_id=(
                    context_ids.get(context.parent_context_slot)
                    if context.parent_context_slot is not None
                    else None
                ),
                covers_segment_ids=sorted({
                    segment_ids[slot] for slot in context.covers_segment_slots
                }),
                anchor_span_refs=anchor_span_refs,
                frame=context.frame,
                frame_basis=context.frame_basis,
                presentation_mode=presentation_mode_by_context[context.context_slot],
                assertion_status=context.assertion_status,
                audience_scope=context.audience_scope,
                first_visible_at=source_known_at,
                closed_at=source_known_at,
                known_at=source_known_at,
                evidence_refs=sorted(
                    {ref for refs in field_evidence.values() for ref in refs}
                    | set(anchor_span_refs)
                ),
                context_slot=context.context_slot,
                parent_context_slot=context.parent_context_slot,
                covers_segment_slots=context.covers_segment_slots,
                field_evidence=field_evidence,
                confidence=context.confidence,
                unknown_refs=context.unknown_refs,
            )
        )

    normalized_utterances: list[V6Utterance] = []
    for utterance in draft.utterances:
        context = context_by_slot[utterance.context_slot]
        field_evidence = _resolve_evidence_map(
            utterance.field_evidence,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=utterance.utterance_slot,
            span_id_by_mention_slot=span_id_by_mention_slot,
        )
        source_span_ids = _resolve_span_refs(
            utterance.source_span_refs,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=utterance.utterance_slot,
        )
        reported_span_ids = _resolve_span_refs(
            utterance.reported_content_span_refs,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=utterance.utterance_slot,
        )
        normalized_utterances.append(
            V6Utterance(
                utterance_id=utterance_ids[utterance.utterance_slot],
                segment_id=segment_ids[utterance.segment_slot],
                context_id=context_ids[utterance.context_slot],
                source_span_ids=sorted(set(source_span_ids)),
                speaker_entity_ref=(
                    _fact_ref(mention_ids[utterance.speaker_mention_slot])
                    if utterance.speaker_mention_slot is not None
                    else None
                ),
                addressee_entity_refs=[
                    _fact_ref(mention_ids[slot])
                    for slot in sorted(set(utterance.addressee_mention_slots))
                ],
                utterance_kind=utterance.utterance_kind,
                parent_utterance_id=(
                    utterance_ids[utterance.parent_utterance_slot]
                    if utterance.parent_utterance_slot is not None
                    else None
                ),
                presentation_mode=utterance.presentation_mode,
                reported_content_span_ids=sorted(set(reported_span_ids)),
                frame=context.frame,
                frame_parent_context_ref=(
                    context_ids.get(context.parent_context_slot)
                    if context.frame_basis == "inherited"
                    and context.parent_context_slot is not None
                    else None
                ),
                assertion_status=context.assertion_status,
                speaker_endorsement=utterance.speaker_endorsement,
                first_visible_at=source_known_at,
                closed_at=source_known_at,
                known_at=source_known_at,
                evidence_refs=sorted(
                    {ref for refs in field_evidence.values() for ref in refs}
                ),
                speaker_mention_slot=utterance.speaker_mention_slot,
                addressee_mention_slots=sorted(set(utterance.addressee_mention_slots)),
                parent_utterance_slot=utterance.parent_utterance_slot,
                reported_content_span_refs=utterance.reported_content_span_refs,
                field_evidence=field_evidence,
                confidence=utterance.confidence,
                unknown_refs=utterance.unknown_refs,
            )
        )

    normalized_segments: list[SemanticSegment] = []
    for segment in draft.segments:
        span = span_by_segment_slot[segment.segment_slot]
        field_evidence = _resolve_evidence_map(
            segment.field_evidence,
            segment_slots=segment_slots,
            span_id_by_segment_slot=span_id_by_segment_slot,
            span_ids=span_ids,
            owner_ref=segment.segment_slot,
            span_id_by_mention_slot=span_id_by_mention_slot,
        )
        discourse_roles = []
        for role in segment.discourse_roles:
            discourse_roles.append(
                {
                    "role": role.role,
                    "evidence_span_refs": _resolve_span_refs(
                        role.evidence_span_refs,
                        segment_slots=segment_slots,
                        span_id_by_segment_slot=span_id_by_segment_slot,
                        span_ids=span_ids,
                        owner_ref=segment.segment_slot,
                    ),
                }
            )
        utterance_ids_for_segment = sorted({
            utterance_ids[slot] for slot in segment.utterance_slots
        })
        normalized_segments.append(
            SemanticSegment(
                segment_id=segment_ids[segment.segment_slot],
                case_id=segmentation_input.case_id,
                document_id=segmentation_input.document_id,
                ordinal=segment.ordinal,
                source_span_id=span.span_id,
                source_span=span,
                span_sha256=span.text_sha256,
                block_kind=segment.block_kind,
                discourse_roles=discourse_roles,
                analysis_group_id=group_by_segment_slot[segment.segment_slot],
                context_id=context_ids[segment.context_slot],
                utterance_ids=utterance_ids_for_segment,
                first_visible_at=source_known_at,
                closed_at=source_known_at,
                known_at=source_known_at,
                evidence_refs=sorted(
                    {ref for refs in field_evidence.values() for ref in refs}
                ),
                segment_slot=segment.segment_slot,
                context_slot=segment.context_slot,
                utterance_slots=segment.utterance_slots,
                field_evidence=field_evidence,
                confidence=segment.confidence,
                unknown_refs=segment.unknown_refs,
            )
        )

    canonical_ids = dict(allocator.full_hash_by_id)
    normalized_segments.sort(
        key=lambda item: (item.source_span.start, item.source_span.end, item.segment_id)
    )
    normalized_segments = [
        segment.model_copy(update={"ordinal": index})
        for index, segment in enumerate(normalized_segments)
    ]
    normalized_contexts.sort(key=lambda item: item.context_id)
    normalized_utterances.sort(key=lambda item: item.utterance_id)
    normalized_relations.sort(key=lambda item: item.relation_id)
    return (
        normalized_segments,
        normalized_contexts,
        normalized_utterances,
        normalized_relations,
        normalized_mentions,
        canonical_ids,
    )


def _schema_failure_from_exception(exc: Exception) -> _DraftFailure:
    if isinstance(exc, _DraftFailure):
        return exc
    if isinstance(exc, ValidationError):
        return _DraftFailure(
            SegmentationErrorCode.SCHEMA,
            "model response does not match semantic segmentation draft schema",
            details={"validation_errors": exc.errors(include_url=False)},
        )
    if isinstance(exc, (json.JSONDecodeError, ValueError, TypeError)):
        return _DraftFailure(
            SegmentationErrorCode.SCHEMA,
            str(exc) or exc.__class__.__name__,
            details={"exception_type": exc.__class__.__name__},
        )
    return _DraftFailure(
        SegmentationErrorCode.SCHEMA,
        "semantic segmentation adapter failed",
        details={"exception_type": exc.__class__.__name__, "message": str(exc)},
    )


def _input_failure(segmentation_input: SegmentationInput) -> _DraftFailure | None:
    if segmentation_input.source_known_at > segmentation_input.evidence_cutoff:
        return _DraftFailure(
            SegmentationErrorCode.FUTURE_REF,
            "source_known_at is later than evidence_cutoff",
            object_ref="source_text",
        )
    if segmentation_input.evidence_cutoff > segmentation_input.decision_time:
        return _DraftFailure(
            SegmentationErrorCode.FUTURE_REF,
            "evidence_cutoff is later than decision_time",
            object_ref="decision_time",
        )
    if segmentation_input.source_sha256 != raw_source_hash(segmentation_input.source_text):
        return _DraftFailure(
            SegmentationErrorCode.SOURCE_HASH,
            "segmentation input source hash does not match source text",
            object_ref="source_text",
        )
    window_text = segmentation_input.source_text[
        segmentation_input.window_start : segmentation_input.window_end
    ]
    if segmentation_input.window_source_sha256 != raw_span_hash(window_text):
        return _DraftFailure(
            SegmentationErrorCode.SOURCE_HASH,
            "segmentation input window hash does not match window source",
            object_ref=segmentation_input.window_id,
        )
    for prior in segmentation_input.prior_context_manifest:
        if raw_span_hash(prior.excerpt) != prior.span_sha256:
            return _DraftFailure(
                SegmentationErrorCode.SPAN_TEXT,
                "prior context excerpt hash does not match",
                object_ref=prior.segment_ref or prior.utterance_ref or prior.context_ref,
            )
        if prior.known_at > segmentation_input.evidence_cutoff:
            return _DraftFailure(
                SegmentationErrorCode.FUTURE_REF,
                "prior context known_at is later than evidence_cutoff",
                object_ref=prior.segment_ref or prior.utterance_ref or prior.context_ref,
            )
    return None


def run_semantic_segmentation(
    segmentation_input: SegmentationInput,
    adapter: SegmentationModelAdapter,
    *,
    now: datetime,
    provider_metadata: SegmentationProviderMetadata | Mapping[str, Any] | None = None,
    max_repair_attempts: int = 1,
    contract_bundle: ContractBundle | None = None,
) -> SemanticSegmentationSnapshot:
    """Run pass0 once through an injected adapter and return an immutable snapshot.

    Schema, span, reference and validation failures are converted into a failed
    snapshot. Semantic ambiguity produces a partial or unknown snapshot. The
    function never calls a model itself and never retries more than once.
    """

    if max_repair_attempts not in (0, 1, 2):
        raise ValueError("max_repair_attempts must be between 0 and 2")
    if provider_metadata is None:
        provider = SegmentationProviderMetadata()
    elif isinstance(provider_metadata, SegmentationProviderMetadata):
        provider = provider_metadata
    else:
        provider = SegmentationProviderMetadata.model_validate(dict(provider_metadata))

    bundle = contract_bundle or load_contract_bundle()
    base_prompt = build_segmentation_prompt(segmentation_input, contract_bundle=bundle)
    pre_adapter_failure = _input_failure(segmentation_input)
    if pre_adapter_failure is not None:
        return _failed_snapshot(
            segmentation_input=segmentation_input,
            prompt=base_prompt,
            now=now,
            provider=provider,
            failure=pre_adapter_failure,
            attempts=[],
            raw_output_sha256=None,
        )
    boundary_report = validate_segmentation_window_boundaries([segmentation_input])
    if not boundary_report.ok:
        first = boundary_report.errors[0]
        return _failed_snapshot(
            segmentation_input=segmentation_input,
            prompt=base_prompt,
            now=now,
            provider=provider,
            failure=_DraftFailure(
                first.code,
                first.message,
                object_ref=first.object_ref,
                details={"boundary_errors": _validation_dump(boundary_report)["errors"]},
            ),
            attempts=[],
            raw_output_sha256=None,
        )

    attempts: list[dict[str, Any]] = []
    repair_feedback: dict[str, Any] | None = None
    last_raw_output: str | Mapping[str, Any] | None = None
    last_raw_sha256: str | None = None

    for attempt_index in range(max_repair_attempts + 1):
        current_prompt = (
            build_segmentation_prompt(
                segmentation_input,
                contract_bundle=bundle,
                repair_feedback=repair_feedback,
            )
            if repair_feedback is not None
            else base_prompt
        )
        prompt_payload = current_prompt.model_dump(mode="json")
        attempt_record: dict[str, Any] = {
            "attempt": attempt_index,
            "adapter": adapter.__class__.__name__,
            "prompt_sha256": current_prompt.prompt_sha256,
            "repair": repair_feedback is not None,
        }
        attempts.append(attempt_record)
        last_raw_output = None
        last_raw_sha256 = None
        try:
            raw_output = adapter.complete(copy.deepcopy(prompt_payload))
            if not isinstance(raw_output, (str, Mapping)):
                raise ValueError("adapter response must be a JSON string or mapping")
            last_raw_output = copy.deepcopy(raw_output)
            last_raw_sha256 = _raw_output_hash(raw_output)
            attempt_record["raw_model_output_sha256"] = last_raw_sha256
            parsed = _strict_json_object(raw_output) if isinstance(raw_output, str) else dict(raw_output)
            _validate_draft_json_schema(parsed)
            draft = SemanticSegmentationDraft.model_validate(parsed)
            (
                segments,
                contexts,
                utterances,
                relations,
                mentions,
                canonical_ids,
            ) = _normalize_draft(segmentation_input, draft)

            review_flags: list[str] = []
            if any(unknown.review_required for unknown in draft.declared_unknowns):
                review_flags.append(SegmentationErrorCode.AMBIGUOUS.value)
            if draft.declared_unknowns:
                review_flags.append("declared_unknown")
            if draft.declared_gaps:
                review_flags.append("declared_gap")
            semantic_ambiguity = any(
                utterance.speaker_resolution in {"pronoun_unresolved", "unknown"}
                or utterance.addressee_resolution == "unknown"
                or utterance.presentation_mode == "unknown"
                for utterance in draft.utterances
            ) or any(
                context.frame == "unknown"
                or context.assertion_status == "unknown"
                or context.audience_scope == "unknown"
                for context in draft.contexts
            )
            context_by_slot_for_review = {
                context.context_slot: context for context in draft.contexts
            }

            def has_inheritance_antecedent(utterance: Any) -> bool:
                context = context_by_slot_for_review[utterance.context_slot]
                prior_match = any(
                    prior.utterance_ref is not None or prior.context_ref is not None
                    for prior in segmentation_input.prior_context_manifest
                )
                return (
                    utterance.parent_utterance_slot is not None
                    or context.parent_context_slot is not None
                    or prior_match
                )

            inheritance_ambiguity = any(
                (
                    utterance.speaker_resolution == "inherited"
                    or utterance.addressee_resolution == "inherited"
                )
                and not has_inheritance_antecedent(utterance)
                for utterance in draft.utterances
            )
            host_evidence_ambiguity = any(
                (
                    utterance.speaker_resolution == "host_metadata"
                    and not (
                        utterance.field_evidence.get("speaker_resolution")
                        or utterance.field_evidence.get("host_metadata")
                        or utterance.field_evidence.get("speaker_host_metadata")
                    )
                )
                or (
                    utterance.addressee_resolution == "host_metadata"
                    and not (
                        utterance.field_evidence.get("addressee_resolution")
                        or utterance.field_evidence.get("host_metadata")
                        or utterance.field_evidence.get("addressee_host_metadata")
                    )
                )
                for utterance in draft.utterances
            )
            special_frames = {
                "fiction",
                "hypothetical",
                "satire",
                "security_exercise",
            }
            special_frame_evidence_missing = any(
                context.frame in special_frames
                and context.frame_basis == "explicit"
                and not context.field_evidence.get("frame")
                for context in draft.contexts
            )
            special_frame_unknown_basis = any(
                context.frame in special_frames and context.frame_basis == "unknown"
                for context in draft.contexts
            )
            inherited_frame_conflict = any(
                context.frame_basis == "inherited"
                and (
                    context.parent_context_slot is None
                    or context.parent_context_slot not in context_by_slot_for_review
                    or context_by_slot_for_review[context.parent_context_slot].frame
                    != context.frame
                )
                for context in draft.contexts
            )
            canonical_context_by_id = {
                context.context_id: context for context in contexts
            }
            frame_parent_ref_missing = any(
                canonical_context_by_id[utterance.context_id].frame_basis
                == "inherited"
                and utterance.frame_parent_context_ref is None
                for utterance in utterances
            )
            semantic_ambiguity = (
                semantic_ambiguity
                or inheritance_ambiguity
                or host_evidence_ambiguity
            )
            frame_ambiguity = any(
                context.frame_basis == "inherited" and context.parent_context_id is None
                for context in contexts
            ) or any(
                utterance.presentation_mode == "nested_quote"
                and utterance.parent_utterance_id is None
                for utterance in utterances
            ) or (
                special_frame_evidence_missing
                or special_frame_unknown_basis
                or inherited_frame_conflict
                or frame_parent_ref_missing
            )
            if semantic_ambiguity:
                review_flags.append(SegmentationErrorCode.AMBIGUOUS.value)
                review_flags.append("semantic_ambiguity")
            if frame_ambiguity:
                review_flags.append(SegmentationErrorCode.FRAME_CONFLICT.value)
            is_full_window = (
                segmentation_input.window_start == 0
                and segmentation_input.window_end == len(segmentation_input.source_text)
            )
            status = (
                "partial"
                if draft.declared_unknowns
                or draft.declared_gaps
                or semantic_ambiguity
                or frame_ambiguity
                or not is_full_window
                else "complete"
            )
            if not is_full_window:
                review_flags.append("window_merge_required")
            window_ledger = WindowMergeLedger(
                window_id=segmentation_input.window_id,
                global_start=segmentation_input.window_start,
                global_end=segmentation_input.window_end,
                source_sha256=segmentation_input.window_source_sha256,
                overlap_prior_window_ids=segmentation_input.overlap_prior_window_ids,
                accepted_segment_ids=sorted(segment.segment_id for segment in segments),
                duplicate_segment_ids=[],
                conflict_object_ids=[],
                review_flags=sorted(set(review_flags)),
                status=(
                    WindowMergeStatus.REVIEW
                    if semantic_ambiguity
                    or frame_ambiguity
                    or any(unknown.review_required for unknown in draft.declared_unknowns)
                    or bool(draft.declared_gaps)
                    else WindowMergeStatus.ACCEPTED
                ),
            )
            local_text = segmentation_input.source_text[
                segmentation_input.window_start : segmentation_input.window_end
            ]
            coverage = SegmentationCoverage(
                span_partition_ok=True,
                non_whitespace_covered=bool(segments) or not local_text.strip(),
                overlap_span_ids=[],
                content_gap_spans=[],
                unbound_quote_span_ids=[],
                future_evidence_refs=[],
            )
            draft_report = validate_semantic_segmentation_snapshot(
                segmentation_input.source_text,
                {
                    "segmentation_id": "pre-validation",
                    "status": status,
                    "case_id": segmentation_input.case_id,
                    "document_id": segmentation_input.document_id,
                    "decision_request_id": segmentation_input.decision_request_id,
                    "decision_time": segmentation_input.decision_time,
                    "evidence_cutoff": segmentation_input.evidence_cutoff,
                    "source_sha256": raw_source_hash(segmentation_input.source_text),
                    "segments": [item.model_dump(mode="json") for item in segments],
                    "contexts": [item.model_dump(mode="json") for item in contexts],
                    "utterances": [item.model_dump(mode="json") for item in utterances],
                    "discourse_relations": [item.model_dump(mode="json") for item in relations],
                    "mentions": [item.model_dump(mode="json") for item in mentions],
                    "window_merge_ledger": [window_ledger.model_dump(mode="json")],
                    "coverage": coverage.model_dump(mode="json"),
                    "review_flags": sorted(set(review_flags)),
                    "excluded_future_refs": [],
                    "first_visible_at": segmentation_input.source_known_at,
                    "closed_at": segmentation_input.source_known_at,
                    "known_at": segmentation_input.source_known_at,
                    "segmentation_fingerprint": "pre-validation",
                },
                source_known_at=segmentation_input.source_known_at,
                coverage_start=segmentation_input.window_start,
                coverage_end=segmentation_input.window_end,
            )
            if not draft_report.ok:
                first = draft_report.errors[0]
                raise _DraftFailure(
                    first.code,
                    first.message,
                    object_ref=first.object_ref,
                    details={"validation_errors": _validation_dump(draft_report)["errors"]},
                )
            if hasattr(adapter, "mark_last_attempt"):
                adapter.mark_last_attempt(status="valid")
            attempt_record["outcome"] = "accepted"
            provenance = {
                "adapter": adapter.__class__.__name__,
                "provider_metadata": provider.model_dump(mode="json"),
                "prompt_version": current_prompt.prompt_version,
                "schema_sha256": current_prompt.schema_sha256,
                "registry_digest": current_prompt.registry_digest,
                "attempts": attempts,
                "validation_report": _validation_dump(draft_report),
                "canonical_id_hashes": canonical_ids,
                "raw_output": copy.deepcopy(last_raw_output),
                "declared_unknowns": [
                    unknown.model_dump(mode="json") for unknown in draft.declared_unknowns
                ],
                "declared_gaps": [
                    gap.model_dump(mode="json") for gap in draft.declared_gaps
                ],
            }
            return _snapshot(
                segmentation_input=segmentation_input,
                prompt=current_prompt,
                now=now,
                provider=provider,
                status=status,
                segments=segments,
                contexts=contexts,
                utterances=utterances,
                relations=relations,
                mentions=mentions,
                window_merge_ledger=[window_ledger],
                coverage=coverage,
                review_flags=review_flags,
                excluded_future_refs=[],
                raw_output_sha256=last_raw_sha256,
                provenance=provenance,
            )
        except Exception as exc:  # Adapter and payload failures must fail closed.
            if hasattr(adapter, "mark_last_attempt"):
                adapter.mark_last_attempt(
                    status="invalid",
                    errors=[f"{type(exc).__name__}: {exc}"],
                )
            failure = _schema_failure_from_exception(exc)
            attempt_record["outcome"] = "failed"
            attempt_record["error"] = {
                "code": failure.code.value,
                "message": failure.message,
                "object_ref": failure.object_ref,
                "details": failure.details,
            }
            if attempt_index < max_repair_attempts:
                detail_text = json.dumps(
                    failure.details,
                    ensure_ascii=False,
                    sort_keys=True,
                )[:4000]
                repair_feedback = {
                    "previous_error_code": failure.code.value,
                    "previous_error_message": failure.message,
                    "previous_error_object_ref": failure.object_ref,
                    "previous_error_details": detail_text,
                    "required_action": "return one corrected JSON draft matching the schema",
                }
                continue
            snapshot = _failed_snapshot(
                segmentation_input=segmentation_input,
                prompt=current_prompt,
                now=now,
                provider=provider,
                failure=failure,
                attempts=attempts,
                raw_output_sha256=last_raw_sha256,
                raw_output=last_raw_output,
            )
            return snapshot

    raise AssertionError("segmentation attempt loop exited without a result")


def _coverage_gap_spans(
    source_text: str,
    covered: list[bool],
    document_id: str,
) -> list[SpanRef]:
    gaps: list[SpanRef] = []
    index = 0
    while index < len(source_text):
        if source_text[index].isspace() or covered[index]:
            index += 1
            continue
        start = index
        while index < len(source_text) and not source_text[index].isspace() and not covered[index]:
            index += 1
        excerpt = source_text[start:index]
        digest = raw_span_hash(excerpt)
        gaps.append(
            SpanRef(
                span_id=f"gap-{digest[:24]}",
                document_id=document_id,
                start=start,
                end=index,
                excerpt=excerpt,
                text_sha256=digest,
            )
        )
    return gaps


def _merge_semantic_signature(model: V6Model, object_type: str) -> str:
    payload = model.model_dump(mode="json")
    if object_type == "segment":
        payload.pop("ordinal", None)
        for field in (
            "segment_slot",
            "context_slot",
            "utterance_slots",
            "analysis_group_id",
        ):
            payload.pop(field, None)
    elif object_type == "context":
        for field in ("context_slot", "parent_context_slot", "covers_segment_slots"):
            payload.pop(field, None)
    elif object_type == "utterance":
        for field in (
            "speaker_mention_slot",
            "addressee_mention_slots",
            "parent_utterance_slot",
            "reported_content_span_refs",
            "evidence_slots",
        ):
            payload.pop(field, None)
    elif object_type == "relation":
        for field in ("discourse_relation_slot", "from_ref", "to_ref"):
            payload.pop(field, None)
    return canonical_hash(payload)


def _canonical_analysis_groups(
    segments: Sequence[SemanticSegment],
    utterances: Sequence[V6Utterance],
    mentions: Sequence[Mention],
    relations: Sequence[DiscourseRelation],
    *,
    case_id: str,
    document_id: str,
) -> list[SemanticSegment]:
    segment_ids = [segment.segment_id for segment in segments]
    parent = {segment_id: segment_id for segment_id in segment_ids}

    def find(item: str) -> str:
        while parent[item] != item:
            parent[item] = parent[parent[item]]
            item = parent[item]
        return item

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    utterance_to_segment = {
        utterance.utterance_id: utterance.segment_id for utterance in utterances
    }
    mention_to_segment = {
        mention.mention_id: mention.segment_id for mention in mentions
    }
    connected_types = {
        "same_referent",
        "same_discourse_thread",
        "elaboration",
        "condition_consequence_candidate",
        "contrast",
        "correction_of",
        "repair_topic_link",
        "negation_scope",
        "quote_of",
        "reported_content_of",
        "frame_applies_to",
    }
    for relation in relations:
        if relation.relation_type not in connected_types:
            continue
        endpoint_segments: list[str] = []
        for endpoint in (relation.from_fact_ref, relation.to_fact_ref):
            object_ref = endpoint.object_ref
            if object_ref in parent:
                endpoint_segments.append(object_ref)
            elif object_ref in utterance_to_segment:
                endpoint_segments.append(utterance_to_segment[object_ref])
            elif object_ref in mention_to_segment:
                endpoint_segments.append(mention_to_segment[object_ref])
        if len(endpoint_segments) == 2 and endpoint_segments[0] in parent and endpoint_segments[1] in parent:
            union(endpoint_segments[0], endpoint_segments[1])

    components: dict[str, list[str]] = {}
    for segment_id in segment_ids:
        components.setdefault(find(segment_id), []).append(segment_id)
    group_by_segment: dict[str, str] = {}
    for members in components.values():
        group_id = "grp-{}".format(
            canonical_hash(
                {
                    "object_type": "analysis_group",
                    "case_id": case_id,
                    "document_id": document_id,
                    "segment_ids": sorted(members),
                }
            )[:24]
        )
        for segment_id in members:
            group_by_segment[segment_id] = group_id
    return [
        segment.model_copy(update={"analysis_group_id": group_by_segment[segment.segment_id]})
        for segment in segments
    ]


def _pre_adapter_window_failure(
    segmentation_inputs: Sequence[SegmentationInput],
    *,
    now: datetime,
    provider: SegmentationProviderMetadata,
    contract_bundle: ContractBundle,
    failure_codes: Sequence[SegmentationErrorCode],
    details: dict[str, Any],
) -> SemanticSegmentationSnapshot:
    ordered = sorted(
        segmentation_inputs,
        key=lambda item: (item.window_start, item.window_end, item.window_id),
    )
    first_input = ordered[0]
    prompts = [
        build_segmentation_prompt(item, contract_bundle=contract_bundle)
        for item in ordered
    ]
    combined_prompt_sha256 = canonical_hash(sorted(prompt.prompt_sha256 for prompt in prompts))
    source_text = first_input.source_text
    unbound_quote_span_ids = [
        f"quote-{quote.start}-{quote.end}"
        for quote in scan_quotes(source_text).spans
        if not any(
            item.window_start <= quote.start and quote.end <= item.window_end
            for item in ordered
        )
    ]
    coverage = SegmentationCoverage(
        span_partition_ok=False,
        non_whitespace_covered=False,
        overlap_span_ids=[],
        content_gap_spans=_coverage_gap_spans(
            source_text,
            [False] * len(source_text),
            first_input.document_id,
        ),
        unbound_quote_span_ids=unbound_quote_span_ids,
        future_evidence_refs=[],
    )
    review_flags = sorted(
        {
            code.value if isinstance(code, SegmentationErrorCode) else str(code)
            for code in failure_codes
        }
    )
    ledger = [
        WindowMergeLedger(
            window_id=item.window_id,
            global_start=item.window_start,
            global_end=item.window_end,
            source_sha256=item.window_source_sha256,
            overlap_prior_window_ids=item.overlap_prior_window_ids,
            accepted_segment_ids=[],
            duplicate_segment_ids=[],
            conflict_object_ids=[],
            review_flags=review_flags,
            status=WindowMergeStatus.REJECTED,
        )
        for item in ordered
    ]
    fingerprint = _segmentation_fingerprint(
        segmentation_input=first_input,
        prompt_version=PROMPT_VERSION,
        prompt_sha256=combined_prompt_sha256,
        model_profile=provider.model_profile,
        segments=[],
        contexts=[],
        utterances=[],
        relations=[],
        mentions=[],
        window_merge_ledger=ledger,
        coverage=coverage,
        review_flags=review_flags,
        excluded_future_refs=[],
    )
    normalized_payload = _normalized_segmentation_payload(
        segments=[],
        contexts=[],
        utterances=[],
        relations=[],
        mentions=[],
        window_merge_ledger=ledger,
        coverage=coverage,
        review_flags=review_flags,
        excluded_future_refs=[],
    )
    snapshot = SemanticSegmentationSnapshot(
        segmentation_id=f"segmentation-{fingerprint[:24]}",
        status="failed",
        case_id=first_input.case_id,
        document_id=first_input.document_id,
        decision_request_id=first_input.decision_request_id,
        decision_time=first_input.decision_time,
        evidence_cutoff=first_input.evidence_cutoff,
        source_sha256=raw_source_hash(source_text),
        segments=[],
        contexts=[],
        utterances=[],
        discourse_relations=[],
        mentions=[],
        window_merge_ledger=ledger,
        coverage=coverage,
        review_flags=review_flags,
        excluded_future_refs=[],
        first_visible_at=first_input.source_known_at,
        closed_at=first_input.source_known_at,
        known_at=first_input.source_known_at,
        segmentation_fingerprint=fingerprint,
        schema_version=SEGMENTATION_SCHEMA_VERSION,
        prompt_version=PROMPT_VERSION,
        prompt_sha256=combined_prompt_sha256,
        model_profile=provider.model_profile,
        input_sha256=canonical_hash(
            [item.model_dump(mode="json") for item in ordered]
        ),
        raw_model_output_sha256=None,
        normalized_output_sha256=canonical_hash(normalized_payload),
        created_at=now,
        provenance={
            "orchestrator": "pre_adapter_window_validation",
            "details": details,
        },
    )
    return deep_freeze_model(snapshot)


_RELATION_BOUNDARY_CUES = (
    "如果",
    "要是",
    "假如",
    "否则",
    "不然",
    "因为",
    "所以",
    "但是",
    "必须",
    "要求",
    "规定",
    "禁止",
    "允许",
    "汇报",
    "控制",
    "拿走",
    "打断",
    "不",
    "没",
    "未",
    "别",
    "他",
    "她",
    "它",
    "这",
    "那",
    "其",
    "该",
)


def validate_segmentation_window_boundaries(
    segmentation_inputs: Sequence[SegmentationInput],
    *,
    require_overlap_for_relations: bool = False,
) -> SegmentationValidationReport:
    """Reject windows that cut words, quotes or relation-bearing text."""

    errors: list[SegmentationValidationIssue] = []
    if not segmentation_inputs:
        return SegmentationValidationReport(
            ok=False,
            errors=[_issue(SegmentationErrorCode.SCHEMA, "no segmentation windows supplied")],
        )
    ids = [item.window_id for item in segmentation_inputs]
    if len(ids) != len(set(ids)):
        errors.append(_issue(SegmentationErrorCode.DUPLICATE_ID, "duplicate window ID"))
    source_text = segmentation_inputs[0].source_text
    source_hash = raw_source_hash(source_text)
    for item in segmentation_inputs:
        if item.source_text != source_text:
            errors.append(_issue(SegmentationErrorCode.SCHEMA, "windows use different source text", item.window_id))
            continue
        if (
            item.window_start < 0
            or item.window_end > len(source_text)
            or item.window_end <= item.window_start
        ):
            errors.append(_issue(SegmentationErrorCode.SPAN_RANGE, "window is outside source text", item.window_id))
            continue
        hint_boundaries = {
            position
            for hint in item.boundary_hints
            for position in (hint.start, hint.end)
        }
        quote_spans = scan_quotes(source_text).spans
        cue_spans = [
            (match_start, match_start + len(cue))
            for cue in _RELATION_BOUNDARY_CUES
            for match_start in range(0, len(source_text))
            if source_text.startswith(cue, match_start)
        ]
        for boundary in {item.window_start, item.window_end}:
            if boundary <= 0 or boundary >= len(source_text):
                continue
            if any(span.start < boundary < span.end for span in quote_spans):
                errors.append(_issue(SegmentationErrorCode.QUOTE_UNBOUND, "window boundary cuts a quote", item.window_id))
            left = source_text[boundary - 1]
            right = source_text[boundary]
            if left.isalnum() and right.isalnum():
                errors.append(_issue(SegmentationErrorCode.AMBIGUOUS, "window boundary cuts a word", item.window_id))
            if any(start < boundary < end for start, end in cue_spans):
                errors.append(_issue(SegmentationErrorCode.AMBIGUOUS, "window boundary cuts a relation cue", item.window_id))
            if (
                boundary not in hint_boundaries
                and not left.isspace()
                and not right.isspace()
                and left not in "。！？!?；;，,、:："
                and right not in "。！？!?；;，,、:："
            ):
                errors.append(_issue(SegmentationErrorCode.AMBIGUOUS, "window boundary has no safe boundary hint", item.window_id))
            if require_overlap_for_relations:
                has_overlap = any(
                    other.window_start < boundary < other.window_end
                    for other in segmentation_inputs
                    if other.window_id != item.window_id
                )
                if not has_overlap:
                    errors.append(
                        _issue(
                            SegmentationErrorCode.AMBIGUOUS,
                            "window boundary requires overlap",
                            item.window_id,
                        )
                    )
    unique_errors: list[SegmentationValidationIssue] = []
    seen = set()
    for error in errors:
        key = (error.code, error.message, error.object_ref)
        if key not in seen:
            seen.add(key)
            unique_errors.append(error)
    return SegmentationValidationReport(
        ok=not unique_errors,
        errors=unique_errors,
        source_sha256=source_hash,
    )


def run_semantic_segmentation_windows(
    segmentation_inputs: Sequence[SegmentationInput],
    adapters: SegmentationModelAdapter | Sequence[SegmentationModelAdapter],
    *,
    now: datetime,
    provider_metadata: SegmentationProviderMetadata | Mapping[str, Any] | None = None,
    max_repair_attempts: int = 0,
    contract_bundle: ContractBundle | None = None,
    planner_review_flags: Sequence[str] = (),
) -> SemanticSegmentationSnapshot:
    """Run bounded windows and merge them into one immutable document snapshot."""

    if not segmentation_inputs:
        raise ValueError("at least one segmentation window is required")
    if provider_metadata is None:
        provider = SegmentationProviderMetadata()
    elif isinstance(provider_metadata, SegmentationProviderMetadata):
        provider = provider_metadata
    else:
        provider = SegmentationProviderMetadata.model_validate(dict(provider_metadata))
    bundle = contract_bundle or load_contract_bundle()
    if isinstance(adapters, Sequence) and not isinstance(adapters, (str, bytes)) and not isinstance(adapters, Mapping):
        adapter_list = list(adapters)
        if len(adapter_list) != len(segmentation_inputs):
            raise ValueError("one adapter must be supplied for each window")
    else:
        adapter_list = [adapters for _ in segmentation_inputs]

    pairs = sorted(
        zip(segmentation_inputs, adapter_list, strict=True),
        key=lambda pair: (pair[0].window_start, pair[0].window_end, pair[0].window_id),
    )
    first_input = pairs[0][0]
    if len({item.window_id for item, _ in pairs}) != len(pairs):
        return _pre_adapter_window_failure(
            segmentation_inputs,
            now=now,
            provider=provider,
            contract_bundle=bundle,
            failure_codes=[SegmentationErrorCode.DUPLICATE_ID],
            details={"reason": "window IDs must be unique"},
        )
    shared_context_ok = True
    for item, _ in pairs[1:]:
        if (
            item.source_text != first_input.source_text
            or item.case_id != first_input.case_id
            or item.document_id != first_input.document_id
            or item.decision_request_id != first_input.decision_request_id
            or item.decision_time != first_input.decision_time
            or item.evidence_cutoff != first_input.evidence_cutoff
            or item.source_known_at != first_input.source_known_at
            or item.contract_version != first_input.contract_version
            or item.locale != first_input.locale
        ):
            shared_context_ok = False
    if not shared_context_ok:
        return _pre_adapter_window_failure(
            segmentation_inputs,
            now=now,
            provider=provider,
            contract_bundle=bundle,
            failure_codes=[SegmentationErrorCode.SCHEMA],
            details={"reason": "segmentation windows must share source and decision context"},
        )
    boundary_report = validate_segmentation_window_boundaries(
        segmentation_inputs,
        require_overlap_for_relations=True,
    )
    if not boundary_report.ok:
        return _pre_adapter_window_failure(
            segmentation_inputs,
            now=now,
            provider=provider,
            contract_bundle=bundle,
            failure_codes=[error.code for error in boundary_report.errors],
            details={"boundary_errors": _validation_dump(boundary_report)["errors"]},
        )

    window_contract_issues: set[str] = set()
    for index, (left, _) in enumerate(pairs):
        for right, _ in pairs[index + 1 :]:
            do_overlap = (
                left.window_start < right.window_end
                and right.window_start < left.window_end
            )
            if do_overlap and left.window_id not in right.overlap_prior_window_ids:
                window_contract_issues.add(right.window_id)
        for prior_id in left.overlap_prior_window_ids:
            prior = next((item for item, _ in pairs if item.window_id == prior_id), None)
            if prior is None or not (
                prior.window_start < left.window_end
                and left.window_start < prior.window_end
            ):
                window_contract_issues.add(left.window_id)

    window_snapshots = [
        run_semantic_segmentation(
            item,
            adapter,
            now=now,
                provider_metadata=provider,
            max_repair_attempts=max_repair_attempts,
                contract_bundle=bundle,
        )
        for item, adapter in pairs
    ]

    segments_by_id: dict[str, Any] = {}
    contexts_by_id: dict[str, Any] = {}
    utterances_by_id: dict[str, Any] = {}
    relations_by_id: dict[str, Any] = {}
    mentions_by_id: dict[str, Any] = {}
    seen_signatures: dict[str, dict[str, str]] = {
        "segment": {},
        "context": {},
        "utterance": {},
        "relation": {},
        "mention": {},
    }
    ledger_entries: list[WindowMergeLedger] = []
    planner_flags = tuple(sorted(set(planner_review_flags)))
    review_flags: set[str] = set(planner_flags)

    for item, child in zip((entry[0] for entry in pairs), window_snapshots, strict=True):
        if child.status == "failed":
            ledger_entries.append(
                WindowMergeLedger(
                    window_id=item.window_id,
                    global_start=item.window_start,
                    global_end=item.window_end,
                    source_sha256=item.window_source_sha256,
                    overlap_prior_window_ids=item.overlap_prior_window_ids,
                    accepted_segment_ids=[],
                    duplicate_segment_ids=[],
                    conflict_object_ids=[],
                    review_flags=sorted(set(child.review_flags) | set(planner_flags)),
                    status=WindowMergeStatus.REJECTED,
                )
            )
            review_flags.update(child.review_flags)
            continue
        accepted: list[str] = []
        duplicates: list[str] = []
        conflict_ids: list[str] = []
        for segment in child.segments:
            signature = _merge_semantic_signature(segment, "segment")
            prior_signature = seen_signatures["segment"].get(segment.segment_id)
            if prior_signature is None:
                seen_signatures["segment"][segment.segment_id] = signature
                segments_by_id[segment.segment_id] = segment
                accepted.append(segment.segment_id)
            elif prior_signature == signature:
                duplicates.append(segment.segment_id)
            else:
                conflict_ids.append(segment.segment_id)
        for object_type, items, id_field, target in (
            ("context", child.contexts, "context_id", contexts_by_id),
            ("utterance", child.utterances, "utterance_id", utterances_by_id),
            ("relation", child.discourse_relations, "relation_id", relations_by_id),
            ("mention", child.mentions, "mention_id", mentions_by_id),
        ):
            for member in items:
                object_id = getattr(member, id_field)
                signature = _merge_semantic_signature(member, object_type)
                prior_signature = seen_signatures[object_type].get(object_id)
                if prior_signature is None:
                    seen_signatures[object_type][object_id] = signature
                    target[object_id] = member
                elif prior_signature != signature:
                    conflict_ids.append(object_id)
        child_review_flags = set(child.review_flags) - {"window_merge_required"}
        if item.window_id in window_contract_issues:
            child_review_flags.add(SegmentationErrorCode.AMBIGUOUS.value)
        if conflict_ids:
            child_review_flags.add(SegmentationErrorCode.AMBIGUOUS.value)
        if planner_flags:
            child_review_flags.update(planner_flags)
        child_has_review = bool(child_review_flags)
        if child_has_review:
            review_flags.update(child_review_flags)
        ledger_status = (
            WindowMergeStatus.REVIEW
            if child_has_review
            else (WindowMergeStatus.MERGED if duplicates else WindowMergeStatus.ACCEPTED)
        )
        ledger_entries.append(
            WindowMergeLedger(
                window_id=item.window_id,
                global_start=item.window_start,
                global_end=item.window_end,
                source_sha256=item.window_source_sha256,
                overlap_prior_window_ids=item.overlap_prior_window_ids,
                accepted_segment_ids=sorted(accepted),
                duplicate_segment_ids=sorted(duplicates),
                conflict_object_ids=sorted(set(conflict_ids)),
                review_flags=sorted(child_review_flags),
                status=ledger_status,
            )
        )

    segments = sorted(
        segments_by_id.values(),
        key=lambda segment: (segment.source_span.start, segment.source_span.end, segment.segment_id),
    )
    segments = [
        segment.model_copy(update={"ordinal": index})
        for index, segment in enumerate(segments)
    ]
    contexts = sorted(contexts_by_id.values(), key=lambda item: item.context_id)
    utterances = sorted(utterances_by_id.values(), key=lambda item: item.utterance_id)
    relations = sorted(relations_by_id.values(), key=lambda item: item.relation_id)
    mentions = sorted(mentions_by_id.values(), key=lambda item: item.mention_id)
    segments = _canonical_analysis_groups(
        segments,
        utterances,
        mentions,
        relations,
        case_id=first_input.case_id,
        document_id=first_input.document_id,
    )

    source_text = first_input.source_text
    covered = [False] * len(source_text)
    overlap_ids: list[str] = []
    intervals: list[tuple[int, int, str]] = []
    for segment in segments:
        start = segment.source_span.start
        end = segment.source_span.end
        intervals.append((start, end, segment.segment_id))
        for index in range(start, end):
            covered[index] = True
    intervals.sort()
    for left, right in zip(intervals, intervals[1:]):
        if right[0] < left[1]:
            overlap_ids.append(right[2])
    content_gaps = _coverage_gap_spans(source_text, covered, first_input.document_id)
    unbound_quote_ids = []
    for quote in scan_quotes(source_text).spans:
        if not any(
            entry.global_start <= quote.start and quote.end <= entry.global_end
            for entry in ledger_entries
        ):
            unbound_quote_ids.append(f"quote-{quote.start}-{quote.end}")
    non_whitespace_covered = not content_gaps
    span_partition_ok = not overlap_ids
    structural_failure = (
        not non_whitespace_covered
        or not span_partition_ok
        or bool(unbound_quote_ids)
        or any(entry.status == WindowMergeStatus.REJECTED for entry in ledger_entries)
    )
    if overlap_ids:
        review_flags.add(SegmentationErrorCode.OVERLAP.value)
    if content_gaps:
        review_flags.add(SegmentationErrorCode.CONTENT_GAP.value)
    if unbound_quote_ids:
        review_flags.add(SegmentationErrorCode.QUOTE_UNBOUND.value)
    coverage = SegmentationCoverage(
        span_partition_ok=span_partition_ok,
        non_whitespace_covered=non_whitespace_covered,
        overlap_span_ids=sorted(overlap_ids),
        content_gap_spans=content_gaps,
        unbound_quote_span_ids=sorted(unbound_quote_ids),
        future_evidence_refs=[],
    )
    if structural_failure:
        status = "failed"
    elif any(entry.status == WindowMergeStatus.REVIEW for entry in ledger_entries) or review_flags:
        status = "partial"
    else:
        status = "complete"
    prompt_hashes = sorted(
        child.prompt_sha256 for child in window_snapshots if child.prompt_sha256 is not None
    )
    combined_prompt_sha256 = canonical_hash(prompt_hashes)
    model_profiles = {
        child.model_profile for child in window_snapshots if child.model_profile is not None
    }
    model_profile = next(iter(model_profiles)) if len(model_profiles) == 1 else "mixed"
    def build_snapshot(final_status: str, final_review_flags: set[str]) -> SemanticSegmentationSnapshot:
        sorted_flags = sorted(final_review_flags)
        fingerprint = _segmentation_fingerprint(
            segmentation_input=first_input,
            prompt_version=PROMPT_VERSION,
            prompt_sha256=combined_prompt_sha256,
            model_profile=model_profile,
            segments=segments,
            contexts=contexts,
            utterances=utterances,
            relations=relations,
            mentions=mentions,
            window_merge_ledger=ledger_entries,
            coverage=coverage,
            review_flags=sorted_flags,
            excluded_future_refs=[],
        )
        normalized_payload = _normalized_segmentation_payload(
            segments=segments,
            contexts=contexts,
            utterances=utterances,
            relations=relations,
            mentions=mentions,
            window_merge_ledger=ledger_entries,
            coverage=coverage,
            review_flags=sorted_flags,
            excluded_future_refs=[],
        )
        return SemanticSegmentationSnapshot(
            segmentation_id=f"segmentation-{fingerprint[:24]}",
            status=final_status,
            case_id=first_input.case_id,
            document_id=first_input.document_id,
            decision_request_id=first_input.decision_request_id,
            decision_time=first_input.decision_time,
            evidence_cutoff=first_input.evidence_cutoff,
            source_sha256=raw_source_hash(source_text),
            segments=segments,
            contexts=contexts,
            utterances=utterances,
            discourse_relations=relations,
            mentions=mentions,
            window_merge_ledger=ledger_entries,
            coverage=coverage,
            review_flags=sorted_flags,
            excluded_future_refs=[],
            first_visible_at=first_input.source_known_at,
            closed_at=first_input.source_known_at,
            known_at=first_input.source_known_at,
            segmentation_fingerprint=fingerprint,
            schema_version=SEGMENTATION_SCHEMA_VERSION,
            prompt_version=PROMPT_VERSION,
            prompt_sha256=combined_prompt_sha256,
            model_profile=model_profile,
            input_sha256=canonical_hash(
                [item.model_dump(mode="json") for item in segmentation_inputs]
            ),
            raw_model_output_sha256=canonical_hash(
                sorted(
                    child.raw_model_output_sha256
                    for child in window_snapshots
                    if child.raw_model_output_sha256 is not None
                )
            ),
            normalized_output_sha256=canonical_hash(normalized_payload),
            created_at=now,
            provenance={
                "orchestrator": "run_semantic_segmentation_windows",
                "window_snapshot_ids": [child.segmentation_id for child in window_snapshots],
                "window_statuses": [child.status for child in window_snapshots],
            },
        )

    snapshot = build_snapshot(status, review_flags)
    report = validate_semantic_segmentation_snapshot(source_text, snapshot)
    if not report.ok and status != "failed":
        snapshot = build_snapshot(
            "failed",
            review_flags | {error.code for error in report.errors},
        )
    return deep_freeze_model(snapshot)
