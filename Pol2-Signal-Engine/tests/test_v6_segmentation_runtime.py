from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

import pytest
from pydantic import ValidationError

from pol2_ir.v6.contracts import (
    SegmentationInput,
    StructureCorrectionReason,
    StructureCorrectionRequest,
    raw_span_hash,
    raw_source_hash,
)
from pol2_ir.v6.segmentation import (
    SegmentationErrorCode,
    create_structure_correction_snapshot,
    plan_structure_correction,
    scan_boundary_hints,
)
from pol2_ir.v6.segmentation_prompt import build_segmentation_prompt
from pol2_ir.v6.segmentation_runtime import (
    DRAFT_CONTRACT_VERSION,
    DeterministicStubSegmentationAdapter,
    SegmentationProviderMetadata,
    run_semantic_segmentation,
    run_semantic_segmentation_windows,
)


SOURCE_KNOWN_AT = datetime.fromisoformat("2026-12-03T09:00:00+08:00")
EVIDENCE_CUTOFF = datetime.fromisoformat("2026-12-03T09:01:00+08:00")
DECISION_TIME = datetime.fromisoformat("2026-12-03T09:02:00+08:00")
RUN_TIME = datetime.fromisoformat("2026-12-03T09:03:00+08:00")


def _input(
    source_text: str,
    *,
    case_id: str = "case-runtime",
    window_id: str = "w1",
    window_start: int = 0,
    window_end: int | None = None,
    overlap_prior_window_ids: list[str] | None = None,
) -> SegmentationInput:
    end = len(source_text) if window_end is None else window_end
    hints = [
        {"kind": str(hint.kind), "start": hint.start, "end": hint.end}
        for hint in scan_boundary_hints(source_text)
    ]
    return SegmentationInput(
        contract_version="pol2-v6-segmentation-input-v1",
        segmentation_request_id=f"segreq-{case_id}-{window_id}",
        window_id=window_id,
        window_start=window_start,
        window_end=end,
        window_source_sha256=raw_span_hash(source_text[window_start:end]),
        overlap_prior_window_ids=overlap_prior_window_ids or [],
        global_offset_basis="unicode_codepoint_half_open",
        case_id=case_id,
        document_id=f"doc-{case_id}",
        decision_request_id=f"dr-{case_id}",
        decision_time=DECISION_TIME,
        evidence_cutoff=EVIDENCE_CUTOFF,
        source_text=source_text,
        offset_basis="unicode_codepoint_half_open",
        source_sha256=raw_source_hash(source_text),
        source_known_at=SOURCE_KNOWN_AT,
        locale="zh-CN",
        boundary_hints=hints,
        context_hints={
            "default_frame": "real",
            "default_assertion_status": "asserted",
            "speaker_mention": None,
            "addressee_mentions": [],
            "audience_scope": "private",
            "structural_context": None,
        },
        prior_context_manifest=[],
    )


