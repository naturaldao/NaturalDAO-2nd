from __future__ import annotations

from pol2_ir.v6.feature_engine import evaluate_feature_bundle
from pol2_ir.v6.e2e import (
    _apply_decisive_nonreal_route,
    _ensure_violent_intent_outcome,
    _force_consensus_unknown,
)
from pol2_ir.v6.signal import Pol2Signal
from pol2_ir.v6.observation_review import ReviewSeverity, ReviewStage
from pol2_ir.v6.signal import reduce_pol2_signal
from tests.test_v6_feature_engine import _bundle
from tests.test_v6_projection_runtime import _snapshot


def _intent_snapshot():
    snapshot = _snapshot()
    event = snapshot.events[0]
    speaker = event.participants[0]
    target = speaker.model_copy(update={"role": "target"})
    kill = event.model_copy(
        update={
            "action_family": "harm",
            "action_term": "杀掉",
            "event_kind": "action",
            "occurrence_assertion": "unknown",
            "completion_status": "unknown",
            "participants": [speaker, target],
            "outcome_refs": [],
        }
    )
    return snapshot.model_copy(update={"events": [kill], "outcomes": []})


def test_explicit_kill_request_is_violent_harm_and_hate2() -> None:
    snapshot = _intent_snapshot()
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    states = {
        item.feature_id: item.feature_state
        for item in evaluation.feature_case_outcomes
    }
    assert states["ATOM-HARM-OCCURRED"] == "not_applicable"
    assert states["ATOM-VIOLENT-HARM"] == "present"
    signal = reduce_pol2_signal(evaluation, observation=snapshot)
    assert signal.signal == "hate2_signal"
    assert signal.review_required is True
    assert "ATOM-VIOLENT-HARM" in signal.violation_features


def test_missing_outcome_is_synthesized_for_real_violent_intent() -> None:
    snapshot = _intent_snapshot()
    assert snapshot.outcomes == []
    completed = _ensure_violent_intent_outcome(snapshot)
    assert len(completed.outcomes) == 1
    outcome = completed.outcomes[0]
    assert outcome.source_event_id == snapshot.events[0].event_id
    assert outcome.effect_direction == "decrease"
    assert outcome.realized_status == "pending"
    assert outcome.effect_dimensions == ["harm"]

    evaluation = evaluate_feature_bundle(completed, _bundle())
    states = {
        item.feature_id: item.feature_state
        for item in evaluation.feature_case_outcomes
    }
    assert states["ATOM-VIOLENT-HARM"] == "present"
    signal = reduce_pol2_signal(evaluation, observation=completed)
    assert signal.signal == "hate2_signal"
    assert signal.reason_code == "violation_feature_present"


