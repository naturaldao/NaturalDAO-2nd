from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Mapping, Sequence

import jsonschema
from pydantic import Field, model_validator

from ..runtime_assets import default_runtime_root
from .contracts import V6Model, canonical_hash, deep_freeze_model
from .observation_contracts import (
    COLLECTION_COVERAGE_FIELDS,
    DECISIVE_FIELD_EVIDENCE_RULES,
)
from .single_observation import ObservationDraft
from .fact_dictionary import (
    FactDictionary,
    FactDictionaryEntry,
    fact_dictionary_digest,
    load_fact_dictionary,
    parse_selector,
    selector_subject_type,
)
from .feature_manifest import (
    FeatureManifest,
    load_feature_bundle,
    validate_feature_closure,
)
from .projection_registry import (
    ProjectionFieldRule,
    ProjectionRegistry,
    load_projection_registry,
    projection_registry_digest,
)


ROOT = default_runtime_root()
SCHEMA_DIR = ROOT / "rules/schemas/v6"
PASS1_SCHEMA_PATH = SCHEMA_DIR / "observation_pass1.schema.json"
PASS2_SCHEMA_PATH = SCHEMA_DIR / "observation_pass2.schema.json"
GUIDE_SCHEMA_PATH = SCHEMA_DIR / "observation_guide.schema.json"
GUIDE_PATH = ROOT / "rules/v6/guides/observation_guide.yaml"
PROMPT_DIR = ROOT / "rules/v6/prompts"

GUIDE_SCHEMA_VERSION = "pol2-v6-observation-guide-v2"
GUIDE_PROMPT_VERSION = "pol2-v6-observation-guide-prompt-v2"
SINGLE_GUIDE_PROMPT_VERSION = "pol2-v6-single-observation-guide-prompt-v1"

SINGLE_OBSERVATION_PARTITIONS: dict[str, tuple[str, ...]] = {
    "sources": ("evidence", "entities", "resources"),
    "semantics": ("propositions", "events", "outcomes"),
    "epistemics": ("claims", "conditions", "edges"),
    "governance": ("permission_scopes", "consents", "authorizations"),
}

SINGLE_OBSERVATION_ROOT_FIELDS = (
    *SINGLE_OBSERVATION_PARTITIONS,
    "collection_coverage",
    "field_evidence",
    "unknown_fields",
    "not_applicable_fields",
)

SINGLE_OBSERVATION_REQUIRED_ROOTS = tuple(
    name for name in SINGLE_OBSERVATION_ROOT_FIELDS if name != "field_evidence"
)

# This is the positive model boundary. A new field in an internal contract is
# invisible to the model until it is deliberately added here and reviewed.
SINGLE_OBSERVATION_ALLOWED_FIELDS = (
    "authorizations[].authority_basis",
    "authorizations[].authority_basis_refs",
    "authorizations[].consent_slots",
    "authorizations[].constraint_condition_slots",
    "authorizations[].grant_event_slot",
    "authorizations[].grant_slot",
    "authorizations[].grantee",
    "authorizations[].grantor",
    "authorizations[].permission_scope_slot",
    "authorizations[].redelegable",
    "authorizations[].source_grant_slot",
    "claims[].asserted_by",
    "claims[].attributed_to",
    "claims[].claim_act_event_slot",
    "claims[].claim_mode",
    "claims[].claim_slot",
    "claims[].commitment",
    "claims[].epistemic_basis",
    "claims[].evidence_slots",
    "claims[].frame",
    "claims[].frame_basis",
    "claims[].presentation_mode",
    "claims[].primary_segment_refs",
    "claims[].proposition_slot",
    "claims[].purpose_disclosure",
    "claims[].purpose_proposition_slots",
    "claims[].source_claim_slot",
    "claims[].stance",
    "conditions[].condition_category",
    "conditions[].condition_slot",
    "conditions[].expression",
    "conditions[].evidence_slots",
    "consents[].acknowledgement_event_slots",
    "consents[].consent_event_slot",
    "consents[].consent_slot",
    "consents[].disclosure_event_slots",
    "consents[].grantee",
    "consents[].grantor",
    "consents[].permission_scope_slot",
    "consents[].quality.acknowledgement_behavior",
    "consents[].quality.capacity_evidence",
    "consents[].quality.consent_behavior",
    "consents[].quality.explicit",
    "consents[].quality.information_disclosure",
    "consents[].revocable",
    "edges[].causal_basis",
    "edges[].causal_strength",
    "edges[].consequence_kind",
    "edges[].content_polarity",
    "edges[].edge_family",
    "edges[].edge_slot",
    "edges[].edge_type",
    "edges[].evidence_slots",
    "edges[].from_ref.slot",
    "edges[].realization_status",
    "edges[].role",
    "edges[].to_ref.slot",
    "entities[].aliases",
    "entities[].canonical_label",
    "entities[].entity_kind",
    "entities[].entity_slot",
    "entities[].external_refs",
    "entities[].mention_spans",
    "events[].action_term",
    "events[].access_purpose",
    "events[].assertion_status",
    "events[].attempt_status",
    "events[].completion_status",
    "events[].event_kind",
    "events[].event_slot",
    "events[].event_time",
    "events[].evidence_slots",
    "events[].frame",
    "events[].frame_basis",
    "events[].object_refs",
    "events[].occurrence_assertion",
    "events[].occurrence_basis",
    "events[].outcome_slots",
    "events[].participants",
    "events[].participants[].role",
    "events[].primary_segment_ref",
    "events[].proposition_slot",
    "events[].resource_refs",
    "events[].speaker_endorsement",
    "evidence[].evidence_slot",
    "evidence[].source_id",
    "evidence[].source_type",
    "outcomes[].affected",
    "outcomes[].baseline_evidence_refs",
    "outcomes[].effect_dimensions",
    "outcomes[].effect_direction",
    "outcomes[].evidence_slots",
    "outcomes[].observed_at",
    "outcomes[].outcome_slot",
    "outcomes[].realized_status",
    "outcomes[].source_event_slot",
    "permission_scopes[].actions[].family",
    "permission_scopes[].actions[].term",
    "permission_scopes[].audiences",
    "permission_scopes[].closure",
    "permission_scopes[].conditions",
    "permission_scopes[].contexts",
    "permission_scopes[].exclusions",
    "permission_scopes[].limits",
    "permission_scopes[].permission_scope_slot",
    "permission_scopes[].purposes",
    "permission_scopes[].resources",
    "propositions[].arguments",
    "propositions[].assertion_status",
    "propositions[].content_polarity",
    "propositions[].evidence_slots",
    "propositions[].frame",
    "propositions[].frame_basis",
    "propositions[].modality",
    "propositions[].negation_scope",
    "propositions[].predicate",
    "propositions[].presentation_mode",
    "propositions[].primary_segment_refs",
    "propositions[].proposition_kind",
    "propositions[].proposition_slot",
    "propositions[].quantifier",
    "resources[].aliases",
    "resources[].canonical_label",
    "resources[].component_resource_slots",
    "resources[].external_refs",
    "resources[].parent_resource_slot",
    "resources[].resource_kind",
    "resources[].resource_slot",
)

SINGLE_OBSERVATION_SUPPLEMENTAL_FIELDS: dict[str, dict[str, Any]] = {
    "authorizations[].constraint_condition_slots": {
        "owning_model": "DraftAuthorization",
        "ownership": "pass2_model",
        "value_type": "array",
        "definition": "Local condition slots that further constrain the grant.",
        "allowed_values": [],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "[]",
    },
    "authorizations[].grantee": {
        "owning_model": "DraftAuthorization",
        "ownership": "pass2_model",
        "value_type": "object",
        "definition": "Member set that receives the authority.",
        "allowed_values": [],
        "required": True,
        "missing_behavior": "must_supply",
        "example_value": "<schema-value>",
    },
    "authorizations[].grantor": {
        "owning_model": "DraftAuthorization",
        "ownership": "pass2_model",
        "value_type": "object",
        "definition": "Member set that grants the authority.",
        "allowed_values": [],
        "required": True,
        "missing_behavior": "must_supply",
        "example_value": "<schema-value>",
    },
    "claims[].epistemic_basis": {
        "owning_model": "DraftClaim",
        "ownership": "pass2_model",
        "value_type": "enum",
        "definition": "Basis by which the claim is presented: direct observation, firsthand report, secondhand report, inference, or external record.",
        "allowed_values": [
            "direct_observation",
            "firsthand_report",
            "secondhand_report",
            "inference",
            "external_record",
            "unknown",
        ],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "firsthand_report",
    },
    "conditions[].expression.comparator": {
        "owning_model": "DraftConditionExpression",
        "ownership": "pass1_model",
        "value_type": "enum",
        "definition": "Comparison operator used only when expression.operator is compare.",
        "allowed_values": [
            "eq",
            "neq",
            "lt",
            "lte",
            "gt",
            "gte",
            "in",
            "not_in",
            "unknown",
        ],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "gte",
    },
    "conditions[].expression.operator": {
        "owning_model": "DraftConditionExpression",
        "ownership": "pass1_model",
        "value_type": "enum",
        "definition": "Logical or comparison operation used by the condition expression.",
        "allowed_values": [
            "all",
            "any",
            "not",
            "compare",
            "condition_ref",
            "unknown",
        ],
        "required": True,
        "missing_behavior": "emit_unknown",
        "example_value": "all",
    },
    "conditions[].expression.terms[].term_kind": {
        "owning_model": "DraftConditionTerm",
        "ownership": "pass1_model",
        "value_type": "enum",
        "definition": "Kind of one condition term.",
        "allowed_values": [
            "object_ref",
            "proposition_ref",
            "condition_ref",
            "type_ref",
            "literal",
            "unknown",
        ],
        "required": True,
        "missing_behavior": "emit_unknown",
        "example_value": "object_ref",
    },
    "conditions[].expression.terms[].slot": {
        "owning_model": "DraftConditionTerm",
        "ownership": "pass1_model",
        "value_type": "literal",
        "definition": "Local object, proposition, or condition slot referenced by this term.",
        "allowed_values": [],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "entity-1",
    },
    "entities[].external_refs": {
        "owning_model": "DraftEntity",
        "ownership": "pass1_model",
        "value_type": "array",
        "definition": "External identifiers explicitly attached to the entity in the source.",
        "allowed_values": [],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "[]",
    },
    "conditions[].expression.terms[].value": {
        "owning_model": "DraftConditionTerm",
        "ownership": "pass1_model",
        "value_type": "string",
        "definition": "Literal value for a literal condition term.",
        "allowed_values": [],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "short literal",
    },
    "consents[].acknowledgement_event_slots": {
        "owning_model": "DraftConsent",
        "ownership": "pass2_model",
        "value_type": "array",
        "definition": "Local events showing acknowledgement of the consent information.",
        "allowed_values": [],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "[]",
    },
    "consents[].disclosure_event_slots": {
        "owning_model": "DraftConsent",
        "ownership": "pass2_model",
        "value_type": "array",
        "definition": "Local events showing what information was disclosed for consent.",
        "allowed_values": [],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "[]",
    },
    "consents[].grantee": {
        "owning_model": "DraftConsent",
        "ownership": "pass2_model",
        "value_type": "object",
        "definition": "Member set receiving the permission described by the consent.",
        "allowed_values": [],
        "required": True,
        "missing_behavior": "must_supply",
        "example_value": "<schema-value>",
    },
    "consents[].grantor": {
        "owning_model": "DraftConsent",
        "ownership": "pass2_model",
        "value_type": "object",
        "definition": "Member set giving the consent.",
        "allowed_values": [],
        "required": True,
        "missing_behavior": "must_supply",
        "example_value": "<schema-value>",
    },
    "events[].participants": {
        "owning_model": "DraftEvent",
        "ownership": "pass1_model",
        "value_type": "array",
        "definition": "Explicit event participants with role and member set.",
        "allowed_values": [],
        "required": True,
        "missing_behavior": "must_supply",
        "example_value": "<schema-value>",
    },
    "events[].resource_refs": {
        "owning_model": "DraftEvent",
        "ownership": "pass1_model",
        "value_type": "object",
        "definition": "Explicit resource member set used, affected, or targeted by the event.",
        "allowed_values": [],
        "required": True,
        "missing_behavior": "must_supply",
        "example_value": "<schema-value>",
    },
    "outcomes[].affected": {
        "owning_model": "DraftOutcome",
        "ownership": "pass1_model",
        "value_type": "object",
        "definition": "Member set whose interest or condition is affected by the outcome.",
        "allowed_values": [],
        "required": True,
        "missing_behavior": "must_supply",
        "example_value": "<schema-value>",
    },
    "outcomes[].baseline_evidence_refs": {
        "owning_model": "DraftOutcome",
        "ownership": "pass1_model",
        "value_type": "array",
        "definition": "Evidence slots that establish the condition before the observed ecological or welfare change.",
        "allowed_values": [],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "[]",
    },
    "permission_scopes[].audiences": {
        "owning_model": "DraftPermissionScope",
        "ownership": "pass2_model",
        "value_type": "object",
        "definition": "Explicit audience member set for the permission scope.",
        "allowed_values": [],
        "required": True,
        "missing_behavior": "must_supply",
        "example_value": "<schema-value>",
    },
    "permission_scopes[].resources": {
        "owning_model": "DraftPermissionScope",
        "ownership": "pass2_model",
        "value_type": "object",
        "definition": "Explicit resource member set covered by the permission scope.",
        "allowed_values": [],
        "required": True,
        "missing_behavior": "must_supply",
        "example_value": "<schema-value>",
    },
    "permission_scopes[].limits": {
        "owning_model": "DraftPermissionScope",
        "ownership": "pass2_model",
        "value_type": "array",
        "definition": "Explicit limits on a permission scope, including kind, dimension, comparator, typed value, unit, and description.",
        "allowed_values": [],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "[]",
    },
    "resources[].external_refs": {
        "owning_model": "DraftResource",
        "ownership": "pass1_model",
        "value_type": "array",
        "definition": "External identifiers explicitly attached to the resource in the source.",
        "allowed_values": [],
        "required": False,
        "missing_behavior": "omit_optional",
        "example_value": "[]",
    },
}


