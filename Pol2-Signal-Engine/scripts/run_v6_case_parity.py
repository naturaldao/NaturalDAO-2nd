from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pol2_ir.v6.contracts import (  # noqa: E402
    FeatureState,
    RuntimeCoverage,
    TableOutcome,
    canonical_hash,
    load_status_mapping,
)
from pol2_ir.v6.feature_engine import (  # noqa: E402
    FeatureScopeOutcome,
    aggregate_case_outcome,
)
from pol2_ir.v6.feature_manifest import load_feature_bundle  # noqa: E402
from tests.test_v6_feature_engine import _honesty_snapshot  # noqa: E402


REPORT_PATH = ROOT / "reports/v6/v6_case_parity_report.json"
FEATURES = (
    "ATOM-HONESTY",
    "ATOM-HARM-OCCURRED",
    "ATOM-VIOLENT-HARM",
)
SCENARIOS = (
    (),
    ("present",),
    ("not_present",),
    ("unknown",),
    ("not_applicable",),
    ("not_covered",),
    ("present", "not_present"),
    ("present", "unknown"),
    ("not_present", "unknown"),
    ("present", "not_applicable"),
    ("not_covered", "present"),
    ("present", "present"),
    ("not_present", "not_present"),
    ("unknown", "unknown"),
    ("present", "unknown", "not_present"),
)

COVERAGE_BY_OUTCOME = {
    "present": "covered",
    "not_present": "covered",
    "unknown": "unknown",
    "not_applicable": "not_applicable",
    "not_covered": "not_covered",
}


def _scope_outcomes(manifest, table, snapshot, outcomes: tuple[str, ...]):
    result = []
    for index, outcome in enumerate(outcomes):
        feature_state = (
            "unknown" if outcome == "not_covered" else outcome
        )
        result.append(
            FeatureScopeOutcome(
                scope_outcome_id=f"scope-{index}",
                eval_id="case-parity",
                feature_id=manifest.feature_id,
                evaluation_scope_kind=manifest.evaluation_scope_kind,
                evaluation_scope_id=f"scope-{index}",
                decision_table_id=table.decision_table_id,
                decision_table_version=1,
                table_outcome=outcome,
                feature_state=feature_state,
                review_required=outcome in {"unknown", "not_covered"},
                conflict_code=None,
                support_ids=[],
                row_ids=[],
                runtime_coverage=COVERAGE_BY_OUTCOME[outcome],
                excluded_future_refs=[],
                scope_manifest_id="scope-manifest-case-parity",
                proof_id=None,
                known_at=snapshot.decision_context.evidence_cutoff,
                outcome_fingerprint=canonical_hash(
                    {
                        "feature_id": manifest.feature_id,
                        "index": index,
                        "outcome": outcome,
                    }
                ),
            )
        )
    return result


def _prolog_list(outcomes: tuple[str, ...]) -> str:
    if not outcomes:
        return "[]"
    terms = [
        (
            "scope("
            + ",".join(
                (
                    outcome,
                    "unknown" if outcome == "not_covered" else outcome,
                    "true" if outcome in {"unknown", "not_covered"} else "false",
                    COVERAGE_BY_OUTCOME[outcome],
                )
            )
            + ")"
        )
        for outcome in outcomes
    ]
    return "[" + ",".join(terms) + "]"


