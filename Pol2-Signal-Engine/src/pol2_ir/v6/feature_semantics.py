from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Iterable, Mapping, Sequence

from .contracts import V6Model, canonical_hash, deep_freeze_model
from .observation_contracts import (
    CausalBindingRecord,
    Claim,
    ClaimSemanticsRecord,
    Condition,
    ConditionEvaluationBasis,
    ConditionEvaluationStatus,
    ConditionExpression,
    ConditionOperator,
    ConditionTerm,
    ConditionTermKind,
    DefenseContext,
    Edge,
    FeatureSemanticsBundle,
    FinalObjectRef,
    InformationWithheldLink,
    ObservationSnapshot,
    Outcome,
    OutcomeSemanticsRecord,
)
from .observation_review import (
    ReviewItem,
    ReviewSeverity,
    ReviewStage,
    UnknownField,
    UnknownReason,
)


def _require_refs(existing: set[str], refs: list[str], label: str) -> None:
    missing = set(refs) - existing
    if missing:
        raise ValueError(f"{label} contains missing refs: {sorted(missing)}")


def _require_evidence(
    evidence_by_id: dict[str, object],
    refs: list[str],
    evidence_cutoff: datetime,
    label: str,
) -> None:
    missing = set(refs) - set(evidence_by_id)
    if missing:
        raise ValueError(f"{label} contains missing evidence: {sorted(missing)}")
    for evidence_id in refs:
        evidence = evidence_by_id[evidence_id]
        known_at = getattr(evidence, "known_at", None)
        if not isinstance(known_at, datetime):
            raise ValueError(f"{label} evidence has invalid known_at: {evidence_id}")
        if known_at > evidence_cutoff:
            raise ValueError(f"{label} evidence is not visible at cutoff: {evidence_id}")


COUNTERPARTY_ROLES = {
    "target",
    "recipient",
    "beneficiary",
    "affected",
    "victim",
    "harmed",
    "dependent",
}


@dataclass(frozen=True)
class ConditionEvaluationOutcome:
    status: ConditionEvaluationStatus
    reason: str
    evidence_refs: tuple[str, ...]
    object_refs: tuple[str, ...]


def _text(value: Any) -> str:
    return str(value or "").strip()


def _condition_objects(snapshot: ObservationSnapshot) -> dict[str, Any]:
    objects: dict[str, Any] = {}
    for collection in (
        snapshot.entities,
        snapshot.resources,
        snapshot.propositions,
        snapshot.events,
        snapshot.outcomes,
        snapshot.claims,
        snapshot.consents,
        snapshot.authorizations,
        snapshot.conditions,
        snapshot.edges,
    ):
        for item in collection:
            object_id = None
            for field_name in (
                "entity_id",
                "resource_id",
                "proposition_id",
                "event_id",
                "outcome_id",
                "claim_id",
                "consent_id",
                "grant_id",
                "condition_id",
                "edge_id",
            ):
                candidate = getattr(item, field_name, None)
                if isinstance(candidate, str) and candidate:
                    object_id = candidate
                    break
            if object_id:
                objects[object_id] = item
    return objects


def _condition_object_state(
    snapshot: ObservationSnapshot,
    objects: Mapping[str, Any],
    ref_kind: str,
    object_ref: str,
    cutoff: datetime,
) -> ConditionEvaluationOutcome:
    item = objects.get(object_ref)
    if item is None:
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.NOT_EVALUABLE,
            f"unresolved_{_text(ref_kind) or 'object'}_ref:{object_ref}",
            (),
            (object_ref,),
        )
    known_at = getattr(item, "known_at", None)
    if isinstance(known_at, datetime) and known_at > cutoff:
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.UNKNOWN,
            f"future_{_text(ref_kind) or 'object'}:{object_ref}",
            (),
            (object_ref,),
        )
    evidence = tuple(
        str(ref) for ref in getattr(item, "evidence_refs", ()) or ()
    )
    if ref_kind == "proposition":
        truth = _text(getattr(item, "truth_status", "unknown"))
        truth_refs = tuple(
            str(ref)
            for ref in getattr(item, "truth_evidence_refs", ()) or ()
        )
        if truth == "supported":
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.TRUE,
                f"proposition_supported:{object_ref}",
                (*evidence, *truth_refs),
                (object_ref,),
            )
        if truth == "contradicted":
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.FALSE,
                f"proposition_contradicted:{object_ref}",
                (*evidence, *truth_refs),
                (object_ref,),
            )
        if truth == "not_applicable":
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.NOT_EVALUABLE,
                f"proposition_not_applicable:{object_ref}",
                (*evidence, *truth_refs),
                (object_ref,),
            )
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.UNKNOWN,
            f"proposition_truth_{truth or 'unknown'}:{object_ref}",
            (*evidence, *truth_refs),
            (object_ref,),
        )
    if ref_kind == "event":
        occurrence = _text(getattr(item, "occurrence_assertion", "unknown"))
        endorsement = _text(getattr(item, "speaker_endorsement", "unknown"))
        frame = _text(getattr(item, "frame", "unknown"))
        if occurrence == "not_occurred":
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.FALSE,
                f"event_not_occurred:{object_ref}",
                evidence,
                (object_ref,),
            )
        if occurrence == "occurred" and endorsement in {
            "endorsed",
            "external_verified",
        } and frame in {"real", "historical"}:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.TRUE,
                f"event_occurred:{object_ref}",
                evidence,
                (object_ref,),
            )
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.UNKNOWN,
            f"event_occurrence_{occurrence or 'unknown'}:{object_ref}",
            evidence,
            (object_ref,),
        )
    if ref_kind == "outcome":
        realized = _text(getattr(item, "realized_status", "unknown"))
        if realized in {"realized", "partial"}:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.TRUE,
                f"outcome_{realized}:{object_ref}",
                evidence,
                (object_ref,),
            )
        if realized in {"not_realized", "prevented"}:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.FALSE,
                f"outcome_{realized}:{object_ref}",
                evidence,
                (object_ref,),
            )
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.UNKNOWN,
            f"outcome_realization_{realized or 'unknown'}:{object_ref}",
            evidence,
            (object_ref,),
        )
    if ref_kind in {"consent", "authorization"}:
        status = _text(getattr(item, "status", "unknown"))
        if status == "active":
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.TRUE,
                f"{ref_kind}_active:{object_ref}",
                evidence,
                (object_ref,),
            )
        if status in {"expired", "revoked", "withdrawn", "superseded"}:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.FALSE,
                f"{ref_kind}_{status}:{object_ref}",
                evidence,
                (object_ref,),
            )
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.UNKNOWN,
            f"{ref_kind}_status_{status or 'unknown'}:{object_ref}",
            evidence,
            (object_ref,),
        )
    return ConditionEvaluationOutcome(
        ConditionEvaluationStatus.TRUE,
        f"{_text(ref_kind) or 'object'}_present:{object_ref}",
        evidence,
        (object_ref,),
    )


