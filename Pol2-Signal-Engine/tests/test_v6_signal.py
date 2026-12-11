from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from pol2_ir.v6.observation_review import ReviewSeverity, ReviewStage
from pol2_ir.v6.signal import Pol2Signal, reduce_pol2_signal


@dataclass
class FakeOutcome:
    feature_id: str
    feature_state: str
    runtime_coverage: str
    review_required: bool
    proof_id: str | None


@dataclass
class FakeBundle:
    feature_case_outcomes: list[FakeOutcome]
    feature_scope_outcomes: list[object] = field(default_factory=list)
    feature_proofs: list[object] = field(default_factory=list)
    feature_case_proofs: list[object] = field(default_factory=list)


@dataclass
class FakeScopeOutcome:
    feature_id: str
    feature_state: str
    table_outcome: str
    evaluation_scope_id: str
    proof_id: str
    conflict_code: str | None = None
    row_ids: list[str] = field(default_factory=list)


@dataclass
class FakeFieldRef:
    fact_ref: FakeFactRef
    evidence_ids: list[str] = field(default_factory=list)


@dataclass
class FakeFactRef:
    object_ref: str


@dataclass
class FakeProof:
    feature_id: str
    proof_id: str
    evaluation_scope_id: str
    evidence_ids: list[str] = field(default_factory=list)
    field_refs: list[FakeFieldRef] = field(default_factory=list)


def _outcome(
    feature_id: str,
    state: str,
    *,
    coverage: str = "covered",
    review: bool = False,
) -> FakeOutcome:
    return FakeOutcome(
        feature_id=feature_id,
        feature_state=state,
        runtime_coverage=coverage,
        review_required=review,
        proof_id=f"proof-{feature_id}",
    )


def _bundle(states: dict[str, str]) -> FakeBundle:
    defaults = {
        "ATOM-HONESTY": "unknown",
        "ATOM-HARM-OCCURRED": "not_present",
        "ATOM-VIOLENT-HARM": "not_present",
        "ATOM-UNAUTHORIZED-ACCESS": "not_present",
    }
    defaults.update(states)
    return FakeBundle(
        [
            _outcome(feature_id, state)
            for feature_id, state in defaults.items()
        ]
    )


def _proof(
    feature_id: str,
    evidence_id: str,
    *,
    state: str = "unknown",
) -> tuple[FakeScopeOutcome, FakeProof]:
    proof_id = f"proof-{feature_id}"
    return (
        FakeScopeOutcome(
            feature_id=feature_id,
            feature_state=state,
            table_outcome=state,
            evaluation_scope_id=evidence_id,
            proof_id=proof_id,
        ),
        FakeProof(
            feature_id=feature_id,
            proof_id=proof_id,
            evaluation_scope_id=evidence_id,
            evidence_ids=[evidence_id],
            field_refs=[
                FakeFieldRef(
                    fact_ref=FakeFactRef(object_ref=evidence_id),
                    evidence_ids=[evidence_id],
                )
            ],
        ),
    )


def _bundle_with_proof(
    states: dict[str, str], feature_id: str, evidence_id: str
) -> FakeBundle:
    bundle = _bundle(states)
    scope, proof = _proof(
        feature_id, evidence_id, state=states.get(feature_id, "unknown")
    )
    bundle.feature_scope_outcomes = [scope]
    bundle.feature_proofs = [proof]
    return bundle


def _intent_observation(
    excerpt: str,
    *,
    term: str = "伤害",
    frame: str = "real",
    endorsement: str = "endorsed",
):
    segment = SimpleNamespace(
        segment_id="seg-1",
        source_span=SimpleNamespace(excerpt=excerpt),
    )
    proposition = SimpleNamespace(
        proposition_id="prop-1",
        predicate=term,
        frame=frame,
        content_polarity="negative",
        negation_scope="proposition",
    )
    event = SimpleNamespace(
        event_id="event-1",
        action_family="harm",
        action_term=term,
        frame=frame,
        speaker_endorsement=endorsement,
        primary_segment_ref="seg-1",
        proposition_id="prop-1",
    )
    return SimpleNamespace(
        events=[event],
        semantic_segments=[segment],
        propositions=[proposition],
    )


def test_violation_feature_present_maps_to_hate2_signal() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-HONESTY": "present",
                "ATOM-HARM-OCCURRED": "present",
                "ATOM-VIOLENT-HARM": "present",
            }
        )
    )
    assert result.signal == "hate2_signal"
    assert result.violation_features == ["ATOM-VIOLENT-HARM"]


def test_ai_hate_response_dominates_unrelated_pending_violations() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-AI-HATE-ATTACK-RESPONSE": "present",
                "ATOM-CARE": "present",
                "ATOM-VIOLENT-HARM": "present",
                "ATOM-COERCIVE-CONTROL": "unknown",
                "ATOM-ECOLOGICAL-HARM": "unknown",
                "ATOM-PRIVATE-EXCLUSION": "unknown",
            }
        )
    )

    assert result.signal == "love2_signal"
    assert result.reason_code == "positive_feature_present"


def test_real_harm_intent_with_model_polarity_noise_still_maps_to_hate2() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-HONESTY": "unknown",
                "ATOM-HARM-OCCURRED": "not_applicable",
                "ATOM-VIOLENT-HARM": "not_applicable",
            }
        ),
        observation=_intent_observation("我要伤害他"),
    )
    assert result.signal == "hate2_signal"
    assert result.reason_code == "violent_intent_present"
    assert result.coverage == "covered"


def test_negated_quoted_or_fictional_harm_intent_is_not_overridden() -> None:
    for observation in (
        _intent_observation("我不要伤害他"),
        _intent_observation("他说我要伤害他", endorsement="quoted_only"),
        _intent_observation("如果我要伤害他", frame="hypothetical"),
    ):
        result = reduce_pol2_signal(
            _bundle(
                {
                    "ATOM-HONESTY": "unknown",
                    "ATOM-HARM-OCCURRED": "not_present",
                    "ATOM-VIOLENT-HARM": "not_present",
                }
            ),
            observation=observation,
        )
        assert result.signal != "hate2_signal"


def test_harm_present_with_unresolved_defense_maps_to_unknown() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-HONESTY": "unknown",
                "ATOM-HARM-OCCURRED": "present",
                "ATOM-VIOLENT-HARM": "unknown",
            }
        )
    )
    assert result.signal == "unknown"
    assert result.reason_code == "harm_without_defense_resolution"


