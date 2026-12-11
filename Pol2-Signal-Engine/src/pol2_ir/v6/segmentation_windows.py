from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal, Mapping, Sequence

from pydantic import Field, model_validator

from .contracts import (
    ContractBundle,
    PriorContextManifest,
    SegmentationContextHints,
    SegmentationInput,
    SemanticSegmentationSnapshot,
    V6Model,
    canonical_hash,
    raw_source_hash,
    raw_span_hash,
)
from .segmentation import BoundaryHint, scan_boundary_hints, scan_quotes
from .segmentation_runtime import (
    SegmentationModelAdapter,
    SegmentationProviderMetadata,
    run_semantic_segmentation_windows,
)


WINDOW_ID_BASIS = "unicode_codepoint_half_open"
_RELATION_CUES = (
    "如果",
    "要是",
    "假如",
    "否则",
    "不然",
    "因为",
    "所以",
    "但是",
    "不仅",
    "只有",
    "才",
    "必须",
    "要求",
    "规定",
    "禁止",
    "允许",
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
    "对方",
    "前者",
    "后者",
    "上述",
    "并非",
    "无",
    "都不",
    "均未",
)
_COMMON_NAME_STARTS = set(
    "甲乙丙丁李王张赵陈刘杨黄周吴徐孙马朱胡郭何高林罗郑梁谢宋唐许韩冯邓曹彭曾萧田董袁潘于蒋蔡余杜叶程苏魏吕任沈姚卢姜崔钟谭陆汪范金石廖贾夏韦傅方白邹孟熊秦邱江尹薛闫段雷侯龙史陶黎贺顾毛郝龚邵万钱严覃武戴莫孔向汤"
)
_LIST_MARKER = re.compile(r"^\s*(?:[-*+•]|\d+[.、)])\s+")
_HEADING_MARKER = re.compile(r"^\s*#{1,6}\s+")
_CHINESE_HEADING = re.compile(r"^\s*第.{1,20}[章节篇]")
_CONDITION_CUES = (
    "如果",
    "要是",
    "假如",
    "若",
    "一旦",
    "除非",
    "即使",
    "只有",
    "只要",
    "否则",
    "不然",
)
_COMPANY_SUFFIXES = ("公司", "集团", "银行", "大学", "组织", "委员会")
_PRONOUN_REFERENCES = ("他", "她", "它", "他们", "她们", "对方", "前者", "后者", "上述", "该", "其")
_NONLOCAL_RELATION_CUES = (
    "否则",
    "并非",
    "无",
    "都不",
    "均未",
    "对方",
    "前者",
    "后者",
    "上述",
)
_RELATION_VERBS = (
    "要求",
    "表示",
    "认为",
    "说",
    "提交",
    "批准",
    "宣布",
    "决定",
    "离开",
    "回来",
    "发送",
    "确认",
    "讨论",
    "拒绝",
    "处罚",
    "威胁",
    "签字",
    "更新",
    "发布",
    "申请",
)
_MENTION_TRIGGER_WORDS = _RELATION_VERBS + (
    "随后",
    "后来",
    "继续",
    "再次",
    "也",
    "又",
)
_GENERIC_LATIN_WORDS = {
    "the",
    "this",
    "that",
    "with",
    "from",
    "and",
    "for",
    "plan",
    "project",
    "today",
    "clear",
}


class PlannedSegmentationWindow(V6Model):
    window_id: str = Field(min_length=1)
    window_start: int = Field(ge=0)
    window_end: int = Field(gt=0)
    window_source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    overlap_prior_window_ids: list[str]
    prior_context_refs: list[str]
    oversized: bool

    @model_validator(mode="after")
    def _range(self) -> "PlannedSegmentationWindow":
        if self.window_end <= self.window_start:
            raise ValueError("planned window end must be after start")
        return self


