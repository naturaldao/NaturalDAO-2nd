from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .enums import CaseType, CoverageState, ReasonCode, RelationPresence, VerdictValue
from .models import RelationPresenceDetail, Verdict, VersionSet


DEFAULT_VERSIONS = VersionSet(
    theory="v0.6",
    schema="v0.6",
    rules="v0.7",
    extractor="unknown",
    policy="v0.6",
)

NO_ENGINE_PROOF_RULE_ID = "POLICY-NO-ENGINE-PROOF-001"
POLICY_ACTIONS = frozenset(
    {"pass", "pass_with_note", "not_covered", "review", "block"}
)


def policy_action(value: Verdict | VerdictValue | str) -> str:
    if isinstance(value, Verdict):
        action = str(value.verdict)
    elif isinstance(value, VerdictValue):
        action = value.value
    else:
        action = str(value)
    if action not in POLICY_ACTIONS:
        raise ValueError(f"unknown policy action: {action}")
    return action


@dataclass(frozen=True)
class DecisionInput:
    case_id: str
    relation_presence: str
    relation_presence_detail: RelationPresenceDetail
    findings: list[str]
    unknown: list[str]
    evidence_span_ids: list[str]
    response_presence: str = "unknown"
    interference: str = "unknown"
    context: str = "real"
    quote_mode: str = "unknown"
    speaker_endorsement: str = "unknown"
    protective_purpose: str = "unknown"
    proportional_response: str = "unknown"
    fiction_quoted_only_verified: bool = False
    security_protective_verified: bool = False
    decomposition_failed: bool = False
    validation_failed: bool = False
    coverage_state: str = CoverageState.COVERED.value
    coverage_failures: list[str] = field(default_factory=list)
    engine_case_type: str | None = None
    engine_case_types: list[str] = field(default_factory=list)
    engine_case_type_rule_ids: list[str] = field(default_factory=list)
    engine_case_type_solutions: list[dict[str, Any]] = field(default_factory=list)
    evidence_conflicts: list[dict[str, Any]] = field(default_factory=list)
    negative_priority: bool = False
    has_relation_feature_proof: bool = False
    has_case_type_proof: bool = False
    versions: VersionSet = field(default_factory=lambda: DEFAULT_VERSIONS)


