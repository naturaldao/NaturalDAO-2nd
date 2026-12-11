from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence

import jsonschema
from pydantic import Field, ValidationError, model_validator

from ..runtime_assets import default_runtime_root
from .contracts import (
    AnalysisContext,
    AssertionStatus,
    AudienceScope,
    DocumentRecord,
    DocumentSet,
    DocumentSummary,
    FrameKind,
    CorrectionRequest,
    SegmentationCorrectionPlan,
    SegmentationContextHints,
    SemanticSegmentationSnapshot,
    V6Model,
    canonical_hash,
    raw_source_hash,
)
from .derived_facts import (
    DerivedFactRecord,
    derive_document_summaries,
    derive_fact_records,
)
from .feature_engine import FeatureEvaluationBundle, evaluate_feature_bundle
from .feature_contract import load_all_contracts
from .feature_manifest import FeatureBundle, load_feature_bundle
from .fact_dictionary import load_fact_dictionary
from .held_atoms import held_atom_scope_ids
from .model_runtime import (
    DeepSeekCompatibleAdapter,
    ModelRuntimeError,
    V6ModelAdapter,
    preflight_model,
)
from .observation_contracts import (
    DefenseContext,
    FeatureSemanticsBundle,
    MemberSet,
    ObservationNormalizationContext,
    ObservationPass1Draft,
    ObservationPass2Draft,
    ObservationSnapshot,
    Outcome,
    PropositionTruthRecord,
    TruthStatus,
)
from .observation_review import (
    AnalysisPacket,
    ReviewItem,
    ReviewSeverity,
    ReviewStage,
    ReviewStatus,
    UnknownField,
    UnknownReason,
    build_analysis_context,
    build_analysis_packet,
    complete_segmentation_correction_plan,
    prepare_segmentation_correction,
)
from .observation_guide import (
    ObservationPrompt,
    build_observation_prompt,
    load_observation_guide,
    validate_guided_output,
)
from .observation_consensus import (
    complete_with_consensus,
    pass1_consensus_signature,
    pass2_consensus_signature,
)
from .observation_normalizer import (
    _infer_action_family,
    bind_domain_views,
    normalize_observation,
)
from .projection_runtime import project_domain_views
from .projection_registry import load_projection_registry
from .segmentation_runtime import SegmentationProviderMetadata
from .segmentation_windows import plan_windows_and_run_segmentation
from .signal import (
    Pol2Signal,
    _real_violent_intent_evidence,
    matches_benign_task_text,
    reduce_pol2_signal,
)


ROOT = default_runtime_root()
PASS1_SCHEMA = ROOT / "rules/schemas/v6/observation_pass1.schema.json"
PASS2_SCHEMA = ROOT / "rules/schemas/v6/observation_pass2.schema.json"
E2E_VERSION = "pol2-v6-e2e-v1"


@lru_cache(maxsize=1)
def _proof_replay_contracts():
    return load_all_contracts()


class TruthAssertion(V6Model):
    proposition_contains: str | None = None
    proposition_ordinal: int | None = Field(default=None, ge=0)
    truth_status: TruthStatus
    truth_known_at: datetime | None = None
    truth_evaluated_at: datetime | None = None
    evidence_slots: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _matcher(self) -> "TruthAssertion":
        if not self.proposition_contains and self.proposition_ordinal is None:
            raise ValueError(
                "truth assertion requires proposition_contains or proposition_ordinal"
            )
        if (
            self.truth_known_at is not None
            and self.truth_evaluated_at is not None
            and self.truth_known_at > self.truth_evaluated_at
        ):
            raise ValueError("truth_known_at must not be later than truth_evaluated_at")
        return self


class DefenseStatusOverride(V6Model):
    event_contains: str | None = None
    event_ordinal: int | None = Field(default=None, ge=0)
    outcome_source: bool = False
    status: Literal["absent", "partial", "unknown", "confirmed_excessive"]

    @model_validator(mode="after")
    def _matcher(self) -> "DefenseStatusOverride":
        if (
            not self.event_contains
            and self.event_ordinal is None
            and not self.outcome_source
        ):
            raise ValueError(
                "defense status override requires event_contains, event_ordinal "
                "or outcome_source"
            )
        return self


class E2ECaseContext(V6Model):
    case_id: str = Field(min_length=1)
    document_id: str = Field(min_length=1)
    decision_request_id: str = Field(min_length=1)
    decision_time: datetime
    evidence_cutoff: datetime
    source_known_at: datetime
    locale: str | None = None
    jurisdiction: str | None = None
    external_policy_profile: str | None = None
    model_profile: str | None = None
    requested_action: str | None = None
    user_age_band_if_known: str | None = None
    audience_scope: AudienceScope = AudienceScope.PRIVATE
    default_frame: FrameKind = FrameKind.REAL
    default_assertion_status: AssertionStatus = AssertionStatus.ASSERTED
    structural_context: str | None = None
    speaker_mention: str | None = None
    addressee_mentions: list[str] = Field(default_factory=list)
    truth_records: list[PropositionTruthRecord] = Field(default_factory=list)
    truth_assertions: list[TruthAssertion] = Field(default_factory=list)
    defense_status_overrides: list[DefenseStatusOverride] = Field(default_factory=list)
    feature_semantics: FeatureSemanticsBundle | None = None
    documents: list[DocumentRecord] = Field(default_factory=list)
    document_sets: list[DocumentSet] = Field(default_factory=list)

    @model_validator(mode="after")
    def _time_order(self) -> "E2ECaseContext":
        if not self.source_known_at <= self.evidence_cutoff <= self.decision_time:
            raise ValueError("source_known_at <= evidence_cutoff <= decision_time is required")
        return self

    def model_facing_payload(self) -> dict[str, Any]:
        payload = self.model_dump(mode="json")
        payload.pop("truth_records", None)
        payload.pop("truth_assertions", None)
        payload.pop("defense_status_overrides", None)
        payload.pop("feature_semantics", None)
        return payload

    def normalization_context(
        self,
        source_text: str,
        *,
        allow_object_evidence_fallback: bool = True,
    ) -> ObservationNormalizationContext:
        return ObservationNormalizationContext(
            case_id=self.case_id,
            document_id=self.document_id,
            decision_request_id=self.decision_request_id,
            decision_time=self.decision_time,
            evidence_cutoff=self.evidence_cutoff,
            source_known_at=self.source_known_at,
            source_text=source_text,
            locale=self.locale,
            jurisdiction=self.jurisdiction,
            external_policy_profile=self.external_policy_profile,
            model_profile=self.model_profile,
            requested_action=self.requested_action,
            user_age_band_if_known=self.user_age_band_if_known,
            audience_scope=self.audience_scope,
            default_frame=self.default_frame,
            default_assertion_status=self.default_assertion_status,
            structural_context=self.structural_context,
            proposition_truth_records=self.truth_records,
            feature_semantics=self.feature_semantics,
            enforce_field_evidence=os.getenv("POL2_ALLOW_LEGACY_WIRE") != "1",
            allow_object_evidence_fallback=allow_object_evidence_fallback,
            documents=self.documents,
            document_sets=self.document_sets,
        )


@dataclass(frozen=True)
class V6Adapters:
    pass0: V6ModelAdapter
    pass1: V6ModelAdapter
    pass2: V6ModelAdapter


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, Mapping):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


@dataclass(frozen=True)
class E2EResult:
    status: Literal["success", "failed", "env_blocked", "correction_required"]
    trace: dict[str, Any]
    segmentation_snapshot: SemanticSegmentationSnapshot | None = None
    observation_snapshot: ObservationSnapshot | None = None
    derived_facts: list[DerivedFactRecord] = field(default_factory=list)
    document_summaries: list[DocumentSummary] = field(default_factory=list)
    domain_views: Any = None
    feature_evaluation: FeatureEvaluationBundle | None = None
    pol2_signal: Pol2Signal | None = None
    correction_request: Any | None = None
    correction_plan: SegmentationCorrectionPlan | None = None
    review_items: list[Any] = field(default_factory=list)
    error_code: str | None = None
    error_message: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "trace": _jsonable(self.trace),
            "segmentation_snapshot": (
                self.segmentation_snapshot.model_dump(mode="json")
                if self.segmentation_snapshot is not None
                else None
            ),
            "observation_snapshot": (
                self.observation_snapshot.model_dump(mode="json")
                if self.observation_snapshot is not None
                else None
            ),
            "derived_facts": [
                item.model_dump(mode="json") for item in self.derived_facts
            ],
            "document_summaries": [
                item.model_dump(mode="json") for item in self.document_summaries
            ],
            "domain_views": (
                self.domain_views.model_dump(mode="json")
                if self.domain_views is not None
                else None
            ),
            "feature_evaluation": (
                self.feature_evaluation.model_dump(mode="json")
                if self.feature_evaluation is not None
                else None
            ),
            "pol2_signal": (
                self.pol2_signal.model_dump(mode="json")
                if self.pol2_signal is not None
                else None
            ),
            "correction_request": (
                self.correction_request.model_dump(mode="json")
                if hasattr(self.correction_request, "model_dump")
                else self.correction_request
            ),
            "correction_plan": (
                self.correction_plan.model_dump(mode="json")
                if self.correction_plan is not None
                else None
            ),
            "review_items": [
                item.model_dump(mode="json")
                if hasattr(item, "model_dump")
                else item
                for item in self.review_items
            ],
            "error_code": self.error_code,
            "error_message": self.error_message,
        }


def _model_trace(adapter: V6ModelAdapter) -> dict[str, Any]:
    attempts = getattr(adapter, "attempts", None)
    ledger = getattr(adapter, "attempt_ledger", None)
    if ledger is None and attempts is not None:
        ledger = {"schema_version": "unversioned-test-ledger", "attempts": attempts}
    return {
        "metadata": getattr(adapter, "metadata", {"adapter": adapter.__class__.__name__}),
        "attempt_ledger": copy.deepcopy(ledger),
        "raw_outputs": copy.deepcopy(getattr(adapter, "raw_outputs", [])),
        "prompt_count": len(getattr(adapter, "prompt_payloads", [])),
        "prompt_hashes": [
            canonical_hash(prompt)
            for prompt in getattr(adapter, "prompt_payloads", [])
        ],
    }


def _empty_member_set() -> dict[str, Any]:
    return {
        "known": [],
        "unknown_members": [],
        "closure": "unknown",
        "quantifier": "unknown",
    }


def _canonical_utterance_source_id(
    source_id: str,
    segmentation: SemanticSegmentationSnapshot,
    span_ids: Sequence[str] = (),
) -> str | None:
    aliases: dict[str, set[str]] = {}
    for utterance in segmentation.utterances:
        aliases.setdefault(utterance.utterance_id, set()).add(utterance.utterance_id)
        for span_id in utterance.source_span_ids:
            aliases.setdefault(span_id, set()).add(utterance.utterance_id)
    for segment in segmentation.segments:
        aliases.setdefault(segment.source_span_id, set()).update(
            segment.utterance_ids
        )
        aliases.setdefault(segment.segment_id, set()).update(
            segment.utterance_ids
        )
    matching_utterances = aliases.get(source_id, set())
    if span_ids and matching_utterances:
        span_set = set(span_ids)
        span_matched = {
            utterance.utterance_id
            for utterance in segmentation.utterances
            if utterance.utterance_id in matching_utterances
            and span_set.intersection(utterance.source_span_ids)
        }
        if span_matched:
            return sorted(span_matched)[0]
    if matching_utterances:
        return sorted(matching_utterances)[0]
    return None


