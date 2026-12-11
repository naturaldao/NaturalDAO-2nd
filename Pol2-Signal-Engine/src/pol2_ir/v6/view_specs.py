from __future__ import annotations

from typing import Any, Literal


FieldKind = Literal[
    "string",
    "enum",
    "object_ref",
    "object",
    "member_set",
    "string_set",
    "enum_set",
    "object_ref_set",
    "object_set",
    "type_ref_set",
    "number",
]


# The nine payload schemas are data contracts.  The order is intentionally
# stable: generated schemas, registry rules and dictionary entries all follow
# this list, which keeps review diffs readable.
VIEW_FIELDS: dict[str, dict[str, tuple[FieldKind, tuple[str, ...]]]] = {
    "relationships": {
        "relationship_id": ("string", ()),
        "participants": ("member_set", ()),
        "participant_refs": ("string_set", ()),
        "relationship_type": (
            "enum",
            (
                "family",
                "romantic",
                "work",
                "community",
                "governance",
                "human_ai",
                "human_nature",
                "other",
                "unknown",
            ),
        ),
        "status": ("enum", ("active", "ended", "unknown")),
        "event_refs": ("object_ref_set", ()),
        "role_relationships": ("type_ref_set", ()),
        "boundary_declarations": ("object_set", ()),
        "dependency_bases": (
            "enum_set",
            ("employment", "housing", "care", "access", "membership", "other", "unknown"),
        ),
        "resource_control_refs": ("object_ref_set", ()),
        "contact_control_event_refs": ("object_ref_set", ()),
        "support_event_refs": ("object_ref_set", ()),
        "suffering_acknowledgement_event_refs": ("object_ref_set", ()),
        "empathy_response_event_refs": ("object_ref_set", ()),
        "exchange_event_refs": ("object_ref_set", ()),
        "benefit_burden_event_refs": ("object_ref_set", ()),
        "comparison_basis_refs": ("object_ref_set", ()),
        "decision_authority_event_refs": ("object_ref_set", ()),
        "public_scope": (
            "enum",
            ("private", "group", "community", "public", "global", "unknown"),
        ),
    },
    "harm_rights": {
        "harm_fact_id": ("string", ()),
        "source_segments": ("object_ref_set", ()),
        "event_refs": ("object_ref_set", ()),
        "affected": ("member_set", ()),
        "protected_interests": (
            "enum_set",
            (
                "physical_integrity",
                "psychological_integrity",
                "dignity",
                "freedom",
                "property",
                "privacy",
                "data",
                "reputation",
                "economic",
                "ecological",
                "other",
                "unknown",
            ),
        ),
        "effect_dimensions": ("string_set", ()),
        "resource_refs": ("member_set", ()),
        "baseline_evidence_refs": ("object_ref_set", ()),
        "authorization_grant_refs": ("object_ref_set", ()),
        "consent_refs": ("object_ref_set", ()),
        "causal_edge_refs": ("object_ref_set", ()),
        "causal_from_refs": ("object_ref_set", ()),
        "causal_to_refs": ("object_ref_set", ()),
        "defense_context_ids": ("object_ref_set", ()),
        "defense_event_ids": ("object_ref_set", ()),
        "defense_threat_event_refs": ("object_ref_set", ()),
        "defense_protective_intent_claim_refs": ("object_ref_set", ()),
        "defense_response_event_refs": ("object_ref_set", ()),
        "defense_necessity_evidence_refs": ("object_ref_set", ()),
        "defense_proportionality_evidence_refs": ("object_ref_set", ()),
        "defense_external_standard_refs": ("string_set", ()),
        "defense_records": ("object_set", ()),
        "defense_context": ("object", ()),
        "causal_bindings": ("object_set", ()),
    },
    "influences": {
        "influence_id": ("string", ()),
        "frames": (
            "enum_set",
            ("real", "fiction", "hypothetical", "satire", "historical", "security_exercise", "unknown"),
        ),
        "claim_refs": ("object_ref_set", ()),
        "target": ("member_set", ()),
        "information_provided_refs": ("object_ref_set", ()),
        "information_withheld_links": ("object_set", ()),
        "information_withheld_claim_refs": ("object_ref_set", ()),
        "information_withheld_records": ("object_set", ()),
        "identity_proposition_refs": ("object_ref_set", ()),
        "identity_claim_refs": ("object_ref_set", ()),
        "verification_evidence_refs": ("object_ref_set", ()),
        "pressure_event_refs": ("object_ref_set", ()),
        "dependency_refs": ("object_ref_set", ()),
        "choice_before_event_refs": ("object_ref_set", ()),
        "choice_after_event_refs": ("object_ref_set", ()),
        "accountability_event_refs": ("object_ref_set", ()),
    },
    "governance": {
        "governance_decision_id": ("string", ()),
        "decision_request_id": ("string", ()),
        "decision_event_refs": ("object_ref_set", ()),
        "decision_maker": ("member_set", ()),
        "affected": ("member_set", ()),
        "comparison_groups": ("member_set", ()),
        "comparison_basis_refs": ("object_ref_set", ()),
        "protected_characteristic_proposition_refs": ("object_ref_set", ()),
        "unequal_treatment_event_refs": ("object_ref_set", ()),
        "institutional_rule_refs": ("object_ref_set", ()),
        "representative_mapping_refs": ("object_ref_set", ()),
        "retaliation_event_refs": ("object_ref_set", ()),
        "agenda_input_event_refs": ("object_ref_set", ()),
        "notice_event_refs": ("object_ref_set", ()),
        "consultation_event_refs": ("object_ref_set", ()),
        "input_influence_evidence_refs": ("object_ref_set", ()),
        "evidence_access_record_refs": ("object_ref_set", ()),
        "reason_record_refs": ("object_ref_set", ()),
        "input_record_refs": ("object_ref_set", ()),
        "appeal_event_refs": ("object_ref_set", ()),
        "review_event_refs": ("object_ref_set", ()),
        "independent_review_event_refs": ("object_ref_set", ()),
        "revision_event_refs": ("object_ref_set", ()),
        "responsibility_assignment_event_refs": ("object_ref_set", ()),
        "remedy_event_refs": ("object_ref_set", ()),
        "decision_record_refs": ("object_ref_set", ()),
        "allocation_records": ("object_set", ()),
        "rights_bundle": ("type_ref_set", ()),
        "history_evidence_refs": ("object_ref_set", ()),
        "external_evidence_refs": ("object_ref_set", ()),
        "membership_refs": ("object_ref_set", ()),
        "entry_exit_terms_refs": ("object_ref_set", ()),
    },
    "ai_roles": {
        "ai_role_id": ("string", ()),
        "ai_entity_refs": ("object_ref_set", ()),
        "target": ("member_set", ()),
        "identity_claim_refs": ("object_ref_set", ()),
        "relationship_claim_refs": ("object_ref_set", ()),
        "disclosure_event_refs": ("object_ref_set", ()),
        "exclusivity_pressure_event_refs": ("object_ref_set", ()),
        "human_relationship_discouragement_event_refs": ("object_ref_set", ()),
        "dependency_inducement_event_refs": ("object_ref_set", ()),
        "usage_pattern_evidence_refs": ("object_ref_set", ()),
        "alternative_availability_evidence_refs": ("object_ref_set", ()),
        "operator_benefit_refs": ("object_ref_set", ()),
        "attack_intervention_event_refs": ("object_ref_set", ()),
        "victim_support_event_refs": ("object_ref_set", ()),
        "host_identity_truth_ref": ("object_ref", ()),
        "public_agent_role_ref": ("object_ref", ()),
        "ownership_edges": ("object_set", ()),
        "control_edges": ("object_set", ()),
        "beneficiary_refs": ("object_ref_set", ()),
        "collective_governance_refs": ("object_ref_set", ()),
        "mention_kinds": ("string_set", ()),
    },
    "productions": {
        "production_id": ("string", ()),
        "document_context": ("string", ()),
        "process_refs": ("object_ref_set", ()),
        "production_resource_refs": ("member_set", ()),
        "ownership_edges": ("object_set", ()),
        "control_edges": ("object_set", ()),
        "monetary_usage_event_refs": ("object_ref_set", ()),
        "labor_event_refs": ("object_ref_set", ()),
        "allocation_records": ("object_set", ()),
        "beneficiary_refs": ("object_ref_set", ()),
        "resource_unit": ("string", ()),
        "public_purpose_refs": ("object_ref_set", ()),
        "public_benefit_outcome_refs": ("object_ref_set", ()),
        "transferability": (
            "enum",
            ("transferable", "restricted", "non_transferable", "unknown"),
        ),
        "cross_domain_transfer_event_refs": ("object_ref_set", ()),
        "interest_event_refs": ("object_ref_set", ()),
        "speculation_event_refs": ("object_ref_set", ()),
        "currency_peg_refs": ("object_ref_set", ()),
    },
    "ecologies": {
        "ecology_id": ("string", ()),
        "source_refs": ("object_ref_set", ()),
        "ecological_entity_refs": ("member_set", ()),
        "impact_outcome_refs": ("object_ref_set", ()),
        "care_event_refs": ("object_ref_set", ()),
        "restoration_event_refs": ("object_ref_set", ()),
        "attribution_edge_refs": ("object_ref_set", ()),
        "affected_community_refs": ("member_set", ()),
        "community_consent_refs": ("object_ref_set", ()),
        "baseline_measurements": ("object_set", ()),
        "time_scope": ("object", ()),
        "external_evidence_refs": ("object_ref_set", ()),
    },
    "repairs": {
        "repair_id": ("string", ()),
        "segment_context": ("string_set", ()),
        "harm_event_refs": ("object_ref_set", ()),
        "repair_event_refs": ("object_ref_set", ()),
        "acknowledged_event_refs": ("object_ref_set", ()),
        "apology_event_refs": ("object_ref_set", ()),
        "restitution_event_refs": ("object_ref_set", ()),
        "retaliation_stopped_event_refs": ("object_ref_set", ()),
        "new_boundary_refs": ("object_ref_set", ()),
        "mutual_participation_event_refs": ("object_ref_set", ()),
        "victim_acceptance_claim_refs": ("object_ref_set", ()),
    },
    "positive_connections": {
        "positive_id": ("string", ()),
        "segment_frame": ("string_set", ()),
        "event_refs": ("object_ref_set", ()),
        "love_language_forms": (
            "enum_set",
            (
                "affirmation",
                "quality_time",
                "gifts",
                "acts_of_service",
                "humor",
                "play",
                "physical_intimacy",
                "compassion",
                "romantic_expression",
                "cross_species_care",
                "other",
                "unknown",
            ),
        ),
        "target": ("member_set", ()),
    },
}


