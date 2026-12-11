from __future__ import annotations

import json
from pathlib import Path

import jsonschema
import pytest

from pol2_ir.v6.contracts import load_contract_artifacts
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_manifest import (
    load_feature_bundle,
    validate_feature_closure,
)
from pol2_ir.v6.feature_semantics import (
    CausalBindingRecord,
    ClaimSemanticsRecord,
    FeatureSemanticsBundle,
    OutcomeSemanticsRecord,
    apply_feature_semantics,
)
from pol2_ir.v6.observation_contracts import (
    DefenseContext,
    FinalObjectRef,
    InformationWithheldLink,
    ObservationNormalizationContext,
)
from pol2_ir.v6.observation_normalizer import normalize_observation
from pol2_ir.v6.projection_registry import load_projection_registry
from pol2_ir.v6.projection_runtime import project_domain_views
from tests.test_v6_projection_runtime import CUTOFF, NOW
from tests.test_v6_observation_schema import _context, _pass1, _pass2, _segmentation


ROOT = Path(__file__).resolve().parents[1]


def _fact_payload(container, field_name: str):
    return next(
        fact.payload[field_name]
        for fact in container.facts
        if field_name in fact.payload
    )


def _semantic_bundle():
    pass1_payload = _pass1().model_dump(mode="json")
    pass1_payload["outcomes"] = [
        {
            "outcome_slot": "g3b-outcome",
            "source_event_slot": "speech-event",
            "goal_proposition_slot": "speech-prop",
            "effect_direction": "decrease",
            "effect_dimensions": ["liberty"],
            "affected": {
                "known": [],
                "unknown_members": [],
                "closure": "closed",
                "quantifier": "all",
            },
            "realized_status": "realized",
            "observed_at": CUTOFF.isoformat(),
            "evidence_slots": ["ev-1"],
        }
    ]
    pass1 = type(_pass1()).model_validate(pass1_payload)
    initial = normalize_observation(
        pass1, _pass2(), _segmentation(), _context(), now=NOW
    )
    snapshot = initial
    claim = snapshot.claims[0]
    event = snapshot.events[0]
    proposition = snapshot.propositions[0]
    evidence_id = snapshot.evidence_index[0].evidence_id
    source_known = snapshot.segmentation_snapshot.first_visible_at
    outcome = snapshot.outcomes[0]
    withheld = InformationWithheldLink(
        link_id="withheld-1",
        claim_ref=claim.claim_id,
        withheld_proposition_ref=proposition.proposition_id,
        known_at=source_known,
        evidence_refs=[evidence_id],
    )
    defense = DefenseContext(
        defense_context_id="defense-1",
        event_id=event.event_id,
        threat_event_refs=[event.event_id],
        protective_intent_claim_refs=[claim.claim_id],
        response_event_refs=[event.event_id],
        necessity_evidence_refs=[evidence_id],
        proportionality_evidence_refs=[evidence_id],
        external_standard_refs=["EXTERNAL-DEFENSE-STANDARD-1"],
        first_visible_at=source_known,
        closed_at=CUTOFF,
        known_at=source_known,
        evidence_refs=[evidence_id],
        provenance={"source": "fixture"},
    )
    semantics = FeatureSemanticsBundle(
        claims=[
            ClaimSemanticsRecord(
                claim_id=claim.claim_id,
                information_withheld_links=[withheld],
                identity_proposition_refs=[proposition.proposition_id],
                identity_claim_refs=[claim.claim_id],
                verification_evidence_refs=[evidence_id],
            )
        ],
        outcomes=[
            OutcomeSemanticsRecord(
                outcome_id=outcome.outcome_id,
                baseline_evidence_refs=[evidence_id],
            )
        ],
        defense_contexts=[defense],
        causal_edges=[
            CausalBindingRecord(
                edge_id="edge-g3b",
                from_ref=FinalObjectRef(
                    ref_kind="event", object_ref=event.event_id, role=None
                ),
                to_ref=FinalObjectRef(
                    ref_kind="outcome", object_ref=outcome.outcome_id, role=None
                ),
                causal_basis="mechanism",
                causal_strength="sufficient",
                known_at=source_known,
                evidence_refs=[evidence_id],
            )
        ],
    )
    base_segmentation = _segmentation()
    evidence_ref = initial.evidence_index[0].evidence_id
    segmentation = base_segmentation.model_copy(
        update={
            "segments": [
                segment.model_copy(update={"evidence_refs": [evidence_ref]})
                for segment in base_segmentation.segments
            ],
            "contexts": [
                context.model_copy(update={"evidence_refs": [evidence_ref]})
                for context in base_segmentation.contexts
            ],
            "utterances": [
                utterance.model_copy(update={"evidence_refs": [evidence_ref]})
                for utterance in base_segmentation.utterances
            ],
        }
    )
    embedded = normalize_observation(
        pass1,
        _pass2(),
        segmentation,
        _context().model_copy(update={"feature_semantics": semantics}),
        now=NOW,
    )
    return embedded, semantics