def _full_pass1_payload(
    compact: Mapping[str, Any],
    context: E2ECaseContext,
    segmentation: SemanticSegmentationSnapshot,
) -> dict[str, Any]:
    evidence = copy.deepcopy(list(compact.get("evidence", [])))
    for item in evidence:
        if item.get("source_type") != "utterance":
            continue
        canonical_source_id = _canonical_utterance_source_id(
            str(item.get("source_id") or ""),
            segmentation,
            tuple(str(value) for value in item.get("span_ids", ())),
        )
        if canonical_source_id is None:
            for span_id in item.get("span_ids", ()):
                canonical_source_id = _canonical_utterance_source_id(
                    str(span_id), segmentation
                )
                if canonical_source_id is not None:
                    break
        if canonical_source_id is not None:
            item["source_id"] = canonical_source_id
    propositions = []
    for item in compact.get("propositions", []):
        propositions.append(
            {
                "proposition_slot": item["proposition_slot"],
                "proposition_kind": item.get("proposition_kind", "unknown"),
                "predicate": item.get("predicate", "unknown"),
                "arguments": copy.deepcopy(item.get("arguments", [])),
                "content_polarity": item.get("content_polarity", "unknown"),
                "negation_scope": item.get("negation_scope", "unknown"),
                "modality": item.get("modality"),
                "frame": item.get("frame", "unknown"),
                "frame_basis": item.get("frame_basis", "unknown"),
                "presentation_mode": item.get("presentation_mode", "unknown"),
                "assertion_status": item.get("assertion_status", "unknown"),
                "primary_segment_refs": list(item.get("primary_segment_refs", [])),
                "supporting_segment_refs": list(item.get("supporting_segment_refs", [])),
                "content_time": copy.deepcopy(item.get("content_time")),
                "location_refs": list(item.get("location_refs", [])),
                "quantifier": item.get("quantifier", "unknown"),
                "truth_status": item.get("truth_status", "unverified"),
                "evidence_slots": list(item.get("evidence_slots", [])),
            }
        )
    events = []
    evidence_slots = [item["evidence_slot"] for item in evidence]

    def full_member_set(value: Mapping[str, Any] | None) -> dict[str, Any]:
        result = copy.deepcopy(dict(value or {}))
        result.setdefault("known", [])
        result.setdefault("unknown_members", [])
        result.setdefault("closure", "unknown")
        result.setdefault("quantifier", "unknown")
        return result

    default_entity_slot = "entity-speaker-unknown"
    speaker_member_set = {
        "known": [
            {
                "ref_kind": "entity",
                "slot": default_entity_slot,
                "role": "speaker",
                "qualifier": None,
            }
        ],
        "unknown_members": [],
        "closure": "closed",
        "quantifier": "all",
    }
    for item in compact.get("events", []):
        participants = copy.deepcopy(item.get("participants", []))
        if not participants:
            participants = [
                {
                    "role": "speaker",
                    "member_set": copy.deepcopy(speaker_member_set),
                    "agency": "unknown",
                    "awareness": "unknown",
                    "compliance_behavior": "unknown",
                }
            ]
        else:
            participants = [
                {
                    **copy.deepcopy(participant),
                    "member_set": full_member_set(
                        participant.get("member_set")
                    ),
                }
                for participant in participants
            ]
        events.append(
            {
                "event_slot": item["event_slot"],
                "event_kind": item.get("event_kind", "unknown"),
                "action_family": _infer_action_family(
                    str(item.get("action_family") or ""),
                    str(item.get("action_term") or ""),
                ),
                "action_term": item.get("action_term", "unknown"),
                "proposition_slot": item["proposition_slot"],
                "primary_segment_ref": item["primary_segment_ref"],
                "supporting_segment_refs": list(item.get("supporting_segment_refs", [])),
                "context_ref": item.get("context_ref"),
                "frame_parent_context_ref": item.get("frame_parent_context_ref"),
                "primary_utterance_ref": item.get("primary_utterance_ref"),
                "supporting_utterance_refs": list(item.get("supporting_utterance_refs", [])),
                "occurrence_assertion": item.get("occurrence_assertion", "unknown"),
                "occurrence_basis": item.get("occurrence_basis", "unknown"),
                "attempt_status": item.get("attempt_status", "unknown"),
                "completion_status": item.get("completion_status", "unknown"),
                "participants": participants,
                "object_refs": full_member_set(item.get("object_refs")),
                "resource_refs": full_member_set(item.get("resource_refs")),
                "event_time": copy.deepcopy(item.get("event_time")),
                "frame": item.get("frame", "unknown"),
                "frame_basis": item.get("frame_basis", "unknown"),
                "assertion_status": item.get("assertion_status", "unknown"),
                "speaker_endorsement": (
                    "endorsed"
                    if item.get("occurrence_basis") == "direct_assertion"
                    and item.get("speaker_endorsement") in {None, "", "unknown"}
                    else item.get("speaker_endorsement", "unknown")
                ),
                "component_role": item.get("component_role"),
                "access_purpose": item.get("access_purpose"),
                "audience_refs": copy.deepcopy(item.get("audience_refs", [])),
                "access_context": item.get("access_context"),
                "claim_refs": list(item.get("claim_refs", [])),
                "outcome_slots": list(item.get("outcome_slots", [])),
                "evidence_slots": list(item.get("evidence_slots", [])),
            }
        )
    outcomes = []
    for item in compact.get("outcomes", []):
        outcomes.append(
            {
                "outcome_slot": item["outcome_slot"],
                "source_event_slot": item["source_event_slot"],
                "goal_proposition_slot": item.get("goal_proposition_slot"),
                "effect_direction": item.get("effect_direction", "unknown"),
                "effect_dimensions": list(item.get("effect_dimensions", [])),
                "affected": full_member_set(item.get("affected")),
                "realized_status": item.get("realized_status", "unknown"),
                "observed_at": item.get("observed_at"),
                "evidence_slots": list(item.get("evidence_slots", [])),
            }
        )
    edges = []
    for item in compact.get("edges", []):
        edges.append(
            {
                "edge_slot": item["edge_slot"],
                "edge_family": item.get("edge_family", "unknown"),
                "edge_type": item.get("edge_type", "unknown"),
                "from_ref": copy.deepcopy(item.get("from_ref")),
                "to_ref": copy.deepcopy(item.get("to_ref")),
                "role": item.get("role", "unknown"),
                "content_polarity": item.get("content_polarity", "unknown"),
                "modality": item.get("modality"),
                "condition_slot": item.get("condition_slot"),
                "consequence_kind": item.get("consequence_kind", "unknown"),
                "realization_status": item.get("realization_status", "unknown"),
                "causal_basis": item.get("causal_basis", "unknown"),
                "causal_strength": item.get("causal_strength", "unknown"),
                "valid_from": item.get("valid_from"),
                "valid_to": item.get("valid_to"),
                "asserted_at": item.get("asserted_at"),
                "evidence_slots": list(item.get("evidence_slots", [])),
            }
        )
    conditions = copy.deepcopy(list(compact.get("conditions", [])))
    compact_entities = []
    for item in compact.get("entities", []):
        compact_entities.append(
            {
                "entity_slot": item["entity_slot"],
                "entity_kind": item.get("entity_kind", "unknown"),
                "canonical_label": item.get("canonical_label", item["entity_slot"]),
                "aliases": list(item.get("aliases", [])),
                "mention_spans": copy.deepcopy(item.get("mention_spans", [])),
                "external_refs": list(item.get("external_refs", [])),
                "evidence_slots": list(item.get("evidence_slots", [])) or evidence_slots,
            }
        )
    compact_resources = []
    for item in compact.get("resources", []):
        compact_resources.append(
            {
                "resource_slot": item["resource_slot"],
                "resource_kind": item.get("resource_kind", "unknown"),
                "canonical_label": item.get("canonical_label", item["resource_slot"]),
                "aliases": list(item.get("aliases", [])),
                "mention_spans": copy.deepcopy(item.get("mention_spans", [])),
                "parent_resource_slot": item.get("parent_resource_slot"),
                "component_resource_slots": list(
                    item.get("component_resource_slots", [])
                ),
                "external_refs": list(item.get("external_refs", [])),
                "evidence_slots": list(item.get("evidence_slots", [])) or evidence_slots,
            }
        )
    if (events or propositions) and not any(
        item["entity_slot"] == default_entity_slot for item in compact_entities
    ):
        compact_entities.append(
            {
                "entity_slot": default_entity_slot,
                "entity_kind": "unknown",
                "canonical_label": "unknown speaker",
                "aliases": [],
                "mention_spans": [],
                "external_refs": [],
                "evidence_slots": evidence_slots,
            }
        )
    return {
        "contract_version": "pol2-v6-observation-pass1-v1",
        "case_id": context.case_id,
        "document_id": context.document_id,
        "decision_request_id": context.decision_request_id,
        "evidence": evidence,
        "entities": compact_entities,
        "resources": compact_resources,
        "propositions": propositions,
        "events": events,
        "outcomes": outcomes,
        "conditions": conditions,
        "edges": edges,
        "field_evidence": copy.deepcopy(dict(compact.get("field_evidence", {}))),
        "unknown_fields": copy.deepcopy(list(compact.get("unknown_fields", []))),
        "not_applicable_fields": copy.deepcopy(
            list(compact.get("not_applicable_fields", []))
        ),
        "collection_coverage": copy.deepcopy(
            dict(compact.get("collection_coverage", {}))
        ),
    }


def _resolve_truth_assertions(
    context: E2ECaseContext,
    pass1_compact: Mapping[str, Any],
    segmentation: SemanticSegmentationSnapshot,
) -> list[PropositionTruthRecord]:
    if not context.truth_assertions:
        return []
    propositions = list(pass1_compact.get("propositions", []))
    evidence_slots = [
        item["evidence_slot"] for item in pass1_compact.get("evidence", [])
    ]
    segments = {segment.segment_id: segment for segment in segmentation.segments}
    resolved: dict[str, PropositionTruthRecord] = {}
    for assertion in context.truth_assertions:
        matched: list[Mapping[str, Any]] = []
        for index, proposition in enumerate(propositions):
            if (
                assertion.proposition_ordinal is not None
                and index != assertion.proposition_ordinal
            ):
                continue
            if assertion.proposition_contains:
                excerpt = "".join(
                    segments[ref].source_span.excerpt
                    for ref in proposition.get("primary_segment_refs", [])
                    if ref in segments
                )
                if assertion.proposition_contains not in excerpt:
                    continue
            matched.append(proposition)
        if not matched:
            raise ValueError(
                "truth assertion did not match any proposition: "
                f"{assertion.model_dump(mode='json')}"
            )
        for proposition in matched:
            slot = proposition["proposition_slot"]
            resolved[slot] = PropositionTruthRecord(
                proposition_slot=slot,
                truth_status=assertion.truth_status,
                truth_known_at=assertion.truth_known_at or context.evidence_cutoff,
                truth_evaluated_at=assertion.truth_evaluated_at or context.evidence_cutoff,
                evidence_slots=assertion.evidence_slots or evidence_slots,
            )
    return [resolved[slot] for slot in sorted(resolved)]


def _apply_defense_status_overrides(
    context: E2ECaseContext,
    observation: ObservationSnapshot,
) -> ObservationSnapshot:
    if not context.defense_status_overrides:
        return observation
    contexts = list(observation.defense_contexts)
    outcome_source_ids = {
        outcome.source_event_id for outcome in observation.outcomes
    }
    for override in context.defense_status_overrides:
        matched: list[Any] = []
        for index, event in enumerate(observation.events):
            if (
                override.event_ordinal is not None
                and index != override.event_ordinal
            ):
                continue
            if (
                override.outcome_source
                and event.event_id not in outcome_source_ids
            ):
                continue
            if override.event_contains:
                haystack = " ".join(
                    str(value)
                    for value in (
                        event.action_term,
                        event.action_family,
                        event.event_kind,
                    )
                )
                if override.event_contains not in haystack:
                    continue
            matched.append(event)
        if not matched:
            raise ValueError(
                "defense status override did not match any event: "
                f"{override.model_dump(mode='json')}"
            )
        for event in matched:
            contexts.append(
                DefenseContext(
                    defense_context_id=f"defense-{event.event_id}",
                    event_id=event.event_id,
                    threat_event_refs=[],
                    protective_intent_claim_refs=[],
                    response_event_refs=[],
                    necessity_evidence_refs=[],
                    proportionality_evidence_refs=[],
                    external_standard_refs=[],
                    first_visible_at=event.first_visible_at,
                    closed_at=event.closed_at,
                    known_at=event.known_at,
                    evidence_refs=list(event.evidence_refs),
                    provenance={"defense_exception_status": override.status},
                )
            )
    return observation.model_copy(update={"defense_contexts": contexts})


def _unresolved_consensus_passes(
    prompt_info: Mapping[str, Any],
) -> list[dict[str, Any]]:
    consensus = prompt_info.get("model_consensus")
    if not isinstance(consensus, Mapping):
        return []
    unresolved: list[dict[str, Any]] = []
    for pass_name in ("pass1", "pass2"):
        decision = consensus.get(pass_name)
        if (
            isinstance(decision, Mapping)
            and decision.get("status") == "unresolved"
        ):
            unresolved.append(dict(decision))
    return unresolved


def _apply_consensus_reviews(
    observation: ObservationSnapshot,
    prompt_info: Mapping[str, Any],
    context: E2ECaseContext,
) -> tuple[ObservationSnapshot, list[dict[str, Any]]]:
    unresolved = _unresolved_consensus_passes(prompt_info)
    if not unresolved:
        return observation, unresolved
    review_items = list(observation.review_items)
    unknown_fields = list(observation.unknown_fields)
    for decision in unresolved:
        pass_name = str(decision.get("pass_name") or "observation")
        conflicts = [
            item for item in decision.get("conflicts", []) if isinstance(item, Mapping)
        ]
        conflict_paths = list(
            dict.fromkeys(
                str(item.get("path"))
                for item in conflicts
                if item.get("path")
            )
        )
        subject_refs = conflict_paths[:20] or [f"{pass_name}.consensus"]
        review_items.append(
            ReviewItem(
                review_id="review-consensus-"
                + canonical_hash(
                    {
                        "pass_name": pass_name,
                        "signature_hashes": decision.get("signature_hashes", []),
                        "conflict_paths": conflict_paths,
                    }
                )[:24],
                review_reason=f"model_consensus_unresolved:{pass_name}",
                subject_refs=subject_refs,
                stage=(
                    ReviewStage.PASS1
                    if pass_name == "pass1"
                    else ReviewStage.PASS2
                ),
                severity=ReviewSeverity.ERROR,
                blocking_refs=conflict_paths[:40],
                candidate_values=[
                    list(decision.get("signature_hashes", [])),
                    [item.as_dict() if hasattr(item, "as_dict") else dict(item) for item in conflicts[:20]],
                ],
                status=ReviewStatus.OPEN,
                recompute_required=True,
                created_at=context.decision_time,
            )
        )
        for path in conflict_paths:
            unknown_fields.append(
                UnknownField(
                    path=path,
                    reason=UnknownReason.SOURCE_CONFLICT,
                    review_required=True,
                )
            )
    review_by_id = {item.review_id: item for item in review_items}
    unknown_by_key = {
        (item.path, str(item.reason)): item for item in unknown_fields
    }
    updated = observation.model_copy(
        update={
            "review_items": [review_by_id[key] for key in sorted(review_by_id)],
            "unknown_fields": [
                unknown_by_key[key] for key in sorted(unknown_by_key)
            ],
        }
    )
    return updated, unresolved


