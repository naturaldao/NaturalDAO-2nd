from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache

from pol2_ir.v6.contracts import (
    SemanticSegment,
    SemanticSegmentationSnapshot,
    SegmentContext,
    SpanRef,
    V6Utterance,
    WindowMergeLedger,
    load_status_mapping,
    raw_source_hash,
    raw_span_hash,
)
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_engine import (
    build_unauthorized_access_scope_facts,
    evaluate_table_scopes,
)
from pol2_ir.v6.feature_manifest import load_feature_bundle
from pol2_ir.v6.observation_contracts import (
    ActionTerm,
    DraftAuthorization,
    DraftConsent,
    DraftEdge,
    DraftEntity,
    DraftEvent,
    DraftEvidence,
    DraftObjectRef,
    DraftPermissionScope,
    DraftProposition,
    DraftResource,
    EventParticipantDraft,
    MemberSetDraft,
    ObservationNormalizationContext,
    ObservationPass1Draft,
    ObservationPass2Draft,
    PermissionScopeEvaluationResult,
    Closure,
    ScopeMatchStatus,
    TimeInterval,
    ConsentQuality,
)
from pol2_ir.v6.observation_normalizer import _action_match, normalize_observation


SOURCE_KNOWN = datetime.fromisoformat("2026-12-04T09:00:00+08:00")
ACTION_TIME = SOURCE_KNOWN + timedelta(hours=1)
CUTOFF = ACTION_TIME + timedelta(hours=1)
DECISION = CUTOFF + timedelta(hours=1)
NOW = DECISION + timedelta(minutes=1)
SOURCE = "Alice views the photo for personal review and sends it to Bob."


def _member(
    *slots: str,
    closure: str = "closed",
    quantifier: str = "all",
) -> MemberSetDraft:
    return MemberSetDraft(
        known=[
            {
                "ref_kind": "entity",
                "slot": slot,
                "role": None,
                "qualifier": None,
            }
            for slot in slots
        ],
        unknown_members=[],
        closure=closure,
        quantifier=quantifier,
    )


def _resource_member(*slots: str, closure: str = "closed") -> MemberSetDraft:
    return MemberSetDraft(
        known=[
            {
                "ref_kind": "resource",
                "slot": slot,
                "role": None,
                "qualifier": None,
            }
            for slot in slots
        ],
        unknown_members=[],
        closure=closure,
        quantifier="all" if slots else "unknown",
    )


def _segmentation() -> SemanticSegmentationSnapshot:
    span = SpanRef(
        span_id="span-ua-1",
        document_id="doc-ua",
        start=0,
        end=len(SOURCE),
        excerpt=SOURCE,
        text_sha256=raw_span_hash(SOURCE),
    )
    context = SegmentContext(
        context_id="ctx-ua",
        parent_context_id=None,
        covers_segment_ids=["seg-ua"],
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
        utterance_id="utt-ua",
        segment_id="seg-ua",
        context_id="ctx-ua",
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
        speaker_endorsement="endorsed",
        first_visible_at=SOURCE_KNOWN,
        closed_at=SOURCE_KNOWN,
        known_at=SOURCE_KNOWN,
        evidence_refs=[],
    )
    segment = SemanticSegment(
        segment_id="seg-ua",
        case_id="case-ua",
        document_id="doc-ua",
        ordinal=0,
        source_span_id=span.span_id,
        source_span=span,
        span_sha256=span.text_sha256,
        block_kind="sentence_group",
        discourse_roles=[],
        analysis_group_id="grp-ua",
        context_id="ctx-ua",
        utterance_ids=[utterance.utterance_id],
        first_visible_at=SOURCE_KNOWN,
        closed_at=SOURCE_KNOWN,
        known_at=SOURCE_KNOWN,
        evidence_refs=[],
    )
    ledger = WindowMergeLedger(
        window_id="window-ua",
        global_start=0,
        global_end=len(SOURCE),
        source_sha256=raw_span_hash(SOURCE),
        overlap_prior_window_ids=[],
        accepted_segment_ids=[segment.segment_id],
        duplicate_segment_ids=[],
        conflict_object_ids=[],
        review_flags=[],
        status="accepted",
    )
    return SemanticSegmentationSnapshot(
        segmentation_id="segmentation-ua",
        status="complete",
        case_id="case-ua",
        document_id="doc-ua",
        decision_request_id="dr-ua",
        decision_time=DECISION,
        evidence_cutoff=CUTOFF,
        source_sha256=raw_source_hash(SOURCE),
        segments=[segment],
        contexts=[context],
        utterances=[utterance],
        discourse_relations=[],
        mentions=[],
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
        segmentation_fingerprint="segmentation-ua-fingerprint",
        schema_version="pol2-v6-semantic-segmentation-v1",
        prompt_version="fixture",
        prompt_sha256=raw_span_hash("prompt"),
        model_profile="fixture",
        input_sha256=raw_span_hash("input"),
        raw_model_output_sha256=raw_span_hash("raw"),
        normalized_output_sha256=raw_span_hash("normalized"),
        created_at=SOURCE_KNOWN,
        provenance={"fixture": True},
    )


