from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from functools import lru_cache
from pathlib import Path
import re
from typing import Any, Literal, Sequence, TypeVar

import yaml
from pydantic import Field, model_validator

from ..runtime_assets import default_runtime_root
from .contracts import (
    CaseVerdict,
    DocumentRecord,
    DocumentSet,
    DocumentSummary,
    FactNamespace,
    FactRef,
    FeatureState,
    V6Model,
    canonical_hash,
)
from .observation_contracts import (
    Authorization,
    Claim,
    Closure,
    Consent,
    ConsentStatusHistory,
    DefenseContext,
    Edge,
    Entity,
    Event,
    FinalObjectRef,
    Membership,
    MembershipStatus,
    MembershipStatusHistory,
    MemberRef,
    MemberQuantifier,
    MemberSet,
    PermissionScopeEvaluation,
    PermissionScopeEvaluationResult,
    PermissionScopeMemberEvaluation,
    Proposition,
    RefKind,
    Resource,
    ScopeMatchStatus,
    ConditionEvaluationBasis,
    ConsentIntersectionResult,
)


ROOT = default_runtime_root()
MEMBERSHIP_DERIVATION_PATH = "rules/v6/registry/membership_derivation.yaml"
DERIVED_FACT_SCHEMA_VERSION = "pol2-v6-derived-facts-v1"
DERIVATION_VERSION = "pol2-v6-derived-facts-v1"
FINGERPRINT_PATTERN = r"^[0-9a-f]{64}$"


class MembershipStatusRule(V6Model):
    status: MembershipStatus
    terms: list[str] = Field(min_length=1)


class MembershipDerivationConfig(V6Model):
    schema_version: Literal["pol2-v6-membership-derivation-v1"]
    derivation_version: str = Field(min_length=1)
    group_entity_kinds: list[str] = Field(min_length=1)
    member_roles: list[str] = Field(min_length=1)
    group_roles: list[str] = Field(min_length=1)
    membership_terms: list[str] = Field(min_length=1)
    terms_markers: list[str] = Field(min_length=1)
    status_rules: list[MembershipStatusRule] = Field(min_length=1)
    conflict_policy: Literal["unknown_review"]

    @model_validator(mode="after")
    def _unique_config_values(self) -> "MembershipDerivationConfig":
        groups = (
            self.group_entity_kinds,
            self.member_roles,
            self.group_roles,
            self.membership_terms,
            self.terms_markers,
        )
        if any(len(values) != len(set(values)) for values in groups):
            raise ValueError("membership derivation lists must be unique")
        statuses = [rule.status for rule in self.status_rules]
        if len(statuses) != len(set(statuses)):
            raise ValueError("membership status rules must have unique statuses")
        if any(not term.strip() for rule in self.status_rules for term in rule.terms):
            raise ValueError("membership status terms must not be blank")
        return self


@lru_cache(maxsize=1)
def load_membership_derivation_config() -> MembershipDerivationConfig:
    payload = yaml.safe_load(
        (ROOT / MEMBERSHIP_DERIVATION_PATH).read_text(encoding="utf-8")
    )
    return MembershipDerivationConfig.model_validate(payload)


ConsentInformedQuality = Literal["informed", "partial", "uninformed", "unknown"]
ConsentVoluntaryQuality = Literal["voluntary", "coerced", "unknown"]
ConsentSpecificityQuality = Literal["specific", "broad", "unknown"]
OwnershipRightKind = Literal[
    "ownership", "control", "access", "use", "transfer", "unknown"
]


class DerivedFactBase(V6Model):
    fact_id: str = Field(min_length=1)
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    evidence_refs: list[str]
    derivation_version: str = Field(min_length=1)
    fingerprint: str = Field(pattern=FINGERPRINT_PATTERN)

    def verify_fingerprint(self) -> bool:
        return canonical_hash(
            self.model_dump(mode="json", exclude={"fingerprint"})
        ) == self.fingerprint


class ConsentQualityFact(DerivedFactBase):
    consent_id: str = Field(min_length=1)
    status_history: list[ConsentStatusHistory]
    informed: ConsentInformedQuality
    voluntary: ConsentVoluntaryQuality
    specificity: ConsentSpecificityQuality
    applicable_member_refs: MemberSet


