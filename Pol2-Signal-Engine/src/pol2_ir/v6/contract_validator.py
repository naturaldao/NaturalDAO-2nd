from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Literal, Sequence

from pydantic import Field, model_validator

from ..runtime_assets import default_runtime_root, is_packaged_runtime
from .contracts import DomainViewId, V6Model, _load_yaml, canonical_hash
from .fact_dictionary import (
    FactDictionary,
    FactDictionaryEntry,
    load_fact_dictionary,
    parse_selector,
    selector_subject_type,
)
from .feature_contract import (
    FEATURE_CONTRACT_DIR,
    RULE_GROUP_DIR,
    TRUTH_SOURCE_PATH,
    FeatureContract,
    FeatureContractIssue,
    FeatureContractReport,
    FeatureTruthSource,
    RuleGroupDocument,
    load_all_contracts,
    load_all_rule_groups,
    load_feature_truth_source,
    validate_manifest_table_equivalence,
    validate_rule_group_bindings,
    validate_feature_contracts,
)
from .feature_manifest import (
    MANIFEST_DIR,
    TABLE_DIR,
    DecisionTable,
    FeatureManifest,
    load_decision_table,
    load_feature_manifest,
)
from .projection_registry import ProjectionRegistry, load_projection_registry
from .view_specs import VIEW_FIELDS


ROOT = default_runtime_root()
FACT_OWNERSHIP_PATH = ROOT / "rules/v6/contracts/fact_ownership.yaml"
VIEW_FIELD_CONSUMERS_PATH = ROOT / "rules/v6/contracts/view_field_consumers.yaml"


FactOwnerLayer = Literal["shared", "derived", "domain_view", "auxiliary_derivation"]
ViewFieldClassification = Literal["feature", "infrastructure", "deprecated"]
ConsumerKind = Literal["feature", "infrastructure"]


class FactOwnershipRecord(V6Model):
    feature_id: str = Field(min_length=1)
    contract_id: str = Field(min_length=1)
    fact_id: str = Field(min_length=1)
    selector: str = Field(min_length=1)
    owner_layer: FactOwnerLayer
    consumer_kind: Literal["feature"]
    consumer_id: str = Field(min_length=1)
    view_field_path: str | None = None
    projection_source_selectors: list[str]

    @model_validator(mode="after")
    def _domain_binding(self) -> "FactOwnershipRecord":
        if self.owner_layer == "domain_view" and self.view_field_path is None:
            raise ValueError("domain_view facts require view_field_path")
        if self.owner_layer != "domain_view" and self.view_field_path is not None:
            raise ValueError("only domain_view facts may declare view_field_path")
        if self.consumer_kind != "feature" or self.consumer_id != "FEATURE-INPUT-CONTRACT":
            raise ValueError("FeatureInputFact consumer must be the feature input contract")
        return self


class FactOwnershipContract(V6Model):
    schema_version: str
    contract_version: str
    status: Literal["frozen"]
    expected_feature_count: int = Field(ge=1)
    expected_fact_count: int = Field(ge=1)
    facts: list[FactOwnershipRecord] = Field(min_length=1)

    @model_validator(mode="after")
    def _ownership_identity(self) -> "FactOwnershipContract":
        if self.schema_version != "pol2-v6-fact-ownership-v1":
            raise ValueError("unsupported fact ownership schema version")
        if self.contract_version != "6.0.0":
            raise ValueError("fact ownership contract version must be 6.0.0")
        keys = [(fact.feature_id, fact.fact_id) for fact in self.facts]
        if len(keys) != len(set(keys)):
            raise ValueError("fact ownership feature/fact pairs must be unique")
        return self


class ViewFieldConsumer(V6Model):
    consumer_kind: ConsumerKind
    consumer_id: str = Field(min_length=1)
    feature_id: str | None = None
    contract_id: str | None = None
    fact_id: str | None = None
    implementation_refs: list[str]
    test_refs: list[str]

    @model_validator(mode="after")
    def _consumer_contract(self) -> "ViewFieldConsumer":
        if self.consumer_kind == "feature":
            if self.feature_id is None or self.contract_id is None or self.fact_id is None:
                raise ValueError("feature consumer requires feature_id, contract_id and fact_id")
            if not self.test_refs:
                raise ValueError("feature consumer requires a test reference")
        else:
            if any(value is not None for value in (self.feature_id, self.contract_id, self.fact_id)):
                raise ValueError("infrastructure consumer cannot masquerade as a feature consumer")
            if not self.implementation_refs:
                raise ValueError("infrastructure consumer requires implementation_refs")
            if not self.test_refs:
                raise ValueError("infrastructure consumer requires test_refs")
        return self


