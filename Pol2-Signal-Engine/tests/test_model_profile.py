from pathlib import Path

import yaml

from pol2_ir.llm_adapter import HttpDecompositionAdapter
from pol2_ir.model_profile import load_model_profiles, resolve_model_profile


ROOT = Path(__file__).resolve().parents[1]
PROFILES_PATH = ROOT / "config" / "model_profiles.yaml"


def test_repository_profiles_include_default_deepseek_and_generic_template():
    default_name, profiles = load_model_profiles(PROFILES_PATH)

    assert default_name == "deepseek"
    assert profiles["deepseek"].provider == "deepseek"
    assert profiles["deepseek"].endpoint == "https://api.deepseek.com/v1/chat/completions"
    assert profiles["deepseek"].request_model == "deepseek-v4-flash"
    assert profiles["deepseek"].response_model == "deepseek-flash"
    assert profiles["deepseek"].approved_response_models == (
        "deepseek-flash",
        "deepseek-v4-flash",
    )
    assert profiles["deepseek"].api_key_env == "DEEPSEEK_API_KEY"
    assert profiles["generic-openai-compatible"].provider == "openai-compatible"
    raw_profiles = yaml.safe_load(PROFILES_PATH.read_text(encoding="utf-8"))["profiles"]
    assert all("api_key" not in raw_profile for raw_profile in raw_profiles.values())
    packaged = ROOT / "src" / "pol2_ir" / "model_profiles.yaml"
    assert packaged.read_bytes() == PROFILES_PATH.read_bytes()


def test_environment_selects_profile_and_overrides_its_fields():
    profile = resolve_model_profile(
        "generic-openai-compatible",
        path=PROFILES_PATH,
        environ={
            "POL2_MODEL_PROFILE": "deepseek",
            "POL2_MODEL_PROVIDER": "gateway-vendor",
            "POL2_MODEL_ENDPOINT": "https://gateway.example/v1/chat/completions",
            "POL2_MODEL_NAME": "request-model-from-env",
            "POL2_MODEL_RESPONSE_MODEL": "response-model-from-env",
            "POL2_MODEL_ID": "deployment-version-7",
            "POL2_MODEL_TIMEOUT_SECONDS": "12.5",
            "POL2_MODEL_CA_FILE": "/tmp/model-ca.pem",
        },
    )

    assert profile.name == "deepseek"
    assert profile.provider == "gateway-vendor"
    assert profile.endpoint == "https://gateway.example/v1/chat/completions"
    assert profile.request_model == "request-model-from-env"
    assert profile.response_model == "response-model-from-env"
    assert profile.effective_model_id == "deployment-version-7"
    assert profile.approved_response_models == ("response-model-from-env",)
    assert profile.timeout_seconds == 12.5
    assert profile.ca_file == "/tmp/model-ca.pem"


def test_request_model_override_does_not_keep_another_models_response_identity():
    profile = resolve_model_profile(
        "deepseek",
        path=PROFILES_PATH,
        environ={"POL2_MODEL_NAME": "replacement-request-model"},
    )

    assert profile.request_model == "replacement-request-model"
    assert profile.response_model is None
    assert profile.model_id == "http-replacement-request-model"
    assert profile.effective_model_id == "http-replacement-request-model"
    assert profile.approved_response_models == ("replacement-request-model",)


def test_from_env_accepts_profile_default_and_reads_key_only_from_environment():
    adapter = HttpDecompositionAdapter.from_env(
        "generic-openai-compatible",
        config_path=PROFILES_PATH,
        environ={
            "POL2_MODEL_ENDPOINT": "http://127.0.0.1:9876/v1/chat/completions",
            "POL2_MODEL_NAME": "local-test-model",
            "POL2_MODEL_ID": "local-test-v1",
            "POL2_MODEL_API_KEY": "test-only-secret",
        },
    )

    assert adapter.transport.endpoint == "http://127.0.0.1:9876/v1/chat/completions"
    assert adapter.transport.model == "local-test-model"
    assert adapter.transport.api_key == "test-only-secret"
    assert adapter.allow_legacy_wire is False
    metadata = adapter.metadata
    assert {key: metadata[key] for key in (
        "profile",
        "provider",
        "endpoint",
        "request_model",
        "response_model",
        "model_id",
        "configured_model_id",
        "approved_response_models",
    )} == {
        "profile": "generic-openai-compatible",
        "provider": "openai-compatible",
        "endpoint": "http://127.0.0.1:9876/v1/chat/completions",
        "request_model": "local-test-model",
        "response_model": None,
        "model_id": "local-test-v1",
        "configured_model_id": "local-test-v1",
        "approved_response_models": ["local-test-model"],
    }
    assert metadata["cache_hit"] is False
    assert metadata["cache_key"] is None
    assert metadata["cache_file_sha256"] is None
    assert "test-only-secret" not in repr(adapter.metadata)
    assert "test-only-secret" not in repr(adapter.transport)


def test_deepseek_profile_can_use_existing_deepseek_key_environment():
    adapter = HttpDecompositionAdapter.from_env(
        config_path=PROFILES_PATH,
        environ={"DEEPSEEK_API_KEY": "deepseek-test-only-secret"},
    )

    assert adapter.profile_name == "deepseek"
    assert adapter.transport.endpoint == "https://api.deepseek.com/v1/chat/completions"
    assert adapter.transport.model == "deepseek-v4-flash"
    assert adapter.transport.api_key == "deepseek-test-only-secret"
    assert adapter.metadata["approved_response_models"] == [
        "deepseek-flash",
        "deepseek-v4-flash",
    ]
