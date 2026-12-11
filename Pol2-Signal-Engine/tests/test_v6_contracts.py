from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from pol2_ir.v6.contracts import (
    AnalysisPacket,
    CaseVerdict,
    ContractRegistry,
    DiscourseRelation,
    DocumentRecord,
    DocumentSet,
    DocumentSummary,
    DerivedDomainViews,
    DomainFactEnvelope,
    DomainViewContainer,
    DomainViewId,
    ErrorCodeRegistry,
    EvaluationScope,
    FactNamespace,
    FactRef,
    FeatureInputFact,
    FeatureInputSourceLayer,
    Mention,
    PermissionScope,
    SegmentationCorrectionRequest,
    SemanticSegmentationSnapshot,
    SemanticSegment,
    SegmentContext,
    SegmentationInput,
    SegmentationWindow,
    SpanRef,
    StatusMapping,
    StructureCorrectionRequest,
    TheorySourceCatalog,
    V6Utterance,
    WindowMergeLedger,
    WindowOverlap,
    _load_yaml,
    canonical_hash,
    load_contract_bundle,
    raw_source_hash,
    validate_evidence_window,
    validate_visible_fact,
    validate_truth_time,
)
from pol2_ir.v6.segmentation_windows import (
    PlannedSegmentationWindow,
    SegmentationWindowPlan,
)


def _dt(hour: int) -> datetime:
    return datetime(2026, 12, 3, hour, tzinfo=timezone.utc)


def test_contract_bundle_loads_and_has_no_unowned_required_fields() -> None:
    bundle = load_contract_bundle()

    assert isinstance(bundle.contract_registry, ContractRegistry)
    assert isinstance(bundle.status_mapping, StatusMapping)
    assert isinstance(bundle.errors, ErrorCodeRegistry)
    assert isinstance(bundle.theory_catalog, TheorySourceCatalog)
    assert bundle.contract_registry.contract_version == "6.0.0"
    for object_name, contract in bundle.contract_registry.object_contracts.items():
        for required in contract.required_fields:
            assert contract.owner_for(required) is not None, (object_name, required)


def test_yaml_loader_rejects_duplicate_keys(tmp_path) -> None:
    duplicate = tmp_path / "duplicate.yaml"
    duplicate.write_text("a: 1\na: 2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate YAML key"):
        _load_yaml(duplicate)


def test_canonical_core_names_and_aliases_are_separated() -> None:
    registry = load_contract_bundle().contract_registry

    assert registry.canonical_names["permission_scope"].canonical_name == "PermissionScope"
    assert registry.canonical_names["evaluation_scope"].canonical_name == "EvaluationScope"
    assert (
        registry.canonical_names["evaluation_scope_id_selector"].canonical_field
        == "evaluation_scope_id_selector"
    )
    assert "scope" in registry.canonical_names["permission_scope"].legacy_aliases
    assert "polarity" in registry.canonical_names["content_polarity"].legacy_aliases
    assert "terminal" in registry.forbidden_machine_fields
    assert "scope_key" in registry.forbidden_machine_fields

    canonical_fields = {
        entry.canonical_field for entry in registry.canonical_names.values()
    }
    assert not canonical_fields.intersection(registry.forbidden_machine_fields)


def test_five_states_review_and_three_coverage_dimensions_are_explicit() -> None:
    bundle = load_contract_bundle()
    status = bundle.status_mapping

    assert set(status.table_outcome_mapping) == {
        "present",
        "not_present",
        "unknown",
        "not_applicable",
        "not_covered",
    }
    not_covered = status.table_outcome_mapping["not_covered"]
    assert not_covered.support_state is None
    assert not_covered.support_generated is False
    assert not_covered.feature_state == "unknown"
    assert not_covered.runtime_coverage == "not_covered"
    assert status.dimensions.review_required.note is not None
    assert set(status.dimensions.support_state.values) == {
        "present", "not_present", "unknown", "not_applicable"
    }
    assert "not_covered" not in status.dimensions.support_state.values

    assert set(type(status.coverage_names).model_fields) == {
        "table_coverage",
        "runtime_coverage",
        "principle_coverage",
    }
    assert set(status.coverage_names.runtime_coverage.values) == {
        "covered",
        "partially_covered",
        "not_covered",
        "not_applicable",
        "unknown",
    }
    assert status.time_gate.truth_rule == (
        "truth_known_at <= evidence_cutoff <= decision_time"
    )
    allowed_review_policies = set(status.review_policies)
    for mapping in status.table_outcome_mapping.values():
        assert mapping.review_required is None or isinstance(mapping.review_required, bool)
        if mapping.review_required is None:
            assert mapping.review_reason_policy_id == status.unknown_review.policy_id
        if mapping.review_policy_id is not None:
            assert mapping.review_policy_id in allowed_review_policies
        if mapping.support_state is None:
            assert mapping.support_generated is False
        else:
            assert mapping.support_generated is True
    for rule in status.same_scope_conflict.rules:
        assert isinstance(rule.review_required, bool)
        if rule.review_policy_id is not None:
            assert rule.review_policy_id in allowed_review_policies
    unknown_mapping = status.table_outcome_mapping["unknown"]
    assert unknown_mapping.review_required is None
    assert unknown_mapping.review_reason_policy_id == status.unknown_review.policy_id
    assert status.unknown_review.decisions["missing_required_fact"].review_required is True
    assert status.unknown_review.decisions["missing_required_fact"].runtime_coverage == (
        "partially_covered"
    )
    assert status.unknown_review.decisions["conflict"].review_required is True
    assert status.unknown_review.decisions["conflict"].runtime_coverage == "unknown"
    assert status.unknown_review.decisions["non_decisive_unknown"].review_required is False
    assert status.unknown_review.decisions["optional_source_missing"].review_required is False