class ViewFieldConsumerRecord(V6Model):
    view_id: DomainViewId
    field_path: str = Field(
        pattern=r"^[a-z_]+\.[a-z_][a-z0-9_]*$"
    )
    owner_layer: Literal["domain_view"]
    owner_component: str = Field(min_length=1)
    classification: ViewFieldClassification
    projection_source_selectors: list[str] = Field(min_length=1)
    consumers: list[ViewFieldConsumer]
    deprecation_ref: str | None = None

    @model_validator(mode="after")
    def _classification_closure(self) -> "ViewFieldConsumerRecord":
        if not self.field_path.startswith(f"{self.view_id}."):
            raise ValueError("view field path must be prefixed by view_id")
        kinds = {consumer.consumer_kind for consumer in self.consumers}
        if self.classification == "feature":
            if kinds != {"feature"}:
                raise ValueError("feature-classified view fields require only feature consumers")
            if self.deprecation_ref is not None:
                raise ValueError("feature-classified field cannot be deprecated")
        elif self.classification == "infrastructure":
            if kinds != {"infrastructure"}:
                raise ValueError("infrastructure-classified view fields require infrastructure consumers")
            if self.deprecation_ref is not None:
                raise ValueError("infrastructure-classified field cannot be deprecated")
        else:
            if self.consumers or len(self.projection_source_selectors) != 0:
                raise ValueError("deprecated fields cannot retain active consumers or projection sources")
            if self.deprecation_ref is None:
                raise ValueError("deprecated fields require deprecation_ref")
        consumer_ids = [consumer.consumer_id for consumer in self.consumers]
        if len(consumer_ids) != len(set(consumer_ids)):
            raise ValueError("view field consumer ids must be unique")
        return self


class ViewFieldConsumerContract(V6Model):
    schema_version: str
    contract_version: str
    status: Literal["frozen"]
    expected_field_count: int = Field(ge=1)
    allowed_classifications: list[ViewFieldClassification]
    fields: list[ViewFieldConsumerRecord] = Field(min_length=1)

    @model_validator(mode="after")
    def _view_field_identity(self) -> "ViewFieldConsumerContract":
        if self.schema_version != "pol2-v6-view-field-consumers-v1":
            raise ValueError("unsupported view field consumer schema version")
        if self.contract_version != "6.0.0":
            raise ValueError("view field consumer contract version must be 6.0.0")
        if self.allowed_classifications != ["feature", "infrastructure", "deprecated"]:
            raise ValueError("view field classifications must be feature/infrastructure/deprecated")
        paths = [field.field_path for field in self.fields]
        if len(paths) != len(set(paths)):
            raise ValueError("view field paths must be unique")
        return self


class V6ContractIssue(FeatureContractIssue):
    pass


class V6ContractReport(V6Model):
    ok: bool
    issues: list[V6ContractIssue]
    feature_count: int
    view_field_count: int
    fact_count: int
    classification_counts: dict[str, int]
    report_digest: str


def _load_yaml_model(path: str | Path, model_type: type[V6Model]):
    return model_type.model_validate(_load_yaml(Path(path)))


@lru_cache(maxsize=4)
def _load_fact_ownership_cached(path: str, _mtime_ns: int) -> FactOwnershipContract:
    return _load_yaml_model(path, FactOwnershipContract)


def load_fact_ownership(path: str | Path = FACT_OWNERSHIP_PATH) -> FactOwnershipContract:
    resolved = Path(path)
    return _load_fact_ownership_cached(
        str(resolved.resolve()),
        resolved.stat().st_mtime_ns,
    )


@lru_cache(maxsize=4)
def _load_view_field_consumers_cached(
    path: str,
    _mtime_ns: int,
) -> ViewFieldConsumerContract:
    return _load_yaml_model(path, ViewFieldConsumerContract)


def load_view_field_consumers(
    path: str | Path = VIEW_FIELD_CONSUMERS_PATH,
) -> ViewFieldConsumerContract:
    resolved = Path(path)
    return _load_view_field_consumers_cached(
        str(resolved.resolve()),
        resolved.stat().st_mtime_ns,
    )