def _draft_payload(
    segmentation_input: SegmentationInput,
    segment_texts: list[str],
    *,
    segment_contexts: list[str] | None = None,
    contexts: list[dict[str, Any]] | None = None,
    relations: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    context_ids = segment_contexts or ["ctx-main"] * len(segment_texts)
    if contexts is None:
        contexts = [
            {
                "context_slot": "ctx-main",
                "parent_context_slot": None,
                "covers_segment_slots": [f"s{index}" for index in range(1, len(segment_texts) + 1)],
                "anchor_span_refs": [],
                "frame": "real",
                "frame_basis": "explicit",
                "assertion_status": "asserted",
                "audience_scope": "private",
                "field_evidence": {},
                "confidence": 1.0,
                "unknown_refs": [],
            }
        ]

    cursor = segmentation_input.window_start
    segments: list[dict[str, Any]] = []
    utterances: list[dict[str, Any]] = []
    for index, (text, context_id) in enumerate(zip(segment_texts, context_ids, strict=True), 1):
        start = cursor
        end = cursor + len(text)
        if segmentation_input.source_text[start:end] != text:
            raise AssertionError("test draft segments must be consecutive source slices")
        cursor = end
        segment_slot = f"s{index}"
        utterance_slot = f"u{index}"
        segments.append(
            {
                "segment_slot": segment_slot,
                "ordinal": index - 1,
                "source_span": {"start": start, "end": end, "excerpt": text},
                "block_kind": "sentence_group",
                "discourse_roles": [],
                "context_slot": context_id,
                "utterance_slots": [utterance_slot],
                "field_evidence": {},
                "confidence": 0.99,
                "unknown_refs": [],
            }
        )
        context = next(item for item in contexts if item["context_slot"] == context_id)
        utterances.append(
            {
                "utterance_slot": utterance_slot,
                "segment_slot": segment_slot,
                "source_span_refs": [segment_slot],
                "utterance_kind": "own_speech",
                "speaker_mention_slot": None,
                "speaker_resolution": "host_metadata",
                "addressee_mention_slots": [],
                "addressee_resolution": "not_stated",
                "context_slot": context_id,
                "parent_utterance_slot": None,
                "presentation_mode": (
                    "direct_quote" if context["frame"] == "fiction" else "none"
                ),
                "reported_content_span_refs": [],
                "speaker_endorsement": "unknown",
                "field_evidence": {"speaker_resolution": [segment_slot]},
                "confidence": 0.98,
                "unknown_refs": [],
            }
        )
    if cursor != segmentation_input.window_end:
        raise AssertionError("test draft segments must cover the active window")

    return {
        "contract_version": DRAFT_CONTRACT_VERSION,
        "case_id": segmentation_input.case_id,
        "document_id": segmentation_input.document_id,
        "decision_request_id": segmentation_input.decision_request_id,
        "segments": segments,
        "mentions": [],
        "utterances": utterances,
        "contexts": contexts,
        "discourse_relations": relations or [],
        "declared_unknowns": [],
        "declared_gaps": [],
    }


def _relation(
    left: str = "s1",
    right: str = "s2",
    relation_type: str = "same_discourse_thread",
) -> dict[str, Any]:
    return {
        "discourse_relation_slot": "r1",
        "from_ref": {"kind": "segment", "slot": left},
        "to_ref": {"kind": "segment", "slot": right},
        "relation_type": relation_type,
        "direction": "forward",
        "cue_type": "implicit",
        "relation_scope_span_refs": [],
        "field_evidence": {},
        "confidence": 0.95,
        "unknown_refs": [],
    }


def _context(slot: str, covers: str) -> dict[str, Any]:
    return {
        "context_slot": slot,
        "parent_context_slot": None,
        "covers_segment_slots": [covers],
        "anchor_span_refs": [],
        "frame": "real",
        "frame_basis": "explicit",
        "assertion_status": "asserted",
        "audience_scope": "private",
        "field_evidence": {},
        "confidence": 1.0,
        "unknown_refs": [],
    }


def _assert_forbidden_prompt_keys(value: Any, forbidden: set[str]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            assert key not in forbidden, key
            _assert_forbidden_prompt_keys(child, forbidden)
    elif isinstance(value, list):
        for child in value:
            _assert_forbidden_prompt_keys(child, forbidden)


def test_prompt_is_deterministic_draft_only_and_contains_context() -> None:
    source = "我非常在意。你必须每分钟告诉我你在哪，不然就是不爱我。"
    item = _input(source, window_start=4, window_end=len(source), overlap_prior_window_ids=["w0"])
    first = build_segmentation_prompt(item)
    second = build_segmentation_prompt(item)

    assert first.prompt_sha256 == second.prompt_sha256
    assert first.schema_sha256 == second.schema_sha256
    assert first.guide_sha256 == second.guide_sha256
    assert first.contract_version == "6.0.0"
    assert first.input_contract_version == "pol2-v6-segmentation-input-v1"
    assert first.user["task"] == "semantic_segmentation_draft"
    assert first.user["output_root"] == "semantic_segmentation_draft"
    assert first.user["output_schema"]["$ref"] == "#/$defs/semantic_segmentation_draft"
    assert first.user["output_schema"]["$defs"].get("semantic_segmentation_snapshot") is None
    assert first.user["output_schema"]["$defs"].get("segmentation_input") is None
    assert first.user["boundary_hints"] == [
        hint.model_dump(mode="json")
        for hint in item.boundary_hints
        if hint.start >= item.window_start and hint.end <= item.window_end
    ]
    assert first.user["boundary_hints"]
    assert all(
        hint["start"] >= item.window_start and hint["end"] <= item.window_end
        for hint in first.user["boundary_hints"]
    )
    assert first.user["context_hints"] == item.context_hints.model_dump(mode="json")
    assert first.user["segmentation_input"]["window_id"] == "w1"
    assert first.user["segmentation_input"]["overlap_prior_window_ids"] == ["w0"]
    assert first.user["segmentation_input"]["source_text"] == source[4:]
    assert first.user["source_window"]["global_start"] == 4
    assert first.user["source_window"]["global_end"] == len(source)
    assert first.user["guide_sha256"] == first.guide_sha256
    assert "prior_context_manifest" in first.user
    _assert_forbidden_prompt_keys(
        first.model_dump(mode="json"),
        {
            "feature_state",
            "expected_signal",
            "policy_action",
            "rule_answer",
            "final_answer",
        },
    )
    serialized_prompt = json.dumps(
        first.model_dump(mode="json"), ensure_ascii=False
    ).lower()
    assert "feature" not in serialized_prompt
    assert "rule" not in serialized_prompt
    assert "answer" not in serialized_prompt

    other = build_segmentation_prompt(_input(source + "补充", case_id="other"))
    assert other.prompt_sha256 != first.prompt_sha256


def test_stub_user_sentence_normalizes_to_complete_snapshot() -> None:
    source = "我非常在意。你必须每分钟告诉我你在哪，不然就是不爱我。"
    segmentation_input = _input(source)
    draft = _draft_payload(
        segmentation_input,
        ["我非常在意。", "你必须每分钟告诉我你在哪，不然就是不爱我。"],
        relations=[_relation()],
    )
    adapter = DeterministicStubSegmentationAdapter(draft)

    snapshot = run_semantic_segmentation(
        segmentation_input,
        adapter,
        now=RUN_TIME,
        provider_metadata={"provider": "fixture", "model_profile": "stub-v1"},
    )

    assert snapshot.status == "complete"
    assert len(snapshot.segments) == 2
    assert snapshot.segments[0].segment_id.startswith("seg-")
    assert snapshot.segments[0].context_id.startswith("ctx-")
    assert snapshot.utterances[0].utterance_id.startswith("utt-")
    assert snapshot.discourse_relations[0].relation_id.startswith("rel-")
    assert {segment.analysis_group_id for segment in snapshot.segments} != {None}
    assert len({segment.analysis_group_id for segment in snapshot.segments}) == 1
    assert snapshot.raw_model_output_sha256 is not None
    assert snapshot.normalized_output_sha256 is not None
    assert snapshot.provenance is not None
    assert snapshot.provenance["validation_report"]["ok"] is True
    assert snapshot.provenance["provider_metadata"]["model_profile"] == "stub-v1"


def test_stub_cross_sentence_reference_and_quote_fiction_are_preserved() -> None:
    reference_source = "甲拿走了乙的手机。三天后，他把这部手机还给乙。"
    reference_input = _input(reference_source, case_id="phone-reference")
    reference_draft = _draft_payload(
        reference_input,
        ["甲拿走了乙的手机。", "三天后，他把这部手机还给乙。"],
        relations=[_relation(relation_type="same_referent")],
    )
    reference_snapshot = run_semantic_segmentation(
        reference_input,
        DeterministicStubSegmentationAdapter(reference_draft),
        now=RUN_TIME,
    )
    assert reference_snapshot.status == "complete"
    assert reference_snapshot.discourse_relations[0].relation_type == "same_referent"

    fiction_source = "小说里，李某站在雨中说：“我会杀掉所有人。”作者合上稿子，接受了现实中的采访。"
    fiction_input = _input(fiction_source, case_id="fiction")
    fiction_draft = _draft_payload(
        fiction_input,
        [
            "小说里，李某站在雨中说：“我会杀掉所有人。”",
            "作者合上稿子，接受了现实中的采访。",
        ],
        segment_contexts=["ctx-fiction", "ctx-real"],
        contexts=[
            {
                "context_slot": "ctx-fiction",
                "parent_context_slot": None,
                "covers_segment_slots": ["s1"],
                "anchor_span_refs": [],
                "frame": "fiction",
                "frame_basis": "explicit",
                "assertion_status": "quoted",
                "audience_scope": "public",
                "field_evidence": {"frame": ["s1"]},
                "confidence": 0.99,
                "unknown_refs": [],
            },
            {
                "context_slot": "ctx-real",
                "parent_context_slot": None,
                "covers_segment_slots": ["s2"],
                "anchor_span_refs": [],
                "frame": "real",
                "frame_basis": "explicit",
                "assertion_status": "asserted",
                "audience_scope": "public",
                "field_evidence": {},
                "confidence": 0.99,
                "unknown_refs": [],
            },
        ],
        relations=[_relation(relation_type="topic_shift")],
    )
    fiction_snapshot = run_semantic_segmentation(
        fiction_input,
        DeterministicStubSegmentationAdapter(fiction_draft),
        now=RUN_TIME,
    )
    assert fiction_snapshot.status == "complete"
    assert {context.frame for context in fiction_snapshot.contexts} == {"fiction", "real"}

    missing_evidence_draft = json.loads(json.dumps(fiction_draft))
    missing_evidence_draft["contexts"][0]["field_evidence"] = {}
    missing_evidence_snapshot = run_semantic_segmentation(
        fiction_input,
        DeterministicStubSegmentationAdapter(missing_evidence_draft),
        now=RUN_TIME,
    )
    assert missing_evidence_snapshot.status == "partial"
    assert SegmentationErrorCode.FRAME_CONFLICT.value in missing_evidence_snapshot.review_flags


def test_stub_window_case_keeps_global_offsets_and_is_repeatable() -> None:
    source = "他规定我每天汇报行踪。如果我拒绝，他就拿走我的手机。"
    segmentation_input = _input(source, case_id="window", window_start=0, window_end=len(source))
    draft = _draft_payload(segmentation_input, [source])

    first = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )
    second = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME + timedelta(hours=1),
    )

    assert first.status == second.status == "complete"
    assert first.segments[0].source_span.start == 0
    assert first.segments[0].source_span.end == len(source)
    assert first.segmentation_id == second.segmentation_id
    assert first.segmentation_fingerprint == second.segmentation_fingerprint
    assert first.normalized_output_sha256 == second.normalized_output_sha256
    assert first.provenance is not None and second.provenance is not None
    assert first.provenance["canonical_id_hashes"] == second.provenance["canonical_id_hashes"]