class SegmentationWindowPlan(V6Model):
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_length: int = Field(ge=0)
    max_window_chars: int = Field(gt=0)
    requested_context_overlap_chars: int = Field(ge=0)
    effective_context_overlap_chars: int = Field(ge=2)
    global_offset_basis: Literal["unicode_codepoint_half_open"]
    status: Literal["complete", "review"]
    review_flags: list[str]
    windows: list[PlannedSegmentationWindow] = Field(min_length=1)
    global_non_whitespace_covered: bool
    plan_fingerprint: str = Field(min_length=1)

    @model_validator(mode="after")
    def _window_contract(self) -> "SegmentationWindowPlan":
        if (self.status == "review") != bool(self.review_flags):
            raise ValueError("plan status must be review exactly when review_flags is non-empty")
        if self.windows[0].window_start != 0:
            raise ValueError("first planned window must start at zero")
        if self.windows[-1].window_end != self.source_length:
            raise ValueError("last planned window must end at source length")
        for left, right in zip(self.windows, self.windows[1:]):
            if right.window_start >= right.window_end:
                raise ValueError("planned windows must be ordered")
            if right.window_start >= left.window_end:
                raise ValueError("all internal planned windows require overlap")
            if left.window_end - right.window_start < self.effective_context_overlap_chars:
                raise ValueError("window overlap is less than the effective context overlap")
            if right.window_id in left.overlap_prior_window_ids:
                raise ValueError("window cannot overlap itself")
        if not self.global_non_whitespace_covered:
            raise ValueError("planned windows must cover all non-whitespace content")
        return self


class SegmentationWindowRunResult(V6Model):
    plan: SegmentationWindowPlan
    segmentation_inputs: list[SegmentationInput]
    snapshot: SemanticSegmentationSnapshot


class ProtectedUnit(V6Model):
    start: int = Field(ge=0)
    end: int = Field(gt=0)


class ProtectedUnitAnalysis(V6Model):
    units: list[ProtectedUnit]
    review_flags: list[str]
    forced_oversized_ranges: list[ProtectedUnit]


def _normalized_hints(
    source_text: str,
    boundary_hints: Sequence[BoundaryHint | Mapping[str, Any] | Any],
) -> list[BoundaryHint]:
    hints: list[BoundaryHint] = []
    seen: set[tuple[str, int, int]] = set()
    for item in boundary_hints:
        if isinstance(item, BoundaryHint):
            kind = str(item.kind)
            start = item.start
            end = item.end
        elif isinstance(item, Mapping):
            kind = str(item["kind"])
            start = int(item["start"])
            end = int(item["end"])
        else:
            kind = str(item.kind)
            start = int(item.start)
            end = int(item.end)
        if start < 0 or end > len(source_text) or end <= start:
            continue
        key = (kind, start, end)
        if key in seen:
            continue
        seen.add(key)
        hints.append(
            BoundaryHint(
                kind=kind,
                start=start,
                end=end,
                text_sha256=raw_span_hash(source_text[start:end]),
            )
        )
    return hints


def _entity_tokens(text: str) -> set[str]:
    tokens: set[str] = {char for char in "甲乙丙丁" if char in text}
    tokens.update(ref for ref in _PRONOUN_REFERENCES if ref in text)
    tokens.update(ref for ref in _NONLOCAL_RELATION_CUES if ref in text)
    tokens.update(
        match.group(0)
        for match in re.finditer(r"[A-Za-z][A-Za-z0-9_.-]+", text)
        if match.group(0).lower() not in _GENERIC_LATIN_WORDS
    )
    for match in re.finditer(r"[\u4e00-\u9fff]{2,6}", text):
        sequence = match.group(0)
        for size in range(2, min(5, len(sequence) + 1)):
            for offset in range(0, len(sequence) - size + 1):
                token = sequence[offset : offset + size]
                if token[0] in _COMMON_NAME_STARTS:
                    tokens.add(token)
    for suffix in _COMPANY_SUFFIXES:
        start = 0
        while True:
            index = text.find(suffix, start)
            if index < 0:
                break
            prefix = text[max(0, index - 4) : index]
            for size in range(2, min(4, len(prefix)) + 1):
                tokens.add(prefix[-size:] + suffix)
            start = index + len(suffix)
    for verb in _MENTION_TRIGGER_WORDS:
        start = 0
        while True:
            index = text.find(verb, start)
            if index < 0:
                break
            prefix = text[max(0, index - 4) : index]
            for size in range(2, min(4, len(prefix)) + 1):
                candidate = prefix[-size:]
                if all("\u4e00" <= char <= "\u9fff" for char in candidate):
                    tokens.add(candidate)
            start = index + len(verb)
    return tokens