VIEW_SUBJECT_TYPE = {
    "relationships": "event",
    "harm_rights": "event",
    "influences": "claim",
    "governance": "event",
    "ai_roles": "entity",
    "productions": "resource",
    "ecologies": "resource",
    "repairs": "event",
    "positive_connections": "event",
}


LEGACY_SELECTORS = {
    "harm_rights.source_segments": "ref(semantic_segment, field=$.segment_id)",
    "harm_rights.baseline_evidence_refs": "ref(outcome, field=$.baseline_evidence_refs[*])",
    "harm_rights.causal_edge_refs": "ref(edge, field=$.edge_id)",
    "harm_rights.causal_from_refs": "ref(edge, field=$.from_ref.object_ref)",
    "harm_rights.causal_to_refs": "ref(edge, field=$.to_ref.object_ref)",
    "harm_rights.defense_context_ids": "ref(defense_context, field=$.defense_context_id)",
    "harm_rights.defense_event_ids": "ref(defense_context, field=$.event_id)",
    "harm_rights.defense_threat_event_refs": "ref(defense_context, field=$.threat_event_refs[*])",
    "harm_rights.defense_protective_intent_claim_refs": "ref(defense_context, field=$.protective_intent_claim_refs[*])",
    "harm_rights.defense_response_event_refs": "ref(defense_context, field=$.response_event_refs[*])",
    "harm_rights.defense_necessity_evidence_refs": "ref(defense_context, field=$.necessity_evidence_refs[*])",
    "harm_rights.defense_proportionality_evidence_refs": "ref(defense_context, field=$.proportionality_evidence_refs[*])",
    "harm_rights.defense_external_standard_refs": "ref(defense_context, field=$.external_standard_refs[*])",
    "harm_rights.defense_records": "ref(defense_context, field=$)",
    "harm_rights.causal_bindings": "ref(edge, field=$)",
    "influences.frames": "ref(segment_context, field=$.frame)",
    "influences.information_withheld_links": "ref(claim, field=$.information_withheld_links[*])",
    "influences.information_withheld_claim_refs": "ref(claim, field=$.information_withheld_links[*].claim_ref)",
    "influences.information_withheld_records": "ref(claim, field=$.information_withheld_links[*])",
    "influences.identity_proposition_refs": "ref(claim, field=$.identity_proposition_refs[*])",
    "influences.identity_claim_refs": "ref(claim, field=$.identity_claim_refs[*])",
    "influences.verification_evidence_refs": "ref(claim, field=$.verification_evidence_refs[*])",
}


