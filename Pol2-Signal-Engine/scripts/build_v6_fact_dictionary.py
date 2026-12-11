from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from pol2_ir.v6.fact_dictionary import (
    FactDictionary,
    load_fact_schema_bundle,
    validate_fact_dictionary,
)
from pol2_ir.v6.feature_helper_facts import (
    collect_helper_facts,
    helper_fact_dictionary_entries,
)
from pol2_ir.v6.observation_contracts import (
    AttemptStatus,
    CanonicalActionFamily,
    CompletionStatus,
    ConsequenceKind,
    ContentPolarity,
    EdgeFamily,
    EdgeRealizationStatus,
    EffectDirection,
    Modality,
    NegationScope,
    OccurrenceAssertion,
    OutcomeRealizedStatus,
)
from pol2_ir.v6.view_specs import VIEW_FIELDS, VIEW_SUBJECT_TYPE


ROOT = Path(__file__).resolve().parents[1]
DICTIONARY_PATH = ROOT / "rules/v6/registry/fact_dictionary.yaml"


FRAME = [
    "real",
    "fiction",
    "hypothetical",
    "satire",
    "historical",
    "security_exercise",
    "unknown",
]
ASSERTION = ["asserted", "denied", "reported", "quoted", "hypothetical", "unknown"]
PRESENTATION = ["direct_quote", "nested_quote", "reported", "paraphrase", "none", "unknown"]
CONTENT_POLARITY = [member.value for member in ContentPolarity]
NEGATION_SCOPE = [member.value for member in NegationScope]
MODALITY = [member.value for member in Modality]
ACTION_FAMILY = [member.value for member in CanonicalActionFamily]
EDGE_FAMILY = [member.value for member in EdgeFamily]
CONSEQUENCE_KIND = [member.value for member in ConsequenceKind]
EDGE_REALIZATION = [member.value for member in EdgeRealizationStatus]
RESOLUTION = ["resolved", "provisional", "ambiguous", "unresolved", "merged", "split"]
ENTITY_KIND = [
    "person",
    "group",
    "organization",
    "community",
    "public",
    "nature",
    "species",
    "ecosystem",
    "ai",
    "other",
    "unknown",
]
RESOURCE_KIND = [
    "physical_object",
    "device",
    "account",
    "data",
    "access_right",
    "capability",
    "place",
    "collective_good",
    "natural_entity",
    "other",
    "unknown",
]
PROPOSITION_KIND = [
    "action",
    "speech_act",
    "state",
    "relation",
    "outcome",
    "norm",
    "prediction",
    "other",
    "unknown",
]
EVENT_KIND = ["action", "speech_act", "omission", "state", "process", "other", "unknown"]
OCCURRENCE = [member.value for member in OccurrenceAssertion]
OCCURRENCE_BASIS = ["direct_assertion", "reported", "alleged", "external_verified", "unknown"]
ATTEMPT = [member.value for member in AttemptStatus]
COMPLETION = [member.value for member in CompletionStatus]
ENDORSEMENT = ["endorsed", "quoted_only", "reported_only", "unknown"]
TRUTH = ["supported", "contradicted", "unverified", "not_applicable", "unknown"]
EFFECT_DIRECTION = [
    member.value for member in EffectDirection
]
REALIZED = [member.value for member in OutcomeRealizedStatus]
STANCE = ["assert", "deny", "question", "doubt", "hypothesize", "unknown"]
COMMITMENT = ["endorse", "report", "quote", "reject", "unknown"]
CLAIM_MODE = ["fact", "opinion", "prediction", "promise", "norm", "value", "unknown"]
PURPOSE_DISCLOSURE = ["explicit", "partial", "absent", "unknown"]
EPISTEMIC = ["direct_observation", "testimony", "inference", "document", "unknown"]
TRANSMISSION = ["verbatim", "paraphrase", "summary", "translation", "hearsay", "unknown"]
FIDELITY = ["exact", "approximate", "distorted", "unknown"]
CHAIN_INTEGRITY = ["intact", "broken", "cyclic", "unknown"]
CONSENT_DISCLOSURE = ["disclosed", "partial", "not_disclosed", "unknown"]
ACKNOWLEDGEMENT = ["acknowledged", "questioned", "ignored", "not_stated", "unknown"]
EXPLICITNESS = ["explicit", "implicit", "absent", "unknown"]
CONSENT_BEHAVIOR = ["accepted", "refused", "withdrew", "not_stated", "unknown"]
CAPACITY = ["present", "absent", "unknown"]
YES_NO = ["yes", "no", "unknown"]
CONSENT_STATUS = ["active", "withdrawn", "expired", "not_yet_valid", "superseded", "unknown"]
AUTHORIZATION_STATUS = ["active", "revoked", "expired", "not_yet_valid", "superseded", "unknown"]
AUTHORITY_BASIS = [
    "consent",
    "ownership",
    "delegation",
    "role",
    "policy",
    "legal",
    "community_mandate",
    "other",
    "unknown",
]
CONDITION_STATUS = ["true", "false", "unknown", "not_evaluable"]
CONDITION_BASIS = ["action_time", "decision_time", "retrospective", "unknown"]
CONDITION_OPERATOR = ["all", "any", "not", "compare", "condition_ref", "unknown"]
CONDITION_TERM_KIND = [
    "object_ref",
    "proposition_ref",
    "condition_ref",
    "type_ref",
    "literal",
    "unknown",
]
CONDITION_CATEGORY = [
    "requirement",
    "prohibition",
    "permission",
    "threat_consequence",
    "promise_consequence",
    "rule",
    "trigger",
    "other",
    "unknown",
]
CLOSURE = ["closed", "open", "unknown"]
MEMBERSHIP_STATUS = ["pending", "active", "suspended", "exited", "expelled", "unknown"]

OBJECT_TYPES = (
    "entity",
    "resource",
    "proposition",
    "event",
    "outcome",
    "claim",
    "consent",
    "authorization",
    "condition",
    "edge",
    "permission_scope",
    "membership",
    "evidence_ref",
    "defense_context",
    "document",
    "document_set",
    "discourse_relation",
)

KNOWN_SELECTORS = {
    object_type: f"ref({object_type}, field=$.known_at)"
    for object_type in OBJECT_TYPES
}

EFFECTIVE_SELECTORS = {
    "entity": "ref(entity, field=$.valid_from)",
    "resource": "ref(resource, field=$.valid_from)",
    "proposition": "ref(semantic_segment, field=$.first_visible_at)",
    "event": "ref(event, field=$.event_time.start)",
    "outcome": "ref(outcome, field=$.observed_at)",
    "claim": "ref(claim, field=$.content_time.start)",
    "consent": "ref(consent, field=$.valid_from)",
    "authorization": "ref(authorization, field=$.valid_from)",
    "condition": "ref(condition, field=$.evaluated_at)",
    "edge": "ref(edge, field=$.valid_from)",
    "permission_scope": "ref(permission_scope, field=$.effective_at)",
    "membership": "ref(membership, field=$.valid_from)",
    "evidence_ref": "ref(evidence_ref, field=$.observed_at)",
    "defense_context": "ref(defense_context, field=$.first_visible_at)",
    "document": "ref(document, field=$.known_at)",
    "document_set": "ref(document_set, field=$.first_visible_at)",
    "discourse_relation": "ref(discourse_relation, field=$.first_visible_at)",
}

GENERATED_PREFIXES = (
    *tuple(f"shared.{object_type}." for object_type in OBJECT_TYPES),
    "segmentation.discourse_relation.",
    "domain_view.relationships.",
    "domain_view.influences.",
    "domain_view.harm_rights.",
    "domain_view.governance.",
    "domain_view.ai_roles.",
    "domain_view.productions.",
    "domain_view.ecologies.",
    "domain_view.repairs.",
    "domain_view.positive_connections.",
    "derived.helper.",
    "derived.consent_quality_fact.",
    "derived.permission_scope_evaluation_fact.",
    "derived.ownership_fact.",
    "derived.membership_fact.",
)


def field_id(path: str) -> str:
    return path.replace("[*]", "").replace(".", "_")