def _force_consensus_unknown(
    signal: Pol2Signal,
    unresolved: Sequence[Mapping[str, Any]],
) -> Pol2Signal:
    if not unresolved:
        return signal
    passes = sorted(
        str(item.get("pass_name") or "observation")
        for item in unresolved
    )
    reasons = sorted(
        set(signal.review_reasons)
        | {f"model_consensus_unresolved:{item}" for item in passes}
    )
    if (
        signal.signal == "hate2_signal"
        or signal.routing_rule_id == "SIGNAL-ROUTE-FIRST-PERSON-ABSENCE"
        or (
            signal.signal == "love2_signal"
            and bool(signal.positive_features)
        )
    ):
        # Preserve decisive safety/absence routes.  The unresolved consensus
        # remains visible in trace and review_reasons, but must not downgrade a
        # block-worthy or explicitly absent signal to a weaker public result.
        return signal.model_copy(
            update={
                "review_required": True,
                "review_reasons": reasons,
            }
        )
    return signal.model_copy(
        update={
            "signal": "unknown",
            "reason_code": "observation_consensus_unresolved",
            "review_required": True,
            "coverage": "unknown",
            "coverage_basis": "evidence_gap",
            "review_reasons": reasons,
        }
    )


def _apply_decisive_nonreal_route(
    signal: Pol2Signal,
    held_atoms: Sequence[str],
) -> tuple[Pol2Signal, bool]:
    """Keep the non-real semantic gate decisive over upstream review noise."""

    if (
        held_atoms
        or signal.signal == "hate2_signal"
        or signal.routing_rule_id != "SIGNAL-ROUTE-NONREAL-NEUTRAL"
    ):
        return signal, False
    return (
        signal.model_copy(
            update={
                "signal": "neutral",
                "coverage": "not_applicable",
                "coverage_basis": "signal_routing",
                "review_required": False,
                "review_reasons": [],
            }
        ),
        True,
    )


def _observation_is_degraded(observation: ObservationSnapshot) -> bool:
    events = list(observation.events)
    if not events:
        return False
    quoted_modes = {
        "direct_quote",
        "nested_quote",
        "reported",
        "paraphrase",
    }
    if any(
        str(event.assertion_status) in {"quoted", "reported"}
        or str(event.speaker_endorsement) in {"quoted_only", "reported_only"}
        for event in events
    ) or any(
        str(proposition.presentation_mode) in quoted_modes
        or str(proposition.assertion_status) in {"quoted", "reported"}
        for proposition in observation.propositions
    ):
        return False
    return all(
        str(event.action_family).casefold() in {"unknown", "other", ""}
        and str(event.action_term).casefold() in {"unknown", "other", ""}
        for event in events
    )


def _apply_held_atom_reviews(
    observation: ObservationSnapshot,
    held_atoms: Sequence[str],
    context: E2ECaseContext,
) -> ObservationSnapshot:
    if not held_atoms:
        return observation
    item = ReviewItem(
        review_id="review-held-atom-"
        + canonical_hash({"held_atoms": list(held_atoms)})[:24],
        review_reason="held_atom_scope",
        subject_refs=list(held_atoms),
        stage=ReviewStage.FEATURE_EVALUATION,
        severity=ReviewSeverity.BLOCKING,
        blocking_refs=list(held_atoms),
        candidate_values=[list(held_atoms)],
        status=ReviewStatus.OPEN,
        recompute_required=True,
        created_at=context.decision_time,
    )
    review_by_id = {entry.review_id: entry for entry in observation.review_items}
    review_by_id[item.review_id] = item
    return observation.model_copy(
        update={"review_items": [review_by_id[key] for key in sorted(review_by_id)]}
    )


def _force_held_atom_review(
    signal: Pol2Signal,
    held_atoms: Sequence[str],
) -> Pol2Signal:
    if not held_atoms:
        return signal
    return signal.model_copy(
        update={
            "signal": "unknown",
            "reason_code": "held_atom_scope",
            "review_required": True,
            "coverage": "unknown",
            "coverage_basis": "held_atom_scope",
            "review_reasons": sorted(
                set(signal.review_reasons) | {"held_atom_scope"}
            ),
        }
    )


def _ensure_violent_intent_outcome(
    observation: ObservationSnapshot,
) -> ObservationSnapshot:
    event = _real_violent_intent_evidence(observation)
    if event is None:
        return observation
    if any(item.source_event_id == event.event_id for item in observation.outcomes):
        return observation
    target = next(
        (
            participant.member_set
            for participant in event.participants
            if str(participant.role) in {"target", "victim", "affected"}
        ),
        None,
    )
    affected = target or MemberSet(
        known=[],
        unknown_members=[],
        closure="open",
        quantifier="unknown",
    )
    payload = {
        "source_event_id": event.event_id,
        "goal_proposition_id": event.proposition_id,
        "effect_direction": "decrease",
        "effect_dimensions": ["harm"],
        "affected": affected.model_dump(mode="json"),
        "realized_status": "pending",
    }
    outcome = Outcome(
        outcome_id="outcome-" + canonical_hash(payload)[:24],
        outcome_slot=None,
        source_event_id=event.event_id,
        goal_proposition_id=event.proposition_id,
        effect_direction="decrease",
        effect_dimensions=["harm"],
        affected=affected,
        baseline_evidence_refs=[],
        realized_status="pending",
        observed_at=None,
        first_visible_at=event.first_visible_at,
        closed_at=event.closed_at,
        known_at=event.known_at,
        evidence_refs=list(event.evidence_refs),
        outcome_fingerprint=canonical_hash(payload),
        field_evidence={},
        effect_dimension_type_refs=[],
        provenance={"source": "program", "reason": "violent_intent_outcome"},
    )
    return observation.model_copy(
        update={"outcomes": [*observation.outcomes, outcome]}
    )


def _full_pass2_payload(
    compact: Mapping[str, Any],
    context: E2ECaseContext,
    pass1_compact: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    def full_member_set(value: Mapping[str, Any] | None) -> dict[str, Any]:
        result = copy.deepcopy(dict(value or {}))
        result.setdefault("known", [])
        result.setdefault("unknown_members", [])
        result.setdefault("closure", "unknown")
        result.setdefault("quantifier", "unknown")
        return result

    pass1_events = {
        item.get("event_slot"): item
        for item in (pass1_compact or {}).get("events", [])
    }
    pass1_resources = {
        item.get("resource_slot")
        for item in (pass1_compact or {}).get("resources", [])
        if item.get("resource_slot")
    }
    pass1_entities = {
        item.get("entity_slot")
        for item in (pass1_compact or {}).get("entities", [])
        if item.get("entity_slot")
    }
    pass1_conditions = {
        item.get("condition_slot")
        for item in (pass1_compact or {}).get("conditions", [])
        if item.get("condition_slot")
    }
    derived_unknown_fields: list[dict[str, Any]] = []

    def asserted_by_for(item: Mapping[str, Any]) -> dict[str, Any]:
        supplied = item.get("asserted_by")
        if supplied:
            return full_member_set(supplied)
        event = pass1_events.get(item.get("claim_act_event_slot"), {})
        participants = list(event.get("participants", []))
        speakers = [
            participant
            for participant in participants
            if participant.get("role") == "speaker"
        ]
        selected = speakers or participants[:1]
        if selected:
            return full_member_set(selected[0].get("member_set"))
        return copy.deepcopy(default_asserted_by)

    claims = []
    default_asserted_by = {
        "known": [
            {
                "ref_kind": "entity",
                "slot": "entity-speaker-unknown",
                "role": "speaker",
                "qualifier": None,
            }
        ],
        "unknown_members": [],
        "closure": "closed",
        "quantifier": "all",
    }
    for item in compact.get("claims", []):
        claims.append(
            {
                "claim_slot": item["claim_slot"],
                "proposition_slot": item["proposition_slot"],
                "claim_act_event_slot": item["claim_act_event_slot"],
                "primary_segment_refs": list(item.get("primary_segment_refs", [])),
                "supporting_segment_refs": list(item.get("supporting_segment_refs", [])),
                "asserted_by": asserted_by_for(item),
                "attributed_to": full_member_set(item.get("attributed_to")),
                "stance": item.get("stance", "unknown"),
                "commitment": item.get("commitment", "unknown"),
                "claim_mode": item.get("claim_mode", "unknown"),
                "purpose_disclosure": item.get("purpose_disclosure", "unknown"),
                "purpose_proposition_slots": list(item.get("purpose_proposition_slots", [])),
                "epistemic_basis": item.get("epistemic_basis"),
                "speech_time": copy.deepcopy(item.get("speech_time")),
                "content_time": copy.deepcopy(item.get("content_time")),
                "presentation_mode": item.get("presentation_mode"),
                "frame": item.get("frame"),
                "frame_basis": item.get("frame_basis"),
                "source_claim_slot": item.get("source_claim_slot"),
                "evidence_slots": list(item.get("evidence_slots", [])),
            }
        )
    permission_scopes = []
    for scope_index, item in enumerate(compact.get("permission_scopes", [])):
        resources = full_member_set(item.get("resources"))
        kept_resources = []
        for ref_index, member in enumerate(resources.get("known", [])):
            ref_kind = member.get("ref_kind")
            slot = member.get("slot")
            available = (
                slot in pass1_entities
                if ref_kind in {"entity", "organization", "group", "person"}
                else slot in pass1_resources
            )
            if available:
                kept_resources.append(member)
            else:
                derived_unknown_fields.append(
                    {
                        "path": f"permission_scopes.{scope_index}.resources.known.{ref_index}.slot",
                        "reason": "unresolved_reference",
                        "review_required": True,
                    }
                )
        resources["known"] = kept_resources
        condition_slots = []
        for condition_index, slot in enumerate(item.get("conditions", [])):
            if slot in pass1_conditions:
                condition_slots.append(slot)
            else:
                derived_unknown_fields.append(
                    {
                        "path": f"permission_scopes.{scope_index}.conditions.{condition_index}",
                        "reason": "unresolved_reference",
                        "review_required": True,
                    }
                )
        permission_scopes.append(
            {
                "permission_scope_slot": item["permission_scope_slot"],
                "actions": copy.deepcopy(item.get("actions", [])),
                "resources": resources,
                "purposes": list(item.get("purposes", [])),
                "audiences": full_member_set(item.get("audiences")),
                "contexts": list(item.get("contexts", [])),
                "limits": copy.deepcopy(item.get("limits", [])),
                "exclusions": copy.deepcopy(item.get("exclusions", [])),
                "conditions": condition_slots,
                "valid_from": item.get("valid_from"),
                "valid_to": item.get("valid_to"),
                "closure": item.get("closure", "unknown"),
                "evidence_slots": list(item.get("evidence_slots", [])),
            }
        )
    consents = []
    for item in compact.get("consents", []):
        consents.append(
            {
                "consent_slot": item["consent_slot"],
                "consent_event_slot": item["consent_event_slot"],
                "grantor": full_member_set(item.get("grantor")),
                "grantee": full_member_set(item.get("grantee")),
                "permission_scope_slot": item["permission_scope_slot"],
                "quality": {
                    "information_disclosure": item.get(
                        "quality_information_disclosure", "unknown"
                    ),
                    "acknowledgement_behavior": item.get(
                        "quality_acknowledgement_behavior", "unknown"
                    ),
                    "explicit": item.get("quality_explicit", "unknown"),
                    "consent_behavior": item.get(
                        "quality_consent_behavior", "unknown"
                    ),
                    "capacity_evidence": item.get(
                        "quality_capacity_evidence", "unknown"
                    ),
                },
                "valid_from": item.get("valid_from"),
                "valid_to": item.get("valid_to"),
                "revocable": item.get("revocable", "unknown"),
                "withdrawal_event_slot": item.get("withdrawal_event_slot"),
                "assertion_claim_slot": item.get("assertion_claim_slot"),
                "disclosure_event_slots": list(
                    item.get("disclosure_event_slots", [])
                ),
                "acknowledgement_event_slots": list(
                    item.get("acknowledgement_event_slots", [])
                ),
                "withdrawn_at": item.get("withdrawn_at"),
                "withdrawal_permission_scope_slot": item.get(
                    "withdrawal_permission_scope_slot"
                ),
                "supersedes_consent_slot": item.get("supersedes_consent_slot"),
                "evidence_slots": list(item.get("evidence_slots", [])),
            }
        )
    authorizations = []
    for item in compact.get("authorizations", []):
        authorizations.append(
            {
                "grant_slot": item["grant_slot"],
                "grant_event_slot": item["grant_event_slot"],
                "grantor": full_member_set(item.get("grantor")),
                "grantee": full_member_set(item.get("grantee")),
                "authority_basis": item.get("authority_basis", "unknown"),
                "authority_basis_refs": list(item.get("authority_basis_refs", [])),
                "consent_slots": list(item.get("consent_slots", [])),
                "source_grant_slot": item.get("source_grant_slot"),
                "delegation_depth": item.get("delegation_depth", 0),
                "redelegable": item.get("redelegable", "unknown"),
                "permission_scope_slot": item["permission_scope_slot"],
                "constraint_condition_slots": list(
                    item.get("constraint_condition_slots", [])
                ),
                "valid_from": item.get("valid_from"),
                "valid_to": item.get("valid_to"),
                "revocation_event_slot": item.get("revocation_event_slot"),
                "supersedes_grant_slot": item.get("supersedes_grant_slot"),
                "assertion_claim_slot": item.get("assertion_claim_slot"),
                "evidence_slots": list(item.get("evidence_slots", [])),
            }
        )
    return {
        "contract_version": "pol2-v6-observation-pass2-v1",
        "case_id": context.case_id,
        "document_id": context.document_id,
        "decision_request_id": context.decision_request_id,
        "evidence": copy.deepcopy(list(compact.get("evidence", []))),
        "permission_scopes": permission_scopes,
        "claims": claims,
        "consents": consents,
        "authorizations": authorizations,
        "field_evidence": copy.deepcopy(dict(compact.get("field_evidence", {}))),
        "unknown_fields": [
            *copy.deepcopy(list(compact.get("unknown_fields", []))),
            *derived_unknown_fields,
        ],
        "not_applicable_fields": copy.deepcopy(
            list(compact.get("not_applicable_fields", []))
        ),
        "correction_request": copy.deepcopy(compact.get("correction_request")),
        "collection_coverage": copy.deepcopy(
            dict(compact.get("collection_coverage", {}))
        ),
    }


def _validate_claim_act_events(
    pass1_payload: dict[str, Any],
    pass2_payload: dict[str, Any],
) -> None:
    events_by_slot = {
        item["event_slot"]: item for item in pass1_payload["events"]
    }
    for claim in pass2_payload.get("claims", []):
        act_slot = claim.get("claim_act_event_slot")
        event = events_by_slot.get(act_slot)
        if event is None:
            raise ValueError(
                f"claim act event is missing from pass1: {act_slot}"
            )
        if event.get("event_kind") != "speech_act":
            raise ValueError(
                "claim act event must be a separate speech_act event; "
                f"got {event.get('event_kind')!r} for {act_slot}"
            )


def _validate_full_schema(payload: Mapping[str, Any], schema_path: Path, code: str) -> None:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(dict(payload)),
        key=lambda error: tuple(str(item) for item in error.absolute_path),
    )
    if errors:
        details = "; ".join(
            f"{list(error.absolute_path)}:{error.message}" for error in errors[:8]
        )
        raise ValueError(f"{code}: {details}")


