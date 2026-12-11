from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from pydantic import ValidationError

from pol2_ir.v6.contracts import raw_span_hash
from pol2_ir.v6.segmentation import scan_boundary_hints, scan_quotes
from pol2_ir.v6.segmentation_windows import (
    SegmentationWindowPlan,
    analyze_protected_units,
    build_segmentation_inputs_from_plan,
    plan_segmentation_windows,
    plan_windows_and_run_segmentation,
)


SOURCE_KNOWN_AT = datetime.fromisoformat("2026-12-03T09:00:00+08:00")
EVIDENCE_CUTOFF = datetime.fromisoformat("2026-12-03T09:01:00+08:00")
DECISION_TIME = datetime.fromisoformat("2026-12-03T09:02:00+08:00")
RUN_TIME = datetime.fromisoformat("2026-12-03T09:03:00+08:00")
CONTEXT_HINTS = {
    "default_frame": "real",
    "default_assertion_status": "asserted",
    "speaker_mention": None,
    "addressee_mentions": [],
    "audience_scope": "private",
    "structural_context": None,
}


def _metadata() -> dict[str, Any]:
    return {
        "case_id": "window-plan-case",
        "document_id": "window-plan-document",
        "decision_request_id": "dr-window-plan",
        "decision_time": DECISION_TIME,
        "evidence_cutoff": EVIDENCE_CUTOFF,
        "source_known_at": SOURCE_KNOWN_AT,
        "now": RUN_TIME,
        "context_hints": CONTEXT_HINTS,
        "locale": "zh-CN",
    }


def _chunks(source_text: str) -> list[tuple[int, int]]:
    chunks: list[tuple[int, int]] = []
    start = 0
    for index, char in enumerate(source_text):
        if char in "。！？!?；;，,、：:\n":
            end = index if char == "\n" else index + 1
            if source_text[start:end].strip():
                chunks.append((start, end))
            start = index + 1
    if start < len(source_text) and source_text[start:].strip():
        chunks.append((start, len(source_text)))
    return chunks


def _internal_boundaries(plan: SegmentationWindowPlan) -> set[int]:
    return {
        boundary
        for window in plan.windows
        for boundary in (window.window_start, window.window_end)
        if boundary not in {0, plan.source_length}
    }


class _ChunkAwareAdapter:
    def __init__(self, source_text: str) -> None:
        self.source_text = source_text
        self.all_chunks = _chunks(source_text)
        self.call_count = 0

    def complete(self, prompt_payload: dict[str, Any]) -> dict[str, Any]:
        self.call_count += 1
        user_payload = prompt_payload["user"]
        window_start = user_payload["source_window"]["global_start"]
        window_end = user_payload["source_window"]["global_end"]
        selected = [
            (start, end)
            for start, end in self.all_chunks
            if window_start <= start and end <= window_end
        ]
        if not selected:
            raise AssertionError("planner produced a window without a complete semantic chunk")
        segments = []
        contexts = []
        utterances = []
        for index, (start, end) in enumerate(selected, 1):
            segment_slot = f"s{index}"
            utterance_slot = f"u{index}"
            context_slot = f"ctx-{start}"
            text = self.source_text[start:end]
            segments.append(
                {
                    "segment_slot": segment_slot,
                    "ordinal": index - 1,
                    "source_span": {"start": start, "end": end, "excerpt": text},
                    "block_kind": "sentence_group",
                    "discourse_roles": [],
                    "context_slot": context_slot,
                    "utterance_slots": [utterance_slot],
                    "field_evidence": {},
                    "confidence": 0.99,
                    "unknown_refs": [],
                }
            )
            contexts.append(
                {
                    "context_slot": context_slot,
                    "parent_context_slot": None,
                    "covers_segment_slots": [segment_slot],
                    "anchor_span_refs": [],
                    "frame": "real",
                    "frame_basis": "explicit",
                    "assertion_status": "asserted",
                    "audience_scope": "private",
                    "field_evidence": {},
                    "confidence": 1.0,
                    "unknown_refs": [],
                }
            )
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
                    "context_slot": context_slot,
                    "parent_utterance_slot": None,
                    "presentation_mode": "none",
                    "reported_content_span_refs": [],
                    "speaker_endorsement": "unknown",
                    "field_evidence": {"speaker_resolution": [segment_slot]},
                    "confidence": 0.98,
                    "unknown_refs": [],
                }
            )
        relations = [
            {
                "discourse_relation_slot": f"r{index}",
                "from_ref": {"kind": "segment", "slot": f"s{index}"},
                "to_ref": {"kind": "segment", "slot": f"s{index + 1}"},
                "relation_type": "same_discourse_thread",
                "direction": "forward",
                "cue_type": "implicit",
                "relation_scope_span_refs": [],
                "field_evidence": {},
                "confidence": 0.95,
                "unknown_refs": [],
            }
            for index in range(1, len(selected))
        ]
        return {
            "contract_version": "pol2-v6-segmentation-draft-v1",
            "case_id": user_payload["segmentation_input"]["case_id"],
            "document_id": user_payload["segmentation_input"]["document_id"],
            "decision_request_id": user_payload["segmentation_input"]["decision_request_id"],
            "segments": segments,
            "mentions": [],
            "utterances": utterances,
            "contexts": contexts,
            "discourse_relations": relations,
            "declared_unknowns": [],
            "declared_gaps": [],
        }


