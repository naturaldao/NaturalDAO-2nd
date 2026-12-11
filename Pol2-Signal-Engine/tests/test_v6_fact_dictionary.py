from __future__ import annotations

import json
import hashlib
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import jsonschema
import pytest
import yaml
from pydantic import ValidationError

from pol2_ir.v6.contracts import (
    FactNamespace,
    FeatureInputFact,
    FeatureInputSourceLayer,
)
from pol2_ir.v6.contracts import load_contract_bundle
from pol2_ir.v6.fact_dictionary import (
    FactDictionary,
    FactDictionaryEntry,
    FactSchemaBundle,
    fact_dictionary_digest,
    get_fact,
    infer_fact_namespace,
    load_fact_dictionary,
    load_fact_schema_bundle,
    map_source_layer,
    parse_selector,
    selector_exists_in_schema,
    selector_subject_type,
    validate_fact_visibility,
    validate_fact_dictionary,
)
from pol2_ir.v6.projection_registry import (
    load_projection_registry,
    projection_registry_digest,
)


ROOT = Path(__file__).resolve().parents[1]
DICTIONARY_SCHEMA = ROOT / "rules/schemas/v6/fact_dictionary.schema.json"
EXPECTED_ENTRY_COUNT = 1209
EXPECTED_DIGEST = "fba16c3a4bd46d5c34f23a34bcf1ec14988a3b5a4a2c43220157887854c87c04"
PROJECTION_REGISTRY_BASELINE_DIGEST = (
    "f57fd6a4c672477c5eecfe10d568c3e203091b67d174cb52f19fd4c75f96fa94"
)


def _schemas() -> list[dict]:
    return list(load_fact_schema_bundle().schemas)


def test_fact_dictionary_loads_and_digest_is_deterministic() -> None:
    dictionary = load_fact_dictionary()
    assert len(dictionary.entries) == EXPECTED_ENTRY_COUNT
    assert len({entry.fact_id for entry in dictionary.entries}) == len(dictionary.entries)
    assert get_fact(dictionary, "segmentation.segment.id").type == "object_ref"
    first_digest = fact_dictionary_digest(dictionary)
    second_digest = fact_dictionary_digest(
        dictionary.model_copy(update={"entries": list(reversed(dictionary.entries))})
    )
    assert first_digest == second_digest
    assert first_digest == EXPECTED_DIGEST
    report = validate_fact_dictionary(dictionary, _schemas())
    assert report.ok, report.issues
    assert report.fact_dictionary_digest == first_digest
    schema = json.loads(DICTIONARY_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.validate(dictionary.canonical_payload(), schema)
    jsonschema.validate(dictionary.model_dump(mode="json"), schema)


def test_duplicate_fact_ids_are_rejected() -> None:
    dictionary = load_fact_dictionary()
    payload = dictionary.canonical_payload()
    payload["entries"].append(payload["entries"][0])
    with pytest.raises(ValidationError, match="fact_id values must be unique"):
        FactDictionary.model_validate(payload)


def test_invalid_and_unknown_selectors_fail() -> None:
    dictionary = load_fact_dictionary()
    base = dictionary.entries[0].model_dump(mode="json", exclude_none=True)
    invalid = FactDictionaryEntry.model_validate({**base, "selector": "random.text"})
    # Model construction permits selector syntax validation in the dictionary pass.
    dictionary_copy = dictionary.model_copy(
        update={"entries": [invalid, *dictionary.entries[1:]]}
    )
    report = validate_fact_dictionary(dictionary_copy, _schemas())
    assert not report.ok
    assert "invalid_selector" in {issue.code for issue in report.issues}

    unknown = FactDictionaryEntry.model_validate(
        {**base, "selector": "$.not_a_real_property"}
    )
    unknown_dictionary = dictionary.model_copy(
        update={"entries": [unknown, *dictionary.entries[1:]]}
    )
    unknown_report = validate_fact_dictionary(unknown_dictionary, _schemas())
    assert not unknown_report.ok
    assert "unknown_selector_path" in {issue.code for issue in unknown_report.issues}


def test_fact_namespace_field_and_source_layer_remain_independent() -> None:
    dictionary = load_fact_dictionary()
    base = dictionary.entries[0].model_dump(mode="json", exclude_none=True)
    with pytest.raises(ValidationError):
        FactDictionaryEntry.model_validate(
            {**base, "fact_namespace": FactNamespace.SEGMENTATION.value}
        )
    assert map_source_layer(FeatureInputSourceLayer.AUXILIARY_DERIVATION) == FactNamespace.DERIVED
    assert infer_fact_namespace(get_fact(dictionary, "shared.case.id")) == FactNamespace.SHARED
    assert infer_fact_namespace(
        get_fact(dictionary, "segmentation.segment.id")
    ) == FactNamespace.SEGMENTATION
    mismatched = FactDictionaryEntry.model_validate(
        {
            **get_fact(dictionary, "shared.case.id").model_dump(
                mode="json", exclude_none=True
            ),
            "fact_id": "segmentation.fake_shared_fact",
        }
    )
    mismatch_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [mismatched]}),
        _schemas(),
    )
    assert "fact_namespace_mismatch" in {
        issue.code for issue in mismatch_report.issues
    }


