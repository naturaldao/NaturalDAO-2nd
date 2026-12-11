from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

import jsonschema
import pytest
from pydantic import ValidationError

from pol2_ir.v6.contracts import (
    FactRef,
    SemanticSegmentationSnapshot,
    SemanticSegment,
    SegmentContext,
    SpanRef,
    V6Utterance,
    WindowMergeLedger,
    canonical_hash,
    raw_source_hash,
    raw_span_hash,
    load_contract_artifacts,
    load_contract_bundle,
)
from pol2_ir.v6.observation_contracts import (
    DraftCondition,
    DraftEdge,
    DraftEntity,
    DraftEvidence,
    DraftEvent,
    DraftObjectRef,
    DraftOutcome,
    DraftPermissionScope,
    DraftProposition,
    DraftResource,
    DraftAuthorization,
    DraftClaim,
    DraftConsent,
    ConditionEvaluationBasis,
    ConditionEvaluationRecord,
    ConditionEvaluationStatus,
    ConsentQuality,
    EventParticipantDraft,
    MemberSetDraft,
    ObservationNormalizationContext,
    ObservationPass1Draft,
    ObservationPass2Draft,
    ObservationSnapshot,
    ObservationCaseContext,
    ObservationDecisionContext,
    EvidenceRef,
    Entity,
    Event,
    FinalObjectRef,
    Membership,
    MembershipStatusHistory,
    AuthorizationStatusHistory,
    ConsentStatusHistory,
    DefenseContext,
    InformationWithheldLink,
    Outcome,
    Proposition,
    PropositionTruthRecord,
    Authorization,
    Claim,
    Condition,
    Consent,
    Edge,
    PermissionScope as ObservationPermissionScope,
    PermissionLimit,
    PermissionScopeEvaluation,
    PermissionScopeMemberEvaluation,
    Resource,
    UnknownMemberCount,
)
from pol2_ir.v6.observation_normalizer import (
    ObservationNormalizationError,
    bind_domain_views,
    normalize_observation,
)


ROOT = Path(__file__).resolve().parents[1]
SOURCE_KNOWN = datetime.fromisoformat("2026-12-03T09:00:00+08:00")
CUTOFF = datetime.fromisoformat("2026-12-03T09:01:00+08:00")
DECISION = datetime.fromisoformat("2026-12-03T09:02:00+08:00")
NOW = datetime.fromisoformat("2026-12-03T09:03:00+08:00")


def _segmentation() -> SemanticSegmentationSnapshot:
    source = "甲对乙说：我会回来。"
    span = SpanRef(
        span_id="span-s1",
        document_id="doc-1",
        start=0,
        end=len(source),
        excerpt=source,
        text_sha256=raw_span_hash(source),
    )
    mention_span = SpanRef(
        span_id="span-m1",
        document_id="doc-1",
        start=0,
        end=1,
        excerpt="甲",
        text_sha256=raw_span_hash("甲"),
    )
    context = SegmentContext(
        context_id="ctx-1",
        parent_context_id=None,
        covers_segment_ids=["seg-1"],
        anchor_span_refs=[],
        frame="real",
        frame_basis="explicit",
        presentation_mode="direct_quote",
        assertion_status="asserted",
        audience_scope="private",
        first_visible_at=SOURCE_KNOWN,
        closed_at=SOURCE_KNOWN,
        known_at=SOURCE_KNOWN,
        evidence_refs=[],
    )
    utterance = V6Utterance(
        utterance_id="utt-1",
        segment_id="seg-1",
        context_id="ctx-1",
        source_span_ids=[span.span_id],
        speaker_entity_ref=None,
        addressee_entity_refs=[],
        utterance_kind="direct_quote",
        parent_utterance_id=None,
        presentation_mode="direct_quote",
        reported_content_span_ids=[],
        frame="real",
        frame_parent_context_ref=None,
        assertion_status="asserted",
        speaker_endorsement="quoted_only",
        first_visible_at=SOURCE_KNOWN,
        closed_at=SOURCE_KNOWN,
        known_at=SOURCE_KNOWN,
        evidence_refs=[],
    )
    segment = SemanticSegment(
        segment_id="seg-1",
        case_id="case-1",
        document_id="doc-1",
        ordinal=0,
        source_span_id=span.span_id,
        source_span=span,
        span_sha256=span.text_sha256,
        block_kind="sentence_group",
        discourse_roles=[],
        analysis_group_id="grp-1",
        context_id="ctx-1",
        utterance_ids=[utterance.utterance_id],
        first_visible_at=SOURCE_KNOWN,
        closed_at=SOURCE_KNOWN,
        known_at=SOURCE_KNOWN,
        evidence_refs=[],
    )
    from pol2_ir.v6.contracts import Mention

    mention = Mention(
        mention_id="men-1",
        segment_id="seg-1",
        source_span=mention_span,
        label="甲",
        kind_hint="person",
        field_evidence={},
    )
    ledger = WindowMergeLedger(
        window_id="w1",
        global_start=0,
        global_end=len(source),
        source_sha256=raw_span_hash(source),
        overlap_prior_window_ids=[],
        accepted_segment_ids=["seg-1"],
        duplicate_segment_ids=[],
        conflict_object_ids=[],
        review_flags=[],
        status="accepted",
    )
    return SemanticSegmentationSnapshot(
        segmentation_id="segmentation-1",
        status="complete",
        case_id="case-1",
        document_id="doc-1",
        decision_request_id="dr-1",
        decision_time=DECISION,
        evidence_cutoff=CUTOFF,
        source_sha256=raw_source_hash(source),
        segments=[segment],
        contexts=[context],
        utterances=[utterance],
        discourse_relations=[],
        mentions=[mention],
        window_merge_ledger=[ledger],
        coverage={
            "span_partition_ok": True,
            "non_whitespace_covered": True,
            "overlap_span_ids": [],
            "content_gap_spans": [],
            "unbound_quote_span_ids": [],
            "future_evidence_refs": [],
        },
        review_flags=[],
        excluded_future_refs=[],
        first_visible_at=SOURCE_KNOWN,
        closed_at=SOURCE_KNOWN,
        known_at=SOURCE_KNOWN,
        segmentation_fingerprint=canonical_hash({"seg": "1"}),
        schema_version="pol2-v6-semantic-segmentation-v1",
        prompt_version="fixture",
        prompt_sha256=canonical_hash({"prompt": "fixture"}),
        model_profile="fixture",
        input_sha256=canonical_hash({"input": "fixture"}),
        raw_model_output_sha256=canonical_hash({"raw": "fixture"}),
        normalized_output_sha256=canonical_hash({"norm": "fixture"}),
        created_at=SOURCE_KNOWN,
        provenance={"fixture": True},
    )


def _member(*refs: tuple[str, str]) -> MemberSetDraft:
    return MemberSetDraft(
        known=[
            {"ref_kind": kind, "slot": slot, "role": None, "qualifier": None}
            for kind, slot in refs
        ],
        unknown_members=[],
        closure="closed",
        quantifier="all",
    )