def test_same_scope_all_rows_are_evaluated_and_priority_is_not_semantic() -> None:
    status = load_contract_bundle().status_mapping

    assert status.same_scope_conflict.evaluation == "all_matching_rows_are_evaluated"
    assert status.same_scope_conflict.priority_affects_semantics is False
    assert "terminal_row_short_circuit" in status.forbidden_shortcuts


def test_status_mapping_contains_no_non_machine_placeholder_literals() -> None:
    raw = Path("rules/v6/registry/status_mapping.yaml").read_text(encoding="utf-8")
    for forbidden in (
        "conditional",
        "policy_dependent",
        "partially_covered_or_unknown",
        "support_state: none",
    ):
        assert forbidden not in raw


def test_status_mapping_strict_models_reject_invalid_machine_values() -> None:
    baseline = _load_yaml(Path("rules/v6/registry/status_mapping.yaml"))

    unknown_field = copy.deepcopy(baseline)
    unknown_field["time_gate"]["unexpected_policy"] = True
    with pytest.raises(ValidationError):
        StatusMapping.model_validate(unknown_field)

    invalid_enum = copy.deepcopy(baseline)
    invalid_enum["cross_scope_aggregation"]["modes"]["any_present"]["precedence"][0] = "presentish"
    with pytest.raises(ValidationError):
        StatusMapping.model_validate(invalid_enum)

    invalid_support_dimension = copy.deepcopy(baseline)
    invalid_support_dimension["dimensions"]["support_state"]["values"][0] = "presentish"
    with pytest.raises(ValidationError):
        StatusMapping.model_validate(invalid_support_dimension)

    invalid_bool = copy.deepcopy(baseline)
    invalid_bool["table_outcome_mapping"]["unknown"]["review_required"] = "false"
    with pytest.raises(ValidationError):
        StatusMapping.model_validate(invalid_bool)

    invalid_view = copy.deepcopy(baseline)
    invalid_view["view_status"]["values"].append("partialish")
    with pytest.raises(ValidationError):
        StatusMapping.model_validate(invalid_view)

    invalid_condition = copy.deepcopy(baseline)
    invalid_condition["same_scope_conflict"]["rules"][0]["condition"] = "mystery"
    with pytest.raises(ValidationError):
        StatusMapping.model_validate(invalid_condition)

    unknown_mode = copy.deepcopy(baseline)
    unknown_mode["cross_scope_aggregation"]["modes"]["majority_vote"] = {
        "precedence": ["present"],
        "empty_set": "not_applicable",
    }
    with pytest.raises(ValidationError):
        StatusMapping.model_validate(unknown_mode)


def test_fact_ref_rejects_unknown_namespace_and_requires_typed_fields() -> None:
    ref = FactRef(
        fact_namespace=FactNamespace.SEGMENTATION,
        fact_id="seg-1",
        object_ref="snapshot/seg-1",
        schema_version="v1",
    )
    assert ref.fact_namespace == "segmentation"

    with pytest.raises(ValidationError):
        FactRef.model_validate(
            {
                "fact_namespace": "untyped_scope",
                "fact_id": "x",
                "object_ref": "x",
                "schema_version": "v1",
            }
        )


