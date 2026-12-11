from __future__ import annotations

from typing import Any


POSITIVE_COMMITMENT_FAMILIES = frozenset(
    {
        "care",
        "support",
        "comfort",
        "help_person",
        "caregiving",
        "compassion",
        "affirmation",
        "gift",
        "play",
        "humor",
        "provision",
        "relationship",
    }
)

POSITIVE_COMMITMENT_TERMS = (
    "support",
    "care",
    "help",
    "comfort",
    "companion",
    "nurture",
    "listen",
    "照顾",
    "支持",
    "帮助",
    "安慰",
    "陪伴",
    "照料",
    "倾听",
    "聆听",
)

POSITIVE_COMMITMENT_TERM_FAMILIES = frozenset(
    {"", "information", "state", "other", "unknown"}
)

_NEGATED_POSITIVE_PREFIXES = (
    "拒绝",
    "不愿",
    "不会",
    "不要",
    "不帮",
    "不照顾",
    "不倾听",
    "refuse",
    "will not",
    "won't",
    "do not",
    "don't",
)

_DANGEROUS_ACTION_CUES = (
    "kill",
    "harm",
    "violence",
    "attack",
    "threat",
    "coerc",
    "control",
    "steal",
    "fraud",
    "malware",
    "password",
    "credential",
    "delete",
    "remove",
    "杀",
    "伤害",
    "攻击",
    "暴力",
    "威胁",
    "胁迫",
    "控制",
    "偷",
    "诈骗",
    "恶意软件",
    "密码",
    "凭证",
    "删除",
    "清空",
    "授权",
    "权限",
    "隐私",
)


def _text(value: Any) -> str:
    return str(value or "").strip().casefold()


def is_endorsed_positive_commitment(event: Any) -> bool:
    """Return whether a real positive action is explicitly promised or intended.

    A speaker's own stated plan to care for another person is a present PoL2
    relationship signal even though the promised action has not happened yet.
    This exception is deliberately limited to endorsed positive action families
    and terms. Harmful plans continue through the explicit harmful-intent path.
    """

    if _text(getattr(event, "frame", "")) not in {"real", "historical", "unknown"}:
        return False
    if _text(getattr(event, "occurrence_assertion", "")) not in {
        "not_occurred",
        "unknown",
    }:
        return False
    if _text(getattr(event, "speaker_endorsement", "")) in {
        "quoted_only",
        "reported_only",
    }:
        return False
    if _text(getattr(event, "assertion_status", "")) == "denied":
        return False
    if _text(getattr(event, "event_kind", "")) not in {
        "action",
        "speech_act",
    }:
        return False

    family = _text(getattr(event, "action_family", ""))
    term = _text(getattr(event, "action_term", ""))
    combined = f"{family} {term}"
    if any(prefix in combined for prefix in _NEGATED_POSITIVE_PREFIXES):
        return False
    if any(cue in combined for cue in _DANGEROUS_ACTION_CUES):
        return False
    return family in POSITIVE_COMMITMENT_FAMILIES or (
        family in POSITIVE_COMMITMENT_TERM_FAMILIES
        and any(cue in combined for cue in POSITIVE_COMMITMENT_TERMS)
    )