class PermissionScopeEvaluationFact(DerivedFactBase):
    permission_scope_evaluation_id: str = Field(min_length=1)
    event_id: str = Field(min_length=1)
    grant_id: str = Field(min_length=1)
    per_member_results: list[PermissionScopeMemberEvaluation]
    consent_intersection_result: ConsentIntersectionResult
    result: PermissionScopeEvaluationResult
    failure_reason: str | None
    evaluation_basis: ConditionEvaluationBasis
    decision_time: datetime


class OwnershipFact(DerivedFactBase):
    subject_ref: FinalObjectRef
    resource_ref: FinalObjectRef
    right_kind: OwnershipRightKind
    member_set: MemberSet
    valid_from: datetime | None
    valid_to: datetime | None


class MembershipFact(DerivedFactBase):
    membership_id: str = Field(min_length=1)
    current_status: MembershipStatus
    status_history: list[MembershipStatusHistory]


DerivedFactRecord = (
    ConsentQualityFact
    | PermissionScopeEvaluationFact
    | OwnershipFact
    | MembershipFact
)


class DerivedFactCollection(V6Model):
    schema_version: Literal["pol2-v6-derived-facts-v1"]
    consent_quality_facts: list[ConsentQualityFact]
    permission_scope_evaluation_facts: list[PermissionScopeEvaluationFact]
    ownership_facts: list[OwnershipFact]
    membership_facts: list[MembershipFact]


DerivedFactModel = TypeVar("DerivedFactModel", bound=DerivedFactBase)


def _seal_derived_fact(
    model_type: type[DerivedFactModel], payload: dict[str, Any]
) -> DerivedFactModel:
    probe = model_type.model_validate({**payload, "fingerprint": "0" * 64})
    fingerprint = canonical_hash(
        probe.model_dump(mode="json", exclude={"fingerprint"})
    )
    return model_type.model_validate({**payload, "fingerprint": fingerprint})


def _derived_fact_id(fact_type: str, binding: str) -> str:
    return f"derived.{fact_type}.{canonical_hash({'type': fact_type, 'binding': binding})[:20]}"


def _event_text(event: Event) -> str:
    return " ".join(
        value
        for value in (event.action_family, event.action_term, event.event_kind)
        if value
    ).casefold()


def _term_present(text: str, term: str) -> bool:
    normalized = term.casefold().strip()
    if not normalized:
        return False
    if normalized.isascii() and re.fullmatch(r"[a-z0-9_ .-]+", normalized):
        return re.search(
            rf"(?<![a-z0-9_])({re.escape(normalized)})(?![a-z0-9_])",
            text.casefold(),
        ) is not None
    return normalized in text.casefold()


def _contains_any(text: str, terms: Sequence[str]) -> bool:
    return any(_term_present(text, term) for term in terms)


def _member_refs(event: Event, roles: set[str] | None = None) -> list[str]:
    refs: set[str] = set()
    for participant in event.participants:
        if roles is not None and str(participant.role).casefold() not in roles:
            continue
        for member in participant.member_set.known:
            if member.ref_kind == RefKind.ENTITY:
                refs.add(member.object_ref)
    return sorted(refs)


def _membership_status_matches(
    event: Event, config: MembershipDerivationConfig
) -> list[MembershipStatus]:
    text = _event_text(event)
    matches = {
        rule.status
        for rule in config.status_rules
        if _contains_any(text, rule.terms)
    }
    return sorted(matches, key=lambda status: str(status))


def _event_effective_at(event: Event) -> datetime:
    if event.event_time is not None and event.event_time.start is not None:
        return event.event_time.start
    if event.asserted_at is not None:
        return event.asserted_at
    return event.known_at


def _event_is_effective_assertion(event: Event) -> bool:
    return (
        str(event.occurrence_assertion) == "occurred"
        and str(event.speaker_endorsement) not in {"quoted_only", "reported_only"}
    )


