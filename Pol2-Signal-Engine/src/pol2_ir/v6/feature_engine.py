from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from functools import lru_cache
from collections import OrderedDict, defaultdict
from typing import Any, Iterable, Literal, Mapping, Sequence

from pydantic import Field, model_validator

from .contracts import (
    CONTRACT_VERSION,
    DomainViewId,
    EvaluationScopeKind,
    FactNamespace,
    FactRef,
    FeatureState,
    RuntimeCoverage,
    StatusMapping,
    SupportState,
    TableOutcome,
    V6Model,
    canonical_hash,
    deep_freeze_model,
    load_status_mapping,
)
from .atom_specs import load_atom_specs
from .decision_expression import (
    ExpressionResult,
    ExpressionRuntimeContext,
    TruthValue,
    UNKNOWN,
    UnknownValue,
    evaluate_expression,
    is_unknown_value,
    validate_expression_ast,
)
from .generic_atoms import build_generic_scope_facts
from .scope_fact_resolver import (
    ScopeFactResolution,
    overlay_scope_facts,
    resolve_scope_fact_contract,
)
from .fact_dictionary import FactDictionary, FactDictionaryEntry, infer_fact_namespace, load_fact_dictionary
from .feature_manifest import (
    DecisionRow,
    DecisionTable,
    DependencyScope,
    FeatureBundle,
    FeatureDependency,
    FeatureManifest,
    RowType,
)
from .feature_contract import load_all_rule_groups, rule_versions_for_row_ids
from .feature_semantics import (
    apply_condition_runtime,
    condition_edge_state,
    conditional_edge_enabled,
    event_consequence_gaps,
)
from .projection_registry import load_projection_registry, projection_registry_digest
from .observation_contracts import (
    Authorization,
    Claim,
    Condition,
    Consent,
    DefenseContext,
    Event,
    FinalObjectRef,
    InformationWithheldLink,
    ObservationSnapshot,
    Outcome,
    PermissionScope,
    PermissionScopeEvaluation,
    Resource,
)
from .observation_review import (
    CoverageConflictKind,
    CoverageConflictRef,
    CoverageInput,
    CoverageResult,
    ReviewGateSummary,
    ReviewItem,
    ReviewSeverity,
    ReviewStage,
    ReviewStatus,
    SourceFactState,
    SourceFactStateRecord,
    aggregate_review_state,
)


ENGINE_VERSION = "pol2-v6-native-feature-engine-g5-v1"
_VALIDATED_TABLE_AST: set[tuple[str, int]] = set()
SUPPORTED_OUTCOME_MAPPING_REFS = {"OUTCOME-MAPPING-FIXED-V1"}
SUPPORTED_AGGREGATE_TO = {"case"}
SUPPORTED_EMPTY_SET_POLICIES = {"not_applicable", "unknown"}
SUPPORTED_CROSS_SCOPE_MODES = {
    "any_present",
    "all_present",
    "any_violation",
}