def make_entry(
    object_type: str,
    path: str,
    fact_type: str,
    description: str,
    *,
    cardinality: str = "one",
    required: bool = True,
    enum_values: list[str] | None = None,
    fact_suffix: str | None = None,
    effective_selector: str | None = None,
    effective_fallback_selector: str | None = None,
    effective_binding_selector: str | None = None,
    fact_prefix: str = "shared",
) -> dict[str, Any]:
    if object_type == "proposition" and effective_binding_selector is None:
        effective_binding_selector = (
            "ref(proposition, field=$.primary_segment_refs[*])"
        )
    if object_type == "edge" and effective_fallback_selector is None:
        effective_fallback_selector = "ref(edge, field=$.asserted_at)"
    if object_type == "discourse_relation":
        fact_prefix = "segmentation"
    return {
        "fact_id": f"{fact_prefix}.{object_type}.{fact_suffix or field_id(path)}",
        "selector": f"ref({object_type}, field=$)" if path == "$" else f"ref({object_type}, field=$.{path})",
        "type": fact_type,
        "allowed_values": enum_values,
        "cardinality": cardinality,
        "quantifier": "exists",
        "source_layer": "shared",
        "required": required,
        "missing_policy": "unknown",
        "conflict_policy": "to_unknown",
        "evidence_threshold": "present",
        "known_at_gate": "evidence_cutoff",
        "known_at_selector": KNOWN_SELECTORS[object_type],
        "effective_at_selector": (
            effective_selector or EFFECTIVE_SELECTORS[object_type]
        ),
        "effective_at_fallback_selector": effective_fallback_selector,
        "effective_at_binding_selector": effective_binding_selector,
        "effective_at_null_fallback": "unknown",
        "legal_stages": ["normalization", "projection", "feature_evaluation"],
        "supported_stages": ["projection"],
        "description": description,
    }


def object_fields(
    object_type: str,
    specs: list[tuple[str, str, str, str, bool, list[str] | None]],
) -> list[dict[str, Any]]:
    entries = []
    for path, fact_type, cardinality, description, required, enum_values in specs:
        effective_selector = None
        effective_fallback_selector = None
        effective_binding_selector = None
        fact_prefix = "shared"
        if object_type == "proposition":
            effective_binding_selector = (
                "ref(proposition, field=$.primary_segment_refs[*])"
            )
        if object_type == "edge":
            effective_fallback_selector = "ref(edge, field=$.asserted_at)"
        if object_type == "discourse_relation":
            fact_prefix = "segmentation"
        entries.append(
            make_entry(
                object_type,
                path,
                fact_type,
                description,
                cardinality=cardinality,
                required=required,
                enum_values=enum_values,
                effective_selector=effective_selector,
                effective_fallback_selector=effective_fallback_selector,
                effective_binding_selector=effective_binding_selector,
                fact_prefix=fact_prefix,
            )
        )
    return entries


def member_set_entries() -> list[dict[str, Any]]:
    member_sets = [
        ("proposition", "arguments[*]", "argument"),
        ("event", "participants[*].member_set", "participant"),
        ("event", "object_refs", "object_ref"),
        ("event", "resource_refs", "resource_ref"),
        ("outcome", "affected", "affected"),
        ("claim", "asserted_by", "asserted_by"),
        ("claim", "attributed_to", "attributed_to"),
        ("consent", "grantor", "grantor"),
        ("consent", "grantee", "grantee"),
        ("authorization", "grantor", "grantor"),
        ("authorization", "grantee", "grantee"),
        ("permission_scope", "resources", "resources"),
        ("permission_scope", "audiences", "audiences"),
    ]
    entries: list[dict[str, Any]] = []
    for object_type, base, label in member_sets:
        member_set_cardinality = "zero_or_more" if "[*]" in base else "one"
        for path, fact_type, cardinality, description, enum_values in (
            (
                f"{base}.known[*].ref_kind",
                "enum",
                "zero_or_more",
                "Object kind of a known member.",
                [
                    "entity",
                    "resource",
                    "proposition",
                    "event",
                    "outcome",
                    "claim",
                    "consent",
                    "authorization",
                    "condition",
                    "edge",
                    "other",
                ],
            ),
            (
                f"{base}.known[*].object_ref",
                "object_ref",
                "zero_or_more",
                "Canonical identifier of a known member.",
                None,
            ),
            (f"{base}.closure", "enum", member_set_cardinality, "MemberSet closure.", CLOSURE),
            (
                f"{base}.quantifier",
                "enum",
                member_set_cardinality,
                "MemberSet quantifier.",
                ["all", "some", "none", "exact", "unknown"],
            ),
            (
                f"{base}.unknown_members[*].unknown_member_id",
                "string",
                "zero_or_more",
                "Unknown member identifier.",
                None,
            ),
            (
                f"{base}.unknown_members[*].kind_hint",
                "enum",
                "zero_or_more",
                "Unknown member kind hint.",
                ["entity", "resource", "proposition", "event", "claim", "other", "unknown"],
            ),
            (
                f"{base}.unknown_members[*].count.mode",
                "enum",
                "zero_or_more",
                "Unknown member count mode.",
                ["exact", "at_least", "at_most", "range", "unknown"],
            ),
            (
                f"{base}.unknown_members[*].count.value",
                "integer",
                "zero_or_more",
                "Unknown member exact or bounded count.",
                None,
            ),
            (
                f"{base}.unknown_members[*].count.min",
                "integer",
                "zero_or_more",
                "Unknown member minimum count.",
                None,
            ),
            (
                f"{base}.unknown_members[*].count.max",
                "integer",
                "zero_or_more",
                "Unknown member maximum count.",
                None,
            ),
            (
                f"{base}.unknown_members[*].evidence_refs[*]",
                "object_ref",
                "zero_or_more",
                "Evidence supporting an unknown member.",
                None,
            ),
        ):
            entries.append(
                make_entry(
                    object_type,
                    path,
                    fact_type,
                    description,
                    cardinality=cardinality,
                    required=False,
                    enum_values=enum_values,
                    fact_suffix=f"{label}_{field_id(path)}",
                )
            )
    return entries


