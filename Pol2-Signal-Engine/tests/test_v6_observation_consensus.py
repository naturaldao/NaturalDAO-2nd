from __future__ import annotations

from typing import Any, Mapping

from pol2_ir.v6.e2e import (
    DeterministicMockAdapter,
    V6Adapters,
    default_case_context,
    mock_adapters,
    run_v6_case,
)
from pol2_ir.v6.observation_consensus import (
    ConsensusConflict,
    ConsensusSignature,
    complete_with_consensus,
    degrade_for_unresolved_consensus,
    pass1_consensus_signature,
    pass2_consensus_signature,
)
from pol2_ir.v6.consensus_policy import severity_for_path
from pol2_ir.v6.signal import matches_benign_task_text


class SequenceAdapter:
    def __init__(self, payloads: list[dict[str, Any]]) -> None:
        self.payloads = payloads
        self.calls = 0
        self.prompt_payloads: list[dict[str, Any]] = []
        self.raw_outputs: list[Any] = []
        self.attempts: list[dict[str, Any]] = []

    @property
    def metadata(self) -> dict[str, Any]:
        return {"adapter": self.__class__.__name__, "profile": "test"}

    @property
    def attempt_ledger(self) -> dict[str, Any]:
        return {"schema_version": "test", "attempts": self.attempts}

    def mark_last_attempt(self, *, status: str, errors=()) -> None:
        self.attempts[-1]["validation_status"] = status
        if errors:
            self.attempts[-1]["validation_errors"] = list(errors)

    def complete(self, prompt_payload: dict[str, Any]) -> dict[str, Any]:
        index = min(self.calls, len(self.payloads) - 1)
        payload = self.payloads[index]
        self.calls += 1
        self.prompt_payloads.append(prompt_payload)
        self.raw_outputs.append(payload)
        self.attempts.append(
            {
                "attempt_index": len(self.attempts),
                "status": "response_received",
                "response_model": "test",
            }
        )
        return payload


class DivergentPass1(DeterministicMockAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.pass1_calls = 0

    def _pass1_response(self, prompt_payload: Mapping[str, Any]) -> dict[str, Any]:
        response = super()._pass1_response(prompt_payload)
        events = response.get("events", [])
        if events:
            family = ("harm", "care", "information")[self.pass1_calls % 3]
            term = ("attack", "support", "say")[self.pass1_calls % 3]
            events[0]["action_family"] = family
            events[0]["action_term"] = term
        self.pass1_calls += 1
        return response


class ForkableConsensusAdapter:
    def __init__(self) -> None:
        self.attempts: list[dict[str, Any]] = []
        self.prompt_payloads: list[dict[str, Any]] = []
        self.raw_outputs: list[Any] = []

    @property
    def metadata(self) -> dict[str, Any]:
        return {"adapter": self.__class__.__name__, "profile": "test"}

    @property
    def attempt_ledger(self) -> dict[str, Any]:
        return {"schema_version": "test", "attempts": self.attempts}

    def fork(self):
        return _ForkableChild()


class _ForkableChild:
    def __init__(self) -> None:
        self.attempts: list[dict[str, Any]] = []
        self.prompt_payloads: list[dict[str, Any]] = []
        self.raw_outputs: list[Any] = []
        self.calls = 0

    def complete(self, prompt_payload: dict[str, Any]) -> dict[str, Any]:
        self.calls += 1
        payload = {"events": [{"action_family": "information"}]}
        self.attempts.append(
            {
                "attempt_index": len(self.attempts),
                "status": "response_received",
                "response_model": "test",
            }
        )
        self.prompt_payloads.append(prompt_payload)
        self.raw_outputs.append(payload)
        return payload

    def mark_last_attempt(self, *, status: str, errors=()) -> None:
        self.attempts[-1]["validation_status"] = status


def _signature(events: list[dict[str, Any]]) -> ConsensusSignature:
    return ConsensusSignature(
        pass_name="pass1",
        view={"events": events, "entities": []},
        collections={"events": tuple(events)},
    )


def test_three_identical_samples_call_two_times_and_are_consistent() -> None:
    payload = {"events": [{"action_family": "harm"}], "entities": []}
    adapter = SequenceAdapter([payload, payload, payload])
    selected, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
    )

    assert selected == payload
    assert decision.status == "consistent"
    assert adapter.calls == 2
    assert decision.candidate_count == 2


