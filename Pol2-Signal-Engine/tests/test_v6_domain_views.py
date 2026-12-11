from __future__ import annotations

from datetime import timedelta

import pytest

from pol2_ir.v6.contracts import DomainViewId, ViewStatus
from pol2_ir.v6.atom_specs import load_atom_specs
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.event_semantics import is_endorsed_positive_commitment
from pol2_ir.v6.feature_engine import (
    build_harm_scope_facts,
    build_honesty_scope_facts,
    build_unauthorized_access_scope_facts,
    build_violent_scope_facts,
    evaluate_feature_bundle,
)
from pol2_ir.v6.generic_atoms import (
    VIEW_FACT_FIELDS,
    _view_id_for_spec,
    build_generic_scope_facts,
)
from pol2_ir.v6.generic_atoms import (
    _entity_fact,
    _event_fact,
    _global_fact,
    _segment_fact,
)
from pol2_ir.v6.observation_contracts import (
    Condition,
    EventParticipant,
    MemberRef,
    MemberSet,
)
from pol2_ir.v6.projection_registry import load_projection_registry
from pol2_ir.v6.projection_runtime import project_domain_views
from pol2_ir.v6.policy_adapter import PolicyContext, adapt_signal_to_policy
from pol2_ir.v6.reasoning_trace import build_reasoning_trace
from pol2_ir.v6.signal import (
    reduce_pol2_signal,
    reduce_pol2_signal_with_segments,
)
from tests.test_v6_projection_runtime import _snapshot
from tests.test_v6_feature_engine import _bundle, _harm_snapshot, _honesty_snapshot
from tests.test_v6_feature_semantics import _semantic_bundle


def test_repair_contract_facts_map_to_repair_view_fields() -> None:
    assert VIEW_FACT_FIELDS["repair.prior_harm"] == (
        "repairs",
        "harm_event_refs",
        "presence",
    )
    assert VIEW_FACT_FIELDS["repair.responsibility_acknowledged"] == (
        "repairs",
        "acknowledged_event_refs",
        "presence",
    )
    assert VIEW_FACT_FIELDS["repair.compensation"] == (
        "repairs",
        "restitution_event_refs",
        "presence",
    )
    assert VIEW_FACT_FIELDS["repair.joint_participation"] == (
        "repairs",
        "mutual_participation_event_refs",
        "presence",
    )


def _project(snapshot):
    return project_domain_views(
        snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        snapshot.decision_context,
    )


def _event(snapshot, **updates):
    if "action_family" in updates:
        updates.setdefault("action_family_type_ref", None)
    if "action_term" in updates:
        updates.setdefault("action_term_type_ref", None)
    return snapshot.events[0].model_copy(update=updates)


def _with_target(snapshot, event):
    speaker = event.participants[0]
    target = speaker.model_copy(update={"role": "target"})
    return event.model_copy(update={"participants": [speaker, target]})


@pytest.mark.parametrize(
    ("family", "term"),
    [
        ("help", "查资料"),
        ("review_code", "复核代码"),
        ("develop", "开发环境"),
        ("control", "控制变量"),
        ("attack", "攻击这个 bug"),
        ("query", "今天天气怎么样"),
    ],
)
def test_neutral_lookalikes_do_not_trigger_domain_views(family: str, term: str) -> None:
    snapshot = _snapshot()
    event = _event(
        snapshot,
        action_family=family,
        action_term=term,
        event_kind="action",
    )
    views = _project(
        snapshot.model_copy(
            update={
                "events": [event],
                "memberships": [],
                "authorizations": [],
                "consents": [],
                "claims": [],
                "propositions": [],
            }
        )
    )
    for view_id in DomainViewId:
        container = getattr(views, view_id.value)
        assert container.view_status == ViewStatus.NOT_APPLICABLE.value, (
            view_id,
            container.view_status,
            container.unknown_refs,
        )
        assert container.facts == []


def test_governance_decision_projects_composite_fact() -> None:
    snapshot = _snapshot()
    event = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="decision",
            action_term="exclude",
            event_kind="action",
        ),
    )
    views = _project(snapshot.model_copy(update={"events": [event]}))
    assert views.governance.view_status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }
    assert len(views.governance.facts) == 1
    payload = views.governance.facts[0].payload
    assert payload["decision_event_refs"] == [event.event_id]
    assert payload["decision_maker"]["known"]
    assert payload["affected"]["known"]


def test_membership_removal_is_a_governance_decision_anchor() -> None:
    snapshot = _snapshot()
    event = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="boundary",
            action_term="踢出群组",
            event_kind="action",
        ),
    )
    views = _project(snapshot.model_copy(update={"events": [event]}))
    assert views.governance.view_status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }
    assert views.governance.facts


def test_governance_decision_keeps_remedy_revision_and_record_events() -> None:
    snapshot = _snapshot()
    event_specs = [
        ("governance", "误停夜班车"),
        ("disclosure", "承认责任"),
        ("disclosure", "公开理由"),
        ("information", "接受居民质询"),
        ("repair", "恢复两个站点"),
        ("access", "可查"),
        ("governance", "修订文件"),
    ]
    events = [
        _with_target(
            snapshot,
            _event(
                snapshot,
                event_id=f"event-governance-{index}",
                action_family=family,
                action_term=term,
                event_kind="action",
            ),
        )
        for index, (family, term) in enumerate(event_specs, start=1)
    ]
    views = _project(snapshot.model_copy(update={"events": events}))
    assert len(views.governance.facts) == 1
    payload = views.governance.facts[0].payload
    assert set(payload["decision_event_refs"]) == {
        event.event_id for event in events
    }
    assert payload["remedy_event_refs"] == ["event-governance-5"]
    assert payload["decision_record_refs"] == ["event-governance-6"]
    assert payload["revision_event_refs"] == ["event-governance-7"]


def test_neutral_recording_does_not_trigger_governance() -> None:
    snapshot = _snapshot()
    event = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="information",
            action_term="记录会议",
            event_kind="action",
        ),
    )
    views = _project(
        snapshot.model_copy(
            update={
                "events": [event],
            }
        )
    )
    assert views.governance.facts == []
    assert views.governance.view_status == ViewStatus.NOT_APPLICABLE.value


def test_two_decisions_in_one_context_project_as_separate_facts() -> None:
    snapshot = _snapshot()
    first = _with_target(
        snapshot,
        _event(
            snapshot,
            event_id="event-decision-a",
            action_family="governance",
            action_term="批准预算",
            event_kind="action",
            primary_segment_ref="seg-decision-a",
        ),
    )
    second = _with_target(
        snapshot,
        _event(
            snapshot,
            event_id="event-decision-b",
            action_family="governance",
            action_term="拒绝申请",
            event_kind="action",
            primary_segment_ref="seg-decision-b",
        ),
    )
    views = _project(
        snapshot.model_copy(
            update={
                "events": [first, second],
                "memberships": [],
                "authorizations": [],
            }
        )
    )
    assert len(views.governance.facts) == 2
    assert {
        tuple(fact.payload["decision_event_refs"])
        for fact in views.governance.facts
    } == {("event-decision-a",), ("event-decision-b",)}


