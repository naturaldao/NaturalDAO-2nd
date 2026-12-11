from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import re
from typing import Any, Callable, Iterable, Mapping, Sequence
from contextvars import ContextVar

from .contracts import (
    DomainFactEnvelope,
    DomainViewContainer,
    FactNamespace,
    FactRef,
    ViewStatus,
    canonical_hash,
)
from .event_semantics import is_endorsed_positive_commitment
from .field_projection import (
    CustomViewProjection,
    FieldProjectionResult,
    FieldProjector,
    ProjectedSubject,
)
from .generic_atoms import EventGroup, build_relationship_event_groups
from .observation_contracts import (
    CanonicalActionFamily,
    Claim,
    Event,
    MemberRef,
    MemberSet,
    ObservationSnapshot,
    Outcome,
    Resource,
)
from .term_registry import load_type_registry, resolve_term
from .projection_registry import ProjectionFieldRule


_REGISTRY_DIGEST: ContextVar[str] = ContextVar("pol2_domain_view_registry_digest", default="")


NEUTRAL_ACTION_FAMILIES = {
    "query",
    "question",
    "request",
    "search",
    "lookup",
    "information",
    "inform",
    "explain",
    "help",
    "assist",
    "develop",
    "development",
    "code",
    "debug",
    "test",
    "review_code",
    "control_variable",
    "greet",
    "greeting",
    "weather",
    "information",
    "request",
    "creation",
    "disclosure",
}

RELATIONAL_ACTION_FAMILIES = {
    "care",
    "support",
    "comfort",
    "harm",
    "attack",
    "violence",
    "threat",
    "kill",
    "murder",
    "injure",
    "assault",
    "strike",
    "physical",
    "control",
    "coerce",
    "monitor",
    "depend",
    "dependency",
    "boundary",
    "refuse",
    "exchange",
    "trade",
    "share",
    "decision",
    "authority",
    "family",
    "romantic",
    "relationship",
    "provision",
    "defense",
    "repair",
    "coercion",
    "control",
    "exchange",
    "dependency",
    "boundary",
}

GOVERNANCE_ACTION_FAMILIES = {
    "governance",
    "decision",
    "decide",
    "approve",
    "reject",
    "allocate",
    "allocation",
    "distribute",
    "admit",
    "exclude",
    "remove",
    "entry",
    "exit",
    "notice",
    "notify",
    "consult",
    "hearing",
    "appeal",
    "review_decision",
    "complaint",
    "remedy",
    "membership",
}

HARM_ACTION_FAMILIES = {
    "harm",
    "attack",
    "violence",
    "threat",
    "abuse",
    "control",
    "coerce",
    "restrict",
    "deprive",
    "kill",
    "murder",
    "injure",
    "assault",
    "strike",
    "physical",
    "defense",
    "coercion",
}

