from pathlib import Path

import pytest

from pol2_ir.llm_adapter import ModelTransportError
from pol2_ir.v6 import model_runtime
from pol2_ir.v6.model_runtime import (
    DeepSeekCompatibleAdapter,
    ModelRuntimeError,
    complete_with_one_repair,
    create_deepseek_adapter,
    load_runtime_environment,
    preflight_model,
    resolve_runtime_profile,
    strict_json_object,
)
from pol2_ir.model_profile import load_model_profiles


ROOT = Path(__file__).resolve().parents[1]


class FakeTransport:
    def __init__(self, response: str, response_model: str | None) -> None:
        self.response = response
        self.last_response_model = response_model
        self.last_http_status = 200
        self.payloads = []

    def complete(self, payload):
        self.payloads.append(payload)
        return self.response


class FlakyTransport:
    def __init__(self, failures, response='{"ok":true}') -> None:
        self.failures = list(failures)
        self.response = response
        self.last_response_model = "deepseek-flash"
        self.last_http_status = 200
        self.calls = 0

    def complete(self, payload):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        return self.response


class RepairAdapter:
    def __init__(self, responses):
        self.responses = list(responses)
        self.attempts = []
        self.prompt_payloads = []
        self.raw_outputs = []

    @property
    def metadata(self):
        return {"adapter": self.__class__.__name__}

    def complete(self, prompt_payload):
        self.prompt_payloads.append(prompt_payload)
        response = self.responses[len(self.attempts)]
        self.raw_outputs.append(response)
        self.attempts.append({"attempt_index": len(self.attempts)})
        return response

    def mark_last_attempt(self, *, status, errors=()):
        self.attempts[-1]["validation_status"] = status
        if errors:
            self.attempts[-1]["validation_errors"] = list(errors)