def test_known_at_and_effective_at_selectors_and_visibility_gate() -> None:
    dictionary = load_fact_dictionary()
    mention_fact = get_fact(dictionary, "segmentation.mention.id")
    assert mention_fact.known_at_selector.startswith("ref(semantic_segment,")
    assert mention_fact.effective_at_selector.startswith("ref(semantic_segment,")
    cutoff = datetime(2026, 12, 3, 9, 1, tzinfo=timezone.utc)
    validate_fact_visibility(
        mention_fact,
        known_at=datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc),
        evidence_cutoff=cutoff,
    )
    with pytest.raises(ValueError, match="later than evidence_cutoff"):
        validate_fact_visibility(
            mention_fact,
            known_at=datetime(2026, 12, 3, 9, 2, tzinfo=timezone.utc),
            evidence_cutoff=cutoff,
        )
    invalid_mention_timestamp = FactDictionaryEntry.model_validate(
        {
            **mention_fact.model_dump(mode="json", exclude_none=True),
            "known_at_selector": "ref(semantic_segmentation_snapshot, field=$.known_at)",
            "effective_at_selector": "ref(semantic_segmentation_snapshot, field=$.first_visible_at)",
        }
    )
    invalid_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [invalid_mention_timestamp]}),
        _schemas(),
    )
    assert "invalid_timestamp_selector" in {
        issue.code for issue in invalid_report.issues
    }

    non_datetime = FactDictionaryEntry.model_validate(
        {
            **get_fact(dictionary, "segmentation.segment.id").model_dump(
                mode="json", exclude_none=True
            ),
            "known_at_selector": "ref(semantic_segment, field=$.segment_id)",
            "effective_at_selector": "ref(semantic_segment, field=$.block_kind)",
        }
    )
    non_datetime_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [non_datetime]}),
        _schemas(),
    )
    assert "invalid_timestamp_selector" in {
        issue.code for issue in non_datetime_report.issues
    }

    path_mention = FactDictionaryEntry.model_validate(
        {
            **mention_fact.model_dump(mode="json", exclude_none=True),
            "fact_id": "segmentation.mention.path_segment_id",
            "selector": "$.mentions[*].segment_id",
            "type": "object_ref",
            "cardinality": "one_or_more",
            "known_at_selector": "ref(semantic_segmentation_snapshot, field=$.known_at)",
            "effective_at_selector": "ref(semantic_segmentation_snapshot, field=$.first_visible_at)",
        }
    )
    path_mention_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [path_mention]}),
        _schemas(),
    )
    assert "invalid_timestamp_selector" in {
        issue.code for issue in path_mention_report.issues
    }
    assert infer_fact_namespace(path_mention) == FactNamespace.SEGMENTATION

    parent_timestamp = FactDictionaryEntry.model_validate(
        {
            **path_mention.model_dump(mode="json", exclude_none=True),
            "known_at_selector": "ref(semantic_segmentation_snapshot, field=$.segments[*].known_at)",
            "effective_at_selector": "ref(semantic_segmentation_snapshot, field=$.segments[*].first_visible_at)",
        }
    )
    parent_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [parent_timestamp]}),
        _schemas(),
    )
    assert parent_report.ok, parent_report.issues