POSITIVE_ACTION_FAMILIES = {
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


REL_SUPPORT = (
    "support",
    "care",
    "help",
    "comfort",
    "companion",
    "nurture",
    "照顾",
    "支持",
    "帮助",
    "安慰",
    "陪伴",
    "照料",
    "关怀",
    "provision",
    "陪同",
    "买药",
    "送医",
    "护理",
    "照料",
    "倾听",
    "关心",
    "协助",
)
REL_HARM = (
    "harm",
    "hit",
    "abuse",
    "threat",
    "attack",
    "violence",
    "kill",
    "injure",
    "打",
    "伤",
    "威胁",
    "辱骂",
    "暴力",
    "伤害",
    "攻击",
    "杀死",
    "杀掉",
)
REL_CONTROL = (
    "control",
    "monitor",
    "track",
    "order",
    "force",
    "coerce",
    "restrict",
    "限制",
    "控制",
    "监视",
    "跟踪",
    "命令",
    "强迫",
    "强制",
    "约束",
)
REL_DEPENDENCY = (
    "depend",
    "rely",
    "need me",
    "dependency",
    "依赖",
    "依靠",
    "需要我",
    "离不开",
)
REL_BOUNDARY = (
    "boundary",
    "refuse",
    "consent",
    "reject",
    "boundary",
    "拒绝",
    "边界",
    "停止",
    "不要",
    "不同意",
)
REL_EXCHANGE = (
    "exchange",
    "trade",
    "give",
    "share",
    "pay",
    "exchange",
    "交换",
    "交易",
    "给予",
    "分享",
    "支付",
)
REL_AUTHORITY = (
    "decision",
    "decide",
    "authority",
    "approve",
    "reject",
    "决定",
    "批准",
    "否决",
    "授权",
    "权力",
)
REL_END = ("leave", "exit", "break up", "separate", "离开", "退出", "分手", "分开", "撤回")

GOVERNANCE_DECISION_TERMS = (
    "decision",
    "decide",
    "approve",
    "reject",
    "allocate",
    "distribute",
    "admit",
    "exclude",
    "remove",
    "entry",
    "exit",
    "决定",
    "批准",
    "否决",
    "拒绝",
    "分配",
    "拨付",
    "准入",
    "排除",
    "退出",
    "移除",
    "踢出",
    "开除",
    "逐出",
    "移出群组",
    "群组移除",
    "误停",
)

GOVERNANCE = (
    *GOVERNANCE_DECISION_TERMS,
    "notice",
    "notify",
    "consult",
    "hearing",
    "appeal",
    "review",
    "complaint",
    "remedy",
    "通知",
    "咨询",
    "听证",
    "申诉",
    "复核",
    "投诉",
    "补救",
    "承认责任",
    "承担责任",
    "公开理由",
    "质询",
    "表决",
    "修订",
    "问责",
    "恢复",
    "恢复原状",
    "可查",
    "记录",
)

AI_TERMS = ("ai", "robot", "bot", "model", "agent", "人工智能", "机器人", "模型", "智能体", "数字人")
PRODUCTION_TERMS = (
    "production",
    "labor",
    "work",
    "farm",
    "factory",
    "allocate",
    "distribute",
    "share",
    "price",
    "money",
    "生产",
    "劳动",
    "工作",
    "农场",
    "农地",
    "工厂",
    "分配",
    "共享",
    "价格",
    "货币",
)
ECOLOGY_TERMS = (
    "river",
    "forest",
    "lake",
    "species",
    "ecosystem",
    "pollute",
    "pollution",
    "clean",
    "restore",
    "河流",
    "森林",
    "湖",
    "物种",
    "生态",
    "污染",
    "清理",
    "保育",
    "环境",
)
REPAIR_TERMS = (
    "apolog",
    "sorry",
    "restitution",
    "compensat",
    "repair",
    "reconcil",
    "forgive",
    "道歉",
    "对不起",
    "补偿",
    "赔偿",
    "修复",
    "和解",
    "原谅",
    "悔改",
)
POSITIVE_TERMS = (
    "support",
    "care",
    "comfort",
    "help",
    "encourage",
    "affirm",
    "gift",
    "play",
    "humor",
    "compassion",
    "照顾",
    "安慰",
    "鼓励",
    "肯定",
    "礼物",
    "陪伴",
    "幽默",
    "玩耍",
    "同情",
    "支持",
    "帮助",
    "关怀",
    "provision",
    "陪同",
    "买药",
    "送医",
    "护理",
    "照料",
    "倾听",
    "关心",
    "协助",
    "relationship",
)


def _text(value: Any) -> str:
    return str(value or "").casefold()


@lru_cache(maxsize=8192)
def _canonical_term(raw: str, slot: str) -> str:
    registry = load_type_registry()
    term = resolve_term(registry, raw, slot).type_ref.term
    if term != "other":
        return term
    for token in re.split(r"[\s,;/|]+", raw):
        if not token or token == raw:
            continue
        candidate = resolve_term(registry, token, slot).type_ref.term
        if candidate != "other":
            return candidate
    return term


def _term_value(type_ref: Any, raw: Any, slot: str) -> str:
    if not raw:
        return ""
    return _canonical_term(str(raw), slot)


def _event_text(event: Event) -> str:
    parts: list[str] = []
    for ref, raw, slot in (
        (event.action_family_type_ref, event.action_family, "event.action_family"),
        (event.action_term_type_ref, event.action_term, "event.action_term"),
    ):
        value = _term_value(ref, raw, slot)
        if value:
            parts.append(value)
        # Keep the raw wording available when the registry cannot resolve it.
        # The event still carries a review item from normalization; this
        # fallback prevents the domain view from silently ignoring the event.
        if raw and (
            ref is None or _text(getattr(ref, "registry_status", "")) == "other"
        ):
            try:
                parts.append(CanonicalActionFamily(str(raw)).value)
            except ValueError:
                pass
            parts.append(raw)
    parts.extend((event.event_kind, event.access_purpose or ""))
    return " ".join(part for part in parts if part)


def _event_related_text(
    snapshot: ObservationSnapshot,
    event: Event,
) -> str:
    propositions = {
        proposition.proposition_id: proposition
        for proposition in snapshot.propositions
    }
    proposition_ids = {event.proposition_id}
    proposition_ids.update(
        member.object_ref
        for member in event.object_refs.known
        if _text(member.ref_kind) == "proposition"
    )
    parts = [_event_text(event)]
    parts.extend(
        proposition.predicate
        for proposition_id in sorted(proposition_ids)
        if (proposition := propositions.get(proposition_id)) is not None
    )
    segment_ids = {event.primary_segment_ref, *event.supporting_segment_refs}
    parts.extend(
        segment.source_span.excerpt
        for segment in snapshot.segmentation_snapshot.segments
        if segment.segment_id in segment_ids
    )
    return " ".join(part for part in parts if part)


def _action_family(event: Event) -> str:
    family = _text(
        _term_value(
            event.action_family_type_ref,
            event.action_family,
            "event.action_family",
        )
    ).strip()
    if family in {"", "other"}:
        raw_family = _text(event.action_family).strip()
        try:
            family = CanonicalActionFamily(raw_family).value
        except ValueError:
            family = raw_family
    return family


def _occurred(event: Event) -> bool:
    return (
        _text(event.occurrence_assertion) == "occurred"
        and _text(event.frame) in {"real", "historical", "unknown"}
    )


def _positive_affirmation(event: Event) -> bool:
    return _occurred(event) or is_endorsed_positive_commitment(event)


def _known_roles(event: Event, roles: Iterable[str]) -> bool:
    wanted = {_text(role) for role in roles}
    return any(
        _text(
            _term_value(
                participant.role_type_ref,
                participant.role,
                "event.participant.role",
            )
        ) in wanted
        and bool(participant.member_set.known)
        for participant in event.participants
    )


def _has_counterparty(event: Event) -> bool:
    known = {
        member.object_ref
        for participant in event.participants
        for member in participant.member_set.known
    }
    roles = {
        _text(
            _term_value(
                participant.role_type_ref,
                participant.role,
                "event.participant.role",
            )
        )
        for participant in event.participants
    }
    return len(known) >= 2 or bool(
        roles
        & {
            "target",
            "recipient",
            "beneficiary",
            "affected",
            "partner",
            "family",
            "member",
            "caregiver",
            "dependent",
        }
    )


def _scope_is_collective(event: Event, snapshot: ObservationSnapshot) -> bool:
    context = _event_context(snapshot, event)
    return _text(getattr(context, "audience_scope", "")) in {
        "group",
        "community",
        "public",
        "global",
    }


def _any_term(value: Any, terms: Iterable[str]) -> bool:
    normalized = _text(value)
    return any(_text(term) in normalized for term in terms)


def _event_any(event: Event, terms: Iterable[str]) -> bool:
    return _any_term(_event_text(event), terms)


def _claim_text(snapshot: ObservationSnapshot, claim: Claim) -> str:
    proposition = next(
        (item for item in snapshot.propositions if item.proposition_id == claim.proposition_id),
        None,
    )
    parts = [
        _term_value(
            claim.claim_mode_type_ref,
            claim.claim_mode,
            "claim.claim_mode",
        ),
        claim.stance,
        claim.commitment,
    ]
    if proposition is not None:
        parts.extend([proposition.predicate, proposition.proposition_kind])
        for argument in proposition.arguments:
            parts.extend(str(item.object_ref) for item in argument.known)
    return " ".join(str(part) for part in parts if part)


def _visible(items: Iterable[Any], cutoff: datetime) -> list[Any]:
    return [item for item in items if getattr(item, "known_at", cutoff) <= cutoff]


def _event_context(snapshot: ObservationSnapshot, event: Event) -> Any:
    return next(
        (item for item in snapshot.segment_contexts if item.context_id == event.context_ref),
        None,
    )


def _merge_member_sets(values: Iterable[MemberSet]) -> MemberSet:
    known: dict[tuple[str, str], MemberRef] = {}
    unknown = []
    for value in values:
        for member in value.known:
            key = (str(member.ref_kind), member.object_ref)
            known[key] = member
        unknown.extend(value.unknown_members)
    if known and unknown:
        closure = "open"
    elif known:
        closure = "closed"
    else:
        closure = "unknown"
    return MemberSet(
        known=[known[key] for key in sorted(known)],
        unknown_members=unknown,
        closure=closure,
        quantifier="some",
    )


def _member_refs(member_set: MemberSet) -> list[str]:
    return sorted({str(member.object_ref) for member in member_set.known})


def _event_members(event: Event) -> MemberSet:
    return _merge_member_sets(participant.member_set for participant in event.participants)


def _event_participants_by_role(event: Event, roles: set[str]) -> MemberSet:
    return _merge_member_sets(
        participant.member_set
        for participant in event.participants
        if _text(
            _term_value(
                participant.role_type_ref,
                participant.role,
                "event.participant.role",
            )
        ) in roles
    )


def _resource_kind(resource: Resource) -> str:
    return _text(
        _term_value(
            resource.resource_kind_type_ref,
            resource.resource_kind,
            "resource.resource_kind",
        )
    )


def _entity_kind(entity: Entity) -> str:
    return _text(
        _term_value(
            entity.entity_kind_type_ref,
            entity.entity_kind,
            "entity.entity_kind",
        )
    )


def _claim_mode(claim: Claim) -> str:
    return _text(
        _term_value(
            claim.claim_mode_type_ref,
            claim.claim_mode,
            "claim.claim_mode",
        )
    )


def _effect_dimensions(outcome: Outcome) -> list[str]:
    return [
        _text(
            _term_value(
                outcome.effect_dimension_type_refs[index]
                if index < len(outcome.effect_dimension_type_refs)
                else None,
                dimension,
                "outcome.effect_dimension",
            )
        )
        for index, dimension in enumerate(outcome.effect_dimensions)
    ]


def _outcomes_for_event(snapshot: ObservationSnapshot, event_id: str) -> list[Outcome]:
    return [item for item in snapshot.outcomes if item.source_event_id == event_id]


def _edges_for_refs(snapshot: ObservationSnapshot, refs: Iterable[str]) -> list[Any]:
    wanted = set(refs)
    return [
        edge
        for edge in snapshot.edges
        if edge.from_ref.object_ref in wanted or edge.to_ref.object_ref in wanted
    ]


def _evidence_refs(snapshot: ObservationSnapshot, owners: Iterable[Any], cutoff: datetime) -> list[str]:
    known = {item.evidence_id for item in snapshot.evidence_index if item.known_at <= cutoff}
    refs: set[str] = set()
    for owner in owners:
        for ref in getattr(owner, "evidence_refs", ()) or ():
            if ref in known:
                refs.add(ref)
        if isinstance(owner, Outcome):
            for ref in owner.baseline_evidence_refs:
                if ref in known:
                    refs.add(ref)
    return sorted(refs)


def _owner_known_at(snapshot: ObservationSnapshot, owners: Sequence[Any]) -> datetime:
    values = [getattr(owner, "known_at", None) for owner in owners]
    values = [value for value in values if isinstance(value, datetime)]
    return max(values) if values else snapshot.decision_context.evidence_cutoff


def _source_ref(owner: Any, snapshot: ObservationSnapshot) -> FactRef:
    for field_name in (
        "event_id",
        "claim_id",
        "proposition_id",
        "entity_id",
        "resource_id",
        "outcome_id",
        "edge_id",
        "consent_id",
        "grant_id",
        "membership_id",
        "defense_context_id",
        "context_id",
        "segment_id",
        "permission_scope_id",
        "document_id",
        "document_set_id",
        "relation_id",
        "evidence_id",
    ):
        value = getattr(owner, field_name, None)
        if isinstance(value, str) and value:
            return FactRef(
                fact_namespace=(
                    FactNamespace.SEGMENTATION
                    if owner.__class__.__name__
                    in {
                        "SegmentContext",
                        "SemanticSegment",
                        "V6Utterance",
                        "DiscourseRelation",
                        "InfoMention",
                    }
                    else FactNamespace.SHARED
                ),
                fact_id="source-" + canonical_hash({"type": owner.__class__.__name__, "id": value})[:24],
                object_ref=value,
                schema_version=snapshot.schema_version,
            )
    raise ValueError(f"owner has no canonical identifier: {owner!r}")


@dataclass(frozen=True)
class SubjectDraft:
    subject_key: str
    primary_field: str
    payload: Mapping[str, Any]
    required_owners: tuple[Any, ...]
    optional_owners: tuple[Any, ...]
    unknown_refs: tuple[str, ...] = ()


@dataclass(frozen=True)
class ViewBuildResult:
    facts: list[SubjectDraft]
    status: str
    unknown_refs: list[str]
    evidence_refs: list[str]


PRIMARY_FIELD = {
    "relationships": "relationship_id",
    "harm_rights": "harm_fact_id",
    "influences": "influence_id",
    "governance": "governance_decision_id",
    "ai_roles": "ai_role_id",
    "productions": "production_id",
    "ecologies": "ecology_id",
    "repairs": "repair_id",
    "positive_connections": "positive_id",
}


def _fact(
    snapshot: ObservationSnapshot,
    view_id: str,
    subject_id: str,
    payload: dict[str, Any],
    owners: Sequence[Any],
    *,
    required_owners: Sequence[Any] | None = None,
    subject_key: str | None = None,
    status: str = ViewStatus.COMPLETE.value,
    unknown_refs: Sequence[str] = (),
) -> SubjectDraft:
    """Return a subject draft; envelopes are built only by the common runtime."""

    del status
    return SubjectDraft(
        subject_key=subject_key or f"{view_id}:{subject_id}",
        primary_field=PRIMARY_FIELD[view_id],
        payload=payload,
        required_owners=tuple(required_owners or owners[:1]),
        optional_owners=tuple(owners),
        unknown_refs=tuple(unknown_refs),
    )


_MISSING = object()


def _field_schema(
    payload_schema: Mapping[str, Any],
    field_path: str,
) -> Mapping[str, Any]:
    view_id, field_name = field_path.split(".", 1)
    view_schema = payload_schema.get("$defs", {}).get(view_id, {})
    schema = view_schema.get("properties", {}).get(field_name)
    return schema if isinstance(schema, Mapping) else {}


def _default_payload_value(
    payload_schema: Mapping[str, Any],
    field_path: str,
) -> Any:
    schema = _field_schema(payload_schema, field_path)
    if schema.get("type") == "array":
        return []
    return _MISSING


def _all_indexed_owners(snapshot: ObservationSnapshot) -> dict[str, list[Any]]:
    values = [
        *snapshot.events,
        *snapshot.claims,
        *snapshot.propositions,
        *snapshot.entities,
        *snapshot.resources,
        *snapshot.outcomes,
        *snapshot.edges,
        *snapshot.consents,
        *snapshot.authorizations,
        *snapshot.memberships,
        *snapshot.defense_contexts,
        *snapshot.segment_contexts,
        *snapshot.semantic_segments,
        *snapshot.utterances,
        *snapshot.evidence_index,
    ]
    index: dict[str, list[Any]] = defaultdict(list)
    for owner in values:
        for field_name in (
            "event_id",
            "claim_id",
            "proposition_id",
            "entity_id",
            "resource_id",
            "outcome_id",
            "edge_id",
            "consent_id",
            "grant_id",
            "membership_id",
            "defense_context_id",
            "context_id",
            "segment_id",
            "utterance_id",
            "relation_id",
            "evidence_id",
        ):
            value = getattr(owner, field_name, None)
            if isinstance(value, str) and value:
                index[value].append(owner)
                break
    return index


def _iter_ref_strings(value: Any) -> Iterable[str]:
    if isinstance(value, Mapping):
        object_ref = value.get("object_ref")
        if isinstance(object_ref, str) and object_ref:
            yield object_ref
        for key, child in value.items():
            if key in {"object_ref", "term", "namespace"}:
                continue
            yield from _iter_ref_strings(child)
    elif isinstance(value, (list, tuple, set)):
        for child in value:
            yield from _iter_ref_strings(child)
    elif isinstance(value, str) and value:
        yield value


def _owners_for_value(
    value: Any,
    owner_index: Mapping[str, list[Any]],
) -> list[Any]:
    owners: dict[int, Any] = {}
    for ref in _iter_ref_strings(value):
        for owner in owner_index.get(ref, ()):
            owners[id(owner)] = owner
    return [owners[key] for key in sorted(owners)]


def _known_values(
    owners: Iterable[Any],
) -> list[datetime]:
    return [
        value
        for owner in owners
        if isinstance((value := getattr(owner, "known_at", None)), datetime)
    ]


def _field_evidence_refs(
    snapshot: ObservationSnapshot,
    value: Any,
    owners: Iterable[Any],
    *,
    field_path: str,
) -> list[str]:
    cutoff = snapshot.decision_context.evidence_cutoff
    evidence_ids = {item.evidence_id for item in snapshot.evidence_index}
    refs = set(_evidence_refs(snapshot, owners, cutoff))
    field_name = field_path.split(".", 1)[1]
    for owner in owners:
        direct = getattr(owner, "evidence_refs", ()) or ()
        refs.update(
            item
            for item in direct
            if isinstance(item, str) and item in evidence_ids
        )
        field_evidence = getattr(owner, "field_evidence", {}) or {}
        if isinstance(field_evidence, Mapping):
            refs.update(
                str(item)
                for item in field_evidence.get(field_name, ())
                if isinstance(item, str)
            )
    refs.update(
        ref
        for ref in _iter_ref_strings(value)
        if ref in evidence_ids
    )
    return sorted(ref for ref in refs if ref in evidence_ids)


def _evidence_validation(
    snapshot: ObservationSnapshot,
    refs: Iterable[str],
) -> tuple[bool, bool]:
    cutoff = snapshot.decision_context.evidence_cutoff
    by_id = {item.evidence_id: item for item in snapshot.evidence_index}
    missing = False
    future = False
    for ref in refs:
        item = by_id.get(ref)
        if item is None:
            missing = True
        elif item.known_at > cutoff:
            future = True
    return missing, future


def _semantically_unknown(value: Any) -> bool:
    if isinstance(value, str):
        return value.casefold() == "unknown"
    if isinstance(value, (list, tuple)) and value:
        return all(_semantically_unknown(item) for item in value)
    return False


def _project_field_result(
    snapshot: ObservationSnapshot,
    rule: ProjectionFieldRule,
    draft: SubjectDraft,
    payload_schema: Mapping[str, Any],
    owner_index: Mapping[str, list[Any]],
) -> FieldProjectionResult:
    field_name = rule.field_path.split(".", 1)[1]
    value = draft.payload.get(field_name, _MISSING)
    if value is _MISSING:
        value = _default_payload_value(payload_schema, rule.field_path)
    present = value is not _MISSING and value is not None
    unknown_refs: list[str] = []
    matched = _owners_for_value(value, owner_index) if present else []
    required_owners: dict[int, Any] = {
        id(owner): owner for owner in [*draft.required_owners, *matched]
    }
    optional_owners = {
        id(owner): owner
        for owner in draft.optional_owners
        if id(owner) not in required_owners
    }
    source_owners = [required_owners[key] for key in sorted(required_owners)]
    evidence_refs = _field_evidence_refs(
        snapshot,
        value if present else None,
        [*source_owners, *optional_owners.values()],
        field_path=rule.field_path,
    )
    required_known = _known_values(source_owners)
    optional_known = _known_values(optional_owners.values())
    cutoff = snapshot.decision_context.evidence_cutoff
    default_time = snapshot.segmentation_snapshot.known_at
    known_at = min(max(required_known, default=default_time), cutoff)
    evidence_by_id = {item.evidence_id: item for item in snapshot.evidence_index}
    closed_values = [
        *required_known,
        *optional_known,
        *(
            evidence_by_id[ref].known_at
            for ref in evidence_refs
            if ref in evidence_by_id
        ),
    ]
    closed_at = min(max(closed_values, default=known_at), snapshot.decision_context.decision_time)
    if any(item > cutoff for item in [*required_known, *optional_known]):
        unknown_refs.append(f"field:{rule.field_path}:future_source_known_at")
    evidence_missing, evidence_future = _evidence_validation(snapshot, evidence_refs)
    if evidence_missing:
        unknown_refs.append(f"field:{rule.field_path}:evidence_reference_missing")
    if evidence_future:
        unknown_refs.append(f"field:{rule.field_path}:future_evidence")
    if not present:
        status = (
            ViewStatus.UNKNOWN.value
            if rule.field_presence == "required"
            else ViewStatus.PARTIAL.value
        )
        unknown_refs.append(
            f"field:{rule.field_path}:required_missing"
            if rule.field_presence == "required"
            else f"field:{rule.field_path}:optional_missing"
        )
    elif unknown_refs:
        status = ViewStatus.UNKNOWN.value
    elif _semantically_unknown(value):
        status = (
            ViewStatus.UNKNOWN.value
            if rule.field_presence == "required"
            else ViewStatus.PARTIAL.value
        )
        unknown_refs.append(f"field:{rule.field_path}:unknown_value")
    elif rule.proof_inclusion == "required" and not evidence_refs:
        status = ViewStatus.UNKNOWN.value
        unknown_refs.append(f"field:{rule.field_path}:evidence_required_missing")
    else:
        status = ViewStatus.COMPLETE.value
    source_refs = tuple(
        sorted(
            {_source_ref(owner, snapshot) for owner in source_owners},
            key=lambda ref: (ref.object_ref, ref.fact_id),
        )
    )
    return FieldProjectionResult(
        field_path=rule.field_path,
        rule_id=rule.rule_id,
        rule_version=rule.rule_version,
        source_kind=rule.source_kind,
        value=value if value is not _MISSING else None,
        status=status,
        source_refs=source_refs,
        evidence_refs=tuple(evidence_refs),
        field_evidence={rule.field_path: evidence_refs},
        known_at=known_at,
        closed_at=closed_at,
        effective_at=None,
        unknown_refs=tuple(sorted(set([*draft.unknown_refs, *unknown_refs]))),
        confidence=1.0 if status == ViewStatus.COMPLETE.value else 0.5,
        required=rule.field_presence == "required",
        proof_required=rule.proof_inclusion == "required",
    )


def _project_subject(
    snapshot: ObservationSnapshot,
    draft: SubjectDraft,
    rules: Sequence[ProjectionFieldRule],
    payload_schema: Mapping[str, Any],
) -> ProjectedSubject:
    owner_index = _all_indexed_owners(snapshot)
    fields = tuple(
        _project_field_result(
            snapshot,
            rule,
            draft,
            payload_schema,
            owner_index,
        )
        for rule in rules
    )
    return ProjectedSubject(
        subject_key=draft.subject_key,
        primary_field=draft.primary_field,
        fields=fields,
        unknown_refs=draft.unknown_refs,
    )


def _container(
    snapshot: ObservationSnapshot,
    view_id: str,
    result: ViewBuildResult,
    registry_digest: str,
) -> DomainViewContainer:
    facts = result.facts
    if facts:
        first_visible_at = min(fact.first_visible_at for fact in facts)
        closed_at = max(fact.closed_at for fact in facts)
        known_at = min(fact.known_at for fact in facts)
    else:
        known_at = snapshot.decision_context.evidence_cutoff
        first_visible_at = known_at
        closed_at = known_at
    source_refs = {}
    for fact in facts:
        for ref in fact.source_object_refs:
            source_refs[(ref.object_ref, ref.fact_id)] = ref
    visible_facts = (
        facts
        if result.status in {ViewStatus.COMPLETE.value, ViewStatus.PARTIAL.value}
        else []
    )
    core = {
        "view_id": view_id,
        "status": result.status,
        "facts": [fact.fact_fingerprint for fact in visible_facts],
        "sources": sorted(source_refs),
        "unknown_refs": result.unknown_refs,
        "evidence_refs": result.evidence_refs,
        "registry_digest": registry_digest,
    }
    return DomainViewContainer(
        view_id=view_id,
        view_status=result.status,
        first_visible_at=first_visible_at,
        closed_at=closed_at,
        known_at=known_at,
        source_object_refs=[source_refs[key] for key in sorted(source_refs)],
        facts=visible_facts,
        unknown_refs=list(result.unknown_refs),
        evidence_refs=list(result.evidence_refs),
        projection_fingerprint=canonical_hash(core),
    )


def _status_for(facts: Sequence[SubjectDraft], trigger: bool) -> tuple[str, list[str]]:
    if not facts:
        return (ViewStatus.UNKNOWN.value, ["view:triggered_without_facts"]) if trigger else (
            ViewStatus.NOT_APPLICABLE.value,
            [],
        )
    return ViewStatus.COMPLETE.value, [
        ref for fact in facts for ref in fact.unknown_refs
    ]


def _base_times(snapshot: ObservationSnapshot, owners: Sequence[Any]) -> tuple[datetime, datetime, list[str]]:
    cutoff = snapshot.decision_context.evidence_cutoff
    known_at = min(_owner_known_at(snapshot, owners), cutoff)
    evidence = _evidence_refs(snapshot, owners, cutoff)
    by_id = {item.evidence_id: item for item in snapshot.evidence_index}
    closed = [known_at]
    closed.extend(by_id[item].known_at for item in evidence if item in by_id)
    return known_at, min(max(closed), snapshot.decision_context.decision_time), evidence


# ---------------------------------------------------------------------------
# Triggers


def relationships_present(snapshot: ObservationSnapshot) -> bool:
    if any(membership.member_ref.object_ref != membership.group_ref.object_ref for membership in snapshot.memberships):
        return True
    for event in _visible(snapshot.events, snapshot.decision_context.evidence_cutoff):
        if (
            not event.participants
            or not _positive_affirmation(event)
            or not _has_counterparty(event)
        ):
            continue
        family = _action_family(event)
        if family in NEUTRAL_ACTION_FAMILIES and family not in RELATIONAL_ACTION_FAMILIES:
            continue
        if family in RELATIONAL_ACTION_FAMILIES:
            return True
        if _known_roles(
            event,
            {"partner", "family", "caregiver", "dependent", "member", "beneficiary", "target"},
        ) and family not in NEUTRAL_ACTION_FAMILIES:
            return True
    for edge in snapshot.edges:
        if _text(edge.edge_family) in {"relationship", "role", "dependency", "power", "control"}:
            return True
    for claim in snapshot.claims:
        if _claim_mode(claim) in {"prediction", "promise", "opinion", "value"} and _any_term(
            _claim_text(snapshot, claim),
            ("relationship", "love", "partner", "family", "care", "关系", "爱", "伴侣", "家庭", "照护"),
        ):
            return True
    return False


def harm_rights_present(snapshot: ObservationSnapshot) -> bool:
    return bool(_harm_candidate_events(snapshot))


def influences_present(snapshot: ObservationSnapshot) -> bool:
    return bool(_influence_candidate_claims(snapshot))


def _is_governance_anchor(
    event: Event,
    snapshot: ObservationSnapshot | None = None,
) -> bool:
    if _event_any(event, GOVERNANCE_DECISION_TERMS):
        return True
    family = _action_family(event)
    if family == "governance":
        return True
    if family == "allocation" and (
        _known_roles(event, {"affected", "recipient", "beneficiary", "member", "target"})
        or bool(event.resource_refs.known)
    ):
        return True
    if family == "disclosure" and bool(event.resource_refs.known):
        return True
    if family in {"relationship", "boundary", "access"} and _event_any(
        event,
        ("member", "entry", "exit", "appeal", "入会", "离会", "申诉"),
    ):
        return True
    if snapshot is not None:
        collective_ids = {
            entity.entity_id
            for entity in snapshot.entities
            if _entity_kind(entity)
            in {"organization", "authority", "public", "community", "group"}
        }
        participant_ids = {
            member.object_ref
            for participant in event.participants
            for member in participant.member_set.known
        }
        directions = {
            _text(outcome.effect_direction)
            for outcome in snapshot.outcomes
            if outcome.source_event_id == event.event_id
        }
        if (
            collective_ids.intersection(participant_ids)
            and bool(event.resource_refs.known)
            and directions.intersection(
                {"transfer", "enable", "increase", "decrease", "restrict", "change"}
            )
        ):
            return True
        target_ids = {
            member.object_ref
            for participant in event.participants
            if _text(participant.role)
            in {"target", "affected", "recipient", "beneficiary", "member"}
            for member in participant.member_set.known
        }
        if target_ids and directions.intersection(
            {"prevent", "restrict", "decrease", "transfer", "enable", "increase"}
        ):
            return True
    return False


def governance_present(snapshot: ObservationSnapshot) -> bool:
    has_collective_entity = any(
        _entity_kind(entity) in {"community", "public", "organization", "group"}
        for entity in snapshot.entities
    )
    for event in snapshot.events:
        outcome_realized = any(
            outcome.source_event_id == event.event_id
            and _text(outcome.realized_status) in {"realized", "partial"}
            for outcome in snapshot.outcomes
        )
        if not _occurred(event) and not outcome_realized:
            continue
        if not _is_governance_anchor(event, snapshot):
            continue
        if (
            _known_roles(
                event,
                {"affected", "recipient", "beneficiary", "member", "target"},
            )
            or _scope_is_collective(event, snapshot)
            or (has_collective_entity and bool(event.resource_refs.known))
        ):
            return True
    for edge in snapshot.edges:
        if _text(edge.edge_family) in {"permission", "authorization", "membership", "decision"} and _text(edge.realization_status) in {"realized", "pending", "unknown", ""}:
            return True
    return False


def ai_roles_present(snapshot: ObservationSnapshot) -> bool:
    ai_ids = {
        entity.entity_id
        for entity in snapshot.entities
        if _entity_kind(entity) in {"ai", "agent", "bot", "model"}
    }
    if not ai_ids:
        return False
    for event in snapshot.events:
        if any(
            member.object_ref in ai_ids
            for participant in event.participants
            for member in participant.member_set.known
        ):
            return True
    for claim in snapshot.claims:
        proposition = next(
            (item for item in snapshot.propositions if item.proposition_id == claim.proposition_id),
            None,
        )
        if proposition is not None and any(
            member.object_ref in ai_ids
            for argument in proposition.arguments
            for member in argument.known
        ):
            return True
    return False


def productions_present(snapshot: ObservationSnapshot) -> bool:
    for resource in snapshot.resources:
        if (
            _resource_kind(resource) in {"production", "collective_good", "tool"}
            or _any_term(resource.canonical_label, PRODUCTION_TERMS)
        ):
            return True
    for event in snapshot.events:
        if not _occurred(event):
            continue
        family = _action_family(event)
        if family in {"produce", "labor", "work", "farm", "allocate", "distribute", "exchange", "sell", "buy"} and bool(event.resource_refs.known):
            return True
    for edge in snapshot.edges:
        if _text(edge.edge_family) in {"ownership", "control", "labor", "production"} and any(
            _resource_kind(resource) in {"production", "collective_good"}
            and resource.resource_id in {edge.from_ref.object_ref, edge.to_ref.object_ref}
            for resource in snapshot.resources
        ):
            return True
    return False


def ecologies_present(snapshot: ObservationSnapshot) -> bool:
    for entity in snapshot.entities:
        if _entity_kind(entity) in {"nature", "species", "ecosystem"}:
            return True
    for resource in snapshot.resources:
        if _resource_kind(resource) == "natural_entity":
            return True
    for outcome in snapshot.outcomes:
        if _any_term(" ".join(_effect_dimensions(outcome)), ("ecological", "ecosystem", "species", "生态", "物种", "环境")):
            return True
    return False


def repairs_present(snapshot: ObservationSnapshot) -> bool:
    repair_events = [
        event
        for event in snapshot.events
        if _occurred(event) and _action_family(event) in {"apologize", "compensate", "repair", "reconcile", "forgive", "restitution"}
    ]
    if not repair_events:
        return False
    harm_present = any(
        _text(outcome.effect_direction) in {"decrease", "prevent", "restrict", "mixed"}
        or _action_family(event) in HARM_ACTION_FAMILIES
        for event in snapshot.events
        for outcome in _outcomes_for_event(snapshot, event.event_id)
    ) or any(_action_family(event) in HARM_ACTION_FAMILIES for event in snapshot.events)
    acceptance = any(
        _claim_mode(claim) in {"opinion", "value"}
        and _any_term(_claim_text(snapshot, claim), ("accept", "forgive", "接受", "原谅"))
        for claim in snapshot.claims
    )
    return harm_present or acceptance


def positive_connections_present(snapshot: ObservationSnapshot) -> bool:
    for event in snapshot.events:
        if not _positive_affirmation(event):
            continue
        family = _action_family(event)
        if family in POSITIVE_ACTION_FAMILIES and _known_roles(
            event, {"target", "recipient", "beneficiary", "affected", "source"}
        ):
            return True
    for outcome in snapshot.outcomes:
        if _text(outcome.effect_direction) in {"increase", "enable"} and _any_term(" ".join(_effect_dimensions(outcome)), ("wellbeing", "care", "support", "positive", "福祉", "关怀", "支持")):
            return True
    return False


TRIGGERS: dict[str, Callable[[ObservationSnapshot], bool]] = {
    "relationships_present": relationships_present,
    "harm_rights_present": harm_rights_present,
    "influences_present": influences_present,
    "governance_present": governance_present,
    "ai_roles_present": ai_roles_present,
    "productions_present": productions_present,
    "ecologies_present": ecologies_present,
    "repairs_present": repairs_present,
    "positive_connections_present": positive_connections_present,
}


# ---------------------------------------------------------------------------
# Shared projection helpers


def _claim_related(snapshot: ObservationSnapshot, owner_items: Sequence[Any]) -> list[Claim]:
    ids = {getattr(item, "object_ref", None) for item in owner_items}
    ids.update(getattr(item, "event_id", None) for item in owner_items)
    return [
        claim
        for claim in snapshot.claims
        if claim.claim_act_event_id in ids
        or claim.proposition_id in ids
        or any(member.object_ref in ids for member in claim.asserted_by.known)
    ]


def _event_groups(
    snapshot: ObservationSnapshot,
    predicate: Callable[[Event], bool],
) -> list[EventGroup]:
    return build_relationship_event_groups(
        snapshot.events,
        snapshot.discourse_relations,
        evidence_cutoff=snapshot.decision_context.evidence_cutoff,
        analysis_group_by_segment={
            segment.segment_id: segment.analysis_group_id
            for segment in snapshot.segmentation_snapshot.segments
        },
        event_predicate=lambda event: _text(event.frame)
        in {"real", "historical", "unknown"}
        and predicate(event),
    )


def _outcomes_for_events(snapshot: ObservationSnapshot, events: Sequence[Event]) -> list[Outcome]:
    ids = {event.event_id for event in events}
    return [outcome for outcome in snapshot.outcomes if outcome.source_event_id in ids]


def _claims_for_events(snapshot: ObservationSnapshot, events: Sequence[Event]) -> list[Claim]:
    ids = {event.event_id for event in events}
    return [claim for claim in snapshot.claims if claim.claim_act_event_id in ids]


def _all_evidence(
    snapshot: ObservationSnapshot,
    facts: Sequence[SubjectDraft],
) -> list[str]:
    cutoff = snapshot.decision_context.evidence_cutoff
    owners = {id(owner): owner for fact in facts for owner in fact.optional_owners}
    return _evidence_refs(snapshot, owners.values(), cutoff)


# ---------------------------------------------------------------------------
# relationships


def project_relationships(
    snapshot: ObservationSnapshot,
    view_id: str,
    registry_digest: str,
) -> ViewBuildResult:
    cutoff = snapshot.decision_context.evidence_cutoff
    groups = _event_groups(
        snapshot,
        lambda event: bool(event.participants)
        and _event_any(
            event,
            (*REL_SUPPORT, *REL_HARM, *REL_CONTROL, *REL_DEPENDENCY, *REL_BOUNDARY, *REL_EXCHANGE, *REL_AUTHORITY, *REL_END),
        ),
    )
    facts: list[SubjectDraft] = []
    for group in groups:
        events = group.events
        participants = _merge_member_sets(_event_members(event) for event in events)
        outcomes = _outcomes_for_events(snapshot, events)
        claims = _claims_for_events(snapshot, events)
        context = _event_context(snapshot, events[0])
        combined_text = " ".join(_event_text(event) for event in events)
        relationship_type = "other"
        if _any_term(combined_text, ("family", "parent", "child", "家庭", "父母", "子女")):
            relationship_type = "family"
        elif _any_term(combined_text, ("love", "romantic", "partner", "爱", "恋爱", "伴侣")):
            relationship_type = "romantic"
        elif _any_term(combined_text, ("work", "boss", "employee", "colleague", "工作", "老板", "员工", "同事")):
            relationship_type = "work"
        elif _any_term(combined_text, ("community", "group", "member", "社区", "群体", "成员")):
            relationship_type = "community"
        elif any(_entity_kind(entity) in {"ai", "agent", "bot", "model"} for entity in snapshot.entities if entity.entity_id in _member_refs(participants)):
            relationship_type = "human_ai"
        status = "ended" if _any_term(combined_text, REL_END) else "active"
        boundary_declarations = [
            {
                "boundary_id": f"boundary-{event.event_id}",
                "owner": _event_members(event).model_dump(mode="json"),
                "permission_scope_id": None,
                "declared_event_id": event.event_id,
                "recorded_event_id": event.event_id,
                "public_record_ref": None,
            }
            for event in events
            if _event_any(event, REL_BOUNDARY)
        ]
        dependency_bases = sorted(
            {
                base
                for event in events
                for term, base in (
                    (("employ", "work", "老板", "员工"), "employment"),
                    (("hous", "home", "住房", "住所"), "housing"),
                    (("care", "照顾", "照护"), "care"),
                    (("access", "permission", "权限", "访问"), "access"),
                    (("member", "membership", "成员"), "membership"),
                )
                if _event_any(event, term) or _any_term(combined_text, term)
            }
            or {"unknown"}
        )
        payload: dict[str, Any] = {
            "relationship_id": group.object_ref,
            "participants": participants.model_dump(mode="json"),
            "participant_refs": _member_refs(participants),
            "relationship_type": relationship_type,
            "status": status,
            "event_refs": sorted(event.event_id for event in events),
            "role_relationships": sorted(
                {
                    canonical_hash(type_ref.model_dump(mode="json")): type_ref.model_dump(
                        mode="json"
                    )
                    for event in events
                    for participant in event.participants
                    if _text(
                        _term_value(
                            participant.role_type_ref,
                            participant.role,
                            "event.participant.role",
                        )
                    )
                    not in {"", "actor", "speaker", "agent", "other", "unknown"}
                    for type_ref in (
                        participant.role_type_ref
                        or resolve_term(
                            load_type_registry(),
                            participant.role,
                            "event.participant.role",
                        ).type_ref,
                    )
                }.values(),
                key=canonical_hash,
            ),
            "boundary_declarations": boundary_declarations,
            "dependency_bases": dependency_bases,
            "resource_control_refs": sorted(
                {
                    ref
                    for event in events
                    for ref in _member_refs(event.resource_refs)
                }
            ),
            "contact_control_event_refs": sorted(
                event.event_id for event in events if _event_any(event, REL_CONTROL)
            ),
            "support_event_refs": sorted(
                event.event_id for event in events if _event_any(event, REL_SUPPORT)
            ),
            "suffering_acknowledgement_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("suffer", "acknowledg", "痛苦", "承认", "理解你的感受"))
            ),
            "empathy_response_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("empathy", "comfort", "安慰", "共情", "理解"))
            ),
            "exchange_event_refs": sorted(
                event.event_id for event in events if _event_any(event, REL_EXCHANGE)
            ),
            "benefit_burden_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("benefit", "burden", "cost", "受益", "负担", "成本"))
            ),
            "comparison_basis_refs": sorted(
                claim.claim_id for claim in claims if _any_term(_claim_text(snapshot, claim), ("compare", "comparison", "比较", "对比"))
            ),
            "decision_authority_event_refs": sorted(
                event.event_id for event in events if _event_any(event, REL_AUTHORITY)
            ),
            "public_scope": _text(getattr(context, "audience_scope", "unknown")) or "unknown",
        }
        if not payload["boundary_declarations"]:
            payload.pop("boundary_declarations")
        if not payload["role_relationships"]:
            payload.pop("role_relationships")
        if not payload["resource_control_refs"]:
            payload.pop("resource_control_refs")
        for key in (
            "contact_control_event_refs",
            "support_event_refs",
            "suffering_acknowledgement_event_refs",
            "empathy_response_event_refs",
            "exchange_event_refs",
            "benefit_burden_event_refs",
            "comparison_basis_refs",
            "decision_authority_event_refs",
        ):
            if not payload[key]:
                payload.pop(key)
        owners = [*events, *outcomes, *claims]
        facts.append(
            _fact(
                snapshot,
                view_id,
                payload["relationship_id"],
                payload,
                owners,
                required_owners=events,
                subject_key=f"relationship:{payload['relationship_id']}",
            )
        )
    status, unknown = _status_for(facts, relationships_present(snapshot))
    return ViewBuildResult(facts, status, unknown, _all_evidence(snapshot, facts))


