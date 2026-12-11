from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Iterable, Literal

from pydantic import Field, model_validator

from ..runtime_assets import default_runtime_root
from .contracts import V6Model, _load_yaml, canonical_hash


ROOT = default_runtime_root()
DEFAULT_TYPE_REGISTRY_PATH = ROOT / "rules/v6/type_registry.yaml"


class TermStatus(StrEnum):
    ACTIVE = "active"
    DEPRECATED = "deprecated"
    TOMBSTONE = "tombstone"


class RegistryStatus(StrEnum):
    REGISTERED = "registered"
    DEPRECATED = "deprecated"
    TOMBSTONE = "tombstone"
    OTHER = "other"
    UNKNOWN = "unknown"


class TermDefinition(V6Model):
    term: str = Field(min_length=1)
    status: TermStatus
    aliases: list[str] = Field(default_factory=list)
    allowed_slots: list[str] = Field(min_length=1)
    effective_from: str = Field(min_length=1)
    effective_to: str | None = None
    source_refs: list[str] = Field(default_factory=list)
    description: str = ""

    @model_validator(mode="after")
    def _term_contract(self) -> "TermDefinition":
        if self.term != self.term.strip():
            raise ValueError("term must not contain leading or trailing whitespace")
        if len(self.aliases) != len(set(self.aliases)):
            raise ValueError("term aliases must be unique")
        if any(not slot.strip() for slot in self.allowed_slots):
            raise ValueError("allowed_slots must not contain empty values")
        if len(self.allowed_slots) != len(set(self.allowed_slots)):
            raise ValueError("allowed_slots must be unique")
        return self


class TypeRef(V6Model):
    namespace: str = Field(min_length=1)
    term: str = Field(min_length=1)
    version: str = Field(min_length=1)
    registry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    registry_status: RegistryStatus
    allowed_slots: list[str] = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    raw_term_span_refs: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _ref_contract(self) -> "TypeRef":
        if len(self.allowed_slots) != len(set(self.allowed_slots)):
            raise ValueError("TypeRef allowed_slots must be unique")
        if len(self.aliases) != len(set(self.aliases)):
            raise ValueError("TypeRef aliases must be unique")
        if self.registry_status == RegistryStatus.OTHER and self.term != "other":
            raise ValueError("registry_status=other requires the canonical term 'other'")
        return self


def type_registry_digest(payload: dict[str, object]) -> str:
    terms = payload.get("terms", [])
    if not isinstance(terms, list):
        raise ValueError("type registry terms must be a list")
    normalized_terms = sorted(
        (
            {
                key: value
                for key, value in term.items()
                if key != "description"
            }
            for term in terms
            if isinstance(term, dict)
        ),
        key=lambda item: str(item.get("term", "")),
    )
    return canonical_hash(
        {
            "schema_version": payload.get("schema_version"),
            "registry_id": payload.get("registry_id"),
            "namespace": payload.get("namespace"),
            "registry_version": payload.get("registry_version"),
            "terms": normalized_terms,
        }
    )


class TypeRegistry(V6Model):
    schema_version: Literal["pol2-v6-type-registry-v1"]
    registry_id: str = Field(min_length=1)
    namespace: str = Field(min_length=1)
    registry_version: str = Field(min_length=1)
    registry_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    terms: list[TermDefinition] = Field(min_length=1)

    @model_validator(mode="after")
    def _registry_contract(self) -> "TypeRegistry":
        names = [term.term for term in self.terms]
        if len(names) != len(set(names)):
            raise ValueError("type registry terms must be unique")
        alias_owner: dict[tuple[str, str], str] = {}
        for term in self.terms:
            for alias in term.aliases:
                for slot in term.allowed_slots:
                    key = (slot, normalize_term(alias))
                    if key in alias_owner:
                        raise ValueError(
                            f"alias {alias!r} for slot {slot!r} is shared by "
                            f"{alias_owner[key]!r} and {term.term!r}"
                        )
                    alias_owner[key] = term.term
        expected = self.computed_digest()
        if self.registry_digest != expected:
            raise ValueError(
                f"type registry digest mismatch: expected {expected}, got {self.registry_digest}"
            )
        return self

    def computed_digest(self) -> str:
        return type_registry_digest(self.as_digest_payload())

    def as_digest_payload(self) -> dict[str, object]:
        return {
            "schema_version": self.schema_version,
            "registry_id": self.registry_id,
            "namespace": self.namespace,
            "registry_version": self.registry_version,
            "terms": [term.model_dump(mode="json") for term in self.terms],
        }

    def terms_for_slot(self, slot: str) -> list[TermDefinition]:
        return [term for term in self.terms if slot in term.allowed_slots]

    def lookup(self, raw_term: str, slot: str) -> tuple[TermDefinition | None, str | None]:
        normalized = normalize_term(raw_term)
        for term in self.terms:
            if slot not in term.allowed_slots:
                continue
            if normalize_term(term.term) == normalized:
                return term, None
            for alias in term.aliases:
                if normalize_term(alias) == normalized:
                    return term, alias
        return None, None