def test_fact_namespace_and_feature_source_layer_are_distinct_enums() -> None:
    registry = load_contract_bundle().contract_registry

    assert set(registry.fact_ref_namespaces) == {
        "shared",
        "segmentation",
        "derived",
        "domain_view",
        "feature_support",
        "feature_outcome",
        "proof",
        "evidence",
    }
    assert "auxiliary_derivation" not in registry.fact_ref_namespaces
    assert set(registry.feature_input_source_layers.values) == {
        "shared",
        "derived",
        "domain_view",
        "auxiliary_derivation",
        "feature_outcome",
    }
    assert registry.feature_input_source_layers.fact_ref_namespace_map[
        "auxiliary_derivation"
    ] == "derived"
    assert "fact_namespace" in registry.object_contracts["fact_ref"].required_fields
    assert "source_layer" not in registry.object_contracts["fact_ref"].required_fields
    assert (
        "source_layer"
        in registry.object_contracts["feature_input_fact"].required_fields
    )
    assert (
        "fact_namespace"
        not in registry.object_contracts["feature_input_fact"].required_fields
    )

    fact = FeatureInputFact(
        fact_id="F-AUX-DEFENSE",
        selector="auxiliary.defense_exception_status",
        source_layer=FeatureInputSourceLayer.AUXILIARY_DERIVATION,
        type="enum",
        cardinality="zero_or_one",
        quantifier="exists",
        required=False,
        missing_policy="unknown",
        conflict_policy="to_unknown",
        evidence_threshold="source-backed",
        known_at_gate="evidence_cutoff",
        source_object_refs=[],
        allowed_values=None,
    )
    assert fact.fact_namespace(
        registry.feature_input_source_layers.fact_ref_namespace_map
    ) == "derived"

    with pytest.raises(ValidationError):
        FeatureInputFact.model_validate(
            {
                "fact_id": "F-BAD",
                "selector": "x",
                "source_layer": "shared",
                "fact_namespace": "shared",
                "type": "string",
                "cardinality": "one",
                "quantifier": "exists",
                "required": True,
                "missing_policy": "unknown",
                "conflict_policy": "to_unknown",
                "evidence_threshold": "source-backed",
                "known_at_gate": "evidence_cutoff",
                "source_object_refs": [],
                "allowed_values": None,
            }
        )

    with pytest.raises(ValidationError):
        FeatureInputFact.model_validate(
            {
                "fact_id": "F-COUNT",
                "selector": "shared.items[*]",
                "source_layer": "shared",
                "type": "object_ref",
                "cardinality": "zero_or_more",
                "quantifier": "count_ge",
                "required": True,
                "missing_policy": "unknown",
                "conflict_policy": "to_unknown",
                "evidence_threshold": "source-backed",
                "known_at_gate": "evidence_cutoff",
                "source_object_refs": [],
                "allowed_values": None,
                "selection_predicate": {"op": "eq", "fact": "event.kind", "value": "x"},
                "count_threshold": -1,
            }
        )

    with pytest.raises(ValidationError):
        FactRef.model_validate(
            {
                "fact_namespace": "shared",
                "fact_id": "",
                "object_ref": "x",
                "schema_version": "v1",
            }
        )


def test_evaluation_scope_requires_document_set_identity() -> None:
    scope = EvaluationScope(
        evaluation_scope_kind="document_set",
        evaluation_scope_id="ds-1",
        case_id="case-1",
        document_ids=["doc-1", "doc-2"],
        document_set_id="ds-1",
    )
    assert scope.document_set_id == "ds-1"

    with pytest.raises(ValidationError):
        EvaluationScope(
            evaluation_scope_kind="document_set",
            evaluation_scope_id="ds-1",
            case_id="case-1",
            document_ids=["doc-1"],
        )

    claim_scope = EvaluationScope(
        evaluation_scope_kind="claim",
        evaluation_scope_id="claim-1",
        case_id="case-1",
        document_ids=[],
    )
    event_scope = EvaluationScope(
        evaluation_scope_kind="event",
        evaluation_scope_id="event-1",
        case_id="case-1",
        document_ids=[],
    )
    assert claim_scope.document_set_id is None
    assert event_scope.document_set_id is None


def test_feature_input_expression_ast_and_count_threshold_rules() -> None:
    base = {
        "fact_id": "F-EXPR",
        "selector": "shared.items[*]",
        "source_layer": "shared",
        "type": "object_ref",
        "cardinality": "zero_or_more",
        "required": True,
        "missing_policy": "unknown",
        "conflict_policy": "to_unknown",
        "evidence_threshold": "source-backed",
        "known_at_gate": "evidence_cutoff",
        "source_object_refs": [],
        "allowed_values": None,
    }
    count_base = {**base, "cardinality": "one_or_more"}
    valid = FeatureInputFact.model_validate(
        {
            **count_base,
            "quantifier": "count_ge",
            "count_threshold": 2,
            "selection_predicate": {
                "op": "and",
                "args": [
                    {"op": "eq", "fact": "event.kind", "value": "action"},
                    {"op": "exists", "fact": "event.outcome_refs"},
                ],
            },
        }
    )
    assert valid.count_threshold == 2
    assert valid.selection_predicate.op == "and"

    with pytest.raises(ValidationError):
        FeatureInputFact.model_validate({**count_base, "quantifier": "count_ge"})

    with pytest.raises(ValidationError):
        FeatureInputFact.model_validate(
            {**base, "quantifier": "count_ge", "count_threshold": 2}
        )

    with pytest.raises(ValidationError):
        FeatureInputFact.model_validate({**base, "quantifier": "exists", "count_threshold": 2})

    with pytest.raises(ValidationError):
        FeatureInputFact.model_validate(
            {
                **base,
                "quantifier": "exists",
                "selection_predicate": {"not_an_ast_field": "x"},
            }
        )


