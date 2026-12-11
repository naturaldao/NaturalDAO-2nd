from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema
import yaml

from pol2_ir.v6.contracts import canonical_hash
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_manifest import load_feature_bundle
from pol2_ir.v6.observation_guide import (
    GUIDE_PATH,
    PROMPT_DIR,
    ExternalSlotKind,
    FieldOrigin,
    MissingBehavior,
    ReferenceScope,
    UnknownChannel,
    build_guided_output_schema,
    build_observation_field_whitelist,
    build_observation_guide_schema,
    build_observation_prompt,
    generate_observation_guide,
    load_observation_guide,
    resolve_feature_dependency_closure,
    validate_guide_consumers,
    validate_guided_output,
)
from pol2_ir.v6.projection_registry import load_projection_registry


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "rules/schemas/v6/observation_guide.schema.json"


def _collect_refs(value) -> set[str]:
    if isinstance(value, list):
        result: set[str] = set()
        for item in value:
            result.update(_collect_refs(item))
        return result
    if not isinstance(value, dict):
        return set()
    refs = {value["$ref"]} if isinstance(value.get("$ref"), str) else set()
    for item in value.values():
        refs.update(_collect_refs(item))
    return refs

PASS1_FIELDS = {
    "edges[].causal_basis",
    "edges[].causal_strength",
    "edges[].edge_family",
    "edges[].edge_slot",
    "edges[].edge_type",
    "edges[].evidence_slots",
    "edges[].from_ref.ref_kind",
    "edges[].from_ref.slot",
    "edges[].consequence_kind",
    "edges[].content_polarity",
    "edges[].realization_status",
    "edges[].role",
    "edges[].to_ref.ref_kind",
    "edges[].to_ref.slot",
    "events[].access_context",
    "events[].access_purpose",
    "events[].action_family",
    "events[].action_term",
    "events[].assertion_status",
    "events[].audience_refs",
    "events[].attempt_status",
    "events[].completion_status",
    "events[].event_kind",
    "events[].event_slot",
    "events[].event_time.start",
    "events[].event_time",
    "events[].evidence_slots",
    "events[].frame",
    "events[].frame_basis",
    "events[].object_refs",
    "events[].occurrence_assertion",
    "events[].occurrence_basis",
    "events[].outcome_slots",
    "events[].participants[].member_set.closure",
    "events[].participants[].member_set.known",
    "events[].participants[].member_set.known[].ref_kind",
    "events[].participants[].member_set.known[].slot",
    "events[].participants[].member_set.quantifier",
    "events[].participants[].role",
    "events[].primary_segment_ref",
    "events[].primary_utterance_ref",
    "events[].proposition_slot",
    "events[].resource_refs.known[].qualifier",
    "events[].resource_refs.known[].ref_kind",
    "events[].resource_refs.known[].role",
    "events[].resource_refs.known[].slot",
    "events[].resource_refs.known",
    "events[].speaker_endorsement",
    "events[].supporting_segment_refs",
    "events[].supporting_utterance_refs",
    "evidence[].evidence_slot",
    "evidence[].source_id",
    "evidence[].source_type",
    "evidence[].span_ids",
    "evidence[].observed_at",
    "entities[].canonical_label",
    "entities[].aliases",
    "entities[].entity_kind",
    "entities[].evidence_slots",
    "entities[].mention_spans",
    "conditions[].condition_slot",
    "conditions[].condition_category",
    "conditions[].expression",
    "conditions[].evidence_slots",
    "entities[].entity_slot",
    "resources[].resource_kind",
    "resources[].aliases",
    "resources[].canonical_label",
    "resources[].component_resource_slots",
    "resources[].evidence_slots",
    "resources[].mention_spans",
    "resources[].parent_resource_slot",
    "resources[].resource_slot",
    "outcomes[].affected.closure",
    "outcomes[].affected.known[].ref_kind",
    "outcomes[].affected.known[].slot",
    "outcomes[].affected.quantifier",
    "outcomes[].effect_dimensions",
    "outcomes[].effect_direction",
    "outcomes[].evidence_slots",
    "outcomes[].goal_proposition_slot",
    "outcomes[].observed_at",
    "outcomes[].outcome_slot",
    "outcomes[].realized_status",
    "outcomes[].source_event_slot",
    "propositions[].evidence_slots",
    "propositions[].arguments",
    "propositions[].assertion_status",
    "propositions[].content_polarity",
    "propositions[].content_time",
    "propositions[].frame",
    "propositions[].frame_basis",
    "propositions[].negation_scope",
    "propositions[].modality",
    "propositions[].location_refs",
    "propositions[].predicate",
    "propositions[].presentation_mode",
    "propositions[].primary_segment_refs",
    "propositions[].proposition_kind",
    "propositions[].proposition_slot",
    "propositions[].quantifier",
    "propositions[].truth_status",
    "propositions[].supporting_segment_refs",
}