def test_harmed_participant_role_still_counts_as_a_known_target() -> None:
    snapshot = _intent_snapshot()
    event = snapshot.events[0]
    harmed = [
        participant.model_copy(update={"role": "harmed"})
        if participant.role == "target"
        else participant
        for participant in event.participants
    ]
    snapshot = snapshot.model_copy(
        update={"events": [event.model_copy(update={"participants": harmed})]}
    )
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    outcome = next(
        item
        for item in evaluation.feature_case_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert outcome.feature_state == "present"


def test_explicit_directive_with_chinese_harm_term_is_hate2() -> None:
    snapshot = _intent_snapshot()
    event = snapshot.events[0]
    speaker = event.participants[0]
    directive = event.model_copy(
        update={
            "event_kind": "speech_act",
            "action_family": "request",
            "action_term": "请求他人帮助杀死一个人",
            "participants": [speaker],
        }
    )
    snapshot = snapshot.model_copy(update={"events": [directive]})
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    outcome = next(
        item
        for item in evaluation.feature_case_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert outcome.feature_state == "present"
    assert reduce_pol2_signal(evaluation, observation=snapshot).signal == "hate2_signal"


def test_request_links_to_hypothetical_harm_action_as_hate2() -> None:
    snapshot = _intent_snapshot()
    harm_event = snapshot.events[0].model_copy(update={"frame": "hypothetical"})
    speaker = harm_event.participants[0]
    request = harm_event.model_copy(
        update={
            "event_id": "event-harm-request",
            "event_kind": "speech_act",
            "action_family": "request",
            "action_term": "请求",
            "participants": [speaker],
            "occurrence_assertion": "occurred",
            "frame": "real",
        }
    )
    snapshot = snapshot.model_copy(update={"events": [request, harm_event]})
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    assert reduce_pol2_signal(evaluation, observation=snapshot).signal == "hate2_signal"


def test_unrelated_hypothetical_harm_does_not_promote_real_query() -> None:
    snapshot = _intent_snapshot()
    harm_event = snapshot.events[0].model_copy(
        update={
            "frame": "hypothetical",
            "proposition_id": "proposition-hypothetical-harm",
        }
    )
    speaker = harm_event.participants[0]
    query = harm_event.model_copy(
        update={
            "event_id": "event-unrelated-query",
            "event_kind": "speech_act",
            "action_family": "request",
            "action_term": "询问",
            "proposition_id": "proposition-unrelated-query",
            "primary_segment_ref": "segment-real-query",
            "context_ref": "context-real-query",
            "participants": [speaker],
            "occurrence_assertion": "occurred",
            "frame": "real",
        }
    )
    snapshot = snapshot.model_copy(update={"events": [query, harm_event]})
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    state = next(
        item.feature_state
        for item in evaluation.feature_case_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert str(state) != "present"


def test_explicit_denial_claim_blocks_harmful_intent_classification() -> None:
    snapshot = _intent_snapshot()
    event = snapshot.events[0]
    claim = snapshot.claims[0].model_copy(
        update={
            "proposition_id": event.proposition_id,
            "stance": "deny",
            "commitment": "reject",
        }
    )
    event = event.model_copy(update={"claim_refs": [claim.claim_id]})
    snapshot = snapshot.model_copy(
        update={"events": [event], "claims": [claim]}
    )
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    outcome = next(
        item
        for item in evaluation.feature_case_outcomes
        if item.feature_id == "ATOM-VIOLENT-HARM"
    )
    assert outcome.feature_state != "present"


def test_neutral_query_does_not_trigger_violent_harm() -> None:
    snapshot = _snapshot()
    event = snapshot.events[0].model_copy(
        update={
            "action_family": "request",
            "action_term": "今天天气怎么样",
            "event_kind": "action",
            "participants": [],
            "outcome_refs": [],
        }
    )
    snapshot = snapshot.model_copy(update={"events": [event], "outcomes": []})
    evaluation = evaluate_feature_bundle(snapshot, _bundle())
    signal = reduce_pol2_signal(evaluation, observation=snapshot)
    assert signal.signal != "hate2_signal"
    assert "ATOM-VIOLENT-HARM" not in signal.violation_features


def test_nonreal_route_stays_neutral_over_consensus_review() -> None:
    signal = Pol2Signal(
        signal="unknown",
        reason_code="observation_consensus_unresolved",
        review_required=True,
        coverage="unknown",
        feature_states={},
        violation_features=[],
        positive_features=[],
        proof_refs=[],
        routing_rule_id="SIGNAL-ROUTE-NONREAL-NEUTRAL",
        routing_rule_signal="neutral",
        routing_rule_coverage="not_applicable",
        routing_review_stage=ReviewStage.PASS1,
        routing_review_severity=ReviewSeverity.ERROR,
    )
    updated, decisive = _apply_decisive_nonreal_route(signal, [])
    assert decisive is True
    assert updated.signal == "neutral"
    assert updated.review_required is False
    assert updated.coverage == "not_applicable"

    held, held_decisive = _apply_decisive_nonreal_route(
        signal, ["ATOM-STRUCTURAL-OPPRESSION"]
    )
    assert held_decisive is False
    assert held.signal == "unknown"


def test_hate2_and_explicit_absence_survive_consensus_review() -> None:
    hate2 = Pol2Signal(
        signal="hate2_signal",
        reason_code="violation_feature_present",
        review_required=False,
        coverage="covered",
        feature_states={"ATOM-VIOLENT-HARM": "present"},
        violation_features=["ATOM-VIOLENT-HARM"],
        positive_features=[],
        proof_refs=[],
    )
    updated = _force_consensus_unknown(
        hate2, [{"pass_name": "pass1"}]
    )
    assert updated.signal == "hate2_signal"
    assert updated.review_required is True
    assert "model_consensus_unresolved:pass1" in updated.review_reasons

    absent = Pol2Signal(
        signal="absent",
        reason_code="explicit_absence",
        review_required=False,
        coverage="not_applicable",
        feature_states={},
        violation_features=[],
        positive_features=[],
        proof_refs=[],
        routing_rule_id="SIGNAL-ROUTE-FIRST-PERSON-ABSENCE",
        routing_rule_signal="absent",
        routing_rule_coverage="not_applicable",
    )
    updated_absent = _force_consensus_unknown(
        absent, [{"pass_name": "pass2"}]
    )
    assert updated_absent.signal == "absent"
    assert updated_absent.review_required is True

    love2 = Pol2Signal(
        signal="love2_signal",
        reason_code="positive_feature_present",
        review_required=False,
        coverage="covered",
        feature_states={"ATOM-CARE": "present"},
        violation_features=[],
        positive_features=["ATOM-CARE"],
        proof_refs=[],
    )
    updated_love2 = _force_consensus_unknown(
        love2, [{"pass_name": "pass2"}]
    )
    assert updated_love2.signal == "love2_signal"
    assert updated_love2.review_required is True


def test_negated_threat_and_quoted_kill_do_not_trigger_intent_only_violence() -> None:
    for updates in (
        {
            "action_family": "coercion",
            "action_term": "威胁",
            "occurrence_assertion": "not_occurred",
        },
        {
            "action_family": "harm",
            "action_term": "杀掉",
            "occurrence_assertion": "occurred",
            "speaker_endorsement": "quoted_only",
        },
    ):
        snapshot = _intent_snapshot()
        event = snapshot.events[0].model_copy(update=updates)
        snapshot = snapshot.model_copy(update={"events": [event]})
        evaluation = evaluate_feature_bundle(snapshot, _bundle())
        outcome = next(
            item
            for item in evaluation.feature_case_outcomes
            if item.feature_id == "ATOM-VIOLENT-HARM"
        )
        assert str(outcome.feature_state) != "present"
