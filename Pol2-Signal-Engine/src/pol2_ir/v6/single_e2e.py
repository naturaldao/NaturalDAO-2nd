"""Single-observation end-to-end runner for local and category validation."""

from __future__ import annotations

import copy
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping

import jsonschema

from .contracts import SegmentationContextHints, canonical_hash
from .e2e import E2ECaseContext
from .fact_dictionary import load_fact_dictionary
from .feature_engine import evaluate_feature_bundle
from .feature_manifest import load_feature_bundle
from .held_atoms import held_atom_scope_ids
from .model_runtime import ModelRuntimeError, V6ModelAdapter, complete_with_one_repair
from .observation_contracts import ObservationSnapshot, SemanticSegmentationSnapshot
from .observation_guide import (
    COLLECTION_COVERAGE_FIELDS,
    SINGLE_OBSERVATION_PARTITIONS,
    SINGLE_OBSERVATION_REQUIRED_ROOTS,
    SINGLE_OBSERVATION_ROOT_FIELDS,
    build_single_guided_output_schema,
    build_single_observation_prompt,
    load_observation_guide,
)
from .observation_normalizer import _infer_action_family, bind_domain_views
from .observation_review import build_analysis_context, build_analysis_packet
from .policy_adapter import PolicyContext, PolicyDecision, adapt_signal_to_policy
from .projection_registry import load_projection_registry
from .projection_runtime import project_domain_views
from .reasoning_trace import build_reasoning_trace
from .segmentation_runtime import SegmentationProviderMetadata
from .segmentation_windows import plan_windows_and_run_segmentation
from .signal import Pol2Signal, reduce_pol2_signal_with_segments
from .single_observation import ObservationDraft, normalize_single_observation


SINGLE_E2E_VERSION = "pol2-v6-single-observation-e2e-v1"
MAX_SINGLE_OUTPUT_TOKENS = 6000


@dataclass(frozen=True)
class SingleE2EResult:
    status: str
    trace: dict[str, Any]
    segmentation_snapshot: Any | None = None
    observation_snapshot: ObservationSnapshot | None = None
    feature_evaluation: Any | None = None
    pol2_signal: Pol2Signal | None = None
    policy_output: PolicyDecision | None = None
    error_code: str | None = None
    error_message: str | None = None


def _segmentation_provider(adapter: V6ModelAdapter) -> SegmentationProviderMetadata:
    metadata = dict(getattr(adapter, "metadata", {}) or {})
    return SegmentationProviderMetadata(
        provider=str(metadata.get("provider", "stub")),
        model_profile=str(metadata.get("profile", "stub")),
        attributes={
            "adapter": adapter.__class__.__name__,
            "request_model": metadata.get("request_model"),
            "response_model": metadata.get("response_model"),
        },
    )


def _materialize_single_payload(
    raw: Mapping[str, Any],
    context: E2ECaseContext,
    schema: Mapping[str, Any],
    segmentation: SemanticSegmentationSnapshot,
) -> dict[str, Any]:
    payload = _flatten_single_response(raw)
    _normalize_evidence_sources(payload, segmentation)
    _canonicalize_segment_refs(payload, segmentation)
    _enrich_event_actions_from_propositions(payload)
    _normalize_single_structure(payload)
    _propagate_event_references_from_propositions(payload)
    _propagate_outcome_evidence(payload)
    _synthesize_structural_edges(payload)
    _synthesize_outcome_edges(payload)
    _restore_party_member_sets(payload)
    _normalize_single_members(payload)
    _restore_reference_kinds(payload)
    payload.setdefault("contract_version", "6.0.0")
    payload.setdefault("case_id", context.case_id)
    payload.setdefault("document_id", context.document_id)
    payload.setdefault("decision_request_id", context.decision_request_id)
    for name in (
        "evidence",
        "entities",
        "resources",
        "permission_scopes",
        "propositions",
        "events",
        "outcomes",
        "claims",
        "consents",
        "authorizations",
        "conditions",
        "edges",
    ):
        payload.setdefault(name, [])
    payload.setdefault("collection_coverage", {})
    payload.setdefault("field_evidence", {})
    payload.setdefault("unknown_fields", [])
    payload.setdefault("not_applicable_fields", [])
    return payload