def _pass1() -> ObservationPass1Draft:
    evidence = DraftEvidence(
        evidence_slot="ev-1",
        source_id="utt-1",
        source_type="utterance",
        span_ids=["span-s1"],
        observed_at=SOURCE_KNOWN,
        source_hash=raw_source_hash("甲对乙说：我会回来。"),
        independence_group="source-1",
    )
    entity = DraftEntity(
        entity_slot="speaker",
        entity_kind="person",
        canonical_label="甲",
        evidence_slots=["ev-1"],
    )
    resource = DraftResource(
        resource_slot="phone-1",
        resource_kind="device",
        canonical_label="手机",
        evidence_slots=["ev-1"],
    )
    proposition = DraftProposition(
        proposition_slot="speech-prop",
        proposition_kind="speech_act",
        predicate="say",
        arguments=[_member(("entity", "speaker"))],
        content_polarity="positive",
        negation_scope="proposition",
        frame="real",
        frame_basis="explicit",
        presentation_mode="direct_quote",
        assertion_status="asserted",
        primary_segment_refs=["seg-1"],
        truth_status="unverified",
        evidence_slots=["ev-1"],
    )
    event = DraftEvent(
        event_slot="speech-event",
        event_kind="speech_act",
        action_family="communicate",
        action_term="say",
        proposition_slot="speech-prop",
        primary_segment_ref="seg-1",
        primary_utterance_ref="utt-1",
        occurrence_assertion="occurred",
        occurrence_basis="direct_assertion",
        attempt_status="attempted",
        completion_status="completed",
        participants=[
            EventParticipantDraft(
                role="speaker",
                member_set=_member(("entity", "speaker")),
                agency="direct",
                awareness="aware",
                compliance_behavior="accepted",
            )
        ],
        object_refs=_member(),
        resource_refs=_member(("resource", "phone-1")),
        frame="real",
        frame_basis="explicit",
        assertion_status="asserted",
        speaker_endorsement="endorsed",
        evidence_slots=["ev-1"],
    )
    return ObservationPass1Draft(
        contract_version="pol2-v6-observation-pass1-v1",
        case_id="case-1",
        document_id="doc-1",
        decision_request_id="dr-1",
        evidence=[evidence],
        entities=[entity],
        resources=[resource],
        propositions=[proposition],
        events=[event],
        outcomes=[],
        conditions=[],
        edges=[],
    )


def _pass2() -> ObservationPass2Draft:
    scope = DraftPermissionScope(
        permission_scope_slot="scope-1",
        actions=[{"family": "access", "term": "speak"}],
        resources=_member(("resource", "phone-1")),
        purposes=[],
        audiences=_member(("entity", "speaker")),
        contexts=[],
        closure="closed",
        evidence_slots=["ev-1"],
    )
    quality = ConsentQuality(
        information_disclosure="disclosed",
        acknowledgement_behavior="acknowledged",
        explicit="explicit",
        consent_behavior="accepted",
        capacity_evidence="present",
    )
    claim = DraftClaim(
        claim_slot="claim-1",
        proposition_slot="speech-prop",
        claim_act_event_slot="speech-event",
        primary_segment_refs=["seg-1"],
        asserted_by=_member(("entity", "speaker")),
        attributed_to=_member(),
        stance="assert",
        commitment="endorse",
        claim_mode="fact",
        purpose_disclosure="absent",
        evidence_slots=["ev-1"],
    )
    consent = DraftConsent(
        consent_slot="consent-1",
        consent_event_slot="speech-event",
        grantor=_member(("entity", "speaker")),
        grantee=_member(("entity", "speaker")),
        permission_scope_slot="scope-1",
        quality=quality,
        evidence_slots=["ev-1"],
        assertion_claim_slot="claim-1",
    )
    authorization = DraftAuthorization(
        grant_slot="grant-1",
        grant_event_slot="speech-event",
        grantor=_member(("entity", "speaker")),
        grantee=_member(("entity", "speaker")),
        authority_basis="consent",
        consent_slots=["consent-1"],
        permission_scope_slot="scope-1",
        evidence_slots=["ev-1"],
        assertion_claim_slot="claim-1",
    )
    return ObservationPass2Draft(
        contract_version="pol2-v6-observation-pass2-v1",
        case_id="case-1",
        document_id="doc-1",
        decision_request_id="dr-1",
        evidence=[],
        permission_scopes=[scope],
        claims=[claim],
        consents=[consent],
        authorizations=[authorization],
    )


def _context() -> ObservationNormalizationContext:
    return ObservationNormalizationContext(
        case_id="case-1",
        document_id="doc-1",
        decision_request_id="dr-1",
        decision_time=DECISION,
        evidence_cutoff=CUTOFF,
        source_known_at=SOURCE_KNOWN,
        source_text="甲对乙说：我会回来。",
        locale="zh-CN",
    )


def test_minimal_pass1_pass2_and_snapshot_schemas_validate() -> None:
    pass1 = _pass1()
    pass2 = _pass2()
    snapshot = normalize_observation(
        pass1,
        pass2,
        _segmentation(),
        _context(),
        now=NOW,
    )
    assert snapshot.snapshot_id.startswith("observation-")
    assert len(snapshot.entities) == 1
    assert snapshot.events[0].event_id.startswith("event-")
    assert snapshot.claims[0].claim_act_event_id == snapshot.events[0].event_id
    assert snapshot.claims[0].asserted_by.known[0].object_ref == snapshot.entities[0].entity_id
    assert snapshot.propositions[0].context_ref == "ctx-1"
    assert snapshot.events[0].context_ref == "ctx-1"
    assert snapshot.claims[0].context_ref == "ctx-1"
    assert snapshot.consents[0].consent_id.startswith("consent-")
    assert snapshot.authorizations[0].grant_id.startswith("grant-")

    for name, value in (
        ("observation_pass1.schema.json", pass1.model_dump(mode="json")),
        ("observation_pass2.schema.json", pass2.model_dump(mode="json")),
        ("observation_snapshot.schema.json", snapshot.model_dump(mode="json")),
    ):
        schema = json.loads((ROOT / "rules/schemas/v6" / name).read_text(encoding="utf-8"))
        jsonschema.Draft202012Validator.check_schema(schema)
        jsonschema.validate(value, schema)
        for definition in schema["$defs"].values():
            if isinstance(definition, dict) and definition.get("type") == "object":
                assert definition.get("additionalProperties") is False