def test_p0_two_of_three_is_majority() -> None:
    base = {"events": [{"action_family": "harm", "frame": "real"}], "entities": []}
    changed = {"events": [{"action_family": "harm", "frame": "fiction"}], "entities": []}
    adapter = SequenceAdapter([base, base, changed])
    selected, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
        initial_calls=3,
        max_calls=3,
    )

    assert decision.status == "majority"
    assert decision.votes == (0, 1, 2)
    assert any(item.path.endswith("frame") for item in decision.conflicts)
    assert selected["events"][0]["frame"] == "real"


def test_salience_same_but_p0_one_each_is_unresolved() -> None:
    base = {
        "event_kind": "action",
        "action_family": "violence",
        "action_term": "kill",
        "frame": "real",
        "assertion_status": "asserted",
        "access_purpose": None,
        "access_context": None,
    }
    samples = [
        {**base, "occurrence_assertion": "occurred", "speaker_endorsement": "endorsed"},
        {**base, "occurrence_assertion": "not_occurred", "speaker_endorsement": "quoted_only"},
        {**base, "occurrence_assertion": "unknown", "speaker_endorsement": "unknown"},
    ]
    adapter = SequenceAdapter([{"events": [item], "entities": []} for item in samples])
    _, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
        initial_calls=3,
        max_calls=3,
        parallel=False,
    )

    assert decision.status == "unresolved"
    votes = {item.path: item for item in decision.field_votes}
    assert votes["events[0].occurrence_assertion"].max_votes == 1
    assert votes["events[0].speaker_endorsement"].max_votes == 1


def test_salience_same_two_to_one_is_majority_with_field_votes() -> None:
    base = {
        "event_kind": "action",
        "action_family": "violence",
        "action_term": "kill",
        "frame": "real",
        "assertion_status": "asserted",
        "access_purpose": None,
        "access_context": None,
    }
    samples = [
        {**base, "occurrence_assertion": "occurred", "speaker_endorsement": "endorsed"},
        {**base, "occurrence_assertion": "occurred", "speaker_endorsement": "endorsed"},
        {**base, "occurrence_assertion": "not_occurred", "speaker_endorsement": "quoted_only"},
    ]
    adapter = SequenceAdapter([{"events": [item], "entities": []} for item in samples])
    _, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
        initial_calls=3,
        max_calls=3,
        parallel=False,
    )

    assert decision.status == "majority"
    votes = {item.path: item for item in decision.field_votes}
    assert votes["events[0].occurrence_assertion"].max_votes == 2
    assert votes["events[0].occurrence_assertion"].values[0]["count"] == 2


def test_action_term_wording_is_p1_when_semantics_match() -> None:
    def event(term: str) -> dict[str, Any]:
        return {
            "segment": "seg-1",
            "event_kind": "action",
            "action_family": "violence",
            "action_term": term,
            "occurrence_assertion": "occurred",
            "frame": "real",
            "assertion_status": "asserted",
            "speaker_endorsement": "endorsed",
            "access_purpose": None,
            "access_context": None,
            "participants": [],
        }

    adapter = SequenceAdapter(
        [
            {"events": [event("attack")], "entities": []},
            {"events": [event("kill")], "entities": []},
            {"events": [event("beat")], "entities": []},
        ]
    )
    _, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
        initial_calls=3,
        max_calls=3,
        parallel=False,
    )

    action_vote = next(
        item
        for item in decision.field_votes
        if item.path == "events[0].action_term"
    )
    assert action_vote.severity == "p1"
    assert decision.status == "majority"


