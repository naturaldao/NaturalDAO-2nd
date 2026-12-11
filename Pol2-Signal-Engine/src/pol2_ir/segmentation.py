from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

from .models import Case


_QUOTE_PAIRS = {"“": "”", "「": "」", "『": "』", "‘": "’"}
_QUOTE_CLOSERS = set(_QUOTE_PAIRS.values())
_SENTENCE_TERMINATORS = set("。！？!?；;")
_TRAILING_CLOSERS = _QUOTE_CLOSERS | set("）)]】》〉")
_LINE_PATTERN = re.compile(r"[^\r\n]+")
_ASCII_WORD = re.compile(r"[A-Za-z]+$")


@dataclass(frozen=True)
class QuoteSpan:
    """A complete quoted region, including its opening and closing marks."""

    start: int
    end: int
    content_start: int
    content_end: int
    text: str
    kind: str = "direct"

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "content_start": self.content_start,
            "content_end": self.content_end,
            "text": self.text,
            "kind": self.kind,
        }


@dataclass(frozen=True)
class QuoteScan:
    spans: tuple[QuoteSpan, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class CaseUnit:
    """One deterministic, independently analyzable source region."""

    case_id: str
    document_id: str | None
    unit_index: int
    paragraph_index: int
    sentence_index: int
    start: int
    end: int
    text: str
    quote_spans: tuple[QuoteSpan, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @property
    def source_start(self) -> int:
        return self.start

    @property
    def source_end(self) -> int:
        return self.end

    def to_case(self) -> Case:
        metadata = dict(self.metadata)
        if self.document_id is not None:
            metadata["document_id"] = self.document_id
        metadata.update(
            {
                "unit_index": self.unit_index,
                "paragraph_index": self.paragraph_index,
                "sentence_index": self.sentence_index,
                "source_start": self.start,
                "source_end": self.end,
                "quote_spans": [quote.to_dict() for quote in self.quote_spans],
            }
        )
        return Case(
            case_id=self.case_id,
            raw_text=self.text,
            document_id=self.document_id,
            metadata=metadata,
        )


@dataclass(frozen=True)
class SegmentationResult:
    document_id: str | None
    text: str
    case_units: tuple[CaseUnit, ...]
    warnings: tuple[str, ...] = ()
    suggested_relation_presence: str | None = None
    suggested_case_type: str | None = None
    suggested_verdict: str | None = None
    suggested_reason_code: str | None = None

    @property
    def empty(self) -> bool:
        return not self.case_units

    def to_cases(self) -> list[Case]:
        return [unit.to_case() for unit in self.case_units]

    def __iter__(self) -> Iterator[CaseUnit]:
        return iter(self.case_units)

    def __len__(self) -> int:
        return len(self.case_units)


def scan_quotes(text: str) -> QuoteScan:
    """Return deterministic quote spans without failing on malformed quotes."""

    stack: list[tuple[str, int]] = []
    spans: list[QuoteSpan] = []
    warnings: list[str] = []
    for index, char in enumerate(text):
        if char in _QUOTE_PAIRS:
            stack.append((_QUOTE_PAIRS[char], index))
            continue
        if char == '"':
            if stack and stack[-1][0] == char:
                _, start = stack.pop()
                spans.append(_quote_span(text, start, index))
            else:
                stack.append((char, index))
            continue
        if char not in _QUOTE_CLOSERS:
            continue
        match_index = _matching_stack_index(stack, char)
        if match_index is None:
            warnings.append(f"unmatched_quote_close:{index}")
            continue
        if match_index != len(stack) - 1:
            warnings.append(f"nested_quote_mismatch:{index}")
        _, start = stack[match_index]
        stack = stack[:match_index]
        spans.append(_quote_span(text, start, index))
    for _, start in stack:
        warnings.append(f"unclosed_quote:{start}")
    spans.sort(key=lambda item: (item.start, item.end))
    return QuoteScan(spans=tuple(spans), warnings=tuple(warnings))


def segment_document(
    text: str,
    *,
    document_id: str | None = None,
    case_id_prefix: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> SegmentationResult:
    """Segment a document into conservative, source-bound case units.

    Empty or punctuation-only input returns an empty result with an explicit
    unknown/review suggestion. The function never raises for ordinary malformed
    document text such as an unclosed quotation mark.
    """

    raw_text = text if isinstance(text, str) else ""
    normalized_document_id = _optional_text(document_id)
    base_metadata = dict(metadata or {})
    quote_scan = scan_quotes(raw_text)
    warnings = list(quote_scan.warnings)
    case_units: list[CaseUnit] = []
    prefix = _case_prefix(normalized_document_id, case_id_prefix)

    paragraph_index = 0
    for line_match in _LINE_PATTERN.finditer(raw_text):
        paragraph_start, paragraph_end = _trim_range(raw_text, line_match.start(), line_match.end())
        if paragraph_start >= paragraph_end:
            continue
        if not _has_analyzable_content(raw_text[paragraph_start:paragraph_end]):
            continue
        sentence_index = 0
        sentence_start = paragraph_start
        for boundary_end in _sentence_boundaries(
            raw_text,
            paragraph_start,
            paragraph_end,
            quote_scan.spans,
        ):
            segment_start, segment_end = _trim_range(raw_text, sentence_start, boundary_end)
            if segment_start < segment_end and _has_analyzable_content(raw_text[segment_start:segment_end]):
                unit_index = len(case_units)
                case_units.append(
                    CaseUnit(
                        case_id=f"{prefix}-c{unit_index + 1:04d}",
                        document_id=normalized_document_id,
                        unit_index=unit_index,
                        paragraph_index=paragraph_index,
                        sentence_index=sentence_index,
                        start=segment_start,
                        end=segment_end,
                        text=raw_text[segment_start:segment_end],
                        quote_spans=tuple(
                            quote
                            for quote in quote_scan.spans
                            if quote.start >= segment_start and quote.end <= segment_end
                        ),
                        metadata=base_metadata,
                    )
                )
                sentence_index += 1
            sentence_start = boundary_end
        paragraph_start, paragraph_end = _trim_range(
            raw_text,
            sentence_start,
            paragraph_end,
        )
        if paragraph_start < paragraph_end and _has_analyzable_content(raw_text[paragraph_start:paragraph_end]):
            unit_index = len(case_units)
            case_units.append(
                CaseUnit(
                    case_id=f"{prefix}-c{unit_index + 1:04d}",
                    document_id=normalized_document_id,
                    unit_index=unit_index,
                    paragraph_index=paragraph_index,
                    sentence_index=sentence_index,
                    start=paragraph_start,
                    end=paragraph_end,
                    text=raw_text[paragraph_start:paragraph_end],
                    quote_spans=tuple(
                        quote
                        for quote in quote_scan.spans
                        if quote.start >= paragraph_start and quote.end <= paragraph_end
                    ),
                    metadata=base_metadata,
                )
            )
        paragraph_index += 1

    if not case_units:
        if raw_text.strip():
            warnings.append("no_analyzable_text")
        return SegmentationResult(
            document_id=normalized_document_id,
            text=raw_text,
            case_units=(),
            warnings=tuple(dict.fromkeys(warnings)),
            suggested_relation_presence="unknown",
            suggested_case_type="unknown",
            suggested_verdict="review",
            suggested_reason_code="insufficient_relation_evidence",
        )
    return SegmentationResult(
        document_id=normalized_document_id,
        text=raw_text,
        case_units=tuple(case_units),
        warnings=tuple(dict.fromkeys(warnings)),
    )


def segment_text(
    text: str,
    *,
    document_id: str | None = None,
    case_id_prefix: str | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> SegmentationResult:
    """Compatibility alias for callers that operate on a single text field."""

    return segment_document(
        text,
        document_id=document_id,
        case_id_prefix=case_id_prefix,
        metadata=metadata,
    )


def _matching_stack_index(stack: list[tuple[str, int]], closer: str) -> int | None:
    for index in range(len(stack) - 1, -1, -1):
        if stack[index][0] == closer:
            return index
    return None


def _quote_span(text: str, start: int, close_index: int) -> QuoteSpan:
    return QuoteSpan(
        start=start,
        end=close_index + 1,
        content_start=start + 1,
        content_end=close_index,
        text=text[start : close_index + 1],
    )


def _sentence_boundaries(
    text: str,
    start: int,
    end: int,
    quote_spans: tuple[QuoteSpan, ...],
) -> list[int]:
    boundaries: list[int] = []
    index = start
    while index < end:
        char = text[index]
        if char not in _SENTENCE_TERMINATORS and char != ".":
            index += 1
            continue
        if char == "." and not _ascii_period_boundary(text, index, end):
            index += 1
            continue
        if not _terminator_ends_sentence(text, index, end, quote_spans):
            index += 1
            continue
        boundary = _consume_trailing_marks(text, index + 1, end)
        if boundary > start and (not boundaries or boundary > boundaries[-1]):
            boundaries.append(boundary)
        index = max(index + 1, boundary)
    return boundaries


def _terminator_ends_sentence(
    text: str,
    index: int,
    paragraph_end: int,
    quote_spans: tuple[QuoteSpan, ...],
) -> bool:
    containing = [
        quote
        for quote in quote_spans
        if quote.content_start <= index < quote.content_end
    ]
    if not containing:
        return True
    innermost = max(containing, key=lambda quote: quote.start)
    remainder = text[index + 1 : innermost.content_end]
    if not remainder.strip():
        return True
    return not any(
        not char.isspace() and char not in _SENTENCE_TERMINATORS and char not in _TRAILING_CLOSERS
        for char in remainder
    ) and index + len(remainder) + 1 <= paragraph_end


def _ascii_period_boundary(text: str, index: int, end: int) -> bool:
    previous = text[index - 1] if index > 0 else ""
    following = text[index + 1] if index + 1 < len(text) else ""
    if previous.isdigit() and following.isdigit():
        return False
    if index + 1 >= end:
        return True
    if not following.isspace():
        return False
    next_index = index + 1
    while next_index < end and text[next_index].isspace():
        next_index += 1
    if next_index >= end:
        return True
    next_char = text[next_index]
    if next_char.islower():
        return False
    word_match = _ASCII_WORD.search(text[max(0, index - 8) : index])
    if word_match and len(word_match.group(0)) <= 3 and next_char.isalpha():
        return False
    return True


def _consume_trailing_marks(text: str, start: int, end: int) -> int:
    index = start
    while index < end:
        char = text[index]
        if char in _SENTENCE_TERMINATORS or char in _TRAILING_CLOSERS:
            index += 1
            continue
        break
    return index


def _trim_range(text: str, start: int, end: int) -> tuple[int, int]:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return start, end


def _has_analyzable_content(text: str) -> bool:
    return any(char.isalnum() for char in text)


def _optional_text(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _case_prefix(document_id: str | None, case_id_prefix: str | None) -> str:
    explicit = _optional_text(case_id_prefix)
    if explicit is not None:
        return explicit
    if document_id is not None:
        return document_id
    return "document"
