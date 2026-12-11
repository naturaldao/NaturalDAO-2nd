from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping, Sequence

from pydantic import BaseModel

from .contracts import (
    FactNamespace,
    FactRef,
    FeatureInputFact,
    canonical_hash,
)
from .decision_expression import (
    UNKNOWN,
    ExpressionRuntimeContext,
    TruthValue,
    evaluate_expression,
    is_unknown_value,
)
from .fact_dictionary import FactDictionary, FactDictionaryEntry, parse_selector
from .feature_manifest import FeatureManifest
from .observation_contracts import Event, ObservationSnapshot


VIEW_TYPES = {
    "relationships",
    "harm_rights",
    "influences",
    "governance",
    "ai_roles",
    "productions",
    "ecologies",
    "repairs",
    "positive_connections",
}

OBJECT_COLLECTIONS = {
    "event": "events",
    "claim": "claims",
    "resource": "resources",
    "entity": "entities",
    "proposition": "propositions",
    "outcome": "outcomes",
    "consent": "consents",
    "authorization": "authorizations",
    "permission_scope": "permission_scopes",
    "membership": "memberships",
    "condition": "conditions",
    "edge": "edges",
    "document": "documents",
    "document_set": "document_sets",
}

OBJECT_ID_FIELDS = {
    "event": "event_id",
    "claim": "claim_id",
    "resource": "resource_id",
    "entity": "entity_id",
    "proposition": "proposition_id",
    "outcome": "outcome_id",
    "consent": "consent_id",
    "authorization": "grant_id",
    "permission_scope": "permission_scope_id",
    "membership": "membership_id",
    "condition": "condition_id",
    "edge": "edge_id",
    "document": "document_id",
    "document_set": "document_set_id",
}


@dataclass(frozen=True)
class ScopeFactResolution:
    fact_id: str
    runtime_path: str
    source_layer: str
    state: str
    value: Any
    source_refs: tuple[FactRef, ...]
    evidence_ids: tuple[str, ...]
    reason: str | None = None

    @property
    def blocking(self) -> bool:
        return self.state in {"missing", "conflict", "unknown"}

    def fingerprint(self) -> str:
        return canonical_hash(
            {
                "fact_id": self.fact_id,
                "runtime_path": self.runtime_path,
                "source_layer": self.source_layer,
                "state": self.state,
                "value": self.value,
                "source_refs": [ref.model_dump(mode="json") for ref in self.source_refs],
                "evidence_ids": list(self.evidence_ids),
                "reason": self.reason,
            }
        )


def _as_mapping(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="python")
    return value


def _extract_tokens(value: Any, tokens: Sequence[str]) -> list[Any]:
    if not tokens:
        return [value]
    token, *remaining = tokens
    value = _as_mapping(value)
    if token == "*":
        if isinstance(value, Mapping):
            values = list(value.values())
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            values = list(value)
        else:
            return []
        result: list[Any] = []
        for item in values:
            result.extend(_extract_tokens(item, remaining))
        return result
    if isinstance(value, Mapping):
        if token not in value:
            return []
        return _extract_tokens(value[token], remaining)
    if hasattr(value, token):
        return _extract_tokens(getattr(value, token), remaining)
    return []


def _path_exists(value: Any, tokens: Sequence[str]) -> bool:
    if not tokens:
        return True
    token, *remaining = tokens
    value = _as_mapping(value)
    if token == "*":
        if isinstance(value, Mapping):
            values = list(value.values())
        elif isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            values = list(value)
        else:
            return False
        return not values or any(_path_exists(item, remaining) for item in values)
    if isinstance(value, Mapping):
        return token in value and _path_exists(value[token], remaining)
    if hasattr(value, token):
        return _path_exists(getattr(value, token), remaining)
    return False


def _flatten(values: Sequence[Any]) -> list[Any]:
    result: list[Any] = []
    for value in values:
        if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
            result.extend(value)
        else:
            result.append(value)
    return result


