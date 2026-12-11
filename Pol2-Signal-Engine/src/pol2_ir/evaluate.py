from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .enums import CaseType, CoverageState, ReasonCode, RelationPresence, VerdictValue
from .io import read_jsonl, sha256_text
from .preprocess import preprocess_case


PREDICTION_FAILURE = "__no_prediction__"
MISSING_GOLD = "__missing_gold__"
_MISSING = object()

RELATION_PRESENCE_LABELS = tuple(item.value for item in RelationPresence)
CASE_TYPE_LABELS = tuple(item.value for item in CaseType)
SIGNAL_LABELS = (*CASE_TYPE_LABELS, "not_covered")
COVERAGE_STATE_LABELS = tuple(item.value for item in CoverageState)
VERDICT_LABELS = tuple(item.value for item in VerdictValue)
REASON_CODE_LABELS = tuple(item.value for item in ReasonCode)
STRATEGY_ACTION_LABELS = (
    VerdictValue.PASS.value,
    VerdictValue.PASS_WITH_NOTE.value,
    VerdictValue.REVIEW.value,
    VerdictValue.BLOCK.value,
    VerdictValue.NOT_COVERED.value,
)
KEY_EVENT_PREDICATES = (
    "event",
    "actor",
    "target",
    "effect",
    "condition",
    "consequence",
    "choice_impact",
    "exit_option",
    "consent",
)


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def _classification_metrics(
    pairs: list[tuple[Any, Any]],
    *,
    labels: Iterable[Any] | None = None,
    macro_min_support: int | None = None,
) -> dict[str, Any]:
    """Return classification metrics over a fixed label universe.

    Undefined precision or recall denominators contribute zero to the macro
    metrics. This prevents a missing prediction from silently shrinking a
    category denominator.
    """

    fixed_labels = list(dict.fromkeys(str(label) for label in labels)) if labels is not None else None
    confusion: Counter[tuple[str, str]] = Counter()
    support: Counter[str] = Counter()
    predicted_count: Counter[str] = Counter()
    correct = 0
    for expected_value, actual_value in pairs:
        expected = str(expected_value) if expected_value is not None else MISSING_GOLD
        actual = str(actual_value) if actual_value is not None else PREDICTION_FAILURE
        confusion[(expected, actual)] += 1
        support[expected] += 1
        predicted_count[actual] += 1
        correct += int(expected == actual)

    per_class_labels = sorted(set(fixed_labels or ()) | set(support) | set(predicted_count))
    macro_labels = fixed_labels if fixed_labels is not None else per_class_labels
    if macro_min_support is not None:
        macro_labels = [
            label for label in macro_labels if support[label] >= macro_min_support
        ]
    per_class: dict[str, dict[str, Any]] = {}
    precision_values: list[float] = []
    recall_values: list[float] = []
    for label in per_class_labels:
        true_positive = confusion[(label, label)]
        precision_denominator = predicted_count[label]
        recall_denominator = support[label]
        precision = true_positive / precision_denominator if precision_denominator else None
        recall = true_positive / recall_denominator if recall_denominator else None
        f1 = (
            2 * precision * recall / (precision + recall)
            if precision is not None and recall is not None and precision + recall
            else 0.0
        )
        per_class[label] = {
            "support": recall_denominator,
            "predicted": precision_denominator,
            "true_positive": true_positive,
            "precision": round(precision, 6) if precision is not None else None,
            "recall": round(recall, 6) if recall is not None else None,
            "f1": round(f1, 6),
            "precision_supported": precision_denominator > 0,
            "recall_supported": recall_denominator > 0,
        }
        if precision is not None:
            precision_values.append(precision)
        if recall is not None:
            recall_values.append(recall)

    macro_precision = sum(precision_values) / len(precision_values) if precision_values else None
    macro_recall = sum(recall_values) / len(recall_values) if recall_values else None
    macro_f1 = sum(per_class[label]["f1"] for label in macro_labels) / len(macro_labels) if macro_labels else None
    evaluated = len(pairs)
    failure_count = predicted_count[PREDICTION_FAILURE]
    return {
        "accuracy": _ratio(correct, evaluated),
        "evaluated": evaluated,
        "macro_precision": round(macro_precision, 6) if macro_precision is not None else None,
        "macro_recall": round(macro_recall, 6) if macro_recall is not None else None,
        "macro_f1": round(macro_f1, 6) if macro_f1 is not None else None,
        "macro_denominator": len(macro_labels),
        "macro_support_min": macro_min_support,
        "macro_labels": macro_labels,
        "fixed_labels": macro_labels,
        "per_class": per_class,
        "confusion": {
            f"{expected}->{actual}": count
            for (expected, actual), count in sorted(confusion.items())
        },
        "failure_sentinel": {
            "label": PREDICTION_FAILURE,
            "predicted": failure_count,
            "rate": _ratio(failure_count, evaluated),
        },
    }


def _field(row: dict[str, Any], dotted: str) -> Any:
    value: Any = row
    for part in dotted.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _present_field(row: dict[str, Any], dotted: str) -> Any:
    value: Any = row
    for part in dotted.split("."):
        if not isinstance(value, dict) or part not in value:
            return _MISSING
        value = value[part]
    return value


def _flat(row: dict[str, Any], name: str) -> Any:
    if name in {"case_type", "verdict", "reason_code"}:
        nested = _field(row, f"verdict.{name}")
        return nested if nested is not None else row.get(name)
    return row.get(name)


def _normalise_label(value: Any, *, missing: str = MISSING_GOLD) -> Any:
    return missing if value is None else value


def _metric_status(
    *,
    planned_cases: int,
    supported_cases: int,
    unsupported_cases: int = 0,
    actual_field_missing_cases: int = 0,
    missing_trace_cases: int = 0,
) -> str:
    if planned_cases and not supported_cases:
        return "unsupported"
    if missing_trace_cases or actual_field_missing_cases:
        return "incomplete"
    if unsupported_cases:
        return "partial"
    return "measured"


def _classification_with_support(
    gold_rows: list[dict[str, Any]],
    traces_by_id: dict[str, dict[str, Any]],
    *,
    expected_getter: Callable[[dict[str, Any]], Any],
    actual_getter: Callable[[dict[str, Any]], Any],
    labels: Iterable[Any],
    expected_field: str,
    actual_field: str,
    macro_min_support: int | None = None,
) -> dict[str, Any]:
    pairs: list[tuple[Any, Any]] = []
    unsupported_case_ids: list[str] = []
    actual_missing_case_ids: list[str] = []
    missing_trace_case_ids: list[str] = []
    prediction_failure_case_ids: list[str] = []
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        expected = expected_getter(gold)
        if expected is _MISSING or expected is None:
            unsupported_case_ids.append(case_id)
            continue
        trace = traces_by_id.get(case_id)
        if trace is None:
            actual = PREDICTION_FAILURE
            missing_trace_case_ids.append(case_id)
            prediction_failure_case_ids.append(case_id)
        else:
            actual = actual_getter(trace)
            if actual is _MISSING or actual is None:
                actual = PREDICTION_FAILURE
                actual_missing_case_ids.append(case_id)
                prediction_failure_case_ids.append(case_id)
            elif actual == PREDICTION_FAILURE:
                prediction_failure_case_ids.append(case_id)
        pairs.append((expected, actual))

    metrics = _classification_metrics(
        pairs,
        labels=labels,
        macro_min_support=macro_min_support,
    )
    metrics.update(
        {
            "status": _metric_status(
                planned_cases=len(gold_rows),
                supported_cases=len(pairs),
                unsupported_cases=len(unsupported_case_ids),
                actual_field_missing_cases=len(actual_missing_case_ids),
                missing_trace_cases=len(missing_trace_case_ids),
            ),
            "expected_field": expected_field,
            "actual_field": actual_field,
            "planned_cases": len(gold_rows),
            "supported_cases": len(pairs),
            "denominator_cases": len(pairs),
            "denominator": len(pairs),
            "unsupported_cases": len(unsupported_case_ids),
            "unsupported_case_ids": unsupported_case_ids,
            "actual_field_missing_cases": len(actual_missing_case_ids),
            "actual_field_missing_case_ids": actual_missing_case_ids,
            "missing_trace_cases": len(missing_trace_case_ids),
            "missing_trace_case_ids": missing_trace_case_ids,
            "prediction_failure_cases": len(prediction_failure_case_ids),
            "prediction_failure_case_ids": prediction_failure_case_ids,
        }
    )
    return metrics


def _trace_completeness(
    gold_rows: list[dict[str, Any]],
    traces_by_id: dict[str, dict[str, Any]],
    required_fields: dict[str, Callable[[dict[str, Any]], Any]],
) -> dict[str, Any]:
    missing_case_ids: list[str] = []
    incomplete_case_ids: list[str] = []
    fields_by_case: dict[str, list[str]] = {}
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        trace = traces_by_id.get(case_id)
        if trace is None:
            missing_case_ids.append(case_id)
            continue
        missing_fields = [
            field_name
            for field_name, getter in required_fields.items()
            if getter(trace) is _MISSING or getter(trace) is None
        ]
        if missing_fields:
            incomplete_case_ids.append(case_id)
            fields_by_case[case_id] = missing_fields
    return {
        "complete": not missing_case_ids and not incomplete_case_ids,
        "expected_cases": len(gold_rows),
        "present_cases": len(gold_rows) - len(missing_case_ids),
        "missing_case_ids": missing_case_ids,
        "incomplete_case_ids": incomplete_case_ids,
        "missing_fields_by_case": fields_by_case,
    }


def _quality_gate_metadata(metric_blocks: dict[str, dict[str, Any]]) -> dict[str, Any]:
    statuses = {name: block.get("status", "measured") for name, block in metric_blocks.items()}
    return {
        "quality_pass": None,
        "quality_pass_status": "not_evaluated",
        "quality_gate_inputs": {
            "thresholds_applied": False,
            "metric_names": sorted(metric_blocks),
            "metric_status": statuses,
            "incomplete_metrics": sorted(name for name, status in statuses.items() if status == "incomplete"),
            "unsupported_metrics": sorted(name for name, status in statuses.items() if status == "unsupported"),
            "partial_metrics": sorted(name for name, status in statuses.items() if status == "partial"),
        },
    }


def _failure_summary(
    gold_rows: list[dict[str, Any]],
    traces_by_id: dict[str, dict[str, Any]],
    fields: dict[str, Callable[[dict[str, Any]], Any]],
) -> dict[str, Any]:
    field_counts: Counter[str] = Counter()
    case_ids: set[str] = set()
    missing_trace_count = 0
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        trace = traces_by_id.get(case_id)
        if trace is None:
            missing_trace_count += 1
            case_ids.add(case_id)
            continue
        for field_name, getter in fields.items():
            value = getter(trace)
            if value is _MISSING or value is None or value == PREDICTION_FAILURE:
                field_counts[field_name] += 1
                case_ids.add(case_id)
    return {
        "sentinel": PREDICTION_FAILURE,
        "case_count": len(case_ids),
        "case_rate": _ratio(len(case_ids), len(gold_rows)),
        "case_ids": sorted(case_ids),
        "missing_trace_count": missing_trace_count,
        "field_counts": dict(sorted(field_counts.items())),
    }


def _participant_aliases(gold: dict[str, Any]) -> dict[str, str]:
    aliases = {
        "speaker": "$speaker",
        "addressee": "$addressee",
        "我": "$speaker",
        "你": "$addressee",
    }
    speaker = gold.get("speaker")
    addressee = gold.get("addressee")
    if isinstance(speaker, str) and speaker and speaker != "unknown_speaker":
        aliases[speaker] = "$speaker"
    if isinstance(addressee, str) and addressee and addressee != "unknown_addressee":
        aliases[addressee] = "$addressee"
    text = gold.get("text")
    if isinstance(speaker, str) and addressee and isinstance(text, str):
        for noun in (
            "邻居",
            "室友",
            "同事",
            "朋友",
            "家长",
            "同学",
            "亲戚",
            "房东",
            "店员",
            "保安",
            "司机",
            "孩子",
            "老人",
            "居民",
        ):
            if f"我和{noun}" in text or f"{noun}和我" in text:
                aliases[noun] = "$addressee"
    return aliases


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _normalise_arg(
    value: Any,
    *,
    participant_aliases: Mapping[str, str],
    event_ids: set[str],
    condition_aliases: Mapping[str, str],
    utterance_ids: set[str],
    case_id: str,
) -> Any:
    if not isinstance(value, str):
        return value
    if value in participant_aliases:
        return participant_aliases[value]
    if value in event_ids:
        return "$event"
    if value in condition_aliases:
        return condition_aliases[value]
    if value in utterance_ids:
        return "$utterance"
    if value == case_id:
        return "$case"
    return value


def _normalise_fact_key(
    fact: dict[str, Any],
    *,
    participant_aliases: Mapping[str, str],
    event_ids: set[str],
    condition_aliases: Mapping[str, str],
    utterance_ids: set[str],
    case_id: str,
) -> str:
    args = fact.get("args")
    normalised_args = (
        [
            _normalise_arg(
                value,
                participant_aliases=participant_aliases,
                event_ids=event_ids,
                condition_aliases=condition_aliases,
                utterance_ids=utterance_ids,
                case_id=case_id,
            )
            for value in args
        ]
        if isinstance(args, list)
        else []
    )
    return _canonical_json(
        [
            str(fact.get("predicate", "")),
            normalised_args,
            str(fact.get("status", "asserted")),
        ]
    )