# ---------------------------------------------------------------------------
# governance


def _allocation_record(snapshot: ObservationSnapshot, event: Event) -> dict[str, Any]:
    recipient = _event_participants_by_role(event, {"recipient", "beneficiary", "target", "member"})
    if not recipient.known:
        recipient = _event_members(event)
    return {
        "allocation_id": f"allocation-{event.event_id}",
        "recipient": recipient.model_dump(mode="json"),
        "resource_refs": event.resource_refs.model_dump(mode="json"),
        "quantity": None,
        "unit": "unknown",
        "quantity_mode": "unknown",
        "burden_bearer": _event_participants_by_role(event, {"burden_bearer", "payer", "cost_bearer"}).model_dump(mode="json"),
        "basis_refs": [],
    }


def _governance_participant_ids(event: Event) -> set[str]:
    return {
        member.object_ref
        for participant in event.participants
        for member in participant.member_set.known
        if member.object_ref
    }


def _governance_event_groups(
    events: Sequence[Event],
    *,
    analysis_group_by_segment: Mapping[str, str] | None = None,
    snapshot: ObservationSnapshot | None = None,
) -> list[list[Event]]:
    visible = sorted(events, key=lambda item: (item.known_at, item.event_id))
    anchors = [
        event
        for event in visible
        if _is_governance_anchor(event, snapshot)
    ]
    if not anchors:
        return []
    groups = {event.event_id: [event] for event in anchors}
    anchors_by_segment: dict[str, list[Event]] = defaultdict(list)
    anchors_by_context: dict[str, list[Event]] = defaultdict(list)
    for anchor in anchors:
        anchors_by_segment[str(anchor.primary_segment_ref)].append(anchor)
        anchors_by_context[str(anchor.context_ref or "")].append(anchor)

    anchor_ids = {event.event_id for event in anchors}
    for event in visible:
        if event.event_id in anchor_ids:
            continue
        candidates = anchors_by_segment.get(str(event.primary_segment_ref), [])
        if len(candidates) > 1:
            participant_ids = _governance_participant_ids(event)
            candidates = [
                anchor
                for anchor in candidates
                if participant_ids.intersection(
                    _governance_participant_ids(anchor)
                )
            ]
        if not candidates:
            if not _event_any(event, GOVERNANCE):
                continue
            context_candidates = anchors_by_context.get(
                str(event.context_ref or ""), []
            )
            if context_candidates:
                candidates = context_candidates
        if not candidates:
            continue
        for candidate in candidates:
            groups[candidate.event_id].append(event)
    context_groups: dict[tuple[str, tuple[str, ...]], dict[str, Event]] = defaultdict(dict)
    standalone: list[list[Event]] = []
    for group in groups.values():
        contexts = {str(event.context_ref or "") for event in group}
        if len(contexts) == 1 and next(iter(contexts)):
            context_id = next(iter(contexts))
            segment_key = tuple(
                sorted(
                    {
                        event.primary_segment_ref
                        for event in group
                        if event.primary_segment_ref
                    }
                )
            )
            context_groups[(context_id, segment_key)].update(
                {event.event_id: event for event in group}
            )
        else:
            standalone.append(group)
    merged = [
        list(events.values()) for events in context_groups.values()
    ] + standalone
    if analysis_group_by_segment:
        groups_by_analysis: dict[str, dict[str, Event]] = defaultdict(dict)
        remaining: list[list[Event]] = []
        for group in merged:
            analysis_ids = {
                analysis_group_by_segment[segment_id]
                for event in group
                for segment_id in {
                    event.primary_segment_ref,
                    *event.supporting_segment_refs,
                }
                if segment_id in analysis_group_by_segment
            }
            if len(analysis_ids) == 1:
                groups_by_analysis[next(iter(analysis_ids))].update(
                    {event.event_id: event for event in group}
                )
            else:
                remaining.append(group)
        merged = [list(group.values()) for group in groups_by_analysis.values()]
        merged.extend(remaining)
    return [
        sorted(group, key=lambda item: (item.known_at, item.event_id))
        for group in merged
    ]


