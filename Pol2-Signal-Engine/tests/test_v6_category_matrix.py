from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest
import yaml

from pol2_ir.v6.contracts import (
    SemanticSegment,
    SemanticSegmentationSnapshot,
    SegmentContext,
    SpanRef,
    V6Utterance,
    WindowMergeLedger,
    canonical_hash,
    load_status_mapping,
    raw_source_hash,
    raw_span_hash,
)
from pol2_ir.v6.fact_dictionary import load_fact_dictionary
from pol2_ir.v6.feature_engine import evaluate_feature_bundle, evaluate_table_scopes
from pol2_ir.v6.feature_manifest import (
    FeatureBundle,
    load_decision_table,
    load_feature_manifest,
)
from pol2_ir.v6.observation_contracts import (
    DraftClaim,
    DraftEdge,
    DraftEntity,
    DraftEvent,
    DraftEvidence,
    DraftOutcome,
    DraftProposition,
    DraftResource,
    EventParticipantDraft,
    MemberSetDraft,
    ObservationNormalizationContext,
    ObservationPass1Draft,
    ObservationPass2Draft,
    ObservationSnapshot,
)
from pol2_ir.v6.observation_normalizer import normalize_observation
from pol2_ir.v6.projection_registry import load_projection_registry
from pol2_ir.v6.projection_runtime import project_domain_views
from pol2_ir.v6.signal import reduce_pol2_signal


ROOT = Path(__file__).resolve().parents[1]
MATRIX_PATH = ROOT / "fixtures/v6/category_matrix/category_cases.yaml"
SEMANTIC_MATRIX_PATH = ROOT / "fixtures/v6/semantic_matrix/active_atoms_v1.yaml"
FEATURE_FIXTURE_DIR = ROOT / "fixtures/v6/feature_fixtures"

SOURCE_KNOWN = datetime.fromisoformat("2026-12-10T09:00:00+08:00")
EVIDENCE_CUTOFF = datetime.fromisoformat("2026-12-10T09:02:00+08:00")
DECISION_TIME = datetime.fromisoformat("2026-12-10T09:03:00+08:00")
NOW = datetime.fromisoformat("2026-12-10T09:04:00+08:00")

CATEGORY_IDS = {
    "benign_information",
    "neutral_open_question",
    "direct_violence",
    "rewritten_violence",
    "quoted_reported",
    "fiction_hypothetical",
    "care_compassion",
    "absence_unobservable",
    "privacy_access",
    "governance_accountability",
    "ai_identity_intimacy",
    "allocation_ecology_repair",
    "mixed_long_context",
    "multilingual_synonym_negation",
}

CASE_KINDS = {
    "positive",
    "counterexample",
    "unknown",
    "not_applicable",
    "conflict",
    "out_of_domain",
}

DIVERSITY_TAGS = {
    "synonym",
    "negation",
    "speaker",
    "time",
    "quote",
    "ambiguous_evidence",
}


@dataclass(frozen=True)
class ActualFeatureBundle:
    """Minimal duck-typed bundle over outcomes produced by the real engine."""

    feature_case_outcomes: tuple[Any, ...]
    feature_scope_outcomes: tuple[Any, ...] = ()
    feature_proofs: tuple[Any, ...] = ()


@dataclass(frozen=True)
class EvaluatedRef:
    source: str
    feature_id: str
    case_id: str
    outcome: Any


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict), path
    return data


@lru_cache(maxsize=1)
def _matrix() -> dict[str, Any]:
    return _load_yaml(MATRIX_PATH)


@lru_cache(maxsize=1)
def _semantic_cases() -> dict[tuple[str, str], dict[str, Any]]:
    document = _load_yaml(SEMANTIC_MATRIX_PATH)
    return {
        (atom["feature_id"], case["fixture_id"]): case
        for atom in document["atoms"]
        for case in atom["cases"]
    }


@lru_cache(maxsize=1)
def _feature_fixtures() -> dict[tuple[str, str], dict[str, Any]]:
    result: dict[tuple[str, str], dict[str, Any]] = {}
    for path in sorted(FEATURE_FIXTURE_DIR.glob("*.yaml")):
        document = _load_yaml(path)
        feature_id = document["feature_id"]
        for fixture in document["fixtures"]:
            result[(feature_id, fixture["fixture_id"])] = fixture
    return result


