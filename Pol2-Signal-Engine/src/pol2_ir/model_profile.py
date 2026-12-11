from __future__ import annotations

import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Mapping

import yaml


PACKAGED_PROFILES_PATH = Path(__file__).with_name("model_profiles.yaml")
REPOSITORY_PROFILES_PATH = Path(__file__).resolve().parents[2] / "config" / "model_profiles.yaml"
DEFAULT_PROFILES_PATH = (
    REPOSITORY_PROFILES_PATH if REPOSITORY_PROFILES_PATH.is_file() else PACKAGED_PROFILES_PATH
)
PROFILE_ENV = "POL2_MODEL_PROFILE"
PROFILES_FILE_ENV = "POL2_MODEL_PROFILES_FILE"


@dataclass(frozen=True)
class ModelProfile:
    """Vendor-neutral settings for one OpenAI-compatible model endpoint."""

    name: str
    provider: str
    endpoint: str
    request_model: str
    response_model: str | None = None
    model_id: str | None = None
    api_key_env: str = "POL2_MODEL_API_KEY"
    timeout_seconds: float = 90.0
    ca_file: str | None = None
    approved_response_models: tuple[str, ...] = ()
    disable_thinking: bool = False

    @property
    def effective_model_id(self) -> str:
        return self.model_id or self.response_model or self.request_model

    def as_dict(self) -> dict[str, Any]:
        """Return non-secret profile metadata safe for reports and logs."""

        return {
            "profile": self.name,
            "provider": self.provider,
            "endpoint": self.endpoint,
            "request_model": self.request_model,
            "response_model": self.response_model,
            "model_id": self.effective_model_id,
            "api_key_env": self.api_key_env,
            "timeout_seconds": self.timeout_seconds,
            "ca_file": self.ca_file,
            "approved_response_models": list(self.approved_response_models),
            "disable_thinking": self.disable_thinking,
        }


def _required_text(data: Mapping[str, Any], key: str, *, context: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"E_MODEL_PROFILE: {context}.{key} must be a non-empty string")
    return value.strip()


def _optional_text(data: Mapping[str, Any], key: str, *, context: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"E_MODEL_PROFILE: {context}.{key} must be a string")
    return value.strip() or None


def _profile_from_mapping(name: str, data: Mapping[str, Any]) -> ModelProfile:
    context = f"profiles.{name}"
    request_model = data.get("request_model", data.get("model"))
    if not isinstance(request_model, str) or not request_model.strip():
        raise ValueError(f"E_MODEL_PROFILE: {context}.request_model must be a non-empty string")

    timeout_value = data.get("timeout_seconds", 90.0)
    if isinstance(timeout_value, bool) or not isinstance(timeout_value, (int, float)):
        raise ValueError(f"E_MODEL_PROFILE: {context}.timeout_seconds must be a number")
    timeout_seconds = float(timeout_value)
    if timeout_seconds <= 0:
        raise ValueError(f"E_MODEL_PROFILE: {context}.timeout_seconds must be positive")

    raw_approved_models = data.get("approved_response_models", [])
    if not isinstance(raw_approved_models, list) or any(
        not isinstance(item, str) or not item.strip() for item in raw_approved_models
    ):
        raise ValueError(
            f"E_MODEL_PROFILE: {context}.approved_response_models must be a string array"
        )
    approved_response_models = tuple(
        dict.fromkeys(item.strip() for item in raw_approved_models)
    )
    disable_thinking = data.get("disable_thinking", False)
    if not isinstance(disable_thinking, bool):
        raise ValueError(
            f"E_MODEL_PROFILE: {context}.disable_thinking must be a boolean"
        )

    return ModelProfile(
        name=name,
        provider=_required_text(data, "provider", context=context),
        endpoint=_required_text(data, "endpoint", context=context),
        request_model=request_model.strip(),
        response_model=_optional_text(data, "response_model", context=context),
        model_id=_optional_text(data, "model_id", context=context),
        api_key_env=_optional_text(data, "api_key_env", context=context) or "POL2_MODEL_API_KEY",
        timeout_seconds=timeout_seconds,
        ca_file=_optional_text(data, "ca_file", context=context),
        approved_response_models=approved_response_models,
        disable_thinking=disable_thinking,
    )


