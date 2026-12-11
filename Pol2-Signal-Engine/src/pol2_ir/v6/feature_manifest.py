from __future__ import annotations

import json
import hashlib
from datetime import datetime
from functools import lru_cache
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Sequence

import jsonschema
from pydantic import Field, model_validator

from ..runtime_assets import default_runtime_root, is_packaged_runtime
from .contracts import (
    DomainViewId,
    EvaluationScopeKind,
    ExpressionAST,
    FeatureInputFact,
    PrincipleCoverage,
    V6Model,
    _load_yaml,
    canonical_hash,
    load_contract_bundle,
)
from .fact_dictionary import (
    FactDictionary,
    FactDictionaryEntry,
    load_fact_schema_bundle,
    load_fact_dictionary,
    parse_selector,
    selector_exists_in_schema,
    selector_subject_type,
)
from .projection_registry import ProjectionRegistry, load_projection_registry


ROOT = default_runtime_root()
MANIFEST_DIR = ROOT / "rules/v6/manifests"
TABLE_DIR = ROOT / "rules/v6/tables"
MANIFEST_SCHEMA = ROOT / "rules/schemas/v6/feature_manifest.schema.json"
INPUT_CONTRACT_SCHEMA = ROOT / "rules/schemas/v6/feature_input_contract.schema.json"
DECISION_TABLE_SCHEMA = ROOT / "rules/schemas/v6/decision_table.schema.json"
PRINCIPLE_LEDGER_SCHEMA = ROOT / "rules/schemas/v6/principle_ledger.schema.json"
PRINCIPLE_LEDGER_PATH = ROOT / "rules/v6/registry/principle_ledger.yaml"
_VALIDATED_CONTRACT_SIGNATURE: tuple[tuple[str, int, int], ...] | None = None


class FeatureStatus(StrEnum):
    DRAFT = "draft"
    HOLD = "hold"
    FROZEN = "frozen"
    DEPRECATED = "deprecated"


class FeatureValence(StrEnum):
    POSITIVE_SUPPORT = "positive_support"
    NEGATIVE_VIOLATION = "negative_violation"
    CONTEXTUAL = "contextual"


class LegalConclusion(StrEnum):
    NONE = "none"
    NOT_APPLICABLE = "not_applicable"
    EXTERNAL_REVIEW_ONLY = "external_review_only"


class AggregateTo(StrEnum):
    CASE = "case"
    DOCUMENT_SET = "document_set"
    OTHER = "other"


class CrossSegmentPolicy(StrEnum):
    NONE = "none"
    SAME_SCOPE = "same_scope"
    EXPLICIT_RELATION = "explicit_relation"
    DOCUMENT_SET = "document_set"


class IntraScopeConflictPolicy(StrEnum):
    FIXED_V1 = "fixed-v1"
    EXPLICIT_CUSTOM = "explicit_custom"


class CrossScopeAggregationMode(StrEnum):
    ANY_PRESENT = "any_present"
    ALL_PRESENT = "all_present"
    ANY_VIOLATION = "any_violation"
    EXPLICIT_CUSTOM = "explicit_custom"


class EmptySetPolicy(StrEnum):
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"
    EXPLICIT_CUSTOM = "explicit_custom"


class DependencyRole(StrEnum):
    INPUT_FEATURE = "input_feature"
    GATE_FEATURE = "gate_feature"


class DependencyScope(StrEnum):
    SAME_CASE = "same_case"
    SAME_EVENT = "same_event"
    SAME_CLAIM = "same_claim"
    SAME_RELATIONSHIP = "same_relationship"
    DOCUMENT_SET = "document_set"
    EXPLICIT_CUSTOM = "explicit_custom"


class MissingDependencyPolicy(StrEnum):
    UNKNOWN = "unknown"
    REVIEW = "review"


class ImplementationStatus(StrEnum):
    DRAFT = "draft"
    INPUT_CONTRACTED = "input_contracted"
    TABLE_LINKED = "table_linked"
    FIXTURE_LINKED = "fixture_linked"
    VERIFIED = "verified"
    BLOCKED = "blocked"


class RowType(StrEnum):
    NOT_APPLICABLE = "NA"
    POSITIVE = "P"
    NEGATIVE = "N"
    UNKNOWN = "U"
    CONFLICT = "C"
    OUT_OF_DOMAIN = "D"


class TableStatus(StrEnum):
    DRAFT = "draft"
    PARTIAL = "partial"
    FULL = "full"
    VERIFIED = "verified"
    BLOCKED = "blocked"


class RowBindingStatus(StrEnum):
    DRAFT = "draft"
    RULE_LINKED = "rule_linked"
    FIXTURE_LINKED = "fixture_linked"
    VERIFIED = "verified"
    BLOCKED = "blocked"


class QuoteStatus(StrEnum):
    PENDING_QUOTE_VERIFICATION = "pending_quote_verification"
    VERIFIED = "verified"


class TheoryAnchorRef(V6Model):
    anchor_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    stable_anchor: str = Field(min_length=1)
    status: QuoteStatus


class TheoryQuoteRef(V6Model):
    quote_ref_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    anchor_id: str = Field(min_length=1)
    quote_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    status: QuoteStatus

    @model_validator(mode="after")
    def _pending_has_no_quote_hash(self) -> "TheoryQuoteRef":
        if self.status == QuoteStatus.PENDING_QUOTE_VERIFICATION and self.quote_sha256 is not None:
            raise ValueError("pending quote refs cannot contain a quote hash")
        if self.status == QuoteStatus.VERIFIED and self.quote_sha256 is None:
            raise ValueError("verified quote refs require quote_sha256")
        return self


class MaterializationGate(V6Model):
    gate_id: str = Field(min_length=1)
    status: Literal["verified", "blocked"]
    verifier_path: str = Field(min_length=1)
    fixture_path: str = Field(min_length=1)
    manifest_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    table_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rule_group_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    fixture_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    feature_proof_refs: list[str] = Field(default_factory=list)


class ReleaseExclusion(V6Model):
    exclusion_id: str = Field(min_length=1)
    status: Literal["verified", "blocked"]
    truth_table_status: Literal["complete", "incomplete"]
    active_runtime_allowed: bool
    production_release_allowed: bool
    review_required: bool
    reason: str = Field(min_length=1)
    evidence_refs: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _excluded_release(self) -> "ReleaseExclusion":
        if self.status == "verified" and (
            self.active_runtime_allowed or self.production_release_allowed
        ):
            raise ValueError("verified hold exclusions must block active and release use")
        if len(self.evidence_refs) != len(set(self.evidence_refs)):
            raise ValueError("release exclusion evidence refs must be unique")
        return self


class StateSemantics(V6Model):
    present: str = Field(min_length=1)
    not_present: str = Field(min_length=1)
    unknown: str = Field(min_length=1)
    not_applicable: str = Field(min_length=1)
    not_covered: str | None = None


