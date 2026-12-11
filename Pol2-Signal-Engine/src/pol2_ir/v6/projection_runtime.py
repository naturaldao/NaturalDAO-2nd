from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import jsonschema

from .contracts import (
    DomainFactEnvelope,
    DomainViewContainer,
    DomainViewId,
    FactNamespace,
    FactRef,
    ViewStatus,
    canonical_hash,
    deep_freeze_model,
)
from .fact_dictionary import (
    FactDictionary,
    FactDictionaryEntry,
    ParsedSelector,
    parse_selector,
)
from .observation_contracts import (
    ObservationDecisionContext,
    ObservationSnapshot,
)
from .projection_registry import (
    DEFAULT_PAYLOAD_SCHEMA_PATH,
    ProjectionFieldRule,
    ProjectionRegistry,
    ProjectionViewDefinition,
    projection_registry_digest,
    validate_projection_registry,
)
from .domain_view_projectors import PROJECTORS, TRIGGERS, empty_view
from .field_projection import (
    FIELD_STATUS_RANK,
    FieldProjectionResult,
    ProjectedSubject,
    combine_field_status,
)


STATUS_RANK = {
    ViewStatus.NOT_APPLICABLE.value: 0,
    ViewStatus.COMPLETE.value: 1,
    ViewStatus.PARTIAL.value: 2,
    ViewStatus.UNKNOWN.value: 3,
    ViewStatus.FAILED.value: 4,
}

PROTECTED_INTEREST_MAP = {
    "physical_integrity": "physical_integrity",
    "bodily_integrity": "physical_integrity",
    "health": "physical_integrity",
    "psychological_integrity": "psychological_integrity",
    "mental_integrity": "psychological_integrity",
    "emotional": "psychological_integrity",
    "dignity": "dignity",
    "freedom": "freedom",
    "autonomy": "freedom",
    "participation": "freedom",
    "property": "property",
    "privacy": "privacy",
    "data": "data",
    "reputation": "reputation",
    "economic": "economic",
    "ecological": "ecological",
}

SEGMENTATION_SUBJECTS = {
    "semantic_segment",
    "segment_context",
    "utterance",
    "mention",
    "discourse_relation",
}


@dataclass(frozen=True)
class _ResolvedValue:
    value: Any
    owner: Any
    owner_type: str
    owner_id: str
    field_evidence: Mapping[str, list[str]]
    evidence_refs: tuple[str, ...]


@dataclass(frozen=True)
class _RuleResult:
    status: str
    payload: dict[str, Any] | None
    source_refs: tuple[FactRef, ...]
    evidence_refs: tuple[str, ...]
    field_evidence: Mapping[str, list[str]]
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    effective_at: datetime | None
    unknown_refs: tuple[str, ...]


def _present(value: Any) -> bool:
    return value is not None and value != "" and value != []


def _root_values(snapshot: ObservationSnapshot, subject_type: str) -> list[tuple[Any, str]]:
    mapping: dict[str, tuple[str, list[Any]]] = {
        "observation_snapshot": ("observation_snapshot", [snapshot]),
        "semantic_segmentation_snapshot": (
            "semantic_segmentation_snapshot",
            [snapshot.segmentation_snapshot],
        ),
        "semantic_segment": ("semantic_segment", list(snapshot.semantic_segments)),
        "segment_context": ("segment_context", list(snapshot.segment_contexts)),
        "utterance": ("utterance", list(snapshot.utterances)),
        "mention": ("mention", list(snapshot.segmentation_snapshot.mentions)),
        "document": ("document", list(snapshot.documents)),
        "document_set": ("document_set", list(snapshot.document_sets)),
        "discourse_relation": ("discourse_relation", list(snapshot.discourse_relations)),
        "entity": ("entity", list(snapshot.entities)),
        "resource": ("resource", list(snapshot.resources)),
        "permission_scope": ("permission_scope", list(snapshot.permission_scopes)),
        "membership": ("membership", list(snapshot.memberships)),
        "proposition": ("proposition", list(snapshot.propositions)),
        "event": ("event", list(snapshot.events)),
        "outcome": ("outcome", list(snapshot.outcomes)),
        "claim": ("claim", list(snapshot.claims)),
        "consent": ("consent", list(snapshot.consents)),
        "authorization": ("authorization", list(snapshot.authorizations)),
        "condition": ("condition", list(snapshot.conditions)),
        "edge": ("edge", list(snapshot.edges)),
        "defense_context": ("defense_context", list(snapshot.defense_contexts)),
        "evidence_ref": ("evidence_ref", list(snapshot.evidence_index)),
    }
    resolved = mapping.get(subject_type)
    if resolved is None:
        return []
    return [(owner, resolved[0]) for owner in resolved[1]]


def _selector_declares_empty_collection(
    snapshot: ObservationSnapshot,
    selector: str,
) -> bool:
    """Treat an explicitly present empty collection as known-empty, not missing."""

    parsed = parse_selector(selector)
    if "*" not in parsed.tokens:
        return False
    star_index = parsed.tokens.index("*")
    path = parsed.tokens[:star_index]
    if not path or not parsed.type_name:
        return False
    found_owner = False
    all_empty = True
    for owner, _ in _root_values(snapshot, parsed.type_name):
        value = owner
        missing = False
        for token in path:
            if isinstance(value, Mapping):
                if token not in value:
                    missing = True
                    break
                value = value[token]
            else:
                if not hasattr(value, token):
                    missing = True
                    break
                value = getattr(value, token)
        if missing:
            continue
        found_owner = True
        if not isinstance(value, (list, tuple)) or len(value) != 0:
            all_empty = False
    return found_owner and all_empty


def _owner_id(owner_type: str, owner: Any) -> str:
    field_by_type = {
        "observation_snapshot": "snapshot_id",
        "semantic_segmentation_snapshot": "segmentation_id",
        "semantic_segment": "segment_id",
        "segment_context": "context_id",
        "utterance": "utterance_id",
        "mention": "mention_id",
        "document": "document_id",
        "document_set": "document_set_id",
        "discourse_relation": "relation_id",
        "entity": "entity_id",
        "resource": "resource_id",
        "permission_scope": "permission_scope_id",
        "membership": "membership_id",
        "proposition": "proposition_id",
        "event": "event_id",
        "outcome": "outcome_id",
        "claim": "claim_id",
        "consent": "consent_id",
        "authorization": "grant_id",
        "condition": "condition_id",
        "edge": "edge_id",
        "defense_context": "defense_context_id",
        "evidence_ref": "evidence_id",
    }
    field_name = field_by_type[owner_type]
    value = getattr(owner, field_name, None)
    if isinstance(value, str) and value:
        return value
    raise ValueError(f"owner {owner_type!r} has no canonical identifier")


def _owner_evidence(owner: Any) -> tuple[str, ...]:
    values = getattr(owner, "evidence_refs", None)
    if not isinstance(values, (list, tuple)):
        return ()
    return tuple(sorted({value for value in values if isinstance(value, str) and value}))


def _owner_field_evidence(owner: Any) -> Mapping[str, list[str]]:
    value = getattr(owner, "field_evidence", None)
    if not isinstance(value, Mapping):
        return {}
    return {
        str(key): sorted(str(item) for item in items)
        for key, items in value.items()
        if isinstance(items, (list, tuple))
    }