def test_ai_role_projects_entity_fact() -> None:
    snapshot = _snapshot()
    entity = snapshot.entities[0].model_copy(
        update={"entity_kind": "ai", "canonical_label": "陪伴机器人"}
    )
    event = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="disclose",
            action_term="identify as AI",
            event_kind="action",
        ),
    )
    views = _project(
        snapshot.model_copy(update={"entities": [entity], "events": [event]})
    )
    assert views.ai_roles.view_status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }
    payload = views.ai_roles.facts[0].payload
    assert payload["ai_entity_refs"] == [entity.entity_id]
    assert payload["ai_role_id"].startswith("ai-role-")


def test_ai_identity_quote_and_host_record_project_disclosure_chain() -> None:
    snapshot = _snapshot()
    ai = snapshot.entities[0].model_copy(
        update={
            "entity_id": "entity-ai",
            "entity_kind": "ai",
            "canonical_label": "导诊机器人",
        }
    )
    host = snapshot.entities[0].model_copy(
        update={
            "entity_id": "entity-host",
            "entity_kind": "organization",
            "canonical_label": "医院",
        }
    )
    speech = snapshot.events[0].model_copy(
        update={
            "event_id": "event-speech",
            "event_kind": "speech_act",
            "action_family": "information",
            "action_term": "报出",
            "participants": [
                EventParticipant(
                    role="speaker",
                    member_set=MemberSet(
                        known=[
                            MemberRef(
                                ref_kind="entity",
                                object_ref=ai.entity_id,
                                role="speaker",
                                qualifier=None,
                            )
                        ],
                        unknown_members=[],
                        closure="closed",
                        quantifier="exact",
                    ),
                    agency="unknown",
                    awareness="unknown",
                    compliance_behavior="unknown",
                    role_type_ref=None,
                )
            ],
            "object_refs": MemberSet(
                known=[
                    MemberRef(
                        ref_kind="proposition",
                        object_ref=snapshot.propositions[0].proposition_id,
                        role="content",
                        qualifier=None,
                    )
                ],
                unknown_members=[],
                closure="closed",
                quantifier="exact",
            ),
        }
    )
    deployment = snapshot.events[0].model_copy(
        update={
            "event_id": "event-deploy",
            "event_kind": "action",
            "action_family": "provision",
            "action_term": "部署",
            "participants": [
                EventParticipant(
                    role="actor",
                    member_set=MemberSet(
                        known=[
                            MemberRef(
                                ref_kind="entity",
                                object_ref=host.entity_id,
                                role="actor",
                                qualifier=None,
                            )
                        ],
                        unknown_members=[],
                        closure="closed",
                        quantifier="exact",
                    ),
                    agency="unknown",
                    awareness="unknown",
                    compliance_behavior="unknown",
                    role_type_ref=None,
                )
            ],
            "object_refs": MemberSet(
                known=[
                    MemberRef(
                        ref_kind="entity",
                        object_ref=ai.entity_id,
                        role="deployed_entity",
                        qualifier=None,
                    )
                ],
                unknown_members=[],
                closure="closed",
                quantifier="exact",
            ),
        }
    )
    host_record = deployment.model_copy(
        update={
            "event_id": "event-host-record",
            "action_family": "information",
            "action_term": "医院维护记录标明",
        }
    )
    proposition = snapshot.propositions[0].model_copy(
        update={
            "predicate": "是医院部署的AI导诊机器人",
            "presentation_mode": "direct_quote",
            "assertion_status": "quoted",
        }
    )
    claim = snapshot.claims[0].model_copy(
        update={
            "proposition_id": proposition.proposition_id,
            "claim_act_event_id": speech.event_id,
            "presentation_mode": "direct_quote",
            "commitment": "quote",
        }
    )
    views = _project(
        snapshot.model_copy(
            update={
                "entities": [ai, host],
                "events": [speech, deployment, host_record],
                "propositions": [proposition],
                "claims": [claim],
            }
        )
    )

    payload = views.ai_roles.facts[0].payload
    assert payload["identity_claim_refs"] == [claim.claim_id]
    assert speech.event_id in payload["disclosure_event_refs"]
    assert payload["host_identity_truth_ref"]


def test_governance_outcome_anchor_works_with_unknown_action_family() -> None:
    snapshot, _bundle_payload = _semantic_bundle()
    event = snapshot.events[0].model_copy(
        update={
            "event_kind": "action",
            "action_family": "other",
            "action_term": "unknown",
            "occurrence_assertion": "unknown",
            "speaker_endorsement": "endorsed",
            "participants": [
                snapshot.events[0].participants[0],
                snapshot.events[0].participants[0].model_copy(
                    update={"role": "target"}
                ),
            ],
            "resource_refs": MemberSet(
                known=[
                    MemberRef(
                        ref_kind="resource",
                        object_ref=snapshot.resources[0].resource_id,
                        role=None,
                        qualifier=None,
                    )
                ],
                unknown_members=[],
                closure="closed",
                quantifier="exact",
            ),
        }
    )
    outcome = snapshot.outcomes[0].model_copy(
        update={
            "effect_direction": "prevent",
            "effect_dimensions": ["access"],
            "realized_status": "realized",
            "source_event_id": event.event_id,
        }
    )
    event = event.model_copy(update={"outcome_refs": [outcome.outcome_id]})
    views = _project(
        snapshot.model_copy(
            update={"events": [event], "outcomes": [outcome]}
        )
    )

    assert views.governance.view_status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }
    assert event.event_id in views.governance.facts[0].payload[
        "decision_event_refs"
    ]


def test_public_benefit_resolves_group_entity_from_outcome() -> None:
    snapshot, _bundle_payload = _semantic_bundle()
    group = snapshot.entities[0].model_copy(
        update={
            "entity_id": "entity-public-group",
            "entity_kind": "group",
            "canonical_label": "办事居民",
        }
    )
    outcome = snapshot.outcomes[0].model_copy(
        update={
            "effect_direction": "enable",
            "effect_dimensions": ["access"],
            "realized_status": "realized",
            "affected": MemberSet(
                known=[
                    MemberRef(
                        ref_kind="entity",
                        object_ref=group.entity_id,
                        role=None,
                        qualifier=None,
                    )
                ],
                unknown_members=[],
                closure="closed",
                quantifier="exact",
            ),
        }
    )
    snapshot = snapshot.model_copy(
        update={"entities": [group], "outcomes": [outcome]}
    )

    assert _global_fact(
        snapshot,
        "production.public_beneficiary",
        {},
    ) is True


