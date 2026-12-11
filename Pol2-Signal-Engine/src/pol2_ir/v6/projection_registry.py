from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence

from jsonschema import Draft202012Validator
from pydantic import Field, model_validator

from ..runtime_assets import default_runtime_root
from .contracts import CONTRACT_VERSION, DomainViewId, ViewStatus, V6Model, _load_yaml, canonical_hash
from .fact_dictionary import (
    FactDictionary,
    load_fact_dictionary,
    load_fact_schema_bundle,
    parse_selector,
    selector_exists_in_schema,
    selector_subject_type,
)


ROOT = default_runtime_root()
DEFAULT_REGISTRY_PATH = ROOT / "rules/v6/registry/projection_registry.yaml"
DEFAULT_REGISTRY_SCHEMA_PATH = ROOT / "rules/schemas/v6/projection_registry.schema.json"
DEFAULT_PAYLOAD_SCHEMA_PATH = ROOT / "rules/schemas/v6/domain_view_payloads.schema.json"
DOMAIN_VIEW_IDS = {view_id.value for view_id in DomainViewId}

AggregationRule = Literal[
    "first_non_null",
    "all_required_non_null",
    "set_union",
    "count_non_null",
    "none",
    "explicit_custom",
]
MissingPolicy = Literal["unknown", "not_applicable", "review", "omit", "explicit_custom"]
ConflictPolicy = Literal["to_unknown", "review", "priority", "explicit_custom"]
KnownAtRule = Literal[
    "max_required_known_at",
    "max_all_known_at",
    "source_known_at",
    "explicit_custom",
]
EffectiveAtRule = Literal[
    "not_applicable",
    "decision_time_if_effective",
    "source_effective_at",
    "explicit_custom",
]
ReviewTrigger = Literal["never", "missing_required", "conflict", "unknown"]
OutputType = Literal[
    "string",
    "integer",
    "number",
    "boolean",
    "enum",
    "object_ref",
    "string_set",
    "integer_set",
    "enum_set",
    "object_ref_set",
    "object_set",
    "count",
    "object",
]
InclusionMode = Literal["required", "supporting", "none"]
SourceKind = Literal["selector", "custom_projector"]
FieldPresence = Literal["required", "optional"]


class ProjectionFieldRule(V6Model):
    rule_id: str = Field(min_length=1)
    rule_version: str = Field(default="1", min_length=1)
    field_path: str = Field(
        min_length=1,
        pattern=r"^[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*$",
    )
    view_id: DomainViewId
    output_type: OutputType
    source_selectors: list[str] = Field(min_length=1)
    required_source_selectors: list[str] = Field(min_length=1)
    optional_source_selectors: list[str]
    aggregation_rule: AggregationRule
    missing_policy: MissingPolicy
    conflict_policy: ConflictPolicy
    known_at_rule: KnownAtRule
    effective_at_rule: EffectiveAtRule
    evidence_selector: str = Field(min_length=1)
    evidence_selectors: list[str] = Field(default_factory=list)
    proof_inclusion: InclusionMode
    fingerprint_inclusion: InclusionMode
    review_trigger: ReviewTrigger
    review_triggers: list[ReviewTrigger] = Field(default_factory=list)
    source_kind: SourceKind = "selector"
    custom_handler: str | None = None
    field_presence: FieldPresence = "required"

    @model_validator(mode="after")
    def _source_partition(self) -> "ProjectionFieldRule":
        if len(self.source_selectors) != len(set(self.source_selectors)):
            raise ValueError("source_selectors must be unique")
        if len(self.required_source_selectors) != len(set(self.required_source_selectors)):
            raise ValueError("required_source_selectors must be unique")
        if len(self.optional_source_selectors) != len(set(self.optional_source_selectors)):
            raise ValueError("optional_source_selectors must be unique")
        required = set(self.required_source_selectors)
        optional = set(self.optional_source_selectors)
        if required & optional:
            raise ValueError("required and optional source selectors must be disjoint")
        if required | optional != set(self.source_selectors):
            raise ValueError("required and optional sources must partition source_selectors")
        evidence_selectors = [self.evidence_selector, *self.evidence_selectors]
        if len(evidence_selectors) != len(set(evidence_selectors)):
            raise ValueError("evidence selectors must be unique")
        if self.source_kind == "custom_projector" and not self.custom_handler:
            raise ValueError("custom_projector rules require custom_handler")
        if self.source_kind == "selector" and self.custom_handler is not None:
            raise ValueError("selector rules cannot declare custom_handler")
        if self.review_triggers and self.review_trigger not in self.review_triggers:
            raise ValueError("review_trigger must be listed in review_triggers")
        expected_prefix = f"{self.view_id}."
        if not self.field_path.startswith(expected_prefix):
            raise ValueError("field_path must be prefixed by its view_id")
        if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_]*", self.field_path) is None:
            raise ValueError("field_path must contain exactly one non-empty dot-separated field")
        return self