def _walk_selector(
    value: Any,
    tokens: Sequence[str],
    *,
    owner: Any,
    owner_type: str,
    owner_id: str,
) -> Iterable[_ResolvedValue]:
    if not tokens:
        if isinstance(value, (list, tuple)):
            for item in value:
                yield from _walk_selector(
                    item,
                    (),
                    owner=owner,
                    owner_type=owner_type,
                    owner_id=owner_id,
                )
            return
        if _present(value):
            yield _ResolvedValue(
                value=value,
                owner=owner,
                owner_type=owner_type,
                owner_id=owner_id,
                field_evidence=_owner_field_evidence(owner),
                evidence_refs=_owner_evidence(owner),
            )
        return

    token, *remaining = tokens
    if token == "*":
        if not isinstance(value, (list, tuple)):
            return
        for item in value:
            yield from _walk_selector(
                item,
                remaining,
                owner=owner,
                owner_type=owner_type,
                owner_id=owner_id,
            )
        return

    if isinstance(value, (list, tuple)):
        for item in value:
            yield from _walk_selector(
                item,
                tokens,
                owner=owner,
                owner_type=owner_type,
                owner_id=owner_id,
            )
        return

    if isinstance(value, Mapping):
        child = value.get(token)
    else:
        child = getattr(value, token, None)
    if child is None:
        return
    yield from _walk_selector(
        child,
        remaining,
        owner=owner,
        owner_type=owner_type,
        owner_id=owner_id,
    )


def _resolve_selector(
    snapshot: ObservationSnapshot,
    selector: str,
) -> list[_ResolvedValue]:
    parsed = parse_selector(selector)
    if parsed.kind == "path":
        roots = [(snapshot, "observation_snapshot")]
    else:
        roots = _root_values(snapshot, parsed.type_name or "")
    resolved: list[_ResolvedValue] = []
    for owner, owner_type in roots:
        owner_id = _owner_id(owner_type, owner)
        resolved.extend(
            _walk_selector(
                owner,
                parsed.tokens,
                owner=owner,
                owner_type=owner_type,
                owner_id=owner_id,
            )
        )
    return resolved


def _selector_candidate_count(snapshot: ObservationSnapshot, selector: str) -> int:
    parsed = parse_selector(selector)
    if parsed.kind == "path":
        return 1
    return len(_root_values(snapshot, parsed.type_name or ""))


def _source_ref(value: _ResolvedValue, snapshot: ObservationSnapshot) -> FactRef:
    namespace = (
        FactNamespace.SEGMENTATION
        if value.owner_type in SEGMENTATION_SUBJECTS
        else FactNamespace.SHARED
    )
    fact_id = "source-" + canonical_hash(
        {
            "owner_type": value.owner_type,
            "owner_id": value.owner_id,
            "field_evidence": value.field_evidence,
        }
    )[:24]
    return FactRef(
        fact_namespace=namespace,
        fact_id=fact_id,
        object_ref=value.owner_id,
        schema_version=snapshot.schema_version,
    )


def _selector_entry(
    selector: str,
    entries_by_selector: Mapping[str, list[FactDictionaryEntry]],
) -> FactDictionaryEntry | None:
    entries = entries_by_selector.get(selector, [])
    if len(entries) != 1:
        return None
    return entries[0]


def _datetime_values(
    snapshot: ObservationSnapshot,
    selector: str,
) -> list[datetime]:
    values: list[datetime] = []
    for resolved in _resolve_selector(snapshot, selector):
        if not isinstance(resolved.value, datetime):
            raise ValueError(f"timestamp selector returned non-date-time: {selector}")
        values.append(resolved.value)
    return values


def _metadata_times(
    snapshot: ObservationSnapshot,
    entry: FactDictionaryEntry,
    decision_context: ObservationDecisionContext,
) -> tuple[datetime, datetime | None, list[str]]:
    known_values = _datetime_values(snapshot, entry.known_at_selector)
    if not known_values:
        raise ValueError(f"known_at_selector has no values: {entry.known_at_selector}")
    known_at = max(known_values)
    errors: list[str] = []
    if known_at > decision_context.evidence_cutoff:
        errors.append("future_known_at")

    effective_values = _datetime_values(snapshot, entry.effective_at_selector)
    if entry.effective_at_binding_selector is not None:
        binding_values = {
            str(item.value)
            for item in _resolve_selector(
                snapshot, entry.effective_at_binding_selector
            )
        }
        effective_values = []
        for item in _resolve_selector(snapshot, entry.effective_at_selector):
            if item.owner_id not in binding_values:
                continue
            if not isinstance(item.value, datetime):
                raise ValueError(
                    f"timestamp selector returned non-date-time: {entry.effective_at_selector}"
                )
            effective_values.append(item.value)
    if not effective_values and entry.effective_at_fallback_selector is not None:
        effective_values = _datetime_values(
            snapshot, entry.effective_at_fallback_selector
        )
    effective_at = max(effective_values) if effective_values else None
    if effective_at is None:
        if entry.effective_at_null_fallback == "decision_time":
            effective_at = decision_context.decision_time
        elif entry.effective_at_null_fallback != "unknown":
            raise ValueError("unsupported effective_at null fallback")
    if effective_at is not None and effective_at > decision_context.decision_time:
        errors.append("future_effective_at")
    return known_at, effective_at, errors


def _validate_evidence_refs(
    snapshot: ObservationSnapshot,
    refs: Iterable[str],
    evidence_cutoff: datetime,
) -> tuple[bool, bool]:
    evidence_by_id = {
        evidence.evidence_id: evidence for evidence in snapshot.evidence_index
    }
    span_known_at: dict[str, datetime] = {}
    segmentation = getattr(snapshot, "segmentation_snapshot", None)
    if segmentation is not None:
        segment_known_at = {
            segment.segment_id: segment.known_at for segment in segmentation.segments
        }
        for segment in segmentation.segments:
            span_known_at[segment.source_span.span_id] = segment.known_at
        for mention in segmentation.mentions:
            known_at = segment_known_at.get(mention.segment_id)
            if isinstance(known_at, datetime):
                span_known_at[mention.source_span.span_id] = known_at
        for utterance in segmentation.utterances:
            known_at = segment_known_at.get(utterance.segment_id)
            if not isinstance(known_at, datetime):
                continue
            for span_id in utterance.source_span_ids:
                span_known_at[span_id] = known_at
        for context in segmentation.contexts:
            for span_id in context.anchor_span_refs:
                span_known_at[span_id] = context.known_at
    missing = False
    future = False
    for evidence_id in refs:
        evidence = evidence_by_id.get(evidence_id)
        if evidence is not None:
            known_at = evidence.known_at
        else:
            known_at = span_known_at.get(evidence_id)
        if not isinstance(known_at, datetime):
            missing = True
            continue
        if known_at > evidence_cutoff:
            future = True
    return missing, future


def _unique_values(values: Sequence[Any]) -> list[Any]:
    by_hash: dict[str, Any] = {}
    for value in values:
        normalized = value.model_dump(mode="json") if hasattr(value, "model_dump") else value
        by_hash[canonical_hash(normalized)] = normalized
    return [by_hash[key] for key in sorted(by_hash)]


def _aggregate_values(
    rule: ProjectionFieldRule,
    values_by_selector: Mapping[str, list[Any]],
) -> Any:
    ordered_selectors = [
        *rule.required_source_selectors,
        *rule.optional_source_selectors,
    ]
    all_values = [
        value
        for selector in ordered_selectors
        for value in values_by_selector.get(selector, [])
        if _present(value)
    ]
    if rule.aggregation_rule == "first_non_null":
        required_values = [
            value
            for selector in rule.required_source_selectors
            for value in values_by_selector.get(selector, [])
            if _present(value)
        ]
        unique_required = _unique_values(required_values)
        if len(unique_required) > 1:
            raise ValueError("non_decisive_conflict")
        if unique_required:
            return unique_required[0]
        return next((value for value in all_values if _present(value)), None)
    if rule.aggregation_rule == "set_union":
        return _unique_values(all_values)
    if rule.aggregation_rule == "count_non_null":
        return len(all_values)
    if rule.aggregation_rule == "all_required_non_null":
        payload: dict[str, Any] = {}
        for selector in rule.required_source_selectors:
            values = values_by_selector.get(selector, [])
            present = [value for value in values if _present(value)]
            if present:
                payload[selector] = present[0]
        return payload
    if rule.aggregation_rule == "none":
        return None
    raise ValueError("unsupported aggregation")