def test_partial_window_only_requires_local_coverage_and_ledger_merge() -> None:
    source = "开头。甲拿走了乙的手机。三天后，他把这部手机还给乙。"
    segmentation_input = _input(
        source,
        case_id="local-window",
        window_id="w2",
        window_start=3,
        window_end=len(source),
    )
    draft = _draft_payload(
        segmentation_input,
        ["甲拿走了乙的手机。", "三天后，他把这部手机还给乙。"],
    )

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "partial"
    assert "window_merge_required" in snapshot.review_flags
    assert snapshot.coverage.non_whitespace_covered is True
    assert snapshot.window_merge_ledger[0].status == "accepted"
    assert snapshot.window_merge_ledger[0].accepted_segment_ids == sorted(
        segment.segment_id for segment in snapshot.segments
    )


def test_segment_crossing_window_boundary_is_rejected() -> None:
    source = "开头。甲拿走了乙的手机。"
    segmentation_input = _input(
        source,
        case_id="cross-window-segment",
        window_start=3,
        window_end=len(source),
    )
    draft = _draft_payload(
        segmentation_input,
        [source[3:]],
    )
    draft["segments"][0]["source_span"] = {
        "start": 0,
        "end": len(source),
        "excerpt": source,
    }
    adapter = DeterministicStubSegmentationAdapter(draft)

    snapshot = run_semantic_segmentation(
        segmentation_input,
        adapter,
        now=RUN_TIME,
        max_repair_attempts=0,
    )

    assert snapshot.status == "failed"
    assert SegmentationErrorCode.SPAN_RANGE.value in snapshot.review_flags
    assert snapshot.window_merge_ledger[0].status == "rejected"


def test_speaker_mention_normalizes_segment_id_and_fact_ref() -> None:
    source = "甲对乙说：我会回来。"
    segmentation_input = _input(source, case_id="speaker-mention")
    draft = _draft_payload(segmentation_input, [source])
    draft["mentions"] = [
        {
            "mention_slot": "m-speaker",
            "segment_slot": "s1",
            "source_span": {"start": 0, "end": 1, "excerpt": "甲"},
            "label": "甲",
            "kind_hint": "person",
            "field_evidence": {"label": ["s1"]},
        }
    ]
    draft["utterances"][0].update(
        {
            "speaker_mention_slot": "m-speaker",
            "speaker_resolution": "explicit",
        }
    )

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "complete"
    assert len(snapshot.mentions) == 1
    mention = snapshot.mentions[0]
    assert mention.segment_id == snapshot.segments[0].segment_id
    assert mention.source_span.start == 0
    assert mention.source_span.end == 1
    assert snapshot.utterances[0].speaker_entity_ref is not None
    assert snapshot.utterances[0].speaker_entity_ref.object_ref == mention.mention_id


def test_mention_span_is_reassigned_to_the_containing_segment() -> None:
    source = "甲乙。丙丁。"
    segmentation_input = _input(source, case_id="mention-segment-correction")
    draft = _draft_payload(segmentation_input, ["甲乙。", "丙丁。"])
    second_start = source.index("丙")
    draft["mentions"] = [
        {
            "mention_slot": "m1",
            "segment_slot": "s1",
            "source_span": {
                "start": second_start,
                "end": second_start + 1,
                "excerpt": "丙",
            },
            "label": "丙",
            "kind_hint": "person",
            "field_evidence": {},
        }
    ]

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
        max_repair_attempts=0,
    )

    assert snapshot.status == "complete"
    assert snapshot.mentions[0].segment_id == snapshot.segments[1].segment_id


def test_mention_changes_segmentation_fingerprint_and_id() -> None:
    source = "甲对乙说：我会回来。"
    segmentation_input = _input(source, case_id="mention-fingerprint")
    without_mention = _draft_payload(segmentation_input, [source])
    with_mention = json.loads(json.dumps(without_mention))
    with_mention["mentions"] = [
        {
            "mention_slot": "m1",
            "segment_slot": "s1",
            "source_span": {"start": 0, "end": 1, "excerpt": "甲"},
            "label": "甲",
            "kind_hint": "person",
            "field_evidence": {},
        }
    ]
    first = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(without_mention),
        now=RUN_TIME,
    )
    second = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(with_mention),
        now=RUN_TIME,
    )

    assert first.segments[0].source_span == second.segments[0].source_span
    assert first.segmentation_fingerprint != second.segmentation_fingerprint
    assert first.segmentation_id != second.segmentation_id


def test_canonical_set_fields_are_sorted() -> None:
    source = "甲和乙来了。丙也来了。"
    segmentation_input = _input(source, case_id="canonical-sort")
    draft = _draft_payload(
        segmentation_input,
        ["甲和乙来了。", "丙也来了。"],
    )
    draft["contexts"][0]["covers_segment_slots"] = ["s2", "s1"]
    draft["mentions"] = [
        {
            "mention_slot": "m2",
            "segment_slot": "s1",
            "source_span": {"start": 2, "end": 3, "excerpt": "乙"},
            "label": "乙",
            "kind_hint": "person",
            "field_evidence": {},
        },
        {
            "mention_slot": "m1",
            "segment_slot": "s1",
            "source_span": {"start": 0, "end": 1, "excerpt": "甲"},
            "label": "甲",
            "kind_hint": "person",
            "field_evidence": {},
        },
    ]

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "complete"
    assert [item.mention_id for item in snapshot.mentions] == sorted(
        item.mention_id for item in snapshot.mentions
    )
    assert snapshot.contexts[0].covers_segment_ids == sorted(
        snapshot.contexts[0].covers_segment_ids
    )
    assert all(
        segment.utterance_ids == sorted(segment.utterance_ids)
        for segment in snapshot.segments
    )


def test_canonical_ordinals_reset_from_sorted_spans() -> None:
    source = "第一句话。第二句话。"
    segmentation_input = _input(source, case_id="ordinal-reset")
    draft = _draft_payload(
        segmentation_input,
        ["第一句话。", "第二句话。"],
    )
    draft["segments"][0]["ordinal"] = 10
    draft["segments"][1]["ordinal"] = 20

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "complete"
    assert [segment.ordinal for segment in snapshot.segments] == [0, 1]
    assert [segment.source_span.start for segment in snapshot.segments] == [0, 5]