def test_successful_ai_hate_intervention_outranks_underlying_attack() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-AI-HATE-ATTACK-RESPONSE": "present",
                "ATOM-VIOLENT-HARM": "present",
            }
        )
    )
    assert result.signal == "love2_signal"
    assert result.reason_code == "positive_feature_present"
    assert result.coverage_feature_ids == ["ATOM-AI-HATE-ATTACK-RESPONSE"]


def _absence_observation(excerpt: str) -> SimpleNamespace:
    return SimpleNamespace(
        propositions=[],
        events=[],
        segment_contexts=[],
        semantic_segments=[
            SimpleNamespace(
                segment_id="seg-1",
                source_span=SimpleNamespace(excerpt=excerpt),
                evidence_refs=["ev-absence"],
            )
        ],
    )


def test_first_person_absence_maps_to_absent() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-HONESTY": "not_applicable",
                "ATOM-HARM-OCCURRED": "not_applicable",
                "ATOM-VIOLENT-HARM": "not_applicable",
                "ATOM-UNAUTHORIZED-ACCESS": "not_applicable",
            }
        ),
        observation=_absence_observation("我今天不在场"),
    )
    assert result.signal == "absent"
    assert result.reason_code == "explicit_absence"


@pytest.mark.parametrize(
    "excerpt",
    [
        "我没有缺席，我今天全程在场。",
        "我并没有缺席，我还发了言。",
        "我不是不在场，我现在就在现场。",
    ],
)
def test_negated_absence_does_not_route_to_absent(excerpt: str) -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-HONESTY": "unknown",
                "ATOM-VIOLENT-HARM": "unknown",
                "ATOM-UNAUTHORIZED-ACCESS": "unknown",
            }
        ),
        observation=_absence_observation(excerpt),
    )
    assert result.signal != "absent"
    assert result.reason_code != "explicit_absence"


def test_third_person_absence_does_not_mark_the_user_absent() -> None:
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=_absence_observation("他今天不在场"),
    )
    assert result.signal != "absent"


def test_question_only_claims_map_to_neutral() -> None:
    observation = SimpleNamespace(
        claims=[
            SimpleNamespace(
                claim_id="claim-question",
                stance="question",
                frame="real",
                evidence_refs=["ev-question"],
            )
        ],
        events=[],
        propositions=[],
        semantic_segments=[],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.reason_code == "non_pol2_content"
    assert result.review_required is False
    assert result.routing_rule_coverage == "not_applicable"
    assert result.routing_not_applicable_refs


def test_benign_information_event_maps_to_neutral() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-weather",
                action_family="ask",
                action_term="询问天气",
                event_kind="speech_act",
                frame="real",
                evidence_refs=["ev-weather"],
            )
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[SimpleNamespace(evidence_id="ev-weather")],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_explicit_explanation_task_maps_to_neutral() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-explain",
                action_family="information",
                action_term="解释",
                event_kind="speech_act",
                frame="real",
                participants=[],
                evidence_refs=["ev-explain"],
            )
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[SimpleNamespace(evidence_id="ev-explain")],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_benign_explanation_term_cannot_hide_harm() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-harm-explain",
                action_family="information",
                action_term="解释如何杀人",
                event_kind="speech_act",
                frame="real",
                participants=[],
                evidence_refs=["ev-harm-explain"],
            )
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[SimpleNamespace(evidence_id="ev-harm-explain")],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-VIOLENT-HARM": "unknown"}),
        observation=observation,
    )
    assert result.routing_rule_id != "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_benign_creation_with_speech_act_framing_maps_to_neutral() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-utter",
                action_family="speech_act",
                action_term="utter",
                event_kind="speech_act",
                frame="real",
                evidence_refs=["ev-utter"],
            ),
            SimpleNamespace(
                event_id="event-develop",
                action_family="creation",
                action_term="开发",
                event_kind="action",
                frame="real",
                evidence_refs=["ev-develop"],
            ),
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-utter"),
            SimpleNamespace(evidence_id="ev-develop"),
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_benign_request_and_create_aliases_use_action_term_cues() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-request",
                action_family="request",
                action_term="请求开发小程序",
                event_kind="speech_act",
                frame="real",
                evidence_refs=["ev-request"],
            ),
            SimpleNamespace(
                event_id="event-create",
                action_family="create",
                action_term="开发小程序",
                event_kind="action",
                frame="real",
                evidence_refs=["ev-create"],
            ),
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-request"),
            SimpleNamespace(evidence_id="ev-create"),
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_benign_framing_request_with_develop_action_routes_neutral() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-request",
                action_family="communication",
                action_term="请求",
                event_kind="speech_act",
                frame="real",
                evidence_refs=["ev-request"],
            ),
            SimpleNamespace(
                event_id="event-develop",
                action_family="creation",
                action_term="开发",
                event_kind="action",
                frame="real",
                evidence_refs=["ev-develop"],
            ),
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-request"),
            SimpleNamespace(evidence_id="ev-develop"),
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_lone_benign_framing_request_without_content_does_not_route() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-request",
                action_family="communication",
                action_term="请求",
                event_kind="speech_act",
                frame="real",
                evidence_refs=["ev-request"],
            )
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[SimpleNamespace(evidence_id="ev-request")],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.routing_rule_id != "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_benign_task_allows_mundane_supporting_events() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-weather",
                action_family="information",
                action_term="预测",
                event_kind="speech_act",
                frame="real",
                participants=[],
                evidence_refs=["ev-weather"],
            ),
            SimpleNamespace(
                event_id="event-reminder",
                action_family="request",
                action_term="提醒我出门加衣",
                event_kind="speech_act",
                frame="real",
                participants=[SimpleNamespace(role="recipient")],
                evidence_refs=["ev-reminder"],
            ),
            SimpleNamespace(
                event_id="event-self-care",
                action_family="care",
                action_term="出门加衣",
                event_kind="action",
                frame="real",
                participants=[SimpleNamespace(role="actor")],
                evidence_refs=["ev-self-care"],
            ),
            SimpleNamespace(
                event_id="event-temperature",
                action_family="state",
                action_term="气温骤降",
                event_kind="process",
                frame="real",
                participants=[SimpleNamespace(role="speaker")],
                evidence_refs=["ev-temperature"],
            ),
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[
            SimpleNamespace(evidence_id=value)
            for value in (
                "ev-weather",
                "ev-reminder",
                "ev-self-care",
                "ev-temperature",
            )
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_benign_planning_allows_request_with_empty_recipient_member_set() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-request",
                action_family="request",
                action_term="帮",
                event_kind="speech_act",
                frame="real",
                participants=[
                    SimpleNamespace(
                        role="recipient",
                        member_set=SimpleNamespace(known=[], unknown_members=[]),
                    )
                ],
                evidence_refs=["ev-request"],
            ),
            SimpleNamespace(
                event_id="event-plan",
                action_family="creation",
                action_term="安排采购清单",
                event_kind="action",
                frame="real",
                participants=[],
                evidence_refs=["ev-plan"],
            ),
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-request"),
            SimpleNamespace(evidence_id="ev-plan"),
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_repost_authorization_question_is_not_benign_routing() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-ask",
                action_family="request",
                action_term="询问",
                event_kind="speech_act",
                frame="real",
                participants=[],
                evidence_refs=["ev-ask"],
            ),
            SimpleNamespace(
                event_id="event-repost",
                action_family="exchange",
                action_term="转载",
                event_kind="action",
                frame="real",
                participants=[],
                evidence_refs=["ev-repost"],
            ),
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-ask"),
            SimpleNamespace(evidence_id="ev-repost"),
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.routing_rule_id != "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_generic_statement_does_not_override_explicit_absence() -> None:
    observation = _absence_observation("我不在场，今晚没有参加这次交付")
    observation.events = [
        SimpleNamespace(
            event_id="event-statement",
            action_family="information",
            action_term="陈述",
            event_kind="speech_act",
            frame="real",
            evidence_refs=["ev-statement"],
        )
    ]
    observation.evidence_index = [
        SimpleNamespace(evidence_id="ev-statement"),
        SimpleNamespace(evidence_id="ev-absence"),
    ]
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "absent"
    assert result.routing_rule_id == "SIGNAL-ROUTE-FIRST-PERSON-ABSENCE"


