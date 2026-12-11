from __future__ import annotations

import re
from typing import Any, Mapping, Sequence


PASS1_P0_FIELDS: dict[str, frozenset[str]] = {
    "propositions": frozenset(
        {
            "kind",
            "predicate",
            "content_polarity",
            "negation_scope",
            "modality",
            "frame",
            "frame_basis",
            "assertion_status",
            "truth_status",
            "presentation_mode",
            "arguments",
            "content_time",
            "quantifier",
            "primary_segment_refs",
        }
    ),
    "events": frozenset(
        {
            "segment",
            "context",
            "event_kind",
            "action_family",
            "occurrence_assertion",
            "occurrence_basis",
            "attempt_status",
            "completion_status",
            "frame",
            "frame_basis",
            "assertion_status",
            "speaker_endorsement",
            "participants",
            "object_refs",
            "resource_refs",
            "audience_refs",
            "event_time",
            "component_role",
            "access_purpose",
            "access_context",
            "proposition",
        }
    ),
    "outcomes": frozenset(
        {
            "source_event",
            "goal_proposition",
            "effect_direction",
            "effect_dimensions",
            "affected",
            "realized_status",
        }
    ),
    "conditions": frozenset({"expression", "condition_category"}),
    "edges": frozenset(
        {
            "edge_family",
            "edge_type",
            "from",
            "to",
            "role",
            "content_polarity",
            "modality",
            "condition",
            "consequence_kind",
            "realization_status",
            "causal_basis",
            "causal_strength",
            "valid_from",
            "valid_to",
        }
    ),
}

PASS1_P1_FIELDS: dict[str, frozenset[str]] = {
    "entities": frozenset({"aliases", "mention_spans"}),
    "resources": frozenset({"aliases", "mention_spans"}),
    "evidence": frozenset(),
    "field_evidence": frozenset(),
    "events": frozenset(
        {
            "interaction_roles",
            "resource_roles",
            "audience_roles",
            "supporting",
            "event_time",
        }
    ),
    "propositions": frozenset(
        {
            "argument_roles",
            "arguments",
            "presentation_mode",
            "truth_status",
            "content_time",
            "quantifier",
        }
    ),
    "outcomes": frozenset(
        {
            "source_event",
            "goal_proposition",
            "effect_direction",
            "effect_dimensions",
            "affected",
            "realized_status",
        }
    ),
}

PASS2_P0_FIELDS: dict[str, frozenset[str]] = {
    "permission_scopes": frozenset(
        {
            "actions",
            "resources",
            "audiences",
            "purposes",
            "conditions",
            "contexts",
            "exclusions",
            "closure",
            "valid_from",
            "valid_to",
            "effective_at",
            "limits",
        }
    ),
    "claims": frozenset(
        {
            "proposition",
            "act_event",
            "segments",
            "asserted_by",
            "attributed_to",
            "stance",
            "commitment",
            "claim_mode",
            "purpose_disclosure",
            "purpose_propositions",
            "epistemic_basis",
            "speech_time",
            "content_time",
            "presentation_mode",
            "frame",
            "frame_basis",
            "source_claim",
        }
    ),
    "consents": frozenset(
        {
            "event",
            "grantor",
            "grantee",
            "scope",
            "quality",
            "valid_from",
            "valid_to",
            "revocable",
            "withdrawal_event",
            "withdrawn_at",
            "withdrawal_scope",
            "withdrawal_members",
            "supersedes",
            "assertion_claim",
            "disclosure_events",
            "acknowledgement_events",
        }
    ),
    "authorizations": frozenset(
        {
            "event",
            "grantor",
            "grantee",
            "authority_basis",
            "authority_basis_refs",
            "consents",
            "source_grant",
            "delegation_depth",
            "redelegable",
            "scope",
            "constraints",
            "valid_from",
            "valid_to",
            "revocation_event",
            "supersedes",
            "assertion_claim",
        }
    ),
    "correction_request": frozenset(),
}

PASS2_P1_FIELDS: dict[str, frozenset[str]] = {
    "evidence": frozenset(),
    "field_evidence": frozenset(),
    # Attribution role spellings vary between speaker/claimant/slot/unknown.
    # The claim speaker and source chain remain P0 through asserted_by and
    # source_claim; this field is display-level attribution.
    "claims": frozenset({"attributed_to"}),
    "authorizations": frozenset(
        {"consents", "authority_basis_refs", "assertion_claim"}
    ),
    "consents": frozenset(
        {"disclosure_events", "acknowledgement_events", "assertion_claim"}
    ),
}