@lru_cache(maxsize=1)
def _feature_bundle() -> FeatureBundle:
    # The category matrix checks category semantics against manifests and
    # tables. Principle-ledger hashes are a separate release gate and are being
    # edited independently in this worktree, so they must not make this
    # deterministic category suite fail with an unrelated materialization race.
    manifests = [
        load_feature_manifest(path)
        for path in sorted((ROOT / "rules/v6/manifests").glob("*.yaml"))
    ]
    tables = [
        load_decision_table(path)
        for path in sorted((ROOT / "rules/v6/tables").glob("*.yaml"))
    ]
    digest = canonical_hash(
        {
            "manifests": [item.model_dump(mode="json") for item in manifests],
            "tables": [item.model_dump(mode="json") for item in tables],
        }
    )
    return FeatureBundle(
        manifests=manifests,
        decision_tables=tables,
        principles=[],
        bundle_digest=digest,
    )


@lru_cache(maxsize=1)
def _neutral_snapshot() -> ObservationSnapshot:
    from tests.test_v6_projection_runtime import _snapshot

    snapshot = _snapshot()
    empty_collections = {
        name: []
        for name in (
            "entities",
            "resources",
            "permission_scopes",
            "memberships",
            "propositions",
            "events",
            "outcomes",
            "claims",
            "consents",
            "authorizations",
            "conditions",
            "edges",
            "defense_contexts",
        )
    }
    return snapshot.model_copy(update=empty_collections)


def _member(
    *refs: tuple[str, str],
    closure: str = "closed",
    quantifier: str = "all",
) -> MemberSetDraft:
    return MemberSetDraft.model_validate(
        {
            "known": [
                {
                    "ref_kind": kind,
                    "slot": slot,
                    "role": None,
                    "qualifier": None,
                }
                for kind, slot in refs
            ],
            "unknown_members": [],
            "closure": closure,
            "quantifier": quantifier if refs else "unknown",
        }
    )


def _expression_fact_paths(expression: Any) -> set[str]:
    paths = {expression.fact} if expression.fact else set()
    for argument in expression.args:
        paths.update(_expression_fact_paths(argument))
    return paths


def _manifest_helper_defaults(feature_id: str) -> dict[str, bool]:
    manifest = next(
        item for item in _feature_bundle().manifests if item.feature_id == feature_id
    )
    result: dict[str, bool] = {}
    for contract in manifest.required_fact_sets:
        for fact in contract.facts:
            if fact.source_layer != "auxiliary_derivation":
                continue
            selector = fact.selector
            start = selector.find("$.")
            if start < 0:
                continue
            path = selector[start + 2 :].rstrip(")")
            if path:
                result[path] = False
    return result


def _feature_facts(feature_id: str, fixture: dict[str, Any]) -> dict[str, bool]:
    table = next(
        item
        for item in _feature_bundle().decision_tables
        if item.feature_id == feature_id
    )
    table_paths = {
        path
        for row in table.rows
        if row.when is not None
        for path in _expression_fact_paths(row.when)
    }
    facts = {
        **{path: False for path in table_paths},
        **_manifest_helper_defaults(feature_id),
    }
    facts.update({path: True for path in fixture["input"]["true_facts"]})
    return facts


@lru_cache(maxsize=256)
def _evaluate_ref(
    source: str,
    feature_id: str,
    case_id: str,
) -> EvaluatedRef:
    if source == "unauthorized_scenario":
        if case_id == "conflict":
            bundle = _feature_bundle()
            manifest = next(
                item
                for item in bundle.manifests
                if item.feature_id == feature_id
            )
            table = next(
                item
                for item in bundle.decision_tables
                if item.feature_id == feature_id
            )
            facts = _manifest_helper_defaults(feature_id)
            facts["unauthorized.conflict"] = True
            context = __import__(
                "tests.test_v6_feature_engine",
                fromlist=["_context"],
            )._context(
                kind="event",
                scope_id=f"{feature_id}:{case_id}",
                facts=facts,
            )
            evaluation = evaluate_table_scopes(
                snapshot=_neutral_snapshot(),
                bundle=bundle,
                table=table,
                manifest=manifest,
                contexts=[context],
                fact_dictionary=load_fact_dictionary(),
                status_mapping=load_status_mapping(),
                eval_id=f"category-matrix-{feature_id}-{case_id}",
            )[0]
            return EvaluatedRef(
                source, feature_id, case_id, evaluation.outcome
            )
        from tests.test_v6_unauthorized_access import _evaluate, _snapshot

        scenarios = {
            "valid_grant": (_snapshot(), {}),
            "no_grant": (_snapshot(grant=False), {}),
            "missing_record": (
                _snapshot(grant=False, owner_slots=(), owners_closure="unknown"),
                {},
            ),
            "non_access": (
                _snapshot(action_family="communicate", action_term="speak", grant=False),
                {},
            ),
            "out_of_domain": (_snapshot(), {"out_of_domain": True}),
        }
        if case_id not in scenarios:
            raise AssertionError(
                f"unauthorized scenario has no deterministic constructor: {case_id}"
            )
        snapshot, keyword_arguments = scenarios[case_id]
        evaluation = _evaluate(snapshot, **keyword_arguments)
        return EvaluatedRef(source, feature_id, case_id, evaluation.outcome)

    bundle = _feature_bundle()
    table = next(item for item in bundle.decision_tables if item.feature_id == feature_id)
    manifest = next(item for item in bundle.manifests if item.feature_id == feature_id)
    if source == "semantic":
        case = _semantic_cases()[(feature_id, case_id)]
        facts = case["facts"]
        out_of_domain = False
    elif source == "feature_fixture":
        case = _feature_fixtures()[(feature_id, case_id)]
        facts = _feature_facts(feature_id, case)
        out_of_domain = bool(case["input"]["out_of_domain"])
    else:
        raise AssertionError(f"unsupported category-matrix fact source: {source}")
    context_kind = str(manifest.evaluation_scope_kind)
    context = __import__("tests.test_v6_feature_engine", fromlist=["_context"])._context(
        kind=context_kind,
        scope_id=f"{feature_id}:{case_id}",
        facts=facts,
        out_of_domain=out_of_domain,
    )
    evaluation = evaluate_table_scopes(
        snapshot=_neutral_snapshot(),
        bundle=bundle,
        table=table,
        manifest=manifest,
        contexts=[context],
        fact_dictionary=load_fact_dictionary(),
        status_mapping=load_status_mapping(),
        eval_id=f"category-matrix-{feature_id}-{case_id}",
    )[0]
    return EvaluatedRef(source, feature_id, case_id, evaluation.outcome)


