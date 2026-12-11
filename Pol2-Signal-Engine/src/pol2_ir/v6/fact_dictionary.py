from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence
from functools import lru_cache

from jsonschema import Draft202012Validator
from pydantic import Field, ValidationError, model_serializer, model_validator

from ..runtime_assets import default_runtime_root
from .contracts import (
    FactNamespace,
    CONTRACT_VERSION,
    FeatureInputSourceLayer,
    RecomputeStage,
    V6Model,
    _load_yaml,
    canonical_hash,
)


ROOT = default_runtime_root()
DEFAULT_DICTIONARY_PATH = ROOT / "rules/v6/registry/fact_dictionary.yaml"
DEFAULT_DICTIONARY_SCHEMA_PATH = ROOT / "rules/schemas/v6/fact_dictionary.schema.json"
DEFAULT_SCHEMA_PATHS = (
    ROOT / "rules/schemas/v6/semantic_segmentation.schema.json",
    ROOT / "rules/schemas/v6/observation_pass1.schema.json",
    ROOT / "rules/schemas/v6/observation_pass2.schema.json",
    ROOT / "rules/schemas/v6/observation_snapshot.schema.json",
    ROOT / "rules/schemas/v6/derived_facts.schema.json",
    ROOT / "rules/schemas/v6/domain_view_payloads.schema.json",
    ROOT / "rules/schemas/v6/feature_helper_facts.schema.json",
)
DEFAULT_SCHEMA_PATH = DEFAULT_SCHEMA_PATHS[0]

FactType = Literal[
    "string",
    "integer",
    "number",
    "boolean",
    "enum",
    "object_ref",
    "object",
    "member_set",
]
Cardinality = Literal["one", "zero_or_one", "one_or_more", "zero_or_more"]
Quantifier = Literal["exists", "all", "count_ge", "count_eq", "none", "explicit_custom"]
MissingPolicy = Literal["unknown", "not_applicable", "review", "explicit_custom"]
ConflictPolicy = Literal["to_unknown", "priority", "explicit_custom"]


class FactDictionaryEntry(V6Model):
    fact_id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_.:-]+$")
    selector: str = Field(min_length=1)
    type: FactType
    allowed_values: list[str] | None = None
    cardinality: Cardinality
    quantifier: Quantifier
    source_layer: FeatureInputSourceLayer
    required: bool
    missing_policy: MissingPolicy
    conflict_policy: ConflictPolicy
    evidence_threshold: str = Field(min_length=1)
    known_at_gate: Literal["evidence_cutoff"]
    known_at_selector: str = Field(min_length=1)
    effective_at_selector: str = Field(min_length=1)
    effective_at_fallback_selector: str | None = None
    effective_at_binding_selector: str | None = None
    effective_at_null_fallback: Literal["unknown", "decision_time"]
    legal_stages: list[RecomputeStage] = Field(min_length=1)
    supported_stages: list[RecomputeStage] = Field(min_length=1)
    description: str = Field(min_length=1)
    count_threshold: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def _entry_contract(self) -> "FactDictionaryEntry":
        if len(self.legal_stages) != len(set(self.legal_stages)):
            raise ValueError("legal_stages must be unique")
        if len(self.supported_stages) != len(set(self.supported_stages)):
            raise ValueError("supported_stages must be unique")
        if not set(self.supported_stages).issubset(set(self.legal_stages)):
            raise ValueError("supported_stages must be a subset of legal_stages")
        if self.quantifier in {"count_ge", "count_eq"}:
            if self.count_threshold is None or self.count_threshold < 1:
                raise ValueError("count quantifiers require count_threshold >= 1")
            if self.cardinality != "one_or_more" and self.type not in {
                "integer",
                "number",
            }:
                raise ValueError("count quantifiers require one_or_more cardinality")
        elif self.count_threshold is not None:
            raise ValueError("count_threshold is only valid for count quantifiers")
        if self.type == "enum":
            if not self.allowed_values:
                raise ValueError("enum facts require non-empty allowed_values")
        elif self.allowed_values is not None and self.type != "string":
            raise ValueError("allowed_values are only valid for enum or string facts")
        if self.allowed_values is not None and len(self.allowed_values) != len(
            set(self.allowed_values)
        ):
            raise ValueError("allowed_values must be unique")
        if self.allowed_values == []:
            raise ValueError("allowed_values cannot be empty")
        return self

    @model_serializer(mode="wrap")
    def _serialize_without_none(self, handler: Any) -> dict[str, Any]:
        payload = handler(self)
        return {key: value for key, value in payload.items() if value is not None}


