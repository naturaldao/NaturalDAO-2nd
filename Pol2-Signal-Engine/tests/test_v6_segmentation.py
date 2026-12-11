from __future__ import annotations

import copy
import json
from datetime import datetime
from pathlib import Path
from typing import Any

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from pol2_ir.v6.contracts import (
    DiscourseRelation,
    FactRef,
    Mention,
    SegmentContext,
    SemanticSegment,
    SemanticSegmentationSnapshot,
    SpanRef,
    StructureCorrectionReason,
    StructureCorrectionRequest,
    V6Utterance,
    WindowMergeLedger,
    WindowMergeStatus,
    SegmentationInput,
    canonical_hash,
    raw_span_hash,
    raw_source_hash,
)
from pol2_ir.v6.segmentation import (
    BoundaryHint,
    BoundaryHintKind,
    SegmentationErrorCode,
    plan_structure_correction,
    scan_boundary_hints,
    validate_semantic_segmentation_snapshot,
)


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "rules/schemas/v6/semantic_segmentation.schema.json"
FIXTURE_PATH = ROOT / "fixtures/v6/segmentation/core_cases.yaml"


def _fixture_rows() -> list[dict[str, Any]]:
    data = yaml.safe_load(FIXTURE_PATH.read_text(encoding="utf-8"))
    return list(data["fixtures"])


def _dt(value: str) -> datetime:
    if isinstance(value, datetime):
        return value
    return datetime.fromisoformat(value)


