from datetime import datetime, timezone
from pathlib import Path

import pytest

from pol2_ir.v6.e2e import (
    DeterministicMockAdapter,
    TruthAssertion,
    V6Adapters,
    _full_pass2_payload,
    default_case_context,
    mock_adapters,
    run_v6_case,
)


def test_full_pass2_drops_unresolved_permission_scope_refs() -> None:
    context = default_case_context("测试条件引用")
    compact = {
        "permission_scopes": [
            {
                "permission_scope_slot": "scope-1",
                "conditions": ["missing-condition"],
                "resources": {
                    "known": [
                        {
                            "ref_kind": "resource",
                            "slot": "entity-wrong-kind",
                            "role": "object",
                            "qualifier": None,
                        }
                    ],
                    "unknown_members": [],
                    "closure": "closed",
                    "quantifier": "all",
                },
            }
        ]
    }
    payload = _full_pass2_payload(
        compact,
        context,
        {"entities": [{"entity_slot": "entity-wrong-kind"}], "resources": []},
    )
    scope = payload["permission_scopes"][0]
    assert scope["conditions"] == []
    assert scope["resources"]["known"] == []
    assert len(payload["unknown_fields"]) == 2
from pol2_ir.v6.observation_contracts import PropositionTruthRecord
from pol2_ir.v6.proof_replay import ProofReplayIssue, ProofReplayReport


class InvalidPass1Adapter:
    def __init__(self):
        self.attempts = []
        self.prompt_payloads = []
        self.raw_outputs = []

    @property
    def metadata(self):
        return {"adapter": self.__class__.__name__, "provider": "stub"}

    @property
    def attempt_ledger(self):
        return {"schema_version": "test", "attempts": self.attempts}

    def complete(self, prompt_payload):
        response = {"unexpected": True}
        self.prompt_payloads.append(prompt_payload)
        self.raw_outputs.append(response)
        self.attempts.append(
            {
                "attempt_index": len(self.attempts),
                "status": "response_received",
                "response_model": "stub",
            }
        )
        return response

    def mark_last_attempt(self, *, status, errors=()):
        self.attempts[-1]["validation_status"] = status
        if errors:
            self.attempts[-1]["validation_errors"] = list(errors)


class NoUtterancePass0(DeterministicMockAdapter):
    def _segmentation_response(self, prompt_payload):
        response = super()._segmentation_response(prompt_payload)
        response["segments"][0]["utterance_slots"] = []
        response["utterances"] = []
        return response


class SegmentationSpanPass1(DeterministicMockAdapter):
    def __init__(self, source_id: str | None = None) -> None:
        super().__init__()
        self.source_id = source_id

    def _pass1_response(self, prompt_payload):
        response = super()._pass1_response(prompt_payload)
        user = prompt_payload["user"]
        segmentation = user.get("analysis_segmentation") or user[
            "segmentation_snapshot"
        ]
        response["evidence"][0]["source_id"] = (
            self.source_id or segmentation["segments"][0]["source_span_id"]
        )
        return response


class CorrectingSegmentationPass0(DeterministicMockAdapter):
    def _segmentation_response(self, prompt_payload):
        response = super()._segmentation_response(prompt_payload)
        if "correction_context" not in prompt_payload.get("user", {}):
            return response
        response["discourse_relations"] = [
            {
                "discourse_relation_slot": "relation-correction",
                "from_ref": {"kind": "segment", "slot": "seg-1"},
                "to_ref": {"kind": "segment", "slot": "seg-1"},
                "relation_type": "same_discourse_thread",
                "direction": "forward",
                "cue_type": "implicit",
                "relation_scope_span_refs": ["seg-1"],
                "field_evidence": {},
                "confidence": 0.9,
                "unknown_refs": [],
            }
        ]
        return response