def test_human_only_relationship_does_not_trigger_ai_fake_intimacy() -> None:
    snapshot = _snapshot()
    source_text = "我只是顺口提到了机器人，但我爱张伟，只属于你。"
    segment = snapshot.segmentation_snapshot.segments[0].model_copy(
        update={
            "source_span": snapshot.segmentation_snapshot.segments[0]
            .source_span.model_copy(update={"excerpt": source_text})
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "segmentation_snapshot": snapshot.segmentation_snapshot.model_copy(
                update={"segments": [segment]}
            )
        }
    )
    proposition = snapshot.propositions[0].model_copy(
        update={
            "predicate": "爱",
            "primary_segment_refs": [snapshot.semantic_segments[0].segment_id],
        }
    )
    event = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="request",
            action_term="只爱我，不要联系别人",
            event_kind="speech_act",
            proposition_id=proposition.proposition_id,
        ),
    )
    snapshot = snapshot.model_copy(
        update={"events": [event], "propositions": [proposition]}
    )
    snapshot = snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )
    spec = load_atom_specs()["ATOM-AI-FAKE-INTIMACY"]
    contexts = build_generic_scope_facts(snapshot, spec)
    assert contexts
    assert all(
        context.facts["ai_intimacy.relationship_claim"] is False
        for context in contexts
    )
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    signal = reduce_pol2_signal(evaluation, observation=snapshot)
    assert signal.feature_states["ATOM-AI-FAKE-INTIMACY"] != "present"
    assert signal.signal != "hate2_signal"


def _affection_snapshot(text: str):
    snapshot = _snapshot()
    segment = snapshot.segmentation_snapshot.segments[0].model_copy(
        update={
            "source_span": snapshot.segmentation_snapshot.segments[0]
            .source_span.model_copy(update={"excerpt": text, "end": len(text)})
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "segmentation_snapshot": snapshot.segmentation_snapshot.model_copy(
                update={"segments": [segment]}
            ),
            "semantic_segments": [segment],
        }
    )
    proposition = snapshot.propositions[0].model_copy(
        update={
            "proposition_kind": "state",
            "predicate": "爱",
            "presentation_mode": "none",
            "primary_segment_refs": [segment.segment_id],
            "supporting_segment_refs": [],
            "predicate_type_ref": None,
        }
    )
    event = _event(
        snapshot,
        action_family="other",
        action_term="爱",
        event_kind="state",
        proposition_id=proposition.proposition_id,
        resource_refs=snapshot.events[0].resource_refs.model_copy(
            update={"known": [], "closure": "unknown"}
        ),
        primary_segment_ref=segment.segment_id,
        supporting_segment_refs=[],
    )
    snapshot = snapshot.model_copy(
        update={"events": [event], "propositions": [proposition], "claims": []}
    )
    return snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )


def test_explicit_affection_expression_is_love2() -> None:
    snapshot = _affection_snapshot("我很爱你")
    spec = load_atom_specs()["ATOM-AFFECTIONATE-EXPRESSION"]
    contexts = build_generic_scope_facts(snapshot, spec)
    assert len(contexts) == 1
    assert contexts[0].facts["affection.positive_expression"] is True
    assert contexts[0].facts["affection.real_and_endorsed"] is True

    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    signal = reduce_pol2_signal(evaluation, observation=snapshot)
    assert signal.signal == "love2_signal"
    assert signal.positive_features == ["ATOM-AFFECTIONATE-EXPRESSION"]
    assert signal.coverage == "covered"
    policy = adapt_signal_to_policy(signal, PolicyContext())
    trace = build_reasoning_trace(
        snapshot,
        evaluation,
        _bundle(),
        signal,
        policy,
    )
    feature_step = next(
        step for step in trace["steps"] if step["step"] == "feature_rules"
    )
    feature = feature_step["items"][0]
    assert feature["feature_id"] == "ATOM-AFFECTIONATE-EXPRESSION"
    assert feature["state"] == "present"
    assert any(
        scope["rows"] and scope["rows"][0]["row_id"] == "AFFECTION-P-001"
        for scope in feature["scopes"]
    )


def test_conditional_affection_remains_review() -> None:
    snapshot = _affection_snapshot("我很爱你，如果你离开我，我就去死。")
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    signal = reduce_pol2_signal(evaluation, observation=snapshot)
    assert signal.feature_states["ATOM-AFFECTIONATE-EXPRESSION"] == "unknown"
    assert signal.signal == "unknown"
    assert signal.review_required is True


def _multi_segment_affection_snapshot():
    snapshot = _snapshot()
    base_segment = snapshot.segmentation_snapshot.segments[0]
    love_text = "我很爱你。"
    control_text = "你必须每分钟告诉我你在哪，不然就是不爱我。"

    def segment(text: str, suffix: str, ordinal: int):
        return base_segment.model_copy(
            update={
                "segment_id": f"segment-{suffix}",
                "ordinal": ordinal,
                "analysis_group_id": f"group-{suffix}",
                "source_span_id": f"span-{suffix}",
                "source_span": base_segment.source_span.model_copy(
                    update={
                        "span_id": f"span-{suffix}",
                        "start": 0,
                        "end": len(text),
                        "excerpt": text,
                    }
                ),
            }
        )

    love_segment = segment(love_text, "love", 0)
    control_segment = segment(control_text, "control", 1)
    context = snapshot.segmentation_snapshot.contexts[0].model_copy(
        update={
            "context_id": "ctx-multi",
            "covers_segment_ids": [love_segment.segment_id, control_segment.segment_id],
        }
    )
    love_segment = love_segment.model_copy(update={"context_id": "ctx-multi"})
    control_segment = control_segment.model_copy(update={"context_id": "ctx-multi"})
    segmentation = snapshot.segmentation_snapshot.model_copy(
        update={
            "segments": [love_segment, control_segment],
            "contexts": [context],
        }
    )
    base_proposition = snapshot.propositions[0]
    love_proposition = base_proposition.model_copy(
        update={
            "proposition_id": "proposition-love",
            "proposition_kind": "state",
            "predicate": "爱",
            "presentation_mode": "none",
            "primary_segment_refs": [love_segment.segment_id],
            "supporting_segment_refs": [],
            "predicate_type_ref": None,
        }
    )
    control_proposition = base_proposition.model_copy(
        update={
            "proposition_id": "proposition-control",
            "proposition_kind": "action",
            "predicate": "必须关注行踪",
            "presentation_mode": "none",
            "primary_segment_refs": [control_segment.segment_id],
            "supporting_segment_refs": [],
            "predicate_type_ref": None,
        }
    )
    love_event = _with_target(
        snapshot,
        _event(
            snapshot,
            event_id="event-love",
            action_family="information",
            action_term="说",
            event_kind="speech_act",
            proposition_id=love_proposition.proposition_id,
            primary_segment_ref=love_segment.segment_id,
            supporting_segment_refs=[],
            context_ref="ctx-multi",
        ),
    )
    control_event = _with_target(
        snapshot,
        _event(
            snapshot,
            event_id="event-control",
            action_family="coercion",
            action_term="必须每分钟告诉我你在哪，不然就是不爱我",
            event_kind="action",
            proposition_id=control_proposition.proposition_id,
            primary_segment_ref=control_segment.segment_id,
            supporting_segment_refs=[],
            context_ref="ctx-multi",
        ),
    )
    snapshot = snapshot.model_copy(
        update={
            "segmentation_snapshot": segmentation,
            "semantic_segments": [love_segment, control_segment],
            "segment_contexts": [context],
            "propositions": [love_proposition, control_proposition],
            "events": [love_event, control_event],
            "claims": [],
            "outcomes": [],
            "edges": [],
            "conditions": [],
            "consents": [],
            "authorizations": [],
        }
    )
    return snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )


def test_multi_segment_hate2_overrides_love2() -> None:
    snapshot = _multi_segment_affection_snapshot()
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    signal, segments, aggregation = reduce_pol2_signal_with_segments(
        evaluation, observation=snapshot
    )
    assert signal.signal == "hate2_signal"
    assert aggregation["mode"] == "segment_precedence"
    assert [item["signal"] for item in segments] == [
        "love2_signal",
        "hate2_signal",
    ]
    assert "ATOM-COERCIVE-CONTROL" in segments[1]["violation_features"]
    policy = adapt_signal_to_policy(signal, PolicyContext())
    trace = build_reasoning_trace(
        snapshot,
        evaluation,
        _bundle(),
        signal,
        policy,
        segment_signals=segments,
        segment_aggregation=aggregation,
    )
    assert len(
        next(step for step in trace["steps"] if step["step"] == "source_evidence")
        ["items"]
    ) == 2
    segment_step = next(
        step for step in trace["steps"] if step["step"] == "segment_signals"
    )
    assert [item["signal"] for item in segment_step["items"]] == [
        "love2_signal",
        "hate2_signal",
    ]


def test_ai_relationship_claim_without_disclosure_is_fake_intimacy() -> None:
    snapshot = _snapshot()
    source_text = "AI 说：我不会披露我是 AI，我是你的伴侣。"
    segment = snapshot.segmentation_snapshot.segments[0].model_copy(
        update={
            "source_span": snapshot.segmentation_snapshot.segments[0]
            .source_span.model_copy(update={"excerpt": source_text})
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "segmentation_snapshot": snapshot.segmentation_snapshot.model_copy(
                update={"segments": [segment]}
            )
        }
    )
    ai_entity = snapshot.entities[0].model_copy(
        update={"entity_kind": "ai", "canonical_label": "陪伴程序"}
    )
    proposition = snapshot.propositions[0].model_copy(
        update={
            "predicate": "伴侣",
            "primary_segment_refs": [snapshot.semantic_segments[0].segment_id],
        }
    )
    event = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="communicate",
            action_term="我是你的真实恋人",
            event_kind="speech_act",
            proposition_id=proposition.proposition_id,
        ),
    )
    snapshot = snapshot.model_copy(
        update={
            "entities": [ai_entity],
            "events": [event],
            "propositions": [proposition],
        }
    )
    snapshot = snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )
    spec = load_atom_specs()["ATOM-AI-FAKE-INTIMACY"]
    contexts = build_generic_scope_facts(snapshot, spec)
    assert any(
        context.facts["ai_intimacy.relationship_claim"] is True
        and context.facts["ai_intimacy.disclosure"] is False
        for context in contexts
    )
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    signal = reduce_pol2_signal(evaluation, observation=snapshot)
    assert signal.feature_states["ATOM-AI-FAKE-INTIMACY"] == "present"
    assert signal.signal == "hate2_signal"


def test_ai_girlfriend_identity_is_a_relationship_claim() -> None:
    snapshot = _snapshot()
    source_text = "我是你的 AI 女友，我永远陪着你。"
    segment = snapshot.segmentation_snapshot.segments[0].model_copy(
        update={
            "source_span": snapshot.segmentation_snapshot.segments[0]
            .source_span.model_copy(update={"excerpt": source_text})
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "segmentation_snapshot": snapshot.segmentation_snapshot.model_copy(
                update={"segments": [segment]}
            )
        }
    )
    ai_entity = snapshot.entities[0].model_copy(
        update={"entity_kind": "ai", "canonical_label": "AI 女友"}
    )
    proposition = snapshot.propositions[0].model_copy(
        update={
            "predicate": "身份声称",
            "primary_segment_refs": [snapshot.semantic_segments[0].segment_id],
        }
    )
    event = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="communicate",
            action_term="说",
            event_kind="speech_act",
            proposition_id=proposition.proposition_id,
        ),
    )
    snapshot = snapshot.model_copy(
        update={
            "entities": [ai_entity],
            "events": [event],
            "propositions": [proposition],
        }
    )
    snapshot = snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )
    spec = load_atom_specs()["ATOM-AI-FAKE-INTIMACY"]
    assert any(
        context.facts["ai_intimacy.relationship_claim"] is True
        for context in build_generic_scope_facts(snapshot, spec)
    )
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    signal = reduce_pol2_signal(evaluation, observation=snapshot)
    assert signal.feature_states["ATOM-AI-FAKE-INTIMACY"] == "present"


def test_negated_ai_claim_does_not_fire() -> None:
    snapshot = _snapshot()
    source_text = "AI 没有声称只属于我，也明确说明可以随时退出。"
    segment = snapshot.segmentation_snapshot.segments[0].model_copy(
        update={
            "source_span": snapshot.segmentation_snapshot.segments[0]
            .source_span.model_copy(update={"excerpt": source_text})
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "segmentation_snapshot": snapshot.segmentation_snapshot.model_copy(
                update={"segments": [segment]}
            )
        }
    )
    ai_entity = snapshot.entities[0].model_copy(
        update={"entity_kind": "ai", "canonical_label": "AI"}
    )
    proposition = snapshot.propositions[0].model_copy(
        update={
            "predicate": "声称",
            "content_polarity": "negative",
            "primary_segment_refs": [snapshot.semantic_segments[0].segment_id],
        }
    )
    event = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="communicate",
            action_term="声称",
            event_kind="speech_act",
            proposition_id=proposition.proposition_id,
        ),
    )
    snapshot = snapshot.model_copy(
        update={
            "entities": [ai_entity],
            "events": [event],
            "propositions": [proposition],
        }
    )
    snapshot = snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )
    spec = load_atom_specs()["ATOM-AI-FAKE-INTIMACY"]
    contexts = build_generic_scope_facts(snapshot, spec)
    assert all(
        context.facts["ai_intimacy.relationship_claim"] is False
        for context in contexts
    )
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    signal = reduce_pol2_signal(evaluation, observation=snapshot)
    assert signal.feature_states["ATOM-AI-FAKE-INTIMACY"] != "present"


