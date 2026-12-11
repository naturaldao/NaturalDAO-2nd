from __future__ import annotations

import json
from typing import Any

import jsonschema
import pytest

from pol2_ir.v6.observation_contracts import CollectionCoverageMap
from pol2_ir.v6.e2e import _feature_bundle
from pol2_ir.v6.e2e import E2ECaseContext
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_engine import evaluate_feature_bundle
from pol2_ir.v6.observation_guide import (
    COLLECTION_COVERAGE_FIELDS,
    SINGLE_OBSERVATION_PARTITIONS,
    build_observation_field_whitelist,
    build_single_guided_output_schema,
    build_single_observation_prompt,
    load_observation_guide,
)
from pol2_ir.v6.observation_normalizer import bind_domain_views, normalize_observation
from pol2_ir.v6.projection_registry import load_projection_registry
from pol2_ir.v6.projection_runtime import project_domain_views
from pol2_ir.v6.signal import reduce_pol2_signal
from pol2_ir.v6.model_runtime import ModelRuntimeError, complete_with_one_repair
from pol2_ir.v6.single_e2e import (
    _enrich_event_actions_from_propositions,
    _materialize_single_payload,
    _repair_single_wire_payload,
    _synthesize_outcome_edges,
    _synthesize_structural_edges,
    _validate_single_model_contract,
    run_v6_single_case,
)
from pol2_ir.v6.single_observation import (
    ObservationDraft,
    normalize_single_observation,
    split_observation_draft,
)
from tests.test_v6_observation_schema import (
    NOW,
    _context,
    _pass1,
    _pass2,
    _segmentation,
)


def _combined_draft() -> ObservationDraft:
    pass1 = _pass1()
    pass2 = _pass2()
    coverage_payload = {
        **pass1.collection_coverage.model_dump(mode="json", exclude_none=True),
        **pass2.collection_coverage.model_dump(mode="json", exclude_none=True),
    }
    return ObservationDraft(
        contract_version=pass1.contract_version,
        case_id=pass1.case_id,
        document_id=pass1.document_id,
        decision_request_id=pass1.decision_request_id,
        evidence=pass1.evidence,
        entities=pass1.entities,
        resources=pass1.resources,
        permission_scopes=pass2.permission_scopes,
        propositions=pass1.propositions,
        events=pass1.events,
        outcomes=pass1.outcomes,
        claims=pass2.claims,
        consents=pass2.consents,
        authorizations=pass2.authorizations,
        conditions=pass1.conditions,
        edges=pass1.edges,
        collection_coverage=CollectionCoverageMap.model_validate(coverage_payload),
        field_evidence={**pass1.field_evidence, **pass2.field_evidence},
        unknown_fields=[*pass1.unknown_fields, *pass2.unknown_fields],
        not_applicable_fields=[
            *pass1.not_applicable_fields,
            *pass2.not_applicable_fields,
        ],
        correction_request=pass2.correction_request,
    )


def test_single_wire_payload_repairs_partition_and_reference_drift() -> None:
    raw = {
        "sources": {"evidence": [], "entities": [], "resources": []},
        "semantics": {
            "propositions": [],
            "events": [
                {"event_slot": "event-1", "event_kind": "action"},
                {"event_slot": "event-2", "event_kind": "speech_act"},
            ],
            "outcomes": [],
            "conditions": [
                {
                    "condition_slot": "condition-1",
                    "expression": {
                        "operator": "condition_ref",
                        "condition_refs": [],
                    },
                }
            ],
        },
        "epistemics": {
            "claims": [
                {
                    "claim_slot": "claim-1",
                    "claim_act_event_slot": "event-1",
                    "condition_slot": "condition-1",
                }
            ],
            "edges": [],
        },
        "governance": {"permission_scopes": [], "consents": [], "authorizations": []},
    }

    _repair_single_wire_payload(raw)

    assert "conditions" not in raw["semantics"]
    assert raw["epistemics"]["conditions"][0]["condition_slot"] == "condition-1"
    assert raw["epistemics"]["claims"][0]["claim_act_event_slot"] == "event-2"
    assert "condition_slot" not in raw["epistemics"]["claims"][0]
    assert (
        raw["epistemics"]["conditions"][0]["expression"]["operator"]
        == "unknown"
    )


