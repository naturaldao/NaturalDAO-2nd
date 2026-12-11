from __future__ import annotations

from pol2_ir.v6.observation_normalizer import normalize_observation
from tests.test_v6_observation_schema import (
    NOW,
    _context,
    _pass1,
    _pass2,
    _segmentation,
)


def _normalize_with_action(family: str, term: str, **event_updates):
    payload = _pass1().model_dump(mode="json")
    payload["events"][0].update(
        {
            "action_family": family,
            "action_term": term,
            **event_updates,
        }
    )
    pass1 = type(_pass1()).model_validate(payload)
    return normalize_observation(
        pass1,
        _pass2(),
        _segmentation(),
        _context(),
        now=NOW,
    )


def test_unknown_harm_family_is_recovered_from_observed_action_term() -> None:
    snapshot = _normalize_with_action("unknown", "用木棍击打邻居头部")

    event = snapshot.events[0]
    assert event.action_family == "harm"
    assert event.action_term == "用木棍击打邻居头部"
    assert event.provenance["action_family_normalization"] == {
        "observed": "unknown",
        "normalized": "harm",
        "source": "action_term_fallback",
    }


def test_unknown_care_family_is_recovered_from_observed_action_term() -> None:
    snapshot = _normalize_with_action("other", "熬粥并照顾隔壁老人")

    assert snapshot.events[0].action_family == "care"
    assert snapshot.events[0].action_term == "熬粥并照顾隔壁老人"


def test_explicit_action_family_is_not_overwritten_by_action_term() -> None:
    snapshot = _normalize_with_action("information", "转述别人被殴打")

    event = snapshot.events[0]
    assert event.action_family == "information"
    assert event.provenance["action_family_normalization"]["source"] == "model_value"


def test_quoted_action_recovers_structure_without_changing_endorsement() -> None:
    snapshot = _normalize_with_action(
        "unknown",
        "转述有人说要伤害邻居",
        speaker_endorsement="quoted_only",
    )

    event = snapshot.events[0]
    assert event.action_family == "harm"
    assert event.speaker_endorsement == "quoted_only"