@dataclass(frozen=True)
class TermResolution:
    raw_term: str
    slot: str
    type_ref: TypeRef
    matched_alias: str | None
    review_required: bool
    reason: str | None


def normalize_term(value: str) -> str:
    return " ".join(value.strip().casefold().split())


def load_type_registry(path: str | Path | None = None) -> TypeRegistry:
    payload = _load_yaml(Path(path) if path is not None else DEFAULT_TYPE_REGISTRY_PATH)
    return TypeRegistry.model_validate(payload)


def resolve_term(
    registry: TypeRegistry,
    raw_term: str,
    slot: str,
    *,
    raw_term_span_refs: Iterable[str] = (),
) -> TermResolution:
    if not slot.strip():
        raise ValueError("term slot must not be empty")
    term, alias = registry.lookup(raw_term, slot)
    span_refs = sorted({ref for ref in raw_term_span_refs if ref})
    if term is None:
        return TermResolution(
            raw_term=raw_term,
            slot=slot,
            type_ref=TypeRef(
                namespace=registry.namespace,
                term="other",
                version=registry.registry_version,
                registry_digest=registry.registry_digest,
                registry_status=RegistryStatus.OTHER,
                allowed_slots=[slot],
                aliases=[],
                raw_term_span_refs=span_refs,
            ),
            matched_alias=None,
            review_required=True,
            reason="unregistered_term",
        )
    status = {
        TermStatus.ACTIVE.value: RegistryStatus.REGISTERED,
        TermStatus.DEPRECATED.value: RegistryStatus.DEPRECATED,
        TermStatus.TOMBSTONE.value: RegistryStatus.TOMBSTONE,
    }[str(getattr(term.status, "value", term.status))]
    return TermResolution(
        raw_term=raw_term,
        slot=slot,
        type_ref=TypeRef(
            namespace=registry.namespace,
            term=term.term,
            version=registry.registry_version,
            registry_digest=registry.registry_digest,
            registry_status=status,
            allowed_slots=list(term.allowed_slots),
            aliases=list(term.aliases),
            raw_term_span_refs=span_refs,
        ),
        matched_alias=alias,
        review_required=str(getattr(term.status, "value", term.status))
        != TermStatus.ACTIVE.value,
        reason=(
            None
            if str(getattr(term.status, "value", term.status))
            == TermStatus.ACTIVE.value
            else f"term_status_{getattr(term.status, 'value', term.status)}"
        ),
    )


def validate_type_ref(registry: TypeRegistry, type_ref: TypeRef, slot: str) -> None:
    if type_ref.namespace != registry.namespace:
        raise ValueError("TypeRef namespace does not match the registry namespace")
    if type_ref.version != registry.registry_version:
        raise ValueError("TypeRef version does not match the registry version")
    if type_ref.registry_digest != registry.registry_digest:
        raise ValueError("TypeRef registry_digest does not match the registry snapshot")
    if slot not in type_ref.allowed_slots:
        raise ValueError(f"TypeRef term is not allowed for slot {slot!r}")
    if type_ref.registry_status == RegistryStatus.OTHER:
        if type_ref.term != "other":
            raise ValueError("unregistered terms must use the canonical term 'other'")
        return
    term = next((item for item in registry.terms if item.term == type_ref.term), None)
    if term is None:
        raise ValueError(f"TypeRef term is not registered: {type_ref.term!r}")
    expected_status = {
        TermStatus.ACTIVE.value: RegistryStatus.REGISTERED,
        TermStatus.DEPRECATED.value: RegistryStatus.DEPRECATED,
        TermStatus.TOMBSTONE.value: RegistryStatus.TOMBSTONE,
    }[str(getattr(term.status, "value", term.status))]
    if type_ref.registry_status != expected_status:
        raise ValueError("TypeRef registry_status does not match the registry term")


def slot_coverage(registry: TypeRegistry) -> dict[str, int]:
    counts: dict[str, int] = defaultdict(int)
    for term in registry.terms:
        if term.status != TermStatus.ACTIVE:
            continue
        for slot in term.allowed_slots:
            counts[slot] += 1
    return dict(sorted(counts.items()))