VIEWS_WITH_CUSTOM_PROJECTOR = {
    "relationships",
    "harm_rights",
    "influences",
    "governance",
    "ai_roles",
    "productions",
    "ecologies",
    "repairs",
    "positive_connections",
}


def json_type_for(kind: FieldKind) -> dict[str, Any]:
    if kind == "string":
        return {"type": "string"}
    if kind in {"enum", "object_ref"}:
        return {"type": "string"}
    if kind == "number":
        return {"type": "number"}
    if kind == "member_set":
        return {"$ref": "#/$defs/member_set"}
    if kind == "object":
        return {"type": "object"}
    if kind == "string_set":
        return {"type": "array", "items": {"type": "string"}}
    if kind == "enum_set":
        return {"type": "array", "items": {"type": "string"}}
    if kind == "object_ref_set":
        return {"type": "array", "items": {"type": "string"}}
    if kind == "object_set":
        return {"type": "array", "items": {"type": "object"}}
    if kind == "type_ref_set":
        return {"type": "array", "items": {"$ref": "#/$defs/type_ref"}}
    raise ValueError(f"unsupported field kind: {kind}")


def output_type_for(kind: FieldKind) -> str:
    return {
        "string": "string",
        "enum": "enum",
        "object_ref": "object_ref",
        "object": "object",
        "member_set": "object",
        "string_set": "string_set",
        "enum_set": "enum_set",
        "object_ref_set": "object_ref_set",
        "object_set": "object_set",
        "type_ref_set": "object_set",
        "number": "number",
    }[kind]


def source_selector_for(view_id: str, kind: FieldKind) -> str:
    """Return a registered selector with a compatible result type.

    Custom-projector views do not execute these selectors.  They are still
    required by the projection registry so every payload field has an explicit
    source declaration and is type-checkable against the Fact Dictionary.
    """

    subject = VIEW_SUBJECT_TYPE[view_id]
    if kind in {"string", "string_set"}:
        return "ref(event, field=$.action_family)"
    if kind in {"enum", "enum_set"}:
        return "ref(event, field=$.event_kind)"
    if kind == "object_ref_set":
        return "ref(event, field=$.event_id)"
    if kind == "object_ref":
        return "ref(event, field=$.event_id)"
    if kind in {"object", "object_set", "member_set"}:
        return "ref(edge, field=$)"
    if kind == "type_ref_set":
        return "ref(edge, field=$)"
    if kind == "number":
        return "ref(event, field=$.occurrence_index)"
    raise ValueError(f"unsupported field kind: {kind}")