class FeatureDependency(V6Model):
    feature_id: str = Field(min_length=1)
    dependency_role: DependencyRole
    allowed_states: list[Literal["present", "not_present", "unknown", "not_applicable"]] = Field(min_length=1)
    evaluation_scope_kind: EvaluationScopeKind
    dependency_scope: DependencyScope
    dependency_scope_id_selector: str | None
    missing_dependency_policy: MissingDependencyPolicy

    @model_validator(mode="after")
    def _dependency_scope_selector(self) -> "FeatureDependency":
        if self.dependency_scope == DependencyScope.EXPLICIT_CUSTOM and self.dependency_scope_id_selector is None:
            raise ValueError("explicit dependency scope requires an id selector")
        if (
            self.evaluation_scope_kind == EvaluationScopeKind.RELATIONSHIP
            and self.dependency_scope == DependencyScope.SAME_RELATIONSHIP
        ):
            object.__setattr__(
                self, "dependency_scope_id_selector", "relationship_id"
            )
        return self


class FeatureInputContract(V6Model):
    schema_version: str
    fact_set_id: str = Field(min_length=1)
    feature_id: str = Field(min_length=1)
    version: int = Field(ge=1)
    status: FeatureStatus
    owner: str = Field(min_length=1)
    effective_from: datetime
    effective_to: datetime | None = None
    facts: list[FeatureInputFact] = Field(min_length=1)

    @model_validator(mode="after")
    def _contract_identity(self) -> "FeatureInputContract":
        if self.schema_version != "pol2-feature-input-contract-v1":
            raise ValueError("unsupported feature input contract schema version")
        fact_ids = [fact.fact_id for fact in self.facts]
        if len(fact_ids) != len(set(fact_ids)):
            raise ValueError("feature input fact ids must be unique")
        selectors = [fact.selector for fact in self.facts]
        if len(selectors) != len(set(selectors)):
            raise ValueError("feature input selectors must be unique")
        return self


class FeatureManifest(V6Model):
    schema_version: str
    feature_id: str = Field(min_length=1)
    family_id: str = Field(min_length=1)
    version: int = Field(ge=1)
    status: FeatureStatus
    owner: str = Field(min_length=1)
    effective_from: datetime
    effective_to: datetime | None = None
    supersedes: str | None = None

    definition: str = Field(min_length=1)
    not_judged: list[str] = Field(min_length=1)
    boundary_conditions: list[str] = Field(min_length=3)
    theory_source_refs: list[TheoryAnchorRef] = Field(min_length=1)
    theory_quote_refs: list[TheoryQuoteRef] = Field(min_length=1)

    applicability_condition: ExpressionAST | None
    positive_condition: ExpressionAST | None
    negative_condition: ExpressionAST | None
    unknown_condition: ExpressionAST | None
    exception_condition: ExpressionAST | None
    out_of_domain_condition: ExpressionAST | None

    feature_valence: FeatureValence
    state_semantics: StateSemantics
    legal_conclusion: LegalConclusion
    review_true_cases: list[str]

    evaluation_scope_kind: EvaluationScopeKind
    evaluation_scope_id_selector: str = Field(min_length=1)
    aggregate_to: AggregateTo
    cross_segment_policy: CrossSegmentPolicy
    required_discourse_relation_types: list[str]
    context_only_allowed_for: list[str]

    intra_scope_conflict_policy: IntraScopeConflictPolicy
    cross_scope_aggregation_mode: CrossScopeAggregationMode
    empty_set_policy: EmptySetPolicy

    required_fact_sets: list[FeatureInputContract] = Field(min_length=1)
    feature_dependencies: list[FeatureDependency]

    decision_table_id: str = Field(min_length=1)
    row_ids: list[str] = Field(min_length=1)
    rule_group_ids: list[str] = Field(min_length=1)
    fixture_ids: list[str]
    principle_coverage_refs: list[str] = Field(min_length=1)
    implementation_status: ImplementationStatus

    @model_validator(mode="after")
    def _manifest_identity(self) -> "FeatureManifest":
        if self.schema_version != "pol2-feature-manifest-v1":
            raise ValueError("unsupported feature manifest schema version")
        for values, label in (
            (self.row_ids, "row_ids"),
            (self.rule_group_ids, "rule_group_ids"),
            (self.fixture_ids, "fixture_ids"),
            (self.principle_coverage_refs, "principle_coverage_refs"),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"{label} must be unique")
        contract_ids = [contract.fact_set_id for contract in self.required_fact_sets]
        if len(contract_ids) != len(set(contract_ids)):
            raise ValueError("feature input contract ids must be unique")
        if any(contract.feature_id != self.feature_id for contract in self.required_fact_sets):
            raise ValueError("every input contract must reference the owning feature")
        if any(dependency.feature_id == self.feature_id for dependency in self.feature_dependencies):
            raise ValueError("feature dependency cannot reference itself")
        conditions = (
            self.applicability_condition,
            self.positive_condition,
            self.negative_condition,
            self.unknown_condition,
            self.exception_condition,
            self.out_of_domain_condition,
        )
        if self.status != FeatureStatus.DRAFT and any(condition is None for condition in conditions):
            raise ValueError("non-draft manifests require all six condition ASTs")
        if self.feature_id == "ATOM-VIOLENT-HARM" and self.legal_conclusion != LegalConclusion.NONE:
            raise ValueError("ATOM-VIOLENT-HARM must use legal_conclusion=none")
        if self.evaluation_scope_kind == EvaluationScopeKind.RELATIONSHIP:
            object.__setattr__(
                self, "evaluation_scope_id_selector", "relationship_id"
            )
        return self


class DecisionRowResult(V6Model):
    table_outcome: Literal["present", "not_present", "unknown", "not_applicable", "not_covered"]
    review_required: bool
    conflict_code: str | None = None


class DecisionRow(V6Model):
    row_id: str = Field(min_length=1)
    row_type: RowType
    when: ExpressionAST | None
    result: DecisionRowResult
    required_fact_set_refs: list[str]
    theory_refs: list[str]
    rule_group_ids: list[str] = Field(min_length=1)
    fixture_refs: list[str]
    row_binding_status: RowBindingStatus
    priority: int | None = None
    evaluation_order_hint: int | None = None

    @model_validator(mode="after")
    def _row_result_consistency(self) -> "DecisionRow":
        expected = {
            RowType.NOT_APPLICABLE: "not_applicable",
            RowType.POSITIVE: "present",
            RowType.NEGATIVE: "not_present",
            RowType.UNKNOWN: "unknown",
            RowType.CONFLICT: "unknown",
            RowType.OUT_OF_DOMAIN: "not_covered",
        }[self.row_type]
        if self.result.table_outcome != expected:
            raise ValueError("row_type and table_outcome are inconsistent")
        if self.row_type == RowType.CONFLICT:
            if not self.result.review_required or self.result.conflict_code is None:
                raise ValueError("conflict rows require review and a conflict code")
            if any("CONFLICT" not in group for group in self.rule_group_ids):
                raise ValueError("conflict rows must belong to conflict rule groups")
        elif any("CONFLICT" in group for group in self.rule_group_ids):
            raise ValueError("non-conflict rows cannot belong to conflict rule groups")
        return self


