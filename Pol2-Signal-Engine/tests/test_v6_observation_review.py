from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from pol2_ir.v6.contracts import (
    AnalysisPacket as ContractAnalysisPacket,
    DiscourseRelation,
    FactRef,
    SpanRef,
    raw_span_hash,
)
from pol2_ir.v6.observation_review import (
    AnalysisContext,
    AnalysisPacket,
    CorrectionReason,
    CorrectionRequest,
    CoverageInput,
    CoverageResult,
    FieldEvidenceBinding,
    NotApplicableField,
    NotApplicableReason,
    ReviewItem,
    ReviewGateState,
    ReviewSeverity,
    ReviewStage,
    ReviewStatus,
    RuntimeCoverage,
    SegmentationCorrectionRequest,
    StructureCorrectionRequest,
    UnknownField,
    UnknownReason,
    aggregate_review_state,
    build_analysis_context,
    build_analysis_packet,
    complete_segmentation_correction_plan,
    prepare_segmentation_correction,
    validate_field_evidence,
)
from tests.test_v6_observation_schema import SOURCE_KNOWN, _segmentation


NOW = datetime(2026, 12, 4, 10, 0, tzinfo=timezone.utc)


def test_unknown_field_accepts_reference_reason_without_evidence_for_review() -> None:
    item = UnknownField(
        path="event.event_1.resource_refs",
        reason=UnknownReason.UNRESOLVED_REFERENCE,
    )
    assert item.review_required is True
    assert item.evidence_refs == []

    missing = UnknownField(
        path="event.event_1.completion_status",
        reason=UnknownReason.NOT_MENTIONED,
    )
    assert missing.evidence_refs == []


def test_unknown_field_cannot_disable_program_review() -> None:
    item = UnknownField.model_validate(
        {
            "path": "event.event_1.occurrence_assertion",
            "reason": UnknownReason.EVIDENCE_MISSING,
            "review_required": False,
        }
    )
    assert item.review_required is True


def test_not_applicable_field_is_separate_from_unknown() -> None:
    field = NotApplicableField(
        path="harm_rights.harm_fact_1",
        reason=NotApplicableReason.DOMAIN_IRRELEVANT,
    )
    assert field.reason == NotApplicableReason.DOMAIN_IRRELEVANT
    assert not isinstance(field, UnknownField)


def test_field_evidence_paths_are_rewritten_and_validated() -> None:
    bindings = [
        FieldEvidenceBinding(object_path="claim.claim_1.purpose_disclosure", evidence_ids=["ev-2", "ev-1"]),
        FieldEvidenceBinding(object_path="event.event_1.outcome_refs", evidence_ids=["ev-1"]),
    ]
    result = validate_field_evidence(
        bindings, available_evidence_ids={"ev-1", "ev-2"}
    )
    assert result == {
        "claim.claim_1.purpose_disclosure": ["ev-1", "ev-2"],
        "event.event_1.outcome_refs": ["ev-1"],
    }
    with pytest.raises(ValueError, match="unknown evidence ids"):
        validate_field_evidence(
            [FieldEvidenceBinding(object_path="claim.claim_1", evidence_ids=["ev-x"])],
            available_evidence_ids={"ev-1"},
        )
    with pytest.raises(ValueError, match="duplicate field evidence path"):
        validate_field_evidence(
            [*bindings, bindings[0]], available_evidence_ids={"ev-1", "ev-2"}
        )


def test_analysis_packet_rejects_target_context_overlap() -> None:
    packet = AnalysisPacket(
        target_segment_refs=["seg-1"],
        context_only_segment_refs=["seg-0"],
    )
    assert packet.target_segment_refs == ["seg-1"]
    with pytest.raises(ValueError, match="disjoint"):
        AnalysisPacket(
            target_segment_refs=["seg-1"],
            context_only_segment_refs=["seg-1"],
        )


