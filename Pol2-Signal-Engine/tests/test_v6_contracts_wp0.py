from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from pol2_ir.v6.contract_validator import (
    ViewFieldConsumerRecord,
    load_fact_ownership,
    load_view_field_consumers,
    validate_fact_ownership,
    validate_manifest_table_equivalence,
    validate_no_dual_source,
    validate_rule_group_bindings,
    validate_v6_contracts,
    validate_view_field_consumers,
)
from pol2_ir.v6.contracts import FeatureInputFact, canonical_hash
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_contract import (
    FEATURE_CONTRACT_DIR,
    load_all_contracts,
    load_all_rule_groups,
    load_feature_truth_source,
    validate_feature_contracts,
)
from pol2_ir.v6.feature_manifest import load_feature_bundle
from pol2_ir.v6.projection_registry import load_projection_registry
from pol2_ir.v6.view_specs import VIEW_FIELDS


ROOT = Path(__file__).resolve().parents[1]
PAYLOAD_SCHEMA = ROOT / "rules/schemas/v6/domain_view_payloads.schema.json"


def _bundle():
    return load_feature_bundle()


def test_feature_contracts_materialize_all_generated_artifacts() -> None:
    bundle = _bundle()
    contracts = load_all_contracts(FEATURE_CONTRACT_DIR)
    rule_groups = load_all_rule_groups()
    assert len(contracts) == 38
    assert len(rule_groups) == 38
    report = validate_feature_contracts(
        bundle.manifests,
        bundle.decision_tables,
        rule_groups,
        contracts,
    )
    assert report.ok, report.issues
    manifest_by_id = {manifest.feature_id: manifest for manifest in bundle.manifests}
    table_by_id = {table.feature_id: table for table in bundle.decision_tables}
    groups_by_id = {groups.feature_id: groups for groups in rule_groups}
    for contract in contracts:
        assert contract.materialize_manifest() == manifest_by_id[contract.feature_id]
        assert contract.materialize_decision_table() == table_by_id[contract.feature_id]
        assert contract.materialize_rule_groups() == groups_by_id[contract.feature_id]


def test_manifest_table_equivalence() -> None:
    bundle = _bundle()
    table_by_id = {table.feature_id: table for table in bundle.decision_tables}
    for manifest in bundle.manifests:
        table = table_by_id[manifest.feature_id]
        issues = validate_manifest_table_equivalence(manifest, table)
        assert not issues, (manifest.feature_id, issues)

    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-HONESTY"
    )
    mutated = manifest.model_copy(update={"positive_condition": None})
    codes = {
        issue.code
        for issue in validate_manifest_table_equivalence(
            mutated,
            table_by_id[manifest.feature_id],
        )
    }
    assert "positive_condition_mismatch" in codes


def test_rule_group_row_selector_bindings_are_bidirectional() -> None:
    bundle = _bundle()
    table_by_id = {table.feature_id: table for table in bundle.decision_tables}
    groups_by_id = {
        groups.feature_id: groups for groups in load_all_rule_groups()
    }
    for manifest in bundle.manifests:
        table = table_by_id[manifest.feature_id]
        groups = groups_by_id[manifest.feature_id]
        issues = validate_rule_group_bindings(manifest, table, groups)
        assert not issues, (manifest.feature_id, issues)

    groups = groups_by_id["ATOM-HONESTY"]
    first = groups.rule_groups[0]
    broken = groups.model_copy(
        update={
            "rule_groups": [
                first.model_copy(update={"row_ids": ["ROW-NOT-BOUND"]}),
                *groups.rule_groups[1:],
            ]
        }
    )
    codes = {
        issue.code
        for issue in validate_rule_group_bindings(
            next(m for m in bundle.manifests if m.feature_id == "ATOM-HONESTY"),
            table_by_id["ATOM-HONESTY"],
            broken,
        )
    }
    assert "rule_group_row_selector_mismatch" in codes