class DecisionTable(V6Model):
    schema_version: str
    decision_table_id: str = Field(min_length=1)
    decision_table_version: int = Field(ge=1)
    feature_id: str = Field(min_length=1)
    feature_manifest_version: int = Field(ge=1)
    input_contract_id: str = Field(min_length=1)

    evaluation_scope_kind: EvaluationScopeKind
    evaluation_scope_id_selector: str = Field(min_length=1)
    aggregate_to: AggregateTo
    intra_scope_conflict_policy: IntraScopeConflictPolicy
    cross_scope_aggregation_mode: CrossScopeAggregationMode
    empty_set_policy: EmptySetPolicy

    input_dimension_refs: list[str]
    rows: list[DecisionRow] = Field(min_length=6)
    default_in_domain: Literal["unknown"]
    default_out_of_domain: Literal["not_covered"]
    outcome_mapping_ref: str = Field(min_length=1)
    table_coverage_status: TableStatus
    fact_schema_version: str = Field(min_length=1)
    expression_language_version: str = Field(min_length=1)
    effective_from: datetime
    effective_to: datetime | None = None
    supersedes: str | None = None

    @model_validator(mode="after")
    def _table_contract(self) -> "DecisionTable":
        if self.schema_version != "pol2-decision-table-v1":
            raise ValueError("unsupported decision table schema version")
        row_ids = [row.row_id for row in self.rows]
        if len(row_ids) != len(set(row_ids)):
            raise ValueError("decision row ids must be unique")
        if {row.row_type for row in self.rows} != {row_type.value for row_type in RowType}:
            raise ValueError("draft decision tables must include NA/P/N/U/C/D skeleton rows")
        if self.table_coverage_status == TableStatus.DRAFT:
            for row in self.rows:
                if row.when is not None or row.row_binding_status != RowBindingStatus.DRAFT:
                    raise ValueError("draft tables require null when and draft row bindings")
        if self.table_coverage_status in {TableStatus.FULL, TableStatus.VERIFIED}:
            for row in self.rows:
                if row.when is None:
                    raise ValueError("full or verified tables require executable row expressions")
                if row.row_binding_status in {
                    RowBindingStatus.DRAFT,
                    RowBindingStatus.BLOCKED,
                }:
                    raise ValueError(
                        "full or verified tables require rule-linked or fixture-linked rows"
                    )
        if self.evaluation_scope_kind == EvaluationScopeKind.RELATIONSHIP:
            object.__setattr__(
                self, "evaluation_scope_id_selector", "relationship_id"
            )
        return self


class PrincipleDisposition(StrEnum):
    FEATURE = "feature"
    EXTERNAL_POLICY = "external_policy"
    NOT_ASSESSABLE = "not_assessable"
    RESEARCH_ONLY = "research_only"
    REJECTED = "rejected"


class PrincipleLedgerEntry(V6Model):
    principle_id: str = Field(min_length=1)
    theory_anchor_ref: TheoryAnchorRef
    theory_quote_ref: TheoryQuoteRef
    source_path: str = Field(min_length=1)
    source_version: str = Field(min_length=1)
    audit_question: str = Field(min_length=1)
    disposition: PrincipleDisposition
    required_shared_objects: list[str]
    required_domain_views: list[DomainViewId]
    feature_ids: list[str]
    decision_table_ids: list[str]
    row_ids: list[str]
    rule_group_ids: list[str]
    fixture_ids: list[str]
    feature_proof_refs: list[str]
    materialization_gate: MaterializationGate | None = None
    release_exclusion: ReleaseExclusion | None = None
    principle_coverage: PrincipleCoverage
    gap_reason: str | None
    owner: str = Field(min_length=1)
    version: int = Field(ge=1)
    reviewed_at: datetime | None

    @model_validator(mode="after")
    def _ledger_entry_contract(self) -> "PrincipleLedgerEntry":
        if self.theory_quote_ref.anchor_id != self.theory_anchor_ref.anchor_id:
            raise ValueError("theory quote and anchor ids must match")
        if self.theory_quote_ref.source_id != self.theory_anchor_ref.source_id:
            raise ValueError("theory quote and anchor source ids must match")
        for values, label in (
            (self.feature_ids, "feature_ids"),
            (self.decision_table_ids, "decision_table_ids"),
            (self.row_ids, "row_ids"),
            (self.rule_group_ids, "rule_group_ids"),
            (self.fixture_ids, "fixture_ids"),
            (self.feature_proof_refs, "feature_proof_refs"),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"{label} must be unique")
        if self.principle_coverage == PrincipleCoverage.GAP and not self.gap_reason:
            raise ValueError("gap principle coverage requires gap_reason")
        if self.theory_anchor_ref.status != QuoteStatus.VERIFIED:
            raise ValueError("principle anchor must be verified")
        if self.theory_quote_ref.status != QuoteStatus.VERIFIED:
            raise ValueError("principle quote must be verified")
        if self.materialization_gate is not None and self.release_exclusion is not None:
            raise ValueError("principle cannot have both materialization and release exclusion")
        if self.disposition == PrincipleDisposition.FEATURE:
            for values, label in (
                (self.feature_ids, "feature_ids"),
                (self.decision_table_ids, "decision_table_ids"),
                (self.row_ids, "row_ids"),
                (self.rule_group_ids, "rule_group_ids"),
                (self.fixture_ids, "fixture_ids"),
            ):
                if not values:
                    raise ValueError(f"feature principles require {label}")
            if self.principle_coverage == PrincipleCoverage.COVERED:
                if self.materialization_gate is None or self.materialization_gate.status != "verified":
                    raise ValueError("covered principles require a verified materialization gate")
            if self.principle_coverage == PrincipleCoverage.PARTIAL:
                if self.release_exclusion is None or self.release_exclusion.status != "verified":
                    raise ValueError("partial feature principles require a verified release exclusion")
                if not self.gap_reason:
                    raise ValueError("partial feature principles require gap_reason")
        elif self.disposition == PrincipleDisposition.NOT_ASSESSABLE:
            for values, label in (
                (self.feature_ids, "feature_ids"),
                (self.decision_table_ids, "decision_table_ids"),
                (self.row_ids, "row_ids"),
                (self.rule_group_ids, "rule_group_ids"),
                (self.fixture_ids, "fixture_ids"),
                (self.feature_proof_refs, "feature_proof_refs"),
            ):
                if values:
                    raise ValueError(f"not-assessable principles cannot bind {label}")
            if self.principle_coverage != PrincipleCoverage.NOT_ASSESSABLE:
                raise ValueError("not-assessable disposition requires not_assessable coverage")
            if not self.gap_reason:
                raise ValueError("not-assessable principles require gap_reason")
            if self.materialization_gate is not None or self.release_exclusion is not None:
                raise ValueError("not-assessable principles cannot have runtime evidence gates")
        return self


