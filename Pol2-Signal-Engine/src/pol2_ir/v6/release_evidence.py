from __future__ import annotations

import json
import platform
import re
import subprocess
import tomllib
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import yaml

from ..io import canonical_json, sha256_file, sha256_text
from ..model_profile import load_model_profiles
from .atom_specs import load_atom_specs
from .policy_adapter import (
    POLICY_ADAPTER_CONTRACT_VERSION,
    adapter_contract_payload,
)


CANDIDATE_MANIFEST_SCHEMA = "pol2-v6-candidate-manifest-v1"
CANDIDATE_VERIFICATION_SCHEMA = "pol2-v6-candidate-verification-v1"
HOLD_RELEASE_MANIFEST_SCHEMA = "pol2-v6-hold-release-manifest-v1"

EXPECTED_TOTAL_ATOM_COUNT = 37
EXPECTED_ACTIVE_ATOM_COUNT = 35
EXPECTED_HOLD_FEATURE_IDS = frozenset(
    {
        "ATOM-STRUCTURAL-OPPRESSION",
        "ATOM-AI-DEPENDENCY-EXPLOITATION",
    }
)
TARGET_DEPLOYMENT_STATUSES = frozenset(
    {
        "DEFERRED_TARGET_ENV",
        "TARGET_FINGERPRINT_BOUND",
        "SMOKE_TESTED",
    }
)

COLLECTION_ROOTS = {
    "prompt": "rules/v6/prompts",
    "schema": "rules/schemas/v6",
    "registry": "rules/v6/registry",
    "dictionary": "rules/v6/registry/fact_dictionary.yaml",
    "table": "rules/v6/tables",
    "rule_groups": "rules/v6/rule_groups",
    "principles": "rules/v6/registry/principle_ledger.yaml",
    "source": "src/pol2_ir/v6",
    "policy_adapter": "src/pol2_ir/v6/policy_adapter.py",
}

# The fresh batch runtime contract binds the seven tree roots below.  The
# principle ledger lives inside the registry directory digest and the policy
# adapter is a module contract bound separately, so neither is a standalone
# runtime tree key.  Deriving the key set from COLLECTION_ROOTS keeps this
# guard honest if the collection map changes.
RUNTIME_CONTRACT_EXCLUDED_KEYS = frozenset({"principles", "policy_adapter"})
RUNTIME_CONTRACT_KEYS = tuple(
    key for key in COLLECTION_ROOTS if key not in RUNTIME_CONTRACT_EXCLUDED_KEYS
)

SCORER_CONTRACT_SCHEMA = "pol2-v6-complete-scorer-stack-v1"
SCORER_STACK_PATHS = {
    "prompts": "rules/v6/prompts",
    "schemas": "rules/schemas/v6",
    "registry": "rules/v6/registry",
    "fact_dictionary": "rules/v6/registry/fact_dictionary.yaml",
    "signal_routing": "rules/v6/registry/signal_routing.yaml",
    "status_mapping": "rules/v6/registry/status_mapping.yaml",
    "tables": "rules/v6/tables",
    "rule_groups": "rules/v6/rule_groups",
    "source": "src/pol2_ir/v6",
    "model_profiles": "config/model_profiles.yaml",
    "run_v6_real_batch": "scripts/run_v6_real_batch.py",
    "run_v6_holdout_gate": "scripts/run_v6_holdout_gate.py",
    "run_v6_e2e": "scripts/run_v6_e2e.py",
}
SCORER_STACK_OPTIONAL_PATHS = {
    "lock_config": "uv.lock",
}
RUNTIME_SCORER_COMPONENT_KEYS = {
    "prompt": "prompts",
    "schema": "schemas",
    "registry": "registry",
    "dictionary": "fact_dictionary",
    "table": "tables",
    "rule_groups": "rule_groups",
    "source": "source",
}

HOLDOUT_PASS_NAMES = ("pass0", "pass1", "pass2")
HOLDOUT_FRESHNESS_TRUE_FIELDS = (
    "require_fresh",
    "live_call_mode",
    "case_local_adapter_instances",
    "case_call_ids_unique",
    "all_calls_model_verified",
    "runtime_contract_stable",
)

RUNTIME_ASSET_WHEEL_PREFIX = "pol2_ir/runtime_assets"
RUNTIME_ASSET_DIRECTORIES = (
    "config",
    "rules",
    "fixtures/theory",
    "fixtures/v6/feature_fixtures",
    "fixtures/v6/unauthorized-access",
    "reports/v6/G2A_04R_PROJECTION_RUNTIME_REPORT.md",
    "reports/v6/G3B_THREE_SLICE_CLOSURE_REPORT.md",
    "reports/v6/G6_END_TO_END_REPORT.md",
)
FORBIDDEN_WHEEL_DIRECTORY_NAMES = frozenset(
    {
        "release_cases",
        "release_dataset_v1",
        "release_dataset_v2",
        "real_batch",
        "wp9_release_dataset",
    }
)
FORBIDDEN_WHEEL_FILE_NAMES = frozenset(
    {
        "holdout.jsonl",
        "holdout_consumption.json",
        "pre_registration.json",
    }
)