class EmptyFactsPolicy(V6Model):
    trigger: bool
    view_status: Literal["not_applicable", "unknown"]
    review_required: bool

    @model_validator(mode="after")
    def _empty_state(self) -> "EmptyFactsPolicy":
        expected = "unknown" if self.trigger else "not_applicable"
        if self.view_status != expected:
            raise ValueError("empty facts trigger false/true must map to not_applicable/unknown")
        if self.trigger and not self.review_required:
            raise ValueError("triggered empty facts must require review")
        if not self.trigger and self.review_required:
            raise ValueError("not-applicable empty facts cannot require review")
        return self


class ProjectionViewDefinition(V6Model):
    view_id: DomainViewId
    field_rules: list[ProjectionFieldRule] = Field(min_length=1)
    empty_facts_policy: EmptyFactsPolicy
    depends_on_view_ids: list[DomainViewId]
    # Optional registry hooks.  ``trigger`` is a registered deterministic
    # predicate that decides whether the view applies to a snapshot.  ``projector``
    # names a registered builder for views whose payload is a composite subject
    # fact rather than one fact per field.
    trigger: str | None = None
    projector: str | None = None

    @model_validator(mode="after")
    def _view_contract(self) -> "ProjectionViewDefinition":
        if any(rule.view_id != self.view_id for rule in self.field_rules):
            raise ValueError("every field rule view_id must match its containing view")
        if self.view_id in self.depends_on_view_ids:
            raise ValueError("view cannot depend on itself")
        if len(self.depends_on_view_ids) != len(set(self.depends_on_view_ids)):
            raise ValueError("depends_on_view_ids must be unique")
        return self


class ViewStatusPolicy(V6Model):
    status: ViewStatus
    meaning: str = Field(min_length=1)
    allows_facts: bool
    review_required: bool

    @model_validator(mode="after")
    def _status_contract(self) -> "ViewStatusPolicy":
        if self.status == "complete" and (not self.allows_facts or self.review_required):
            raise ValueError("complete must allow facts and not require review")
        if self.status == "partial" and not self.allows_facts:
            raise ValueError("partial must allow facts")
        if self.status == "unknown" and (self.allows_facts or not self.review_required):
            raise ValueError("unknown must disallow facts and require review")
        if self.status == "not_applicable" and (self.allows_facts or self.review_required):
            raise ValueError("not_applicable must disallow facts and not require review")
        if self.status == "failed" and (self.allows_facts or not self.review_required):
            raise ValueError("failed must disallow facts and require review")
        return self


class ProjectionRegistry(V6Model):
    schema_version: str = Field(min_length=1)
    registry_id: str = Field(min_length=1)
    contract_version: str = Field(min_length=1)
    registry_version: str = Field(min_length=1)
    digest_algorithm: Literal["sha256_canonical_json"]
    status_policies: list[ViewStatusPolicy]
    views: list[ProjectionViewDefinition] = Field(min_length=1)

    @model_validator(mode="after")
    def _registry_contract(self) -> "ProjectionRegistry":
        if self.schema_version != "pol2-v6-projection-registry-v1":
            raise ValueError("unsupported projection registry schema_version")
        if self.contract_version != CONTRACT_VERSION:
            raise ValueError("projection registry contract_version does not match contract")
        view_ids = [view.view_id for view in self.views]
        if len(view_ids) != len(set(view_ids)):
            raise ValueError("view ids must be unique")
        if set(view_ids) != DOMAIN_VIEW_IDS:
            raise ValueError("projection registry must contain exactly the nine domain views")
        statuses = [policy.status for policy in self.status_policies]
        if set(statuses) != {status.value for status in ViewStatus}:
            raise ValueError("status_policies must cover all view statuses")
        if len(statuses) != len(set(statuses)):
            raise ValueError("status policies must be unique")
        field_paths = [
            rule.field_path for view in self.views for rule in view.field_rules
        ]
        duplicates = [path for path, count in Counter(field_paths).items() if count > 1]
        if duplicates:
            raise ValueError(f"duplicate field paths: {sorted(duplicates)}")
        rule_ids = [rule.rule_id for view in self.views for rule in view.field_rules]
        if len(rule_ids) != len(set(rule_ids)):
            raise ValueError("rule ids must be globally unique")
        for view in self.views:
            unknown = set(view.depends_on_view_ids) - set(DOMAIN_VIEW_IDS)
            if unknown:
                raise ValueError(f"unknown view dependencies: {sorted(unknown)}")
        return self


