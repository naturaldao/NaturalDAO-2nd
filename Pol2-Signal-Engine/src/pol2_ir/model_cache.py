"""Content-addressed cache for validated model extraction responses."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .io import canonical_json, sha256_file, sha256_text


CACHE_SCHEMA = "pol2-model-cache-v1"


class ModelCacheError(ValueError):
    pass


def build_cache_key(
    *,
    model_input_hash: str,
    prompt_sha256: str,
    extractor_version: str,
    model_input_contract: str,
    provider: str,
    endpoint: str,
    request_model: str,
    response_model: str,
    temperature: float,
    rules_sha256: str,
    policy_version: str,
) -> str:
    """Return the stable key used before accepting a cached model response."""

    payload = {
        "schema": CACHE_SCHEMA,
        "model_input_hash": model_input_hash,
        "prompt_sha256": prompt_sha256,
        "extractor_version": extractor_version,
        "model_input_contract": model_input_contract,
        "provider": provider,
        "endpoint": endpoint,
        "request_model": request_model,
        "response_model": response_model,
        "temperature": temperature,
        "rules_sha256": rules_sha256,
        "policy_version": policy_version,
    }
    return sha256_text(canonical_json(payload))


@dataclass(frozen=True)
class ModelCacheEntry:
    key: str
    response: str
    metadata: Mapping[str, Any]
    entry_sha256: str


class FileModelCache:
    """Small atomic file cache keyed by every extraction-affecting input."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        if not isinstance(key, str) or len(key) != 64 or any(
            char not in "0123456789abcdef" for char in key
        ):
            raise ModelCacheError("E_MODEL_CACHE_KEY: cache key must be a SHA-256 hex digest")
        return self.root / f"{key}.json"

    def get(self, key: str) -> ModelCacheEntry | None:
        path = self._path(key)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ModelCacheError(f"E_MODEL_CACHE_CORRUPT: {path}: {exc}") from None
        if not isinstance(payload, dict):
            raise ModelCacheError(f"E_MODEL_CACHE_CORRUPT: {path}: root is not an object")
        if payload.get("schema") != CACHE_SCHEMA or payload.get("key") != key:
            raise ModelCacheError(f"E_MODEL_CACHE_CORRUPT: {path}: identity mismatch")
        response = payload.get("response")
        metadata = payload.get("metadata")
        if not isinstance(response, str) or not response or not isinstance(metadata, dict):
            raise ModelCacheError(f"E_MODEL_CACHE_CORRUPT: {path}: response or metadata missing")
        core = {
            "schema": CACHE_SCHEMA,
            "key": key,
            "response": response,
            "metadata": metadata,
        }
        expected = sha256_text(canonical_json(core))
        if payload.get("entry_sha256") != expected:
            raise ModelCacheError(f"E_MODEL_CACHE_CORRUPT: {path}: entry hash mismatch")
        return ModelCacheEntry(
            key=key,
            response=response,
            metadata=metadata,
            entry_sha256=expected,
        )

    def put(
        self,
        key: str,
        response: str,
        metadata: Mapping[str, Any],
    ) -> ModelCacheEntry:
        if not isinstance(response, str) or not response:
            raise ModelCacheError("E_MODEL_CACHE_WRITE: response must be non-empty")
        core = {
            "schema": CACHE_SCHEMA,
            "key": key,
            "response": response,
            "metadata": dict(metadata),
        }
        entry = ModelCacheEntry(
            key=key,
            response=response,
            metadata=dict(metadata),
            entry_sha256=sha256_text(canonical_json(core)),
        )
        payload = {**core, "entry_sha256": entry.entry_sha256}
        path = self._path(key)
        descriptor, temporary_name = tempfile.mkstemp(
            prefix=f".{path.name}.",
            suffix=".tmp",
            dir=path.parent,
        )
        temporary = Path(temporary_name)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(canonical_json(payload) + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        return entry

    def file_sha256(self, key: str) -> str:
        path = self._path(key)
        if not path.is_file():
            raise ModelCacheError(f"E_MODEL_CACHE_MISSING: {path}")
        return sha256_file(path)
