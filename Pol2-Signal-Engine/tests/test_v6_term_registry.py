from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest
import yaml

from pol2_ir.v6.term_registry import (
    RegistryStatus,
    TermStatus,
    TypeRef,
    TypeRegistry,
    load_type_registry,
    resolve_term,
    slot_coverage,
    validate_type_ref,
)
from pol2_ir.v6.observation_contracts import CanonicalActionFamily


ROOT = Path(__file__).resolve().parents[1]


def _registry() -> TypeRegistry:
    return load_type_registry()


def test_registry_matches_json_schema_and_digest() -> None:
    payload = yaml.safe_load(
        (ROOT / "rules/v6/type_registry.yaml").read_text(encoding="utf-8")
    )
    schema = json.loads(
        (ROOT / "rules/schemas/v6/type_registry.schema.json").read_text(
            encoding="utf-8"
        )
    )
    jsonschema.Draft202012Validator(schema).validate(payload)
    registry = TypeRegistry.model_validate(payload)
    assert registry.registry_digest == registry.computed_digest()
    assert registry.namespace == "pol2.core"
    assert len(registry.terms) >= 123
    for family in CanonicalActionFamily:
        resolution = resolve_term(registry, family.value, "event.action_family")
        assert resolution.type_ref.registry_status == RegistryStatus.REGISTERED
    assert len(slot_coverage(registry)) == 11


def test_alias_resolution_is_slot_specific_and_deterministic() -> None:
    registry = _registry()
    resolution = resolve_term(registry, "杀掉", "proposition.predicate")
    assert resolution.type_ref.term == "kill"
    assert resolution.type_ref.registry_status == RegistryStatus.REGISTERED
    assert resolution.matched_alias == "杀掉"
    assert resolution.review_required is False
    assert resolution.reason is None

    help_resolution = resolve_term(registry, "帮助", "event.action_term")
    assert help_resolution.type_ref.term == "help"


def test_unregistered_term_falls_back_to_other_and_requires_review() -> None:
    registry = _registry()
    resolution = resolve_term(
        registry,
        "今天天气",
        "proposition.predicate",
        raw_term_span_refs=["span-b", "span-a", "span-a"],
    )
    assert resolution.type_ref.term == "other"
    assert resolution.type_ref.registry_status == RegistryStatus.OTHER
    assert resolution.review_required is True
    assert resolution.reason == "unregistered_term"
    assert resolution.type_ref.raw_term_span_refs == ["span-a", "span-b"]


def test_term_not_allowed_for_slot_falls_back_to_other() -> None:
    registry = _registry()
    resolution = resolve_term(registry, "person", "proposition.predicate")
    assert resolution.type_ref.term == "other"
    assert resolution.review_required is True


def test_validate_type_ref_rejects_stale_registry_and_wrong_slot() -> None:
    registry = _registry()
    good = resolve_term(registry, "治理", "event.action_family").type_ref
    validate_type_ref(registry, good, "event.action_family")

    stale = good.model_copy(update={"registry_digest": "0" * 64})
    with pytest.raises(ValueError, match="registry_digest"):
        validate_type_ref(registry, stale, "event.action_family")

    with pytest.raises(ValueError, match="not allowed"):
        validate_type_ref(registry, good, "proposition.predicate")


def test_registry_digest_tampering_is_rejected() -> None:
    registry = _registry()
    payload = registry.model_dump(mode="json")
    payload["registry_version"] = "6.0.1"
    with pytest.raises(ValueError, match="digest mismatch"):
        TypeRegistry.model_validate(payload)


def test_deprecated_and_tombstone_terms_require_review() -> None:
    base = _registry()
    payload = base.model_dump(mode="json")
    payload["registry_version"] = "6.0.0-test"
    payload["terms"] = [
        {
            "term": "old_term",
            "status": TermStatus.DEPRECATED.value,
            "aliases": ["旧词"],
            "allowed_slots": ["proposition.predicate"],
            "effective_from": "2026-01-01T00:00:00+08:00",
            "effective_to": None,
            "source_refs": ["test"],
            "description": "",
        },
        {
            "term": "dead_term",
            "status": TermStatus.TOMBSTONE.value,
            "aliases": ["废止词"],
            "allowed_slots": ["proposition.predicate"],
            "effective_from": "2026-01-01T00:00:00+08:00",
            "effective_to": None,
            "source_refs": ["test"],
            "description": "",
        },
    ]
    from pol2_ir.v6.term_registry import type_registry_digest

    payload["registry_digest"] = type_registry_digest(payload)
    registry = TypeRegistry.model_validate(payload)

    deprecated = resolve_term(registry, "旧词", "proposition.predicate")
    assert deprecated.type_ref.registry_status == RegistryStatus.DEPRECATED
    assert deprecated.review_required is True
    assert deprecated.reason == "term_status_deprecated"

    tombstone = resolve_term(registry, "废止词", "proposition.predicate")
    assert tombstone.type_ref.registry_status == RegistryStatus.TOMBSTONE
    assert tombstone.review_required is True
    assert tombstone.reason == "term_status_tombstone"


def test_type_ref_model_rejects_other_with_noncanonical_term() -> None:
    registry = _registry()
    with pytest.raises(ValueError, match="canonical term 'other'"):
        TypeRef(
            namespace=registry.namespace,
            term="self_made_term",
            version=registry.registry_version,
            registry_digest=registry.registry_digest,
            registry_status=RegistryStatus.OTHER,
            allowed_slots=["proposition.predicate"],
        )