def _build_snapshot(fixture: dict[str, Any]) -> SemanticSegmentationSnapshot:
    source_text = fixture["source_text"]
    document_id = f"doc-{fixture['fixture_id']}"
    source_known_at = _dt(fixture["source_known_at"])
    decision_time = _dt(fixture["decision_time"])
    evidence_cutoff = _dt(fixture["evidence_cutoff"])

    cursor = 0
    segments: list[SemanticSegment] = []
    span_by_segment: dict[str, SpanRef] = {}
    contexts_spec = {item["context_id"]: item for item in fixture["contexts"]}
    contexts: list[SegmentContext] = []
    spans_for_context: dict[str, list[str]] = {}
    for segment in fixture["segments"]:
        text = segment["text"]
        if source_text[cursor : cursor + len(text)] != text:
            raise AssertionError(f"fixture segment does not follow previous segment: {fixture['fixture_id']}")
        span_id = f"span-{segment['segment_id']}"
        span = SpanRef(
            span_id=span_id,
            document_id=document_id,
            start=cursor,
            end=cursor + len(text),
            excerpt=text,
            text_sha256=raw_span_hash(text),
        )
        span_by_segment[segment["segment_id"]] = span
        spans_for_context.setdefault(segment["context_id"], []).append(span_id)
        cursor += len(text)
    if cursor != len(source_text):
        raise AssertionError(f"fixture segments do not cover source: {fixture['fixture_id']}")

    for context in fixture["contexts"]:
        context_id = context["context_id"]
        contexts.append(
            SegmentContext(
                context_id=context_id,
                parent_context_id=context.get("parent_context_id"),
                covers_segment_ids=context["covers"],
                anchor_span_refs=spans_for_context.get(context_id, []),
                frame=context["frame"],
                frame_basis=context["frame_basis"],
                presentation_mode=context["presentation_mode"],
                assertion_status=context["assertion_status"],
                audience_scope=context["audience_scope"],
                first_visible_at=source_known_at,
                closed_at=source_known_at,
                known_at=source_known_at,
                evidence_refs=[],
            )
        )

    utterances: list[V6Utterance] = []
    for index, segment in enumerate(fixture["segments"]):
        span = span_by_segment[segment["segment_id"]]
        context = contexts_spec[segment["context_id"]]
        utterances.append(
            V6Utterance(
                utterance_id=f"u-{segment['segment_id']}",
                segment_id=segment["segment_id"],
                context_id=segment["context_id"],
                source_span_ids=[span.span_id],
                speaker_entity_ref=None,
                addressee_entity_refs=[],
                utterance_kind="narrative",
                parent_utterance_id=None,
                presentation_mode=context["presentation_mode"],
                reported_content_span_ids=[],
                frame=context["frame"],
                frame_parent_context_ref=None,
                assertion_status=context["assertion_status"],
                speaker_endorsement="unknown",
                first_visible_at=source_known_at,
                closed_at=source_known_at,
                known_at=source_known_at,
                evidence_refs=[],
            )
        )
        segments.append(
            SemanticSegment(
                segment_id=segment["segment_id"],
                case_id=fixture["fixture_id"],
                document_id=document_id,
                ordinal=index,
                source_span_id=span.span_id,
                source_span=span,
                span_sha256=span.text_sha256,
                block_kind="sentence_group",
                discourse_roles=[],
                analysis_group_id=segment["analysis_group_id"],
                context_id=segment["context_id"],
                utterance_ids=[f"u-{segment['segment_id']}"],
                first_visible_at=source_known_at,
                closed_at=source_known_at,
                known_at=source_known_at,
                evidence_refs=[],
                segment_slot=segment["segment_id"],
            )
        )

    relations: list[DiscourseRelation] = []
    for relation in fixture.get("relations", []):
        from_span = span_by_segment[relation["from_segment"]]
        to_span = span_by_segment[relation["to_segment"]]
        relations.append(
            DiscourseRelation(
                relation_id=relation["relation_id"],
                from_fact_ref=FactRef(
                    fact_namespace="segmentation",
                    fact_id=f"ref-{relation['from_segment']}",
                    object_ref=relation["from_segment"],
                    schema_version="v1",
                ),
                to_fact_ref=FactRef(
                    fact_namespace="segmentation",
                    fact_id=f"ref-{relation['to_segment']}",
                    object_ref=relation["to_segment"],
                    schema_version="v1",
                ),
                relation_type=relation["relation_type"],
                direction=relation["direction"],
                cue_type=relation["cue_type"],
                relation_scope_span_refs=[from_span.span_id, to_span.span_id],
                first_visible_at=source_known_at,
                closed_at=source_known_at,
                known_at=source_known_at,
                evidence_refs=[],
            )
        )

    segment_ids = [segment.segment_id for segment in segments]
    window_specs = fixture.get("windows") or [
        {
            "window_id": "w-full",
            "start": 0,
            "end": len(source_text),
            "overlap_prior_window_ids": [],
        }
    ]
    window_merge_ledger: list[WindowMergeLedger] = []
    for index, window in enumerate(window_specs):
        window_merge_ledger.append(
            WindowMergeLedger(
                window_id=window["window_id"],
                global_start=window["start"],
                global_end=window["end"],
                source_sha256=raw_span_hash(source_text[window["start"] : window["end"]]),
                overlap_prior_window_ids=window.get("overlap_prior_window_ids", []),
                accepted_segment_ids=segment_ids if index == 0 else [],
                duplicate_segment_ids=segment_ids if index > 0 else [],
                conflict_object_ids=[],
                review_flags=[],
                status=(
                    WindowMergeStatus.ACCEPTED
                    if index == 0
                    else WindowMergeStatus.MERGED
                ),
            )
        )

    return SemanticSegmentationSnapshot(
        segmentation_id=f"segmentation-{fixture['fixture_id']}",
        status="complete",
        case_id=fixture["fixture_id"],
        document_id=document_id,
        decision_request_id=f"dr-{fixture['fixture_id']}",
        decision_time=decision_time,
        evidence_cutoff=evidence_cutoff,
        source_sha256=raw_source_hash(source_text),
        segments=segments,
        contexts=contexts,
        utterances=utterances,
        discourse_relations=relations,
            mentions=[],
            window_merge_ledger=window_merge_ledger,
        coverage={
            "span_partition_ok": True,
            "non_whitespace_covered": True,
            "overlap_span_ids": [],
            "content_gap_spans": [],
            "unbound_quote_span_ids": [],
            "future_evidence_refs": [],
        },
        review_flags=[],
        excluded_future_refs=[],
        first_visible_at=source_known_at,
        closed_at=source_known_at,
        known_at=source_known_at,
        segmentation_fingerprint=canonical_hash({"fixture_id": fixture["fixture_id"]}),
        schema_version="pol2-v6-semantic-segmentation-v1",
        prompt_version="fixture-v1",
        prompt_sha256=canonical_hash({"prompt": "fixture"}),
        model_profile="fixture-no-model",
        input_sha256=canonical_hash(
            {"fixture_id": fixture["fixture_id"], "source_text": source_text}
        ),
        raw_model_output_sha256=canonical_hash({"raw": None}),
        normalized_output_sha256=canonical_hash({"normalized": None}),
        created_at=source_known_at,
        provenance={"fixture": True},
    )


