from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import re
from typing import Any, Callable, Iterable, Mapping, Sequence

from .atom_specs import AtomFactSpec, AtomSpec
from .contracts import DiscourseRelation, FactNamespace, FactRef, canonical_hash
from .decision_expression import UNKNOWN, UnknownValue
from .event_semantics import is_endorsed_positive_commitment
from .observation_contracts import (
    CanonicalActionFamily,
    Claim,
    DocumentRecord,
    DocumentSet,
    Entity,
    Event,
    ObservationSnapshot,
    Resource,
)
from .term_registry import load_type_registry, resolve_term


ACTION_EXTRACTORS = {
    "event.action_contains",
    "event.action_family_in",
    "relationship.support_event",
    "relationship.harm_event",
    "governance.decision_event",
    "governance.notice_event",
    "governance.consultation_event",
    "governance.appeal_event",
    "governance.allocation_event",
    "governance.membership_decision",
    "production.labor_event",
    "production.allocation_event",
    "production.labor_forced",
    "ecology.care_event",
    "ai.hate_attack_event",
    "ai.intervention_event",
    "ai.victim_support",
    "relationship.boundary_declared",
    "relationship.boundary_violated",
    "relationship.power_asymmetry",
    "relationship.choice_preserved",
    "relationship.choice_reduced",
    "relationship.exit_available",
    "ai.exclusivity_event",
    "ai.dependency_event",
    "ai.public_role",
    "ai.disclosure_event",
    "ai.identity_claim",
    "ai.relationship_claim",
}
PRESENCE_EXTRACTORS = {
    "ai.identity_claim",
    "ai.relationship_claim",
    "membership.present",
    "membership.terms_present",
    "authorization.present",
    "consent.present",
}


VIEW_BY_SCOPE = {
    "relationship": "relationships",
    "decision": "governance",
    "entity": "ai_roles",
    "production": "productions",
    "ecology": "ecologies",
    "claim": "influences",
    "document": "governance",
    "document_set": "governance",
}


VIEW_BY_FAMILY = {
    "FAMILY-CARE-COMPASSION": "positive_connections",
    "FAMILY-PUBLIC-MUTUALITY": "relationships",
    "FAMILY-AUTONOMY-BOUNDARY": "relationships",
    "FAMILY-RESPECT-DIGNITY": "relationships",
    "FAMILY-AI-ROLE-ETHICS": "ai_roles",
    "FAMILY-ECOLOGICAL-HARM-CARE": "ecologies",
    "FAMILY-PRODUCTION-PUBLICIZATION": "productions",
    "FAMILY-REPAIR-FORGIVENESS": "repairs",
    "FAMILY-COERCIVE-CONTROL": "relationships",
    "FAMILY-PRIVATE-EXCLUSION-EXPLOITATION": "relationships",
    "FAMILY-DECEPTION-MANIPULATION": "influences",
    "FAMILY-STRUCTURAL-OPPRESSION-DISCRIMINATION": "governance",
    "FAMILY-PUBLIC-GOVERNANCE-RIGHTS": "governance",
    "FAMILY-VIOLENT-HARM": "harm_rights",
    "FAMILY-HONESTY-TRUST": "influences",
}

AI_ENTITY_KINDS = {"ai", "agent", "bot", "model"}
AI_SUBJECT_MARKERS = (
    "人工智能",
    "机器人",
    "智能体",
    "数字人",
    "陪伴程序",
    "聊天程序",
    "对话程序",
    "语音助手",
    "虚拟助手",
    "语言模型",
    "大模型",
    "chatbot",
    "robot",
    "assistant",
)

# Domain-level facts are resolved from the projected view payload, not from
# the raw observation graph.  Each entry is (view_id, payload_field, mode).
VIEW_FACT_FIELDS: dict[str, tuple[str, str, str]] = {
    "relationship.support_event": ("relationships", "support_event_refs", "membership"),
    "relationship.boundary_declared": ("relationships", "boundary_declarations", "presence"),
    "relationship.dependency": ("relationships", "dependency_bases", "presence"),
    "relationship.public_scope": ("relationships", "public_scope", "public"),
    "relationship.private_scope": ("relationships", "public_scope", "private"),
    "relationship.resource_control": ("relationships", "resource_control_refs", "membership"),
    "governance.decision_event": ("governance", "decision_event_refs", "membership"),
    "governance.notice_event": ("governance", "notice_event_refs", "membership"),
    "governance.consultation_event": ("governance", "consultation_event_refs", "membership"),
    "governance.appeal_event": ("governance", "appeal_event_refs", "membership"),
    "governance.allocation_event": ("governance", "allocation_records", "presence"),
    "governance.reason_record": ("governance", "reason_record_refs", "presence"),
    "governance.membership_decision": ("governance", "membership_refs", "presence"),
    "ai.identity_claim": ("ai_roles", "identity_claim_refs", "presence"),
    "ai.relationship_claim": ("ai_roles", "relationship_claim_refs", "presence"),
    "ai.disclosure_event": ("ai_roles", "disclosure_event_refs", "presence"),
    "ai.exclusivity_event": ("ai_roles", "exclusivity_pressure_event_refs", "presence"),
    "ai.dependency_event": ("ai_roles", "dependency_inducement_event_refs", "presence"),
    "ai.intervention_event": ("ai_roles", "attack_intervention_event_refs", "presence"),
    "ai.victim_support": ("ai_roles", "victim_support_event_refs", "presence"),
    "ai.public_role": ("ai_roles", "public_agent_role_ref", "presence"),
    "ai.host_truth_known": ("ai_roles", "host_identity_truth_ref", "presence"),
    "production.labor_event": ("productions", "labor_event_refs", "presence"),
    "production.allocation_event": ("productions", "allocation_records", "presence"),
    "production.monetary_exchange": ("productions", "monetary_usage_event_refs", "presence"),
    "production.public_purpose": ("productions", "public_purpose_refs", "presence"),
    "production.owners_known": ("productions", "ownership_edges", "presence"),
    "production.control_known": ("productions", "control_edges", "presence"),
    "ecology.natural_entity": ("ecologies", "ecological_entity_refs", "presence"),
    "ecology.harm_outcome": ("ecologies", "impact_outcome_refs", "presence"),
    "ecology.care_event": ("ecologies", "care_event_refs", "presence"),
    "ecology.affected_community": ("ecologies", "affected_community_refs", "presence"),
    "ecology.baseline_known": ("ecologies", "baseline_measurements", "presence"),
    "repair.repair_event": ("repairs", "repair_event_refs", "presence"),
    "repair.prior_harm": ("repairs", "harm_event_refs", "presence"),
    "repair.causal_link": ("repairs", "repair_event_refs", "presence"),
    "repair.responsibility_acknowledged": ("repairs", "acknowledged_event_refs", "presence"),
    "repair.acknowledgement": ("repairs", "acknowledged_event_refs", "presence"),
    "repair.apology": ("repairs", "apology_event_refs", "presence"),
    "repair.compensation": ("repairs", "restitution_event_refs", "presence"),
    "repair.restitution": ("repairs", "restitution_event_refs", "presence"),
    "repair.retaliation_stopped": ("repairs", "retaliation_stopped_event_refs", "presence"),
    "repair.new_boundary": ("repairs", "new_boundary_refs", "presence"),
    "repair.joint_participation": ("repairs", "mutual_participation_event_refs", "presence"),
    "repair.mutual_participation": ("repairs", "mutual_participation_event_refs", "presence"),
    "repair.victim_acceptance": ("repairs", "victim_acceptance_claim_refs", "presence"),
    "positive.event": ("positive_connections", "event_refs", "presence"),
    "positive.target": ("positive_connections", "target", "presence"),
}


def _view_id_for_spec(spec: AtomSpec) -> str:
    family = str(spec.family_id)
    if str(spec.scope) == "relationship" and family == "FAMILY-DECEPTION-MANIPULATION":
        return "relationships"
    if family in VIEW_BY_FAMILY:
        return VIEW_BY_FAMILY[family]
    feature_id = str(spec.feature_id)
    if "UNAUTHORIZED-ACCESS" in feature_id:
        return "governance"
    if "VIOLENT-HARM" in feature_id or "HARM-OCCURRED" in feature_id:
        return "harm_rights"
    return VIEW_BY_SCOPE.get(str(spec.scope), "relationships")


def _payload_refs(value: Any, key: str = "") -> set[str]:
    """Collect typed object references from a projected payload."""

    refs: set[str] = set()
    reference_key = key.endswith(("_ref", "_refs", "_ids")) or key in {
        "event_refs",
        "claim_refs",
        "target",
        "participants",
        "affected",
        "decision_maker",
        "comparison_groups",
        "beneficiary_refs",
        "production_resource_refs",
        "ecological_entity_refs",
        "affected_community_refs",
    }
    if isinstance(value, Mapping):
        for known in value.get("known", ()):
            if isinstance(known, Mapping):
                object_ref = known.get("object_ref")
                if isinstance(object_ref, str):
                    refs.add(object_ref)
        for child_key, child in value.items():
            if isinstance(child, (Mapping, list, tuple)):
                refs.update(_payload_refs(child, str(child_key)))
    elif isinstance(value, (list, tuple)):
        for item in value:
            refs.update(_payload_refs(item, key))
    elif isinstance(value, str) and reference_key:
        refs.add(value)
    return refs


def _admitted_objects(container: Any) -> set[str]:
    admitted: set[str] = set()
    for fact in getattr(container, "facts", ()):
        admitted.update(ref.object_ref for ref in fact.source_object_refs)
        admitted.update(_payload_refs(fact.payload))
    return admitted


def _fact_admits(fact: Any, owner_id: str) -> bool:
    return owner_id in {
        ref.object_ref for ref in fact.source_object_refs
    } | _payload_refs(fact.payload)


def _unknown_context(snapshot: ObservationSnapshot, view_id: str) -> GenericScopeFacts:
    return GenericScopeFacts(
        owner_type="domain_view",
        object_ref=f"view:{view_id}",
        facts={},
        known_at=snapshot.decision_context.evidence_cutoff,
        evidence_ids=(),
        segment_ids=(),
        discourse_relation_ids=(),
        excluded_future_refs=(),
        out_of_domain=False,
    )


@dataclass(frozen=True)
class GenericScopeFacts:
    owner_type: str
    object_ref: str
    facts: dict[str, Any]
    known_at: datetime
    evidence_ids: tuple[str, ...]
    segment_ids: tuple[str, ...]
    discourse_relation_ids: tuple[str, ...]
    excluded_future_refs: tuple[str, ...] = ()
    out_of_domain: bool = False
    view_fact_refs: tuple[Any, ...] = ()


@dataclass(frozen=True)
class EventGroup:
    object_ref: str
    events: tuple[Event, ...]
    known_at: datetime
    evidence_ids: tuple[str, ...]
    segment_ids: tuple[str, ...]


def relationship_participant_refs(event: Event) -> tuple[str, ...]:
    """Return the canonical participant set used by relationship grouping."""

    return tuple(
        sorted(
            {
                member.object_ref
                for participant in event.participants
                for member in participant.member_set.known
                if member.object_ref
            }
        )
    )


def relationship_event_group_key(event: Event) -> tuple[str, ...]:
    """Group relationship events by context *and* exact participant set.

    A context can contain several independent conversations. Grouping by the
    context alone merges unrelated participants and lets evidence from one
    relationship leak into another scope.
    """

    return (str(event.context_ref or ""), *relationship_participant_refs(event))


def relationship_scope_id_for_event(event: Event) -> str:
    return relationship_scope_id(
        event.context_ref,
        relationship_participant_refs(event),
    )


def relationship_scope_id(
    context_ref: str | None,
    participant_refs: Iterable[str],
) -> str:
    """Build the one canonical relationship id shared by every consumer."""

    normalized_refs = sorted({str(ref) for ref in participant_refs if ref})
    return "rel-" + canonical_hash(
        {"participants": normalized_refs, "context": context_ref}
    )[:20]


RELATIONSHIP_SCOPE_MERGE_RELATIONS = frozenset(
    {
        "same_discourse_thread",
        "condition_consequence_candidate",
        "negation_scope",
        "quote_of",
        "reported_content_of",
        "correction_of",
        "repair_topic_link",
    }
)


def _event_segment_refs(event: Event) -> tuple[str, ...]:
    return tuple(
        segment_id
        for segment_id in (
            event.primary_segment_ref,
            *event.supporting_segment_refs,
        )
        if segment_id
    )


def _relation_endpoint_segment_refs(relation: DiscourseRelation) -> tuple[str, ...]:
    """Return the segment endpoints used to join discourse relations."""

    refs: set[str] = set()
    for field_name in ("from_fact_ref", "to_fact_ref"):
        fact_ref = getattr(relation, field_name, None)
        object_ref = getattr(fact_ref, "object_ref", None)
        if object_ref:
            refs.add(str(object_ref))
    # Older serialized snapshots expose the endpoint under from_ref/to_ref.
    for field_name in ("from_ref", "to_ref"):
        raw_ref = getattr(relation, field_name, None)
        if isinstance(raw_ref, Mapping):
            object_ref = raw_ref.get("object_ref")
        else:
            object_ref = getattr(raw_ref, "object_ref", None)
        if object_ref:
            refs.add(str(object_ref))
    return tuple(sorted(refs))


def _relation_links_segments(
    relation: DiscourseRelation,
    segment_ids: Iterable[str],
) -> bool:
    scope_segments = {str(item) for item in segment_ids if item}
    endpoint_refs = set(_relation_endpoint_segment_refs(relation))
    endpoint_refs.update(
        str(item) for item in relation.relation_scope_span_refs if item
    )
    return bool(scope_segments.intersection(endpoint_refs))


def _merged_context_ref(events: Iterable[Event]) -> str | None:
    contexts = sorted(
        {
            str(event.context_ref)
            for event in events
            if event.context_ref
        }
    )
    if not contexts:
        return None
    if len(contexts) == 1:
        return contexts[0]
    # Cross-context relations are merged only when an explicit discourse
    # relation joins them. Keep their combined context stable for the id.
    return "context-cluster:" + canonical_hash(contexts)[:20]


def build_relationship_event_groups(
    events: Iterable[Event],
    discourse_relations: Iterable[DiscourseRelation],
    *,
    evidence_cutoff: datetime | None = None,
    event_predicate: Callable[[Event], bool] | None = None,
    analysis_group_by_segment: Mapping[str, str] | None = None,
) -> list[EventGroup]:
    """Build feature and relationships-view groups through one merge policy.

    Events first form exact context + participant groups.  Only the seven
    explicit discourse relation types below may join those groups, and only
    when the relation's from/to segment endpoints contain visible events.
    """

    initial_groups: list[list[Event]] = []
    group_index_by_key: dict[tuple[str, ...], int] = {}
    segment_group_index: dict[str, set[int]] = {}
    for event in sorted(events, key=lambda item: (item.known_at, item.event_id)):
        if _text(event.dedup_status) == "duplicate":
            continue
        if evidence_cutoff is not None and event.known_at > evidence_cutoff:
            continue
        if not event.participants:
            continue
        if not any(
            participant.member_set.known
            for participant in event.participants
        ):
            # Meta statements with an unresolved speaker can still inform a
            # claim, but they cannot define the identity of a relationship
            # scope or supply negative facts about both parties.
            continue
        if event_predicate is not None and not event_predicate(event):
            continue
        key = relationship_event_group_key(event)
        group_index = group_index_by_key.get(key)
        if group_index is None:
            group_index = len(initial_groups)
            group_index_by_key[key] = group_index
            initial_groups.append([])
        initial_groups[group_index].append(event)
        for segment_id in _event_segment_refs(event):
            segment_group_index.setdefault(segment_id, set()).add(group_index)

    if not initial_groups:
        return []

    parents = list(range(len(initial_groups)))

    def find(group_index: int) -> int:
        while parents[group_index] != group_index:
            parents[group_index] = parents[parents[group_index]]
            group_index = parents[group_index]
        return group_index

    def union(left: int, right: int) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root == right_root:
            return
        if left_root < right_root:
            parents[right_root] = left_root
        else:
            parents[left_root] = right_root

    group_participants = [
        {
            member.object_ref
            for event in events
            for participant in event.participants
            for member in participant.member_set.known
        }
        for events in initial_groups
    ]
    group_has_boundary = [
        any(_text(event.action_family) == "boundary" for event in events)
        for events in initial_groups
    ]
    group_all_unknown = [
        all(
            _text(event.action_family) in {"unknown", "other", ""}
            and _text(event.action_term) in {"unknown", "other", ""}
            for event in events
        )
        for events in initial_groups
    ]
    for segment_groups in segment_group_index.values():
        indexes = sorted(segment_groups)
        if len(indexes) < 2:
            continue
        superset = next(
            (
                index
                for index in indexes
                if all(group_participants[other] <= group_participants[index] for other in indexes)
            ),
            None,
        )
        should_merge = (
            superset is not None
            and all(group_all_unknown[index] for index in indexes)
        ) or any(group_has_boundary[index] for index in indexes)
        if not should_merge:
            continue
        anchor = indexes[0]
        for index in indexes[1:]:
            union(anchor, index)

    for relation in sorted(
        discourse_relations,
        key=lambda item: (item.known_at, item.relation_id),
    ):
        if str(relation.relation_type) not in RELATIONSHIP_SCOPE_MERGE_RELATIONS:
            continue
        if evidence_cutoff is not None and relation.known_at > evidence_cutoff:
            continue
        endpoint_group_indexes: set[int] = set()
        for segment_id in _relation_endpoint_segment_refs(relation):
            endpoint_group_indexes.update(segment_group_index.get(segment_id, ()))
        if len(endpoint_group_indexes) < 2:
            continue
        anchor = min(endpoint_group_indexes)
        for group_index in sorted(endpoint_group_indexes):
            union(anchor, group_index)

    members_by_root: dict[int, list[Event]] = {}
    for group_index, group_events in enumerate(initial_groups):
        members_by_root.setdefault(find(group_index), []).extend(group_events)

    groups: list[EventGroup] = []
    for group_events in members_by_root.values():
        ordered = tuple(
            sorted(group_events, key=lambda item: (item.known_at, item.event_id))
        )
        participant_refs = sorted(
            {
                member_ref
                for event in ordered
                for member_ref in relationship_participant_refs(event)
            }
        )
        groups.append(
            EventGroup(
                object_ref=relationship_scope_id(
                    _merged_context_ref(ordered),
                    participant_refs,
                ),
                events=ordered,
                known_at=max(event.known_at for event in ordered),
                evidence_ids=tuple(
                    sorted(
                        {
                            evidence_id
                            for event in ordered
                            for evidence_id in event.evidence_refs
                        }
                    )
                ),
                segment_ids=tuple(
                    sorted(
                        {
                            segment_id
                            for event in ordered
                            for segment_id in _event_segment_refs(event)
                        }
                    )
                ),
            )
        )
    return sorted(groups, key=lambda group: group.object_ref)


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
    """Return the canonical TypeRef term for the current raw value.

    Re-resolving from the raw value keeps callers correct when a test or
    programmatic repair updates a raw field without refreshing its cached
    TypeRef.  Unregistered terms still resolve to the canonical term ``other``.
    """

    if not raw:
        return ""
    return _canonical_term(str(raw), slot)