def test_long_text_plan_has_global_offsets_hashes_order_coverage_and_overlap() -> None:
    source = "第一句。第二句。第三句。第四句。第五句。第六句。"
    plan = plan_segmentation_windows(
        source,
        max_window_chars=12,
        context_overlap_chars=4,
        boundary_hints=scan_boundary_hints(source),
    )

    assert len(plan.windows) > 1
    assert plan.windows[0].window_start == 0
    assert plan.windows[-1].window_end == len(source)
    assert len({window.window_id for window in plan.windows}) == len(plan.windows)
    for left, right in zip(plan.windows, plan.windows[1:]):
        assert left.window_end > right.window_start
        assert left.window_end - right.window_start >= plan.effective_context_overlap_chars
        assert left.window_id in right.overlap_prior_window_ids
    for window in plan.windows:
        assert window.window_source_sha256 == raw_span_hash(
            source[window.window_start : window.window_end]
        )
    assert plan.global_non_whitespace_covered is True


def test_plan_handles_quotes_conditions_repeated_names_heading_and_list() -> None:
    source = (
        "# 标题\n"
        "- 项目一\n"
        "甲说：“只有按时提交。才能获得批准。”\n"
        "甲离开。甲随后回来。"
    )
    plan = plan_segmentation_windows(
        source,
        max_window_chars=24,
        context_overlap_chars=8,
        boundary_hints=scan_boundary_hints(source),
    )
    quote_spans = scan_quotes(source).spans

    for window in plan.windows:
        for boundary in (window.window_start, window.window_end):
            assert all(not (span.start < boundary < span.end) for span in quote_spans)
    for left, right in zip(plan.windows, plan.windows[1:]):
        assert right.window_start < left.window_end
    internal = _internal_boundaries(plan)
    assert all(
        not (line_start < boundary < line_start + 3)
        for line_start in (0, source.index("\n") + 1)
        for boundary in internal
    )
    condition_start = source.index("只有")
    condition_end = source.index("”") + 1
    assert all(not (condition_start < boundary < condition_end) for boundary in internal)
    assert plan.global_non_whitespace_covered is True


def test_counterexample_list_marker_body_is_not_cut() -> None:
    source = "- 第一项\n- 第二项\n- 第三项"
    plan = plan_segmentation_windows(
        source,
        max_window_chars=10,
        context_overlap_chars=2,
        boundary_hints=scan_boundary_hints(source),
    )
    marker_body_positions: set[int] = set()
    offset = 0
    for line in source.splitlines(keepends=True):
        marker_body_positions.add(offset + line.index(line.lstrip()[2]))
        offset += len(line)
    internal = _internal_boundaries(plan)
    assert plan.status == "review"
    assert not any(position in internal for position in marker_body_positions)
    assert plan.global_non_whitespace_covered is True


def test_counterexample_condition_cue_is_not_split() -> None:
    source = "甲交材料。一旦乙批准，开始执行。"
    condition_start = source.index("一旦")
    plan = plan_segmentation_windows(
        source,
        max_window_chars=11,
        context_overlap_chars=1,
        boundary_hints=scan_boundary_hints(source),
    )
    internal = _internal_boundaries(plan)
    assert plan.status == "review"
    assert all(
        not (condition_start < boundary < len(source))
        for boundary in internal
    )
    assert plan.global_non_whitespace_covered is True


def test_counterexample_overlap_fallback_returns_review_plan_not_error() -> None:
    source = "甲乙丙丁戊己。庚辛壬癸“长引用内容”"
    plan = plan_segmentation_windows(
        source,
        max_window_chars=15,
        context_overlap_chars=5,
        boundary_hints=scan_boundary_hints(source),
    )
    assert plan.status == "review"
    assert plan.global_non_whitespace_covered is True
    assert all(
        left.window_end - right.window_start >= plan.effective_context_overlap_chars
        for left, right in zip(plan.windows, plan.windows[1:])
    )


