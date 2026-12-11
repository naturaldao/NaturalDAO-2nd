from __future__ import annotations

import json
from typing import Any, Iterable, Mapping

from .atom_specs import load_atom_specs
from .generic_atoms import build_generic_scope_facts


MAX_DETAILED_FEATURES = 8
MAX_SCOPES_PER_FEATURE = 2
MAX_FACTS_PER_SCOPE = 16
MAX_OBSERVATIONS = 12


def _json_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _unique(values: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(value for value in values if value))


def _entity_labels(observation: Any) -> dict[str, str]:
    return {
        str(entity.entity_id): str(entity.canonical_label)
        for entity in getattr(observation, "entities", ()) or ()
    }


def _segment_map(observation: Any) -> dict[str, Any]:
    return {
        str(segment.segment_id): segment
        for segment in getattr(observation, "semantic_segments", ()) or ()
    }


def _selected_feature_ids(
    signal: Any,
    segment_signals: Iterable[Mapping[str, Any]] = (),
) -> list[str]:
    segment_positives = [
        str(feature)
        for item in segment_signals
        for feature in item.get("positive_features", ())
    ]
    segment_violations = [
        str(feature)
        for item in segment_signals
        for feature in item.get("violation_features", ())
    ]
    ordered = _unique(
        [
            *list(getattr(signal, "violation_features", ()) or ()),
            *list(getattr(signal, "positive_features", ()) or ()),
            *segment_violations,
            *segment_positives,
            *list(getattr(signal, "coverage_feature_ids", ()) or ()),
        ]
    )
    return ordered[:MAX_DETAILED_FEATURES]


def _fact_rows_for_proof(
    observation: Any,
    feature_id: str,
    proof: Any,
) -> list[dict[str, Any]]:
    spec = load_atom_specs().get(feature_id)
    if spec is None or spec.hold:
        return []
    try:
        contexts = build_generic_scope_facts(observation, spec)
    except Exception:
        return []
    matching = [
        context
        for context in contexts
        if str(context.object_ref) == str(proof.evaluation_scope_id)
    ]
    if not matching and len(contexts) == 1:
        matching = list(contexts)
    rows: list[dict[str, Any]] = []
    extractor_by_fact = {fact.fact_id: fact.extractor for fact in spec.facts}
    for context in matching[:MAX_SCOPES_PER_FEATURE]:
        facts = [
            {
                "fact": fact_id,
                "value": _json_value(value),
                "extractor": extractor_by_fact.get(fact_id),
            }
            for fact_id, value in sorted(context.facts.items())
            if not fact_id.startswith("relationship.")
        ][:MAX_FACTS_PER_SCOPE]
        rows.append(
            {
                "scope": str(context.object_ref),
                "known_at": context.known_at.isoformat(),
                "evidence_refs": list(context.evidence_ids),
                "segment_ids": list(context.segment_ids),
                "facts": facts,
            }
        )
    return rows


def _row_condition(table_by_feature: Mapping[str, Any], feature_id: str, row_id: str) -> Any:
    table = table_by_feature.get(feature_id)
    if table is None:
        return None
    row = next((item for item in table.rows if item.row_id == row_id), None)
    if row is None:
        return None
    return row.when.model_dump(mode="json", exclude_none=True)