class FactDictionary(V6Model):
    schema_version: str = Field(min_length=1)
    dictionary_id: str = Field(min_length=1)
    contract_version: str = Field(min_length=1)
    status: str = Field(min_length=1)
    entries: list[FactDictionaryEntry] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> "FactDictionary":
        ids = [entry.fact_id for entry in self.entries]
        if len(ids) != len(set(ids)):
            raise ValueError("fact_id values must be unique")
        if self.schema_version != "pol2-v6-fact-dictionary-v1":
            raise ValueError("unsupported fact dictionary schema_version")
        if self.contract_version != CONTRACT_VERSION:
            raise ValueError("fact dictionary contract_version does not match contract")
        return self

    def canonical_payload(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=True)


class FactDictionaryIssue(V6Model):
    code: str
    message: str
    fact_id: str | None = None


class FactDictionaryValidationReport(V6Model):
    ok: bool
    issues: list[FactDictionaryIssue]
    entry_count: int
    fact_dictionary_digest: str


class ParsedSelector(V6Model):
    raw: str
    kind: Literal["path", "ref"]
    type_name: str | None = None
    binding_field: str | None = None
    tokens: list[str]


class FactSchemaBundle:
    """Resolve fact selectors against all schemas allowed in the v6 fact graph."""

    def __init__(
        self,
        schemas: Sequence[Mapping[str, Any]],
        sources: Sequence[str | Path] = (),
    ) -> None:
        self.schemas = tuple(schemas)
        self.sources = tuple(str(source) for source in sources)
        if not self.schemas:
            raise ValueError("fact schema bundle cannot be empty")

    @classmethod
    def from_paths(cls, paths: Sequence[str | Path]) -> "FactSchemaBundle":
        schema_paths = tuple(Path(path) for path in paths)
        schemas = [
            json.loads(path.read_text(encoding="utf-8")) for path in schema_paths
        ]
        return cls(schemas, schema_paths)

    def resolve(self, selector: str) -> list[Mapping[str, Any]]:
        for schema in self.schemas:
            try:
                return _schema_nodes_for_selector(selector, schema)
            except ValueError:
                continue
        raise ValueError(f"selector path does not exist in schema bundle: {selector}")

    def contains(self, selector: str) -> bool:
        try:
            self.resolve(selector)
        except ValueError:
            return False
        return True


def load_fact_schema_bundle(
    paths: Sequence[str | Path] | None = None,
) -> FactSchemaBundle:
    return FactSchemaBundle.from_paths(paths or DEFAULT_SCHEMA_PATHS)


SOURCE_LAYER_TO_FACT_NAMESPACE: dict[FeatureInputSourceLayer, FactNamespace] = {
    FeatureInputSourceLayer.SHARED: FactNamespace.SHARED,
    FeatureInputSourceLayer.DERIVED: FactNamespace.DERIVED,
    FeatureInputSourceLayer.DOMAIN_VIEW: FactNamespace.DOMAIN_VIEW,
    FeatureInputSourceLayer.AUXILIARY_DERIVATION: FactNamespace.DERIVED,
    FeatureInputSourceLayer.FEATURE_OUTCOME: FactNamespace.FEATURE_OUTCOME,
}