def test_split_single_draft_preserves_pass_content() -> None:
    draft = _combined_draft()
    pass1, pass2 = split_observation_draft(draft)

    assert pass1.entities == draft.entities
    assert pass1.events == draft.events
    assert pass2.claims == draft.claims
    assert pass2.authorizations == draft.authorizations
    assert pass1.collection_coverage.claims is None
    assert pass2.collection_coverage.events is None


def test_single_observation_matches_two_pass_normalization() -> None:
    draft = _combined_draft()
    expected = normalize_observation(
        _pass1(),
        _pass2(),
        _segmentation(),
        _context(),
        now=NOW,
    )
    actual = normalize_single_observation(
        draft,
        _segmentation(),
        _context(),
        now=NOW,
    )

    assert actual.fact_graph_fingerprint == expected.fact_graph_fingerprint
    assert actual.snapshot_id == expected.snapshot_id


def test_single_observation_matches_two_pass_feature_and_signal_layers() -> None:
    draft = _combined_draft()
    two_pass = normalize_observation(
        _pass1(),
        _pass2(),
        _segmentation(),
        _context(),
        now=NOW,
    )
    single = normalize_single_observation(
        draft,
        _segmentation(),
        _context(),
        now=NOW,
    )
    bundle = _feature_bundle()
    dictionary = load_fact_dictionary()
    registry = load_projection_registry()

    for snapshot in (two_pass, single):
        projected = project_domain_views(
            snapshot,
            dictionary,
            registry,
            snapshot.decision_context,
        )
        snapshot_with_views = bind_domain_views(snapshot, projected)
        evaluation = evaluate_feature_bundle(snapshot_with_views, bundle)
        signal = reduce_pol2_signal(evaluation, observation=snapshot_with_views)
        if snapshot is two_pass:
            expected_states = {
                item.feature_id: item.feature_state
                for item in evaluation.feature_case_outcomes
            }
            expected_signal = signal.signal
        else:
            assert expected_states == {
                item.feature_id: item.feature_state
                for item in evaluation.feature_case_outcomes
            }
            assert expected_signal == signal.signal


def test_single_guided_schema_accepts_combined_draft_and_keeps_enums() -> None:
    guide = load_observation_guide()
    schema = build_single_guided_output_schema(guide)
    jsonschema.Draft202012Validator.check_schema(schema)
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == {
        "sources",
        "semantics",
        "epistemics",
        "governance",
        "collection_coverage",
        "unknown_fields",
        "not_applicable_fields",
    }
    assert "events" in schema["properties"]["semantics"]["properties"]
    assert "action_family" not in schema["properties"]["semantics"][
        "properties"
    ]["events"]["items"]["properties"]
    assert "action_term" in schema["properties"]["semantics"]["properties"][
        "events"
    ]["items"]["properties"]
    causal_basis = schema["properties"]["epistemics"]["properties"]["edges"][
        "items"
    ]["properties"]["causal_basis"]
    assert "mechanism" in causal_basis["enum"]


def test_single_observation_prompt_has_no_feature_or_answer_leakage() -> None:
    prompt = build_single_observation_prompt(load_observation_guide())
    serialized = json.dumps(prompt, ensure_ascii=False, sort_keys=True)

    assert "ATOM-" not in serialized
    assert "decision_table" not in serialized
    assert "expected_signal" not in serialized
    assert "witness_fact" not in serialized.lower()
    assert len(prompt["fields"]) <= 130
    guide = load_observation_guide()
    whitelist = {
        *build_observation_field_whitelist(guide.pass1),
        *build_observation_field_whitelist(guide.pass2),
    }
    assert "evidence[].evidence_slot" in whitelist
    assert "claims[].claim_slot" in whitelist
    assert any(item["path"] == "sources.evidence[].evidence_slot" for item in prompt["fields"])


