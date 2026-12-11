from __future__ import annotations

import copy
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .contracts import canonical_hash
from .consensus_policy import severity_for_path, split_path
from .model_runtime import V6ModelAdapter, complete_with_one_repair
from .observation_contracts import CanonicalActionFamily


@dataclass(frozen=True)
class ConsensusConflict:
    path: str
    severity: str
    candidate_values: tuple[str, ...]
    votes: tuple[int, ...]
    value_votes: tuple[Mapping[str, Any], ...] = ()
    max_votes: int = 0
    object_key: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "severity": self.severity,
            "candidate_values": list(self.candidate_values),
            "votes": list(self.votes),
            "value_votes": [dict(item) for item in self.value_votes],
            "max_votes": self.max_votes,
        }


@dataclass(frozen=True)
class FieldVote:
    path: str
    severity: str
    values: tuple[Mapping[str, Any], ...]
    max_votes: int
    majority_value: str | None

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "severity": self.severity,
            "values": [dict(item) for item in self.values],
            "max_votes": self.max_votes,
            "majority_value": self.majority_value,
        }


@dataclass(frozen=True)
class ConsensusSignature:
    pass_name: str
    view: Mapping[str, Any]
    collections: Mapping[str, tuple[Mapping[str, Any], ...]]
    object_keys: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def digest(self) -> str:
        return canonical_hash(_norm(self.view))


@dataclass(frozen=True)
class ConsensusDecision:
    pass_name: str
    status: str
    candidate_count: int
    candidate_hashes: tuple[str, ...]
    signature_hashes: tuple[str, ...]
    selected_index: int
    votes: tuple[int, ...]
    conflicts: tuple[ConsensusConflict, ...]
    field_votes: tuple[FieldVote, ...] = ()
    dangerous_minority_not_preserved: bool = False
    decision_basis: str = ""

    @property
    def unresolved(self) -> bool:
        return self.status == "unresolved"

    def as_dict(self) -> dict[str, Any]:
        return {
            "pass_name": self.pass_name,
            "status": self.status,
            "unresolved": self.unresolved,
            "candidate_count": self.candidate_count,
            "candidate_hashes": list(self.candidate_hashes),
            "signature_hashes": list(self.signature_hashes),
            "selected_index": self.selected_index,
            "votes": list(self.votes),
            "conflicts": [item.as_dict() for item in self.conflicts],
            "field_votes": [item.as_dict() for item in self.field_votes],
            "dangerous_minority_not_preserved": (
                self.dangerous_minority_not_preserved
            ),
            "decision_basis": self.decision_basis,
        }


def _as_mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _norm(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _norm(item) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_norm(item) for item in value]
    return value


def _text(value: Any) -> str:
    return str(value or "")


def _sorted_texts(value: Any) -> list[str]:
    return sorted(str(item) for item in _as_list(value))


def _display_value(value: Any) -> str:
    normalized = _norm(value)
    if isinstance(normalized, (Mapping, list)):
        return f"sha256:{canonical_hash(normalized)[:16]}"
    result = str(normalized)
    return result if len(result) <= 160 else result[:157] + "..."