def _evaluate_member_set_term(
    snapshot: ObservationSnapshot,
    objects: Mapping[str, Any],
    term: ConditionTerm,
    cutoff: datetime,
) -> ConditionEvaluationOutcome:
    member_set = term.member_set
    if member_set is None:
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.NOT_EVALUABLE,
            "member_set_term_missing_member_set",
            (),
            (),
        )
    known = list(member_set.known)
    unknown_members = list(member_set.unknown_members)
    quantifier = _text(member_set.quantifier)
    evidence: set[str] = set()
    object_refs: set[str] = set()
    unresolved = False
    for member in known:
        state = _condition_object_state(
            snapshot,
            objects,
            _text(member.ref_kind),
            member.object_ref,
            cutoff,
        )
        evidence.update(state.evidence_refs)
        object_refs.update(state.object_refs)
        if state.status == ConditionEvaluationStatus.UNKNOWN:
            unresolved = True
        elif state.status == ConditionEvaluationStatus.NOT_EVALUABLE:
            unresolved = True
    if quantifier == "all":
        if not known:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.NOT_EVALUABLE,
                "empty_all_member_set",
                tuple(sorted(evidence)),
                tuple(sorted(object_refs)),
            )
        if unresolved:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.UNKNOWN,
                "all_member_set_unresolved",
                tuple(sorted(evidence)),
                tuple(sorted(object_refs)),
            )
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.TRUE,
            "all_member_set_present",
            tuple(sorted(evidence)),
            tuple(sorted(object_refs)),
        )
    if quantifier in {"some", "exact"}:
        if known and not unresolved:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.TRUE,
                f"{quantifier}_member_set_present",
                tuple(sorted(evidence)),
                tuple(sorted(object_refs)),
            )
        if unknown_members or member_set.closure != "closed":
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.UNKNOWN,
                f"{quantifier}_member_set_unresolved",
                tuple(sorted(evidence)),
                tuple(sorted(object_refs)),
            )
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.FALSE,
            f"{quantifier}_member_set_empty",
            tuple(sorted(evidence)),
            tuple(sorted(object_refs)),
        )
    if quantifier == "none":
        if known:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.FALSE,
                "none_member_set_present",
                tuple(sorted(evidence)),
                tuple(sorted(object_refs)),
            )
        if unknown_members or member_set.closure != "closed":
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.UNKNOWN,
                "none_member_set_unresolved",
                tuple(sorted(evidence)),
                tuple(sorted(object_refs)),
            )
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.TRUE,
            "none_member_set_confirmed_empty",
            tuple(sorted(evidence)),
            tuple(sorted(object_refs)),
        )
    return ConditionEvaluationOutcome(
        ConditionEvaluationStatus.NOT_EVALUABLE,
        f"unsupported_member_quantifier:{quantifier}",
        tuple(sorted(evidence)),
        tuple(sorted(object_refs)),
    )


def _condition_term_scalar(
    snapshot: ObservationSnapshot,
    objects: Mapping[str, Any],
    term: ConditionTerm,
) -> Any:
    if term.member_set is not None:
        return len(term.member_set.known)
    if term.object_ref is not None:
        item = objects.get(term.object_ref.object_ref)
        if item is None:
            return None
        for field_name in ("canonical_label", "predicate", "action_term"):
            value = getattr(item, field_name, None)
            if isinstance(value, str) and value:
                return value
        return term.object_ref.object_ref
    return term.value