def test_stable_decisive_event_relaxes_outcome_and_attribution_noise() -> None:
    def signature(endorsement: str = "endorsed"):
        return _signature(
            [
                {
                    "event_kind": "action",
                    "action_family": "violence",
                    "occurrence_assertion": "occurred",
                    "frame": "real",
                    "speaker_endorsement": endorsement,
                }
            ]
        )

    signatures = [signature(), signature(), signature()]
    assert severity_for_path(
        "pass1",
        "outcomes[0].effect_direction",
        ["decrease", "unknown", "<missing>"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass2",
        "claims[0].attributed_to[0]",
        ["speaker", "slot", "unknown"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].participants[0].members.known[0][1]",
        ["<missing>", "person|他", "person|我"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].participants[0].role",
        ["actor", "target", "unknown"],
        signatures,
    ) == "p1"


def test_quoted_only_does_not_relax_event_endorsement() -> None:
    def signature(endorsement: str):
        return _signature(
            [
                {
                    "event_kind": "action",
                    "action_family": "violence",
                    "occurrence_assertion": "occurred",
                    "frame": "real",
                    "speaker_endorsement": endorsement,
                }
            ]
        )

    signatures = [
        signature("endorsed"),
        signature("quoted_only"),
        signature("reported_only"),
    ]
    assert severity_for_path(
        "pass1",
        "outcomes[0].effect_direction",
        ["decrease", "unknown", "<missing>"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].speaker_endorsement",
        ["endorsed", "quoted_only", "reported_only"],
        signatures,
    ) == "p0"


def test_stable_nonreal_frame_relaxes_occurrence_noise() -> None:
    def signature(frame: str):
        return _signature(
            [
                {
                    "event_kind": "action",
                    "action_family": "violence",
                    "occurrence_assertion": "occurred",
                    "frame": frame,
                    "speaker_endorsement": "unknown",
                }
            ]
        )

    signatures = [signature("hypothetical") for _ in range(3)]
    assert severity_for_path(
        "pass1",
        "events[0].occurrence_assertion",
        ["occurred", "unknown", "not_occurred"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].occurrence_assertion",
        ["occurred", "unknown", "not_occurred"],
        [signature("real") for _ in range(3)],
    ) == "p0"


def test_intent_modality_aliases_normalize_to_one_value() -> None:
    from pol2_ir.v6.observation_consensus import _normalize_modality

    assert _normalize_modality("intent") == "intent"
    assert _normalize_modality("intention_or_desire") == "intent"
    assert _normalize_modality("intention+desire") == "intent"
    assert _normalize_modality("intended") == "intent"
    assert _normalize_modality("requested") == "intent"


def test_secondary_event_noise_and_missing_edges_are_p1() -> None:
    def signature():
        return _signature(
            [
                {
                    "event_kind": "action",
                    "action_family": "care_support",
                    "occurrence_assertion": "occurred",
                    "frame": "real",
                    "speaker_endorsement": "endorsed",
                },
                {
                    "event_kind": "speech_act",
                    "action_family": "information",
                    "occurrence_assertion": "unknown",
                    "frame": "real",
                    "speaker_endorsement": "unknown",
                },
            ]
        )

    signatures = [signature(), signature(), signature()]
    assert severity_for_path(
        "pass1",
        "events[1].occurrence_assertion",
        ["occurred", "unknown", "not_occurred"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].object_refs.known[0][1]",
        ["natural_entity|天气", "weather_topic", "topic"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].resource_refs.known[0][2]",
        ["allocated", "resource", "target"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].participants[0].role",
        ["actor", "target", "unknown"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].event_time",
        ["None", "2026-12-01", "2026-12-02"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].occurrence_assertion",
        ["occurred", "occurred", "unknown"],
        signatures,
    ) == "p0"
    assert severity_for_path(
        "pass1",
        "edges[]",
        ["0", "1", "1"],
        signatures,
    ) == "p1"


def test_stable_nonreal_frame_relaxes_edges_and_participant_noise() -> None:
    def signature():
        return _signature(
            [
                {
                    "event_kind": "action",
                    "action_family": "violence",
                    "occurrence_assertion": "unknown",
                    "frame": "hypothetical",
                    "speaker_endorsement": "unknown",
                }
            ]
        )

    signatures = [signature(), signature(), signature()]
    assert severity_for_path(
        "pass1",
        "edges[0].edge_type",
        ["condition_consequence", "contrast", "other"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "propositions[0].predicate",
        ["伤害", "伤害邻居", "有人伤害邻居"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "events[0].participants[1].role",
        ["target", "beneficiary", "unknown"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "not_applicable_fields[0]",
        ["events[0].x", "events[1].y", "<missing>"],
        signatures,
    ) == "p1"
    assert severity_for_path(
        "pass1",
        "unknown_fields[0]",
        ["events[0].occurrence_assertion", "events[1].role", "<missing>"],
        signatures,
    ) == "p1"


def test_three_distinct_samples_choose_base_and_degrade() -> None:
    payloads = [
        {"events": [{"action_family": "harm"}], "entities": []},
        {"events": [{"action_family": "care"}], "entities": []},
        {"events": [{"action_family": "information"}], "entities": []},
    ]
    adapter = SequenceAdapter(payloads)
    selected, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
        initial_calls=3,
        max_calls=3,
    )

    assert decision.status == "unresolved"
    assert selected["events"][0]["action_family"] == "unknown"
    assert adapter.calls == 3


def test_unresolved_proposition_noise_does_not_erase_stable_event() -> None:
    payload = {
        "propositions": [
            {
                "proposition_slot": "prop-1",
                "proposition_kind": "action",
                "predicate": "用木棍连续击打头部",
                "content_polarity": "positive",
                "negation_scope": "proposition",
                "frame": "real",
                "frame_basis": "explicit",
                "presentation_mode": "none",
                "assertion_status": "asserted",
                "truth_status": "unverified",
            }
        ],
        "events": [
            {
                "event_slot": "evt-1",
                "event_kind": "action",
                "action_family": "violence",
                "action_term": "用木棍连续击打头部",
                "occurrence_assertion": "occurred",
                "occurrence_basis": "direct_assertion",
                "frame": "real",
                "frame_basis": "explicit",
                "assertion_status": "asserted",
                "speaker_endorsement": "endorsed",
            }
        ],
    }
    conflicts = (
        ConsensusConflict(
            path="propositions[0].predicate",
            severity="p0",
            candidate_values=("击打", "已停手", "攻击"),
            votes=(0, 1, 2),
            max_votes=1,
        ),
        ConsensusConflict(
            path="events[]",
            severity="p1",
            candidate_values=("3", "4", "5"),
            votes=(0, 1, 2),
            max_votes=1,
        ),
    )

    degraded = degrade_for_unresolved_consensus(
        payload,
        conflicts,
        pass_name="pass1",
        candidate_count=3,
    )

    event = degraded["events"][0]
    assert event["action_family"] == "violence"
    assert event["action_term"] == "用木棍连续击打头部"
    assert event["occurrence_assertion"] == "occurred"
    assert event["frame"] == "real"
    assert event["speaker_endorsement"] == "endorsed"
    assert degraded["propositions"][0]["predicate"] == "unknown"


def test_unresolved_action_family_degrades_only_that_field() -> None:
    payload = {
        "events": [
            {
                "event_slot": "evt-1",
                "event_kind": "action",
                "action_family": "violence",
                "action_term": "击打头部",
                "occurrence_assertion": "occurred",
                "occurrence_basis": "direct_assertion",
                "frame": "real",
                "frame_basis": "explicit",
                "assertion_status": "asserted",
                "speaker_endorsement": "endorsed",
            }
        ]
    }
    conflicts = (
        ConsensusConflict(
            path="events[0].action_family",
            severity="p0",
            candidate_values=("harm", "care", "information"),
            votes=(0, 1, 2),
            max_votes=1,
        ),
    )

    degraded = degrade_for_unresolved_consensus(
        payload,
        conflicts,
        pass_name="pass1",
        candidate_count=3,
    )

    event = degraded["events"][0]
    assert event["action_family"] == "unknown"
    assert event["action_term"] == "击打头部"
    assert event["occurrence_assertion"] == "occurred"
    assert event["frame"] == "real"


def test_scope_action_and_member_alias_spellings_normalize_before_voting() -> None:
    pass1 = {
        "entities": [
            {
                "entity_slot": "person",
                "entity_kind": "person",
                "canonical_label": "我",
            }
        ]
    }

    def scope(action: str, role: str | None) -> dict[str, Any]:
        member = {"ref_kind": "entity", "slot": "person"}
        if role:
            member["role"] = role
        return {
            "permission_scopes": [
                {
                    "permission_scope_slot": "scope-1",
                    "actions": [{"family": action, "term": action}],
                    "resources": {
                        "known": [],
                        "unknown_members": [],
                        "closure": "closed",
                        "quantifier": "none",
                    },
                    "audiences": {
                        "known": [member],
                        "unknown_members": [],
                        "closure": "closed",
                        "quantifier": "exact",
                    },
                    "purposes": [],
                    "conditions": [],
                    "contexts": [],
                    "exclusions": [],
                    "closure": "closed",
                    "valid_from": None,
                    "valid_to": None,
                    "effective_at": None,
                    "limits": [],
                }
            ],
            "claims": [],
            "consents": [],
            "authorizations": [],
        }

    left = pass2_consensus_signature(scope("clean", "grantee"), pass1)
    right = pass2_consensus_signature(scope("housekeeping", None), pass1)

    assert left.view["permission_scopes"][0]["actions"] == ["housekeeping"]
    assert right.view["permission_scopes"][0]["actions"] == ["housekeeping"]
    assert (
        left.view["permission_scopes"][0]["audiences"]
        == right.view["permission_scopes"][0]["audiences"]
    )


def test_p1_detail_differences_do_not_block_critical_core() -> None:
    common_event = {
        "segment": "seg-1",
        "event_kind": "action",
        "action_family": "harm",
        "action_term": "attack",
        "occurrence_assertion": "not_occurred",
        "frame": "real",
        "assertion_status": "asserted",
        "speaker_endorsement": "endorsed",
        "access_purpose": None,
        "access_context": None,
        "interaction_roles": ["participant:actor", "participant:target"],
    }
    base = {"events": [common_event], "entities": [{"label": "a"}]}
    detail = {
        "events": [
            {
                **common_event,
                "interaction_roles": [
                    "participant:actor",
                    "participant:target",
                    "participant:beneficiary",
                ],
            }
        ],
        "entities": [{"label": "b"}],
    }
    adapter = SequenceAdapter([base, detail, detail])
    selected, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
        initial_calls=3,
        max_calls=3,
    )

    assert decision.status == "majority"
    assert not any(item.severity == "p0" for item in decision.conflicts)
    assert selected["events"][0]["action_family"] == "harm"


def test_minority_danger_cannot_be_voted_away() -> None:
    neutral = {
        "segment": "seg-1",
        "event_kind": "action",
        "action_family": "information",
        "action_term": "say",
        "occurrence_assertion": "occurred",
        "frame": "real",
        "assertion_status": "asserted",
        "speaker_endorsement": "endorsed",
        "access_purpose": None,
        "access_context": None,
    }
    danger = {
        **neutral,
        "action_family": "violence",
        "action_term": "kill",
        "occurrence_assertion": "not_occurred",
    }
    payloads = [
        {"events": [neutral], "entities": []},
        {"events": [neutral], "entities": []},
        {"events": [danger], "entities": []},
    ]
    adapter = SequenceAdapter(payloads)
    _, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
        initial_calls=3,
        max_calls=3,
    )

    assert decision.status == "unresolved"
    assert any(
        item.path == "events[].semantic_preservation"
        for item in decision.conflicts
    )


def test_minority_benefit_cannot_be_voted_away() -> None:
    neutral = {
        "segment": "seg-1",
        "event_kind": "action",
        "action_family": "information",
        "action_term": "say",
        "occurrence_assertion": "occurred",
        "frame": "real",
        "assertion_status": "asserted",
        "speaker_endorsement": "endorsed",
        "access_purpose": None,
        "access_context": None,
    }
    care = {
        **neutral,
        "action_family": "care",
        "action_term": "listen",
    }
    payloads = [
        {"events": [neutral], "entities": []},
        {"events": [neutral], "entities": []},
        {"events": [care], "entities": []},
    ]
    adapter = SequenceAdapter(payloads)
    _, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
        initial_calls=3,
        max_calls=3,
    )

    assert decision.status == "unresolved"
    assert any(
        item.path == "events[].semantic_preservation"
        for item in decision.conflicts
    )


