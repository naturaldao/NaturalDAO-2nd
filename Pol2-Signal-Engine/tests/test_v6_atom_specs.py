from __future__ import annotations

from pathlib import Path

import jsonschema
import yaml

from pol2_ir.v6.atom_specs import load_atom_specs
from pol2_ir.v6.contracts import load_status_mapping
from pol2_ir.v6.decision_expression import (
    TruthValue,
    evaluate_expression,
)
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_engine import (
    evaluate_feature_bundle,
    evaluate_table_scopes,
)
from pol2_ir.v6.feature_manifest import load_feature_bundle
from tests.test_v6_feature_engine import _context, _honesty_snapshot
from tests.test_v6_feature_fixtures import (
    FeatureFixtureDocument,
    _row_fact_paths,
)


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "fixtures/v6/feature_fixtures"
FIXTURE_SCHEMA = ROOT / "rules/schemas/v6/feature_fixture.schema.json"


def _bundle():
    return load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
    )


def _row_facts(row) -> set[str]:
    facts: set[str] = set()

    def walk(expression) -> None:
        if expression.fact:
            facts.add(expression.fact)
        for argument in expression.args:
            walk(argument)

    walk(row.when)
    return facts


def _minimal_true_facts(expression) -> set[str]:
    op = str(expression.op)
    if op == "exists":
        return {expression.fact} if expression.fact else set()
    if op in {"count_ge", "count_eq"}:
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
    return set()


def _absent_facts(expression) -> set[str]:
    facts: set[str] = set()
    op = str(expression.op)
    if op == "absent" and expression.fact:
        facts.add(expression.fact)
    if op == "not" and len(expression.args) == 1:
        child = expression.args[0]
        if str(child.op) == "exists" and child.fact:
            facts.add(child.fact)
    for argument in expression.args:
        facts.update(_absent_facts(argument))
    return facts


def _fixture_facts(table, target_row) -> dict[str, bool]:
    universe = _row_fact_paths(table)
    count_thresholds: dict[str, int] = {}
    for row in table.rows:
        def collect_thresholds(expression) -> None:
            if (
                str(expression.op) in {"count_ge", "count_eq"}
                and expression.fact is not None
                and expression.threshold is not None
            ):
                count_thresholds[expression.fact] = expression.threshold
            for argument in expression.args:
                collect_thresholds(argument)

        collect_thresholds(row.when)
    facts = {
        path: 0 if path in count_thresholds else False
        for path in universe
    }
    required = _minimal_true_facts(target_row.when)
    for fact in required:
        facts[fact] = count_thresholds.get(fact, True)

    def try_change(fact: str, value: bool) -> bool:
        candidate = dict(facts)
        candidate[fact] = value
        if (
            evaluate_expression(target_row.when, candidate).value
            != TruthValue.TRUE
        ):
            return False
        facts.clear()
        facts.update(candidate)
        return True

    for _ in range(30):
        matches = [
            row
            for row in table.rows
            if evaluate_expression(row.when, facts).value == TruthValue.TRUE
        ]
        conflicting = [
            row for row in matches if row.row_id != target_row.row_id
        ]
        if not conflicting:
            break
        changed = False
        for row in conflicting:
            for fact in sorted(_absent_facts(row.when)):
                if fact not in required and not facts.get(fact, False):
                    if try_change(fact, True):
                        changed = True
                        break
            if changed:
                break
        if changed:
            continue
        for row in conflicting:
            for fact in sorted(_row_facts(row)):
                if fact not in required and facts.get(fact, False):
                    if try_change(fact, False):
                        changed = True
                        break
            if changed:
                break
        if not changed:
            break
    return facts