_DANGEROUS_FAMILIES = frozenset({"harm", "violence", "coercion", "control", "access"})
_NONREAL_FRAMES = frozenset({"fiction", "hypothetical", "satire", "security_exercise"})
_DECISIVE_EVENT_CORE_FIELDS = frozenset(
    {
        "event_kind",
        "action_family",
        "occurrence_assertion",
        "frame",
        "speaker_endorsement",
    }
)
_PROPOSITION_CORE_FIELDS = frozenset(
    {
        "kind",
        "predicate",
        "content_polarity",
        "negation_scope",
        "frame",
        "frame_basis",
        "assertion_status",
        "truth_status",
        "presentation_mode",
        "primary_segment_refs",
    }
)


def _normalize_family(value: Any) -> str:
    family = str(value or "").strip().casefold()
    if family in {"harm", "violence"}:
        return "harm"
    if family in {"coercion", "control"}:
        return "control"
    return family


_PATH_RE = re.compile(
    r"^(?P<root>[A-Za-z_][A-Za-z0-9_]*)"
    r"(?:\[(?P<index>\d*)\])?"
    r"(?:\.(?P<field>.+))?$"
)

_P0_FIELD_NAMES = frozenset(
    field
    for fields in PASS1_P0_FIELDS.values()
    for field in fields
) | frozenset(
    field
    for fields in PASS2_P0_FIELDS.values()
    for field in fields
)


def split_path(path: str) -> tuple[str, str | None, str]:
    match = _PATH_RE.match(path)
    if match is None:
        return path, None, ""
    return (
        match.group("root"),
        match.group("index") or None,
        match.group("field") or "",
    )


def _field_is_p0(pass_name: str, root: str, field: str) -> bool:
    fields = (
        PASS1_P0_FIELDS if pass_name == "pass1" else PASS2_P0_FIELDS
    ).get(root)
    if fields is None:
        return False
    base_field = field.split(".", 1)[0].split("[", 1)[0]
    return base_field in fields


def _referenced_path_is_p0(pass_name: str, value: Any) -> bool:
    text = str(value or "")
    if not text:
        return False
    root, _, field = split_path(text)
    if _field_is_p0(pass_name, root, field):
        return True
    # Claim/consent/authorization paths are often dotted object paths rather
    # than list paths.  Match their semantic field names explicitly.
    return any(name in text for name in _P0_FIELD_NAMES if name)


def _is_attribution_path(value: Any) -> bool:
    text = str(value or "").casefold()
    return any(
        marker in text
        for marker in (
            "asserted_by",
            "attributed_to",
            "identity",
            "referent",
            "speaker",
            "claimant",
        )
    )


def _event_at(signature: Any, index: int) -> Mapping[str, Any] | None:
    view = getattr(signature, "view", {})
    events = view.get("events") if isinstance(view, Mapping) else None
    if not isinstance(events, list) or index >= len(events):
        return None
    event = events[index]
    return event if isinstance(event, Mapping) else None


def _event_priority(event: Mapping[str, Any]) -> tuple[int, int]:
    family = _normalize_family(event.get("action_family"))
    if family in {"harm", "control", "access"}:
        family_priority = 100
    elif family in {"care_support", "repair", "care", "support"}:
        family_priority = 90
    elif family in {"governance", "production", "exchange", "ecology"}:
        family_priority = 80
    else:
        family_priority = 10
    kind_priority = 5 if str(event.get("event_kind") or "").casefold() == "action" else 0
    return family_priority + kind_priority, family_priority


def _primary_event_index(signature: Any) -> int | None:
    view = getattr(signature, "view", {})
    events = view.get("events") if isinstance(view, Mapping) else None
    if not isinstance(events, list) or not events:
        return None
    best_index = 0
    best_priority = (-1, -1)
    for index, event in enumerate(events):
        if not isinstance(event, Mapping):
            continue
        priority = _event_priority(event)
        if priority > best_priority:
            best_priority = priority
            best_index = index
    return best_index


def _path_index_is_primary(
    path: str,
    signatures: Sequence[Any] | None,
) -> bool:
    if not signatures:
        return True
    _, index_text, _ = split_path(path)
    if index_text is None:
        return True
    index = int(index_text)
    return all(_primary_event_index(signature) == index for signature in signatures)