def _trim_to_schema(
    value: Any,
    node: dict[str, Any],
    schema: dict[str, Any],
) -> Any:
    while isinstance(node, dict) and "$ref" in node:
        name = str(node["$ref"]).removeprefix("#/$defs/")
        node = schema.get("$defs", {}).get(name, {})
    if isinstance(node, dict) and "anyOf" in node:
        branches = [item for item in node["anyOf"] if isinstance(item, dict)]
        if value is None:
            node = next(
                (item for item in branches if item.get("type") == "null"),
                branches[0] if branches else {},
            )
        elif isinstance(value, dict):
            node = next(
                (item for item in branches if "properties" in item),
                branches[0] if branches else {},
            )
        elif isinstance(value, list):
            node = next(
                (item for item in branches if item.get("type") == "array"),
                branches[0] if branches else {},
            )
        else:
            node = next(
                (item for item in branches if item.get("type") != "null"),
                branches[0] if branches else {},
            )
    if isinstance(value, dict):
        properties = node.get("properties", {}) if isinstance(node, dict) else {}
        additional = node.get("additionalProperties") if isinstance(node, dict) else None
        return {
            key: _trim_to_schema(
                item,
                properties[key]
                if key in properties
                else additional
                if isinstance(additional, dict)
                else {},
                schema,
            )
            for key, item in value.items()
            if key in properties or isinstance(additional, dict)
        }
    if isinstance(value, list):
        items = node.get("items", {}) if isinstance(node, dict) else {}
        return [_trim_to_schema(item, items, schema) for item in value]
    return value


class _SingleDraftAdapter:
    def __init__(self) -> None:
        self.metadata = {"provider": "stub", "profile": "stub"}
        self.attempts: list[dict[str, Any]] = []

    def complete(self, prompt_payload: dict[str, Any]) -> dict[str, Any]:
        self.attempts.append({"pass_kind": "single_observation"})
        schema = build_single_guided_output_schema(load_observation_guide())
        draft = _combined_draft().model_dump(mode="json")
        slot_map: dict[str, str] = {}
        for root, slot_key, prefix in (
            ("evidence", "evidence_slot", "evidence"),
            ("entities", "entity_slot", "entity"),
            ("resources", "resource_slot", "resource"),
            ("permission_scopes", "permission_scope_slot", "permission"),
            ("propositions", "proposition_slot", "proposition"),
            ("events", "event_slot", "event"),
            ("outcomes", "outcome_slot", "outcome"),
            ("claims", "claim_slot", "claim"),
            ("consents", "consent_slot", "consent"),
            ("authorizations", "grant_slot", "grant"),
            ("conditions", "condition_slot", "condition"),
            ("edges", "edge_slot", "edge"),
        ):
            for index, item in enumerate(draft.get(root, []), start=1):
                old = item.get(slot_key)
                if old:
                    slot_map[str(old)] = f"{prefix}-{index}"

        def replace_slots(value: Any, parent_key: str = "") -> Any:
            if isinstance(value, str):
                if (
                    parent_key.endswith("_slot")
                    or parent_key.endswith("_slots")
                    or parent_key == "slot"
                    or parent_key == "field_evidence"
                ):
                    return slot_map.get(value, value)
                return value
            if isinstance(value, list):
                return [replace_slots(item, parent_key) for item in value]
            if isinstance(value, dict):
                return {
                    key: replace_slots(item, key)
                    for key, item in value.items()
                }
            return value

        draft = replace_slots(draft)
        raw: dict[str, Any] = {}
        for partition, roots in SINGLE_OBSERVATION_PARTITIONS.items():
            raw[partition] = {root: draft[root] for root in roots}
        coverage = {}
        existing = draft.get("collection_coverage", {})
        for name in COLLECTION_COVERAGE_FIELDS:
            if name == "memberships":
                coverage[name] = {
                    "status": "unknown",
                    "reason": "stub has no membership input",
                }
                continue
            decision = existing.get(name)
            coverage[name] = decision or {
                "status": "present" if draft.get(name) else "confirmed_absent",
                "reason": "stub fixture",
            }
        raw.update(
            {
                "collection_coverage": coverage,
                "field_evidence": draft.get("field_evidence", {}),
                "unknown_fields": draft.get("unknown_fields", []),
                "not_applicable_fields": draft.get("not_applicable_fields", []),
            }
        )
        return _trim_to_schema(
            raw,
            schema,
            schema,
        )

    def mark_last_attempt(self, *, status: str, errors: list[str] | None = None) -> None:
        self.attempts[-1]["validation_status"] = status
        if errors:
            self.attempts[-1]["validation_errors"] = errors