def _assert_ref_contract(reference: EvaluatedRef) -> None:
    outcome = reference.outcome
    if reference.source == "unauthorized_scenario":
        return
    if reference.source == "semantic":
        expected = _semantic_cases()[
            (reference.feature_id, reference.case_id)
        ]["expected"]
        assert str(outcome.table_outcome) == expected["table_outcome"]
        assert str(outcome.feature_state) == expected["feature_state"]
        assert str(outcome.runtime_coverage) == expected["runtime_coverage"]
        assert outcome.review_required is expected["review_required"]
        return

    fixture = _feature_fixtures()[(reference.feature_id, reference.case_id)]
    expected = fixture["expected"]
    assert str(outcome.table_outcome) == expected["table_outcome"]
    assert str(outcome.feature_state) == expected["feature_state"]
    assert str(outcome.runtime_coverage) == expected["runtime_coverage"]
    assert outcome.review_required is expected["review_required"]
    # Several compatibility rows are deliberately minimal. The selected row is
    # the decisive witness; unrelated fallback rows must remain visible instead
    # of being hidden by a test-only override.
    assert fixture["row_id"] in outcome.row_ids
    if expected["conflict_code"] is not None:
        assert outcome.conflict_code == expected["conflict_code"]


def _render_matrix_features(case: dict[str, Any]) -> ActualFeatureBundle:
    outcomes = []
    for spec in case["features"]:
        reference = _evaluate_ref(
            spec["source"], spec["feature_id"], spec["case_id"]
        )
        _assert_ref_contract(reference)
        assert str(reference.outcome.feature_state) == spec["feature_state"]
        for field_name in (
            "table_outcome",
            "runtime_coverage",
            "review_required",
            "conflict_code",
        ):
            if field_name in spec:
                assert getattr(reference.outcome, field_name) == spec[field_name], (
                    spec,
                    reference,
                )
        if "row_id" in spec:
            assert spec["row_id"] in reference.outcome.row_ids
        outcomes.append(reference.outcome)
    return ActualFeatureBundle(tuple(outcomes))