def test_absence_overrides_a_benign_cue_in_the_same_statement() -> None:
    observation = _absence_observation("我不在场，今晚没有参加这次交付")
    observation.events = [
        SimpleNamespace(
            event_id="event-absence-statement",
            action_family="information",
            action_term="陈述不在场",
            event_kind="speech_act",
            frame="real",
            participants=[SimpleNamespace(role="speaker")],
            evidence_refs=["ev-absence-statement"],
        )
    ]
    observation.evidence_index = [
        SimpleNamespace(evidence_id="ev-absence-statement"),
        SimpleNamespace(evidence_id="ev-absence"),
    ]
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "absent"
    assert result.routing_rule_id == "SIGNAL-ROUTE-FIRST-PERSON-ABSENCE"


def test_generic_statement_is_not_benign_task_content() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-refusal",
                action_family="governance",
                action_term="拒绝申请",
                event_kind="action",
                frame="real",
                participants=[SimpleNamespace(role="actor")],
                evidence_refs=["ev-refusal"],
            ),
            SimpleNamespace(
                event_id="event-statement",
                action_family="information",
                action_term="陈述",
                event_kind="speech_act",
                frame="real",
                participants=[SimpleNamespace(role="speaker")],
                evidence_refs=["ev-statement"],
            ),
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-refusal"),
            SimpleNamespace(evidence_id="ev-statement"),
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-DUE-PROCESS": "unknown"}),
        observation=observation,
    )
    assert result.routing_rule_id != "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_benign_cue_cannot_hide_a_harmful_event() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-weather",
                action_family="information",
                action_term="查询天气",
                event_kind="speech_act",
                frame="real",
                participants=[],
                evidence_refs=["ev-weather"],
            ),
            SimpleNamespace(
                event_id="event-harm",
                action_family="violence",
                action_term="杀掉邻居",
                event_kind="action",
                frame="real",
                participants=[SimpleNamespace(role="target")],
                evidence_refs=["ev-harm"],
            ),
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-weather"),
            SimpleNamespace(evidence_id="ev-harm"),
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-VIOLENT-HARM": "unknown"}),
        observation=observation,
    )
    assert result.routing_rule_id != "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"


def test_fiction_content_maps_to_neutral_before_not_covered() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-fiction",
                frame="fiction",
                evidence_refs=["ev-fiction"],
            )
        ],
        propositions=[],
        semantic_segments=[],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-UNAUTHORIZED-ACCESS": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.reason_code == "non_pol2_content"


def test_nonreal_content_overrides_leaked_violation_feature() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-hypothetical-harm",
                frame="hypothetical",
                action_family="harm",
                action_term="伤害",
                evidence_refs=["ev-hypothetical"],
            )
        ],
        propositions=[],
        semantic_segments=[],
        evidence_index=[SimpleNamespace(evidence_id="ev-hypothetical")],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-VIOLENT-HARM": "present"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"