def canonical_selector_path(selector: str) -> str:
    if selector.startswith("ref("):
        match = re.fullmatch(
            r"ref\(([^,]+),\s*(?:field\s*=\s*)?(.+)\)",
            selector,
        )
        if match is None:
            return selector
        subject_type, path = match.groups()
        path = path.strip()
        if path == "$":
            return subject_type.strip()
        if path.startswith("$."):
            path = path[2:]
        return f"{subject_type.strip()}.{path.replace('[*]', '')}"
    if selector.startswith("domain_view."):
        parts = selector.split(".")
        if len(parts) >= 3:
            return f"{parts[1]}.{'.'.join(parts[2:]).replace('[*]', '')}"
    if selector.startswith("shared."):
        parts = selector.split(".")
        if len(parts) >= 3:
            return f"{parts[1]}.{'.'.join(parts[2:]).replace('[*]', '')}"
    return selector.replace("[*]", "")


def _fact_dictionary_index(dictionary: FactDictionary) -> dict[str, FactDictionaryEntry]:
    entries: dict[str, FactDictionaryEntry] = {}
    for entry in dictionary.entries:
        entries[entry.fact_id] = entry
        entries.setdefault(entry.selector, entry)
    return entries


def _domain_field_for_entry(entry: FactDictionaryEntry) -> str:
    parsed = parse_selector(entry.selector)
    if not parsed.tokens:
        raise ValueError(f"domain view fact has no field token: {entry.fact_id}")
    return f"{selector_subject_type(parsed)}.{parsed.tokens[0]}"


def _manifest_facts(
    manifests: Sequence[FeatureManifest],
    dictionary: FactDictionary,
) -> list[tuple[FeatureManifest, str, object, FactDictionaryEntry, str | None]]:
    entries_by_key = _fact_dictionary_index(dictionary)
    result: list[tuple[FeatureManifest, str, object, FactDictionaryEntry, str | None]] = []
    for manifest in manifests:
        for contract in manifest.required_fact_sets:
            for fact in contract.facts:
                entry = entries_by_key.get(fact.selector) or entries_by_key.get(fact.fact_id)
                if entry is None:
                    raise ValueError(
                        f"fact is absent from dictionary: {manifest.feature_id}/{fact.selector}"
                    )
                view_field = (
                    _domain_field_for_entry(entry)
                    if entry.source_layer == "domain_view"
                    else None
                )
                result.append((manifest, contract.fact_set_id, fact, entry, view_field))
    return result


def _projection_rules(registry: ProjectionRegistry) -> dict[str, object]:
    return {
        rule.field_path: rule
        for view in registry.views
        for rule in view.field_rules
    }


def validate_fact_ownership(
    manifests: Sequence[FeatureManifest],
    ownership: FactOwnershipContract,
    dictionary: FactDictionary,
) -> list[V6ContractIssue]:
    issues: list[V6ContractIssue] = []
    actual = _manifest_facts(manifests, dictionary)
    if ownership.expected_feature_count != len(manifests):
        issues.append(
            V6ContractIssue(
                code="fact_ownership_feature_count_mismatch",
                message="fact ownership expected_feature_count differs from manifests",
            )
        )
    if ownership.expected_fact_count != len(actual):
        issues.append(
            V6ContractIssue(
                code="fact_ownership_fact_count_mismatch",
                message="fact ownership expected_fact_count differs from FeatureInputFacts",
            )
        )
    actual_by_key = {
        (manifest.feature_id, fact.fact_id): (
            manifest,
            contract_id,
            fact,
            entry,
            view_field,
        )
        for manifest, contract_id, fact, entry, view_field in actual
    }
    recorded_by_key = {
        (record.feature_id, record.fact_id): record for record in ownership.facts
    }
    missing = sorted(set(actual_by_key) - set(recorded_by_key))
    extra = sorted(set(recorded_by_key) - set(actual_by_key))
    if missing or extra:
        issues.append(
            V6ContractIssue(
                code="fact_ownership_coverage_mismatch",
                message=f"fact ownership coverage differs; missing={missing}, extra={extra}",
            )
        )
    for key in sorted(set(actual_by_key) & set(recorded_by_key)):
        manifest, contract_id, fact, entry, view_field = actual_by_key[key]
        record = recorded_by_key[key]
        if record.selector != fact.selector:
            issues.append(
                V6ContractIssue(
                    code="fact_ownership_selector_mismatch",
                    message="ownership selector differs from FeatureInputFact",
                    feature_id=manifest.feature_id,
                    field_path=view_field,
                )
            )
        if record.contract_id != contract_id:
            issues.append(
                V6ContractIssue(
                    code="fact_ownership_contract_mismatch",
                    message="ownership contract id differs from FeatureInputContract",
                    feature_id=manifest.feature_id,
                    field_path=view_field,
                )
            )
        if record.owner_layer != fact.source_layer or record.owner_layer != entry.source_layer:
            issues.append(
                V6ContractIssue(
                    code="fact_owner_layer_mismatch",
                    message="ownership layer differs from manifest and dictionary",
                    feature_id=manifest.feature_id,
                    field_path=view_field,
                )
            )
        if record.view_field_path != view_field:
            issues.append(
                V6ContractIssue(
                    code="fact_owning_view_field_mismatch",
                    message="ownership view field differs from the dictionary selector",
                    feature_id=manifest.feature_id,
                    field_path=view_field,
                )
            )
    return issues