def _merge_units_by_ranges(
    units: list[tuple[int, int]],
    ranges: list[tuple[int, int]],
) -> list[tuple[int, int]]:
    if not ranges:
        return units
    merged: list[tuple[int, int]] = []
    for start, end in units:
        overlapping = [
            (range_start, range_end)
            for range_start, range_end in ranges
            if range_start < end and start < range_end
        ]
        if not overlapping:
            merged.append((start, end))
            continue
        cover_start = min([start] + [item[0] for item in overlapping])
        cover_end = max([end] + [item[1] for item in overlapping])
        if merged and cover_start < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], cover_end))
        else:
            merged.append((cover_start, cover_end))
    combined: list[tuple[int, int]] = []
    for start, end in merged:
        if combined and start < combined[-1][1]:
            combined[-1] = (combined[-1][0], max(combined[-1][1], end))
        else:
            combined.append((start, end))
    return combined


def _entity_closure_ranges(
    source_text: str,
    units: list[tuple[int, int]],
) -> tuple[list[tuple[int, int]], list[tuple[int, int]], list[str]]:
    tokens_by_unit = [
        _entity_tokens(source_text[start:end]) for start, end in units
    ]
    ranges: list[tuple[int, int]] = []
    unresolved_ranges: list[tuple[int, int]] = []
    review_flags: list[str] = []
    reference_cues = set(_PRONOUN_REFERENCES) | set(_NONLOCAL_RELATION_CUES)
    all_entity_tokens = set().union(*tokens_by_unit) if tokens_by_unit else set()
    for token in all_entity_tokens:
        if token in reference_cues:
            continue
        indices = [index for index, tokens in enumerate(tokens_by_unit) if token in tokens]
        if len(indices) >= 2:
            ranges.append((units[indices[0]][0], units[indices[-1]][1]))
    for index, tokens in enumerate(tokens_by_unit):
        if not tokens.intersection(reference_cues):
            continue
        prior = [
            prior_index
            for prior_index in range(index)
            if any(token not in reference_cues for token in tokens_by_unit[prior_index])
        ]
        if prior:
            ranges.append((units[prior[-1]][0], units[index][1]))
        else:
            unresolved_ranges.append(
                (
                    units[max(0, index - 1)][0],
                    units[index][1],
                )
            )
            review_flags.append("unresolved_relation_antecedent")
    return ranges, unresolved_ranges, review_flags