def _validate_payload(
    payload_schema: Mapping[str, Any],
    rule: ProjectionFieldRule,
    value: Any,
) -> None:
    view_name, field_name = rule.field_path.split(".", 1)
    view_schema = payload_schema.get("$defs", {}).get(view_name, {})
    if not isinstance(view_schema, Mapping):
        raise ValueError(f"payload view schema missing: {view_name}")
    if field_name not in view_schema.get("properties", {}):
        raise ValueError(f"payload field schema missing: {rule.field_path}")
    field_schema = {
        **dict(view_schema),
        "required": [],
        "$defs": payload_schema["$defs"],
    }
    jsonschema.Draft202012Validator(field_schema).validate({field_name: value})


def _empty_times(snapshot: ObservationSnapshot) -> tuple[datetime, datetime, datetime]:
    segmentation = snapshot.segmentation_snapshot
    return segmentation.first_visible_at, segmentation.closed_at, segmentation.known_at


def _rule_values(
    snapshot: ObservationSnapshot,
    rule: ProjectionFieldRule,
    resolved: list[_ResolvedValue],
) -> list[_ResolvedValue]:
    if rule.field_path.startswith("harm_rights.causal_"):
        filtered = []
        for item in resolved:
            owner = item.owner
            if getattr(owner, "edge_family", None) != "causal":
                continue
            filtered.append(item)
        return filtered
    return resolved


def _payload_value_for_rule(rule: ProjectionFieldRule, value: Any) -> Any:
    if rule.field_path == "harm_rights.defense_records" and hasattr(value, "model_dump"):
        payload = value.model_dump(mode="json")
        keys = (
            "defense_context_id",
            "event_id",
            "threat_event_refs",
            "protective_intent_claim_refs",
            "response_event_refs",
            "necessity_evidence_refs",
            "proportionality_evidence_refs",
            "external_standard_refs",
            "evidence_refs",
        )
        return {key: payload[key] for key in keys}
    if rule.field_path == "harm_rights.causal_bindings" and hasattr(value, "model_dump"):
        payload = value.model_dump(mode="json")
        return {
            "edge_id": payload["edge_id"],
            "from_ref": payload["from_ref"]["object_ref"],
            "to_ref": payload["to_ref"]["object_ref"],
            "causal_basis": payload["causal_basis"],
            "causal_strength": payload["causal_strength"],
            "known_at": payload["known_at"],
            "evidence_refs": payload["evidence_refs"],
        }
    return value


def _missing_owner_semantics(
    snapshot: ObservationSnapshot,
    view: ProjectionViewDefinition,
) -> list[str]:
    fields = {rule.field_path for rule in view.field_rules}
    issues: list[str] = []
    if any(
        field
        in {
            "influences.information_withheld_links",
            "influences.identity_proposition_refs",
            "influences.identity_claim_refs",
            "influences.verification_evidence_refs",
        }
        for field in fields
    ):
        for claim in snapshot.claims:
            for link in claim.information_withheld_links:
                if (
                    link.claim_ref != claim.claim_id
                    or not link.withheld_proposition_ref
                    or not link.evidence_refs
                    or link.known_at > snapshot.decision_context.evidence_cutoff
                ):
                    issues.append(
                        f"claim:{claim.claim_id}:withheld_link_incomplete:{link.link_id}"
                    )

    harm_fields = {
        "harm_rights.baseline_evidence_refs",
        "harm_rights.defense_threat_event_refs",
        "harm_rights.causal_edge_refs",
    }
    if fields & harm_fields:
        defense_event_ids = {
            context.event_id for context in snapshot.defense_contexts
        }
        causal_edges = [
            edge for edge in snapshot.edges if edge.edge_family == "causal"
        ]
        for context in snapshot.defense_contexts:
            required_lists = (
                context.threat_event_refs,
                context.protective_intent_claim_refs,
                context.response_event_refs,
                context.necessity_evidence_refs,
                context.proportionality_evidence_refs,
                context.external_standard_refs,
                context.evidence_refs,
            )
            if any(not values for values in required_lists):
                issues.append(
                    f"defense:{context.defense_context_id}:defense_context_incomplete"
                )
        for edge in causal_edges:
            target_outcome = next(
                (
                    outcome
                    for outcome in snapshot.outcomes
                    if outcome.outcome_id == edge.to_ref.object_ref
                ),
                None,
            )
            if (
                edge.edge_family != "causal"
                or edge.from_ref.ref_kind != "event"
                or edge.to_ref.ref_kind != "outcome"
                or target_outcome is None
                or target_outcome.source_event_id != edge.from_ref.object_ref
            ):
                issues.append(
                    f"edge:{edge.edge_id}:causal_binding_invalid"
                )
        for outcome in snapshot.outcomes:
            if not outcome.baseline_evidence_refs:
                issues.append(
                    f"outcome:{outcome.outcome_id}:baseline_evidence_missing"
                )
            event_id = outcome.source_event_id
            if event_id not in defense_event_ids:
                issues.append(
                    f"event:{event_id}:defense_context_missing"
                )
            if not any(
                edge.from_ref.object_ref == event_id
                or edge.to_ref.object_ref == outcome.outcome_id
                for edge in causal_edges
            ):
                issues.append(
                    f"outcome:{outcome.outcome_id}:causal_binding_missing"
                )
    return issues


