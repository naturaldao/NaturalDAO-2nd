from __future__ import annotations

import argparse
import json
import math
import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path
from typing import Annotated, Any, Iterable, Literal, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError, model_validator

from .confidence import ConfidencePolicy, load_confidence_policy
from .io import canonical_json, sha256_file, sha256_text
from .model_profile import load_model_profiles
from .runtime_assets import default_runtime_root
from .trace import DECISION_INPUT_CONTRACT
from .v5_contract import (
    V5_EXTRACTOR_VERSION as RELEASE_EXTRACTOR_VERSION,
    V5_MODEL_INPUT_CONTRACT as RELEASE_MODEL_INPUT_CONTRACT,
    V5_PROMPT_SHA256 as RELEASE_PROMPT_SHA256,
    V5_PROMPT_VERSION as RELEASE_PROMPT_VERSION,
)


CANDIDATE_MANIFEST_SCHEMA = "pol2-candidate-manifest-v1"
GATE_REPORT_SCHEMA = "pol2-gate-report-v1"
RELEASE_DECISION_SCHEMA = "pol2-release-decision-v1"

GATE_STATUSES = ("PASS", "HOLD", "FAIL", "PAUSE_OR_REJECT")
GATE_STAGES = ("RC0", "RC1", "RC2", "PRODUCTION")

SCHEMA_FILENAMES = {
    "candidate_manifest": "candidate_manifest.schema.json",
    "gate_report": "gate_report.schema.json",
    "release_decision": "release_decision.schema.json",
}

DEFAULT_SCHEMA_DIR = default_runtime_root() / "rules" / "schemas"

DOCUMENT_PATHS = (
    "README.md",
    "RELEASE.md",
    "outputs/PoL2_Euclid-IR_最终方案.md",
    "outputs/PoL2_Euclid-IR_开发实施方案.md",
    "outputs/PoL2_信号测试与模型验收计划.md",
    "outputs/PoL2_生产发布收口实施文档.md",
    "outputs/PoL2_v5.2_本地部署就绪交接.md",
    "reports/design_vs_implementation_flow_audit.md",
    "reports/final_implementation_audit.md",
    "reports/release_readiness.md",
)

PROMPT_PATHS = ("src/pol2_ir/v5_contract.py",)
EXTRACTOR_BINDING_PATHS = (
    "src/pol2_ir/v5_contract.py",
    "src/pol2_ir/llm_adapter.py",
)

MODEL_INPUT_CONTRACT_PATH = "rules/schemas/model_input_contract.json"
DECISION_INPUT_CONTRACT_PATH = "rules/schemas/decision_input_contract.json"
CONFIDENCE_POLICY_PATH = "config/confidence_policy.yaml"
PACKAGED_CONFIDENCE_POLICY_PATH = "src/pol2_ir/confidence_policy.yaml"
RUNTIME_REGISTRY_PATH = "rules/v0_7/rule_registry.yaml"
GATE_RUNNER_PATH = "scripts/build_v5_2_gate_report.py"
GATE_CONFIG_PATH = "config/release_gate_thresholds_v5_2.json"
RELEASE_MIN_CRITICAL_FACT_CONFIDENCE = 0.80
RELEASE_MIN_RELATION_PRESENCE_CONFIDENCE = 0.70

FIXED_SOURCE_PATHS = (
    "pyproject.toml",
    CONFIDENCE_POLICY_PATH,
    GATE_RUNNER_PATH,
    GATE_CONFIG_PATH,
    "scripts/audit_v5_2_dataset.py",
    "scripts/freeze_v5_2_dataset.py",
    "scripts/build_v5_2_candidate_manifest.py",
    "scripts/build_v5_2_document_traces.py",
    "scripts/build_v5_2_readiness_bundle.py",
    "scripts/check_v5_2_trace_robustness.py",
    "scripts/run_v5_2_holdout_eval.py",
    "scripts/verify_v5_2_readiness.py",
)

SHA256_PATTERN = r"^[0-9a-f]{64}$"
Sha256 = Annotated[str, StringConstraints(pattern=SHA256_PATTERN)]


class ReleaseContractError(ValueError):
    """Raised when a release contract or generated document is invalid."""

    def __init__(self, message: str, *, errors: Iterable[str] = ()):
        super().__init__(message)
        self.errors = tuple(errors)


def binding_hash(
    values: Mapping[str, Any],
    paths: Sequence[str],
) -> str | None:
    """Hash a reproducible set of artifact-bound source files."""

    selected = {path: values.get(path) for path in paths}
    if any(value is None for value in selected.values()):
        return None
    return sha256_text(canonical_json(selected))


def validate_release_confidence_policy(
    policy: ConfidencePolicy,
) -> ConfidencePolicy:
    errors: list[str] = []
    if policy.critical_fact_min_confidence < RELEASE_MIN_CRITICAL_FACT_CONFIDENCE:
        errors.append(
            "critical_fact_min_confidence "
            f"{policy.critical_fact_min_confidence:.6f} < "
            f"{RELEASE_MIN_CRITICAL_FACT_CONFIDENCE:.2f}"
        )
    if policy.relation_presence_min_confidence < RELEASE_MIN_RELATION_PRESENCE_CONFIDENCE:
        errors.append(
            "relation_presence_min_confidence "
            f"{policy.relation_presence_min_confidence:.6f} < "
            f"{RELEASE_MIN_RELATION_PRESENCE_CONFIDENCE:.2f}"
        )
    if errors:
        raise ReleaseContractError(
            "release confidence policy is below the hard lower bound",
            errors=errors,
        )
    return policy


def load_release_confidence_policy(
    path: str | Path | None = None,
) -> ConfidencePolicy:
    policy = load_confidence_policy(Path(path) if path is not None else None)
    return validate_release_confidence_policy(policy)


def _validation_errors(exc: ValidationError) -> list[str]:
    errors: list[str] = []
    for item in exc.errors():
        location = ".".join(str(part) for part in item.get("loc", ()))
        message = item.get("msg", "validation failed")
        if item.get("type") == "extra_forbidden":
            message = f"unexpected property {location!r}"
        errors.append(f"{location}: {message}")
    return errors


class _ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class ArtifactRef(_ContractModel):
    path: str = Field(min_length=1)
    sha256: Sha256


class GitInfo(_ContractModel):
    commit: str | None
    dirty: bool | None


class BuildInfo(_ContractModel):
    wheel: ArtifactRef | None
    lockfile: ArtifactRef | None
    sbom: ArtifactRef | None


class RuntimeInfo(_ContractModel):
    python: str | None
    swi_prolog: str | None
    euclid_mcp: str | None


class CodeVersions(_ContractModel):
    prompt_version: str = Field(min_length=1)
    extractor_version: str = Field(min_length=1)
    model_input_contract: str = Field(min_length=1)
    decision_input_contract: str = Field(min_length=1)


class ModelInfo(_ContractModel):
    profile: str | None
    provider: str | None
    endpoint: str | None
    requested_model: str | None
    response_model: str | None
    model_id: str | None
    timeout_seconds: float | None = Field(gt=0)
    api_key_env: str | None
    api_key_present: bool | None


class ArtifactHashes(_ContractModel):
    prompt: Sha256 | None
    extractor: Sha256 | None
    schema_sha256: Sha256 | None = Field(alias="schema")
    rules: Sha256 | None
    theory: Sha256 | None
    policy: Sha256 | None
    coverage_resolver: Sha256 | None
    gate_thresholds: Sha256 | None
    evaluator: Sha256 | None
    metrics: Sha256 | None
    gate_runner: Sha256 | None
    runtime_registry: Sha256 | None
    confidence_policy: Sha256 | None


class ArtifactCollections(_ContractModel):
    documents: dict[str, Sha256 | None]
    rules: dict[str, Sha256 | None]
    prompts: dict[str, Sha256 | None]
    schemas: dict[str, Sha256 | None]
    source_files: dict[str, Sha256 | None]


class ContractRef(_ContractModel):
    path: str | None
    version: str | None
    sha256: Sha256 | None


class InputContracts(_ContractModel):
    model_input: ContractRef
    decision_input: ContractRef


class TheoryScope(_ContractModel):
    theory_scope_id: str | None
    scope_decision_sha256: Sha256 | None
    hard_boundary_pack_sha256: Sha256 | None
    strategy_profile_sha256: Sha256 | None