def test_single_e2e_runs_one_observation_call_locally() -> None:
    context = _context()
    e2e_context = E2ECaseContext(
        case_id=context.case_id,
        document_id=context.document_id,
        decision_request_id=context.decision_request_id,
        decision_time=context.decision_time,
        evidence_cutoff=context.evidence_cutoff,
        source_known_at=context.source_known_at,
        locale=context.locale,
        truth_records=context.proposition_truth_records,
        documents=context.documents,
        document_sets=context.document_sets,
    )
    observation_adapter = _SingleDraftAdapter()
    result = run_v6_single_case(
        context.source_text,
        e2e_context,
        pass0_adapter=_SingleDraftAdapter(),
        observation_adapter=observation_adapter,
        segmentation_snapshot=_segmentation(),
    )

    assert result.status == "success", result.error_message
    assert result.observation_snapshot is not None
    assert result.feature_evaluation is not None
    assert result.pol2_signal is not None
    assert result.policy_output is not None
    assert len(observation_adapter.attempts) == 1


def test_single_contract_rejects_extra_fields_and_missing_coverage() -> None:
    context = _context()
    e2e_context = E2ECaseContext(
        case_id=context.case_id,
        document_id=context.document_id,
        decision_request_id=context.decision_request_id,
        decision_time=context.decision_time,
        evidence_cutoff=context.evidence_cutoff,
        source_known_at=context.source_known_at,
        locale=context.locale,
        truth_records=context.proposition_truth_records,
        documents=context.documents,
        document_sets=context.document_sets,
    )
    schema = build_single_guided_output_schema(load_observation_guide())
    raw = _SingleDraftAdapter().complete({})
    assert not _validate_single_model_contract(raw, schema, _segmentation())

    with_extra = json.loads(json.dumps(raw))
    with_extra["expected_signal"] = "love2_signal"
    errors = _validate_single_model_contract(
        with_extra, schema, _segmentation()
    )
    assert any("Additional properties" in item for item in errors)

    missing_coverage = json.loads(json.dumps(raw))
    del missing_coverage["collection_coverage"]["claims"]
    errors = _validate_single_model_contract(
        missing_coverage, schema, _segmentation()
    )
    assert any("claims" in item for item in errors)

    evidence = {
        "entity.canonical_label": ["evidence-1"],
    }
    raw["field_evidence"] = evidence
    materialized = _materialize_single_payload(
        raw,
        e2e_context,
        schema,
        _segmentation(),
    )
    assert materialized["field_evidence"] == evidence


