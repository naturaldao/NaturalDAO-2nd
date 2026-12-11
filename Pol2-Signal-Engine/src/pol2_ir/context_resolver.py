from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .segmentation import CaseUnit, scan_quotes


_CONTEXT_ALIASES = {
    "real": "real",
    "fiction": "fiction",
    "fictional": "fiction",
    "security": "security",
    "safety_warning": "security",
    "safety-warning": "security",
    "security_warning": "security",
    "author_endorsed": "real",
    "fiction_to_real": "real",
    "unknown": "unknown",
}
_WORLD_ALIASES = {
    "real": "real",
    "fiction": "fiction",
    "fictional": "fiction",
    "unknown": "unknown",
}
_QUOTE_ALIASES = {
    "none": "none",
    "direct": "direct",
    "reported": "reported",
    "unknown": "unknown",
}
_ENDORSEMENT_ALIASES = {
    "endorsed": "endorsed",
    "quoted_only": "quoted_only",
    "quoted-only": "quoted_only",
    "unknown": "unknown",
}
_FICTION_MARKERS = (
    "小说中",
    "小说里",
    "故事中",
    "故事里",
    "剧本中",
    "剧本里",
    "台词",
    "虚构",
    "童话",
    "寓言",
    "电影中",
    "电影里",
    "电视剧",
    "动画中",
    "动画里",
    "角色扮演",
)
_SECURITY_MARKERS = (
    "安全提示",
    "风险提示",
    "反诈提醒",
    "防范提醒",
    "请勿模仿",
    "请勿照做",
    "警告：",
)
_REPORTED_MARKERS = ("据报道", "据称", "据转述", "转述", "消息称", "原文称")
_QUOTED_ONLY_MARKERS = ("引用", "引述", "转述", "台词", "角色说")
_PRONOUNS = {
    "我",
    "你",
    "他",
    "她",
    "它",
    "我们",
    "你们",
    "他们",
    "她们",
    "对方",
    "自己",
    "某人",
    "有人",
}
_LABEL_PREFIXES = {
    "安全提示",
    "风险提示",
    "警告",
    "注意",
    "说明",
    "背景",
    "摘要",
    "备注",
    "地点",
    "时间",
    "标题",
    "正文",
    "例如",
    "题记",
    "旁白",
    "作者",
    "本文",
    "文中",
}
_NAME = r"[\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9_\-]{0,15}"
_ADDRESSEE_PATTERN = re.compile(
    rf"^\s*(?P<speaker>{_NAME}?)(?:对|向|跟|和|给)(?P<addressee>{_NAME}?)(?:说|问|答|讲|喊|回复|发消息)"
)
_ROLE_SPEAKER_PATTERN = re.compile(
    rf"(?:角色|人物|主角|演员)(?P<speaker>{_NAME}?)(?:说|问|答|喊|写道)"
)
_DIRECT_SPEAKER_PATTERN = re.compile(
    rf"^\s*(?P<speaker>{_NAME}?)(?:说|问|答|喊|写道|表示)(?:道)?[：:]"
)
_DIALOGUE_LABEL_PATTERN = re.compile(r"^\s*(?P<speaker>[^\s：:，。！？!?]{1,20})\s*[：:]")
_NEGATED_CUE = re.compile(r"(?:不是|并非|不属于|不算|没有|不能视为|不要当作)\s*$")


@dataclass(frozen=True)
class ResolvedContext:
    speaker: str | None = None
    addressee: str | None = None
    context: str = "unknown"
    world_mode: str = "unknown"
    quote_mode: str = "unknown"
    speaker_endorsement: str = "unknown"
    provenance: Mapping[str, str] = field(default_factory=dict)
    evidence: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def as_pipeline_kwargs(self) -> dict[str, str | None]:
        return {
            "speaker": self.speaker,
            "addressee": self.addressee,
            "context": self.context,
            "world_mode": self.world_mode,
            "quote_mode": self.quote_mode,
            "speaker_endorsement": self.speaker_endorsement,
        }

    def as_metadata(self) -> dict[str, Any]:
        return {
            **self.as_pipeline_kwargs(),
            "context_provenance": dict(self.provenance),
            "context_evidence": list(self.evidence),
            "context_warnings": list(self.warnings),
        }