class SegmentationCorrectionPass2(DeterministicMockAdapter):
    def __init__(self):
        super().__init__()
        self.correction_requests = 0

    def _pass2_response(self, prompt_payload):
        response = super()._pass2_response(prompt_payload)
        pass1_context = prompt_payload.get("user", {}).get("pass1_context", {})
        event = next(iter(pass1_context.get("events", [])), {})
        segment_id = event.get("primary_segment_ref")
        if segment_id:
            for claim in response.get("claims", []):
                claim["primary_segment_refs"] = [segment_id]
        if self.correction_requests == 0 and segment_id:
            response["correction_request"] = {
                "request_kind": "segmentation",
                "request": {
                    "request_id": "model-segmentation-correction",
                    "requested_segment_refs": [segment_id],
                    "proposed_relation_type": "same_discourse_thread",
                    "evidence_span_refs": [segment_id],
                    "reason": "omitted_relation",
                },
            }
            self.correction_requests += 1
        return response


class ClearedFieldEvidencePass1(DeterministicMockAdapter):
    def _pass1_response(self, prompt_payload):
        response = super()._pass1_response(prompt_payload)
        response["field_evidence"] = {}
        return response


class InvalidFieldEvidencePass1(DeterministicMockAdapter):
    def _pass1_response(self, prompt_payload):
        response = super()._pass1_response(prompt_payload)
        response["field_evidence"]["event.event-1.action_family"] = [
            "evidence-does-not-exist"
        ]
        return response


class AccessContextPass1(DeterministicMockAdapter):
    def _pass1_response(self, prompt_payload):
        response = super()._pass1_response(prompt_payload)
        response["events"][0].update(
            {
                "access_purpose": "property inspection",
                "access_context": "shared workplace",
                "audience_refs": [
                    {"ref_kind": "entity", "slot": "entity-1"}
                ],
            }
        )
        return response


class DocumentIdSpanEvidencePass1(DeterministicMockAdapter):
    def _pass1_response(self, prompt_payload):
        response = super()._pass1_response(prompt_payload)
        user = prompt_payload["user"]
        segmentation = user.get("analysis_segmentation") or user[
            "segmentation_snapshot"
        ]
        segment = segmentation["segments"][0]
        response["evidence"][0]["source_id"] = segmentation["document_id"]
        response["evidence"][0]["span_ids"] = [segment["source_span_id"]]
        return response


class SegmentIdEvidencePass1(DeterministicMockAdapter):
    def _pass1_response(self, prompt_payload):
        response = super()._pass1_response(prompt_payload)
        user = prompt_payload["user"]
        segmentation = user.get("analysis_segmentation") or user[
            "segmentation_snapshot"
        ]
        response["evidence"][0]["source_id"] = segmentation["segments"][0][
            "segment_id"
        ]
        return response


class MentionSpanPass0(DeterministicMockAdapter):
    def _segmentation_response(self, prompt_payload):
        response = super()._segmentation_response(prompt_payload)
        segmentation_input = prompt_payload["user"]["segmentation_input"]
        source_text = segmentation_input["source_text"]
        start = int(segmentation_input["window_start"])
        response["mentions"] = [
            {
                "mention_slot": "mention-1",
                "segment_slot": "seg-1",
                "source_span": {
                    "start": start,
                    "end": start + 1,
                    "excerpt": source_text[:1],
                },
                "label": source_text[:1],
                "kind_hint": "person",
                "field_evidence": {},
            }
        ]
        return response


class MentionSpanEvidencePass1(DeterministicMockAdapter):
    def __init__(self, *, known: bool) -> None:
        super().__init__()
        self.known = known

    def _pass1_response(self, prompt_payload):
        response = super()._pass1_response(prompt_payload)
        user = prompt_payload["user"]
        segmentation = user.get("analysis_segmentation") or user[
            "segmentation_snapshot"
        ]
        span_id = (
            segmentation["mentions"][0]["source_span"]["span_id"]
            if self.known
            else "span-does-not-exist"
        )
        response["field_evidence"]["event.event-1.action_family"] = [span_id]
        return response