def test_effective_at_business_mappings_and_null_fallbacks() -> None:
    dictionary = load_fact_dictionary()
    for entry in dictionary.entries:
        assert entry.effective_at_null_fallback == "unknown"
    proposition = get_fact(dictionary, "shared.proposition.proposition_id")
    assert proposition.effective_at_selector == (
        "ref(semantic_segment, field=$.first_visible_at)"
    )
    assert proposition.effective_at_binding_selector == (
        "ref(proposition, field=$.primary_segment_refs[*])"
    )
    assert proposition.effective_at_null_fallback == "unknown"

    permission_scope = get_fact(
        dictionary, "shared.permission_scope.permission_scope_id"
    )
    assert permission_scope.effective_at_selector == (
        "ref(permission_scope, field=$.effective_at)"
    )
    assert permission_scope.effective_at_null_fallback == "unknown"
    assert "decision_time" not in permission_scope.effective_at_selector

    edge = get_fact(dictionary, "shared.edge.edge_id")
    assert edge.effective_at_selector == "ref(edge, field=$.valid_from)"
    assert edge.effective_at_fallback_selector == "ref(edge, field=$.asserted_at)"
    assert edge.effective_at_null_fallback == "unknown"


def test_count_threshold_and_stage_constraints() -> None:
    dictionary = load_fact_dictionary()
    base = dictionary.entries[0].model_dump(mode="json", exclude_none=True)
    with pytest.raises(ValidationError, match="count_threshold"):
        FactDictionaryEntry.model_validate({**base, "quantifier": "count_ge"})
    with pytest.raises(ValidationError, match="count_threshold"):
        FactDictionaryEntry.model_validate({**base, "count_threshold": 2})
    with pytest.raises(ValidationError, match="one_or_more"):
        FactDictionaryEntry.model_validate(
            {
                **base,
                "quantifier": "count_ge",
                "count_threshold": 2,
                "cardinality": "one",
                "selector": "ref(semantic_segmentation_snapshot, field=$.segments[*].segment_id)",
            }
        )
    with pytest.raises(ValidationError, match="supported_stages"):
        FactDictionaryEntry.model_validate(
            {**base, "supported_stages": ["pass2"], "legal_stages": ["segmentation"]}
        )
    valid = FactDictionaryEntry.model_validate(
        {
            **base,
            "quantifier": "count_ge",
            "count_threshold": 2,
            "cardinality": "one_or_more",
            "selector": "ref(semantic_segmentation_snapshot, field=$.segments[*].segment_id)",
        }
    )
    assert valid.count_threshold == 2

    feature_base = {
        "fact_id": "event_count",
        "selector": "$.events[*].event_id",
        "source_layer": "shared",
        "type": "integer",
        "cardinality": "one_or_more",
        "quantifier": "count_ge",
        "required": True,
        "missing_policy": "unknown",
        "conflict_policy": "to_unknown",
        "evidence_threshold": "present",
        "known_at_gate": "evidence_cutoff",
        "source_object_refs": [],
        "allowed_values": None,
        "selection_predicate": None,
        "count_threshold": 1,
    }
    assert FeatureInputFact.model_validate(feature_base).type == "integer"
    with pytest.raises(ValidationError):
        FeatureInputFact.model_validate({**feature_base, "count_threshold": 0})
    with pytest.raises(ValidationError):
        FeatureInputFact.model_validate(
            {
                **feature_base,
                "quantifier": "explicit_custom",
                "count_threshold": 2,
            }
        )
    assert FeatureInputFact.model_validate(
        {**feature_base, "cardinality": "one"}
    ).cardinality == "one"