def _compare_condition_terms(
    snapshot: ObservationSnapshot,
    objects: Mapping[str, Any],
    expression: ConditionExpression,
    cutoff: datetime,
) -> ConditionEvaluationOutcome:
    comparator = _text(expression.comparator).casefold()
    if not comparator:
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.NOT_EVALUABLE,
            "compare_requires_comparator",
            (),
            (),
        )
    values = [
        _condition_term_scalar(snapshot, objects, term)
        for term in expression.terms
    ]
    if any(value is None for value in values):
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.NOT_EVALUABLE,
            "compare_term_value_missing",
            (),
            (),
        )
    if len(values) < 2:
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.NOT_EVALUABLE,
            "compare_requires_two_terms",
            (),
            (),
        )
    left, right = values[0], values[1]
    try:
        if comparator in {"eq", "equals", "equal"}:
            result = left == right or _text(left) == _text(right)
        elif comparator in {"ne", "neq", "not_equal"}:
            result = not (left == right or _text(left) == _text(right))
        elif comparator in {"gt", "ge", "gte", "lt", "le", "lte"}:
            left_number = float(left)  # type: ignore[arg-type]
            right_number = float(right)  # type: ignore[arg-type]
            result = {
                "gt": left_number > right_number,
                "ge": left_number >= right_number,
                "gte": left_number >= right_number,
                "lt": left_number < right_number,
                "le": left_number <= right_number,
                "lte": left_number <= right_number,
            }[comparator]
        elif comparator == "in":
            result = left in right if isinstance(right, (list, tuple, set)) else _text(left) in _text(right)
        elif comparator == "contains":
            result = right in left if isinstance(left, (list, tuple, set)) else _text(right) in _text(left)
        else:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.NOT_EVALUABLE,
                f"unsupported_condition_comparator:{comparator}",
                (),
                (),
            )
    except (TypeError, ValueError):
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.NOT_EVALUABLE,
            f"condition_comparator_type_error:{comparator}",
            (),
            (),
        )
    evidence: set[str] = set()
    object_refs: set[str] = set()
    for term in expression.terms:
        if term.object_ref is None:
            continue
        object_refs.add(term.object_ref.object_ref)
        item = objects.get(term.object_ref.object_ref)
        if item is not None:
            evidence.update(
                str(ref) for ref in getattr(item, "evidence_refs", ()) or ()
            )
    status = (
        ConditionEvaluationStatus.TRUE
        if result
        else ConditionEvaluationStatus.FALSE
    )
    return ConditionEvaluationOutcome(
        status,
        f"compare_{comparator}:{_text(left)}:{_text(right)}",
        tuple(sorted(evidence)),
        tuple(sorted(object_refs)),
    )


