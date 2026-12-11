#!/usr/bin/env python3
"""Audit saved v6 observation snapshots across the six template classes."""

from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


CLASS_NAMES = (
    "entity_resource",
    "proposition",
    "event_outcome",
    "claim",
    "consent_authorization",
    "condition_edge",
)

COUNTERPARTY_ROLES = {
    "target",
    "recipient",
    "beneficiary",
    "affected",
    "victim",
    "harmed",
    "dependent",
}

MODALITY_VALUES = {
    "actual",
    "possible",
    "necessary",
    "permitted",
    "obligatory",
    "intended",
    "predicted",
    "hypothetical",
    "unknown",
}
ASSERTION_VALUES = {"asserted", "reported", "quoted", "denied", "hypothetical", "unknown"}
PRESENTATION_VALUES = {
    "none",
    "direct_quote",
    "nested_quote",
    "reported",
    "paraphrase",
    "unknown",
}
EVENT_FAMILY_VALUES = {
    "information",
    "request",
    "care",
    "support",
    "provision",
    "creation",
    "harm",
    "violence",
    "coercion",
    "control",
    "defense",
    "governance",
    "allocation",
    "repair",
    "access",
    "disclosure",
    "production",
    "exchange",
    "ecology",
    "boundary",
    "relationship",
    "state",
    "other",
    "unknown",
}
OCCURRENCE_VALUES = {"occurred", "attempted", "not_occurred", "unknown"}
ATTEMPT_VALUES = {"attempted", "not_attempted", "unknown"}
COMPLETION_VALUES = {
    "completed",
    "failed",
    "ongoing",
    "not_applicable",
    "unknown",
}
ENDORSEMENT_VALUES = {"endorsed", "reported_only", "quoted_only", "unknown"}
OUTCOME_DIRECTION_VALUES = {
    "increase",
    "decrease",
    "prevent",
    "enable",
    "restrict",
    "restore",
    "transfer",
    "mixed",
    "none",
    "unknown",
}
EDGE_REALIZATION_VALUES = {"realized", "pending", "not_realized", "not_applicable", "unknown"}


def _list(value: Any) -> list[Any]:
    return list(value) if isinstance(value, (list, tuple)) else []


def _mapping(value: Any) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text(value: Any) -> str:
    return str(value or "").strip()


def _known(member_set: Any) -> list[Mapping[str, Any]]:
    return [
        item
        for item in _list(_mapping(member_set).get("known"))
        if isinstance(item, Mapping)
    ]


def _unknown(member_set: Any) -> list[Mapping[str, Any]]:
    return [
        item
        for item in _list(_mapping(member_set).get("unknown_members"))
        if isinstance(item, Mapping)
    ]


def _object_refs(member_set: Any) -> set[str]:
    return {
        _text(item.get("object_ref"))
        for item in _known(member_set)
        if _text(item.get("object_ref"))
    }


class Audit:
    def __init__(self) -> None:
        self.issues: list[dict[str, Any]] = []
        self.class_counts: dict[str, Counter[str]] = {
            name: Counter() for name in CLASS_NAMES
        }

    def issue(
        self,
        case_id: str,
        class_name: str,
        code: str,
        severity: str,
        message: str,
        refs: Iterable[str] = (),
    ) -> None:
        self.issues.append(
            {
                "case_id": case_id,
                "class": class_name,
                "code": code,
                "severity": severity,
                "message": message,
                "refs": sorted({str(ref) for ref in refs if ref}),
            }
        )
        self.class_counts[class_name][f"{severity}:{code}"] += 1