def test_analysis_context_resolves_antecedent_relation_endpoints_and_parent_segment() -> None:
    base = _segmentation()
    first_segment = base.segments[0]
    source_text = first_segment.source_span.excerpt
    second_span = SpanRef(
        span_id="span-s2",
        document_id=first_segment.source_span.document_id,
        start=3,
        end=len(source_text),
        excerpt=source_text[3:],
        text_sha256=raw_span_hash(source_text[3:]),
    )
    second_context = base.contexts[0].model_copy(
        update={
            "context_id": "ctx-2",
            "parent_context_id": "ctx-1",
            "covers_segment_ids": ["seg-2"],
            "anchor_span_refs": [second_span.span_id],
        }
    )
    second_utterance = base.utterances[0].model_copy(
        update={
            "utterance_id": "utt-2",
            "segment_id": "seg-2",
            "context_id": "ctx-2",
            "source_span_ids": [second_span.span_id],
            "parent_utterance_id": "utt-1",
        }
    )
    second_segment = first_segment.model_copy(
        update={
            "segment_id": "seg-2",
            "segment_slot": "seg-2",
            "ordinal": 1,
            "source_span_id": second_span.span_id,
            "source_span": second_span,
            "span_sha256": second_span.text_sha256,
            "context_id": "ctx-2",
            "context_slot": "ctx-2",
            "utterance_ids": ["utt-2"],
            "utterance_slots": ["utt-2"],
        }
    )
    relation = DiscourseRelation(
        relation_id="rel-1",
        from_fact_ref=FactRef(
            fact_namespace="segmentation",
            fact_id="fact-seg-1",
            object_ref="seg-1",
            schema_version=base.schema_version,
        ),
        to_fact_ref=FactRef(
            fact_namespace="segmentation",
            fact_id="fact-utt-2",
            object_ref="utt-2",
            schema_version=base.schema_version,
        ),
        relation_type="quote_of",
        direction="forward",
        cue_type="implicit",
        relation_scope_span_refs=[second_span.span_id],
        first_visible_at=SOURCE_KNOWN,
        closed_at=SOURCE_KNOWN,
        known_at=SOURCE_KNOWN,
        evidence_refs=[],
    )
    segmentation = base.model_copy(
        update={
            "segments": [first_segment, second_segment],
            "contexts": [base.contexts[0], second_context],
            "utterances": [base.utterances[0], second_utterance],
            "discourse_relations": [relation],
        }
    )

    packet = build_analysis_packet(segmentation)
    context = build_analysis_context(segmentation, packet)

    assert ContractAnalysisPacket is AnalysisPacket
    assert isinstance(context, AnalysisContext)
    assert context.packet == packet
    assert set(packet.antecedent_segment_refs) == {"seg-1", "seg-2"}
    assert context.parent_utterance_segment_refs == ["seg-1"]
    assert context.relation_endpoint_refs == ["seg-1", "utt-2"]
    assert {item.segment_id for item in context.segments} >= {"seg-1", "seg-2"}
    assert {item.utterance_id for item in context.utterances} >= {"utt-1", "utt-2"}
    assert {item.context_id for item in context.contexts} == {"ctx-1", "ctx-2"}
    resolved_objects = (
        {item.segment_id for item in context.segments}
        | {item.utterance_id for item in context.utterances}
        | {item.mention_id for item in context.mentions}
    )
    assert set(context.relation_endpoint_refs) <= resolved_objects

    broken = context.model_dump(mode="json")
    broken["segments"] = [
        item for item in broken["segments"] if item["segment_id"] != "seg-2"
    ]
    with pytest.raises(ValueError, match="unresolved"):
        AnalysisContext.model_validate(broken)