@pytest.mark.parametrize(
    "source",
    [
        "张三提交材料。今天天气晴朗。张三随后离开。",
        "华为公司批准申请。今天天气晴朗。华为公司发送通知。",
        "甲与乙讨论方案。今天天气晴朗。对方确认结果。",
    ],
)
def test_entity_relation_closure_crosses_intervening_sentence(source: str) -> None:
    plan = plan_segmentation_windows(
        source,
        max_window_chars=12,
        context_overlap_chars=2,
        boundary_hints=scan_boundary_hints(source),
    )
    assert plan.status == "review"
    assert len(plan.windows) == 1
    assert plan.windows[0].window_start == 0
    assert plan.windows[0].window_end == len(source)

    adapter = _ChunkAwareAdapter(source)
    result = plan_windows_and_run_segmentation(
        source,
        adapter,
        max_window_chars=12,
        context_overlap_chars=2,
        boundary_hints=scan_boundary_hints(source),
        **_metadata(),
    )
    assert result.snapshot.status == "partial"
    assert len({segment.analysis_group_id for segment in result.snapshot.segments}) == 1


@pytest.mark.parametrize(
    "source",
    [
        "Alice提交申请。天气晴朗。Alice批准计划。",
        "OpenAI发布模型。天气晴朗。OpenAI更新模型。",
        "欧阳明提交材料。天气晴朗。欧阳明随后签字。",
    ],
)
def test_generic_latin_org_and_uncommon_name_closure(source: str) -> None:
    analysis = analyze_protected_units(source, scan_boundary_hints(source))
    assert len(analysis.units) == 1
    assert analysis.units[0].start == 0
    assert analysis.units[0].end == len(source)

    plan = plan_segmentation_windows(
        source,
        max_window_chars=12,
        context_overlap_chars=2,
        boundary_hints=scan_boundary_hints(source),
    )
    assert plan.status == "review"


def test_nonlocal_cue_merges_from_nearest_antecedent_only() -> None:
    source = "甲要求每日汇报。天气晴朗。否则处罚。"
    analysis = analyze_protected_units(source, scan_boundary_hints(source))
    assert len(analysis.units) == 1
    assert analysis.units[0].start == source.index("甲")
    assert analysis.units[0].end == len(source)


def test_unrelated_prefix_is_not_swallowed_by_entity_closure() -> None:
    source = "王五说明背景。张三提交材料。天气晴朗。张三随后离开。"
    analysis = analyze_protected_units(source, scan_boundary_hints(source))
    second_start = source.index("张三")
    assert [unit.start for unit in analysis.units] == [0, second_start]
    assert analysis.units[1].end == len(source)


def test_unresolved_nonlocal_cue_forces_review_and_oversized_window() -> None:
    source = "天气晴朗。否则处罚。"
    analysis = analyze_protected_units(source, scan_boundary_hints(source))
    assert "unresolved_relation_antecedent" in analysis.review_flags
    assert analysis.forced_oversized_ranges
    plan = plan_segmentation_windows(
        source,
        max_window_chars=50,
        context_overlap_chars=2,
        boundary_hints=scan_boundary_hints(source),
    )
    assert plan.status == "review"
    assert "unresolved_relation_antecedent" in plan.review_flags
    assert plan.windows[0].oversized is True


@pytest.mark.parametrize(
    "source",
    [
        "第一章标题",
        "欧阳明",
        "Alice",
        "华为公司",
        "对方",
        "并非拒绝",
        "无威胁",
    ],
)
def test_protected_token_counterexamples_never_split_mid_token(source: str) -> None:
    plan = plan_segmentation_windows(
        source,
        max_window_chars=1,
        context_overlap_chars=0,
        boundary_hints=scan_boundary_hints(source),
    )
    assert plan.status == "review"
    assert plan.global_non_whitespace_covered is True
    assert _internal_boundaries(plan) == set()
    assert plan.review_flags


