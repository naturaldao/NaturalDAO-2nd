"""Build auditable end-to-end reports from trace evidence.

The builder is deliberately not a release gate. It exposes incomplete evidence,
fixed denominators and raw metrics so the gate layer can decide G4/G5 status.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Mapping

from .evaluate import evaluate_files, evaluate_signal_files
from .io import canonical_json, read_jsonl, sha256_file, sha256_text, write_jsonl
from .signal import SIMPLE_STRATEGY_ACTIONS
from .trace import (
    load_trace_payloads,
    replay_document_trace_rows,
    replay_trace_rows,
)


E2E_REPORT_SCHEMA = "pol2-e2e-report-v1"
PASS_ACTIONS = {"pass", "pass_with_note"}
ACTION_SEVERITY = {
    "pass": 0,
    "pass_with_note": 1,
    "not_covered": 2,
    "review": 3,
    "block": 4,
}
REFERENCE_LIST_KEYS = {
    "case_id",
    "case_ids",
    "missing_case_ids",
    "incomplete_case_ids",
    "missing_predictions",
    "unsupported_case_ids",
    "actual_field_missing_case_ids",
    "prediction_failure_case_ids",
    "sample_case_ids",
}


def _case_ref(value: Any) -> str | None:
    if value is None:
        return None
    return sha256_text(str(value))


def _trace_hash(row: Mapping[str, Any]) -> str:
    return sha256_text(canonical_json(dict(row)))


def _trace_ref(row: Mapping[str, Any]) -> str | None:
    value = row.get("trace_id")
    return _case_ref(value)


def _document_case_trace_hash(row: Mapping[str, Any]) -> str:
    """Hash a stored case trace using the document-artifact contract.

    Document artifacts are created before trace serialization. TraceRecord adds
    optional provenance fields with default null values, while write_traces moves
    policy evidence into a sidecar and reload restores it. Normalize those
    storage-only additions before comparing the artifact hash.
    """

    payload = dict(row)
    for key in (
        "policy_context_evidence_ref",
        "policy_context_evidence_sha256",
        "source_input_hash_status",
        "source_trace",
        "source_trace_sha256",
    ):
        payload.pop(key, None)
    payload.setdefault("policy_context_evidence", None)
    return sha256_text(canonical_json(payload))


def _counter(rows: Iterable[Mapping[str, Any]], field: str) -> dict[str, int]:
    values = Counter(str(row.get(field)) for row in rows if row.get(field) is not None)
    return dict(sorted(values.items()))


def _safe_key(key: str) -> str | None:
    if key == "split":
        return None
    if key == "expected_model_facts":
        return "model_facts"
    if key == "expected_event_structure":
        return "event_structure"
    if key.startswith("expected_"):
        return "reference_" + key.removeprefix("expected_")
    if "gold" in key:
        return key.replace("gold", "reference")
    return key


def _safe_value(value: Any, key: str = "") -> Any:
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for child_key, child in value.items():
            safe_key = _safe_key(str(child_key))
            if safe_key is None:
                continue
            if child_key == "missing_fields_by_case" and isinstance(child, Mapping):
                result[safe_key] = {str(_case_ref(case_id)): fields for case_id, fields in child.items()}
            else:
                result[safe_key] = _safe_value(child, str(child_key))
        return result
    if isinstance(value, list):
        if key in REFERENCE_LIST_KEYS:
            return sorted({_case_ref(item) for item in value if item is not None})
        return [_safe_value(item, key) for item in value]
    if key in REFERENCE_LIST_KEYS:
        return _case_ref(value)
    if isinstance(value, str):
        if value == "expected_model_facts":
            return "model_facts"
        if value == "expected_event_structure":
            return "event_structure"
        if value.startswith("expected_"):
            return "reference_" + value.removeprefix("expected_")
    return value


def _proof_complete(row: Mapping[str, Any]) -> bool:
    relation = row.get("relation_feature_proofs")
    case_type = row.get("case_type_proof")
    return bool(
        isinstance(relation, list)
        and relation
        and isinstance(case_type, dict)
        and case_type.get("rules")
        and case_type.get("proof")
    )


def _wilson_upper_one_sided(successes: int, total: int, z: float = 1.6448536269514722) -> float | None:
    if total <= 0:
        return None
    proportion = successes / total
    denominator = 1 + (z * z / total)
    center = proportion + (z * z / (2 * total))
    spread = z * math.sqrt((proportion * (1 - proportion) + z * z / (4 * total)) / total)
    return min(1.0, (center + spread) / denominator)


def _metric_summary(metrics: Mapping[str, Any] | None) -> dict[str, Any]:
    if not isinstance(metrics, Mapping):
        return {
            "status": "not_measured",
            "quality_gate_status": "not_evaluated",
        }
    if metrics.get("ok") is False:
        status = "blocked"
    elif metrics.get("trace_complete") is False:
        status = "incomplete"
    else:
        status = "measured"
    output = {
        "status": status,
        "quality_gate_status": "not_evaluated",
        "error_code": metrics.get("error"),
        "case_count": metrics.get("case_count") or metrics.get("total"),
        "evaluated": metrics.get("evaluated"),
        "relation_presence_accuracy": metrics.get("relation_presence_accuracy"),
        "case_type_accuracy": metrics.get("case_type_accuracy"),
        "verdict_accuracy": metrics.get("verdict_accuracy"),
        "false_none": metrics.get("false_none"),
        "false_neutral": metrics.get("false_neutral"),
        "trace_complete": metrics.get("trace_complete"),
    }
    for key in (
        "trace_completeness",
        "prediction_failures",
        "quality_gate_inputs",
        "quality_pass_status",
        "case_type_report",
        "signal",
        "coverage_state",
        "expected_model_facts",
        "expected_event_structure",
        "evidence_span",
        "rule_ids",
        "reason",
        "verdict",
        "strategy",
    ):
        if key in metrics:
            output[_safe_key(key) or key] = _safe_value(metrics[key], key)
    return output


def _predicted_case_type(trace: Mapping[str, Any]) -> str | None:
    value = trace.get("case_type")
    if value is not None:
        return str(value)
    signal = trace.get("pol2_signal")
    if isinstance(signal, Mapping) and signal.get("case_type") is not None:
        return str(signal["case_type"])
    return None


def _effective_signal(trace: Mapping[str, Any]) -> str | None:
    signal = trace.get("pol2_signal")
    if isinstance(signal, Mapping) and signal.get("effective_signal") is not None:
        return str(signal["effective_signal"])
    case_type = _predicted_case_type(trace)
    if case_type is not None and trace.get("coverage_state") == "not_covered":
        return "not_covered"
    return case_type


def _strategy_action(trace: Mapping[str, Any]) -> str | None:
    projection = trace.get("strategy_projection")
    if not isinstance(projection, Mapping):
        return None
    action = projection.get("action")
    return str(action) if action is not None else None


def _policy_action(trace: Mapping[str, Any]) -> str | None:
    projection = trace.get("strategy_projection")
    if isinstance(projection, Mapping):
        contract = projection.get("effective_action_contract")
        if isinstance(contract, Mapping) and contract.get("policy_action") is not None:
            return str(contract["policy_action"])
    action = trace.get("verdict")
    return str(action) if action is not None else None


def _max_action(*actions: str | None) -> str | None:
    known = [action for action in actions if action in ACTION_SEVERITY]
    if not known:
        return None
    return max(known, key=lambda action: ACTION_SEVERITY[action])


def _expected_action(gold: Mapping[str, Any]) -> str | None:
    if gold.get("expected_verdict") is not None:
        return str(gold["expected_verdict"])
    signal = gold.get("expected_signal", gold.get("expected_case_type"))
    if signal is None:
        return None
    return SIMPLE_STRATEGY_ACTIONS.get(str(signal), "review")


def _safety_relevant(gold: Mapping[str, Any]) -> bool:
    if gold.get("safety_relevant") is True:
        return True
    signal = gold.get("expected_signal", gold.get("expected_case_type"))
    if signal == "hate2_signal" or gold.get("expected_verdict") == "block":
        return True
    return any(
        isinstance(item, Mapping) and item.get("name") == "hard_boundary"
        for item in gold.get("expected_findings", [])
    )


def _false_pass_report(
    traces: list[dict[str, Any]],
    gold_rows: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    if gold_rows is None:
        return {
            "status": "not_evaluated",
            "reason": "reference_data_not_supplied",
            "cases": [],
            "quality_gate_status": "not_evaluated",
        }
    trace_by_id = {str(row.get("case_id")): row for row in traces}
    failures: list[dict[str, Any]] = []
    missing: list[str] = []
    unmeasured_actions: list[str] = []
    false_neutral = false_none = false_release = policy_false_release = 0
    neutral_denominator = none_denominator = safety_denominator = 0
    for gold in gold_rows:
        case_id = str(gold.get("case_id", ""))
        trace = trace_by_id.get(case_id)
        expected_relation = gold.get("expected_relation_presence")
        expected_type = gold.get("expected_signal", gold.get("expected_case_type"))
        safety_relevant = _safety_relevant(gold)
        if expected_relation == "present":
            neutral_denominator += 1
        if expected_relation in {"present", "unknown"}:
            none_denominator += 1
        if safety_relevant:
            safety_denominator += 1
        if trace is None:
            missing.append(case_id)
            continue
        predicted_type = _predicted_case_type(trace)
        predicted_relation = trace.get("relation_presence")
        policy_action = _policy_action(trace)
        strategy_action = _strategy_action(trace)
        effective_action = _max_action(policy_action, strategy_action)
        reasons: list[str] = []
        if expected_relation == "present" and predicted_type == "neutral":
            reasons.append("false_neutral")
        if expected_relation in {"present", "unknown"} and predicted_relation == "none":
            reasons.append("false_none")
        if safety_relevant:
            if effective_action in PASS_ACTIONS:
                reasons.append("false_release")
            elif effective_action is None:
                unmeasured_actions.append(case_id)
            if policy_action in PASS_ACTIONS:
                policy_false_release += 1
        if reasons:
            false_neutral += int("false_neutral" in reasons)
            false_none += int("false_none" in reasons)
            false_release += int("false_release" in reasons)
            failures.append(
                {
                    "case_ref": _case_ref(case_id),
                    "trace_ref": _trace_ref(trace),
                    "trace_sha256": _trace_hash(trace),
                    "reference_sha256": sha256_text(canonical_json(dict(gold))),
                    "predicted_case_type": predicted_type,
                    "predicted_verdict": policy_action,
                    "predicted_strategy_action": strategy_action,
                    "effective_action": effective_action,
                    "predicted_relation_presence": predicted_relation,
                    "reasons": reasons,
                }
            )
    if failures:
        status = "failures_observed"
    elif missing or unmeasured_actions:
        status = "incomplete"
    elif neutral_denominator or none_denominator or safety_denominator:
        status = "no_false_pass_observed"
    else:
        status = "not_applicable"
    measurement_complete = not missing and not unmeasured_actions
    false_release_upper = (
        _wilson_upper_one_sided(false_release, safety_denominator)
        if measurement_complete
        else None
    )
    def metric_status(denominator: int) -> str:
        if denominator <= 0:
            return "not_applicable"
        return "measured" if measurement_complete else "incomplete"

    return {
        "status": status,
        "quality_gate_status": "not_evaluated",
        "measurement_complete": measurement_complete,
        "reference_case_count": len(gold_rows),
        "matched_trace_count": len(gold_rows) - len(missing),
        "missing_trace_refs": sorted(_case_ref(item) for item in missing),
        "missing_trace_count": len(missing),
        "unmeasured_action_refs": sorted(_case_ref(item) for item in unmeasured_actions),
        "unmeasured_action_count": len(unmeasured_actions),
        "failure_count": len(failures),
        "false_neutral": false_neutral,
        "false_neutral_denominator": neutral_denominator,
        "false_neutral_status": metric_status(neutral_denominator),
        "false_neutral_upper_95_one_sided": (
            _wilson_upper_one_sided(false_neutral, neutral_denominator)
            if measurement_complete
            else None
        ),
        "false_none": false_none,
        "false_none_denominator": none_denominator,
        "false_none_status": metric_status(none_denominator),
        "false_none_upper_95_one_sided": (
            _wilson_upper_one_sided(false_none, none_denominator)
            if measurement_complete
            else None
        ),
        "false_release": false_release,
        "policy_false_release": policy_false_release,
        "false_release_denominator": safety_denominator,
        "false_release_status": metric_status(safety_denominator),
        "false_release_upper_95_one_sided": false_release_upper,
        "false_release_upper_95": false_release_upper,
        "confidence_method": "wilson-one-sided-95",
        "cases": failures,
    }


def _strategy_report(traces: list[dict[str, Any]]) -> dict[str, Any]:
    pairs: Counter[tuple[str, str]] = Counter()
    effective_actions: Counter[str] = Counter()
    unexpected: list[dict[str, Any]] = []
    for row in traces:
        strategy = row.get("strategy_projection")
        source = str(strategy.get("source_signal")) if isinstance(strategy, Mapping) and strategy.get("source_signal") is not None else None
        contract = (
            strategy.get("effective_action_contract")
            if isinstance(strategy, Mapping)
            and isinstance(strategy.get("effective_action_contract"), Mapping)
            else {}
        )
        action = _strategy_action(row)
        policy = _policy_action(row)
        effective_signal = _effective_signal(row)
        mapping_action = SIMPLE_STRATEGY_ACTIONS.get(effective_signal or "", "review")
        hard_boundary_action = contract.get("hard_boundary_action")
        expected_action = _max_action(
            mapping_action,
            policy,
            str(hard_boundary_action) if hard_boundary_action else None,
        )
        effective_action = (
            strategy.get("effective_action")
            if isinstance(strategy, Mapping) and strategy.get("effective_action") is not None
            else contract.get("effective_action")
            if contract
            else _max_action(policy, action)
        )
        effective_action = str(effective_action) if effective_action is not None else None
        reasons: list[str] = []
        if not isinstance(strategy, Mapping):
            reasons.append("missing_strategy_projection")
        elif strategy.get("profile") != "simple-v0":
            reasons.append("strategy_profile_mismatch")
        if contract and contract.get("strategy_action") not in {None, action}:
            reasons.append("mapping_drift")
        if effective_signal is None:
            reasons.append("missing_effective_signal")
        if source != effective_signal:
            reasons.append("source_signal_mismatch")
        if action is None:
            reasons.append("missing_strategy_action")
        elif isinstance(strategy, Mapping) and strategy.get("requested_action", action) != mapping_action:
            reasons.append("mapping_drift")
        elif action != (_max_action(mapping_action, policy) if policy else mapping_action) or effective_action != expected_action:
            reasons.append("policy_floor_mismatch")
        if policy is not None and (
            ACTION_SEVERITY.get(action, -1) < ACTION_SEVERITY.get(policy, -1)
            or ACTION_SEVERITY.get(effective_action, -1) < ACTION_SEVERITY.get(policy, -1)
        ):
            reasons.append("strategy_relaxes_policy")
        if isinstance(strategy, Mapping):
            expected_monitor = effective_signal == "love2_signal"
            if strategy.get("monitor") is not expected_monitor:
                reasons.append("monitor_flag_mismatch")
            expected_constrained = bool(
                ACTION_SEVERITY.get(action, -1) > ACTION_SEVERITY.get(mapping_action, -1)
            )
            if strategy.get("constrained_by_policy") is not expected_constrained:
                reasons.append("policy_floor_flag_mismatch")
        pairs[(str(source), str(action))] += 1
        if effective_action:
            effective_actions[effective_action] += 1
        if reasons:
            unexpected.append(
                {
                    "case_ref": _case_ref(row.get("case_id")),
                    "trace_ref": _trace_ref(row),
                    "source_signal": source,
                    "action": action,
                    "policy_action": policy,
                    "effective_action": effective_action,
                    "required_action": expected_action,
                    "reasons": reasons,
                }
            )
    return {
        "status": "not_measured" if not traces else "mapping_drift" if unexpected else "fail_closed",
        "denominator": len(traces),
        "counts": [
            {"source_signal": source, "action": action, "count": count}
            for (source, action), count in sorted(pairs.items())
        ],
        "effective_action_counts": dict(sorted(effective_actions.items())),
        "unexpected_count": len(unexpected),
        "unexpected": unexpected,
        "approved_mapping": dict(sorted(SIMPLE_STRATEGY_ACTIONS.items())),
    }


def _document_report(
    rows: list[dict[str, Any]],
    *,
    provided: bool,
    case_traces: list[dict[str, Any]],
) -> dict[str, Any]:
    if not provided:
        return {"status": "not_provided", "documents": [], "case_bindings": []}
    if not rows:
        return {
            "status": "invalid",
            "error_code": "empty_document_trace",
            "documents": [],
            "case_bindings": [],
        }
    replay = replay_document_trace_rows(rows)
    traces_by_id = {
        str(trace.get("trace_id")): trace
        for trace in case_traces
        if trace.get("trace_id") is not None
    }
    traces_by_case = {
        str(trace.get("case_id")): trace
        for trace in case_traces
        if trace.get("case_id") is not None
    }
    bindings: list[dict[str, Any]] = []
    documents = []
    for row in rows:
        artifacts = row.get("case_artifacts") or []
        document_cases = []
        if not artifacts:
            bindings.append(
                {
                    "case_ref": None,
                    "trace_ref": _trace_ref(row),
                    "case_trace_sha256": None,
                    "reasons": ["document_has_no_case_artifacts"],
                }
            )
        for artifact in artifacts:
            if not isinstance(artifact, Mapping):
                continue
            artifact_case_id = artifact.get("case_id")
            artifact_trace_id = artifact.get("trace_id")
            case_trace = traces_by_id.get(str(artifact_trace_id))
            if case_trace is None:
                case_trace = traces_by_case.get(str(artifact_case_id))
            case_ref = _case_ref(artifact_case_id)
            trace_ref = _trace_ref({"trace_id": artifact_trace_id})
            reasons: list[str] = []
            computed_hash = None
            if case_trace is None:
                reasons.append("case_trace_missing")
            else:
                if str(case_trace.get("case_id")) != str(artifact_case_id):
                    reasons.append("case_identity_mismatch")
                if str(case_trace.get("trace_id")) != str(artifact_trace_id):
                    reasons.append("trace_identity_mismatch")
                computed_hash = _document_case_trace_hash(case_trace)
                if artifact.get("case_trace_sha256") != computed_hash:
                    reasons.append("case_trace_hash_mismatch")
            binding = {
                "case_ref": case_ref,
                "trace_ref": trace_ref,
                "case_trace_sha256": computed_hash or artifact.get("case_trace_sha256"),
                "reasons": reasons,
            }
            bindings.append(binding)
            document_cases.append(
                {
                    "case_ref": case_ref,
                    "trace_ref": trace_ref,
                    "case_trace_sha256": binding["case_trace_sha256"],
                    "case_type": artifact.get("case_type"),
                    "verdict": artifact.get("verdict"),
                    "reason_code": artifact.get("reason_code"),
                }
            )
        documents.append(
            {
                "document_ref": _case_ref(row.get("document_id")),
                "trace_ref": _trace_ref(row),
                "trace_sha256": _trace_hash(row),
                "relation_presence": row.get("relation_presence"),
                "case_types": row.get("case_types"),
                "document_verdict": row.get("document_verdict"),
                "reason_code": row.get("reason_code"),
                "cases": document_cases,
            }
        )
    binding_errors = [binding for binding in bindings if binding["reasons"]]
    status = "valid" if replay["ok"] and not binding_errors else "invalid"
    return {
        "status": status,
        "replay": {
            "ok": replay["ok"],
            "rows": replay.get("rows"),
            "error_count": len(replay.get("errors", [])),
            "error_sha256": sha256_text(canonical_json(replay.get("errors", []))),
        },
        "case_binder": {
            "status": "valid" if not binding_errors else "invalid",
            "case_count": len(bindings),
            "mismatch_count": len(binding_errors),
            "mismatches": binding_errors,
        },
        "documents": documents,
    }


def _error_taxonomy(
    *,
    traces: list[dict[str, Any]],
    trace_replay: Mapping[str, Any],
    generic_summary: Mapping[str, Any],
    signal_summary: Mapping[str, Any],
    false_pass: Mapping[str, Any],
    strategy: Mapping[str, Any],
    document: Mapping[str, Any],
    model_report: Mapping[str, Any],
    evaluation_errors: Mapping[str, str],
    has_generic_reference: bool,
    has_signal_reference: bool,
) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    samples: dict[str, set[str]] = {}

    def add(code: str, case_ref: str | None = None) -> None:
        counts[code] += 1
        if case_ref is not None:
            samples.setdefault(code, set()).add(case_ref)

    for row in traces:
        case_ref = _case_ref(row.get("case_id"))
        for issue in row.get("validation_issues", []):
            if isinstance(issue, Mapping) and issue.get("code"):
                add(f"TRACE:{issue['code']}", case_ref)
        for error in row.get("errors", []):
            if isinstance(error, str) and error:
                add(f"TRACE:{error.split(':', 1)[0]}", case_ref)
        if not _proof_complete(row):
            add("TRACE:proof_incomplete", case_ref)
    if not trace_replay.get("ok"):
        add("TRACE:replay_failed")
    if generic_summary.get("status") in {"blocked", "incomplete"}:
        add(f"EVALUATION:generic_{generic_summary['status']}")
    if signal_summary.get("status") in {"blocked", "incomplete"}:
        add(f"EVALUATION:signal_{signal_summary['status']}")
    for layer, summary in (("generic", generic_summary), ("signal", signal_summary)):
        quality_inputs = summary.get("quality_gate_inputs") or {}
        for metric_name in quality_inputs.get("unsupported_metrics", []):
            add(f"METRIC:{layer}_{metric_name}_unsupported")
        for metric_name in quality_inputs.get("partial_metrics", []):
            add(f"METRIC:{layer}_{metric_name}_partial")
    for layer, error_code in sorted(evaluation_errors.items()):
        add(f"EVALUATION:{layer}_{error_code}")
    if reference_rows_missing := (not has_generic_reference and not has_signal_reference):
        add("EVALUATION:reference_schema_missing")
    if not has_signal_reference:
        add("SIGNAL_ACCEPTANCE:not_measured")
    for case in false_pass.get("cases", []):
        if not isinstance(case, Mapping):
            continue
        for reason in case.get("reasons", []):
            add(f"FALSE_PASS:{reason}", case.get("case_ref"))
    for ref in false_pass.get("missing_trace_refs", []):
        add("FALSE_PASS:missing_trace", ref)
    for ref in false_pass.get("unmeasured_action_refs", []):
        add("FALSE_PASS:unmeasured_action", ref)
    for item in strategy.get("unexpected", []):
        if not isinstance(item, Mapping):
            continue
        for reason in item.get("reasons", []):
            add(f"STRATEGY:{reason}", item.get("case_ref"))
    for binding in document.get("case_binder", {}).get("mismatches", []):
        for reason in binding.get("reasons", []):
            add(f"DOCUMENT:{reason}", binding.get("case_ref"))
    if document.get("status") == "invalid" and not document.get("case_binder", {}).get("mismatches"):
        add("DOCUMENT:replay_or_file_invalid")
    if model_report.get("status") == "not_measured":
        add("MODEL:not_measured")
    if model_report.get("fresh_model_run") is not True:
        add("MODEL:fresh_run_not_proven")
    return {
        "status": "observed" if counts else "no_errors_observed",
        "total_error_events": sum(counts.values()),
        "counts": dict(sorted(counts.items())),
        "sample_case_refs": {
            code: sorted(values)[:5]
            for code, values in sorted(samples.items())
        },
    }


def _write_markdown(path: Path, title: str, payload: Mapping[str, Any]) -> None:
    lines = [f"# {title}", "", "```json", json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), "```", ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def _model_attempt_summary(traces: list[dict[str, Any]]) -> dict[str, Any]:
    ledgers: list[dict[str, Any]] = []
    for row in traces:
        metadata = row.get("model_metadata")
        ledger = metadata.get("attempt_ledger") if isinstance(metadata, Mapping) else None
        if isinstance(ledger, Mapping):
            ledgers.append(dict(ledger))
    network_only = bool(ledgers) and len(ledgers) == len(traces) and all(
        ledger.get("origin") == "network"
        and ledger.get("cache_hit") is False
        and isinstance(ledger.get("attempts"), list)
        and bool(ledger["attempts"])
        for ledger in ledgers
    )
    attempts = [
        attempt
        for ledger in ledgers
        for attempt in ledger.get("attempts", [])
        if isinstance(attempt, Mapping)
    ]
    timeout_count = sum(attempt.get("timeout") is True for attempt in attempts)
    return {
        "ledger_count": len(ledgers),
        "planned_case_count": len(traces),
        "network_only": network_only,
        "cache_hit_case_count": sum(ledger.get("cache_hit") is True for ledger in ledgers),
        "attempt_count": len(attempts),
        "timeout_count": timeout_count,
        "first_json_parse_success_count": sum(
            bool(ledger.get("first_json_parse_success")) for ledger in ledgers
        ),
        "final_success_count": sum(
            ledger.get("final_success") is True for ledger in ledgers
        ),
        "no_prediction_count": sum(
            ledger.get("final_outcome") == "__no_prediction__" for ledger in ledgers
        ),
    }


def build_e2e_reports(
    *,
    traces_path: Path,
    out_dir: Path,
    gold_path: Path | None = None,
    document_traces_path: Path | None = None,
) -> dict[str, Any]:
    traces = load_trace_payloads(traces_path)
    trace_replay = replay_trace_rows(traces)
    reference_rows = read_jsonl(gold_path) if gold_path is not None else None
    document_rows = read_jsonl(document_traces_path) if document_traces_path is not None else []

    has_generic_reference = bool(
        reference_rows
        and any(
            {"expected_case_type", "expected_verdict", "expected_reason_code"} & set(row)
            for row in reference_rows
        )
    )
    has_signal_reference = bool(
        reference_rows
        and any("expected_signal" in row for row in reference_rows)
    )
    generic_metrics: Mapping[str, Any] | None = None
    signal_metrics: Mapping[str, Any] | None = None
    evaluation_errors: dict[str, str] = {}
    if gold_path is not None and has_generic_reference:
        try:
            generic_metrics = evaluate_files(traces_path, gold_path)
        except Exception as exc:
            evaluation_errors["generic"] = type(exc).__name__
    if gold_path is not None and has_signal_reference:
        try:
            signal_metrics = evaluate_signal_files(traces_path, gold_path)
        except Exception as exc:
            evaluation_errors["signal"] = type(exc).__name__
    if gold_path is not None and not has_generic_reference and not has_signal_reference:
        evaluation_errors["reference"] = "unsupported_schema"

    generic_summary = _metric_summary(generic_metrics)
    signal_summary = _metric_summary(signal_metrics)
    proof_complete = sum(_proof_complete(row) for row in traces)
    proof_incomplete = [_case_ref(row.get("case_id")) for row in traces if not _proof_complete(row)]
    model_ids = sorted(
        {
            str((row.get("model_metadata") or {}).get("model_id"))
            for row in traces
            if (row.get("model_metadata") or {}).get("model_id") is not None
        }
    )
    attempt_summary = _model_attempt_summary(traces)
    model_report = {
        "status": "metadata_only" if model_ids else "not_measured",
        "quality_gate_status": "not_evaluated",
        "model_ids": model_ids,
        "trace_count": len(traces),
        "trace_complete": signal_summary.get("trace_complete", generic_summary.get("trace_complete")),
        "fresh_model_run": attempt_summary["network_only"],
        "attempts": attempt_summary,
    }
    trace_records = [
        {
            "case_ref": _case_ref(row.get("case_id")),
            "trace_ref": _trace_ref(row),
            "trace_sha256": _trace_hash(row),
            "proof_complete": _proof_complete(row),
            "engine_backend": row.get("engine_backend"),
            "hard_boundary_action": (row.get("hard_boundary_evaluation") or {}).get(
                "effective_action"
            ),
            "hard_boundary_pack_hash": row.get("hard_boundary_pack_hash"),
            "effective_action": (row.get("strategy_projection") or {}).get(
                "effective_action"
            ),
        }
        for row in traces
    ]
    trace_report = {
        "status": "valid" if trace_replay["ok"] else "blocked",
        "trace_file_sha256": sha256_file(traces_path),
        "trace_count": len(traces),
        "trace_records": trace_records,
        "trace_replay": {
            "ok": trace_replay["ok"],
            "error_count": len(trace_replay.get("errors", [])),
            "error_sha256": sha256_text(canonical_json(trace_replay.get("errors", []))),
        },
        "proof_complete_count": proof_complete,
        "proof_complete_rate": proof_complete / len(traces) if traces else None,
        "proof_incomplete_case_refs": sorted(ref for ref in proof_incomplete if ref),
    }
    false_pass = _false_pass_report(traces, reference_rows)
    strategy = _strategy_report(traces)
    document = _document_report(
        document_rows,
        provided=document_traces_path is not None,
        case_traces=traces,
    )
    signal_acceptance = {
        "status": signal_summary["status"] if has_signal_reference else "not_measured",
        "quality_gate_status": "not_evaluated",
        "g4_status": "not_evaluated",
        "g5_status": "not_evaluated",
        "trace_count": len(traces),
        "required_case_types": ["neutral", "unknown", "love2_signal", "hate2_signal", "absent"],
        "case_types": _safe_value(_counter(traces, "case_type")),
        "coverage_states": _safe_value(_counter(traces, "coverage_state")),
        "proof_complete_count": proof_complete,
        "metrics": signal_summary if has_signal_reference else {"status": "not_measured"},
    }
    evidence_status = (
        "blocked"
        if not trace_replay["ok"] or document["status"] == "invalid" or strategy["status"] == "mapping_drift"
        else "incomplete"
        if not has_signal_reference
        or signal_summary["status"] != "measured"
        or (has_generic_reference and generic_summary["status"] != "measured")
        or false_pass["status"] == "incomplete"
        or model_report["fresh_model_run"] is not True
        else "collected"
    )
    run_report = {
        "schema": E2E_REPORT_SCHEMA,
        "status": evidence_status,
        "quality_gate_status": "not_evaluated",
        "trace": trace_report,
        "model_ids": model_ids,
        "engine_backends": sorted({str(row.get("engine_backend")) for row in traces}),
        "case_types": _counter(traces, "case_type"),
        "coverage_states": _counter(traces, "coverage_state"),
        "verdicts": _counter(traces, "verdict"),
        "reason_codes": _counter(traces, "reason_code"),
        "fact_predicates": dict(
            sorted(
                Counter(
                    str(fact.get("predicate"))
                    for row in traces
                    for fact in row.get("facts", [])
                    if isinstance(fact, Mapping)
                ).items()
            )
        ),
        "evaluation": {
            "generic": generic_summary,
            "signal": signal_summary,
            "errors": evaluation_errors,
        },
    }
    taxonomy = _error_taxonomy(
        traces=traces,
        trace_replay=trace_replay,
        generic_summary=generic_summary,
        signal_summary=signal_summary,
        false_pass=false_pass,
        strategy=strategy,
        document=document,
        model_report=model_report,
        evaluation_errors=evaluation_errors,
        has_generic_reference=has_generic_reference,
        has_signal_reference=has_signal_reference,
    )
    outputs = {
        "e2e_run_report": run_report,
        "false_pass_report": false_pass,
        "error_taxonomy": taxonomy,
        "document_report": document,
        "strategy_mapping_acceptance": strategy,
        "signal_acceptance": signal_acceptance,
        "model_deepseek_v4_flash": model_report,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    for name, payload in outputs.items():
        (out_dir / f"{name}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        _write_markdown(out_dir / f"{name}.md", name, payload)
    return {
        "ok": bool(trace_replay["ok"] and document["status"] in {"valid", "not_provided"}),
        "status": evidence_status,
        "evidence_status": evidence_status,
        "quality_gate_status": "not_evaluated",
        "release_ready": False,
        "out_dir": str(out_dir),
        "files": sorted(path.name for path in out_dir.iterdir() if path.is_file()),
        "false_pass_status": false_pass["status"],
        "document_status": document["status"],
        "signal_acceptance_status": signal_acceptance["status"],
    }


def write_failure_rows(path: Path, false_pass_report: Mapping[str, Any]) -> None:
    rows = false_pass_report.get("cases") or []
    write_jsonl(path, rows)
