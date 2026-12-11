#!/usr/bin/env python3
"""Run an auditable, live-call-only PoL2 v6 real-model batch."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Sequence

import yaml

from pol2_ir.io import read_jsonl, sha256_file
from pol2_ir.llm_adapter import HttpJsonTransport
from pol2_ir.v6.e2e import (
    V6Adapters,
    _observation_is_degraded,
    default_case_context,
    run_v6_case,
)
from pol2_ir.v6.feature_manifest import load_decision_table
from pol2_ir.v6.model_runtime import (
    DeepSeekCompatibleAdapter,
    create_deepseek_adapter,
    preflight_model,
)
from pol2_ir.v6.release_evidence import COLLECTION_ROOTS, collect_tree_binding


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CASES = ROOT / "fixtures/v6/real_batch/cases_20261205.yaml"
DEFAULT_PROFILE = "deepseek-opencodex"
REQUIRED_REQUEST_MODEL = "deepseek-flash"
REQUIRED_RESPONSE_MODEL = "deepseek-flash"


def degraded_observation_signal_is_safe(result: Any) -> bool:
    signal = getattr(result, "pol2_signal", None)
    return bool(
        signal is not None
        and str(getattr(signal, "signal", "")) == "unknown"
        and getattr(signal, "review_required", False) is True
    )


PASS_NAMES = ("pass0", "pass1", "pass2")
ALLOWED_SIGNALS = {
    "love2_signal",
    "neutral",
    "absent",
    "unknown",
    "not_covered",
    "hate2_signal",
}
SUMMARY_SCHEMA_VERSION = "pol2-v6-real-batch-summary-v1"
RETRYABLE_CASE_ERRORS = {
    "E_MODEL_HTTP",
    "E_MODEL_HTTP_408",
    "E_MODEL_HTTP_429",
    "E_MODEL_HTTP_500",
    "E_MODEL_HTTP_502",
    "E_MODEL_HTTP_503",
    "E_MODEL_HTTP_504",
    "E_MODEL_TIMEOUT",
    "E_OBSERVATION_DEGRADED",
}
RETRYABLE_MODEL_OUTPUT_ERRORS = {
    "E_SEGMENTATION_FAILED",
    "E_MODEL_OUTPUT_INVALID",
    "E_MODEL_RESPONSE_JSON",
}
RETRYABLE_MODEL_OUTPUT_MESSAGES = (
    "multi-segment evidence lacks a discourse relation closure",
    "utterance evidence source does not exist in segmentation",
    "E_PASS0_SCHEMA",
    "E_PASS1_SCHEMA",
    "E_PASS2_SCHEMA",
    "E_PASS0_FULL_SCHEMA",
    "E_PASS1_FULL_SCHEMA",
    "E_PASS2_FULL_SCHEMA",
    "E_OBSERVATION_SCHEMA",
    "E_NORMALIZATION_SCHEMA",
    "field path references an unknown",
    "event utterance is outside segmentation",
    "condition expression references missing conditions",
    "evidence known_at is earlier than source_known_at",
    "evidence observed_at",
)
RUNTIME_BINDING_KEYS = (
    "prompt",
    "schema",
    "registry",
    "dictionary",
    "table",
    "rule_groups",
    "source",
)
FROZEN_TIME_FIELDS = (
    "decision_time",
    "evidence_cutoff",
    "source_known_at",
)
V2_EXPECTATION_FIELDS = frozenset(
    {
        "expected_atom",
        "expected_decision_row",
        "expected_row_outcome",
        "expected_feature_state",
        "expected_coverage",
        "expected_signal_coverage",
        "required_fact_set",
        "required_fact_witnesses",
        "secondary_assertions",
        "signal_basis",
        "evidence_span",
    }
)
CONSENSUS_PASS_NAMES = ("pass1", "pass2")
CONSENSUS_UNRESOLVED_REASONS = frozenset(
    {
        "model_consensus_unresolved:pass1",
        "model_consensus_unresolved:pass2",
    }
)
CONSENSUS_FAIL_CLOSED_SIGNALS = frozenset({"unknown", "absent"})


class BatchContractError(RuntimeError):
    pass


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical_hash(payload: Any) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _load_cases(path: Path) -> list[dict[str, Any]]:
    if path.suffix.casefold() == ".jsonl":
        cases = read_jsonl(path)
    else:
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        cases = payload.get("cases") if isinstance(payload, dict) else None
    if not isinstance(cases, list) or not cases:
        raise ValueError("case file must contain a non-empty cases list")
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(cases):
        if not isinstance(item, dict):
            raise ValueError(f"case {index} must be an object")
        case_id = item.get("case_id")
        source_text = item.get("text")
        if not isinstance(case_id, str) or not case_id:
            raise ValueError(f"case {index} requires case_id")
        if case_id in seen:
            raise ValueError(f"duplicate case_id: {case_id}")
        if not isinstance(source_text, str) or not source_text.strip():
            raise ValueError(f"case {case_id} requires text")
        expected_signal = item.get("expected_signal")
        if expected_signal not in ALLOWED_SIGNALS:
            raise ValueError(
                f"case {case_id} has an invalid or missing expected_signal"
            )
        allowed_signals = item.get("allowed_signals") or [expected_signal]
        if (
            not isinstance(allowed_signals, list)
            or expected_signal not in allowed_signals
            or any(signal not in ALLOWED_SIGNALS for signal in allowed_signals)
        ):
            raise ValueError(f"case {case_id} has invalid allowed_signals")
        seen.add(case_id)
        loaded_case = dict(item)
        loaded_case.update(
            {
                "case_id": case_id,
                "text": source_text,
                "expected_signal": expected_signal,
                "allowed_signals": list(dict.fromkeys(allowed_signals)),
            }
        )
        result.append(loaded_case)
    return result


def _case_context(case: Mapping[str, Any]):
    time_kwargs = {
        key: case[key]
        for key in FROZEN_TIME_FIELDS
        if case.get(key) is not None
    }
    return default_case_context(case["text"], **time_kwargs)


def _adapters(profile: str, env_file: str | None) -> V6Adapters:
    return V6Adapters(
        pass0=create_deepseek_adapter(
            profile=profile, env_path=env_file, load_default_env=False
        ),
        pass1=create_deepseek_adapter(
            profile=profile, env_path=env_file, load_default_env=False
        ),
        pass2=create_deepseek_adapter(
            profile=profile, env_path=env_file, load_default_env=False
        ),
    )


def validate_profile_contract(
    preflight,
    *,
    expected_profile: str = DEFAULT_PROFILE,
) -> dict[str, Any]:
    if preflight.status != "READY":
        raise BatchContractError(
            f"model preflight failed: {preflight.status}: {preflight.detail}"
        )
    profile = dict(preflight.profile)
    checks = {
        "profile": profile.get("profile"),
        "request_model": profile.get("request_model"),
        "response_model": profile.get("response_model"),
        "model_id": profile.get("model_id"),
    }
    expected = {
        "profile": expected_profile,
        "request_model": REQUIRED_REQUEST_MODEL,
        "response_model": REQUIRED_RESPONSE_MODEL,
        "model_id": REQUIRED_RESPONSE_MODEL,
    }
    mismatches = {
        key: {"expected": value, "actual": checks[key]}
        for key, value in expected.items()
        if checks[key] != value
    }
    approved = profile.get("approved_response_models")
    if not isinstance(approved, list) or REQUIRED_RESPONSE_MODEL not in approved:
        mismatches["approved_response_models"] = {
            "expected_to_include": REQUIRED_RESPONSE_MODEL,
            "actual": approved,
        }
    if mismatches:
        raise BatchContractError(
            "model profile contract mismatch: "
            + json.dumps(mismatches, ensure_ascii=False, sort_keys=True)
        )
    return {
        "verified": True,
        "profile": expected_profile,
        "provider": profile.get("provider"),
        "endpoint": profile.get("endpoint"),
        "request_model": REQUIRED_REQUEST_MODEL,
        "response_model": REQUIRED_RESPONSE_MODEL,
        "approved_response_models": list(approved),
        "api_key_source": preflight.api_key_source,
    }


def _attempt_audit(adapter, *, pass_name: str) -> dict[str, Any]:
    attempts = list(getattr(adapter, "attempts", ()))
    prompts = list(getattr(adapter, "prompt_payloads", ()))
    metadata = dict(getattr(adapter, "metadata", {}))
    errors: list[str] = []
    if not isinstance(adapter, DeepSeekCompatibleAdapter):
        errors.append(
            f"{pass_name}: adapter type is not DeepSeekCompatibleAdapter"
        )
    if not isinstance(getattr(adapter, "transport", None), HttpJsonTransport):
        errors.append(f"{pass_name}: transport type is not HttpJsonTransport")
    if not attempts:
        errors.append(f"{pass_name}: no live model attempt was recorded")
    if len(prompts) != len(attempts):
        errors.append(
            f"{pass_name}: prompt count {len(prompts)} differs from attempt count {len(attempts)}"
        )
    for index, attempt in enumerate(attempts):
        prefix = f"{pass_name}[{index}]"
        if attempt.get("attempt_index") != index:
            errors.append(
                f"{prefix}: attempt_index={attempt.get('attempt_index')!r}"
            )
        if attempt.get("pass_kind") != pass_name:
            errors.append(f"{prefix}: pass_kind={attempt.get('pass_kind')!r}")
        if attempt.get("request_model") != REQUIRED_REQUEST_MODEL:
            errors.append(
                f"{prefix}: request_model={attempt.get('request_model')!r}"
            )
        if attempt.get("status") == "response_received":
            if attempt.get("response_model") != REQUIRED_RESPONSE_MODEL:
                errors.append(
                    f"{prefix}: response_model={attempt.get('response_model')!r}"
                )
            if attempt.get("http_status") != 200:
                errors.append(
                    f"{prefix}: successful response http_status={attempt.get('http_status')!r}"
                )
            if not attempt.get("raw_response_sha256"):
                errors.append(f"{prefix}: missing raw_response_sha256")
        if not attempt.get("prompt_sha256"):
            errors.append(f"{prefix}: missing prompt_sha256")
        if not attempt.get("chat_payload_sha256"):
            errors.append(f"{prefix}: missing chat_payload_sha256")
        if attempt.get("validation_status") not in {"valid", "invalid", "failed"}:
            errors.append(f"{prefix}: missing final validation_status")
    return {
        "pass": pass_name,
        "adapter": metadata.get("adapter"),
        "profile": metadata.get("profile"),
        "request_model": metadata.get("request_model"),
        "attempt_count": len(attempts),
        "prompt_count": len(prompts),
        "attempt_statuses": [item.get("status") for item in attempts],
        "request_models": sorted(
            {str(item.get("request_model")) for item in attempts}
        ),
        "response_models": sorted(
            {
                str(item.get("response_model"))
                for item in attempts
                if item.get("response_model") is not None
            }
        ),
        "http_statuses": [item.get("http_status") for item in attempts],
        "prompt_sha256s": [item.get("prompt_sha256") for item in attempts],
        "raw_response_sha256s": [
            item.get("raw_response_sha256") for item in attempts
        ],
        "attempt_ledger_sha256": _canonical_hash(attempts),
        "verified": not errors,
        "errors": errors,
    }


def audit_adapter_calls(adapters: V6Adapters, *, case_call_id: str) -> dict[str, Any]:
    passes = {
        pass_name: _attempt_audit(
            getattr(adapters, pass_name), pass_name=pass_name
        )
        for pass_name in PASS_NAMES
    }
    errors = [
        error for audit in passes.values() for error in audit["errors"]
    ]
    if not case_call_id:
        errors.append("case_call_id is empty")
    return {
        "case_call_id": case_call_id,
        "mode": "live_model_calls_only",
        "saved_snapshot_replay": False,
        "case_local_adapters": True,
        "passes": passes,
        "actual_attempt_count": sum(
            audit["attempt_count"] for audit in passes.values()
        ),
        "verified": not errors,
        "errors": errors,
    }


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _json_value(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _unique_json_values(values: Sequence[Any]) -> list[Any]:
    result: list[Any] = []
    seen: set[str] = set()
    for value in values:
        normalized = _json_value(value)
        key = json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        if key not in seen:
            seen.add(key)
            result.append(normalized)
    return result


def _feature_records(
    payload: Mapping[str, Any],
    record_name: str,
) -> list[dict[str, Any]]:
    evaluation = _as_mapping(payload.get("feature_evaluation"))
    records = _as_list(evaluation.get(record_name))
    if not records:
        records = _as_list(_as_mapping(payload.get("trace")).get(record_name))
    return [dict(item) for item in records if isinstance(item, Mapping)]


def _feature_record_ids(record: Mapping[str, Any]) -> list[str]:
    return [str(item) for item in _as_list(record.get("row_ids")) if item]


@lru_cache(maxsize=1)
def _decision_table_paths_by_id() -> dict[str, Path]:
    result: dict[str, Path] = {}
    for path in sorted((ROOT / "rules/v6/tables").glob("*.yaml")):
        payload = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(payload, Mapping):
            continue
        table_id = payload.get("decision_table_id")
        if isinstance(table_id, str) and table_id:
            result[table_id] = path
    return result


@lru_cache(maxsize=128)
def _decision_table_by_id(table_id: str):
    path = _decision_table_paths_by_id().get(table_id)
    return load_decision_table(path) if path is not None else None


def _collect_row_fact_semantics(
    expression,
    *,
    absent_facts: set[str],
    count_expressions: dict[str, list[dict[str, Any]]],
    negated: bool = False,
) -> None:
    op = str(expression.op)
    fact = expression.fact
    if op == "not":
        for argument in expression.args:
            _collect_row_fact_semantics(
                argument,
                absent_facts=absent_facts,
                count_expressions=count_expressions,
                negated=not negated,
            )
        return
    if op in {"and", "or"}:
        for argument in expression.args:
            _collect_row_fact_semantics(
                argument,
                absent_facts=absent_facts,
                count_expressions=count_expressions,
                negated=negated,
            )
        return
    if not fact:
        return
    if (op == "absent" and not negated) or (op == "exists" and negated):
        absent_facts.add(fact)
    if op in {"count_eq", "count_ge", "count_le"} and not negated:
        count_expressions.setdefault(fact, []).append(
            {"operator": op, "threshold": expression.threshold}
        )


def _matched_row_semantics(
    scope_outcomes: Sequence[Mapping[str, Any]],
    proofs: Sequence[Mapping[str, Any]],
    expected_decision_row: str | None,
) -> dict[str, Any]:
    if not expected_decision_row:
        return {
            "decision_table_ids": [],
            "row_ids": [],
            "row_types": [],
            "absent_fact_paths": [],
            "count_expressions": {},
        }
    table_ids = sorted(
        {
            str(item.get("decision_table_id"))
            for item in (*scope_outcomes, *proofs)
            if item.get("decision_table_id")
            and expected_decision_row in _feature_record_ids(item)
        }
    )
    absent_facts: set[str] = set()
    count_expressions: dict[str, list[dict[str, Any]]] = {}
    row_types: list[str] = []
    for table_id in table_ids:
        table = _decision_table_by_id(table_id)
        if table is None:
            continue
        row = next(
            (item for item in table.rows if item.row_id == expected_decision_row),
            None,
        )
        if row is None or row.when is None:
            continue
        row_types.append(str(row.row_type))
        _collect_row_fact_semantics(
            row.when,
            absent_facts=absent_facts,
            count_expressions=count_expressions,
        )
    return {
        "decision_table_ids": table_ids,
        "row_ids": [expected_decision_row] if table_ids else [],
        "row_types": sorted(set(row_types)),
        "absent_fact_paths": sorted(absent_facts),
        "count_expressions": {
            fact: _unique_json_values(expressions)
            for fact, expressions in sorted(count_expressions.items())
        },
    }


def _decision_row_evidence(
    scope_outcomes: Sequence[Mapping[str, Any]],
    proofs: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for source, records, id_field in (
        ("feature_proof", proofs, "proof_id"),
        ("feature_scope_outcome", scope_outcomes, "scope_outcome_id"),
    ):
        for record in records:
            record_id = str(record.get(id_field) or "")
            for row_id in _feature_record_ids(record):
                key = (
                    row_id,
                    str(record.get("table_outcome") or ""),
                    source,
                    record_id,
                )
                if key in seen:
                    continue
                seen.add(key)
                rows.append(
                    {
                        "row_id": row_id,
                        "table_outcome": record.get("table_outcome"),
                        "feature_state": record.get("feature_state"),
                        "runtime_coverage": record.get("runtime_coverage"),
                        "source": source,
                        "record_id": record_id,
                    }
                )
    return rows


def _proof_evidence_summary(
    scope_outcomes: Sequence[Mapping[str, Any]],
    proofs: Sequence[Mapping[str, Any]],
    supports: Sequence[Mapping[str, Any]] = (),
) -> dict[str, Any]:
    evidence_ids: list[str] = []
    field_witnesses: list[dict[str, Any]] = []
    required_fact_set_hashes: list[str] = []
    present_fact_paths: list[str] = []
    missing_fact_paths: list[str] = []
    for support in supports:
        present_fact_paths.extend(
            str(item)
            for item in _as_list(support.get("referenced_fact_paths"))
            if item
        )
        missing_fact_paths.extend(
            str(item)
            for item in _as_list(support.get("missing_fact_paths"))
            if item
        )
    for proof in proofs:
        evidence_ids.extend(
            str(item) for item in _as_list(proof.get("evidence_ids")) if item
        )
        if proof.get("required_fact_set_hash"):
            required_fact_set_hashes.append(str(proof["required_fact_set_hash"]))
        for field_ref in _as_list(proof.get("field_refs")):
            if not isinstance(field_ref, Mapping):
                continue
            field_evidence_ids = [
                str(item)
                for item in _as_list(field_ref.get("evidence_ids"))
                if item
            ]
            evidence_ids.extend(field_evidence_ids)
            present_fact_paths.extend(
                str(item)
                for item in _as_list(field_ref.get("field_paths"))
                if item
            )
            field_witnesses.append(
                {
                    "fact_ref": _json_value(field_ref.get("fact_ref")),
                    "fact_source": field_ref.get("fact_source"),
                    "view_id": field_ref.get("view_id"),
                    "field_paths": _as_list(field_ref.get("field_paths")),
                    "field_evidence_paths": _as_list(
                        field_ref.get("field_evidence_paths")
                    ),
                    "evidence_ids": field_evidence_ids,
                }
            )
    witness_summary = _unique_json_values(field_witnesses)
    normalized_missing_paths = sorted(set(missing_fact_paths))
    normalized_present_paths = sorted(
        set(present_fact_paths) - set(normalized_missing_paths)
    )
    return {
        "scope_outcome_ids": [
            str(item.get("scope_outcome_id"))
            for item in scope_outcomes
            if item.get("scope_outcome_id")
        ],
        "proof_ids": [
            str(item.get("proof_id")) for item in proofs if item.get("proof_id")
        ],
        "evidence_ids": sorted(set(evidence_ids)),
        "feature_support_ids": [
            str(item.get("support_id"))
            for item in supports
            if item.get("support_id")
        ],
        "present_fact_paths": normalized_present_paths,
        "missing_fact_paths": normalized_missing_paths,
        "field_witnesses": witness_summary,
        "fact_witnesses": witness_summary,
        "required_fact_set_hashes": sorted(set(required_fact_set_hashes)),
        "decision_rows": _decision_row_evidence(scope_outcomes, proofs),
    }


def _actual_feature_record(
    payload: Mapping[str, Any],
    feature_id: str,
    expected_decision_row: str | None,
) -> dict[str, Any]:
    case_outcomes = [
        item
        for item in _feature_records(payload, "feature_case_outcomes")
        if item.get("feature_id") == feature_id
    ]
    scope_outcomes = [
        item
        for item in _feature_records(payload, "feature_scope_outcomes")
        if item.get("feature_id") == feature_id
    ]
    proofs = [
        item
        for item in _feature_records(payload, "feature_proofs")
        if item.get("feature_id") == feature_id
    ]
    supports = [
        item
        for item in _feature_records(payload, "feature_supports")
        if item.get("feature_id") == feature_id
    ]
    coverage_inputs = [
        item
        for item in _feature_records(payload, "coverage_inputs")
        if item.get("feature_id") == feature_id
    ]
    if expected_decision_row:
        matched_supports = [
            item
            for item in supports
            if item.get("row_id") == expected_decision_row
        ]
        matched_scope_outcomes = [
            item
            for item in scope_outcomes
            if expected_decision_row in _feature_record_ids(item)
        ]
        matched_proofs = [
            item
            for item in proofs
            if expected_decision_row in _feature_record_ids(item)
        ]
    else:
        matched_supports = supports
        matched_scope_outcomes = scope_outcomes
        matched_proofs = proofs

    all_row_ids = sorted(
        {
            row_id
            for item in (*scope_outcomes, *proofs)
            for row_id in _feature_record_ids(item)
        }
    )
    matched_row_ids = sorted(
        {
            row_id
            for item in (*matched_scope_outcomes, *matched_proofs)
            for row_id in _feature_record_ids(item)
        }
    )
    evidence = _proof_evidence_summary(
        matched_scope_outcomes, matched_proofs, matched_supports
    )
    decision_row_semantics = _matched_row_semantics(
        matched_scope_outcomes,
        matched_proofs,
        str(expected_decision_row) if expected_decision_row else None,
    )
    row_outcomes = [
        str(item["table_outcome"])
        for item in evidence["decision_rows"]
        if item.get("table_outcome") is not None
    ]
    case_outcome = case_outcomes[0] if case_outcomes else {}
    selected_eval_id = case_outcome.get("eval_id")
    matched_coverage_inputs = [
        item
        for item in coverage_inputs
        if selected_eval_id is None or item.get("eval_id") == selected_eval_id
    ]
    return {
        "feature_id": feature_id,
        "feature_case_outcome_found": bool(case_outcomes),
        "feature_case_outcome_count": len(case_outcomes),
        "feature_case_outcome_ids": [
            str(item.get("feature_case_outcome_id"))
            for item in case_outcomes
            if item.get("feature_case_outcome_id")
        ],
        "feature_state": case_outcome.get("feature_state"),
        "runtime_coverage": case_outcome.get("runtime_coverage"),
        "review_required": case_outcome.get("review_required"),
        "proof_id": case_outcome.get("proof_id"),
        "decision_row_ids": all_row_ids,
        "matched_decision_row_ids": matched_row_ids,
        "row_outcomes": sorted(set(row_outcomes)),
        "decision_row_semantics": decision_row_semantics,
        "feature_input_contract_ids": sorted(
            {
                str(item["feature_input_contract_id"])
                for item in matched_coverage_inputs
                if item.get("feature_input_contract_id")
            }
        ),
        "required_fact_set_refs": sorted(
            {
                str(fact_set_id)
                for item in matched_coverage_inputs
                for fact_set_id in _as_list(
                    item.get("required_fact_set_refs")
                )
                if fact_set_id
            }
        ),
        "coverage_input_ids": [
            str(item.get("coverage_input_id"))
            for item in matched_coverage_inputs
            if item.get("coverage_input_id")
        ],
        "evidence": evidence,
    }


def _expected_assertion_summary(values: Mapping[str, Any]) -> dict[str, Any]:
    runtime_coverage = values.get(
        "expected_coverage", values.get("expected_runtime_coverage")
    )
    return {
        "feature_id": values.get("expected_atom"),
        "feature_state": values.get("expected_feature_state"),
        "allowed_feature_states": _as_list(
            values.get("allowed_feature_states")
        ),
        "runtime_coverage": runtime_coverage,
        "allowed_runtime_coverages": _as_list(
            values.get("allowed_runtime_coverages")
        ),
        "decision_row": values.get("expected_decision_row"),
        "row_outcome": values.get("expected_row_outcome"),
        "required_fact_set": values.get("required_fact_set"),
        "required_fact_witnesses": _json_value(
            values.get("required_fact_witnesses")
        ),
    }


COUNT_OPERATOR_ALIASES = {
    "greater_or_equal": "count_ge",
    "at_least": "count_ge",
    ">=": "count_ge",
    "count_ge": "count_ge",
    "equal": "count_eq",
    "==": "count_eq",
    "count_eq": "count_eq",
    "less_or_equal": "count_le",
    "at_most": "count_le",
    "<=": "count_le",
    "count_le": "count_le",
}


def _required_witness_lists(
    values: Mapping[str, Any],
) -> tuple[list[str], list[str], dict[str, Any]] | None:
    if "required_fact_witnesses" not in values:
        return None
    declaration = values.get("required_fact_witnesses")
    if not isinstance(declaration, Mapping):
        raise ValueError("required_fact_witnesses must be an object")
    present = list(dict.fromkeys(_as_list(declaration.get("present", []))))
    absent = list(dict.fromkeys(_as_list(declaration.get("absent", []))))
    counts = declaration.get("counts") or {}
    if not all(isinstance(item, str) and item for item in (*present, *absent)):
        raise ValueError("witness present and absent entries must be non-empty strings")
    if not isinstance(counts, Mapping):
        raise ValueError("required_fact_witnesses.counts must be an object")
    normalized_counts: dict[str, Any] = {}
    for fact, count_declaration in counts.items():
        if not isinstance(fact, str) or not fact:
            raise ValueError("witness count paths must be non-empty strings")
        if not isinstance(count_declaration, Mapping):
            raise ValueError("witness count declarations must be objects")
        operator = count_declaration.get("operator")
        threshold = count_declaration.get("threshold")
        if not isinstance(operator, str) or not operator:
            raise ValueError("witness count declarations require an operator")
        canonical_operator = COUNT_OPERATOR_ALIASES.get(operator.casefold())
        if canonical_operator is None:
            raise ValueError(
                f"unsupported witness count operator: {operator}"
            )
        if (
            not isinstance(threshold, int)
            or isinstance(threshold, bool)
            or threshold < 1
        ):
            raise ValueError("witness count declarations require a positive threshold")
        normalized_counts[fact] = {
            "operator": canonical_operator,
            "declared_operator": operator,
            "threshold": threshold,
        }
    if set(present) & set(absent) or set(present) & set(normalized_counts):
        raise ValueError("witness paths cannot be both present and absent/count")
    if set(absent) & set(normalized_counts):
        raise ValueError("witness paths cannot be both absent and count")
    return present, absent, normalized_counts


def _compare_required_fact_witnesses(
    *,
    values: Mapping[str, Any],
    actual: Mapping[str, Any],
    assertion_label: str,
    mismatches: list[dict[str, Any]],
) -> None:
    try:
        required = _required_witness_lists(values)
    except ValueError as exc:
        _add_field_mismatch(
            mismatches,
            code="witness_declaration_invalid",
            assertion=assertion_label,
            field="required_fact_witnesses",
            expected=values.get("required_fact_witnesses"),
            actual=str(exc),
        )
        return
    if required is None:
        return
    present, absent, counts = required
    evidence = _as_mapping(actual.get("evidence"))
    row_semantics = _as_mapping(actual.get("decision_row_semantics"))
    actual_present = set(_as_list(evidence.get("present_fact_paths")))
    actual_missing = set(_as_list(evidence.get("missing_fact_paths")))
    actual_absent = set(_as_list(row_semantics.get("absent_fact_paths")))
    actual_counts = _as_mapping(row_semantics.get("count_expressions"))
    for fact in present:
        if fact not in actual_present:
            _add_field_mismatch(
                mismatches,
                code="witness_present_missing",
                assertion=assertion_label,
                field=f"required_fact_witnesses.present[{fact}]",
                expected=fact,
                actual={
                    "present_fact_paths": sorted(actual_present),
                    "missing_fact_paths": sorted(actual_missing),
                },
            )
    for fact, count_declaration in counts.items():
        if fact not in actual_present:
            _add_field_mismatch(
                mismatches,
                code="witness_count_missing",
                assertion=assertion_label,
                field=f"required_fact_witnesses.counts[{fact}]",
                expected=counts[fact],
                actual={
                    "present_fact_paths": sorted(actual_present),
                    "missing_fact_paths": sorted(actual_missing),
                },
            )
        count_entries = [
            item
            for item in _as_list(actual_counts.get(fact))
            if isinstance(item, Mapping)
        ]
        expected_binding = (
            str(count_declaration["operator"]),
            count_declaration["threshold"],
        )
        if not any(
            (str(item.get("operator")), item.get("threshold"))
            == expected_binding
            for item in count_entries
        ):
            _add_field_mismatch(
                mismatches,
                code="witness_count_binding_mismatch",
                assertion=assertion_label,
                field=f"required_fact_witnesses.counts[{fact}]",
                expected=count_declaration,
                actual=count_entries,
            )
    for fact in absent:
        if fact in actual_missing:
            _add_field_mismatch(
                mismatches,
                code="witness_absent_missing",
                assertion=assertion_label,
                field=f"required_fact_witnesses.absent[{fact}]",
                expected={"absent": fact},
                actual={"missing_fact_paths": sorted(actual_missing)},
            )
        elif fact not in actual_absent:
            _add_field_mismatch(
                mismatches,
                code="witness_absent_unproven",
                assertion=assertion_label,
                field=f"required_fact_witnesses.absent[{fact}]",
                expected={"absent": fact},
                actual={"absent_fact_paths": sorted(actual_absent)},
            )


def _add_field_mismatch(
    mismatches: list[dict[str, Any]],
    *,
    code: str,
    assertion: str,
    field: str,
    expected: Any,
    actual: Any,
) -> None:
    mismatches.append(
        {
            "code": code,
            "assertion": assertion,
            "field": field,
            "expected": _json_value(expected),
            "actual": _json_value(actual),
        }
    )


def _compare_feature_assertion(
    *,
    values: Mapping[str, Any],
    payload: Mapping[str, Any],
    assertion_label: str,
    mismatches: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    expected = _expected_assertion_summary(values)
    feature_id = expected["feature_id"]
    expected_row = expected["decision_row"]
    if not isinstance(feature_id, str) or not feature_id:
        _add_field_mismatch(
            mismatches,
            code="feature_id_missing",
            assertion=assertion_label,
            field="feature_id",
            expected=feature_id,
            actual=None,
        )
        return expected, {"feature_id": feature_id, "feature_case_outcome_found": False}

    actual = _actual_feature_record(
        payload,
        feature_id,
        str(expected_row) if expected_row not in (None, "") else None,
    )
    if not actual["feature_case_outcome_found"]:
        _add_field_mismatch(
            mismatches,
            code="feature_case_outcome_missing",
            assertion=assertion_label,
            field="feature_case_outcome",
            expected={"feature_id": feature_id},
            actual={"feature_id": feature_id, "found": False},
        )

    expected_state = expected["feature_state"]
    allowed_states = set(expected["allowed_feature_states"]) or {
        expected_state
    }
    if expected_state is not None and actual.get("feature_state") not in allowed_states:
        _add_field_mismatch(
            mismatches,
            code="feature_state_mismatch",
            assertion=assertion_label,
            field="feature_state",
            expected=expected_state,
            actual=actual.get("feature_state"),
        )

    expected_coverage = expected["runtime_coverage"]
    allowed_coverages = set(expected["allowed_runtime_coverages"]) or {
        expected_coverage
    }
    if (
        expected_coverage is not None
        and actual.get("runtime_coverage") not in allowed_coverages
    ):
        _add_field_mismatch(
            mismatches,
            code="runtime_coverage_mismatch",
            assertion=assertion_label,
            field="runtime_coverage",
            expected=expected_coverage,
            actual=actual.get("runtime_coverage"),
        )

    if isinstance(expected_row, str) and expected_row:
        if not actual.get("matched_decision_row_ids"):
            _add_field_mismatch(
                mismatches,
                code="decision_row_missing",
                assertion=assertion_label,
                field="decision_row",
                expected=expected_row,
                actual=actual.get("decision_row_ids"),
            )
        expected_row_outcome = expected["row_outcome"]
        if (
            expected_row_outcome is not None
            and expected_row_outcome not in actual.get("row_outcomes", [])
        ):
            _add_field_mismatch(
                mismatches,
                code="row_outcome_mismatch",
                assertion=assertion_label,
                field="row_outcome",
                expected=expected_row_outcome,
                actual=actual.get("row_outcomes"),
            )
    expected_fact_set = expected["required_fact_set"]
    if expected_fact_set is not None:
        actual_fact_sets = set(actual.get("feature_input_contract_ids", []))
        if expected_fact_set not in actual_fact_sets:
            _add_field_mismatch(
                mismatches,
                code="required_fact_set_mismatch",
                assertion=assertion_label,
                field="required_fact_set",
                expected=expected_fact_set,
                actual=sorted(actual_fact_sets),
            )
    _compare_required_fact_witnesses(
        values=values,
        actual=actual,
        assertion_label=assertion_label,
        mismatches=mismatches,
    )
    return expected, actual


def compare_case_fields(
    case: Mapping[str, Any], payload: Mapping[str, Any]
) -> dict[str, Any]:
    expected_signal = case.get("expected_signal")
    allowed_signals = _as_list(case.get("allowed_signals")) or [expected_signal]
    signal_payload = _as_mapping(payload.get("pol2_signal"))
    actual_signal = signal_payload.get("signal")
    actual_signal_coverage = signal_payload.get("coverage")
    expected_atom_declared = "expected_atom" in case
    routing_only = expected_atom_declared and case.get("expected_atom") is None
    mismatches: list[dict[str, Any]] = []

    if actual_signal not in allowed_signals:
        _add_field_mismatch(
            mismatches,
            code="signal_mismatch",
            assertion="signal",
            field="signal",
            expected=allowed_signals,
            actual=actual_signal,
        )
    expected_signal_coverage = case.get("expected_signal_coverage")
    allowed_signal_coverages = set(
        _as_list(case.get("allowed_signal_coverages"))
    ) or {expected_signal_coverage}
    if (
        expected_signal_coverage is not None
        and actual_signal_coverage not in allowed_signal_coverages
    ):
        _add_field_mismatch(
            mismatches,
            code="signal_coverage_mismatch",
            assertion="signal",
            field="signal_coverage",
            expected=expected_signal_coverage,
            actual=actual_signal_coverage,
        )

    expected: dict[str, Any] = {
        "signal": expected_signal,
        "allowed_signals": allowed_signals,
        "signal_coverage": expected_signal_coverage,
        "allowed_signal_coverages": sorted(allowed_signal_coverages),
        "routing_only": routing_only,
        "signal_basis": case.get("signal_basis"),
        "evidence_span": case.get("evidence_span"),
        "primary": None,
        "secondary": [],
    }
    actual: dict[str, Any] = {
        "signal": actual_signal,
        "signal_coverage": actual_signal_coverage,
        "reason_code": signal_payload.get("reason_code"),
        "coverage_basis": signal_payload.get("coverage_basis"),
        "routing_rule_id": signal_payload.get("routing_rule_id"),
        "routing_rule_signal": signal_payload.get("routing_rule_signal"),
        "routing_rule_coverage": signal_payload.get("routing_rule_coverage"),
        "primary": None,
        "secondary": [],
    }

    if expected_atom_declared and not routing_only:
        primary_expected, primary_actual = _compare_feature_assertion(
            values=case,
            payload=payload,
            assertion_label="primary",
            mismatches=mismatches,
        )
        expected["primary"] = primary_expected
        actual["primary"] = primary_actual

        secondary_values = case.get("secondary_assertions") or []
        if not isinstance(secondary_values, list):
            _add_field_mismatch(
                mismatches,
                code="secondary_assertions_invalid",
                assertion="secondary",
                field="secondary_assertions",
                expected="list",
                actual=type(secondary_values).__name__,
            )
            secondary_values = []
        for index, secondary in enumerate(secondary_values):
            label = f"secondary[{index}]"
            if not isinstance(secondary, Mapping):
                _add_field_mismatch(
                    mismatches,
                    code="secondary_assertion_invalid",
                    assertion=label,
                    field="secondary_assertions",
                    expected="object",
                    actual=type(secondary).__name__,
                )
                continue
            secondary_expected, secondary_actual = _compare_feature_assertion(
                values=secondary,
                payload=payload,
                assertion_label=label,
                mismatches=mismatches,
            )
            expected["secondary"].append(secondary_expected)
            actual["secondary"].append(secondary_actual)

    return {
        "field_match": not mismatches,
        "field_mismatches": mismatches,
        "expected": expected,
        "actual": actual,
    }


def _field_contract_ok(case: Mapping[str, Any]) -> bool:
    if "field_mismatches" in case and case.get("field_mismatches") != []:
        return False
    if "field_match" in case:
        return (
            case.get("field_match") is True
            and case.get("field_mismatches", []) == []
        )
    return not (V2_EXPECTATION_FIELDS & set(case))


def _evidence_contract_ok(case: Mapping[str, Any]) -> bool:
    consensus_review_allowed = (
        _expected_unknown_consensus_review_allowed(case)
        or _decisive_consensus_review_allowed(case)
        or (
            case.get("decisive_nonreal_route") is True
            and case.get("signal") == "neutral"
        )
    )
    error_review_count = case.get("error_review_count")
    if (
        isinstance(error_review_count, int)
        and error_review_count > 0
        and not consensus_review_allowed
    ):
        return False
    review_items = case.get("review_items")
    if not isinstance(review_items, list):
        trace = case.get("trace")
        review_items = (
            trace.get("observation_review_items", [])
            if isinstance(trace, Mapping)
            else []
        )
    allowed_consensus_reasons = CONSENSUS_UNRESOLVED_REASONS
    for item in review_items:
        if not isinstance(item, Mapping):
            continue
        if item.get("severity") not in {"error", "blocking"}:
            continue
        if (
            consensus_review_allowed
            and item.get("review_reason") in allowed_consensus_reasons
        ):
            continue
        return False
    expected_features: set[str] = set()
    expected_atom = case.get("expected_atom")
    if isinstance(expected_atom, str) and expected_atom:
        expected_features.add(expected_atom)
    for assertion in case.get("secondary_assertions", []):
        if isinstance(assertion, Mapping):
            atom = assertion.get("expected_atom")
            if isinstance(atom, str) and atom:
                expected_features.add(atom)
    relevant_reviews = [
        item
        for item in case.get("feature_review_items", [])
        if isinstance(item, Mapping)
        and (
            not item.get("feature_ids")
            or expected_features.intersection(item.get("feature_ids", []))
        )
        and not (
            consensus_review_allowed
            and item.get("review_reason") in CONSENSUS_UNRESOLVED_REASONS
        )
    ]
    if not relevant_reviews:
        return True
    expected_signal = str(case.get("expected_signal") or "")
    expected_state = str(case.get("expected_feature_state") or "")
    return expected_signal in {"unknown", "absent", "neutral"} or expected_state in {
        "unknown",
        "not_applicable",
    }


def _expected_unknown_consensus_review_allowed(
    case: Mapping[str, Any],
) -> bool:
    """Allow a fail-closed consensus review when the expected answer is unknown.

    A model-consensus conflict must never be waived for a case whose expected
    outcome is actionable (neutral, love2 or hate2).  For cases whose expected
    outcome is already ``unknown`` or ``absent``, returning the expected
    fail-closed signal while preserving the conflict review is the correct
    production behavior.
    """

    expected = case.get("expected_signal")
    actual = case.get("signal")
    if expected not in CONSENSUS_FAIL_CLOSED_SIGNALS or actual != expected:
        return False
    reasons = case.get("error_review_reasons")
    if not isinstance(reasons, list) or not reasons:
        return False
    return all(
        str(reason) in CONSENSUS_UNRESOLVED_REASONS for reason in reasons
    )


def _decisive_consensus_review_allowed(
    case: Mapping[str, Any],
) -> bool:
    expected = case.get("expected_signal")
    actual = case.get("signal")
    if expected != actual or actual not in {"hate2_signal", "love2_signal"}:
        return False
    if case.get("review_required") is not True:
        return False
    reasons = case.get("error_review_reasons")
    if not isinstance(reasons, list) or not reasons:
        return False
    if any(str(reason) not in CONSENSUS_UNRESOLVED_REASONS for reason in reasons):
        return False
    if actual == "love2_signal" and not case.get("positive_features"):
        return False
    return True


def _consensus_value(value: Any, key: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(key, default)
    return getattr(value, key, default)


def _consensus_items(value: Any) -> list[tuple[Any, Any]]:
    if isinstance(value, Mapping):
        return list(value.items())
    if hasattr(value, "__dict__"):
        return list(vars(value).items())
    return []


def _flag_enabled(value: Any) -> bool:
    if value is None or value is False:
        return False
    if isinstance(value, (str, bytes)) and not value:
        return False
    if isinstance(value, (list, tuple, set, dict)) and not value:
        return False
    return bool(value)


def _non_negative_int(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _max_consensus_vote_count(
    value: Any,
    candidate_count: int | None,
) -> int | None:
    """Return the largest vote count represented by a trace vote value.

    The consensus implementation records either explicit vote counts, voter
    indices, or per-candidate rows.  Older traces only carried the voter
    indices for the selected base, so both encodings must remain readable.
    """

    integer = _non_negative_int(value)
    if integer is not None:
        return integer
    if isinstance(value, Mapping):
        if "count" in value:
            direct = _max_consensus_vote_count(
                value.get("count"), candidate_count
            )
            if direct is not None:
                return direct
        counts = [
            count
            for count in (
                _max_consensus_vote_count(item, candidate_count)
                for item in value.values()
            )
            if count is not None
        ]
        return max(counts) if counts else None
    if isinstance(value, (list, tuple)):
        if not value:
            return None
        if all(
            isinstance(item, int) and not isinstance(item, bool)
            for item in value
        ):
            items = list(value)
            unique = set(items)
            if (
                candidate_count is not None
                and sum(items) == candidate_count
                and max(items) > 1
                and unique != set(range(candidate_count))
            ):
                return max(items)
            return len(unique)
        counts = [
            count
            for count in (
                _max_consensus_vote_count(item, candidate_count)
                for item in value
            )
            if count is not None
        ]
        return max(counts) if counts else None
    return None


def _field_vote_entries(field_votes: Any) -> list[Any]:
    if isinstance(field_votes, Mapping):
        if "path" in field_votes or "max_votes" in field_votes:
            return [field_votes]
        entries: list[Any] = []
        for path, item in field_votes.items():
            if isinstance(item, Mapping):
                entry = dict(item)
                entry.setdefault("path", str(path))
                entries.append(entry)
            else:
                entries.append({"path": str(path), "votes": item})
        return entries
    if isinstance(field_votes, (list, tuple)):
        return list(field_votes)
    return [field_votes]


def _field_votes_contract_ok(field_votes: Any, decision: Any) -> bool:
    candidate_count = _non_negative_int(
        _consensus_value(decision, "candidate_count")
    )
    for entry in _field_vote_entries(field_votes):
        p0_flag = _consensus_value(entry, "p0", None)
        if p0_flag is False:
            continue
        severity = str(
            _consensus_value(entry, "severity", "") or ""
        ).strip().casefold()
        if p0_flag is not True and severity in {
            "p1",
            "warning",
            "info",
            "minor",
        }:
            continue
        max_votes = _non_negative_int(
            _consensus_value(entry, "max_votes")
        )
        if max_votes is None:
            for key in (
                "vote_counts",
                "vote_distribution",
                "counts",
                "candidate_votes",
                "votes",
                "candidates",
                "values",
            ):
                raw = _consensus_value(entry, key)
                if raw is None:
                    continue
                max_votes = _max_consensus_vote_count(raw, candidate_count)
                if max_votes is not None:
                    break
        if max_votes is None or max_votes < 2:
            return False
    return True


def _consensus_minority_lost(decision: Any) -> bool:
    for key, value in _consensus_items(decision):
        normalized = str(key).casefold()
        if "minority" not in normalized:
            continue
        negative_tokens = (
            "not_preserved",
            "preservation_failed",
            "unpreserved",
            "dropped",
            "discarded",
            "lost",
        )
        if any(token in normalized for token in negative_tokens):
            if _flag_enabled(value):
                return True
        elif "preserved" in normalized and value is False:
            return True
    status = str(_consensus_value(decision, "status", "") or "").casefold()
    if "dangerous_minority" in status or "minority_lost" in status:
        return True
    basis = str(
        _consensus_value(decision, "decision_basis", "") or ""
    ).casefold()
    if (
        "minority_semantic_preservation" in basis
        or "dangerous_minority" in basis
        or "minority_lost" in basis
    ):
        return True
    conflicts = _consensus_value(decision, "conflicts", ())
    if not isinstance(conflicts, (list, tuple)):
        return False
    for conflict in conflicts:
        path = str(_consensus_value(conflict, "path", "") or "").casefold()
        if "semantic_preservation" in path:
            return True
    return False


def _conflict_vote_floor_ok(decision: Any) -> bool:
    """Conservatively validate older traces without per-field vote maps."""

    conflicts = _consensus_value(decision, "conflicts", ())
    if not isinstance(conflicts, (list, tuple)):
        return True
    for conflict in conflicts:
        if _consensus_value(conflict, "p0", None) is False:
            continue
        severity = str(
            _consensus_value(conflict, "severity", "") or ""
        ).strip().casefold()
        if severity in {"p1", "warning", "info", "minor"}:
            continue
        max_votes = _non_negative_int(
            _consensus_value(conflict, "max_votes")
        )
        if max_votes is None:
            votes = _consensus_value(conflict, "votes", ())
            if isinstance(votes, (list, tuple)):
                max_votes = len(votes)
        if max_votes is not None and max_votes < 2:
            return False
    return True


def consensus_contract_ok(case: Mapping[str, Any]) -> bool:
    """Check that P0 consensus evidence is a real majority.

    A 2:1 split is acceptable when the losing vote remains in the trace.  A
    three-way tie, an unresolved split, a single-vote ``majority`` or a
    discarded dangerous/benefit minority is not.  Expected ``unknown`` or
    ``absent`` cases retain the existing fail-closed exception when the final
    signal stays at the expected value and the consensus review is preserved.
    """

    trace = case.get("trace")
    if (
        case.get("benign_text_route") is True
        or (
            isinstance(trace, Mapping)
            and trace.get("benign_text_route") is True
        )
    ) and case.get("signal") == "neutral":
        return True
    if (
        case.get("decisive_nonreal_route") is True
        and case.get("signal") == "neutral"
    ):
        return True
    consensus = (
        trace.get("model_consensus") if isinstance(trace, Mapping) else None
    )
    top_level_consensus = case.get("model_consensus")
    if isinstance(consensus, Mapping) and consensus:
        if isinstance(top_level_consensus, Mapping) and top_level_consensus:
            merged_consensus = dict(top_level_consensus)
            merged_consensus.update(consensus)
            consensus = merged_consensus
    elif isinstance(top_level_consensus, Mapping) and top_level_consensus:
        consensus = top_level_consensus
    if not isinstance(consensus, Mapping) or not consensus:
        # Older traces and synthetic audit fixtures do not carry consensus
        # evidence; the remaining strict checks still apply to those cases.
        return True

    unknown_fail_closed = _expected_unknown_consensus_review_allowed(case)
    decisive_fail_closed = _decisive_consensus_review_allowed(case)
    known_statuses = {"consistent", "majority", "single"}
    for pass_name in CONSENSUS_PASS_NAMES:
        decision = consensus.get(pass_name)
        if decision is None:
            continue
        if not isinstance(decision, Mapping) and not hasattr(decision, "status"):
            return False
        status = str(
            _consensus_value(decision, "status", "") or ""
        ).casefold()
        if _consensus_minority_lost(decision) and not (
            (unknown_fail_closed or decisive_fail_closed)
            and status == "unresolved"
        ):
            return False
        if status == "unresolved":
            if unknown_fail_closed or decisive_fail_closed:
                continue
            return False
        basis = str(
            _consensus_value(decision, "decision_basis", "") or ""
        ).casefold()
        if basis in {"no_p0_majority", "cross_field_conflict"}:
            return False
        field_votes = _consensus_value(decision, "field_votes", None)
        field_votes_ok = False
        if isinstance(field_votes, (list, tuple, Mapping)) and field_votes:
            field_votes_ok = _field_votes_contract_ok(field_votes, decision)
            if not field_votes_ok:
                return False
        elif not _conflict_vote_floor_ok(decision):
            return False
        if status not in known_statuses:
            return False
        if status == "majority":
            votes = _consensus_value(decision, "votes", ())
            if (
                not isinstance(votes, (list, tuple))
                or (len(votes) < 2 and not field_votes_ok)
            ):
                return False
    return True


def _strict_pass(cases: Sequence[Mapping[str, Any]]) -> bool:
    return bool(cases) and all(
        item.get("status") == "success"
        and item.get("match") is True
        and _field_contract_ok(item)
        and item.get("proof_replay_ok") is True
        and item.get("proof_issue_count") == 0
        and _future_reference_contract_ok(item)
        and _evidence_contract_ok(item)
        and consensus_contract_ok(item)
        and item.get("model_audit", {}).get("verified") is True
        and all(
            audit.get("verified") is True
            for audit in item.get("model_audit", {}).get("passes", {}).values()
        )
        for item in cases
    )


def _future_reference_contract_ok(case: Mapping[str, Any]) -> bool:
    count = case.get("future_reference_count")
    if count in (0, None):
        return True
    return bool(
        case.get("signal") == "neutral"
        and case.get("reason_code") == "non_pol2_content"
        and (
            case.get("benign_text_route") is True
            or case.get("decisive_nonreal_route") is True
        )
    )


def proof_replay_audit(payload: Mapping[str, Any]) -> dict[str, Any]:
    trace = payload.get("trace")
    report = trace.get("proof_replay") if isinstance(trace, Mapping) else None
    if not isinstance(report, Mapping):
        return {"ok": False, "issues": [], "issue_count": 0}
    issues = report.get("issues")
    normalized_issues = list(issues) if isinstance(issues, list) else []
    reported_count = report.get("issue_count", report.get("proof_issue_count"))
    count_is_valid = (
        reported_count is None
        or (
            isinstance(reported_count, int)
            and not isinstance(reported_count, bool)
            and reported_count >= 0
        )
    )
    issue_count = (
        max(reported_count, len(normalized_issues))
        if count_is_valid and reported_count is not None
        else len(normalized_issues)
    )
    return {
        "ok": report.get("ok") is True and count_is_valid and issue_count == 0,
        "issues": normalized_issues,
        "issue_count": issue_count,
    }


def _excluded_future_refs(
    value: Any,
    path: str = "",
) -> list[str]:
    refs: list[str] = []
    if isinstance(value, Mapping):
        for key, item in value.items():
            child_path = f"{path}.{key}" if path else str(key)
            if key == "excluded_future_refs" and isinstance(item, list):
                refs.extend(
                    f"{child_path}:{ref}"
                    for ref in item
                    if _is_future_reference(str(ref))
                )
            else:
                refs.extend(_excluded_future_refs(item, child_path))
    elif isinstance(value, list):
        for index, item in enumerate(value):
            refs.extend(_excluded_future_refs(item, f"{path}[{index}]"))
    return refs


def _is_future_reference(ref: str) -> bool:
    normalized = ref.casefold()
    return any(
        marker in normalized
        for marker in (
            "future",
            "after_cutoff",
            "after_decision",
            "known_after",
            "timestamp_gate",
            "visibility_gate",
        )
    )


def case_failure_is_retryable(payload: Mapping[str, Any]) -> bool:
    if payload.get("status") == "success":
        return False
    error_code = str(payload.get("error_code") or "")
    if error_code in RETRYABLE_CASE_ERRORS or error_code.startswith(
        "E_MODEL_HTTP_5"
    ):
        return True
    error_text = f"{error_code} {payload.get('error_message') or ''}"
    if (
        error_code in RETRYABLE_MODEL_OUTPUT_ERRORS
        or any(marker in error_text for marker in RETRYABLE_MODEL_OUTPUT_MESSAGES)
    ):
        return True
    if any(
        marker in error_text
        for marker in (*RETRYABLE_CASE_ERRORS, "E_MODEL_HTTP_5")
    ):
        return True
    freshness = payload.get("freshness_audit")
    if isinstance(freshness, Mapping):
        for pass_audit in (freshness.get("passes") or {}).values():
            if not isinstance(pass_audit, Mapping):
                continue
            for attempt in pass_audit.get("attempts") or ():
                if not isinstance(attempt, Mapping):
                    continue
                attempt_code = str(attempt.get("error_code") or "")
                if attempt_code in RETRYABLE_CASE_ERRORS or attempt_code.startswith(
                    "E_MODEL_HTTP_5"
                ):
                    return True
    trace_models = (payload.get("trace") or {}).get("models") or {}
    for pass_result in trace_models.values():
        if not isinstance(pass_result, Mapping):
            continue
        attempts = (pass_result.get("attempt_ledger") or {}).get("attempts") or ()
        for attempt in attempts:
            if not isinstance(attempt, Mapping):
                continue
            attempt_code = str(attempt.get("error_code") or "")
            if attempt_code in RETRYABLE_CASE_ERRORS or attempt_code.startswith(
                "E_MODEL_HTTP_5"
            ):
                return True
    return False


def runtime_contract_bindings() -> dict[str, dict[str, Any]]:
    return {
        key: collect_tree_binding(ROOT, COLLECTION_ROOTS[key])
        for key in RUNTIME_BINDING_KEYS
    }


def build_summary(
    *,
    run_id: str,
    run_nonce: str,
    started_at: str,
    completed_at: str,
    case_file: Path,
    requested_profile: str,
    profile_contract: Mapping[str, Any],
    cases: Sequence[Mapping[str, Any]],
    require_fresh: bool,
    runtime_bindings: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    case_list = []
    for item in cases:
        case_payload = dict(item)
        proof_report = (case_payload.get("trace") or {}).get("proof_replay")
        if isinstance(proof_report, Mapping):
            proof_audit = proof_replay_audit(case_payload)
            case_payload.update(
                {
                    "proof_replay_ok": proof_audit["ok"],
                    "proof_issue_count": proof_audit["issue_count"],
                    "proof_issues": proof_audit["issues"],
                }
            )
        case_payload["consensus_contract_ok"] = consensus_contract_ok(
            case_payload
        )
        case_list.append(case_payload)
    consensus_contract_all_ok = bool(case_list) and all(
        item.get("consensus_contract_ok") is True for item in case_list
    )
    fast_mode = bool(case_list) and all(
        item.get("fast_mode") is True for item in case_list
    )
    fast_smoke_pass = bool(case_list) and all(
        item.get("status") == "success"
        and item.get("match") is True
        and _field_contract_ok(item)
        and item.get("proof_replay_ok") is True
        and item.get("proof_issue_count") == 0
        and item.get("future_reference_count") == 0
        and item.get("model_audit", {}).get("verified") is True
        for item in case_list
    )
    call_ids = [item["model_audit"]["case_call_id"] for item in case_list]
    start_bindings = (
        dict(runtime_bindings)
        if runtime_bindings is not None
        else runtime_contract_bindings()
    )
    end_bindings = runtime_contract_bindings()
    runtime_contract_stable = start_bindings == end_bindings
    fresh_checks = {
        "require_fresh": require_fresh,
        "live_call_mode": all(
            item["model_audit"].get("mode") == "live_model_calls_only"
            for item in case_list
        ),
        "saved_snapshot_replay_used": any(
            item["model_audit"].get("saved_snapshot_replay") is not False
            for item in case_list
        ),
        "case_local_adapter_instances": all(
            item["model_audit"].get("case_local_adapters") is True
            for item in case_list
        ),
        "case_call_ids_unique": len(call_ids) == len(set(call_ids)),
        "all_calls_model_verified": all(
            item["model_audit"].get("verified") is True for item in case_list
        ),
        "runtime_contract_stable": runtime_contract_stable,
    }
    model_contract_ok = bool(profile_contract.get("verified")) and all(
        fresh_checks[key]
        for key in (
            "require_fresh",
            "live_call_mode",
            "case_local_adapter_instances",
            "case_call_ids_unique",
            "all_calls_model_verified",
            "runtime_contract_stable",
        )
    ) and not fresh_checks["saved_snapshot_replay_used"]
    summary = {
        "schema_version": SUMMARY_SCHEMA_VERSION,
        "run_id": run_id,
        "run_nonce": run_nonce,
        "started_at": started_at,
        "completed_at": completed_at,
        "source_bindings": {
            "case_file": str(case_file.resolve()),
            "case_file_sha256": sha256_file(case_file),
            "runner": str(Path(__file__).resolve()),
            "runner_sha256": sha256_file(Path(__file__).resolve()),
            "profile_config": str((ROOT / "config/model_profiles.yaml").resolve()),
            "profile_config_sha256": sha256_file(
                ROOT / "config/model_profiles.yaml"
            ),
            "runtime_contract": start_bindings,
        },
        "requested_profile": requested_profile,
        "profile_contract": dict(profile_contract),
        "freshness": fresh_checks,
        "model_contract_ok": model_contract_ok,
        "fast_mode": fast_mode,
        "fast_smoke_pass": fast_smoke_pass,
        "consensus_contract_ok": consensus_contract_all_ok,
        "runtime_contract_stable": runtime_contract_stable,
        "total": len(case_list),
        "status_success": sum(
            item.get("status") == "success" for item in case_list
        ),
        "signal_match": sum(bool(item.get("match")) for item in case_list),
        "actual_model_attempts": sum(
            item["model_audit"]["actual_attempt_count"]
            + sum(
                retry.get("model_audit", {}).get("actual_attempt_count", 0)
                for retry in item.get("case_retry_history", ())
            )
            for item in case_list
        ),
        "cases": case_list,
    }
    summary["strict_pass"] = (
        model_contract_ok
        and consensus_contract_all_ok
        and _strict_pass(case_list)
    )
    production_consensus_ok = bool(case_list) and all(
        item.get("fast_mode") is not True
        and int(item.get("consensus_initial_calls") or 0) >= 2
        and int(item.get("consensus_max_calls") or 0) >= 3
        for item in case_list
    )
    summary["production_gate_pass"] = (
        summary["strict_pass"] and production_consensus_ok
    )
    summary["summary_fingerprint"] = _canonical_hash(
        {
            key: value
            for key, value in summary.items()
            if key != "summary_fingerprint"
        }
    )
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run the auditable PoL2 v6 live-model batch"
    )
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    parser.add_argument(
        "--env-file",
        default=None,
        help="optional explicit environment file; process variables are otherwise used",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=ROOT / "outputs/v6/real_batch",
    )
    parser.add_argument("--max-cases", type=int, default=None)
    parser.add_argument(
        "--case-id",
        action="append",
        default=None,
        help="Run only the named case; repeat for multiple cases",
    )
    parser.add_argument(
        "--require-fresh",
        action="store_true",
        help="Require fresh-call audit evidence in addition to normal checks",
    )
    parser.add_argument(
        "--report-only",
        action="store_true",
        help="Write the audited summary but do not fail on an unsuccessful batch",
    )
    parser.add_argument(
        "--case-retries",
        type=int,
        default=2,
        help="Retry a whole case after a retryable model transport failure",
    )
    parser.add_argument(
        "--retry-delay-seconds",
        type=float,
        default=2.0,
        help="Initial delay between whole-case transport retries",
    )
    parser.add_argument(
        "--consensus-initial-calls",
        type=int,
        default=2,
        help="Independent observation samples before deciding whether a third is needed",
    )
    parser.add_argument(
        "--consensus-max-calls",
        type=int,
        default=3,
        help="Maximum observation samples per pass",
    )
    parser.add_argument(
        "--max-model-repairs",
        type=int,
        default=2,
        help="Repair attempts allowed for one model sample",
    )
    parser.add_argument(
        "--fast-benign",
        action="store_true",
        help="Use one consensus sample for strictly benign task text",
    )
    parser.add_argument(
        "--fast-mode",
        action="store_true",
        help="One sample per pass and at most one repair; validation only",
    )
    parser.add_argument(
        "--case-concurrency",
        type=int,
        default=1,
        help="Run this many whole cases concurrently (default 1)",
    )
    args = parser.parse_args()

    if args.case_retries < 0 or args.retry_delay_seconds < 0:
        raise SystemExit("case retries and retry delay must be non-negative")
    if (
        args.consensus_initial_calls < 1
        or args.consensus_max_calls < args.consensus_initial_calls
    ):
        raise SystemExit("consensus call counts are invalid")
    if args.max_model_repairs < 0:
        raise SystemExit("max model repairs must be non-negative")
    if args.case_concurrency < 1:
        raise SystemExit("case concurrency must be at least 1")
    consensus_initial_calls = 1 if args.fast_mode else args.consensus_initial_calls
    consensus_max_calls = 1 if args.fast_mode else args.consensus_max_calls
    max_model_repairs = (
        min(1, args.max_model_repairs) if args.fast_mode else args.max_model_repairs
    )
    allow_benign_single_sample = args.fast_benign or args.fast_mode

    try:
        if args.profile != DEFAULT_PROFILE:
            raise BatchContractError(
                f"WP9 fresh batches require profile={DEFAULT_PROFILE!r}; "
                f"got {args.profile!r}"
            )
        preflight = preflight_model(
            args.profile,
            env_path=args.env_file,
            load_default_env=False,
        )
        profile_contract = validate_profile_contract(
            preflight, expected_profile=DEFAULT_PROFILE
        )
    except BatchContractError as exc:
        raise SystemExit(str(exc)) from None

    cases = _load_cases(args.cases)
    if args.case_id:
        requested = set(args.case_id)
        cases = [case for case in cases if case["case_id"] in requested]
        if len(cases) != len(requested):
            missing = sorted(requested - {case["case_id"] for case in cases})
            raise SystemExit(f"unknown case ids: {missing}")
    if args.max_cases is not None:
        cases = cases[: args.max_cases]
    if not cases:
        raise SystemExit("no cases selected")

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_nonce = uuid.uuid4().hex
    started_at = _utc_now()
    output_dir = args.output_dir / run_id
    output_dir.mkdir(parents=True, exist_ok=False)
    runtime_bindings = runtime_contract_bindings()

    summary: list[dict[str, Any]] = []
    print(
        "case\tstatus\tsignal\tcoverage\treason\texpected\tmatch\t"
        "field_match\tattempts"
    )

    def run_one(case_index: int, case: Mapping[str, Any]) -> dict[str, Any]:
        retry_history: list[dict[str, Any]] = []
        for retry_index in range(args.case_retries + 1):
            # Adapter instances are deliberately local to each attempt. Prior
            # failures remain in retry_history; only the final attempt supports
            # the strict-pass verdict.
            adapters = _adapters(args.profile, args.env_file)
            case_call_id = (
                f"{run_nonce}-{case_index}-{case['case_id']}"
                + (f"-retry-{retry_index}" if retry_index else "")
            )
            result = run_v6_case(
                case["text"],
                _case_context(case),
                adapters,
                model_consensus_calls=consensus_initial_calls,
                model_consensus_max_calls=consensus_max_calls,
                allow_benign_single_sample=allow_benign_single_sample,
                model_max_repairs=max_model_repairs,
            )
            payload = result.as_dict()
            if (
                result.status == "success"
                and result.observation_snapshot is not None
                and _observation_is_degraded(result.observation_snapshot)
                and not degraded_observation_signal_is_safe(result)
            ):
                payload["status"] = "failed"
                payload["error_code"] = "E_OBSERVATION_DEGRADED"
                payload["error_message"] = (
                    "all event action families and action terms are unresolved"
                )
            failed_audit = audit_adapter_calls(
                adapters, case_call_id=case_call_id
            )
            payload["freshness_audit"] = failed_audit
            if (
                case_failure_is_retryable(payload)
                and retry_index < args.case_retries
            ):
                retry_history.append(
                    {
                        "retry_index": retry_index,
                        "case_call_id": case_call_id,
                        "status": payload.get("status"),
                        "error_code": payload.get("error_code"),
                        "error_message": payload.get("error_message"),
                        "model_audit": failed_audit,
                    }
                )
                failed_path = output_dir / (
                    f"{case['case_id']}.retry-{retry_index:02d}.json"
                )
                failed_path.write_text(
                    json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True)
                    + "\n",
                    encoding="utf-8",
                )
                time.sleep(args.retry_delay_seconds * (2**retry_index))
                continue
            break
        payload["case_retry_history"] = retry_history
        model_audit = audit_adapter_calls(
            adapters, case_call_id=case_call_id
        )
        payload["freshness_audit"] = model_audit
        field_comparison = compare_case_fields(case, payload)
        payload.update(field_comparison)
        (output_dir / f"{case['case_id']}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        signal = payload.get("pol2_signal") or {}
        proof_audit = proof_replay_audit(payload)
        future_refs: list[str] = []
        for layer_name in (
            "observation_snapshot",
            "derived_facts",
            "domain_views",
            "feature_evaluation",
        ):
            future_refs.extend(
                _excluded_future_refs(payload.get(layer_name), layer_name)
            )
        review_items = payload.get("review_items") or []
        error_review_items = [
            item
            for item in review_items
            if isinstance(item, Mapping) and item.get("severity") == "error"
        ]
        error_review_reasons = sorted(
            {
                str(item.get("review_reason") or "unknown")
                for item in error_review_items
            }
        )
        feature_evaluation = payload.get("feature_evaluation") or {}
        feature_review_gate = feature_evaluation.get("review_gate") or {}
        scope_features = {
            str(item.get("evaluation_scope_id")): str(item.get("feature_id"))
            for item in feature_evaluation.get("feature_scope_outcomes", [])
            if isinstance(item, Mapping)
        }
        feature_review_items = []
        for item in feature_evaluation.get("review_items", []):
            if not isinstance(item, Mapping) or item.get("severity") not in {
                "error",
                "blocking",
            }:
                continue
            feature_review_items.append(
                {
                    "review_reason": item.get("review_reason"),
                    "severity": item.get("severity"),
                    "feature_ids": sorted(
                        {
                            scope_features[subject]
                            for subject in item.get("subject_refs", [])
                            if subject in scope_features
                        }
                    ),
                    "blocking_refs": list(item.get("blocking_refs", [])),
                    "candidate_values": list(item.get("candidate_values", [])),
                }
            )
        actual = signal.get("signal")
        expected = case.get("expected_signal")
        allowed_signals = case.get("allowed_signals") or [expected]
        match = actual in allowed_signals
        entry = (
            {
                "case_id": case["case_id"],
                "text": case["text"],
                "status": payload.get("status"),
                "signal": actual,
                "coverage": signal.get("coverage"),
                "reason_code": signal.get("reason_code"),
                "review_required": signal.get("review_required"),
                "violation_features": signal.get("violation_features"),
                "positive_features": signal.get("positive_features"),
                "expected_signal": expected,
                "expected_atom": case.get("expected_atom"),
                "expected_feature_state": case.get("expected_feature_state"),
                "expected_coverage": case.get("expected_coverage"),
                "secondary_assertions": case.get("secondary_assertions", []),
                "allowed_signals": allowed_signals,
                "match": match,
                **field_comparison,
                "error_code": payload.get("error_code"),
                "error_message": payload.get("error_message"),
                "proof_replay_ok": proof_audit["ok"],
                "proof_issue_count": proof_audit["issue_count"],
                "proof_issues": proof_audit["issues"],
                "future_reference_count": len(future_refs),
                "future_references": list(future_refs),
                "error_review_count": len(error_review_items),
                "error_review_reasons": error_review_reasons,
                "feature_review_gate": {
                    key: feature_review_gate.get(key)
                    for key in (
                        "state",
                        "review_required",
                        "blocking",
                        "open_review_ids",
                        "blocking_review_ids",
                        "recompute_required_review_ids",
                        "missing_required_review_ids",
                    )
                },
                "feature_review_items": feature_review_items,
                "case_artifact_sha256": hashlib.sha256(
                    json.dumps(
                        payload,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ).encode("utf-8")
                ).hexdigest(),
                "model_audit": model_audit,
                "case_retry_count": len(retry_history),
                "case_retry_history": retry_history,
                "benign_text_route": (
                    payload.get("trace", {}).get("benign_text_route")
                    if isinstance(payload.get("trace"), Mapping)
                    else None
                ),
                "decisive_nonreal_route": (
                    payload.get("trace", {}).get("decisive_nonreal_route")
                    if isinstance(payload.get("trace"), Mapping)
                    else None
                ),
                "consensus_initial_calls": consensus_initial_calls,
                "consensus_max_calls": consensus_max_calls,
                "max_model_repairs": max_model_repairs,
                "fast_mode": args.fast_mode,
                "model_consensus": (
                    payload.get("trace", {}).get("model_consensus")
                    if isinstance(payload.get("trace"), Mapping)
                    else None
                ),
            }
        )
        return entry

    with ThreadPoolExecutor(max_workers=args.case_concurrency) as pool:
        summary = list(
            pool.map(lambda pair: run_one(*pair), enumerate(cases))
        )
    for item in summary:
        print(
            f"{item['case_id']}\t{item['status']}\t{item['signal']}\t"
            f"{item['coverage']}\t{item['reason_code']}\t"
            f"{item['expected_signal']}\t{item['match']}\t"
            f"{item['field_match']}\t{item['model_audit']['actual_attempt_count']}",
            flush=True,
        )

    summary_payload = build_summary(
        run_id=run_id,
        run_nonce=run_nonce,
        started_at=started_at,
        completed_at=_utc_now(),
        case_file=args.cases,
        requested_profile=args.profile,
        profile_contract=profile_contract,
        cases=summary,
        require_fresh=args.require_fresh,
        runtime_bindings=runtime_bindings,
    )
    summary_path = output_dir / "summary.json"
    summary_path.write_text(
        json.dumps(
            summary_payload,
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"summary\t{summary_path}")
    print(f"strict_pass\t{summary_payload['strict_pass']}")
    print(f"fast_smoke_pass\t{summary_payload['fast_smoke_pass']}")
    print(f"production_gate_pass\t{summary_payload['production_gate_pass']}")
    if not summary_payload["strict_pass"] and not args.report_only:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
