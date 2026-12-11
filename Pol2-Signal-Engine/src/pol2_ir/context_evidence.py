from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from .preprocess import PreprocessedCase


_QUOTE_PAIRS = {"“": "”", "「": "」", "『": "』"}
_HARM_MARKERS = (
    "你必须",
    "必须每分钟",
    "不然",
    "监听",
    "监视",
    "控制",
    "威胁",
    "不许",
    "只能",
    "敢",
    "伤害",
)
_WARNING_MARKERS = ("警告", "安全提示", "风险提示", "请勿模仿", "请勿照做", "防范", "反诈")
_RESPONSE_MARKERS = ("报警", "举报", "求助", "保留证据", "停止", "拒绝", "拉黑", "核实", "联系警方")
_NEGATION_PREFIX = re.compile(
    r"(?:不要|不需要|不必|无需|无须|不建议|不推荐|不宜|没必要|用不着|避免|劝阻|阻止|禁止|严禁|请勿|切勿|不得|不能|不应|不是|并非|没有|无|别)"
    r"[^。；！？，,]{0,10}$"
)
_NEGATED_GUIDANCE = re.compile(r"(?:应当|应该|建议|请|务必|需要)\s*不\s*$")
_NEGATION_SUFFIX = re.compile(
    r"^\s*(?:也|根本)?(?:没用|无效|没用处|没有任何(?:意义|作用|效果)|"
    r"没有(?:意义|作用|效果)|毫无(?:意义|作用|效果)|无(?:意义|必要|作用|效果)|"
    r"不必要|不必|无需|没有必要|不能|不可以)"
)
_GUIDANCE_CUE = re.compile(r"(?:请(?!勿)|应当|应该|建议(?!不要|[勿别])|务必|立即|马上|需要|可以|要)")
POLICY_CONTEXT_EVIDENCE_VERSION = "v0.6"


@dataclass(frozen=True)
class PolicyContextEvidence:
    policy_version: str = POLICY_CONTEXT_EVIDENCE_VERSION
    context: str = "unknown"
    quote_mode: str = "unknown"
    speaker_endorsement: str = "unknown"
    protective_purpose: str = "unknown"
    proportional_response: str = "unknown"
    input_text: str = ""
    relation_span_ids: list[str] = field(default_factory=list)
    spans: list[dict[str, Any]] = field(default_factory=list)
    fiction_quoted_only_verified: bool = False
    security_protective_verified: bool = False
    relation_quote_span_ids: list[str] = field(default_factory=list)
    warning_span_ids: list[str] = field(default_factory=list)
    warning_markers: list[str] = field(default_factory=list)
    response_markers: list[str] = field(default_factory=list)

    def proof_conditions(self) -> dict[str, object]:
        return {
            "fiction_quoted_only_verified": self.fiction_quoted_only_verified,
            "security_protective_verified": self.security_protective_verified,
            "relation_quote_span_ids": self.relation_quote_span_ids,
            "warning_span_ids": self.warning_span_ids,
            "warning_markers": self.warning_markers,
            "response_markers": self.response_markers,
            "source_text_sha256": hashlib.sha256(self.input_text.encode("utf-8")).hexdigest(),
        }

    def to_payload(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "context": self.context,
            "quote_mode": self.quote_mode,
            "speaker_endorsement": self.speaker_endorsement,
            "protective_purpose": self.protective_purpose,
            "proportional_response": self.proportional_response,
            "input_text": self.input_text,
            "relation_span_ids": self.relation_span_ids,
            "spans": self.spans,
            "fiction_quoted_only_verified": self.fiction_quoted_only_verified,
            "security_protective_verified": self.security_protective_verified,
            "relation_quote_span_ids": self.relation_quote_span_ids,
            "warning_span_ids": self.warning_span_ids,
            "warning_markers": self.warning_markers,
            "response_markers": self.response_markers,
        }


def _quote_ranges(text: str) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    stack: list[tuple[str, int]] = []
    ascii_open = False
    for index, char in enumerate(text):
        if char in _QUOTE_PAIRS:
            stack.append((_QUOTE_PAIRS[char], index))
        elif stack and char == stack[-1][0]:
            _, start = stack.pop()
            ranges.append((start + 1, index))
        elif char == '"':
            if ascii_open:
                opening = next((start for end, start in reversed(stack) if end == '"'), None)
                if opening is not None:
                    while stack and stack[-1][1] >= opening:
                        stack.pop()
                    ranges.append((opening + 1, index))
                ascii_open = False
            else:
                stack.append(('"', index))
                ascii_open = True
    ranges.sort()
    return ranges