class PrincipleLedger(V6Model):
    schema_version: str
    ledger_id: str = Field(min_length=1)
    source_revision_sha: str = Field(pattern=r"^[0-9a-f]{40}$")
    source_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    entries: list[PrincipleLedgerEntry] = Field(min_length=1)

    @model_validator(mode="after")
    def _ledger_identity(self) -> "PrincipleLedger":
        if self.schema_version != "pol2-v6-principle-ledger-v1":
            raise ValueError("unsupported principle ledger schema version")
        ids = [entry.principle_id for entry in self.entries]
        if len(ids) != len(set(ids)):
            raise ValueError("principle ids must be unique")
        return self


class FeatureBundleIssue(V6Model):
    code: str
    message: str
    feature_id: str | None = None
    row_id: str | None = None


class FeatureBundleReport(V6Model):
    ok: bool
    issues: list[FeatureBundleIssue]
    manifest_count: int
    decision_table_count: int
    principle_count: int = 0
    bundle_digest: str


class FeatureBundle(V6Model):
    manifests: list[FeatureManifest]
    decision_tables: list[DecisionTable]
    principles: list[PrincipleLedgerEntry] = Field(default_factory=list)
    bundle_digest: str


class FeatureClosureIssue(V6Model):
    code: str
    message: str
    feature_id: str | None = None
    fact_id: str | None = None
    rule_id: str | None = None


class FeatureClosureReport(V6Model):
    ok: bool
    issues: list[FeatureClosureIssue]
    consumed_fact_count: int
    projection_rule_count: int
    closure_digest: str


def _load_yaml_model(path: str | Path) -> dict[str, Any]:
    return _load_yaml(Path(path))


def _load_schema_first(
    path: str | Path,
    schema_path: Path,
    model_type: type[V6Model],
) -> Any:
    payload = _load_yaml_model(path)
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(payload),
        key=lambda error: tuple(str(item) for item in error.absolute_path),
    )
    if errors:
        details = "; ".join(
            f"{list(error.absolute_path)}: {error.message}" for error in errors
        )
        raise ValueError(f"JSON Schema validation failed: {details}")
    return model_type.model_validate(payload)


def load_feature_manifest(path: str | Path) -> FeatureManifest:
    resolved = Path(path)
    return _load_feature_manifest_cached(
        str(resolved.resolve()),
        resolved.stat().st_mtime_ns,
    )


@lru_cache(maxsize=256)
def _load_feature_manifest_cached(path: str, _mtime_ns: int) -> FeatureManifest:
    return _load_schema_first(path, MANIFEST_SCHEMA, FeatureManifest)


def load_feature_input_contract(path: str | Path) -> FeatureInputContract:
    return _load_schema_first(
        path, INPUT_CONTRACT_SCHEMA, FeatureInputContract
    )


def load_decision_table(path: str | Path) -> DecisionTable:
    resolved = Path(path)
    return _load_decision_table_cached(
        str(resolved.resolve()),
        resolved.stat().st_mtime_ns,
    )


@lru_cache(maxsize=256)
def _load_decision_table_cached(path: str, _mtime_ns: int) -> DecisionTable:
    return _load_schema_first(path, DECISION_TABLE_SCHEMA, DecisionTable)


def load_principle_ledger(path: str | Path) -> PrincipleLedger:
    return _load_schema_first(path, PRINCIPLE_LEDGER_SCHEMA, PrincipleLedger)


def feature_bundle_digest(
    manifests: Sequence[FeatureManifest],
    decision_tables: Sequence[DecisionTable],
    principles: Sequence[PrincipleLedgerEntry] = (),
) -> str:
    manifest_payload = sorted(
        (manifest.model_dump(mode="json") for manifest in manifests),
        key=lambda item: item["feature_id"],
    )
    table_payload = sorted(
        (table.model_dump(mode="json") for table in decision_tables),
        key=lambda item: item["decision_table_id"],
    )
    principle_payload = sorted(
        (
            principle.model_dump(
                mode="json",
                exclude={"feature_proof_refs", "materialization_gate"},
            )
            for principle in principles
        ),
        key=lambda item: item["principle_id"],
    )
    return canonical_hash(
        {
            "schema_version": "pol2-feature-bundle-v1",
            "manifests": manifest_payload,
            "decision_tables": table_payload,
            "principles": principle_payload,
        }
    )


def _fact_entries_by_id(dictionary: FactDictionary) -> dict[str, FactDictionaryEntry]:
    entries: dict[str, FactDictionaryEntry] = {}
    for entry in dictionary.entries:
        entries[entry.fact_id] = entry
        entries[entry.selector] = entry
    return entries