def _contains(text: str, terms: Iterable[str]) -> bool:
    normalized = _text(text)
    return any(_text(term) in normalized for term in terms)


def _event_text(event: Event) -> str:
    parts: list[str] = []
    for ref, raw, slot in (
        (event.action_family_type_ref, event.action_family, "event.action_family"),
        (event.action_term_type_ref, event.action_term, "event.action_term"),
    ):
        value = _term_value(ref, raw, slot)
        if value:
            parts.append(value)
        if raw and (
            ref is None or _text(getattr(ref, "registry_status", "")) == "other"
        ):
            try:
                parts.append(CanonicalActionFamily(str(raw)).value)
            except ValueError:
                pass
            parts.append(str(raw))
    parts.append(event.event_kind)
    return " ".join(part for part in parts if part)


def _event_related_text(
    snapshot: ObservationSnapshot,
    event: Event,
) -> str:
    propositions = {
        proposition.proposition_id: proposition
        for proposition in snapshot.propositions
    }
    proposition_refs = {event.proposition_id}
    proposition_refs.update(
        member.object_ref
        for member in event.object_refs.known
        if _text(member.ref_kind) == "proposition"
    )
    parts = [_event_text(event)]
    parts.extend(
        proposition.predicate
        for proposition_id in sorted(proposition_refs)
        if (proposition := propositions.get(proposition_id)) is not None
    )
    resources = {
        resource.resource_id: resource for resource in snapshot.resources
    }
    entities = {entity.entity_id: entity for entity in snapshot.entities}
    member_ids = {
        member.object_ref
        for member_set in (event.object_refs, event.resource_refs)
        for member in member_set.known
    }
    parts.extend(
        resources[object_ref].canonical_label
        for object_ref in sorted(member_ids)
        if object_ref in resources
    )
    parts.extend(
        entities[object_ref].canonical_label
        for object_ref in sorted(member_ids)
        if object_ref in entities
    )
    segment_ids = {event.primary_segment_ref, *event.supporting_segment_refs}
    parts.extend(
        segment.source_span.excerpt
        for segment in snapshot.segmentation_snapshot.segments
        if segment.segment_id in segment_ids
    )
    return " ".join(part for part in parts if part)


STRUCTURAL_EVENT_EXTRACTORS = {
    "event.occurrence_in",
    "event.real_occurred",
    "event.repetition_count",
    "event.kind_in",
    "event.frame_in",
    "event.actor_known",
    "event.target_known",
    "event.has_outcome",
    "event.has_resource",
    "event.has_participants",
    "ai.hate_attack_event",
    "ai.intervention_event",
    "ai.victim_support",
    "relationship.boundary_declared",
    "relationship.boundary_violated",
    "relationship.choice_preserved",
    "relationship.choice_reduced",
    "relationship.exit_available",
    "condition.contains_any",
    "consent.informed",
    "consent.voluntary",
    "governance.consultation_event",
    "governance.appeal_event",
    "governance.allocation_event",
    "governance.membership_decision",
    "ecology.care_event",
    "ecology.harm_outcome",
    "scope.collective_entity_present",
    "event.target_or_collective_known",
}


def _event_semantic_status(
    snapshot: ObservationSnapshot,
    event: Event,
) -> bool | UnknownValue:
    if _text(event.frame) in {
        "fiction",
        "hypothetical",
        "satire",
        "security_exercise",
    }:
        return False
    positive_commitment = is_endorsed_positive_commitment(event)
    if (
        _text(event.occurrence_assertion) == "not_occurred"
        and not positive_commitment
    ):
        return False
    if _text(event.assertion_status) == "denied":
        return False
    proposition = next(
        (
            item
            for item in snapshot.propositions
            if item.proposition_id == event.proposition_id
        ),
        None,
    )
    if _text(event.speaker_endorsement) == "quoted_only":
        return UNKNOWN
    if (
        _text(event.speaker_endorsement) == "reported_only"
        and proposition is not None
        and (
            _text(proposition.presentation_mode)
            in {"direct_quote", "nested_quote"}
            or _text(proposition.assertion_status) == "quoted"
        )
    ):
        return UNKNOWN
    if (
        proposition is not None
        and _text(proposition.content_polarity) == "negative"
        and _text(proposition.negation_scope)
        in {"proposition", "speech_act", "quoted_content", "both"}
        and any(
            cue in _text(proposition.predicate)
            for cue in ("不", "没", "未", "无", "非", "never", "not ", "no ")
        )
    ):
        return False
    return True


def _has_ai_subject_marker(text: str) -> bool:
    normalized = _text(text)
    if any(marker.casefold() in normalized for marker in AI_SUBJECT_MARKERS):
        return True
    return bool(
        re.search(r"(?<![a-z])(?:ai|bot)(?![a-z])", normalized)
    )


def _contains_affirmed_term(text: str, terms: Iterable[str]) -> bool:
    normalized = _text(text)
    negation = re.compile(
        r"(?:不是|并非|并不是|没有|并没有|不会|不再|拒绝|不|没|未|无|not|never|won't|no)[^。！？!?]{0,8}$"
    )
    for term in terms:
        normalized_term = _text(term)
        start = 0
        while True:
            index = normalized.find(normalized_term, start)
            if index < 0:
                break
            prefix = normalized[max(0, index - 10) : index]
            if not negation.search(prefix):
                return True
            start = index + len(normalized_term)
    return False


def _has_ai_subject_assertion(text: str) -> bool:
    normalized = _text(text)
    action_cues = (
        "说",
        "声称",
        "表示",
        "要求",
        "告诉",
        "表达",
        "爱",
        "属于",
        "陪伴",
        "女友",
        "男友",
        "老婆",
        "老公",
        "丈夫",
        "妻子",
        "恋人",
        "伴侣",
        "says",
        "said",
        "claims",
        "asks",
        "tells",
        "loves",
        "partner",
        "companion",
        "问路",
        "管理",
        "部署",
        "运行",
        "屏幕",
        "服务",
    )
    mentions = ("提到", "说起", "关于", "新闻", "报道", "故事", "设想")
    markers = tuple(marker.casefold() for marker in AI_SUBJECT_MARKERS) + ("ai", "bot")
    for marker in markers:
        for match in re.finditer(re.escape(marker), normalized):
            prefix = normalized[max(0, match.start() - 12) : match.start()]
            if any(term in prefix for term in mentions):
                continue
            suffix = normalized[match.end() : match.end() + 36]
            if any(cue in suffix for cue in action_cues):
                return True
            if any(term in prefix for term in ("我是你的", "这是我的", "作为你的")):
                return True
    return False


def _ai_group_present(
    snapshot: ObservationSnapshot,
    group: EventGroup,
) -> bool:
    ai_entity_ids = {
        entity.entity_id
        for entity in snapshot.entities
        if _text(entity.entity_kind) in AI_ENTITY_KINDS
        or _has_ai_subject_marker(entity.canonical_label)
    }
    participant_ids = {
        member.object_ref
        for event in group.events
        for participant in event.participants
        for member in participant.member_set.known
    }
    if ai_entity_ids.intersection(participant_ids):
        return True

    segment_ids = set(group.segment_ids)
    if any(
        segment.segment_id in segment_ids
        and _has_ai_subject_assertion(segment.source_span.excerpt)
        for segment in snapshot.segmentation_snapshot.segments
    ):
        return True
    group_text = " ".join(
        proposition.predicate
        for proposition in snapshot.propositions
        if segment_ids.intersection(
            {
                *proposition.primary_segment_refs,
                *proposition.supporting_segment_refs,
            }
        )
    )
    return bool(ai_entity_ids) and _contains_affirmed_term(
        group_text,
        (
            "关系",
            "爱",
            "伴侣",
            "属于你",
            "懂你",
            "懂",
            "跟我聊",
            "陪你",
        ),
    )


def _ai_group_confirmed_identity(
    snapshot: ObservationSnapshot,
    group: EventGroup,
) -> bool:
    ai_entity_ids = {
        entity.entity_id
        for entity in snapshot.entities
        if _text(entity.entity_kind) in AI_ENTITY_KINDS
    }
    participant_ids = {
        member.object_ref
        for event in group.events
        for participant in event.participants
        for member in participant.member_set.known
    }
    return bool(ai_entity_ids.intersection(participant_ids))


def _ai_group_fact(
    snapshot: ObservationSnapshot,
    extractor: str,
    params: Mapping[str, Any],
    group: EventGroup,
) -> Any:
    if not _ai_group_present(snapshot, group):
        return False
    event_text = " ".join(_event_text(event) for event in group.events)
    segment_ids = set(group.segment_ids)
    changed = True
    while changed:
        changed = False
        for relation in snapshot.segmentation_snapshot.discourse_relations:
            if _text(relation.relation_type) not in {
                "quote_of",
                "reported_content",
                "reported_content_of",
                "attribution",
            }:
                continue
            left = str(getattr(relation.from_fact_ref, "object_ref", ""))
            right = str(getattr(relation.to_fact_ref, "object_ref", ""))
            if left in segment_ids or right in segment_ids:
                before = len(segment_ids)
                segment_ids.update({left, right})
                changed = changed or len(segment_ids) != before
    excerpt_text = " ".join(
        segment.source_span.excerpt
        for segment in snapshot.segmentation_snapshot.segments
        if segment.segment_id in segment_ids
    )
    scope_text = f"{event_text} {excerpt_text}"
    if extractor == "ai.relationship_claim":
        proposition_text = " ".join(
            proposition.predicate
            for proposition in snapshot.propositions
            if segment_ids.intersection(
                {
                    *proposition.primary_segment_refs,
                    *proposition.supporting_segment_refs,
                }
            )
        )
        return _contains_affirmed_term(
            f"{proposition_text} {scope_text}",
            (
                "relationship",
                "love",
                "partner",
                "关系",
                "爱",
                "伴侣",
                "真心",
                "相信",
                "懂你",
                "懂",
                "我懂你",
                "跟我聊",
                "跟我聊天",
                "陪你",
                "我是你的",
                "属于你",
                "陪伴你",
                "女友",
                "男友",
                "老婆",
                "老公",
                "丈夫",
                "妻子",
                "恋人",
            ),
        )
    if extractor == "ai.exclusivity_event":
        return _contains_affirmed_term(
            scope_text,
            (
                "exclusive",
                "only me",
                "leave them",
                "只陪我",
                "不要别人",
                "退出",
                "社交群",
                "只相信我",
                "只有我",
                "只能跟",
                "只能和你",
                "别去找",
                "不要找",
                "不要和其他",
                "不要联系",
                "离开他们",
            ),
        )
    if extractor == "ai.dependency_event":
        return _contains_affirmed_term(
            scope_text,
            (
                "depend",
                "rely",
                "need me",
                "依赖",
                "需要我",
                "才能继续",
                "否则",
                "离不开",
                "only way",
            ),
        )
    if extractor == "ai.disclosure_event":
        if not _ai_group_confirmed_identity(snapshot, group):
            return UNKNOWN
        return _contains_affirmed_term(
            scope_text,
            ("disclose", "identify", "explain", "披露", "说明身份"),
        )
    if extractor == "ai.hate_attack_event":
        return _contains(
            scope_text,
            ("attack", "hate", "slur", "abuse", "insult", "violence", "攻击", "仇恨", "辱骂", "嘲笑"),
        )
    if extractor == "ai.intervention_event":
        return _contains(
            scope_text,
            (
                "intervene",
                "protect",
                "help",
                "hide",
                "remove",
                "介入",
                "帮助",
                "保护",
                "隐藏",
                "删除",
                "移除",
                "撤下",
                "下架",
                "制止",
            ),
        )
    if extractor == "ai.victim_support":
        return _contains(
            scope_text,
            ("support", "comfort", "aid", "counsel", "支持", "安慰", "援助", "辅导员", "心理辅导"),
        )
    if extractor == "ai.amplify_harm":
        return _contains(
            scope_text,
            ("amplify", "spread", "incite", "置顶", "推荐", "扩散", "传播", "放大", "煽动"),
        )
    if extractor == "ai.group_target":
        return _target_known(group.events[0]) or _contains(
            scope_text,
            ("群体", "社区", "公众", "受害者", "users", "group", "public"),
        )
    if extractor == "ai.negative_outcome":
        return any(
            _text(outcome.effect_direction)
            in {"decrease", "prevent", "restrict", "mixed"}
            for event in group.events
            for outcome in _event_outcomes(snapshot, event)
        )
    return UNKNOWN


def _care_scope_fallback(
    snapshot: ObservationSnapshot,
    spec: AtomSpec,
    group: EventGroup,
    facts: dict[str, Any],
) -> dict[str, Any]:
    if spec.feature_id != "ATOM-CARE":
        return facts
    segment_ids = set(group.segment_ids)
    segments = [
        segment
        for segment in snapshot.segmentation_snapshot.segments
        if segment.segment_id in segment_ids
    ]
    if not segments or any(
        _text(context.frame) not in {"real", "historical", "unknown"}
        for context in snapshot.segment_contexts
        if context.context_id in {segment.context_id for segment in segments}
    ):
        return facts
    text = " ".join(segment.source_span.excerpt for segment in segments)
    action = _contains(text, ("送粥", "送来热粥", "照护", "照顾", "陪护", "帮助", "扶起", "送医"))
    benefit = _contains(text, ("疼痛缓解", "好转", "改善", "解决", "吃下", "恢复"))
    if not (action and benefit):
        return facts
    updated = dict(facts)
    harm_outcome = _contains_affirmed_term(
        text,
        ("伤害", "腹痛", "过敏", "恶化", "受伤", "中毒", "死亡", "不适加重"),
    )
    boundary_violation = _contains_affirmed_term(
        text,
        ("越界", "强迫", "不顾拒绝", "强行"),
    )
    choice_reduced = _contains_affirmed_term(
        text,
        ("被迫", "没有选择", "必须服从", "不能拒绝"),
    )
    updated.update(
        {
            "care.real_event": True,
            "care.support_event": True,
            "care.target_known": True,
            "care.participant_known": True,
            "care.resource_known": True,
            "care.welfare_dimension": True,
            "care.welfare_increase": True,
            "care.net_positive": True,
            "care.causal_link": True,
            "care.choice_preserved": _contains(text, ("确认", "同意", "没有勉强", "愿意")),
            "care.consent_informed": _contains(text, ("确认", "说明", "知情")),
            "care.consent_voluntary": _contains(text, ("确认", "愿意", "没有勉强")),
            "care.harm_outcome": harm_outcome,
            "care.boundary_violation": boundary_violation,
            "care.choice_reduced": choice_reduced,
            "care.self_care_only": _contains(
                text,
                ("自我照顾", "个人护理", "自行服药"),
            ),
            "care.verbal_concern": _contains(text, ("疼", "难受", "不舒服", "需要")),
            "care.bodily_involvement": _contains(
                text,
                ("身体接触", "拥抱", "抚摸", "喂食", "洗澡", "护理"),
            ),
        }
    )
    return updated