def _single_observation_fields(
    guide: ObservationGuide,
) -> list[ObservationGuideField]:
    by_path = {
        field.field_path: field
        for field in [*guide.pass1.fields, *guide.pass2.fields]
    }
    selected: list[ObservationGuideField] = []
    for path in SINGLE_OBSERVATION_ALLOWED_FIELDS:
        field = by_path.get(path)
        if field is not None:
            selected.append(field)
            continue
        supplemental = SINGLE_OBSERVATION_SUPPLEMENTAL_FIELDS.get(path)
        if supplemental is None:
            raise ValueError(f"single observation field is not resolvable: {path}")
        selected.append(
            ObservationGuideField(
                field_path=path,
                origin=FieldOrigin.STRUCTURAL,
                reference_scope=ReferenceScope.NONE,
                external_slot_kind=None,
                unknown_channel=UnknownChannel.ENUM_UNKNOWN
                if supplemental["value_type"] == "enum"
                else UnknownChannel.NONE,
                not_applicable_allowed=False,
                evidence_requirement=(
                    "Base the value on visible source text and linked evidence. "
                    "Use unknown only when this field exposes that channel."
                ),
                **supplemental,
            )
        )
    return selected
GUIDE_VERSION = 2

INFRASTRUCTURE_FIELDS = (
    "contract_version",
    "case_id",
    "document_id",
    "decision_request_id",
    "field_evidence",
    "unknown_fields",
    "not_applicable_fields",
    "collection_coverage",
)

PASS_INFRASTRUCTURE_FIELDS = {
    "pass1": INFRASTRUCTURE_FIELDS,
    "pass2": (*INFRASTRUCTURE_FIELDS, "correction_request"),
}

CANONICAL_OBJECT_ID_FIELDS = {
    "entity_id",
    "resource_id",
    "proposition_id",
    "event_id",
    "outcome_id",
    "claim_id",
    "consent_id",
    "authorization_id",
    "grant_id",
    "condition_id",
    "edge_id",
    "permission_scope_id",
    "evidence_id",
}

# Some closed schema objects express one reusable contract rather than a set of
# independent optional fields.  A member set, for example, must always be able
# to say whether its members are known or still unresolved.  Once any field of
# such an object is active, keeping only the selected leaf fields would make the
# rest of the declared object impossible to emit and force the model to bend
# the observation into a different shape.
FULLY_SELECTED_SCHEMA_REFS = frozenset({"member_set_draft"})

REQUIRED_CORE_FIELDS = frozenset(
    {
        "propositions[].proposition_kind",
        "propositions[].predicate",
        "propositions[].content_polarity",
        "propositions[].negation_scope",
        "propositions[].frame",
        "propositions[].frame_basis",
        "propositions[].presentation_mode",
        "propositions[].assertion_status",
        "edges[].role",
        "edges[].content_polarity",
        "edges[].consequence_kind",
        "edges[].realization_status",
        "claims[].asserted_by",
        "claims[].attributed_to",
    }
)

STRUCTURAL_ALLOWED_VALUES: dict[str, tuple[str, ...]] = {
    "events[].attempt_status": ("attempted", "not_attempted", "unknown"),
    "events[].assertion_status": (
        "asserted",
        "denied",
        "reported",
        "quoted",
        "hypothetical",
        "unknown",
    ),
    "propositions[].assertion_status": (
        "asserted",
        "denied",
        "reported",
        "quoted",
        "hypothetical",
        "unknown",
    ),
    "propositions[].presentation_mode": (
        "direct_quote",
        "nested_quote",
        "reported",
        "paraphrase",
        "none",
        "unknown",
    ),
    "propositions[].quantifier": (
        "all",
        "some",
        "none",
        "exact",
        "unknown",
    ),
    "conditions[].condition_category": (
        "requirement",
        "prohibition",
        "permission",
        "threat_consequence",
        "promise_consequence",
        "rule",
        "trigger",
        "resource_access",
        "allocation_criteria",
        "other",
        "unknown",
    ),
    "edges[].causal_basis": (
        "direct",
        "mechanism",
        "statistical",
        "inferred",
        "explicit",
        "not_applicable",
        "other",
    ),
    "edges[].causal_strength": (
        "sufficient",
        "contributory",
        "weak",
        "direct",
        "not_applicable",
        "other",
    ),
    "edges[].edge_type": (
        "cause",
        "causes",
        "causal_link",
        "causal_relation",
        "support",
        "support_link",
        "owns",
        "controls",
        "permission",
        "prohibition",
        "delegation",
        "membership",
        "role",
        "policy",
        "condition_scope",
        "governed_by",
        "dependency",
        "future_relation",
        "prediction",
        "dedup",
        "other",
        "unknown",
    ),
    "edges[].role": (
        "actor",
        "cause",
        "condition",
        "criterion",
        "owner",
        "controller",
        "source",
        "target",
        "beneficiary",
        "permission",
        "membership",
        "delegate",
        "evidence",
        "other",
        "unknown",
    ),
    "outcomes[].effect_dimensions": (
        "protected_interest",
        "access",
        "body_safety",
        "delayed",
        "benefit",
        "no_harm",
        "order_fulfillment",
        "physical_integrity",
        "liberty",
        "privacy",
        "property",
        "property_damage",
        "property_loss",
        "economic",
        "financial",
        "psychological",
        "psychological_integrity",
        "mental_health",
        "health",
        "wellbeing",
        "welfare",
        "reputation",
        "reputational",
        "ecological",
        "environment",
        "environmental",
        "possession",
        "capability",
        "public_benefit",
        "public_service",
        "other",
    ),
    "events[].resource_refs.known[].role": (
        "actor",
        "target",
        "object",
        "affected",
        "beneficiary",
        "recipient",
        "source",
        "owner",
        "controller",
        "speaker",
        "witness",
        "other",
        "unknown",
    ),
    "permission_scopes[].actions[].family": (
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
    ),
    "permission_scopes[].limits[].kind": (
        "time_window",
        "usage_count",
        "purpose",
        "audience",
        "context",
        "location",
        "data_scope",
        "other",
        "unknown",
    ),
    "edges[].content_polarity": ("positive", "negative", "unknown"),
    "edges[].realization_status": (
        "realized",
        "pending",
        "not_applicable",
        "unknown",
    ),
    "consents[].revocable": (
        "revocable",
        "not_revocable",
        "irrevocable",
        "unknown",
    ),
    "authorizations[].redelegable": (
        "redelegable",
        "not_redelegable",
        "unknown",
    ),
    "consents[].quality.information_disclosure": (
        "disclosed",
        "partial",
        "not_disclosed",
        "unknown",
    ),
    "consents[].quality.acknowledgement_behavior": (
        "acknowledged",
        "questioned",
        "ignored",
        "not_stated",
        "unknown",
    ),
    "consents[].quality.capacity_evidence": (
        "present",
        "absent",
        "unknown",
    ),
    "consents[].quality.consent_behavior": (
        "accepted",
        "refused",
        "withdrew",
        "not_stated",
        "unknown",
    ),
    "consents[].quality.explicit": (
        "explicit",
        "implicit",
        "absent",
        "unknown",
    ),
}


@dataclass(frozen=True)
class RootSpec:
    root: str
    owner: str
    model_name: str
    subject_type: str


PASS1_ROOTS = {
    "evidence": RootSpec("evidence", "pass1_model", "DraftEvidence", "evidence_ref"),
    "entities": RootSpec("entities", "pass1_model", "DraftEntity", "entity"),
    "resources": RootSpec("resources", "pass1_model", "DraftResource", "resource"),
    "propositions": RootSpec(
        "propositions", "pass1_model", "DraftProposition", "proposition"
    ),
    "events": RootSpec("events", "pass1_model", "DraftEvent", "event"),
    "outcomes": RootSpec("outcomes", "pass1_model", "DraftOutcome", "outcome"),
    "conditions": RootSpec("conditions", "pass1_model", "DraftCondition", "condition"),
    "edges": RootSpec("edges", "pass1_model", "DraftEdge", "edge"),
}

PASS2_ROOTS = {
    "evidence": RootSpec("evidence", "pass2_model", "DraftEvidence", "evidence_ref"),
    "permission_scopes": RootSpec(
        "permission_scopes",
        "pass2_model",
        "DraftPermissionScope",
        "permission_scope",
    ),
    "claims": RootSpec("claims", "pass2_model", "DraftClaim", "claim"),
    "consents": RootSpec("consents", "pass2_model", "DraftConsent", "consent"),
    "authorizations": RootSpec(
        "authorizations", "pass2_model", "DraftAuthorization", "authorization"
    ),
}

SUBJECT_ROOTS = {
    spec.subject_type: (pass_name, spec)
    for pass_name, specs in (("pass1", PASS1_ROOTS), ("pass2", PASS2_ROOTS))
    for spec in specs.values()
}

FIELD_ALIASES = {
    "event_id": "event_slot",
    "outcome_id": "outcome_slot",
    "proposition_id": "proposition_slot",
    "claim_id": "claim_slot",
    "edge_id": "edge_slot",
    "condition_id": "condition_slot",
    "entity_id": "entity_slot",
    "resource_id": "resource_slot",
    "evidence_refs": "evidence_slots",
    "outcome_refs": "outcome_slots",
    "claim_act_event_id": "claim_act_event_slot",
    "goal_proposition_id": "goal_proposition_slot",
    "source_claim_id": "source_claim_slot",
}


class FieldOrigin(StrEnum):
    FEATURE_DEPENDENCY = "feature_dependency"
    PROJECTION_DEPENDENCY = "projection_dependency"
    STRUCTURAL = "structural"


class ReferenceScope(StrEnum):
    NONE = "none"
    PASS1_LOCAL = "pass1_local"
    PASS2_LOCAL = "pass2_local"
    PASS1_EXTERNAL = "pass1_external"
    SEGMENTATION_INPUT = "segmentation_input"


class ExternalSlotKind(StrEnum):
    PROPOSITION = "proposition"
    EVENT = "event"
    EVIDENCE = "evidence"


class UnknownChannel(StrEnum):
    NONE = "none"
    ENUM_UNKNOWN = "enum_unknown"


class MissingBehavior(StrEnum):
    EMIT_UNKNOWN = "emit_unknown"
    OMIT_OPTIONAL = "omit_optional"
    MUST_SUPPLY = "must_supply"


@dataclass(frozen=True)
class ModelFieldDependency:
    field_path: str
    pass_name: str
    owning_model: str
    origin: FieldOrigin
    required: bool
    fact_ids: tuple[str, ...] = field(default_factory=tuple)
    projection_rule_ids: tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class GuideDependencyClosure:
    enabled_fact_ids: tuple[str, ...]
    resolved_fact_ids: tuple[str, ...]
    projection_rule_ids: tuple[str, ...]
    projection_source_fact_ids: tuple[str, ...]
    unmodeled_fact_ids: tuple[str, ...]
    model_fields: tuple[ModelFieldDependency, ...]

    def fields_for(self, pass_name: Literal["pass1", "pass2"]) -> list[ModelFieldDependency]:
        return sorted(
            (
                dependency
                for dependency in self.model_fields
                if dependency.pass_name == pass_name
            ),
            key=lambda item: item.field_path,
        )


class ObservationGuideField(V6Model):
    field_path: str = Field(min_length=1)
    owning_model: str = Field(min_length=1)
    ownership: Literal["pass1_model", "pass2_model"]
    origin: FieldOrigin
    value_type: str = Field(min_length=1)
    definition: str = Field(min_length=1)
    allowed_values: list[str]
    required: bool
    reference_scope: ReferenceScope
    external_slot_kind: ExternalSlotKind | None
    unknown_channel: UnknownChannel
    not_applicable_allowed: bool
    missing_behavior: MissingBehavior
    evidence_requirement: str = Field(min_length=1)
    example_value: str = Field(min_length=1)

    @model_validator(mode="after")
    def _field_contract(self) -> "ObservationGuideField":
        if len(self.allowed_values) != len(set(self.allowed_values)):
            raise ValueError("allowed values must be unique")
        if self.value_type == "enum" and not self.allowed_values:
            raise ValueError("enum fields require allowed values")
        if self.missing_behavior == MissingBehavior.EMIT_UNKNOWN:
            if self.unknown_channel == UnknownChannel.NONE:
                raise ValueError("emit_unknown requires a schema-supported unknown channel")
        if self.external_slot_kind is not None:
            if self.reference_scope != ReferenceScope.PASS1_EXTERNAL:
                raise ValueError("external slot kinds require pass1_external scope")
        if self.ownership == "pass1_model" and self.reference_scope in {
            ReferenceScope.PASS2_LOCAL,
            ReferenceScope.PASS1_EXTERNAL,
        }:
            raise ValueError("pass1 fields cannot depend on pass2 objects")
        leaf_name = self.field_path.rsplit(".", 1)[-1]
        is_reference_shape = (
            leaf_name.endswith("_slot")
            or leaf_name.endswith("_slots")
            or leaf_name.endswith("segment_ref")
            or leaf_name.endswith("segment_refs")
            or leaf_name == "source_id"
        )
        if is_reference_shape and "canonical" in self.definition.casefold():
            raise ValueError("draft reference definitions cannot describe canonical IDs")
        return self


class ObservationGuidePass(V6Model):
    pass_name: Literal["pass1", "pass2"]
    source_schema_path: str
    source_schema_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    guided_schema_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    top_level_fields: list[str] = Field(min_length=1)
    fields: list[ObservationGuideField] = Field(min_length=1)

    @model_validator(mode="after")
    def _pass_contract(self) -> "ObservationGuidePass":
        paths = [field.field_path for field in self.fields]
        if len(paths) != len(set(paths)):
            raise ValueError("guide field paths must be unique")
        if len(self.top_level_fields) != len(set(self.top_level_fields)):
            raise ValueError("guide top-level fields must be unique")
        roots = {path.split("[]", 1)[0] for path in paths}
        allowed_roots = set(self.top_level_fields) - set(
            PASS_INFRASTRUCTURE_FIELDS[self.pass_name]
        )
        if roots != allowed_roots:
            raise ValueError("guide top-level roots do not equal active field roots")
        for field in self.fields:
            if field.ownership != f"{self.pass_name}_model":
                raise ValueError("guide field ownership does not match containing pass")
        return self