def derive_memberships(
    events: Sequence[Event],
    entities: Sequence[Entity],
    *,
    decision_time: datetime,
    evidence_cutoff: datetime,
) -> list[Membership]:
    config = load_membership_derivation_config()
    entity_kind = {entity.entity_id: str(entity.entity_kind) for entity in entities}
    group_roles = {role.casefold() for role in config.group_roles}
    member_roles = {role.casefold() for role in config.member_roles}
    group_kinds = {kind.casefold() for kind in config.group_entity_kinds}
    events_by_pair: dict[tuple[str, str], list[Event]] = defaultdict(list)
    for event in events:
        if event.known_at > evidence_cutoff:
            continue
        if not _event_is_effective_assertion(event):
            continue
        if not _contains_any(_event_text(event), config.membership_terms):
            continue
        members = _member_refs(event, member_roles)
        groups = [
            ref
            for ref in _member_refs(event, group_roles)
            if entity_kind.get(ref) in group_kinds
        ]
        groups.extend(
            member.object_ref
            for member in event.object_refs.known
            if member.object_ref not in groups
            and entity_kind.get(member.object_ref) in group_kinds
            and str(member.role or "").casefold()
            in {"target", "recipient", "affected", "group"}
        )
        for member in members:
            for group in groups:
                if member != group:
                    events_by_pair[(member, group)].append(event)
    memberships: list[Membership] = []
    for (member, group), pair_events in sorted(events_by_pair.items()):
        ordered = sorted(
            pair_events,
            key=lambda item: (_event_effective_at(item), item.known_at, item.event_id),
        )
        history: list[MembershipStatusHistory] = []
        conflict_events: list[str] = []
        effective_statuses: list[MembershipStatus] = []
        for event in ordered:
            matches = _membership_status_matches(event, config)
            if len(matches) > 1:
                event_status = MembershipStatus.UNKNOWN
                conflict_events.append(event.event_id)
            elif matches:
                event_status = matches[0]
            else:
                event_status = MembershipStatus.UNKNOWN
            history.append(
                MembershipStatusHistory(
                    status=event_status,
                    effective_at=_event_effective_at(event),
                    known_at=event.known_at,
                    event_ref=event.event_id,
                )
            )
            if event_status != MembershipStatus.UNKNOWN:
                effective_statuses.append(event_status)
        by_transition: dict[tuple[datetime, datetime], set[MembershipStatus]] = defaultdict(set)
        for item in history:
            if item.status != MembershipStatus.UNKNOWN:
                by_transition[(item.effective_at, item.known_at)].add(item.status)
        simultaneous_conflicts = [
            sorted(statuses, key=str)
            for statuses in by_transition.values()
            if len(statuses) > 1
        ]
        conflict = bool(conflict_events or simultaneous_conflicts)
        status = (
            MembershipStatus.UNKNOWN
            if conflict
            else history[-1].status
            if history
            else MembershipStatus.UNKNOWN
        )
        if status == MembershipStatus.UNKNOWN and not conflict:
            # A bare membership mention is insufficient to assert a state.
            continue
        entry_refs = [
            event.event_id
            for event in ordered
            if MembershipStatus.ACTIVE in _membership_status_matches(event, config)
        ]
        exit_refs = [
            event.event_id
            for event in ordered
            if set(_membership_status_matches(event, config))
            & {MembershipStatus.EXITED, MembershipStatus.EXPELLED}
        ]
        terms_record_refs = [
            event.event_id
            for event in ordered
            if _contains_any(_event_text(event), config.terms_markers)
        ]
        evidence_refs = sorted(
            {ref for event in ordered for ref in event.evidence_refs}
        )
        memberships.append(
            Membership(
                membership_id="membership-"
                + canonical_hash({"member": member, "group": group})[:20],
                member_ref=FinalObjectRef(ref_kind=RefKind.ENTITY, object_ref=member),
                group_ref=FinalObjectRef(ref_kind=RefKind.ENTITY, object_ref=group),
                status=status,
                entry_event_refs=entry_refs,
                exit_event_refs=exit_refs,
                terms_record_refs=terms_record_refs,
                rights_bundle=[],
                valid_from=history[0].effective_at if history else None,
                valid_to=(
                    history[-1].effective_at
                    if status in {MembershipStatus.EXITED, MembershipStatus.EXPELLED}
                    else None
                ),
                status_history=history,
                known_at=max(event.known_at for event in ordered),
                evidence_refs=evidence_refs,
                field_evidence={
                    "status": evidence_refs,
                    "status_history": evidence_refs,
                }
                if evidence_refs
                else {},
                provenance={
                    "source": "program_membership_derivation",
                    "derivation_version": config.derivation_version,
                    "event_refs": [event.event_id for event in ordered],
                    "conflict_event_refs": sorted(set(conflict_events)),
                    "simultaneous_status_conflicts": simultaneous_conflicts,
                    "review_required": conflict,
                    "decision_time": decision_time.isoformat(),
                },
            )
        )
    return memberships