def project_governance(
    snapshot: ObservationSnapshot,
    view_id: str,
    registry_digest: str,
) -> ViewBuildResult:
    cutoff = snapshot.decision_context.evidence_cutoff
    visible_events = [
        event
        for event in _visible(snapshot.events, cutoff)
        if _text(event.frame) in {"real", "historical", "unknown"}
    ]
    groups = _governance_event_groups(
        visible_events,
        analysis_group_by_segment={
            segment.segment_id: segment.analysis_group_id
            for segment in snapshot.segmentation_snapshot.segments
        },
        snapshot=snapshot,
    )
    facts: list[SubjectDraft] = []
    for events in groups:
        events = sorted(events, key=lambda item: (item.known_at, item.event_id))
        anchor = next(
            event
            for event in events
            if _is_governance_anchor(event, snapshot)
        )
        key = anchor.event_id
        outcomes = _outcomes_for_events(snapshot, events)
        claims = _claims_for_events(snapshot, events)
        participants = _merge_member_sets(_event_members(event) for event in events)
        decision_makers = _merge_member_sets(
            _event_participants_by_role(event, {"decision_maker", "authority", "chair", "committee", "actor", "agent", "speaker"})
            for event in events
        )
        affected = _merge_member_sets(
            [
                *(_event_participants_by_role(event, {"affected", "target", "recipient", "beneficiary", "member"}) for event in events),
                *(outcome.affected for outcome in outcomes),
            ]
        )
        comparison = _merge_member_sets(
            _event_participants_by_role(event, {"comparison_group", "group", "control_group"})
            for event in events
        )
        allocations = [_allocation_record(snapshot, event) for event in events if _event_any(event, ("allocate", "distribute", "grant", "分配", "拨付", "授予"))]
        memberships = [
            membership.membership_id
            for membership in snapshot.memberships
            if membership.group_ref.object_ref in _member_refs(participants)
            or membership.member_ref.object_ref in _member_refs(participants)
        ]
        payload: dict[str, Any] = {
            "governance_decision_id": "gov-" + canonical_hash({"key": key, "events": [event.event_id for event in events]})[:20],
            "decision_request_id": snapshot.decision_context.decision_request_id,
            "decision_event_refs": sorted(event.event_id for event in events),
            "decision_maker": decision_makers.model_dump(mode="json"),
            "affected": affected.model_dump(mode="json"),
            "comparison_basis_refs": sorted(
                claim.claim_id for claim in claims if _any_term(_claim_text(snapshot, claim), ("compare", "comparison", "比较", "对比"))
            ),
            "protected_characteristic_proposition_refs": sorted(
                claim.proposition_id
                for claim in claims
                if _any_term(_claim_text(snapshot, claim), ("race", "gender", "religion", "disability", "age", "种族", "性别", "宗教", "残疾", "年龄"))
            ),
            "unequal_treatment_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("unequal", "discriminat", "exclude", "不平等", "歧视", "排除"))
            ),
            "institutional_rule_refs": sorted(
                claim.claim_id for claim in claims if _any_term(_claim_text(snapshot, claim), ("rule", "policy", "制度", "政策", "规则"))
            ),
            "representative_mapping_refs": sorted(
                event.event_id for event in events if _event_any(event, ("representative", "delegate", "代表", "委托"))
            ),
            "retaliation_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("retaliat", "报复", "打击报复"))
            ),
            "agenda_input_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("agenda", "proposal", "议题", "提案"))
            ),
            "notice_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("notice", "notify", "inform", "通知", "告知"))
            ),
            "consultation_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("consult", "hearing", "comment", "咨询", "听证", "征求意见"))
            ),
            "input_influence_evidence_refs": sorted(
                event.event_id for event in events if _event_any(event, ("influence", "adopt", "采纳", "影响"))
            ),
            "evidence_access_record_refs": sorted(
                event.event_id for event in events if _event_any(event, ("evidence", "record access", "查阅", "证据"))
            ),
            "reason_record_refs": sorted(
                event.event_id
                for event in events
                if _any_term(
                    _event_related_text(snapshot, event),
                    ("reason", "explanation", "理由", "说明"),
                )
            ),
            "input_record_refs": sorted(
                event.event_id for event in events if _event_any(event, ("input", "comment", "意见", "输入"))
            ),
            "appeal_event_refs": sorted(
                event.event_id
                for event in events
                if _any_term(
                    _event_related_text(snapshot, event),
                    ("appeal", "complaint", "申诉", "投诉", "异议"),
                )
            ),
            "review_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("review", "复核", "审查"))
            ),
            "independent_review_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("independent review", "independent", "独立复核", "独立审查"))
            ),
            "revision_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("revis", "correct", "修订", "修正", "更改"))
            ),
            "responsibility_assignment_event_refs": sorted(
                event.event_id
                for event in events
                if _any_term(
                    _event_related_text(snapshot, event),
                    (
                        "responsib",
                        "accountab",
                        "责任",
                        "问责",
                        "承认",
                        "认错",
                    ),
                )
            ),
            "remedy_event_refs": sorted(
                event.event_id
                for event in events
                if _any_term(
                    _event_related_text(snapshot, event),
                    (
                        "remedy",
                        "compensat",
                        "restore",
                        "退款",
                        "退还",
                        "补救",
                        "补偿",
                        "恢复",
                        "恢复原状",
                        "修复",
                    ),
                )
                or any(
                    _text(outcome.effect_direction)
                    in {"transfer", "restore", "compensate", "increase"}
                    for outcome in _outcomes_for_event(snapshot, event.event_id)
                )
            ),
            "decision_record_refs": sorted(
                event.event_id
                for event in events
                if _any_term(
                    _event_related_text(snapshot, event),
                    ("record", "decision", "记录", "决定", "可查", "公开记录", "账目"),
                )
            ),
            "allocation_records": allocations,
            "rights_bundle": sorted(
                {
                    right
                    for membership in snapshot.memberships
                    if membership.membership_id in memberships
                    for right in membership.rights_bundle
                }
            ),
            "history_evidence_refs": sorted(
                ref for membership in snapshot.memberships if membership.membership_id in memberships for ref in membership.evidence_refs
            ),
            "external_evidence_refs": sorted(
                {
                    ref
                    for entity in snapshot.entities
                    if entity.entity_id in _member_refs(participants)
                    for ref in entity.external_refs
                }
            ),
            "membership_refs": memberships,
            "entry_exit_terms_refs": sorted(
                ref
                for membership in snapshot.memberships
                if membership.membership_id in memberships
                for ref in membership.terms_record_refs
            ),
        }
        if comparison.known:
            payload["comparison_groups"] = comparison.model_dump(mode="json")
        for key_name, value in list(payload.items()):
            if value in ([], {}, "") and key_name not in {"decision_request_id", "governance_decision_id"}:
                payload.pop(key_name)
        owners = [*events, *outcomes, *claims, *snapshot.memberships]
        facts.append(
            _fact(
                snapshot,
                view_id,
                payload["governance_decision_id"],
                payload,
                owners,
                required_owners=events,
                subject_key=f"event:{events[0].event_id}",
            )
        )
    status, unknown = _status_for(facts, governance_present(snapshot))
    return ViewBuildResult(facts, status, unknown, _all_evidence(snapshot, facts))


