from __future__ import annotations

import copy
import json
import os
import re
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal, Mapping, Protocol, Sequence, runtime_checkable

from ..io import canonical_json, sha256_text
from ..llm_adapter import (
    DEFAULT_RETRY_BACKOFF_SECONDS,
    MAX_TRANSPORT_RETRIES,
    HttpJsonTransport,
    ModelTransport,
    ModelTransportError,
)
from ..model_profile import ModelProfile, resolve_model_profile
from ..runtime_assets import default_runtime_root
from .contracts import canonical_hash

try:
    import certifi
except ImportError:  # pragma: no cover - certifi is a project dependency
    certifi = None


ROOT = default_runtime_root()
DEFAULT_PROFILE_PATH = ROOT / "config/model_profiles.yaml"
DEFAULT_ENV_PATH = Path.home() / ".hermes/.env"
ATTEMPT_LEDGER_VERSION = "pol2-v6-model-attempt-ledger-v1"
RETRYABLE_TRANSPORT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})


class ModelRuntimeError(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        attempts: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.attempts = [dict(item) for item in attempts]


@runtime_checkable
class V6ModelAdapter(Protocol):
    def complete(self, prompt_payload: dict[str, Any]) -> str | dict[str, Any]:
        ...

    @property
    def metadata(self) -> dict[str, Any]:
        ...


@dataclass(frozen=True)
class RuntimePreflight:
    status: Literal["READY", "ENV_BLOCKED"]
    profile: dict[str, Any]
    api_key_source: str | None
    detail: str


def _parse_env_file(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[key] = value
    return values


def load_runtime_environment(
    *,
    env_path: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
    load_default_env: bool = False,
) -> dict[str, str]:
    if env_path is not None:
        file_values = _parse_env_file(Path(env_path).expanduser())
    elif load_default_env:
        file_values = _parse_env_file(DEFAULT_ENV_PATH)
    else:
        file_values = {}
    result = dict(file_values)
    result.update(dict(os.environ if environ is None else environ))
    return result


def resolve_runtime_profile(
    profile: str | None = None,
    *,
    profile_path: str | Path | None = None,
    env_path: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
    load_default_env: bool = False,
) -> tuple[ModelProfile, dict[str, str], str | None]:
    environment = load_runtime_environment(
        env_path=env_path,
        environ=environ,
        load_default_env=load_default_env,
    )
    resolved = resolve_model_profile(
        profile,
        path=profile_path,
        environ=environment,
    )
    api_key = environment.get("POL2_MODEL_API_KEY") or environment.get(resolved.api_key_env)
    key_source = (
        "POL2_MODEL_API_KEY"
        if environment.get("POL2_MODEL_API_KEY")
        else resolved.api_key_env
        if api_key
        else None
    )
    return resolved, environment, key_source


def preflight_model(
    profile: str | None = None,
    *,
    profile_path: str | Path | None = None,
    env_path: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
    load_default_env: bool = False,
) -> RuntimePreflight:
    resolved, _, key_source = resolve_runtime_profile(
        profile,
        profile_path=profile_path,
        env_path=env_path,
        environ=environ,
        load_default_env=load_default_env,
    )
    if key_source is None:
        return RuntimePreflight(
            status="ENV_BLOCKED",
            profile=resolved.as_dict(),
            api_key_source=None,
            detail=f"missing API key: {resolved.api_key_env}",
        )
    return RuntimePreflight(
        status="READY",
        profile=resolved.as_dict(),
        api_key_source=key_source,
        detail="model profile and API key are available",
    )


def _strict_json_object(raw: str | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        payload = copy.deepcopy(dict(raw))
    elif isinstance(raw, str):
        def reject_constant(token: str) -> None:
            raise ValueError(f"non-finite JSON number is forbidden: {token}")

        def unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
            result: dict[str, Any] = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(f"duplicate JSON key is forbidden: {key!r}")
                result[key] = value
            return result

        payload = json.loads(
            raw,
            parse_constant=reject_constant,
            object_pairs_hook=unique_object,
        )
    else:
        raise ValueError("model response must be a JSON string or object")
    if not isinstance(payload, dict):
        raise ValueError("model response JSON root must be an object")
    return payload


def _infer_prompt_kind(
    prompt_payload: Mapping[str, Any],
) -> Literal["pass0", "pass1", "pass2", "single_observation"]:
    explicit = prompt_payload.get("task") or prompt_payload.get("pass_name")
    if explicit in {"single_observation", "observation_single"}:
        return "single_observation"
    if explicit in {"pass0", "semantic_segmentation", "semantic_segmentation_draft"}:
        return "pass0"
    if explicit in {"pass1", "observation_pass1"}:
        return "pass1"
    if explicit in {"pass2", "observation_pass2"}:
        return "pass2"
    user = prompt_payload.get("user")
    if isinstance(user, Mapping) and user.get("segmentation_input") is not None:
        return "pass0"
    raise ValueError("cannot infer pass kind from prompt payload")


def build_chat_payload(
    prompt_payload: Mapping[str, Any],
    *,
    request_model: str,
    temperature: float = 0.0,
    max_output_tokens: int | None = None,
    disable_thinking: bool = False,
) -> dict[str, Any]:
    system = prompt_payload.get("system")
    if not isinstance(system, str) or not system.strip():
        system = (
            "You are a strict JSON observation extractor. Return one JSON object only, "
            "with no Markdown, prose, comments, or additional keys."
        )
    user_payload = copy.deepcopy(prompt_payload.get("user", prompt_payload))
    if isinstance(user_payload, Mapping) and "repair_feedback" in prompt_payload:
        user_payload = dict(user_payload)
        user_payload["repair_feedback"] = prompt_payload["repair_feedback"]
    user_text = json.dumps(user_payload, ensure_ascii=False, sort_keys=True)
    payload = {
        "model": request_model,
        "temperature": temperature,
        "stream": False,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user_text},
        ],
    }
    if max_output_tokens is not None:
        payload["max_tokens"] = max_output_tokens
    if disable_thinking:
        payload["thinking"] = {"type": "disabled"}
    return payload


@dataclass
class DeepSeekCompatibleAdapter:
    profile: ModelProfile
    transport: ModelTransport
    temperature: float = 0.0
    max_output_tokens: int | None = None
    disable_thinking: bool | None = None
    attempts: list[dict[str, Any]] = field(default_factory=list)
    prompt_payloads: list[dict[str, Any]] = field(default_factory=list)
    raw_outputs: list[str | dict[str, Any]] = field(default_factory=list)
    retry_backoff_seconds: tuple[float, ...] = DEFAULT_RETRY_BACKOFF_SECONDS
    retry_sleep: Callable[[float], None] = field(default=time.sleep, repr=False)

    def __post_init__(self) -> None:
        if len(self.retry_backoff_seconds) != MAX_TRANSPORT_RETRIES or any(
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or value < 0
            for value in self.retry_backoff_seconds
        ):
            raise ValueError(
                "E_MODEL_RETRY: retry_backoff_seconds must contain two "
                "non-negative delays"
            )

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            **self.profile.as_dict(),
            "adapter": self.__class__.__name__,
            "attempt_ledger_version": ATTEMPT_LEDGER_VERSION,
            "transport_retry_policy": {
                "max_retries": MAX_TRANSPORT_RETRIES,
                "retryable_http_statuses": sorted(
                    RETRYABLE_TRANSPORT_HTTP_STATUSES
                ),
                "backoff_seconds": list(self.retry_backoff_seconds),
            },
        }

    @property
    def attempt_ledger(self) -> dict[str, Any]:
        return {
            "schema_version": ATTEMPT_LEDGER_VERSION,
            "attempts": copy.deepcopy(self.attempts),
            "transport_retry_count": sum(
                bool(item.get("is_retry")) for item in self.attempts
            ),
        }

    def _retryable_transport_error(self, error: Exception) -> bool:
        if isinstance(error, (TimeoutError, socket.timeout)):
            return True
        if getattr(error, "error_class", None) == "timeout":
            return True
        http_status = getattr(error, "http_status", None)
        if not isinstance(http_status, int):
            http_status = getattr(self.transport, "last_http_status", None)
        if not isinstance(http_status, int):
            error_code = getattr(error, "error_code", None)
            status_match = re.fullmatch(
                r"E_MODEL_HTTP_([0-9]{3})", str(error_code or "")
            )
            if status_match:
                http_status = int(status_match.group(1))
        return (
            isinstance(http_status, int)
            and http_status in RETRYABLE_TRANSPORT_HTTP_STATUSES
        )

    @staticmethod
    def _record_transport_failure(
        attempt: dict[str, Any],
        error: Exception,
    ) -> None:
        http_status = getattr(error, "http_status", None)
        error_class = getattr(error, "error_class", None)
        if not isinstance(error_class, str):
            error_class = (
                "timeout"
                if isinstance(error, (TimeoutError, socket.timeout))
                else type(error).__name__.lower()
            )
        attempt["status"] = "failed"
        attempt["http_status"] = http_status if isinstance(http_status, int) else None
        attempt["error_class"] = error_class
        attempt["error_code"] = getattr(error, "error_code", None) or "E_MODEL_TRANSPORT"
        attempt["validation_status"] = "failed"
        attempt["timeout"] = error_class == "timeout"
        attempt["http_429"] = attempt["http_status"] == 429
        attempt["http_5xx"] = (
            isinstance(attempt["http_status"], int)
            and 500 <= attempt["http_status"] <= 599
        )

    def complete(self, prompt_payload: dict[str, Any]) -> str | dict[str, Any]:
        self.prompt_payloads.append(copy.deepcopy(prompt_payload))
        kind = _infer_prompt_kind(prompt_payload)
        chat_payload = build_chat_payload(
            prompt_payload,
            request_model=self.profile.request_model,
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
            disable_thinking=(
                self.disable_thinking
                if self.disable_thinking is not None
                else self.profile.disable_thinking
            ),
        )
        retry_of_attempt_index: int | None = None
        for retry_number in range(MAX_TRANSPORT_RETRIES + 1):
            attempt: dict[str, Any] = {
                "attempt_index": len(self.attempts),
                "pass_kind": kind,
                "prompt_sha256": canonical_hash(dict(prompt_payload)),
                "chat_payload_sha256": canonical_hash(chat_payload),
                "request_model": self.profile.request_model,
                "approved_response_models": list(
                    self.profile.approved_response_models
                ),
                "response_model": None,
                "http_status": None,
                "raw_response_sha256": None,
                "status": "started",
                "error_code": None,
                "error_class": None,
                "validation_status": "pending",
                "is_retry": retry_of_attempt_index is not None,
                "retry_of_attempt_index": retry_of_attempt_index,
            }
            self.attempts.append(attempt)
            try:
                raw = self.transport.complete(chat_payload)
                response_model = getattr(
                    self.transport, "last_response_model", None
                )
                http_status = getattr(self.transport, "last_http_status", None)
                attempt["response_model"] = response_model
                attempt["http_status"] = http_status
                attempt["raw_response_sha256"] = sha256_text(
                    raw if isinstance(raw, str) else canonical_json(raw)
                )
                approved = set(self.profile.approved_response_models)
                if not response_model:
                    raise ModelRuntimeError(
                        "E_MODEL_RESPONSE_MODEL_MISSING",
                        "response envelope did not identify a model",
                    )
                if approved and response_model not in approved:
                    raise ModelRuntimeError(
                        "E_MODEL_RESPONSE_MODEL_NOT_ALLOWED",
                        f"response model {response_model!r} is outside the profile "
                        "allowlist",
                    )
                attempt["status"] = "response_received"
                self.raw_outputs.append(copy.deepcopy(raw))
                return raw
            except ModelRuntimeError as exc:
                attempt["status"] = "failed"
                attempt["error_code"] = exc.code
                attempt["validation_status"] = "failed"
                raise
            except (ModelTransportError, TimeoutError, socket.timeout) as exc:
                self._record_transport_failure(attempt, exc)
                can_retry = (
                    retry_number < MAX_TRANSPORT_RETRIES
                    and self._retryable_transport_error(exc)
                )
                if can_retry:
                    delay = float(self.retry_backoff_seconds[retry_number])
                    attempt["retry_delay_ms"] = round(delay * 1000, 3)
                    self.retry_sleep(delay)
                    retry_of_attempt_index = int(attempt["attempt_index"])
                    continue
                raise ModelRuntimeError(
                    attempt["error_code"],
                    str(exc),
                    attempts=self.attempts,
                ) from None
            except Exception as exc:
                attempt["status"] = "failed"
                attempt["error_code"] = "E_MODEL_RUNTIME"
                attempt["error_class"] = type(exc).__name__.lower()
                attempt["validation_status"] = "failed"
                raise ModelRuntimeError(
                    "E_MODEL_RUNTIME", str(exc), attempts=self.attempts
                ) from None
        raise AssertionError("transport retry loop terminated unexpectedly")

    def fork(self) -> "DeepSeekCompatibleAdapter | None":
        """Create an isolated adapter for one concurrent observation sample."""

        if not isinstance(self.transport, HttpJsonTransport):
            return None
        return DeepSeekCompatibleAdapter(
            profile=self.profile,
            transport=HttpJsonTransport(
                endpoint=self.transport.endpoint,
                model=self.transport.model,
                api_key=self.transport.api_key,
                timeout_seconds=self.transport.timeout_seconds,
                ca_file=self.transport.ca_file,
            ),
            temperature=self.temperature,
            max_output_tokens=self.max_output_tokens,
            disable_thinking=self.disable_thinking,
            retry_backoff_seconds=self.retry_backoff_seconds,
            retry_sleep=self.retry_sleep,
        )

    def mark_last_attempt(self, *, status: str, errors: Sequence[str] = ()) -> None:
        if not self.attempts:
            return
        self.attempts[-1]["validation_status"] = status
        if errors:
            self.attempts[-1]["validation_errors"] = list(errors)