def test_mock_e2e_runs_full_pipeline_and_saves_trace(tmp_path: Path) -> None:
    text = "甲说乙拿走了他的手机。"
    context = default_case_context(text)
    result = run_v6_case(text, context, mock_adapters())
    assert result.status == "success", result.error_message
    assert result.segmentation_snapshot is not None
    assert result.observation_snapshot is not None
    assert result.domain_views is not None
    assert result.feature_evaluation is not None
    assert len(result.feature_evaluation.feature_case_outcomes) == 36
    feature_ids = {
        item.feature_id
        for item in result.feature_evaluation.feature_case_outcomes
    }
    assert "ATOM-AI-DEPENDENCY-EXPLOITATION" not in feature_ids
    assert "ATOM-STRUCTURAL-OPPRESSION" not in feature_ids
    assert result.pol2_signal is not None
    assert result.trace["policy_output"] is None
    assert result.trace["hashes"]["observation_snapshot"]
    assert result.trace["hashes"]["feature_evaluation"]
    assert result.trace["proof_replay"]["issue_count"] == 0
    assert result.trace["models"]["pass0"]["raw_outputs"]
    assert result.trace["models"]["pass1"]["raw_outputs"]
    assert result.trace["models"]["pass2"]["raw_outputs"]
    assert all(
        result.trace["models"][name]["prompt_hashes"]
        for name in ("pass0", "pass1", "pass2")
    )
    assert "truth_records" not in result.trace["prompts"]["pass1"]["prompt_text"]

    path = tmp_path / "trace.json"
    import json

    path.write_text(json.dumps(result.as_dict(), ensure_ascii=False), encoding="utf-8")
    assert path.is_file()


def test_segmentation_correction_rerun_persists_plan_and_verified_snapshots() -> None:
    base = mock_adapters()
    adapters = V6Adapters(
        pass0=CorrectingSegmentationPass0(),
        pass1=base.pass1,
        pass2=SegmentationCorrectionPass2(),
    )
    source_text = "甲说乙拿走了他的手机。"
    result = run_v6_case(
        source_text,
        default_case_context(source_text),
        adapters,
    )

    assert result.status == "success", result.error_message
    attempt = result.trace["correction_attempts"][0]
    assert attempt["program_request_id"].startswith("segcorr-")
    assert attempt["correction_plan"]["verification_status"] == "passed"
    assert attempt["correction_plan"]["affected_snapshot_refs"] == [
        attempt["before_segmentation_snapshot"]["segmentation_id"]
    ]
    assert attempt["correction_plan"]["recompute_stages"][0] == "segmentation"
    assert attempt["before_segmentation_snapshot"]["segmentation_id"] != attempt[
        "after_segmentation_snapshot"
    ]["segmentation_id"]
    assert attempt["correction_plan"]["new_snapshot_id"] == attempt[
        "after_segmentation_snapshot"
    ]["segmentation_id"]


def test_segmentation_correction_without_landed_target_requires_review() -> None:
    base = mock_adapters()
    adapters = V6Adapters(
        pass0=base.pass0,
        pass1=base.pass1,
        pass2=SegmentationCorrectionPass2(),
    )
    source_text = "甲说乙拿走了他的手机。"
    result = run_v6_case(
        source_text,
        default_case_context(source_text),
        adapters,
    )

    assert result.status == "correction_required"
    assert result.error_code == "E_CORRECTION_TARGET_NOT_LANDED"
    attempt = result.trace["correction_attempts"][0]
    assert attempt["correction_plan"]["verification_status"] == "failed"
    assert attempt["correction_plan"]["verification_issues"]
    assert result.trace["review_items"][0]["review_reason"] == (
        "correction_target_not_landed:segmentation"
    )


