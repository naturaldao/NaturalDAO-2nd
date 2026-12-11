from __future__ import annotations

from datetime import timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal

import pytest
import yaml
import jsonschema
from pydantic import Field, ValidationError

from pol2_ir.v6.contracts import (
    FeatureState,
    RuntimeCoverage,
    TableOutcome,
    V6Model,
    load_status_mapping,
)
from pol2_ir.v6.decision_expression import UNKNOWN
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_engine import (
    build_harm_scope_facts,
    build_honesty_scope_facts,
    build_violent_scope_facts,
    evaluate_table_scopes,
)
from pol2_ir.v6.feature_manifest import (
    FeatureBundle,
    load_decision_table,
    load_feature_manifest,
    load_principle_ledger,
    validate_feature_bundle,
)
from tests.test_v6_feature_engine import (
    _context,
    _harm_snapshot,
    _honesty_snapshot,
    _rebuild_views,
)
from tests.test_v6_projection_runtime import CUTOFF


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "fixtures/v6/feature_fixtures"
FIXTURE_SCHEMA_PATH = ROOT / "rules/schemas/v6/feature_fixture.schema.json"
FIXTURE_SCHEMA_VERSION = "pol2-v6-feature-row-fixture-v1"

EXPECTED_ROWS = {
    "ATOM-HONESTY": [
        "HON-NA-001",
        "HON-NA-002",
        "HON-NA-003",
        "HON-P-001",
        "HON-P-002",
        "HON-P-003",
        "HON-N-001",
        "HON-N-002",
        "HON-N-003",
        "HON-N-004",
        "HON-U-001",
        "HON-U-002",
        "HON-U-003",
        "HON-U-004",
        "HON-U-005",
        "HON-C-001",
        "HON-C-002",
        "HON-D-001",
    ],
    "ATOM-HARM-OCCURRED": [
        "HARM-OCC-NA-001",
        "HARM-OCC-NA-002",
        "HARM-OCC-P-001",
        "HARM-OCC-P-002",
        "HARM-OCC-N-001",
        "HARM-OCC-U-001",
        "HARM-OCC-U-002",
        "HARM-OCC-C-001",
        "HARM-OCC-D-001",
    ],
    "ATOM-VIOLENT-HARM": [
        "VIOLENT-NA-001",
        "VIOLENT-N-001",
        "VIOLENT-N-002",
        "VIOLENT-P-001",
        "VIOLENT-P-002",
        "VIOLENT-U-001",
        "VIOLENT-C-001",
        "VIOLENT-D-001",
    ],
}

FIXTURE_FILES = {
    "ATOM-HONESTY": FIXTURE_DIR / "atom-honesty.yaml",
    "ATOM-HARM-OCCURRED": FIXTURE_DIR / "harm-occurred.yaml",
    "ATOM-VIOLENT-HARM": FIXTURE_DIR / "violent-harm.yaml",
}

MANIFEST_FILES = {
    "ATOM-HONESTY": ROOT / "rules/v6/manifests/atom-honesty.yaml",
    "ATOM-HARM-OCCURRED": ROOT / "rules/v6/manifests/atom-harm-occurred.yaml",
    "ATOM-VIOLENT-HARM": ROOT / "rules/v6/manifests/atom-violent-harm.yaml",
}

TABLE_FILES = {
    "ATOM-HONESTY": ROOT / "rules/v6/tables/dt-honesty-v1.yaml",
    "ATOM-HARM-OCCURRED": ROOT / "rules/v6/tables/dt-harm-occurred-v1.yaml",
    "ATOM-VIOLENT-HARM": ROOT / "rules/v6/tables/dt-violent-harm-v1.yaml",
}


class FixtureInput(V6Model):
    default_helper_value: Literal[False]
    out_of_domain: bool
    true_facts: list[str] = Field(default_factory=list)


