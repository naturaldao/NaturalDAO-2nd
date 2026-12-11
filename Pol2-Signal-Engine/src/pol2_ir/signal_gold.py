from __future__ import annotations

import copy
import json
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .engine import EuclidEngine
from .ir import compile_case_ir, fact_string, query_case_type


PROOF_PROJECTION_SCHEMA = "pol2-signal-proof-projection-v1"
PROOF_PROJECTION_FIELD = "proof_projection"


@dataclass(frozen=True)
class ProofProjection:
    case_id: str
    status: str
    derived_case_type: str | None
    case_type_rule_ids: tuple[str, ...]
    required_fact_ids: tuple[str, ...]
    required_facts: tuple[dict[str, Any], ...]
    optional_facts: tuple[dict[str, Any], ...]
    available_case_types: tuple[str, ...]
    blind_signal: str | None
    blind_signal_matches: bool | None
    hold_reasons: tuple[str, ...]
    proof: Mapping[str, Any] | None = None

    @property
    def is_hold(self) -> bool:
        return self.status == "hold"

    def to_payload(self) -> dict[str, Any]:
        return {
            "schema_version": PROOF_PROJECTION_SCHEMA,
            "status": self.status,
            "derived_case_type": self.derived_case_type,
            "case_type_rule_ids": list(self.case_type_rule_ids),
            "required_fact_ids": list(self.required_fact_ids),
            "available_case_types": list(self.available_case_types),
            "blind_signal": self.blind_signal,
            "blind_signal_matches": self.blind_signal_matches,
            "hold_reasons": list(self.hold_reasons),
        }


def compact_fact_statement(statement: str) -> str:
    """Normalize spacing outside quoted atoms so proof goals compare exactly."""

    rendered: list[str] = []
    quoted = False
    escaped = False
    for character in statement:
        if quoted:
            rendered.append(character)
            if escaped:
                escaped = False
            elif character == "\\":
                escaped = True
            elif character == '"':
                quoted = False
        elif character == '"':
            quoted = True
            rendered.append(character)
        elif not character.isspace():
            rendered.append(character)
    return "".join(rendered)