def _mutated_snapshot(base: SemanticSegmentationSnapshot, mutate) -> SemanticSegmentationSnapshot:
    payload = copy.deepcopy(base.model_dump(mode="json"))
    mutate(payload)
    return SemanticSegmentationSnapshot.model_validate(payload)


def _assert_error(report, code: SegmentationErrorCode) -> None:
    assert not report.ok
    assert code in {issue.code for issue in report.errors}


def test_all_positive_fixtures_validate_and_future_fixture_fails_closed() -> None:
    fixtures = _fixture_rows()
    assert len(fixtures) >= 10
    for fixture in fixtures:
        snapshot = _build_snapshot(fixture)
        report = validate_semantic_segmentation_snapshot(
            fixture["source_text"],
            snapshot,
            source_known_at=_dt(fixture["source_known_at"]),
        )
        expected = fixture["expected"]
        assert report.ok is expected["ok"], (fixture["fixture_id"], report.errors)
        codes = {issue.code for issue in report.errors}
        for expected_code in expected["error_codes"]:
            assert expected_code in codes, (fixture["fixture_id"], report.errors)


def test_boundary_scanner_returns_hints_only() -> None:
    text = "# 标题\n- 项目一\n他说：“你好。再见。”\n\n第二段。"
    hints = scan_boundary_hints(text)
    kinds = {hint.kind for hint in hints}
    assert BoundaryHintKind.HEADING in kinds
    assert BoundaryHintKind.LIST_ITEM in kinds
    assert BoundaryHintKind.QUOTE in kinds
    assert BoundaryHintKind.PARAGRAPH in kinds
    assert BoundaryHintKind.LINE in kinds
    assert BoundaryHintKind.SENTENCE_CANDIDATE in kinds
    assert all(isinstance(hint, BoundaryHint) for hint in hints)
    assert all(not hasattr(hint, "case_id") for hint in hints)
    assert all(not hasattr(hint, "utterance_id") for hint in hints)
    assert all(text[hint.start : hint.end] for hint in hints)


def test_v6_segmentation_does_not_call_v5_splitter_or_preprocess() -> None:
    source = (ROOT / "src/pol2_ir/v6/segmentation.py").read_text(encoding="utf-8")
    assert "segment_document(" not in source
    assert "preprocess_case(" not in source


def test_user_example_is_one_shared_discourse_thread() -> None:
    fixture = next(item for item in _fixture_rows() if item["fixture_id"] == "user-original-control-thread")
    snapshot = _build_snapshot(fixture)
    assert len(snapshot.segments) == 2
    assert len({segment.analysis_group_id for segment in snapshot.segments}) == 1
    assert snapshot.discourse_relations[0].relation_type == "same_discourse_thread"
    assert validate_semantic_segmentation_snapshot(fixture["source_text"], snapshot).ok