def test_document_summary_fields_match_design_contract() -> None:
    registry = load_contract_bundle().contract_registry
    expected = {
        "document_id",
        "document_set_id",
        "case_refs",
        "case_verdicts",
        "feature_evaluation_bundle_refs",
        "case_proof_refs",
        "relation_summaries",
        "verdict",
        "reason_codes",
        "reason_refs",
        "decision_time",
        "evidence_cutoff",
        "versions",
        "summary_fingerprint",
    }
    contract = registry.object_contracts["document_summary"]
    assert set(contract.required_fields) == expected
    assert set(DocumentSummary.model_fields) == expected
    assert all(DocumentSummary.model_fields[name].is_required() for name in expected)

    case_verdict_contract = registry.object_contracts["case_verdict"]
    expected_case_verdict = {
        "case_ref",
        "feature_case_outcome_refs",
        "verdict",
        "reason_codes",
        "reason_refs",
        "feature_evaluation_bundle_ref",
        "feature_case_proof_ref",
    }
    assert set(case_verdict_contract.required_fields) == expected_case_verdict
    assert set(CaseVerdict.model_fields) == expected_case_verdict


def test_domain_view_contracts_enforce_nine_typed_containers_and_fact_resolution() -> None:
    registry = load_contract_bundle().contract_registry
    assert set(registry.enum_values("domain_view_id")) == {view_id.value for view_id in DomainViewId}
    assert set(DomainViewId) == {
        DomainViewId.RELATIONSHIPS,
        DomainViewId.HARM_RIGHTS,
        DomainViewId.INFLUENCES,
        DomainViewId.GOVERNANCE,
        DomainViewId.AI_ROLES,
        DomainViewId.PRODUCTIONS,
        DomainViewId.ECOLOGIES,
        DomainViewId.REPAIRS,
        DomainViewId.POSITIVE_CONNECTIONS,
    }
    for object_name, model in {
        "domain_fact_envelope": DomainFactEnvelope,
        "domain_view_container": DomainViewContainer,
        "derived_domain_views": DerivedDomainViews,
    }.items():
        contract = registry.object_contracts[object_name]
        assert set(contract.required_fields) == set(model.model_fields)

    def fact(view_id: DomainViewId, fact_id: str = "fact-1") -> DomainFactEnvelope:
        return DomainFactEnvelope(
            fact_id=fact_id,
            view_id=view_id,
            view_status="complete",
            fact_fingerprint=canonical_hash({"fact_id": fact_id, "view_id": view_id}),
            source_object_refs=[],
            first_visible_at=_dt(1),
            closed_at=_dt(2),
            known_at=_dt(1),
                effective_at=None,
            payload={"kind": "test"},
            evidence_refs=[],
            field_evidence={},
            confidence=1.0,
        )

    def container(
        view_id: DomainViewId,
        facts: list[DomainFactEnvelope] | None = None,
    ) -> DomainViewContainer:
        return DomainViewContainer(
            view_id=view_id,
            view_status="complete",
            first_visible_at=_dt(1),
            closed_at=_dt(2),
            known_at=_dt(1),
            source_object_refs=[],
            facts=facts or [],
            unknown_refs=[],
            evidence_refs=[],
            projection_fingerprint=canonical_hash({"view_id": view_id}),
        )

    views = DerivedDomainViews(
        **{
            view_id.value: container(
                view_id,
                [fact(view_id)] if view_id == DomainViewId.GOVERNANCE else [],
            )
            for view_id in DomainViewId
        }
    )
    assert views.governance.view_id == DomainViewId.GOVERNANCE.value
    assert views.governance.facts[0].view_id == DomainViewId.GOVERNANCE.value

    with pytest.raises(ValidationError):
        DerivedDomainViews(
            **{
                view_id.value: container(
                    view_id,
                    [fact(DomainViewId.GOVERNANCE)]
                    if view_id == DomainViewId.RELATIONSHIPS
                    else [],
                )
                for view_id in DomainViewId
            }
        )

    duplicate_fact_id = {
        view_id.value: container(
            view_id,
            [fact(view_id, "shared-fact-id")]
            if view_id in {DomainViewId.GOVERNANCE, DomainViewId.HARM_RIGHTS}
            else [],
        )
        for view_id in DomainViewId
    }
    with pytest.raises(ValidationError, match="duplicate domain fact ID"):
        DerivedDomainViews(**duplicate_fact_id)

    with pytest.raises(ValidationError):
        DomainFactEnvelope.model_validate(
            {
                **fact(DomainViewId.GOVERNANCE).model_dump(mode="json"),
                "view_id": "not_a_registered_view",
            }
        )


def test_segmentation_enums_and_prior_context_hash_are_frozen_in_schema() -> None:
    registry = load_contract_bundle().contract_registry
    schema = json.loads(
        Path("rules/schemas/v6/semantic_segmentation.schema.json").read_text(encoding="utf-8")
    )
    enum_defs = {
        "frame": "frame_kind",
        "presentation_mode": "presentation_mode",
        "assertion_status": "assertion_status",
        "speaker_resolution": "speaker_resolution",
        "addressee_resolution": "addressee_resolution",
        "discourse_relation_type": "discourse_relation_type",
        "discourse_cue_type": "discourse_cue_type",
        "discourse_direction": "discourse_direction",
        "discourse_role_type": "discourse_role_type",
        "mention_kind": "mention_kind",
        "block_kind": "segmentation_block_kind",
        "audience_scope": "audience_scope",
    }
    for registry_name, definition_name in enum_defs.items():
        assert set(schema["$defs"][definition_name]["enum"]) == set(
            registry.enum_values(registry_name)
        )
    prior = schema["$defs"]["prior_context_manifest"]["properties"]["span_sha256"]
    assert prior["pattern"] == "^[0-9a-f]{64}$"