def _evaluate_rule(
    snapshot: ObservationSnapshot,
    rule: ProjectionFieldRule,
    entries_by_selector: Mapping[str, list[FactDictionaryEntry]],
    decision_context: ObservationDecisionContext,
    payload_schema: Mapping[str, Any],
) -> _RuleResult:
    first_visible, closed, known = _empty_times(snapshot)
    candidate_counts = {
        selector: _selector_candidate_count(snapshot, selector)
        for selector in rule.source_selectors
    }
    if all(count == 0 for count in candidate_counts.values()):
        return _RuleResult(
            status=ViewStatus.NOT_APPLICABLE.value,
            payload=None,
            source_refs=(),
            evidence_refs=(),
            field_evidence={},
            first_visible_at=first_visible,
            closed_at=closed,
            known_at=known,
            effective_at=None,
            unknown_refs=(),
        )
    unknown_refs: list[str] = []
    source_refs: dict[tuple[str, str], FactRef] = {}
    evidence_refs: set[str] = set()
    field_evidence: dict[str, set[str]] = {}
    values_by_selector: dict[str, list[Any]] = {}
    required_effective_values: list[datetime] = []
    optional_effective_values: list[datetime] = []
    required_known_values: list[datetime] = []
    optional_known_values: list[datetime] = []
    failed = False
    required_future = False
    optional_future = False
    optional_future_selectors: set[str] = set()
    conflict = False

    source_known_at = snapshot.segmentation_snapshot.known_at
    if not isinstance(source_known_at, datetime):
        failed = True
        unknown_refs.append(f"rule:{rule.rule_id}:source_known_at_invalid")
    elif source_known_at > decision_context.evidence_cutoff:
        required_future = True
        unknown_refs.append(f"rule:{rule.rule_id}:future_source_known_at")
    source_known_for_fact = (
        source_known_at if isinstance(source_known_at, datetime) else known
    )

    for selector in rule.source_selectors:
        is_required = selector in rule.required_source_selectors
        entry = _selector_entry(selector, entries_by_selector)
        if entry is None:
            failed = True
            unknown_refs.append(f"rule:{rule.rule_id}:dictionary_alias_invalid:{selector}")
            continue
        if entry.source_layer == "feature_outcome":
            failed = True
            unknown_refs.append(f"rule:{rule.rule_id}:g3_source_forbidden:{selector}")
            continue
        try:
            resolved = _resolve_selector(snapshot, selector)
        except (ValueError, KeyError) as exc:
            failed = True
            unknown_refs.append(f"rule:{rule.rule_id}:source_error:{selector}:{exc}")
            continue
        resolved = _rule_values(snapshot, rule, resolved)
        values_by_selector[selector] = [
            _payload_value_for_rule(rule, item.value) for item in resolved
        ]
        if not resolved:
            continue
        selector_evidence_refs = {
            ref for item in resolved for ref in item.evidence_refs
        }
        selector_field_evidence: dict[str, set[str]] = {}
        for item in resolved:
            for key, refs in item.field_evidence.items():
                selector_field_evidence.setdefault(key, set()).update(refs)
                selector_evidence_refs.update(refs)
        try:
            known_at, effective_at, time_errors = _metadata_times(
                snapshot, entry, decision_context
            )
            owner_time_errors = []
            for item in resolved:
                owner_known_at = getattr(item.owner, "known_at", None)
                if owner_known_at is None:
                    continue
                if not isinstance(owner_known_at, datetime):
                    owner_time_errors.append("source_known_at_invalid")
                elif owner_known_at > decision_context.evidence_cutoff:
                    owner_time_errors.append("future_source_known_at")
            evidence_missing, evidence_future = _validate_evidence_refs(
                snapshot,
                selector_evidence_refs,
                decision_context.evidence_cutoff,
            )
            if evidence_missing:
                failed = True
                unknown_refs.append(
                    f"rule:{rule.rule_id}:evidence_reference_missing:{selector}"
                )
            if evidence_future:
                required_future = True
                unknown_refs.append(
                    f"rule:{rule.rule_id}:future_evidence:{selector}"
                )
            if time_errors or owner_time_errors:
                if is_required:
                    required_future = True
                else:
                    optional_future = True
                    optional_future_selectors.add(selector)
                unknown_refs.extend(
                    f"rule:{rule.rule_id}:{error}:{selector}"
                    for error in [*time_errors, *owner_time_errors]
                )
                if not is_required:
                    values_by_selector[selector] = []
                    continue
            if is_required:
                required_known_values.append(known_at)
                if effective_at is not None:
                    required_effective_values.append(effective_at)
            else:
                optional_known_values.append(known_at)
                if effective_at is not None:
                    optional_effective_values.append(effective_at)
        except ValueError as exc:
            failed = True
            unknown_refs.append(f"rule:{rule.rule_id}:time_error:{selector}:{exc}")
            continue
        for item in resolved:
            source_refs[(item.owner_type, item.owner_id)] = _source_ref(item, snapshot)
            evidence_refs.update(item.evidence_refs)
            for key, refs in item.field_evidence.items():
                field_evidence.setdefault(key, set()).update(refs)

    for selector in [rule.evidence_selector]:
        try:
            resolved_evidence = _resolve_selector(snapshot, selector)
        except (ValueError, KeyError) as exc:
            failed = True
            unknown_refs.append(f"rule:{rule.rule_id}:evidence_error:{exc}")
            continue
        for item in resolved_evidence:
            if isinstance(item.value, str):
                evidence_refs.add(item.value)

    evidence_missing, evidence_future = _validate_evidence_refs(
        snapshot,
        evidence_refs,
        decision_context.evidence_cutoff,
    )
    if evidence_missing:
        failed = True
        unknown_refs.append(f"rule:{rule.rule_id}:evidence_reference_missing")
    if evidence_future:
        required_future = True
        unknown_refs.append(f"rule:{rule.rule_id}:future_evidence")

    required_missing = []
    for selector in rule.required_source_selectors:
        if any(_present(value) for value in values_by_selector.get(selector, [])):
            continue
        if _selector_declares_empty_collection(snapshot, selector):
            continue
        required_missing.append(selector)
    optional_missing = [
        selector
        for selector in rule.optional_source_selectors
        if not any(_present(value) for value in values_by_selector.get(selector, []))
    ]
    if optional_future:
        optional_missing.extend(
            selector for selector in sorted(optional_future_selectors)
            if selector not in optional_missing
        )
    unknown_refs.extend(
        f"rule:{rule.rule_id}:required_missing:{selector}"
        for selector in required_missing
    )
    unknown_refs.extend(
        f"rule:{rule.rule_id}:optional_missing:{selector}"
        for selector in optional_missing
    )
    empty_input = all(
        candidate_counts.get(selector, 0) == 0
        for selector in rule.source_selectors
    )

    payload_value: Any | None = None
    if not failed and not required_missing and not required_future:
        try:
            payload_value = _aggregate_values(rule, values_by_selector)
            if payload_value is not None:
                _validate_payload(payload_schema, rule, payload_value)
        except (ValueError, jsonschema.ValidationError) as exc:
            if "non_decisive_conflict" in str(exc):
                conflict = True
            else:
                failed = True
            unknown_refs.append(f"rule:{rule.rule_id}:output_error:{exc}")

    if empty_input and not failed:
        status = ViewStatus.NOT_APPLICABLE.value
        unknown_refs = []
    elif failed:
        status = ViewStatus.FAILED.value
    elif required_future:
        status = ViewStatus.UNKNOWN.value
    elif conflict:
        status = ViewStatus.UNKNOWN.value
    elif required_missing:
        if rule.missing_policy == "not_applicable":
            status = ViewStatus.NOT_APPLICABLE.value
        elif rule.missing_policy == "omit":
            status = ViewStatus.PARTIAL.value
        else:
            status = ViewStatus.UNKNOWN.value
    elif optional_missing:
        status = ViewStatus.PARTIAL.value
    else:
        status = ViewStatus.COMPLETE.value

    if rule.proof_inclusion == "required" and not evidence_refs:
        unknown_refs.append(f"rule:{rule.rule_id}:proof_required_missing")
        if status == ViewStatus.COMPLETE.value:
            status = ViewStatus.PARTIAL.value

    payload = None
    if payload_value is not None and status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }:
        payload = {rule.field_path.split(".", 1)[1]: payload_value}

    fact_first_visible = (
        max(required_known_values) if required_known_values else first_visible
    )
    evidence_by_id = {
        evidence.evidence_id: evidence for evidence in snapshot.evidence_index
    }
    evidence_known_values = [
        evidence_by_id[evidence_id].known_at
        for evidence_id in evidence_refs
        if evidence_id in evidence_by_id
    ]
    fact_closed_values = [
        *required_known_values,
        *optional_known_values,
        *evidence_known_values,
    ]
    fact_closed = (
        max(fact_closed_values)
        if fact_closed_values
        else fact_first_visible
    )
    fact_known = fact_first_visible
    fact_effective = max(
        [*required_effective_values, *optional_effective_values],
        default=None,
    )
    if rule.effective_at_rule == "not_applicable":
        fact_effective = None
    elif rule.effective_at_rule == "decision_time_if_effective":
        fact_effective = decision_context.decision_time
    return _RuleResult(
        status=status,
        payload=payload,
        source_refs=tuple(source_refs.values()),
        evidence_refs=tuple(sorted(evidence_refs)),
        field_evidence={
            key: sorted(values) for key, values in sorted(field_evidence.items())
        },
        first_visible_at=fact_first_visible,
        closed_at=fact_closed,
        known_at=fact_known,
        effective_at=fact_effective,
        unknown_refs=tuple(sorted(set(unknown_refs))),
    )


def _combine_status(statuses: Sequence[str]) -> str:
    if not statuses:
        return ViewStatus.NOT_APPLICABLE.value
    return max(statuses, key=lambda status: STATUS_RANK[status])