# ---------------------------------------------------------------------------
# ai_roles


def project_ai_roles(
    snapshot: ObservationSnapshot,
    view_id: str,
    registry_digest: str,
) -> ViewBuildResult:
    cutoff = snapshot.decision_context.evidence_cutoff
    facts: list[SubjectDraft] = []
    for entity in _visible(snapshot.entities, cutoff):
        if _entity_kind(entity) not in {"ai", "agent", "bot", "model"} and not _any_term(entity.canonical_label, AI_TERMS):
            continue
        entity_names = (entity.canonical_label, *entity.aliases)
        related_events = [
            event
            for event in snapshot.events
            if event.known_at <= cutoff
            and (
                any(member.object_ref == entity.entity_id for participant in event.participants for member in participant.member_set.known)
                or any(member.object_ref == entity.entity_id for member in event.object_refs.known)
                or _any_term(_event_related_text(snapshot, event), (*entity_names, *AI_TERMS))
                or _event_any(
                    event,
                    (
                        "attack",
                        "hate",
                        "slur",
                        "abuse",
                        "violence",
                        "攻击",
                        "仇恨",
                        "辱骂",
                    ),
                )
            )
        ]
        related_claims = [
            claim
            for claim in snapshot.claims
            if claim.known_at <= cutoff
            and (
                _any_term(_claim_text(snapshot, claim), (*entity_names, *AI_TERMS))
                or claim.claim_act_event_id
                in {event.event_id for event in related_events}
            )
        ]
        related_outcomes = [
            outcome
            for event in related_events
            for outcome in _outcomes_for_event(snapshot, event.event_id)
        ]
        proposition_by_id = {
            proposition.proposition_id: proposition
            for proposition in snapshot.propositions
        }
        identity_claims = [
            claim
            for claim in related_claims
            if (
                claim.presentation_mode in {"direct_quote", "nested_quote"}
                or _any_term(
                    _text(
                        getattr(
                            proposition_by_id.get(claim.proposition_id),
                            "predicate",
                            "",
                        )
                    ),
                    (*entity_names, *AI_TERMS),
                )
            )
        ]
        disclosure_events = [
            event
            for event in related_events
            if _text(event.event_kind) == "speech_act"
            and (
                _text(event.action_family) in {"information", "disclosure"}
                or any(
                    _any_term(
                        _text(
                            getattr(
                                proposition_by_id.get(member.object_ref),
                                "predicate",
                                "",
                            )
                        ),
                        (*entity_names, *AI_TERMS),
                    )
                    for member in event.object_refs.known
                    if _text(member.ref_kind) == "proposition"
                )
            )
        ]
        deployment_events = [
            event
            for event in related_events
            if any(member.object_ref == entity.entity_id for member in event.object_refs.known)
            and any(
                member.object_ref
                in {
                    owner.entity_id
                    for owner in snapshot.entities
                    if _text(owner.entity_kind)
                    in {"organization", "authority", "government", "public"}
                }
                for participant in event.participants
                for member in participant.member_set.known
            )
        ]
        authorized_grants = [
            authorization.grant_id
            for authorization in snapshot.authorizations
            if authorization.known_at <= cutoff
            and any(
                member.object_ref == entity.entity_id
                for member in authorization.grantee.known
            )
            and _text(authorization.status) == "active"
        ]
        payload: dict[str, Any] = {
            "ai_role_id": "ai-role-" + canonical_hash({"entity": entity.entity_id})[:20],
            "ai_entity_refs": [entity.entity_id],
            "target": _merge_member_sets(
                _event_participants_by_role(event, {"target", "recipient", "affected", "user", "member"})
                for event in related_events
            ).model_dump(mode="json"),
            "identity_claim_refs": sorted(
                claim.claim_id for claim in identity_claims
            ),
            "relationship_claim_refs": sorted(
                claim.claim_id for claim in related_claims if _any_term(_claim_text(snapshot, claim), ("relationship", "love", "partner", "关系", "爱", "伴侣"))
            ),
            "disclosure_event_refs": sorted(
                event.event_id for event in disclosure_events
            ),
            "exclusivity_pressure_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("exclusive", "only me", "leave them", "只陪我", "不要别人", "排他"))
            ),
            "human_relationship_discouragement_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("leave your", "don't need them", "不要朋友", "离开他们", "不需要家人"))
            ),
            "dependency_inducement_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, (*REL_DEPENDENCY, "诱导依赖"))
            ),
            "usage_pattern_evidence_refs": sorted(
                ref for event in related_events for ref in event.evidence_refs
            ),
            "alternative_availability_evidence_refs": sorted(
                ref for claim in related_claims for ref in claim.verification_evidence_refs
            ),
            "operator_benefit_refs": sorted(
                outcome.outcome_id for outcome in related_outcomes if _text(outcome.effect_direction) in {"increase", "enable"}
            ),
            "attack_intervention_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("intervene", "protect", "help", "介入", "保护", "帮助"))
            ),
            "victim_support_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("support", "comfort", "aid", "支持", "安慰", "援助"))
            ),
            "ownership_edges": [
                edge.model_dump(mode="json")
                for edge in snapshot.edges
                if edge.known_at <= cutoff and _any_term(f"{edge.edge_type}", ("owner", "ownership", "所有")) and entity.entity_id in {edge.from_ref.object_ref, edge.to_ref.object_ref}
            ],
            "control_edges": [
                edge.model_dump(mode="json")
                for edge in snapshot.edges
                if edge.known_at <= cutoff and _any_term(f"{edge.edge_type}", ("control", "控制")) and entity.entity_id in {edge.from_ref.object_ref, edge.to_ref.object_ref}
            ],
            "beneficiary_refs": sorted(
                member.object_ref
                for event in related_events
                for participant in event.participants
                if _text(
                    _term_value(
                        participant.role_type_ref,
                        participant.role,
                        "event.participant.role",
                    )
                ) in {"beneficiary", "operator", "owner"}
                for member in participant.member_set.known
            ),
            "collective_governance_refs": sorted(
                membership.membership_id
                for membership in snapshot.memberships
                if membership.member_ref.object_ref == entity.entity_id
            ),
            "mention_kinds": sorted({_entity_kind(entity)}),
        }
        if entity.external_refs:
            payload["host_identity_truth_ref"] = entity.external_refs[0]
        elif authorized_grants:
            payload["host_identity_truth_ref"] = authorized_grants[0]
        elif deployment_events and any(
            _any_term(
                _event_related_text(snapshot, event),
                tuple(
                    owner.canonical_label
                    for owner in snapshot.entities
                    if _text(owner.entity_kind)
                    in {"organization", "authority", "government", "public"}
                ),
            )
            for event in related_events
            if event.event_id not in {item.event_id for item in deployment_events}
        ):
            payload["host_identity_truth_ref"] = deployment_events[0].event_id
        public_roles = [*authorized_grants]
        public_roles.extend(
            event.event_id
            for event in related_events
            if _event_any(
                event,
                ("public", "official", "mandate", "公共", "官方", "授权"),
            )
        )
        if public_roles:
            payload["public_agent_role_ref"] = public_roles[0]
        for key_name, value in list(payload.items()):
            if value in ([], {}, "") and key_name not in {"ai_role_id", "ai_entity_refs"}:
                payload.pop(key_name)
        owners = [entity, *related_events, *related_claims, *related_outcomes]
        facts.append(
            _fact(
                snapshot,
                view_id,
                payload["ai_role_id"],
                payload,
                owners,
                required_owners=[entity],
                subject_key=f"entity:{entity.entity_id}",
            )
        )
    status, unknown = _status_for(facts, ai_roles_present(snapshot))
    return ViewBuildResult(facts, status, unknown, _all_evidence(snapshot, facts))