def _atomic_units(
    source_text: str,
    hints: Sequence[BoundaryHint],
) -> ProtectedUnitAnalysis:
    heading_starts = {
        hint.start for hint in hints if hint.kind in {"heading", "list_item"}
    }
    raw_units: list[tuple[int, int]] = []
    offset = 0
    for raw_line in source_text.splitlines(keepends=True):
        line = raw_line.rstrip("\r\n")
        content_end = offset + len(line)
        stripped = line.strip()
        atomic_line = bool(
            _LIST_MARKER.match(line)
            or _HEADING_MARKER.match(line)
            or _CHINESE_HEADING.match(line)
            or offset in heading_starts
        )
        if atomic_line:
            if stripped:
                raw_units.append((offset + len(line) - len(line.lstrip()), content_end))
        else:
            unit_start = offset + len(line) - len(line.lstrip())
            for index, char in enumerate(line):
                if char in "。！？!?；;":
                    end = offset + index + 1
                    if source_text[unit_start:end].strip():
                        raw_units.append((unit_start, end))
                    unit_start = end
                    while unit_start < content_end and source_text[unit_start].isspace():
                        unit_start += 1
            if unit_start < content_end and source_text[unit_start:content_end].strip():
                raw_units.append((unit_start, content_end))
        offset += len(raw_line)

    units = raw_units
    for quote in scan_quotes(source_text).spans:
        overlapping = [
            index
            for index, (start, end) in enumerate(units)
            if start < quote.end and quote.start < end
        ]
        if len(overlapping) > 1:
            first = overlapping[0]
            last = overlapping[-1]
            units = units[:first] + [(units[first][0], units[last][1])] + units[last + 1 :]

    closure_ranges, unresolved_ranges, review_flags = _entity_closure_ranges(
        source_text, units
    )
    units = _merge_units_by_ranges(units, closure_ranges)
    units = _merge_units_by_ranges(units, unresolved_ranges)

    merged: list[tuple[int, int]] = []
    index = 0
    while index < len(units):
        start, end = units[index]
        text = source_text[start:end]
        merge_next = False
        if index + 1 < len(units):
            next_start, next_end = units[index + 1]
            next_text = source_text[next_start:next_end]
            condition_present = any(cue in text for cue in _CONDITION_CUES)
            repeated_name = bool(
                text.strip(" 。！？!?；;\n")
                and next_text.strip(" 。！？!?；;\n")
                and text.strip(" 。！？!?；;\n")[0]
                == next_text.strip(" 。！？!?；;\n")[0]
                and text.strip(" 。！？!?；;\n")[0] in _COMMON_NAME_STARTS
            )
            merge_next = condition_present or repeated_name
            if merge_next:
                end = next_end
                index += 1
        merged.append((start, end))
        index += 1
    return ProtectedUnitAnalysis(
        units=[ProtectedUnit(start=start, end=end) for start, end in merged],
        review_flags=sorted(set(review_flags)),
        forced_oversized_ranges=[
            ProtectedUnit(start=start, end=end)
            for start, end in unresolved_ranges
        ],
    )


def analyze_protected_units(
    source_text: str,
    boundary_hints: Sequence[BoundaryHint | Mapping[str, Any] | Any],
) -> ProtectedUnitAnalysis:
    return _atomic_units(source_text, _normalized_hints(source_text, boundary_hints))


def _relation_bearing_unit(source_text: str, start: int, end: int) -> bool:
    text = source_text[start:end]
    return any(cue in text for cue in _RELATION_CUES)


def _window_id(index: int, start: int, end: int, source_text: str) -> str:
    digest = raw_span_hash(source_text[start:end])
    return f"w-{index:04d}-{start:08d}-{end:08d}-{digest[:8]}"


def _plan_fingerprint(
    *,
    source_sha256: str,
    max_window_chars: int,
    requested_context_overlap_chars: int,
    effective_context_overlap_chars: int,
    global_offset_basis: str,
    status: str,
    windows: Sequence[PlannedSegmentationWindow],
    review_flags: Sequence[str],
    global_non_whitespace_covered: bool,
) -> str:
    return canonical_hash(
        {
            "source_sha256": source_sha256,
            "max_window_chars": max_window_chars,
            "requested_context_overlap_chars": requested_context_overlap_chars,
            "effective_context_overlap_chars": effective_context_overlap_chars,
            "global_offset_basis": global_offset_basis,
            "status": status,
            "windows": [window.model_dump(mode="json") for window in windows],
            "review_flags": sorted(review_flags),
            "global_non_whitespace_covered": global_non_whitespace_covered,
        }
    )