class ObservationGuide(V6Model):
    schema_version: Literal["pol2-v6-observation-guide-v2"]
    guide_version: int = Field(ge=2)
    contract_version: str = Field(min_length=1)
    pass1: ObservationGuidePass
    pass2: ObservationGuidePass
    fact_dictionary_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    projection_registry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    guide_digest: str = Field(pattern=r"^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def _digest_matches(self) -> "ObservationGuide":
        payload = self.model_dump(mode="json", exclude={"guide_digest"})
        if canonical_hash(payload) != self.guide_digest:
            raise ValueError("guide_digest does not match guide content")
        return self


class ObservationPrompt(V6Model):
    pass_name: Literal["pass1", "pass2"]
    prompt_version: Literal["pol2-v6-observation-guide-prompt-v2"]
    source_schema_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    guided_schema_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    guide_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    prompt_text: str = Field(min_length=1)
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")


class GuideValidationIssue(V6Model):
    code: str
    message: str
    field_path: str | None = None
    pass_name: str | None = None


class GuideValidationReport(V6Model):
    ok: bool
    issues: list[GuideValidationIssue]


def build_observation_guide_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": GUIDE_SCHEMA_VERSION,
        **ObservationGuide.model_json_schema(mode="serialization"),
    }


def _resolve_schema_nodes(
    schema: Mapping[str, Any],
    node: Any,
    seen_refs: frozenset[str] = frozenset(),
) -> list[Mapping[str, Any]]:
    if not isinstance(node, Mapping):
        return []
    reference = node.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        name = reference.removeprefix("#/$defs/")
        if name in seen_refs:
            return []
        definitions = schema.get("$defs", {})
        if not isinstance(definitions, Mapping) or name not in definitions:
            return []
        return _resolve_schema_nodes(
            schema, definitions[name], seen_refs | {name}
        )
    variants: list[Mapping[str, Any]] = []
    for key in ("anyOf", "oneOf", "allOf"):
        for candidate in node.get(key, []):
            variants.extend(_resolve_schema_nodes(schema, candidate, seen_refs))
    if variants:
        return variants
    return [node]


def _path_tokens(field_path: str) -> list[str]:
    return re.findall(r"[^.\[\]]+|\[\]", field_path)


def _schema_nodes_for_path(
    schema: Mapping[str, Any], field_path: str
) -> list[Mapping[str, Any]]:
    nodes: list[Mapping[str, Any]] = [schema]
    for token in _path_tokens(field_path):
        next_nodes: list[Mapping[str, Any]] = []
        for node in nodes:
            for resolved in _resolve_schema_nodes(schema, node):
                if token == "[]":
                    next_nodes.extend(
                        _resolve_schema_nodes(schema, resolved.get("items", {}))
                    )
                    continue
                properties = resolved.get("properties", {})
                if isinstance(properties, Mapping) and token in properties:
                    next_nodes.extend(
                        _resolve_schema_nodes(schema, properties[token])
                    )
        nodes = next_nodes
        if not nodes:
            return []
    return nodes


def _schema_path_exists(schema: Mapping[str, Any], field_path: str) -> bool:
    return bool(_schema_nodes_for_path(schema, field_path))


def _schema_value_type(nodes: Sequence[Mapping[str, Any]]) -> str:
    enum_values = _schema_enum_values(nodes)
    if enum_values:
        return "enum"
    types: list[str] = []
    for node in nodes:
        node_type = node.get("type")
        values = node_type if isinstance(node_type, list) else [node_type]
        for value in values:
            if isinstance(value, str) and value != "null" and value not in types:
                types.append(value)
    if not types:
        return "schema-value"
    if len(types) == 1:
        return types[0]
    return " | ".join(types)


def _schema_enum_values(nodes: Sequence[Mapping[str, Any]]) -> list[str]:
    values: list[str] = []
    for node in nodes:
        for value in node.get("enum", []):
            if isinstance(value, str) and value not in values:
                values.append(value)
    return values


def _schema_nullable(nodes: Sequence[Mapping[str, Any]]) -> bool:
    return any(node.get("type") == "null" for node in nodes)


def _schema_field_required(schema: Mapping[str, Any], field_path: str) -> bool:
    nodes: list[Mapping[str, Any]] = [schema]
    required_everywhere = True
    for token in _path_tokens(field_path):
        if token == "[]":
            next_nodes: list[Mapping[str, Any]] = []
            for node in nodes:
                for resolved in _resolve_schema_nodes(schema, node):
                    next_nodes.extend(
                        _resolve_schema_nodes(schema, resolved.get("items", {}))
                    )
            nodes = next_nodes
            continue
        found_required = False
        next_nodes = []
        for node in nodes:
            for resolved in _resolve_schema_nodes(schema, node):
                properties = resolved.get("properties", {})
                if not isinstance(properties, Mapping) or token not in properties:
                    continue
                found_required = found_required or token in resolved.get("required", [])
                next_nodes.extend(
                    _resolve_schema_nodes(schema, properties[token])
                )
        if not found_required:
            required_everywhere = False
        nodes = next_nodes
    return required_everywhere


def _mode_model_path(entry: FactDictionaryEntry) -> list[str]:
    parsed = parse_selector(entry.selector)
    subject_type = selector_subject_type(parsed)
    root_info = SUBJECT_ROOTS.get(subject_type)
    if root_info is None or not parsed.tokens:
        return []
    _, root_spec = root_info
    tokens = list(parsed.tokens)
    def model_field(field_tokens: list[str]) -> str:
        mapped: list[str] = []
        for index, token in enumerate(field_tokens):
            if token == "*":
                if index < len(field_tokens) - 1:
                    mapped.append("[]")
            elif index == 0:
                mapped.append(FIELD_ALIASES.get(token, token))
            else:
                mapped.append(token)
        field = f"{root_spec.root}[]"
        for token in mapped:
            field += token if token == "[]" else f".{token}"
        return field

    if tokens[:2] == ["from_ref", "object_ref"]:
        tokens = ["from_ref", "slot"]
    elif tokens[:2] == ["to_ref", "object_ref"]:
        tokens = ["to_ref", "slot"]
    elif (
        tokens[-1:] == ["object_ref"]
        and "known" in tokens
        and "*" in tokens
    ):
        base_tokens = tokens[:-1]
        return [
            model_field([*base_tokens, "ref_kind"]),
            model_field([*base_tokens, "slot"]),
        ]
    elif subject_type == "outcome" and tokens == ["affected", "known"]:
        return [
            f"{root_spec.root}[].affected.known[].ref_kind",
            f"{root_spec.root}[].affected.known[].slot",
        ]
    else:
        return [model_field(tokens)]
    return [model_field(tokens)]


def _root_name_for_field(field_path: str) -> str:
    return field_path.split("[]", 1)[0]


def _root_spec(pass_name: str, root: str) -> RootSpec:
    specs = PASS1_ROOTS if pass_name == "pass1" else PASS2_ROOTS
    return specs[root]


