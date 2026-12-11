from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Sequence

import jsonschema
from pydantic import Field, model_validator

from ..runtime_assets import default_runtime_root
from .contracts import ExpressionAST, V6Model, _load_yaml, canonical_hash
from .feature_manifest import (
    DECISION_TABLE_SCHEMA,
    MANIFEST_SCHEMA,
    DecisionRow,
    DecisionTable,
    FeatureBundleReport,
    FeatureManifest,
    RowBindingStatus,
    RowType,
    load_decision_table,
    load_feature_manifest,
)


ROOT = default_runtime_root()
FEATURE_CONTRACT_DIR = ROOT / "rules/v6/feature_contracts"
RULE_GROUP_DIR = ROOT / "rules/v6/rule_groups"
RULE_GROUP_SCHEMA = ROOT / "rules/schemas/v6/rule_group.schema.json"
TRUTH_SOURCE_PATH = ROOT / "rules/v6/contracts/feature_truth_source.yaml"

RULE_GROUP_FAILURE_MODES = (
    "not_applicable",
    "required_fact_missing_or_conflict",
    "negative_evidence_missing_or_conflict",
    "unknown_path",
    "conflict",
    "out_of_domain",
)

ROW_TYPE_RULE_GROUP_LABELS = {
    RowType.NOT_APPLICABLE: "NOT_APPLICABLE",
    RowType.POSITIVE: "POSITIVE",
    RowType.NEGATIVE: "NEGATIVE",
    RowType.UNKNOWN: "UNKNOWN",
    RowType.CONFLICT: "CONFLICT",
    RowType.OUT_OF_DOMAIN: "OUT_OF_DOMAIN",
}


class RuleGroupProofRequirement(V6Model):
    required_fact_ids: list[str] = Field(min_length=1)
    row_ids: list[str] = Field(min_length=1)
    table_id: str = Field(min_length=1)
    rule_group_id: str = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_refs(self) -> "RuleGroupProofRequirement":
        for values, label in (
            (self.required_fact_ids, "required_fact_ids"),
            (self.row_ids, "row_ids"),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"{label} must be unique")
        return self


class RuleGroup(V6Model):
    rule_group_id: str = Field(min_length=1)
    version: int = Field(ge=1)
    feature_id: str = Field(min_length=1)
    feature_manifest_version: int = Field(ge=1)
    decision_table_id: str = Field(min_length=1)
    decision_table_version: int = Field(ge=1)
    row_selector: ExpressionAST
    row_ids: list[str] = Field(min_length=1)
    input_contract_id: str = Field(min_length=1)
    feature_dependency_ids: list[str]
    theory_refs: list[str]
    failure_mode: Literal[
        "not_applicable",
        "required_fact_missing_or_conflict",
        "negative_evidence_missing_or_conflict",
        "unknown_path",
        "conflict",
        "out_of_domain",
    ]
    proof_requirement: RuleGroupProofRequirement
    native_test_refs: list[str]
    swi_test_refs: list[str]
    status: RowBindingStatus

    @model_validator(mode="before")
    @classmethod
    def _compat_failure_mode(cls, value: Any) -> Any:
        if not isinstance(value, dict) or "failure_mode" in value:
            return value
        legacy = value.get("failure_modes")
        if not isinstance(legacy, list) or len(set(legacy)) != 1:
            return value
        normalized = dict(value)
        normalized.pop("failure_modes", None)
        normalized["failure_mode"] = legacy[0]
        return normalized

    @model_validator(mode="after")
    def _group_identity(self) -> "RuleGroup":
        for values, label in (
            (self.row_ids, "row_ids"),
            (self.feature_dependency_ids, "feature_dependency_ids"),
            (self.theory_refs, "theory_refs"),
            (self.native_test_refs, "native_test_refs"),
            (self.swi_test_refs, "swi_test_refs"),
        ):
            if len(values) != len(set(values)):
                raise ValueError(f"{label} must be unique")
        if self.proof_requirement.rule_group_id != self.rule_group_id:
            raise ValueError("proof requirement must reference its rule group")
        if self.proof_requirement.table_id != self.decision_table_id:
            raise ValueError("proof requirement must reference its decision table")
        if set(self.proof_requirement.row_ids) != set(self.row_ids):
            raise ValueError("proof requirement rows must match rule group rows")
        return self