class DataBindings(_ContractModel):
    dataset_manifest_sha256: Sha256 | None
    gold_sha256: Sha256 | None
    holdout_registry_id: str | None
    external_registry_id: str | None
    consumed: bool | None


class ExternalApproval(_ContractModel):
    approval_id: str | None
    exception_id: str | None


class TargetInfo(_ContractModel):
    hardware_fingerprint: str | None
    build_environment: str | None
    frozen_at: str | None


class CandidateManifest(_ContractModel):
    schema_version: Literal["pol2-candidate-manifest-v1"]
    candidate_id: str = Field(min_length=1)
    generated_at: str
    git: GitInfo
    build: BuildInfo
    runtime: RuntimeInfo
    versions: CodeVersions
    model: ModelInfo
    hashes: ArtifactHashes
    artifacts: ArtifactCollections
    contracts: InputContracts
    theory_scope: TheoryScope
    data: DataBindings
    external_approval: ExternalApproval
    target: TargetInfo
    gate_thresholds: dict[str, float | int | str | bool | None]
    missing: list[str]
    blockers: list[str]


def compare_metric(observed: float, operator: str, threshold: float) -> str:
    operations = {
        ">=": observed >= threshold,
        ">": observed > threshold,
        "==": observed == threshold,
        "!=": observed != threshold,
        "<=": observed <= threshold,
        "<": observed < threshold,
    }
    if operator not in operations:
        raise ValueError(f"unsupported metric operator: {operator}")
    return "PASS" if operations[operator] else "FAIL"


def metric_core_sha256(
    name: str,
    *,
    split: str,
    metric_class: str,
    numerator: int,
    denominator: int,
    observed: float,
    threshold: float,
    operator: str,
    status: str,
) -> str:
    core = {
        "name": name,
        "split": split,
        "class": metric_class,
        "numerator": numerator,
        "denominator": denominator,
        "observed": observed,
        "threshold": threshold,
        "operator": operator,
        "status": status,
    }
    return sha256_text(canonical_json(core))


class GateMetric(_ContractModel):
    name: str = Field(min_length=1)
    split: str = Field(min_length=1)
    metric_class: str = Field(alias="class", min_length=1)
    numerator: int = Field(ge=0)
    denominator: int = Field(ge=0)
    observed: float
    threshold: float
    operator: Literal[">=", ">", "==", "!=", "<=", "<"]
    status: Literal["PASS", "FAIL"]
    evidence_sha256: Sha256

    @model_validator(mode="after")
    def _status_and_evidence_are_derived(self) -> GateMetric:
        if not all(math.isfinite(value) for value in (self.observed, self.threshold)):
            raise ValueError("metric observed and threshold must be finite")
        expected_status = compare_metric(self.observed, self.operator, self.threshold)
        if self.status != expected_status:
            raise ValueError(
                f"metric status {self.status} contradicts observed/operator/threshold ({expected_status})"
            )
        expected_sha256 = metric_core_sha256(
            self.name,
            split=self.split,
            metric_class=self.metric_class,
            numerator=self.numerator,
            denominator=self.denominator,
            observed=self.observed,
            threshold=self.threshold,
            operator=self.operator,
            status=self.status,
        )
        if self.evidence_sha256 != expected_sha256:
            raise ValueError("metric evidence_sha256 does not match the canonical metric core")
        return self


class BlockingReason(_ContractModel):
    code: str = Field(min_length=1)
    scope_id: str = Field(min_length=1)
    message: str = Field(min_length=1)


class EvidenceRef(_ContractModel):
    path: str = Field(min_length=1)
    sha256: Sha256


class Signature(_ContractModel):
    key_id: str = Field(min_length=1)
    algorithm: str = Field(min_length=1)
    value: str = Field(min_length=1)


class GateReport(_ContractModel):
    schema_version: Literal["pol2-gate-report-v1"]
    gate_id: str = Field(pattern=r"^[A-Z][A-Z0-9_-]{0,31}$")
    stage: Literal["RC0", "RC1", "RC2", "PRODUCTION"]
    candidate_id: str = Field(min_length=1)
    dataset_id: str = Field(min_length=1)
    status: Literal["PASS", "HOLD", "FAIL", "PAUSE_OR_REJECT"]
    metrics: list[GateMetric]
    blocking_reasons: list[BlockingReason]
    evidence: list[EvidenceRef]
    runner_id: str = Field(min_length=1)
    signed_at: str | None
    signature: Signature | None
    failure_action: str = Field(min_length=1)

    @model_validator(mode="after")
    def _pass_is_unblocked(self) -> GateReport:
        if self.status == "PASS" and self.blocking_reasons:
            raise ValueError("PASS gate cannot contain blocking reasons")
        if self.status == "PASS" and any(metric.status != "PASS" for metric in self.metrics):
            raise ValueError("PASS gate cannot contain failed metrics")
        return self


class GateSummary(_ContractModel):
    gate_id: str = Field(pattern=r"^[A-Z][A-Z0-9_-]{0,31}$")
    stage: Literal["RC0", "RC1", "RC2", "PRODUCTION"]
    status: Literal["PASS", "HOLD", "FAIL", "PAUSE_OR_REJECT"]
    report_sha256: Sha256 | None
    metrics: list[GateMetric]


class Signatory(_ContractModel):
    name: str = Field(min_length=1)
    role: str = Field(min_length=1)
    environment: str = Field(min_length=1)
    signed_at: str
    key_id: str = Field(min_length=1)
    algorithm: str = Field(min_length=1)
    verification_tool: str = Field(min_length=1)
    signature: str = Field(min_length=1)


class Quorum(_ContractModel):
    required: int = Field(ge=0)
    approvals: int = Field(ge=0)
    satisfied: bool
    approval_roles: list[str]
    rejector_roles: list[str]


class ReleaseScope(_ContractModel):
    name: str = Field(min_length=1)
    excluded: list[str]


class ReleaseDecision(_ContractModel):
    schema_version: Literal["pol2-release-decision-v1"]
    candidate_id: str = Field(min_length=1)
    candidate_manifest_sha256: Sha256 | None
    decision_at: str
    gate_reports: list[GateSummary]
    release_status: Literal["PASS", "HOLD", "FAIL", "PAUSE_OR_REJECT"]
    go_no_go: Literal["GO", "NO_GO"]
    g6_report_sha256: Sha256 | None
    artifact_digests: dict[str, Sha256 | None]
    blocking_reasons: list[str]
    approvers: list[Signatory]
    rejectors: list[Signatory]
    quorum: Quorum
    scope: ReleaseScope
    approved_exceptions: list[str]
    review_at: str | None
    rollback_target: str | None
    canary_result: str | None
    remaining_risks: list[str]
    invalidation_conditions: list[str]
    verification_tool: str | None
    signature: Signature | None

    @model_validator(mode="after")
    def _fixed_release_mapping(self) -> ReleaseDecision:
        expected = release_status_to_go_no_go(self.release_status)
        if self.go_no_go != expected:
            raise ValueError(
                f"release_status {self.release_status} must map to {expected}, not {self.go_no_go}"
            )
        if self.gate_reports:
            expected_status = aggregate_release_status(self.gate_reports)
            if expected_status == "PASS" and self.blocking_reasons:
                expected_status = "HOLD"
            if self.release_status != expected_status:
                raise ValueError(
                    f"release_status {self.release_status} does not match gate aggregate {expected_status}"
                )
        elif self.release_status != "HOLD":
            raise ValueError("release decision without gate reports must remain HOLD")
        return self


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def document_sha256(payload: Mapping[str, Any] | Sequence[Any]) -> str:
    """Return the canonical document hash used for release evidence chaining."""

    return sha256_text(canonical_json(payload))


def _resolve_schema_path(name: str | Path, schema_dir: str | Path | None = None) -> Path:
    directory = Path(schema_dir or DEFAULT_SCHEMA_DIR).resolve()
    candidate = Path(name)
    if not candidate.is_absolute():
        candidate = directory / candidate
    if not candidate.suffix:
        candidate = candidate.with_suffix(".schema.json")
    return candidate.resolve()


def _json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _type_matches(value: Any, expected: str) -> bool:
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    return _json_type(value) == expected