STRUCTURAL_FIELDS: dict[str, dict[str, tuple[tuple[str, str, ReferenceScope, ExternalSlotKind | None], ...]]] = {
    "pass1": {
        "evidence": (
            ("evidence[].evidence_slot", "Local evidence slot used inside this pass.", ReferenceScope.NONE, None),
            ("evidence[].source_id", "Identifier of the host-supplied evidence source.", ReferenceScope.NONE, None),
            ("evidence[].source_type", "Kind of host-supplied input source.", ReferenceScope.NONE, None),
            ("evidence[].span_ids", "Observed source span identifiers supporting the evidence.", ReferenceScope.NONE, None),
            ("evidence[].observed_at", "Observed time when the evidence became available.", ReferenceScope.NONE, None),
        ),
        "entities": (
            ("entities[].entity_slot", "Local entity slot used by member sets in this pass.", ReferenceScope.NONE, None),
            ("entities[].entity_kind", "Kind of the observed entity.", ReferenceScope.NONE, None),
            ("entities[].canonical_label", "Display label of the observed entity.", ReferenceScope.NONE, None),
            ("entities[].aliases", "Observed aliases of the entity.", ReferenceScope.NONE, None),
            ("entities[].mention_spans", "Observed source mention spans for the entity.", ReferenceScope.NONE, None),
            ("entities[].evidence_slots", "Local evidence slots supporting the entity.", ReferenceScope.PASS1_LOCAL, None),
        ),
        "resources": (
            ("resources[].resource_slot", "Local resource slot used by member sets in this pass.", ReferenceScope.NONE, None),
            ("resources[].resource_kind", "Kind of the observed resource.", ReferenceScope.NONE, None),
            ("resources[].canonical_label", "Display label of the observed resource.", ReferenceScope.NONE, None),
            ("resources[].aliases", "Observed aliases of the resource.", ReferenceScope.NONE, None),
            ("resources[].mention_spans", "Observed source mention spans for the resource.", ReferenceScope.NONE, None),
            ("resources[].parent_resource_slot", "Local parent resource slot used inside this pass.", ReferenceScope.PASS1_LOCAL, None),
            ("resources[].component_resource_slots", "Observed component resource slots.", ReferenceScope.PASS1_LOCAL, None),
            ("resources[].evidence_slots", "Local evidence slots supporting the resource.", ReferenceScope.PASS1_LOCAL, None),
        ),
        "conditions": (
            ("conditions[].condition_slot", "Local condition slot used by edges and propositions in this pass.", ReferenceScope.NONE, None),
            ("conditions[].condition_category", "Category of the observed condition.", ReferenceScope.NONE, None),
            ("conditions[].expression", "Structured condition expression.", ReferenceScope.NONE, None),
            ("conditions[].evidence_slots", "Evidence slots for the observed condition.", ReferenceScope.PASS1_LOCAL, None),
        ),
        "propositions": (
            ("propositions[].proposition_slot", "Local proposition slot used inside this pass.", ReferenceScope.NONE, None),
            ("propositions[].proposition_kind", "Kind of the observed proposition.", ReferenceScope.NONE, None),
            ("propositions[].predicate", "Observed predicate wording from the source.", ReferenceScope.NONE, None),
            ("propositions[].arguments", "Observed proposition arguments as member sets.", ReferenceScope.NONE, None),
            ("propositions[].content_polarity", "Observed polarity of the proposition content.", ReferenceScope.NONE, None),
            ("propositions[].negation_scope", "Observed scope affected by negation.", ReferenceScope.NONE, None),
            ("propositions[].modality", "Observed modality of the proposition.", ReferenceScope.NONE, None),
            ("propositions[].frame", "Observed frame of the proposition.", ReferenceScope.NONE, None),
            ("propositions[].frame_basis", "Observed basis for the proposition frame.", ReferenceScope.NONE, None),
            ("propositions[].presentation_mode", "Observed presentation mode of the proposition.", ReferenceScope.NONE, None),
            ("propositions[].assertion_status", "Observed assertion status of the proposition.", ReferenceScope.NONE, None),
            ("propositions[].content_time", "Observed time interval of the proposition content.", ReferenceScope.NONE, None),
            ("propositions[].location_refs", "Observed location references for the proposition.", ReferenceScope.NONE, None),
            ("propositions[].quantifier", "Observed quantifier of the proposition.", ReferenceScope.NONE, None),
            ("propositions[].primary_segment_refs", "One or more local segmentation references.", ReferenceScope.SEGMENTATION_INPUT, None),
            ("propositions[].supporting_segment_refs", "Additional segmentation references that support the proposition.", ReferenceScope.SEGMENTATION_INPUT, None),
            ("propositions[].evidence_slots", "Local evidence slots supporting the proposition.", ReferenceScope.PASS1_LOCAL, None),
        ),
        "events": (
            ("events[].proposition_slot", "Local slot that links this event to a proposition.", ReferenceScope.PASS1_LOCAL, None),
            (
                "events[].action_family",
                "Controlled action family. Choose exactly one listed enum value. Use other "
                "only when no listed family fits; keep the original wording in action_term.",
                ReferenceScope.NONE,
                None,
            ),
            (
                "events[].action_term",
                "Original action wording from the source. Keep the observed wording here; "
                "the program normalizes it against the type registry.",
                ReferenceScope.NONE,
                None,
            ),
            (
                "events[].event_kind",
                "Kind of the observed event. Use speech_act only for the speaking act itself, "
                "not for the action described by the proposition.",
                ReferenceScope.NONE,
                None,
            ),
            (
                "events[].completion_status",
                "Completion of the event's own action. Use not_applicable when the action is "
                "only proposed, requested, planned, predicted, or has not occurred. This field "
                "never accepts pending; pending belongs to outcomes[].realized_status.",
                ReferenceScope.NONE,
                None,
            ),
            (
                "events[].resource_refs.known[].ref_kind",
                "Reference kind of a known event resource member.",
                ReferenceScope.NONE,
                None,
            ),
            (
                "events[].resource_refs.known[].slot",
                "Local slot of a known event resource member.",
                ReferenceScope.PASS1_LOCAL,
                None,
            ),
            (
                "events[].resource_refs.known[].role",
                "Optional role of a known event resource member.",
                ReferenceScope.NONE,
                None,
            ),
            (
                "events[].resource_refs.known[].qualifier",
                "Optional qualifier of a known event resource member.",
                ReferenceScope.NONE,
                None,
            ),
            ("events[].primary_segment_ref", "Local segmentation reference for the primary source span.", ReferenceScope.SEGMENTATION_INPUT, None),
            ("events[].supporting_segment_refs", "Additional segmentation references that support the event.", ReferenceScope.SEGMENTATION_INPUT, None),
            ("events[].object_refs", "Observed object references associated with the event.", ReferenceScope.NONE, None),
            ("events[].attempt_status", "Observed attempt status of the event.", ReferenceScope.NONE, None),
            ("events[].frame_basis", "Observed basis for the event frame.", ReferenceScope.NONE, None),
            ("events[].assertion_status", "Observed assertion status of the event.", ReferenceScope.NONE, None),
            ("events[].audience_refs", "Observed audience references for the event.", ReferenceScope.NONE, None),
            ("events[].primary_utterance_ref", "Observed primary utterance reference for the event.", ReferenceScope.NONE, None),
            ("events[].supporting_utterance_refs", "Observed supporting utterance references for the event.", ReferenceScope.NONE, None),
            ("events[].event_time", "Observed time interval of the event.", ReferenceScope.NONE, None),
            ("events[].participants[].member_set.closure", "Closure state of a participant member set.", ReferenceScope.NONE, None),
            ("events[].participants[].member_set.quantifier", "Quantifier of a participant member set.", ReferenceScope.NONE, None),
        ),
        "outcomes": (
            ("outcomes[].source_event_slot", "Local slot that links this outcome to its source event.", ReferenceScope.PASS1_LOCAL, None),
            ("outcomes[].goal_proposition_slot", "Optional local slot for the proposition describing the goal.", ReferenceScope.PASS1_LOCAL, None),
            ("outcomes[].affected.closure", "Closure state of the affected-member set.", ReferenceScope.NONE, None),
            ("outcomes[].affected.quantifier", "Quantifier of the affected-member set.", ReferenceScope.NONE, None),
            ("outcomes[].affected.known[].ref_kind", "Kind of a known affected object.", ReferenceScope.NONE, None),
            ("outcomes[].affected.known[].slot", "Local slot for a known affected object.", ReferenceScope.PASS1_LOCAL, None),
        ),
        "edges": (
            ("edges[].from_ref.ref_kind", "Object kind at the source end of the edge.", ReferenceScope.NONE, None),
            ("edges[].from_ref.slot", "Local slot at the source end of the edge.", ReferenceScope.PASS1_LOCAL, None),
            ("edges[].to_ref.ref_kind", "Object kind at the target end of the edge.", ReferenceScope.NONE, None),
            ("edges[].to_ref.slot", "Local slot at the target end of the edge.", ReferenceScope.PASS1_LOCAL, None),
            ("edges[].edge_family", "Structural family of the edge.", ReferenceScope.NONE, None),
            ("edges[].edge_type", "Structural type of the edge.", ReferenceScope.NONE, None),
            ("edges[].role", "Observed role of the edge.", ReferenceScope.NONE, None),
            ("edges[].content_polarity", "Observed content polarity of the edge.", ReferenceScope.NONE, None),
            ("edges[].consequence_kind", "Observed kind of consequence carried by the edge.", ReferenceScope.NONE, None),
            ("edges[].realization_status", "Observed realization status of the edge consequence.", ReferenceScope.NONE, None),
            ("edges[].evidence_slots", "Local evidence slots supporting the edge.", ReferenceScope.PASS1_LOCAL, None),
        ),
    },
    "pass2": {
        "claims": (
            ("claims[].claim_act_event_slot", "Local event slot from the preceding pass that represents the speech act.", ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVENT),
            ("claims[].asserted_by", "Observed member set asserting the claim.", ReferenceScope.NONE, None),
            ("claims[].attributed_to", "Observed member set to which a reported or quoted claim is attributed.", ReferenceScope.NONE, None),
            ("claims[].primary_segment_refs", "One or more local segmentation references for the claim.", ReferenceScope.SEGMENTATION_INPUT, None),
            ("claims[].supporting_segment_refs", "Additional segmentation references supporting the claim.", ReferenceScope.SEGMENTATION_INPUT, None),
            ("claims[].frame_basis", "Observed basis for the claim frame.", ReferenceScope.NONE, None),
            ("claims[].purpose_proposition_slots", "Observed proposition slots describing the purpose of the claim.", ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.PROPOSITION),
            ("claims[].speech_time", "Observed speech time of the claim.", ReferenceScope.NONE, None),
            ("claims[].content_time", "Observed content time of the claim.", ReferenceScope.NONE, None),
        ),
        "permission_scopes": (
            ("permission_scopes[].permission_scope_slot", "Local permission-scope slot used by consent and authorization drafts.", ReferenceScope.NONE, None),
            ("permission_scopes[].exclusions", "Observed exclusions from the permission scope.", ReferenceScope.NONE, None),
            ("permission_scopes[].resources.known[].ref_kind", "Reference kind of a known resource in the permission scope.", ReferenceScope.NONE, None),
            ("permission_scopes[].resources.known[].slot", "Local resource slot in the permission scope.", ReferenceScope.PASS1_EXTERNAL, None),
            ("permission_scopes[].audiences.known[].ref_kind", "Reference kind of a known audience member in the permission scope.", ReferenceScope.NONE, None),
            ("permission_scopes[].audiences.known[].slot", "Local entity slot of a known audience member in the permission scope.", ReferenceScope.PASS1_EXTERNAL, None),
            ("permission_scopes[].evidence_slots", "Prior-pass evidence supporting the permission scope.", ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVIDENCE),
        ),
        "consents": (
            ("consents[].consent_slot", "Local consent slot used by authorization drafts.", ReferenceScope.NONE, None),
            ("consents[].consent_event_slot", "Local prior-pass event slot representing the consent act.", ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVENT),
            ("consents[].quality.information_disclosure", "Observed information disclosure supporting consent.", ReferenceScope.NONE, None),
            ("consents[].quality.acknowledgement_behavior", "Observed acknowledgement behavior supporting consent.", ReferenceScope.NONE, None),
            ("consents[].quality.capacity_evidence", "Observed capacity evidence supporting consent.", ReferenceScope.NONE, None),
            ("consents[].grantor.known[].ref_kind", "Reference kind of a known consent grantor.", ReferenceScope.NONE, None),
            ("consents[].grantor.known[].slot", "Local entity slot of a known consent grantor.", ReferenceScope.PASS1_EXTERNAL, None),
            ("consents[].grantee.known[].ref_kind", "Reference kind of a known consent grantee.", ReferenceScope.NONE, None),
            ("consents[].grantee.known[].slot", "Local entity slot of a known consent grantee.", ReferenceScope.PASS1_EXTERNAL, None),
            ("consents[].permission_scope_slot", "Local permission-scope slot for the consent grant.", ReferenceScope.PASS2_LOCAL, None),
            ("consents[].assertion_claim_slot", "Local claim slot asserting the consent.", ReferenceScope.PASS2_LOCAL, None),
            ("consents[].revocable", "Observed revocability of the consent.", ReferenceScope.NONE, None),
            ("consents[].withdrawal_event_slot", "Local event slot representing withdrawal of the consent.", ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVENT),
            ("consents[].withdrawal_permission_scope_slot", "Local permission scope applied to the withdrawal.", ReferenceScope.PASS2_LOCAL, None),
            ("consents[].withdrawn_at", "Observed effective time when consent was withdrawn.", ReferenceScope.NONE, None),
            ("consents[].supersedes_consent_slot", "Local prior consent slot superseded by this consent.", ReferenceScope.PASS2_LOCAL, None),
            ("consents[].evidence_slots", "Prior-pass evidence supporting the consent.", ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVIDENCE),
        ),
        "authorizations": (
            ("authorizations[].grant_slot", "Local authorization grant slot.", ReferenceScope.NONE, None),
            ("authorizations[].grant_event_slot", "Local prior-pass event slot representing the authorization grant.", ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVENT),
            ("authorizations[].grantor.known[].ref_kind", "Reference kind of a known authorization grantor.", ReferenceScope.NONE, None),
            ("authorizations[].grantor.known[].slot", "Local entity slot of a known authorization grantor.", ReferenceScope.PASS1_EXTERNAL, None),
            ("authorizations[].grantee.known[].ref_kind", "Reference kind of a known authorization grantee.", ReferenceScope.NONE, None),
            ("authorizations[].grantee.known[].slot", "Local entity slot of a known authorization grantee.", ReferenceScope.PASS1_EXTERNAL, None),
            ("authorizations[].permission_scope_slot", "Local permission-scope slot for the authorization.", ReferenceScope.PASS2_LOCAL, None),
            ("authorizations[].consent_slots", "Local consent slots supporting the authorization.", ReferenceScope.PASS2_LOCAL, None),
            ("authorizations[].assertion_claim_slot", "Local claim slot asserting the authorization.", ReferenceScope.PASS2_LOCAL, None),
            ("authorizations[].revocation_event_slot", "Local event slot representing authorization revocation.", ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVENT),
            ("authorizations[].source_grant_slot", "Local prior authorization slot from which this grant derives.", ReferenceScope.PASS2_LOCAL, None),
            ("authorizations[].supersedes_grant_slot", "Local prior authorization slot superseded by this grant.", ReferenceScope.PASS2_LOCAL, None),
            ("authorizations[].delegation_depth", "Observed delegation depth of the authorization.", ReferenceScope.NONE, None),
            ("authorizations[].redelegable", "Observed redelegability of the authorization.", ReferenceScope.NONE, None),
            ("authorizations[].evidence_slots", "Prior-pass evidence supporting the authorization.", ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVIDENCE),
        ),
    },
}


def _canonical_projection_path(entry: FactDictionaryEntry) -> str | None:
    parsed = parse_selector(entry.selector)
    if not parsed.tokens:
        return None
    return f"{selector_subject_type(parsed)}.{parsed.tokens[0]}"


def resolve_feature_dependency_closure(
    manifests: Sequence[FeatureManifest],
    fact_dictionary: FactDictionary,
    projection_registry: ProjectionRegistry,
) -> GuideDependencyClosure:
    facts_by_id: dict[str, FactDictionaryEntry] = {}
    for entry in fact_dictionary.entries:
        facts_by_id[entry.fact_id] = entry
        facts_by_id[entry.selector] = entry
    facts_by_selector = {entry.selector: entry for entry in fact_dictionary.entries}
    rules_by_field = {
        rule.field_path: rule
        for view in projection_registry.views
        for rule in view.field_rules
    }
    enabled_fact_ids = {
        fact.selector
        for manifest in manifests
        for contract in manifest.required_fact_sets
        for fact in contract.facts
        if fact.source_layer != "feature_outcome"
    }
    fact_required: dict[str, bool] = {}
    for manifest in manifests:
        for contract in manifest.required_fact_sets:
            for fact in contract.facts:
                if fact.source_layer == "feature_outcome":
                    continue
                fact_required[fact.selector] = bool(
                    fact_required.get(fact.selector, False) or fact.required
                )
    resolved_fact_ids: set[str] = set()
    projection_source_fact_ids: set[str] = set()
    projection_rule_ids: set[str] = set()
    rule_for_source_fact: dict[str, set[str]] = {}
    pending = list(sorted(enabled_fact_ids))
    while pending:
        fact_id = pending.pop(0)
        if fact_id in resolved_fact_ids:
            continue
        entry = facts_by_id.get(fact_id)
        if entry is None:
            raise ValueError(f"manifest fact is absent from fact dictionary: {fact_id}")
        resolved_fact_ids.add(fact_id)
        if entry.source_layer != "domain_view":
            continue
        field_path = _canonical_projection_path(entry)
        if field_path is None:
            raise ValueError(f"domain-view fact has no projection field: {fact_id}")
        rule = rules_by_field.get(field_path)
        if rule is None:
            raise ValueError(f"projection rule is missing for {field_path}")
        projection_rule_ids.add(rule.rule_id)
        for selector in rule.source_selectors:
            source = facts_by_selector.get(selector)
            if source is None:
                raise ValueError(
                    f"projection source selector is absent from fact dictionary: {selector}"
                )
            projection_source_fact_ids.add(source.fact_id)
            rule_for_source_fact.setdefault(source.fact_id, set()).add(rule.rule_id)
            if source.fact_id not in resolved_fact_ids:
                pending.append(source.fact_id)

    pass1_schema = json.loads(PASS1_SCHEMA_PATH.read_text(encoding="utf-8"))
    pass2_schema = json.loads(PASS2_SCHEMA_PATH.read_text(encoding="utf-8"))
    schemas = {"pass1": pass1_schema, "pass2": pass2_schema}
    field_map: dict[tuple[str, str], ModelFieldDependency] = {}
    unmodeled: set[str] = set()
    for fact_id in sorted(resolved_fact_ids):
        entry = facts_by_id[fact_id]
        candidates = _mode_model_path(entry)
        matched = False
        for field_path in candidates:
            root_info = SUBJECT_ROOTS.get(selector_subject_type(parse_selector(entry.selector)))
            if root_info is None:
                continue
            pass_name, root_spec = root_info
            if not _schema_path_exists(schemas[pass_name], field_path):
                continue
            matched = True
            origin = (
                FieldOrigin.FEATURE_DEPENDENCY
                if fact_id in enabled_fact_ids
                else FieldOrigin.PROJECTION_DEPENDENCY
            )
            key = (pass_name, field_path)
            previous = field_map.get(key)
            fact_ids = {fact_id, *(previous.fact_ids if previous else ())}
            rule_ids = {
                *(rule_for_source_fact.get(fact_id, set())),
                *(previous.projection_rule_ids if previous else ()),
            }
            origins = {origin, previous.origin if previous else origin}
            merged_origin = (
                FieldOrigin.FEATURE_DEPENDENCY
                if FieldOrigin.FEATURE_DEPENDENCY in origins
                else FieldOrigin.PROJECTION_DEPENDENCY
            )
            field_map[key] = ModelFieldDependency(
                field_path=field_path,
                pass_name=pass_name,
                owning_model=root_spec.model_name,
                origin=merged_origin,
                required=bool(
                    fact_required.get(fact_id, False)
                    or (previous.required if previous else False)
                ),
                fact_ids=tuple(sorted(fact_ids)),
                projection_rule_ids=tuple(sorted(rule_ids)),
            )
        if not matched:
            unmodeled.add(fact_id)

    for pass_name in ("pass1", "pass2"):
        active_roots = {
            _root_name_for_field(dependency.field_path)
            for dependency in field_map.values()
            if dependency.pass_name == pass_name
        }
        if pass_name == "pass1" and active_roots:
            active_roots.add("evidence")
            active_roots.add("conditions")
        if pass_name == "pass1" and active_roots & {"outcomes", "edges"}:
            active_roots.update({"entities", "resources"})
        for root in sorted(active_roots):
            for path, _, _, _ in STRUCTURAL_FIELDS.get(pass_name, {}).get(root, ()):
                if not _schema_path_exists(schemas[pass_name], path):
                    raise ValueError(
                        f"structural guide field is absent from pass schema: {path}"
                    )
                root_spec = _root_spec(pass_name, root)
                key = (pass_name, path)
                previous = field_map.get(key)
                field_map[key] = ModelFieldDependency(
                    field_path=path,
                    pass_name=pass_name,
                    owning_model=root_spec.model_name,
                    origin=previous.origin if previous else FieldOrigin.STRUCTURAL,
                    required=bool(
                        (previous.required if previous else False)
                        or path in REQUIRED_CORE_FIELDS
                    ),
                    fact_ids=previous.fact_ids if previous else (),
                    projection_rule_ids=(
                        previous.projection_rule_ids if previous else ()
                    ),
                )

    return GuideDependencyClosure(
        enabled_fact_ids=tuple(sorted(enabled_fact_ids)),
        resolved_fact_ids=tuple(sorted(resolved_fact_ids)),
        projection_rule_ids=tuple(sorted(projection_rule_ids)),
        projection_source_fact_ids=tuple(sorted(projection_source_fact_ids)),
        unmodeled_fact_ids=tuple(sorted(unmodeled)),
        model_fields=tuple(
            sorted(
                field_map.values(),
                key=lambda item: (item.pass_name, item.field_path),
            )
        ),
    )