class RuleGroupDocument(V6Model):
    schema_version: str
    feature_id: str = Field(min_length=1)
    rule_groups: list[RuleGroup] = Field(min_length=1)

    @model_validator(mode="after")
    def _document_identity(self) -> "RuleGroupDocument":
        if self.schema_version != "pol2-rule-group-v1":
            raise ValueError("unsupported rule group schema version")
        ids = [group.rule_group_id for group in self.rule_groups]
        if len(ids) != len(set(ids)):
            raise ValueError("rule group ids must be unique")
        if any(group.feature_id != self.feature_id for group in self.rule_groups):
            raise ValueError("rule groups must reference the document feature")
        return self


class FeatureContract(V6Model):
    schema_version: str
    contract_id: str = Field(min_length=1)
    contract_version: int = Field(ge=1)
    feature_id: str = Field(min_length=1)
    manifest: FeatureManifest
    decision_table: DecisionTable
    rule_groups: RuleGroupDocument

    @model_validator(mode="after")
    def _contract_identity(self) -> "FeatureContract":
        if self.schema_version != "pol2-feature-contract-v1":
            raise ValueError("unsupported feature contract schema version")
        if self.manifest.feature_id != self.feature_id:
            raise ValueError("contract feature id differs from manifest")
        if self.decision_table.feature_id != self.feature_id:
            raise ValueError("contract feature id differs from decision table")
        if self.rule_groups.feature_id != self.feature_id:
            raise ValueError("contract feature id differs from rule groups")
        if self.manifest.decision_table_id != self.decision_table.decision_table_id:
            raise ValueError("contract manifest and table ids differ")
        if self.manifest.version != self.decision_table.feature_manifest_version:
            raise ValueError("contract manifest and table versions differ")
        if self.manifest.row_ids != [row.row_id for row in self.decision_table.rows]:
            raise ValueError("contract manifest and table row order differs")
        row_group_ids = {
            group
            for row in self.decision_table.rows
            for group in row.rule_group_ids
        }
        manifest_group_ids = set(self.manifest.rule_group_ids)
        document_group_ids = {
            group.rule_group_id for group in self.rule_groups.rule_groups
        }
        if row_group_ids != manifest_group_ids or document_group_ids != row_group_ids:
            raise ValueError("contract rule group bindings are not closed")
        return self

    def materialize_manifest(self) -> FeatureManifest:
        return FeatureManifest.model_validate(self.manifest.model_dump(mode="json"))

    def materialize_decision_table(self) -> DecisionTable:
        return DecisionTable.model_validate(
            self.decision_table.model_dump(mode="json")
        )

    def materialize_rule_groups(self) -> RuleGroupDocument:
        return RuleGroupDocument.model_validate(
            self.rule_groups.model_dump(mode="json")
        )


class ArtifactBinding(V6Model):
    artifact_kind: Literal[
        "feature_contract",
        "feature_manifest",
        "decision_table",
        "rule_group",
    ]
    path: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class FeatureTruthSourceEntry(V6Model):
    feature_id: str = Field(min_length=1)
    contract_id: str = Field(min_length=1)
    contract_version: int = Field(ge=1)
    manifest_version: int = Field(ge=1)
    decision_table_id: str = Field(min_length=1)
    decision_table_version: int = Field(ge=1)
    artifacts: list[ArtifactBinding] = Field(min_length=4, max_length=4)

    @model_validator(mode="after")
    def _artifact_identity(self) -> "FeatureTruthSourceEntry":
        kinds = [artifact.artifact_kind for artifact in self.artifacts]
        expected = {
            "feature_contract",
            "feature_manifest",
            "decision_table",
            "rule_group",
        }
        if len(kinds) != len(set(kinds)) or set(kinds) != expected:
            raise ValueError("truth-source entry must bind each generated artifact once")
        return self