def _object_id(value: Any) -> str | None:
    if value is None:
        return None
    for field in OBJECT_ID_FIELDS.values():
        candidate = getattr(value, field, None)
        if candidate is not None:
            return str(candidate)
    return None


def _source_object_ids(fact: FeatureInputFact) -> set[str]:
    return {ref.object_ref for ref in fact.source_object_refs}


def _field_evidence(
    snapshot: ObservationSnapshot,
    record: Any,
    *,
    type_name: str,
    tokens: Sequence[str],
) -> set[str]:
    field_path = ".".join(tokens)
    object_id = _object_id(record)
    canonical = (
        f"{type_name}.{object_id}.{field_path}"
        if object_id is not None
        else f"{type_name}.{field_path}"
    )
    evidence: set[str] = set()
    for path, refs in (getattr(record, "field_evidence", None) or {}).items():
        if (
            path == field_path
            or path.endswith(f".{field_path}")
            or path.endswith(f".{tokens[-1]}")
        ):
            evidence.update(refs)
    for path, refs in snapshot.field_evidence.items():
        if path == canonical:
            evidence.update(refs)
    return evidence


def _scope_runtime(
    snapshot: ObservationSnapshot,
    scope: Any,
) -> ExpressionRuntimeContext:
    relation_ids = tuple(getattr(scope, "discourse_relation_ids", ()))
    return ExpressionRuntimeContext(
        evaluation_scope_kind=str(
            getattr(scope, "evaluation_scope_kind", "")
        ),
        evaluation_scope_id=getattr(scope, "evaluation_scope_id", None),
        object_ref=getattr(scope, "object_ref", None),
        segment_ids=frozenset(getattr(scope, "segment_ids", ())),
        discourse_relation_ids=frozenset(relation_ids),
        discourse_relations=tuple(snapshot.discourse_relations),
    )


def _lookup_object(snapshot: ObservationSnapshot, value: Any) -> Any | None:
    if isinstance(value, BaseModel):
        return value
    if not isinstance(value, str):
        return None
    for collection_name in OBJECT_COLLECTIONS.values():
        for item in getattr(snapshot, collection_name, ()):
            for field in OBJECT_ID_FIELDS.values():
                if getattr(item, field, None) == value:
                    return item
    return None


def _selection_facts(value: Any, index: int, selector: str) -> dict[str, Any]:
    payload = _as_mapping(value)
    facts: dict[str, Any] = {
        selector: value,
        "item": payload,
        f"item.{index}": payload,
        "candidate": payload,
    }
    if isinstance(payload, Mapping):
        for key, child in payload.items():
            facts[f"item.{key}"] = child
            facts.setdefault(str(key), child)
    return facts


def _walk_string_refs(value: Any, key: str = "") -> set[str]:
    refs: set[str] = set()
    reference_key = key.endswith(("_ref", "_refs", "_ids")) or key in {
        "event_refs",
        "claim_refs",
        "target",
        "participants",
        "affected",
        "decision_maker",
    }
    if isinstance(value, Mapping):
        for known in value.get("known", ()):
            if isinstance(known, Mapping) and isinstance(known.get("object_ref"), str):
                refs.add(known["object_ref"])
        for child_key, child in value.items():
            refs.update(_walk_string_refs(child, str(child_key)))
    elif isinstance(value, (list, tuple, set)):
        for child in value:
            refs.update(_walk_string_refs(child, key))
    elif isinstance(value, str) and reference_key:
        refs.add(value)
    return refs


def _owner(snapshot: ObservationSnapshot, scope: Any) -> Any | None:
    scope_id = getattr(scope, "evaluation_scope_id", None) or getattr(
        scope, "object_ref", None
    )
    if scope_id is None:
        return None
    for collection_name in OBJECT_COLLECTIONS.values():
        for item in getattr(snapshot, collection_name, ()):
            for field in OBJECT_ID_FIELDS.values():
                if getattr(item, field, None) == scope_id:
                    return item
    view_name = str(getattr(scope, "evaluation_scope_kind", ""))
    if view_name == "relationship":
        return next(
            (item for item in snapshot.events if item.event_id == scope_id), None
        )
    return None