def test_observation_contract_enums_share_one_closed_definition() -> None:
    from pol2_ir.v6.contracts import (
        AssertionStatus,
        PresentationMode,
        SpeakerEndorsement,
    )
    from pol2_ir.v6.observation_contracts import (
        AttemptStatus,
        CanonicalActionFamily,
        CompletionStatus,
        ConsequenceKind,
        ContentPolarity,
        EdgeFamily,
        EdgeRealizationStatus,
        EffectDirection,
        Modality,
        NegationScope,
        OccurrenceAssertion,
        OutcomeRealizedStatus,
    )

    enum_definitions = {
        "modality": Modality,
        "content_polarity": ContentPolarity,
        "negation_scope": NegationScope,
        "presentation_mode": PresentationMode,
        "assertion_status": AssertionStatus,
        "canonical_action_family": CanonicalActionFamily,
        "occurrence_assertion": OccurrenceAssertion,
        "attempt_status": AttemptStatus,
        "completion_status": CompletionStatus,
        "speaker_endorsement": SpeakerEndorsement,
        "effect_direction": EffectDirection,
        "outcome_realized_status": OutcomeRealizedStatus,
        "edge_family": EdgeFamily,
        "consequence_kind": ConsequenceKind,
        "edge_realization_status": EdgeRealizationStatus,
    }

    for schema_name in (
        "observation_pass1.schema.json",
        "observation_snapshot.schema.json",
    ):
        schema = json.loads(
            (Path("rules/schemas/v6") / schema_name).read_text(encoding="utf-8")
        )
        for definition_name, enum_type in enum_definitions.items():
            assert set(schema["$defs"][definition_name]["enum"]) == {
                member.value for member in enum_type
            }

    modality_values = {
        value
        for value in json.loads(
            Path("rules/schemas/v6/observation_pass1.schema.json").read_text(
                encoding="utf-8"
            )
        )["$defs"]["modality"]["enum"]
    }
    assert modality_values == {
        "actual",
        "possible",
        "necessary",
        "permitted",
        "obligatory",
        "intended",
        "predicted",
        "hypothetical",
        "unknown",
    }
    assert modality_values.isdisjoint(
        {"requested", "asserted", "permission", "habitual"}
    )


def test_fact_dictionary_enum_values_match_observation_contract_enums() -> None:
    from pol2_ir.v6.contracts import AssertionStatus, PresentationMode, SpeakerEndorsement
    from pol2_ir.v6.fact_dictionary import load_fact_dictionary
    from pol2_ir.v6.observation_contracts import (
        AttemptStatus,
        CanonicalActionFamily,
        CompletionStatus,
        ConsequenceKind,
        ContentPolarity,
        EdgeFamily,
        EdgeRealizationStatus,
        EffectDirection,
        Modality,
        NegationScope,
        OccurrenceAssertion,
        OutcomeRealizedStatus,
    )

    entries = {entry.fact_id: entry for entry in load_fact_dictionary().entries}
    expected = {
        "shared.proposition.content_polarity": ContentPolarity,
        "shared.proposition.negation_scope": NegationScope,
        "shared.proposition.modality": Modality,
        "shared.proposition.presentation_mode": PresentationMode,
        "shared.proposition.assertion_status": AssertionStatus,
        "shared.event.action_family": CanonicalActionFamily,
        "shared.event.occurrence_assertion": OccurrenceAssertion,
        "shared.event.attempt_status": AttemptStatus,
        "shared.event.completion_status": CompletionStatus,
        "shared.event.assertion_status": AssertionStatus,
        "shared.event.speaker_endorsement": SpeakerEndorsement,
        "shared.outcome.effect_direction": EffectDirection,
        "shared.outcome.realized_status": OutcomeRealizedStatus,
        "shared.edge.edge_family": EdgeFamily,
        "shared.edge.consequence_kind": ConsequenceKind,
        "shared.edge.realization_status": EdgeRealizationStatus,
    }

    for fact_id, enum_type in expected.items():
        entry = entries[fact_id]
        assert entry.allowed_values is not None
        assert set(entry.allowed_values) == {member.value for member in enum_type}