class FeatureTruthSource(V6Model):
    schema_version: str
    contract_version: str
    status: Literal["frozen"]
    contract_dir: str = Field(min_length=1)
    expected_feature_count: int = Field(ge=1)
    generation_order: list[Literal["feature_contract", "feature_manifest", "decision_table", "rule_group"]]
    entries: list[FeatureTruthSourceEntry] = Field(min_length=1)

    @model_validator(mode="after")
    def _truth_source_identity(self) -> "FeatureTruthSource":
        if self.schema_version != "pol2-v6-feature-truth-source-v1":
            raise ValueError("unsupported feature truth source schema version")
        if self.contract_version != "6.0.0":
            raise ValueError("feature truth source contract version must be 6.0.0")
        if self.generation_order != [
            "feature_contract",
            "feature_manifest",
            "decision_table",
            "rule_group",
        ]:
            raise ValueError("feature truth source generation order is not canonical")
        feature_ids = [entry.feature_id for entry in self.entries]
        if len(feature_ids) != len(set(feature_ids)):
            raise ValueError("feature truth source feature ids must be unique")
        paths = [
            artifact.path
            for entry in self.entries
            for artifact in entry.artifacts
        ]
        if len(paths) != len(set(paths)):
            raise ValueError("feature truth source artifact paths must be unique")
        return self


class FeatureContractIssue(V6Model):
    code: str
    message: str
    feature_id: str | None = None
    row_id: str | None = None
    field_path: str | None = None


class FeatureContractReport(V6Model):
    ok: bool
    issues: list[FeatureContractIssue]
    manifest_count: int
    decision_table_count: int
    rule_group_count: int
    contract_count: int
    report_digest: str


def _load_yaml_model(path: str | Path, model_type: type[V6Model]) -> Any:
    return model_type.model_validate(_load_yaml(Path(path)))


def _load_rule_group_payload(path: Path) -> dict[str, Any]:
    payload = _load_yaml(path)
    for group in payload.get("rule_groups", []):
        if "failure_mode" in group or "failure_modes" not in group:
            continue
        legacy = group.get("failure_modes")
        if isinstance(legacy, list) and len(set(legacy)) == 1:
            group["failure_mode"] = legacy[0]
            group.pop("failure_modes")
    schema = json.loads(RULE_GROUP_SCHEMA.read_text(encoding="utf-8"))
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(payload),
        key=lambda error: tuple(str(item) for item in error.absolute_path),
    )
    if errors:
        details = "; ".join(
            f"{list(error.absolute_path)}: {error.message}" for error in errors
        )
        raise ValueError(f"JSON Schema validation failed: {details}")
    return payload


@lru_cache(maxsize=256)
def _load_contract_cached(path: str, _mtime_ns: int) -> FeatureContract:
    return _load_yaml_model(path, FeatureContract)


def load_feature_contract(path: str | Path) -> FeatureContract:
    resolved = Path(path)
    return _load_contract_cached(str(resolved.resolve()), resolved.stat().st_mtime_ns)


@lru_cache(maxsize=256)
def _load_rule_groups_cached(path: str, _mtime_ns: int) -> RuleGroupDocument:
    return RuleGroupDocument.model_validate(_load_rule_group_payload(Path(path)))


def load_rule_groups(path: str | Path) -> RuleGroupDocument:
    resolved = Path(path)
    return _load_rule_groups_cached(str(resolved.resolve()), resolved.stat().st_mtime_ns)


@lru_cache(maxsize=4)
def _load_truth_source_cached(path: str, _mtime_ns: int) -> FeatureTruthSource:
    return _load_yaml_model(path, FeatureTruthSource)


def load_feature_truth_source(path: str | Path = TRUTH_SOURCE_PATH) -> FeatureTruthSource:
    resolved = Path(path)
    return _load_truth_source_cached(str(resolved.resolve()), resolved.stat().st_mtime_ns)


def contract_feature_slug(feature_id: str) -> str:
    return feature_id.removeprefix("ATOM-").lower()


def default_contract_path(feature_id: str, directory: Path = FEATURE_CONTRACT_DIR) -> Path:
    return directory / f"atom-{contract_feature_slug(feature_id)}.yaml"


def default_rule_group_path(feature_id: str, directory: Path = RULE_GROUP_DIR) -> Path:
    return directory / f"{contract_feature_slug(feature_id)}.yaml"


def combine_expressions(expressions: Sequence[ExpressionAST]) -> ExpressionAST | None:
    if not expressions:
        return None
    if len(expressions) == 1:
        return expressions[0]
    return ExpressionAST(op="or", args=list(expressions))