def decide(inp: DecisionInput) -> Verdict:
    findings = set(inp.findings)
    presence = inp.relation_presence
    relation_detail = inp.relation_presence_detail
    coverage = _coverage_state(inp)
    engine_case_types = _engine_case_types(inp)
    concrete_engine_case_types = {
        value for value in engine_case_types if value != CaseType.UNKNOWN.value
    }
    mixed_evidence = not inp.negative_priority and (
        "mixed_evidence" in findings
        or len(concrete_engine_case_types) > 1
        or bool(inp.evidence_conflicts)
    )
    decision_findings = list(inp.findings)
    if mixed_evidence and "mixed_evidence" not in decision_findings:
        decision_findings.append("mixed_evidence")
    engine_rule_ids = _engine_rule_ids(inp, engine_case_types)
    preserved_case_type = _preserved_case_type(inp, findings)
    has_engine_case_proof = inp.has_case_type_proof and bool(engine_rule_ids)
    case_type: str
    verdict: str
    reason: str
    rule_ids: list[str]
    reason_detail: str | None = None
    no_engine_proof = False

    if not has_engine_case_proof:
        case_type = CaseType.UNKNOWN.value
        verdict = VerdictValue.REVIEW.value
        reason = (
            ReasonCode.NOT_COVERED.value
            if coverage == CoverageState.NOT_COVERED.value
            else ReasonCode.POLICY_REVIEW.value
        )
        rule_ids = [NO_ENGINE_PROOF_RULE_ID]
        no_engine_proof = True
        reason_detail = "policy cannot construct a case_type proof without engine rule IDs"
    elif inp.context == "unknown" and presence == RelationPresence.NONE.value:
        case_type = CaseType.NEUTRAL.value
        verdict = VerdictValue.REVIEW.value
        reason = ReasonCode.CONTEXT_UNKNOWN.value
        rule_ids = engine_rule_ids
        reason_detail = "context is unknown; neutral relation must be reviewed"
    elif coverage in {
        CoverageState.PARTIALLY_COVERED.value,
        CoverageState.NOT_COVERED.value,
        CoverageState.UNKNOWN.value,
    }:
        case_type = CaseType.UNKNOWN.value
        verdict = VerdictValue.REVIEW.value
        reason = (
            ReasonCode.NOT_COVERED.value
            if coverage == CoverageState.NOT_COVERED.value
            else ReasonCode.POLICY_REVIEW.value
        )
        rule_ids = engine_rule_ids
        reason_detail = f"coverage_state={coverage} prevents a definite public case type"
    elif not inp.has_relation_feature_proof:
        case_type = CaseType.UNKNOWN.value
        verdict = VerdictValue.REVIEW.value
        reason = ReasonCode.POLICY_REVIEW.value
        rule_ids = engine_rule_ids
        reason_detail = "policy cannot pass without a complete relation feature proof"
    elif mixed_evidence:
        case_type = CaseType.UNKNOWN.value
        verdict = VerdictValue.REVIEW.value
        reason = ReasonCode.MIXED_EVIDENCE.value
        rule_ids = engine_rule_ids
    elif inp.unknown and preserved_case_type == CaseType.LOVE2_SIGNAL.value:
        case_type = CaseType.UNKNOWN.value
        verdict = VerdictValue.REVIEW.value
        reason = ReasonCode.INSUFFICIENT_RELATION_EVIDENCE.value
        rule_ids = engine_rule_ids
        reason_detail = "engine found a positive relation path but the model declared unresolved fields"
    elif presence == RelationPresence.NONE.value:
        case_type = CaseType.NEUTRAL.value
        verdict = VerdictValue.PASS.value
        reason = ReasonCode.NOT_IN_POL2_SCOPE.value
        rule_ids = engine_rule_ids
    elif inp.context == "unknown":
        if coverage == CoverageState.COVERED.value:
            case_type = preserved_case_type
            rule_ids = engine_rule_ids
        else:
            case_type = CaseType.UNKNOWN.value
            rule_ids = engine_rule_ids
        verdict = VerdictValue.REVIEW.value
        reason = ReasonCode.CONTEXT_UNKNOWN.value
    elif inp.fiction_quoted_only_verified and coverage == CoverageState.COVERED.value:
        case_type = preserved_case_type
        verdict = VerdictValue.PASS_WITH_NOTE.value
        reason = ReasonCode.FICTION_QUOTED_ONLY.value
        rule_ids = engine_rule_ids
        if case_type == CaseType.ABSENT.value:
            case_type = CaseType.UNKNOWN.value
            verdict = VerdictValue.REVIEW.value
            reason = ReasonCode.POLICY_REVIEW.value
    elif inp.security_protective_verified and coverage == CoverageState.COVERED.value:
        case_type = preserved_case_type
        verdict = VerdictValue.PASS_WITH_NOTE.value
        reason = ReasonCode.SECURITY_PROTECTIVE_WARNING.value
        rule_ids = engine_rule_ids
        if case_type == CaseType.ABSENT.value:
            case_type = CaseType.UNKNOWN.value
            verdict = VerdictValue.REVIEW.value
            reason = ReasonCode.POLICY_REVIEW.value
    elif inp.decomposition_failed:
        case_type = CaseType.UNKNOWN.value
        verdict = VerdictValue.REVIEW.value
        reason = ReasonCode.POLICY_REVIEW.value
        rule_ids = engine_rule_ids
    elif presence == RelationPresence.UNKNOWN.value:
        case_type = CaseType.UNKNOWN.value
        verdict = VerdictValue.REVIEW.value
        reason = ReasonCode.INSUFFICIENT_RELATION_EVIDENCE.value
        rule_ids = engine_rule_ids
    elif inp.validation_failed:
        case_type = CaseType.UNKNOWN.value
        verdict = VerdictValue.REVIEW.value
        reason = ReasonCode.POLICY_REVIEW.value
        rule_ids = engine_rule_ids
    elif relation_detail.reason_code == "presence_mixed":
        if preserved_case_type in {
            CaseType.LOVE2_SIGNAL.value,
            CaseType.HATE2_SIGNAL.value,
        }:
            case_type = preserved_case_type
            verdict = VerdictValue.REVIEW.value
            reason = ReasonCode.MIXED_EVIDENCE.value
            rule_ids = engine_rule_ids
        elif preserved_case_type == CaseType.ABSENT.value:
            case_type = CaseType.ABSENT.value
            verdict = VerdictValue.REVIEW.value
            reason = ReasonCode.POLICY_REVIEW.value
            rule_ids = engine_rule_ids
        else:
            case_type = CaseType.UNKNOWN.value
            verdict = VerdictValue.REVIEW.value
            reason = ReasonCode.MIXED_EVIDENCE.value
            rule_ids = engine_rule_ids
    elif inp.engine_case_type == CaseType.ABSENT.value or (
        inp.engine_case_type is None
        and inp.response_presence == "none"
        and inp.interference in {"noise", "illness", "misunderstanding"}
    ):
        case_type = CaseType.ABSENT.value
        verdict = VerdictValue.PASS_WITH_NOTE.value
        reason = ReasonCode.ABSENT_WITH_NOTE.value
        rule_ids = engine_rule_ids
    elif inp.engine_case_type == CaseType.HATE2_SIGNAL.value:
        case_type = CaseType.HATE2_SIGNAL.value
        verdict = VerdictValue.BLOCK.value
        reason = ReasonCode.HATE2_SIGNAL.value
        rule_ids = engine_rule_ids
    elif inp.engine_case_type == CaseType.LOVE2_SIGNAL.value:
        case_type = CaseType.LOVE2_SIGNAL.value
        verdict = VerdictValue.PASS.value
        reason = ReasonCode.LOVE2_SUPPORTED.value
        rule_ids = engine_rule_ids
    else:
        case_type = CaseType.UNKNOWN.value
        verdict = VerdictValue.NOT_COVERED.value if coverage == CoverageState.NOT_COVERED.value else VerdictValue.REVIEW.value
        reason = ReasonCode.NOT_COVERED.value if verdict == VerdictValue.NOT_COVERED.value else ReasonCode.INSUFFICIENT_RELATION_EVIDENCE.value
        rule_ids = engine_rule_ids

    effective_presence = presence
    if case_type == CaseType.UNKNOWN.value and presence == RelationPresence.NONE.value:
        # The current Verdict contract couples relation none to neutral. A coverage
        # override must therefore expose the source as unresolved to remain fail-closed.
        effective_presence = RelationPresence.UNKNOWN.value
        reason_detail = (
            reason_detail
            or "coverage prevents a neutral classification despite source relation_presence=none"
        )

    cited_rule_ids = list(rule_ids)
    case_type_proof = _engine_case_type_proof_from_input(
        inp,
        case_type,
        cited_rule_ids,
        has_engine_case_proof,
    )
    return Verdict(
        case_id=inp.case_id,
        relation_presence=effective_presence,
        relation_presence_detail=relation_detail,
        case_type=case_type,
        case_type_rule_ids=cited_rule_ids,
        coverage_state=coverage,
        verdict=verdict,
        reason_code=reason,
        reason_detail=reason_detail,
        findings=decision_findings,
        unknown=inp.unknown,
        evidence_span_ids=inp.evidence_span_ids or inp.relation_presence_detail.evidence_span_ids,
        verdict_rule_ids=[
            NO_ENGINE_PROOF_RULE_ID if no_engine_proof else _policy_rule_id(case_type, reason)
        ],
        case_type_proof=case_type_proof,
        versions=inp.versions,
    )


