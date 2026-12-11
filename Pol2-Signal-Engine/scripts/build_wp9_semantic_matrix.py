#!/usr/bin/env python3
"""Validate and freeze the engineering-authored WP9 semantic matrix.

The YAML is the semantic source. This command never derives cases from decision
rows or existing row fixtures. It only validates active-atom coverage, refreshes
case/digest hashes after a reviewed edit, and keeps provenance timestamps out of
the semantic fingerprint.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from pol2_ir.v6.feature_manifest import load_feature_bundle


ROOT = Path(__file__).resolve().parents[1]
MATRIX_PATH = ROOT / "fixtures/v6/semantic_matrix/active_atoms_v1.yaml"
GENERATED_AT = "2026-12-05T00:00:00Z"
REVIEWED_AT = "2026-12-05T00:10:00Z"


def _canonical_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _semantic_payload(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": payload["schema_version"],
        "atoms": payload["atoms"],
    }


def build_matrix() -> dict[str, Any]:
    payload = yaml.safe_load(MATRIX_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("semantic matrix root must be an object")

    bundle = load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
    )
    manifests = {
        item.feature_id: item
        for item in bundle.manifests
        if item.implementation_status == "verified"
    }
    atoms = payload.get("atoms")
    if not isinstance(atoms, list):
        raise ValueError("semantic matrix atoms must be an array")
    if len(atoms) != len(manifests):
        raise ValueError(
            f"expected {len(manifests)} active atoms, found {len(atoms)}"
        )
    feature_ids = [atom.get("feature_id") for atom in atoms]
    if len(feature_ids) != len(set(feature_ids)) or set(feature_ids) != set(manifests):
        raise ValueError("semantic matrix feature IDs do not match active manifests")

    frozen = copy.deepcopy(payload)
    frozen["provenance"] = {
        "record_id": "PROV-WP9-ACTIVE-ATOM-MATRIX-V1",
        "source": (
            "WP9 engineering-authored explicit full fact states; atom definitions; "
            "no row-fixture derivation"
        ),
        "author": "Codex WP9",
        "generated_by": "scripts/build_wp9_semantic_matrix.py (freeze only)",
        "generated_at": GENERATED_AT,
        "reviewed_by": "Codex engineering review",
        "reviewed_at": REVIEWED_AT,
        "review_status": "engineering_reviewed",
        "domain_owner_review": "pending",
        "time_dependency": "metadata_only",
        "existing_row_fixtures_used": False,
        "existing_row_fixtures_used_as_expected_gold": False,
        "regeneration_policy": "validate_and_refresh_hashes_only",
    }
    for atom in frozen["atoms"]:
        manifest = manifests[atom["feature_id"]]
        atom["definition"] = manifest.definition
        atom["definition_sha256"] = hashlib.sha256(
            manifest.definition.encode("utf-8")
        ).hexdigest()
        atom["provenance_ref"] = frozen["provenance"]["record_id"]
        for case in atom["cases"]:
            case.pop("case_fingerprint", None)
            case["case_fingerprint"] = _canonical_hash(case)
    frozen["semantic_digest"] = _canonical_hash(_semantic_payload(frozen))
    return frozen


def _dump(payload: dict[str, Any]) -> str:
    return yaml.safe_dump(
        payload,
        allow_unicode=True,
        sort_keys=False,
        width=1000,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.write == args.check:
        parser.error("choose exactly one of --write or --check")

    payload = build_matrix()
    rendered = _dump(payload)
    if args.write:
        MATRIX_PATH.write_text(rendered, encoding="utf-8")
        print(f"wrote {MATRIX_PATH.relative_to(ROOT)}")
        return
    if not MATRIX_PATH.is_file():
        raise SystemExit(f"matrix is missing: {MATRIX_PATH.relative_to(ROOT)}")
    if MATRIX_PATH.read_text(encoding="utf-8") != rendered:
        raise SystemExit("semantic matrix hashes or provenance drift; review and run --write")
    print(f"verified {MATRIX_PATH.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
