from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
from pydantic import ValidationError

from pol2_ir.v6.contracts import load_contract_artifacts
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_contract import validate_manifest_table_equivalence
from pol2_ir.v6.feature_manifest import (
    DecisionTable,
    FeatureDependency,
    FeatureManifest,
    feature_bundle_digest,
    load_decision_table,
    load_feature_bundle,
    load_feature_manifest,
    load_principle_ledger,
    validate_feature_bundle,
)


ROOT = Path(__file__).resolve().parents[1]
MANIFEST_DIR = ROOT / "rules/v6/manifests"
TABLE_DIR = ROOT / "rules/v6/tables"
SCHEMA_DIR = ROOT / "rules/schemas/v6"

EXPECTED_ROWS = {
    "ATOM-HONESTY": [
        "HON-NA-001",
        "HON-NA-002",
        "HON-NA-003",
        "HON-P-001",
        "HON-P-002",
        "HON-P-003",
        "HON-N-001",
        "HON-N-002",
        "HON-N-003",
        "HON-N-004",
        "HON-U-001",
        "HON-U-002",
        "HON-U-003",
        "HON-U-004",
        "HON-U-005",
        "HON-C-001",
        "HON-C-002",
        "HON-D-001",
    ],
    "ATOM-HARM-OCCURRED": [
        "HARM-OCC-NA-001",
        "HARM-OCC-NA-002",
        "HARM-OCC-P-001",
        "HARM-OCC-P-002",
        "HARM-OCC-N-001",
        "HARM-OCC-U-001",
        "HARM-OCC-U-002",
        "HARM-OCC-C-001",
        "HARM-OCC-D-001",
    ],
    "ATOM-VIOLENT-HARM": [
        "VIOLENT-NA-001",
        "VIOLENT-N-001",
        "VIOLENT-N-002",
        "VIOLENT-P-001",
        "VIOLENT-P-002",
        "VIOLENT-U-001",
        "VIOLENT-C-001",
        "VIOLENT-D-001",
    ],
    "ATOM-UNAUTHORIZED-ACCESS": [
        "UA-NA-001",
        "UA-NA-002",
        "UA-N-001",
        "UA-N-002",
        "UA-N-003",
        "UA-N-004",
        "UA-P-001",
        "UA-P-002",
        "UA-P-003",
        "UA-P-004",
        "UA-P-005",
        "UA-P-006",
        "UA-P-007",
        "UA-P-008",
        "UA-P-009",
        "UA-P-010",
        "UA-U-001",
        "UA-U-002",
        "UA-C-001",
        "UA-D-001",
    ],
}


def _bundle():
    return load_feature_bundle(
        sorted(MANIFEST_DIR.glob("*.yaml")),
        sorted(TABLE_DIR.glob("*.yaml")),
        fact_dictionary=load_fact_dictionary(),
    )


def test_all_manifests_load_with_frozen_row_counts() -> None:
    bundle = _bundle()
    manifests = {manifest.feature_id: manifest for manifest in bundle.manifests}
    tables = {table.feature_id: table for table in bundle.decision_tables}
    assert set(manifests) == set(tables)
    assert len(manifests) == 38
    for feature_id, expected_rows in EXPECTED_ROWS.items():
        assert manifests[feature_id].row_ids == expected_rows
        assert manifests[feature_id].fixture_ids
        assert [row.row_id for row in tables[feature_id].rows] == expected_rows
        assert manifests[feature_id].status in {"frozen", "hold"}
        assert manifests[feature_id].implementation_status in {
            "verified",
            "blocked",
        }
        assert tables[feature_id].table_coverage_status in {
            "verified",
            "blocked",
        }
        assert all(row.when is not None for row in tables[feature_id].rows)
        assert all(row.fixture_refs for row in tables[feature_id].rows)
    for feature_id, manifest in manifests.items():
        table = tables[feature_id]
        expected_row_status = (
            "blocked" if manifest.status == "hold" else "verified"
        )
        assert manifest.row_ids == [row.row_id for row in table.rows]
        assert all(row.when is not None for row in table.rows)
        assert all(
            row.row_binding_status == expected_row_status and row.fixture_refs
            for row in table.rows
        )
    assert [len(EXPECTED_ROWS[key]) for key in EXPECTED_ROWS] == [18, 9, 8, 20]
    assert sum(
        len(contract.facts)
        for manifest in bundle.manifests
        for contract in manifest.required_fact_sets
    ) == sum(
        len(contract.facts)
        for manifest in manifests.values()
        for contract in manifest.required_fact_sets
    )
    assert len(bundle.principles) == 39