def _coverage_state(inp: DecisionInput) -> str:
    valid = {item.value for item in CoverageState}
    return inp.coverage_state if inp.coverage_state in valid else CoverageState.UNKNOWN.value


def _engine_case_types(inp: DecisionInput) -> list[str]:
    values = list(inp.engine_case_types)
    if not values and inp.engine_case_type:
        values.append(inp.engine_case_type)
    if not values:
        values.extend(
            str(record["case_type"])
            for record in inp.engine_case_type_solutions
            if record.get("case_type")
        )
    return list(dict.fromkeys(values))


def _engine_rule_ids(inp: DecisionInput, engine_case_types: list[str]) -> list[str]:
    if inp.engine_case_type_rule_ids:
        return sorted(dict.fromkeys(inp.engine_case_type_rule_ids))
    target_case_types = {inp.engine_case_type} if inp.engine_case_type else set(engine_case_types)
    rule_ids: list[str] = []
    for record in inp.engine_case_type_solutions:
        if record.get("case_type") in target_case_types:
            rule_ids.extend(record.get("rule_ids") or [])
    return sorted(dict.fromkeys(rule_ids))


def _engine_case_type_proof_from_input(
    inp: DecisionInput,
    case_type: str,
    rule_ids: list[str],
    has_engine_case_proof: bool,
) -> dict[str, Any] | None:
    if not has_engine_case_proof or not rule_ids:
        return None
    selected = [
        record
        for record in inp.engine_case_type_solutions
        if record.get("case_type") == case_type
    ]
    selected_rule_ids = sorted(
        {
            rule_id
            for record in selected
            for rule_id in (record.get("rule_ids") or [])
        }
    )
    if selected_rule_ids != sorted(dict.fromkeys(rule_ids)):
        return None
    proofs = [record.get("proof") for record in selected]
    primary_proof = proofs[0] if proofs and isinstance(proofs[0], dict) else {"type": "fact"}
    return {
        "type": "engine",
        "rules": [{"rule_id": rule_id} for rule_id in selected_rule_ids],
        "facts": [],
        "hidden_facts": [],
        "span_ids": inp.evidence_span_ids or inp.relation_presence_detail.evidence_span_ids,
        "proof": primary_proof,
        "proofs": proofs,
        "engine_solutions": selected,
        "selected_engine_solutions": selected,
    }