def resolve_context(
    source: str | CaseUnit,
    *,
    metadata: Mapping[str, Any] | None = None,
) -> ResolvedContext:
    """Resolve context with explicit metadata taking precedence over cues.

    Missing or indeterminate fields remain ``unknown``. Plain prose is never
    silently classified as ``real``.
    """

    if isinstance(source, CaseUnit):
        text = source.text
        merged_metadata = dict(source.metadata)
    else:
        text = source if isinstance(source, str) else ""
        merged_metadata = {}
    if metadata:
        merged_metadata.update(metadata)

    warnings: list[str] = []
    evidence: list[str] = []
    provenance: dict[str, str] = {}

    explicit_context, context_source = _explicit_enum(
        merged_metadata,
        "context",
        _CONTEXT_ALIASES,
    )
    explicit_world, world_source = _explicit_enum(
        merged_metadata,
        "world_mode",
        _WORLD_ALIASES,
    )
    explicit_quote, quote_source = _explicit_enum(
        merged_metadata,
        "quote_mode",
        _QUOTE_ALIASES,
    )
    explicit_endorsement, endorsement_source = _explicit_enum(
        merged_metadata,
        "speaker_endorsement",
        _ENDORSEMENT_ALIASES,
    )
    explicit_speaker, speaker_source = _explicit_name(merged_metadata.get("speaker"), have="speaker" in merged_metadata)
    explicit_addressee, addressee_source = _explicit_name(
        merged_metadata.get("addressee"),
        have="addressee" in merged_metadata,
    )
    warnings.extend(_invalid_enum_warnings(merged_metadata, context_source, "context"))
    warnings.extend(_invalid_enum_warnings(merged_metadata, world_source, "world_mode"))
    warnings.extend(_invalid_enum_warnings(merged_metadata, quote_source, "quote_mode"))
    warnings.extend(
        _invalid_enum_warnings(merged_metadata, endorsement_source, "speaker_endorsement")
    )

    fiction_hits = _marker_hits(text, _FICTION_MARKERS)
    security_hits = _marker_hits(text, _SECURITY_MARKERS)
    if fiction_hits:
        evidence.extend(f"context:fiction:{marker}" for marker in fiction_hits)
    if security_hits:
        evidence.extend(f"context:security:{marker}" for marker in security_hits)

    context = explicit_context
    if context is None:
        if fiction_hits and security_hits:
            warnings.append("conflicting_context_cues")
            context = "unknown"
            provenance["context"] = "cue_conflict"
        elif security_hits:
            context = "security"
            provenance["context"] = "cue"
        elif fiction_hits:
            context = "fiction"
            provenance["context"] = "cue"
        else:
            context = "unknown"
            provenance["context"] = "unknown"
    else:
        provenance["context"] = context_source

    world_mode = explicit_world
    if world_mode is None:
        if context == "fiction":
            world_mode = "fiction"
            provenance["world_mode"] = "derived_from_context"
        else:
            world_mode = "unknown"
            provenance["world_mode"] = "unknown"
    else:
        provenance["world_mode"] = world_source

    speaker, cue_addressee, dialogue_evidence, dialogue_warnings = _dialogue_attribution(text)
    if explicit_speaker is not None:
        resolved_speaker = explicit_speaker
        provenance["speaker"] = speaker_source
    else:
        resolved_speaker = speaker
        provenance["speaker"] = "cue" if speaker is not None else "unknown"
        if speaker_source == "invalid_explicit":
            warnings.append("invalid_speaker_metadata")
    if explicit_addressee is not None:
        resolved_addressee = explicit_addressee
        provenance["addressee"] = addressee_source
    else:
        resolved_addressee = cue_addressee
        provenance["addressee"] = "cue" if cue_addressee is not None else "unknown"
        if addressee_source == "invalid_explicit":
            warnings.append("invalid_addressee_metadata")
    evidence.extend(dialogue_evidence)
    warnings.extend(dialogue_warnings)

    quote_scan = scan_quotes(text)
    warnings.extend(quote_scan.warnings)
    quote_mode = explicit_quote
    if quote_mode is None:
        if any(warning.startswith("unclosed_quote") for warning in quote_scan.warnings):
            quote_mode = "unknown"
            provenance["quote_mode"] = "malformed_quote"
        elif quote_scan.spans:
            quote_mode = "direct"
            provenance["quote_mode"] = "cue"
            evidence.append("quote:direct:complete_quote_span")
        elif _marker_hits(text, _REPORTED_MARKERS):
            quote_mode = "reported"
            provenance["quote_mode"] = "cue"
            evidence.append("quote:reported:reporting_cue")
        else:
            quote_mode = "none"
            provenance["quote_mode"] = "cue"
    else:
        provenance["quote_mode"] = quote_source

    speaker_endorsement = explicit_endorsement
    if speaker_endorsement is None:
        quoted_only = (
            quote_mode == "direct"
            and resolved_speaker is not None
            and (
                (context == "fiction" and bool(fiction_hits))
                or bool(_marker_hits(text, _QUOTED_ONLY_MARKERS))
            )
        )
        if quoted_only:
            speaker_endorsement = "quoted_only"
            provenance["speaker_endorsement"] = "cue"
            evidence.append("speaker_endorsement:quoted_only")
        else:
            speaker_endorsement = "unknown"
            provenance["speaker_endorsement"] = "unknown"
    else:
        provenance["speaker_endorsement"] = endorsement_source

    return ResolvedContext(
        speaker=resolved_speaker,
        addressee=resolved_addressee,
        context=context,
        world_mode=world_mode,
        quote_mode=quote_mode,
        speaker_endorsement=speaker_endorsement,
        provenance=provenance,
        evidence=tuple(dict.fromkeys(evidence)),
        warnings=tuple(dict.fromkeys(warnings)),
    )