def test_program_generates_typed_semantics_and_projections() -> None:
    generated, semantics = _semantic_bundle()
    claim = generated.claims[0]
    assert claim.information_withheld_links[0].withheld_proposition_ref == (
        generated.propositions[0].proposition_id
    )
    assert claim.identity_proposition_refs
    assert claim.identity_claim_refs
    assert claim.verification_evidence_refs
    assert generated.outcomes[0].baseline_evidence_refs
    assert generated.defense_contexts[0].threat_event_refs
    assert generated.edges[-1].edge_id == "edge-g3b"
    assert generated.edges[-1].edge_family == "causal"
    assert generated.edges[-1].edge_type == "causal_link"
    assert generated.provenance["feature_semantics"] == "G3B"

    views = project_domain_views(
        generated,
        load_fact_dictionary(),
        load_projection_registry(),
        generated.decision_context,
    )
    assert views.influences.view_status == "complete"
    assert views.harm_rights.view_status == "complete"
    assert _fact_payload(views.influences, "information_withheld_links")
    assert _fact_payload(views.influences, "information_withheld_claim_refs") == [
        claim.claim_id
    ]
    withheld_records = _fact_payload(
        views.influences, "information_withheld_records"
    )
    assert withheld_records[0]["link_id"] == "withheld-1"
    assert withheld_records[0]["claim_ref"] == claim.claim_id
    assert withheld_records[0]["withheld_proposition_ref"] == (
        generated.propositions[0].proposition_id
    )
    assert _fact_payload(views.harm_rights, "baseline_evidence_refs")
    assert _fact_payload(views.harm_rights, "causal_edge_refs") == ["edge-g3b"]
    assert _fact_payload(views.harm_rights, "causal_from_refs") == [
        generated.events[0].event_id
    ]
    assert _fact_payload(views.harm_rights, "causal_to_refs") == [
        generated.outcomes[0].outcome_id
    ]
    causal_records = _fact_payload(views.harm_rights, "causal_bindings")
    assert causal_records[0]["edge_id"] == "edge-g3b"
    assert causal_records[0]["from_ref"] == generated.events[0].event_id
    assert causal_records[0]["to_ref"] == generated.outcomes[0].outcome_id
    assert _fact_payload(views.harm_rights, "defense_threat_event_refs")
    assert _fact_payload(views.harm_rights, "defense_protective_intent_claim_refs")
    assert _fact_payload(views.harm_rights, "defense_response_event_refs")
    assert _fact_payload(views.harm_rights, "defense_necessity_evidence_refs")
    assert _fact_payload(views.harm_rights, "defense_proportionality_evidence_refs")
    assert _fact_payload(views.harm_rights, "defense_context_ids") == [
        "defense-1"
    ]
    assert _fact_payload(views.harm_rights, "defense_event_ids") == [
        generated.events[0].event_id
    ]
    defense_records = _fact_payload(views.harm_rights, "defense_records")
    assert defense_records[0]["defense_context_id"] == "defense-1"
    assert defense_records[0]["event_id"] == generated.events[0].event_id
    assert _fact_payload(views.harm_rights, "defense_external_standard_refs") == [
        "EXTERNAL-DEFENSE-STANDARD-1"
    ]
    withheld_fact = next(
        fact
        for fact in views.influences.facts
        if "information_withheld_links" in fact.payload
    )
    assert withheld_fact.evidence_refs == [generated.evidence_index[0].evidence_id]
    schema = json.loads(
        (ROOT / "rules/schemas/v6/feature_semantics_bundle.schema.json").read_text(
            encoding="utf-8"
        )
    )
    jsonschema.validate(semantics.model_dump(mode="json"), schema)
    artifacts = {
        artifact.artifact_id: artifact
        for artifact in load_contract_artifacts().artifacts
    }
    assert artifacts["FEATURE-SEMANTICS-BUNDLE"].status == "defined"
    assert "feature_semantics" in ObservationNormalizationContext.model_fields
    pass2_schema = json.loads(
        (ROOT / "rules/schemas/v6/observation_pass2.schema.json").read_text(
            encoding="utf-8"
        )
    )
    assert "information_withheld_links" not in pass2_schema["$defs"][
        "draft_claim"
    ]["properties"]