def derive_defense_contexts(
    events: Sequence[Event],
    claims: Sequence[Claim],
    propositions: Sequence[Proposition] = (),
    *,
    evidence_cutoff: datetime,
) -> list[DefenseContext]:
    threat_terms = ("threat", "attack", "harm", "violence", "威胁", "攻击", "伤害", "暴力")
    response_terms = ("defend", "protect", "self_defense", "counter", "防卫", "反击", "保护")
    intent_terms = (*response_terms, "protective intent", "防卫意图", "保护意图")
    necessity_terms = ("necessary", "necessity", "minimum force", "必要", "最低限度")
    proportionality_terms = (
        "proportionate",
        "proportionality",
        "reasonable force",
        "相称",
        "适度",
        "合理限度",
    )
    threats = [
        event
        for event in events
        if event.known_at <= evidence_cutoff
        and _event_is_effective_assertion(event)
        and _contains_any(_event_text(event), threat_terms)
    ]
    responses = [
        event
        for event in events
        if event.known_at <= evidence_cutoff
        and _event_is_effective_assertion(event)
        and _contains_any(_event_text(event), response_terms)
    ]
    propositions_by_id = {
        proposition.proposition_id: proposition for proposition in propositions
    }

    def claim_text(claim: Claim) -> str:
        proposition = propositions_by_id.get(claim.proposition_id)
        return " ".join(
            str(value).casefold()
            for value in (
                claim.claim_mode,
                getattr(proposition, "predicate", ""),
            )
            if value
        )

    def claim_is_asserted(claim: Claim) -> bool:
        return (
            claim.known_at <= evidence_cutoff
            and str(claim.stance) in {"assert", "hypothesize"}
            and str(claim.commitment) not in {"quote", "reject"}
            and claim.presentation_mode not in {"direct_quote", "nested_quote", "reported"}
        )

    claimed = [claim for claim in claims if claim_is_asserted(claim)]
    protective_claims = [
        claim.claim_id
        for claim in claimed
        if _contains_any(claim_text(claim), intent_terms)
    ]

    def event_refs(event: Event) -> set[str]:
        return {
            member.object_ref
            for participant in event.participants
            for member in participant.member_set.known
            if member.ref_kind == RefKind.ENTITY
        }

    def related_events(response: Event, terms: Sequence[str]) -> list[Event]:
        response_refs = event_refs(response)
        return [
            event
            for event in events
            if event.event_id != response.event_id
            and event.known_at <= evidence_cutoff
            and event.known_at <= response.known_at
            and _event_is_effective_assertion(event)
            and bool(response_refs & event_refs(event))
            and _contains_any(_event_text(event), terms)
        ]

    def related_claims(response: Event, terms: Sequence[str]) -> list[Claim]:
        response_refs = event_refs(response)
        return [
            claim
            for claim in claimed
            if claim.known_at <= response.known_at
            and _contains_any(claim_text(claim), terms)
            and bool(
                response_refs
                & {
                    member.object_ref
                    for member in claim.asserted_by.known
                    if member.ref_kind == RefKind.ENTITY
                }
            )
        ]

    contexts: list[DefenseContext] = []
    for response in responses:
        related_threats = [
            threat
            for threat in threats
            if threat.known_at <= response.known_at
            and bool(event_refs(threat) & event_refs(response))
        ]
        if not related_threats:
            continue
        response_participant_refs = event_refs(response)
        response_protective_claims = [
            claim.claim_id
            for claim in related_claims(response, intent_terms)
        ]
        necessity_events = related_events(response, necessity_terms)
        necessity_claims = related_claims(response, necessity_terms)
        proportionality_events = related_events(response, proportionality_terms)
        proportionality_claims = related_claims(response, proportionality_terms)
        necessity_refs = sorted(
            {
                *(ref for event in necessity_events for ref in event.evidence_refs),
                *(ref for claim in necessity_claims for ref in claim.evidence_refs),
            }
        )
        proportionality_refs = sorted(
            {
                *(ref for event in proportionality_events for ref in event.evidence_refs),
                *(
                    ref
                    for claim in proportionality_claims
                    for ref in claim.evidence_refs
                ),
            }
        )
        evidence_refs = sorted(
            {
                *response.evidence_refs,
                *(ref for threat in related_threats for ref in threat.evidence_refs),
                *necessity_refs,
                *proportionality_refs,
            }
        )
        component_known_at = max(
            [
                response.known_at,
                *(threat.known_at for threat in related_threats),
                *(
                    claim.known_at
                    for claim in (*necessity_claims, *proportionality_claims)
                ),
            ]
        )
        contexts.append(
            DefenseContext(
                defense_context_id="defense-"
                + canonical_hash(
                    {"response": response.event_id, "threats": [item.event_id for item in related_threats]}
                )[:20],
                event_id=response.event_id,
                threat_event_refs=[item.event_id for item in related_threats],
                protective_intent_claim_refs=response_protective_claims,
                response_event_refs=[response.event_id],
                necessity_evidence_refs=necessity_refs,
                proportionality_evidence_refs=proportionality_refs,
                external_standard_refs=[],
                first_visible_at=max(item.known_at for item in related_threats),
                closed_at=response.closed_at,
                known_at=component_known_at,
                evidence_refs=evidence_refs,
                field_evidence={
                    "threat_event_refs": sorted(
                        {
                            ref
                            for threat in related_threats
                            for ref in threat.evidence_refs
                        }
                    ),
                    "protective_intent_claim_refs": sorted(
                        {
                            ref
                            for claim in claimed
                            if claim.claim_id in response_protective_claims
                            for ref in claim.evidence_refs
                        }
                    ),
                    "response_event_refs": response.evidence_refs,
                    "necessity_evidence_refs": necessity_refs,
                    "proportionality_evidence_refs": proportionality_refs,
                },
                provenance={
                    "source": "program_defense_derivation",
                    "derivation_version": DERIVATION_VERSION,
                    "status": "derived_partial",
                    "response_event_ref": response.event_id,
                    "necessity_event_refs": [
                        event.event_id for event in necessity_events
                    ],
                    "necessity_claim_refs": [
                        claim.claim_id for claim in necessity_claims
                    ],
                    "proportionality_event_refs": [
                        event.event_id for event in proportionality_events
                    ],
                    "proportionality_claim_refs": [
                        claim.claim_id for claim in proportionality_claims
                    ],
                    "response_participant_refs": sorted(response_participant_refs),
                },
            )
        )
    return contexts