_REF_PATTERN = re.compile(
    r"^ref\(([A-Za-z_][A-Za-z0-9_]*),\s*(?:(field)\s*=\s*)?(.+)\)$"
)


def _parse_path_tokens(path: str) -> list[str]:
    if path == "$":
        return []
    if not path.startswith("$."):
        raise ValueError("selector path must start with '$.'")
    tokens: list[str] = []
    for segment in path[2:].split("."):
        if not segment:
            raise ValueError("selector contains an empty path segment")
        while True:
            match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[\*\])?", segment)
            if match is None:
                raise ValueError(f"invalid selector segment: {segment!r}")
            tokens.append(match.group(1))
            if segment.endswith("[*]"):
                tokens.append("*")
                segment = segment[: -len("[*]")]
                if tokens[-2] == segment:
                    break
            else:
                break
    return tokens


def parse_selector(selector: str) -> ParsedSelector:
    if not isinstance(selector, str) or not selector:
        raise ValueError("selector must be a non-empty string")
    if selector == "$" or selector.startswith("$."):
        return ParsedSelector(raw=selector, kind="path", tokens=_parse_path_tokens(selector))
    match = _REF_PATTERN.fullmatch(selector)
    if match is None:
        raise ValueError("selector must be '$', '$.field', '$.items[*].field', or ref(type, field=...)")
    type_name, binding_field, value = match.groups()
    value = value.strip()
    if value == "$" or value.startswith("$."):
        tokens = _parse_path_tokens(value)
    else:
        try:
            tokens = _parse_path_tokens("$." + value)
        except ValueError as exc:
            raise ValueError("ref selector value must be a JSONPointer subset") from exc
    return ParsedSelector(
        raw=selector,
        kind="ref",
        type_name=type_name,
        binding_field=binding_field,
        tokens=tokens,
    )


def infer_fact_namespace(entry: FactDictionaryEntry) -> FactNamespace:
    if entry.source_layer == FeatureInputSourceLayer.AUXILIARY_DERIVATION:
        return FactNamespace.DERIVED
    if entry.source_layer == FeatureInputSourceLayer.DERIVED:
        return FactNamespace.DERIVED
    if entry.source_layer == FeatureInputSourceLayer.FEATURE_OUTCOME:
        return FactNamespace.FEATURE_OUTCOME
    parsed = parse_selector(entry.selector)
    subject_type = selector_subject_type(parsed)
    if subject_type in {
        "semantic_segment",
        "segment_context",
        "utterance",
        "mention",
        "span_ref",
        "discourse_relation",
    }:
        return FactNamespace.SEGMENTATION
    if subject_type in {
        "relationships",
        "harm_rights",
        "influences",
        "governance",
        "ai_roles",
        "productions",
        "ecologies",
        "repairs",
        "positive_connections",
    }:
        return FactNamespace.DOMAIN_VIEW
    return FactNamespace.SHARED


def selector_subject_type(selector: ParsedSelector | str) -> str:
    parsed = parse_selector(selector) if isinstance(selector, str) else selector
    token_roots = {
        "segments": "semantic_segment",
        "contexts": "segment_context",
        "utterances": "utterance",
        "mentions": "mention",
        "documents": "document",
        "document_sets": "document_set",
        "entities": "entity",
        "resources": "resource",
        "permission_scopes": "permission_scope",
        "memberships": "membership",
        "events": "event",
        "outcomes": "outcome",
        "claims": "claim",
        "consents": "consent",
        "authorizations": "authorization",
        "conditions": "condition",
        "edges": "edge",
        "evidence_index": "evidence_ref",
    }
    if parsed.kind == "ref" and parsed.type_name is not None:
        if (
            parsed.type_name
            in {"semantic_segmentation_snapshot", "observation_snapshot"}
            and parsed.tokens
            and parsed.tokens[0] in token_roots
        ):
            return token_roots[parsed.tokens[0]]
        return parsed.type_name
    if parsed.tokens and parsed.tokens[0] in token_roots:
        return token_roots[parsed.tokens[0]]
    return parsed.type_name or "root"