def test_missing_or_future_evidence_fails_without_default_ready() -> None:
    snapshot, semantics = _semantic_bundle()
    base_snapshot = snapshot.model_copy(update={"edges": []})
    bad_claim = semantics.claims[0].model_copy(
        update={"verification_evidence_refs": ["evidence-missing"]}
    )
    with pytest.raises(ValueError, match="verification evidence"):
        apply_feature_semantics(
            base_snapshot,
            semantics.model_copy(update={"claims": [bad_claim]}),
            now=NOW,
        )

    future_link = semantics.claims[0].information_withheld_links[0].model_copy(
        update={"known_at": CUTOFF.replace(year=CUTOFF.year + 1)}
    )
    future_claim = semantics.claims[0].model_copy(
        update={"information_withheld_links": [future_link]}
    )
    with pytest.raises(ValueError, match="not visible at cutoff"):
        apply_feature_semantics(
            base_snapshot,
            semantics.model_copy(update={"claims": [future_claim]}),
            now=NOW,
        )

    incomplete_defense = semantics.defense_contexts[0].model_copy(
        update={"proportionality_evidence_refs": []}
    )
    generated = apply_feature_semantics(
        base_snapshot,
        semantics.model_copy(update={"defense_contexts": [incomplete_defense]}),
        now=NOW,
    )
    views = project_domain_views(
        generated,
        load_fact_dictionary(),
        load_projection_registry(),
        generated.decision_context,
    )
    assert views.harm_rights.view_status == "unknown"
    assert views.harm_rights.facts == []
    assert any(
        "defense_context_incomplete" in item
        for item in views.harm_rights.unknown_refs
    )

    no_defense = apply_feature_semantics(
        base_snapshot,
        semantics.model_copy(update={"defense_contexts": []}),
        now=NOW,
    )
    no_defense_views = project_domain_views(
        no_defense,
        load_fact_dictionary(),
        load_projection_registry(),
        no_defense.decision_context,
    )
    assert no_defense_views.harm_rights.view_status == "partial"
    assert no_defense_views.harm_rights.facts