def derive_manifest_conditions(table: DecisionTable) -> dict[str, ExpressionAST | None]:
    rows_by_type: dict[str, list[ExpressionAST]] = {row_type.value: [] for row_type in RowType}
    for row in table.rows:
        if row.when is None:
            raise ValueError(f"decision row has no expression: {row.row_id}")
        rows_by_type[str(row.row_type)].append(row.when)

    not_applicable = rows_by_type[RowType.NOT_APPLICABLE.value]
    if not_applicable:
        na_expression = combine_expressions(not_applicable)
        assert na_expression is not None
        applicability = ExpressionAST(op="not", args=[na_expression])
    else:
        in_domain_rows = [
            expression
            for row_type in (
                RowType.POSITIVE.value,
                RowType.NEGATIVE.value,
                RowType.UNKNOWN.value,
                RowType.CONFLICT.value,
                RowType.OUT_OF_DOMAIN.value,
            )
            for expression in rows_by_type[row_type]
        ]
        applicability = combine_expressions(in_domain_rows)
    return {
        "applicability_condition": applicability,
        "positive_condition": combine_expressions(rows_by_type[RowType.POSITIVE.value]),
        "negative_condition": combine_expressions(rows_by_type[RowType.NEGATIVE.value]),
        "unknown_condition": combine_expressions(rows_by_type[RowType.UNKNOWN.value]),
        "exception_condition": combine_expressions(rows_by_type[RowType.CONFLICT.value]),
        "out_of_domain_condition": combine_expressions(
            rows_by_type[RowType.OUT_OF_DOMAIN.value]
        ),
    }


def manifest_with_derived_conditions(
    manifest: FeatureManifest,
    table: DecisionTable,
) -> FeatureManifest:
    return FeatureManifest.model_validate(
        {
            **manifest.model_dump(mode="json"),
            **{
                key: (
                    value.model_dump(mode="json", exclude_none=True)
                    if value is not None
                    else None
                )
                for key, value in derive_manifest_conditions(table).items()
            },
        }
    )


def failure_mode_for_row(row: DecisionRow) -> str:
    mapping = {
        RowType.NOT_APPLICABLE: "not_applicable",
        RowType.POSITIVE: "required_fact_missing_or_conflict",
        RowType.NEGATIVE: "negative_evidence_missing_or_conflict",
        RowType.UNKNOWN: "unknown_path",
        RowType.CONFLICT: "conflict",
        RowType.OUT_OF_DOMAIN: "out_of_domain",
    }
    return mapping[RowType(str(row.row_type))]


def canonical_rule_group_ids_for_rows(
    feature_id: str,
    rows: Sequence[tuple[str, str]],
) -> dict[str, str]:
    """Assign one stable rule group to every distinct semantic row."""
    feature_code = feature_id.removeprefix("ATOM-")
    counts: dict[RowType, int] = {}
    result: dict[str, str] = {}
    for row_id, row_type_value in rows:
        row_type = RowType(row_type_value)
        counts[row_type] = counts.get(row_type, 0) + 1
        result[row_id] = (
            f"RULEGROUP-{feature_code}-"
            f"{ROW_TYPE_RULE_GROUP_LABELS[row_type]}-{counts[row_type]:03d}"
        )
    return result


def canonical_rule_group_ids(table: DecisionTable) -> dict[str, str]:
    return canonical_rule_group_ids_for_rows(
        table.feature_id,
        [(row.row_id, str(row.row_type)) for row in table.rows],
    )


def canonicalize_semantic_rule_groups(
    manifest: FeatureManifest,
    table: DecisionTable,
) -> tuple[FeatureManifest, DecisionTable]:
    group_ids = canonical_rule_group_ids(table)
    updated_table = table.model_copy(
        update={
            "rows": [
                row.model_copy(update={"rule_group_ids": [group_ids[row.row_id]]})
                for row in table.rows
            ]
        }
    )
    updated_manifest = manifest.model_copy(
        update={"rule_group_ids": sorted(set(group_ids.values()))}
    )
    return updated_manifest, updated_table