def load_model_profiles(path: str | Path | None = None) -> tuple[str, dict[str, ModelProfile]]:
    """Load profiles from YAML and return the configured default name."""

    profile_path = Path(path or DEFAULT_PROFILES_PATH).expanduser()
    try:
        document = yaml.safe_load(profile_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValueError(f"E_MODEL_PROFILE: cannot read profiles file {profile_path}: {exc}") from None
    except yaml.YAMLError as exc:
        raise ValueError(f"E_MODEL_PROFILE: invalid YAML in {profile_path}: {exc}") from None

    if not isinstance(document, dict):
        raise ValueError("E_MODEL_PROFILE: profiles document must be a mapping")
    raw_profiles = document.get("profiles")
    if not isinstance(raw_profiles, dict) or not raw_profiles:
        raise ValueError("E_MODEL_PROFILE: profiles must be a non-empty mapping")

    profiles: dict[str, ModelProfile] = {}
    for raw_name, raw_profile in raw_profiles.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("E_MODEL_PROFILE: profile names must be non-empty strings")
        if not isinstance(raw_profile, dict):
            raise ValueError(f"E_MODEL_PROFILE: profiles.{raw_name} must be a mapping")
        profiles[raw_name.strip()] = _profile_from_mapping(raw_name.strip(), raw_profile)

    default_profile = document.get("default_profile")
    if not isinstance(default_profile, str) or not default_profile.strip():
        raise ValueError("E_MODEL_PROFILE: default_profile must be a non-empty string")
    default_profile = default_profile.strip()
    if default_profile not in profiles:
        raise ValueError(f"E_MODEL_PROFILE: default_profile {default_profile!r} is not defined")
    return default_profile, profiles


def _env_value(environ: Mapping[str, str], key: str) -> str | None:
    value = environ.get(key)
    if value is None:
        return None
    return value.strip() or None


def resolve_model_profile(
    profile: str | ModelProfile | None = None,
    *,
    path: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> ModelProfile:
    """Resolve a profile, with environment variables taking precedence.

    ``profile`` is the caller's default. ``POL2_MODEL_PROFILE`` may select a
    different named profile. Model, endpoint, provider, timeout and CA overrides
    are then applied field by field so deployments can redirect the same profile.
    """

    env = os.environ if environ is None else environ
    profile_path = path or env.get(PROFILES_FILE_ENV) or DEFAULT_PROFILES_PATH

    selected_profile = _env_value(env, PROFILE_ENV)
    if selected_profile is not None:
        _, profiles = load_model_profiles(profile_path)
        if selected_profile not in profiles:
            raise ValueError(f"E_MODEL_PROFILE: unknown profile {selected_profile!r}")
        resolved = profiles[selected_profile]
    elif isinstance(profile, ModelProfile):
        resolved = profile
    else:
        default_profile, profiles = load_model_profiles(profile_path)
        selected = profile or default_profile
        if selected not in profiles:
            raise ValueError(f"E_MODEL_PROFILE: unknown profile {selected!r}")
        resolved = profiles[selected]

    provider = _env_value(env, "POL2_MODEL_PROVIDER") or resolved.provider
    endpoint = _env_value(env, "POL2_MODEL_ENDPOINT") or resolved.endpoint
    request_model_override = (
        _env_value(env, "POL2_MODEL_REQUEST_MODEL")
        or _env_value(env, "POL2_MODEL_NAME")
    )
    request_model = request_model_override or resolved.request_model
    response_model_override = _env_value(env, "POL2_MODEL_RESPONSE_MODEL")
    model_id_override = _env_value(env, "POL2_MODEL_ID")
    if response_model_override is not None:
        response_model = response_model_override
    elif request_model_override is not None:
        response_model = None
    else:
        response_model = resolved.response_model
    if model_id_override is not None:
        model_id = model_id_override
    elif request_model_override is not None:
        model_id = f"http-{request_model}"
    else:
        model_id = resolved.model_id
    approved_response_models = resolved.approved_response_models
    if response_model_override is not None:
        approved_response_models = (response_model_override,)
    elif request_model_override is not None:
        approved_response_models = (request_model,)
    api_key_env = _env_value(env, "POL2_MODEL_API_KEY_ENV") or resolved.api_key_env

    timeout_seconds = resolved.timeout_seconds
    timeout_override = _env_value(env, "POL2_MODEL_TIMEOUT_SECONDS")
    if timeout_override is not None:
        try:
            timeout_seconds = float(timeout_override)
        except ValueError:
            raise ValueError("E_MODEL_PROFILE: POL2_MODEL_TIMEOUT_SECONDS must be a number") from None
        if timeout_seconds <= 0:
            raise ValueError("E_MODEL_PROFILE: POL2_MODEL_TIMEOUT_SECONDS must be positive")

    ca_file = resolved.ca_file
    if "POL2_MODEL_CA_FILE" in env:
        ca_file = _env_value(env, "POL2_MODEL_CA_FILE")

    return replace(
        resolved,
        provider=provider,
        endpoint=endpoint,
        request_model=request_model,
        response_model=response_model,
        model_id=model_id,
        api_key_env=api_key_env,
        timeout_seconds=timeout_seconds,
        ca_file=ca_file,
        approved_response_models=approved_response_models,
    )


def load_model_profile(
    profile: str | ModelProfile | None = None,
    *,
    path: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> ModelProfile:
    """Compatibility entry point for callers that do not distinguish loading from resolution."""

    return resolve_model_profile(profile, path=path, environ=environ)
