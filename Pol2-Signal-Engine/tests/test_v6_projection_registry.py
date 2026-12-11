from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from pol2_ir.v6.contracts import DomainViewId, ViewStatus, load_contract_bundle
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.projection_registry import (
    ProjectionRegistry,
    ProjectionRegistryValidationReport,
    get_projection_field_rule,
    get_projection_view,
    load_projection_registry,
    projection_registry_digest,
    validate_projected_fields,
    validate_projection_registry,
)


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "rules/schemas/v6/projection_registry.schema.json"


def test_projection_registry_loads_exactly_nine_views() -> None:
    registry = load_projection_registry()
    assert {view.view_id for view in registry.views} == {
        view_id.value for view_id in DomainViewId
    }
    assert len(registry.views) == 9
    assert all(view.field_rules for view in registry.views)
    assert {policy.status for policy in registry.status_policies} == {
        status.value for status in ViewStatus
    }
    assert {view.empty_facts_policy.trigger for view in registry.views} == {False, True}
    report = validate_projection_registry(registry)
    assert report.ok, report.issues
    assert report.view_count == 9
    assert report.field_rule_count >= 9


def test_projection_registry_schema_is_strict_and_root_is_registry_only() -> None:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    assert schema["$ref"] == "#/$defs/projection_registry"
    assert schema["$defs"]["projection_registry"]["additionalProperties"] is False
    assert schema["$defs"]["projection_field_rule"]["additionalProperties"] is False
    registry = load_projection_registry().model_dump(mode="json")
    jsonschema.validate(registry, schema)
    invalid = {**registry, "extra": True}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid, schema)


def test_missing_and_duplicate_views_are_rejected() -> None:
    registry = load_projection_registry()
    duplicate_payload = registry.model_dump(mode="json")
    duplicate_payload["views"].append(duplicate_payload["views"][0])
    with pytest.raises(ValidationError, match="view ids must be unique"):
        ProjectionRegistry.model_validate(duplicate_payload)

    missing_payload = registry.model_dump(mode="json")
    missing_payload["views"].pop()
    with pytest.raises(ValidationError, match="exactly the nine domain views"):
        ProjectionRegistry.model_validate(missing_payload)


def test_unknown_field_path_and_unregistered_payload_field_are_rejected() -> None:
    registry = load_projection_registry()
    payload = registry.model_dump(mode="json")
    payload["views"][0]["field_rules"][0]["field_path"] = "wrong_view.participant_refs"
    with pytest.raises(ValidationError, match="field_path must be prefixed"):
        ProjectionRegistry.model_validate(payload)

    with pytest.raises(ValueError, match="unregistered projected fields"):
        validate_projected_fields(
            registry,
            DomainViewId.RELATIONSHIPS.value,
            ["participant_refs", "not_registered"],
        )

    for invalid_path in (
        "relationships..participant_refs",
        "relationships.",
        "relationships.participant_refs.more",
    ):
        invalid_payload = registry.model_dump(mode="json")
        invalid_payload["views"][0]["field_rules"][0]["field_path"] = invalid_path
        with pytest.raises(ValidationError):
            ProjectionRegistry.model_validate(invalid_payload)

    unresolved_payload = registry.model_dump(mode="json")
    unresolved_payload["views"][0]["field_rules"][0]["field_path"] = (
        "relationships.not_in_payload_schema"
    )
    unresolved_registry = ProjectionRegistry.model_validate(unresolved_payload)
    unresolved_report = validate_projection_registry(unresolved_registry)
    assert "field_path_unresolved" in {
        issue.code for issue in unresolved_report.issues
    }


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("aggregation_rule", "sum_by_magic"),
        ("missing_policy", "guess"),
        ("conflict_policy", "pick_first"),
        ("known_at_rule", "future_time"),
        ("effective_at_rule", "random"),
        ("review_trigger", "always_ok"),
    ],
)
def test_invalid_projection_policy_enums_are_rejected(field: str, value: str) -> None:
    registry = load_projection_registry()
    payload = registry.model_dump(mode="json")
    payload["views"][0]["field_rules"][0][field] = value
    with pytest.raises(ValidationError):
        ProjectionRegistry.model_validate(payload)


def test_all_nine_view_ids_resolve() -> None:
    registry = load_projection_registry()
    for view_id in DomainViewId:
        view = get_projection_view(registry, view_id)
        assert view.view_id == view_id
        assert view.field_rules
        for rule in view.field_rules:
            assert get_projection_field_rule(registry, rule.field_path) == rule