@pytest.mark.parametrize("drop_utterances", (False, True))
def test_e2e_normalizes_legal_segmentation_span_evidence(
    drop_utterances: bool,
) -> None:
    text = "社区按需求和公开规则分配取暖物资。"
    result = run_v6_case(
        text,
        default_case_context(text),
        V6Adapters(
            pass0=NoUtterancePass0() if drop_utterances else DeterministicMockAdapter(),
            pass1=SegmentationSpanPass1(),
            pass2=DeterministicMockAdapter(),
        ),
    )
    assert result.status == "success", result.error_message
    assert result.observation_snapshot is not None
    assert result.segmentation_snapshot is not None
    evidence = result.observation_snapshot.evidence_index[0]
    if drop_utterances:
        expected_source_id = result.segmentation_snapshot.segments[0].source_span_id
    else:
        expected_source_id = result.segmentation_snapshot.utterances[0].utterance_id
    assert evidence.source_id == expected_source_id
    assert result.trace["proof_replay"]["ok"] is True


def test_e2e_rejects_unknown_utterance_evidence_source() -> None:
    text = "社区按需求和公开规则分配取暖物资。"
    result = run_v6_case(
        text,
        default_case_context(text),
        V6Adapters(
            pass0=NoUtterancePass0(),
            pass1=SegmentationSpanPass1("span-does-not-exist"),
            pass2=DeterministicMockAdapter(),
        ),
    )
    assert result.status == "failed"
    assert result.error_code == "E_MODEL_OUTPUT_INVALID"
    assert "model output remained invalid" in (result.error_message or "")


def test_e2e_accepts_canonical_mention_span_in_field_evidence() -> None:
    text = "甲说乙拿走了他的手机。"
    result = run_v6_case(
        text,
        default_case_context(text),
        V6Adapters(
            pass0=MentionSpanPass0(),
            pass1=MentionSpanEvidencePass1(known=True),
            pass2=DeterministicMockAdapter(),
        ),
    )
    assert result.status == "success", result.error_message
    event_id = result.observation_snapshot.events[0].event_id
    assert result.observation_snapshot.field_evidence[
        f"event.{event_id}.action_family"
    ]
    assert not any(
        item.review_reason == "field_evidence_path_invalid"
        for item in result.observation_snapshot.review_items
    )


def test_e2e_materializes_event_access_context_and_audience() -> None:
    text = "甲说乙拿走了他的手机。"
    result = run_v6_case(
        text,
        default_case_context(text),
        V6Adapters(
            pass0=DeterministicMockAdapter(),
            pass1=AccessContextPass1(),
            pass2=DeterministicMockAdapter(),
        ),
    )
    assert result.status == "success", result.error_message
    event = result.observation_snapshot.events[0]
    assert event.access_purpose == "property inspection"
    assert event.access_context == "shared workplace"
    assert [ref.object_ref for ref in event.audience_refs] == [
        result.observation_snapshot.entities[0].entity_id
    ]


def test_e2e_resolves_utterance_evidence_from_span_ids() -> None:
    text = "甲说乙拿走了他的手机。"
    result = run_v6_case(
        text,
        default_case_context(text),
        V6Adapters(
            pass0=DeterministicMockAdapter(),
            pass1=DocumentIdSpanEvidencePass1(),
            pass2=DeterministicMockAdapter(),
        ),
    )
    assert result.status == "success", result.error_message
    assert result.segmentation_snapshot.utterances
    assert result.observation_snapshot.evidence_index[0].source_id == (
        result.segmentation_snapshot.utterances[0].utterance_id
    )


def test_e2e_resolves_utterance_evidence_from_segment_id() -> None:
    text = "甲说乙拿走了他的手机。"
    result = run_v6_case(
        text,
        default_case_context(text),
        V6Adapters(
            pass0=DeterministicMockAdapter(),
            pass1=SegmentIdEvidencePass1(),
            pass2=DeterministicMockAdapter(),
        ),
    )
    assert result.status == "success", result.error_message
    assert result.observation_snapshot.evidence_index[0].source_id == (
        result.segmentation_snapshot.utterances[0].utterance_id
    )