def test_snapshot_schema_and_draft_schema_are_jsonschema_valid() -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    fixture = _fixture_rows()[0]
    snapshot = _build_snapshot(fixture)
    jsonschema.validate(snapshot.model_dump(mode="json"), schema)

    cursor = 0
    spans = []
    for index, segment in enumerate(fixture["segments"], 1):
        start = cursor
        end = cursor + len(segment["text"])
        spans.append({"start": start, "end": end, "excerpt": segment["text"]})
        cursor = end
    draft = {
        "contract_version": "pol2-v6-segmentation-draft-v1",
        "case_id": fixture["fixture_id"],
        "document_id": "doc-draft",
        "decision_request_id": "dr-draft",
        "segments": [
            {
                "segment_slot": f"s{index}",
                "ordinal": index - 1,
                "source_span": span,
                "block_kind": "sentence_group",
                "discourse_roles": [],
                "context_slot": "ctx-main",
                "utterance_slots": [f"u{index}"],
                "field_evidence": {},
                "confidence": 1.0,
                "unknown_refs": [],
            }
            for index, span in enumerate(spans, 1)
        ],
        "mentions": [],
        "utterances": [],
        "contexts": [
            {
                "context_slot": "ctx-main",
                "parent_context_slot": None,
                "covers_segment_slots": [f"s{i}" for i in range(1, len(spans) + 1)],
                "anchor_span_refs": [],
                "frame": "real",
                "frame_basis": "explicit",
                "assertion_status": "asserted",
                "audience_scope": "private",
                "field_evidence": {},
                "confidence": 1.0,
                "unknown_refs": [],
            }
        ],
        "discourse_relations": [],
        "declared_unknowns": [],
        "declared_gaps": [],
    }
    jsonschema.validate(draft, schema)

    segmentation_input = SegmentationInput(
        contract_version="pol2-v6-segmentation-input-v1",
        segmentation_request_id="request-1",
        window_id="w1",
        window_start=0,
        window_end=len(fixture["source_text"]),
        window_source_sha256=raw_span_hash(fixture["source_text"]),
        overlap_prior_window_ids=[],
        global_offset_basis="unicode_codepoint_half_open",
        case_id=fixture["fixture_id"],
        document_id="doc-draft",
        decision_request_id="dr-draft",
        decision_time=_dt(fixture["decision_time"]),
        evidence_cutoff=_dt(fixture["evidence_cutoff"]),
        source_text=fixture["source_text"],
        offset_basis="unicode_codepoint_half_open",
        source_sha256=raw_source_hash(fixture["source_text"]),
        source_known_at=_dt(fixture["source_known_at"]),
        locale="zh-CN",
        boundary_hints=[],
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
    input_schema = {
        "$schema": schema["$schema"],
        "$ref": "#/$defs/segmentation_input",
        "$defs": schema["$defs"],
    }
    jsonschema.validate(segmentation_input.model_dump(mode="json"), input_schema)

    invalid_input = segmentation_input.model_dump(mode="json")
    invalid_input["window_end"] = len(fixture["source_text"]) + 1
    with pytest.raises(ValidationError):
        SegmentationInput.model_validate(invalid_input)

    for definition in schema["$defs"].values():
        if definition.get("type") == "object" and "properties" in definition:
            assert definition.get("additionalProperties") is False

    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"extra": True}, schema)


def test_overlap_is_reported() -> None:
    fixture = _fixture_rows()[0]
    snapshot = _build_snapshot(fixture)
    mutated = _mutated_snapshot(snapshot, lambda data: data["segments"][1]["source_span"].update({"start": 5}))
    _assert_error(validate_semantic_segmentation_snapshot(fixture["source_text"], mutated), SegmentationErrorCode.OVERLAP)


def test_content_gap_is_reported() -> None:
    fixture = _fixture_rows()[0]
    snapshot = _build_snapshot(fixture)
    mutated = _mutated_snapshot(snapshot, lambda data: data["segments"].pop())
    _assert_error(validate_semantic_segmentation_snapshot(fixture["source_text"], mutated), SegmentationErrorCode.CONTENT_GAP)


def test_out_of_range_is_reported() -> None:
    fixture = _fixture_rows()[0]
    snapshot = _build_snapshot(fixture)
    mutated = _mutated_snapshot(snapshot, lambda data: data["segments"][0]["source_span"].update({"end": len(fixture["source_text"]) + 1}))
    _assert_error(validate_semantic_segmentation_snapshot(fixture["source_text"], mutated), SegmentationErrorCode.SPAN_RANGE)


def test_excerpt_and_hash_mismatch_are_reported() -> None:
    fixture = _fixture_rows()[0]
    snapshot = _build_snapshot(fixture)
    mutated = _mutated_snapshot(snapshot, lambda data: data["segments"][0]["source_span"].update({"excerpt": "错误文本"}))
    _assert_error(validate_semantic_segmentation_snapshot(fixture["source_text"], mutated), SegmentationErrorCode.SPAN_TEXT)

    mutated_hash = _mutated_snapshot(snapshot, lambda data: data["segments"][0].update({"span_sha256": "0" * 64}))
    _assert_error(validate_semantic_segmentation_snapshot(fixture["source_text"], mutated_hash), SegmentationErrorCode.SPAN_TEXT)

    mutated_source_hash = _mutated_snapshot(
        snapshot, lambda data: data.update({"source_sha256": "0" * 64})
    )
    _assert_error(
        validate_semantic_segmentation_snapshot(fixture["source_text"], mutated_source_hash),
        SegmentationErrorCode.SOURCE_HASH,
    )