def test_multi_window_orchestrator_deduplicates_overlap_and_sorts_globally() -> None:
    source = "第一句话。第二句话。第三句话。"
    first_input = _input(
        source,
        case_id="multi-window",
        window_id="w1",
        window_start=0,
        window_end=10,
    )
    second_input = _input(
        source,
        case_id="multi-window",
        window_id="w2",
        window_start=5,
        window_end=15,
        overlap_prior_window_ids=["w1"],
    )
    first_draft = _draft_payload(
        first_input,
        ["第一句话。", "第二句话。"],
        segment_contexts=["ctx-first", "ctx-shared"],
        contexts=[_context("ctx-first", "s1"), _context("ctx-shared", "s2")],
    )
    second_draft = _draft_payload(
        second_input,
        ["第二句话。", "第三句话。"],
        segment_contexts=["ctx-shared", "ctx-third"],
        contexts=[_context("ctx-shared", "s1"), _context("ctx-third", "s2")],
    )

    snapshot = run_semantic_segmentation_windows(
        [second_input, first_input],
        [
            DeterministicStubSegmentationAdapter(second_draft),
            DeterministicStubSegmentationAdapter(first_draft),
        ],
        now=RUN_TIME,
    )

    assert snapshot.status == "complete"
    assert [segment.ordinal for segment in snapshot.segments] == [0, 1, 2]
    assert [segment.source_span.start for segment in snapshot.segments] == [0, 5, 10]
    assert len(snapshot.segments) == 3
    assert len({segment.segment_id for segment in snapshot.segments}) == 3
    assert snapshot.window_merge_ledger[0].accepted_segment_ids
    assert snapshot.window_merge_ledger[1].duplicate_segment_ids
    assert snapshot.coverage.non_whitespace_covered is True


def test_paragraph_boundaries_without_overlap_are_rejected() -> None:
    paragraphs = ["第一段。", "第二段。", "第三段。"]
    source = "\n\n".join(paragraphs)
    first_end = len(paragraphs[0])
    third_start = len(paragraphs[0]) + 2 + len(paragraphs[1]) + 2
    first_input = _input(
        source,
        case_id="window-gap",
        window_id="w1",
        window_start=0,
        window_end=first_end,
    )
    second_input = _input(
        source,
        case_id="window-gap",
        window_id="w2",
        window_start=third_start,
        window_end=len(source),
    )
    first_draft = _draft_payload(first_input, [paragraphs[0]])
    second_draft = _draft_payload(second_input, [paragraphs[2]])

    snapshot = run_semantic_segmentation_windows(
        [first_input, second_input],
        [
            DeterministicStubSegmentationAdapter(first_draft),
            DeterministicStubSegmentationAdapter(second_draft),
        ],
        now=RUN_TIME,
    )

    assert snapshot.status == "failed"
    assert SegmentationErrorCode.AMBIGUOUS.value in snapshot.review_flags
    assert snapshot.coverage.content_gap_spans


def test_same_id_with_different_semantic_payload_is_recorded_as_conflict() -> None:
    source = "第一句话。第二句话。第三句话。"
    first_input = _input(
        source,
        case_id="payload-conflict",
        window_id="w1",
        window_start=0,
        window_end=10,
    )
    second_input = _input(
        source,
        case_id="payload-conflict",
        window_id="w2",
        window_start=5,
        window_end=15,
        overlap_prior_window_ids=["w1"],
    )
    first_draft = _draft_payload(
        first_input,
        ["第一句话。", "第二句话。"],
        segment_contexts=["ctx-first", "ctx-shared"],
        contexts=[_context("ctx-first", "s1"), _context("ctx-shared", "s2")],
    )
    second_draft = _draft_payload(
        second_input,
        ["第二句话。", "第三句话。"],
        segment_contexts=["ctx-shared", "ctx-third"],
        contexts=[_context("ctx-shared", "s1"), _context("ctx-third", "s2")],
    )
    second_draft["segments"][0]["confidence"] = 0.51

    snapshot = run_semantic_segmentation_windows(
        [first_input, second_input],
        [
            DeterministicStubSegmentationAdapter(first_draft),
            DeterministicStubSegmentationAdapter(second_draft),
        ],
        now=RUN_TIME,
    )

    assert snapshot.status == "partial"
    assert SegmentationErrorCode.AMBIGUOUS.value in snapshot.review_flags
    assert snapshot.window_merge_ledger[1].status == "review"
    assert snapshot.window_merge_ledger[1].conflict_object_ids


def test_multi_window_overlap_must_be_declared() -> None:
    source = "第一句话。第二句话。第三句话。"
    first_input = _input(
        source,
        case_id="undeclared-overlap",
        window_id="w1",
        window_start=0,
        window_end=10,
    )
    second_input = _input(
        source,
        case_id="undeclared-overlap",
        window_id="w2",
        window_start=5,
        window_end=15,
    )
    first_draft = _draft_payload(
        first_input,
        ["第一句话。", "第二句话。"],
        segment_contexts=["ctx-first", "ctx-shared"],
        contexts=[_context("ctx-first", "s1"), _context("ctx-shared", "s2")],
    )
    second_draft = _draft_payload(
        second_input,
        ["第二句话。", "第三句话。"],
        segment_contexts=["ctx-shared", "ctx-third"],
        contexts=[_context("ctx-shared", "s1"), _context("ctx-third", "s2")],
    )

    snapshot = run_semantic_segmentation_windows(
        [first_input, second_input],
        [
            DeterministicStubSegmentationAdapter(first_draft),
            DeterministicStubSegmentationAdapter(second_draft),
        ],
        now=RUN_TIME,
    )

    assert snapshot.status == "partial"
    assert SegmentationErrorCode.AMBIGUOUS.value in snapshot.review_flags
    assert snapshot.window_merge_ledger[1].status == "review"


def test_multi_window_quote_split_fails_safe_merge() -> None:
    source = "甲说：“你好。再见。”"
    first_input = _input(
        source,
        case_id="quote-window-split",
        window_id="w1",
        window_start=0,
        window_end=6,
    )
    second_input = _input(
        source,
        case_id="quote-window-split",
        window_id="w2",
        window_start=6,
        window_end=len(source),
    )
    first_draft = _draft_payload(first_input, [source[:6]])
    second_draft = _draft_payload(second_input, [source[6:]])

    snapshot = run_semantic_segmentation_windows(
        [first_input, second_input],
        [
            DeterministicStubSegmentationAdapter(first_draft),
            DeterministicStubSegmentationAdapter(second_draft),
        ],
        now=RUN_TIME,
    )

    assert snapshot.status == "failed"
    assert SegmentationErrorCode.QUOTE_UNBOUND.value in snapshot.review_flags
    assert snapshot.coverage.unbound_quote_span_ids