def _evaluate_condition_expression(
    snapshot: ObservationSnapshot,
    expression: ConditionExpression,
    *,
    cutoff: datetime,
    conditions_by_id: Mapping[str, Condition],
    objects: Mapping[str, Any],
    stack: tuple[str, ...] = (),
    cache: dict[str, ConditionEvaluationOutcome] | None = None,
) -> ConditionEvaluationOutcome:
    terms = list(expression.terms)
    refs = list(expression.condition_refs)
    if not terms and not refs:
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.NOT_EVALUABLE,
            "condition_expression_empty",
            (),
            (),
        )
    operator = _text(expression.operator)
    if operator == "unknown":
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.NOT_EVALUABLE,
            "condition_operator_unknown",
            (),
            (),
        )
    if operator == "compare":
        return _compare_condition_terms(snapshot, objects, expression, cutoff)
    outcomes: list[ConditionEvaluationOutcome] = []
    for term in terms:
        if term.member_set is not None:
            outcomes.append(
                _evaluate_member_set_term(snapshot, objects, term, cutoff)
            )
            continue
        if term.object_ref is not None:
            outcomes.append(
                _condition_object_state(
                    snapshot,
                    objects,
                    _text(term.object_ref.ref_kind),
                    term.object_ref.object_ref,
                    cutoff,
                )
            )
            continue
        if term.term_kind == ConditionTermKind.LITERAL:
            if isinstance(term.value, bool):
                outcomes.append(
                    ConditionEvaluationOutcome(
                        ConditionEvaluationStatus.TRUE
                        if term.value
                        else ConditionEvaluationStatus.FALSE,
                        "literal_boolean",
                        (),
                        (),
                    )
                )
                continue
            outcomes.append(
                ConditionEvaluationOutcome(
                    ConditionEvaluationStatus.NOT_EVALUABLE,
                    "literal_term_requires_comparator",
                    (),
                    (),
                )
            )
            continue
        outcomes.append(
            ConditionEvaluationOutcome(
                ConditionEvaluationStatus.NOT_EVALUABLE,
                f"unsupported_condition_term:{_text(term.term_kind) or 'unknown'}",
                (),
                (),
            )
        )
    for condition_id in refs:
        if condition_id in stack:
            outcomes.append(
                ConditionEvaluationOutcome(
                    ConditionEvaluationStatus.NOT_EVALUABLE,
                    f"condition_ref_cycle:{condition_id}",
                    (),
                    (condition_id,),
                )
            )
            continue
        referenced = conditions_by_id.get(condition_id)
        if referenced is None:
            outcomes.append(
                ConditionEvaluationOutcome(
                    ConditionEvaluationStatus.NOT_EVALUABLE,
                    f"unresolved_condition_ref:{condition_id}",
                    (),
                    (condition_id,),
                )
            )
            continue
        cached = cache.get(condition_id) if cache is not None else None
        if cached is None:
            cached = _evaluate_condition_expression(
                snapshot,
                referenced.expression,
                cutoff=cutoff,
                conditions_by_id=conditions_by_id,
                objects=objects,
                stack=(*stack, condition_id),
                cache=cache,
            )
            if cache is not None:
                cache[condition_id] = cached
        outcomes.append(cached)
    evidence: set[str] = set()
    object_refs: set[str] = set()
    for outcome in outcomes:
        evidence.update(outcome.evidence_refs)
        object_refs.update(outcome.object_refs)
    statuses = [outcome.status for outcome in outcomes]
    reasons = [outcome.reason for outcome in outcomes]
    if operator == "not":
        if len(statuses) != 1:
            return ConditionEvaluationOutcome(
                ConditionEvaluationStatus.NOT_EVALUABLE,
                "not_operator_requires_single_term",
                tuple(sorted(evidence)),
                tuple(sorted(object_refs)),
            )
        status = statuses[0]
        if status == ConditionEvaluationStatus.TRUE:
            negated = ConditionEvaluationStatus.FALSE
        elif status == ConditionEvaluationStatus.FALSE:
            negated = ConditionEvaluationStatus.TRUE
        else:
            negated = status
        return ConditionEvaluationOutcome(
            negated,
            f"not:{reasons[0]}",
            tuple(sorted(evidence)),
            tuple(sorted(object_refs)),
        )
    if operator == "all":
        if ConditionEvaluationStatus.FALSE in statuses:
            status = ConditionEvaluationStatus.FALSE
        elif ConditionEvaluationStatus.NOT_EVALUABLE in statuses:
            status = ConditionEvaluationStatus.NOT_EVALUABLE
        elif ConditionEvaluationStatus.UNKNOWN in statuses:
            status = ConditionEvaluationStatus.UNKNOWN
        else:
            status = ConditionEvaluationStatus.TRUE
    elif operator in {"any", "condition_ref"}:
        if ConditionEvaluationStatus.TRUE in statuses:
            status = ConditionEvaluationStatus.TRUE
        elif ConditionEvaluationStatus.NOT_EVALUABLE in statuses and not any(
            item != ConditionEvaluationStatus.NOT_EVALUABLE for item in statuses
        ):
            status = ConditionEvaluationStatus.NOT_EVALUABLE
        elif all(item == ConditionEvaluationStatus.FALSE for item in statuses):
            status = ConditionEvaluationStatus.FALSE
        elif ConditionEvaluationStatus.NOT_EVALUABLE in statuses:
            status = ConditionEvaluationStatus.NOT_EVALUABLE
        else:
            status = ConditionEvaluationStatus.UNKNOWN
    else:
        return ConditionEvaluationOutcome(
            ConditionEvaluationStatus.NOT_EVALUABLE,
            f"unsupported_condition_operator:{operator}",
            tuple(sorted(evidence)),
            tuple(sorted(object_refs)),
        )
    return ConditionEvaluationOutcome(
        status,
        f"{operator}:" + "|".join(reasons),
        tuple(sorted(evidence)),
        tuple(sorted(object_refs)),
    )


def evaluate_condition(
    snapshot: ObservationSnapshot,
    condition: Condition,
    *,
    conditions_by_id: Mapping[str, Condition] | None = None,
    objects: Mapping[str, Any] | None = None,
) -> ConditionEvaluationOutcome:
    cutoff = snapshot.decision_context.evidence_cutoff
    conditions = conditions_by_id or {
        item.condition_id: item for item in snapshot.conditions
    }
    object_index = objects or _condition_objects(snapshot)
    return _evaluate_condition_expression(
        snapshot,
        condition.expression,
        cutoff=cutoff,
        conditions_by_id=conditions,
        objects=object_index,
        stack=(condition.condition_id,),
        cache={},
    )


def condition_edge_state(
    edge: Edge,
    conditions_by_id: Mapping[str, Condition],
) -> str:
    if not edge.condition_id:
        return "enabled"
    condition = conditions_by_id.get(edge.condition_id)
    if condition is None:
        return "unknown"
    status = _text(condition.evaluation_status)
    if status == "true":
        return "enabled"
    if status == "false":
        return "disabled"
    return "unknown"


def conditional_edge_enabled(
    edge: Edge,
    conditions_by_id: Mapping[str, Condition],
) -> bool:
    return condition_edge_state(edge, conditions_by_id) == "enabled"