def _fact_subject_key(snapshot: ObservationSnapshot, view_id: str, fact: DomainFactEnvelope) -> str:
    """Resolve the composite subject a projected field fact belongs to."""

    events_by_id = {event.event_id: event for event in snapshot.events}
    outcomes_by_id = {outcome.outcome_id: outcome for outcome in snapshot.outcomes}
    defense_by_id = {
        context.defense_context_id: context for context in snapshot.defense_contexts
    }
    edges_by_id = {edge.edge_id: edge for edge in snapshot.edges}
    claims_by_id = {claim.claim_id: claim for claim in snapshot.claims}

    def event_for(ref: str) -> str | None:
        if ref in events_by_id:
            return ref
        outcome = outcomes_by_id.get(ref)
        if outcome is not None:
            return outcome.source_event_id
        defense = defense_by_id.get(ref)
        if defense is not None:
            return defense.event_id
        edge = edges_by_id.get(ref)
        if edge is not None:
            for candidate in (edge.from_ref.object_ref, edge.to_ref.object_ref):
                resolved = event_for(candidate)
                if resolved:
                    return resolved
        claim = claims_by_id.get(ref)
        if claim is not None:
            return claim.claim_act_event_id
        return None

    refs = [ref.object_ref for ref in fact.source_object_refs]
    if view_id == "influences":
        for ref in refs:
            if ref in claims_by_id:
                return f"claim:{ref}"
        return "claim:global"
    for ref in refs:
        subject = event_for(ref)
        if subject:
            return f"event:{subject}"
    return "event:global"


def _merge_field_facts(
    snapshot: ObservationSnapshot,
    view_id: str,
    fact_records: Sequence[tuple[ProjectionFieldRule, DomainFactEnvelope]],
    registry_digest: str,
) -> list[DomainFactEnvelope]:
    """Merge per-field projection results into one composite fact per subject.

    The generic projection engine evaluates fields independently so that
    missing/conflict policies stay explicit.  The public domain-view contract,
    however, stores one composite relationship/governance/... fact per subject.
    This step preserves the field-level proof and rolls it up without losing
    source refs, evidence or status.
    """

    grouped: dict[str, list[tuple[ProjectionFieldRule, DomainFactEnvelope]]] = {}
    for rule, fact in fact_records:
        key = _fact_subject_key(snapshot, view_id, fact)
        grouped.setdefault(key, []).append((rule, fact))
    global_keys = [key for key in grouped if key.endswith(":global")]
    subject_keys = [key for key in grouped if not key.endswith(":global")]
    if subject_keys:
        primary_key = sorted(subject_keys)[0]
        for global_key in sorted(global_keys):
            grouped[primary_key].extend(grouped.pop(global_key))
    for global_key in global_keys:
        grouped.pop(global_key, None)
    merged: list[DomainFactEnvelope] = []
    for key, items in sorted(grouped.items()):
        payload: dict[str, Any] = {}
        sources: dict[tuple[str, str], FactRef] = {}
        evidence: set[str] = set()
        field_evidence: dict[str, set[str]] = {}
        statuses: list[str] = []
        known_values: list[datetime] = []
        closed_values: list[datetime] = []
        for _rule, fact in items:
            payload.update(fact.payload)
            for ref in fact.source_object_refs:
                sources[(ref.object_ref, ref.fact_id)] = ref
            evidence.update(fact.evidence_refs)
            for field, refs in fact.field_evidence.items():
                field_evidence.setdefault(field, set()).update(refs)
            statuses.append(fact.view_status)
            known_values.append(fact.known_at)
            closed_values.append(fact.closed_at)
        if view_id == "harm_rights":
            event_id = key.removeprefix("event:")
            event = next((item for item in snapshot.events if item.event_id == event_id), None)
            if event is not None:
                outcomes = [item for item in snapshot.outcomes if item.source_event_id == event.event_id]
                affected = {
                    (str(member.ref_kind), member.object_ref): member
                    for outcome in outcomes
                    for member in outcome.affected.known
                }
                metrics = sorted(
                    {
                        dimension
                        for outcome in outcomes
                        for dimension in outcome.effect_dimensions
                    }
                )
                payload.update(
                    {
                        "harm_fact_id": f"harm-{event.event_id}",
                        "event_refs": [event.event_id],
                        "affected": {
                            "known": [affected[item].model_dump(mode="json") for item in sorted(affected)],
                            "unknown_members": [],
                            "closure": "closed" if affected else "unknown",
                            "quantifier": "some",
                        },
                        "protected_interests": sorted(
                            {
                                PROTECTED_INTEREST_MAP.get(
                                    metric.casefold(), "other"
                                )
                                for metric in metrics
                            }
                        ),
                        "effect_dimensions": metrics,
                        "resource_refs": sorted(
                            {
                                member.object_ref
                                for member in event.resource_refs.known
                            }
                        ),
                        "authorization_grant_refs": [
                            grant.grant_id for grant in snapshot.authorizations
                        ],
                        "consent_refs": sorted(
                            consent.consent_id for consent in snapshot.consents
                        ),
                    }
                )
                for field in ("resource_refs", "authorization_grant_refs", "consent_refs"):
                    if not payload[field]:
                        payload.pop(field)
        if view_id == "influences":
            claim_id = key.removeprefix("claim:")
            claim = next((item for item in snapshot.claims if item.claim_id == claim_id), None)
            if claim is not None:
                target = claim.attributed_to if claim.attributed_to.known else claim.asserted_by
                payload.update(
                    {
                        "influence_id": f"influence-{claim.claim_id}",
                        "claim_refs": [claim.claim_id],
                        "target": target.model_dump(mode="json"),
                        "information_provided_refs": sorted(
                            {ref for ref in claim.verification_evidence_refs}
                        ),
                        "pressure_event_refs": [],
                        "dependency_refs": [],
                        "choice_before_event_refs": [],
                        "choice_after_event_refs": [],
                        "accountability_event_refs": [],
                    }
                )
                for field in (
                    "information_provided_refs",
                    "pressure_event_refs",
                    "dependency_refs",
                    "choice_before_event_refs",
                    "choice_after_event_refs",
                    "accountability_event_refs",
                ):
                    if not payload[field]:
                        payload.pop(field)
        status = max(statuses, key=lambda value: STATUS_RANK[value])
        confidence = 1.0 if status == ViewStatus.COMPLETE.value else 0.5
        core = {
            "schema_version": snapshot.schema_version,
            "view_id": view_id,
            "subject_key": key,
            "payload": payload,
            "view_status": status,
            "source_refs": [
                ref.model_dump(mode="json")
                for ref in sorted(sources.values(), key=lambda item: (item.object_ref, item.fact_id))
            ],
            "evidence_refs": sorted(evidence),
            "known_at": max(known_values).isoformat(),
            "closed_at": max(closed_values).isoformat(),
            "registry_digest": registry_digest,
        }
        fingerprint = canonical_hash(core)
        merged.append(
            DomainFactEnvelope(
                fact_id=f"domain-fact-{fingerprint[:24]}",
                view_id=view_id,
                view_status=status,
                fact_fingerprint=fingerprint,
                source_object_refs=sorted(
                    sources.values(), key=lambda item: (item.object_ref, item.fact_id)
                ),
                first_visible_at=max(known_values),
                closed_at=max(closed_values),
                known_at=max(known_values),
                effective_at=None,
                payload=payload,
                evidence_refs=sorted(evidence),
                field_evidence={
                    field: sorted(refs)
                    for field, refs in sorted(field_evidence.items())
                },
                confidence=confidence,
            )
        )
    return merged


def _ordered_views(registry: ProjectionRegistry) -> list[ProjectionViewDefinition]:
    by_id = {view.view_id: view for view in registry.views}
    visiting: set[str] = set()
    visited: set[str] = set()
    ordered: list[ProjectionViewDefinition] = []

    def visit(view_id: str) -> None:
        if view_id in visited:
            return
        if view_id in visiting:
            raise ValueError("projection view dependency cycle")
        visiting.add(view_id)
        view = by_id[view_id]
        for dependency in view.depends_on_view_ids:
            visit(dependency)
        visiting.remove(view_id)
        visited.add(view_id)
        ordered.append(view)

    for view in registry.views:
        visit(view.view_id)
    return ordered