class ProjectionRegistryIssue(V6Model):
    code: str
    message: str
    rule_id: str | None = None
    view_id: str | None = None


class ProjectionRegistryValidationReport(V6Model):
    ok: bool
    issues: list[ProjectionRegistryIssue]
    view_count: int
    field_rule_count: int
    projection_registry_digest: str


_VALIDATION_CACHE: dict[tuple[str, str], ProjectionRegistryValidationReport] = {}
_DEFAULT_REGISTRY_CACHE: ProjectionRegistry | None = None


def projection_registry_digest(registry: ProjectionRegistry) -> str:
    payload = registry.model_dump(mode="json")
    payload["views"] = sorted(payload["views"], key=lambda view: view["view_id"])
    for view in payload["views"]:
        view["field_rules"] = sorted(
            view["field_rules"], key=lambda rule: rule["field_path"]
        )
    payload["status_policies"] = sorted(
        payload["status_policies"], key=lambda policy: policy["status"]
    )
    return canonical_hash(payload)


def _payload_field_schema(
    payload_schema: Mapping[str, Any],
    rule: ProjectionFieldRule,
) -> Mapping[str, Any]:
    view_name, field_name = rule.field_path.split(".", 1)
    view_schema = payload_schema.get("$defs", {}).get(view_name)
    if not isinstance(view_schema, Mapping):
        raise ValueError(f"view payload schema not found: {view_name}")
    properties = view_schema.get("properties", {})
    field_schema = properties.get(field_name)
    if not isinstance(field_schema, Mapping):
        raise ValueError(f"field is not registered in view payload schema: {rule.field_path}")
    reference = field_schema.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        resolved = payload_schema.get("$defs", {}).get(reference.rsplit("/", 1)[-1])
        if isinstance(resolved, Mapping):
            return resolved
    return field_schema


def _output_type_matches_schema(output_type: str, field_schema: Mapping[str, Any]) -> bool:
    schema_type = field_schema.get("type")
    if output_type in {"string", "enum", "object_ref"}:
        return schema_type == "string"
    if output_type in {"integer", "count"}:
        return schema_type == "integer"
    if output_type == "number":
        return schema_type in {"number", "integer"}
    if output_type == "boolean":
        return schema_type == "boolean"
    if output_type == "object":
        return schema_type == "object"
    if output_type == "object_set":
        return (
            schema_type == "array"
            and isinstance(field_schema.get("items"), Mapping)
            and (
                field_schema["items"].get("type") == "object"
                or isinstance(field_schema["items"].get("$ref"), str)
            )
        )
    if output_type.endswith("_set"):
        return schema_type == "array" and field_schema.get("items", {}).get("type") in {
            "string",
            "integer",
            "object",
        }
    return False


def _source_result_type(fact_type: str) -> str:
    return {
        "string": "string",
        "integer": "integer",
        "number": "number",
        "boolean": "boolean",
        "enum": "enum",
        "object_ref": "object_ref",
        "object": "object",
        "member_set": "set",
    }[fact_type]


