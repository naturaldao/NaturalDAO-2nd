from __future__ import annotations

import copy
import hashlib
import json
from functools import lru_cache
from pathlib import Path

import jsonschema
import pytest
import yaml

from pol2_ir.v6.contracts import RuntimeCoverage, load_status_mapping
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_engine import evaluate_table_scopes
from pol2_ir.v6.feature_manifest import load_feature_bundle
from scripts.build_wp9_semantic_matrix import build_matrix
from tests.test_v6_feature_engine import _context
from tests.test_v6_projection_runtime import _snapshot


ROOT = Path(__file__).resolve().parents[1]
MATRIX_PATH = ROOT / "fixtures/v6/semantic_matrix/active_atoms_v1.yaml"
SCHEMA_PATH = ROOT / "fixtures/v6/semantic_matrix/schema.json"


def _canonical_hash(payload) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _semantic_payload(payload: dict) -> dict:
    return {
        "schema_version": payload["schema_version"],
        "atoms": payload["atoms"],
    }


@lru_cache(maxsize=1)
def _matrix() -> dict:
    payload = yaml.safe_load(MATRIX_PATH.read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


@lru_cache(maxsize=1)
def _bundle():
    return load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
    )


def _cases():
    return [
        (atom["feature_id"], case)
        for atom in _matrix()["atoms"]
        for case in atom["cases"]
    ]


def test_semantic_matrix_schema_and_active_atom_coverage() -> None:
    payload = _matrix()
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    jsonschema.validate(payload, schema)

    manifests = {
        item.feature_id: item for item in _bundle().manifests
    }
    tables = {
        item.feature_id: item for item in _bundle().decision_tables
    }
    active = {
        feature_id
        for feature_id, manifest in manifests.items()
        if manifest.implementation_status == "verified"
    }
    matrix_features = {atom["feature_id"] for atom in payload["atoms"]}
    assert len(active) == 36
    assert matrix_features == active
    assert sum(len(atom["cases"]) for atom in payload["atoms"]) == 108

    expected_states = {"present", "not_present", "unknown"}
    for atom in payload["atoms"]:
        manifest = manifests[atom["feature_id"]]
        table = tables[atom["feature_id"]]
        assert atom["decision_table_id"] == table.decision_table_id
        assert atom["scope_kind"] == str(manifest.evaluation_scope_kind)
        assert atom["definition_sha256"] == hashlib.sha256(
            manifest.definition.encode("utf-8")
        ).hexdigest()
        kinds = {case["scenario_kind"] for case in atom["cases"]}
        assert "primary_semantics" in kinds
        assert "missing_evidence" in kinds
        assert kinds.intersection({"counterexample", "counterexample_conflict"})
        assert {
            case["expected"]["feature_state"] for case in atom["cases"]
        }.issubset(expected_states)


def test_semantic_matrix_provenance_is_explicit_and_time_invariant() -> None:
    payload = _matrix()
    provenance = payload["provenance"]
    assert provenance["review_status"] == "engineering_reviewed"
    assert provenance["domain_owner_review"] == "pending"
    assert "Codex" in provenance["reviewed_by"]
    assert provenance["time_dependency"] == "metadata_only"
    assert provenance["existing_row_fixtures_used"] is False
    assert provenance["existing_row_fixtures_used_as_expected_gold"] is False

    raw = MATRIX_PATH.read_text(encoding="utf-8")
    assert "fixtures/v6/feature_fixtures" not in raw
    assert "true_facts:" not in raw

    mutated = copy.deepcopy(payload)
    mutated["provenance"]["generated_at"] = "2099-01-01T00:00:00Z"
    mutated["provenance"]["reviewed_at"] = "2099-01-02T00:00:00Z"
    digest = _canonical_hash(_semantic_payload(payload))
    assert payload["semantic_digest"] == digest
    assert _canonical_hash(_semantic_payload(mutated)) == digest


def test_semantic_matrix_is_full_state_and_matches_builder_check() -> None:
    payload = _matrix()
    generated = build_matrix()
    assert _semantic_payload(payload) == _semantic_payload(generated)
    assert payload["semantic_digest"] == generated["semantic_digest"]

    tables = {
        item.feature_id: item for item in _bundle().decision_tables
    }
    for atom in payload["atoms"]:
        table = tables[atom["feature_id"]]
        universe: set[str] = set()

        def collect(expression) -> None:
            if expression.fact:
                universe.add(expression.fact)
            for argument in expression.args:
                collect(argument)

        for row in table.rows:
            collect(row.when)
        for case in atom["cases"]:
            facts = case["facts"]
            assert set(facts) == universe
            assert all(
                value == "unknown" or isinstance(value, (bool, int))
                for value in facts.values()
            )
            fingerprint_payload = {
                key: value for key, value in case.items() if key != "case_fingerprint"
            }
            assert case["case_fingerprint"] == _canonical_hash(fingerprint_payload)


@pytest.mark.parametrize(
    ("feature_id", "case"),
    _cases(),
    ids=[f"{feature_id}:{case['fixture_id']}" for feature_id, case in _cases()],
)
def test_semantic_matrix_case_matches_gold(feature_id: str, case: dict) -> None:
    bundle = _bundle()
    manifest = next(
        item for item in bundle.manifests if item.feature_id == feature_id
    )
    table = next(
        item for item in bundle.decision_tables if item.feature_id == feature_id
    )
    context = _context(
        kind=str(manifest.evaluation_scope_kind),
        scope_id=case["fixture_id"],
        facts=case["facts"],
    )
    result = evaluate_table_scopes(
        snapshot=_snapshot(),
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id=f"wp9-semantic-{case['fixture_id']}",
    )[0]
    assert result.outcome.table_outcome == case["expected"]["table_outcome"]
    assert result.outcome.feature_state == case["expected"]["feature_state"]
    assert result.outcome.review_required is case["expected"]["review_required"]
    assert result.outcome.runtime_coverage == RuntimeCoverage(
        case["expected"]["runtime_coverage"]
    )