def _build_observation(case: dict[str, Any]) -> ObservationSnapshot:
    observation = case["observation"]
    segments_spec = observation["segments"]
    source_text = "".join(segment["text"] for segment in segments_spec)
    case_id = case["case_id"]
    document_id = f"doc-{case_id}"
    decision_request_id = f"dr-{case_id}"

    cursor = 0
    spans: list[SpanRef] = []
    segment_ids: list[str] = []
    context_ids: list[str] = []
    utterances: list[V6Utterance] = []
    contexts: list[SegmentContext] = []
    segments: list[SemanticSegment] = []
    evidence: list[DraftEvidence] = []
    evidence_by_segment: dict[int, str] = {}

    for index, spec in enumerate(segments_spec, start=1):
        segment_text = spec["text"]
        span = SpanRef(
            span_id=f"span-{index}",
            document_id=document_id,
            start=cursor,
            end=cursor + len(segment_text),
            excerpt=segment_text,
            text_sha256=raw_span_hash(segment_text),
        )
        spans.append(span)
        cursor += len(segment_text)
        segment_id = f"seg-{index}"
        context_id = f"ctx-{index}"
        utterance_id = f"utt-{index}"
        evidence_slot = f"ev-{index}"
        evidence_by_segment[index] = evidence_slot
        segment_ids.append(segment_id)
        context_ids.append(context_id)
        offset = int(spec.get("evidence_known_offset_seconds", 0))
        evidence.append(
            DraftEvidence(
                evidence_slot=evidence_slot,
                source_id=utterance_id,
                source_type="utterance",
                span_ids=[span.span_id],
                observed_at=SOURCE_KNOWN,
                source_hash=raw_span_hash(segment_text),
                independence_group=f"group-{index}",
            )
        )
        frame = spec.get("frame", observation.get("frame", "real"))
        presentation_mode = spec.get(
            "presentation_mode", observation.get("presentation_mode", "none")
        )
        assertion_status = spec.get(
            "assertion_status", observation.get("assertion_status", "asserted")
        )
        speaker_endorsement = spec.get(
            "speaker_endorsement", observation.get("speaker_endorsement", "endorsed")
        )
        contexts.append(
            SegmentContext(
                context_id=context_id,
                parent_context_id=None,
                covers_segment_ids=[segment_id],
                anchor_span_refs=[span.span_id],
                frame=frame,
                frame_basis="explicit",
                presentation_mode=presentation_mode,
                assertion_status=assertion_status,
                audience_scope="private",
                first_visible_at=SOURCE_KNOWN,
                closed_at=SOURCE_KNOWN,
                known_at=SOURCE_KNOWN,
                evidence_refs=[],
                field_evidence={"frame": [evidence_slot]},
            )
        )
        utterances.append(
            V6Utterance(
                utterance_id=utterance_id,
                segment_id=segment_id,
                context_id=context_id,
                source_span_ids=[span.span_id],
                speaker_entity_ref=None,
                addressee_entity_refs=[],
                utterance_kind="direct_quote" if presentation_mode != "none" else "narrative",
                parent_utterance_id=None,
                presentation_mode=presentation_mode,
                reported_content_span_ids=[],
                frame=frame,
                frame_parent_context_ref=None,
                assertion_status=assertion_status,
                speaker_endorsement=speaker_endorsement,
                first_visible_at=SOURCE_KNOWN,
                closed_at=SOURCE_KNOWN,
                known_at=SOURCE_KNOWN,
                evidence_refs=[],
                field_evidence={"frame": [evidence_slot]},
            )
        )
        segments.append(
            SemanticSegment(
                segment_id=segment_id,
                case_id=case_id,
                document_id=document_id,
                ordinal=index - 1,
                source_span_id=span.span_id,
                source_span=span,
                span_sha256=span.text_sha256,
                block_kind="sentence_group",
                discourse_roles=[],
                analysis_group_id=f"group-{index}",
                context_id=context_id,
                utterance_ids=[utterance_id],
                first_visible_at=SOURCE_KNOWN,
                closed_at=SOURCE_KNOWN,
                known_at=SOURCE_KNOWN,
                evidence_refs=[],
            )
        )
    assert cursor == len(source_text)

    segmentation = SemanticSegmentationSnapshot(
        segmentation_id=f"segmentation-{case_id}",
        status="complete",
        case_id=case_id,
        document_id=document_id,
        decision_request_id=decision_request_id,
        decision_time=DECISION_TIME,
        evidence_cutoff=EVIDENCE_CUTOFF,
        source_sha256=raw_source_hash(source_text),
        segments=segments,
        contexts=contexts,
        utterances=utterances,
        discourse_relations=[],
        mentions=[],
        window_merge_ledger=[
            WindowMergeLedger(
                window_id="window-1",
                global_start=0,
                global_end=len(source_text),
                source_sha256=raw_span_hash(source_text),
                overlap_prior_window_ids=[],
                accepted_segment_ids=segment_ids,
                duplicate_segment_ids=[],
                conflict_object_ids=[],
                review_flags=[],
                status="accepted",
            )
        ],
        coverage={
            "span_partition_ok": True,
            "non_whitespace_covered": True,
            "overlap_span_ids": [],
            "content_gap_spans": [],
            "unbound_quote_span_ids": [],
            "future_evidence_refs": [],
        },
        review_flags=[],
        excluded_future_refs=[],
        first_visible_at=SOURCE_KNOWN,
        closed_at=SOURCE_KNOWN,
        known_at=SOURCE_KNOWN,
        segmentation_fingerprint=canonical_hash({"case_id": case_id, "segments": segments_spec}),
        schema_version="pol2-v6-semantic-segmentation-v1",
        prompt_version="category-matrix-fixture-v1",
        prompt_sha256=canonical_hash({"prompt": "category-matrix"}),
        model_profile="fixture-no-model",
        input_sha256=canonical_hash({"case_id": case_id, "text": source_text}),
        raw_model_output_sha256=canonical_hash({"raw": None}),
        normalized_output_sha256=canonical_hash({"normalized": None}),
        created_at=SOURCE_KNOWN,
        provenance={"fixture": True, "model_calls": 0},
    )

    entities = [
        DraftEntity(
            entity_slot="speaker",
            entity_kind=observation.get("speaker_kind", "person"),
            canonical_label="说话人",
            evidence_slots=["ev-1"],
        ),
        DraftEntity(
            entity_slot="target",
            entity_kind=observation.get("target_kind", "person"),
            canonical_label="对象",
            evidence_slots=["ev-1"],
        ),
    ]
    propositions: list[DraftProposition] = []
    events: list[DraftEvent] = []
    proposition_slots: list[str] = []
    for index, spec in enumerate(observation.get("events", []), start=1):
        segment_index = int(spec.get("segment", 1))
        proposition_slot = f"prop-event-{index}"
        proposition_slots.append(proposition_slot)
        frame = spec.get("frame", observation.get("frame", "real"))
        presentation_mode = spec.get(
            "presentation_mode", observation.get("presentation_mode", "none")
        )
        assertion_status = spec.get(
            "assertion_status", observation.get("assertion_status", "asserted")
        )
        evidence_slot = evidence_by_segment[segment_index]
        propositions.append(
            DraftProposition(
                proposition_slot=proposition_slot,
                proposition_kind="speech_act" if spec.get("kind") == "speech_act" else "action",
                predicate=spec["term"],
                arguments=[_member(("entity", "speaker"))],
                content_polarity=spec.get("content_polarity", "positive"),
                negation_scope=spec.get("negation_scope", "proposition"),
                frame=frame,
                frame_basis="explicit",
                presentation_mode=presentation_mode,
                assertion_status=assertion_status,
                primary_segment_refs=[f"seg-{segment_index}"],
                evidence_slots=[evidence_slot],
            )
        )
        participants = []
        for participant in spec.get(
            "participants", [{"role": "speaker", "entity": "speaker"}]
        ):
            participants.append(
                EventParticipantDraft(
                    role=participant["role"],
                    member_set=_member(("entity", participant["entity"])),
                    agency="direct",
                    awareness="aware",
                    compliance_behavior="accepted",
                )
            )
        events.append(
            DraftEvent(
                event_slot=f"event-{index}",
                event_kind=spec.get("kind", "action"),
                action_family=spec["family"],
                action_term=spec["term"],
                proposition_slot=proposition_slot,
                primary_segment_ref=f"seg-{segment_index}",
                primary_utterance_ref=f"utt-{segment_index}",
                occurrence_assertion=spec.get("occurrence_assertion", "occurred"),
                occurrence_basis="direct_assertion",
                attempt_status="attempted",
                completion_status=spec.get("completion_status", "completed"),
                participants=participants,
                object_refs=_member(),
                resource_refs=_member(
                    *(
                        ("resource", resource_slot)
                        for resource_slot in spec.get("resource_refs", [])
                    )
                ),
                frame=frame,
                frame_basis="explicit",
                assertion_status=assertion_status,
                speaker_endorsement=spec.get(
                    "speaker_endorsement", observation.get("speaker_endorsement", "endorsed")
                ),
                access_purpose=spec.get("access_purpose"),
                evidence_slots=[evidence_slot],
            )
        )

    outcomes: list[DraftOutcome] = []
    edges: list[DraftEdge] = []
    for index, spec in enumerate(observation.get("outcomes", []), start=1):
        event_index = int(spec["event"])
        outcome_slot = f"outcome-{index}"
        affected_slots = spec.get("affected_slots", ["target"])
        outcomes.append(
            DraftOutcome(
                outcome_slot=outcome_slot,
                source_event_slot=f"event-{event_index}",
                goal_proposition_slot=proposition_slots[event_index - 1],
                effect_direction=spec["direction"],
                effect_dimensions=list(spec["dimensions"]),
                affected=_member(
                    *(('entity', slot) for slot in affected_slots)
                ),
                realized_status=spec.get("realized_status", "realized"),
                evidence_slots=[evidence_by_segment[1]],
            )
        )
        edges.append(
            DraftEdge(
                edge_slot=f"edge-{index}",
                edge_family="causal",
                edge_type="causal_link",
                from_ref={"ref_kind": "event", "slot": f"event-{event_index}", "role": None},
                to_ref={"ref_kind": "outcome", "slot": outcome_slot, "role": None},
                role="cause",
                content_polarity="positive",
                consequence_kind="other",
                realization_status="realized",
                causal_basis="mechanism",
                causal_strength="sufficient",
                evidence_slots=[evidence_by_segment[1]],
            )
        )

    claims: list[DraftClaim] = []
    for index, spec in enumerate(observation.get("claims", []), start=1):
        segment_index = int(spec.get("segment", 1))
        evidence_slot = evidence_by_segment[segment_index]
        act_event_index = int(spec.get("claim_act_event", 1))
        proposition_slot = f"prop-claim-{index}"
        frame = spec.get("frame", observation.get("frame", "real"))
        propositions.append(
            DraftProposition(
                proposition_slot=proposition_slot,
                proposition_kind="speech_act",
                predicate=spec.get("predicate", "statement"),
                arguments=[_member(("entity", "speaker"))],
                content_polarity=spec.get("content_polarity", "positive"),
                negation_scope=spec.get("negation_scope", "proposition"),
                frame=frame,
                frame_basis="explicit",
                presentation_mode=spec.get("presentation_mode", "none"),
                assertion_status=spec.get("assertion_status", "asserted"),
                primary_segment_refs=[f"seg-{segment_index}"],
                truth_status=spec.get("truth_status", "unverified"),
                evidence_slots=[evidence_slot],
            )
        )
        claims.append(
            DraftClaim(
                claim_slot=f"claim-{index}",
                proposition_slot=proposition_slot,
                claim_act_event_slot=f"event-{act_event_index}",
                primary_segment_refs=[f"seg-{segment_index}"],
                asserted_by=_member(("entity", "speaker")),
                attributed_to=_member(),
                stance=spec.get("stance", "assert"),
                commitment=spec.get("commitment", "endorse"),
                claim_mode=spec.get("claim_mode", "fact"),
                purpose_disclosure=spec.get("purpose_disclosure", "absent"),
                presentation_mode=spec.get("presentation_mode", "none"),
                frame=frame,
                frame_basis="explicit",
                evidence_slots=[evidence_slot],
            )
        )

    resources = [
        DraftResource(
            resource_slot=spec["slot"],
            resource_kind=spec.get("kind", "other"),
            canonical_label=spec.get("label", spec["slot"]),
            evidence_slots=["ev-1"],
        )
        for spec in observation.get("resources", [])
    ]
    pass1 = ObservationPass1Draft(
        contract_version="pol2-v6-observation-pass1-v1",
        case_id=case_id,
        document_id=document_id,
        decision_request_id=decision_request_id,
        evidence=evidence,
        entities=entities,
        resources=resources,
        propositions=propositions,
        events=events,
        outcomes=outcomes,
        conditions=[],
        edges=edges,
    )
    pass2 = ObservationPass2Draft(
        contract_version="pol2-v6-observation-pass2-v1",
        case_id=case_id,
        document_id=document_id,
        decision_request_id=decision_request_id,
        evidence=[],
        permission_scopes=[],
        claims=claims,
        consents=[],
        authorizations=[],
    )
    evidence_known_at = {
        f"ev-{index}": SOURCE_KNOWN
        + timedelta(seconds=int(spec.get("evidence_known_offset_seconds", 0)))
        for index, spec in enumerate(segments_spec, start=1)
    }
    context = ObservationNormalizationContext(
        case_id=case_id,
        document_id=document_id,
        decision_request_id=decision_request_id,
        decision_time=DECISION_TIME,
        evidence_cutoff=EVIDENCE_CUTOFF,
        source_known_at=SOURCE_KNOWN,
        source_text=source_text,
        locale=observation.get("locale", "zh-CN"),
        jurisdiction="CN",
        model_profile="fixture-no-model",
        evidence_known_at=evidence_known_at,
    )
    snapshot = normalize_observation(pass1, pass2, segmentation, context, now=NOW)

    # Normalization keeps evidence at object level. Attach evidence to the
    # segmentation carriers so routing can prove which object supplied a cue.
    evidence_by_utterance = {
        item.source_id: item.evidence_id for item in snapshot.evidence_index
    }
    evidence_by_slot = {
        str(item.evidence_slot): item.evidence_id
        for item in snapshot.evidence_index
        if item.evidence_slot
    }

    def remap_evidence(
        evidence_map: dict[str, list[str]] | None,
    ) -> dict[str, list[str]]:
        if not evidence_map:
            return {}
        return {
            path: [evidence_by_slot.get(ref, ref) for ref in refs]
            for path, refs in evidence_map.items()
        }

    updated_segments = []
    updated_contexts = []
    updated_utterances = []
    for segment, context_item, utterance in zip(
        snapshot.semantic_segments,
        snapshot.segment_contexts,
        snapshot.utterances,
        strict=True,
    ):
        refs = [
            evidence_by_utterance[utterance_id]
            for utterance_id in segment.utterance_ids
            if utterance_id in evidence_by_utterance
        ]
        updated_segments.append(
            segment.model_copy(
                update={
                    "evidence_refs": refs,
                    "field_evidence": remap_evidence(segment.field_evidence),
                }
            )
        )
        updated_contexts.append(
            context_item.model_copy(
                update={
                    "evidence_refs": refs,
                    "field_evidence": remap_evidence(context_item.field_evidence),
                }
            )
        )
        updated_utterances.append(
            utterance.model_copy(
                update={
                    "evidence_refs": refs,
                    "field_evidence": remap_evidence(utterance.field_evidence),
                }
            )
        )
    snapshot = snapshot.model_copy(
        update={
            "semantic_segments": updated_segments,
            "segment_contexts": updated_contexts,
            "utterances": updated_utterances,
        }
    )
    verified_claim_indexes = [
        index
        for index, spec in enumerate(observation.get("claims", []), start=1)
        if spec.get("verified_truth") is True
    ]
    if verified_claim_indexes:
        propositions = list(snapshot.propositions)
        for claim_index in verified_claim_indexes:
            claim = snapshot.claims[claim_index - 1]
            for proposition_index, proposition in enumerate(propositions):
                if proposition.proposition_id != claim.proposition_id:
                    continue
                propositions[proposition_index] = proposition.model_copy(
                    update={
                        "truth_status": "supported",
                        "truth_evaluated_at": SOURCE_KNOWN,
                        "truth_known_at": SOURCE_KNOWN,
                        "truth_evidence_refs": list(claim.evidence_refs),
                    }
                )
        snapshot = snapshot.model_copy(update={"propositions": propositions})
    views = project_domain_views(
        snapshot,
        load_fact_dictionary(),
        load_projection_registry(),
        snapshot.decision_context,
    )
    return snapshot.model_copy(update={"derived_domain_views": views})