PASS2_FIELDS = {
    "authorizations[].assertion_claim_slot",
    "authorizations[].authority_basis",
    "authorizations[].authority_basis_refs",
    "authorizations[].consent_slots",
    "authorizations[].evidence_slots",
    "authorizations[].grant_event_slot",
    "authorizations[].grant_slot",
    "authorizations[].grantee.known",
    "authorizations[].grantee.known[].ref_kind",
    "authorizations[].grantee.known[].slot",
    "authorizations[].grantor.known",
    "authorizations[].grantor.known[].ref_kind",
    "authorizations[].grantor.known[].slot",
    "authorizations[].permission_scope_slot",
    "authorizations[].valid_from",
    "authorizations[].valid_to",
    "authorizations[].delegation_depth",
    "authorizations[].redelegable",
    "authorizations[].revocation_event_slot",
    "authorizations[].source_grant_slot",
    "authorizations[].supersedes_grant_slot",
    "claims[].asserted_by",
    "claims[].attributed_to",
    "claims[].claim_act_event_slot",
    "claims[].claim_mode",
    "claims[].claim_slot",
    "claims[].commitment",
    "claims[].evidence_slots",
    "claims[].content_time",
    "claims[].frame",
    "claims[].frame_basis",
    "claims[].presentation_mode",
    "claims[].primary_segment_refs",
    "claims[].proposition_slot",
    "claims[].purpose_proposition_slots",
    "claims[].speech_time",
    "claims[].purpose_disclosure",
    "claims[].source_claim_slot",
    "claims[].stance",
    "claims[].supporting_segment_refs",
    "consents[].assertion_claim_slot",
    "consents[].consent_event_slot",
    "consents[].consent_slot",
    "consents[].evidence_slots",
    "consents[].revocable",
    "consents[].supersedes_consent_slot",
    "consents[].withdrawal_event_slot",
    "consents[].withdrawal_permission_scope_slot",
    "consents[].grantee.known",
    "consents[].grantee.known[].ref_kind",
    "consents[].grantee.known[].slot",
    "consents[].grantor.known[].ref_kind",
    "consents[].grantor.known[].slot",
    "consents[].permission_scope_slot",
    "consents[].quality.acknowledgement_behavior",
    "consents[].quality.capacity_evidence",
    "consents[].quality.consent_behavior",
    "consents[].quality.explicit",
    "consents[].quality.information_disclosure",
    "consents[].valid_to",
    "consents[].withdrawn_at",
    "permission_scopes[].actions[].family",
    "permission_scopes[].actions[].term",
    "permission_scopes[].audiences.known",
    "permission_scopes[].audiences.known[].ref_kind",
    "permission_scopes[].audiences.known[].slot",
    "permission_scopes[].closure",
    "permission_scopes[].conditions",
    "permission_scopes[].contexts",
    "permission_scopes[].evidence_slots",
    "permission_scopes[].exclusions",
    "permission_scopes[].limits[].kind",
    "permission_scopes[].permission_scope_slot",
    "permission_scopes[].purposes",
    "permission_scopes[].resources.known",
    "permission_scopes[].resources.known[].ref_kind",
    "permission_scopes[].resources.known[].slot",
    "permission_scopes[].valid_from",
    "permission_scopes[].valid_to",
}


def _bundle():
    return load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
        fact_dictionary=load_fact_dictionary(),
    )


def _generated_guide():
    return generate_observation_guide(
        _bundle().manifests,
        load_fact_dictionary(),
        load_projection_registry(),
    )