def _flatten_single_response(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Convert the four model partitions into the internal observation draft."""

    missing = [
        name for name in SINGLE_OBSERVATION_REQUIRED_ROOTS if name not in raw
    ]
    if missing:
        raise ValueError(
            "single observation response is missing root fields: "
            + ", ".join(missing)
        )
    payload: dict[str, Any] = {}
    for partition, roots in SINGLE_OBSERVATION_PARTITIONS.items():
        section = raw.get(partition)
        if not isinstance(section, Mapping):
            raise ValueError(f"single observation partition is not an object: {partition}")
        for root in roots:
            value = section.get(root)
            if not isinstance(value, list):
                raise ValueError(f"single observation collection is not an array: {partition}.{root}")
            payload[root] = copy.deepcopy(value)
    for name in (
        "collection_coverage",
        "field_evidence",
        "unknown_fields",
        "not_applicable_fields",
    ):
        value = raw.get(name, {} if name == "field_evidence" else None)
        if value is None:
            raise ValueError(f"single observation root field is missing: {name}")
        payload[name] = copy.deepcopy(value)
    return payload


def _validate_single_model_contract(
    raw: Mapping[str, Any],
    schema: Mapping[str, Any],
    segmentation: SemanticSegmentationSnapshot,
) -> list[str]:
    """Run deterministic model-output gates before normalization."""

    errors: list[str] = []
    _normalize_review_registries(raw)
    estimated_tokens = _estimate_single_output_tokens(raw)
    if estimated_tokens > MAX_SINGLE_OUTPUT_TOKENS:
        errors.append(
            "single_budget:estimated_output_tokens:"
            f"{estimated_tokens}>{MAX_SINGLE_OUTPUT_TOKENS}"
        )
    validator = jsonschema.Draft202012Validator(dict(schema))
    for exc in sorted(
        validator.iter_errors(dict(raw)),
        key=lambda item: tuple(str(part) for part in item.absolute_path),
    ):
        path = ".".join(str(item) for item in exc.absolute_path) or "$"
        errors.append(f"single_schema:{path}:{exc.message}")
    if errors:
        return errors
    try:
        payload = _flatten_single_response(raw)
    except ValueError as exc:
        return [f"single_response:{exc}"]

    coverage = payload.get("collection_coverage")
    if not isinstance(coverage, Mapping):
        return ["single_coverage:collection_coverage must be an object"]
    roots = (
        "entities",
        "resources",
        "permission_scopes",
        "propositions",
        "events",
        "outcomes",
        "claims",
        "consents",
        "authorizations",
        "conditions",
        "edges",
    )
    for root in roots:
        decision = coverage.get(root)
        if not isinstance(decision, Mapping):
            errors.append(f"single_coverage:{root}:missing declaration")
            continue
        status = str(decision.get("status") or "")
        objects = payload.get(root)
        if not isinstance(objects, list):
            errors.append(f"single_coverage:{root}:collection is not an array")
            continue
        if objects and status in {"confirmed_absent", "not_applicable"}:
            errors.append(
                f"single_coverage:{root}:{status} conflicts with {len(objects)} objects"
            )
        if not objects and status == "present":
            errors.append(
                f"single_coverage:{root}:present conflicts with an empty collection"
            )
        if not objects and status in {"unknown", "not_applicable", "confirmed_absent"}:
            if not str(decision.get("reason") or "").strip():
                errors.append(f"single_coverage:{root}:{status} requires a reason")
    decision = coverage.get("memberships")
    if not isinstance(decision, Mapping):
        errors.append("single_coverage:memberships:missing declaration")

    slot_roots = {
        "evidence": ("evidence_slot", {"evidence", "ev"}),
        "entities": ("entity_slot", {"entity", "ent"}),
        "resources": ("resource_slot", {"resource", "res"}),
        "permission_scopes": ("permission_scope_slot", {"permission", "scope"}),
        "propositions": ("proposition_slot", {"proposition", "prop"}),
        "events": ("event_slot", {"event", "ev"}),
        "outcomes": ("outcome_slot", {"outcome", "out"}),
        "claims": ("claim_slot", {"claim"}),
        "consents": ("consent_slot", {"consent"}),
        "authorizations": ("grant_slot", {"grant", "authorization"}),
        "conditions": ("condition_slot", {"condition", "cond"}),
        "edges": ("edge_slot", {"edge"}),
    }
    known_slots: set[str] = set()
    slot_kinds: dict[str, str] = {}
    for root, (slot_key, prefixes) in slot_roots.items():
        for index, item in enumerate(payload.get(root, []) or []):
            if not isinstance(item, Mapping):
                errors.append(f"single_slots:{root}[{index}]:not an object")
                continue
            slot = item.get(slot_key)
            if not isinstance(slot, str) or not slot.strip():
                errors.append(f"single_slots:{root}[{index}].{slot_key}:missing")
                continue
            if slot in known_slots:
                errors.append(f"single_slots:{slot}:duplicate local slot")
                continue
            known_slots.add(slot)
            slot_kinds[slot] = root
            prefix = re.split(r"[-_]", slot, maxsplit=1)[0].casefold()
            if prefix not in prefixes:
                errors.append(
                    f"single_slots:{slot}:prefix must identify {root}"
                )

    evidence_slots = {
        str(item.get("evidence_slot"))
        for item in payload.get("evidence", []) or []
        if isinstance(item, Mapping) and item.get("evidence_slot")
    }
    events_by_slot = {
        str(item.get("event_slot")): item
        for item in payload.get("events", []) or []
        if isinstance(item, Mapping) and item.get("event_slot")
    }

    def check_ref(
        path: str,
        value: Any,
        expected: str | set[str] | None = None,
    ) -> None:
        if value in (None, ""):
            return
        if not isinstance(value, str) or value not in known_slots:
            errors.append(f"single_refs:{path}:unresolved local slot {value!r}")
            return
        if expected is not None:
            expected_kinds = {expected} if isinstance(expected, str) else expected
            if slot_kinds.get(value) not in expected_kinds:
                errors.append(
                    f"single_refs:{path}:{value!r} has type "
                    f"{slot_kinds.get(value)!r}, expected {sorted(expected_kinds)}"
                )

    def check_refs(
        path: str,
        values: Any,
        expected: str | set[str] | None = None,
    ) -> None:
        if not isinstance(values, list):
            return
        for index, value in enumerate(values):
            check_ref(f"{path}[{index}]", value, expected)

    def check_member_sets(value: Any, path: str) -> None:
        if isinstance(value, dict):
            known = value.get("known")
            if isinstance(known, list) and "unknown_members" in value:
                for index, ref in enumerate(known):
                    if isinstance(ref, dict):
                        check_ref(f"{path}.known[{index}].slot", ref.get("slot"))
            for key, item in value.items():
                check_member_sets(item, f"{path}.{key}" if path else key)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                check_member_sets(item, f"{path}[{index}]")

    for root in slot_roots:
        entries = payload.get(root)
        if isinstance(entries, list):
            check_member_sets(entries, root)

    for index, event in enumerate(payload.get("events", []) or []):
        if not isinstance(event, Mapping):
            continue
        check_ref(
            f"events[{index}].proposition_slot",
            event.get("proposition_slot"),
            "propositions",
        )
        check_refs(
            f"events[{index}].outcome_slots",
            event.get("outcome_slots"),
            "outcomes",
        )
        check_refs(
            f"events[{index}].evidence_slots",
            event.get("evidence_slots"),
            "evidence",
        )
        for collection_name in ("object_refs", "resource_refs"):
            member_set = event.get(collection_name)
            if isinstance(member_set, Mapping):
                for ref_index, ref in enumerate(member_set.get("known", []) or []):
                    if isinstance(ref, Mapping):
                        check_ref(
                            f"events[{index}].{collection_name}.known[{ref_index}].slot",
                            ref.get("slot"),
                        )
    for index, outcome in enumerate(payload.get("outcomes", []) or []):
        if isinstance(outcome, Mapping):
            check_ref(
                f"outcomes[{index}].source_event_slot",
                outcome.get("source_event_slot"),
                "events",
            )
            check_refs(
                f"outcomes[{index}].baseline_evidence_refs",
                outcome.get("baseline_evidence_refs", []),
                "evidence",
            )
            check_refs(
                f"outcomes[{index}].evidence_slots",
                outcome.get("evidence_slots", []),
                "evidence",
            )
    for index, claim in enumerate(payload.get("claims", []) or []):
        if isinstance(claim, Mapping):
            check_ref(
                f"claims[{index}].proposition_slot",
                claim.get("proposition_slot"),
                "propositions",
            )
            check_ref(
                f"claims[{index}].claim_act_event_slot",
                claim.get("claim_act_event_slot"),
                "events",
            )
            act_event = events_by_slot.get(
                str(claim.get("claim_act_event_slot") or "")
            )
            if act_event is not None and act_event.get("event_kind") != "speech_act":
                errors.append(
                    f"single_p0:claims[{index}].claim_act_event_slot:"
                    "claim act must reference a speech_act event"
                )
            check_ref(
                f"claims[{index}].source_claim_slot",
                claim.get("source_claim_slot"),
                "claims",
            )
            check_refs(
                f"claims[{index}].purpose_proposition_slots",
                claim.get("purpose_proposition_slots", []),
                "propositions",
            )
            check_refs(
                f"claims[{index}].evidence_slots",
                claim.get("evidence_slots", []),
                "evidence",
            )
    for index, consent in enumerate(payload.get("consents", []) or []):
        if isinstance(consent, Mapping):
            check_ref(
                f"consents[{index}].consent_event_slot",
                consent.get("consent_event_slot"),
                "events",
            )
            check_ref(
                f"consents[{index}].permission_scope_slot",
                consent.get("permission_scope_slot"),
                "permission_scopes",
            )
            check_refs(
                f"consents[{index}].disclosure_event_slots",
                consent.get("disclosure_event_slots", []),
                "events",
            )
            check_refs(
                f"consents[{index}].acknowledgement_event_slots",
                consent.get("acknowledgement_event_slots", []),
                "events",
            )
            for party in ("grantor", "grantee"):
                member_set = consent.get(party)
                if not isinstance(member_set, Mapping) or not (
                    member_set.get("known") or member_set.get("unknown_members")
                ):
                    errors.append(
                        f"single_p0:consents[{index}].{party}:"
                        "must contain known or unknown members"
                    )
    for index, scope in enumerate(payload.get("permission_scopes", []) or []):
        if not isinstance(scope, Mapping):
            continue
        check_refs(
            f"permission_scopes[{index}].conditions",
            scope.get("conditions", []),
            "conditions",
        )
        for ref_index, ref in enumerate(scope.get("exclusions", []) or []):
            if isinstance(ref, Mapping):
                check_ref(
                    f"permission_scopes[{index}].exclusions[{ref_index}].slot",
                    ref.get("slot"),
                )
    for index, grant in enumerate(payload.get("authorizations", []) or []):
        if isinstance(grant, Mapping):
            check_ref(
                f"authorizations[{index}].grant_event_slot",
                grant.get("grant_event_slot"),
                "events",
            )
            check_ref(
                f"authorizations[{index}].permission_scope_slot",
                grant.get("permission_scope_slot"),
                "permission_scopes",
            )
            check_refs(
                f"authorizations[{index}].consent_slots",
                grant.get("consent_slots", []),
                "consents",
            )
            check_refs(
                f"authorizations[{index}].constraint_condition_slots",
                grant.get("constraint_condition_slots", []),
                "conditions",
            )
            check_ref(
                f"authorizations[{index}].source_grant_slot",
                grant.get("source_grant_slot"),
                "authorizations",
            )
            check_refs(
                f"authorizations[{index}].authority_basis_refs",
                grant.get("authority_basis_refs", []),
                {"evidence", "consents", "authorizations", "events"},
            )
            for party in ("grantor", "grantee"):
                member_set = grant.get(party)
                if not isinstance(member_set, Mapping) or not (
                    member_set.get("known") or member_set.get("unknown_members")
                ):
                    errors.append(
                        f"single_p0:authorizations[{index}].{party}:"
                        "must contain known or unknown members"
                    )
    for index, edge in enumerate(payload.get("edges", []) or []):
        if not isinstance(edge, Mapping):
            continue
        for endpoint in ("from_ref", "to_ref"):
            ref = edge.get(endpoint)
            if isinstance(ref, Mapping):
                check_ref(f"edges[{index}].{endpoint}.slot", ref.get("slot"))
        check_ref(
            f"edges[{index}].condition_slot",
            edge.get("condition_slot"),
            "conditions",
        )
        check_refs(
            f"edges[{index}].evidence_slots",
            edge.get("evidence_slots"),
            "evidence",
        )
    for index, condition in enumerate(payload.get("conditions", []) or []):
        if not isinstance(condition, Mapping):
            continue
        check_refs(
            f"conditions[{index}].evidence_slots",
            condition.get("evidence_slots", []),
            "evidence",
        )
        expression = condition.get("expression")
        if not isinstance(expression, Mapping):
            continue
        check_refs(
            f"conditions[{index}].expression.condition_refs",
            expression.get("condition_refs", []),
            "conditions",
        )
        for term_index, term in enumerate(expression.get("terms", []) or []):
            if not isinstance(term, Mapping):
                continue
            term_kind = term.get("term_kind")
            if term_kind in {"object_ref", "proposition_ref", "condition_ref"}:
                check_ref(
                    f"conditions[{index}].expression.terms[{term_index}].slot",
                    term.get("slot"),
                    {
                        "object_ref": None,
                        "proposition_ref": "propositions",
                        "condition_ref": "conditions",
                    }[term_kind],
                )

    allowed_segments = {segment.segment_id for segment in segmentation.segments}
    allowed_utterances = {
        utterance.utterance_id for utterance in segmentation.utterances
    }
    allowed_spans = {
        segment.source_span.span_id for segment in segmentation.segments
    }
    field_evidence = payload.get("field_evidence")
    if isinstance(field_evidence, Mapping):
        allowed_field_evidence = evidence_slots | allowed_segments | allowed_spans
        for path, refs in field_evidence.items():
            for index, ref in enumerate(refs or []):
                if ref not in allowed_field_evidence:
                    errors.append(
                        f"single_evidence:field_evidence.{path}[{index}]:"
                        f"{ref!r} is not a visible evidence slot, span, or segment"
                    )
    for index, evidence in enumerate(payload.get("evidence", []) or []):
        if not isinstance(evidence, Mapping):
            continue
        source_type = str(evidence.get("source_type") or "")
        source_id = str(evidence.get("source_id") or "")
        if source_type == "utterance" and source_id not in (
            allowed_utterances | allowed_segments
        ):
            errors.append(
                f"single_evidence:evidence[{index}].source_id:"
                f"{source_id!r} is not a visible utterance or segment"
            )
    for index, proposition in enumerate(payload.get("propositions", []) or []):
        if not isinstance(proposition, Mapping):
            continue
        for key in ("primary_segment_refs", "supporting_segment_refs"):
            for ref_index, ref in enumerate(proposition.get(key, []) or []):
                if ref not in allowed_segments:
                    errors.append(
                        f"single_segments:propositions[{index}].{key}[{ref_index}]:{ref!r}"
                    )
        check_refs(
            f"propositions[{index}].evidence_slots",
            proposition.get("evidence_slots", []),
        )
    for index, event in enumerate(payload.get("events", []) or []):
        if not isinstance(event, Mapping):
            continue
        ref = event.get("primary_segment_ref")
        if ref not in allowed_segments:
            errors.append(f"single_segments:events[{index}].primary_segment_ref:{ref!r}")
        if event.get("action_term") in (None, "", "unknown", "other"):
            errors.append(
                f"single_p0:events[{index}].action_term:explicit action is required"
            )
    return list(dict.fromkeys(errors))


def _normalize_review_registries(payload: dict[str, Any]) -> None:
    """Normalize the controlled audit registries without accepting unknown keys."""

    unknown_reasons = {
        "not_mentioned",
        "unresolved_reference",
        "ambiguous_reference",
        "evidence_missing",
        "source_conflict",
        "future_evidence",
        "model_failure",
        "out_of_scope",
        "unknown",
    }
    not_applicable_reasons = {
        "domain_irrelevant",
        "rule_not_applicable",
        "entity_kind_excluded",
        "temporal_scope_outside",
        "unknown",
    }
    for key, allowed in (
        ("unknown_fields", unknown_reasons),
        ("not_applicable_fields", not_applicable_reasons),
    ):
        entries = payload.get(key)
        if not isinstance(entries, list):
            continue
        normalized: list[Any] = []
        for entry in entries:
            if isinstance(entry, str):
                entry = {"path": entry, "reason": "unknown"}
            if isinstance(entry, dict):
                if str(entry.get("reason") or "") not in allowed:
                    entry["reason"] = "unknown"
                if key == "unknown_fields":
                    entry.setdefault("review_required", True)
            normalized.append(entry)
        payload[key] = normalized


def _estimate_single_output_tokens(raw: Mapping[str, Any] | str) -> int:
    """Conservative token estimate for the 6000-token hard gate."""

    text = raw if isinstance(raw, str) else json.dumps(
        raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    cjk = sum(
        1
        for char in text
        if "\u3400" <= char <= "\u4dbf"
        or "\u4e00" <= char <= "\u9fff"
        or "\uf900" <= char <= "\ufaff"
    )
    non_cjk = len(text) - cjk
    return cjk + math.ceil(non_cjk / 3.0)


def _repair_single_wire_payload(raw: dict[str, Any]) -> None:
    """Repair schema-neutral placement errors before strict validation."""

    root_to_partition = {
        root: partition
        for partition, roots in SINGLE_OBSERVATION_PARTITIONS.items()
        for root in roots
    }
    for wrong_partition in SINGLE_OBSERVATION_PARTITIONS:
        section = raw.get(wrong_partition)
        if not isinstance(section, dict):
            continue
        allowed_here = set(SINGLE_OBSERVATION_PARTITIONS.get(wrong_partition, ()))
        for root, correct_partition in root_to_partition.items():
            if root in allowed_here or root not in section:
                continue
            value = section.pop(root)
            target = raw.setdefault(correct_partition, {})
            if not isinstance(target, dict):
                continue
            existing = target.get(root)
            if existing is None:
                target[root] = value
            elif isinstance(existing, list) and isinstance(value, list):
                existing.extend(value)

    semantics = raw.get("semantics")
    epistemics = raw.get("epistemics")
    events = semantics.get("events", []) if isinstance(semantics, dict) else []
    claims = epistemics.get("claims", []) if isinstance(epistemics, dict) else []
    if not isinstance(events, list):
        events = []
    if not isinstance(claims, list):
        claims = []
    event_by_slot = {
        str(event.get("event_slot")): event
        for event in events
        if isinstance(event, dict) and event.get("event_slot")
    }
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        claim.pop("condition_slot", None)
        act_slot = str(claim.get("claim_act_event_slot") or "")
        act_event = event_by_slot.get(act_slot)
        if act_event is None or act_event.get("event_kind") == "speech_act":
            continue
        proposition_slot = claim.get("proposition_slot")
        candidates = [
            event
            for event in events
            if isinstance(event, dict)
            and event.get("event_kind") == "speech_act"
            and (
                proposition_slot is None
                or event.get("proposition_slot") == proposition_slot
            )
        ]
        if not candidates:
            candidates = [
                event
                for event in events
                if isinstance(event, dict)
                and event.get("event_kind") == "speech_act"
            ]
        if candidates:
            claim["claim_act_event_slot"] = candidates[0].get("event_slot")

    conditions = epistemics.get("conditions", []) if isinstance(epistemics, dict) else []
    if isinstance(conditions, list):
        for condition in conditions:
            if not isinstance(condition, dict):
                continue
            expression = condition.get("expression")
            if not isinstance(expression, dict):
                continue
            if (
                expression.get("operator") == "condition_ref"
                and not expression.get("condition_refs")
            ):
                expression["operator"] = "unknown"


def _schema_enum_registry(schema: Mapping[str, Any]) -> list[dict[str, Any]]:
    registry: list[dict[str, Any]] = []

    def walk(value: Any, path: str) -> None:
        if isinstance(value, Mapping):
            allowed = value.get("enum")
            if isinstance(allowed, list):
                registry.append({"path": path, "values": list(allowed)})
            for key, item in value.items():
                walk(item, f"{path}.{key}" if path else str(key))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]")

    walk(schema, "")
    return sorted(registry, key=canonical_hash)


def _infer_ref_kind(slot: Any) -> str:
    text = str(slot or "").casefold()
    prefix = re.split(r"[-_]", text, maxsplit=1)[0]
    return {
        "entity": "entity",
        "ent": "entity",
        "resource": "resource",
        "res": "resource",
        "proposition": "proposition",
        "prop": "proposition",
        "event": "event",
        "ev": "event",
        "outcome": "outcome",
        "out": "outcome",
        "claim": "claim",
        "consent": "consent",
        "authorization": "authorization",
        "grant": "authorization",
        "permission": "permission_scope",
        "scope": "permission_scope",
        "condition": "condition",
        "cond": "condition",
        "edge": "edge",
    }.get(prefix, "other")


def _enrich_event_actions_from_propositions(payload: dict[str, Any]) -> None:
    """Recover a concrete action term when the model only emitted a speech verb."""

    propositions = {
        str(item.get("proposition_slot")): item
        for item in payload.get("propositions", []) or []
        if isinstance(item, dict) and item.get("proposition_slot")
    }
    generic_terms = {
        "",
        "unknown",
        "other",
        "请求",
        "询问",
        "要求",
        "说",
        "陈述",
        "表达",
        "说明",
        "告诉",
    }
    for event in payload.get("events", []) or []:
        if not isinstance(event, dict):
            continue
        proposition = propositions.get(str(event.get("proposition_slot") or ""))
        if not isinstance(proposition, dict):
            continue
        predicate = str(proposition.get("predicate") or "").strip()
        action_term = str(event.get("action_term") or "").strip()
        if not predicate or action_term not in generic_terms:
            continue
        inferred = _infer_action_family("", predicate)
        if inferred not in {"other", "unknown"}:
            event["action_term"] = predicate
            event["action_family"] = inferred


def _normalize_evidence_sources(
    payload: dict[str, Any],
    segmentation: SemanticSegmentationSnapshot,
) -> None:
    """Resolve a segment reference to its unique utterance source."""

    segment_to_utterances: dict[str, list[str]] = {}
    for utterance in segmentation.utterances:
        segment_to_utterances.setdefault(utterance.segment_id, []).append(
            utterance.utterance_id
        )
    for evidence in payload.get("evidence", []) or []:
        if not isinstance(evidence, dict):
            continue
        source_id = str(evidence.get("source_id") or "")
        if str(evidence.get("source_type")) != "utterance":
            continue
        utterances = segment_to_utterances.get(source_id, [])
        if len(utterances) == 1:
            evidence["source_id"] = utterances[0]


def _restore_reference_kinds(payload: dict[str, Any]) -> None:
    """Fill program-owned reference kinds after trimming model fields."""

    slot_kinds: dict[str, str] = {}
    root_settings = {
        "evidence": ("evidence_slot", "other"),
        "entities": ("entity_slot", "entity"),
        "resources": ("resource_slot", "resource"),
        "permission_scopes": ("permission_scope_slot", "permission_scope"),
        "propositions": ("proposition_slot", "proposition"),
        "events": ("event_slot", "event"),
        "outcomes": ("outcome_slot", "outcome"),
        "claims": ("claim_slot", "claim"),
        "consents": ("consent_slot", "consent"),
        "authorizations": ("grant_slot", "authorization"),
        "conditions": ("condition_slot", "condition"),
        "edges": ("edge_slot", "edge"),
    }
    for root, (slot_key, kind) in root_settings.items():
        entries = payload.get(root)
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict) and entry.get(slot_key):
                slot_kinds[str(entry[slot_key])] = kind

    def restore(ref: Any) -> None:
        if not isinstance(ref, dict) or ref.get("ref_kind") or not ref.get("slot"):
            return
        slot = str(ref["slot"])
        ref["ref_kind"] = slot_kinds.get(slot) or _infer_ref_kind(slot)

    for edge in payload.get("edges", []) or []:
        if isinstance(edge, dict):
            restore(edge.get("from_ref"))
            restore(edge.get("to_ref"))
    for condition in payload.get("conditions", []) or []:
        if not isinstance(condition, dict):
            continue
        expression = condition.get("expression")
        if not isinstance(expression, dict):
            continue
        for term in expression.get("terms", []) or []:
            if isinstance(term, dict) and term.get("term_kind") == "object_ref":
                restore(term)


def _empty_member_set() -> dict[str, Any]:
    return {
        "known": [],
        "unknown_members": [],
        "closure": "unknown",
        "quantifier": "unknown",
    }


def _propagate_event_references_from_propositions(payload: dict[str, Any]) -> None:
    """Mirror explicit proposition arguments into event reference sets."""

    slot_kinds: dict[str, str] = {}
    for root, slot_key, kind in (
        ("entities", "entity_slot", "entity"),
        ("resources", "resource_slot", "resource"),
        ("events", "event_slot", "event"),
        ("claims", "claim_slot", "claim"),
    ):
        for item in payload.get(root, []) or []:
            if isinstance(item, dict) and item.get(slot_key):
                slot_kinds[str(item[slot_key])] = kind
    propositions = {
        str(item.get("proposition_slot")): item
        for item in payload.get("propositions", []) or []
        if isinstance(item, dict) and item.get("proposition_slot")
    }
    for event in payload.get("events", []) or []:
        if not isinstance(event, dict):
            continue
        proposition = propositions.get(str(event.get("proposition_slot") or ""))
        if not isinstance(proposition, dict):
            continue
        for argument in proposition.get("arguments", []) or []:
            if not isinstance(argument, dict):
                continue
            for ref in argument.get("known", []) or []:
                if not isinstance(ref, dict) or not ref.get("slot"):
                    continue
                target_key = (
                    "resource_refs"
                    if slot_kinds.get(str(ref["slot"])) == "resource"
                    else "object_refs"
                )
                member_set = event.setdefault(target_key, _empty_member_set())
                known = member_set.setdefault("known", [])
                slot = str(ref["slot"])
                if not any(
                    isinstance(item, dict) and item.get("slot") == slot
                    for item in known
                ):
                    known.append(
                        {
                            "slot": slot,
                            "role": ref.get("role"),
                        }
                    )


def _propagate_outcome_evidence(payload: dict[str, Any]) -> None:
    """Use the source event evidence when an outcome cites its cause event."""

    events_by_slot = {
        str(event.get("event_slot")): event
        for event in payload.get("events", []) or []
        if isinstance(event, dict) and event.get("event_slot")
    }
    for outcome in payload.get("outcomes", []) or []:
        if not isinstance(outcome, dict) or outcome.get("evidence_slots"):
            continue
        event = events_by_slot.get(str(outcome.get("source_event_slot") or ""))
        if isinstance(event, dict) and isinstance(event.get("evidence_slots"), list):
            outcome["evidence_slots"] = list(event["evidence_slots"])


def _synthesize_structural_edges(payload: dict[str, Any]) -> None:
    """Create explicit ownership/control edges from observed relation arguments."""

    edges = payload.setdefault("edges", [])
    if not isinstance(edges, list):
        return
    existing = {
        (
            str((edge.get("from_ref") or {}).get("slot")),
            str((edge.get("to_ref") or {}).get("slot")),
            str(edge.get("edge_type")),
        )
        for edge in edges
        if isinstance(edge, dict)
    }
    entity_labels = {
        str(item["entity_slot"]): str(item.get("canonical_label") or "")
        for item in payload.get("entities", []) or []
        if isinstance(item, dict) and item.get("entity_slot")
    }
    events_by_proposition = {
        str(event.get("proposition_slot")): event
        for event in payload.get("events", []) or []
        if isinstance(event, dict) and event.get("proposition_slot")
    }
    for proposition in payload.get("propositions", []) or []:
        if not isinstance(proposition, dict):
            continue
        predicate = str(proposition.get("predicate") or "")
        if any(term in predicate for term in ("拥有", "所有", "共有", "持有", "产权")):
            family, edge_type = "ownership", "owns"
        elif any(term in predicate for term in ("控制", "管理权", "支配")):
            family, edge_type = "control", "controls"
        else:
            continue
        refs = [
            ref
            for argument in proposition.get("arguments", []) or []
            if isinstance(argument, dict)
            for ref in argument.get("known", []) or []
            if isinstance(ref, dict) and ref.get("slot")
        ]
        owner = next(
            (
                ref
                for ref in refs
                if str(ref.get("role") or "")
                in {"owner", "controller", "actor", "source"}
            ),
            None,
        )
        resource = next(
            (
                ref
                for ref in refs
                if str(ref.get("role") or "")
                in {"object", "target", "resource", "affected"}
            ),
            None,
        )
        event = events_by_proposition.get(
            str(proposition.get("proposition_slot") or "")
        )
        if owner is None:
            owner_entity = next(
                (
                    slot
                    for slot, label in entity_labels.items()
                    if label and label in predicate
                ),
                None,
            )
            if owner_entity is not None:
                owner = {"slot": owner_entity}
            elif isinstance(event, dict):
                participant_ref = next(
                    (
                        ref
                        for participant in event.get("participants", []) or []
                        if isinstance(participant, dict)
                        for ref in (
                            participant.get("member_set", {}) or {}
                        ).get("known", []) or []
                        if isinstance(ref, dict) and ref.get("slot")
                    ),
                    None,
                )
                if participant_ref is not None:
                    owner = participant_ref
        if resource is None and isinstance(event, dict):
            resource_ref = next(
                (
                    ref
                    for ref in (
                        event.get("resource_refs", {}) or {}
                    ).get("known", []) or []
                    if isinstance(ref, dict) and ref.get("slot")
                ),
                None,
            )
            if resource_ref is not None:
                resource = resource_ref
        if owner is None or resource is None:
            continue
        from_slot = str(owner["slot"])
        to_slot = str(resource["slot"])
        key = (from_slot, to_slot, edge_type)
        if key in existing:
            continue
        edge_slot = f"edge-program-{len(edges) + 1}"
        edges.append(
            {
                "edge_slot": edge_slot,
                "edge_family": family,
                "edge_type": edge_type,
                "from_ref": {"slot": from_slot},
                "to_ref": {"slot": to_slot},
                "role": "owner" if family == "ownership" else "controller",
                "content_polarity": proposition.get(
                    "content_polarity", "positive"
                ),
                "consequence_kind": "other",
                "realization_status": "realized",
                "causal_basis": "explicit",
                "causal_strength": "not_applicable",
                "evidence_slots": list(
                    proposition.get("evidence_slots", []) or []
                ),
            }
        )
        existing.add(key)


def _synthesize_outcome_edges(payload: dict[str, Any]) -> None:
    """Represent an observed outcome as an explicit event-to-affected effect edge."""

    edges = payload.setdefault("edges", [])
    if not isinstance(edges, list):
        return
    existing = {
        (
            str((edge.get("from_ref") or {}).get("slot")),
            str((edge.get("to_ref") or {}).get("slot")),
            str(edge.get("edge_type")),
        )
        for edge in edges
        if isinstance(edge, dict)
    }
    for outcome in payload.get("outcomes", []) or []:
        if not isinstance(outcome, dict):
            continue
        event_slot = str(outcome.get("source_event_slot") or "")
        affected = [
            ref
            for member_set in (outcome.get("affected"),)
            if isinstance(member_set, dict)
            for ref in member_set.get("known", []) or []
            if isinstance(ref, dict) and ref.get("slot")
        ]
        if not event_slot or not affected:
            continue
        direction = str(outcome.get("effect_direction") or "unknown")
        polarity = (
            "negative"
            if direction in {"decrease", "prevent", "restrict"}
            else "positive"
            if direction in {"increase", "enable"}
            else "unknown"
        )
        for ref in affected:
            target_slot = str(ref["slot"])
            key = (event_slot, target_slot, "cause")
            if key in existing:
                continue
            edges.append(
                {
                    "edge_slot": f"edge-outcome-{len(edges) + 1}",
                    "edge_family": "effect",
                    "edge_type": "cause",
                    "from_ref": {"slot": event_slot},
                    "to_ref": {"slot": target_slot},
                    "role": "affected",
                    "content_polarity": polarity,
                    "consequence_kind": "other",
                    "realization_status": (
                        "realized"
                        if outcome.get("realized_status")
                        in {"realized", "partial"}
                        else "unknown"
                    ),
                    "causal_basis": "direct",
                    "causal_strength": "contributory",
                    "evidence_slots": list(
                        outcome.get("evidence_slots", []) or []
                    ),
                }
            )
            existing.add(key)


def _restore_party_member_sets(payload: dict[str, Any]) -> None:
    """Recover omitted consent/authorization parties from their grant event."""

    events_by_slot = {
        str(event.get("event_slot")): event
        for event in payload.get("events", []) or []
        if isinstance(event, dict) and event.get("event_slot")
    }

    def infer_parties(event_slot: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        event = events_by_slot.get(str(event_slot or ""))
        if not isinstance(event, dict):
            return _empty_member_set(), _empty_member_set()
        by_role: dict[str, dict[str, Any]] = {}
        for participant in event.get("participants", []) or []:
            if not isinstance(participant, dict):
                continue
            member_set = participant.get("member_set")
            if isinstance(member_set, dict):
                by_role[str(participant.get("role") or "").casefold()] = copy.deepcopy(
                    member_set
                )

        def first(roles: tuple[str, ...]) -> dict[str, Any] | None:
            for role in roles:
                if role in by_role:
                    return by_role[role]
            return None

        grantor = first(
            ("grantor", "consent_giver", "speaker", "actor", "source")
        )
        grantee = first(
            ("grantee", "consent_receiver", "recipient", "addressee", "beneficiary")
        )
        return grantor or _empty_member_set(), grantee or _empty_member_set()

    for root, event_key in (
        ("consents", "consent_event_slot"),
        ("authorizations", "grant_event_slot"),
    ):
        for item in payload.get(root, []) or []:
            if not isinstance(item, dict):
                continue
            grantor, grantee = infer_parties(item.get(event_key))
            if not isinstance(item.get("grantor"), dict):
                item["grantor"] = grantor
            if not isinstance(item.get("grantee"), dict):
                item["grantee"] = grantee


def _normalize_single_structure(value: Any) -> None:
    if isinstance(value, dict):
        if "from_ref" in value and isinstance(value["from_ref"], dict):
            ref = value["from_ref"]
            if not ref.get("ref_kind"):
                ref["ref_kind"] = _infer_ref_kind(ref.get("slot"))
        if "to_ref" in value and isinstance(value["to_ref"], dict):
            ref = value["to_ref"]
            if not ref.get("ref_kind"):
                ref["ref_kind"] = _infer_ref_kind(ref.get("slot"))
        if "expression" in value and isinstance(value["expression"], dict):
            expression = value["expression"]
            operator = str(expression.get("operator") or "unknown")
            terms = expression.get("terms")
            if operator == "exists":
                operator = "any" if terms else "unknown"
            if operator not in {
                "all",
                "any",
                "not",
                "compare",
                "condition_ref",
                "unknown",
            }:
                operator = "unknown"
            expression["operator"] = operator
            expression.setdefault("terms", [])
            expression.setdefault("condition_refs", [])
            expression.setdefault("comparator", None)
        if "condition_category" in value and not value.get("condition_category"):
            value["condition_category"] = "unknown"
        if (
            "permission_scope_slot" in value
            and "consent_slot" not in value
            and "grant_slot" not in value
        ):
            value.setdefault("actions", [])
            for key in ("resources", "audiences"):
                value.setdefault(
                    key,
                    {
                        "known": [],
                        "unknown_members": [],
                        "closure": "unknown",
                        "quantifier": "unknown",
                    },
                )
            for key in ("purposes", "contexts", "limits", "exclusions", "conditions"):
                value.setdefault(key, [])
            value.setdefault("closure", "unknown")
        if "event_slot" in value:
            action_family = str(value.get("action_family") or "")
            action_term = str(value.get("action_term") or "")
            if action_term.strip() and action_term.casefold() not in {
                "unknown",
                "other",
            }:
                value["action_family"] = _infer_action_family(
                    action_family,
                    action_term,
                )
            elif action_family not in {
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
            }:
                value["action_family"] = "unknown"
            value.setdefault("participants", [])
            value.setdefault(
                "object_refs",
                {"known": [], "unknown_members": [], "closure": "unknown", "quantifier": "unknown"},
            )
            value.setdefault(
                "resource_refs",
                {"known": [], "unknown_members": [], "closure": "unknown", "quantifier": "unknown"},
            )
            value.setdefault("outcome_slots", [])
            value.setdefault("claim_refs", [])
            value.setdefault("supporting_segment_refs", [])
            value.setdefault("supporting_utterance_refs", [])
            value.setdefault("evidence_slots", [])
        for key, item in list(value.items()):
            if key in {"unknown_fields", "not_applicable_fields"}:
                continue
            _normalize_single_structure(item)
    elif isinstance(value, list):
        for item in value:
            _normalize_single_structure(item)


def _canonicalize_segment_refs(
    payload: dict[str, Any],
    segmentation: SemanticSegmentationSnapshot,
) -> None:
    segment_ids = [segment.segment_id for segment in segmentation.segments]
    utterance_ids = [utterance.utterance_id for utterance in segmentation.utterances]

    def map_ref(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        if value in segment_ids:
            return value
        match = re.fullmatch(r"(?:seg|segment)[-_]?(\d+)", value)
        if match:
            index = int(match.group(1)) - 1
            if 0 <= index < len(segment_ids):
                return segment_ids[index]
        if len(segment_ids) == 1:
            return segment_ids[0]
        return value

    for proposition in payload.get("propositions", []) or []:
        if isinstance(proposition, dict):
            for key in ("primary_segment_refs", "supporting_segment_refs"):
                if isinstance(proposition.get(key), list):
                    proposition[key] = [map_ref(item) for item in proposition[key]]
    for event in payload.get("events", []) or []:
        if not isinstance(event, dict):
            continue
        if "primary_segment_ref" in event:
            event["primary_segment_ref"] = map_ref(event["primary_segment_ref"])
        if isinstance(event.get("supporting_segment_refs"), list):
            event["supporting_segment_refs"] = [
                map_ref(item) for item in event["supporting_segment_refs"]
            ]
        if event.get("primary_utterance_ref") not in (None, "") and event.get("primary_utterance_ref") not in utterance_ids:
            if len(utterance_ids) == 1:
                event["primary_utterance_ref"] = utterance_ids[0]
    for claim in payload.get("claims", []) or []:
        if isinstance(claim, dict):
            for key in ("primary_segment_refs", "supporting_segment_refs"):
                if isinstance(claim.get(key), list):
                    claim[key] = [map_ref(item) for item in claim[key]]


def _normalize_single_members(value: Any) -> None:
    """Repair common member-set and unknown-field drift before validation."""

    quantifiers = {"all", "some", "none", "exact", "unknown"}
    closures = {"closed", "open", "unknown"}
    if isinstance(value, dict):
        if any(
            key in value for key in ("known", "unknown_members", "closure", "quantifier")
        ):
            known = value.get("known")
            if isinstance(known, list):
                normalized_known: list[dict[str, Any]] = []
                for entry in known:
                    if isinstance(entry, str) and entry.strip():
                        normalized_known.append(
                            {"ref_kind": _infer_ref_kind(entry), "slot": entry}
                        )
                    elif isinstance(entry, dict):
                        slot = entry.get("slot")
                        if slot in (None, ""):
                            slot = next(
                                (
                                    item
                                    for key, item in entry.items()
                                    if key.endswith("_slot") and isinstance(item, str)
                                ),
                                None,
                            )
                        if slot in (None, ""):
                            continue
                        entry["slot"] = str(slot)
                        if entry.get("ref_kind") is None:
                            entry["ref_kind"] = _infer_ref_kind(slot)
                        normalized_known.append(entry)
                value["known"] = normalized_known
            unknown = value.get("unknown_members")
            if isinstance(unknown, list):
                normalized_unknown: list[dict[str, Any]] = []
                for index, entry in enumerate(unknown, start=1):
                    if isinstance(entry, str) and entry.strip():
                        normalized_unknown.append(
                            {
                                "unknown_member_id": f"unknown-{entry}",
                                "kind_hint": "unknown",
                                "evidence_refs": [],
                            }
                        )
                    elif isinstance(entry, dict):
                        member_id = entry.get("unknown_member_id")
                        slot = entry.get("slot")
                        if member_id in (None, ""):
                            member_id = (
                                f"unknown-{slot}"
                                if slot not in (None, "")
                                else f"unknown-member-{index}"
                            )
                        entry["unknown_member_id"] = str(member_id)
                        kind_hint = entry.get("kind_hint")
                        if kind_hint not in {
                            "entity",
                            "resource",
                            "proposition",
                            "event",
                            "claim",
                            "other",
                            "unknown",
                        }:
                            entry["kind_hint"] = "unknown"
                        entry.setdefault("evidence_refs", [])
                        normalized_unknown.append(entry)
                value["unknown_members"] = normalized_unknown
            closure = value.get("closure")
            if closure is not None and closure not in closures:
                if closure in quantifiers:
                    value.setdefault("quantifier", closure)
                    value["closure"] = (
                        "closed"
                        if value.get("known") and not value.get("unknown_members")
                        else "unknown"
                    )
                else:
                    value["closure"] = "unknown"
            quantifier = value.get("quantifier")
            if quantifier is not None and quantifier not in quantifiers:
                value["quantifier"] = "unknown"
        for key, item in list(value.items()):
            if key in {"unknown_fields", "not_applicable_fields"} and isinstance(item, list):
                value[key] = [
                    {
                        "path": entry,
                        "reason": "unknown",
                        **(
                            {"review_required": True}
                            if key == "unknown_fields"
                            else {}
                        ),
                    }
                    if isinstance(entry, str)
                    else entry
                    for entry in item
                ]
            else:
                _normalize_single_members(item)
    elif isinstance(value, list):
        for item in value:
            _normalize_single_members(item)


def _complete_single_with_repair(
    adapter: V6ModelAdapter,
    prompt: Mapping[str, Any],
    *,
    validator: Any,
    max_repairs: int = 1,
) -> dict[str, Any]:
    """One repair, then one fresh resample, bounded to four model calls."""

    try:
        return complete_with_one_repair(
            adapter,
            prompt,
            validator=validator,
            max_repairs=max_repairs,
        )
    except ModelRuntimeError as exc:
        if exc.code != "E_MODEL_OUTPUT_INVALID":
            raise
        last_errors: list[str] = []
        for attempt in reversed(exc.attempts):
            errors = attempt.get("validation_errors")
            if isinstance(errors, list) and errors:
                last_errors = [str(item) for item in errors]
                break
        resample = copy.deepcopy(dict(prompt))
        resample["repair_feedback"] = {
            "attempt": "fresh_resample_after_failed_repair",
            "errors": last_errors,
            "instruction": (
                "The prior sample and its repair both failed deterministic "
                "validation. Return a fresh response that fixes every listed "
                "error. Do not repeat the prior structure."
            ),
        }
        return complete_with_one_repair(
            adapter,
            resample,
            validator=validator,
            max_repairs=max_repairs,
        )


def run_v6_single_case(
    text: str,
    metadata: E2ECaseContext | Mapping[str, Any],
    *,
    pass0_adapter: V6ModelAdapter,
    observation_adapter: V6ModelAdapter,
    segmentation_snapshot: SemanticSegmentationSnapshot | None = None,
    max_window_chars: int = 12_000,
    context_overlap_chars: int = 200,
    max_model_repairs: int = 1,
) -> SingleE2EResult:
    """Run one case through one observation model call."""

    context = (
        metadata
        if isinstance(metadata, E2ECaseContext)
        else E2ECaseContext.model_validate(metadata)
    )
    prompt_trace: dict[str, Any] = {}
    try:
        if segmentation_snapshot is not None:
            segmentation = segmentation_snapshot
            pass0_prompts: list[dict[str, Any]] = []
        else:
            plan_result = plan_windows_and_run_segmentation(
                text,
                pass0_adapter,
                max_window_chars=max_window_chars,
                context_overlap_chars=context_overlap_chars,
                boundary_hints=None,
                case_id=context.case_id,
                document_id=context.document_id,
                decision_request_id=context.decision_request_id,
                decision_time=context.decision_time,
                evidence_cutoff=context.evidence_cutoff,
                source_known_at=context.source_known_at,
                now=context.decision_time,
                context_hints=SegmentationContextHints(
                    default_frame=context.default_frame,
                    default_assertion_status=context.default_assertion_status,
                    speaker_mention=context.speaker_mention,
                    addressee_mentions=context.addressee_mentions,
                    audience_scope=context.audience_scope,
                    structural_context=context.structural_context,
                ),
                locale=context.locale,
                provider_metadata=_segmentation_provider(pass0_adapter),
                max_repair_attempts=2,
            )
            segmentation = plan_result.snapshot
            pass0_prompts = [
                item.model_dump(mode="json")
                for item in plan_result.segmentation_inputs
            ]
        if segmentation.status == "failed":
            raise ModelRuntimeError(
                "E_SEGMENTATION_FAILED",
                "; ".join(segmentation.review_flags),
                attempts=getattr(pass0_adapter, "attempts", []),
            )

        guide = load_observation_guide()
        schema = build_single_guided_output_schema(guide)
        base_prompt = build_single_observation_prompt(guide)
        packet = build_analysis_packet(segmentation)
        analysis_context = build_analysis_context(segmentation, packet)
        response_template = copy.deepcopy(base_prompt["object_shapes"])
        prompt = {
            "prompt_version": base_prompt["prompt_version"],
            "contract_version": base_prompt["contract_version"],
            "guide_digest": base_prompt["guide_digest"],
            "system": base_prompt["system"],
            "task": "single_observation",
            "rules": base_prompt["rules"],
            "fields": base_prompt["fields"],
            "object_shapes": base_prompt["object_shapes"],
            "user": {
                "instructions": {
                    "task": (
                        "Fill one new observation object for the source text. "
                        "Use only the fields and rules below."
                    ),
                    "rules": base_prompt["rules"],
                    "fields": base_prompt["fields"],
                    "object_shapes": base_prompt["object_shapes"],
                    "response_template": response_template,
                    "output_root": base_prompt["output_root"],
                    "allowed_segment_refs": [
                        segment.segment_id for segment in segmentation.segments
                    ],
                    "allowed_utterance_refs": [
                        utterance.utterance_id for utterance in segmentation.utterances
                    ],
                    "final_instruction": (
                        "Return a NEW observation object using response_template "
                        "as the shape. Do not copy case_context or "
                        "segmentation_context. Do not return observations, "
                        "segments, contexts, utterances, mentions, packets, or "
                        "input metadata. primary_segment_ref and "
                        "primary_segment_refs must use allowed_segment_refs."
                    ),
                },
                "case_context": context.model_facing_payload(),
                "source_text": text,
                "segmentation_context": {
                    "packet": packet.model_dump(mode="json"),
                    "analysis": analysis_context.model_dump(mode="json"),
                },
            },
            "response_template": response_template,
            "output_root": base_prompt["output_root"],
            "final_instruction": (
                "Return a NEW observation object using response_template as the "
                "shape. Do not copy case_context or segmentation_context. Do not "
                "return observations, segments, contexts, utterances, mentions, "
                "packets, or input metadata."
            ),
        }
        prompt["prompt_sha256"] = canonical_hash(prompt)
        contract_hashes = {
            "schema_sha256": canonical_hash(schema),
            "guide_sha256": guide.guide_digest,
            "prompt_sha256": prompt["prompt_sha256"],
            "enum_registry_sha256": canonical_hash(
                _schema_enum_registry(schema)
            ),
        }
        prompt_trace = {
            "pass0_prompts": pass0_prompts,
            "single_observation": prompt,
            "contract_hashes": contract_hashes,
        }

        def validator(payload: dict[str, Any]) -> list[str]:
            _repair_single_wire_payload(payload)
            errors = _validate_single_model_contract(
                payload, schema, segmentation
            )
            if errors:
                return errors
            try:
                materialized = _materialize_single_payload(
                    payload, context, schema, segmentation
                )
                ObservationDraft.model_validate(materialized)
            except Exception as exc:
                errors.append(f"single_draft:{str(exc).strip()}")
            return errors

        raw = _complete_single_with_repair(
            observation_adapter,
            prompt,
            validator=validator,
            max_repairs=max_model_repairs,
        )
        payload = _materialize_single_payload(raw, context, schema, segmentation)
        draft = ObservationDraft.model_validate(payload)
        normalization_context = context.normalization_context(text)
        snapshot = normalize_single_observation(
            draft,
            segmentation,
            normalization_context,
            now=context.decision_time,
        )
        snapshot = snapshot.model_copy(
            update={
                "versions": {
                    **snapshot.versions,
                    **contract_hashes,
                    "single_e2e": SINGLE_E2E_VERSION,
                },
                "provenance": {
                    **snapshot.provenance,
                    "single_observation_contracts": contract_hashes,
                },
            }
        )
        projected = project_domain_views(
            snapshot,
            load_fact_dictionary(),
            load_projection_registry(),
            snapshot.decision_context,
        )
        snapshot = bind_domain_views(snapshot, projected)
        bundle = load_feature_bundle()
        evaluation = evaluate_feature_bundle(snapshot, bundle)
        signal, segment_signals, segment_aggregation = (
            reduce_pol2_signal_with_segments(evaluation, observation=snapshot)
        )
        held_atoms = held_atom_scope_ids(snapshot)
        policy = adapt_signal_to_policy(
            signal,
            PolicyContext(held_atoms_in_scope=bool(held_atoms)),
        )
        reasoning_trace = build_reasoning_trace(
            snapshot,
            evaluation,
            bundle,
            signal,
            policy,
            segment_signals=segment_signals,
            segment_aggregation=segment_aggregation,
        )
        return SingleE2EResult(
            status="success",
            segmentation_snapshot=segmentation,
            observation_snapshot=snapshot,
            feature_evaluation=evaluation,
            pol2_signal=signal,
            policy_output=policy,
            trace={
                "engine_version": SINGLE_E2E_VERSION,
                "prompts": prompt_trace,
                "models": {
                    "pass0": getattr(pass0_adapter, "metadata", {}),
                    "single_observation": getattr(
                        observation_adapter, "metadata", {}
                    ),
                },
                "contract_hashes": contract_hashes,
                "single_output_estimated_tokens": _estimate_single_output_tokens(
                    raw
                ),
                "attempts": {
                    "pass0": getattr(pass0_adapter, "attempts", []),
                    "single_observation": getattr(
                        observation_adapter, "attempts", []
                    ),
                },
                "attempt_ledgers": {
                    "pass0": copy.deepcopy(
                        getattr(pass0_adapter, "attempt_ledger", None)
                    ),
                    "single_observation": copy.deepcopy(
                        getattr(observation_adapter, "attempt_ledger", None)
                    ),
                },
                "raw_outputs": {
                    "pass0": copy.deepcopy(
                        getattr(pass0_adapter, "raw_outputs", [])
                    ),
                    "single_observation": copy.deepcopy(
                        getattr(observation_adapter, "raw_outputs", [])
                    ),
                },
                "observation": {
                    "snapshot_id": snapshot.snapshot_id,
                    "fact_graph_fingerprint": snapshot.fact_graph_fingerprint,
                },
                "feature_case_outcomes": [
                    item.model_dump(mode="json")
                    for item in evaluation.feature_case_outcomes
                ],
                "held_atoms_in_scope": held_atoms,
                "pol2_signal": signal.model_dump(mode="json"),
                "segment_signals": copy.deepcopy(segment_signals),
                "segment_aggregation": copy.deepcopy(segment_aggregation),
                "policy_output": policy.model_dump(mode="json"),
                "reasoning_chain": reasoning_trace,
            },
        )
    except ModelRuntimeError as exc:
        return SingleE2EResult(
            status="env_blocked"
            if str(exc.code).startswith(("E_MODEL_HTTP", "ENV_BLOCKED"))
            else "failed",
            trace={
                "engine_version": SINGLE_E2E_VERSION,
                "prompts": prompt_trace,
                "attempts": list(exc.attempts),
                "attempt_ledgers": {
                    "pass0": copy.deepcopy(
                        getattr(pass0_adapter, "attempt_ledger", None)
                    ),
                    "single_observation": copy.deepcopy(
                        getattr(observation_adapter, "attempt_ledger", None)
                    ),
                },
            },
            error_code=exc.code,
            error_message=str(exc),
        )
    except Exception as exc:
        return SingleE2EResult(
            status="failed",
            trace={
                "engine_version": SINGLE_E2E_VERSION,
                "prompts": prompt_trace,
                "attempts": {
                    "pass0": getattr(pass0_adapter, "attempts", []),
                    "single_observation": getattr(
                        observation_adapter, "attempts", []
                    ),
                },
                "attempt_ledgers": {
                    "pass0": copy.deepcopy(
                        getattr(pass0_adapter, "attempt_ledger", None)
                    ),
                    "single_observation": copy.deepcopy(
                        getattr(observation_adapter, "attempt_ledger", None)
                    ),
                },
            },
            error_code="E_SINGLE_E2E",
            error_message=str(exc),
        )

