from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping, Sequence

from .contracts import FactRef, ViewStatus
from .observation_contracts import ObservationSnapshot
from .projection_registry import ProjectionFieldRule


FIELD_STATUS_RANK = {
    ViewStatus.NOT_APPLICABLE.value: 0,
    ViewStatus.COMPLETE.value: 1,
    ViewStatus.PARTIAL.value: 2,
    ViewStatus.UNKNOWN.value: 3,
    ViewStatus.FAILED.value: 4,
}


@dataclass(frozen=True)
class FieldProjectionResult:
    """One independently auditable projection of one payload field.

    ``value=None`` means the field was not produced.  An empty collection or
    an explicit member set is a produced value.  The result deliberately does
    not contain a fact envelope: envelopes are assembled only after all field
    results for a subject have been checked by the common runtime pipeline.
    """

    field_path: str
    rule_id: str
    rule_version: str
    source_kind: str
    value: Any
    status: str
    source_refs: tuple[FactRef, ...]
    evidence_refs: tuple[str, ...]
    field_evidence: Mapping[str, list[str]]
    known_at: datetime
    closed_at: datetime
    effective_at: datetime | None
    unknown_refs: tuple[str, ...]
    confidence: float
    required: bool
    proof_required: bool = False

    @property
    def present(self) -> bool:
        return self.value is not None


@dataclass(frozen=True)
class ProjectedSubject:
    """A subject-scoped set of independently projected fields."""

    subject_key: str
    primary_field: str
    fields: tuple[FieldProjectionResult, ...]
    unknown_refs: tuple[str, ...] = ()

    @property
    def payload(self) -> Mapping[str, Any]:
        return {
            field.field_path.split(".", 1)[1]: field.value
            for field in self.fields
            if field.present and field.status in {
                "complete",
                "partial",
            }
        }


@dataclass(frozen=True)
class CustomViewProjection:
    subjects: list[ProjectedSubject] = field(default_factory=list)
    unknown_refs: list[str] = field(default_factory=list)
    status: str | None = None


class FieldProjector(ABC):
    """Common interface for all composite domain view projectors."""

    @abstractmethod
    def project(
        self,
        snapshot: ObservationSnapshot,
        view_id: str,
        registry_digest: str,
        field_rules: Sequence[ProjectionFieldRule],
        payload_schema: Mapping[str, Any],
    ) -> CustomViewProjection:
        raise NotImplementedError


def combine_field_status(results: Sequence[FieldProjectionResult]) -> str:
    if not results:
        return ViewStatus.NOT_APPLICABLE.value
    return max(
        (result.status for result in results),
        key=lambda status: FIELD_STATUS_RANK[status],
    )