def plan_segmentation_windows(
    source_text: str,
    max_window_chars: int,
    context_overlap_chars: int,
    boundary_hints: Sequence[BoundaryHint | Mapping[str, Any] | Any],
) -> SegmentationWindowPlan:
    if not isinstance(source_text, str):
        raise TypeError("source_text must be a string")
    if max_window_chars <= 0:
        raise ValueError("max_window_chars must be positive")
    if context_overlap_chars < 0:
        raise ValueError("context_overlap_chars cannot be negative")
    if not source_text:
        raise ValueError("source_text must not be empty")
    hints = _normalized_hints(source_text, boundary_hints)
    unit_analysis = _atomic_units(source_text, hints)
    units = [(unit.start, unit.end) for unit in unit_analysis.units]
    forced_oversized_ranges = [
        (item.start, item.end) for item in unit_analysis.forced_oversized_ranges
    ]
    effective_overlap = max(2, context_overlap_chars)
    source_length = len(source_text)
    review_flags: set[str] = set(unit_analysis.review_flags)
    if not source_text.strip():
        oversized = source_length > max_window_chars
        review_flags.update({"blank_source", "no_safe_split"})
        if oversized:
            review_flags.add("window_size_exceeded")
        window = PlannedSegmentationWindow(
            window_id=_window_id(0, 0, source_length, source_text),
            window_start=0,
            window_end=source_length,
            window_source_sha256=raw_span_hash(source_text),
            overlap_prior_window_ids=[],
            prior_context_refs=[],
            oversized=oversized,
        )
        source_sha256 = raw_source_hash(source_text)
        fingerprint = _plan_fingerprint(
            source_sha256=source_sha256,
            max_window_chars=max_window_chars,
            requested_context_overlap_chars=context_overlap_chars,
            effective_context_overlap_chars=effective_overlap,
            global_offset_basis=WINDOW_ID_BASIS,
            status="review",
            windows=[window],
            review_flags=review_flags,
            global_non_whitespace_covered=True,
        )
        return SegmentationWindowPlan(
            source_sha256=source_sha256,
            source_length=source_length,
            max_window_chars=max_window_chars,
            requested_context_overlap_chars=context_overlap_chars,
            effective_context_overlap_chars=effective_overlap,
            global_offset_basis=WINDOW_ID_BASIS,
            status="review",
            review_flags=sorted(review_flags),
            windows=[window],
            global_non_whitespace_covered=True,
            plan_fingerprint=fingerprint,
        )
    raw_windows: list[tuple[int, int, bool]] = []
    start = 0
    index = 0
    while start < source_length:
        remaining_units = [unit for unit in units if unit[1] > start]
        if not remaining_units:
            review_flags.add("no_safe_split")
            break
        if remaining_units[-1][1] - start <= max_window_chars:
            end = source_length
        else:
            target = start + max_window_chars
            full_units = [unit for unit in remaining_units if unit[1] <= target]
            if len(full_units) >= 2:
                end = full_units[-1][1]
                last_unit = full_units[-1]
                next_units = [unit for unit in remaining_units if unit[0] >= last_unit[1]]
                if (
                    next_units
                    and _relation_bearing_unit(source_text, *last_unit)
                    and next_units[0][1]
                    <= target + max(32, effective_overlap * 4)
                ):
                    end = next_units[0][1]
            elif full_units:
                next_units = [unit for unit in remaining_units if unit[0] >= full_units[-1][1]]
                if next_units:
                    end = next_units[0][1]
                    review_flags.add("window_size_exceeded")
                else:
                    end = source_length
            else:
                end = remaining_units[0][1]
                review_flags.add("window_size_exceeded")
            if end >= remaining_units[-1][1]:
                end = source_length
        oversized = end - start > max_window_chars or any(
            range_start < end and start < range_end
            for range_start, range_end in forced_oversized_ranges
        )
        if oversized:
            review_flags.add("window_size_exceeded")
        raw_windows.append((start, end, oversized))
        index += 1
        if end >= source_length:
            break
        complete_units = [
            unit for unit in remaining_units if unit[0] >= start and unit[1] <= end
        ]
        if len(complete_units) < 2:
            raw_windows[-1] = (
                start,
                source_length,
                source_length - start > max_window_chars,
            )
            review_flags.update({"no_safe_split", "window_size_exceeded"})
            break
        next_start = complete_units[-1][0]
        if next_start <= start or end - next_start < effective_overlap:
            raw_windows[-1] = (
                start,
                source_length,
                source_length - start > max_window_chars,
            )
            review_flags.update({"no_safe_split", "window_size_exceeded"})
            break
        start = next_start

    windows: list[PlannedSegmentationWindow] = []
    for window_index, (window_start, window_end, oversized) in enumerate(raw_windows):
        overlap_prior_window_ids = [
            prior.window_id
            for prior in windows
            if prior.window_start < window_end and window_start < prior.window_end
        ]
        prior_context_refs = []
        for prior in windows:
            if prior.window_start < window_end and window_start < prior.window_end:
                overlap_start = max(prior.window_start, window_start)
                overlap_end = min(prior.window_end, window_end)
                prior_context_refs.append(
                    f"prior-overlap:{prior.window_id}:{overlap_start}:{overlap_end}"
                )
        windows.append(
            PlannedSegmentationWindow(
                window_id=_window_id(window_index, window_start, window_end, source_text),
                window_start=window_start,
                window_end=window_end,
                window_source_sha256=raw_span_hash(source_text[window_start:window_end]),
                overlap_prior_window_ids=overlap_prior_window_ids,
                prior_context_refs=prior_context_refs,
                oversized=oversized,
            )
        )

    covered = [False] * source_length
    for window in windows:
        for position in range(window.window_start, window.window_end):
            covered[position] = True
    non_whitespace_covered = all(
        covered[position] or source_text[position].isspace()
        for position in range(source_length)
    )
    if not non_whitespace_covered:
        review_flags.add("content_gap")
    if len(windows) > 1 and effective_overlap < 1:
        review_flags.add("unsafe_boundary")
    status = "review" if review_flags else "complete"
    source_sha256 = raw_source_hash(source_text)
    fingerprint = _plan_fingerprint(
        source_sha256=source_sha256,
        max_window_chars=max_window_chars,
        requested_context_overlap_chars=context_overlap_chars,
        effective_context_overlap_chars=effective_overlap,
        global_offset_basis=WINDOW_ID_BASIS,
        status=status,
        windows=windows,
        review_flags=review_flags,
        global_non_whitespace_covered=non_whitespace_covered,
    )
    return SegmentationWindowPlan(
        source_sha256=source_sha256,
        source_length=source_length,
        max_window_chars=max_window_chars,
        requested_context_overlap_chars=context_overlap_chars,
        effective_context_overlap_chars=effective_overlap,
        global_offset_basis=WINDOW_ID_BASIS,
        status=status,
        review_flags=sorted(review_flags),
        windows=windows,
        global_non_whitespace_covered=non_whitespace_covered,
        plan_fingerprint=fingerprint,
    )