def test_segmentation_correction_plan_is_program_owned_and_fails_unlanded_target() -> None:
    snapshot = _segmentation()
    request = SegmentationCorrectionRequest(
        request_id="model-chosen-id",
        requested_segment_refs=["seg-1"],
        evidence_span_refs=["span-s1"],
        reason=CorrectionReason.WRONG_BOUNDARY,
    )
    prepared, plan = prepare_segmentation_correction(request, snapshot)
    repeated, repeated_plan = prepare_segmentation_correction(request, snapshot)

    assert prepared.request_id.startswith("segcorr-")
    assert prepared.request_id != request.request_id
    assert prepared.request_id == repeated.request_id
    assert plan.affected_snapshot_refs == [snapshot.segmentation_id]
    assert snapshot.segmentation_id in plan.affected_object_refs
    assert plan.recompute_stages[0] == "segmentation"
    assert plan.recompute_stages[-1] == "document_summary"
    assert plan.original_snapshot_fingerprint == snapshot.segmentation_fingerprint
    assert plan.plan_fingerprint == repeated_plan.plan_fingerprint

    unchanged = complete_segmentation_correction_plan(plan, snapshot)
    assert unchanged.verification_status == "failed"
    assert unchanged.verification_issues

    relation = DiscourseRelation(
        relation_id="rel-correction",
        from_fact_ref=FactRef(
            fact_namespace="segmentation",
            fact_id="fact-correction-from",
            object_ref="seg-1",
            schema_version=snapshot.schema_version,
        ),
        to_fact_ref=FactRef(
            fact_namespace="segmentation",
            fact_id="fact-correction-to",
            object_ref="seg-1",
            schema_version=snapshot.schema_version,
        ),
        relation_type="same_discourse_thread",
        direction="forward",
        cue_type="implicit",
        relation_scope_span_refs=[],
        first_visible_at=SOURCE_KNOWN,
        closed_at=SOURCE_KNOWN,
        known_at=SOURCE_KNOWN,
        evidence_refs=[],
    )
    relation_request = request.model_copy(
        update={
            "reason": CorrectionReason.OMITTED_RELATION,
            "proposed_relation_type": "same_discourse_thread",
        }
    )
    _, relation_plan = prepare_segmentation_correction(relation_request, snapshot)
    corrected = snapshot.model_copy(update={"discourse_relations": [relation]})
    landed = complete_segmentation_correction_plan(relation_plan, corrected)
    assert landed.verification_status == "passed", landed.verification_issues
    assert landed.new_snapshot_id == snapshot.segmentation_id


def test_segmentation_correction_request_rejects_structure_reason() -> None:
    request = SegmentationCorrectionRequest(
        request_id="corr-1",
        requested_segment_refs=["seg-2"],
        proposed_relation_type="quote",
        evidence_span_refs=["span-2"],
        reason=CorrectionReason.OMITTED_RELATION,
    )
    assert request.reason == CorrectionReason.OMITTED_RELATION
    with pytest.raises(ValueError, match="not valid for segmentation"):
        SegmentationCorrectionRequest(
            request_id="corr-2",
            requested_segment_refs=["seg-2"],
            evidence_span_refs=["span-2"],
            reason=CorrectionReason.MISSING_SPEECH_ACT_EVENT,
        )


def test_structure_correction_request_requires_recompute_stages() -> None:
    payload = {
        "request_id": "corr-3",
        "error_object_refs": ["claim-1"],
        "proposed_correction": {"claim_act_event_ref": "event-2"},
        "evidence_refs": ["ev-1"],
        "reason": CorrectionReason.MISSING_SPEECH_ACT_EVENT,
        "required_recompute_stages": ["pass2", "projection"],
    }
    request = StructureCorrectionRequest.model_validate(payload)
    assert request.required_recompute_stages == ["pass2", "projection"]
    payload["required_recompute_stages"] = [
        "observation_pass1",
        "pass2_observation",
    ]
    aliased = StructureCorrectionRequest.model_validate(payload)
    assert aliased.required_recompute_stages == ["pass1", "pass2"]
    payload["required_recompute_stages"] = ["segmentation"]
    with pytest.raises(ValueError, match="unknown recompute stages"):
        StructureCorrectionRequest.model_validate(payload)


def test_correction_wrapper_rejects_kind_payload_mismatch() -> None:
    segmentation = SegmentationCorrectionRequest(
        request_id="corr-1",
        requested_segment_refs=["seg-2"],
        evidence_span_refs=["span-2"],
        reason=CorrectionReason.WRONG_BOUNDARY,
    )
    with pytest.raises(ValueError, match="does not match its payload"):
        CorrectionRequest(request_kind="structure", request=segmentation)
    wrapped = CorrectionRequest(request_kind="segmentation", request=segmentation)
    assert wrapped.fingerprint()


