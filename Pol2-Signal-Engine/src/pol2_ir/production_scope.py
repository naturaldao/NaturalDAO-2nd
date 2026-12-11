from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

import yaml

from .io import sha256_file
from .runtime_assets import default_runtime_root


DEFAULT_SCOPE_PATH = Path("config/production_scope.json")
DEFAULT_RULE_REGISTRY = Path("rules/v0_7/rule_registry.yaml")


class ProductionScopeError(ValueError):
    pass


@dataclass(frozen=True)
class ProductionScope:
    scope_id: str
    status: str
    deployment_ready_scope: bool
    production_release_approved: bool
    rule_registry_path: str
    rule_registry_sha256: str
    fixture_path: str
    fixture_sha256: str
    frozen_rule_ids: tuple[str, ...]
    frozen_feature_ids: tuple[str, ...]
    excluded_runtime_rule_ids: tuple[str, ...]
    excluded_runtime_feature_ids: tuple[str, ...]
    hard_boundary_pack_path: str
    hard_boundary_pack_sha256: str
    included_source_count: int
    excluded_gap_count: int


def _required_string(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ProductionScopeError(f"scope.{key} must be a non-empty string")
    return value.strip()


def _required_bool(payload: Mapping[str, Any], key: str) -> bool:
    value = payload.get(key)
    if not isinstance(value, bool):
        raise ProductionScopeError(f"scope.{key} must be boolean")
    return value


def _string_tuple(payload: Mapping[str, Any], key: str) -> tuple[str, ...]:
    value = payload.get(key)
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(item, str) or not item.strip() for item in value)
    ):
        raise ProductionScopeError(f"scope.{key} must be a non-empty string array")
    return tuple(sorted(dict.fromkeys(item.strip() for item in value)))


def _registry_rule_ids(path: Path) -> tuple[str, ...]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("rules"), list):
        raise ProductionScopeError("rule registry must contain a rules list")
    rule_ids = tuple(
        sorted(
            {
                str(item["rule_id"]).strip()
                for item in document["rules"]
                if isinstance(item, dict) and item.get("rule_id")
            }
        )
    )
    if not rule_ids:
        raise ProductionScopeError("rule registry has no rule IDs")
    return rule_ids


def _registry_feature_ids(path: Path) -> tuple[str, ...]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("rules"), list):
        raise ProductionScopeError("rule registry must contain a rules list")
    return tuple(
        sorted(
            {
                str(feature_id).strip()
                for item in document["rules"]
                if isinstance(item, dict)
                for feature_id in item.get("feature_ids", [])
                if isinstance(feature_id, str) and feature_id.strip()
            }
        )
    )


