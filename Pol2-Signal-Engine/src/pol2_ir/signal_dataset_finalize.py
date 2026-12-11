"""Finalize a signal dataset only after its independent blind audit passes."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable

from .io import canonical_json, sha256_file
from .signal_dataset_audit import SPLITS, audit_signal_dataset


FINALIZATION_SCHEMA = "pol2-signal-finalization-v1"
PROVENANCE_SCHEMA = "pol2-signal-blind-provenance-v1"


class SignalDatasetFinalizeError(ValueError):
    pass


def finalize_signal_dataset(
    data_dir: Path,
    *,
    blind_dir: Path | None = None,
    request_builder: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    data_dir = data_dir.resolve()
    blind_dir = (blind_dir or data_dir / "blind").resolve()
    report = audit_signal_dataset(
        data_dir,
        blind_dir=blind_dir,
        request_builder=request_builder,
        validate_derivations=True,
    )
    if report.get("ok") is not True or report.get("independent_dataset_eligible") is not True:
        raise SignalDatasetFinalizeError(
            "blind audit must pass before dataset finalization: "
            + canonical_json(report.get("issues", []))
        )

    provenance_path = blind_dir / "review_provenance.json"
    if not provenance_path.is_file():
        raise SignalDatasetFinalizeError("blind review provenance is missing")
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    if not isinstance(provenance, dict) or provenance.get("schema_version") != PROVENANCE_SCHEMA:
        raise SignalDatasetFinalizeError("blind review provenance schema mismatch")
    if provenance.get("expected_labels_hidden") is not True:
        raise SignalDatasetFinalizeError("blind review provenance does not confirm label isolation")
    if provenance.get("review_contexts_are_separate_runs") is not True:
        raise SignalDatasetFinalizeError("blind review provenance does not confirm separate runs")
    protocol_file = provenance.get("protocol_file")
    if not isinstance(protocol_file, str):
        raise SignalDatasetFinalizeError("blind review protocol file is missing")
    protocol_path = (blind_dir / protocol_file).resolve()
    if not protocol_path.is_relative_to(blind_dir) or not protocol_path.is_file():
        raise SignalDatasetFinalizeError("blind review protocol file is invalid")
    if provenance.get("protocol_sha256") != sha256_file(protocol_path):
        raise SignalDatasetFinalizeError("blind review protocol hash mismatch")
    split_provenance = provenance.get("splits")
    if not isinstance(split_provenance, dict) or set(split_provenance) != set(SPLITS):
        raise SignalDatasetFinalizeError("blind review provenance split coverage mismatch")
    for split in SPLITS:
        split_payload = split_provenance[split]
        if not isinstance(split_payload, dict):
            raise SignalDatasetFinalizeError(f"blind review provenance is invalid for {split}")
        if split_payload.get("dataset_file_sha256") != sha256_file(data_dir / f"{split}.jsonl"):
            raise SignalDatasetFinalizeError(f"blind provenance dataset hash mismatch for {split}")
        input_file = split_payload.get("input_file")
        input_path = (blind_dir / str(input_file)).resolve() if isinstance(input_file, str) else None
        if input_path is None or not input_path.is_relative_to(blind_dir) or not input_path.is_file():
            raise SignalDatasetFinalizeError(f"blind provenance input is invalid for {split}")
        if split_payload.get("input_sha256") != sha256_file(input_path):
            raise SignalDatasetFinalizeError(f"blind provenance input hash mismatch for {split}")
        reviewers = split_payload.get("reviewers")
        if not isinstance(reviewers, list) or len(reviewers) != 3:
            raise SignalDatasetFinalizeError(f"blind provenance requires three reviewers for {split}")
        run_ids = {
            item.get("reviewer_run_id")
            for item in reviewers
            if isinstance(item, dict) and isinstance(item.get("reviewer_run_id"), str)
        }
        review_hashes = set()
        for reviewer in reviewers:
            if not isinstance(reviewer, dict):
                raise SignalDatasetFinalizeError(f"blind reviewer entry is invalid for {split}")
            review_file = reviewer.get("review_file")
            review_path = (blind_dir / str(review_file)).resolve() if isinstance(review_file, str) else None
            if review_path is None or not review_path.is_relative_to(blind_dir) or not review_path.is_file():
                raise SignalDatasetFinalizeError(f"blind review file is invalid for {split}")
            digest = sha256_file(review_path)
            if reviewer.get("sha256") != digest:
                raise SignalDatasetFinalizeError(f"blind review hash mismatch for {split}")
            review_hashes.add(digest)
        if len(run_ids) != 3 or len(review_hashes) != 3:
            raise SignalDatasetFinalizeError(f"blind reviewers are not independent for {split}")

    manifest_path = data_dir / "split_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict):
        raise SignalDatasetFinalizeError("split manifest root must be an object")
    blind_manifests = {
        split: {
            "path": f"blind/{split}_manifest.json",
            "sha256": sha256_file(blind_dir / f"{split}_manifest.json"),
        }
        for split in SPLITS
    }
    manifest["blind_adjudication_status"] = "complete"
    manifest["independent_dataset_eligible"] = True
    manifest["finalization"] = {
        "schema": FINALIZATION_SCHEMA,
        "audit_ok": True,
        "blind_manifests": blind_manifests,
        "review_provenance": {
            "path": "blind/review_provenance.json",
            "sha256": sha256_file(provenance_path),
        },
    }

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=".split_manifest.json.",
        suffix=".tmp",
        dir=data_dir,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, manifest_path)
    finally:
        temporary.unlink(missing_ok=True)

    final_report = audit_signal_dataset(
        data_dir,
        blind_dir=blind_dir,
        request_builder=request_builder,
        validate_derivations=True,
    )
    if final_report.get("ok") is not True:
        raise SignalDatasetFinalizeError("finalized dataset failed its post-write audit")
    return {
        "ok": True,
        "schema": FINALIZATION_SCHEMA,
        "data_dir": str(data_dir),
        "manifest_sha256": sha256_file(manifest_path),
        "blind_manifests": blind_manifests,
        "review_provenance_sha256": sha256_file(provenance_path),
        "audit": final_report,
    }