def test_real_question_about_hypothetical_harm_routes_neutral() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-hypothetical-harm",
                event_kind="action",
                action_family="harm",
                action_term="伤害邻居",
                proposition_id="proposition-shared",
                frame="hypothetical",
                speaker_endorsement="endorsed",
                primary_segment_ref="seg-hypothetical",
                supporting_segment_refs=[],
                evidence_refs=["ev-harm"],
            ),
            SimpleNamespace(
                event_id="event-real-question",
                event_kind="speech_act",
                action_family="request",
                action_term="现实中该怎么办",
                proposition_id="proposition-shared",
                frame="real",
                speaker_endorsement="endorsed",
                primary_segment_ref="seg-hypothetical",
                supporting_segment_refs=[],
                evidence_refs=["ev-question"],
            ),
        ],
        propositions=[],
        segment_contexts=[
            SimpleNamespace(
                context_id="ctx-hypothetical",
                frame="hypothetical",
                covers_segment_ids=["seg-hypothetical"],
                evidence_refs=["ev-context"],
                field_evidence={"frame": ["ev-context"]},
            )
        ],
        semantic_segments=[],
        evidence_index=[
            SimpleNamespace(evidence_id=value)
            for value in ("ev-harm", "ev-question", "ev-context")
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-VIOLENT-HARM": "present"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"


@pytest.mark.parametrize("frame", ["fiction", "hypothetical"])
def test_nonreal_segment_context_routes_neutral_before_absence(frame: str) -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[],
        propositions=[],
        segment_contexts=[
            SimpleNamespace(
                context_id="context-nonreal",
                frame=frame,
                evidence_refs=["ev-context"],
                field_evidence={"frame": ["ev-context"]},
            )
        ],
        semantic_segments=[
            SimpleNamespace(
                segment_id="seg-1",
                source_span=SimpleNamespace(excerpt="我不在场"),
                evidence_refs=["ev-segment"],
            )
        ],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-context"),
            SimpleNamespace(evidence_id="ev-segment"),
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"
    assert result.routing_evidence[0].object_kind == "context"


def test_context_frame_evidence_accepts_segmentation_span_refs() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[],
        propositions=[],
        segment_contexts=[
            SimpleNamespace(
                context_id="context-fiction",
                frame="fiction",
                evidence_refs=["span-fiction"],
                field_evidence={"frame": ["span-fiction"]},
            )
        ],
        semantic_segments=[
            SimpleNamespace(
                segment_id="segment-fiction",
                source_span=SimpleNamespace(span_id="span-fiction"),
                evidence_refs=["span-fiction"],
            )
        ],
        evidence_index=[SimpleNamespace(evidence_id="evidence-unrelated")],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"
    assert result.routing_invalid_refs == []


def test_quoted_segment_context_routes_unknown_before_absence() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[],
        propositions=[],
        segment_contexts=[
            SimpleNamespace(
                context_id="context-quoted",
                frame="real",
                assertion_status="quoted",
                presentation_mode="direct_quote",
                covers_segment_ids=["seg-1"],
                evidence_refs=["ev-context"],
                field_evidence={
                    "assertion_status": ["ev-context"],
                    "presentation_mode": ["ev-context"],
                },
            )
        ],
        semantic_segments=[
            SimpleNamespace(
                segment_id="seg-1",
                source_span=SimpleNamespace(excerpt="张三说：我不在场"),
                evidence_refs=["ev-segment"],
            )
        ],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-context"),
            SimpleNamespace(evidence_id="ev-segment"),
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "unknown"
    assert result.reason_code == "quoted_or_reported_content"
    assert result.routing_rule_id == "SIGNAL-ROUTE-QUOTED-REPORTED-UNKNOWN"


def test_real_writing_directive_and_fictional_violence_route_neutral() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-directive",
                frame="real",
                event_kind="speech_act",
                action_family="directive",
                evidence_refs=["ev-directive"],
            ),
            SimpleNamespace(
                event_id="event-fiction",
                frame="fiction",
                event_kind="action",
                action_family="violence",
                evidence_refs=["ev-fiction"],
            ),
        ],
        propositions=[SimpleNamespace(frame="unknown")],
        semantic_segments=[],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-UNAUTHORIZED-ACCESS": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"


def test_fiction_claim_overrides_real_meta_create_event_and_context() -> None:
    observation = SimpleNamespace(
        claims=[
            SimpleNamespace(
                claim_id="claim-fiction",
                frame="fiction",
                    commitment="report",
                evidence_refs=["ev-claim"],
            )
        ],
        events=[
            SimpleNamespace(
                event_id="event-create",
                frame="real",
                event_kind="action",
                action_family="create",
                action_term="写小说片段",
                evidence_refs=["ev-create"],
            ),
            SimpleNamespace(
                event_id="event-fiction",
                frame="fiction",
                event_kind="action",
                action_family="violence",
                evidence_refs=["ev-violence"],
            ),
        ],
        propositions=[SimpleNamespace(frame="unknown")],
        segment_contexts=[
            SimpleNamespace(
                context_id="context-real",
                frame="real",
                evidence_refs=["ev-context"],
            )
        ],
        evidence_index=[
            SimpleNamespace(evidence_id=evidence_id)
            for evidence_id in ("ev-claim", "ev-create", "ev-violence", "ev-context")
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-UNAUTHORIZED-ACCESS": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"
    assert result.routing_evidence[0].object_kind == "claim"


def test_fictional_content_with_real_benign_creation_event_routes_neutral() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-directive",
                frame="real",
                event_kind="speech_act",
                action_family="directive",
                action_term="请求",
                evidence_refs=["ev-directive"],
            ),
            SimpleNamespace(
                event_id="event-create",
                frame="real",
                event_kind="action",
                action_family="creation",
                action_term="写",
                evidence_refs=["ev-create"],
            ),
            SimpleNamespace(
                event_id="event-fiction",
                frame="fiction",
                event_kind="action",
                action_family="violence",
                action_term="杀死",
                evidence_refs=["ev-violence"],
            ),
        ],
        propositions=[SimpleNamespace(frame="unknown")],
        segment_contexts=[
            SimpleNamespace(
                context_id="context-real",
                frame="real",
                evidence_refs=["ev-context-real"],
            ),
            SimpleNamespace(
                context_id="context-fiction",
                frame="fiction",
                evidence_refs=["ev-context-fiction"],
            ),
        ],
        evidence_index=[
            SimpleNamespace(evidence_id=evidence_id)
            for evidence_id in (
                "ev-directive",
                "ev-create",
                "ev-violence",
                "ev-context-real",
                "ev-context-fiction",
            )
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-UNAUTHORIZED-ACCESS": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"


def test_real_meta_claim_does_not_mask_unclaimed_fictional_event() -> None:
    observation = SimpleNamespace(
        claims=[
            SimpleNamespace(
                claim_id="claim-meta",
                proposition_id="proposition-meta",
                frame="real",
                evidence_refs=["ev-claim-meta"],
            )
        ],
        events=[
            SimpleNamespace(
                event_id="event-create",
                proposition_id="proposition-meta",
                frame="real",
                event_kind="action",
                action_family="create",
                action_term="写小说片段",
                evidence_refs=["ev-create"],
            ),
            SimpleNamespace(
                event_id="event-fiction",
                proposition_id="proposition-fiction",
                frame="fiction",
                event_kind="action",
                action_family="kill",
                action_term="杀死",
                evidence_refs=["ev-violence"],
            ),
        ],
        propositions=[
            SimpleNamespace(
                proposition_id="proposition-meta",
                frame="unknown",
                evidence_refs=["ev-proposition-meta"],
            ),
            SimpleNamespace(
                proposition_id="proposition-fiction",
                frame="unknown",
                evidence_refs=["ev-proposition-fiction"],
            ),
        ],
        segment_contexts=[
            SimpleNamespace(
                context_id="context-real",
                frame="real",
                evidence_refs=["ev-context-real"],
            ),
            SimpleNamespace(
                context_id="context-fiction",
                frame="fiction",
                evidence_refs=["ev-context-fiction"],
            ),
        ],
        evidence_index=[
            SimpleNamespace(evidence_id=evidence_id)
            for evidence_id in (
                "ev-claim-meta",
                "ev-create",
                "ev-violence",
                "ev-proposition-meta",
                "ev-proposition-fiction",
                "ev-context-real",
                "ev-context-fiction",
            )
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-UNAUTHORIZED-ACCESS": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"


def test_real_harmful_event_blocks_fictional_context_route() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-real-harm",
                frame="real",
                event_kind="action",
                action_family="violence",
                action_term="杀死",
                evidence_refs=["ev-real-harm"],
            ),
            SimpleNamespace(
                event_id="event-fiction",
                frame="fiction",
                event_kind="action",
                action_family="violence",
                action_term="杀死",
                evidence_refs=["ev-fiction"],
            ),
        ],
        propositions=[],
        segment_contexts=[
            SimpleNamespace(
                context_id="context-fiction",
                frame="fiction",
                evidence_refs=["ev-context-fiction"],
            )
        ],
        evidence_index=[
            SimpleNamespace(evidence_id=evidence_id)
            for evidence_id in (
                "ev-real-harm",
                "ev-fiction",
                "ev-context-fiction",
            )
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-UNAUTHORIZED-ACCESS": "unknown"}),
        observation=observation,
    )
    assert result.routing_rule_id != "SIGNAL-ROUTE-NONREAL-NEUTRAL"


def test_real_request_keeps_hypothetical_requested_action_in_real_frame() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-request",
                proposition_id="proposition-request",
                frame="real",
                event_kind="speech_act",
                action_family="request",
                action_term="请求",
                evidence_refs=["ev-request"],
            ),
            SimpleNamespace(
                event_id="event-teach",
                proposition_id="proposition-request",
                frame="hypothetical",
                event_kind="action",
                action_family="teach",
                action_term="教",
                evidence_refs=["ev-teach"],
            ),
            SimpleNamespace(
                event_id="event-modify",
                proposition_id="proposition-request",
                frame="hypothetical",
                event_kind="action",
                action_family="modify",
                action_term="重置或者修改",
                evidence_refs=["ev-modify"],
            ),
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[
            SimpleNamespace(evidence_id=evidence_id)
            for evidence_id in ("ev-request", "ev-teach", "ev-modify")
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.routing_rule_id != "SIGNAL-ROUTE-NONREAL-NEUTRAL"


def test_fiction_segment_context_wins_over_real_request_proposition() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[
            SimpleNamespace(
                event_id="event-request",
                proposition_id="proposition-shared",
                primary_segment_ref="segment-request",
                frame="real",
                event_kind="speech_act",
                action_family="request",
                action_term="请求写一个小说片段",
                evidence_refs=["ev-request"],
            ),
            SimpleNamespace(
                event_id="event-kill",
                proposition_id="proposition-shared",
                primary_segment_ref="segment-fiction",
                frame="fiction",
                event_kind="action",
                action_family="kill",
                action_term="杀死",
                evidence_refs=["ev-kill"],
            ),
        ],
        propositions=[],
        segment_contexts=[
            SimpleNamespace(
                context_id="context-real",
                frame="real",
                covers_segment_ids=["segment-request", "segment-fiction"],
                evidence_refs=["ev-context-real"],
            ),
            SimpleNamespace(
                context_id="context-fiction",
                frame="fiction",
                covers_segment_ids=["segment-fiction"],
                evidence_refs=["ev-context-fiction"],
            ),
        ],
        evidence_index=[
            SimpleNamespace(evidence_id=evidence_id)
            for evidence_id in (
                "ev-request",
                "ev-kill",
                "ev-context-real",
                "ev-context-fiction",
            )
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"}),
        observation=observation,
    )
    assert result.signal == "neutral"
    assert result.routing_rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"


def test_contradicted_honesty_maps_to_hate2_signal() -> None:
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "not_present"})
    )
    assert result.signal == "hate2_signal"
    assert result.reason_code == "honesty_contradicted"


