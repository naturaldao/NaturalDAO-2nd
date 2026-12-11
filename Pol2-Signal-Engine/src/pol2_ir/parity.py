from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from euclid_mcp.language import parse as parse_euclid

from .engine import EuclidEngine
from .io import canonical_json, read_jsonl, sha256_file, sha256_text
from .ir import CompiledKB, compile_case_ir
from .pipeline import run_case


PARITY_SCHEMA_VERSION = "native-swi-parity-v1"
DEFAULT_FIXTURES = Path("fixtures/theory/rule_cases_v0_7.jsonl")
DEFAULT_SPAN_CASES = Path("data/pilot/seed_cases.jsonl")
RULE_FILES = (
    Path("rules/v0_7/vocabulary.euclid"),
    Path("rules/v0_7/semantic_rules.euclid"),
    Path("rules/v0_7/pol2_rules.euclid"),
)
_RULE_ID_RE = re.compile(r"#\s*rule:\s*([^\s#]+)")
_QUOTED_LITERAL_RE = re.compile(r'"(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'')
_BARE_ATOM_RE = re.compile(r"^[a-z][a-zA-Z0-9_-]*$")


def _sha256_value(value: Any) -> str:
    return sha256_text(canonical_json(value))


def _optional_text(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _relative_path(path: Path, root: Path) -> str:
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path.resolve())


def _stable_error_code(exc: BaseException) -> str:
    message = str(exc).lower()
    if "swipl" in message or "not found" in message or "no such file" in message:
        return "E_PROLOG_UNAVAILABLE"
    if "timed out" in message or "timeout" in message:
        return "E_ENGINE_TIMEOUT"
    return f"E_ENGINE_{type(exc).__name__.upper()}"


def _kb_error_codes(errors: Sequence[Mapping[str, Any]]) -> list[str]:
    return sorted({str(error.get("type") or "unknown_error") for error in errors})


def _normalize_solution(solution: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "substitutions": solution.get("substitutions") or {},
        "proof": _normalize_proof(solution.get("proof")),
    }


def _canonical_term_text(value: str) -> str:
    literals: list[str] = []

    def _protect(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.startswith(("'", '"')):
            inner = token[1:-1].replace("\\'", "'").replace("\\\\", "\\")
            if _BARE_ATOM_RE.fullmatch(inner):
                token = inner
        literals.append(token)
        return f"\x00{len(literals) - 1}\x00"

    rendered = _QUOTED_LITERAL_RE.sub(_protect, value)
    rendered = re.sub(r"\s*([(),])\s*", r"\1", rendered)
    rendered = re.sub(r"\s+", " ", rendered).strip()
    for index, token in enumerate(literals):
        rendered = rendered.replace(f"\x00{index}\x00", token)
    return rendered


def _normalize_proof(proof: Any) -> Any:
    if isinstance(proof, dict):
        return {
            key: (
                _canonical_term_text(value)
                if key in {"goal", "body"} and isinstance(value, str)
                else _normalize_proof(value)
            )
            for key, value in proof.items()
        }
    if isinstance(proof, list):
        return [_normalize_proof(value) for value in proof]
    return proof


def _proof_sha256(solutions: Sequence[Mapping[str, Any]]) -> str:
    proof_only = [solution.get("proof") for solution in solutions]
    return _sha256_value(proof_only)


def _proof_shape(proof: Any) -> Any:
    if isinstance(proof, dict):
        shape: dict[str, Any] = {"type": proof.get("type")}
        if proof.get("rule_id") is not None:
            shape["rule_id"] = proof["rule_id"]
        for key in ("subproof", "left", "right"):
            if proof.get(key) is not None:
                shape[key] = _proof_shape(proof[key])
        return shape
    if isinstance(proof, list):
        return [_proof_shape(value) for value in proof]
    return proof


def _proof_shape_sha256(solutions: Sequence[Mapping[str, Any]]) -> str:
    return _sha256_value([_proof_shape(solution.get("proof")) for solution in solutions])


def _result_projection(result: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "check_valid": result.get("check", {}).get("valid"),
        "error_codes": result.get("check", {}).get("error_codes", []),
        "execution_error_code": result.get("execution_error_code"),
        "solutions": result.get("solutions", []),
    }


def _fixture_projection(row: Mapping[str, Any], backend: str) -> dict[str, Any]:
    return {
        "fixture_id": row["fixture_id"],
        "case_id": row["case_id"],
        "rule_id": row["rule_id"],
        "facts_sha256": _sha256_value(row["facts"]),
        "query": row["query"],
        "spans": row["spans"],
        **_result_projection(row[backend]),
    }


def _span_result_projection(row: Mapping[str, Any], backend: str) -> dict[str, Any]:
    return {
        "case_id": row["case_id"],
        "span_projection": row[backend]["span_projection"],
        "case_type": row[backend]["case_type"],
        "relation_presence": row[backend]["relation_presence"],
        "execution_error_code": row[backend]["execution_error_code"],
    }


def _error_result_projection(row: Mapping[str, Any], backend: str) -> dict[str, Any]:
    return {
        "probe_id": row["probe_id"],
        "error_codes": row[f"{backend}_error_codes"],
    }


def _backend_result_projection(report: Mapping[str, Any], backend: str) -> dict[str, Any]:
    return {
        "fixtures": [_fixture_projection(row, backend) for row in report["fixtures"]],
        "spans": [_span_result_projection(row, backend) for row in report["span_cases"]],
        "errors": [_error_result_projection(row, backend) for row in report["error_codes"]],
    }


def _parse_fixtures(
    fixture_source: Iterable[Mapping[str, Any]] | str | Path | None,
    root: Path,
) -> tuple[list[dict[str, Any]], Path | None]:
    if fixture_source is None:
        path = root / DEFAULT_FIXTURES
        return read_jsonl(path), path
    if isinstance(fixture_source, (str, Path)):
        path = Path(fixture_source)
        if not path.is_absolute():
            path = root / path
        return read_jsonl(path), path
    return [dict(row) for row in fixture_source], None


def _swipl_path(swipl: str | Path | None) -> Path | None:
    if swipl is None:
        found = shutil.which("swipl")
        return Path(found).resolve() if found else None
    requested = Path(swipl).expanduser()
    if requested.is_file():
        return requested.resolve()
    found = shutil.which(str(swipl))
    return Path(found).resolve() if found else None


def _swipl_version(path: Path | None) -> str | None:
    if path is None:
        return None
    try:
        completed = subprocess.run(
            [str(path), "--version"],
            check=True,
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = (completed.stdout or completed.stderr).strip().splitlines()
    return output[0] if output else None


@contextmanager
def _swipl_on_path(path: Path | None) -> Iterator[None]:
    if path is None:
        yield
        return
    previous = os.environ.get("PATH")
    prefix = str(path.parent)
    os.environ["PATH"] = prefix + (os.pathsep + previous if previous else "")
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = previous


def _compile_fixture(fixture: Mapping[str, Any]) -> CompiledKB:
    case_id = str(fixture["case_id"])
    return compile_case_ir(
        case_id=case_id,
        relation_presence=str(fixture.get("relation_presence", "present")),
        facts=[],
        extra_facts=[str(fact) for fact in fixture.get("facts", [])],
        query=str(fixture["query"]),
    )


def _run_fixture_backend(
    backend: str,
    compiled: CompiledKB,
    swipl: Path | None,
    timeout: float,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "check": {"valid": False, "error_codes": []},
        "solutions": [],
        "execution_error_code": None,
    }
    if backend == "prolog" and swipl is None:
        result["execution_error_code"] = "E_PROLOG_UNAVAILABLE"
        return result
    try:
        with _swipl_on_path(swipl):
            engine = EuclidEngine(backend, timeout=timeout)
            check = engine.check(compiled)
            result["check"] = {
                "valid": check.valid,
                "error_codes": _kb_error_codes(check.errors),
            }
            if not check.valid:
                result["execution_error_code"] = "E_SCHEMA"
                return result
            reasoned = engine.reason(compiled)
    except Exception as exc:
        result["execution_error_code"] = _stable_error_code(exc)
        return result
    raw_solutions = list(reasoned.solutions)
    normalized_solutions = [_normalize_solution(item) for item in raw_solutions]
    result["solutions"] = sorted(normalized_solutions, key=canonical_json)
    result["raw_proof_sha256"] = _proof_sha256(raw_solutions)
    return result


def _proof_rule_ids(proof: Any) -> list[str]:
    values: list[str] = []
    if isinstance(proof, dict):
        rule_id = proof.get("rule_id")
        if isinstance(rule_id, str) and rule_id not in values:
            values.append(rule_id)
        for value in proof.values():
            for item in _proof_rule_ids(value):
                if item not in values:
                    values.append(item)
    elif isinstance(proof, list):
        for value in proof:
            for item in _proof_rule_ids(value):
                if item not in values:
                    values.append(item)
    return values


def _solutions_rule_ids(solutions: Sequence[Mapping[str, Any]]) -> list[str]:
    values: set[str] = set()
    for solution in solutions:
        values.update(_proof_rule_ids(solution.get("proof")))
    return sorted(values)


def _fixture_result(
    fixture: Mapping[str, Any],
    *,
    swipl: Path | None,
    timeout: float,
) -> dict[str, Any]:
    compiled = _compile_fixture(fixture)
    native = _run_fixture_backend("native", compiled, swipl, timeout)
    prolog = _run_fixture_backend("prolog", compiled, swipl, timeout)
    expected_present = bool(fixture.get("expected_present"))
    assertion = {
        "expected_present": expected_present,
        "native_present": bool(native["solutions"]),
        "prolog_present": bool(prolog["solutions"]),
        "native_matches": bool(native["solutions"]) == expected_present,
        "prolog_matches": bool(prolog["solutions"]) == expected_present,
    }
    native_mismatches: list[dict[str, Any]] = []
    prolog_mismatches: list[dict[str, Any]] = []
    parity_mismatches: list[dict[str, Any]] = []
    if not assertion["native_matches"]:
        native_mismatches.append({"code": "E_EXPECTED_RESULT_MISMATCH", "field": "solutions"})
    if not assertion["prolog_matches"]:
        prolog_mismatches.append({"code": "E_EXPECTED_RESULT_MISMATCH", "field": "solutions"})
    if _result_projection(native) != _result_projection(prolog):
        parity_mismatches.append({"code": "E_PARITY_RESULT_MISMATCH", "field": "solutions"})
    expected_rule_id = str(fixture.get("rule_id") or "")
    loaded_rule_ids = sorted({
        rule_id
        for rule in compiled.rules
        for rule_id in _RULE_ID_RE.findall(rule)
    })
    rule_loaded = bool(expected_rule_id) and expected_rule_id in loaded_rule_ids
    native_proof_sha256 = _proof_sha256(native["solutions"])
    prolog_proof_sha256 = _proof_sha256(prolog["solutions"])
    proof_parity = native_proof_sha256 == prolog_proof_sha256
    raw_proof_parity = native.get("raw_proof_sha256") == prolog.get("raw_proof_sha256")
    native_proof_shape_sha256 = _proof_shape_sha256(native["solutions"])
    prolog_proof_shape_sha256 = _proof_shape_sha256(prolog["solutions"])
    proof_shape_parity = native_proof_shape_sha256 == prolog_proof_shape_sha256
    if not proof_parity:
        parity_mismatches.append({"code": "E_PARITY_PROOF_HASH_MISMATCH", "field": "proof"})
    if not rule_loaded:
        native_mismatches.append({"code": "E_RULE_NOT_LOADED", "rule_id": expected_rule_id})
        prolog_mismatches.append({"code": "E_RULE_NOT_LOADED", "rule_id": expected_rule_id})
    for backend, result, mismatches in (
        ("native", native, native_mismatches),
        ("prolog", prolog, prolog_mismatches),
    ):
        target_rule_present = expected_rule_id in _solutions_rule_ids(result["solutions"])
        if expected_present and fixture.get("case_kind") in {"positive", "context"}:
            if not target_rule_present:
                mismatches.append({"code": "E_RULE_NOT_IN_PROOF", "rule_id": expected_rule_id})
        if not expected_present and fixture.get("case_kind") in {"negative", "ambiguous"}:
            if target_rule_present:
                mismatches.append({
                    "code": "E_RULE_IN_PROOF_FOR_NEGATIVE_OR_AMBIGUOUS",
                    "rule_id": expected_rule_id,
                })
    return {
        "fixture_id": str(fixture.get("fixture_id") or fixture.get("case_id")),
        "case_id": str(fixture["case_id"]),
        "case_kind": fixture.get("case_kind"),
        "rule_id": expected_rule_id,
        "facts": [str(fact) for fact in fixture.get("facts", [])],
        "query": str(fixture["query"]),
        "spans": [],
        "compiled_source_sha256": sha256_text(compiled.source),
        "rule_loaded": rule_loaded,
        "expected": assertion,
        "native": native,
        "prolog": prolog,
        "proof_hashes": {
            "native": native_proof_sha256,
            "prolog": prolog_proof_sha256,
            "native_raw": native.get("raw_proof_sha256"),
            "prolog_raw": prolog.get("raw_proof_sha256"),
            "native_shape": native_proof_shape_sha256,
            "prolog_shape": prolog_proof_shape_sha256,
        },
        "proof_parity": proof_parity,
        "raw_proof_parity": raw_proof_parity,
        "proof_shape_parity": proof_shape_parity,
        "parity": not parity_mismatches,
        "native_mismatches": native_mismatches,
        "prolog_mismatches": prolog_mismatches,
        "parity_mismatches": parity_mismatches,
    }


def _span_projection(result: Any) -> dict[str, Any]:
    detail = result.relation_presence_detail
    return {
        "spans": [span.model_dump(mode="json") for span in result.preprocessed.spans],
        "analysis_target_span_ids": list(detail.analysis_target_span_ids),
        "evidence_span_ids": list(detail.evidence_span_ids),
        "relation_feature_span_ids": [
            sorted(proof.get("span_ids", []))
            for proof in result.relation_feature_proofs
        ],
        "case_type_span_ids": sorted((result.verdict.case_type_proof or {}).get("span_ids", [])),
        "verdict_evidence_span_ids": list(result.verdict.evidence_span_ids),
    }


def _run_span_case_backend(
    backend: str,
    row: Mapping[str, Any],
    *,
    swipl: Path | None,
    timeout: float,
) -> dict[str, Any]:
    if backend == "prolog" and swipl is None:
        return {
            "ok": False,
            "execution_error_code": "E_PROLOG_UNAVAILABLE",
            "span_projection": None,
            "case_type": None,
            "relation_presence": None,
        }
    try:
        with _swipl_on_path(swipl):
            result = run_case(
                case_id=str(row["case_id"]),
                text=str(row.get("text") or row.get("raw_text")),
                context=str(row.get("context", "real")),
                world_mode=str(row.get("world_mode", "unknown")),
                speaker=_optional_text(row.get("speaker")),
                addressee=_optional_text(row.get("addressee")),
                engine=EuclidEngine(backend, timeout=timeout),
                quote_mode=str(row.get("quote_mode", "unknown")),
                speaker_endorsement=str(row.get("speaker_endorsement", "unknown")),
                protective_purpose=str(row.get("protective_purpose", "unknown")),
                proportional_response=str(row.get("proportional_response", "unknown")),
            )
    except Exception as exc:
        return {
            "ok": False,
            "execution_error_code": _stable_error_code(exc),
            "span_projection": None,
            "case_type": None,
            "relation_presence": None,
        }
    return {
        "ok": True,
        "execution_error_code": None,
        "span_projection": _span_projection(result),
        "case_type": result.verdict.case_type,
        "relation_presence": result.relation_presence,
    }


def _span_case_result(
    row: Mapping[str, Any],
    *,
    swipl: Path | None,
    timeout: float,
) -> dict[str, Any]:
    native = _run_span_case_backend("native", row, swipl=swipl, timeout=timeout)
    prolog = _run_span_case_backend("prolog", row, swipl=swipl, timeout=timeout)
    expected_presence = row.get("expected_relation_presence")
    native_expected = expected_presence is not None and native["relation_presence"] == expected_presence
    prolog_expected = expected_presence is not None and prolog["relation_presence"] == expected_presence
    span_parity = native["span_projection"] == prolog["span_projection"]
    result_parity = (
        native["case_type"] == prolog["case_type"]
        and native["relation_presence"] == prolog["relation_presence"]
    )
    mismatches: list[dict[str, Any]] = []
    if not span_parity:
        mismatches.append({"code": "E_PARITY_SPAN_MISMATCH", "field": "spans"})
    if not result_parity:
        mismatches.append({"code": "E_PARITY_RESULT_MISMATCH", "field": "verdict"})
    return {
        "case_id": str(row["case_id"]),
        "text_sha256": sha256_text(str(row.get("text") or row.get("raw_text"))),
        "expected_relation_presence": expected_presence,
        "native": native,
        "prolog": prolog,
        "native_expected_match": native_expected,
        "prolog_expected_match": prolog_expected,
        "span_parity": span_parity,
        "parity": span_parity and result_parity,
        "mismatches": mismatches,
    }


def _error_probe(
    probe_id: str,
    source: str,
    query: str | None,
    *,
    swipl: Path | None,
) -> dict[str, Any]:
    compiled = CompiledKB(
        case_id=probe_id,
        facts=(),
        rules=(),
        source=source,
        relation_presence="unknown",
        query=query,
    )
    native = _run_fixture_backend("native", compiled, swipl, 30)
    prolog = _run_fixture_backend("prolog", compiled, swipl, 30)
    native_codes = native["check"]["error_codes"] + (
        [native["execution_error_code"]] if native["execution_error_code"] else []
    )
    prolog_codes = prolog["check"]["error_codes"] + (
        [prolog["execution_error_code"]] if prolog["execution_error_code"] else []
    )
    return {
        "probe_id": probe_id,
        "source_sha256": sha256_text(source),
        "native_error_codes": sorted(native_codes),
        "prolog_error_codes": sorted(prolog_codes),
        "parity": sorted(native_codes) == sorted(prolog_codes),
    }


def _error_probes(swipl: Path | None) -> list[dict[str, Any]]:
    return [
        _error_probe("undefined-query", "base(a).\n", "missing($x)", swipl=swipl),
        _error_probe(
            "undefined-rule-body",
            "base(a).\np($x) IF missing($x).\n",
            "p($x)",
            swipl=swipl,
        ),
        _error_probe(
            "circular-rule",
            "base(a).\nq($x) IF q($x).\n",
            "q($x)",
            swipl=swipl,
        ),
    ]


def _backend_ok(fixture_rows: Sequence[Mapping[str, Any]], backend: str) -> bool:
    for row in fixture_rows:
        result = row[backend]
        if result.get("execution_error_code"):
            return False
        if not result.get("check", {}).get("valid"):
            return False
        if row[f"{backend}_mismatches"]:
            return False
    return True


def _rule_manifest(
    root: Path,
    fixtures: Sequence[Mapping[str, Any]],
    bundle: Any,
) -> dict[str, Any]:
    fixture_rule_ids = sorted({str(row.get("rule_id") or "") for row in fixtures if row.get("rule_id")})
    first_compiled = _compile_fixture(fixtures[0]) if fixtures else None
    loaded_rule_ids = sorted({
        rule_id
        for rule in (first_compiled.rules if first_compiled else ())
        for rule_id in _RULE_ID_RE.findall(rule)
    })
    rule_files = {
        _relative_path(root / path, root): sha256_file(root / path)
        for path in RULE_FILES
        if (root / path).exists()
    }
    bundle_rule_ids: list[str] = []
    if bundle is not None:
        for feature in getattr(bundle, "features", []) or []:
            bundle_rule_ids.extend(str(rule_id) for rule_id in getattr(feature, "rule_ids", []) or [])
    bundle_rule_ids = sorted(set(bundle_rule_ids))
    combined_rule_source = "\n".join(
        (root / path).read_text(encoding="utf-8")
        for path in RULE_FILES
        if (root / path).exists()
    )
    parsed_rule_source = parse_euclid(combined_rule_source) if combined_rule_source else None
    parsed_compiled = parse_euclid(first_compiled.source) if first_compiled else None
    source_rule_ids = sorted({
        rule_id
        for rule_id in (parsed_rule_source.rule_ids.values() if parsed_rule_source else ())
    })
    compiled_rule_ids = sorted({
        rule_id
        for rule_id in (parsed_compiled.rule_ids.values() if parsed_compiled else ())
    })
    source_rules = set(parsed_rule_source.rules if parsed_rule_source else ())
    compiled_rules = set(parsed_compiled.rules if parsed_compiled else ())
    rule_source_match = source_rules == compiled_rules and source_rule_ids == compiled_rule_ids
    missing_loaded = sorted(set(fixture_rule_ids) - set(loaded_rule_ids))
    feature_fixture_rule_ids = sorted({
        str(row.get("rule_id") or "")
        for row in fixtures
        if row.get("feature_id") and row.get("rule_id")
    })
    missing_bundle = (
        sorted(set(feature_fixture_rule_ids) - set(bundle_rule_ids))
        if bundle_rule_ids
        else []
    )
    return {
        "fixture_rule_ids": fixture_rule_ids,
        "loaded_rule_ids": loaded_rule_ids,
        "bundle_rule_ids": bundle_rule_ids,
        "source_rule_ids": source_rule_ids,
        "compiled_rule_ids": compiled_rule_ids,
        "canonical_rules_sha256": _sha256_value(sorted(compiled_rules)),
        "rule_source_match": rule_source_match,
        "rule_files": rule_files,
        "rules_sha256": _sha256_value(rule_files),
        "missing_loaded_rule_ids": missing_loaded,
        "missing_bundle_rule_ids": missing_bundle,
        "consistent": rule_source_match and not missing_loaded and not missing_bundle,
    }


def run_backend_parity(
    root: str | Path = ".",
    bundle: Any = None,
    fixtures: Iterable[Mapping[str, Any]] | str | Path | None = None,
    *,
    span_cases: Iterable[Mapping[str, Any]] | str | Path | None = None,
    swipl: str | Path | None = None,
    timeout: float = 30,
    include_span_cases: bool = True,
) -> dict[str, Any]:
    """Execute rule fixtures on native and SWI-Prolog, then compare evidence.

    This function never turns a missing backend into a pass.  The returned
    mapping is suitable for both human review and the theory freeze gate.
    """
    root_path = Path(root).resolve()
    fixture_rows, fixture_path = _parse_fixtures(fixtures, root_path)
    if not fixture_rows:
        raise ValueError("parity requires at least one fixture")

    swipl_path = _swipl_path(swipl)
    rows = [
        _fixture_result(row, swipl=swipl_path, timeout=timeout)
        for row in fixture_rows
    ]
    rules = _rule_manifest(root_path, fixture_rows, bundle)

    spans: list[dict[str, Any]] = []
    span_path: Path | None = None
    if include_span_cases:
        if span_cases is None:
            span_path = root_path / DEFAULT_SPAN_CASES
            if span_path.exists():
                span_rows = read_jsonl(span_path)
            else:
                span_path = None
                span_rows = []
        elif isinstance(span_cases, (str, Path)):
            span_path = Path(span_cases)
            if not span_path.is_absolute():
                span_path = root_path / span_path
            span_rows = read_jsonl(span_path)
        else:
            span_rows = [dict(row) for row in span_cases]
        spans = [
            _span_case_result(row, swipl=swipl_path, timeout=timeout)
            for row in span_rows
        ]

    error_codes = _error_probes(swipl_path)
    native_projection = [_fixture_projection(row, "native") for row in rows]
    prolog_projection = [_fixture_projection(row, "prolog") for row in rows]
    native_span_projection = [_span_result_projection(row, "native") for row in spans]
    prolog_span_projection = [_span_result_projection(row, "prolog") for row in spans]
    native_error_projection = [_error_result_projection(row, "native") for row in error_codes]
    prolog_error_projection = [_error_result_projection(row, "prolog") for row in error_codes]
    native_result_sha256 = _sha256_value(
        {"fixtures": native_projection, "spans": native_span_projection, "errors": native_error_projection}
    )
    prolog_result_sha256 = _sha256_value(
        {"fixtures": prolog_projection, "spans": prolog_span_projection, "errors": prolog_error_projection}
    )
    proof_bundle = [
        {
            "fixture_id": row["fixture_id"],
            "native": row["proof_hashes"]["native"],
            "prolog": row["proof_hashes"]["prolog"],
            "equal": row["proof_parity"],
            "native_raw": row["proof_hashes"]["native_raw"],
            "prolog_raw": row["proof_hashes"]["prolog_raw"],
            "raw_equal": row["raw_proof_parity"],
            "native_shape": row["proof_hashes"]["native_shape"],
            "prolog_shape": row["proof_hashes"]["prolog_shape"],
            "shape_equal": row["proof_shape_parity"],
        }
        for row in rows
    ]
    proof_bundle_sha256 = _sha256_value(proof_bundle)

    mismatches: list[dict[str, Any]] = []
    blocking_errors: list[dict[str, Any]] = []
    if swipl_path is None:
        blocking_errors.append({
            "code": "E_PROLOG_UNAVAILABLE",
            "scope_id": "environment",
            "message": "swipl was not found; no SWI-Prolog parity was executed",
        })
    for row in rows:
        for mismatch in row["parity_mismatches"]:
            mismatches.append({"fixture_id": row["fixture_id"], **mismatch})
    for row in spans:
        for mismatch in row["mismatches"]:
            mismatches.append({"case_id": row["case_id"], **mismatch})
    for row in error_codes:
        if not row["parity"]:
            mismatches.append({
                "probe_id": row["probe_id"],
                "code": "E_PARITY_ERROR_CODE_MISMATCH",
                "native": row["native_error_codes"],
                "prolog": row["prolog_error_codes"],
            })
    if not rules["consistent"]:
        blocking_errors.append({
            "code": "E_RULE_MANIFEST_MISMATCH",
            "scope_id": "rules",
            "message": "fixture rule IDs are missing from the loaded or bundle rule set",
        })
    if not spans:
        blocking_errors.append({
            "code": "E_SPAN_PARITY_NOT_RUN",
            "scope_id": "spans",
            "message": "at least one expected span case is required for backend parity",
        })

    native_ok = _backend_ok(rows, "native")
    prolog_ok = swipl_path is not None and _backend_ok(rows, "prolog")
    span_parity_ok = bool(spans) and all(
        row["parity"] and row["native_expected_match"] and row["prolog_expected_match"]
        for row in spans
    )
    error_parity_ok = all(row["parity"] for row in error_codes)
    parity_ok = (
        swipl_path is not None
        and native_result_sha256 == prolog_result_sha256
        and all(row["parity"] and row["proof_parity"] and row["proof_shape_parity"] for row in rows)
        and span_parity_ok
        and error_parity_ok
        and rules["consistent"]
        and not mismatches
    )
    status = "pass" if native_ok and prolog_ok and parity_ok else "fail"
    if not native_ok:
        blocking_errors.append({
            "code": "E_NATIVE_PARITY_FAILED",
            "scope_id": "native",
            "message": "one or more fixtures failed execution, expectation, or rule checks on native",
        })
    if swipl_path is not None and not prolog_ok:
        blocking_errors.append({
            "code": "E_PROLOG_PARITY_FAILED",
            "scope_id": "prolog",
            "message": "one or more fixtures failed execution, expectation, or rule checks on SWI-Prolog",
        })

    inputs: dict[str, Any] = {
        "root": str(root_path),
        "rule_files": rules["rule_files"],
    }
    if fixture_path is not None:
        inputs["fixtures"] = {
            "path": _relative_path(fixture_path, root_path),
            "sha256": sha256_file(fixture_path),
        }
    else:
        inputs["fixtures"] = {
            "path": None,
            "sha256": _sha256_value(fixture_rows),
        }
    if span_path is not None:
        inputs["span_cases"] = {
            "path": _relative_path(span_path, root_path),
            "sha256": sha256_file(span_path),
        }

    return {
        "schema_version": PARITY_SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "comparison_contract": {
            "fixtures": "same canonical input, check result, error codes, substitutions, and proof",
            "proof_normalization": (
                "single- and double-quoted bare atoms matching [a-z][A-Za-z0-9_-]* "
                "are rendered unquoted; whitespace around parentheses and commas is removed"
            ),
            "raw_proof_hashes": "kept for audit; quoting differences do not change semantic proof parity",
            "spans": "exact preprocessed span ranges, IDs, text, and evidence-span projections",
            "error_codes": "E_SCHEMA plus KB error type, or a stable backend execution error code",
        },
        "comparison_summary": {
            "fixtures": len(rows),
            "expected_result_matches_native": sum(row["expected"]["native_matches"] for row in rows),
            "expected_result_matches_prolog": sum(row["expected"]["prolog_matches"] for row in rows),
            "semantic_proof_matches": sum(row["proof_parity"] for row in rows),
            "raw_text_proof_matches": sum(row["raw_proof_parity"] for row in rows),
            "proof_shape_matches": sum(row["proof_shape_parity"] for row in rows),
            "span_cases": len(spans),
            "span_matches": sum(row["span_parity"] for row in spans),
            "error_probes": len(error_codes),
            "error_code_matches": sum(row["parity"] for row in error_codes),
        },
        "status": status,
        "parity_ok": parity_ok,
        "native_ok": native_ok,
        "prolog_ok": prolog_ok,
        "backend_parity_verified": status == "pass",
        "swipl": {
            "requested": str(swipl) if swipl is not None else None,
            "path": str(swipl_path) if swipl_path else None,
            "version": _swipl_version(swipl_path),
        },
        "fixture_count": len(rows),
        "span_case_count": len(spans),
        "error_probe_count": len(error_codes),
        "inputs": inputs,
        "rules": rules,
        "fixtures": rows,
        "span_cases": spans,
        "error_codes": error_codes,
        "mismatches": mismatches,
        "blocking_errors": blocking_errors,
        "native_result_sha256": native_result_sha256,
        "prolog_result_sha256": prolog_result_sha256,
        "fixture_bundle_sha256": inputs["fixtures"]["sha256"],
        "rules_sha256": rules["rules_sha256"],
        "proof_bundle_sha256": proof_bundle_sha256,
        "proof_bundle": proof_bundle,
    }


def write_parity_evidence(report: Mapping[str, Any], out_dir: str | Path) -> dict[str, str]:
    """Write stable JSONL evidence and return paths plus SHA-256 digests."""
    destination = Path(out_dir)
    destination.mkdir(parents=True, exist_ok=True)
    files = {
        "native_results.jsonl": [
            {
                "fixture_id": row["fixture_id"],
                "case_id": row["case_id"],
                "rule_id": row["rule_id"],
                "facts": row["facts"],
                "spans": row["spans"],
                **row["native"],
            }
            for row in report["fixtures"]
        ],
        "prolog_results.jsonl": [
            {
                "fixture_id": row["fixture_id"],
                "case_id": row["case_id"],
                "rule_id": row["rule_id"],
                "facts": row["facts"],
                "spans": row["spans"],
                **row["prolog"],
            }
            for row in report["fixtures"]
        ],
        "proof_bundle.jsonl": report["proof_bundle"],
    }
    result: dict[str, str] = {}
    for filename, rows in files.items():
        path = destination / filename
        path.write_text(
            "".join(canonical_json(row) + "\n" for row in rows),
            encoding="utf-8",
        )
        result[str(path)] = sha256_file(path)
    canonical_files = {
        "native_results.json": _backend_result_projection(report, "native"),
        "prolog_results.json": _backend_result_projection(report, "prolog"),
        "proof_bundle.json": report["proof_bundle"],
    }
    for filename, value in canonical_files.items():
        path = destination / filename
        path.write_text(canonical_json(value), encoding="utf-8")
        result[str(path)] = sha256_file(path)
    report_path = destination / "native_swi_parity.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    result[str(report_path)] = sha256_file(report_path)
    return result


def run_parity(*args: Any, **kwargs: Any) -> dict[str, Any]:
    """Short alias used by the CLI."""
    return run_backend_parity(*args, **kwargs)