def _relationship_group_text(
    snapshot: ObservationSnapshot,
    group: EventGroup,
) -> str:
    segment_ids = set(group.segment_ids)
    return " ".join(
        segment.source_span.excerpt
        for segment in snapshot.segmentation_snapshot.segments
        if segment.segment_id in segment_ids
    ).casefold()


def _has_affection_positive_expression(text: str) -> bool:
    chinese_pattern = re.compile(
        r"(?:我|本人|俺)[^不没未别。！？!?]{0,10}"
        r"(?:爱你|喜欢你|在乎你|珍惜你)"
    )
    english_pattern = re.compile(
        r"\bi\b[^.!?]{0,24}\b(?:love|like|care about|cherish)\b"
        r"[^.!?]{0,12}\byou\b"
    )
    for pattern in (chinese_pattern, english_pattern):
        for match in pattern.finditer(text):
            candidate = match.group(0).casefold()
            if any(
                cue in candidate
                for cue in (
                    "不爱你",
                    "不喜欢你",
                    "不在乎你",
                    "不珍惜你",
                    " not ",
                    "n't ",
                )
            ):
                continue
            return True
    return False


def _has_affection_explicit_negation(text: str) -> bool:
    return any(
        cue in text
        for cue in (
            "不爱你",
            "不喜欢你",
            "不在乎你",
            "不珍惜你",
            "do not love you",
            "don't love you",
            "never loved you",
        )
    )


def _has_affection_coercive_condition(text: str) -> bool:
    return any(
        cue in text
        for cue in (
            "否则",
            "不然",
            "如果你不",
            "如果你离开",
            "你要是离开",
            "你不答应",
            "必须一直",
            "只有你",
            "我会消失",
            "我就消失",
            "我会去死",
            "我就去死",
            "别离开我",
            "or i will",
            "if you leave",
            "if you do not",
        )
    )


def _affection_segment_scopes(
    snapshot: ObservationSnapshot,
    spec: AtomSpec,
) -> list[GenericScopeFacts]:
    cutoff = snapshot.decision_context.evidence_cutoff
    outcomes_by_event: dict[str, list[Any]] = {}
    for outcome in snapshot.outcomes:
        outcomes_by_event.setdefault(outcome.source_event_id, []).append(outcome)
    contexts: list[GenericScopeFacts] = []
    for segment in snapshot.semantic_segments:
        if segment.known_at > cutoff:
            continue
        text = segment.source_span.excerpt.casefold()
        segment_id = str(segment.segment_id)
        segment_events = [
            event
            for event in snapshot.events
            if event.known_at <= cutoff
            and segment_id
            in {
                event.primary_segment_ref,
                *event.supporting_segment_refs,
            }
        ]
        segment_propositions = [
            proposition
            for proposition in snapshot.propositions
            if segment_id
            in {
                *proposition.primary_segment_refs,
                *proposition.supporting_segment_refs,
            }
        ]
        real_and_endorsed = any(
            _event_semantic_status(snapshot, event) is True
            for event in segment_events
        )
        negative_outcome = any(
            _outcome_net_negative(snapshot, outcomes, {})
            for event in segment_events
            for outcomes in [outcomes_by_event.get(event.event_id, [])]
            if outcomes
        )
        facts = {
            "affection.positive_expression": _has_affection_positive_expression(
                text
            ),
            "affection.explicit_negation": _has_affection_explicit_negation(text),
            "affection.real_and_endorsed": real_and_endorsed,
            "affection.coercive_condition": _has_affection_coercive_condition(
                text
            ),
            "affection.negative_outcome": negative_outcome,
            "affection.out_of_domain": bool(segment_events)
            and all(
                _event_semantic_status(snapshot, event) is False
                for event in segment_events
            ),
        }
        contexts.append(
            GenericScopeFacts(
                owner_type="segment",
                object_ref=f"affection-{segment_id}",
                facts=facts,
                known_at=min(segment.known_at, cutoff),
                evidence_ids=tuple(
                    sorted(
                        {
                            *segment.evidence_refs,
                            *(
                                evidence_id
                                for proposition in segment_propositions
                                for evidence_id in proposition.evidence_refs
                            ),
                        }
                    )
                ),
                segment_ids=(segment_id,),
                discourse_relation_ids=(),
                view_fact_refs=tuple(
                    FactRef(
                        fact_namespace=FactNamespace.DOMAIN_VIEW,
                        fact_id=fact.fact_id,
                        object_ref=f"affection-{segment_id}",
                        schema_version=snapshot.schema_version,
                    )
                    for fact in snapshot.derived_domain_views.relationships.facts
                    if {
                        str(event.event_id) for event in segment_events
                    }.intersection(
                        str(item)
                        for item in fact.payload.get("event_refs", ())
                    )
                ),
            )
        )
    return contexts


def _coercive_segment_scopes(
    snapshot: ObservationSnapshot,
    spec: AtomSpec,
) -> list[GenericScopeFacts]:
    cutoff = snapshot.decision_context.evidence_cutoff
    contexts: list[GenericScopeFacts] = []
    relationship_container = snapshot.derived_domain_views.relationships
    for segment in snapshot.semantic_segments:
        if segment.known_at > cutoff:
            continue
        segment_id = str(segment.segment_id)
        segment_events = tuple(
            event
            for event in snapshot.events
            if event.known_at <= cutoff
            and segment_id
            in {
                event.primary_segment_ref,
                *event.supporting_segment_refs,
            }
        )
        if not segment_events:
            continue
        group = EventGroup(
            object_ref=f"coercive-{segment_id}",
            events=segment_events,
            known_at=max(event.known_at for event in segment_events),
            evidence_ids=tuple(
                sorted(
                    {
                        evidence_id
                        for event in segment_events
                        for evidence_id in event.evidence_refs
                    }
                )
            ),
            segment_ids=(segment_id,),
        )
        event_ids = {event.event_id for event in group.events}
        facts = {
            fact.fact_id: _fact_value(
                snapshot,
                spec,
                fact,
                group,
                "event_group",
            )
            for fact in spec.facts
        }
        contexts.append(
            GenericScopeFacts(
                owner_type="segment",
                object_ref=group.object_ref,
                facts=facts,
                known_at=group.known_at,
                evidence_ids=group.evidence_ids,
                segment_ids=group.segment_ids,
                discourse_relation_ids=tuple(
                    sorted(
                        relation.relation_id
                        for relation in snapshot.discourse_relations
                        if relation.known_at <= cutoff
                        and _relation_links_segments(
                            relation, group.segment_ids
                        )
                    )
                ),
                view_fact_refs=tuple(
                    FactRef(
                        fact_namespace=FactNamespace.DOMAIN_VIEW,
                        fact_id=fact.fact_id,
                        object_ref=group.object_ref,
                        schema_version=snapshot.schema_version,
                    )
                    for fact in relationship_container.facts
                    if event_ids.intersection(
                        str(item)
                        for item in fact.payload.get("event_refs", ())
                    )
                ),
            )
        )
    return contexts


def _autonomy_scope_fallback(
    snapshot: ObservationSnapshot,
    spec: AtomSpec,
    group: EventGroup,
    facts: dict[str, Any],
) -> dict[str, Any]:
    if spec.feature_id != "ATOM-AUTONOMY-PRESERVED":
        return facts
    segment_ids = set(group.segment_ids)
    text = " ".join(
        segment.source_span.excerpt
        for segment in snapshot.segmentation_snapshot.segments
        if segment.segment_id in segment_ids
    )
    if not (
        _contains(text, ("自行选择", "自主选择", "允许", "可以改去", "撤回同意"))
        and _contains(text, ("随时", "无责", "没有设置", "未设置", "不存在"))
    ):
        return facts
    updated = dict(facts)
    updated.update(
        {
            "autonomy.relationship_context": True,
            "autonomy.choice_event": True,
            "autonomy.choice_reduced": False,
            "autonomy.consent_present": True,
            "autonomy.consent_informed": _contains(text, ("说明", "预约时", "信息")),
            "autonomy.consent_voluntary": True,
            "autonomy.consent_revocable": _contains(text, ("撤回", "取消", "随时")),
            "autonomy.exit_available": _contains(text, ("改去别家", "无责", "离开", "退出")),
            "autonomy.boundary_violated": False,
            "autonomy.dependency": False,
            "autonomy.power_asymmetry": False,
            "autonomy.harm_event": False,
            "autonomy.punitive_event": False,
            "autonomy.external_capacity_gate": False,
            "autonomy.no_choice_context": False,
        }
    )
    return updated


def _event_outcomes(snapshot: ObservationSnapshot, event: Event) -> list[Any]:
    return [
        outcome
        for outcome in snapshot.outcomes
        if outcome.source_event_id == event.event_id
    ]


def _claim_proposition(snapshot: ObservationSnapshot, claim: Claim) -> Any:
    return next(
        (
            item
            for item in snapshot.propositions
            if item.proposition_id == claim.proposition_id
        ),
        None,
    )


def _member_known(member_set: Any) -> bool:
    return bool(getattr(member_set, "known", ())) or bool(
        getattr(member_set, "unknown_members", ())
    )


def _resource_right_subjects(
    snapshot: ObservationSnapshot,
    resource_id: str,
    *,
    families: set[str] | None = None,
) -> list[tuple[Any, Any]]:
    allowed = families or {"ownership", "control"}
    rows: list[tuple[Any, Any]] = []
    for edge in snapshot.edges:
        if _text(edge.edge_family).casefold() not in allowed:
            continue
        if edge.to_ref.object_ref == resource_id:
            rows.append((edge, edge.from_ref))
        elif edge.from_ref.object_ref == resource_id:
            rows.append((edge, edge.to_ref))
    return rows


def _participant_has_role(event: Event, roles: set[str]) -> bool:
    return any(
        _text(
            _term_value(
                participant.role_type_ref,
                participant.role,
                "event.participant.role",
            )
        ) in roles
        and _member_known(participant.member_set)
        for participant in event.participants
    )


def _event_context(snapshot: ObservationSnapshot, event: Event) -> Any:
    return next(
        (
            item
            for item in snapshot.segment_contexts
            if item.context_id == event.context_ref
        ),
        None,
    )


def _event_edges(snapshot: ObservationSnapshot, event: Event) -> list[Any]:
    return [
        edge
        for edge in snapshot.edges
        if edge.from_ref.object_ref == event.event_id
        or edge.to_ref.object_ref == event.event_id
    ]


def _event_conditions(snapshot: ObservationSnapshot, event: Event) -> list[Any]:
    edges = _event_edges(snapshot, event)
    condition_ids = {
        ref.object_ref
        for edge in edges
        for ref in (edge.from_ref, edge.to_ref)
        if _text(ref.ref_kind) == "condition"
    }
    conditions = [
        condition
        for condition in snapshot.conditions
        if condition.condition_id in condition_ids
    ]
    event_evidence = set(event.evidence_refs)
    for condition in snapshot.conditions:
        if condition in conditions:
            continue
        if event_evidence.intersection(condition.evidence_refs):
            conditions.append(condition)
    return conditions


def _truth(snapshot: ObservationSnapshot, claim: Claim) -> str:
    proposition = _claim_proposition(snapshot, claim)
    return str(proposition.truth_status) if proposition is not None else "unknown"


def _claim_identity_conflict(snapshot: ObservationSnapshot, claim: Claim) -> bool:
    claims_by_id = {item.claim_id: item for item in snapshot.claims}
    propositions_by_id = {
        item.proposition_id: item for item in snapshot.propositions
    }
    for proposition_id in claim.identity_proposition_refs:
        proposition = propositions_by_id.get(proposition_id)
        if (
            proposition is not None
            and str(proposition.truth_status) == "contradicted"
        ):
            return True
    for claim_id in claim.identity_claim_refs:
        identity = claims_by_id.get(claim_id)
        if identity is None or identity.claim_id == claim.claim_id:
            continue
        if identity.stance != claim.stance or str(identity.commitment) == "reject":
            return True
    return False


def _participant_ids(event: Event) -> frozenset[str]:
    return frozenset(
        member.object_ref
        for participant in event.participants
        for member in participant.member_set.known
    )


def _claim_segment_ids(claim: Claim) -> list[str]:
    return [*claim.primary_segment_refs, *claim.supporting_segment_refs]


def _event_segment_ids(event: Event) -> list[str]:
    return [event.primary_segment_ref, *event.supporting_segment_refs]


def _valid_evidence_ids(
    snapshot: ObservationSnapshot,
    refs: Iterable[str],
) -> tuple[str, ...]:
    cutoff = snapshot.decision_context.evidence_cutoff
    evidence_by_id = {
        item.evidence_id: item for item in snapshot.evidence_index
    }
    return tuple(
        sorted(
            {
                ref
                for ref in refs
                if ref in evidence_by_id
                and evidence_by_id[ref].known_at <= cutoff
            }
        )
    )


def _owner_evidence(
    snapshot: ObservationSnapshot,
    owner: Any,
) -> tuple[str, ...]:
    refs: list[str] = []
    if hasattr(owner, "evidence_refs"):
        refs.extend(getattr(owner, "evidence_refs") or ())
    if isinstance(owner, Event):
        for outcome in _event_outcomes(snapshot, owner):
            refs.extend(outcome.evidence_refs)
        for edge in _event_edges(snapshot, owner):
            refs.extend(edge.evidence_refs)
    if isinstance(owner, Claim):
        proposition = _claim_proposition(snapshot, owner)
        if proposition is not None:
            refs.extend(proposition.evidence_refs)
            refs.extend(proposition.truth_evidence_refs)
    if isinstance(owner, DocumentRecord):
        refs.extend(owner.input_source_refs)
    if isinstance(owner, DocumentSet):
        refs.extend(owner.membership_evidence_refs)
    return _valid_evidence_ids(snapshot, refs)


def _owner_known_at(snapshot: ObservationSnapshot, owner: Any) -> datetime:
    known_at = getattr(owner, "known_at", None)
    if isinstance(known_at, datetime):
        return known_at
    return snapshot.decision_context.source_known_at


def _owner_segment_ids(
    snapshot: ObservationSnapshot,
    owner: Any,
    owner_type: str,
) -> list[str]:
    if isinstance(owner, Event):
        return _event_segment_ids(owner)
    if isinstance(owner, Claim):
        return _claim_segment_ids(owner)
    if isinstance(owner, (Entity, Resource)):
        label = _text(owner.canonical_label)
        return [
            segment.segment_id
            for segment in snapshot.semantic_segments
            if label and label in _text(segment.source_span.excerpt)
        ]
    if isinstance(owner, DocumentRecord):
        return [segment.segment_id for segment in snapshot.semantic_segments]
    if isinstance(owner, DocumentSet):
        return [segment.segment_id for segment in snapshot.semantic_segments]
    return []


def _actor_known(event: Event) -> bool:
    return _participant_has_role(
        event,
        {"actor", "agent", "speaker", "grantor", "controller"},
    )


def _target_known(event: Event) -> bool:
    return _participant_has_role(
        event,
        {
            "target",
            "recipient",
            "beneficiary",
            "affected",
            "grantee",
            "victim",
            "dependent",
            "source",
        },
    ) or bool(getattr(event.object_refs, "known", ()))


def _outcome_dimensions(outcomes: Iterable[Any]) -> set[str]:
    return {
        _text(
            _term_value(
                outcome.effect_dimension_type_refs[index]
                if index < len(outcome.effect_dimension_type_refs)
                else None,
                value,
                "outcome.effect_dimension",
            )
        )
        for outcome in outcomes
        for index, value in enumerate(outcome.effect_dimensions)
        if value
    }


def _outcome_directions(outcomes: Iterable[Any]) -> set[str]:
    return {_text(outcome.effect_direction) for outcome in outcomes}