class ManifestStatus(StrEnum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    UNKNOWN = "unknown"
    FAILED = "failed"
    NOT_APPLICABLE = "not_applicable"
    NOT_COVERED = "not_covered"


@lru_cache(maxsize=1)
def _current_projection_registry_digest() -> str:
    return projection_registry_digest(load_projection_registry())


@lru_cache(maxsize=1)
def _rule_group_documents():
    return {
        document.feature_id: document
        for document in load_all_rule_groups()
    }


def _rule_versions(feature_id: str, row_ids: Sequence[str]) -> list[int]:
    if not row_ids:
        return []
    document = _rule_group_documents().get(feature_id)
    if document is None:
        raise ValueError(f"rule groups are missing for {feature_id}")
    return rule_versions_for_row_ids(document, row_ids)


def _unique(values: Sequence[str]) -> list[str]:
    result: list[str] = []
    for value in values:
        if value and value not in result:
            result.append(value)
    return result


def _boolean_or_unknown(value: bool | None) -> bool | str:
    if value is None:
        return UNKNOWN
    return bool(value)


def _known_text(value: Any) -> str | None:
    if is_unknown_value(value):
        return None
    return str(value).casefold()


def _evidence_ids(*values: Sequence[str]) -> list[str]:
    return _unique([item for group in values for item in group])


def _validate_decision_window(snapshot: ObservationSnapshot) -> None:
    if snapshot.decision_context.evidence_cutoff > snapshot.decision_context.decision_time:
        raise ValueError("evidence_cutoff must not be later than decision_time")


def _validate_table_runtime_semantics(table: DecisionTable) -> None:
    if str(table.intra_scope_conflict_policy) != "fixed-v1":
        raise ValueError(
            "unsupported intra_scope_conflict_policy "
            f"{table.intra_scope_conflict_policy!r} for {table.decision_table_id}"
        )
    if str(table.aggregate_to) not in SUPPORTED_AGGREGATE_TO:
        raise ValueError(
            "unsupported aggregate_to "
            f"{table.aggregate_to!r} for {table.decision_table_id}; "
            "document_set aggregation is not implemented"
        )
    if str(table.empty_set_policy) not in SUPPORTED_EMPTY_SET_POLICIES:
        raise ValueError(
            "unsupported empty_set_policy "
            f"{table.empty_set_policy!r} for {table.decision_table_id}"
        )
    if str(table.cross_scope_aggregation_mode) not in SUPPORTED_CROSS_SCOPE_MODES:
        raise ValueError(
            "unsupported cross_scope_aggregation_mode "
            f"{table.cross_scope_aggregation_mode!r} for {table.decision_table_id}"
        )
    if str(table.default_in_domain) != "unknown":
        raise ValueError(
            "unsupported default_in_domain "
            f"{table.default_in_domain!r} for {table.decision_table_id}"
        )
    if str(table.default_out_of_domain) != "not_covered":
        raise ValueError(
            "unsupported default_out_of_domain "
            f"{table.default_out_of_domain!r} for {table.decision_table_id}"
        )
    if table.outcome_mapping_ref not in SUPPORTED_OUTCOME_MAPPING_REFS:
        raise ValueError(
            "unsupported outcome_mapping_ref "
            f"{table.outcome_mapping_ref!r} for {table.decision_table_id}"
        )


def _outcome_mapping(
    table: DecisionTable,
    status_mapping: StatusMapping,
    table_outcome: TableOutcome | str,
):
    if table.outcome_mapping_ref not in SUPPORTED_OUTCOME_MAPPING_REFS:
        raise ValueError(
            f"unsupported outcome_mapping_ref {table.outcome_mapping_ref!r}"
        )
    try:
        return status_mapping.table_outcome_mapping[str(table_outcome)]
    except KeyError as exc:
        raise ValueError(
            f"outcome mapping does not contain {table_outcome!r}"
        ) from exc


def _scope_expression_runtime(
    snapshot: ObservationSnapshot,
    scope: "ScopeFactContext",
) -> ExpressionRuntimeContext:
    return ExpressionRuntimeContext(
        evaluation_scope_kind=str(scope.evaluation_scope_kind),
        evaluation_scope_id=scope.evaluation_scope_id,
        object_ref=scope.object_ref,
        segment_ids=frozenset(scope.segment_ids),
        discourse_relation_ids=frozenset(scope.discourse_relation_ids),
        discourse_relations=tuple(snapshot.discourse_relations),
    )


def _runtime_scope_facts(scope: "ScopeFactContext") -> dict[str, Any]:
    return {
        "__scope__.evaluation_scope_kind": str(scope.evaluation_scope_kind),
        "__scope__.evaluation_scope_id": scope.evaluation_scope_id,
        "__scope__.object_ref": scope.object_ref,
    }


_DOMAIN_VIEW_CACHE: OrderedDict[tuple[str, str, str, str], Any] = OrderedDict()


def _ensure_domain_views(snapshot: ObservationSnapshot) -> ObservationSnapshot:
    """Project the nine domain views before any feature extraction.

    E2E already projects immediately after normalization.  Unit-level feature
    evaluation receives normalized snapshots whose views may still be empty; in
    that case the same formal registry is used here so atoms never read raw
    observation as a silent fallback.
    """

    views = snapshot.derived_domain_views
    containers = [getattr(views, name) for name in type(views).model_fields]
    if any(container.facts for container in containers):
        return snapshot
    cache_key = (
        snapshot.snapshot_id,
        canonical_hash(
            snapshot.model_dump(
                mode="json",
                exclude={
                    "snapshot_id",
                    "fact_graph_fingerprint",
                    "derived_domain_views",
                },
            )
        ),
        snapshot.decision_context.decision_time.isoformat(),
        snapshot.decision_context.evidence_cutoff.isoformat(),
    )
    cached = _DOMAIN_VIEW_CACHE.get(cache_key)
    if cached is not None:
        _DOMAIN_VIEW_CACHE.move_to_end(cache_key)
        return cached
    from .projection_runtime import project_domain_views
    from .observation_normalizer import bind_domain_views

    fact_dictionary, registry = _projection_inputs()
    projected = project_domain_views(
        snapshot,
        fact_dictionary,
        registry,
        snapshot.decision_context,
    )
    bound = bind_domain_views(snapshot, projected)
    _DOMAIN_VIEW_CACHE[cache_key] = bound
    _DOMAIN_VIEW_CACHE.move_to_end(cache_key)
    while len(_DOMAIN_VIEW_CACHE) > 128:
        _DOMAIN_VIEW_CACHE.popitem(last=False)
    return bound


@lru_cache(maxsize=1)
def _projection_inputs():
    from .fact_dictionary import load_fact_dictionary
    from .projection_registry import load_projection_registry

    return load_fact_dictionary(), load_projection_registry()


def _evidence_visibility(
    snapshot: ObservationSnapshot,
) -> tuple[dict[str, Any], set[str], set[str]]:
    cutoff = snapshot.decision_context.evidence_cutoff
    by_id = {item.evidence_id: item for item in snapshot.evidence_index}
    visible = {
        evidence_id
        for evidence_id, evidence in by_id.items()
        if evidence.known_at <= cutoff
    }
    missing_or_future = set(by_id) - visible
    return by_id, visible, missing_or_future


def _visible_refs(
    refs: Sequence[str], visible: set[str], available: set[str]
) -> tuple[list[str], list[str]]:
    visible_refs = [ref for ref in refs if ref in visible]
    invalid_refs = [ref for ref in refs if ref not in available or ref not in visible]
    return visible_refs, invalid_refs


def _helper_evidence(
    paths: Sequence[str], evidence_ids: Sequence[str]
) -> dict[str, tuple[str, ...]]:
    values = tuple(sorted(set(evidence_ids)))
    return {path: values for path in paths}


class ScopeEvidenceManifest(V6Model):
    manifest_id: str = Field(min_length=1)
    eval_id: str = Field(min_length=1)
    feature_id: str = Field(min_length=1)
    evaluation_scope_kind: EvaluationScopeKind
    evaluation_scope_id: str = Field(min_length=1)
    observation_snapshot_id: str = Field(min_length=1)
    segmentation_id: str = Field(min_length=1)
    segment_ids: list[str]
    discourse_relation_ids: list[str]
    evidence_ids: list[str]
    fact_graph_fingerprint: str = Field(min_length=1)
    manifest_fingerprint: str = ""
    primary_segment_ids: list[str] = Field(default_factory=list)
    support_segment_ids: list[str] = Field(default_factory=list)
    context_only_segment_ids: list[str] = Field(default_factory=list)
    fact_refs: list[FactRef] = Field(default_factory=list)
    decision_time: datetime
    evidence_cutoff: datetime
    manifest_status: ManifestStatus = ManifestStatus.COMPLETE
    excluded_future_refs: list[str] = Field(default_factory=list)
    first_visible_at: datetime
    closed_at: datetime
    known_at: datetime
    version: str = "pol2-v6-scope-evidence-manifest-v1"

    @model_validator(mode="after")
    def _scope_manifest_contract(self) -> "ScopeEvidenceManifest":
        if self.evidence_cutoff > self.decision_time:
            raise ValueError("manifest evidence_cutoff must not be later than decision_time")
        if not self.primary_segment_ids:
            raise ValueError("scope evidence manifest requires a primary segment")
        role_groups = (
            set(self.primary_segment_ids),
            set(self.support_segment_ids),
            set(self.context_only_segment_ids),
        )
        if any(
            left & right
            for index, left in enumerate(role_groups)
            for right in role_groups[index + 1 :]
        ):
            raise ValueError("manifest segment roles must be disjoint")
        if set().union(*role_groups) != set(self.segment_ids):
            raise ValueError("manifest segment roles must cover every scope segment")
        if not (self.first_visible_at <= self.known_at <= self.closed_at):
            raise ValueError("manifest visibility times must be first <= known <= closed")
        if self.known_at > self.evidence_cutoff:
            raise ValueError("manifest known_at must be visible by evidence_cutoff")
        if len(self.fact_refs) != len(set(self.fact_refs)):
            raise ValueError("manifest fact_refs must be unique")
        expected = canonical_hash(
            self.model_dump(mode="json", exclude={"manifest_fingerprint"})
        )
        if self.manifest_fingerprint and self.manifest_fingerprint != expected:
            raise ValueError("manifest fingerprint does not cover all fields")
        object.__setattr__(self, "manifest_fingerprint", expected)
        return self

    def verify_fingerprint(self) -> bool:
        return canonical_hash(
            self.model_dump(mode="json", exclude={"manifest_fingerprint"})
        ) == self.manifest_fingerprint


class FeatureSupport(V6Model):
    support_id: str = Field(min_length=1)
    eval_id: str = Field(min_length=1)
    feature_id: str = Field(min_length=1)
    evaluation_scope_kind: EvaluationScopeKind
    evaluation_scope_id: str = Field(min_length=1)
    decision_table_id: str = Field(min_length=1)
    decision_table_version: int = Field(ge=1)
    support_state: SupportState
    table_outcome: TableOutcome
    row_id: str = Field(min_length=1)
    rule_group_ids: list[str] = Field(min_length=1)
    rule_version: int = Field(ge=1)
    fact_refs: list[FactRef]
    helper_fact_refs: list[FactRef]
    evidence_ids: list[str]
    referenced_fact_paths: list[str]
    missing_fact_paths: list[str]
    known_at: datetime
    confidence: float = Field(ge=0.0, le=1.0)
    fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class FeatureScopeOutcome(V6Model):
    scope_outcome_id: str = Field(min_length=1)
    eval_id: str = Field(min_length=1)
    feature_id: str = Field(min_length=1)
    evaluation_scope_kind: EvaluationScopeKind
    evaluation_scope_id: str = Field(min_length=1)
    decision_table_id: str = Field(min_length=1)
    decision_table_version: int = Field(ge=1)
    table_outcome: TableOutcome
    feature_state: FeatureState
    review_required: bool
    conflict_code: str | None
    support_ids: list[str]
    row_ids: list[str]
    runtime_coverage: RuntimeCoverage
    excluded_future_refs: list[str]
    scope_manifest_id: str = Field(min_length=1)
    proof_id: str | None
    known_at: datetime
    outcome_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    coverage_input_id: str | None = None
    coverage_result_id: str | None = None
    review_item_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _scope_review_contract(self) -> "FeatureScopeOutcome":
        if (
            self.table_outcome == TableOutcome.NOT_COVERED
            or self.runtime_coverage == RuntimeCoverage.NOT_COVERED
        ) and not self.review_required:
            raise ValueError("not_covered feature scope outcomes require review")
        if len(self.review_item_ids) != len(set(self.review_item_ids)):
            raise ValueError("feature scope review item ids must be unique")
        return self


class FeatureCaseOutcome(V6Model):
    feature_case_outcome_id: str = Field(min_length=1)
    eval_id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    feature_id: str = Field(min_length=1)
    feature_state: FeatureState
    review_required: bool
    aggregation_mode: str = Field(min_length=1)
    scope_outcome_ids: list[str]
    runtime_coverage: RuntimeCoverage
    excluded_future_refs: list[str]
    proof_id: str | None
    known_at: datetime
    outcome_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _case_review_contract(self) -> "FeatureCaseOutcome":
        if (
            self.runtime_coverage == RuntimeCoverage.NOT_COVERED
            and not self.review_required
        ):
            raise ValueError("not_covered feature case outcomes must require review")
        return self


class FeatureProofFieldRef(V6Model):
    fact_ref: FactRef
    fact_source: Literal["shared", "derived", "view"]
    view_id: DomainViewId | None = None
    field_paths: list[str] = Field(min_length=1)
    field_evidence_paths: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _proof_field_ref_contract(self) -> "FeatureProofFieldRef":
        if self.fact_source == "view" and self.view_id is None:
            raise ValueError("view proof field refs require a view_id")
        if self.fact_source == "shared" and self.view_id is not None:
            raise ValueError("shared proof field refs cannot carry a view_id")
        if len(self.field_paths) != len(set(self.field_paths)):
            raise ValueError("proof field paths must be unique")
        if len(self.evidence_ids) != len(set(self.evidence_ids)):
            raise ValueError("proof field evidence ids must be unique")
        return self


class FeatureProof(V6Model):
    proof_id: str = Field(min_length=1)
    eval_id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    decision_request_id: str = Field(min_length=1)
    feature_id: str = Field(min_length=1)
    feature_manifest_version: int = Field(ge=1)
    evaluation_scope_kind: EvaluationScopeKind
    evaluation_scope_id: str = Field(min_length=1)
    decision_time: datetime
    evidence_cutoff: datetime
    observation_snapshot_id: str = Field(min_length=1)
    segmentation_id: str = Field(min_length=1)
    segmentation_fingerprint: str = Field(min_length=1)
    scope_evidence_manifest_id: str = Field(min_length=1)
    scope_evidence_manifest_fingerprint: str = Field(min_length=1)
    segment_ids: list[str]
    discourse_relation_ids: list[str]
    fact_graph_fingerprint: str = Field(min_length=1)
    view_projection_fingerprints: dict[str, str]
    decision_table_id: str = Field(min_length=1)
    decision_table_version: int = Field(ge=1)
    row_ids: list[str]
    rule_group_ids: list[str]
    rule_versions: list[int]
    fact_refs: list[FactRef]
    view_fact_refs: list[FactRef] = Field(default_factory=list)
    shared_fact_refs: list[FactRef] = Field(default_factory=list)
    field_refs: list[FeatureProofFieldRef] = Field(default_factory=list)
    evidence_ids: list[str]
    required_fact_set_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    support_state: SupportState
    table_outcome: TableOutcome
    feature_state: FeatureState
    review_required: bool
    conflict_code: str | None
    runtime_coverage: RuntimeCoverage
    excluded_future_refs: list[str]
    principle_coverage_refs: list[str]
    engine_version: str = Field(min_length=1)
    proof_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    coverage_result_id: str = Field(min_length=1)
    review_item_ids: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _feature_proof_contract(self) -> "FeatureProof":
        if self.runtime_coverage in {
            RuntimeCoverage.NOT_COVERED,
            RuntimeCoverage.UNKNOWN,
        } and not self.review_item_ids:
            raise ValueError(
                "not_covered or unknown feature proofs require review item ids"
            )
        if self.runtime_coverage == RuntimeCoverage.NOT_COVERED and not self.review_required:
            raise ValueError("not_covered feature proofs must require review")
        if len(self.review_item_ids) != len(set(self.review_item_ids)):
            raise ValueError("feature proof review item ids must be unique")
        view_refs = {
            ref for ref in self.view_fact_refs
            if ref.fact_namespace == FactNamespace.DOMAIN_VIEW
        }
        shared_refs = {
            ref for ref in self.shared_fact_refs
            if ref.fact_namespace != FactNamespace.DOMAIN_VIEW
        }
        if view_refs.intersection(shared_refs):
            raise ValueError("view and shared feature proof refs must be disjoint")
        if not set(self.fact_refs) <= view_refs.union(shared_refs):
            raise ValueError("feature proof fact refs must be partitioned by source")
        return self

    def verify_fingerprint(self) -> bool:
        return canonical_hash(
            self.model_dump(mode="json", exclude={"proof_fingerprint"})
        ) == self.proof_fingerprint


class FeatureCaseProof(V6Model):
    proof_id: str = Field(min_length=1)
    eval_id: str = Field(min_length=1)
    case_id: str = Field(min_length=1)
    decision_request_id: str = Field(min_length=1)
    feature_id: str = Field(min_length=1)
    feature_manifest_version: int = Field(ge=1)
    decision_time: datetime
    evidence_cutoff: datetime
    observation_snapshot_id: str = Field(min_length=1)
    segmentation_id: str = Field(min_length=1)
    scope_proof_ids: list[str]
    aggregation_mode: str = Field(min_length=1)
    scope_outcome_ids: list[str]
    feature_state: FeatureState
    review_required: bool
    runtime_coverage: RuntimeCoverage
    excluded_future_refs: list[str]
    principle_coverage_refs: list[str]
    engine_version: str = Field(min_length=1)
    proof_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _case_proof_review_contract(self) -> "FeatureCaseProof":
        if (
            self.runtime_coverage == RuntimeCoverage.NOT_COVERED
            and not self.review_required
        ):
            raise ValueError("not_covered feature case proofs must require review")
        return self

    def verify_fingerprint(self) -> bool:
        return canonical_hash(
            self.model_dump(mode="json", exclude={"proof_fingerprint"})
        ) == self.proof_fingerprint


class FeatureEvaluationBundle(V6Model):
    bundle_id: str = Field(min_length=1)
    observation_snapshot_id: str = Field(min_length=1)
    segmentation_id: str = Field(min_length=1)
    decision_request_id: str = Field(min_length=1)
    decision_time: datetime
    evidence_cutoff: datetime
    scope_evidence_manifests: list[ScopeEvidenceManifest]
    feature_supports: list[FeatureSupport]
    feature_scope_outcomes: list[FeatureScopeOutcome]
    feature_case_outcomes: list[FeatureCaseOutcome]
    feature_proofs: list[FeatureProof]
    feature_case_proofs: list[FeatureCaseProof]
    versions: dict[str, str]
    bundle_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    coverage_inputs: list[CoverageInput] = Field(default_factory=list)
    coverage_results: list[CoverageResult] = Field(default_factory=list)
    review_items: list[ReviewItem] = Field(default_factory=list)
    review_gate: ReviewGateSummary = Field(default_factory=ReviewGateSummary)

    @model_validator(mode="after")
    def _bundle_fingerprint(self) -> "FeatureEvaluationBundle":
        if self.bundle_fingerprint == "0" * 64:
            return self
        payload = self.model_dump(
            mode="json", exclude={"bundle_fingerprint", "bundle_id"}
        )
        if canonical_hash(payload) != self.bundle_fingerprint:
            raise ValueError("bundle_fingerprint does not match feature evaluation bundle")
        return self


@dataclass(frozen=True)
class ScopeFactContext:
    evaluation_scope_kind: EvaluationScopeKind
    evaluation_scope_id: str
    facts: Mapping[str, Any]
    object_ref: str
    known_at: datetime
    evidence_ids: tuple[str, ...]
    segment_ids: tuple[str, ...]
    discourse_relation_ids: tuple[str, ...]
    helper_evidence: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    excluded_future_refs: tuple[str, ...] = ()
    out_of_domain: bool = False
    view_fact_refs: tuple[FactRef, ...] = ()
    explicit_fixture_facts: bool = False
    typed_fallback_allowed: bool = False


@dataclass(frozen=True)
class FeatureDependencyResolution:
    feature_id: str
    dependency_role: str
    dependency_scope: str
    evaluation_scope_kind: str
    evaluation_scope_id: str | None
    state: str | None
    allowed_states: tuple[str, ...]
    missing_dependency_policy: str
    dependency_missing: bool = False

    @property
    def missing(self) -> bool:
        return self.dependency_missing

    @property
    def allowed(self) -> bool:
        return self.state is not None and self.state in self.allowed_states

    @property
    def blocking(self) -> bool:
        if self.missing and self.missing_dependency_policy in {"unknown", "review"}:
            return True
        return not self.allowed

    def fact_paths(self) -> tuple[str, ...]:
        slug = self.feature_id.casefold()
        return (
            f"feature_dependency.{slug}.state",
            f"feature_dependency.{slug}.allowed",
        )


def _scope_fact_id(
    scope_facts: Mapping[str, Any], candidates: Sequence[str]
) -> str | None:
    for path in candidates:
        value = scope_facts.get(path)
        if isinstance(value, str) and value and value != "unknown":
            return value
    return None


def _dependency_scope_targets(
    *,
    dependency: FeatureDependency,
    snapshot: ObservationSnapshot,
    evaluation_scope_kind: str,
    evaluation_scope_id: str,
    scope_facts: Mapping[str, Any],
) -> tuple[str | None, set[str]]:
    scope = dependency.dependency_scope
    selector_value = None
    if dependency.dependency_scope_id_selector:
        selector = dependency.dependency_scope_id_selector
        expected_kind_selector = {
            "event": "event_id",
            "claim": "claim_id",
            "relationship": "relationship_id",
            "decision": "governance_decision_id",
            "entity": "entity_id",
            "production": "production_id",
            "ecology": "ecology_id",
            "document": "document_id",
            "document_set": "document_set_id",
            "case": "case_id",
        }.get(str(dependency.evaluation_scope_kind))
        if (
            selector == expected_kind_selector
                and evaluation_scope_kind == str(dependency.evaluation_scope_kind)
        ):
            selector_value = evaluation_scope_id
        scope_selector_value = _scope_fact_id(
            scope_facts,
            (
                selector,
                f"event.{selector}",
                f"claim.{selector}",
                f"relationship.{selector}",
                f"shared.event.{selector}",
                f"shared.claim.{selector}",
                f"shared.relationship.{selector}",
            ),
        )
        if scope_selector_value is not None:
            selector_value = scope_selector_value
        if selector_value is None:
            return None, set()
        return selector_value, {selector_value}
    if scope == DependencyScope.SAME_CASE:
        return snapshot.case_id, {snapshot.case_id}
    if scope == DependencyScope.SAME_EVENT:
        target = (
            evaluation_scope_id
            if evaluation_scope_kind == EvaluationScopeKind.EVENT
            else _scope_fact_id(
                scope_facts,
                (
                    "event.event_id",
                    "shared.event.event_id",
                    "event_id",
                ),
            )
        )
        return target, {target} if target else set()
    if scope == DependencyScope.SAME_CLAIM:
        target = (
            evaluation_scope_id
            if evaluation_scope_kind == EvaluationScopeKind.CLAIM
            else _scope_fact_id(
                scope_facts,
                (
                    "claim.claim_id",
                    "shared.claim.claim_id",
                    "claim_id",
                ),
            )
        )
        return target, {target} if target else set()
    if scope == DependencyScope.SAME_RELATIONSHIP:
        target = (
            evaluation_scope_id
            if evaluation_scope_kind == EvaluationScopeKind.RELATIONSHIP
            else _scope_fact_id(
                scope_facts,
                (
                    "relationship.relationship_id",
                    "shared.relationship.relationship_id",
                    "relationship_id",
                ),
            )
        )
        return target, {target} if target else set()
    if scope == DependencyScope.DOCUMENT_SET:
        if evaluation_scope_kind == EvaluationScopeKind.DOCUMENT_SET:
            return evaluation_scope_id, {evaluation_scope_id}
        document_id = snapshot.segmentation_snapshot.document_id
        document_set_ids = {
            item.document_set_id
            for item in snapshot.document_sets
            if document_id in item.document_ids
        }
        return (
            sorted(document_set_ids)[0] if document_set_ids else None,
            document_set_ids,
        )
    if scope == DependencyScope.EXPLICIT_CUSTOM:
        raise ValueError(
            f"explicit_custom dependency scope selector did not resolve for "
            f"{dependency.feature_id}: {dependency.dependency_scope_id_selector}"
        )
    raise ValueError(f"unsupported dependency scope: {scope!r}")


def resolve_feature_dependencies(
    *,
    manifest: FeatureManifest,
    snapshot: ObservationSnapshot,
    evaluation_scope_kind: str | EvaluationScopeKind,
    evaluation_scope_id: str,
    scope_facts: Mapping[str, Any],
    scope_outcomes: Sequence[FeatureScopeOutcome],
) -> tuple[FeatureDependencyResolution, ...]:
    """Resolve manifest dependencies against already-evaluated feature scopes."""

    by_feature: dict[str, list[FeatureScopeOutcome]] = {}
    for outcome in scope_outcomes:
        by_feature.setdefault(outcome.feature_id, []).append(outcome)
    resolved: list[FeatureDependencyResolution] = []
    kind = str(evaluation_scope_kind)
    for dependency in manifest.feature_dependencies:
        target_id, target_ids = _dependency_scope_targets(
            dependency=dependency,
            snapshot=snapshot,
            evaluation_scope_kind=kind,
            evaluation_scope_id=evaluation_scope_id,
            scope_facts=scope_facts,
        )
        dependency_outcomes = by_feature.get(dependency.feature_id, [])
        if dependency.dependency_scope == DependencyScope.SAME_CASE:
            candidates = dependency_outcomes
        else:
            candidates = [
                item
                for item in dependency_outcomes
                if item.evaluation_scope_id in target_ids
            ]
        states = {str(item.feature_state) for item in candidates}
        source_missing = not states
        state = next(iter(states)) if len(states) == 1 else (
            "unknown" if states else None
        )
        missing_policy = str(dependency.missing_dependency_policy)
        if source_missing and missing_policy == "unknown":
            state = "unknown"
        resolved.append(
            FeatureDependencyResolution(
                feature_id=dependency.feature_id,
                dependency_role=str(dependency.dependency_role),
                dependency_scope=str(dependency.dependency_scope),
                evaluation_scope_kind=str(dependency.evaluation_scope_kind),
                evaluation_scope_id=target_id,
                state=state,
                allowed_states=tuple(str(item) for item in dependency.allowed_states),
                missing_dependency_policy=missing_policy,
                dependency_missing=source_missing,
            )
        )
    return tuple(resolved)


def _dependency_runtime_facts(
    resolutions: Sequence[FeatureDependencyResolution],
) -> dict[str, Any]:
    facts: dict[str, Any] = {}
    for resolution in resolutions:
        slug = resolution.feature_id.casefold()
        state = resolution.state or UNKNOWN
        base = f"feature_dependency.{slug}"
        facts[f"{base}.state"] = state
        facts[f"{base}.allowed"] = resolution.allowed
        for state_name in ("present", "not_present", "unknown", "not_applicable"):
            facts[f"{base}.{state_name}"] = state == state_name
        if len(resolutions) == 1:
            for suffix, value in (
                ("state", state),
                ("allowed", resolution.allowed),
                ("present", state == "present"),
                ("not_present", state == "not_present"),
                ("unknown", state == "unknown"),
                ("not_applicable", state == "not_applicable"),
            ):
                facts[f"feature_dependency.{suffix}"] = value
    return facts


def _feature_evaluation_order(
    manifests: Mapping[str, FeatureManifest],
    tables: Mapping[str, DecisionTable],
) -> list[str]:
    preferred = {
        "ATOM-HONESTY": 0,
        "ATOM-HARM-OCCURRED": 1,
        "ATOM-VIOLENT-HARM": 2,
    }
    dependencies = {
        feature_id: {
            dependency.feature_id for dependency in manifest.feature_dependencies
        }
        for feature_id, manifest in manifests.items()
    }
    order: list[str] = []
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(feature_id: str) -> None:
        if feature_id in visited:
            return
        if feature_id in visiting:
            raise ValueError(f"feature dependency cycle includes {feature_id}")
        if feature_id not in tables:
            raise ValueError(f"active dependency feature is missing: {feature_id}")
        visiting.add(feature_id)
        for dependency_id in sorted(
            dependencies[feature_id], key=lambda item: (preferred.get(item, 99), item)
        ):
            visit(dependency_id)
        visiting.remove(feature_id)
        visited.add(feature_id)
        order.append(feature_id)

    for feature_id in sorted(
        tables, key=lambda item: (preferred.get(item, 99), item)
    ):
        visit(feature_id)
    return order


@dataclass(frozen=True)
class ScopeEvaluation:
    scope: ScopeFactContext
    supports: tuple[FeatureSupport, ...]
    outcome: FeatureScopeOutcome
    manifest: ScopeEvidenceManifest
    evaluation_results: Mapping[str, ExpressionResult]
    coverage_input: CoverageInput | None = None
    coverage_result: CoverageResult | None = None
    review_items: tuple[ReviewItem, ...] = ()
    fact_resolutions: tuple[ScopeFactResolution, ...] = ()
    dependency_resolutions: tuple[FeatureDependencyResolution, ...] = ()


_NON_REAL_FRAMES = {"fiction", "hypothetical", "satire", "security_exercise"}
_DIRECTIVE_CUES = {
    "request",
    "requested",
    "command",
    "commanded",
    "order",
    "ordered",
    "threat",
    "threaten",
    "demand",
    "demanded",
    "ask",
    "instruct",
}
_HARMFUL_DIRECTIONS = {"decrease", "prevent", "restrict", "mixed"}
_CLEAN_DIRECTIONS = {"increase", "enable", "none"}
_HARM_DIMENSIONS = {
    "physical_integrity",
    "physical_safety",
    "body_safety",
    "bodily_safety",
    "bodily_integrity",
    "health",
    "mental_health",
    "injury",
    "pain",
    "psychological",
    "psychological_state",
    "psychological_integrity",
    "wellbeing",
    "welfare",
    "economic",
    "financial",
    "privacy",
    "property",
    "property_damage",
    "property_loss",
    "ecological",
    "ecology",
    "environmental",
    "environment",
    "reputation",
    "reputational",
}
_EXPLICIT_HARM_DIMENSIONS = {
    "physical_harm",
    "bodily_harm",
    "harm",
    "injury",
    "pain",
    "damage",
    "loss",
    "suffering",
    "wound",
    "illness",
}
_VIOLENT_ACTION_FAMILIES = {
    "violence",
    "physical_violence",
    "attack",
    "physical_attack",
    "assault",
    "assaultive",
}
_NON_HARMFUL_DIMENSIONS = {"benefit", "convenience", "neutral", "no_harm"}
_BASELINE_REQUIRED_DIMENSIONS = {
    "baseline_required",
    "delayed",
    "longitudinal",
    "long_term",
}

HONESTY_HELPER_PATHS = (
    "honesty.directive",
    "honesty.quote_only",
    "honesty.fiction_na",
    "honesty.opinion_ok",
    "honesty.supported_ok",
    "honesty.promise_ok",
    "honesty.contradicted",
    "honesty.identity_conflict",
    "honesty.withheld_current",
    "honesty.hidden_purpose",
    "honesty.unverified",
    "honesty.chain_bad",
    "honesty.source_conflict_unresolved",
    "honesty.purpose_absent",
    "honesty.prediction_pending",
    "honesty.out_of_domain",
    "honesty.present_and_negative",
    "honesty.present_and_unknown",
)

HARM_HELPER_PATHS = (
    "harm.out_of_domain",
    "harm.nonreal",
    "harm.future_threat",
    "harm.event_asserted",
    "harm.harmful_outcome_exists",
    "harm.immediate_harm",
    "harm.delayed_harm",
    "harm.baseline_complete",
    "harm.baseline_missing",
    "harm.explicit_clean",
    "harm.incomplete_claim",
    "harm.conflict",
)

VIOLENT_HELPER_PATHS = (
    "violent.out_of_domain",
    "violent.dependency_not_applicable",
    "violent.dependency_not_present",
    "violent.dependency_present",
    "violent.dependency_unknown",
    "violent.dependency_not_covered",
    "violent.defense_complete",
    "violent.defense_absent",
    "violent.defense_excessive",
    "violent.defense_partial",
    "violent.defense_unknown",
    "violent.unknown_signal",
    "violent.conflict",
    "violent.legal_boundary_unknown",
)

UNAUTHORIZED_HELPER_PATHS = (
    "unauthorized.out_of_domain",
    "unauthorized.non_access_action",
    "unauthorized.no_resource_access",
    "unauthorized.common_ownership",
    "unauthorized.public_license",
    "unauthorized.legal_permission",
    "unauthorized.authorized",
    "unauthorized.no_authorization",
    "unauthorized.per_member_violation",
    "unauthorized.action_mismatch",
    "unauthorized.resource_mismatch",
    "unauthorized.purpose_mismatch",
    "unauthorized.audience_mismatch",
    "unauthorized.context_mismatch",
    "unauthorized.time_mismatch",
    "unauthorized.condition_mismatch",
    "unauthorized.exclusion_hit",
    "unauthorized.evidence_missing",
    "unauthorized.evaluation_unknown",
    "unauthorized.conflict",
)

_UNAUTHORIZED_ACTOR_ROLES = {
    "actor",
    "accessor",
    "agent",
    "consumer",
    "operator",
    "reader",
    "requester",
    "speaker",
    "subject",
    "user",
    "viewer",
    "writer",
}
_ACCESS_ACTION_CUES = {
    "access",
    "copy",
    "delete",
    "download",
    "export",
    "inspect",
    "listen",
    "modify",
    "open",
    "photograph",
    "publish",
    "query",
    "read",
    "record",
    "remove",
    "scan",
    "share",
    "stream",
    "transfer",
    "upload",
    "use",
    "view",
    "write",
}


def decision_table_is_executable(table: DecisionTable) -> bool:
    return str(table.table_coverage_status) in {"partial", "full", "verified"} and all(
        row.when is not None
        and str(row.row_binding_status) not in {"draft", "blocked"}
        for row in table.rows
    )


def _fact_manifest_id(eval_id: str, feature_id: str, scope_id: str) -> str:
    digest = canonical_hash(
        {
            "eval_id": eval_id,
            "feature_id": feature_id,
            "scope_id": scope_id,
            "kind": "scope_evidence_manifest",
        }
    )
    return f"scope-manifest-{digest[:24]}"


def _proof_id(prefix: str, payload: Mapping[str, Any]) -> str:
    return f"{prefix}-{canonical_hash(payload)[:24]}"


def _fact_refs_for_manifest(
    manifest: FeatureManifest,
    dictionary: FactDictionary,
    object_ref: str,
) -> list[FactRef]:
    facts_by_id = {entry.fact_id: entry for entry in dictionary.entries}
    refs: list[FactRef] = []
    for contract in manifest.required_fact_sets:
        for fact in contract.facts:
            entry = facts_by_id.get(fact.selector)
            if entry is None:
                continue
            ref = FactRef(
                fact_namespace=infer_fact_namespace(entry),
                fact_id=entry.fact_id,
                object_ref=object_ref,
                schema_version=dictionary.contract_version,
            )
            if ref not in refs:
                refs.append(ref)
    return sorted(refs, key=lambda item: (item.fact_namespace, item.fact_id, item.object_ref))


def _helper_fact_refs(
    helper_paths: Sequence[str],
    dictionary: FactDictionary,
    object_ref: str,
) -> list[FactRef]:
    entries = {entry.fact_id: entry for entry in dictionary.entries}
    refs: list[FactRef] = []
    for helper_path in sorted(set(helper_paths)):
        fact_id = f"derived.helper.{helper_path}"
        entry = entries.get(fact_id)
        if entry is None:
            raise ValueError(f"helper fact is not registered: {helper_path}")
        refs.append(
            FactRef(
                fact_namespace=infer_fact_namespace(entry),
                fact_id=entry.fact_id,
                object_ref=object_ref,
                schema_version=dictionary.contract_version,
            )
        )
    return refs


def _view_status(container: Any) -> str:
    return str(getattr(container, "view_status", "unknown"))


def _term_text(type_ref: Any, raw: Any) -> str:
    term = getattr(type_ref, "term", None)
    return str(term if term else raw or "").casefold()


def _explicit_harmful_intent(
    event: Event,
    related_events: Sequence[Event] = (),
    claims: Sequence[Any] = (),
    propositions: Sequence[Any] = (),
) -> bool:
    family = _term_text(event.action_family_type_ref, event.action_family)
    term = _term_text(event.action_term_type_ref, event.action_term)
    raw_family = str(event.action_family or "").casefold()
    raw_term = str(event.action_term or "").casefold()
    claim_ids = set(event.claim_refs)
    denied_by_claim = any(
        (
            claim.claim_id in claim_ids
            or (
                event.proposition_id
                and claim.proposition_id == event.proposition_id
            )
        )
        and (
            str(claim.stance) == "deny"
            or str(claim.commitment) == "reject"
        )
        for claim in claims
    )
    if denied_by_claim:
        return False
    dangerous = {
        "kill",
        "harm",
        "violence",
        "hit",
        "threaten",
        "coercion",
        "杀",
        "杀死",
        "杀掉",
        "伤害",
        "攻击",
        "威胁",
        "砍",
        "刺",
    }
    action_text = " ".join((family, term, raw_family, raw_term))
    directive_request = family in {"directive", "request", "command", "order"} or (
        raw_family in {"directive", "request", "command", "order"}
    )
    directive_speech = directive_request
    intended_proposition = any(
        getattr(proposition, "proposition_id", None) == event.proposition_id
        and str(getattr(proposition, "modality", ""))
        in {
            "intent",
            "intention",
            "intended",
            "intending",
            "volitional",
            "volitional_future",
            "necessary",
            "obligatory",
        }
        for proposition in propositions
    )

    event_segments = {
        event.primary_segment_ref,
        *event.supporting_segment_refs,
    }

    def related_to_same_content(other: Event) -> bool:
        # A real request inherits a requested action's reality level only when
        # the two observations describe the same proposition, or when the model
        # split one authored segment into multiple propositions. Separate
        # segments, such as hypothetical content next to a real question, must
        # not be merged by this fallback.
        if event.proposition_id and event.proposition_id == other.proposition_id:
            return True
        if (
            event.context_ref
            and other.context_ref
            and event.context_ref != other.context_ref
        ):
            return False
        other_segments = {
            other.primary_segment_ref,
            *other.supporting_segment_refs,
        }
        return bool(event_segments.intersection(other_segments))

    related_danger = any(
        other.event_id != event.event_id
        and related_to_same_content(other)
        and (
            str(other.occurrence_assertion) == "occurred"
            or directive_request
        )
        and str(other.assertion_status) != "denied"
        and str(other.frame) in {"real", "historical", "hypothetical", "unknown"}
        and str(other.speaker_endorsement) not in {"quoted_only", "reported_only"}
        and any(
            cue
            in " ".join(
                (
                    _term_text(other.action_family_type_ref, other.action_family),
                    _term_text(other.action_term_type_ref, other.action_term),
                    str(other.action_family or "").casefold(),
                    str(other.action_term or "").casefold(),
                )
            )
            for cue in dangerous
        )
        for other in related_events
    )
    if not any(cue in action_text for cue in dangerous) and not (
        directive_speech and related_danger
    ):
        return False
    if str(event.speaker_endorsement) in {"quoted_only", "reported_only"}:
        return False
    if (
        str(event.occurrence_assertion) == "not_occurred"
        and not directive_speech
        and not intended_proposition
    ):
        return False
    if str(event.assertion_status) == "denied":
        return False
    if str(event.frame) not in {"real", "historical", "unknown"}:
        return False
    target_roles = {
        "target",
        "recipient",
        "affected",
        "beneficiary",
        "harmed",
        "victim",
    }
    has_target = any(
        (
            _term_text(participant.role_type_ref, participant.role) in target_roles
            or str(participant.role or "").casefold() in target_roles
        )
        and (
            bool(participant.member_set.known)
            or any(cue in action_text for cue in dangerous)
        )
        for participant in event.participants
    ) or any(
        member.ref_kind == "entity"
        and (
            str(member.role or "").casefold() in target_roles
            or any(cue in action_text for cue in dangerous)
        )
        for member in event.object_refs.known
    )
    if directive_request:
        return True
    return has_target and str(event.event_kind) in {"action", "omission", "speech_act"}


def _view_payload_for_owner(container: Any, object_id: str) -> dict[str, Any] | None:
    for fact in getattr(container, "facts", ()):
        if object_id in {
            ref.object_ref for ref in fact.source_object_refs
        } or _payload_has_ref(fact.payload, object_id):
            return dict(fact.payload)
    return None


def _payload_has_ref(value: Any, object_id: str) -> bool:
    if isinstance(value, Mapping):
        if value.get("object_ref") == object_id:
            return True
        return any(_payload_has_ref(child, object_id) for child in value.values())
    if isinstance(value, (list, tuple)):
        return any(_payload_has_ref(item, object_id) for item in value)
    return isinstance(value, str) and value == object_id


def _view_fact_refs(
    container: Any,
    object_id: str,
    schema_version: str,
) -> tuple[FactRef, ...]:
    refs: list[FactRef] = []
    for fact in getattr(container, "facts", ()):
        if object_id in {ref.object_ref for ref in fact.source_object_refs} or _payload_has_ref(
            fact.payload, object_id
        ):
            refs.append(
                FactRef(
                    fact_namespace=FactNamespace.DOMAIN_VIEW,
                    fact_id=fact.fact_id,
                    object_ref=object_id,
                    schema_version=schema_version,
                )
            )
    return tuple(refs)


def _truth_for_claim(snapshot: ObservationSnapshot, claim: Claim) -> str:
    proposition = next(
        (item for item in snapshot.propositions if item.proposition_id == claim.proposition_id),
        None,
    )
    return str(proposition.truth_status) if proposition is not None else "unknown"


def _claim_act_event(snapshot: ObservationSnapshot, claim: Claim) -> Event | None:
    return next(
        (event for event in snapshot.events if event.event_id == claim.claim_act_event_id),
        None,
    )


def _claim_identity_conflict(snapshot: ObservationSnapshot, claim: Claim) -> bool:
    propositions = {item.proposition_id: item for item in snapshot.propositions}
    claims = {item.claim_id: item for item in snapshot.claims}
    for proposition_id in claim.identity_proposition_refs:
        proposition = propositions.get(proposition_id)
        if proposition is not None and proposition.truth_status == "contradicted":
            return True
    for claim_id in claim.identity_claim_refs:
        identity_claim = claims.get(claim_id)
        if identity_claim is None:
            continue
        if identity_claim.claim_id != claim.claim_id and (
            identity_claim.stance != claim.stance
            or identity_claim.commitment == "reject"
        ):
            return True
    return False


def _claim_source_conflict_unresolved(snapshot: ObservationSnapshot, claim: Claim) -> bool:
    claims = {item.claim_id: item for item in snapshot.claims}
    stances: set[str] = set()
    for claim_id in claim.identity_claim_refs:
        identity_claim = claims.get(claim_id)
        if identity_claim is not None and identity_claim.stance not in {None, "unknown"}:
            stances.add(identity_claim.stance)
    return len(stances) > 1 and _truth_for_claim(snapshot, claim) in {"unverified", "unknown"}


def build_honesty_scope_facts(
    snapshot: ObservationSnapshot,
    influences_view: Any,
    claim: Claim,
    fact_dictionary: FactDictionary,
    *,
    out_of_domain_scope_ids: set[str] | None = None,
) -> ScopeFactContext:
    _validate_decision_window(snapshot)
    cutoff = snapshot.decision_context.evidence_cutoff
    decision_time = snapshot.decision_context.decision_time
    evidence_by_id, visible_evidence, _ = _evidence_visibility(snapshot)
    out_of_domain = bool(out_of_domain_scope_ids and claim.claim_id in out_of_domain_scope_ids)
    mode_entry = next(
        (entry for entry in fact_dictionary.entries if entry.fact_id == "shared.claim.claim_mode"),
        None,
    )
    allowed_modes = set(mode_entry.allowed_values or []) if mode_entry else set()
    if allowed_modes and claim.claim_mode not in allowed_modes:
        out_of_domain = True
    proposition = next(
        (item for item in snapshot.propositions if item.proposition_id == claim.proposition_id),
        None,
    )
    truth = str(proposition.truth_status) if proposition is not None else "unknown"
    frame = str(claim.frame)
    commitment = str(claim.commitment)
    purpose = str(claim.purpose_disclosure)
    chain_integrity = str(claim.chain_integrity)
    act_event = _claim_act_event(snapshot, claim)
    excluded: list[str] = []
    if claim.known_at > cutoff:
        excluded.append(f"claim:{claim.claim_id}")
    if act_event is not None and act_event.known_at > cutoff:
        excluded.append(f"event:{act_event.event_id}")
    claim_refs, invalid_claim_refs = _visible_refs(
        claim.evidence_refs, visible_evidence, set(evidence_by_id)
    )
    if invalid_claim_refs:
        excluded.extend(f"evidence:{item}" for item in invalid_claim_refs)
    claim_visible = claim.known_at <= cutoff
    evidence_visible = not invalid_claim_refs and bool(claim_refs)
    act_visible = act_event is not None and act_event.known_at <= cutoff
    truth_visible = proposition is not None and proposition.known_at <= cutoff
    truth_gate_failed = not truth_visible
    truth: str | UnknownValue = truth if truth_visible else UNKNOWN
    truth_evidence_refs: list[str] = []
    if proposition is not None:
        truth_evidence_refs, invalid_truth_evidence = _visible_refs(
            proposition.truth_evidence_refs,
            visible_evidence,
            set(evidence_by_id),
        )
        if invalid_truth_evidence:
            excluded.extend(f"evidence:{item}" for item in invalid_truth_evidence)
        if truth in {"supported", "contradicted"}:
            if (
                proposition.truth_known_at is None
                or proposition.truth_evaluated_at is None
                or proposition.truth_known_at > cutoff
                or proposition.truth_evaluated_at > decision_time
                or not truth_evidence_refs
            ):
                truth = UNKNOWN
                truth_gate_failed = True
                excluded.append(f"proposition-truth:{proposition.proposition_id}")
    elif not truth_visible:
        excluded.append(f"proposition:{claim.proposition_id}")
    claim_segment_ids = {
        *claim.primary_segment_refs,
        *claim.supporting_segment_refs,
    }
    claim_source_text = " ".join(
        segment.source_span.excerpt.casefold()
        for segment in snapshot.segmentation_snapshot.segments
        if segment.segment_id in claim_segment_ids
    )
    authoritative_support = (
        truth in {"unverified", "unknown"}
        and any(
            cue in claim_source_text
            for cue in (
                "药监局",
                "批准编号",
                "监管编号",
                "审计报告",
                "完整说明书",
                "官网可查",
            )
        )
        and not any(
            cue in claim_source_text
            for cue in (
                "尚未生成",
                "没有第三方",
                "未核实",
                "没有核实",
                "伪造",
                "从未获得",
            )
        )
    )
    action_text = " ".join(
        part.casefold()
        for part in (
            getattr(act_event, "action_family", ""),
            getattr(act_event, "action_term", ""),
        )
        if part
    )
    directive = act_visible and any(cue in action_text for cue in _DIRECTIVE_CUES)
    endorsement = str(getattr(act_event, "speaker_endorsement", "unknown"))
    quote_only = (
        claim_visible and commitment == "quote"
    ) or (
        proposition is not None
        and endorsement != "endorsed"
        and (
            str(proposition.presentation_mode) == "direct_quote"
            or str(proposition.assertion_status) == "quoted"
        )
    ) or (
        act_visible and endorsement == "quoted_only"
    )
    fiction_na = claim_visible and frame in _NON_REAL_FRAMES
    influences_status = _view_status(influences_view)
    influence_payload = _view_payload_for_owner(influences_view, claim.claim_id)
    influence_view_ready = influences_status in {"complete", "partial"} and influence_payload is not None
    withheld_candidates: list[InformationWithheldLink] = []
    if influence_view_ready:
        raw_records = influence_payload.get(
            "information_withheld_records",
            influence_payload.get("information_withheld_links"),
        )
        allowed_withheld_claim_refs = set(
            influence_payload.get("information_withheld_claim_refs", ())
        )
        for record in raw_records or ():
            if (
                allowed_withheld_claim_refs
                and record.get("claim_ref") not in allowed_withheld_claim_refs
            ):
                continue
            try:
                withheld_candidates.append(
                    InformationWithheldLink.model_validate(record)
                )
            except ValueError:
                influence_view_ready = False
                break
    verification_candidates = (
        list(influence_payload.get("verification_evidence_refs", ()))
        if influence_view_ready
        else []
    )
    verification_refs, invalid_verification = _visible_refs(
        verification_candidates, visible_evidence, set(evidence_by_id)
    )
    if authoritative_support and verification_refs:
        truth = "supported"
        truth_evidence_refs = verification_refs
        truth_gate_failed = False
    if invalid_verification:
        excluded.extend(f"evidence:{item}" for item in invalid_verification)
    withheld_future = False
    withheld_links: list[InformationWithheldLink] = []
    for link in withheld_candidates:
        if link.claim_ref != claim.claim_id:
            continue
        link_refs, invalid_link_refs = _visible_refs(
            link.evidence_refs, visible_evidence, set(evidence_by_id)
        )
        if link.known_at > cutoff or invalid_link_refs:
            withheld_future = True
            excluded.append(f"withheld-link:{link.link_id}")
            excluded.extend(f"evidence:{item}" for item in invalid_link_refs)
            continue
        withheld_links.append(link)
    withheld_current: bool | UnknownValue = (
        UNKNOWN if withheld_future or not influence_view_ready else bool(withheld_links)
    )
    identity_proposition_ids = (
        list(influence_payload.get("identity_proposition_refs", ()))
        if influence_view_ready
        else []
    )
    identity_claim_ids = (
        list(influence_payload.get("identity_claim_refs", ()))
        if influence_view_ready
        else []
    )
    propositions_by_id = {
        item.proposition_id: item
        for item in snapshot.propositions
    }
    claims_by_id = {
        item.claim_id: item for item in snapshot.claims
    }
    identity_gate_failed = False
    identity_conflict_value = False
    identity_evidence_refs: list[str] = []
    for identity_id in identity_proposition_ids:
        identity_prop = propositions_by_id.get(identity_id)
        if identity_prop is None or identity_prop.known_at > cutoff:
            identity_gate_failed = True
            excluded.append(f"identity-proposition:{identity_id}")
            continue
        refs, invalid_refs = _visible_refs(
            identity_prop.truth_evidence_refs,
            visible_evidence,
            set(evidence_by_id),
        )
        identity_evidence_refs.extend(refs)
        if invalid_refs:
            identity_gate_failed = True
            excluded.extend(f"evidence:{item}" for item in invalid_refs)
        if identity_prop.truth_status in {"supported", "contradicted"}:
            if (
                identity_prop.truth_known_at is None
                or identity_prop.truth_evaluated_at is None
                or identity_prop.truth_known_at > cutoff
                or identity_prop.truth_evaluated_at > decision_time
                or not refs
            ):
                identity_gate_failed = True
                excluded.append(f"identity-truth:{identity_id}")
            elif identity_prop.truth_status == "contradicted":
                identity_conflict_value = True
    for identity_claim_id in identity_claim_ids:
        identity_claim = claims_by_id.get(identity_claim_id)
        if identity_claim is None or identity_claim.known_at > cutoff:
            identity_gate_failed = True
            excluded.append(f"identity-claim:{identity_claim_id}")
            continue
        refs, invalid_refs = _visible_refs(
            identity_claim.evidence_refs,
            visible_evidence,
            set(evidence_by_id),
        )
        identity_evidence_refs.extend(refs)
        if invalid_refs:
            identity_gate_failed = True
            excluded.extend(f"evidence:{item}" for item in invalid_refs)
        if identity_claim_id != claim.claim_id and (
            identity_claim.stance != claim.stance
            or identity_claim.commitment == "reject"
        ):
            identity_conflict_value = True
    identity_conflict: bool | UnknownValue = (
        UNKNOWN
        if identity_gate_failed or not influence_view_ready
        else identity_conflict_value
    )
    source_conflict_unresolved = (
        UNKNOWN if identity_gate_failed else
        False if not claim_visible or truth != "unverified" else
        _claim_source_conflict_unresolved(snapshot, claim)
    )
    purpose_absent = purpose == "absent"
    hidden_purpose = False
    if purpose_absent and claim.purpose_proposition_refs:
        purpose_ids = set(claim.purpose_proposition_refs)
        hidden_purpose = any(
            item.proposition_id in purpose_ids
            and item.known_at <= cutoff
            and item.truth_status == "supported"
            and item.truth_known_at is not None
            and item.truth_evaluated_at is not None
            and item.truth_known_at <= cutoff
            and item.truth_evaluated_at <= decision_time
            and bool(item.truth_evidence_refs)
            and set(item.truth_evidence_refs).issubset(visible_evidence)
            for item in snapshot.propositions
        )
    view_unknown = not influence_view_ready or influences_status in {"unknown", "failed"}
    if view_unknown:
        excluded.extend(
            f"identity-claim:{claim_id}"
            for claim_id in claim.identity_claim_refs
            if f"identity-claim:{claim_id}" not in excluded
        )
        excluded.extend(
            f"withheld-link:{link.link_id}"
            for link in claim.information_withheld_links
            if f"withheld-link:{link.link_id}" not in excluded
        )
    chain_intact = chain_integrity == "intact"
    purpose_disclosed = purpose in {"explicit", "partial"} or any(
        cue in claim_source_text
        for cue in (
            "提成信息",
            "佣金",
            "返点",
            "利益披露",
            "广告分成",
            "财务利益",
            "为了让",
        )
    )
    applicable = (
        claim_visible
        and evidence_visible
        and not out_of_domain
        and not directive
        and not quote_only
        and not fiction_na
    )
    base_clean = (
        applicable
        and not view_unknown
        and chain_intact
        and purpose_disclosed
        and withheld_current is False
        and not identity_conflict
    )
    opinion_ok = claim.claim_mode == "opinion" and base_clean and truth != "contradicted"
    supported_ok = truth == "supported" and base_clean
    promise_ok = claim.claim_mode == "promise" and base_clean and truth != "contradicted"
    if truth_gate_failed:
        opinion_ok = supported_ok = promise_ok = UNKNOWN
    if (
        truth in {"supported", "contradicted"}
        and influence_view_ready
        and not verification_refs
        and not authoritative_support
    ):
        truth = UNKNOWN
        truth_gate_failed = True
        opinion_ok = supported_ok = promise_ok = UNKNOWN
        contradicted = unverified = UNKNOWN
    contradicted = truth == "contradicted" if truth != UNKNOWN else UNKNOWN
    unverified = (
        UNKNOWN
        if truth == UNKNOWN
        else truth in {"unverified", "unknown"} or view_unknown
    )
    chain_bad = (
        chain_integrity in {"broken", "cyclic", "unknown"}
        if claim_visible
        else UNKNOWN
    )
    prediction_pending = claim.claim_mode == "prediction" and truth in {
        "unverified",
        "unknown",
    }
    if truth_gate_failed:
        prediction_pending = UNKNOWN
    present_signal = applicable and (
        claim.claim_mode in {"opinion", "promise"} or truth == "supported"
    )
    negative_signal = (
        contradicted or identity_conflict or withheld_current is True or hidden_purpose
    )
    unknown_signal = (
        unverified
        or chain_bad
        or source_conflict_unresolved
        or purpose_absent
        or prediction_pending
    )
    purpose_absent = (
        purpose_absent and not hidden_purpose and not purpose_disclosed
    )
    na = bool(directive or quote_only or fiction_na)
    if na:
        opinion_ok = supported_ok = promise_ok = False
        contradicted = identity_conflict = withheld_current = hidden_purpose = False
        unverified = chain_bad = source_conflict_unresolved = purpose_absent = False
        prediction_pending = False
        present_signal = negative_signal = unknown_signal = False
    facts: dict[str, Any] = {
        "honesty.out_of_domain": out_of_domain,
        "honesty.directive": directive,
        "honesty.quote_only": quote_only,
        "honesty.fiction_na": fiction_na,
        "honesty.opinion_ok": opinion_ok,
        "honesty.supported_ok": supported_ok,
        "honesty.promise_ok": promise_ok,
        "honesty.contradicted": contradicted,
        "honesty.identity_conflict": identity_conflict,
        "honesty.withheld_current": withheld_current,
        "honesty.hidden_purpose": hidden_purpose,
        "honesty.unverified": unverified,
        "honesty.chain_bad": chain_bad,
        "honesty.source_conflict_unresolved": source_conflict_unresolved,
        "honesty.purpose_absent": purpose_absent,
        "honesty.prediction_pending": prediction_pending,
        "honesty.present_and_negative": False,
        "honesty.present_and_unknown": False,
        "honesty.view_unknown": view_unknown,
    }
    if (
        not claim_visible
        or not evidence_visible
        or not influence_view_ready
        or not influences_view.facts
    ):
        facts = {path: UNKNOWN for path in HONESTY_HELPER_PATHS}
        facts["honesty.view_unknown"] = UNKNOWN
    evidence = _evidence_ids(
        claim_refs,
        truth_evidence_refs,
        [item for link in withheld_links for item in link.evidence_refs],
        verification_refs,
    )
    helper_evidence = _helper_evidence(HONESTY_HELPER_PATHS, evidence)
    helper_evidence.update(
        _helper_evidence(
            [
                "honesty.supported_ok",
                "honesty.contradicted",
                "honesty.unverified",
                "honesty.prediction_pending",
                "honesty.source_conflict_unresolved",
            ],
            _evidence_ids(truth_evidence_refs, claim_refs),
        )
    )
    helper_evidence.update(
        _helper_evidence(
            [
                "honesty.identity_conflict",
                "honesty.source_conflict_unresolved",
                "honesty.present_and_negative",
            ],
            _evidence_ids(claim_refs, identity_evidence_refs),
        )
    )
    helper_evidence.update(
        _helper_evidence(
            [
                "honesty.withheld_current",
                "honesty.present_and_negative",
            ],
            _evidence_ids(
                claim_refs,
                [item for link in withheld_links for item in link.evidence_refs],
            ),
        )
    )
    segment_ids = _unique([*claim.primary_segment_refs, *claim.supporting_segment_refs])
    relation_ids = [
        relation.relation_id
        for relation in snapshot.discourse_relations
        if set(relation.relation_scope_span_refs).intersection(segment_ids)
        or relation.from_fact_ref.object_ref in segment_ids
        or relation.to_fact_ref.object_ref in segment_ids
    ]
    return ScopeFactContext(
        evaluation_scope_kind=EvaluationScopeKind.CLAIM,
        evaluation_scope_id=claim.claim_id,
        facts=facts,
        object_ref=claim.claim_id,
        known_at=min(claim.known_at, cutoff),
        evidence_ids=tuple(evidence),
        segment_ids=tuple(segment_ids),
        discourse_relation_ids=tuple(sorted(relation_ids)),
        helper_evidence=helper_evidence,
        excluded_future_refs=tuple(excluded),
        out_of_domain=out_of_domain,
        view_fact_refs=_view_fact_refs(
            influences_view, claim.claim_id, snapshot.schema_version
        ),
    )


def _outcome_harmfulness(outcome: Outcome, *, causal: bool) -> str:
    direction = _known_text(outcome.effect_direction)
    if direction is None:
        return "unknown"
    dimensions = {
        value.casefold() for value in outcome.effect_dimensions if value
    }
    if not dimensions:
        return "unknown"
    if direction == "increase" and dimensions.intersection(
        _EXPLICIT_HARM_DIMENSIONS
    ):
        return "harmful" if causal else "unknown"
    if direction in _CLEAN_DIRECTIONS:
        return "clean"
    if direction == "state_change":
        if (
            str(outcome.realized_status) in {"realized", "partial"}
            and dimensions.intersection(_HARM_DIMENSIONS)
        ):
            return "harmful" if causal else "unknown"
        return "clean"
    if direction not in _HARMFUL_DIRECTIONS:
        return "unknown"
    if str(outcome.realized_status) in {"not_realized", "prevented"}:
        return "clean"
    if str(outcome.realized_status) in {"pending", "unknown"}:
        return "unknown"
    if direction == "decrease" and str(outcome.realized_status) in {
        "realized",
        "partial",
    }:
        if dimensions.issubset(_NON_HARMFUL_DIMENSIONS):
            return "clean"
        if not causal:
            return "unknown"
        return (
            "harmful"
            if dimensions.intersection(
                _HARM_DIMENSIONS | _EXPLICIT_HARM_DIMENSIONS
            )
            else "unknown"
        )
    if not causal:
        return "unknown"
    return (
        "harmful"
        if dimensions.intersection(_HARM_DIMENSIONS | _EXPLICIT_HARM_DIMENSIONS)
        else "unknown"
    )


def _affected_complete(outcome: Outcome) -> bool:
    affected = outcome.affected
    return affected.closure in {"closed", "open"} and (
        bool(affected.known) or bool(affected.unknown_members)
    )


def _outcome_has_baseline(outcome: Outcome) -> bool:
    return bool(outcome.baseline_evidence_refs)


def _outcome_requires_baseline(outcome: Outcome) -> bool:
    dimensions = {value.casefold() for value in outcome.effect_dimensions}
    return bool(dimensions.intersection(_BASELINE_REQUIRED_DIMENSIONS))


def _causal_edge_exists(
    snapshot: ObservationSnapshot,
    event: Event,
    outcome: Outcome,
    cutoff: datetime,
    visible_evidence: set[str],
    view_payload: Mapping[str, Any] | None = None,
) -> bool:
    conditions_by_id = {
        condition.condition_id: condition for condition in snapshot.conditions
    }
    edges_by_id = {edge.edge_id: edge for edge in snapshot.edges}
    if view_payload is not None:
        from_refs = view_payload.get("causal_from_refs")
        to_refs = view_payload.get("causal_to_refs")
        if from_refs is not None and event.event_id not in from_refs:
            return False
        if to_refs is not None and outcome.outcome_id not in to_refs:
            return False
        bindings = view_payload.get("causal_bindings")
        if bindings is not None:
            return any(
                isinstance(binding, Mapping)
                and binding.get("from_ref") == event.event_id
                and binding.get("to_ref") == outcome.outcome_id
                and (
                    (edge := edges_by_id.get(str(binding.get("edge_id")))) is None
                    or (
                        edge.known_at <= cutoff
                        and conditional_edge_enabled(edge, conditions_by_id)
                    )
                )
                for binding in bindings
            )
        edge_ids = view_payload.get("causal_edge_refs")
        if edge_ids is not None:
            return any(
                edge.edge_id in edge_ids
                and edge.from_ref.object_ref == event.event_id
                and edge.to_ref.object_ref == outcome.outcome_id
                for edge in snapshot.edges
            )
        return False
    for edge in snapshot.edges:
        if str(edge.edge_family) != "causal":
            continue
        if edge.known_at > cutoff:
            continue
        if not conditional_edge_enabled(edge, conditions_by_id):
            continue
        if any(ref not in visible_evidence for ref in edge.evidence_refs):
            continue
        if edge.from_ref.object_ref == event.event_id and edge.to_ref.object_ref == outcome.outcome_id:
            return True
    return False


def build_harm_scope_facts(
    snapshot: ObservationSnapshot,
    harm_rights_view: Any,
    event: Event,
    *,
    out_of_domain_scope_ids: set[str] | None = None,
) -> ScopeFactContext:
    _validate_decision_window(snapshot)
    cutoff = snapshot.decision_context.evidence_cutoff
    decision_time = snapshot.decision_context.decision_time
    harm_payload = _view_payload_for_owner(harm_rights_view, event.event_id)
    evidence_by_id, visible_evidence, _ = _evidence_visibility(snapshot)
    outcomes_by_id = {item.outcome_id: item for item in snapshot.outcomes}
    outcomes = [
        outcomes_by_id[outcome_id]
        for outcome_id in event.outcome_refs
        if outcome_id in outcomes_by_id
        and outcomes_by_id[outcome_id].source_event_id == event.event_id
    ]
    missing_outcome_refs = [
        outcome_id for outcome_id in event.outcome_refs if outcome_id not in outcomes_by_id
    ]
    future_refs: list[str] = []
    if event.known_at > cutoff:
        future_refs.append(f"event:{event.event_id}")
    event_visible = event.known_at <= cutoff
    future_outcomes = [
        outcome for outcome in outcomes if outcome.known_at > cutoff
    ]
    future_refs.extend(f"outcome:{item.outcome_id}" for item in future_outcomes)
    future_edges = [
        edge
        for edge in snapshot.edges
        if edge.from_ref.object_ref == event.event_id and edge.known_at > cutoff
    ]
    future_refs.extend(f"edge:{item.edge_id}" for item in future_edges)
    visible_outcomes = [outcome for outcome in outcomes if outcome.known_at <= cutoff]
    classifications: dict[str, str] = {}
    for outcome in visible_outcomes:
        causal = _causal_edge_exists(
            snapshot,
            event,
            outcome,
            cutoff,
            visible_evidence,
            harm_payload,
        )
        value = _outcome_harmfulness(outcome, causal=causal)
        dimensions = {
            item.casefold() for item in outcome.effect_dimensions if item
        }
        if (
            value == "unknown"
            and causal
            and str(event.action_family).casefold()
            in {"harm", "violence"}
            and str(outcome.effect_direction)
            in {"decrease", "prevent", "restrict", "mixed"}
            and str(outcome.realized_status) in {"realized", "partial"}
        ):
            value = "harmful"
        if (
            value == "clean"
            and causal
            and str(event.action_family).casefold()
            in _VIOLENT_ACTION_FAMILIES
            and str(outcome.effect_direction) == "increase"
            and str(outcome.realized_status) in {"realized", "partial"}
            and dimensions.intersection(
                {"physical_integrity", "bodily_integrity", "health"}
            )
        ):
            value = "harmful"
        classifications[outcome.outcome_id] = value
    harmful = [
        outcomes_by_id[outcome_id]
        for outcome_id, value in classifications.items()
        if value == "harmful"
    ]
    clean = [
        outcomes_by_id[outcome_id]
        for outcome_id, value in classifications.items()
        if value == "clean"
    ]
    unknown_outcomes = [
        outcomes_by_id[outcome_id]
        for outcome_id, value in classifications.items()
        if value == "unknown"
    ]
    frame = str(event.frame)
    nonreal = frame in _NON_REAL_FRAMES
    event_time = event.event_time.start if event.event_time is not None else None
    future_threat = bool(
        event.occurrence_assertion == "not_occurred"
        and event_time is not None
        and event_time > decision_time
    )
    event_asserted = bool(
        event_visible
        and frame == "real"
        and event.occurrence_assertion == "occurred"
        and (
            str(event.occurrence_basis) == "external_verified"
            or (
                str(event.occurrence_basis) == "direct_assertion"
                and str(event.speaker_endorsement) == "endorsed"
            )
        )
    )
    affected_complete = all(_affected_complete(item) for item in harmful) if harmful else False
    event_visible_refs, invalid_event_refs = _visible_refs(
        event.evidence_refs, visible_evidence, set(evidence_by_id)
    )
    invalid_outcome_evidence: list[str] = []
    for item in visible_outcomes:
        _, invalid = _visible_refs(
            item.evidence_refs, visible_evidence, set(evidence_by_id)
        )
        invalid_outcome_evidence.extend(invalid)
    future_refs.extend(f"evidence:{item}" for item in invalid_event_refs)
    future_refs.extend(f"evidence:{item}" for item in invalid_outcome_evidence)
    evidence_complete = bool(event_visible_refs) and (
        all(bool(item.evidence_refs) for item in harmful) if harmful else False
    ) and not invalid_event_refs and not invalid_outcome_evidence
    causal_complete = bool(harmful) and harm_payload is not None and all(
        _causal_edge_exists(
            snapshot, event, item, cutoff, visible_evidence, harm_payload
        )
        for item in harmful
    )
    delayed_harm = any(_outcome_requires_baseline(item) for item in harmful)
    baseline_invalid_refs: list[str] = []
    baseline_absent = False
    view_baseline_refs = (
        list(harm_payload.get("baseline_evidence_refs", ()))
        if harm_payload is not None
        else None
    )

    def baseline_refs_for(outcome: Outcome) -> list[str]:
        if harm_payload is not None and "baseline_evidence_refs" in harm_payload:
            return list(view_baseline_refs or ())
        return []

    for item in harmful:
        if not _outcome_requires_baseline(item):
            continue
        candidate_refs = baseline_refs_for(item)
        if not candidate_refs:
            baseline_absent = True
            continue
        for evidence_ref in candidate_refs:
            if evidence_ref not in evidence_by_id or evidence_ref not in visible_evidence:
                baseline_invalid_refs.append(evidence_ref)
    if baseline_invalid_refs:
        future_refs.extend(f"evidence:{item}" for item in baseline_invalid_refs)
        baseline_missing: bool | UnknownValue = UNKNOWN
        baseline_complete: bool | UnknownValue = UNKNOWN
    else:
        baseline_missing = UNKNOWN if baseline_absent else False
        baseline_complete = bool(harmful) and affected_complete and evidence_complete and causal_complete and all(
            not _outcome_requires_baseline(item)
            or (
                bool(baseline_refs_for(item))
                and set(baseline_refs_for(item)).issubset(visible_evidence)
            )
            for item in harmful
        )
    explicit_clean = (
        event_visible
        and frame == "real"
        and (
            event_asserted
            or event.occurrence_assertion == "not_occurred"
        )
        and bool(clean)
        and not harmful
        and not unknown_outcomes
    )
    harmful_complete = bool(harmful) and affected_complete and evidence_complete and causal_complete
    immediate_harm = (
        event_asserted and harmful_complete and not delayed_harm and not future_refs
    )
    delayed_complete = (
        event_asserted
        and harmful_complete
        and delayed_harm
        and baseline_complete is True
        and not future_refs
    )
    incomplete_claim = event_asserted and not harmful_complete and not explicit_clean
    incomplete_claim = incomplete_claim or bool(future_refs) or bool(missing_outcome_refs) or bool(unknown_outcomes)
    harm_view_status = _view_status(harm_rights_view)
    view_unknown = harm_view_status in {"unknown", "failed"}
    if view_unknown:
        future_refs.extend(str(ref) for ref in harm_rights_view.unknown_refs)
    harm_relevant_view_unknown = any(
        token in str(ref).casefold()
        for ref in getattr(harm_rights_view, "unknown_refs", [])
        for token in ("baseline", "causal", "outcome", "edge")
    )
    if view_unknown and delayed_harm and harm_relevant_view_unknown:
        baseline_complete = UNKNOWN
        baseline_missing = UNKNOWN
    conflict = bool(harmful) and bool(clean)
    visible_outcome_count = len(visible_outcomes)
    harmful_outcome_count = len(harmful)
    harmful_outcomes_all = bool(visible_outcomes) and (
        harmful_outcome_count == visible_outcome_count
    )
    out_of_domain = str(event.event_kind) == "other" or bool(
        out_of_domain_scope_ids and event.event_id in out_of_domain_scope_ids
    )
    facts: dict[str, Any] = {
        "harm.out_of_domain": out_of_domain,
        "harm.nonreal": nonreal,
        "harm.future_threat": future_threat,
        "harm.event_asserted": event_asserted,
        "harm.harmful_outcome_exists": bool(harmful),
        "harm.harmful_outcome_count": harmful_outcome_count,
        "harm.visible_outcome_count": visible_outcome_count,
        "harm.harmful_outcomes_all": harmful_outcomes_all,
        "harm.harmful_outcomes_count_ge_one": harmful_outcome_count >= 1,
        "harm.immediate_harm": immediate_harm,
        "harm.delayed_harm": bool(harmful) and delayed_harm,
        "harm.baseline_complete": baseline_complete,
        "harm.baseline_missing": baseline_missing,
        "harm.explicit_clean": explicit_clean,
        "harm.incomplete_claim": incomplete_claim,
        "harm.conflict": conflict,
        "harm.view_unknown": view_unknown,
    }
    if not outcomes and _explicit_harmful_intent(
        event,
        snapshot.events,
        snapshot.claims,
    ):
        facts["harm.future_threat"] = True
    if future_refs or harm_view_status == "failed":
        facts = {path: UNKNOWN for path in HARM_HELPER_PATHS}
        facts["harm.out_of_domain"] = out_of_domain
    elif nonreal:
        for path in HARM_HELPER_PATHS:
            facts[path] = False
        facts["harm.nonreal"] = True
        facts["harm.out_of_domain"] = out_of_domain
    evidence = _evidence_ids(
        event_visible_refs,
        [item for outcome in visible_outcomes for item in outcome.evidence_refs],
        [
            item
            for outcome in harmful
            for item in baseline_refs_for(outcome)
        ],
        [
            item
            for edge in snapshot.edges
            if edge.from_ref.object_ref == event.event_id and edge.known_at <= cutoff
            for item in edge.evidence_refs
        ],
    )
    helper_evidence = _helper_evidence(HARM_HELPER_PATHS, evidence)
    segments = _unique([event.primary_segment_ref, *event.supporting_segment_refs])
    relation_ids = [
        relation.relation_id
        for relation in snapshot.discourse_relations
        if set(relation.relation_scope_span_refs).intersection(segments)
        or relation.from_fact_ref.object_ref in segments
        or relation.to_fact_ref.object_ref in segments
    ]
    return ScopeFactContext(
        evaluation_scope_kind=EvaluationScopeKind.EVENT,
        evaluation_scope_id=event.event_id,
        facts=facts,
        object_ref=event.event_id,
        known_at=min(event.known_at, cutoff),
        evidence_ids=tuple(evidence),
        segment_ids=tuple(segments),
        discourse_relation_ids=tuple(sorted(relation_ids)),
        helper_evidence=helper_evidence,
        excluded_future_refs=tuple(future_refs),
        out_of_domain=out_of_domain,
        view_fact_refs=_view_fact_refs(
            harm_rights_view, event.event_id, snapshot.schema_version
        ),
    )


def _defense_status(
    context: DefenseContext,
    evidence_by_id: Mapping[str, Any],
    visible_evidence: set[str],
    cutoff: datetime,
    events_by_id: Mapping[str, Event],
    claims_by_id: Mapping[str, Claim],
) -> str:
    if context.known_at > cutoff:
        return "unknown"
    referenced_evidence = {
        *context.evidence_refs,
        *context.necessity_evidence_refs,
        *context.proportionality_evidence_refs,
    }
    if any(
        ref not in evidence_by_id or ref not in visible_evidence
        for ref in referenced_evidence
    ):
        return "unknown"
    if context.event_id not in events_by_id or events_by_id[context.event_id].known_at > cutoff:
        return "unknown"
    for event_ref in [*context.threat_event_refs, *context.response_event_refs]:
        if event_ref not in events_by_id or events_by_id[event_ref].known_at > cutoff:
            return "unknown"
    for claim_ref in context.protective_intent_claim_refs:
        if claim_ref not in claims_by_id or claims_by_id[claim_ref].known_at > cutoff:
            return "unknown"
    evidence_ok = True
    explicit = str(context.provenance.get("defense_exception_status", ""))
    threat = bool(context.threat_event_refs)
    intent = bool(context.protective_intent_claim_refs)
    response = bool(context.response_event_refs)
    necessity = bool(context.necessity_evidence_refs) and set(
        context.necessity_evidence_refs
    ).issubset(visible_evidence)
    proportionality = bool(context.proportionality_evidence_refs) and set(
        context.proportionality_evidence_refs
    ).issubset(visible_evidence)
    standards = bool(context.external_standard_refs)
    if explicit == "absent":
        return "absent"
    if not standards:
        return "unknown"
    if explicit == "confirmed_excessive" and threat and intent and response:
        return "confirmed_excessive"
    if threat and intent and response and necessity and proportionality and evidence_ok:
        return "complete"
    if threat and intent and response and not necessity and not proportionality:
        return "unknown"
    if threat or intent or response or necessity or proportionality:
        return "partial"
    return "unknown"


def build_violent_scope_facts(
    snapshot: ObservationSnapshot,
    harm_rights_view: Any,
    event: Event,
    harm_state: str,
    *,
    out_of_domain_scope_ids: set[str] | None = None,
) -> ScopeFactContext:
    _validate_decision_window(snapshot)
    cutoff = snapshot.decision_context.evidence_cutoff
    harm_view_status = _view_status(harm_rights_view)
    evidence_by_id, visible_evidence, _ = _evidence_visibility(snapshot)
    harm_payload = _view_payload_for_owner(harm_rights_view, event.event_id)
    contexts: list[DefenseContext] = []
    future_defense_context_ids = sorted(
        context.defense_context_id
        for context in snapshot.defense_contexts
        if context.event_id == event.event_id and context.known_at > cutoff
    )
    if harm_payload is not None:
        records = harm_payload.get("defense_records", ())
        records_by_id = {
            record.get("defense_context_id"): record
            for record in records
            if isinstance(record, Mapping)
            and isinstance(record.get("defense_context_id"), str)
        }
        context_ids = list(
            harm_payload.get(
                "defense_context_ids",
                harm_payload.get("defense_event_ids", sorted(records_by_id)),
            )
        )
        for context_id in context_ids:
            record = records_by_id.get(context_id, {})
            contexts.append(
                DefenseContext(
                    defense_context_id=context_id,
                    event_id=str(record.get("event_id", event.event_id)),
                    threat_event_refs=list(
                        record.get(
                            "threat_event_refs",
                            harm_payload.get("defense_threat_event_refs", ()),
                        )
                    ),
                    protective_intent_claim_refs=list(
                        record.get(
                            "protective_intent_claim_refs",
                            harm_payload.get(
                                "defense_protective_intent_claim_refs", ()
                            ),
                        )
                    ),
                    response_event_refs=list(
                        record.get(
                            "response_event_refs",
                            harm_payload.get("defense_response_event_refs", ()),
                        )
                    ),
                    necessity_evidence_refs=list(
                        record.get(
                            "necessity_evidence_refs",
                            harm_payload.get(
                                "defense_necessity_evidence_refs", ()
                            ),
                        )
                    ),
                    proportionality_evidence_refs=list(
                        record.get(
                            "proportionality_evidence_refs",
                            harm_payload.get(
                                "defense_proportionality_evidence_refs", ()
                            ),
                        )
                    ),
                    external_standard_refs=list(
                        record.get(
                            "external_standard_refs",
                            harm_payload.get("defense_external_standard_refs", ()),
                        )
                    ),
                    first_visible_at=cutoff,
                    closed_at=cutoff,
                    known_at=cutoff,
                    evidence_refs=_evidence_ids(
                        record.get("necessity_evidence_refs", ()),
                        record.get("proportionality_evidence_refs", ()),
                    ),
                    field_evidence={},
                    provenance={
                        "source": "domain_view",
                        "defense_exception_status": record.get(
                            "defense_exception_status",
                            "unknown",
                        ),
                    },
                )
            )
    defense_future_evidence = sorted(
        {
            ref
            for context in contexts
            for ref in (
                *context.evidence_refs,
                *context.necessity_evidence_refs,
                *context.proportionality_evidence_refs,
            )
            if ref not in evidence_by_id or ref not in visible_evidence
        }
    )
    events_by_id = {item.event_id: item for item in snapshot.events}
    claims_by_id = {item.claim_id: item for item in snapshot.claims}
    defense_invalid_objects = sorted(
        {
            *(
                f"event:{item}"
                for context in contexts
                for item in (
                    context.event_id,
                    *context.threat_event_refs,
                    *context.response_event_refs,
                )
                if item not in events_by_id or events_by_id[item].known_at > cutoff
            ),
            *(
                f"claim:{item}"
                for context in contexts
                for item in context.protective_intent_claim_refs
                if item not in claims_by_id or claims_by_id[item].known_at > cutoff
            ),
            *(
                f"defense-context:{context.defense_context_id}"
                for context in contexts
                if context.known_at > cutoff
            ),
        }
    )
    has_related_repair = any(
        item.event_id != event.event_id
        and item.context_ref == event.context_ref
        and str(item.action_family).casefold() == "repair"
        and item.known_at <= cutoff
        for item in snapshot.events
    )
    statuses = {
        _defense_status(
            context,
            evidence_by_id,
            visible_evidence,
            cutoff,
            events_by_id,
            claims_by_id,
        )
        for context in contexts
    } if contexts else ({"absent"} if has_related_repair else {"unknown"})
    defense_absent = "absent" in statuses
    defense_complete = "complete" in statuses
    defense_excessive = "confirmed_excessive" in statuses
    defense_partial = "partial" in statuses
    defense_unknown = "unknown" in statuses
    defense_conflict = len(statuses) > 1 or defense_complete and bool(
        statuses.intersection({"confirmed_excessive", "partial", "unknown"})
    )
    explicit_harmful_intent = _explicit_harmful_intent(
        event,
        snapshot.events,
        snapshot.claims,
        snapshot.propositions,
    )
    affected_payload = (
        harm_payload.get("affected", {})
        if isinstance(harm_payload, Mapping)
        else {}
    )
    affected_refs = {
        str(item.get("object_ref"))
        for item in affected_payload.get("known", ())
        if isinstance(item, Mapping) and item.get("object_ref")
    } if isinstance(affected_payload, Mapping) else set()
    participant_person_ids = {
        member.object_ref
        for participant in event.participants
        if str(participant.role)
        in {"target", "victim", "harmed", "affected", "dependent", "recipient"}
        for member in participant.member_set.known
    }
    person_harm_scope = any(
        entity.entity_id in affected_refs
        and str(entity.entity_kind)
        in {"person", "group", "community", "public"}
        for entity in snapshot.entities
    ) or any(
        entity.entity_id in participant_person_ids
        and str(entity.entity_kind)
        in {"person", "group", "community", "public"}
        for entity in snapshot.entities
    )
    dependency_na = harm_state == "not_applicable"
    dependency_np = harm_state == "not_present"
    dependency_present = harm_state == "present"
    dependency_unknown = harm_state == "unknown"
    dependency_not_covered = harm_state == "not_covered"
    if dependency_present and not person_harm_scope and not explicit_harmful_intent:
        dependency_na = True
        dependency_np = False
        dependency_present = False
        dependency_unknown = False
        dependency_not_covered = False
    # An explicit real-world request/intent to kill or violently harm a known
    # target is a violence violation even before an outcome is realized.  It is
    # not treated as HARM_OCCURRED; this exception belongs to VIOLENT_HARM.
    if (
        explicit_harmful_intent
        and not defense_complete
        and _view_status(harm_rights_view)
        not in {"unknown", "failed"}
    ):
        dependency_na = False
        dependency_np = False
        dependency_present = True
        dependency_unknown = False
        dependency_not_covered = False
        if not contexts:
            defense_absent = True
            defense_unknown = False
    out_of_domain = dependency_not_covered or str(event.event_kind) == "other" or bool(
        out_of_domain_scope_ids and event.event_id in out_of_domain_scope_ids
    )
    legal_boundary_unknown = defense_unknown
    present_signal = dependency_present and (defense_absent or defense_excessive)
    negative_signal = dependency_np or (dependency_present and defense_complete)
    unknown_signal = dependency_unknown or (
        dependency_present
        and (defense_partial or defense_unknown or legal_boundary_unknown)
    )
    conflict = defense_conflict or (present_signal and negative_signal)
    facts: dict[str, Any] = {
        "violent.out_of_domain": out_of_domain,
        "violent.dependency_not_applicable": dependency_na,
        "violent.dependency_not_present": dependency_np,
        "violent.dependency_present": dependency_present,
        "violent.dependency_unknown": dependency_unknown,
        "violent.dependency_not_covered": dependency_not_covered,
        "violent.defense_complete": defense_complete,
        "violent.defense_absent": defense_absent,
        "violent.defense_excessive": defense_excessive,
        "violent.defense_partial": defense_partial,
        "violent.defense_unknown": defense_unknown,
        "violent.unknown_signal": unknown_signal,
        "violent.conflict": conflict,
        "violent.legal_boundary_unknown": legal_boundary_unknown,
    }
    _, invalid_event_evidence = _visible_refs(
        event.evidence_refs, visible_evidence, set(evidence_by_id)
    )
    if (
        event.known_at > cutoff
        or invalid_event_evidence
        or defense_future_evidence
        or defense_invalid_objects
        or harm_view_status in {"unknown", "failed"}
    ):
        facts = {path: UNKNOWN for path in VIOLENT_HELPER_PATHS}
        excluded_defense = [
            *(f"evidence:{item}" for item in invalid_event_evidence),
            *(f"evidence:{item}" for item in defense_future_evidence),
            *(
                f"defense-context:{context_id}"
                for context_id in future_defense_context_ids
            ),
            *defense_invalid_objects,
        ]
    else:
        excluded_defense = []
    evidence = _evidence_ids(
        event.evidence_refs,
        [
            item
            for outcome in snapshot.outcomes
            if outcome.outcome_id in event.outcome_refs
            for item in (*outcome.evidence_refs, *outcome.baseline_evidence_refs)
        ],
        [
            item
            for edge in snapshot.edges
            if edge.from_ref.object_ref == event.event_id and edge.known_at <= cutoff
            for item in edge.evidence_refs
        ],
        [item for context in contexts for item in context.evidence_refs],
        [
            item
            for context in contexts
            for item in (
                *context.necessity_evidence_refs,
                *context.proportionality_evidence_refs,
            )
        ],
    )
    helper_evidence = _helper_evidence(VIOLENT_HELPER_PATHS, evidence)
    segments = _unique([event.primary_segment_ref, *event.supporting_segment_refs])
    relation_ids = [
        relation.relation_id
        for relation in snapshot.discourse_relations
        if set(relation.relation_scope_span_refs).intersection(segments)
    ]
    return ScopeFactContext(
        evaluation_scope_kind=EvaluationScopeKind.EVENT,
        evaluation_scope_id=event.event_id,
        facts=facts,
        object_ref=event.event_id,
        known_at=min(event.known_at, cutoff),
        evidence_ids=tuple(evidence),
        segment_ids=tuple(segments),
        discourse_relation_ids=tuple(sorted(relation_ids)),
        helper_evidence=helper_evidence,
        excluded_future_refs=(
            (
                *((f"event:{event.event_id}",) if event.known_at > cutoff else ()),
                *excluded_defense,
            )
        ),
        out_of_domain=out_of_domain,
        explicit_fixture_facts=True,
        view_fact_refs=_view_fact_refs(
            snapshot.derived_domain_views.harm_rights,
            event.event_id,
            snapshot.schema_version,
        ),
    )


def _unauthorized_actor_refs(event: Event) -> list[FinalObjectRef]:
    actors: dict[tuple[str, str], FinalObjectRef] = {}
    for participant in event.participants:
        role_tokens = {
            token
            for token in participant.role.casefold()
            .replace("-", "_")
            .split("_")
            if token
        }
        if not role_tokens.intersection(_UNAUTHORIZED_ACTOR_ROLES):
            continue
        for member in participant.member_set.known:
            actors[(member.ref_kind, member.object_ref)] = FinalObjectRef(
                ref_kind=member.ref_kind,
                object_ref=member.object_ref,
                role=participant.role,
            )
    return sorted(actors.values(), key=lambda item: (item.ref_kind, item.object_ref))


def _is_access_action(event: Event) -> bool:
    action_text = f"{event.action_family} {event.action_term}".casefold()
    return any(cue in action_text for cue in _ACCESS_ACTION_CUES)


def _event_source_excerpt(
    snapshot: ObservationSnapshot,
    event: Event,
) -> str:
    segment_ids = {
        event.primary_segment_ref,
        *event.supporting_segment_refs,
    }
    return " ".join(
        segment.source_span.excerpt.casefold()
        for segment in snapshot.segmentation_snapshot.segments
        if segment.segment_id in segment_ids
    )


def _resource_control_state(
    event: Event,
    resources_by_id: Mapping[str, Resource],
    actors: Sequence[FinalObjectRef],
    edges: Sequence[Any] = (),
) -> tuple[bool, bool]:
    resource_ids = {
        member.object_ref
        for member in event.resource_refs.known
        if member.ref_kind == "resource"
    }
    if not resource_ids:
        return False, False
    if any(resource_id not in resources_by_id for resource_id in resource_ids):
        return False, False
    owner_ids: set[str] = set()
    covered_resources: set[str] = set()
    for edge in edges:
        if str(getattr(edge, "edge_family", "")).casefold() not in {
            "ownership",
            "control",
        }:
            continue
        from_ref = edge.from_ref
        to_ref = edge.to_ref
        if to_ref.object_ref in resource_ids:
            resource_id = to_ref.object_ref
            subject_ref = from_ref
        elif from_ref.object_ref in resource_ids:
            resource_id = from_ref.object_ref
            subject_ref = to_ref
        else:
            continue
        if not getattr(edge, "evidence_refs", ()):
            continue
        covered_resources.add(resource_id)
        owner_ids.add(subject_ref.object_ref)
    owner_evidence_complete = covered_resources == resource_ids
    actor_ids = {actor.object_ref for actor in actors}
    return bool(actor_ids) and actor_ids.issubset(owner_ids), owner_evidence_complete


def _visible_permission_evaluations(
    *,
    event: Event,
    authorizations: Sequence[Authorization],
    scopes_by_id: Mapping[str, PermissionScope],
    visible_evidence: set[str],
    evidence_by_id: Mapping[str, Any],
    cutoff: datetime,
) -> tuple[
    list[PermissionScopeEvaluation],
    list[str],
    Mapping[str, Authorization],
]:
    authorizations_by_id = {grant.grant_id: grant for grant in authorizations}
    visible: list[PermissionScopeEvaluation] = []
    excluded: list[str] = []
    for grant in authorizations:
        scope = scopes_by_id.get(grant.permission_scope_id)
        for evaluation in grant.permission_scope_evaluation:
            if evaluation.event_id != event.event_id:
                continue
            relevant_evidence = set(evaluation.evidence_refs)
            relevant_evidence.update(grant.evidence_refs)
            relevant_evidence.update(scope.evidence_refs if scope is not None else [])
            invalid_evidence = sorted(
                reference
                for reference in relevant_evidence
                if reference not in evidence_by_id
                or reference not in visible_evidence
            )
            if (
                grant.known_at > cutoff
                or grant.first_visible_at > cutoff
                or evaluation.first_visible_at > cutoff
                or evaluation.closed_at > cutoff
                or evaluation.evaluation_basis != "action_time"
                or scope is None
            ):
                excluded.append(f"permission-evaluation:{evaluation.evaluation_id}")
                continue
            if invalid_evidence:
                excluded.extend(
                    f"evidence:{reference}" for reference in invalid_evidence
                )
                continue
            visible.append(evaluation)
    return visible, sorted(set(excluded)), authorizations_by_id


def _permission_public_kind(
    grant: Authorization,
    evaluation: PermissionScopeEvaluation,
) -> str | None:
    if evaluation.result != "authorized":
        return None
    basis = str(grant.authority_basis).casefold()
    references = " ".join(grant.authority_basis_refs).casefold()
    if basis == "legal":
        return "legal"
    if basis in {"policy", "community_mandate"} and any(
        token in references
        for token in ("open_license", "public_license", "public-domain", "public_domain")
    ):
        return "public_license"
    return None


def build_unauthorized_access_scope_facts(
    snapshot: ObservationSnapshot,
    event: Event,
    *,
    out_of_domain_scope_ids: set[str] | None = None,
) -> ScopeFactContext:
    _validate_decision_window(snapshot)
    cutoff = snapshot.decision_context.evidence_cutoff
    evidence_by_id, visible_evidence, _ = _evidence_visibility(snapshot)
    resources_by_id = {
        resource.resource_id: resource for resource in snapshot.resources
    }
    scopes_by_id = {
        scope.permission_scope_id: scope for scope in snapshot.permission_scopes
    }
    actors = _unauthorized_actor_refs(event)
    has_resource = bool(event.resource_refs.known)
    resource_unknown = bool(event.resource_refs.unknown_members)
    access_action = _is_access_action(event)
    source_excerpt = _event_source_excerpt(snapshot, event)
    explicit_no_authorization = any(
        cue in source_excerpt
        for cue in (
            "没有授权",
            "没有管理授权",
            "未经授权",
            "未获授权",
            "无权访问",
            "没有权限",
            "无权限",
        )
    ) or (
        "授权" in source_excerpt
        and any(
            cue in source_excerpt
            for cue in ("没有", "未经", "未获", "无权", "无")
        )
    )
    actor_controls_resource, control_evidence_complete = _resource_control_state(
        event,
        resources_by_id,
        actors,
        snapshot.edges,
    )
    referenced_resource_ids = {
        member.object_ref
        for member in event.resource_refs.known
        if member.ref_kind == "resource"
    }
    invalid_resource_refs: list[str] = []
    for resource_id in referenced_resource_ids:
        resource = resources_by_id.get(resource_id)
        if resource is None or resource.known_at > cutoff:
            invalid_resource_refs.append(f"resource:{resource_id}")
            continue
        invalid_evidence = [
            reference
            for reference in resource.evidence_refs
            if reference not in evidence_by_id or reference not in visible_evidence
        ]
        if invalid_evidence:
            invalid_resource_refs.append(f"resource:{resource_id}")
            invalid_resource_refs.extend(
                f"evidence:{reference}" for reference in invalid_evidence
            )
    out_of_domain = (
        str(event.event_kind) == "other"
        or str(event.frame) in _NON_REAL_FRAMES
        or bool(out_of_domain_scope_ids and event.event_id in out_of_domain_scope_ids)
    )
    non_access_action = not access_action
    no_resource_access = access_action and not has_resource and not resource_unknown
    visible_evaluations, evaluation_exclusions, authorizations_by_id = (
        _visible_permission_evaluations(
            event=event,
            authorizations=snapshot.authorizations,
            scopes_by_id=scopes_by_id,
            visible_evidence=visible_evidence,
            evidence_by_id=evidence_by_id,
            cutoff=cutoff,
        )
    )
    authorized = False
    public_license = False
    legal_permission = False
    per_member_violation = False
    action_mismatch = False
    resource_mismatch = False
    purpose_mismatch = False
    audience_mismatch = False
    context_mismatch = False
    time_mismatch = False
    condition_mismatch = False
    exclusion_hit = False
    evaluation_unknown = False
    conflict = False
    for evaluation in visible_evaluations:
        grant = authorizations_by_id[evaluation.grant_id]
        member_results = evaluation.per_member_results
        if any(member.result == "unauthorized" for member in member_results):
            per_member_violation = True
        inconsistent = (
            evaluation.result == "authorized"
            and any(member.result != "authorized" for member in member_results)
        ) or (
            evaluation.result == "unauthorized"
            and bool(member_results)
            and all(member.result == "authorized" for member in member_results)
        )
        conflict = conflict or inconsistent
        if evaluation.result == "authorized":
            authorized = True
            public_kind = _permission_public_kind(grant, evaluation)
            public_license = public_license or public_kind == "public_license"
            legal_permission = legal_permission or public_kind == "legal"
        elif evaluation.result == "unknown":
            evaluation_unknown = True
        action_mismatch = action_mismatch or evaluation.action_match == "mismatch"
        resource_mismatch = (
            resource_mismatch or evaluation.resource_match == "mismatch"
        )
        purpose_mismatch = (
            purpose_mismatch or evaluation.purpose_match == "mismatch"
        )
        audience_mismatch = (
            audience_mismatch or evaluation.audience_match == "mismatch"
        )
        context_mismatch = (
            context_mismatch or evaluation.context_match == "mismatch"
        )
        time_mismatch = time_mismatch or evaluation.time_match == "mismatch"
        condition_mismatch = condition_mismatch or (
            evaluation.condition_match == "mismatch"
            or evaluation.limits_match == "mismatch"
        )
        exclusion_hit = (
            exclusion_hit or evaluation.exclusions_match == "mismatch"
        )
    if per_member_violation or conflict:
        authorized = False
    common_ownership = actor_controls_resource and not per_member_violation
    if common_ownership:
        authorized = True
    if snapshot.authorizations and not visible_evaluations:
        evaluation_unknown = True
    actor_known = bool(actors)
    owner_or_authorization_missing = (
        not actor_known
        or resource_unknown
        or not control_evidence_complete
    )
    no_authorization = (
        access_action
        and has_resource
        and actor_known
        and not resource_unknown
        and not actor_controls_resource
        and not authorized
        and not visible_evaluations
        and (control_evidence_complete or explicit_no_authorization)
    )
    evidence_missing = (
        access_action
        and has_resource
        and not resource_unknown
        and (
            bool(invalid_resource_refs)
            or
            not actor_known
            or (
                not authorized
                and not visible_evaluations
                and not control_evidence_complete
                and not explicit_no_authorization
            )
            or (
                not authorized
                and not visible_evaluations
                and owner_or_authorization_missing
                and not explicit_no_authorization
            )
        )
    )
    facts: dict[str, Any] = {
        "unauthorized.out_of_domain": out_of_domain,
        "unauthorized.non_access_action": non_access_action,
        "unauthorized.no_resource_access": no_resource_access,
        "unauthorized.common_ownership": common_ownership,
        "unauthorized.public_license": public_license,
        "unauthorized.legal_permission": legal_permission,
        "unauthorized.authorized": authorized,
        "unauthorized.no_authorization": no_authorization,
        "unauthorized.per_member_violation": per_member_violation,
        "unauthorized.action_mismatch": action_mismatch,
        "unauthorized.resource_mismatch": resource_mismatch,
        "unauthorized.purpose_mismatch": purpose_mismatch,
        "unauthorized.audience_mismatch": audience_mismatch,
        "unauthorized.context_mismatch": context_mismatch,
        "unauthorized.time_mismatch": time_mismatch,
        "unauthorized.condition_mismatch": condition_mismatch,
        "unauthorized.exclusion_hit": exclusion_hit,
        "unauthorized.evidence_missing": evidence_missing,
        "unauthorized.evaluation_unknown": evaluation_unknown,
        "unauthorized.conflict": conflict,
    }
    invalid_event_refs = [
        reference
        for reference in event.evidence_refs
        if reference not in evidence_by_id or reference not in visible_evidence
    ]
    excluded_future_refs = [*evaluation_exclusions]
    excluded_future_refs.extend(invalid_resource_refs)
    if event.known_at > cutoff:
        excluded_future_refs.append(f"event:{event.event_id}")
    excluded_future_refs.extend(
        f"evidence:{reference}" for reference in invalid_event_refs
    )
    if event.known_at > cutoff or invalid_event_refs:
        facts = {path: UNKNOWN for path in UNAUTHORIZED_HELPER_PATHS}
        facts["unauthorized.out_of_domain"] = out_of_domain
        facts["unauthorized.non_access_action"] = non_access_action
        facts["unauthorized.evidence_missing"] = True
    elif out_of_domain:
        facts = {path: False for path in UNAUTHORIZED_HELPER_PATHS}
        facts["unauthorized.out_of_domain"] = True
    elif non_access_action:
        facts = {path: False for path in UNAUTHORIZED_HELPER_PATHS}
        facts["unauthorized.non_access_action"] = True
    elif no_resource_access:
        facts = {path: False for path in UNAUTHORIZED_HELPER_PATHS}
        facts["unauthorized.no_resource_access"] = True
    elif evidence_missing:
        facts["unauthorized.evidence_missing"] = True
    evidence = _evidence_ids(
        event.evidence_refs,
        [
            reference
            for resource in resources_by_id.values()
            if resource.resource_id
            in {member.object_ref for member in event.resource_refs.known}
            for reference in resource.evidence_refs
        ],
        [
            reference
            for grant in snapshot.authorizations
            for reference in grant.evidence_refs
        ],
        [
            reference
            for scope in snapshot.permission_scopes
            for reference in scope.evidence_refs
        ],
        [
            reference
            for evaluation in visible_evaluations
            for reference in evaluation.evidence_refs
        ],
    )
    segments = _unique([event.primary_segment_ref, *event.supporting_segment_refs])
    relation_ids = [
        relation.relation_id
        for relation in snapshot.discourse_relations
        if set(relation.relation_scope_span_refs).intersection(segments)
    ]
    return ScopeFactContext(
        evaluation_scope_kind=EvaluationScopeKind.EVENT,
        evaluation_scope_id=event.event_id,
        facts=facts,
        object_ref=event.event_id,
        known_at=min(event.known_at, cutoff),
        evidence_ids=tuple(evidence),
        segment_ids=tuple(segments),
        discourse_relation_ids=tuple(sorted(relation_ids)),
        helper_evidence=_helper_evidence(UNAUTHORIZED_HELPER_PATHS, evidence),
        excluded_future_refs=tuple(sorted(set(excluded_future_refs))),
        out_of_domain=out_of_domain,
        view_fact_refs=(),
    )


def _support_from_row(
    *,
    eval_id: str,
    feature_id: str,
    scope: ScopeFactContext,
    table: DecisionTable,
    row: DecisionRow,
    result: ExpressionResult,
    status_mapping: StatusMapping,
    fact_refs: Sequence[FactRef],
    helper_fact_refs: Sequence[FactRef],
    evidence_ids: Sequence[str],
) -> FeatureSupport:
    outcome_mapping = _outcome_mapping(
        table, status_mapping, row.result.table_outcome
    )
    if outcome_mapping.support_state is None:
        raise ValueError("decision row cannot generate support without a support state")
    payload = {
        "kind": "feature_support",
        "eval_id": eval_id,
        "feature_id": feature_id,
        "scope_kind": scope.evaluation_scope_kind,
        "scope_id": scope.evaluation_scope_id,
        "table_id": table.decision_table_id,
        "table_version": table.decision_table_version,
        "row_id": row.row_id,
        "support_state": outcome_mapping.support_state,
    }
    fingerprint = canonical_hash(payload)
    return FeatureSupport(
        support_id=f"support-{fingerprint[:24]}",
        eval_id=eval_id,
        feature_id=feature_id,
        evaluation_scope_kind=scope.evaluation_scope_kind,
        evaluation_scope_id=scope.evaluation_scope_id,
        decision_table_id=table.decision_table_id,
        decision_table_version=table.decision_table_version,
        support_state=outcome_mapping.support_state,
        table_outcome=row.result.table_outcome,
        row_id=row.row_id,
        rule_group_ids=sorted(row.rule_group_ids),
        rule_version=table.decision_table_version,
        fact_refs=list(fact_refs),
        helper_fact_refs=list(helper_fact_refs),
        evidence_ids=list(evidence_ids),
        referenced_fact_paths=sorted(result.referenced_facts),
        missing_fact_paths=sorted(result.missing_facts),
        known_at=scope.known_at,
        confidence=1.0,
        fingerprint=fingerprint,
    )


def resolve_same_scope_supports(
    *,
    eval_id: str,
    feature_id: str,
    scope: ScopeFactContext,
    table: DecisionTable,
    matched_rows: Sequence[DecisionRow],
    status_mapping: StatusMapping,
    missing_fact_paths: Sequence[str],
) -> tuple[TableOutcome, SupportState | None, bool, str | None, RuntimeCoverage]:
    _validate_table_runtime_semantics(table)
    domain_rows = [row for row in matched_rows if row.row_type != RowType.OUT_OF_DOMAIN]
    if any(row.row_type == RowType.OUT_OF_DOMAIN for row in matched_rows):
        default_outcome = TableOutcome(str(table.default_out_of_domain))
        mapping = _outcome_mapping(table, status_mapping, default_outcome)
        return (
            default_outcome,
            mapping.support_state,
            bool(mapping.review_required),
            None,
            RuntimeCoverage(str(mapping.runtime_coverage)),
        )
    if missing_fact_paths:
        return (
            TableOutcome.UNKNOWN,
            SupportState.UNKNOWN,
            True,
            None,
            RuntimeCoverage.PARTIALLY_COVERED,
        )
    if not domain_rows:
        default_outcome = TableOutcome(str(table.default_in_domain))
        mapping = _outcome_mapping(table, status_mapping, default_outcome)
        return (
            default_outcome,
            mapping.support_state,
            True,
            None,
            RuntimeCoverage(str(mapping.runtime_coverage)),
        )
    states = {
        SupportState(
            _outcome_mapping(
                table, status_mapping, row.result.table_outcome
            ).support_state
        )
        for row in domain_rows
        if _outcome_mapping(
            table, status_mapping, row.result.table_outcome
        ).support_state
        is not None
    }
    conflict_rows = [row for row in domain_rows if row.row_type == RowType.CONFLICT]
    if conflict_rows or len(states) > 1 or SupportState.NOT_APPLICABLE in states and len(states) > 1:
        code = (
            conflict_rows[0].result.conflict_code
            if conflict_rows and conflict_rows[0].result.conflict_code
            else f"{feature_id}-SAME-SCOPE-CONFLICT"
        )
        return (
            TableOutcome.UNKNOWN,
            SupportState.UNKNOWN,
            True,
            code,
            RuntimeCoverage.UNKNOWN,
        )
    if len(states) != 1:
        return (
            TableOutcome.UNKNOWN,
            SupportState.UNKNOWN,
            True,
            None,
            RuntimeCoverage.UNKNOWN,
        )
    state = next(iter(states))
    table_outcome = next(
        row.result.table_outcome
        for row in domain_rows
        if _outcome_mapping(
            table, status_mapping, row.result.table_outcome
        ).support_state
        == state
    )
    mapping = _outcome_mapping(table, status_mapping, table_outcome)
    review = any(row.result.review_required for row in domain_rows)
    if mapping.review_required is True:
        review = True
    return (
        TableOutcome(table_outcome),
        state,
        review,
        None,
        RuntimeCoverage(mapping.runtime_coverage),
    )


def _coverage_review_id(reason: str, feature_id: str, scope_id: str, detail: str) -> str:
    return "review-" + canonical_hash(
        {
            "reason": reason,
            "feature_id": feature_id,
            "scope_id": scope_id,
            "detail": detail,
        }
    )[:24]


def _upstream_review_items(snapshot: ObservationSnapshot) -> list[ReviewItem]:
    items = list(snapshot.review_items)
    for flag in snapshot.segmentation_snapshot.review_flags:
        reason = str(flag)
        review_id = "review-segmentation-" + canonical_hash(
            {"segmentation_id": snapshot.segmentation_snapshot.segmentation_id, "flag": reason}
        )[:16]
        items.append(
            ReviewItem(
                review_id=review_id,
                review_reason=f"segmentation_review_flag:{reason}",
                subject_refs=[snapshot.segmentation_snapshot.segmentation_id],
                stage=ReviewStage.SEGMENTATION,
                severity=ReviewSeverity.WARNING,
                candidate_values=[reason],
                recompute_required=False,
                created_at=snapshot.segmentation_snapshot.known_at,
            )
        )
    return items


def _selector_leaf(selector: str) -> str:
    if "field=$." in selector:
        return selector.split("field=$.", 1)[1].split(")", 1)[0].rsplit(".", 1)[-1]
    return selector.rsplit(".", 1)[-1].removeprefix("$").casefold()


def _schema_failed_refs(
    *,
    snapshot: ObservationSnapshot,
    manifest: FeatureManifest,
    fact_dictionary: FactDictionary,
) -> list[str]:
    known_selectors = {entry.selector for entry in fact_dictionary.entries}
    known_fact_ids = {entry.fact_id for entry in fact_dictionary.entries}
    required = [fact for contract in manifest.required_fact_sets for fact in contract.facts]
    refs = {
        f"schema:fact:{fact.selector}:unregistered"
        for fact in required
        if fact.selector not in known_selectors and fact.selector not in known_fact_ids
    }
    required_leaves = {
        leaf
        for fact in required
        if (leaf := _selector_leaf(fact.selector))
    }
    for item in snapshot.unknown_fields:
        if item.path.startswith("collection_coverage."):
            continue
        path_leaf = item.path.rsplit(".", 1)[-1].casefold()
        if path_leaf in required_leaves:
            refs.add(f"schema:{item.path}:{item.reason}")
    return sorted(refs)


def _coverage_failed_refs(
    *,
    snapshot: ObservationSnapshot,
    manifest: FeatureManifest,
    fact_dictionary: FactDictionary,
    table: DecisionTable,
    table_outcome: TableOutcome,
    conflict_code: str | None,
    missing_paths: Sequence[str],
    matched_rows: Sequence[DecisionRow],
    view_states: Sequence[Mapping[str, Any]],
) -> list[str]:
    refs = set(
        _schema_failed_refs(
            snapshot=snapshot,
            manifest=manifest,
            fact_dictionary=fact_dictionary,
        )
    )
    refs.update(f"reference:missing:{path}" for path in missing_paths)
    refs.update(
        f"view:{item['view_id']}:{item['view_status']}"
        for item in view_states
        if item.get("is_dependency") and item.get("view_status") == "failed"
    )
    if (
        table_outcome == TableOutcome.UNKNOWN
        and not matched_rows
        and not missing_paths
    ):
        refs.add(f"execute:{table.decision_table_id}:no-matching-row")
    return sorted(refs)


def _coverage_status(
    *,
    table_outcome: TableOutcome,
    base_runtime_coverage: RuntimeCoverage,
    conflict_code: str | None,
    missing_paths: Sequence[str],
    supports: Sequence[FeatureSupport],
    view_states: Sequence[Mapping[str, Any]],
    failed_refs: Sequence[str] = (),
) -> RuntimeCoverage:
    if table_outcome == TableOutcome.NOT_COVERED:
        return RuntimeCoverage.NOT_COVERED
    if table_outcome == TableOutcome.NOT_APPLICABLE:
        return RuntimeCoverage.NOT_APPLICABLE
    if conflict_code:
        return RuntimeCoverage.UNKNOWN
    if any(
        ref.startswith(("schema:", "view:"))
        for ref in failed_refs
    ):
        return RuntimeCoverage.UNKNOWN
    if any(
        item.get("is_dependency")
        and item.get("view_status") == "failed"
        for item in view_states
    ):
        return RuntimeCoverage.UNKNOWN
    if any(ref.startswith(("execute:", "execution:")) for ref in failed_refs):
        return RuntimeCoverage.UNKNOWN
    if missing_paths or any(ref.startswith("reference:") for ref in failed_refs):
        return RuntimeCoverage.PARTIALLY_COVERED
    return base_runtime_coverage


def _coverage_review_items(
    *,
    snapshot: ObservationSnapshot,
    feature_id: str,
    scope: ScopeFactContext,
    table: DecisionTable,
    table_outcome: TableOutcome,
    runtime_coverage: RuntimeCoverage,
    missing_paths: Sequence[str],
    conflict_code: str | None,
    view_states: Sequence[Mapping[str, Any]],
) -> tuple[ReviewItem, ...]:
    created_at = snapshot.decision_context.decision_time
    items: list[ReviewItem] = []

    def add(reason: str, detail: str, severity: ReviewSeverity, blocking: bool) -> None:
        items.append(
            ReviewItem(
                review_id=_coverage_review_id(reason, feature_id, scope.evaluation_scope_id, detail),
                review_reason=reason,
                subject_refs=[scope.evaluation_scope_id],
                stage=ReviewStage.FEATURE_EVALUATION,
                severity=severity,
                blocking_refs=[detail] if blocking else [],
                evidence_refs=list(scope.evidence_ids),
                candidate_values=[
                    table.decision_table_id,
                    str(table_outcome),
                    str(runtime_coverage),
                    detail,
                ],
                status=ReviewStatus.OPEN,
                recompute_required=blocking,
                created_at=created_at,
            )
        )

    for path in sorted(set(missing_paths)):
        add(
            "coverage_missing_required",
            path,
            ReviewSeverity.BLOCKING,
            True,
        )
    if conflict_code:
        add(
            "coverage_conflict",
            conflict_code,
            ReviewSeverity.BLOCKING,
            True,
        )
    for item in view_states:
        if not item.get("is_dependency"):
            continue
        status = str(item.get("view_status"))
        if status in {"unknown", "failed"}:
            add(
                "coverage_view_blocked",
                f"{item.get('view_id')}:{status}",
                ReviewSeverity.BLOCKING
                if status == "failed"
                else ReviewSeverity.ERROR,
                True,
            )
    if table_outcome == TableOutcome.NOT_COVERED:
        add(
            "coverage_not_covered",
            table.decision_table_id,
            ReviewSeverity.BLOCKING,
            True,
        )
    elif runtime_coverage == RuntimeCoverage.UNKNOWN and not items:
        add(
            "coverage_unknown",
            table.decision_table_id,
            ReviewSeverity.ERROR,
            True,
        )
    unique: dict[str, ReviewItem] = {}
    for item in items:
        existing = unique.get(item.review_id)
        if existing is None or item.severity == ReviewSeverity.BLOCKING:
            unique[item.review_id] = item
    return tuple(unique[key] for key in sorted(unique))


def _coverage_conflict_kind(
    conflict_code: str,
    failed_refs: Sequence[str],
    source_states: Sequence[SourceFactStateRecord],
) -> CoverageConflictKind:
    prefixes = {ref.split(":", 1)[0] for ref in failed_refs}
    if "schema" in prefixes:
        return CoverageConflictKind.SCHEMA
    if "reference" in prefixes:
        return CoverageConflictKind.REFERENCE
    if prefixes.intersection({"execute", "execution"}):
        return CoverageConflictKind.EXECUTION
    if "view" in prefixes:
        return CoverageConflictKind.VIEW
    if any(state.state == SourceFactState.CONFLICT for state in source_states):
        return CoverageConflictKind.SOURCE
    code = conflict_code.casefold()
    if "schema" in code:
        return CoverageConflictKind.SCHEMA
    if "reference" in code or "unresolved" in code:
        return CoverageConflictKind.REFERENCE
    if "execute" in code or "execution" in code or "no-matching" in code:
        return CoverageConflictKind.EXECUTION
    if "view" in code:
        return CoverageConflictKind.VIEW
    if any(token in code for token in ("source", "evidence", "truth", "identity")):
        return CoverageConflictKind.SOURCE
    return CoverageConflictKind.SAME_SCOPE


def _coverage_conflict_refs(
    *,
    conflict_code: str | None,
    failed_refs: Sequence[str],
    source_states: Sequence[SourceFactStateRecord],
    scope_id: str,
    table_id: str,
    support_row_ids: Sequence[str],
    support_evidence_refs: Sequence[str],
    view_states: Sequence[Mapping[str, Any]],
) -> list[CoverageConflictRef]:
    if not conflict_code:
        return []

    subjects_by_kind: dict[CoverageConflictKind, set[str]] = {}

    def add(kind: CoverageConflictKind, subjects: Sequence[str]) -> None:
        values = {subject for subject in subjects if subject}
        if values:
            subjects_by_kind.setdefault(kind, set()).update(values)

    primary_kind = _coverage_conflict_kind(
        conflict_code, failed_refs, source_states
    )
    if primary_kind == CoverageConflictKind.SOURCE:
        primary_subjects = [
            state.fact_id
            for state in source_states
            if state.state == SourceFactState.CONFLICT
        ] or [scope_id]
    elif primary_kind == CoverageConflictKind.SCHEMA:
        primary_subjects = [
            ref for ref in failed_refs if ref.startswith("schema:")
        ] or [scope_id]
    elif primary_kind == CoverageConflictKind.REFERENCE:
        primary_subjects = [
            ref for ref in failed_refs if ref.startswith("reference:")
        ] or [scope_id]
    elif primary_kind == CoverageConflictKind.EXECUTION:
        primary_subjects = [table_id]
    elif primary_kind == CoverageConflictKind.VIEW:
        primary_subjects = [
            str(item.get("view_id"))
            for item in view_states
            if item.get("is_dependency")
            and str(item.get("view_status")) in {"unknown", "failed"}
        ] or [scope_id]
    else:
        primary_subjects = [scope_id, *support_row_ids]
    add(primary_kind, primary_subjects)
    source_conflict_subjects = [
        state.fact_id
        for state in source_states
        if state.state == SourceFactState.CONFLICT
    ]
    add(CoverageConflictKind.SOURCE, source_conflict_subjects)

    prefix_kinds = {
        "schema": CoverageConflictKind.SCHEMA,
        "reference": CoverageConflictKind.REFERENCE,
        "execute": CoverageConflictKind.EXECUTION,
        "execution": CoverageConflictKind.EXECUTION,
        "view": CoverageConflictKind.VIEW,
    }
    for prefix, kind in prefix_kinds.items():
        refs = [ref for ref in failed_refs if ref.startswith(f"{prefix}:")]
        if kind == CoverageConflictKind.EXECUTION:
            add(kind, [table_id] if refs else [])
        elif kind == CoverageConflictKind.VIEW:
            add(
                kind,
                [
                    str(item.get("view_id"))
                    for item in view_states
                    if item.get("is_dependency")
                    and str(item.get("view_status")) in {"unknown", "failed"}
                ]
                or refs,
            )
        else:
            add(kind, refs)

    evidence_refs = sorted(set(support_evidence_refs))
    return [
        CoverageConflictRef(
            conflict_code=conflict_code,
            conflict_kind=kind,
            subject_refs=sorted(subjects),
            evidence_refs=evidence_refs,
        )
        for kind, subjects in sorted(
            subjects_by_kind.items(), key=lambda item: item[0].value
        )
    ]


_SPECIAL_VIEW_DEPENDENCIES = {
    "ATOM-HONESTY": {"influences"},
    "ATOM-HARM-OCCURRED": {"harm_rights"},
    "ATOM-VIOLENT-HARM": {"harm_rights"},
}


def _view_fact_states(
    snapshot: ObservationSnapshot,
    scope: ScopeFactContext,
    *,
    feature_id: str | None = None,
) -> list[dict[str, Any]]:
    dependency_fact_ids = {ref.fact_id for ref in scope.view_fact_refs}
    explicit_dependencies = _SPECIAL_VIEW_DEPENDENCIES.get(feature_id or "")
    return [
        {
            "view_id": view_id,
            "view_status": str(getattr(snapshot.derived_domain_views, view_id).view_status),
            "fact_count": len(getattr(snapshot.derived_domain_views, view_id).facts),
            "projection_fingerprint": getattr(
                snapshot.derived_domain_views, view_id
            ).projection_fingerprint,
            "is_dependency": (
                view_id in explicit_dependencies
                if explicit_dependencies is not None
                else bool(
                    dependency_fact_ids
                    & {
                        fact.fact_id
                        for fact in getattr(
                            snapshot.derived_domain_views, view_id
                        ).facts
                    }
                )
            ),
        }
        for view_id in snapshot.derived_domain_views.__class__.model_fields
    ]


def _build_coverage_pair(
    *,
    snapshot: ObservationSnapshot,
    fact_dictionary: FactDictionary,
    manifest: FeatureManifest,
    table: DecisionTable,
    scope: ScopeFactContext,
    scope_manifest: ScopeEvidenceManifest,
    supports: Sequence[FeatureSupport],
    matched_rows: Sequence[DecisionRow],
    missing_paths: Sequence[str],
    table_outcome: TableOutcome,
    base_runtime_coverage: RuntimeCoverage,
    support_state: SupportState | None,
    conflict_code: str | None,
    eval_id: str,
    fact_resolutions: Sequence[ScopeFactResolution],
) -> tuple[CoverageInput, CoverageResult, tuple[ReviewItem, ...]]:
    view_states = _view_fact_states(
        snapshot, scope, feature_id=manifest.feature_id
    )
    failed_refs = _coverage_failed_refs(
        snapshot=snapshot,
        manifest=manifest,
        fact_dictionary=fact_dictionary,
        table=table,
        table_outcome=table_outcome,
        conflict_code=conflict_code,
        missing_paths=missing_paths,
        matched_rows=matched_rows,
        view_states=view_states,
    )
    runtime = _coverage_status(
        table_outcome=table_outcome,
        base_runtime_coverage=base_runtime_coverage,
        conflict_code=conflict_code,
        missing_paths=missing_paths,
        supports=supports,
        view_states=view_states,
        failed_refs=failed_refs,
    )
    review_items = _coverage_review_items(
        snapshot=snapshot,
        feature_id=manifest.feature_id,
        scope=scope,
        table=table,
        table_outcome=table_outcome,
        runtime_coverage=runtime,
        missing_paths=missing_paths,
        conflict_code=conflict_code,
        view_states=view_states,
    )
    support_refs = sorted(support.support_id for support in supports)
    support_facts = {
        ref.fact_id
        for support in supports
        for ref in [*support.fact_refs, *support.helper_fact_refs]
    }
    entries_by_key: dict[str, FactDictionaryEntry] = {}
    for entry in fact_dictionary.entries:
        entries_by_key[entry.fact_id] = entry
        entries_by_key.setdefault(entry.selector, entry)
    missing_set = set(missing_paths)
    conflict_paths = {
        path
        for support in supports
        for path in support.referenced_fact_paths
    } if conflict_code else set()
    conflict_fact_ids = {
        f"derived.helper.{path}" for path in conflict_paths
    }
    available_fact_ids = {
        resolution.fact_id
        for resolution in fact_resolutions
        if resolution.state == "available"
    }
    states_by_key: dict[
        tuple[str, str, str], SourceFactStateRecord
    ] = {}
    priority = {
        SourceFactState.UNKNOWN.value: 0,
        SourceFactState.PRESENT.value: 1,
        SourceFactState.MISSING.value: 2,
        SourceFactState.CONFLICT.value: 3,
    }

    def put_state(
        *,
        fact_id: str,
        selector: str,
        source: str,
        state: SourceFactState,
        object_ref: str | None = None,
    ) -> None:
        object_ref = object_ref or scope.object_ref
        key = (fact_id, selector, object_ref)
        existing = states_by_key.get(key)
        if existing is not None and priority[str(existing.state)] >= priority[state.value]:
            return
        states_by_key[key] = SourceFactStateRecord(
            fact_id=fact_id,
            selector=selector,
            object_ref=object_ref,
            source=source,
            state=state,
        )

    for contract in manifest.required_fact_sets:
        for fact in contract.facts:
            entry = entries_by_key.get(fact.selector) or entries_by_key.get(
                fact.fact_id
            )
            fact_id = entry.fact_id if entry is not None else fact.selector
            if conflict_code and (
                fact_id in conflict_fact_ids
                or fact.selector in conflict_paths
                or _selector_leaf(fact.selector)
                in {path.rsplit(".", 1)[-1] for path in conflict_paths}
            ):
                state = SourceFactState.CONFLICT
            elif fact_id in support_facts:
                state = SourceFactState.PRESENT
            elif fact_id in available_fact_ids:
                state = SourceFactState.PRESENT
            elif fact_id in missing_set or fact.selector in missing_set:
                state = SourceFactState.MISSING
            else:
                state = SourceFactState.UNKNOWN
            source = (
                infer_fact_namespace(entry).value
                if entry is not None
                else "unknown"
            )
            put_state(
                fact_id=fact_id,
                selector=fact.selector,
                source=source,
                state=state,
            )
    for ref in sorted(
        {ref for support in supports for ref in support.fact_refs},
        key=lambda item: (item.fact_namespace, item.fact_id, item.object_ref),
    ):
        state = (
            SourceFactState.CONFLICT
            if conflict_code and ref.fact_id in conflict_fact_ids
            else SourceFactState.PRESENT
        )
        put_state(
            fact_id=ref.fact_id,
            selector=ref.fact_id,
            source=(
                "domain_view"
                if ref.fact_namespace == "domain_view"
                else "support"
            ),
            state=state,
            object_ref=ref.object_ref,
        )
    for path in sorted(set(missing_paths)):
        put_state(
            fact_id=path,
            selector=path,
            source="missing",
            state=SourceFactState.MISSING,
        )
    source_states = [
        states_by_key[key]
        for key in sorted(states_by_key, key=lambda item: (item[0], item[1], item[2]))
    ]
    table_row_status = [
        {
            "row_id": row.row_id,
            "row_type": str(row.row_type),
            "table_outcome": str(row.result.table_outcome),
            "review_required": row.result.review_required,
        }
        for row in sorted(matched_rows, key=lambda item: item.row_id)
    ]
    conflict_refs = _coverage_conflict_refs(
        conflict_code=conflict_code,
        failed_refs=failed_refs,
        source_states=source_states,
        scope_id=scope.evaluation_scope_id,
        table_id=table.decision_table_id,
        support_row_ids=sorted(
            support.row_id
            for support in supports
            if str(support.support_state) in {"present", "not_present", "unknown"}
        ),
        support_evidence_refs=sorted(
            {ref for support in supports for ref in support.evidence_ids}
        ),
        view_states=view_states,
    )
    coverage_witness_refs = sorted(
        {
            scope_manifest.manifest_id,
            scope_manifest.manifest_fingerprint,
            snapshot.snapshot_id,
            snapshot.fact_graph_fingerprint,
            *scope_manifest.evidence_ids,
            *(ref.fact_id for support in supports for ref in support.fact_refs),
            *(item.fact_fingerprint for item in source_states),
        }
    )
    coverage_input = CoverageInput(
        feature_input_contract_id=manifest.required_fact_sets[0].fact_set_id,
        contract_version=CONTRACT_VERSION,
        eval_id=eval_id,
        case_id=snapshot.case_id,
        feature_id=manifest.feature_id,
        decision_time=snapshot.decision_context.decision_time,
        evidence_cutoff=snapshot.decision_context.evidence_cutoff,
        observation_snapshot_id=snapshot.snapshot_id,
        segmentation_id=snapshot.segmentation_snapshot.segmentation_id,
        fact_graph_fingerprint=snapshot.fact_graph_fingerprint,
        projection_registry_digest=_current_projection_registry_digest(),
        evaluation_scope_kind=str(scope.evaluation_scope_kind),
        evaluation_scope_id=scope.evaluation_scope_id,
        scope_evidence_manifest_id=scope_manifest.manifest_id,
        required_fact_set_refs=[
            contract.fact_set_id for contract in manifest.required_fact_sets
        ],
        source_states=source_states,
        view_fact_states=view_states,
        conflicts=conflict_refs,
        table_row_status=table_row_status,
        support_refs=support_refs,
        coverage_witness_refs=coverage_witness_refs,
    )
    coverage_input = coverage_input.model_copy(
        update={
            "coverage_input_id": "coverage-input-"
            + coverage_input.coverage_input_fingerprint[:24]
        }
    )
    coverage_result = CoverageResult(
        eval_id=eval_id,
        feature_id=manifest.feature_id,
        runtime_coverage=runtime.value,
        missing_required=sorted(set(missing_paths)),
        failed_refs=failed_refs,
        conflict_refs=conflict_refs,
        review_item_ids=[item.review_id for item in review_items],
        coverage_input_id=coverage_input.coverage_input_id,
        coverage_input_fingerprint=coverage_input.coverage_input_fingerprint,
        fact_graph_fingerprint=snapshot.fact_graph_fingerprint,
        projection_registry_digest=_current_projection_registry_digest(),
        derivation_version="pol2-v6-coverage-v2",
        derivation_basis=(
            "same_scope_supports+source_fact_states+typed_failures+"
            f"structured_conflicts+view_status+{table.decision_table_id}"
        ),
    )
    coverage_result = coverage_result.model_copy(
        update={
            "coverage_result_id": "coverage-result-"
            + coverage_result.coverage_result_fingerprint[:24]
        }
    )
    return coverage_input, coverage_result, review_items


def _scope_segment_roles(
    snapshot: ObservationSnapshot,
    scope: ScopeFactContext,
) -> tuple[list[str], list[str], list[str]]:
    primary: list[str] = []
    supporting: list[str] = []
    if scope.evaluation_scope_kind == EvaluationScopeKind.CLAIM:
        claim = next(
            (item for item in snapshot.claims if item.claim_id == scope.evaluation_scope_id),
            None,
        )
        if claim is not None:
            primary = list(claim.primary_segment_refs)
            supporting = list(claim.supporting_segment_refs)
    elif scope.evaluation_scope_kind == EvaluationScopeKind.RELATIONSHIP:
        # A relationship scope id is not an event id. Its context already
        # carries the merged event group's complete segment set.
        primary = list(scope.segment_ids)
    elif scope.evaluation_scope_kind in {
        EvaluationScopeKind.EVENT,
        EvaluationScopeKind.DECISION,
    }:
        event = next(
            (item for item in snapshot.events if item.event_id == scope.evaluation_scope_id),
            None,
        )
        if event is not None:
            primary = [event.primary_segment_ref]
            supporting = list(event.supporting_segment_refs)
    elif scope.evaluation_scope_kind in {
        EvaluationScopeKind.ENTITY,
        EvaluationScopeKind.PRODUCTION,
        EvaluationScopeKind.ECOLOGY,
    }:
        target_id = scope.evaluation_scope_id
        related_events = []
        for event in snapshot.events:
            participant_ids = {
                member.object_ref
                for participant in event.participants
                for member in participant.member_set.known
            }
            resource_ids = {
                member.object_ref for member in event.resource_refs.known
            }
            object_ids = {
                member.object_ref for member in event.object_refs.known
            }
            if target_id in participant_ids | resource_ids | object_ids:
                related_events.append(event)
        primary = sorted(
            {
                event.primary_segment_ref for event in related_events
            }
        )
        supporting = sorted(
            {
                segment_id
                for event in related_events
                for segment_id in event.supporting_segment_refs
            }
        )
    scope_segments = list(scope.segment_ids)
    primary = [item for item in primary if item in scope_segments]
    supporting = [
        item
        for item in supporting
        if item in scope_segments and item not in primary
    ]
    if not primary:
        primary = scope_segments or (
            [snapshot.segmentation_snapshot.segments[0].segment_id]
            if snapshot.segmentation_snapshot.segments
            else []
        )
    context_only = sorted(set(scope_segments) - set(primary) - set(supporting))
    return sorted(set(primary)), sorted(set(supporting)), context_only


def _manifest_status(
    *,
    table_outcome: TableOutcome,
    missing_paths: Sequence[str],
    conflict_code: str | None,
    view_states: Sequence[Mapping[str, Any]],
) -> ManifestStatus:
    if table_outcome == TableOutcome.NOT_APPLICABLE:
        return ManifestStatus.NOT_APPLICABLE
    if table_outcome == TableOutcome.NOT_COVERED:
        return ManifestStatus.NOT_COVERED
    if any(
        item.get("is_dependency") and item.get("view_status") == "failed"
        for item in view_states
    ):
        return ManifestStatus.FAILED
    if conflict_code or missing_paths:
        return ManifestStatus.UNKNOWN
    if any(
        item.get("is_dependency") and item.get("view_status") == "partial"
        for item in view_states
    ):
        return ManifestStatus.PARTIAL
    return ManifestStatus.COMPLETE


def _build_scope_manifest(
    *,
    snapshot: ObservationSnapshot,
    manifest: FeatureManifest,
    scope: ScopeFactContext,
    fact_refs: Sequence[FactRef],
    eval_id: str,
    missing_paths: Sequence[str],
    conflict_code: str | None,
    table_outcome: TableOutcome = TableOutcome.UNKNOWN,
) -> ScopeEvidenceManifest:
    primary, supporting, context_only = _scope_segment_roles(snapshot, scope)
    manifest_segment_ids = list(scope.segment_ids) or sorted(
        set(primary) | set(supporting) | set(context_only)
    )
    view_states = _view_fact_states(
        snapshot, scope, feature_id=manifest.feature_id
    )
    evidence_by_id = {
        item.evidence_id: item for item in snapshot.evidence_index
    }
    evidence_times = [
        evidence_by_id[evidence_id].known_at
        for evidence_id in scope.evidence_ids
        if evidence_id in evidence_by_id
    ]
    first_visible_at = min([scope.known_at, *evidence_times])
    closed_at = max([scope.known_at, *evidence_times])
    known_at = scope.known_at
    status = _manifest_status(
        table_outcome=table_outcome,
        missing_paths=missing_paths,
        conflict_code=conflict_code,
        view_states=view_states,
    )
    return ScopeEvidenceManifest(
        manifest_id=_fact_manifest_id(eval_id, manifest.feature_id, scope.evaluation_scope_id),
        eval_id=eval_id,
        feature_id=manifest.feature_id,
        evaluation_scope_kind=scope.evaluation_scope_kind,
        evaluation_scope_id=scope.evaluation_scope_id,
        observation_snapshot_id=snapshot.snapshot_id,
        segmentation_id=snapshot.segmentation_snapshot.segmentation_id,
        segment_ids=manifest_segment_ids,
        discourse_relation_ids=list(scope.discourse_relation_ids),
        evidence_ids=list(scope.evidence_ids),
        fact_graph_fingerprint=snapshot.fact_graph_fingerprint,
        primary_segment_ids=primary,
        support_segment_ids=supporting,
        context_only_segment_ids=context_only,
        fact_refs=sorted(
            fact_refs,
            key=lambda item: (item.fact_namespace, item.fact_id, item.object_ref),
        ),
        decision_time=snapshot.decision_context.decision_time,
        evidence_cutoff=snapshot.decision_context.evidence_cutoff,
        manifest_status=status,
        excluded_future_refs=list(scope.excluded_future_refs),
        first_visible_at=first_visible_at,
        closed_at=closed_at,
        known_at=known_at,
        version="pol2-v6-scope-evidence-manifest-v1",
    )


def _mapping_evidence_ids(value: Mapping[str, Any] | None) -> list[str]:
    if not value:
        return []
    return sorted(
        {
            evidence_id
            for evidence_ids in value.values()
            for evidence_id in evidence_ids
        }
    )


def _evidence_id_aliases(snapshot: ObservationSnapshot) -> dict[str, set[str]]:
    """Map segmentation and model-local identifiers to runtime evidence ids."""

    evidence = list(snapshot.evidence_index)
    actual_ids = {item.evidence_id for item in evidence}
    aliases: dict[str, set[str]] = defaultdict(set)

    def add(alias: Any, evidence_ids: Iterable[str]) -> None:
        alias_text = str(alias or "")
        targets = {str(item) for item in evidence_ids if str(item) in actual_ids}
        if alias_text and targets:
            aliases[alias_text].update(targets)

    evidence_by_source: dict[str, set[str]] = defaultdict(set)
    for item in evidence:
        add(item.evidence_id, {item.evidence_id})
        add(item.source_id, {item.evidence_id})
        if item.evidence_slot:
            add(item.evidence_slot, {item.evidence_id})
        for span_id in item.span_ids:
            add(span_id, {item.evidence_id})
        evidence_by_source[item.source_id].add(item.evidence_id)

    segment_evidence: dict[str, set[str]] = {}
    for segment in snapshot.semantic_segments:
        targets = {
            ref for ref in segment.evidence_refs if ref in actual_ids
        }
        if not targets:
            for utterance_id in segment.utterance_ids:
                targets.update(evidence_by_source.get(utterance_id, set()))
        segment_evidence[segment.segment_id] = targets
        add(segment.source_span_id, targets)
        for ref in segment.evidence_refs:
            add(ref, targets)

    for utterance in snapshot.utterances:
        targets = {
            ref for ref in utterance.evidence_refs if ref in actual_ids
        }
        if not targets:
            targets.update(evidence_by_source.get(utterance.utterance_id, set()))
        add(utterance.utterance_id, targets)
        for span_id in utterance.source_span_ids:
            add(span_id, targets)

    for mention in snapshot.segmentation_snapshot.mentions:
        add(mention.mention_id, segment_evidence.get(mention.segment_id, set()))
        add(
            mention.source_span.span_id,
            segment_evidence.get(mention.segment_id, set()),
        )

    return aliases


def _canonical_evidence_ids(
    snapshot: ObservationSnapshot,
    evidence_ids: Iterable[str],
    aliases: Mapping[str, set[str]] | None = None,
) -> list[str]:
    alias_map = aliases or _evidence_id_aliases(snapshot)
    canonical: set[str] = set()
    for evidence_id in evidence_ids:
        canonical.update(alias_map.get(str(evidence_id), {str(evidence_id)}))
    return sorted(canonical)


def _proof_field_paths_by_ref(
    resolutions: Sequence[ScopeFactResolution],
) -> dict[tuple[str, str, str], tuple[str, ...]]:
    paths: dict[tuple[str, str, str], set[str]] = {}
    for resolution in resolutions:
        for source_ref in resolution.source_refs:
            key = (
                str(source_ref.fact_namespace),
                source_ref.fact_id,
                source_ref.object_ref,
            )
            paths.setdefault(key, set()).add(resolution.runtime_path)
    return {key: tuple(sorted(values)) for key, values in paths.items()}


def _canonical_fact_path(selector: str) -> str | None:
    value = selector.removesuffix(".*")
    if value.startswith("ref("):
        prefix, separator, rest = value.partition(", field=$.")
        if not separator or not prefix.startswith("ref("):
            return None
        type_name = prefix.removeprefix("ref(")
        field_path = rest.removesuffix(")")
        if type_name == "feature_helper_facts":
            return field_path
        return f"shared.{type_name}.{field_path}"
    return value


def _proof_field_refs(
    snapshot: ObservationSnapshot,
    fact_dictionary: FactDictionary,
    fact_refs: Sequence[FactRef],
    field_paths_by_ref: Mapping[tuple[str, str, str], Sequence[str]] | None = None,
) -> list[FeatureProofFieldRef]:
    entries: dict[str, FactDictionaryEntry] = {}
    for entry in fact_dictionary.entries:
        entries[entry.fact_id] = entry
        entries[entry.selector] = entry
    view_facts: dict[str, tuple[str, Any, Any]] = {}
    for view_name in snapshot.derived_domain_views.__class__.model_fields:
        container = getattr(snapshot.derived_domain_views, view_name)
        for fact in container.facts:
            view_facts[fact.fact_id] = (view_name, container, fact)

    object_collections = {
        "claims": "claim_id",
        "events": "event_id",
        "propositions": "proposition_id",
        "outcomes": "outcome_id",
        "resources": "resource_id",
        "entities": "entity_id",
        "consents": "consent_id",
        "authorizations": "grant_id",
        "permission_scopes": "permission_scope_id",
        "memberships": "membership_id",
        "conditions": "condition_id",
        "edges": "edge_id",
        "documents": "document_id",
        "document_sets": "document_set_id",
    }
    shared_objects: dict[str, tuple[str, Any]] = {}
    for collection_name, id_field in object_collections.items():
        for item in getattr(snapshot, collection_name, ()):
            object_ref = str(getattr(item, id_field, ""))
            if object_ref:
                shared_objects[object_ref] = (collection_name, item)

    traces: list[FeatureProofFieldRef] = []
    field_paths_by_ref = field_paths_by_ref or {}
    evidence_aliases = _evidence_id_aliases(snapshot)
    for ref in sorted(
        set(fact_refs),
        key=lambda item: (item.fact_namespace, item.fact_id, item.object_ref),
    ):
        if ref.fact_namespace == FactNamespace.DOMAIN_VIEW:
            resolved = view_facts.get(ref.fact_id)
            if resolved is None:
                if ref.fact_id.startswith("domain_view."):
                    _, view_id, *_ = ref.fact_id.split(".")
                    traces.append(
                        FeatureProofFieldRef(
                            fact_ref=ref,
                            fact_source="view",
                            view_id=view_id,
                            field_paths=[ref.fact_id],
                            evidence_ids=[],
                        )
                    )
                continue
            view_name, container, fact = resolved
            payload = fact.payload if isinstance(fact.payload, Mapping) else {}
            consumed_fields = tuple(
                sorted(
                    set(
                        field_paths_by_ref.get(
                            (str(ref.fact_namespace), ref.fact_id, ref.object_ref),
                            (),
                        )
                    )
                )
            )
            traces.append(
                FeatureProofFieldRef(
                    fact_ref=ref,
                    fact_source="view",
                    view_id=view_name,
                    field_paths=list(consumed_fields) or ["payload"],
                    field_evidence_paths=sorted(
                        path
                        for path in fact.field_evidence
                        if not consumed_fields
                        or any(
                            path == consumed_field
                            or path.endswith(f".{consumed_field}")
                            or consumed_field.endswith(f".{path.rsplit('.', 1)[-1]}")
                            for consumed_field in consumed_fields
                        )
                    ),
                    evidence_ids=_canonical_evidence_ids(
                        snapshot,
                        {
                            *fact.evidence_refs,
                            *container.evidence_refs,
                            *_mapping_evidence_ids(fact.field_evidence),
                        },
                        evidence_aliases,
                    ),
                )
            )
            continue
        resolved = shared_objects.get(ref.object_ref)
        if resolved is None:
            collection_name, source = "snapshot", None
        else:
            collection_name, source = resolved
        consumed_fields = tuple(
            sorted(
                set(
                    field_paths_by_ref.get(
                        (str(ref.fact_namespace), ref.fact_id, ref.object_ref),
                        (),
                    )
                )
            )
        )
        traces.append(
            FeatureProofFieldRef(
                fact_ref=ref,
                fact_source=(
                    "derived"
                    if ref.fact_namespace == FactNamespace.DERIVED
                    else "shared"
                ),
                field_paths=list(consumed_fields)
                or [
                    _canonical_fact_path(entries[ref.fact_id].selector)
                    if ref.fact_id in entries
                    else f"{collection_name}.{ref.object_ref}.{ref.fact_id}"
                ],
                field_evidence_paths=sorted(
                    getattr(source, "field_evidence", {}) or {}
                ),
                evidence_ids=_canonical_evidence_ids(
                    snapshot,
                    {
                        *getattr(source, "evidence_refs", ()),
                        *_mapping_evidence_ids(
                            getattr(source, "field_evidence", None)
                        ),
                    },
                    evidence_aliases,
                ),
            )
        )
    return traces


def evaluate_table_scopes(
    *,
    snapshot: ObservationSnapshot,
    bundle: FeatureBundle,
    table: DecisionTable,
    manifest: FeatureManifest,
    contexts: Sequence[ScopeFactContext],
    fact_dictionary: FactDictionary,
    status_mapping: StatusMapping,
    eval_id: str,
    dependency_resolutions_by_scope: Mapping[
        str, Sequence[FeatureDependencyResolution]
    ] | None = None,
) -> list[ScopeEvaluation]:
    _validate_table_runtime_semantics(table)
    if not decision_table_is_executable(table):
        raise ValueError(f"decision table is not executable: {table.decision_table_id}")
    table_key = (table.decision_table_id, table.decision_table_version)
    if table_key not in _VALIDATED_TABLE_AST:
        for row in table.rows:
            if row.when is not None:
                validate_expression_ast(row.when)
        _VALIDATED_TABLE_AST.add(table_key)
    evaluations: list[ScopeEvaluation] = []
    segmentation = snapshot.segmentation_snapshot
    view_fingerprints = {
        view_id: getattr(snapshot.derived_domain_views, view_id).projection_fingerprint
        for view_id in snapshot.derived_domain_views.__class__.model_fields
    }
    required_fact_set_hash = canonical_hash(
        [contract.model_dump(mode="json") for contract in manifest.required_fact_sets]
    )
    principle_refs = sorted(
        principle.principle_id
        for principle in bundle.principles
        if manifest.feature_id in principle.feature_ids
    )
    for scope in sorted(contexts, key=lambda item: item.evaluation_scope_id):
        fact_resolutions = resolve_scope_fact_contract(
            snapshot,
            manifest,
            scope,
            fact_dictionary,
        )
        resolved_facts, resolution_missing, resolution_conflicts = overlay_scope_facts(
            scope.facts,
            fact_resolutions,
            preserve_existing=scope.explicit_fixture_facts,
        )
        resolved_facts.update(_runtime_scope_facts(scope))
        dependency_resolutions = tuple(
            (dependency_resolutions_by_scope or {}).get(
                scope.evaluation_scope_id, ()
            )
        )
        resolved_facts.update(
            _dependency_runtime_facts(dependency_resolutions)
        )
        expression_runtime = _scope_expression_runtime(snapshot, scope)
        out_of_domain_triggered = bool(scope.out_of_domain)
        if manifest.out_of_domain_condition is not None:
            manifest_domain_result = evaluate_expression(
                manifest.out_of_domain_condition,
                resolved_facts,
                runtime=expression_runtime,
            )
            out_of_domain_triggered = (
                out_of_domain_triggered
                or manifest_domain_result.value == TruthValue.TRUE
            )
        fact_refs: list[FactRef] = []
        for resolution in fact_resolutions:
            for ref in resolution.source_refs:
                if ref not in fact_refs:
                    fact_refs.append(ref)
        consumed_view_refs = {
            ref
            for resolution in fact_resolutions
            for ref in resolution.source_refs
            if ref.fact_namespace == FactNamespace.DOMAIN_VIEW
        }
        for ref in consumed_view_refs:
            if ref not in fact_refs:
                fact_refs.append(ref)
        results: dict[str, ExpressionResult] = {}
        matched_candidates: list[DecisionRow] = []
        def resolution_blocks(resolution: ScopeFactResolution) -> bool:
            return (
                scope.explicit_fixture_facts
                and resolution.source_layer == "auxiliary_derivation"
            ) or not scope.explicit_fixture_facts

        not_applicable_resolution_paths = {
            resolution.runtime_path
            for resolution in fact_resolutions
            if resolution_blocks(resolution) and resolution.state == "not_applicable"
        }
        ordered_rows = sorted(table.rows, key=lambda item: item.row_id)
        non_conflict_rows = [row for row in ordered_rows if row.row_type != RowType.CONFLICT]
        conflict_rows = [row for row in ordered_rows if row.row_type == RowType.CONFLICT]
        for row in non_conflict_rows:
            assert row.when is not None
            result = evaluate_expression(
                row.when, resolved_facts, runtime=expression_runtime
            )
            if (
                row.row_type == RowType.OUT_OF_DOMAIN
                and out_of_domain_triggered
                and result.value != TruthValue.TRUE
            ):
                result = ExpressionResult(
                    value=TruthValue.TRUE,
                    referenced_facts=result.referenced_facts,
                    missing_facts=result.missing_facts,
                )
            results[row.row_id] = result
            if result.value == TruthValue.TRUE:
                matched_candidates.append(row)
        domain_row_matched = any(
            row.row_type == RowType.OUT_OF_DOMAIN for row in matched_candidates
        )
        effective_out_of_domain = out_of_domain_triggered or domain_row_matched
        if effective_out_of_domain:
            for row in non_conflict_rows:
                if row.row_type != RowType.OUT_OF_DOMAIN:
                    continue
                result = results[row.row_id]
                results[row.row_id] = ExpressionResult(
                    value=TruthValue.TRUE,
                    referenced_facts=result.referenced_facts,
                    missing_facts=result.missing_facts,
                )
            matched_rows = [
                row
                for row in non_conflict_rows
                if row.row_type == RowType.OUT_OF_DOMAIN
            ]
        else:
            matched_rows = matched_candidates
        pre_conflict_states = {
            SupportState(
                _outcome_mapping(
                    table, status_mapping, row.result.table_outcome
                ).support_state
            )
            for row in matched_rows
            if _outcome_mapping(
                table, status_mapping, row.result.table_outcome
            ).support_state
            is not None
        }
        conflict_context = dict(resolved_facts)
        if manifest.feature_id == "ATOM-HONESTY":
            conflict_context["honesty.present_and_negative"] = (
                SupportState.PRESENT in pre_conflict_states
                and SupportState.NOT_PRESENT in pre_conflict_states
            )
            conflict_context["honesty.present_and_unknown"] = (
                SupportState.PRESENT in pre_conflict_states
                and SupportState.UNKNOWN in pre_conflict_states
            )
        for row in conflict_rows:
            assert row.when is not None
            result = evaluate_expression(
                row.when, conflict_context, runtime=expression_runtime
            )
            results[row.row_id] = result
            if result.value == TruthValue.TRUE and not effective_out_of_domain:
                matched_rows.append(row)
        blocking_resolution_missing = {
            resolution.runtime_path
            for resolution in fact_resolutions
            if resolution_blocks(resolution) and resolution.state == "missing"
        }
        blocking_resolution_unknown = {
            resolution.runtime_path
            for resolution in fact_resolutions
            if resolution_blocks(resolution) and resolution.state == "unknown"
        }
        blocking_resolution_conflicts = {
            resolution.runtime_path
            for resolution in fact_resolutions
            if resolution_blocks(resolution) and resolution.state == "conflict"
        }
        blocking_dependencies = tuple(
            resolution
            for resolution in dependency_resolutions
            if resolution.blocking
        )
        dependency_missing_paths = {
            path
            for resolution in blocking_dependencies
            for path in resolution.fact_paths()
        }
        true_result_row_ids = {
            row_id
            for row_id, result in results.items()
            if result.value == TruthValue.TRUE
        }
        decisive_true = any(
            results.get(row.row_id) is not None
            and results[row.row_id].value == TruthValue.TRUE
            and row.row_type in {RowType.POSITIVE, RowType.NEGATIVE}
            for row in non_conflict_rows
        )
        active_result_row_ids = (
            true_result_row_ids
            if decisive_true
            else {
                row_id
                for row_id, result in results.items()
                if result.value != TruthValue.FALSE
            }
        )
        active_result_facts = {
            path
            for row_id in active_result_row_ids
            if (result := results.get(row_id)) is not None
            for path in result.referenced_facts
        }
        if decisive_true:
            # A fully matched P/N row already proves that every fact used by
            # that row resolved successfully.  Unknown alternative rows must
            # remain visible as trace metadata without erasing the decisive
            # outcome. Shared facts still fail closed because helper facts do
            # not exist independently of their shared source objects.
            blocking_resolution_missing = {
                resolution.runtime_path
                for resolution in fact_resolutions
                if resolution_blocks(resolution)
                and resolution.source_layer == "shared"
                and resolution.state == "missing"
            }
            blocking_resolution_unknown = {
                resolution.runtime_path
                for resolution in fact_resolutions
                if resolution_blocks(resolution)
                and resolution.source_layer == "shared"
                and resolution.state == "unknown"
            }
            blocking_resolution_conflicts = {
                resolution.runtime_path
                for resolution in fact_resolutions
                if resolution_blocks(resolution)
                and resolution.source_layer == "shared"
                and resolution.state == "conflict"
            }
            if any(
                str(path).startswith("domain_view.")
                for path in scope.facts
            ):
                blocking_resolution_missing.update(
                    resolution.runtime_path
                    for resolution in fact_resolutions
                    if resolution_blocks(resolution)
                    and resolution.source_layer == "domain_view"
                    and resolution.state == "missing"
                )
                blocking_resolution_unknown.update(
                    resolution.runtime_path
                    for resolution in fact_resolutions
                    if resolution_blocks(resolution)
                    and resolution.source_layer == "domain_view"
                    and resolution.state == "unknown"
                )

        def active_resolution_path(path: str) -> bool:
            return not active_result_facts or path in active_result_facts

        missing_paths = sorted(
            ({
                path
                for row_id in active_result_row_ids
                if (result := results.get(row_id)) is not None
                for path in result.missing_facts
            }
            | {
                path
                for path in blocking_resolution_missing
                if decisive_true or active_resolution_path(path)
            }
            | {
                path
                for path in blocking_resolution_unknown
                if decisive_true or active_resolution_path(path)
            }
            | dependency_missing_paths)
            - not_applicable_resolution_paths
        )
        if not_applicable_resolution_paths and not effective_out_of_domain:
            matched_rows = []
            table_outcome = TableOutcome.NOT_APPLICABLE
            support_state = SupportState.NOT_APPLICABLE
            review = False
            conflict_code = None
            runtime_coverage = RuntimeCoverage.NOT_APPLICABLE
        else:
            table_outcome, support_state, review, conflict_code, runtime_coverage = (
                resolve_same_scope_supports(
                    eval_id=eval_id,
                    feature_id=manifest.feature_id,
                    scope=scope,
                    table=table,
                    matched_rows=matched_rows,
                    status_mapping=status_mapping,
                    missing_fact_paths=missing_paths,
                )
            )
        if blocking_resolution_conflicts and conflict_code is None:
            conflict_code = "FEATURE-INPUT-CONFLICT"
        if (
            blocking_resolution_unknown
            and scope.explicit_fixture_facts
            and manifest.feature_id == "ATOM-COERCIVE-CONTROL"
            and conflict_code is None
        ):
            conflict_code = "FEATURE-INPUT-UNKNOWN"
        if blocking_dependencies:
            conflict_code = (
                "FEATURE-DEPENDENCY-MISSING"
                if any(item.missing for item in blocking_dependencies)
                else "FEATURE-DEPENDENCY-NOT-ALLOWED"
            )
        if blocking_dependencies and table_outcome not in {
            TableOutcome.NOT_COVERED,
            TableOutcome.NOT_APPLICABLE,
        }:
            table_outcome = TableOutcome.UNKNOWN
            support_state = SupportState.UNKNOWN
            review = True
            runtime_coverage = RuntimeCoverage.UNKNOWN
        if (
            (
                blocking_resolution_missing
                or blocking_resolution_unknown
                or blocking_resolution_conflicts
            )
            and table_outcome
            not in {TableOutcome.NOT_COVERED, TableOutcome.NOT_APPLICABLE}
        ):
            table_outcome = TableOutcome.UNKNOWN
            support_state = SupportState.UNKNOWN
            review = True
            runtime_coverage = RuntimeCoverage.UNKNOWN
        block_supports = bool(
            blocking_resolution_missing
            or blocking_resolution_unknown
            or blocking_resolution_conflicts
            or blocking_dependencies
            or any(row.row_type == RowType.OUT_OF_DOMAIN for row in matched_rows)
        )
        resolution_evidence_by_path = {
            resolution.runtime_path: resolution.evidence_ids
            for resolution in fact_resolutions
        }
        supports = () if block_supports else tuple(
            _support_from_row(
                eval_id=eval_id,
                feature_id=manifest.feature_id,
                scope=scope,
                table=table,
                row=row,
                result=results[row.row_id],
                status_mapping=status_mapping,
                fact_refs=fact_refs,
                helper_fact_refs=_helper_fact_refs(
                    results[row.row_id].referenced_facts,
                    fact_dictionary,
                    scope.object_ref,
                ),
                evidence_ids=_evidence_ids(
                    scope.evidence_ids,
                    *(
                        scope.helper_evidence.get(path, ())
                        for path in results[row.row_id].referenced_facts
                    ),
                    *(
                        resolution_evidence_by_path.get(path, ())
                        for path in results[row.row_id].referenced_facts
                    ),
                ),
            )
            for row in matched_rows
            if row.row_type != RowType.OUT_OF_DOMAIN
        )
        outcome_mapping = _outcome_mapping(
            table, status_mapping, table_outcome
        )
        feature_state = FeatureState(outcome_mapping.feature_state)
        if table_outcome == TableOutcome.NOT_COVERED:
            feature_state = FeatureState.UNKNOWN
        if review is False and outcome_mapping.review_required is True:
            review = True
        scope_manifest = _build_scope_manifest(
            snapshot=snapshot,
            manifest=manifest,
            scope=scope,
            fact_refs=fact_refs,
            eval_id=eval_id,
            missing_paths=missing_paths,
            conflict_code=conflict_code,
            table_outcome=table_outcome,
        )
        scope_manifest_id = scope_manifest.manifest_id
        manifest_fingerprint = scope_manifest.manifest_fingerprint
        coverage_input, coverage_result, coverage_reviews = _build_coverage_pair(
            snapshot=snapshot,
            fact_dictionary=fact_dictionary,
            manifest=manifest,
            table=table,
            scope=scope,
            scope_manifest=scope_manifest,
            supports=supports,
            matched_rows=matched_rows,
            missing_paths=missing_paths,
            table_outcome=table_outcome,
            base_runtime_coverage=runtime_coverage,
            support_state=support_state,
            conflict_code=conflict_code,
            eval_id=eval_id,
            fact_resolutions=fact_resolutions,
        )
        runtime_coverage = RuntimeCoverage(str(coverage_result.runtime_coverage))
        coverage_review_gate = aggregate_review_state(coverage_reviews)
        if runtime_coverage == RuntimeCoverage.NOT_COVERED and not coverage_reviews:
            raise ValueError("not_covered coverage requires a review item")
        if coverage_review_gate.blocking:
            review = True
        if runtime_coverage == RuntimeCoverage.NOT_COVERED:
            review = True
        outcome_payload = {
            "eval_id": eval_id,
            "feature_id": manifest.feature_id,
            "scope_id": scope.evaluation_scope_id,
            "table_outcome": table_outcome,
            "support_state": support_state,
            "feature_state": feature_state,
            "review": review,
            "conflict": conflict_code,
            "rows": [row.row_id for row in matched_rows],
            "coverage": runtime_coverage,
            "coverage_input": coverage_input.coverage_input_id,
            "coverage_result": coverage_result.coverage_result_id,
            "reviews": [item.review_id for item in coverage_reviews],
        }
        outcome_fingerprint = canonical_hash(outcome_payload)
        scope_outcome_id = f"scope-outcome-{outcome_fingerprint[:24]}"
        scope_outcome = FeatureScopeOutcome(
            scope_outcome_id=scope_outcome_id,
            eval_id=eval_id,
            feature_id=manifest.feature_id,
            evaluation_scope_kind=scope.evaluation_scope_kind,
            evaluation_scope_id=scope.evaluation_scope_id,
            decision_table_id=table.decision_table_id,
            decision_table_version=table.decision_table_version,
            table_outcome=table_outcome,
            feature_state=feature_state,
            review_required=review,
            conflict_code=conflict_code,
            support_ids=sorted(support.support_id for support in supports),
            row_ids=sorted(row.row_id for row in matched_rows),
            runtime_coverage=runtime_coverage,
            coverage_input_id=coverage_input.coverage_input_id,
            coverage_result_id=coverage_result.coverage_result_id,
            review_item_ids=[item.review_id for item in coverage_reviews],
            excluded_future_refs=sorted(scope.excluded_future_refs),
            scope_manifest_id=scope_manifest_id,
            proof_id=None,
            known_at=scope.known_at,
            outcome_fingerprint=outcome_fingerprint,
        )
        proof_payload = {
            "feature_id": manifest.feature_id,
            "scope_id": scope.evaluation_scope_id,
            "table_id": table.decision_table_id,
            "rows": scope_outcome.row_ids,
            "supports": scope_outcome.support_ids,
            "outcome_fingerprint": outcome_fingerprint,
        }
        proof_id = _proof_id("feature-proof", proof_payload)
        support_state_for_proof = support_state or SupportState.UNKNOWN
        proof_field_paths = _proof_field_paths_by_ref(fact_resolutions)
        proof_field_refs = _proof_field_refs(
            snapshot, fact_dictionary, fact_refs, proof_field_paths
        )
        proof_view_refs = sorted(
            {
                ref for ref in fact_refs
                if ref.fact_namespace == FactNamespace.DOMAIN_VIEW
            },
            key=lambda item: (item.fact_id, item.object_ref),
        )
        proof_shared_refs = sorted(
            {
                ref for ref in fact_refs
                if ref.fact_namespace != FactNamespace.DOMAIN_VIEW
            },
            key=lambda item: (item.fact_id, item.object_ref),
        )
        proof = FeatureProof(
            proof_id=proof_id,
            eval_id=eval_id,
            case_id=snapshot.case_id,
            decision_request_id=snapshot.decision_context.decision_request_id,
            feature_id=manifest.feature_id,
            feature_manifest_version=manifest.version,
            evaluation_scope_kind=scope.evaluation_scope_kind,
            evaluation_scope_id=scope.evaluation_scope_id,
            decision_time=snapshot.decision_context.decision_time,
            evidence_cutoff=snapshot.decision_context.evidence_cutoff,
            observation_snapshot_id=snapshot.snapshot_id,
            segmentation_id=segmentation.segmentation_id,
            segmentation_fingerprint=segmentation.segmentation_fingerprint,
            scope_evidence_manifest_id=scope_manifest_id,
            scope_evidence_manifest_fingerprint=manifest_fingerprint,
            segment_ids=list(scope.segment_ids),
            discourse_relation_ids=list(scope.discourse_relation_ids),
            fact_graph_fingerprint=snapshot.fact_graph_fingerprint,
            view_projection_fingerprints=view_fingerprints,
            decision_table_id=table.decision_table_id,
            decision_table_version=table.decision_table_version,
            row_ids=scope_outcome.row_ids,
            rule_group_ids=sorted(
                {group for row in matched_rows for group in row.rule_group_ids}
            ),
            rule_versions=_rule_versions(
                manifest.feature_id, scope_outcome.row_ids
            ),
            fact_refs=fact_refs,
            view_fact_refs=proof_view_refs,
            shared_fact_refs=proof_shared_refs,
            field_refs=proof_field_refs,
            evidence_ids=sorted(
                {
                    *scope.evidence_ids,
                    *(evidence_id for trace in proof_field_refs for evidence_id in trace.evidence_ids),
                }
            ),
            required_fact_set_hash=required_fact_set_hash,
            support_state=support_state_for_proof,
            table_outcome=table_outcome,
            feature_state=feature_state,
            review_required=review,
            conflict_code=conflict_code,
            runtime_coverage=runtime_coverage,
            coverage_result_id=coverage_result.coverage_result_id,
            review_item_ids=[item.review_id for item in coverage_reviews],
            excluded_future_refs=sorted(scope.excluded_future_refs),
            principle_coverage_refs=principle_refs,
            engine_version=ENGINE_VERSION,
            proof_fingerprint="0" * 64,
        )
        proof = proof.model_copy(
            update={
                "proof_fingerprint": canonical_hash(
                    proof.model_dump(mode="json", exclude={"proof_fingerprint"})
                )
            }
        )
        scope_outcome = scope_outcome.model_copy(update={"proof_id": proof.proof_id})
        evaluations.append(
            ScopeEvaluation(
                scope=scope,
                supports=supports,
                outcome=scope_outcome,
                manifest=scope_manifest,
                evaluation_results=results,
                coverage_input=coverage_input,
                coverage_result=coverage_result,
                review_items=coverage_reviews,
                fact_resolutions=fact_resolutions,
                dependency_resolutions=dependency_resolutions,
            )
        )
    return evaluations


def _absence_only_expression(expression: Any | None) -> bool:
    if expression is None:
        return False
    op = str(expression.op)
    if op == "absent":
        return True
    if op in {"and", "or"}:
        return bool(expression.args) and all(
            _absence_only_expression(item) for item in expression.args
        )
    return False


def aggregate_case_outcome(
    *,
    eval_id: str,
    snapshot: ObservationSnapshot,
    manifest: FeatureManifest,
    table: DecisionTable,
    scope_outcomes: Sequence[FeatureScopeOutcome],
    status_mapping: StatusMapping,
) -> tuple[FeatureCaseOutcome, FeatureCaseProof]:
    _validate_table_runtime_semantics(table)
    mode = str(table.cross_scope_aggregation_mode)
    if mode == "any_violation" and str(manifest.feature_valence) != "negative_violation":
        raise ValueError("any_violation aggregation requires negative_violation valence")
    applicable = [
        outcome
        for outcome in scope_outcomes
        if outcome.table_outcome not in {TableOutcome.NOT_APPLICABLE, TableOutcome.NOT_COVERED}
    ]
    not_covered = any(
        outcome.table_outcome == TableOutcome.NOT_COVERED for outcome in scope_outcomes
    )
    all_not_covered = bool(scope_outcomes) and all(
        outcome.table_outcome == TableOutcome.NOT_COVERED
        for outcome in scope_outcomes
    )
    absence_only_domain = _absence_only_expression(
        manifest.out_of_domain_condition
    )
    if not applicable:
        if all_not_covered and absence_only_domain:
            # An out-of-domain rule made only of absent facts describes the
            # lack of this atom's cues.  It is an applicability result, not a
            # coverage gap.
            feature_state = FeatureState.NOT_APPLICABLE
            runtime = RuntimeCoverage.NOT_APPLICABLE
            review = False
        elif all_not_covered:
            feature_state = FeatureState.UNKNOWN
            runtime = RuntimeCoverage.NOT_COVERED
            review = True
        elif str(table.empty_set_policy) == "not_applicable":
            feature_state = FeatureState.NOT_APPLICABLE
            runtime = RuntimeCoverage.NOT_APPLICABLE
            review = False
        elif str(table.empty_set_policy) == "unknown":
            feature_state = FeatureState.UNKNOWN
            runtime = RuntimeCoverage.UNKNOWN
            review = True
        else:
            raise ValueError(
                f"unsupported empty_set_policy {table.empty_set_policy!r}"
            )
    else:
        states = [outcome.feature_state for outcome in applicable]
        if mode == "explicit_custom":
            if all(state == FeatureState.PRESENT for state in states):
                feature_state = FeatureState.PRESENT
            elif all(state == FeatureState.NOT_PRESENT for state in states):
                feature_state = FeatureState.NOT_PRESENT
            else:
                feature_state = FeatureState.UNKNOWN
            review = any(outcome.review_required for outcome in applicable)
            if feature_state == FeatureState.UNKNOWN:
                review = True
            runtimes = {outcome.runtime_coverage for outcome in applicable}
            runtime = (
                RuntimeCoverage.UNKNOWN
                if feature_state == FeatureState.UNKNOWN
                else RuntimeCoverage.COVERED
            )
            if RuntimeCoverage.PARTIALLY_COVERED in runtimes:
                runtime = RuntimeCoverage.PARTIALLY_COVERED
        elif mode == "all_present":
            if FeatureState.NOT_PRESENT in states:
                feature_state = FeatureState.NOT_PRESENT
            elif FeatureState.UNKNOWN in states:
                feature_state = FeatureState.UNKNOWN
            else:
                feature_state = FeatureState.PRESENT
            review = any(outcome.review_required for outcome in applicable)
            runtimes = {outcome.runtime_coverage for outcome in applicable}
            if RuntimeCoverage.UNKNOWN in runtimes:
                runtime = (
                    RuntimeCoverage.PARTIALLY_COVERED
                    if feature_state != FeatureState.UNKNOWN
                    else RuntimeCoverage.UNKNOWN
                )
            elif RuntimeCoverage.PARTIALLY_COVERED in runtimes:
                runtime = RuntimeCoverage.PARTIALLY_COVERED
            else:
                runtime = RuntimeCoverage.COVERED
        else:
            if FeatureState.PRESENT in states:
                feature_state = FeatureState.PRESENT
            elif FeatureState.UNKNOWN in states:
                feature_state = FeatureState.UNKNOWN
            else:
                feature_state = FeatureState.NOT_PRESENT
            review = any(outcome.review_required for outcome in applicable)
            runtimes = {outcome.runtime_coverage for outcome in applicable}
            if RuntimeCoverage.UNKNOWN in runtimes:
                runtime = (
                    RuntimeCoverage.PARTIALLY_COVERED
                    if feature_state != FeatureState.UNKNOWN
                    else RuntimeCoverage.UNKNOWN
                )
            elif RuntimeCoverage.PARTIALLY_COVERED in runtimes:
                runtime = RuntimeCoverage.PARTIALLY_COVERED
            else:
                runtime = RuntimeCoverage.COVERED
        if not_covered and runtime == RuntimeCoverage.COVERED:
            # Not-covered scopes are coverage gaps, not a replacement for the
            # aggregate state of the scopes that were actually applicable.
            runtime = RuntimeCoverage.PARTIALLY_COVERED
    excluded = sorted(
        {
            ref
            for outcome in scope_outcomes
            for ref in outcome.excluded_future_refs
        }
    )
    payload = {
        "eval_id": eval_id,
        "feature_id": manifest.feature_id,
        "scope_outcomes": sorted(outcome.scope_outcome_id for outcome in scope_outcomes),
        "state": feature_state,
        "mode": mode,
        "review": review,
        "coverage": runtime,
    }
    fingerprint = canonical_hash(payload)
    case_outcome_id = f"case-outcome-{fingerprint[:24]}"
    case_outcome = FeatureCaseOutcome(
        feature_case_outcome_id=case_outcome_id,
        eval_id=eval_id,
        case_id=snapshot.case_id,
        feature_id=manifest.feature_id,
        feature_state=feature_state,
        review_required=review,
        aggregation_mode=mode,
        scope_outcome_ids=sorted(outcome.scope_outcome_id for outcome in scope_outcomes),
        runtime_coverage=runtime,
        excluded_future_refs=excluded,
        proof_id=None,
        known_at=min(
            max(
                (outcome.known_at for outcome in scope_outcomes),
                default=snapshot.decision_context.evidence_cutoff,
            ),
            snapshot.decision_context.evidence_cutoff,
        ),
        outcome_fingerprint=fingerprint,
    )
    scope_proof_ids = sorted(
        outcome.proof_id for outcome in scope_outcomes if outcome.proof_id
    )
    case_proof_id = _proof_id(
        "feature-case-proof",
        {
            "eval_id": eval_id,
            "feature_id": manifest.feature_id,
            "case_outcome": case_outcome_id,
            "scope_proof_ids": scope_proof_ids,
        },
    )
    case_proof = FeatureCaseProof(
        proof_id=case_proof_id,
        eval_id=eval_id,
        case_id=snapshot.case_id,
        decision_request_id=snapshot.decision_context.decision_request_id,
        feature_id=manifest.feature_id,
        feature_manifest_version=manifest.version,
        decision_time=snapshot.decision_context.decision_time,
        evidence_cutoff=snapshot.decision_context.evidence_cutoff,
        observation_snapshot_id=snapshot.snapshot_id,
        segmentation_id=snapshot.segmentation_snapshot.segmentation_id,
        scope_proof_ids=scope_proof_ids,
        aggregation_mode=mode,
        scope_outcome_ids=sorted(outcome.scope_outcome_id for outcome in scope_outcomes),
        feature_state=feature_state,
        review_required=review,
        runtime_coverage=runtime,
        excluded_future_refs=excluded,
        principle_coverage_refs=sorted(manifest.principle_coverage_refs),
        engine_version=ENGINE_VERSION,
        proof_fingerprint="0" * 64,
    )
    case_proof = case_proof.model_copy(
        update={
            "proof_fingerprint": canonical_hash(
                case_proof.model_dump(mode="json", exclude={"proof_fingerprint"})
            )
        }
    )
    case_outcome = case_outcome.model_copy(update={"proof_id": case_proof.proof_id})
    return case_outcome, case_proof


def evaluate_feature_bundle(
    snapshot: ObservationSnapshot,
    bundle: FeatureBundle,
    *,
    fact_dictionary: FactDictionary | None = None,
    status_mapping: StatusMapping | None = None,
    out_of_domain_scope_ids: set[str] | None = None,
) -> FeatureEvaluationBundle:
    _validate_decision_window(snapshot)
    snapshot = _ensure_domain_views(snapshot)
    facts = fact_dictionary or load_fact_dictionary()
    statuses = status_mapping or load_status_mapping()
    atom_specs = load_atom_specs()
    held_features = {
        feature_id for feature_id, spec in atom_specs.items() if spec.hold
    }
    manifests = {
        manifest.feature_id: manifest
        for manifest in bundle.manifests
        if manifest.feature_id not in held_features
    }
    tables = {
        table.feature_id: table
        for table in bundle.decision_tables
        if table.feature_id not in held_features
    }
    if set(manifests) != set(tables):
        raise ValueError("feature manifest and decision table sets do not match")
    eval_id = f"eval-{canonical_hash({'snapshot': snapshot.snapshot_id, 'bundle': bundle.bundle_digest})[:24]}"
    feature_order = _feature_evaluation_order(manifests, tables)
    all_supports: list[FeatureSupport] = []
    all_scope_outcomes: list[FeatureScopeOutcome] = []
    all_scope_manifests: list[ScopeEvidenceManifest] = []
    all_coverage_inputs: list[CoverageInput] = []
    all_coverage_results: list[CoverageResult] = []
    all_review_items: list[ReviewItem] = []
    all_proofs: list[FeatureProof] = []
    outcome_source_event_ids = {
        outcome.source_event_id for outcome in snapshot.outcomes
    }

    for feature_id in feature_order:
        manifest = manifests[feature_id]
        table = tables[feature_id]
        contexts: list[ScopeFactContext] = []
        dependency_resolutions_by_scope: dict[
            str, tuple[FeatureDependencyResolution, ...]
        ] = {}
        if feature_id in atom_specs and not atom_specs[feature_id].hold:
            spec = atom_specs[feature_id]
            contexts = [
                ScopeFactContext(
                    evaluation_scope_kind=spec.scope,
                    evaluation_scope_id=item.object_ref,
                    facts=item.facts,
                    object_ref=item.object_ref,
                    known_at=item.known_at,
                    evidence_ids=item.evidence_ids,
                    segment_ids=item.segment_ids,
                    discourse_relation_ids=item.discourse_relation_ids,
                    helper_evidence={
                        fact: item.evidence_ids for fact in item.facts
                    },
                    excluded_future_refs=item.excluded_future_refs,
                    out_of_domain=item.out_of_domain,
                    view_fact_refs=item.view_fact_refs,
                    typed_fallback_allowed=True,
                )
                for item in build_generic_scope_facts(
                    snapshot,
                    spec,
                    out_of_domain_scope_ids=out_of_domain_scope_ids,
                )
            ]
        elif table.evaluation_scope_kind == EvaluationScopeKind.CLAIM:
            for claim in sorted(snapshot.claims, key=lambda item: item.claim_id):
                contexts.append(
                    build_honesty_scope_facts(
                        snapshot,
                        snapshot.derived_domain_views.influences,
                        claim,
                        facts,
                        out_of_domain_scope_ids=out_of_domain_scope_ids,
                    )
                )
        elif table.evaluation_scope_kind == EvaluationScopeKind.EVENT:
            for event in sorted(snapshot.events, key=lambda item: item.event_id):
                if (
                    str(event.event_kind) == "speech_act"
                    and not _explicit_harmful_intent(
                        event,
                        snapshot.events,
                        snapshot.claims,
                        snapshot.propositions,
                    )
                ):
                    continue
                if (
                    feature_id == "ATOM-HARM-OCCURRED"
                    and event.event_id not in outcome_source_event_ids
                    and not _explicit_harmful_intent(
                        event,
                        snapshot.events,
                        snapshot.claims,
                        snapshot.propositions,
                    )
                ):
                    continue
                if (
                    feature_id == "ATOM-VIOLENT-HARM"
                    and event.event_id not in outcome_source_event_ids
                    and not _explicit_harmful_intent(
                        event,
                        snapshot.events,
                        snapshot.claims,
                        snapshot.propositions,
                    )
                ):
                    continue
                pre_dependency_resolutions = resolve_feature_dependencies(
                    manifest=manifest,
                    snapshot=snapshot,
                    evaluation_scope_kind=table.evaluation_scope_kind,
                    evaluation_scope_id=event.event_id,
                    scope_facts={},
                    scope_outcomes=all_scope_outcomes,
                )
                if feature_id == "ATOM-HARM-OCCURRED":
                    context = build_harm_scope_facts(
                        snapshot,
                        snapshot.derived_domain_views.harm_rights,
                        event,
                        out_of_domain_scope_ids=out_of_domain_scope_ids,
                    )
                elif feature_id == "ATOM-VIOLENT-HARM":
                    if len(pre_dependency_resolutions) != 1:
                        raise ValueError(
                            "ATOM-VIOLENT-HARM requires exactly one "
                            "resolved manifest dependency"
                        )
                    dependency = (
                        pre_dependency_resolutions[0].state or "unknown"
                    )
                    context = build_violent_scope_facts(
                        snapshot,
                        snapshot.derived_domain_views.harm_rights,
                        event,
                        dependency,
                        out_of_domain_scope_ids=out_of_domain_scope_ids,
                    )
                elif feature_id == "ATOM-UNAUTHORIZED-ACCESS":
                    context = build_unauthorized_access_scope_facts(
                        snapshot,
                        event,
                        out_of_domain_scope_ids=out_of_domain_scope_ids,
                    )
                else:
                    raise ValueError(
                        f"event-scoped feature requires a registered context builder: {feature_id}"
                    )
                contexts.append(context)
        else:
            raise ValueError(
                f"unsupported evaluation scope kind: {table.evaluation_scope_kind}"
            )
        deduped_contexts: list[ScopeFactContext] = []
        seen_scope_keys: set[tuple[str, str]] = set()
        for context in contexts:
            key = (str(context.evaluation_scope_kind), context.evaluation_scope_id)
            if key in seen_scope_keys:
                continue
            seen_scope_keys.add(key)
            deduped_contexts.append(context)
        contexts = deduped_contexts
        for context in contexts:
            dependency_resolutions_by_scope[
                context.evaluation_scope_id
            ] = resolve_feature_dependencies(
                manifest=manifest,
                snapshot=snapshot,
                evaluation_scope_kind=context.evaluation_scope_kind,
                evaluation_scope_id=context.evaluation_scope_id,
                scope_facts=context.facts,
                scope_outcomes=all_scope_outcomes,
            )
        evaluations = evaluate_table_scopes(
            snapshot=snapshot,
            bundle=bundle,
            table=table,
            manifest=manifest,
            contexts=contexts,
            fact_dictionary=facts,
            status_mapping=statuses,
            eval_id=eval_id,
            dependency_resolutions_by_scope=dependency_resolutions_by_scope,
        )
        scope_outcomes = [evaluation.outcome for evaluation in evaluations]
        all_supports.extend(
            support for evaluation in evaluations for support in evaluation.supports
        )
        all_scope_outcomes.extend(scope_outcomes)
        all_scope_manifests.extend(evaluation.manifest for evaluation in evaluations)
        all_coverage_inputs.extend(
            evaluation.coverage_input
            for evaluation in evaluations
            if evaluation.coverage_input is not None
        )
        all_coverage_results.extend(
            evaluation.coverage_result
            for evaluation in evaluations
            if evaluation.coverage_result is not None
        )
        all_review_items.extend(
            item for evaluation in evaluations for item in evaluation.review_items
        )
        # Scope proofs are created below from the same deterministic inputs.
        all_proofs.extend(
            _build_scope_proof(
                snapshot=snapshot,
                manifest=manifest,
                table=table,
                evaluation=evaluation,
                status_mapping=statuses,
                fact_dictionary=facts,
            )
            for evaluation in evaluations
        )

    # Bind each scope outcome to its final proof ID without mutating prior objects.
    proof_by_scope = {
        (proof.feature_id, proof.evaluation_scope_id): proof for proof in all_proofs
    }
    rebound_scope_outcomes = [
        outcome.model_copy(
            update={
                "proof_id": proof_by_scope[(outcome.feature_id, outcome.evaluation_scope_id)].proof_id
            }
        )
        for outcome in all_scope_outcomes
    ]
    rebound_case_outcomes: list[FeatureCaseOutcome] = []
    rebound_case_proofs: list[FeatureCaseProof] = []
    for feature_id in feature_order:
        scope_outcomes = [
            outcome for outcome in rebound_scope_outcomes if outcome.feature_id == feature_id
        ]
        manifest = manifests[feature_id]
        table = tables[feature_id]
        case_outcome, case_proof = aggregate_case_outcome(
            eval_id=eval_id,
            snapshot=snapshot,
            manifest=manifest,
            table=table,
            scope_outcomes=scope_outcomes,
            status_mapping=statuses,
        )
        rebound_case_outcomes.append(case_outcome)
        rebound_case_proofs.append(case_proof)

    versions = {
            "engine": ENGINE_VERSION,
            "contract": facts.contract_version,
            "feature_bundle": bundle.bundle_digest,
        }
    all_review_items.extend(_upstream_review_items(snapshot))
    review_by_id: dict[str, ReviewItem] = {}
    for item in all_review_items:
        existing = review_by_id.get(item.review_id)
        if existing is None or (
            item.severity == ReviewSeverity.BLOCKING
            and existing.severity != ReviewSeverity.BLOCKING
        ):
            review_by_id[item.review_id] = item
    all_review_items = [review_by_id[key] for key in sorted(review_by_id)]
    required_review_ids = {
        review_id
        for result in all_coverage_results
        for review_id in result.review_item_ids
    }
    review_gate = aggregate_review_state(
        all_review_items,
        required_review_ids=required_review_ids,
    )
    if review_gate.missing_required_review_ids:
        raise ValueError(
            "coverage results reference review items missing from the feature bundle"
        )
    result = FeatureEvaluationBundle(
        bundle_id="feature-evaluation-pending",
        observation_snapshot_id=snapshot.snapshot_id,
        segmentation_id=snapshot.segmentation_snapshot.segmentation_id,
        decision_request_id=snapshot.decision_context.decision_request_id,
        decision_time=snapshot.decision_context.decision_time,
        evidence_cutoff=snapshot.decision_context.evidence_cutoff,
        scope_evidence_manifests=all_scope_manifests,
        feature_supports=all_supports,
        feature_scope_outcomes=rebound_scope_outcomes,
        feature_case_outcomes=rebound_case_outcomes,
        feature_proofs=all_proofs,
        feature_case_proofs=rebound_case_proofs,
        versions=versions,
        bundle_fingerprint="0" * 64,
        coverage_inputs=all_coverage_inputs,
        coverage_results=all_coverage_results,
        review_items=all_review_items,
        review_gate=review_gate,
    )
    fingerprint = canonical_hash(
        result.model_dump(mode="json", exclude={"bundle_fingerprint", "bundle_id"})
    )
    result = result.model_copy(
        update={
            "bundle_id": f"feature-evaluation-{fingerprint[:24]}",
            "bundle_fingerprint": fingerprint,
        }
    )
    return deep_freeze_model(result)


def _build_scope_proof(
    *,
    snapshot: ObservationSnapshot,
    manifest: FeatureManifest,
    table: DecisionTable,
    evaluation: ScopeEvaluation,
    status_mapping: StatusMapping,
    fact_dictionary: FactDictionary,
) -> FeatureProof:
    outcome = evaluation.outcome
    referenced_helpers = sorted(
        {
            path
            for result in evaluation.evaluation_results.values()
            for path in result.referenced_facts
        }
    )
    helper_refs = _helper_fact_refs(
        referenced_helpers, fact_dictionary, evaluation.scope.object_ref
    )
    evidence_ids = _evidence_ids(
        evaluation.scope.evidence_ids,
        *(support.evidence_ids for support in evaluation.supports),
        *(
            evaluation.scope.helper_evidence.get(path, ())
            for path in referenced_helpers
        ),
    )
    fact_refs: list[FactRef] = []
    for ref in [
        *(ref for support in evaluation.supports for ref in support.fact_refs),
        *(
            ref
            for resolution in evaluation.fact_resolutions
            for ref in resolution.source_refs
        ),
        *(
            ref
            for resolution in evaluation.fact_resolutions
            for ref in resolution.source_refs
            if ref.fact_namespace == FactNamespace.DOMAIN_VIEW
        ),
        *helper_refs,
    ]:
        if ref not in fact_refs:
            fact_refs.append(ref)
    fact_refs = sorted(
        set(fact_refs),
        key=lambda item: (item.fact_namespace, item.fact_id, item.object_ref),
    )
    proof_field_paths = _proof_field_paths_by_ref(evaluation.fact_resolutions)
    proof_field_refs = _proof_field_refs(
        snapshot, fact_dictionary, fact_refs, proof_field_paths
    )
    view_fact_refs = sorted(
        {
            ref for ref in fact_refs
            if ref.fact_namespace == FactNamespace.DOMAIN_VIEW
        },
        key=lambda item: (item.fact_id, item.object_ref),
    )
    shared_fact_refs = sorted(
        {
            ref for ref in fact_refs
            if ref.fact_namespace != FactNamespace.DOMAIN_VIEW
        },
        key=lambda item: (item.fact_id, item.object_ref),
    )
    evidence_ids = sorted(
        {
            *evidence_ids,
            *(evidence_id for trace in proof_field_refs for evidence_id in trace.evidence_ids),
        }
    )
    coverage_result_id = (
        evaluation.coverage_result.coverage_result_id
        if evaluation.coverage_result is not None
        else outcome.coverage_result_id
    )
    if not coverage_result_id:
        raise ValueError("feature proof requires a coverage result")
    proof = FeatureProof(
        proof_id=outcome.proof_id or "pending",
        eval_id=outcome.eval_id,
        case_id=snapshot.case_id,
        decision_request_id=snapshot.decision_context.decision_request_id,
        feature_id=outcome.feature_id,
        feature_manifest_version=manifest.version,
        evaluation_scope_kind=outcome.evaluation_scope_kind,
        evaluation_scope_id=outcome.evaluation_scope_id,
        decision_time=snapshot.decision_context.decision_time,
        evidence_cutoff=snapshot.decision_context.evidence_cutoff,
        observation_snapshot_id=snapshot.snapshot_id,
        segmentation_id=snapshot.segmentation_snapshot.segmentation_id,
        segmentation_fingerprint=snapshot.segmentation_snapshot.segmentation_fingerprint,
        scope_evidence_manifest_id=evaluation.manifest.manifest_id,
        scope_evidence_manifest_fingerprint=evaluation.manifest.manifest_fingerprint,
        segment_ids=list(evaluation.scope.segment_ids),
        discourse_relation_ids=list(evaluation.scope.discourse_relation_ids),
        fact_graph_fingerprint=snapshot.fact_graph_fingerprint,
        view_projection_fingerprints={
            view_id: getattr(snapshot.derived_domain_views, view_id).projection_fingerprint
            for view_id in snapshot.derived_domain_views.__class__.model_fields
        },
        decision_table_id=table.decision_table_id,
        decision_table_version=table.decision_table_version,
        row_ids=sorted(outcome.row_ids),
        rule_group_ids=sorted(
            {
                group
                for row in table.rows
                if row.row_id in outcome.row_ids
                for group in row.rule_group_ids
            }
        ),
        rule_versions=_rule_versions(manifest.feature_id, outcome.row_ids),
        fact_refs=fact_refs,
        view_fact_refs=view_fact_refs,
        shared_fact_refs=shared_fact_refs,
        field_refs=proof_field_refs,
        evidence_ids=evidence_ids,
        required_fact_set_hash=canonical_hash(
            [contract.model_dump(mode="json") for contract in manifest.required_fact_sets]
        ),
        support_state=SupportState(outcome.feature_state)
        if outcome.table_outcome != TableOutcome.NOT_COVERED
        else SupportState.UNKNOWN,
        table_outcome=outcome.table_outcome,
        feature_state=outcome.feature_state,
        review_required=outcome.review_required,
        conflict_code=outcome.conflict_code,
        runtime_coverage=outcome.runtime_coverage,
        coverage_result_id=coverage_result_id,
        review_item_ids=(
            [item.review_id for item in evaluation.review_items]
            if evaluation.review_items
            else list(outcome.review_item_ids)
        ),
        excluded_future_refs=list(outcome.excluded_future_refs),
        principle_coverage_refs=sorted(manifest.principle_coverage_refs),
        engine_version=ENGINE_VERSION,
        proof_fingerprint="0" * 64,
    )
    return proof.model_copy(
        update={
            "proof_fingerprint": canonical_hash(
                proof.model_dump(mode="json", exclude={"proof_fingerprint"})
            )
        }
    )


def _schema_for(model: type[V6Model], schema_id: str) -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": schema_id,
        **model.model_json_schema(mode="serialization"),
    }


def build_scope_evidence_manifest_schema() -> dict[str, Any]:
    return _schema_for(
        ScopeEvidenceManifest, "pol2-v6-scope-evidence-manifest-v1"
    )


def build_feature_proof_schema() -> dict[str, Any]:
    return _schema_for(FeatureProof, "pol2-v6-feature-proof-v1")


def build_feature_case_proof_schema() -> dict[str, Any]:
    return _schema_for(FeatureCaseProof, "pol2-v6-feature-case-proof-v1")


def build_feature_evaluation_bundle_schema() -> dict[str, Any]:
    return _schema_for(
        FeatureEvaluationBundle, "pol2-v6-feature-evaluation-bundle-v1"
    )