def test_empty_duplicate_enum_and_allowed_value_policy_are_rejected() -> None:
    dictionary = load_fact_dictionary()
    base = dictionary.entries[0].model_dump(mode="json", exclude_none=True)
    with pytest.raises(ValidationError, match="non-empty allowed_values"):
        FactDictionaryEntry.model_validate(
            {**base, "type": "enum", "allowed_values": []}
        )
    with pytest.raises(ValidationError, match="allowed_values must be unique"):
        FactDictionaryEntry.model_validate(
            {**base, "type": "enum", "allowed_values": ["a", "a"]}
        )
    with pytest.raises(ValidationError, match="allowed_values"):
        FactDictionaryEntry.model_validate(
            {**base, "type": "integer", "allowed_values": ["1"]}
        )


def test_type_cardinality_and_enum_mismatches_are_reported() -> None:
    dictionary = load_fact_dictionary()
    base = dictionary.entries[0].model_dump(mode="json", exclude_none=True)
    wrong_type = FactDictionaryEntry.model_validate({**base, "type": "boolean"})
    wrong_cardinality = FactDictionaryEntry.model_validate(
        {
            **base,
            "selector": "ref(semantic_segmentation_snapshot, field=$.segments[*].segment_id)",
            "cardinality": "one",
        }
    )
    wrong_enum = FactDictionaryEntry.model_validate(
        {
            **base,
            "selector": "ref(semantic_segment, field=$.block_kind)",
            "type": "enum",
            "allowed_values": ["not_a_block"],
        }
    )
    for entry in (wrong_type, wrong_cardinality, wrong_enum):
        report = validate_fact_dictionary(
            dictionary.model_copy(update={"entries": [entry]}),
            _schemas(),
        )
        assert not report.ok
        assert {issue.code for issue in report.issues}.intersection(
            {"type_mismatch", "cardinality_mismatch", "enum_mismatch"}
        )


def test_selector_parser_and_schema_wildcard() -> None:
    assert parse_selector("$").tokens == []
    assert parse_selector("$.field").tokens == ["field"]
    assert parse_selector("$.items[*].field").tokens == ["items", "*", "field"]
    parsed = parse_selector(
        "ref(semantic_segmentation_snapshot, field=$.segments[*].segment_id)"
    )
    assert parsed.type_name == "semantic_segmentation_snapshot"
    assert parsed.tokens == ["segments", "*", "segment_id"]
    shorthand = parse_selector("ref(semantic_segment, source_span.start)")
    assert shorthand.kind == "ref"
    assert shorthand.binding_field is None
    assert shorthand.tokens == ["source_span", "start"]
    schema = _schemas()[0]
    assert selector_exists_in_schema("$.decision_time", schema)
    assert selector_exists_in_schema("$", {"type": "string"})
    assert selector_exists_in_schema(
        "ref(semantic_segmentation_snapshot, field=$.segments[*].segment_id)",
        schema,
    )
    assert selector_exists_in_schema("ref(semantic_segment, source_span.start)", schema)
    assert not selector_exists_in_schema(
        "ref(semantic_segmentation_snapshot, field=$.segments[*].missing)",
        schema,
    )


def test_root_selector_still_checks_type_and_cardinality() -> None:
    dictionary = load_fact_dictionary()
    base = dictionary.entries[0].model_dump(mode="json", exclude_none=True)
    synthetic_schema = {
        "$id": "synthetic-root",
        "type": "string",
        "format": "date-time",
    }
    valid = FactDictionaryEntry.model_validate(
        {
            **base,
            "fact_id": "shared.root",
            "selector": "$",
            "known_at_selector": "$",
            "effective_at_selector": "$",
            "type": "string",
            "cardinality": "one",
        }
    )
    valid_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [valid]}),
        [synthetic_schema],
    )
    assert valid_report.ok, valid_report.issues
    wrong_type = FactDictionaryEntry.model_validate(
        {
            **valid.model_dump(mode="json", exclude_none=True),
            "type": "boolean",
        }
    )
    wrong_type_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [wrong_type]}),
        [synthetic_schema],
    )
    assert "type_mismatch" in {issue.code for issue in wrong_type_report.issues}