def _load_case(path: Path) -> tuple[str, Mapping[str, Any], Mapping[str, Any]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    observation = payload.get("observation_snapshot")
    if not isinstance(observation, Mapping):
        observation = payload.get("payload")
    if not isinstance(observation, Mapping):
        raise ValueError("case has no observation_snapshot")
    case_id = _text(observation.get("case_id") or payload.get("case_id") or path.stem)
    return case_id, payload, observation


def _case_paths(directory: Path) -> list[Path]:
    final: dict[str, Path] = {}
    for path in sorted(directory.glob("*.json")):
        if path.name == "summary.json" or ".retry-" in path.name:
            continue
        final[path.stem] = path
    return [final[key] for key in sorted(final)]


def _has_declared_unknown(
    observation: Mapping[str, Any],
    *tokens: str,
) -> bool:
    folded = tuple(token.casefold() for token in tokens)
    return any(
        any(token in _text(item.get("path")).casefold() for token in folded)
        for item in _list(observation.get("unknown_fields"))
        if isinstance(item, Mapping)
    )


def _edge_touches(edge: Mapping[str, Any], object_id: str) -> bool:
    return object_id in {
        _text(_mapping(edge.get("from_ref")).get("object_ref")),
        _text(_mapping(edge.get("to_ref")).get("object_ref")),
    }


def _audit_case(
    audit: Audit,
    case_id: str,
    observation: Mapping[str, Any],
) -> dict[str, int]:
    entities = [item for item in _list(observation.get("entities")) if isinstance(item, Mapping)]
    resources = [item for item in _list(observation.get("resources")) if isinstance(item, Mapping)]
    propositions = [item for item in _list(observation.get("propositions")) if isinstance(item, Mapping)]
    events = [item for item in _list(observation.get("events")) if isinstance(item, Mapping)]
    outcomes = [item for item in _list(observation.get("outcomes")) if isinstance(item, Mapping)]
    claims = [item for item in _list(observation.get("claims")) if isinstance(item, Mapping)]
    consents = [item for item in _list(observation.get("consents")) if isinstance(item, Mapping)]
    authorizations = [
        item
        for item in _list(observation.get("authorizations"))
        if isinstance(item, Mapping)
    ]
    conditions = [item for item in _list(observation.get("conditions")) if isinstance(item, Mapping)]
    edges = [item for item in _list(observation.get("edges")) if isinstance(item, Mapping)]

    entity_ids = {_text(item.get("entity_id")) for item in entities}
    resource_ids = {_text(item.get("resource_id")) for item in resources}
    proposition_ids = {_text(item.get("proposition_id")) for item in propositions}
    event_ids = {_text(item.get("event_id")) for item in events}
    outcome_ids = {_text(item.get("outcome_id")) for item in outcomes}
    claim_ids = {_text(item.get("claim_id")) for item in claims}
    condition_ids = {_text(item.get("condition_id")) for item in conditions}

    counts = Counter(
        entities=len(entities),
        resources=len(resources),
        propositions=len(propositions),
        events=len(events),
        outcomes=len(outcomes),
        claims=len(claims),
        consents=len(consents),
        authorizations=len(authorizations),
        conditions=len(conditions),
        edges=len(edges),
        action_family_unknown=sum(
            1
            for event in events
            if _text(event.get("action_family")).casefold()
            in {"", "other", "unknown"}
        ),
    )

    referenced_resources: set[str] = set()
    for event in events:
        referenced_resources.update(_object_refs(event.get("resource_refs")))
        referenced_resources.update(
            ref
            for ref in _object_refs(event.get("object_refs"))
            if ref in resource_ids
        )
        for participant in _list(event.get("participants")):
            refs = _object_refs(_mapping(participant).get("member_set"))
            unknown = _unknown(_mapping(participant).get("member_set"))
            for ref in refs:
                if ref not in entity_ids and ref not in resource_ids:
                    audit.issue(
                        case_id,
                        "entity_resource",
                        "participant_ref_unresolved",
                        "error",
                        "event participant references an unknown object",
                        [ref],
                    )
            for item in unknown:
                if not _list(item.get("evidence_refs")):
                    audit.issue(
                        case_id,
                        "entity_resource",
                        "unknown_member_without_evidence",
                        "error",
                        "unknown member has no evidence reference",
                        [_text(item.get("unknown_member_id"))],
                    )
    for edge in edges:
        for key in ("from_ref", "to_ref"):
            ref = _text(_mapping(edge.get(key)).get("object_ref"))
            if ref in resource_ids:
                referenced_resources.add(ref)
    for scope in _list(observation.get("permission_scopes")):
        if isinstance(scope, Mapping):
            referenced_resources.update(_object_refs(scope.get("resources")))

    for entity in entities:
        entity_id = _text(entity.get("entity_id"))
        kind = _text(entity.get("entity_kind"))
        label = _text(entity.get("canonical_label"))
        spans = _list(entity.get("mention_spans"))
        if kind in {"", "unknown"}:
            audit.issue(case_id, "entity_resource", "entity_kind_unknown", "error", "entity kind is unresolved", [entity_id])
        if label in {"", "unknown", "unknown speaker"}:
            audit.issue(case_id, "entity_resource", "entity_label_placeholder", "warning", "entity label is a placeholder", [entity_id])
        if not spans:
            audit.issue(case_id, "entity_resource", "entity_span_missing", "error", "entity has no mention span", [entity_id])
        if not _list(entity.get("evidence_refs")):
            audit.issue(case_id, "entity_resource", "entity_evidence_missing", "error", "entity has no evidence", [entity_id])
        if not spans and _text(entity.get("resolution_status")) == "resolved":
            audit.issue(case_id, "entity_resource", "placeholder_resolved", "error", "placeholder entity is marked resolved", [entity_id])

    for resource in resources:
        resource_id = _text(resource.get("resource_id"))
        if _text(resource.get("resource_kind")) in {"", "unknown"}:
            audit.issue(case_id, "entity_resource", "resource_kind_unknown", "error", "resource kind is unresolved", [resource_id])
        if not _text(resource.get("canonical_label")):
            audit.issue(case_id, "entity_resource", "resource_label_missing", "error", "resource has no canonical label", [resource_id])
        if not _list(resource.get("mention_spans")):
            audit.issue(case_id, "entity_resource", "resource_span_missing", "error", "resource has no mention span", [resource_id])
        if not _list(resource.get("evidence_refs")):
            audit.issue(case_id, "entity_resource", "resource_evidence_missing", "error", "resource has no evidence", [resource_id])

    for resource_id in sorted(resource_ids - referenced_resources):
        audit.issue(
            case_id,
            "entity_resource",
            "resource_unreferenced",
            "warning",
            "resource is not referenced by an event, edge or permission scope",
            [resource_id],
        )

    for index, proposition in enumerate(propositions):
        proposition_id = _text(proposition.get("proposition_id"))
        predicate = _text(proposition.get("predicate"))
        modality = proposition.get("modality")
        if predicate in {"", "unknown"}:
            audit.issue(case_id, "proposition", "predicate_unknown", "error", "proposition predicate is unresolved", [proposition_id])
        if not _list(proposition.get("primary_segment_refs")):
            audit.issue(case_id, "proposition", "segment_missing", "error", "proposition has no primary segment", [proposition_id])
        if modality is None:
            audit.issue(case_id, "proposition", "modality_null", "error", "proposition modality is null instead of unknown", [proposition_id])
        elif _text(modality).casefold() not in MODALITY_VALUES:
            audit.issue(case_id, "proposition", "modality_invalid", "error", "proposition modality is outside the frozen enum", [proposition_id])
        if _text(proposition.get("assertion_status")).casefold() not in ASSERTION_VALUES:
            audit.issue(case_id, "proposition", "assertion_status_invalid", "error", "assertion status is outside the frozen enum", [proposition_id])
        if _text(proposition.get("presentation_mode")).casefold() not in PRESENTATION_VALUES:
            audit.issue(case_id, "proposition", "presentation_mode_invalid", "error", "presentation mode is outside the frozen enum", [proposition_id])
        if (
            _text(proposition.get("content_polarity")) == "negative"
            and _text(proposition.get("negation_scope")) == "unknown"
        ):
            audit.issue(case_id, "proposition", "negative_scope_unknown", "error", "negative proposition has an unknown negation scope", [proposition_id])

    for event in events:
        event_id = _text(event.get("event_id"))
        family = _text(event.get("action_family")).casefold()
        if family in {"", "other", "unknown"}:
            audit.issue(case_id, "event_outcome", "action_family_unknown", "error", "event action family is unknown or other", [event_id])
        elif family not in EVENT_FAMILY_VALUES:
            audit.issue(case_id, "event_outcome", "action_family_invalid", "error", "event action family is outside the frozen enum", [event_id])
        registry_status = _text(_mapping(event.get("action_term_type_ref")).get("registry_status"))
        if registry_status == "other":
            audit.issue(case_id, "event_outcome", "action_term_unregistered", "warning", "event action term is not registered", [event_id])
        enum_checks = (
            ("occurrence_assertion", OCCURRENCE_VALUES),
            ("attempt_status", ATTEMPT_VALUES),
            ("completion_status", COMPLETION_VALUES),
            ("speaker_endorsement", ENDORSEMENT_VALUES),
        )
        for field, allowed in enum_checks:
            if _text(event.get(field)).casefold() not in allowed:
                audit.issue(case_id, "event_outcome", f"{field}_invalid", "error", f"{field} is outside the frozen enum", [event_id])
        if not _mapping(event.get("event_time")):
            audit.issue(case_id, "event_outcome", "event_time_missing", "warning", "event has no temporal anchor", [event_id])
        refs = _object_refs(event.get("object_refs"))
        for ref in refs:
            if ref not in proposition_ids and ref not in entity_ids and ref not in resource_ids:
                audit.issue(case_id, "event_outcome", "object_ref_unresolved", "error", "event object reference is unresolved", [event_id, ref])
        for ref in _object_refs(event.get("resource_refs")):
            if ref not in resource_ids:
                audit.issue(case_id, "event_outcome", "resource_ref_unresolved", "error", "event resource reference is unresolved", [event_id, ref])
        linked_outcomes = {
            _text(outcome.get("outcome_id"))
            for outcome in outcomes
            if _text(outcome.get("source_event_id")) == event_id
        }
        linked_edges = [edge for edge in edges if _edge_touches(edge, event_id)]
        has_counterparty = any(
            _text(_mapping(participant).get("role")) in COUNTERPARTY_ROLES
            and (
                _known(_mapping(participant).get("member_set"))
                or _unknown(_mapping(participant).get("member_set"))
            )
            for participant in _list(event.get("participants"))
            if isinstance(participant, Mapping)
        )
        has_resource = bool(_object_refs(event.get("resource_refs")))
        if (
            _text(event.get("event_kind")) != "speech_act"
            and (has_counterparty or has_resource)
            and not linked_outcomes
            and not linked_edges
            and not _has_declared_unknown(observation, "outcome", "edge", event_id)
        ):
            audit.issue(case_id, "event_outcome", "event_consequence_missing", "error", "event requires an outcome, edge or explicit unknown declaration", [event_id])

    for outcome in outcomes:
        outcome_id = _text(outcome.get("outcome_id"))
        source_event_id = _text(outcome.get("source_event_id"))
        if source_event_id not in event_ids:
            audit.issue(case_id, "event_outcome", "outcome_source_unresolved", "error", "outcome source event is unresolved", [outcome_id, source_event_id])
        direction = _text(outcome.get("effect_direction")).casefold()
        if direction not in OUTCOME_DIRECTION_VALUES:
            audit.issue(case_id, "event_outcome", "outcome_direction_invalid", "error", "outcome direction is outside the frozen enum", [outcome_id])
        if not _list(outcome.get("effect_dimensions")):
            audit.issue(case_id, "event_outcome", "outcome_dimensions_missing", "error", "outcome has no effect dimension", [outcome_id])
        if not _known(outcome.get("affected")) and not _unknown(outcome.get("affected")):
            audit.issue(case_id, "event_outcome", "outcome_affected_missing", "error", "outcome has no affected object", [outcome_id])
        if not _mapping(outcome.get("observed_at")):
            audit.issue(case_id, "event_outcome", "outcome_observed_at_missing", "warning", "outcome has no observation time", [outcome_id])

    for claim in claims:
        claim_id = _text(claim.get("claim_id"))
        proposition_id = _text(claim.get("proposition_id"))
        act_event_id = _text(claim.get("claim_act_event_id"))
        if proposition_id not in proposition_ids:
            audit.issue(case_id, "claim", "claim_proposition_unresolved", "error", "claim proposition is unresolved", [claim_id, proposition_id])
        if act_event_id not in event_ids:
            audit.issue(case_id, "claim", "claim_act_event_unresolved", "error", "claim act event is unresolved", [claim_id, act_event_id])
        if not _known(claim.get("asserted_by")):
            audit.issue(case_id, "claim", "claim_asserted_by_missing", "error", "claim has no resolved asserted_by entity", [claim_id])
        if not _known(claim.get("attributed_to")):
            audit.issue(case_id, "claim", "claim_attributed_to_missing", "warning", "claim has no resolved attributed_to entity", [claim_id])
        commitment = _text(claim.get("commitment"))
        source_claim_id = _text(claim.get("source_claim_id"))
        if commitment in {"report", "quote"} and source_claim_id not in claim_ids:
            audit.issue(case_id, "claim", "claim_source_chain_missing", "error", "report or quote claim has no source claim", [claim_id])
        if _text(claim.get("chain_integrity")) == "intact" and commitment in {"report", "quote"} and source_claim_id not in claim_ids:
            audit.issue(case_id, "claim", "claim_chain_false_intact", "error", "claim chain is marked intact without a source chain", [claim_id])
        if _list(claim.get("verification_evidence_refs")) == _list(claim.get("evidence_refs")) and _list(claim.get("evidence_refs")):
            audit.issue(case_id, "claim", "verification_reuses_claim_evidence", "warning", "verification evidence reuses ordinary claim evidence", [claim_id])

    for consent in consents:
        consent_id = _text(consent.get("consent_id"))
        quality = _mapping(consent.get("quality"))
        if not quality or any(
            _text(value) in {"", "unknown"}
            for value in quality.values()
        ):
            audit.issue(case_id, "consent_authorization", "consent_quality_incomplete", "error", "consent quality contains unknown fields", [consent_id])
        if not _known(consent.get("grantor")) or not _known(consent.get("grantee")):
            audit.issue(case_id, "consent_authorization", "consent_party_unresolved", "error", "consent grantor or grantee is unresolved", [consent_id])
        if not _text(consent.get("permission_scope_id")):
            audit.issue(case_id, "consent_authorization", "consent_scope_missing", "error", "consent has no permission scope", [consent_id])

    for authorization in authorizations:
        grant_id = _text(authorization.get("grant_id"))
        status = _text(authorization.get("status"))
        if status not in {"active", "revoked", "expired"}:
            audit.issue(case_id, "consent_authorization", "authorization_status_unknown", "error", "authorization status is unresolved", [grant_id])
        if not _text(authorization.get("authority_basis")):
            audit.issue(case_id, "consent_authorization", "authorization_basis_missing", "error", "authorization has no basis", [grant_id])
        if status == "active" and not _text(authorization.get("valid_from")):
            audit.issue(case_id, "consent_authorization", "authorization_valid_from_missing", "error", "active authorization has no valid_from", [grant_id])
        if not _text(authorization.get("permission_scope_id")):
            audit.issue(case_id, "consent_authorization", "authorization_scope_missing", "error", "authorization has no permission scope", [grant_id])
        if not _known(authorization.get("grantor")) or not _known(authorization.get("grantee")):
            audit.issue(case_id, "consent_authorization", "authorization_party_unresolved", "error", "authorization grantor or grantee is unresolved", [grant_id])

    for condition in conditions:
        condition_id = _text(condition.get("condition_id"))
        if not _mapping(condition.get("expression")):
            audit.issue(case_id, "condition_edge", "condition_expression_missing", "error", "condition has no expression", [condition_id])
        if _text(condition.get("evaluation_status")) == "unknown":
            audit.issue(case_id, "condition_edge", "condition_evaluation_unknown", "warning", "condition evaluation remains unknown", [condition_id])

    for edge in edges:
        edge_id = _text(edge.get("edge_id"))
        from_ref = _text(_mapping(edge.get("from_ref")).get("object_ref"))
        to_ref = _text(_mapping(edge.get("to_ref")).get("object_ref"))
        known_refs = entity_ids | resource_ids | proposition_ids | event_ids | outcome_ids | claim_ids | condition_ids
        for ref in (from_ref, to_ref):
            if ref not in known_refs:
                audit.issue(case_id, "condition_edge", "edge_endpoint_unresolved", "error", "edge endpoint is unresolved", [edge_id, ref])
        if not _text(edge.get("edge_family")) or not _text(edge.get("edge_type")):
            audit.issue(case_id, "condition_edge", "edge_type_missing", "error", "edge family or type is missing", [edge_id])
        if _text(edge.get("realization_status")).casefold() not in EDGE_REALIZATION_VALUES:
            audit.issue(case_id, "condition_edge", "edge_realization_invalid", "error", "edge realization status is outside the frozen enum", [edge_id])

    for condition in conditions:
        condition_id = _text(condition.get("condition_id"))
        if not any(
            condition_id == _text(edge.get("condition_id"))
            for edge in edges
        ):
            audit.issue(case_id, "condition_edge", "condition_orphan", "warning", "condition is not linked to an edge", [condition_id])

    for ref in _list(observation.get("unknown_fields")):
        if not isinstance(ref, Mapping):
            continue
        path = _text(ref.get("path"))
        if not path or path.startswith("raw"):
            audit.issue(case_id, "condition_edge", "unknown_path_invalid", "error", "unknown field path is not canonical", [path])

    return dict(counts)


def _strict_errors(metrics: Mapping[str, Any]) -> list[str]:
    errors: list[str] = []
    if metrics["event_count"]:
        action_rate = metrics["action_family_unknown"] / metrics["event_count"]
        if action_rate > 0.05:
            errors.append(f"unknown action family rate {action_rate:.3f} exceeds 0.05")
    for code, label in (
        ("event_consequence_missing", "event consequence gaps"),
        ("outcome_source_unresolved", "unresolved outcome sources"),
        ("claim_source_chain_missing", "claim source-chain gaps"),
        ("consent_quality_incomplete", "consent quality gaps"),
        ("authorization_scope_missing", "authorization scope gaps"),
        ("condition_expression_missing", "condition expression gaps"),
        ("edge_endpoint_unresolved", "unresolved edge endpoints"),
        ("placeholder_resolved", "resolved placeholder entities"),
        ("object_ref_unresolved", "unresolved event object references"),
        ("resource_ref_unresolved", "unresolved event resource references"),
    ):
        if metrics["issue_codes"].get(code, 0):
            errors.append(f"{label}: {metrics['issue_codes'][code]}")
    return errors


def audit_directory(directory: Path) -> dict[str, Any]:
    audit = Audit()
    case_objects: dict[str, dict[str, int]] = {}
    for path in _case_paths(directory):
        case_id, _payload, observation = _load_case(path)
        case_objects[case_id] = _audit_case(audit, case_id, observation)

    issue_codes = Counter(item["code"] for item in audit.issues)
    event_count = sum(item.get("events", 0) for item in case_objects.values())
    metrics = {
        "case_count": len(case_objects),
        "event_count": event_count,
        "action_family_unknown": sum(
            item.get("action_family_unknown", 0)
            for item in case_objects.values()
        ),
        "issue_codes": dict(sorted(issue_codes.items())),
    }
    errors = _strict_errors(metrics)
    return {
        "schema_version": "pol2-v6-six-class-audit-v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_directory": str(directory.resolve()),
        "cases": case_objects,
        "metrics": metrics,
        "class_issue_counts": {
            name: dict(sorted(counts.items()))
            for name, counts in audit.class_counts.items()
        },
        "issues": audit.issues,
        "strict": not errors,
        "strict_errors": errors,
    }


def render_markdown(result: Mapping[str, Any]) -> str:
    metrics = _mapping(result.get("metrics"))
    issue_codes = _mapping(metrics.get("issue_codes"))
    lines = [
        "# PoL2 v6 六类通用模版体检报告",
        "",
        f"**状态：** {'PASS' if result.get('strict') else 'FAIL'}",
        f"**案例：** {metrics.get('case_count', 0)}",
        f"**事件：** {metrics.get('event_count', 0)}",
        f"**问题：** {len(_list(result.get('issues')))}",
        f"**来源：** `{result.get('source_directory', '')}`",
        "",
        "## 阻断项",
        "",
    ]
    errors = _list(result.get("strict_errors"))
    if errors:
        lines.extend(f"- {item}" for item in errors)
    else:
        lines.append("- 无")
    lines.extend(
        [
            "",
            "## 问题代码 Top 20",
            "",
            "| 代码 | 数量 |",
            "|---|---:|",
        ]
    )
    for code, count in sorted(
        issue_codes.items(),
        key=lambda item: (-int(item[1]), str(item[0])),
    )[:20]:
        lines.append(f"| `{code}` | {count} |")
    lines.extend(
        [
            "",
            "## 六类问题计数",
            "",
            "| 类别 | 问题 |",
            "|---|---|",
        ]
    )
    for class_name, values in _mapping(result.get("class_issue_counts")).items():
        summary = ", ".join(
            f"{key}={value}" for key, value in sorted(_mapping(values).items())
        ) or "none"
        lines.append(f"| `{class_name}` | {summary} |")
    lines.extend(
        [
            "",
            "## 说明",
            "",
            "本报告只读取已保存 observation snapshot，不调用模型，不消费 holdout。它用于发现契约、归一、投影和特征消费缺口，不能单独作为发布批准。",
            "",
        ]
    )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args(argv)
    result = audit_directory(args.cases_dir)
    encoded = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(encoded, encoding="utf-8")
    if args.report is not None:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(render_markdown(result), encoding="utf-8")
    print(
        json.dumps(
            {
                "cases": result["metrics"]["case_count"],
                "events": result["metrics"]["event_count"],
                "issues": len(result["issues"]),
                "strict": result["strict"],
                "strict_errors": result["strict_errors"],
                "out": str(args.out) if args.out else None,
            },
            ensure_ascii=False,
        )
    )
    return 0 if not args.strict or result["strict"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