def _resolve_ref(root: Mapping[str, Any], ref: str) -> Mapping[str, Any]:
    if not ref.startswith("#/"):
        raise ReleaseContractError(f"only local JSON Schema refs are supported: {ref}")
    current: Any = root
    for raw_part in ref[2:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if not isinstance(current, Mapping) or part not in current:
            raise ReleaseContractError(f"unresolved JSON Schema ref: {ref}")
        current = current[part]
    if not isinstance(current, Mapping):
        raise ReleaseContractError(f"JSON Schema ref does not resolve to an object: {ref}")
    return current


def _schema_errors(instance: Any, schema: Mapping[str, Any], root: Mapping[str, Any], path: str = "$") -> list[str]:
    if "$ref" in schema:
        return _schema_errors(instance, _resolve_ref(root, str(schema["$ref"])), root, path)

    errors: list[str] = []
    if "allOf" in schema:
        for index, item in enumerate(schema["allOf"]):
            errors.extend(_schema_errors(instance, item, root, f"{path}<allOf:{index}>"))
    if "anyOf" in schema:
        branches = [_schema_errors(instance, item, root, path) for item in schema["anyOf"]]
        if not any(not branch for branch in branches):
            errors.append(f"{path}: value does not match anyOf")
        return errors
    if "oneOf" in schema:
        branches = [_schema_errors(instance, item, root, path) for item in schema["oneOf"]]
        if sum(not branch for branch in branches) != 1:
            errors.append(f"{path}: value must match exactly one oneOf branch")
        return errors

    if "const" in schema and instance != schema["const"]:
        errors.append(f"{path}: expected const {schema['const']!r}")
    if "enum" in schema and instance not in schema["enum"]:
        errors.append(f"{path}: value is not in enum")

    expected_types = schema.get("type")
    if expected_types is not None:
        expected = [expected_types] if isinstance(expected_types, str) else list(expected_types)
        if not any(_type_matches(instance, item) for item in expected):
            errors.append(f"{path}: expected type {'|'.join(expected)}, got {_json_type(instance)}")
            return errors

    if isinstance(instance, dict):
        required = schema.get("required", [])
        for key in required:
            if key not in instance:
                errors.append(f"{path}: missing required property {key!r}")
        properties = schema.get("properties", {})
        for key, value in instance.items():
            if key in properties:
                errors.extend(_schema_errors(value, properties[key], root, f"{path}.{key}"))
                continue
            additional = schema.get("additionalProperties", True)
            if additional is False:
                errors.append(f"{path}: unexpected property {key!r}")
            elif isinstance(additional, Mapping):
                errors.extend(_schema_errors(value, additional, root, f"{path}.{key}"))
        minimum = schema.get("minProperties")
        if minimum is not None and len(instance) < minimum:
            errors.append(f"{path}: expected at least {minimum} properties")

    if isinstance(instance, list):
        minimum = schema.get("minItems")
        if minimum is not None and len(instance) < minimum:
            errors.append(f"{path}: expected at least {minimum} items")
        maximum = schema.get("maxItems")
        if maximum is not None and len(instance) > maximum:
            errors.append(f"{path}: expected at most {maximum} items")
        if schema.get("uniqueItems"):
            encoded = [canonical_json(item) for item in instance]
            if len(encoded) != len(set(encoded)):
                errors.append(f"{path}: array items must be unique")
        item_schema = schema.get("items")
        if isinstance(item_schema, Mapping):
            for index, item in enumerate(instance):
                errors.extend(_schema_errors(item, item_schema, root, f"{path}[{index}]"))

    if isinstance(instance, str):
        minimum = schema.get("minLength")
        if minimum is not None and len(instance) < minimum:
            errors.append(f"{path}: string is shorter than {minimum}")
        maximum = schema.get("maxLength")
        if maximum is not None and len(instance) > maximum:
            errors.append(f"{path}: string is longer than {maximum}")
        pattern = schema.get("pattern")
        if pattern is not None and re.search(pattern, instance) is None:
            errors.append(f"{path}: string does not match pattern {pattern}")
        if schema.get("format") == "date-time":
            try:
                datetime.fromisoformat(instance.replace("Z", "+00:00"))
            except ValueError:
                errors.append(f"{path}: invalid date-time")

    if isinstance(instance, (int, float)) and not isinstance(instance, bool):
        minimum = schema.get("minimum")
        if minimum is not None and instance < minimum:
            errors.append(f"{path}: number is below {minimum}")
        maximum = schema.get("maximum")
        if maximum is not None and instance > maximum:
            errors.append(f"{path}: number is above {maximum}")
        exclusive_minimum = schema.get("exclusiveMinimum")
        if exclusive_minimum is not None and instance <= exclusive_minimum:
            errors.append(f"{path}: number must be greater than {exclusive_minimum}")
        exclusive_maximum = schema.get("exclusiveMaximum")
        if exclusive_maximum is not None and instance >= exclusive_maximum:
            errors.append(f"{path}: number must be less than {exclusive_maximum}")

    return errors


def _validate_schema_node(node: Mapping[str, Any], path: str) -> None:
    if not isinstance(node, Mapping):
        raise ReleaseContractError(f"{path}: schema node must be an object")
    if "$ref" in node and not isinstance(node["$ref"], str):
        raise ReleaseContractError(f"{path}: $ref must be a string")
    expected_type = node.get("type")
    if expected_type is not None:
        allowed = {"object", "array", "string", "number", "integer", "boolean", "null"}
        values = [expected_type] if isinstance(expected_type, str) else expected_type
        if not isinstance(values, list) or not values or not set(values).issubset(allowed):
            raise ReleaseContractError(f"{path}: invalid JSON Schema type")
    required = node.get("required")
    if required is not None and (
        not isinstance(required, list)
        or not all(isinstance(item, str) and item for item in required)
        or len(required) != len(set(required))
    ):
        raise ReleaseContractError(f"{path}: required must be a unique string array")
    properties = node.get("properties")
    if properties is not None and not isinstance(properties, Mapping):
        raise ReleaseContractError(f"{path}: properties must be an object")
    for key, child in (properties or {}).items():
        _validate_schema_node(child, f"{path}.properties.{key}")
    items = node.get("items")
    if items is not None:
        _validate_schema_node(items, f"{path}.items")
    for keyword in ("$defs",):
        definitions = node.get(keyword)
        if definitions is not None and not isinstance(definitions, Mapping):
            raise ReleaseContractError(f"{path}: {keyword} must be an object")
        for key, child in (definitions or {}).items():
            _validate_schema_node(child, f"{path}.{keyword}.{key}")
    for keyword in ("anyOf", "oneOf", "allOf"):
        choices = node.get(keyword)
        if choices is not None:
            if not isinstance(choices, list) or not choices:
                raise ReleaseContractError(f"{path}: {keyword} must be a non-empty array")
            for index, child in enumerate(choices):
                _validate_schema_node(child, f"{path}.{keyword}[{index}]")
    pattern = node.get("pattern")
    if pattern is not None:
        if not isinstance(pattern, str):
            raise ReleaseContractError(f"{path}: pattern must be a string")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ReleaseContractError(f"{path}: invalid pattern: {exc}") from exc
    additional = node.get("additionalProperties", True)
    if additional is not True and additional is not False:
        _validate_schema_node(additional, f"{path}.additionalProperties")


def validate_schema_definition(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the JSON Schema shape used by the release contract."""

    if not isinstance(schema, Mapping):
        raise ReleaseContractError("schema must be a JSON object")
    if schema.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        raise ReleaseContractError("schema must declare JSON Schema draft 2020-12")
    if not isinstance(schema.get("$id"), str) or not schema["$id"].strip():
        raise ReleaseContractError("schema must declare a non-empty $id")
    if schema.get("type") != "object":
        raise ReleaseContractError("release schemas must describe an object")
    properties = schema.get("properties")
    if not isinstance(properties, Mapping):
        raise ReleaseContractError("schema must define properties")
    if schema.get("additionalProperties") is not False:
        raise ReleaseContractError("release schemas must reject additional top-level properties")
    _validate_schema_node(schema, "$")
    return dict(schema)


def validate_schema(
    schema: Mapping[str, Any] | str | Path,
    *,
    schema_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Load a named schema or validate an already loaded schema object."""

    if isinstance(schema, (str, Path)):
        return load_schema(schema, schema_dir=schema_dir)
    return validate_schema_definition(schema)


def load_schema(
    schema: str | Path,
    *,
    schema_dir: str | Path | None = None,
) -> dict[str, Any]:
    path = _resolve_schema_path(schema, schema_dir)
    if not path.is_file():
        raise ReleaseContractError(f"schema file does not exist: {path}")
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ReleaseContractError(f"invalid schema JSON: {path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ReleaseContractError(f"schema root must be an object: {path}")
    return validate_schema_definition(payload)


def validate_instance(
    instance: Any,
    schema: Mapping[str, Any] | str | Path,
    *,
    schema_dir: str | Path | None = None,
    raise_on_error: bool = True,
) -> list[str]:
    """Validate a JSON value against the supported local JSON Schema subset."""

    loaded = load_schema(schema, schema_dir=schema_dir) if isinstance(schema, (str, Path)) else dict(schema)
    validate_schema_definition(loaded)
    errors = _schema_errors(instance, loaded, loaded)
    if errors and raise_on_error:
        raise ReleaseContractError("; ".join(errors), errors=errors)
    return errors


def validate_document(
    document: Any,
    schema: Mapping[str, Any] | str | Path,
    *,
    schema_dir: str | Path | None = None,
) -> Any:
    validate_instance(document, schema, schema_dir=schema_dir)
    return document


validate_with_schema = validate_instance


def validate_candidate_manifest(
    document: Mapping[str, Any],
    *,
    schema_dir: str | Path | None = None,
) -> dict[str, Any]:
    try:
        model = CandidateManifest.model_validate(document)
    except ValidationError as exc:
        errors = _validation_errors(exc)
        raise ReleaseContractError("; ".join(errors), errors=errors) from exc
    normalized = model.model_dump(mode="json", by_alias=True)
    expected_blockers = candidate_manifest_blockers(normalized)
    if normalized["blockers"] != expected_blockers:
        raise ReleaseContractError(
            "candidate manifest blockers are stale; expected " + canonical_json(expected_blockers)
        )
    validate_instance(normalized, "candidate_manifest", schema_dir=schema_dir)
    return normalized


def validate_gate_report(
    document: Mapping[str, Any],
    *,
    schema_dir: str | Path | None = None,
) -> dict[str, Any]:
    try:
        model = GateReport.model_validate(document)
    except ValidationError as exc:
        errors = _validation_errors(exc)
        raise ReleaseContractError("; ".join(errors), errors=errors) from exc
    normalized = model.model_dump(mode="json", by_alias=True)
    validate_instance(normalized, "gate_report", schema_dir=schema_dir)
    return normalized


def validate_release_decision(
    document: Mapping[str, Any],
    *,
    schema_dir: str | Path | None = None,
) -> dict[str, Any]:
    try:
        model = ReleaseDecision.model_validate(document)
    except ValidationError as exc:
        errors = _validation_errors(exc)
        raise ReleaseContractError("; ".join(errors), errors=errors) from exc
    normalized = model.model_dump(mode="json", by_alias=True)
    validate_instance(normalized, "release_decision", schema_dir=schema_dir)
    return normalized


def collect_file_hashes(root: Path, paths: Iterable[str | Path]) -> tuple[dict[str, str | None], list[str]]:
    root = root.resolve()
    hashes: dict[str, str | None] = {}
    missing: list[str] = []
    for item in paths:
        path = Path(item)
        candidate = path if path.is_absolute() else root / path
        try:
            relative = candidate.resolve().relative_to(root).as_posix()
        except ValueError:
            relative = candidate.as_posix()
        if candidate.is_file():
            hashes[relative] = sha256_file(candidate)
        else:
            hashes[relative] = None
            missing.append(relative)
    return dict(sorted(hashes.items())), sorted(missing)


def _collect_tree(
    root: Path,
    relative_dir: str,
    suffixes: set[str],
    *,
    excluded_dirs: set[str] = set(),
) -> tuple[dict[str, str | None], list[str]]:
    directory = root / relative_dir
    if not directory.is_dir():
        return {}, [relative_dir]
    files = sorted(
        path
        for path in directory.rglob("*")
        if path.is_file()
        and path.suffix in suffixes
        and not any(part in excluded_dirs for part in path.relative_to(directory).parts[:-1])
    )
    return collect_file_hashes(root, files)


def _aggregate_hash(values: Mapping[str, str | None]) -> str | None:
    present = {key: value for key, value in sorted(values.items()) if value is not None}
    return sha256_text(canonical_json(present)) if present else None


def _git_metadata(root: Path) -> tuple[str | None, bool | None, list[str]]:
    missing: list[str] = []
    try:
        commit_proc = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None, None, ["git.commit", "git.dirty"]
    commit = commit_proc.stdout.strip() if commit_proc.returncode == 0 else None
    if not commit:
        missing.append("git.commit")
    try:
        status_proc = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return commit, None, ["git.dirty"] if commit else ["git.commit", "git.dirty"]
    dirty = bool(status_proc.stdout.strip()) if status_proc.returncode == 0 else None
    if dirty is None:
        missing.append("git.dirty")
    return commit, dirty, missing


def _runtime_metadata() -> tuple[dict[str, str | None], list[str]]:
    missing: list[str] = []
    python = platform.python_version()
    try:
        euclid_mcp = metadata.version("euclid-mcp")
    except metadata.PackageNotFoundError:
        euclid_mcp = None
        missing.append("runtime.euclid_mcp")
    try:
        swi_proc = subprocess.run(
            ["swipl", "--version"], capture_output=True, text=True, check=False, timeout=10
        )
        swi_text = (swi_proc.stdout or swi_proc.stderr).strip()
        swi_prolog = swi_text.splitlines()[0] if swi_proc.returncode == 0 and swi_text else None
    except (FileNotFoundError, subprocess.TimeoutExpired):
        swi_prolog = None
    if swi_prolog is None:
        missing.append("runtime.swi_prolog")
    return {"python": python, "swi_prolog": swi_prolog, "euclid_mcp": euclid_mcp}, missing


def _model_metadata(
    root: Path,
    profile_name: str | None,
    explicit: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], list[str]]:
    if explicit is not None:
        source = dict(explicit)
        selected_profile = str(source.get("profile") or profile_name or "explicit")
    else:
        profile_path = root / "config" / "model_profiles.yaml"
        if not profile_path.is_file():
            return {
                "profile": profile_name,
                "provider": None,
                "endpoint": None,
                "requested_model": None,
                "response_model": None,
                "model_id": None,
                "timeout_seconds": None,
                "api_key_env": None,
                "api_key_present": None,
            }, ["config/model_profiles.yaml"]
        try:
            default_profile, profiles = load_model_profiles(profile_path)
            selected_profile = profile_name or default_profile
            profile = profiles[selected_profile]
            source = profile.as_dict()
        except (KeyError, ValueError) as exc:
            return {
                "profile": profile_name,
                "provider": None,
                "endpoint": None,
                "requested_model": None,
                "response_model": None,
                "model_id": None,
                "timeout_seconds": None,
                "api_key_env": None,
                "api_key_present": None,
            }, [f"model.profile:{exc}"]

    api_key_env = source.get("api_key_env")
    if isinstance(api_key_env, str):
        api_key_present = bool(os.environ.get(api_key_env, "").strip())
    else:
        api_key_present = None
    result = {
        "profile": selected_profile,
        "provider": source.get("provider"),
        "endpoint": source.get("endpoint"),
        "requested_model": source.get("requested_model") or source.get("request_model"),
        "response_model": source.get("response_model"),
        "model_id": source.get("model_id"),
        "timeout_seconds": source.get("timeout_seconds"),
        "api_key_env": api_key_env,
        "api_key_present": api_key_present,
    }
    missing = [f"model.{key}" for key, value in result.items() if value is None]
    if api_key_present is False:
        missing.append(f"model.api_key_present:{api_key_env or 'unknown'}")
    return result, missing


def _contract_ref(
    value: Mapping[str, Any] | str | Path | None,
    label: str,
    *,
    root: Path | None = None,
    expected_contract_id: str | None = None,
) -> tuple[dict[str, str | None], list[str]]:
    if value is None:
        return {"path": None, "version": None, "sha256": None}, [f"contracts.{label}"]
    if isinstance(value, (str, Path)):
        path = Path(value)
        if not path.is_absolute() and root is not None:
            path = root / path
        try:
            relative = path.resolve().relative_to(root.resolve()).as_posix() if root is not None else path.as_posix()
        except ValueError:
            relative = path.resolve().as_posix() if root is not None else path.as_posix()
        if not path.is_file():
            return {
                "path": relative,
                "version": expected_contract_id,
                "sha256": None,
            }, [f"contracts.{label}:{relative}"]
        try:
            contract = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ReleaseContractError(f"invalid {label} contract JSON: {relative}: {exc}") from exc
        if not isinstance(contract, Mapping):
            raise ReleaseContractError(f"{label} contract must be a JSON object: {relative}")
        contract_id = contract.get("contract_id")
        contract_type = contract.get("contract_type")
        if not isinstance(contract_id, str) or not contract_id:
            raise ReleaseContractError(f"{label} contract is missing contract_id: {relative}")
        if expected_contract_id is not None and contract_id != expected_contract_id:
            raise ReleaseContractError(
                f"{label} contract id mismatch: expected {expected_contract_id}, got {contract_id}"
            )
        if contract_type != label:
            raise ReleaseContractError(
                f"{label} contract type mismatch: expected {label!r}, got {contract_type!r}"
            )
        if not isinstance(contract.get("contract_version"), str) or not contract["contract_version"]:
            raise ReleaseContractError(f"{label} contract is missing contract_version: {relative}")
        if not isinstance(contract.get("canonicalization"), str) or not contract["canonicalization"]:
            raise ReleaseContractError(f"{label} contract is missing canonicalization: {relative}")
        explanation_fields = (
            ("root_fields", "utterance_fields")
            if label == "model_input"
            else ("required_fields",)
        )
        for field in explanation_fields:
            values = contract.get(field)
            if not isinstance(values, list) or not all(isinstance(item, str) and item for item in values):
                raise ReleaseContractError(f"{label} contract has invalid {field}: {relative}")
        return {"path": relative, "version": contract_id, "sha256": sha256_file(path)}, []
    payload = dict(value)
    version = payload.get("contract_id") or payload.get("version")
    digest = payload.get("sha256")
    if digest is None:
        digest = sha256_text(canonical_json(payload))
    missing = [] if version is not None else [f"contracts.{label}.version"]
    path = payload.get("path")
    return {
        "path": str(path) if path is not None else None,
        "version": str(version) if version is not None else None,
        "sha256": str(digest),
    }, missing


def _nullable_mapping(
    value: Mapping[str, Any] | None,
    keys: Sequence[str],
    prefix: str,
) -> tuple[dict[str, Any], list[str]]:
    source = dict(value or {})
    result = {key: source.get(key) for key in keys}
    missing = [f"{prefix}.{key}" for key, item in result.items() if item is None]
    return result, missing


def _hardware_fingerprint() -> str:
    return "|".join(
        item
        for item in (
            platform.platform(),
            platform.machine(),
            platform.processor(),
        )
        if item
    )


def candidate_manifest_blockers(manifest: Mapping[str, Any]) -> list[str]:
    """Return deterministic reasons why a manifest is not release-ready."""

    blockers = {str(item) for item in manifest.get("missing", []) if item}
    git = manifest.get("git") or {}
    runtime = manifest.get("runtime") or {}
    model = manifest.get("model") or {}
    if not git.get("commit"):
        blockers.add("git.commit")
    if git.get("dirty") is not False:
        blockers.add("git.dirty")
    if not runtime.get("swi_prolog"):
        blockers.add("runtime.swi_prolog")
    api_key_env = model.get("api_key_env")
    if model.get("api_key_present") is not True:
        blockers.add(
            "model.api_key_present:" + (str(api_key_env) if api_key_env else "unknown")
        )
    return sorted(blockers)


def build_candidate_manifest(
    root: str | Path | None = None,
    *,
    candidate_id: str | None = None,
    model_profile: str | None = None,
    model_metadata: Mapping[str, Any] | None = None,
    model_input_contract: Mapping[str, Any] | str | Path | None = None,
    decision_input_contract: Mapping[str, Any] | str | Path | None = None,
    theory_scope: Mapping[str, Any] | None = None,
    data: Mapping[str, Any] | None = None,
    external_approval: Mapping[str, Any] | None = None,
    target: Mapping[str, Any] | None = None,
    gate_thresholds: Mapping[str, Any] | None = None,
    wheel: str | Path | None = None,
    lockfile: str | Path | None = None,
    sbom: str | Path | None = None,
    generated_at: str | None = None,
    schema_dir: str | Path | None = None,
    output: str | Path | None = None,
    out: str | Path | None = None,
) -> dict[str, Any]:
    """Build a candidate manifest without pretending missing evidence exists."""

    root_path = Path(root or Path.cwd()).resolve()
    timestamp = generated_at or _utc_now()
    missing: list[str] = []
    confidence_paths = (
        root_path / CONFIDENCE_POLICY_PATH,
        root_path / PACKAGED_CONFIDENCE_POLICY_PATH,
    )
    loaded_confidence_digests: list[str] = []
    for policy_path in confidence_paths:
        if not policy_path.is_file():
            continue
        try:
            load_release_confidence_policy(policy_path)
        except (OSError, ValueError, KeyError, TypeError):
            missing.append("confidence_policy.minimum")
        loaded_confidence_digests.append(sha256_file(policy_path))
    if (
        len(loaded_confidence_digests) == 2
        and len(set(loaded_confidence_digests)) != 1
    ):
        missing.append("confidence_policy.copy_mismatch")

    git_commit, git_dirty, git_missing = _git_metadata(root_path)
    missing.extend(git_missing)

    if wheel is None:
        wheel_candidates = sorted((root_path / "dist").glob("*.whl"), key=lambda item: item.name)
        wheel_path = wheel_candidates[-1] if wheel_candidates else None
    else:
        wheel_path = Path(wheel)
        if not wheel_path.is_absolute():
            wheel_path = root_path / wheel_path
    wheel_ref: ArtifactRef | None
    if wheel_path is not None and wheel_path.is_file():
        wheel_ref = ArtifactRef(
            path=wheel_path.resolve().relative_to(root_path).as_posix()
            if wheel_path.resolve().is_relative_to(root_path)
            else wheel_path.resolve().as_posix(),
            sha256=sha256_file(wheel_path),
        )
    else:
        wheel_ref = None
        missing.append("build.wheel")

    lock_path = Path(lockfile) if lockfile is not None else root_path / "uv.lock"
    if not lock_path.is_absolute():
        lock_path = root_path / lock_path
    lock_ref: ArtifactRef | None
    if lock_path.is_file():
        lock_ref = ArtifactRef(
            path=lock_path.resolve().relative_to(root_path).as_posix()
            if lock_path.resolve().is_relative_to(root_path)
            else lock_path.resolve().as_posix(),
            sha256=sha256_file(lock_path),
        )
    else:
        lock_ref = None
        missing.append("build.lockfile")

    sbom_path = Path(sbom) if sbom is not None else root_path / "reports" / "sbom.cdx.json"
    if not sbom_path.is_absolute():
        sbom_path = root_path / sbom_path
    sbom_ref: ArtifactRef | None
    if sbom_path.is_file():
        sbom_ref = ArtifactRef(
            path=sbom_path.resolve().relative_to(root_path).as_posix()
            if sbom_path.resolve().is_relative_to(root_path)
            else sbom_path.resolve().as_posix(),
            sha256=sha256_file(sbom_path),
        )
    else:
        sbom_ref = None
        missing.append("build.sbom")

    runtime, runtime_missing = _runtime_metadata()
    missing.extend(runtime_missing)
    model, model_missing = _model_metadata(root_path, model_profile, model_metadata)
    missing.extend(model_missing)

    documents, missing_documents = collect_file_hashes(root_path, DOCUMENT_PATHS)
    rules, missing_rules = _collect_tree(
        root_path, "rules", {".yaml", ".euclid"}, excluded_dirs={"schemas"}
    )
    prompts, missing_prompts = collect_file_hashes(root_path, PROMPT_PATHS)
    schemas, missing_schemas = _collect_tree(root_path, "rules/schemas", {".json", ".yaml"})
    fixed_sources, missing_sources = collect_file_hashes(root_path, FIXED_SOURCE_PATHS)
    package_sources, missing_package_sources = _collect_tree(
        root_path, "src/pol2_ir", {".py", ".yaml", ".json"}
    )
    sources = {**fixed_sources, **package_sources}
    missing.extend(missing_documents)
    missing.extend(missing_rules)
    missing.extend(missing_prompts)
    missing.extend(missing_schemas)
    missing.extend(missing_sources)
    missing.extend(missing_package_sources)

    artifacts = ArtifactCollections(
        documents=documents,
        rules=rules,
        prompts=prompts,
        schemas=schemas,
        source_files=sources,
    )
    if model_input_contract is None:
        model_input_contract = MODEL_INPUT_CONTRACT_PATH
    if decision_input_contract is None:
        decision_input_contract = DECISION_INPUT_CONTRACT_PATH
    model_input_ref, missing_model_contract = _contract_ref(
        model_input_contract,
        "model_input",
        root=root_path,
        expected_contract_id=RELEASE_MODEL_INPUT_CONTRACT,
    )
    decision_input_ref, missing_decision_contract = _contract_ref(
        decision_input_contract,
        "decision_input",
        root=root_path,
        expected_contract_id=DECISION_INPUT_CONTRACT,
    )
    missing.extend(missing_model_contract)
    missing.extend(missing_decision_contract)

    scope_data, scope_missing = _nullable_mapping(
        theory_scope,
        (
            "theory_scope_id",
            "scope_decision_sha256",
            "hard_boundary_pack_sha256",
            "strategy_profile_sha256",
        ),
        "theory_scope",
    )
    data_bindings, data_missing = _nullable_mapping(
        data,
        ("dataset_manifest_sha256", "gold_sha256", "holdout_registry_id", "external_registry_id", "consumed"),
        "data",
    )
    external, external_missing = _nullable_mapping(
        external_approval, ("approval_id", "exception_id"), "external_approval"
    )
    missing.extend(scope_missing)
    missing.extend(data_missing)
    missing.extend(external_missing)

    thresholds = dict(gate_thresholds or {})
    if not thresholds:
        missing.append("gate_thresholds")
    for key, minimum in (
        (
            "critical_fact_min_confidence",
            RELEASE_MIN_CRITICAL_FACT_CONFIDENCE,
        ),
        (
            "relation_presence_min_confidence",
            RELEASE_MIN_RELATION_PRESENCE_CONFIDENCE,
        ),
    ):
        if key not in thresholds:
            continue
        try:
            threshold = float(thresholds[key])
        except (TypeError, ValueError):
            missing.append(f"confidence_policy.{key}")
            continue
        if threshold < minimum:
            missing.append(f"confidence_policy.{key}")

    target_data = dict(target or {})
    target_data.setdefault("hardware_fingerprint", _hardware_fingerprint())
    target_data.setdefault("build_environment", platform.python_implementation())
    target_values, target_missing = _nullable_mapping(
        target_data, ("hardware_fingerprint", "build_environment", "frozen_at"), "target"
    )
    missing.extend(target_missing)

    aggregate_hashes = ArtifactHashes(
        prompt=RELEASE_PROMPT_SHA256 if prompts.get(PROMPT_PATHS[0]) is not None else None,
        extractor=binding_hash(sources, EXTRACTOR_BINDING_PATHS),
        schema_sha256=_aggregate_hash(schemas),
        rules=_aggregate_hash(rules),
        theory=sources.get("src/pol2_ir/theory.py"),
        policy=sources.get("src/pol2_ir/policy.py"),
        coverage_resolver=sources.get("src/pol2_ir/coverage_resolver.py"),
        gate_thresholds=sha256_text(canonical_json(thresholds)) if thresholds else None,
        evaluator=sources.get("src/pol2_ir/evaluate.py"),
        metrics=sources.get("src/pol2_ir/evaluate.py"),
        gate_runner=sources.get(GATE_RUNNER_PATH),
        runtime_registry=rules.get(RUNTIME_REGISTRY_PATH),
        confidence_policy=sources.get(CONFIDENCE_POLICY_PATH),
    )
    hash_fields = (
        "prompt",
        "extractor",
        "schema_sha256",
        "rules",
        "theory",
        "policy",
        "coverage_resolver",
        "gate_thresholds",
        "evaluator",
        "metrics",
        "gate_runner",
        "runtime_registry",
        "confidence_policy",
    )
    for key in hash_fields:
        if getattr(aggregate_hashes, key) is None:
            missing.append(f"hashes.{'schema' if key == 'schema_sha256' else key}")

    default_id = (
        f"candidate-{git_commit[:12]}" + ("-dirty" if git_dirty else "")
        if git_commit
        else "candidate-unknown"
    )
    manifest = CandidateManifest(
        schema_version=CANDIDATE_MANIFEST_SCHEMA,
        candidate_id=candidate_id or os.environ.get("POL2_CANDIDATE_ID") or default_id,
        generated_at=timestamp,
        git=GitInfo(commit=git_commit, dirty=git_dirty),
        build=BuildInfo(wheel=wheel_ref, lockfile=lock_ref, sbom=sbom_ref),
        runtime=RuntimeInfo(**runtime),
        versions=CodeVersions(
            prompt_version=RELEASE_PROMPT_VERSION,
            extractor_version=RELEASE_EXTRACTOR_VERSION,
            model_input_contract=RELEASE_MODEL_INPUT_CONTRACT,
            decision_input_contract=DECISION_INPUT_CONTRACT,
        ),
        model=ModelInfo(**model),
        hashes=aggregate_hashes,
        artifacts=artifacts,
        contracts=InputContracts(
            model_input=ContractRef(**model_input_ref),
            decision_input=ContractRef(**decision_input_ref),
        ),
        theory_scope=TheoryScope(**scope_data),
        data=DataBindings(**data_bindings),
        external_approval=ExternalApproval(**external),
        target=TargetInfo(**target_values),
        gate_thresholds=thresholds,
        missing=sorted(set(missing)),
        blockers=[],
    )
    payload = manifest.model_dump(mode="json", by_alias=True)
    payload["blockers"] = candidate_manifest_blockers(payload)
    payload = validate_candidate_manifest(payload, schema_dir=schema_dir)
    destination = out or output
    if out is not None and output is not None and Path(out) != Path(output):
        raise ReleaseContractError("output and out must refer to the same path when both are supplied")
    if destination is not None:
        write_json(destination, payload)
    return payload


generate_candidate_manifest = build_candidate_manifest
candidate_manifest = build_candidate_manifest


def normalize_gate_status(status: str) -> str:
    normalized = status.strip().upper()
    if normalized not in GATE_STATUSES:
        raise ReleaseContractError(f"invalid gate status: {status!r}")
    return normalized


def release_status_to_go_no_go(status: str) -> str:
    normalized = normalize_gate_status(status)
    return "GO" if normalized == "PASS" else "NO_GO"


map_release_status = release_status_to_go_no_go


def aggregate_release_status(gates: Iterable[Mapping[str, Any] | GateReport | GateSummary | str]) -> str:
    statuses: list[str] = []
    for gate in gates:
        if isinstance(gate, str):
            statuses.append(normalize_gate_status(gate))
        else:
            status = gate.status if isinstance(gate, (GateReport, GateSummary)) else gate.get("status")
            if not isinstance(status, str):
                raise ReleaseContractError("gate is missing a status")
            statuses.append(normalize_gate_status(status))
    if not statuses:
        return "HOLD"
    for status in ("PAUSE_OR_REJECT", "FAIL", "HOLD", "PASS"):
        if status in statuses:
            return status
    raise ReleaseContractError("no valid gate statuses")


gate_statuses_to_release_status = aggregate_release_status
release_status_from_gate_statuses = aggregate_release_status


def build_gate_metric(
    name: str,
    *,
    split: str,
    metric_class: str,
    numerator: int,
    denominator: int,
    threshold: float,
    operator: str = ">=",
    observed: float | None = None,
    status: str | None = None,
    evidence_sha256: str | None = None,
) -> dict[str, Any]:
    if observed is None:
        if denominator <= 0:
            raise ReleaseContractError("denominator must be positive when observed is omitted")
        observed = numerator / denominator
    computed_status = compare_metric(float(observed), operator, float(threshold))
    if status is not None and normalize_gate_status(status) not in {"PASS", "FAIL"}:
        raise ReleaseContractError("metric status must be PASS or FAIL")
    if status is not None and status.strip().upper() != computed_status:
        raise ReleaseContractError("metric status contradicts observed value and operator")
    core = {
        "name": name,
        "split": split,
        "class": metric_class,
        "numerator": numerator,
        "denominator": denominator,
        "observed": float(observed),
        "threshold": float(threshold),
        "operator": operator,
        "status": computed_status,
    }
    core["evidence_sha256"] = evidence_sha256 or metric_core_sha256(
        name,
        split=split,
        metric_class=metric_class,
        numerator=numerator,
        denominator=denominator,
        observed=float(observed),
        threshold=float(threshold),
        operator=operator,
        status=computed_status,
    )
    return GateMetric.model_validate(core).model_dump(mode="json", by_alias=True)


make_gate_metric = build_gate_metric


def _coerce_blocking_reason(value: Mapping[str, Any] | str, *, gate_id: str) -> dict[str, str]:
    if isinstance(value, str):
        return {"code": "GATE_BLOCKED", "scope_id": gate_id, "message": value}
    return BlockingReason.model_validate(value).model_dump(mode="json")


def build_gate_report(
    *,
    gate_id: str,
    candidate_id: str,
    metrics: Sequence[Mapping[str, Any] | GateMetric] = (),
    stage: str = "RC0",
    dataset_id: str = "unspecified",
    status: str | None = None,
    blocking_reasons: Sequence[Mapping[str, Any] | str] = (),
    evidence: Sequence[Mapping[str, Any]] = (),
    runner_id: str | None = None,
    signed_at: str | None = None,
    signature: Mapping[str, Any] | None = None,
    failure_action: str | None = None,
    schema_dir: str | Path | None = None,
) -> dict[str, Any]:
    normalized_stage = stage.strip().upper()
    if normalized_stage not in GATE_STAGES:
        raise ReleaseContractError(f"invalid gate stage: {stage!r}")
    normalized_metrics: list[dict[str, Any]] = []
    for metric in metrics:
        payload = metric.model_dump(mode="json", by_alias=True) if isinstance(metric, GateMetric) else dict(metric)
        if "class_name" in payload and "class" not in payload:
            payload["class"] = payload.pop("class_name")
        if "observed" not in payload or "status" not in payload or "evidence_sha256" not in payload:
            payload = build_gate_metric(
                payload["name"],
                split=payload["split"],
                metric_class=payload.get("class", "unspecified"),
                numerator=payload["numerator"],
                denominator=payload["denominator"],
                threshold=payload["threshold"],
                operator=payload.get("operator", ">="),
                observed=payload.get("observed"),
                status=payload.get("status"),
                evidence_sha256=payload.get("evidence_sha256"),
            )
        normalized_metrics.append(GateMetric.model_validate(payload).model_dump(mode="json", by_alias=True))

    normalized_reasons = [_coerce_blocking_reason(item, gate_id=gate_id) for item in blocking_reasons]
    if status is None:
        if any(item["status"] == "FAIL" for item in normalized_metrics):
            normalized_status = "FAIL"
        elif normalized_reasons:
            normalized_status = "HOLD"
        else:
            normalized_status = "PASS"
    else:
        normalized_status = normalize_gate_status(status)

    signature_payload = Signature.model_validate(signature).model_dump(mode="json") if signature else None
    if signature_payload is not None and signed_at is None:
        signed_at = _utc_now()
    payload = GateReport(
        schema_version=GATE_REPORT_SCHEMA,
        gate_id=gate_id,
        stage=normalized_stage,
        candidate_id=candidate_id,
        dataset_id=dataset_id,
        status=normalized_status,
        metrics=[GateMetric.model_validate(item) for item in normalized_metrics],
        blocking_reasons=[BlockingReason.model_validate(item) for item in normalized_reasons],
        evidence=[EvidenceRef.model_validate(item) for item in evidence],
        runner_id=runner_id or os.environ.get("POL2_RELEASE_RUNNER_ID") or "pol2-ir-release-v1",
        signed_at=signed_at,
        signature=Signature.model_validate(signature_payload) if signature_payload else None,
        failure_action=failure_action or ("none" if normalized_status == "PASS" else "NO_GO"),
    ).model_dump(mode="json", by_alias=True)
    return validate_gate_report(payload, schema_dir=schema_dir)


def _normalize_signatories(values: Sequence[Mapping[str, Any] | Signatory]) -> list[dict[str, Any]]:
    return [
        value.model_dump(mode="json") if isinstance(value, Signatory) else Signatory.model_validate(value).model_dump(mode="json")
        for value in values
    ]


def build_release_decision(
    gate_reports: Sequence[Mapping[str, Any] | GateReport],
    *,
    candidate_id: str | None = None,
    candidate_manifest: Mapping[str, Any] | None = None,
    candidate_manifest_sha256: str | None = None,
    g6_report: Mapping[str, Any] | GateReport | None = None,
    g6_report_sha256: str | None = None,
    artifact_digests: Mapping[str, str | None] | None = None,
    approvers: Sequence[Mapping[str, Any] | Signatory] = (),
    rejectors: Sequence[Mapping[str, Any] | Signatory] = (),
    required_approvals: int = 0,
    scope: Mapping[str, Any] | None = None,
    approved_exceptions: Sequence[str] = (),
    review_at: str | None = None,
    rollback_target: str | None = None,
    canary_result: str | None = None,
    remaining_risks: Sequence[str] = (),
    invalidation_conditions: Sequence[str] = (),
    verification_tool: str | None = None,
    signature: Mapping[str, Any] | None = None,
    decision_at: str | None = None,
    release_status: str | None = None,
    schema_dir: str | Path | None = None,
) -> dict[str, Any]:
    normalized_manifest = (
        validate_candidate_manifest(candidate_manifest, schema_dir=schema_dir)
        if candidate_manifest is not None
        else None
    )
    manifest_blockers: set[str] = {"candidate_manifest:missing"}
    artifact_digest_values = dict(artifact_digests or {})
    if normalized_manifest is not None:
        manifest_blockers.clear()
        manifest_blockers.update(candidate_manifest_blockers(normalized_manifest))
        computed_manifest_sha256 = document_sha256(normalized_manifest)
        if candidate_manifest_sha256 is not None and candidate_manifest_sha256 != computed_manifest_sha256:
            raise ReleaseContractError(
                "candidate manifest SHA-256 does not match candidate_manifest"
            )
        candidate_manifest_sha256 = computed_manifest_sha256
        derived_digests = {
            "wheel": ((normalized_manifest.get("build") or {}).get("wheel") or {}).get("sha256"),
            "lockfile": ((normalized_manifest.get("build") or {}).get("lockfile") or {}).get("sha256"),
            "sbom": ((normalized_manifest.get("build") or {}).get("sbom") or {}).get("sha256"),
            "runtime_registry": (normalized_manifest.get("hashes") or {}).get("runtime_registry"),
        }
        for name, digest in derived_digests.items():
            if digest is None:
                continue
            if name in artifact_digest_values and artifact_digest_values[name] != digest:
                raise ReleaseContractError(f"artifact_digests.{name} conflicts with candidate manifest")
            artifact_digest_values[name] = digest

    normalized_gates = [
        validate_gate_report(
            gate.model_dump(mode="json", by_alias=True) if isinstance(gate, GateReport) else dict(gate),
            schema_dir=schema_dir,
        )
        for gate in gate_reports
    ]
    if candidate_id is None:
        if normalized_manifest is not None:
            candidate_id = normalized_manifest["candidate_id"]
        elif normalized_gates:
            candidate_id = normalized_gates[0]["candidate_id"]
        else:
            candidate_id = os.environ.get("POL2_CANDIDATE_ID", "candidate-unknown")
    if normalized_manifest is not None and normalized_manifest["candidate_id"] != candidate_id:
        raise ReleaseContractError("candidate manifest candidate_id does not match the release candidate")
    if any(gate["candidate_id"] != candidate_id for gate in normalized_gates):
        raise ReleaseContractError("gate report candidate_id does not match the release candidate")

    g6_payload: dict[str, Any] | None = None
    if g6_report is not None:
        g6_payload = validate_gate_report(
            g6_report.model_dump(mode="json", by_alias=True)
            if isinstance(g6_report, GateReport)
            else dict(g6_report),
            schema_dir=schema_dir,
        )
        if g6_payload["gate_id"] != "G6":
            raise ReleaseContractError("g6_report must contain gate_id=G6")
        g6_report_sha256 = g6_report_sha256 or sha256_text(canonical_json(g6_payload))
        existing_g6 = next((gate for gate in normalized_gates if gate["gate_id"] == "G6"), None)
        if existing_g6 is not None and sha256_text(canonical_json(existing_g6)) != sha256_text(
            canonical_json(g6_payload)
        ):
            raise ReleaseContractError("g6_report conflicts with the G6 entry in gate_reports")
        if existing_g6 is None:
            normalized_gates.append(g6_payload)
    elif g6_report_sha256 is None:
        for gate in normalized_gates:
            if gate["gate_id"] == "G6":
                g6_report_sha256 = sha256_text(canonical_json(gate))
                break

    blocking_reasons = set(manifest_blockers)
    for gate in normalized_gates:
        for reason in gate["blocking_reasons"]:
            blocking_reasons.add(
                f"{gate['gate_id']}:{reason['code']}:{reason['message']}"
            )
        if gate["status"] != "PASS" and not gate["blocking_reasons"]:
            blocking_reasons.add(f"{gate['gate_id']}:{gate['status']}")
    computed_status = aggregate_release_status(normalized_gates)
    if computed_status == "PASS" and blocking_reasons:
        computed_status = "HOLD"
    if release_status is not None and normalize_gate_status(release_status) != computed_status:
        raise ReleaseContractError(
            f"requested release status {release_status} contradicts gate aggregate {computed_status}"
        )

    summaries = [
        GateSummary(
            gate_id=gate["gate_id"],
            stage=gate["stage"],
            status=gate["status"],
            report_sha256=sha256_text(canonical_json(gate)),
            metrics=[GateMetric.model_validate(metric) for metric in gate["metrics"]],
        ).model_dump(mode="json")
        for gate in normalized_gates
    ]
    normalized_approvers = _normalize_signatories(approvers)
    normalized_rejectors = _normalize_signatories(rejectors)
    approval_roles = sorted({item["role"] for item in normalized_approvers})
    rejector_roles = sorted({item["role"] for item in normalized_rejectors})
    quorum_satisfied = (
        not normalized_rejectors
        and len(normalized_approvers) >= required_approvals
        and len(approval_roles) >= required_approvals
    )
    payload = ReleaseDecision(
        schema_version=RELEASE_DECISION_SCHEMA,
        candidate_id=candidate_id,
        candidate_manifest_sha256=candidate_manifest_sha256,
        decision_at=decision_at or _utc_now(),
        gate_reports=[GateSummary.model_validate(item) for item in summaries],
        release_status=computed_status,
        go_no_go=release_status_to_go_no_go(computed_status),
        g6_report_sha256=g6_report_sha256,
        artifact_digests=artifact_digest_values,
        blocking_reasons=sorted(blocking_reasons),
        approvers=[Signatory.model_validate(item) for item in normalized_approvers],
        rejectors=[Signatory.model_validate(item) for item in normalized_rejectors],
        quorum=Quorum(
            required=required_approvals,
            approvals=len(normalized_approvers),
            satisfied=quorum_satisfied,
            approval_roles=approval_roles,
            rejector_roles=rejector_roles,
        ),
        scope=ReleaseScope.model_validate(scope or {"name": "default", "excluded": []}),
        approved_exceptions=list(approved_exceptions),
        review_at=review_at,
        rollback_target=rollback_target,
        canary_result=canary_result,
        remaining_risks=list(remaining_risks),
        invalidation_conditions=list(invalidation_conditions),
        verification_tool=verification_tool,
        signature=Signature.model_validate(signature) if signature else None,
    ).model_dump(mode="json", by_alias=True)
    return validate_release_decision(payload, schema_dir=schema_dir)


make_release_decision = build_release_decision
gate_report = build_gate_report
release_decision = build_release_decision


def write_json(path: str | Path, payload: Mapping[str, Any] | Sequence[Any]) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.tmp-{os.getpid()}")
    try:
        temporary.write_text(canonical_json(payload) + "\n", encoding="utf-8")
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def _emit(payload: Mapping[str, Any], output: str | Path | None) -> None:
    if output is not None:
        write_json(output, payload)
    else:
        print(canonical_json(payload))


def candidate_manifest_cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pol2ir release candidate-manifest",
        description="Build a PoL2 candidate manifest",
    )
    parser.add_argument("--root", default=".")
    parser.add_argument("--candidate-id")
    parser.add_argument("--model-profile")
    parser.add_argument("--wheel")
    parser.add_argument("--lockfile")
    parser.add_argument("--sbom")
    parser.add_argument("--generated-at")
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    payload = build_candidate_manifest(
        args.root,
        candidate_id=args.candidate_id,
        model_profile=args.model_profile,
        wheel=args.wheel,
        lockfile=args.lockfile,
        sbom=args.sbom,
        generated_at=args.generated_at,
    )
    _emit(payload, args.out)
    if payload["blockers"] and not args.allow_incomplete:
        return 2
    return 0


def gate_report_cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pol2ir release gate-report",
        description="Build a PoL2 gate report from a JSON spec",
    )
    parser.add_argument("--spec", required=True)
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    payload = build_gate_report(**spec)
    _emit(payload, args.out)
    return 0