class FixtureExpected(V6Model):
    table_outcome: TableOutcome
    feature_state: FeatureState
    row_ids: list[str]
    support_row_ids: list[str]
    required_fact_paths: list[str] = Field(min_length=1)
    review_required: bool
    conflict_code: str | None
    runtime_coverage: RuntimeCoverage


class FeatureRowFixture(V6Model):
    fixture_id: str = Field(min_length=1)
    row_id: str = Field(min_length=1)
    description: str = Field(min_length=1)
    coverage_tags: list[str] = Field(min_length=1)
    input: FixtureInput
    expected: FixtureExpected


class GuardExpected(V6Model):
    table_outcome: TableOutcome
    feature_state: FeatureState
    row_ids: list[str]
    review_required: bool
    runtime_coverage: RuntimeCoverage


class FeatureGuard(V6Model):
    guard_id: str = Field(min_length=1)
    kind: Literal[
        "future_truth",
        "harm_future_edge",
        "defense_complete",
        "defense_absent",
        "defense_excessive",
        "defense_unknown",
        "defense_future_evidence",
    ]
    feature_id: str = Field(min_length=1)
    expected: GuardExpected


class FeatureFixtureDocument(V6Model):
    schema_version: Literal["pol2-v6-feature-row-fixture-v1"]
    feature_id: str = Field(min_length=1)
    decision_table_id: str = Field(min_length=1)
    snapshot_scenario: Literal[
        "honesty",
        "harm",
        "harm_with_defense",
        "relationship",
        "governance",
        "ai",
        "ecology",
        "production",
        "generic",
    ]
    fixtures: list[FeatureRowFixture] = Field(min_length=1)
    guards: list[FeatureGuard] = Field(default_factory=list)


@lru_cache(maxsize=1)
def _documents() -> dict[str, FeatureFixtureDocument]:
    documents: dict[str, FeatureFixtureDocument] = {}
    for feature_id, path in FIXTURE_FILES.items():
        document = FeatureFixtureDocument.model_validate(
            yaml.safe_load(path.read_text(encoding="utf-8"))
        )
        assert document.feature_id == feature_id
        documents[feature_id] = document
    return documents


@lru_cache(maxsize=1)
def _fixture_bundle() -> FeatureBundle:
    manifests = [
        load_feature_manifest(path) for path in MANIFEST_FILES.values()
    ]
    tables = [load_decision_table(path) for path in TABLE_FILES.values()]
    ledger = load_principle_ledger(
        ROOT / "rules/v6/registry/principle_ledger.yaml"
    )
    principles = [
        entry
        for entry in ledger.entries
        if set(entry.feature_ids).issubset(EXPECTED_ROWS)
    ]
    report = validate_feature_bundle(
        manifests,
        tables,
        load_fact_dictionary(),
        principles,
    )
    assert report.ok, report.issues
    return FeatureBundle(
        manifests=manifests,
        decision_tables=tables,
        principles=principles,
        bundle_digest=report.bundle_digest,
    )


def _fixture_ref(feature_id: str, fixture_id: str) -> str:
    path = FIXTURE_FILES[feature_id].relative_to(ROOT)
    return f"{path.as_posix()}#{fixture_id}"


def _row_fact_paths(table) -> set[str]:
    paths: set[str] = set()

    def collect(expression) -> None:
        if expression.fact is not None:
            paths.add(expression.fact)
        for argument in expression.args:
            collect(argument)

    for row in table.rows:
        assert row.when is not None
        collect(row.when)
    return paths


def _resolved_facts(fixture: FeatureRowFixture, table) -> dict[str, bool]:
    fact_paths = _row_fact_paths(table)
    assert set(fixture.input.true_facts).issubset(fact_paths)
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
        path: (
            0
            if path in count_thresholds
            else fixture.input.default_helper_value
        )
        for path in sorted(fact_paths)
    }
    for path in fixture.input.true_facts:
        facts[path] = count_thresholds.get(path, True)
    return facts


@lru_cache(maxsize=3)
def _scenario_snapshot(scenario: str):
    if scenario == "honesty":
        return _honesty_snapshot()
    if scenario == "harm":
        return _harm_snapshot()
    return _harm_snapshot(defense=True)


