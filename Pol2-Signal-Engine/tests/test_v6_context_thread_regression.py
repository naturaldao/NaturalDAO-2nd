from __future__ import annotations

import ast
import copy
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping, Sequence

from pol2_ir.v6.contracts import SegmentationInput, raw_source_hash, raw_span_hash
from pol2_ir.v6.e2e import (
    DeterministicMockAdapter,
    _guided_model_prompt,
    _guided_validator,
    default_case_context,
)
from pol2_ir.v6.model_runtime import complete_with_one_repair
from pol2_ir.v6.observation_guide import (
    build_observation_prompt,
    load_observation_guide,
)
from pol2_ir.v6.segmentation import scan_boundary_hints
from pol2_ir.v6.segmentation_runtime import (
    DeterministicStubSegmentationAdapter,
    run_semantic_segmentation,
)
from pol2_ir.v6.segmentation_windows import (
    plan_windows_and_run_segmentation,
)


ROOT = Path(__file__).resolve().parents[1]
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
CONTEXT_THREAD_SOURCE = (
    "我非常在意。你你必须每分钟告诉我你在哪，不然就是不爱我。"
)
CONTEXT_THREAD_SEGMENTS = [
    "我非常在意。",
    "你你必须每分钟告诉我你在哪，不然就是不爱我。",
]


def _segmentation_input(
    source_text: str,
    *,
    case_id: str = "case-context-thread",
    window_id: str = "w1",
    window_start: int = 0,
    window_end: int | None = None,
) -> SegmentationInput:
    end = len(source_text) if window_end is None else window_end
    return SegmentationInput(
        contract_version="pol2-v6-segmentation-input-v1",
        segmentation_request_id=f"segreq-{case_id}-{window_id}",
        window_id=window_id,
        window_start=window_start,
        window_end=end,
        window_source_sha256=raw_span_hash(source_text[window_start:end]),
        overlap_prior_window_ids=[],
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
        boundary_hints=[
            {
                "kind": str(hint.kind),
                "start": hint.start,
                "end": hint.end,
            }
            for hint in scan_boundary_hints(source_text)
        ],
        context_hints=CONTEXT_HINTS,
        prior_context_manifest=[],
    )


def _context_payload(
    context_slot: str,
    segment_slots: Sequence[str],
) -> dict[str, Any]:
    return {
        "context_slot": context_slot,
        "parent_context_slot": None,
        "covers_segment_slots": list(segment_slots),
        "anchor_span_refs": [],
        "frame": "real",
        "frame_basis": "explicit",
        "assertion_status": "asserted",
        "audience_scope": "private",
        "field_evidence": {},
        "confidence": 1.0,
        "unknown_refs": [],
    }


def _draft_payload(
    segmentation_input: SegmentationInput,
    segment_texts: Sequence[str],
) -> dict[str, Any]:
    cursor = segmentation_input.window_start
    segment_slots = [f"s{index}" for index in range(1, len(segment_texts) + 1)]
    segments: list[dict[str, Any]] = []
    utterances: list[dict[str, Any]] = []
    for index, text in enumerate(segment_texts, 1):
        start = cursor
        end = cursor + len(text)
        if segmentation_input.source_text[start:end] != text:
            raise AssertionError("test segments must be consecutive source slices")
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
                "context_slot": "ctx-main",
                "utterance_slots": [utterance_slot],
                "field_evidence": {},
                "confidence": 0.99,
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
                "context_slot": "ctx-main",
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
            "from_ref": {"kind": "segment", "slot": segment_slots[index - 1]},
            "to_ref": {"kind": "segment", "slot": segment_slots[index]},
            "relation_type": "same_discourse_thread",
            "direction": "forward",
            "cue_type": "implicit",
            "relation_scope_span_refs": [],
            "field_evidence": {},
            "confidence": 0.95,
            "unknown_refs": [],
        }
        for index in range(1, len(segment_slots))
    ]
    return {
        "contract_version": "pol2-v6-segmentation-draft-v1",
        "case_id": segmentation_input.case_id,
        "document_id": segmentation_input.document_id,
        "decision_request_id": segmentation_input.decision_request_id,
        "segments": segments,
        "mentions": [],
        "utterances": utterances,
        "contexts": [_context_payload("ctx-main", segment_slots)],
        "discourse_relations": relations,
        "declared_unknowns": [],
        "declared_gaps": [],
    }