def build_rule_group_document(
    manifest: FeatureManifest,
    table: DecisionTable,
) -> RuleGroupDocument:
    rows_by_group: dict[str, list[DecisionRow]] = {}
    for row in table.rows:
        for group_id in row.rule_group_ids:
            rows_by_group.setdefault(group_id, []).append(row)
    contract_selectors = [
        fact.selector
        for contract in manifest.required_fact_sets
        for fact in contract.facts
    ]
    groups: list[RuleGroup] = []
    for group_id in sorted(rows_by_group):
        rows = rows_by_group[group_id]
        row_conditions = [row.when for row in rows if row.when is not None]
        if len(row_conditions) != len(rows):
            raise ValueError(f"rule group {group_id} contains a null row expression")
        selector = combine_expressions(row_conditions)
        assert selector is not None
        row_ids = [row.row_id for row in rows]
        failure_modes = {failure_mode_for_row(row) for row in rows}
        if len(failure_modes) != 1:
            raise ValueError(
                f"rule group {group_id} mixes semantic failure modes: {sorted(failure_modes)}"
            )
        groups.append(
            RuleGroup(
                rule_group_id=group_id,
                version=1,
                feature_id=manifest.feature_id,
                feature_manifest_version=manifest.version,
                decision_table_id=table.decision_table_id,
                decision_table_version=table.decision_table_version,
                row_selector=selector,
                row_ids=row_ids,
                input_contract_id=table.input_contract_id,
                feature_dependency_ids=sorted(
                    dependency.feature_id
                    for dependency in manifest.feature_dependencies
                ),
                theory_refs=sorted(
                    {theory_ref for row in rows for theory_ref in row.theory_refs}
                ),
                failure_mode=failure_modes.pop(),
                proof_requirement=RuleGroupProofRequirement(
                    required_fact_ids=contract_selectors,
                    row_ids=row_ids,
                    table_id=table.decision_table_id,
                    rule_group_id=group_id,
                ),
                native_test_refs=sorted(
                    {fixture for row in rows for fixture in row.fixture_refs}
                ),
                swi_test_refs=sorted(
                    {fixture for row in rows for fixture in row.fixture_refs}
                ),
                status=row_binding_status_for_group(rows),
            )
        )
    return RuleGroupDocument(
        schema_version="pol2-rule-group-v1",
        feature_id=manifest.feature_id,
        rule_groups=groups,
    )


def row_binding_status_for_group(rows: Sequence[DecisionRow]) -> RowBindingStatus:
    statuses = {RowBindingStatus(str(row.row_binding_status)) for row in rows}
    if statuses == {RowBindingStatus.VERIFIED}:
        return RowBindingStatus.VERIFIED
    if statuses == {RowBindingStatus.FIXTURE_LINKED}:
        return RowBindingStatus.FIXTURE_LINKED
    if RowBindingStatus.BLOCKED in statuses:
        return RowBindingStatus.BLOCKED
    if statuses == {RowBindingStatus.RULE_LINKED}:
        return RowBindingStatus.RULE_LINKED
    return RowBindingStatus.DRAFT


def build_feature_contract(
    manifest: FeatureManifest,
    table: DecisionTable,
    rule_groups: RuleGroupDocument,
) -> FeatureContract:
    return FeatureContract(
        schema_version="pol2-feature-contract-v1",
        contract_id=f"FC-{manifest.feature_id}-V1",
        contract_version=1,
        feature_id=manifest.feature_id,
        manifest=manifest,
        decision_table=table,
        rule_groups=rule_groups,
    )


def _expression_identity(expression: ExpressionAST | None) -> Any:
    if expression is None:
        return None
    return expression.model_dump(mode="json", exclude_none=True)