def test_enum_as_string_requires_allowed_values() -> None:
    dictionary = load_fact_dictionary()
    base = dictionary.entries[0].model_dump(mode="json", exclude_none=True)
    enum_as_string = FactDictionaryEntry.model_validate(
        {
            **base,
            "selector": "ref(semantic_segment, field=$.block_kind)",
            "known_at_selector": "ref(semantic_segment, field=$.known_at)",
            "effective_at_selector": "ref(semantic_segment, field=$.first_visible_at)",
            "type": "string",
            "allowed_values": None,
        }
    )
    report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [enum_as_string]}),
        _schemas(),
    )
    assert "enum_values_required" in {issue.code for issue in report.issues}


def test_all_entries_use_allowed_source_layers_and_no_g3_ids() -> None:
    dictionary = load_fact_dictionary()
    allowed = {layer.value for layer in FeatureInputSourceLayer}
    assert all(entry.source_layer in allowed for entry in dictionary.entries)
    assert not any("feature_support" in entry.fact_id for entry in dictionary.entries)
    assert not any("decision_table" in entry.fact_id for entry in dictionary.entries)
    assert all(
        entry.fact_id.startswith(("shared.", "segmentation.", "domain_view."))
            or entry.fact_id.startswith("derived.")
        for entry in dictionary.entries
    )


def test_observation_shared_objects_have_required_facts_and_timestamps() -> None:
    dictionary = load_fact_dictionary()
    bundle = load_fact_schema_bundle()
    assert len(bundle.sources) == 7
    assert {Path(source).name for source in bundle.sources} == {
        "semantic_segmentation.schema.json",
        "observation_pass1.schema.json",
        "observation_pass2.schema.json",
        "observation_snapshot.schema.json",
        "domain_view_payloads.schema.json",
        "derived_facts.schema.json",
        "feature_helper_facts.schema.json",
    }
    for entry in dictionary.entries:
        assert bundle.contains(entry.selector)
        assert bundle.contains(entry.known_at_selector)
        assert bundle.contains(entry.effective_at_selector)
    required_fact_ids = [
        "shared.entity.entity_id",
        "shared.resource.resource_id",
        "shared.proposition.proposition_id",
        "shared.event.event_id",
        "shared.outcome.outcome_id",
        "shared.claim.claim_id",
        "shared.consent.consent_id",
        "shared.authorization.grant_id",
        "shared.condition.condition_id",
        "shared.edge.edge_id",
        "shared.permission_scope.permission_scope_id",
        "shared.membership.membership_id",
        "shared.evidence_ref.evidence_id",
    ]
    optional_and_extended_fact_ids = [
        "shared.event.participants_role",
        "shared.event.occurrence_index",
        "shared.event.repetition_group_id",
        "shared.event.parent_event_id",
        "shared.event.dedup_status",
        "shared.claim.independence_group",
        "shared.consent.status",
        "shared.consent.status_history_status",
        "shared.authorization.status",
        "shared.authorization.status_history_status",
        "shared.authorization.permission_scope_evaluation_result",
        "shared.permission_scope.exclusions_object_ref",
        "shared.permission_scope.limits_kind",
        "shared.permission_scope.valid_from",
        "shared.permission_scope.effective_at",
        "shared.event.object_ref_object_refs_closure",
        "shared.event.object_ref_object_refs_quantifier",
        "shared.event.object_ref_object_refs_unknown_members_kind_hint",
        "shared.event.object_ref_object_refs_unknown_members_count_mode",
        "shared.document.document_id",
        "shared.document_set.document_set_id",
        "segmentation.discourse_relation.relation_id",
    ]
    for fact_id in required_fact_ids:
        entry = get_fact(dictionary, fact_id)
        assert entry.required is True
        assert bundle.contains(entry.selector)
        assert bundle.contains(entry.known_at_selector)
        assert bundle.contains(entry.effective_at_selector)
    for fact_id in optional_and_extended_fact_ids:
        entry = get_fact(dictionary, fact_id)
        assert bundle.contains(entry.selector)
        assert bundle.contains(entry.known_at_selector)
        assert bundle.contains(entry.effective_at_selector)
    assert get_fact(
        dictionary, "shared.permission_scope.exclusions_object_ref"
    ).required is True

    id_suffixes = {"authorization": "grant", "evidence_ref": "evidence"}
    for object_type in (
        "entity",
        "resource",
        "proposition",
        "event",
        "outcome",
        "claim",
        "consent",
        "authorization",
        "condition",
        "edge",
        "permission_scope",
        "membership",
        "evidence_ref",
    ):
        suffix = id_suffixes.get(object_type, object_type)
        assert infer_fact_namespace(
            get_fact(dictionary, f"shared.{object_type}.{suffix}_id")
        ) == FactNamespace.SHARED
    assert infer_fact_namespace(
        get_fact(dictionary, "segmentation.segment.id")
    ) == FactNamespace.SEGMENTATION
    assert infer_fact_namespace(
        get_fact(dictionary, "segmentation.discourse_relation.relation_id")
    ) == FactNamespace.SEGMENTATION
    assert infer_fact_namespace(
        get_fact(dictionary, "domain_view.influences.information_withheld_links")
    ) == FactNamespace.DOMAIN_VIEW