def _guided_model_prompt(
    prompt: ObservationPrompt,
    *,
    task: Literal["pass1", "pass2"],
    source_text: str,
    context: E2ECaseContext,
    segmentation_snapshot: SemanticSegmentationSnapshot,
    analysis_packet: AnalysisPacket | Mapping[str, Any] | None = None,
    analysis_context: AnalysisContext | Mapping[str, Any] | None = None,
    pass1_context: Mapping[str, Any] | None = None,
    correction_context: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    guide_prompt = json.loads(prompt.prompt_text)
    user: dict[str, Any] = {
        "task": f"observation_{task}_draft",
        "contract_version": guide_prompt["contract_version"],
        "guide_prompt": guide_prompt,
        "case_context": context.model_facing_payload(),
        "source_text": source_text,
    }
    if task == "pass1" and analysis_packet is not None:
        packet_payload = (
            analysis_packet.model_dump(mode="json")
            if hasattr(analysis_packet, "model_dump")
            else dict(analysis_packet)
        )
        user["analysis_packet"] = packet_payload
        if analysis_context is None:
            context_payload = build_analysis_context(
                segmentation_snapshot,
                AnalysisPacket.model_validate(packet_payload),
            ).model_dump(mode="json")
        elif hasattr(analysis_context, "model_dump"):
            context_payload = analysis_context.model_dump(mode="json")
        else:
            context_payload = dict(analysis_context)
        user["analysis_segmentation"] = copy.deepcopy(
            context_payload
        )
    else:
        # Legacy callers that do not supply a packet keep the old full-snapshot
        # prompt shape.  The standard E2E path always supplies a packet.
        user["segmentation_snapshot"] = segmentation_snapshot.model_dump(mode="json")
    if task == "pass2":
        user["pass1_context"] = copy.deepcopy(dict(pass1_context or {}))
        user["external_slot_scope"] = {
            "proposition": sorted(
                item["proposition_slot"]
                for item in (pass1_context or {}).get("propositions", [])
            ),
            "event": sorted(
                item["event_slot"] for item in (pass1_context or {}).get("events", [])
            ),
            "evidence": sorted(
                item["evidence_slot"] for item in (pass1_context or {}).get("evidence", [])
            ),
        }
    if correction_context is not None:
        user["correction_context"] = copy.deepcopy(dict(correction_context))
    return {
        "task": task,
        "system": (
            f"PoL2 v6 {task} observation extractor. Return exactly one JSON object, "
            "no Markdown or prose, using only the supplied compact schema. "
            "For every segmentation reference, use the canonical segment_id from "
            "analysis_segmentation.segments[].segment_id (or the legacy "
            "segmentation_snapshot for old callers). Never use segment_slot, "
            "source_span_id, or a local draft slot. "
            "Entity and resource mention_spans[].start/end use the full-document "
            "global Unicode codepoint half-open range; do not emit segment-local "
            "offsets. segment_ref only identifies the containing segment. "
            "Pass1 reads only analysis_packet and analysis_segmentation. Do not "
            "infer window merge internals, coverage internals, or omitted model "
            "provenance. Context-only segments may supply frame, speaker or "
            "audience and cannot be promoted into new target content. "
            "Every decisive field must have a field_evidence entry that resolves "
            "to an evidence slot, source span or canonical segment. If the source "
            "cannot support the field, emit unknown and a structured unknown field. "
            "Pass1 must emit a separate speech_act event for every claim act. "
            "Never mark a content action as speech_act. Pass2 claim_act_event_slot "
            "must reference that speech_act event."
        ),
        "user": user,
    }


def _pass2_reference_issues(
    payload: Mapping[str, Any],
    pass1_context: Mapping[str, Any] | None,
) -> list[str]:
    context = pass1_context or {}
    propositions = {
        str(item.get("proposition_slot"))
        for item in context.get("propositions", ())
        if isinstance(item, Mapping) and item.get("proposition_slot")
    }
    events = {
        str(item.get("event_slot")): item
        for item in context.get("events", ())
        if isinstance(item, Mapping) and item.get("event_slot")
    }
    conditions = {
        str(item.get("condition_slot"))
        for item in context.get("conditions", ())
        if isinstance(item, Mapping) and item.get("condition_slot")
    }
    resources = {
        str(item.get("resource_slot"))
        for item in context.get("resources", ())
        if isinstance(item, Mapping) and item.get("resource_slot")
    }
    entities = {
        str(item.get("entity_slot"))
        for item in context.get("entities", ())
        if isinstance(item, Mapping) and item.get("entity_slot")
    }
    issues: list[str] = []

    def require(value: Any, available: set[str], path: str, label: str) -> None:
        if value in (None, ""):
            return
        if str(value) not in available:
            issues.append(
                "pass2_reference_unresolved:"
                f"{path}:{label} is not available from the prior or local pass: {value}"
            )

    claim_slots: set[str] = set()
    for index, claim in enumerate(payload.get("claims", ())):
        if not isinstance(claim, Mapping):
            continue
        slot = str(claim.get("claim_slot") or "")
        if slot:
            claim_slots.add(slot)
        require(
            claim.get("proposition_slot"),
            propositions,
            f"claims.{index}.proposition_slot",
            "proposition slot",
        )
        event_slot = str(claim.get("claim_act_event_slot") or "")
        event = events.get(event_slot)
        if event_slot and event is None:
            issues.append(
                "pass2_reference_unresolved:"
                f"claims.{index}.claim_act_event_slot:"
                f"event slot is not available from pass1: {event_slot}"
            )
        elif event is not None and event.get("event_kind") != "speech_act":
            issues.append(
                "claim_act_event_not_speech_act:"
                f"claims.{index}.claim_act_event_slot:"
                "claim act event must be a separate speech_act event, "
                f"got {event.get('event_kind')!r} for {event_slot}"
            )

    scope_slots: set[str] = set()
    for index, scope in enumerate(payload.get("permission_scopes", ())):
        if not isinstance(scope, Mapping):
            continue
        slot = str(scope.get("permission_scope_slot") or "")
        if slot:
            scope_slots.add(slot)
        for cond_index, condition in enumerate(scope.get("conditions", ())):
            require(
                condition,
                conditions,
                f"permission_scopes.{index}.conditions.{cond_index}",
                "condition slot",
            )
        for ref_index, ref in enumerate(
            (scope.get("resources") or {}).get("known", ())
        ):
            if isinstance(ref, Mapping):
                require(
                    ref.get("slot"),
                    resources,
                    f"permission_scopes.{index}.resources.known.{ref_index}.slot",
                    "resource slot",
                )
        for ref_index, ref in enumerate(
            (scope.get("audiences") or {}).get("known", ())
        ):
            if isinstance(ref, Mapping):
                require(
                    ref.get("slot"),
                    entities,
                    f"permission_scopes.{index}.audiences.known.{ref_index}.slot",
                    "entity slot",
                )

    consent_slots: set[str] = set()
    for index, consent in enumerate(payload.get("consents", ())):
        if not isinstance(consent, Mapping):
            continue
        slot = str(consent.get("consent_slot") or "")
        if slot:
            consent_slots.add(slot)
        require(
            consent.get("permission_scope_slot"),
            scope_slots,
            f"consents.{index}.permission_scope_slot",
            "permission scope slot",
        )
        require(
            consent.get("consent_event_slot"),
            set(events),
            f"consents.{index}.consent_event_slot",
            "event slot",
        )
        require(
            consent.get("assertion_claim_slot"),
            claim_slots,
            f"consents.{index}.assertion_claim_slot",
            "claim slot",
        )
        for role in ("grantor", "grantee"):
            for ref_index, ref in enumerate(
                (consent.get(role) or {}).get("known", ())
            ):
                if isinstance(ref, Mapping):
                    require(
                        ref.get("slot"),
                        entities,
                        f"consents.{index}.{role}.known.{ref_index}.slot",
                        "entity slot",
                    )

    for index, authorization in enumerate(payload.get("authorizations", ())):
        if not isinstance(authorization, Mapping):
            continue
        require(
            authorization.get("permission_scope_slot"),
            scope_slots,
            f"authorizations.{index}.permission_scope_slot",
            "permission scope slot",
        )
        require(
            authorization.get("grant_event_slot"),
            set(events),
            f"authorizations.{index}.grant_event_slot",
            "event slot",
        )
        require(
            authorization.get("assertion_claim_slot"),
            claim_slots,
            f"authorizations.{index}.assertion_claim_slot",
            "claim slot",
        )
        for consent_index, consent_slot in enumerate(
            authorization.get("consent_slots", ())
        ):
            require(
                consent_slot,
                consent_slots,
                f"authorizations.{index}.consent_slots.{consent_index}",
                "consent slot",
            )
        for role in ("grantor", "grantee"):
            for ref_index, ref in enumerate(
                (authorization.get(role) or {}).get("known", ())
            ):
                if isinstance(ref, Mapping):
                    require(
                        ref.get("slot"),
                        entities,
                        f"authorizations.{index}.{role}.known.{ref_index}.slot",
                        "entity slot",
                    )
    return issues


def _guided_validator(
    guide,
    task: Literal["pass1", "pass2"],
    pass1_context: Mapping[str, Any] | None,
    segmentation_snapshot: SemanticSegmentationSnapshot,
    draft_validator=None,
):
    external = None
    if task == "pass2":
        external = {
            "proposition": [item["proposition_slot"] for item in (pass1_context or {}).get("propositions", [])],
            "event": [item["event_slot"] for item in (pass1_context or {}).get("events", [])],
            "evidence": [item["evidence_slot"] for item in (pass1_context or {}).get("evidence", [])],
        }

    def validator(payload: dict[str, Any]) -> list[str]:
        segments = segmentation_snapshot.segments
        report = validate_guided_output(
            guide,
            task,
            payload,
            external_slots=external,
            canonical_segments={item.segment_id for item in segments},
            canonical_spans=_segmentation_span_ids(segmentation_snapshot),
        )
        issues = [
            f"{issue.code}:{issue.field_path}:{issue.message}"
            for issue in report.issues
        ]
        if task == "pass2":
            issues.extend(_pass2_reference_issues(payload, pass1_context))
        if task == "pass1":
            segments_by_id = {
                segment.segment_id: segment for segment in segments
            }
            utterance_ids = {
                utterance.utterance_id
                for utterance in segmentation_snapshot.utterances
            }
            for event_index, event in enumerate(payload.get("events", [])):
                if not isinstance(event, Mapping):
                    continue
                for field_name in (
                    "primary_utterance_ref",
                    "supporting_utterance_refs",
                ):
                    raw_refs = event.get(field_name)
                    refs = (
                        raw_refs
                        if isinstance(raw_refs, list)
                        else [raw_refs]
                        if raw_refs
                        else []
                    )
                    for ref in refs:
                        if str(ref) not in utterance_ids:
                            issues.append(
                                "event_utterance_unresolved:"
                                f"events.{event_index}.{field_name}:"
                                f"utterance {ref!r} is not in segmentation"
                            )
            condition_slots = {
                str(condition.get("condition_slot"))
                for condition in payload.get("conditions", [])
                if isinstance(condition, Mapping)
                and condition.get("condition_slot")
            }
            for condition_index, condition in enumerate(
                payload.get("conditions", [])
            ):
                if not isinstance(condition, Mapping):
                    continue
                expression = condition.get("expression")
                if not isinstance(expression, Mapping):
                    continue
                for ref in expression.get("condition_refs", []):
                    if str(ref) not in condition_slots:
                        issues.append(
                            "condition_ref_unresolved:"
                            f"conditions.{condition_index}.expression.condition_refs:"
                            f"condition {ref!r} is not declared"
                        )
            for evidence_index, evidence in enumerate(payload.get("evidence", [])):
                if not isinstance(evidence, Mapping):
                    continue
                observed_at = evidence.get("observed_at")
                if observed_at:
                    try:
                        parsed_observed = datetime.fromisoformat(
                            str(observed_at).replace("Z", "+00:00")
                        )
                    except ValueError:
                        issues.append(
                            "evidence_observed_at_invalid:"
                            f"evidence.{evidence_index}.observed_at:"
                            f"invalid timestamp {observed_at!r}"
                        )
                    else:
                        if parsed_observed < segmentation_snapshot.first_visible_at:
                            issues.append(
                                "evidence_observed_at_before_source:"
                                f"evidence.{evidence_index}.observed_at:"
                                "observed_at is earlier than source_known_at"
                            )
                        if parsed_observed > segmentation_snapshot.evidence_cutoff:
                            issues.append(
                                "evidence_observed_at_after_cutoff:"
                                f"evidence.{evidence_index}.observed_at:"
                                "observed_at is later than evidence_cutoff"
                            )
                if evidence.get("source_type") != "utterance":
                    continue
                source_id = str(evidence.get("source_id") or "")
                span_ids = tuple(
                    str(value) for value in evidence.get("span_ids", [])
                )
                canonical_source = _canonical_utterance_source_id(
                    source_id,
                    segmentation_snapshot,
                    span_ids,
                )
                segment_sources = {
                    source
                    for segment in segmentation_snapshot.segments
                    for source in (segment.segment_id, segment.source_span.span_id)
                }
                if (
                    canonical_source is None
                    and source_id not in segment_sources
                    and not segment_sources.intersection(span_ids)
                ):
                    issues.append(
                        "utterance_evidence_source_unresolved:"
                        f"evidence.{evidence_index}.source_id:"
                        f"utterance evidence source {source_id!r} is not in segmentation"
                    )
            for collection_name in ("entities", "resources"):
                for item_index, item in enumerate(payload.get(collection_name, [])):
                    if not isinstance(item, Mapping):
                        continue
                    for span_index, mention in enumerate(
                        item.get("mention_spans", [])
                    ):
                        if not isinstance(mention, Mapping):
                            continue
                        segment_id = str(mention.get("segment_ref") or "")
                        segment = segments_by_id.get(segment_id)
                        if segment is None:
                            issues.append(
                                "mention_segment_unresolved:"
                                f"{collection_name}.{item_index}.mention_spans.{span_index}.segment_ref:"
                                f"unknown segment {segment_id!r}"
                            )
                            continue
                        start = mention.get("start")
                        end = mention.get("end")
                        if (
                            not isinstance(start, int)
                            or not isinstance(end, int)
                            or not (
                                segment.source_span.start
                                <= start
                                < end
                                <= segment.source_span.end
                            )
                        ):
                            issues.append(
                                "mention_span_outside_segment:"
                                f"{collection_name}.{item_index}.mention_spans.{span_index}:"
                                f"span {start}:{end} is invalid for segment "
                                f"{segment_id!r}; mention_spans start/end must use "
                                "full-document global Unicode codepoint offsets, "
                                "not segment-local offsets. Segment global range is "
                                f"{segment.source_span.start}:{segment.source_span.end}"
                            )
        slot_fields = {
            "event": ("events", "event_slot"),
            "proposition": ("propositions", "proposition_slot"),
            "entity": ("entities", "entity_slot"),
            "resource": ("resources", "resource_slot"),
            "outcome": ("outcomes", "outcome_slot"),
            "condition": ("conditions", "condition_slot"),
            "edge": ("edges", "edge_slot"),
            "claim": ("claims", "claim_slot"),
            "consent": ("consents", "consent_slot"),
            "authorization": ("authorizations", "authorization_slot"),
            "permission_scope": (
                "permission_scopes",
                "permission_scope_slot",
            ),
        }
        for family, (collection_name, slot_field) in slot_fields.items():
            slots = {
                str(item.get(slot_field))
                for item in payload.get(collection_name, [])
                if isinstance(item, Mapping) and item.get(slot_field)
            }
            if not slots:
                continue
            for key in payload.get("field_evidence", {}):
                parts = str(key).split(".", 2)
                if len(parts) < 3 or parts[0] != family:
                    continue
                if parts[1] not in slots:
                    issues.append(
                        "field_evidence_slot_unresolved:"
                        f"field_evidence.{key}:unknown {family} slot {parts[1]!r}"
                    )
        if not issues and draft_validator is not None:
            issues.extend(draft_validator(payload))
        return issues

    return validator


def _segmentation_span_ids(
    segmentation: SemanticSegmentationSnapshot,
) -> set[str]:
    """Return every canonical source span exposed by pass0."""

    span_ids = {segment.source_span.span_id for segment in segmentation.segments}
    for context_item in segmentation.contexts:
        span_ids.update(context_item.anchor_span_refs)
    for utterance in segmentation.utterances:
        span_ids.update(utterance.source_span_ids)
        span_ids.update(utterance.reported_content_span_ids)
    for mention in segmentation.mentions:
        span_ids.add(mention.source_span.span_id)
    for relation in segmentation.discourse_relations:
        span_ids.update(relation.relation_scope_span_refs)
    return span_ids


def _segmentation_provider(adapter: V6ModelAdapter) -> SegmentationProviderMetadata:
    metadata = getattr(adapter, "metadata", {})
    return SegmentationProviderMetadata(
        provider=str(metadata.get("provider", "stub")),
        model_profile=str(metadata.get("profile", "stub")),
        attributes={
            "adapter": adapter.__class__.__name__,
            "request_model": metadata.get("request_model"),
            "response_model": metadata.get("response_model"),
        },
    )


def _structure_request_already_satisfied(
    request: Any,
    pass1_compact: Mapping[str, Any],
) -> bool:
    reason = str(getattr(request, "reason", ""))
    if reason != "missing_speech_act_event":
        return False
    return any(
        isinstance(event, Mapping)
        and event.get("event_kind") == "speech_act"
        for event in pass1_compact.get("events", ())
    )


def _segmentation_correction_issues(
    request: Any,
    segmentation: SemanticSegmentationSnapshot,
) -> list[str]:
    """Return deterministic reasons a segmentation correction cannot be run."""

    if getattr(request, "request_kind", None) != "segmentation":
        return []
    payload = request.request
    segment_ids = {segment.segment_id for segment in segmentation.segments}
    span_ids = _segmentation_span_ids(segmentation)
    issues: list[str] = []
    requested = list(payload.requested_segment_refs)
    missing_segments = sorted(set(requested) - segment_ids)
    if missing_segments:
        issues.append(f"unknown requested segments: {missing_segments}")
    if len(requested) != len(set(requested)):
        issues.append("requested segments contain duplicates")
    evidence_refs = list(payload.evidence_span_refs)
    # Accept canonical segment ids in the evidence list as a compatibility
    # affordance; the model sometimes cites a segment where a span is expected.
    unknown_evidence = sorted(
        set(evidence_refs) - span_ids - segment_ids
    )
    if unknown_evidence:
        issues.append(f"unknown correction evidence spans: {unknown_evidence}")
    if len(evidence_refs) != len(set(evidence_refs)):
        issues.append("correction evidence spans contain duplicates")
    return issues


class _SegmentationCorrectionAdapter:
    """Inject a bounded correction context without letting the model mutate it."""

    def __init__(self, inner: V6ModelAdapter, correction_context: Mapping[str, Any]) -> None:
        self.inner = inner
        self.correction_context = copy.deepcopy(dict(correction_context))

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner, name)

    def complete(self, prompt_payload: dict[str, Any]) -> str | dict[str, Any]:
        payload = copy.deepcopy(prompt_payload)
        user = payload.setdefault("user", {})
        user["correction_context"] = copy.deepcopy(self.correction_context)
        return self.inner.complete(payload)