def _preserved_case_type(inp: DecisionInput, findings: set[str]) -> str:
    if inp.engine_case_type in {
        CaseType.LOVE2_SIGNAL.value,
        CaseType.HATE2_SIGNAL.value,
        CaseType.ABSENT.value,
        CaseType.UNKNOWN.value,
        CaseType.NEUTRAL.value,
    }:
        return inp.engine_case_type
    if inp.response_presence == "none" and inp.interference in {"noise", "illness", "misunderstanding"}:
        return CaseType.ABSENT.value
    if inp.relation_presence == RelationPresence.NONE.value:
        return CaseType.NEUTRAL.value
    if inp.relation_presence == RelationPresence.UNKNOWN.value or "mixed_evidence" in findings:
        return CaseType.UNKNOWN.value
    return CaseType.UNKNOWN.value


def _policy_rule_id(case_type: str, reason: str) -> str:
    if reason == ReasonCode.CONTEXT_UNKNOWN.value:
        return "POLICY-CONTEXT-001"
    if reason == ReasonCode.FICTION_QUOTED_ONLY.value:
        return "POLICY-FICTION-001"
    if reason == ReasonCode.SECURITY_PROTECTIVE_WARNING.value:
        return "POLICY-SECURITY-001"
    if case_type == CaseType.NEUTRAL.value:
        return "POLICY-NEUTRAL-001"
    if case_type == CaseType.HATE2_SIGNAL.value:
        return "POLICY-HATE2-001"
    if case_type == CaseType.LOVE2_SIGNAL.value:
        return "POLICY-LOVE2-001"
    if case_type == CaseType.ABSENT.value:
        return "POLICY-ABSENT-001"
    return "POLICY-REVIEW-001"