def _snapshot_for(document: FeatureFixtureDocument):
    return _scenario_snapshot(document.snapshot_scenario)


def _replay(
    feature_id: str,
    fixture: FeatureRowFixture,
    *,
    facts: dict[str, object] | None = None,
):
    bundle = _fixture_bundle()
    document = _documents()[feature_id]
    table = next(
        item for item in bundle.decision_tables if item.feature_id == feature_id
    )
    manifest = next(
        item for item in bundle.manifests if item.feature_id == feature_id
    )
    snapshot = _snapshot_for(document)
    scope_kind = "claim" if feature_id == "ATOM-HONESTY" else "event"
    context = _context(
        kind=scope_kind,
        scope_id=fixture.fixture_id,
        facts=facts if facts is not None else _resolved_facts(fixture, table),
        out_of_domain=fixture.input.out_of_domain,
    )
    return evaluate_table_scopes(
        snapshot=snapshot,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id=f"fixture-eval-{fixture.fixture_id}",
    )[0]


def _evaluate_snapshot_context(snapshot, feature_id: str, context):
    bundle = _fixture_bundle()
    table = next(
        item for item in bundle.decision_tables if item.feature_id == feature_id
    )
    manifest = next(
        item for item in bundle.manifests if item.feature_id == feature_id
    )
    return evaluate_table_scopes(
        snapshot=snapshot,
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id=f"guard-eval-{feature_id}",
    )[0]


def _guard(kind: str) -> FeatureGuard:
    matches = [
        guard
        for document in _documents().values()
        for guard in document.guards
        if guard.kind == kind
    ]
    assert len(matches) == 1
    return matches[0]


def _assert_guard_expectation(guard: FeatureGuard, outcome) -> None:
    assert outcome.table_outcome == guard.expected.table_outcome
    assert outcome.feature_state == guard.expected.feature_state
    assert outcome.row_ids == guard.expected.row_ids
    assert outcome.review_required == guard.expected.review_required
    assert outcome.runtime_coverage == guard.expected.runtime_coverage