def _ref_for(
    snapshot: ObservationSnapshot,
    namespace: FactNamespace,
    fact_id: str,
    object_ref: str,
) -> FactRef:
    return FactRef(
        fact_namespace=namespace,
        fact_id=fact_id,
        object_ref=object_ref,
        schema_version=snapshot.schema_version,
    )


def _resolve_view_value(
    snapshot: ObservationSnapshot,
    *,
    view_id: str,
    tokens: Sequence[str],
    owner: Any,
    fact_id: str,
    cutoff: datetime,
    source_object_ids: set[str] | None = None,
    scope: Any = None,
) -> tuple[list[Any], list[FactRef], list[str], datetime | None, bool]:
    if view_id not in VIEW_TYPES or not hasattr(snapshot.derived_domain_views, view_id):
        return [], [], [], None, False
    container = getattr(snapshot.derived_domain_views, view_id)
    if str(container.view_status) not in {"complete", "partial"}:
        return [], [], [], None, False
    owner_id = next(
        (
            str(getattr(owner, field))
            for field in OBJECT_ID_FIELDS.values()
            if owner is not None and getattr(owner, field, None) is not None
        ),
        "global",
    )
    owner_ids = {
        str(getattr(owner, field))
        for field in OBJECT_ID_FIELDS.values()
        if owner is not None and getattr(owner, field, None) is not None
    }
    scope_refs = tuple(getattr(scope, "view_fact_refs", ()) or ()) if scope is not None else ()
    scope_fact_ids = {str(ref.fact_id) for ref in scope_refs}
    if not owner_ids and not scope_fact_ids:
        return [], [], [], None, False
    values: list[Any] = []
    refs: list[FactRef] = []
    evidence: list[str] = []
    known_at: datetime | None = None
    found = False
    for fact in container.facts:
        if fact.known_at > cutoff:
            continue
        admitted = {ref.object_ref for ref in fact.source_object_refs}
        admitted.update(_walk_string_refs(fact.payload))
        if source_object_ids and not source_object_ids.intersection(admitted):
            continue
        if scope_fact_ids and fact.fact_id in scope_fact_ids:
            pass
        elif owner_ids and not owner_ids.intersection(admitted):
            continue
        if not _path_exists(fact.payload, tokens):
            continue
        field_values = _extract_tokens(fact.payload, tokens)
        found = True
        values.extend(field_values)
        refs.append(
            _ref_for(
                snapshot,
                FactNamespace.DOMAIN_VIEW,
                fact.fact_id,
                owner_id if owner_ids else str(getattr(scope, "object_ref", fact.fact_id)),
            )
        )
        evidence.extend(fact.evidence_refs)
        field_path = ".".join(tokens)
        for path, field_refs in fact.field_evidence.items():
            if path == field_path or path.endswith(f".{field_path}"):
                evidence.extend(field_refs)
        fact_known = getattr(fact, "known_at", None)
        if fact_known is not None:
            known_at = fact_known if known_at is None else max(known_at, fact_known)
    evidence_by_id = {
        item.evidence_id: item for item in snapshot.evidence_index
    }
    visible_evidence = sorted(
        {
            evidence_id
            for evidence_id in evidence
            if evidence_id in evidence_by_id
            and evidence_by_id[evidence_id].known_at <= cutoff
        }
    )
    return _flatten(values), refs, visible_evidence, known_at, found