def load_production_scope(
    path: str | Path | None = None,
    *,
    root: str | Path | None = None,
) -> ProductionScope:
    root_path = Path(root).resolve() if root is not None else default_runtime_root()
    scope_path = Path(path) if path is not None else root_path / DEFAULT_SCOPE_PATH
    if not scope_path.is_absolute():
        scope_path = (
            Path.cwd() / scope_path
            if path is not None and root is None
            else root_path / scope_path
        )
    try:
        payload = json.loads(scope_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ProductionScopeError(f"cannot load production scope: {scope_path}: {exc}") from exc
    if not isinstance(payload, dict):
        raise ProductionScopeError("production scope root must be an object")
    if payload.get("schema_version") != "pol2-production-scope-v2":
        raise ProductionScopeError("unsupported production scope schema")
    status = _required_string(payload, "status")
    if status not in {"deployment_candidate", "production_approved"}:
        raise ProductionScopeError(f"unsupported production scope status: {status}")
    deployment_ready = _required_bool(payload, "deployment_ready_scope")
    production_approved = _required_bool(payload, "production_release_approved")
    if production_approved and not deployment_ready:
        raise ProductionScopeError("production approval requires deployment scope readiness")

    registry_relative = _required_string(payload, "rule_registry_path")
    registry_path = root_path / registry_relative
    if not registry_path.is_file():
        raise ProductionScopeError(f"missing scoped rule registry: {registry_relative}")
    registry_sha = sha256_file(registry_path)
    if registry_sha != _required_string(payload, "rule_registry_sha256"):
        raise ProductionScopeError("rule registry hash does not match production scope")
    fixture_relative = _required_string(payload, "fixture_path")
    fixture_path = root_path / fixture_relative
    if not fixture_path.is_file():
        raise ProductionScopeError(f"missing scoped fixture bundle: {fixture_relative}")
    if sha256_file(fixture_path) != _required_string(payload, "fixture_sha256"):
        raise ProductionScopeError("fixture bundle hash does not match production scope")
    hard_boundary_relative = _required_string(payload, "hard_boundary_pack_path")
    hard_boundary_path = root_path / hard_boundary_relative
    if not hard_boundary_path.is_file():
        raise ProductionScopeError(f"missing hard-boundary pack: {hard_boundary_relative}")
    hard_boundary_sha = sha256_file(hard_boundary_path)
    if hard_boundary_sha != _required_string(payload, "hard_boundary_pack_sha256"):
        raise ProductionScopeError("hard-boundary pack hash does not match production scope")

    frozen_rules = _string_tuple(payload, "frozen_rule_ids")
    registry_rules = _registry_rule_ids(registry_path)
    if frozen_rules != registry_rules:
        raise ProductionScopeError("frozen rule IDs differ from the active registry")
    frozen_features = _string_tuple(payload, "frozen_feature_ids")
    registry_features = _registry_feature_ids(registry_path)
    if set(frozen_features) != set(registry_features):
        raise ProductionScopeError(
            "production scope features must exactly match the scoped runtime registry"
        )
    excluded_rules = _string_tuple(payload, "excluded_runtime_rule_ids")
    excluded_features = _string_tuple(payload, "excluded_runtime_feature_ids")
    if set(excluded_rules) & set(frozen_rules):
        raise ProductionScopeError("excluded runtime rules remain active")
    if set(excluded_features) & set(frozen_features):
        raise ProductionScopeError("excluded runtime features remain active")

    included = payload.get("included_source_count")
    excluded = payload.get("excluded_coverage_gap_count")
    if not isinstance(included, int) or included <= 0:
        raise ProductionScopeError("included_source_count must be positive")
    if not isinstance(excluded, int) or excluded < 0:
        raise ProductionScopeError("excluded_coverage_gap_count must be non-negative")
    if included + excluded != 428:
        raise ProductionScopeError("production scope must partition all 428 source units")
    runtime_policy = payload.get("runtime_policy")
    if not isinstance(runtime_policy, dict):
        raise ProductionScopeError("runtime_policy must be an object")
    if runtime_policy.get("excluded_units_may_supply_positive_feature_evidence") is not False:
        raise ProductionScopeError("excluded units may not supply positive feature evidence")
    if runtime_policy.get("runtime_unknown_coverage_bucket") != "not_covered":
        raise ProductionScopeError("runtime unknown coverage must fail to not_covered")

    return ProductionScope(
        scope_id=_required_string(payload, "scope_id"),
        status=status,
        deployment_ready_scope=deployment_ready,
        production_release_approved=production_approved,
        rule_registry_path=registry_relative,
        rule_registry_sha256=registry_sha,
        fixture_path=fixture_relative,
        fixture_sha256=sha256_file(fixture_path),
        frozen_rule_ids=frozen_rules,
        frozen_feature_ids=frozen_features,
        excluded_runtime_rule_ids=excluded_rules,
        excluded_runtime_feature_ids=excluded_features,
        hard_boundary_pack_path=hard_boundary_relative,
        hard_boundary_pack_sha256=hard_boundary_sha,
        included_source_count=included,
        excluded_gap_count=excluded,
    )
