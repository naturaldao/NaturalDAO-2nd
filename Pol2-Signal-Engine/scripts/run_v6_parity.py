from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pol2_ir.v6.atom_specs import load_atom_specs
from pol2_ir.v6.decision_expression import TruthValue, evaluate_expression
from pol2_ir.v6.feature_manifest import load_feature_bundle
from tests.test_v6_atom_specs import _fixture_facts, _row_fact_paths
from tests.test_v6_feature_fixtures import FeatureFixtureDocument

import yaml


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "fixtures/v6/feature_fixtures"
REPORT_PATH = ROOT / "reports/v6/v6_parity_report.json"


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _prolog_expression(expression, fixture_id: str) -> str:
    op = str(expression.op)
    if op == "exists":
        return f"fact({_quote(fixture_id)}, {_quote(expression.fact)}, true)"
    if op == "absent":
        return f"fact({_quote(fixture_id)}, {_quote(expression.fact)}, false)"
    if op == "and":
        return "(" + ", ".join(
            _prolog_expression(argument, fixture_id)
            for argument in expression.args
        ) + ")"
    if op == "or":
        return "(" + "; ".join(
            _prolog_expression(argument, fixture_id)
            for argument in expression.args
        ) + ")"
    if op == "not":
        if len(expression.args) != 1:
            raise ValueError("not requires exactly one argument")
        return chr(92) + "+ (" + _prolog_expression(
            expression.args[0],
            fixture_id,
        ) + ")"
    if op in {"count_ge", "count_eq", "count_le"}:
        return (
            f"{op}({_quote(fixture_id)}, "
            f"{_quote(expression.fact)}, {int(expression.threshold or 0)})"
        )
    raise ValueError(f"unsupported parity expression op: {op}")


def _build_prolog(bundle, specs) -> tuple[str, dict[str, Any]]:
    lines = [
        ":- set_prolog_flag(encoding, utf8).",
        ":- discontiguous fact/3.",
        ":- discontiguous row_match/3.",
        "count_ge(F,P,T) :- fact(F,P,V), number(V), V >= T.",
        "count_eq(F,P,T) :- fact(F,P,V), number(V), V =:= T.",
        "count_le(F,P,T) :- fact(F,P,V), number(V), V =< T.",
        "",
    ]
    expected: dict[tuple[str, str, str], bool] = {}
    fixture_count = 0
    row_count = 0

    def append_fixture(
        feature_id: str,
        table,
        fixture_id: str,
        target_row,
    ) -> None:
        nonlocal fixture_count, row_count
        facts = _fixture_facts(table, target_row)
        for path, value in sorted(facts.items()):
            prolog_value = (
                "true"
                if value is True
                else "false"
                if value is False
                else str(value)
            )
            lines.append(
                f"fact({_quote(fixture_id)}, {_quote(path)}, "
                f"{prolog_value})."
            )
        for candidate in table.rows:
            result = evaluate_expression(candidate.when, facts)
            expected[(feature_id, fixture_id, candidate.row_id)] = (
                result.value == TruthValue.TRUE
            )
            lines.append(
                "row_match("
                f"{_quote(fixture_id)}, {_quote(feature_id)}, "
                f"{_quote(candidate.row_id)}) :- "
                f"{_prolog_expression(candidate.when, fixture_id)}."
            )
        fixture_count += 1
        row_count += 1

    for feature_id, spec in specs.items():
        if spec.hold:
            continue
        slug = feature_id.removeprefix("ATOM-").lower()
        document = FeatureFixtureDocument.model_validate(
            yaml.safe_load(
                (FIXTURE_DIR / f"{slug}.yaml").read_text(encoding="utf-8")
            )
        )
        table = next(
            item
            for item in bundle.decision_tables
            if item.feature_id == feature_id
        )
        rows = {row.row_id: row for row in table.rows}
        for fixture in document.fixtures:
            append_fixture(
                feature_id,
                table,
                fixture.fixture_id,
                rows[fixture.row_id],
            )

    for filename in (
        "atom-honesty.yaml",
        "harm-occurred.yaml",
        "violent-harm.yaml",
    ):
        document = FeatureFixtureDocument.model_validate(
            yaml.safe_load(
                (FIXTURE_DIR / filename).read_text(encoding="utf-8")
            )
        )
        feature_id = document.feature_id
        table = next(
            item
            for item in bundle.decision_tables
            if item.feature_id == feature_id
        )
        rows = {row.row_id: row for row in table.rows}
        for fixture in document.fixtures:
            append_fixture(
                feature_id,
                table,
                fixture.fixture_id,
                rows[fixture.row_id],
            )

    ua_table = next(
        item
        for item in bundle.decision_tables
        if item.feature_id == "ATOM-UNAUTHORIZED-ACCESS"
    )
    for row in ua_table.rows:
        append_fixture(
            "ATOM-UNAUTHORIZED-ACCESS",
            ua_table,
            f"FIX-{row.row_id}",
            row,
        )
    lines.extend(
        [
            "",
            "main :-",
            "    findall([F,T,R], row_match(F,T,R), Rows),",
            "    maplist(print_row, Rows).",
            "print_row([F,T,R]) :-",
            '    format("~w|~w|~w~n", [T,F,R]).',
        ]
    )
    return "\n".join(lines) + "\n", {
        "expected": expected,
        "fixture_count": fixture_count,
        "row_count": row_count,
    }


def run_parity() -> dict[str, Any]:
    specs = load_atom_specs()
    bundle = load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
    )
    program, metadata = _build_prolog(bundle, specs)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "v6_parity.pl"
        path.write_text(program, encoding="utf-8")
        completed = subprocess.run(
            [
                "swipl",
                "-q",
                "-g",
                "main",
                "-t",
                "halt",
                str(path),
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=120,
        )
    if completed.returncode != 0:
        return {
            "status": "failed",
            "error": completed.stderr.strip() or completed.stdout.strip(),
        }
    swipl_matches = set()
    for line in completed.stdout.splitlines():
        parts = line.strip().split("|")
        if len(parts) != 3:
            continue
        table, fixture_id, row_id = parts
        swipl_matches.add((table, fixture_id, row_id))
    expected_matches = {
        key for key, value in metadata["expected"].items() if value
    }
    missing_in_swipl = sorted(expected_matches - swipl_matches)
    extra_in_swipl = sorted(swipl_matches - expected_matches)
    covered_atoms = {
        table for table, _, _ in metadata["expected"]
    }
    return {
        "status": "passed" if not missing_in_swipl and not extra_in_swipl else "failed",
        "activated_atoms": len(covered_atoms),
        "fixture_count": metadata["fixture_count"],
        "row_count": metadata["row_count"],
        "python_true_rows": len(expected_matches),
        "swipl_true_rows": len(swipl_matches),
        "missing_in_swipl": missing_in_swipl[:50],
        "extra_in_swipl": extra_in_swipl[:50],
        "swipl_stdout_lines": len(completed.stdout.splitlines()),
        "swipl_stderr": completed.stderr.strip()[:2000],
    }


def main() -> None:
    report = run_parity()
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