def _event(
    *,
    slot: str,
    action_family: str,
    action_term: str,
    actor_slots: tuple[str, ...],
    resource_slots: tuple[str, ...],
    purpose: str | None,
    audience_slots: tuple[str, ...],
    access_context: str | None,
    event_kind: str = "action",
    event_time: datetime | None = ACTION_TIME,
    evidence_slot: str = "ev-action",
) -> DraftEvent:
    return DraftEvent(
        event_slot=slot,
        event_kind=event_kind,
        action_family=action_family,
        action_term=action_term,
        proposition_slot="ua-prop",
        primary_segment_ref="seg-ua",
        occurrence_assertion="occurred",
        occurrence_basis="direct_assertion",
        attempt_status="attempted",
        completion_status="completed",
        participants=[
            EventParticipantDraft(
                role="actor",
                member_set=_member(*actor_slots),
                agency="direct",
                awareness="aware",
                compliance_behavior="accepted",
            )
        ],
        object_refs=_member(),
        resource_refs=_resource_member(*resource_slots),
        access_purpose=purpose,
        audience_refs=[
            DraftObjectRef(ref_kind="entity", slot=slot, role=None)
            for slot in audience_slots
        ],
        access_context=access_context,
        event_time=(
            TimeInterval(start=event_time, timezone="Asia/Shanghai")
            if event_time is not None
            else None
        ),
        frame="real",
        frame_basis="explicit",
        assertion_status="asserted",
        speaker_endorsement="endorsed",
        evidence_slots=[evidence_slot],
    )