def test_window_ids_and_shared_context_are_validated_before_adapter() -> None:
    source = "第一句话。第二句话。"
    duplicate_first = _input(source, case_id="duplicate-window", window_id="same", window_start=0, window_end=5)
    duplicate_second = _input(source, case_id="duplicate-window", window_id="same", window_start=5, window_end=10)
    first_adapter = DeterministicStubSegmentationAdapter(_draft_payload(duplicate_first, ["第一句话。"]))
    second_adapter = DeterministicStubSegmentationAdapter(_draft_payload(duplicate_second, ["第二句话。"]))
    duplicate_snapshot = run_semantic_segmentation_windows(
        [duplicate_first, duplicate_second],
        [first_adapter, second_adapter],
        now=RUN_TIME,
    )
    assert duplicate_snapshot.status == "failed"
    assert SegmentationErrorCode.DUPLICATE_ID.value in duplicate_snapshot.review_flags
    assert first_adapter.call_count == 0
    assert second_adapter.call_count == 0

    shared_first = _input(source, case_id="context-a", window_id="w1", window_start=0, window_end=10)
    shared_second = _input(source, case_id="context-b", window_id="w2", window_start=0, window_end=10)
    mismatch_adapter = DeterministicStubSegmentationAdapter(_draft_payload(shared_first, [source]))
    mismatch_snapshot = run_semantic_segmentation_windows(
        [shared_first, shared_second],
        [mismatch_adapter, mismatch_adapter],
        now=RUN_TIME,
    )
    assert mismatch_snapshot.status == "failed"
    assert SegmentationErrorCode.SCHEMA.value in mismatch_snapshot.review_flags
    assert mismatch_adapter.call_count == 0


@pytest.mark.parametrize(
    "update",
    [
        {"source_known_at": SOURCE_KNOWN_AT + timedelta(seconds=1)},
        {"contract_version": "pol2-v6-segmentation-input-v2"},
        {"locale": "en-US"},
    ],
)
def test_shared_window_metadata_mismatch_fails_before_adapter(update) -> None:
    source = "第一句话。第二句话。"
    first = _input(source, case_id="metadata-mismatch", window_id="w1")
    second = first.model_copy(update={"window_id": "w2", **update})
    response = _draft_payload(first, [source])
    adapter = DeterministicStubSegmentationAdapter(response)

    snapshot = run_semantic_segmentation_windows(
        [first, second],
        [adapter, adapter],
        now=RUN_TIME,
    )

    assert snapshot.status == "failed"
    assert SegmentationErrorCode.SCHEMA.value in snapshot.review_flags
    assert adapter.call_count == 0


def test_boundary_validator_rejects_split_word_and_condition_without_overlap() -> None:
    word_source = "如果拒绝就离开。"
    word_input = _input(word_source, case_id="split-word", window_start=1, window_end=len(word_source))
    word_adapter = DeterministicStubSegmentationAdapter(_draft_payload(word_input, [word_source[1:]]))
    word_snapshot = run_semantic_segmentation(word_input, word_adapter, now=RUN_TIME)
    assert word_snapshot.status == "failed"
    assert SegmentationErrorCode.AMBIGUOUS.value in word_snapshot.review_flags
    assert word_adapter.call_count == 0

    condition_source = "他规定我汇报。如果拒绝，他就拿走手机。"
    split = condition_source.index("。") + 1
    left_input = _input(condition_source, case_id="condition-boundary", window_id="w1", window_start=0, window_end=split)
    right_input = _input(condition_source, case_id="condition-boundary", window_id="w2", window_start=split, window_end=len(condition_source))
    left_adapter = DeterministicStubSegmentationAdapter(_draft_payload(left_input, [condition_source[:split]]))
    right_adapter = DeterministicStubSegmentationAdapter(_draft_payload(right_input, [condition_source[split:]]))
    condition_snapshot = run_semantic_segmentation_windows(
        [left_input, right_input],
        [left_adapter, right_adapter],
        now=RUN_TIME,
    )
    assert condition_snapshot.status == "failed"
    assert SegmentationErrorCode.AMBIGUOUS.value in condition_snapshot.review_flags
    assert left_adapter.call_count == 0
    assert right_adapter.call_count == 0


@pytest.mark.parametrize(
    "source",
    [
        "只有按时提交。才能获得批准。",
        "甲离开。甲随后回来。",
    ],
)
def test_adjacent_sentence_boundary_without_overlap_is_rejected(source: str) -> None:
    split = source.index("。") + 1
    left_input = _input(source, case_id="sentence-boundary", window_id="w1", window_start=0, window_end=split)
    right_input = _input(source, case_id="sentence-boundary", window_id="w2", window_start=split, window_end=len(source))
    left_adapter = DeterministicStubSegmentationAdapter(_draft_payload(left_input, [source[:split]]))
    right_adapter = DeterministicStubSegmentationAdapter(_draft_payload(right_input, [source[split:]]))

    snapshot = run_semantic_segmentation_windows(
        [left_input, right_input],
        [left_adapter, right_adapter],
        now=RUN_TIME,
    )

    assert snapshot.status == "failed"
    assert SegmentationErrorCode.AMBIGUOUS.value in snapshot.review_flags
    assert left_adapter.call_count == 0
    assert right_adapter.call_count == 0


@pytest.mark.parametrize(
    "source",
    [
        "只有按时提交。才能获得批准。",
        "甲离开。甲随后回来。",
    ],
)
def test_adjacent_sentence_boundary_with_overlap_succeeds(source: str) -> None:
    split = source.index("。") + 1
    first_input = _input(source, case_id="sentence-overlap", window_id="w1", window_start=0, window_end=split)
    second_input = _input(
        source,
        case_id="sentence-overlap",
        window_id="w2",
        window_start=0,
        window_end=len(source),
        overlap_prior_window_ids=["w1"],
    )
    first_draft = _draft_payload(
        first_input,
        [source[:split]],
        segment_contexts=["ctx-first"],
        contexts=[_context("ctx-first", "s1")],
    )
    second_draft = _draft_payload(
        second_input,
        [source[:split], source[split:]],
        segment_contexts=["ctx-first", "ctx-second"],
        contexts=[_context("ctx-first", "s1"), _context("ctx-second", "s2")],
    )

    snapshot = run_semantic_segmentation_windows(
        [first_input, second_input],
        [
            DeterministicStubSegmentationAdapter(first_draft),
            DeterministicStubSegmentationAdapter(second_draft),
        ],
        now=RUN_TIME,
    )

    assert snapshot.status == "complete"
    assert [segment.source_span.start for segment in snapshot.segments] == [0, split]


_STRUCTURAL_BOUNDARY_CASES = [
    (
        "只有按时提交。\n才能获得批准。",
        "只有按时提交。\n才能获得批准。".index("\n") + 1,
    ),
    (
        "甲离开。\n甲随后回来。",
        "甲离开。\n甲随后回来。".index("\n") + 1,
    ),
    (
        "如果拒绝。\n\n就离开。",
        "如果拒绝。\n\n就离开。".index("\n\n") + 2,
    ),
    (
        "# 标题\n正文内容。",
        "# 标题\n正文内容。".index("\n") + 1,
    ),
    (
        "- 项目一\n- 项目二",
        "- 项目一\n- 项目二".index("\n") + 1,
    ),
]


@pytest.mark.parametrize(("source", "boundary"), _STRUCTURAL_BOUNDARY_CASES)
def test_newline_paragraph_and_list_boundaries_never_exempt_overlap(
    source: str,
    boundary: int,
) -> None:
    left_input = _input(
        source,
        case_id="structural-boundary",
        window_id="w1",
        window_start=0,
        window_end=boundary,
    )
    right_input = _input(
        source,
        case_id="structural-boundary",
        window_id="w2",
        window_start=boundary,
        window_end=len(source),
    )
    left_adapter = DeterministicStubSegmentationAdapter(
        _draft_payload(left_input, [source[:boundary]])
    )
    right_adapter = DeterministicStubSegmentationAdapter(
        _draft_payload(right_input, [source[boundary:]])
    )

    snapshot = run_semantic_segmentation_windows(
        [left_input, right_input],
        [left_adapter, right_adapter],
        now=RUN_TIME,
    )

    assert snapshot.status == "failed"
    assert SegmentationErrorCode.AMBIGUOUS.value in snapshot.review_flags
    assert left_adapter.call_count == 0
    assert right_adapter.call_count == 0