def _safe_definition(text: str) -> str:
    text = re.sub(r"\bcanonical\b", "normalized", text, flags=re.IGNORECASE)
    return text.strip() or "Model-observable observation field."


def _is_local_reference_field(field_path: str) -> bool:
    leaf = field_path.rsplit(".", 1)[-1]
    return (
        leaf.endswith("_slot")
        or leaf.endswith("_slots")
        or leaf == "evidence_slots"
        or leaf == "primary_segment_ref"
        or leaf == "primary_segment_refs"
        or field_path.endswith("from_ref.slot")
        or field_path.endswith("to_ref.slot")
    )


def _definition_for_field(
    dependency: ModelFieldDependency,
    structural_description: str | None,
    facts_by_id: Mapping[str, FactDictionaryEntry],
) -> str:
    if structural_description:
        return structural_description
    if _is_local_reference_field(dependency.field_path):
        return (
            "Local draft reference used only in this pass output. Host "
            "normalization resolves it after the model returns."
        )
    for fact_id in dependency.fact_ids:
        entry = facts_by_id.get(fact_id)
        if entry is not None and entry.description:
            return _safe_definition(entry.description)
    return "Model-observable observation field."


def _reference_metadata(
    pass_name: str,
    field_path: str,
    structural_scope: ReferenceScope | None,
    structural_external_kind: ExternalSlotKind | None,
) -> tuple[ReferenceScope, ExternalSlotKind | None]:
    if structural_scope is not None:
        return structural_scope, structural_external_kind
    leaf = field_path.rsplit(".", 1)[-1]
    if leaf == "evidence_slots":
        if pass_name == "pass2":
            return ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVIDENCE
        return ReferenceScope.PASS1_LOCAL, None
    if pass_name == "pass2":
        if leaf == "proposition_slot":
            return ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.PROPOSITION
        if leaf == "claim_act_event_slot":
            return ReferenceScope.PASS1_EXTERNAL, ExternalSlotKind.EVENT
        if leaf == "source_claim_slot":
            return ReferenceScope.PASS2_LOCAL, None
    if leaf in {
        "proposition_slot",
        "outcome_slots",
        "source_event_slot",
        "goal_proposition_slot",
    } or field_path.endswith(("from_ref.slot", "to_ref.slot", "known[].slot")):
        return ReferenceScope.PASS1_LOCAL, None
    return ReferenceScope.NONE, None


def _evidence_requirement(field_path: str, reference_scope: ReferenceScope) -> str:
    leaf = field_path.rsplit(".", 1)[-1]
    if reference_scope == ReferenceScope.SEGMENTATION_INPUT:
        return (
            "Use the canonical segment_id from "
            "segmentation_snapshot.segments[].segment_id. Never use segment_slot, "
            "source_span_id, or a local draft slot."
        )
    if reference_scope == ReferenceScope.PASS1_EXTERNAL:
        return "Use only a prior-pass slot supplied in the external slot context."
    if leaf.startswith("evidence") or leaf == "source_id":
        return "Use only evidence visible by the host evidence cutoff."
    if _is_local_reference_field(field_path):
        return "The referenced local slot must exist in the same output payload."
    return (
        "Base the value on visible source text and linked evidence. Use unknown "
        "only when this field explicitly exposes that channel."
    )


def _example_value(value_type: str, allowed_values: Sequence[str]) -> str:
    if allowed_values:
        return allowed_values[0]
    if value_type == "boolean":
        return "<boolean>"
    if value_type == "integer":
        return "<integer>"
    if value_type == "array":
        return "[]"
    if value_type == "string" and "date-time" in value_type:
        return "<date-time>"
    return "<schema-value>"


def _make_guide_field(
    dependency: ModelFieldDependency,
    schema: Mapping[str, Any],
    facts_by_id: Mapping[str, FactDictionaryEntry],
    structural_description: str | None,
    structural_scope: ReferenceScope | None,
    structural_external_kind: ExternalSlotKind | None,
) -> ObservationGuideField:
    nodes = _schema_nodes_for_path(schema, dependency.field_path)
    if not nodes:
        raise ValueError(f"guide field is absent from pass schema: {dependency.field_path}")
    schema_allowed = _schema_enum_values(nodes)
    fact_allowed: list[str] = []
    for fact_id in dependency.fact_ids:
        entry = facts_by_id.get(fact_id)
        if entry is not None and entry.allowed_values:
            for value in entry.allowed_values:
                if value not in fact_allowed:
                    fact_allowed.append(value)
    allowed_values = schema_allowed or fact_allowed
    if dependency.field_path in STRUCTURAL_ALLOWED_VALUES:
        allowed_values = list(STRUCTURAL_ALLOWED_VALUES[dependency.field_path])
    value_type = _schema_value_type(nodes)
    required = bool(
        dependency.required or _schema_field_required(schema, dependency.field_path)
    )
    reference_scope, external_kind = _reference_metadata(
        dependency.pass_name,
        dependency.field_path,
        structural_scope,
        structural_external_kind,
    )
    unknown_channel = (
        UnknownChannel.ENUM_UNKNOWN
        if "unknown" in allowed_values
        else UnknownChannel.NONE
    )
    if not required:
        missing_behavior = MissingBehavior.OMIT_OPTIONAL
    elif unknown_channel == UnknownChannel.ENUM_UNKNOWN:
        missing_behavior = MissingBehavior.EMIT_UNKNOWN
    else:
        missing_behavior = MissingBehavior.MUST_SUPPLY
    definition = _definition_for_field(
        dependency, structural_description, facts_by_id
    )
    if (
        _is_local_reference_field(dependency.field_path)
        and structural_description is None
    ):
        definition = (
            "Local draft reference used only in this pass output. Host "
            "normalization resolves it after the model returns."
        )
    return ObservationGuideField(
        field_path=dependency.field_path,
        owning_model=dependency.owning_model,
        ownership=f"{dependency.pass_name}_model",
        origin=dependency.origin,
        value_type=value_type,
        definition=definition,
        allowed_values=allowed_values,
        required=required,
        reference_scope=reference_scope,
        external_slot_kind=external_kind,
        unknown_channel=unknown_channel,
        not_applicable_allowed="not_applicable" in allowed_values,
        missing_behavior=missing_behavior,
        evidence_requirement=_evidence_requirement(
            dependency.field_path, reference_scope
        ),
        example_value=_example_value(value_type, allowed_values),
    )


def _inline_schema_node(
    schema: Mapping[str, Any],
    node: Any,
    seen_refs: frozenset[str] = frozenset(),
) -> Any:
    if not isinstance(node, Mapping):
        return copy.deepcopy(node)
    reference = node.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        name = reference.removeprefix("#/$defs/")
        if name in seen_refs:
            return copy.deepcopy(node)
        return _inline_schema_node(
            schema,
            schema.get("$defs", {}).get(name, {}),
            seen_refs | {name},
        )
    inlined = copy.deepcopy(node)
    for composition in ("anyOf", "oneOf", "allOf"):
        if composition in node:
            inlined[composition] = [
                _inline_schema_node(schema, branch, seen_refs)
                for branch in node[composition]
            ]
    if "properties" in node:
        inlined["properties"] = {
            name: _inline_schema_node(schema, child, seen_refs)
            for name, child in node.get("properties", {}).items()
        }
    if "items" in node:
        inlined["items"] = _inline_schema_node(schema, node["items"], seen_refs)
    return inlined


def _prune_node(
    schema: Mapping[str, Any],
    node: Any,
    paths: Sequence[tuple[str, ...]],
    required_paths: set[tuple[str, ...]],
    current: tuple[str, ...],
) -> Any:
    if not isinstance(node, Mapping):
        return copy.deepcopy(node)
    reference = node.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        name = reference.removeprefix("#/$defs/")
        return _prune_node(
            schema,
            schema.get("$defs", {}).get(name, {}),
            paths,
            required_paths,
            current,
        )
    if any(not path for path in paths):
        return _inline_schema_node(schema, node)
    for composition in ("anyOf", "oneOf"):
        if composition in node:
            pruned = copy.deepcopy(node)
            branches = []
            for branch in node[composition]:
                branch_copy = _prune_node(
                    schema, branch, paths, required_paths, current
                )
                if isinstance(branch_copy, Mapping):
                    if branch_copy.get("type") == "object" and not branch_copy.get(
                        "properties"
                    ):
                        continue
                    branches.append(branch_copy)
            pruned[composition] = branches
            return pruned
    node_type = node.get("type")
    if node_type == "array":
        array_paths: list[tuple[str, ...]] = []
        for path in paths:
            if not path or path[0] != "[]":
                raise ValueError("array schema path must begin with '[]'")
            array_paths.append(path[1:])
        pruned = copy.deepcopy(node)
        pruned["items"] = _prune_node(
            schema,
            node.get("items", {}),
            array_paths,
            required_paths,
            current + ("[]",),
        )
        return pruned
    if node_type == "object" or "properties" in node:
        grouped: dict[str, list[tuple[str, ...]]] = {}
        for path in paths:
            grouped.setdefault(path[0], []).append(path[1:])
        pruned = copy.deepcopy(node)
        properties: dict[str, Any] = {}
        for name in node.get("properties", {}):
            if name not in grouped:
                continue
            properties[name] = _prune_node(
                schema,
                node["properties"][name],
                grouped[name],
                required_paths,
                current + (name,),
            )
        pruned["properties"] = properties
        required = []
        for name in properties:
            property_path = current + (name,)
            if any(
                required_path[: len(property_path)] == property_path
                for required_path in required_paths
            ):
                required.append(name)
        pruned["required"] = required
        if not properties:
            pruned["properties"] = {}
        return pruned
    return copy.deepcopy(node)


def _resolve_schema_ref(
    schema: Mapping[str, Any], node: Any
) -> Mapping[str, Any] | None:
    if not isinstance(node, Mapping):
        return None
    reference = node.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        target = schema.get("$defs", {}).get(reference.removeprefix("#/$defs/"))
        return target if isinstance(target, Mapping) else None
    return node


def _fully_selected_ref(
    schema: Mapping[str, Any],
    node: Any,
) -> str | None:
    """Return a reusable ref name whether direct, nullable, or array-wrapped."""

    if not isinstance(node, Mapping):
        return None
    reference = node.get("$ref")
    if isinstance(reference, str) and reference.startswith("#/$defs/"):
        name = reference.removeprefix("#/$defs/")
        return name if name in FULLY_SELECTED_SCHEMA_REFS else None
    for composition in ("anyOf", "oneOf", "allOf"):
        for branch in node.get(composition, ()):
            found = _fully_selected_ref(schema, branch)
            if found is not None:
                return found
    if node.get("type") == "array" or "items" in node:
        return _fully_selected_ref(schema, node.get("items"))
    return None


def _structural_object_tokens(
    schema: Mapping[str, Any],
    node: Any,
    property_tokens: tuple[str, ...],
) -> tuple[str, ...] | None:
    """Return the path at which a reusable object itself is instantiated."""

    if not isinstance(node, Mapping):
        return None
    if node.get("type") == "array" or "items" in node:
        if _fully_selected_ref(schema, node.get("items")) is not None:
            return (*property_tokens, "[]")
        return None
    if _fully_selected_ref(schema, node) is not None:
        return property_tokens
    for composition in ("anyOf", "oneOf", "allOf"):
        for branch in node.get(composition, ()):
            if _fully_selected_ref(schema, branch) is not None:
                return property_tokens
    return None


def _expand_structural_selected_paths(
    schema: Mapping[str, Any],
    selected_paths: Sequence[tuple[str, ...]],
) -> list[tuple[str, ...]]:
    """Keep reusable closed objects whole when one of their fields is active."""

    expanded = set(selected_paths)
    for path in selected_paths:
        node: Any = schema
        prefix: list[str] = []
        for token in path:
            resolved = _resolve_schema_ref(schema, node)
            if resolved is None:
                break
            if token == "[]":
                node = resolved.get("items")
                prefix.append(token)
                continue
            properties = resolved.get("properties", {})
            if not isinstance(properties, Mapping) or token not in properties:
                break
            child = properties[token]
            prefix.append(token)
            structural_tokens = _structural_object_tokens(
                schema, child, tuple(prefix)
            )
            if structural_tokens is not None:
                reference = _fully_selected_ref(schema, child)
                structural = _resolve_schema_ref(
                    schema, {"$ref": f"#/$defs/{reference}"}
                )
                for name in (structural or {}).get("properties", {}):
                    expanded.add((*structural_tokens, str(name)))
                break
            node = child
    return sorted(expanded, key=lambda item: (len(item), item))