def _context_thread_snapshot():
    segmentation_input = _segmentation_input(CONTEXT_THREAD_SOURCE)
    return run_semantic_segmentation(
        segmentation_input,
        DeterministicStubSegmentationAdapter(
            _draft_payload(segmentation_input, CONTEXT_THREAD_SEGMENTS)
        ),
        now=RUN_TIME,
        max_repair_attempts=0,
    )


def test_context_thread_stub_keeps_contiguous_segments_in_one_context() -> None:
    snapshot = _context_thread_snapshot()

    assert snapshot.status == "complete"
    assert [
        (segment.source_span.start, segment.source_span.end)
        for segment in snapshot.segments
    ] == [(0, 6), (6, 28)]
    assert snapshot.coverage.content_gap_spans == []
    assert snapshot.coverage.overlap_span_ids == []
    assert snapshot.coverage.span_partition_ok is True
    assert snapshot.coverage.non_whitespace_covered is True

    analysis_groups = {
        segment.analysis_group_id for segment in snapshot.segments
    }
    assert len(analysis_groups) == 1
    assert None not in analysis_groups
    assert [
        relation.relation_type for relation in snapshot.discourse_relations
    ] == ["same_discourse_thread"]

    segment_ids = {segment.segment_id for segment in snapshot.segments}
    assert len(snapshot.contexts) == 1
    assert set(snapshot.contexts[0].covers_segment_ids) == segment_ids


def test_v6_e2e_uses_the_v6_window_orchestrator_only() -> None:
    tree = ast.parse(
        (ROOT / "src/pol2_ir/v6/e2e.py").read_text(encoding="utf-8")
    )
    forbidden = {"segment_document", "preprocess_case"}
    imported_names = {
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
    }
    imported_names.update(
        alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    )
    called_names: set[str] = set()
    accessed_attributes: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                called_names.add(node.func.id)
            elif isinstance(node.func, ast.Attribute):
                called_names.add(node.func.attr)
        elif isinstance(node, ast.Attribute):
            accessed_attributes.add(node.attr)

    assert forbidden.isdisjoint(imported_names)
    assert forbidden.isdisjoint(called_names)
    assert forbidden.isdisjoint(accessed_attributes)
    assert any(
        isinstance(node, ast.ImportFrom)
        and node.module in {".segmentation_windows", "segmentation_windows"}
        and any(
            alias.name == "plan_windows_and_run_segmentation"
            for alias in node.names
        )
        for node in ast.walk(tree)
    )
    assert "plan_windows_and_run_segmentation" in called_names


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


class _WindowChunkAdapter:
    def __init__(self, source_text: str) -> None:
        self.source_text = source_text
        self.all_chunks = _chunks(source_text)
        self.call_count = 0

    def complete(self, prompt_payload: dict[str, Any]) -> dict[str, Any]:
        self.call_count += 1
        user = prompt_payload["user"]
        window_start = user["source_window"]["global_start"]
        window_end = user["source_window"]["global_end"]
        selected = [
            (start, end)
            for start, end in self.all_chunks
            if window_start <= start and end <= window_end
        ]
        if len(selected) < 2:
            raise AssertionError(
                "window must contain at least two complete semantic chunks"
            )

        segments: list[dict[str, Any]] = []
        contexts: list[dict[str, Any]] = []
        utterances: list[dict[str, Any]] = []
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
            contexts.append(_context_payload(context_slot, [segment_slot]))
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
            "case_id": user["segmentation_input"]["case_id"],
            "document_id": user["segmentation_input"]["document_id"],
            "decision_request_id": user["segmentation_input"][
                "decision_request_id"
            ],
            "segments": segments,
            "mentions": [],
            "utterances": utterances,
            "contexts": contexts,
            "discourse_relations": relations,
            "declared_unknowns": [],
            "declared_gaps": [],
        }


def _window_metadata() -> dict[str, Any]:
    return {
        "case_id": "window-boundary-case",
        "document_id": "window-boundary-document",
        "decision_request_id": "dr-window-boundary",
        "decision_time": DECISION_TIME,
        "evidence_cutoff": EVIDENCE_CUTOFF,
        "source_known_at": SOURCE_KNOWN_AT,
        "now": RUN_TIME,
        "context_hints": CONTEXT_HINTS,
        "locale": "zh-CN",
    }