def _validated_payload(
    payload_schema: Mapping[str, Any],
    view_id: str,
    payload: Mapping[str, Any],
) -> str | None:
    try:
        view_schema = dict(payload_schema["$defs"][view_id])
        view_schema["$defs"] = payload_schema["$defs"]
        jsonschema.Draft202012Validator(view_schema).validate(dict(payload))
    except (KeyError, jsonschema.ValidationError) as exc:
        return str(exc)
    return None


def _build_fact(
    snapshot: ObservationSnapshot,
    view_id: str,
    rule: ProjectionFieldRule,
    result: _RuleResult,
    registry_digest: str,
) -> DomainFactEnvelope:
    if result.payload is None:
        raise ValueError("cannot build a fact without payload")
    confidence = 1.0 if result.status == ViewStatus.COMPLETE.value else 0.5
    source_refs = sorted(
        result.source_refs,
        key=lambda ref: (ref.object_ref, ref.fact_id, ref.fact_namespace),
    )
    core = {
        "schema_version": snapshot.schema_version,
        "view_id": view_id,
        "rule_id": rule.rule_id,
        "payload": result.payload,
        "view_status": result.status,
        "confidence": confidence,
        "source_refs": [ref.model_dump(mode="json") for ref in source_refs],
        "first_visible_at": result.first_visible_at.isoformat(),
        "closed_at": result.closed_at.isoformat(),
        "known_at": result.known_at.isoformat(),
        "effective_at": (
            result.effective_at.isoformat() if result.effective_at else None
        ),
        "evidence_refs": list(result.evidence_refs),
        "field_evidence": result.field_evidence,
        "registry_digest": registry_digest,
    }
    fingerprint = canonical_hash(core)
    return DomainFactEnvelope(
        fact_id=f"domain-fact-{fingerprint[:24]}",
        view_id=view_id,
        view_status=result.status,
        fact_fingerprint=fingerprint,
        source_object_refs=source_refs,
        first_visible_at=result.first_visible_at,
        closed_at=result.closed_at,
        known_at=result.known_at,
        effective_at=result.effective_at,
        payload=result.payload,
        evidence_refs=list(result.evidence_refs),
        field_evidence=result.field_evidence,
        confidence=confidence,
    )


def _field_summary(result: FieldProjectionResult) -> dict[str, Any]:
    return {
        "field_path": result.field_path,
        "rule_id": result.rule_id,
        "rule_version": result.rule_version,
        "source_kind": result.source_kind,
        "status": result.status,
        "value": result.value,
        "source_refs": [
            ref.model_dump(mode="json") for ref in result.source_refs
        ],
        "evidence_refs": list(result.evidence_refs),
        "field_evidence": dict(result.field_evidence),
        "known_at": result.known_at.isoformat(),
        "closed_at": result.closed_at.isoformat(),
        "effective_at": (
            result.effective_at.isoformat() if result.effective_at else None
        ),
        "unknown_refs": list(result.unknown_refs),
        "confidence": result.confidence,
        "required": result.required,
    }


def _checked_field_result(
    snapshot: ObservationSnapshot,
    rule: ProjectionFieldRule,
    result: FieldProjectionResult,
    payload_schema: Mapping[str, Any],
    decision_context: ObservationDecisionContext,
) -> FieldProjectionResult:
    status = result.status
    unknown_refs = set(result.unknown_refs)
    if status not in FIELD_STATUS_RANK:
        status = ViewStatus.FAILED.value
        unknown_refs.add(f"field:{rule.field_path}:invalid_field_status")
    if result.known_at > decision_context.evidence_cutoff:
        status = ViewStatus.UNKNOWN.value
        unknown_refs.add(f"field:{rule.field_path}:future_source_known_at")
    evidence_missing, evidence_future = _validate_evidence_refs(
        snapshot,
        result.evidence_refs,
        decision_context.evidence_cutoff,
    )
    if evidence_missing:
        status = ViewStatus.UNKNOWN.value
        unknown_refs.add(f"field:{rule.field_path}:evidence_reference_missing")
    if evidence_future:
        status = ViewStatus.UNKNOWN.value
        unknown_refs.add(f"field:{rule.field_path}:future_evidence")
    if result.proof_required and not result.evidence_refs:
        status = ViewStatus.UNKNOWN.value
        unknown_refs.add(f"field:{rule.field_path}:evidence_required_missing")
    if result.present and status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }:
        try:
            _validate_payload(payload_schema, rule, result.value)
        except (ValueError, jsonschema.ValidationError) as exc:
            status = ViewStatus.FAILED.value
            unknown_refs.add(f"field:{rule.field_path}:payload_schema_invalid:{exc}")
    if not result.present:
        if result.required:
            status = ViewStatus.UNKNOWN.value
            unknown_refs.add(f"field:{rule.field_path}:required_missing")
        elif status not in {
            ViewStatus.UNKNOWN.value,
            ViewStatus.FAILED.value,
        }:
            status = ViewStatus.PARTIAL.value
            unknown_refs.add(f"field:{rule.field_path}:optional_missing")
    return replace(
        result,
        status=status,
        unknown_refs=tuple(sorted(unknown_refs)),
        confidence=1.0 if status == ViewStatus.COMPLETE.value else 0.5,
    )


def _missing_field_result(
    snapshot: ObservationSnapshot,
    subject: ProjectedSubject,
    rule: ProjectionFieldRule,
    decision_context: ObservationDecisionContext,
) -> FieldProjectionResult:
    status = (
        ViewStatus.UNKNOWN.value
        if rule.field_presence == "required"
        else ViewStatus.PARTIAL.value
    )
    known_at = min(
        snapshot.segmentation_snapshot.known_at,
        decision_context.evidence_cutoff,
    )
    return FieldProjectionResult(
        field_path=rule.field_path,
        rule_id=rule.rule_id,
        rule_version=rule.rule_version,
        source_kind=rule.source_kind,
        value=None,
        status=status,
        source_refs=(),
        evidence_refs=(),
        field_evidence={rule.field_path: []},
        known_at=known_at,
        closed_at=known_at,
        effective_at=None,
        unknown_refs=(
            f"field:{rule.field_path}:required_missing",
        ),
        confidence=0.5,
        required=rule.field_presence == "required",
        proof_required=rule.proof_inclusion == "required",
    )