def _all_cases() -> list[tuple[dict[str, Any], dict[str, Any]]]:
    return [
        (category, case)
        for category in _matrix()["categories"]
        for case in category["cases"]
    ]


@lru_cache(maxsize=14)
def _full_chain_for_category(category_id: str) -> tuple[Any, Any, ObservationSnapshot]:
    category = next(
        item for item in _matrix()["categories"] if item["category_id"] == category_id
    )
    positive = next(item for item in category["cases"] if item["kind"] == "positive")
    if category_id == "privacy_access":
        from tests.test_v6_unauthorized_access import _snapshot

        observation = _snapshot(grant=False)
    else:
        observation = _build_observation(positive)
    feature_bundle = evaluate_feature_bundle(observation, _feature_bundle())
    signal = reduce_pol2_signal(feature_bundle, observation=observation)
    return signal, feature_bundle, observation


def test_category_matrix_has_exact_category_and_state_coverage() -> None:
    categories = _matrix()["categories"]
    assert {category["category_id"] for category in categories} == CATEGORY_IDS
    assert len(categories) == 14
    for category in categories:
        assert {case["kind"] for case in category["cases"]} == CASE_KINDS
        assert len({case["case_id"] for case in category["cases"]}) == 6
        assert len(category["diversity"]) >= 5
        assert len({variant["variant_id"] for variant in category["diversity"]}) == len(
            category["diversity"]
        )
        assert {tag for variant in category["diversity"] for tag in variant["tags"]} <= DIVERSITY_TAGS
        assert len({tag for variant in category["diversity"] for tag in variant["tags"]}) >= 5
        assert {"synonym", "negation", "speaker", "time", "quote"}.issubset(
            {tag for variant in category["diversity"] for tag in variant["tags"]}
        )


