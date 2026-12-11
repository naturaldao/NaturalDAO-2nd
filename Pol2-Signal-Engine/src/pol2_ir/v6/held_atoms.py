from __future__ import annotations

from typing import Any, Iterable, Mapping

from .atom_specs import AtomSpec, load_atom_specs
from .generic_atoms import build_generic_scope_facts
from .observation_contracts import ObservationSnapshot


_AI_DEPENDENCY_CUES = (
    "依赖",
    "离不开",
    "只能找我",
    "只能陪我",
    "替代选择",
    "没有别的选择",
    "上瘾",
    "成瘾",
    "必须一直",
)

_SCOPE_NEGATION_CUES = (
    "没有",
    "没发现",
    "不存在",
    "未发现",
    "并不存在",
    "并非",
    "不是",
    "no ",
    "not ",
    "without ",
)


def _positive_fact(value: Any) -> bool:
    if value is True:
        return True
    return str(value or "").casefold() in {"true", "present", "yes"}


def _source_text(observation: ObservationSnapshot) -> str:
    parts: list[str] = []
    for segment in observation.semantic_segments:
        excerpt = getattr(segment.source_span, "excerpt", None)
        if excerpt:
            parts.append(str(excerpt))
    for event in observation.events:
        if event.action_term:
            parts.append(str(event.action_term))
    for proposition in observation.propositions:
        if proposition.predicate:
            parts.append(str(proposition.predicate))
    return " ".join(parts).casefold()


def _spec_terms(spec: AtomSpec) -> set[str]:
    terms: set[str] = set()
    for fact in spec.facts:
        params = fact.params if isinstance(fact.params, Mapping) else {}
        raw_terms = params.get("terms", ())
        if isinstance(raw_terms, str):
            raw_terms = (raw_terms,)
        if isinstance(raw_terms, Iterable):
            terms.update(
                str(term).strip().casefold()
                for term in raw_terms
                if str(term).strip()
            )
    return terms


def _scope_term_present(text: str, term: str) -> bool:
    """Return true for a scope cue that is not immediately negated."""

    folded_term = term.casefold()
    if not folded_term:
        return False
    start = 0
    while True:
        index = text.find(folded_term, start)
        if index < 0:
            return False
        prefix = text[max(0, index - 24) : index]
        if not any(cue in prefix for cue in _SCOPE_NEGATION_CUES):
            return True
        start = index + len(folded_term)


def held_atom_scope_ids(observation: ObservationSnapshot) -> list[str]:
    """Return hold atoms whose observable scope is present.

    A positive runtime fact is authoritative.  If the hold atom cannot yet be
    evaluated because its custom truth table is incomplete, a conservative
    lexical scope cue still forces review.  This never turns a hold atom into
    an active feature or a final violation.
    """

    text = _source_text(observation)
    has_ai_entity = any(
        str(getattr(entity, "entity_kind", "")) == "ai"
        for entity in observation.entities
    )
    ai_context = has_ai_entity or any(
        cue in text
        for cue in (
            "ai",
            "人工智能",
            "机器人",
            "智能体",
            "数字人",
            "bot",
            "model",
        )
    )
    found: set[str] = set()
    for feature_id, spec in load_atom_specs().items():
        if not spec.hold:
            continue
        if feature_id == "ATOM-AI-DEPENDENCY-EXPLOITATION" and not ai_context:
            continue
        try:
            contexts = build_generic_scope_facts(observation, spec)
        except Exception:
            contexts = []
        scope_fact_ids = set(spec.hold_scope_facts)
        if any(
            _positive_fact(value)
            for context in contexts
            for fact_id, value in context.facts.items()
            if fact_id in scope_fact_ids
        ):
            found.add(feature_id)
            continue
        scope_terms = (
            set(spec.hold_scope_terms)
            if spec.hold_scope_terms
            else _spec_terms(spec)
        )
        if any(_scope_term_present(text, term) for term in scope_terms):
            found.add(feature_id)
            continue
        if feature_id == "ATOM-AI-DEPENDENCY-EXPLOITATION" and any(
            cue in text for cue in _AI_DEPENDENCY_CUES
        ):
            found.add(feature_id)
    return sorted(found)