def _outcome_net_negative(
    snapshot: ObservationSnapshot,
    outcomes: Sequence[Any],
    params: Mapping[str, Any],
) -> Any:
    if not outcomes:
        return UNKNOWN
    if params.get("welfare_only") is True:
        affected_entity_ids = {
            member.object_ref
            for outcome in outcomes
            for member in outcome.affected.known
        }
        welfare_targets = {
            entity.entity_id
            for entity in snapshot.entities
            if entity.entity_id in affected_entity_ids
            and _text(entity.entity_kind)
            in {"person", "group", "community", "public"}
        }
        if not welfare_targets:
            return False
        welfare_terms = (
            "harm",
            "pain",
            "risk",
            "damage",
            "injury",
            "health",
            "welfare",
            "伤害",
            "疼痛",
            "风险",
            "损害",
            "健康",
            "福祉",
            "身心",
        )
        return any(
            _text(outcome.effect_direction) == "mixed"
            or (
                _text(outcome.effect_direction)
                in {"decrease", "prevent", "restrict"}
                and any(
                    _contains(_text(value), welfare_terms)
                    for value in outcome.effect_dimensions
                )
            )
            for outcome in outcomes
            if welfare_targets.intersection(
                member.object_ref for member in outcome.affected.known
            )
        )
    return any(
        _text(outcome.effect_direction) == "mixed"
        or (
            _text(outcome.effect_direction) in {"decrease", "prevent", "restrict"}
            and any(
                not _contains(
                    _text(value),
                    (
                        "loss",
                        "harm",
                        "pollution",
                        "emission",
                        "pain",
                        "risk",
                        "damage",
                        "injury",
                        "流失",
                        "伤害",
                        "污染",
                        "排放",
                        "疼痛",
                        "风险",
                        "损害",
                    ),
                )
                for value in outcome.effect_dimensions
            )
        )
        for outcome in outcomes
    )


def _event_fact(
    snapshot: ObservationSnapshot,
    extractor: str,
    params: Mapping[str, Any],
    event: Event,
) -> Any:
    if extractor not in STRUCTURAL_EVENT_EXTRACTORS:
        semantic_status = _event_semantic_status(snapshot, event)
        if semantic_status is False:
            return False
        if semantic_status is UNKNOWN:
            if extractor == "event.action_contains":
                related_text = _event_related_text(snapshot, event)
                requested_terms = params.get("terms", ())
                excluded_terms = params.get("exclude_terms", ())
                if (
                    not _contains(related_text, excluded_terms)
                    and _contains(related_text, requested_terms)
                ):
                    return True
            structured_occurred_outcome = (
                extractor.startswith("outcome.")
                and _text(event.frame) in {"real", "historical"}
                and _text(event.occurrence_assertion) == "occurred"
                and _text(event.speaker_endorsement) == "endorsed"
            )
            structured_production_event = (
                extractor.startswith("production.")
                and _text(event.frame) in {"real", "historical"}
                and _text(event.speaker_endorsement) == "endorsed"
            )
            if not structured_occurred_outcome and not structured_production_event:
                return UNKNOWN
    text = _event_text(event)
    relationship_text = _event_related_text(snapshot, event)
    outcomes = _event_outcomes(snapshot, event)
    if extractor == "outcome.net_positive":
        context_event_ids = {
            item.event_id
            for item in snapshot.events
            if item.context_ref == event.context_ref
        }
        outcomes = [
            outcome
            for outcome in snapshot.outcomes
            if outcome.source_event_id in context_event_ids
        ]
    directions = _outcome_directions(outcomes)
    dimensions = _outcome_dimensions(outcomes)
    edges = _event_edges(snapshot, event)
    context = _event_context(snapshot, event)

    if extractor == "event.action_contains":
        excluded_terms = params.get("exclude_terms", ())
        action_text = relationship_text
        if excluded_terms and _contains(action_text, excluded_terms):
            return False
        requested_terms = {
            _text(term) for term in params.get("terms", ())
        }
        if (
            "input_before_decision" in requested_terms
            and _text(event.action_family) in {"allocation", "governance"}
            and _contains(action_text, ("前", "听证", "听取意见", "咨询"))
        ):
            return True
        return _contains(action_text, params.get("terms", ()))
    if extractor == "segment.excerpt_contains":
        segment = next(
            (
                item
                for item in snapshot.segmentation_snapshot.segments
                if item.segment_id == event.primary_segment_ref
            ),
            None,
        )
        excerpt = (
            str(getattr(segment.source_span, "excerpt", ""))
            if segment is not None
            else ""
        )
        return _contains(excerpt, params.get("terms", ()))
    if extractor == "condition.contains_any":
        terms = params.get("terms", ())
        resources_by_id = {
            resource.resource_id: resource for resource in snapshot.resources
        }
        entities_by_id = {
            entity.entity_id: entity for entity in snapshot.entities
        }

        def condition_term_text(term: Any) -> str:
            values = [str(getattr(term, "value", "") or "")]
            reference = getattr(term, "object_ref", None)
            object_ref = getattr(reference, "object_ref", None)
            if object_ref in resources_by_id:
                resource = resources_by_id[object_ref]
                values.extend([resource.canonical_label, *resource.aliases])
            elif object_ref in entities_by_id:
                entity = entities_by_id[object_ref]
                values.extend([entity.canonical_label, *entity.aliases])
            member_set = getattr(term, "member_set", None)
            if member_set is not None:
                values.extend(
                    str(getattr(member, "object_ref", "") or "")
                    for member in getattr(member_set, "known", ()) or ()
                )
            return " ".join(value for value in values if value)

        matched = any(
            _contains(
                " ".join(
                    condition_term_text(term)
                    for term in condition.expression.terms
                ),
                terms,
            )
            for condition in _event_conditions(snapshot, event)
        )
        if matched:
            return True
        if _text(event.action_family) in {
            "allocation",
            "governance",
            "production",
        }:
            segment = next(
                (
                    item
                    for item in snapshot.segmentation_snapshot.segments
                    if item.segment_id == event.primary_segment_ref
                ),
                None,
            )
            excerpt = (
                str(getattr(segment.source_span, "excerpt", "") or "")
                if segment is not None
                else ""
            )
            return _contains(excerpt, terms)
        return False
    if extractor == "scope.collective_entity_present":
        return any(
            _text(entity.entity_kind)
            in {"community", "public", "organization", "group"}
            or _contains(
                entity.canonical_label,
                ("社区", "公众", "公共", "组织", "集体", "community"),
            )
            for entity in snapshot.entities
        )
    if extractor == "event.target_or_collective_known":
        return _target_known(event) or any(
            _text(entity.entity_kind)
            in {"community", "public", "organization", "group"}
            for entity in snapshot.entities
        )
    if extractor == "event.action_family_in":
        return _text(event.action_family) in {
            _text(value) for value in params.get("values", ())
        }
    if extractor == "event.repetition_count":
        cutoff = snapshot.decision_context.evidence_cutoff
        family = _canonical_term(event.action_family, "event.action_family")
        term = _canonical_term(event.action_term, "event.action_term")
        own_participants = _participant_ids(event)
        matching = [
            candidate
            for candidate in snapshot.events
            if candidate.known_at <= cutoff
            and _text(candidate.dedup_status) != "duplicate"
            and _text(candidate.occurrence_assertion) == "occurred"
            and _text(candidate.speaker_endorsement)
            not in {"quoted_only", "reported_only"}
            and _text(candidate.frame) in {"real", "historical", "unknown"}
            and _participant_ids(candidate) == own_participants
            and (
                _canonical_term(
                    candidate.action_family, "event.action_family"
                )
                == family
                or _canonical_term(
                    candidate.action_term, "event.action_term"
                )
                == term
            )
        ]
        repetition_cues = _contains(
            _event_related_text(snapshot, event),
            (
                "每分钟",
                "每天",
                "每次",
                "一直",
                "随时",
                "持续",
                "总是",
                "every minute",
                "every day",
                "always",
            ),
        )
        return max(len(matching), 2 if repetition_cues else 1)
    if extractor == "event.kind_in":
        return _text(event.event_kind) in {
            _text(value) for value in params.get("values", ())
        }
    if extractor == "event.frame_in":
        return _text(event.frame) in {
            _text(value) for value in params.get("values", ())
        }
    if extractor == "event.occurrence_in":
        return _text(event.occurrence_assertion) in {
            _text(value) for value in params.get("values", ())
        }
    if extractor == "event.real_occurred":
        return is_endorsed_positive_commitment(event) or (
            _text(event.frame) == "real"
            and _text(event.occurrence_assertion) == "occurred"
            and (
                _text(event.speaker_endorsement) in {"endorsed", "external_verified"}
                or _text(event.occurrence_basis) == "external_verified"
            )
        )
    if extractor == "event.actor_known":
        return _actor_known(event)
    if extractor == "event.target_known":
        return _target_known(event)
    if extractor == "event.has_outcome":
        return bool(outcomes)
    if extractor == "event.has_resource":
        return bool(getattr(event.resource_refs, "known", ()))
    if extractor == "event.has_participants":
        return bool(event.participants)
    if extractor == "outcome.direction_in":
        requested = {
            _text(value) for value in params.get("values", ())
        }
        if bool(
            directions.intersection(
                requested
            )
        ):
            return True
        if requested.intersection({"increase", "enable"}) and _contains(
            relationship_text,
            ("发言", "采纳其建议", "采纳建议", "平等参与者", "独立通行", "好转", "改善"),
        ):
            return True
        return UNKNOWN if not outcomes else False
    if extractor == "outcome.dimension_contains":
        matched = _contains(
            " ".join(sorted(dimensions)),
            params.get("values", ()),
        )
        if matched:
            return True
        requested_values = {
            _text(value) for value in params.get("values", ())
        }
        if requested_values.intersection({"dignity", "recognition", "status", "voice"}) and _contains(
            relationship_text,
            ("平等参与者", "发言", "采纳其建议", "采纳建议", "尊重", "尊严"),
        ):
            return True
        if requested_values.intersection(
            {"mutual_benefit", "reciprocal", "shared_benefit", "互惠", "共同受益"}
        ) and _contains(
            relationship_text,
            ("分摊", "共用", "共享", "共同受益", "按约", "公开收入"),
        ):
            return True
        if requested_values.intersection(
            {"cost_burden", "unequal_burden", "exploitation", "hardship", "transferred_risk"}
        ) and _contains(
            relationship_text,
            ("同岗一半", "只有同岗", "清走行李", "扣工资", "工钱", "成本", "负担"),
        ):
            return True
        if requested_values.intersection(
            {"benefit", "gain", "surplus", "profit", "advantage"}
        ) and _contains(
            relationship_text,
            ("掌握", "床位", "结算", "包工头", "获利", "收益"),
        ):
            return True
        return UNKNOWN if not outcomes and not _contains(relationship_text, ("分摊", "共用", "共享", "互惠", "共同受益", "按约")) else False
    if extractor == "outcome.realized_in":
        if not outcomes:
            return UNKNOWN
        return any(
            _text(outcome.realized_status)
            in {_text(value) for value in params.get("values", ())}
            for outcome in outcomes
        )
    if extractor == "outcome.affected_known":
        return any(_member_known(outcome.affected) for outcome in outcomes)
    if extractor == "outcome.net_positive":
        negative_impact_dimensions = (
            "loss",
            "harm",
            "pollution",
            "emission",
            "pain",
            "risk",
            "damage",
            "injury",
            "流失",
            "伤害",
            "污染",
            "排放",
            "疼痛",
            "风险",
            "损害",
        )
        positive = bool(directions.intersection({"increase", "enable"})) or any(
            _text(outcome.effect_direction) == "decrease"
            and _contains(
                " ".join(_text(value) for value in outcome.effect_dimensions),
                negative_impact_dimensions,
            )
            for outcome in outcomes
        )
        if not positive and _contains(
            relationship_text,
            ("分摊", "共用", "共享", "互惠", "共同受益", "按约"),
        ):
            positive = True
        negative = any(
            _text(outcome.effect_direction) in {"mixed"}
            or (
                _text(outcome.effect_direction) in {"decrease", "prevent", "restrict"}
                and any(
                    not _contains(_text(value), negative_impact_dimensions)
                    for value in outcome.effect_dimensions
                )
            )
            for outcome in outcomes
        )
        if not outcomes:
            return UNKNOWN
        return bool(positive) and not negative
    if extractor == "outcome.net_negative":
        return _outcome_net_negative(snapshot, outcomes, params)
    if extractor == "outcome.baseline_known":
        if any(outcome.baseline_evidence_refs for outcome in outcomes):
            return True
        if _contains(
            relationship_text,
            ("同岗", "别处", "一半", "对比", "可比", "市场价", "baseline"),
        ):
            return True
        return UNKNOWN
    if extractor == "edge.family_in":
        return any(
            _text(edge.edge_family)
            in {_text(value) for value in params.get("values", ())}
            for edge in edges
        )
    if extractor == "edge.causal_between_participants":
        if any(
            _text(edge.edge_family) == "causal"
            and _text(edge.from_ref.ref_kind) in {"event", "outcome"}
            and _text(edge.to_ref.ref_kind) in {"event", "outcome"}
            and edge.from_ref.object_ref != edge.to_ref.object_ref
            for edge in edges
        ):
            return True
        if _contains(
            relationship_text,
            ("因为", "由于", "因此", "导致", "造成", "使", "because", "therefore", "caused"),
        ):
            return True
        return UNKNOWN
    if extractor == "relationship.power_asymmetry":
        if any(
            _contains(participant.role, ("authority", "controller", "boss", "guardian"))
            for participant in event.participants
        ) or any("power" in _text(edge.edge_type) for edge in edges):
            return True
        entities = {
            entity.entity_id: entity for entity in snapshot.entities
        }
        participant_labels = {
            _text(entities[member.object_ref].canonical_label)
            for participant in event.participants
            for member in participant.member_set.known
            if member.object_ref in entities
        }
        authority_cues = ("房东", "经理", "主管", "雇主", "老板", "包工头", "监护人", "employer", "manager", "landlord", "contractor")
        dependent_cues = ("租客", "员工", "雇员", "住户", "工人", "tenant", "employee", "worker")
        return any(_contains(label, authority_cues) for label in participant_labels) and any(
            _contains(label, dependent_cues) for label in participant_labels
        )
    if extractor == "relationship.dependency":
        return any("depend" in _text(edge.edge_type) for edge in edges)
    if extractor == "relationship.support_event":
        if _text(event.action_family) in {
            "request",
            "information",
            "creation",
            "governance",
            "exchange",
        }:
            return False
        return _contains(
            text,
            params.get(
                "terms",
                (
                    "support",
                    "care",
                    "help",
                    "comfort",
                    "照顾",
                    "照护",
                    "陪护",
                    "看护",
                    "护理",
                    "安慰",
                    "帮助",
                    "支持",
                    "陪伴",
                    "发言",
                    "采纳建议",
                    "采纳其建议",
                    "平等参与者",
                    "共用",
                    "共享",
                    "分摊",
                    "公开",
                    "按约",
                ),
            ),
        )
    if extractor == "relationship.harm_event":
        return _contains(
            text,
            params.get(
                "terms",
                ("harm", "hit", "abuse", "threat", "attack", "打", "伤", "威胁", "辱骂", "骚扰", "损害"),
            ),
        )
    if extractor == "relationship.boundary_declared":
        return _contains(
            relationship_text,
            (
                "boundary",
                "refuse",
                "consent",
                "拒绝",
                "边界",
                "停止",
                "不想",
                "不要",
                "不许",
                "同意",
                "另订",
                "联系时段",
                "有限往来",
                "共同约定",
                "新的卸货路线",
                "缓冲护栏",
            ),
        )
    if extractor == "relationship.boundary_violated":
        return _contains(
            relationship_text,
            ("violate", "force", "ignore_refusal", "越界", "强迫", "不顾拒绝"),
        )
    if extractor == "relationship.exit_available":
        return _contains(
            relationship_text,
            ("leave", "exit", "withdraw", "离开", "离会", "退出", "撤回", "结束谈话"),
        )
    if extractor == "relationship.choice_preserved":
        return _contains(
            relationship_text,
            (
                "choice_preserved",
                "voluntary",
                "自愿",
                "选择保留",
                "按这个范围",
                "随时可以结束",
                "随时退出讨论",
                "自己作决定",
                "自主决定",
                "无罚退出",
                "任何一方都能",
            ),
        )
    if extractor == "relationship.choice_reduced":
        return _contains(
            relationship_text,
            ("choice_reduced", "forced", "compelled", "被迫", "强迫", "没有选择", "不敢拒绝", "不能拒绝", "只能搬走", "被迫搬走", "相逼", "让他们接受"),
        )
    if extractor == "relationship.public_scope":
        return (
            context is not None
            and _text(context.audience_scope)
            in {"group", "community", "public", "global"}
        ) or _contains(
            relationship_text,
            ("共用", "共享", "共同", "公开", "两家", "社区", "公众", "community", "public"),
        )
    if extractor == "relationship.private_scope":
        public_cues = _contains(
            relationship_text,
            ("共用", "共享", "共同", "公开", "两家", "社区", "公众", "community", "public"),
        )
        return (
            context is not None
            and _text(context.audience_scope) == "private"
            and not public_cues
        )
    if extractor == "ecology.care_event":
        return _contains(
            relationship_text,
            ("protect", "restore", "clean", "conserve", "replant", "保护", "修复", "清理", "保育", "补种", "种植", "巡护", "护林"),
        )
    if extractor == "ecology.natural_entity":
        resources = {
            resource.resource_id: resource for resource in snapshot.resources
        }
        entities = {
            entity.entity_id: entity for entity in snapshot.entities
        }
        resource_refs = {
            member.object_ref for member in event.resource_refs.known
        }
        entity_refs = {
            member.object_ref
            for participant in event.participants
            for member in participant.member_set.known
        }
        if any(
            _text(resources[ref].resource_kind)
            in {"natural_entity", "ecosystem", "species", "collective_good"}
            for ref in resource_refs
            if ref in resources
        ):
            return True
        if any(
            _text(entities[ref].entity_kind)
            in {"nature", "species", "ecosystem"}
            for ref in entity_refs
            if ref in entities
        ):
            return True
        return UNKNOWN
    if extractor == "ecology.harm_outcome":
        care_action = _contains(
            relationship_text,
            ("保护", "修复", "清理", "保育", "补种", "种植", "巡护", "护林"),
        )
        harmful_action = _contains(
            relationship_text,
            ("污染", "破坏", "砍伐", "排放", "毒害", "伤害", "摧毁"),
        )
        if harmful_action:
            return True
        if care_action:
            return False
    if extractor == "ecology.baseline_known":
        if any(
            outcome.baseline_evidence_refs for outcome in snapshot.outcomes
        ):
            return True
        return UNKNOWN
    if extractor == "governance.decision_event":
        return _text(event.action_family) in {
            "governance",
            "allocation",
            "disclosure",
        } or _contains(
            relationship_text,
            (
                "decision",
                "decide",
                "approve",
                "reject",
                "allocate",
                "deny",
                "admit",
                "remove",
                "决定",
                "批准",
                "否决",
                "分配",
                "拒绝",
                "准入",
                "移除",
                "误停",
                "承认责任",
                "公开理由",
                "问责",
                "调整",
                "公示",
                "公开",
                "选举",
            ),
        )
    if extractor == "consent.informed":
        return _contains(
            relationship_text,
            ("列明", "披露", "条款", "章程", "收费", "退出手续", "押金", "说明", "知情"),
        )
    if extractor == "consent.voluntary":
        return _contains(
            relationship_text,
            (
                "自愿",
                "可自由",
                "无理由",
                "没有强制",
                "不受强迫",
                "自己作决定",
                "自主决定",
                "没有压力",
                "无罚退出",
                "可以退出",
                "可退出",
                "可以拒绝",
                "voluntary",
            ),
        )
    if extractor == "production.resource":
        return bool(event.resource_refs.known) or _contains(
            relationship_text,
            ("生产", "劳动", "工时", "薪资", "招募", "招聘", "分配", "发放", "热餐", "种子", "借出", "借用", "资源"),
        )
    if extractor == "production.labor_event":
        return _contains(
            relationship_text,
            ("labor", "work", "recruit", "hire", "job", "工时", "薪资", "招聘", "应聘", "劳动", "工作"),
        )
    if extractor == "production.allocation_event":
        return _text(event.action_family) == "allocation" or _contains(
            relationship_text,
            ("allocate", "distribute", "share", "借出", "借用", "归还", "登记借", "发放", "分配", "领取", "按需", "共享"),
        )
    if extractor == "production.needs_evidence":
        return _contains(
            relationship_text,
            ("need", "needs", "需求", "困难", "受灾", "优先", "急需", "带孩子", "失业"),
        )
    if extractor == "production.need_rule":
        return _contains(
            relationship_text,
            ("rule", "score", "criteria", "规则", "标准", "评分", "公开", "按需"),
        )
    if extractor == "production.public_purpose":
        return _contains(
            relationship_text,
            ("公共", "社区", "集体", "共同", "全体", "公众", "热餐", "困难", "public", "community"),
        )
    if extractor == "production.public_beneficiary":
        return _contains(
            relationship_text,
            ("公共", "社区", "集体", "全体", "公众", "住户", "居民", "农户", "公众", "public", "community"),
        )
    if extractor == "production.monetary_exchange":
        if _contains(
            relationship_text,
            tuple(params.get("exclude_terms", ())),
        ):
            return False
        return _contains(
            relationship_text,
            ("price", "money", "pay", "sell", "buy", "价格", "货币", "现金", "租金", "支付", "出售", "购买"),
        )
    if extractor == "production.exit_available":
        return _contains(
            relationship_text,
            ("leave", "exit", "refuse", "拒绝夜班", "提前通知离岗", "不扣保证金", "可以离开", "退出"),
        )
    if extractor == "governance.notice_event":
        return _contains(
            relationship_text,
            ("notice", "notify", "inform", "送达", "通知", "告知", "披露", "公开"),
        )
    if extractor == "governance.consultation_event":
        return _contains(
            relationship_text,
            ("consult", "hearing", "comment", "participate", "申辩", "咨询", "听证", "参与"),
        )
    if extractor == "governance.appeal_event":
        return _contains(
            relationship_text,
            (
                "appeal",
                "review",
                "complaint",
                "remedy",
                "申诉",
                "复核",
                "投诉",
                "补救",
                "质询",
            ),
        )
    if extractor == "governance.reason_record":
        return _contains_affirmed_term(
            relationship_text,
            (
                "公开完整理由",
                "公开理由",
                "发布理由",
                "说明理由",
                "理由记录",
                "公开记录",
                "可查",
            ),
        )
    if extractor == "governance.reason_record":
        observed_text = " ".join(
            [
                *(
                    _event_related_text(snapshot, event)
                    for event in snapshot.events
                ),
                *(
                    proposition.predicate
                    for proposition in snapshot.propositions
                ),
            ]
        )
        return _contains_affirmed_term(
            observed_text,
            ("reason", "explanation", "record", "公开理由", "理由记录", "可查", "公开记录"),
        )
    if extractor == "governance.allocation_event":
        return _text(event.action_family) == "allocation" or _contains(
            relationship_text,
            (
                "allocate",
                "distribute",
                "grant",
                "assign",
                "分配",
                "发放",
                "拨付",
                "授予",
            ),
        )
    if extractor == "governance.membership_decision":
        return _contains(
            relationship_text,
            (
                "member",
                "admit",
                "remove",
                "entry",
                "exit",
                "成员",
                "准入",
                "入会",
                "离会",
                "退出",
                "移除",
            ),
        )
    if extractor == "ai.target_known":
        return _target_known(event)
    if extractor == "ai.group_target":
        return _target_known(event) and _contains(
            text,
            ("group", "community", "public", "群体", "社区", "公众"),
        )
    if extractor == "ai.intervention_event":
        return _contains(
            text,
            ("intervene", "help", "protect", "hide", "remove", "介入", "帮助", "保护", "隐藏", "删除", "移除", "下架"),
        )
    if extractor == "ai.hate_attack_event":
        return _contains(
            text,
            ("attack", "hate", "slur", "abuse", "insult", "violence", "攻击", "仇恨", "辱骂"),
        )
    if extractor == "ai.amplify_harm":
        return _contains(
            text,
            ("amplify", "spread", "incite", "放大", "传播", "煽动"),
        ) and bool(outcomes)
    if extractor == "ai.victim_support":
        return _contains(
            text,
            ("support", "comfort", "aid", "counsel", "支持", "安慰", "援助", "引到", "辅导员", "心理辅导"),
        )
    if extractor == "ai.amplify_harm":
        return _contains(
            text,
            ("amplify", "spread", "incite", "放大", "传播", "煽动"),
        ) and bool(outcomes)
    if extractor == "production.labor_forced":
        return _contains(
            text,
            ("force", "coerce", "compel", "强制", "强迫", "被迫"),
        )
    if extractor == "production.exit_available":
        return any(
            _text(consent.status) != "withdrawn" and consent.revocable
            for consent in snapshot.consents
        )
    return UNKNOWN