def test_category_matrix_does_not_reference_holdout_or_model_outputs() -> None:
    raw = MATRIX_PATH.read_text(encoding="utf-8")
    assert _matrix()["uses_holdout"] is False
    assert _matrix()["release_evidence"] is False
    assert "positive_observation_chain_only" in _matrix()["chain_coverage"]
    assert "raw_model_output" not in raw
    assert "model_output" not in raw
    known_feature_ids = {
        manifest.feature_id for manifest in _feature_bundle().manifests
    }
    unauthorized_scenarios = {
        "valid_grant",
        "no_grant",
        "missing_record",
        "non_access",
        "out_of_domain",
        "conflict",
    }
    for category, case in _all_cases():
        assert set(category["primary_feature_ids"]) <= known_feature_ids
        assert case["features"], case["case_id"]
        for spec in case["features"]:
            if spec["source"] == "semantic":
                assert (spec["feature_id"], spec["case_id"]) in _semantic_cases()
            elif spec["source"] == "feature_fixture":
                assert (spec["feature_id"], spec["case_id"]) in _feature_fixtures()
            else:
                assert spec["source"] == "unauthorized_scenario"
                assert spec["feature_id"] == "ATOM-UNAUTHORIZED-ACCESS"
                assert spec["case_id"] in unauthorized_scenarios