def create_deepseek_adapter(
    *,
    profile: str | None = None,
    profile_path: str | Path | None = None,
    env_path: str | Path | None = None,
    environ: Mapping[str, str] | None = None,
    max_output_tokens: int | None = None,
    load_default_env: bool = False,
) -> DeepSeekCompatibleAdapter:
    resolved, environment, _ = resolve_runtime_profile(
        profile,
        profile_path=profile_path,
        env_path=env_path,
        environ=environ,
        load_default_env=load_default_env,
    )
    api_key = environment.get("POL2_MODEL_API_KEY") or environment.get(resolved.api_key_env)
    if not api_key:
        raise ModelRuntimeError(
            "ENV_BLOCKED", f"missing API key: {resolved.api_key_env}"
        )
    if max_output_tokens is None:
        environment_value = environment.get("POL2_MODEL_MAX_OUTPUT_TOKENS")
        if environment_value is not None:
            try:
                max_output_tokens = int(environment_value)
            except ValueError:
                raise ModelRuntimeError(
                    "E_MODEL_CONFIG",
                    "POL2_MODEL_MAX_OUTPUT_TOKENS must be an integer",
                ) from None
    if max_output_tokens is None and resolved.provider == "deepseek":
        max_output_tokens = 6000
    if max_output_tokens is not None and max_output_tokens <= 0:
        raise ModelRuntimeError(
            "E_MODEL_CONFIG",
            "max_output_tokens must be positive",
        )
    transport = HttpJsonTransport(
        endpoint=resolved.endpoint,
        model=resolved.request_model,
        api_key=api_key,
        timeout_seconds=resolved.timeout_seconds,
        ca_file=resolved.ca_file or (certifi.where() if certifi is not None else None),
    )
    return DeepSeekCompatibleAdapter(
        profile=resolved,
        transport=transport,
        max_output_tokens=max_output_tokens,
        disable_thinking=resolved.disable_thinking,
    )