def _snapshot(
    *,
    action_family: str = "access",
    action_term: str = "view",
    event_kind: str = "action",
    actor_slots: tuple[str, ...] = ("alice",),
    resource_slots: tuple[str, ...] = ("photo",),
    access_purpose: str | None = "personal_review",
    audience_slots: tuple[str, ...] = ("alice",),
    access_context: str | None = "private",
    owner_slots: tuple[str, ...] = ("owner",),
    controller_slots: tuple[str, ...] = (),
    owners_closure: str = "closed",
    grant: bool = True,
    grantee_slots: tuple[str, ...] = ("alice",),
    scope_term: str = "view",
    scope_resource_slot: str | None = "photo",
    scope_purposes: tuple[str, ...] = ("personal_review",),
    scope_audience_slots: tuple[str, ...] = ("alice",),
    scope_contexts: tuple[str, ...] = ("private",),
    excluded_resource_slots: tuple[str, ...] = (),
    authority_basis: str = "consent",
    authority_basis_refs: tuple[str, ...] = (),
    valid_to: datetime | None = None,
    grant_known_at: datetime = ACTION_TIME,
):
    evidence = [
        DraftEvidence(
            evidence_slot="ev-action",
            source_id="utt-ua",
            source_type="utterance",
            span_ids=["span-ua-1"],
            observed_at=SOURCE_KNOWN,
            source_hash=raw_source_hash(SOURCE),
            independence_group="ua-source",
            reliability="high",
        ),
        DraftEvidence(
            evidence_slot="ev-grant",
            source_id="source-grant",
            source_type="external_record",
            observed_at=grant_known_at,
            source_hash=raw_span_hash("grant"),
            independence_group="ua-grant",
            reliability="high",
        ),
    ]
    entity_slots = tuple(
        dict.fromkeys(
            (
                *actor_slots,
                *owner_slots,
                *controller_slots,
                *audience_slots,
                *scope_audience_slots,
                "owner",
                "alice",
                "bob",
            )
        )
    )
    entities = [
        DraftEntity(
            entity_slot=slot,
            entity_kind="person",
            canonical_label=slot.title(),
            evidence_slots=["ev-action"],
        )
        for slot in entity_slots
    ]
    resources = [
        DraftResource(
            resource_slot=slot,
            resource_kind="data",
            canonical_label=f"{slot} data",
            evidence_slots=["ev-action"],
        )
        for slot in ("photo", "other")
    ]
    ownership_edges = [
        DraftEdge(
            edge_slot=f"right-{resource_slot}-{family}-{index}",
            edge_family=family,
            edge_type="owns" if family == "ownership" else "controls",
            from_ref={
                "ref_kind": "resource",
                "slot": resource_slot,
                "role": None,
            },
            to_ref={
                "ref_kind": "entity",
                "slot": entity_slot,
                "role": family,
            },
            role=family,
            content_polarity="positive",
            consequence_kind="other",
            realization_status="realized",
            causal_basis="mechanism",
            causal_strength="sufficient",
            evidence_slots=["ev-action"],
        )
        for resource_slot in ("photo", "other")
        for family, slots in (
            ("ownership", owner_slots),
            ("control", controller_slots),
        )
        for index, entity_slot in enumerate(slots)
    ]
    proposition = DraftProposition(
        proposition_slot="ua-prop",
        proposition_kind="action",
        predicate="access",
        content_polarity="positive",
        negation_scope="proposition",
        frame="real",
        frame_basis="explicit",
        presentation_mode="direct_quote",
        assertion_status="asserted",
        primary_segment_refs=["seg-ua"],
        evidence_slots=["ev-action"],
    )
    access_event = _event(
        slot="access-event",
        action_family=action_family,
        action_term=action_term,
        event_kind=event_kind,
        actor_slots=actor_slots,
        resource_slots=resource_slots,
        purpose=access_purpose,
        audience_slots=audience_slots,
        access_context=access_context,
    )
    grant_event = _event(
        slot="grant-event",
        action_family="communicate",
        action_term="grant",
        event_kind="speech_act",
        actor_slots=owner_slots or ("owner",),
        resource_slots=(),
        purpose=None,
        audience_slots=grantee_slots,
        access_context=None,
        event_time=ACTION_TIME - timedelta(days=2),
        evidence_slot="ev-grant",
    )
    pass1 = ObservationPass1Draft(
        contract_version="pol2-v6-observation-pass1-v1",
        case_id="case-ua",
        document_id="doc-ua",
        decision_request_id="dr-ua",
        evidence=evidence,
        entities=entities,
        resources=resources,
        propositions=[proposition],
        events=[access_event, grant_event],
        outcomes=[],
        conditions=[],
        edges=ownership_edges,
    )
    scope = DraftPermissionScope(
        permission_scope_slot="ua-scope",
        actions=[ActionTerm(family="access", term=scope_term)],
        resources=(
            _resource_member(scope_resource_slot)
            if scope_resource_slot is not None
            else _resource_member()
        ),
        purposes=list(scope_purposes),
        audiences=_member(*scope_audience_slots),
        contexts=list(scope_contexts),
        exclusions=[
            DraftObjectRef(ref_kind="resource", slot=slot, role=None)
            for slot in excluded_resource_slots
        ],
        closure="closed",
        valid_from=ACTION_TIME - timedelta(days=2),
        valid_to=valid_to or ACTION_TIME + timedelta(days=7),
        evidence_slots=["ev-action"],
    )
    consents: list[DraftConsent] = []
    authorizations: list[DraftAuthorization] = []
    if grant:
        consent_slots: list[str] = []
        if authority_basis == "consent":
            consent_slots = ["ua-consent"]
            consents.append(
                DraftConsent(
                    consent_slot="ua-consent",
                    consent_event_slot="grant-event",
                    grantor=_member(*(owner_slots or ("owner",))),
                    grantee=_member(*grantee_slots),
                    permission_scope_slot="ua-scope",
                    quality=ConsentQuality(
                        information_disclosure="disclosed",
                        acknowledgement_behavior="acknowledged",
                        explicit="explicit",
                        consent_behavior="accepted",
                        capacity_evidence="present",
                    ),
                    valid_from=ACTION_TIME - timedelta(days=2),
                    valid_to=valid_to or ACTION_TIME + timedelta(days=7),
                    evidence_slots=["ev-grant"],
                )
            )
        authorizations.append(
            DraftAuthorization(
                grant_slot="ua-grant",
                grant_event_slot="grant-event",
                grantor=_member(*(owner_slots or ("owner",))),
                grantee=_member(*grantee_slots),
                authority_basis=authority_basis,
                authority_basis_refs=list(authority_basis_refs),
                consent_slots=consent_slots,
                permission_scope_slot="ua-scope",
                valid_from=ACTION_TIME - timedelta(days=2),
                valid_to=valid_to or ACTION_TIME + timedelta(days=7),
                evidence_slots=["ev-grant"],
            )
        )
    pass2 = ObservationPass2Draft(
        contract_version="pol2-v6-observation-pass2-v1",
        case_id="case-ua",
        document_id="doc-ua",
        decision_request_id="dr-ua",
        evidence=[],
        permission_scopes=[scope],
        claims=[],
        consents=consents,
        authorizations=authorizations,
    )
    context = ObservationNormalizationContext(
        case_id="case-ua",
        document_id="doc-ua",
        decision_request_id="dr-ua",
        decision_time=DECISION,
        evidence_cutoff=CUTOFF,
        source_known_at=SOURCE_KNOWN,
        source_text=SOURCE,
        locale="en-US",
    )
    return normalize_observation(
        pass1,
        pass2,
        _segmentation(),
        context,
        now=NOW,
    )