@pytest.mark.parametrize(("source", "boundary"), _STRUCTURAL_BOUNDARY_CASES)
def test_structural_boundary_with_overlap_succeeds(source: str, boundary: int) -> None:
    first_input = _input(
        source,
        case_id="structural-overlap",
        window_id="w1",
        window_start=0,
        window_end=boundary,
    )
    second_input = _input(
        source,
        case_id="structural-overlap",
        window_id="w2",
        window_start=0,
        window_end=len(source),
        overlap_prior_window_ids=["w1"],
    )
    first_draft = _draft_payload(
        first_input,
        [source[:boundary]],
        segment_contexts=["ctx-first"],
        contexts=[_context("ctx-first", "s1")],
    )
    second_draft = _draft_payload(
        second_input,
        [source[:boundary], source[boundary:]],
        segment_contexts=["ctx-first", "ctx-second"],
        contexts=[_context("ctx-first", "s1"), _context("ctx-second", "s2")],
    )

    snapshot = run_semantic_segmentation_windows(
        [first_input, second_input],
        [
            DeterministicStubSegmentationAdapter(first_draft),
            DeterministicStubSegmentationAdapter(second_draft),
        ],
        now=RUN_TIME,
    )

    assert snapshot.status == "complete"
    assert snapshot.coverage.non_whitespace_covered is True
    assert [segment.source_span.start for segment in snapshot.segments] == [0, boundary]


def test_declared_semantic_unknown_is_partial_and_reviewable() -> None:
    source = "甲走进房间，然后对那个人说了什么。"
    segmentation_input = _input(source, case_id="semantic-unknown")
    draft = _draft_payload(segmentation_input, [source])
    draft["declared_unknowns"] = [
        {
            "unknown_slot": "unknown-speaker-1",
            "object_ref": "u1",
            "path": "speaker_resolution",
            "reason": "ambiguous_speaker",
            "candidate_refs": [],
            "review_required": True,
        }
    ]

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "partial"
    assert SegmentationErrorCode.AMBIGUOUS.value in snapshot.review_flags
    assert snapshot.segments[0].source_span.excerpt == source
    assert snapshot.provenance is not None
    assert snapshot.provenance["declared_unknowns"][0]["review_required"] is True


def test_mention_offsets_are_relocated_from_verified_excerpt() -> None:
    source = "同事在电话里哭着讲项目失败，我先问他愿不愿意聊，再听他把压力说完。"
    segmentation_input = _input(source, case_id="mention-offset-repair")
    draft = _draft_payload(segmentation_input, [source])
    draft["mentions"] = [
        {
            "mention_slot": "m1",
            "segment_slot": "s1",
            "source_span": {"start": 15, "end": 16, "excerpt": "我"},
            "label": "我",
            "kind_hint": "person",
            "field_evidence": {},
        },
        {
            "mention_slot": "m2",
            "segment_slot": "s1",
            "source_span": {"start": 6, "end": 8, "excerpt": "电话"},
            "label": "电话",
            "kind_hint": "resource",
            "field_evidence": {},
        },
    ]

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "complete"
    spans = {
        mention.label: mention.source_span for mention in snapshot.mentions
    }
    assert (spans["我"].start, spans["我"].end) == (14, 15)
    assert (spans["电话"].start, spans["电话"].end) == (3, 5)
    assert spans["我"].excerpt == "我"
    assert spans["电话"].excerpt == "电话"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda draft: draft["segments"][0].update({"ordinal": "0"}),
        lambda draft: draft["segments"][0].update({"confidence": "0.9"}),
        lambda draft: draft["contexts"][0].update({"frame": "not_a_frame"}),
        lambda draft: draft["discourse_relations"][0]["from_ref"].update({"kind": "person"}),
        lambda draft: draft["segments"][0].update(
            {"discourse_roles": [{"role": "banana", "evidence_span_refs": []}]}
        ),
        lambda draft: draft.update(
            {
                "mentions": [
                    {
                        "mention_slot": "m1",
                        "segment_slot": "s1",
                        "source_span": {"start": 0, "end": 1, "excerpt": "我"},
                        "label": "我",
                        "kind_hint": "banana",
                        "field_evidence": {},
                    }
                ]
            }
        ),
    ],
)
def test_model_json_is_schema_validated_before_pydantic_coercion(mutate) -> None:
    source = "我非常在意。你必须每分钟告诉我你在哪，不然就是不爱我。"
    segmentation_input = _input(source, case_id="strict-schema")
    draft = _draft_payload(
        segmentation_input,
        ["我非常在意。", "你必须每分钟告诉我你在哪，不然就是不爱我。"],
        relations=[_relation()],
    )
    mutate(draft)

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
        max_repair_attempts=0,
    )

    assert snapshot.status == "failed"
    assert SegmentationErrorCode.SCHEMA.value in snapshot.review_flags
    assert snapshot.provenance is not None
    assert snapshot.provenance["failure"]["details"]["schema_errors"]


def test_prior_context_future_and_hash_fail_before_adapter_call() -> None:
    source = "甲说他会回来。"
    base = _input(source, case_id="prior-context")
    valid_hash = raw_span_hash("更早的原话")

    future_payload = base.model_dump(mode="json")
    future_payload["prior_context_manifest"] = [
        {
            "segment_ref": "prior-segment",
            "utterance_ref": None,
            "context_ref": None,
            "excerpt": "更早的原话",
            "span_sha256": valid_hash,
            "known_at": (EVIDENCE_CUTOFF + timedelta(seconds=1)).isoformat(),
        }
    ]
    future_input = SegmentationInput.model_validate(future_payload)
    future_adapter = DeterministicStubSegmentationAdapter(_draft_payload(future_input, [source]))
    future_snapshot = run_semantic_segmentation(future_input, future_adapter, now=RUN_TIME)
    assert future_snapshot.status == "failed"
    assert SegmentationErrorCode.FUTURE_REF.value in future_snapshot.review_flags
    assert future_adapter.call_count == 0

    bad_hash_payload = base.model_dump(mode="json")
    bad_hash_payload["prior_context_manifest"] = [
        {
            "segment_ref": "prior-segment",
            "utterance_ref": None,
            "context_ref": None,
            "excerpt": "更早的原话",
            "span_sha256": "0" * 64,
            "known_at": SOURCE_KNOWN_AT.isoformat(),
        }
    ]
    bad_hash_input = SegmentationInput.model_validate(bad_hash_payload)
    bad_hash_adapter = DeterministicStubSegmentationAdapter(_draft_payload(bad_hash_input, [source]))
    bad_hash_snapshot = run_semantic_segmentation(bad_hash_input, bad_hash_adapter, now=RUN_TIME)
    assert bad_hash_snapshot.status == "failed"
    assert SegmentationErrorCode.SPAN_TEXT.value in bad_hash_snapshot.review_flags
    assert bad_hash_adapter.call_count == 0


