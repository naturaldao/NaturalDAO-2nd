from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from .enums import CoverageState, RelationPresence
from .production_scope import DEFAULT_SCOPE_PATH, ProductionScopeError, load_production_scope
from .runtime_assets import default_runtime_root


DEFAULT_RULE_REGISTRY = Path("rules/v0_7/rule_registry.yaml")
POLICY_RULE_PREFIX = "POLICY-"
NO_ENGINE_PROOF_RULE_ID = "POLICY-NO-ENGINE-PROOF-001"
COVERAGE_ONLY_RULE_IDS = frozenset({"POL2-UNKNOWN-COVERAGE-001"})
UNKNOWN_CASE_RULE_IDS = frozenset(
    {
        "POL2-CONFLICT-AUTONOMY-001",
        "POL2-REL-UNKNOWN-EVIDENCE-001",
        "POL2-RELUNKNOWN-001",
        "POL2-UNKNOWN-COVERAGE-001",
        "POL2-UNKNOWN-EVIDENCE-001",
        "POL2-UNKNOWN-MIXED-001",
    }
)
PUBLIC_OR_AUTHORITY_FACTS = frozenset(
    {"public_scope", "authority_over", "dependency", "exclusion_domain"}
)
STRUCTURAL_FACTS = frozenset({"utterance", "event", "relation_presence"})
SYNTHETIC_APPLICABILITY_FACTS = frozenset(
    {"coverage_gap", "relation_conclusion_status", "none_conflict_count"}
)
_PREDICATE = re.compile(r"\b([a-zA-Z_][a-zA-Z0-9_]*)\s*\(")
_RULE_MARKER = re.compile(r"#\s*rule:\s*([^\s#]+)")
_IF_TOKEN = re.compile(r"\sIF\s")


class CoverageRegistryError(ValueError):
    pass


@dataclass(frozen=True)
class RuleCoverageSpec:
    rule_id: str
    required_fact_sets: tuple[frozenset[str], ...] = ()
    feature_ids: tuple[str, ...] = ()
    source_file: str | None = None

    @property
    def required_facts(self) -> frozenset[str]:
        return frozenset().union(*self.required_fact_sets) if self.required_fact_sets else frozenset()