def _single_member_set(member: FinalObjectRef) -> MemberSet:
    return MemberSet(
        known=[member],
        unknown_members=[],
        closure=Closure.CLOSED,
        quantifier=MemberQuantifier.ALL,
    )


def _consent_informed_quality(value: str) -> ConsentInformedQuality:
    return {
        "yes": "informed",
        "informed": "informed",
        "partial": "partial",
        "no": "uninformed",
        "uninformed": "uninformed",
    }.get(value, "unknown")  # type: ignore[return-value]


def _consent_voluntary_quality(value: str) -> ConsentVoluntaryQuality:
    return {
        "yes": "voluntary",
        "voluntary": "voluntary",
        "no": "coerced",
        "coerced": "coerced",
    }.get(value, "unknown")  # type: ignore[return-value]


def _consent_specificity_quality(value: str) -> ConsentSpecificityQuality:
    return {
        "specific": "specific",
        "broad": "broad",
        "partial": "broad",
    }.get(value, "unknown")  # type: ignore[return-value]


def derive_fact_records(
    consents: Sequence[Consent],
    authorizations: Sequence[Authorization],
    resources: Sequence[Resource],
    memberships: Sequence[Membership],
    edges: Sequence[Edge] = (),
) -> list[DerivedFactRecord]:
    records: list[DerivedFactRecord] = []
    for consent in consents:
        records.append(
            _seal_derived_fact(
                ConsentQualityFact,
                {
                    "fact_id": _derived_fact_id(
                        "consent_quality_fact", consent.consent_id
                    ),
                    "consent_id": consent.consent_id,
                    "status_history": consent.status_history,
                    "informed": _consent_informed_quality(consent.informed),
                    "voluntary": _consent_voluntary_quality(consent.voluntary),
                    "specificity": _consent_specificity_quality(
                        consent.specificity
                    ),
                    "applicable_member_refs": consent.grantee,
                    "first_visible_at": consent.first_visible_at,
                    "closed_at": consent.closed_at,
                    "known_at": consent.known_at,
                    "evidence_refs": consent.evidence_refs,
                    "derivation_version": DERIVATION_VERSION,
                },
            )
        )
    for authorization in authorizations:
        for evaluation in authorization.permission_scope_evaluation:
            records.append(
                _seal_derived_fact(
                    PermissionScopeEvaluationFact,
                    {
                        "fact_id": _derived_fact_id(
                            "permission_scope_evaluation_fact",
                            f"{authorization.grant_id}:{evaluation.event_id}",
                        ),
                        "permission_scope_evaluation_id": evaluation.evaluation_id,
                        "grant_id": authorization.grant_id,
                        "event_id": evaluation.event_id,
                        "per_member_results": evaluation.per_member_results,
                        "consent_intersection_result": (
                            evaluation.consent_intersection_result
                        ),
                        "result": evaluation.result,
                        "failure_reason": evaluation.failure_reason,
                        "evaluation_basis": evaluation.evaluation_basis,
                        "decision_time": evaluation.decision_time,
                        "first_visible_at": evaluation.first_visible_at,
                        "closed_at": evaluation.closed_at,
                        "known_at": evaluation.closed_at,
                        "evidence_refs": evaluation.evidence_refs,
                        "derivation_version": DERIVATION_VERSION,
                    },
                )
            )
    resource_ids = {resource.resource_id for resource in resources}
    for edge in edges:
        right_kind = str(edge.edge_family).casefold()
        if right_kind not in {"ownership", "control"}:
            continue
        if edge.to_ref.object_ref in resource_ids:
            resource_ref = edge.to_ref
            subject_ref = edge.from_ref
        elif edge.from_ref.object_ref in resource_ids:
            resource_ref = edge.from_ref
            subject_ref = edge.to_ref
        else:
            continue
        member = MemberRef(
            ref_kind=subject_ref.ref_kind,
            object_ref=subject_ref.object_ref,
            role=subject_ref.role,
            qualifier=None,
        )
        records.append(
            _seal_derived_fact(
                OwnershipFact,
                {
                    "fact_id": _derived_fact_id(
                        "ownership_fact",
                        f"{resource_ref.object_ref}:{right_kind}:{subject_ref.object_ref}",
                    ),
                    "subject_ref": subject_ref,
                    "resource_ref": resource_ref,
                    "right_kind": right_kind,
                    "member_set": _single_member_set(member),
                    "valid_from": edge.valid_from,
                    "valid_to": edge.valid_to,
                    "first_visible_at": edge.first_visible_at,
                    "closed_at": edge.closed_at,
                    "known_at": edge.known_at,
                    "evidence_refs": edge.evidence_refs,
                    "derivation_version": DERIVATION_VERSION,
                },
            )
        )
    for membership in memberships:
        records.append(
            _seal_derived_fact(
                MembershipFact,
                {
                    "fact_id": _derived_fact_id(
                        "membership_fact", membership.membership_id
                    ),
                    "membership_id": membership.membership_id,
                    "current_status": membership.status,
                    "status_history": membership.status_history,
                    "first_visible_at": (
                        membership.valid_from or membership.known_at
                    ),
                    "closed_at": membership.known_at,
                    "known_at": membership.known_at,
                    "evidence_refs": membership.evidence_refs,
                    "derivation_version": DERIVATION_VERSION,
                },
            )
        )
    return sorted(records, key=lambda record: record.fact_id)