def test_unknown_source_selector_and_g3_selector_are_reported() -> None:
    registry = load_projection_registry()
    payload = registry.model_dump(mode="json")
    rule = payload["views"][0]["field_rules"][0]
    unknown = "ref(semantic_segment, field=$.not_registered_selector)"
    rule["source_selectors"] = [unknown]
    rule["required_source_selectors"] = [unknown]
    rule["optional_source_selectors"] = []
    mutated = ProjectionRegistry.model_validate(payload)
    report = validate_projection_registry(mutated)
    assert not report.ok
    assert {
        "unregistered_source_selector",
        "unknown_source_selector",
    }.issubset({issue.code for issue in report.issues})

    g3_rule = payload["views"][0]["field_rules"][0]
    g3_selector = "ref(semantic_segment, field=$.feature_state)"
    g3_rule["source_selectors"] = [g3_selector]
    g3_rule["required_source_selectors"] = [g3_selector]
    g3_rule["optional_source_selectors"] = []
    g3_registry = ProjectionRegistry.model_validate(payload)
    g3_report = validate_projection_registry(g3_registry)
    assert "unregistered_source_selector" in {
        issue.code for issue in g3_report.issues
    }


def test_mention_evidence_must_use_parent_segment_or_document() -> None:
    registry = load_projection_registry()
    payload = registry.model_dump(mode="json")
    ai_roles = next(view for view in payload["views"] if view["view_id"] == "ai_roles")
    rule = ai_roles["field_rules"][0]
    for evidence_selector in (
        "ref(mention, field=$.field_evidence)",
        "ref(semantic_segmentation_snapshot, field=$.source_sha256)",
        "$.mentions[*].field_evidence",
    ):
        rule["source_selectors"] = ["ref(mention, field=$.mention_id)"]
        rule["required_source_selectors"] = ["ref(mention, field=$.mention_id)"]
        rule["optional_source_selectors"] = []
        rule["evidence_selector"] = evidence_selector
        mutated = ProjectionRegistry.model_validate(payload)
        report = validate_projection_registry(mutated)
        assert "mention_evidence_requires_parent" in {
            issue.code for issue in report.issues
        }


def test_feature_outcome_and_downstream_stage_bypass_are_rejected() -> None:
    registry = load_projection_registry()
    dictionary = load_fact_dictionary()
    source_selector = registry.views[0].field_rules[0].source_selectors[0]
    entry = next(item for item in dictionary.entries if item.selector == source_selector)
    feature_entry = entry.model_copy(
        update={
            "fact_id": "shared.feature_outcome_bypass",
            "source_layer": "feature_outcome",
        }
    )
    feature_dictionary = dictionary.model_copy(
        update={
            "entries": [
                feature_entry if item.selector == source_selector else item
                for item in dictionary.entries
            ]
        }
    )
    feature_report = validate_projection_registry(
        registry,
        fact_dictionary=feature_dictionary,
    )
    assert "feature_layer_source_forbidden" in {
        issue.code for issue in feature_report.issues
    }

    downstream_entry = entry.model_copy(
        update={
            "fact_id": "shared.feature_evaluation_only",
            "legal_stages": ["feature_evaluation"],
            "supported_stages": ["feature_evaluation"],
        }
    )
    downstream_dictionary = dictionary.model_copy(
        update={
            "entries": [
                downstream_entry if item.selector == source_selector else item
                for item in dictionary.entries
            ]
        }
    )
    downstream_report = validate_projection_registry(
        registry,
        fact_dictionary=downstream_dictionary,
    )
    assert "downstream_only_source_forbidden" in {
        issue.code for issue in downstream_report.issues
    }

    feature_and_proof_entry = entry.model_copy(
        update={
            "fact_id": "shared.feature_and_proof_only",
            "legal_stages": ["feature_evaluation", "proof"],
            "supported_stages": ["feature_evaluation", "proof"],
        }
    )
    feature_and_proof_dictionary = dictionary.model_copy(
        update={
            "entries": [
                feature_and_proof_entry if item.selector == source_selector else item
                for item in dictionary.entries
            ]
        }
    )
    feature_and_proof_report = validate_projection_registry(
        registry,
        fact_dictionary=feature_and_proof_dictionary,
    )
    assert "downstream_only_source_forbidden" in {
        issue.code for issue in feature_and_proof_report.issues
    }

    alias_feature_entry = entry.model_copy(
        update={
            "fact_id": "shared.alias_feature_outcome",
            "source_layer": "feature_outcome",
        }
    )
    alias_dictionary = dictionary.model_copy(
        update={"entries": [*dictionary.entries, alias_feature_entry]}
    )
    alias_report = validate_projection_registry(
        registry,
        fact_dictionary=alias_dictionary,
    )
    assert "feature_layer_source_forbidden" in {
        issue.code for issue in alias_report.issues
    }