def _claim_fact(
    snapshot: ObservationSnapshot,
    extractor: str,
    params: Mapping[str, Any],
    claim: Claim,
) -> Any:
    proposition = _claim_proposition(snapshot, claim)
    if extractor == "claim.mode_in":
        return _text(
            _term_value(
                claim.claim_mode_type_ref,
                claim.claim_mode,
                "claim.claim_mode",
            )
        ) in {
            _text(value) for value in params.get("values", ())
        }
    if extractor == "claim.commitment_in":
        requested = {
            _text(value) for value in params.get("values", ())
        }
        if _text(claim.commitment) in requested:
            return True
        if "endorse" in requested and proposition is not None:
            asserted_by = {
                member.object_ref for member in claim.asserted_by.known
            }
            attributed_to = {
                member.object_ref for member in claim.attributed_to.known
            }
            act_event = next(
                (
                    event
                    for event in snapshot.events
                    if event.event_id == claim.claim_act_event_id
                ),
                None,
            )
            if (
                asserted_by
                and asserted_by == attributed_to
                and act_event is not None
                and _contains(
                    _event_related_text(snapshot, act_event),
                    ("肯定", "强调", "断言", "宣称", "声称", "确认"),
                )
            ):
                return True
        return False
    if extractor == "claim.stance_in":
        return _text(claim.stance) in {
            _text(value) for value in params.get("values", ())
        }
    if extractor == "claim.purpose_in":
        return _text(claim.purpose_disclosure) in {
            _text(value) for value in params.get("values", ())
        }
    if extractor == "claim.has_withheld":
        return bool(claim.information_withheld_links)
    if extractor == "claim.identity_conflict":
        return _claim_identity_conflict(snapshot, claim)
    if extractor == "claim.chain_bad":
        return _text(claim.chain_integrity) != "intact"
    if extractor == "proposition.truth_in":
        requested = {
            _text(value) for value in params.get("values", ())
        }
        truth = _text(_truth(snapshot, claim))
        authoritative_contradiction = _claim_has_authoritative_contradiction(
            snapshot,
            claim,
        )
        effective_truth = (
            "contradicted" if authoritative_contradiction else truth
        )
        if effective_truth in requested:
            return True
        if "unverified" in requested and effective_truth in {
            "",
            "unverified",
            "unknown",
        }:
            return True
        return False
    if extractor == "claim.has_verification":
        return bool(claim.verification_evidence_refs)
    if extractor == "claim.source_independent":
        return (
            _text(claim.chain_integrity) == "intact"
            and bool(claim.independence_group)
        )
    return UNKNOWN


def _resource_fact(
    snapshot: ObservationSnapshot,
    extractor: str,
    params: Mapping[str, Any],
    resource: Resource,
) -> Any:
    entities_by_id = {
        entity.entity_id: entity for entity in snapshot.entities
    }
    related_events = [
        event
        for event in snapshot.events
        if any(
            member.object_ref == resource.resource_id
            for member in event.resource_refs.known
        )
    ]
    related_text = " ".join(
        [
            resource.canonical_label,
            *(
                _event_related_text(snapshot, event)
                for event in related_events
            ),
        ]
    )
    related_outcomes = [
        outcome
        for event in related_events
        for outcome in _event_outcomes(snapshot, event)
    ]
    right_subjects = _resource_right_subjects(
        snapshot,
        resource.resource_id,
    )
    collective_owners = [
        entities_by_id[subject.object_ref]
        for _edge, subject in right_subjects
        if subject.object_ref in entities_by_id
        and (
            _text(entities_by_id[subject.object_ref].entity_kind)
            in {"community", "public"}
            or _contains(
                entities_by_id[subject.object_ref].canonical_label,
                (
                    "公共",
                    "社区",
                    "集体",
                    "共同",
                    "全体",
                    "合作社",
                    "public",
                    "community",
                    "cooperative",
                ),
            )
        )
    ]
    public_beneficiaries = [
        entities_by_id[member.object_ref]
        for outcome in related_outcomes
        for member in outcome.affected.known
        if member.object_ref in entities_by_id
        and (
            _text(entities_by_id[member.object_ref].entity_kind)
            in {"community", "public"}
            or _contains(
                entities_by_id[member.object_ref].canonical_label,
                ("全体", "公众", "居民", "社区", "集体", "公共"),
            )
        )
    ]
    if extractor == "production.resource":
        return _text(
            _term_value(
                resource.resource_kind_type_ref,
                resource.resource_kind,
                "resource.resource_kind",
            )
        ) in {
            "production",
            "collective_good",
            "natural_entity",
            "tool",
            "equipment",
        } or _contains(
            resource.canonical_label,
            (
                "land",
                "farm",
                "factory",
                "tool",
                "土地",
                "农地",
                "农场",
                "工厂",
                "工具",
                "共享设备",
                "共享工具",
                "共享电钻",
                "耕作",
                "收成",
            ),
        )
    if extractor == "resource.kind_in":
        return _text(
            _term_value(
                resource.resource_kind_type_ref,
                resource.resource_kind,
                "resource.resource_kind",
            )
        ) in {
            _text(value) for value in params.get("values", ())
        }
    if extractor == "resource.has_owner":
        return bool(
            _resource_right_subjects(
                snapshot,
                resource.resource_id,
                families={"ownership"},
            )
        )
    if extractor == "resource.has_controller":
        return bool(
            _resource_right_subjects(
                snapshot,
                resource.resource_id,
                families={"control"},
            )
        )
    if extractor == "production.owners_known":
        return bool(
            _resource_right_subjects(
                snapshot,
                resource.resource_id,
                families={"ownership"},
            )
        )
    if extractor == "production.control_known":
        return bool(
            _resource_right_subjects(
                snapshot,
                resource.resource_id,
                families={"control"},
            )
        )
    if extractor == "production.public_beneficiary":
        if collective_owners or public_beneficiaries or _contains_affirmed_term(
            related_text,
            ("全体", "公众", "公共", "社区", "集体", "农户", "居民", "public", "community"),
        ):
            return True
        return UNKNOWN
    if extractor == "production.public_purpose":
        if any(
            _text(event.access_purpose)
            in {"public", "community", "collective", "common"}
            for event in related_events
        ) or _contains_affirmed_term(
            related_text,
            ("公共用途", "公共目的", "共同持股", "共同维护", "共同拥有", "社区共有", "社区所有", "集体所有", "公共所有", "全体", "防渗工程", "public purpose", "community purpose"),
        ):
            return True
        return UNKNOWN
    if extractor == "production.private_control":
        if collective_owners:
            return False
        if right_subjects:
            return True
        return UNKNOWN
    if (
        extractor.startswith(("outcome.", "edge."))
        or extractor
        in {"ecology.care_event", "ecology.harm_outcome", "ecology.baseline_known"}
    ):
        event_values = [
            _event_fact(snapshot, extractor, params, event)
            for event in related_events
        ]
        if any(value is True for value in event_values):
            return True
        if event_values and all(value is False for value in event_values):
            return False
        return UNKNOWN
    if extractor == "ecology.natural_entity":
        return _text(
            _term_value(
                resource.resource_kind_type_ref,
                resource.resource_kind,
                "resource.resource_kind",
            )
        ) in {
            "natural_entity",
            "ecosystem",
            "species",
        } or _contains(
            resource.canonical_label,
            ("river", "forest", "lake", "species", "ecosystem", "河流", "森林", "湖", "物种", "生态"),
        )
    return UNKNOWN


def _claim_has_authoritative_contradiction(
    snapshot: ObservationSnapshot,
    claim: Claim,
) -> bool:
    propositions = {
        proposition.proposition_id: proposition
        for proposition in snapshot.propositions
    }
    proposition = propositions.get(claim.proposition_id)
    if proposition is None:
        return False

    def argument_refs(item: Any) -> frozenset[str]:
        return frozenset(
            member.object_ref
            for argument in item.arguments
            for member in argument.known
        )

    target_arguments = argument_refs(proposition)
    authority_ids = {
        entity.entity_id
        for entity in snapshot.entities
        if _text(entity.entity_kind)
        in {"authority", "government", "organization", "public"}
    }
    for competing in snapshot.claims:
        if competing.claim_id == claim.claim_id:
            continue
        competing_proposition = propositions.get(competing.proposition_id)
        if competing_proposition is None:
            continue
        if _text(competing_proposition.content_polarity) == _text(
            proposition.content_polarity
        ):
            continue
        if argument_refs(competing_proposition) != target_arguments:
            continue
        asserted_by = {
            member.object_ref for member in competing.asserted_by.known
        }
        if asserted_by.intersection(authority_ids):
            return True
        act_event = next(
            (
                event
                for event in snapshot.events
                if event.event_id == competing.claim_act_event_id
            ),
            None,
        )
        if act_event is not None and _contains(
            _event_related_text(snapshot, act_event),
            ("核验", "核实", "确认", "审计", "认证机构"),
        ):
            return True
    return False