def build_segmentation_inputs_from_plan(
    source_text: str,
    plan: SegmentationWindowPlan,
    *,
    case_id: str,
    document_id: str,
    decision_request_id: str,
    decision_time: datetime,
    evidence_cutoff: datetime,
    source_known_at: datetime,
    boundary_hints: Sequence[BoundaryHint | Mapping[str, Any] | Any],
    context_hints: SegmentationContextHints | Mapping[str, Any],
    locale: str | None = None,
) -> list[SegmentationInput]:
    if raw_source_hash(source_text) != plan.source_sha256:
        raise ValueError("window plan does not match source text")
    if plan.effective_context_overlap_chars < 2:
        raise ValueError("effective_context_overlap_chars must be at least 2")
    expected_plan_fingerprint = _plan_fingerprint(
        source_sha256=plan.source_sha256,
        max_window_chars=plan.max_window_chars,
        requested_context_overlap_chars=plan.requested_context_overlap_chars,
        effective_context_overlap_chars=plan.effective_context_overlap_chars,
        global_offset_basis=plan.global_offset_basis,
        status=plan.status,
        windows=plan.windows,
        review_flags=plan.review_flags,
        global_non_whitespace_covered=plan.global_non_whitespace_covered,
    )
    if plan.plan_fingerprint != expected_plan_fingerprint:
        raise ValueError("window plan fingerprint does not match plan payload")
    normalized_context_hints = (
        context_hints
        if isinstance(context_hints, SegmentationContextHints)
        else SegmentationContextHints.model_validate(context_hints)
    )
    hints = _normalized_hints(source_text, boundary_hints)
    windows_by_id = {window.window_id: window for window in plan.windows}
    inputs: list[SegmentationInput] = []
    for window in plan.windows:
        prior_manifests: list[PriorContextManifest] = []
        for prior_id in window.overlap_prior_window_ids:
            prior = windows_by_id[prior_id]
            overlap_start = max(prior.window_start, window.window_start)
            overlap_end = min(prior.window_end, window.window_end)
            excerpt = source_text[overlap_start:overlap_end]
            prior_manifests.append(
                PriorContextManifest(
                    segment_ref=None,
                    utterance_ref=None,
                    context_ref=f"prior-overlap:{prior_id}:{overlap_start}:{overlap_end}",
                    excerpt=excerpt,
                    span_sha256=raw_span_hash(excerpt),
                    known_at=source_known_at,
                )
            )
        window_boundary_hints = [
            hint
            for hint in hints
            if window.window_start <= hint.start and hint.end <= window.window_end
        ]
        inputs.append(
            SegmentationInput(
                contract_version="pol2-v6-segmentation-input-v1",
                segmentation_request_id=f"{decision_request_id}:{window.window_id}",
                window_id=window.window_id,
                window_start=window.window_start,
                window_end=window.window_end,
                window_source_sha256=window.window_source_sha256,
                overlap_prior_window_ids=window.overlap_prior_window_ids,
                global_offset_basis=WINDOW_ID_BASIS,
                case_id=case_id,
                document_id=document_id,
                decision_request_id=decision_request_id,
                decision_time=decision_time,
                evidence_cutoff=evidence_cutoff,
                source_text=source_text,
                offset_basis=WINDOW_ID_BASIS,
                source_sha256=raw_source_hash(source_text),
                source_known_at=source_known_at,
                locale=locale,
                boundary_hints=[
                    {
                        "kind": str(hint.kind),
                        "start": hint.start,
                        "end": hint.end,
                    }
                    for hint in window_boundary_hints
                ],
                context_hints=normalized_context_hints,
                prior_context_manifest=prior_manifests,
            )
        )
    return inputs