def test_review_item_status_and_time_consistency() -> None:
    item = ReviewItem(
        review_id="review-1",
        review_reason="unknown_term",
        subject_refs=["claim-1"],
        stage=ReviewStage.PASS2,
        severity=ReviewSeverity.WARNING,
        recompute_required=False,
        created_at=NOW,
    )
    assert item.status == ReviewStatus.OPEN
    with pytest.raises(ValueError, match="cannot have resolved_at"):
        ReviewItem(
            review_id="review-2",
            review_reason="unknown_term",
            subject_refs=["claim-1"],
            stage=ReviewStage.PASS2,
            severity=ReviewSeverity.WARNING,
            recompute_required=False,
            created_at=NOW,
            resolved_at=NOW + timedelta(minutes=1),
        )
    with pytest.raises(ValueError, match="must have resolved_at"):
        ReviewItem(
            review_id="review-3",
            review_reason="unknown_term",
            subject_refs=["claim-1"],
            stage=ReviewStage.PASS2,
            severity=ReviewSeverity.WARNING,
            recompute_required=False,
            created_at=NOW,
            status=ReviewStatus.RESOLVED,
        )


def test_review_lifecycle_is_auditable_and_recomputed_after_resolution() -> None:
    item = ReviewItem(
        review_id="review-lifecycle",
        review_reason="coverage_missing_required",
        subject_refs=["claim-1"],
        stage=ReviewStage.FEATURE_EVALUATION,
        severity=ReviewSeverity.BLOCKING,
        recompute_required=True,
        created_at=NOW,
    )
    blocked_gate = aggregate_review_state([item])
    assert blocked_gate.state == ReviewGateState.BLOCKED
    assert blocked_gate.review_required is True
    assert blocked_gate.blocking_review_ids == [item.review_id]

    blocked = item.transition(
        status=ReviewStatus.BLOCKED,
        transitioned_at=NOW + timedelta(minutes=1),
        actor="reviewer-1",
        reason="awaiting source document",
        evidence_refs=["ev-request"],
    )
    assert blocked.status == ReviewStatus.BLOCKED
    assert blocked.resolved_at is None

    resolved = blocked.transition(
        status=ReviewStatus.RESOLVED,
        transitioned_at=NOW + timedelta(minutes=3),
        actor="reviewer-1",
        reason="source document supplied",
        evidence_refs=["ev-source"],
    )
    assert resolved.resolved_at == NOW + timedelta(minutes=3)
    assert [entry.to_status for entry in resolved.transition_history] == [
        ReviewStatus.BLOCKED,
        ReviewStatus.RESOLVED,
    ]
    assert resolved.transition_history[-1].actor == "reviewer-1"
    assert resolved.transition_history[-1].reason == "source document supplied"

    recompute_gate = aggregate_review_state(
        [resolved], required_review_ids=[item.review_id]
    )
    assert recompute_gate.state == ReviewGateState.RECOMPUTE_REQUIRED
    assert recompute_gate.review_required is True
    assert recompute_gate.recompute_required_review_ids == [item.review_id]

    recomputed = resolved.transition(
        status=ReviewStatus.RECOMPUTED,
        transitioned_at=NOW + timedelta(minutes=5),
        actor="feature-runner",
        reason="feature bundle replayed from corrected source",
        evidence_refs=["ev-source"],
        recompute_result_refs=["feature-evaluation-new"],
    )
    clear_gate = aggregate_review_state(
        [recomputed], required_review_ids=[item.review_id]
    )
    assert recomputed.status == ReviewStatus.RECOMPUTED
    assert clear_gate.state == ReviewGateState.CLEAR
    assert clear_gate.review_required is False


def test_review_transition_rejects_unregistered_required_review() -> None:
    gate = aggregate_review_state([], required_review_ids=["review-missing"])
    assert gate.state == ReviewGateState.OPEN
    assert gate.review_required is True
    assert gate.missing_required_review_ids == ["review-missing"]