def test_aggregation_and_output_type_compatibility_are_enforced() -> None:
    registry = load_projection_registry()
    payload = registry.model_dump(mode="json")
    rule = next(
        rule
        for rule in payload["views"][0]["field_rules"]
        if rule["field_path"] == "relationships.participant_refs"
    )
    rule["aggregation_rule"] = "first_non_null"
    mutated = ProjectionRegistry.model_validate(payload)
    report = validate_projection_registry(mutated)
    assert "aggregation_type_mismatch" in {issue.code for issue in report.issues}

    output_payload = registry.model_dump(mode="json")
    output_rule = next(
        rule
        for rule in output_payload["views"][0]["field_rules"]
        if rule["field_path"] == "relationships.participant_refs"
    )
    output_rule["output_type"] = "string"
    output_registry = ProjectionRegistry.model_validate(output_payload)
    output_report = validate_projection_registry(output_registry)
    assert "output_type_mismatch" in {issue.code for issue in output_report.issues}

    count_payload = registry.model_dump(mode="json")
    positive = next(
        view for view in count_payload["views"] if view["view_id"] == "positive_connections"
    )
    positive["field_rules"][0]["output_type"] = "integer_set"
    count_registry = ProjectionRegistry.model_validate(count_payload)
    count_report = validate_projection_registry(count_registry)
    assert "aggregation_type_mismatch" in {issue.code for issue in count_report.issues}


def test_required_optional_source_partition_and_view_dependency_cycle() -> None:
    registry = load_projection_registry()
    payload = registry.model_dump(mode="json")
    payload["views"][0]["field_rules"][0]["source_selectors"].append(
        "ref(entity, field=$.canonical_label)"
    )
    with pytest.raises(ValidationError, match="must partition"):
        ProjectionRegistry.model_validate(payload)

    duplicate_required_payload = registry.model_dump(mode="json")
    duplicate_required_payload["views"][0]["field_rules"][0][
        "required_source_selectors"
    ].append(
        duplicate_required_payload["views"][0]["field_rules"][0][
            "required_source_selectors"
        ][0]
    )
    with pytest.raises(ValidationError, match="required_source_selectors must be unique"):
        ProjectionRegistry.model_validate(duplicate_required_payload)

    duplicate_field_payload = registry.model_dump(mode="json")
    duplicate_rule = json.loads(
        json.dumps(duplicate_field_payload["views"][0]["field_rules"][0])
    )
    duplicate_rule["rule_id"] = "relationships-duplicate-field-path"
    duplicate_field_payload["views"][0]["field_rules"].append(duplicate_rule)
    with pytest.raises(ValidationError, match="duplicate field paths"):
        ProjectionRegistry.model_validate(duplicate_field_payload)

    cycle_payload = registry.model_dump(mode="json")
    relationships = next(view for view in cycle_payload["views"] if view["view_id"] == "relationships")
    positive = next(view for view in cycle_payload["views"] if view["view_id"] == "positive_connections")
    relationships["depends_on_view_ids"] = ["positive_connections"]
    positive["depends_on_view_ids"] = ["relationships"]
    cycle_registry = ProjectionRegistry.model_validate(cycle_payload)
    cycle_report = validate_projection_registry(cycle_registry)
    assert "view_dependency_cycle" in {issue.code for issue in cycle_report.issues}


def test_digest_is_deterministic_across_order_changes() -> None:
    registry = load_projection_registry()
    reversed_registry = registry.model_copy(
        update={
            "views": list(reversed(registry.views)),
            "status_policies": list(reversed(registry.status_policies)),
        }
    )
    assert projection_registry_digest(registry) == projection_registry_digest(
        reversed_registry
    )