def validate_feature_bundle(
    manifests: Sequence[FeatureManifest],
    decision_tables: Sequence[DecisionTable],
    fact_dictionary: FactDictionary | None = None,
    principles: Sequence[PrincipleLedgerEntry] | None = None,
) -> FeatureBundleReport:
    dictionary = fact_dictionary or load_fact_dictionary()
    theory_catalog = load_contract_bundle().theory_catalog
    theory_anchors = {
        anchor.source_id: anchor for anchor in theory_catalog.anchors
    }
    not_assessable_sources = {
        entry["source_id"]: entry for entry in theory_catalog.not_assessable
    }
    facts_by_id = _fact_entries_by_id(dictionary)
    issues: list[FeatureBundleIssue] = []
    manifest_by_id: dict[str, FeatureManifest] = {}
    contract_owner: dict[str, str] = {}
    table_by_id: dict[str, DecisionTable] = {}
    all_row_ids: set[str] = set()
    principle_by_id: dict[str, PrincipleLedgerEntry] = {}

    for manifest in manifests:
        if manifest.feature_id in manifest_by_id:
            issues.append(
                FeatureBundleIssue(
                    code="duplicate_feature_id",
                    message="feature manifest id is duplicated",
                    feature_id=manifest.feature_id,
                )
            )
        manifest_by_id[manifest.feature_id] = manifest
        for contract in manifest.required_fact_sets:
            if contract.fact_set_id in contract_owner:
                issues.append(
                    FeatureBundleIssue(
                        code="duplicate_contract_id",
                        message="feature input contract id is duplicated",
                        feature_id=contract.feature_id,
                    )
                )
            contract_owner[contract.fact_set_id] = contract.feature_id
            for fact in contract.facts:
                if fact.source_layer == "feature_outcome":
                    issues.append(
                        FeatureBundleIssue(
                            code="feature_outcome_input_forbidden",
                            message="feature outcomes must be declared as dependencies",
                            feature_id=manifest.feature_id,
                        )
                    )
                entry = facts_by_id.get(fact.selector)
                if entry is None:
                    issues.append(
                        FeatureBundleIssue(
                            code="selector_not_in_fact_dictionary",
                            message=f"selector is not registered: {fact.selector}",
                            feature_id=manifest.feature_id,
                        )
                    )
                    continue
                if fact.type != entry.type or fact.cardinality != entry.cardinality:
                    issues.append(
                        FeatureBundleIssue(
                            code="contract_type_mismatch",
                            message=f"contract type/cardinality differs for {fact.selector}",
                            feature_id=manifest.feature_id,
                        )
                    )
                if fact.source_layer != entry.source_layer:
                    issues.append(
                        FeatureBundleIssue(
                            code="contract_source_layer_mismatch",
                            message=f"source layer differs for {fact.selector}",
                            feature_id=manifest.feature_id,
                        )
                    )
        for anchor in manifest.theory_source_refs:
            catalog_anchor = theory_anchors.get(anchor.source_id)
            if catalog_anchor is None:
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_theory_source",
                        message=f"theory source is absent from catalog: {anchor.source_id}",
                        feature_id=manifest.feature_id,
                    )
                )
            elif (
                catalog_anchor.stable_anchor != anchor.stable_anchor
                or catalog_anchor.status != anchor.status
            ):
                issues.append(
                    FeatureBundleIssue(
                        code="theory_anchor_mismatch",
                        message=f"thesis anchor does not match catalog: {anchor.anchor_id}",
                        feature_id=manifest.feature_id,
                    )
                )

    for table in decision_tables:
        if table.decision_table_id in table_by_id:
            issues.append(
                FeatureBundleIssue(
                    code="duplicate_decision_table_id",
                    message="decision table id is duplicated",
                    feature_id=table.feature_id,
                )
            )
        table_by_id[table.decision_table_id] = table
        for row in table.rows:
            if row.row_id in all_row_ids:
                issues.append(
                    FeatureBundleIssue(
                        code="duplicate_row_id",
                        message="decision row id is globally duplicated",
                        feature_id=table.feature_id,
                        row_id=row.row_id,
                    )
                )
            all_row_ids.add(row.row_id)

    dependency_map = {
        manifest.feature_id: {dependency.feature_id for dependency in manifest.feature_dependencies}
        for manifest in manifests
    }
    for manifest in manifests:
        for dependency in manifest.feature_dependencies:
            if dependency.feature_id not in manifest_by_id:
                issues.append(
                    FeatureBundleIssue(
                        code="missing_feature_dependency",
                        message=f"dependency not loaded: {dependency.feature_id}",
                        feature_id=manifest.feature_id,
                    )
                )
        table = table_by_id.get(manifest.decision_table_id)
        if table is None:
            issues.append(
                FeatureBundleIssue(
                    code="missing_decision_table",
                    message=f"decision table not loaded: {manifest.decision_table_id}",
                    feature_id=manifest.feature_id,
                )
            )
            continue
        if table.feature_id != manifest.feature_id:
            issues.append(
                FeatureBundleIssue(
                    code="decision_table_feature_mismatch",
                    message="decision table feature does not match manifest",
                    feature_id=manifest.feature_id,
                )
            )
        table_row_ids = {row.row_id for row in table.rows}
        if table_row_ids != set(manifest.row_ids):
            issues.append(
                FeatureBundleIssue(
                    code="decision_row_set_mismatch",
                    message="decision table row ids do not match manifest",
                    feature_id=manifest.feature_id,
                )
            )
        contract_ids = {contract.fact_set_id for contract in manifest.required_fact_sets}
        if table.input_contract_id not in contract_ids:
            issues.append(
                FeatureBundleIssue(
                    code="unknown_input_contract",
                    message="decision table input contract is not in manifest",
                    feature_id=manifest.feature_id,
                )
            )
        contract_fact_selectors = {
            fact.selector
            for contract in manifest.required_fact_sets
            for fact in contract.facts
        }
        if not set(table.input_dimension_refs).issubset(contract_fact_selectors):
            issues.append(
                FeatureBundleIssue(
                    code="dangling_input_dimension_ref",
                    message="decision table input dimension is absent from contracts",
                    feature_id=manifest.feature_id,
                )
            )
        theory_anchor_ids = {
            anchor.anchor_id for anchor in manifest.theory_source_refs
        }
        for row in table.rows:
            if not set(row.required_fact_set_refs).issubset(contract_ids):
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_required_fact_set_ref",
                        message="decision row references an unknown fact set",
                        feature_id=manifest.feature_id,
                        row_id=row.row_id,
                    )
                )
            if not set(row.theory_refs).issubset(theory_anchor_ids):
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_theory_ref",
                        message="decision row references an unknown theory anchor",
                        feature_id=manifest.feature_id,
                        row_id=row.row_id,
                    )
                )
            if not set(row.fixture_refs).issubset(set(manifest.fixture_ids)):
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_fixture_ref",
                        message="decision row references a fixture absent from manifest",
                        feature_id=manifest.feature_id,
                        row_id=row.row_id,
                    )
                )
        if (
            table.evaluation_scope_kind != manifest.evaluation_scope_kind
            or table.evaluation_scope_id_selector != manifest.evaluation_scope_id_selector
            or table.aggregate_to != manifest.aggregate_to
            or table.intra_scope_conflict_policy != manifest.intra_scope_conflict_policy
            or table.cross_scope_aggregation_mode != manifest.cross_scope_aggregation_mode
            or table.empty_set_policy != manifest.empty_set_policy
        ):
            issues.append(
                FeatureBundleIssue(
                    code="decision_table_scope_mismatch",
                    message="decision table scope or aggregation differs from manifest",
                    feature_id=manifest.feature_id,
                )
            )
        row_group_ids = {
            group for row in table.rows for group in row.rule_group_ids
        }
        if not row_group_ids.issubset(set(manifest.rule_group_ids)):
            issues.append(
                FeatureBundleIssue(
                    code="unknown_rule_group",
                    message="decision row uses a rule group absent from manifest",
                    feature_id=manifest.feature_id,
                )
            )

    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(feature_id: str) -> bool:
        if feature_id in visited:
            return True
        if feature_id in visiting:
            return False
        visiting.add(feature_id)
        for dependency in dependency_map.get(feature_id, set()):
            if not visit(dependency):
                return False
        visiting.remove(feature_id)
        visited.add(feature_id)
        return True

    if not all(visit(feature_id) for feature_id in dependency_map):
        issues.append(
            FeatureBundleIssue(
                code="feature_dependency_cycle",
                message="feature dependency graph contains a cycle",
            )
        )

    violent = manifest_by_id.get("ATOM-VIOLENT-HARM")
    if violent is not None:
        same_event = [
            dependency
            for dependency in violent.feature_dependencies
            if dependency.feature_id == "ATOM-HARM-OCCURRED"
        ]
        if len(same_event) != 1 or (
            same_event[0].dependency_scope != DependencyScope.SAME_EVENT
            or same_event[0].dependency_scope_id_selector != "event_id"
        ):
            issues.append(
                FeatureBundleIssue(
                    code="violent_dependency_scope_invalid",
                    message="VIOLENT_HARM must depend on HARM_OCCURRED with same_event/event_id",
                    feature_id=violent.feature_id,
                )
            )
    honesty = manifest_by_id.get("ATOM-HONESTY")
    if honesty is not None and any(
        dependency.feature_id == "ATOM-DECEPTION"
        for dependency in honesty.feature_dependencies
    ):
        issues.append(
            FeatureBundleIssue(
                code="honesty_deception_inverse_forbidden",
                message="HONESTY and DECEPTION are overlap, not inverse dependencies",
                feature_id=honesty.feature_id,
            )
        )

    manifest_principle_refs: set[str] = set()
    for manifest in manifests:
        manifest_principle_refs.update(manifest.principle_coverage_refs)
    if principles is None:
        if manifest_principle_refs:
            issues.append(
                FeatureBundleIssue(
                    code="missing_principle_ledger",
                    message="manifests declare principle refs but no ledger was loaded",
                )
            )
    else:
        for principle in principles:
            if principle.principle_id in principle_by_id:
                issues.append(
                    FeatureBundleIssue(
                        code="duplicate_principle_id",
                        message="principle ledger id is duplicated",
                    )
                )
            principle_by_id[principle.principle_id] = principle
        feature_principles = [
            principle
            for principle in principles
            if principle.disposition == PrincipleDisposition.FEATURE
        ]
        for manifest in manifests:
            for principle_id in manifest.principle_coverage_refs:
                if principle_id not in principle_by_id:
                    issues.append(
                        FeatureBundleIssue(
                            code="dangling_principle_ref",
                            message=f"manifest references unknown principle: {principle_id}",
                            feature_id=manifest.feature_id,
                        )
                    )
                    continue
                principle = principle_by_id[principle_id]
                if manifest.feature_id not in principle.feature_ids:
                    issues.append(
                        FeatureBundleIssue(
                            code="principle_feature_backref_mismatch",
                            message="principle does not reference the owning feature",
                            feature_id=manifest.feature_id,
                        )
                    )
                if set(principle.decision_table_ids) != {
                    manifest.decision_table_id
                }:
                    issues.append(
                        FeatureBundleIssue(
                            code="principle_table_backref_mismatch",
                            message="principle decision-table refs do not match manifest",
                            feature_id=manifest.feature_id,
                        )
                    )
                if set(principle.row_ids) != set(manifest.row_ids):
                    issues.append(
                        FeatureBundleIssue(
                            code="principle_row_backref_mismatch",
                            message="principle row refs do not exactly match manifest",
                            feature_id=manifest.feature_id,
                        )
                    )
                if set(principle.rule_group_ids) != set(manifest.rule_group_ids):
                    issues.append(
                        FeatureBundleIssue(
                            code="principle_rule_group_backref_mismatch",
                            message="principle rule-group refs do not exactly match manifest",
                            feature_id=manifest.feature_id,
                        )
                    )
                if set(principle.fixture_ids) != set(manifest.fixture_ids):
                    issues.append(
                        FeatureBundleIssue(
                            code="principle_fixture_backref_mismatch",
                            message="principle fixture refs do not exactly match manifest",
                            feature_id=manifest.feature_id,
                        )
                    )
                manifest_anchor_refs = {
                    (anchor.anchor_id, anchor.source_id)
                    for anchor in manifest.theory_source_refs
                }
                if (
                    principle.theory_anchor_ref.anchor_id,
                    principle.theory_anchor_ref.source_id,
                ) not in manifest_anchor_refs:
                    issues.append(
                        FeatureBundleIssue(
                            code="principle_theory_anchor_backref_mismatch",
                            message="principle theory anchor is absent from manifest",
                            feature_id=manifest.feature_id,
                        )
                    )
                manifest_quote_refs = {
                    (quote.quote_ref_id, quote.anchor_id, quote.source_id)
                    for quote in manifest.theory_quote_refs
                }
                if (
                    principle.theory_quote_ref.quote_ref_id,
                    principle.theory_quote_ref.anchor_id,
                    principle.theory_quote_ref.source_id,
                ) not in manifest_quote_refs:
                    issues.append(
                        FeatureBundleIssue(
                            code="principle_theory_quote_backref_mismatch",
                            message="principle theory quote is absent from manifest",
                            feature_id=manifest.feature_id,
                        )
                    )
        for principle in feature_principles:
            if principle.principle_id not in manifest_principle_refs:
                issues.append(
                    FeatureBundleIssue(
                        code="orphan_principle",
                        message="principle is not referenced by any manifest",
                    )
                )
            referenced_manifests = [
                manifest_by_id[feature_id]
                for feature_id in principle.feature_ids
                if feature_id in manifest_by_id
            ]
            if len(referenced_manifests) != len(principle.feature_ids):
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_principle_feature_ref",
                        message="principle references an unknown feature",
                    )
                )
            referenced_tables = [
                table_by_id[table_id]
                for table_id in principle.decision_table_ids
                if table_id in table_by_id
            ]
            if len(referenced_tables) != len(principle.decision_table_ids):
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_principle_table_ref",
                        message="principle references an unknown decision table",
                    )
                )
            table_row_ids = {
                row.row_id for table in referenced_tables for row in table.rows
            }
            if not set(principle.row_ids).issubset(table_row_ids):
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_principle_row_ref",
                        message="principle references an unknown decision row",
                    )
                )
            manifest_groups = {
                group
                for manifest in referenced_manifests
                for group in manifest.rule_group_ids
            }
            if not set(principle.rule_group_ids).issubset(manifest_groups):
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_principle_rule_group_ref",
                        message="principle references an unknown rule group",
                    )
                )
            manifest_fixture_ids = {
                fixture
                for manifest in referenced_manifests
                for fixture in manifest.fixture_ids
            }
            if set(principle.fixture_ids) != manifest_fixture_ids:
                issues.append(
                    FeatureBundleIssue(
                        code="principle_fixture_ref_mismatch",
                        message="principle fixture refs do not match manifests",
                    )
                )
            exclusion_proof_refs = (
                [
                    "release-exclusion:"
                    + principle.release_exclusion.exclusion_id
                ]
                if principle.release_exclusion is not None
                else []
            )
            registered_proof_refs = (
                set(principle.materialization_gate.feature_proof_refs)
                if principle.materialization_gate is not None
                else set(exclusion_proof_refs)
            )
            if (
                principle.feature_proof_refs
                and set(principle.feature_proof_refs) != registered_proof_refs
            ):
                issues.append(
                    FeatureBundleIssue(
                        code="unregistered_feature_proof_ref",
                        message="feature proof refs must be registered by the materialization gate",
                    )
                )
            anchors = {
                anchor.anchor_id: anchor
                for manifest in referenced_manifests
                for anchor in manifest.theory_source_refs
            }
            quote_refs = {
                quote.quote_ref_id: quote
                for manifest in referenced_manifests
                for quote in manifest.theory_quote_refs
            }
            if principle.theory_anchor_ref.anchor_id not in anchors:
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_theory_anchor_ref",
                        message="principle references an unknown theory anchor",
                    )
                )
            if principle.theory_quote_ref.quote_ref_id not in quote_refs:
                issues.append(
                    FeatureBundleIssue(
                        code="dangling_theory_quote_ref",
                        message="principle references an unknown theory quote",
                    )
                )
            catalog_anchor = theory_anchors.get(
                principle.theory_anchor_ref.source_id
            )
            if catalog_anchor is None or (
                catalog_anchor.chapter_path != principle.source_path
                or theory_catalog.source_document.get("revision")
                != principle.source_version
            ):
                issues.append(
                    FeatureBundleIssue(
                        code="principle_source_path_mismatch",
                        message="principle source path/version differs from theory catalog",
                    )
                )
            if catalog_anchor is not None and (
                principle.theory_quote_ref.quote_sha256
                != catalog_anchor.quote_sha256
                or principle.theory_anchor_ref.status != QuoteStatus.VERIFIED
                or principle.theory_quote_ref.status != QuoteStatus.VERIFIED
            ):
                issues.append(
                    FeatureBundleIssue(
                        code="principle_quote_hash_mismatch",
                        message="principle quote/hash does not match the verified catalog",
                    )
                )
            if principle.materialization_gate is not None:
                gate = principle.materialization_gate
                paths = {
                    "manifest_sha256": ROOT
                    / f"rules/v6/manifests/atom-{principle.feature_ids[0].removeprefix('ATOM-').lower()}.yaml",
                    "table_sha256": ROOT
                    / f"rules/v6/tables/dt-{principle.feature_ids[0].removeprefix('ATOM-').lower()}-v1.yaml",
                    "rule_group_sha256": ROOT
                    / f"rules/v6/rule_groups/{principle.feature_ids[0].removeprefix('ATOM-').lower()}.yaml",
                    "fixture_sha256": ROOT / gate.fixture_path,
                }
                for digest_field, path in paths.items():
                    actual = (
                        hashlib.sha256(path.read_bytes()).hexdigest()
                        if path.is_file()
                        else None
                    )
                    if actual != getattr(gate, digest_field):
                        issues.append(
                            FeatureBundleIssue(
                                code="principle_materialization_digest_mismatch",
                                message=f"materialization digest differs: {path}",
                                feature_id=principle.feature_ids[0],
                            )
                        )
                verifier = ROOT / gate.verifier_path
                if not is_packaged_runtime() and not verifier.is_file():
                    issues.append(
                        FeatureBundleIssue(
                            code="principle_materialization_verifier_missing",
                            message="materialization verifier path does not exist",
                            feature_id=principle.feature_ids[0],
                        )
                    )
            if principle.release_exclusion is not None:
                for ref in principle.release_exclusion.evidence_refs:
                    if not (ROOT / ref).is_file():
                        issues.append(
                            FeatureBundleIssue(
                                code="release_exclusion_evidence_missing",
                                message=f"release exclusion evidence is missing: {ref}",
                                feature_id=principle.feature_ids[0],
                            )
                        )
        for principle in principles:
            if principle.disposition != PrincipleDisposition.NOT_ASSESSABLE:
                continue
            source = not_assessable_sources.get(
                principle.theory_anchor_ref.source_id
            )
            if source is None:
                issues.append(
                    FeatureBundleIssue(
                        code="not_assessable_source_missing",
                        message="not-assessable principle is absent from the theory catalog",
                    )
                )
                continue
            if (
                principle.theory_quote_ref.quote_sha256
                != source.get("quote_sha256")
                or principle.theory_anchor_ref.status != QuoteStatus.VERIFIED
                or principle.theory_quote_ref.status != QuoteStatus.VERIFIED
            ):
                issues.append(
                    FeatureBundleIssue(
                        code="not_assessable_quote_hash_mismatch",
                        message="not-assessable quote/hash differs from the theory catalog",
                    )
                )

    return FeatureBundleReport(
        ok=not issues,
        issues=issues,
        manifest_count=len(manifests),
        decision_table_count=len(decision_tables),
        principle_count=len(principles or ()),
        bundle_digest=feature_bundle_digest(
            manifests,
            decision_tables,
            principles or (),
        ),
    )