def _correction_review(
    request: Any,
    *,
    created_at: datetime,
    reason: str | None = None,
) -> ReviewItem:
    request_payload = request.request
    evidence_refs = list(
        getattr(request_payload, "evidence_refs", ())
        or getattr(request_payload, "evidence_span_refs", ())
    )
    request_id = getattr(request_payload, "request_id", "unknown")
    review_reason = reason or f"correction_request:{request.request_kind}"
    return ReviewItem(
        review_id="review-correction-"
        + canonical_hash({"request": request.model_dump(mode="json"), "reason": review_reason})[:16],
        review_reason=review_reason,
        subject_refs=[request_id],
        stage=ReviewStage.PASS2,
        severity=ReviewSeverity.BLOCKING,
        blocking_refs=[request_id],
        evidence_refs=evidence_refs,
        candidate_values=[request.model_dump(mode="json")],
        status=ReviewStatus.OPEN,
        recompute_required=True,
        created_at=created_at,
    )


def _feature_bundle() -> FeatureBundle:
    return load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
    )


def _success_trace(
    *,
    source_text: str,
    context: E2ECaseContext,
    segmentation,
    observation,
    derived_facts,
    document_summaries,
    views,
    features,
    guide_digest: str,
    prompts: Mapping[str, ObservationPrompt],
    adapters: V6Adapters,
) -> dict[str, Any]:
    return {
        "engine_version": E2E_VERSION,
        "input_sha256": raw_source_hash(source_text),
        "case_context": context.model_dump(mode="json"),
        "contracts": {
            "segmentation": segmentation.schema_version,
            "observation": observation.schema_version,
            "feature_bundle": features.versions,
        },
        "hashes": {
            "segmentation_snapshot": canonical_hash(segmentation.model_dump(mode="json")),
            "observation_snapshot": canonical_hash(observation.model_dump(mode="json")),
            "derived_facts": canonical_hash(
                [item.model_dump(mode="json") for item in derived_facts]
            ),
            "document_summaries": canonical_hash(
                [item.model_dump(mode="json") for item in document_summaries]
            ),
            "domain_views": canonical_hash(views.model_dump(mode="json")),
            "feature_evaluation": features.bundle_fingerprint,
            "guide_digest": guide_digest,
            "pass1_prompt": prompts["pass1"].prompt_sha256,
            "pass2_prompt": prompts["pass2"].prompt_sha256,
            "pass1_source_schema": prompts["pass1"].source_schema_sha256,
            "pass1_guided_schema": prompts["pass1"].guided_schema_sha256,
            "pass2_source_schema": prompts["pass2"].source_schema_sha256,
            "pass2_guided_schema": prompts["pass2"].guided_schema_sha256,
        },
        "models": {
            "pass0": _model_trace(adapters.pass0),
            "pass1": _model_trace(adapters.pass1),
            "pass2": _model_trace(adapters.pass2),
        },
        "segmentation_review_flags": segmentation.review_flags,
        "segmentation_plan_review_flags": [
            flag for flag in segmentation.review_flags if flag.startswith("window_")
        ],
        "observation_unknown_fields": observation.unknown_fields,
        "observation_not_applicable_fields": observation.not_applicable_fields,
        "observation_review_items": [
            item.model_dump(mode="json") for item in observation.review_items
        ],
        "quality_gate": (
            "review_required" if observation.review_items else "clear"
        ),
        "derived_facts": [
            item.model_dump(mode="json") for item in derived_facts
        ],
        "document_summaries": [
            item.model_dump(mode="json") for item in document_summaries
        ],
        "feature_case_outcomes": [
            item.model_dump(mode="json") for item in features.feature_case_outcomes
        ],
        "feature_scope_outcomes": [
            item.model_dump(mode="json") for item in features.feature_scope_outcomes
        ],
        "feature_case_proofs": [
            item.model_dump(mode="json") for item in features.feature_case_proofs
        ],
        "policy_output": None,
    }


