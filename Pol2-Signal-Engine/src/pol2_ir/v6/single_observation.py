"""Single-call observation draft and compatibility adapter."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import Field, field_validator

from .contracts import V6Model
from .observation_contracts import (
    CollectionCoverageMap,
    DraftAuthorization,
    DraftClaim,
    DraftCondition,
    DraftConsent,
    DraftEdge,
    DraftEntity,
    DraftEvent,
    DraftEvidence,
    DraftOutcome,
    DraftPermissionScope,
    DraftProposition,
    DraftResource,
    ObservationNormalizationContext,
    ObservationPass1Draft,
    ObservationPass2Draft,
    ObservationSnapshot,
    SemanticSegmentationSnapshot,
)
from .observation_normalizer import normalize_observation
from .observation_review import CorrectionRequest, NotApplicableField, UnknownField


PASS1_ROOTS = {
    "evidence",
    "entity",
    "resource",
    "proposition",
    "event",
    "outcome",
    "condition",
    "edge",
    "segment",
    "context",
    "utterance",
}
PASS2_ROOTS = {
    "permission_scope",
    "membership",
    "claim",
    "consent",
    "authorization",
}


class ObservationDraft(V6Model):
    """One model response containing all six observation object families."""

    contract_version: str
    case_id: str
    document_id: str
    decision_request_id: str
    evidence: list[DraftEvidence]
    entities: list[DraftEntity]
    resources: list[DraftResource]
    permission_scopes: list[DraftPermissionScope]
    propositions: list[DraftProposition]
    events: list[DraftEvent]
    outcomes: list[DraftOutcome]
    claims: list[DraftClaim]
    consents: list[DraftConsent]
    authorizations: list[DraftAuthorization]
    conditions: list[DraftCondition]
    edges: list[DraftEdge]
    collection_coverage: CollectionCoverageMap = Field(
        default_factory=CollectionCoverageMap
    )
    field_evidence: dict[str, list[str]] = Field(default_factory=dict)
    unknown_fields: list[UnknownField] = Field(default_factory=list)
    not_applicable_fields: list[NotApplicableField] = Field(default_factory=list)
    correction_request: CorrectionRequest | None = None

    @field_validator("unknown_fields", mode="before")
    @classmethod
    def _coerce_unknown_fields(cls, value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        return [
            UnknownField(path=item, reason="unknown", review_required=True)
            if isinstance(item, str)
            else item
            for item in value
        ]

    @field_validator("not_applicable_fields", mode="before")
    @classmethod
    def _coerce_not_applicable_fields(cls, value: Any) -> Any:
        if value is None:
            return []
        if not isinstance(value, list):
            return value
        return [
            NotApplicableField(path=item, reason="unknown")
            if isinstance(item, str)
            else item
            for item in value
        ]


def split_observation_draft(
    draft: ObservationDraft,
) -> tuple[ObservationPass1Draft, ObservationPass2Draft]:
    """Split one observation draft into the legacy pass1/pass2 shape."""

    pass1_field_evidence = {
        path: refs
        for path, refs in draft.field_evidence.items()
        if path.split(".", 1)[0] in PASS1_ROOTS
    }
    pass2_field_evidence = {
        path: refs
        for path, refs in draft.field_evidence.items()
        if path.split(".", 1)[0] in PASS2_ROOTS
    }
    pass1_unknown = [
        item
        for item in draft.unknown_fields
        if item.path.split(".", 1)[0] in PASS1_ROOTS
        or item.path.startswith("collection_coverage.")
    ]
    pass2_unknown = [
        item
        for item in draft.unknown_fields
        if item.path.split(".", 1)[0] in PASS2_ROOTS
        or item.path.startswith("collection_coverage.")
    ]
    pass1_not_applicable = [
        item
        for item in draft.not_applicable_fields
        if item.path.split(".", 1)[0] in PASS1_ROOTS
        or item.path.startswith("collection_coverage.")
    ]
    pass2_not_applicable = [
        item
        for item in draft.not_applicable_fields
        if item.path.split(".", 1)[0] in PASS2_ROOTS
        or item.path.startswith("collection_coverage.")
    ]
    pass1_coverage = CollectionCoverageMap(
        entities=draft.collection_coverage.entities,
        resources=draft.collection_coverage.resources,
        propositions=draft.collection_coverage.propositions,
        events=draft.collection_coverage.events,
        outcomes=draft.collection_coverage.outcomes,
        conditions=draft.collection_coverage.conditions,
        edges=draft.collection_coverage.edges,
    )
    pass2_coverage = CollectionCoverageMap(
        permission_scopes=draft.collection_coverage.permission_scopes,
        memberships=draft.collection_coverage.memberships,
        claims=draft.collection_coverage.claims,
        consents=draft.collection_coverage.consents,
        authorizations=draft.collection_coverage.authorizations,
    )

    pass1 = ObservationPass1Draft(
        contract_version=draft.contract_version,
        case_id=draft.case_id,
        document_id=draft.document_id,
        decision_request_id=draft.decision_request_id,
        evidence=draft.evidence,
        entities=draft.entities,
        resources=draft.resources,
        propositions=draft.propositions,
        events=draft.events,
        outcomes=draft.outcomes,
        conditions=draft.conditions,
        edges=draft.edges,
        collection_coverage=pass1_coverage,
        field_evidence=pass1_field_evidence,
        unknown_fields=pass1_unknown,
        not_applicable_fields=pass1_not_applicable,
    )
    pass2 = ObservationPass2Draft(
        contract_version=draft.contract_version,
        case_id=draft.case_id,
        document_id=draft.document_id,
        decision_request_id=draft.decision_request_id,
        evidence=[],
        permission_scopes=draft.permission_scopes,
        claims=draft.claims,
        consents=draft.consents,
        authorizations=draft.authorizations,
        collection_coverage=pass2_coverage,
        field_evidence=pass2_field_evidence,
        unknown_fields=pass2_unknown,
        not_applicable_fields=pass2_not_applicable,
        correction_request=draft.correction_request,
    )
    return pass1, pass2


def normalize_single_observation(
    draft: ObservationDraft,
    segmentation: SemanticSegmentationSnapshot,
    context: ObservationNormalizationContext,
    *,
    now: datetime,
) -> ObservationSnapshot:
    """Normalize one observation draft through the existing contract engine."""

    pass1, pass2 = split_observation_draft(draft)
    return normalize_observation(
        pass1,
        pass2,
        segmentation,
        context,
        now=now,
    )