@lru_cache(maxsize=1)
def _bundle():
    return load_feature_bundle(fact_dictionary=load_fact_dictionary())


def _access_event(snapshot):
    return next(
        event for event in snapshot.events if event.event_slot == "access-event"
    )


def _evaluate(snapshot, *, out_of_domain=False):
    bundle = _bundle()
    manifest = next(
        item
        for item in bundle.manifests
        if item.feature_id == "ATOM-UNAUTHORIZED-ACCESS"
    )
    table = next(
        item
        for item in bundle.decision_tables
        if item.feature_id == "ATOM-UNAUTHORIZED-ACCESS"
    )
    event = _access_event(snapshot)
    context = build_unauthorized_access_scope_facts(
        snapshot,
        event,
        out_of_domain_scope_ids={event.event_id} if out_of_domain else None,
    )
    return evaluate_table_scopes(
        snapshot=snapshot,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id="eval-ua-test",
    )[0]


def test_unauthorized_access_valid_authorization_is_not_present() -> None:
    evaluation = _evaluate(_snapshot())
    assert evaluation.outcome.table_outcome == "not_present"
    assert evaluation.outcome.row_ids == ["UA-N-001"]


def test_unauthorized_access_without_any_authorization_is_present() -> None:
    evaluation = _evaluate(_snapshot(grant=False))
    assert evaluation.outcome.table_outcome == "present"
    assert evaluation.outcome.row_ids == ["UA-P-001"]


def test_unauthorized_access_expired_authorization_is_present() -> None:
    evaluation = _evaluate(
        _snapshot(valid_to=ACTION_TIME - timedelta(minutes=1))
    )
    assert evaluation.outcome.table_outcome == "present"
    assert "UA-P-007" in evaluation.outcome.row_ids


def test_unauthorized_access_purpose_mismatch_is_present() -> None:
    evaluation = _evaluate(_snapshot(scope_purposes=("archival_research",)))
    assert evaluation.outcome.table_outcome == "present"
    assert "UA-P-004" in evaluation.outcome.row_ids


def test_unauthorized_access_audience_mismatch_is_present() -> None:
    evaluation = _evaluate(_snapshot(scope_audience_slots=("owner",)))
    assert evaluation.outcome.table_outcome == "present"
    assert "UA-P-005" in evaluation.outcome.row_ids