def _expected_feature_consumers(
    manifests: Sequence[FeatureManifest],
    dictionary: FactDictionary,
) -> dict[str, list[tuple[str, str, str]]]:
    expected: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for manifest, contract_id, fact, entry, view_field in _manifest_facts(manifests, dictionary):
        if entry.source_layer != "domain_view" or view_field is None:
            continue
        expected[view_field].append((manifest.feature_id, contract_id, fact.fact_id))
    return expected


def _check_repo_ref(
    ref: str,
    *,
    root: Path,
    issues: list[V6ContractIssue],
    field_path: str,
    code: str,
) -> None:
    if is_packaged_runtime():
        return
    repo_path = ref.split("::", 1)[0]
    if not (root / repo_path).exists():
        issues.append(
            V6ContractIssue(
                code=code,
                message=f"consumer reference does not exist: {repo_path}",
                field_path=field_path,
            )
        )


def validate_view_field_consumers(
    manifests: Sequence[FeatureManifest],
    contract: ViewFieldConsumerContract,
    dictionary: FactDictionary,
    projection_registry: ProjectionRegistry,
    *,
    root: Path = ROOT,
) -> list[V6ContractIssue]:
    issues: list[V6ContractIssue] = []
    expected_fields = {
        f"{view_id}.{field_name}"
        for view_id, fields in VIEW_FIELDS.items()
        for field_name in fields
    }
    actual_fields = {field.field_path for field in contract.fields}
    if contract.expected_field_count != len(expected_fields):
        issues.append(
            V6ContractIssue(
                code="view_consumer_expected_count_mismatch",
                message="view consumer expected_field_count differs from registered fields",
            )
        )
    if len(contract.fields) != contract.expected_field_count:
        issues.append(
            V6ContractIssue(
                code="view_consumer_count_mismatch",
                message="view consumer record count differs from expected_field_count",
            )
        )
    missing = sorted(expected_fields - actual_fields)
    extra = sorted(actual_fields - expected_fields)
    if missing or extra:
        issues.append(
            V6ContractIssue(
                code="view_consumer_coverage_mismatch",
                message=f"view consumer coverage differs; missing={missing}, extra={extra}",
            )
        )

    projection_rules = _projection_rules(projection_registry)
    expected_features = _expected_feature_consumers(manifests, dictionary)
    for field in contract.fields:
        rule = projection_rules.get(field.field_path)
        if rule is None:
            issues.append(
                V6ContractIssue(
                    code="view_consumer_missing_projection_rule",
                    message="view field has no projection rule",
                    field_path=field.field_path,
                )
            )
            continue
        if field.projection_source_selectors != rule.source_selectors:
            issues.append(
                V6ContractIssue(
                    code="view_consumer_projection_source_mismatch",
                    message="view consumer projection sources differ from projection registry",
                    field_path=field.field_path,
                )
            )
        feature_consumers = [
            consumer for consumer in field.consumers if consumer.consumer_kind == "feature"
        ]
        expected = sorted(expected_features.get(field.field_path, []))
        actual = sorted(
            (consumer.feature_id, consumer.contract_id, consumer.fact_id)
            for consumer in feature_consumers
        )
        if actual != expected:
            issues.append(
                V6ContractIssue(
                    code="view_consumer_feature_closure_mismatch",
                    message="feature consumers differ from FeatureInputContracts",
                    field_path=field.field_path,
                )
            )
        if field.classification == "feature" and not feature_consumers:
            issues.append(
                V6ContractIssue(
                    code="view_field_orphan",
                    message="feature-classified view field has no feature consumer",
                    field_path=field.field_path,
                )
            )
        if field.classification == "feature":
            field_name = field.field_path.split(".", 1)[1]
            source_text_parts: list[str] = []
            for consumer in feature_consumers:
                for ref in consumer.implementation_refs:
                    _check_repo_ref(
                        ref,
                        root=root,
                        issues=issues,
                        field_path=field.field_path,
                        code="view_consumer_missing_implementation",
                    )
                    path = root / ref.split("::", 1)[0]
                    if path.is_file():
                        source_text_parts.append(
                            path.read_text(encoding="utf-8")
                        )
                for ref in consumer.test_refs:
                    _check_repo_ref(
                        ref,
                        root=root,
                        issues=issues,
                        field_path=field.field_path,
                        code="view_consumer_missing_test",
                    )
            if source_text_parts and not any(
                field_name in text for text in source_text_parts
            ):
                issues.append(
                    V6ContractIssue(
                        code="view_consumer_field_not_referenced",
                        message="feature consumer code does not reference the field name",
                        field_path=field.field_path,
                    )
                )
        if field.classification == "infrastructure":
            if not field.consumers:
                issues.append(
                    V6ContractIssue(
                        code="view_field_orphan",
                        message="infrastructure-classified view field has no consumer",
                        field_path=field.field_path,
                    )
                )
            for consumer in field.consumers:
                for ref in consumer.implementation_refs:
                    _check_repo_ref(
                        ref,
                        root=root,
                        issues=issues,
                        field_path=field.field_path,
                        code="view_consumer_missing_implementation",
                    )
                for ref in consumer.test_refs:
                    _check_repo_ref(
                        ref,
                        root=root,
                        issues=issues,
                        field_path=field.field_path,
                        code="view_consumer_missing_test",
                    )
        if field.classification == "deprecated":
            issues.append(
                V6ContractIssue(
                    code="deprecated_field_still_registered",
                    message="deprecated view field is still present in the active payload schema",
                    field_path=field.field_path,
                )
            )
    raw_path = VIEW_FIELD_CONSUMERS_PATH.read_text(encoding="utf-8")
    if "audit_only" in raw_path:
        issues.append(
            V6ContractIssue(
                code="view_field_audit_only_forbidden",
                message="audit_only is not a valid view-field classification",
            )
        )
    return issues


