from __future__ import annotations

import pytest

from pol2_ir.v6.contracts import Mention
from pol2_ir.v6.observation_normalizer import (
    ObservationNormalizationError,
    normalize_observation,
)
from tests.test_v6_observation_schema import (
    NOW,
    _context,
    _pass1,
    _pass2,
    _segmentation,
)


def _normalize_with_span_alias():
    payload = _pass1().model_dump(mode="json")
    payload["entities"][0]["evidence_slots"] = ["span-m1"]
    payload["field_evidence"]["entity.speaker.canonical_label"] = ["span-m1"]
    pass1 = type(_pass1()).model_validate(payload)
    return normalize_observation(
        pass1,
        _pass2(),
        _segmentation(),
        _context(),
        now=NOW,
    )


def test_child_span_maps_to_unique_containing_evidence() -> None:
    snapshot = _normalize_with_span_alias()

    evidence_id = snapshot.evidence_index[0].evidence_id
    assert snapshot.entities[0].evidence_refs == [evidence_id]
    assert snapshot.field_evidence[
        f"entity.{snapshot.entities[0].entity_id}.canonical_label"
    ] == [evidence_id]


def test_child_span_without_covering_evidence_fails_closed() -> None:
    payload = _pass1().model_dump(mode="json")
    payload["evidence"][0]["span_ids"] = ["span-other"]
    payload["entities"][0]["evidence_slots"] = ["span-m1"]

    base = _segmentation()
    span = base.segments[0].source_span.model_copy(
        update={
            "span_id": "span-other",
            "start": len(_context().source_text),
            "end": len(_context().source_text) + 1,
            "excerpt": "x",
        }
    )
    segmentation = base.model_copy(
        update={
            "mentions": [
                *base.mentions,
                Mention(
                    mention_id="mention-other",
                    segment_id="seg-1",
                    source_span=span,
                    label="x",
                    kind_hint="unknown",
                    field_evidence={},
                )
            ],
        }
    )
    pass1 = type(_pass1()).model_validate(payload)

    with pytest.raises(ObservationNormalizationError, match="missing evidence"):
        normalize_observation(
            pass1,
            _pass2(),
            segmentation,
            _context(),
            now=NOW,
        )
