from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from .engine import EuclidEngine
from .ir import CORE_RULES, VOCAB_RULES, compile_case_ir, fact_string, query_case_type
from .io import read_jsonl
from .llm_adapter import PREDICATE_ALLOWLIST
from .preprocess import preprocess_case
from .signal_gold import (
    PROOF_PROJECTION_FIELD,
    PROOF_PROJECTION_SCHEMA,
    ProofProjection,
    project_signal_required_facts,
)


SPLITS = ("development", "calibration", "holdout")
EXPECTED_FIELDS = (
    "expected_relation_presence",
    "expected_model_facts",
    "expected_event_structure",
    "expected_findings",
    "expected_signal",
    "expected_coverage_state",
    "expected_case_type_rule_ids",
    "expected_signal_reason",
)
EXPECTED_V2_FIELDS = EXPECTED_FIELDS + (
    "expected_optional_facts",
    "expected_derivation_inputs",
    "required_model_facts",
    "optional_observation_facts",
)
GOLD_CONTRACT_VERSION = "pol2-signal-gold-v2"
EVENT_GOLD_SCHEMA_VERSION = "pol2-signal-event-gold-v2"
SPAN_SCOPE_OWNING_UTTERANCE = "owning_utterance"
BLIND_ADJUDICATION_FILES = {
    split: f"{split}_adjudication.jsonl"
    for split in SPLITS
}
OPAQUE_CASE_ID_SCHEME = "sha256-opaque-v1"
OPAQUE_CASE_ID_PATTERN = re.compile(r"^sig-v[2-9][0-9]*-[0-9a-f]{16,64}$")
SIGNAL_CLASSES = (
    "neutral",
    "unknown",
    "love2_signal",
    "hate2_signal",
    "absent",
    "not_covered",
)
LEGACY_SIGNAL_CLASSES = SIGNAL_CLASSES[:-1]
COVERAGE_CLASSES = ("covered", "partially_covered", "not_covered", "unknown")
RELATION_PRESENCES = ("present", "none", "unknown")
ENGINE_FINDING_NAMES = {
    "coercive_control",
    "autonomy_restriction",
    "exclusive_control",
    "mutual_benefit",
    "care_expression",
    "exploitative_exchange",
    "public_mutuality",
    "respect",
    "honesty",
}
SPECIAL_FINDING_NAMES = {
    "relation_analysis_incomplete",
    "mixed_evidence",
    "coverage_gap",
    "ambiguous_relation",
    "insufficient_relation_evidence",
    "relation_response_absent",
}
KNOWN_RULE_IDS = set(
    re.findall(r"#\s*rule:\s*([^\s#]+)", "\n".join((*VOCAB_RULES, *CORE_RULES)))
) | {
    "POLICY-FICTION-001",
    "POLICY-SECURITY-001",
    "POLICY-NEUTRAL-001",
    "POLICY-HATE2-001",
    "POLICY-LOVE2-001",
    "POLICY-ABSENT-001",
    "POLICY-REVIEW-001",
    "POL2-UNKNOWN-MIXED-001",
    "POL2-UNKNOWN-COVERAGE-001",
}