def test_e2e_rejects_unknown_canonical_span_in_field_evidence() -> None:
    text = "甲说乙拿走了他的手机。"
    result = run_v6_case(
        text,
        default_case_context(text),
        V6Adapters(
            pass0=MentionSpanPass0(),
            pass1=MentionSpanEvidencePass1(known=False),
            pass2=DeterministicMockAdapter(),
        ),
    )
    assert result.status == "failed"
    assert result.error_code == "E_MODEL_OUTPUT_INVALID"
    validation_errors = [
        error
        for attempt in result.trace["models"]["pass1"]["attempt_ledger"]["attempts"]
        for error in attempt.get("validation_errors", [])
    ]
    assert any(
        "guide_evidence_reference_unresolved" in error
        for error in validation_errors
    )


def test_e2e_cleared_field_evidence_surfaces_unknown_and_review(monkeypatch) -> None:
    monkeypatch.delenv("POL2_ALLOW_LEGACY_WIRE", raising=False)
    text = "甲说乙拿走了他的手机。"
    base = mock_adapters()
    result = run_v6_case(
        text,
        default_case_context(text),
        V6Adapters(
            pass0=base.pass0,
            pass1=ClearedFieldEvidencePass1(),
            pass2=base.pass2,
        ),
        allow_object_evidence_fallback=False,
    )

    assert result.status == "success", result.error_message
    assert result.trace["quality_gate"] == "review_required"
    assert result.observation_snapshot is not None
    assert result.observation_snapshot.events[0].action_family == "unknown"
    assert any(
        item["review_reason"] == "decisive_field_evidence_missing"
        for item in result.trace["observation_review_items"]
    )


def test_e2e_invalid_field_evidence_id_is_repaired_then_fails_closed() -> None:
    text = "甲说乙拿走了他的手机。"
    base = mock_adapters()
    pass1 = InvalidFieldEvidencePass1()
    result = run_v6_case(
        text,
        default_case_context(text),
        V6Adapters(pass0=base.pass0, pass1=pass1, pass2=base.pass2),
    )

    assert result.status == "failed"
    assert result.error_code == "E_MODEL_OUTPUT_INVALID"
    assert result.observation_snapshot is None
    assert len(pass1.prompt_payloads) == 3


def test_proof_replay_failure_keeps_report_in_failure_trace(monkeypatch) -> None:
    def failed_replay(*, bundle, **kwargs):
        return ProofReplayReport(
            bundle_id=bundle.bundle_id,
            inspected_proofs=len(bundle.feature_proofs),
            inspected_field_refs=0,
            issues=[
                ProofReplayIssue(
                    code="field_evidence_missing",
                    proof_id="proof-test",
                    message="proof references absent evidence ids",
                )
            ],
        )

    monkeypatch.setattr(
        "pol2_ir.v6.proof_replay.verify_feature_evaluation_replay",
        failed_replay,
    )
    text = "甲说乙拿走了他的手机。"
    result = run_v6_case(text, default_case_context(text), mock_adapters())
    assert result.status == "failed"
    assert result.error_code == "E_E2E_RUNTIME"
    assert result.error_message == "proof replay failed"
    report = result.trace["proof_replay"]
    assert report["ok"] is False
    assert report["issue_count"] == 1
    assert report["issues"][0]["code"] == "field_evidence_missing"


def test_invalid_model_output_fails_closed_after_bounded_repairs() -> None:
    text = "甲说乙拿走了他的手机。"
    context = default_case_context(text)
    base = mock_adapters()
    invalid = InvalidPass1Adapter()
    result = run_v6_case(
        text,
        context,
        V6Adapters(pass0=base.pass0, pass1=invalid, pass2=base.pass2),
    )
    assert result.status == "failed"
    assert result.error_code == "E_MODEL_OUTPUT_INVALID"
    assert len(invalid.prompt_payloads) == 3
    assert result.trace["models"]["pass1"]["attempt_ledger"]["attempts"]