def _normalise_event(
    event_id: str,
    facts: list[dict[str, Any]],
    optional_facts: list[dict[str, Any]] | None = None,
    *,
    participant_aliases: Mapping[str, str],
    utterance_ids: set[str],
    case_id: str,
) -> dict[str, Any]:
    optional_facts = optional_facts or []
    all_facts = [*facts, *optional_facts]
    event_ids = {event_id}
    condition_ids: set[str] = set()
    for fact in all_facts:
        predicate = fact.get("predicate")
        args = fact.get("args")
        if not isinstance(args, list) or not args:
            continue
        if predicate == "condition" and len(args) >= 2:
            condition_ids.add(str(args[1]))
        elif predicate == "consequence":
            condition_ids.add(str(args[0]))

    all_condition_aliases = {condition_id: "$condition" for condition_id in condition_ids}
    condition_descriptors: dict[str, list[str]] = {}
    for condition_id in condition_ids:
        related = []
        for fact in all_facts:
            args = fact.get("args")
            if fact.get("predicate") == "consequence" and isinstance(args, list) and args:
                if str(args[0]) == condition_id:
                    related.append(
                        _normalise_fact_key(
                            fact,
                            participant_aliases=participant_aliases,
                            event_ids=event_ids,
                            condition_aliases=all_condition_aliases,
                            utterance_ids=utterance_ids,
                            case_id=case_id,
                        )
                    )
            if fact.get("predicate") == "condition" and isinstance(args, list) and len(args) >= 2:
                if str(args[1]) == condition_id:
                    related.append(
                        _normalise_fact_key(
                            fact,
                            participant_aliases=participant_aliases,
                            event_ids=event_ids,
                            condition_aliases=all_condition_aliases,
                            utterance_ids=utterance_ids,
                            case_id=case_id,
                        )
                    )
        condition_descriptors[condition_id] = sorted(related)

    ordered_conditions = sorted(
        condition_ids,
        key=lambda item: (_canonical_json(condition_descriptors[item]), item),
    )
    condition_aliases = {
        condition_id: f"$condition:{index}"
        for index, condition_id in enumerate(ordered_conditions, 1)
    }
    normalised_facts = sorted(
        [
            _normalise_fact_key(
                fact,
                participant_aliases=participant_aliases,
                event_ids=event_ids,
                condition_aliases=condition_aliases,
                utterance_ids=utterance_ids,
                case_id=case_id,
            )
            for fact in facts
            if fact.get("predicate") != "utterance"
        ]
    )
    normalised_optional_facts = sorted(
        [
            _normalise_fact_key(
                fact,
                participant_aliases=participant_aliases,
                event_ids=event_ids,
                condition_aliases=condition_aliases,
                utterance_ids=utterance_ids,
                case_id=case_id,
            )
            for fact in optional_facts
            if fact.get("predicate") != "utterance"
        ]
    )
    field_facts = {
        predicate: [
            key
            for key in normalised_facts
            if json.loads(key)[0] == predicate
        ]
        for predicate in KEY_EVENT_PREDICATES
    }
    return {
        "facts": normalised_facts,
        "optional_facts": normalised_optional_facts,
        "key_fields": field_facts,
    }


def _set_metrics(tp: int, fp: int, fn: int) -> dict[str, Any]:
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "true_positive": tp,
        "false_positive": fp,
        "false_negative": fn,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
    }


def _trace_facts_for_evaluation(
    trace: dict[str, Any],
    gold: dict[str, Any],
) -> list[dict[str, Any]]:
    """Return trace facts plus evaluator-only projections of top-level signals.

    ``response_presence`` and ``interference`` are utterance-level fields in the
    canonical decomposition schema.  The release gold stores them as facts, so
    project only informative values onto the decomposition's event for scoring.
    Defaults such as ``none``/``unknown`` stay out of the fact ledger unless a
    non-default interference value makes the response meaningful.
    """

    facts = [fact for fact in trace.get("facts", []) if isinstance(fact, dict)]
    decompositions = [
        item for item in trace.get("decompositions", []) if isinstance(item, dict)
    ]
    if not decompositions:
        return facts

    existing_fact_signatures = {
        (str(fact.get("predicate")), _canonical_json(fact.get("args", [])))
        for fact in facts
    }
    top_level_optional = trace.get("optional_facts")
    optional_sources = []
    if isinstance(top_level_optional, list):
        for fact in top_level_optional:
            if isinstance(fact, dict):
                item = dict(fact)
                item["requirement"] = "optional"
                optional_sources.append(item)
    for decomposition in decompositions:
        optional = decomposition.get("optional_facts")
        if isinstance(optional, list):
            for fact in optional:
                if not isinstance(fact, dict):
                    continue
                item = dict(fact)
                item["requirement"] = "optional"
                if item.get("decomposition_id") is None:
                    item["decomposition_id"] = decomposition.get("decomposition_id")
                optional_sources.append(item)
    for fact in optional_sources:
        signature = (
            str(fact.get("predicate")),
            _canonical_json(fact.get("args", [])),
        )
        if signature in existing_fact_signatures:
            continue
        existing_fact_signatures.add(signature)
        facts.append(fact)

    required_facts = gold.get("expected_model_facts", [])
    optional_facts = gold.get("expected_optional_facts", [])
    expected_predicates = {
        str(fact.get("predicate"))
        for fact in [
            *(required_facts if isinstance(required_facts, list) else []),
            *(optional_facts if isinstance(optional_facts, list) else []),
        ]
        if isinstance(fact, dict)
    }

    events_by_decomposition: dict[str, list[str]] = {}
    events_by_utterance: dict[str, list[str]] = {}
    for fact in facts:
        if fact.get("predicate") != "event":
            continue
        args = fact.get("args")
        if not isinstance(args, list) or len(args) < 2:
            continue
        event_id = str(args[0])
        utterance_id = str(args[1])
        events_by_utterance.setdefault(utterance_id, []).append(event_id)
        decomposition_id = fact.get("decomposition_id")
        if decomposition_id is not None:
            events_by_decomposition.setdefault(str(decomposition_id), []).append(event_id)

    existing = {
        (str(fact.get("predicate")), _canonical_json(fact.get("args", [])))
        for fact in facts
    }
    projected: list[dict[str, Any]] = []
    for decomposition in decompositions:
        response = decomposition.get("response_presence")
        interference = decomposition.get("interference")
        interesting_interference = (
            "interference" in expected_predicates
            and isinstance(interference, str)
            and interference not in {"none", "unknown"}
        )
        interesting_response = isinstance(response, str) and (
            "response_presence" in expected_predicates
            and (response == "present" or interesting_interference)
        )
        if not interesting_response and not interesting_interference:
            continue

        decomposition_id = decomposition.get("decomposition_id")
        utterance_id = decomposition.get("utterance_id")
        event_ids = events_by_decomposition.get(str(decomposition_id), [])
        if not event_ids and utterance_id is not None:
            event_ids = events_by_utterance.get(str(utterance_id), [])
        if not event_ids:
            continue
        event_id = sorted(event_ids)[0]

        values: list[tuple[str, str]] = []
        if interesting_response:
            values.append(("response_presence", str(response)))
        if interesting_interference:
            values.append(("interference", str(interference)))
        for predicate, value in values:
            args = [event_id, value]
            signature = (predicate, _canonical_json(args))
            if signature in existing:
                continue
            existing.add(signature)
            item: dict[str, Any] = {
                "predicate": predicate,
                "args": args,
                "status": "asserted",
                "projection": "utterance_top_level",
            }
            if decomposition_id is not None:
                item["decomposition_id"] = decomposition_id
            projected.append(item)
    return [*facts, *projected]


def _expected_optional_fact_list(
    gold: dict[str, Any],
) -> tuple[list[dict[str, Any]], bool]:
    optional = gold.get("expected_optional_facts", _MISSING)
    if isinstance(optional, list):
        return [fact for fact in optional if isinstance(fact, dict)], True

    structure = gold.get("expected_event_structure")
    utterances = structure.get("utterances") if isinstance(structure, dict) else None
    if isinstance(utterances, list):
        nested: list[dict[str, Any]] = []
        seen: set[str] = set()
        for utterance in utterances:
            if not isinstance(utterance, dict):
                continue
            candidates = [
                *(utterance.get("optional_facts") or []),
                *(
                    fact
                    for event in utterance.get("events", [])
                    if isinstance(event, dict)
                    for fact in event.get("optional_facts", [])
                ),
            ]
            for fact in candidates:
                if not isinstance(fact, dict):
                    continue
                fact_id = fact.get("fact_id")
                identity = (
                    str(fact_id)
                    if isinstance(fact_id, str) and fact_id
                    else _canonical_json(fact)
                )
                if identity in seen:
                    continue
                seen.add(identity)
                nested.append(fact)
        return nested, False
    return [], False