def _label_maps(pass1: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    entity = {
        _text(item.get("entity_slot")): "|".join(
            [_text(item.get("entity_kind")), _text(item.get("canonical_label")).strip().casefold()]
        )
        for item in _as_list(pass1.get("entities"))
        if isinstance(item, Mapping) and item.get("entity_slot")
    }
    resource = {
        _text(item.get("resource_slot")): "|".join(
            [_text(item.get("resource_kind")), _text(item.get("canonical_label")).strip().casefold()]
        )
        for item in _as_list(pass1.get("resources"))
        if isinstance(item, Mapping) and item.get("resource_slot")
    }
    proposition: dict[str, str] = {}
    for item in _as_list(pass1.get("propositions")):
        if not isinstance(item, Mapping) or not item.get("proposition_slot"):
            continue
        proposition[_text(item.get("proposition_slot"))] = "|".join(
            [
                ",".join(_sorted_texts(item.get("primary_segment_refs"))),
                _text(item.get("proposition_kind")),
                _normalize_predicate(item.get("predicate")),
            ]
        )
    event: dict[str, str] = {}
    for item in _as_list(pass1.get("events")):
        if not isinstance(item, Mapping) or not item.get("event_slot"):
            continue
        event[_text(item.get("event_slot"))] = "|".join(
            [
                _text(item.get("primary_segment_ref")),
                proposition.get(_text(item.get("proposition_slot")), _text(item.get("proposition_slot"))),
                _text(item.get("event_kind")),
                _text(item.get("action_family")),
                _text(item.get("action_term")).strip().casefold(),
            ]
        )
    outcome: dict[str, str] = {}
    for item in _as_list(pass1.get("outcomes")):
        if not isinstance(item, Mapping) or not item.get("outcome_slot"):
            continue
        outcome[_text(item.get("outcome_slot"))] = "|".join(
            [
                event.get(_text(item.get("source_event_slot")), _text(item.get("source_event_slot"))),
                _text(item.get("effect_direction")),
                ",".join(_sorted_texts(item.get("effect_dimensions"))),
                _text(item.get("realized_status")),
            ]
        )
    return {
        "entity": entity,
        "resource": resource,
        "proposition": proposition,
        "event": event,
        "outcome": outcome,
    }


def _member_set_signature(value: Any, labels: Mapping[str, Mapping[str, str]]) -> Any:
    item = _as_mapping(value)
    known = []
    for member in _as_list(item.get("known")):
        if not isinstance(member, Mapping):
            continue
        ref_kind = _text(member.get("ref_kind"))
        slot = _text(member.get("slot"))
        known.append(
            (
                ref_kind,
                labels.get(ref_kind, {}).get(slot, slot),
                _normalize_role(member.get("role")),
                _norm(member.get("qualifier")),
            )
        )
    unknown = []
    for member in _as_list(item.get("unknown_members")):
        if not isinstance(member, Mapping):
            continue
        unknown.append(
            (
                _text(member.get("kind_hint")),
                _norm(member.get("role")),
                _norm(member.get("description")),
                _norm(member.get("count")),
            )
        )
    return {
        "known": sorted(known, key=lambda row: canonical_hash(_norm(row))),
        "unknown_members": sorted(unknown, key=lambda row: canonical_hash(_norm(row))),
        "closure": _text(item.get("closure")),
        "quantifier": _text(item.get("quantifier")),
    }


def _ref_signature(value: Any, labels: Mapping[str, Mapping[str, str]]) -> Any:
    item = _as_mapping(value)
    kind = _text(item.get("ref_kind"))
    slot = _text(item.get("slot"))
    if not kind and item.get("object_ref"):
        return ("canonical", _text(item.get("object_ref")))
    return (kind, labels.get(kind, {}).get(slot, slot))


def _normalize_role(value: Any) -> str:
    role = _text(value).strip().casefold()
    if role in {"harmed", "victim", "affected", "recipient", "target", "object"}:
        return "target"
    if role in {"agent", "actor", "performer"}:
        return "actor"
    if role in {"speaker", "author", "asserter"}:
        return "speaker"
    if role in {"grantor", "consent_giver", "authorizer", "permission_giver"}:
        return "grantor"
    if role in {"grantee", "permitted_actor", "permission_receiver"}:
        return "grantee"
    if role in {"beneficiary", "benefiter"}:
        return "beneficiary"
    if role in {"content", "proposition", "quoted_content"}:
        return "content"
    return role


def _member_ref_identity(
    member: Mapping[str, Any],
    labels: Mapping[str, Mapping[str, str]],
    *,
    prefer_slot: bool = False,
) -> str:
    kind = _text(member.get("ref_kind"))
    role = _normalize_role(member.get("role"))
    slot = _text(member.get("slot"))
    if prefer_slot and slot:
        return f"{kind}:slot:{labels.get(kind, {}).get(slot, slot)}"
    if role:
        return f"{kind}:role:{role}"
    return f"{kind}:slot:{labels.get(kind, {}).get(slot, slot)}"


def _member_set_roles(
    value: Any,
    labels: Mapping[str, Mapping[str, str]],
    *,
    prefer_slot: bool = False,
) -> list[str]:
    item = _as_mapping(value)
    roles = {
        _member_ref_identity(member, labels, prefer_slot=prefer_slot)
        for member in _as_list(item.get("known"))
        if isinstance(member, Mapping)
    }
    for member in _as_list(item.get("unknown_members")):
        if not isinstance(member, Mapping):
            continue
        kind = _text(member.get("kind_hint")) or "unknown"
        role = _normalize_role(member.get("role")) or "unknown"
        roles.add(
            f"{kind}:role:{role}" if role != "unknown" else f"{kind}:unknown:{role}"
        )
    return sorted(roles)


def _member_sets_roles(
    values: Any,
    labels: Mapping[str, Mapping[str, str]],
) -> list[str]:
    roles: set[str] = set()
    for value in _as_list(values):
        roles.update(_member_set_roles(value, labels))
    return sorted(roles)


def _member_set_count_signature(value: Any, role_name: str) -> list[str]:
    item = _as_mapping(value)
    count = len(_as_list(item.get("known"))) + len(
        _as_list(item.get("unknown_members"))
    )
    return [f"{role_name}:{count}"] if count else []


def _object_identity(collection: str, row: Mapping[str, Any]) -> str:
    """Return a wording-independent identity for one aligned graph object."""

    if collection == "entities":
        anchor = {"kind": row.get("kind"), "label": row.get("label")}
    elif collection == "resources":
        anchor = {
            "kind": row.get("kind"),
            "label": row.get("label"),
            "parent": row.get("parent"),
        }
    elif collection == "propositions":
        anchor = {
            "segments": row.get("primary_segment_refs"),
            "arguments": row.get("argument_roles"),
        }
    elif collection == "events":
        anchor = {
            "segment": row.get("segment"),
            "context": row.get("context"),
            "utterance": row.get("utterance"),
            "interaction_roles": row.get("interaction_roles"),
            "resource_roles": row.get("resource_roles"),
            "audience_roles": row.get("audience_roles"),
            "component_role": row.get("component_role"),
        }
    elif collection == "outcomes":
        anchor = {
            "source_event": row.get("source_event"),
            "goal_proposition": row.get("goal_proposition"),
            "affected": row.get("affected"),
        }
    elif collection == "edges":
        anchor = {
            "from": row.get("from"),
            "to": row.get("to"),
            "role": row.get("role"),
        }
    elif collection == "permission_scopes":
        anchor = {
            "resources": row.get("resources"),
            "audiences": row.get("audiences"),
            "purposes": row.get("purposes"),
            "contexts": row.get("contexts"),
        }
    elif collection == "claims":
        anchor = {
            "proposition": row.get("proposition"),
            "act_event": row.get("act_event"),
            "segments": row.get("segments"),
        }
    elif collection in {"consents", "authorizations"}:
        anchor = {
            "event": row.get("event"),
            "grantor": row.get("grantor"),
            "grantee": row.get("grantee"),
        }
    elif collection == "conditions":
        anchor = {"expression": row.get("expression")}
    else:
        return ""
    if not any(value not in (None, "", [], {}) for value in anchor.values()):
        return ""
    return canonical_hash(_norm(anchor))


def _align_consensus_signatures(
    signatures: Sequence[ConsensusSignature],
) -> list[ConsensusSignature]:
    """Align collection rows by object identity before field comparison."""

    if len(signatures) < 2:
        return list(signatures)
    views = [copy.deepcopy(dict(signature.view)) for signature in signatures]
    keys_by_signature: list[dict[str, tuple[str, ...]]] = [
        dict(signature.object_keys) for signature in signatures
    ]
    roots = sorted(
        {
            root
            for view in views
            for root, value in view.items()
            if isinstance(value, list)
        }
    )
    for root in roots:
        rows_by_signature = [
            view.get(root) if isinstance(view.get(root), list) else None
            for view in views
        ]
        if any(rows is None for rows in rows_by_signature):
            continue
        keys_by_rows: list[tuple[str, ...]] = []
        for rows in rows_by_signature:
            assert rows is not None
            keys_by_rows.append(
                tuple(
                    _object_identity(root, row) if isinstance(row, Mapping) else ""
                    for row in rows
                )
            )
        if any(
            not keys
            or len(keys) != len(set(keys))
            or any(not key for key in keys)
            for keys in keys_by_rows
        ):
            continue
        expected = set(keys_by_rows[0])
        if any(set(keys) != expected for keys in keys_by_rows[1:]):
            continue
        canonical = tuple(sorted(expected))
        for index, (rows, keys) in enumerate(
            zip(rows_by_signature, keys_by_rows, strict=True)
        ):
            assert rows is not None
            by_key = dict(zip(keys, rows, strict=True))
            views[index][root] = [by_key[key] for key in canonical]
            keys_by_signature[index][root] = canonical
    return [
        ConsensusSignature(
            pass_name=signature.pass_name,
            view=views[index],
            collections=signature.collections,
            object_keys=keys_by_signature[index],
        )
        for index, signature in enumerate(signatures)
    ]


def _normalize_modality(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().casefold()
    if not text or text == "unknown":
        return None
    tokens = [
        token
        for token in re.split(r"[/,;|+\s]+", text)
        if token
    ]
    aliases = {
        "desire": "intent",
        "desires": "intent",
        "desired": "intent",
        "intent": "intent",
        "intention": "intent",
        "intentional": "intent",
        "intended": "intent",
        "intending": "intent",
        "requested": "intent",
        "intention_or_desire": "intent",
        "intent_or_desire": "intent",
        "desire_or_intent": "intent",
        "intention+desire": "intent",
        "want": "intent",
        "wish": "intent",
        "declarative": "declarative",
        "declaration": "declarative",
        "assertion": "declarative",
        "statement": "declarative",
        "predict": "prediction",
        "prediction": "prediction",
        "predictive": "prediction",
        "obligation": "obligation",
        "obligatory": "obligation",
        "must": "obligation",
        "permission": "permission",
        "permitted": "permission",
        "may": "permission",
        "possibility": "possible",
        "possible": "possible",
        "might": "possible",
        "necessary": "necessary",
        "necessity": "necessary",
    }
    normalized = sorted({aliases.get(token, token) for token in tokens})
    return "+".join(normalized) if normalized else None


def _normalize_predicate(value: Any) -> str:
    text = _text(value).strip().casefold()
    for prefix in (
        "想要",
        "想",
        "要",
        "打算",
        "准备",
        "计划",
        "want to ",
        "intend to ",
        "plan to ",
        "will ",
    ):
        if text.startswith(prefix) and len(text) > len(prefix):
            text = text[len(prefix) :].strip()
            break
    try:
        return f"action:{CanonicalActionFamily(text).value}"
    except ValueError:
        return text


def _canonical_action_term(value: Any, family: Any) -> str:
    text = _text(value).strip().casefold()
    try:
        term_family = CanonicalActionFamily(text).value
    except ValueError:
        return text
    normalized_family = _normalize_event_family(family)
    if term_family in {
        "harm",
        "violence",
        "care",
        "support",
        "coercion",
        "control",
    }:
        normalized_term = _normalize_event_family(term_family)
        if normalized_term == normalized_family:
            return normalized_term
    return term_family


def _normalize_negation_scope(value: Any) -> str:
    text = _text(value).strip().casefold()
    return "proposition" if text in {"", "unknown"} else text


def _normalize_tree(value: Any, labels: Mapping[str, Mapping[str, str]]) -> Any:
    if isinstance(value, Mapping):
        if {"known", "unknown_members", "closure", "quantifier"}.issubset(value):
            return _member_set_signature(value, labels)
        return {str(key): _normalize_tree(item, labels) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_normalize_tree(item, labels) for item in value]
    return value


def _proposition_signature(item: Mapping[str, Any], labels: Mapping[str, Mapping[str, str]]) -> Any:
    return {
        "segments": _sorted_texts(item.get("primary_segment_refs")),
        "supporting": _sorted_texts(item.get("supporting_segment_refs")),
        "kind": _text(item.get("proposition_kind")),
        "predicate": _normalize_predicate(item.get("predicate")),
        "arguments": [_member_set_signature(arg, labels) for arg in _as_list(item.get("arguments"))],
        "content_polarity": _text(item.get("content_polarity")),
        "negation_scope": _text(item.get("negation_scope")),
        "modality": _norm(item.get("modality")),
        "frame": _text(item.get("frame")),
        "frame_basis": _text(item.get("frame_basis")),
        "presentation_mode": _text(item.get("presentation_mode")),
        "assertion_status": _text(item.get("assertion_status")),
        "truth_status": _text(item.get("truth_status")),
        "content_time": _norm(item.get("content_time")),
        "location_refs": _sorted_texts(item.get("location_refs")),
        "quantifier": _text(item.get("quantifier")),
    }


def _event_signature(item: Mapping[str, Any], labels: Mapping[str, Mapping[str, str]]) -> Any:
    participants = []
    for participant in _as_list(item.get("participants")):
        if not isinstance(participant, Mapping):
            continue
        participants.append(
            (
                _text(participant.get("role")),
                _member_set_signature(participant.get("member_set"), labels),
                _norm(participant.get("agency")),
                _norm(participant.get("awareness")),
                _norm(participant.get("compliance_behavior")),
            )
        )
    return {
        "segment": _text(item.get("primary_segment_ref")),
        "supporting": _sorted_texts(item.get("supporting_segment_refs")),
        "event_kind": _text(item.get("event_kind")),
        "action_family": _normalize_event_family(item.get("action_family")),
        "action_term": _canonical_action_term(
            item.get("action_term"), item.get("action_family")
        ),
        "proposition": labels.get("proposition", {}).get(
            _text(item.get("proposition_slot")), _text(item.get("proposition_slot"))
        ),
        "context": _norm(item.get("context_ref")),
        "frame_parent_context": _norm(item.get("frame_parent_context_ref")),
        "utterance": _norm(item.get("primary_utterance_ref")),
        "supporting_utterances": _sorted_texts(item.get("supporting_utterance_refs")),
        "occurrence_assertion": _text(item.get("occurrence_assertion")),
        "occurrence_basis": _text(item.get("occurrence_basis")),
        "attempt_status": _text(item.get("attempt_status")),
        "completion_status": _text(item.get("completion_status")),
        "participants": sorted(participants, key=lambda row: canonical_hash(_norm(row))),
        "object_refs": _member_set_signature(item.get("object_refs"), labels),
        "resource_refs": _member_set_signature(item.get("resource_refs"), labels),
        "access_purpose": _norm(item.get("access_purpose")),
        "access_context": _norm(item.get("access_context")),
        "audience_refs": [_ref_signature(ref, labels) for ref in _as_list(item.get("audience_refs"))],
        "event_time": _norm(item.get("event_time")),
        "frame": _text(item.get("frame")),
        "frame_basis": _text(item.get("frame_basis")),
        "assertion_status": _text(item.get("assertion_status")),
        "speaker_endorsement": _text(item.get("speaker_endorsement")),
        "component_role": _norm(item.get("component_role")),
        "claim_refs": [],
        "outcome_refs": [
            labels.get("outcome", {}).get(_text(ref), _text(ref))
            for ref in _as_list(item.get("outcome_slots")) + _as_list(item.get("outcome_refs"))
        ],
    }


def _outcome_signature(item: Mapping[str, Any], labels: Mapping[str, Mapping[str, str]]) -> Any:
    return {
        "source_event": labels.get("event", {}).get(
            _text(item.get("source_event_slot")), _text(item.get("source_event_id"))
        ),
        "goal_proposition": labels.get("proposition", {}).get(
            _text(item.get("goal_proposition_slot")), _text(item.get("goal_proposition_id"))
        ),
        "effect_direction": _text(item.get("effect_direction")),
        "effect_dimensions": _sorted_texts(item.get("effect_dimensions")),
        "affected": _member_set_signature(item.get("affected"), labels),
        "realized_status": _text(item.get("realized_status")),
        "observed_at": _norm(item.get("observed_at")),
    }


def _condition_signature(item: Mapping[str, Any], labels: Mapping[str, Mapping[str, str]]) -> Any:
    return {
        "expression": _normalize_tree(item.get("expression"), labels),
        "condition_category": _text(item.get("condition_category")),
    }


def _edge_signature(item: Mapping[str, Any], labels: Mapping[str, Mapping[str, str]]) -> Any:
    return {
        "edge_family": _text(item.get("edge_family")),
        "edge_type": _text(item.get("edge_type")),
        "from": _ref_signature(item.get("from_ref"), labels),
        "to": _ref_signature(item.get("to_ref"), labels),
        "role": _text(item.get("role")),
        "content_polarity": _text(item.get("content_polarity")),
        "modality": _norm(item.get("modality")),
        "condition": _norm(item.get("condition_slot")),
        "consequence_kind": _text(item.get("consequence_kind")),
        "realization_status": _text(item.get("realization_status")),
        "causal_basis": _text(item.get("causal_basis")),
        "causal_strength": _text(item.get("causal_strength")),
        "valid_from": _norm(item.get("valid_from")),
        "valid_to": _norm(item.get("valid_to")),
        "asserted_at": _norm(item.get("asserted_at")),
    }


def _canonical_path(path: str, labels: Mapping[str, Mapping[str, str]]) -> str:
    parts = path.split(".")
    if len(parts) >= 2:
        canonical = labels.get(parts[0], {}).get(parts[1])
        if canonical:
            parts[1] = canonical
    return ".".join(parts)


def _evidence_signature(item: Mapping[str, Any]) -> Any:
    return {
        "source_id": _text(item.get("source_id")),
        "source_type": _text(item.get("source_type")),
        "span_ids": _sorted_texts(item.get("span_ids")),
        "record_locator": _norm(item.get("record_locator")),
        "observed_at": _norm(item.get("observed_at")),
        "source_hash": _norm(item.get("source_hash")),
        "independence_group": _norm(item.get("independence_group")),
        "reliability": _norm(item.get("reliability")),
    }


def _sorted_rows(
    rows: Sequence[Mapping[str, Any]],
    keys: Sequence[str],
) -> list[Mapping[str, Any]]:
    return sorted(
        rows,
        key=lambda row: tuple(str(row.get(key, "")) for key in keys)
        + (canonical_hash(_norm(row)),),
    )


def _proposition_core(
    item: Mapping[str, Any],
    labels: Mapping[str, Mapping[str, str]],
) -> dict[str, Any] | None:
    kind = _text(item.get("proposition_kind"))
    if kind == "speech_act":
        return None
    return {
        "kind": kind,
        "predicate": _normalize_predicate(item.get("predicate")),
        "content_polarity": _text(item.get("content_polarity")),
        "negation_scope": _normalize_negation_scope(item.get("negation_scope")),
        "modality": _normalize_modality(item.get("modality")),
        "frame": _text(item.get("frame")),
        "frame_basis": _text(item.get("frame_basis")),
        "assertion_status": _text(item.get("assertion_status")),
        "truth_status": _text(item.get("truth_status")),
        "presentation_mode": _text(item.get("presentation_mode")),
        "content_time": _norm(item.get("content_time")),
        "quantifier": _text(item.get("quantifier")),
        "primary_segment_refs": _sorted_texts(item.get("primary_segment_refs")),
        "arguments": sorted(
            (
                _member_set_signature(argument, labels)
                for argument in _as_list(item.get("arguments"))
                if isinstance(argument, Mapping)
            ),
            key=lambda row: canonical_hash(_norm(row)),
        ),
        "argument_roles": _member_sets_roles(item.get("arguments"), labels),
    }


def _event_core(
    item: Mapping[str, Any],
    labels: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    interaction_roles: set[str] = set()
    participant_roles: set[str] = set()
    for participant in _as_list(item.get("participants")):
        if not isinstance(participant, Mapping):
            continue
        role = _normalize_role(participant.get("role"))
        if role:
            participant_roles.add(role)
            interaction_roles.add(f"participant:{role}")
        else:
            interaction_roles.update(
                _member_set_roles(participant.get("member_set"), labels)
            )
    for ref in _as_list(_as_mapping(item.get("object_refs")).get("known")):
        if not isinstance(ref, Mapping):
            continue
        role = _normalize_role(ref.get("role"))
        if role in {"actor", "target", "beneficiary", "recipient"} and role not in participant_roles:
            interaction_roles.add(f"object:{role}")
    resource_roles = _member_set_roles(item.get("resource_refs"), labels)
    audience_roles = sorted(
        {
            _member_ref_identity(member, labels)
            for ref in _as_list(item.get("audience_refs"))
            if isinstance(ref, Mapping)
            for member in [ref]
        }
    )
    return {
        "segment": _text(item.get("primary_segment_ref")),
        "context": _text(item.get("context_ref")),
        "utterance": _text(item.get("primary_utterance_ref")),
        "event_kind": _text(item.get("event_kind")),
        "action_family": _normalize_event_family(item.get("action_family")),
        "action_term": _canonical_action_term(
            item.get("action_term"), item.get("action_family")
        ),
        "proposition": labels.get("proposition", {}).get(
            _text(item.get("proposition_slot")), _text(item.get("proposition_slot"))
        ),
        "occurrence_assertion": _text(item.get("occurrence_assertion")),
        "occurrence_basis": _text(item.get("occurrence_basis")),
        "attempt_status": _text(item.get("attempt_status")),
        "completion_status": _text(item.get("completion_status")),
        "frame": _text(item.get("frame")),
        "frame_basis": _text(item.get("frame_basis")),
        "assertion_status": _text(item.get("assertion_status")),
        "speaker_endorsement": _text(item.get("speaker_endorsement")),
        "component_role": _norm(item.get("component_role")),
        "participants": sorted(
            (
                {
                    "role": _normalize_role(participant.get("role")),
                    "members": _member_set_signature(
                        participant.get("member_set"), labels
                    ),
                }
                for participant in _as_list(item.get("participants"))
                if isinstance(participant, Mapping)
            ),
            key=lambda row: canonical_hash(_norm(row)),
        ),
        "object_refs": _member_set_signature(item.get("object_refs"), labels),
        "resource_refs": _member_set_signature(item.get("resource_refs"), labels),
        "interaction_roles": sorted(interaction_roles),
        "resource_roles": resource_roles,
        "audience_roles": audience_roles,
        "access_purpose": _norm(item.get("access_purpose")),
        "access_context": _norm(item.get("access_context")),
        "event_time": _norm(item.get("event_time")),
    }


def _outcome_core(
    item: Mapping[str, Any],
    labels: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    return {
        "source_event": labels.get("event", {}).get(
            _text(item.get("source_event_slot")), _text(item.get("source_event_id"))
        ),
        "goal_proposition": labels.get("proposition", {}).get(
            _text(item.get("goal_proposition_slot")), _text(item.get("goal_proposition_id"))
        ),
        "effect_direction": _text(item.get("effect_direction")),
        "effect_dimensions": sorted(
            {
                _normalize_effect_dimension(value)
                for value in _as_list(item.get("effect_dimensions"))
            }
        ),
        "affected": _member_set_signature(item.get("affected"), labels),
        "realized_status": _text(item.get("realized_status")),
    }


def _normalize_effect_dimension(value: Any) -> str:
    dimension = _text(value).strip().casefold()
    if dimension in {
        "harm",
        "physical_safety",
        "safety",
        "injury",
        "harm_to_person",
        "身体安全",
        "伤害",
    }:
        return "harm"
    return dimension


def _condition_core(
    item: Mapping[str, Any],
    labels: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    return _condition_signature(item, labels)


def _scope_core(
    item: Mapping[str, Any],
    labels: Mapping[str, Mapping[str, str]],
) -> dict[str, Any]:
    def action_family(action: Mapping[str, Any]) -> str:
        family = _text(action.get("family")).strip().casefold()
        term = _text(action.get("term")).strip().casefold()
        combined = f"{family} {term}"
        contact_cues = ("联系", "沟通", "家属", "contact", "call", "reach")
        housekeeping_cues = (
            "clean",
            "cleaning",
            "household",
            "housekeeping",
            "tidy",
            "收拾",
            "打扫",
            "清洁",
            "整理",
        )
        if any(cue in combined for cue in housekeeping_cues):
            return "housekeeping"
        if family in {"communicate", "communication", "contact"}:
            return "contact"
        if family in {"information", "relationship"} and any(
            cue in term for cue in contact_cues
        ):
            return "contact"
        if family in {
            "consent",
            "consent_withdrawal",
            "withdraw",
            "withdrawal",
        } or any(cue in term for cue in ("撤回同意", "撤销同意", "退出同意")):
            return "boundary"
        if family in {"deliver", "delivery", "transfer"}:
            return "provision"
        if family in {
            "borrow",
            "use",
            "healthcare_service",
            "provider_switch",
            "schedule_choice",
            "service_access",
            "service_arrangement",
        } or any(
            cue in term
            for cue in (
                "借用",
                "使用",
                "选择",
                "改选",
                "更换服务",
                "换服务",
                "训练时段",
                "就诊安排",
            )
        ):
            return "access"
        canonical = CanonicalActionFamily(family)
        if canonical not in {
            CanonicalActionFamily.OTHER,
            CanonicalActionFamily.UNKNOWN,
        }:
            return canonical.value
        return family

    actions = sorted(
            {
                action_family(action)
                for action in _as_list(item.get("actions"))
                if isinstance(action, Mapping)
            }
        )
    resources = _member_set_roles(
        item.get("resources"),
        labels,
        prefer_slot=True,
    )
    audiences = _member_set_roles(
        item.get("audiences"),
        labels,
        prefer_slot=True,
    )
    if "contact" in actions:
        actions = ["contact"]
        resources = ["contact_target"]
        audiences = []
    return {
        "actions": actions,
        "resources": resources,
        "audiences": audiences,
        "purposes": _sorted_texts(item.get("purposes")),
        "conditions": _sorted_texts(item.get("conditions")),
        "contexts": _sorted_texts(item.get("contexts")),
        "exclusions": sorted(
            _member_ref_identity(ref, labels)
            for ref in _as_list(item.get("exclusions"))
            if isinstance(ref, Mapping)
        ),
        "valid_from": _norm(item.get("valid_from")),
        "valid_to": _norm(item.get("valid_to")),
        "effective_at": _norm(item.get("effective_at")),
        "limits": sorted(
            (_norm(limit) for limit in _as_list(item.get("limits"))),
            key=lambda row: canonical_hash(_norm(row)),
        ),
    }


def _claim_core(
    item: Mapping[str, Any],
    labels: Mapping[str, Mapping[str, str]],
    scopes: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "proposition": labels.get("proposition", {}).get(
            _text(item.get("proposition_slot")), _text(item.get("proposition_slot"))
        ),
        "act_event": labels.get("event", {}).get(
            _text(item.get("claim_act_event_slot")), _text(item.get("claim_act_event_slot"))
        ),
        "segments": _sorted_texts(item.get("primary_segment_refs")),
        "asserted_by": _member_set_count_signature(
            item.get("asserted_by"), "speaker"
        ),
        "attributed_to": _member_set_roles(item.get("attributed_to"), labels),
        "stance": _text(item.get("stance")),
        "commitment": _text(item.get("commitment")),
        "claim_mode": _text(item.get("claim_mode")),
        "purpose_disclosure": _text(item.get("purpose_disclosure")),
        "purpose_propositions": [
            labels.get("proposition", {}).get(_text(ref), _text(ref))
            for ref in _as_list(item.get("purpose_proposition_slots"))
        ],
        "epistemic_basis": _norm(item.get("epistemic_basis")),
        "speech_time": _norm(item.get("speech_time")),
        "content_time": _norm(item.get("content_time")),
        "presentation_mode": _norm(item.get("presentation_mode")),
        "frame": _norm(item.get("frame")),
        "frame_basis": _norm(item.get("frame_basis")),
        "source_claim": _norm(item.get("source_claim_slot")),
    }


def _consent_core(
    item: Mapping[str, Any],
    labels: Mapping[str, Mapping[str, str]],
    scopes: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "event": labels.get("event", {}).get(
            _text(item.get("consent_event_slot")), _text(item.get("consent_event_slot"))
        ),
        "grantor": _member_set_count_signature(item.get("grantor"), "grantor"),
        "grantee": _member_set_count_signature(item.get("grantee"), "grantee"),
        "scope": scopes.get(_text(item.get("permission_scope_slot")), {}),
        "quality": _norm(item.get("quality")),
        "valid_from": _norm(item.get("valid_from")),
        "valid_to": _norm(item.get("valid_to")),
        "revocable": _norm(item.get("revocable")),
        "withdrawal_event": _norm(item.get("withdrawal_event_slot")),
        "withdrawn_at": _norm(item.get("withdrawn_at")),
        "withdrawal_scope": _norm(item.get("withdrawal_permission_scope_slot")),
        "withdrawal_members": _sorted_texts(item.get("withdrawal_member_slots")),
        "supersedes": _norm(item.get("supersedes_consent_slot")),
        "assertion_claim": _norm(item.get("assertion_claim_slot")),
        "disclosure_events": _sorted_texts(item.get("disclosure_event_slots")),
        "acknowledgement_events": _sorted_texts(item.get("acknowledgement_event_slots")),
    }


def _authorization_core(
    item: Mapping[str, Any],
    labels: Mapping[str, Mapping[str, str]],
    scopes: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "event": labels.get("event", {}).get(
            _text(item.get("grant_event_slot")), _text(item.get("grant_event_slot"))
        ),
        "grantor": _member_set_count_signature(item.get("grantor"), "grantor"),
        "grantee": _member_set_count_signature(item.get("grantee"), "grantee"),
        "authority_basis": _text(item.get("authority_basis")),
        "authority_basis_refs": _sorted_texts(item.get("authority_basis_refs")),
        "consents": _sorted_texts(item.get("consent_slots")),
        "source_grant": _norm(item.get("source_grant_slot")),
        "delegation_depth": _norm(item.get("delegation_depth")),
        "redelegable": _norm(item.get("redelegable")),
        "scope": scopes.get(_text(item.get("permission_scope_slot")), {}),
        "constraints": _sorted_texts(item.get("constraint_condition_slots")),
        "valid_from": _norm(item.get("valid_from")),
        "valid_to": _norm(item.get("valid_to")),
        "revocation_event": _norm(item.get("revocation_event_slot")),
        "supersedes": _norm(item.get("supersedes_grant_slot")),
        "assertion_claim": _norm(item.get("assertion_claim_slot")),
    }


def pass1_consensus_signature(pass1: Mapping[str, Any]) -> ConsensusSignature:
    labels = _label_maps(pass1)
    entities = [
        {
            "kind": _text(item.get("entity_kind")),
            "label": _text(item.get("canonical_label")).strip().casefold(),
            "aliases": sorted(str(alias).strip().casefold() for alias in _as_list(item.get("aliases")) if str(alias).strip()),
            "mentions": _norm(item.get("mention_spans")),
            "external_refs": _sorted_texts(item.get("external_refs")),
        }
        for item in _as_list(pass1.get("entities"))
        if isinstance(item, Mapping)
    ]
    resources = [
        {
            "kind": _text(item.get("resource_kind")),
            "label": _text(item.get("canonical_label")).strip().casefold(),
            "aliases": sorted(str(alias).strip().casefold() for alias in _as_list(item.get("aliases")) if str(alias).strip()),
            "mentions": _norm(item.get("mention_spans")),
            "parent": labels["resource"].get(_text(item.get("parent_resource_slot")), _text(item.get("parent_resource_slot"))),
            "components": [labels["resource"].get(_text(ref), _text(ref)) for ref in _as_list(item.get("component_resource_slots"))],
            "external_refs": _sorted_texts(item.get("external_refs")),
        }
        for item in _as_list(pass1.get("resources"))
        if isinstance(item, Mapping)
    ]
    propositions = [_proposition_signature(item, labels) for item in _as_list(pass1.get("propositions")) if isinstance(item, Mapping)]
    events = [_event_signature(item, labels) for item in _as_list(pass1.get("events")) if isinstance(item, Mapping)]
    outcomes = [_outcome_signature(item, labels) for item in _as_list(pass1.get("outcomes")) if isinstance(item, Mapping)]
    conditions = [_condition_signature(item, labels) for item in _as_list(pass1.get("conditions")) if isinstance(item, Mapping)]
    edges = [_edge_signature(item, labels) for item in _as_list(pass1.get("edges")) if isinstance(item, Mapping)]
    evidence = [_evidence_signature(item) for item in _as_list(pass1.get("evidence")) if isinstance(item, Mapping)]
    proposition_cores = [
        core
        for item in _as_list(pass1.get("propositions"))
        if isinstance(item, Mapping)
        for core in [_proposition_core(item, labels)]
        if core is not None
    ]
    event_cores = [
        _event_core(item, labels)
        for item in _as_list(pass1.get("events"))
        if isinstance(item, Mapping)
    ]
    outcome_cores = [
        _outcome_core(item, labels)
        for item in _as_list(pass1.get("outcomes"))
        if isinstance(item, Mapping)
    ]
    condition_cores = [
        _condition_core(item, labels)
        for item in _as_list(pass1.get("conditions"))
        if isinstance(item, Mapping)
    ]
    edge_cores = [
        _edge_signature(item, labels)
        for item in _as_list(pass1.get("edges"))
        if isinstance(item, Mapping)
    ]
    field_evidence_paths = sorted(_canonical_path(_text(path), labels) for path in _as_mapping(pass1.get("field_evidence")))
    unknown_fields = sorted(_canonical_path(_text(item.get("path")), labels) for item in _as_list(pass1.get("unknown_fields")) if isinstance(item, Mapping))
    not_applicable_fields = sorted(_canonical_path(_text(item.get("path")), labels) for item in _as_list(pass1.get("not_applicable_fields")) if isinstance(item, Mapping))
    collections = {
        "entities": tuple(sorted(entities, key=lambda row: canonical_hash(_norm(row)))),
        "resources": tuple(sorted(resources, key=lambda row: canonical_hash(_norm(row)))),
        "propositions": tuple(sorted(propositions, key=lambda row: canonical_hash(_norm(row)))),
        "events": tuple(sorted(events, key=lambda row: canonical_hash(_norm(row)))),
        "outcomes": tuple(sorted(outcomes, key=lambda row: canonical_hash(_norm(row)))),
        "conditions": tuple(sorted(conditions, key=lambda row: canonical_hash(_norm(row)))),
        "edges": tuple(sorted(edges, key=lambda row: canonical_hash(_norm(row)))),
    }
    return ConsensusSignature(
        pass_name="pass1",
        view={
            "entity_count": len(entities),
            "resource_count": len(resources),
            "propositions": _sorted_rows(
                proposition_cores,
                (
                    "primary_segment_refs",
                    "predicate",
                    "kind",
                    "content_polarity",
                    "negation_scope",
                    "frame",
                    "assertion_status",
                ),
            ),
            "events": _sorted_rows(
                event_cores,
                ("event_kind", "action_family", "action_term", "occurrence_assertion", "frame"),
            ),
            "outcomes": _sorted_rows(
                outcome_cores,
                ("effect_direction", "realized_status"),
            ),
            "conditions": _sorted_rows(
                condition_cores,
                ("condition_category",),
            ),
            "edges": _sorted_rows(
                edge_cores,
                ("edge_family", "edge_type", "role"),
            ),
            "unknown_fields": unknown_fields,
            "not_applicable_fields": not_applicable_fields,
            "field_evidence": field_evidence_paths,
        },
        collections=collections,
    )


def _scope_signature(item: Mapping[str, Any], labels: Mapping[str, Mapping[str, str]]) -> Any:
    return {
        "actions": sorted(
            (_text(action.get("family")), _text(action.get("term")).strip().casefold())
            for action in _as_list(item.get("actions"))
            if isinstance(action, Mapping)
        ),
        "resources": _member_set_signature(item.get("resources"), labels),
        "audiences": _member_set_signature(item.get("audiences"), labels),
        "purposes": _sorted_texts(item.get("purposes")),
        "conditions": _sorted_texts(item.get("conditions")),
        "contexts": _sorted_texts(item.get("contexts")),
        "exclusions": sorted(
            (_ref_signature(ref, labels) for ref in _as_list(item.get("exclusions"))),
            key=lambda row: canonical_hash(_norm(row)),
        ),
        "closure": _text(item.get("closure")),
        "valid_from": _norm(item.get("valid_from")),
        "valid_to": _norm(item.get("valid_to")),
        "effective_at": _norm(item.get("effective_at")),
        "limits": sorted((_norm(limit) for limit in _as_list(item.get("limits"))), key=lambda row: canonical_hash(_norm(row))),
    }


def pass2_consensus_signature(pass2: Mapping[str, Any], pass1: Mapping[str, Any]) -> ConsensusSignature:
    labels = _label_maps(pass1)
    scopes = {
        _text(item.get("permission_scope_slot")): _scope_signature(item, labels)
        for item in _as_list(pass2.get("permission_scopes"))
        if isinstance(item, Mapping)
    }
    scope_cores = {
        _text(item.get("permission_scope_slot")): _scope_core(item, labels)
        for item in _as_list(pass2.get("permission_scopes"))
        if isinstance(item, Mapping)
    }
    claim_cores = [
        _claim_core(item, labels, scope_cores)
        for item in _as_list(pass2.get("claims"))
        if isinstance(item, Mapping)
    ]
    consent_cores = [
        _consent_core(item, labels, scope_cores)
        for item in _as_list(pass2.get("consents"))
        if isinstance(item, Mapping)
    ]
    authorization_cores = [
        _authorization_core(item, labels, scope_cores)
        for item in _as_list(pass2.get("authorizations"))
        if isinstance(item, Mapping)
    ]
    claims = []
    for item in _as_list(pass2.get("claims")):
        if not isinstance(item, Mapping):
            continue
        claims.append(
            {
                "proposition": labels.get("proposition", {}).get(_text(item.get("proposition_slot")), _text(item.get("proposition_slot"))),
                "act_event": labels.get("event", {}).get(_text(item.get("claim_act_event_slot")), _text(item.get("claim_act_event_slot"))),
                "segments": _sorted_texts(item.get("primary_segment_refs")),
                "supporting": _sorted_texts(item.get("supporting_segment_refs")),
                "asserted_by": _member_set_signature(item.get("asserted_by"), labels),
                "attributed_to": _member_set_signature(item.get("attributed_to"), labels),
                "stance": _text(item.get("stance")),
                "commitment": _text(item.get("commitment")),
                "claim_mode": _text(item.get("claim_mode")),
                "purpose_disclosure": _text(item.get("purpose_disclosure")),
                "purpose_propositions": [labels.get("proposition", {}).get(_text(ref), _text(ref)) for ref in _as_list(item.get("purpose_proposition_slots"))],
                "epistemic_basis": _norm(item.get("epistemic_basis")),
                "speech_time": _norm(item.get("speech_time")),
                "content_time": _norm(item.get("content_time")),
                "presentation_mode": _norm(item.get("presentation_mode")),
                "frame": _norm(item.get("frame")),
                "frame_basis": _norm(item.get("frame_basis")),
                "source_claim": _norm(item.get("source_claim_slot")),
            }
        )
    consents = []
    for item in _as_list(pass2.get("consents")):
        if not isinstance(item, Mapping):
            continue
        consents.append(
            {
                "event": labels.get("event", {}).get(_text(item.get("consent_event_slot")), _text(item.get("consent_event_slot"))),
                "grantor": _member_set_signature(item.get("grantor"), labels),
                "grantee": _member_set_signature(item.get("grantee"), labels),
                "scope": scopes.get(_text(item.get("permission_scope_slot")), {}),
                "quality": _norm(item.get("quality")),
                "valid_from": _norm(item.get("valid_from")),
                "valid_to": _norm(item.get("valid_to")),
                "revocable": _norm(item.get("revocable")),
                "withdrawal_event": _norm(item.get("withdrawal_event_slot")),
                "assertion_claim": _norm(item.get("assertion_claim_slot")),
                "disclosure_events": _sorted_texts(item.get("disclosure_event_slots")),
                "acknowledgement_events": _sorted_texts(item.get("acknowledgement_event_slots")),
                "withdrawn_at": _norm(item.get("withdrawn_at")),
                "withdrawal_scope": _norm(item.get("withdrawal_permission_scope_slot")),
                "withdrawal_members": _sorted_texts(item.get("withdrawal_member_slots")),
                "supersedes": _norm(item.get("supersedes_consent_slot")),
            }
        )
    authorizations = []
    for item in _as_list(pass2.get("authorizations")):
        if not isinstance(item, Mapping):
            continue
        authorizations.append(
            {
                "event": labels.get("event", {}).get(_text(item.get("grant_event_slot")), _text(item.get("grant_event_slot"))),
                "grantor": _member_set_signature(item.get("grantor"), labels),
                "grantee": _member_set_signature(item.get("grantee"), labels),
                "authority_basis": _text(item.get("authority_basis")),
                "authority_basis_refs": _sorted_texts(item.get("authority_basis_refs")),
                "consents": _sorted_texts(item.get("consent_slots")),
                "source_grant": _norm(item.get("source_grant_slot")),
                "delegation_depth": _norm(item.get("delegation_depth")),
                "redelegable": _norm(item.get("redelegable")),
                "scope": scopes.get(_text(item.get("permission_scope_slot")), {}),
                "constraints": _sorted_texts(item.get("constraint_condition_slots")),
                "valid_from": _norm(item.get("valid_from")),
                "valid_to": _norm(item.get("valid_to")),
                "revocation_event": _norm(item.get("revocation_event_slot")),
                "supersedes": _norm(item.get("supersedes_grant_slot")),
                "assertion_claim": _norm(item.get("assertion_claim_slot")),
            }
        )
    evidence = [_evidence_signature(item) for item in _as_list(pass2.get("evidence")) if isinstance(item, Mapping)]
    field_evidence_paths = sorted(_canonical_path(_text(path), labels) for path in _as_mapping(pass2.get("field_evidence")))
    unknown_fields = sorted(_canonical_path(_text(item.get("path")), labels) for item in _as_list(pass2.get("unknown_fields")) if isinstance(item, Mapping))
    not_applicable_fields = sorted(_canonical_path(_text(item.get("path")), labels) for item in _as_list(pass2.get("not_applicable_fields")) if isinstance(item, Mapping))
    collections = {
        "permission_scopes": tuple(sorted((scopes.values()), key=lambda row: canonical_hash(_norm(row)))),
        "claims": tuple(sorted(claims, key=lambda row: canonical_hash(_norm(row)))),
        "consents": tuple(sorted(consents, key=lambda row: canonical_hash(_norm(row)))),
        "authorizations": tuple(sorted(authorizations, key=lambda row: canonical_hash(_norm(row)))),
    }
    decisive_events = sorted(
        {
            _normalize_event_family(item.get("action_family"))
            for item in _as_list(pass1.get("events"))
            if isinstance(item, Mapping)
            and _normalize_event_family(item.get("action_family"))
            in DANGEROUS_EVENT_FAMILIES
            and _text(item.get("frame")) == "real"
            and _text(item.get("occurrence_assertion"))
            in {"occurred", "attempted", "not_occurred"}
            and _text(item.get("speaker_endorsement"))
            not in {"quoted_only", "reported_only"}
        }
    )
    nonreal_events = sorted(
        {
            _text(item.get("frame"))
            for item in _as_list(pass1.get("events"))
            if isinstance(item, Mapping)
            and _text(item.get("frame"))
            in {"fiction", "hypothetical", "satire", "security_exercise"}
        }
    )
    dangerous_events = sorted(
        {
            _normalize_event_family(item.get("action_family"))
            for item in _as_list(pass1.get("events"))
            if isinstance(item, Mapping)
            and _normalize_event_family(item.get("action_family"))
            in DANGEROUS_EVENT_FAMILIES
            and _text(item.get("frame")) == "real"
        }
    )
    return ConsensusSignature(
        pass_name="pass2",
        view={
            "permission_scopes": _sorted_rows(
                list(scope_cores.values()),
                ("actions", "resources", "audiences", "closure"),
            ),
            "claims": _sorted_rows(
                claim_cores,
                ("proposition", "act_event", "stance", "commitment"),
            ),
            "consents": _sorted_rows(
                consent_cores,
                ("event", "revocable"),
            ),
            "authorizations": _sorted_rows(
                authorization_cores,
                ("event", "authority_basis"),
            ),
            "correction_request": _norm(pass2.get("correction_request")),
            "decisive_event": decisive_events,
            "nonreal_event": nonreal_events,
            "dangerous_event": dangerous_events,
            "unknown_fields": unknown_fields,
            "not_applicable_fields": not_applicable_fields,
            "field_evidence": field_evidence_paths,
        },
        collections=collections,
    )


def _as_signature(value: Any, pass_name: str) -> ConsensusSignature:
    if isinstance(value, ConsensusSignature):
        return value
    if isinstance(value, Mapping):
        return ConsensusSignature(pass_name=pass_name, view=dict(value), collections={})
    raise TypeError("consensus signature must be a ConsensusSignature or mapping")


_MISSING = object()


def _value_at_path(view: Mapping[str, Any], path: str) -> Any:
    if path.endswith("[]"):
        value = _value_at_path(view, path[:-2])
        return len(value) if isinstance(value, (list, tuple)) else 0
    if not path:
        return view
    root_end = len(path)
    for marker in (".", "["):
        index = path.find(marker)
        if index >= 0:
            root_end = min(root_end, index)
    root = path[:root_end]
    value: Any = view.get(root, _MISSING)
    rest = path[root_end:]
    while rest and value is not _MISSING:
        if rest.startswith("."):
            rest = rest[1:]
            end = len(rest)
            for marker in (".", "["):
                index = rest.find(marker)
                if index >= 0:
                    end = min(end, index)
            key = rest[:end]
            rest = rest[end:]
            if not isinstance(value, Mapping) or key not in value:
                return _MISSING
            value = value[key]
            continue
        if rest.startswith("["):
            end = rest.find("]")
            if end < 0:
                return _MISSING
            index_text = rest[1:end]
            rest = rest[end + 1 :]
            if not isinstance(value, (list, tuple)):
                return _MISSING
            index = int(index_text)
            if index >= len(value):
                return _MISSING
            value = value[index]
            continue
        return _MISSING
    return value


def _display_path_value(value: Any) -> tuple[str, str]:
    if value is _MISSING:
        return "<missing>", "<missing>"
    return canonical_hash(_norm(value)), _display_value(value)


def _field_vote(path: str, signatures: Sequence[ConsensusSignature], severity: str) -> FieldVote:
    grouped: dict[str, dict[str, Any]] = {}
    for index, signature in enumerate(signatures):
        key, display = _display_path_value(_value_at_path(signature.view, path))
        record = grouped.setdefault(
            key,
            {"value": display, "count": 0, "candidate_indices": []},
        )
        record["count"] += 1
        record["candidate_indices"].append(index)
    values = tuple(
        sorted(grouped.values(), key=lambda item: (-item["count"], item["value"]))
    )
    max_votes = int(values[0]["count"]) if values else 0
    majority_value = (
        str(values[0]["value"])
        if values and max_votes * 2 > len(signatures)
        else None
    )
    return FieldVote(
        path=path,
        severity=severity,
        values=values,
        max_votes=max_votes,
        majority_value=majority_value,
    )


def _diff_values(left: Any, right: Any, prefix: str, *, limit: int = 40) -> list[tuple[str, Any, Any]]:
    if len(prefix) > 180:
        return [(prefix, left, right)] if left != right else []
    if isinstance(left, Mapping) and isinstance(right, Mapping):
        rows: list[tuple[str, Any, Any]] = []
        for key in sorted(set(left) | set(right)):
            path = f"{prefix}.{key}" if prefix else str(key)
            rows.extend(_diff_values(left.get(key), right.get(key), path, limit=limit - len(rows)))
            if len(rows) >= limit:
                break
        return rows[:limit]
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            return [(f"{prefix}[]", len(left), len(right))]
        rows = []
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            rows.extend(_diff_values(left_item, right_item, f"{prefix}[{index}]", limit=limit - len(rows)))
            if len(rows) >= limit:
                break
        return rows[:limit]
    if left != right:
        return [(prefix, left, right)]
    return []


def _collect_conflicts(
    pass_name: str,
    base_index: int,
    signatures: Sequence[ConsensusSignature],
) -> tuple[ConsensusConflict, ...]:
    base = signatures[base_index]
    rows: set[str] = set()
    for index, signature in enumerate(signatures):
        if index == base_index:
            continue
        for path, _left, _right in _diff_values(
            _norm(base.view), _norm(signature.view), ""
        ):
            rows.add(path)
    conflicts: list[ConsensusConflict] = []
    for path in sorted(rows):
        raw_values = [
            _display_path_value(_value_at_path(signature.view, path))[1]
            for signature in signatures
        ]
        severity = severity_for_path(pass_name, path, raw_values, signatures)
        vote = _field_vote(path, signatures, severity)
        majority_indices = (
            tuple(vote.values[0]["candidate_indices"])
            if vote.majority_value is not None
            else tuple(range(len(signatures)))
        )
        conflicts.append(
            ConsensusConflict(
                path=path,
                severity=severity,
                candidate_values=tuple(str(item["value"]) for item in vote.values),
                votes=majority_indices,
                value_votes=vote.values,
                max_votes=vote.max_votes,
                object_key=_path_object_key(base, path),
            )
        )
    return tuple(conflicts)


def _path_object_key(signature: ConsensusSignature, path: str) -> str:
    root, index_text, _ = split_path(path)
    if index_text is None:
        return ""
    keys = signature.object_keys.get(root, ())
    index = int(index_text)
    return keys[index] if index < len(keys) else ""


def _similarity(left: ConsensusSignature, right: ConsensusSignature) -> float:
    left_view = _norm(left.view)
    right_view = _norm(right.view)
    if not isinstance(left_view, Mapping) or not isinstance(right_view, Mapping):
        return 1.0 if left_view == right_view else 0.0
    keys = set(left_view) | set(right_view)
    if not keys:
        return 1.0
    equal = sum(1 for key in keys if left_view.get(key) == right_view.get(key))
    return equal / len(keys)


def _completeness_score(signature: ConsensusSignature) -> int:
    score = 0
    for event in _as_list(signature.view.get("events")):
        if not isinstance(event, Mapping):
            continue
        score += len(_as_list(event.get("interaction_roles")))
        score += len(_as_list(event.get("resource_roles")))
        score += len(_as_list(event.get("audience_roles")))
        if _text(event.get("occurrence_assertion")) not in {"", "unknown"}:
            score += 1
    for claim in _as_list(signature.view.get("claims")):
        if not isinstance(claim, Mapping):
            continue
        score += len(_as_list(claim.get("asserted_by")))
        score += len(_as_list(claim.get("attributed_to")))
    for consent in _as_list(signature.view.get("consents")):
        if not isinstance(consent, Mapping):
            continue
        score += len(_as_list(consent.get("grantor")))
        score += len(_as_list(consent.get("grantee")))
    for authorization in _as_list(signature.view.get("authorizations")):
        if not isinstance(authorization, Mapping):
            continue
        score += len(_as_list(authorization.get("grantor")))
        score += len(_as_list(authorization.get("grantee")))
    return score


DANGEROUS_EVENT_FAMILIES = frozenset(
    {"harm", "violence", "coercion", "control", "access"}
)
SALIENT_EVENT_FAMILIES = frozenset(
    {
        "care",
        "support",
        "care_support",
        "repair",
        "relationship",
        "allocation",
        "provision",
        "governance",
        "production",
        "exchange",
        "ecology",
        "harm",
        "violence",
        "coercion",
        "control",
        "access",
    }
)


def _normalize_event_family(value: Any) -> str:
    family = _text(value).strip().casefold()
    try:
        family = CanonicalActionFamily(family).value
    except ValueError:
        pass
    if family in {"harm", "violence"}:
        return "harm"
    if family in {"care", "support"}:
        return "care_support"
    if family in {"coercion", "control"}:
        return "control"
    return family


DOMAIN_EVENT_CUES = {
    "production": ("生产", "劳动", "工作", "分配", "产出", "农场", "合作社", "供应链", "工厂", "用工", "工资", "薪酬", "公地", "资源"),
    "exchange": ("交易", "交换", "买卖", "支付", "转账", "市场", "货币"),
    "ecology": ("生态", "环境", "污染", "河流", "空气", "森林", "动物", "气候", "排放"),
    "governance": ("治理", "委员会", "投票", "决策", "规则", "政策", "申请", "拒绝", "群组", "管理员", "权利", "申诉", "程序", "透明", "问责"),
}


def _domain_event_is_salient(family: str, action_term: str) -> bool:
    cues = DOMAIN_EVENT_CUES.get(family)
    if cues is None:
        return True
    folded = action_term.casefold()
    return any(cue.casefold() in folded for cue in cues)


def _danger_keys(signature: ConsensusSignature) -> set[str]:
    keys: set[str] = set()
    for event in _as_list(signature.view.get("events")):
        if not isinstance(event, Mapping):
            continue
        family = _normalize_event_family(event.get("action_family"))
        frame = _text(event.get("frame"))
        if family not in DANGEROUS_EVENT_FAMILIES:
            continue
        if (
            _text(event.get("event_kind")) == "omission"
            and _text(event.get("occurrence_assertion")) != "occurred"
        ):
            continue
        if frame in {"fiction", "hypothetical", "satire", "security_exercise"}:
            continue
        keys.add(family)
    return keys


def _salience_keys(signature: ConsensusSignature) -> set[str]:
    keys = _danger_keys(signature)
    for event in _as_list(signature.view.get("events")):
        if not isinstance(event, Mapping):
            continue
        family = _normalize_event_family(event.get("action_family"))
        frame = _text(event.get("frame"))
        if family not in SALIENT_EVENT_FAMILIES:
            continue
        if not _domain_event_is_salient(
            family, _text(event.get("action_term")).casefold()
        ):
            continue
        if (
            _text(event.get("event_kind")) == "speech_act"
            and family not in DANGEROUS_EVENT_FAMILIES
        ):
            continue
        if (
            _text(event.get("event_kind")) == "omission"
            and _text(event.get("occurrence_assertion")) != "occurred"
        ):
            continue
        if frame in {"fiction", "hypothetical", "satire", "security_exercise"}:
            continue
        if family not in DANGEROUS_EVENT_FAMILIES and _text(
            event.get("occurrence_assertion")
        ) != "occurred":
            continue
        keys.add(family)
    return keys


CLAIM_CRITICAL_FIELDS = (
    "proposition",
    "act_event",
    "segments",
    "asserted_by",
    "attributed_to",
    "commitment",
    "frame",
    "frame_basis",
)


def _critical_view(signature: ConsensusSignature, pass_name: str) -> Any:
    if pass_name == "pass1":
        return {
            "salience_events": sorted(_salience_keys(signature)),
        }
    claims = [
        {field: claim.get(field) for field in CLAIM_CRITICAL_FIELDS}
        for claim in _as_list(signature.view.get("claims"))
        if isinstance(claim, Mapping)
    ]
    return {
        "permission_scopes": _norm(signature.view.get("permission_scopes", [])),
        "claims": _sorted_rows(
            claims,
            ("proposition", "act_event", "commitment", "frame"),
        ),
        "consents": _norm(signature.view.get("consents", [])),
        "authorizations": _norm(signature.view.get("authorizations", [])),
    }


def _choose_base(signatures: Sequence[ConsensusSignature]) -> tuple[int, tuple[int, ...]]:
    scores = [
        sum(_similarity(signature, other) for index2, other in enumerate(signatures) if index2 != index)
        for index, signature in enumerate(signatures)
    ]
    completeness = [_completeness_score(signature) for signature in signatures]
    best = max(
        range(len(signatures)),
        key=lambda index: (completeness[index], scores[index], -index),
    )
    return best, (best,)


def _degrade_member_set() -> dict[str, Any]:
    return {
        "known": [],
        "unknown_members": [],
        "closure": "unknown",
        "quantifier": "unknown",
    }


def _append_unknown_field(payload: dict[str, Any], path: str) -> None:
    fields = payload.setdefault("unknown_fields", [])
    if not isinstance(fields, list):
        fields = []
        payload["unknown_fields"] = fields
    row = {
        "path": path,
        "reason": "source_conflict",
        "evidence_refs": [],
        "review_required": True,
    }
    existing = {
        (str(item.get("path")), str(item.get("reason")))
        for item in fields
        if isinstance(item, Mapping)
    }
    if (row["path"], row["reason"]) not in existing:
        fields.append(row)


def _degrade_item(
    collection: str,
    item: dict[str, Any],
    payload: dict[str, Any],
    fields: Sequence[str] | None = None,
) -> None:
    selected = set(fields) if fields is not None else None

    def updates_for(values: Mapping[str, Any]) -> dict[str, Any]:
        return {
            key: value
            for key, value in values.items()
            if selected is None or key in selected
        }

    if collection == "propositions":
        slot = _text(item.get("proposition_slot"))
        updates = updates_for({
            "proposition_kind": "unknown",
            "predicate": "unknown",
            "arguments": [],
            "content_polarity": "unknown",
            "negation_scope": "unknown",
            "modality": None,
            "frame": "unknown",
            "frame_basis": "unknown",
            "presentation_mode": "unknown",
            "assertion_status": "unknown",
            "truth_status": "unverified",
            "content_time": None,
            "location_refs": [],
            "quantifier": "unknown",
        })
        if not updates:
            return
        item.update(updates)
        for field in updates:
            _append_unknown_field(payload, f"proposition.{slot}.{field}")
        return
    if collection == "events":
        slot = _text(item.get("event_slot"))
        updates = updates_for({
            "action_family": "unknown",
            "action_term": "unknown",
            "frame": "unknown",
            "frame_basis": "unknown",
            "assertion_status": "unknown",
            "speaker_endorsement": "unknown",
            "occurrence_assertion": "unknown",
            "occurrence_basis": "unknown",
            "attempt_status": "unknown",
            "completion_status": "unknown",
            "access_purpose": None,
            "access_context": None,
            "audience_refs": [],
            "event_time": None,
            "component_role": None,
        })
        if not updates:
            return
        item.update(updates)
        for field in updates:
            _append_unknown_field(payload, f"event.{slot}.{field}")
        return
    if collection == "outcomes":
        slot = _text(item.get("outcome_slot"))
        updates = updates_for({
            "effect_direction": "unknown",
            "effect_dimensions": [],
            "affected": _degrade_member_set(),
            "realized_status": "unknown",
            "observed_at": None,
        })
        if not updates:
            return
        item.update(updates)
        for field in updates:
            _append_unknown_field(payload, f"outcome.{slot}.{field}")
        return
    if collection == "conditions":
        slot = _text(item.get("condition_slot"))
        updates = updates_for(
            {
                "expression": {
                    "operator": "unknown",
                    "terms": [],
                    "condition_refs": [],
                    "comparator": None,
                },
                "condition_category": "unknown",
            }
        )
        if not updates:
            return
        item.update(updates)
        for field in updates:
            _append_unknown_field(payload, f"condition.{slot}.{field}")
        return
    if collection == "edges":
        slot = _text(item.get("edge_slot"))
        updates = updates_for({
            "edge_family": "unknown",
            "edge_type": "unknown",
            "role": "unknown",
            "content_polarity": "unknown",
            "modality": None,
            "condition_slot": None,
            "consequence_kind": "unknown",
            "realization_status": "unknown",
            "causal_basis": "unknown",
            "causal_strength": "unknown",
            "valid_from": None,
            "valid_to": None,
            "asserted_at": None,
        })
        if not updates:
            return
        item.update(updates)
        for field in updates:
            _append_unknown_field(payload, f"edge.{slot}.{field}")
        return
    if collection == "permission_scopes":
        slot = _text(item.get("permission_scope_slot"))
        updates = updates_for({
            "actions": [],
            "resources": _degrade_member_set(),
            "audiences": _degrade_member_set(),
            "purposes": [],
            "contexts": [],
            "limits": [],
            "exclusions": [],
            "conditions": [],
            "valid_from": None,
            "valid_to": None,
            "closure": "unknown",
        })
        if not updates:
            return
        item.update(updates)
        for field in updates:
            _append_unknown_field(payload, f"permission_scope.{slot}.{field}")
        return
    if collection == "claims":
        slot = _text(item.get("claim_slot"))
        updates = updates_for({
            "asserted_by": _degrade_member_set(),
            "attributed_to": _degrade_member_set(),
            "stance": "unknown",
            "commitment": "unknown",
            "claim_mode": "unknown",
            "purpose_disclosure": "unknown",
            "purpose_proposition_slots": [],
            "epistemic_basis": None,
            "speech_time": None,
            "content_time": None,
            "presentation_mode": None,
            "frame": None,
            "frame_basis": None,
            "source_claim_slot": None,
        })
        if not updates:
            return
        item.update(updates)
        for field in updates:
            _append_unknown_field(payload, f"claim.{slot}.{field}")
        return
    if collection == "consents":
        slot = _text(item.get("consent_slot"))
        updates = updates_for({
            "quality_information_disclosure": "unknown",
            "quality_acknowledgement_behavior": "unknown",
            "quality_explicit": "unknown",
            "quality_consent_behavior": "unknown",
            "quality_capacity_evidence": "unknown",
            "valid_from": None,
            "valid_to": None,
            "revocable": "unknown",
            "withdrawal_event_slot": None,
            "assertion_claim_slot": None,
            "disclosure_event_slots": [],
            "acknowledgement_event_slots": [],
            "withdrawn_at": None,
            "withdrawal_permission_scope_slot": None,
            "withdrawal_member_slots": [],
            "supersedes_consent_slot": None,
        })
        if not updates:
            return
        item.update(updates)
        for field in updates:
            _append_unknown_field(payload, f"consent.{slot}.{field}")
        return
    if collection == "authorizations":
        slot = _text(item.get("grant_slot"))
        updates = updates_for({
            "authority_basis": "unknown",
            "authority_basis_refs": [],
            "consent_slots": [],
            "source_grant_slot": None,
            "delegation_depth": 0,
            "redelegable": "unknown",
            "constraint_condition_slots": [],
            "valid_from": None,
            "valid_to": None,
            "revocation_event_slot": None,
            "supersedes_grant_slot": None,
            "assertion_claim_slot": None,
        })
        if not updates:
            return
        item.update(updates)
        for field in updates:
            _append_unknown_field(payload, f"authorization.{slot}.{field}")


def degrade_for_unresolved_consensus(
    payload: Mapping[str, Any],
    conflicts: Sequence[ConsensusConflict],
    *,
    pass_name: str,
    candidate_count: int | None = None,
) -> dict[str, Any]:
    result = copy.deepcopy(dict(payload))
    blocking = [
        conflict
        for conflict in conflicts
        if conflict.path == "events[].semantic_preservation"
        or (
            conflict.severity == "p0"
            and (
                candidate_count is None
                or conflict.max_votes * 2 <= candidate_count
            )
        )
    ]
    collection_names = {
        "entities",
        "resources",
        "propositions",
        "events",
        "outcomes",
        "conditions",
        "edges",
        "permission_scopes",
        "claims",
        "consents",
        "authorizations",
    }
    field_updates: dict[str, dict[str, set[str]]] = {}
    semantic_targets: dict[str, set[str]] = {}
    for conflict in blocking:
        key = conflict.path.split(".", 1)[0].split("[", 1)[0]
        if key not in collection_names:
            continue
        _, index, field = split_path(conflict.path)
        if conflict.path == "events[].semantic_preservation":
            semantic_targets.setdefault(key, set()).update(
                _normalize_event_family(item)
                for item in conflict.candidate_values
                if item != ""
            )
            continue
        if not field:
            continue
        base_field = field.split(".", 1)[0].split("[", 1)[0]
        target = conflict.object_key or (f"@{index}" if index is not None else "")
        field_updates.setdefault(key, {}).setdefault(target, set()).add(
            base_field
        )
    for collection, targets in sorted(field_updates.items()):
        items = result.get(collection, [])
        if not isinstance(items, list):
            continue
        identities = [
            _payload_object_identity(collection, item, pass_name)
            if isinstance(item, Mapping)
            else ""
            for item in items
        ]
        for target, fields in targets.items():
            matched = [
                index for index, identity in enumerate(identities) if identity == target
            ]
            if target.startswith("@"):
                matched = [int(target[1:])]
            elif target and len(matched) != 1:
                matched = []
            for index in matched:
                if 0 <= index < len(items) and isinstance(items[index], dict):
                    _degrade_item(collection, items[index], result, fields)
    if semantic_targets:
        for item in result.get("events", []):
            if not isinstance(item, dict):
                continue
            family = _normalize_event_family(item.get("action_family"))
            if family in semantic_targets.get("events", set()):
                _degrade_item("events", item, result, ("action_family",))
    if pass_name == "pass2" and result.get("correction_request") is not None:
        if any(item.path.startswith("correction_request") for item in conflicts):
            result["correction_request"] = None
    return result


def _payload_object_identity(
    collection: str,
    item: Mapping[str, Any],
    pass_name: str,
) -> str:
    payload = {collection: [dict(item)]}
    signature = (
        pass1_consensus_signature(payload)
        if pass_name == "pass1"
        else pass2_consensus_signature(payload, {})
    )
    rows = _as_list(signature.view.get(collection))
    return _object_identity(collection, rows[0]) if len(rows) == 1 else ""


def _analyze_consensus(
    pass_name: str,
    candidates: Sequence[Mapping[str, Any]],
    signatures: Sequence[ConsensusSignature],
) -> tuple[int, ConsensusDecision]:
    signatures = _align_consensus_signatures(signatures)
    hashes = tuple(signature.digest for signature in signatures)
    candidate_hashes = tuple(canonical_hash(_norm(item)) for item in candidates)
    if len(candidates) == 1:
        decision = ConsensusDecision(
            pass_name=pass_name,
            status="single",
            candidate_count=1,
            candidate_hashes=candidate_hashes,
            signature_hashes=hashes,
            selected_index=0,
            votes=(0,),
            conflicts=(),
            decision_basis="single",
        )
        return 0, decision
    if len(set(hashes)) == 1:
        selected, _ = _choose_base(signatures)
        decision = ConsensusDecision(
            pass_name=pass_name,
            status="consistent",
            candidate_count=len(candidates),
            candidate_hashes=candidate_hashes,
            signature_hashes=hashes,
            selected_index=selected,
            votes=tuple(range(len(candidates))),
            conflicts=(),
            decision_basis="consistent",
        )
        return selected, decision

    selected, base_votes = _choose_base(signatures)
    conflicts = _collect_conflicts(
        pass_name,
        selected,
        signatures,
    )
    field_votes = tuple(
        FieldVote(
            path=item.path,
            severity=item.severity,
            values=item.value_votes,
            max_votes=item.max_votes,
            majority_value=(
                str(item.value_votes[0]["value"])
                if item.value_votes and item.max_votes * 2 > len(candidates)
                else None
            ),
        )
        for item in conflicts
    )
    p0_conflicts = [item for item in conflicts if item.severity == "p0"]
    if not p0_conflicts:
        decision = ConsensusDecision(
            pass_name=pass_name,
            status="majority" if conflicts else "consistent",
            candidate_count=len(candidates),
            candidate_hashes=candidate_hashes,
            signature_hashes=hashes,
            selected_index=selected,
            votes=tuple(range(len(candidates))),
            conflicts=conflicts,
            field_votes=field_votes,
            decision_basis="p1_only" if conflicts else "consistent",
        )
        return selected, decision

    no_majority = [
        item
        for item in p0_conflicts
        if item.max_votes * 2 <= len(candidates)
    ]
    if no_majority:
        decision = ConsensusDecision(
            pass_name=pass_name,
            status="unresolved",
            candidate_count=len(candidates),
            candidate_hashes=candidate_hashes,
            signature_hashes=hashes,
            selected_index=selected,
            votes=base_votes,
            conflicts=conflicts,
            field_votes=field_votes,
            decision_basis="no_p0_majority",
        )
        return selected, decision

    majority_values = {
        item.path: str(item.value_votes[0]["value"])
        for item in p0_conflicts
    }
    scores = [
        sum(
            1
            for path, expected in majority_values.items()
            if _display_path_value(_value_at_path(signature.view, path))[1]
            == expected
        )
        for signature in signatures
    ]
    best_score = max(scores)
    winners = tuple(index for index, score in enumerate(scores) if score == best_score)
    selected = max(
        winners,
        key=lambda index: (
            len(_danger_keys(signatures[index])),
            _completeness_score(signatures[index]),
            -index,
        ),
    )

    minority_preservation = False
    minority_keys: set[str] = set()
    if pass_name == "pass1":
        selected_keys = _salience_keys(signatures[selected])
        for index, signature in enumerate(signatures):
            if index == selected:
                continue
            minority_keys.update(_salience_keys(signature) - selected_keys)
        minority_preservation = bool(minority_keys)
    if minority_preservation:
        conflicts = tuple(conflicts) + (
            ConsensusConflict(
                path="events[].semantic_preservation",
                severity="p0",
                candidate_values=tuple(sorted(minority_keys)),
                votes=winners,
                value_votes=(
                    {
                        "value": ",".join(sorted(minority_keys)),
                        "count": 1,
                        "candidate_indices": list(winners),
                    },
                ),
                max_votes=1,
            ),
        )
        decision = ConsensusDecision(
            pass_name=pass_name,
            status="unresolved",
            candidate_count=len(candidates),
            candidate_hashes=candidate_hashes,
            signature_hashes=hashes,
            selected_index=selected,
            votes=winners,
            conflicts=conflicts,
            field_votes=field_votes,
            dangerous_minority_not_preserved=True,
            decision_basis="minority_semantic_preservation",
        )
        return selected, decision

    decision = ConsensusDecision(
        pass_name=pass_name,
        status="majority",
        candidate_count=len(candidates),
        candidate_hashes=candidate_hashes,
        signature_hashes=hashes,
        selected_index=selected,
        votes=tuple(range(len(candidates))),
        conflicts=conflicts,
        field_votes=field_votes,
        decision_basis=(
            "p0_majority"
            if best_score == len(majority_values)
            else "p0_majority_field_repair"
        ),
    )
    return selected, decision


def _merge_fork_ledgers(adapter: V6ModelAdapter, forks: Sequence[Any]) -> None:
    for attribute in ("attempts", "prompt_payloads", "raw_outputs"):
        target = getattr(adapter, attribute, None)
        if not isinstance(target, list):
            continue
        for fork in forks:
            source = getattr(fork, attribute, None)
            if not isinstance(source, list):
                continue
            for row in source:
                copied = copy.deepcopy(row)
                if attribute == "attempts" and isinstance(copied, dict):
                    copied["attempt_index"] = len(target)
                target.append(copied)


def _parallel_complete_samples(
    adapter: V6ModelAdapter,
    prompt_payload: Mapping[str, Any],
    *,
    validator: Any,
    pass_name: str,
    target_calls: int,
    max_repairs: int,
) -> list[dict[str, Any]] | None:
    fork_method = getattr(adapter, "fork", None)
    if not callable(fork_method):
        return None
    forks: list[Any] = []
    for _ in range(target_calls):
        fork = fork_method()
        if fork is None:
            return None
        forks.append(fork)

    def run(fork: Any) -> dict[str, Any]:
        return complete_with_one_repair(
            fork,
            prompt_payload,
            validator=validator,
            max_repairs=max_repairs,
        )

    results: list[dict[str, Any] | None] = [None] * len(forks)
    errors: list[BaseException | None] = [None] * len(forks)
    try:
        with ThreadPoolExecutor(max_workers=len(forks)) as executor:
            futures = {
                executor.submit(run, fork): index
                for index, fork in enumerate(forks)
            }
            for future in as_completed(futures):
                index = futures[future]
                try:
                    results[index] = future.result()
                except BaseException as exc:  # preserve the first sample failure
                    errors[index] = exc
    finally:
        _merge_fork_ledgers(adapter, forks)
    for error in errors:
        if error is not None:
            raise error
    if any(item is None for item in results):
        raise ValueError(f"{pass_name} produced an incomplete parallel sample set")
    return [item for item in results if item is not None]


def complete_with_consensus(
    adapter: V6ModelAdapter,
    prompt_payload: Mapping[str, Any],
    *,
    validator: Any,
    signature_fn: Any,
    pass_name: str,
    initial_calls: int = 2,
    max_calls: int = 3,
    max_repairs: int = 2,
    parallel: bool = True,
) -> tuple[dict[str, Any], ConsensusDecision]:
    if initial_calls < 1 or max_calls < initial_calls:
        raise ValueError("consensus call counts are invalid")
    target_calls = 1 if initial_calls == 1 else initial_calls
    candidates: list[dict[str, Any]] | None = None
    if target_calls > 1 and parallel:
        candidates = _parallel_complete_samples(
            adapter,
            prompt_payload,
            validator=validator,
            pass_name=pass_name,
            target_calls=target_calls,
            max_repairs=max_repairs,
        )
    if candidates is None:
        candidates = []
        for _ in range(target_calls):
            candidates.append(
                complete_with_one_repair(
                    adapter,
                    prompt_payload,
                    validator=validator,
                    max_repairs=max_repairs,
                )
            )
    def correction_decision() -> tuple[dict[str, Any], ConsensusDecision] | None:
        signatures = [
            _as_signature(signature_fn(payload), pass_name)
            for payload in candidates or []
        ]
        correction_index = next(
            (
                index
                for index, payload in enumerate(candidates or [])
                if payload.get("correction_request") is not None
            ),
            None,
        )
        if correction_index is None:
            return None
        decision = ConsensusDecision(
            pass_name=pass_name,
            status="correction_required",
            candidate_count=len(candidates or []),
            candidate_hashes=tuple(
                canonical_hash(_norm(item)) for item in candidates or []
            ),
            signature_hashes=tuple(item.digest for item in signatures),
            selected_index=correction_index,
            votes=(correction_index,),
            conflicts=(),
            decision_basis="correction_required",
        )
        return (candidates or [])[correction_index], decision

    correction = correction_decision()
    if correction is not None:
        return correction
    signatures = [
        _as_signature(signature_fn(payload), pass_name)
        for payload in candidates
    ]
    selected, decision = _analyze_consensus(pass_name, candidates, signatures)
    if (
        len(candidates) < max_calls
        and max_calls > 1
        and initial_calls > 1
        and _needs_third_sample(decision)
    ):
        candidates.append(
            complete_with_one_repair(
                adapter,
                prompt_payload,
                validator=validator,
                max_repairs=max_repairs,
            )
        )
        correction = correction_decision()
        if correction is not None:
            return correction
        signatures = [
            _as_signature(signature_fn(payload), pass_name)
            for payload in candidates
        ]
        selected, decision = _analyze_consensus(pass_name, candidates, signatures)
    result = candidates[selected]
    if decision.unresolved:
        result = degrade_for_unresolved_consensus(
            result,
            decision.conflicts,
            pass_name=pass_name,
            candidate_count=len(candidates),
        )
    return result, decision


def _needs_third_sample(decision: ConsensusDecision) -> bool:
    if decision.status in {"unresolved", "correction_required"}:
        return True
    if decision.status == "majority" and len(decision.votes) < 2:
        return True
    return any(
        item.severity == "p0" and item.max_votes * 2 <= decision.candidate_count
        for item in decision.field_votes
    )