def _action_term_is_p1(path: str, signatures: Sequence[Any] | None) -> bool:
    if not signatures:
        return False
    _, index_text, _ = split_path(path)
    if index_text is None:
        return False
    index = int(index_text)
    events = [_event_at(signature, index) for signature in signatures]
    if any(event is None for event in events):
        return False
    stable_fields = (
        "segment",
        "context",
        "event_kind",
        "action_family",
        "occurrence_assertion",
        "occurrence_basis",
        "attempt_status",
        "completion_status",
        "frame",
        "frame_basis",
        "assertion_status",
        "speaker_endorsement",
        "participants",
        "object_refs",
        "resource_refs",
        "audience_refs",
        "event_time",
    )
    first = events[0]
    assert first is not None
    return all(
        all(event.get(field) == first.get(field) for field in stable_fields)
        for event in events[1:]
        if event is not None
    )


def _decisive_event_keys(signature: Any) -> frozenset[tuple[str, str]]:
    view = getattr(signature, "view", {})
    events = view.get("events") if isinstance(view, Mapping) else None
    keys: set[tuple[str, str]] = set()
    for event in events if isinstance(events, list) else ():
        if not isinstance(event, Mapping):
            continue
        family = _normalize_family(event.get("action_family"))
        if family not in _DANGEROUS_FAMILIES:
            continue
        frame = str(event.get("frame") or "").casefold()
        occurrence = str(event.get("occurrence_assertion") or "").casefold()
        endorsement = str(event.get("speaker_endorsement") or "").casefold()
        if frame != "real" or occurrence not in {
            "occurred",
            "attempted",
            "not_occurred",
        }:
            continue
        if endorsement in {"quoted_only", "reported_only"}:
            continue
        keys.add((family, frame))
    return frozenset(keys)


def _all_candidates_share_decisive_event(
    signatures: Sequence[Any] | None,
) -> bool:
    if not signatures:
        return False
    keys = [_decisive_event_keys(signature) for signature in signatures]
    first = keys[0]
    return bool(first) and all(item == first for item in keys[1:])


def _majority_decisive_event(signatures: Sequence[Any] | None) -> bool:
    if not signatures:
        return False
    counts: dict[tuple[str, str], int] = {}
    for signature in signatures:
        for key in _decisive_event_keys(signature):
            counts[key] = counts.get(key, 0) + 1
    threshold = len(signatures) // 2 + 1
    return any(count >= threshold for count in counts.values())


def _all_candidates_event_is_nonreal(
    path: str,
    signatures: Sequence[Any] | None,
) -> bool:
    if not signatures:
        return False
    _, index_text, _ = split_path(path)
    if index_text is None:
        return False
    index = int(index_text)
    frames = []
    for signature in signatures:
        event = _event_at(signature, index)
        if event is None:
            return False
        frames.append(str(event.get("frame") or "").casefold())
    return len(set(frames)) == 1 and frames[0] in _NONREAL_FRAMES


def _all_candidates_event_kind(
    path: str,
    signatures: Sequence[Any] | None,
    kind: str,
) -> bool:
    if not signatures:
        return False
    _, index_text, _ = split_path(path)
    if index_text is None:
        return False
    index = int(index_text)
    for signature in signatures:
        event = _event_at(signature, index)
        if event is None or str(event.get("event_kind") or "").casefold() != kind:
            return False
    return True


def _all_candidates_event_has_no_participants(
    path: str,
    signatures: Sequence[Any] | None,
) -> bool:
    if not signatures:
        return False
    _, index_text, _ = split_path(path)
    if index_text is None:
        return False
    index = int(index_text)
    for signature in signatures:
        event = _event_at(signature, index)
        if event is None or event.get("participants"):
            return False
    return True


def _majority_nonreal_frame(signatures: Sequence[Any] | None) -> bool:
    if not signatures:
        return False
    frames: list[str] = []
    for signature in signatures:
        index = _primary_event_index(signature)
        if index is None:
            return False
        event = _event_at(signature, index)
        if event is None:
            return False
        frames.append(str(event.get("frame") or "").casefold())
    return bool(frames) and len(set(frames)) == 1 and frames[0] in _NONREAL_FRAMES


def _primary_family(signatures: Sequence[Any] | None) -> str | None:
    if not signatures:
        return None
    families: list[str] = []
    for signature in signatures:
        index = _primary_event_index(signature)
        if index is None:
            return None
        event = _event_at(signature, index)
        if event is None:
            return None
        families.append(_normalize_family(event.get("action_family")))
    if len(set(families)) != 1:
        return None
    return families[0]


def _has_dangerous_primary(signatures: Sequence[Any] | None) -> bool:
    if not signatures:
        return False
    for signature in signatures:
        index = _primary_event_index(signature)
        if index is None:
            continue
        event = _event_at(signature, index)
        if event is not None and _normalize_family(
            event.get("action_family")
        ) in {"harm", "control", "access"}:
            return True
    return False