def release_decision_cli(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="pol2ir release release-decision",
        description="Build a PoL2 release decision from gate reports",
    )
    parser.add_argument("--gates", required=True)
    parser.add_argument("--candidate-id")
    parser.add_argument("--candidate-manifest-sha256")
    parser.add_argument("--candidate-manifest")
    parser.add_argument("--g6-report")
    parser.add_argument("--out")
    args = parser.parse_args(argv)
    gate_payload = json.loads(Path(args.gates).read_text(encoding="utf-8"))
    if isinstance(gate_payload, Mapping):
        gate_payload = gate_payload.get("gate_reports", gate_payload.get("gates"))
    if not isinstance(gate_payload, list):
        raise ReleaseContractError("gate input must be a JSON array or contain gate_reports")
    g6_payload = None
    if args.g6_report:
        g6_payload = json.loads(Path(args.g6_report).read_text(encoding="utf-8"))
    manifest_sha256 = args.candidate_manifest_sha256
    candidate_id = args.candidate_id
    if not args.candidate_manifest:
        raise ReleaseContractError(
            "release-decision requires --candidate-manifest so readiness can be verified"
        )
    manifest_payload = json.loads(Path(args.candidate_manifest).read_text(encoding="utf-8"))
    if not isinstance(manifest_payload, Mapping):
        raise ReleaseContractError("candidate manifest must be a JSON object")
    manifest_payload = validate_candidate_manifest(manifest_payload)
    computed_manifest_sha256 = document_sha256(manifest_payload)
    if manifest_sha256 is not None and manifest_sha256 != computed_manifest_sha256:
        raise ReleaseContractError(
            "candidate manifest SHA-256 does not match the supplied manifest file"
        )
    manifest_sha256 = computed_manifest_sha256
    candidate_id = candidate_id or manifest_payload.get("candidate_id")
    payload = build_release_decision(
        gate_payload,
        candidate_id=candidate_id,
        candidate_manifest=manifest_payload,
        candidate_manifest_sha256=manifest_sha256,
        g6_report=g6_payload,
    )
    _emit(payload, args.out)
    return 0 if payload["go_no_go"] == "GO" else 1