def test_empty_facts_policy_and_status_policies_are_machine_valid() -> None:
    registry = load_projection_registry()
    for view in registry.views:
        if view.empty_facts_policy.trigger:
            assert view.empty_facts_policy.view_status == "unknown"
            assert view.empty_facts_policy.review_required is True
        else:
            assert view.empty_facts_policy.view_status == "not_applicable"
            assert view.empty_facts_policy.review_required is False
    payload = registry.model_dump(mode="json")
    payload["views"][0]["empty_facts_policy"] = {
        "trigger": True,
        "view_status": "not_applicable",
        "review_required": False,
    }
    with pytest.raises(ValidationError, match="must map to not_applicable/unknown"):
        ProjectionRegistry.model_validate(payload)

    status_payload = registry.model_dump(mode="json")
    status_payload["status_policies"].pop()
    with pytest.raises(ValidationError, match="all view statuses"):
        ProjectionRegistry.model_validate(status_payload)

    contradictions = [
        ("complete", {"allows_facts": False, "review_required": False}),
        ("partial", {"allows_facts": False, "review_required": True}),
        ("unknown", {"allows_facts": True, "review_required": True}),
        ("not_applicable", {"allows_facts": False, "review_required": True}),
        ("failed", {"allows_facts": False, "review_required": False}),
    ]
    for status, update in contradictions:
        contradiction_payload = registry.model_dump(mode="json")
        policy = next(
            item for item in contradiction_payload["status_policies"] if item["status"] == status
        )
        policy.update(update)
        with pytest.raises(ValidationError):
            ProjectionRegistry.model_validate(contradiction_payload)


def test_proof_and_fingerprint_inclusion_modes_are_strict() -> None:
    registry = load_projection_registry()
    for field in ("proof_inclusion", "fingerprint_inclusion"):
        payload = registry.model_dump(mode="json")
        payload["views"][0]["field_rules"][0][field] = True
        with pytest.raises(ValidationError):
            ProjectionRegistry.model_validate(payload)
        payload["views"][0]["field_rules"][0][field] = "sometimes"
        with pytest.raises(ValidationError):
            ProjectionRegistry.model_validate(payload)


def test_registry_contract_and_artifacts_are_defined() -> None:
    bundle = load_contract_bundle()
    registry = bundle.contract_registry
    assert set(registry.object_contracts["projection_field_rule"].required_fields) == {
        "rule_id",
        "field_path",
        "view_id",
        "output_type",
        "source_selectors",
        "required_source_selectors",
        "optional_source_selectors",
        "aggregation_rule",
        "missing_policy",
        "conflict_policy",
        "known_at_rule",
        "effective_at_rule",
        "evidence_selector",
        "proof_inclusion",
        "fingerprint_inclusion",
        "review_trigger",
    }
    assert set(registry.object_contracts["projection_registry"].required_fields) == set(
        ProjectionRegistry.model_fields
    )
    artifacts = {item.artifact_id: item for item in bundle.artifacts.artifacts}
    assert artifacts["PROJECTION-REGISTRY"].status == "defined"
    assert artifacts["PROJECTION-REGISTRY-SCHEMA"].status == "defined"
    assert Path(artifacts["PROJECTION-REGISTRY"].artifact_path).exists()
    assert Path(artifacts["PROJECTION-REGISTRY-SCHEMA"].artifact_path).exists()


def test_registry_validation_report_digest_and_fact_dictionary_closure() -> None:
    registry = load_projection_registry()
    report = validate_projection_registry(
        registry,
        fact_dictionary=load_fact_dictionary(),
    )
    assert isinstance(report, ProjectionRegistryValidationReport)
    assert report.ok
    assert report.projection_registry_digest == projection_registry_digest(registry)