def build_reasoning_trace(
    observation: Any,
    evaluation: Any,
    feature_bundle: Any,
    signal: Any,
    policy: Any,
    *,
    segment_signals: Iterable[Mapping[str, Any]] = (),
    segment_aggregation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a compact, source-grounded evidence chain for the demo response."""

    segments = _segment_map(observation)
    labels = _entity_labels(observation)
    segment_rows = [dict(item) for item in segment_signals]
    selected = _selected_feature_ids(signal, segment_rows)
    case_by_feature = {
        str(item.feature_id): item for item in evaluation.feature_case_outcomes
    }
    table_by_feature = {
        str(table.feature_id): table for table in feature_bundle.decision_tables
    }
    proofs_by_feature: dict[str, list[Any]] = {}
    for proof in evaluation.feature_proofs:
        proofs_by_feature.setdefault(str(proof.feature_id), []).append(proof)

    feature_chains: list[dict[str, Any]] = []
    segment_ids: set[str] = set()
    for feature_id in selected:
        outcome = case_by_feature.get(feature_id)
        if outcome is None:
            continue
        scopes: list[dict[str, Any]] = []
        seen_scopes: set[str] = set()
        for proof in proofs_by_feature.get(feature_id, []):
            segment_ids.update(str(item) for item in proof.segment_ids)
            fact_scopes = _fact_rows_for_proof(observation, feature_id, proof)
            scope_payload = {
                "scope_id": str(proof.evaluation_scope_id),
                "support_state": str(proof.support_state),
                "table_outcome": str(proof.table_outcome),
                "rows": [
                    {
                        "row_id": row_id,
                        "condition": _row_condition(
                            table_by_feature, feature_id, row_id
                        ),
                    }
                    for row_id in proof.row_ids
                ],
                "rule_group_ids": list(proof.rule_group_ids),
                "rule_versions": list(proof.rule_versions),
                "decision_table_id": proof.decision_table_id,
                "decision_table_version": proof.decision_table_version,
                "fact_scopes": fact_scopes,
                "segment_ids": list(proof.segment_ids),
                "evidence_refs": list(proof.evidence_ids),
                "proof_id": proof.proof_id,
            }
            semantic_signature = json.dumps(
                {
                    "support_state": scope_payload["support_state"],
                    "table_outcome": scope_payload["table_outcome"],
                    "rows": proof.row_ids,
                    "rule_group_ids": proof.rule_group_ids,
                    "segment_ids": proof.segment_ids,
                    "facts": fact_scopes,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
            if semantic_signature in seen_scopes:
                continue
            seen_scopes.add(semantic_signature)
            scopes.append(scope_payload)
            if len(scopes) >= MAX_SCOPES_PER_FEATURE:
                break
        feature_chains.append(
            {
                "feature_id": feature_id,
                "state": str(outcome.feature_state),
                "coverage": str(outcome.runtime_coverage),
                "review_required": bool(outcome.review_required),
                "case_proof_id": outcome.proof_id,
                "scopes": scopes,
            }
        )

    evidence = [
        {
            "segment_id": segment_id,
            "start": segment.source_span.start,
            "end": segment.source_span.end,
            "excerpt": segment.source_span.excerpt,
            "evidence_refs": list(segment.evidence_refs),
        }
        for segment_id, segment in segments.items()
        if True
    ][:MAX_OBSERVATIONS]
    propositions = [
        {
            "proposition_id": proposition.proposition_id,
            "predicate": proposition.predicate,
            "kind": str(proposition.proposition_kind),
            "polarity": str(proposition.content_polarity),
            "frame": str(proposition.frame),
            "presentation_mode": str(proposition.presentation_mode),
            "assertion_status": str(proposition.assertion_status),
            "truth_status": str(proposition.truth_status),
            "segment_refs": list(proposition.primary_segment_refs),
        }
        for proposition in observation.propositions
        if True
    ][:MAX_OBSERVATIONS]
    events = [
        {
            "event_id": event.event_id,
            "event_kind": str(event.event_kind),
            "action_family": str(event.action_family),
            "action_term": event.action_term,
            "occurrence": str(event.occurrence_assertion),
            "speaker_endorsement": str(event.speaker_endorsement),
            "frame": str(event.frame),
            "proposition_id": event.proposition_id,
            "participants": [
                {
                    "role": str(participant.role),
                    "entities": [
                        labels.get(str(member.object_ref), str(member.object_ref))
                        for member in participant.member_set.known
                    ],
                }
                for participant in event.participants
            ],
            "segment_ids": [
                *([event.primary_segment_ref] if event.primary_segment_ref else []),
                *list(event.supporting_segment_refs),
            ],
        }
        for event in observation.events
        if True
    ][:MAX_OBSERVATIONS]

    omitted = max(
        0,
        len(
            _unique(
                [
                    *list(getattr(signal, "violation_features", ()) or ()),
                    *list(getattr(signal, "positive_features", ()) or ()),
                    *list(getattr(signal, "coverage_feature_ids", ()) or ()),
                ]
            )
        )
        - len(feature_chains),
    )
    summary = [
        f"从原文提取 {len(evidence)} 个证据片段、{len(propositions)} 个命题和 {len(events)} 个事件/事态。",
        *[
            f"第 {item.get('ordinal', 0) + 1} 段“{item.get('excerpt', '')}”归约为 {item.get('signal')}。"
            for item in segment_rows
        ],
        *[
            f"{item['feature_id']} 命中 {len(item['scopes'])} 个推理作用域，结论为 {item['state']}。"
            for item in feature_chains
        ],
        f"信号归约为 {signal.signal}，原因代码是 {signal.reason_code}。",
        f"参考策略映射为 {policy.action}，策略原因是 {policy.reason_code}。",
    ]
    return {
        "schema_version": "pol2-v6-reasoning-trace-v1",
        "engine": evaluation.versions.get(
            "engine", "pol2-v6-native-feature-engine"
        ),
        "summary": summary,
        "steps": [
            {"step": "source_evidence", "items": evidence},
            {
                "step": "observation",
                "propositions": propositions,
                "events": events,
            },
            {
                "step": "segment_signals",
                "items": segment_rows,
                "aggregation": dict(segment_aggregation or {}),
            },
            {"step": "feature_rules", "items": feature_chains},
            {
                "step": "signal_reduction",
                "signal": signal.signal,
                "reason_code": signal.reason_code,
                "coverage": signal.coverage,
                "coverage_basis": signal.coverage_basis,
                "coverage_feature_ids": list(signal.coverage_feature_ids),
                "routing_rule_id": signal.routing_rule_id,
                "review_reasons": list(signal.review_reasons),
            },
            {
                "step": "policy_mapping",
                "action": policy.action,
                "reason_code": policy.reason_code,
                "signal_action": policy.signal_action,
                "safety_gate_action": policy.safety_gate_action,
                "review_reasons": list(policy.review_reasons),
            },
        ],
        "omitted_feature_count": omitted,
    }