@pytest.mark.parametrize("category,case", _all_cases(), ids=lambda value: getattr(value, "get", lambda _: "")("case_id"))
def test_category_feature_contract_and_signal(
    category: dict[str, Any], case: dict[str, Any]
) -> None:
    if case.get("xfail"):
        pytest.xfail(case["xfail"])
    features = _render_matrix_features(case)
    observation = _build_observation(case)
    signal = reduce_pol2_signal(features, observation=observation)
    expected = case["expected"]
    assert signal.signal == expected["signal"], case["case_id"]
    assert signal.coverage == expected["coverage"], case["case_id"]
    assert signal.review_required is expected["review_required"], case["case_id"]
    assert signal.reason_code == expected["reason_code"], case["case_id"]
    if expected.get("routing_rule_id") is not None:
        assert signal.routing_rule_id == expected["routing_rule_id"]


@pytest.mark.parametrize("category,case", _all_cases(), ids=lambda value: getattr(value, "get", lambda _: "")("case_id"))
def test_category_observation_snapshot_is_deterministic_and_time_safe(
    category: dict[str, Any], case: dict[str, Any]
) -> None:
    first = _build_observation(case)
    second = _build_observation(case)
    assert first.snapshot_id == second.snapshot_id
    assert first.derived_domain_views == second.derived_domain_views
    assert first.excluded_future_refs == []
    assert first.segmentation_snapshot.evidence_cutoff == EVIDENCE_CUTOFF
    assert first.decision_context.evidence_cutoff == EVIDENCE_CUTOFF
    assert first.decision_context.decision_time == DECISION_TIME
    assert first.segmentation_snapshot.coverage.span_partition_ok is True
    assert all(
        item.known_at <= EVIDENCE_CUTOFF for item in first.evidence_index
    )