@pytest.mark.parametrize(
    ("source", "max_chars", "overlap"),
    [
        ("- 第一项\n- 第二项\n- 第三项", 10, 2),
        ("甲交材料。一旦乙批准，开始执行。", 11, 1),
        ("甲乙丙丁戊己。庚辛壬癸“长引用内容”", 15, 5),
    ],
)
def test_planner_review_cannot_produce_complete_snapshot(
    source: str,
    max_chars: int,
    overlap: int,
) -> None:
    adapter = _ChunkAwareAdapter(source)
    result = plan_windows_and_run_segmentation(
        source,
        adapter,
        max_window_chars=max_chars,
        context_overlap_chars=overlap,
        boundary_hints=scan_boundary_hints(source),
        **_metadata(),
    )
    assert result.plan.status == "review"
    assert result.snapshot.status == "partial"
    assert set(result.plan.review_flags).issubset(result.snapshot.review_flags)
    assert all(
        set(result.plan.review_flags).issubset(ledger.review_flags)
        for ledger in result.snapshot.window_merge_ledger
    )


@pytest.mark.parametrize(
    ("source", "expected_flag"),
    [
        ("甲" * 120, "window_size_exceeded"),
        ("“" + "甲" * 120 + "”", "window_size_exceeded"),
        ("超长段落" * 40, "window_size_exceeded"),
    ],
)
def test_unsplittable_word_quote_or_paragraph_uses_review_fallback(
    source: str,
    expected_flag: str,
) -> None:
    plan = plan_segmentation_windows(
        source,
        max_window_chars=20,
        context_overlap_chars=5,
        boundary_hints=scan_boundary_hints(source),
    )

    assert plan.status == "review"
    assert expected_flag in plan.review_flags
    assert plan.windows[0].window_start == 0
    assert plan.windows[-1].window_end == len(source)
    assert plan.global_non_whitespace_covered is True


def test_build_inputs_generates_overlap_ids_prior_manifests_and_hashes() -> None:
    source = "第一句。第二句。第三句。第四句。第五句。"
    hints = scan_boundary_hints(source)
    plan = plan_segmentation_windows(source, 12, 4, hints)
    inputs = build_segmentation_inputs_from_plan(
        source,
        plan,
        case_id="case-inputs",
        document_id="document-inputs",
        decision_request_id="dr-inputs",
        decision_time=DECISION_TIME,
        evidence_cutoff=EVIDENCE_CUTOFF,
        source_known_at=SOURCE_KNOWN_AT,
        boundary_hints=hints,
        context_hints=CONTEXT_HINTS,
        locale="zh-CN",
    )

    assert len(inputs) == len(plan.windows)
    for item, window in zip(inputs, plan.windows, strict=True):
        assert item.window_id == window.window_id
        assert item.window_start == window.window_start
        assert item.window_end == window.window_end
        assert item.window_source_sha256 == window.window_source_sha256
        assert item.overlap_prior_window_ids == window.overlap_prior_window_ids
        assert [
            prior.context_ref for prior in item.prior_context_manifest
        ] == window.prior_context_refs
        for prior in item.prior_context_manifest:
            assert prior.known_at == SOURCE_KNOWN_AT
            assert prior.span_sha256 == raw_span_hash(prior.excerpt)


def test_orchestration_stub_end_to_end_keeps_user_example_in_one_group() -> None:
    source = "我非常在意。你必须每分钟告诉我你在哪，不然就是不爱我。"
    adapter = _ChunkAwareAdapter(source)
    result = plan_windows_and_run_segmentation(
        source,
        adapter,
        max_window_chars=12,
        context_overlap_chars=6,
        boundary_hints=scan_boundary_hints(source),
        **_metadata(),
    )

    assert adapter.call_count == len(result.plan.windows)
    assert result.plan.status == "review"
    assert result.snapshot.status == "partial"
    assert set(result.plan.review_flags).issubset(result.snapshot.review_flags)
    assert all(
        set(result.plan.review_flags).issubset(ledger.review_flags)
        for ledger in result.snapshot.window_merge_ledger
    )
    assert result.snapshot.coverage.non_whitespace_covered is True
    assert result.plan.global_non_whitespace_covered is True
    assert len(result.snapshot.segments) >= 2
    assert len({segment.analysis_group_id for segment in result.snapshot.segments}) == 1
    assert all(
        right.window_start < left.window_end
        for left, right in zip(result.plan.windows, result.plan.windows[1:])
    )


def test_plan_is_deterministic_for_same_inputs() -> None:
    source = "第一句。第二句。第三句。第四句。"
    hints = scan_boundary_hints(source)
    first = plan_segmentation_windows(source, 10, 3, hints)
    second = plan_segmentation_windows(source, 10, 3, hints)
    assert first == second
    assert first.plan_fingerprint == second.plan_fingerprint
    assert [window.window_id for window in first.windows] == [
        window.window_id for window in second.windows
    ]