def test_invented_shared_field_duplicate_alias_and_bad_dependency_fail() -> None:
    dictionary = load_fact_dictionary()
    base = get_fact(dictionary, "shared.entity.entity_id").model_dump(
        mode="json", exclude_none=True
    )
    invented = FactDictionaryEntry.model_validate(
        {
            **base,
            "fact_id": "shared.entity.invented_field",
            "selector": "ref(entity, field=$.invented_field)",
        }
    )
    invented_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [invented]}),
        _schemas(),
    )
    assert "unknown_selector_path" in {
        issue.code for issue in invented_report.issues
    }

    alias = FactDictionaryEntry.model_validate(
        {**base, "fact_id": "shared.entity.entity_id_alias"}
    )
    original = get_fact(dictionary, "shared.entity.entity_id")
    alias_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [original, alias]}),
        _schemas(),
    )
    assert "duplicate_selector_alias" in {
        issue.code for issue in alias_report.issues
    }

    wrong_dependency = FactDictionaryEntry.model_validate(
        {
            **base,
            "fact_id": "shared.entity.bad_timestamp_dependency",
            "known_at_selector": "ref(consent, field=$.known_at)",
            "effective_at_selector": "ref(consent, field=$.valid_from)",
        }
    )
    dependency_report = validate_fact_dictionary(
        dictionary.model_copy(update={"entries": [wrong_dependency]}),
        _schemas(),
    )
    assert "invalid_timestamp_selector" in {
        issue.code for issue in dependency_report.issues
    }


def test_fact_schema_bundle_resolves_each_observation_schema() -> None:
    bundle = FactSchemaBundle.from_paths(
        [
            ROOT / "rules/schemas/v6/semantic_segmentation.schema.json",
            ROOT / "rules/schemas/v6/observation_pass1.schema.json",
            ROOT / "rules/schemas/v6/observation_pass2.schema.json",
            ROOT / "rules/schemas/v6/observation_snapshot.schema.json",
        ]
    )
    assert bundle.contains("ref(semantic_segment, field=$.segment_id)")
    assert bundle.contains("ref(draft_entity, field=$.entity_slot)")
    assert bundle.contains("ref(draft_claim, field=$.claim_slot)")
    assert bundle.contains("ref(entity, field=$.entity_id)")
    assert not bundle.contains("ref(entity, field=$.invented_field)")