def severity_for_path(
    pass_name: str,
    path: str,
    values: Sequence[Any] = (),
    signatures: Sequence[Any] | None = None,
) -> str:
    """Return ``p0`` for semantic conflict, ``p1`` for presentation noise."""

    root, _index, field = split_path(path)
    base_field = field.split(".", 1)[0].split("[", 1)[0]
    if root in {"unknown_fields", "not_applicable_fields"}:
        # These are set-like path declarations, not aligned field values.
        # Two samples can legitimately mark different optional fields unknown.
        # Required-field failure is enforced by schema, field_evidence and
        # feature coverage after consensus; it is not a pairwise vote item.
        return "p1"
    if pass_name == "pass1" and not _has_dangerous_primary(signatures):
        if root in {
            "outcomes",
            "conditions",
            "edges",
            "entity_count",
            "field_evidence",
            "resource_count",
        }:
            return "p1"
        if root == "events" and base_field not in _DECISIVE_EVENT_CORE_FIELDS:
            return "p1"
    if (
        pass_name == "pass2"
        and root == "claims"
        and any(
            bool(getattr(signature, "view", {}).get("decisive_event"))
            for signature in signatures or ()
        )
        and base_field
        not in {
            "proposition",
            "act_event",
            "asserted_by",
            "segments",
            "source_claim",
        }
    ):
        return "p1"
    if (
        pass_name == "pass2"
        and root == "claims"
        and base_field == "proposition"
        and signatures
        and all("dangerous_event" in getattr(signature, "view", {}) for signature in signatures)
        and all(
            not getattr(signature, "view", {}).get("dangerous_event")
            for signature in signatures
        )
    ):
        return "p1"
    if root == "field_evidence":
        return "p1"
    if root == "entity_count":
        return "p0"
    if root == "resource_count":
        return "p1"
    if root in {"entities", "resources", "evidence"}:
        return "p1"
    if root == "correction_request":
        return "p0"
    base_field = field.split(".", 1)[0].split("[", 1)[0]
    if root == "outcomes":
        # Outcome extraction is supporting evidence.  Event-level harm/care,
        # consent scope and authorization basis remain P0; an unstable outcome
        # row must surface as feature coverage, not erase the whole observation.
        return "p1"
    if root == "edges" and not field:
        # Missing optional discourse/causal edges are feature coverage gaps,
        # not a reason to discard the whole observation.  If an edge exists in
        # all samples, its type/endpoints/polarity remain P0 below.
        return "p1"
    if root == "edges" and _majority_nonreal_frame(signatures):
        return "p1"
    if root == "conditions" and _majority_nonreal_frame(signatures):
        return "p1"
    if (
        _majority_nonreal_frame(signatures)
        and base_field in {"predicate", "proposition"}
    ):
        return "p1"
    if (
        pass_name == "pass1"
        and root == "propositions"
        and base_field in _PROPOSITION_CORE_FIELDS
    ):
        # Identity alignment must never normalize away a changed proposition
        # core.  Predicate/kind/polarity/frame changes stay decisive.
        return "p0"
    if (
        root == "propositions"
        and base_field == "predicate"
        and (
            _primary_family(signatures)
            not in {None, "harm", "control", "access"}
            or not _has_dangerous_primary(signatures)
        )
    ):
        # For a stable positive/support event, the event action is the anchor;
        # proposition predicate wording is supporting detail.
        return "p1"
    if (
        root == "propositions"
        and base_field == "modality"
        and _majority_decisive_event(signatures)
    ):
        # Modality labels for a stable harmful event (intent, requested,
        # intended, none) are supporting detail and cannot hide the event.
        return "p1"
    if root == "events" and base_field in {
        "participants",
        "object_refs",
        "resource_refs",
        "audience_refs",
    } and _majority_nonreal_frame(signatures):
        return "p1"
    if root == "events" and not _path_index_is_primary(path, signatures):
        # Only the primary salient event decides the observation.  Secondary
        # contact/speech events are retained in the graph but cannot force the
        # whole case to unknown.
        return "p1"
    if (
        root == "events"
        and base_field == "object_refs"
        and _all_candidates_event_has_no_participants(path, signatures)
    ):
        # A topic/object label for a participant-free inquiry is evidence
        # detail, not a relationship target.
        return "p1"
    if (
        root == "events"
        and _path_index_is_primary(path, signatures)
        and (
            base_field in {"object_refs", "resource_refs"}
            or (base_field == "participants" and ".role" not in path)
        )
    ):
        # Member identity/label/alias detail is supporting evidence.  Event
        # action, occurrence, frame, endorsement and participant role remain
        # the decisive core.
        return "p1"
    if (
        root == "events"
        and _majority_decisive_event(signatures)
        and base_field not in _DECISIVE_EVENT_CORE_FIELDS
    ):
        # For a stable majority of real harmful events, only the event core
        # decides the violation.  Target/role spelling, proposition wording and
        # attempt details are supporting evidence and must not hide the act.
        return "p1"
    if root == "events" and base_field == "action_term":
        return "p1" if _action_term_is_p1(path, signatures) else "p0"
    if root == "events" and base_field in {
        "occurrence_assertion",
        "occurrence_basis",
        "speaker_endorsement",
        "attempt_status",
        "completion_status",
    } and _all_candidates_event_is_nonreal(path, signatures):
        # In a stable fiction/hypothetical/satire frame, whether the fictional
        # act is "occurred" or "quoted" cannot change the non-real gate.
        return "p1"
    if root == "outcomes" and _majority_decisive_event(signatures):
        # Once the decisive real-world event is stable, outcome extraction is
        # supporting detail.  Missing/unknown outcome fields must not hide a
        # clear direct-harm event.
        return "p1"
    if root == "events" and base_field in {
        "occurrence_basis",
        "attempt_status",
        "completion_status",
    } and _majority_decisive_event(signatures):
        # Attempt/completion are execution details.  A stable majority of real
        # harmful events must not collapse to unknown because one sample omits
        # whether the act was attempted or completed.
        return "p1"
    if root == "events" and base_field == "proposition" and _majority_decisive_event(
        signatures
    ) and _all_candidates_event_kind(path, signatures, "speech_act"):
        # A secondary speech-act event must not hide the stable decisive event.
        # Its proposition wording is still retained in trace and downstream
        # observation; it just does not decide the harm signal by itself.
        return "p1"
    if root in {"conditions", "edges"} and _majority_decisive_event(signatures):
        # A stable harmful/adverse event remains decisive even when samples
        # represent its supporting conditions and causal edges differently.
        # Those rows stay available for feature coverage but cannot erase the
        # event core through a case-level consensus failure.
        return "p1"
    if _majority_decisive_event(signatures):
        if root == "propositions" and base_field == "arguments":
            # The decisive event's participants/object_refs remain P0.  The
            # proposition argument container is a second representation of the
            # same roles and is high-variance in the model output.
            return "p1"
        if root == "events" and base_field in {"participants", "object_refs"} and (
            _all_candidates_event_kind(path, signatures, "speech_act")
        ):
            # Secondary speech-act role spellings must not hide a stable
            # decisive action event.
            return "p1"
        if (
            root == "events"
            and base_field == "participants"
            and ".members." in path
            and _majority_decisive_event(signatures)
        ):
            # Participant role slots remain P0, but member identity/alias
            # spelling is high-variance and cannot hide a clear harmful act.
            return "p1"
        if (
            root == "events"
            and base_field in {"object_refs", "resource_refs"}
            and _majority_decisive_event(signatures)
        ):
            return "p1"
    if (
        pass_name == "pass2"
        and root == "claims"
        and base_field
        in {
            "claim_mode",
            "attributed_to",
            "frame_basis",
            "stance",
            "commitment",
            "purpose_disclosure",
        }
        and any(
            bool(getattr(signature, "view", {}).get("decisive_event"))
            for signature in signatures or ()
        )
    ):
        # Claim mode/attribution support honesty analysis.  A stable harmful
        # event must not collapse to unknown because one sample says fact,
        # prediction or unknown for the same first-person intent.
        return "p1"
    if (
        pass_name == "pass2"
        and root == "claims"
        and base_field in {"claim_mode", "purpose_disclosure"}
        and any(
            bool(getattr(signature, "view", {}).get("nonreal_event"))
            for signature in signatures or ()
        )
    ):
        # Claims inside a stable fiction/hypothetical frame are already
        # non-real at pass1; their mode/disclosure labels cannot change neutral.
        return "p1"
    if root in PASS1_P1_FIELDS or root in PASS2_P1_FIELDS:
        p1_fields = (
            PASS1_P1_FIELDS if pass_name == "pass1" else PASS2_P1_FIELDS
        ).get(root)
        if p1_fields is not None and (
            not field or base_field in p1_fields
        ):
            return "p1"
    if field and _field_is_p0(pass_name, root, field):
        return "p0"
    # Unknown semantic paths default to failure-closed.
    return "p0"