def validate_no_dual_source(
    manifests: Sequence[FeatureManifest],
    field_contract: ViewFieldConsumerContract,
) -> list[V6ContractIssue]:
    issues: list[V6ContractIssue] = []
    field_by_path = {field.field_path: field for field in field_contract.fields}
    for manifest in manifests:
        raw_paths = {
            canonical_selector_path(fact.selector)
            for contract in manifest.required_fact_sets
            for fact in contract.facts
            if fact.source_layer in {"shared", "derived"}
        }
        for contract in manifest.required_fact_sets:
            for fact in contract.facts:
                if fact.source_layer != "domain_view":
                    continue
                if fact.selector.startswith("domain_view."):
                    parts = fact.selector.split(".")
                    field_path = ".".join(parts[1:3])
                else:
                    continue
                field = field_by_path.get(field_path)
                if field is None:
                    continue
                aliases = {
                    canonical_selector_path(selector)
                    for selector in field.projection_source_selectors
                }
                collisions = sorted(raw_paths & aliases)
                if collisions:
                    issues.append(
                        V6ContractIssue(
                            code="dual_source_raw_and_domain_view",
                            message=(
                                "a feature reads the same field through raw and domain_view "
                                f"sources: {collisions}"
                            ),
                            feature_id=manifest.feature_id,
                            field_path=field_path,
                        )
                    )
    return issues


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_truth_source(
    truth_source: FeatureTruthSource,
    contracts: Sequence[FeatureContract],
    manifests: Sequence[FeatureManifest],
    tables: Sequence[DecisionTable],
    rule_groups: Sequence[RuleGroupDocument],
    *,
    root: Path = ROOT,
) -> list[V6ContractIssue]:
    issues: list[V6ContractIssue] = []
    entries = {entry.feature_id: entry for entry in truth_source.entries}
    feature_ids = {manifest.feature_id for manifest in manifests}
    if truth_source.expected_feature_count != len(feature_ids):
        issues.append(
            V6ContractIssue(
                code="truth_source_feature_count_mismatch",
                message="truth source expected_feature_count differs from manifests",
            )
        )
    if set(entries) != feature_ids:
        issues.append(
            V6ContractIssue(
                code="truth_source_feature_set_mismatch",
                message="truth source entries do not exactly cover manifests",
            )
        )
    table_by_feature = {table.feature_id: table for table in tables}
    groups_by_feature = {groups.feature_id: groups for groups in rule_groups}
    contract_by_feature = {contract.feature_id: contract for contract in contracts}
    for feature_id in sorted(feature_ids & set(entries)):
        entry = entries[feature_id]
        contract = contract_by_feature.get(feature_id)
        table = table_by_feature.get(feature_id)
        groups = groups_by_feature.get(feature_id)
        if contract is None:
            issues.append(
                V6ContractIssue(
                    code="truth_source_missing_contract",
                    message="truth source feature has no loaded contract",
                    feature_id=feature_id,
                )
            )
            continue
        if entry.contract_id != contract.contract_id:
            issues.append(
                V6ContractIssue(
                    code="truth_source_contract_id_mismatch",
                    message="truth source contract id differs from contract",
                    feature_id=feature_id,
                )
            )
        if entry.contract_version != contract.contract_version:
            issues.append(
                V6ContractIssue(
                    code="truth_source_contract_version_mismatch",
                    message="truth source contract version differs from contract",
                    feature_id=feature_id,
                )
            )
        if table is None or entry.manifest_version != contract.manifest.version:
            issues.append(
                V6ContractIssue(
                    code="truth_source_manifest_version_mismatch",
                    message="truth source manifest version differs from contract",
                    feature_id=feature_id,
                )
            )
        if table is None or (
            entry.decision_table_id != table.decision_table_id
            or entry.decision_table_version != table.decision_table_version
        ):
            issues.append(
                V6ContractIssue(
                    code="truth_source_table_version_mismatch",
                    message="truth source decision-table identity differs",
                    feature_id=feature_id,
                )
            )
        if groups is None:
            issues.append(
                V6ContractIssue(
                    code="truth_source_missing_rule_groups",
                    message="truth source feature has no rule groups",
                    feature_id=feature_id,
                )
            )
        for artifact in entry.artifacts:
            path = root / artifact.path
            if not path.is_file():
                issues.append(
                    V6ContractIssue(
                        code="truth_source_artifact_missing",
                        message=f"artifact path does not exist: {artifact.path}",
                        feature_id=feature_id,
                    )
                )
                continue
            if _sha256_file(path) != artifact.sha256:
                issues.append(
                    V6ContractIssue(
                        code="truth_source_digest_mismatch",
                        message=f"artifact digest differs: {artifact.path}",
                        feature_id=feature_id,
                    )
                )
    return issues