def test_empty_optional_semantics_are_known_empty() -> None:
    snapshot, _ = _semantic_bundle()
    complete_claim = snapshot.claims[0]
    missing_claim = complete_claim.model_copy(
        update={
            "claim_id": "claim-no-semantics",
            "information_withheld_links": [],
            "identity_proposition_refs": [],
            "identity_claim_refs": [],
            "verification_evidence_refs": [],
        }
    )
    two_owner_snapshot = snapshot.model_copy(
        update={"claims": [complete_claim, missing_claim]}
    )
    views = project_domain_views(
        two_owner_snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        two_owner_snapshot.decision_context,
    )
    assert views.influences.view_status == "complete"
    assert views.influences.facts

    event_template = snapshot.events[0]
    missing_event = event_template.model_copy(update={"event_id": "event-2"})
    outcome_template = snapshot.outcomes[0]
    second_outcome = outcome_template.model_copy(
        update={"outcome_id": "outcome-2", "source_event_id": "event-2"}
    )
    mixed_event_snapshot = snapshot.model_copy(
        update={
            "events": [*snapshot.events, missing_event],
            "outcomes": [*snapshot.outcomes, second_outcome],
        }
    )
    mixed_views = project_domain_views(
        mixed_event_snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        mixed_event_snapshot.decision_context,
    )
    assert mixed_views.harm_rights.view_status == "partial"
    assert mixed_views.harm_rights.facts

    _, semantics = _semantic_bundle()
    claim_record = semantics.claims[0]
    second_link = claim_record.information_withheld_links[0].model_copy(
        update={"link_id": "withheld-2"}
    )
    two_link_record = claim_record.model_copy(
        update={
            "information_withheld_links": [
                *claim_record.information_withheld_links,
                second_link,
            ]
        }
    )
    two_link_semantics = semantics.model_copy(
        update={"claims": [two_link_record], "causal_edges": []}
    )
    two_link_snapshot = apply_feature_semantics(
        snapshot, two_link_semantics, now=NOW
    )
    two_link_views = project_domain_views(
        two_link_snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        two_link_snapshot.decision_context,
    )
    records = _fact_payload(
        two_link_views.influences, "information_withheld_records"
    )
    assert {record["link_id"] for record in records} == {
        "withheld-1",
        "withheld-2",
    }
    assert all(record["claim_ref"] == claim_record.claim_id for record in records)

    incomplete_context = snapshot.defense_contexts[0].model_copy(
        update={
            "defense_context_id": "defense-2",
            "external_standard_refs": [],
        }
    )
    mixed_context_snapshot = snapshot.model_copy(
        update={
            "defense_contexts": [
                *snapshot.defense_contexts,
                incomplete_context,
            ]
        }
    )
    mixed_context_views = project_domain_views(
        mixed_context_snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        mixed_context_snapshot.decision_context,
    )
    assert mixed_context_views.harm_rights.view_status == "unknown"
    assert any(
        "defense-2:defense_context_incomplete" in item
        for item in mixed_context_views.harm_rights.unknown_refs
    )


def test_noncausal_edges_and_invalid_or_duplicate_causal_edges_fail_closed() -> None:
    snapshot, semantics = _semantic_bundle()
    noncausal = snapshot.edges[0].model_copy(
        update={
            "edge_id": "edge-noncausal",
            "edge_family": "support",
            "edge_type": "support_link",
        }
    )
    with_noncausal = snapshot.model_copy(
        update={"edges": [*snapshot.edges, noncausal]}
    )
    views = project_domain_views(
        with_noncausal,
        load_fact_dictionary(),
        load_projection_registry(),
        with_noncausal.decision_context,
    )
    assert _fact_payload(views.harm_rights, "causal_edge_refs") == ["edge-g3b"]
    assert all(
        record["edge_id"] != "edge-noncausal"
        for record in _fact_payload(views.harm_rights, "causal_bindings")
    )

    second_event = snapshot.events[0].model_copy(
        update={"event_id": "event-other"}
    )
    crossed = semantics.causal_edges[0].model_copy(
        update={
            "edge_id": "edge-crossed",
            "from_ref": FinalObjectRef(
                ref_kind="event",
                object_ref=second_event.event_id,
                role=None,
            ),
        }
    )
    crossed_snapshot = snapshot.model_copy(
        update={"events": [*snapshot.events, second_event]}
    )
    with pytest.raises(ValueError, match="event/outcome pair"):
        apply_feature_semantics(
            crossed_snapshot,
            semantics.model_copy(update={"causal_edges": [crossed]}),
            now=NOW,
        )

    with pytest.raises(ValueError, match="collides with snapshot edge"):
        apply_feature_semantics(snapshot, semantics, now=NOW)