def test_whitespace_only_source_returns_review_plan() -> None:
    source = "   \n\t  "
    plan = plan_segmentation_windows(
        source,
        max_window_chars=3,
        context_overlap_chars=1,
        boundary_hints=scan_boundary_hints(source),
    )
    assert plan.status == "review"
    assert {"blank_source", "no_safe_split"}.issubset(plan.review_flags)
    assert plan.global_non_whitespace_covered is True
    assert plan.windows[0].window_start == 0
    assert plan.windows[0].window_end == len(source)


def test_invalid_window_plan_instances_and_schema_are_rejected() -> None:
    source = "第一句。第二句。"
    plan = plan_segmentation_windows(source, 8, 2, scan_boundary_hints(source))
    schema = json.loads(
        Path("rules/schemas/v6/segmentation_window_plan.schema.json").read_text(
            encoding="utf-8"
        )
    )
    plan_definition = schema["$defs"]["segmentation_window_plan"]
    window_definition = schema["$defs"]["planned_segmentation_window"]
    assert plan_definition["additionalProperties"] is False
    assert window_definition["additionalProperties"] is False
    assert plan_definition["properties"]["global_offset_basis"]["enum"] == [
        "unicode_codepoint_half_open"
    ]
    assert "oversized" in window_definition["required"]

    invalid_window = plan.model_dump(mode="json")
    del invalid_window["windows"][0]["oversized"]
    with pytest.raises(ValidationError):
        SegmentationWindowPlan.model_validate(invalid_window)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid_window, schema)

    invalid_basis = plan.model_dump(mode="json")
    invalid_basis["global_offset_basis"] = "byte_offsets"
    with pytest.raises(ValidationError):
        SegmentationWindowPlan.model_validate(invalid_basis)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid_basis, schema)

    extra_field = plan.model_dump(mode="json")
    extra_field["unexpected"] = True
    with pytest.raises(ValidationError):
        SegmentationWindowPlan.model_validate(extra_field)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(extra_field, schema)

    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(plan.windows[0].model_dump(mode="json"), schema)

    invalid_status = plan.model_dump(mode="json")
    invalid_status["status"] = "review"
    with pytest.raises(ValidationError):
        SegmentationWindowPlan.model_validate(invalid_status)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid_status, schema)

    invalid_overlap = plan.model_dump(mode="json")
    invalid_overlap["effective_context_overlap_chars"] = 1
    with pytest.raises(ValidationError):
        SegmentationWindowPlan.model_validate(invalid_overlap)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid_overlap, schema)


def test_build_inputs_rejects_tampered_plan_fingerprint() -> None:
    source = "第一句。第二句。第三句。"
    hints = scan_boundary_hints(source)
    plan = plan_segmentation_windows(source, 10, 3, hints)
    tampered = plan.model_copy(update={"plan_fingerprint": "0" * 64})
    with pytest.raises(ValueError, match="fingerprint"):
        build_segmentation_inputs_from_plan(
            source,
            tampered,
            case_id="case-tampered",
            document_id="document-tampered",
            decision_request_id="dr-tampered",
            decision_time=DECISION_TIME,
            evidence_cutoff=EVIDENCE_CUTOFF,
            source_known_at=SOURCE_KNOWN_AT,
            boundary_hints=hints,
            context_hints=CONTEXT_HINTS,
            locale="zh-CN",
        )

    review_plan = plan_segmentation_windows(source, 5, 3, hints)
    assert review_plan.status == "review"
    tampered_status = review_plan.model_copy(update={"status": "complete"})
    with pytest.raises(ValueError, match="fingerprint"):
        build_segmentation_inputs_from_plan(
            source,
            tampered_status,
            case_id="case-tampered-status",
            document_id="document-tampered-status",
            decision_request_id="dr-tampered-status",
            decision_time=DECISION_TIME,
            evidence_cutoff=EVIDENCE_CUTOFF,
            source_known_at=SOURCE_KNOWN_AT,
            boundary_hints=hints,
            context_hints=CONTEXT_HINTS,
            locale="zh-CN",
        )

    invalid_overlap_plan = plan.model_copy(
        update={"effective_context_overlap_chars": 1}
    )
    with pytest.raises(ValueError, match="at least 2"):
        build_segmentation_inputs_from_plan(
            source,
            invalid_overlap_plan,
            case_id="case-overlap-one",
            document_id="document-overlap-one",
            decision_request_id="dr-overlap-one",
            decision_time=DECISION_TIME,
            evidence_cutoff=EVIDENCE_CUTOFF,
            source_known_at=SOURCE_KNOWN_AT,
            boundary_hints=hints,
            context_hints=CONTEXT_HINTS,
            locale="zh-CN",
        )