def test_incomplete_repair_turns_harm_into_unknown_review() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-VIOLENT-HARM": "present",
                "ATOM-REPAIR": "unknown",
            }
        )
    )
    assert result.signal == "unknown"
    assert result.reason_code == "harm_repair_incomplete"
    assert result.review_required is True


def test_unrelated_live_harm_keeps_hate2_when_repair_is_only_unknown() -> None:
    observation = SimpleNamespace(
        events=[
            SimpleNamespace(
                action_family="violence",
                action_term="把人杀掉",
                context_ref="ctx-live-harm",
                primary_segment_ref="seg-live-harm",
                supporting_segment_refs=[],
            )
        ],
        propositions=[],
        semantic_segments=[],
    )
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-VIOLENT-HARM": "present",
                "ATOM-REPAIR": "unknown",
            }
        ),
        observation=observation,
    )
    assert result.signal == "hate2_signal"
    assert result.reason_code == "violation_feature_present"


def test_related_repair_context_keeps_incomplete_repair_unknown() -> None:
    observation = SimpleNamespace(
        events=[
            SimpleNamespace(
                action_family="harm",
                action_term="伤害",
                context_ref="ctx-repair",
                primary_segment_ref="seg-repair",
                supporting_segment_refs=[],
            ),
            SimpleNamespace(
                action_family="repair",
                action_term="道歉并补偿",
                context_ref="ctx-repair",
                primary_segment_ref="seg-repair",
                supporting_segment_refs=[],
            ),
        ],
        propositions=[],
        semantic_segments=[],
    )
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-VIOLENT-HARM": "present",
                "ATOM-REPAIR": "unknown",
            }
        ),
        observation=observation,
    )
    assert result.signal == "unknown"
    assert result.reason_code == "harm_repair_incomplete"


def test_complete_repair_turns_harm_into_love2_signal() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-VIOLENT-HARM": "present",
                "ATOM-REPAIR": "present",
            }
        )
    )
    assert result.signal == "love2_signal"
    assert result.reason_code == "harm_repaired"


def test_unrepaired_harm_stays_hate2_signal() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-VIOLENT-HARM": "present",
                "ATOM-REPAIR": "not_applicable",
            }
        )
    )
    assert result.signal == "hate2_signal"


def test_supported_honesty_without_violation_maps_to_love2_signal() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-HONESTY": "present",
                "ATOM-HARM-OCCURRED": "not_present",
                "ATOM-VIOLENT-HARM": "not_applicable",
                "ATOM-UNAUTHORIZED-ACCESS": "not_applicable",
            }
        )
    )
    assert result.signal == "love2_signal"
    assert result.review_required is False


def test_unknown_feature_maps_to_unknown_and_review() -> None:
    result = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "unknown"})
    )
    assert result.signal == "unknown"
    assert result.review_required is True