def validate_manifest_table_equivalence(
    manifest: FeatureManifest,
    table: DecisionTable,
) -> list[FeatureContractIssue]:
    issues: list[FeatureContractIssue] = []

    def add(code: str, message: str, row_id: str | None = None) -> None:
        issues.append(
            FeatureContractIssue(
                code=code,
                message=message,
                feature_id=manifest.feature_id,
                row_id=row_id,
            )
        )

    if manifest.decision_table_id != table.decision_table_id:
        add("manifest_table_id_mismatch", "manifest decision_table_id differs from table")
    if manifest.version != table.feature_manifest_version:
        add("manifest_table_version_mismatch", "manifest version differs from table")
    table_row_ids = [row.row_id for row in table.rows]
    if manifest.row_ids != table_row_ids:
        add("manifest_table_row_order_mismatch", "manifest row_ids differ from table order")

    contract_ids = {contract.fact_set_id for contract in manifest.required_fact_sets}
    if table.input_contract_id not in contract_ids:
        add("unknown_input_contract", "decision table input contract is absent from manifest")
    contract_selectors = {
        fact.selector
        for contract in manifest.required_fact_sets
        for fact in contract.facts
    }
    if set(table.input_dimension_refs) != contract_selectors:
        missing = sorted(contract_selectors - set(table.input_dimension_refs))
        extra = sorted(set(table.input_dimension_refs) - contract_selectors)
        add(
            "input_dimension_mismatch",
            f"input dimensions are not bidirectionally equal; missing={missing}, extra={extra}",
        )

    def walk_count_expressions(expression: ExpressionAST):
        if expression.op in {"count_ge", "count_eq"}:
            yield expression
        for argument in expression.args:
            yield from walk_count_expressions(argument)

    for contract in manifest.required_fact_sets:
        for fact in contract.facts:
            if fact.quantifier not in {"count_ge", "count_eq"}:
                continue
            if fact.type not in {"integer", "number"}:
                continue
            selector = fact.selector
            runtime_path = (
                selector.split("field=$.", 1)[1].removesuffix(")")
                if "field=$." in selector
                else selector
            )
            thresholds = {
                expression.threshold
                for row in table.rows
                if row.when is not None
                for expression in walk_count_expressions(row.when)
                if expression.fact == runtime_path
            }
            expected_thresholds = {fact.count_threshold}
            if thresholds != expected_thresholds:
                add(
                    "contract_table_count_threshold_mismatch",
                    f"{fact.fact_id}: contract={sorted(expected_thresholds)} "
                    f"table={sorted(thresholds)}",
                )

    derived = derive_manifest_conditions(table)
    for field_name, expected in derived.items():
        actual = getattr(manifest, field_name)
        if _expression_identity(actual) != _expression_identity(expected):
            add(
                f"{field_name}_mismatch",
                f"manifest {field_name} does not equal the decision-table rows",
            )

    row_group_ids = {group for row in table.rows for group in row.rule_group_ids}
    if set(manifest.rule_group_ids) != row_group_ids:
        add("manifest_rule_group_mismatch", "manifest and table rule-group sets differ")
    for row in table.rows:
        if len(row.rule_group_ids) != len(set(row.rule_group_ids)):
            add("duplicate_row_rule_group", "row repeats a rule group", row.row_id)
        if not set(row.required_fact_set_refs).issubset(contract_ids):
            add("dangling_required_fact_set_ref", "row references an unknown fact set", row.row_id)
        if not set(row.theory_refs).issubset(
            {anchor.anchor_id for anchor in manifest.theory_source_refs}
        ):
            add("dangling_row_theory_ref", "row references an unknown theory anchor", row.row_id)
        if not set(row.fixture_refs).issubset(set(manifest.fixture_ids)):
            add("dangling_row_fixture_ref", "row references an unknown fixture", row.row_id)

    table_fixture_refs = [fixture for row in table.rows for fixture in row.fixture_refs]
    if set(manifest.fixture_ids) != set(table_fixture_refs):
        add("manifest_fixture_mismatch", "manifest and table fixture sets differ")
    table_theory_refs = {ref for row in table.rows for ref in row.theory_refs}
    if table_theory_refs - {anchor.anchor_id for anchor in manifest.theory_source_refs}:
        add("manifest_theory_mismatch", "table uses theory anchors absent from manifest")

    scope_pairs = (
        ("evaluation_scope_kind", manifest.evaluation_scope_kind, table.evaluation_scope_kind),
        (
            "evaluation_scope_id_selector",
            manifest.evaluation_scope_id_selector,
            table.evaluation_scope_id_selector,
        ),
        ("aggregate_to", manifest.aggregate_to, table.aggregate_to),
        (
            "intra_scope_conflict_policy",
            manifest.intra_scope_conflict_policy,
            table.intra_scope_conflict_policy,
        ),
        (
            "cross_scope_aggregation_mode",
            manifest.cross_scope_aggregation_mode,
            table.cross_scope_aggregation_mode,
        ),
        ("empty_set_policy", manifest.empty_set_policy, table.empty_set_policy),
    )
    for label, manifest_value, table_value in scope_pairs:
        if str(manifest_value) != str(table_value):
            add("manifest_table_scope_mismatch", f"{label} differs between manifest and table")
    return issues