def validate_feature_closure(
    manifests: Sequence[FeatureManifest],
    fact_dictionary: FactDictionary,
    projection_registry: ProjectionRegistry,
    view_field_contract: Any | None = None,
) -> FeatureClosureReport:
    issues: list[FeatureClosureIssue] = []
    facts_by_id: dict[str, FactDictionaryEntry] = {}
    for entry in fact_dictionary.entries:
        facts_by_id[entry.fact_id] = entry
        facts_by_id[entry.selector] = entry
    schema_bundle = load_fact_schema_bundle()
    rules_by_field = {
        rule.field_path: rule
        for view in projection_registry.views
        for rule in view.field_rules
    }
    consumed_fields: set[str] = set()
    consumed_fact_ids: set[str] = set()

    for manifest in manifests:
        for contract in manifest.required_fact_sets:
            for fact in contract.facts:
                entry = facts_by_id.get(fact.selector)
                if entry is None:
                    issues.append(
                        FeatureClosureIssue(
                            code="closure_missing_fact",
                            message=f"fact is absent from dictionary: {fact.selector}",
                            feature_id=manifest.feature_id,
                            fact_id=fact.selector,
                        )
                    )
                    continue
                consumed_fact_ids.add(entry.fact_id)
                if entry.source_layer == "feature_outcome":
                    issues.append(
                        FeatureClosureIssue(
                            code="closure_feature_outcome_fact_forbidden",
                            message="feature outcomes are dependency-only",
                            feature_id=manifest.feature_id,
                            fact_id=entry.fact_id,
                        )
                    )
                parsed = parse_selector(entry.selector)
                subject_type = selector_subject_type(parsed)
                if entry.source_layer == "domain_view":
                    if not parsed.tokens:
                        issues.append(
                            FeatureClosureIssue(
                                code="closure_invalid_domain_view_selector",
                                message="domain view selector has no field token",
                                feature_id=manifest.feature_id,
                                fact_id=entry.fact_id,
                            )
                        )
                        continue
                    field_path = f"{subject_type}.{parsed.tokens[0]}"
                    rule = rules_by_field.get(field_path)
                    if rule is None:
                        issues.append(
                            FeatureClosureIssue(
                                code="closure_missing_projection_rule",
                                message=f"domain fact has no projection rule: {field_path}",
                                feature_id=manifest.feature_id,
                                fact_id=entry.fact_id,
                            )
                        )
                        continue
                    consumed_fields.add(field_path)
                    for selector in rule.source_selectors:
                        if not selector_exists_in_schema(
                            selector, schema_bundle.schemas
                        ):
                            issues.append(
                                FeatureClosureIssue(
                                    code="closure_projection_source_unresolved",
                                    message=f"projection source is absent from schemas: {selector}",
                                    feature_id=manifest.feature_id,
                                    fact_id=entry.fact_id,
                                    rule_id=rule.rule_id,
                                )
                            )
                elif not selector_exists_in_schema(
                    entry.selector, schema_bundle.schemas
                ):
                    issues.append(
                        FeatureClosureIssue(
                            code="closure_shared_source_unresolved",
                            message=f"shared fact does not resolve to schema: {entry.selector}",
                            feature_id=manifest.feature_id,
                            fact_id=entry.fact_id,
                        )
                    )

    if view_field_contract is None:
        from .contract_validator import load_view_field_consumers

        view_field_contract = load_view_field_consumers()
    infrastructure_fields = {
        field.field_path
        for field in view_field_contract.fields
        if field.classification == "infrastructure"
    }
    feature_owned_fields = {
        field.field_path
        for field in view_field_contract.fields
        if field.classification == "feature"
    }
    enabled_field_paths = set(rules_by_field)
    for field_path in sorted(enabled_field_paths):
        if field_path in infrastructure_fields:
            continue
        if field_path in feature_owned_fields and field_path not in consumed_fields:
            issues.append(
                FeatureClosureIssue(
                    code="closure_feature_owned_field_unconsumed",
                    message="feature-owned projection field is absent from all contracts",
                    rule_id=rules_by_field[field_path].rule_id,
                )
            )
            continue
        if field_path in consumed_fields:
            continue
        rule = rules_by_field[field_path]
        issues.append(
            FeatureClosureIssue(
                code="closure_orphan_projection_rule",
                message="projection field has no feature or infrastructure consumer",
                rule_id=rule.rule_id,
            )
        )

    violent = next(
        (manifest for manifest in manifests if manifest.feature_id == "ATOM-VIOLENT-HARM"),
        None,
    )
    if violent is not None:
        harm_dependencies = [
            dependency
            for dependency in violent.feature_dependencies
            if dependency.feature_id == "ATOM-HARM-OCCURRED"
        ]
        if len(harm_dependencies) != 1 or (
            harm_dependencies[0].dependency_scope != DependencyScope.SAME_EVENT
            or harm_dependencies[0].dependency_scope_id_selector != "event_id"
        ):
            issues.append(
                FeatureClosureIssue(
                    code="closure_violent_harm_dependency_invalid",
                    message="VIOLENT_HARM must depend on HARM_OCCURRED via same_event/event_id",
                    feature_id=violent.feature_id,
                )
            )

    return FeatureClosureReport(
        ok=not issues,
        issues=issues,
        consumed_fact_count=len(consumed_fact_ids),
        projection_rule_count=len(enabled_field_paths),
        closure_digest=canonical_hash(
            {
                "features": sorted(manifest.feature_id for manifest in manifests),
                "fact_ids": sorted(consumed_fact_ids),
                "projection_fields": sorted(consumed_fields),
                "infrastructure_fields": sorted(infrastructure_fields),
            }
        ),
    )