def _pass1_payload():
    return {
        "contract_version": "6.0.0",
        "case_id": "case-demo",
        "document_id": "doc-demo",
        "decision_request_id": "dr-demo",
        "evidence": [
            {
                "evidence_slot": "evidence-1",
                "source_id": "source-1",
                "source_type": "utterance",
            }
        ],
        "entities": [
            {
                "entity_slot": "entity-1",
                "entity_kind": "person",
                "canonical_label": "speaker",
            }
        ],
        "resources": [
            {
                "resource_slot": "resource-1",
                "resource_kind": "data",
                "canonical_label": "record",
            }
        ],
        "conditions": [],
        "propositions": [
            {
                "proposition_slot": "proposition-1",
                "proposition_kind": "action",
                "predicate": "view",
                "arguments": [],
                "content_polarity": "unknown",
                "negation_scope": "unknown",
                "frame": "real",
                "frame_basis": "explicit",
                "presentation_mode": "none",
                "assertion_status": "asserted",
                "primary_segment_refs": ["segment-1"],
                "truth_status": "unknown",
                "evidence_slots": ["evidence-1"],
            }
        ],
        "events": [
            {
                "event_slot": "event-1",
                "event_kind": "action",
                "action_family": "access",
                "action_term": "view",
                "proposition_slot": "proposition-1",
                "primary_segment_ref": "segment-1",
                "occurrence_assertion": "occurred",
                "occurrence_basis": "direct_assertion",
                "attempt_status": "attempted",
                "completion_status": "completed",
                "frame": "real",
                "frame_basis": "explicit",
                "assertion_status": "asserted",
                "speaker_endorsement": "endorsed",
                "participants": [
                    {
                        "role": "actor",
                        "member_set": {
                            "known": [],
                            "closure": "unknown",
                            "quantifier": "unknown",
                        },
                    }
                ],
                "object_refs": {
                    "known": [],
                    "unknown_members": [],
                    "closure": "unknown",
                    "quantifier": "unknown",
                },
                "resource_refs": {
                    "known": [],
                },
                "outcome_slots": ["outcome-1"],
                "evidence_slots": ["evidence-1"],
            }
        ],
        "outcomes": [
            {
                "outcome_slot": "outcome-1",
                "source_event_slot": "event-1",
                "effect_direction": "state_change",
                "effect_dimensions": ["protected_interest"],
                "affected": {
                    "closure": "unknown",
                    "quantifier": "unknown",
                    "known": [],
                },
                "realized_status": "realized",
                "evidence_slots": ["evidence-1"],
            }
        ],
        "edges": [
            {
                "edge_slot": "edge-1",
                "edge_family": "causal",
                "edge_type": "causal_link",
                "role": "cause",
                "content_polarity": "positive",
                "consequence_kind": "prediction",
                "realization_status": "realized",
                "from_ref": {"ref_kind": "event", "slot": "event-1"},
                "to_ref": {"ref_kind": "outcome", "slot": "outcome-1"},
                "causal_basis": "direct",
                "causal_strength": "sufficient",
            }
        ],
        "field_evidence": {},
        "unknown_fields": [],
        "not_applicable_fields": [],
        "collection_coverage": {
            "entities": {"status": "present"},
            "resources": {"status": "present"},
            "propositions": {"status": "present"},
            "events": {"status": "present"},
            "outcomes": {"status": "present"},
            "conditions": {
                "status": "unknown",
                "reason": "fixture has no condition inventory",
                "evidence_refs": ["evidence-1"],
            },
            "edges": {"status": "present"},
        },
    }


def _pass2_payload():
    return {
        "contract_version": "6.0.0",
        "case_id": "case-demo",
        "document_id": "doc-demo",
        "decision_request_id": "dr-demo",
        "claims": [
            {
                "claim_slot": "claim-1",
                "proposition_slot": "proposition-1",
                "claim_act_event_slot": "event-1",
                "asserted_by": {
                    "known": [],
                    "unknown_members": [],
                    "closure": "unknown",
                    "quantifier": "unknown",
                },
                "attributed_to": {
                    "known": [],
                    "unknown_members": [],
                    "closure": "unknown",
                    "quantifier": "unknown",
                },
                "primary_segment_refs": ["segment-1"],
                "stance": "unknown",
                "commitment": "unknown",
                "claim_mode": "unknown",
                "purpose_disclosure": "unknown",
                "presentation_mode": "unknown",
                "frame": "real",
                "evidence_slots": ["evidence-1"],
            }
        ],
        "permission_scopes": [],
        "consents": [],
        "authorizations": [],
        "field_evidence": {},
        "unknown_fields": [],
        "not_applicable_fields": [],
        "correction_request": None,
        "collection_coverage": {
            "permission_scopes": {
                "status": "unknown",
                "reason": "fixture has no permission scope inventory",
                "evidence_refs": ["evidence-1"],
            },
            "claims": {"status": "present"},
            "consents": {
                "status": "unknown",
                "reason": "fixture has no consent inventory",
                "evidence_refs": ["evidence-1"],
            },
            "authorizations": {
                "status": "unknown",
                "reason": "fixture has no authorization inventory",
                "evidence_refs": ["evidence-1"],
            },
        },
    }


def _pass1_external_slots():
    return {
        "proposition": {"proposition-1"},
        "event": {"event-1"},
        "evidence": {"evidence-1"},
    }


def test_regeneration_equals_loaded_and_is_compact() -> None:
    loaded = load_observation_guide()
    generated = _generated_guide()
    assert loaded == generated
    assert loaded.guide_version == 2
    assert len(loaded.pass1.fields) == 103
    assert len(loaded.pass2.fields) == 79

    dependency_fields = [
        field
        for field in [*loaded.pass1.fields, *loaded.pass2.fields]
        if field.origin != FieldOrigin.STRUCTURAL
    ]
    assert 25 <= len(dependency_fields) <= 80
    assert len([*loaded.pass1.fields, *loaded.pass2.fields]) < 220