def test_view_field_consumer_closure() -> None:
    bundle = _bundle()
    contract = load_view_field_consumers()
    expected_field_count = sum(len(fields) for fields in VIEW_FIELDS.values())
    assert len(contract.fields) == contract.expected_field_count == expected_field_count
    assert {field.classification for field in contract.fields}.issubset(
        {"feature", "infrastructure", "deprecated"}
    )
    assert "audit_only" not in contract.model_dump_json()
    expected_paths = {
        f"{view_id}.{field_name}"
        for view_id, fields in VIEW_FIELDS.items()
        for field_name in fields
    }
    assert {field.field_path for field in contract.fields} == expected_paths
    issues = validate_view_field_consumers(
        bundle.manifests,
        contract,
        load_fact_dictionary(),
        load_projection_registry(),
        root=ROOT,
    )
    assert not issues, issues
    for field in contract.fields:
        if field.classification == "infrastructure":
            assert field.consumers
            assert all(consumer.test_refs for consumer in field.consumers)


def test_fact_ownership_covers_every_feature_input_fact() -> None:
    bundle = _bundle()
    ownership = load_fact_ownership()
    issues = validate_fact_ownership(
        bundle.manifests,
        ownership,
        load_fact_dictionary(),
    )
    assert not issues, issues
    assert ownership.expected_feature_count == 38
    assert ownership.expected_fact_count == len(ownership.facts)
    assert ownership.expected_fact_count == sum(
        len(contract.facts)
        for manifest in bundle.manifests
        for contract in manifest.required_fact_sets
    )


def test_no_dual_source_for_domain_field() -> None:
    bundle = _bundle()
    contract = load_view_field_consumers()
    issues = validate_no_dual_source(bundle.manifests, contract)
    assert not issues, issues

    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-HARM-OCCURRED"
    )
    input_contract = manifest.required_fact_sets[0]
    template = next(
        fact
        for fact in input_contract.facts
        if fact.selector.startswith("shared.")
    )
    raw_duplicate = FeatureInputFact.model_validate(
        {
            **template.model_dump(mode="json"),
            "fact_id": "F-DUAL-SOURCE-DEMO",
            "selector": "shared.outcome.baseline_evidence_refs",
            "source_layer": "shared",
        }
    )
    mutated_contract = input_contract.model_copy(
        update={"facts": [*input_contract.facts, raw_duplicate]}
    )
    mutated_manifest = manifest.model_copy(
        update={"required_fact_sets": [mutated_contract]}
    )
    mutated = [
        mutated_manifest if item.feature_id == manifest.feature_id else item
        for item in bundle.manifests
    ]
    codes = {issue.code for issue in validate_no_dual_source(mutated, contract)}
    assert "dual_source_raw_and_domain_view" in codes


def test_unclassified_and_audit_only_view_fields_fail_closed() -> None:
    contract = load_view_field_consumers()
    infrastructure = next(
        field for field in contract.fields if field.classification == "infrastructure"
    )
    payload = infrastructure.model_dump(mode="json")
    payload["classification"] = "audit_only"
    with pytest.raises(ValidationError):
        ViewFieldConsumerRecord.model_validate(payload)

    orphan = infrastructure.model_copy(update={"consumers": []})
    mutated = contract.model_copy(
        update={
            "fields": [
                orphan if field.field_path == infrastructure.field_path else field
                for field in contract.fields
            ]
        }
    )
    issues = validate_view_field_consumers(
        _bundle().manifests,
        mutated,
        load_fact_dictionary(),
        load_projection_registry(),
        root=ROOT,
    )
    assert "view_field_orphan" in {issue.code for issue in issues}


def test_view_field_schema_and_fingerprint_consumers() -> None:
    schema = json.loads(PAYLOAD_SCHEMA.read_text(encoding="utf-8"))
    contract = load_view_field_consumers()
    for field in contract.fields:
        view_id, field_name = field.field_path.split(".", 1)
        properties = schema["$defs"][view_id].get("properties", {})
        assert field_name in properties, field.field_path
        first = canonical_hash({"payload": {field.field_path: "left"}})
        second = canonical_hash(
            {"payload": {field.field_path: "right"}, "other": True}
        )
        assert first != second, field.field_path


def test_master_contract_validator_is_green_and_stable() -> None:
    first = validate_v6_contracts()
    second = validate_v6_contracts()
    assert first.ok, first.issues
    assert first.feature_count == 38
    assert first.view_field_count == sum(
        len(fields) for fields in VIEW_FIELDS.values()
    )
    assert first.report_digest == second.report_digest
    truth = load_feature_truth_source()
    assert truth.expected_feature_count == 38
    assert len(truth.entries) == 38