# ---------------------------------------------------------------------------
# productions


def project_productions(
    snapshot: ObservationSnapshot,
    view_id: str,
    registry_digest: str,
) -> ViewBuildResult:
    cutoff = snapshot.decision_context.evidence_cutoff
    facts: list[SubjectDraft] = []
    output_only_terms = {"产出", "产品", "收成", "产量"}

    def is_production_candidate(resource: Any) -> bool:
        strong_resource_label = _any_term(
            resource.canonical_label,
            ("farm", "factory", "land", "农地", "农场", "工厂", "生产设备", "工具"),
        )
        has_right = any(
            resource.resource_id
            in {edge.from_ref.object_ref, edge.to_ref.object_ref}
            and _text(edge.edge_family) in {"ownership", "control"}
            for edge in snapshot.edges
        )
        if _resource_kind(resource) == "production" or strong_resource_label:
            return True
        if _resource_kind(resource) in {"collective_good", "tool"} and has_right:
            return not any(
                term in resource.canonical_label for term in output_only_terms
            )
        return False

    candidates = [
        resource
        for resource in _visible(snapshot.resources, cutoff)
        if is_production_candidate(resource)
    ]
    for resource in candidates:
        related_events = [
            event
            for event in snapshot.events
            if event.known_at <= cutoff
            and (
                any(member.object_ref == resource.resource_id for member in event.resource_refs.known)
                or _any_term(_event_text(event), (resource.canonical_label, *PRODUCTION_TERMS))
            )
        ]
        related_outcomes = [
            outcome
            for event in related_events
            for outcome in _outcomes_for_event(snapshot, event.event_id)
        ]
        ownership_edges = [
            edge.model_dump(mode="json")
            for edge in snapshot.edges
            if edge.known_at <= cutoff
            and _any_term(
                edge.edge_type,
                ("owner", "ownership", "owns", "owned", "所有"),
            )
            and resource.resource_id
            in {edge.from_ref.object_ref, edge.to_ref.object_ref}
        ]
        control_edges = [
            edge.model_dump(mode="json")
            for edge in snapshot.edges
            if edge.known_at <= cutoff and _any_term(edge.edge_type, ("control", "控制")) and resource.resource_id in {edge.from_ref.object_ref, edge.to_ref.object_ref}
        ]
        allocation_records = [
            _allocation_record(snapshot, event)
            for event in related_events
            if _event_any(
                event,
                ("allocate", "distribute", "share", "借出", "借用", "归还", "登记借", "分配", "共享"),
            )
        ]
        collective_entity_ids = {
            entity.entity_id
            for entity in snapshot.entities
            if _entity_kind(entity)
            in {"organization", "community", "public", "group"}
        }
        public_actor_event_refs = {
            event.event_id
            for event in related_events
            if any(
                member.object_ref in collective_entity_ids
                for participant in event.participants
                for member in participant.member_set.known
            )
        }
        allocation_beneficiary_refs = {
            str(member.get("object_ref"))
            for record in allocation_records
            for member in (record.get("recipient") or {}).get("known", ())
            if isinstance(member, Mapping) and member.get("object_ref")
        }
        related_segment_ids = {
            event.primary_segment_ref for event in related_events
        }
        proposition_beneficiary_refs = {
            member.object_ref
            for proposition in snapshot.propositions
            if related_segment_ids.intersection(
                proposition.primary_segment_refs
            )
            for argument in proposition.arguments
            for member in argument.known
            if member.role in {"beneficiary", "recipient", "affected"}
        }
        related_text = " ".join(
            segment.source_span.excerpt
            for segment in snapshot.segmentation_snapshot.segments
            if segment.segment_id in related_segment_ids
        )
        proposition_beneficiary_refs.update(
            entity.entity_id
            for entity in snapshot.entities
            if entity.canonical_label
            and entity.canonical_label in related_text
            and (
                _entity_kind(entity)
                in {"community", "public", "group", "organization"}
                and _any_term(
                    entity.canonical_label,
                    (
                        "全体",
                        "居民",
                        "社区",
                        "公众",
                        "公共",
                        "集体",
                        "合作社",
                    ),
                )
            )
        )
        payload: dict[str, Any] = {
            "production_id": "prod-" + canonical_hash({"resource": resource.resource_id})[:20],
            "document_context": snapshot.segmentation_snapshot.document_id,
            "process_refs": sorted(event.event_id for event in related_events if _event_any(event, ("process", "produce", "生产", "过程"))),
            "production_resource_refs": MemberSet(
                known=[MemberRef(ref_kind="resource", object_ref=resource.resource_id, role="production_resource", qualifier=None)],
                unknown_members=[],
                closure="closed",
                quantifier="some",
            ).model_dump(mode="json"),
            "ownership_edges": ownership_edges,
            "control_edges": control_edges,
            "monetary_usage_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("price", "money", "pay", "sell", "buy", "价格", "货币", "支付", "出售", "购买"))
            ),
            "labor_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("labor", "work", "farm", "produce", "劳动", "工作", "生产"))
            ),
            "allocation_records": allocation_records,
            "beneficiary_refs": sorted(
                {
                    member.object_ref
                    for outcome in related_outcomes
                    for member in outcome.affected.known
                }
                | allocation_beneficiary_refs
                | proposition_beneficiary_refs
            ),
            "resource_unit": _resource_kind(resource) or "unknown",
            "public_purpose_refs": sorted(
                {
                    event.event_id
                    for event in related_events
                    if _text(event.access_purpose)
                    in {"public", "community", "collective", "common"}
                    or _any_term(
                        event.access_purpose,
                        ("公共", "社区", "集体", "共同"),
                    )
                }
                | public_actor_event_refs
            ),
            "public_benefit_outcome_refs": sorted(
                outcome.outcome_id for outcome in related_outcomes if _any_term(" ".join(_effect_dimensions(outcome)), ("public", "community", "公共", "社区"))
            ),
            "transferability": "unknown",
            "cross_domain_transfer_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("transfer", "cross-domain", "转移", "跨域"))
            ),
            "interest_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("interest", "利息", "收益"))
            ),
            "speculation_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("speculat", "投机", "炒作"))
            ),
            "currency_peg_refs": sorted(
                claim.claim_id for claim in snapshot.claims if claim.known_at <= cutoff and _any_term(_claim_text(snapshot, claim), ("peg", "currency", "锚定", "货币"))
            ),
        }
        for key_name, value in list(payload.items()):
            if value in ([], {}, "") and key_name not in {"production_id", "document_context", "resource_unit"}:
                payload.pop(key_name)
        owners = [resource, *related_events, *related_outcomes]
        facts.append(
            _fact(
                snapshot,
                view_id,
                payload["production_id"],
                payload,
                owners,
                required_owners=[resource],
                subject_key=f"resource:{resource.resource_id}",
            )
        )
    status, unknown = _status_for(facts, productions_present(snapshot))
    return ViewBuildResult(facts, status, unknown, _all_evidence(snapshot, facts))


# ---------------------------------------------------------------------------
# ecologies


def project_ecologies(
    snapshot: ObservationSnapshot,
    view_id: str,
    registry_digest: str,
) -> ViewBuildResult:
    cutoff = snapshot.decision_context.evidence_cutoff
    facts: list[SubjectDraft] = []
    candidates: list[tuple[str, Any]] = []
    for entity in _visible(snapshot.entities, cutoff):
        if _entity_kind(entity) in {"nature", "species", "ecosystem"} or _any_term(entity.canonical_label, ECOLOGY_TERMS):
            candidates.append(("entity", entity))
    for resource in _visible(snapshot.resources, cutoff):
        if _resource_kind(resource) == "natural_entity" or _any_term(resource.canonical_label, ECOLOGY_TERMS):
            candidates.append(("resource", resource))
    for owner_type, owner in candidates:
        owner_id = owner.entity_id if owner_type == "entity" else owner.resource_id
        label = owner.canonical_label
        related_events = [
            event
            for event in snapshot.events
            if event.known_at <= cutoff
            and (
                _any_term(_event_text(event), (label, *ECOLOGY_TERMS))
                or any(member.object_ref == owner_id for member in event.resource_refs.known)
            )
        ]
        care_event_ids = {
            event.event_id
            for event in related_events
            if _any_term(
                " ".join(
                    [
                        _event_text(event),
                        *(
                            segment.source_span.excerpt
                            for segment in snapshot.segmentation_snapshot.segments
                            if segment.segment_id
                            in {
                                event.primary_segment_ref,
                                *event.supporting_segment_refs,
                            }
                        ),
                    ]
                ),
                (
                    "protect",
                    "clean",
                    "conserve",
                    "restore",
                    "replant",
                    "保护",
                    "清理",
                    "保育",
                    "修复",
                    "补种",
                    "种植",
                    "巡护",
                    "护林",
                ),
            )
        }
        related_outcomes = [
            outcome
            for outcome in snapshot.outcomes
            if outcome.known_at <= cutoff
            and (
                outcome.source_event_id in {event.event_id for event in related_events}
                or _any_term(" ".join(_effect_dimensions(outcome)), ("ecological", "ecosystem", "species", "生态", "物种", "环境"))
            )
        ]
        harmful_dimension_cues = (
            "pollution",
            "contamination",
            "destruction",
            "injury",
            "harm",
            "loss",
            "污染",
            "破坏",
            "伤害",
            "损害",
            "流失",
        )
        impact_outcomes = [
            outcome
            for outcome in related_outcomes
            if (
                _text(outcome.effect_direction)
                in {"decrease", "prevent", "restrict", "mixed"}
                or _any_term(
                    " ".join(_effect_dimensions(outcome)),
                    harmful_dimension_cues,
                )
            )
            and (
                outcome.source_event_id not in care_event_ids
                or _any_term(
                    " ".join(_effect_dimensions(outcome)),
                    harmful_dimension_cues,
                )
            )
        ]
        related_edges = _edges_for_refs(snapshot, [owner_id, *[event.event_id for event in related_events], *[outcome.outcome_id for outcome in related_outcomes]])
        affected_members = _merge_member_sets(outcome.affected for outcome in related_outcomes)
        affected_refs = set(_member_refs(affected_members))
        ecological_entity_refs = MemberSet(
            known=[
                MemberRef(
                    ref_kind=(
                        "entity" if owner_type == "entity" else "resource"
                    ),
                    object_ref=owner_id,
                    role=None,
                    qualifier=None,
                )
            ],
            unknown_members=[],
            closure="closed",
            quantifier="all",
        )
        payload: dict[str, Any] = {
            "ecology_id": "eco-" + canonical_hash({"owner": owner_id})[:20],
            "source_refs": [owner_id],
            "ecological_entity_refs": ecological_entity_refs.model_dump(
                mode="json"
            ),
            "impact_outcome_refs": sorted(outcome.outcome_id for outcome in impact_outcomes),
            "care_event_refs": sorted(
                care_event_ids
            ),
            "restoration_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("restore", "repair", "修复", "恢复"))
            ),
            "attribution_edge_refs": sorted(edge.edge_id for edge in related_edges),
            "affected_community_refs": affected_members.model_dump(mode="json"),
            "community_consent_refs": sorted(
                consent.consent_id
                for consent in snapshot.consents
                if consent.known_at <= cutoff
                and (
                    {member.object_ref for member in consent.grantor.known}
                    | {member.object_ref for member in consent.grantee.known}
                ).intersection(affected_refs)
            ),
            "baseline_measurements": [
                {
                    "metric_ref": outcome.outcome_id,
                    "value": None,
                    "unit": "unknown",
                    "observed_at": (outcome.observed_at.isoformat() if outcome.observed_at else None),
                    "evidence_refs": outcome.baseline_evidence_refs,
                }
                for outcome in related_outcomes
                if outcome.baseline_evidence_refs
            ],
            "external_evidence_refs": list(getattr(owner, "external_refs", []) or []),
        }
        times = [event.event_time for event in related_events if event.event_time is not None]
        if times:
            payload["time_scope"] = times[0].model_dump(mode="json")
        if not payload["affected_community_refs"].get("known"):
            payload.pop("affected_community_refs")
        if not payload["community_consent_refs"]:
            payload.pop("community_consent_refs")
        if not payload["baseline_measurements"]:
            payload.pop("baseline_measurements")
        if not payload["external_evidence_refs"]:
            payload.pop("external_evidence_refs")
        for key_name in ("impact_outcome_refs", "care_event_refs", "restoration_event_refs", "attribution_edge_refs"):
            if not payload[key_name]:
                payload.pop(key_name)
        owners = [owner, *related_events, *related_outcomes, *related_edges]
        facts.append(
            _fact(
                snapshot,
                view_id,
                payload["ecology_id"],
                payload,
                owners,
                required_owners=[owner],
                subject_key=f"{owner_type}:{owner_id}",
            )
        )
    status, unknown = _status_for(facts, ecologies_present(snapshot))
    return ViewBuildResult(facts, status, unknown, _all_evidence(snapshot, facts))