def validate_v6_contracts(
    *,
    root: Path = ROOT,
    manifests: Sequence[FeatureManifest] | None = None,
    tables: Sequence[DecisionTable] | None = None,
    rule_groups: Sequence[RuleGroupDocument] | None = None,
    contracts: Sequence[FeatureContract] | None = None,
    truth_source: FeatureTruthSource | None = None,
    ownership: FactOwnershipContract | None = None,
    view_fields: ViewFieldConsumerContract | None = None,
    dictionary: FactDictionary | None = None,
    projection_registry: ProjectionRegistry | None = None,
) -> V6ContractReport:
    loaded_manifests = list(
        manifests
        or [
            load_feature_manifest(path)
            for path in sorted((root / "rules/v6/manifests").glob("*.yaml"))
        ]
    )
    loaded_tables = list(
        tables
        or [
            load_decision_table(path)
            for path in sorted((root / "rules/v6/tables").glob("*.yaml"))
        ]
    )
    loaded_groups = list(rule_groups or load_all_rule_groups(root / "rules/v6/rule_groups"))
    loaded_contracts = list(
        contracts or load_all_contracts(root / "rules/v6/feature_contracts")
    )
    loaded_truth = truth_source or load_feature_truth_source(
        root / "rules/v6/contracts/feature_truth_source.yaml"
    )
    loaded_ownership = ownership or load_fact_ownership(
        root / "rules/v6/contracts/fact_ownership.yaml"
    )
    loaded_view_fields = view_fields or load_view_field_consumers(
        root / "rules/v6/contracts/view_field_consumers.yaml"
    )
    dictionary = dictionary or load_fact_dictionary()
    projection_registry = projection_registry or load_projection_registry()

    feature_report = validate_feature_contracts(
        loaded_manifests,
        loaded_tables,
        loaded_groups,
        loaded_contracts,
    )
    issues: list[V6ContractIssue] = [
        V6ContractIssue.model_validate(issue.model_dump(mode="json"))
        for issue in feature_report.issues
    ]
    issues.extend(
        validate_truth_source(
            loaded_truth,
            loaded_contracts,
            loaded_manifests,
            loaded_tables,
            loaded_groups,
            root=root,
        )
    )
    issues.extend(
        validate_fact_ownership(
            loaded_manifests,
            loaded_ownership,
            dictionary,
        )
    )
    issues.extend(
        validate_view_field_consumers(
            loaded_manifests,
            loaded_view_fields,
            dictionary,
            projection_registry,
            root=root,
        )
    )
    issues.extend(
        validate_no_dual_source(
            loaded_manifests,
            loaded_view_fields,
        )
    )
    classification_counts = Counter(
        field.classification for field in loaded_view_fields.fields
    )
    fact_count = sum(
        len(fact_contract.facts)
        for manifest in loaded_manifests
        for fact_contract in manifest.required_fact_sets
    )
    return V6ContractReport(
        ok=not issues,
        issues=issues,
        feature_count=len(loaded_manifests),
        view_field_count=len(loaded_view_fields.fields),
        fact_count=fact_count,
        classification_counts=dict(sorted(classification_counts.items())),
        report_digest=canonical_hash(
            {
                "features": sorted(manifest.feature_id for manifest in loaded_manifests),
                "issues": [issue.model_dump(mode="json") for issue in issues],
            }
        ),
    )