def event_consequence_gaps(
    snapshot: ObservationSnapshot,
) -> tuple[tuple[str, str], ...]:
    """Return events with an unresolved counterparty/resource consequence."""

    cutoff = snapshot.decision_context.evidence_cutoff
    outcome_sources = {
        outcome.source_event_id
        for outcome in snapshot.outcomes
        if outcome.known_at <= cutoff
    }
    edge_refs = {
        edge.from_ref.object_ref
        for edge in snapshot.edges
        if edge.known_at <= cutoff
    } | {
        edge.to_ref.object_ref
        for edge in snapshot.edges
        if edge.known_at <= cutoff
    }
    declared_unknown = {
        _text(ref.path).casefold() for ref in snapshot.unknown_fields
    }
    gaps: list[tuple[str, str]] = []
    for event in snapshot.events:
        if event.known_at > cutoff or _text(event.event_kind) == "speech_act":
            continue
        has_counterparty = any(
            _text(participant.role) in COUNTERPARTY_ROLES
            and (participant.member_set.known or participant.member_set.unknown_members)
            for participant in event.participants
        )
        has_resource_change = bool(event.resource_refs.known) or any(
            member.ref_kind == "resource" for member in event.object_refs.known
        )
        if not has_counterparty and not has_resource_change:
            continue
        if event.event_id in outcome_sources or event.event_id in edge_refs:
            continue
        if any(
            event.event_id.casefold() in path
            and ("outcome" in path or "edge" in path or "consequence" in path)
            for path in declared_unknown
        ):
            continue
        reason = (
            "counterparty_without_outcome"
            if has_counterparty
            else "resource_change_without_outcome"
        )
        gaps.append((event.event_id, reason))
    return tuple(sorted(gaps))


def _condition_edges(snapshot: ObservationSnapshot) -> list[Edge]:
    return [edge for edge in snapshot.edges]


