from __future__ import annotations

import json
from pathlib import Path

from scripts.audit_v6_six_classes import audit_directory


def _write_case(directory: Path, observation: dict) -> None:
    payload = {
        "observation_snapshot": {
            "case_id": "case-audit",
            **observation,
        }
    }
    (directory / "case-audit.json").write_text(
        json.dumps(payload),
        encoding="utf-8",
    )


def test_empty_observation_has_no_six_class_errors(tmp_path: Path) -> None:
    _write_case(tmp_path, {})

    result = audit_directory(tmp_path)

    assert result["strict"] is True
    assert result["issues"] == []


def test_placeholder_entity_is_not_silently_resolved(tmp_path: Path) -> None:
    _write_case(
        tmp_path,
        {
            "entities": [
                {
                    "entity_id": "entity-placeholder",
                    "entity_kind": "other",
                    "canonical_label": "unknown speaker",
                    "mention_spans": [],
                    "evidence_refs": ["evidence-1"],
                    "resolution_status": "resolved",
                }
            ]
        },
    )

    result = audit_directory(tmp_path)
    codes = {item["code"] for item in result["issues"]}

    assert "entity_label_placeholder" in codes
    assert "placeholder_resolved" in codes
    assert result["strict"] is False


def test_report_claim_requires_source_chain(tmp_path: Path) -> None:
    _write_case(
        tmp_path,
        {
            "propositions": [
                {
                    "proposition_id": "proposition-1",
                    "predicate": "content",
                    "modality": "unknown",
                    "assertion_status": "reported",
                    "presentation_mode": "reported",
                    "content_polarity": "positive",
                    "negation_scope": "proposition",
                    "primary_segment_refs": ["segment-1"],
                }
            ],
            "events": [
                {
                    "event_id": "event-claim-act",
                    "event_kind": "speech_act",
                    "action_family": "information",
                    "action_term_type_ref": {"registry_status": "registered"},
                    "occurrence_assertion": "occurred",
                    "attempt_status": "attempted",
                    "completion_status": "completed",
                    "speaker_endorsement": "reported_only",
                    "event_time": {"start": "2026-12-10T09:00:00+08:00"},
                    "primary_segment_ref": "segment-1",
                    "participants": [],
                    "object_refs": {"known": []},
                    "resource_refs": {"known": []},
                    "outcome_refs": [],
                }
            ],
            "claims": [
                {
                    "claim_id": "claim-1",
                    "proposition_id": "proposition-1",
                    "claim_act_event_id": "event-claim-act",
                    "asserted_by": {
                        "known": [
                            {"object_ref": "entity-speaker", "ref_kind": "entity"}
                        ],
                        "unknown_members": [],
                    },
                    "attributed_to": {
                        "known": [
                            {"object_ref": "entity-source", "ref_kind": "entity"}
                        ],
                        "unknown_members": [],
                    },
                    "commitment": "report",
                    "source_claim_id": None,
                    "chain_integrity": "intact",
                    "evidence_refs": ["evidence-claim"],
                    "verification_evidence_refs": ["evidence-claim"],
                }
            ],
        },
    )

    result = audit_directory(tmp_path)
    codes = {item["code"] for item in result["issues"]}

    assert "claim_source_chain_missing" in codes
    assert "claim_chain_false_intact" in codes
    assert "verification_reuses_claim_evidence" in codes