@dataclass(frozen=True)
class CoverageRegistry:
    version: str
    rules: tuple[RuleCoverageSpec, ...]
    source_hashes: Mapping[str, str] = field(default_factory=dict)
    errors: tuple[str, ...] = ()

    @property
    def by_rule_id(self) -> dict[str, RuleCoverageSpec]:
        return {rule.rule_id: rule for rule in self.rules}

    @property
    def digest(self) -> str:
        payload = {
            "version": self.version,
            "rules": [
                {
                    "rule_id": rule.rule_id,
                    "feature_ids": list(rule.feature_ids),
                    "required_fact_sets": [
                        sorted(facts) for facts in rule.required_fact_sets
                    ],
                }
                for rule in sorted(self.rules, key=lambda item: item.rule_id)
            ],
        }
        return hashlib.sha256(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()

    @classmethod
    def from_rules(
        cls,
        rules: Sequence[RuleCoverageSpec],
        *,
        version: str = "test",
        errors: Sequence[str] = (),
    ) -> "CoverageRegistry":
        return cls(version=version, rules=tuple(rules), errors=tuple(errors))


@dataclass(frozen=True)
class CoverageInput:
    relation_presence: str
    fact_predicates: tuple[str, ...] = ()
    compiled_facts: tuple[str, ...] = ()
    relation_proofs: tuple[Mapping[str, Any], ...] = ()
    case_type_proof: Mapping[str, Any] | None = None
    case_type_rule_ids: tuple[str, ...] = ()
    expected_utterances: int = 1
    normalized_decompositions: int = 1
    coverage_failures: tuple[str, ...] = ()
    validation_failures: tuple[str, ...] = ()
    context: str = "unknown"
    fiction_quoted_only_verified: bool = False
    fiction_framed: bool = False
    source_uncertainty: bool = False
    response_presence: str = "unknown"
    interference: str = "unknown"
    observed_action_kinds: tuple[str, ...] = ()
    observed_public_scopes: tuple[str, ...] = ()
    observed_choice_values: tuple[str, ...] = ()
    observed_exit_values: tuple[str, ...] = ()
    observed_consent_values: tuple[str, ...] = ()
    observed_power_values: tuple[str, ...] = ()


@dataclass(frozen=True)
class CoverageResolution:
    coverage_state: str
    reason: str
    rules_covered: bool
    proof_complete: bool
    relation_proof_present: bool
    case_type_proof_present: bool
    matched_rule_ids: tuple[str, ...] = ()
    satisfied_rule_ids: tuple[str, ...] = ()
    proof_rule_ids: tuple[str, ...] = ()
    missing_facts: tuple[str, ...] = ()
    registry_errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    context: str = "unknown"
    registry_version: str = "unknown"
    registry_digest: str = ""
    registry_hashes: tuple[tuple[str, str], ...] = ()
    replay_input: Mapping[str, Any] = field(default_factory=dict)

    @property
    def coverage_complete(self) -> bool:
        return self.coverage_state == CoverageState.COVERED.value and self.proof_complete

    def to_payload(self) -> dict[str, Any]:
        return {
            "coverage_state": self.coverage_state,
            "reason": self.reason,
            "rules_covered": self.rules_covered,
            "proof_complete": self.proof_complete,
            "relation_proof_present": self.relation_proof_present,
            "case_type_proof_present": self.case_type_proof_present,
            "matched_rule_ids": list(self.matched_rule_ids),
            "satisfied_rule_ids": list(self.satisfied_rule_ids),
            "proof_rule_ids": list(self.proof_rule_ids),
            "missing_facts": list(self.missing_facts),
            "registry_errors": list(self.registry_errors),
            "warnings": list(self.warnings),
            "context": self.context,
            "registry_version": self.registry_version,
            "registry_digest": self.registry_digest,
            "registry_hashes": dict(self.registry_hashes),
            "replay_input": dict(self.replay_input),
        }


def load_coverage_registry(root: Path | str | None = None) -> CoverageRegistry:
    resolved = Path(root).resolve() if root is not None else default_runtime_root()
    return _load_coverage_registry(str(resolved))


def _load_coverage_registry(root_text: str) -> CoverageRegistry:
    root = Path(root_text)
    registry_path = root / DEFAULT_RULE_REGISTRY
    errors: list[str] = []
    source_hashes: dict[str, str] = {}
    if not registry_path.is_file():
        return CoverageRegistry(
            version="unknown",
            rules=(),
            errors=(f"missing rule registry: {registry_path}",),
        )
    try:
        document = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return CoverageRegistry(
            version="unknown",
            rules=(),
            errors=(f"invalid rule registry: {exc}",),
        )
    if not isinstance(document, dict) or not isinstance(document.get("rules"), list):
        return CoverageRegistry(
            version="unknown",
            rules=(),
            errors=("rule registry must contain a rules list",),
        )
    source_hashes[_relative_source_path(registry_path, root)] = _sha256_file(registry_path)
    source_root = registry_path.parent.parent
    parsed_sources: dict[Path, dict[str, tuple[frozenset[str], ...]]] = {}
    specs: list[RuleCoverageSpec] = []
    seen: set[str] = set()
    for entry in document["rules"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("rule_id"), str):
            errors.append("registry rule entry is missing rule_id")
            continue
        rule_id = entry["rule_id"].strip()
        if not rule_id or rule_id in seen:
            errors.append(f"duplicate or empty registry rule: {rule_id!r}")
            continue
        seen.add(rule_id)
        explicit_sets = _explicit_required_sets(entry)
        source_file = entry.get("file")
        parsed_sets: tuple[frozenset[str], ...] = ()
        source_label: str | None = None
        if isinstance(source_file, str) and source_file.strip():
            path = (source_root / source_file).resolve()
            source_label = str(path)
            if path not in parsed_sources:
                if not path.is_file():
                    errors.append(f"missing rule source for {rule_id}: {path}")
                    parsed_sources[path] = {}
                else:
                    source_hashes[_relative_source_path(path, root)] = _sha256_file(path)
                    parsed_sources[path] = _parse_rule_source(path.read_text(encoding="utf-8"))
            parsed_sets = parsed_sources[path].get(rule_id, ())
            if not parsed_sets:
                errors.append(f"rule source does not define registry rule: {rule_id}")
        required_sets = _dedupe_sets((*explicit_sets, *parsed_sets))
        if not required_sets:
            errors.append(f"rule has no required facts: {rule_id}")
        specs.append(
            RuleCoverageSpec(
                rule_id=rule_id,
                required_fact_sets=required_sets,
                feature_ids=tuple(str(item) for item in entry.get("feature_ids", []) if str(item)),
                source_file=source_label,
            )
        )
    registry = CoverageRegistry(
        version=str(document.get("version", "unknown")),
        rules=tuple(specs),
        source_hashes=source_hashes,
        errors=tuple(dict.fromkeys(errors)),
    )
    scope_path = root / DEFAULT_SCOPE_PATH
    if not scope_path.is_file():
        return registry
    try:
        scope = load_production_scope(scope_path, root=root)
    except ProductionScopeError as exc:
        return replace(
            registry,
            errors=tuple(dict.fromkeys((*registry.errors, f"production scope invalid: {exc}"))),
        )
    active = set(scope.frozen_rule_ids)
    available = {rule.rule_id for rule in registry.rules}
    missing = sorted(active - available)
    if missing:
        return replace(
            registry,
            errors=tuple(
                dict.fromkeys(
                    (*registry.errors, f"production scope references missing rules: {missing}")
                )
            ),
        )
    return replace(
        registry,
        rules=tuple(rule for rule in registry.rules if rule.rule_id in active),
    )


def resolve_coverage(
    evidence: CoverageInput,
    registry: CoverageRegistry,
) -> CoverageResolution:
    decision = _resolve_coverage(evidence, registry)
    return replace(
        decision,
        registry_version=registry.version,
        registry_digest=registry.digest,
        registry_hashes=tuple(sorted(registry.source_hashes.items())),
    )


def _resolve_coverage(
    evidence: CoverageInput,
    registry: CoverageRegistry,
) -> CoverageResolution:
    errors = list(registry.errors)
    warnings: list[str] = []
    case_rules = _case_type_rule_ids(evidence.case_type_proof)
    relation_rules = {
        rule_id
        for proof in evidence.relation_proofs
        if not (
            isinstance(proof, Mapping)
            and proof.get("finding") == "relation_analysis_incomplete"
        )
        for rule_id in _engine_rule_ids(proof)
    }
    proof_rule_ids = case_rules | relation_rules
    proof_flags = {
        "relation_proof_present": bool(relation_rules),
        "case_type_proof_present": bool(case_rules),
        "proof_rule_ids": proof_rule_ids,
    }
    case_proof_present = bool(case_rules)
    relation_proof_present = bool(relation_rules)
    if evidence.expected_utterances <= 0:
        return _resolution(
            CoverageState.UNKNOWN,
            "decomposition_failed",
            evidence,
            errors=errors,
            **proof_flags,
        )
    if evidence.normalized_decompositions <= 0:
        return _resolution(
            CoverageState.UNKNOWN,
            "decomposition_failed",
            evidence,
            errors=errors,
            **proof_flags,
        )
    if errors:
        return _resolution(
            CoverageState.UNKNOWN,
            "registry_invalid",
            evidence,
            errors=errors,
            **proof_flags,
        )
    if (
        evidence.normalized_decompositions < evidence.expected_utterances
    ):
        return _resolution(
            CoverageState.PARTIALLY_COVERED,
            "decomposition_partial",
            evidence,
            **proof_flags,
        )
    if (
        evidence.context == "fiction"
        and evidence.fiction_framed
        and not evidence.fiction_quoted_only_verified
    ):
        return _resolution(
            CoverageState.UNKNOWN,
            "fiction_context_not_verified",
            evidence,
            **proof_flags,
        )
    if evidence.relation_presence == RelationPresence.UNKNOWN.value:
        return _resolution(
            CoverageState.UNKNOWN,
            "relation_presence_unknown",
            evidence,
            **proof_flags,
        )
    if evidence.source_uncertainty:
        return _resolution(
            CoverageState.UNKNOWN,
            "source_evidence_insufficient",
            evidence,
            **proof_flags,
        )
    if (
        "statement" in set(evidence.observed_action_kinds)
        and set(evidence.observed_public_scopes) & {"community", "public", "global"}
    ):
        return _resolution(
            CoverageState.NOT_COVERED,
            "governance_scope_not_covered",
            evidence,
            **proof_flags,
        )
    if evidence.coverage_failures or evidence.validation_failures:
        return _resolution(
            CoverageState.PARTIALLY_COVERED,
            "decomposition_partial",
            evidence,
            **proof_flags,
        )

    rules_by_id = registry.by_rule_id
    cited_case_rules = {
        rule_id
        for rule_id in evidence.case_type_rule_ids
        if not rule_id.startswith(POLICY_RULE_PREFIX)
    }
    unknown_rules = sorted((case_rules | relation_rules | cited_case_rules) - set(rules_by_id))
    if unknown_rules:
        return _resolution(
            CoverageState.UNKNOWN,
            "registry_proof_mismatch",
            evidence,
            proof_rule_ids=case_rules | relation_rules | cited_case_rules,
            errors=[f"unknown proof rule: {rule_id}" for rule_id in unknown_rules],
        )
    if cited_case_rules and not cited_case_rules <= case_rules:
        return _resolution(
            CoverageState.UNKNOWN,
            "registry_proof_mismatch",
            evidence,
            proof_rule_ids=case_rules | relation_rules | cited_case_rules,
            errors=["case_type_rule_ids are not present in the case-type proof"],
        )

    available_facts = _collect_available_facts(evidence)
    relevant_rules, satisfied_rules, missing_candidates = _candidate_rules(
        evidence,
        rules_by_id,
        available_facts,
        proof_rule_ids,
    )
    domain_resolution = _observation_domain_resolution(evidence)
    if domain_resolution is not None:
        state, reason = domain_resolution
        covered_case_proof_present = (
            case_proof_present
            and (
                not case_rules <= UNKNOWN_CASE_RULE_IDS
                or "POL2-UNKNOWN-MIXED-001" in case_rules
            )
        )
        if state == CoverageState.COVERED and not (
            covered_case_proof_present and relation_proof_present
        ):
            state = CoverageState.PARTIALLY_COVERED
            reason = f"{reason}_proof_missing"
        return _resolution(
            state,
            reason,
            evidence,
            rules_covered=state != CoverageState.NOT_COVERED,
            proof_complete=(
                state == CoverageState.COVERED
                and relation_proof_present
                and covered_case_proof_present
            ),
            relation_proof_present=relation_proof_present,
            case_type_proof_present=case_proof_present,
            matched_rule_ids=tuple(sorted(relevant_rules | case_rules | relation_rules)),
            satisfied_rule_ids=tuple(sorted(satisfied_rules)),
            proof_rule_ids=proof_rule_ids,
            missing_facts=missing_candidates,
        )
    if case_rules and case_rules <= UNKNOWN_CASE_RULE_IDS:
        if "POL2-UNKNOWN-MIXED-001" in case_rules and relation_proof_present:
            return _resolution(
                CoverageState.COVERED,
                "evidence_conflict_covered",
                evidence,
                rules_covered=True,
                proof_complete=True,
                relation_proof_present=True,
                case_type_proof_present=True,
                matched_rule_ids=tuple(sorted(relevant_rules | case_rules | relation_rules)),
                satisfied_rule_ids=tuple(sorted(satisfied_rules | case_rules)),
                proof_rule_ids=proof_rule_ids,
                missing_facts=missing_candidates,
            )
        if (
            PUBLIC_OR_AUTHORITY_FACTS & available_facts
            and not {"mutual_benefit", "care_expression"} & available_facts
        ):
            return _resolution(
                CoverageState.NOT_COVERED,
                "no_applicable_rule",
                evidence,
                matched_rule_ids=tuple(sorted(relevant_rules | case_rules | relation_rules)),
                satisfied_rule_ids=tuple(sorted(satisfied_rules)),
                proof_rule_ids=proof_rule_ids,
                missing_facts=missing_candidates,
            )
        domain_evidence = {
            "cost_bearer",
            "effect",
            "mutual_benefit",
            "care_expression",
        } & available_facts
        return _resolution(
            CoverageState.PARTIALLY_COVERED
            if domain_evidence
            else CoverageState.COVERED,
            "rule_covered_evidence_insufficient",
            evidence,
            rules_covered=True,
            relation_proof_present=relation_proof_present,
            case_type_proof_present=case_proof_present,
            matched_rule_ids=tuple(sorted(relevant_rules | case_rules | relation_rules)),
            satisfied_rule_ids=tuple(sorted(satisfied_rules)),
            proof_rule_ids=proof_rule_ids,
            missing_facts=missing_candidates,
        )
    missing_for_proof = _missing_required_facts(proof_rule_ids, rules_by_id, available_facts)
    if missing_for_proof:
        return _resolution(
            CoverageState.UNKNOWN,
            "registry_proof_mismatch",
            evidence,
            proof_rule_ids=proof_rule_ids,
            missing_facts=missing_for_proof,
            errors=["proof does not satisfy registry-required facts"],
        )

    fallback_only = bool(case_rules) and case_rules <= COVERAGE_ONLY_RULE_IDS
    if fallback_only:
        domain_rules = relevant_rules - COVERAGE_ONLY_RULE_IDS
        if relation_proof_present or domain_rules:
            return _resolution(
                CoverageState.COVERED,
                "rule_covered_evidence_insufficient",
                evidence,
                rules_covered=True,
                relation_proof_present=relation_proof_present,
                case_type_proof_present=True,
                matched_rule_ids=tuple(sorted(relevant_rules | case_rules | relation_rules)),
                satisfied_rule_ids=tuple(sorted(satisfied_rules)),
                proof_rule_ids=proof_rule_ids,
                missing_facts=missing_candidates,
            )
        return _resolution(
            CoverageState.UNKNOWN,
            "proof_missing",
            evidence,
            matched_rule_ids=tuple(sorted(case_rules)),
            proof_rule_ids=proof_rule_ids,
        )
    if case_proof_present and relation_proof_present:
        return _resolution(
            CoverageState.COVERED,
            "complete_proof",
            evidence,
            rules_covered=True,
            proof_complete=True,
            relation_proof_present=True,
            case_type_proof_present=True,
            matched_rule_ids=tuple(sorted(relevant_rules | proof_rule_ids)),
            satisfied_rule_ids=tuple(sorted(satisfied_rules | proof_rule_ids)),
            proof_rule_ids=proof_rule_ids,
        )
    if case_proof_present and not relation_proof_present:
        return _resolution(
            CoverageState.PARTIALLY_COVERED,
            "relation_proof_missing",
            evidence,
            case_type_proof_present=True,
            matched_rule_ids=tuple(sorted(relevant_rules | proof_rule_ids)),
            proof_rule_ids=proof_rule_ids,
            missing_facts=tuple(f"relation_proof:{rule_id}" for rule_id in sorted(case_rules)),
        )
    if proof_rule_ids or relevant_rules:
        if not proof_rule_ids:
            return _resolution(
                CoverageState.UNKNOWN,
                "proof_missing",
                evidence,
                matched_rule_ids=tuple(sorted(relevant_rules)),
                missing_facts=missing_candidates,
            )
        return _resolution(
            CoverageState.COVERED,
            "rule_covered_evidence_insufficient",
            evidence,
            rules_covered=True,
            relation_proof_present=relation_proof_present,
            case_type_proof_present=case_proof_present,
            matched_rule_ids=tuple(sorted(relevant_rules | proof_rule_ids)),
            satisfied_rule_ids=tuple(sorted(satisfied_rules)),
            proof_rule_ids=proof_rule_ids,
            missing_facts=missing_candidates,
        )
    if evidence.relation_presence == RelationPresence.UNKNOWN.value:
        warnings.append("relation_unknown_without_rule_proof")
        return _resolution(
            CoverageState.UNKNOWN,
            "proof_missing",
            evidence,
            warnings=warnings,
        )
    return _resolution(
        CoverageState.NOT_COVERED,
        "no_applicable_rule",
        evidence,
        warnings=warnings,
    )


def _resolution(
    state: CoverageState,
    reason: str,
    evidence: CoverageInput,
    *,
    rules_covered: bool = False,
    proof_complete: bool = False,
    relation_proof_present: bool = False,
    case_type_proof_present: bool = False,
    matched_rule_ids: Sequence[str] = (),
    satisfied_rule_ids: Sequence[str] = (),
    proof_rule_ids: Sequence[str] = (),
    missing_facts: Sequence[str] = (),
    errors: Sequence[str] = (),
    warnings: Sequence[str] = (),
) -> CoverageResolution:
    combined_warnings = list(warnings)
    if not evidence.context or evidence.context == "unknown":
        combined_warnings.append("context_unknown_requires_policy_review")
    return CoverageResolution(
        coverage_state=state.value,
        reason=reason,
        rules_covered=rules_covered,
        proof_complete=proof_complete,
        relation_proof_present=relation_proof_present,
        case_type_proof_present=case_type_proof_present,
        matched_rule_ids=tuple(sorted(dict.fromkeys(matched_rule_ids))),
        satisfied_rule_ids=tuple(sorted(dict.fromkeys(satisfied_rule_ids))),
        proof_rule_ids=tuple(sorted(dict.fromkeys(proof_rule_ids))),
        missing_facts=tuple(sorted(dict.fromkeys(missing_facts))),
        registry_errors=tuple(errors),
        warnings=tuple(dict.fromkeys(combined_warnings)),
        context=evidence.context,
        replay_input={
            "relation_presence": evidence.relation_presence,
            "expected_utterances": evidence.expected_utterances,
            "normalized_decompositions": evidence.normalized_decompositions,
            "coverage_failures": list(evidence.coverage_failures),
            "validation_failures": list(evidence.validation_failures),
            "context": evidence.context,
            "fiction_quoted_only_verified": evidence.fiction_quoted_only_verified,
            "fiction_framed": evidence.fiction_framed,
            "source_uncertainty": evidence.source_uncertainty,
            "response_presence": evidence.response_presence,
            "interference": evidence.interference,
            "observed_action_kinds": list(evidence.observed_action_kinds),
            "observed_public_scopes": list(evidence.observed_public_scopes),
            "observed_choice_values": list(evidence.observed_choice_values),
            "observed_exit_values": list(evidence.observed_exit_values),
            "observed_consent_values": list(evidence.observed_consent_values),
            "observed_power_values": list(evidence.observed_power_values),
            "fact_predicates": list(evidence.fact_predicates),
            "compiled_facts": list(evidence.compiled_facts),
            "case_type_rule_ids": list(evidence.case_type_rule_ids),
        },
    )


def _candidate_rules(
    evidence: CoverageInput,
    rules_by_id: Mapping[str, RuleCoverageSpec],
    available_facts: set[str],
    proof_rule_ids: set[str],
) -> tuple[set[str], set[str], tuple[str, ...]]:
    relevant: set[str] = set(proof_rule_ids)
    satisfied: set[str] = set()
    missing_candidates: list[str] = []
    observable = {
        fact
        for fact in available_facts
        if fact not in STRUCTURAL_FACTS and fact not in SYNTHETIC_APPLICABILITY_FACTS
    }
    supported_facts = available_facts - SYNTHETIC_APPLICABILITY_FACTS
    for rule_id, spec in rules_by_id.items():
        if rule_id in COVERAGE_ONLY_RULE_IDS:
            continue
        if rule_id in {
            "POL2-NEUTRAL-001",
            "POL2-RELUNKNOWN-001",
            "POL2-REL-UNKNOWN-EVIDENCE-001",
        } and rule_id not in proof_rule_ids:
            continue
        if rule_id in proof_rule_ids:
            relevant.add(rule_id)
            if any(required <= available_facts for required in spec.required_fact_sets):
                satisfied.add(rule_id)
            continue
        branch_relevant = False
        branch_satisfied = False
        best_missing: tuple[str, ...] | None = None
        for required in spec.required_fact_sets:
            candidate_required = required - SYNTHETIC_APPLICABILITY_FACTS - STRUCTURAL_FACTS
            if candidate_required and candidate_required <= supported_facts:
                branch_satisfied = True
                branch_relevant = True
            candidate_facts = {
                fact
                for fact in required
                if fact not in STRUCTURAL_FACTS and fact not in SYNTHETIC_APPLICABILITY_FACTS
            }
            if candidate_facts and candidate_facts & observable:
                branch_relevant = True
            missing = tuple(sorted(required - available_facts))
            if branch_relevant and missing and (best_missing is None or len(missing) < len(best_missing)):
                best_missing = missing
        if branch_relevant:
            relevant.add(rule_id)
            if branch_satisfied:
                satisfied.add(rule_id)
            for fact in best_missing or ():
                missing_candidates.append(f"{rule_id}:{fact}")
    return relevant, satisfied, tuple(missing_candidates)


def _observation_domain_resolution(
    evidence: CoverageInput,
) -> tuple[CoverageState, str] | None:
    action_kinds = set(evidence.observed_action_kinds)
    public_scopes = set(evidence.observed_public_scopes)
    if not action_kinds:
        return None
    if "statement" in action_kinds and public_scopes & {"community", "public", "global"}:
        return CoverageState.NOT_COVERED, "governance_scope_not_covered"
    if "joint_decision" in action_kinds:
        if (
            "preserve" in evidence.observed_choice_values
            and (
                "available" in evidence.observed_exit_values
                or "equal" in evidence.observed_power_values
            )
        ):
            return CoverageState.COVERED, "joint_decision_rule_covered"
        return CoverageState.PARTIALLY_COVERED, "joint_decision_details_uncovered"
    if action_kinds & {"command", "monitoring", "isolation", "threat", "mixed"}:
        return CoverageState.COVERED, "coercive_control_domain_covered"
    if action_kinds & {"care", "support"}:
        return CoverageState.COVERED, "care_support_domain_covered"
    if "nonresponse" in action_kinds:
        return CoverageState.COVERED, "nonresponse_domain_covered"
    return None


def _missing_required_facts(
    rule_ids: set[str],
    rules_by_id: Mapping[str, RuleCoverageSpec],
    available_facts: set[str],
) -> tuple[str, ...]:
    missing: list[str] = []
    for rule_id in sorted(rule_ids):
        spec = rules_by_id.get(rule_id)
        if spec is None:
            missing.append(f"{rule_id}:unknown_rule")
            continue
        if not spec.required_fact_sets:
            missing.append(f"{rule_id}:required_facts_unavailable")
            continue
        if any(required <= available_facts for required in spec.required_fact_sets):
            continue
        best = min(spec.required_fact_sets, key=lambda values: len(values - available_facts))
        missing.extend(f"{rule_id}:{fact}" for fact in sorted(best - available_facts))
    return tuple(dict.fromkeys(missing))


def _collect_available_facts(evidence: CoverageInput) -> set[str]:
    facts = {str(item) for item in evidence.fact_predicates if item}
    for value in evidence.compiled_facts:
        facts.update(_predicate_names(str(value)))
    if evidence.relation_presence:
        facts.add("relation_presence")
    if evidence.response_presence != "unknown":
        facts.add("response_presence")
    if evidence.interference != "unknown":
        facts.add("interference")
    for proof in evidence.relation_proofs:
        if (
            isinstance(proof, Mapping)
            and proof.get("finding") == "relation_analysis_incomplete"
        ):
            continue
        finding = proof.get("finding")
        if isinstance(finding, str) and finding:
            facts.add(finding)
        for fact in proof.get("facts", []):
            if isinstance(fact, Mapping) and isinstance(fact.get("predicate"), str):
                facts.add(fact["predicate"])
        facts.update(_predicate_names(json.dumps(proof, ensure_ascii=False, default=str)))
    if evidence.case_type_proof:
        facts.update(
            _predicate_names(
                json.dumps(evidence.case_type_proof, ensure_ascii=False, default=str)
            )
        )
    return facts


def _engine_rule_ids(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, Mapping):
        rule_id = value.get("rule_id")
        if isinstance(rule_id, str) and rule_id and not rule_id.startswith(POLICY_RULE_PREFIX):
            found.add(rule_id)
        rules = value.get("rules")
        if isinstance(rules, list):
            for item in rules:
                if isinstance(item, Mapping) and isinstance(item.get("rule_id"), str):
                    rule_id = item["rule_id"]
                    if rule_id and not rule_id.startswith(POLICY_RULE_PREFIX):
                        found.add(rule_id)
        for key, nested in value.items():
            if key == "rules":
                continue
            found.update(_engine_rule_ids(nested))
    elif isinstance(value, list):
        for item in value:
            found.update(_engine_rule_ids(item))
    found.discard(NO_ENGINE_PROOF_RULE_ID)
    return found


def _case_type_rule_ids(value: Any) -> set[str]:
    """Return the selected case rule IDs without embedding antecedent rules."""

    if not isinstance(value, Mapping):
        return set()
    found = {
        str(item["rule_id"])
        for item in value.get("rules", [])
        if isinstance(item, Mapping)
        and isinstance(item.get("rule_id"), str)
        and item["rule_id"]
        and not item["rule_id"].startswith(POLICY_RULE_PREFIX)
    }
    if not found:
        proof = value.get("proof")
        if isinstance(proof, Mapping):
            rule_id = proof.get("rule_id")
            if (
                isinstance(rule_id, str)
                and rule_id
                and not rule_id.startswith(POLICY_RULE_PREFIX)
            ):
                found.add(rule_id)
    found.discard(NO_ENGINE_PROOF_RULE_ID)
    return found


def _predicate_names(value: str) -> set[str]:
    return {match.group(1) for match in _PREDICATE.finditer(value)}


def _parse_rule_source(source: str) -> dict[str, tuple[frozenset[str], ...]]:
    parsed: dict[str, set[frozenset[str]]] = {}
    for line in source.splitlines():
        marker = _RULE_MARKER.search(line)
        if marker is None:
            continue
        if_match = _IF_TOKEN.search(line)
        if if_match is None:
            continue
        antecedent = line[if_match.end() : marker.start()].strip()
        predicates = frozenset(_predicate_names(antecedent))
        if not predicates:
            continue
        parsed.setdefault(marker.group(1), set()).add(predicates)
    return {
        rule_id: tuple(sorted(required_sets, key=lambda item: (len(item), tuple(sorted(item)))))
        for rule_id, required_sets in parsed.items()
    }


def _explicit_required_sets(entry: Mapping[str, Any]) -> tuple[frozenset[str], ...]:
    for key in ("required_facts", "required_fact_ids"):
        raw = entry.get(key)
        if isinstance(raw, list):
            facts = frozenset(
                str(item).strip()
                for item in raw
                if isinstance(item, str) and str(item).strip()
            )
            if facts:
                return (facts,)
    return ()


def _dedupe_sets(
    values: Sequence[frozenset[str]],
) -> tuple[frozenset[str], ...]:
    unique = list(dict.fromkeys(values))
    return tuple(sorted(unique, key=lambda item: (len(item), tuple(sorted(item)))))


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _relative_source_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)