def test_model_canonical_ids_are_rejected() -> None:
    payload = _pass1().model_dump(mode="json")
    payload["entities"][0]["entity_id"] = "entity-forbidden"
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(payload)
    assert "entity_id" not in json.loads(
        (ROOT / "rules/schemas/v6/observation_pass1.schema.json").read_text(
            encoding="utf-8"
        )
    )["$defs"]["draft_entity"]["properties"]
    pass2_schema = json.loads(
        (ROOT / "rules/schemas/v6/observation_pass2.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert "claim_id" not in pass2_schema["$defs"]["draft_claim"]["properties"]


def test_extra_fields_and_missing_required_fields_fail() -> None:
    payload = _pass1().model_dump(mode="json")
    payload["unexpected"] = True
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(payload)
    missing = _pass1().model_dump(mode="json")
    del missing["events"]
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(missing)


def test_truth_and_external_verification_cannot_be_model_supplied() -> None:
    payload = _pass1().model_dump(mode="json")
    payload["propositions"][0]["truth_status"] = "supported"
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(payload)
    event_payload = _pass1().model_dump(mode="json")
    event_payload["events"][0]["occurrence_basis"] = "external_verified"
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(event_payload)


def test_cross_case_and_evidence_reference_fail_closed() -> None:
    pass1 = _pass1()
    mismatched = pass1.model_copy(update={"case_id": "other-case"})
    with pytest.raises(ObservationNormalizationError) as error:
        normalize_observation(mismatched, _pass2(), _segmentation(), _context(), now=NOW)
    assert error.value.code == "cross_case_reference"

    evidence_payload = pass1.model_dump(mode="json")
    evidence_payload["evidence"][0]["span_ids"] = ["missing-span"]
    invalid_evidence = ObservationPass1Draft.model_validate(evidence_payload)
    with pytest.raises(ObservationNormalizationError) as span_error:
        normalize_observation(invalid_evidence, _pass2(), _segmentation(), _context(), now=NOW)
    assert span_error.value.code == "cross_case_reference"


def test_time_gates_and_effective_projection() -> None:
    context = _context().model_copy(
        update={"evidence_known_at": {"ev-1": CUTOFF + timedelta(seconds=1)}}
    )
    with pytest.raises(ObservationNormalizationError) as error:
        normalize_observation(_pass1(), _pass2(), _segmentation(), context, now=NOW)
    assert error.value.code == "future_evidence"

    snapshot = normalize_observation(_pass1(), _pass2(), _segmentation(), _context(), now=NOW)
    assert snapshot.propositions[0].known_at == SOURCE_KNOWN
    assert snapshot.propositions[0].first_visible_at == SOURCE_KNOWN
    assert snapshot.propositions[0].closed_at == SOURCE_KNOWN
    assert snapshot.evidence_index[0].known_at == SOURCE_KNOWN

    later_evidence = normalize_observation(
        _pass1(),
        _pass2(),
        _segmentation(),
        _context().model_copy(update={"evidence_known_at": {"ev-1": CUTOFF}}),
        now=NOW,
    )
    assert later_evidence.evidence_index[0].evidence_id != (
        snapshot.evidence_index[0].evidence_id
    )
    assert later_evidence.evidence_index[0].known_at == CUTOFF


def test_slot_normalization_is_stable_and_refs_use_canonical_ids() -> None:
    first = normalize_observation(_pass1(), _pass2(), _segmentation(), _context(), now=NOW)
    second = normalize_observation(_pass1(), _pass2(), _segmentation(), _context(), now=NOW)
    assert first.snapshot_id == second.snapshot_id
    assert first.fact_graph_fingerprint == second.fact_graph_fingerprint
    assert first.entities[0].entity_slot == "speaker"
    assert first.entities[0].entity_id != "speaker"
    assert first.events[0].proposition_id == first.propositions[0].proposition_id
    assert first.outcomes == []


def test_fact_graph_fingerprint_excludes_runtime_provenance() -> None:
    from pol2_ir.v6.fact_dictionary import load_fact_dictionary
    from pol2_ir.v6.projection_registry import load_projection_registry
    from pol2_ir.v6.projection_runtime import project_domain_views

    snapshot = normalize_observation(
        _pass1(), _pass2(), _segmentation(), _context(), now=NOW
    )
    views = project_domain_views(
        snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        snapshot.decision_context,
    )
    first = bind_domain_views(snapshot, views)
    changed_provenance = snapshot.model_copy(
        update={"provenance": {"created_at": "different-runtime-time"}}
    )
    second = bind_domain_views(changed_provenance, views)
    assert first.fact_graph_fingerprint == second.fact_graph_fingerprint
    assert first.snapshot_id == second.snapshot_id

    changed_reviews = [
        item.model_copy(update={"created_at": item.created_at.replace(year=2027)})
        for item in snapshot.review_items
    ]
    changed_review_time = snapshot.model_copy(update={"review_items": changed_reviews})
    third = bind_domain_views(changed_review_time, views)
    assert first.fact_graph_fingerprint == third.fact_graph_fingerprint
    assert first.snapshot_id == third.snapshot_id


def test_permission_scope_content_changes_scope_graph_and_snapshot_ids() -> None:
    baseline = normalize_observation(
        _pass1(), _pass2(), _segmentation(), _context(), now=NOW
    )
    purpose_payload = _pass2().model_dump(mode="json")
    purpose_payload["permission_scopes"][0]["purposes"] = ["delivery_notification"]
    purpose_snapshot = normalize_observation(
        _pass1(),
        ObservationPass2Draft.model_validate(purpose_payload),
        _segmentation(),
        _context(),
        now=NOW,
    )
    limit_payload = _pass2().model_dump(mode="json")
    limit_payload["permission_scopes"][0]["limits"] = [
        {"kind": "time_window", "value_number": 30, "unit": "minute"}
    ]
    limit_snapshot = normalize_observation(
        _pass1(),
        ObservationPass2Draft.model_validate(limit_payload),
        _segmentation(),
        _context(),
        now=NOW,
    )

    baseline_scope = baseline.permission_scopes[0]
    purpose_scope = purpose_snapshot.permission_scopes[0]
    limit_scope = limit_snapshot.permission_scopes[0]
    assert baseline_scope.permission_scope_id != purpose_scope.permission_scope_id
    assert baseline_scope.permission_scope_id != limit_scope.permission_scope_id
    assert baseline.fact_graph_fingerprint != purpose_snapshot.fact_graph_fingerprint
    assert baseline.fact_graph_fingerprint != limit_snapshot.fact_graph_fingerprint
    assert baseline.snapshot_id != purpose_snapshot.snapshot_id
    assert baseline.snapshot_id != limit_snapshot.snapshot_id
    assert baseline.consents[0].permission_scope_id == baseline_scope.permission_scope_id
    assert (
        purpose_snapshot.authorizations[0].permission_scope_id
        == purpose_scope.permission_scope_id
    )


def test_cross_object_grammar_and_duplicate_slots_fail_closed() -> None:
    pass1 = _pass1()
    non_speech_event = pass1.events[0].model_copy(update={"event_kind": "action"})
    grammar_payload = pass1.model_dump(mode="json")
    grammar_payload["events"][0] = non_speech_event.model_dump(mode="json")
    grammar_pass1 = ObservationPass1Draft.model_validate(grammar_payload)
    with pytest.raises(ObservationNormalizationError) as grammar_error:
        normalize_observation(grammar_pass1, _pass2(), _segmentation(), _context(), now=NOW)
    assert grammar_error.value.code == "grammar_conflict"

    duplicate_payload = pass1.model_dump(mode="json")
    duplicate_payload["entities"].append(duplicate_payload["entities"][0])
    duplicate_pass1 = ObservationPass1Draft.model_validate(duplicate_payload)
    with pytest.raises(ObservationNormalizationError) as duplicate_error:
        normalize_observation(duplicate_pass1, _pass2(), _segmentation(), _context(), now=NOW)
    assert duplicate_error.value.code == "duplicate_slot"


def test_pass2_canonical_ids_and_missing_refs_fail() -> None:
    payload = _pass2().model_dump(mode="json")
    payload["claims"][0]["claim_id"] = "claim-forbidden"
    with pytest.raises(ValidationError):
        ObservationPass2Draft.model_validate(payload)

    missing_scope_payload = _pass2().model_dump(mode="json")
    missing_scope_payload["consents"][0]["permission_scope_slot"] = "missing-scope"
    missing_scope = ObservationPass2Draft.model_validate(missing_scope_payload)
    with pytest.raises(ObservationNormalizationError) as error:
        normalize_observation(_pass1(), missing_scope, _segmentation(), _context(), now=NOW)
    assert error.value.code == "cross_reference_missing"

    missing_claim_payload = _pass2().model_dump(mode="json")
    missing_claim_payload["consents"][0]["assertion_claim_slot"] = "missing-claim"
    missing_claim = ObservationPass2Draft.model_validate(missing_claim_payload)
    with pytest.raises(ObservationNormalizationError) as claim_error:
        normalize_observation(_pass1(), missing_claim, _segmentation(), _context(), now=NOW)
    assert claim_error.value.code == "cross_reference_missing"


def test_authorization_event_and_source_grant_refs_fail_or_map_explicitly() -> None:
    revocation_payload = _pass2().model_dump(mode="json")
    revocation_payload["authorizations"][0]["revocation_event_slot"] = (
        "missing-revocation"
    )
    revocation_auth = ObservationPass2Draft.model_validate(revocation_payload)
    with pytest.raises(ObservationNormalizationError) as revocation_error:
        normalize_observation(
            _pass1(), revocation_auth, _segmentation(), _context(), now=NOW
        )
    assert revocation_error.value.code == "cross_reference_missing"

    source_payload = _pass2().model_dump(mode="json")
    source_payload["authorizations"][0]["source_grant_slot"] = "missing-source"
    source_auth = ObservationPass2Draft.model_validate(source_payload)
    with pytest.raises(ObservationNormalizationError) as source_error:
        normalize_observation(
            _pass1(), source_auth, _segmentation(), _context(), now=NOW
        )
    assert source_error.value.code == "cross_reference_missing"

    mapped_payload = _pass2().model_dump(mode="json")
    mapped_payload["authorizations"][0]["source_grant_slot"] = "source-grant"
    mapped_payload["authorizations"][0]["revocation_event_slot"] = "speech-event"
    source_grant = dict(mapped_payload["authorizations"][0])
    source_grant["grant_slot"] = "source-grant"
    source_grant["source_grant_slot"] = None
    mapped_payload["authorizations"].append(source_grant)
    mapped = normalize_observation(
        _pass1(),
        ObservationPass2Draft.model_validate(mapped_payload),
        _segmentation(),
        _context(),
        now=NOW,
    )
    grants = {grant.grant_slot: grant for grant in mapped.authorizations}
    assert grants["grant-1"].source_grant_id == grants["source-grant"].grant_id
    assert grants["grant-1"].revocation_event_id == mapped.events[0].event_id


def test_decision_time_projection_projects_future_event_outcome_and_edge() -> None:
    source = "甲对乙说：我会回来。"
    future = DECISION + timedelta(hours=1)
    pass1_payload = _pass1().model_dump(mode="json")
    pass1_payload["events"][0]["event_time"] = {
        "start": future.isoformat(),
        "end": (future + timedelta(minutes=1)).isoformat(),
        "precision": "minute",
        "anchor_ref": None,
        "anchor_kind": "absolute",
        "relative_offset": None,
        "timezone": "Asia/Shanghai",
        "certainty": "high",
    }
    pass1_payload["events"][0]["frame"] = "real"
    pass1_payload["events"][0]["occurrence_assertion"] = "occurred"
    pass1_payload["events"][0]["completion_status"] = "completed"
    pass1_payload["events"][0]["outcome_slots"] = ["future-observed", "future-pending"]
    pass1_payload["outcomes"] = [
        {
            "outcome_slot": "future-observed",
            "source_event_slot": "speech-event",
            "goal_proposition_slot": "speech-prop",
            "effect_direction": "state_change",
            "effect_dimensions": [],
            "affected": _member(("entity", "speaker")).model_dump(mode="json"),
            "realized_status": "realized",
            "observed_at": (CUTOFF + timedelta(seconds=1)).isoformat(),
            "evidence_slots": ["ev-1"],
        },
        {
            "outcome_slot": "future-pending",
            "source_event_slot": "speech-event",
            "goal_proposition_slot": "speech-prop",
            "effect_direction": "state_change",
            "effect_dimensions": [],
            "affected": _member(("entity", "speaker")).model_dump(mode="json"),
            "realized_status": "realized",
            "observed_at": None,
            "evidence_slots": ["ev-1"],
        },
    ]
    pass1_payload["edges"] = [
        {
            "edge_slot": "future-edge",
            "edge_family": "causal",
            "edge_type": "future_relation",
            "from_ref": {"ref_kind": "proposition", "slot": "speech-prop", "role": None},
            "to_ref": {"ref_kind": "event", "slot": "speech-event", "role": None},
            "role": "cause",
            "content_polarity": "positive",
            "modality": None,
            "condition_slot": None,
            "consequence_kind": "prediction",
            "realization_status": "pending",
            "causal_basis": "explicit",
            "causal_strength": "contributory",
            "valid_from": None,
            "valid_to": None,
            "asserted_at": (CUTOFF + timedelta(seconds=1)).isoformat(),
            "evidence_slots": ["ev-1"],
        }
    ]
    pass1 = ObservationPass1Draft.model_validate(pass1_payload)
    snapshot = normalize_observation(pass1, _pass2(), _segmentation(), _context(), now=NOW)
    event = snapshot.events[0]
    assert event.occurrence_assertion == "unknown"
    assert event.completion_status == "not_applicable"
    assert [item.outcome_slot for item in snapshot.outcomes] == ["future-pending"]
    assert snapshot.outcomes[0].realized_status == "pending"
    assert snapshot.events[0].outcome_refs == [snapshot.outcomes[0].outcome_id]
    assert snapshot.edges == []
    assert any("future_occurrence" in item for item in snapshot.excluded_future_refs)
    assert any("future_observed" in item for item in snapshot.excluded_future_refs)
    assert any("future" in item and item.startswith("edge:") for item in snapshot.excluded_future_refs)


def test_future_real_event_projects_decisive_outcomes_to_pending() -> None:
    future = DECISION + timedelta(hours=1)
    for realized_status in ("realized", "partial", "not_realized", "prevented"):
        payload = _pass1().model_dump(mode="json")
        payload["events"][0]["event_time"] = {
            "start": future.isoformat(),
            "end": None,
            "precision": "minute",
            "anchor_ref": None,
            "anchor_kind": "absolute",
            "relative_offset": None,
            "timezone": "Asia/Shanghai",
            "certainty": "high",
        }
        payload["events"][0]["outcome_slots"] = ["future-outcome"]
        payload["outcomes"] = [
            {
                "outcome_slot": "future-outcome",
                "source_event_slot": "speech-event",
                "goal_proposition_slot": "speech-prop",
                "effect_direction": "state_change",
                "effect_dimensions": [],
                "affected": _member(("entity", "speaker")).model_dump(mode="json"),
                "realized_status": realized_status,
                "observed_at": None,
                "evidence_slots": ["ev-1"],
            }
        ]
        pass1 = ObservationPass1Draft.model_validate(payload)
        snapshot = normalize_observation(
            pass1, _pass2(), _segmentation(), _context(), now=NOW
        )
        assert snapshot.outcomes[0].realized_status == "pending"


def test_frame_values_are_lowercase_controlled_enums() -> None:
    pass1_payload = _pass1().model_dump(mode="json")
    pass1_payload["propositions"][0]["frame"] = "REAL"
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(pass1_payload)

    event_payload = _pass1().model_dump(mode="json")
    event_payload["events"][0]["frame"] = "REAL"
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(event_payload)

    pass2_payload = _pass2().model_dump(mode="json")
    pass2_payload["claims"][0]["frame"] = "REAL"
    with pytest.raises(ValidationError):
        ObservationPass2Draft.model_validate(pass2_payload)

    context_payload = _context().model_dump(mode="json")
    context_payload["default_frame"] = "REAL"
    with pytest.raises(ValidationError):
        ObservationNormalizationContext.model_validate(context_payload)

    schema = json.loads(
        (ROOT / "rules/schemas/v6/observation_pass1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert "REAL" not in schema["$defs"]["frame_kind"]["enum"]
    assert schema["$defs"]["frame_kind"]["enum"] == [
        "real",
        "fiction",
        "hypothetical",
        "satire",
        "historical",
        "security_exercise",
        "unknown",
    ]
    for schema_name in (
        "observation_pass2.schema.json",
        "observation_snapshot.schema.json",
    ):
        other_schema = json.loads(
            (ROOT / "rules/schemas/v6" / schema_name).read_text(encoding="utf-8")
        )
        assert other_schema["$defs"]["frame_kind"]["enum"] == schema[
            "$defs"
        ]["frame_kind"]["enum"]


def test_proposition_modality_is_a_closed_enum_and_null_normalizes_to_unknown() -> None:
    pass1_schema = json.loads(
        (ROOT / "rules/schemas/v6/observation_pass1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    for invalid in ("requested", "asserted", "permission", "habitual"):
        payload = _pass1().model_dump(mode="json")
        payload["propositions"][0]["modality"] = invalid
        with pytest.raises(ValidationError):
            ObservationPass1Draft.model_validate(payload)
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(payload, pass1_schema)

    permitted = _pass1().model_dump(mode="json")
    permitted["propositions"][0]["modality"] = "permitted"
    ObservationPass1Draft.model_validate(permitted)
    jsonschema.validate(permitted, pass1_schema)

    pass1 = _pass1()
    assert pass1.propositions[0].modality is None
    snapshot = normalize_observation(
        pass1,
        _pass2(),
        _segmentation(),
        _context(),
        now=NOW,
    )
    assert snapshot.propositions[0].modality == "unknown"
    snapshot_schema = json.loads(
        (ROOT / "rules/schemas/v6/observation_snapshot.schema.json").read_text(
            encoding="utf-8"
        )
    )
    jsonschema.validate(snapshot.model_dump(mode="json"), snapshot_schema)


def test_collection_coverage_distinguishes_empty_present_and_unknown() -> None:
    payload = _pass1().model_dump(mode="json")
    payload["collection_coverage"] = {
        "resources": {
            "status": "confirmed_absent",
            "reason": "source explicitly states that no resource exists",
            "evidence_refs": [payload["evidence"][0]["evidence_slot"]],
        }
    }
    parsed = ObservationPass1Draft.model_validate(payload)
    snapshot = normalize_observation(
        parsed,
        _pass2(),
        _segmentation(),
        _context(),
        now=NOW,
    )
    assert snapshot.collection_coverage.resources.status == "present"
    assert any(
        item.review_reason
        == "collection_coverage_conflict:confirmed_absent_with_objects"
        for item in snapshot.review_items
    )

    payload = _pass1().model_dump(mode="json")
    payload["resources"] = []
    payload["collection_coverage"] = {
        "resources": {
            "status": "unknown",
            "reason": "the source does not identify whether a resource exists",
            "evidence_refs": [payload["evidence"][0]["evidence_slot"]],
        }
    }
    parsed = ObservationPass1Draft.model_validate(payload)
    assert parsed.collection_coverage.resources.status == "unknown"


def test_condition_expression_is_a_strict_ast_without_canonical_ids() -> None:
    payload = _pass1().model_dump(mode="json")
    payload["conditions"] = [
        {
            "condition_slot": "condition-1",
            "expression": {
                "operator": "all",
                "terms": [
                    {
                        "term_kind": "object_ref",
                        "ref_kind": "entity",
                        "slot": "speaker",
                        "value": None,
                        "member_set": None,
                    }
                ],
                "condition_refs": [],
                "comparator": None,
            },
            "condition_category": "requirement",
            "evidence_slots": ["ev-1"],
        }
    ]
    valid = ObservationPass1Draft.model_validate(payload)
    snapshot = normalize_observation(valid, _pass2(), _segmentation(), _context(), now=NOW)
    condition_term = snapshot.conditions[0].expression.terms[0]
    assert condition_term.object_ref.object_ref == snapshot.entities[0].entity_id

    injected_term = _pass1().model_dump(mode="json")
    injected_term["conditions"] = json.loads(json.dumps(payload["conditions"]))
    injected_term["conditions"][0]["expression"]["terms"][0][
        "entity_id"
    ] = "entity-forbidden"
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(injected_term)

    injected_condition = _pass1().model_dump(mode="json")
    injected_condition["conditions"] = json.loads(json.dumps(payload["conditions"]))
    injected_condition["conditions"][0]["expression"][
        "condition_id"
    ] = "condition-forbidden"
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(injected_condition)

    schema = json.loads(
        (ROOT / "rules/schemas/v6/observation_pass1.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert schema["$defs"]["draft_condition_expression"][
        "additionalProperties"
    ] is False
    assert schema["$defs"]["draft_condition_term"][
        "additionalProperties"
    ] is False
    assert "entity_id" not in schema["$defs"]["draft_condition_term"][
        "properties"
    ]
    snapshot_schema = json.loads(
        (ROOT / "rules/schemas/v6/observation_snapshot.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert snapshot_schema["$defs"]["condition_expression"][
        "additionalProperties"
    ] is False
    assert snapshot_schema["$defs"]["condition_term"][
        "additionalProperties"
    ] is False
    assert "entity_id" not in snapshot_schema["$defs"]["condition_term"][
        "properties"
    ]


def test_event_and_snapshot_ids_include_time_frame_occurrence_and_evidence() -> None:
    baseline = normalize_observation(_pass1(), _pass2(), _segmentation(), _context(), now=NOW)
    variants: list[tuple[ObservationSnapshot, ObservationSnapshot]] = []

    for update in (
        {"frame": "fiction"},
        {"occurrence_assertion": "not_occurred"},
        {
            "event_time": {
                "start": (SOURCE_KNOWN + timedelta(minutes=30)).isoformat(),
                "end": None,
                "precision": "minute",
                "anchor_ref": None,
                "anchor_kind": "absolute",
                "relative_offset": None,
                "timezone": "Asia/Shanghai",
                "certainty": "high",
            }
        },
    ):
        payload = _pass1().model_dump(mode="json")
        payload["events"][0].update(update)
        variant_pass1 = ObservationPass1Draft.model_validate(payload)
        variants.append(
            (
                baseline,
                normalize_observation(variant_pass1, _pass2(), _segmentation(), _context(), now=NOW),
            )
        )
    changed_evidence_context = _context().model_copy(
        update={"evidence_known_at": {"ev-1": CUTOFF}}
    )
    variants.append(
        (
            baseline,
            normalize_observation(_pass1(), _pass2(), _segmentation(), changed_evidence_context, now=NOW),
        )
    )
    later_decision = DECISION + timedelta(minutes=1)
    later_segmentation = _segmentation().model_copy(
        update={"decision_time": later_decision}
    )
    later_context = _context().model_copy(update={"decision_time": later_decision})
    variants.append(
        (
            baseline,
            normalize_observation(
                _pass1(), _pass2(), later_segmentation, later_context, now=NOW
            ),
        )
    )
    for first, second in variants:
        assert first.events[0].event_fingerprint != second.events[0].event_fingerprint
        assert first.events[0].event_id != second.events[0].event_id
        assert first.snapshot_id != second.snapshot_id


def test_snapshot_is_deeply_immutable() -> None:
    snapshot = normalize_observation(_pass1(), _pass2(), _segmentation(), _context(), now=NOW)
    fingerprint = snapshot.fact_graph_fingerprint
    with pytest.raises(ValidationError):
        snapshot.case_id = "changed"
    with pytest.raises(TypeError):
        snapshot.entities.append(snapshot.entities[0])
    with pytest.raises(TypeError):
        snapshot.provenance["changed"] = True
    with pytest.raises(ValidationError):
        snapshot.events[0].frame = "fiction"
    assert snapshot.fact_graph_fingerprint == fingerprint


def test_source_hash_segmentation_time_and_observed_at_gates_fail_closed() -> None:
    context = _context().model_copy(update={"source_text": "不同原文"})
    with pytest.raises(ObservationNormalizationError) as hash_error:
        normalize_observation(_pass1(), _pass2(), _segmentation(), context, now=NOW)
    assert hash_error.value.code == "source_hash_mismatch"

    bad_segmentation = _segmentation().model_copy(
        update={"decision_time": DECISION + timedelta(seconds=1)}
    )
    with pytest.raises(ObservationNormalizationError) as time_error:
        normalize_observation(_pass1(), _pass2(), bad_segmentation, _context(), now=NOW)
    assert time_error.value.code == "time_order_invalid"

    late_segment = _segmentation().segments[0].model_copy(
        update={"closed_at": CUTOFF + timedelta(seconds=1)}
    )
    late_segmentation = _segmentation().model_copy(
        update={"segments": [late_segment]}
    )
    with pytest.raises(ObservationNormalizationError) as segment_time_error:
        normalize_observation(
            _pass1(), _pass2(), late_segmentation, _context(), now=NOW
        )
    assert segment_time_error.value.code == "future_evidence"

    evidence_payload = _pass1().model_dump(mode="json")
    evidence_payload["evidence"][0]["observed_at"] = (
        SOURCE_KNOWN - timedelta(seconds=1)
    ).isoformat()
    early_evidence = ObservationPass1Draft.model_validate(evidence_payload)
    with pytest.raises(ObservationNormalizationError) as observed_error:
        normalize_observation(early_evidence, _pass2(), _segmentation(), _context(), now=NOW)
    assert observed_error.value.code == "time_order_invalid"


def test_mention_spans_are_strict_and_references_fail_closed() -> None:
    payload = _pass1().model_dump(mode="json")
    payload["entities"][0]["mention_spans"] = [
        {"segment_ref": "seg-1", "start": 0, "end": 1}
    ]
    pass1 = ObservationPass1Draft.model_validate(payload)
    snapshot = normalize_observation(pass1, _pass2(), _segmentation(), _context(), now=NOW)
    assert snapshot.entities[0].mention_spans[0].segment_ref == "seg-1"
    assert snapshot.entities[0].mention_spans[0].segment_span_id == "span-s1"

    shifted_segmentation = _segmentation()
    shifted_segment = shifted_segmentation.segments[0].model_copy(
        update={
            "source_span": shifted_segmentation.segments[0].source_span.model_copy(
                update={"start": 10, "end": 11}
            )
        }
    )
    shifted_segmentation = shifted_segmentation.model_copy(
        update={"segments": [shifted_segment]}
    )
    relative_payload = _pass1().model_dump(mode="json")
    relative_payload["entities"][0]["mention_spans"] = [
        {"segment_ref": "seg-1", "start": 0, "end": 1}
    ]
    relative = ObservationPass1Draft.model_validate(relative_payload)
    relative_snapshot = normalize_observation(
        relative,
        _pass2(),
        shifted_segmentation,
        _context(),
        now=NOW,
    )
    assert relative_snapshot.entities[0].mention_spans[0].start == 10
    assert relative_snapshot.entities[0].mention_spans[0].end == 11

    injected_payload = _pass1().model_dump(mode="json")
    injected_payload["entities"][0]["mention_spans"] = [
        {
            "segment_ref": "seg-1",
            "segment_span_id": "span-s1",
            "start": 0,
            "end": 1,
            "text_sha256": raw_span_hash("甲"),
        }
    ]
    with pytest.raises(ValidationError):
        ObservationPass1Draft.model_validate(injected_payload)

    payload["entities"][0]["mention_spans"][0] = {
        "segment_ref": "seg-1",
        "start": 99,
        "end": 100,
    }
    invalid = ObservationPass1Draft.model_validate(payload)
    with pytest.raises(ObservationNormalizationError) as error:
        normalize_observation(invalid, _pass2(), _segmentation(), _context(), now=NOW)
    assert error.value.code == "span_range_invalid"


def test_missing_supporting_utterance_evidence_and_outcome_source_have_no_bare_keyerror() -> None:
    payload = _pass1().model_dump(mode="json")
    payload["events"][0]["supporting_utterance_refs"] = ["missing-utterance"]
    pass1 = ObservationPass1Draft.model_validate(payload)
    with pytest.raises(ObservationNormalizationError) as utterance_error:
        normalize_observation(pass1, _pass2(), _segmentation(), _context(), now=NOW)
    assert utterance_error.value.code == "cross_case_reference"

    evidence_payload = _pass1().model_dump(mode="json")
    evidence_payload["events"][0]["evidence_slots"] = ["missing-evidence"]
    missing_evidence = ObservationPass1Draft.model_validate(evidence_payload)
    with pytest.raises(ObservationNormalizationError) as evidence_error:
        normalize_observation(missing_evidence, _pass2(), _segmentation(), _context(), now=NOW)
    assert evidence_error.value.code == "evidence_reference_missing"

    outcome_payload = _pass1().model_dump(mode="json")
    outcome_payload["outcomes"] = [
        {
            "outcome_slot": "bad-outcome",
            "source_event_slot": "missing-event",
            "goal_proposition_slot": None,
            "effect_direction": "state_change",
            "effect_dimensions": [],
            "affected": _member().model_dump(mode="json"),
            "realized_status": "pending",
            "observed_at": None,
            "evidence_slots": ["ev-1"],
        }
    ]
    bad_outcome = ObservationPass1Draft.model_validate(outcome_payload)
    with pytest.raises(ObservationNormalizationError) as outcome_error:
        normalize_observation(bad_outcome, _pass2(), _segmentation(), _context(), now=NOW)
    assert outcome_error.value.code == "cross_reference_missing"

    member_payload = _pass1().model_dump(mode="json")
    member_payload["events"][0]["participants"][0]["member_set"][
        "unknown_members"
    ] = [
        {
            "unknown_member_id": "unknown-1",
            "kind_hint": "entity",
            "role": "target",
            "description": None,
            "count": {
                "mode": "unknown",
                "value": None,
                "min": None,
                "max": None,
            },
            "reason": None,
            "provisional_ref": None,
            "evidence_refs": ["missing-evidence"],
        }
    ]
    bad_member = ObservationPass1Draft.model_validate(member_payload)
    with pytest.raises(ObservationNormalizationError) as member_error:
        normalize_observation(bad_member, _pass2(), _segmentation(), _context(), now=NOW)
    assert member_error.value.code == "evidence_reference_missing"


def test_cross_segment_evidence_requires_discourse_relation_closure() -> None:
    segmentation = _segmentation()
    second_segment = segmentation.segments[0].model_copy(
        update={"segment_id": "seg-2", "ordinal": 1}
    )
    multi_segment = segmentation.model_copy(
        update={"segments": [*segmentation.segments, second_segment]}
    )
    payload = _pass1().model_dump(mode="json")
    payload["propositions"][0]["primary_segment_refs"] = ["seg-1"]
    payload["propositions"][0]["supporting_segment_refs"] = ["seg-2"]
    pass1 = ObservationPass1Draft.model_validate(payload)
    with pytest.raises(ObservationNormalizationError) as error:
        normalize_observation(pass1, _pass2(), multi_segment, _context(), now=NOW)
    assert error.value.code == "cross_segment_relation_missing"


def test_supporting_event_segment_and_utterance_require_relation_closure() -> None:
    segmentation = _segmentation()
    second_segment = segmentation.segments[0].model_copy(
        update={"segment_id": "seg-2", "ordinal": 1}
    )
    second_utterance = segmentation.utterances[0].model_copy(
        update={"utterance_id": "utt-2", "segment_id": "seg-2"}
    )
    segmentation = segmentation.model_copy(
        update={
            "segments": [*segmentation.segments, second_segment],
            "utterances": [*segmentation.utterances, second_utterance],
        }
    )

    segment_payload = _pass1().model_dump(mode="json")
    segment_payload["events"][0]["supporting_segment_refs"] = ["seg-2"]
    segment_pass1 = ObservationPass1Draft.model_validate(segment_payload)
    with pytest.raises(ObservationNormalizationError) as segment_error:
        normalize_observation(
            segment_pass1, _pass2(), segmentation, _context(), now=NOW
        )
    assert segment_error.value.code == "cross_segment_relation_missing"

    utterance_payload = _pass1().model_dump(mode="json")
    utterance_payload["events"][0]["supporting_utterance_refs"] = ["utt-2"]
    utterance_pass1 = ObservationPass1Draft.model_validate(utterance_payload)
    with pytest.raises(ObservationNormalizationError) as utterance_error:
        normalize_observation(
            utterance_pass1, _pass2(), segmentation, _context(), now=NOW
        )
    assert utterance_error.value.code == "cross_segment_relation_missing"


def test_claim_asserted_by_must_match_event_speaker_participant() -> None:
    pass1_payload = _pass1().model_dump(mode="json")
    pass1_payload["entities"].append(
        {
            "entity_slot": "other-speaker",
            "entity_kind": "person",
            "canonical_label": "乙",
            "aliases": [],
            "mention_spans": [],
            "external_refs": [],
            "evidence_slots": ["ev-1"],
        }
    )
    pass1 = ObservationPass1Draft.model_validate(pass1_payload)
    pass2_payload = _pass2().model_dump(mode="json")
    pass2_payload["claims"][0]["asserted_by"] = _member(
        ("entity", "other-speaker")
    ).model_dump(mode="json")
    pass2 = ObservationPass2Draft.model_validate(pass2_payload)
    snapshot = normalize_observation(
        pass1, pass2, _segmentation(), _context(), now=NOW
    )
    assert snapshot.claims[0].asserted_by.known[0].object_ref == (
        snapshot.entities[0].entity_id
    )
    assert any(
        item.review_reason == "claim_asserted_by_event_speaker_fallback"
        for item in snapshot.review_items
    )


def test_claim_speaker_must_match_primary_utterance() -> None:
    speaker_entity_id = (
        "entity-"
        + canonical_hash(
            {"case_id": "case-1", "slot": "speaker", "label": "甲"}
        )[:24]
    )
    segmentation = _segmentation()
    utterance = segmentation.utterances[0].model_copy(
        update={
            "speaker_entity_ref": FactRef(
                fact_namespace="segmentation",
                fact_id=f"ref-{speaker_entity_id}",
                object_ref=speaker_entity_id,
                schema_version="v1",
            )
        }
    )
    segmentation = segmentation.model_copy(update={"utterances": [utterance]})
    pass1_payload = _pass1().model_dump(mode="json")
    pass1_payload["entities"].append(
        {
            "entity_slot": "other-speaker",
            "entity_kind": "person",
            "canonical_label": "乙",
            "aliases": [],
            "mention_spans": [],
            "external_refs": [],
            "evidence_slots": ["ev-1"],
        }
    )
    pass1_payload["events"][0]["participants"][0]["member_set"]["known"] = [
        {
            "ref_kind": "entity",
            "slot": "other-speaker",
            "role": None,
            "qualifier": None,
        }
    ]
    pass1 = ObservationPass1Draft.model_validate(pass1_payload)
    pass2_payload = _pass2().model_dump(mode="json")
    pass2_payload["claims"][0]["asserted_by"] = _member(
        ("entity", "other-speaker")
    ).model_dump(mode="json")
    pass2 = ObservationPass2Draft.model_validate(pass2_payload)
    with pytest.raises(ObservationNormalizationError) as error:
        normalize_observation(pass1, pass2, segmentation, _context(), now=NOW)
    assert error.value.code == "speaker_consistency_mismatch"


def test_truth_and_condition_evaluation_are_decision_time_projected() -> None:
    supported = PropositionTruthRecord(
        proposition_slot="speech-prop",
        truth_status="supported",
        truth_known_at=SOURCE_KNOWN,
        truth_evaluated_at=CUTOFF,
        evidence_slots=["ev-1"],
    )
    past_context = _context().model_copy(
        update={"proposition_truth_records": [supported]}
    )
    projected = normalize_observation(
        _pass1(),
        _pass2(),
        _segmentation(),
        past_context,
        now=NOW,
    )
    proposition = projected.propositions[0]
    assert proposition.truth_status == "supported"
    assert proposition.truth_known_at == SOURCE_KNOWN
    assert proposition.truth_evaluated_at == CUTOFF
    assert proposition.truth_evidence_refs == [projected.evidence_index[0].evidence_id]

    future_truth = PropositionTruthRecord(
        proposition_slot="speech-prop",
        truth_status="contradicted",
        truth_known_at=CUTOFF + timedelta(seconds=1),
        truth_evaluated_at=CUTOFF + timedelta(seconds=1),
        evidence_slots=["ev-1"],
    )
    future_context = _context().model_copy(
        update={"proposition_truth_records": [future_truth]}
    )
    future_snapshot = normalize_observation(
        _pass1(),
        _pass2(),
        _segmentation(),
        future_context,
        now=NOW,
    )
    assert future_snapshot.propositions[0].truth_status == "unknown"
    assert future_snapshot.propositions[0].truth_evidence_refs == []
    assert any(
        "future_truth" in item for item in future_snapshot.excluded_future_refs
    )
    assert projected.snapshot_id != future_snapshot.snapshot_id

    pass1_payload = _pass1().model_dump(mode="json")
    pass1_payload["conditions"] = [
        {
            "condition_slot": "condition-1",
            "expression": {
                "operator": "all",
                "terms": [
                    {
                        "term_kind": "literal",
                        "value": "approval_required",
                        "member_set": _member().model_dump(mode="json"),
                    }
                ],
                "condition_refs": [],
                "comparator": None,
            },
            "condition_category": "requirement",
            "evidence_slots": ["ev-1"],
        }
    ]
    condition_pass1 = ObservationPass1Draft.model_validate(pass1_payload)
    condition_eval = ConditionEvaluationRecord(
        condition_slot="condition-1",
        evaluation_status=ConditionEvaluationStatus.TRUE,
        evaluated_at=CUTOFF,
        evaluation_basis=ConditionEvaluationBasis.DECISION_TIME,
        evidence_slots=["ev-1"],
    )
    condition_context = _context().model_copy(
        update={"condition_evaluations": [condition_eval]}
    )
    condition_snapshot = normalize_observation(
        condition_pass1,
        _pass2(),
        _segmentation(),
        condition_context,
        now=NOW,
    )
    assert condition_snapshot.conditions[0].evaluation_status == "true"
    assert condition_snapshot.conditions[0].evaluated_at == CUTOFF
    assert condition_snapshot.conditions[0].evaluation_basis == "decision_time"

    future_eval = ConditionEvaluationRecord(
        condition_slot="condition-1",
        evaluation_status=ConditionEvaluationStatus.TRUE,
        evaluated_at=DECISION + timedelta(seconds=1),
        evaluation_basis=ConditionEvaluationBasis.DECISION_TIME,
        evidence_slots=["ev-1"],
    )
    future_condition_snapshot = normalize_observation(
        condition_pass1,
        _pass2(),
        _segmentation(),
        _context().model_copy(update={"condition_evaluations": [future_eval]}),
        now=NOW,
    )
    assert future_condition_snapshot.conditions[0].evaluation_status == "unknown"
    assert future_condition_snapshot.conditions[0].evaluated_at is None
    assert any(
        "future_evaluation" in item
        for item in future_condition_snapshot.excluded_future_refs
    )


def test_claim_verification_evidence_only_comes_from_truth_record() -> None:
    ordinary = normalize_observation(
        _pass1(), _pass2(), _segmentation(), _context(), now=NOW
    )
    assert ordinary.claims[0].evidence_refs
    assert ordinary.claims[0].verification_evidence_refs == []

    truth = PropositionTruthRecord(
        proposition_slot="speech-prop",
        truth_status="supported",
        truth_known_at=SOURCE_KNOWN,
        truth_evaluated_at=CUTOFF,
        evidence_slots=["ev-1"],
    )
    verified = normalize_observation(
        _pass1(),
        _pass2(),
        _segmentation(),
        _context().model_copy(update={"proposition_truth_records": [truth]}),
        now=NOW,
    )
    assert verified.claims[0].verification_evidence_refs == [
        verified.evidence_index[0].evidence_id
    ]


def test_secondhand_claim_chain_requires_source_or_utterance_evidence() -> None:
    payload = _pass2().model_dump(mode="json")
    payload["claims"][0].update(
        {"commitment": "report", "presentation_mode": "reported"}
    )
    pass1_payload = _pass1().model_dump(mode="json")
    pass1_payload["events"][0]["primary_utterance_ref"] = None

    broken = normalize_observation(
        ObservationPass1Draft.model_validate(pass1_payload),
        ObservationPass2Draft.model_validate(payload),
        _segmentation(),
        _context(),
        now=NOW,
    )
    claim = broken.claims[0]
    assert claim.chain_integrity == "broken"
    assert claim.verification_evidence_refs == []
    assert any(
        item.path == f"claim.{claim.claim_id}.source_claim_id"
        for item in broken.unknown_fields
    )

    payload["claims"][0].update(
        {"commitment": "quote", "presentation_mode": "direct_quote"}
    )
    direct_quote = normalize_observation(
        ObservationPass1Draft.model_validate(pass1_payload),
        ObservationPass2Draft.model_validate(payload),
        _segmentation(),
        _context(),
        now=NOW,
    )
    assert direct_quote.claims[0].chain_integrity == "intact"


def test_decisive_program_records_require_evidence_and_valid_refs() -> None:
    with pytest.raises(ValidationError):
        PropositionTruthRecord(
            proposition_slot="speech-prop",
            truth_status="supported",
            truth_known_at=SOURCE_KNOWN,
            truth_evaluated_at=CUTOFF,
            evidence_slots=[],
        )
    with pytest.raises(ValidationError):
        ConditionEvaluationRecord(
            condition_slot="condition-1",
            evaluation_status="true",
            evaluated_at=CUTOFF,
            evaluation_basis="decision_time",
            evidence_slots=[],
        )

    bad_truth = PropositionTruthRecord(
        proposition_slot="missing-proposition",
        truth_status="supported",
        truth_known_at=SOURCE_KNOWN,
        truth_evaluated_at=CUTOFF,
        evidence_slots=["ev-1"],
    )
    with pytest.raises(ObservationNormalizationError) as truth_error:
        normalize_observation(
            _pass1(),
            _pass2(),
            _segmentation(),
            _context().model_copy(
                update={"proposition_truth_records": [bad_truth]}
            ),
            now=NOW,
        )
    assert truth_error.value.code == "cross_reference_missing"

    bad_evaluation = ConditionEvaluationRecord(
        condition_slot="missing-condition",
        evaluation_status="unknown",
        evaluated_at=CUTOFF,
        evaluation_basis="unknown",
        evidence_slots=["ev-1"],
    )
    with pytest.raises(ObservationNormalizationError) as condition_error:
        normalize_observation(
            _pass1(),
            _pass2(),
            _segmentation(),
            _context().model_copy(update={"condition_evaluations": [bad_evaluation]}),
            now=NOW,
        )
    assert condition_error.value.code == "cross_reference_missing"


def test_claim_source_missing_and_cycle_fail_closed() -> None:
    missing_payload = _pass2().model_dump(mode="json")
    missing_payload["claims"][0]["source_claim_slot"] = "missing-claim"
    missing_claim = ObservationPass2Draft.model_validate(missing_payload)
    with pytest.raises(ObservationNormalizationError) as missing_error:
        normalize_observation(
            _pass1(), missing_claim, _segmentation(), _context(), now=NOW
        )
    assert missing_error.value.code == "cross_reference_missing"

    cycle_payload = _pass2().model_dump(mode="json")
    cycle_payload["claims"][0]["source_claim_slot"] = "claim-2"
    second_claim = dict(cycle_payload["claims"][0])
    second_claim["claim_slot"] = "claim-2"
    second_claim["source_claim_slot"] = "claim-1"
    cycle_payload["claims"].append(second_claim)
    cycle_claim = ObservationPass2Draft.model_validate(cycle_payload)
    with pytest.raises(ObservationNormalizationError) as cycle_error:
        normalize_observation(
            _pass1(), cycle_claim, _segmentation(), _context(), now=NOW
        )
    assert cycle_error.value.code == "claim_chain_cycle"


def test_membership_schema_is_strict_and_rejects_arbitrary_fields() -> None:
    membership = Membership(
        membership_id="membership-1",
        member_ref=FinalObjectRef(
            ref_kind="entity",
            object_ref="entity-member",
            role=None,
        ),
        group_ref=FinalObjectRef(
            ref_kind="entity",
            object_ref="entity-group",
            role=None,
        ),
        status="active",
        entry_event_refs=[],
        exit_event_refs=[],
        terms_record_refs=[],
        rights_bundle=[],
        valid_from=SOURCE_KNOWN,
        valid_to=None,
        status_history=[
            MembershipStatusHistory(
                status="active",
                effective_at=SOURCE_KNOWN,
                known_at=SOURCE_KNOWN,
                event_ref=None,
            )
        ],
        known_at=SOURCE_KNOWN,
        evidence_refs=[],
        provenance={"source": "fixture"},
    )
    payload = membership.model_dump(mode="json")
    payload["arbitrary"] = {"nested": "object"}
    with pytest.raises(ValidationError):
        Membership.model_validate(payload)

    schema = json.loads(
        (ROOT / "rules/schemas/v6/observation_snapshot.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert schema["$defs"]["membership"]["additionalProperties"] is False
    memberships = schema["properties"]["memberships"]
    assert memberships["items"]["$ref"] == "#/$defs/membership"


def test_typed_open_arrays_are_closed_schemas() -> None:
    schema = json.loads(
        (ROOT / "rules/schemas/v6/observation_snapshot.schema.json").read_text(
            encoding="utf-8"
        )
    )
    for definition_name in (
        "permission_limit",
        "consent_status_history",
        "authorization_status_history",
        "membership_status_history",
        "permission_scope_member_evaluation",
        "permission_scope_evaluation",
        "unknown_member_count",
    ):
        assert schema["$defs"][definition_name]["additionalProperties"] is False

    with pytest.raises(ValidationError):
        PermissionLimit.model_validate(
            {"kind": "rate", "value_number": 2, "unexpected": "field"}
        )
    with pytest.raises(ValidationError):
        PermissionLimit.model_validate(
            {"kind": "mixed", "value_number": 2, "value_text": "two"}
        )
    permission_scope = schema["$defs"]["permission_scope"]
    assert "exclusions" in permission_scope["required"]


def test_observation_artifacts_are_defined_at_g1a() -> None:
    artifacts = {
        artifact.artifact_id: artifact
        for artifact in load_contract_artifacts().artifacts
    }
    for artifact_id in (
        "OBSERVATION-PASS1",
        "OBSERVATION-PASS2",
        "OBSERVATION-SNAPSHOT",
        "MEMBERSHIP",
    ):
        artifact = artifacts[artifact_id]
        assert artifact.generation_stage == "G1A"
        assert artifact.status == "defined"
        assert (ROOT / artifact.artifact_path).is_file()


def test_observation_snapshot_schema_matches_registry_requiredness() -> None:
    registry = load_contract_bundle().contract_registry.object_contracts[
        "observation_snapshot"
    ]
    assert set(ObservationSnapshot.model_fields) == set(
        registry.required_fields
    ) | set(registry.optional_fields)


def test_pass_and_core_object_models_match_registry_requiredness() -> None:
    contracts = load_contract_bundle().contract_registry.object_contracts
    for object_name, model in {
        "observation_pass1_draft": ObservationPass1Draft,
        "observation_pass2_draft": ObservationPass2Draft,
        "observation_decision_context": ObservationDecisionContext,
        "observation_case_context": ObservationCaseContext,
        "evidence_ref": EvidenceRef,
        "entity": Entity,
        "resource": Resource,
        "observation_proposition": Proposition,
        "observation_event": Event,
        "observation_outcome": Outcome,
        "observation_claim": Claim,
        "observation_consent": Consent,
        "observation_authorization": Authorization,
        "observation_condition": Condition,
        "observation_edge": Edge,
        "observation_permission_scope": ObservationPermissionScope,
        "observation_membership": Membership,
        "membership_status_history": MembershipStatusHistory,
        "permission_limit": PermissionLimit,
        "consent_status_history": ConsentStatusHistory,
        "authorization_status_history": AuthorizationStatusHistory,
        "permission_scope_member_evaluation": PermissionScopeMemberEvaluation,
        "permission_scope_evaluation": PermissionScopeEvaluation,
        "unknown_member_count": UnknownMemberCount,
        "information_withheld_link": InformationWithheldLink,
        "defense_context": DefenseContext,
        "proposition_truth_record": PropositionTruthRecord,
        "condition_evaluation_record": ConditionEvaluationRecord,
    }.items():
        contract = contracts[object_name]
        assert set(contract.required_fields) == {
            name for name in model.model_fields if model.model_fields[name].is_required()
        }
        assert set(contract.optional_fields) == {
            name for name in model.model_fields if not model.model_fields[name].is_required()
        }


def test_unregistered_action_family_falls_back_to_known_family() -> None:
    from pol2_ir.v6.observation_normalizer import _infer_action_family

    assert _infer_action_family("repost", "转载") == "exchange"
    assert _infer_action_family("", "听证") == "governance"
    assert _infer_action_family("", "倾听") == "care"
    assert _infer_action_family("gibberish", "未知动作") == "other"


def test_rule_consequence_without_condition_is_downgraded_with_warning() -> None:
    edge = DraftEdge(
        edge_slot="causal-rule",
        edge_family="causal",
        edge_type="causes",
        from_ref={"ref_kind": "event", "slot": "speech-event", "role": None},
        to_ref={"ref_kind": "proposition", "slot": "speech-prop", "role": None},
        role="cause",
        content_polarity="positive",
        consequence_kind="rule",
        realization_status="realized",
        causal_basis="mechanism",
        causal_strength="sufficient",
        evidence_slots=["ev-1"],
    )
    snapshot = normalize_observation(
        _pass1().model_copy(update={"edges": [edge]}),
        _pass2(),
        _segmentation(),
        _context(),
        now=NOW,
    )
    assert snapshot.edges[0].consequence_kind == "other"
    review = next(
        item
        for item in snapshot.review_items
        if item.review_reason == "consequence_kind_without_condition"
    )
    assert review.severity == "warning"