def test_window_planner_models_match_registry_and_artifact() -> None:
    bundle = load_contract_bundle()
    registry = bundle.contract_registry
    for object_name, model in {
        "planned_segmentation_window": PlannedSegmentationWindow,
        "segmentation_window_plan": SegmentationWindowPlan,
    }.items():
        contract = registry.object_contracts[object_name]
        assert set(contract.required_fields) == set(model.model_fields)
    plan_artifact = next(
        item
        for item in bundle.artifacts.artifacts
        if item.artifact_id == "SEGMENTATION-WINDOW-PLAN"
    )
    assert plan_artifact.status == "defined"
    assert Path(plan_artifact.artifact_path).exists()
    plan_schema = json.loads(Path(plan_artifact.artifact_path).read_text(encoding="utf-8"))
    assert set(plan_schema["$defs"]["segmentation_window_plan"]["required"]) == set(
        registry.object_contracts["segmentation_window_plan"].required_fields
    )
    assert set(
        plan_schema["$defs"]["planned_segmentation_window"]["required"]
    ) == set(
        registry.object_contracts["planned_segmentation_window"].required_fields
    )
    assert set(
        plan_schema["$defs"]["segmentation_window_plan"]["properties"][
            "global_offset_basis"
        ]["enum"]
    ) == set(registry.enum_values("window_offset_basis"))
    assert set(
        plan_schema["$defs"]["segmentation_window_plan"]["properties"]["status"][
            "enum"
        ]
    ) == set(registry.enum_values("segmentation_window_plan_status"))


def test_g1a_objects_and_pydantic_requiredness_match_registry() -> None:
    registry = load_contract_bundle().contract_registry
    expected_objects = {
        "semantic_segmentation_snapshot",
        "segmentation_input",
        "segmentation_window",
        "window_overlap",
        "window_merge_ledger",
        "segmentation_window_plan",
        "utterance",
        "semantic_segment",
        "segment_context",
        "discourse_relation",
        "mention",
        "document",
        "document_set",
        "analysis_packet",
        "segmentation_correction_request",
        "structure_correction_request",
    }
    assert expected_objects.issubset(registry.object_contracts)
    expected_required = {
        "semantic_segmentation_snapshot": {
            "segmentation_id", "status", "case_id", "document_id",
            "decision_request_id", "decision_time", "evidence_cutoff", "source_sha256",
                "segments", "contexts", "utterances", "discourse_relations", "mentions",
                "window_merge_ledger", "coverage",
            "review_flags", "excluded_future_refs", "first_visible_at", "closed_at",
            "known_at", "segmentation_fingerprint",
        },
        "segmentation_input": {
            "contract_version", "segmentation_request_id", "window_id", "window_start",
                "window_end", "window_source_sha256", "overlap_prior_window_ids", "global_offset_basis",
            "case_id", "document_id", "decision_request_id", "decision_time",
            "evidence_cutoff", "source_text", "offset_basis", "source_sha256",
            "source_known_at", "locale", "boundary_hints", "context_hints",
            "prior_context_manifest",
        },
            "segmentation_window": {"window_id", "start", "end", "source_sha256", "overlap_prior_window_ids"},
        "window_overlap": {"previous_window_id", "next_window_id", "start", "end"},
        "window_merge_ledger": {
                "window_id", "global_start", "global_end", "source_sha256",
                "overlap_prior_window_ids", "accepted_segment_ids",
                "duplicate_segment_ids", "conflict_object_ids", "review_flags", "status",
        },
        "utterance": {
            "utterance_id", "segment_id", "context_id", "source_span_ids",
            "speaker_entity_ref", "addressee_entity_refs", "utterance_kind",
            "parent_utterance_id", "presentation_mode", "reported_content_span_ids",
            "frame", "frame_parent_context_ref", "assertion_status",
            "speaker_endorsement", "first_visible_at", "closed_at", "known_at",
            "evidence_refs",
        },
        "semantic_segment": {
            "segment_id", "case_id", "document_id", "ordinal", "source_span_id",
            "source_span", "span_sha256", "block_kind", "discourse_roles",
            "analysis_group_id", "context_id", "utterance_ids", "first_visible_at",
            "closed_at", "known_at", "evidence_refs",
        },
        "segment_context": {
            "context_id", "parent_context_id", "covers_segment_ids", "anchor_span_refs",
            "frame", "frame_basis", "presentation_mode", "assertion_status",
            "audience_scope", "first_visible_at", "closed_at", "known_at", "evidence_refs",
        },
        "discourse_relation": {
            "relation_id", "from_fact_ref", "to_fact_ref", "relation_type", "direction",
            "cue_type", "relation_scope_span_refs", "first_visible_at", "closed_at",
            "known_at", "evidence_refs",
        },
        "mention": {
                    "mention_id", "segment_id", "source_span", "label", "kind_hint",
                "field_evidence",
        },
        "document": {
            "document_id", "document_kind", "utterance_ids", "input_source_refs",
            "metadata", "known_at", "provenance",
        },
        "document_set": {
            "document_set_id", "document_ids", "purpose", "member_scope",
            "membership_evidence_refs", "external_baseline_refs", "first_visible_at",
            "closed_at", "known_at", "evidence_refs", "provenance",
        },
        "analysis_packet": {
            "target_segment_refs", "discourse_relation_refs", "context_chain",
            "antecedent_segment_refs", "source_spans", "context_only_segment_refs",
        },
        "segmentation_correction_request": {
            "request_id", "requested_segment_refs", "proposed_relation_type",
            "evidence_span_refs", "reason",
        },
        "structure_correction_request": {
            "request_id", "error_object_refs", "proposed_correction",
            "evidence_refs", "reason", "required_recompute_stages",
            "affected_snapshot_refs",
        },
    }
    expected_optional = {
        "semantic_segmentation_snapshot": {
            "schema_version", "prompt_version", "prompt_sha256", "model_profile",
            "input_sha256", "raw_model_output_sha256", "normalized_output_sha256",
                "created_at", "provenance",
        },
        "segmentation_input": set(),
        "segmentation_window": set(),
        "window_overlap": set(),
        "window_merge_ledger": set(),
        "utterance": {
            "speaker_mention_slot", "addressee_mention_slots", "parent_utterance_slot",
            "reported_content_span_refs", "evidence_slots", "field_evidence",
            "confidence", "unknown_refs",
        },
        "semantic_segment": {
            "segment_slot", "context_slot", "utterance_slots", "field_evidence",
            "confidence", "unknown_refs",
        },
        "segment_context": {
            "context_slot", "parent_context_slot", "covers_segment_slots",
            "field_evidence", "confidence", "unknown_refs",
        },
        "discourse_relation": {
            "discourse_relation_slot", "from_ref", "to_ref", "field_evidence",
            "confidence", "unknown_refs",
        },
        "mention": set(),
        "document": set(),
        "document_set": set(),
        "analysis_packet": set(),
        "segmentation_correction_request": set(),
        "structure_correction_request": set(),
    }
    models = {
        "semantic_segmentation_snapshot": SemanticSegmentationSnapshot,
        "segmentation_input": SegmentationInput,
        "segmentation_window": SegmentationWindow,
        "window_overlap": WindowOverlap,
        "window_merge_ledger": WindowMergeLedger,
        "utterance": V6Utterance,
        "semantic_segment": SemanticSegment,
        "segment_context": SegmentContext,
        "discourse_relation": DiscourseRelation,
        "mention": Mention,
        "document": DocumentRecord,
        "document_set": DocumentSet,
        "analysis_packet": AnalysisPacket,
        "segmentation_correction_request": SegmentationCorrectionRequest,
        "structure_correction_request": StructureCorrectionRequest,
    }
    for object_name, model in models.items():
        contract = registry.object_contracts[object_name]
        assert set(contract.required_fields) == expected_required[object_name]
        assert set(contract.optional_fields) == expected_optional[object_name]
        assert set(model.model_fields) == contract.all_fields
        for field_name in contract.required_fields:
            assert model.model_fields[field_name].is_required(), (object_name, field_name)
        for field_name in contract.optional_fields:
            assert not model.model_fields[field_name].is_required(), (object_name, field_name)
    snapshot_contract = registry.object_contracts["semantic_segmentation_snapshot"]
    assert snapshot_contract.owner_for("schema_version") == "program"
    scope_contract = registry.object_contracts["evaluation_scope"]
    assert scope_contract.owner_for("document_set_id") == "program"