def apply_condition_runtime(
    snapshot: ObservationSnapshot,
    *,
    now: datetime | None = None,
) -> ObservationSnapshot:
    """Evaluate conditions and bind them to their consequences."""

    if not snapshot.conditions and not any(
        edge.condition_id for edge in snapshot.edges
    ):
        return deep_freeze_model(snapshot)
    cutoff = snapshot.decision_context.evidence_cutoff
    conditions_by_id = {
        item.condition_id: item for item in snapshot.conditions
    }
    objects = _condition_objects(snapshot)
    evaluated: list[Condition] = []
    reasons: dict[str, dict[str, Any]] = {}
    cache: dict[str, ConditionEvaluationOutcome] = {}
    excluded_future_refs = set(snapshot.excluded_future_refs)
    for condition in snapshot.conditions:
        if (
            condition.condition_slot
            and f"condition:{condition.condition_slot}:future_evaluation"
            in excluded_future_refs
        ):
            evaluated.append(condition)
            reasons[condition.condition_id] = {
                "status": _text(condition.evaluation_status),
                "reason": "future_condition_evaluation",
                "basis": _text(condition.evaluation_basis),
                "evaluated_at": None,
            }
            continue
        existing_status = _text(condition.evaluation_status)
        if existing_status in {"true", "false"}:
            evaluated.append(condition)
            reasons[condition.condition_id] = {
                "status": existing_status,
                "reason": "precomputed_evaluation",
                "basis": _text(condition.evaluation_basis),
                "evaluated_at": (
                    condition.evaluated_at.isoformat()
                    if condition.evaluated_at is not None
                    else None
                ),
            }
            continue
        outcome = cache.get(condition.condition_id)
        if outcome is None:
            outcome = _evaluate_condition_expression(
                snapshot,
                condition.expression,
                cutoff=cutoff,
                conditions_by_id=conditions_by_id,
                objects=objects,
                stack=(condition.condition_id,),
                cache=cache,
            )
            cache[condition.condition_id] = outcome
        evidence_refs = list(
            dict.fromkeys(
                [
                    *condition.evidence_refs,
                    *(
                        ref
                        for ref in outcome.evidence_refs
                        if ref in {
                            item.evidence_id for item in snapshot.evidence_index
                        }
                    ),
                ]
            )
        )
        if outcome.status in {
            ConditionEvaluationStatus.TRUE,
            ConditionEvaluationStatus.FALSE,
        }:
            evaluated_at = cutoff
            basis = ConditionEvaluationBasis.DECISION_TIME
        else:
            evaluated_at = None
            basis = ConditionEvaluationBasis.UNKNOWN
        evaluated.append(
            condition.model_copy(
                update={
                    "evaluation_status": outcome.status,
                    "evaluated_at": evaluated_at,
                    "evaluation_basis": basis,
                    "evidence_refs": evidence_refs or list(condition.evidence_refs),
                }
            )
        )
        reasons[condition.condition_id] = {
            "status": _text(outcome.status),
            "reason": outcome.reason,
            "basis": _text(basis),
            "evaluated_at": evaluated_at.isoformat() if evaluated_at else None,
            "referenced_objects": list(outcome.object_refs),
        }
    evaluated_by_id = {item.condition_id: item for item in evaluated}
    condition_edge_ids = {
        edge.condition_id for edge in snapshot.edges if edge.condition_id
    }
    generated_edges: list[Edge] = []
    existing_edge_ids = {edge.edge_id for edge in snapshot.edges}
    for condition in evaluated:
        if condition.condition_id in condition_edge_ids:
            continue
        refs = list(reasons.get(condition.condition_id, {}).get("referenced_objects", ()))
        ref_kinds = {
            term.object_ref.object_ref: _text(term.object_ref.ref_kind)
            for term in condition.expression.terms
            if term.object_ref is not None
        }
        if not refs:
            refs = [
                term.object_ref.object_ref
                for term in condition.expression.terms
                if term.object_ref is not None
            ]
        refs = [ref for ref in refs if ref in objects]
        if not refs:
            reasons[condition.condition_id]["binding_reason"] = (
                "condition_has_no_bindable_object"
            )
            continue
        target = refs[0]
        edge_id = (
            "edge-condition-scope-"
            + canonical_hash(
                {
                    "condition_id": condition.condition_id,
                    "target": target,
                }
            )[:24]
        )
        if edge_id in existing_edge_ids:
            continue
        status = _text(condition.evaluation_status)
        realization = {
            "true": "realized",
            "false": "not_realized",
            "unknown": "pending",
            "not_evaluable": "unknown",
        }.get(status, "unknown")
        known_at = min(condition.known_at, cutoff)
        generated_edges.append(
            Edge(
                edge_id=edge_id,
                edge_slot=None,
                edge_family="condition",
                edge_type="condition_scope",
                from_ref=FinalObjectRef(
                    ref_kind="condition",
                    object_ref=condition.condition_id,
                    role=None,
                ),
                to_ref=FinalObjectRef(
                    ref_kind=ref_kinds.get(target) or "other",
                    object_ref=target,
                    role=None,
                ),
                role="condition",
                content_polarity="unknown",
                modality=None,
                condition_id=condition.condition_id,
                consequence_kind="rule",
                realization_status=realization,
                causal_basis="not_applicable",
                causal_strength="not_applicable",
                valid_from=known_at,
                valid_to=None,
                asserted_at=known_at,
                first_visible_at=known_at,
                closed_at=known_at,
                known_at=known_at,
                status="asserted",
                confidence=1.0,
                evidence_refs=list(condition.evidence_refs),
                provenance={"source": "condition_runtime_binding"},
            )
        )
    updated_edges: list[Edge] = []
    for edge in snapshot.edges:
        if not edge.condition_id:
            updated_edges.append(edge)
            continue
        state = condition_edge_state(edge, evaluated_by_id)
        if state == "disabled":
            updated_edges.append(
                edge.model_copy(update={"realization_status": "not_realized"})
            )
        elif state == "unknown" and _text(edge.realization_status) == "realized":
            updated_edges.append(
                edge.model_copy(update={"realization_status": "unknown"})
            )
        else:
            updated_edges.append(edge)
    gaps = event_consequence_gaps(snapshot)
    unknown_fields = list(snapshot.unknown_fields)
    reviews = list(snapshot.review_items)
    created_at = now or snapshot.decision_context.evidence_cutoff
    existing_unknown_paths = {item.path for item in unknown_fields}
    for event_id, gap_reason in gaps:
        path = f"outcome.{event_id}.consequence"
        if path not in existing_unknown_paths:
            unknown_fields.append(
                UnknownField(
                    path=path,
                    reason=UnknownReason.NOT_MENTIONED,
                    evidence_refs=list(
                        next(
                            (
                                event.evidence_refs
                                for event in snapshot.events
                                if event.event_id == event_id
                            ),
                            (),
                        )
                    ),
                )
            )
        reviews.append(
            ReviewItem(
                review_id="review-consequence-"
                + canonical_hash({"event": event_id, "reason": gap_reason})[:24],
                review_reason=f"event_consequence_missing:{gap_reason}",
                subject_refs=[event_id],
                stage=ReviewStage.NORMALIZATION,
                severity=ReviewSeverity.BLOCKING,
                blocking_refs=[event_id],
                evidence_refs=[],
                recompute_required=False,
                created_at=created_at,
            )
        )
    for edge in updated_edges:
        condition_linked = bool(
            edge.condition_id
            or edge.from_ref.ref_kind == "condition"
            or edge.to_ref.ref_kind == "condition"
        )
        if (
            _text(edge.consequence_kind) in {"threat", "promise", "rule"}
            and not condition_linked
        ):
            reviews.append(
                ReviewItem(
                    review_id="review-edge-condition-"
                    + canonical_hash({"edge": edge.edge_id})[:24],
                    review_reason="edge_condition_missing",
                    subject_refs=[edge.edge_id],
                    stage=ReviewStage.PROJECTION,
                    severity=ReviewSeverity.BLOCKING,
                    blocking_refs=[edge.edge_id],
                    evidence_refs=list(edge.evidence_refs),
                    recompute_required=False,
                    created_at=created_at,
                )
            )
    review_by_id = {item.review_id: item for item in reviews}
    reviews = [review_by_id[key] for key in sorted(review_by_id)]
    return snapshot.model_copy(
        update={
            "conditions": evaluated,
            "edges": [*updated_edges, *generated_edges],
            "unknown_fields": unknown_fields,
            "review_items": reviews,
            "provenance": {
                **dict(snapshot.provenance),
                "condition_evaluations": reasons,
                "condition_runtime": "G3B",
            },
        }
    )