def _aggregation_type_error(
    rule: ProjectionFieldRule,
    source_types: Sequence[str],
) -> str | None:
    if rule.source_kind == "custom_projector":
        if rule.aggregation_rule == "first_non_null" and rule.output_type not in {
            "string",
            "integer",
            "number",
            "boolean",
            "enum",
            "object_ref",
        }:
            return "first_non_null only supports scalar output types"
        if rule.aggregation_rule == "set_union" and not rule.output_type.endswith("_set"):
            return "set_union requires a set output type"
        if rule.aggregation_rule == "all_required_non_null" and rule.output_type not in {
            "object",
            "member_set",
        }:
            return "all_required_non_null requires a composite output type"
        return None
    unique_source_types = set(source_types)
    if rule.aggregation_rule == "first_non_null":
        if len(unique_source_types) != 1:
            return "first_non_null requires one compatible scalar source family"
        if rule.output_type != source_types[0]:
            return "first_non_null output_type must match its source type"
        if rule.output_type not in {
            "string",
            "integer",
            "number",
            "boolean",
            "enum",
            "object_ref",
        }:
            return "first_non_null only supports scalar output types"
        return None
    if rule.aggregation_rule == "set_union":
        if len(unique_source_types) != 1:
            return "set_union requires one compatible source family"
        expected_output = {
            "string": "string_set",
            "integer": "integer_set",
            "enum": "enum_set",
            "object_ref": "object_ref_set",
            "object": "object_set",
            "set": "object_ref_set",
        }.get(source_types[0])
        if expected_output is None or rule.output_type != expected_output:
            return "set_union output_type is incompatible with source type"
        return None
    if rule.aggregation_rule == "count_non_null":
        if rule.output_type != "count":
            return "count_non_null requires output_type=count"
        return None
    if rule.aggregation_rule == "all_required_non_null":
        if rule.output_type != "object":
            return "all_required_non_null requires output_type=object"
        return None
    if rule.aggregation_rule == "none":
        return None
    if rule.aggregation_rule == "explicit_custom":
        return "explicit_custom aggregation requires a registered executable handler"
    return "unsupported aggregation rule"


def get_projection_view(registry: ProjectionRegistry, view_id: str) -> ProjectionViewDefinition:
    for view in registry.views:
        if view.view_id == view_id:
            return view
    raise KeyError(f"projection view not found: {view_id}")


def get_projection_field_rule(
    registry: ProjectionRegistry,
    field_path: str,
) -> ProjectionFieldRule:
    for view in registry.views:
        for rule in view.field_rules:
            if rule.field_path == field_path:
                return rule
    raise KeyError(f"projection field not registered: {field_path}")


def validate_projected_fields(
    registry: ProjectionRegistry,
    view_id: str,
    field_names: Sequence[str],
) -> None:
    view = get_projection_view(registry, view_id)
    registered = {
        rule.field_path.split(".", 1)[1] for rule in view.field_rules
    }
    unknown = set(field_names) - registered
    if unknown:
        raise ValueError(f"unregistered projected fields for {view_id}: {sorted(unknown)}")