def load_feature_bundle(
    manifest_paths: Sequence[str | Path] | None = None,
    table_paths: Sequence[str | Path] | None = None,
    *,
    fact_dictionary: FactDictionary | None = None,
    principle_ledger_path: str | Path | None = None,
) -> FeatureBundle:
    resolved_manifest_paths = (
        sorted(MANIFEST_DIR.glob("*.yaml"))
        if manifest_paths is None
        else manifest_paths
    )
    resolved_table_paths = (
        sorted(TABLE_DIR.glob("*.yaml"))
        if table_paths is None
        else table_paths
    )
    manifests = [load_feature_manifest(path) for path in resolved_manifest_paths]
    tables = [load_decision_table(path) for path in resolved_table_paths]
    ledger_path = (
        Path(principle_ledger_path)
        if principle_ledger_path is not None
        else PRINCIPLE_LEDGER_PATH
    )
    ledger = load_principle_ledger(ledger_path) if ledger_path.exists() else None
    principles = ledger.entries if ledger is not None else None
    report = validate_feature_bundle(
        manifests,
        tables,
        fact_dictionary,
        principles,
    )
    if not report.ok:
        details = "; ".join(f"{issue.code}: {issue.message}" for issue in report.issues)
        raise ValueError(f"invalid feature bundle: {details}")
    default_manifest_paths = sorted(MANIFEST_DIR.glob("*.yaml"))
    default_table_paths = sorted(TABLE_DIR.glob("*.yaml"))
    paths_are_default = {
        Path(path).resolve() for path in resolved_manifest_paths
    } == {path.resolve() for path in default_manifest_paths} and {
        Path(path).resolve() for path in resolved_table_paths
    } == {path.resolve() for path in default_table_paths}
    ledger_is_default = ledger_path.resolve() == PRINCIPLE_LEDGER_PATH.resolve()
    if paths_are_default and ledger_is_default:
        from .contract_validator import validate_loaded_default_bundle
        global _VALIDATED_CONTRACT_SIGNATURE
        signature = tuple(
            (str(path), path.stat().st_mtime_ns, path.stat().st_size)
            for path in sorted(
                {
                    *default_manifest_paths,
                    *default_table_paths,
                    *ROOT.joinpath("rules/v6/contracts").glob("*.yaml"),
                    *ROOT.joinpath("rules/v6/feature_contracts").glob("*.yaml"),
                    *ROOT.joinpath("rules/v6/rule_groups").glob("*.yaml"),
                    *ROOT.joinpath("rules/v6/registry").glob("*.yaml"),
                    PRINCIPLE_LEDGER_PATH,
                    ROOT / "rules/v6/type_registry.yaml",
                }
            )
        )
        if signature != _VALIDATED_CONTRACT_SIGNATURE:
            contract_report = validate_loaded_default_bundle(manifests, tables)
            if not contract_report.ok:
                details = "; ".join(
                    f"{issue.code}: {issue.message}"
                    for issue in contract_report.issues
                )
                raise ValueError(f"invalid feature contract bundle: {details}")
            _VALIDATED_CONTRACT_SIGNATURE = signature
    return FeatureBundle(
        manifests=manifests,
        decision_tables=tables,
        principles=principles or [],
        bundle_digest=report.bundle_digest,
    )