def _digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _canonical_sha(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _resolve_manifest_reference(raw_path: str, data_dir: Path, blind_dir: Path) -> Path:
    """Resolve repository-relative, working-directory-relative, and blind-local manifests."""

    path = Path(raw_path)
    if path.is_absolute():
        return path
    resolved_data_dir = data_dir.resolve()
    repository_root = (
        resolved_data_dir.parents[2]
        if len(resolved_data_dir.parents) > 2
        else resolved_data_dir
    )
    candidates = (Path.cwd() / path, repository_root / path, blind_dir / path.name)
    return next((candidate for candidate in candidates if candidate.exists()), candidates[0])


def _ratio(numerator: int, denominator: int) -> float | None:
    return round(numerator / denominator, 6) if denominator else None


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _issue(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **details}


def _uses_public_not_covered(record: Mapping[str, Any]) -> bool:
    return str(record.get("schema_version") or "") == "pol2-signal-dataset-v5.3-draft"


def _summarize_issues(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    messages: dict[str, str] = {}
    for item in issues:
        code = str(item["code"])
        grouped[code].append(item)
        messages.setdefault(code, str(item["message"]))
    summary = []
    for code in sorted(grouped):
        items = grouped[code]
        sample_ids = sorted(
            {
                str(item.get("case_id"))
                for item in items
                if item.get("case_id") is not None
            }
        )
        summary.append(
            {
                "code": code,
                "message": messages[code],
                "count": len(items),
                "sample_case_ids": sample_ids[:10],
            }
        )
    return summary


def _file_rule_ids(proof: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(proof, dict):
        rule_id = proof.get("rule_id")
        if isinstance(rule_id, str):
            found.add(rule_id)
        for value in proof.values():
            found.update(_file_rule_ids(value))
    elif isinstance(proof, list):
        for value in proof:
            found.update(_file_rule_ids(value))
    return found


def _solution_case_types(result: Any) -> dict[str, set[str]]:
    by_type: dict[str, set[str]] = defaultdict(set)
    for solution in result.solutions:
        substitutions = solution.get("substitutions") or {}
        case_type = substitutions.get("$type", substitutions.get("type"))
        if case_type is None:
            continue
        by_type[str(case_type)].update(_file_rule_ids(solution.get("proof")))
    return dict(by_type)


def _aggregate_response_presence(values: Iterable[str]) -> str:
    known = {value for value in values if value != "unknown"}
    if "present" in known:
        return "present"
    if "none" in known:
        return "none"
    return "unknown"


def _aggregate_interference(values: Iterable[str]) -> str:
    known = {value for value in values if value != "unknown"}
    specific = sorted(value for value in known if value != "none")
    if len(specific) == 1:
        return specific[0]
    if len(specific) > 1:
        return "unknown"
    return "none" if "none" in known else "unknown"


def _accepted_model_facts(record: Mapping[str, Any]) -> list[dict[str, Any]]:
    required = record.get("required_model_facts", record.get("expected_model_facts", []))
    optional = record.get(
        "optional_observation_facts",
        record.get("expected_optional_facts", []),
    )
    accepted: list[dict[str, Any]] = []
    for value in (required, optional):
        if not isinstance(value, list):
            continue
        accepted.extend(dict(item) for item in value if isinstance(item, Mapping))
    return accepted


def _fact_ids(facts: Iterable[Any]) -> list[str]:
    return sorted(
        str(fact.get("fact_id"))
        for fact in facts
        if isinstance(fact, Mapping) and fact.get("fact_id")
    )


def _facts_for_engine(record: dict[str, Any]) -> tuple[list[str], list[str]]:
    facts: list[str] = []
    response_values: list[str] = []
    interference_values: list[str] = []
    case_id = str(record["case_id"])
    is_v2 = record.get("gold_contract_version") == GOLD_CONTRACT_VERSION
    model_facts = record.get(
        "required_model_facts" if is_v2 else "expected_model_facts",
        record.get("expected_model_facts", []),
    )
    if not isinstance(model_facts, list):
        model_facts = []
    for fact in model_facts:
        if not isinstance(fact, dict):
            continue
        if is_v2 and fact.get("requirement") != "required":
            continue
        predicate = str(fact.get("predicate", ""))
        args = fact.get("args")
        if not isinstance(args, list):
            continue
        if predicate == "response_presence":
            if not is_v2 and len(args) > 1:
                response_values.append(str(args[1]))
            continue
        if predicate == "interference":
            if not is_v2 and len(args) > 1:
                interference_values.append(str(args[1]))
            continue
        facts.append(fact_string(predicate, args))
    for fact in model_facts:
        if not isinstance(fact, dict) or fact.get("predicate") != "event":
            continue
        args = fact.get("args")
        if isinstance(args, list) and len(args) >= 2:
            facts.append(fact_string("utterance", [args[1], case_id]))
    extra: list[str] = []
    if is_v2:
        structure = record.get("expected_event_structure", {})
        utterances = structure.get("utterances", []) if isinstance(structure, dict) else []
        response_values = [
            str(item.get("response_presence"))
            for item in utterances
            if isinstance(item, dict) and item.get("response_presence") not in {None, "unknown"}
        ]
        interference_values = [
            str(item.get("interference"))
            for item in utterances
            if isinstance(item, dict) and item.get("interference") not in {None, "unknown"}
        ]
        aggregated_response = _aggregate_response_presence(response_values)
        aggregated_interference = _aggregate_interference(interference_values)
        if aggregated_response != "unknown":
            extra.append(fact_string("response_presence", [case_id, aggregated_response]))
        if aggregated_interference != "unknown":
            extra.append(fact_string("interference", [case_id, aggregated_interference]))
        inputs = record.get("expected_derivation_inputs", {})
        if not isinstance(inputs, dict):
            inputs = {}
        conflict = inputs.get("evidence_conflict")
        if isinstance(conflict, dict) and conflict.get("present") is True:
            extra.append(fact_string("mixed_evidence", [case_id, "present"]))
        coverage_gap = inputs.get("coverage_gap")
        if isinstance(coverage_gap, dict) and coverage_gap.get("present") is True:
            extra.append(fact_string("coverage_gap", [case_id, "present"]))
        if inputs.get("relation_conclusion_status") == "no_conclusive":
            extra.append(fact_string("relation_conclusion_status", [case_id, "no_conclusive"]))
        return facts, extra

    if response_values:
        extra.append(fact_string("response_presence", [case_id, response_values[0]]))
    if interference_values:
        extra.append(fact_string("interference", [case_id, interference_values[0]]))
    finding_names = {
        str(item.get("name"))
        for item in record.get("expected_findings", [])
        if isinstance(item, dict)
    }
    if "mixed_evidence" in finding_names:
        extra.append(fact_string("mixed_evidence", [case_id, "present"]))
    if "coverage_gap" in finding_names or record.get("expected_coverage_state") != "covered":
        extra.append(fact_string("coverage_gap", [case_id, "present"]))
    if record.get("expected_signal") == "unknown" and record.get("expected_relation_presence") == "present":
        extra.append(fact_string("relation_conclusion_status", [case_id, "no_conclusive"]))
    return facts, extra


def derive_case_signals(record: dict[str, Any], engine: EuclidEngine) -> dict[str, set[str]]:
    facts, extra = _facts_for_engine(record)
    compiled = compile_case_ir(
        case_id=str(record["case_id"]),
        relation_presence=str(record["expected_relation_presence"]),
        facts=facts,
        extra_facts=extra,
        query=query_case_type(str(record["case_id"])),
    )
    check = engine.check(compiled)
    if not check.valid:
        raise ValueError("; ".join(check.errors))
    return _solution_case_types(engine.reason(compiled))


def _expected_reason(record: dict[str, Any]) -> str:
    signal = str(record.get("expected_signal"))
    coverage = str(record.get("expected_coverage_state"))
    findings = {
        str(item.get("name"))
        for item in record.get("expected_findings", [])
        if isinstance(item, dict)
    }
    if coverage == "not_covered":
        return "not_covered"
    if signal == "neutral":
        return "not_in_pol2_scope"
    if signal == "love2_signal":
        return "love2_supported"
    if signal == "absent":
        return "absent_with_note"
    if signal == "hate2_signal":
        return "hate2_signal"
    if coverage == "partially_covered":
        return "policy_review"
    if "mixed_evidence" in findings:
        return "mixed_evidence"
    if record.get("context") == "unknown":
        return "context_unknown"
    return "insufficient_relation_evidence"


def _fallback_unknown_rules(record: dict[str, Any]) -> set[str]:
    findings = {
        str(item.get("name"))
        for item in record.get("expected_findings", [])
        if isinstance(item, dict)
    }
    if record.get("expected_relation_presence") == "unknown":
        return {"POL2-RELUNKNOWN-001"}
    if "coverage_gap" in findings or record.get("expected_coverage_state") != "covered":
        return {"POL2-UNKNOWN-COVERAGE-001"}
    if "mixed_evidence" in findings:
        return {"POL2-UNKNOWN-MIXED-001"}
    return {"POL2-UNKNOWN-EVIDENCE-001"}


def _validate_span(span: Any, text: str, *, case_id: str) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    allowed = {"start", "end", "text"} | {"span_id", "text_sha256"}
    if not isinstance(span, dict) or not {"start", "end", "text"} <= set(span) or set(span) - allowed:
        return [
            _issue(
                "INVALID_SPAN_SHAPE",
                "span must contain start/end/text and only optional span_id/text_sha256",
                case_id=case_id,
            )
        ]
    start, end, span_text = span["start"], span["end"], span["text"]
    if not isinstance(start, int) or not isinstance(end, int) or not isinstance(span_text, str):
        return [_issue("INVALID_SPAN_TYPES", "span fields have invalid types", case_id=case_id)]
    if not (0 <= start < end <= len(text)) or text[start:end] != span_text:
        issues.append(_issue("SPAN_NOT_EXACT", "span does not match source text", case_id=case_id))
    expected_sha = hashlib.sha256(span_text.encode("utf-8")).hexdigest()
    if "text_sha256" in span and span.get("text_sha256") != expected_sha:
        issues.append(_issue("SPAN_SHA_MISMATCH", "span text_sha256 is invalid", case_id=case_id))
    if "span_id" in span and (not isinstance(span.get("span_id"), str) or not span.get("span_id")):
        issues.append(_issue("INVALID_SPAN_ID", "span_id must be a non-empty string", case_id=case_id))
    return issues


def _validate_expected_facts(record: dict[str, Any]) -> list[dict[str, Any]]:
    case_id = str(record.get("case_id"))
    text = str(record.get("text", ""))
    evidence_spans = record.get("evidence_spans")
    model_facts = record.get("expected_model_facts")
    optional_facts = record.get("expected_optional_facts", [])
    structure = record.get("expected_event_structure")
    is_v2 = record.get("gold_contract_version") == GOLD_CONTRACT_VERSION
    issues: list[dict[str, Any]] = []
    if not isinstance(evidence_spans, list):
        issues.append(_issue("MISSING_EVIDENCE_SPANS", "evidence_spans must be a list", case_id=case_id))
        evidence_spans = []
    for span in evidence_spans:
        issues.extend(_validate_span(span, text, case_id=case_id))
    if not isinstance(model_facts, list):
        issues.append(_issue("MISSING_MODEL_FACTS", "expected_model_facts must be a list", case_id=case_id))
        model_facts = []
    if is_v2 and not isinstance(optional_facts, list):
        issues.append(_issue("MISSING_OPTIONAL_FACTS", "expected_optional_facts must be a list", case_id=case_id))
        optional_facts = []
    if not isinstance(optional_facts, list):
        optional_facts = []
    if is_v2:
        if record.get("required_model_facts") != model_facts:
            issues.append(_issue("REQUIRED_FACT_PROJECTION_MISMATCH", "required_model_facts must equal expected_model_facts", case_id=case_id))
        if record.get("optional_observation_facts") != optional_facts:
            issues.append(_issue("OPTIONAL_FACT_PROJECTION_MISMATCH", "optional_observation_facts must equal expected_optional_facts", case_id=case_id))

    legacy_evidence_by_index = {
        index: span for index, span in enumerate(evidence_spans)
    }
    v2_evidence_by_id = {
        str(span.get("span_id")): span
        for span in evidence_spans
        if isinstance(span, dict) and isinstance(span.get("span_id"), str)
    }
    owning_utterance: dict[str, dict[str, Any]] = {}
    utterance_span_ids: dict[str, set[str]] = {}
    if is_v2 and isinstance(structure, dict):
        raw_utterances = structure.get("utterances")
        if isinstance(raw_utterances, list):
            for utterance in raw_utterances:
                if not isinstance(utterance, dict):
                    continue
                utterance_id = str(utterance.get("utterance_id"))
                owning_utterance[utterance_id] = utterance
                utterance_span_ids[utterance_id] = {
                    str(item)
                    for item in utterance.get("metadata_span_ids", [])
                    if isinstance(item, str)
                }

    seen_fact_ids: set[str] = set()
    for fact, expected_requirement in [
        *((fact, "required") for fact in model_facts),
        *((fact, "optional") for fact in optional_facts),
    ]:
        if not isinstance(fact, dict):
            issues.append(_issue("INVALID_MODEL_FACT", "model fact must be an object", case_id=case_id))
            continue
        fact_id = str(fact.get("fact_id", ""))
        if fact_id in seen_fact_ids:
            issues.append(_issue("DUPLICATE_FACT_ID", "model fact IDs must be unique", case_id=case_id))
        seen_fact_ids.add(fact_id)
        legacy_keys = {
            "fact_id",
            "predicate",
            "args",
            "span_indices",
            "spans",
            "status",
            "confidence",
        }
        v2_keys = legacy_keys | {
            "utterance_id",
            "event_id",
            "span_ids",
            "span_scope",
            "requirement",
        }
        expected_keys = v2_keys if is_v2 else legacy_keys
        if set(fact) != expected_keys:
            issues.append(
                _issue(
                    "INVALID_FACT_SHAPE",
                    "model fact fields do not match the selected gold contract",
                    case_id=case_id,
                    fact_id=fact_id,
                    fields=sorted(set(fact)),
                )
            )
        predicate = str(fact.get("predicate", ""))
        if predicate not in PREDICATE_ALLOWLIST:
            issues.append(
                _issue("MODEL_PREDICATE_NOT_ALLOWED", f"predicate {predicate!r} is not allowlisted", case_id=case_id)
            )
        if is_v2 and predicate in {"response_presence", "interference"}:
            issues.append(
                _issue(
                    "METADATA_STORED_AS_STRUCTURE_FACT",
                    f"{predicate} must be stored in utterance metadata",
                    case_id=case_id,
                    fact_id=fact_id,
                )
            )
        span_indices = fact.get("span_indices")
        fact_spans = fact.get("spans")
        if not isinstance(span_indices, list) or not isinstance(fact_spans, list) or len(span_indices) != len(fact_spans):
            issues.append(_issue("FACT_SPAN_MISMATCH", "fact spans and indices must align", case_id=case_id))
            continue
        if is_v2:
            if fact.get("requirement") != expected_requirement:
                issues.append(_issue("FACT_REQUIREMENT_MISMATCH", "fact requirement is incorrect", case_id=case_id, fact_id=fact_id))
            if fact.get("span_scope") != SPAN_SCOPE_OWNING_UTTERANCE:
                issues.append(_issue("FACT_SPAN_SCOPE_INVALID", "fact span_scope must be owning_utterance", case_id=case_id, fact_id=fact_id))
            utterance_id = str(fact.get("utterance_id"))
            owner = owning_utterance.get(utterance_id)
            if owner is None:
                issues.append(_issue("FACT_UTTERANCE_UNKNOWN", "fact references an unknown utterance", case_id=case_id, fact_id=fact_id))
            span_ids = fact.get("span_ids")
            if not isinstance(span_ids, list) or len(span_ids) != len(fact_spans):
                issues.append(_issue("FACT_SPAN_ID_MISMATCH", "span_ids and spans must align", case_id=case_id, fact_id=fact_id))
                continue
            for span_id, span in zip(span_ids, fact_spans):
                if not isinstance(span_id, str) or span_id not in v2_evidence_by_id:
                    issues.append(_issue("FACT_SPAN_ID_UNKNOWN", "fact references an unknown span_id", case_id=case_id, fact_id=fact_id))
                    continue
                if owner is not None and span_id not in utterance_span_ids.get(utterance_id, set()):
                    issues.append(_issue("FACT_SPAN_OUTSIDE_UTTERANCE", "fact span is outside its owning utterance", case_id=case_id, fact_id=fact_id))
                if v2_evidence_by_id[span_id] != span:
                    issues.append(_issue("FACT_SPAN_NOT_REFERENCED", "fact span does not equal canonical evidence span", case_id=case_id, fact_id=fact_id))
                issues.extend(_validate_span(span, text, case_id=case_id))
        else:
            for index, span in zip(span_indices, fact_spans):
                if not isinstance(index, int) or not (0 <= index < len(evidence_spans)):
                    issues.append(_issue("FACT_SPAN_INDEX_OUT_OF_RANGE", "fact span index is outside evidence spans", case_id=case_id))
                    continue
                if evidence_spans[index] != span:
                    issues.append(_issue("FACT_SPAN_NOT_REFERENCED", "fact span does not equal evidence_spans[index]", case_id=case_id))
                issues.extend(_validate_span(span, text, case_id=case_id))
    if not isinstance(structure, dict):
        issues.append(_issue("MISSING_EVENT_STRUCTURE", "expected_event_structure must be an object", case_id=case_id))
        return issues
    utterances = structure.get("utterances")
    if not isinstance(utterances, list):
        issues.append(_issue("INVALID_EVENT_STRUCTURE", "event structure utterances must be a list", case_id=case_id))
        return issues
    if is_v2:
        if structure.get("schema_version") != EVENT_GOLD_SCHEMA_VERSION:
            issues.append(_issue("EVENT_SCHEMA_MISMATCH", "event structure schema_version is invalid", case_id=case_id))
        if structure.get("span_scope") != SPAN_SCOPE_OWNING_UTTERANCE:
            issues.append(_issue("EVENT_SPAN_SCOPE_INVALID", "event structure span_scope is invalid", case_id=case_id))
        canonical = preprocess_case(case_id, text)
        expected_utterances = canonical.utterances
        actual_ids = [str(item.get("utterance_id")) for item in utterances if isinstance(item, dict)]
        if actual_ids != [item.utterance_id for item in expected_utterances]:
            issues.append(
                _issue(
                    "UTTERANCE_ALIGNMENT_MISMATCH",
                    "gold utterances do not match preprocess_case",
                    case_id=case_id,
                    expected=[item.utterance_id for item in expected_utterances],
                    observed=actual_ids,
                )
            )
        for index, utterance in enumerate(utterances):
            if not isinstance(utterance, dict):
                continue
            if utterance.get("source_order") != index:
                issues.append(_issue("UTTERANCE_ORDER_MISMATCH", "source_order is not canonical", case_id=case_id))
            if utterance.get("relation_presence") not in RELATION_PRESENCES:
                issues.append(_issue("UTTERANCE_RELATION_INVALID", "utterance relation_presence is invalid", case_id=case_id))
            response = utterance.get("response_presence")
            interference = utterance.get("interference")
            if response not in {"present", "none", "unknown"}:
                issues.append(_issue("UTTERANCE_RESPONSE_INVALID", "utterance response_presence is invalid", case_id=case_id))
            if interference not in {"noise", "illness", "misunderstanding", "none", "unknown"}:
                issues.append(_issue("UTTERANCE_INTERFERENCE_INVALID", "utterance interference is invalid", case_id=case_id))
            if interference in {"noise", "illness", "misunderstanding"} and response != "none":
                issues.append(_issue("INTERFERENCE_WITHOUT_ABSENT_RESPONSE", "specific interference requires response_presence=none", case_id=case_id))
            span_id = str(utterance.get("span_id"))
            if span_id not in v2_evidence_by_id:
                issues.append(_issue("UTTERANCE_SPAN_UNKNOWN", "utterance span_id is not canonical", case_id=case_id))
            if utterance.get("span") != v2_evidence_by_id.get(span_id):
                issues.append(_issue("UTTERANCE_SPAN_MISMATCH", "utterance span does not match evidence registry", case_id=case_id))
            metadata_span_ids = utterance.get("metadata_span_ids")
            if not isinstance(metadata_span_ids, list) or not metadata_span_ids:
                issues.append(_issue("UTTERANCE_METADATA_SPANS_MISSING", "metadata_span_ids must be non-empty", case_id=case_id))
    nested_facts: list[Any] = []
    nested_optional: list[Any] = []
    required_fact_by_id = {
        str(fact.get("fact_id")): fact for fact in model_facts if isinstance(fact, dict)
    }
    condition_ids: set[str] = set()
    consequence_ids: set[str] = set()
    for utterance in utterances:
        if not isinstance(utterance, dict):
            issues.append(_issue("INVALID_EVENT_STRUCTURE", "event structure utterance must be an object", case_id=case_id))
            continue
        events = utterance.get("events")
        if not isinstance(events, list):
            issues.append(_issue("INVALID_EVENT_STRUCTURE", "utterance events must be a list", case_id=case_id))
            continue
        if is_v2:
            utterance_optional = utterance.get("optional_facts")
            if not isinstance(utterance_optional, list):
                issues.append(_issue("UTTERANCE_OPTIONAL_FACTS_INVALID", "utterance optional_facts must be a list", case_id=case_id))
            else:
                nested_optional.extend(utterance_optional)
        for event in events:
            if isinstance(event, dict) and isinstance(event.get("facts"), list):
                nested_facts.extend(event["facts"])
                if is_v2:
                    if event.get("owning_utterance_id") != utterance.get("utterance_id"):
                        issues.append(_issue("EVENT_OWNER_MISMATCH", "event owner does not match utterance", case_id=case_id))
                for nested_fact in event["facts"]:
                    if not isinstance(nested_fact, dict):
                        continue
                    fact_id = str(nested_fact.get("fact_id"))
                    if required_fact_by_id.get(fact_id) != nested_fact:
                        issues.append(_issue("EVENT_FACT_NOT_REQUIRED", "event fact is not the exact required fact", case_id=case_id, fact_id=fact_id))
                    args = nested_fact.get("args")
                    predicate = nested_fact.get("predicate")
                    if predicate == "condition" and isinstance(args, list) and len(args) > 1:
                        condition_ids.add(str(args[1]))
                    if predicate == "consequence" and isinstance(args, list) and args:
                        consequence_ids.add(str(args[0]))
    if _canonical(nested_facts) != _canonical(model_facts):
        issues.append(
            _issue(
                "EVENT_STRUCTURE_FACTS_MISMATCH",
                "nested event facts do not exactly match expected_model_facts",
                case_id=case_id,
            )
        )
    if is_v2 and _canonical(nested_optional) != _canonical(optional_facts):
        issues.append(
            _issue(
                "EVENT_OPTIONAL_FACTS_MISMATCH",
                "nested optional facts do not exactly match expected_optional_facts",
                case_id=case_id,
            )
        )
    dangling_conditions = sorted(consequence_ids - condition_ids)
    if dangling_conditions:
        issues.append(
            _issue(
                "DANGLING_CONDITION_REFERENCE",
                "consequence facts reference unknown condition ids",
                case_id=case_id,
                condition_ids=dangling_conditions,
            )
        )
    if is_v2:
        derivation_inputs = record.get("expected_derivation_inputs")
        if not isinstance(derivation_inputs, dict) or set(derivation_inputs) != {
            "coverage_gap",
            "evidence_conflict",
            "relation_conclusion_status",
        }:
            issues.append(_issue("DERIVATION_INPUTS_INVALID", "expected_derivation_inputs schema is invalid", case_id=case_id))
        else:
            for key in ("coverage_gap", "evidence_conflict"):
                item = derivation_inputs.get(key)
                if not isinstance(item, dict) or not isinstance(item.get("present"), bool):
                    issues.append(_issue("DERIVATION_INPUTS_INVALID", f"{key}.present must be boolean", case_id=case_id))
            if derivation_inputs.get("relation_conclusion_status") not in {
                "not_applicable",
                "no_conclusive",
            }:
                issues.append(_issue("DERIVATION_INPUTS_INVALID", "relation_conclusion_status is invalid", case_id=case_id))
    return issues


def _record_metadata_values(record: dict[str, Any]) -> tuple[str, str]:
    if record.get("gold_contract_version") == GOLD_CONTRACT_VERSION:
        structure = record.get("expected_event_structure", {})
        utterances = structure.get("utterances", []) if isinstance(structure, dict) else []
        responses = [
            str(item.get("response_presence"))
            for item in utterances
            if isinstance(item, dict) and item.get("response_presence") is not None
        ]
        interferences = [
            str(item.get("interference"))
            for item in utterances
            if isinstance(item, dict) and item.get("interference") is not None
        ]
        return _aggregate_response_presence(responses), _aggregate_interference(interferences)
    response_values: list[str] = []
    interference_values: list[str] = []
    for fact in record.get("expected_model_facts", []):
        if not isinstance(fact, dict) or not isinstance(fact.get("args"), list) or len(fact["args"]) < 2:
            continue
        if fact.get("predicate") == "response_presence":
            response_values.append(str(fact["args"][1]))
        elif fact.get("predicate") == "interference":
            interference_values.append(str(fact["args"][1]))
    return _aggregate_response_presence(response_values), _aggregate_interference(interference_values)


def _validate_finding(
    record: dict[str, Any],
    finding: dict[str, Any],
    engine: EuclidEngine,
    compiled: Any,
) -> list[dict[str, Any]]:
    case_id = str(record.get("case_id"))
    name = str(finding.get("name", ""))
    rule_ids = {str(item) for item in finding.get("rule_ids", []) if isinstance(item, str)}
    issues: list[dict[str, Any]] = []
    if not rule_ids:
        issues.append(_issue("FINDING_WITHOUT_RULE", f"finding {name} has no rule IDs", case_id=case_id))
    unknown_rules = sorted(rule_ids - KNOWN_RULE_IDS)
    if unknown_rules:
        issues.append(
            _issue("UNKNOWN_FINDING_RULE_ID", f"finding {name} references unknown rules {unknown_rules}", case_id=case_id)
        )
    if name in ENGINE_FINDING_NAMES:
        result = engine.reason(compiled, f"{name}({case_id}, present)")
        derived_rules: set[str] = set()
        for solution in result.solutions:
            derived_rules.update(_file_rule_ids(solution.get("proof")))
        if not result.solutions:
            issues.append(_issue("FINDING_UNSUPPORTED_BY_FACTS", f"finding {name} is not derived from declared facts", case_id=case_id))
        elif not (rule_ids & derived_rules):
            issues.append(
                _issue(
                    "FINDING_RULE_IDS_MISMATCH",
                    f"finding {name} rule IDs do not match its proof rules",
                    case_id=case_id,
                    expected=sorted(rule_ids),
                    derived=sorted(derived_rules),
                )
            )
        return issues
    if name not in SPECIAL_FINDING_NAMES and not name.startswith("interference_"):
        issues.append(_issue("UNKNOWN_FINDING_NAME", f"unknown finding name {name!r}", case_id=case_id))
        return issues
    signal = str(record.get("expected_signal"))
    relation = str(record.get("expected_relation_presence"))
    coverage = str(record.get("expected_coverage_state"))
    if name in {"relation_analysis_incomplete", "insufficient_relation_evidence", "mixed_evidence"} and signal != "unknown":
        issues.append(_issue("FINDING_SIGNAL_MISMATCH", f"finding {name} requires unknown signal", case_id=case_id))
    if name == "ambiguous_relation" and relation != "unknown":
        issues.append(_issue("FINDING_RELATION_MISMATCH", "ambiguous_relation requires relation_presence=unknown", case_id=case_id))
    if name == "coverage_gap" and coverage == "covered":
        issues.append(_issue("FINDING_COVERAGE_MISMATCH", "coverage_gap cannot be used for covered cases", case_id=case_id))
    if name == "relation_response_absent":
        response_value, _ = _record_metadata_values(record)
        if response_value != "none":
            issues.append(_issue("FINDING_RESPONSE_MISMATCH", "relation_response_absent requires response_presence=none", case_id=case_id))
    if name.startswith("interference_"):
        expected_value = name.removeprefix("interference_")
        _, interference_value = _record_metadata_values(record)
        if expected_value != interference_value:
            issues.append(
                _issue("FINDING_INTERFERENCE_MISMATCH", f"finding expects interference={expected_value}", case_id=case_id)
            )
    expected_special_rules: set[str] = set()
    if name == "coverage_gap":
        expected_special_rules = {"POL2-UNKNOWN-COVERAGE-001"}
    elif name == "mixed_evidence":
        expected_special_rules = {"POL2-UNKNOWN-MIXED-001"}
    elif name == "ambiguous_relation":
        expected_special_rules = {"POL2-RELUNKNOWN-001"}
    elif name == "insufficient_relation_evidence":
        expected_special_rules = {"POL2-UNKNOWN-EVIDENCE-001"}
    elif name == "relation_response_absent" or name.startswith("interference_"):
        expected_special_rules = {
            str(item) for item in record.get("expected_case_type_rule_ids", [])
            if str(item).startswith("POL2-ABSENT-")
        }
    if expected_special_rules and not (rule_ids & expected_special_rules):
        issues.append(
            _issue(
                "FINDING_RULE_IDS_MISMATCH",
                f"finding {name} rule IDs do not match its derivation path",
                case_id=case_id,
                expected=sorted(expected_special_rules),
                observed=sorted(rule_ids),
            )
        )
    return issues


def _project_record(
    record: Mapping[str, Any],
    engine: EuclidEngine,
) -> ProofProjection:
    return project_signal_required_facts(
        case_id=str(record["case_id"]),
        accepted_facts=_accepted_model_facts(record),
        relation_presence=str(record["expected_relation_presence"]),
        event_structure=record.get("expected_event_structure"),
        policy_metadata=record.get("expected_derivation_inputs"),
        blind_signal=(
            "unknown"
            if record.get("expected_signal") == "not_covered"
            else str(record.get("expected_signal"))
        ),
        engine=engine,
    )


def _validate_proof_projection(
    record: Mapping[str, Any],
    engine: EuclidEngine,
) -> list[dict[str, Any]]:
    if PROOF_PROJECTION_FIELD not in record:
        return []

    case_id = str(record.get("case_id"))
    stored = record.get(PROOF_PROJECTION_FIELD)
    if not isinstance(stored, Mapping):
        return [
            _issue(
                "PROOF_PROJECTION_SHAPE_INVALID",
                "proof_projection must be an object",
                case_id=case_id,
            )
        ]

    issues: list[dict[str, Any]] = []
    if stored.get("schema_version") != PROOF_PROJECTION_SCHEMA:
        issues.append(
            _issue(
                "PROOF_PROJECTION_SHAPE_INVALID",
                "proof_projection schema_version is invalid",
                case_id=case_id,
            )
        )
    projection = _project_record(record, engine)
    if projection.is_hold:
        issues.append(
            _issue(
                "PROOF_PROJECTION_HOLD",
                "proof projection did not produce a unique, blind-consistent case type",
                case_id=case_id,
                reasons=list(projection.hold_reasons),
                available_case_types=list(projection.available_case_types),
            )
        )
        return issues

    expected_signal = str(record.get("expected_signal"))
    expected_case_signal = "unknown" if expected_signal == "not_covered" else expected_signal
    if projection.derived_case_type != expected_case_signal:
        issues.append(
            _issue(
                "PROOF_DERIVED_CASE_TYPE_MISMATCH",
                "proof projection case type differs from the blind signal",
                case_id=case_id,
                derived=projection.derived_case_type,
                blind=expected_signal,
            )
        )
    observed_required = _fact_ids(record.get("required_model_facts", []))
    if list(projection.required_fact_ids) != observed_required:
        issues.append(
            _issue(
                "PROOF_REQUIRED_FACTS_MISMATCH",
                "required_model_facts do not match the minimal proof closure",
                case_id=case_id,
                expected=list(projection.required_fact_ids),
                observed=observed_required,
            )
        )
    observed_optional = _fact_ids(record.get("optional_observation_facts", []))
    projected_optional = _fact_ids(projection.optional_facts)
    if projected_optional != observed_optional:
        issues.append(
            _issue(
                "PROOF_OPTIONAL_FACTS_MISMATCH",
                "optional_observation_facts must equal accepted facts minus required facts",
                case_id=case_id,
                expected=projected_optional,
                observed=observed_optional,
            )
        )
    observed_rules = sorted(
        str(item)
        for item in record.get("expected_case_type_rule_ids", [])
        if isinstance(item, str)
    )
    if list(projection.case_type_rule_ids) != observed_rules:
        issues.append(
            _issue(
                "PROOF_RULE_IDS_MISMATCH",
                "expected_case_type_rule_ids do not match the proof closure",
                case_id=case_id,
                expected=list(projection.case_type_rule_ids),
                observed=observed_rules,
            )
        )
    expected_payload = projection.to_payload()
    for key in (
        "status",
        "derived_case_type",
        "case_type_rule_ids",
        "required_fact_ids",
        "available_case_types",
        "blind_signal",
        "blind_signal_matches",
        "hold_reasons",
    ):
        if stored.get(key) != expected_payload.get(key):
            issues.append(
                _issue(
                    "PROOF_PROJECTION_PAYLOAD_MISMATCH",
                    f"proof_projection.{key} is stale",
                    case_id=case_id,
                    field=key,
                    expected=expected_payload.get(key),
                    observed=stored.get(key),
                )
            )
    return issues


def validate_derived_gold(record: dict[str, Any], engine: EuclidEngine | None = None) -> list[dict[str, Any]]:
    engine = engine or EuclidEngine("native")
    case_id = str(record.get("case_id"))
    issues = _validate_expected_facts(record)
    projection_issues = _validate_proof_projection(record, engine)
    issues.extend(projection_issues)
    if any(item.get("code") == "PROOF_PROJECTION_HOLD" for item in projection_issues):
        return issues

    expected_fields = set(record)
    required_expected_fields = (
        EXPECTED_V2_FIELDS
        if record.get("gold_contract_version") == GOLD_CONTRACT_VERSION
        else EXPECTED_FIELDS
    )
    missing_fields = sorted(set(required_expected_fields) - expected_fields)
    if missing_fields:
        issues.append(_issue("MISSING_EXPECTED_FIELDS", f"missing fields {missing_fields}", case_id=case_id))

    expected_signal = str(record.get("expected_signal"))
    expected_case_signal = "unknown" if expected_signal == "not_covered" else expected_signal
    relation = str(record.get("expected_relation_presence"))
    coverage = str(record.get("expected_coverage_state"))
    if expected_signal == "neutral" and (relation != "none" or coverage != "covered"):
        issues.append(_issue("NEUTRAL_CONTRACT_MISMATCH", "neutral requires relation none and coverage covered", case_id=case_id))
    if expected_signal != "neutral" and relation == "none":
        issues.append(_issue("RELATION_NONE_WITHOUT_NEUTRAL", "relation_presence=none requires neutral", case_id=case_id))
    if coverage == "not_covered":
        required_public_signal = (
            "not_covered" if _uses_public_not_covered(record) else "unknown"
        )
        if expected_signal != required_public_signal:
            issues.append(
                _issue(
                    "COVERAGE_SIGNAL_MISMATCH",
                    f"coverage not_covered requires public signal {required_public_signal}",
                    case_id=case_id,
                )
            )
    reason = _expected_reason(record)
    if record.get("expected_signal_reason") != reason:
        issues.append(
            _issue(
                "REASON_MISMATCH",
                "expected_signal_reason is inconsistent with signal/coverage/findings",
                case_id=case_id,
                expected=reason,
                observed=record.get("expected_signal_reason"),
            )
        )

    try:
        facts, extra = _facts_for_engine(record)
        compiled = compile_case_ir(
            case_id=case_id,
            relation_presence=relation,
            facts=facts,
            extra_facts=extra,
            query=query_case_type(case_id),
        )
        check = engine.check(compiled)
        if not check.valid:
            issues.append(_issue("RULESET_SCHEMA_ERROR", "; ".join(check.errors), case_id=case_id))
            return issues
        derived = _solution_case_types(engine.reason(compiled))
    except Exception as exc:
        issues.append(_issue("RULE_DERIVATION_EXCEPTION", str(exc), case_id=case_id))
        return issues

    if expected_signal in {"neutral", "love2_signal", "hate2_signal", "absent"}:
        if expected_signal not in derived:
            issues.append(
                _issue(
                    "SIGNAL_NOT_DERIVED",
                    f"declared facts do not derive expected signal {expected_signal}",
                    case_id=case_id,
                    derived=sorted(derived),
                )
            )
    elif derived and expected_case_signal not in derived:
        issues.append(
            _issue(
                "UNKNOWN_SIGNAL_CONFLICT",
                "declared facts derive a definite signal incompatible with expected unknown",
                case_id=case_id,
                derived=sorted(derived),
            )
        )

    declared_rules = {str(item) for item in record.get("expected_case_type_rule_ids", []) if isinstance(item, str)}
    unknown_rules = sorted(declared_rules - KNOWN_RULE_IDS)
    if unknown_rules:
        issues.append(_issue("UNKNOWN_CASE_TYPE_RULE_ID", f"unknown rule IDs {unknown_rules}", case_id=case_id))
    if expected_case_signal in derived:
        if declared_rules and not (declared_rules & derived[expected_case_signal]):
            issues.append(
                _issue(
                    "CASE_TYPE_RULE_IDS_MISMATCH",
                    "case type rule IDs do not match the derived case-type proof",
                    case_id=case_id,
                    expected=sorted(declared_rules),
                    derived=sorted(derived[expected_case_signal]),
                )
            )

    findings = record.get("expected_findings")
    if not isinstance(findings, list):
        issues.append(_issue("MISSING_FINDINGS", "expected_findings must be a list", case_id=case_id))
    else:
        finding_names: set[str] = set()
        for finding in findings:
            if not isinstance(finding, dict):
                issues.append(_issue("INVALID_FINDING", "finding must be an object", case_id=case_id))
                continue
            name = str(finding.get("name", ""))
            if name in finding_names:
                issues.append(_issue("DUPLICATE_FINDING", f"duplicate finding {name}", case_id=case_id))
            finding_names.add(name)
            issues.extend(_validate_finding(record, finding, engine, compiled))
    return issues


def _audit_case_ids(rows: list[dict[str, Any]], manifest: dict[str, Any]) -> dict[str, Any]:
    ids = [str(row.get("case_id")) for row in rows]
    scheme = manifest.get("case_id_scheme")
    issues: list[dict[str, Any]] = []
    if scheme != OPAQUE_CASE_ID_SCHEME:
        issues.append(
            _issue(
                "CASE_ID_SCHEME_NOT_OPAQUE",
                "split manifest does not declare an opaque case-id scheme",
            )
        )
    mismatched = [case_id for case_id in ids if not OPAQUE_CASE_ID_PATTERN.fullmatch(case_id)]
    if mismatched:
        issues.append(
            _issue(
                "CASE_ID_NOT_OPAQUE",
                "case IDs do not match the declared opaque hash format",
                case_ids=mismatched[:10],
                count=len(mismatched),
            )
        )
    order_purity: dict[str, float | None] = {split: None for split in SPLITS}
    sequential_blocks: dict[str, list[dict[str, Any]]] = {split: [] for split in SPLITS}
    opaque_ids = scheme == OPAQUE_CASE_ID_SCHEME and not mismatched
    if opaque_ids:
        return {
            "offending_signal": None,
            "issues": issues,
            "case_id_scheme": scheme,
            "adjacency_purity": order_purity,
            "class_ranges": sequential_blocks,
        }
    for split in SPLITS:
        split_rows = [row for row in rows if row.get("split") == split]
        numeric: list[tuple[int, str]] = []
        for row in split_rows:
            match = re.search(r"(\d+)$", str(row.get("case_id")))
            if match:
                numeric.append((int(match.group(1)), str(row.get("expected_signal"))))
        numeric.sort()
        if len(numeric) > 1:
            same = sum(1 for left, right in zip(numeric, numeric[1:]) if left[1] == right[1])
            order_purity[split] = round(same / (len(numeric) - 1), 6)
        else:
            order_purity[split] = None
        blocks: dict[str, list[int]] = defaultdict(list)
        for number, signal in numeric:
            blocks[signal].append(number)
        sequential_blocks[split] = [
            {"signal": signal, "min": min(values), "max": max(values), "count": len(values)}
            for signal, values in sorted(blocks.items())
        ]
        if order_purity[split] is not None and order_purity[split] >= 0.8:
            issues.append(
                _issue(
                    "CASE_ID_CLASS_ORDER_LEAK",
                    "numeric case IDs are arranged in near-contiguous class blocks",
                    split=split,
                    adjacency_purity=order_purity[split],
                    blocks=sequential_blocks[split],
                )
            )
    return {
        "offending_signal": None,
        "issues": issues,
        "case_id_scheme": scheme,
        "adjacency_purity": order_purity,
        "class_ranges": sequential_blocks,
    }


def _audit_family_isolation(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_family: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        by_family[str(row.get("scenario_family"))][str(row.get("split"))] += 1
    overlaps = {
        family: dict(sorted(counts.items()))
        for family, counts in sorted(by_family.items())
        if len(counts) > 1
    }
    issues = [
        _issue(
            "FAMILY_CROSSES_SPLITS",
            "scenario family appears in more than one split",
            family=family,
            split_counts=counts,
        )
        for family, counts in overlaps.items()
    ]
    return {
        "isolated": not overlaps,
        "overlaps": overlaps,
        "issues": issues,
    }


def _audit_model_contract(
    rows: list[dict[str, Any]],
    manifest: dict[str, Any],
    request_builder: Callable[[dict[str, Any]], dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    contract = manifest.get("request_contract")
    if not isinstance(contract, dict):
        return [_issue("MISSING_REQUEST_CONTRACT", "split manifest has no request contract")]
    excluded = set(contract.get("excluded_gold_fields", []))
    missing_excluded = sorted(set(EXPECTED_FIELDS) - excluded)
    if missing_excluded:
        issues.append(_issue("GOLD_FIELDS_NOT_EXCLUDED", f"request contract does not exclude {missing_excluded}"))
    visible = set(contract.get("visible_fields", []))
    leaked_visible = sorted(visible & set(EXPECTED_FIELDS))
    if leaked_visible:
        issues.append(_issue("GOLD_FIELDS_VISIBLE", f"request contract exposes {leaked_visible}"))
    if request_builder is None:
        return issues
    forbidden_keys = set(EXPECTED_FIELDS) | {"evidence_spans", "scenario_family", "split", "synthetic"} | {
        "expected_case_type_rule_ids",
        "expected_signal_reason",
    }
    for row in rows:
        request = request_builder(row)
        leaked: list[str] = []
        stack = [request]
        while stack:
            value = stack.pop()
            if isinstance(value, dict):
                for key, child in value.items():
                    if str(key) in forbidden_keys or str(key).startswith("expected_"):
                        leaked.append(str(key))
                    stack.append(child)
            elif isinstance(value, list):
                stack.extend(value)
        if leaked:
            issues.append(
                _issue(
                    "MODEL_INPUT_GOLD_LEAK",
                    "model request exposes gold or split fields",
                    case_id=row.get("case_id"),
                    fields=sorted(set(leaked)),
                )
            )
    return issues


def _audit_adjudication_split(
    *,
    split: str,
    cases: list[dict[str, Any]],
    adjudication: list[dict[str, Any]],
    resolved: list[dict[str, Any]],
    blind_manifest: dict[str, Any] | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    case_by_id = {str(row.get("case_id")): row for row in cases}
    adjudication_by_id = {str(row.get("case_id")): row for row in adjudication}
    resolved_by_id = {str(row.get("case_id")): row for row in resolved}
    resolved_ids = {str(row.get("case_id")) for row in resolved}
    expected_ids = set(case_by_id)

    adjudication_id_counts = Counter(str(row.get("case_id")) for row in adjudication)
    duplicate_adjudication_ids = sorted(
        case_id for case_id, count in adjudication_id_counts.items() if count > 1
    )
    if duplicate_adjudication_ids:
        issues.append(_issue("ADJUDICATION_DUPLICATE_CASE_ID", "adjudication contains duplicate case IDs", split=split))
    resolved_id_counts = Counter(str(row.get("case_id")) for row in resolved)
    duplicate_resolved_ids = sorted(
        case_id for case_id, count in resolved_id_counts.items() if count > 1
    )
    if duplicate_resolved_ids:
        issues.append(
            _issue(
                "RESOLVED_DUPLICATE_CASE_ID",
                "resolved file contains duplicate case IDs",
                split=split,
                case_ids=duplicate_resolved_ids,
            )
        )
    if set(adjudication_by_id) != expected_ids:
        issues.append(
            _issue(
                "ADJUDICATION_CASE_COVERAGE_MISMATCH",
                "adjudication does not cover each split case exactly once",
                split=split,
                missing=sorted(expected_ids - set(adjudication_by_id)),
                extra=sorted(set(adjudication_by_id) - expected_ids),
            )
        )

    status_counts: Counter[str] = Counter()
    hold_case_ids: list[str] = []
    resolved_from_adjudication: set[str] = set()
    initial_mismatch_all: list[str] = []
    initial_mismatch_resolved: list[str] = []
    initial_label_mismatches: list[str] = []
    matches_initial_flag_mismatches: list[str] = []
    missing_hold_reasons: list[str] = []
    agreement_count = 0
    independent_agreement_count = 0
    pair_matches = {(0, 1): 0, (0, 2): 0, (1, 2): 0}
    pair_denominators = {(0, 1): 0, (0, 2): 0, (1, 2): 0}
    second_review_cases = 0
    three_review_cases = 0
    rows_with_three_labels = 0
    for case_id, row in adjudication_by_id.items():
        status = str(row.get("status"))
        case = case_by_id.get(case_id, {})
        status_counts[status] += 1
        if status not in {"resolved", "hold"}:
            issues.append(_issue("ADJUDICATION_STATUS_INVALID", f"invalid adjudication status {status!r}", split=split, case_id=case_id))
        if status == "hold":
            hold_case_ids.append(case_id)
            if not row.get("hold_reasons"):
                missing_hold_reasons.append(case_id)
        elif status == "resolved":
            resolved_from_adjudication.add(case_id)

        source_initial_pair = (
            case.get("expected_relation_presence"),
            case.get("expected_signal"),
        )
        recorded_initial_pair = (
            row.get("initial_relation_presence"),
            row.get("initial_signal"),
        )
        adjudicated_pair = (row.get("relation_presence"), row.get("signal"))
        if recorded_initial_pair != source_initial_pair:
            initial_label_mismatches.append(case_id)
        if adjudicated_pair != source_initial_pair:
            initial_mismatch_all.append(case_id)
            if status == "resolved":
                initial_mismatch_resolved.append(case_id)
        matches_initial = status == "resolved" and adjudicated_pair == source_initial_pair
        recorded_matches_initial = row.get("matches_initial")
        if not isinstance(recorded_matches_initial, bool) or recorded_matches_initial != matches_initial:
            matches_initial_flag_mismatches.append(case_id)

        labels = row.get("blind_labels")
        if (
            not isinstance(labels, list)
            or len(labels) != 3
            or any(not isinstance(item, Mapping) for item in labels)
        ):
            issues.append(
                _issue("REVIEW_LABEL_COVERAGE_MISMATCH", "adjudication row must contain exactly three blind labels", split=split, case_id=case_id)
            )
            labels = labels if isinstance(labels, list) else []
        else:
            rows_with_three_labels += 1
        normalized_labels = [
            (str(item.get("relation_presence")), str(item.get("signal")))
            for item in labels
            if isinstance(item, Mapping)
        ]
        for left, right in pair_matches:
            if left < len(normalized_labels) and right < len(normalized_labels):
                pair_denominators[(left, right)] += 1
                pair_matches[(left, right)] += int(
                    normalized_labels[left] == normalized_labels[right]
                )
        hashes = row.get("review_hashes")
        if not isinstance(hashes, list) or len(hashes) != 3:
            issues.append(
                _issue(
                    "REVIEW_HASH_COVERAGE_MISMATCH",
                    "adjudication row must bind exactly three reviewer files",
                    split=split,
                    case_id=case_id,
                )
            )
            hashes = hashes if isinstance(hashes, list) else []
        distinct_hashes = len({str(item) for item in hashes}) if isinstance(hashes, list) else 0
        if len(normalized_labels) == 3 and len(set(normalized_labels)) == 1:
            agreement_count += 1
            if distinct_hashes >= 3:
                independent_agreement_count += 1
        if distinct_hashes >= 2:
            second_review_cases += 1
        if distinct_hashes >= 3:
            three_review_cases += 1
    if missing_hold_reasons:
        issues.append(
            _issue(
                "HOLD_WITHOUT_REASON",
                "hold rows must preserve a reason",
                split=split,
                case_ids=missing_hold_reasons,
            )
        )
    if initial_label_mismatches:
        issues.append(
            _issue(
                "ADJUDICATION_INITIAL_LABEL_MISMATCH",
                "adjudication initial labels do not match the source split data",
                split=split,
                count=len(initial_label_mismatches),
                case_ids=initial_label_mismatches,
            )
        )
    if matches_initial_flag_mismatches:
        issues.append(
            _issue(
                "MATCHES_INITIAL_FLAG_MISMATCH",
                "matches_initial does not match the adjudicated and source labels",
                split=split,
                count=len(matches_initial_flag_mismatches),
                case_ids=matches_initial_flag_mismatches,
            )
        )
    if resolved_ids != resolved_from_adjudication:
        issues.append(
            _issue(
                "RESOLVED_FILE_SET_MISMATCH",
                "resolved file does not exactly match adjudication-resolved case IDs",
                split=split,
                missing_in_resolved=sorted(resolved_from_adjudication - resolved_ids),
                extra_in_resolved=sorted(resolved_ids - resolved_from_adjudication),
            )
        )
    resolved_label_mismatches: list[str] = []
    for case_id in sorted(resolved_ids & resolved_from_adjudication):
        adjudication_row = adjudication_by_id[case_id]
        resolved_row = resolved_by_id[case_id]
        adjudicated_pair = (
            adjudication_row.get("relation_presence"),
            adjudication_row.get("signal"),
        )
        resolved_pair = (
            resolved_row.get("expected_relation_presence"),
            resolved_row.get("expected_signal"),
        )
        if resolved_pair != adjudicated_pair:
            resolved_label_mismatches.append(case_id)
    if resolved_label_mismatches:
        issues.append(
            _issue(
                "RESOLVED_LABEL_MISMATCH",
                "resolved file labels do not match adjudication decisions",
                split=split,
                count=len(resolved_label_mismatches),
                case_ids=resolved_label_mismatches,
            )
        )
    blind_corrections: list[dict[str, Any]] = []
    for case_id in sorted(initial_mismatch_resolved):
        adjudication_row = adjudication_by_id[case_id]
        correction_core = {
            "case_id": case_id,
            "split": split,
            "initial_labels": {
                "relation_presence": adjudication_row.get("initial_relation_presence"),
                "signal": adjudication_row.get("initial_signal"),
            },
            "blind_labels": adjudication_row.get("blind_labels"),
            "decision_rule": adjudication_row.get("decision_rule"),
            "resolved_labels": {
                "relation_presence": adjudication_row.get("relation_presence"),
                "signal": adjudication_row.get("signal"),
            },
            "review_hashes": adjudication_row.get("review_hashes"),
        }
        blind_corrections.append(
            {
                **correction_core,
                "correction_sha256": _canonical_sha(correction_core),
            }
        )

    # An initial generator label is not an immutable outcome. A resolved blind
    # majority may correct it when the resolved gold still recomputes from the
    # source-backed facts. Derived-gold validation runs separately below.
    if len(resolved) != status_counts["resolved"]:
        issues.append(
            _issue(
                "RESOLVED_COUNT_MISMATCH",
                "resolved row count does not match adjudication status counts",
                split=split,
                adjudication_resolved=status_counts["resolved"],
                resolved_file_rows=len(resolved),
            )
        )
    if blind_manifest is not None:
        if blind_manifest.get("case_count") != len(cases):
            issues.append(_issue("BLIND_MANIFEST_CASE_COUNT_MISMATCH", "blind manifest case_count is stale", split=split))
        if blind_manifest.get("resolved_count") != status_counts["resolved"]:
            issues.append(_issue("BLIND_MANIFEST_RESOLVED_COUNT_MISMATCH", "blind manifest resolved_count is stale", split=split))
        if blind_manifest.get("hold_count") != status_counts["hold"]:
            issues.append(_issue("BLIND_MANIFEST_HOLD_COUNT_MISMATCH", "blind manifest hold_count is stale", split=split))
        manifest_mismatches = sorted(str(item) for item in blind_manifest.get("initial_mismatch_case_ids", []))
        if manifest_mismatches != sorted(initial_mismatch_resolved):
            issues.append(
                _issue(
                    "BLIND_MANIFEST_INITIAL_MISMATCH_IDS_STALE",
                    "blind manifest initial-mismatch IDs do not match resolved mismatches",
                    split=split,
                )
            )
        manifest_files = blind_manifest.get("files")
        review_files = manifest_files.get("reviews", []) if isinstance(manifest_files, Mapping) else []
        review_hashes = [
            str(item.get("sha256")) for item in review_files if isinstance(item, Mapping) and item.get("sha256")
        ]
        if len(review_hashes) < 3:
            issues.append(_issue("REVIEWER_COUNT_BELOW_THREE", "fewer than three reviewer files are registered", split=split))
        elif len(set(review_hashes)) < 3:
            issues.append(
                _issue(
                    "REVIEW_CONTEXT_DUPLICATE_HASH",
                    "reviewer files are not independent because their hashes duplicate",
                    split=split,
                    distinct_hashes=len(set(review_hashes)),
                )
            )

    total = len(cases)
    adjudication_resolved_count = len(resolved_from_adjudication)
    resolved_ratio = adjudication_resolved_count / total if total else None
    minimum_second_review = math.ceil(total * 0.20)
    if second_review_cases < minimum_second_review:
        issues.append(
            _issue(
                "SECOND_REVIEW_COVERAGE_BELOW_20_PERCENT",
                "fewer than 20% of cases have a second independent review",
                split=split,
                observed=second_review_cases,
                required=minimum_second_review,
            )
        )
    expected_signal_classes = (
        SIGNAL_CLASSES
        if any(_uses_public_not_covered(case) for case in cases)
        else LEGACY_SIGNAL_CLASSES
    )
    resolved_signal_support = Counter(str(row.get("expected_signal")) for row in resolved)
    resolved_coverage_support = Counter(str(row.get("expected_coverage_state")) for row in resolved)
    if split == "holdout":
        if resolved_ratio is None or resolved_ratio < 0.95:
            issues.append(
                _issue(
                    "HOLDOUT_RESOLVED_RATIO_BELOW_G5",
                    "holdout resolved/total must be at least 95%",
                    split=split,
                    resolved=adjudication_resolved_count,
                    total=total,
                    observed_ratio=resolved_ratio,
                )
            )
        for signal in expected_signal_classes:
            if resolved_signal_support[signal] < 10:
                issues.append(
                    _issue(
                        "HOLDOUT_CLASS_SUPPORT_BELOW_G5",
                        f"resolved holdout support for {signal} is below 10",
                        split=split,
                        class_name=signal,
                        observed=resolved_signal_support[signal],
                        required=10,
                    )
                )
        for coverage_state in COVERAGE_CLASSES:
            if resolved_coverage_support[coverage_state] < 5:
                issues.append(
                    _issue(
                        "HOLDOUT_COVERAGE_SUPPORT_BELOW_G5",
                        f"resolved holdout support for coverage_state={coverage_state} is below 5",
                        split=split,
                        coverage_state=coverage_state,
                        observed=resolved_coverage_support[coverage_state],
                        required=5,
                    )
                )
    agreement = {
        "three_way_count": agreement_count,
        "three_way_independent_count": independent_agreement_count,
        "three_way": _ratio(agreement_count, total),
        "three_way_independent": _ratio(independent_agreement_count, total),
        "pairwise": {
            f"{left + 1}-{right + 1}": _ratio(pair_matches[(left, right)], pair_denominators[(left, right)])
            for left, right in pair_matches
        },
        "pairwise_counts": {
            f"{left + 1}-{right + 1}": pair_matches[(left, right)]
            for left, right in pair_matches
        },
        "pairwise_denominators": {
            f"{left + 1}-{right + 1}": pair_denominators[(left, right)]
            for left, right in pair_matches
        },
    }
    return issues, {
        "case_count": total,
        "adjudication_count": len(adjudication),
        "total_denominator": total,
        "resolved_denominator": adjudication_resolved_count,
        "hold_denominator": status_counts["hold"],
        "resolved_file_row_count": len(resolved),
        "status_counts": dict(sorted(status_counts.items())),
        "hold_case_ids": sorted(hold_case_ids),
        "missing_hold_reason_case_ids": sorted(missing_hold_reasons),
        "resolved_ratio": resolved_ratio,
        "hold_rate": _ratio(status_counts["hold"], total),
        "initial_mismatch_all_count": len(initial_mismatch_all),
        "initial_mismatch_all_case_ids": sorted(initial_mismatch_all),
        "initial_mismatch_resolved_count": len(initial_mismatch_resolved),
        "initial_mismatch_resolved_case_ids": sorted(initial_mismatch_resolved),
        "blind_corrections": blind_corrections,
        "reviewer_agreement": agreement,
        "agreement_denominator": total,
        "three_label_case_count": rows_with_three_labels,
        "second_review_count": second_review_cases,
        "second_review_coverage": _ratio(second_review_cases, total),
        "three_review_count": three_review_cases,
        "three_review_coverage": _ratio(three_review_cases, total),
        "second_review_denominator": total,
        "second_review_required": minimum_second_review,
        "support_denominator": total,
        "resolved_class_support": {
            signal: resolved_signal_support[signal]
            for signal in expected_signal_classes
        },
        "resolved_coverage_support": {
            coverage_state: resolved_coverage_support[coverage_state]
            for coverage_state in COVERAGE_CLASSES
        },
    }


def _audit_blind(
    data_dir: Path,
    blind_dir: Path,
    rows_by_split: dict[str, list[dict[str, Any]]],
    *,
    engine: EuclidEngine,
    validate_derivations: bool,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for split in SPLITS:
        expected_ref = BLIND_ADJUDICATION_FILES[split]
        adjudication_path = blind_dir / expected_ref
        resolved_path = blind_dir / f"{split}_resolved.jsonl"
        manifest_path = blind_dir / f"{split}_manifest.json"
        adjudication: list[dict[str, Any]] = []
        if not adjudication_path.exists():
            issues.append(_issue("MISSING_ADJUDICATION_FILE", f"missing {adjudication_path}", split=split))
        else:
            adjudication = read_jsonl(adjudication_path)
        resolved: list[dict[str, Any]] = []
        if not resolved_path.exists():
            issues.append(_issue("MISSING_RESOLVED_FILE", f"missing {resolved_path}", split=split))
        else:
            resolved = read_jsonl(resolved_path)
        split_ids = {str(row.get("case_id")) for row in rows_by_split[split]}
        refs = Counter(str(row.get("blind_adjudication_ref")) for row in resolved)
        wrong_refs = {ref: count for ref, count in refs.items() if Path(ref).name != expected_ref}
        if wrong_refs:
            issues.append(
                _issue(
                    "BLIND_ADJUDICATION_REF_MISMATCH",
                    f"resolved rows must reference {expected_ref}",
                    split=split,
                    observed=wrong_refs,
                )
            )
        foreign = sorted(str(row.get("case_id")) for row in resolved if str(row.get("case_id")) not in split_ids)
        if foreign:
            issues.append(_issue("RESOLVED_CASE_WRONG_SPLIT", "resolved rows contain cases from another split", split=split, case_ids=foreign[:10]))
        for row in resolved:
            if row.get("split") != split:
                issues.append(
                    _issue("RESOLVED_SPLIT_FIELD_MISMATCH", "resolved row split field is incorrect", split=split, case_id=row.get("case_id"))
                )
            if validate_derivations:
                issues.extend(validate_derived_gold(row, engine))
        blind_manifest: dict[str, Any] | None = None
        if not manifest_path.exists():
            issues.append(_issue("MISSING_BLIND_MANIFEST", f"missing {manifest_path}", split=split))
        else:
            blind_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest_files = blind_manifest.get("files")
            file_refs = manifest_files if isinstance(manifest_files, Mapping) else {}
            for role, expected_name in (
                ("cases", f"{split}.jsonl"),
                ("adjudication", expected_ref),
                ("resolved_cases", f"{split}_resolved.jsonl"),
            ):
                record = file_refs.get(role)
                if not isinstance(record, dict):
                    issues.append(_issue("BLIND_MANIFEST_FILE_MISSING", f"blind manifest has no {role}", split=split))
                    continue
                path = data_dir / expected_name if role == "cases" else blind_dir / expected_name
                if not path.exists():
                    issues.append(_issue("BLIND_MANIFEST_TARGET_MISSING", f"blind manifest target {path} does not exist", split=split))
                    continue
                if record.get("sha256") != _digest(path):
                    issues.append(_issue("BLIND_MANIFEST_HASH_MISMATCH", f"blind manifest {role} hash is stale", split=split))
            review_records = file_refs.get("reviews", [])
            if not isinstance(review_records, list):
                issues.append(_issue("BLIND_MANIFEST_REVIEWS_INVALID", "review inventory must be an array", split=split))
            else:
                for review_index, record in enumerate(review_records, 1):
                    if not isinstance(record, dict) or not isinstance(record.get("path"), str):
                        issues.append(_issue("BLIND_MANIFEST_REVIEW_MISSING", f"review {review_index} has no path", split=split))
                        continue
                    review_path = _resolve_manifest_reference(
                        record["path"], data_dir, blind_dir
                    )
                    if not review_path.exists():
                        issues.append(_issue("REVIEW_FILE_MISSING", f"review file {review_path} does not exist", split=split))
                    elif record.get("sha256") != _digest(review_path):
                        issues.append(_issue("REVIEW_FILE_HASH_MISMATCH", f"review {review_index} hash is stale", split=split))
        if adjudication:
            adjudication_issues, adjudication_summary = _audit_adjudication_split(
                split=split,
                cases=rows_by_split[split],
                adjudication=adjudication,
                resolved=resolved,
                blind_manifest=blind_manifest,
            )
            issues.extend(adjudication_issues)
            summary[split] = {
                **adjudication_summary,
                "rows": len(resolved),
                "expected_ref": expected_ref,
                "observed_refs": dict(refs),
            }
        else:
            summary[split] = {
                "rows": len(resolved),
                "expected_ref": expected_ref,
                "observed_refs": dict(refs),
                "total_denominator": len(rows_by_split[split]),
                "resolved_denominator": None,
                "hold_denominator": None,
            }
    return issues, summary


def _audit_fact_event_layer(
    data_dir: Path,
    blind_dir: Path,
    *,
    engine: EuclidEngine,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Audit the independent fact/event layer when its manifest is present."""

    manifest_path = blind_dir / "fact_event_manifest.json"
    if not manifest_path.is_file():
        return [], {"present": False}
    issues: list[dict[str, Any]] = []
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    def manifest_path(raw_path: Any) -> Path:
        path = Path(str(raw_path))
        return path if path.is_absolute() else (data_dir / path).resolve()

    if manifest.get("schema_version") != "pol2-fact-event-layer-manifest-v1":
        issues.append(
            _issue(
                "FACT_EVENT_MANIFEST_SCHEMA_MISMATCH",
                "fact/event manifest schema is invalid",
            )
        )
    if manifest.get("complete") is not True:
        issues.append(
            _issue(
                "FACT_EVENT_LAYER_INCOMPLETE",
                "fact/event layer is not complete",
                errors=manifest.get("errors", []),
            )
        )
    expected_rules_sha = hashlib.sha256(
        "\n".join((*VOCAB_RULES, *CORE_RULES)).encode("utf-8")
    ).hexdigest()
    if manifest.get("runtime_rules_sha256") != expected_rules_sha:
        issues.append(
            _issue(
                "FACT_EVENT_RULES_HASH_MISMATCH",
                "fact/event manifest runtime rule hash is stale",
            )
        )
    protocol = manifest.get("review_protocol")
    if not isinstance(protocol, Mapping):
        issues.append(_issue("FACT_EVENT_PROTOCOL_MISSING", "review protocol is not registered"))
    else:
        protocol_path = manifest_path(protocol.get("path"))
        if not protocol_path.is_file() or protocol.get("sha256") != _digest(protocol_path):
            issues.append(
                _issue("FACT_EVENT_PROTOCOL_HASH_MISMATCH", "review protocol hash is invalid")
            )

    split_summary: dict[str, Any] = {}
    splits = manifest.get("splits")
    if not isinstance(splits, Mapping) or set(splits) != {"development", "calibration"}:
        issues.append(
            _issue(
                "FACT_EVENT_SPLIT_COVERAGE_MISMATCH",
                "fact/event manifest must cover development and calibration",
            )
        )
        splits = {}
    for split in ("development", "calibration"):
        payload = splits.get(split)
        if not isinstance(payload, Mapping):
            continue
        role_paths: dict[str, Path] = {}
        for role in (
            "source",
            "input",
            "adjudication",
            "accepted",
            "gold",
            "materialization_report",
        ):
            entry = payload.get(role)
            if not isinstance(entry, Mapping):
                issues.append(
                    _issue(
                        "FACT_EVENT_MANIFEST_FILE_MISSING",
                        f"fact/event manifest has no {role} entry",
                        split=split,
                    )
                )
                continue
            path = (
                data_dir / f"{split}.jsonl"
                if role == "source"
                else manifest_path(entry.get("path"))
            )
            role_paths[role] = path
            if not path.is_file():
                issues.append(
                    _issue(
                        "FACT_EVENT_MANIFEST_FILE_MISSING",
                        f"fact/event manifest target {role} does not exist",
                        split=split,
                    )
                )
            elif entry.get("sha256") != _digest(path):
                issues.append(
                    _issue(
                        "FACT_EVENT_MANIFEST_HASH_MISMATCH",
                        f"fact/event manifest {role} hash is stale",
                        split=split,
                    )
                )
        source_path = role_paths.get("source")
        if source_path is not None and source_path.resolve() != (data_dir / f"{split}.jsonl").resolve():
            issues.append(
                _issue(
                    "FACT_EVENT_SOURCE_MISMATCH",
                    "fact/event source must be the split dataset file",
                    split=split,
                )
            )

        normalized_review_hashes: list[str] = []
        normalized_reviews = payload.get("normalized_reviews")
        if not isinstance(normalized_reviews, Mapping) or len(normalized_reviews) != 3:
            issues.append(
                _issue(
                    "FACT_EVENT_REVIEWER_COUNT_INVALID",
                    "fact/event layer requires three normalized reviewers",
                    split=split,
                )
            )
        else:
            for reviewer, entry in sorted(normalized_reviews.items()):
                if not isinstance(entry, Mapping):
                    issues.append(
                        _issue(
                            "FACT_EVENT_REVIEW_INVALID",
                            "fact/event review entry is invalid",
                            split=split,
                            reviewer=reviewer,
                        )
                    )
                    continue
                path = manifest_path(entry.get("path"))
                if not path.is_file() or entry.get("sha256") != _digest(path):
                    issues.append(
                        _issue(
                            "FACT_EVENT_REVIEW_HASH_MISMATCH",
                            "fact/event review hash is invalid",
                            split=split,
                            reviewer=reviewer,
                        )
                    )
                else:
                    normalized_review_hashes.append(_digest(path))
            if len(set(normalized_review_hashes)) != 3:
                issues.append(
                    _issue(
                        "FACT_EVENT_REVIEWS_NOT_INDEPENDENT",
                        "normalized fact/event reviews are not distinct",
                        split=split,
                    )
                )

        for collection_name in ("raw_reviews", "normalization_reports"):
            collection = payload.get(collection_name)
            if not isinstance(collection, Mapping) or len(collection) != 3:
                issues.append(
                    _issue(
                        "FACT_EVENT_REVIEW_INVALID",
                        f"fact/event {collection_name} inventory is invalid",
                        split=split,
                    )
                )
                continue
            for item_name, entry in sorted(collection.items()):
                if not isinstance(entry, Mapping):
                    issues.append(
                        _issue(
                            "FACT_EVENT_REVIEW_INVALID",
                            f"fact/event {collection_name} entry is invalid",
                            split=split,
                            item=item_name,
                        )
                    )
                    continue
                path = manifest_path(entry.get("path"))
                if not path.is_file() or entry.get("sha256") != _digest(path):
                    issues.append(
                        _issue(
                            "FACT_EVENT_REVIEW_HASH_MISMATCH",
                            f"fact/event {collection_name} hash is invalid",
                            split=split,
                            item=item_name,
                        )
                    )

        counts = payload.get("counts")
        if not isinstance(counts, Mapping) or counts.get("cases") != 77 or counts.get("resolved") != 77 or counts.get("hold") != 0:
            issues.append(
                _issue(
                    "FACT_EVENT_COUNT_MISMATCH",
                    "fact/event layer must resolve all 77 cases",
                    split=split,
                )
            )
        materialization_path = role_paths.get("materialization_report")
        if materialization_path is not None and materialization_path.is_file():
            materialization = json.loads(materialization_path.read_text(encoding="utf-8"))
            if (
                materialization.get("input_cases") != 77
                or materialization.get("materialized") != 77
                or materialization.get("hold") != 0
            ):
                issues.append(
                    _issue(
                        "FACT_EVENT_MATERIALIZATION_NOT_COMPLETE",
                        "materialization report does not resolve every case",
                        split=split,
                    )
                )
        accepted_path = role_paths.get("accepted")
        adjudication_path = role_paths.get("adjudication")
        gold_path = role_paths.get("gold")
        if accepted_path and adjudication_path and gold_path and all(
            path.is_file() for path in (accepted_path, adjudication_path, gold_path)
        ):
            accepted_rows = read_jsonl(accepted_path)
            adjudication_rows = read_jsonl(adjudication_path)
            gold_rows = read_jsonl(gold_path)
            source_rows = read_jsonl(data_dir / f"{split}.jsonl")
            if len(accepted_rows) != 77 or any(
                row.get("status") != "resolved" for row in accepted_rows
            ):
                issues.append(
                    _issue(
                        "FACT_EVENT_ACCEPTED_NOT_RESOLVED",
                        "accepted fact/event rows must all be resolved",
                        split=split,
                    )
                )
            if len(adjudication_rows) != 77 or any(
                row.get("status") != "resolved" for row in adjudication_rows
            ):
                issues.append(
                    _issue(
                        "FACT_EVENT_ADJUDICATION_NOT_RESOLVED",
                        "fact/event adjudication must resolve all cases",
                        split=split,
                    )
                )
            source_by_id = {str(row["case_id"]): row for row in source_rows}
            gold_by_id = {str(row["case_id"]): row for row in gold_rows}
            if set(source_by_id) != set(gold_by_id):
                issues.append(
                    _issue(
                        "FACT_EVENT_GOLD_COVERAGE_MISMATCH",
                        "fact/event gold must cover every split case",
                        split=split,
                    )
                )
            for case_id in sorted(set(source_by_id) & set(gold_by_id)):
                gold_row = gold_by_id[case_id]
                issues.extend(validate_derived_gold(gold_row, engine))
                source_payload = {
                    key: value
                    for key, value in source_by_id[case_id].items()
                    if key != "blind_adjudication_ref"
                }
                gold_payload = {
                    key: value
                    for key, value in gold_row.items()
                    if key != "blind_adjudication_ref"
                }
                if source_payload != gold_payload:
                    issues.append(
                        _issue(
                            "FACT_EVENT_GOLD_SOURCE_MISMATCH",
                            "fact/event gold differs from the split dataset",
                            split=split,
                            case_id=case_id,
                        )
                    )
        split_summary[split] = {
            "cases": counts.get("cases") if isinstance(counts, Mapping) else None,
            "resolved": counts.get("resolved") if isinstance(counts, Mapping) else None,
            "hold": counts.get("hold") if isinstance(counts, Mapping) else None,
        }
    return issues, {"present": True, "splits": split_summary}


def _audit_manifest(
    data_dir: Path,
    manifest: dict[str, Any],
    rows_by_split: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    if manifest.get("scene_seed_isolation") is not True:
        issues.append(_issue("SCENE_SEED_ISOLATION_NOT_CONFIRMED", "split manifest does not confirm scene-seed isolation"))
    if manifest.get("family_isolation") is not True:
        issues.append(_issue("FAMILY_ISOLATION_NOT_CONFIRMED", "split manifest does not certify family isolation"))
    files = manifest.get("files")
    if not isinstance(files, dict):
        issues.append(_issue("MANIFEST_FILES_MISSING", "split manifest has no file inventory"))
    else:
        for name, info in files.items():
            path = data_dir / str(name)
            if not path.exists():
                issues.append(_issue("MANIFEST_FILE_MISSING", f"manifest file {name} does not exist"))
                continue
            if isinstance(info, dict) and info.get("sha256") != _digest(path):
                issues.append(_issue("MANIFEST_FILE_HASH_MISMATCH", f"manifest hash does not match {name}"))
    declared_splits = manifest.get("splits")
    if not isinstance(declared_splits, dict):
        issues.append(_issue("MANIFEST_SPLITS_MISSING", "split manifest has no split counts"))
    else:
        for split in SPLITS:
            declared = declared_splits.get(split) or {}
            rows = rows_by_split[split]
            if declared.get("count") != len(rows):
                issues.append(
                    _issue(
                        "MANIFEST_SPLIT_COUNT_MISMATCH",
                        f"manifest count for {split} does not match the data file",
                        split=split,
                    )
                )
            counts = Counter(str(row.get("expected_signal")) for row in rows)
            expected_counts = {signal: counts.get(signal, 0) for signal in counts}
            if declared.get("class_counts") != expected_counts:
                issues.append(
                    _issue(
                        "MANIFEST_CLASS_COUNTS_MISMATCH",
                        f"manifest class counts for {split} do not match the data file",
                        split=split,
                    )
                )
    return issues, {
        "dataset_version": manifest.get("dataset_version"),
        "family_isolation_claim": manifest.get("family_isolation"),
        "case_id_scheme": manifest.get("case_id_scheme"),
    }


def audit_signal_dataset(
    data_dir: Path,
    *,
    blind_dir: Path | None = None,
    request_builder: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    validate_derivations: bool = True,
) -> dict[str, Any]:
    data_dir = Path(data_dir)
    blind_dir = Path(blind_dir) if blind_dir is not None else data_dir / "blind"
    rows_by_split = {
        split: read_jsonl(data_dir / f"{split}.jsonl")
        for split in SPLITS
    }
    rows = [row for split in SPLITS for row in rows_by_split[split]]
    manifest_path = data_dir / "split_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}

    issues, manifest_summary = _audit_manifest(data_dir, manifest, rows_by_split)
    family = _audit_family_isolation(rows)
    issues.extend(family["issues"])
    case_ids = _audit_case_ids(rows, manifest)
    issues.extend(case_ids["issues"])
    issues.extend(_audit_model_contract(rows, manifest, request_builder))
    engine = EuclidEngine("native")
    if validate_derivations:
        for row in rows:
            issues.extend(validate_derived_gold(row, engine))

    blind_summary: dict[str, Any] = {}
    if blind_dir.exists():
        blind_issues, blind_summary = _audit_blind(
            data_dir,
            blind_dir,
            rows_by_split,
            engine=engine,
            validate_derivations=validate_derivations,
        )
        issues.extend(blind_issues)
    else:
        issues.append(_issue("BLIND_DIRECTORY_MISSING", f"blind directory {blind_dir} does not exist"))

    fact_event_issues, fact_event_summary = _audit_fact_event_layer(
        data_dir,
        blind_dir,
        engine=engine,
    )
    issues.extend(fact_event_issues)

    blocking_codes = {
        "ADJUDICATION_CASE_COVERAGE_MISMATCH",
        "ADJUDICATION_DUPLICATE_CASE_ID",
        "ADJUDICATION_INITIAL_LABEL_MISMATCH",
        "ADJUDICATION_STATUS_INVALID",
        "BLIND_MANIFEST_CASE_COUNT_MISMATCH",
        "BLIND_MANIFEST_HASH_MISMATCH",
        "BLIND_MANIFEST_HOLD_COUNT_MISMATCH",
        "BLIND_MANIFEST_INITIAL_MISMATCH_IDS_STALE",
        "BLIND_MANIFEST_RESOLVED_COUNT_MISMATCH",
        "BLIND_MANIFEST_TARGET_MISSING",
        "BLIND_MANIFEST_FILE_MISSING",
        "BLIND_MANIFEST_REVIEWS_INVALID",
        "BLIND_MANIFEST_REVIEW_MISSING",
        "BLIND_ADJUDICATION_REF_MISMATCH",
        "BLIND_DIRECTORY_MISSING",
        "HOLD_WITHOUT_REASON",
        "HOLDOUT_CLASS_SUPPORT_BELOW_G5",
        "HOLDOUT_COVERAGE_SUPPORT_BELOW_G5",
        "HOLDOUT_RESOLVED_RATIO_BELOW_G5",
        "MATCHES_INITIAL_FLAG_MISMATCH",
        "MISSING_ADJUDICATION_FILE",
        "MISSING_BLIND_MANIFEST",
        "MISSING_RESOLVED_FILE",
        "RESOLVED_CASE_WRONG_SPLIT",
        "RESOLVED_DUPLICATE_CASE_ID",
        "RESOLVED_COUNT_MISMATCH",
        "RESOLVED_FILE_SET_MISMATCH",
        "RESOLVED_LABEL_MISMATCH",
        "RESOLVED_SPLIT_FIELD_MISMATCH",
        "REVIEW_CONTEXT_DUPLICATE_HASH",
        "REVIEW_FILE_HASH_MISMATCH",
        "REVIEW_FILE_MISSING",
        "REVIEW_HASH_COVERAGE_MISMATCH",
        "REVIEW_LABEL_COVERAGE_MISMATCH",
        "REVIEWER_COUNT_BELOW_THREE",
        "SECOND_REVIEW_COVERAGE_BELOW_20_PERCENT",
        "CONFUSING_CASE_ID",
        "CASE_ID_CLASS_ORDER_LEAK",
        "CASE_ID_NOT_OPAQUE",
        "CASE_ID_SCHEME_NOT_OPAQUE",
        "FAMILY_CROSSES_SPLITS",
        "FAMILY_ISOLATION_NOT_CONFIRMED",
        "MANIFEST_SPLIT_COUNT_MISMATCH",
        "MANIFEST_CLASS_COUNTS_MISMATCH",
        "MODEL_INPUT_GOLD_LEAK",
        "PROOF_DERIVED_CASE_TYPE_MISMATCH",
        "PROOF_OPTIONAL_FACTS_MISMATCH",
        "PROOF_PROJECTION_HOLD",
        "PROOF_PROJECTION_PAYLOAD_MISMATCH",
        "PROOF_PROJECTION_SHAPE_INVALID",
        "PROOF_REQUIRED_FACTS_MISMATCH",
        "PROOF_RULE_IDS_MISMATCH",
        "SIGNAL_NOT_DERIVED",
        "UNKNOWN_SIGNAL_CONFLICT",
        "CASE_TYPE_RULE_IDS_MISMATCH",
        "FINDING_UNSUPPORTED_BY_FACTS",
        "FINDING_RULE_IDS_MISMATCH",
        "EVENT_STRUCTURE_FACTS_MISMATCH",
        "REASON_MISMATCH",
        "FACT_EVENT_ACCEPTED_NOT_RESOLVED",
        "FACT_EVENT_ADJUDICATION_NOT_RESOLVED",
        "FACT_EVENT_COUNT_MISMATCH",
        "FACT_EVENT_GOLD_COVERAGE_MISMATCH",
        "FACT_EVENT_GOLD_SOURCE_MISMATCH",
        "FACT_EVENT_LAYER_INCOMPLETE",
        "FACT_EVENT_MANIFEST_FILE_MISSING",
        "FACT_EVENT_MANIFEST_HASH_MISMATCH",
        "FACT_EVENT_MANIFEST_SCHEMA_MISMATCH",
        "FACT_EVENT_MATERIALIZATION_NOT_COMPLETE",
        "FACT_EVENT_PROTOCOL_HASH_MISMATCH",
        "FACT_EVENT_PROTOCOL_MISSING",
        "FACT_EVENT_REVIEW_HASH_MISMATCH",
        "FACT_EVENT_REVIEW_INVALID",
        "FACT_EVENT_REVIEWER_COUNT_INVALID",
        "FACT_EVENT_REVIEWS_NOT_INDEPENDENT",
        "FACT_EVENT_RULES_HASH_MISMATCH",
        "FACT_EVENT_SOURCE_MISMATCH",
        "FACT_EVENT_SPLIT_COVERAGE_MISMATCH",
    }
    blocking = [item for item in issues if item["code"] in blocking_codes]
    return {
        "ok": not blocking,
        "independent_dataset_eligible": not blocking,
        "blocking_issue_count": len(blocking),
        "issue_count": len(issues),
        "issues": _summarize_issues(issues),
        "diagnostics": {
            "manifest": manifest_summary,
            "family_isolation": family,
            "case_id_audit": case_ids,
            "blind": blind_summary,
            "fact_event": fact_event_summary,
            "split_counts": {split: len(rows_by_split[split]) for split in SPLITS},
        },
    }


def _with_requirement(fact: Mapping[str, Any], requirement: str) -> dict[str, Any]:
    copied = json.loads(json.dumps(dict(fact), ensure_ascii=False))
    copied["requirement"] = requirement
    return copied


def _materialize_v2_projection(
    record: dict[str, Any],
    projection: ProofProjection,
) -> dict[str, Any]:
    required = [_with_requirement(fact, "required") for fact in projection.required_facts]
    optional = [_with_requirement(fact, "optional") for fact in projection.optional_facts]
    structure = record.get("expected_event_structure")
    if not isinstance(structure, dict) or not isinstance(structure.get("utterances"), list):
        raise ValueError("v2 proof projection requires expected_event_structure.utterances")

    utterances = structure["utterances"]
    utterance_by_id = {
        str(utterance.get("utterance_id")): utterance
        for utterance in utterances
        if isinstance(utterance, dict)
    }
    event_by_key: dict[tuple[str, str], dict[str, Any]] = {}
    for utterance in utterances:
        if not isinstance(utterance, dict):
            continue
        utterance_id = str(utterance.get("utterance_id"))
        utterance["optional_facts"] = []
        events = utterance.get("events")
        if not isinstance(events, list):
            events = []
            utterance["events"] = events
        for event in events:
            if not isinstance(event, dict):
                continue
            event["facts"] = []
            event_by_key[(utterance_id, str(event.get("event_id")))] = event

    nested_required: list[dict[str, Any]] = []
    for fact in required:
        utterance_id = str(fact.get("utterance_id"))
        event_id = str(fact.get("event_id"))
        utterance = utterance_by_id.get(utterance_id)
        if utterance is None or not event_id:
            raise ValueError(f"required fact cannot be attached to event gold: {fact.get('fact_id')}")
        key = (utterance_id, event_id)
        event = event_by_key.get(key)
        if event is None:
            event = {
                "event_id": event_id,
                "owning_utterance_id": utterance_id,
                "facts": [],
            }
            utterance.setdefault("events", []).append(event)
            event_by_key[key] = event
        event["facts"].append(fact)
        nested_required.append(fact)

    nested_optional: list[dict[str, Any]] = []
    for fact in optional:
        utterance_id = str(fact.get("utterance_id"))
        utterance = utterance_by_id.get(utterance_id)
        if utterance is None:
            raise ValueError(f"optional fact cannot be attached to event gold: {fact.get('fact_id')}")
        utterance["optional_facts"].append(fact)
        nested_optional.append(fact)

    for utterance in utterances:
        if not isinstance(utterance, dict):
            continue
        utterance["events"] = [
            event
            for event in utterance.get("events", [])
            if isinstance(event, dict) and event.get("facts")
        ]

    if len(nested_required) != len(required) or len(nested_optional) != len(optional):
        raise ValueError("proof projection did not materialize every accepted fact")
    materialized_required = [
        fact
        for utterance in utterances
        for event in utterance.get("events", [])
        for fact in event.get("facts", [])
    ]
    materialized_optional = [
        fact
        for utterance in utterances
        for fact in utterance.get("optional_facts", [])
    ]
    if (
        len(materialized_required) != len(required)
        or len(materialized_optional) != len(optional)
    ):
        raise ValueError("proof projection materialization order is inconsistent")
    record["required_model_facts"] = materialized_required
    record["optional_observation_facts"] = materialized_optional
    record["expected_model_facts"] = materialized_required
    record["expected_optional_facts"] = materialized_optional
    return record


def normalize_derived_gold(
    record: dict[str, Any],
    engine: EuclidEngine | None = None,
    *,
    resolve_concrete_signal: bool = False,
) -> dict[str, Any]:
    """Rebuild derived gold without changing the blind signal.

    ``resolve_concrete_signal`` remains accepted for call-site compatibility but
    is deliberately ignored. A signal is never inferred from another signal.
    """

    engine = engine or EuclidEngine("native")
    normalized = json.loads(json.dumps(record, ensure_ascii=False))
    case_id = str(normalized["case_id"])
    _ = resolve_concrete_signal
    is_v2 = normalized.get("gold_contract_version") == GOLD_CONTRACT_VERSION
    if is_v2:
        projection = _project_record(normalized, engine)
        normalized[PROOF_PROJECTION_FIELD] = projection.to_payload()
        if projection.is_hold:
            if any(reason.startswith("blind_signal_mismatch:") for reason in projection.hold_reasons):
                normalized = _materialize_v2_projection(normalized, projection)
                normalized["expected_case_type_rule_ids"] = list(projection.case_type_rule_ids)
            normalized["expected_signal_reason"] = _expected_reason(normalized)
            return normalized
        normalized = _materialize_v2_projection(normalized, projection)
        normalized["expected_case_type_rule_ids"] = list(projection.case_type_rule_ids)

    facts, extra = _facts_for_engine(normalized)
    compiled = compile_case_ir(
        case_id=case_id,
        relation_presence=str(normalized["expected_relation_presence"]),
        facts=facts,
        extra_facts=extra,
        query=query_case_type(case_id),
    )
    result = engine.reason(compiled)
    derived = _solution_case_types(result)
    expected_signal = str(normalized["expected_signal"])
    if not is_v2 and expected_signal in derived and derived[expected_signal]:
        normalized["expected_case_type_rule_ids"] = sorted(derived[expected_signal])
    elif not is_v2 and expected_signal == "unknown":
        normalized["expected_case_type_rule_ids"] = sorted(_fallback_unknown_rules(normalized))
    findings: list[dict[str, Any]] = []
    for finding in normalized.get("expected_findings", []):
        if not isinstance(finding, dict):
            continue
        name = str(finding.get("name"))
        if name in ENGINE_FINDING_NAMES:
            finding_result = engine.reason(compiled, f"{name}({case_id}, present)")
            rule_ids: set[str] = set()
            for solution in finding_result.solutions:
                rule_ids.update(_file_rule_ids(solution.get("proof")))
            if rule_ids:
                finding["rule_ids"] = sorted(rule_ids)
                findings.append(finding)
            elif not is_v2:
                findings.append(finding)
            continue
        if name == "coverage_gap":
            finding["rule_ids"] = ["POL2-UNKNOWN-COVERAGE-001"]
        elif name == "mixed_evidence":
            finding["rule_ids"] = ["POL2-UNKNOWN-MIXED-001"]
        elif name == "ambiguous_relation":
            finding["rule_ids"] = ["POL2-RELUNKNOWN-001"]
        elif name == "insufficient_relation_evidence":
            finding["rule_ids"] = ["POL2-UNKNOWN-EVIDENCE-001"]
        elif name == "relation_analysis_incomplete":
            finding["rule_ids"] = sorted(_fallback_unknown_rules(normalized))
        elif name == "relation_response_absent" or name.startswith("interference_"):
            absent_rules = [
                str(item) for item in normalized.get("expected_case_type_rule_ids", [])
                if str(item).startswith("POL2-ABSENT-")
            ]
            if absent_rules:
                finding["rule_ids"] = absent_rules
        findings.append(finding)
    normalized["expected_findings"] = findings
    normalized["expected_signal_reason"] = _expected_reason(normalized)
    return normalized