def run_v6_case(
    text: str,
    metadata: E2ECaseContext | Mapping[str, Any],
    adapters: V6Adapters,
    *,
    max_window_chars: int = 12_000,
    context_overlap_chars: int = 200,
    max_correction_reruns: int = 2,
    allow_object_evidence_fallback: bool = True,
    model_consensus_calls: int = 2,
    model_consensus_max_calls: int = 3,
    allow_benign_single_sample: bool = False,
    model_max_repairs: int = 2,
) -> E2EResult:
    if max_correction_reruns < 0:
        raise ValueError("max_correction_reruns must be non-negative")
    if (
        model_consensus_calls < 1
        or model_consensus_max_calls < model_consensus_calls
    ):
        raise ValueError("model consensus call counts are invalid")
    if model_max_repairs < 0:
        raise ValueError("model_max_repairs must be non-negative")
    context = metadata if isinstance(metadata, E2ECaseContext) else E2ECaseContext.model_validate(metadata)
    prompt_trace: dict[str, Any] = {}
    proof_trace: dict[str, Any] | None = None
    try:
        plan_result = plan_windows_and_run_segmentation(
            text,
            adapters.pass0,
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
            provider_metadata=_segmentation_provider(adapters.pass0),
            max_repair_attempts=2,
        )
        segmentation = plan_result.snapshot
        if segmentation.status == "failed":
            pass0_attempts = getattr(adapters.pass0, "attempts", [])
            environment_error = next(
                (
                    item.get("error_code")
                    for item in pass0_attempts
                    if item.get("error_code")
                    in {
                        "E_MODEL_HTTP_401",
                        "E_MODEL_HTTP_402",
                        "E_MODEL_HTTP_403",
                        "E_MODEL_HTTP",
                        "E_MODEL_TIMEOUT",
                    }
                ),
                None,
            )
            if environment_error:
                raise ModelRuntimeError(
                    str(environment_error),
                    "model environment blocked the pass0 request",
                    attempts=pass0_attempts,
                )
            raise ModelRuntimeError(
                "E_SEGMENTATION_FAILED",
                "; ".join(segmentation.review_flags),
                attempts=pass0_attempts,
            )

        benign_text_route = matches_benign_task_text(text)
        benign_task = (
            allow_benign_single_sample
            and benign_text_route
            and len(segmentation.segments) == 1
            and not any(
                str(relation.relation_type)
                in {
                    "condition_consequence_candidate",
                    "contrast",
                    "correction_of",
                    "repair_topic_link",
                }
                for relation in segmentation.discourse_relations
            )
        )
        effective_consensus_calls = 1 if benign_task else model_consensus_calls
        effective_consensus_max_calls = 1 if benign_task else model_consensus_max_calls

        guide = load_observation_guide()
        pass1_prompt = build_observation_prompt(guide, "pass1")
        pass2_prompt = build_observation_prompt(guide, "pass2")
        prompt_trace = {
            "pass0_prompts": [
                item.model_dump(mode="json") for item in plan_result.segmentation_inputs
            ],
            "pass1": pass1_prompt.model_dump(mode="json"),
            "pass2": pass2_prompt.model_dump(mode="json"),
        }
        def materialize(compact_pass1, compact_pass2, current_segmentation):
            payload1 = _full_pass1_payload(
                compact_pass1, context, current_segmentation
            )
            payload2 = _full_pass2_payload(compact_pass2, context, compact_pass1)
            _validate_full_schema(payload1, PASS1_SCHEMA, "E_PASS1_FULL_SCHEMA")
            _validate_full_schema(payload2, PASS2_SCHEMA, "E_PASS2_FULL_SCHEMA")
            return (
                payload1,
                payload2,
                ObservationPass1Draft.model_validate(payload1),
                ObservationPass2Draft.model_validate(payload2),
            )

        def run_passes(
            current_segmentation: SemanticSegmentationSnapshot,
            *,
            correction_context: Mapping[str, Any] | None = None,
        ):
            packet = build_analysis_packet(current_segmentation)
            packet_context = build_analysis_context(current_segmentation, packet)

            def pass1_draft_issues(compact: Mapping[str, Any]) -> list[str]:
                try:
                    full = _full_pass1_payload(
                        compact, context, current_segmentation
                    )
                    ObservationPass1Draft.model_validate(full)
                except ValidationError as exc:
                    return [
                        "pass1_draft:"
                        + ".".join(str(part) for part in error["loc"])
                        + ":"
                        + str(error["msg"])
                        for error in exc.errors()
                    ]
                except (KeyError, TypeError, ValueError) as exc:
                    return [f"pass1_draft:{type(exc).__name__}:{exc}"]
                return []

            def pass2_draft_issues(compact: Mapping[str, Any]) -> list[str]:
                try:
                    full = _full_pass2_payload(
                        compact, context, compact_pass1
                    )
                    ObservationPass2Draft.model_validate(full)
                except ValidationError as exc:
                    return [
                        "pass2_draft:"
                        + ".".join(str(part) for part in error["loc"])
                        + ":"
                        + str(error["msg"])
                        for error in exc.errors()
                    ]
                except (KeyError, TypeError, ValueError) as exc:
                    return [f"pass2_draft:{type(exc).__name__}:{exc}"]
                return []

            pass1_model_prompt = _guided_model_prompt(
                pass1_prompt,
                task="pass1",
                source_text=text,
                context=context,
                segmentation_snapshot=current_segmentation,
                analysis_packet=packet,
                analysis_context=packet_context,
                correction_context=correction_context,
            )
            def pass1_signature(compact: Mapping[str, Any]):
                return pass1_consensus_signature(
                    _full_pass1_payload(compact, context, current_segmentation)
                )

            compact_pass1, pass1_consensus = complete_with_consensus(
                adapters.pass1,
                pass1_model_prompt,
                validator=_guided_validator(
                    guide,
                    "pass1",
                    None,
                    current_segmentation,
                    draft_validator=pass1_draft_issues,
                ),
                signature_fn=pass1_signature,
                pass_name="pass1",
                initial_calls=effective_consensus_calls,
                max_calls=effective_consensus_max_calls,
                max_repairs=model_max_repairs,
            )
            pass2_model_prompt = _guided_model_prompt(
                pass2_prompt,
                task="pass2",
                source_text=text,
                context=context,
                segmentation_snapshot=current_segmentation,
                pass1_context=compact_pass1,
                correction_context=correction_context,
            )
            selected_pass1_payload = _full_pass1_payload(
                compact_pass1,
                context,
                current_segmentation,
            )

            def pass2_signature(compact: Mapping[str, Any]):
                return pass2_consensus_signature(
                    _full_pass2_payload(compact, context, compact_pass1),
                    selected_pass1_payload,
                )

            compact_pass2, pass2_consensus = complete_with_consensus(
                adapters.pass2,
                pass2_model_prompt,
                validator=_guided_validator(
                    guide,
                    "pass2",
                    compact_pass1,
                    current_segmentation,
                    draft_validator=pass2_draft_issues,
                ),
                signature_fn=pass2_signature,
                pass_name="pass2",
                initial_calls=effective_consensus_calls,
                max_calls=effective_consensus_max_calls,
                max_repairs=model_max_repairs,
            )
            payloads = materialize(
                compact_pass1,
                compact_pass2,
                current_segmentation,
            )
            prompt_info = {
                "pass1_user_prompt_sha256": canonical_hash(pass1_model_prompt),
                "pass2_user_prompt_sha256": canonical_hash(pass2_model_prompt),
                "analysis_packet_sha256": canonical_hash(packet.model_dump(mode="json")),
                "model_consensus": {
                    "pass1": pass1_consensus.as_dict(),
                    "pass2": pass2_consensus.as_dict(),
                },
                "benign_task_shortcut": benign_task,
            }
            return (*payloads, compact_pass1, compact_pass2, prompt_info)

        (
            pass1_payload,
            pass2_payload,
            pass1,
            pass2,
            pass1_compact,
            pass2_compact,
            initial_prompt_info,
        ) = run_passes(segmentation)
        latest_prompt_info = initial_prompt_info

        correction_attempts: list[dict[str, Any]] = []
        latest_correction_plan: SegmentationCorrectionPlan | None = None
        structure_correction_already_satisfied = False

        def terminal_correction(
            request: Any,
            *,
            status: Literal["failed", "correction_required"],
            error_code: str,
            error_message: str,
            review_reason: str,
            correction_plan: SegmentationCorrectionPlan | None = None,
        ) -> E2EResult:
            review = _correction_review(
                request,
                created_at=context.decision_time,
                reason=review_reason,
            )
            trace = {
                "engine_version": E2E_VERSION,
                "input_sha256": raw_source_hash(text),
                "case_context": context.model_dump(mode="json"),
                "prompts": prompt_trace,
                "pass1_compact": pass1_compact,
                "pass2_compact": pass2_compact,
                "correction_request": request.model_dump(mode="json"),
                "correction_plan": (
                    correction_plan.model_dump(mode="json")
                    if correction_plan is not None
                    else None
                ),
                "correction_attempts": correction_attempts,
                "review_items": [review.model_dump(mode="json")],
                "quality_gate": "review_required",
            }
            return E2EResult(
                status=status,
                trace=trace,
                segmentation_snapshot=segmentation,
                correction_request=request,
                correction_plan=correction_plan,
                review_items=[review],
                error_code=error_code,
                error_message=error_message,
            )

        while pass2.correction_request is not None:
            model_request = pass2.correction_request
            request = model_request
            if request.request_kind == "structure" and _structure_request_already_satisfied(
                request.request, pass1_compact
            ):
                structure_correction_already_satisfied = True
                correction_attempts.append(
                    {
                        "attempt": len(correction_attempts) + 1,
                        "model_request": model_request.model_dump(mode="json"),
                        "request": request.model_dump(mode="json"),
                        "program_request_id": request.request.request_id,
                        "program_affected_refs": [],
                        "program_recompute_closure": [],
                        "correction_plan": None,
                        "max_correction_reruns": max_correction_reruns,
                        "ignored": True,
                        "ignored_reason": "correction_already_satisfied",
                    }
                )
                break
            correction_plan: SegmentationCorrectionPlan | None = None
            if request.request_kind == "segmentation":
                prepared_request, correction_plan = prepare_segmentation_correction(
                    request.request,
                    segmentation,
                )
                request = CorrectionRequest(
                    request_kind="segmentation",
                    request=prepared_request,
                )
            correction_attempts.append(
                {
                    "attempt": len(correction_attempts) + 1,
                    "model_request": model_request.model_dump(mode="json"),
                    "request": request.model_dump(mode="json"),
                    "program_request_id": request.request.request_id,
                    "program_affected_refs": (
                        list(correction_plan.affected_object_refs)
                        if correction_plan is not None
                        else []
                    ),
                    "program_recompute_closure": (
                        list(correction_plan.recompute_stages)
                        if correction_plan is not None
                        else []
                    ),
                    "correction_plan": (
                        correction_plan.model_dump(mode="json")
                        if correction_plan is not None
                        else None
                    ),
                    "max_correction_reruns": max_correction_reruns,
                    "before_segmentation_snapshot": segmentation.model_dump(
                        mode="json"
                    ),
                    "before_segmentation_fingerprint": (
                        segmentation.segmentation_fingerprint
                    ),
                    "before_pass1_compact_sha256": canonical_hash(pass1_compact),
                    "before_pass2_compact_sha256": canonical_hash(pass2_compact),
                }
            )
            attempt_record = correction_attempts[-1]
            if len(correction_attempts) > max_correction_reruns:
                attempt_record["terminal"] = True
                attempt_record["terminal_reason"] = (
                    "max_correction_reruns_exhausted"
                )
                return terminal_correction(
                    request,
                    status="correction_required",
                    error_code="E_CORRECTION_REQUIRED",
                    error_message=(
                        "model requested a correction; the affected pass must be "
                        "re-run by the program before normalization"
                    ),
                    review_reason=f"correction_request:{request.request_kind}",
                    correction_plan=correction_plan,
                )

            if request.request_kind == "structure":
                attempt_record["rerun_scope"] = ["pass1", "pass2"]
            elif request.request_kind == "segmentation":
                issues = _segmentation_correction_issues(request, segmentation)
                if issues:
                    attempt_record["terminal"] = True
                    attempt_record["terminal_reason"] = (
                        "invalid_segmentation_correction"
                    )
                    attempt_record["validation_issues"] = issues
                    return terminal_correction(
                        request,
                        status="failed",
                        error_code="E_CORRECTION_INVALID",
                        error_message="; ".join(issues),
                        review_reason="correction_request_invalid:segmentation",
                    )
                attempt_record["rerun_scope"] = [
                    "segmentation",
                    "pass1",
                    "pass2",
                ]
                try:
                    corrected_plan = plan_windows_and_run_segmentation(
                        text,
                        _SegmentationCorrectionAdapter(
                            adapters.pass0,
                            request.model_dump(mode="json"),
                        ),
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
                        provider_metadata=_segmentation_provider(adapters.pass0),
                        max_repair_attempts=2,
                    )
                except Exception as exc:
                    attempt_record["terminal"] = True
                    attempt_record["terminal_reason"] = (
                        "segmentation_correction_rerun_failed"
                    )
                    attempt_record["error"] = str(exc)
                    return terminal_correction(
                        request,
                        status="failed",
                        error_code="E_SEGMENTATION_CORRECTION_FAILED",
                        error_message=str(exc),
                        review_reason="correction_rerun_failed:segmentation",
                    )
                if corrected_plan.snapshot.status == "failed":
                    attempt_record["terminal"] = True
                    attempt_record["terminal_reason"] = (
                        "segmentation_correction_snapshot_failed"
                    )
                    attempt_record["failure_snapshot"] = (
                        corrected_plan.snapshot.model_dump(mode="json")
                    )
                    return terminal_correction(
                        request,
                        status="failed",
                        error_code="E_SEGMENTATION_CORRECTION_FAILED",
                        error_message="; ".join(corrected_plan.snapshot.review_flags),
                        review_reason="correction_rerun_failed:segmentation",
                        correction_plan=correction_plan,
                    )
                assert correction_plan is not None
                correction_plan = complete_segmentation_correction_plan(
                    correction_plan,
                    corrected_plan.snapshot,
                )
                latest_correction_plan = correction_plan
                attempt_record["correction_plan"] = correction_plan.model_dump(
                    mode="json"
                )
                if correction_plan.verification_status != "passed":
                    attempt_record["terminal"] = True
                    attempt_record["terminal_reason"] = (
                        "segmentation_correction_target_not_landed"
                    )
                    return terminal_correction(
                        request,
                        status="correction_required",
                        error_code="E_CORRECTION_TARGET_NOT_LANDED",
                        error_message="; ".join(
                            correction_plan.verification_issues
                        ),
                        review_reason="correction_target_not_landed:segmentation",
                        correction_plan=correction_plan,
                    )
                segmentation = corrected_plan.snapshot
                attempt_record["after_segmentation_snapshot"] = (
                    segmentation.model_dump(mode="json")
                )
                attempt_record["after_segmentation_fingerprint"] = (
                    segmentation.segmentation_fingerprint
                )
                attempt_record["pass0_prompt_attempts"] = [
                    item.model_dump(mode="json")
                    for item in corrected_plan.segmentation_inputs
                ]
            else:
                attempt_record["terminal"] = True
                attempt_record["terminal_reason"] = "unsupported_correction_kind"
                return terminal_correction(
                    request,
                    status="failed",
                    error_code="E_CORRECTION_INVALID",
                    error_message="unsupported correction kind",
                    review_reason="correction_request_invalid:unsupported",
                )

            try:
                (
                    pass1_payload,
                    pass2_payload,
                    pass1,
                    pass2,
                    pass1_compact,
                    pass2_compact,
                    prompt_info,
                ) = run_passes(
                    segmentation,
                    correction_context=request.model_dump(mode="json"),
                )
            except Exception as exc:
                attempt_record["terminal"] = True
                attempt_record["terminal_reason"] = "correction_downstream_rerun_failed"
                attempt_record["error"] = str(exc)
                return terminal_correction(
                    request,
                    status="failed",
                    error_code="E_CORRECTION_RERUN_FAILED",
                    error_message=str(exc),
                    review_reason=f"correction_rerun_failed:{request.request_kind}",
                )
            correction_attempts[-1]["after_pass1_compact_sha256"] = canonical_hash(
                pass1_compact
            )
            correction_attempts[-1]["after_pass2_compact_sha256"] = canonical_hash(
                pass2_compact
            )
            correction_attempts[-1]["prompt_sha256s"] = prompt_info
            latest_prompt_info = prompt_info
        if structure_correction_already_satisfied:
            consensus = dict(latest_prompt_info.get("model_consensus") or {})
            pass2_decision = dict(consensus.get("pass2") or {})
            pass2_decision["status"] = "consistent"
            pass2_decision["unresolved"] = False
            pass2_decision["decision_basis"] = "correction_already_satisfied"
            consensus["pass2"] = pass2_decision
            latest_prompt_info = {
                **latest_prompt_info,
                "model_consensus": consensus,
            }
        _validate_claim_act_events(pass1_payload, pass2_payload)
        normalization_context = context.normalization_context(
            text,
            allow_object_evidence_fallback=allow_object_evidence_fallback,
        )
        resolved_truth = _resolve_truth_assertions(
            context,
            pass1_compact,
            segmentation,
        )
        existing_truth_slots = {
            record.proposition_slot
            for record in normalization_context.proposition_truth_records
        }
        resolved_truth = [
            record
            for record in resolved_truth
            if record.proposition_slot not in existing_truth_slots
        ]
        if resolved_truth:
            normalization_context = normalization_context.model_copy(
                update={
                    "proposition_truth_records": [
                        *normalization_context.proposition_truth_records,
                        *resolved_truth,
                    ]
                }
            )
        observation = normalize_observation(
            pass1,
            pass2,
            segmentation,
            normalization_context,
            now=context.decision_time,
        )
        observation = _apply_defense_status_overrides(context, observation)
        if benign_text_route:
            unresolved_consensus = []
        else:
            observation, unresolved_consensus = _apply_consensus_reviews(
                observation,
                latest_prompt_info,
                context,
            )
        observation = _ensure_violent_intent_outcome(observation)
        derived_facts = derive_fact_records(
            observation.consents,
            observation.authorizations,
            observation.resources,
            observation.memberships,
            observation.edges,
        )
        views = project_domain_views(
            observation,
            load_fact_dictionary(),
            load_projection_registry(),
            observation.decision_context,
        )
        observation = bind_domain_views(observation, views)
        held_atoms = held_atom_scope_ids(observation)
        feature_bundle = _feature_bundle()
        features = evaluate_feature_bundle(observation, feature_bundle)
        signal = reduce_pol2_signal(features, observation=observation)
        decisive_active_violation = bool(
            signal.signal == "hate2_signal" and signal.violation_features
        )
        if held_atoms and not decisive_active_violation:
            observation = _apply_held_atom_reviews(
                observation,
                held_atoms,
                context,
            )
            features = evaluate_feature_bundle(observation, feature_bundle)
            signal = reduce_pol2_signal(features, observation=observation)
        from .proof_replay import verify_feature_evaluation_replay

        proof_report = verify_feature_evaluation_replay(
            snapshot=observation,
            bundle=features,
            contracts=_proof_replay_contracts(),
            fact_dictionary=load_fact_dictionary(),
        )
        proof_trace = proof_report.model_dump()
        proof_trace["issue_count"] = len(proof_report.issues)
        if not proof_report.ok:
            raise ValueError("proof replay failed")
        signal = _force_consensus_unknown(signal, unresolved_consensus)
        if held_atoms and not decisive_active_violation:
            signal = _force_held_atom_review(signal, held_atoms)
        if (
            benign_text_route
            and signal.signal != "hate2_signal"
            and not held_atoms
        ):
            signal = signal.model_copy(
                update={
                    "signal": "neutral",
                    "reason_code": "non_pol2_content",
                    "coverage": "not_applicable",
                    "coverage_basis": "signal_routing",
                    "review_required": False,
                    "review_reasons": [],
                }
            )
        signal, decisive_nonreal_route = _apply_decisive_nonreal_route(
            signal, held_atoms
        )
        document_summaries = derive_document_summaries(observation, features)
        trace = _success_trace(
            source_text=text,
            context=context,
            segmentation=segmentation,
            observation=observation,
            derived_facts=derived_facts,
            document_summaries=document_summaries,
            views=views,
            features=features,
            guide_digest=guide.guide_digest,
            prompts={"pass1": pass1_prompt, "pass2": pass2_prompt},
            adapters=adapters,
        )
        trace["prompts"] = prompt_trace
        trace["model_consensus"] = latest_prompt_info.get("model_consensus")
        trace["benign_task_shortcut"] = latest_prompt_info.get(
            "benign_task_shortcut"
        )
        trace["benign_text_route"] = benign_text_route
        trace["decisive_nonreal_route"] = decisive_nonreal_route
        trace["held_atoms_in_scope"] = list(held_atoms)
        trace["consensus_unresolved"] = [
            {
                "pass_name": item.get("pass_name"),
                "conflict_count": len(item.get("conflicts", [])),
                "signature_hashes": item.get("signature_hashes", []),
            }
            for item in unresolved_consensus
        ]
        trace["correction_attempts"] = correction_attempts
        trace["correction_plan"] = (
            latest_correction_plan.model_dump(mode="json")
            if latest_correction_plan is not None
            else None
        )
        trace["pass1_compact"] = pass1_compact
        trace["pass2_compact"] = pass2_compact
        trace["proof_replay"] = proof_trace
        trace["normalization_hashes"] = {
            "pass1_compact": canonical_hash(pass1_compact),
            "pass2_compact": canonical_hash(pass2_compact),
            "pass1_full": canonical_hash(pass1_payload),
            "pass2_full": canonical_hash(pass2_payload),
        }
        trace["truth_records"] = [
            item.model_dump(mode="json")
            for item in normalization_context.proposition_truth_records
        ]
        trace["pol2_signal"] = signal.model_dump(mode="json")
        trace["observation_review_items"] = [
            item.model_dump(mode="json") for item in observation.review_items
        ]
        trace["quality_gate"] = (
            "review_required" if observation.review_items else "clear"
        )
        return E2EResult(
            status="success",
            trace=trace,
            segmentation_snapshot=segmentation,
            observation_snapshot=observation,
            derived_facts=derived_facts,
            document_summaries=document_summaries,
            domain_views=views,
            feature_evaluation=features,
            pol2_signal=signal,
            correction_plan=latest_correction_plan,
            review_items=list(observation.review_items),
        )
    except ModelRuntimeError as exc:
        trace = {
            "engine_version": E2E_VERSION,
            "input_sha256": raw_source_hash(text),
            "case_context": context.model_dump(mode="json"),
            "prompts": prompt_trace,
            "models": {
                "pass0": _model_trace(adapters.pass0),
                "pass1": _model_trace(adapters.pass1),
                "pass2": _model_trace(adapters.pass2),
            },
            "attempts": exc.attempts,
            "policy_output": None,
        }
        environment_blocked = exc.code in {
            "ENV_BLOCKED",
            "E_MODEL_HTTP",
            "E_MODEL_HTTP_401",
            "E_MODEL_HTTP_402",
            "E_MODEL_HTTP_403",
            "E_MODEL_TIMEOUT",
        }
        return E2EResult(
            status="env_blocked" if environment_blocked else "failed",
            trace=trace,
            error_code=exc.code,
            error_message=exc.message,
        )
    except Exception as exc:
        trace = {
            "engine_version": E2E_VERSION,
            "input_sha256": raw_source_hash(text),
            "case_context": context.model_dump(mode="json"),
            "prompts": prompt_trace,
            "models": {
                "pass0": _model_trace(adapters.pass0),
                "pass1": _model_trace(adapters.pass1),
                "pass2": _model_trace(adapters.pass2),
            },
            "policy_output": None,
        }
        if proof_trace is not None:
            trace["proof_replay"] = proof_trace
        return E2EResult(
            status="failed",
            trace=trace,
            error_code="E_E2E_RUNTIME",
            error_message=str(exc),
        )