@pytest.mark.parametrize("truth_status", ("supported", "contradicted"))
def test_truth_records_flow_through_e2e(
    truth_status: str,
) -> None:
    text = "甲说乙拿走了他的手机。"
    base = default_case_context(text)
    context = base.model_copy(
        update={
            "truth_records": [
                PropositionTruthRecord(
                    proposition_slot="proposition-1",
                    truth_status=truth_status,
                    truth_known_at=base.source_known_at,
                    truth_evaluated_at=base.decision_time,
                    evidence_slots=["evidence-1"],
                )
            ]
        }
    )
    result = run_v6_case(text, context, mock_adapters())
    assert result.status == "success", result.error_message
    assert result.observation_snapshot.propositions[0].truth_status == truth_status
    honesty = next(
        item
        for item in result.feature_evaluation.feature_case_outcomes
        if item.feature_id == "ATOM-HONESTY"
    )
    expected = "present" if truth_status == "supported" else "not_present"
    assert honesty.feature_state == expected
    assert honesty.review_required is False


def test_truth_assertions_bind_to_model_proposition_slots() -> None:
    text = "甲说乙拿走了他的手机。"
    base = default_case_context(text)
    context = base.model_copy(
        update={
            "truth_assertions": [
                TruthAssertion(
                    proposition_ordinal=0,
                    truth_status="supported",
                )
            ]
        }
    )
    result = run_v6_case(text, context, mock_adapters())
    assert result.status == "success", result.error_message
    assert result.observation_snapshot.propositions[0].truth_status == "supported"
    assert result.trace["truth_records"][0]["proposition_slot"] == "proposition-1"
    assert result.trace["truth_records"][0]["truth_status"] == "supported"


def test_default_case_context_accepts_explicit_frozen_times() -> None:
    text = "社区按需求和公开规则分配取暖物资。"
    source_known_at = datetime(2026, 12, 5, tzinfo=timezone.utc)
    evidence_cutoff = datetime(2026, 12, 5, 1, tzinfo=timezone.utc)
    decision_time = datetime(2026, 12, 5, 2, tzinfo=timezone.utc)
    context = default_case_context(
        text,
        source_known_at=source_known_at,
        evidence_cutoff=evidence_cutoff,
        decision_time=decision_time,
    )
    assert context.source_known_at == source_known_at
    assert context.evidence_cutoff == evidence_cutoff
    assert context.decision_time == decision_time


def test_mock_e2e_preserves_explicit_frozen_times() -> None:
    text = "社区按需求和公开规则分配取暖物资。"
    source_known_at = datetime(2026, 12, 5, tzinfo=timezone.utc)
    evidence_cutoff = datetime(2026, 12, 5, 1, tzinfo=timezone.utc)
    decision_time = datetime(2026, 12, 5, 2, tzinfo=timezone.utc)
    result = run_v6_case(
        text,
        default_case_context(
            text,
            source_known_at=source_known_at,
            evidence_cutoff=evidence_cutoff,
            decision_time=decision_time,
        ),
        mock_adapters(),
    )
    assert result.status == "success", result.error_message
    case_context = result.trace["case_context"]
    assert datetime.fromisoformat(
        case_context["source_known_at"].replace("Z", "+00:00")
    ) == source_known_at
    assert datetime.fromisoformat(
        case_context["evidence_cutoff"].replace("Z", "+00:00")
    ) == evidence_cutoff
    assert datetime.fromisoformat(
        case_context["decision_time"].replace("Z", "+00:00")
    ) == decision_time


def test_default_case_context_rejects_invalid_frozen_time_order() -> None:
    text = "社区按需求和公开规则分配取暖物资。"
    with pytest.raises(ValueError, match="must be provided together"):
        default_case_context(
            text,
            decision_time=datetime(2026, 12, 5, 2, tzinfo=timezone.utc),
        )
    with pytest.raises(ValueError, match="source_known_at <= evidence_cutoff"):
        default_case_context(
            text,
            source_known_at=datetime(2026, 12, 5, 2, tzinfo=timezone.utc),
            evidence_cutoff=datetime(2026, 12, 5, 1, tzinfo=timezone.utc),
            decision_time=datetime(2026, 12, 5, tzinfo=timezone.utc),
        )
