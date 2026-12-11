from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

from pol2_ir import cli
from pol2_ir.v6.contracts import AssertionStatus, FrameKind
from pol2_ir.v6.model_runtime import ModelRuntimeError


class _Value:
    def __init__(self, payload):
        self.payload = payload

    def model_dump(self, *, mode):
        assert mode == "json"
        return self.payload


def test_cli_decide_maps_context_and_serializes_v6_result(
    monkeypatch,
    capsys,
) -> None:
    adapter_calls = []
    run_calls = []
    reasoning_chain = {
        "schema_version": "pol2-v6-reasoning-trace-v1",
        "steps": [{"step": "feature_reduction"}],
    }

    def fake_create_adapter(**kwargs):
        adapter_calls.append(kwargs)
        return SimpleNamespace(metadata={"adapter": "fake"})

    def fake_run(text, context, **kwargs):
        run_calls.append((text, context, kwargs))
        return SimpleNamespace(
            status="success",
            pol2_signal=_Value({"signal": "neutral", "coverage": "covered"}),
            feature_evaluation=_Value(
                {"feature_case_outcomes": [{"feature_id": "feature-1"}]}
            ),
            policy_output=_Value(
                {"action": "pass", "reason_code": "policy_pass"}
            ),
            trace={
                "engine_version": "pol2-v6-single-observation-e2e-v1",
                "reasoning_chain": reasoning_chain,
            },
            error_code=None,
            error_message=None,
        )

    monkeypatch.setattr(cli, "create_deepseek_adapter", fake_create_adapter)
    monkeypatch.setattr(cli, "run_v6_single_case", fake_run)

    exit_code = cli.main(
        [
            "decide",
            "--text",
            "这是一段测试文本",
            "--model-profile",
            "generic-openai-compatible",
            "--profile-file",
            "/tmp/profiles.yaml",
            "--env-file",
            "/tmp/runtime.env",
            "--case-id",
            "cli-decide-1",
            "--context",
            "board review",
            "--speaker",
            "author",
            "--addressee",
            "reviewer",
            "--world-mode",
            "fiction",
            "--quote-mode",
            "direct",
            "--speaker-endorsement",
            "endorsed",
            "--decision-time",
            "2026-12-11T10:00:00+08:00",
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["case_id"] == "cli-decide-1"
    assert payload["status"] == "success"
    assert payload["pol2_signal"]["signal"] == "neutral"
    assert payload["feature_evaluation"]["feature_case_outcomes"][0]["feature_id"] == "feature-1"
    assert payload["policy_output"]["action"] == "pass"
    assert payload["reasoning_chain"] == reasoning_chain
    assert payload["trace"]["reasoning_chain"] == reasoning_chain
    assert set(payload) >= {
        "status",
        "pol2_signal",
        "feature_evaluation",
        "policy_output",
        "reasoning_chain",
        "trace",
    }

    assert adapter_calls == [
        {
            "profile": "generic-openai-compatible",
            "profile_path": "/tmp/profiles.yaml",
            "env_path": "/tmp/runtime.env",
            "load_default_env": False,
        },
        {
            "profile": "generic-openai-compatible",
            "profile_path": "/tmp/profiles.yaml",
            "env_path": "/tmp/runtime.env",
            "load_default_env": False,
        },
    ]
    assert len(run_calls) == 1
    text, context, run_kwargs = run_calls[0]
    assert text == "这是一段测试文本"
    assert context.case_id == "cli-decide-1"
    assert context.structural_context == (
        "board review\nspeaker_endorsement=endorsed"
    )
    assert context.speaker_mention == "author"
    assert context.addressee_mentions == ["reviewer"]
    assert context.default_frame == FrameKind.FICTION
    assert context.default_assertion_status == AssertionStatus.QUOTED
    assert context.decision_time == datetime.fromisoformat(
        "2026-12-11T10:00:00+08:00"
    )
    assert run_kwargs["pass0_adapter"] is not run_kwargs["observation_adapter"]


def test_cli_decide_emits_structured_env_block(monkeypatch, capsys) -> None:
    def fail_adapter(**kwargs):
        raise ModelRuntimeError("ENV_BLOCKED", "missing API key: POL2_MODEL_API_KEY")

    monkeypatch.setattr(cli, "create_deepseek_adapter", fail_adapter)

    exit_code = cli.main(
        [
            "decide",
            "--text",
            "测试文本",
            "--case-id",
            "missing-key",
            "--decision-time",
            "2026-12-11T10:00:00+08:00",
        ]
    )

    assert exit_code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "env_blocked"
    assert payload["error_code"] == "ENV_BLOCKED"
    assert payload["pol2_signal"] is None
    assert payload["feature_evaluation"] is None
    assert payload["policy_output"] is None
    assert payload["reasoning_chain"] is None
    assert payload["trace"] == {"attempts": []}