def test_fixture_schema_rejects_extra_fields() -> None:
    schema = yaml.safe_load(FIXTURE_SCHEMA_PATH.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    for path in FIXTURE_FILES.values():
        jsonschema.validate(
            yaml.safe_load(path.read_text(encoding="utf-8")),
            schema,
        )
    for definition in schema["$defs"].values():
        if definition.get("type") == "object":
            assert definition["additionalProperties"] is False

    payload = yaml.safe_load(FIXTURE_FILES["ATOM-HONESTY"].read_text(encoding="utf-8"))
    payload["unexpected"] = True
    with pytest.raises(ValidationError):
        FeatureFixtureDocument.model_validate(payload)


def test_decision_rows_have_exact_one_to_one_fixture_coverage() -> None:
    documents = _documents()
    bundle = _fixture_bundle()
    tables = {table.feature_id: table for table in bundle.decision_tables}
    manifests = {manifest.feature_id: manifest for manifest in bundle.manifests}

    assert set(documents) == set(EXPECTED_ROWS)
    for feature_id, expected_rows in EXPECTED_ROWS.items():
        document = documents[feature_id]
        table = tables[feature_id]
        manifest = manifests[feature_id]
        fixture_rows = [fixture.row_id for fixture in document.fixtures]
        fixture_ids = [fixture.fixture_id for fixture in document.fixtures]
        refs = [
            _fixture_ref(feature_id, fixture.fixture_id)
            for fixture in document.fixtures
        ]

        assert document.schema_version == FIXTURE_SCHEMA_VERSION
        assert fixture_rows == expected_rows
        assert len(fixture_ids) == len(set(fixture_ids))
        assert table.decision_table_id == document.decision_table_id
        assert table.table_coverage_status == "verified"
        assert [row.row_id for row in table.rows] == expected_rows
        assert all(row.row_binding_status == "verified" for row in table.rows)
        assert [row.fixture_refs for row in table.rows] == [[ref] for ref in refs]
        assert manifest.fixture_ids == refs
        assert manifest.implementation_status == "verified"
        # Fixture linkage and generated semantic conditions are independent.
        assert manifest.status in {"frozen", "hold"}
        assert all(
            condition is not None
            for condition in (
                manifest.applicability_condition,
                manifest.positive_condition,
                manifest.negative_condition,
                manifest.unknown_condition,
                manifest.exception_condition,
                manifest.out_of_domain_condition,
            )
        )

        rows_by_id = {row.row_id: row for row in table.rows}
        for fixture in document.fixtures:
            ref_path, ref_anchor = _fixture_ref(
                feature_id, fixture.fixture_id
            ).split("#", 1)
            assert (ROOT / ref_path).is_file()
            assert ref_anchor == fixture.fixture_id
            row = rows_by_id[fixture.row_id]
            assert fixture.expected.table_outcome == row.result.table_outcome
            assert fixture.expected.review_required == row.result.review_required
            assert fixture.expected.conflict_code == row.result.conflict_code

    assert {feature_id: len(rows) for feature_id, rows in EXPECTED_ROWS.items()} == {
        "ATOM-HONESTY": 18,
        "ATOM-HARM-OCCURRED": 9,
        "ATOM-VIOLENT-HARM": 8,
    }


def test_every_row_fixture_replays_and_hits_its_expected_support() -> None:
    consulted_rows: set[str] = set()
    for feature_id, document in _documents().items():
        for fixture in document.fixtures:
            evaluation = _replay(feature_id, fixture)
            outcome = evaluation.outcome
            expected = fixture.expected

            assert outcome.table_outcome == expected.table_outcome
            assert outcome.feature_state == expected.feature_state
            assert outcome.row_ids == expected.row_ids
            assert outcome.review_required == expected.review_required
            assert outcome.conflict_code == expected.conflict_code
            assert outcome.runtime_coverage == expected.runtime_coverage
            assert fixture.row_id in outcome.row_ids

            support_row_ids = sorted(support.row_id for support in evaluation.supports)
            assert support_row_ids == expected.support_row_ids
            if expected.table_outcome == "not_covered":
                assert evaluation.supports == ()
            else:
                referenced_paths = {
                    path
                    for support in evaluation.supports
                    for path in support.referenced_fact_paths
                }
                assert set(expected.required_fact_paths).issubset(referenced_paths)
                assert all(support.helper_fact_refs for support in evaluation.supports)
                assert all(support.evidence_ids for support in evaluation.supports)
            consulted_rows.add(fixture.row_id)

    expected_rows = {row_id for rows in EXPECTED_ROWS.values() for row_id in rows}
    assert consulted_rows == expected_rows
    assert len(consulted_rows) == 35


def test_fixture_tags_cover_conflict_future_and_defense_branches() -> None:
    tags_by_feature = {
        feature_id: {
            tag
            for fixture in document.fixtures
            for tag in fixture.coverage_tags
        }
        for feature_id, document in _documents().items()
    }
    for feature_id in EXPECTED_ROWS:
        assert {"not_applicable", "present", "negative", "unknown", "conflict", "out_of_domain"}.issubset(
            tags_by_feature[feature_id]
        )
    assert "future_threat" in tags_by_feature["ATOM-HARM-OCCURRED"]
    assert "defense_exception" in tags_by_feature["ATOM-VIOLENT-HARM"]
    assert "unknown" in tags_by_feature["ATOM-VIOLENT-HARM"]


def test_guard_fixtures_cover_future_and_defense_failure_branches() -> None:
    guards = {
        guard.kind: guard
        for document in _documents().values()
        for guard in document.guards
    }
    assert set(guards) == {
        "future_truth",
        "harm_future_edge",
        "defense_complete",
        "defense_absent",
        "defense_excessive",
        "defense_unknown",
        "defense_future_evidence",
    }
    assert _guard("future_truth").feature_id == "ATOM-HONESTY"
    assert _guard("harm_future_edge").feature_id == "ATOM-HARM-OCCURRED"
    for kind in (
        "defense_complete",
        "defense_absent",
        "defense_excessive",
        "defense_unknown",
        "defense_future_evidence",
    ):
        assert _guard(kind).feature_id == "ATOM-VIOLENT-HARM"


def test_missing_decisive_fact_never_becomes_not_present() -> None:
    feature_id = "ATOM-HONESTY"
    fixture = next(
        item
        for item in _documents()[feature_id].fixtures
        if item.fixture_id == "FIX-HON-P-001"
    )
    table = next(
        item
        for item in _fixture_bundle().decision_tables
        if item.feature_id == feature_id
    )
    facts = _resolved_facts(fixture, table)
    facts.pop("honesty.opinion_ok")

    evaluation = _replay(feature_id, fixture, facts=facts)
    outcome = evaluation.outcome
    assert outcome.table_outcome == TableOutcome.UNKNOWN
    assert outcome.feature_state == FeatureState.UNKNOWN
    assert outcome.review_required is True
    assert outcome.row_ids == []
    assert outcome.runtime_coverage == RuntimeCoverage.PARTIALLY_COVERED
    assert evaluation.supports == ()
    assert outcome.table_outcome != TableOutcome.NOT_PRESENT


def test_future_truth_and_future_support_evidence_fail_closed() -> None:
    future = CUTOFF + timedelta(days=1)

    honesty = _honesty_snapshot()
    future_proposition = honesty.propositions[0].model_copy(
        update={"truth_known_at": future, "truth_evaluated_at": future}
    )
    honesty = honesty.model_copy(update={"propositions": [future_proposition]})
    honesty_context = build_honesty_scope_facts(
        honesty,
        honesty.derived_domain_views.influences,
        honesty.claims[0],
        load_fact_dictionary(),
    )
    honesty_result = _evaluate_snapshot_context(
        honesty, "ATOM-HONESTY", honesty_context
    )
    _assert_guard_expectation(_guard("future_truth"), honesty_result.outcome)
    assert honesty_context.facts["honesty.supported_ok"] == UNKNOWN
    assert honesty_result.outcome.table_outcome == TableOutcome.UNKNOWN
    assert honesty_result.outcome.review_required is True
    assert honesty_result.outcome.row_ids == []
    assert honesty_result.supports == ()
    assert any(
        ref.startswith("proposition-truth:")
        for ref in honesty_result.outcome.excluded_future_refs
    )

    harm = _harm_snapshot()
    future_edge = harm.edges[0].model_copy(update={"known_at": future})
    harm = harm.model_copy(update={"edges": [future_edge]})
    harm_context = build_harm_scope_facts(
        harm,
        harm.derived_domain_views.harm_rights,
        harm.events[0],
    )
    harm_result = _evaluate_snapshot_context(
        harm, "ATOM-HARM-OCCURRED", harm_context
    )
    _assert_guard_expectation(_guard("harm_future_edge"), harm_result.outcome)
    assert harm_context.facts["harm.immediate_harm"] == UNKNOWN
    assert harm_result.outcome.table_outcome == TableOutcome.UNKNOWN
    assert harm_result.outcome.row_ids == []
    assert harm_result.outcome.review_required is True
    assert f"edge:{future_edge.edge_id}" in harm_result.outcome.excluded_future_refs

    defense = _harm_snapshot(defense=True)
    future_evidence = defense.evidence_index[0].model_copy(
        update={"known_at": future}
    )
    defense = defense.model_copy(update={"evidence_index": [future_evidence]})
    defense_context = build_violent_scope_facts(
        defense,
        defense.derived_domain_views.harm_rights,
        defense.events[0],
        "present",
    )
    defense_result = _evaluate_snapshot_context(
        defense, "ATOM-VIOLENT-HARM", defense_context
    )
    _assert_guard_expectation(
        _guard("defense_future_evidence"), defense_result.outcome
    )
    assert defense_context.facts["violent.defense_complete"] == UNKNOWN
    assert defense_result.outcome.table_outcome == TableOutcome.UNKNOWN
    assert defense_result.outcome.row_ids == []
    assert defense_result.outcome.review_required is True
    assert defense_result.outcome.table_outcome != TableOutcome.NOT_PRESENT
    assert any(
        ref.startswith("evidence:")
        for ref in defense_result.outcome.excluded_future_refs
    )


def test_observed_defense_exception_and_unknown_branches_replay() -> None:
    complete = _harm_snapshot(defense=True)
    complete_context = build_violent_scope_facts(
        complete,
        complete.derived_domain_views.harm_rights,
        complete.events[0],
        "present",
    )
    complete_result = _evaluate_snapshot_context(
        complete, "ATOM-VIOLENT-HARM", complete_context
    )
    _assert_guard_expectation(_guard("defense_complete"), complete_result.outcome)
    assert complete_context.facts["violent.defense_complete"] is True
    assert complete_result.outcome.table_outcome == TableOutcome.NOT_PRESENT
    assert complete_result.outcome.row_ids == ["VIOLENT-N-002"]

    explicit_absent = _harm_snapshot(defense=True)
    absent_context = explicit_absent.defense_contexts[0].model_copy(
        update={
            "provenance": {
                "source": "fixture",
                "defense_exception_status": "absent",
            }
        }
    )
    explicit_absent = _rebuild_views(explicit_absent.model_copy(
        update={"defense_contexts": [absent_context]}
    ))
    absent_facts = build_violent_scope_facts(
        explicit_absent,
        explicit_absent.derived_domain_views.harm_rights,
        explicit_absent.events[0],
        "present",
    )
    absent_result = _evaluate_snapshot_context(
        explicit_absent, "ATOM-VIOLENT-HARM", absent_facts
    )
    _assert_guard_expectation(_guard("defense_absent"), absent_result.outcome)
    assert absent_result.outcome.table_outcome == TableOutcome.PRESENT
    assert absent_result.outcome.row_ids == ["VIOLENT-P-001"]
    assert absent_result.outcome.review_required is True

    excessive = _harm_snapshot(defense=True)
    excessive_context = excessive.defense_contexts[0].model_copy(
        update={
            "necessity_evidence_refs": [],
            "proportionality_evidence_refs": [],
            "provenance": {
                "source": "fixture",
                "defense_exception_status": "confirmed_excessive",
            },
        }
    )
    excessive = _rebuild_views(excessive.model_copy(
        update={"defense_contexts": [excessive_context]}
    ))
    excessive_facts = build_violent_scope_facts(
        excessive,
        excessive.derived_domain_views.harm_rights,
        excessive.events[0],
        "present",
    )
    excessive_result = _evaluate_snapshot_context(
        excessive, "ATOM-VIOLENT-HARM", excessive_facts
    )
    _assert_guard_expectation(
        _guard("defense_excessive"), excessive_result.outcome
    )
    assert excessive_result.outcome.table_outcome == TableOutcome.PRESENT
    assert excessive_result.outcome.row_ids == ["VIOLENT-P-002"]
    assert excessive_result.outcome.review_required is True

    unknown = _harm_snapshot(defense=False)
    unknown_context = build_violent_scope_facts(
        unknown,
        unknown.derived_domain_views.harm_rights,
        unknown.events[0],
        "present",
    )
    unknown_result = _evaluate_snapshot_context(
        unknown, "ATOM-VIOLENT-HARM", unknown_context
    )
    _assert_guard_expectation(_guard("defense_unknown"), unknown_result.outcome)
    assert unknown_context.facts["violent.unknown_signal"] is True
    assert unknown_result.outcome.table_outcome == TableOutcome.UNKNOWN
    assert unknown_result.outcome.row_ids == ["VIOLENT-U-001"]
    assert unknown_result.outcome.review_required is True