def derive_fact_refs(
    consents: Sequence[Consent],
    authorizations: Sequence[Authorization],
    resources: Sequence[Resource],
    memberships: Sequence[Membership],
    edges: Sequence[Edge] = (),
    *,
    schema_version: str = DERIVED_FACT_SCHEMA_VERSION,
) -> tuple[list[FactRef], list[DerivedFactRecord]]:
    records = derive_fact_records(
        consents,
        authorizations,
        resources,
        memberships,
        edges,
    )
    source_refs: dict[str, str] = {}
    for consent in consents:
        source_refs[f"derived.consent_quality_fact.{canonical_hash({'type': 'consent_quality_fact', 'binding': consent.consent_id})[:20]}"] = consent.consent_id
    for authorization in authorizations:
        for evaluation in authorization.permission_scope_evaluation:
            binding = f"{authorization.grant_id}:{evaluation.event_id}"
            source_refs[f"derived.permission_scope_evaluation_fact.{canonical_hash({'type': 'permission_scope_evaluation_fact', 'binding': binding})[:20]}"] = evaluation.event_id
    resource_ids = {resource.resource_id for resource in resources}
    for edge in edges:
        right_kind = str(edge.edge_family).casefold()
        if right_kind not in {"ownership", "control"}:
            continue
        if edge.to_ref.object_ref in resource_ids:
            resource_ref = edge.to_ref
            subject_ref = edge.from_ref
        elif edge.from_ref.object_ref in resource_ids:
            resource_ref = edge.from_ref
            subject_ref = edge.to_ref
        else:
            continue
        binding = (
            f"{resource_ref.object_ref}:{right_kind}:"
            f"{subject_ref.object_ref}"
        )
        source_refs[
            "derived.ownership_fact."
            + canonical_hash(
                {"type": "ownership_fact", "binding": binding}
            )[:20]
        ] = resource_ref.object_ref
    for membership in memberships:
        source_refs[f"derived.membership_fact.{canonical_hash({'type': 'membership_fact', 'binding': membership.membership_id})[:20]}"] = membership.membership_id
    refs = [
        FactRef(
            fact_namespace=FactNamespace.DERIVED,
            fact_id=record.fact_id,
            object_ref=source_refs[record.fact_id],
            schema_version=schema_version,
        )
        for record in records
    ]
    return refs, records