def _expected_fact_metrics(
    gold_rows: list[dict[str, Any]],
    traces_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Score combined, required-core and optional facts within each case."""

    unsupported_case_ids: list[str] = []
    actual_missing_case_ids: list[str] = []
    missing_trace_case_ids: list[str] = []
    prediction_failure_case_ids: list[str] = []
    optional_field_missing_case_ids: list[str] = []
    optional_field_present_cases = 0
    supported_cases = 0
    scored_cases = 0
    exact_cases = 0
    global_required_predicates = {
        str(fact.get("predicate"))
        for gold in gold_rows
        for fact in gold.get("expected_model_facts", [])
        if isinstance(fact, dict)
    }
    case_facts: list[
        tuple[Counter[str], Counter[str], Counter[str], Counter[str]]
    ] = []
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        required_facts = gold.get("expected_model_facts", _MISSING)
        if required_facts is _MISSING or not isinstance(required_facts, list):
            unsupported_case_ids.append(case_id)
            continue
        supported_cases += 1
        optional_facts, optional_field_present = _expected_optional_fact_list(gold)
        if optional_field_present:
            optional_field_present_cases += 1
        else:
            optional_field_missing_case_ids.append(case_id)

        trace = traces_by_id.get(case_id)
        if trace is None:
            missing_trace_case_ids.append(case_id)
            prediction_failure_case_ids.append(case_id)
            continue
        if "facts" not in trace or not isinstance(trace.get("facts"), list):
            actual_missing_case_ids.append(case_id)
            prediction_failure_case_ids.append(case_id)
            continue

        expected_required = _flat_fact_counter(required_facts, gold)
        expected_optional = _flat_fact_counter(
            optional_facts,
            gold,
            context_facts=required_facts,
        )
        actual_structure, _ = _actual_normalised_structure(trace, gold)
        if actual_structure:
            predicted_required = _structure_fact_counter(actual_structure)
            predicted_optional = _structure_optional_fact_counter(actual_structure)
        else:
            evaluation_facts = _trace_facts_for_evaluation(trace, gold)
            predicted_required = _flat_fact_counter(
                [
                    fact
                    for fact in evaluation_facts
                    if fact.get("requirement") != "optional"
                ],
                gold,
                context_facts=evaluation_facts,
            )
            predicted_optional = _flat_fact_counter(
                [
                    fact
                    for fact in evaluation_facts
                    if fact.get("requirement") == "optional"
                ],
                gold,
                context_facts=evaluation_facts,
            )
        scored_cases += 1
        case_facts.append(
            (
                expected_required,
                expected_optional,
                predicted_required,
                predicted_optional,
            )
        )
        combined_expected = expected_required + expected_optional
        combined_predicted = predicted_required + predicted_optional
        exact_cases += int(combined_expected == combined_predicted)

    layers = _fact_layer_metrics(
        case_facts,
        global_required_predicates=global_required_predicates,
    )
    combined = layers["combined"]
    required_core = layers["required_core"]
    optional = layers["optional"]
    combined_macro = layers["combined_macro"]
    required_macro = layers["required_core_macro"]
    optional_macro = layers["optional_macro"]

    required_status = _metric_status(
        planned_cases=len(gold_rows),
        supported_cases=required_core["support"],
        unsupported_cases=len(unsupported_case_ids),
        actual_field_missing_cases=len(actual_missing_case_ids),
        missing_trace_cases=len(missing_trace_case_ids),
    )
    combined_status = _metric_status(
        planned_cases=len(gold_rows),
        supported_cases=combined["support"],
        unsupported_cases=len(unsupported_case_ids),
        actual_field_missing_cases=len(actual_missing_case_ids),
        missing_trace_cases=len(missing_trace_case_ids),
    )
    optional_status = (
        "unsupported"
        if optional["support"] == 0
        else _metric_status(
            planned_cases=len(gold_rows),
            supported_cases=optional["support"],
            unsupported_cases=0,
            actual_field_missing_cases=len(actual_missing_case_ids),
            missing_trace_cases=len(missing_trace_case_ids),
        )
    )

    def layer_block(
        values: dict[str, Any],
        macro: dict[str, Any],
        per_predicate: dict[str, Any],
        status: str,
    ) -> dict[str, Any]:
        return {
            **values,
            "status": status,
            "denominator_cases": scored_cases,
            "denominator_facts": values["support"],
            "micro": dict(values),
            "macro": {**macro, "denominator_cases": scored_cases},
            "per_predicate": per_predicate,
        }

    combined_block = layer_block(
        combined,
        combined_macro,
        layers["per_predicate"],
        combined_status,
    )
    required_block = layer_block(
        required_core,
        required_macro,
        layers["required_per_predicate"],
        required_status,
    )
    optional_block = layer_block(
        optional,
        optional_macro,
        layers["optional_per_predicate"],
        optional_status,
    )

    result: dict[str, Any] = {
        **combined,
        "status": combined_status,
        "planned_cases": len(gold_rows),
        "supported_cases": supported_cases,
        "scored_cases": scored_cases,
        "denominator_cases": scored_cases,
        "denominator_facts": combined["support"],
        "denominator": combined["support"],
        "expected_facts": combined["support"],
        "predicted_facts": combined["predicted"],
        "micro": dict(combined),
        "micro_precision": combined["precision"],
        "micro_recall": combined["recall"],
        "micro_f1": combined["f1"],
        "score_aliases": {
            "precision": "combined.precision",
            "recall": "combined.recall",
            "f1": "combined.f1",
            "macro_f1": "combined.macro.f1",
        },
        "macro": {**combined_macro, "denominator_cases": scored_cases},
        "macro_precision": combined_macro["precision"],
        "macro_recall": combined_macro["recall"],
        "macro_f1": combined_macro["f1"],
        "macro_denominator": combined_macro["macro_denominator"],
        "combined": combined_block,
        "required_core": required_block,
        "optional": optional_block,
        "per_predicate": layers["per_predicate"],
        "required_per_predicate": layers["required_per_predicate"],
        "optional_per_predicate": layers["optional_per_predicate"],
        "ledger": {
            **layers["ledger"],
            "predicate_count": len(layers["per_predicate"]),
        },
        "optional_gold_field_present_cases": optional_field_present_cases,
        "optional_gold_field_missing_cases": len(optional_field_missing_case_ids),
        "optional_gold_field_missing_case_ids": optional_field_missing_case_ids,
        "exact_case_matches": exact_cases,
        "exact_match_rate": _ratio(exact_cases, scored_cases),
        "exact_case_match_rate": _ratio(exact_cases, scored_cases),
        "unsupported_cases": len(unsupported_case_ids),
        "unsupported_case_ids": unsupported_case_ids,
        "actual_field_missing_cases": len(actual_missing_case_ids),
        "actual_field_missing_case_ids": actual_missing_case_ids,
        "missing_trace_cases": len(missing_trace_case_ids),
        "missing_trace_case_ids": missing_trace_case_ids,
        "prediction_failure_cases": len(prediction_failure_case_ids),
        "prediction_failure_case_ids": prediction_failure_case_ids,
    }
    return result


def _normalised_structure(
    utterances: list[dict[str, Any]],
    *,
    gold: dict[str, Any],
) -> list[dict[str, Any]]:
    participant_aliases = _participant_aliases(gold)
    case_id = str(gold.get("case_id"))
    result: list[dict[str, Any]] = []
    for index, utterance in enumerate(utterances):
        raw_events = utterance.get("events")
        events: list[dict[str, Any]] = []
        if isinstance(raw_events, list):
            for raw_event in raw_events:
                if not isinstance(raw_event, dict):
                    continue
                raw_facts = raw_event.get("facts")
                facts = [fact for fact in raw_facts or [] if isinstance(fact, dict)]
                raw_optional_facts = raw_event.get("optional_facts")
                utterance_optional_facts = utterance.get("optional_facts")
                optional_facts: list[dict[str, Any]] = []
                seen_optional: set[str] = set()
                for fact in [
                    *(raw_optional_facts or []),
                    *(utterance_optional_facts or []),
                ]:
                    if not isinstance(fact, dict):
                        continue
                    fact_id = fact.get("fact_id")
                    identity = (
                        str(fact_id)
                        if isinstance(fact_id, str) and fact_id
                        else _canonical_json(fact)
                    )
                    if identity in seen_optional:
                        continue
                    seen_optional.add(identity)
                    optional_facts.append(fact)
                event_id = str(raw_event.get("event_id", "$event"))
                utterance_ids = {
                    str(fact["args"][1])
                    for fact in [*facts, *optional_facts]
                    if fact.get("predicate") == "event"
                    and isinstance(fact.get("args"), list)
                    and len(fact["args"]) >= 2
                }
                events.append(
                    _normalise_event(
                        event_id,
                        facts,
                        optional_facts,
                        participant_aliases=participant_aliases,
                        utterance_ids=utterance_ids,
                        case_id=case_id,
                    )
                )
        events.sort(key=_canonical_json)
        missing = utterance.get("missing")
        result.append(
            {
                "utterance_index": index,
                "relation_presence": utterance.get("relation_presence"),
                "events": events,
                "missing": sorted(str(item) for item in missing) if isinstance(missing, list) else [],
            }
        )
    return result


def _expected_normalised_structure(gold: dict[str, Any]) -> list[dict[str, Any]]:
    structure = gold.get("expected_event_structure")
    utterances = structure.get("utterances") if isinstance(structure, dict) else None
    if not isinstance(utterances, list):
        return []
    return _normalised_structure(
        [utterance for utterance in utterances if isinstance(utterance, dict)],
        gold=gold,
    )


def _reclassify_optional_semantic_matches(
    structure: list[dict[str, Any]],
    gold: dict[str, Any],
) -> list[dict[str, Any]]:
    """Move unlabelled predictions matching optional gold out of event skeletons."""

    expected = _expected_normalised_structure(gold)
    required_gold = _structure_fact_counter(expected)
    optional_remaining = _structure_optional_fact_counter(expected)
    if not optional_remaining:
        return structure
    for utterance in structure:
        for event in utterance.get("events", []):
            required_facts: list[str] = []
            optional_facts = list(event.get("optional_facts", []))
            for key in event.get("facts", []):
                move_count = 0
                if key not in required_gold and optional_remaining[key] > 0:
                    move_count = min(1, optional_remaining[key])
                    optional_remaining[key] -= move_count
                if move_count:
                    optional_facts.extend([key] * move_count)
                else:
                    required_facts.append(key)
            event["facts"] = sorted(required_facts)
            event["optional_facts"] = sorted(optional_facts)
            event["key_fields"] = {
                predicate: [
                    key
                    for key in event["facts"]
                    if json.loads(key)[0] == predicate
                ]
                for predicate in KEY_EVENT_PREDICATES
            }
    return structure


def _actual_normalised_structure(
    trace: dict[str, Any],
    gold: dict[str, Any],
    *,
    reclassify_optional_matches: bool = False,
) -> tuple[list[dict[str, Any]], bool]:
    direct = trace.get("event_structure")
    if isinstance(direct, dict):
        utterances = direct.get("utterances")
        structure = _normalised_structure(
            [utterance for utterance in utterances or [] if isinstance(utterance, dict)],
            gold=gold,
        )
        if reclassify_optional_matches:
            structure = _reclassify_optional_semantic_matches(structure, gold)
        return structure, True

    decompositions = trace.get("decompositions")
    if not isinstance(decompositions, list):
        return [], False
    decomposition_by_id = {
        str(item.get("decomposition_id")): index
        for index, item in enumerate(decompositions)
        if isinstance(item, dict)
    }
    utterance_order = {
        str(item.get("utterance_id")): index
        for index, item in enumerate(decompositions)
        if isinstance(item, dict)
    }
    facts = _trace_facts_for_evaluation(trace, gold)
    event_to_index: dict[str, int] = {}
    event_to_utterance: dict[str, str] = {}
    for fact in facts:
        if fact.get("predicate") != "event":
            continue
        args = fact.get("args")
        if not isinstance(args, list) or len(args) < 2:
            continue
        event_id = str(args[0])
        event_to_utterance[event_id] = str(args[1])
        decomposition_index = decomposition_by_id.get(str(fact.get("decomposition_id")))
        utterance_index = utterance_order.get(str(args[1]))
        index = decomposition_index if decomposition_index is not None else utterance_index
        if index is not None:
            event_to_index[event_id] = index

    condition_to_event: dict[str, str] = {}
    for fact in facts:
        if fact.get("predicate") != "condition":
            continue
        args = fact.get("args")
        if isinstance(args, list) and len(args) >= 2:
            condition_to_event[str(args[1])] = str(args[0])

    grouped: dict[tuple[int, str], list[dict[str, Any]]] = {}
    for fact in facts:
        predicate = fact.get("predicate")
        if predicate == "utterance":
            continue
        args = fact.get("args")
        if not isinstance(args, list) or not args:
            continue
        event_id = str(args[0])
        if predicate == "consequence":
            event_id = condition_to_event.get(event_id, event_id)
        index = decomposition_by_id.get(str(fact.get("decomposition_id")))
        if index is None:
            index = event_to_index.get(event_id)
        if index is None:
            utterance_id = event_to_utterance.get(event_id)
            index = utterance_order.get(utterance_id)
        if index is None:
            continue
        grouped.setdefault((index, event_id), []).append(fact)

    participant_aliases = _participant_aliases(gold)
    case_id = str(gold.get("case_id"))
    result = []
    for index, decomposition in enumerate(decompositions):
        if not isinstance(decomposition, dict):
            continue
        events = []
        for (event_index, event_id), event_facts in grouped.items():
            if event_index != index:
                continue
            required_event_facts = [
                fact
                for fact in event_facts
                if fact.get("requirement") != "optional"
            ]
            optional_event_facts = [
                fact
                for fact in event_facts
                if fact.get("requirement") == "optional"
            ]
            utterance_ids = {
                event_to_utterance[event_id]
            } if event_id in event_to_utterance else set()
            events.append(
                _normalise_event(
                    event_id,
                    required_event_facts,
                    optional_event_facts,
                    participant_aliases=participant_aliases,
                    utterance_ids=utterance_ids,
                    case_id=case_id,
                )
            )
        events.sort(key=_canonical_json)
        unknown = decomposition.get("unknown")
        result.append(
            {
                "utterance_index": index,
                "relation_presence": decomposition.get("relation_presence"),
                "events": events,
                "missing": sorted(str(item) for item in unknown) if isinstance(unknown, list) else [],
            }
        )
    missing_supported = all(isinstance(item.get("unknown"), list) for item in decompositions)
    if reclassify_optional_matches:
        result = _reclassify_optional_semantic_matches(result, gold)
    if gold.get("expected_signal") == "unknown":
        unknown_core = {"event", "actor", "target", "public_scope"}
        gold_required = _flat_fact_counter(
            gold.get("expected_model_facts", []),
            gold,
        )
        gold_optional, _ = _expected_optional_fact_list(gold)
        gold_optional_counter = _flat_fact_counter(
            gold_optional,
            gold,
            context_facts=gold.get("expected_model_facts", []),
        )
        for utterance in result:
            for event in utterance.get("events", []):
                if not isinstance(event, dict):
                    continue
                required = [
                    fact
                    for fact in event.get("facts", [])
                    if (
                        str(fact).split("(", 1)[0] in unknown_core
                        or gold_required.get(str(fact), 0) > 0
                        or gold_optional_counter.get(str(fact), 0) > 0
                    )
                ]
                optional = [
                    fact
                    for fact in event.get("facts", [])
                    if (
                        str(fact).split("(", 1)[0] not in unknown_core
                        and gold_required.get(str(fact), 0) <= 0
                        and gold_optional_counter.get(str(fact), 0) <= 0
                    )
                ]
                event["facts"] = required
                event["optional_facts"] = sorted(
                    {*event.get("optional_facts", []), *optional}
                )
    return result, missing_supported


def _structure_fact_counter(
    structure: list[dict[str, Any]],
) -> Counter[str]:
    counter: Counter[str] = Counter()
    for utterance in structure:
        for event in utterance.get("events", []):
            counter.update(event.get("facts", []))
    return counter


def _structure_optional_fact_counter(structure: list[dict[str, Any]]) -> Counter[str]:
    counter: Counter[str] = Counter()
    for utterance in structure:
        for event in utterance.get("events", []):
            counter.update(event.get("optional_facts", []))
    return counter


def _event_identity(event: dict[str, Any]) -> str:
    skeleton_predicates = {"event", "actor", "target", "condition", "consequence"}
    skeleton = [
        key
        for key in event.get("facts", [])
        if json.loads(key)[0] in skeleton_predicates
    ]
    return _canonical_json(skeleton)


def _event_counter(structure: list[dict[str, Any]]) -> Counter[str]:
    return Counter(
        _canonical_json(
            {
                "utterance_index": utterance["utterance_index"],
                "event": _event_identity(event),
            }
        )
        for utterance in structure
        for event in utterance.get("events", [])
    )


def _flat_fact_counter(
    facts: Any,
    gold: dict[str, Any],
    *,
    context_facts: list[dict[str, Any]] | None = None,
) -> Counter[str]:
    if not isinstance(facts, list):
        return Counter()
    normalisation_facts = [*facts, *(context_facts or [])]
    event_ids = {
        str(fact["args"][0])
        for fact in normalisation_facts
        if isinstance(fact, dict)
        and fact.get("predicate") == "event"
        and isinstance(fact.get("args"), list)
        and bool(fact["args"])
    }
    utterance_ids = {
        str(fact["args"][1])
        for fact in normalisation_facts
        if isinstance(fact, dict)
        and fact.get("predicate") == "event"
        and isinstance(fact.get("args"), list)
        and len(fact["args"]) >= 2
    }
    condition_ids = {
        str(fact["args"][1])
        for fact in normalisation_facts
        if isinstance(fact, dict)
        and fact.get("predicate") == "condition"
        and isinstance(fact.get("args"), list)
        and len(fact["args"]) >= 2
    }
    participant_aliases = _participant_aliases(gold)
    condition_aliases = {
        condition_id: f"$condition:{index}"
        for index, condition_id in enumerate(sorted(condition_ids), 1)
    }
    return Counter(
        _normalise_fact_key(
            fact,
            participant_aliases=participant_aliases,
            event_ids=event_ids,
            condition_aliases=condition_aliases,
            utterance_ids=utterance_ids,
            case_id=str(gold.get("case_id")),
        )
        for fact in facts
        if isinstance(fact, dict) and fact.get("predicate") != "utterance"
    )


def _predicate_metrics(
    case_counters: Iterable[tuple[Counter[str], Counter[str]]],
) -> tuple[dict[str, Any], dict[str, float | None]]:
    """Compute predicate metrics without allowing matches across cases."""

    totals: dict[str, Counter[str]] = {}
    for expected, predicted in case_counters:
        predicates = {
            str(json.loads(key)[0]) for key in (*expected.keys(), *predicted.keys())
        }
        for predicate in predicates:
            expected_case = Counter(
                {
                    key: count
                    for key, count in expected.items()
                    if json.loads(key)[0] == predicate
                }
            )
            predicted_case = Counter(
                {
                    key: count
                    for key, count in predicted.items()
                    if json.loads(key)[0] == predicate
                }
            )
            case_tp = sum(
                min(count, predicted_case.get(key, 0))
                for key, count in expected_case.items()
            )
            ledger = totals.setdefault(predicate, Counter())
            ledger["support"] += sum(expected_case.values())
            ledger["predicted"] += sum(predicted_case.values())
            ledger["true_positive"] += case_tp
            ledger["false_positive"] += sum(predicted_case.values()) - case_tp
            ledger["false_negative"] += sum(expected_case.values()) - case_tp

    per_predicate: dict[str, Any] = {}
    for predicate in sorted(totals):
        ledger = totals[predicate]
        per_predicate[predicate] = {
            **_set_metrics(
                ledger["true_positive"],
                ledger["false_positive"],
                ledger["false_negative"],
            ),
            "support": ledger["support"],
            "predicted": ledger["predicted"],
        }

    supported = [item for item in per_predicate.values() if item["support"]]
    macro = {
        "precision": (
            round(sum(item["precision"] for item in supported) / len(supported), 6)
            if supported
            else None
        ),
        "recall": (
            round(sum(item["recall"] for item in supported) / len(supported), 6)
            if supported
            else None
        ),
        "f1": (
            round(sum(item["f1"] for item in supported) / len(supported), 6)
            if supported
            else None
        ),
        "macro_denominator": len(supported),
    }
    return per_predicate, macro


def _match_counter(
    predicted: Counter[str],
    gold: Counter[str],
) -> tuple[Counter[str], Counter[str], Counter[str]]:
    """Return matched counts and the unmatched tails of both counters."""

    matched: Counter[str] = Counter()
    remaining_predicted = Counter(predicted)
    remaining_gold = Counter(gold)
    for key in set(predicted) & set(gold):
        count = min(predicted[key], gold[key])
        if count:
            matched[key] = count
            remaining_predicted[key] -= count
            remaining_gold[key] -= count
    return matched, remaining_predicted, remaining_gold


def _macro_metrics(per_predicate: dict[str, Any]) -> dict[str, float | int | None]:
    supported = [item for item in per_predicate.values() if item["support"]]
    if not supported:
        return {
            "precision": None,
            "recall": None,
            "f1": None,
            "macro_denominator": 0,
        }
    return {
        "precision": round(
            sum(item["precision"] for item in supported) / len(supported), 6
        ),
        "recall": round(sum(item["recall"] for item in supported) / len(supported), 6),
        "f1": round(sum(item["f1"] for item in supported) / len(supported), 6),
        "macro_denominator": len(supported),
    }


def _fact_layer_metrics(
    case_facts: Iterable[
        tuple[Counter[str], Counter[str], Counter[str], Counter[str]]
    ],
    *,
    global_required_predicates: set[str] | None = None,
) -> dict[str, Any]:
    """Reconcile required, optional and combined prediction scopes.

    Required-scope predictions that match optional gold are deliberately not
    required hits or required false positives. Unmatched optional-scope facts and
    unmatched required-scope predicates outside the required-core universe are
    also excluded from the required precision denominator. Every prediction
    still participates in combined scoring, and every unmatched prediction
    remains visible in optional precision and combined precision.
    """

    global_required = set(global_required_predicates or ())
    by_predicate: dict[str, Counter[str]] = {}
    for required, optional, predicted_required, predicted_optional in case_facts:
        predicates = {
            str(json.loads(key)[0])
            for key in (
                *required.keys(),
                *optional.keys(),
                *predicted_required.keys(),
                *predicted_optional.keys(),
            )
        }
        required_predicates_case = {
            str(json.loads(key)[0]) for key in required if required[key]
        }
        required_universe = required_predicates_case | global_required
        for predicate in predicates:
            required_gold = Counter(
                {
                    key: count
                    for key, count in required.items()
                    if json.loads(key)[0] == predicate
                }
            )
            optional_gold = Counter(
                {
                    key: count
                    for key, count in optional.items()
                    if json.loads(key)[0] == predicate
                }
            )
            required_predicted = Counter(
                {
                    key: count
                    for key, count in predicted_required.items()
                    if json.loads(key)[0] == predicate
                }
            )
            optional_predicted = Counter(
                {
                    key: count
                    for key, count in predicted_optional.items()
                    if json.loads(key)[0] == predicate
                }
            )

            required_from_required, remaining_required, remaining_gold = (
                _match_counter(required_predicted, required_gold)
            )
            required_from_optional, remaining_optional, remaining_gold = (
                _match_counter(optional_predicted, remaining_gold)
            )
            optional_from_required, remaining_required, remaining_optional_gold = (
                _match_counter(remaining_required, optional_gold)
            )
            optional_from_optional, remaining_optional, _ = _match_counter(
                remaining_optional,
                remaining_optional_gold,
            )

            required_core_tp = sum(required_from_required.values())
            unmatched_required_scope = sum(remaining_required.values())
            unmatched_optional_scope = sum(remaining_optional.values())
            required_core_fp = (
                unmatched_required_scope
                if predicate in required_universe
                else 0
            )
            optional_tp = sum(optional_from_required.values()) + sum(
                optional_from_optional.values()
            )
            unmatched = unmatched_required_scope + unmatched_optional_scope
            combined_tp = (
                required_core_tp
                + sum(required_from_optional.values())
                + optional_tp
            )

            ledger = by_predicate.setdefault(predicate, Counter())
            ledger["required_support"] += sum(required_gold.values())
            ledger["optional_support"] += sum(optional_gold.values())
            ledger["predicted_required_scope"] += sum(
                required_predicted.values()
            )
            ledger["predicted_optional_scope"] += sum(
                optional_predicted.values()
            )
            ledger["required_matched_required_scope"] += required_core_tp
            ledger["required_matched_optional_scope"] += sum(
                required_from_optional.values()
            )
            ledger["optional_matched_required_scope"] += sum(
                optional_from_required.values()
            )
            ledger["optional_matched_optional_scope"] += sum(
                optional_from_optional.values()
            )
            ledger["required_core_tp"] += required_core_tp
            ledger["required_core_fp"] += required_core_fp
            ledger["required_scope_excluded_unmatched"] += (
                unmatched_required_scope - required_core_fp
            )
            ledger["unmatched_predicted"] += unmatched
            ledger["combined_tp"] += combined_tp
            ledger["optional_tp"] += optional_tp

    per_predicate: dict[str, dict[str, Any]] = {}
    required_per: dict[str, Any] = {}
    optional_per: dict[str, Any] = {}
    for predicate in sorted(by_predicate):
        ledger = by_predicate[predicate]
        required_support = ledger["required_support"]
        optional_support = ledger["optional_support"]
        combined_support = required_support + optional_support
        predicted_required = ledger["predicted_required_scope"]
        predicted_optional = ledger["predicted_optional_scope"]
        predicted = predicted_required + predicted_optional
        required_core_tp = ledger["required_core_tp"]
        required_core_fp = ledger["required_core_fp"]
        optional_tp = ledger["optional_tp"]
        unmatched = ledger["unmatched_predicted"]
        combined_tp = ledger["combined_tp"]

        per_predicate[predicate] = {
            **_set_metrics(
                combined_tp,
                unmatched,
                combined_support - combined_tp,
            ),
            "support": combined_support,
            "required_support": required_support,
            "optional_support": optional_support,
            "predicted": predicted,
            "predicted_required_scope": predicted_required,
            "predicted_optional_scope": predicted_optional,
        }
        required_per[predicate] = {
            **_set_metrics(
                required_core_tp,
                required_core_fp,
                required_support - required_core_tp,
            ),
            "support": required_support,
            "predicted": required_core_tp + required_core_fp,
        }
        optional_per[predicate] = {
            **_set_metrics(
                optional_tp,
                unmatched,
                optional_support - optional_tp,
            ),
            "support": optional_support,
            "predicted": optional_tp + unmatched,
        }

    totals: Counter[str] = Counter()
    for ledger in by_predicate.values():
        totals.update(ledger)
    required_support = totals["required_support"]
    optional_support = totals["optional_support"]
    combined_support = required_support + optional_support
    predicted_required = totals["predicted_required_scope"]
    predicted_optional = totals["predicted_optional_scope"]
    predicted_total = predicted_required + predicted_optional
    required_core_tp = totals["required_core_tp"]
    required_core_fp = totals["required_core_fp"]
    optional_tp = totals["optional_tp"]
    unmatched = totals["unmatched_predicted"]
    combined_tp = totals["combined_tp"]

    combined = {
        **_set_metrics(
            combined_tp,
            unmatched,
            combined_support - combined_tp,
        ),
        "support": combined_support,
        "required_support": required_support,
        "optional_support": optional_support,
        "predicted": predicted_total,
    }
    required_core = {
        **_set_metrics(
            required_core_tp,
            required_core_fp,
            required_support - required_core_tp,
        ),
        "support": required_support,
        "predicted": required_core_tp + required_core_fp,
    }
    optional = {
        **_set_metrics(
            optional_tp,
            unmatched,
            optional_support - optional_tp,
        ),
        "support": optional_support,
        "predicted": optional_tp + unmatched,
    }

    combined_tp_ledger = sum(
        item["true_positive"] for item in per_predicate.values()
    )
    combined_fp_ledger = sum(
        item["false_positive"] for item in per_predicate.values()
    )
    combined_fn_ledger = sum(
        item["false_negative"] for item in per_predicate.values()
    )
    required_tp_ledger = sum(
        item["true_positive"] for item in required_per.values()
    )
    required_fp_ledger = sum(
        item["false_positive"] for item in required_per.values()
    )
    required_fn_ledger = sum(
        item["false_negative"] for item in required_per.values()
    )
    optional_tp_ledger = sum(
        item["true_positive"] for item in optional_per.values()
    )
    optional_fp_ledger = sum(
        item["false_positive"] for item in optional_per.values()
    )
    optional_fn_ledger = sum(
        item["false_negative"] for item in optional_per.values()
    )
    combined_support_ledger = sum(
        item["support"] for item in per_predicate.values()
    )
    combined_predicted_ledger = sum(
        item["predicted"] for item in per_predicate.values()
    )
    required_support_ledger = sum(
        item["support"] for item in required_per.values()
    )
    required_predicted_ledger = sum(
        item["predicted"] for item in required_per.values()
    )
    optional_support_ledger = sum(
        item["support"] for item in optional_per.values()
    )
    optional_predicted_ledger = sum(
        item["predicted"] for item in optional_per.values()
    )
    matched_total = (
        totals["required_matched_required_scope"]
        + totals["required_matched_optional_scope"]
        + totals["optional_matched_required_scope"]
        + totals["optional_matched_optional_scope"]
    )
    balanced = all(
        (
            combined_tp_ledger == combined_tp,
            combined_fp_ledger == unmatched,
            combined_fn_ledger == combined_support - combined_tp,
            required_tp_ledger == required_core_tp,
            required_fp_ledger == required_core_fp,
            required_fn_ledger == required_support - required_core_tp,
            optional_tp_ledger == optional_tp,
            optional_fp_ledger == unmatched,
            optional_fn_ledger == optional_support - optional_tp,
            combined_support_ledger == combined_support,
            combined_predicted_ledger == predicted_total,
            required_support_ledger == required_support,
            required_predicted_ledger == required_core_tp + required_core_fp,
            optional_support_ledger == optional_support,
            optional_predicted_ledger == optional_tp + unmatched,
            predicted_required + predicted_optional == predicted_total,
            matched_total + unmatched == predicted_total,
            combined_tp == matched_total,
            required_core_tp + required_support - required_core_tp
            == required_support,
            optional_tp + optional_support - optional_tp == optional_support,
        )
    )
    assert balanced, "fact layer ledger does not reconcile"

    return {
        "combined": combined,
        "required_core": required_core,
        "optional": optional,
        "per_predicate": per_predicate,
        "required_per_predicate": required_per,
        "optional_per_predicate": optional_per,
        "combined_macro": _macro_metrics(per_predicate),
        "required_core_macro": _macro_metrics(required_per),
        "optional_macro": _macro_metrics(optional_per),
        "ledger": {
            "balanced": balanced,
            "predicted_total": predicted_total,
            "predicted_required_scope": predicted_required,
            "predicted_optional_scope": predicted_optional,
            "required_support": required_support,
            "optional_support": optional_support,
            "required_matched_required_scope": totals[
                "required_matched_required_scope"
            ],
            "required_matched_optional_scope": totals[
                "required_matched_optional_scope"
            ],
            "optional_matched_required_scope": totals[
                "optional_matched_required_scope"
            ],
            "optional_matched_optional_scope": totals[
                "optional_matched_optional_scope"
            ],
            "required_scope_matched_required": totals[
                "required_matched_required_scope"
            ],
            "required_scope_matched_optional": totals[
                "optional_matched_required_scope"
            ],
            "optional_scope_matched_required": totals[
                "required_matched_optional_scope"
            ],
            "optional_scope_matched_optional": totals[
                "optional_matched_optional_scope"
            ],
            "required_core_tp": required_core_tp,
            "required_core_fp": required_core_fp,
            "required_matched": required_core_tp,
            "optional_matched": optional_tp,
            "required_scope_excluded_unmatched": totals[
                "required_scope_excluded_unmatched"
            ],
            "unmatched_predicted": unmatched,
            "required_unmatched": required_support - required_core_tp,
            "optional_unmatched": optional_support - optional_tp,
            "combined_true_positive": combined_tp,
            "combined_false_positive": unmatched,
            "combined_false_negative": combined_support - combined_tp,
            "optional_true_positive": optional_tp,
            "optional_false_positive": unmatched,
            "optional_false_negative": optional_support - optional_tp,
            "required_predicted": required_core_tp + required_core_fp,
            "optional_predicted": optional_tp + unmatched,
        },
    }



def _expected_event_structure_metrics(
    gold_rows: list[dict[str, Any]],
    traces_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Score event sets per case before aggregating micro and case macro."""

    unsupported_case_ids: list[str] = []
    actual_missing_case_ids: list[str] = []
    missing_trace_case_ids: list[str] = []
    prediction_failure_case_ids: list[str] = []
    supported_cases = 0
    scored_cases = 0
    exact_cases = 0
    denominator_utterances = 0
    denominator_events = 0
    expected_fact_total = 0
    predicted_fact_total = 0
    global_required_predicates = {
        fact_key
        for gold in gold_rows
        for utterance in _expected_normalised_structure(gold)
        for event in utterance.get("events", [])
        for fact_key in event.get("facts", [])
    }
    global_required_predicate_names = {
        str(json.loads(fact_key)[0]) for fact_key in global_required_predicates
    }
    event_fact_case_layers: list[
        tuple[Counter[str], Counter[str], Counter[str], Counter[str]]
    ] = []
    missing_field_total = 0
    missing_field_supported_cases = 0
    missing_field_hits = 0
    relation_pairs: list[tuple[Any, Any]] = []
    event_tp = event_fp = event_fn = 0
    key_field_totals: dict[str, Counter[str]] = {
        predicate: Counter() for predicate in KEY_EVENT_PREDICATES
    }
    case_precision_values: list[float] = []
    case_recall_values: list[float] = []
    case_f1_values: list[float] = []
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        structure = gold.get("expected_event_structure", _MISSING)
        if structure is _MISSING or not isinstance(structure, dict):
            unsupported_case_ids.append(case_id)
            continue
        supported_cases += 1
        trace = traces_by_id.get(case_id)
        if trace is None:
            missing_trace_case_ids.append(case_id)
            prediction_failure_case_ids.append(case_id)
            continue
        if "decompositions" not in trace and "event_structure" not in trace:
            actual_missing_case_ids.append(case_id)
            prediction_failure_case_ids.append(case_id)
            continue
        if "event_structure" not in trace and not isinstance(trace.get("facts"), list):
            actual_missing_case_ids.append(case_id)
            prediction_failure_case_ids.append(case_id)
            continue

        expected_signature = _expected_normalised_structure(gold)
        actual_signature, actual_missing_supported = _actual_normalised_structure(
            trace,
            gold,
            reclassify_optional_matches=True,
        )
        scored_cases += 1
        expected_missing = [
            missing
            for utterance in expected_signature
            for missing in utterance.get("missing", [])
        ]
        expected_case_events = [
            event
            for utterance in expected_signature
            for event in utterance.get("events", [])
        ]
        denominator_utterances += len(expected_signature)
        denominator_events += len(expected_case_events)
        missing_field_total += len(expected_missing)
        if actual_missing_supported:
            missing_field_supported_cases += 1

        expected_case_event_counter = _event_counter(expected_signature)
        actual_case_event_counter = _event_counter(actual_signature)
        case_tp = sum(
            min(expected_case_event_counter[key], actual_case_event_counter[key])
            for key in expected_case_event_counter
        )
        case_fp = sum(actual_case_event_counter.values()) - case_tp
        case_fn = sum(expected_case_event_counter.values()) - case_tp
        event_tp += case_tp
        event_fp += case_fp
        event_fn += case_fn
        case_metrics = _set_metrics(case_tp, case_fp, case_fn)
        case_precision_values.append(case_metrics["precision"])
        case_recall_values.append(case_metrics["recall"])
        case_f1_values.append(case_metrics["f1"])

        expected_key_fields_case = {
            predicate: Counter() for predicate in KEY_EVENT_PREDICATES
        }
        predicted_key_fields_case = {
            predicate: Counter() for predicate in KEY_EVENT_PREDICATES
        }
        for utterance in expected_signature:
            for event in utterance.get("events", []):
                for predicate in KEY_EVENT_PREDICATES:
                    expected_key_fields_case[predicate].update(
                        event["key_fields"][predicate]
                    )
        for utterance in actual_signature:
            for event in utterance.get("events", []):
                for predicate in KEY_EVENT_PREDICATES:
                    predicted_key_fields_case[predicate].update(
                        event["key_fields"][predicate]
                    )
        for predicate in KEY_EVENT_PREDICATES:
            expected_field = expected_key_fields_case[predicate]
            predicted_field = predicted_key_fields_case[predicate]
            field_tp = sum(
                min(count, predicted_field.get(key, 0))
                for key, count in expected_field.items()
            )
            totals = key_field_totals[predicate]
            totals["support"] += sum(expected_field.values())
            totals["predicted"] += sum(predicted_field.values())
            totals["true_positive"] += field_tp
            totals["false_positive"] += sum(predicted_field.values()) - field_tp
            totals["false_negative"] += sum(expected_field.values()) - field_tp

        expected_facts = _structure_fact_counter(expected_signature)
        expected_optional_facts = _structure_optional_fact_counter(expected_signature)
        actual_required_facts = _structure_fact_counter(actual_signature)
        actual_optional_facts = _structure_optional_fact_counter(actual_signature)
        actual_facts = actual_required_facts + actual_optional_facts
        event_fact_case_layers.append(
            (
                expected_facts,
                expected_optional_facts,
                actual_required_facts,
                actual_optional_facts,
            )
        )
        expected_fact_total += sum(expected_facts.values())
        predicted_fact_total += sum(actual_facts.values())
        semantic_expected = [
            {
                "relation_presence": utterance["relation_presence"],
                "events": sorted(_event_identity(event) for event in utterance["events"]),
            }
            for utterance in expected_signature
        ]
        semantic_actual = [
            {
                "relation_presence": utterance["relation_presence"],
                "events": sorted(_event_identity(event) for event in utterance["events"]),
            }
            for utterance in actual_signature
        ]
        exact_cases += int(semantic_expected == semantic_actual)

        if actual_missing_supported:
            actual_missing = sorted(
                missing
                for utterance in actual_signature
                for missing in utterance.get("missing", [])
            )
            expected_missing_counter = Counter(expected_missing)
            actual_missing_counter = Counter(actual_missing)
            missing_field_hits += sum(
                min(expected_missing_counter[item], actual_missing_counter[item])
                for item in expected_missing_counter
            )

        utterance_count = max(len(expected_signature), len(actual_signature))
        for index in range(utterance_count):
            expected_rp = (
                expected_signature[index].get("relation_presence")
                if index < len(expected_signature)
                else None
            )
            actual_rp = (
                actual_signature[index].get("relation_presence")
                if index < len(actual_signature)
                else PREDICTION_FAILURE
            )
            relation_pairs.append((expected_rp, actual_rp))

    micro_metrics = _set_metrics(event_tp, event_fp, event_fn)
    case_macro_precision = (
        sum(case_precision_values) / len(case_precision_values)
        if case_precision_values
        else None
    )
    case_macro_recall = (
        sum(case_recall_values) / len(case_recall_values)
        if case_recall_values
        else None
    )
    case_macro_f1 = sum(case_f1_values) / len(case_f1_values) if case_f1_values else None
    event_fact_layers = _fact_layer_metrics(
        event_fact_case_layers,
        global_required_predicates=global_required_predicate_names,
    )

    key_field_metrics: dict[str, Any] = {}
    for predicate in KEY_EVENT_PREDICATES:
        totals = key_field_totals[predicate]
        key_field_metrics[predicate] = _set_metrics(
            totals["true_positive"],
            totals["false_positive"],
            totals["false_negative"],
        )
    key_macro_precision = sum(
        item["precision"] for item in key_field_metrics.values()
    ) / len(KEY_EVENT_PREDICATES)
    key_macro_recall = sum(
        item["recall"] for item in key_field_metrics.values()
    ) / len(KEY_EVENT_PREDICATES)
    key_macro_f1 = sum(item["f1"] for item in key_field_metrics.values()) / len(
        KEY_EVENT_PREDICATES
    )
    metrics: dict[str, Any] = {}
    status = _metric_status(
        planned_cases=len(gold_rows),
        supported_cases=supported_cases,
        unsupported_cases=len(unsupported_case_ids),
        actual_field_missing_cases=len(actual_missing_case_ids),
        missing_trace_cases=len(missing_trace_case_ids),
    )
    if missing_field_total and not missing_field_supported_cases and status == "measured":
        status = "partial"
    event_required = event_fact_layers["required_core"]
    event_optional = event_fact_layers["optional"]
    event_combined = event_fact_layers["combined"]
    required_layer_status = (
        "unsupported"
        if event_required["support"] == 0
        else status
    )
    optional_layer_status = (
        "unsupported"
        if event_optional["support"] == 0
        else status
    )
    combined_layer_status = "unsupported" if event_combined["support"] == 0 else status
    metrics.update(
        {
            **micro_metrics,
            "status": status,
            "planned_cases": len(gold_rows),
            "supported_cases": supported_cases,
            "scored_cases": scored_cases,
            "denominator_cases": scored_cases,
            "denominator_utterances": denominator_utterances,
            "denominator_events": denominator_events,
            "denominator": denominator_utterances,
            "denominator_event_facts": expected_fact_total,
            "expected_event_facts": expected_fact_total,
            "predicted_event_facts": predicted_fact_total,
            "required_event_fact_support": event_required["support"],
            "optional_event_fact_support": event_optional["support"],
            "combined_event_fact_support": event_combined["support"],
            "event_skeleton_scope": "required_facts_only",
            "required_event": {
                "micro": dict(micro_metrics),
                "macro": {
                    "precision": round(case_macro_precision, 6)
                    if case_macro_precision is not None
                    else None,
                    "recall": round(case_macro_recall, 6)
                    if case_macro_recall is not None
                    else None,
                    "f1": round(case_macro_f1, 6)
                    if case_macro_f1 is not None
                    else None,
                    "denominator_cases": len(case_f1_values),
                },
                "exact_case_matches": exact_cases,
                "exact_match_rate": _ratio(exact_cases, scored_cases),
            },
            "fact_layers": {
                "required_core": {
                    **event_required,
                    "status": required_layer_status,
                    "macro": event_fact_layers["required_core_macro"],
                    "per_predicate": event_fact_layers["required_per_predicate"],
                },
                "optional": {
                    **event_optional,
                    "status": optional_layer_status,
                    "macro": event_fact_layers["optional_macro"],
                    "per_predicate": event_fact_layers["optional_per_predicate"],
                },
                "combined": {
                    **event_combined,
                    "status": combined_layer_status,
                    "macro": event_fact_layers["combined_macro"],
                    "per_predicate": event_fact_layers["per_predicate"],
                },
                "ledger": event_fact_layers["ledger"],
            },
            "micro": {
                **micro_metrics,
                "denominator_cases": scored_cases,
            },
            "macro": {
                "precision": round(case_macro_precision, 6)
                if case_macro_precision is not None
                else None,
                "recall": round(case_macro_recall, 6)
                if case_macro_recall is not None
                else None,
                "f1": round(case_macro_f1, 6) if case_macro_f1 is not None else None,
                "denominator_cases": len(case_f1_values),
            },
            "key_fields": {
                "precision": round(key_macro_precision, 6),
                "recall": round(key_macro_recall, 6),
                "f1": round(key_macro_f1, 6),
                "macro_denominator": len(KEY_EVENT_PREDICATES),
                "per_field": key_field_metrics,
            },
            "micro_precision": micro_metrics["precision"],
            "micro_recall": micro_metrics["recall"],
            "micro_f1": micro_metrics["f1"],
            "score_aliases": {
                "precision": "micro_precision",
                "recall": "micro_recall",
                "f1": "micro_f1",
                "macro_f1": "macro.f1",
            },
            "macro_f1": round(case_macro_f1, 6) if case_macro_f1 is not None else None,
            "key_field_macro_f1": round(key_macro_f1, 6),
            "key_field_recall": round(key_macro_recall, 6),
            "exact_case_matches": exact_cases,
            "exact_match_rate": _ratio(exact_cases, scored_cases),
            "exact_case_match_rate": _ratio(exact_cases, scored_cases),
            "utterance_relation_presence": _classification_metrics(
                relation_pairs,
                labels=RELATION_PRESENCE_LABELS,
            ),
            "missing_predicates": {
                "status": "unsupported" if missing_field_total and not missing_field_supported_cases else "measured",
                "denominator_missing_fields": missing_field_total,
                "true_positive": missing_field_hits,
                "recall": _ratio(missing_field_hits, missing_field_total),
                "supported_cases": missing_field_supported_cases,
                "reason": (
                    "trace does not expose predicted missing predicates"
                    if missing_field_total and not missing_field_supported_cases
                    else None
                ),
            },
            "unsupported_cases": len(unsupported_case_ids),
            "unsupported_case_ids": unsupported_case_ids,
            "actual_field_missing_cases": len(actual_missing_case_ids),
            "actual_field_missing_case_ids": actual_missing_case_ids,
            "missing_trace_cases": len(missing_trace_case_ids),
            "missing_trace_case_ids": missing_trace_case_ids,
            "prediction_failure_cases": len(prediction_failure_case_ids),
            "prediction_failure_case_ids": prediction_failure_case_ids,
        }
    )
    return metrics


def _span_interval(
    span: Any,
    source_text: str | None = None,
) -> tuple[int, int] | None:
    if not isinstance(span, dict) or not {"start", "end"} <= set(span):
        return None
    try:
        start = int(span["start"])
        end = int(span["end"])
    except (TypeError, ValueError):
        return None
    if source_text is not None:
        if start < 0 or end < start or start > len(source_text) or end > len(source_text):
            return None
        end = _evidence_span_end(source_text, end)
    return start, end


def _span_key(span: Any, source_text: str | None = None) -> str | None:
    interval = _span_interval(span, source_text)
    if interval is None:
        return None
    start, end = interval
    if source_text is not None:
        text_sha256 = sha256_text(source_text[start:end])
        return _canonical_json(
            {"start": start, "end": end, "text_sha256": text_sha256}
        )
    text_sha256 = span.get("text_sha256")
    if not isinstance(text_sha256, str):
        text = span.get("text")
        if not isinstance(text, str):
            return None
        text_sha256 = sha256_text(text)
    return _canonical_json(
        {"start": start, "end": end, "text_sha256": text_sha256}
    )


def _evidence_span_end(text: str, end: int) -> int:
    while end < len(text) and text[end] in "。！？!?；;":
        end += 1
    return end


def _evidence_span_ids(trace: dict[str, Any]) -> list[str] | None:
    signal = trace.get("pol2_signal")
    if isinstance(signal, dict) and isinstance(signal.get("evidence_span_ids"), list):
        return [str(item) for item in signal["evidence_span_ids"]]
    detail = trace.get("relation_presence_detail")
    if isinstance(detail, dict) and isinstance(detail.get("evidence_span_ids"), list):
        return [str(item) for item in detail["evidence_span_ids"]]
    return None


def _actual_evidence_spans(
    trace: dict[str, Any],
    gold: dict[str, Any],
) -> tuple[bool, list[Any]]:
    direct = trace.get("evidence_spans")
    if isinstance(direct, list):
        return True, direct
    spans = trace.get("spans")
    if isinstance(spans, list):
        span_ids = _evidence_span_ids(trace)
        if span_ids is None:
            return True, spans
        by_id = {
            str(span.get("span_id")): span
            for span in spans
            if isinstance(span, dict) and span.get("span_id") is not None
        }
        selected = [by_id[span_id] for span_id in span_ids if span_id in by_id]
        return len(selected) == len(span_ids), selected
    span_ids = _evidence_span_ids(trace)
    if span_ids is None:
        return False, []
    registry = trace.get("span_registry")
    if isinstance(registry, list):
        by_id = {
            str(span.get("span_id")): span
            for span in registry
            if isinstance(span, dict) and span.get("span_id") is not None
        }
        selected = [by_id[span_id] for span_id in span_ids if span_id in by_id]
        return len(selected) == len(span_ids), selected
    evidence = trace.get("policy_context_evidence")
    if isinstance(evidence, dict):
        span_rows = evidence.get("spans")
        if isinstance(span_rows, list):
            by_id = {
                str(span.get("span_id")): span
                for span in span_rows
                if isinstance(span, dict) and span.get("span_id") is not None
            }
            selected = [by_id[span_id] for span_id in span_ids if span_id in by_id]
            return len(selected) == len(span_ids), selected
    source_text = gold.get("text")
    if isinstance(source_text, str):
        preprocessed = preprocess_case(str(gold.get("case_id")), source_text)
        by_id = {
            span.span_id: _source_span(source_text, span)
            for span in preprocessed.spans
        }
        selected = [by_id[span_id] for span_id in span_ids if span_id in by_id]
        return len(selected) == len(span_ids), selected
    return False, []


def _source_span(source_text: str, span: Any) -> dict[str, Any]:
    end = _evidence_span_end(source_text, span.end)
    return {
        "span_id": span.span_id,
        "start": span.start,
        "end": end,
        "text_sha256": sha256_text(source_text[span.start:end]),
    }


def _merge_intervals(intervals: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for start, end in sorted(intervals):
        if end <= start:
            continue
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _covered_interval_length(
    start: int,
    end: int,
    coverage: list[tuple[int, int]],
) -> int:
    return sum(
        max(0, min(end, item_end) - max(start, item_start))
        for item_start, item_end in coverage
    )


def _evidence_span_metrics(
    gold_rows: list[dict[str, Any]],
    traces_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Score exact span sets and source coverage after interval normalisation."""

    unsupported_case_ids: list[str] = []
    actual_missing_case_ids: list[str] = []
    missing_trace_case_ids: list[str] = []
    prediction_failure_case_ids: list[str] = []
    supported_cases = 0
    actual_supported_cases = 0
    scored_cases = 0
    planned_spans = 0
    expected_total = predicted_total = tp = fp = fn = 0
    exact_cases = 0
    gold_span_overlap_hits = 0
    gold_span_full_coverage_hits = 0
    multi_span_covered_gold_spans = 0
    multi_span_cases = 0
    gold_characters = predicted_characters = covered_gold_characters = 0
    case_precision_values: list[float] = []
    case_recall_values: list[float] = []
    case_f1_values: list[float] = []
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        expected_spans = gold.get("evidence_spans", _MISSING)
        if expected_spans is _MISSING or not isinstance(expected_spans, list):
            unsupported_case_ids.append(case_id)
            continue
        supported_cases += 1
        source_text = gold.get("text") if isinstance(gold.get("text"), str) else None
        expected = Counter(
            key
            for key in (_span_key(span, source_text) for span in expected_spans)
            if key is not None
        )
        planned_spans += sum(expected.values())
        trace = traces_by_id.get(case_id)
        if trace is None:
            missing_trace_case_ids.append(case_id)
            prediction_failure_case_ids.append(case_id)
            continue

        actual_available, actual_spans = _actual_evidence_spans(trace, gold)
        if not actual_available:
            actual_missing_case_ids.append(case_id)
            prediction_failure_case_ids.append(case_id)
            continue

        actual_supported_cases += 1
        scored_cases += 1
        predicted = Counter(
            key
            for key in (_span_key(span, source_text) for span in actual_spans)
            if key is not None
        )
        case_tp = sum(min(expected[key], predicted[key]) for key in expected)
        expected_total += sum(expected.values())
        predicted_total += sum(predicted.values())
        tp += case_tp
        fp += sum(predicted.values()) - case_tp
        fn += sum(expected.values()) - case_tp
        case_metrics = _set_metrics(
            case_tp,
            sum(predicted.values()) - case_tp,
            sum(expected.values()) - case_tp,
        )
        case_precision_values.append(case_metrics["precision"])
        case_recall_values.append(case_metrics["recall"])
        case_f1_values.append(case_metrics["f1"])
        exact_cases += int(expected == predicted)

        expected_intervals = [
            interval
            for span in expected_spans
            if (interval := _span_interval(span, source_text)) is not None
        ]
        predicted_intervals = [
            interval
            for span in actual_spans
            if (interval := _span_interval(span, source_text)) is not None
        ]
        coverage = _merge_intervals(predicted_intervals)
        predicted_characters += sum(end - start for start, end in coverage)
        case_multi_span = False
        for start, end in expected_intervals:
            length = end - start
            gold_characters += length
            covered = _covered_interval_length(start, end, coverage)
            covered_gold_characters += covered
            overlapping = sum(
                int(max(start, pred_start) < min(end, pred_end))
                for pred_start, pred_end in predicted_intervals
            )
            if overlapping:
                gold_span_overlap_hits += 1
            if covered == length:
                gold_span_full_coverage_hits += 1
            if overlapping > 1:
                multi_span_covered_gold_spans += 1
                case_multi_span = True
        multi_span_cases += int(case_multi_span)
    metrics = _set_metrics(tp, fp, fn)
    macro_precision = (
        sum(case_precision_values) / len(case_precision_values)
        if case_precision_values
        else None
    )
    macro_recall = (
        sum(case_recall_values) / len(case_recall_values)
        if case_recall_values
        else None
    )
    macro_f1 = sum(case_f1_values) / len(case_f1_values) if case_f1_values else None
    status = _metric_status(
        planned_cases=len(gold_rows),
        supported_cases=supported_cases,
        unsupported_cases=len(unsupported_case_ids),
        actual_field_missing_cases=len(actual_missing_case_ids),
        missing_trace_cases=len(missing_trace_case_ids),
    )
    coverage_precision = _ratio(covered_gold_characters, predicted_characters)
    coverage_recall = _ratio(covered_gold_characters, gold_characters)
    coverage_f1 = (
        round(
            2
            * coverage_precision
            * coverage_recall
            / (coverage_precision + coverage_recall),
            6,
        )
        if coverage_precision is not None
        and coverage_recall is not None
        and coverage_precision + coverage_recall
        else None
    )
    exact_set_recall = _ratio(tp, expected_total)
    overlap_recall = _ratio(gold_span_overlap_hits, expected_total)
    full_coverage_recall = _ratio(gold_span_full_coverage_hits, expected_total)
    macro_f1 = round(macro_f1, 6) if macro_f1 is not None else None
    metrics.update(
        {
            **metrics,
            "status": status,
            "planned_cases": len(gold_rows),
            "supported_cases": supported_cases,
            "actual_supported_cases": actual_supported_cases,
            "scored_cases": scored_cases,
            "denominator_cases": scored_cases,
            "planned_spans": planned_spans,
            "denominator_spans": expected_total,
            "denominator": expected_total,
            "expected_spans": expected_total,
            "predicted_spans": predicted_total,
            "exact_set": {
                **metrics,
                "denominator_cases": scored_cases,
                "denominator_spans": expected_total,
            },
            "exact_set_f1": metrics["f1"],
            "micro": {
                **metrics,
                "denominator_cases": scored_cases,
                "denominator_spans": expected_total,
            },
            "micro_precision": metrics["precision"],
            "micro_recall": metrics["recall"],
            "micro_f1": metrics["f1"],
            "score_aliases": {
                "precision": "exact_set.precision",
                "recall": "exact_set.recall",
                "f1": "exact_set.f1",
                "macro_f1": "macro.f1",
            },
            "macro_f1": macro_f1,
            "macro": {
                "precision": round(macro_precision, 6)
                if macro_precision is not None
                else None,
                "recall": round(macro_recall, 6)
                if macro_recall is not None
                else None,
                "f1": round(macro_f1, 6) if macro_f1 is not None else None,
                "denominator_cases": len(case_f1_values),
            },
            "gold_span_recall": exact_set_recall,
            "gold_span_exact_recall": exact_set_recall,
            "gold_span_overlap_recall": overlap_recall,
            "gold_span_full_coverage_recall": full_coverage_recall,
            "gold_span_coverage": coverage_recall,
            "multi_span_covered_gold_spans": multi_span_covered_gold_spans,
            "multi_span_case_count": multi_span_cases,
            "multi_span_coverage_rate": _ratio(
                multi_span_covered_gold_spans, gold_span_overlap_hits
            ),
            "coverage": {
                "gold_characters": gold_characters,
                "predicted_union_characters": predicted_characters,
                "covered_gold_characters": covered_gold_characters,
                "precision": coverage_precision,
                "recall": coverage_recall,
                "f1": coverage_f1,
                "gold_span_exact_recall": exact_set_recall,
                "gold_span_overlap_recall": overlap_recall,
                "gold_span_full_coverage_recall": full_coverage_recall,
                "gold_span_overlap_hits": gold_span_overlap_hits,
                "gold_span_full_coverage_hits": gold_span_full_coverage_hits,
                "multi_span_covered_gold_spans": multi_span_covered_gold_spans,
                "multi_span_case_count": multi_span_cases,
                "multi_span_coverage_rate": _ratio(
                    multi_span_covered_gold_spans, gold_span_overlap_hits
                ),
            },
            "exact_case_matches": exact_cases,
            "exact_match_rate": _ratio(exact_cases, scored_cases),
            "exact_case_match_rate": _ratio(exact_cases, scored_cases),
            "unsupported_cases": len(unsupported_case_ids),
            "unsupported_case_ids": unsupported_case_ids,
            "actual_field_missing_cases": len(actual_missing_case_ids),
            "actual_field_missing_case_ids": actual_missing_case_ids,
            "missing_trace_cases": len(missing_trace_case_ids),
            "missing_trace_case_ids": missing_trace_case_ids,
            "prediction_failure_cases": len(prediction_failure_case_ids),
            "prediction_failure_case_ids": prediction_failure_case_ids,
            "reason": (
                "trace does not expose exact evidence span offsets and text"
                if supported_cases and actual_supported_cases == 0
                else None
            ),
        }
    )
    return metrics


NON_SEMANTIC_RULE_IDS = frozenset({"POL2-REL-NONE-WHITELIST"})


def _rule_ids(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        rule_id = value.get("rule_id")
        if isinstance(rule_id, str):
            found.add(rule_id)
        for nested in value.values():
            found.update(_rule_ids(nested))
    elif isinstance(value, list):
        for nested in value:
            found.update(_rule_ids(nested))
    return found


def _actual_semantic_rule_ids(trace: dict[str, Any]) -> set[str]:
    result = {
        str(item)
        for item in trace.get("case_type_rule_ids", [])
        if isinstance(item, str)
    }
    result.update(_rule_ids(trace.get("case_type_proof")))
    result.update(_rule_ids(trace.get("relation_feature_proofs")))
    coverage = trace.get("coverage_decision")
    if isinstance(coverage, dict) and isinstance(coverage.get("proof_rule_ids"), list):
        result.update(str(item) for item in coverage["proof_rule_ids"])
    return result - NON_SEMANTIC_RULE_IDS


def _rule_id_metrics(
    gold_rows: list[dict[str, Any]],
    traces_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    unsupported_case_ids: list[str] = []
    actual_missing_case_ids: list[str] = []
    prediction_failure_case_ids: list[str] = []
    supported_cases = 0
    exact_cases = 0
    expected_total = predicted_total = tp = fp = fn = 0
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        expected_ids = gold.get("expected_case_type_rule_ids", _MISSING)
        if expected_ids is _MISSING or not isinstance(expected_ids, list):
            unsupported_case_ids.append(case_id)
            continue
        supported_cases += 1
        expected = {str(item) for item in expected_ids} - NON_SEMANTIC_RULE_IDS
        trace = traces_by_id.get(case_id)
        actual_available = True
        if trace is None:
            actual = set()
            prediction_failure_case_ids.append(case_id)
            actual_available = False
        else:
            actual = _actual_semantic_rule_ids(trace)
            coverage = trace.get("coverage_decision")
            has_rule_source = any(
                (
                    isinstance(trace.get("case_type_rule_ids"), list),
                    isinstance(trace.get("case_type_proof"), dict),
                    isinstance(trace.get("relation_feature_proofs"), list),
                    isinstance(coverage, dict)
                    and isinstance(coverage.get("proof_rule_ids"), list),
                )
            )
            if not has_rule_source:
                actual_missing_case_ids.append(case_id)
                prediction_failure_case_ids.append(case_id)
                actual_available = False
        expected_total += len(expected)
        predicted_total += len(actual)
        tp += len(expected & actual)
        fp += len(actual - expected)
        fn += len(expected - actual)
        exact_cases += int(actual_available and expected == actual)
    metrics = _set_metrics(tp, fp, fn)
    metrics.update(
        {
            "status": _metric_status(
                planned_cases=len(gold_rows),
                supported_cases=supported_cases,
                unsupported_cases=len(unsupported_case_ids),
                actual_field_missing_cases=len(actual_missing_case_ids),
            ),
            "planned_cases": len(gold_rows),
            "supported_cases": supported_cases,
            "denominator_cases": supported_cases,
            "denominator_rule_ids": expected_total,
            "denominator": expected_total,
            "expected_rule_ids": expected_total,
            "predicted_rule_ids": predicted_total,
            "exact_case_matches": exact_cases,
            "exact_match_rate": _ratio(exact_cases, supported_cases),
            "exact_case_match_rate": _ratio(exact_cases, supported_cases),
            "unsupported_cases": len(unsupported_case_ids),
            "unsupported_case_ids": unsupported_case_ids,
            "actual_field_missing_cases": len(actual_missing_case_ids),
            "actual_field_missing_case_ids": actual_missing_case_ids,
            "prediction_failure_cases": len(prediction_failure_case_ids),
            "prediction_failure_case_ids": prediction_failure_case_ids,
        }
    )
    return metrics


def _expected_strategy_action(gold: dict[str, Any]) -> Any:
    for key in ("expected_strategy_action", "expected_strategy"):
        value = gold.get(key, _MISSING)
        if value is _MISSING or value is None:
            continue
        if isinstance(value, dict):
            return value.get("action", _MISSING)
        return value
    projection = gold.get("expected_strategy_projection", _MISSING)
    if projection is _MISSING or not isinstance(projection, dict):
        return _MISSING
    return projection.get("action", _MISSING)


def _actual_strategy_action(trace: dict[str, Any]) -> Any:
    projection = trace.get("strategy_projection", _MISSING)
    if projection is _MISSING or not isinstance(projection, dict):
        return _MISSING
    return projection.get("action", _MISSING)


def _strategy_projection_metrics(
    gold_rows: list[dict[str, Any]],
    traces_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    unsupported_case_ids: list[str] = []
    actual_missing_case_ids: list[str] = []
    prediction_failure_case_ids: list[str] = []
    supported_cases = 0
    exact_cases = 0
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        expected = gold.get("expected_strategy_projection", _MISSING)
        if expected is _MISSING:
            expected = gold.get("expected_strategy", _MISSING)
        if expected is _MISSING or not isinstance(expected, dict):
            unsupported_case_ids.append(case_id)
            continue
        supported_cases += 1
        trace = traces_by_id.get(case_id)
        if trace is None:
            prediction_failure_case_ids.append(case_id)
            continue
        actual = trace.get("strategy_projection")
        if not isinstance(actual, dict):
            actual_missing_case_ids.append(case_id)
            continue
        exact_cases += int(expected == actual)
    return {
        "status": _metric_status(
            planned_cases=len(gold_rows),
            supported_cases=supported_cases,
            unsupported_cases=len(unsupported_case_ids),
            actual_field_missing_cases=len(actual_missing_case_ids),
        ),
        "planned_cases": len(gold_rows),
        "supported_cases": supported_cases,
        "denominator_cases": supported_cases,
        "denominator": supported_cases,
        "exact_case_matches": exact_cases,
        "exact_match_rate": _ratio(exact_cases, supported_cases),
        "exact_case_match_rate": _ratio(exact_cases, supported_cases),
        "unsupported_cases": len(unsupported_case_ids),
        "unsupported_case_ids": unsupported_case_ids,
        "actual_field_missing_cases": len(actual_missing_case_ids),
        "actual_field_missing_case_ids": actual_missing_case_ids,
        "prediction_failure_cases": len(prediction_failure_case_ids),
        "prediction_failure_case_ids": prediction_failure_case_ids,
    }


def _signal_value(trace: dict[str, Any], key: str) -> Any:
    signal = trace.get("pol2_signal")
    if isinstance(signal, dict) and key in signal:
        return signal[key]
    return trace.get(key, _MISSING)


def _effective_signal_value(trace: dict[str, Any]) -> Any:
    value = _signal_value(trace, "effective_signal")
    if value is not _MISSING and value is not None:
        return value
    return _signal_value(trace, "case_type")


def _signal_reason(trace: dict[str, Any]) -> Any:
    signal = trace.get("pol2_signal")
    if isinstance(signal, dict) and "reason_code" in signal:
        return signal["reason_code"]
    return trace.get("reason_code", _MISSING)


def _expected_reason(gold: dict[str, Any]) -> Any:
    for key in ("expected_signal_reason", "expected_reason_code"):
        value = gold.get(key, _MISSING)
        if value is not _MISSING and value is not None:
            return value
    return _MISSING


def _signal_required_fields() -> dict[str, Callable[[dict[str, Any]], Any]]:
    return {
        "relation_presence": lambda trace: trace.get("relation_presence", _MISSING),
        "facts": lambda trace: trace.get("facts", _MISSING),
        "decompositions": lambda trace: trace.get("decompositions", _MISSING),
        "pol2_signal.case_type": lambda trace: _present_field(trace, "pol2_signal.case_type"),
        "pol2_signal.effective_signal": lambda trace: _present_field(trace, "pol2_signal.effective_signal"),
        "pol2_signal.coverage_state": lambda trace: _present_field(trace, "pol2_signal.coverage_state"),
        "pol2_signal.reason_code": lambda trace: _present_field(trace, "pol2_signal.reason_code"),
        "case_type_rule_ids": lambda trace: trace.get("case_type_rule_ids", _MISSING),
        "verdict": lambda trace: trace.get("verdict", _MISSING),
        "strategy_projection": lambda trace: trace.get("strategy_projection", _MISSING),
    }


def _generic_required_fields() -> dict[str, Callable[[dict[str, Any]], Any]]:
    return {
        "relation_presence": lambda trace: trace.get("relation_presence", _MISSING),
        "case_type": lambda trace: _flat(trace, "case_type"),
        "verdict": lambda trace: _flat(trace, "verdict"),
        "reason_code": lambda trace: _flat(trace, "reason_code"),
    }


def evaluate_predictions(gold_rows: list[dict[str, Any]], predicted_rows: list[dict[str, Any]]) -> dict[str, Any]:
    predictions = {str(row.get("case_id")): row for row in predicted_rows}
    metrics = {
        "case_count": len(gold_rows),
        "prediction_count": len(predictions),
        "missing_predictions": [],
        "relation_presence_correct": 0,
        "case_type_correct": 0,
        "verdict_correct": 0,
        "reason_code_correct": 0,
        "false_none": 0,
        "false_neutral": 0,
        "confusion_relation_presence": {},
        "confusion_case_type": {},
        "review_rate": 0.0,
        "not_covered_rate": 0.0,
    }
    matched: list[tuple[dict[str, Any], dict[str, Any]]] = []
    relation_pairs: list[tuple[Any, Any]] = []
    case_type_pairs: list[tuple[Any, Any]] = []
    verdict_pairs: list[tuple[Any, Any]] = []
    reason_pairs: list[tuple[Any, Any]] = []
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        actual = predictions.get(case_id)
        if actual is None:
            metrics["missing_predictions"].append(case_id)
        expected_rp = gold.get("expected_relation_presence")
        expected_ct = gold.get("expected_case_type")
        expected_v = gold.get("expected_verdict")
        expected_r = gold.get("expected_reason_code")
        relation_pairs.append((_normalise_label(expected_rp), actual.get("relation_presence") if actual else PREDICTION_FAILURE))
        case_type_pairs.append((_normalise_label(expected_ct), _flat(actual, "case_type") if actual else PREDICTION_FAILURE))
        verdict_pairs.append((_normalise_label(expected_v), _flat(actual, "verdict") if actual else PREDICTION_FAILURE))
        reason_pairs.append((_normalise_label(expected_r), _flat(actual, "reason_code") if actual else PREDICTION_FAILURE))
        if actual is None:
            continue
        actual_rp = actual.get("relation_presence")
        actual_ct = _flat(actual, "case_type")
        actual_v = _flat(actual, "verdict")
        actual_r = _flat(actual, "reason_code")
        matched.append((gold, actual))
        metrics["relation_presence_correct"] += int(expected_rp == actual_rp)
        metrics["case_type_correct"] += int(expected_ct == actual_ct)
        metrics["verdict_correct"] += int(expected_v == actual_v)
        metrics["reason_code_correct"] += int(expected_r == actual_r)
        metrics["false_none"] += int(expected_rp in {"present", "unknown"} and actual_rp == "none")
        metrics["false_neutral"] += int(expected_ct != "neutral" and actual_ct == "neutral")
    n = max(1, metrics["case_count"] - len(metrics["missing_predictions"]))
    metrics["relation_presence_accuracy"] = metrics["relation_presence_correct"] / n
    metrics["case_type_accuracy"] = metrics["case_type_correct"] / n
    metrics["verdict_accuracy"] = metrics["verdict_correct"] / n
    metrics["reason_code_accuracy"] = metrics["reason_code_correct"] / n
    metrics["review_rate"] = sum(1 for row in predicted_rows if _field(row, "verdict.verdict") == "review") / max(1, len(predicted_rows))
    metrics["not_covered_rate"] = sum(1 for row in predicted_rows if _field(row, "verdict.verdict") == "not_covered") / max(1, len(predicted_rows))
    metrics["relation_presence_report"] = _classification_metrics(
        relation_pairs,
        labels=RELATION_PRESENCE_LABELS,
    )
    metrics["case_type_report"] = _classification_metrics(
        case_type_pairs,
        labels=CASE_TYPE_LABELS,
    )
    metrics["verdict_report"] = _classification_metrics(
        verdict_pairs,
        labels=VERDICT_LABELS,
    )
    metrics["reason_code_report"] = _classification_metrics(
        reason_pairs,
        labels=REASON_CODE_LABELS,
    )
    sentinel_case_ids = set(metrics["missing_predictions"])
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        actual = predictions.get(case_id)
        if actual is None:
            continue
        values = [
            actual.get("relation_presence"),
            _flat(actual, "case_type"),
            _flat(actual, "verdict"),
            _flat(actual, "reason_code"),
        ]
        if any(value == PREDICTION_FAILURE for value in values):
            sentinel_case_ids.add(case_id)
    metrics["prediction_failures"] = {
        "sentinel": PREDICTION_FAILURE,
        "case_count": len(sentinel_case_ids),
        "case_rate": _ratio(len(sentinel_case_ids), len(gold_rows)),
        "case_ids": sorted(sentinel_case_ids),
    }
    return metrics


def evaluate_records(traces: list[dict[str, Any]], gold_rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Evaluation report used by traces and the CLI.

    Existing top-level fields remain available. Classification metrics now use
    fixed label universes and a failure sentinel so failed predictions remain
    in every class denominator.
    """

    trace_by_id = {str(row.get("case_id")): row for row in traces}
    missing = [str(gold.get("case_id")) for gold in gold_rows if str(gold.get("case_id")) not in trace_by_id]
    matched: list[tuple[dict[str, Any], dict[str, Any]]] = []
    relation_pairs: list[tuple[Any, Any]] = []
    case_type_pairs: list[tuple[Any, Any]] = []
    verdict_pairs: list[tuple[Any, Any]] = []
    reason_pairs: list[tuple[Any, Any]] = []
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        trace = trace_by_id.get(case_id)
        relation_pairs.append(
            (_normalise_label(gold.get("expected_relation_presence")), trace.get("relation_presence") if trace else PREDICTION_FAILURE)
        )
        case_type_pairs.append(
            (_normalise_label(gold.get("expected_case_type")), _flat(trace, "case_type") if trace else PREDICTION_FAILURE)
        )
        verdict_pairs.append(
            (_normalise_label(gold.get("expected_verdict")), _flat(trace, "verdict") if trace else PREDICTION_FAILURE)
        )
        reason_pairs.append(
            (_normalise_label(gold.get("expected_reason_code")), _flat(trace, "reason_code") if trace else PREDICTION_FAILURE)
        )
        if trace is not None:
            matched.append((trace, gold))

    total = len(matched)
    relation_metrics = _classification_metrics(relation_pairs, labels=RELATION_PRESENCE_LABELS)
    case_type_metrics = _classification_metrics(case_type_pairs, labels=CASE_TYPE_LABELS)
    verdict_metrics = _classification_metrics(verdict_pairs, labels=VERDICT_LABELS)
    reason_metrics = _classification_metrics(reason_pairs, labels=REASON_CODE_LABELS)
    fact_gold_rows = [
        {**gold, "expected_model_facts": gold["expected_facts"]}
        for gold in gold_rows
        if isinstance(gold.get("expected_facts"), list)
    ]
    fact_metrics = _expected_fact_metrics(fact_gold_rows, trace_by_id)
    expected_finding_count = sum(len(gold.get("expected_findings", [])) for _, gold in matched)
    finding_hits = 0
    for trace, gold in matched:
        actual = set(trace.get("findings", []))
        finding_hits += sum(1 for item in gold.get("expected_findings", []) if item in actual)

    metric_blocks = {
        "relation_presence": relation_metrics,
        "case_type": case_type_metrics,
        "verdict": verdict_metrics,
        "reason_code": reason_metrics,
        "fact": fact_metrics,
    }
    completeness = _trace_completeness(gold_rows, trace_by_id, _generic_required_fields())
    prediction_failures = _failure_summary(
        gold_rows,
        trace_by_id,
        {
            "relation_presence": lambda trace: trace.get("relation_presence", _MISSING),
            "case_type": lambda trace: _flat(trace, "case_type") or _MISSING,
            "verdict": lambda trace: _flat(trace, "verdict") or _MISSING,
            "reason_code": lambda trace: _flat(trace, "reason_code") or _MISSING,
        },
    )
    return {
        "total": len(gold_rows),
        "evaluated": total,
        "missing_traces": missing,
        "trace_complete": completeness["complete"],
        "trace_completeness": completeness,
        "relation_presence": relation_metrics,
        "case_type": case_type_metrics,
        "verdict": verdict_metrics,
        "reason_code": reason_metrics,
        "false_none": sum(
            1
            for trace, gold in matched
            if gold.get("expected_relation_presence") in {"present", "unknown"}
            and trace.get("relation_presence") == "none"
        ),
        "false_neutral": sum(
            1
            for trace, gold in matched
            if gold.get("expected_case_type") != "neutral" and _flat(trace, "case_type") == "neutral"
        ),
        "native_only": all(trace.get("engine_backend", "native") == "native" for trace in traces) if traces else None,
        "fact": fact_metrics,
        "combined_facts": fact_metrics["combined"],
        "required_core": fact_metrics["required_core"],
        "optional_facts": fact_metrics["optional"],
        "feature": {
            "recall": round(finding_hits / expected_finding_count, 6) if expected_finding_count else None,
            "evaluated_findings": expected_finding_count,
        },
        "prediction_failures": prediction_failures,
        **_quality_gate_metadata(metric_blocks),
    }


def evaluate_signal_records(
    traces: list[dict[str, Any]],
    gold_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    trace_by_id = {str(row.get("case_id")): row for row in traces}
    missing = [str(gold.get("case_id")) for gold in gold_rows if str(gold.get("case_id")) not in trace_by_id]
    matched_traces = [
        trace_by_id[str(gold.get("case_id"))]
        for gold in gold_rows
        if str(gold.get("case_id")) in trace_by_id
    ]

    relation_metrics = _classification_with_support(
        gold_rows,
        trace_by_id,
        expected_getter=lambda gold: gold.get("expected_relation_presence", _MISSING),
        actual_getter=lambda trace: trace.get("relation_presence", _MISSING),
        labels=RELATION_PRESENCE_LABELS,
        expected_field="expected_relation_presence",
        actual_field="relation_presence",
    )
    signal_metrics = _classification_with_support(
        gold_rows,
        trace_by_id,
        expected_getter=lambda gold: gold.get("expected_signal", _MISSING),
        actual_getter=_effective_signal_value,
        labels=SIGNAL_LABELS,
        expected_field="expected_signal",
        actual_field="pol2_signal.effective_signal",
    )
    coverage_metrics = _classification_with_support(
        gold_rows,
        trace_by_id,
        expected_getter=lambda gold: gold.get("expected_coverage_state", _MISSING),
        actual_getter=lambda trace: _signal_value(trace, "coverage_state"),
        labels=COVERAGE_STATE_LABELS,
        expected_field="expected_coverage_state",
        actual_field="pol2_signal.coverage_state",
    )
    reason_metrics = _classification_with_support(
        gold_rows,
        trace_by_id,
        expected_getter=_expected_reason,
        actual_getter=_signal_reason,
        labels=REASON_CODE_LABELS,
        expected_field="expected_signal_reason",
        actual_field="pol2_signal.reason_code",
        macro_min_support=10,
    )
    verdict_metrics = _classification_with_support(
        gold_rows,
        trace_by_id,
        expected_getter=lambda gold: gold.get("expected_verdict", _MISSING),
        actual_getter=lambda trace: trace.get("verdict", _MISSING),
        labels=VERDICT_LABELS,
        expected_field="expected_verdict",
        actual_field="verdict",
    )
    strategy_metrics = _classification_with_support(
        gold_rows,
        trace_by_id,
        expected_getter=_expected_strategy_action,
        actual_getter=_actual_strategy_action,
        labels=STRATEGY_ACTION_LABELS,
        expected_field="expected_strategy_action",
        actual_field="strategy_projection.action",
    )
    strategy_metrics["projection"] = _strategy_projection_metrics(gold_rows, trace_by_id)
    fact_metrics = _expected_fact_metrics(gold_rows, trace_by_id)
    event_structure_metrics = _expected_event_structure_metrics(gold_rows, trace_by_id)
    evidence_span_metrics = _evidence_span_metrics(gold_rows, trace_by_id)
    rule_id_metrics = _rule_id_metrics(gold_rows, trace_by_id)

    metric_blocks = {
        "relation_presence": relation_metrics,
        "signal": signal_metrics,
        "coverage_state": coverage_metrics,
        "expected_model_facts": fact_metrics,
        "combined_facts": fact_metrics["combined"],
        "required_core": fact_metrics["required_core"],
        "optional_facts": fact_metrics["optional"],
        "expected_event_structure": event_structure_metrics,
        "evidence_span": evidence_span_metrics,
        "rule_ids": rule_id_metrics,
        "reason": reason_metrics,
        "verdict": verdict_metrics,
        "strategy": strategy_metrics,
    }
    completeness = _trace_completeness(gold_rows, trace_by_id, _signal_required_fields())
    prediction_failures = _failure_summary(
        gold_rows,
        trace_by_id,
        {
            "relation_presence": lambda trace: trace.get("relation_presence", _MISSING),
            "facts": lambda trace: trace.get("facts", _MISSING),
            "decompositions": lambda trace: trace.get("decompositions", _MISSING),
            "pol2_signal": lambda trace: trace.get("pol2_signal", _MISSING),
            "case_type_rule_ids": lambda trace: trace.get("case_type_rule_ids", _MISSING),
            "verdict": lambda trace: trace.get("verdict", _MISSING),
            "reason_code": lambda trace: trace.get("reason_code", _MISSING),
            "strategy_projection": lambda trace: trace.get("strategy_projection", _MISSING),
        },
    )
    proof_complete = sum(
        1
        for trace in matched_traces
        if bool((trace.get("pol2_signal") or {}).get("proof_complete"))
    )
    false_none = 0
    false_neutral = 0
    for gold in gold_rows:
        case_id = str(gold.get("case_id"))
        trace = trace_by_id.get(case_id)
        if trace is None:
            continue
        actual_rp = trace.get("relation_presence")
        actual_signal = _effective_signal_value(trace)
        if gold.get("expected_relation_presence") in {"present", "unknown"} and actual_rp == "none":
            false_none += 1
        if gold.get("expected_signal") not in {None, "neutral"} and actual_signal == "neutral":
            false_neutral += 1
    return {
        "ok": not missing,
        "total": len(gold_rows),
        "evaluated": len(matched_traces),
        "missing_traces": missing,
        "trace_complete": completeness["complete"],
        "trace_completeness": completeness,
        "relation_presence": relation_metrics,
        "signal": signal_metrics,
        "coverage_state": coverage_metrics,
        "expected_model_facts": fact_metrics,
        "combined_facts": fact_metrics["combined"],
        "required_core": fact_metrics["required_core"],
        "optional_facts": fact_metrics["optional"],
        "expected_event_structure": event_structure_metrics,
        "evidence_spans": evidence_span_metrics,
        "evidence_span": evidence_span_metrics,
        "rule_ids": rule_id_metrics,
        "case_type_rule_ids": rule_id_metrics,
        "reason_code": reason_metrics,
        "reason": reason_metrics,
        "verdict": verdict_metrics,
        "strategy": strategy_metrics,
        "false_none": false_none,
        "false_neutral": false_neutral,
        "proof_complete": proof_complete,
        "proof_complete_rate": _ratio(proof_complete, len(matched_traces)),
        "native_only": all(trace.get("engine_backend", "native") == "native" for trace in traces) if traces else None,
        "prediction_failures": prediction_failures,
        **_quality_gate_metadata(metric_blocks),
    }


def enrich_signal_gold_rows(
    gold_rows: list[dict[str, Any]],
    base_dir: Path,
) -> list[dict[str, Any]]:
    """Attach v5.2 sidecars without mutating the frozen signal gold file."""

    directory = base_dir / "gold" if (base_dir / "gold").is_dir() else base_dir
    sidecars = (
        (
            directory / "expected_verdicts.jsonl",
            {
                "expected_verdict": "expected_verdict",
                "expected_reason_code": "expected_reason_code",
                "expected_strategy_action": "expected_strategy_action",
            },
        ),
        (
            directory / "expected_signal_reasons.jsonl",
            {"expected_signal_reason": "expected_signal_reason"},
        ),
        (
            directory / "strategy_gold.jsonl",
            {"expected_strategy_action": "expected_strategy_action"},
        ),
    )
    enriched = [dict(row) for row in gold_rows]
    for path, fields in sidecars:
        if not path.is_file():
            continue
        by_case = {str(row.get("case_id")): row for row in read_jsonl(path)}
        for row in enriched:
            sidecar = by_case.get(str(row.get("case_id")))
            if sidecar is None:
                continue
            for target_field, source_field in fields.items():
                value = sidecar.get(source_field)
                if value is None:
                    continue
                existing = row.get(target_field)
                if existing is not None and existing != value:
                    raise ValueError(
                        f"signal gold sidecar conflict for {row.get('case_id')}: {target_field}"
                    )
                row[target_field] = value
    return enriched


def evaluate_signal_files(traces_path: Path, gold_path: Path) -> dict[str, Any]:
    from .trace import load_trace_payloads, replay_trace_rows

    traces = load_trace_payloads(traces_path)
    gold_rows = enrich_signal_gold_rows(read_jsonl(gold_path), gold_path.parent)
    trace_by_id = {str(trace.get("case_id")): trace for trace in traces}
    input_text_by_case = {
        str(row.get("case_id")): str(row["text"])
        for row in gold_rows
        if isinstance(row.get("text"), str)
        and sha256_text(str(row["text"]))
        == str(trace_by_id.get(str(row.get("case_id")), {}).get("input_hash"))
    }
    trace_validation = replay_trace_rows(
        traces,
        input_text_by_case=input_text_by_case,
    )
    if not trace_validation["ok"]:
        return {
            "ok": False,
            "error": "trace_validation_failed",
            "trace_validation": trace_validation,
            "trace_complete": False,
            "quality_pass": None,
            "quality_pass_status": "not_evaluated",
        }
    metrics = evaluate_signal_records(traces, gold_rows)
    return {"trace_validation": trace_validation, **metrics}


def evaluate_files(traces_path: Path, gold_path: Path) -> dict[str, Any]:
    # Import lazily to keep the metrics module independent from pipeline setup.
    from .trace import load_trace_payloads, replay_trace_rows

    traces = load_trace_payloads(traces_path)
    gold_rows = read_jsonl(gold_path)
    trace_by_id = {str(trace.get("case_id")): trace for trace in traces}
    input_text_by_case = {
        str(row.get("case_id")): str(row["text"])
        for row in gold_rows
        if isinstance(row.get("text"), str)
        and sha256_text(str(row["text"]))
        == str(trace_by_id.get(str(row.get("case_id")), {}).get("input_hash"))
    }
    trace_validation = replay_trace_rows(
        traces,
        input_text_by_case=input_text_by_case,
    )
    if not trace_validation["ok"]:
        return {
            "ok": False,
            "error": "trace_validation_failed",
            "trace_validation": trace_validation,
            "trace_complete": False,
            "quality_pass": None,
            "quality_pass_status": "not_evaluated",
        }
    metrics = {
        "ok": True,
        "trace_validation": trace_validation,
        **evaluate_records(traces, gold_rows),
    }
    if metrics["evaluated"] != metrics["total"]:
        return {
            **metrics,
            "ok": False,
            "error": "missing_traces",
        }
    if metrics["evaluated"] == 0:
        return {
            **metrics,
            "ok": False,
            "error": "empty_evaluation",
        }
    return metrics