def _candidate_objects(
    snapshot: ObservationSnapshot,
    type_name: str,
    owner: Any,
) -> list[Any]:
    collection_name = OBJECT_COLLECTIONS.get(type_name)
    if collection_name is None:
        return []
    candidates = list(getattr(snapshot, collection_name, ()))
    owner_type = {
        "entity": "Entity",
        "event": "Event",
        "claim": "Claim",
        "resource": "Resource",
        "proposition": "Proposition",
        "outcome": "Outcome",
        "consent": "Consent",
        "authorization": "Authorization",
        "permission_scope": "PermissionScope",
        "membership": "Membership",
        "condition": "Condition",
        "edge": "Edge",
        "document": "DocumentRecord",
        "document_set": "DocumentSet",
    }.get(type_name)
    if owner is None:
        return []
    if type(owner).__name__ == owner_type:
        return [owner] if owner is not None else candidates
    owner_id = next(
        (
            str(getattr(owner, field))
            for field in OBJECT_ID_FIELDS.values()
            if getattr(owner, field, None) is not None
        ),
        None,
    )
    if type_name == "resource" and isinstance(owner, Event):
        resource_ids = {
            member.object_ref for member in owner.resource_refs.known
        }
        return [item for item in candidates if item.resource_id in resource_ids]
    if type_name == "entity" and isinstance(owner, Event):
        entity_ids = {
            member.object_ref
            for participant in owner.participants
            for member in participant.member_set.known
        }
        return [item for item in candidates if item.entity_id in entity_ids]
    if type_name == "proposition" and isinstance(owner, Event):
        return [
            item
            for item in candidates
            if item.proposition_id == owner.proposition_id
        ]
    if type_name == "proposition" and hasattr(owner, "proposition_id"):
        return [
            item
            for item in candidates
            if item.proposition_id == owner.proposition_id
        ]
    if type_name == "outcome" and isinstance(owner, Event):
        outcome_ids = set(owner.outcome_refs)
        return [item for item in candidates if item.outcome_id in outcome_ids]
    if type_name == "claim" and isinstance(owner, Event):
        claim_ids = set(owner.claim_refs)
        return [item for item in candidates if item.claim_id in claim_ids]
    if type_name == "authorization" and isinstance(owner, Event):
        return [
            item
            for item in candidates
            if item.grant_event_id == owner.event_id
        ]
    if type_name == "consent" and isinstance(owner, Event):
        return [
            item
            for item in candidates
            if item.consent_event_id == owner.event_id
        ]
    if type_name == "permission_scope" and isinstance(owner, Event):
        scope_ids = {
            item.permission_scope_id
            for item in snapshot.authorizations
            if item.grant_event_id == owner.event_id
        }
        return [
            item
            for item in candidates
            if item.permission_scope_id in scope_ids
        ]
    owner_id_values = {owner_id} if owner_id is not None else set()
    linked: list[Any] = []
    for candidate in candidates:
        data = candidate.model_dump(mode="python")
        values = {
            value
            for value in _flatten(list(data.values()))
            if isinstance(value, str)
        }
        if owner_id_values.intersection(values):
            linked.append(candidate)
    if type_name == "proposition" and isinstance(owner, (Event, type(None))) and owner is not None:
        proposition_id = getattr(owner, "proposition_id", None)
        linked = [item for item in candidates if item.proposition_id == proposition_id]
    if type_name == "outcome" and owner is not None:
        outcome_refs = set(getattr(owner, "outcome_refs", ()))
        if outcome_refs:
            linked = [item for item in candidates if item.outcome_id in outcome_refs]
    return linked


def _visible_evidence_ids(
    snapshot: ObservationSnapshot,
    refs: Sequence[str],
    cutoff: datetime,
) -> list[str]:
    evidence_by_id = {
        item.evidence_id: item for item in snapshot.evidence_index
    }
    return sorted(
        {
            ref
            for ref in refs
            if ref in evidence_by_id
            and evidence_by_id[ref].known_at <= cutoff
        }
    )