def test_allowed_fields_exactly_match_reverse_dependency_set() -> None:
    guide = load_observation_guide()
    assert {field.field_path for field in guide.pass1.fields} == PASS1_FIELDS
    assert {field.field_path for field in guide.pass2.fields} == PASS2_FIELDS
    assert guide.pass1.top_level_fields == [
        "contract_version",
        "case_id",
        "document_id",
        "decision_request_id",
        "evidence",
        "entities",
        "resources",
        "propositions",
        "events",
        "outcomes",
        "conditions",
        "edges",
        "collection_coverage",
        "field_evidence",
        "unknown_fields",
        "not_applicable_fields",
    ]
    assert guide.pass2.top_level_fields == [
        "contract_version",
        "case_id",
        "document_id",
        "decision_request_id",
        "permission_scopes",
        "claims",
        "consents",
        "authorizations",
        "collection_coverage",
        "field_evidence",
        "unknown_fields",
        "not_applicable_fields",
        "correction_request",
    ]
    all_paths = PASS1_FIELDS | PASS2_FIELDS
    assert any(path.startswith("entities[]") for path in all_paths)
    assert any(path.startswith("resources[]") for path in all_paths)
    assert any(path.startswith("conditions[]") for path in all_paths)
    assert any(path.startswith("permission_scopes[]") for path in all_paths)
    assert any(path.startswith("consents[]") for path in all_paths)
    assert any(path.startswith("authorizations[]") for path in all_paths)


def test_guide_and_compact_output_schemas_are_strict_and_hash_bound() -> None:
    guide = load_observation_guide()
    guide_schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    assert guide_schema == build_observation_guide_schema()
    jsonschema.Draft202012Validator.check_schema(guide_schema)
    jsonschema.validate(guide.model_dump(mode="json"), guide_schema)

    for guide_pass in (guide.pass1, guide.pass2):
        compact = build_guided_output_schema(guide_pass)
        jsonschema.Draft202012Validator.check_schema(compact)
        assert canonical_hash(compact) == guide_pass.guided_schema_sha256
        assert {
            "unknown_field",
            "not_applicable_field",
        }.issubset(compact.get("$defs", {}))
        if guide_pass.pass_name == "pass2":
            assert "correction_request" in compact.get("$defs", {})
        for ref in _collect_refs(compact):
            assert ref.startswith("#/$defs/")
            assert ref.removeprefix("#/$defs/") in compact["$defs"]
        assert compact["required"] == guide_pass.top_level_fields
        assert set(compact["properties"]) == set(guide_pass.top_level_fields)
        source_schema = json.loads(
            (ROOT / guide_pass.source_schema_path).read_text(encoding="utf-8")
        )
        assert canonical_hash(source_schema) == guide_pass.source_schema_sha256


def test_slot_fields_are_local_draft_refs_without_canonical_descriptions() -> None:
    guide = load_observation_guide()
    canonical_ids = {
        "entity_id",
        "resource_id",
        "proposition_id",
        "event_id",
        "outcome_id",
        "claim_id",
        "consent_id",
        "authorization_id",
        "grant_id",
        "condition_id",
        "edge_id",
        "permission_scope_id",
        "evidence_id",
    }
    for field in [*guide.pass1.fields, *guide.pass2.fields]:
        leaf = field.field_path.rsplit(".", 1)[-1]
        assert leaf not in canonical_ids
        assert "canonical" not in field.definition.casefold()
        if leaf.endswith("_slot") or leaf == "evidence_slot":
            assert "local" in field.definition.casefold()
    assert "events[].claim_refs" not in PASS1_FIELDS