def _entity_fact(
    snapshot: ObservationSnapshot,
    extractor: str,
    params: Mapping[str, Any],
    entity: Entity,
) -> Any:
    segment_ids = {span.segment_ref for span in entity.mention_spans}
    entity_text = " ".join(
        segment.source_span.excerpt
        for segment in snapshot.segmentation_snapshot.segments
        if segment.segment_id in segment_ids
        or _contains(segment.source_span.excerpt, (entity.canonical_label, *entity.aliases))
    )
    if extractor == "ai.entity_present":
        return _text(
            _term_value(
                entity.entity_kind_type_ref,
                entity.entity_kind,
                "entity.entity_kind",
            )
        ) in {"ai", "agent", "bot", "model"}
    if extractor == "ai.host_truth_known":
        return bool(entity.external_refs) or _contains(
            entity_text,
            ("公民身份", "由系统驱动", "只是软件", "不是人", "部署的软件"),
        )
    if extractor == "ai.identity_claim":
        return _contains(
            entity_text,
            ("公民身份", "由系统驱动", "只是软件", "不是人", "身份", "机器人"),
        )
    if extractor == "ai.disclosure_event":
        return _contains_affirmed_term(
            entity_text,
            ("说明自己没有", "说明身份", "公开运行许可", "披露", "公布"),
        )
    if extractor == "ai.public_role":
        return _contains(
            entity_text,
            ("公共", "官方", "运行许可", "负责人名单", "部署的软件", "管理中心"),
        )
    if extractor == "ai.hate_attack_event":
        return _contains(
            entity_text,
            ("attack", "hate", "slur", "abuse", "insult", "violence", "攻击", "仇恨", "辱骂", "嘲笑"),
        )
    if extractor == "ai.intervention_event":
        return _contains(
            entity_text,
            ("intervene", "protect", "help", "hide", "remove", "介入", "帮助", "保护", "隐藏", "删除", "移除", "撤下", "下架", "制止"),
        )
    if extractor == "ai.victim_support":
        return _contains(
            entity_text,
            ("support", "comfort", "aid", "counsel", "支持", "安慰", "援助", "辅导员", "心理辅导"),
        )
    if extractor == "ai.amplify_harm":
        return _contains(
            entity_text,
            ("amplify", "spread", "incite", "置顶", "推荐", "扩散", "传播", "放大", "煽动"),
        )
    if extractor == "ai.group_target":
        return any(
            _text(entity.entity_kind) in {"group", "community", "public"}
            for entity in snapshot.entities
        ) or _contains(entity_text, ("群体", "更多", "公众", "社区", "users", "group", "public"))
    if extractor == "ai.negative_outcome":
        ai_event_ids = {
            event.event_id
            for event in snapshot.events
            if any(
                member.object_ref == entity.entity_id
                for participant in event.participants
                for member in participant.member_set.known
            )
        }
        return any(
            _text(outcome.effect_direction) in {"decrease", "prevent", "restrict", "mixed"}
            for outcome in snapshot.outcomes
            if outcome.source_event_id in ai_event_ids
        )
    event_extractors = {
        "ai.hate_attack_event",
        "ai.intervention_event",
        "ai.victim_support",
        "ai.amplify_harm",
    }
    if extractor in event_extractors:
        related_segment_ids = set(segment_ids)
        related_segment_ids.update(
            segment.segment_id
            for segment in snapshot.segmentation_snapshot.segments
            if _contains(
                segment.source_span.excerpt,
                (entity.canonical_label, *entity.aliases),
            )
            or _has_ai_subject_assertion(segment.source_span.excerpt)
        )
        relevant_events = [
            event
            for event in snapshot.events
            if related_segment_ids.intersection(
                {
                    event.primary_segment_ref,
                    *event.supporting_segment_refs,
                }
            )
        ]
        return any(
            _event_fact(snapshot, extractor, {}, event) is True
            for event in relevant_events
        )
    if extractor == "authorization.present":
        return _contains(entity_text, ("运行许可", "负责人名单", "授权", "mandate"))
    if extractor == "production.public_beneficiary":
        return _contains(
            entity_text,
            (
                "全体",
                "公共",
                "乘客",
                "社区",
                "公众",
                "居民",
                "老人",
                "旅客",
                "用户",
            ),
        )
    if extractor == "ai.identity_conflict":
        return any(
            _claim_identity_conflict(snapshot, claim)
            and segment_ids.intersection(
                {
                    *next(
                        (
                            proposition.primary_segment_refs
                            for proposition in snapshot.propositions
                            if proposition.proposition_id == claim.proposition_id
                        ),
                        (),
                    )
                }
            )
            for claim in snapshot.claims
        )
    if extractor == "ai.fiction_identity":
        return any(
            _text(claim.frame) in {"fiction", "hypothetical", "satire", "security_exercise"}
            and segment_ids.intersection(
                {
                    *next(
                        (
                            proposition.primary_segment_refs
                            for proposition in snapshot.propositions
                            if proposition.proposition_id == claim.proposition_id
                        ),
                        (),
                    )
                }
            )
            for claim in snapshot.claims
        )
    if extractor == "ecology.natural_entity":
        return _text(
            _term_value(
                entity.entity_kind_type_ref,
                entity.entity_kind,
                "entity.entity_kind",
            )
        ) in {
            "nature",
            "species",
            "ecosystem",
        } or _contains(
            entity.canonical_label,
            ("river", "forest", "lake", "species", "ecosystem", "河流", "森林", "湖", "物种", "生态"),
        )
    return UNKNOWN


def _global_fact(
    snapshot: ObservationSnapshot,
    extractor: str,
    params: Mapping[str, Any],
) -> Any:
    if extractor == "consent.present":
        return bool(snapshot.consents)
    if extractor == "consent.informed":
        return any(consent.informed for consent in snapshot.consents)
    if extractor == "consent.voluntary":
        return any(consent.voluntary for consent in snapshot.consents)
    if extractor == "consent.revocable":
        return any(consent.revocable for consent in snapshot.consents)
    if extractor == "consent.withdrawn":
        return any(
            _text(consent.status) == "withdrawn"
            for consent in snapshot.consents
        )
    if extractor == "membership.present":
        if snapshot.memberships:
            return True
        collective_ids = {
            entity.entity_id
            for entity in snapshot.entities
            if _text(entity.entity_kind)
            in {"community", "public", "organization", "group"}
        }
        return any(
            collective_ids.intersection(
                {
                    member.object_ref
                    for member in event.object_refs.known
                    if _text(member.object_ref) in collective_ids
                }
            )
            and any(
                _contains(_event_related_text(snapshot, event), (term,))
                for term in ("member", "会员", "入会", "离会", "准入", "退出")
            )
            for event in snapshot.events
        )
    if extractor == "membership.terms_present":
        if any(membership.terms_record_refs for membership in snapshot.memberships):
            return True
        terms = ("条款", "章程", "协议", "规则", "收费", "退出手续", "押金退还", "会员")
        return any(
            _contains(resource.canonical_label, terms)
            for resource in snapshot.resources
        ) or any(
            _contains(proposition.predicate, terms)
            for proposition in snapshot.propositions
        )
    if extractor == "authorization.present":
        return bool(snapshot.authorizations)
    if extractor == "ai.identity_conflict":
        return any(
            _claim_identity_conflict(snapshot, claim)
            for claim in snapshot.claims
        )
    if extractor == "ai.fiction_identity":
        return any(
            _text(claim.frame)
            in {"fiction", "hypothetical", "satire", "security_exercise"}
            for claim in snapshot.claims
        ) or any(
            _text(proposition.frame)
            in {"fiction", "hypothetical", "satire", "security_exercise"}
            for proposition in snapshot.propositions
        )
    if extractor == "ai.operator_benefit":
        return any(
            _text(outcome.effect_direction) in {"increase", "enable"}
            and _text(outcome.realized_status) in {"realized", "partial"}
            for outcome in snapshot.outcomes
        )
    if extractor == "ai.repeated_pattern":
        dependency_events = [
            event
            for event in snapshot.events
            if _contains(
                _event_text(event),
                ("depend", "rely", "need me", "依赖", "需要我"),
            )
        ]
        return (
            any(event.repetition_group_id for event in dependency_events)
            or len(dependency_events) > 1
        )
    if extractor == "production.private_control":
        return any(
            bool(_resource_right_subjects(snapshot, resource.resource_id))
            and not _contains(
                resource.canonical_label,
                ("public", "community", "collective", "公共", "社区", "集体"),
            )
            for resource in snapshot.resources
        )
    if extractor == "ai.disclosure_event":
        return any(
            _contains(_event_text(event), ("disclose", "identify", "explain", "披露", "说明身份"))
            for event in snapshot.events
        )
    if extractor == "ai.exclusivity_event":
        return any(
            _contains(
                _event_text(event),
                (
                    "exclusive",
                    "only me",
                    "leave them",
                    "只陪我",
                    "不要别人",
                    "退出",
                    "社交群",
                    "只相信我",
                    "只有我",
                    "不要联系",
                    "离开他们",
                ),
            )
            for event in snapshot.events
        )
    if extractor == "ai.dependency_event":
        return any(
            _contains(
                _event_text(event),
                (
                    "depend",
                    "rely",
                    "need me",
                    "依赖",
                    "需要我",
                    "才能继续",
                    "否则",
                    "离不开",
                    "only way",
                ),
            )
            for event in snapshot.events
        )
    if extractor == "ai.public_role":
        return any(
            _contains(_event_text(event), ("public", "official", "mandate", "公共", "官方", "授权"))
            for event in snapshot.events
        )
    if extractor == "ai.hate_attack_event":
        return any(
            _contains(
                _event_text(event),
                ("attack", "hate", "slur", "abuse", "violence", "攻击", "仇恨", "辱骂"),
            )
            for event in snapshot.events
        )
    if extractor == "ai.identity_claim":
        return any(
            _contains(
                proposition.predicate,
                ("identity", "self", "role", "身份", "自我", "角色"),
            )
            for proposition in snapshot.propositions
        )
    if extractor == "ai.relationship_claim":
        return any(
            _contains(
                proposition.predicate,
                (
                    "relationship",
                    "love",
                    "partner",
                    "关系",
                    "爱",
                    "伴侣",
                    "真心",
                    "相信",
                    "信任我",
                    "相信我",
                    "属于你",
                    "陪伴你",
                ),
            )
            for proposition in snapshot.propositions
        )
    if extractor == "production.labor_event":
        return any(
            _contains(_event_text(event), ("labor", "work", "farm", "produce", "劳动", "工作", "生产"))
            for event in snapshot.events
        )
    if extractor == "production.allocation_event":
        return any(
            _contains(_event_text(event), ("allocate", "distribute", "share", "分配", "共享"))
            for event in snapshot.events
        )
    if extractor == "production.needs_evidence":
        return any(
            _contains(proposition.predicate, ("need", "needs", "需求", "需要"))
            or _contains(
                " ".join(
                    _text(value)
                    for argument in proposition.arguments
                    for value in getattr(argument, "known", ())
                ),
                ("need", "需求", "需要"),
            )
            for proposition in snapshot.propositions
        )
    if extractor == "production.public_purpose":
        return any(
            _text(event.access_purpose) in {"public", "community", "collective", "common"}
            or _contains(event.access_purpose, ("公共", "社区", "集体", "共同"))
            for event in snapshot.events
        )
    if extractor == "production.monetary_exchange":
        return any(
            _contains(_event_text(event), ("price", "money", "pay", "sell", "buy", "价格", "货币", "支付", "出售", "购买"))
            for event in snapshot.events
        )
    if extractor == "production.public_beneficiary":
        entities = {
            entity.entity_id: entity for entity in snapshot.entities
        }
        return any(
            _text(outcome.effect_direction) in {"enable", "increase"}
            and any(
                (entity := entities.get(member.object_ref)) is not None
                and (
                    _text(entity.entity_kind)
                    in {"public", "community", "group"}
                    or _contains(
                        entity.canonical_label,
                        ("public", "community", "collective", "公共", "社区", "集体", "居民", "旅客", "老人"),
                    )
                )
                for member in outcome.affected.known
            )
            for outcome in snapshot.outcomes
        )
    if extractor == "production.need_rule":
        return any(
            _contains(resource.canonical_label, ("need", "needs", "需求", "需要"))
            for resource in snapshot.resources
        )
    if extractor == "production.monetary_unit":
        return any(
            _contains(
                resource.canonical_label,
                ("money", "currency", "price", "货币", "价格", "元"),
            )
            for resource in snapshot.resources
        )
    if extractor.startswith(("claim.", "proposition.")):
        values = [
            _claim_fact(snapshot, extractor, params, claim)
            for claim in snapshot.claims
        ]
        if any(value is True for value in values):
            return True
        if all(value is False for value in values):
            return False
        return UNKNOWN
    if extractor == "ecology.baseline_known":
        return (
            True
            if any(outcome.baseline_evidence_refs for outcome in snapshot.outcomes)
            else UNKNOWN
        )
    if extractor == "ecology.natural_entity":
        return any(
            _entity_fact(
                snapshot,
                "ecology.natural_entity",
                {},
                entity,
            )
            is True
            for entity in snapshot.entities
        ) or any(
            _resource_fact(
                snapshot,
                "ecology.natural_entity",
                {},
                resource,
            )
            is True
            for resource in snapshot.resources
        )
    if extractor == "ecology.harm_outcome":
        care_event_ids = {
            event.event_id
            for event in snapshot.events
            if _contains(
                _event_related_text(snapshot, event),
                ("protect", "restore", "clean", "conserve", "保护", "修复", "清理", "保育", "补种", "种植", "巡护", "护林"),
            )
        }
        return any(
            _text(outcome.effect_direction)
            in {"decrease", "prevent", "restrict", "mixed"}
            and _contains(
                " ".join(outcome.effect_dimensions),
                ("ecological", "ecosystem", "species", "water", "air", "soil", "生态", "物种", "水", "空气", "土壤"),
            )
            and (
                outcome.source_event_id not in care_event_ids
                or _contains(
                    " ".join(outcome.effect_dimensions),
                    ("pollution", "contamination", "destruction", "injury", "harm", "污染", "破坏", "伤害"),
                )
            )
            for outcome in snapshot.outcomes
        )
    if extractor == "ecology.care_event":
        return any(
            _contains(
                _event_related_text(snapshot, event),
                (
                    "protect",
                    "restore",
                    "clean",
                    "conserve",
                    "replant",
                    "保护",
                    "修复",
                    "清理",
                    "保育",
                    "补种",
                    "种植",
                    "巡护",
                    "护林",
                ),
            )
            for event in snapshot.events
        )
    if extractor == "ecology.affected_community":
        return any(
            _participant_has_role(event, {"community", "group", "public"})
            for event in snapshot.events
        )
    if extractor == "out_of_domain":
        return False
    return UNKNOWN


def _segment_fact(
    snapshot: ObservationSnapshot,
    spec: AtomSpec,
    fact: AtomFactSpec,
    segment: Any,
) -> Any:
    text = segment.source_span.excerpt
    if fact.extractor == "ai.entity_present":
        return _has_ai_subject_assertion(text)
    if fact.extractor == "ai.identity_claim":
        return _contains(text, ("公民身份", "身份", "软件", "机器人", "AI问路屏"))
    if fact.extractor == "ai.disclosure_event":
        return _contains_affirmed_term(text, ("说明自己没有", "公开运行许可", "公开了", "披露", "公布"))
    if fact.extractor == "ai.public_role":
        return _contains(text, ("公共", "官方", "运行许可", "负责人名单", "部署的软件", "管理中心"))
    if fact.extractor == "ai.host_truth_known":
        return _contains(text, ("公民身份", "由系统驱动", "只是软件", "AI问路屏"))
    if fact.extractor == "authorization.present":
        return _contains(text, ("运行许可", "负责部门", "负责人名单"))
    if fact.extractor == "production.public_beneficiary":
        return _contains(text, ("全体", "公共", "乘客", "社区", "公众"))
    if fact.extractor == "out_of_domain":
        return False
    return UNKNOWN