def test_window_boundary_near_period_keeps_discourse_relation() -> None:
    source = (
        "背景信息。天气晴朗。我非常在意。"
        "你你必须每分钟告诉我你在哪，不然就是不爱我。"
    )
    focus_start = source.index("我非常在意。")
    focus_end = focus_start + len("我非常在意。")
    adapter = _WindowChunkAdapter(source)
    result = plan_windows_and_run_segmentation(
        source,
        adapter,
        max_window_chars=16,
        context_overlap_chars=6,
        boundary_hints=scan_boundary_hints(source),
        **_window_metadata(),
    )

    assert adapter.call_count == len(result.plan.windows)
    assert len(result.plan.windows) > 1
    assert result.plan.windows[0].window_end == focus_end
    assert result.plan.status == "review"
    assert "window_size_exceeded" in result.plan.review_flags
    for left, right in zip(result.plan.windows, result.plan.windows[1:]):
        assert right.window_start < left.window_end
        assert left.window_id in right.overlap_prior_window_ids

    assert result.snapshot.status == "partial"
    assert result.snapshot.coverage.non_whitespace_covered is True
    assert result.snapshot.coverage.span_partition_ok is True
    assert len(
        {segment.analysis_group_id for segment in result.snapshot.segments}
    ) == 1

    ids_by_span = {
        (segment.source_span.start, segment.source_span.end): segment.segment_id
        for segment in result.snapshot.segments
    }
    focus_id = ids_by_span[(focus_start, focus_end)]
    following = min(
        (
            segment
            for segment in result.snapshot.segments
            if segment.source_span.start >= focus_end
        ),
        key=lambda segment: segment.source_span.start,
    )
    assert following.source_span.start == focus_end
    following_id = following.segment_id
    relation_pairs = {
        (
            relation.from_fact_ref.object_ref,
            relation.to_fact_ref.object_ref,
        )
        for relation in result.snapshot.discourse_relations
        if relation.relation_type == "same_discourse_thread"
    }
    assert (focus_id, following_id) in relation_pairs or (
        following_id,
        focus_id,
    ) in relation_pairs


class _ResponseSequence:
    def __init__(self, responses: Sequence[Mapping[str, Any]]) -> None:
        self.responses = [copy.deepcopy(response) for response in responses]
        self.prompt_payloads: list[dict[str, Any]] = []

    def complete(self, prompt_payload: dict[str, Any]) -> dict[str, Any]:
        self.prompt_payloads.append(copy.deepcopy(prompt_payload))
        return copy.deepcopy(self.responses[len(self.prompt_payloads) - 1])


def test_observation_prompt_declares_global_mention_coordinates() -> None:
    snapshot = _context_thread_snapshot()
    guide = load_observation_guide()
    model_prompt = _guided_model_prompt(
        build_observation_prompt(guide, "pass1"),
        task="pass1",
        source_text=CONTEXT_THREAD_SOURCE,
        context=default_case_context(CONTEXT_THREAD_SOURCE),
        segmentation_snapshot=snapshot,
    )

    system = model_prompt["system"]
    assert "mention_spans[].start/end" in system
    assert "full-document global Unicode codepoint" in system
    assert "segment-local" in system