def validate_projection_registry(
    registry: ProjectionRegistry,
    *,
    schemas: Sequence[Mapping[str, Any]] | None = None,
    fact_dictionary: FactDictionary | None = None,
) -> ProjectionRegistryValidationReport:
    cache_key: tuple[str, str] | None = None
    if schemas is None and fact_dictionary is not None:
        cache_key = (
            projection_registry_digest(registry),
            canonical_hash(fact_dictionary.model_dump(mode="json")),
        )
        cached = _VALIDATION_CACHE.get(cache_key)
        if cached is not None:
            return cached
    schema_documents = (
        list(schemas)
        if schemas
        else list(load_fact_schema_bundle().schemas)
    )
    issues: list[ProjectionRegistryIssue] = []
    dictionary = fact_dictionary or load_fact_dictionary()
    known_fact_selectors = {entry.selector for entry in dictionary.entries}
    fact_entries_by_selector: dict[str, list[Any]] = {}
    for entry in dictionary.entries:
        fact_entries_by_selector.setdefault(entry.selector, []).append(entry)
    for selector, entries in fact_entries_by_selector.items():
        if len(entries) > 1:
            issues.append(
                ProjectionRegistryIssue(
                    code="duplicate_fact_selector_alias",
                    message=f"fact selector alias is not unique: {selector}",
                )
            )
    payload_schema = json.loads(
        DEFAULT_PAYLOAD_SCHEMA_PATH.read_text(encoding="utf-8")
    )
    view_ids = {view.view_id for view in registry.views}
    if view_ids != DOMAIN_VIEW_IDS:
        issues.append(
            ProjectionRegistryIssue(
                code="view_set_mismatch",
                message="registry does not contain exactly the nine domain views",
            )
        )
    # Registry strings are executable hooks. A typo must fail while loading or
    # building the contract bundle, not only after a matching snapshot arrives.
    from .domain_view_projectors import PROJECTORS, TRIGGERS

    for view in registry.views:
        if view.trigger is not None and view.trigger not in TRIGGERS:
            issues.append(
                ProjectionRegistryIssue(
                    code="unregistered_trigger_handler",
                    message=f"trigger handler does not exist: {view.trigger}",
                    view_id=view.view_id,
                )
            )
        if view.projector is not None:
            projector = PROJECTORS.get(view.projector)
            if projector is None or not callable(
                getattr(projector, "project", None)
            ):
                issues.append(
                    ProjectionRegistryIssue(
                        code="unregistered_projector_handler",
                        message=(
                            "projector handler does not exist: "
                            f"{view.projector}"
                        ),
                        view_id=view.view_id,
                    )
                )
        for rule in view.field_rules:
            if (
                rule.custom_handler is not None
                and rule.custom_handler not in PROJECTORS
            ):
                issues.append(
                    ProjectionRegistryIssue(
                        code="unregistered_custom_handler",
                        message=(
                            "custom projection handler does not exist: "
                            f"{rule.custom_handler}"
                        ),
                        rule_id=rule.rule_id,
                        view_id=view.view_id,
                    )
                )
    for view in registry.views:
        for dependency in view.depends_on_view_ids:
            if dependency not in view_ids:
                issues.append(
                    ProjectionRegistryIssue(
                        code="unknown_view_dependency",
                        message=f"unknown dependency: {dependency}",
                        view_id=view.view_id,
                    )
                )
    dependency_map = {
        view.view_id: set(view.depends_on_view_ids) for view in registry.views
    }
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(view_id: str) -> bool:
        if view_id in visiting:
            return False
        if view_id in visited:
            return True
        visiting.add(view_id)
        for dependency in dependency_map.get(view_id, set()):
            if not visit(dependency):
                return False
        visiting.remove(view_id)
        visited.add(view_id)
        return True

    if not all(visit(view_id) for view_id in dependency_map):
        issues.append(
            ProjectionRegistryIssue(
                code="view_dependency_cycle",
                message="domain view dependency graph contains a cycle",
            )
        )
    field_path_counts: Counter[str] = Counter()
    for view in registry.views:
        for rule in view.field_rules:
            unsupported_policies = []
            if rule.missing_policy == "explicit_custom":
                unsupported_policies.append("missing_policy=explicit_custom")
            if rule.conflict_policy in {"priority", "explicit_custom"}:
                unsupported_policies.append(
                    f"conflict_policy={rule.conflict_policy}"
                )
            if rule.known_at_rule == "explicit_custom":
                unsupported_policies.append("known_at_rule=explicit_custom")
            if rule.effective_at_rule == "explicit_custom":
                unsupported_policies.append("effective_at_rule=explicit_custom")
            if unsupported_policies:
                issues.append(
                    ProjectionRegistryIssue(
                        code="unsupported_projection_policy",
                        message=", ".join(unsupported_policies),
                        rule_id=rule.rule_id,
                        view_id=view.view_id,
                    )
                )
            field_path_counts[rule.field_path] += 1
            if field_path_counts[rule.field_path] > 1:
                issues.append(
                    ProjectionRegistryIssue(
                        code="duplicate_field_path",
                        message=f"duplicate field path: {rule.field_path}",
                        rule_id=rule.rule_id,
                        view_id=view.view_id,
                    )
                )
            try:
                field_schema = _payload_field_schema(payload_schema, rule)
                if not _output_type_matches_schema(rule.output_type, field_schema):
                    issues.append(
                        ProjectionRegistryIssue(
                            code="output_type_mismatch",
                            message="output_type is incompatible with view payload schema",
                            rule_id=rule.rule_id,
                            view_id=view.view_id,
                        )
                    )
            except ValueError as exc:
                issues.append(
                    ProjectionRegistryIssue(
                        code="field_path_unresolved",
                        message=str(exc),
                        rule_id=rule.rule_id,
                        view_id=view.view_id,
                    )
                )
            source_types: list[str] = []
            for selector in rule.source_selectors:
                if selector not in known_fact_selectors:
                    issues.append(
                        ProjectionRegistryIssue(
                            code="unregistered_source_selector",
                            message=f"source selector is absent from fact dictionary: {selector}",
                            rule_id=rule.rule_id,
                            view_id=view.view_id,
                        )
                    )
                if not selector_exists_in_schema(selector, schema_documents):
                    issues.append(
                        ProjectionRegistryIssue(
                            code="unknown_source_selector",
                            message=f"source selector does not resolve in known schemas: {selector}",
                            rule_id=rule.rule_id,
                            view_id=view.view_id,
                        )
                    )
                fact_entries = fact_entries_by_selector.get(selector, [])
                if fact_entries:
                    source_types.append(_source_result_type(fact_entries[0].type))
                for fact_entry in fact_entries:
                    if fact_entry.source_layer == "feature_outcome":
                        issues.append(
                            ProjectionRegistryIssue(
                                code="feature_layer_source_forbidden",
                                message="feature_outcome facts cannot feed domain projection",
                                rule_id=rule.rule_id,
                                view_id=view.view_id,
                            )
                        )
                    projection_stages = {
                        "segmentation",
                        "pass1",
                        "normalization",
                        "pass2",
                        "projection",
                    }
                    if not projection_stages.intersection(fact_entry.supported_stages):
                        issues.append(
                            ProjectionRegistryIssue(
                                code="downstream_only_source_forbidden",
                                message="facts require at least one projection-supporting supported stage",
                                rule_id=rule.rule_id,
                                view_id=view.view_id,
                            )
                        )
            if source_types:
                aggregation_error = _aggregation_type_error(rule, source_types)
                if aggregation_error is not None:
                    issues.append(
                        ProjectionRegistryIssue(
                            code="aggregation_type_mismatch",
                            message=aggregation_error,
                            rule_id=rule.rule_id,
                            view_id=view.view_id,
                        )
                    )
            evidence_selectors = [
                rule.evidence_selector,
                *rule.evidence_selectors,
            ]
            for evidence_selector in evidence_selectors:
                if selector_exists_in_schema(evidence_selector, schema_documents):
                    continue
                issues.append(
                    ProjectionRegistryIssue(
                        code="unknown_evidence_selector",
                        message=f"evidence selector does not resolve: {evidence_selector}",
                        rule_id=rule.rule_id,
                        view_id=view.view_id,
                    )
                )
            evidence_subject = selector_subject_type(rule.evidence_selector)
            if any(selector_subject_type(selector) == "mention" for selector in rule.source_selectors):
                if evidence_subject not in {"semantic_segment", "document"}:
                    issues.append(
                        ProjectionRegistryIssue(
                            code="mention_evidence_requires_parent",
                            message="mention evidence must resolve through a parent segment or document",
                            rule_id=rule.rule_id,
                            view_id=view.view_id,
                        )
                    )
    report = ProjectionRegistryValidationReport(
        ok=not issues,
        issues=issues,
        view_count=len(registry.views),
        field_rule_count=sum(len(view.field_rules) for view in registry.views),
        projection_registry_digest=projection_registry_digest(registry),
    )
    if cache_key is not None:
        _VALIDATION_CACHE[cache_key] = report
    return report