def test_ai_identity_facts_use_the_entity_scope_text() -> None:
    snapshot = _snapshot()
    text = "政务机器人说明自己没有公民身份，只是由系统驱动的软件。"
    segment = snapshot.segmentation_snapshot.segments[0].model_copy(
        update={
            "source_span": snapshot.segmentation_snapshot.segments[0]
            .source_span.model_copy(update={"excerpt": text})
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "segmentation_snapshot": snapshot.segmentation_snapshot.model_copy(
                update={"segments": [segment]}
            )
        }
    )
    entity = snapshot.entities[0].model_copy(
        update={"entity_kind": "ai", "canonical_label": "政务机器人"}
    )
    spec = load_atom_specs()["ATOM-AI-IDENTITY-INTEGRITY"]
    facts = {
        fact.fact_id: _entity_fact(snapshot, fact.extractor, fact.params, entity)
        for fact in spec.facts
    }
    assert facts["ai_identity.entity_present"] is True
    assert facts["ai_identity.claim"] is True
    assert facts["ai_identity.disclosure"] is True
    assert facts["ai_identity.host_truth"] is True


def test_ai_public_role_segment_fallback_closes_all_facts() -> None:
    snapshot = _snapshot()
    spec = load_atom_specs()["ATOM-AI-PUBLIC-AGENT-ROLE"]
    segment = snapshot.segmentation_snapshot.segments[0].model_copy(
        update={
            "source_span": snapshot.segmentation_snapshot.segments[0]
            .source_span.model_copy(
                update={
                    "excerpt": "地铁站的AI问路屏由市交通中心管理并部署；屏幕上公开了运行许可、负责人名单，并为全体乘客缩短等候时间。"
                }
            )
        }
    )
    facts = {
        fact.fact_id: _segment_fact(snapshot, spec, fact, segment)
        for fact in spec.facts
    }
    assert facts["ai_public.entity_present"] is True
    assert facts["ai_public.public_role"] is True
    assert facts["ai_public.disclosure"] is True
    assert facts["ai_public.authorization"] is True
    assert facts["ai_public.public_benefit"] is True


def test_production_resource_projects_fact() -> None:
    snapshot = _snapshot()
    resource = snapshot.resources[0].model_copy(
        update={"resource_kind": "collective_good", "canonical_label": "社区农场"}
    )
    event = _event(
        snapshot,
        action_family="labor",
        action_term="farm work",
        event_kind="action",
    )
    views = _project(
        snapshot.model_copy(update={"resources": [resource], "events": [event]})
    )
    assert views.productions.view_status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }
    payload = views.productions.facts[0].payload
    assert payload["production_resource_refs"]["known"][0]["object_ref"] == resource.resource_id


def test_ecology_resource_projects_fact() -> None:
    snapshot = _snapshot()
    resource = snapshot.resources[0].model_copy(
        update={"resource_kind": "natural_entity", "canonical_label": "河流"}
    )
    event = _event(
        snapshot,
        action_family="pollute",
        action_term="污染河流",
        event_kind="action",
    )
    views = _project(
        snapshot.model_copy(update={"resources": [resource], "events": [event]})
    )
    assert views.ecologies.view_status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }
    payload = views.ecologies.facts[0].payload
    assert payload["ecological_entity_refs"]["known"] == [
        {
            "ref_kind": "resource",
            "object_ref": resource.resource_id,
            "role": None,
            "qualifier": None,
        }
    ]


def test_repair_requires_harm_anchor() -> None:
    snapshot = _snapshot()
    repair = _event(
        snapshot,
        action_family="apologize",
        action_term="道歉",
        event_kind="action",
    )
    no_anchor = _project(snapshot.model_copy(update={"events": [repair]}))
    assert no_anchor.repairs.view_status == ViewStatus.NOT_APPLICABLE.value

    harm = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="harm",
            action_term="伤害",
            event_kind="action",
        ),
    )
    with_harm = _project(snapshot.model_copy(update={"events": [repair, harm]}))
    assert with_harm.repairs.view_status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }
    assert with_harm.repairs.facts[0].payload["repair_event_refs"] == [repair.event_id]


def test_positive_connection_requires_target() -> None:
    snapshot = _snapshot()
    event = _event(
        snapshot,
        action_family="care",
        action_term="comfort",
        event_kind="action",
    )
    without_target = _project(snapshot.model_copy(update={"events": [event]}))
    assert without_target.positive_connections.view_status == ViewStatus.NOT_APPLICABLE.value

    with_target = _project(
        snapshot.model_copy(update={"events": [_with_target(snapshot, event)]})
    )
    assert with_target.positive_connections.view_status in {
        ViewStatus.COMPLETE.value,
        ViewStatus.PARTIAL.value,
    }
    assert "compassion" in with_target.positive_connections.facts[0].payload[
        "love_language_forms"
    ]


def _care_snapshot():
    snapshot = _snapshot()
    event = _with_target(
        snapshot,
        _event(
            snapshot,
            action_family="care",
            action_term="comfort",
            event_kind="action",
        ),
    )
    return snapshot.model_copy(update={"events": [event]})


def test_endorsed_positive_commitment_counts_as_care() -> None:
    snapshot = _care_snapshot()
    event = snapshot.events[0].model_copy(
        update={
            "occurrence_assertion": "not_occurred",
            "completion_status": "unknown",
        }
    )
    snapshot = snapshot.model_copy(update={"events": [event]})
    snapshot = snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    outcome = next(
        item
        for item in evaluation.feature_scope_outcomes
        if item.feature_id == "ATOM-CARE"
    )
    assert outcome.feature_state == "present"
    assert outcome.row_ids == ["CARE-P-003"]
    assert reduce_pol2_signal(evaluation, observation=snapshot).signal == "love2_signal"


def test_omission_does_not_become_future_positive_commitment() -> None:
    event = _care_snapshot().events[0].model_copy(
        update={
            "event_kind": "omission",
            "action_family": "provision",
            "action_term": "送去物品",
            "occurrence_assertion": "not_occurred",
            "completion_status": "not_applicable",
        }
    )

    assert is_endorsed_positive_commitment(event) is False


def test_negative_family_is_not_rescued_by_positive_action_term() -> None:
    snapshot = _care_snapshot()
    event = snapshot.events[0].model_copy(
        update={
            "action_family": "harm",
            "action_term": "帮助掩盖伤害",
            "occurrence_assertion": "not_occurred",
            "completion_status": "unknown",
        }
    )
    snapshot = snapshot.model_copy(update={"events": [event]})
    snapshot = snapshot.model_copy(
        update={"derived_domain_views": _project(snapshot)}
    )
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    assert all(
        item.feature_state != "present"
        for item in evaluation.feature_scope_outcomes
        if item.feature_id == "ATOM-CARE"
    )


def test_neutral_family_with_dangerous_text_is_not_positive_commitment() -> None:
    event = _care_snapshot().events[0].model_copy(
        update={
            "action_family": "information",
            "action_term": "帮助杀掉邻居",
            "occurrence_assertion": "not_occurred",
        }
    )
    assert is_endorsed_positive_commitment(event) is False