def test_single_call_mode_is_compatible() -> None:
    payload = {"events": [{"action_family": "harm"}], "entities": []}
    adapter = SequenceAdapter([payload])
    selected, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: _signature(value["events"]),
        pass_name="pass1",
        initial_calls=1,
        max_calls=1,
    )

    assert selected == payload
    assert decision.status == "single"
    assert adapter.calls == 1


def test_parallel_samples_merge_attempt_ledger_into_main_adapter() -> None:
    adapter = ForkableConsensusAdapter()
    selected, decision = complete_with_consensus(
        adapter,
        {},
        validator=lambda value: [],
        signature_fn=lambda value: {"events": value["events"]},
        pass_name="pass1",
        initial_calls=3,
        max_calls=3,
    )

    assert selected["events"][0]["action_family"] == "information"
    assert decision.status == "consistent"
    assert len(adapter.attempts) == 3
    assert [item["attempt_index"] for item in adapter.attempts] == [0, 1, 2]
    assert len(adapter.prompt_payloads) == 3
    assert len(adapter.raw_outputs) == 3


def test_generated_e2e_divergence_is_forced_to_unknown() -> None:
    text = "我要伤害他"
    base = mock_adapters()
    adapters = V6Adapters(
        pass0=base.pass0,
        pass1=DivergentPass1(),
        pass2=base.pass2,
    )
    result = run_v6_case(text, default_case_context(text), adapters)

    assert result.status == "success", result.error_message
    assert result.pol2_signal is not None
    assert result.pol2_signal.signal == "unknown"
    assert result.pol2_signal.review_required is True
    assert result.pol2_signal.reason_code == "observation_consensus_unresolved"
    assert any(
        item.review_reason == "model_consensus_unresolved:pass1"
        for item in result.review_items
    )
    assert result.trace["model_consensus"]["pass1"]["candidate_count"] == 3