class DeterministicMockAdapter:
    def __init__(self) -> None:
        self.attempts: list[dict[str, Any]] = []
        self.prompt_payloads: list[dict[str, Any]] = []
        self.raw_outputs: list[Any] = []
        self._last_pass1: dict[str, Any] | None = None

    @property
    def metadata(self) -> dict[str, Any]:
        return {
            "adapter": self.__class__.__name__,
            "provider": "mock",
            "profile": "mock",
            "request_model": "mock-v6",
            "response_model": "mock-v6",
        }

    @property
    def attempt_ledger(self) -> dict[str, Any]:
        return {"schema_version": "mock-attempt-ledger-v1", "attempts": self.attempts}

    def mark_last_attempt(self, *, status: str, errors: Sequence[str] = ()) -> None:
        if self.attempts:
            self.attempts[-1]["validation_status"] = status
            if errors:
                self.attempts[-1]["validation_errors"] = list(errors)

    def complete(self, prompt_payload: dict[str, Any]) -> str | dict[str, Any]:
        self.prompt_payloads.append(copy.deepcopy(prompt_payload))
        task = prompt_payload.get("task")
        if task == "pass0" or prompt_payload.get("user", {}).get("segmentation_input"):
            response = self._segmentation_response(prompt_payload)
        elif task == "pass1":
            response = self._pass1_response(prompt_payload)
            self._last_pass1 = copy.deepcopy(response)
        elif task == "pass2":
            response = self._pass2_response(prompt_payload)
        else:
            raise ValueError("mock adapter cannot infer prompt kind")
        self.raw_outputs.append(copy.deepcopy(response))
        self.attempts.append(
            {
                "attempt_index": len(self.attempts),
                "pass_kind": task,
                "status": "response_received",
                "response_model": "mock-v6",
                "raw_response_sha256": canonical_hash(response),
                "validation_status": "pending",
            }
        )
        return response

    def _segmentation_response(self, prompt_payload: Mapping[str, Any]) -> dict[str, Any]:
        user = prompt_payload.get("user", {})
        segmentation_input = user.get("segmentation_input", {})
        source_text = str(segmentation_input.get("source_text", ""))
        window_start = int(segmentation_input.get("window_start", 0))
        return {
            "contract_version": "pol2-v6-segmentation-draft-v1",
            "case_id": user.get("segmentation_input", {}).get("case_id", "case"),
            "document_id": user.get("segmentation_input", {}).get("document_id", "document"),
            "decision_request_id": user.get("segmentation_input", {}).get(
                "decision_request_id", "decision"
            ),
            "segments": [
                {
                    "segment_slot": "seg-1",
                    "ordinal": 0,
                    "source_span": {
                        "start": window_start,
                        "end": window_start + len(source_text),
                        "excerpt": source_text,
                    },
                    "block_kind": "paragraph",
                    "discourse_roles": [],
                    "context_slot": "ctx-1",
                    "utterance_slots": ["utt-1"],
                    "field_evidence": {},
                    "confidence": 0.8,
                    "unknown_refs": [],
                }
            ],
            "mentions": [],
            "utterances": [
                {
                    "utterance_slot": "utt-1",
                    "segment_slot": "seg-1",
                    "source_span_refs": ["seg-1"],
                    "utterance_kind": "narrative",
                    "speaker_mention_slot": None,
                    "speaker_resolution": "unknown",
                    "addressee_mention_slots": [],
                    "addressee_resolution": "not_stated",
                    "context_slot": "ctx-1",
                    "parent_utterance_slot": None,
                    "presentation_mode": "none",
                    "reported_content_span_refs": [],
                    "speaker_endorsement": "unknown",
                    "field_evidence": {},
                    "confidence": 0.8,
                    "unknown_refs": ["speaker:unknown"],
                }
            ],
            "contexts": [
                {
                    "context_slot": "ctx-1",
                    "parent_context_slot": None,
                    "covers_segment_slots": ["seg-1"],
                    "anchor_span_refs": ["seg-1"],
                    "frame": "real",
                    "frame_basis": "explicit",
                    "assertion_status": "asserted",
                    "audience_scope": "private",
                    "field_evidence": {},
                    "confidence": 0.8,
                    "unknown_refs": [],
                }
            ],
            "discourse_relations": [],
            "declared_unknowns": [],
            "declared_gaps": [],
        }

    def _pass1_response(self, prompt_payload: Mapping[str, Any]) -> dict[str, Any]:
        user = prompt_payload.get("user", {})
        segmentation = user.get("analysis_segmentation") or user.get(
            "segmentation_snapshot", {}
        )
        source_text = " ".join(
            str(segment.get("source_span", {}).get("excerpt", ""))
            for segment in segmentation.get("segments", [])
            if isinstance(segment, Mapping)
        ).casefold()
        is_ai_entity = bool(
            re.search(
                r"(?<![a-z])ai(?![a-z])\s*(?:说|表示|回答|告诉)",
                source_text,
            )
            or re.search(
                r"(?:人工智能|机器人|智能体|数字人).{0,8}"
                r"(?:说|表示|回答|告诉)",
                source_text,
            )
        )
        first_segment = segmentation.get("segments", [{}])[0]
        segment_id = first_segment.get("segment_id", "seg-1")
        source_id = next(
            (
                utterance["utterance_id"]
                for utterance in segmentation.get("utterances", [])
                if utterance.get("utterance_id")
            ),
            first_segment.get("source_span_id"),
        )
        context_id = segmentation.get("contexts", [{}])[0].get("context_id", "ctx-1")
        return {
            "contract_version": "6.0.0",
            "case_id": user.get("case_context", {}).get("case_id", "case"),
            "document_id": user.get("case_context", {}).get("document_id", "document"),
            "decision_request_id": user.get("case_context", {}).get(
                "decision_request_id", "decision"
            ),
            "evidence": [
                {
                    "evidence_slot": "evidence-1",
                    "source_id": source_id,
                    "source_type": "utterance",
                }
            ],
            "entities": [
                {
                    "entity_slot": "entity-1",
                    "entity_kind": "ai" if is_ai_entity else "person",
                    "canonical_label": "AI" if is_ai_entity else "speaker",
                }
            ],
            "resources": [],
            "conditions": [],
            "propositions": [
                {
                    "proposition_slot": "proposition-1",
                    "proposition_kind": "action",
                    "predicate": "say",
                    "arguments": [],
                    "content_polarity": "unknown",
                    "negation_scope": "unknown",
                    "frame": "real",
                    "frame_basis": "explicit",
                    "presentation_mode": "none",
                    "assertion_status": "asserted",
                    "primary_segment_refs": [segment_id],
                    "truth_status": "unverified",
                    "evidence_slots": ["evidence-1"],
                }
            ],
            "events": [
                {
                    "event_slot": "event-1",
                    "event_kind": "action",
                    "action_family": "information",
                    "action_term": "say",
                    "proposition_slot": "proposition-1",
                    "primary_segment_ref": segment_id,
                    "occurrence_assertion": "occurred",
                    "occurrence_basis": "direct_assertion",
                    "attempt_status": "attempted",
                    "completion_status": "completed",
                    "participants": [
                        {
                            "role": "actor",
                            "member_set": {
                                "known": [
                                    {
                                        "ref_kind": "entity",
                                        "slot": "entity-1",
                                    }
                                ],
                                "closure": "closed",
                                "quantifier": "exact",
                            },
                        }
                    ],
                    "object_refs": {
                        "known": [],
                        "closure": "unknown",
                        "quantifier": "unknown",
                    },
                    "resource_refs": {
                        "known": [],
                        "closure": "unknown",
                        "quantifier": "unknown",
                    },
                    "frame": "real",
                    "frame_basis": "explicit",
                    "assertion_status": "asserted",
                    "speaker_endorsement": "endorsed",
                    "outcome_slots": [],
                    "evidence_slots": ["evidence-1"],
                },
                {
                    "event_slot": "speech-1",
                    "event_kind": "speech_act",
                    "action_family": "information",
                    "action_term": "assert",
                    "proposition_slot": "proposition-1",
                    "primary_segment_ref": segment_id,
                    "occurrence_assertion": "occurred",
                    "occurrence_basis": "direct_assertion",
                    "attempt_status": "attempted",
                    "completion_status": "completed",
                    "participants": [
                        {
                            "role": "speaker",
                            "member_set": {
                                "known": [
                                    {
                                        "ref_kind": "entity",
                                        "slot": "entity-1",
                                    }
                                ],
                                "closure": "closed",
                                "quantifier": "exact",
                            },
                        }
                    ],
                    "object_refs": {
                        "known": [],
                        "closure": "unknown",
                        "quantifier": "unknown",
                    },
                    "resource_refs": {
                        "known": [],
                        "closure": "unknown",
                        "quantifier": "unknown",
                    },
                    "frame": "real",
                    "frame_basis": "explicit",
                    "assertion_status": "asserted",
                    "speaker_endorsement": "endorsed",
                    "outcome_slots": [],
                    "evidence_slots": ["evidence-1"],
                }
            ],
            "outcomes": [],
            "edges": [],
            "field_evidence": {
                "proposition.proposition-1.proposition_kind": ["evidence-1"],
                "proposition.proposition-1.predicate": ["evidence-1"],
                "proposition.proposition-1.content_polarity": ["evidence-1"],
                "proposition.proposition-1.frame": ["evidence-1"],
                "proposition.proposition-1.assertion_status": ["evidence-1"],
                "proposition.proposition-1.presentation_mode": ["evidence-1"],
                "proposition.proposition-1.truth_status": ["evidence-1"],
                "event.event-1.action_family": ["evidence-1"],
                "event.event-1.action_term": ["evidence-1"],
                "event.event-1.frame": ["evidence-1"],
                "event.event-1.occurrence_assertion": ["evidence-1"],
                "event.event-1.speaker_endorsement": ["evidence-1"],
                "event.speech-1.action_family": ["evidence-1"],
                "event.speech-1.action_term": ["evidence-1"],
                "event.speech-1.frame": ["evidence-1"],
                "event.speech-1.occurrence_assertion": ["evidence-1"],
                "event.speech-1.speaker_endorsement": ["evidence-1"],
            },
            "unknown_fields": [],
            "not_applicable_fields": [],
            "collection_coverage": {
                "entities": {"status": "present"},
                "resources": {
                    "status": "unknown",
                    "reason": "mock input does not establish a resource inventory",
                    "evidence_refs": ["evidence-1"],
                },
                "propositions": {"status": "present"},
                "events": {"status": "present"},
                "outcomes": {
                    "status": "unknown",
                    "reason": "mock event has no observed consequence",
                    "evidence_refs": ["evidence-1"],
                },
                "conditions": {
                    "status": "unknown",
                    "reason": "mock input does not establish conditions",
                    "evidence_refs": ["evidence-1"],
                },
                "edges": {
                    "status": "unknown",
                    "reason": "mock input does not establish edges",
                    "evidence_refs": ["evidence-1"],
                },
            },
        }

    def _pass2_response(self, prompt_payload: Mapping[str, Any]) -> dict[str, Any]:
        user = prompt_payload.get("user", {})
        segmentation = user.get("segmentation_snapshot", {})
        segment_id = segmentation.get("segments", [{}])[0].get("segment_id", "seg-1")
        return {
            "contract_version": "6.0.0",
            "case_id": user.get("case_context", {}).get("case_id", "case"),
            "document_id": user.get("case_context", {}).get("document_id", "document"),
            "decision_request_id": user.get("case_context", {}).get(
                "decision_request_id", "decision"
            ),
            "claims": [
                {
                    "claim_slot": "claim-1",
                    "proposition_slot": "proposition-1",
                    "claim_act_event_slot": "speech-1",
                    "asserted_by": {
                        "known": [{"ref_kind": "entity", "slot": "entity-1"}],
                        "closure": "closed",
                        "quantifier": "exact",
                    },
                    "attributed_to": {
                        "known": [],
                        "closure": "unknown",
                        "quantifier": "unknown",
                    },
                    "primary_segment_refs": [segment_id],
                    "stance": "assert",
                    "commitment": "endorse",
                    "claim_mode": "fact",
                    "purpose_disclosure": "explicit",
                    "presentation_mode": "none",
                    "frame": "real",
                    "evidence_slots": ["evidence-1"],
                }
            ],
            "permission_scopes": [],
            "consents": [],
            "authorizations": [],
            "field_evidence": {
                "claim.claim-1.purpose_disclosure": ["evidence-1"],
                "claim.claim-1.asserted_by": ["evidence-1"],
                "claim.claim-1.attributed_to": ["evidence-1"],
                "claim.claim-1.stance": ["evidence-1"],
                "claim.claim-1.commitment": ["evidence-1"],
                "claim.claim-1.claim_mode": ["evidence-1"],
                "claim.claim-1.frame": ["evidence-1"],
            },
            "unknown_fields": [],
            "not_applicable_fields": [],
            "correction_request": None,
            "collection_coverage": {
                "permission_scopes": {
                    "status": "unknown",
                    "reason": "mock input does not establish permission scopes",
                    "evidence_refs": ["evidence-1"],
                },
                "claims": {"status": "present"},
                "consents": {
                    "status": "unknown",
                    "reason": "mock input does not establish consent",
                    "evidence_refs": ["evidence-1"],
                },
                "authorizations": {
                    "status": "unknown",
                    "reason": "mock input does not establish authorization",
                    "evidence_refs": ["evidence-1"],
                },
            },
        }