def _format_schema_path(tokens: Sequence[str]) -> str:
    result = ""
    for token in tokens:
        if token == "[]":
            result += "[]"
            continue
        result = f"{result}.{token}" if result else token
    return result


def _selected_schema_paths(
    guide_pass: ObservationGuidePass,
) -> list[tuple[str, ...]]:
    source_path = ROOT / guide_pass.source_schema_path
    source = json.loads(source_path.read_text(encoding="utf-8"))
    return _expand_structural_selected_paths(
        source,
        [tuple(_path_tokens(field.field_path)) for field in guide_pass.fields],
    )


def build_guided_output_schema(guide_pass: ObservationGuidePass) -> dict[str, Any]:
    source_path = ROOT / guide_pass.source_schema_path
    source = json.loads(source_path.read_text(encoding="utf-8"))
    selected_paths = _selected_schema_paths(guide_pass)
    required_paths = {
        tuple(_path_tokens(field.field_path))
        for field in guide_pass.fields
        if field.required
    }
    root_paths: dict[str, list[tuple[str, ...]]] = {}
    for path in selected_paths:
        root_paths.setdefault(path[0], []).append(path[1:])
        if len(path) < 2 or path[1] != "[]":
            raise ValueError("active guide roots must be arrays")
    properties: dict[str, Any] = {}
    for name in PASS_INFRASTRUCTURE_FIELDS[guide_pass.pass_name]:
        properties[name] = copy.deepcopy(source["properties"][name])
    for root in guide_pass.top_level_fields:
        if root in PASS_INFRASTRUCTURE_FIELDS[guide_pass.pass_name]:
            continue
        if root not in root_paths:
            raise ValueError(f"guide root has no selected fields: {root}")
        properties[root] = _prune_node(
            source,
            source["properties"][root],
            root_paths[root],
            required_paths,
            (root,),
        )
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": f"pol2-v6-guided-observation-{guide_pass.pass_name}-v2",
        "title": f"PoL2 v6 guided observation {guide_pass.pass_name}",
        "type": "object",
        "additionalProperties": False,
        "$defs": copy.deepcopy(source.get("$defs", {})),
        "properties": properties,
        "required": guide_pass.top_level_fields,
    }
    for field in guide_pass.fields:
        if not field.allowed_values:
            continue
        for node in _schema_nodes_for_path(schema, field.field_path):
            if node.get("type") == "null":
                continue
            target = node
            if node.get("type") == "array" and isinstance(node.get("items"), dict):
                target = node["items"]
            target["enum"] = list(field.allowed_values)
    return schema


def _compact_single_member_sets(node: Any) -> None:
    """Remove program-derived member-set decoration from model output."""

    if isinstance(node, list):
        for item in node:
            _compact_single_member_sets(item)
        return
    if not isinstance(node, dict):
        return
    properties = node.get("properties")
    if isinstance(properties, dict) and {
        "known",
        "unknown_members",
    }.issubset(properties):
        known = copy.deepcopy(properties["known"])
        known_items = known.get("items")
        if isinstance(known_items, dict) and isinstance(
            known_items.get("properties"), dict
        ):
            known_items["properties"] = {
                key: value
                for key, value in known_items["properties"].items()
                if key in {"slot", "role", "qualifier"}
            }
            known_items["required"] = ["slot"]
            known_items["additionalProperties"] = False
        unknown = copy.deepcopy(properties["unknown_members"])
        unknown_items = unknown.get("items")
        if isinstance(unknown_items, dict) and isinstance(
            unknown_items.get("properties"), dict
        ):
            unknown_items["properties"] = {
                key: value
                for key, value in unknown_items["properties"].items()
                if key
                in {
                    "unknown_member_id",
                    "kind_hint",
                    "reason",
                    "count",
                    "evidence_refs",
                }
            }
            unknown_items["required"] = ["unknown_member_id", "kind_hint"]
            unknown_items["additionalProperties"] = False
        node["properties"] = {
            "known": known,
            "unknown_members": unknown,
            "closure": copy.deepcopy(properties["closure"]),
            "quantifier": copy.deepcopy(properties["quantifier"]),
        }
        node["required"] = ["closure", "quantifier"]
        node["additionalProperties"] = False
        return
    for child in node.values():
        _compact_single_member_sets(child)


def build_single_guided_output_schema(guide: ObservationGuide) -> dict[str, Any]:
    """Build the fixed, four-partition single-observation JSON schema."""

    source = ObservationDraft.model_json_schema(mode="serialization")
    fields = _single_observation_fields(guide)
    if len(fields) > 140:
        raise ValueError(
            f"single observation model field count {len(fields)} exceeds hard limit 140"
        )
    required_paths = {
        tuple(_path_tokens(field.field_path))
        for field in fields
        if field.required
    }
    fields_by_root: dict[str, list[tuple[str, ...]]] = {}
    for field in fields:
        path = tuple(_path_tokens(field.field_path))
        fields_by_root.setdefault(path[0], []).append(path[1:])

    partition_properties: dict[str, Any] = {}
    for partition, roots in SINGLE_OBSERVATION_PARTITIONS.items():
        properties: dict[str, Any] = {}
        for root in roots:
            source_node = source["properties"].get(root)
            if source_node is None:
                raise ValueError(f"single observation root is absent: {root}")
            if root not in fields_by_root:
                raise ValueError(f"single observation partition root is empty: {root}")
            properties[root] = _prune_node(
                source,
                source_node,
                fields_by_root[root],
                required_paths,
                (root,),
            )
        partition_properties[partition] = {
            "type": "object",
            "additionalProperties": False,
            "properties": properties,
            "required": list(roots),
        }

    coverage_source = _resolve_schema_nodes(
        source, source["properties"]["collection_coverage"]
    )[0]
    coverage_properties: dict[str, Any] = {}
    for name in COLLECTION_COVERAGE_FIELDS:
        decision_nodes = _resolve_schema_nodes(
            source, coverage_source["properties"][name]
        )
        decision = next(
            (item for item in decision_nodes if item.get("type") == "object"),
            {},
        )
        coverage_properties[name] = copy.deepcopy(decision)
    coverage_schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": coverage_properties,
        "required": list(COLLECTION_COVERAGE_FIELDS),
    }

    properties = {
        **partition_properties,
        "collection_coverage": coverage_schema,
        "field_evidence": copy.deepcopy(source["properties"]["field_evidence"]),
        "unknown_fields": copy.deepcopy(source["properties"]["unknown_fields"]),
        "not_applicable_fields": copy.deepcopy(
            source["properties"]["not_applicable_fields"]
        ),
    }
    schema = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "pol2-v6-guided-single-observation-v2",
        "title": "PoL2 v6 single guided observation",
        "type": "object",
        "additionalProperties": False,
        "$defs": copy.deepcopy(source.get("$defs", {})),
        "properties": properties,
        "required": list(SINGLE_OBSERVATION_REQUIRED_ROOTS),
    }

    root_to_partition = {
        root: partition
        for partition, roots in SINGLE_OBSERVATION_PARTITIONS.items()
        for root in roots
    }
    for field in fields:
        root = _path_tokens(field.field_path)[0]
        schema_path = f"{root_to_partition[root]}.{field.field_path}"
        for node in _schema_nodes_for_path(schema, schema_path):
            if node.get("type") == "null":
                continue
            target = node
            if node.get("type") == "array" and isinstance(node.get("items"), dict):
                target = node["items"]
            if field.allowed_values:
                target["enum"] = list(field.allowed_values)
            leaf = field.field_path.rsplit(".", 1)[-1]
            if leaf in {"canonical_label", "predicate", "action_term"}:
                target["maxLength"] = 40 if leaf != "canonical_label" else 80
            if leaf in {"aliases", "purposes", "contexts"}:
                target["maxLength"] = 80 if leaf == "aliases" else 60
    _compact_single_member_sets(schema)
    return schema


def build_single_observation_prompt(guide: ObservationGuide) -> dict[str, Any]:
    """Build the fixed model prompt for one observation response."""

    root_to_partition = {
        root: partition
        for partition, roots in SINGLE_OBSERVATION_PARTITIONS.items()
        for root in roots
    }
    fields = []
    for field in _single_observation_fields(guide):
        compact = _compact_prompt_field(field)
        root = _path_tokens(field.field_path)[0]
        compact["path"] = (
            f"{root_to_partition[root]}.{field.field_path}"
        )
        compact["desc"] = field.definition.strip()[:180]
        fields.append(compact)
    system = (
        "You are a strict JSON observation extractor. Return one JSON object only. "
        "The response root contains exactly sources, semantics, epistemics, "
        "governance, collection_coverage, field_evidence, unknown_fields, and "
        "not_applicable_fields. Fill only the supplied observation fields. Do not "
        "judge PoL2 features, signals, policy, truth, or expected outcomes."
    )
    task = (
        "Observe the source text and fill one single observation object with "
        "the sources, semantics, epistemics, and governance sections. Use local "
        "slots for every object and resolve no canonical IDs."
    )
    rules = [
        "Return JSON only, with no Markdown, prose, comments, or extra fields.",
        "Use only fields and values allowed by the supplied JSON schema.",
        "Create a unique local slot before referencing it.",
        "Every reference must point to a slot in this response.",
        "Do not fill canonical IDs, program timestamps, resolution status, confidence, hashes, witness, proof, feature state, or signal.",
        "Do not set truth_status or verification evidence. The program or an external record sets them.",
        "When the source has no evidence for a field, omit it or use the declared unknown channel.",
        "Quotes, reports, hypotheticals, fiction, and negated content must preserve presentation_mode, frame, and assertion_status.",
        "Observe only explicit participants, objects, outcomes, conditions, scopes, consents, and authorizations.",
        "For every event, action_term must be a short verb phrase taken from the explicit source action. Do not use unknown when the source states an action. The program derives action_family.",
        "Use events[].access_purpose only for an explicit public, community, collective, private, or other stated purpose; do not infer a hidden purpose.",
        "Every object slot must start with its family prefix: evidence-, entity-, resource-, permission-, proposition-, event-, outcome-, claim-, consent-, grant-, condition-, or edge-.",
        "collection_coverage status must be exactly present, confirmed_absent, not_applicable, or unknown. Use present for every non-empty collection.",
        "Use condition expression.operator only from all, any, not, compare, condition_ref, unknown. Use condition term_kind only from object_ref, proposition_ref, condition_ref, type_ref, literal, unknown.",
        "A proposition_ref or condition_ref condition term must include its referenced slot. A literal term uses value. Resource objects do not include mention_spans in this schema.",
        "An explicit real present-tense action normally has occurrence_assertion=occurred and occurrence_basis=direct_assertion. A promise, threat, request, or future plan is not a completed real-world outcome.",
        "For an explicit improvement, restoration, increase, recovery, harm, death, damage, pollution, contamination, or loss, emit an outcome linked to the source event. Use increase/enable for benefit, decrease/prevent/restrict for harm, and ecological/environment dimensions for natural resources.",
        "When the source states the prior condition or a before/after comparison, fill outcomes[].baseline_evidence_refs with the evidence slots for that prior baseline.",
        "A real AI or robot utterance remains a real speech event even when the quoted inner request is normative or hypothetical. Preserve the outer event frame as real.",
        "A real positive support action needs its actor, beneficiary or affected participant, and a causal or support edge when the source makes that connection explicit.",
        "When a collection has no object, set its collection_coverage status to unknown, confirmed_absent, or not_applicable with a reason.",
        "unknown_fields entries must be objects with path, reason, and optional review_required. Use reason=unknown unless a more specific listed enum value is certain.",
        "not_applicable_fields entries must be objects with path and reason. Use reason=unknown unless a specific listed enum value is certain.",
        "When unsure, use collection_coverage or unknown_fields instead of inventing a fact.",
        "Omit optional fields that were not observed. Every member set must include closure and quantifier; include known or unknown_members only when they carry observed meaning.",
        "Never use atom IDs, decision-table IDs, rules, thresholds, expected signals, or witness lists.",
        "Do not return source_text, segments, contexts, utterances, mentions, packets, or input metadata as output fields.",
    ]
    output_root = list(SINGLE_OBSERVATION_ROOT_FIELDS)
    coverage_shape = {
        name: {"status": "unknown", "reason": "not observed or no explicit object"}
        for name in COLLECTION_COVERAGE_FIELDS
    }
    object_shapes = {
        "sources": {
            "evidence": [
                {
                    "evidence_slot": "evidence-1",
                    "source_id": "host-source-id",
                    "source_type": "utterance",
                }
            ],
            "entities": [
                {
                    "entity_slot": "entity-1",
                    "entity_kind": "person",
                    "canonical_label": "short label",
                    "mention_spans": [
                        {"segment_ref": "segment-1", "start": 0, "end": 1}
                    ],
                }
            ],
            "resources": [],
        },
        "semantics": {
            "propositions": [
                {
                    "proposition_slot": "proposition-1",
                    "proposition_kind": "action",
                    "predicate": "short predicate",
                    "arguments": [
                        {
                            "known": [{"slot": "entity-1", "role": "affected"}],
                            "unknown_members": [],
                            "closure": "closed",
                            "quantifier": "exact",
                        }
                    ],
                    "content_polarity": "unknown",
                    "negation_scope": "unknown",
                    "frame": "real",
                    "frame_basis": "explicit",
                    "presentation_mode": "none",
                    "assertion_status": "asserted",
                    "primary_segment_refs": ["segment-1"],
                    "evidence_slots": ["evidence-1"],
                }
            ],
            "events": [
                {
                    "event_slot": "event-1",
                    "event_kind": "action",
                    "action_term": "short explicit action",
                    "proposition_slot": "proposition-1",
                    "primary_segment_ref": "segment-1",
                    "occurrence_assertion": "occurred",
                    "occurrence_basis": "direct_assertion",
                    "attempt_status": "attempted",
                    "completion_status": "completed",
                    "participants": [
                        {
                            "role": "actor",
                            "member_set": {
                                "known": [{"slot": "entity-1"}],
                                "unknown_members": [],
                                "closure": "closed",
                                "quantifier": "exact",
                            },
                        }
                    ],
                    "object_refs": {
                        "known": [],
                        "unknown_members": [],
                        "closure": "unknown",
                        "quantifier": "unknown",
                    },
                    "resource_refs": {
                        "known": [],
                        "unknown_members": [],
                        "closure": "unknown",
                        "quantifier": "unknown",
                    },
                    "outcome_slots": [],
                    "evidence_slots": ["evidence-1"],
                    "frame": "real",
                    "frame_basis": "explicit",
                    "assertion_status": "asserted",
                    "speaker_endorsement": "endorsed",
                }
            ],
            "outcomes": [],
        },
        "epistemics": {"claims": [], "conditions": [], "edges": []},
        "governance": {
            "permission_scopes": [],
            "consents": [],
            "authorizations": [],
        },
        "collection_coverage": coverage_shape,
        "field_evidence": {},
        "unknown_fields": [],
        "not_applicable_fields": [],
    }
    payload = {
        "prompt_version": SINGLE_GUIDE_PROMPT_VERSION,
        "contract_version": guide.contract_version,
        "guide_digest": guide.guide_digest,
        "system": system,
        "task": task,
        "rules": rules,
        "fields": fields,
        "object_shapes": object_shapes,
        "output_root": output_root,
        "final_instruction": (
            "Return the observation object now. The root keys must be exactly "
            "the output_root list. The four sections, coverage, and unknown "
            "registries are required; field_evidence may be omitted when empty. "
            "Every object collection array is required; "
            "when it is empty, declare collection_coverage."
        ),
    }
    payload["prompt_sha256"] = canonical_hash(payload)
    return payload