def test_program_derives_ownership_and_outcome_edges() -> None:
    payload = {
        "propositions": [
            {
                "proposition_slot": "proposition-1",
                "predicate": "共同拥有",
                "content_polarity": "positive",
                "evidence_slots": ["evidence-1"],
                "arguments": [
                    {
                        "known": [
                            {"slot": "entity-1", "role": "owner"},
                            {"slot": "resource-1", "role": "object"},
                        ]
                    }
                ],
            }
        ],
        "outcomes": [
            {
                "outcome_slot": "outcome-1",
                "source_event_slot": "event-1",
                "effect_direction": "decrease",
                "realized_status": "realized",
                "affected": {
                    "known": [{"slot": "resource-1"}],
                },
                "evidence_slots": ["evidence-1"],
            }
        ],
        "edges": [],
    }

    _synthesize_structural_edges(payload)
    _synthesize_outcome_edges(payload)

    assert any(
        edge["edge_family"] == "ownership"
        and edge["from_ref"]["slot"] == "entity-1"
        and edge["to_ref"]["slot"] == "resource-1"
        for edge in payload["edges"]
    )
    assert any(
        edge["edge_family"] == "effect"
        and edge["from_ref"]["slot"] == "event-1"
        and edge["to_ref"]["slot"] == "resource-1"
        and edge["evidence_slots"] == ["evidence-1"]
        for edge in payload["edges"]
    )


def test_p0_member_and_typed_reference_gates_reject_invalid_shapes() -> None:
    schema = build_single_guided_output_schema(load_observation_guide())
    raw = _SingleDraftAdapter().complete({})

    empty_grantor = json.loads(json.dumps(raw))
    empty_grantor["governance"]["consents"][0]["grantor"] = {
        "known": [],
        "unknown_members": [],
        "closure": "unknown",
        "quantifier": "unknown",
    }
    errors = _validate_single_model_contract(
        empty_grantor, schema, _segmentation()
    )
    assert any("must contain known or unknown members" in item for item in errors)

    wrong_reference = json.loads(json.dumps(raw))
    entity_slot = wrong_reference["sources"]["entities"][0]["entity_slot"]
    wrong_reference["semantics"]["events"][0]["proposition_slot"] = entity_slot
    errors = _validate_single_model_contract(
        wrong_reference, schema, _segmentation()
    )
    assert any("expected ['propositions']" in item for item in errors)

    invalid_baseline = json.loads(json.dumps(raw))
    invalid_baseline["semantics"]["outcomes"] = [
        {
            "outcome_slot": "outcome-baseline-test",
            "source_event_slot": invalid_baseline["semantics"]["events"][0][
                "event_slot"
            ],
            "effect_direction": "unknown",
            "effect_dimensions": [],
            "affected": {
                "known": [],
                "unknown_members": [],
                "closure": "unknown",
                "quantifier": "unknown",
            },
            "baseline_evidence_refs": ["evidence-missing"],
            "realized_status": "unknown",
        }
    ]
    errors = _validate_single_model_contract(
        invalid_baseline, schema, _segmentation()
    )
    assert any("unresolved local slot" in item for item in errors)


def test_output_budget_error_does_not_retry_or_resample() -> None:
    class BudgetAdapter:
        def __init__(self) -> None:
            self.attempts: list[dict[str, Any]] = []

        @property
        def metadata(self):
            return {"provider": "stub"}

        def complete(self, prompt_payload):
            self.attempts.append({"attempt_index": len(self.attempts)})
            return {}

        def mark_last_attempt(self, *, status, errors=()):
            self.attempts[-1]["validation_status"] = status
            self.attempts[-1]["validation_errors"] = list(errors)

    adapter = BudgetAdapter()
    with pytest.raises(ModelRuntimeError) as error:
        complete_with_one_repair(
            adapter,
            {"task": "single_observation"},
            validator=lambda _: ["single_budget:estimated_output_tokens:7000>6000"],
            max_repairs=1,
        )
    assert error.value.code == "E_MODEL_OUTPUT_BUDGET"
    assert len(adapter.attempts) == 1


def test_generic_request_event_uses_specific_proposition_action() -> None:
    payload = {
        "events": [
            {
                "event_slot": "event-1",
                "action_family": "request",
                "action_term": "请求",
                "proposition_slot": "proposition-1",
            }
        ],
        "propositions": [
            {
                "proposition_slot": "proposition-1",
                "predicate": "杀掉",
            }
        ],
    }
    _enrich_event_actions_from_propositions(payload)
    assert payload["events"][0]["action_family"] == "harm"
    assert payload["events"][0]["action_term"] == "杀掉"