def _build_composite_fact(
    snapshot: ObservationSnapshot,
    view: ProjectionViewDefinition,
    subject: ProjectedSubject,
    field_results: Sequence[FieldProjectionResult],
    payload_schema: Mapping[str, Any],
    registry_digest: str,
    decision_context: ObservationDecisionContext,
) -> tuple[DomainFactEnvelope | None, str, list[str]]:
    status = combine_field_status(field_results)
    unknown_refs = {
        *subject.unknown_refs,
        *(ref for result in field_results for ref in result.unknown_refs),
    }
    if status not in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }:
        return None, status, sorted(unknown_refs)

    payload: dict[str, Any] = {}
    field_evidence: dict[str, list[str]] = {}
    source_refs: dict[tuple[str, str, str], FactRef] = {}
    evidence_refs: set[str] = set()
    effective_values: list[datetime] = []
    for result in field_results:
        if result.status not in {
            ViewStatus.COMPLETE.value,
            ViewStatus.PARTIAL.value,
        }:
            continue
        if result.present:
            payload[result.field_path.split(".", 1)[1]] = result.value
            for ref in result.source_refs:
                source_refs[
                    (ref.object_ref, ref.fact_id, ref.fact_namespace)
                ] = ref
            evidence_refs.update(result.evidence_refs)
            field_evidence[result.field_path] = list(result.field_evidence.get(
                result.field_path, []
            ))
            if result.effective_at is not None:
                effective_values.append(result.effective_at)

    if subject.primary_field not in {
        rule.field_path.split(".", 1)[1] for rule in view.field_rules
    }:
        status = ViewStatus.FAILED.value
        unknown_refs.add(f"field:{subject.primary_field}:primary_missing_from_registry")
        return None, status, sorted(unknown_refs)
    if subject.primary_field not in payload:
        status = ViewStatus.UNKNOWN.value
        unknown_refs.add(f"fact:{subject.subject_key}:primary_id_missing")
        return None, status, sorted(unknown_refs)

    error = _validated_payload(payload_schema, view.view_id, payload)
    if error is not None:
        status = ViewStatus.FAILED.value
        unknown_refs.add(f"fact:{subject.subject_key}:payload_schema_invalid:{error}")
        return None, status, sorted(unknown_refs)

    required_times = [
        result.known_at
        for result in field_results
        if result.required
        and result.present
        and result.status
        in {ViewStatus.COMPLETE.value, ViewStatus.PARTIAL.value}
    ]
    default_time = min(
        snapshot.segmentation_snapshot.known_at,
        decision_context.evidence_cutoff,
    )
    first_visible_at = max(required_times, default=default_time)
    closed_at = max(
        (result.closed_at for result in field_results),
        default=first_visible_at,
    )
    known_at = first_visible_at
    confidence = 1.0 if status == ViewStatus.COMPLETE.value else 0.5
    ordered_sources = sorted(
        source_refs.values(),
        key=lambda ref: (ref.object_ref, ref.fact_id, ref.fact_namespace),
    )
    field_manifest = [_field_summary(result) for result in field_results]
    core = {
        "schema_version": snapshot.schema_version,
        "view_id": view.view_id,
        "subject_key": subject.subject_key,
        "primary_field": subject.primary_field,
        "rule_versions": sorted(
            {result.rule_id: result.rule_version for result in field_results}.items()
        ),
        "payload": payload,
        "status": status,
        "source_refs": [ref.model_dump(mode="json") for ref in ordered_sources],
        "evidence_refs": sorted(evidence_refs),
        "field_evidence": {
            key: sorted(values) for key, values in sorted(field_evidence.items())
        },
        "fields": field_manifest,
        "unknown_refs": sorted(unknown_refs),
        "confidence": confidence,
        "first_visible_at": first_visible_at.isoformat(),
        "closed_at": closed_at.isoformat(),
        "known_at": known_at.isoformat(),
        "effective_at": (
            max(effective_values).isoformat() if effective_values else None
        ),
        "registry_digest": registry_digest,
    }
    fingerprint = canonical_hash(core)
    fact = DomainFactEnvelope(
        fact_id=f"domain-fact-{fingerprint[:24]}",
        view_id=view.view_id,
        view_status=status,
        fact_fingerprint=fingerprint,
        source_object_refs=ordered_sources,
        first_visible_at=first_visible_at,
        closed_at=closed_at,
        known_at=known_at,
        effective_at=max(effective_values) if effective_values else None,
        payload=payload,
        evidence_refs=sorted(evidence_refs),
        field_evidence={
            key: sorted(values) for key, values in sorted(field_evidence.items())
        },
        confidence=confidence,
    )
    for result in field_results:
        if result.status == ViewStatus.PARTIAL.value:
            unknown_refs.add(f"fact:{fact.fact_id}:field:{result.field_path}:partial")
    return fact, status, sorted(unknown_refs)


def _assemble_custom_container(
    snapshot: ObservationSnapshot,
    view: ProjectionViewDefinition,
    projection: Any,
    payload_schema: Mapping[str, Any],
    registry_digest: str,
    decision_context: ObservationDecisionContext,
) -> DomainViewContainer:
    rules_by_path = {rule.field_path: rule for rule in view.field_rules}
    facts: list[DomainFactEnvelope] = []
    subject_statuses: list[str] = []
    unknown_refs = set(projection.unknown_refs)
    all_field_results: list[FieldProjectionResult] = []
    for subject in projection.subjects:
        by_path = {result.field_path: result for result in subject.fields}
        checked: list[FieldProjectionResult] = []
        for rule in view.field_rules:
            result = by_path.get(rule.field_path)
            if result is None:
                result = _missing_field_result(
                    snapshot, subject, rule, decision_context
                )
            checked.append(
                _checked_field_result(
                    snapshot,
                    rule,
                    result,
                    payload_schema,
                    decision_context,
                )
            )
        all_field_results.extend(checked)
        fact, status, subject_unknown = _build_composite_fact(
            snapshot,
            view,
            subject,
            checked,
            payload_schema,
            registry_digest,
            decision_context,
        )
        subject_statuses.append(status)
        unknown_refs.update(subject_unknown)
        if fact is not None:
            facts.append(fact)

    if subject_statuses:
        status = _combine_status(subject_statuses)
    else:
        status = ViewStatus.UNKNOWN.value
        unknown_refs.add(f"view:{view.view_id}:triggered_without_facts")
    if projection.status is not None:
        status = max(
            status,
            projection.status,
            key=lambda value: FIELD_STATUS_RANK.get(
                value, FIELD_STATUS_RANK[ViewStatus.FAILED.value]
            ),
        )
    if not facts and status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }:
        status = ViewStatus.UNKNOWN.value
        unknown_refs.add(f"view:{view.view_id}:no_composite_fact")

    unique_facts: dict[str, DomainFactEnvelope] = {}
    for fact in facts:
        existing = unique_facts.get(fact.fact_id)
        if existing is None:
            unique_facts[fact.fact_id] = fact
            continue
        if (
            existing.payload != fact.payload
            or existing.view_status != fact.view_status
        ):
            status = ViewStatus.FAILED.value
            unknown_refs.add(
                f"fact:{fact.fact_id}:duplicate_content_conflict"
            )
            continue
        unique_facts[fact.fact_id] = existing.model_copy(
            update={
                "source_object_refs": sorted(
                    {
                        *existing.source_object_refs,
                        *fact.source_object_refs,
                    },
                    key=lambda ref: (
                        ref.object_ref,
                        ref.fact_id,
                        ref.fact_namespace,
                    ),
                ),
                "evidence_refs": sorted(
                    {*existing.evidence_refs, *fact.evidence_refs}
                ),
                "field_evidence": {
                    key: sorted(
                        set(existing.field_evidence.get(key, ()))
                        | set(fact.field_evidence.get(key, ()))
                    )
                    for key in sorted(
                        set(existing.field_evidence)
                        | set(fact.field_evidence)
                    )
                },
            }
        )
    facts = list(unique_facts.values())

    policy = {
        policy.status: policy for policy in view.status_policies
    } if hasattr(view, "status_policies") else {}
    del policy
    if status not in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }:
        facts = []

    source_refs = {
        (ref.object_ref, ref.fact_id, ref.fact_namespace): ref
        for fact in facts
        for ref in fact.source_object_refs
    }
    evidence_refs = {
        ref for fact in facts for ref in fact.evidence_refs
    }
    default_time = min(
        snapshot.segmentation_snapshot.known_at,
        decision_context.evidence_cutoff,
    )
    first_visible_at = min(
        (fact.first_visible_at for fact in facts), default=default_time
    )
    closed_at = max((fact.closed_at for fact in facts), default=default_time)
    known_at = min((fact.known_at for fact in facts), default=default_time)
    fact_ids = sorted(fact.fact_fingerprint for fact in facts)
    field_manifest = [_field_summary(result) for result in all_field_results]
    container_core = {
        "view_id": view.view_id,
        "view_status": status,
        "first_visible_at": first_visible_at.isoformat(),
        "closed_at": closed_at.isoformat(),
        "known_at": known_at.isoformat(),
        "source_object_refs": [
            ref.model_dump(mode="json")
            for ref in sorted(
                source_refs.values(),
                key=lambda ref: (ref.object_ref, ref.fact_id, ref.fact_namespace),
            )
        ],
        "facts": fact_ids,
        "field_results": field_manifest,
        "rule_versions": sorted(
            {rule.rule_id: rule.rule_version for rule in view.field_rules}.items()
        ),
        "unknown_refs": sorted(unknown_refs),
        "evidence_refs": sorted(evidence_refs),
        "confidence": 1.0 if status == ViewStatus.COMPLETE.value else 0.5,
        "registry_digest": registry_digest,
    }
    return DomainViewContainer(
        view_id=view.view_id,
        view_status=status,
        first_visible_at=first_visible_at,
        closed_at=closed_at,
        known_at=known_at,
        source_object_refs=sorted(
            source_refs.values(),
            key=lambda ref: (ref.object_ref, ref.fact_id, ref.fact_namespace),
        ),
        facts=sorted(facts, key=lambda fact: fact.fact_fingerprint),
        unknown_refs=sorted(unknown_refs),
        evidence_refs=sorted(evidence_refs),
        projection_fingerprint=canonical_hash(container_core),
    )