def map_source_layer(source_layer: FeatureInputSourceLayer | str) -> FactNamespace:
    layer = FeatureInputSourceLayer(source_layer)
    return SOURCE_LAYER_TO_FACT_NAMESPACE[layer]


def _resolve_schema_node(
    node: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> Mapping[str, Any]:
    current = node
    seen: set[str] = set()
    while isinstance(current, Mapping) and "$ref" in current:
        reference = current["$ref"]
        if not isinstance(reference, str) or not reference.startswith("#/$defs/"):
            raise ValueError(f"unsupported schema reference: {reference!r}")
        name = reference.removeprefix("#/$defs/")
        if name in seen:
            raise ValueError(f"schema reference cycle: {name}")
        seen.add(name)
        definitions = schema.get("$defs", {})
        if name not in definitions:
            raise ValueError(f"schema definition not found: {name}")
        current = definitions[name]
    return current


def _expand_schema_branches(
    node: Mapping[str, Any],
    schema: Mapping[str, Any],
) -> list[Mapping[str, Any]]:
    current = _resolve_schema_node(node, schema)
    branches = current.get("oneOf") or current.get("anyOf")
    if branches:
        expanded: list[Mapping[str, Any]] = []
        for branch in branches:
            expanded.extend(_expand_schema_branches(branch, schema))
        return expanded
    return [current]


def _schema_nodes_for_selector(
    selector: str,
    schema: Mapping[str, Any],
) -> list[Mapping[str, Any]]:
    parsed = parse_selector(selector)
    if parsed.kind == "ref":
        definitions = schema.get("$defs", {})
        if parsed.type_name not in definitions:
            raise ValueError(f"selector type not found: {parsed.type_name}")
        node = definitions[parsed.type_name]
    else:
        node = schema
    nodes = _expand_schema_branches(node, schema)
    for token in parsed.tokens:
        next_nodes: list[Mapping[str, Any]] = []
        for node in nodes:
            for expanded in _expand_schema_branches(node, schema):
                if token == "*":
                    if expanded.get("type") != "array" or "items" not in expanded:
                        continue
                    next_nodes.extend(
                        _expand_schema_branches(expanded["items"], schema)
                    )
                    continue
                properties = expanded.get("properties", {})
                if token not in properties:
                    all_of_properties: dict[str, Any] = {}
                    for branch in expanded.get("allOf", []):
                        resolved_branch = _resolve_schema_node(branch, schema)
                        all_of_properties.update(resolved_branch.get("properties", {}))
                    if token not in all_of_properties:
                        continue
                    next_nodes.extend(
                        _expand_schema_branches(all_of_properties[token], schema)
                    )
                else:
                    next_nodes.extend(
                        _expand_schema_branches(properties[token], schema)
                    )
        nodes = next_nodes
        if not nodes:
            raise ValueError(f"selector property not found: {token}")
    return nodes


def selector_exists_in_schema(
    selector: str,
    schema: Mapping[str, Any] | Sequence[Mapping[str, Any]],
) -> bool:
    schemas = [schema] if isinstance(schema, Mapping) else list(schema)
    for candidate in schemas:
        try:
            _schema_nodes_for_selector(selector, candidate)
            return True
        except ValueError:
            continue
    return False


def _allowed_stage_values() -> set[str]:
    return {stage.value for stage in RecomputeStage}


def _expected_schema_types(fact_type: FactType) -> set[str]:
    return {
        "string": {"string"},
        "integer": {"integer"},
        "number": {"number", "integer"},
        "boolean": {"boolean"},
        "enum": {"string"},
        "object_ref": {"string"},
        "object": {"object"},
        "member_set": {"array"},
    }[fact_type]


def fact_dictionary_digest(dictionary: FactDictionary) -> str:
    return canonical_hash(
        {
            "schema_version": dictionary.schema_version,
            "dictionary_id": dictionary.dictionary_id,
            "contract_version": dictionary.contract_version,
            "status": dictionary.status,
            "entries": [
                entry.model_dump(mode="json", exclude_none=True)
                for entry in sorted(dictionary.entries, key=lambda item: item.fact_id)
            ],
        }
    )


def validate_fact_dictionary(
    dictionary: FactDictionary,
    schemas: Sequence[Mapping[str, Any]] | None = None,
) -> FactDictionaryValidationReport:
    schema_bundle = (
        FactSchemaBundle(schemas)
        if schemas
        else load_fact_schema_bundle()
    )
    issues: list[FactDictionaryIssue] = []
    stage_values = _allowed_stage_values()
    seen_ids: set[str] = set()
    seen_selectors: dict[str, str] = {}
    for entry in dictionary.entries:
        if entry.fact_id in seen_ids:
            issues.append(
                FactDictionaryIssue(
                    code="duplicate_fact_id",
                    message=f"duplicate fact_id: {entry.fact_id}",
                    fact_id=entry.fact_id,
                )
            )
        seen_ids.add(entry.fact_id)
        if entry.selector in seen_selectors:
            issues.append(
                FactDictionaryIssue(
                    code="duplicate_selector_alias",
                    message=(
                        "selector is already owned by "
                        f"{seen_selectors[entry.selector]}"
                    ),
                    fact_id=entry.fact_id,
                )
            )
        else:
            seen_selectors[entry.selector] = entry.fact_id
        if any(stage not in stage_values for stage in entry.legal_stages):
            issues.append(
                FactDictionaryIssue(
                    code="invalid_legal_stage",
                    message="legal_stages contains an unknown stage",
                    fact_id=entry.fact_id,
                )
            )
        try:
            parsed = parse_selector(entry.selector)
        except ValueError as exc:
            issues.append(
                FactDictionaryIssue(
                    code="invalid_selector",
                    message=str(exc),
                    fact_id=entry.fact_id,
                )
            )
            continue
        inferred_namespace = infer_fact_namespace(entry)
        if entry.fact_id.startswith("segmentation.") and inferred_namespace != FactNamespace.SEGMENTATION:
            issues.append(
                FactDictionaryIssue(
                    code="fact_namespace_mismatch",
                    message="segmentation fact_id does not resolve to segmentation namespace",
                    fact_id=entry.fact_id,
                )
            )
        if entry.fact_id.startswith("shared.") and inferred_namespace != FactNamespace.SHARED:
            issues.append(
                FactDictionaryIssue(
                    code="fact_namespace_mismatch",
                    message="shared fact_id does not resolve to shared namespace",
                    fact_id=entry.fact_id,
                )
            )
        if entry.fact_id.startswith("domain_view.") and inferred_namespace != FactNamespace.DOMAIN_VIEW:
            issues.append(
                FactDictionaryIssue(
                    code="fact_namespace_mismatch",
                    message="domain_view fact_id does not resolve to domain_view namespace",
                    fact_id=entry.fact_id,
                )
            )
        try:
            nodes = schema_bundle.resolve(entry.selector)
        except ValueError:
            nodes = []
        if not nodes:
            issues.append(
                FactDictionaryIssue(
                    code="unknown_selector_path",
                    message=f"selector path does not exist: {entry.selector}",
                    fact_id=entry.fact_id,
                )
            )
            continue
        schema_types: set[str] = set()
        for node in nodes:
            schema_type = node.get("type")
            if isinstance(schema_type, str):
                schema_types.add(schema_type)
            elif isinstance(schema_type, list):
                schema_types.update(item for item in schema_type if isinstance(item, str))
        schema_types.discard("null")
        expected = _expected_schema_types(entry.type)
        if not schema_types:
            issues.append(
                FactDictionaryIssue(
                    code="type_unresolved",
                    message="selector does not resolve to a concrete schema type",
                    fact_id=entry.fact_id,
                )
            )
        elif not schema_types.issubset(expected):
            issues.append(
                FactDictionaryIssue(
                    code="type_mismatch",
                    message=f"selector type {sorted(schema_types)} does not match fact type {entry.type}",
                    fact_id=entry.fact_id,
                )
            )
        wildcard = "*" in parsed.tokens
        resolves_to_array = any(node.get("type") == "array" for node in nodes)
        multi_owner_ref = parsed.kind == "ref" and not parsed.tokens
        if (wildcard or resolves_to_array or multi_owner_ref) and entry.cardinality not in {
            "one_or_more",
            "zero_or_more",
        }:
            issues.append(
                FactDictionaryIssue(
                    code="cardinality_mismatch",
                    message="wildcard selector requires one_or_more or zero_or_more cardinality",
                    fact_id=entry.fact_id,
                )
            )
        if not wildcard and not resolves_to_array and not multi_owner_ref and entry.cardinality not in {
            "one",
            "zero_or_one",
        }:
            issues.append(
                FactDictionaryIssue(
                    code="cardinality_mismatch",
                    message="single selector requires one or zero_or_one cardinality",
                    fact_id=entry.fact_id,
                )
            )
        schema_enum_values = {
            value
            for node in nodes
            for value in node.get("enum", [])
        }
        if schema_enum_values and entry.allowed_values is None:
            issues.append(
                FactDictionaryIssue(
                    code="enum_values_required",
                    message="selector resolves to a schema enum and requires allowed_values",
                    fact_id=entry.fact_id,
                )
            )
        if entry.allowed_values is not None and schema_enum_values:
            if not set(entry.allowed_values).issubset(schema_enum_values):
                issues.append(
                    FactDictionaryIssue(
                        code="enum_mismatch",
                        message="allowed_values contains a value absent from schema enum",
                        fact_id=entry.fact_id,
                    )
                )
        if entry.quantifier in {"count_ge", "count_eq"} and entry.count_threshold is None:
            issues.append(
                FactDictionaryIssue(
                    code="count_threshold_missing",
                    message="count quantifier requires count_threshold",
                    fact_id=entry.fact_id,
                )
            )
        if entry.count_threshold is not None and entry.quantifier not in {
            "count_ge",
            "count_eq",
        }:
            issues.append(
                FactDictionaryIssue(
                    code="count_threshold_forbidden",
                    message="count_threshold is only valid for count quantifiers",
                    fact_id=entry.fact_id,
                )
            )
        timestamp_selector_fields = ["known_at_selector", "effective_at_selector"]
        if entry.effective_at_fallback_selector is not None:
            timestamp_selector_fields.append("effective_at_fallback_selector")
        for selector_field in timestamp_selector_fields:
            timestamp_selector = getattr(entry, selector_field)
            try:
                timestamp_parsed = parse_selector(timestamp_selector)
                timestamp_nodes = schema_bundle.resolve(timestamp_selector)
                timestamp_types = {
                    node_type
                    for node in timestamp_nodes
                    for node_type in (
                        [node.get("type")]
                        if isinstance(node.get("type"), str)
                        else node.get("type", [])
                    )
                    if isinstance(node_type, str)
                }
                timestamp_types.discard("null")
                if timestamp_types != {"string"}:
                    raise ValueError("timestamp selector must resolve to string")
                non_null_timestamp_nodes = [
                    node
                    for node in timestamp_nodes
                    if node.get("type") != "null"
                ]
                if not non_null_timestamp_nodes or any(
                    node.get("format") != "date-time"
                    for node in non_null_timestamp_nodes
                ):
                    raise ValueError(
                        "timestamp selector must resolve to schema format date-time"
                    )
                fact_subject = selector_subject_type(parsed)
                timestamp_subject = selector_subject_type(timestamp_parsed)
                if fact_subject == "mention" and timestamp_subject not in {
                    "semantic_segment",
                    "document",
                }:
                    raise ValueError(
                        "mention timestamp selectors must resolve through a parent segment or document"
                    )
                binding_allowed = (
                    selector_field == "effective_at_selector"
                    and entry.effective_at_binding_selector is not None
                )
                if (
                    fact_subject != "mention"
                    and not binding_allowed
                    and fact_subject not in {
                        "relationships",
                        "harm_rights",
                        "influences",
                        "governance",
                        "ai_roles",
                        "productions",
                        "ecologies",
                        "repairs",
                        "positive_connections",
                    }
                    and timestamp_subject not in {fact_subject, "root"}
                ):
                    raise ValueError(
                        "timestamp selector dependency must use the same subject or the case-level decision root"
                    )
            except ValueError as exc:
                issues.append(
                    FactDictionaryIssue(
                        code="invalid_timestamp_selector",
                        message=f"{selector_field}: {exc}",
                        fact_id=entry.fact_id,
                    )
                )
        if entry.effective_at_binding_selector is not None:
            try:
                binding_parsed = parse_selector(entry.effective_at_binding_selector)
                schema_bundle.resolve(entry.effective_at_binding_selector)
                if selector_subject_type(binding_parsed) != selector_subject_type(parsed):
                    raise ValueError(
                        "effective_at_binding_selector must bind from the owning fact subject"
                    )
            except ValueError as exc:
                issues.append(
                    FactDictionaryIssue(
                        code="invalid_effective_at_binding",
                        message=str(exc),
                        fact_id=entry.fact_id,
                    )
                )
    return FactDictionaryValidationReport(
        ok=not issues,
        issues=issues,
        entry_count=len(dictionary.entries),
        fact_dictionary_digest=fact_dictionary_digest(dictionary),
    )


def load_fact_dictionary(
    path: str | Path | None = None,
    *,
    schemas: Sequence[Mapping[str, Any]] | None = None,
) -> FactDictionary:
    if path is None and schemas is None:
        return _load_default_fact_dictionary()
    return _load_fact_dictionary_uncached(path, schemas=schemas)


@lru_cache(maxsize=1)
def _load_default_fact_dictionary() -> FactDictionary:
    return _load_fact_dictionary_uncached(None)


def _load_fact_dictionary_uncached(
    path: str | Path | None,
    *,
    schemas: Sequence[Mapping[str, Any]] | None = None,
) -> FactDictionary:
    dictionary_path = Path(path) if path is not None else DEFAULT_DICTIONARY_PATH
    raw_payload = _load_yaml(dictionary_path)
    schema_payload = json.loads(
        DEFAULT_DICTIONARY_SCHEMA_PATH.read_text(encoding="utf-8")
    )
    schema_errors = sorted(
        Draft202012Validator(schema_payload).iter_errors(raw_payload),
        key=lambda error: tuple(str(item) for item in error.absolute_path),
    )
    if schema_errors:
        detail = "; ".join(
            f"{list(error.absolute_path)}: {error.message}"
            for error in schema_errors
        )
        raise ValueError(f"fact dictionary failed JSON Schema validation: {detail}")
    dictionary = FactDictionary.model_validate(raw_payload)
    report = validate_fact_dictionary(dictionary, schemas)
    if not report.ok:
        detail = "; ".join(f"{issue.code}: {issue.message}" for issue in report.issues)
        raise ValueError(f"invalid fact dictionary: {detail}")
    return dictionary


def get_fact(dictionary: FactDictionary, fact_id: str) -> FactDictionaryEntry:
    for entry in dictionary.entries:
        if entry.fact_id == fact_id:
            return entry
    raise KeyError(f"fact not found: {fact_id}")


def validate_fact_visibility(
    entry: FactDictionaryEntry,
    *,
    known_at: datetime,
    evidence_cutoff: datetime,
) -> None:
    if entry.known_at_gate != "evidence_cutoff":
        raise ValueError("fact dictionary entry does not use evidence_cutoff gate")
    if known_at > evidence_cutoff:
        raise ValueError("fact known_at is later than evidence_cutoff")