candidate_manifest_main = candidate_manifest_cli
gate_report_main = gate_report_cli
release_decision_main = release_decision_cli
cli_candidate_manifest = candidate_manifest_cli
cli_gate_report = gate_report_cli
cli_release_decision = release_decision_cli


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["release"]:
        arguments = arguments[1:]
    if arguments[:1] == ["--"]:
        arguments = arguments[1:]
    commands = ("candidate-manifest", "gate-report", "release-decision")
    parser = argparse.ArgumentParser(
        prog="pol2ir release",
        description="PoL2 release contract commands",
    )
    parser.add_argument("command", choices=commands)
    if not arguments or arguments[0] in {"-h", "--help", "help"}:
        parser.print_help()
        return 0
    command = arguments[0]
    if command not in commands:
        parser.error(f"invalid command: {command}")
    remaining = arguments[1:]
    try:
        if command == "candidate-manifest":
            return candidate_manifest_cli(remaining)
        if command == "gate-report":
            return gate_report_cli(remaining)
        return release_decision_cli(remaining)
    except ReleaseContractError as exc:
        print(canonical_json({"ok": False, "error": str(exc), "errors": list(exc.errors)}))
        return 2
    except ValidationError as exc:
        errors = _validation_errors(exc)
        print(canonical_json({"ok": False, "error": "validation failed", "errors": errors}))
        return 2
    except (KeyError, TypeError, ValueError) as exc:
        print(canonical_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 2
    except (OSError, json.JSONDecodeError) as exc:
        print(canonical_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