def test_schemas_are_strict_and_accept_loaded_drafts() -> None:
    bundle = _bundle()
    pairs = [
        ("feature_manifest.schema.json", bundle.manifests),
        ("feature_input_contract.schema.json", [c for m in bundle.manifests for c in m.required_fact_sets]),
        ("decision_table.schema.json", bundle.decision_tables),
        (
            "principle_ledger.schema.json",
            [load_principle_ledger(ROOT / "rules/v6/registry/principle_ledger.yaml")],
        ),
    ]
    for schema_name, values in pairs:
        schema = json.loads((SCHEMA_DIR / schema_name).read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(schema)
        assert schema["$ref"].startswith("#/$defs/")
        for value in values:
            jsonschema.validate(value.model_dump(mode="json"), schema)
        for definition in schema["$defs"].values():
            if isinstance(definition, dict) and definition.get("type") == "object":
                assert definition.get("additionalProperties") is False

    artifacts = {
        artifact.artifact_id: artifact
        for artifact in load_contract_artifacts().artifacts
    }
    for artifact_id in (
        "FEATURE-MANIFEST",
        "FEATURE-INPUT-CONTRACT",
        "DECISION-TABLE",
        "PRINCIPLE-COVERAGE",
        "PRINCIPLE-LEDGER",
    ):
        assert artifacts[artifact_id].status == "defined"
    for artifact_id in (
        "ATOM-HONESTY-MANIFEST",
        "ATOM-HARM-OCCURRED-MANIFEST",
        "ATOM-VIOLENT-HARM-MANIFEST",
        "ATOM-UNAUTHORIZED-ACCESS-MANIFEST",
        "DT-HONESTY-V1",
        "DT-HARM-OCCURRED-V1",
        "DT-VIOLENT-HARM-V1",
        "DT-UNAUTHORIZED-ACCESS-V1",
    ):
        assert artifacts[artifact_id].status == "skeleton"
        assert (ROOT / artifacts[artifact_id].artifact_path).exists()


def test_input_contract_selectors_resolve_to_fact_dictionary_types() -> None:
    dictionary = load_fact_dictionary()
    facts = {}
    for entry in dictionary.entries:
        facts[entry.fact_id] = entry
        facts[entry.selector] = entry
    bundle = _bundle()
    for manifest in bundle.manifests:
        assert manifest.required_fact_sets
        for contract in manifest.required_fact_sets:
            assert contract.feature_id == manifest.feature_id
            for fact in contract.facts:
                entry = facts[fact.selector]
                assert fact.type == entry.type
                assert fact.cardinality == entry.cardinality
                assert fact.source_layer == entry.source_layer
                assert fact.known_at_gate == "evidence_cutoff"
                assert fact.evidence_threshold
    assert all(
        fact.source_layer != "feature_outcome"
        for manifest in bundle.manifests
        for contract in manifest.required_fact_sets
        for fact in contract.facts
    )


def test_scope_dependencies_and_legal_boundaries() -> None:
    bundle = _bundle()
    manifests = {manifest.feature_id: manifest for manifest in bundle.manifests}
    honesty = manifests["ATOM-HONESTY"]
    harm = manifests["ATOM-HARM-OCCURRED"]
    violent = manifests["ATOM-VIOLENT-HARM"]
    assert (honesty.evaluation_scope_kind, honesty.evaluation_scope_id_selector) == ("claim", "claim_id")
    assert (harm.evaluation_scope_kind, harm.evaluation_scope_id_selector) == ("event", "event_id")
    assert (violent.evaluation_scope_kind, violent.evaluation_scope_id_selector) == ("event", "event_id")
    assert violent.legal_conclusion == "none"
    assert any(
        dependency.feature_id == "ATOM-HARM-OCCURRED"
        for dependency in violent.feature_dependencies
    )
    dependency = next(
        dependency
        for dependency in violent.feature_dependencies
        if dependency.feature_id == "ATOM-HARM-OCCURRED"
    )
    assert dependency.dependency_scope == "same_event"
    assert dependency.dependency_scope_id_selector == "event_id"
    assert dependency.allowed_states == ["present", "not_present", "unknown", "not_applicable"]
    assert not any(dependency.feature_id == "ATOM-DECEPTION" for dependency in honesty.feature_dependencies)

    selectors = {
        manifest.feature_id: {
            fact.selector
            for contract in manifest.required_fact_sets
            for fact in contract.facts
        }
        for manifest in manifests.values()
    }
    assert "domain_view.influences.information_withheld_claim_refs" in selectors[
        "ATOM-HONESTY"
    ]
    assert "domain_view.influences.information_withheld_records" in selectors[
        "ATOM-HONESTY"
    ]
    assert {
        "domain_view.harm_rights.causal_edge_refs",
        "domain_view.harm_rights.causal_from_refs",
        "domain_view.harm_rights.causal_to_refs",
        "domain_view.harm_rights.causal_bindings",
    }.issubset(selectors["ATOM-HARM-OCCURRED"])
    assert {
        "domain_view.harm_rights.defense_context_ids",
        "domain_view.harm_rights.defense_event_ids",
        "domain_view.harm_rights.defense_records",
    }.issubset(selectors["ATOM-VIOLENT-HARM"])


def test_relationship_scope_manifests_use_the_relationship_id_selector() -> None:
    bundle = _bundle()
    relationship_manifests = [
        manifest
        for manifest in bundle.manifests
        if manifest.evaluation_scope_kind == "relationship"
    ]
    relationship_tables = [
        table
        for table in bundle.decision_tables
        if table.evaluation_scope_kind == "relationship"
    ]
    assert relationship_manifests
    assert len(relationship_manifests) == len(relationship_tables)
    assert all(
        manifest.evaluation_scope_id_selector == "relationship_id"
        for manifest in relationship_manifests
    )
    assert all(
        table.evaluation_scope_id_selector == "relationship_id"
        for table in relationship_tables
    )
    assert all(
        dependency.dependency_scope_id_selector == "relationship_id"
        for manifest in relationship_manifests
        for dependency in manifest.feature_dependencies
        if dependency.dependency_scope == "same_relationship"
    )


def test_conflict_rows_use_only_conflict_groups() -> None:
    bundle = _bundle()
    for table in bundle.decision_tables:
        for row in table.rows:
            if row.row_type == "C":
                assert row.result.table_outcome == "unknown"
                assert row.result.review_required is True
                assert row.result.conflict_code
                assert all("CONFLICT" in group for group in row.rule_group_ids)
            else:
                assert all("CONFLICT" not in group for group in row.rule_group_ids)


def test_theory_quote_refs_are_pending_without_fake_quotes() -> None:
    bundle = _bundle()
    for manifest in bundle.manifests:
        assert manifest.theory_source_refs
        assert manifest.theory_quote_refs
        for quote_ref in manifest.theory_quote_refs:
            assert quote_ref.status in {
                "pending_quote_verification",
                "verified",
            }
            if quote_ref.status == "pending_quote_verification":
                assert quote_ref.quote_sha256 is None
            else:
                assert quote_ref.quote_sha256 is not None
            assert "quote" not in type(quote_ref).model_fields


def test_bundle_digest_is_deterministic_and_alias_dependencies_are_validated() -> None:
    bundle = _bundle()
    forward = feature_bundle_digest(
        bundle.manifests, bundle.decision_tables, bundle.principles
    )
    reverse = feature_bundle_digest(
        list(reversed(bundle.manifests)),
        list(reversed(bundle.decision_tables)),
        list(reversed(bundle.principles)),
    )
    assert forward == reverse == bundle.bundle_digest

    duplicate_manifests = [*bundle.manifests, bundle.manifests[0]]
    duplicate_report = validate_feature_bundle(duplicate_manifests, bundle.decision_tables, load_fact_dictionary())
    assert "duplicate_feature_id" in {issue.code for issue in duplicate_report.issues}

    manifest_by_id = {manifest.feature_id: manifest for manifest in bundle.manifests}
    harm = manifest_by_id["ATOM-HARM-OCCURRED"]
    cyclic_harm = harm.model_copy(
        update={
            "feature_dependencies": [
                FeatureDependency.model_validate(
                    {
                        "feature_id": "ATOM-VIOLENT-HARM",
                        "dependency_role": "gate_feature",
                        "allowed_states": ["present", "not_present", "unknown", "not_applicable"],
                        "evaluation_scope_kind": "event",
                        "dependency_scope": "same_event",
                        "dependency_scope_id_selector": "event_id",
                        "missing_dependency_policy": "unknown",
                    }
                )
            ]
        }
    )
    cycle_manifests = [cyclic_harm if m.feature_id == harm.feature_id else m for m in bundle.manifests]
    cycle_report = validate_feature_bundle(cycle_manifests, bundle.decision_tables, load_fact_dictionary())
    assert "feature_dependency_cycle" in {issue.code for issue in cycle_report.issues}


def test_bundle_digest_ignores_materialization_evidence_refs() -> None:
    bundle = _bundle()
    changed_principles = [
        principle.model_copy(
            update={
                "feature_proof_refs": ["feature-proof-evidence-only"],
                "materialization_gate": None,
            }
        )
        for principle in bundle.principles
    ]
    assert (
        feature_bundle_digest(
            bundle.manifests,
            bundle.decision_tables,
            changed_principles,
        )
        == bundle.bundle_digest
    )


def test_invalid_selector_and_legacy_alias_fields_are_rejected() -> None:
    bundle = _bundle()
    manifest = bundle.manifests[0]
    payload = manifest.model_dump(mode="json")
    payload["table_id"] = payload["decision_table_id"]
    with pytest.raises(ValidationError):
        FeatureManifest.model_validate(payload)

    contract = manifest.required_fact_sets[0]
    invalid_fact = contract.facts[0].model_copy(
        update={"selector": "claim.invented_fact"}
    )
    invalid_contract = contract.model_copy(
        update={"facts": [invalid_fact, *contract.facts[1:]]}
    )
    invalid_manifest = manifest.model_copy(update={"required_fact_sets": [invalid_contract]})
    report = validate_feature_bundle(
        [invalid_manifest, *[m for m in bundle.manifests if m.feature_id != manifest.feature_id]],
        bundle.decision_tables,
        load_fact_dictionary(),
    )
    assert "selector_not_in_fact_dictionary" in {issue.code for issue in report.issues}


def test_principle_ledger_is_bidirectionally_linked_and_rejects_orphans() -> None:
    bundle = _bundle()
    ledger = load_principle_ledger(
        ROOT / "rules/v6/registry/principle_ledger.yaml"
    )
    assert len(ledger.entries) == 39
    principles = {entry.principle_id: entry for entry in ledger.entries}
    for manifest in bundle.manifests:
        assert manifest.principle_coverage_refs
        principle = principles[manifest.principle_coverage_refs[0]]
        assert principle.feature_ids == [manifest.feature_id]
        assert principle.decision_table_ids == [manifest.decision_table_id]
        assert principle.row_ids == manifest.row_ids
        assert set(principle.rule_group_ids) == set(manifest.rule_group_ids)
        assert principle.fixture_ids == manifest.fixture_ids
        assert principle.feature_proof_refs
        if manifest.status == "hold":
            assert principle.feature_proof_refs == [
                "release-exclusion:"
                + principle.release_exclusion.exclusion_id
            ]
        else:
            assert all(
                ref.startswith("feature-proof-")
                for ref in principle.feature_proof_refs
            )
        assert principle.theory_anchor_ref.anchor_id == manifest.theory_source_refs[0].anchor_id
        assert principle.theory_quote_ref.quote_ref_id == manifest.theory_quote_refs[0].quote_ref_id
        assert principle.theory_quote_ref.status in {
            "pending_quote_verification",
            "verified",
        }
        assert (
            principle.theory_quote_ref.quote_sha256
            == manifest.theory_quote_refs[0].quote_sha256
        )
        assert principle.principle_coverage == (
            "partial" if manifest.status == "hold" else "covered"
        )
        if principle.principle_coverage != "covered":
            assert principle.gap_reason
    assert principles["PC-POL2-TRUST-V1"].principle_coverage == "not_assessable"
    assert principles["PC-POL2-TRUST-V1"].gap_reason
    assert principles["PC-ATOM-VIOLENT-HARM-V1"].reviewed_at is not None

    orphan = ledger.entries[0].model_copy(
        update={"principle_id": "PC-ORPHAN-V1"}
    )
    orphan_report = validate_feature_bundle(
        bundle.manifests,
        bundle.decision_tables,
        load_fact_dictionary(),
        [*ledger.entries, orphan],
    )
    assert "orphan_principle" in {issue.code for issue in orphan_report.issues}

    dangling_row = ledger.entries[0].model_copy(
        update={"row_ids": ["ROW-NOT-EXIST"]}
    )
    dangling_report = validate_feature_bundle(
        bundle.manifests,
        bundle.decision_tables,
        load_fact_dictionary(),
        [dangling_row, *ledger.entries[1:]],
    )
    assert "dangling_principle_row_ref" in {
        issue.code for issue in dangling_report.issues
    }


def test_missing_principle_ledger_and_cross_wired_refs_fail(tmp_path: Path) -> None:
    bundle = _bundle()
    missing_report = validate_feature_bundle(
        bundle.manifests,
        bundle.decision_tables,
        load_fact_dictionary(),
        None,
    )
    assert "missing_principle_ledger" in {
        issue.code for issue in missing_report.issues
    }
    with pytest.raises(ValueError, match="missing_principle_ledger"):
        load_feature_bundle(
            sorted(MANIFEST_DIR.glob("*.yaml")),
            sorted(TABLE_DIR.glob("*.yaml")),
            fact_dictionary=load_fact_dictionary(),
            principle_ledger_path=tmp_path / "missing-ledger.yaml",
        )

    manifests = {manifest.feature_id: manifest for manifest in bundle.manifests}
    honesty = manifests["ATOM-HONESTY"].model_copy(
        update={"principle_coverage_refs": ["PC-ATOM-HARM-OCCURRED-V1"]}
    )
    harm = manifests["ATOM-HARM-OCCURRED"].model_copy(
        update={"principle_coverage_refs": ["PC-ATOM-HONESTY-V1"]}
    )
    replacements = {
        "ATOM-HONESTY": honesty,
        "ATOM-HARM-OCCURRED": harm,
    }
    crossed = [
        replacements.get(manifest.feature_id, manifest)
        for manifest in bundle.manifests
    ]
    crossed_report = validate_feature_bundle(
        crossed,
        bundle.decision_tables,
        load_fact_dictionary(),
        bundle.principles,
    )
    codes = {issue.code for issue in crossed_report.issues}
    assert "principle_feature_backref_mismatch" in codes
    assert "principle_table_backref_mismatch" in codes
    assert "principle_row_backref_mismatch" in codes
    assert "principle_rule_group_backref_mismatch" in codes
    assert "principle_theory_anchor_backref_mismatch" in codes


def test_dangling_contract_theory_and_principle_refs_are_rejected() -> None:
    bundle = _bundle()
    manifest = bundle.manifests[0]
    table = next(
        table
        for table in bundle.decision_tables
        if table.feature_id == manifest.feature_id
    )
    bad_row = table.rows[0].model_copy(
        update={"required_fact_set_refs": ["RF-MISSING"]}
    )
    bad_table = table.model_copy(
        update={"rows": [bad_row, *table.rows[1:]]}
    )
    report = validate_feature_bundle(
        [manifest, *[m for m in bundle.manifests if m.feature_id != manifest.feature_id]],
        [bad_table, *[t for t in bundle.decision_tables if t.feature_id != manifest.feature_id]],
        load_fact_dictionary(),
        bundle.principles,
    )
    assert "dangling_required_fact_set_ref" in {
        issue.code for issue in report.issues
    }

    bad_theory_row = table.rows[0].model_copy(
        update={"theory_refs": ["TH-MISSING"]}
    )
    bad_theory_table = table.model_copy(
        update={"rows": [bad_theory_row, *table.rows[1:]]}
    )
    theory_report = validate_feature_bundle(
        [manifest, *[m for m in bundle.manifests if m.feature_id != manifest.feature_id]],
        [bad_theory_table, *[t for t in bundle.decision_tables if t.feature_id != manifest.feature_id]],
        load_fact_dictionary(),
        bundle.principles,
    )
    assert "dangling_theory_ref" in {
        issue.code for issue in theory_report.issues
    }

    bad_manifest = manifest.model_copy(
        update={"principle_coverage_refs": ["PC-MISSING"]}
    )
    principle_report = validate_feature_bundle(
        [bad_manifest, *[m for m in bundle.manifests if m.feature_id != manifest.feature_id]],
        bundle.decision_tables,
        load_fact_dictionary(),
        bundle.principles,
    )
    assert "dangling_principle_ref" in {
        issue.code for issue in principle_report.issues
    }


def test_schema_required_fields_and_draft_expression_guards() -> None:
    bundle = _bundle()
    manifest = bundle.manifests[0]
    payload = manifest.model_dump(mode="json")
    payload.pop("definition")
    schema = json.loads(
        (SCHEMA_DIR / "feature_manifest.schema.json").read_text(encoding="utf-8")
    )
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(payload, schema)

    table = bundle.decision_tables[0]
    table_payload = table.model_dump(mode="json")
    table_payload["table_coverage_status"] = "draft"
    for row in table_payload["rows"]:
        row["when"] = None
        row["row_binding_status"] = "draft"
    table_payload["rows"][0]["when"] = {
        "op": "exists",
        "args": [],
        "fact": "shared.claim.claim_id",
        "value": None,
        "threshold": None,
    }
    with pytest.raises(ValidationError, match="draft tables require null when"):
        DecisionTable.model_validate(table_payload)

    conflict_row = next(row for row in table.rows if row.row_type == "C")
    non_conflict_group_row = conflict_row.model_copy(
        update={"rule_group_ids": ["RULEGROUP-UNKNOWN-001"]}
    )
    with pytest.raises(ValidationError, match="conflict rows must belong"):
        conflict_row.__class__.model_validate(
            non_conflict_group_row.model_dump(mode="json")
        )
    normal_row = next(row for row in table.rows if row.row_type != "C")
    with pytest.raises(ValidationError, match="non-conflict rows cannot"):
        normal_row.__class__.model_validate(
            normal_row.model_copy(
                update={"rule_group_ids": ["RULEGROUP-CONFLICT-001"]}
            ).model_dump(mode="json")
        )


def test_integer_count_contract_and_table_thresholds_must_match() -> None:
    bundle = _bundle()
    manifest = next(
        item for item in bundle.manifests if item.feature_id == "ATOM-COERCIVE-CONTROL"
    )
    table = next(
        item
        for item in bundle.decision_tables
        if item.feature_id == "ATOM-COERCIVE-CONTROL"
    )

    def change_threshold(expression):
        args = [change_threshold(item) for item in expression.args]
        value = expression.threshold
        if expression.op == "count_ge":
            value = 3
        return expression.model_copy(update={"args": args, "threshold": value})

    changed_rows = [
        row.model_copy(
            update={"when": change_threshold(row.when) if row.when else None}
        )
        for row in table.rows
    ]
    changed_table = table.model_copy(update={"rows": changed_rows})
    issues = validate_manifest_table_equivalence(manifest, changed_table)
    assert "contract_table_count_threshold_mismatch" in {
        issue.code for issue in issues
    }