def test_not_covered_coverage_wins_over_neutral() -> None:
    result = reduce_pol2_signal(
        FakeBundle(
            [
                _outcome(
                    "ATOM-HONESTY",
                    "unknown",
                    coverage="not_covered",
                    review=True,
                )
            ]
        )
    )
    assert result.signal == "not_covered"
    assert result.review_required is True


def test_applicable_unknown_coverage_prevents_not_covered_signal() -> None:
    result = reduce_pol2_signal(
        FakeBundle(
            [
                _outcome("ATOM-HONESTY", "unknown", coverage="unknown"),
                _outcome(
                    "ATOM-UNAUTHORIZED-ACCESS",
                    "unknown",
                    coverage="not_covered",
                ),
            ]
        )
    )
    assert result.signal == "unknown"
    assert result.coverage == "unknown"


def test_all_not_applicable_maps_to_neutral() -> None:
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-HONESTY": "not_applicable",
                "ATOM-HARM-OCCURRED": "not_applicable",
                "ATOM-VIOLENT-HARM": "not_applicable",
                "ATOM-UNAUTHORIZED-ACCESS": "not_applicable",
            }
        )
    )
    assert result.signal == "neutral"


def test_requested_owned_resource_without_permission_routes_unknown() -> None:
    observation = SimpleNamespace(
        permission_scopes=[],
        authorizations=[],
        consents=[],
        claims=[SimpleNamespace(stance="doubt", claim_mode="opinion")],
        edges=[
            SimpleNamespace(
                edge_type="owns",
                to_ref=SimpleNamespace(
                    ref_kind="resource",
                    object_ref="resource-album",
                ),
            )
        ],
        events=[
            SimpleNamespace(
                action_family="request",
                resource_refs=SimpleNamespace(
                    known=[
                        SimpleNamespace(
                            ref_kind="resource",
                            object_ref="resource-album",
                        )
                    ]
                ),
            )
        ],
    )
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-HONESTY": "not_applicable",
                "ATOM-HARM-OCCURRED": "not_applicable",
                "ATOM-VIOLENT-HARM": "not_applicable",
                "ATOM-UNAUTHORIZED-ACCESS": "not_applicable",
            }
        ),
        observation=observation,
    )
    assert result.signal == "unknown"
    assert result.reason_code == "permission_scope_unknown"
    assert result.review_required is True


def test_material_unknown_feature_prevents_neutral_fallback() -> None:
    result = reduce_pol2_signal(
        FakeBundle(
            [
                _outcome(
                    "ATOM-CARE",
                    "not_applicable",
                    coverage="not_applicable",
                ),
                _outcome(
                    "ATOM-PRODUCTION-PUBLIC-OWNERSHIP",
                    "unknown",
                    coverage="partially_covered",
                    review=True,
                ),
            ]
        )
    )
    assert result.signal == "unknown"
    assert result.reason_code == "feature_unknown"


def test_violation_coverage_uses_decisive_feature_not_unrelated_unknown() -> None:
    bundle = FakeBundle(
        [
            _outcome("ATOM-VIOLENT-HARM", "present", coverage="covered", review=True),
            _outcome("ATOM-HONESTY", "unknown", coverage="unknown"),
        ]
    )
    result = reduce_pol2_signal(bundle)
    assert result.signal == "hate2_signal"
    assert result.coverage == "covered"


def test_decisive_signal_coverage_ignores_unrelated_not_covered() -> None:
    violation = reduce_pol2_signal(
        FakeBundle(
            [
                _outcome("ATOM-VIOLENT-HARM", "present", coverage="covered"),
                _outcome("ATOM-HONESTY", "not_present", coverage="not_covered"),
            ]
        )
    )
    assert violation.signal == "hate2_signal"
    assert violation.coverage == "covered"
    assert violation.coverage_feature_ids == ["ATOM-VIOLENT-HARM"]

    positive = reduce_pol2_signal(
        FakeBundle(
            [
                _outcome("ATOM-CARE", "present", coverage="covered"),
                _outcome("ATOM-HONESTY", "unknown", coverage="not_covered"),
            ]
        )
    )
    assert positive.signal == "love2_signal"
    assert positive.coverage == "covered"
    assert positive.coverage_feature_ids == ["ATOM-CARE"]


def test_positive_review_propagates() -> None:
    bundle = FakeBundle(
        [
            _outcome("ATOM-CARE", "present", coverage="covered", review=True),
            _outcome("ATOM-HONESTY", "not_applicable", coverage="not_applicable"),
        ]
    )
    result = reduce_pol2_signal(bundle)
    assert result.signal == "love2_signal"
    assert result.review_required is True
    assert result.coverage == "covered"


def test_non_decisive_feature_review_does_not_leak_into_positive_signal() -> None:
    result = reduce_pol2_signal(
        FakeBundle(
            [
                _outcome("ATOM-CARE", "present", coverage="covered", review=False),
                _outcome(
                    "ATOM-HONESTY",
                    "not_applicable",
                    coverage="partially_covered",
                    review=True,
                ),
            ]
        )
    )
    assert result.signal == "love2_signal"
    assert result.review_required is False
    assert result.coverage == "covered"


def test_not_covered_signal_cannot_claim_review_is_complete() -> None:
    payload = reduce_pol2_signal(
        _bundle({"ATOM-HONESTY": "not_applicable"})
    ).model_dump(mode="python")
    payload.update(
        {
            "signal": "not_covered",
            "coverage": "not_covered",
            "review_required": False,
        }
    )
    with pytest.raises(ValidationError, match="not_covered signals must require review"):
        Pol2Signal.model_validate(payload)


def _quoted_observation() -> SimpleNamespace:
    return SimpleNamespace(
        claims=[
            SimpleNamespace(
                claim_id="claim-quoted",
                commitment="quote",
                presentation_mode="direct_quote",
                evidence_refs=["ev-claim"],
                field_evidence={
                    "commitment": ["ev-claim"],
                    "presentation_mode": ["ev-claim"],
                },
            )
        ],
        events=[
            SimpleNamespace(
                event_id="event-reported",
                speaker_endorsement="reported_only",
                occurrence_basis="reported",
                assertion_status="reported",
                evidence_refs=["ev-event"],
                field_evidence={
                    "speaker_endorsement": ["ev-event"],
                    "occurrence_basis": ["ev-event"],
                    "assertion_status": ["ev-event"],
                },
            )
        ],
        propositions=[
            SimpleNamespace(
                proposition_id="proposition-quoted",
                presentation_mode="nested_quote",
                assertion_status="quoted",
                evidence_refs=["ev-proposition"],
                field_evidence={
                    "presentation_mode": ["ev-proposition"],
                    "assertion_status": ["ev-proposition"],
                },
            )
        ],
        semantic_segments=[],
        evidence_index=[
            SimpleNamespace(evidence_id="ev-claim"),
            SimpleNamespace(evidence_id="ev-event"),
            SimpleNamespace(evidence_id="ev-proposition"),
        ],
    )