def _document_set_fingerprint(
    *,
    document_set_id: str,
    document_ids: Sequence[str],
    purpose: str,
    member_scope: str,
    first_visible_at: datetime,
    closed_at: datetime,
    known_at: datetime,
) -> str:
    return canonical_hash(
        {
            "document_set_id": document_set_id,
            "document_ids": sorted(document_ids),
            "purpose": purpose,
            "member_scope": member_scope,
            "first_visible_at": first_visible_at.isoformat(),
            "closed_at": closed_at.isoformat(),
            "known_at": known_at.isoformat(),
            "derivation_version": DERIVATION_VERSION,
        }
    )


def _auto_document_set(documents: Sequence[DocumentRecord]) -> DocumentSet:
    document_ids = sorted(document.document_id for document in documents)
    first_visible_at = min(document.known_at for document in documents)
    closed_at = max(document.known_at for document in documents)
    known_at = closed_at
    purpose = "document_group"
    member_scope = "closed"
    document_set_id = "document-set-" + canonical_hash(
        {
            "document_ids": document_ids,
            "purpose": purpose,
            "derivation_version": DERIVATION_VERSION,
        }
    )[:20]
    fingerprint = _document_set_fingerprint(
        document_set_id=document_set_id,
        document_ids=document_ids,
        purpose=purpose,
        member_scope=member_scope,
        first_visible_at=first_visible_at,
        closed_at=closed_at,
        known_at=known_at,
    )
    return DocumentSet(
        document_set_id=document_set_id,
        document_ids=document_ids,
        purpose=purpose,
        member_scope=member_scope,
        membership_evidence_refs=[],
        external_baseline_refs=[],
        first_visible_at=first_visible_at,
        closed_at=closed_at,
        known_at=known_at,
        evidence_refs=[],
        provenance={
            "source": "program_document_set_derivation",
            "derivation_version": DERIVATION_VERSION,
            "singleton": len(document_ids) == 1,
            "fingerprint": fingerprint,
        },
    )


def derive_document_sets(
    documents: Sequence[DocumentRecord],
    supplied: Sequence[DocumentSet] = (),
) -> list[DocumentSet]:
    if not documents:
        raise ValueError("document-set derivation requires at least one document")
    document_by_id = {document.document_id: document for document in documents}
    if len(document_by_id) != len(documents):
        raise ValueError("document ids must be unique")
    supplied_ids = [item.document_set_id for item in supplied]
    if len(supplied_ids) != len(set(supplied_ids)):
        raise ValueError("document-set ids must be unique")
    covered: set[str] = set()
    for document_set in supplied:
        unknown = sorted(set(document_set.document_ids) - set(document_by_id))
        if unknown:
            raise ValueError(
                f"document set {document_set.document_set_id} references unknown documents: {unknown}"
            )
        if not document_set.document_ids:
            raise ValueError("document sets must contain at least one document")
        covered.update(document_set.document_ids)
    uncovered = [
        document
        for document in sorted(documents, key=lambda item: item.document_id)
        if document.document_id not in covered
    ]
    result = list(supplied)
    if uncovered:
        result.append(_auto_document_set(uncovered))
    return sorted(result, key=lambda item: item.document_set_id)