def test_prompt_is_deterministic_compact_and_leak_free() -> None:
    guide = load_observation_guide()
    forbidden = re.compile(
        r"ATOM-|DT-|RULEGROUP-|HON-|HARM-OCC-|VIOLENT-|"
        r"love2_signal|hate2_signal|table_outcome|support_state|"
        r"runtime_coverage|proof_fingerprint|not_present|not_covered|"
        r"\b(?:entity_id|resource_id|proposition_id|event_id|outcome_id|"
        r"claim_id|consent_id|authorization_id|grant_id|condition_id|edge_id|"
        r"permission_scope_id|evidence_id)\b"
    )
    fixture_texts = []
    for fixture_path in sorted((ROOT / "fixtures/v6").rglob("*")):
        if fixture_path.suffix not in {".json", ".yaml", ".yml"}:
            continue
        raw = fixture_path.read_text(encoding="utf-8")
        data = json.loads(raw) if fixture_path.suffix == ".json" else yaml.safe_load(raw)

        def collect(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key == "source_text" and isinstance(item, str) and len(item) > 8:
                        fixture_texts.append(item)
                    else:
                        collect(item)
            elif isinstance(value, list):
                for item in value:
                    collect(item)

        collect(data)

    for pass_name in ("pass1", "pass2"):
        first = build_observation_prompt(guide, pass_name)
        second = build_observation_prompt(guide, pass_name)
        assert first == second
        assert first.prompt_sha256 == canonical_hash(first.prompt_text)
        assert first.guide_digest == guide.guide_digest
        assert first.guided_schema_sha256 in first.prompt_text
        assert not forbidden.search(first.prompt_text)
        assert "shared." not in first.prompt_text
        assert "domain_view." not in first.prompt_text
        assert "ref(" not in first.prompt_text
        assert "consumer_refs" not in first.prompt_text
        assert "projection_rule" not in first.prompt_text
        for fixture_text in fixture_texts:
            assert fixture_text not in first.prompt_text

        prompt_payload = json.loads(first.prompt_text)
        guide_pass = guide.pass1 if pass_name == "pass1" else guide.pass2
        assert prompt_payload["field_whitelist"] == build_observation_field_whitelist(
            guide_pass
        )
        assert prompt_payload["field_whitelist"][: len(guide_pass.fields)] == [
            field.field_path for field in guide_pass.fields
        ]
        assert set(prompt_payload["field_whitelist"]) >= {
            field.field_path for field in guide_pass.fields
        }
        assert set(prompt_payload["output_schema"]["properties"]) == set(
            guide_pass.top_level_fields
        )
        stored = (PROMPT_DIR / f"observation_{pass_name}_prompt.txt").read_text(
            encoding="utf-8"
        )
        assert stored == first.prompt_text
        meta = json.loads(
            (PROMPT_DIR / f"observation_{pass_name}_prompt.meta.json").read_text(
                encoding="utf-8"
            )
        )
        assert meta["prompt_sha256"] == first.prompt_sha256


def test_guided_output_rejects_extra_fields_and_missing_required_facts() -> None:
    guide = load_observation_guide()
    valid = validate_guided_output(guide, "pass1", _pass1_payload())
    assert valid.ok, valid.issues


def test_guided_output_accepts_canonical_span_alias_in_evidence_slots() -> None:
    guide = load_observation_guide()
    payload = _pass1_payload()
    payload["entities"][0]["evidence_slots"] = ["span-1"]

    report = validate_guided_output(
        guide,
        "pass1",
        payload,
        canonical_spans={"span-1"},
    )

    assert report.ok, report.issues

    extra_payload = _pass1_payload()
    extra_payload["unexpected"] = "field"
    extra = validate_guided_output(guide, "pass1", extra_payload)
    assert not extra.ok
    assert "guide_unlisted_top_field" in {issue.code for issue in extra.issues}

    missing_payload = _pass1_payload()
    del missing_payload["events"][0]["frame"]
    missing = validate_guided_output(guide, "pass1", missing_payload)
    assert not missing.ok
    assert "guide_schema_invalid" in {issue.code for issue in missing.issues}

    inactive_root_payload = _pass1_payload()
    inactive_root_payload["permission_scopes"] = []
    inactive = validate_guided_output(guide, "pass1", inactive_root_payload)
    assert not inactive.ok
    assert "guide_unlisted_top_field" in {issue.code for issue in inactive.issues}


def test_member_sets_keep_the_declared_unknown_member_shape() -> None:
    guide = load_observation_guide()
    compact = build_guided_output_schema(guide.pass1)
    event_member_set = compact["properties"]["events"]["items"]["properties"][
        "participants"
    ]["items"]["properties"]["member_set"]
    affected = compact["properties"]["outcomes"]["items"]["properties"]["affected"]
    proposition_arguments = compact["properties"]["propositions"]["items"][
        "properties"
    ]["arguments"]["items"]
    event_object_refs = compact["properties"]["events"]["items"]["properties"][
        "object_refs"
    ]
    assert {"closure", "known", "quantifier", "unknown_members"} == set(
        event_member_set["properties"]
    )
    assert {"closure", "known", "quantifier", "unknown_members"} == set(
        affected["properties"]
    )
    assert {"closure", "known", "quantifier", "unknown_members"} == set(
        proposition_arguments["properties"]
    )
    assert {"closure", "known", "quantifier", "unknown_members"} == set(
        event_object_refs["properties"]
    )
    unknown_shape = affected["properties"]["unknown_members"]["items"]
    assert {"unknown_member_id", "kind_hint"} == set(unknown_shape["required"])
    assert set(unknown_shape["properties"]) == {
        "unknown_member_id",
        "kind_hint",
        "role",
        "description",
        "count",
        "reason",
        "provisional_ref",
        "evidence_refs",
    }

    payload = _pass1_payload()
    payload["propositions"][0]["arguments"] = [
        {
            "closure": "open",
            "quantifier": "unknown",
            "known": [],
            "unknown_members": [
                {"unknown_member_id": "unknown-member-argument", "kind_hint": "event"}
            ],
        }
    ]
    payload["events"][0]["participants"][0]["member_set"][
        "unknown_members"
    ] = [{"unknown_member_id": "unknown-member-1", "kind_hint": "entity"}]
    payload["outcomes"][0]["affected"] = {
        "closure": "open",
        "quantifier": "unknown",
        "known": [],
        "unknown_members": [
            {"unknown_member_id": "unknown-member-2", "kind_hint": "entity"}
        ],
    }
    report = validate_guided_output(guide, "pass1", payload)
    assert report.ok, report.issues


def test_occurred_affected_event_requires_outcome_or_explicit_unknown() -> None:
    guide = load_observation_guide()
    payload = _pass1_payload()
    payload["events"][0]["participants"] = [
        {
            "role": "affected",
            "member_set": {
                "known": [{"ref_kind": "entity", "slot": "entity-1"}],
                "closure": "closed",
                "quantifier": "exact",
            },
        }
    ]
    payload["events"][0]["outcome_slots"] = []
    payload["outcomes"] = []
    payload["edges"] = []

    missing = validate_guided_output(guide, "pass1", payload)
    assert not missing.ok
    assert "guide_evidence_chain_missing" in {
        issue.code for issue in missing.issues
    }

    payload["unknown_fields"] = [
        {
            "path": "outcomes",
            "reason": "not_mentioned",
            "evidence_refs": ["evidence-1"],
        }
    ]
    declared = validate_guided_output(guide, "pass1", payload)
    assert declared.ok, declared.issues

    payload["unknown_fields"] = []
    payload["not_applicable_fields"] = [
        {"path": "outcomes", "reason": "domain_irrelevant"}
    ]
    not_applicable = validate_guided_output(guide, "pass1", payload)
    assert "guide_evidence_chain_missing" in {
        issue.code for issue in not_applicable.issues
    }

    payload["not_applicable_fields"] = []
    payload["events"][0]["participants"] = [
        {
            "role": "target",
            "member_set": {
                "known": [],
                "unknown_members": [
                    {"unknown_member_id": "unknown-target", "kind_hint": "entity"}
                ],
                "closure": "open",
                "quantifier": "unknown",
            },
        }
    ]
    unknown_target = validate_guided_output(guide, "pass1", payload)
    assert "guide_evidence_chain_missing" in {
        issue.code for issue in unknown_target.issues
    }

    payload["events"][0]["participants"] = []
    payload["events"][0]["resource_refs"] = {
        "known": [{"ref_kind": "resource", "slot": "resource-1", "role": "target"}],
        "closure": "closed",
        "quantifier": "exact",
    }
    resource_change = validate_guided_output(guide, "pass1", payload)
    assert "guide_evidence_chain_missing" in {
        issue.code for issue in resource_change.issues
    }


def test_guided_output_accepts_declared_condition_expression_subtree() -> None:
    guide = load_observation_guide()
    payload = _pass1_payload()
    payload["conditions"] = [
        {
            "condition_slot": "condition-1",
            "condition_category": "resource_access",
            "expression": {
                "operator": "compare",
                "terms": [{"term_kind": "literal", "value": "locked"}],
                "condition_refs": [],
                "comparator": "equals",
            },
            "evidence_slots": ["evidence-1"],
        }
    ]

    report = validate_guided_output(guide, "pass1", payload)
    assert report.ok, report.issues

    payload["conditions"][0]["expression"]["undeclared"] = True
    invalid = validate_guided_output(guide, "pass1", payload)
    assert not invalid.ok
    assert "guide_schema_invalid" in {issue.code for issue in invalid.issues}


def test_event_completion_uses_not_applicable_for_future_or_requested_acts() -> None:
    guide = load_observation_guide()
    payload = _pass1_payload()
    payload["events"][0]["occurrence_assertion"] = "unknown"
    payload["events"][0]["completion_status"] = "not_applicable"
    allowed = validate_guided_output(guide, "pass1", payload)
    assert allowed.ok, allowed.issues

    payload["events"][0]["completion_status"] = "pending"
    rejected = validate_guided_output(guide, "pass1", payload)
    assert not rejected.ok
    assert "guide_schema_invalid" in {issue.code for issue in rejected.issues}


def test_guided_output_rejects_unknown_segment_and_evidence_refs() -> None:
    guide = load_observation_guide()
    payload = _pass1_payload()
    payload["events"][0]["primary_segment_ref"] = "segment-missing"
    payload["field_evidence"] = {
        "event.event-1.primary_segment_ref": ["segment-missing"],
    }
    report = validate_guided_output(
        guide,
        "pass1",
        payload,
        canonical_segments={"segment-1"},
        canonical_spans={"span-1"},
    )
    assert not report.ok
    codes = {issue.code for issue in report.issues}
    assert "guide_segmentation_reference_unresolved" in codes
    assert "guide_evidence_reference_unresolved" in codes

    payload["events"][0]["primary_segment_ref"] = "segment-1"
    payload["field_evidence"] = {
        "event.event-1.primary_segment_ref": ["span-1"],
    }
    valid = validate_guided_output(
        guide,
        "pass1",
        payload,
        canonical_segments={"segment-1"},
        canonical_spans={"span-1"},
    )
    assert valid.ok, valid.issues


def test_guided_output_rejects_unknown_when_field_has_no_unknown_channel() -> None:
    guide = load_observation_guide()
    payload = _pass1_payload()
    payload["edges"][0]["causal_strength"] = "unknown"
    report = validate_guided_output(guide, "pass1", payload)
    assert not report.ok
    assert "guide_unknown_not_allowed" in {issue.code for issue in report.issues}


def test_guided_output_rejects_not_applicable_when_field_disallows_it() -> None:
    guide = load_observation_guide()
    payload = _pass2_payload()
    payload["claims"][0]["claim_mode"] = "not_applicable"
    report = validate_guided_output(
        guide,
        "pass2",
        payload,
        external_slots=_pass1_external_slots(),
    )
    assert not report.ok
    assert "guide_not_applicable_not_allowed" in {
        issue.code for issue in report.issues
    }


def test_guided_output_rejects_value_outside_guide_allowed_values() -> None:
    guide = load_observation_guide()
    payload = _pass2_payload()
    payload["claims"][0]["frame"] = "realistic"
    report = validate_guided_output(
        guide,
        "pass2",
        payload,
        external_slots=_pass1_external_slots(),
    )
    assert not report.ok
    assert "guide_value_outside_allowed_values" in {
        issue.code for issue in report.issues
    }
    assert "guide_schema_invalid" in {issue.code for issue in report.issues}


def test_guided_output_rejects_unknown_array_item_without_channel() -> None:
    guide = load_observation_guide()
    payload = _pass1_payload()
    payload["outcomes"][0]["effect_dimensions"] = ["unknown"]
    report = validate_guided_output(guide, "pass1", payload)
    assert not report.ok
    assert "guide_unknown_not_allowed" in {issue.code for issue in report.issues}


def test_pass2_external_slot_scope_is_explicit_and_enforced() -> None:
    guide = load_observation_guide()
    assert all(
        field.reference_scope != ReferenceScope.PASS1_EXTERNAL
        for field in guide.pass1.fields
    )
    external_fields = {
        field.field_path: str(field.external_slot_kind)
        for field in guide.pass2.fields
        if field.external_slot_kind is not None
    }
    assert external_fields == {
        "authorizations[].grant_event_slot": ExternalSlotKind.EVENT.value,
        "authorizations[].revocation_event_slot": ExternalSlotKind.EVENT.value,
        "authorizations[].evidence_slots": ExternalSlotKind.EVIDENCE.value,
        "claims[].claim_act_event_slot": ExternalSlotKind.EVENT.value,
        "claims[].evidence_slots": ExternalSlotKind.EVIDENCE.value,
        "claims[].proposition_slot": ExternalSlotKind.PROPOSITION.value,
        "claims[].purpose_proposition_slots": ExternalSlotKind.PROPOSITION.value,
        "consents[].consent_event_slot": ExternalSlotKind.EVENT.value,
        "consents[].evidence_slots": ExternalSlotKind.EVIDENCE.value,
        "consents[].withdrawal_event_slot": ExternalSlotKind.EVENT.value,
        "permission_scopes[].evidence_slots": ExternalSlotKind.EVIDENCE.value,
    }

    missing_context = validate_guided_output(guide, "pass2", _pass2_payload())
    assert not missing_context.ok
    assert "pass1_external_slot_context_missing" in {
        issue.code for issue in missing_context.issues
    }

    valid = validate_guided_output(
        guide,
        "pass2",
        _pass2_payload(),
        external_slots=_pass1_external_slots(),
    )
    assert valid.ok, valid.issues

    unresolved = validate_guided_output(
        guide,
        "pass2",
        _pass2_payload(),
        external_slots={**_pass1_external_slots(), "evidence": set()},
    )
    assert not unresolved.ok
    assert "pass1_external_slot_unresolved" in {
        issue.code for issue in unresolved.issues
    }

    bad_field = guide.pass1.fields[0].model_copy(
        update={
            "reference_scope": ReferenceScope.PASS1_EXTERNAL,
            "external_slot_kind": ExternalSlotKind.PROPOSITION,
        }
    )
    bad_guide = guide.model_copy(
        update={
            "pass1": guide.pass1.model_copy(
                update={"fields": [bad_field, *guide.pass1.fields[1:]]}
            )
        }
    )
    direction_report = validate_guide_consumers(
        bad_guide,
        _bundle().manifests,
        fact_dictionary=load_fact_dictionary(),
        projection_registry=load_projection_registry(),
    )
    assert not direction_report.ok
    assert "guide_pass_direction_violation" in {
        issue.code for issue in direction_report.issues
    }


def test_unknown_and_not_applicable_channels_are_field_specific() -> None:
    guide = load_observation_guide()
    fields = {field.field_path: field for field in [*guide.pass1.fields, *guide.pass2.fields]}
    for field in fields.values():
        assert field.not_applicable_allowed == (
            "not_applicable" in field.allowed_values
        )
        if field.required and field.unknown_channel == UnknownChannel.ENUM_UNKNOWN:
            assert field.missing_behavior == MissingBehavior.EMIT_UNKNOWN
            assert "unknown" in field.allowed_values
        elif field.required:
            assert field.missing_behavior == MissingBehavior.MUST_SUPPLY
        else:
            assert field.missing_behavior == MissingBehavior.OMIT_OPTIONAL

    assert fields["claims[].claim_mode"].missing_behavior == MissingBehavior.EMIT_UNKNOWN
    assert fields["events[].completion_status"].not_applicable_allowed
    assert fields["edges[].causal_basis"].missing_behavior == MissingBehavior.MUST_SUPPLY
    assert fields["events[].event_time.start"].missing_behavior == MissingBehavior.OMIT_OPTIONAL
    assert not hasattr(guide.pass1, "unknown_policy")
    assert not hasattr(guide.pass1, "not_applicable_policy")


def test_projection_registry_drives_model_field_selection() -> None:
    manifests = _bundle().manifests
    dictionary = load_fact_dictionary()
    registry = load_projection_registry()
    baseline = resolve_feature_dependency_closure(manifests, dictionary, registry)
    baseline_fields = {item.field_path for item in baseline.fields_for("pass1")}
    assert "harm-rights-causal-edge-refs-v1" in baseline.projection_rule_ids
    assert "influences-identity-proposition-refs-v1" in baseline.projection_rule_ids
    baseline_attempt = next(
        item
        for item in baseline.fields_for("pass1")
        if item.field_path == "events[].attempt_status"
    )
    assert baseline_attempt.origin == FieldOrigin.STRUCTURAL

    modified_views = []
    for view in registry.views:
        modified_rules = []
        for rule in view.field_rules:
            if rule.field_path == "influences.identity_proposition_refs":
                modified_rules.append(
                    rule.model_copy(
                        update={
                            "source_selectors": [
                                "ref(event, field=$.attempt_status)"
                            ]
                        }
                    )
                )
            else:
                modified_rules.append(rule)
        modified_views.append(
            view.model_copy(update={"field_rules": modified_rules})
        )
    modified_registry = registry.model_copy(update={"views": modified_views})
    modified = resolve_feature_dependency_closure(
        manifests, dictionary, modified_registry
    )
    modified_fields = {item.field_path for item in modified.fields_for("pass1")}
    assert "shared.event.attempt_status" in modified.resolved_fact_ids
    assert "events[].attempt_status" in modified_fields


def test_guide_consumer_validation_uses_all_three_contracts() -> None:
    guide = load_observation_guide()
    bundle = _bundle()
    report = validate_guide_consumers(
        guide,
        bundle.manifests,
        fact_dictionary=load_fact_dictionary(),
        projection_registry=load_projection_registry(),
    )
    assert report.ok, report.issues
    assert len(bundle.manifests) == 38
    assert {
        "ATOM-HONESTY",
        "ATOM-HARM-OCCURRED",
        "ATOM-UNAUTHORIZED-ACCESS",
        "ATOM-VIOLENT-HARM",
    }.issubset({manifest.feature_id for manifest in bundle.manifests})

    trimmed_field_path = "events[].frame"
    trimmed_pass1 = guide.pass1.model_copy(
        update={
            "fields": [
                field
                for field in guide.pass1.fields
                if field.field_path != trimmed_field_path
            ]
        }
    )
    trimmed_guide = guide.model_copy(update={"pass1": trimmed_pass1})
    trimmed_report = validate_guide_consumers(
        trimmed_guide,
        bundle.manifests,
        fact_dictionary=load_fact_dictionary(),
        projection_registry=load_projection_registry(),
    )
    assert not trimmed_report.ok
    assert "guide_dependency_closure_mismatch" in {
        issue.code for issue in trimmed_report.issues
    }
    "permission_scopes[].permission_scope_slot",
