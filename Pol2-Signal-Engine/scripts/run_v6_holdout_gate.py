#!/usr/bin/env python3
"""Validate and, after explicit authorization, consume a sealed v6 holdout once."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

import yaml

from pol2_ir.io import read_jsonl, sha256_file
from pol2_ir.v6.release_evidence import (
    RUNTIME_CONTRACT_KEYS,
    RUNTIME_SCORER_COMPONENT_KEYS,
    ReleaseEvidenceError,
    collect_scorer_contract,
    holdout_case_artifact_errors,
    holdout_case_model_audit_errors,
    holdout_freshness_errors,
    read_holdout_case_ids,
    validate_scorer_contract,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DATA_DIR = ROOT / "fixtures/v6/release_dataset_v2"
DEFAULT_RUNNER = ROOT / "scripts/run_v6_real_batch.py"
RUNNER_PATH = DEFAULT_RUNNER
HOLDOUT_GATE_PATH = ROOT / "scripts/run_v6_holdout_gate.py"
LOCK_NAME = ".v6-holdout-run.lock"
DEFAULT_REGISTRY_DIR = Path(
    os.environ.get(
        "POL2_V6_HOLDOUT_REGISTRY_DIR",
        str(Path.home() / ".local/state/pol2/v6-holdouts"),
    )
)
SPLITS = ("development", "calibration", "gold", "holdout")
MODEL_CONTRACT = {
    "profile": "deepseek-opencodex",
    "request_model": "deepseek-flash",
    "response_model": "deepseek-flash",
}


class HoldoutGateError(RuntimeError):
    pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_bytes(payload: Any) -> bytes:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _canonical_hash(payload: Any) -> str:
    return hashlib.sha256(_canonical_bytes(payload)).hexdigest()


def _read_json(path: Path, label: str) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise HoldoutGateError(f"cannot read {label}: {path}: {exc}") from None
    except json.JSONDecodeError as exc:
        raise HoldoutGateError(f"invalid {label} JSON: {path}: {exc}") from None
    if not isinstance(payload, dict):
        raise HoldoutGateError(f"{label} JSON root must be an object: {path}")
    return payload


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    with temporary.open("w", encoding="utf-8") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)
    directory_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(directory_fd)
    finally:
        os.close(directory_fd)


def _safe_dataset_path(data_dir: Path, relative: str) -> Path:
    candidate = (data_dir / relative).resolve()
    if candidate.parent != data_dir and data_dir not in candidate.parents:
        raise HoldoutGateError(f"dataset path escapes package: {relative}")
    return candidate


def validate_package(data_dir: Path = DEFAULT_DATA_DIR) -> dict[str, Any]:
    data_dir = data_dir.resolve()
    manifest_path = data_dir / "split_manifest.json"
    prereg_path = data_dir / "pre_registration.json"
    consumption_path = data_dir / "holdout_consumption.json"
    manifest = _read_json(manifest_path, "split manifest")
    preregistration = _read_json(prereg_path, "pre-registration")
    consumption = _read_json(consumption_path, "consumption receipt")

    if manifest.get("schema_version") != "pol2-v6-wp9-split-manifest-v1":
        raise HoldoutGateError("split manifest schema version is invalid")
    if not isinstance(manifest.get("release_eligible"), bool):
        raise HoldoutGateError("split manifest release_eligible must be boolean")
    if set(manifest.get("split_roles", {})) != set(SPLITS):
        raise HoldoutGateError("split manifest must declare all four split roles")
    files = manifest.get("files")
    if not isinstance(files, Mapping) or not files:
        raise HoldoutGateError("split manifest files map is invalid")
    expected_file_names = {f"{split}.jsonl" for split in SPLITS}
    if set(files) != expected_file_names:
        raise HoldoutGateError("split manifest files do not match the four splits")
    actual_dataset_hash = _canonical_hash(files)
    if manifest.get("dataset_hash") != actual_dataset_hash:
        raise HoldoutGateError("split manifest dataset hash mismatch")

    rows_by_split: dict[str, list[dict[str, Any]]] = {}
    all_case_ids: set[str] = set()
    all_texts: set[str] = set()
    for split in SPLITS:
        name = f"{split}.jsonl"
        metadata = files[name]
        if not isinstance(metadata, Mapping):
            raise HoldoutGateError(f"file metadata is invalid: {name}")
        path = _safe_dataset_path(data_dir, name)
        if not path.is_file():
            raise HoldoutGateError(f"dataset file is missing: {name}")
        if sha256_file(path) != metadata.get("sha256"):
            raise HoldoutGateError(f"dataset file hash mismatch: {name}")
        if path.stat().st_size != metadata.get("bytes"):
            raise HoldoutGateError(f"dataset file size mismatch: {name}")
        rows = read_jsonl(path)
        if not rows:
            raise HoldoutGateError(f"split is empty: {name}")
        ids = [str(row.get("case_id") or "") for row in rows]
        texts = [str(row.get("text") or "") for row in rows]
        if any(not item for item in ids) or len(ids) != len(set(ids)):
            raise HoldoutGateError(f"case IDs are missing or duplicated: {name}")
        if any(not item.strip() for item in texts) or len(texts) != len(set(texts)):
            raise HoldoutGateError(f"case text is missing or duplicated: {name}")
        if any(row.get("split") != split for row in rows):
            raise HoldoutGateError(f"split labels do not match {name}")
        if any(not row.get("expected_signal") for row in rows):
            raise HoldoutGateError(f"expected_signal is missing in {name}")
        for row in rows:
            fingerprint = row.get("case_fingerprint")
            payload = {key: value for key, value in row.items() if key != "case_fingerprint"}
            if fingerprint != _canonical_hash(payload):
                raise HoldoutGateError(
                    f"case fingerprint mismatch: {split}:{row.get('case_id')}"
                )
        leaked_ids = all_case_ids.intersection(ids)
        leaked_texts = all_texts.intersection(texts)
        if leaked_ids or leaked_texts:
            raise HoldoutGateError(f"cross-split leakage detected in {name}")
        all_case_ids.update(ids)
        all_texts.update(texts)
        rows_by_split[split] = rows

    split_counts = manifest.get("split_counts")
    if split_counts != {split: len(rows_by_split[split]) for split in SPLITS}:
        raise HoldoutGateError("split counts do not match the row files")

    matrix_binding = manifest.get("semantic_matrix")
    if not isinstance(matrix_binding, Mapping):
        raise HoldoutGateError("semantic matrix binding is missing")
    matrix_rel = matrix_binding.get("path")
    if not isinstance(matrix_rel, str):
        raise HoldoutGateError("semantic matrix path is invalid")
    matrix_path = (ROOT / matrix_rel).resolve()
    if ROOT not in matrix_path.parents or not matrix_path.is_file():
        raise HoldoutGateError("semantic matrix file is missing or outside the repo")
    if sha256_file(matrix_path) != matrix_binding.get("sha256"):
        raise HoldoutGateError("semantic matrix file hash mismatch")
    matrix = yaml.safe_load(matrix_path.read_text(encoding="utf-8"))
    if matrix.get("semantic_digest") != matrix_binding.get("semantic_digest"):
        raise HoldoutGateError("semantic matrix digest mismatch")
    if len(matrix.get("atoms", ())) != matrix_binding.get("active_atoms"):
        raise HoldoutGateError("semantic matrix active atom count mismatch")
    matrix_case_count = sum(len(atom.get("cases", ())) for atom in matrix.get("atoms", ()))
    if matrix_case_count != matrix_binding.get("cases"):
        raise HoldoutGateError("semantic matrix case count mismatch")

    dataset_hash = actual_dataset_hash
    holdout_hash = files["holdout.jsonl"]["sha256"]
    split_manifest_hash = sha256_file(manifest_path)
    if preregistration.get("schema_version") != "pol2-v6-wp9-holdout-preregistration-v1":
        raise HoldoutGateError("pre-registration schema version is invalid")
    if preregistration.get("dataset_id") != manifest.get("dataset_id"):
        raise HoldoutGateError("pre-registration dataset_id mismatch")
    if preregistration.get("dataset_kind") != manifest.get("dataset_kind"):
        raise HoldoutGateError("pre-registration dataset_kind mismatch")
    if preregistration.get("release_eligible") is not manifest.get("release_eligible"):
        raise HoldoutGateError("pre-registration release_eligible mismatch")
    if preregistration.get("status") != "sealed_ready_for_once":
        raise HoldoutGateError("pre-registration is not sealed_ready_for_once")
    if preregistration.get("dataset_hash") != dataset_hash:
        raise HoldoutGateError("pre-registration dataset hash mismatch")
    if preregistration.get("split_manifest_sha256") != split_manifest_hash:
        raise HoldoutGateError("pre-registration split manifest hash mismatch")
    if preregistration.get("holdout_sha256") != holdout_hash:
        raise HoldoutGateError("pre-registration holdout hash mismatch")
    if preregistration.get("holdout_rows") != len(rows_by_split["holdout"]):
        raise HoldoutGateError("pre-registration holdout row count mismatch")
    if preregistration.get("model_contract") != MODEL_CONTRACT:
        raise HoldoutGateError("pre-registered model contract mismatch")
    if manifest.get("release_eligible") is True:
        try:
            current_scorer_contract = validate_scorer_contract(
                ROOT,
                manifest.get("scorer_contract"),
                label="split manifest scorer contract",
            )
        except ReleaseEvidenceError as exc:
            raise HoldoutGateError(
                f"release scorer stack validation failed: {exc}"
            ) from None
        if preregistration.get("scorer_contract") != current_scorer_contract:
            raise HoldoutGateError(
                "pre-registered scorer contract does not match the "
                "complete scorer stack"
            )
    if preregistration.get("semantic_matrix_digest") != matrix["semantic_digest"]:
        raise HoldoutGateError("pre-registered semantic matrix digest mismatch")
    if preregistration.get("holdout_consumed") is not False:
        raise HoldoutGateError("pre-registration does not seal holdout_consumed=false")
    if preregistration.get("model_called") is not False:
        raise HoldoutGateError("pre-registration does not prove model_called=false")
    if not isinstance(preregistration.get("authorized_for_consumption"), bool):
        raise HoldoutGateError(
            "pre-registration authorized_for_consumption must be boolean"
        )

    if consumption.get("schema_version") != "pol2-v6-holdout-consumption-v1":
        raise HoldoutGateError("consumption receipt schema version is invalid")
    if consumption.get("dataset_id") != manifest.get("dataset_id"):
        raise HoldoutGateError("consumption dataset_id mismatch")
    if consumption.get("consumed") is not False:
        raise HoldoutGateError("holdout is already consumed; a second run is forbidden")
    if consumption.get("status") != "sealed_unconsumed":
        raise HoldoutGateError("consumption status is not sealed_unconsumed")
    if consumption.get("dataset_hash") != dataset_hash:
        raise HoldoutGateError("consumption dataset hash mismatch")
    if consumption.get("holdout_sha256") != holdout_hash:
        raise HoldoutGateError("consumption holdout hash mismatch")
    if consumption.get("rows") != len(rows_by_split["holdout"]):
        raise HoldoutGateError("consumption row count mismatch")
    if consumption.get("model_called") is not False:
        raise HoldoutGateError("unconsumed receipt must record model_called=false")

    return {
        "data_dir": str(data_dir),
        "dataset_id": manifest.get("dataset_id"),
        "dataset_kind": manifest.get("dataset_kind"),
        "release_eligible": manifest.get("release_eligible") is True,
        "manifest_status": manifest.get("status"),
        "dataset_hash": dataset_hash,
        "holdout_sha256": holdout_hash,
        "split_manifest_sha256": split_manifest_hash,
        "split_counts": dict(split_counts),
        "semantic_matrix_digest": matrix["semantic_digest"],
        "holdout_consumed": False,
        "model_called": False,
        "preflight_status": "ready_for_dry_run_or_authorized_once",
    }


def _acquire_lock(data_dir: Path) -> Path:
    lock_path = data_dir / LOCK_NAME
    try:
        descriptor = os.open(
            lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600
        )
    except FileExistsError:
        raise HoldoutGateError(
            f"holdout run lock already exists; manual review required: {lock_path}"
        ) from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(
            json.dumps({"pid": os.getpid(), "created_at": _utc_now()}, sort_keys=True)
            + "\n"
        )
        handle.flush()
        os.fsync(handle.fileno())
    return lock_path


def _claim_registry_entry(registry_dir: Path, dataset_hash: str) -> Path:
    registry_dir.mkdir(parents=True, exist_ok=True)
    path = registry_dir / f"{dataset_hash}.json"
    try:
        descriptor = os.open(
            path,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL,
            0o600,
        )
    except FileExistsError:
        raise HoldoutGateError(
            f"holdout dataset was already consumed: {dataset_hash}"
        ) from None
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "dataset_hash": dataset_hash,
                    "claimed_at": _utc_now(),
                    "pid": os.getpid(),
                },
                sort_keys=True,
            )
            + "\n"
        )
        handle.flush()
        os.fsync(handle.fileno())
    return path


def _consume(
    data_dir: Path,
    *,
    preflight: Mapping[str, Any],
    candidate_id: str,
) -> dict[str, Any]:
    path = data_dir / "holdout_consumption.json"
    receipt = {
        "schema_version": "pol2-v6-holdout-consumption-v1",
        "dataset_id": preflight["dataset_id"],
        "status": "consumed",
        "consumed": True,
        "model_called": True,
        "dataset_hash": preflight["dataset_hash"],
        "holdout_sha256": preflight["holdout_sha256"],
        "rows": preflight["split_counts"]["holdout"],
        "candidate_id": candidate_id,
        "consumed_at": _utc_now(),
        "preflight_fingerprint": _canonical_hash(dict(preflight)),
        "receipt_fingerprint": None,
    }
    receipt["receipt_fingerprint"] = _canonical_hash(
        {key: value for key, value in receipt.items() if key != "receipt_fingerprint"}
    )
    _atomic_write_json(path, receipt)
    return receipt


def _build_command(
    *,
    data_dir: Path,
    output_dir: Path,
) -> list[str]:
    concurrency = os.environ.get("POL2_HOLDOUT_CASE_CONCURRENCY", "3").strip()
    if not concurrency.isdigit() or int(concurrency) < 1:
        raise HoldoutGateError("POL2_HOLDOUT_CASE_CONCURRENCY must be a positive integer")
    return [
        sys.executable,
        str(DEFAULT_RUNNER),
        "--cases",
        str((data_dir / "holdout.jsonl").resolve()),
        "--profile",
        "deepseek-opencodex",
        "--require-fresh",
        "--case-concurrency",
        concurrency,
        "--output-dir",
        str(output_dir.resolve()),
    ]


def _summary_paths(output_dir: Path) -> set[Path]:
    if not output_dir.is_dir():
        return set()
    return {path.resolve() for path in output_dir.glob("*/summary.json") if path.is_file()}


def _validate_new_summary(
    *,
    output_dir: Path,
    previous: set[Path],
    expected_cases_path: Path,
) -> tuple[Path, dict[str, Any]]:
    try:
        expected_case_ids = read_holdout_case_ids(expected_cases_path)
    except ReleaseEvidenceError as exc:
        raise HoldoutGateError(f"cannot read sealed holdout case IDs: {exc}") from None
    candidates = sorted(_summary_paths(output_dir) - previous)
    if len(candidates) != 1:
        raise HoldoutGateError(
            f"holdout runner must create exactly one new summary; found {len(candidates)}"
        )
    path = candidates[0]
    payload = _read_json(path, "fresh batch summary")
    required_errors: list[str] = []
    if payload.get("summary_fingerprint") != _canonical_hash(
        {key: value for key, value in payload.items() if key != "summary_fingerprint"}
    ):
        required_errors.append("summary_fingerprint is invalid")
    if payload.get("strict_pass") is not True:
        required_errors.append("strict_pass is not true")
    if payload.get("fast_mode") is True:
        required_errors.append("fast-mode batches cannot prove production acceptance")
    if payload.get("production_gate_pass") is False:
        required_errors.append("production_gate_pass is false")
    if payload.get("model_contract_ok") is not True:
        required_errors.append("model_contract_ok is not true")
    if payload.get("runtime_contract_stable") is not True:
        required_errors.append("runtime_contract_stable is not true")
    source_bindings = payload.get("source_bindings")
    if not isinstance(source_bindings, Mapping):
        required_errors.append("source_bindings is missing")
    else:
        runtime_contract = source_bindings.get("runtime_contract")
        if not isinstance(runtime_contract, Mapping):
            required_errors.append("runtime_contract is missing")
        else:
            try:
                current_scorer_contract = collect_scorer_contract(ROOT)
            except ReleaseEvidenceError as exc:
                required_errors.append(f"scorer stack cannot be recomputed: {exc}")
            else:
                for key in RUNTIME_CONTRACT_KEYS:
                    component = RUNTIME_SCORER_COMPONENT_KEYS[key]
                    if runtime_contract.get(key) != current_scorer_contract[
                        "components"
                    ][component]:
                        required_errors.append(
                            f"runtime_contract.{key} does not match the scorer stack"
                        )
        if source_bindings.get("runner_sha256") != sha256_file(DEFAULT_RUNNER):
            required_errors.append("runner_sha256 does not match the frozen runner")
        model_profile = ROOT / "config/model_profiles.yaml"
        if source_bindings.get("profile_config_sha256") != sha256_file(model_profile):
            required_errors.append(
                "profile_config_sha256 does not match the frozen model profile"
            )
        if source_bindings.get("case_file") != str(expected_cases_path.resolve()):
            required_errors.append("case_file does not match the sealed holdout")
        if source_bindings.get("case_file_sha256") != sha256_file(expected_cases_path):
            required_errors.append("case_file_sha256 does not match the sealed holdout")
    freshness = payload.get("freshness")
    required_errors.extend(holdout_freshness_errors(freshness))
    attempts = payload.get("actual_model_attempts")
    if not isinstance(attempts, int) or attempts <= 0:
        required_errors.append("actual_model_attempts is not positive")
    total = payload.get("total")
    if not isinstance(total, int) or isinstance(total, bool) or total <= 0:
        required_errors.append("total is not positive")
    elif total != len(expected_case_ids):
        required_errors.append(
            "total does not match the sealed holdout case count"
        )
    if payload.get("total") != payload.get("status_success"):
        required_errors.append("not every holdout case succeeded")
    if payload.get("total") != payload.get("signal_match"):
        required_errors.append("not every holdout signal matched")
    cases = payload.get("cases")
    if not isinstance(cases, list) or len(cases) != payload.get("total"):
        required_errors.append("holdout case list is incomplete")
    else:
        summary_case_ids: list[str] = []
        for case in cases:
            if not isinstance(case, Mapping):
                required_errors.append("holdout case entry is invalid")
                continue
            if (
                case.get("status") != "success"
                or case.get("match") is not True
                or case.get("proof_replay_ok") is not True
                or case.get("proof_issue_count") != 0
                or case.get("future_reference_count") != 0
                or case.get("error_code") is not None
            ):
                required_errors.append(
                    f"holdout case failed proof checks: {case.get('case_id')}"
                )
            case_id = case.get("case_id")
            summary_case_ids.append(str(case_id or ""))
            required_errors.extend(holdout_case_model_audit_errors(case))
        if len(summary_case_ids) != len(set(summary_case_ids)):
            required_errors.append("holdout case IDs are not unique")
        if set(summary_case_ids) != set(expected_case_ids):
            required_errors.append(
                "holdout case IDs do not match the sealed holdout"
            )
        for case in cases:
            if not isinstance(case, Mapping):
                continue
            required_errors.extend(
                holdout_case_artifact_errors(case, artifact_dir=path.parent)
            )
    if required_errors:
        raise HoldoutGateError(
            "fresh holdout summary rejected: " + "; ".join(required_errors)
        )
    return path, payload


def run_once(
    *,
    data_dir: Path = DEFAULT_DATA_DIR,
    dry_run: bool = True,
    authorize_consume: bool = False,
    allow_synthetic: bool = False,
    candidate_id: str | None = None,
    preflight_out: Path | None = None,
    run_manifest: Path | None = None,
    output_dir: Path | None = None,
    registry_dir: Path | None = None,
    execute: Callable[[list[str]], int] | None = None,
) -> dict[str, Any]:
    data_dir = data_dir.resolve()
    validated = validate_package(data_dir)
    preflight = {
        "schema_version": "pol2-v6-wp9-holdout-preflight-v1",
        "read_at": _utc_now(),
        **validated,
        "dry_run": dry_run,
        "candidate_id": candidate_id,
    }
    if preflight_out is not None:
        _atomic_write_json(preflight_out.resolve(), preflight)
    if dry_run:
        return {
            **preflight,
            "status": "dry_run_ready",
            "consumption_changed": False,
            "lock_created": False,
            "model_called": False,
        }

    if not authorize_consume:
        raise HoldoutGateError("live consumption requires --authorize-once")
    if not candidate_id:
        raise HoldoutGateError("live consumption requires --candidate-id")
    if execute is not None and not allow_synthetic:
        raise HoldoutGateError(
            "custom execute callbacks are restricted to synthetic rehearsals"
        )
    if not validated["release_eligible"] and not allow_synthetic:
        raise HoldoutGateError(
            "synthetic package needs --allow-synthetic for a consumption rehearsal"
        )
    if validated["release_eligible"]:
        preregistration = _read_json(
            data_dir / "pre_registration.json", "pre-registration"
        )
        if preregistration.get("authorized_for_consumption") is not True:
            raise HoldoutGateError(
                "release holdout is not authorized in pre-registration"
            )
    if run_manifest is None:
        raise HoldoutGateError("live consumption requires a run manifest path")
    if output_dir is None:
        raise HoldoutGateError("live consumption requires an output directory")

    runs_before = _summary_paths(output_dir)
    registry_claim = _claim_registry_entry(
        (registry_dir or DEFAULT_REGISTRY_DIR).resolve(),
        validated["dataset_hash"],
    )
    lock_path = _acquire_lock(data_dir)
    command = _build_command(
        data_dir=data_dir,
        output_dir=output_dir,
    )
    scorer_contract_before = collect_scorer_contract(ROOT)
    receipt = _consume(data_dir, preflight=preflight, candidate_id=candidate_id)
    started = {
        "schema_version": "pol2-v6-wp9-holdout-run-manifest-v1",
        "status": "started",
        "candidate_id": candidate_id,
        "started_at": _utc_now(),
        "data_dir": str(data_dir),
        "lock_path": str(lock_path),
        "receipt_fingerprint": receipt["receipt_fingerprint"],
        "dataset_hash": validated["dataset_hash"],
        "holdout_sha256": validated["holdout_sha256"],
        "semantic_matrix_digest": validated["semantic_matrix_digest"],
        "command": command,
        "registry_claim": str(registry_claim),
        "runner_sha256": sha256_file(DEFAULT_RUNNER),
        "model_profile_sha256": sha256_file(ROOT / "config/model_profiles.yaml"),
        "scorer_contract": scorer_contract_before,
    }
    _atomic_write_json(run_manifest.resolve(), started)
    runner = execute or (
        lambda args: subprocess.run(args, cwd=ROOT, check=False).returncode
    )
    try:
        exit_code = int(runner(command))
    except Exception as exc:
        failed = {
            **started,
            "status": "failed",
            "finished_at": _utc_now(),
            "exit_code": None,
            "error": f"{type(exc).__name__}: {exc}",
            "holdout_consumed": True,
        }
        _atomic_write_json(run_manifest.resolve(), failed)
        raise HoldoutGateError("holdout run failed after irreversible consumption") from exc
    hash_after_run = sha256_file(data_dir / "holdout.jsonl")
    hash_changed = hash_after_run != validated["holdout_sha256"]
    runner_changed = sha256_file(DEFAULT_RUNNER) != started["runner_sha256"]
    profile_changed = (
        sha256_file(ROOT / "config/model_profiles.yaml")
        != started["model_profile_sha256"]
    )
    scorer_contract_error = None
    try:
        scorer_contract_changed = (
            collect_scorer_contract(ROOT) != scorer_contract_before
        )
    except ReleaseEvidenceError as exc:
        scorer_contract_changed = True
        scorer_contract_error = str(exc)
    summary_path = None
    summary_payload = None
    validation_error = None
    if (
        exit_code == 0
        and not hash_changed
        and not runner_changed
        and not profile_changed
        and not scorer_contract_changed
    ):
        try:
            summary_path, summary_payload = _validate_new_summary(
                output_dir=output_dir.resolve(),
                previous=runs_before,
                expected_cases_path=(data_dir / "holdout.jsonl").resolve(),
            )
        except HoldoutGateError as exc:
            validation_error = str(exc)
    completed = (
        exit_code == 0
        and not hash_changed
        and not runner_changed
        and not profile_changed
        and not scorer_contract_changed
        and summary_path is not None
        and summary_payload is not None
    )
    finished = {
        **started,
        "status": "completed" if completed else "failed",
        "finished_at": _utc_now(),
        "exit_code": exit_code,
        "holdout_hash_after_run": hash_after_run,
        "holdout_hash_changed": hash_changed,
        "runner_changed": runner_changed,
        "model_profile_changed": profile_changed,
        "scorer_contract_changed": scorer_contract_changed,
        "scorer_contract_error": scorer_contract_error,
        "fresh_summary_path": str(summary_path) if summary_path else None,
        "fresh_summary_fingerprint": (
            summary_payload.get("summary_fingerprint")
            if summary_payload is not None
            else None
        ),
        "fresh_summary_error": validation_error,
        "holdout_consumed": True,
    }
    _atomic_write_json(run_manifest.resolve(), finished)
    return finished


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--consume", action="store_true")
    parser.add_argument("--authorize-once", action="store_true")
    parser.add_argument("--allow-synthetic", action="store_true")
    parser.add_argument("--candidate-id")
    parser.add_argument("--preflight-out", type=Path)
    parser.add_argument("--run-manifest", type=Path)
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--registry-dir", type=Path)
    args = parser.parse_args()
    if not args.dry_run and not args.consume:
        parser.error("choose --dry-run or --consume")
    try:
        result = run_once(
            data_dir=args.data_dir,
            dry_run=args.dry_run,
            authorize_consume=args.authorize_once,
            allow_synthetic=args.allow_synthetic,
            candidate_id=args.candidate_id,
            preflight_out=args.preflight_out,
            run_manifest=args.run_manifest,
            output_dir=args.output_dir,
            registry_dir=args.registry_dir,
        )
    except HoldoutGateError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
        raise SystemExit(1) from None
    print(json.dumps({"ok": True, **result}, ensure_ascii=False))
    if result.get("status") == "failed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