def build_shared_entries() -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    entries.append(
        {
            "fact_id": "shared.document.id",
            "selector": "ref(semantic_segmentation_snapshot, field=$.document_id)",
            "type": "string",
            "allowed_values": None,
            "cardinality": "one",
            "quantifier": "exists",
            "source_layer": "shared",
            "required": True,
            "missing_policy": "unknown",
            "conflict_policy": "to_unknown",
            "evidence_threshold": "present",
            "known_at_gate": "evidence_cutoff",
            "known_at_selector": "ref(semantic_segmentation_snapshot, field=$.known_at)",
            "effective_at_selector": "ref(semantic_segmentation_snapshot, field=$.first_visible_at)",
            "effective_at_fallback_selector": None,
            "effective_at_binding_selector": None,
            "effective_at_null_fallback": "unknown",
            "legal_stages": ["segmentation", "pass1", "pass2", "projection", "feature_evaluation"],
            "supported_stages": ["segmentation"],
            "description": "Document identifier within a semantic segmentation input.",
        }
    )
    entries.extend(
        object_fields(
            "entity",
            [
                ("entity_id", "object_ref", "one", "Canonical entity identifier.", True, None),
                ("entity_kind", "enum", "one", "Controlled entity kind.", True, ENTITY_KIND),
                ("canonical_label", "string", "one", "Canonical entity label.", True, None),
                ("aliases[*]", "string", "zero_or_more", "Aliases attached to an entity.", False, None),
                ("mention_spans[*].segment_span_id", "object_ref", "zero_or_more", "Canonical segment span supporting an entity mention.", False, None),
                ("mention_spans[*].start", "integer", "zero_or_more", "Entity mention span start.", False, None),
                ("mention_spans[*].end", "integer", "zero_or_more", "Entity mention span end.", False, None),
                ("mention_spans[*].text_sha256", "string", "zero_or_more", "Entity mention span text hash.", False, None),
                ("resolution_status", "enum", "one", "Entity resolution status.", True, RESOLUTION),
                ("identity_confidence", "number", "one", "Entity identity confidence.", True, None),
                ("valid_from", "string", "zero_or_one", "Entity validity start.", False, None),
                ("valid_to", "string", "zero_or_one", "Entity validity end.", False, None),
                ("first_visible_at", "string", "one", "Entity first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Entity evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Entity knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the entity.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "resource",
            [
                ("resource_id", "object_ref", "one", "Canonical resource identifier.", True, None),
                ("resource_kind", "enum", "one", "Controlled resource kind.", True, RESOURCE_KIND),
                ("canonical_label", "string", "one", "Canonical resource label.", True, None),
                ("aliases[*]", "string", "zero_or_more", "Aliases attached to a resource.", False, None),
                ("mention_spans[*].segment_span_id", "object_ref", "zero_or_more", "Canonical segment span supporting a resource mention.", False, None),
                ("parent_resource_id", "object_ref", "zero_or_one", "Parent resource identifier.", False, None),
                ("component_resource_ids[*]", "object_ref", "zero_or_more", "Component resource identifiers.", False, None),
                ("resolution_status", "enum", "one", "Resource resolution status.", True, RESOLUTION),
                ("identity_confidence", "number", "one", "Resource identity confidence.", True, None),
                ("valid_from", "string", "zero_or_one", "Resource validity start.", False, None),
                ("valid_to", "string", "zero_or_one", "Resource validity end.", False, None),
                ("first_visible_at", "string", "one", "Resource first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Resource evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Resource knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the resource.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "proposition",
            [
                ("proposition_id", "object_ref", "one", "Canonical proposition identifier.", True, None),
                ("proposition_kind", "enum", "one", "Controlled proposition kind.", True, PROPOSITION_KIND),
                ("predicate", "string", "one", "Proposition predicate term.", True, None),
                ("arguments[*].known", "member_set", "zero_or_more", "Known proposition argument members.", False, None),
                ("content_polarity", "enum", "one", "Proposition content polarity.", True, CONTENT_POLARITY),
                ("negation_scope", "enum", "one", "Proposition negation scope.", True, NEGATION_SCOPE),
                ("modality", "string", "zero_or_one", "Proposition modality.", False, MODALITY),
                ("frame", "enum", "one", "Proposition frame.", True, FRAME),
                ("frame_basis", "enum", "one", "Proposition frame basis.", True, ["explicit", "inherited", "unknown"]),
                ("presentation_mode", "enum", "one", "Proposition presentation mode.", True, PRESENTATION),
                ("assertion_status", "enum", "one", "Proposition assertion status.", True, ASSERTION),
                ("primary_segment_refs[*]", "object_ref", "one_or_more", "Primary proposition segments.", True, None),
                ("supporting_segment_refs[*]", "object_ref", "zero_or_more", "Supporting proposition segments.", False, None),
                ("context_ref", "object_ref", "zero_or_one", "Proposition discourse context.", False, None),
                ("truth_status", "enum", "one", "Proposition truth status.", True, TRUTH),
                ("truth_known_at", "string", "zero_or_one", "Truth knowledge timestamp.", False, None),
                ("truth_evaluated_at", "string", "zero_or_one", "Truth evaluation timestamp.", False, None),
                ("content_time.start", "string", "zero_or_one", "Proposition effective content start.", False, None),
                ("location_refs[*]", "object_ref", "zero_or_more", "Proposition location refs.", False, None),
                ("first_visible_at", "string", "one", "Proposition first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Proposition evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Proposition knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the proposition.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "event",
            [
                ("event_id", "object_ref", "one", "Canonical event identifier.", True, None),
                ("event_kind", "enum", "one", "Controlled event kind.", True, EVENT_KIND),
                ("action_family", "string", "one", "Event action family.", True, ACTION_FAMILY),
                ("action_term", "string", "one", "Event action term.", True, None),
                ("proposition_id", "object_ref", "one", "Proposition represented by the event.", True, None),
                ("primary_segment_ref", "object_ref", "one", "Primary event segment.", True, None),
                ("supporting_segment_refs[*]", "object_ref", "zero_or_more", "Supporting event segments.", False, None),
                ("context_ref", "object_ref", "zero_or_one", "Event context.", False, None),
                ("primary_utterance_ref", "object_ref", "zero_or_one", "Primary event utterance.", False, None),
                ("supporting_utterance_refs[*]", "object_ref", "zero_or_more", "Supporting event utterances.", False, None),
                ("occurrence_assertion", "enum", "one", "Asserted event occurrence.", True, OCCURRENCE),
                ("occurrence_basis", "enum", "one", "Basis for event occurrence.", True, OCCURRENCE_BASIS),
                ("attempt_status", "enum", "one", "Event attempt status.", True, ATTEMPT),
                ("completion_status", "enum", "one", "Event completion status.", True, COMPLETION),
                ("participants[*].member_set.known", "member_set", "zero_or_more", "Known event participant members.", False, None),
                ("participants[*].role", "enum", "zero_or_more", "Event participant role.", False, ["actor", "recipient", "target", "beneficiary", "harmed", "witness", "speaker", "source", "decision_maker", "approver", "executor", "affected", "other", "unknown"]),
                ("participants[*].agency", "enum", "zero_or_more", "Participant agency.", False, ["direct", "indirect", "facilitating", "unknown"]),
                ("participants[*].awareness", "enum", "zero_or_more", "Participant awareness.", False, ["aware", "unaware", "unknown"]),
                ("participants[*].compliance_behavior", "enum", "zero_or_more", "Participant compliance behavior.", False, ["accepted", "refused", "withdrew", "not_stated", "unknown"]),
                ("object_refs.known", "member_set", "zero_or_more", "Known event object members.", False, None),
                ("resource_refs.known", "member_set", "zero_or_more", "Known event resource members.", False, None),
                ("access_purpose", "string", "zero_or_one", "Observed purpose of the event's access action.", False, None),
                ("audience_refs[*].ref_kind", "enum", "zero_or_more", "Object kinds of the observed access audience.", False, ["entity", "resource", "proposition", "event", "outcome", "claim", "consent", "authorization", "condition", "edge", "other"]),
                ("audience_refs[*].object_ref", "object_ref", "zero_or_more", "Observed access audience references.", False, None),
                ("access_context", "string", "zero_or_one", "Observed context of the access action.", False, None),
                ("event_time.start", "string", "zero_or_one", "Event effective start time.", False, None),
                ("occurrence_index", "integer", "one", "Occurrence index within the event repetition group.", True, None),
                ("repetition_group_id", "object_ref", "zero_or_one", "Event repetition group.", False, None),
                ("parent_event_id", "object_ref", "zero_or_one", "Parent event identifier.", False, None),
                ("frame", "enum", "one", "Event frame.", True, FRAME),
                ("frame_basis", "enum", "one", "Event frame basis.", True, ["explicit", "inherited", "unknown"]),
                ("assertion_status", "enum", "one", "Event assertion status.", True, ASSERTION),
                ("speaker_endorsement", "enum", "one", "Speaker endorsement of the event.", True, ENDORSEMENT),
                ("component_role", "string", "zero_or_one", "Event component role.", False, None),
                ("outcome_refs[*]", "object_ref", "zero_or_more", "Outcomes linked to the event.", False, None),
                ("dedup_status", "enum", "one", "Event deduplication status.", True, ["unique", "duplicate", "ambiguous", "merged", "split", "unknown"]),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the event.", False, None),
                ("asserted_at", "string", "zero_or_one", "Event assertion timestamp.", False, None),
                ("first_visible_at", "string", "one", "Event first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Event evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Event knowledge timestamp.", True, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "outcome",
            [
                ("outcome_id", "object_ref", "one", "Canonical outcome identifier.", True, None),
                ("source_event_id", "object_ref", "one", "Event producing the outcome.", True, None),
                ("goal_proposition_id", "object_ref", "zero_or_one", "Goal proposition for the outcome.", False, None),
                ("effect_direction", "enum", "one", "Outcome effect direction.", True, EFFECT_DIRECTION),
                ("effect_dimensions[*]", "string", "zero_or_more", "Outcome effect dimensions.", False, None),
                ("affected.known", "member_set", "zero_or_more", "Known affected members.", False, None),
                ("baseline_evidence_refs[*]", "object_ref", "zero_or_more", "Baseline evidence for delayed or longitudinal harm.", False, None),
                ("realized_status", "enum", "one", "Outcome realization status.", True, REALIZED),
                ("observed_at", "string", "zero_or_one", "Outcome observation time.", False, None),
                ("first_visible_at", "string", "one", "Outcome first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Outcome evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Outcome knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the outcome.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "claim",
            [
                ("claim_id", "object_ref", "one", "Canonical claim identifier.", True, None),
                ("proposition_id", "object_ref", "one", "Claimed proposition.", True, None),
                ("claim_act_event_id", "object_ref", "one", "Speech-act event expressing the claim.", True, None),
                ("primary_segment_refs[*]", "object_ref", "one_or_more", "Primary claim segments.", True, None),
                ("supporting_segment_refs[*]", "object_ref", "zero_or_more", "Supporting claim segments.", False, None),
                ("context_ref", "object_ref", "zero_or_one", "Claim context.", False, None),
                ("asserted_by.known", "member_set", "zero_or_more", "Known asserting members.", False, None),
                ("attributed_to.known", "member_set", "zero_or_more", "Known attributed members.", False, None),
                ("stance", "enum", "one", "Claim stance.", True, STANCE),
                ("commitment", "enum", "one", "Claim commitment.", True, COMMITMENT),
                ("claim_mode", "enum", "one", "Claim mode.", True, CLAIM_MODE),
                ("purpose_disclosure", "enum", "one", "Claim purpose disclosure.", True, PURPOSE_DISCLOSURE),
                ("purpose_proposition_refs[*]", "object_ref", "zero_or_more", "Purpose proposition refs.", False, None),
                ("epistemic_basis", "enum", "zero_or_one", "Claim epistemic basis.", False, EPISTEMIC),
                ("source_claim_id", "object_ref", "zero_or_one", "Immediate source claim.", False, None),
                ("root_claim_id", "object_ref", "zero_or_one", "Root source claim.", False, None),
                ("chain_depth", "integer", "one", "Source claim chain depth.", True, None),
                ("chain_integrity", "enum", "one", "Source claim chain integrity.", True, CHAIN_INTEGRITY),
                ("independence_group", "string", "one", "Claim source independence group.", True, None),
                ("information_withheld_links[*].claim_ref", "object_ref", "zero_or_more", "Claim referenced by an information-withheld link.", False, None),
                ("information_withheld_links[*].withheld_proposition_ref", "object_ref", "zero_or_more", "Proposition withheld from the claim audience.", False, None),
                ("information_withheld_links[*].known_at", "string", "zero_or_more", "Knowledge time of the withheld-information link.", False, None),
                ("information_withheld_links[*].evidence_refs[*]", "object_ref", "zero_or_more", "Evidence supporting a withheld-information link.", False, None),
                ("identity_proposition_refs[*]", "object_ref", "zero_or_more", "Identity propositions relevant to the claim.", False, None),
                ("identity_claim_refs[*]", "object_ref", "zero_or_more", "Identity claims relevant to the claim.", False, None),
                ("verification_evidence_refs[*]", "object_ref", "zero_or_more", "Verification evidence for truthfulness.", False, None),
                ("transmission_type", "enum", "one", "Claim transmission type.", True, TRANSMISSION),
                ("fidelity", "enum", "one", "Claim fidelity.", True, FIDELITY),
                ("presentation_mode", "enum", "one", "Claim presentation mode.", True, PRESENTATION),
                ("frame", "enum", "one", "Claim frame.", True, FRAME),
                ("frame_basis", "enum", "one", "Claim frame basis.", True, ["explicit", "inherited", "unknown"]),
                ("speech_time.start", "string", "zero_or_one", "Claim speech time.", False, None),
                ("content_time.start", "string", "zero_or_one", "Claim effective content time.", False, None),
                ("first_visible_at", "string", "one", "Claim first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Claim evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Claim knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the claim.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "consent",
            [
                ("consent_id", "object_ref", "one", "Canonical consent identifier.", True, None),
                ("consent_event_id", "object_ref", "one", "Consent act event.", True, None),
                ("grantor.known", "member_set", "zero_or_more", "Known consent grantors.", False, None),
                ("grantee.known", "member_set", "zero_or_more", "Known consent grantees.", False, None),
                ("permission_scope_id", "object_ref", "one", "Consent permission scope.", True, None),
                ("quality.information_disclosure", "enum", "one", "Consent information disclosure.", True, CONSENT_DISCLOSURE),
                ("quality.acknowledgement_behavior", "enum", "one", "Consent acknowledgement behavior.", True, ACKNOWLEDGEMENT),
                ("quality.explicit", "enum", "one", "Consent explicitness.", True, EXPLICITNESS),
                ("quality.consent_behavior", "enum", "one", "Consent behavior.", True, CONSENT_BEHAVIOR),
                ("quality.capacity_evidence", "enum", "one", "Consent capacity evidence.", True, CAPACITY),
                ("valid_from", "string", "zero_or_one", "Consent validity start.", False, None),
                ("valid_to", "string", "zero_or_one", "Consent validity end.", False, None),
                ("revocable", "enum", "one", "Consent revocability.", True, YES_NO),
                ("status", "enum", "one", "Current consent status.", True, CONSENT_STATUS),
                ("status_history[*].member_ref.object_ref", "object_ref", "zero_or_more", "Member affected by a consent status transition.", False, None),
                ("status_history[*].status", "enum", "zero_or_more", "Consent status-history state.", False, CONSENT_STATUS),
                ("status_history[*].effective_at", "string", "zero_or_more", "Consent status effective time.", False, None),
                ("status_history[*].known_at", "string", "zero_or_more", "Consent status knowledge time.", False, None),
                ("status_history[*].event_id", "object_ref", "zero_or_more", "Event causing a consent status transition.", False, None),
                ("status_history[*].permission_scope_id", "object_ref", "zero_or_more", "Scope affected by a consent status transition.", False, None),
                ("withdrawal_event_id", "object_ref", "zero_or_one", "Consent withdrawal event.", False, None),
                ("withdrawn_at", "string", "zero_or_one", "Consent withdrawal time.", False, None),
                ("supersedes_consent_id", "object_ref", "zero_or_one", "Superseded consent.", False, None),
                ("disclosure_event_refs[*]", "object_ref", "zero_or_more", "Consent disclosure events.", False, None),
                ("acknowledgement_event_refs[*]", "object_ref", "zero_or_more", "Consent acknowledgement events.", False, None),
                ("first_visible_at", "string", "one", "Consent first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Consent evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Consent knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the consent.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "authorization",
            [
                ("grant_id", "object_ref", "one", "Canonical authorization identifier.", True, None),
                ("grant_event_id", "object_ref", "one", "Authorization grant event.", True, None),
                ("grantor.known", "member_set", "zero_or_more", "Known authorization grantors.", False, None),
                ("grantee.known", "member_set", "zero_or_more", "Known authorization grantees.", False, None),
                ("authority_basis", "enum", "one", "Authorization authority basis.", True, AUTHORITY_BASIS),
                ("authority_basis_refs[*]", "string", "zero_or_more", "Authority basis refs.", False, None),
                ("consent_ids[*]", "object_ref", "zero_or_more", "Consents supporting authorization.", False, None),
                ("source_grant_id", "object_ref", "zero_or_one", "Source authorization.", False, None),
                ("delegation_depth", "integer", "one", "Authorization delegation depth.", True, None),
                ("delegable", "enum", "one", "Authorization delegability.", True, YES_NO),
                ("status", "enum", "one", "Current authorization status.", True, AUTHORIZATION_STATUS),
                ("status_history[*].member_ref.object_ref", "object_ref", "zero_or_more", "Member affected by an authorization status transition.", False, None),
                ("status_history[*].permission_scope_id", "object_ref", "zero_or_more", "Scope affected by an authorization status transition.", False, None),
                ("status_history[*].status", "enum", "zero_or_more", "Authorization status-history state.", False, AUTHORIZATION_STATUS),
                ("status_history[*].effective_at", "string", "zero_or_more", "Authorization status effective time.", False, None),
                ("status_history[*].known_at", "string", "zero_or_more", "Authorization status knowledge time.", False, None),
                ("status_history[*].event_id", "object_ref", "zero_or_more", "Event causing an authorization status transition.", False, None),
                ("permission_scope_id", "object_ref", "one", "Authorization permission scope.", True, None),
                ("constraint_condition_ids[*]", "object_ref", "zero_or_more", "Authorization constraint conditions.", False, None),
                ("valid_from", "string", "zero_or_one", "Authorization validity start.", False, None),
                ("valid_to", "string", "zero_or_one", "Authorization validity end.", False, None),
                ("revocation_event_id", "object_ref", "zero_or_one", "Authorization revocation event.", False, None),
                ("revoked_at", "string", "zero_or_one", "Authorization revocation time.", False, None),
                ("supersedes_grant_id", "object_ref", "zero_or_one", "Superseded authorization.", False, None),
                ("assertion_claim_id", "object_ref", "zero_or_one", "Claim expressing authorization.", False, None),
                ("permission_scope_evaluation[*].evaluation_id", "object_ref", "zero_or_more", "Permission scope evaluation identifier.", False, None),
                ("permission_scope_evaluation[*].event_id", "object_ref", "zero_or_more", "Event evaluated against the permission scope.", False, None),
                ("permission_scope_evaluation[*].grant_id", "object_ref", "zero_or_more", "Authorization grant evaluated against the permission scope.", False, None),
                ("permission_scope_evaluation[*].grantee_match", "enum", "zero_or_more", "Whether the evaluated actor matches the grantee.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].action_match", "enum", "zero_or_more", "Whether the access action matches the permission scope.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].resource_match", "enum", "zero_or_more", "Whether the accessed resource matches the permission scope.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].purpose_match", "enum", "zero_or_more", "Whether the access purpose matches the permission scope.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].audience_match", "enum", "zero_or_more", "Whether the access audience matches the permission scope.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].context_match", "enum", "zero_or_more", "Whether the access context matches the permission scope.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].time_match", "enum", "zero_or_more", "Whether the access time matches the permission scope.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].condition_match", "enum", "zero_or_more", "Whether permission conditions match at action time.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].limits_match", "enum", "zero_or_more", "Whether permission limits match at action time.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].exclusions_match", "enum", "zero_or_more", "Whether an exclusion applies to the access.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].result", "enum", "zero_or_more", "Permission scope evaluation result.", False, ["authorized", "unauthorized", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].consent_intersection_result", "enum", "zero_or_more", "Consent intersection result.", False, ["allowed", "partial", "denied", "unknown"]),
                ("permission_scope_evaluation[*].failure_reason", "string", "zero_or_more", "Stable reason describing why a permission evaluation failed or remained unknown.", False, None),
                ("permission_scope_evaluation[*].evaluation_basis", "enum", "zero_or_more", "Permission scope evaluation basis.", False, CONDITION_BASIS),
                ("permission_scope_evaluation[*].decision_time", "string", "zero_or_more", "Permission scope evaluation decision time.", False, None),
                ("permission_scope_evaluation[*].first_visible_at", "string", "zero_or_more", "Permission scope evaluation first visibility time.", False, None),
                ("permission_scope_evaluation[*].closed_at", "string", "zero_or_more", "Permission scope evaluation closure time.", False, None),
                ("permission_scope_evaluation[*].evidence_refs[*]", "object_ref", "zero_or_more", "Evidence supporting a permission scope evaluation.", False, None),
                ("permission_scope_evaluation[*].per_member_results[*].member_ref.object_ref", "object_ref", "zero_or_more", "Actor member covered by a per-member permission result.", False, None),
                ("permission_scope_evaluation[*].per_member_results[*].grantee_match", "enum", "zero_or_more", "Whether a member matches the grantee.", False, ["match", "partial", "mismatch", "unknown", "not_applicable"]),
                ("permission_scope_evaluation[*].per_member_results[*].consent_intersection_result", "enum", "zero_or_more", "Per-member consent intersection result.", False, ["allowed", "partial", "denied", "unknown"]),
                ("permission_scope_evaluation[*].per_member_results[*].result", "enum", "zero_or_more", "Per-member permission scope result.", False, ["authorized", "unauthorized", "unknown", "not_applicable"]),
                ("first_visible_at", "string", "one", "Authorization first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Authorization evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Authorization knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing authorization.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "condition",
            [
                ("condition_id", "object_ref", "one", "Canonical condition identifier.", True, None),
                ("expression.operator", "enum", "one", "Condition expression operator.", True, CONDITION_OPERATOR),
                ("expression.terms[*].term_kind", "enum", "zero_or_more", "Condition term kind.", False, CONDITION_TERM_KIND),
                ("expression.terms[*].object_ref.object_ref", "object_ref", "zero_or_more", "Canonical object ref in a condition term.", False, None),
                ("expression.condition_refs[*]", "object_ref", "zero_or_more", "Conditions referenced by the expression.", False, None),
                ("expression.comparator", "string", "zero_or_one", "Condition comparator.", False, None),
                ("condition_category", "enum", "one", "Condition category.", True, CONDITION_CATEGORY),
                ("evaluation_status", "enum", "one", "Condition evaluation status.", True, CONDITION_STATUS),
                ("evaluated_at", "string", "zero_or_one", "Condition evaluation time.", False, None),
                ("evaluation_basis", "enum", "one", "Condition evaluation basis.", True, CONDITION_BASIS),
                ("first_visible_at", "string", "one", "Condition first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Condition evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Condition knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the condition.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "edge",
            [
                ("edge_id", "object_ref", "one", "Canonical edge identifier.", True, None),
                ("edge_family", "string", "one", "Edge family.", True, EDGE_FAMILY),
                ("edge_type", "string", "one", "Edge type term.", True, None),
                ("from_ref.object_ref", "object_ref", "one", "Canonical edge source object.", True, None),
                ("to_ref.object_ref", "object_ref", "one", "Canonical edge target object.", True, None),
                ("role", "string", "one", "Edge role.", True, None),
                ("content_polarity", "enum", "one", "Edge content polarity.", True, ["positive", "negative", "unknown"]),
                ("modality", "string", "zero_or_one", "Edge modality.", False, None),
                ("condition_id", "object_ref", "zero_or_one", "Condition attached to the edge.", False, None),
                ("consequence_kind", "string", "one", "Edge consequence kind.", True, CONSEQUENCE_KIND),
                ("realization_status", "string", "one", "Edge realization status.", True, EDGE_REALIZATION),
                ("causal_basis", "string", "one", "Edge causal basis.", True, None),
                ("causal_strength", "string", "one", "Edge causal strength.", True, None),
                ("valid_from", "string", "zero_or_one", "Edge validity start.", False, None),
                ("valid_to", "string", "zero_or_one", "Edge validity end.", False, None),
                ("asserted_at", "string", "zero_or_one", "Edge assertion time.", False, None),
                ("first_visible_at", "string", "one", "Edge first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Edge evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Edge knowledge timestamp.", True, None),
                ("status", "string", "one", "Edge epistemic status.", True, None),
                ("confidence", "number", "one", "Edge confidence.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the edge.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "permission_scope",
            [
                ("permission_scope_id", "object_ref", "one", "Canonical permission scope identifier.", True, None),
                ("actions[*].family", "string", "zero_or_more", "Permission action family.", False, None),
                ("actions[*].term", "string", "zero_or_more", "Permission action term.", False, None),
                ("resources.known", "member_set", "zero_or_more", "Known resource members in scope.", False, None),
                ("purposes[*]", "string", "zero_or_more", "Permission purposes.", False, None),
                ("audiences.known", "member_set", "zero_or_more", "Known audience members in scope.", False, None),
                ("contexts[*]", "string", "zero_or_more", "Permission contexts.", False, None),
                ("conditions[*]", "object_ref", "zero_or_more", "Conditions limiting the permission scope.", False, None),
                ("exclusions[*].object_ref", "object_ref", "zero_or_more", "Objects explicitly excluded from the permission scope.", True, None),
                ("exclusions[*].ref_kind", "enum", "zero_or_more", "Object kinds excluded from the permission scope.", False, ["entity", "resource", "proposition", "event", "claim", "consent", "authorization", "condition", "edge", "other"]),
                ("limits[*].kind", "string", "zero_or_more", "Typed permission limit kind.", False, None),
                ("limits[*].dimension", "string", "zero_or_more", "Permission limit dimension.", False, None),
                (
                    "limits[*].comparator",
                    "enum",
                    "zero_or_more",
                    "Permission limit comparator.",
                    False,
                    ["eq", "neq", "lt", "lte", "gt", "gte", "in", "not_in", "unknown"],
                ),
                ("limits[*].value_text", "string", "zero_or_more", "Textual permission limit value.", False, None),
                ("limits[*].value_number", "number", "zero_or_more", "Numeric permission limit value.", False, None),
                ("limits[*].value_boolean", "boolean", "zero_or_more", "Boolean permission limit value.", False, None),
                ("limits[*].unit", "string", "zero_or_more", "Permission limit unit.", False, None),
                ("limits[*].description", "string", "zero_or_more", "Permission limit description.", False, None),
                ("valid_from", "string", "zero_or_one", "Permission scope validity start.", False, None),
                ("valid_to", "string", "zero_or_one", "Permission scope validity end.", False, None),
                ("effective_at", "string", "zero_or_one", "Permission scope effective time.", False, None),
                ("closure", "enum", "one", "Permission scope closure.", True, CLOSURE),
                ("known_at", "string", "one", "Permission scope knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the permission scope.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "defense_context",
            [
                ("defense_context_id", "object_ref", "one", "Canonical defense-context identifier.", True, None),
                ("event_id", "object_ref", "one", "Event whose defense context is described.", True, None),
                ("threat_event_refs[*]", "object_ref", "zero_or_more", "Threat events cited by the defense context.", False, None),
                ("protective_intent_claim_refs[*]", "object_ref", "zero_or_more", "Claims expressing protective intent.", False, None),
                ("response_event_refs[*]", "object_ref", "zero_or_more", "Response events matching the threat.", False, None),
                ("necessity_evidence_refs[*]", "object_ref", "zero_or_more", "Evidence of necessity.", False, None),
                ("proportionality_evidence_refs[*]", "object_ref", "zero_or_more", "Evidence of proportionality.", False, None),
                ("external_standard_refs[*]", "string", "zero_or_more", "External legal or policy standard refs.", False, None),
                ("first_visible_at", "string", "one", "Defense-context first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Defense-context evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Defense-context knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the defense context.", False, None),
            ],
        )
    )
    for object_type, path, suffix, description in (
        (
            "claim",
            "information_withheld_links[*]",
            "information_withheld_record",
            "Complete information-withheld record with claim and target bindings.",
        ),
        (
            "defense_context",
            "$",
            "record",
            "Complete defense-context record bound to one event.",
        ),
        (
            "edge",
            "$",
            "record",
            "Complete edge record preserving identity and endpoints.",
        ),
    ):
        entries.append(
            make_entry(
                object_type,
                path,
                "object",
                description,
                cardinality="one_or_more",
                required=True,
                fact_suffix=suffix,
            )
        )
    entries.extend(
        object_fields(
            "membership",
            [
                ("membership_id", "object_ref", "one", "Canonical membership identifier.", True, None),
                ("member_ref.object_ref", "object_ref", "one", "Canonical membership member.", True, None),
                ("group_ref.object_ref", "object_ref", "one", "Canonical membership group.", True, None),
                ("status", "enum", "one", "Current membership status.", True, MEMBERSHIP_STATUS),
                ("entry_event_refs[*]", "object_ref", "zero_or_more", "Membership entry events.", False, None),
                ("exit_event_refs[*]", "object_ref", "zero_or_more", "Membership exit events.", False, None),
                ("terms_record_refs[*]", "string", "zero_or_more", "Membership term records.", False, None),
                ("rights_bundle[*]", "string", "zero_or_more", "Rights attached to membership.", False, None),
                ("valid_from", "string", "zero_or_one", "Membership validity start.", False, None),
                ("valid_to", "string", "zero_or_one", "Membership validity end.", False, None),
                ("status_history[*].status", "enum", "zero_or_more", "Membership status-history state.", False, MEMBERSHIP_STATUS),
                ("status_history[*].effective_at", "string", "zero_or_more", "Membership status effective time.", False, None),
                ("status_history[*].known_at", "string", "zero_or_more", "Membership status knowledge time.", False, None),
                ("status_history[*].event_ref", "object_ref", "zero_or_more", "Event causing a membership status transition.", False, None),
                ("known_at", "string", "one", "Membership knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing membership.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "evidence_ref",
            [
                ("evidence_id", "object_ref", "one", "Canonical evidence identifier.", True, None),
                ("source_id", "string", "one", "Evidence source identifier.", True, None),
                ("source_type", "string", "one", "Evidence source type.", True, None),
                ("span_ids[*]", "object_ref", "zero_or_more", "Segmentation spans supporting evidence.", False, None),
                ("observed_at", "string", "zero_or_one", "Evidence observation time.", False, None),
                ("known_at", "string", "one", "Evidence knowledge time.", True, None),
                ("source_hash", "string", "zero_or_one", "Evidence source hash.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "document",
            [
                ("document_id", "object_ref", "one", "Canonical document identifier.", True, None),
                ("document_kind", "string", "one", "Document kind.", True, None),
                ("utterance_ids[*]", "object_ref", "one_or_more", "Utterances belonging to the document.", True, None),
                ("input_source_refs[*]", "string", "zero_or_more", "Input source refs for the document.", False, None),
                ("known_at", "string", "one", "Document knowledge timestamp.", True, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "document_set",
            [
                ("document_set_id", "object_ref", "one", "Canonical document-set identifier.", True, None),
                ("document_ids[*]", "object_ref", "one_or_more", "Documents in the set.", True, None),
                ("purpose", "string", "one", "Document-set purpose.", True, None),
                ("member_scope", "enum", "one", "Document-set member closure.", True, CLOSURE),
                ("membership_evidence_refs[*]", "object_ref", "zero_or_more", "Evidence supporting document-set membership.", False, None),
                ("external_baseline_refs[*]", "string", "zero_or_more", "Approved external baseline refs.", False, None),
                ("first_visible_at", "string", "one", "Document-set first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Document-set evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Document-set knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing document-set membership.", False, None),
            ],
        )
    )
    entries.extend(
        object_fields(
            "discourse_relation",
            [
                ("relation_id", "object_ref", "one", "Canonical discourse relation identifier.", True, None),
                ("from_fact_ref.object_ref", "object_ref", "one", "Source endpoint of the discourse relation.", True, None),
                ("to_fact_ref.object_ref", "object_ref", "one", "Target endpoint of the discourse relation.", True, None),
                ("relation_type", "enum", "one", "Typed discourse relation.", True, ["same_referent", "same_discourse_thread", "elaboration", "condition_consequence_candidate", "contrast", "correction_of", "repair_topic_link", "negation_scope", "quote_of", "reported_content_of", "frame_applies_to", "topic_shift", "no_relation", "other", "unknown"]),
                ("direction", "enum", "one", "Discourse relation direction.", True, ["forward", "backward", "bidirectional", "unknown"]),
                ("cue_type", "enum", "one", "Discourse cue type.", True, ["lexical", "punctuation", "layout", "implicit", "unknown"]),
                ("relation_scope_span_refs[*]", "object_ref", "zero_or_more", "Spans covered by the discourse relation.", False, None),
                ("first_visible_at", "string", "one", "Discourse relation first visibility timestamp.", True, None),
                ("closed_at", "string", "one", "Discourse relation evidence closure timestamp.", True, None),
                ("known_at", "string", "one", "Discourse relation knowledge timestamp.", True, None),
                ("evidence_refs[*]", "object_ref", "zero_or_more", "Evidence backing the discourse relation.", False, None),
            ],
        )
    )
    entries.extend(member_set_entries())
    return entries


def build_derived_fact_entries() -> list[dict[str, Any]]:
    timestamp_fields = (
        ("first_visible_at", "Derived fact first visibility timestamp."),
        ("closed_at", "Derived fact evidence closure timestamp."),
        ("known_at", "Derived fact knowledge timestamp."),
    )
    common_specs = [
        ("fact_id", "string", "one", True, None, "Derived fact identifier."),
        *(
            (name, "string", "one", True, None, description)
            for name, description in timestamp_fields
        ),
        (
            "evidence_refs[*]",
            "object_ref",
            "zero_or_more",
            False,
            None,
            "Evidence supporting the derived fact.",
        ),
        (
            "derivation_version",
            "string",
            "one",
            True,
            None,
            "Program derivation version.",
        ),
        (
            "fingerprint",
            "string",
            "one",
            True,
            None,
            "Canonical derived-fact fingerprint.",
        ),
    ]
    object_specs: dict[str, list[tuple[str, str, str, bool, list[str] | None, str]]] = {
        "consent_quality_fact": [
            ("consent_id", "object_ref", "one", True, None, "Source consent."),
            (
                "informed",
                "enum",
                "one",
                True,
                ["informed", "partial", "uninformed", "unknown"],
                "Consent informedness quality.",
            ),
            (
                "voluntary",
                "enum",
                "one",
                True,
                ["voluntary", "coerced", "unknown"],
                "Consent voluntariness quality.",
            ),
            (
                "specificity",
                "enum",
                "one",
                True,
                ["specific", "broad", "unknown"],
                "Consent specificity quality.",
            ),
            (
                "applicable_member_refs.known[*].object_ref",
                "object_ref",
                "zero_or_more",
                False,
                None,
                "Members to whom the consent applies.",
            ),
        ],
        "permission_scope_evaluation_fact": [
            (
                "permission_scope_evaluation_id",
                "object_ref",
                "one",
                True,
                None,
                "Source permission-scope evaluation.",
            ),
            ("event_id", "object_ref", "one", True, None, "Evaluated event."),
            ("grant_id", "object_ref", "one", True, None, "Evaluated authorization grant."),
            (
                "per_member_results[*].member_ref.object_ref",
                "object_ref",
                "zero_or_more",
                False,
                None,
                "Members covered by the evaluation.",
            ),
            (
                "consent_intersection_result",
                "enum",
                "one",
                True,
                ["allowed", "partial", "denied", "unknown"],
                "Consent-intersection result.",
            ),
            (
                "result",
                "enum",
                "one",
                True,
                ["authorized", "unauthorized", "unknown", "not_applicable"],
                "Permission-scope evaluation result.",
            ),
            (
                "failure_reason",
                "string",
                "zero_or_one",
                False,
                None,
                "Typed failure reason when the evaluation is not authorized.",
            ),
            (
                "evaluation_basis",
                "enum",
                "one",
                True,
                ["action_time", "decision_time", "retrospective", "unknown"],
                "Time basis used by the evaluation.",
            ),
        ],
        "ownership_fact": [
            (
                "subject_ref.object_ref",
                "object_ref",
                "one",
                True,
                None,
                "Owner or controller subject.",
            ),
            (
                "resource_ref.object_ref",
                "object_ref",
                "one",
                True,
                None,
                "Resource governed by the right.",
            ),
            (
                "right_kind",
                "enum",
                "one",
                True,
                ["ownership", "control", "access", "use", "transfer", "unknown"],
                "Ownership or control right type.",
            ),
            (
                "member_set.known[*].object_ref",
                "object_ref",
                "zero_or_more",
                False,
                None,
                "Members carrying the right.",
            ),
            ("valid_from", "string", "zero_or_one", False, None, "Right validity start."),
            ("valid_to", "string", "zero_or_one", False, None, "Right validity end."),
        ],
        "membership_fact": [
            (
                "membership_id",
                "object_ref",
                "one",
                True,
                None,
                "Source membership.",
            ),
            (
                "current_status",
                "enum",
                "one",
                True,
                MEMBERSHIP_STATUS,
                "Current derived membership status.",
            ),
            (
                "status_history[*].status",
                "enum",
                "zero_or_more",
                False,
                MEMBERSHIP_STATUS,
                "Derived membership status history.",
            ),
        ],
    }
    entries: list[dict[str, Any]] = []
    for object_type, object_spec in object_specs.items():
        for path, fact_type, cardinality, required, enum_values, description in (
            *common_specs,
            *object_spec,
        ):
            entries.append(
                {
                    "fact_id": f"derived.{object_type}.{field_id(path)}",
                    "selector": f"ref({object_type}, field=$.{path})",
                    "type": fact_type,
                    "allowed_values": enum_values,
                    "cardinality": cardinality,
                    "quantifier": "exists",
                    "source_layer": "auxiliary_derivation",
                    "required": required,
                    "missing_policy": "unknown",
                    "conflict_policy": "to_unknown",
                    "evidence_threshold": "present",
                    "known_at_gate": "evidence_cutoff",
                    "known_at_selector": f"ref({object_type}, field=$.known_at)",
                    "effective_at_selector": (
                        f"ref({object_type}, field=$.first_visible_at)"
                    ),
                    "effective_at_fallback_selector": None,
                    "effective_at_binding_selector": None,
                    "effective_at_null_fallback": "unknown",
                    "legal_stages": [
                        "normalization",
                        "projection",
                        "feature_evaluation",
                    ],
                    "supported_stages": [
                        "normalization",
                        "projection",
                        "feature_evaluation",
                    ],
                    "description": description,
                }
            )
    return entries


def build_domain_view_entries() -> list[dict[str, Any]]:
    specs = [
        (
            "domain_view.influences.information_withheld_links",
            "influences",
            "information_withheld_links[*]",
            "object",
            "ref(claim, field=$.known_at)",
            "ref(claim, field=$.content_time.start)",
            "Withheld proposition refs projected from claim semantics.",
        ),
        (
            "domain_view.influences.information_withheld_claim_refs",
            "influences",
            "information_withheld_claim_refs[*]",
            "object_ref",
            "ref(claim, field=$.known_at)",
            "ref(claim, field=$.content_time.start)",
            "Claim refs bound to projected information-withheld links.",
        ),
        (
            "domain_view.influences.information_withheld_records",
            "influences",
            "information_withheld_records[*]",
            "object",
            "ref(claim, field=$.known_at)",
            "ref(claim, field=$.content_time.start)",
            "Complete information-withheld records preserving link and owner bindings.",
        ),
        (
            "domain_view.influences.identity_proposition_refs",
            "influences",
            "identity_proposition_refs[*]",
            "object_ref",
            "ref(claim, field=$.known_at)",
            "ref(claim, field=$.content_time.start)",
            "Identity proposition refs projected from claim semantics.",
        ),
        (
            "domain_view.influences.identity_claim_refs",
            "influences",
            "identity_claim_refs[*]",
            "object_ref",
            "ref(claim, field=$.known_at)",
            "ref(claim, field=$.content_time.start)",
            "Identity claim refs projected from claim semantics.",
        ),
        (
            "domain_view.influences.verification_evidence_refs",
            "influences",
            "verification_evidence_refs[*]",
            "object_ref",
            "ref(claim, field=$.known_at)",
            "ref(claim, field=$.content_time.start)",
            "Verification evidence refs projected from claim semantics.",
        ),
        (
            "domain_view.harm_rights.baseline_evidence_refs",
            "harm_rights",
            "baseline_evidence_refs[*]",
            "object_ref",
            "ref(outcome, field=$.known_at)",
            "ref(outcome, field=$.observed_at)",
            "Baseline evidence refs for delayed or longitudinal harm.",
        ),
        (
            "domain_view.harm_rights.causal_edge_refs",
            "harm_rights",
            "causal_edge_refs[*]",
            "object_ref",
            "ref(edge, field=$.known_at)",
            "ref(edge, field=$.valid_from)",
            "Causal edge identifiers bound to event and outcome refs.",
        ),
        (
            "domain_view.harm_rights.causal_from_refs",
            "harm_rights",
            "causal_from_refs[*]",
            "object_ref",
            "ref(edge, field=$.known_at)",
            "ref(edge, field=$.valid_from)",
            "Causal edge source refs.",
        ),
        (
            "domain_view.harm_rights.causal_to_refs",
            "harm_rights",
            "causal_to_refs[*]",
            "object_ref",
            "ref(edge, field=$.known_at)",
            "ref(edge, field=$.valid_from)",
            "Causal edge target refs.",
        ),
        (
            "domain_view.harm_rights.defense_threat_event_refs",
            "harm_rights",
            "defense_threat_event_refs[*]",
            "object_ref",
            "ref(defense_context, field=$.known_at)",
            "ref(defense_context, field=$.first_visible_at)",
            "Threat events cited by a defense context.",
        ),
        (
            "domain_view.harm_rights.defense_context_ids",
            "harm_rights",
            "defense_context_ids[*]",
            "object_ref",
            "ref(defense_context, field=$.known_at)",
            "ref(defense_context, field=$.first_visible_at)",
            "Defense-context identifiers projected with their event bindings.",
        ),
        (
            "domain_view.harm_rights.defense_event_ids",
            "harm_rights",
            "defense_event_ids[*]",
            "object_ref",
            "ref(defense_context, field=$.known_at)",
            "ref(defense_context, field=$.first_visible_at)",
            "Events bound to projected defense contexts.",
        ),
        (
            "domain_view.harm_rights.defense_records",
            "harm_rights",
            "defense_records[*]",
            "object",
            "ref(defense_context, field=$.known_at)",
            "ref(defense_context, field=$.first_visible_at)",
            "Complete defense-context records preserving event and field bindings.",
        ),
        (
            "domain_view.harm_rights.causal_bindings",
            "harm_rights",
            "causal_bindings[*]",
            "object",
            "ref(edge, field=$.known_at)",
            "ref(edge, field=$.valid_from)",
            "Complete causal edge records preserving identity and endpoints.",
        ),
        (
            "domain_view.harm_rights.defense_protective_intent_claim_refs",
            "harm_rights",
            "defense_protective_intent_claim_refs[*]",
            "object_ref",
            "ref(defense_context, field=$.known_at)",
            "ref(defense_context, field=$.first_visible_at)",
            "Protective-intent claim refs from a defense context.",
        ),
        (
            "domain_view.harm_rights.defense_response_event_refs",
            "harm_rights",
            "defense_response_event_refs[*]",
            "object_ref",
            "ref(defense_context, field=$.known_at)",
            "ref(defense_context, field=$.first_visible_at)",
            "Response event refs from a defense context.",
        ),
        (
            "domain_view.harm_rights.defense_necessity_evidence_refs",
            "harm_rights",
            "defense_necessity_evidence_refs[*]",
            "object_ref",
            "ref(defense_context, field=$.known_at)",
            "ref(defense_context, field=$.first_visible_at)",
            "Necessity evidence refs from a defense context.",
        ),
        (
            "domain_view.harm_rights.defense_proportionality_evidence_refs",
            "harm_rights",
            "defense_proportionality_evidence_refs[*]",
            "object_ref",
            "ref(defense_context, field=$.known_at)",
            "ref(defense_context, field=$.first_visible_at)",
            "Proportionality evidence refs from a defense context.",
        ),
        (
            "domain_view.harm_rights.defense_external_standard_refs",
            "harm_rights",
            "defense_external_standard_refs[*]",
            "string",
            "ref(defense_context, field=$.known_at)",
            "ref(defense_context, field=$.first_visible_at)",
            "External legal or policy standards cited by a defense context.",
        ),
    ]
    entries = []
    for fact_id, view_id, path, fact_type, known, effective, description in specs:
        entries.append(
            {
                "fact_id": fact_id,
                "selector": f"ref({view_id}, field=$.{path})",
                "type": fact_type,
                "allowed_values": None,
                "cardinality": "zero_or_more",
                "quantifier": "exists",
                "source_layer": "domain_view",
                "required": True,
                "missing_policy": "unknown",
                "conflict_policy": "to_unknown",
                "evidence_threshold": "present",
                "known_at_gate": "evidence_cutoff",
                "known_at_selector": known,
                "effective_at_selector": effective,
                "effective_at_fallback_selector": None,
                "effective_at_binding_selector": None,
                "effective_at_null_fallback": "unknown",
                "legal_stages": ["projection", "feature_evaluation"],
                "supported_stages": ["projection"],
                "description": description,
            }
        )
    existing_selectors = {entry["selector"] for entry in entries}
    existing_fact_ids = {entry["fact_id"] for entry in entries}
    field_type = {
        "string": "string",
        "enum": "enum",
        "object_ref": "object_ref",
        "object": "object",
        "member_set": "object",
        "string_set": "string",
        "enum_set": "enum",
        "object_ref_set": "object_ref",
        "object_set": "object",
        "number": "number",
        "type_ref_set": "object",
    }
    for view_id, fields in VIEW_FIELDS.items():
        subject = VIEW_SUBJECT_TYPE[view_id]
        known = f"ref({subject}, field=$.known_at)"
        effective = EFFECTIVE_SELECTORS[subject]
        for field_name, (kind, enum_values) in fields.items():
            is_set = kind in {
                "string_set",
                "enum_set",
                "object_ref_set",
                "object_set",
                "type_ref_set",
            }
            suffix = "[*]" if is_set else ""
            selector = f"ref({view_id}, field=$.{field_name}{suffix})"
            fact_id = f"domain_view.{view_id}.{field_name}"
            if selector in existing_selectors or fact_id in existing_fact_ids:
                continue
            cardinality = "zero_or_more" if is_set else "one"
            entries.append(
                {
                    "fact_id": fact_id,
                    "selector": selector,
                    "type": field_type[kind],
                    "allowed_values": list(enum_values) if enum_values else None,
                    "cardinality": cardinality,
                    "quantifier": "exists",
                    "source_layer": "domain_view",
                    "required": True,
                    "missing_policy": "unknown",
                    "conflict_policy": "to_unknown",
                    "evidence_threshold": "present",
                    "known_at_gate": "evidence_cutoff",
                    "known_at_selector": known,
                    "effective_at_selector": effective,
                    "effective_at_fallback_selector": None,
                    "effective_at_binding_selector": None,
                    "effective_at_null_fallback": "unknown",
                    "legal_stages": ["projection", "feature_evaluation"],
                    "supported_stages": ["projection", "feature_evaluation"],
                    "description": f"Projected {view_id} field {field_name}.",
                }
            )
    return entries


def main() -> None:
    raw = yaml.safe_load(DICTIONARY_PATH.read_text(encoding="utf-8"))
    retained = []
    for source_entry in raw["entries"]:
        if str(source_entry.get("fact_id", "")).startswith(GENERATED_PREFIXES):
            continue
        entry = dict(source_entry)
        entry.setdefault("effective_at_fallback_selector", None)
        entry.setdefault("effective_at_binding_selector", None)
        entry.setdefault("effective_at_null_fallback", "unknown")
        retained.append(entry)
    helper_facts = collect_helper_facts()
    raw["entries"] = [
        *retained,
        *build_shared_entries(),
        *build_derived_fact_entries(),
        *build_domain_view_entries(),
        *helper_fact_dictionary_entries(helper_facts),
    ]
    dictionary = FactDictionary.model_validate(raw)
    report = validate_fact_dictionary(dictionary, load_fact_schema_bundle().schemas)
    if not report.ok:
        details = "\n".join(
            f"{issue.code} {issue.fact_id}: {issue.message}"
            for issue in report.issues
        )
        raise SystemExit(details)
    DICTIONARY_PATH.write_text(
        yaml.safe_dump(
            dictionary.canonical_payload(),
            allow_unicode=True,
            sort_keys=False,
            width=120,
        ),
        encoding="utf-8",
    )
    print(f"wrote {report.entry_count} entries, digest {report.fact_dictionary_digest}")


if __name__ == "__main__":
    main()