def test_registry_handlers_must_resolve_at_validation_and_load(tmp_path: Path) -> None:
    registry = load_projection_registry()
    payload = registry.model_dump(mode="json")
    relationship_view = next(
        view for view in payload["views"] if view["view_id"] == "relationships"
    )
    relationship_view["trigger"] = "missing_trigger"
    relationship_view["projector"] = "missing_projector"
    relationship_view["field_rules"][0]["custom_handler"] = "missing_handler"
    mutated = ProjectionRegistry.model_validate(payload)

    report = validate_projection_registry(mutated)
    assert {
        "unregistered_trigger_handler",
        "unregistered_projector_handler",
        "unregistered_custom_handler",
    } <= {issue.code for issue in report.issues}

    registry_path = tmp_path / "missing_handlers.yaml"
    registry_path.write_text(
        yaml.safe_dump(payload, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="unregistered_.*_handler"):
        load_projection_registry(registry_path)


def test_loader_rejects_audited_negative_cases(tmp_path: Path) -> None:
    raw = yaml.safe_load(
        (ROOT / "rules/v6/registry/projection_registry.yaml").read_text(encoding="utf-8")
    )

    def load_mutation(name: str, mutate) -> None:
        payload = json.loads(json.dumps(raw))
        mutate(payload)
        path = tmp_path / f"{name}.yaml"
        path.write_text(yaml.safe_dump(payload, allow_unicode=True, sort_keys=False), encoding="utf-8")
        with pytest.raises(ValueError):
            load_projection_registry(path)

    load_mutation(
        "bad_field_path",
        lambda payload: payload["views"][0]["field_rules"][0].update(
            {"field_path": "relationships..participant_refs"}
        ),
    )
    load_mutation(
        "trailing_dot_field_path",
        lambda payload: payload["views"][0]["field_rules"][0].update(
            {"field_path": "relationships."}
        ),
    )
    load_mutation(
        "duplicate_required",
        lambda payload: payload["views"][0]["field_rules"][0][
            "required_source_selectors"
        ].append(
            payload["views"][0]["field_rules"][0]["required_source_selectors"][0]
        ),
    )
    load_mutation(
        "mention_evidence_bypass",
        lambda payload: next(
            view for view in payload["views"] if view["view_id"] == "ai_roles"
        )["field_rules"][0].update(
            {
                "source_selectors": ["ref(mention, field=$.mention_id)"],
                "required_source_selectors": ["ref(mention, field=$.mention_id)"],
                "optional_source_selectors": [],
                "evidence_selector": "ref(mention, field=$.field_evidence)",
            }
        ),
    )
    load_mutation(
        "invalid_aggregation",
        lambda payload: next(
            rule
            for rule in payload["views"][0]["field_rules"]
            if rule["field_path"] == "relationships.participant_refs"
        ).update({"aggregation_rule": "first_non_null"}),
    )
    load_mutation(
        "status_contradiction",
        lambda payload: next(
            item
            for item in payload["status_policies"]
            if item["status"] == "complete"
        ).update({"allows_facts": False}),
    )
    load_mutation(
        "invalid_proof_mode",
        lambda payload: payload["views"][0]["field_rules"][0].update(
            {"proof_inclusion": "sometimes"}
        ),
    )

    dictionary = load_fact_dictionary()
    source_selector = raw["views"][0]["field_rules"][0]["source_selectors"][0]
    entry = next(item for item in dictionary.entries if item.selector == source_selector)
    downstream_entry = entry.model_copy(
        update={
            "fact_id": "shared.loader_stage_bypass",
            "legal_stages": ["feature_evaluation"],
            "supported_stages": ["feature_evaluation"],
        }
    )
    downstream_dictionary = dictionary.model_copy(
        update={
            "entries": [
                downstream_entry if item.selector == source_selector else item
                for item in dictionary.entries
            ]
        }
    )
    stable_path = tmp_path / "stable_registry.yaml"
    stable_path.write_text(yaml.safe_dump(raw, allow_unicode=True, sort_keys=False), encoding="utf-8")
    with pytest.raises(ValueError):
        load_projection_registry(stable_path, fact_dictionary=downstream_dictionary)

    feature_and_proof_entry = entry.model_copy(
        update={
            "fact_id": "shared.loader_feature_and_proof",
            "legal_stages": ["feature_evaluation", "proof"],
            "supported_stages": ["feature_evaluation", "proof"],
        }
    )
    feature_and_proof_dictionary = dictionary.model_copy(
        update={
            "entries": [
                feature_and_proof_entry if item.selector == source_selector else item
                for item in dictionary.entries
            ]
        }
    )
    with pytest.raises(ValueError):
        load_projection_registry(
            stable_path,
            fact_dictionary=feature_and_proof_dictionary,
        )

    alias_entry = entry.model_copy(
        update={
            "fact_id": "shared.loader_alias_feature_outcome",
            "source_layer": "feature_outcome",
        }
    )
    alias_dictionary = dictionary.model_copy(
        update={"entries": [*dictionary.entries, alias_entry]}
    )
    with pytest.raises(ValueError):
        load_projection_registry(stable_path, fact_dictionary=alias_dictionary)