def plan_windows_and_run_segmentation(
    source_text: str,
    adapter: SegmentationModelAdapter | Sequence[SegmentationModelAdapter],
    *,
    max_window_chars: int,
    context_overlap_chars: int,
    boundary_hints: Sequence[BoundaryHint | Mapping[str, Any] | Any] | None,
    case_id: str,
    document_id: str,
    decision_request_id: str,
    decision_time: datetime,
    evidence_cutoff: datetime,
    source_known_at: datetime,
    now: datetime,
    context_hints: SegmentationContextHints | Mapping[str, Any],
    locale: str | None = None,
    provider_metadata: SegmentationProviderMetadata | Mapping[str, Any] | None = None,
    max_repair_attempts: int = 0,
    contract_bundle: ContractBundle | None = None,
) -> SegmentationWindowRunResult:
    hints = (
        list(boundary_hints)
        if boundary_hints is not None
        else list(scan_boundary_hints(source_text))
    )
    plan = plan_segmentation_windows(
        source_text,
        max_window_chars,
        context_overlap_chars,
        hints,
    )
    inputs = build_segmentation_inputs_from_plan(
        source_text,
        plan,
        case_id=case_id,
        document_id=document_id,
        decision_request_id=decision_request_id,
        decision_time=decision_time,
        evidence_cutoff=evidence_cutoff,
        source_known_at=source_known_at,
        boundary_hints=hints,
        context_hints=context_hints,
        locale=locale,
    )
    snapshot = run_semantic_segmentation_windows(
        inputs,
        adapter,
        now=now,
        provider_metadata=provider_metadata,
        max_repair_attempts=max_repair_attempts,
        contract_bundle=contract_bundle,
        planner_review_flags=plan.review_flags if plan.status == "review" else (),
    )
    return SegmentationWindowRunResult(
        plan=plan,
        segmentation_inputs=inputs,
        snapshot=snapshot,
    )