def _candidate_values(
    snapshot: ObservationSnapshot,
    *,
    parsed: Any,
    owner: Any,
    cutoff: datetime,
    source_object_ids: set[str] | None = None,
) -> tuple[list[Any], list[FactRef], list[str], datetime | None, list[str], bool]:
    values: list[Any] = []
    refs: list[FactRef] = []
    evidence: list[str] = []
    known_times: list[datetime] = []
    excluded: list[str] = []
    found = False
    candidates = _candidate_objects(snapshot, str(parsed.type_name), owner)
    if source_object_ids:
        candidates = [
            candidate
            for candidate in candidates
            if _object_id(candidate) in source_object_ids
        ]
    for candidate in candidates:
        known_at = getattr(candidate, "known_at", None)
        if known_at is not None and known_at > cutoff:
            object_id = next(
                (
                    getattr(candidate, field, None)
                    for field in OBJECT_ID_FIELDS.values()
                    if getattr(candidate, field, None) is not None
                ),
                type(candidate).__name__,
            )
            excluded.append(f"{parsed.type_name}:{object_id}")
            continue
        if not _path_exists(candidate, parsed.tokens):
            continue
        candidate_values = _extract_tokens(candidate, parsed.tokens)
        found = True
        values.extend(candidate_values)
        object_id = next(
            (
                str(getattr(candidate, field))
                for field in OBJECT_ID_FIELDS.values()
                if getattr(candidate, field, None) is not None
            ),
            str(parsed.type_name),
        )
        refs.append(
            _ref_for(
                snapshot,
                FactNamespace.SHARED,
                parsed.raw,
                object_id,
            )
        )
        evidence.extend(
            _visible_evidence_ids(
                snapshot,
                getattr(candidate, "evidence_refs", ()),
                cutoff,
            )
        )
        evidence.extend(
            _visible_evidence_ids(
                snapshot,
                _field_evidence(
                    snapshot,
                    candidate,
                    type_name=str(parsed.type_name),
                    tokens=parsed.tokens,
                ),
                cutoff,
            )
        )
        if known_at is not None:
            known_times.append(known_at)
    return (
        _flatten(values),
        refs,
        sorted(set(evidence)),
        max(known_times) if known_times else None,
        excluded,
        found,
    )


def _evaluate_quantifier(fact: FeatureInputFact, values: list[Any], found: bool) -> str | None:
    if not found:
        return None
    if fact.quantifier == "exists":
        return None
    if fact.quantifier == "none":
        return None if not values else "quantifier_none_failed"
    if fact.quantifier in {"count_ge", "count_eq"}:
        if (
            len(values) == 1
            and isinstance(values[0], (int, float))
            and not isinstance(values[0], bool)
        ):
            # A scalar integer is already a count. The decision row compares
            # that value with its own threshold; applying the contract
            # threshold again would turn a known count into a phantom conflict.
            return None
        count = (
            len(values)
        )
        threshold = fact.count_threshold or 0
        if fact.quantifier == "count_ge" and count < threshold:
            return "quantifier_count_below_threshold"
        if fact.quantifier == "count_eq" and count != threshold:
            return "quantifier_count_not_equal"
        return None
    if fact.quantifier == "all":
        return None if values and all(bool(value) for value in values) else "quantifier_all_failed"
    if fact.quantifier == "explicit_custom":
        raise ValueError(
            f"unsupported explicit_custom quantifier for {fact.fact_id}"
        )
    raise ValueError(
        f"unsupported quantifier {fact.quantifier!r} for {fact.fact_id}"
    )