def test_future_targets_and_invalid_causal_bindings_fail_closed() -> None:
    snapshot, semantics = _semantic_bundle()
    base_snapshot = snapshot.model_copy(update={"edges": []})
    future_prop = snapshot.propositions[0].model_copy(
        update={"known_at": CUTOFF.replace(year=CUTOFF.year + 1)}
    )
    future_prop_snapshot = base_snapshot.model_copy(
        update={"propositions": [future_prop]}
    )
    with pytest.raises(ValueError, match="identity proposition"):
        apply_feature_semantics(future_prop_snapshot, semantics, now=NOW)
    withheld_only_claim = semantics.claims[0].model_copy(
        update={
            "identity_proposition_refs": [],
            "identity_claim_refs": [],
            "verification_evidence_refs": [],
        }
    )
    with pytest.raises(ValueError, match="withheld proposition"):
        apply_feature_semantics(
            future_prop_snapshot,
            semantics.model_copy(update={"claims": [withheld_only_claim]}),
            now=NOW,
        )

    future_event = snapshot.events[0].model_copy(
        update={"known_at": CUTOFF.replace(year=CUTOFF.year + 1)}
    )
    future_event_snapshot = base_snapshot.model_copy(update={"events": [future_event]})
    with pytest.raises(ValueError, match="defense-referenced event"):
        apply_feature_semantics(future_event_snapshot, semantics, now=NOW)

    future_edge = semantics.causal_edges[0].model_copy(
        update={"known_at": CUTOFF.replace(year=CUTOFF.year + 1)}
    )
    with pytest.raises(ValueError, match="causal edge is not visible"):
        apply_feature_semantics(
            base_snapshot,
            semantics.model_copy(update={"causal_edges": [future_edge]}),
            now=NOW,
        )

    with pytest.raises(ValueError, match="ids must be unique"):
        FeatureSemanticsBundle.model_validate(
            {
                **semantics.model_dump(mode="json"),
                "causal_edges": [
                    semantics.causal_edges[0].model_dump(mode="json"),
                    semantics.causal_edges[0].model_dump(mode="json"),
                ],
            }
        )
    bad_kind = semantics.causal_edges[0].model_copy(
        update={
            "from_ref": FinalObjectRef(
                ref_kind="claim",
                object_ref=snapshot.events[0].event_id,
                role=None,
            )
        }
    )
    with pytest.raises(ValueError, match="event -> outcome"):
        apply_feature_semantics(
            base_snapshot,
            semantics.model_copy(update={"causal_edges": [bad_kind]}),
            now=NOW,
        )


def test_bidirectional_feature_closure_and_negative_dangling_fields() -> None:
    bundle = load_feature_bundle(
        sorted((ROOT / "rules/v6/manifests").glob("*.yaml")),
        sorted((ROOT / "rules/v6/tables").glob("*.yaml")),
        fact_dictionary=load_fact_dictionary(),
    )
    dictionary = load_fact_dictionary()
    registry = load_projection_registry()
    report = validate_feature_closure(bundle.manifests, dictionary, registry)
    assert report.ok, report.issues
    assert report.consumed_fact_count == len(
        {
            fact.selector
            for manifest in bundle.manifests
            for contract in manifest.required_fact_sets
            for fact in contract.facts
            if fact.source_layer != "feature_outcome"
        }
    )
    assert report.projection_rule_count == 158

    manifest = next(
        item
        for item in bundle.manifests
        if any(
            fact.selector == "domain_view.influences.information_withheld_links"
            for contract in item.required_fact_sets
            for fact in contract.facts
        )
    )
    contract = manifest.required_fact_sets[0]
    invalid_fact = contract.facts[0].model_copy(
        update={
            "selector": "domain_view.harm_rights.invented_field",
            "source_layer": "domain_view",
        }
    )
    invalid_contract = contract.model_copy(
        update={"facts": [invalid_fact, *contract.facts[1:]]}
    )
    invalid_manifest = manifest.model_copy(
        update={"required_fact_sets": [invalid_contract]}
    )
    copied = [
        invalid_manifest if item.feature_id == manifest.feature_id else item
        for item in bundle.manifests
    ]
    invalid_report = validate_feature_closure(copied, dictionary, registry)
    assert "closure_missing_fact" in {
        issue.code for issue in invalid_report.issues
    }

    influenced_contract = contract.model_copy(
        update={
            "facts": [
                fact
                for fact in contract.facts
                if fact.selector
                != "domain_view.influences.information_withheld_links"
            ]
        }
    )
    influenced_manifest = manifest.model_copy(
        update={"required_fact_sets": [influenced_contract]}
    )
    orphan_manifests = [
        influenced_manifest if item.feature_id == manifest.feature_id else item
        for item in bundle.manifests
    ]
    orphan_report = validate_feature_closure(
        orphan_manifests, dictionary, registry
    )
    assert "closure_feature_owned_field_unconsumed" in {
        issue.code for issue in orphan_report.issues
    }