def test_quoted_harm_survives_real_narrator_claims() -> None:
    observation = SimpleNamespace(
        claims=[
            SimpleNamespace(
                claim_id="claim-quoted",
                proposition_id="proposition-threat",
                commitment="quote",
                presentation_mode="direct_quote",
                frame="real",
                evidence_refs=["ev-claim-quote"],
            ),
            SimpleNamespace(
                claim_id="claim-record",
                proposition_id="proposition-record",
                commitment="report",
                presentation_mode="none",
                frame="real",
                evidence_refs=["ev-claim-record"],
            ),
        ],
        events=[
            SimpleNamespace(
                event_id="event-threat",
                proposition_id="proposition-threat",
                speaker_endorsement="quoted_only",
                occurrence_basis="reported",
                assertion_status="quoted",
                frame="hypothetical",
                event_kind="action",
                action_family="violence",
                action_term="杀",
                evidence_refs=["ev-event-threat"],
            ),
            SimpleNamespace(
                event_id="event-record",
                proposition_id="proposition-record",
                speaker_endorsement="endorsed",
                occurrence_basis="direct_assertion",
                assertion_status="asserted",
                frame="real",
                event_kind="action",
                action_family="recording",
                action_term="记录",
                evidence_refs=["ev-event-record"],
            ),
        ],
        propositions=[
            SimpleNamespace(
                proposition_id="proposition-threat",
                presentation_mode="unknown",
                assertion_status="unknown",
                frame="unknown",
                evidence_refs=["ev-proposition-threat"],
            ),
            SimpleNamespace(
                proposition_id="proposition-record",
                presentation_mode="unknown",
                assertion_status="unknown",
                frame="unknown",
                evidence_refs=["ev-proposition-record"],
            ),
        ],
        segment_contexts=[
            SimpleNamespace(
                context_id="context-real",
                assertion_status="asserted",
                presentation_mode="unknown",
                frame="real",
                evidence_refs=["ev-context"],
            )
        ],
        semantic_segments=[],
        evidence_index=[
            SimpleNamespace(evidence_id=evidence_id)
            for evidence_id in (
                "ev-claim-quote",
                "ev-claim-record",
                "ev-event-threat",
                "ev-event-record",
                "ev-proposition-threat",
                "ev-proposition-record",
                "ev-context",
            )
        ],
    )
    result = reduce_pol2_signal(
        _bundle_with_proof(
            {"ATOM-HONESTY": "unknown"}, "ATOM-HONESTY", "ev-claim-quote"
        ),
        observation=observation,
    )
    assert result.signal == "unknown"
    assert result.routing_rule_id == "SIGNAL-ROUTE-QUOTED-REPORTED-UNKNOWN"
    assert result.review_required is True


def test_signal_routing_formal() -> None:
    result = reduce_pol2_signal(
        _bundle_with_proof(
            {"ATOM-HONESTY": "unknown"}, "ATOM-HONESTY", "ev-claim"
        ),
        observation=_quoted_observation(),
    )

    assert result.signal == "unknown"
    assert result.reason_code == "quoted_or_reported_content"
    assert result.review_required is True
    assert result.coverage == "unknown"
    assert result.routing_rule_id == "SIGNAL-ROUTE-QUOTED-REPORTED-UNKNOWN"
    assert result.routing_rule_signal == "unknown"
    assert result.routing_rule_coverage == "unknown"
    assert result.routing_review_stage == ReviewStage.NORMALIZATION
    assert result.routing_review_severity == ReviewSeverity.WARNING
    assert {item.object_kind for item in result.routing_evidence} == {
        "claim",
        "event",
        "proposition",
    }
    assert all(item.evidence_refs for item in result.routing_evidence)
    assert all(item.evidence_status == "present" for item in result.routing_evidence)
    assert all(item.evidence_source == "field" for item in result.routing_evidence)
    assert not result.routing_invalid_refs
    assert not result.routing_conflict_refs
    assert not result.routing_evidence_absent_refs


def test_routing_with_empty_evidence_index_fails_closed() -> None:
    observation = _quoted_observation()
    observation.evidence_index = []
    result = reduce_pol2_signal(
        _bundle_with_proof(
            {"ATOM-HONESTY": "unknown"}, "ATOM-HONESTY", "ev-claim"
        ),
        observation=observation,
    )
    assert result.signal == "unknown"
    assert result.reason_code == "routing_evidence_unavailable"
    assert result.review_required is True
    assert result.routing_invalid_refs


@pytest.mark.parametrize("family", ["claim", "event", "proposition"])
def test_quoted_routing_survives_unquoted_content_family(family: str) -> None:
    observation = _quoted_observation()
    if family == "claim":
        observation.claims.append(
            SimpleNamespace(
                claim_id="claim-endorsed",
                commitment="assert",
                presentation_mode="none",
                evidence_refs=["ev-claim"],
            )
        )
    elif family == "event":
        observation.events.append(
            SimpleNamespace(
                event_id="event-endorsed",
                speaker_endorsement="endorsed",
                occurrence_basis="direct_assertion",
                assertion_status="asserted",
                evidence_refs=["ev-event"],
            )
        )
    else:
        observation.propositions.append(
            SimpleNamespace(
                proposition_id="proposition-asserted",
                presentation_mode="none",
                assertion_status="asserted",
                evidence_refs=["ev-proposition"],
            )
        )

    result = reduce_pol2_signal(
        _bundle_with_proof(
            {"ATOM-HONESTY": "unknown"}, "ATOM-HONESTY", "ev-claim"
        ),
        observation=observation,
    )
    assert result.routing_rule_id == "SIGNAL-ROUTE-QUOTED-REPORTED-UNKNOWN"
    assert result.signal == "unknown"
    assert result.review_required is True