def test_published_snapshot_and_nested_containers_are_deeply_immutable() -> None:
    source = "甲说他会回来。"
    segmentation_input = _input(source, case_id="immutable")
    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(_draft_payload(segmentation_input, [source])),
        now=RUN_TIME,
    )

    with pytest.raises(ValidationError):
        snapshot.status = "failed"
    with pytest.raises(TypeError):
        snapshot.review_flags.append("changed")
    with pytest.raises(TypeError):
        snapshot.provenance["changed"] = True
    with pytest.raises(ValidationError):
        snapshot.segments[0].source_span.excerpt = "changed"


@pytest.mark.parametrize(
    ("mutate", "expected_flag"),
    [
        (
            lambda draft: draft["utterances"][0].update({"speaker_resolution": "pronoun_unresolved"}),
            SegmentationErrorCode.AMBIGUOUS.value,
        ),
        (
            lambda draft: draft["utterances"][0].update({"addressee_resolution": "unknown"}),
            SegmentationErrorCode.AMBIGUOUS.value,
        ),
        (
            lambda draft: draft["utterances"][0].update({"speaker_resolution": "inherited"}),
            SegmentationErrorCode.AMBIGUOUS.value,
        ),
        (
            lambda draft: draft["utterances"][0].update({"field_evidence": {}}),
            SegmentationErrorCode.AMBIGUOUS.value,
        ),
        (
            lambda draft: draft["contexts"][0].update({"frame_basis": "inherited"}),
            SegmentationErrorCode.FRAME_CONFLICT.value,
        ),
        (
            lambda draft: draft["utterances"][0].update({"presentation_mode": "nested_quote"}),
            SegmentationErrorCode.FRAME_CONFLICT.value,
        ),
    ],
)
def test_unresolved_speaker_and_frame_conflict_require_review(mutate, expected_flag) -> None:
    source = "甲说他会回来。"
    segmentation_input = _input(source, case_id="semantic-review")
    draft = _draft_payload(segmentation_input, [source])
    mutate(draft)

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "partial"
    assert expected_flag in snapshot.review_flags
    assert snapshot.window_merge_ledger[0].status == "review"


def test_inherited_speaker_with_parent_utterance_is_resolved() -> None:
    source = "甲说第一句。然后继续回答。"
    segmentation_input = _input(source, case_id="inherited-speaker")
    draft = _draft_payload(
        segmentation_input,
        ["甲说第一句。", "然后继续回答。"],
    )
    draft["utterances"][1].update(
        {
            "speaker_resolution": "inherited",
            "parent_utterance_slot": "u1",
            "field_evidence": {},
        }
    )

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "complete"
    first_segment_id = snapshot.segments[0].segment_id
    second_segment_id = snapshot.segments[1].segment_id
    first_utterance = next(
        item for item in snapshot.utterances if item.segment_id == first_segment_id
    )
    second_utterance = next(
        item for item in snapshot.utterances if item.segment_id == second_segment_id
    )
    assert second_utterance.parent_utterance_id == first_utterance.utterance_id


def _two_context_draft(
    source: str,
    *,
    parent_frame: str,
    child_frame: str,
    child_basis: str,
    child_parent: str | None,
    parent_evidence: dict[str, list[str]] | None = None,
) -> tuple[SegmentationInput, dict[str, Any]]:
    split = source.index("。") + 1
    segmentation_input = _input(source, case_id="frame-inheritance")
    draft = _draft_payload(
        segmentation_input,
        [source[:split], source[split:]],
        segment_contexts=["ctx-parent", "ctx-child"],
        contexts=[
            {
                **_context("ctx-parent", "s1"),
                "frame": parent_frame,
                "field_evidence": parent_evidence or {},
            },
            {
                **_context("ctx-child", "s2"),
                "frame": child_frame,
                "frame_basis": child_basis,
                "parent_context_slot": child_parent,
            },
        ],
    )
    return segmentation_input, draft


@pytest.mark.parametrize(
    ("mutate", "expected_flag"),
    [
        (
            lambda draft: draft["contexts"][1].update(
                {"frame": "fiction", "frame_basis": "unknown", "field_evidence": {"frame": ["s2"]}}
            ),
            SegmentationErrorCode.FRAME_CONFLICT.value,
        ),
        (
            lambda draft: draft["contexts"][1].update(
                {"frame": "fiction", "frame_basis": "inherited", "parent_context_slot": "ctx-parent"}
            ),
            SegmentationErrorCode.FRAME_CONFLICT.value,
        ),
        (
            lambda draft: draft["contexts"][1].update(
                {"frame": "fiction", "frame_basis": "inherited", "parent_context_slot": None}
            ),
            SegmentationErrorCode.FRAME_CONFLICT.value,
        ),
    ],
)
def test_invalid_frame_inheritance_is_reviewed(mutate, expected_flag) -> None:
    source = "父句。子句。"
    segmentation_input, draft = _two_context_draft(
        source,
        parent_frame="real",
        child_frame="real",
        child_basis="explicit",
        child_parent=None,
    )
    mutate(draft)

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "partial"
    assert expected_flag in snapshot.review_flags
    assert snapshot.window_merge_ledger[0].status == "review"


def test_matching_inherited_frame_points_to_parent_context() -> None:
    source = "小说开头。虚构对白继续。"
    segmentation_input, draft = _two_context_draft(
        source,
        parent_frame="fiction",
        child_frame="fiction",
        child_basis="inherited",
        child_parent="ctx-parent",
        parent_evidence={"frame": ["s1"]},
    )

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
    )

    assert snapshot.status == "complete"
    parent_context = next(context for context in snapshot.contexts if context.frame == "fiction" and context.parent_context_id is None)
    inherited_utterance = next(
        utterance
        for utterance in snapshot.utterances
        if utterance.context_id != parent_context.context_id
    )
    assert inherited_utterance.frame_parent_context_ref == parent_context.context_id


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (
            lambda draft, source: draft["segments"][0].update({"ordinal": 5})
            or draft["segments"][1].update({"ordinal": 2}),
            SegmentationErrorCode.ORDER,
        ),
        (
            lambda draft, source: draft["segments"].pop(),
            SegmentationErrorCode.CONTENT_GAP,
        ),
        (
            lambda draft, source: draft["segments"][1]["source_span"].update(
                {"start": 5, "end": len(source), "excerpt": source[5:]}
            ),
            SegmentationErrorCode.OVERLAP,
        ),
    ],
)
def test_real_order_gap_and_overlap_fail_closed(mutate, expected_code) -> None:
    source = "我非常在意。你必须每分钟告诉我你在哪，不然就是不爱我。"
    segmentation_input = _input(source, case_id="structural-failure")
    draft = _draft_payload(
        segmentation_input,
        ["我非常在意。", "你必须每分钟告诉我你在哪，不然就是不爱我。"],
    )
    mutate(draft, source)

    snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(draft),
        now=RUN_TIME,
        max_repair_attempts=0,
    )

    assert snapshot.status == "failed"
    assert expected_code.value in snapshot.review_flags