def apply_feature_semantics(
    snapshot: ObservationSnapshot,
    bundle: FeatureSemanticsBundle,
    *,
    now: datetime,
) -> ObservationSnapshot:
    claims = {claim.claim_id: claim for claim in snapshot.claims}
    propositions = {item.proposition_id: item for item in snapshot.propositions}
    events = {item.event_id: item for item in snapshot.events}
    outcomes = {outcome.outcome_id: outcome for outcome in snapshot.outcomes}
    evidence_by_id = {
        evidence.evidence_id: evidence for evidence in snapshot.evidence_index
    }
    cutoff = snapshot.decision_context.evidence_cutoff

    claim_updates: dict[str, Claim] = {}
    for record in bundle.claims:
        claim = claims.get(record.claim_id)
        if claim is None:
            raise ValueError(f"claim semantics references missing claim: {record.claim_id}")
        _require_refs(set(propositions), record.identity_proposition_refs, "identity propositions")
        _require_refs(set(claims), record.identity_claim_refs, "identity claims")
        for proposition_id in record.identity_proposition_refs:
            if propositions[proposition_id].known_at > cutoff:
                raise ValueError("identity proposition is not visible at cutoff")
        for claim_id in record.identity_claim_refs:
            if claims[claim_id].known_at > cutoff:
                raise ValueError("identity claim is not visible at cutoff")
        _require_evidence(
            evidence_by_id,
            record.verification_evidence_refs,
            cutoff,
            "verification evidence",
        )
        for link in record.information_withheld_links:
            if link.claim_ref != claim.claim_id:
                raise ValueError("withheld link claim_ref must match its owning claim")
            _require_refs(
                set(propositions),
                [link.withheld_proposition_ref],
                "withheld proposition",
            )
            _require_evidence(
                evidence_by_id,
                link.evidence_refs,
                cutoff,
                "information-withheld evidence",
            )
            if link.known_at > cutoff:
                raise ValueError("information-withheld link is not visible at cutoff")
            if propositions[link.withheld_proposition_ref].known_at > cutoff:
                raise ValueError("withheld proposition is not visible at cutoff")
        claim_updates[claim.claim_id] = claim.model_copy(
            update={
                "information_withheld_links": record.information_withheld_links,
                "identity_proposition_refs": record.identity_proposition_refs,
                "identity_claim_refs": record.identity_claim_refs,
                "verification_evidence_refs": record.verification_evidence_refs,
            }
        )

    outcome_updates: dict[str, Outcome] = {}
    for record in bundle.outcomes:
        outcome = outcomes.get(record.outcome_id)
        if outcome is None:
            raise ValueError(f"outcome semantics references missing outcome: {record.outcome_id}")
        _require_evidence(
            evidence_by_id,
            record.baseline_evidence_refs,
            cutoff,
            "baseline evidence",
        )
        if outcome.known_at > cutoff:
            raise ValueError("baseline outcome is not visible at cutoff")
        outcome_updates[outcome.outcome_id] = outcome.model_copy(
            update={"baseline_evidence_refs": record.baseline_evidence_refs}
        )

    defense_contexts: list[DefenseContext] = []
    for context in bundle.defense_contexts:
        if context.event_id not in events:
            raise ValueError(f"defense context references missing event: {context.event_id}")
        _require_refs(set(events), context.threat_event_refs, "threat events")
        _require_refs(set(claims), context.protective_intent_claim_refs, "protective claims")
        _require_refs(set(events), context.response_event_refs, "response events")
        for event_id in [*context.threat_event_refs, *context.response_event_refs]:
            if events[event_id].known_at > cutoff:
                raise ValueError("defense-referenced event is not visible at cutoff")
        for claim_id in context.protective_intent_claim_refs:
            if claims[claim_id].known_at > cutoff:
                raise ValueError("protective-intent claim is not visible at cutoff")
        _require_evidence(
            evidence_by_id,
            context.necessity_evidence_refs,
            cutoff,
            "necessity evidence",
        )
        _require_evidence(
            evidence_by_id,
            context.proportionality_evidence_refs,
            cutoff,
            "proportionality evidence",
        )
        _require_evidence(
            evidence_by_id,
            context.evidence_refs,
            cutoff,
            "defense evidence",
        )
        if context.known_at > cutoff:
            raise ValueError("defense context is not visible at cutoff")
        defense_contexts.append(context)

    generated_edges: list[Edge] = []
    existing_edge_ids = {edge.edge_id for edge in snapshot.edges}
    bindable_refs = {
        *(event.event_id for event in snapshot.events),
        *(outcome.outcome_id for outcome in snapshot.outcomes),
    }
    for record in bundle.causal_edges:
        if record.edge_id in existing_edge_ids:
            raise ValueError(f"causal edge id collides with snapshot edge: {record.edge_id}")
        if record.from_ref.ref_kind != "event" or record.to_ref.ref_kind != "outcome":
            raise ValueError("causal edge must bind event -> outcome")
        if record.from_ref.object_ref not in bindable_refs:
            raise ValueError("causal edge source must bind an event or outcome")
        if record.to_ref.object_ref not in bindable_refs:
            raise ValueError("causal edge target must bind an event or outcome")
        from_kind = "event" if record.from_ref.object_ref in events else "outcome"
        to_kind = "event" if record.to_ref.object_ref in events else "outcome"
        if record.from_ref.ref_kind != from_kind:
            raise ValueError("causal edge from_ref kind does not match target object")
        if record.to_ref.ref_kind != to_kind:
            raise ValueError("causal edge to_ref kind does not match target object")
        target_outcome = outcomes.get(record.to_ref.object_ref)
        if target_outcome is None:
            raise ValueError("causal edge target must be an outcome")
        if target_outcome.source_event_id != record.from_ref.object_ref:
            raise ValueError("causal edge event/outcome pair does not match")
        from_known = (
            events[record.from_ref.object_ref].known_at
            if from_kind == "event"
            else outcomes[record.from_ref.object_ref].known_at
        )
        to_known = (
            events[record.to_ref.object_ref].known_at
            if to_kind == "event"
            else outcomes[record.to_ref.object_ref].known_at
        )
        if from_known > cutoff or to_known > cutoff:
            raise ValueError("causal edge endpoint is not visible at cutoff")
        _require_evidence(
            evidence_by_id,
            record.evidence_refs,
            cutoff,
            "causal edge evidence",
        )
        if record.known_at > cutoff:
            raise ValueError("causal edge is not visible at cutoff")
        generated_edges.append(
            Edge(
                edge_id=record.edge_id,
                edge_slot=None,
                edge_family="causal",
                edge_type="causal_link",
                from_ref=record.from_ref,
                to_ref=record.to_ref,
                role="cause",
                content_polarity="positive",
                modality=None,
                condition_id=None,
                    consequence_kind="other",
                realization_status="unknown",
                causal_basis=record.causal_basis,
                causal_strength=record.causal_strength,
                valid_from=record.known_at,
                valid_to=None,
                asserted_at=record.known_at,
                first_visible_at=record.known_at,
                closed_at=record.known_at,
                known_at=record.known_at,
                status="asserted",
                confidence=1.0,
                evidence_refs=record.evidence_refs,
                provenance={"source": "G3B_program_causal_binding"},
            )
        )

    updated_claims = [claim_updates.get(claim.claim_id, claim) for claim in snapshot.claims]
    updated_outcomes = [
        outcome_updates.get(outcome.outcome_id, outcome)
        for outcome in snapshot.outcomes
    ]
    semantic_payload = {
        "base_fact_graph_fingerprint": snapshot.fact_graph_fingerprint,
        "claims": [
            record.model_dump(mode="json") for record in bundle.claims
        ],
        "outcomes": [
            record.model_dump(mode="json") for record in bundle.outcomes
        ],
        "defense_contexts": [
            context.model_dump(mode="json") for context in defense_contexts
        ],
        "causal_edges": [
            record.model_dump(mode="json") for record in bundle.causal_edges
        ],
    }
    fingerprint = canonical_hash(semantic_payload)
    updated = snapshot.model_copy(
        update={
            "snapshot_id": f"observation-{fingerprint[:24]}",
            "claims": updated_claims,
            "outcomes": updated_outcomes,
            "defense_contexts": defense_contexts,
            "edges": [*snapshot.edges, *generated_edges],
            "fact_graph_fingerprint": fingerprint,
            "provenance": {
                **dict(snapshot.provenance),
                "feature_semantics": "G3B",
                "feature_semantics_created_at": now.isoformat(),
            },
        }
    )
    updated = apply_condition_runtime(updated, now=now)
    condition_fingerprint = canonical_hash(
        {
            "semantic_fingerprint": fingerprint,
            "conditions": [
                {
                    "condition_id": item.condition_id,
                    "evaluation_status": _text(item.evaluation_status),
                    "evaluated_at": (
                        item.evaluated_at.isoformat()
                        if item.evaluated_at is not None
                        else None
                    ),
                    "evaluation_basis": _text(item.evaluation_basis),
                }
                for item in updated.conditions
            ],
            "condition_edges": [
                {
                    "edge_id": item.edge_id,
                    "condition_id": item.condition_id,
                    "realization_status": _text(item.realization_status),
                }
                for item in updated.edges
                if item.condition_id
            ],
        }
    )
    updated = updated.model_copy(
        update={
            "snapshot_id": f"observation-{condition_fingerprint[:24]}",
            "fact_graph_fingerprint": condition_fingerprint,
        }
    )
    return deep_freeze_model(updated)