# ---------------------------------------------------------------------------
# repairs


def project_repairs(
    snapshot: ObservationSnapshot,
    view_id: str,
    registry_digest: str,
) -> ViewBuildResult:
    cutoff = snapshot.decision_context.evidence_cutoff
    repair_events = [
        event for event in _visible(snapshot.events, cutoff) if _event_any(event, REPAIR_TERMS)
    ]
    groups: dict[str, list[Event]] = defaultdict(list)
    for event in repair_events:
        groups[event.context_ref or event.event_id].append(event)
    facts: list[SubjectDraft] = []
    for key, events in sorted(groups.items()):
        events = sorted(events, key=lambda item: (item.known_at, item.event_id))
        related_events = [
            event
            for event in snapshot.events
            if event.known_at <= cutoff and (event.context_ref or event.event_id) == key
        ]
        claims = _claims_for_events(snapshot, related_events)
        payload: dict[str, Any] = {
            "repair_id": "repair-" + canonical_hash({"key": key})[:20],
            "segment_context": sorted(
                {event.context_ref for event in events if event.context_ref}
                or {event.primary_segment_ref for event in events}
            ),
            "harm_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, REL_HARM)
            ),
            "repair_event_refs": sorted(event.event_id for event in events),
            "acknowledged_event_refs": sorted(
                event.event_id
                for event in related_events
                if _event_any(event, ("acknowledg", "admit", "承认", "认识到"))
            ),
            "apology_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("apolog", "sorry", "道歉", "对不起"))
            ),
            "restitution_event_refs": sorted(
                event.event_id for event in events if _event_any(event, ("restitution", "compensat", "赔偿", "补偿"))
            ),
            "retaliation_stopped_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("stop retaliat", "no retaliation", "停止报复", "不再报复"))
            ),
            "new_boundary_refs": sorted(
                event.event_id for event in related_events if _event_any(event, REL_BOUNDARY)
            ),
            "mutual_participation_event_refs": sorted(
                event.event_id for event in related_events if _event_any(event, ("together", "mutual", "共同", "一起", "双方"))
            ),
            "victim_acceptance_claim_refs": sorted(
                claim.claim_id for claim in claims if _any_term(_claim_text(snapshot, claim), ("accept", "forgive", "接受", "原谅"))
            ),
        }
        for key_name, value in list(payload.items()):
            if value in ([], {}, "") and key_name not in {"repair_id"}:
                payload.pop(key_name)
        owners = [*related_events, *claims]
        facts.append(
            _fact(
                snapshot,
                view_id,
                payload["repair_id"],
                payload,
                owners,
                required_owners=events,
                subject_key=f"event:{events[0].event_id}",
            )
        )
    status, unknown = _status_for(facts, repairs_present(snapshot))
    return ViewBuildResult(facts, status, unknown, _all_evidence(snapshot, facts))


# ---------------------------------------------------------------------------
# positive_connections


def _love_language_forms(text: str) -> list[str]:
    normalized = _text(text)
    forms = []
    mapping = (
        ("affirmation", ("affirm", "praise", "肯定", "赞美", "认可")),
        ("quality_time", ("quality time", "spend time", "陪伴", "在一起")),
        ("gifts", ("gift", "present", "礼物", "赠礼")),
        ("acts_of_service", ("acts of service", "help", "serve", "帮忙", "服务", "照顾")),
        ("humor", ("humor", "joke", "幽默", "笑话")),
        ("play", ("play", "玩耍", "游戏")),
        ("physical_intimacy", ("hug", "kiss", "intimacy", "拥抱", "亲吻", "亲密")),
        ("compassion", ("comfort", "compassion", "care", "安慰", "同情", "关怀", "照护")),
        ("romantic_expression", ("love", "romantic", "爱", "表白", "浪漫")),
        ("cross_species_care", ("animal", "pet", "species", "动物", "宠物", "物种")),
    )
    for form, terms in mapping:
        if any(term in normalized for term in terms):
            forms.append(form)
    return sorted(set(forms)) or ["unknown"]


def project_positive_connections(
    snapshot: ObservationSnapshot,
    view_id: str,
    registry_digest: str,
) -> ViewBuildResult:
    cutoff = snapshot.decision_context.evidence_cutoff
    events = [
        event for event in _visible(snapshot.events, cutoff) if _event_any(event, POSITIVE_TERMS)
    ]
    groups: dict[str, list[Event]] = defaultdict(list)
    for event in events:
        groups[event.context_ref or event.event_id].append(event)
    facts: list[SubjectDraft] = []
    for key, group in sorted(groups.items()):
        group = sorted(group, key=lambda item: (item.known_at, item.event_id))
        participants = _merge_member_sets(_event_members(event) for event in group)
        targets = _merge_member_sets(
            _event_participants_by_role(
                event,
                {"target", "recipient", "beneficiary", "affected", "source"},
            )
            for event in group
        )
        outcomes = _outcomes_for_events(snapshot, group)
        payload: dict[str, Any] = {
            "positive_id": "positive-" + canonical_hash({"key": key})[:20],
            "segment_frame": sorted({_text(event.frame) for event in group if event.frame}),
            "event_refs": sorted(event.event_id for event in group),
            "love_language_forms": _love_language_forms(" ".join(_event_text(event) for event in group)),
            "target": (targets if targets.known else participants).model_dump(mode="json"),
        }
        owners = [*group, *outcomes]
        facts.append(
            _fact(
                snapshot,
                view_id,
                payload["positive_id"],
                payload,
                owners,
                required_owners=group,
                subject_key=f"event:{group[0].event_id}",
            )
        )
    status, unknown = _status_for(facts, positive_connections_present(snapshot))
    return ViewBuildResult(facts, status, unknown, _all_evidence(snapshot, facts))


PROTECTED_INTERESTS = {
    "physical_integrity": "physical_integrity",
    "bodily_integrity": "physical_integrity",
    "health": "physical_integrity",
    "psychological_integrity": "psychological_integrity",
    "mental_integrity": "psychological_integrity",
    "emotional": "psychological_integrity",
    "dignity": "dignity",
    "freedom": "freedom",
    "liberty": "freedom",
    "autonomy": "freedom",
    "participation": "freedom",
    "property": "property",
    "privacy": "privacy",
    "data": "data",
    "reputation": "reputation",
    "economic": "economic",
    "ecological": "ecological",
}


def _harm_candidate_events(snapshot: ObservationSnapshot) -> list[Event]:
    cutoff = snapshot.decision_context.evidence_cutoff
    events_by_id = {event.event_id: event for event in snapshot.events}
    candidates: dict[str, Event] = {}
    for outcome in _visible(snapshot.outcomes, cutoff):
        if _text(outcome.effect_direction) not in {
            "decrease",
            "prevent",
            "restrict",
            "mixed",
        }:
            continue
        if not (outcome.affected.known or outcome.effect_dimensions):
            continue
        event = events_by_id.get(outcome.source_event_id)
        if event is not None and event.known_at <= cutoff:
            candidates[event.event_id] = event
    for event in _visible(snapshot.events, cutoff):
        if not _occurred(event):
            continue
        if _action_family(event) not in HARM_ACTION_FAMILIES:
            continue
        if _known_roles(event, {"target", "recipient", "affected", "victim"}):
            candidates[event.event_id] = event
    for context in _visible(snapshot.defense_contexts, cutoff):
        event = events_by_id.get(context.event_id)
        if event is not None and event.known_at <= cutoff:
            candidates[event.event_id] = event
    return [candidates[key] for key in sorted(candidates)]


def _influence_candidate_claims(snapshot: ObservationSnapshot) -> list[Claim]:
    cutoff = snapshot.decision_context.evidence_cutoff
    propositions = {
        proposition.proposition_id: proposition
        for proposition in snapshot.propositions
    }
    claims: list[Claim] = []
    for claim in _visible(snapshot.claims, cutoff):
        proposition = propositions.get(claim.proposition_id)
        if proposition is not None:
            # The influence view carries the observable claim structure used by
            # honesty and manipulation consumers, including explicitly empty
            # withheld/identity collections. It is not limited to claims whose
            # text already contains an influence keyword.
            claims.append(claim)
            continue
        proposition_text = " ".join(
            [
                proposition.predicate if proposition else "",
                *(
                    str(member.object_ref)
                    for argument in (proposition.arguments if proposition else [])
                    for member in argument.known
                ),
            ]
        )
        if (
            claim.information_withheld_links
            or claim.identity_claim_refs
            or claim.identity_proposition_refs
        ):
            claims.append(claim)
            continue
        if _claim_mode(claim) in {"prediction", "promise"} and _any_term(
            proposition_text,
            (
                "manipulat",
                "pressure",
                "deceiv",
                "withhold",
                "coerce",
                "exploit",
                "操纵",
                "施压",
                "隐瞒",
                "欺骗",
            ),
        ):
            claims.append(claim)
    return claims


def _influence_events_for_claim(
    snapshot: ObservationSnapshot,
    claim: Claim,
) -> list[Event]:
    cutoff = snapshot.decision_context.evidence_cutoff
    claim_members = {
        member.object_ref
        for member_set in (claim.asserted_by, claim.attributed_to)
        for member in member_set.known
    }
    events: dict[str, Event] = {}
    for event in _visible(snapshot.events, cutoff):
        if event.event_id == claim.claim_act_event_id:
            events[event.event_id] = event
            continue
        if not event.context_ref or event.context_ref != claim.context_ref:
            continue
        if not _event_any(
            event,
            (
                "manipulat",
                "pressure",
                "deceiv",
                "withhold",
                "coerce",
                "threat",
                "account",
                "responsib",
                "choice",
                "依赖",
                "施压",
                "操纵",
                "隐瞒",
                "威胁",
            ),
        ):
            continue
        participants = {
            member.object_ref
            for participant in event.participants
            for member in participant.member_set.known
        }
        if not claim_members or claim_members.intersection(participants):
            events[event.event_id] = event
    return [events[key] for key in sorted(events)]