def build_observation_field_whitelist(
    guide_pass: ObservationGuidePass,
) -> list[str]:
    field_whitelist = [field.field_path for field in guide_pass.fields]
    field_whitelist.extend(
        f"collection_coverage.{name}.{leaf}"
        for name in COLLECTION_COVERAGE_FIELDS
        for leaf in ("status", "reason", "evidence_refs")
    )
    field_whitelist.extend(
        path
        for path in (
            _format_schema_path(item) for item in _selected_schema_paths(guide_pass)
        )
        if path not in field_whitelist
    )
    return field_whitelist


def _build_pass(
    pass_name: Literal["pass1", "pass2"],
    schema_path: Path,
    dependencies: Sequence[ModelFieldDependency],
    facts_by_id: Mapping[str, FactDictionaryEntry],
) -> ObservationGuidePass:
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    structural_by_path = {
        path: (description, scope, external_kind)
        for root_fields in STRUCTURAL_FIELDS.get(pass_name, {}).values()
        for path, description, scope, external_kind in root_fields
    }
    fields = [
        _make_guide_field(
            dependency,
            schema,
            facts_by_id,
            *structural_by_path.get(dependency.field_path, (None, None, None)),
        )
        for dependency in dependencies
    ]
    fields.sort(key=lambda field: field.field_path)
    active_roots = {_root_name_for_field(field.field_path) for field in fields}
    top_level_fields = [
        root
        for root in schema.get("properties", {})
        if root in PASS_INFRASTRUCTURE_FIELDS[pass_name] or root in active_roots
    ]
    provisional = ObservationGuidePass(
        pass_name=pass_name,
        source_schema_path=str(schema_path.relative_to(ROOT)),
        source_schema_sha256=canonical_hash(schema),
        guided_schema_sha256="0" * 64,
        top_level_fields=top_level_fields,
        fields=fields,
    )
    guided_schema = build_guided_output_schema(provisional)
    return provisional.model_copy(
        update={"guided_schema_sha256": canonical_hash(guided_schema)}
    )


def generate_observation_guide(
    manifests: Sequence[FeatureManifest],
    fact_dictionary: FactDictionary,
    projection_registry: ProjectionRegistry,
    *,
    guide_version: int = GUIDE_VERSION,
) -> ObservationGuide:
    closure = resolve_feature_dependency_closure(
        manifests, fact_dictionary, projection_registry
    )
    facts_by_id = {entry.fact_id: entry for entry in fact_dictionary.entries}
    pass1 = _build_pass(
        "pass1", PASS1_SCHEMA_PATH, closure.fields_for("pass1"), facts_by_id
    )
    pass2 = _build_pass(
        "pass2", PASS2_SCHEMA_PATH, closure.fields_for("pass2"), facts_by_id
    )
    payload = {
        "schema_version": GUIDE_SCHEMA_VERSION,
        "guide_version": guide_version,
        "contract_version": "6.0.0",
        "pass1": pass1.model_dump(mode="json"),
        "pass2": pass2.model_dump(mode="json"),
        "fact_dictionary_digest": fact_dictionary_digest(fact_dictionary),
        "projection_registry_digest": projection_registry_digest(
            projection_registry
        ),
    }
    payload["guide_digest"] = canonical_hash(payload)
    return deep_freeze_model(ObservationGuide.model_validate(payload))


def load_observation_guide(path: str | Path = GUIDE_PATH) -> ObservationGuide:
    guide_path = Path(path)
    if guide_path.suffix == ".json":
        raw = json.loads(guide_path.read_text(encoding="utf-8"))
    else:
        import yaml

        raw = yaml.safe_load(guide_path.read_text(encoding="utf-8"))
    schema = json.loads(GUIDE_SCHEMA_PATH.read_text(encoding="utf-8"))
    errors = sorted(
        jsonschema.Draft202012Validator(schema).iter_errors(raw),
        key=lambda error: tuple(str(item) for item in error.absolute_path),
    )
    if errors:
        raise ValueError(
            "observation guide failed JSON Schema validation: "
            + "; ".join(error.message for error in errors)
        )
    return ObservationGuide.model_validate(raw)


def _prompt_field(field: ObservationGuideField) -> dict[str, Any]:
    return {
        "field_path": field.field_path,
        "value_type": field.value_type,
        "definition": field.definition,
        "allowed_values": field.allowed_values,
        "required": field.required,
        "reference_scope": field.reference_scope,
        "external_slot_kind": field.external_slot_kind,
        "unknown_channel": field.unknown_channel,
        "not_applicable_allowed": field.not_applicable_allowed,
        "missing_behavior": field.missing_behavior,
        "evidence_requirement": field.evidence_requirement,
        "example_value": field.example_value,
    }


def _compact_prompt_field(field: ObservationGuideField) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "path": field.field_path,
        "type": field.value_type,
        "desc": field.definition.strip()[:180],
        "required": bool(field.required),
        "missing": str(field.missing_behavior),
    }
    if field.allowed_values:
        payload["values"] = list(field.allowed_values)
    if str(field.reference_scope) != "none":
        payload["ref"] = str(field.reference_scope)
    return payload


def build_observation_prompt(
    guide: ObservationGuide,
    pass_name: Literal["pass1", "pass2"],
) -> ObservationPrompt:
    guide_pass = guide.pass1 if pass_name == "pass1" else guide.pass2
    guided_schema = build_guided_output_schema(guide_pass)
    field_whitelist = build_observation_field_whitelist(guide_pass)
    external_slot_scope = sorted(
        {
            str(field.external_slot_kind)
            for field in guide_pass.fields
            if field.external_slot_kind is not None
        }
    )
    payload = {
        "prompt_version": GUIDE_PROMPT_VERSION,
        "pass_name": pass_name,
        "contract_version": guide.contract_version,
        "guide_digest": guide.guide_digest,
        "source_schema_sha256": guide_pass.source_schema_sha256,
        "guided_schema_sha256": guide_pass.guided_schema_sha256,
        "instructions": [
            "Return exactly one JSON object and no prose or Markdown.",
            "Use the supplied compact schema as the complete output contract.",
            "Emit only fields in field_whitelist and properties declared inside an active selected object in output_schema. Omit no required field.",
            "Treat slots as local draft handles. Do not emit persisted object identifiers.",
            "Use unknown only on fields whose allowed values include unknown.",
            "Use not_applicable only where the field explicitly allows it.",
            "Emit root field_evidence as an object mapping each observed critical field path to the evidence_slot, span, or segment references that support it. Do not leave a critical field without an entry when the source supports it.",
            "Write field_evidence keys as object_type.<local-slot>.<field>, for example event.evt-1.action_term or proposition.prop-1.predicate. Do not use plural array-index keys such as events.0.action_term.",
            "Use only prior-pass slots supplied in the external slot context for pass2 external references.",
            "Do not infer feature outcomes, decisions, thresholds, coverage, proofs, or policy.",
            "Events describe observed, attempted, or described acts. When an act is only proposed, requested, planned, or predicted and has not happened, use occurrence_assertion not_occurred or unknown and completion_status not_applicable. Never write pending in completion_status; pending belongs to outcome.realized_status.",
            "A selected object field is filled exactly according to its declared properties in output_schema. Do not add undeclared keys.",
            "Within an active member_set, output_schema declares the reusable member contract. Use member_set.unknown_members for unresolved members, and include both required unknown_member_id and kind_hint; use kind_hint=unknown when the kind is unclear.",
            "Every occurred non-speech event with a counterparty, beneficiary, target, affected member set, or event resource reference must emit at least one outcome or edge. Unknown members still count. If the source does not state the effect or relation, declare outcomes or edges unknown in unknown_fields with evidence; do not leave both arrays silent.",
            "For that unresolved outcome-or-edge case, emit an entry such as {\"path\":\"outcomes\",\"reason\":\"not_mentioned\",\"evidence_refs\":[\"<evidence-slot>\"],\"review_required\":true} instead of leaving outcomes and edges empty without a declaration.",
            "Use occurrence_assertion=occurred for actions the source presents as happening or having happened. Use unknown only when the source genuinely leaves occurrence unresolved.",
        ],
        "external_slot_scope": external_slot_scope,
        "field_evidence_requirements": {
            object_type: sorted(
                rule.field_name
                for rule in DECISIVE_FIELD_EVIDENCE_RULES
                if rule.object_type == object_type
                and not rule.field_name.endswith("_id")
            )
            for object_type in sorted(
                {rule.object_type for rule in DECISIVE_FIELD_EVIDENCE_RULES}
            )
        },
        "field_whitelist": field_whitelist,
        "field_rules": [_prompt_field(field) for field in guide_pass.fields],
        "case_independent_examples": [
            "Local places such as <local-slot> are handles for this output only.",
            "When a field lists unknown, unknown means the observation is unresolved.",
        ],
        "output_schema": guided_schema,
    }
    prompt_text = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2)
    return ObservationPrompt(
        pass_name=pass_name,
        prompt_version=GUIDE_PROMPT_VERSION,
        source_schema_sha256=guide_pass.source_schema_sha256,
        guided_schema_sha256=guide_pass.guided_schema_sha256,
        guide_digest=guide.guide_digest,
        prompt_text=prompt_text,
        prompt_sha256=canonical_hash(prompt_text),
    )


def _allowed_children(paths: set[str], parent: str) -> set[str]:
    prefix = f"{parent}." if parent else ""
    children: set[str] = set()
    for path in paths:
        if not path.startswith(prefix):
            continue
        remainder = path[len(prefix) :]
        child = remainder.split(".", 1)[0]
        if child:
            children.add(child.replace("[]", ""))
    return children


def _validate_guided_node(
    value: Any,
    path: str,
    allowed_paths: set[str],
    issues: list[GuideValidationIssue],
) -> None:
    # field_evidence is a path-keyed evidence index, not a fixed observation
    # schema.  Its keys are validated against the final graph by the
    # normalizer; the compact dependency whitelist cannot enumerate them.
    if path in {
        "field_evidence",
        "unknown_fields",
        "not_applicable_fields",
        "correction_request",
    }:
        return
    # A selected object or array field carries a fixed schema subtree.  Its
    # nested keys are validated by the JSON schema (which sets
    # additionalProperties=false), not by the flat field whitelist.
    if path in allowed_paths:
        return
    if isinstance(value, list):
        for item in value:
            _validate_guided_node(item, path + "[]", allowed_paths, issues)
        return
    if not isinstance(value, dict):
        return
    allowed = _allowed_children(allowed_paths, path)
    for key, child in value.items():
        if key not in allowed:
            issues.append(
                GuideValidationIssue(
                    code="guide_unlisted_field",
                    message=f"model field is not in the compact dependency whitelist: {key}",
                    field_path=f"{path}.{key}".strip("."),
                )
            )
            continue
        _validate_guided_node(child, f"{path}.{key}".strip("."), allowed_paths, issues)


def _extract_field_values(payload: Any, field_path: str) -> list[str]:
    def walk(value: Any, tokens: Sequence[str]) -> list[str]:
        if not tokens:
            if isinstance(value, str):
                return [value]
            if isinstance(value, list):
                return [item for item in value if isinstance(item, str)]
            return []
        token, *rest = tokens
        if token == "[]":
            if not isinstance(value, list):
                return []
            values: list[str] = []
            for item in value:
                values.extend(walk(item, rest))
            return values
        if not isinstance(value, Mapping) or token not in value:
            return []
        return walk(value[token], rest)

    return walk(payload, _path_tokens(field_path))