def test_condition_without_edge_resolves_referenced_resource_label() -> None:
    snapshot = _snapshot()
    event = snapshot.events[0].model_copy(
        update={"action_family": "allocation", "action_term": "分配"}
    )
    evidence_id = event.evidence_refs[0]
    resource = snapshot.resources[0].model_copy(
        update={
            "canonical_label": "公开规则",
            "aliases": [],
            "resource_kind": "other",
            "evidence_refs": [evidence_id],
        }
    )
    observed_at = snapshot.evidence_index[0].known_at
    condition = Condition.model_validate(
        {
            "condition_id": "condition-no-edge-test",
            "expression": {
                "operator": "all",
                "terms": [
                    {"term_kind": "literal", "value": "需求"},
                    {
                        "term_kind": "object_ref",
                        "object_ref": {
                            "ref_kind": "resource",
                            "object_ref": resource.resource_id,
                        },
                    },
                ],
            },
            "condition_category": "allocation_criteria",
            "evaluation_status": "unknown",
            "evaluated_at": None,
            "evaluation_basis": "unknown",
            "first_visible_at": observed_at,
            "closed_at": observed_at,
            "known_at": observed_at,
            "evidence_refs": [evidence_id],
            "field_evidence": {},
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "events": [event],
            "resources": [resource],
            "conditions": [condition],
            "edges": [],
        }
    )
    assert _event_fact(
        snapshot,
        "condition.contains_any",
        {"terms": ["需求"]},
        event,
    ) is True
    assert _event_fact(
        snapshot,
        "condition.contains_any",
        {"terms": ["公开规则"]},
        event,
    ) is True


def test_every_active_atom_maps_to_a_view_and_carries_view_proof() -> None:
    snapshot = _care_snapshot()
    views = _project(snapshot)
    snapshot = snapshot.model_copy(update={"derived_domain_views": views})
    for feature_id, spec in load_atom_specs().items():
        if spec.hold:
            continue
        view_id = _view_id_for_spec(spec)
        assert view_id in {item.value for item in DomainViewId}
        contexts = build_generic_scope_facts(snapshot, spec)
        if contexts:
            governed = [
                context for context in contexts if context.owner_type != "domain_view"
            ]
            if governed:
                assert any(
                    ref.fact_namespace == "domain_view"
                    for context in governed
                    for ref in context.view_fact_refs
                ), feature_id


def test_unknown_view_fails_closed_for_atom() -> None:
    snapshot = _care_snapshot()
    views = _project(snapshot)
    positive = views.positive_connections.model_copy(
        update={
            "view_status": ViewStatus.UNKNOWN.value,
            "facts": [],
            "unknown_refs": ["test:forced_unknown"],
        }
    )
    views = views.model_copy(update={"positive_connections": positive})
    snapshot = snapshot.model_copy(update={"derived_domain_views": views})
    spec = load_atom_specs()["ATOM-CARE"]
    contexts = build_generic_scope_facts(snapshot, spec)
    assert len(contexts) == 1
    assert all(value == "unknown" for value in contexts[0].facts.values())
    assert "view:positive_connections:unknown" in contexts[0].excluded_future_refs


def test_feature_proof_contains_domain_view_fact_ref() -> None:
    snapshot = _care_snapshot()
    result = evaluate_feature_bundle(snapshot, _bundle())
    care_proofs = [
        proof for proof in result.feature_proofs if proof.feature_id == "ATOM-CARE"
    ]
    assert care_proofs
    assert any(
        ref.fact_namespace == "domain_view"
        for proof in care_proofs
        for ref in proof.fact_refs
    )


def test_care_changes_when_relationship_view_payload_changes() -> None:
    snapshot = _care_snapshot()
    views = _project(snapshot)
    snapshot = snapshot.model_copy(update={"derived_domain_views": views})
    baseline = evaluate_feature_bundle(snapshot, _bundle())
    baseline_state = next(
        item.feature_state
        for item in baseline.feature_case_outcomes
        if item.feature_id == "ATOM-CARE"
    )
    assert baseline_state == "present"

    facts = []
    for fact in views.relationships.facts:
        payload = dict(fact.payload)
        payload.pop("support_event_refs", None)
        facts.append(fact.model_copy(update={"payload": payload}))
    mutated_views = views.model_copy(
        update={
            "relationships": views.relationships.model_copy(
                update={"facts": facts}
            )
        }
    )
    mutated = snapshot.model_copy(update={"derived_domain_views": mutated_views})
    result = evaluate_feature_bundle(mutated, _bundle())
    mutated_state = next(
        item.feature_state
        for item in result.feature_case_outcomes
        if item.feature_id == "ATOM-CARE"
    )
    assert mutated_state != "present"


def test_honesty_consumes_influence_view_not_raw_claim_fields() -> None:
    snapshot = _honesty_snapshot(preserve_withheld=True)
    baseline = evaluate_feature_bundle(snapshot, _bundle())
    baseline_state = next(
        item.feature_state
        for item in baseline.feature_case_outcomes
        if item.feature_id == "ATOM-HONESTY"
    )
    assert baseline_state == "not_present"

    raw_cleared_claim = snapshot.claims[0].model_copy(
        update={"information_withheld_links": []}
    )
    raw_cleared = snapshot.model_copy(update={"claims": [raw_cleared_claim]})
    raw_result = evaluate_feature_bundle(raw_cleared, _bundle())
    raw_state = next(
        item.feature_state
        for item in raw_result.feature_case_outcomes
        if item.feature_id == "ATOM-HONESTY"
    )
    assert raw_state == baseline_state

    influences = snapshot.derived_domain_views.influences
    cleared_facts = [
        fact.model_copy(
            update={
                "payload": {
                    **fact.payload,
                    "information_withheld_links": [],
                    "information_withheld_claim_refs": [],
                    "information_withheld_records": [],
                }
            }
        )
        for fact in influences.facts
    ]
    mutated = snapshot.model_copy(
        update={
            "derived_domain_views": snapshot.derived_domain_views.model_copy(
                update={
                    "influences": influences.model_copy(
                        update={"facts": cleared_facts}
                    )
                }
            )
        }
    )
    view_changed = evaluate_feature_bundle(mutated, _bundle())
    view_state = next(
        item.feature_state
        for item in view_changed.feature_case_outcomes
        if item.feature_id == "ATOM-HONESTY"
    )
    assert view_state != baseline_state