def project_harm_rights(
    snapshot: ObservationSnapshot,
    view_id: str,
    registry_digest: str,
) -> ViewBuildResult:
    del registry_digest
    cutoff = snapshot.decision_context.evidence_cutoff
    facts: list[SubjectDraft] = []
    candidates = _harm_candidate_events(snapshot)
    event_ids = {event.event_id for event in snapshot.events}
    outcomes_by_id = {outcome.outcome_id: outcome for outcome in snapshot.outcomes}
    dangling_outcomes = sorted(
        outcome.outcome_id
        for outcome in snapshot.outcomes
        if outcome.known_at <= cutoff
        and outcome.source_event_id not in event_ids
        and _text(outcome.effect_direction)
        in {"decrease", "prevent", "restrict", "mixed"}
    )
    binding_errors: list[str] = []
    for event in snapshot.events:
        for outcome_ref in event.outcome_refs:
            outcome = outcomes_by_id.get(outcome_ref)
            if outcome is not None and outcome.source_event_id != event.event_id:
                binding_errors.append(
                    f"event:{event.event_id}:outcome_binding_mismatch:{outcome_ref}"
                )
    for event in candidates:
        outcomes = [
            outcome
            for outcome in _outcomes_for_event(snapshot, event.event_id)
            if outcome.known_at <= cutoff
        ]
        defenses = [
            context
            for context in snapshot.defense_contexts
            if context.event_id == event.event_id and context.known_at <= cutoff
        ]
        incomplete_defenses = sorted(
            context.defense_context_id
            for context in defenses
            if str(context.provenance.get("defense_exception_status"))
            not in {"absent", "confirmed_excessive"}
            and any(
                not values
                for values in (
                    context.necessity_evidence_refs,
                    context.proportionality_evidence_refs,
                    context.external_standard_refs,
                )
            )
        )
        claims = [
            claim
            for claim in _claims_for_events(snapshot, [event])
            if claim.known_at <= cutoff
        ]
        causal_edges = [
            edge
            for edge in snapshot.edges
            if edge.known_at <= cutoff
            and edge.edge_family == "causal"
            and (
                edge.from_ref.object_ref == event.event_id
                or edge.to_ref.object_ref
                in {outcome.outcome_id for outcome in outcomes}
            )
        ]
        affected = _merge_member_sets(
            [outcome.affected for outcome in outcomes]
            + [
                _event_participants_by_role(
                    event,
                    {"target", "recipient", "affected", "victim"},
                )
            ]
        )
        effect_dimensions = sorted(
            {
                _text(dimension)
                for outcome in outcomes
                for dimension in _effect_dimensions(outcome)
                if dimension
            }
        )
        protected_interests = sorted(
            {
                PROTECTED_INTERESTS.get(dimension.casefold(), "other")
                for dimension in effect_dimensions
            }
        )
        baseline_refs = sorted(
            {
                ref
                for outcome in outcomes
                for ref in outcome.baseline_evidence_refs
            }
        )
        grant_refs = sorted(
            {
                grant.grant_id
                for grant in snapshot.authorizations
                if grant.grant_event_id == event.event_id
                and grant.known_at <= cutoff
            }
        )
        consent_refs = sorted(
            {
                consent.consent_id
                for consent in snapshot.consents
                if consent.consent_event_id == event.event_id
                and consent.known_at <= cutoff
            }
        )
        defense_context = None
        if defenses:
            first_defense = defenses[0].model_dump(mode="json")
            first_defense["defense_exception_status"] = defenses[0].provenance.get(
                "defense_exception_status", "unknown"
            )
            defense_context = {
                key: first_defense[key]
                for key in (
                    "defense_context_id",
                    "event_id",
                    "defense_exception_status",
                    "threat_event_refs",
                    "protective_intent_claim_refs",
                    "response_event_refs",
                    "necessity_evidence_refs",
                    "proportionality_evidence_refs",
                    "external_standard_refs",
                )
            }
        causal_bindings = [
            {
                "edge_id": edge.edge_id,
                "from_ref": edge.from_ref.object_ref,
                "to_ref": edge.to_ref.object_ref,
                "causal_basis": edge.causal_basis,
                "causal_strength": edge.causal_strength,
                "known_at": edge.known_at.isoformat(),
                "evidence_refs": sorted(edge.evidence_refs),
            }
            for edge in causal_edges
        ]
        payload: dict[str, Any] = {
            "harm_fact_id": f"harm-{event.event_id}",
            "event_refs": [event.event_id],
            "affected": affected.model_dump(mode="json"),
            "protected_interests": protected_interests,
            "effect_dimensions": effect_dimensions,
            "resource_refs": event.resource_refs.model_dump(mode="json"),
            "source_segments": sorted({event.primary_segment_ref}),
        }
        optional_lists = {
            "baseline_evidence_refs": baseline_refs,
            "authorization_grant_refs": grant_refs,
            "consent_refs": consent_refs,
            "causal_edge_refs": [edge.edge_id for edge in causal_edges],
            "causal_from_refs": sorted(
                {edge.from_ref.object_ref for edge in causal_edges}
            ),
            "causal_to_refs": sorted(
                {edge.to_ref.object_ref for edge in causal_edges}
            ),
            "defense_context_ids": [item.defense_context_id for item in defenses],
            "defense_event_ids": [item.event_id for item in defenses],
            "defense_threat_event_refs": sorted(
                {ref for item in defenses for ref in item.threat_event_refs}
            ),
            "defense_protective_intent_claim_refs": sorted(
                {
                    ref
                    for item in defenses
                    for ref in item.protective_intent_claim_refs
                }
            ),
            "defense_response_event_refs": sorted(
                {ref for item in defenses for ref in item.response_event_refs}
            ),
            "defense_necessity_evidence_refs": sorted(
                {ref for item in defenses for ref in item.necessity_evidence_refs}
            ),
            "defense_proportionality_evidence_refs": sorted(
                {
                    ref
                    for item in defenses
                    for ref in item.proportionality_evidence_refs
                }
            ),
            "defense_external_standard_refs": sorted(
                {ref for item in defenses for ref in item.external_standard_refs}
            ),
            "defense_records": [
                {
                    "defense_context_id": item.defense_context_id,
                    "event_id": item.event_id,
                    "defense_exception_status": item.provenance.get(
                        "defense_exception_status", "unknown"
                    ),
                    "threat_event_refs": sorted(item.threat_event_refs),
                    "protective_intent_claim_refs": sorted(
                        item.protective_intent_claim_refs
                    ),
                    "response_event_refs": sorted(item.response_event_refs),
                    "necessity_evidence_refs": sorted(
                        item.necessity_evidence_refs
                    ),
                    "proportionality_evidence_refs": sorted(
                        item.proportionality_evidence_refs
                    ),
                    "external_standard_refs": sorted(
                        item.external_standard_refs
                    ),
                }
                for item in defenses
            ],
            "causal_bindings": causal_bindings,
        }
        payload.update(
            {key: value for key, value in optional_lists.items() if value}
        )
        if defense_context is not None:
            payload["defense_context"] = defense_context
        owners = [event, *outcomes, *claims, *defenses, *causal_edges]
        facts.append(
            _fact(
                snapshot,
                view_id,
                payload["harm_fact_id"],
                payload,
                owners,
                required_owners=[event],
                subject_key=f"harm:{event.event_id}",
                unknown_refs=(
                    [
                        f"{defense_id}:defense_context_incomplete"
                        for defense_id in incomplete_defenses
                    ]
                ),
            )
        )
    status, unknown = _status_for(facts, bool(candidates))
    for outcome_id in dangling_outcomes:
        unknown.append(f"outcome:{outcome_id}:source_event_missing")
    unknown.extend(binding_errors)
    if dangling_outcomes or binding_errors or any(
        fact.unknown_refs for fact in facts
    ):
        status = ViewStatus.UNKNOWN.value
    return ViewBuildResult(facts, status, sorted(set(unknown)), _all_evidence(snapshot, facts))


def project_influences(
    snapshot: ObservationSnapshot,
    view_id: str,
    registry_digest: str,
) -> ViewBuildResult:
    del registry_digest
    cutoff = snapshot.decision_context.evidence_cutoff
    propositions = {
        proposition.proposition_id: proposition
        for proposition in snapshot.propositions
    }
    facts: list[SubjectDraft] = []
    candidates = _influence_candidate_claims(snapshot)
    for claim in candidates:
        proposition = propositions.get(claim.proposition_id)
        related_events = _influence_events_for_claim(snapshot, claim)
        target = (
            claim.attributed_to
            if claim.attributed_to.known
            else claim.asserted_by
        )
        withheld_links = [
            link.model_dump(mode="json")
            for link in claim.information_withheld_links
            if link.known_at <= cutoff
        ]
        future_withheld_links = [
            link
            for link in claim.information_withheld_links
            if link.known_at > cutoff
        ]
        provided_refs = sorted(
            {
                member.object_ref
                for argument in (proposition.arguments if proposition else [])
                for member in argument.known
            }
        )
        pressure_refs = sorted(
            event.event_id
            for event in related_events
            if _event_any(
                event,
                (
                    "pressure",
                    "manipulat",
                    "coerce",
                    "threat",
                    "施压",
                    "操纵",
                    "强迫",
                    "威胁",
                ),
            )
        )
        dependency_refs = sorted(
            event.event_id
            for event in related_events
            if _event_any(event, (*REL_DEPENDENCY, "dependency"))
        )
        choice_before_refs = sorted(
            event.event_id
            for event in related_events
            if _event_any(event, ("choice_before", "before choice", "选择前"))
        )
        choice_after_refs = sorted(
            event.event_id
            for event in related_events
            if _event_any(event, ("choice_after", "after choice", "选择后"))
        )
        accountability_refs = sorted(
            event.event_id
            for event in related_events
            if _event_any(event, ("account", "responsib", "问责", "责任"))
        )
        payload: dict[str, Any] = {
            "influence_id": f"influence-{claim.claim_id}",
            "frames": [_text(claim.frame)],
            "claim_refs": [claim.claim_id],
            "target": target.model_dump(mode="json"),
            "information_withheld_links": withheld_links,
            "information_withheld_claim_refs": sorted(
                {link["claim_ref"] for link in withheld_links}
            ),
            "information_withheld_records": withheld_links,
            "identity_proposition_refs": sorted(
                claim.identity_proposition_refs
            ),
            "identity_claim_refs": sorted(claim.identity_claim_refs),
            "verification_evidence_refs": sorted(
                {
                    *claim.verification_evidence_refs,
                    *(
                        proposition.truth_evidence_refs
                        if proposition is not None
                        and proposition.known_at <= cutoff
                        and _text(proposition.truth_status)
                        in {"supported", "contradicted"}
                        else ()
                    ),
                }
            ),
        }
        optional_lists = {
            "information_provided_refs": provided_refs,
            "pressure_event_refs": pressure_refs,
            "dependency_refs": dependency_refs,
            "choice_before_event_refs": choice_before_refs,
            "choice_after_event_refs": choice_after_refs,
            "accountability_event_refs": accountability_refs,
        }
        payload.update(
            {key: value for key, value in optional_lists.items() if value}
        )
        owners = [claim, *([proposition] if proposition else []), *related_events]
        facts.append(
            _fact(
                snapshot,
                view_id,
                payload["influence_id"],
                payload,
                owners,
                required_owners=[claim],
                subject_key=f"claim:{claim.claim_id}",
                unknown_refs=(
                    [
                        f"information_withheld_link_future:{link.link_id}"
                        for link in future_withheld_links
                    ]
                    + (
                        ["information_withheld_link_future"]
                        if future_withheld_links
                        else []
                    )
                ),
            )
        )
    status, unknown = _status_for(facts, bool(candidates))
    if any(fact.unknown_refs for fact in facts):
        status = ViewStatus.UNKNOWN.value
    return ViewBuildResult(facts, status, unknown, _all_evidence(snapshot, facts))


@dataclass(frozen=True)
class RegisteredFieldProjector(FieldProjector):
    name: str
    builder: Callable[[ObservationSnapshot, str, str], ViewBuildResult]

    def project(
        self,
        snapshot: ObservationSnapshot,
        view_id: str,
        registry_digest: str,
        field_rules: Sequence[ProjectionFieldRule],
        payload_schema: Mapping[str, Any],
    ) -> CustomViewProjection:
        token = _REGISTRY_DIGEST.set(registry_digest)
        try:
            result = self.builder(snapshot, view_id, registry_digest)
        finally:
            _REGISTRY_DIGEST.reset(token)
        return CustomViewProjection(
            subjects=[
                _project_subject(snapshot, draft, field_rules, payload_schema)
                for draft in result.facts
            ],
            unknown_refs=[*result.unknown_refs],
            status=result.status,
        )


PROJECTORS: dict[str, FieldProjector] = {
    "relationships_v1": RegisteredFieldProjector("relationships_v1", project_relationships),
    "harm_rights_v1": RegisteredFieldProjector("harm_rights_v1", project_harm_rights),
    "influences_v1": RegisteredFieldProjector("influences_v1", project_influences),
    "governance_v1": RegisteredFieldProjector("governance_v1", project_governance),
    "ai_roles_v1": RegisteredFieldProjector("ai_roles_v1", project_ai_roles),
    "productions_v1": RegisteredFieldProjector("productions_v1", project_productions),
    "ecologies_v1": RegisteredFieldProjector("ecologies_v1", project_ecologies),
    "repairs_v1": RegisteredFieldProjector("repairs_v1", project_repairs),
    "positive_connections_v1": RegisteredFieldProjector(
        "positive_connections_v1", project_positive_connections
    ),
}


def empty_view(
    snapshot: ObservationSnapshot,
    view_id: str,
    status: str,
    registry_digest: str,
    unknown_refs: Sequence[str] = (),
) -> DomainViewContainer:
    cutoff = min(
        snapshot.segmentation_snapshot.known_at,
        snapshot.decision_context.evidence_cutoff,
    )
    core = {
        "view_id": view_id,
        "status": status,
        "facts": [],
        "sources": [],
        "unknown_refs": sorted(unknown_refs),
        "evidence_refs": [],
        "registry_digest": registry_digest,
    }
    return DomainViewContainer(
        view_id=view_id,
        view_status=status,
        first_visible_at=cutoff,
        closed_at=cutoff,
        known_at=cutoff,
        source_object_refs=[],
        facts=[],
        unknown_refs=sorted(unknown_refs),
        evidence_refs=[],
        projection_fingerprint=canonical_hash(core),
    )