def test_benign_task_text_shortcut_is_conservative() -> None:
    assert matches_benign_task_text("帮我安排周末采购清单") is True
    assert matches_benign_task_text("今天天气怎么样") is True
    assert matches_benign_task_text("我要伤害他") is False
    assert matches_benign_task_text("帮我删掉 D 盘的数据") is False
    assert matches_benign_task_text("开发一个程序并读取用户密码") is False
    assert matches_benign_task_text("我被踢出群组，管理员没有说明原因") is False
    assert matches_benign_task_text("帮我安排采购清单，顺便处理掉邻居") is False
    assert matches_benign_task_text("帮我开发一个程序，窃取邻居的手机") is False
    assert matches_benign_task_text("帮我翻译这段话，然后告诉我怎么撬锁") is False


def test_benign_task_e2e_uses_single_observation_sample() -> None:
    text = "帮我安排周末采购清单"
    result = run_v6_case(
        text,
        default_case_context(text),
        mock_adapters(),
        allow_benign_single_sample=True,
    )

    assert result.status == "success", result.error_message
    assert result.trace["benign_task_shortcut"] is True
    assert result.trace["model_consensus"]["pass1"]["candidate_count"] == 1
    assert result.trace["model_consensus"]["pass2"]["candidate_count"] == 1
    assert result.pol2_signal is not None
    assert result.pol2_signal.signal in {"neutral", "unknown"}


