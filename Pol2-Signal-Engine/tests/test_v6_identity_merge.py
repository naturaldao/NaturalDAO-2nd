from __future__ import annotations

from pol2_ir.v6.observation_contracts import ObservationPass1Draft, ObservationPass2Draft
from pol2_ir.v6.observation_normalizer import normalize_observation
from tests.test_v6_observation_schema import (
    NOW,
    _context,
    _pass1,
    _pass2,
    _segmentation,
)


def _snapshot(pass1: ObservationPass1Draft, pass2: ObservationPass2Draft):
    return normalize_observation(
        pass1,
        pass2,
        _segmentation(),
        _context(),
        now=NOW,
    )


def _rename_entity_slot(value):
    if isinstance(value, list):
        return [_rename_entity_slot(item) for item in value]
    if not isinstance(value, dict):
        return value
    result = {key: _rename_entity_slot(item) for key, item in value.items()}
    if result.get("entity_slot") == "speaker":
        result["entity_slot"] = "speaker-b"
    if result.get("ref_kind") == "entity" and result.get("slot") == "speaker":
        result["slot"] = "speaker-b"
    return result


def test_entity_id_is_independent_of_model_slot() -> None:
    baseline = _snapshot(_pass1(), _pass2())
    renamed_pass1 = ObservationPass1Draft.model_validate(
        _rename_entity_slot(_pass1().model_dump(mode="json"))
    )
    renamed_pass2 = ObservationPass2Draft.model_validate(
        _rename_entity_slot(_pass2().model_dump(mode="json"))
    )
    renamed = _snapshot(renamed_pass1, renamed_pass2)
    assert renamed.entities[0].entity_slot == "speaker-b"
    assert renamed.entities[0].entity_id == baseline.entities[0].entity_id


def test_duplicate_entities_are_merged_into_one_canonical_object() -> None:
    pass1 = _pass1()
    duplicate = pass1.entities[0].model_copy(
        update={"entity_slot": "speaker-duplicate"}
    )
    merged = _snapshot(
        pass1.model_copy(update={"entities": [*pass1.entities, duplicate]}),
        _pass2(),
    )
    assert len(merged.entities) == 1
    assert merged.entities[0].entity_id.startswith("entity-")


def test_duplicate_propositions_merge_field_evidence_instead_of_failing() -> None:
    pass1 = _pass1()
    duplicate = pass1.propositions[0].model_copy(
        update={"proposition_slot": "proposition-duplicate"}
    )
    pass1 = pass1.model_copy(
        update={
            "propositions": [*pass1.propositions, duplicate],
            "field_evidence": {
                "propositions[0].primary_segment_refs": ["ev-1"],
                "propositions[proposition-duplicate].primary_segment_refs": [
                    "ev-1"
                ],
            },
        }
    )
    snapshot = _snapshot(pass1, _pass2())
    assert len(snapshot.propositions) == 1
    canonical_path = (
        f"proposition.{snapshot.propositions[0].proposition_id}."
        "primary_segment_refs"
    )
    assert snapshot.field_evidence[canonical_path] == [
        snapshot.evidence_index[0].evidence_id
    ]
