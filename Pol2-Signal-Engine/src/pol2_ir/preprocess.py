from __future__ import annotations

import re
from dataclasses import dataclass

from .models import Case, Span, Utterance


_BOUNDARY = re.compile(r"[。！？!?；;\n]+")


def _optional_text(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    return value.strip()


@dataclass(frozen=True)
class PreprocessedCase:
    case: Case
    utterances: list[Utterance]
    spans: list[Span]
    span_by_id: dict[str, Span]


def _trimmed_segments(text: str) -> list[tuple[int, int, str]]:
    segments: list[tuple[int, int, str]] = []
    start = 0
    quote_depth = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char in "“「『":
            quote_depth += 1
        elif char in "”」』":
            quote_depth = max(0, quote_depth - 1)
        elif char == '"':
            quote_depth = 0 if quote_depth else 1
        elif quote_depth == 0 and char in "。！？!?；;\n":
            _append_segment(segments, text, start, index)
            start = index + 1
        index += 1
    _append_segment(segments, text, start, len(text))
    if not segments and text.strip():
        segments.append((0, len(text), text))
    return segments


def _append_segment(target: list[tuple[int, int, str]], text: str, start: int, end: int) -> None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    if end > start:
        target.append((start, end, text[start:end]))


def preprocess_case(
    case_id: str,
    text: str,
    *,
    document_id: str | None = None,
    context: str = "unknown",
    world_mode: str = "unknown",
    quote_mode: str = "unknown",
    speaker: str | None = None,
    addressee: str | None = None,
    speaker_endorsement: str = "unknown",
) -> PreprocessedCase:
    speaker = _optional_text(speaker)
    addressee = _optional_text(addressee)
    case = Case(case_id=case_id, raw_text=text, document_id=document_id)
    utterances: list[Utterance] = []
    spans: list[Span] = []
    for index, (start, end, fragment) in enumerate(_trimmed_segments(text)):
        span_id = f"s-{case_id}-{index + 1}"
        utterance_id = f"u-{case_id}-{index + 1}"
        spans.append(Span(span_id=span_id, case_id=case_id, start=start, end=end, text=fragment))
        utterances.append(
            Utterance(
                utterance_id=utterance_id,
                case_id=case_id,
                text=fragment,
                span_ids=[span_id],
                speaker=speaker,
                addressee=addressee,
                context=context,
                world_mode=world_mode,
                quote_mode=quote_mode,
                speaker_endorsement=speaker_endorsement,
                source_order=index,
            )
        )
    return PreprocessedCase(case=case, utterances=utterances, spans=spans, span_by_id={s.span_id: s for s in spans})