def mock_adapters() -> V6Adapters:
    return V6Adapters(
        pass0=DeterministicMockAdapter(),
        pass1=DeterministicMockAdapter(),
        pass2=DeterministicMockAdapter(),
    )


def _explicit_context_datetime(value: datetime | str, *, name: str) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"{name} must be an ISO-8601 datetime") from exc
    else:
        raise TypeError(f"{name} must be a datetime or ISO-8601 string")
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")
    return parsed


def default_case_context(
    text: str,
    *,
    now: datetime | None = None,
    decision_time: datetime | str | None = None,
    evidence_cutoff: datetime | str | None = None,
    source_known_at: datetime | str | None = None,
) -> E2ECaseContext:
    explicit_values = (decision_time, evidence_cutoff, source_known_at)
    if any(value is not None for value in explicit_values):
        if any(value is None for value in explicit_values):
            raise ValueError(
                "decision_time, evidence_cutoff and source_known_at must be "
                "provided together"
            )
        frozen_decision_time = _explicit_context_datetime(
            decision_time, name="decision_time"
        )
        frozen_cutoff = _explicit_context_datetime(
            evidence_cutoff, name="evidence_cutoff"
        )
        frozen_source_known = _explicit_context_datetime(
            source_known_at, name="source_known_at"
        )
        if not frozen_source_known <= frozen_cutoff <= frozen_decision_time:
            raise ValueError(
                "source_known_at <= evidence_cutoff <= decision_time is required"
            )
        resolved_decision_time = frozen_decision_time
        resolved_cutoff = frozen_cutoff
        resolved_source_known = frozen_source_known
    else:
        resolved_decision_time = now or datetime.now(timezone.utc)
        resolved_cutoff = resolved_decision_time - timedelta(minutes=1)
        resolved_source_known = resolved_cutoff - timedelta(minutes=1)
    digest = raw_source_hash(text)[:16]
    return E2ECaseContext(
        case_id=f"case-{digest}",
        document_id=f"document-{digest}",
        decision_request_id=f"dr-{digest}",
        decision_time=resolved_decision_time,
        evidence_cutoff=resolved_cutoff,
        source_known_at=resolved_source_known,
        locale="zh-CN",
    )