def _proof_rule_ids(proof: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(proof, Mapping):
        rule_id = proof.get("rule_id")
        if isinstance(rule_id, str) and rule_id:
            found.add(rule_id)
        for value in proof.values():
            found.update(_proof_rule_ids(value))
    elif isinstance(proof, list):
        for value in proof:
            found.update(_proof_rule_ids(value))
    return found


def _proof_fact_goals(proof: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(proof, Mapping):
        goal = proof.get("goal")
        if proof.get("type") == "fact" and isinstance(goal, str):
            found.add(compact_fact_statement(goal))
        for value in proof.values():
            found.update(_proof_fact_goals(value))
    elif isinstance(proof, list):
        for value in proof:
            found.update(_proof_fact_goals(value))
    return found


def _solution_case_types(result: Any) -> dict[str, set[str]]:
    by_type: dict[str, set[str]] = defaultdict(set)
    for solution in result.solutions:
        substitutions = solution.get("substitutions") or {}
        case_type = substitutions.get("$type", substitutions.get("type"))
        if case_type is None:
            continue
        by_type[str(case_type)].update(_proof_rule_ids(solution.get("proof")))
    return dict(by_type)


def _aggregate_response_presence(values: Iterable[str]) -> str:
    known = {value for value in values if value != "unknown"}
    if "present" in known:
        return "present"
    if "none" in known:
        return "none"
    return "unknown"


def _aggregate_interference(values: Iterable[str]) -> str:
    known = {value for value in values if value != "unknown"}
    specific = sorted(value for value in known if value != "none")
    if len(specific) == 1:
        return specific[0]
    if len(specific) > 1:
        return "unknown"
    return "none" if "none" in known else "unknown"


def event_and_policy_facts(
    *,
    case_id: str,
    event_structure: Mapping[str, Any] | None,
    policy_metadata: Mapping[str, Any] | None,
) -> list[str]:
    """Build non-observation engine controls from accepted event/policy gold."""

    utterances = event_structure.get("utterances", []) if isinstance(event_structure, Mapping) else []
    if not isinstance(utterances, list):
        utterances = []
    response_values = [
        str(item.get("response_presence"))
        for item in utterances
        if isinstance(item, Mapping) and item.get("response_presence") not in {None, "unknown"}
    ]
    interference_values = [
        str(item.get("interference"))
        for item in utterances
        if isinstance(item, Mapping) and item.get("interference") not in {None, "unknown"}
    ]
    extra: list[str] = []
    response = _aggregate_response_presence(response_values)
    interference = _aggregate_interference(interference_values)
    if response != "unknown":
        extra.append(fact_string("response_presence", [case_id, response]))
    if interference != "unknown":
        extra.append(fact_string("interference", [case_id, interference]))

    metadata = policy_metadata if isinstance(policy_metadata, Mapping) else {}
    conflict = metadata.get("evidence_conflict")
    if isinstance(conflict, Mapping) and conflict.get("present") is True:
        extra.append(fact_string("mixed_evidence", [case_id, "present"]))
    coverage_gap = metadata.get("coverage_gap")
    if isinstance(coverage_gap, Mapping) and coverage_gap.get("present") is True:
        extra.append(fact_string("coverage_gap", [case_id, "present"]))
    if metadata.get("relation_conclusion_status") == "no_conclusive":
        extra.append(fact_string("relation_conclusion_status", [case_id, "no_conclusive"]))
    return extra


def projection_engine_inputs(
    required_facts: Sequence[Mapping[str, Any]],
    *,
    case_id: str,
    relation_presence: str,
    event_structure: Mapping[str, Any] | None,
    policy_metadata: Mapping[str, Any] | None,
) -> tuple[list[str], list[str]]:
    """Return engine inputs. Optional observations are intentionally excluded."""

    facts: list[str] = []
    for fact in required_facts:
        if not isinstance(fact, Mapping):
            continue
        predicate = str(fact.get("predicate", ""))
        args = fact.get("args")
        if not predicate or not isinstance(args, list):
            continue
        facts.append(fact_string(predicate, args))
        if predicate == "event" and len(args) >= 2:
            facts.append(fact_string("utterance", [args[1], case_id]))
    return facts, event_and_policy_facts(
        case_id=case_id,
        event_structure=event_structure,
        policy_metadata=policy_metadata,
    )


def _case_type_rules(result: Any, case_type: str) -> set[str]:
    return _solution_case_types(result).get(case_type, set())


def _dedupe_facts(
    facts: Sequence[Mapping[str, Any]],
) -> tuple[list[dict[str, Any]], list[str]]:
    accepted: list[dict[str, Any]] = []
    hold_reasons: list[str] = []
    seen: set[tuple[str, tuple[Any, ...]]] = set()
    seen_ids: set[str] = set()
    for fact in facts:
        if not isinstance(fact, Mapping):
            hold_reasons.append("accepted_fact_not_object")
            continue
        predicate = fact.get("predicate")
        args = fact.get("args")
        fact_id = fact.get("fact_id")
        if not isinstance(predicate, str) or not predicate:
            hold_reasons.append("accepted_fact_missing_predicate")
            continue
        if not isinstance(args, list) or not args:
            hold_reasons.append(f"accepted_fact_missing_args:{fact_id or predicate}")
            continue
        if not isinstance(fact_id, str) or not fact_id:
            hold_reasons.append(f"accepted_fact_missing_id:{predicate}")
            continue
        signature = (predicate, tuple(args))
        if signature in seen:
            continue
        seen.add(signature)
        if fact_id in seen_ids:
            hold_reasons.append(f"duplicate_fact_id:{fact_id}")
            continue
        seen_ids.add(fact_id)
        accepted.append(copy.deepcopy(dict(fact)))
    return accepted, hold_reasons


def _fact_statement_index(
    accepted: Sequence[Mapping[str, Any]],
    case_id: str,
) -> tuple[list[str], dict[str, str]]:
    statements: list[str] = []
    by_statement: dict[str, str] = {}
    for fact in accepted:
        predicate = str(fact["predicate"])
        args = list(fact["args"])
        fact_id = str(fact["fact_id"])
        statement = compact_fact_statement(fact_string(predicate, args))
        statements.append(statement)
        by_statement.setdefault(statement, fact_id)
        if predicate == "event" and len(args) >= 2:
            utterance_statement = compact_fact_statement(
                fact_string("utterance", [args[1], case_id])
            )
            statements.append(utterance_statement)
            by_statement.setdefault(utterance_statement, fact_id)
    return list(dict.fromkeys(statements)), by_statement


def _select_proof_certificate(
    result: Any,
    *,
    case_type: str,
    by_statement: Mapping[str, str],
) -> tuple[tuple[str, ...], tuple[str, ...], Mapping[str, Any]] | None:
    candidates: list[
        tuple[
            tuple[int, tuple[str, ...], tuple[str, ...], str],
            tuple[str, ...],
            tuple[str, ...],
            Mapping[str, Any],
        ]
    ] = []
    for solution in result.solutions:
        substitutions = solution.get("substitutions") or {}
        observed_type = substitutions.get("$type", substitutions.get("type"))
        if str(observed_type) != case_type:
            continue
        proof = solution.get("proof")
        if not isinstance(proof, Mapping):
            continue
        goals = _proof_fact_goals(proof)
        required_ids = tuple(
            sorted({by_statement[goal] for goal in goals if goal in by_statement})
        )
        rule_ids = tuple(sorted(_proof_rule_ids(proof)))
        canonical_proof = json.dumps(proof, ensure_ascii=True, sort_keys=True, separators=(",", ":"))
        key = (len(required_ids), rule_ids, required_ids, canonical_proof)
        candidates.append((key, required_ids, rule_ids, proof))
    if not candidates:
        return None
    _, required_ids, rule_ids, proof = min(candidates, key=lambda item: item[0])
    return required_ids, rule_ids, proof


def _hold_projection(
    *,
    case_id: str,
    accepted: Sequence[dict[str, Any]],
    derived_case_type: str | None,
    available_case_types: Sequence[str],
    blind_signal: str | None,
    hold_reasons: Sequence[str],
    required_ids: Sequence[str] = (),
    rule_ids: Sequence[str] = (),
    proof: Mapping[str, Any] | None = None,
) -> ProofProjection:
    required_set = set(required_ids)
    required = tuple(copy.deepcopy(fact) for fact in accepted if fact["fact_id"] in required_set)
    optional = tuple(copy.deepcopy(fact) for fact in accepted if fact["fact_id"] not in required_set)
    match = None if blind_signal is None or derived_case_type is None else derived_case_type == blind_signal
    return ProofProjection(
        case_id=case_id,
        status="hold",
        derived_case_type=derived_case_type,
        case_type_rule_ids=tuple(sorted(rule_ids)),
        required_fact_ids=tuple(sorted(required_set)),
        required_facts=required,
        optional_facts=optional,
        available_case_types=tuple(sorted(available_case_types)),
        blind_signal=blind_signal,
        blind_signal_matches=match,
        hold_reasons=tuple(dict.fromkeys(hold_reasons)),
        proof=proof,
    )


def project_signal_required_facts(
    *,
    case_id: str,
    accepted_facts: Sequence[Mapping[str, Any]],
    relation_presence: str,
    event_structure: Mapping[str, Any] | None,
    policy_metadata: Mapping[str, Any] | None,
    blind_signal: str | None = None,
    engine: EuclidEngine | None = None,
) -> ProofProjection:
    """Project required observations from case-type proofs.

    The projection has no access to a gold signal. ``blind_signal`` is used only
    after the case type and proof closure have been computed.
    """

    engine = engine or EuclidEngine("native")
    accepted, input_holds = _dedupe_facts(accepted_facts)
    if input_holds:
        return _hold_projection(
            case_id=case_id,
            accepted=accepted,
            derived_case_type=None,
            available_case_types=(),
            blind_signal=blind_signal,
            hold_reasons=input_holds,
        )

    statements, by_statement = _fact_statement_index(accepted, case_id)
    extras = event_and_policy_facts(
        case_id=case_id,
        event_structure=event_structure,
        policy_metadata=policy_metadata,
    )
    try:
        compiled = compile_case_ir(
            case_id=case_id,
            relation_presence=relation_presence,
            facts=statements,
            extra_facts=extras,
            query=query_case_type(case_id),
        )
        result = engine.reason(compiled)
    except Exception as exc:
        return _hold_projection(
            case_id=case_id,
            accepted=accepted,
            derived_case_type=None,
            available_case_types=(),
            blind_signal=blind_signal,
            hold_reasons=(f"engine_error:{type(exc).__name__}:{exc}",),
        )

    available = tuple(sorted(_solution_case_types(result)))
    if not available:
        return _hold_projection(
            case_id=case_id,
            accepted=accepted,
            derived_case_type=None,
            available_case_types=available,
            blind_signal=blind_signal,
            hold_reasons=("case_type_not_derived",),
        )
    if len(available) != 1:
        return _hold_projection(
            case_id=case_id,
            accepted=accepted,
            derived_case_type=None,
            available_case_types=available,
            blind_signal=blind_signal,
            hold_reasons=(f"case_type_ambiguous:{','.join(available)}",),
        )

    derived_case_type = available[0]
    certificate = _select_proof_certificate(
        result,
        case_type=derived_case_type,
        by_statement=by_statement,
    )
    if certificate is None:
        return _hold_projection(
            case_id=case_id,
            accepted=accepted,
            derived_case_type=derived_case_type,
            available_case_types=available,
            blind_signal=blind_signal,
            hold_reasons=("case_type_proof_missing",),
        )
    required_ids, certificate_rules, proof = certificate
    required_set = set(required_ids)
    required_facts = [fact for fact in accepted if fact["fact_id"] in required_set]

    closure_facts, closure_extras = projection_engine_inputs(
        required_facts,
        case_id=case_id,
        relation_presence=relation_presence,
        event_structure=event_structure,
        policy_metadata=policy_metadata,
    )
    try:
        closure_compiled = compile_case_ir(
            case_id=case_id,
            relation_presence=relation_presence,
            facts=closure_facts,
            extra_facts=closure_extras,
            query=query_case_type(case_id),
        )
        closure_result = engine.reason(closure_compiled)
        closure_types = _solution_case_types(closure_result)
    except Exception as exc:
        return _hold_projection(
            case_id=case_id,
            accepted=accepted,
            derived_case_type=derived_case_type,
            available_case_types=available,
            blind_signal=blind_signal,
            hold_reasons=(f"closure_engine_error:{type(exc).__name__}:{exc}",),
            required_ids=required_ids,
            rule_ids=certificate_rules,
            proof=proof,
        )
    if set(closure_types) != {derived_case_type}:
        return _hold_projection(
            case_id=case_id,
            accepted=accepted,
            derived_case_type=derived_case_type,
            available_case_types=tuple(sorted(closure_types)),
            blind_signal=blind_signal,
            hold_reasons=(
                "proof_closure_not_self_sufficient",
                f"closure_types:{','.join(sorted(closure_types))}",
            ),
            required_ids=required_ids,
            rule_ids=certificate_rules,
            proof=proof,
        )

    closure_rules = tuple(sorted(_case_type_rules(closure_result, derived_case_type)))
    blind_matches = None if blind_signal is None else derived_case_type == blind_signal
    if blind_matches is False:
        return _hold_projection(
            case_id=case_id,
            accepted=accepted,
            derived_case_type=derived_case_type,
            available_case_types=available,
            blind_signal=blind_signal,
            hold_reasons=(
                f"blind_signal_mismatch:derived={derived_case_type}:blind={blind_signal}",
            ),
            required_ids=required_ids,
            rule_ids=closure_rules,
            proof=proof,
        )

    required = tuple(copy.deepcopy(fact) for fact in accepted if fact["fact_id"] in required_set)
    optional = tuple(copy.deepcopy(fact) for fact in accepted if fact["fact_id"] not in required_set)
    return ProofProjection(
        case_id=case_id,
        status="consistent",
        derived_case_type=derived_case_type,
        case_type_rule_ids=closure_rules,
        required_fact_ids=tuple(sorted(required_set)),
        required_facts=required,
        optional_facts=optional,
        available_case_types=available,
        blind_signal=blind_signal,
        blind_signal_matches=blind_matches,
        hold_reasons=(),
        proof=proof,
    )
