from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from pol2_ir.v6.decision_expression import TruthValue, evaluate_expression
from pol2_ir.v6.feature_contract import load_all_rule_groups
from pol2_ir.v6.feature_manifest import (
    MANIFEST_DIR,
    TABLE_DIR,
    load_decision_table,
    load_feature_manifest,
    load_feature_bundle,
    load_principle_ledger,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_SCHEMA = ROOT / "rules/schemas/v6/feature_fixture.schema.json"
LEDGER_PATH = ROOT / "rules/v6/registry/principle_ledger.yaml"
SPECIAL_FEATURES = {
    "ATOM-HONESTY",
    "ATOM-HARM-OCCURRED",
    "ATOM-VIOLENT-HARM",
    "ATOM-UNAUTHORIZED-ACCESS",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _fact_paths(expression: Any) -> set[str]:
    result = {expression.fact} if expression.fact else set()
    for argument in expression.args:
        result.update(_fact_paths(argument))
    return result


def _count_thresholds(table: Any) -> dict[str, int]:
    thresholds: dict[str, int] = {}

    def collect(expression: Any) -> None:
        if (
            str(expression.op) in {"count_ge", "count_eq"}
            and expression.fact is not None
            and expression.threshold is not None
        ):
            thresholds[expression.fact] = expression.threshold
        for argument in expression.args:
            collect(argument)

    for row in table.rows:
        collect(row.when)
    return thresholds


def _minimal_true_facts(expression: Any) -> set[str]:
    op = str(expression.op)
    if op in {"exists", "count_ge", "count_eq"}:
        return {expression.fact} if expression.fact else set()
    if op == "absent":
        return set()
    if op == "not" and len(expression.args) == 1:
        child = expression.args[0]
        if str(child.op) == "exists" and child.fact:
            return set()
        if str(child.op) == "absent" and child.fact:
            return {child.fact}
        return set()
    if op == "and":
        result: set[str] = set()
        for argument in expression.args:
            result.update(_minimal_true_facts(argument))
        return result
    if op == "or":
        for argument in expression.args:
            candidate = _minimal_true_facts(argument)
            if candidate:
                return candidate
    return set()


def validate() -> dict[str, Any]:
    bundle = load_feature_bundle()
    manifests = {manifest.feature_id: manifest for manifest in bundle.manifests}
    tables = {table.feature_id: table for table in bundle.decision_tables}
    groups = {
        document.feature_id: document
        for document in load_all_rule_groups()
    }
    ledger = load_principle_ledger(LEDGER_PATH)
    principles = {entry.principle_id: entry for entry in ledger.entries}
    fixture_schema = yaml.safe_load(FIXTURE_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(fixture_schema)
    validated_rows = 0
    verified_gates = 0
    verified_exclusions = 0
    for manifest in bundle.manifests:
        principle = principles[f"PC-{manifest.feature_id}-V1"]
        table = tables[manifest.feature_id]
        document = groups[manifest.feature_id]
        fixture_paths = {
            ref.split("#", 1)[0] for ref in manifest.fixture_ids
        }
        if len(fixture_paths) != 1:
            raise ValueError(f"fixture path is not unique for {manifest.feature_id}")
        fixture_path = ROOT / fixture_paths.pop()
        fixture_payload = yaml.safe_load(fixture_path.read_text(encoding="utf-8"))
        if (
            fixture_payload.get("schema_version")
            == "pol2-v6-feature-row-fixture-v1"
        ):
            jsonschema.validate(fixture_payload, fixture_schema)
        elif manifest.feature_id not in SPECIAL_FEATURES:
            raise ValueError(
                f"unsupported fixture schema for {manifest.feature_id}"
            )
        fact_universe = {
            path
            for row in table.rows
            for path in _fact_paths(row.when)
            if path is not None
        }
        count_thresholds = _count_thresholds(table)
        fixtures = {
            fixture["row_id"]: fixture
            for fixture in fixture_payload["fixtures"]
        }
        if set(fixtures) != {row.row_id for row in table.rows}:
            raise ValueError(f"fixture rows do not close for {manifest.feature_id}")
        if {row.row_id for row in table.rows} != {
            row_id for group in document.rule_groups for row_id in group.row_ids
        }:
            raise ValueError(f"rule group rows do not close for {manifest.feature_id}")
        for row in table.rows:
            if not row.rule_group_ids:
                raise ValueError(f"row has no rule group: {row.row_id}")
            if row.row_type == "C" and not row.result.conflict_code:
                raise ValueError(f"conflict row has no conflict_code: {row.row_id}")
            fixture = fixtures[row.row_id]
            facts = {
                path: 0 if path in count_thresholds else False
                for path in fact_universe
            }
            fixture_input = fixture.get("input") or {}
            true_facts = list(fixture_input.get("true_facts") or ())
            if not fixture_input:
                true_facts = sorted(_minimal_true_facts(row.when))
            for path in true_facts:
                if path not in fact_universe:
                    raise ValueError(
                        f"fixture fact is absent from row expression: {row.row_id}:{path}"
                    )
                facts[path] = count_thresholds.get(path, True)
            expected_payload = fixture.get("expected") or {}
            for path in expected_payload.get("required_fact_paths") or ():
                if path not in fact_universe:
                    raise ValueError(
                        f"required fixture fact is absent from row expression: {row.row_id}:{path}"
                    )
            if str(row.row_type) == "C":
                matched_states = {
                    str(candidate.result.table_outcome)
                    for candidate in table.rows
                    if str(candidate.row_type) != "C"
                    and evaluate_expression(candidate.when, facts).value
                    == TruthValue.TRUE
                }
                if manifest.feature_id == "ATOM-HONESTY":
                    facts["honesty.present_and_negative"] = (
                        "present" in matched_states
                        and "not_present" in matched_states
                    )
                    facts["honesty.present_and_unknown"] = (
                        "present" in matched_states
                        and "unknown" in matched_states
                    )
            if evaluate_expression(row.when, facts).value != TruthValue.TRUE:
                raise ValueError(f"fixture does not satisfy its row: {row.row_id}")
            fixture_outcome = expected_payload.get(
                "table_outcome",
                fixture.get("expected_outcome"),
            )
            if fixture_outcome != row.result.table_outcome:
                raise ValueError(f"fixture outcome differs from row: {row.row_id}")
            validated_rows += 1
        if manifest.feature_id in SPECIAL_FEATURES:
            if any(len(row.rule_group_ids) != 1 for row in table.rows):
                raise ValueError(
                    f"special atom row binding is incomplete: {manifest.feature_id}"
                )
        if manifest.status == "frozen":
            if table.table_coverage_status != "verified":
                raise ValueError(f"active table is not verified: {manifest.feature_id}")
            if manifest.implementation_status != "verified":
                raise ValueError(f"active implementation is not verified: {manifest.feature_id}")
            gate = principle.materialization_gate
            if gate is None or gate.status != "verified":
                raise ValueError(f"active principle has no verified gate: {principle.principle_id}")
            if principle.principle_coverage != "covered":
                raise ValueError(f"active principle is not covered: {principle.principle_id}")
            if not principle.feature_proof_refs or not all(
                ref.startswith("feature-proof-")
                for ref in principle.feature_proof_refs
            ):
                raise ValueError(
                    f"active principle lacks feature proofs: {principle.principle_id}"
                )
            if set(principle.feature_proof_refs) != set(
                principle.materialization_gate.feature_proof_refs
            ):
                raise ValueError(
                    f"feature proof refs are not registered by the gate: {principle.principle_id}"
                )
            evidence = {
                "manifest_sha256": MANIFEST_DIR / f"atom-{manifest.feature_id.removeprefix('ATOM-').lower()}.yaml",
                "table_sha256": TABLE_DIR / f"dt-{manifest.feature_id.removeprefix('ATOM-').lower()}-v1.yaml",
                "rule_group_sha256": ROOT / f"rules/v6/rule_groups/{manifest.feature_id.removeprefix('ATOM-').lower()}.yaml",
                "fixture_sha256": fixture_path,
            }
            for field, path in evidence.items():
                if _sha256(path) != getattr(gate, field):
                    raise ValueError(f"materialization digest mismatch: {path}")
            verified_gates += 1
        else:
            exclusion = principle.release_exclusion
            if exclusion is None or exclusion.status != "verified":
                raise ValueError(f"held principle has no release exclusion: {principle.principle_id}")
            if (
                not exclusion.production_release_allowed
                and exclusion.active_runtime_allowed
            ):
                raise ValueError("hold release exclusion permits active runtime")
            if table.table_coverage_status != "blocked":
                raise ValueError(f"held table is not blocked: {manifest.feature_id}")
            if manifest.implementation_status != "blocked":
                raise ValueError(f"held implementation is not blocked: {manifest.feature_id}")
            if any(group.status != "blocked" for group in document.rule_groups):
                raise ValueError(f"held rule group is not blocked: {manifest.feature_id}")
            expected_exclusion_proof = [
                f"release-exclusion:{exclusion.exclusion_id}"
            ]
            if principle.feature_proof_refs != expected_exclusion_proof:
                raise ValueError(
                    f"held principle proof refs do not bind the exclusion: {principle.principle_id}"
                )
            verified_exclusions += 1
    trust = principles["PC-POL2-TRUST-V1"]
    if trust.disposition != "not_assessable" or trust.principle_coverage != "not_assessable":
        raise ValueError("TRUST must be a formal not-assessable ledger entry")
    if trust.gap_reason is None:
        raise ValueError("TRUST not-assessable entry requires a reason")
    return {
        "ok": True,
        "manifest_count": len(bundle.manifests),
        "rule_group_count": sum(len(document.rule_groups) for document in groups.values()),
        "validated_rows": validated_rows,
        "verified_materialization_gates": verified_gates,
        "verified_hold_exclusions": verified_exclusions,
        "covered_principles": sum(
            entry.principle_coverage == "covered" for entry in ledger.entries
        ),
        "partial_hold_principles": sum(
            entry.principle_coverage == "partial" for entry in ledger.entries
        ),
        "not_assessable_principles": sum(
            entry.principle_coverage == "not_assessable" for entry in ledger.entries
        ),
    }


if __name__ == "__main__":
    print(json.dumps(validate(), ensure_ascii=False, indent=2, sort_keys=True))