def test_superseded_review_requires_a_present_successor() -> None:
    item = ReviewItem(
        review_id="review-old",
        review_reason="coverage_missing_required",
        subject_refs=["claim-1"],
        stage=ReviewStage.FEATURE_EVALUATION,
        severity=ReviewSeverity.BLOCKING,
        recompute_required=True,
        created_at=NOW,
    )
    with pytest.raises(ValueError, match="successor review ids"):
        item.transition(
            status=ReviewStatus.SUPERSEDED,
            transitioned_at=NOW + timedelta(minutes=1),
            actor="reviewer-1",
            reason="corrected review scope",
        )

    orphaned = item.transition(
        status=ReviewStatus.SUPERSEDED,
        transitioned_at=NOW + timedelta(minutes=1),
        actor="reviewer-1",
        reason="corrected review scope",
        successor_review_ids=["review-successor"],
    )
    orphaned_gate = aggregate_review_state(
        [orphaned], required_review_ids=[item.review_id]
    )
    assert orphaned_gate.state == ReviewGateState.BLOCKED
    assert orphaned_gate.dangling_superseded_review_ids == [item.review_id]

    successor = ReviewItem(
        review_id="review-successor",
        review_reason="coverage_missing_required",
        subject_refs=["claim-1"],
        stage=ReviewStage.FEATURE_EVALUATION,
        severity=ReviewSeverity.BLOCKING,
        recompute_required=True,
        created_at=NOW,
    )
    linked_gate = aggregate_review_state(
        [orphaned, successor], required_review_ids=[item.review_id]
    )
    assert linked_gate.state == ReviewGateState.BLOCKED
    assert linked_gate.dangling_superseded_review_ids == []


def test_review_transition_requires_audit_fields_and_legal_status_change() -> None:
    item = ReviewItem(
        review_id="review-audit-required",
        review_reason="unknown_term",
        subject_refs=["claim-1"],
        stage=ReviewStage.PASS2,
        severity=ReviewSeverity.WARNING,
        recompute_required=False,
        created_at=NOW,
    )
    with pytest.raises(ValueError, match="require an actor"):
        item.transition(
            status=ReviewStatus.RESOLVED,
            transitioned_at=NOW + timedelta(minutes=1),
            reason="confirmed",
            evidence_refs=["ev-1"],
        )
    with pytest.raises(ValueError, match="illegal review transition"):
        item.transition(
            status=ReviewStatus.RECOMPUTED,
            transitioned_at=NOW + timedelta(minutes=1),
            actor="runner",
            reason="replay",
            evidence_refs=["ev-1"],
            recompute_result_refs=["bundle-2"],
        )


def _coverage_input() -> CoverageInput:
    return CoverageInput(
        feature_input_contract_id="contract-1",
        contract_version="6.0.0",
        eval_id="eval-1",
        case_id="case-1",
        feature_id="ATOM-HONESTY",
        decision_time=NOW,
        evidence_cutoff=NOW,
        observation_snapshot_id="snapshot-1",
        segmentation_id="segmentation-1",
        fact_graph_fingerprint="graph-1",
        projection_registry_digest="registry-1",
        evaluation_scope_kind="claim",
        evaluation_scope_id="claim-1",
        scope_evidence_manifest_id="manifest-1",
    )


def test_coverage_input_enforces_evidence_window() -> None:
    coverage = _coverage_input()
    assert coverage.evidence_cutoff == coverage.decision_time
    with pytest.raises(ValueError, match="evidence_cutoff"):
        CoverageInput.model_validate(
            {
                **_coverage_input().model_dump(mode="json"),
                "evidence_cutoff": (NOW + timedelta(seconds=1)).isoformat(),
            }
        )


def test_coverage_result_requires_review_for_unknown_and_blocks_false_covered() -> None:
    base = {
        "eval_id": "eval-1",
        "feature_id": "ATOM-HONESTY",
        "fact_graph_fingerprint": "graph-1",
        "projection_registry_digest": "registry-1",
        "derivation_version": "v1",
        "derivation_basis": "decision_rows",
    }
    with pytest.raises(ValueError, match="must reference at least one review item"):
        CoverageResult(
            **base,
            runtime_coverage=RuntimeCoverage.UNKNOWN,
        )
    with pytest.raises(ValueError, match="cannot carry missing"):
        CoverageResult(
            **base,
            runtime_coverage=RuntimeCoverage.COVERED,
            missing_required=["fact-1"],
        )
    result = CoverageResult(
        **base,
        runtime_coverage=RuntimeCoverage.NOT_COVERED,
        review_item_ids=["review-1"],
    )
    assert result.runtime_coverage == RuntimeCoverage.NOT_COVERED