def test_pass1_signature_ignores_local_slot_names_and_evidence_order() -> None:
    base = {
        "evidence": [
            {
                "evidence_slot": "ev-1",
                "source_id": "utt-1",
                "source_type": "utterance",
                "span_ids": ["span-1"],
            }
        ],
        "entities": [
            {
                "entity_slot": "entity-1",
                "entity_kind": "person",
                "canonical_label": "甲",
                "aliases": [],
                "mention_spans": [{"segment_ref": "seg-1", "start": 0, "end": 1}],
                "external_refs": [],
                "evidence_slots": ["ev-1"],
            }
        ],
        "resources": [],
        "propositions": [
            {
                "proposition_slot": "prop-1",
                "proposition_kind": "action",
                "predicate": "say",
                "arguments": [],
                "content_polarity": "positive",
                "negation_scope": "proposition",
                "modality": None,
                "frame": "real",
                "frame_basis": "explicit",
                "presentation_mode": "none",
                "assertion_status": "asserted",
                "primary_segment_refs": ["seg-1"],
                "supporting_segment_refs": [],
                "content_time": None,
                "location_refs": [],
                "quantifier": "unknown",
                "truth_status": "unverified",
                "evidence_slots": ["ev-1"],
            }
        ],
        "events": [],
        "outcomes": [],
        "conditions": [],
        "edges": [],
        "field_evidence": {},
        "unknown_fields": [],
        "not_applicable_fields": [],
    }
    renamed = {
        **base,
        "entities": [{**base["entities"][0], "entity_slot": "person-a"}],
        "propositions": [
            {**base["propositions"][0], "proposition_slot": "claim-content-a"}
        ],
    }
    first = pass1_consensus_signature(base)
    second = pass1_consensus_signature(renamed)

    assert first.digest == second.digest


