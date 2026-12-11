from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .contracts import FactNamespace, canonical_hash
from .fact_dictionary import FactDictionary, load_fact_dictionary
from .feature_contract import FeatureContract, rule_versions_for_row_ids
from .feature_engine import (
    FeatureCaseOutcome,
    FeatureCaseProof,
    FeatureEvaluationBundle,
    FeatureProof,
    FeatureScopeOutcome,
    evaluate_feature_bundle,
)
from .feature_helper_facts import collect_helper_facts
from .feature_manifest import (
    PRINCIPLE_LEDGER_PATH,
    FeatureBundle,
    feature_bundle_digest,
    load_principle_ledger,
)
from .observation_contracts import ObservationSnapshot
from .observation_review import ReviewSeverity, aggregate_review_state


@dataclass(frozen=True)
class ProofReplayIssue:
    code: str
    proof_id: str | None
    message: str
    field_path: str | None = None
    fact_id: str | None = None


@dataclass(frozen=True)
class ProofReplayReport:
    bundle_id: str
    inspected_proofs: int
    inspected_field_refs: int
    issues: list[ProofReplayIssue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues

    def model_dump(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "bundle_id": self.bundle_id,
            "inspected_proofs": self.inspected_proofs,
            "inspected_field_refs": self.inspected_field_refs,
            "issues": [
                {
                    "code": issue.code,
                    "proof_id": issue.proof_id,
                    "message": issue.message,
                    "field_path": issue.field_path,
                    "fact_id": issue.fact_id,
                }
                for issue in self.issues
            ],
        }


_OBJECT_COLLECTIONS: tuple[tuple[str, str], ...] = (
    ("claims", "claim_id"),
    ("events", "event_id"),
    ("propositions", "proposition_id"),
    ("outcomes", "outcome_id"),
    ("resources", "resource_id"),
    ("entities", "entity_id"),
    ("consents", "consent_id"),
    ("authorizations", "grant_id"),
    ("permission_scopes", "permission_scope_id"),
    ("memberships", "membership_id"),
    ("conditions", "condition_id"),
    ("edges", "edge_id"),
    ("documents", "document_id"),
    ("document_sets", "document_set_id"),
)


def _as_mapping(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="python")
    return value


def _resolve_path(value: Any, path: str) -> tuple[bool, Any]:
    normalized = path[2:] if path.startswith("$.") else path
    normalized = normalized.removesuffix(".*")
    if normalized in {"", "payload"}:
        return True, _as_mapping(value)
    parts = tuple(segment.replace("[*]", "") for segment in normalized.split(".") if segment)

    def walk(current: Any, remaining: tuple[str, ...]) -> tuple[bool, Any]:
        current = _as_mapping(current)
        if not remaining:
            return True, current
        segment, *tail = remaining
        if isinstance(current, Mapping):
            if segment not in current:
                return False, None
            return walk(current[segment], tuple(tail))
        if isinstance(current, Sequence) and not isinstance(current, (str, bytes)):
            if not current:
                return True, []
            if segment.isdigit():
                index = int(segment)
                if index >= len(current):
                    return False, None
                return walk(current[index], tuple(tail))
            for item in current:
                found, result = walk(item, remaining)
                if found:
                    return True, result
        return False, None

    return walk(value, parts)


def _view_field_path(path: str, view_id: str) -> str:
    prefix = f"domain_view.{view_id}."
    if path.startswith(prefix):
        return path[len(prefix) :]
    prefix = f"{view_id}."
    if path.startswith(prefix):
        return path[len(prefix) :]
    return path.removeprefix("payload.")


def _view_facts(snapshot: ObservationSnapshot) -> dict[str, list[tuple[str, Any, Any]]]:
    result: dict[str, list[tuple[str, Any, Any]]] = {}
    for view_id in snapshot.derived_domain_views.__class__.model_fields:
        container = getattr(snapshot.derived_domain_views, view_id)
        result[view_id] = [
            (fact.fact_id, fact, container) for fact in container.facts
        ]
    return result


def _shared_objects(snapshot: ObservationSnapshot) -> dict[str, tuple[str, Any]]:
    objects: dict[str, tuple[str, Any]] = {}
    for collection_name, id_field in _OBJECT_COLLECTIONS:
        for item in getattr(snapshot, collection_name, ()):
            object_ref = str(getattr(item, id_field, ""))
            if object_ref:
                objects[object_ref] = (collection_name, item)
    return objects


def _contract_fact_ids(contracts: Sequence[FeatureContract]) -> dict[str, set[str]]:
    return {
        contract.feature_id: {
            fact.fact_id
            for required_set in contract.manifest.required_fact_sets
            for fact in required_set.facts
        }
        for contract in contracts
    }


def _canonical_selector_path(selector: str) -> str | None:
    value = selector.removesuffix(".*")
    if value.startswith("ref("):
        prefix, separator, rest = value.partition(", field=$.")
        if not separator or not prefix.startswith("ref("):
            return None
        type_name = prefix.removeprefix("ref(")
        field_path = rest.removesuffix(")")
        if type_name == "feature_helper_facts":
            return field_path
        return f"shared.{type_name}.{field_path}"
    return value


def _allowed_paths_by_ref(
    dictionary: FactDictionary,
) -> dict[str, tuple[str, ...]]:
    paths: dict[str, set[str]] = {}
    for entry in dictionary.entries:
        canonical = _canonical_selector_path(entry.selector)
        if canonical is None:
            continue
        paths.setdefault(entry.fact_id, set()).add(entry.fact_id)
        paths.setdefault(entry.selector, set()).add(entry.fact_id)
        paths.setdefault(entry.fact_id, set()).add(canonical)
        paths.setdefault(entry.selector, set()).add(canonical)
    return {key: tuple(sorted(values)) for key, values in paths.items()}


def _contract_paths_by_feature(
    contracts: Sequence[FeatureContract],
) -> dict[str, tuple[str, ...]]:
    return {
        contract.feature_id: tuple(
            sorted(
                {
                    canonical
                    for required_set in contract.manifest.required_fact_sets
                    for fact in required_set.facts
                    if (canonical := _canonical_selector_path(fact.selector))
                    is not None
                }
            )
        )
        for contract in contracts
    }


def _paths_match(actual: str, allowed: str) -> bool:
    normalized_actual = actual.removesuffix(".*").replace("[*]", "")
    normalized_allowed = allowed.removesuffix(".*").replace("[*]", "")
    return normalized_actual == normalized_allowed


def _proof_covers_contract(
    *,
    proof: FeatureProof,
    contract: FeatureContract,
    coverage_result: Any,
    coverage_input: Any,
) -> list[str]:
    missing = {
        item.removesuffix(".*").replace("[*]", "")
        for item in coverage_result.missing_required
    }
    actual_paths = [
        path.removesuffix(".*").replace("[*]", "")
        for field_ref in proof.field_refs
        for path in field_ref.field_paths
    ]
    present_fact_ids = {
        state.fact_id
        for state in (coverage_input.source_states if coverage_input else ())
        if str(state.state) == "present"
    }
    present_selectors = {
        state.selector
        for state in (coverage_input.source_states if coverage_input else ())
        if str(state.state) == "present"
    }
    missing_from_proof: list[str] = []
    for required_set in contract.manifest.required_fact_sets:
        for fact in required_set.facts:
            canonical = _canonical_selector_path(fact.selector)
            if canonical is None:
                continue
            normalized = canonical.removesuffix(".*").replace("[*]", "")
            if any(_paths_match(normalized, item) for item in missing):
                continue
            if (
                fact.fact_id not in present_fact_ids
                and fact.selector not in present_selectors
            ):
                # A required contract slot can resolve as optional_missing when
                # a not-applicable domain view has a typed-observation fallback.
                # Only facts that actually resolved to present must be proven.
                continue
            if not any(_paths_match(item, normalized) for item in actual_paths):
                if fact.required:
                    missing_from_proof.append(fact.fact_id)
    return missing_from_proof


def _known_helper_fact_ids() -> set[str]:
    return {
        f"derived.helper.{fact}"
        for fact in collect_helper_facts()
    }


def _is_known_helper_ref(fact_id: str, known_helpers: set[str]) -> bool:
    if fact_id in known_helpers:
        return True
    prefix = "ref(feature_helper_facts, field=$."
    if not fact_id.startswith(prefix) or not fact_id.endswith(")"):
        return False
    helper_path = fact_id[len(prefix) : -1]
    return f"derived.helper.{helper_path}" in known_helpers


def _append(
    issues: list[ProofReplayIssue],
    code: str,
    proof: (
        FeatureProof
        | FeatureScopeOutcome
        | FeatureCaseOutcome
        | FeatureCaseProof
        | None
    ),
    message: str,
    *,
    field_path: str | None = None,
    fact_id: str | None = None,
) -> None:
    issues.append(
        ProofReplayIssue(
            code=code,
            proof_id=_issue_reference_id(proof),
            message=message,
            field_path=field_path,
            fact_id=fact_id,
        )
    )


def _issue_reference_id(item: Any) -> str | None:
    if item is None:
        return None
    if hasattr(item, "proof_id"):
        value = getattr(item, "proof_id", None)
        return value if isinstance(value, str) and value else None
    for attribute in (
        "support_id",
        "manifest_id",
        "coverage_input_id",
        "coverage_result_id",
        "review_id",
        "scope_outcome_id",
        "feature_case_outcome_id",
    ):
        value = getattr(item, attribute, None)
        if isinstance(value, str) and value:
            return value
    return None


_PROOF_STATE_FIELDS = (
    "support_state",
    "table_outcome",
    "feature_state",
    "review_required",
    "conflict_code",
    "runtime_coverage",
)
_PROOF_ROW_FIELDS = ("row_ids", "rule_group_ids", "rule_versions")
_CASE_STATE_FIELDS = (
    "feature_state",
    "review_required",
    "aggregation_mode",
    "scope_outcome_ids",
    "runtime_coverage",
    "excluded_future_refs",
)


def _model_field_diff(
    expected: Any,
    actual: Any,
) -> list[str]:
    expected_payload = expected.model_dump(mode="json")
    actual_payload = actual.model_dump(mode="json")
    return sorted(
        field_name
        for field_name in set(expected_payload) | set(actual_payload)
        if expected_payload.get(field_name) != actual_payload.get(field_name)
    )


def _recompute_feature_evaluation(
    *,
    snapshot: ObservationSnapshot,
    bundle: FeatureEvaluationBundle,
    contracts: Sequence[FeatureContract],
    fact_dictionary: FactDictionary,
) -> tuple[FeatureEvaluationBundle | None, list[ProofReplayIssue]]:
    """Re-run the feature engine from observation and trusted contracts.

    Proof fingerprints prove that a JSON object was not edited without also
    updating its hash. They do not prove that supports, scope manifests,
    coverage records, review items, rows, aggregation, or versions are derived
    by the rules. A separate evaluation from the observation and contracts
    closes that gap for every bundle field.
    """

    issues: list[ProofReplayIssue] = []
    try:
        ledger = load_principle_ledger(PRINCIPLE_LEDGER_PATH)
        manifests = sorted(
            (contract.materialize_manifest() for contract in contracts),
            key=lambda item: item.feature_id,
        )
        decision_tables = sorted(
            (contract.materialize_decision_table() for contract in contracts),
            key=lambda item: item.feature_id,
        )
        computed_bundle_digest = feature_bundle_digest(
            manifests,
            decision_tables,
            ledger.entries,
        )
        bundle_versions = (
            bundle.versions if isinstance(bundle.versions, Mapping) else {}
        )
        recorded_bundle_digest = bundle_versions.get("feature_bundle")
        if (
            not isinstance(recorded_bundle_digest, str)
            or not recorded_bundle_digest.strip()
        ):
            _append(
                issues,
                "feature_bundle_digest_missing",
                None,
                "bundle versions do not record a feature_bundle digest",
                field_path="versions.feature_bundle",
            )
        elif recorded_bundle_digest != computed_bundle_digest:
            _append(
                issues,
                "feature_bundle_digest_mismatch",
                None,
                "bundle feature_bundle digest does not match the replay contracts",
                field_path="versions.feature_bundle",
            )
        for version_key in ("engine", "contract"):
            version_value = bundle_versions.get(version_key)
            if not isinstance(version_value, str) or not version_value.strip():
                _append(
                    issues,
                    "bundle_version_missing",
                    None,
                    f"bundle versions do not record {version_key!r}",
                    field_path=f"versions.{version_key}",
                )
        replay_bundle = FeatureBundle(
            manifests=manifests,
            decision_tables=decision_tables,
            principles=ledger.entries,
            bundle_digest=computed_bundle_digest,
        )
        expected = evaluate_feature_bundle(
            snapshot,
            replay_bundle,
            fact_dictionary=fact_dictionary,
        )
    except Exception as exc:  # fail closed: an unreplayable proof is not valid
        _append(
            issues,
            "feature_semantic_replay_failed",
            None,
            f"could not recompute feature semantics: {type(exc).__name__}: {exc}",
        )
        return None, issues
    return expected, issues


def _group_by_key(items: Sequence[Any], key) -> dict[Any, list[Any]]:
    result: dict[Any, list[Any]] = {}
    for item in items:
        result.setdefault(key(item), []).append(item)
    return result


def _sorted_replay_items(items: Sequence[Any]) -> list[Any]:
    return sorted(
        items,
        key=lambda item: canonical_hash(item.model_dump(mode="json")),
    )


def _grouped_replay_pairs(
    *,
    expected_items: Sequence[Any],
    actual_items: Sequence[Any],
    key,
    label: str,
    count_code: str,
    issues: list[ProofReplayIssue],
) -> list[tuple[Any, Any | None, Any | None]]:
    expected_groups = _group_by_key(expected_items, key)
    actual_groups = _group_by_key(actual_items, key)
    pairs: list[tuple[Any, Any | None, Any | None]] = []
    for item_key in sorted(
        set(expected_groups) | set(actual_groups),
        key=lambda value: str(value),
    ):
        expected_group = _sorted_replay_items(expected_groups.get(item_key, ()))
        actual_group = _sorted_replay_items(actual_groups.get(item_key, ()))
        if len(expected_group) != len(actual_group):
            representative = actual_group[0] if actual_group else expected_group[0]
            _append(
                issues,
                count_code,
                representative,
                f"{label} count for {item_key} differs from semantic replay: "
                f"expected {len(expected_group)}, got {len(actual_group)}",
            )
        for index in range(max(len(expected_group), len(actual_group))):
            expected_item = expected_group[index] if index < len(expected_group) else None
            actual_item = actual_group[index] if index < len(actual_group) else None
            pairs.append((item_key, expected_item, actual_item))
    return pairs


def _append_model_diff(
    *,
    issues: list[ProofReplayIssue],
    code: str,
    label: str,
    expected: Any,
    actual: Any,
    proof_id: str | None,
) -> list[str]:
    changed_fields = _model_field_diff(expected, actual)
    if not changed_fields:
        return []
    issues.append(
        ProofReplayIssue(
            code=code,
            proof_id=proof_id,
            message=f"{label} differs from semantic replay in: {', '.join(changed_fields)}",
        )
    )
    return changed_fields


def _verify_semantic_replay(
    *,
    expected: FeatureEvaluationBundle,
    actual: FeatureEvaluationBundle,
    issues: list[ProofReplayIssue],
) -> None:
    """Compare the claimed bundle with the independently recomputed one."""

    for field_name in (
        "observation_snapshot_id",
        "segmentation_id",
        "decision_request_id",
        "decision_time",
        "evidence_cutoff",
    ):
        if getattr(expected, field_name) != getattr(actual, field_name):
            _append(
                issues,
                "bundle_header_replay_mismatch",
                None,
                f"bundle {field_name} differs from semantic replay",
                field_path=field_name,
            )
    if expected.bundle_fingerprint != actual.bundle_fingerprint:
        _append(
            issues,
            "bundle_fingerprint_semantic_mismatch",
            None,
            "bundle fingerprint differs from semantic replay",
        )
    if expected.bundle_id != actual.bundle_id:
        _append(
            issues,
            "bundle_id_mismatch",
            None,
            "bundle id does not derive from the replayed bundle fingerprint",
        )

    expected_versions = (
        expected.versions if isinstance(expected.versions, Mapping) else {}
    )
    actual_versions = (
        actual.versions if isinstance(actual.versions, Mapping) else {}
    )
    missing_versions = sorted(set(expected_versions) - set(actual_versions))
    extra_versions = sorted(set(actual_versions) - set(expected_versions))
    changed_versions = sorted(
        key
        for key in set(expected_versions) & set(actual_versions)
        if expected_versions[key] != actual_versions[key]
    )
    if missing_versions:
        _append(
            issues,
            "bundle_version_missing",
            None,
            "bundle versions omit required entries: " + ", ".join(missing_versions),
            field_path="versions",
        )
    if missing_versions or extra_versions or changed_versions:
        details: list[str] = []
        if missing_versions:
            details.append("missing: " + ", ".join(missing_versions))
        if extra_versions:
            details.append("unexpected: " + ", ".join(extra_versions))
        if changed_versions:
            details.append("changed: " + ", ".join(changed_versions))
        _append(
            issues,
            "bundle_versions_semantic_mismatch",
            None,
            "bundle versions differ from semantic replay (" + "; ".join(details) + ")",
            field_path="versions",
        )
    if expected.review_gate != actual.review_gate:
        _append(
            issues,
            "bundle_review_gate_semantic_mismatch",
            None,
            "bundle review gate differs from semantic replay",
        )

    proof_pairs = _grouped_replay_pairs(
        expected_items=expected.feature_proofs,
        actual_items=actual.feature_proofs,
        key=lambda item: (item.feature_id, item.evaluation_scope_id),
        label="feature proof",
        count_code="feature_proof_semantic_count_mismatch",
        issues=issues,
    )
    for proof_key, expected_proof, actual_proof in proof_pairs:
        if expected_proof is None:
            _append(
                issues,
                "feature_proof_semantic_extra",
                actual_proof,
                "semantic replay produced no such feature proof",
            )
            continue
        if actual_proof is None:
            _append(
                issues,
                "feature_proof_semantic_missing",
                expected_proof,
                "semantic replay produced a feature proof that is absent from the bundle",
            )
            continue
        changed_fields = _append_model_diff(
            issues=issues,
            code="feature_proof_semantic_mismatch",
            label="feature proof",
            expected=expected_proof,
            actual=actual_proof,
            proof_id=actual_proof.proof_id,
        )
        if set(changed_fields).intersection(_PROOF_ROW_FIELDS):
            _append(
                issues,
                "feature_proof_row_replay_mismatch",
                actual_proof,
                "decision row, rule group, or rule version differs from semantic replay",
                field_path="row_ids",
            )
        if set(changed_fields).intersection(_PROOF_STATE_FIELDS):
            _append(
                issues,
                "feature_proof_state_replay_mismatch",
                actual_proof,
                "same-scope state or conflict result differs from semantic replay",
            )

    scope_pairs = _grouped_replay_pairs(
        expected_items=expected.feature_scope_outcomes,
        actual_items=actual.feature_scope_outcomes,
        key=lambda item: (item.feature_id, item.evaluation_scope_id),
        label="feature scope outcome",
        count_code="feature_scope_outcome_semantic_count_mismatch",
        issues=issues,
    )
    for outcome_key, expected_outcome, actual_outcome in scope_pairs:
        if expected_outcome is None:
            _append(
                issues,
                "feature_scope_outcome_semantic_extra",
                None,
                f"semantic replay produced no scope outcome for {outcome_key}",
            )
            continue
        if actual_outcome is None:
            _append(
                issues,
                "feature_scope_outcome_semantic_missing",
                None,
                f"semantic replay scope outcome is absent for {outcome_key}",
            )
            continue
        _append_model_diff(
            issues=issues,
            code="feature_scope_outcome_semantic_mismatch",
            label="feature scope outcome",
            expected=expected_outcome,
            actual=actual_outcome,
            proof_id=actual_outcome.proof_id,
        )

    case_outcome_pairs = _grouped_replay_pairs(
        expected_items=expected.feature_case_outcomes,
        actual_items=actual.feature_case_outcomes,
        key=lambda item: (item.feature_id, item.case_id),
        label="feature case outcome",
        count_code="feature_case_outcome_semantic_count_mismatch",
        issues=issues,
    )
    for case_key, expected_outcome, actual_outcome in case_outcome_pairs:
        if expected_outcome is None:
            _append(
                issues,
                "feature_case_outcome_semantic_extra",
                None,
                f"semantic replay produced no case outcome for {case_key}",
            )
            continue
        if actual_outcome is None:
            _append(
                issues,
                "feature_case_outcome_semantic_missing",
                None,
                f"semantic replay case outcome is absent for {case_key}",
            )
            continue
        changed_fields = _append_model_diff(
            issues=issues,
            code="feature_case_outcome_semantic_mismatch",
            label="feature case outcome",
            expected=expected_outcome,
            actual=actual_outcome,
            proof_id=actual_outcome.proof_id,
        )
        if set(changed_fields).intersection(_CASE_STATE_FIELDS):
            _append(
                issues,
                "feature_case_aggregation_replay_mismatch",
                None,
                "cross-scope aggregation differs from semantic replay",
            )

    case_proof_pairs = _grouped_replay_pairs(
        expected_items=expected.feature_case_proofs,
        actual_items=actual.feature_case_proofs,
        key=lambda item: (item.feature_id, item.case_id),
        label="feature case proof",
        count_code="feature_case_proof_semantic_count_mismatch",
        issues=issues,
    )
    for case_key, expected_proof, actual_proof in case_proof_pairs:
        if expected_proof is None:
            _append(
                issues,
                "feature_case_proof_semantic_extra",
                actual_proof,
                "semantic replay produced no such feature case proof",
            )
            continue
        if actual_proof is None:
            _append(
                issues,
                "feature_case_proof_semantic_missing",
                expected_proof,
                "semantic replay feature case proof is absent from the bundle",
            )
            continue
        changed_fields = _append_model_diff(
            issues=issues,
            code="feature_case_proof_semantic_mismatch",
            label="feature case proof",
            expected=expected_proof,
            actual=actual_proof,
            proof_id=actual_proof.proof_id,
        )
        if "scope_proof_ids" in changed_fields:
            _append(
                issues,
                "feature_case_scope_proof_replay_mismatch",
                actual_proof,
                "case proof does not bind the scope proofs selected by semantic replay",
                field_path="scope_proof_ids",
            )

    support_pairs = _grouped_replay_pairs(
        expected_items=expected.feature_supports,
        actual_items=actual.feature_supports,
        key=lambda item: (item.feature_id, item.evaluation_scope_id, item.row_id),
        label="feature support",
        count_code="feature_support_semantic_count_mismatch",
        issues=issues,
    )
    for support_key, expected_support, actual_support in support_pairs:
        if expected_support is None:
            _append(
                issues,
                "feature_support_semantic_extra",
                actual_support,
                f"semantic replay produced no feature support for {support_key}",
            )
            continue
        if actual_support is None:
            _append(
                issues,
                "feature_support_semantic_missing",
                expected_support,
                f"semantic replay feature support is absent for {support_key}",
            )
            continue
        _append_model_diff(
            issues=issues,
            code="feature_support_semantic_mismatch",
            label="feature support",
            expected=expected_support,
            actual=actual_support,
            proof_id=actual_support.support_id,
        )

    manifest_pairs = _grouped_replay_pairs(
        expected_items=expected.scope_evidence_manifests,
        actual_items=actual.scope_evidence_manifests,
        key=lambda item: item.manifest_id,
        label="scope evidence manifest",
        count_code="scope_manifest_semantic_count_mismatch",
        issues=issues,
    )
    for manifest_key, expected_manifest, actual_manifest in manifest_pairs:
        if expected_manifest is None:
            _append(
                issues,
                "scope_manifest_semantic_extra",
                None,
                f"semantic replay produced no scope evidence manifest for {manifest_key}",
            )
            continue
        if actual_manifest is None:
            _append(
                issues,
                "scope_manifest_semantic_missing",
                None,
                f"semantic replay scope evidence manifest is absent for {manifest_key}",
            )
            continue
        _append_model_diff(
            issues=issues,
            code="scope_manifest_semantic_mismatch",
            label="scope evidence manifest",
            expected=expected_manifest,
            actual=actual_manifest,
            proof_id=None,
        )

    coverage_input_pairs = _grouped_replay_pairs(
        expected_items=expected.coverage_inputs,
        actual_items=actual.coverage_inputs,
        key=lambda item: (item.feature_id, item.evaluation_scope_id),
        label="coverage input",
        count_code="coverage_input_semantic_count_mismatch",
        issues=issues,
    )
    for input_key, expected_input, actual_input in coverage_input_pairs:
        if expected_input is None:
            _append(
                issues,
                "coverage_input_semantic_extra",
                None,
                f"semantic replay produced no coverage input for {input_key}",
            )
            continue
        if actual_input is None:
            _append(
                issues,
                "coverage_input_semantic_missing",
                None,
                f"semantic replay coverage input is absent for {input_key}",
            )
            continue
        _append_model_diff(
            issues=issues,
            code="coverage_input_semantic_mismatch",
            label="coverage input",
            expected=expected_input,
            actual=actual_input,
            proof_id=actual_input.coverage_input_id,
        )

    coverage_result_pairs = _grouped_replay_pairs(
        expected_items=expected.coverage_results,
        actual_items=actual.coverage_results,
        key=lambda item: (item.feature_id, item.coverage_input_id),
        label="coverage result",
        count_code="coverage_result_semantic_count_mismatch",
        issues=issues,
    )
    for result_key, expected_result, actual_result in coverage_result_pairs:
        if expected_result is None:
            _append(
                issues,
                "coverage_result_semantic_extra",
                None,
                f"semantic replay produced no coverage result for {result_key}",
            )
            continue
        if actual_result is None:
            _append(
                issues,
                "coverage_result_semantic_missing",
                None,
                f"semantic replay coverage result is absent for {result_key}",
            )
            continue
        _append_model_diff(
            issues=issues,
            code="coverage_result_semantic_mismatch",
            label="coverage result",
            expected=expected_result,
            actual=actual_result,
            proof_id=actual_result.coverage_result_id,
        )

    review_pairs = _grouped_replay_pairs(
        expected_items=expected.review_items,
        actual_items=actual.review_items,
        key=lambda item: item.review_id,
        label="review item",
        count_code="review_item_semantic_count_mismatch",
        issues=issues,
    )
    for review_key, expected_review, actual_review in review_pairs:
        if expected_review is None:
            _append(
                issues,
                "review_item_semantic_extra",
                None,
                f"semantic replay produced no review item for {review_key}",
            )
            continue
        if actual_review is None:
            _append(
                issues,
                "review_item_semantic_missing",
                None,
                f"semantic replay review item is absent for {review_key}",
            )
            continue
        _append_model_diff(
            issues=issues,
            code="review_item_semantic_mismatch",
            label="review item",
            expected=expected_review,
            actual=actual_review,
            proof_id=actual_review.review_id,
        )

    if canonical_hash(expected.model_dump(mode="json")) != canonical_hash(
        actual.model_dump(mode="json")
    ):
        _append(
            issues,
            "bundle_payload_semantic_mismatch",
            None,
            "bundle payload differs from the full semantic replay payload",
        )


def _verify_view_field_ref(
    *,
    proof: FeatureProof,
    snapshot: ObservationSnapshot,
    field_ref: Any,
    view_facts: Mapping[str, list[tuple[str, Any, Any]]],
    evidence_ids: set[str],
    allowed_paths_by_ref: Mapping[str, tuple[str, ...]],
    contract_paths: Sequence[str],
    issues: list[ProofReplayIssue],
) -> None:
    ref = field_ref.fact_ref
    view_id = str(field_ref.view_id or "")
    container = getattr(snapshot.derived_domain_views, view_id, None)
    if container is None:
        _append(
            issues,
            "view_id_missing",
            proof,
            "proof field ref names an unknown domain view",
            fact_id=ref.fact_id,
        )
        return
    if proof.view_projection_fingerprints.get(view_id) != container.projection_fingerprint:
        _append(
            issues,
            "view_fingerprint_mismatch",
            proof,
            "proof view fingerprint differs from the snapshot",
            fact_id=ref.fact_id,
        )

    matching = [
        (fact, owner) for fact, owner in ((f, c) for _, f, c in view_facts[view_id])
        if fact.fact_id == ref.fact_id
    ]
    if not matching and ref.fact_id.startswith(f"domain_view.{view_id}."):
        matching = [
            (fact, owner)
            for _, fact, owner in view_facts[view_id]
            if fact.payload
        ]
    if not matching:
        _append(
            issues,
            "view_fact_missing",
            proof,
            "proof view fact cannot be replayed from the snapshot",
            fact_id=ref.fact_id,
        )
        return

    any_path_resolved = False
    allowed_paths = tuple(
        path
        for path in allowed_paths_by_ref.get(ref.fact_id, ())
        if path in set(contract_paths)
    )
    if not allowed_paths:
        allowed_paths = tuple(
            path for path in contract_paths if path.startswith(f"domain_view.{view_id}.")
        )
    for path in field_ref.field_paths:
        payload_path = _view_field_path(path, view_id)
        resolved = any(
            _resolve_path(fact.payload, payload_path)[0]
            for fact, _ in matching
        )
        any_path_resolved = any_path_resolved or resolved
        if not resolved:
            _append(
                issues,
                "view_field_path_unresolved",
                proof,
                "proof field path does not resolve in the view payload",
                field_path=path,
                fact_id=ref.fact_id,
            )
        if ref.fact_id.startswith(f"domain_view.{view_id}."):
            allowed_paths = (*allowed_paths, ref.fact_id)
        if allowed_paths and not any(
            _paths_match(
                f"domain_view.{view_id}.{payload_path}",
                _canonical_selector_path(item) or item,
            )
            for item in allowed_paths
        ):
            _append(
                issues,
                "view_field_not_contracted",
                proof,
                "proof field path is not declared by the fact dictionary",
                field_path=path,
                fact_id=ref.fact_id,
            )
    if field_ref.field_paths == ["payload"] and not field_ref.field_evidence_paths:
        _append(
            issues,
            "view_payload_without_field_evidence",
            proof,
            "a root payload proof must name the field evidence it consumed",
            field_path="payload",
            fact_id=ref.fact_id,
        )

    if any_path_resolved:
        for path in field_ref.field_evidence_paths:
            payload_path = _view_field_path(path, view_id)
            if not any(
                _resolve_path(fact.payload, payload_path)[0]
                for fact, _ in matching
            ) or not any(
                path in fact.field_evidence for fact, _ in matching
            ):
                _append(
                    issues,
                    "view_field_evidence_unresolved",
                    proof,
                    "proof field evidence cannot be replayed from the view fact",
                    field_path=path,
                    fact_id=ref.fact_id,
                )
    missing_evidence = sorted(set(field_ref.evidence_ids) - evidence_ids)
    if missing_evidence:
        _append(
            issues,
            "field_evidence_missing",
            proof,
            f"proof references absent evidence ids: {missing_evidence}",
            fact_id=ref.fact_id,
        )


def _verify_shared_or_derived_field_ref(
    *,
    proof: FeatureProof,
    contract_fact_ids: set[str],
    shared_objects: Mapping[str, tuple[str, Any]],
    derived_fact_ids: set[str],
    known_helper_fact_ids: set[str],
    evidence_ids: set[str],
    allowed_paths_by_ref: Mapping[str, tuple[str, ...]],
    contract_paths: Sequence[str],
    field_ref: Any,
    issues: list[ProofReplayIssue],
) -> None:
    ref = field_ref.fact_ref
    declared_paths = allowed_paths_by_ref.get(ref.fact_id, ())
    allowed_paths = tuple(
        path
        for path in declared_paths
        if path in set(contract_paths)
    )
    if declared_paths and not allowed_paths and not (
        ref.fact_namespace == FactNamespace.DERIVED
        and ref.fact_id.startswith("derived.helper.")
    ):
        _append(
            issues,
            "shared_field_not_contracted",
            proof,
            "proof fact is not declared by the feature input contract",
            fact_id=ref.fact_id,
        )
    if (
        ref.fact_namespace != FactNamespace.DERIVED
        and not declared_paths
        and ref.fact_id not in contract_fact_ids
    ):
        _append(
            issues,
            "shared_fact_not_registered",
            proof,
            "proof shared fact is absent from the fact dictionary",
            fact_id=ref.fact_id,
        )
    if not allowed_paths and ref.fact_id in contract_fact_ids:
        allowed_paths = ()
    if ref.fact_namespace == FactNamespace.DERIVED and ref.fact_id.startswith("derived.helper."):
        allowed_paths = (ref.fact_id.removeprefix("derived.helper."),)
    if ref.fact_namespace == FactNamespace.DERIVED:
        if (
            ref.fact_id not in derived_fact_ids
            and ref.fact_id not in contract_fact_ids
            and not _is_known_helper_ref(ref.fact_id, known_helper_fact_ids)
        ):
            _append(
                issues,
                "derived_fact_missing",
                proof,
                "proof derived fact is neither in the snapshot nor the contract",
                fact_id=ref.fact_id,
            )
    else:
        resolved_object = shared_objects.get(ref.object_ref)
        if resolved_object is None:
            _append(
                issues,
                "shared_object_missing",
                proof,
                "proof shared fact points to an absent object",
                fact_id=ref.fact_id,
            )
        else:
            collection_name, item = resolved_object
            for path in field_ref.field_paths:
                if "shared." in path:
                    shared_path = path[path.index("shared.") :]
                elif path.startswith(f"{collection_name}."):
                    shared_path = f"shared.{path.split('.', 1)[1]}"
                else:
                    shared_path = path
                matched_allowed = next(
                    (
                        allowed
                        for allowed in allowed_paths
                        if _paths_match(shared_path, allowed)
                    ),
                    None,
                )
                if allowed_paths and matched_allowed is None:
                    _append(
                        issues,
                        "shared_field_not_contracted",
                        proof,
                        "proof field path is not declared for this fact",
                        field_path=path,
                        fact_id=ref.fact_id,
                    )
                resolution_paths = tuple(
                    dict.fromkeys(
                        [
                            matched_allowed or shared_path,
                            *allowed_paths,
                            *declared_paths,
                        ]
                    )
                )
                resolved = False
                for resolution_path in resolution_paths:
                    object_path = resolution_path
                    if object_path.startswith("shared."):
                        object_path = object_path.split(".", 2)[-1]
                    if _resolve_path(item, object_path)[0]:
                        resolved = True
                        break
                if not resolved and matched_allowed is not None:
                    _append(
                        issues,
                        "shared_field_path_unresolved",
                        proof,
                        "proof field path does not resolve on the shared object",
                        field_path=path,
                        fact_id=ref.fact_id,
                    )
    missing_evidence = sorted(set(field_ref.evidence_ids) - evidence_ids)
    if missing_evidence:
        _append(
            issues,
            "field_evidence_missing",
            proof,
            f"proof references absent evidence ids: {missing_evidence}",
            fact_id=ref.fact_id,
        )


def verify_feature_evaluation_replay(
    *,
    snapshot: ObservationSnapshot,
    bundle: FeatureEvaluationBundle,
    contracts: Sequence[FeatureContract],
    fact_dictionary: FactDictionary | None = None,
) -> ProofReplayReport:
    """Replay the immutable proof graph against its snapshot and contracts."""

    issues: list[ProofReplayIssue] = []
    contract_by_feature = {contract.feature_id: contract for contract in contracts}
    dictionary = fact_dictionary or load_fact_dictionary()
    allowed_paths_by_ref = _allowed_paths_by_ref(dictionary)
    contract_paths_by_feature = _contract_paths_by_feature(contracts)
    contract_fact_ids_by_feature = _contract_fact_ids(contracts)
    evidence_ids = {
        str(identifier)
        for item in snapshot.evidence_index
        for identifier in (item.evidence_id, *(item.span_ids or ()))
        if identifier
    }
    review_ids = {item.review_id for item in bundle.review_items}
    coverage_inputs = {item.coverage_input_id: item for item in bundle.coverage_inputs if item.coverage_input_id}
    coverage_results = {
        item.coverage_result_id: item for item in bundle.coverage_results if item.coverage_result_id
    }
    review_by_id = {item.review_id: item for item in bundle.review_items}
    scope_manifests = {
        item.manifest_id: item for item in bundle.scope_evidence_manifests
    }
    outcomes = {
        (item.feature_id, item.evaluation_scope_id): item
        for item in bundle.feature_scope_outcomes
    }
    view_facts = _view_facts(snapshot)
    shared_objects = _shared_objects(snapshot)
    known_helper_fact_ids = _known_helper_fact_ids()
    derived_fact_ids = {item.fact_id for item in snapshot.derived_facts}
    derived_fact_ids.update(known_helper_fact_ids)

    if bundle.observation_snapshot_id != snapshot.snapshot_id:
        _append(issues, "snapshot_id_mismatch", None, "bundle and snapshot ids differ")
    if bundle.decision_time != snapshot.decision_context.decision_time:
        _append(issues, "decision_time_mismatch", None, "bundle and snapshot decision times differ")
    if bundle.evidence_cutoff != snapshot.decision_context.evidence_cutoff:
        _append(issues, "evidence_cutoff_mismatch", None, "bundle and snapshot evidence cutoffs differ")
    expected_bundle_fingerprint = canonical_hash(
        bundle.model_dump(mode="json", exclude={"bundle_fingerprint", "bundle_id"})
    )
    recorded_bundle_fingerprint = (
        bundle.bundle_fingerprint
        if isinstance(bundle.bundle_fingerprint, str)
        else ""
    )
    if not recorded_bundle_fingerprint.strip() or recorded_bundle_fingerprint == "0" * 64:
        _append(issues, "bundle_fingerprint_missing", None, "bundle fingerprint is missing")
    elif expected_bundle_fingerprint != recorded_bundle_fingerprint:
        _append(issues, "bundle_fingerprint_mismatch", None, "bundle fingerprint cannot be replayed")

    recomputed_bundle, replay_issues = _recompute_feature_evaluation(
        snapshot=snapshot,
        bundle=bundle,
        contracts=contracts,
        fact_dictionary=dictionary,
    )
    issues.extend(replay_issues)
    if recomputed_bundle is not None:
        try:
            _verify_semantic_replay(
                expected=recomputed_bundle,
                actual=bundle,
                issues=issues,
            )
        except Exception as exc:  # duplicate or malformed replay keys fail closed
            _append(
                issues,
                "feature_semantic_replay_failed",
                None,
                f"semantic replay comparison failed: {type(exc).__name__}: {exc}",
            )

    for manifest in bundle.scope_evidence_manifests:
        if not manifest.verify_fingerprint():
            _append(
                issues,
                "scope_manifest_fingerprint_mismatch",
                None,
                f"scope manifest {manifest.manifest_id} cannot be replayed",
            )
    for coverage_input in bundle.coverage_inputs:
        expected = canonical_hash(
            coverage_input.model_dump(
                mode="json",
                exclude={"coverage_input_id", "coverage_input_fingerprint"},
            )
        )
        if expected != coverage_input.coverage_input_fingerprint:
            _append(
                issues,
                "coverage_input_fingerprint_mismatch",
                None,
                "coverage input fingerprint cannot be replayed",
            )
    for coverage_result in bundle.coverage_results:
        expected = canonical_hash(
            coverage_result.model_dump(
                mode="json",
                exclude={"coverage_result_id", "coverage_result_fingerprint"},
            )
        )
        if expected != coverage_result.coverage_result_fingerprint:
            _append(
                issues,
                "coverage_result_fingerprint_mismatch",
                None,
                "coverage result fingerprint cannot be replayed",
            )
        result_reviews = [
            review_by_id[review_id]
            for review_id in coverage_result.review_item_ids
            if review_id in review_by_id
        ]
        if len(result_reviews) != len(coverage_result.review_item_ids):
            _append(
                issues,
                "coverage_review_missing",
                None,
                f"coverage result {coverage_result.coverage_result_id} has absent reviews",
            )
        if len(result_reviews) < len(coverage_result.missing_required):
            _append(
                issues,
                "coverage_missing_review_count",
                None,
                "coverage has fewer reviews than missing required facts",
            )
        if (
            str(coverage_result.runtime_coverage) == "partially_covered"
            and not coverage_result.missing_required
            and not coverage_result.failed_refs
            and not coverage_result.conflict_refs
        ):
            _append(
                issues,
                "coverage_partial_without_evidence_gap",
                None,
                "partially_covered coverage has no missing, failed, or conflict evidence",
            )
        for missing_path in coverage_result.missing_required:
            if not any(
                missing_path in review.blocking_refs
                and review.review_reason == "coverage_missing_required"
                for review in result_reviews
            ):
                _append(
                    issues,
                    "coverage_missing_review_binding",
                    None,
                    f"missing required fact has no review binding: {missing_path}",
                )
        if coverage_result.conflict_refs and not any(
            review.review_reason == "coverage_conflict"
            for review in result_reviews
        ):
            _append(
                issues,
                "coverage_conflict_review_missing",
                None,
                "coverage conflicts have no conflict review item",
            )
        if str(coverage_result.runtime_coverage) == "not_covered" and not any(
            review.review_reason == "coverage_not_covered"
            for review in result_reviews
        ):
            _append(
                issues,
                "coverage_not_covered_review_missing",
                None,
                "not_covered coverage has no not-covered review item",
            )

    required_review_ids = {
        review_id
        for result in bundle.coverage_results
        for review_id in result.review_item_ids
    }
    expected_review_gate = aggregate_review_state(
        bundle.review_items,
        required_review_ids=required_review_ids,
    )
    if expected_review_gate != bundle.review_gate:
        _append(
            issues,
            "bundle_review_gate_mismatch",
            None,
            "bundle review gate differs from the recomputed review state",
        )

    inspected_field_refs = 0
    for proof in bundle.feature_proofs:
        contract = contract_by_feature.get(proof.feature_id)
        if contract is None:
            _append(issues, "contract_missing", proof, "no feature contract exists for proof")
            continue
        if not proof.verify_fingerprint():
            _append(issues, "proof_fingerprint_mismatch", proof, "proof fingerprint cannot be replayed")
        if proof.fact_graph_fingerprint != snapshot.fact_graph_fingerprint:
            _append(issues, "fact_graph_fingerprint_mismatch", proof, "proof fact graph differs from snapshot")
        if (
            proof.decision_table_id != contract.decision_table.decision_table_id
            or proof.decision_table_version != contract.decision_table.decision_table_version
        ):
            _append(issues, "decision_table_mismatch", proof, "proof decision table differs from its contract")
        if proof.feature_manifest_version != contract.manifest.version:
            _append(issues, "feature_manifest_version_mismatch", proof, "proof manifest version differs from its contract")
        if proof.evaluation_scope_kind != contract.manifest.evaluation_scope_kind:
            _append(issues, "evaluation_scope_kind_mismatch", proof, "proof scope kind differs from its contract")
        if proof.observation_snapshot_id != snapshot.snapshot_id:
            _append(issues, "proof_snapshot_id_mismatch", proof, "proof snapshot id differs from the replayed snapshot")
        if proof.segmentation_id != snapshot.segmentation_snapshot.segmentation_id:
            _append(issues, "proof_segmentation_id_mismatch", proof, "proof segmentation id differs from the snapshot")
        if proof.segmentation_fingerprint != snapshot.segmentation_snapshot.segmentation_fingerprint:
            _append(issues, "proof_segmentation_fingerprint_mismatch", proof, "proof segmentation fingerprint differs from the snapshot")
        if proof.decision_time != snapshot.decision_context.decision_time:
            _append(issues, "proof_decision_time_mismatch", proof, "proof decision time differs from the snapshot")
        if proof.evidence_cutoff != snapshot.decision_context.evidence_cutoff:
            _append(issues, "proof_evidence_cutoff_mismatch", proof, "proof evidence cutoff differs from the snapshot")
        expected_required_hash = canonical_hash(
            [item.model_dump(mode="json") for item in contract.manifest.required_fact_sets]
        )
        if proof.required_fact_set_hash != expected_required_hash:
            _append(issues, "required_fact_hash_mismatch", proof, "proof required fact set hash differs from its contract")
        rows = {row.row_id: row for row in contract.decision_table.rows}
        unknown_rows = sorted(set(proof.row_ids) - set(rows))
        if unknown_rows:
            _append(issues, "proof_row_missing", proof, f"proof rows do not exist: {unknown_rows}")
        group_by_id = {group.rule_group_id: group for group in contract.rule_groups.rule_groups}
        unknown_groups = sorted(set(proof.rule_group_ids) - set(group_by_id))
        if unknown_groups:
            _append(issues, "proof_rule_group_missing", proof, f"proof rule groups do not exist: {unknown_groups}")
        bound_groups = sorted(
            {
                group_id
                for group_id, group in group_by_id.items()
                if set(group.row_ids).intersection(proof.row_ids)
            }
        )
        if bound_groups != sorted(proof.rule_group_ids):
            _append(issues, "proof_rule_group_binding_mismatch", proof, "proof rule groups do not cover the proof rows")
        expected_versions = (
            rule_versions_for_row_ids(contract.rule_groups, proof.row_ids)
            if proof.row_ids
            else []
        )
        if proof.rule_versions != expected_versions:
            _append(issues, "proof_rule_version_mismatch", proof, "proof rule versions do not match the rule groups")

        outcome = outcomes.get((proof.feature_id, proof.evaluation_scope_id))
        if outcome is None:
            _append(issues, "scope_outcome_missing", proof, "proof has no matching scope outcome")
        elif outcome.proof_id != proof.proof_id:
            _append(issues, "scope_outcome_proof_mismatch", proof, "scope outcome points to a different proof")
        elif outcome.scope_manifest_id != proof.scope_evidence_manifest_id:
            _append(issues, "scope_manifest_binding_mismatch", proof, "scope outcome and proof manifests differ")
        if proof.scope_evidence_manifest_id not in scope_manifests:
            _append(issues, "scope_manifest_missing", proof, "proof scope manifest is absent")
        else:
            scope_manifest = scope_manifests[proof.scope_evidence_manifest_id]
            if scope_manifest.manifest_fingerprint != proof.scope_evidence_manifest_fingerprint:
                _append(issues, "scope_manifest_fingerprint_binding_mismatch", proof, "proof and manifest fingerprints differ")
            if scope_manifest.fact_graph_fingerprint != snapshot.fact_graph_fingerprint:
                _append(issues, "scope_manifest_fact_graph_mismatch", proof, "scope manifest fact graph differs from snapshot")
            if scope_manifest.feature_id != proof.feature_id:
                _append(issues, "scope_manifest_feature_mismatch", proof, "scope manifest belongs to another feature")
            if scope_manifest.evaluation_scope_kind != proof.evaluation_scope_kind:
                _append(issues, "scope_manifest_scope_kind_mismatch", proof, "scope manifest kind differs from proof")
            if scope_manifest.evaluation_scope_id != proof.evaluation_scope_id:
                _append(issues, "scope_manifest_scope_id_mismatch", proof, "scope manifest scope id differs from proof")
            if scope_manifest.observation_snapshot_id != proof.observation_snapshot_id:
                _append(issues, "scope_manifest_snapshot_mismatch", proof, "scope manifest snapshot differs from proof")
            if scope_manifest.segmentation_id != proof.segmentation_id:
                _append(issues, "scope_manifest_segmentation_mismatch", proof, "scope manifest segmentation differs from proof")

        coverage_result = coverage_results.get(proof.coverage_result_id)
        if coverage_result is None:
            _append(issues, "coverage_result_missing", proof, "proof coverage result is absent")
        else:
            if coverage_result.feature_id != proof.feature_id or coverage_result.eval_id != proof.eval_id:
                _append(issues, "coverage_result_binding_mismatch", proof, "proof coverage result belongs to another evaluation")
            if coverage_result.fact_graph_fingerprint != snapshot.fact_graph_fingerprint:
                _append(issues, "coverage_fact_graph_mismatch", proof, "coverage result fact graph differs from snapshot")
            if outcome is not None and outcome.coverage_result_id != proof.coverage_result_id:
                _append(issues, "scope_coverage_binding_mismatch", proof, "scope outcome and proof coverage results differ")
            if outcome is not None and outcome.coverage_input_id not in coverage_inputs:
                _append(issues, "coverage_input_missing", proof, "scope outcome coverage input is absent")
            missing_reviews = sorted(set(coverage_result.review_item_ids) - review_ids)
            if missing_reviews:
                _append(issues, "coverage_review_missing", proof, f"coverage result references absent reviews: {missing_reviews}")
            if outcome is not None and outcome.runtime_coverage != coverage_result.runtime_coverage:
                _append(issues, "coverage_runtime_mismatch", proof, "scope outcome and coverage runtime coverage differ")
            if outcome is not None and outcome.runtime_coverage != proof.runtime_coverage:
                _append(issues, "proof_coverage_runtime_mismatch", proof, "proof runtime coverage differs from its scope outcome")
            if set(proof.review_item_ids) != set(coverage_result.review_item_ids):
                _append(issues, "proof_coverage_review_set_mismatch", proof, "proof and coverage review ids differ")
            omitted_contract_facts = _proof_covers_contract(
                proof=proof,
                contract=contract,
                coverage_result=coverage_result,
                coverage_input=(
                    coverage_inputs.get(outcome.coverage_input_id)
                    if outcome is not None
                    else None
                ),
            )
            if omitted_contract_facts:
                _append(
                    issues,
                    "required_fact_missing_from_proof",
                    proof,
                    "proof omits resolved required contract facts: "
                    + ", ".join(omitted_contract_facts),
                )

        missing_proof_reviews = sorted(set(proof.review_item_ids) - review_ids)
        if missing_proof_reviews:
            _append(issues, "proof_review_missing", proof, f"proof references absent reviews: {missing_proof_reviews}")

        field_ref_fact_set = {item.fact_ref for item in proof.field_refs}
        if not proof.field_refs:
            _append(issues, "proof_field_refs_empty", proof, "proof contains no field-level replay refs")
        if field_ref_fact_set != set(proof.fact_refs):
            _append(issues, "proof_field_ref_coverage_mismatch", proof, "field refs do not cover every proof fact")

        for field_ref in proof.field_refs:
            inspected_field_refs += 1
            if field_ref.fact_ref not in proof.fact_refs:
                _append(
                    issues,
                    "field_fact_not_in_proof",
                    proof,
                    "field replay references a fact not listed by the proof",
                    fact_id=field_ref.fact_ref.fact_id,
                )
            if field_ref.fact_source == "view":
                _verify_view_field_ref(
                    proof=proof,
                    snapshot=snapshot,
                    field_ref=field_ref,
                    view_facts=view_facts,
                    evidence_ids=evidence_ids,
                    allowed_paths_by_ref=allowed_paths_by_ref,
                    contract_paths=contract_paths_by_feature[proof.feature_id],
                    issues=issues,
                )
            else:
                _verify_shared_or_derived_field_ref(
                    proof=proof,
                    contract_fact_ids=contract_fact_ids_by_feature[proof.feature_id],
                    shared_objects=shared_objects,
                    derived_fact_ids=derived_fact_ids,
                    known_helper_fact_ids=known_helper_fact_ids,
                    evidence_ids=evidence_ids,
                    allowed_paths_by_ref=allowed_paths_by_ref,
                    contract_paths=contract_paths_by_feature[proof.feature_id],
                    field_ref=field_ref,
                    issues=issues,
                )

    for outcome in bundle.feature_scope_outcomes:
        if outcome.proof_id is None:
            _append(issues, "scope_outcome_without_proof", None, "every scope outcome must bind a proof")
            continue
        if not any(item.proof_id == outcome.proof_id for item in bundle.feature_proofs):
            _append(issues, "scope_outcome_orphan_proof", None, f"scope outcome references absent proof {outcome.proof_id}")
        if outcome.coverage_result_id not in coverage_results:
            _append(issues, "scope_outcome_orphan_coverage", None, "scope outcome references absent coverage")

    return ProofReplayReport(
        bundle_id=bundle.bundle_id,
        inspected_proofs=len(bundle.feature_proofs),
        inspected_field_refs=inspected_field_refs,
        issues=issues,
    )


__all__ = [
    "ProofReplayIssue",
    "ProofReplayReport",
    "verify_feature_evaluation_replay",
]