def test_context_cycle_and_relation_endpoint_are_reported() -> None:
    fixture = _fixture_rows()[0]
    snapshot = _build_snapshot(fixture)

    cycle = _mutated_snapshot(snapshot, lambda data: data["contexts"][0].update({"parent_context_id": "ctx-main"}))
    _assert_error(validate_semantic_segmentation_snapshot(fixture["source_text"], cycle), SegmentationErrorCode.CONTEXT_PARENT)

    missing_endpoint = _mutated_snapshot(
        snapshot,
        lambda data: data["discourse_relations"][0]["from_fact_ref"].update({"object_ref": "missing-segment"}),
    )
    _assert_error(
        validate_semantic_segmentation_snapshot(fixture["source_text"], missing_endpoint),
        SegmentationErrorCode.RELATION_ENDPOINT,
    )

    missing_utterance_span = _mutated_snapshot(
        snapshot,
        lambda data: data["utterances"][0].update({"source_span_ids": ["missing-span"]}),
    )
    _assert_error(
        validate_semantic_segmentation_snapshot(fixture["source_text"], missing_utterance_span),
        SegmentationErrorCode.REFERENCE,
    )


def test_future_source_is_rejected() -> None:
    fixture = next(item for item in _fixture_rows() if item["fixture_id"] == "future-evidence")
    snapshot = _build_snapshot(fixture)
    report = validate_semantic_segmentation_snapshot(
        fixture["source_text"],
        snapshot,
        source_known_at=_dt(fixture["source_known_at"]),
    )
    _assert_error(report, SegmentationErrorCode.FUTURE_REF)


def test_malformed_snapshot_returns_structured_schema_error() -> None:
    report = validate_semantic_segmentation_snapshot("文本", {"unexpected": True})
    assert not report.ok
    assert report.errors[0].code == SegmentationErrorCode.SCHEMA


def test_cross_window_segment_is_merged_once_and_condition_context_is_preserved() -> None:
    fixture = next(item for item in _fixture_rows() if item["fixture_id"] == "cross-window-condition")
    snapshot = _build_snapshot(fixture)
    assert len(snapshot.segments) == 1
    assert len(snapshot.window_merge_ledger) == 2
    assert snapshot.window_merge_ledger[0].accepted_segment_ids == ["s1"]
    assert snapshot.window_merge_ledger[1].duplicate_segment_ids == ["s1"]
    assert snapshot.window_merge_ledger[1].overlap_prior_window_ids == ["w1"]
    report = validate_semantic_segmentation_snapshot(fixture["source_text"], snapshot)
    assert report.ok, report.errors
    jsonschema.validate(
        snapshot.model_dump(mode="json"),
        json.loads(SCHEMA_PATH.read_text(encoding="utf-8")),
    )


def test_window_ledger_missing_prior_reference_is_reported() -> None:
    fixture = next(item for item in _fixture_rows() if item["fixture_id"] == "cross-window-condition")
    snapshot = _build_snapshot(fixture)

    def remove_overlap(data):
        data["window_merge_ledger"][1]["overlap_prior_window_ids"] = ["missing-window"]

    mutated = _mutated_snapshot(snapshot, remove_overlap)
    _assert_error(
        validate_semantic_segmentation_snapshot(fixture["source_text"], mutated),
        SegmentationErrorCode.REFERENCE,
    )


def test_structure_correction_writes_new_snapshot_and_preserves_old_one() -> None:
    request = StructureCorrectionRequest(
        request_id="correction-1",
        error_object_refs=["event-missing-1"],
        proposed_correction={"add_speech_act_event": "event-slot-1"},
        evidence_refs=["evidence-1"],
        reason=StructureCorrectionReason.MISSING_SPEECH_ACT,
        required_recompute_stages=["normalization", "projection", "feature_evaluation", "proof", "coverage"],
        affected_snapshot_refs=["segmentation-old", "segmentation-downstream"],
    )
    plan = plan_structure_correction(
        request,
        original_snapshot_id="segmentation-old",
        original_snapshot_fingerprint="a" * 64,
    )
    assert plan.write_mode == "new_immutable_snapshot"
    assert plan.original_snapshot_id == "segmentation-old"
    assert plan.preserved_snapshot_refs == ["segmentation-old"]
    assert plan.recompute_stages[:3] == ["pass1", "normalization", "pass2"]
    assert plan.recompute_stages[-2:] == ["coverage", "document_summary"]
    assert plan.affected_object_refs == ["event-missing-1"]
    assert plan.original_snapshot_fingerprint == "a" * 64
    assert plan.new_snapshot_id.startswith("segmentation-corrected-")
    assert plan.new_snapshot_version.endswith("correction-v1")