def load_projection_registry(
    path: str | Path | None = None,
    *,
    schemas: Sequence[Mapping[str, Any]] | None = None,
    fact_dictionary: FactDictionary | None = None,
) -> ProjectionRegistry:
    global _DEFAULT_REGISTRY_CACHE
    if path is None and schemas is None and fact_dictionary is None and _DEFAULT_REGISTRY_CACHE is not None:
        return _DEFAULT_REGISTRY_CACHE
    registry_path = Path(path) if path is not None else DEFAULT_REGISTRY_PATH
    raw = _load_yaml(registry_path)
    schema_payload = json.loads(DEFAULT_REGISTRY_SCHEMA_PATH.read_text(encoding="utf-8"))
    schema_errors = sorted(
        Draft202012Validator(schema_payload).iter_errors(raw),
        key=lambda error: tuple(str(item) for item in error.absolute_path),
    )
    if schema_errors:
        detail = "; ".join(
            f"{list(error.absolute_path)}: {error.message}"
            for error in schema_errors
        )
        raise ValueError(f"projection registry failed JSON Schema validation: {detail}")
    registry = ProjectionRegistry.model_validate(raw)
    report = validate_projection_registry(
        registry,
        schemas=schemas,
        fact_dictionary=fact_dictionary or load_fact_dictionary(),
    )
    if not report.ok:
        detail = "; ".join(f"{issue.code}: {issue.message}" for issue in report.issues)
        raise ValueError(f"invalid projection registry: {detail}")
    if path is None and schemas is None and fact_dictionary is None:
        _DEFAULT_REGISTRY_CACHE = registry
    return registry