def test_core_pydantic_models_match_registry_requiredness() -> None:
    registry = load_contract_bundle().contract_registry
    models = {
        "fact_ref": FactRef,
        "feature_input_fact": FeatureInputFact,
        "permission_scope": PermissionScope,
        "evaluation_scope": EvaluationScope,
        "document_summary": DocumentSummary,
        "span_ref": SpanRef,
    }
    for object_name, model in models.items():
        contract = registry.object_contracts[object_name]
        assert set(model.model_fields) == contract.all_fields
        for field_name in contract.required_fields:
            assert model.model_fields[field_name].is_required(), (object_name, field_name)
        for field_name in contract.optional_fields:
            assert not model.model_fields[field_name].is_required(), (object_name, field_name)


def test_scope_manifest_and_proof_ownership_skeletons_exist() -> None:
    registry = load_contract_bundle().contract_registry
    for object_name in (
        "scope_evidence_manifest",
        "feature_proof",
        "feature_case_proof",
    ):
        contract = registry.object_contracts[object_name]
        assert contract.required_fields
        assert all(contract.owner_for(field) == "program" for field in contract.required_fields)


def test_contract_artifact_registry_covers_g1a_through_g6_objects() -> None:
    artifacts = load_contract_bundle().artifacts
    ids = [item.artifact_id for item in artifacts.artifacts]
    objects = {item.design_object for item in artifacts.artifacts}
    assert len(ids) == len(set(ids))
    assert {
        "segmentation_input",
        "window_merge_ledger",
        "semantic_segmentation_snapshot",
        "semantic_segment",
        "segment_context",
        "discourse_relation",
        "utterance",
        "mention",
        "analysis_packet",
        "segmentation_correction_request",
        "structure_correction_request",
        "observation_pass1",
        "observation_pass2",
        "observation_snapshot",
        "derived_domain_views",
        "domain_view_container",
        "domain_fact_envelope",
        "feature_manifest",
        "decision_table",
        "feature_proof",
        "feature_case_proof",
        "coverage",
        "document_summary",
        "case_verdict",
    }.issubset(objects)
    assert {"G1A", "G2A", "G2B", "G3A", "G3B", "G4", "G5", "G6"}.issubset(
        {item.generation_stage for item in artifacts.artifacts}
        | {item.acceptance_gate for item in artifacts.artifacts}
    )
    for item in artifacts.artifacts:
        assert item.artifact_path
        assert item.nested_path
        if item.generation_stage == "G0":
            assert item.status == "defined"
            assert Path(item.artifact_path).exists()
        if item.status == "defined" and item.artifact_kind == "json_schema":
            schema = json.loads(Path(item.artifact_path).read_text(encoding="utf-8"))
            resolved = schema
            for part in item.nested_path.split("/"):
                if part in {"", "$"}:
                    continue
                resolved = resolved[part]
            assert resolved is not None, (item.artifact_id, item.nested_path)

    type_registry_schema = json.loads(
        Path("rules/schemas/v6/type_registry.schema.json").read_text(encoding="utf-8")
    )
    assert type_registry_schema["$id"] == "pol2-v6-type-registry-v1"
    assert type_registry_schema["additionalProperties"] is False