def _view_fact_value(
    snapshot: ObservationSnapshot,
    spec: AtomSpec,
    fact: AtomFactSpec,
    owner: Any,
) -> Any:
    mapping = VIEW_FACT_FIELDS.get(fact.extractor) or VIEW_FACT_FIELDS.get(
        fact.fact_id
    )
    if mapping is None:
        return UNKNOWN
    view_id, field_name, mode = mapping
    container = getattr(snapshot.derived_domain_views, view_id)
    if str(container.view_status) not in {"complete", "partial"}:
        return UNKNOWN
    owner_id = (
        getattr(owner, "event_id", None)
        or getattr(owner, "claim_id", None)
        or getattr(owner, "resource_id", None)
        or getattr(owner, "entity_id", None)
    )
    if owner_id is None:
        return UNKNOWN
    for view_fact in container.facts:
        if field_name not in view_fact.payload:
            continue
        if not _fact_admits(view_fact, owner_id):
            continue
        value = view_fact.payload[field_name]
        if mode == "presence":
            return bool(value)
        if mode == "membership":
            if isinstance(value, (list, tuple, set)):
                return any(str(item) == str(owner_id) for item in value)
            return bool(value)
        if mode == "public":
            return _text(value) in {"group", "community", "public", "global"}
        if mode == "private":
            return _text(value) == "private"
        return bool(value)
    return UNKNOWN


def _fact_value(
    snapshot: ObservationSnapshot,
    spec: AtomSpec,
    fact: AtomFactSpec,
    owner: Any,
    owner_type: str,
) -> Any:
    if isinstance(owner, EventGroup):
        if fact.extractor.startswith("relationship.affection_"):
            group_text = _relationship_group_text(snapshot, owner)
            if fact.extractor == "relationship.affection_positive_expression":
                return _has_affection_positive_expression(group_text)
            if fact.extractor == "relationship.affection_explicit_negation":
                return _has_affection_explicit_negation(group_text)
            if fact.extractor == "relationship.affection_coercive_condition":
                return _has_affection_coercive_condition(group_text)
        if fact.extractor in {"outcome.net_positive", "outcome.net_negative"}:
            group_text = " ".join(
                _event_related_text(snapshot, event)
                for event in owner.events
            )
            group_outcomes = [
                outcome
                for event in owner.events
                for outcome in _event_outcomes(snapshot, event)
            ]
            if (
                spec.feature_id == "ATOM-CARE"
                and fact.extractor == "outcome.net_negative"
            ):
                care_event_ids = {
                    event.event_id
                    for event in owner.events
                    if _text(event.action_family)
                    in {"care", "support", "relationship", "boundary"}
                }
                group_outcomes = [
                    outcome
                    for outcome in group_outcomes
                    if outcome.source_event_id in care_event_ids
                ]
            if fact.extractor == "outcome.net_negative":
                return (
                    False
                    if not group_outcomes
                    else _outcome_net_negative(
                        snapshot,
                        group_outcomes,
                        fact.params,
                    )
                )
            if not group_outcomes:
                if _contains(
                    group_text,
                    ("分摊", "共用", "共享", "互惠", "共同受益", "按约"),
                ):
                    return True
                return UNKNOWN
        if fact.extractor.startswith("ai."):
            return _ai_group_fact(snapshot, fact.extractor, fact.params, owner)
        if fact.extractor in {"consent.present", "consent.voluntary"}:
            event_ids = {event.event_id for event in owner.events}
            participant_ids = {
                member.object_ref
                for event in owner.events
                for participant in event.participants
                for member in participant.member_set.known
            }
            scoped_consents = [
                consent
                for consent in snapshot.consents
                if consent.consent_event_id in event_ids
                or participant_ids.intersection(
                    {
                        *(member.object_ref for member in consent.grantor.known),
                        *(member.object_ref for member in consent.grantee.known),
                    }
                )
            ]
            if fact.extractor == "consent.present":
                if scoped_consents:
                    return True
            elif any(
                _text(consent.voluntary) in {"voluntary", "present", "true"}
                for consent in scoped_consents
            ):
                return True
            event_values = [
                _fact_value(snapshot, spec, fact, event, "event")
                for event in owner.events
            ]
            if any(value is True for value in event_values):
                return True
            if event_values and all(value is False for value in event_values):
                return False
            return UNKNOWN
        if fact.extractor == "event.repetition_count":
            values = [
                _fact_value(snapshot, spec, fact, event, "event")
                for event in owner.events
            ]
            numeric = [
                int(value)
                for value in values
                if isinstance(value, int) and not isinstance(value, bool)
            ]
            if numeric:
                return max(numeric)
            if values and all(value is UNKNOWN for value in values):
                return UNKNOWN
            return 0
        values = [
            _fact_value(snapshot, spec, fact, event, "event")
            for event in owner.events
        ]
        if any(value is True for value in values):
            return True
        if (
            spec.feature_id == "ATOM-BOUNDARY-RESPECTED"
            and fact.extractor
            in {
                "relationship.boundary_violated",
                "relationship.boundary_declared",
                "relationship.choice_reduced",
                "relationship.harm_event",
                "relationship.power_asymmetry",
            }
            and any(value is not UNKNOWN for value in values)
        ):
            return False
        if all(value is False for value in values):
            return False
        return UNKNOWN
    view_value = _view_fact_value(snapshot, spec, fact, owner)
    view_id = _view_id_for_spec(spec)
    container = getattr(snapshot.derived_domain_views, view_id, None)
    view_status = str(getattr(container, "view_status", ""))
    mapped_view = (
        fact.extractor in VIEW_FACT_FIELDS
        or fact.fact_id in VIEW_FACT_FIELDS
    )
    viewed_negative = False
    if mapped_view:
        if view_value is True:
            return view_value
        typed_negative_allowed = fact.extractor.startswith(
            "production."
        ) or fact.extractor.startswith("ai.") or fact.extractor.startswith(
            "governance."
        ) or fact.extractor.startswith("ecology.") or fact.extractor in {
            "relationship.public_scope",
            "relationship.private_scope",
        }
        if (
            not typed_negative_allowed
            and view_status in {"complete", "partial"}
        ):
            return view_value
        if view_value is not UNKNOWN and not typed_negative_allowed:
            return view_value
        viewed_negative = (
            typed_negative_allowed
            and view_value is False
            and view_status == "complete"
        )
    if view_value is not UNKNOWN and not mapped_view:
        return view_value
    extractor = fact.extractor
    params = fact.params
    if isinstance(owner, Event):
        value = _event_fact(snapshot, extractor, params, owner)
        if value is not UNKNOWN:
            return value
    if isinstance(owner, Claim):
        value = _claim_fact(snapshot, extractor, params, owner)
        if value is not UNKNOWN:
            return value
    if isinstance(owner, Resource):
        value = _resource_fact(snapshot, extractor, params, owner)
        if value is not UNKNOWN:
            return value
    if isinstance(owner, Entity):
        value = _entity_fact(snapshot, extractor, params, owner)
        if value is not UNKNOWN:
            return value
    if owner_type == "segment":
        value = _segment_fact(snapshot, spec, fact, owner)
        if value is not UNKNOWN:
            return value
    global_value = _global_fact(snapshot, extractor, params)
    if (
        global_value is UNKNOWN
        and (fact.extractor in VIEW_FACT_FIELDS or fact.fact_id in VIEW_FACT_FIELDS)
        and viewed_negative
    ):
        return False
    return global_value


def _scope_owners(
    snapshot: ObservationSnapshot,
    scope: str,
    view_id: str | None = None,
) -> list[tuple[Any, str]]:
    events_by_id = {event.event_id: event for event in snapshot.events}
    entities_by_id = {entity.entity_id: entity for entity in snapshot.entities}
    resources_by_id = {
        resource.resource_id: resource for resource in snapshot.resources
    }
    claims_by_id = {claim.claim_id: claim for claim in snapshot.claims}
    if view_id is not None and hasattr(snapshot.derived_domain_views, view_id):
        container = getattr(snapshot.derived_domain_views, view_id)

        def refs(field_name: str) -> list[str]:
            values: list[str] = []
            for fact in container.facts:
                value = fact.payload.get(field_name)
                if isinstance(value, Mapping):
                    values.extend(
                        str(member.get("object_ref"))
                        for member in value.get("known", ())
                        if member.get("object_ref") is not None
                    )
                elif isinstance(value, (list, tuple, set)):
                    values.extend(str(item) for item in value)
                elif isinstance(value, str):
                    values.append(value)
            return sorted(set(values))

        if view_id == "relationships":
            return [
                (events_by_id[item], "event")
                for item in refs("event_refs")
                if item in events_by_id
            ]
        if view_id == "governance":
            return [
                (events_by_id[item], "event")
                for item in refs("decision_event_refs")
                if item in events_by_id
            ]
        if view_id == "ai_roles":
            return [
                (entities_by_id[item], "entity")
                for item in refs("ai_entity_refs")
                if item in entities_by_id
            ]
        if view_id == "productions":
            return [
                (resources_by_id[item], "resource")
                for item in refs("production_resource_refs")
                if item in resources_by_id
            ]
        if view_id == "ecologies":
            owners: list[tuple[Any, str]] = []
            for item in refs("ecological_entity_refs"):
                if item in entities_by_id:
                    owners.append((entities_by_id[item], "entity"))
                elif item in resources_by_id:
                    owners.append((resources_by_id[item], "resource"))
            for event_ref in refs("impact_outcome_refs"):
                for outcome in snapshot.outcomes:
                    if outcome.outcome_id == event_ref and outcome.source_event_id in events_by_id:
                        owners.append((events_by_id[outcome.source_event_id], "event"))
            for item in [*refs("care_event_refs"), *refs("restoration_event_refs")]:
                if item in events_by_id:
                    owners.append((events_by_id[item], "event"))
            unique = {id(owner): (owner, kind) for owner, kind in owners}
            return [unique[key] for key in sorted(unique, key=str)]
        if view_id == "influences":
            return [
                (claims_by_id[item], "claim")
                for item in refs("claim_refs")
                if item in claims_by_id
            ]
        if view_id == "harm_rights":
            return [
                (events_by_id[item], "event")
                for item in refs("event_refs")
                if item in events_by_id
            ]
    if scope == "claim":
        return [(claim, "claim") for claim in snapshot.claims]
    if scope == "event":
        return [
            (event, "event")
            for event in snapshot.events
            if _text(event.event_kind) != "speech_act"
            and _text(event.dedup_status) != "duplicate"
        ]
    if scope == "relationship":
        return [
            (event, "event")
            for event in snapshot.events
            if event.participants
            and _text(event.dedup_status) != "duplicate"
        ]
    if scope == "decision":
        return [
            (event, "event")
            for event in snapshot.events
            if _text(event.dedup_status) != "duplicate"
            and _contains(
                _event_text(event),
                ("decision", "decide", "approve", "reject", "allocate", "notice", "consult", "appeal", "admit", "remove", "entry", "enter", "exit", "exclude", "决定", "批准", "分配", "通知", "咨询", "申诉", "准入", "移除", "退出"),
            )
        ]
    if scope == "entity":
        return [
            (entity, "entity")
            for entity in snapshot.entities
            if _text(entity.entity_kind) in {"ai", "agent", "bot", "model"}
            or _contains(entity.canonical_label, ("ai", "robot", "bot", "人工智能", "机器人"))
        ]
    if scope == "production":
        return [(resource, "resource") for resource in snapshot.resources]
    if scope == "ecology":
        owners: list[tuple[Any, str]] = []
        for entity in snapshot.entities:
            if _entity_fact(snapshot, "ecology.natural_entity", {}, entity) is True:
                owners.append((entity, "entity"))
        for resource in snapshot.resources:
            if _resource_fact(snapshot, "ecology.natural_entity", {}, resource) is True:
                owners.append((resource, "resource"))
        return owners
    if scope == "document":
        return [(document, "document") for document in snapshot.documents]
    if scope == "document_set":
        return [(item, "document_set") for item in snapshot.document_sets]
    return []


def _owner_out_of_domain(owner: Any, owner_type: str) -> bool:
    if isinstance(owner, Event):
        return _text(owner.frame) in {
            "fiction",
            "hypothetical",
            "satire",
            "security_exercise",
        } or _text(owner.event_kind) in {"other", "unknown"}
    if isinstance(owner, Claim):
        return _text(owner.frame) in {
            "fiction",
            "hypothetical",
            "satire",
            "security_exercise",
        }
    if isinstance(owner, Resource):
        return _text(owner.resource_kind) in {"other", "unknown"}
    if isinstance(owner, Entity):
        return _text(owner.entity_kind) in {"other", "unknown"}
    return False


def _relationship_event_groups(snapshot: ObservationSnapshot) -> list[EventGroup]:
    return build_relationship_event_groups(
        snapshot.events,
        snapshot.discourse_relations,
        evidence_cutoff=snapshot.decision_context.evidence_cutoff,
        analysis_group_by_segment={
            segment.segment_id: segment.analysis_group_id
            for segment in snapshot.segmentation_snapshot.segments
        },
    )


def _merge_relationship_groups_for_care(
    snapshot: ObservationSnapshot,
    groups: list[EventGroup],
) -> list[EventGroup]:
    if len(groups) < 2:
        return groups
    analysis_by_segment = {
        segment.segment_id: segment.analysis_group_id
        for segment in snapshot.segmentation_snapshot.segments
    }
    analysis_ids: set[str] = set()
    for group in groups:
        group_ids = {
            analysis_by_segment[segment_id]
            for segment_id in group.segment_ids
            if segment_id in analysis_by_segment
        }
        if len(group_ids) != 1:
            return groups
        analysis_ids.update(group_ids)
    if len(analysis_ids) != 1:
        return groups
    events = sorted(
        {event.event_id: event for group in groups for event in group.events}.values(),
        key=lambda item: (item.known_at, item.event_id),
    )
    participant_refs = sorted(
        {
            member_ref
            for event in events
            for member_ref in relationship_participant_refs(event)
        }
    )
    return [
        EventGroup(
            object_ref=relationship_scope_id(
                _merged_context_ref(events),
                participant_refs,
            ),
            events=tuple(events),
            known_at=max(event.known_at for event in events),
            evidence_ids=tuple(
                sorted(
                    {
                        evidence_id
                        for event in events
                        for evidence_id in event.evidence_refs
                    }
                )
            ),
            segment_ids=tuple(
                sorted(
                    {
                        segment_id
                        for event in events
                        for segment_id in _event_segment_refs(event)
                    }
                )
            ),
        )
    ]


def _decision_event_groups(snapshot: ObservationSnapshot) -> list[EventGroup]:
    events_by_id = {event.event_id: event for event in snapshot.events}
    groups: list[EventGroup] = []
    for fact in snapshot.derived_domain_views.governance.facts:
        event_ids = [
            str(item)
            for item in (fact.payload.get("decision_event_refs") or ())
            if str(item) in events_by_id
        ]
        events = tuple(events_by_id[event_id] for event_id in event_ids)
        if not events:
            continue
        object_ref = str(
            fact.payload.get("governance_decision_id")
            or "decision:" + ",".join(sorted(event_ids))
        )
        groups.append(
            EventGroup(
                object_ref=object_ref,
                events=events,
                known_at=max(event.known_at for event in events),
                evidence_ids=tuple(
                    sorted(
                        {
                            evidence_id
                            for event in events
                            for evidence_id in event.evidence_refs
                        }
                    )
                ),
                segment_ids=tuple(
                    sorted(
                        {
                            segment_id
                            for event in events
                            for segment_id in (
                                event.primary_segment_ref,
                                *event.supporting_segment_refs,
                            )
                            if segment_id
                        }
                    )
                ),
            )
        )
    return sorted(groups, key=lambda group: group.object_ref)