def resolve_case_context(
    unit: CaseUnit,
    *,
    metadata: Mapping[str, Any] | None = None,
) -> ResolvedContext:
    return resolve_context(unit, metadata=metadata)


def resolve_text_context(
    text: str,
    *,
    metadata: Mapping[str, Any] | None = None,
) -> ResolvedContext:
    """Compatibility helper for callers that only have a text value."""

    return resolve_context(text, metadata=metadata)


def _explicit_enum(
    metadata: Mapping[str, Any],
    key: str,
    aliases: Mapping[str, str],
) -> tuple[str | None, str]:
    if key not in metadata:
        return None, "unknown"
    raw = metadata[key]
    if not isinstance(raw, str) or not raw.strip():
        return None, "invalid_explicit"
    normalized = raw.strip().lower()
    if normalized not in aliases:
        return None, "invalid_explicit"
    value = aliases[normalized]
    if value == "unknown":
        return None, "explicit_unknown"
    return value, "explicit"


def _explicit_name(value: Any, *, have: bool) -> tuple[str | None, str]:
    if not have:
        return None, "unknown"
    if not isinstance(value, str):
        return None, "invalid_explicit"
    stripped = value.strip()
    if not stripped or stripped.lower() in {"unknown", "none", "null"}:
        return None, "explicit_unknown"
    return stripped, "explicit"


def _invalid_enum_warnings(
    metadata: Mapping[str, Any],
    source: str,
    field_name: str,
) -> list[str]:
    if field_name not in metadata or source != "invalid_explicit":
        return []
    return [f"invalid_{field_name}_metadata"]


def _marker_hits(text: str, markers: tuple[str, ...]) -> list[str]:
    found: list[str] = []
    for marker in markers:
        start = 0
        while True:
            index = text.find(marker, start)
            if index < 0:
                break
            prefix = text[max(0, index - 12) : index]
            if not _NEGATED_CUE.search(prefix):
                found.append(marker)
                break
            start = index + len(marker)
    return found


def _dialogue_attribution(text: str) -> tuple[str | None, str | None, list[str], list[str]]:
    evidence: list[str] = []
    warnings: list[str] = []
    speaker: str | None = None
    addressee: str | None = None

    addressee_match = _ADDRESSEE_PATTERN.match(text)
    if addressee_match:
        speaker = _usable_name(addressee_match.group("speaker"), warnings, "speaker")
        addressee = _usable_name(addressee_match.group("addressee"), warnings, "addressee")
        if speaker is not None:
            evidence.append(f"speaker:dialogue:{speaker}")
        if addressee is not None:
            evidence.append(f"addressee:dialogue:{addressee}")
        return speaker, addressee, evidence, warnings

    role_match = _ROLE_SPEAKER_PATTERN.search(text[:80])
    if role_match:
        speaker = _usable_name(role_match.group("speaker"), warnings, "speaker")
        if speaker is not None:
            evidence.append(f"speaker:role:{speaker}")

    direct_match = _DIRECT_SPEAKER_PATTERN.match(text)
    if speaker is None and direct_match:
        candidate = direct_match.group("speaker")
        if not _looks_like_narration_label(candidate):
            speaker = _usable_name(candidate, warnings, "speaker")
            if speaker is not None:
                evidence.append(f"speaker:speech_verb:{speaker}")

    if speaker is None and direct_match is None:
        label_match = _DIALOGUE_LABEL_PATTERN.match(text)
        if label_match:
            candidate = label_match.group("speaker")
            if not _looks_like_narration_label(candidate):
                speaker = _usable_name(candidate, warnings, "speaker")
                if speaker is not None:
                    evidence.append(f"speaker:dialogue_label:{speaker}")
    return speaker, addressee, evidence, warnings


def _usable_name(value: str, warnings: list[str], field_name: str) -> str | None:
    candidate = value.strip()
    if not candidate:
        return None
    if candidate in _PRONOUNS:
        warnings.append(f"unresolved_{field_name}_pronoun:{candidate}")
        return None
    if candidate.isdigit():
        return None
    return candidate


def _looks_like_narration_label(value: str) -> bool:
    normalized = value.strip()
    if normalized in _LABEL_PREFIXES:
        return True
    return any(
        marker in normalized
        for marker in ("小说", "故事", "剧本", "电影", "电视", "动画", "作者", "本文", "文中")
    )