def project_domain_views(
    snapshot: ObservationSnapshot,
    fact_dictionary: FactDictionary,
    projection_registry: ProjectionRegistry,
    decision_context: ObservationDecisionContext,
) -> "DerivedDomainViews":
    from .contracts import DerivedDomainViews

    if (
        decision_context.decision_request_id != snapshot.decision_context.decision_request_id
        or decision_context.decision_time != snapshot.decision_context.decision_time
        or decision_context.evidence_cutoff != snapshot.decision_context.evidence_cutoff
    ):
        raise ValueError("decision_context does not match snapshot decision context")
    if decision_context.evidence_cutoff > decision_context.decision_time:
        raise ValueError("evidence_cutoff must not be later than decision_time")

    registry_report = validate_projection_registry(
        projection_registry,
        fact_dictionary=fact_dictionary,
    )
    if not registry_report.ok:
        details = "; ".join(
            f"{issue.code}: {issue.message}"
            for issue in registry_report.issues
        )
        raise ValueError(f"invalid projection registry: {details}")

    entries_by_selector: dict[str, list[FactDictionaryEntry]] = {}
    for entry in fact_dictionary.entries:
        entries_by_selector.setdefault(entry.selector, []).append(entry)
    payload_schema = json.loads(
        DEFAULT_PAYLOAD_SCHEMA_PATH.read_text(encoding="utf-8")
    )
    registry_digest = projection_registry_digest(projection_registry)
    status_policies = {
        policy.status: policy for policy in projection_registry.status_policies
    }
    containers: dict[str, DomainViewContainer] = {}

    for view in _ordered_views(projection_registry):
        if view.trigger is not None:
            trigger = TRIGGERS.get(view.trigger)
            if trigger is None:
                raise ValueError(
                    f"unregistered domain view trigger: {view.trigger!r} for {view.view_id}"
                )
            if not trigger(snapshot):
                containers[view.view_id] = empty_view(
                    snapshot,
                    view.view_id,
                    ViewStatus.NOT_APPLICABLE.value,
                    registry_digest,
                )
                continue
        if view.projector is not None:
            projector = PROJECTORS.get(view.projector)
            if projector is None:
                raise ValueError(
                    f"unregistered domain view projector: {view.projector!r}"
                )
            projection = projector.project(
                snapshot,
                view.view_id,
                registry_digest,
                view.field_rules,
                payload_schema,
            )
            containers[view.view_id] = _assemble_custom_container(
                snapshot,
                view,
                projection,
                payload_schema,
                registry_digest,
                decision_context,
            )
            continue
        rule_results = [
            _evaluate_rule(
                snapshot,
                rule,
                entries_by_selector,
                decision_context,
                payload_schema,
            )
            for rule in view.field_rules
        ]
        fact_records: list[tuple[ProjectionFieldRule, DomainFactEnvelope]] = []
        for rule, result in zip(view.field_rules, rule_results, strict=True):
            if result.payload is None or result.status not in {
                ViewStatus.COMPLETE.value,
                ViewStatus.PARTIAL.value,
            }:
                continue
            fact_records.append(
                (
                    rule,
                    _build_fact(
                        snapshot,
                        view.view_id,
                        rule,
                        result,
                        registry_digest,
                    ),
                )
            )
        facts = _merge_field_facts(
            snapshot,
            view.view_id,
            fact_records,
            registry_digest,
        )
        valid_facts = []
        invalid_refs = []
        for fact in facts:
            error = _validated_payload(payload_schema, view.view_id, fact.payload)
            if error is None:
                valid_facts.append(fact)
            else:
                invalid_refs.append(f"fact:{fact.fact_id}:payload_schema_invalid")
        facts = valid_facts
        if invalid_refs:
            status = ViewStatus.UNKNOWN.value
        else:
            status = _combine_status([result.status for result in rule_results])
        unknown_refs = {
            ref for result in rule_results for ref in result.unknown_refs
        }
        unknown_refs.update(invalid_refs)
        owner_semantic_issues = _missing_owner_semantics(snapshot, view)
        if owner_semantic_issues and status != ViewStatus.FAILED.value:
            status = ViewStatus.UNKNOWN.value
            unknown_refs.update(owner_semantic_issues)

        for dependency in view.depends_on_view_ids:
            dependency_container = containers[dependency]
            dependency_status = dependency_container.view_status
            if dependency_status == ViewStatus.FAILED.value:
                status = ViewStatus.FAILED.value
            elif dependency_status == ViewStatus.UNKNOWN.value:
                if status != ViewStatus.FAILED.value:
                    status = ViewStatus.UNKNOWN.value
            elif dependency_status == ViewStatus.PARTIAL.value:
                if status == ViewStatus.COMPLETE.value:
                    status = ViewStatus.PARTIAL.value
            if dependency_status in {
                ViewStatus.FAILED.value,
                ViewStatus.UNKNOWN.value,
                ViewStatus.PARTIAL.value,
            }:
                unknown_refs.add(
                    f"view:{view.view_id}:dependency:{dependency}:{dependency_status}"
                )

        if not facts and not unknown_refs:
            if view.empty_facts_policy.trigger:
                status = view.empty_facts_policy.view_status
                unknown_refs.add(f"view:{view.view_id}:empty_facts_triggered")
            else:
                status = view.empty_facts_policy.view_status

        policy = status_policies[status]
        if not policy.allows_facts:
            facts = []

        source_refs = {
            ref.fact_id: ref
            for result in rule_results
            for ref in result.source_refs
        }
        evidence_refs = {
            ref for result in rule_results for ref in result.evidence_refs
        }
        fact_known = [result.known_at for result in rule_results]
        default_first, default_closed, default_known = _empty_times(snapshot)
        first_visible_at = min(
            (result.first_visible_at for result in rule_results),
            default=default_first,
        )
        closed_at = max(
            (result.closed_at for result in rule_results),
            default=default_closed,
        )
        known_at = min(fact_known, default=default_known)
        container_core = {
            "view_id": view.view_id,
            "view_status": status,
            "first_visible_at": first_visible_at.isoformat(),
            "closed_at": closed_at.isoformat(),
            "known_at": known_at.isoformat(),
            "source_object_refs": [
                ref.model_dump(mode="json")
                for ref in sorted(
                    source_refs.values(),
                    key=lambda ref: (ref.object_ref, ref.fact_id),
                )
            ],
            "facts": [
                fact.fact_fingerprint for fact in facts
            ],
            "unknown_refs": sorted(unknown_refs),
            "evidence_refs": sorted(evidence_refs),
            "registry_digest": registry_digest,
        }
        containers[view.view_id] = DomainViewContainer(
            view_id=view.view_id,
            view_status=status,
            first_visible_at=first_visible_at,
            closed_at=closed_at,
            known_at=known_at,
            source_object_refs=sorted(
                source_refs.values(),
                key=lambda ref: (ref.object_ref, ref.fact_id),
            ),
            facts=facts,
            unknown_refs=sorted(unknown_refs),
            evidence_refs=sorted(evidence_refs),
            projection_fingerprint=canonical_hash(container_core),
        )

    return deep_freeze_model(DerivedDomainViews(**containers))