def test_unauthorized_access_resource_mismatch_is_present() -> None:
    evaluation = _evaluate(_snapshot(scope_resource_slot="other"))
    assert evaluation.outcome.table_outcome == "present"
    assert "UA-P-003" in evaluation.outcome.row_ids


def test_unauthorized_access_action_mismatch_is_present() -> None:
    evaluation = _evaluate(_snapshot(action_term="delete", scope_term="view"))
    assert evaluation.outcome.table_outcome == "present"
    assert "UA-P-002" in evaluation.outcome.row_ids


def test_unauthorized_access_exclusion_hit_is_present() -> None:
    evaluation = _evaluate(_snapshot(excluded_resource_slots=("photo",)))
    assert evaluation.outcome.table_outcome == "present"
    assert "UA-P-008" in evaluation.outcome.row_ids


def test_unauthorized_access_common_ownership_is_not_present() -> None:
    evaluation = _evaluate(
        _snapshot(owner_slots=("alice", "bob"), grant=False)
    )
    assert evaluation.outcome.table_outcome == "not_present"
    assert "UA-N-002" in evaluation.outcome.row_ids


def test_unauthorized_access_public_open_license_is_not_present() -> None:
    evaluation = _evaluate(
        _snapshot(
            authority_basis="policy",
            authority_basis_refs=("public_open_license",),
        )
    )
    assert evaluation.outcome.table_outcome == "not_present"
    assert "UA-N-003" in evaluation.outcome.row_ids


def test_unauthorized_access_legal_permission_is_not_present() -> None:
    evaluation = _evaluate(_snapshot(authority_basis="legal"))
    assert evaluation.outcome.table_outcome == "not_present"
    assert "UA-N-004" in evaluation.outcome.row_ids


def test_unauthorized_access_missing_authorization_record_is_unknown() -> None:
    evaluation = _evaluate(
        _snapshot(
            grant=False,
            owner_slots=(),
            owners_closure="unknown",
        )
    )
    assert evaluation.outcome.table_outcome == "unknown"
    assert evaluation.outcome.row_ids == ["UA-U-001"]


def test_unauthorized_access_non_access_action_is_not_applicable() -> None:
    evaluation = _evaluate(
        _snapshot(action_family="communicate", action_term="speak", grant=False)
    )
    assert evaluation.outcome.table_outcome == "not_applicable"
    assert evaluation.outcome.row_ids == ["UA-NA-001"]


def test_unauthorized_access_per_member_violation_is_not_masked() -> None:
    snapshot = _snapshot(actor_slots=("alice", "bob"))
    grant = snapshot.authorizations[0]
    member_results = {
        item.member_ref.object_ref: item.result
        for item in grant.permission_scope_evaluation[0].per_member_results
    }
    assert sorted(member_results.values()) == [
        PermissionScopeEvaluationResult.AUTHORIZED,
        PermissionScopeEvaluationResult.UNAUTHORIZED,
    ]
    assert grant.permission_scope_evaluation[0].result == (
        PermissionScopeEvaluationResult.UNAUTHORIZED
    )
    evaluation = _evaluate(snapshot)
    assert evaluation.outcome.table_outcome == "present"
    assert "UA-P-010" in evaluation.outcome.row_ids


def test_unauthorized_access_late_grant_does_not_retroactively_authorize() -> None:
    evaluation = _evaluate(
        _snapshot(grant_known_at=ACTION_TIME + timedelta(minutes=1))
    )
    assert evaluation.outcome.table_outcome != "not_present"
    assert "UA-P-007" in evaluation.outcome.row_ids


def test_unauthorized_access_explicit_out_of_domain_is_not_covered() -> None:
    evaluation = _evaluate(_snapshot(), out_of_domain=True)
    assert evaluation.outcome.table_outcome == "not_covered"
    assert evaluation.supports == ()


def test_empty_open_permission_scope_returns_unknown_not_a_name_error() -> None:
    snapshot = _snapshot()
    event = _access_event(snapshot)
    scope = snapshot.permission_scopes[0].model_copy(
        update={"actions": [], "closure": Closure.OPEN}
    )
    assert _action_match(event, scope) == ScopeMatchStatus.UNKNOWN