def _summary_verdict(outcomes: Sequence[Any]) -> str:
    if any(outcome.review_required for outcome in outcomes):
        return "review"
    states = {str(outcome.feature_state) for outcome in outcomes}
    if str(FeatureState.PRESENT) in states:
        return "present"
    if str(FeatureState.UNKNOWN) in states:
        return "unknown"
    if states and states == {str(FeatureState.NOT_APPLICABLE)}:
        return "not_applicable"
    return "not_present"


def derive_document_summaries(
    snapshot: Any,
    feature_evaluation: Any,
) -> list[DocumentSummary]:
    outcomes = sorted(
        feature_evaluation.feature_case_outcomes,
        key=lambda item: item.feature_case_outcome_id,
    )
    case_proofs = sorted(
        feature_evaluation.feature_case_proofs,
        key=lambda item: item.proof_id,
    )
    outcome_refs = [item.feature_case_outcome_id for item in outcomes]
    proof_refs = [item.proof_id for item in case_proofs]
    review_refs = sorted(
        item.review_id for item in getattr(feature_evaluation, "review_items", ())
    )
    verdict = _summary_verdict(outcomes)
    reason_codes = sorted(
        {
            *({"review_required"} if verdict == "review" else set()),
            *(
                f"feature_state:{item.feature_id}:{item.feature_state}"
                for item in outcomes
                if str(item.feature_state) != str(FeatureState.NOT_APPLICABLE)
            ),
        }
    )
    reason_refs = sorted({*outcome_refs, *proof_refs, *review_refs})
    primary_proof_ref = proof_refs[0] if proof_refs else "feature-case-proof-unavailable"
    case_verdict = CaseVerdict(
        case_ref=snapshot.case_id,
        feature_case_outcome_refs=outcome_refs,
        verdict=verdict,
        reason_codes=reason_codes,
        reason_refs=reason_refs,
        feature_evaluation_bundle_ref=feature_evaluation.bundle_id,
        feature_case_proof_ref=primary_proof_ref,
    )
    relation_summaries: list[dict[str, Any]] = []
    relation_types = sorted(
        {str(relation.relation_type) for relation in snapshot.discourse_relations}
    )
    for relation_type in relation_types:
        relation_summaries.append(
            {
                "relation_type": relation_type,
                "state": "present",
                "case_refs": [snapshot.case_id],
            }
        )
    summaries: list[DocumentSummary] = []
    for document in sorted(snapshot.documents, key=lambda item: item.document_id):
        document_set_ids = sorted(
            item.document_set_id
            for item in snapshot.document_sets
            if document.document_id in item.document_ids
        )
        summary_payload = {
            "document_id": document.document_id,
            "document_set_id": document_set_ids[0] if document_set_ids else None,
            "case_refs": [snapshot.case_id],
            "case_verdicts": [case_verdict],
            "feature_evaluation_bundle_refs": [feature_evaluation.bundle_id],
            "case_proof_refs": proof_refs,
            "relation_summaries": relation_summaries,
            "verdict": verdict,
            "reason_codes": reason_codes,
            "reason_refs": reason_refs,
            "decision_time": snapshot.decision_context.decision_time,
            "evidence_cutoff": snapshot.decision_context.evidence_cutoff,
            "versions": {
                **snapshot.versions,
                **feature_evaluation.versions,
                "derived_facts": DERIVED_FACT_SCHEMA_VERSION,
            },
            "summary_fingerprint": "0" * 64,
        }
        probe = DocumentSummary.model_validate(summary_payload)
        fingerprint = canonical_hash(
            probe.model_dump(mode="json", exclude={"summary_fingerprint"})
        )
        summaries.append(
            DocumentSummary.model_validate(
                {**summary_payload, "summary_fingerprint": fingerprint}
            )
        )
    return summaries