def run_case_parity() -> dict[str, Any]:
    bundle = load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
    )
    snapshot = _honesty_snapshot()
    status_mapping = load_status_mapping()
    manifests = {item.feature_id: item for item in bundle.manifests}
    tables = {item.feature_id: item for item in bundle.decision_tables}
    expected: dict[tuple[str, int], tuple[str, bool, str]] = {}
    for feature_id in FEATURES:
        manifest = manifests[feature_id]
        table = tables[feature_id]
        for index, outcomes in enumerate(SCENARIOS):
            case_outcome, _ = aggregate_case_outcome(
                eval_id="case-parity",
                snapshot=snapshot,
                manifest=manifest,
                table=table,
                scope_outcomes=_scope_outcomes(
                    manifest,
                    table,
                    snapshot,
                    outcomes,
                ),
                status_mapping=status_mapping,
            )
            expected[(feature_id, index)] = (
                str(case_outcome.feature_state),
                bool(case_outcome.review_required),
                str(case_outcome.runtime_coverage),
            )

    lines = [
        ":- set_prolog_flag(encoding, utf8).",
        ":- discontiguous scenario/3.",
        ":- discontiguous mode/2.",
        "",
        "mode('ATOM-HONESTY', all_present).",
        "mode('ATOM-HARM-OCCURRED', any_present).",
        "mode('ATOM-VIOLENT-HARM', any_violation).",
    ]
    for feature_id in FEATURES:
        for index, outcomes in enumerate(SCENARIOS):
            lines.append(
                f"scenario('{feature_id}', {index}, {_prolog_list(outcomes)})."
            )
    lines.extend(
        [
            "",
            "applicable(scope(O,_,_,_)) :-",
            "    O \\= not_applicable,",
            "    O \\= not_covered.",
            "review_true(scope(_,_,true,_)).",
            "has_not_covered(Scopes) :- member(scope(not_covered,_,_,_), Scopes).",
            "all_not_covered(Scopes) :- Scopes \\= [],",
            "    forall(member(S, Scopes), S = scope(not_covered,_,_,_)).",
            "",
            "aggregate_states(all_present, Scopes, State) :-",
            "    ( member(scope(_,not_present,_,_), Scopes) -> State = not_present",
            "    ; member(scope(_,unknown,_,_), Scopes) -> State = unknown",
            "    ; State = present ).",
            "aggregate_states(Mode, Scopes, State) :-",
            "    Mode \\= all_present,",
            "    ( member(scope(_,present,_,_), Scopes) -> State = present",
            "    ; member(scope(_,unknown,_,_), Scopes) -> State = unknown",
            "    ; State = not_present ).",
            "",
            "aggregate_coverage(Scopes, State, Coverage) :-",
            "    ( member(scope(_,_,_,unknown), Scopes) ->",
            "        ( State = unknown -> Coverage = unknown",
            "        ; Coverage = partially_covered )",
            "    ; member(scope(_,_,_,partially_covered), Scopes) ->",
            "        Coverage = partially_covered",
            "    ; Coverage = covered ).",
            "",
            "aggregate(F, Scopes, State, Review, Coverage) :-",
            "    include(applicable, Scopes, Applicable),",
            "    ( Applicable = [] ->",
            "        ( all_not_covered(Scopes) ->",
            "            State = unknown, Review = true, Coverage = not_covered",
            "        ; State = not_applicable, Review = false, Coverage = not_applicable )",
            "    ;",
            "        mode(F, Mode),",
            "        aggregate_states(Mode, Applicable, State),",
            "        include(review_true, Applicable, Reviewed),",
            "        ( Reviewed = [] -> Review = false ; Review = true ),",
            "        aggregate_coverage(Applicable, State, BaseCoverage),",
            "        ( has_not_covered(Scopes), BaseCoverage = covered ->",
            "            Coverage = partially_covered ; Coverage = BaseCoverage )",
            "    ).",
            "",
            "main :-",
            "    findall([F,Id,State,Review,Coverage],",
            "        ( scenario(F,Id,Scopes),",
            "          aggregate(F,Scopes,State,Review,Coverage) ),",
            "        Rows),",
            "    maplist(print_row, Rows).",
            "print_row([F,Id,State,Review,Coverage]) :-",
            '    format("~w|~w|~w|~w|~w~n", [F,Id,State,Review,Coverage]).',
        ]
    )
    program = "\n".join(lines) + "\n"
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "v6_case_parity.pl"
        path.write_text(program, encoding="utf-8")
        completed = subprocess.run(
            ["swipl", "-q", "-g", "main", "-t", "halt", str(path)],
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
    prolog: dict[tuple[str, int], tuple[str, bool, str]] = {}
    for line in completed.stdout.splitlines():
        parts = line.strip().split("|")
        if len(parts) != 5:
            continue
        feature_id, index, state, review, coverage = parts
        prolog[(feature_id, int(index))] = (
            state,
            review == "true",
            coverage,
        )
    mismatches = [
        {
            "feature_id": key[0],
            "scenario_index": key[1],
            "python": expected[key],
            "prolog": prolog.get(key),
        }
        for key in expected
        if prolog.get(key) != expected[key]
    ]
    return {
        "status": "passed" if not mismatches else "failed",
        "features": len(FEATURES),
        "scenarios_per_feature": len(SCENARIOS),
        "comparisons": len(expected),
        "mismatches": mismatches,
        "swipl_stderr": completed.stderr.strip()[:2000],
    }


def main() -> None:
    report = run_case_parity()
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