def test_env_file_is_loaded_without_secret_exposure(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text("DEEPSEEK_API_KEY=super-secret\n", encoding="utf-8")
    env = load_runtime_environment(env_path=env_path, environ={})
    assert env["DEEPSEEK_API_KEY"] == "super-secret"

    preflight = preflight_model(env_path=env_path, environ={})
    assert preflight.status == "READY"
    assert preflight.api_key_source == "DEEPSEEK_API_KEY"
    assert "super-secret" not in repr(preflight)
    assert load_runtime_environment(
        environ={}, load_default_env=False
    ) == {}


def test_default_runtime_does_not_read_hermes_env(
    tmp_path: Path,
    monkeypatch,
) -> None:
    default_env_path = tmp_path / "hermes.env"
    default_env_path.write_text(
        "DEEPSEEK_API_KEY=must-not-be-loaded\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(model_runtime, "DEFAULT_ENV_PATH", default_env_path)

    assert load_runtime_environment(environ={}) == {}
    preflight = preflight_model(environ={})
    assert preflight.status == "ENV_BLOCKED"
    assert preflight.api_key_source is None


def test_profiles_file_environment_overrides_default_profile_path(
    tmp_path: Path,
) -> None:
    profiles_path = tmp_path / "custom_profiles.yaml"
    profiles_path.write_text(
        """\
version: 1
default_profile: custom-local
profiles:
  custom-local:
    provider: openai-compatible
    endpoint: https://custom.example/v1/chat/completions
    request_model: custom-request-model
    response_model: custom-response-model
    api_key_env: CUSTOM_MODEL_KEY
    timeout_seconds: 12
""",
        encoding="utf-8",
    )
    environ = {
        "POL2_MODEL_PROFILES_FILE": str(profiles_path),
        "CUSTOM_MODEL_KEY": "profiles-file-test-secret",
    }

    resolved, _, key_source = resolve_runtime_profile(
        environ=environ,
        load_default_env=False,
    )
    adapter = create_deepseek_adapter(
        environ=environ,
        load_default_env=False,
    )

    assert resolved.name == "custom-local"
    assert resolved.endpoint == "https://custom.example/v1/chat/completions"
    assert resolved.request_model == "custom-request-model"
    assert key_source == "CUSTOM_MODEL_KEY"
    assert adapter.transport.api_key == "profiles-file-test-secret"
    assert adapter.transport.model == "custom-request-model"


def test_create_adapter_fails_closed_when_key_is_missing() -> None:
    with pytest.raises(ModelRuntimeError) as exc_info:
        create_deepseek_adapter(environ={}, load_default_env=False)

    assert exc_info.value.code == "ENV_BLOCKED"
    assert "missing API key" in exc_info.value.message


def test_explicit_env_file_supplies_profiles_path_key_and_limits(
    tmp_path: Path,
) -> None:
    profiles_path = tmp_path / "env_profiles.yaml"
    profiles_path.write_text(
        """\
version: 1
default_profile: env-file-profile
profiles:
  env-file-profile:
    provider: openai-compatible
    endpoint: https://env-file.example/v1/chat/completions
    request_model: env-file-model
    response_model: env-file-model
    api_key_env: ENV_FILE_MODEL_KEY
""",
        encoding="utf-8",
    )
    env_path = tmp_path / "runtime.env"
    env_path.write_text(
        "\n".join(
            [
                f"POL2_MODEL_PROFILES_FILE={profiles_path}",
                "ENV_FILE_MODEL_KEY=explicit-env-file-secret",
                "POL2_MODEL_MAX_OUTPUT_TOKENS=321",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    adapter = create_deepseek_adapter(
        env_path=env_path,
        environ={},
        load_default_env=False,
    )

    assert adapter.profile.name == "env-file-profile"
    assert adapter.transport.endpoint == "https://env-file.example/v1/chat/completions"
    assert adapter.transport.api_key == "explicit-env-file-secret"
    assert adapter.max_output_tokens == 321


def test_transport_enforces_response_model_allowlist() -> None:
    _, profiles = load_model_profiles(ROOT / "config/model_profiles.yaml")
    profile = profiles["deepseek"]
    allowed_transport = FakeTransport('{"ok":true}', "deepseek-flash")
    allowed = DeepSeekCompatibleAdapter(profile, allowed_transport)
    assert allowed.complete({"task": "pass1", "system": "json", "user": {}}) == '{"ok":true}'
    assert allowed.attempts[-1]["response_model"] == "deepseek-flash"
    assert "api_key" not in allowed.metadata
    assert allowed_transport.payloads[-1]["thinking"] == {"type": "disabled"}

    denied = DeepSeekCompatibleAdapter(
        profile, FakeTransport('{"ok":true}', "unapproved-model")
    )
    with pytest.raises(ModelRuntimeError, match="E_MODEL_RESPONSE_MODEL_NOT_ALLOWED"):
        denied.complete({"task": "pass1", "system": "json", "user": {}})


def test_retryable_transport_error_is_retried_and_ledgered() -> None:
    _, profiles = load_model_profiles(ROOT / "config/model_profiles.yaml")
    profile = profiles["deepseek"]
    transport = FlakyTransport(
        [
            ModelTransportError(
                "temporary failure",
                http_status=503,
                error_class="http_5xx",
                error_code="E_MODEL_HTTP_503",
            )
        ]
    )
    delays: list[float] = []
    adapter = DeepSeekCompatibleAdapter(
        profile,
        transport,
        retry_backoff_seconds=(0.0, 0.0),
        retry_sleep=delays.append,
    )

    assert adapter.complete({"task": "pass1", "system": "json", "user": {}}) == '{"ok":true}'
    assert transport.calls == 2
    assert delays == [0.0]
    assert len(adapter.attempts) == 2
    assert adapter.attempts[0]["error_code"] == "E_MODEL_HTTP_503"
    assert adapter.attempts[1]["is_retry"] is True
    assert adapter.attempts[1]["retry_of_attempt_index"] == 0
    assert adapter.attempt_ledger["transport_retry_count"] == 1


@pytest.mark.parametrize("http_status", [429, 500, 502, 503, 504])
def test_all_retryable_http_statuses_are_retried(http_status: int) -> None:
    _, profiles = load_model_profiles(ROOT / "config/model_profiles.yaml")
    profile = profiles["deepseek"]
    transport = FlakyTransport(
        [
            ModelTransportError(
                "temporary failure",
                http_status=http_status,
                error_class="http_429"
                if http_status == 429
                else "http_5xx",
                error_code=f"E_MODEL_HTTP_{http_status}",
            )
        ]
    )
    adapter = DeepSeekCompatibleAdapter(
        profile,
        transport,
        retry_backoff_seconds=(0.0, 0.0),
        retry_sleep=lambda delay: None,
    )

    adapter.complete({"task": "pass1", "system": "json", "user": {}})
    assert transport.calls == 2
    assert adapter.attempt_ledger["transport_retry_count"] == 1


def test_timeout_is_retried_and_recorded() -> None:
    _, profiles = load_model_profiles(ROOT / "config/model_profiles.yaml")
    profile = profiles["deepseek"]
    transport = FlakyTransport([TimeoutError("timed out")])
    adapter = DeepSeekCompatibleAdapter(
        profile,
        transport,
        retry_backoff_seconds=(0.0, 0.0),
        retry_sleep=lambda delay: None,
    )

    adapter.complete({"task": "pass1", "system": "json", "user": {}})
    assert transport.calls == 2
    assert adapter.attempts[0]["timeout"] is True


def test_non_retryable_http_error_fails_closed_after_one_call() -> None:
    _, profiles = load_model_profiles(ROOT / "config/model_profiles.yaml")
    profile = profiles["deepseek"]
    transport = FlakyTransport(
        [
            ModelTransportError(
                "unauthorized",
                http_status=401,
                error_class="http_4xx",
                error_code="E_MODEL_HTTP_401",
            )
        ]
    )
    adapter = DeepSeekCompatibleAdapter(
        profile,
        transport,
        retry_backoff_seconds=(0.0, 0.0),
        retry_sleep=lambda delay: None,
    )

    with pytest.raises(ModelRuntimeError, match="E_MODEL_HTTP_401"):
        adapter.complete({"task": "pass1", "system": "json", "user": {}})
    assert transport.calls == 1
    assert len(adapter.attempts) == 1


def test_transport_retry_exhaustion_keeps_every_attempt() -> None:
    _, profiles = load_model_profiles(ROOT / "config/model_profiles.yaml")
    profile = profiles["deepseek"]
    failures = [
        ModelTransportError(
            f"failure {index}",
            http_status=500,
            error_class="http_5xx",
            error_code="E_MODEL_HTTP_500",
        )
        for index in range(3)
    ]
    transport = FlakyTransport(failures)
    delays: list[float] = []
    adapter = DeepSeekCompatibleAdapter(
        profile,
        transport,
        retry_backoff_seconds=(0.25, 0.5),
        retry_sleep=delays.append,
    )

    with pytest.raises(ModelRuntimeError, match="E_MODEL_HTTP_500") as exc_info:
        adapter.complete({"task": "pass1", "system": "json", "user": {}})
    assert transport.calls == 3
    assert delays == [0.25, 0.5]
    assert len(exc_info.value.attempts) == 3
    assert [item["is_retry"] for item in exc_info.value.attempts] == [
        False,
        True,
        True,
    ]


def test_strict_json_repair_is_limited_to_one_attempt() -> None:
    adapter = RepairAdapter(["{bad-json", '{"ok":true, "ok":false}'])
    with pytest.raises(ModelRuntimeError) as exc_info:
        complete_with_one_repair(
            adapter,
            {"task": "pass1", "system": "json", "user": {}},
            validator=lambda payload: [],
        )
    assert exc_info.value.code == "E_MODEL_OUTPUT_INVALID"
    assert len(adapter.prompt_payloads) == 2
    assert adapter.prompt_payloads[1]["repair_feedback"]["attempt"] == 1
    assert all(item["validation_status"] == "invalid" for item in adapter.attempts)


def test_strict_json_rejects_duplicate_keys_and_non_finite_numbers() -> None:
    with pytest.raises(ValueError, match="duplicate JSON key"):
        strict_json_object('{"x":1,"x":2}')
    with pytest.raises(ValueError, match="non-finite"):
        strict_json_object('{"x":NaN}')
    assert strict_json_object('{"payload":1}') == {"payload": 1}