def _resolve_fact(
    snapshot: ObservationSnapshot,
    *,
    fact: FeatureInputFact,
    entry: FactDictionaryEntry | None,
    scope: Any,
    owner: Any,
    typed_helper_paths: set[str],
) -> ScopeFactResolution:
    cutoff = snapshot.decision_context.evidence_cutoff
    parsed = parse_selector(entry.selector) if entry is not None else None
    runtime_path = fact.selector
    values: list[Any] = []
    refs: list[FactRef] = []
    evidence: list[str] = []
    known_at: datetime | None = None
    reason: str | None = None
    found = False

    if parsed is not None and parsed.type_name == "feature_helper_facts":
        runtime_path = ".".join(parsed.tokens)
        scope_facts = getattr(scope, "facts", {})
        if runtime_path in scope_facts:
            found = True
            values = [scope_facts[runtime_path]]
            refs = [
                _ref_for(
                    snapshot,
                    FactNamespace.DERIVED,
                    entry.fact_id if entry is not None else fact.fact_id,
                    str(getattr(scope, "object_ref", "scope")),
                )
            ]
            evidence = list(getattr(scope, "evidence_ids", ()))
            known_at = getattr(scope, "known_at", None)
    elif parsed is not None and parsed.type_name in VIEW_TYPES:
        runtime_path = f"domain_view.{parsed.type_name}.{'.'.join(parsed.tokens)}"
        values, refs, evidence, known_at, found = _resolve_view_value(
            snapshot,
            view_id=parsed.type_name,
            tokens=parsed.tokens,
            owner=owner,
            fact_id=fact.selector,
            cutoff=cutoff,
            source_object_ids=_source_object_ids(fact),
            scope=scope,
        )
    elif parsed is not None:
        runtime_path = fact.selector
        values, refs, evidence, known_at, excluded, found = _candidate_values(
            snapshot,
            parsed=parsed,
            owner=owner,
            cutoff=cutoff,
            source_object_ids=_source_object_ids(fact),
        )
        if excluded and not values:
            reason = "future_evidence_excluded"
    else:
        reason = "fact_dictionary_entry_missing"

    if str(fact.known_at_gate) != "evidence_cutoff":
        raise ValueError(
            f"unsupported known_at_gate {fact.known_at_gate!r} for {fact.fact_id}"
        )
    if str(fact.conflict_policy) != "to_unknown":
        raise ValueError(
            f"unsupported conflict_policy {fact.conflict_policy!r} for {fact.fact_id}"
        )
    if str(fact.missing_policy) == "explicit_custom":
        raise ValueError(
            f"unsupported missing_policy explicit_custom for {fact.fact_id}"
        )
    if fact.evidence_threshold not in {"present", "optional"}:
        raise ValueError(
            f"unsupported evidence_threshold {fact.evidence_threshold!r} "
            f"for {fact.fact_id}"
        )

    unknown_values = [value for value in values if is_unknown_value(value)]
    values = [value for value in values if not is_unknown_value(value)]
    runtime = _scope_runtime(snapshot, scope)
    selection_unknown = False
    if found and fact.selection_predicate is not None:
        selected: list[Any] = []
        selected_ids: set[str] = set()
        selected_evidence: set[str] = set()
        for index, value in enumerate(values):
            selection_value = _lookup_object(snapshot, value) or value
            selection_result = evaluate_expression(
                fact.selection_predicate,
                _selection_facts(selection_value, index, fact.selector),
                runtime=runtime,
            )
            if selection_result.value == TruthValue.TRUE:
                selected.append(value)
                selected_object = _lookup_object(snapshot, value)
                if selected_object is None:
                    continue
                selected_id = _object_id(selected_object)
                if selected_id is None:
                    continue
                selected_ids.add(selected_id)
                selected_ref = _ref_for(
                    snapshot,
                    FactNamespace.SHARED,
                    parsed.raw if parsed is not None else fact.selector,
                    selected_id,
                )
                if selected_ref not in refs:
                    refs.append(selected_ref)
                selected_evidence.update(
                    _visible_evidence_ids(
                        snapshot,
                        getattr(selected_object, "evidence_refs", ()),
                        cutoff,
                    )
                )
                selected_evidence.update(
                    _visible_evidence_ids(
                        snapshot,
                        _field_evidence(
                            snapshot,
                            selected_object,
                            type_name=(
                                str(parsed.type_name)
                                if parsed is not None
                                else "object"
                            ),
                            tokens=parsed.tokens if parsed is not None else (),
                        ),
                        cutoff,
                    )
                )
            elif selection_result.value == TruthValue.UNKNOWN:
                selection_unknown = True
        values = selected
        if selected_ids:
            refs = [ref for ref in refs if ref.object_ref in selected_ids]
            evidence = sorted(selected_evidence)

    if selection_unknown:
        return ScopeFactResolution(
            fact_id=fact.fact_id,
            runtime_path=runtime_path,
            source_layer=str(fact.source_layer),
            state="unknown",
            value=values[0] if len(values) == 1 else values,
            source_refs=tuple(refs),
            evidence_ids=tuple(sorted(set(evidence))),
            reason="selection_predicate_unknown",
        )
    if unknown_values:
        return ScopeFactResolution(
            fact_id=fact.fact_id,
            runtime_path=runtime_path,
            source_layer=str(fact.source_layer),
            state="unknown" if fact.required else "optional_missing",
            value=UNKNOWN,
            source_refs=tuple(refs),
            evidence_ids=tuple(sorted(set(evidence))),
            reason=(
                "unknown_value_in_source"
                if fact.required
                else "optional_unknown_value_in_source"
            ),
        )

    scalar_values = {
        str(value)
        for value in values
        if value is not None
        and not isinstance(value, Mapping)
        and not isinstance(value, (list, tuple, set, BaseModel))
    }
    if (
        found
        and fact.cardinality in {"one", "zero_or_one"}
        and len(scalar_values) > 1
    ):
        return ScopeFactResolution(
            fact_id=fact.fact_id,
            runtime_path=runtime_path,
            source_layer=str(fact.source_layer),
            state="conflict",
            value=values,
            source_refs=tuple(refs),
            evidence_ids=tuple(sorted(set(evidence))),
            reason="cardinality_conflict",
        )
    if found and fact.allowed_values is not None:
        invalid = [
            value
            for value in values
            if value is not None and str(value) not in fact.allowed_values
        ]
        if invalid:
            return ScopeFactResolution(
                fact_id=fact.fact_id,
                runtime_path=runtime_path,
                source_layer=str(fact.source_layer),
                state="conflict",
                value=values,
                source_refs=tuple(refs),
                evidence_ids=tuple(sorted(set(evidence))),
                reason="value_not_allowed",
            )
    quantifier_reason = _evaluate_quantifier(fact, values, found)
    if quantifier_reason is not None:
        conflict_value: Any = values
        if fact.quantifier in {"count_ge", "count_eq"}:
            conflict_value = (
                int(values[0])
                if len(values) == 1
                and isinstance(values[0], (int, float))
                and not isinstance(values[0], bool)
                else len(values)
            )
        return ScopeFactResolution(
            fact_id=fact.fact_id,
            runtime_path=runtime_path,
            source_layer=str(fact.source_layer),
            state="conflict",
            value=conflict_value,
            source_refs=tuple(refs),
            evidence_ids=tuple(sorted(set(evidence))),
            reason=quantifier_reason,
        )
    if not found:
        optional = not fact.required
        if parsed is not None and parsed.type_name in VIEW_TYPES:
            typed_scope_facts = getattr(scope, "facts", {})
            typed_view_fallback = bool(
                getattr(scope, "typed_fallback_allowed", False)
                or getattr(scope, "explicit_fixture_facts", False)
            ) and any(
                str(path) in typed_helper_paths
                and not is_unknown_value(value)
                for path, value in typed_scope_facts.items()
            )
            optional = optional or typed_view_fallback
        if optional:
            state = "optional_missing"
            missing_value: Any = None
        elif str(fact.missing_policy) == "not_applicable":
            state = "not_applicable"
            missing_value = UNKNOWN
        elif str(fact.missing_policy) in {"unknown", "review"}:
            state = "missing"
            missing_value = UNKNOWN
        else:
            raise ValueError(
                f"unsupported missing_policy {fact.missing_policy!r} "
                f"for {fact.fact_id}"
            )
        return ScopeFactResolution(
            fact_id=fact.fact_id,
            runtime_path=runtime_path,
            source_layer=str(fact.source_layer),
            state=state,
            value=missing_value,
            source_refs=tuple(refs),
            evidence_ids=tuple(sorted(set(evidence))),
            reason=reason or "required_fact_not_found",
        )
    if fact.evidence_threshold != "optional" and not evidence:
        return ScopeFactResolution(
            fact_id=fact.fact_id,
            runtime_path=runtime_path,
            source_layer=str(fact.source_layer),
            state="unknown",
            value=values[0] if len(values) == 1 else values,
            source_refs=tuple(refs),
            evidence_ids=(),
            reason="evidence_threshold_not_met",
        )
    if fact.quantifier in {"count_ge", "count_eq"}:
        result_value: Any = (
            int(values[0])
            if len(values) == 1
            and isinstance(values[0], (int, float))
            and not isinstance(values[0], bool)
            else len(values)
        )
    elif fact.quantifier == "all":
        result_value = bool(values) and all(bool(value) for value in values)
    elif fact.quantifier == "none":
        result_value = not values
    else:
        result_value = (
            values[0]
            if fact.cardinality in {"one", "zero_or_one"} and values
            else values
        )
    if fact.type == "boolean" and values and fact.quantifier == "exists":
        result_value = (
            any(bool(value) for value in values)
        )
    return ScopeFactResolution(
        fact_id=fact.fact_id,
        runtime_path=runtime_path,
        source_layer=str(fact.source_layer),
        state="available",
        value=result_value,
        source_refs=tuple(refs),
        evidence_ids=tuple(sorted(set(evidence))),
        reason=reason,
    )