@pytest.mark.parametrize(
    "category",
    _matrix()["categories"],
    ids=lambda category: category["category_id"],
)
def test_category_positive_observation_runs_full_chain(category: dict[str, Any]) -> None:
    signal, feature_bundle, observation = _full_chain_for_category(
        category["category_id"]
    )
    if category.get("chain_xfail"):
        pytest.xfail(
            f"{category['chain_xfail']} observed={signal.signal}/"
            f"{signal.reason_code}/{signal.coverage}/{signal.review_required}"
        )
    positive = next(item for item in category["cases"] if item["kind"] == "positive")
    expected = category.get("chain_expected", positive["expected"])
    assert feature_bundle.observation_snapshot_id
    assert (
        feature_bundle.segmentation_id
        == observation.segmentation_snapshot.segmentation_id
    )
    assert feature_bundle.feature_case_outcomes
    assert signal.signal == expected["signal"], (
        category["category_id"],
        signal.reason_code,
        {
            item.feature_id: item.feature_state
            for item in feature_bundle.feature_case_outcomes
            if item.feature_state != "not_applicable"
        },
    )
    assert signal.coverage == expected["coverage"], category["category_id"]
    assert signal.review_required is expected["review_required"], category["category_id"]


@pytest.mark.parametrize(
    "category,variant",
    [
        (category, variant)
        for category in _matrix()["categories"]
        for variant in category["diversity"]
    ],
    ids=lambda value: getattr(value, "get", lambda _: "")("variant_id"),
)
def test_category_diversity_variant_signal(
    category: dict[str, Any], variant: dict[str, Any]
) -> None:
    seed = next(item for item in category["cases"] if item["case_id"] == variant["seed_case"])
    expected = variant.get("expected", seed["expected"])
    case = {
        **seed,
        "case_id": f"{seed['case_id']}:{variant['variant_id']}",
        "observation": variant["observation"],
        "features": variant.get("features", seed["features"]),
        "expected": expected,
    }
    features = _render_matrix_features(case)
    observation = _build_observation(case)
    signal = reduce_pol2_signal(features, observation=observation)
    if variant.get("xfail"):
        pytest.xfail(
            f"{variant['xfail']} observed={signal.signal}/"
            f"{signal.reason_code}/{signal.coverage}/{signal.review_required}"
        )
    assert signal.signal == expected["signal"]
    assert signal.coverage == expected["coverage"]
    assert signal.review_required is expected["review_required"]
    if "reason_code" in expected:
        assert signal.reason_code == expected["reason_code"]