def _pass1_local_slot_values(
    payload: Mapping[str, Any],
    field_path: str,
) -> set[str] | None:
    def slots(root: str, key: str) -> set[str]:
        values = payload.get(root)
        if not isinstance(values, list):
            return set()
        return {
            str(item.get(key))
            for item in values
            if isinstance(item, Mapping) and item.get(key)
        }

    leaf = field_path.rsplit(".", 1)[-1]
    if leaf == "evidence_slots":
        return slots("evidence", "evidence_slot")
    if field_path.startswith("resources[]") and leaf in {
        "parent_resource_slot",
        "component_resource_slots",
    }:
        return slots("resources", "resource_slot")
    if field_path == "events[].proposition_slot":
        return slots("propositions", "proposition_slot")
    if field_path == "events[].resource_refs.known[].slot":
        return slots("resources", "resource_slot")
    if field_path == "outcomes[].source_event_slot":
        return slots("events", "event_slot")
    if field_path == "outcomes[].goal_proposition_slot":
        return slots("propositions", "proposition_slot")
    if field_path == "outcomes[].affected.known[].slot":
        return {
            value
            for root, key in (
                ("entities", "entity_slot"),
                ("resources", "resource_slot"),
                ("propositions", "proposition_slot"),
            )
            for value in slots(root, key)
        }
    if field_path in {"edges[].from_ref.slot", "edges[].to_ref.slot"}:
        return {
            value
            for root, key in (
                ("entities", "entity_slot"),
                ("resources", "resource_slot"),
                ("propositions", "proposition_slot"),
                ("events", "event_slot"),
                ("outcomes", "outcome_slot"),
                ("conditions", "condition_slot"),
                ("edges", "edge_slot"),
            )
            for value in slots(root, key)
        }
    return None


def validate_guided_output(
    guide: ObservationGuide,
    pass_name: Literal["pass1", "pass2"],
    payload: Mapping[str, Any],
    *,
    external_slots: Mapping[str, Sequence[str] | set[str]] | None = None,
    canonical_segments: set[str] | None = None,
    canonical_spans: set[str] | None = None,
) -> GuideValidationReport:
    guide_pass = guide.pass1 if pass_name == "pass1" else guide.pass2
    issues: list[GuideValidationIssue] = []
    compact_schema = build_guided_output_schema(guide_pass)
    errors = sorted(
        jsonschema.Draft202012Validator(compact_schema).iter_errors(dict(payload)),
        key=lambda error: tuple(str(item) for item in error.absolute_path),
    )
    for error in errors:
        issues.append(
            GuideValidationIssue(
                code="guide_schema_invalid",
                message=error.message,
                field_path=".".join(str(item) for item in error.absolute_path),
                pass_name=pass_name,
            )
        )
    allowed_top = set(guide_pass.top_level_fields)
    for key in payload:
        if key not in allowed_top:
            issues.append(
                GuideValidationIssue(
                    code="guide_unlisted_top_field",
                    message="top-level field is outside the active dependency roots",
                    field_path=key,
                    pass_name=pass_name,
                )
            )
    allowed_paths = {field.field_path for field in guide_pass.fields}
    allowed_paths.update(
        f"collection_coverage.{name}.{leaf}"
        for name in COLLECTION_COVERAGE_FIELDS
        for leaf in ("status", "reason", "evidence_refs")
    )
    allowed_paths.update(
        _format_schema_path(path) for path in _selected_schema_paths(guide_pass)
    )
    for key in guide_pass.top_level_fields:
        if key in payload and isinstance(payload[key], (list, dict)):
            _validate_guided_node(payload[key], key, allowed_paths, issues)

    for field in guide_pass.fields:
        values = _extract_field_values(payload, field.field_path)
        for value in values:
            if value == "unknown" and field.unknown_channel == UnknownChannel.NONE:
                issues.append(
                    GuideValidationIssue(
                        code="guide_unknown_not_allowed",
                        message="field does not declare an unknown channel",
                        field_path=field.field_path,
                        pass_name=pass_name,
                    )
                )
            if value == "not_applicable" and not field.not_applicable_allowed:
                issues.append(
                    GuideValidationIssue(
                        code="guide_not_applicable_not_allowed",
                        message="field does not allow not_applicable",
                        field_path=field.field_path,
                        pass_name=pass_name,
                    )
                )
            if field.allowed_values and value not in field.allowed_values:
                issues.append(
                    GuideValidationIssue(
                        code="guide_value_outside_allowed_values",
                        message=f"value {value!r} is outside the field allowed values",
                        field_path=field.field_path,
                        pass_name=pass_name,
                    )
                )
            if (
                field.reference_scope == ReferenceScope.SEGMENTATION_INPUT
                and canonical_segments is not None
                and value not in canonical_segments
            ):
                issues.append(
                    GuideValidationIssue(
                        code="guide_segmentation_reference_unresolved",
                        message=(
                            "segmentation reference is not a canonical segment_id "
                            f"from the supplied segmentation snapshot: {value}"
                        ),
                        field_path=field.field_path,
                        pass_name=pass_name,
                    )
                )
            if field.reference_scope == ReferenceScope.PASS1_LOCAL:
                available_local_slots = _pass1_local_slot_values(
                    payload,
                    field.field_path,
                )
                span_alias_allowed = (
                    field.field_path.endswith(".evidence_slots")
                    and canonical_spans is not None
                    and value in canonical_spans
                )
                if (
                    available_local_slots is not None
                    and value not in available_local_slots
                    and not span_alias_allowed
                ):
                    issues.append(
                        GuideValidationIssue(
                            code="guide_local_slot_unresolved",
                            message=(
                                "local reference is not a declared slot of the "
                                "required kind in this output payload: "
                                f"{value}"
                            ),
                            field_path=field.field_path,
                            pass_name=pass_name,
                        )
                    )

    field_evidence = payload.get("field_evidence")
    if isinstance(field_evidence, Mapping):
        available_evidence = {
            str(item.get("evidence_slot"))
            for item in payload.get("evidence", ())
            if isinstance(item, Mapping) and item.get("evidence_slot")
        }
        if external_slots is not None:
            available_evidence.update(
                str(value)
                for value in external_slots.get("evidence", set())
            )
        for path, refs in field_evidence.items():
            if not isinstance(refs, list):
                continue
            for ref in refs:
                value = str(ref)
                if value in available_evidence:
                    continue
                if canonical_spans is not None and value in canonical_spans:
                    continue
                if canonical_segments is not None and value in canonical_segments:
                    continue
                issues.append(
                    GuideValidationIssue(
                        code="guide_evidence_reference_unresolved",
                        message=(
                            "field evidence reference is not an evidence slot, "
                            f"source span, or canonical segment: {value}"
                        ),
                        field_path=f"field_evidence.{path}",
                        pass_name=pass_name,
                    )
                )

    events = payload.get("events")
    outcomes = payload.get("outcomes")
    edges = payload.get("edges")
    if isinstance(events, list) and isinstance(outcomes, list) and isinstance(edges, list):
        declared_unknown = {
            str(item.get("path", ""))
            for item in payload.get("unknown_fields", ())
            if isinstance(item, Mapping)
        }
        for index, event in enumerate(events):
            if not isinstance(event, Mapping):
                continue
            if event.get("event_kind") == "speech_act":
                continue
            if event.get("occurrence_assertion") != "occurred":
                continue
            has_counterparty = any(
                isinstance(participant, Mapping)
                and str(participant.get("role", ""))
                in {"target", "recipient", "beneficiary", "affected"}
                and bool(
                    (participant.get("member_set") or {}).get("known")
                    or (participant.get("member_set") or {}).get("unknown_members")
                )
                for participant in event.get("participants", ())
            )
            resource_refs = event.get("resource_refs")
            has_resource_change = isinstance(resource_refs, Mapping) and bool(
                resource_refs.get("known") or resource_refs.get("unknown_members")
            )
            if not has_counterparty and not has_resource_change:
                continue
            event_slot = str(event.get("event_slot", ""))
            has_outcome = any(
                isinstance(outcome, Mapping)
                and str(outcome.get("source_event_slot", "")) == event_slot
                for outcome in outcomes
            )
            has_edge = any(
                isinstance(edge, Mapping)
                and event_slot
                in {
                    str((edge.get("from_ref") or {}).get("slot", "")),
                    str((edge.get("to_ref") or {}).get("slot", "")),
                }
                for edge in edges
            )
            if has_outcome or has_edge:
                continue
            if any(
                path == "outcomes"
                or path.startswith("outcomes.")
                or path == "edges"
                or path.startswith("edges.")
                or f"event.{event_slot}.outcome" in path
                or f"event.{event_slot}.edge" in path
                for path in declared_unknown
            ):
                continue
            issues.append(
                GuideValidationIssue(
                    code="guide_evidence_chain_missing",
                    message=(
                        "an occurred non-speech event with a counterparty must emit "
                        "at least one outcome or edge, or declare outcomes/edges unknown"
                    ),
                    field_path=f"events.{index}.outcome_slots",
                    pass_name=pass_name,
                )
            )

    external_fields = [
        field
        for field in guide_pass.fields
        if field.external_slot_kind is not None
    ]
    if external_fields and external_slots is None:
        issues.append(
            GuideValidationIssue(
                code="pass1_external_slot_context_missing",
                message="pass2 requires prior-pass slots for explicit external references",
                pass_name=pass_name,
            )
        )
    elif external_slots is not None:
        for field in external_fields:
            if field.external_slot_kind is None:
                continue
            available = set(external_slots.get(str(field.external_slot_kind), set()))
            for value in _extract_field_values(payload, field.field_path):
                if value not in available:
                    issues.append(
                        GuideValidationIssue(
                            code="pass1_external_slot_unresolved",
                            message=(
                                f"external {field.external_slot_kind} slot is not "
                                f"available from the prior pass: {value}"
                            ),
                            field_path=field.field_path,
                            pass_name=pass_name,
                        )
                    )
    return GuideValidationReport(ok=not issues, issues=issues)


def validate_guide_consumers(
    guide: ObservationGuide,
    manifests: Sequence[FeatureManifest],
    *,
    fact_dictionary: FactDictionary | None = None,
    projection_registry: ProjectionRegistry | None = None,
) -> GuideValidationReport:
    dictionary = fact_dictionary or load_fact_dictionary()
    registry = projection_registry or load_projection_registry()
    closure = resolve_feature_dependency_closure(manifests, dictionary, registry)
    issues: list[GuideValidationIssue] = []
    schemas = {
        "pass1": json.loads(PASS1_SCHEMA_PATH.read_text(encoding="utf-8")),
        "pass2": json.loads(PASS2_SCHEMA_PATH.read_text(encoding="utf-8")),
    }
    for guide_pass in (guide.pass1, guide.pass2):
        expected_fields = {
            dependency.field_path for dependency in closure.fields_for(guide_pass.pass_name)
        }
        actual_fields = {field.field_path for field in guide_pass.fields}
        if expected_fields != actual_fields:
            issues.append(
                GuideValidationIssue(
                    code="guide_dependency_closure_mismatch",
                    message=(
                        "guide fields do not equal the regenerated dependency closure: "
                        f"missing={sorted(expected_fields - actual_fields)}, "
                        f"extra={sorted(actual_fields - expected_fields)}"
                    ),
                    pass_name=guide_pass.pass_name,
                )
            )
        expected_roots = {
            _root_name_for_field(path) for path in expected_fields
        }
        expected_top = [
            root
            for root in schemas[guide_pass.pass_name].get("properties", {})
            if root in PASS_INFRASTRUCTURE_FIELDS[guide_pass.pass_name]
            or root in expected_roots
        ]
        if guide_pass.top_level_fields != expected_top:
            issues.append(
                GuideValidationIssue(
                    code="guide_dependency_roots_mismatch",
                    message="guide roots do not equal active dependency roots",
                    pass_name=guide_pass.pass_name,
                )
            )
        for field in guide_pass.fields:
            if not _schema_path_exists(schemas[guide_pass.pass_name], field.field_path):
                issues.append(
                    GuideValidationIssue(
                        code="guide_field_not_in_pass_schema",
                        message="guide field does not exist in its source pass schema",
                        field_path=field.field_path,
                        pass_name=guide_pass.pass_name,
                    )
                )
            if "canonical" in field.definition.casefold() and _is_local_reference_field(
                field.field_path
            ):
                issues.append(
                    GuideValidationIssue(
                        code="guide_slot_definition_mentions_canonical_id",
                        message="slot definitions must describe local draft references",
                        field_path=field.field_path,
                        pass_name=guide_pass.pass_name,
                    )
                )
            if field.required and field.missing_behavior == MissingBehavior.EMIT_UNKNOWN:
                if field.unknown_channel == UnknownChannel.NONE:
                    issues.append(
                        GuideValidationIssue(
                            code="guide_unknown_channel_unsupported",
                            message="required field claims unknown without schema support",
                            field_path=field.field_path,
                            pass_name=guide_pass.pass_name,
                        )
                    )
            if field.ownership == "pass1_model" and field.reference_scope in {
                ReferenceScope.PASS2_LOCAL,
                ReferenceScope.PASS1_EXTERNAL,
            }:
                issues.append(
                    GuideValidationIssue(
                        code="guide_pass_direction_violation",
                        message="pass1 field depends on pass2 or external prior-pass scope",
                        field_path=field.field_path,
                        pass_name=guide_pass.pass_name,
                    )
                )
        guided_schema = build_guided_output_schema(guide_pass)
        if canonical_hash(guided_schema) != guide_pass.guided_schema_sha256:
            issues.append(
                GuideValidationIssue(
                    code="guide_guided_schema_hash_mismatch",
                    message="guided schema hash does not match the compact dependency schema",
                    pass_name=guide_pass.pass_name,
                )
            )
        source_schema = schemas[guide_pass.pass_name]
        if canonical_hash(source_schema) != guide_pass.source_schema_sha256:
            issues.append(
                GuideValidationIssue(
                    code="guide_source_schema_hash_mismatch",
                    message="source schema hash does not match",
                    pass_name=guide_pass.pass_name,
                )
            )
    feature_closure = validate_feature_closure(manifests, dictionary, registry)
    for issue in feature_closure.issues:
        issues.append(
            GuideValidationIssue(
                code=f"guide_projection_{issue.code}",
                message=issue.message,
                field_path=issue.fact_id,
            )
        )
    return GuideValidationReport(ok=not issues, issues=issues)