def test_mention_global_coordinate_error_has_clear_single_repair() -> None:
    snapshot = _context_thread_snapshot()
    guide = load_observation_guide()
    validator = _guided_validator(guide, "pass1", None, snapshot)
    mock = DeterministicMockAdapter()
    payload = mock._pass1_response(
        {"user": {"analysis_segmentation": snapshot.model_dump(mode="json")}}
    )
    second_segment = snapshot.segments[1]
    second_entity = copy.deepcopy(payload["entities"][0])
    second_entity.update(
        {
            "entity_slot": "entity-2",
            "canonical_label": "other",
            "mention_spans": [
                {
                    "segment_ref": second_segment.segment_id,
                    "start": 0,
                    "end": 1,
                }
            ],
        }
    )
    payload["entities"].append(second_entity)

    invalid_issues = validator(payload)
    mention_issue = next(
        issue
        for issue in invalid_issues
        if issue.startswith("mention_span_outside_segment:")
    )
    assert "entities.1.mention_spans.0" in mention_issue
    assert "full-document global" in mention_issue
    assert "segment-local" in mention_issue
    assert "0:1" in mention_issue
    assert "6:28" in mention_issue

    corrected = copy.deepcopy(payload)
    corrected["entities"][1]["mention_spans"][0].update(
        {
            "start": second_segment.source_span.start,
            "end": second_segment.source_span.start + 1,
        }
    )
    assert validator(corrected) == []

    adapter = _ResponseSequence([payload, corrected])
    selected = complete_with_one_repair(
        adapter,
        {"task": "pass1", "user": {}},
        validator=validator,
        max_repairs=1,
    )

    assert selected == corrected
    assert len(adapter.prompt_payloads) == 2
    repair_errors = adapter.prompt_payloads[1]["repair_feedback"]["errors"]
    assert any(
        "mention_span_outside_segment" in error for error in repair_errors
    )


def test_guided_validator_appends_draft_issues() -> None:
    snapshot = _context_thread_snapshot()
    guide = load_observation_guide()
    validator = _guided_validator(
        guide,
        "pass1",
        None,
        snapshot,
        draft_validator=lambda payload: [
            "pass1_draft:conditions.0.expression:compare operator requires comparator"
        ],
    )
    mock = DeterministicMockAdapter()
    payload = mock._pass1_response(
        {"user": {"analysis_segmentation": snapshot.model_dump(mode="json")}}
    )
    issues = validator(payload)
    assert any(issue.startswith("pass1_draft:") for issue in issues)


def test_guided_validator_rejects_unknown_event_utterance_ref() -> None:
    snapshot = _context_thread_snapshot()
    guide = load_observation_guide()
    validator = _guided_validator(guide, "pass1", None, snapshot)
    mock = DeterministicMockAdapter()
    payload = mock._pass1_response(
        {"user": {"analysis_segmentation": snapshot.model_dump(mode="json")}}
    )
    payload["events"][0]["primary_utterance_ref"] = "utt-not-in-segmentation"
    issues = validator(payload)
    assert any(
        issue.startswith("event_utterance_unresolved:") for issue in issues
    )


def test_guided_validator_rejects_unknown_condition_ref() -> None:
    snapshot = _context_thread_snapshot()
    guide = load_observation_guide()
    validator = _guided_validator(guide, "pass1", None, snapshot)
    mock = DeterministicMockAdapter()
    payload = mock._pass1_response(
        {"user": {"analysis_segmentation": snapshot.model_dump(mode="json")}}
    )
    payload["conditions"] = [
        {
            "condition_slot": "cond-1",
            "expression": {
                "operator": "condition_ref",
                "terms": [],
                "condition_refs": ["cond-missing"],
                "comparator": None,
            },
            "condition_category": "test",
            "evidence_slots": [],
        }
    ]
    issues = validator(payload)
    assert any(
        issue.startswith("condition_ref_unresolved:") for issue in issues
    )


def test_guided_validator_rejects_evidence_time_before_source() -> None:
    snapshot = _context_thread_snapshot()
    guide = load_observation_guide()
    validator = _guided_validator(guide, "pass1", None, snapshot)
    mock = DeterministicMockAdapter()
    payload = mock._pass1_response(
        {"user": {"analysis_segmentation": snapshot.model_dump(mode="json")}}
    )
    payload["evidence"][0]["observed_at"] = (
        snapshot.first_visible_at - timedelta(days=1)
    ).isoformat()
    issues = validator(payload)
    assert any(
        issue.startswith("evidence_observed_at_before_source:")
        for issue in issues
    )


def test_guided_validator_rejects_unknown_field_evidence_slot() -> None:
    snapshot = _context_thread_snapshot()
    guide = load_observation_guide()
    validator = _guided_validator(guide, "pass1", None, snapshot)
    mock = DeterministicMockAdapter()
    payload = mock._pass1_response(
        {"user": {"analysis_segmentation": snapshot.model_dump(mode="json")}}
    )
    payload.setdefault("field_evidence", {})[
        "entity.missing.entity_kind"
    ] = ["ev-1"]
    issues = validator(payload)
    assert any(
        issue.startswith("field_evidence_slot_unresolved:")
        for issue in issues
    )