def complete_with_one_repair(
    adapter: V6ModelAdapter,
    prompt_payload: Mapping[str, Any],
    *,
    validator: Callable[[dict[str, Any]], Sequence[str]],
    max_repairs: int = 1,
) -> dict[str, Any]:
    current = copy.deepcopy(dict(prompt_payload))
    errors: list[str] = []
    previous_payload: dict[str, Any] | None = None
    for attempt in range(max_repairs + 1):
        if attempt > 0:
            current["repair_feedback"] = {
                "attempt": attempt,
                "errors": list(errors),
                "previous_response": previous_payload,
                "instruction": "Return a corrected JSON object only.",
            }
        try:
            raw = adapter.complete(copy.deepcopy(current))
            payload = _strict_json_object(raw)
            previous_payload = copy.deepcopy(payload)
            validation_errors = list(validator(payload))
            if validation_errors:
                errors = validation_errors
                if hasattr(adapter, "mark_last_attempt"):
                    adapter.mark_last_attempt(status="invalid", errors=errors)
                if any(
                    str(error).startswith("single_budget:")
                    for error in errors
                ):
                    raise ModelRuntimeError(
                        "E_MODEL_OUTPUT_BUDGET",
                        "; ".join(errors),
                        attempts=getattr(adapter, "attempts", ()),
                    )
                continue
            if hasattr(adapter, "mark_last_attempt"):
                adapter.mark_last_attempt(status="valid")
            return payload
        except ModelRuntimeError:
            raise
        except Exception as exc:
            errors = [f"strict_parse_or_validation:{exc}"]
            if hasattr(adapter, "mark_last_attempt"):
                adapter.mark_last_attempt(status="invalid", errors=errors)
    attempts = (
        getattr(adapter, "attempts", None)
        or getattr(adapter, "attempt_ledger", {}).get("attempts", [])
    )
    raise ModelRuntimeError(
        "E_MODEL_OUTPUT_INVALID",
        f"model output remained invalid after {max_repairs} repair attempt(s)",
        attempts=attempts,
    )


def strict_json_object(raw: str | Mapping[str, Any]) -> dict[str, Any]:
    return _strict_json_object(raw)