def resolve_scope_fact_contract(
    snapshot: ObservationSnapshot,
    manifest: FeatureManifest,
    scope: Any,
    fact_dictionary: FactDictionary,
) -> tuple[ScopeFactResolution, ...]:
    entries: dict[str, FactDictionaryEntry] = {}
    for entry in fact_dictionary.entries:
        entries[entry.fact_id] = entry
        entries[entry.selector] = entry
    owner = _owner(snapshot, scope)
    typed_helper_paths: set[str] = set()
    for contract in manifest.required_fact_sets:
        for fact in contract.facts:
            entry = entries.get(fact.selector) or entries.get(fact.fact_id)
            if entry is None:
                continue
            parsed = parse_selector(entry.selector)
            if parsed.type_name == "feature_helper_facts":
                typed_helper_paths.add(".".join(parsed.tokens))
    results = [
        _resolve_fact(
            snapshot,
            fact=fact,
            entry=entries.get(fact.selector),
            scope=scope,
            owner=owner,
            typed_helper_paths=typed_helper_paths,
        )
        for contract in manifest.required_fact_sets
        for fact in contract.facts
    ]
    return tuple(sorted(results, key=lambda item: item.fact_id))


def overlay_scope_facts(
    facts: Mapping[str, Any],
    resolutions: Sequence[ScopeFactResolution],
    *,
    preserve_existing: bool = False,
) -> tuple[dict[str, Any], list[str], list[str]]:
    resolved = dict(facts)
    missing: set[str] = set()
    conflicts: set[str] = set()
    for resolution in resolutions:
        path = resolution.runtime_path
        if resolution.state == "available":
            if preserve_existing and path in resolved:
                continue
            if path in resolved or "." in path:
                resolved[path] = resolution.value
        elif resolution.state == "conflict":
            resolved[path] = UNKNOWN
            conflicts.add(path)
        elif resolution.state == "missing":
            resolved[path] = UNKNOWN
            missing.add(path)
        elif resolution.state == "unknown":
            resolved[path] = UNKNOWN
            missing.add(path)
        elif resolution.state == "not_applicable":
            resolved[path] = UNKNOWN
    return resolved, sorted(missing), sorted(conflicts)