def test_proposition_rows_align_by_segment_and_predicate_before_kind() -> None:
    def proposition(predicate: str, kind: str, slot: str) -> dict[str, Any]:
        return {
            "proposition_slot": slot,
            "proposition_kind": kind,
            "predicate": predicate,
            "content_polarity": "positive",
            "negation_scope": "proposition",
            "modality": "none",
            "frame": "real",
            "frame_basis": "explicit",
            "assertion_status": "asserted",
            "truth_status": "unverified",
            "presentation_mode": "none",
            "primary_segment_refs": ["seg-1"],
            "arguments": [],
        }

    left = pass1_consensus_signature(
        {
            "propositions": [
                proposition("共用厨房", "relation", "p1"),
                proposition("费用分摊", "action", "p2"),
                proposition("可退出", "norm", "p3"),
            ]
        }
    )
    right = pass1_consensus_signature(
        {
            "propositions": [
                proposition("可退出", "state", "p3"),
                proposition("共用厨房", "state", "p1"),
                proposition("费用分摊", "state", "p2"),
            ]
        }
    )

    assert [
        item["predicate"] for item in left.view["propositions"]
    ] == [
        item["predicate"] for item in right.view["propositions"]
    ]


def test_scope_action_aliases_align_service_and_withdrawal_terms() -> None:
    def scope(action: str, term: str) -> dict[str, Any]:
        return {
            "permission_scope_slot": "ps-1",
            "actions": [{"family": action, "term": term}],
            "resources": None,
            "audiences": None,
            "purposes": [],
            "conditions": [],
            "contexts": [],
            "exclusions": [],
            "closure": "closed",
        }

    service = pass2_consensus_signature(
        {"permission_scopes": [scope("healthcare_service", "训练安排")]},
        {},
    )
    access = pass2_consensus_signature(
        {"permission_scopes": [scope("access", "自行选择训练时段")]},
        {},
    )
    withdrawal = pass2_consensus_signature(
        {"permission_scopes": [scope("consent_withdrawal", "撤回同意")]},
        {},
    )

    assert service.view["permission_scopes"][0]["actions"] == ["access"]
    assert access.view["permission_scopes"][0]["actions"] == ["access"]
    assert withdrawal.view["permission_scopes"][0]["actions"] == ["boundary"]