def test_builder_round_trip_is_idempotent_and_projection_baseline_stable() -> None:
    dictionary_path = ROOT / "rules/v6/registry/fact_dictionary.yaml"
    before = hashlib.sha256(dictionary_path.read_bytes()).hexdigest()
    subprocess.run(
        [sys.executable, "scripts/build_v6_fact_dictionary.py"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    after = hashlib.sha256(dictionary_path.read_bytes()).hexdigest()
    assert after == before
    assert projection_registry_digest(load_projection_registry()) == (
        PROJECTION_REGISTRY_BASELINE_DIGEST
    )


def test_fact_dictionary_schema_is_strict_and_count_conditional() -> None:
    schema = json.loads(DICTIONARY_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    assert schema["$ref"] == "#/$defs/fact_dictionary"
    assert schema["$id"] == "pol2-v6-fact-dictionary-v1"
    assert schema["$defs"]["fact_dictionary"]["additionalProperties"] is False
    assert schema["$defs"]["fact_dictionary_entry"]["additionalProperties"] is False
    assert "effective_at_null_fallback" in schema["$defs"][
        "fact_dictionary_entry"
    ]["required"]
    dictionary = load_fact_dictionary().model_dump(mode="json")
    valid_entry = dict(dictionary["entries"][0])
    invalid = {**dictionary, "entries": [{**valid_entry, "unexpected": True}]}
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(invalid, schema)
    missing_threshold = {
        **dictionary,
        "entries": [{**valid_entry, "quantifier": "count_ge"}],
    }
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(missing_threshold, schema)

    invalid_version = dictionary.copy()
    invalid_version["schema_version"] = "wrong-version"
    with pytest.raises(ValidationError):
        FactDictionary.model_validate(invalid_version)
    invalid_contract = dictionary.copy()
    invalid_contract["contract_version"] = "5.9.9"
    with pytest.raises(ValidationError):
        FactDictionary.model_validate(invalid_contract)
    empty_id = dict(dictionary["entries"][0])
    empty_id["fact_id"] = ""
    with pytest.raises(ValidationError):
        FactDictionaryEntry.model_validate(empty_id)


def test_loader_runs_json_schema_before_pydantic(tmp_path: Path) -> None:
    dictionary = load_fact_dictionary().canonical_payload()
    dictionary["entries"][0]["unexpected"] = True
    invalid_path = tmp_path / "invalid_fact_dictionary.yaml"
    invalid_path.write_text(
        yaml.safe_dump(dictionary, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="JSON Schema validation"):
        load_fact_dictionary(invalid_path)


def test_fact_dictionary_registry_and_artifacts_match_models() -> None:
    bundle = load_contract_bundle()
    registry = bundle.contract_registry
    assert set(registry.object_contracts["fact_dictionary_entry"].required_fields) == {
        name
        for name in FactDictionaryEntry.model_fields
        if name
        not in {
            "allowed_values",
            "count_threshold",
            "effective_at_fallback_selector",
            "effective_at_binding_selector",
        }
    }
    assert registry.object_contracts["fact_dictionary_entry"].optional_fields == [
        "allowed_values",
        "count_threshold",
        "effective_at_fallback_selector",
        "effective_at_binding_selector",
    ]
    assert set(registry.object_contracts["fact_dictionary"].required_fields) == set(
        FactDictionary.model_fields
    )
    artifacts = {item.artifact_id: item for item in bundle.artifacts.artifacts}
    assert artifacts["FACT-DICTIONARY"].status == "defined"
    assert artifacts["FACT-DICTIONARY-SCHEMA"].status == "defined"
    assert Path(artifacts["FACT-DICTIONARY"].artifact_path).exists()
    assert Path(artifacts["FACT-DICTIONARY-SCHEMA"].artifact_path).exists()