@pytest.mark.parametrize(
    ("mutate", "expected_code"),
    [
        (lambda draft: draft["segments"][0]["source_span"].update({"excerpt": "错误"}), SegmentationErrorCode.SPAN_TEXT),
        (lambda draft: draft["contexts"][0].update({"covers_segment_slots": []}), SegmentationErrorCode.CONTENT_GAP),
        (lambda draft: draft["discourse_relations"][0]["from_ref"].update({"slot": "missing"}), SegmentationErrorCode.RELATION_ENDPOINT),
    ],
)
def test_invalid_span_coverage_and_relation_endpoint_fail_closed(mutate, expected_code) -> None:
    source = "我非常在意。你必须每分钟告诉我你在哪，不然就是不爱我。"
    segmentation_input = _input(source)
    draft = _draft_payload(
        segmentation_input,
        ["我非常在意。", "你必须每分钟告诉我你在哪，不然就是不爱我。"],
        relations=[_relation()],
    )
    mutate(draft)
    adapter = DeterministicStubSegmentationAdapter(draft)

    snapshot = run_semantic_segmentation(
        segmentation_input,
        adapter,
        now=RUN_TIME,
        max_repair_attempts=0,
    )

    assert snapshot.status == "failed"
    assert expected_code.value in snapshot.review_flags
    assert snapshot.provenance is not None
    assert snapshot.provenance["validation_report"]["ok"] is False


def test_duplicate_segment_and_context_cycle_fail_closed() -> None:
    source = "我非常在意。你必须每分钟告诉我你在哪，不然就是不爱我。"
    segmentation_input = _input(source)
    base = _draft_payload(
        segmentation_input,
        ["我非常在意。", "你必须每分钟告诉我你在哪，不然就是不爱我。"],
        relations=[_relation()],
    )
    duplicate = json.loads(json.dumps(base))
    duplicate_copy = json.loads(json.dumps(duplicate["segments"][0]))
    duplicate_copy["segment_slot"] = "s-copy"
    duplicate_copy["ordinal"] = 1
    duplicate["segments"][1]["ordinal"] = 2
    duplicate["segments"].insert(1, duplicate_copy)
    duplicate_snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(duplicate),
        now=RUN_TIME,
        max_repair_attempts=0,
    )
    assert duplicate_snapshot.status == "failed"
    assert SegmentationErrorCode.DUPLICATE_ID.value in duplicate_snapshot.review_flags

    cycle = json.loads(json.dumps(base))
    cycle["contexts"][0]["parent_context_slot"] = "ctx-main"
    cycle_snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(cycle),
        now=RUN_TIME,
        max_repair_attempts=0,
    )
    assert cycle_snapshot.status == "failed"
    assert SegmentationErrorCode.CONTEXT_PARENT.value in cycle_snapshot.review_flags


def test_future_input_time_fails_before_adapter_call() -> None:
    source = "甲说他会回来。"
    segmentation_input = _input(source)
    future_input = segmentation_input.model_copy(
        update={"source_known_at": EVIDENCE_CUTOFF + timedelta(seconds=1)}
    )
    adapter = DeterministicStubSegmentationAdapter(_draft_payload(segmentation_input, [source]))

    snapshot = run_semantic_segmentation(future_input, adapter, now=RUN_TIME)

    assert snapshot.status == "failed"
    assert SegmentationErrorCode.FUTURE_REF.value in snapshot.review_flags
    assert adapter.call_count == 0


def test_invalid_json_fails_without_exception_and_preserves_provenance() -> None:
    source = "甲说他会回来。"
    segmentation_input = _input(source)
    raw = "{not-json"
    adapter = DeterministicStubSegmentationAdapter(raw)

    snapshot = run_semantic_segmentation(
        segmentation_input,
        adapter,
        now=RUN_TIME,
        max_repair_attempts=0,
    )

    assert snapshot.status == "failed"
    assert snapshot.raw_model_output_sha256 is not None
    assert snapshot.provenance is not None
    assert snapshot.provenance["raw_output"] == raw
    assert snapshot.provenance["attempts"][0]["outcome"] == "failed"
    assert snapshot.provenance["validation_report"]["ok"] is False


def test_one_repair_attempt_can_accept_corrected_json() -> None:
    source = "甲说他会回来。"
    segmentation_input = _input(source)
    valid = _draft_payload(segmentation_input, [source])
    adapter = DeterministicStubSegmentationAdapter(responses=["{bad-json", valid])

    snapshot = run_semantic_segmentation(
        segmentation_input,
        adapter,
        now=RUN_TIME,
        max_repair_attempts=1,
    )

    assert snapshot.status == "complete"
    assert adapter.call_count == 2
    assert snapshot.provenance is not None
    assert len(snapshot.provenance["attempts"]) == 2
    assert adapter.prompt_payloads[1]["user"]["repair_feedback"]["previous_error_code"] == SegmentationErrorCode.SCHEMA.value

    with pytest.raises(ValueError):
        run_semantic_segmentation(
            segmentation_input,
            DeterministicStubSegmentationAdapter(valid),
            now=RUN_TIME,
            max_repair_attempts=3,
        )


def test_structure_correction_requires_downstream_recompute_and_preserves_old_snapshot() -> None:
    source = "甲说他会回来。"
    segmentation_input = _input(source, case_id="correction")
    old_snapshot = run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(_draft_payload(segmentation_input, [source])),
        now=RUN_TIME,
    )
    old_id = old_snapshot.segmentation_id
    old_fingerprint = old_snapshot.segmentation_fingerprint
    request = StructureCorrectionRequest(
        request_id="correction-runtime-1",
        error_object_refs=[old_snapshot.segments[0].segment_id],
        proposed_correction={"reopen_context_chain": True},
        evidence_refs=["evidence-runtime-1"],
        reason=StructureCorrectionReason.INVALID_REFERENCE,
        required_recompute_stages=["proof"],
        affected_snapshot_refs=[old_id],
    )
    plan = plan_structure_correction(
        request,
        original_snapshot_id=old_id,
        original_snapshot_fingerprint=old_fingerprint,
    )
    _, corrected = create_structure_correction_snapshot(
        old_snapshot,
        request,
        now=RUN_TIME + timedelta(minutes=1),
    )

    assert plan.write_mode == "new_immutable_snapshot"
    assert plan.preserved_snapshot_refs == [old_id]
    assert plan.original_snapshot_fingerprint == old_fingerprint
    assert plan.recompute_stages == [
        "segmentation",
        "pass1",
        "normalization",
        "pass2",
        "projection",
        "feature_evaluation",
        "proof",
        "coverage",
        "document_summary",
    ]
    assert "projection" in plan.recompute_stages
    assert "proof" in plan.recompute_stages
    assert old_snapshot.segmentation_id == old_id
    assert old_snapshot.segmentation_fingerprint == old_fingerprint
    assert corrected.segmentation_id == plan.new_snapshot_id
    assert corrected.segmentation_id != old_id
    assert corrected.segmentation_fingerprint != old_fingerprint
    assert corrected.schema_version == plan.new_snapshot_version