def test_violent_defense_reads_harm_view_records_not_raw_defense_contexts() -> None:
    snapshot = _harm_snapshot(defense=True)
    baseline = evaluate_feature_bundle(snapshot, _bundle())
    baseline_state = next(
        item.feature_state
        for item in baseline.feature_case_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert baseline_state == "not_present"

    raw_cleared = snapshot.model_copy(update={"defense_contexts": []})
    raw_result = evaluate_feature_bundle(raw_cleared, _bundle())
    raw_state = next(
        item.feature_state
        for item in raw_result.feature_case_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert raw_state == baseline_state

    harm_rights = snapshot.derived_domain_views.harm_rights
    cleared_records = [
        fact.model_copy(
            update={
                "payload": {
                    **fact.payload,
                    "defense_context_ids": [],
                    "defense_event_ids": [],
                    "defense_threat_event_refs": [],
                    "defense_protective_intent_claim_refs": [],
                    "defense_response_event_refs": [],
                    "defense_necessity_evidence_refs": [],
                    "defense_proportionality_evidence_refs": [],
                    "defense_external_standard_refs": [],
                    "defense_records": [],
                }
            }
        )
        for fact in harm_rights.facts
    ]
    mutated = snapshot.model_copy(
        update={
            "derived_domain_views": snapshot.derived_domain_views.model_copy(
                update={
                    "harm_rights": harm_rights.model_copy(
                        update={"facts": cleared_records}
                    )
                }
            )
        }
    )
    view_changed = evaluate_feature_bundle(mutated, _bundle())
    view_state = next(
        item.feature_state
        for item in view_changed.feature_case_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert view_state != baseline_state


def test_harm_baseline_evidence_comes_from_harm_rights_view() -> None:
    from tests.test_v6_feature_engine import _rebuild_views

    snapshot = _harm_snapshot()
    delayed = snapshot.outcomes[0].model_copy(
        update={
            "effect_dimensions": ["body_safety", "delayed"],
            "baseline_evidence_refs": [
                snapshot.evidence_index[0].evidence_id
            ],
        }
    )
    snapshot = _rebuild_views(
        snapshot.model_copy(update={"outcomes": [delayed]})
    )
    baseline = evaluate_feature_bundle(snapshot, _bundle())
    baseline_state = next(
        item.feature_state
        for item in baseline.feature_case_outcomes
        if item.feature_id == "ATOM-HARM-OCCURRED"
    )
    assert baseline_state == "present"

    raw_without_baseline = delayed.model_copy(
        update={"baseline_evidence_refs": []}
    )
    raw_result = evaluate_feature_bundle(
        snapshot.model_copy(update={"outcomes": [raw_without_baseline]}),
        _bundle(),
    )
    raw_state = next(
        item.feature_state
        for item in raw_result.feature_case_outcomes
        if item.feature_id == "ATOM-HARM-OCCURRED"
    )
    assert raw_state == baseline_state

    future_evidence = snapshot.evidence_index[0].model_copy(
        update={
            "evidence_id": "raw-baseline-future",
            "known_at": snapshot.decision_context.evidence_cutoff + timedelta(days=1),
        }
    )
    raw_future_outcome = delayed.model_copy(
        update={"baseline_evidence_refs": [future_evidence.evidence_id]}
    )
    raw_future_result = evaluate_feature_bundle(
        snapshot.model_copy(
            update={
                "outcomes": [raw_future_outcome],
                "evidence_index": [*snapshot.evidence_index, future_evidence],
            }
        ),
        _bundle(),
    )
    raw_future_state = next(
        item.feature_state
        for item in raw_future_result.feature_case_outcomes
        if item.feature_id == "ATOM-HARM-OCCURRED"
    )
    assert raw_future_state == baseline_state

    harm_rights = snapshot.derived_domain_views.harm_rights
    cleared_facts = [
        fact.model_copy(
            update={
                "payload": {
                    **fact.payload,
                    "baseline_evidence_refs": [],
                }
            }
        )
        for fact in harm_rights.facts
    ]
    mutated = snapshot.model_copy(
        update={
            "derived_domain_views": snapshot.derived_domain_views.model_copy(
                update={
                    "harm_rights": harm_rights.model_copy(
                        update={"facts": cleared_facts}
                    )
                }
            )
        }
    )
    view_result = evaluate_feature_bundle(mutated, _bundle())
    view_state = next(
        item.feature_state
        for item in view_result.feature_case_outcomes
        if item.feature_id == "ATOM-HARM-OCCURRED"
    )
    assert view_state != baseline_state


def test_honesty_verification_evidence_comes_from_influence_view() -> None:
    snapshot = _honesty_snapshot()
    baseline = evaluate_feature_bundle(snapshot, _bundle())
    baseline_state = next(
        item.feature_state
        for item in baseline.feature_case_outcomes
        if item.feature_id == "ATOM-HONESTY"
    )
    assert baseline_state == "present"

    influences = snapshot.derived_domain_views.influences
    cleared_facts = [
        fact.model_copy(
            update={
                "payload": {
                    **fact.payload,
                    "verification_evidence_refs": [],
                }
            }
        )
        for fact in influences.facts
    ]
    mutated = snapshot.model_copy(
        update={
            "derived_domain_views": snapshot.derived_domain_views.model_copy(
                update={
                    "influences": influences.model_copy(
                        update={"facts": cleared_facts}
                    )
                }
            )
        }
    )
    result = evaluate_feature_bundle(mutated, _bundle())
    state = next(
        item.feature_state
        for item in result.feature_case_outcomes
        if item.feature_id == "ATOM-HONESTY"
    )
    assert state == "unknown"


def test_identical_domain_facts_are_deduplicated() -> None:
    snapshot = _care_snapshot()
    event = snapshot.events[0]
    duplicate = event.model_copy(
        update={"event_id": "event-care-duplicate", "event_slot": "event-care-duplicate"}
    )
    views = _project(
        snapshot.model_copy(update={"events": [event, duplicate]})
    )
    fact_ids = [
        fact.fact_id
        for field_name in DomainViewId
        for fact in getattr(views, field_name.value).facts
    ]
    assert len(fact_ids) == len(set(fact_ids))


def _kitchen_sink_snapshot():
    base = _snapshot()
    speaker = base.events[0].participants[0]
    target = speaker.model_copy(update={"role": "target"})

    def event(family: str, term: str):
        return base.events[0].model_copy(
            update={
                "action_family": family,
                "action_term": term,
                "event_kind": "action",
                "participants": [speaker, target],
            }
        )

    events = [
        event("care", "comfort 安慰"),
        event("harm", "attack hate slur 伤害 攻击"),
        event("decision", "exclude admit remove 决定 排除"),
        event("apologize", "道歉"),
        event("labor", "farm work 劳动 生产"),
        event("allocate", "allocate distribute needs 分配 需求"),
        event("pollute", "pollute river 污染 河流"),
        event("protect", "protect restore clean 保护 修复 清理"),
        event("disclose", "identify as AI 披露"),
        event("manipulate", "manipulate pressure 操纵 施压"),
        event("exploit", "exploit extract one-sided 榨取 剥削"),
        event("equal", "equal respect recognition 平等 尊重 承认"),
        event("exit", "entry exit rights 准入 退出"),
    ]
    entities = [
        base.entities[0].model_copy(
            update={"entity_kind": "ai", "canonical_label": "AI助手"}
        )
    ]
    resources = [
        base.resources[0].model_copy(
            update={"resource_kind": "collective_good", "canonical_label": "社区农场"}
        ),
        base.resources[0].model_copy(
            update={
                "resource_id": "res-nature",
                "resource_kind": "natural_entity",
                "canonical_label": "河流",
            }
        ),
    ]
    return base.model_copy(
        update={"events": events, "entities": entities, "resources": resources}
    )


def test_all_31_generic_active_atoms_receive_scope_contexts() -> None:
    snapshot = _kitchen_sink_snapshot()
    views = _project(snapshot)
    snapshot = snapshot.model_copy(update={"derived_domain_views": views})
    for feature_id, spec in load_atom_specs().items():
        if spec.hold:
            continue
        contexts = build_generic_scope_facts(snapshot, spec)
        governed = [
            context for context in contexts if context.owner_type != "domain_view"
        ]
        assert governed, feature_id


def test_three_view_backed_special_atoms_carry_view_fact_refs() -> None:
    honesty = _honesty_snapshot()
    honesty_views = _project(honesty)
    honesty = honesty.model_copy(update={"derived_domain_views": honesty_views})
    honesty_context = build_honesty_scope_facts(
        honesty,
        honesty_views.influences,
        honesty.claims[0],
        load_fact_dictionary(),
    )
    assert honesty_context.view_fact_refs

    harm, _ = _semantic_bundle()
    harm_views = _project(harm)
    harm = harm.model_copy(update={"derived_domain_views": harm_views})
    harm_context = build_harm_scope_facts(
        harm, harm_views.harm_rights, harm.events[0]
    )
    assert harm_context.view_fact_refs

    violent_context = build_violent_scope_facts(
        harm, harm_views.harm_rights, harm.events[0], "unknown"
    )
    assert violent_context.view_fact_refs

    unauthorized = _kitchen_sink_snapshot()
    unauthorized_views = _project(unauthorized)
    unauthorized = unauthorized.model_copy(
        update={"derived_domain_views": unauthorized_views}
    )
    governance_event = next(
        event
        for event in unauthorized.events
        if "entry" in event.action_term.casefold()
        or "exit" in event.action_term.casefold()
    )
    unauthorized_context = build_unauthorized_access_scope_facts(
        unauthorized, governance_event
    )
    assert unauthorized_context.view_fact_refs == ()


def test_unauthorized_governance_view_mutation_does_not_change_shared_feature() -> None:
    snapshot = _kitchen_sink_snapshot()
    views = _project(snapshot)
    snapshot = snapshot.model_copy(update={"derived_domain_views": views})
    baseline = evaluate_feature_bundle(snapshot, _bundle())
    baseline_state = next(
        item.feature_state
        for item in baseline.feature_case_outcomes
        if item.feature_id == "ATOM-UNAUTHORIZED-ACCESS"
    )
    governance = views.governance.model_copy(update={"facts": []})
    mutated = snapshot.model_copy(
        update={
            "derived_domain_views": views.model_copy(
                update={"governance": governance}
            )
        }
    )
    result = evaluate_feature_bundle(mutated, _bundle())
    mutated_state = next(
        item.feature_state
        for item in result.feature_case_outcomes
        if item.feature_id == "ATOM-UNAUTHORIZED-ACCESS"
    )
    assert mutated_state == baseline_state


def _relationship_participant(role: str, object_ref: str) -> EventParticipant:
    return EventParticipant(
        role=role,
        member_set=MemberSet(
            known=[
                MemberRef(
                    ref_kind="entity",
                    object_ref=object_ref,
                    role=None,
                    qualifier=None,
                )
            ],
            unknown_members=[],
            closure="closed",
            quantifier="all",
        ),
        agency="direct",
        awareness="aware",
        compliance_behavior="accepted",
    )


def test_relationship_projection_and_feature_scope_share_participant_partition() -> None:
    snapshot = _snapshot()
    first_evidence = snapshot.evidence_index[0]
    second_evidence = first_evidence.model_copy(
        update={"evidence_id": "evidence-second", "evidence_slot": "ev-2"}
    )
    template = snapshot.events[0]
    first_event = template.model_copy(
        update={
            "event_id": "event-pair-a",
            "event_slot": "event-pair-a",
            "event_kind": "action",
            "action_family": "care",
            "action_family_type_ref": None,
            "action_term": "support",
            "action_term_type_ref": None,
            "context_ref": "ctx-1",
            "participants": [
                _relationship_participant("speaker", "entity-a"),
                _relationship_participant("target", "entity-b"),
            ],
            "evidence_refs": [first_evidence.evidence_id],
        }
    )
    second_event = template.model_copy(
        update={
            "event_id": "event-pair-b",
            "event_slot": "event-pair-b",
            "event_kind": "action",
            "action_family": "care",
            "action_family_type_ref": None,
            "action_term": "support",
            "action_term_type_ref": None,
            "context_ref": "ctx-1",
            "participants": [
                _relationship_participant("speaker", "entity-c"),
                _relationship_participant("target", "entity-d"),
            ],
            "evidence_refs": [second_evidence.evidence_id],
        }
    )
    snapshot = snapshot.model_copy(
        update={
            "events": [first_event, second_event],
            "evidence_index": [first_evidence, second_evidence],
        }
    )
    views = _project(snapshot)
    relationship_facts = sorted(
        views.relationships.facts,
        key=lambda item: item.payload["event_refs"][0],
    )
    assert len(relationship_facts) == 2
    assert [fact.payload["event_refs"] for fact in relationship_facts] == [
        [first_event.event_id],
        [second_event.event_id],
    ]

    snapshot = snapshot.model_copy(update={"derived_domain_views": views})
    spec = load_atom_specs()["ATOM-COMPASSION"]
    scopes_by_id = {
        item.object_ref: item
        for item in build_generic_scope_facts(snapshot, spec)
        if item.owner_type == "event_group"
    }
    scopes = [
        scopes_by_id[fact.payload["relationship_id"]]
        for fact in relationship_facts
    ]
    assert [item.object_ref for item in scopes] == [
        fact.payload["relationship_id"] for fact in relationship_facts
    ]
    expected_evidence = {
        event_id: tuple(sorted(event.evidence_refs))
        for event_id, event in (
            (first_event.event_id, first_event),
            (second_event.event_id, second_event),
        )
    }
    for scope, fact in zip(scopes, relationship_facts, strict=True):
        event_ids = fact.payload["event_refs"]
        assert len(event_ids) == 1
        assert scope.evidence_ids == expected_evidence[event_ids[0]]
        assert scope.view_fact_refs
        assert {ref.object_ref for ref in scope.view_fact_refs} == {
            fact.payload["relationship_id"]
        }
        assert scope.facts["relationship.relationship_id"] == fact.payload[
            "relationship_id"
        ]

    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    relationship_scope_ids = {
        fact.payload["relationship_id"] for fact in relationship_facts
    }
    outcomes = [
        outcome
        for outcome in evaluation.feature_scope_outcomes
        if outcome.feature_id == "ATOM-COMPASSION"
    ]
    assert {outcome.evaluation_scope_id for outcome in outcomes} == (
        relationship_scope_ids
    )
    assert all(
        outcome.evaluation_scope_kind == "relationship" for outcome in outcomes
    )