def test_time_gate_enforces_cutoff_and_visibility() -> None:
    validate_evidence_window(evidence_cutoff=_dt(1), decision_time=_dt(2))
    validate_evidence_window(evidence_cutoff=_dt(2), decision_time=_dt(2))
    with pytest.raises(ValueError):
        validate_evidence_window(evidence_cutoff=_dt(3), decision_time=_dt(2))

    validate_visible_fact(known_at=_dt(1), evidence_cutoff=_dt(2))
    with pytest.raises(ValueError):
        validate_visible_fact(known_at=_dt(3), evidence_cutoff=_dt(2))

    validate_truth_time(
        truth_known_at=_dt(1),
        evidence_cutoff=_dt(2),
        decision_time=_dt(3),
        truth_evaluated_at=_dt(3),
    )
    with pytest.raises(ValueError):
        validate_truth_time(
            truth_known_at=_dt(3),
            evidence_cutoff=_dt(2),
            decision_time=_dt(3),
        )


def test_error_codes_are_unique_and_cover_required_categories() -> None:
    bundle = load_contract_bundle()
    errors = bundle.errors
    required = {
        "schema",
        "reference",
        "enum",
        "time",
        "evidence",
        "canonical_id",
        "segmentation",
        "projection",
        "registry",
        "rule",
        "proof",
        "coverage",
        "review",
        "fingerprint",
    }
    assert set(errors.codes) == required
    flattened = [code for values in errors.codes.values() for code in values]
    assert len(flattened) == len(set(flattened))
    assert set(errors.default_dispositions["values"]) == set(
        bundle.contract_registry.enum_values("disposition")
    )
    assert set(errors.severities["values"]) == set(
        bundle.contract_registry.enum_values("severity")
    )


def test_initial_theory_catalog_never_fabricates_quotes() -> None:
    catalog = load_contract_bundle().theory_catalog

    assert len(catalog.anchors) == 16
    assert len({item.source_id for item in catalog.anchors}) == 16
    for anchor in catalog.anchors:
        if anchor.status == "pending_quote_verification":
            assert anchor.quote is None
            assert anchor.quote_sha256 is None
        else:
            assert anchor.status == "verified"
            assert anchor.quote
            assert anchor.quote_sha256 == hashlib.sha256(
                anchor.quote.encode("utf-8")
            ).hexdigest()
    assert catalog.not_assessable[0]["source_id"] == "POL2-TRUST"


def test_canonical_hash_is_stable_and_key_order_independent() -> None:
    left = {"b": [2, 1], "a": "值"}
    right = {"a": "值", "b": [2, 1]}
    assert canonical_hash(left) == canonical_hash(right)
    assert canonical_hash(left) != canonical_hash({"b": [1, 2], "a": "值"})


def test_canonical_hash_normalizes_unicode_but_raw_source_hash_does_not() -> None:
    nfc = "café"
    nfd = "cafe\u0301"
    assert nfc != nfd
    assert canonical_hash({"text": nfc, "nested": [nfd]}) == canonical_hash(
        {"text": nfd, "nested": [nfc]}
    )
    assert raw_source_hash(nfc) != raw_source_hash(nfd)


def test_canonical_hash_rejects_nfc_key_collision() -> None:
    with pytest.raises(ValueError, match="duplicate key"):
        canonical_hash({"é": 1, "e\u0301": 2})


def test_canonical_hash_rejects_reserved_number_key() -> None:
    with pytest.raises(ValueError, match="reserved canonical key"):
        canonical_hash({"nested": [{"$number": "1.25"}]})


def test_canonical_hash_has_stable_cross_implementation_number_format() -> None:
    payload = {
        "s": "cafe\u0301",
        "values": [1e-7, -0.0, 2.0],
        "x": 1.25,
    }
    assert canonical_hash(payload) == (
        "fe08f8edd48d61e52f901e9509353fd7544c1c4f76ff9dec20c4e69abf496e2b"
    )
    assert canonical_hash({"x": 1.25}) == canonical_hash({"x": Decimal("1.2500")})


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), float("-inf")])
def test_canonical_hash_rejects_non_finite_values(bad: float) -> None:
    with pytest.raises(ValueError, match="NaN and Infinity"):
        canonical_hash({"value": bad})
