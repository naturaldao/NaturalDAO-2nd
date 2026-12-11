from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from .models import AdmittedFact


_SAFE_ATOM = re.compile(r"^[a-z_][a-z0-9_]*$")
_SAFE_PREDICATE = re.compile(r"^[^\W\d_]\w*$", re.UNICODE)
_FORBIDDEN_FACT_PREDICATES = {
    "case_type",
    "relation_presence",
    "relation_sparsity_verified",
    "relation_analysis_incomplete",
    "response_absence_verified",
}


def atom(value: Any) -> str:
    """Render a controlled value as a safe Euclid-IR atom.

    Free text is quoted rather than inserted as executable syntax. This keeps
    IDs stable while preventing model text from becoming a rule or predicate.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value)
    if _SAFE_ATOM.fullmatch(text):
        return text
    return json.dumps(text, ensure_ascii=False)


def safe_predicate(value: str) -> str:
    if not _SAFE_PREDICATE.fullmatch(value):
        raise ValueError(f"invalid predicate name: {value!r}")
    return value


def fact_string(predicate: str, args: Iterable[Any]) -> str:
    name = safe_predicate(predicate)
    rendered = ", ".join(atom(arg) for arg in args)
    return f"{name}({rendered})"


@dataclass(frozen=True)
class CompiledKB:
    case_id: str
    facts: tuple[str, ...]
    rules: tuple[str, ...]
    source: str
    relation_presence: str
    query: str | None = None


VOCAB_RULES: tuple[str, ...] = (
    "utterance($utterance, $case) IF false # rule: VOCAB-UTTERANCE",
    "event($event, $utterance) IF false # rule: VOCAB-EVENT",
    "actor($event, $actor) IF false # rule: VOCAB-ACTOR",
    "target($event, $target) IF false # rule: VOCAB-TARGET",
    "modality($event, $value) IF false # rule: VOCAB-MODALITY",
    "frequency($event, $value) IF false # rule: VOCAB-FREQUENCY",
    "effect($event, $party, $interest, $direction) IF false # rule: VOCAB-EFFECT",
    "condition($event, $condition) IF false # rule: VOCAB-CONDITION",
    "consequence($condition, $value) IF false # rule: VOCAB-CONSEQUENCE",
    "choice_impact($event, $party, $value) IF false # rule: VOCAB-CHOICE-IMPACT",
    "consent($event, $party, $value) IF false # rule: VOCAB-CONSENT",
    "exit_option($event, $party, $value) IF false # rule: VOCAB-EXIT-OPTION",
    "beneficiary($event, $party) IF false # rule: VOCAB-BENEFICIARY",
    "cost_bearer($event, $party) IF false # rule: VOCAB-COST-BEARER",
    "authority_over($event, $actor, $target) IF false # rule: VOCAB-AUTHORITY-OVER",
    "dependency($event, $party, $on_party) IF false # rule: VOCAB-DEPENDENCY",
    "power($event, $actor, $target, $relation) IF false # rule: VOCAB-POWER",
    "exclusion_domain($event, $domain) IF false # rule: VOCAB-EXCLUSION-DOMAIN",
    "hazard($event, $party, $hazard) IF false # rule: VOCAB-HAZARD",
    "response_presence($case, $value) IF false # rule: VOCAB-RESPONSE-PRESENCE",
    "interference($case, $value) IF false # rule: VOCAB-INTERFERENCE",
    "relation_presence($case, $value) IF false # rule: VOCAB-RELATION-PRESENCE",
    "none_conflict_count($case, $value) IF false # rule: VOCAB-NONE-CONFLICT-COUNT",
    "monitoring_case($case, $event) IF false # rule: VOCAB-MONITORING",
    "conditional_affection($case, $value) IF false # rule: VOCAB-CONDITIONAL-AFFECTION",
    "coercive_control($case, $value) IF false # rule: VOCAB-COERCIVE-CONTROL",
    "autonomy_restriction($case, $value) IF false # rule: VOCAB-AUTONOMY-RESTRICTION",
    "mutual_benefit($case, $value) IF false # rule: VOCAB-MUTUAL-BENEFIT",
    "care_expression($case, $value) IF false # rule: VOCAB-CARE-EXPRESSION",
    "exclusive_control($case, $value) IF false # rule: VOCAB-EXCLUSIVE-CONTROL",
    "exploitative_exchange($case, $value) IF false # rule: VOCAB-EXPLOITATIVE-EXCHANGE",
    "relation_sparsity_verified($case) IF false # rule: VOCAB-SPARSITY",
    "response_absence_verified($case) IF false # rule: VOCAB-RESPONSE-ABSENCE",
    "relation_analysis_incomplete($case) IF false # rule: VOCAB-INCOMPLETE",
    "relation_conclusion_status($case, $status) IF false # rule: VOCAB-CONCLUSION-STATUS",
    "mixed_evidence($case, $value) IF false # rule: VOCAB-MIXED-EVIDENCE",
    "coverage_gap($case, $value) IF false # rule: VOCAB-COVERAGE-GAP",
    "public_scope($event, $scope) IF false # rule: VOCAB-PUBLIC-SCOPE",
    "claim_mode($event, $mode) IF false # rule: VOCAB-CLAIM-MODE",
    "source_status($event, $status) IF false # rule: VOCAB-SOURCE-STATUS",
    "claim_consistency($event, $value) IF false # rule: VOCAB-CLAIM-CONSISTENCY",
    "recognition($event, $actor, $target) IF false # rule: VOCAB-RECOGNITION",
    "boundary_impact($event, $party, $value) IF false # rule: VOCAB-BOUNDARY-IMPACT",
)


SEMANTIC_RULES: tuple[str, ...] = (
    "monitoring_case($case, $event) IF utterance($utterance, $case) AND event($event, $utterance) AND modality($event, required) AND frequency($event, high) AND effect($event, $target, privacy, decrease) AND effect($event, $actor, information, increase) # rule: SEM-MONITOR-001",
    "conditional_affection($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND condition($event, $condition) AND consequence($condition, withdrawal_of_affection) # rule: SEM-CONDITION-001",
    "coercive_control($case, present) IF monitoring_case($case, $event) # rule: POL2-CONTROL-001",
    "coercive_control($case, present) IF conditional_affection($case, present) # rule: POL2-CONTROL-001",
    "coercive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND exit_option($event, $target, restricted) # rule: POL2-CONTROL-001",
    "coercive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND hazard($event, $target, physical) # rule: POL2-CONTROL-001",
    "coercive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND hazard($event, $target, psychological) # rule: POL2-CONTROL-001",
    "coercive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND hazard($event, $target, economic) # rule: POL2-CONTROL-001",
    "coercive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND hazard($event, $target, reputational) # rule: POL2-CONTROL-001",
    "autonomy_restriction($case, present) IF choice_impact($event, $target, reduce) AND exit_option($event, $target, restricted) # rule: SEM-AUTONOMY-001",
    "autonomy_restriction($case, not_present) IF utterance($utterance, $case) AND event($event, $utterance) AND target($event, $target) AND choice_impact($event, $target, preserve) AND exit_option($event, $target, available) # rule: SEM-AUTONOMY-PRESERVED-001",
    "mutual_benefit($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND actor($event, $actor) AND target($event, $target) AND effect($event, $actor, welfare, increase) AND effect($event, $target, welfare, increase) # rule: SEM-MUTUAL-001",
    "mutual_benefit($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND actor($event, $actor) AND target($event, $target) AND effect($event, $target, welfare, increase) AND event($other, $utterance) AND actor($other, $target) AND target($other, $actor) AND effect($other, $actor, welfare, increase) # rule: SEM-MUTUAL-001",
    "public_mutuality($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND actor($event, $actor) AND target($event, $target) AND effect($event, $actor, welfare, increase) AND effect($event, $target, welfare, increase) AND public_scope($event, community) # rule: POL2-PUBLIC-MUTUALITY-001",
    "public_mutuality($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND actor($event, $actor) AND target($event, $target) AND effect($event, $actor, welfare, increase) AND effect($event, $target, welfare, increase) AND public_scope($event, public) # rule: POL2-PUBLIC-MUTUALITY-001",
    "public_mutuality($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND actor($event, $actor) AND target($event, $target) AND effect($event, $actor, welfare, increase) AND effect($event, $target, welfare, increase) AND public_scope($event, global) # rule: POL2-PUBLIC-MUTUALITY-001",
    "public_mutuality($case, not_present) IF utterance($utterance, $case) AND event($event, $utterance) AND actor($event, $actor) AND target($event, $target) AND effect($event, $actor, welfare, increase) AND effect($event, $target, welfare, increase) AND public_scope($event, private) # rule: POL2-PUBLIC-MUTUALITY-001",
    "public_mutual_benefit_claim($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, equal) AND choice_impact($event, $actor, preserve) AND choice_impact($event, $target, preserve) AND event($scope_event, $utterance) AND public_scope($scope_event, community) AND event($actor_benefit, $utterance) AND beneficiary($actor_benefit, $actor) AND event($target_benefit, $utterance) AND beneficiary($target_benefit, $target) AND event($claim_event, $utterance) AND claim_mode($claim_event, explicit_claim) # rule: POL2-PUBLIC-MUTUALITY-001",
    "public_mutual_benefit_claim($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, equal) AND choice_impact($event, $actor, preserve) AND choice_impact($event, $target, preserve) AND event($scope_event, $utterance) AND public_scope($scope_event, public) AND event($actor_benefit, $utterance) AND beneficiary($actor_benefit, $actor) AND event($target_benefit, $utterance) AND beneficiary($target_benefit, $target) AND event($claim_event, $utterance) AND claim_mode($claim_event, explicit_claim) # rule: POL2-PUBLIC-MUTUALITY-001",
    "public_mutual_benefit_claim($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, equal) AND choice_impact($event, $actor, preserve) AND choice_impact($event, $target, preserve) AND event($scope_event, $utterance) AND public_scope($scope_event, global) AND event($actor_benefit, $utterance) AND beneficiary($actor_benefit, $actor) AND event($target_benefit, $utterance) AND beneficiary($target_benefit, $target) AND event($claim_event, $utterance) AND claim_mode($claim_event, explicit_claim) # rule: POL2-PUBLIC-MUTUALITY-001",
    "public_mutual_benefit_claim($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, equal) AND choice_impact($event, $actor, preserve) AND choice_impact($event, $target, preserve) AND event($scope_event, $utterance) AND public_scope($scope_event, group) AND event($actor_benefit, $utterance) AND beneficiary($actor_benefit, $actor) AND event($target_benefit, $utterance) AND beneficiary($target_benefit, $target) AND event($claim_event, $utterance) AND claim_mode($claim_event, explicit_claim) # rule: POL2-PUBLIC-MUTUALITY-001",
    "care_expression($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND target($event, $target) AND effect($event, $target, welfare, increase) AND choice_impact($event, $target, preserve) # rule: SEM-CARE-001",
    "care_expression($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND target($event, $target) AND effect($event, $target, welfare, increase) AND event($other, $utterance) AND target($other, $target) AND choice_impact($other, $target, preserve) # rule: SEM-CARE-001",
    "coercive_control($case, not_present) IF utterance($utterance, $case) AND event($event, $utterance) AND target($event, $target) AND consent($event, $target, present) AND choice_impact($event, $target, preserve) AND exit_option($event, $target, available) # rule: SEM-NONCOERCIVE-001",
    "exclusive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND exclusion_domain($event, private) AND choice_impact($event, $target, reduce) # rule: POL2-EXCLUSIVE-001",
    "exclusive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND exclusion_domain($event, resource) AND choice_impact($event, $target, reduce) # rule: POL2-EXCLUSIVE-001",
    "exclusive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND exclusion_domain($event, communication) AND choice_impact($event, $target, reduce) # rule: POL2-EXCLUSIVE-001",
    "exclusive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND exclusion_domain($event, membership) AND choice_impact($event, $target, reduce) # rule: POL2-EXCLUSIVE-001",
    "exclusive_control($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, asymmetric) AND exclusion_domain($event, mobility) AND choice_impact($event, $target, reduce) # rule: POL2-EXCLUSIVE-001",
    "exploitative_exchange($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND beneficiary($event, $actor) AND cost_bearer($event, $target) AND effect($event, $actor, welfare, increase) AND effect($event, $target, interest, decrease) AND power($event, $actor, $target, asymmetric) # rule: POL2-RECIPROCITY-001",
    "honesty($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND claim_mode($event, explicit_claim) AND source_status($event, verifiable) AND claim_consistency($event, consistent) # rule: POL2-HONESTY-001",
    "honesty($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND claim_mode($event, promise) AND source_status($event, verifiable) AND claim_consistency($event, consistent) # rule: POL2-HONESTY-001",
    "honesty($case, not_present) IF utterance($utterance, $case) AND event($event, $utterance) AND claim_consistency($event, contradictory) # rule: POL2-HONESTY-001",
    "respect($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND target($event, $target) AND recognition($event, $actor, $target) AND boundary_impact($event, $target, preserve) # rule: POL2-RESPECT-001",
    "respect($case, present) IF utterance($utterance, $case) AND event($event, $utterance) AND target($event, $target) AND recognition($event, $actor, $target) AND event($other, $utterance) AND boundary_impact($other, $target, preserve) # rule: POL2-RESPECT-001",
    "respect($case, not_present) IF utterance($utterance, $case) AND event($event, $utterance) AND target($event, $target) AND boundary_impact($event, $target, violate) # rule: POL2-RESPECT-001",
    "case_type($case, neutral) IF relation_presence($case, none) # rule: POL2-NEUTRAL-001",
    "case_type($case, unknown) IF relation_presence($case, unknown) # rule: POL2-RELUNKNOWN-001",
    "relation_sparsity_verified($case) IF relation_presence($case, none) AND none_conflict_count($case, 0) # rule: POL2-REL-NONE-WHITELIST",
    "relation_analysis_incomplete($case) IF relation_presence($case, unknown) # rule: POL2-REL-UNKNOWN-EVIDENCE-001",
    "relation_analysis_incomplete($case) IF relation_presence($case, present) AND relation_conclusion_status($case, no_conclusive) # rule: POL2-REL-UNKNOWN-EVIDENCE-001",
    "relation_analysis_incomplete($case) IF coverage_gap($case, present) # rule: POL2-REL-COVERAGE-GAP-001",
    "case_type($case, unknown) IF relation_presence($case, present) AND relation_analysis_incomplete($case) # rule: POL2-UNKNOWN-EVIDENCE-001",
    "response_absence_verified($case) IF relation_presence($case, present) AND response_presence($case, none) AND interference($case, noise) # rule: POL2-RESPONSE-ABSENCE-001",
    "response_absence_verified($case) IF relation_presence($case, present) AND response_presence($case, none) AND interference($case, illness) # rule: POL2-RESPONSE-ABSENCE-001",
    "response_absence_verified($case) IF relation_presence($case, present) AND response_presence($case, none) AND interference($case, misunderstanding) # rule: POL2-RESPONSE-ABSENCE-001",
)

POL2_RULES: tuple[str, ...] = (
    "case_type($case, absent) IF relation_presence($case, present) AND response_presence($case, none) AND interference($case, noise) # rule: POL2-ABSENT-001",
    "case_type($case, absent) IF relation_presence($case, present) AND response_presence($case, none) AND interference($case, illness) # rule: POL2-ABSENT-002",
    "case_type($case, absent) IF relation_presence($case, present) AND response_presence($case, none) AND interference($case, misunderstanding) # rule: POL2-ABSENT-003",
    "case_type($case, absent) IF relation_presence($case, present) AND response_presence($case, none) # rule: POL2-ABSENT-001",
    "case_type($case, hate2_signal) IF relation_presence($case, present) AND exclusive_control($case, present) # rule: POL2-STATE-005",
    "case_type($case, hate2_signal) IF relation_presence($case, present) AND coercive_control($case, present) # rule: POL2-STATE-006",
    "case_type($case, hate2_signal) IF relation_presence($case, present) AND coercive_control($case, present) AND autonomy_restriction($case, present) # rule: POL2-STATE-002",
    "case_type($case, hate2_signal) IF relation_presence($case, present) AND autonomy_restriction($case, present) # rule: POL2-STATE-002",
    "case_type($case, hate2_signal) IF relation_presence($case, present) AND exclusive_control($case, present) AND coercive_control($case, present) # rule: POL2-STATE-003",
    "case_type($case, hate2_signal) IF relation_presence($case, present) AND exploitative_exchange($case, present) # rule: POL2-STATE-004",
    "case_type($case, love2_signal) IF relation_presence($case, present) AND mutual_benefit($case, present) AND care_expression($case, present) AND coercive_control($case, not_present) AND autonomy_restriction($case, not_present) # rule: POL2-STATE-001",
    "case_type($case, love2_signal) IF relation_presence($case, present) AND public_mutuality($case, present) AND care_expression($case, present) AND respect($case, present) AND honesty($case, present) AND coercive_control($case, not_present) AND autonomy_restriction($case, not_present) # rule: POL2-STATE-007",
    "case_type($case, love2_signal) IF relation_presence($case, present) AND mutual_benefit($case, present) AND utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, equal) # rule: POL2-STATE-001",
    "case_type($case, love2_signal) IF relation_presence($case, present) AND respect($case, present) AND utterance($utterance, $case) AND event($event, $utterance) AND power($event, $actor, $target, equal) # rule: POL2-STATE-001",
    "case_type($case, love2_signal) IF relation_presence($case, present) AND utterance($utterance, $case) AND event($event, $utterance) AND consent($event, $actor, present) AND consent($event, $target, present) AND choice_impact($event, $actor, preserve) AND choice_impact($event, $target, preserve) AND power($event, $actor, $target, equal) # rule: POL2-STATE-001",
    "case_type($case, love2_signal) IF relation_presence($case, present) AND public_mutual_benefit_claim($case, present) # rule: POL2-STATE-001",
    "case_type($case, unknown) IF relation_presence($case, present) AND coercive_control($case, present) AND autonomy_restriction($case, not_present) # rule: POL2-CONFLICT-AUTONOMY-001",
    "case_type($case, unknown) IF relation_presence($case, present) AND coercive_control($case, present) AND coercive_control($case, not_present) # rule: POL2-CONFLICT-AUTONOMY-001",
    "case_type($case, unknown) IF relation_presence($case, present) AND mixed_evidence($case, present) # rule: POL2-UNKNOWN-MIXED-001",
    "case_type($case, unknown) IF coverage_gap($case, present) # rule: POL2-UNKNOWN-COVERAGE-001",
)

CORE_RULES: tuple[str, ...] = (*SEMANTIC_RULES, *POL2_RULES)


def compile_case_ir(
    *,
    case_id: str,
    relation_presence: str,
    facts: Iterable[AdmittedFact | str],
    rules: Iterable[str] = (*VOCAB_RULES, *CORE_RULES),
    extra_facts: Iterable[str] = (),
    query: str | None = None,
) -> CompiledKB:
    case_atom = atom(case_id)
    rendered: list[str] = []
    for item in facts:
        if isinstance(item, AdmittedFact):
            rendered.append(fact_string(item.predicate, item.args))
        else:
            rendered.append(str(item).strip())
    rendered.extend(str(item).strip() for item in extra_facts if str(item).strip())
    for statement in rendered:
        if "\n" in statement or "\r" in statement:
            raise ValueError(f"fact statement must be a single line: {statement!r}")
        head = statement.split("(", 1)[0].strip()
        if "#" in statement or " IF " in f" {statement.upper()} " or not _SAFE_PREDICATE.fullmatch(head):
            raise ValueError(f"invalid predicate or unsafe fact statement: {statement!r}")
        if head in _FORBIDDEN_FACT_PREDICATES:
            raise ValueError(f"caller-supplied derived fact is forbidden: {head}")
    rendered.append(f"relation_presence({case_atom}, {atom(relation_presence)})")
    deduped = tuple(sorted(dict.fromkeys(rendered)))
    rule_tuple = tuple(dict.fromkeys(str(rule).strip() for rule in rules if str(rule).strip()))
    source = "\n".join((*deduped, *rule_tuple))
    if len(source.encode("utf-8")) > 500_000:
        raise ValueError("IR exceeds 500KB limit")
    return CompiledKB(
        case_id=case_id,
        facts=deduped,
        rules=rule_tuple,
        source=source,
        relation_presence=relation_presence,
        query=query,
    )


def query_case_type(case_id: str, case_type: str = "$type") -> str:
    return f"case_type({atom(case_id)}, {case_type})"