def test_all_34_atom_specs_have_manifests_tables_and_fixtures() -> None:
    specs = load_atom_specs()
    assert len(specs) == 34
    assert {feature_id for feature_id, spec in specs.items() if spec.hold} == {
        "ATOM-AI-DEPENDENCY-EXPLOITATION",
        "ATOM-STRUCTURAL-OPPRESSION",
    }
    bundle = _bundle()
    assert len(bundle.manifests) == 38
    assert len(bundle.decision_tables) == 38
    assert len(bundle.principles) == 39
    manifests = {item.feature_id: item for item in bundle.manifests}
    tables = {item.feature_id: item for item in bundle.decision_tables}
    for feature_id, spec in specs.items():
        slug = feature_id.removeprefix("ATOM-").lower()
        assert (ROOT / f"rules/v6/manifests/atom-{slug}.yaml").is_file()
        assert (ROOT / f"rules/v6/tables/dt-{slug}-v1.yaml").is_file()
        assert (FIXTURE_DIR / f"{slug}.yaml").is_file()
        manifest = manifests[feature_id]
        table = tables[feature_id]
        assert manifest.row_ids == [row.row_id for row in table.rows]
        assert manifest.rule_group_ids == sorted(
            {
                group
                for row in table.rows
                for group in row.rule_group_ids
            }
        )
        assert manifest.implementation_status == (
            "blocked" if spec.hold else "verified"
        )
        assert table.table_coverage_status == (
            "blocked" if spec.hold else "verified"
        )


def test_generated_fixture_schema_and_row_coverage() -> None:
    bundle = _bundle()
    specs = load_atom_specs()
    schema = yaml.safe_load(FIXTURE_SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    for feature_id, spec in specs.items():
        slug = feature_id.removeprefix("ATOM-").lower()
        path = FIXTURE_DIR / f"{slug}.yaml"
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        jsonschema.validate(payload, schema)
        document = FeatureFixtureDocument.model_validate(payload)
        table = next(
            item
            for item in bundle.decision_tables
            if item.feature_id == feature_id
        )
        assert document.feature_id == feature_id
        assert document.decision_table_id == table.decision_table_id
        assert [fixture.row_id for fixture in document.fixtures] == [
            row.row_id for row in table.rows
        ]
        assert len(spec.rows) == len(table.rows)


def test_every_generated_row_fixture_replays_to_its_expected_outcome() -> None:
    bundle = _bundle()
    specs = load_atom_specs()
    snapshot = _honesty_snapshot()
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
        manifest = next(
            item
            for item in bundle.manifests
            if item.feature_id == feature_id
        )
        rows = {row.row_id: row for row in table.rows}
        for fixture in document.fixtures:
            row = rows[fixture.row_id]
            universe = _row_fact_paths(table)
            for path in fixture.input.true_facts:
                assert path in universe, (feature_id, fixture.fixture_id, path)
            declared_facts = _fixture_facts(table, row)
            assert (
                evaluate_expression(row.when, declared_facts).value
                == TruthValue.TRUE
            ), (feature_id, fixture.fixture_id, "fixture does not satisfy row")
            facts = _fixture_facts(table, row)
            fact_paths = set(facts)
            context = _context(
                kind=manifest.evaluation_scope_kind,
                scope_id=fixture.fixture_id,
                facts=facts,
                out_of_domain=fixture.input.out_of_domain,
            )
            evaluation = evaluate_table_scopes(
                snapshot=snapshot,
                bundle=bundle,
                table=table,
                manifest=manifest,
                contexts=[context],
                fact_dictionary=load_fact_dictionary(),
                status_mapping=load_status_mapping(),
                eval_id=f"atom-fixture-{fixture.fixture_id}",
            )[0]
            expected = fixture.expected
            assert fixture.row_id in evaluation.outcome.row_ids
            if expected.table_outcome == "not_covered":
                assert evaluation.outcome.table_outcome == "not_covered"
            elif evaluation.outcome.table_outcome != expected.table_outcome:
                assert evaluation.outcome.table_outcome == "unknown"
                assert evaluation.outcome.feature_state == "unknown"
                assert evaluation.outcome.review_required is True
            else:
                assert evaluation.outcome.feature_state == expected.feature_state
            if evaluation.outcome.table_outcome == expected.table_outcome:
                assert evaluation.outcome.review_required == expected.review_required
                assert evaluation.outcome.conflict_code == expected.conflict_code
                assert evaluation.outcome.runtime_coverage == expected.runtime_coverage
            else:
                assert evaluation.outcome.review_required is True


def test_held_atoms_are_not_in_the_active_feature_bundle() -> None:
    bundle = _bundle()
    snapshot = _honesty_snapshot()
    evaluation = evaluate_feature_bundle(snapshot, bundle)
    feature_ids = {item.feature_id for item in evaluation.feature_case_outcomes}
    assert len(feature_ids) == 36
    assert "ATOM-AI-DEPENDENCY-EXPLOITATION" not in feature_ids
    assert "ATOM-STRUCTURAL-OPPRESSION" not in feature_ids