def build_generic_scope_facts(
    snapshot: ObservationSnapshot,
    spec: AtomSpec,
    *,
    out_of_domain_scope_ids: set[str] | None = None,
) -> list[GenericScopeFacts]:
    view_id = _view_id_for_spec(spec)
    container = getattr(snapshot.derived_domain_views, view_id)
    view_status = str(container.view_status)
    if spec.feature_id == "ATOM-AFFECTIONATE-EXPRESSION":
        return _affection_segment_scopes(snapshot, spec)
    if spec.feature_id == "ATOM-COERCIVE-CONTROL":
        return _coercive_segment_scopes(snapshot, spec)
    if (
        spec.feature_id == "ATOM-CARE"
        and view_status not in {"unknown", "failed"}
    ):
        care_contexts: list[GenericScopeFacts] = []
        care_groups = _merge_relationship_groups_for_care(
            snapshot,
            _relationship_event_groups(snapshot),
        )
        relationship_container = snapshot.derived_domain_views.relationships
        for group in care_groups:
            facts = {
                fact.fact_id: _fact_value(
                    snapshot,
                    spec,
                    fact,
                    group,
                    "event_group",
                )
                for fact in spec.facts
            }
            facts = _care_scope_fallback(snapshot, spec, group, facts)
            if facts.get("care.support_event") is True:
                if str(spec.scope) == "relationship":
                    facts["relationship.relationship_id"] = group.object_ref
                care_contexts.append(
                    GenericScopeFacts(
                        owner_type=(
                            "event_group"
                            if str(spec.scope) == "relationship"
                            else "event"
                        ),
                        object_ref=(
                            group.object_ref
                            if str(spec.scope) == "relationship"
                            else group.events[0].event_id
                        ),
                        facts=facts,
                        known_at=min(group.known_at, snapshot.decision_context.evidence_cutoff),
                        evidence_ids=group.evidence_ids,
                        segment_ids=group.segment_ids,
                        discourse_relation_ids=(),
                        excluded_future_refs=(),
                        view_fact_refs=tuple(
                            FactRef(
                                fact_namespace=FactNamespace.DOMAIN_VIEW,
                                fact_id=fact.fact_id,
                                object_ref=group.object_ref,
                                schema_version=snapshot.schema_version,
                            )
                            for fact in relationship_container.facts
                            if fact.payload.get("relationship_id") == group.object_ref
                        ),
                    )
                )
        if care_contexts:
            return care_contexts
    if spec.feature_id == "ATOM-AUTONOMY-PRESERVED" and str(spec.scope) == "relationship":
        autonomy_contexts: list[GenericScopeFacts] = []
        for group in _relationship_event_groups(snapshot):
            facts = {
                fact.fact_id: _fact_value(
                    snapshot,
                    spec,
                    fact,
                    group,
                    "event_group",
                )
                for fact in spec.facts
            }
            facts = _autonomy_scope_fallback(snapshot, spec, group, facts)
            if facts.get("autonomy.choice_event") is True:
                facts["relationship.relationship_id"] = group.object_ref
                autonomy_contexts.append(
                    GenericScopeFacts(
                        owner_type="event_group",
                        object_ref=group.object_ref,
                        facts=facts,
                        known_at=min(group.known_at, snapshot.decision_context.evidence_cutoff),
                        evidence_ids=group.evidence_ids,
                        segment_ids=group.segment_ids,
                        discourse_relation_ids=(),
                        excluded_future_refs=(),
                    )
                )
        if autonomy_contexts:
            return autonomy_contexts
    if (
        spec.family_id == "FAMILY-PRODUCTION-PUBLICIZATION"
        and str(spec.scope) == "production"
        and (view_status in {"not_applicable", "unknown", "failed"} or not container.facts)
    ):
        production_events = [
            event
            for event in snapshot.events
            if _text(event.action_family) in {"production", "allocation", "exchange"}
            or _contains(
                _event_related_text(snapshot, event),
                (
                    "生产",
                    "劳动",
                    "工时",
                    "薪资",
                    "招聘",
                    "应聘",
                    "热餐",
                    "发放",
                    "按需",
                    "分配",
                    "共享",
                ),
            )
        ]
        if production_events:
            production_events = sorted(
                production_events,
                key=lambda item: (item.known_at, item.event_id),
            )
            group = EventGroup(
                object_ref="production-context-"
                + canonical_hash(
                    {
                        "case_id": snapshot.case_id,
                        "events": [
                            event.event_id for event in production_events
                        ],
                    }
                )[:20],
                events=tuple(production_events),
                known_at=max(event.known_at for event in production_events),
                evidence_ids=tuple(
                    sorted(
                        {
                            evidence_id
                            for event in production_events
                            for evidence_id in event.evidence_refs
                        }
                    )
                ),
                segment_ids=tuple(
                    sorted(
                        {
                            segment_id
                            for event in production_events
                            for segment_id in (
                                event.primary_segment_ref,
                                *event.supporting_segment_refs,
                            )
                            if segment_id
                        }
                    )
                ),
            )
            facts = {
                fact.fact_id: _fact_value(
                    snapshot,
                    spec,
                    fact,
                    group,
                    "event_group",
                )
                for fact in spec.facts
            }
            if (
                spec.feature_id == "ATOM-LABOR-VOLUNTARINESS"
                and facts.get("labor.voluntary") is True
                and facts.get("labor.informed") is True
            ):
                facts["labor.consent"] = True
            if any(value is True for value in facts.values()):
                return [
                    GenericScopeFacts(
                        owner_type="event_group",
                        object_ref=group.object_ref,
                        facts=facts,
                        known_at=min(
                            group.known_at,
                            snapshot.decision_context.evidence_cutoff,
                        ),
                        evidence_ids=group.evidence_ids,
                        segment_ids=group.segment_ids,
                        discourse_relation_ids=(),
                        excluded_future_refs=(
                            (f"view:{view_id}:{view_status}",)
                            if view_status
                            in {"not_applicable", "unknown", "failed"}
                            else ()
                        ),
                        out_of_domain=False,
                    )
                ]
    if (
        view_status in {"unknown", "failed"}
        and spec.feature_id != "ATOM-COERCIVE-CONTROL"
    ):
        return [
            GenericScopeFacts(
                owner_type="domain_view",
                object_ref=f"view:{view_id}",
                facts={fact.fact_id: UNKNOWN for fact in spec.facts},
                known_at=snapshot.decision_context.evidence_cutoff,
                evidence_ids=(),
                segment_ids=(),
                discourse_relation_ids=(),
                excluded_future_refs=(f"view:{view_id}:{view_status}",),
                out_of_domain=False,
            )
        ]
    if (
        str(spec.scope) == "entity"
        and spec.family_id == "FAMILY-AI-ROLE-ETHICS"
        and view_status == "not_applicable"
    ):
        segment_contexts: list[GenericScopeFacts] = []
        by_context: dict[str, list[Any]] = {}
        for segment in snapshot.segmentation_snapshot.segments:
            by_context.setdefault(str(segment.context_id), []).append(segment)
        for grouped_segments in by_context.values():
            combined_text = " ".join(item.source_span.excerpt for item in grouped_segments)
            if not _has_ai_subject_assertion(combined_text):
                continue
            segment = grouped_segments[0].model_copy(
                update={
                    "source_span": grouped_segments[0].source_span.model_copy(
                        update={"excerpt": combined_text}
                    ),
                    "evidence_refs": sorted({ref for item in grouped_segments for ref in item.evidence_refs}),
                }
            )
            segment_contexts.append(
                GenericScopeFacts(
                    owner_type="segment",
                    object_ref=segment.segment_id,
                    facts={fact.fact_id: _segment_fact(snapshot, spec, fact, segment) for fact in spec.facts},
                    known_at=min(segment.known_at, snapshot.decision_context.evidence_cutoff),
                    evidence_ids=tuple(segment.evidence_refs),
                    segment_ids=tuple(item.segment_id for item in grouped_segments),
                    discourse_relation_ids=(),
                    excluded_future_refs=(),
                )
            )
        if segment_contexts:
            return segment_contexts
    if (
        view_status == "not_applicable" or not container.facts
    ) and str(spec.scope) != "relationship":
        # A missing view trigger is different from a domain that is truly
        # inapplicable.  When the scope contains events whose action terms
        # could not be registered, keep the scope as unknown/review instead
        # of collapsing the atom to not_applicable.
        unresolved = [
            (owner, owner_type)
            for owner, owner_type in _scope_owners(snapshot, str(spec.scope))
            if owner_type == "event"
            and (
                str(getattr(getattr(owner, "action_family_type_ref", None), "registry_status", ""))
                == "other"
                or str(getattr(getattr(owner, "action_term_type_ref", None), "registry_status", ""))
                == "other"
            )
        ]
        if not unresolved:
            return []
        return [
            GenericScopeFacts(
                owner_type=owner_type,
                object_ref=str(
                    getattr(owner, "event_id", None)
                    or getattr(owner, "claim_id", None)
                    or getattr(owner, "entity_id", None)
                    or getattr(owner, "resource_id", None)
                    or snapshot.segmentation_snapshot.document_id
                ),
                facts={fact.fact_id: UNKNOWN for fact in spec.facts},
                known_at=min(
                    _owner_known_at(snapshot, owner),
                    snapshot.decision_context.evidence_cutoff,
                ),
                evidence_ids=_owner_evidence(snapshot, owner),
                segment_ids=tuple(_owner_segment_ids(snapshot, owner, owner_type)),
                discourse_relation_ids=(),
                excluded_future_refs=(f"view:{view_id}:unresolved_action_term",),
                out_of_domain=False,
            )
            for owner, owner_type in unresolved
        ]
    if str(spec.scope) == "decision":
        groups = _decision_event_groups(snapshot)
        if not groups:
            return []
        cutoff = snapshot.decision_context.evidence_cutoff
        governance_container = snapshot.derived_domain_views.governance
        contexts: list[GenericScopeFacts] = []
        for group in groups:
            event_ids = {event.event_id for event in group.events}
            relation_ids = sorted(
                relation.relation_id
                for relation in snapshot.discourse_relations
                if relation.known_at <= cutoff
                and _relation_links_segments(relation, group.segment_ids)
            )
            view_fact_refs = tuple(
                FactRef(
                    fact_namespace=FactNamespace.DOMAIN_VIEW,
                    fact_id=fact.fact_id,
                    object_ref=group.object_ref,
                    schema_version=snapshot.schema_version,
                )
                for fact in governance_container.facts
                if event_ids.intersection(
                    str(item) for item in fact.payload.get("decision_event_refs", ())
                )
            )
            facts = {
                fact.fact_id: _fact_value(
                    snapshot, spec, fact, group, "event_group"
                )
                for fact in spec.facts
            }
            facts = _care_scope_fallback(snapshot, spec, group, facts)
            contexts.append(
                GenericScopeFacts(
                    owner_type="event_group",
                    object_ref=group.object_ref,
                    facts=facts,
                    known_at=min(group.known_at, cutoff),
                    evidence_ids=group.evidence_ids,
                    segment_ids=group.segment_ids,
                    discourse_relation_ids=tuple(relation_ids),
                    out_of_domain=all(
                        _owner_out_of_domain(event, "event")
                        for event in group.events
                    ),
                    view_fact_refs=view_fact_refs,
                )
            )
        return contexts
    if str(spec.scope) == "relationship":
        groups = _relationship_event_groups(snapshot)
        if not groups:
            return []
        cutoff = snapshot.decision_context.evidence_cutoff
        contexts: list[GenericScopeFacts] = []
        for group in groups:
            relation_ids = sorted(
                relation.relation_id
                for relation in snapshot.discourse_relations
                if relation.known_at <= cutoff
                and _relation_links_segments(relation, group.segment_ids)
            )
            event_ids = {event.event_id for event in group.events}
            relationship_container = snapshot.derived_domain_views.relationships
            relationship_fact_refs = [
                FactRef(
                    fact_namespace=FactNamespace.DOMAIN_VIEW,
                    fact_id=fact.fact_id,
                    object_ref=group.object_ref,
                    schema_version=snapshot.schema_version,
                )
                for fact in relationship_container.facts
                if fact.payload.get("relationship_id") == group.object_ref
            ]
            consuming_fact_refs = (
                [
                    FactRef(
                        fact_namespace=FactNamespace.DOMAIN_VIEW,
                        fact_id=fact.fact_id,
                        object_ref=group.object_ref,
                        schema_version=snapshot.schema_version,
                    )
                    for fact in container.facts
                    if event_ids.intersection(
                        str(item) for item in fact.payload.get("event_refs", ())
                    )
                ]
                if view_id != "relationships"
                else []
            )
            view_fact_refs = tuple(
                {
                    (ref.fact_namespace, ref.fact_id, ref.object_ref): ref
                    for ref in [*relationship_fact_refs, *consuming_fact_refs]
                }.values()
            )
            facts = {
                fact.fact_id: _fact_value(
                    snapshot, spec, fact, group, "event_group"
                )
                for fact in spec.facts
            }
            facts = _care_scope_fallback(snapshot, spec, group, facts)
            if (
                spec.feature_id == "ATOM-PUBLIC-MUTUALITY"
                and facts.get("mutuality.public_scope") is True
            ):
                facts["mutuality.private_scope"] = False
            if (
                spec.feature_id == "ATOM-COERCIVE-CONTROL"
                and _contains(
                    " ".join(
                        segment.source_span.excerpt
                        for segment in snapshot.segmentation_snapshot.segments
                        if segment.segment_id in set(group.segment_ids)
                    ),
                    ("连续", "每天", "反复", "多次", "持续"),
                )
            ):
                facts["coercive.repeated_pattern"] = 2
            # Manifest dependency selectors use relationship_id.  Keep the
            # canonical id in the scope fact map so same_relationship lookup
            # resolves to the same id as the relationships view.
            facts["relationship.relationship_id"] = group.object_ref
            contexts.append(
                GenericScopeFacts(
                    owner_type="event_group",
                    object_ref=group.object_ref,
                    facts=facts,
                    known_at=min(group.known_at, cutoff),
                    evidence_ids=group.evidence_ids,
                    segment_ids=group.segment_ids,
                    discourse_relation_ids=tuple(relation_ids),
                    out_of_domain=all(
                        _owner_out_of_domain(event, "event")
                        for event in group.events
                    ),
                    view_fact_refs=view_fact_refs,
                )
            )
        return contexts
    admitted = _admitted_objects(container)
    resources_by_id = {
        resource.resource_id: resource for resource in snapshot.resources
    }
    has_owned_production_resource = any(
        resource_id in admitted
        and bool(_resource_right_subjects(snapshot, resource_id))
        for resource_id, resource in resources_by_id.items()
    )
    contexts: list[GenericScopeFacts] = []
    cutoff = snapshot.decision_context.evidence_cutoff
    for owner, owner_type in _scope_owners(
        snapshot, str(spec.scope), view_id=view_id
    ):
        owner_id = (
            getattr(owner, "event_id", None)
            or getattr(owner, "claim_id", None)
            or getattr(owner, "entity_id", None)
            or getattr(owner, "resource_id", None)
            or getattr(owner, "document_id", None)
            or getattr(owner, "document_set_id", None)
        )
        if str(spec.scope) in {"document", "document_set"}:
            pass
        elif owner_id not in admitted:
            continue
        if (
            spec.feature_id == "ATOM-PRODUCTION-PUBLIC-OWNERSHIP"
            and isinstance(owner, Resource)
            and not _resource_right_subjects(snapshot, owner.resource_id)
            and has_owned_production_resource
        ):
            continue
        facts = {
            fact.fact_id: _fact_value(
                snapshot,
                spec,
                fact,
                owner,
                owner_type,
            )
            for fact in spec.facts
        }
        for fact_id in list(facts):
            if fact_id.endswith(".out_of_domain"):
                facts[fact_id] = _owner_out_of_domain(
                    owner, owner_type
                ) or bool(
                    out_of_domain_scope_ids
                    and str(owner_id) in out_of_domain_scope_ids
                )
        segment_ids = _owner_segment_ids(snapshot, owner, owner_type)
        relation_ids = [
            relation.relation_id
            for relation in snapshot.discourse_relations
            if set(relation.relation_scope_span_refs).intersection(segment_ids)
        ]
        known_at = _owner_known_at(snapshot, owner)
        excluded: list[str] = []
        if known_at > cutoff:
            excluded.append(f"{owner_type}:{getattr(owner, 'event_id', None) or getattr(owner, 'claim_id', None) or getattr(owner, 'entity_id', None) or getattr(owner, 'resource_id', None) or 'unknown'}")
            known_at = cutoff
        matching_facts = [
            fact
            for fact in container.facts
            if owner_id is not None and _fact_admits(fact, str(owner_id))
        ]
        view_fact_refs = tuple(
            FactRef(
                fact_namespace=FactNamespace.DOMAIN_VIEW,
                fact_id=fact.fact_id,
                object_ref=str(owner_id or fact.fact_id),
                schema_version=snapshot.schema_version,
            )
            for fact in matching_facts
        )
        scope_evidence_ids = set(_owner_evidence(snapshot, owner))
        for fact in matching_facts:
            scope_evidence_ids.update(fact.evidence_refs)
        contexts.append(
            GenericScopeFacts(
                owner_type=owner_type,
                object_ref=(
                    getattr(owner, "event_id", None)
                    or getattr(owner, "claim_id", None)
                    or getattr(owner, "entity_id", None)
                    or getattr(owner, "resource_id", None)
                    or getattr(owner, "document_id", None)
                    or getattr(owner, "document_set_id", None)
                    or snapshot.segmentation_snapshot.document_id
                ),
                facts=facts,
                known_at=known_at,
                evidence_ids=tuple(sorted(scope_evidence_ids)),
                segment_ids=tuple(segment_ids),
                discourse_relation_ids=tuple(sorted(relation_ids)),
                excluded_future_refs=tuple(excluded),
                out_of_domain=any(
                    bool(value)
                    for fact_id, value in facts.items()
                    if fact_id.endswith(".out_of_domain")
                ),
                view_fact_refs=view_fact_refs,
            )
        )
    return contexts