def validate_rule_group_bindings(
    manifest: FeatureManifest,
    table: DecisionTable,
    rule_groups: RuleGroupDocument,
) -> list[FeatureContractIssue]:
    issues: list[FeatureContractIssue] = []

    def add(code: str, message: str, row_id: str | None = None) -> None:
        issues.append(
            FeatureContractIssue(
                code=code,
                message=message,
                feature_id=manifest.feature_id,
                row_id=row_id,
            )
        )

    if rule_groups.feature_id != manifest.feature_id:
        add("rule_group_feature_mismatch", "rule group document feature differs from manifest")
    rows_by_id = {row.row_id: row for row in table.rows}
    groups = {group.rule_group_id: group for group in rule_groups.rule_groups}
    expected_groups = {group for row in table.rows for group in row.rule_group_ids}
    if set(groups) != expected_groups:
        add("rule_group_set_mismatch", "rule group document and decision table sets differ")
    if set(manifest.rule_group_ids) != expected_groups:
        add("manifest_rule_group_set_mismatch", "manifest and rule group document sets differ")

    bound_rows: dict[str, list[str]] = {group_id: [] for group_id in groups}
    for row in table.rows:
        for group_id in row.rule_group_ids:
            bound_rows.setdefault(group_id, []).append(row.row_id)

    contract_selectors = [
        fact.selector
        for contract in manifest.required_fact_sets
        for fact in contract.facts
    ]
    dependency_ids = sorted(
        dependency.feature_id for dependency in manifest.feature_dependencies
    )
    for group_id, group in groups.items():
        expected_rows = bound_rows.get(group_id, [])
        if group.row_ids != expected_rows:
            add("rule_group_row_selector_mismatch", "rule group row_ids differ from table bindings")
        conditions = [rows_by_id[row_id].when for row_id in expected_rows if row_id in rows_by_id]
        if any(condition is None for condition in conditions):
            add("rule_group_null_row_expression", "rule group has a null row expression")
            continue
        expected_selector = combine_expressions(conditions)
        if _expression_identity(group.row_selector) != _expression_identity(expected_selector):
            add("rule_group_selector_mismatch", "rule group row_selector is not the OR of its rows")
        if group.feature_manifest_version != manifest.version:
            add("rule_group_manifest_version_mismatch", "rule group manifest version differs")
        if group.decision_table_id != table.decision_table_id:
            add("rule_group_table_id_mismatch", "rule group decision table id differs")
        if group.decision_table_version != table.decision_table_version:
            add("rule_group_table_version_mismatch", "rule group decision table version differs")
        if group.input_contract_id != table.input_contract_id:
            add("rule_group_contract_mismatch", "rule group input contract differs")
        if group.feature_dependency_ids != dependency_ids:
            add("rule_group_dependency_mismatch", "rule group feature dependencies differ")
        if group.proof_requirement.required_fact_ids != contract_selectors:
            add("rule_group_proof_fact_mismatch", "rule group proof facts differ from contract")
        expected_fixtures = sorted(
            {fixture for row_id in expected_rows for fixture in rows_by_id[row_id].fixture_refs}
        )
        if group.native_test_refs != expected_fixtures:
            add("rule_group_native_fixture_mismatch", "native test refs differ from row fixtures")
        if group.swi_test_refs != expected_fixtures:
            add("rule_group_swi_fixture_mismatch", "SWI test refs differ from row fixtures")
        expected_theory = sorted(
            {ref for row_id in expected_rows for ref in rows_by_id[row_id].theory_refs}
        )
        if group.theory_refs != expected_theory:
            add("rule_group_theory_mismatch", "rule group theory refs differ from its rows")
        expected_failure_modes = {
            failure_mode_for_row(rows_by_id[row_id])
            for row_id in expected_rows
            if row_id in rows_by_id
        }
        if expected_failure_modes != {group.failure_mode}:
            add(
                "rule_group_failure_mode_mismatch",
                "rule group failure_mode differs from its semantic rows",
            )
    return issues


def rule_versions_for_row_ids(
    rule_groups: RuleGroupDocument,
    row_ids: Sequence[str],
) -> list[int]:
    requested = set(row_ids)
    versions = sorted(
        {
            group.version
            for group in rule_groups.rule_groups
            if requested.intersection(group.row_ids)
        }
    )
    unmatched = requested - {
        row_id for group in rule_groups.rule_groups for row_id in group.row_ids
    }
    if unmatched:
        raise ValueError(f"rows are not bound to any rule group: {sorted(unmatched)}")
    if not versions:
        raise ValueError("at least one row is required to resolve rule versions")
    return versions