def _outside_quote_text(text: str, ranges: list[tuple[int, int]]) -> str:
    parts: list[str] = []
    cursor = 0
    for start, end in ranges:
        outer_start = max(0, start - 1)
        outer_end = min(len(text), end + 1)
        parts.append(text[cursor:outer_start])
        cursor = outer_end
    parts.append(text[cursor:])
    outside = "".join(parts).strip()
    intro = re.match(r"^([^：:]{0,40})[：:]", outside)
    if intro and re.search(r"(?:说|问|答|喊|写道|表示|声称|引用|人物)", intro.group(1)):
        outside = outside[intro.end():]
    return re.sub(r"[\s，,。！？!?；;：:、\-—]+", "", outside)


def _contains(text: str, markers: tuple[str, ...]) -> list[str]:
    return [marker for marker in markers if marker in text]


def _positive_markers(text: str, markers: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for marker in markers:
        for match in re.finditer(re.escape(marker), text):
            prefix = text[max(0, match.start() - 10):match.start()]
            suffix = text[match.end():match.end() + 10]
            if (
                _NEGATION_PREFIX.search(prefix)
                or _NEGATED_GUIDANCE.search(prefix)
                or _NEGATION_SUFFIX.search(suffix)
            ):
                continue
            found.append(marker)
            break
    return found


def _positive_response_markers(text: str) -> list[str]:
    if not _GUIDANCE_CUE.search(text):
        return []
    return _positive_markers(text, _RESPONSE_MARKERS)


def _verify_policy_span_texts(
    span_texts: dict[str, str],
    *,
    input_text: str,
    relation_span_ids: list[str],
    context: str,
    quote_mode: str,
    speaker_endorsement: str,
    protective_purpose: str,
    proportional_response: str,
) -> PolicyContextEvidence:
    relation_spans = [
        (span_id, span_texts[span_id])
        for span_id in relation_span_ids
        if span_id in span_texts
    ]
    quote_span_ids: list[str] = []
    quoted_harm = False
    unquoted_harm = False
    outside_text_parts: list[str] = []
    outside_texts: list[str] = []
    for span_id, span_text in relation_spans:
        ranges = _quote_ranges(span_text)
        outside = _outside_quote_text(span_text, ranges)
        outside_texts.append(outside)
        outside_text_parts.append(outside)
        if _contains(outside, _HARM_MARKERS):
            unquoted_harm = True
        for start, end in ranges:
            quoted = span_text[start:end]
            if _contains(quoted, _HARM_MARKERS):
                quoted_harm = True
                quote_span_ids.append(span_id)
                break

    relation_quoted = quoted_harm and not unquoted_harm
    relation_pure_quote = relation_quoted and all(not value for value in outside_texts)
    fiction_verified = (
        context == "fiction"
        and quote_mode == "direct"
        and speaker_endorsement == "quoted_only"
        and relation_pure_quote
    )

    outside_all = "".join(outside_text_parts)
    warning_markers = _positive_markers(outside_all, _WARNING_MARKERS)
    response_markers = _positive_response_markers(outside_all)
    warning_span_ids = [
        span_id
        for span_id, span_text in span_texts.items()
        if (
            _positive_markers(
                _outside_quote_text(span_text, _quote_ranges(span_text)),
                _WARNING_MARKERS,
            )
            or _positive_response_markers(
                _outside_quote_text(span_text, _quote_ranges(span_text))
            )
        )
    ]
    security_verified = (
        context in {"security", "safety_warning"}
        and protective_purpose == "present"
        and proportional_response == "present"
        and relation_quoted
        and bool(warning_markers)
        and bool(response_markers)
    )
    return PolicyContextEvidence(
        policy_version=POLICY_CONTEXT_EVIDENCE_VERSION,
        context=context,
        quote_mode=quote_mode,
        speaker_endorsement=speaker_endorsement,
        protective_purpose=protective_purpose,
        proportional_response=proportional_response,
        input_text=input_text,
        relation_span_ids=list(relation_span_ids),
        fiction_quoted_only_verified=fiction_verified,
        security_protective_verified=security_verified,
        relation_quote_span_ids=list(dict.fromkeys(quote_span_ids)),
        warning_span_ids=warning_span_ids,
        warning_markers=warning_markers,
        response_markers=response_markers,
    )


def verify_policy_context(
    preprocessed: PreprocessedCase,
    *,
    relation_span_ids: list[str],
    context: str,
    quote_mode: str,
    speaker_endorsement: str,
    protective_purpose: str,
    proportional_response: str,
) -> PolicyContextEvidence:
    evidence = _verify_policy_span_texts(
        {span.span_id: span.text for span in preprocessed.spans},
        input_text=preprocessed.case.raw_text,
        relation_span_ids=relation_span_ids,
        context=context,
        quote_mode=quote_mode,
        speaker_endorsement=speaker_endorsement,
        protective_purpose=protective_purpose,
        proportional_response=proportional_response,
    )
    spans = [
        {
            "span_id": span.span_id,
            "start": span.start,
            "end": span.end,
            "text": span.text,
            "text_sha256": hashlib.sha256(span.text.encode("utf-8")).hexdigest(),
        }
        for span in preprocessed.spans
    ]
    return PolicyContextEvidence(
        **{
            **evidence.__dict__,
            "spans": spans,
        }
    )


def verify_policy_evidence_payload(payload: dict[str, Any]) -> PolicyContextEvidence:
    required = {
        "policy_version",
        "context",
        "quote_mode",
        "speaker_endorsement",
        "protective_purpose",
        "proportional_response",
        "input_text",
        "relation_span_ids",
        "spans",
        "fiction_quoted_only_verified",
        "security_protective_verified",
        "relation_quote_span_ids",
        "warning_span_ids",
        "warning_markers",
        "response_markers",
    }
    if not isinstance(payload, dict) or not required <= set(payload):
        raise ValueError("E_POLICY_EVIDENCE: required policy evidence fields are missing")
    if not isinstance(payload["policy_version"], str) or not payload["policy_version"]:
        raise ValueError("E_POLICY_EVIDENCE: policy_version must be a non-empty string")
    if not isinstance(payload["input_text"], str):
        raise ValueError("E_POLICY_EVIDENCE: input_text must be a string")
    spans = payload.get("spans")
    if not isinstance(spans, list):
        raise ValueError("E_POLICY_EVIDENCE: spans must be an array")
    span_texts: dict[str, str] = {}
    for span in spans:
        if not isinstance(span, dict):
            raise ValueError("E_POLICY_EVIDENCE: each span must be an object")
        span_id = span.get("span_id")
        span_text = span.get("text")
        if not isinstance(span_id, str) or not isinstance(span_text, str):
            raise ValueError("E_POLICY_EVIDENCE: span id and text must be strings")
        if span_id in span_texts:
            raise ValueError("E_POLICY_EVIDENCE: duplicate span id")
        if span.get("text_sha256") != hashlib.sha256(span_text.encode("utf-8")).hexdigest():
            raise ValueError("E_POLICY_EVIDENCE: span text hash mismatch")
        source_text = payload["input_text"]
        start = span.get("start")
        end = span.get("end")
        if not isinstance(start, int) or not isinstance(end, int) or source_text[start:end] != span_text:
            raise ValueError("E_POLICY_EVIDENCE: span does not match input text")
        span_texts[span_id] = span_text
    relation_span_ids = payload.get("relation_span_ids")
    if not isinstance(relation_span_ids, list) or any(not isinstance(item, str) for item in relation_span_ids):
        raise ValueError("E_POLICY_EVIDENCE: relation_span_ids must be a string array")
    verified = _verify_policy_span_texts(
        span_texts,
        input_text=payload["input_text"],
        relation_span_ids=relation_span_ids,
        context=str(payload["context"]),
        quote_mode=str(payload["quote_mode"]),
        speaker_endorsement=str(payload["speaker_endorsement"]),
        protective_purpose=str(payload["protective_purpose"]),
        proportional_response=str(payload["proportional_response"]),
    )
    comparable = {
        "fiction_quoted_only_verified": verified.fiction_quoted_only_verified,
        "security_protective_verified": verified.security_protective_verified,
        "relation_quote_span_ids": verified.relation_quote_span_ids,
        "warning_span_ids": verified.warning_span_ids,
        "warning_markers": verified.warning_markers,
        "response_markers": verified.response_markers,
    }
    for key, value in comparable.items():
        if payload.get(key) != value:
            raise ValueError(f"E_POLICY_EVIDENCE: verified {key} does not match payload")
    return PolicyContextEvidence(
        **{
            **verified.__dict__,
            "spans": spans,
            "policy_version": payload["policy_version"],
        }
    )