IGNORED_FILE_NAMES = frozenset({".DS_Store"})
IGNORED_DIRECTORY_NAMES = frozenset({"__pycache__", ".pytest_cache"})
IGNORED_SUFFIXES = frozenset({".pyc", ".pyo"})
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ReleaseEvidenceError(ValueError):
    def __init__(
        self,
        message: str,
        *,
        errors: Iterable[str] = (),
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.errors = tuple(errors)
        self.details = dict(details or {})


class CandidateBuildError(ReleaseEvidenceError):
    pass


class CandidateValidationError(ReleaseEvidenceError):
    pass


class HoldReleaseManifestError(ReleaseEvidenceError):
    pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ReleaseEvidenceError(f"cannot read {label}: {path}: {exc}") from None
    except json.JSONDecodeError as exc:
        raise ReleaseEvidenceError(f"invalid {label} JSON: {path}: {exc}") from None
    if not isinstance(payload, dict):
        raise ReleaseEvidenceError(f"{label} must be a JSON object: {path}")
    return payload


def _relative(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.resolve().as_posix()


def _safe_relative_path(root: Path, relative: str) -> Path:
    candidate = (root / relative).resolve()
    try:
        candidate.relative_to(root.resolve())
    except ValueError:
        raise ReleaseEvidenceError(f"path escapes repository root: {relative}") from None
    return candidate


def _artifact_path(root: Path, value: str) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path.resolve()
    return _safe_relative_path(root, value)


def _artifact_ref(root: Path, path: Path) -> dict[str, Any]:
    resolved = path.resolve()
    if not resolved.is_file():
        raise ReleaseEvidenceError(f"required artifact is missing: {path}")
    return {
        "path": _relative(root, resolved),
        "sha256": sha256_file(resolved),
        "bytes": resolved.stat().st_size,
    }


def _should_skip(path: Path) -> bool:
    if path.name in IGNORED_FILE_NAMES:
        return True
    if any(part in IGNORED_DIRECTORY_NAMES for part in path.parts):
        return True
    return path.suffix in IGNORED_SUFFIXES


def collect_tree_binding(root: Path, relative: str) -> dict[str, Any]:
    """Bind a file or directory by per-file hashes and one aggregate digest."""

    resolved = _safe_relative_path(root, relative)
    if resolved.is_symlink():
        raise ReleaseEvidenceError(f"artifact collections cannot use symlinks: {relative}")
    if resolved.is_file():
        files = {resolved.name: sha256_file(resolved)}
        total_bytes = resolved.stat().st_size
        kind = "file"
    elif resolved.is_dir():
        files = {}
        total_bytes = 0
        for path in sorted(resolved.rglob("*")):
            if not path.is_file() or _should_skip(path):
                continue
            if path.is_symlink():
                raise ReleaseEvidenceError(
                    f"artifact collections cannot contain symlinks: {_relative(root, path)}"
                )
            files[path.relative_to(resolved).as_posix()] = sha256_file(path)
            total_bytes += path.stat().st_size
        kind = "directory"
    else:
        raise ReleaseEvidenceError(f"bound artifact is missing: {relative}")
    if not files:
        raise ReleaseEvidenceError(f"bound artifact collection is empty: {relative}")
    digest_payload = {"root": relative, "files": files}
    return {
        "root": relative,
        "kind": kind,
        "digest": sha256_text(canonical_json(digest_payload)),
        "file_count": len(files),
        "total_bytes": total_bytes,
        "files": files,
    }


def validate_tree_binding(root: Path, binding: Mapping[str, Any], label: str) -> list[str]:
    errors: list[str] = []
    relative = binding.get("root")
    if not isinstance(relative, str) or not relative:
        return [f"{label}: missing collection root"]
    try:
        actual = collect_tree_binding(root, relative)
    except ReleaseEvidenceError as exc:
        return [f"{label}: {exc}"]
    for field in ("kind", "digest", "file_count", "total_bytes", "files"):
        if binding.get(field) != actual.get(field):
            errors.append(f"{label}: {field} mismatch")
    return errors


def collect_scorer_contract(root: Path) -> dict[str, Any]:
    """Freeze every input and executable that can change v6 scorer output."""

    components = {
        key: collect_tree_binding(root, relative)
        for key, relative in SCORER_STACK_PATHS.items()
    }
    for key, relative in SCORER_STACK_OPTIONAL_PATHS.items():
        resolved = _safe_relative_path(root, relative)
        if resolved.exists() or resolved.is_symlink():
            components[key] = collect_tree_binding(root, relative)
    contract = {
        "schema_version": SCORER_CONTRACT_SCHEMA,
        "components": components,
    }
    contract["digest"] = sha256_text(canonical_json(contract))
    return contract


def validate_scorer_contract(
    root: Path,
    registered: Mapping[str, Any] | None,
    *,
    label: str = "scorer_contract",
) -> dict[str, Any]:
    """Recompute the complete scorer stack and reject every registered drift."""

    if not isinstance(registered, Mapping):
        raise ReleaseEvidenceError(f"{label} is missing")
    current = collect_scorer_contract(root)
    if dict(registered) == current:
        return current

    mismatches: list[str] = []
    if registered.get("schema_version") != current.get("schema_version"):
        mismatches.append("schema_version")
    registered_components = registered.get("components")
    if not isinstance(registered_components, Mapping):
        mismatches.append("components")
    else:
        expected_names = set(current["components"])
        registered_names = set(registered_components)
        mismatches.extend(
            f"missing_component:{name}"
            for name in sorted(expected_names - registered_names)
        )
        mismatches.extend(
            f"unexpected_component:{name}"
            for name in sorted(registered_names - expected_names)
        )
        mismatches.extend(
            f"component:{name}"
            for name in sorted(expected_names & registered_names)
            if registered_components.get(name) != current["components"][name]
        )
    if registered.get("digest") != current.get("digest"):
        mismatches.append("digest")
    if not mismatches:
        mismatches.append("contract")
    raise ReleaseEvidenceError(
        f"{label} does not match the current complete scorer stack: "
        + ", ".join(mismatches),
        errors=mismatches,
    )


def _git_run(root: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *arguments],
        check=False,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise CandidateBuildError(
            f"git command failed: git {' '.join(arguments)}: {detail}"
        )
    return result.stdout


def read_git_state(root: Path, *, status_preview_limit: int = 40) -> dict[str, Any]:
    """Read a strict git state for a repository top-level root."""

    resolved = root.resolve()
    top_level = Path(_git_run(resolved, "rev-parse", "--show-toplevel").strip()).resolve()
    if top_level != resolved:
        raise CandidateBuildError(
            f"candidate root must be the git top-level: root={resolved}, top-level={top_level}"
        )
    commit = _git_run(resolved, "rev-parse", "HEAD").strip()
    tree = _git_run(resolved, "rev-parse", "HEAD^{tree}").strip()
    branch = _git_run(resolved, "rev-parse", "--abbrev-ref", "HEAD").strip()
    status = _git_run(resolved, "status", "--porcelain=v1", "--untracked-files=all")
    status_lines = [line for line in status.splitlines() if line.strip()]
    return {
        "commit": commit or None,
        "tree": tree or None,
        "branch": branch or None,
        "dirty": bool(status_lines),
        "status_entry_count": len(status_lines),
        "status_sha256": sha256_text(status),
        "status_preview": status_lines[:status_preview_limit],
    }


def require_clean_worktree(root: Path) -> dict[str, Any]:
    state = read_git_state(root)
    if state["dirty"] is not False:
        raise CandidateBuildError(
            "candidate generation rejected: git worktree is dirty",
            errors=[f"git.dirty:{item}" for item in state["status_preview"]],
            details=state,
        )
    if not state.get("commit") or not state.get("tree"):
        raise CandidateBuildError(
            "candidate generation rejected: git commit/tree is unavailable",
            details=state,
        )
    return state


def _expand_files(root: Path, paths: Sequence[str | Path], label: str) -> list[Path]:
    resolved: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if not path.is_absolute():
            path = root / path
        path = path.resolve()
        if path.is_dir():
            resolved.extend(
                item
                for item in sorted(path.rglob("*"))
                if item.is_file() and not _should_skip(item)
            )
        elif path.is_file():
            resolved.append(path)
        else:
            raise ReleaseEvidenceError(f"{label} file is missing: {path}")
    unique = sorted(dict.fromkeys(resolved))
    if not unique:
        raise ReleaseEvidenceError(f"{label} requires at least one file")
    return unique


def _model_metadata_from_trace(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ReleaseEvidenceError(f"cannot read runtime trace: {path}: {exc}") from None

    candidates: list[Any] = []
    stripped = text.strip()
    if not stripped:
        raise ReleaseEvidenceError(f"runtime trace is empty: {path}")
    if stripped.startswith("{"):
        try:
            candidates.append(json.loads(stripped))
        except json.JSONDecodeError:
            pass
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            candidates.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    if not candidates:
        raise ReleaseEvidenceError(f"runtime trace has no JSON records: {path}")

    metadata_items: list[dict[str, Any]] = []
    for payload in candidates:
        if not isinstance(payload, dict):
            continue
        metadata = payload.get("model_metadata")
        if isinstance(metadata, dict):
            metadata_items.append(metadata)
        models = payload.get("models")
        trace = payload.get("trace")
        if isinstance(trace, dict):
            models = trace.get("models", models)
        if isinstance(models, dict):
            for model in models.values():
                if not isinstance(model, dict):
                    continue
                candidate = model.get("metadata")
                if isinstance(candidate, dict):
                    metadata_items.append(candidate)

    normalized: list[dict[str, Any]] = []
    for metadata in metadata_items:
        item = {
            "profile": metadata.get("profile"),
            "provider": metadata.get("provider"),
            "endpoint": metadata.get("endpoint"),
            "request_model": metadata.get("request_model") or metadata.get("requested_model"),
            "response_model": metadata.get("response_model"),
            "model_id": metadata.get("model_id") or metadata.get("configured_model_id"),
            "api_key_env": metadata.get("api_key_env"),
            "timeout_seconds": metadata.get("timeout_seconds"),
            "approved_response_models": metadata.get("approved_response_models"),
        }
        if item not in normalized:
            normalized.append(item)
    if not normalized:
        raise ReleaseEvidenceError(f"runtime trace lacks model metadata: {path}")
    if len(normalized) != 1:
        raise ReleaseEvidenceError(
            f"runtime trace contains disagreeing model channels: {path}",
            errors=[canonical_json(item) for item in normalized],
        )
    channel = normalized[0]
    missing = [
        field
        for field in (
            "profile",
            "provider",
            "endpoint",
            "request_model",
            "response_model",
            "model_id",
        )
        if not channel.get(field)
    ]
    if missing:
        raise ReleaseEvidenceError(
            f"runtime trace model metadata is missing {missing}: {path}"
        )
    return channel


def _model_binding(
    root: Path,
    *,
    model_profile: str,
    runtime_traces: Sequence[str | Path] = (),
) -> dict[str, Any]:
    repository_profiles = root / "config" / "model_profiles.yaml"
    packaged_profiles = root / "src" / "pol2_ir" / "model_profiles.yaml"
    if not repository_profiles.is_file() or not packaged_profiles.is_file():
        raise CandidateBuildError(
            "candidate requires both repository and packaged model profile files"
        )
    if sha256_file(repository_profiles) != sha256_file(packaged_profiles):
        raise CandidateBuildError(
            "repository and packaged model profile files must be byte-identical"
        )
    _, profiles = load_model_profiles(repository_profiles)
    selected = profiles.get(model_profile)
    if selected is None:
        raise CandidateBuildError(f"unknown model profile: {model_profile}")

    trace_paths = _expand_files(root, runtime_traces, "runtime trace") if runtime_traces else []
    traces: list[dict[str, Any]] = []
    channels: list[dict[str, Any]] = []
    for path in trace_paths:
        channel = _model_metadata_from_trace(path)
        expected = {
            "profile": selected.name,
            "provider": selected.provider,
            "endpoint": selected.endpoint,
            "request_model": selected.request_model,
            "response_model": selected.response_model,
            "model_id": selected.model_id,
        }
        mismatched = [
            field
            for field, value in expected.items()
            if value is not None and channel.get(field) != value
        ]
        if mismatched:
            raise CandidateBuildError(
                f"runtime trace disagrees with model profile {model_profile!r}: {path}",
                errors=[f"model.{field}" for field in mismatched],
                details={"trace": _relative(root, path), "actual": channel, "expected": expected},
            )
        traces.append({**_artifact_ref(root, path), "channel": channel})
        channels.append(channel)

    unique_channels = {canonical_json(item): item for item in channels}
    if len(unique_channels) > 1:
        raise CandidateBuildError("runtime traces disagree on the model channel")
    return {
        "profiles": {
            "repository": _artifact_ref(root, repository_profiles),
            "packaged": _artifact_ref(root, packaged_profiles),
        },
        "selected_profile": selected.as_dict(),
        "runtime": {
            "status": "bound" if traces else "missing",
            "channel": next(iter(unique_channels.values())) if unique_channels else None,
            "traces": traces,
        },
    }


def _target_binding(
    *,
    target_fingerprint: str | None,
    deployment_status: str,
) -> dict[str, Any]:
    if deployment_status not in TARGET_DEPLOYMENT_STATUSES:
        raise ReleaseEvidenceError(
            f"unsupported target deployment status: {deployment_status}"
        )
    host = {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "processor": platform.processor(),
        "python_implementation": platform.python_implementation(),
        "python_version": platform.python_version(),
    }
    explicit = bool(target_fingerprint and target_fingerprint.strip())
    identity = (
        {"source": "explicit", "target_fingerprint": target_fingerprint.strip()}
        if explicit
        else {"source": "local_build_environment", "build_host": host}
    )
    return {
        "fingerprint_source": identity["source"],
        "fingerprint_input": identity,
        "fingerprint_sha256": sha256_text(canonical_json(identity)),
        "build_host": host,
        "deployment_status": deployment_status,
    }


def _is_forbidden_wheel_member(name: str) -> bool:
    parts = Path(name).parts
    return any(part in FORBIDDEN_WHEEL_DIRECTORY_NAMES for part in parts) or (
        bool(parts) and parts[-1] in FORBIDDEN_WHEEL_FILE_NAMES
    )


def _expected_runtime_assets(root: Path) -> tuple[dict[str, Path], list[str]]:
    """Return the exact wheel runtime assets allowed by the package whitelist."""

    assets: dict[str, Path] = {}
    errors: list[str] = []
    for relative in RUNTIME_ASSET_DIRECTORIES:
        source_root = root / relative
        if source_root.is_file():
            assets[source_root.relative_to(root).as_posix()] = source_root
            continue
        if not source_root.is_dir():
            errors.append(f"wheel.runtime_source_missing:{relative}")
            continue
        for path in sorted(source_root.rglob("*")):
            if path.is_file() and not _should_skip(path):
                assets[path.relative_to(root).as_posix()] = path
    return assets, errors


def _validate_wheel(
    root: Path,
    wheel_path: Path,
    *,
    require_current_source_parity: bool = True,
    require_runtime_assets: bool = True,
) -> dict[str, Any]:
    if wheel_path.suffix != ".whl":
        raise CandidateBuildError(f"wheel path must end in .whl: {wheel_path}")
    try:
        with zipfile.ZipFile(wheel_path) as archive:
            bad_member = archive.testzip()
            if bad_member is not None:
                raise CandidateBuildError(
                    f"wheel ZIP integrity failed at member: {bad_member}"
                )
            names = set(archive.namelist())
            forbidden_members = sorted(
                name for name in names if _is_forbidden_wheel_member(name)
            )
            if forbidden_members:
                raise CandidateBuildError(
                    "wheel contains forbidden holdout or release-dataset assets",
                    errors=[
                        f"wheel.forbidden_member:{name}" for name in forbidden_members
                    ],
                )
            metadata_names = sorted(
                name for name in names if name.endswith(".dist-info/METADATA")
            )
            if not metadata_names:
                raise CandidateBuildError("wheel has no .dist-info/METADATA")
            metadata_text = archive.read(metadata_names[0]).decode("utf-8", errors="replace")
            project_name = ""
            project_version = ""
            for line in metadata_text.splitlines():
                if line.startswith("Name:"):
                    project_name = line.split(":", 1)[1].strip()
                elif line.startswith("Version:"):
                    project_version = line.split(":", 1)[1].strip()
            parity_errors: list[str] = []
            if require_current_source_parity:
                for source_rel in (
                    "src/pol2_ir/v6/policy_adapter.py",
                    "src/pol2_ir/v6/release_evidence.py",
                ):
                    member = source_rel.removeprefix("src/").removesuffix(".py") + ".py"
                    source = root / source_rel
                    if member not in names:
                        parity_errors.append(f"wheel.member_missing:{member}")
                    elif source.is_file() and archive.read(member) != source.read_bytes():
                        parity_errors.append(f"wheel.source_mismatch:{member}")
            runtime_asset_count = 0
            if require_runtime_assets:
                expected_assets, source_errors = _expected_runtime_assets(root)
                parity_errors.extend(source_errors)
                runtime_asset_count = len(expected_assets)
                for relative, source in expected_assets.items():
                    member = f"{RUNTIME_ASSET_WHEEL_PREFIX}/{relative}"
                    if member not in names:
                        parity_errors.append(f"wheel.runtime_asset_missing:{member}")
                    elif archive.read(member) != source.read_bytes():
                        parity_errors.append(f"wheel.runtime_asset_mismatch:{member}")
                expected_members = {
                    f"{RUNTIME_ASSET_WHEEL_PREFIX}/{relative}"
                    for relative in expected_assets
                }
                unexpected_members = sorted(
                    name
                    for name in names
                    if name.startswith(f"{RUNTIME_ASSET_WHEEL_PREFIX}/")
                    and not name.endswith("/")
                    and name not in expected_members
                )
                parity_errors.extend(
                    f"wheel.runtime_asset_unexpected:{name}"
                    for name in unexpected_members
                )
            if parity_errors:
                raise CandidateBuildError(
                    "wheel does not match the current release adapter/source",
                    errors=parity_errors,
                )
    except zipfile.BadZipFile as exc:
        raise CandidateBuildError(f"invalid wheel ZIP: {wheel_path}: {exc}") from None
    return {
        "project_name": project_name or None,
        "project_version": project_version or None,
        "member_count": len(names),
        "runtime_asset_count": runtime_asset_count,
    }


def _validate_lockfile(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as handle:
            lock = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise CandidateBuildError(f"invalid uv.lock: {path}: {exc}") from None
    packages = lock.get("package")
    if not isinstance(packages, list) or not packages:
        raise CandidateBuildError("uv.lock has no package array")
    return {"package_count": len(packages)}


def _validate_sbom(path: Path, lockfile_sha256: str) -> dict[str, Any]:
    payload = _read_json(path, "SBOM")
    if payload.get("bomFormat") != "CycloneDX":
        raise CandidateBuildError("SBOM bomFormat must be CycloneDX")
    if payload.get("specVersion") != "1.5":
        raise CandidateBuildError("SBOM specVersion must be 1.5")
    components = payload.get("components")
    if not isinstance(components, list) or not components:
        raise CandidateBuildError("SBOM components must be a non-empty array")
    properties = (payload.get("metadata") or {}).get("properties")
    lock_hashes = [
        item.get("value")
        for item in properties or []
        if isinstance(item, dict) and item.get("name") == "uv-lock:sha256"
    ]
    if lock_hashes != [lockfile_sha256]:
        raise CandidateBuildError("SBOM uv-lock:sha256 does not match the bound uv.lock")
    return {"component_count": len(components)}


def _gold_binding(
    root: Path,
    gold_paths: Sequence[str | Path],
) -> dict[str, Any] | None:
    if not gold_paths:
        return None
    files = _expand_files(root, gold_paths, "gold")
    components = {
        _relative(root, path): {
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
        }
        for path in files
    }
    digest = sha256_text(canonical_json(components))
    return {
        "digest": digest,
        "file_count": len(components),
        "components": components,
    }


def _verify_dataset_file_map(data_dir: Path, split_manifest: Mapping[str, Any]) -> str:
    files = split_manifest.get("files")
    if not isinstance(files, Mapping) or not files:
        raise ReleaseEvidenceError("holdout split manifest has no files map")
    for relative, metadata in files.items():
        if not isinstance(relative, str) or not isinstance(metadata, Mapping):
            raise ReleaseEvidenceError("holdout split manifest files map is invalid")
        relative_path = Path(relative)
        if relative_path.is_absolute() or ".." in relative_path.parts:
            raise ReleaseEvidenceError(f"holdout split manifest path escapes dataset: {relative}")
        path = data_dir / relative_path
        if not path.is_file():
            raise ReleaseEvidenceError(f"holdout dataset file is missing: {relative}")
        if sha256_file(path) != metadata.get("sha256"):
            raise ReleaseEvidenceError(f"holdout dataset file hash mismatch: {relative}")
        if metadata.get("bytes") is not None and path.stat().st_size != metadata.get("bytes"):
            raise ReleaseEvidenceError(f"holdout dataset file size mismatch: {relative}")
    return sha256_text(canonical_json(files))


def _read_jsonl_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ReleaseEvidenceError(f"cannot read holdout JSONL: {path}: {exc}") from None
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReleaseEvidenceError(
                f"invalid holdout JSONL at {path}:{line_number}: {exc}"
            ) from None
        if not isinstance(row, dict):
            raise ReleaseEvidenceError(
                f"holdout JSONL row must be an object at {path}:{line_number}"
            )
        rows.append(row)
    return rows


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def read_holdout_case_ids(path: Path) -> list[str]:
    """Read the authoritative case IDs from a sealed holdout JSONL file."""

    rows = _read_jsonl_rows(path)
    if not rows:
        raise ReleaseEvidenceError(f"holdout case file has no cases: {path}")
    case_ids = [str(row.get("case_id") or "") for row in rows]
    if any(not case_id for case_id in case_ids):
        raise ReleaseEvidenceError(f"holdout case IDs must be non-empty: {path}")
    if len(case_ids) != len(set(case_ids)):
        raise ReleaseEvidenceError(f"holdout case IDs must be unique: {path}")
    return case_ids


def holdout_freshness_errors(freshness: Any) -> list[str]:
    """Return every freshness flag that cannot prove a live holdout run."""

    if not isinstance(freshness, Mapping):
        return ["freshness is missing"]
    errors = [
        f"freshness.{field} is not true"
        for field in HOLDOUT_FRESHNESS_TRUE_FIELDS
        if freshness.get(field) is not True
    ]
    if freshness.get("saved_snapshot_replay_used") is not False:
        errors.append("freshness.saved_snapshot_replay_used is not false")
    return errors


def holdout_case_model_audit_errors(case: Mapping[str, Any]) -> list[str]:
    """Return model-audit errors for one holdout case."""

    case_id = case.get("case_id")
    label = f"case {case_id}"
    audit = case.get("model_audit")
    if not isinstance(audit, Mapping):
        return [f"{label}: model audit is missing"]
    errors: list[str] = []
    if audit.get("verified") is not True:
        errors.append(f"{label}: model audit is unverified")
    if audit.get("mode") != "live_model_calls_only":
        errors.append(f"{label}: model audit is not live-call-only")
    if audit.get("saved_snapshot_replay") is not False:
        errors.append(f"{label}: model audit used saved snapshot replay")
    if audit.get("case_local_adapters") is not True:
        errors.append(f"{label}: model audit has no case-local adapters")
    if not isinstance(audit.get("case_call_id"), str) or not audit.get("case_call_id"):
        errors.append(f"{label}: model audit case_call_id is missing")
    passes = audit.get("passes")
    if not isinstance(passes, Mapping):
        errors.append(f"{label}: model audit passes are missing")
        passes = {}
    unexpected = sorted(set(str(key) for key in passes) - set(HOLDOUT_PASS_NAMES))
    if unexpected:
        errors.append(
            f"{label}: unexpected model audit passes: {', '.join(unexpected)}"
        )
    attempt_sum = 0
    for pass_name in HOLDOUT_PASS_NAMES:
        pass_audit = passes.get(pass_name)
        if not isinstance(pass_audit, Mapping):
            errors.append(f"{label}: model audit {pass_name} is missing")
            continue
        if pass_audit.get("verified") is not True:
            errors.append(f"{label}: model audit {pass_name} is unverified")
        attempt_count = pass_audit.get("attempt_count")
        if not _is_positive_int(attempt_count):
            errors.append(
                f"{label}: model audit {pass_name} attempt_count must be positive"
            )
        else:
            attempt_sum += attempt_count
    actual = audit.get("actual_attempt_count")
    if not _is_positive_int(actual):
        errors.append(f"{label}: model audit actual_attempt_count must be positive")
    elif attempt_sum and actual != attempt_sum:
        errors.append(
            f"{label}: model audit actual_attempt_count does not match pass attempts"
        )
    return errors


def holdout_case_artifact_errors(
    case: Mapping[str, Any],
    *,
    artifact_dir: Path,
) -> list[str]:
    """Re-read a case artifact and verify the summary's canonical hash."""

    case_id = case.get("case_id")
    label = f"case {case_id}"
    expected = case.get("case_artifact_sha256")
    if not isinstance(expected, str) or not SHA256_RE.match(expected):
        return [f"{label}: case artifact hash is missing or invalid"]
    if not isinstance(case_id, str) or not case_id:
        return [f"{label}: case artifact path cannot be resolved"]
    resolved_dir = artifact_dir.resolve()
    artifact_path = (resolved_dir / f"{case_id}.json").resolve()
    try:
        artifact_path.relative_to(resolved_dir)
    except ValueError:
        return [f"{label}: case artifact path escapes the summary directory"]
    if not artifact_path.is_file():
        return [f"{label}: case artifact is missing"]
    try:
        artifact_payload = json.loads(artifact_path.read_text(encoding="utf-8"))
    except OSError as exc:
        return [f"{label}: cannot read case artifact: {exc}"]
    except json.JSONDecodeError as exc:
        return [f"{label}: invalid case artifact JSON: {exc}"]
    if not isinstance(artifact_payload, Mapping):
        return [f"{label}: case artifact JSON root must be an object"]
    if sha256_text(canonical_json(artifact_payload)) != expected:
        return [f"{label}: case artifact hash mismatch"]
    return []


def _summary_validation_payload(summary: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "strict_pass": summary.get("strict_pass"),
        "model_contract_ok": summary.get("model_contract_ok"),
        "runtime_contract_stable": summary.get("runtime_contract_stable"),
        "total": summary.get("total"),
        "status_success": summary.get("status_success"),
        "signal_match": summary.get("signal_match"),
        "actual_model_attempts": summary.get("actual_model_attempts"),
    }


def _validate_holdout_summary(
    root: Path,
    *,
    run_manifest: Mapping[str, Any],
    candidate_id: str,
    dataset_hash: str,
    holdout_sha256: str,
    expected_cases_path: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    expected_rows = _read_jsonl_rows(expected_cases_path)
    expected_case_ids = read_holdout_case_ids(expected_cases_path)
    expected_case_id_set = set(expected_case_ids)
    expected_rows_by_id = {
        str(row.get("case_id")): row for row in expected_rows if isinstance(row, Mapping)
    }
    if run_manifest.get("status") != "completed":
        raise ReleaseEvidenceError("holdout run manifest is not completed")
    if run_manifest.get("holdout_consumed") is not True:
        raise ReleaseEvidenceError("holdout run manifest does not prove consumption")
    for field, expected in (
        ("candidate_id", candidate_id),
        ("dataset_hash", dataset_hash),
        ("holdout_sha256", holdout_sha256),
    ):
        if run_manifest.get(field) != expected:
            raise ReleaseEvidenceError(f"holdout run manifest {field} mismatch")
    for field in ("holdout_hash_changed", "runner_changed", "model_profile_changed"):
        if run_manifest.get(field) is not False:
            raise ReleaseEvidenceError(f"holdout run manifest {field} is not false")
    if run_manifest.get("exit_code") != 0:
        raise ReleaseEvidenceError("holdout runner exit code is not zero")

    summary_value = run_manifest.get("fresh_summary_path")
    if not isinstance(summary_value, str) or not summary_value:
        raise ReleaseEvidenceError("holdout run manifest lacks fresh summary path")
    summary_path = _artifact_path(root, summary_value)
    summary = _read_json(summary_path, "holdout batch summary")
    if summary.get("summary_fingerprint") != sha256_text(
        canonical_json(
            {
                key: value
                for key, value in summary.items()
                if key != "summary_fingerprint"
            }
        )
    ):
        raise ReleaseEvidenceError("holdout batch summary fingerprint is invalid")
    if run_manifest.get("fresh_summary_fingerprint") != summary.get(
        "summary_fingerprint"
    ):
        raise ReleaseEvidenceError("holdout summary fingerprint does not match run manifest")
    for field in ("strict_pass", "model_contract_ok", "runtime_contract_stable"):
        if summary.get(field) is not True:
            raise ReleaseEvidenceError(f"holdout batch {field} is not true")
    total = summary.get("total")
    if not _is_positive_int(total):
        raise ReleaseEvidenceError("holdout batch total must be positive")
    if total != len(expected_case_ids):
        raise ReleaseEvidenceError(
            "holdout batch total does not match the number of holdout cases"
        )
    if summary.get("status_success") != total or summary.get("signal_match") != total:
        raise ReleaseEvidenceError("holdout batch contains failed or mismatched cases")
    attempts = summary.get("actual_model_attempts")
    if not _is_positive_int(attempts):
        raise ReleaseEvidenceError("holdout batch has no positive model attempt count")
    freshness = summary.get("freshness")
    freshness_errors = holdout_freshness_errors(freshness)
    if freshness_errors:
        raise ReleaseEvidenceError("; ".join(freshness_errors))
    source_bindings = summary.get("source_bindings")
    if not isinstance(source_bindings, Mapping):
        raise ReleaseEvidenceError("holdout batch source bindings are missing")
    runtime_contract = source_bindings.get("runtime_contract")
    if not isinstance(runtime_contract, Mapping):
        raise ReleaseEvidenceError("holdout batch runtime contract binding is missing")
    missing_contract_keys = [
        key for key in RUNTIME_CONTRACT_KEYS if key not in runtime_contract
    ]
    if missing_contract_keys:
        raise ReleaseEvidenceError(
            "holdout batch runtime contract is incomplete: "
            + ", ".join(missing_contract_keys)
        )
    try:
        scorer_contract = collect_scorer_contract(root)
    except ReleaseEvidenceError as exc:
        raise ReleaseEvidenceError(
            f"holdout batch scorer contract cannot be recomputed: {exc}"
        ) from None
    for key in RUNTIME_CONTRACT_KEYS:
        current_binding = scorer_contract["components"][
            RUNTIME_SCORER_COMPONENT_KEYS[key]
        ]
        if runtime_contract.get(key) != current_binding:
            raise ReleaseEvidenceError(
                f"holdout batch runtime contract digest mismatch: {key}"
            )
    if source_bindings.get("runner_sha256") != run_manifest.get("runner_sha256"):
        raise ReleaseEvidenceError("holdout batch runner hash does not match run manifest")
    if source_bindings.get("profile_config_sha256") != run_manifest.get(
        "model_profile_sha256"
    ):
        raise ReleaseEvidenceError(
            "holdout batch model profile hash does not match run manifest"
        )
    case_file = source_bindings.get("case_file")
    if not isinstance(case_file, str) or Path(case_file).resolve() != expected_cases_path.resolve():
        raise ReleaseEvidenceError("holdout batch case file does not match package holdout")
    if source_bindings.get("case_file_sha256") != holdout_sha256:
        raise ReleaseEvidenceError(
            "holdout batch case file hash does not match the holdout hash"
        )

    cases = summary.get("cases")
    if not isinstance(cases, list) or len(cases) != total:
        raise ReleaseEvidenceError("holdout batch case list is incomplete")
    summary_case_ids: list[str] = []
    call_ids: list[str] = []
    for case in cases:
        if not isinstance(case, Mapping):
            raise ReleaseEvidenceError("holdout batch case entry is invalid")
        expected_row = expected_rows_by_id.get(str(case.get("case_id")))
        extended_expectations = (
            isinstance(expected_row, Mapping) and "expected_atom" in expected_row
        )
        if (
            case.get("status") != "success"
            or case.get("match") is not True
            or (
                extended_expectations
                and (
                    case.get("field_match") is not True
                    or case.get("field_mismatches") != []
                )
            )
            or case.get("proof_replay_ok") is not True
            or case.get("proof_issue_count") != 0
            or case.get("future_reference_count") != 0
            or case.get("error_code") is not None
        ):
            raise ReleaseEvidenceError(
                f"holdout case failed release proof checks: {case.get('case_id')}"
            )
        case_id = case.get("case_id")
        if not isinstance(case_id, str) or not case_id:
            raise ReleaseEvidenceError("holdout case ID is missing")
        if not extended_expectations:
            expected_row = None
        summary_expected = case.get("expected")
        if expected_row is not None:
            if not isinstance(summary_expected, Mapping):
                raise ReleaseEvidenceError(
                    f"holdout case expected summary is missing: {case_id}"
                )
            checks = {
                "signal": "expected_signal",
                "signal_coverage": "expected_signal_coverage",
            }
            for summary_field, row_field in checks.items():
                if canonical_json(summary_expected.get(summary_field)) != canonical_json(
                    expected_row.get(row_field)
                ):
                    raise ReleaseEvidenceError(
                        f"holdout case {summary_field} expectation mismatch: {case_id}"
                    )
            if sorted(summary_expected.get("allowed_signals") or []) != sorted(
                expected_row.get("allowed_signals") or []
            ):
                raise ReleaseEvidenceError(
                    f"holdout case allowed_signals expectation mismatch: {case_id}"
                )
            expected_atom = expected_row.get("expected_atom")
            primary = summary_expected.get("primary")
            if expected_atom is None:
                if primary is not None:
                    raise ReleaseEvidenceError(
                        f"routing holdout case has primary expectation: {case_id}"
                    )
            else:
                if not isinstance(primary, Mapping):
                    raise ReleaseEvidenceError(
                        f"holdout case primary expectation is missing: {case_id}"
                    )
                primary_fields = {
                    "feature_id": "expected_atom",
                    "decision_row": "expected_decision_row",
                    "row_outcome": "expected_row_outcome",
                    "feature_state": "expected_feature_state",
                    "runtime_coverage": "expected_coverage",
                    "required_fact_set": "required_fact_set",
                    "required_fact_witnesses": "required_fact_witnesses",
                }
                for summary_field, row_field in primary_fields.items():
                    if canonical_json(primary.get(summary_field)) != canonical_json(
                        expected_row.get(row_field)
                    ):
                        raise ReleaseEvidenceError(
                            f"holdout case primary {summary_field} mismatch: {case_id}"
                        )
            summary_secondary = summary_expected.get("secondary") or []
            row_secondary = expected_row.get("secondary_assertions") or []
            if len(summary_secondary) != len(row_secondary):
                raise ReleaseEvidenceError(
                    f"holdout case secondary assertion count mismatch: {case_id}"
                )
            secondary_fields = {
                "feature_id": "expected_atom",
                "decision_row": "expected_decision_row",
                "row_outcome": "expected_row_outcome",
                "feature_state": "expected_feature_state",
                "runtime_coverage": "expected_coverage",
                "required_fact_set": "required_fact_set",
                "required_fact_witnesses": "required_fact_witnesses",
            }
            for index, (summary_item, row_item) in enumerate(
                zip(summary_secondary, row_secondary, strict=True), start=1
            ):
                if not isinstance(summary_item, Mapping) or not isinstance(
                    row_item, Mapping
                ):
                    raise ReleaseEvidenceError(
                        f"holdout case secondary assertion is invalid: {case_id}:{index}"
                    )
                for summary_field, row_field in secondary_fields.items():
                    if canonical_json(summary_item.get(summary_field)) != canonical_json(
                        row_item.get(row_field)
                    ):
                        raise ReleaseEvidenceError(
                            f"holdout case secondary {summary_field} mismatch: {case_id}:{index}"
                        )
        model_audit_errors = holdout_case_model_audit_errors(case)
        if model_audit_errors:
            raise ReleaseEvidenceError("; ".join(model_audit_errors))
        summary_case_ids.append(case_id)
        call_ids.append(str((case.get("model_audit") or {}).get("case_call_id")))
    if len(summary_case_ids) != len(set(summary_case_ids)):
        raise ReleaseEvidenceError("holdout batch case IDs are not unique")
    if set(summary_case_ids) != expected_case_id_set:
        missing_ids = sorted(expected_case_id_set - set(summary_case_ids))
        extra_ids = sorted(set(summary_case_ids) - expected_case_id_set)
        raise ReleaseEvidenceError(
            "holdout batch case IDs do not match the holdout: "
            f"missing={missing_ids} extra={extra_ids}"
        )
    if len(call_ids) != len(set(call_ids)):
        raise ReleaseEvidenceError("holdout batch case call IDs are not unique")
    for case in cases:
        artifact_errors = holdout_case_artifact_errors(
            case,
            artifact_dir=summary_path.parent,
        )
        if artifact_errors:
            raise ReleaseEvidenceError("; ".join(artifact_errors))
    return summary, _artifact_ref(root, summary_path)


def _holdout_binding(
    root: Path,
    *,
    dataset_dir: str | Path | None,
    candidate_id: str,
    run_manifest_path: str | Path | None = None,
) -> dict[str, Any] | None:
    if dataset_dir is None:
        return None
    data_dir = Path(dataset_dir)
    if not data_dir.is_absolute():
        data_dir = root / data_dir
    data_dir = data_dir.resolve()
    split_path = data_dir / "split_manifest.json"
    prereg_path = data_dir / "pre_registration.json"
    holdout_path = data_dir / "holdout.jsonl"
    consumption_path = data_dir / "holdout_consumption.json"
    for path in (split_path, prereg_path, holdout_path, consumption_path):
        if not path.is_file():
            raise ReleaseEvidenceError(f"holdout evidence file is missing: {path}")

    split_manifest = _read_json(split_path, "holdout split manifest")
    preregistration = _read_json(prereg_path, "holdout pre-registration")
    consumption = _read_json(consumption_path, "holdout consumption receipt")
    dataset_hash = _verify_dataset_file_map(data_dir, split_manifest)
    if split_manifest.get("dataset_hash") != dataset_hash:
        raise ReleaseEvidenceError("holdout split manifest dataset_hash mismatch")
    holdout_sha256 = sha256_file(holdout_path)
    if preregistration.get("dataset_hash") != dataset_hash:
        raise ReleaseEvidenceError("holdout pre-registration dataset hash mismatch")
    if preregistration.get("holdout_sha256") != holdout_sha256:
        raise ReleaseEvidenceError("holdout pre-registration holdout hash mismatch")
    if preregistration.get("split_manifest_sha256") != sha256_file(split_path):
        raise ReleaseEvidenceError("holdout pre-registration split manifest hash mismatch")
    if split_manifest.get("release_eligible") is not True:
        raise ReleaseEvidenceError("holdout package is not release eligible")
    if preregistration.get("release_eligible") is not True:
        raise ReleaseEvidenceError(
            "holdout pre-registration is not release eligible"
        )
    if preregistration.get("dataset_id") != split_manifest.get("dataset_id"):
        raise ReleaseEvidenceError("holdout pre-registration dataset_id mismatch")
    if preregistration.get("dataset_kind") != split_manifest.get("dataset_kind"):
        raise ReleaseEvidenceError("holdout pre-registration dataset_kind mismatch")
    if split_manifest.get("status") != "sealed_ready_for_once":
        raise ReleaseEvidenceError("holdout package is not sealed_ready_for_once")
    if preregistration.get("holdout_consumed") is not False:
        raise ReleaseEvidenceError("holdout pre-registration is not unconsumed")
    if preregistration.get("model_called") is not False:
        raise ReleaseEvidenceError("holdout pre-registration recorded a model call")
    current_scorer_contract = validate_scorer_contract(
        root,
        split_manifest.get("scorer_contract"),
        label="holdout split manifest scorer contract",
    )
    if preregistration.get("scorer_contract") != current_scorer_contract:
        raise ReleaseEvidenceError(
            "holdout pre-registration scorer contract does not match "
            "the complete scorer stack"
        )

    rows = _read_jsonl_rows(holdout_path)
    if not rows or any(row.get("split") != "holdout" for row in rows):
        raise ReleaseEvidenceError("holdout JSONL must contain only non-empty holdout rows")
    case_ids = [str(row.get("case_id") or "") for row in rows]
    if any(not item for item in case_ids) or len(case_ids) != len(set(case_ids)):
        raise ReleaseEvidenceError("holdout case IDs must be non-empty and unique")

    consumed = consumption.get("consumed")
    if not isinstance(consumed, bool):
        raise ReleaseEvidenceError("holdout consumption receipt consumed must be boolean")
    if consumed and consumption.get("candidate_id") != candidate_id:
        raise ReleaseEvidenceError(
            "consumed holdout belongs to a different candidate",
            errors=[f"data.holdout_candidate:{consumption.get('candidate_id')}"],
        )
    if consumed and preregistration.get("authorized_for_consumption") is not True:
        raise ReleaseEvidenceError("consumed holdout was not authorized")
    if consumed and consumption.get("model_called") is not True:
        raise ReleaseEvidenceError("consumed holdout did not record model_called=true")
    if consumed and consumption.get("status") != "consumed":
        raise ReleaseEvidenceError("consumed holdout receipt status is invalid")

    run_manifest: dict[str, Any] | None = None
    summary_binding: dict[str, Any] | None = None
    summary_validation: dict[str, Any] | None = None
    if run_manifest_path is not None:
        run_path = Path(run_manifest_path)
        if not run_path.is_absolute():
            run_path = root / run_path
        run_payload = _read_json(run_path, "holdout run manifest")
        if run_payload.get("scorer_contract") != current_scorer_contract:
            raise ReleaseEvidenceError(
                "holdout run manifest scorer contract does not match "
                "the complete scorer stack"
            )
        if run_payload.get("scorer_contract_changed") is not False:
            raise ReleaseEvidenceError(
                "holdout run manifest does not prove scorer stack stability"
            )
        summary, summary_binding = _validate_holdout_summary(
            root,
            run_manifest=run_payload,
            candidate_id=candidate_id,
            dataset_hash=dataset_hash,
            holdout_sha256=holdout_sha256,
            expected_cases_path=holdout_path,
        )
        summary_validation = _summary_validation_payload(summary)
        run_manifest = _artifact_ref(root, run_path)

    return {
        "dataset_dir": _relative(root, data_dir),
        "dataset_hash": dataset_hash,
        "dataset_id": split_manifest.get("dataset_id"),
        "holdout_rows": len(rows),
        "holdout_sha256": holdout_sha256,
        "status": consumption.get("status"),
        "consumed": consumed,
        "consumption_candidate_id": consumption.get("candidate_id"),
        "files": {
            "split_manifest": {**_artifact_ref(root, split_path), "sha256": sha256_file(split_path)},
            "pre_registration": _artifact_ref(root, prereg_path),
            "holdout": {
                **_artifact_ref(root, holdout_path),
                "sha256": holdout_sha256,
            },
            "consumption": _artifact_ref(root, consumption_path),
        },
        "run_manifest": run_manifest,
        "run_summary": summary_binding,
        "run_summary_validation": summary_validation,
    }


def _atom_hold_sources(root: Path) -> dict[str, tuple[Path, Mapping[str, Any]]]:
    sources: dict[str, tuple[Path, Mapping[str, Any]]] = {}
    directory = root / "rules" / "v6" / "atom_specs"
    for path in sorted(directory.glob("*.yaml")):
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(document, Mapping):
            continue
        for atom in document.get("atoms") or []:
            if not isinstance(atom, Mapping) or atom.get("hold") is not True:
                continue
            feature_id = atom.get("feature_id")
            if isinstance(feature_id, str):
                sources[feature_id] = (path, atom)
    return sources


def _feature_slug(feature_id: str) -> str:
    return feature_id.removeprefix("ATOM-").lower()


def build_hold_release_manifest(
    root: str | Path,
    *,
    generated_at: str | None = None,
) -> dict[str, Any]:
    root = Path(root).resolve()
    specs = load_atom_specs(root / "rules" / "v6" / "atom_specs")
    active_ids = sorted(feature_id for feature_id, spec in specs.items() if not spec.hold)
    hold_ids = sorted(feature_id for feature_id, spec in specs.items() if spec.hold)
    if set(hold_ids) != EXPECTED_HOLD_FEATURE_IDS:
        raise HoldReleaseManifestError(
            "hold atom set differs from the WP10 release decision",
            errors=[
                f"expected={sorted(EXPECTED_HOLD_FEATURE_IDS)}",
                f"actual={hold_ids}",
            ],
        )
    hold_sources = _atom_hold_sources(root)
    atoms: list[dict[str, Any]] = []
    for feature_id in hold_ids:
        spec = specs[feature_id]
        if str(spec.aggregation) != "explicit_custom":
            raise HoldReleaseManifestError(
                f"hold atom is not explicit_custom: {feature_id}"
            )
        source = hold_sources.get(feature_id)
        if source is None:
            raise HoldReleaseManifestError(f"cannot locate hold atom source: {feature_id}")
        source_path, _ = source
        slug = _feature_slug(feature_id)
        manifest_path = root / "rules" / "v6" / "manifests" / f"atom-{slug}.yaml"
        table_path = root / "rules" / "v6" / "tables" / f"dt-{slug}-v1.yaml"
        rule_group_path = root / "rules" / "v6" / "rule_groups" / f"{slug}.yaml"
        contract_path = root / "rules" / "v6" / "feature_contracts" / f"atom-{slug}.yaml"
        table_payload = yaml.safe_load(table_path.read_text(encoding="utf-8"))
        manifest_payload = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(table_payload, Mapping) or not isinstance(manifest_payload, Mapping):
            raise HoldReleaseManifestError(f"invalid hold artifact YAML for {feature_id}")
        atoms.append(
            {
                "feature_id": feature_id,
                "family_id": spec.family_id,
                "scope": str(spec.scope),
                "aggregation": str(spec.aggregation),
                "valence": str(spec.valence),
                "disposition": "not_assessable",
                "release_included": False,
                "active_bundle_member": False,
                "required_strategy_action": "review",
                "neutral_clears_hold": False,
                "truth_table_status": table_payload.get("table_coverage_status"),
                "manifest_status": manifest_payload.get("status"),
                "reason": "explicit_custom truth table and cross-scope execution are incomplete",
                "artifacts": {
                    "atom_spec": _artifact_ref(root, source_path),
                    "feature_manifest": _artifact_ref(root, manifest_path),
                    "decision_table": _artifact_ref(root, table_path),
                    "rule_group": _artifact_ref(root, rule_group_path),
                    "feature_contract": _artifact_ref(root, contract_path),
                },
            }
        )

    payload: dict[str, Any] = {
        "schema_version": HOLD_RELEASE_MANIFEST_SCHEMA,
        "generated_at": generated_at or _utc_now(),
        "release_status": "EXCLUDED_PENDING_STRATEGY_REVIEW",
        "production_status": "HOLD",
        "hold_atom_count": len(hold_ids),
        "active_atom_count": len(active_ids),
        "hold_feature_ids": hold_ids,
        "active_feature_ids_digest": sha256_text(canonical_json(active_ids)),
        "atoms": atoms,
        "atom_spec_bundle": collect_tree_binding(root, "rules/v6/atom_specs"),
        "strategy_layer_review": {
            "required": True,
            "owner": "external_strategy_layer",
            "status": "pending",
            "required_action": "review",
            "neutral_clears_hold": False,
            "signoff": None,
            "instructions": (
                "Exclude both held atoms from release claims. Force review when either "
                "atom's scope is material to a decision."
            ),
        },
    }
    payload["manifest_digest"] = sha256_text(canonical_json(payload))
    return payload


def validate_hold_release_manifest(
    payload: Mapping[str, Any],
    *,
    root: str | Path,
) -> list[str]:
    root = Path(root).resolve()
    errors: list[str] = []
    if payload.get("schema_version") != HOLD_RELEASE_MANIFEST_SCHEMA:
        errors.append("hold_release: schema_version")
    digest = payload.get("manifest_digest")
    unsigned = {key: value for key, value in payload.items() if key != "manifest_digest"}
    if not isinstance(digest, str) or digest != sha256_text(canonical_json(unsigned)):
        errors.append("hold_release: manifest_digest")
    atoms = payload.get("atoms")
    if not isinstance(atoms, list):
        return errors + ["hold_release: atoms must be an array"]
    feature_ids = [str(atom.get("feature_id")) for atom in atoms if isinstance(atom, Mapping)]
    if len(atoms) != 2 or set(feature_ids) != EXPECTED_HOLD_FEATURE_IDS:
        errors.append("hold_release: exact two hold atoms are required")
    specs = load_atom_specs(root / "rules" / "v6" / "atom_specs")
    for atom in atoms:
        if not isinstance(atom, Mapping):
            errors.append("hold_release: atom must be an object")
            continue
        feature_id = str(atom.get("feature_id"))
        spec = specs.get(feature_id)
        if spec is None or not spec.hold:
            errors.append(f"hold_release: {feature_id} is not held in the current atom specs")
            continue
        if str(spec.aggregation) != "explicit_custom":
            errors.append(f"hold_release: {feature_id} is not explicit_custom")
        expected_fields = {
            "disposition": "not_assessable",
            "release_included": False,
            "active_bundle_member": False,
            "required_strategy_action": "review",
            "neutral_clears_hold": False,
        }
        for field, expected in expected_fields.items():
            if atom.get(field) != expected:
                errors.append(f"hold_release: {feature_id}:{field}")
        artifacts = atom.get("artifacts")
        if not isinstance(artifacts, Mapping):
            errors.append(f"hold_release: {feature_id}:artifacts")
            continue
        for label, binding in artifacts.items():
            if not isinstance(binding, Mapping):
                errors.append(f"hold_release: {feature_id}:{label}")
                continue
            try:
                reference = _artifact_ref(root, _artifact_path(root, str(binding.get("path"))))
            except ReleaseEvidenceError as exc:
                errors.append(f"hold_release: {feature_id}:{label}:{exc}")
                continue
            if reference != dict(binding):
                errors.append(f"hold_release: {feature_id}:{label}:hash")
    review = payload.get("strategy_layer_review")
    if not isinstance(review, Mapping):
        errors.append("hold_release: strategy_layer_review")
    else:
        if review.get("required") is not True:
            errors.append("hold_release: strategy review must be required")
        if review.get("required_action") != "review":
            errors.append("hold_release: strategy action must be review")
        if review.get("neutral_clears_hold") is not False:
            errors.append("hold_release: neutral cannot clear a hold")
        if review.get("status") not in {"pending", "approved", "rejected"}:
            errors.append("hold_release: invalid strategy review status")
    bundle = payload.get("atom_spec_bundle")
    if not isinstance(bundle, Mapping):
        errors.append("hold_release: atom_spec_bundle")
    else:
        errors.extend(validate_tree_binding(root, bundle, "hold_release.atom_spec_bundle"))
    return errors


def _load_yaml_object(path: Path, label: str) -> dict[str, Any]:
    try:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ReleaseEvidenceError(f"cannot read {label}: {path}: {exc}") from None
    except yaml.YAMLError as exc:
        raise ReleaseEvidenceError(f"invalid {label} YAML: {path}: {exc}") from None
    if not isinstance(payload, dict):
        raise ReleaseEvidenceError(f"{label} must be a YAML object: {path}")
    return payload


def collect_v6_inventory(root: str | Path) -> dict[str, Any]:
    root = Path(root).resolve()
    specs = load_atom_specs(root / "rules" / "v6" / "atom_specs")
    active_ids = sorted(feature_id for feature_id, spec in specs.items() if not spec.hold)
    hold_ids = sorted(feature_id for feature_id, spec in specs.items() if spec.hold)

    manifest_statuses: dict[str, int] = {}
    manifest_features: dict[str, str] = {}
    for path in sorted((root / "rules" / "v6" / "manifests").glob("*.yaml")):
        payload = _load_yaml_object(path, "feature manifest")
        status = str(payload.get("status"))
        manifest_statuses[status] = manifest_statuses.get(status, 0) + 1
        feature_id = payload.get("feature_id")
        if isinstance(feature_id, str):
            manifest_features[feature_id] = status

    table_statuses: dict[str, int] = {}
    table_features: dict[str, str] = {}
    for path in sorted((root / "rules" / "v6" / "tables").glob("*.yaml")):
        payload = _load_yaml_object(path, "decision table")
        status = str(payload.get("table_coverage_status"))
        table_statuses[status] = table_statuses.get(status, 0) + 1
        feature_id = payload.get("feature_id")
        if isinstance(feature_id, str):
            table_features[feature_id] = status

    rule_group_statuses: dict[str, int] = {}
    for path in sorted((root / "rules" / "v6" / "rule_groups").glob("*.yaml")):
        payload = _load_yaml_object(path, "rule group")
        for group in payload.get("rule_groups") or []:
            if isinstance(group, Mapping):
                status = str(group.get("status"))
                rule_group_statuses[status] = rule_group_statuses.get(status, 0) + 1

    ledger = _load_yaml_object(
        root / "rules" / "v6" / "registry" / "principle_ledger.yaml",
        "principle ledger",
    )
    entries = [item for item in ledger.get("entries") or [] if isinstance(item, Mapping)]
    principle_coverage: dict[str, int] = {}
    proof_refs_empty = 0
    quote_hash_empty = 0
    for entry in entries:
        coverage = str(entry.get("principle_coverage"))
        principle_coverage[coverage] = principle_coverage.get(coverage, 0) + 1
        if entry.get("feature_ids") and not entry.get("feature_proof_refs"):
            proof_refs_empty += 1
        quote = entry.get("theory_quote_ref")
        if not isinstance(quote, Mapping) or not quote.get("quote_sha256"):
            quote_hash_empty += 1

    hold_set = set(hold_ids)
    active_manifest_not_verified = sum(
        1
        for feature_id, status in manifest_features.items()
        if feature_id not in hold_set and status != "frozen"
    )
    active_table_not_full = sum(
        1
        for feature_id, status in table_features.items()
        if feature_id not in hold_set and status not in {"full", "verified"}
    )
    hold_manifest_draft = sum(
        1 for feature_id, status in manifest_features.items() if feature_id in hold_set and status != "hold"
    )
    active_principle_gap = sum(
        1
        for entry in entries
        if set(entry.get("feature_ids") or []) - hold_set
        and str(entry.get("principle_coverage")) != "covered"
    )

    issues: list[str] = []
    if len(manifest_features) != EXPECTED_TOTAL_ATOM_COUNT:
        issues.append(
            f"v6.atom_count:{len(manifest_features)}::{EXPECTED_TOTAL_ATOM_COUNT}"
        )
    if set(hold_ids) != EXPECTED_HOLD_FEATURE_IDS:
        issues.append("v6.hold_atom_set")
    if active_manifest_not_verified:
        issues.append(f"v6.active_manifests_not_verified:{active_manifest_not_verified}")
    if active_table_not_full:
        issues.append(f"v6.active_tables_not_full:{active_table_not_full}")
    if hold_manifest_draft:
        issues.append(f"v6.hold_manifests_draft:{hold_manifest_draft}")
    if proof_refs_empty:
        issues.append(f"v6.principle_proof_refs_missing:{proof_refs_empty}")
    if active_principle_gap:
        issues.append(f"v6.active_principle_coverage_not_covered:{active_principle_gap}")
    if quote_hash_empty:
        issues.append(f"v6.principle_quote_hash_missing:{quote_hash_empty}")

    return {
        "atom_counts": {
            "total": len(manifest_features),
            "active": len(set(manifest_features) - hold_set),
            "hold": len(hold_ids),
        },
        "hold_feature_ids": hold_ids,
        "manifest_statuses": dict(sorted(manifest_statuses.items())),
        "table_statuses": dict(sorted(table_statuses.items())),
        "rule_group_statuses": dict(sorted(rule_group_statuses.items())),
        "principle_coverage": dict(sorted(principle_coverage.items())),
        "principle_proof_refs_empty": proof_refs_empty,
        "principle_quote_hash_empty": quote_hash_empty,
        "active_manifest_not_verified": active_manifest_not_verified,
        "active_table_not_full": active_table_not_full,
        "hold_manifest_draft": hold_manifest_draft,
        "active_principle_coverage_gap": active_principle_gap,
        "issues": issues,
    }


def _hold_release_binding(
    root: Path,
    manifest_path: str | Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    path = Path(manifest_path)
    if not path.is_absolute():
        path = root / path
    payload = _read_json(path, "hold release manifest")
    errors = validate_hold_release_manifest(payload, root=root)
    if errors:
        raise CandidateBuildError(
            "hold release manifest is invalid; candidate generation rejected",
            errors=errors,
        )
    review = payload.get("strategy_layer_review") or {}
    return (
        {
            **_artifact_ref(root, path),
            "hold_atom_count": payload.get("hold_atom_count"),
            "hold_feature_ids": payload.get("hold_feature_ids"),
            "release_status": payload.get("release_status"),
            "strategy_review_status": review.get("status"),
            "strategy_review_required": review.get("required"),
            "neutral_clears_hold": review.get("neutral_clears_hold"),
        },
        payload,
    )


def _policy_adapter_binding(root: Path) -> dict[str, Any]:
    path = root / "src" / "pol2_ir" / "v6" / "policy_adapter.py"
    if not path.is_file():
        raise CandidateBuildError(f"policy adapter is missing: {path}")
    contract = adapter_contract_payload()
    return {
        "module": _artifact_ref(root, path),
        "contract_version": POLICY_ADAPTER_CONTRACT_VERSION,
        "contract_sha256": sha256_text(canonical_json(contract)),
        "neutral_is_safety_clearance": False,
        "dangerous_gate_required": True,
        "hold_review_required": True,
    }


def _evidence_bindings(
    root: Path,
    evidence_paths: Sequence[str | Path],
) -> list[dict[str, Any]]:
    if not evidence_paths:
        return []
    return [_artifact_ref(root, path) for path in _expand_files(root, evidence_paths, "evidence")]


def build_candidate_manifest(
    root: str | Path,
    *,
    candidate_id: str,
    wheel: str | Path,
    lockfile: str | Path = "uv.lock",
    sbom: str | Path,
    hold_release_manifest: str | Path,
    model_profile: str,
    runtime_traces: Sequence[str | Path] = (),
    gold_paths: Sequence[str | Path] = (),
    holdout_dataset_dir: str | Path | None = None,
    holdout_run_manifest: str | Path | None = None,
    evidence_paths: Sequence[str | Path] = (),
    target_smoke_evidence_paths: Sequence[str | Path] = (),
    external_approval: str | Path | None = None,
    signature_attestation: str | Path | None = None,
    target_fingerprint: str | None = None,
    target_deployment_status: str = "DEFERRED_TARGET_ENV",
    generated_at: str | None = None,
    require_current_wheel_source_parity: bool = True,
    require_runtime_assets: bool = True,
) -> dict[str, Any]:
    """Build a v6 candidate manifest; dirty git trees are rejected outright."""

    root = Path(root).resolve()
    if not isinstance(candidate_id, str) or not candidate_id.strip():
        raise CandidateBuildError("candidate_id must be a non-empty string")
    git_state = require_clean_worktree(root)

    wheel_path = Path(wheel)
    if not wheel_path.is_absolute():
        wheel_path = root / wheel_path
    lockfile_path = Path(lockfile)
    if not lockfile_path.is_absolute():
        lockfile_path = root / lockfile_path
    sbom_path = Path(sbom)
    if not sbom_path.is_absolute():
        sbom_path = root / sbom_path
    hold_manifest_path = Path(hold_release_manifest)
    if not hold_manifest_path.is_absolute():
        hold_manifest_path = root / hold_manifest_path

    wheel_binding = _artifact_ref(root, wheel_path)
    wheel_metadata = _validate_wheel(
        root,
        wheel_path.resolve(),
        require_current_source_parity=require_current_wheel_source_parity,
        require_runtime_assets=require_runtime_assets,
    )
    lock_binding = _artifact_ref(root, lockfile_path)
    lock_metadata = _validate_lockfile(lockfile_path.resolve())
    sbom_binding = _artifact_ref(root, sbom_path)
    sbom_metadata = _validate_sbom(sbom_path.resolve(), lock_binding["sha256"])

    hold_binding, hold_payload = _hold_release_binding(root, hold_manifest_path)
    model = _model_binding(
        root,
        model_profile=model_profile,
        runtime_traces=runtime_traces,
    )
    target = _target_binding(
        target_fingerprint=target_fingerprint,
        deployment_status=target_deployment_status,
    )
    smoke_evidence = _evidence_bindings(root, target_smoke_evidence_paths)
    target["smoke_evidence"] = smoke_evidence
    gold = _gold_binding(root, gold_paths)
    holdout = _holdout_binding(
        root,
        dataset_dir=holdout_dataset_dir,
        candidate_id=candidate_id,
        run_manifest_path=holdout_run_manifest,
    )
    if holdout is not None and holdout.get("consumed") is True:
        if holdout.get("run_manifest") is None:
            raise CandidateBuildError(
                "holdout is consumed without a completed run manifest; "
                "candidate generation is refused",
                errors=["data.holdout_run_manifest_missing"],
            )
        if holdout.get("run_summary") is None:
            raise CandidateBuildError(
                "holdout is consumed without a successful fresh summary; "
                "candidate generation is refused",
                errors=["data.holdout_run_summary_missing"],
            )
    evidence = _evidence_bindings(root, evidence_paths)
    approval_binding = (
        _artifact_ref(root, _artifact_path(root, str(external_approval)))
        if external_approval is not None
        else None
    )
    signature_binding = (
        _artifact_ref(root, _artifact_path(root, str(signature_attestation)))
        if signature_attestation is not None
        else None
    )
    bindings = {
        key: collect_tree_binding(root, relative)
        for key, relative in COLLECTION_ROOTS.items()
    }
    adapter = _policy_adapter_binding(root)
    inventory = collect_v6_inventory(root)

    blockers = set(inventory["issues"])
    missing: set[str] = set()
    if gold is None:
        blockers.add("data.gold_missing")
        missing.add("data.gold")
    if holdout is None:
        blockers.add("data.holdout_missing")
        missing.add("data.holdout")
    else:
        if holdout.get("consumed") is not True:
            blockers.add("data.holdout_unconsumed")
        if holdout.get("consumed") is True and holdout.get("run_manifest") is None:
            blockers.add("data.holdout_run_manifest_missing")
        if holdout.get("consumed") is True and holdout.get("run_summary") is None:
            blockers.add("data.holdout_run_summary_missing")
            missing.add("data.holdout_run_manifest")
    if model["runtime"]["status"] != "bound":
        blockers.add("model.runtime_trace_missing")
        missing.add("model.runtime_trace")
    if target["deployment_status"] != "SMOKE_TESTED":
        blockers.add(f"target.deployment_status:{target['deployment_status']}")
    elif target.get("fingerprint_source") != "explicit" or not smoke_evidence:
        blockers.add("target.smoke_evidence_missing")
    if not evidence:
        blockers.add("evidence.local_test_report_missing")
        missing.add("evidence.local_test_report")
    review = hold_payload.get("strategy_layer_review") or {}
    if review.get("status") != "approved":
        blockers.add("strategy_layer_review.pending")
    if approval_binding is None:
        blockers.add("external.production_approval_missing")
    if signature_binding is None:
        blockers.add("production.signature_missing")

    timestamp = generated_at or _utc_now()
    payload: dict[str, Any] = {
        "schema_version": CANDIDATE_MANIFEST_SCHEMA,
        "candidate_id": candidate_id.strip(),
        "generated_at": timestamp,
        "candidate_state": "LOCAL_CANDIDATE_HOLD" if blockers else "LOCAL_CANDIDATE",
        "production_ready": False,
        "production_gate": {
            "status": "HOLD" if blockers else "ELIGIBLE_FOR_EXTERNAL_RELEASE",
            "production_ready": False,
            "note": "This local manifest never grants production approval.",
        },
        "git": {
            "commit": git_state["commit"],
            "tree": git_state["tree"],
            "branch": git_state["branch"],
            "dirty": git_state["dirty"],
            "status_entry_count": git_state["status_entry_count"],
            "status_sha256": git_state["status_sha256"],
        },
        "build": {
            "wheel": {**wheel_binding, **wheel_metadata},
            "lockfile": {**lock_binding, **lock_metadata},
            "sbom": {**sbom_binding, **sbom_metadata},
        },
        "target": target,
        "model": model,
        "bindings": bindings,
        "hold_release": hold_binding,
        "data": {
            "gold": gold,
            "holdout": holdout,
        },
        "policy_adapter": adapter,
        "evidence": evidence,
        "approvals": {
            "external_approval": approval_binding,
            "signature_attestation": signature_binding,
        },
        "v6_inventory": inventory,
        "blockers": sorted(blockers),
        "missing": sorted(missing),
        "notes": [
            "Dirty worktrees are rejected before this manifest can be written.",
            "A structurally valid manifest may remain HOLD because production evidence is missing.",
            "The candidate manifest is an integrity document, not a production release approval.",
        ],
    }
    payload["manifest_digest"] = sha256_text(canonical_json(payload))
    return payload


def _recompute_release_blockers(
    payload: Mapping[str, Any],
    *,
    hold_payload: Mapping[str, Any] | None,
    inventory: Mapping[str, Any] | None,
) -> list[str]:
    blockers = set(str(item) for item in (inventory or {}).get("issues") or [])
    data = payload.get("data") or {}
    gold = data.get("gold")
    holdout = data.get("holdout")
    if not isinstance(gold, Mapping):
        blockers.add("data.gold_missing")
    if not isinstance(holdout, Mapping):
        blockers.add("data.holdout_missing")
    else:
        if holdout.get("consumed") is not True:
            blockers.add("data.holdout_unconsumed")
        if holdout.get("consumed") is True and holdout.get("run_manifest") is None:
            blockers.add("data.holdout_run_manifest_missing")
        if holdout.get("consumed") is True and holdout.get("run_summary") is None:
            blockers.add("data.holdout_run_summary_missing")
    model = payload.get("model") or {}
    if (model.get("runtime") or {}).get("status") != "bound":
        blockers.add("model.runtime_trace_missing")
    target = payload.get("target") or {}
    deployment_status = target.get("deployment_status")
    if deployment_status != "SMOKE_TESTED":
        blockers.add(f"target.deployment_status:{deployment_status}")
    elif (
        target.get("fingerprint_source") != "explicit"
        or not target.get("smoke_evidence")
    ):
        blockers.add("target.smoke_evidence_missing")
    evidence = payload.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        blockers.add("evidence.local_test_report_missing")
    review = (hold_payload or {}).get("strategy_layer_review") or {}
    if review.get("status") != "approved":
        blockers.add("strategy_layer_review.pending")
    approvals = payload.get("approvals") or {}
    if not isinstance(approvals.get("external_approval"), Mapping):
        blockers.add("external.production_approval_missing")
    if not isinstance(approvals.get("signature_attestation"), Mapping):
        blockers.add("production.signature_missing")
    return sorted(blockers)


def _verify_artifact(root: Path, label: str, binding: Any) -> list[str]:
    if not isinstance(binding, Mapping):
        return [f"{label}: binding missing"]
    path_value = binding.get("path")
    if not isinstance(path_value, str) or not path_value:
        return [f"{label}: path missing"]
    try:
        reference = _artifact_ref(root, _artifact_path(root, path_value))
    except ReleaseEvidenceError as exc:
        return [f"{label}: {exc}"]
    errors: list[str] = []
    if binding.get("sha256") != reference["sha256"]:
        errors.append(f"{label}: sha256 mismatch")
    if binding.get("bytes") is not None and binding.get("bytes") != reference["bytes"]:
        errors.append(f"{label}: bytes mismatch")
    return errors


def _reverify_holdout_summary(
    root: Path,
    *,
    manifest: Mapping[str, Any],
    holdout: Mapping[str, Any],
) -> list[str]:
    """Rerun the full holdout summary validation against current files."""

    dataset_dir = holdout.get("dataset_dir")
    candidate_id = manifest.get("candidate_id")
    dataset_hash = holdout.get("dataset_hash")
    holdout_sha256 = holdout.get("holdout_sha256")
    if not isinstance(dataset_dir, str) or not dataset_dir:
        return ["data.holdout: dataset_dir is missing"]
    if not isinstance(candidate_id, str) or not candidate_id:
        return ["data.holdout: candidate_id is missing"]
    if not isinstance(dataset_hash, str) or not dataset_hash:
        return ["data.holdout: dataset_hash is missing"]
    if not isinstance(holdout_sha256, str) or not holdout_sha256:
        return ["data.holdout: holdout_sha256 is missing"]
    run_binding = holdout.get("run_manifest")
    if not isinstance(run_binding, Mapping):
        return ["data.holdout: run manifest binding is missing"]
    run_path_value = run_binding.get("path")
    if not isinstance(run_path_value, str) or not run_path_value:
        return ["data.holdout: run manifest path is missing"]
    try:
        data_dir = _artifact_path(root, dataset_dir)
        run_manifest = _read_json(
            _artifact_path(root, run_path_value),
            "holdout run manifest",
        )
        summary, summary_binding = _validate_holdout_summary(
            root,
            run_manifest=run_manifest,
            candidate_id=candidate_id,
            dataset_hash=dataset_hash,
            holdout_sha256=holdout_sha256,
            expected_cases_path=data_dir / "holdout.jsonl",
        )
    except ReleaseEvidenceError as exc:
        return [f"data.holdout: {exc}"]
    errors: list[str] = []
    if summary_binding != holdout.get("run_summary"):
        errors.append("data.holdout: run summary binding does not match rerun")
    if _summary_validation_payload(summary) != holdout.get(
        "run_summary_validation"
    ):
        errors.append("data.holdout: run summary validation does not match rerun")
    return errors


def verify_candidate_manifest(
    manifest_path: str | Path,
    *,
    root: str | Path | None = None,
    check_git: bool = True,
) -> dict[str, Any]:
    path = Path(manifest_path).resolve()
    payload = _read_json(path, "candidate manifest")
    root = Path(root).resolve() if root is not None else path.parent
    errors: list[str] = []

    if payload.get("schema_version") != CANDIDATE_MANIFEST_SCHEMA:
        errors.append("manifest: schema_version")
    digest = payload.get("manifest_digest")
    unsigned = {key: value for key, value in payload.items() if key != "manifest_digest"}
    if not isinstance(digest, str) or digest != sha256_text(canonical_json(unsigned)):
        errors.append("manifest: manifest_digest")
    if payload.get("production_ready") is not False:
        errors.append("manifest: production_ready must be false")
    if (payload.get("production_gate") or {}).get("production_ready") is not False:
        errors.append("manifest: production_gate.production_ready must be false")
    if payload.get("candidate_state") not in {"LOCAL_CANDIDATE", "LOCAL_CANDIDATE_HOLD"}:
        errors.append("manifest: candidate_state must remain local")

    build = payload.get("build") or {}
    for name in ("wheel", "lockfile", "sbom"):
        errors.extend(_verify_artifact(root, f"build.{name}", build.get(name)))
    wheel_binding = build.get("wheel") or {}
    lock_binding = build.get("lockfile") or {}
    sbom_binding = build.get("sbom") or {}
    try:
        wheel_path = _artifact_path(root, str(wheel_binding.get("path")))
        wheel_binding = (payload.get("build") or {}).get("wheel") or {}
        wheel_metadata = _validate_wheel(
            root,
            wheel_path,
            require_runtime_assets=(
                wheel_binding.get("runtime_asset_count") is not None
                and wheel_binding.get("runtime_asset_count") != 0
            ),
        )
        for field in (
            "project_name",
            "project_version",
            "member_count",
            "runtime_asset_count",
        ):
            if wheel_binding.get(field) != wheel_metadata.get(field):
                errors.append(f"build.wheel: {field} mismatch")
    except ReleaseEvidenceError as exc:
        errors.append(f"build.wheel: {exc}")
    try:
        lock_path = _artifact_path(root, str(lock_binding.get("path")))
        lock_metadata = _validate_lockfile(lock_path)
        if lock_binding.get("package_count") != lock_metadata.get("package_count"):
            errors.append("build.lockfile: package_count mismatch")
        sbom_path = _artifact_path(root, str(sbom_binding.get("path")))
        sbom_metadata = _validate_sbom(sbom_path, lock_binding.get("sha256"))
        if sbom_binding.get("component_count") != sbom_metadata.get("component_count"):
            errors.append("build.sbom: component_count mismatch")
    except ReleaseEvidenceError as exc:
        errors.append(f"build: {exc}")

    bindings = payload.get("bindings")
    if not isinstance(bindings, Mapping):
        errors.append("bindings: missing")
    else:
        for key in COLLECTION_ROOTS:
            binding = bindings.get(key)
            if not isinstance(binding, Mapping):
                errors.append(f"bindings.{key}: missing")
            else:
                errors.extend(validate_tree_binding(root, binding, f"bindings.{key}"))

    try:
        model = payload.get("model") or {}
        profiles = model.get("profiles") or {}
        errors.extend(_verify_artifact(root, "model.profiles.repository", profiles.get("repository")))
        errors.extend(_verify_artifact(root, "model.profiles.packaged", profiles.get("packaged")))
        selected = model.get("selected_profile") or {}
        profile_name = selected.get("profile")
        if not isinstance(profile_name, str) or not profile_name:
            errors.append("model: profile name missing")
        else:
            _, current_profiles = load_model_profiles(root / "config" / "model_profiles.yaml")
            current = current_profiles.get(profile_name)
            if current is None:
                errors.append(f"model: unknown current profile {profile_name}")
            elif current.as_dict() != selected:
                errors.append("model: selected_profile differs from current configuration")
        runtime = model.get("runtime") or {}
        for item in runtime.get("traces") or []:
            errors.extend(_verify_artifact(root, "model.runtime.trace", item))
            if isinstance(item, Mapping) and item.get("path"):
                try:
                    channel = _model_metadata_from_trace(
                        _artifact_path(root, str(item.get("path")))
                    )
                except ReleaseEvidenceError as exc:
                    errors.append(f"model.runtime.trace: {exc}")
                else:
                    if item.get("channel") != channel:
                        errors.append("model.runtime.trace: channel mismatch")
    except ReleaseEvidenceError as exc:
        errors.append(f"model: {exc}")

    target = payload.get("target") or {}
    identity = target.get("fingerprint_input")
    if not isinstance(identity, Mapping):
        errors.append("target: fingerprint_input missing")
    elif target.get("fingerprint_sha256") != sha256_text(canonical_json(identity)):
        errors.append("target: fingerprint_sha256 mismatch")
    if target.get("deployment_status") not in TARGET_DEPLOYMENT_STATUSES:
        errors.append("target: deployment_status invalid")
    for item in target.get("smoke_evidence") or []:
        errors.extend(_verify_artifact(root, "target.smoke_evidence", item))
    approvals = payload.get("approvals") or {}
    if approvals.get("external_approval") is not None:
        errors.extend(
            _verify_artifact(
                root,
                "approvals.external_approval",
                approvals.get("external_approval"),
            )
        )
    if approvals.get("signature_attestation") is not None:
        errors.extend(
            _verify_artifact(
                root,
                "approvals.signature_attestation",
                approvals.get("signature_attestation"),
            )
        )

    hold_release = payload.get("hold_release") or {}
    hold_payload: dict[str, Any] | None = None
    errors.extend(_verify_artifact(root, "hold_release", hold_release))
    hold_path_value = hold_release.get("path")
    if isinstance(hold_path_value, str) and hold_path_value:
        try:
            hold_payload = _read_json(
                _artifact_path(root, hold_path_value),
                "hold release manifest",
            )
            hold_errors = validate_hold_release_manifest(hold_payload, root=root)
            errors.extend(f"hold_release: {item}" for item in hold_errors)
            if hold_release.get("hold_feature_ids") != hold_payload.get("hold_feature_ids"):
                errors.append("hold_release: feature ids mismatch")
            if hold_release.get("strategy_review_status") != (
                hold_payload.get("strategy_layer_review") or {}
            ).get("status"):
                errors.append("hold_release: strategy review status mismatch")
        except ReleaseEvidenceError as exc:
            errors.append(f"hold_release: {exc}")

    adapter = payload.get("policy_adapter") or {}
    errors.extend(_verify_artifact(root, "policy_adapter.module", adapter.get("module")))
    if adapter.get("contract_version") != POLICY_ADAPTER_CONTRACT_VERSION:
        errors.append("policy_adapter: contract version mismatch")
    if adapter.get("contract_sha256") != sha256_text(canonical_json(adapter_contract_payload())):
        errors.append("policy_adapter: contract_sha256 mismatch")
    if adapter.get("neutral_is_safety_clearance") is not False:
        errors.append("policy_adapter: neutral cannot be safety clearance")
    if adapter.get("dangerous_gate_required") is not True:
        errors.append("policy_adapter: dangerous gate must be required")

    data = payload.get("data") or {}
    gold = data.get("gold")
    if isinstance(gold, Mapping):
        components = gold.get("components")
        if not isinstance(components, Mapping) or not components:
            errors.append("data.gold: components missing")
        else:
            for relative, metadata in components.items():
                if not isinstance(metadata, Mapping):
                    errors.append(f"data.gold: invalid component {relative}")
                    continue
                try:
                    path_value = _artifact_path(root, str(relative))
                except ReleaseEvidenceError as exc:
                    errors.append(f"data.gold: {exc}")
                    continue
                if not path_value.is_file() or sha256_file(path_value) != metadata.get("sha256"):
                    errors.append(f"data.gold: hash mismatch {relative}")
            if gold.get("digest") != sha256_text(canonical_json(components)):
                errors.append("data.gold: digest mismatch")
    holdout = data.get("holdout")
    if isinstance(holdout, Mapping):
        holdout_files = holdout.get("files") or {}
        for name, binding in holdout_files.items():
            errors.extend(_verify_artifact(root, f"data.holdout.{name}", binding))
        if holdout.get("holdout_sha256") != (holdout_files.get("holdout") or {}).get("sha256"):
            errors.append("data.holdout: holdout_sha256 mismatch")
        if holdout.get("consumed") is True and holdout.get("consumption_candidate_id") != payload.get("candidate_id"):
            errors.append("data.holdout: consumption candidate mismatch")
        if holdout.get("consumed") is True:
            if holdout.get("run_manifest") is None:
                errors.append(
                    "data.holdout: consumed holdout is missing its run manifest"
                )
            if holdout.get("run_summary") is None:
                errors.append(
                    "data.holdout: consumed holdout is missing its successful summary"
                )
        if holdout.get("run_manifest") is not None:
            errors.extend(_verify_artifact(root, "data.holdout.run_manifest", holdout.get("run_manifest")))
        if holdout.get("run_summary") is not None:
            errors.extend(
                _verify_artifact(
                    root,
                    "data.holdout.run_summary",
                    holdout.get("run_summary"),
                )
            )
        if (
            holdout.get("consumed") is True
            and holdout.get("run_manifest") is not None
            and holdout.get("run_summary") is not None
        ):
            errors.extend(
                _reverify_holdout_summary(root, manifest=payload, holdout=holdout)
            )

    evidence = payload.get("evidence")
    if not isinstance(evidence, list):
        errors.append("evidence: must be an array")
    else:
        for index, binding in enumerate(evidence):
            errors.extend(_verify_artifact(root, f"evidence[{index}]", binding))

    try:
        current_inventory = collect_v6_inventory(root)
        if current_inventory != payload.get("v6_inventory"):
            errors.append("v6_inventory: current inventory mismatch")
    except ReleaseEvidenceError as exc:
        current_inventory = None
        errors.append(f"v6_inventory: {exc}")

    recomputed_blockers = _recompute_release_blockers(
        payload,
        hold_payload=hold_payload,
        inventory=current_inventory,
    )
    stored_blockers = sorted(str(item) for item in payload.get("blockers") or [])
    if stored_blockers != recomputed_blockers:
        errors.append("manifest: release blockers do not match current evidence")

    if check_git:
        try:
            current_git = read_git_state(root)
        except CandidateBuildError as exc:
            errors.append(f"git: {exc}")
        else:
            recorded_git = payload.get("git") or {}
            if recorded_git.get("dirty") is not False:
                errors.append("git: recorded worktree is dirty")
            if current_git.get("dirty") is not False:
                errors.append("git: current worktree is dirty")
            for field in ("commit", "tree", "branch", "status_sha256"):
                if current_git.get(field) != recorded_git.get(field):
                    errors.append(f"git: {field} mismatch")

    blockers = recomputed_blockers
    release_ready = not blockers and not errors
    return {
        "schema_version": CANDIDATE_VERIFICATION_SCHEMA,
        "manifest_path": str(path),
        "candidate_id": payload.get("candidate_id"),
        "valid": not errors,
        "integrity_errors": errors,
        "release_ready": release_ready,
        "release_blockers": blockers,
        "production_ready": False,
        "candidate_state": payload.get("candidate_state"),
        "status": "INVALID" if errors else ("VALID_HOLD" if blockers else "VALID_LOCAL_CANDIDATE"),
    }