def feature_contract_digest(contract: FeatureContract) -> str:
    return canonical_hash(contract.model_dump(mode="json", exclude_none=True))


def validate_feature_contracts(
    manifests: Sequence[FeatureManifest],
    decision_tables: Sequence[DecisionTable],
    rule_group_documents: Sequence[RuleGroupDocument],
    contracts: Sequence[FeatureContract] | None = None,
) -> FeatureContractReport:
    issues: list[FeatureContractIssue] = []
    manifest_by_id = {manifest.feature_id: manifest for manifest in manifests}
    table_by_id = {table.feature_id: table for table in decision_tables}
    groups_by_id = {document.feature_id: document for document in rule_group_documents}
    expected_features = set(manifest_by_id)
    if set(table_by_id) != expected_features:
        issues.append(
            FeatureContractIssue(
                code="feature_table_set_mismatch",
                message="feature manifest and decision table feature sets differ",
            )
        )
    if set(groups_by_id) != expected_features:
        issues.append(
            FeatureContractIssue(
                code="feature_rule_group_set_mismatch",
                message="feature manifest and rule group feature sets differ",
            )
        )
    for feature_id in sorted(expected_features & set(table_by_id)):
        issues.extend(
            validate_manifest_table_equivalence(
                manifest_by_id[feature_id],
                table_by_id[feature_id],
            )
        )
        if feature_id in groups_by_id:
            issues.extend(
                validate_rule_group_bindings(
                    manifest_by_id[feature_id],
                    table_by_id[feature_id],
                    groups_by_id[feature_id],
                )
            )

    contract_count = 0
    if contracts is not None:
        contract_by_id = {contract.feature_id: contract for contract in contracts}
        contract_count = len(contract_by_id)
        if set(contract_by_id) != expected_features:
            issues.append(
                FeatureContractIssue(
                    code="feature_contract_set_mismatch",
                    message="feature contracts do not exactly cover manifests",
                )
            )
        for feature_id in sorted(expected_features & set(contract_by_id)):
            contract = contract_by_id[feature_id]
            if contract.feature_id != feature_id:
                issues.append(
                    FeatureContractIssue(
                        code="feature_contract_feature_id_mismatch",
                        message="contract dictionary key and feature id differ",
                        feature_id=feature_id,
                    )
                )
            if contract.manifest.model_dump(mode="json") != manifest_by_id[feature_id].model_dump(mode="json"):
                issues.append(
                    FeatureContractIssue(
                        code="feature_contract_manifest_drift",
                        message="contract and manifest are not bidirectionally equal",
                        feature_id=feature_id,
                    )
                )
            if feature_id in table_by_id and contract.decision_table.model_dump(mode="json") != table_by_id[feature_id].model_dump(mode="json"):
                issues.append(
                    FeatureContractIssue(
                        code="feature_contract_table_drift",
                        message="contract and decision table are not bidirectionally equal",
                        feature_id=feature_id,
                    )
                )
            if feature_id in groups_by_id and contract.rule_groups.model_dump(mode="json") != groups_by_id[feature_id].model_dump(mode="json"):
                issues.append(
                    FeatureContractIssue(
                        code="feature_contract_rule_group_drift",
                        message="contract and rule groups are not bidirectionally equal",
                        feature_id=feature_id,
                    )
                )

    return FeatureContractReport(
        ok=not issues,
        issues=issues,
        manifest_count=len(manifests),
        decision_table_count=len(decision_tables),
        rule_group_count=len(rule_group_documents),
        contract_count=contract_count,
        report_digest=canonical_hash(
            {
                "features": sorted(expected_features),
                "issues": [issue.model_dump(mode="json") for issue in issues],
            }
        ),
    )


def load_all_contracts(directory: Path = FEATURE_CONTRACT_DIR) -> list[FeatureContract]:
    return [load_feature_contract(path) for path in sorted(directory.glob("*.yaml"))]


def load_all_rule_groups(directory: Path = RULE_GROUP_DIR) -> list[RuleGroupDocument]:
    return [load_rule_groups(path) for path in sorted(directory.glob("*.yaml"))]