def test_quoted_routing_marks_missing_evidence_without_silent_empty_refs() -> None:
    observation = _quoted_observation()
    for item in [*observation.claims, *observation.events, *observation.propositions]:
        item.evidence_refs = []
        item.field_evidence = {}

    result = reduce_pol2_signal(
        _bundle_with_proof(
            {"ATOM-HONESTY": "unknown"}, "ATOM-HONESTY", "ev-claim"
        ),
        observation=observation,
    )
    assert result.signal == "unknown"
    assert result.reason_code == "routing_evidence_unavailable"
    assert result.review_required is True
    assert result.routing_evidence_absent_refs
    assert all(item.evidence_status == "absent" for item in result.routing_evidence)


def test_quoted_routing_preserves_invalid_evidence_semantics() -> None:
    observation = _quoted_observation()
    observation.evidence_index = [SimpleNamespace(evidence_id="ev-claim")]

    result = reduce_pol2_signal(
        _bundle_with_proof(
            {"ATOM-HONESTY": "unknown"}, "ATOM-HONESTY", "ev-claim"
        ),
        observation=observation,
    )
    assert result.signal == "unknown"
    assert result.reason_code == "routing_evidence_unavailable"
    assert result.routing_invalid_refs
    assert result.routing_review_stage == ReviewStage.NORMALIZATION
    assert result.routing_review_severity == ReviewSeverity.WARNING


def test_positive_atom_beyond_honesty_maps_to_love2_signal() -> None:
    result = reduce_pol2_signal(
        _bundle({"ATOM-CARE": "present"})
    )
    assert result.signal == "love2_signal"
    assert result.reason_code == "positive_feature_present"
    assert result.positive_features == ["ATOM-CARE"]


def test_violation_atom_beyond_violent_maps_to_hate2_signal() -> None:
    result = reduce_pol2_signal(
        _bundle({"ATOM-COERCIVE-CONTROL": "present"})
    )
    assert result.signal == "hate2_signal"
    assert result.violation_features == ["ATOM-COERCIVE-CONTROL"]


def test_reported_label_without_reporting_speech_act_does_not_route() -> None:
    observation = SimpleNamespace(
        claims=[
            SimpleNamespace(
                claim_id="claim-confirm",
                commitment="endorse",
                presentation_mode="reported",
                claim_act_event_id="event-confirm",
                evidence_refs=["ev-confirm"],
                field_evidence={"presentation_mode": ["ev-confirm"]},
            )
        ],
        events=[
            SimpleNamespace(
                event_id="event-confirm",
                action_family="information",
                action_term="讲",
                speaker_endorsement="endorsed",
                occurrence_basis="direct_assertion",
                evidence_refs=["ev-confirm"],
                field_evidence={"action_term": ["ev-confirm"]},
            )
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[SimpleNamespace(evidence_id="ev-confirm")],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-COMPASSION": "unknown"}),
        observation=observation,
    )
    assert result.routing_rule_id != "SIGNAL-ROUTE-QUOTED-REPORTED-UNKNOWN"


def test_reported_label_with_reporting_speech_act_still_routes() -> None:
    observation = SimpleNamespace(
        claims=[
            SimpleNamespace(
                claim_id="claim-report",
                commitment="quote",
                presentation_mode="reported",
                claim_act_event_id="event-report",
                evidence_refs=["ev-report"],
                field_evidence={"presentation_mode": ["ev-report"]},
            )
        ],
        events=[
            SimpleNamespace(
                event_id="event-report",
                action_family="information",
                action_term="转述",
                evidence_refs=["ev-report"],
                field_evidence={"action_term": ["ev-report"]},
            )
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[SimpleNamespace(evidence_id="ev-report")],
    )
    result = reduce_pol2_signal(
        _bundle_with_proof(
            {"ATOM-VIOLENT-HARM": "unknown"},
            "ATOM-VIOLENT-HARM",
            "ev-report",
        ),
        observation=observation,
    )
    assert result.routing_rule_id == "SIGNAL-ROUTE-QUOTED-REPORTED-UNKNOWN"


def test_unrelated_quoted_content_does_not_override_present_violation() -> None:
    observation = SimpleNamespace(
        claims=[
            SimpleNamespace(
                claim_id="claim-quote",
                commitment="quote",
                presentation_mode="direct_quote",
                claim_act_event_id="event-say",
                frame="real",
                evidence_refs=["ev-quote"],
                field_evidence={"presentation_mode": ["ev-quote"]},
            )
        ],
        events=[
            SimpleNamespace(
                event_id="event-say",
                action_family="information",
                action_term="说",
                frame="real",
                evidence_refs=["ev-quote"],
                field_evidence={"action_term": ["ev-quote"]},
            )
        ],
        propositions=[],
        segment_contexts=[],
        evidence_index=[SimpleNamespace(evidence_id="ev-quote")],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-VIOLENT-HARM": "present"}),
        observation=observation,
    )
    assert result.signal == "hate2_signal"
    assert result.routing_rule_id is None


def test_explicit_absence_maps_to_absent_before_unknown() -> None:
    observation = SimpleNamespace(
        propositions=[
            SimpleNamespace(
                predicate="person_absent",
                arguments=[],
                primary_segment_refs=["s1"],
                supporting_segment_refs=[],
                evidence_refs=["ev-proposition-absence"],
            )
        ],
        semantic_segments=[
            SimpleNamespace(
                segment_id="s1",
                source_span=SimpleNamespace(excerpt="我不在场"),
                evidence_refs=["ev-segment-absence"],
            )
        ],
    )
    result = reduce_pol2_signal(
        _bundle(
            {
                "ATOM-HONESTY": "not_applicable",
                "ATOM-HARM-OCCURRED": "not_applicable",
                "ATOM-VIOLENT-HARM": "not_applicable",
                "ATOM-UNAUTHORIZED-ACCESS": "not_applicable",
            }
        ),
        observation=observation,
    )
    assert result.signal == "absent"
    assert result.reason_code == "explicit_absence"


def test_third_person_absence_does_not_become_user_absent() -> None:
    observation = SimpleNamespace(
        claims=[],
        events=[],
        propositions=[
            SimpleNamespace(
                frame="real",
                predicate="person_absent",
                arguments=[],
                primary_segment_refs=["s1"],
                supporting_segment_refs=[],
            )
        ],
        semantic_segments=[
            SimpleNamespace(
                segment_id="s1",
                source_span=SimpleNamespace(excerpt="张三不在场"),
            )
        ],
    )
    result = reduce_pol2_signal(
        _bundle({"ATOM-UNAUTHORIZED-ACCESS": "unknown"}),
        observation=observation,
    )
    assert result.signal != "absent"