def _default_contract_stamp() -> tuple[int, ...]:
    roots = (
        ROOT / "rules/v6/feature_contracts",
        ROOT / "rules/v6/manifests",
        ROOT / "rules/v6/tables",
        ROOT / "rules/v6/rule_groups",
        ROOT / "rules/v6/contracts",
    )
    files = [ROOT / "rules/v6/registry/fact_dictionary.yaml", ROOT / "rules/v6/registry/projection_registry.yaml"]
    for directory in roots:
        files.extend(sorted(directory.glob("*.yaml")))
    return tuple(path.stat().st_mtime_ns for path in files if path.exists())


@lru_cache(maxsize=4)
def _validate_default_bundle_cached(_stamp: tuple[int, ...]) -> V6ContractReport:
    return validate_v6_contracts()


def validate_loaded_default_bundle(
    manifests: Sequence[FeatureManifest],
    decision_tables: Sequence[DecisionTable],
) -> FeatureContractReport:
    stamp = _default_contract_stamp()
    report = _validate_default_bundle_cached(stamp)
    loaded_manifest_ids = {manifest.feature_id for manifest in manifests}
    loaded_table_ids = {table.feature_id for table in decision_tables}
    expected_ids = {
        manifest.feature_id
        for manifest in [
            load_feature_manifest(path)
            for path in sorted(MANIFEST_DIR.glob("*.yaml"))
        ]
    }
    if loaded_manifest_ids != expected_ids or loaded_table_ids != expected_ids:
        return FeatureContractReport(
            ok=False,
            issues=[
                FeatureContractIssue(
                    code="default_bundle_partial_load",
                    message="default load does not contain the complete generated feature set",
                )
            ],
            manifest_count=len(manifests),
            decision_table_count=len(decision_tables),
            rule_group_count=0,
            contract_count=0,
            report_digest=canonical_hash(
                {"reason": "default_bundle_partial_load"}
            ),
        )
    return FeatureContractReport(
        ok=report.ok,
        issues=[
            FeatureContractIssue.model_validate(issue.model_dump(mode="json"))
            for issue in report.issues
        ],
        manifest_count=report.feature_count,
        decision_table_count=report.feature_count,
        rule_group_count=report.feature_count,
        contract_count=report.feature_count,
        report_digest=report.report_digest,
    )
