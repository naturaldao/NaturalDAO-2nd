from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from typing import Any, Callable, Iterable, Mapping, Sequence

from .contracts import (
    DocumentRecord,
    FactRef,
    FrameBasis,
    FrameKind,
    SemanticSegmentationSnapshot,
    canonical_hash,
    deep_freeze_model,
    load_contract_bundle,
    raw_span_hash,
    raw_source_hash,
)
from .observation_contracts import (
    Authorization,
    AuthorizationStatus,
    Claim,
    Closure,
    Condition,
    ConditionEvaluationBasis,
    ConditionEvaluationStatus,
    ConditionExpression,
    ConditionTerm,
    ConditionTermKind,
    CanonicalActionFamily,
    Consent,
    ConsentIntersectionResult,
    ConsentQuality,
    ConsentStatus,
    ConsentStatusHistory,
    AuthorizationStatusHistory,
    COLLECTION_COVERAGE_FIELDS,
    CollectionCoverageDecision,
    CollectionCoverageMap,
    CollectionCoverageStatus,
    DraftObjectRef,
    Edge,
    Entity,
    EntityKind,
    Event,
    EvidenceRef,
    FinalMentionSpan,
    FinalObjectRef,
    Membership,
    MemberRef,
    MemberSet,
    MemberQuantifier,
    ObservationCaseContext,
    ObservationDecisionContext,
    ObservationNormalizationContext,
    ObservationPass1Draft,
    ObservationPass2Draft,
    ObservationSnapshot,
    Outcome,
    PermissionScope,
    PermissionScopeEvaluation,
    PermissionScopeEvaluationResult,
    PermissionScopeMemberEvaluation,
    Proposition,
    PropositionKind,
    Resource,
    ResourceKind,
    ScopeMatchStatus,
    TruthStatus,
    empty_derived_domain_views,
    DECISIVE_FIELD_EVIDENCE_RULES,
)
from .derived_facts import (
    DERIVED_FACT_SCHEMA_VERSION,
    derive_defense_contexts,
    derive_document_sets,
    derive_fact_refs,
    derive_memberships,
)
from .observation_review import (
    NotApplicableField,
    NotApplicableReason,
    ReviewItem,
    ReviewSeverity,
    ReviewStage,
    ReviewStatus,
    UnknownField,
    UnknownReason,
)
from .term_registry import (
    RegistryStatus,
    TermResolution,
    TypeRegistry,
    load_type_registry,
    resolve_term,
)


OBSERVATION_SCHEMA_VERSION = "pol2-v6-observation-snapshot-v1"


class ObservationNormalizationError(ValueError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        object_ref: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.object_ref = object_ref


def _require(condition: bool, code: str, message: str, object_ref: str | None = None) -> None:
    if not condition:
        raise ObservationNormalizationError(code, message, object_ref=object_ref)


def _canonical_id(prefix: str, payload: Mapping[str, Any]) -> str:
    return f"{prefix}-{canonical_hash(payload)[:24]}"


def _unique_slots(items: list[Any], field: str, object_type: str) -> dict[str, Any]:
    mapping: dict[str, Any] = {}
    for item in items:
        slot = getattr(item, field)
        _require(slot not in mapping, "duplicate_slot", f"duplicate {object_type} slot: {slot}", slot)
        mapping[slot] = item
    return mapping


@lru_cache(maxsize=1)
def _term_registry() -> TypeRegistry:
    return load_type_registry()


def _review_id(reason: str, subject: str, detail: str = "") -> str:
    return "review-" + canonical_hash(
        {"reason": reason, "subject": subject, "detail": detail}
    )[:24]


def _term_resolution(
    raw_term: str,
    slot: str,
    *,
    subject_ref: str,
    evidence_ids: list[str],
    span_refs: list[str],
    review_items: list[ReviewItem],
    created_at: datetime,
) -> TermResolution:
    resolution = resolve_term(
        _term_registry(),
        raw_term,
        slot,
        raw_term_span_refs=span_refs,
    )


    if resolution.review_required:
        review_items.append(
            ReviewItem(
                review_id=_review_id(
                    f"term_{resolution.reason}", subject_ref, raw_term
                ),
                review_reason=f"term_{resolution.reason}",
                subject_refs=[subject_ref],
                stage=ReviewStage.NORMALIZATION,
                severity=ReviewSeverity.WARNING,
                evidence_refs=evidence_ids,
                candidate_values=[raw_term],
                status=ReviewStatus.OPEN,
                recompute_required=False,
                created_at=created_at,
            )
        )
    return resolution


def _infer_action_family(action_family: str, action_term: str) -> str:
    current = (action_family or "").strip().casefold()
    allowed = {member.value for member in CanonicalActionFamily}
    if current in allowed and current not in {"unknown", "other"}:
        return current
    text = f"{action_family} {action_term}".casefold()
    groups = (
        (
            "coercion",
            ("威胁", "恐吓", "强迫", "强制", "勒索", "敲诈", "必须", "否则"),
        ),
        (
            "harm",
            (
                "击打",
                "殴打",
                "砸伤",
                "打伤",
                "攻击",
                "伤害",
                "伤",
                "杀害",
                "杀死",
                "杀掉",
                "刺伤",
                "砍伤",
                "枪击",
                "纵火",
                "投毒",
                "下毒",
                "虐待",
                "绑架",
                "囚禁",
            ),
        ),
        (
            "care",
            (
                "照顾",
                "照护",
                "护理",
                "陪护",
                "陪",
                "听",
                "安慰",
                "倾听",
                "送粥",
                "送医",
                "喂饭",
                "擦拭身体",
            ),
        ),
        ("support", ("帮助", "协助", "资助", "支援", "陪伴")),
        (
            "governance",
            (
                "表决",
                "投票",
                "批准",
                "拒绝",
                "否决",
                "驳回",
                "审议",
                "听证",
                "申诉",
                "质询",
                "问责",
                "公开理由",
                "修订规则",
                "任命",
                "罢免",
                "踢出",
                "移除",
                "开除",
                "冻结",
                "封禁",
            ),
        ),
        ("repair", ("道歉", "赔偿", "补偿", "修复", "悔改", "停止报复", "和解")),
        ("boundary", ("撤离", "撤回", "停止触碰", "结束谈话", "拒绝触碰", "明确边界", "同意")),
        ("access", ("访问", "读取", "下载", "登录", "打开门", "进入系统")),
        ("allocation", ("分配", "发放", "拨付", "调拨", "配额")),
        ("production", ("生产", "劳动", "建造", "种植", "制造", "施工", "耕作", "共同拥有")),
        ("ecology", ("清理河道", "清理垃圾", "保护湿地", "污染河流", "种树", "补种", "生态修复", "排放", "废水")),
        ("disclosure", ("披露", "公开", "告知", "通知")),
        ("control", ("监控", "跟踪", "定位", "限制", "没收", "定时汇报")),
        (
            "exchange",
            (
                "交易",
                "购买",
                "支付",
                "转账",
                "出售",
                "转载",
                "转发",
                "repost",
                "reposting",
            ),
        ),
        ("creation", ("创作", "编写", "开发", "制作")),
        ("defense", ("防卫", "反击", "阻止攻击")),
        ("provision", ("提供", "给予", "赠送")),
        ("relationship", ("问候", "联系", "见面")),
        ("request", ("请求", "要求", "询问", "请教", "问")),
        ("information", ("陈述", "声称", "确认", "解释", "报告", "欺骗", "隐瞒", "谎称", "误导", "讲述", "讲", "说")),
    )
    matches = [
        (len(term), index, family)
        for index, (family, terms) in enumerate(groups)
        for term in terms
        if term in text
    ]
    if matches:
        return max(matches, key=lambda item: (item[0], -item[1]))[2]
    return current if current in allowed and current != "unknown" else "other"


def _span_refs_for_evidence(
    evidence_ids: list[str],
    evidence_by_id: Mapping[str, EvidenceRef],
) -> list[str]:
    refs: set[str] = set()
    for evidence_id in evidence_ids:
        evidence = evidence_by_id.get(evidence_id)
        if evidence is not None:
            refs.update(evidence.span_ids)
    return sorted(refs)


def _rewrite_evidence_id(
    ref: str,
    evidence_slots: Mapping[str, str],
    segment_spans: Mapping[str, str] | None = None,
    known_span_ids: set[str] | None = None,
    span_evidence_ids: Mapping[str, str] | None = None,
) -> str:
    if ref in evidence_slots:
        return evidence_slots[ref]
    if ref in set(evidence_slots.values()):
        return ref
    if ref.startswith("seg-") and segment_spans is not None and ref in segment_spans:
        # Models sometimes cite the canonical segment id in field evidence.
        # The segment's source span is the actual evidence reference.
        span_id = segment_spans[ref]
        mapped = span_evidence_ids.get(span_id) if span_evidence_ids else None
        return mapped or span_id
    if ref.startswith("span-"):
        # Real models sometimes cite a source span directly.  Span refs are
        # valid evidence inputs and are checked later against segmentation.
        if known_span_ids is not None and ref not in known_span_ids:
            raise ObservationNormalizationError(
                "evidence_reference_missing",
                f"field evidence references an unknown segmentation span: {ref}",
                object_ref=ref,
            )
        mapped = span_evidence_ids.get(ref) if span_evidence_ids else None
        return mapped or ref
    raise ObservationNormalizationError(
        "evidence_reference_missing",
        f"field evidence references an unknown evidence id or slot: {ref}",
        object_ref=ref,
    )


_FINAL_FIELD_MODELS: dict[str, Any] = {
    "entity": Entity,
    "resource": Resource,
    "proposition": Proposition,
    "event": Event,
    "outcome": Outcome,
    "claim": Claim,
    "consent": Consent,
    "authorization": Authorization,
    "permission_scope": PermissionScope,
    "condition": Condition,
    "edge": Edge,
    "evidence": EvidenceRef,
    "decision_context": ObservationDecisionContext,
    "case_context": ObservationCaseContext,
}


def _canonical_field_name(
    object_type: str,
    field_name: str,
) -> str:
    if object_type == "authorization" and field_name == "redelegable":
        return "delegable"
    if object_type == "consent" and field_name.startswith("quality_"):
        quality_field = field_name.removeprefix("quality_")
        if quality_field in ConsentQuality.model_fields:
            return f"quality.{quality_field}"
    model = _FINAL_FIELD_MODELS.get(object_type)
    if model is None:
        return field_name
    available = set(model.model_fields)
    if field_name in available:
        return field_name
    candidates: list[str] = []
    if field_name.endswith("_slot"):
        candidates.append(f"{field_name[:-5]}_id")
    if field_name.endswith("_slots"):
        stem = field_name[:-6]
        candidates.extend((f"{stem}_ids", f"{stem}_refs"))
    for candidate in candidates:
        if candidate in available:
            return candidate
    raise ObservationNormalizationError(
        "unknown_field_evidence_path",
        f"field path has no canonical field {field_name!r} on {object_type}",
        object_ref=field_name,
    )


def _rewrite_slot_path(
    path: str,
    maps: Mapping[str, Mapping[str, str]],
    aliases: Mapping[str, str] | None = None,
) -> str:
    parts = path.split(".")
    if path in {"outcomes", "edges"}:
        # The observation contract permits a root-level declaration when an
        # occurred event has no stated outcome or edge.  There is no concrete
        # slot to bind in that case.
        return path
    if len(parts) < 2 or not parts[0] or not parts[1]:
        raise ObservationNormalizationError(
            "unknown_field_evidence_path",
            f"field path must have an object type and slot/id: {path!r}",
            object_ref=path,
        )
    if aliases and parts[0] in aliases:
        replacement = aliases[parts[0]]
        parts = [*replacement.split("."), *parts[1:]]
    elif aliases and len(parts) >= 2 and f"{parts[0]}.{parts[1]}" in aliases:
        replacement = aliases[f"{parts[0]}.{parts[1]}"]
        parts = [*replacement.split("."), *parts[2:]]
    object_type, object_slot = parts[0], parts[1]
    field_parts = parts[2:]
    slot_map = maps.get(object_type)
    if slot_map is not None:
        if object_slot not in slot_map:
            raise ObservationNormalizationError(
                "unknown_field_evidence_path",
                f"field path references an unknown {object_type} slot: {object_slot}",
                object_ref=path,
            )
        parts[1] = slot_map[object_slot]
        if not field_parts:
            raise ObservationNormalizationError(
                "unknown_field_evidence_path",
                f"field path must name a field on {object_type}: {path!r}",
                object_ref=path,
            )
        field_head = field_parts[0].split("[", 1)[0]
        parts[2] = _canonical_field_name(object_type, field_head)
    elif object_type not in {
        "decision_context",
        "case_context",
        "document",
        "document_set",
        "segmentation",
        "evidence",
    }:
        raise ObservationNormalizationError(
            "unknown_field_evidence_path",
            f"field path has an unknown object type: {object_type}",
            object_ref=path,
        )
    elif object_type in {"decision_context", "case_context"}:
        parts[1] = _canonical_field_name(object_type, object_slot)
    return ".".join(parts)


def _field_path_aliases(drafts: Iterable[Any]) -> dict[str, str]:
    collections = (
        ("evidence", "evidence"),
        ("entities", "entity"),
        ("resources", "resource"),
        ("propositions", "proposition"),
        ("events", "event"),
        ("outcomes", "outcome"),
        ("conditions", "condition"),
        ("edges", "edge"),
        ("claims", "claim"),
        ("consents", "consent"),
        ("authorizations", "authorization"),
        ("permission_scopes", "permission_scope"),
    )
    aliases: dict[str, str] = {}
    slot_field_by_singular = {"authorization": "grant_slot"}
    for draft in drafts:
        for plural, singular in collections:
            items = getattr(draft, plural, ()) or ()
            for index, item in enumerate(items):
                slot = getattr(
                    item,
                    slot_field_by_singular.get(singular, f"{singular}_slot"),
                    None,
                )
                if not isinstance(slot, str) or not slot:
                    continue
                target = f"{singular}.{slot}"
                aliases[f"{plural}[{index}]"] = target
                aliases[f"{singular}[{index}]"] = target
                aliases[f"{plural}.{index}"] = target
                aliases[f"{singular}.{index}"] = target
                aliases[f"{plural}[{slot}]"] = target
                aliases[f"{singular}[{slot}]"] = target
                aliases[f"{plural}.{slot}"] = target
                aliases[f"{singular}.{slot}"] = target
                slot_variants = {slot}
                if slot.startswith("ev-"):
                    slot_variants.add("evt-" + slot.removeprefix("ev-"))
                elif slot.startswith("evt-"):
                    slot_variants.add("ev-" + slot.removeprefix("evt-"))
                if slot.startswith("clm-"):
                    slot_variants.add("claim-" + slot.removeprefix("clm-"))
                elif slot.startswith("claim-"):
                    slot_variants.add("clm-" + slot.removeprefix("claim-"))
                for variant in slot_variants - {slot}:
                    variant_target = f"{singular}.{slot}"
                    aliases[f"{plural}[{variant}]"] = variant_target
                    aliases[f"{singular}[{variant}]"] = variant_target
                    aliases[f"{plural}.{variant}"] = variant_target
                    aliases[f"{singular}.{variant}"] = variant_target
    return aliases


def _rewrite_field_evidence(
    drafts: list[Any],
    maps: Mapping[str, Mapping[str, str]],
    evidence_slots: Mapping[str, str],
    segment_spans: Mapping[str, str] | None = None,
    known_span_ids: set[str] | None = None,
    span_evidence_ids: Mapping[str, str] | None = None,
    review_items: list[ReviewItem] | None = None,
    created_at: datetime | None = None,
) -> dict[str, list[str]]:
    merged: dict[str, set[str]] = {}
    aliases = _field_path_aliases(drafts)
    for draft in drafts:
        for path, refs in draft.field_evidence.items():
            try:
                canonical_path = _rewrite_slot_path(
                    path,
                    {**maps, "evidence": evidence_slots},
                    aliases,
                )
            except ObservationNormalizationError as exc:
                if review_items is not None and created_at is not None:
                    review_items.append(
                        ReviewItem(
                            review_id=_review_id("field_evidence_path_invalid", path),
                            review_reason="field_evidence_path_invalid",
                            subject_refs=[path],
                            stage=ReviewStage.NORMALIZATION,
                            severity=ReviewSeverity.WARNING,
                            evidence_refs=[
                                _rewrite_evidence_id(
                                    ref,
                                    evidence_slots,
                                    segment_spans,
                                    known_span_ids,
                                    span_evidence_ids,
                                )
                                for ref in refs
                                if ref in evidence_slots
                                or ref in set(evidence_slots.values())
                            ],
                            candidate_values=[path, str(exc)],
                            recompute_required=False,
                            created_at=created_at,
                        )
                    )
                continue
            normalized_refs: list[str] = []
            for ref in refs:
                try:
                    normalized_refs.append(
                        _rewrite_evidence_id(
                            ref,
                            evidence_slots,
                            segment_spans,
                            known_span_ids,
                            span_evidence_ids,
                        )
                    )
                except ObservationNormalizationError as exc:
                    if review_items is not None and created_at is not None:
                        review_items.append(
                            ReviewItem(
                                review_id=_review_id(
                                    "field_evidence_ref_invalid",
                                    canonical_path,
                                    str(ref),
                                ),
                                review_reason="field_evidence_ref_invalid",
                                subject_refs=[canonical_path],
                                stage=ReviewStage.NORMALIZATION,
                                severity=ReviewSeverity.ERROR,
                                blocking_refs=[canonical_path],
                                candidate_values=[str(ref), str(exc)],
                                status=ReviewStatus.OPEN,
                                recompute_required=True,
                                created_at=created_at,
                            )
                        )
            if normalized_refs:
                canonical_paths = [canonical_path]
                if (
                    path.rsplit(".", 1)[-1] == "outcome_slots"
                    and canonical_path.endswith(".outcome_refs")
                ):
                    # Keep the legacy root lookup while binding the canonical
                    # final Event field. Older callers used outcome_slots even
                    # though the final model exposes outcome_refs.
                    canonical_paths.append(
                        canonical_path.removesuffix("outcome_refs")
                        + "outcome_slots"
                    )
                for canonical_field_path in canonical_paths:
                    merged.setdefault(canonical_field_path, set()).update(
                        normalized_refs
                    )
    return {path: sorted(refs) for path, refs in sorted(merged.items())}


def _rewrite_structured_records(
    drafts: list[Any],
    maps: Mapping[str, Mapping[str, str]],
    evidence_slots: Mapping[str, str],
    segment_spans: Mapping[str, str] | None = None,
    known_span_ids: set[str] | None = None,
    span_evidence_ids: Mapping[str, str] | None = None,
    review_items: list[ReviewItem] | None = None,
    created_at: datetime | None = None,
) -> tuple[list[UnknownField], list[NotApplicableField]]:
    unknown_fields: list[UnknownField] = []
    not_applicable_fields: list[NotApplicableField] = []
    aliases = _field_path_aliases(drafts)
    for draft in drafts:
        for item in draft.unknown_fields:
            try:
                unknown_fields.append(
                    item.model_copy(
                        update={
                            "path": _rewrite_slot_path(item.path, maps, aliases),
                            "evidence_refs": [
                                _rewrite_evidence_id(
                                    ref,
                                    evidence_slots,
                                    segment_spans,
                                    known_span_ids=known_span_ids,
                                    span_evidence_ids=span_evidence_ids,
                                )
                                for ref in item.evidence_refs
                            ],
                        }
                    )
                )
            except ObservationNormalizationError as exc:
                if review_items is not None and created_at is not None:
                    review_items.append(
                        ReviewItem(
                            review_id=_review_id("unknown_field_path_invalid", item.path),
                            review_reason="unknown_field_path_invalid",
                            subject_refs=[item.path],
                            stage=ReviewStage.NORMALIZATION,
                            severity=ReviewSeverity.WARNING,
                            candidate_values=[item.path, str(exc)],
                            recompute_required=False,
                            created_at=created_at,
                        )
                    )
        for item in draft.not_applicable_fields:
            try:
                not_applicable_fields.append(
                    item.model_copy(
                        update={"path": _rewrite_slot_path(item.path, maps, aliases)}
                    )
                )
            except ObservationNormalizationError as exc:
                if review_items is not None and created_at is not None:
                    review_items.append(
                        ReviewItem(
                            review_id=_review_id("not_applicable_field_path_invalid", item.path),
                            review_reason="not_applicable_field_path_invalid",
                            subject_refs=[item.path],
                            stage=ReviewStage.NORMALIZATION,
                            severity=ReviewSeverity.WARNING,
                            candidate_values=[item.path, str(exc)],
                            recompute_required=False,
                            created_at=created_at,
                        )
                    )
    return unknown_fields, not_applicable_fields


def _object_field_evidence(
    field_evidence: Mapping[str, list[str]],
    object_type: str,
    object_id: str,
) -> dict[str, list[str]]:
    prefix = f"{object_type}.{object_id}."
    model = _FINAL_FIELD_MODELS.get(object_type)
    final_fields = set(model.model_fields) if model is not None else set()
    return {
        path[len(prefix) :]: list(refs)
        for path, refs in sorted(field_evidence.items())
        if path.startswith(prefix)
        and (
            not final_fields
            or path[len(prefix) :].split(".", 1)[0] in final_fields
        )
    }


def _require_decisive_evidence(
    field_evidence: Mapping[str, list[str]],
    path: str,
    *,
    subject_ref: str,
    review_items: list[ReviewItem],
    created_at: datetime,
    severity: ReviewSeverity = ReviewSeverity.ERROR,
) -> bool:
    if field_evidence.get(path):
        return True
    review_items.append(
        ReviewItem(
            review_id=_review_id("decisive_field_evidence_missing", subject_ref, path),
            review_reason="decisive_field_evidence_missing",
            subject_refs=[subject_ref],
            stage=ReviewStage.NORMALIZATION,
            severity=severity,
            blocking_refs=[path],
            status=ReviewStatus.OPEN,
            recompute_required=True,
            created_at=created_at,
        )
    )
    return False


def _is_decisive_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return value.strip() not in {"", "unknown", "not_applicable"}
    if isinstance(value, (list, tuple, set, dict)):
        return bool(value)
    if isinstance(value, MemberSet):
        return bool(value.known or value.unknown_members)
    return True


def _unknown_member_set() -> MemberSet:
    return MemberSet(
        known=[],
        unknown_members=[],
        closure=Closure.UNKNOWN,
        quantifier=MemberQuantifier.UNKNOWN,
    )


def _apply_decisive_evidence(
    field_evidence: dict[str, list[str]],
    object_type: str,
    object_id: str,
    values: Mapping[str, Any],
    *,
    enforce: bool,
    review_items: list[ReviewItem],
    unknown_fields: list[UnknownField],
    created_at: datetime,
) -> set[str]:
    """Fail closed when a decisive field has no field-level evidence binding."""

    missing: set[str] = set()
    if not enforce:
        return missing
    for rule in DECISIVE_FIELD_EVIDENCE_RULES:
        if rule.object_type != object_type:
            continue
        value = values.get(rule.field_name)
        if rule.required_when == "decisive" and not _is_decisive_value(value):
            continue
        path = f"{object_type}.{object_id}.{rule.field_name}"
        if field_evidence.get(path):
            continue
        missing.add(rule.field_name)
        _require_decisive_evidence(
            field_evidence,
            path,
            subject_ref=object_id,
            review_items=review_items,
            created_at=created_at,
        )
        unknown_fields.append(
            UnknownField(
                path=path,
                reason=UnknownReason.EVIDENCE_MISSING,
                review_required=True,
            )
        )
    return missing


def _apply_object_evidence_fallback(
    field_evidence: dict[str, list[str]],
    object_type: str,
    object_id: str,
    values: Mapping[str, Any],
    evidence_refs: Sequence[str],
    *,
    allow: bool,
    review_items: list[ReviewItem],
    created_at: datetime,
    extra_fields: Sequence[str] = (),
) -> None:
    """Bind decisive fields to the object's evidence when the model omits per-field refs.

    This is a compatibility path, never an evidence invention: an object with no
    evidence receives no fallback, and every applied fallback is surfaced as a
    warning review item.
    """

    if not allow or not evidence_refs:
        return
    field_names = [
        rule.field_name
        for rule in DECISIVE_FIELD_EVIDENCE_RULES
        if rule.object_type == object_type
        and (
            rule.required_when != "decisive"
            or _is_decisive_value(values.get(rule.field_name))
        )
    ]
    field_names.extend(
        field_name
        for field_name in extra_fields
        if _is_decisive_value(values.get(field_name))
    )
    missing: list[str] = []
    for field_name in dict.fromkeys(field_names):
        path = f"{object_type}.{object_id}.{field_name}"
        if field_evidence.get(path):
            continue
        field_evidence[path] = sorted(set(evidence_refs))
        missing.append(field_name)
    if not missing:
        return
    review_items.append(
        ReviewItem(
            review_id=_review_id("field_evidence_object_fallback", object_id),
            review_reason="field_evidence_object_fallback",
            subject_refs=[object_id],
            stage=ReviewStage.NORMALIZATION,
            severity=ReviewSeverity.WARNING,
            evidence_refs=sorted(set(evidence_refs)),
            candidate_values=missing,
            status=ReviewStatus.OPEN,
            recompute_required=False,
            created_at=created_at,
        )
    )


def _normalize_member_set(
    member_set: Any,
    maps: Mapping[str, Mapping[str, str]],
    evidence_slots: Mapping[str, str],
) -> MemberSet:
    known = []
    for member in member_set.known:
        resolved_ref_kind = member.ref_kind
        slot_map = maps.get(resolved_ref_kind)
        if slot_map is None or member.slot not in slot_map:
            candidates = [
                ref_kind
                for ref_kind, candidate_map in maps.items()
                if member.slot in candidate_map
            ]
            if len(candidates) == 1:
                resolved_ref_kind = candidates[0]
                slot_map = maps[resolved_ref_kind]
        _require(
            slot_map is not None and member.slot in slot_map,
            "cross_reference_missing",
            f"unresolved member reference: {member.ref_kind}:{member.slot}",
            member.slot,
        )
        known.append(
            MemberRef(
                ref_kind=resolved_ref_kind,
                object_ref=slot_map[member.slot],
                role=member.role,
                qualifier=member.qualifier,
            )
        )
    unknown_members = []
    for member in member_set.unknown_members:
        missing_evidence = set(member.evidence_refs) - set(evidence_slots)
        preserved_source_refs = {
            ref
            for ref in member.evidence_refs
            if ref.startswith(("span-", "seg-"))
        }
        _require(
            not (missing_evidence - preserved_source_refs),
            "evidence_reference_missing",
            f"unknown member references missing evidence: {sorted(missing_evidence)}",
            member.unknown_member_id,
        )
        unknown_members.append(
            member.model_copy(
                update={
                    "evidence_refs": [
                        (
                            ref
                            if ref.startswith(("span-", "seg-"))
                            else evidence_slots.get(ref, ref)
                        )
                        for ref in member.evidence_refs
                    ]
                }
            )
        )
    return MemberSet(
        known=known,
        unknown_members=unknown_members,
        closure=member_set.closure,
        quantifier=member_set.quantifier,
    )


def _mirror_resource_members(
    object_refs: MemberSet,
    resource_refs: MemberSet,
) -> MemberSet:
    known = {
        (item.ref_kind, item.object_ref, item.role or ""): item
        for item in resource_refs.known
    }
    unknown = {
        item.unknown_member_id: item for item in resource_refs.unknown_members
    }
    for item in object_refs.known:
        if item.ref_kind == "resource":
            known[(item.ref_kind, item.object_ref, item.role or "")] = item
    for item in object_refs.unknown_members:
        if item.kind_hint == "resource":
            unknown[item.unknown_member_id] = item
    return MemberSet(
        known=sorted(
            known.values(),
            key=lambda item: (item.ref_kind, item.object_ref, item.role or ""),
        ),
        unknown_members=sorted(
            unknown.values(),
            key=lambda item: item.unknown_member_id,
        ),
        closure=(
            Closure.UNKNOWN
            if unknown or resource_refs.closure == "unknown"
            else resource_refs.closure
        ),
        quantifier=resource_refs.quantifier,
    )


def _normalize_object_ref(
    ref: Any,
    maps: Mapping[str, Mapping[str, str]],
) -> FinalObjectRef:
    slot_map = maps.get(ref.ref_kind)
    _require(
        slot_map is not None and ref.slot in slot_map,
        "cross_reference_missing",
        f"unresolved object reference: {ref.ref_kind}:{ref.slot}",
        ref.slot,
    )
    return FinalObjectRef(
        ref_kind=ref.ref_kind,
        object_ref=slot_map[ref.slot],
        role=ref.role,
    )


def _normalize_condition_expression(
    expression: Any,
    maps: Mapping[str, Mapping[str, str]],
    evidence_slots: Mapping[str, str],
    condition_ids: Mapping[str, str],
    object_ref: str,
) -> ConditionExpression:
    terms: list[ConditionTerm] = []
    for term in expression.terms:
        final_ref = None
        if term.term_kind == ConditionTermKind.OBJECT_REF:
            final_ref = _normalize_object_ref(
                DraftObjectRef(
                    ref_kind=term.ref_kind,
                    slot=term.slot,
                    role=None,
                ),
                maps,
            )
        elif term.term_kind == ConditionTermKind.PROPOSITION_REF:
            proposition_map = maps.get("proposition", {})
            _require(
                term.slot in proposition_map,
                "cross_reference_missing",
                "condition proposition term is missing",
                object_ref,
            )
            final_ref = FinalObjectRef(
                ref_kind="proposition",
                object_ref=proposition_map[term.slot],
                role=None,
            )
        elif term.term_kind == ConditionTermKind.CONDITION_REF:
            _require(
                term.slot in condition_ids,
                "cross_reference_missing",
                "condition reference term is missing",
                object_ref,
            )
            final_ref = FinalObjectRef(
                ref_kind="condition",
                object_ref=condition_ids[term.slot],
                role=None,
            )
        terms.append(
            ConditionTerm(
                term_kind=term.term_kind,
                value=term.value,
                member_set=(
                    _normalize_member_set(term.member_set, maps, evidence_slots)
                    if term.member_set is not None
                    else None
                ),
                object_ref=final_ref,
            )
        )
    missing_condition_refs = set(expression.condition_refs) - set(condition_ids)
    _require(
        not missing_condition_refs,
        "cross_reference_missing",
        f"condition expression references missing conditions: {sorted(missing_condition_refs)}",
        object_ref,
    )
    return ConditionExpression(
        operator=expression.operator,
        terms=terms,
        condition_refs=[
            condition_ids[condition_ref]
            for condition_ref in expression.condition_refs
        ],
        comparator=expression.comparator,
    )


def _span_index(
    segmentation: SemanticSegmentationSnapshot,
) -> dict[str, Any]:
    spans: dict[str, Any] = {}
    for segment in segmentation.segments:
        spans[segment.source_span.span_id] = segment.source_span
    for context in segmentation.contexts:
        for span_id in context.anchor_span_refs:
            if span_id not in spans:
                spans[span_id] = None
    for mention in segmentation.mentions:
        spans[mention.source_span.span_id] = mention.source_span
    return spans


def _span_evidence_index(
    evidence_items: Iterable[EvidenceRef],
    span_index: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    candidates: dict[str, set[str]] = {}
    evidence_items = list(evidence_items)
    for evidence in evidence_items:
        for span_id in evidence.span_ids:
            candidates.setdefault(span_id, set()).add(evidence.evidence_id)
    resolved = {
        span_id: next(iter(evidence_ids))
        for span_id, evidence_ids in candidates.items()
        if len(evidence_ids) == 1
    }
    if not span_index:
        return resolved

    evidence_spans = [
        (evidence.evidence_id, span_index.get(span_id))
        for evidence in evidence_items
        for span_id in evidence.span_ids
    ]
    for span_id, span in span_index.items():
        if span_id in resolved or span is None:
            continue
        containing = {
            evidence_id
            for evidence_id, parent in evidence_spans
            if parent is not None
            and parent.document_id == span.document_id
            and parent.start <= span.start
            and span.end <= parent.end
        }
        if len(containing) == 1:
            resolved[span_id] = next(iter(containing))
    return resolved


def _extend_evidence_reference_aliases(
    evidence_items: Iterable[EvidenceRef],
    evidence_ids: Mapping[str, str],
    evidence_known: Mapping[str, datetime],
    segmentation: SemanticSegmentationSnapshot,
    span_evidence_ids: Mapping[str, str],
) -> tuple[dict[str, str], dict[str, datetime]]:
    aliases = dict(evidence_ids)
    known_aliases = dict(evidence_known)
    known_by_id = {
        evidence.evidence_id: evidence.known_at
        for evidence in evidence_items
    }
    for evidence in evidence_items:
        aliases.setdefault(evidence.evidence_id, evidence.evidence_id)
        known_aliases.setdefault(evidence.evidence_id, evidence.known_at)
    for span_id, evidence_id in span_evidence_ids.items():
        if evidence_id not in known_by_id:
            continue
        aliases.setdefault(span_id, evidence_id)
        known_aliases.setdefault(span_id, known_by_id[evidence_id])
    for segment in segmentation.segments:
        evidence_id = span_evidence_ids.get(segment.source_span.span_id)
        if evidence_id is None or evidence_id not in known_by_id:
            continue
        aliases.setdefault(segment.segment_id, evidence_id)
        known_aliases.setdefault(segment.segment_id, known_by_id[evidence_id])
    return aliases, known_aliases


def _validate_segment_refs(
    refs: list[str],
    segment_ids: set[str],
    object_ref: str,
) -> None:
    missing = set(refs) - segment_ids
    _require(
        not missing,
        "cross_case_reference",
        f"unknown segment refs: {sorted(missing)}",
        object_ref,
    )


def _validate_segment_relation_closure(
    refs: list[str],
    segmentation: SemanticSegmentationSnapshot,
    object_ref: str,
) -> None:
    unique_refs = set(refs)
    if len(unique_refs) <= 1:
        return
    adjacency: dict[str, set[str]] = {segment_id: set() for segment_id in unique_refs}
    for relation in segmentation.discourse_relations:
        left = relation.from_fact_ref.object_ref
        right = relation.to_fact_ref.object_ref
        if left in adjacency and right in adjacency and left != right:
            adjacency[left].add(right)
            adjacency[right].add(left)
    start = next(iter(unique_refs))
    visited = {start}
    stack = [start]
    while stack:
        current = stack.pop()
        for neighbor in adjacency[current]:
            if neighbor not in visited:
                visited.add(neighbor)
                stack.append(neighbor)
    _require(
        visited == unique_refs,
        "cross_segment_relation_missing",
        "multi-segment evidence lacks a discourse relation closure",
        object_ref,
    )


def _validate_utterance_relation_closure(
    primary_utterance_ref: str | None,
    supporting_utterance_refs: list[str],
    segmentation: SemanticSegmentationSnapshot,
    object_ref: str,
) -> None:
    if not supporting_utterance_refs:
        return
    _require(
        primary_utterance_ref is not None,
        "cross_reference_missing",
        "supporting utterances require a primary utterance",
        object_ref,
    )
    utterances = {
        utterance.utterance_id: utterance for utterance in segmentation.utterances
    }
    referenced_ids = {primary_utterance_ref, *supporting_utterance_refs}
    missing = referenced_ids - set(utterances)
    _require(
        not missing,
        "cross_case_reference",
        f"utterance relation closure contains unknown utterances: {sorted(missing)}",
        object_ref,
    )
    _validate_segment_relation_closure(
        [utterances[utterance_id].segment_id for utterance_id in referenced_ids],
        segmentation,
        object_ref,
    )


def _normalize_mention_spans(
    spans: list[Any],
    segmentation: SemanticSegmentationSnapshot,
    source_text: str,
) -> list[FinalMentionSpan]:
    segments = {segment.segment_id: segment for segment in segmentation.segments}
    normalized: list[FinalMentionSpan] = []
    for mention_span in spans:
        segment = segments.get(mention_span.segment_ref)
        _require(
            segment is not None,
            "cross_case_reference",
            "mention span segment does not exist",
            mention_span.segment_ref,
        )
        segment_start = segment.source_span.start
        segment_end = segment.source_span.end
        start = mention_span.start
        end = mention_span.end
        if not (segment_start <= start < end <= segment_end):
            segment_length = segment_end - segment_start
            _require(
                0 <= start < end <= segment_length,
                "span_range_invalid",
                "mention span is outside its segment",
                mention_span.segment_ref,
            )
            start += segment_start
            end += segment_start
        normalized.append(
            FinalMentionSpan(
                segment_ref=mention_span.segment_ref,
                segment_span_id=segment.source_span.span_id,
                start=start,
                end=end,
                text_sha256=raw_span_hash(
                    source_text[start:end]
                ),
            )
        )
    return normalized


def _normalize_evidence(
    drafts: list[Any],
    segmentation: SemanticSegmentationSnapshot,
    context: ObservationNormalizationContext,
) -> tuple[list[EvidenceRef], dict[str, str], dict[str, datetime]]:
    spans = _span_index(segmentation)
    evidence_by_slot: dict[str, EvidenceRef] = {}
    for evidence in drafts:
        _require(
            evidence.evidence_slot not in evidence_by_slot,
            "duplicate_slot",
            f"duplicate evidence slot: {evidence.evidence_slot}",
            evidence.evidence_slot,
        )
        known_at = context.evidence_known_at.get(
            evidence.evidence_slot,
            evidence.observed_at or context.source_known_at,
        )
        _require(
            known_at >= context.source_known_at,
            "time_order_invalid",
            "evidence known_at is earlier than source_known_at",
            evidence.evidence_slot,
        )
        _require(
            known_at <= context.evidence_cutoff,
            "future_evidence",
            "evidence known_at is later than evidence_cutoff",
            evidence.evidence_slot,
        )
        if evidence.observed_at is not None:
            _require(
                context.source_known_at
                <= evidence.observed_at
                <= context.evidence_cutoff,
                "time_order_invalid",
                "evidence observed_at must fall within source_known_at and evidence_cutoff",
                evidence.evidence_slot,
            )
        if evidence.source_type == "utterance":
            utterance_ids = {
                utterance.utterance_id for utterance in segmentation.utterances
            }
            _require(
                evidence.source_id in utterance_ids
                or evidence.source_id in spans,
                "cross_case_reference",
                "utterance evidence source does not exist in segmentation",
                evidence.evidence_slot,
            )
        missing_spans = set(evidence.span_ids) - set(spans)
        _require(
            not missing_spans,
            "cross_case_reference",
            f"evidence contains unknown spans: {sorted(missing_spans)}",
            evidence.evidence_slot,
        )
        span_hashes = sorted(
            span.text_sha256
            for span in (spans[span_id] for span_id in evidence.span_ids)
            if span is not None
        )
        evidence_id = _canonical_id(
            "evidence",
            {
                "case_id": context.case_id,
                "slot": evidence.evidence_slot,
                "source_id": evidence.source_id,
                "span_ids": sorted(evidence.span_ids),
                "span_hashes": span_hashes,
                "source_hash": evidence.source_hash,
                "observed_at": evidence.observed_at.isoformat() if evidence.observed_at else None,
                "known_at": known_at.isoformat(),
            },
        )
        evidence_by_slot[evidence.evidence_slot] = EvidenceRef(
            evidence_id=evidence_id,
            evidence_slot=evidence.evidence_slot,
            source_id=evidence.source_id,
            source_type=evidence.source_type,
            span_ids=sorted(evidence.span_ids),
            span_sha256=(
                canonical_hash(span_hashes)
                if len(span_hashes) > 1
                else (span_hashes[0] if span_hashes else None)
            ),
            record_locator=evidence.record_locator,
            observed_at=evidence.observed_at,
            known_at=known_at,
            source_hash=evidence.source_hash,
            independence_group=evidence.independence_group,
            reliability=evidence.reliability,
        )
    id_by_slot = {
        slot: evidence.evidence_id for slot, evidence in evidence_by_slot.items()
    }
    known_by_slot = {
        slot: evidence.known_at for slot, evidence in evidence_by_slot.items()
    }
    return list(evidence_by_slot.values()), id_by_slot, known_by_slot


def _object_time(
    evidence_slots: list[str],
    evidence_known: Mapping[str, datetime],
    fallback: datetime,
) -> datetime:
    known = [evidence_known[slot] for slot in evidence_slots if slot in evidence_known]
    return min(known) if known else fallback


def _object_closed_time(
    evidence_slots: list[str],
    evidence_known: Mapping[str, datetime],
    fallback: datetime,
) -> datetime:
    known = [evidence_known[slot] for slot in evidence_slots if slot in evidence_known]
    return max(known) if known else fallback


def _object_times(
    evidence_slots: list[str],
    evidence_known: Mapping[str, datetime],
    fallback: datetime,
) -> tuple[datetime, datetime]:
    return (
        _object_time(evidence_slots, evidence_known, fallback),
        _object_closed_time(evidence_slots, evidence_known, fallback),
    )


def _draft_interval_start(value: Any) -> datetime | None:
    start = value.get("start") if isinstance(value, Mapping) else getattr(value, "start", None)
    if isinstance(start, str):
        return datetime.fromisoformat(start.replace("Z", "+00:00"))
    return start if isinstance(start, datetime) else None


def _draft_interval_payload(value: Any) -> Any:
    if value is None:
        return None
    dump = getattr(value, "model_dump", None)
    if callable(dump):
        return dump(mode="json")
    if isinstance(value, Mapping):
        return {
            str(key): _draft_interval_payload(child)
            for key, child in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_draft_interval_payload(child) for child in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


_ACTOR_ROLES = {
    "actor",
    "accessor",
    "agent",
    "consumer",
    "operator",
    "reader",
    "requester",
    "speaker",
    "subject",
    "user",
    "viewer",
    "writer",
}
_AUDIENCE_ROLES = {"audience", "addressee", "recipient"}


def _role_tokens(role: str) -> set[str]:
    return {
        token
        for token in role.casefold().replace("-", "_").split("_")
        if token
    }


def _event_actor_refs(event: Event) -> list[FinalObjectRef]:
    actors: dict[tuple[str, str], FinalObjectRef] = {}
    for participant in event.participants:
        if not _role_tokens(participant.role).intersection(_ACTOR_ROLES):
            continue
        for member in participant.member_set.known:
            actors[(member.ref_kind, member.object_ref)] = FinalObjectRef(
                ref_kind=member.ref_kind,
                object_ref=member.object_ref,
                role=participant.role,
            )
    return sorted(actors.values(), key=lambda item: (item.ref_kind, item.object_ref))


def _event_audience_refs(event: Event) -> set[str]:
    refs = {ref.object_ref for ref in event.audience_refs}
    for participant in event.participants:
        if _role_tokens(participant.role).intersection(_AUDIENCE_ROLES):
            refs.update(member.object_ref for member in participant.member_set.known)
    return refs


def _event_resource_refs(event: Event) -> set[str]:
    refs = {
        member.object_ref
        for member in event.resource_refs.known
        if member.ref_kind == "resource"
    }
    refs.update(
        member.object_ref
        for member in event.object_refs.known
        if member.ref_kind == "resource"
    )
    return refs


def _object_ref_ids(member_set: MemberSet | None) -> set[str]:
    if member_set is None:
        return set()
    return {member.object_ref for member in member_set.known}


def _authorization_status_at(
    grant: Authorization,
    moment: datetime,
    events_by_id: Mapping[str, Event],
) -> AuthorizationStatus:
    if grant.revoked_at is not None and grant.revoked_at <= moment:
        return AuthorizationStatus.REVOKED
    revocation = events_by_id.get(grant.revocation_event_id or "")
    if revocation is not None:
        revocation_time = (
            revocation.event_time.start
            if revocation.event_time is not None
            and revocation.event_time.start is not None
            else revocation.known_at
        )
        if revocation_time <= moment:
            return AuthorizationStatus.REVOKED
    if grant.valid_to is not None and grant.valid_to < moment:
        return AuthorizationStatus.EXPIRED
    if grant.valid_from is not None and grant.valid_from > moment:
        return AuthorizationStatus.NOT_YET_VALID
    if str(grant.status) in {
        "active",
        "revoked",
        "expired",
        "not_yet_valid",
        "superseded",
    }:
        return AuthorizationStatus(str(grant.status))
    if grant.valid_from is not None:
        return AuthorizationStatus.ACTIVE
    return AuthorizationStatus.UNKNOWN


def _consent_status_at(
    consent: Consent,
    moment: datetime,
    events_by_id: Mapping[str, Event],
) -> ConsentStatus:
    if consent.known_at > moment:
        return ConsentStatus.UNKNOWN
    if consent.withdrawn_at is not None and consent.withdrawn_at <= moment:
        return ConsentStatus.WITHDRAWN
    withdrawal = events_by_id.get(consent.withdrawal_event_id or "")
    if withdrawal is not None:
        withdrawal_time = (
            withdrawal.event_time.start
            if withdrawal.event_time is not None
            and withdrawal.event_time.start is not None
            else withdrawal.known_at
        )
        if withdrawal_time <= moment:
            return ConsentStatus.WITHDRAWN
    if consent.valid_to is not None and consent.valid_to < moment:
        return ConsentStatus.EXPIRED
    if consent.valid_from is not None and consent.valid_from > moment:
        return ConsentStatus.NOT_YET_VALID
    if str(consent.status) in {
        "active",
        "withdrawn",
        "expired",
        "not_yet_valid",
        "superseded",
    }:
        return ConsentStatus(str(consent.status))
    if consent.valid_from is not None:
        return ConsentStatus.ACTIVE
    return ConsentStatus.UNKNOWN


def _action_match(event: Event, scope: PermissionScope) -> ScopeMatchStatus:
    if not scope.actions:
        return (
            ScopeMatchStatus.UNKNOWN
            if scope.closure == Closure.OPEN
            else ScopeMatchStatus.MISMATCH
        )
    event_family = event.action_family.strip().casefold()
    event_term = event.action_term.strip().casefold()
    for action in scope.actions:
        family = action.family.strip().casefold()
        term = action.term.strip().casefold()
        if family in {"*", "any"} or (
            family == event_family and term in {"*", "any", event_term}
        ):
            return ScopeMatchStatus.MATCH
    return ScopeMatchStatus.MISMATCH


def _resource_match(
    event: Event,
    scope: PermissionScope,
    resources_by_id: Mapping[str, Resource],
) -> ScopeMatchStatus:
    event_resources = _event_resource_refs(event)
    scope_resources = _object_ref_ids(scope.resources)
    if not event_resources:
        return ScopeMatchStatus.UNKNOWN
    if event_resources.intersection(scope_resources):
        return ScopeMatchStatus.MATCH
    if scope.resources.unknown_members or event.resource_refs.unknown_members:
        return ScopeMatchStatus.UNKNOWN
    if scope_resources:
        return ScopeMatchStatus.MISMATCH
    if scope.closure == Closure.OPEN:
        return ScopeMatchStatus.UNKNOWN
    return ScopeMatchStatus.MISMATCH


def _text_option_match(
    actual: str | None,
    allowed: list[str],
    *,
    unrestricted: ScopeMatchStatus = ScopeMatchStatus.NOT_APPLICABLE,
) -> ScopeMatchStatus:
    if not allowed:
        return unrestricted
    if actual is None or not actual.strip() or actual.strip().casefold() in {
        "unknown",
        "not_stated",
    }:
        return ScopeMatchStatus.UNKNOWN
    return (
        ScopeMatchStatus.MATCH
        if actual.strip().casefold()
        in {value.strip().casefold() for value in allowed}
        else ScopeMatchStatus.MISMATCH
    )


def _audience_match(event: Event, scope: PermissionScope) -> ScopeMatchStatus:
    scope_audience = _object_ref_ids(scope.audiences)
    actual = _event_audience_refs(event)
    if not scope_audience:
        return ScopeMatchStatus.NOT_APPLICABLE
    if not actual:
        return ScopeMatchStatus.UNKNOWN
    if scope.audiences.unknown_members:
        return ScopeMatchStatus.UNKNOWN
    return (
        ScopeMatchStatus.MATCH
        if actual.intersection(scope_audience)
        else ScopeMatchStatus.MISMATCH
    )


def _context_match(event: Event, scope: PermissionScope) -> ScopeMatchStatus:
    return _text_option_match(
        event.access_context or event.context_ref,
        scope.contexts,
    )


def _time_match(
    grant: Authorization,
    action_time: datetime | None,
    events_by_id: Mapping[str, Event],
    scope: PermissionScope | None = None,
) -> ScopeMatchStatus:
    if action_time is None:
        return ScopeMatchStatus.UNKNOWN
    if scope is not None and (
        (scope.valid_to is not None and scope.valid_to < action_time)
        or (scope.valid_from is not None and scope.valid_from > action_time)
        or (scope.effective_at is not None and scope.effective_at > action_time)
    ):
        return ScopeMatchStatus.MISMATCH
    status = _authorization_status_at(grant, action_time, events_by_id)
    if status == AuthorizationStatus.ACTIVE:
        return (
            ScopeMatchStatus.MATCH
            if grant.known_at <= action_time
            else ScopeMatchStatus.MISMATCH
        )
    if status == AuthorizationStatus.UNKNOWN:
        return ScopeMatchStatus.UNKNOWN
    return ScopeMatchStatus.MISMATCH


def _condition_match(
    grant: Authorization,
    scope: PermissionScope,
    action_time: datetime | None,
    conditions_by_id: Mapping[str, Condition],
) -> ScopeMatchStatus:
    condition_ids = list(dict.fromkeys([*scope.conditions, *grant.constraint_condition_ids]))
    if not condition_ids:
        return ScopeMatchStatus.NOT_APPLICABLE
    statuses: list[ScopeMatchStatus] = []
    for condition_id in condition_ids:
        condition = conditions_by_id.get(condition_id)
        if condition is None:
            statuses.append(ScopeMatchStatus.UNKNOWN)
            continue
        if (
            action_time is None
            or condition.evaluation_basis != ConditionEvaluationBasis.ACTION_TIME
            or condition.evaluated_at is None
            or condition.evaluated_at > action_time
        ):
            statuses.append(ScopeMatchStatus.UNKNOWN)
        elif condition.evaluation_status == ConditionEvaluationStatus.TRUE:
            statuses.append(ScopeMatchStatus.MATCH)
        elif condition.evaluation_status == ConditionEvaluationStatus.FALSE:
            statuses.append(ScopeMatchStatus.MISMATCH)
        else:
            statuses.append(ScopeMatchStatus.UNKNOWN)
    return _combine_match_statuses(statuses)


def _limits_match(scope: PermissionScope) -> ScopeMatchStatus:
    return ScopeMatchStatus.UNKNOWN if scope.limits else ScopeMatchStatus.NOT_APPLICABLE


def _exclusions_match(
    event: Event,
    actor_refs: list[FinalObjectRef],
    scope: PermissionScope,
) -> ScopeMatchStatus:
    if not scope.exclusions:
        return ScopeMatchStatus.NOT_APPLICABLE
    used_refs = {
        event.event_id,
        *_event_resource_refs(event),
        *[actor.object_ref for actor in actor_refs],
        *_event_audience_refs(event),
    }
    return (
        ScopeMatchStatus.MISMATCH
        if any(exclusion.object_ref in used_refs for exclusion in scope.exclusions)
        else ScopeMatchStatus.MATCH
    )


def _combine_match_statuses(statuses: list[ScopeMatchStatus]) -> ScopeMatchStatus:
    if ScopeMatchStatus.MISMATCH in statuses:
        return ScopeMatchStatus.MISMATCH
    if ScopeMatchStatus.UNKNOWN in statuses:
        return ScopeMatchStatus.UNKNOWN
    if any(status == ScopeMatchStatus.MATCH for status in statuses):
        return ScopeMatchStatus.MATCH
    return ScopeMatchStatus.NOT_APPLICABLE


def _per_member_result(
    statuses: list[ScopeMatchStatus],
) -> PermissionScopeEvaluationResult:
    if ScopeMatchStatus.MISMATCH in statuses:
        return PermissionScopeEvaluationResult.UNAUTHORIZED
    if ScopeMatchStatus.UNKNOWN in statuses:
        return PermissionScopeEvaluationResult.UNKNOWN
    return PermissionScopeEvaluationResult.AUTHORIZED


def _consent_intersection_for_member(
    *,
    grant: Authorization,
    scope: PermissionScope,
    actor: FinalObjectRef,
    consents: list[Consent],
    action_time: datetime | None,
    events_by_id: Mapping[str, Event],
) -> ConsentIntersectionResult:
    candidates = [
        consent
        for consent in consents
        if (
            consent.consent_id in grant.consent_ids
            if grant.consent_ids
            else consent.permission_scope_id == scope.permission_scope_id
        )
    ]
    relevant = [
        consent
        for consent in candidates
        if actor.object_ref in _object_ref_ids(consent.grantee)
        or consent.grantee.unknown_members
    ]
    if not relevant:
        return (
            ConsentIntersectionResult.UNKNOWN
            if str(grant.authority_basis) == "consent"
            else ConsentIntersectionResult.ALLOWED
        )
    if action_time is None:
        return ConsentIntersectionResult.UNKNOWN
    statuses = [
        _consent_status_at(consent, action_time, events_by_id)
        for consent in relevant
    ]
    if any(status == ConsentStatus.ACTIVE for status in statuses):
        return (
            ConsentIntersectionResult.ALLOWED
            if all(status == ConsentStatus.ACTIVE for status in statuses)
            else ConsentIntersectionResult.PARTIAL
        )
    if all(
        status in {ConsentStatus.WITHDRAWN, ConsentStatus.EXPIRED, ConsentStatus.SUPERSEDED}
        for status in statuses
    ):
        return ConsentIntersectionResult.DENIED
    return ConsentIntersectionResult.UNKNOWN


def _delegation_match(
    *,
    grant: Authorization,
    event: Event,
    scope: PermissionScope,
    action_time: datetime | None,
    authorizations_by_id: Mapping[str, Authorization],
    scopes_by_id: Mapping[str, PermissionScope],
    resources_by_id: Mapping[str, Resource],
    events_by_id: Mapping[str, Event],
) -> ScopeMatchStatus:
    if grant.source_grant_id is None:
        return ScopeMatchStatus.NOT_APPLICABLE
    source = authorizations_by_id.get(grant.source_grant_id)
    if source is None:
        return ScopeMatchStatus.UNKNOWN
    source_scope = scopes_by_id.get(source.permission_scope_id)
    if source_scope is None:
        return ScopeMatchStatus.UNKNOWN
    if str(source.delegable).casefold() not in {
        "yes",
        "true",
        "allowed",
        "delegable",
    }:
        return ScopeMatchStatus.MISMATCH
    delegators = _object_ref_ids(grant.grantor)
    source_grantees = _object_ref_ids(source.grantee)
    if delegators and not delegators.issubset(source_grantees):
        return ScopeMatchStatus.MISMATCH
    return _combine_match_statuses(
        [
            _action_match(event, source_scope),
            _resource_match(event, source_scope, resources_by_id),
            _time_match(source, action_time, events_by_id, source_scope),
        ]
    )


def _evaluate_authorization_for_event(
    *,
    grant: Authorization,
    event: Event,
    scope: PermissionScope,
    consents: list[Consent],
    conditions_by_id: Mapping[str, Condition],
    resources_by_id: Mapping[str, Resource],
    events_by_id: Mapping[str, Event],
    authorizations_by_id: Mapping[str, Authorization],
    scopes_by_id: Mapping[str, PermissionScope],
) -> PermissionScopeEvaluation:
    action_time = (
        event.event_time.start if event.event_time is not None else None
    )
    actor_refs = _event_actor_refs(event)
    grantee_refs = _object_ref_ids(grant.grantee)
    base_statuses = {
        "action": _action_match(event, scope),
        "resource": _resource_match(event, scope, resources_by_id),
        "purpose": _text_option_match(event.access_purpose, scope.purposes),
        "audience": _audience_match(event, scope),
        "context": _context_match(event, scope),
        "time": _time_match(grant, action_time, events_by_id, scope),
        "condition": _condition_match(
            grant, scope, action_time, conditions_by_id
        ),
        "limits": _limits_match(scope),
        "exclusions": _exclusions_match(event, actor_refs, scope),
        "delegation": _delegation_match(
            grant=grant,
            event=event,
            scope=scope,
            action_time=action_time,
            authorizations_by_id=authorizations_by_id,
            scopes_by_id=scopes_by_id,
            resources_by_id=resources_by_id,
            events_by_id=events_by_id,
        ),
    }
    member_results: list[PermissionScopeMemberEvaluation] = []
    for actor in actor_refs:
        grantee_match = (
            ScopeMatchStatus.MATCH
            if actor.object_ref in grantee_refs
            else ScopeMatchStatus.UNKNOWN
            if grant.grantee.unknown_members
            else ScopeMatchStatus.MISMATCH
        )
        consent_result = _consent_intersection_for_member(
            grant=grant,
            scope=scope,
            actor=actor,
            consents=consents,
            action_time=action_time,
            events_by_id=events_by_id,
        )
        member_statuses = [*base_statuses.values(), grantee_match]
        if consent_result in {
            ConsentIntersectionResult.DENIED,
            ConsentIntersectionResult.UNKNOWN,
        }:
            member_statuses.append(ScopeMatchStatus.MISMATCH if consent_result == ConsentIntersectionResult.DENIED else ScopeMatchStatus.UNKNOWN)
        member_results.append(
            PermissionScopeMemberEvaluation(
                member_ref=actor,
                grantee_match=grantee_match,
                consent_intersection_result=consent_result,
                result=_per_member_result(member_statuses),
            )
        )
    grantee_match = _combine_match_statuses(
        [member.grantee_match for member in member_results]
    ) if member_results else ScopeMatchStatus.UNKNOWN
    consent_intersection = _combine_consent_results(
        [member.consent_intersection_result for member in member_results]
    )
    if not member_results:
        result = PermissionScopeEvaluationResult.NOT_APPLICABLE
    elif any(
        member.result == PermissionScopeEvaluationResult.UNAUTHORIZED
        for member in member_results
    ):
        result = PermissionScopeEvaluationResult.UNAUTHORIZED
    elif any(
        member.result == PermissionScopeEvaluationResult.UNKNOWN
        for member in member_results
    ):
        result = PermissionScopeEvaluationResult.UNKNOWN
    else:
        result = PermissionScopeEvaluationResult.AUTHORIZED
    failures = [
        f"{name}_{str(status)}"
        for name, status in base_statuses.items()
        if status in {ScopeMatchStatus.MISMATCH, ScopeMatchStatus.UNKNOWN}
    ]
    if any(
        member.grantee_match == ScopeMatchStatus.MISMATCH
        for member in member_results
    ):
        failures.append("grantee_mismatch")
    if any(
        member.result == PermissionScopeEvaluationResult.UNAUTHORIZED
        and member.grantee_match == ScopeMatchStatus.MATCH
        for member in member_results
    ):
        failures.append("per_member_violation")
    evidence_refs = sorted(
        {
            *grant.evidence_refs,
            *scope.evidence_refs,
            *event.evidence_refs,
            *[
                evidence_ref
                for condition_id in {
                    *scope.conditions,
                    *grant.constraint_condition_ids,
                }
                for evidence_ref in (
                    conditions_by_id.get(condition_id).evidence_refs
                    if conditions_by_id.get(condition_id) is not None
                    else []
                )
            ],
            *[
                evidence_ref
                for consent in consents
                if consent.consent_id in grant.consent_ids
                for evidence_ref in consent.evidence_refs
            ],
        }
    )
    return PermissionScopeEvaluation(
        evaluation_id=_canonical_id(
            "permission-evaluation",
            {
                "event_id": event.event_id,
                "grant_id": grant.grant_id,
                "action_time": action_time.isoformat() if action_time else None,
            },
        ),
        event_id=event.event_id,
        grant_id=grant.grant_id,
        grantee_match=grantee_match,
        action_match=base_statuses["action"],
        resource_match=base_statuses["resource"],
        purpose_match=base_statuses["purpose"],
        audience_match=base_statuses["audience"],
        context_match=base_statuses["context"],
        time_match=base_statuses["time"],
        condition_match=_combine_match_statuses(
            [base_statuses["condition"], base_statuses["delegation"]]
        ),
        limits_match=base_statuses["limits"],
        exclusions_match=base_statuses["exclusions"],
        consent_intersection_result=consent_intersection,
        result=result,
        per_member_results=sorted(
            member_results,
            key=lambda item: (item.member_ref.ref_kind, item.member_ref.object_ref),
        ),
        failure_reason=",".join(failures) if failures else None,
        evaluation_basis=(
            ConditionEvaluationBasis.ACTION_TIME
            if action_time is not None
            else ConditionEvaluationBasis.UNKNOWN
        ),
        decision_time=action_time or grant.first_visible_at,
        first_visible_at=min(
            grant.first_visible_at,
            event.first_visible_at,
            scope.known_at,
        ),
        closed_at=max(grant.closed_at, event.closed_at, scope.known_at),
        evidence_refs=evidence_refs,
    )


def _combine_consent_results(
    results: list[ConsentIntersectionResult],
) -> ConsentIntersectionResult:
    if not results:
        return ConsentIntersectionResult.UNKNOWN
    if ConsentIntersectionResult.DENIED in results:
        return ConsentIntersectionResult.DENIED
    if ConsentIntersectionResult.PARTIAL in results:
        return ConsentIntersectionResult.PARTIAL
    if ConsentIntersectionResult.UNKNOWN in results:
        return ConsentIntersectionResult.UNKNOWN
    return ConsentIntersectionResult.ALLOWED


def _attach_permission_scope_evaluations(
    *,
    events: list[Event],
    resources: list[Resource],
    scopes: list[PermissionScope],
    consents: list[Consent],
    authorizations: list[Authorization],
    conditions: list[Condition],
    decision_time: datetime,
) -> list[Authorization]:
    events_by_id = {event.event_id: event for event in events}
    resources_by_id = {resource.resource_id: resource for resource in resources}
    scopes_by_id = {
        scope.permission_scope_id: scope for scope in scopes
    }
    conditions_by_id = {
        condition.condition_id: condition for condition in conditions
    }
    authorizations_by_id = {
        authorization.grant_id: authorization for authorization in authorizations
    }
    evaluations_by_grant: dict[str, list[PermissionScopeEvaluation]] = {}
    for grant in authorizations:
        scope = scopes_by_id.get(grant.permission_scope_id)
        if scope is None:
            continue
        for event in events:
            action_time = (
                event.event_time.start if event.event_time is not None else None
            )
            if action_time is not None and action_time > decision_time:
                continue
            if str(event.event_kind) == "speech_act":
                continue
            evaluations_by_grant.setdefault(grant.grant_id, []).append(
                _evaluate_authorization_for_event(
                    grant=grant,
                    event=event,
                    scope=scope,
                    consents=consents,
                    conditions_by_id=conditions_by_id,
                    resources_by_id=resources_by_id,
                    events_by_id=events_by_id,
                    authorizations_by_id=authorizations_by_id,
                    scopes_by_id=scopes_by_id,
                )
            )
    result: list[Authorization] = []
    for grant in authorizations:
        result.append(
            grant.model_copy(
                update={
                    "status": _authorization_status_at(
                        grant, decision_time, events_by_id
                    ),
                    "permission_scope_evaluation": sorted(
                        evaluations_by_grant.get(grant.grant_id, []),
                        key=lambda item: (item.event_id, item.evaluation_id),
                    ),
                }
            )
        )
    return result


_GENERIC_RESOLUTION_LABELS = {
    "",
    "未知",
    "unknown",
    "他",
    "她",
    "它",
    "他们",
    "她们",
    "它们",
    "someone",
    "somebody",
    "something",
    "this",
    "that",
    "thing",
}


def _normal_label(value: Any) -> str:
    return " ".join(str(value or "").strip().casefold().split())


def _resolution_clusters(
    items: Mapping[str, Any],
    ids: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    """Build deterministic label/alias clusters without changing canonical IDs."""

    parent: dict[str, str] = {slot: slot for slot in items}

    def find(slot: str) -> str:
        while parent[slot] != slot:
            parent[slot] = parent[parent[slot]]
            slot = parent[slot]
        return slot

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            # Stable ordering keeps the survivor deterministic across runs.
            first, second = sorted((left_root, right_root))
            parent[second] = first

    label_owner: dict[str, str] = {}
    for slot, item in items.items():
        labels = {
            _normal_label(label)
            for label in [item.canonical_label, *item.aliases]
            if _normal_label(label)
        }
        for label in labels:
            owner = label_owner.get(label)
            if owner is None:
                label_owner[label] = slot
            else:
                union(slot, owner)
    clusters: dict[str, list[str]] = {}
    for slot in items:
        clusters.setdefault(find(slot), []).append(slot)

    entries: dict[str, dict[str, Any]] = {}
    for root, slots in sorted(clusters.items()):
        canonical_slot = min(slots, key=lambda slot: ids[slot])
        shared_external = {
            tuple(sorted(item.external_refs))
            for slot, item in items.items()
            if slot in slots
        }
        for slot in sorted(slots):
            item = items[slot]
            label = _normal_label(item.canonical_label)
            external_refs = tuple(sorted(item.external_refs))
            if external_refs:
                status = "resolved"
                confidence = 0.95
                basis = "external_refs"
            elif label in _GENERIC_RESOLUTION_LABELS:
                status = "unresolved"
                confidence = 0.1
                basis = "generic_or_missing_label"
            elif len(slots) == 1:
                status = "resolved"
                confidence = 0.9
                basis = "unique_label_or_alias"
            elif len(shared_external) == 1 and next(iter(shared_external)):
                status = "merged"
                confidence = 0.85
                basis = "shared_external_refs"
            else:
                status = "ambiguous"
                confidence = 0.4
                basis = "shared_label_or_alias"
            entries[slot] = {
                "object_type": (
                    "entity" if hasattr(item, "entity_slot") else "resource"
                ),
                "slot": slot,
                "object_id": ids[slot],
                "canonical_object_id": ids[canonical_slot],
                "cluster_slots": sorted(slots),
                "status": status,
                "identity_confidence": confidence,
                "basis": basis,
                "external_refs": list(external_refs),
            }
    return entries


def _event_effective_time(event: Event) -> datetime:
    if event.event_time is not None:
        return event.event_time.start
    if event.asserted_at is not None:
        return event.asserted_at
    return event.known_at


def _event_dedup_metadata(
    events: Mapping[str, Any],
    event_projections: Mapping[str, Mapping[str, Any]],
    event_ids: Mapping[str, str],
    evidence_content: Mapping[str, str],
) -> dict[str, dict[str, Any]]:
    def member_payload(member_set: Any) -> list[dict[str, Any]]:
        return sorted(
            [
                {
                    "ref_kind": member.ref_kind,
                    "slot": member.slot,
                    "role": member.role,
                    "qualifier": member.qualifier,
                }
                for member in member_set.known
            ],
            key=canonical_hash,
        )

    keys: dict[str, str] = {}
    for slot, item in events.items():
        keys[slot] = canonical_hash(
            {
                "event_kind": item.event_kind,
                "action_family": item.action_family,
                "action_term": item.action_term,
                "proposition_slot": item.proposition_slot,
                "participants": sorted(
                    [
                        {
                            "role": participant.role,
                            "member_set": member_payload(participant.member_set),
                            "agency": participant.agency,
                            "awareness": participant.awareness,
                            "compliance_behavior": participant.compliance_behavior,
                        }
                        for participant in item.participants
                    ],
                    key=canonical_hash,
                ),
                "object_refs": member_payload(item.object_refs),
                "resource_refs": member_payload(item.resource_refs),
                "event_time": _draft_interval_payload(item.event_time),
                "frame": item.frame,
                "occurrence_assertion": event_projections[slot]["occurrence_assertion"],
                "occurrence_basis": item.occurrence_basis,
                "attempt_status": event_projections[slot]["attempt_status"],
                "completion_status": event_projections[slot]["completion_status"],
                "component_role": item.component_role,
            }
        )
    groups: dict[str, list[str]] = {}
    for slot, key in keys.items():
        groups.setdefault(key, []).append(slot)
    metadata: dict[str, dict[str, Any]] = {}
    for key, slots in sorted(groups.items()):
        ordered = sorted(
            slots,
            key=lambda slot: (
                _draft_interval_start(events[slot].event_time)
                or event_projections[slot]["asserted_at"],
                event_ids[slot],
            ),
        )
        group_id = f"repeat-{key[:20]}" if len(ordered) > 1 else None
        for index, slot in enumerate(ordered):
            duplicate = False
            if index > 0:
                first = events[ordered[0]]
                current = events[slot]
                duplicate = (
                    first.event_time == current.event_time
                    and sorted(
                        evidence_content.get(evidence_slot, "")
                        for evidence_slot in events[ordered[0]].evidence_slots
                    )
                    == sorted(
                        evidence_content.get(evidence_slot, "")
                        for evidence_slot in current.evidence_slots
                    )
                )
            metadata[slot] = {
                "occurrence_index": index,
                "repetition_group_id": group_id,
                "parent_event_id": event_ids[ordered[0]] if index else None,
                "dedup_status": "duplicate" if duplicate else "unique",
                "split_reason": None,
                "dedup_key": key,
            }
    return metadata


def _consent_specificity(scope: PermissionScope) -> str:
    if scope.closure == "open":
        return "broad"
    populated = sum(
        1 for value in (scope.actions, scope.resources.known, scope.purposes) if value
    )
    if populated == 3:
        return "specific"
    if populated >= 1:
        return "partial"
    return "unknown"


def _consent_informed(quality: Any) -> str:
    disclosure = str(quality.information_disclosure)
    acknowledgement = str(quality.acknowledgement_behavior)
    if disclosure == "disclosed" and acknowledgement == "acknowledged":
        return "yes"
    if disclosure in {"disclosed", "partial"} and acknowledgement in {
        "acknowledged",
        "questioned",
        "not_stated",
    }:
        return "partial"
    if disclosure == "not_disclosed":
        return "no"
    return "unknown"


def _consent_voluntary(quality: Any, coerced: bool) -> str:
    if coerced or str(quality.capacity_evidence) == "absent":
        return "no"
    if (
        str(quality.capacity_evidence) == "present"
        and str(quality.consent_behavior) == "accepted"
    ):
        return "yes"
    return "unknown"


def _member_status_state(
    history: list[Any],
    at: datetime,
) -> str:
    visible = [item for item in history if item.effective_at <= at]
    if not visible:
        future_known = [item for item in history if item.known_at <= at]
        if future_known and any(
            str(item.status) == "not_yet_valid" for item in future_known
        ):
            return "not_yet_valid"
        return "unknown"
    return str(visible[-1].status)


def _aggregate_member_status(statuses: list[str]) -> str:
    if not statuses:
        return "unknown"
    unique = set(statuses)
    if len(unique) == 1:
        return next(iter(unique))
    return "unknown"


def _final_member_ref(member: MemberRef) -> FinalObjectRef:
    return FinalObjectRef(
        ref_kind=member.ref_kind,
        object_ref=member.object_ref,
        role=member.role,
    )


def normalize_observation(
    pass1: ObservationPass1Draft,
    pass2: ObservationPass2Draft,
    segmentation: SemanticSegmentationSnapshot,
    context: ObservationNormalizationContext,
    *,
    now: datetime,
) -> ObservationSnapshot:
    _require(
        raw_source_hash(context.source_text) == segmentation.source_sha256,
        "source_hash_mismatch",
        "normalization source_text hash does not match segmentation snapshot",
    )
    _require(
        segmentation.decision_time == context.decision_time
        and segmentation.evidence_cutoff == context.evidence_cutoff,
        "time_order_invalid",
        "segmentation decision/cutoff timestamps do not match normalization context",
    )
    for segment in segmentation.segments:
        _require(
            segment.known_at <= context.evidence_cutoff
            and segment.first_visible_at <= context.evidence_cutoff
            and segment.closed_at <= context.evidence_cutoff,
            "future_evidence",
            "segmentation segment is not closed at evidence cutoff",
            segment.segment_id,
        )
    for utterance in segmentation.utterances:
        _require(
            utterance.known_at <= context.evidence_cutoff,
            "future_evidence",
            "segmentation utterance is not visible at evidence cutoff",
            utterance.utterance_id,
        )
        _require(
            utterance.first_visible_at <= context.evidence_cutoff
            and utterance.closed_at <= context.evidence_cutoff,
            "future_evidence",
            "segmentation utterance visibility interval is not closed at cutoff",
            utterance.utterance_id,
        )
    for segment_context in segmentation.contexts:
        _require(
            segment_context.known_at <= context.evidence_cutoff
            and segment_context.first_visible_at <= context.evidence_cutoff
            and segment_context.closed_at <= context.evidence_cutoff,
            "future_evidence",
            "segmentation context is not closed at evidence cutoff",
            segment_context.context_id,
        )
    _require(
        segmentation.first_visible_at <= context.evidence_cutoff
        and segmentation.known_at <= context.evidence_cutoff
        and segmentation.closed_at <= context.evidence_cutoff,
        "future_evidence",
        "segmentation snapshot is not closed at evidence cutoff",
        segmentation.segmentation_id,
    )
    for draft in (pass1, pass2):
        _require(
            draft.case_id == segmentation.case_id == context.case_id,
            "cross_case_reference",
            "pass draft case_id does not match segmentation case",
        )
        _require(
            draft.document_id == segmentation.document_id == context.document_id,
            "cross_case_reference",
            "pass draft document_id does not match segmentation document",
        )
        _require(
            draft.decision_request_id
            == segmentation.decision_request_id
            == context.decision_request_id,
            "cross_case_reference",
            "pass draft decision_request_id does not match",
        )
    _require(
        context.source_known_at <= context.evidence_cutoff <= context.decision_time,
        "future_evidence",
        "source_known_at <= evidence_cutoff <= decision_time is required",
    )
    _require(
        segmentation.decision_request_id == context.decision_request_id,
        "cross_case_reference",
        "segmentation decision request mismatch",
    )
    evidence_drafts = [*pass1.evidence, *pass2.evidence]
    evidence_list, evidence_ids, evidence_known = _normalize_evidence(
        evidence_drafts,
        segmentation,
        context,
    )
    span_index = _span_index(segmentation)
    known_span_ids = set(span_index)
    span_evidence_ids = _span_evidence_index(
        evidence_list,
        span_index=span_index,
    )
    evidence_ids, evidence_known = _extend_evidence_reference_aliases(
        evidence_list,
        evidence_ids,
        evidence_known,
        segmentation,
        span_evidence_ids,
    )
    evidence_slots = set(evidence_ids)
    excluded_future_refs: list[str] = []
    review_items: list[ReviewItem] = []
    truth_records = _unique_slots(
        context.proposition_truth_records,
        "proposition_slot",
        "proposition_truth_record",
    )
    condition_evaluations = _unique_slots(
        context.condition_evaluations,
        "condition_slot",
        "condition_evaluation",
    )
    for record in truth_records.values():
        missing_evidence = set(record.evidence_slots) - evidence_slots
        _require(
            not missing_evidence,
            "evidence_reference_missing",
            f"truth record references missing evidence: {sorted(missing_evidence)}",
            record.proposition_slot,
        )
        _require(
            record.truth_known_at >= context.source_known_at
            and record.truth_evaluated_at >= context.source_known_at,
            "time_order_invalid",
            "truth record predates source visibility",
            record.proposition_slot,
        )
    for evaluation in condition_evaluations.values():
        missing_evidence = set(evaluation.evidence_slots) - evidence_slots
        _require(
            not missing_evidence,
            "evidence_reference_missing",
            f"condition evaluation references missing evidence: {sorted(missing_evidence)}",
            evaluation.condition_slot,
        )
        _require(
            evaluation.evaluated_at >= context.source_known_at,
            "time_order_invalid",
            "condition evaluation predates source visibility",
            evaluation.condition_slot,
        )

    entities = _unique_slots(pass1.entities, "entity_slot", "entity")
    resources = _unique_slots(pass1.resources, "resource_slot", "resource")
    propositions = _unique_slots(pass1.propositions, "proposition_slot", "proposition")
    events = _unique_slots(pass1.events, "event_slot", "event")
    outcomes = _unique_slots(pass1.outcomes, "outcome_slot", "outcome")
    conditions = _unique_slots(pass1.conditions, "condition_slot", "condition")
    edges = _unique_slots(pass1.edges, "edge_slot", "edge")
    permission_scopes = _unique_slots(
        pass2.permission_scopes,
        "permission_scope_slot",
        "permission_scope",
    )
    claims = _unique_slots(pass2.claims, "claim_slot", "claim")
    consents = _unique_slots(pass2.consents, "consent_slot", "consent")
    authorizations = _unique_slots(
        pass2.authorizations,
        "grant_slot",
        "authorization",
    )
    for object_type, collection in (
        ("entity", entities.values()),
        ("resource", resources.values()),
        ("proposition", propositions.values()),
        ("event", events.values()),
        ("outcome", outcomes.values()),
        ("condition", conditions.values()),
        ("edge", edges.values()),
        ("permission_scope", permission_scopes.values()),
        ("claim", claims.values()),
        ("consent", consents.values()),
        ("authorization", authorizations.values()),
    ):
        for item in collection:
            missing_evidence = set(item.evidence_slots) - evidence_slots
            _require(
                not missing_evidence,
                "evidence_reference_missing",
                f"{object_type} references missing evidence",
                getattr(
                    item,
                    f"{object_type}_slot",
                    getattr(item, "grant_slot", None),
                ),
            )

    entity_ids = {
        slot: _canonical_id(
            "entity",
            {
                "case_id": context.case_id,
                "kind": str(item.entity_kind),
                "label": item.canonical_label.strip().casefold(),
                "aliases": sorted(alias.strip().casefold() for alias in item.aliases),
                "external_refs": sorted(item.external_refs),
            },
        )
        for slot, item in entities.items()
    }
    resource_ids = {
        slot: _canonical_id(
            "resource",
            {
                "case_id": context.case_id,
                "kind": str(item.resource_kind),
                "label": item.canonical_label.strip().casefold(),
                "aliases": sorted(alias.strip().casefold() for alias in item.aliases),
                "external_refs": sorted(item.external_refs),
            },
        )
        for slot, item in resources.items()
    }
    entity_resolution = _resolution_clusters(entities, entity_ids)
    resource_resolution = _resolution_clusters(resources, resource_ids)
    proposition_ids = {
        slot: _canonical_id(
            "proposition",
            {
                "case_id": context.case_id,
                "payload": item.model_dump(
                    mode="json",
                    exclude={"proposition_slot"},
                ),
            },
        )
        for slot, item in propositions.items()
    }
    evidence_content = {
        item.evidence_slot: {
            "evidence_id": item.evidence_id,
            "known_at": item.known_at.isoformat(),
            "observed_at": item.observed_at.isoformat() if item.observed_at else None,
            "span_sha256": item.span_sha256,
            "source_hash": item.source_hash,
        }
        for item in evidence_list
    }
    pre_event_maps = {
        "entity": entity_ids,
        "resource": resource_ids,
        "proposition": proposition_ids,
    }

    def member_payload(member_set: Any) -> dict[str, Any]:
        known = [
            {
                "ref_kind": member.ref_kind,
                "object_ref": pre_event_maps.get(member.ref_kind, {}).get(
                    member.slot, member.slot
                ),
                "role": member.role,
                "qualifier": member.qualifier,
            }
            for member in member_set.known
        ]
        unknown = [
            item.model_dump(mode="json") for item in member_set.unknown_members
        ]
        return {
            "known": sorted(known, key=canonical_hash),
            "unknown_members": sorted(unknown, key=canonical_hash),
            "closure": member_set.closure,
            "quantifier": member_set.quantifier,
        }

    missing_truth_records = set(truth_records) - set(propositions)
    _require(
        not missing_truth_records,
        "cross_reference_missing",
        f"truth records reference unknown propositions: {sorted(missing_truth_records)}",
    )
    segments_by_id = {segment.segment_id: segment for segment in segmentation.segments}
    context_ids = {segment_context.context_id for segment_context in segmentation.contexts}
    contexts_by_id = {
        segment_context.context_id: segment_context
        for segment_context in segmentation.contexts
    }
    event_projections: dict[str, dict[str, Any]] = {}
    for slot, item in events.items():
        _require(
            item.primary_segment_ref in segments_by_id,
            "cross_case_reference",
            "event primary segment does not exist",
            slot,
        )
        event_time_start = _draft_interval_start(item.event_time)
        future_real_event = bool(
            item.frame == "real"
            and event_time_start is not None
            and event_time_start > context.decision_time
        )
        if future_real_event:
            excluded_future_refs.append(f"event:{slot}:future_occurrence")
        context_ref = item.context_ref or segments_by_id[item.primary_segment_ref].context_id
        _require(
            context_ref in context_ids,
            "cross_case_reference",
            "event context does not exist",
            slot,
        )
        if item.frame_parent_context_ref is not None:
            _require(
                item.frame_parent_context_ref in context_ids,
                "cross_case_reference",
                "event frame parent context does not exist",
                slot,
            )
        event_projections[slot] = {
            "occurrence_assertion": (
                "unknown" if future_real_event else item.occurrence_assertion
            ),
            "completion_status": (
                "not_applicable" if future_real_event else item.completion_status
            ),
            "attempt_status": item.attempt_status,
            "asserted_at": _object_time(
                item.evidence_slots,
                evidence_known,
                context.source_known_at,
            ),
            "context_ref": context_ref,
            "frame_parent_context_ref": item.frame_parent_context_ref,
            "future_real_event": future_real_event,
        }

    event_fingerprints = {
        slot: canonical_hash(
            {
                "schema_version": OBSERVATION_SCHEMA_VERSION,
                "case_id": context.case_id,
                "event_kind": item.event_kind,
                "action_family": item.action_family,
                "action_term": item.action_term,
                "proposition_id": proposition_ids[item.proposition_slot],
                "primary_segment_ref": item.primary_segment_ref,
                "supporting_segment_refs": sorted(item.supporting_segment_refs),
                "context_ref": event_projections[slot]["context_ref"],
                "frame_parent_context_ref": event_projections[slot][
                    "frame_parent_context_ref"
                ],
                "participants": sorted(
                    [
                        {
                            "role": participant.role,
                            "member_set": member_payload(participant.member_set),
                            "agency": participant.agency,
                            "awareness": participant.awareness,
                            "compliance_behavior": participant.compliance_behavior,
                        }
                        for participant in item.participants
                    ],
                    key=canonical_hash,
                ),
                "object_refs": member_payload(item.object_refs),
                "resource_refs": member_payload(item.resource_refs),
                "event_time": _draft_interval_payload(item.event_time),
                "frame": item.frame,
                "frame_basis": item.frame_basis,
                "occurrence_assertion": event_projections[slot][
                    "occurrence_assertion"
                ],
                "occurrence_basis": item.occurrence_basis,
                "attempt_status": event_projections[slot]["attempt_status"],
                "completion_status": event_projections[slot]["completion_status"],
                "asserted_at": event_projections[slot]["asserted_at"].isoformat(),
                "speaker_endorsement": item.speaker_endorsement,
                "component_role": item.component_role,
                "decision_time": context.decision_time.isoformat(),
                "evidence_cutoff": context.evidence_cutoff.isoformat(),
                "evidence": [
                    evidence_content[evidence_slot]
                    for evidence_slot in sorted(item.evidence_slots)
                    if evidence_slot in evidence_content
                ],
            }
        )
        for slot, item in events.items()
    }
    event_ids = {
        slot: f"event-{fingerprint[:24]}"
        for slot, fingerprint in event_fingerprints.items()
    }
    event_dedup = _event_dedup_metadata(
        events,
        event_projections,
        event_ids,
        evidence_content,
    )
    outcome_projections: dict[str, dict[str, Any]] = {}
    for slot, item in outcomes.items():
        _require(
            item.source_event_slot in event_ids,
            "cross_reference_missing",
            "outcome source event missing",
            slot,
        )
        if item.goal_proposition_slot is not None:
            _require(
                item.goal_proposition_slot in proposition_ids,
                "cross_reference_missing",
                "outcome goal proposition missing",
                slot,
            )
        if item.observed_at is not None and item.observed_at > context.evidence_cutoff:
            excluded_future_refs.append(f"outcome:{slot}:future_observed")
            continue
        future_real_source = event_projections[item.source_event_slot][
            "future_real_event"
        ]
        realized_status = (
            "pending"
            if future_real_source
            and item.realized_status
            in {"realized", "partial", "not_realized", "prevented"}
            else item.realized_status
        )
        outcome_projections[slot] = {
            "source_event_id": event_ids[item.source_event_slot],
            "realized_status": realized_status,
        }
    outcome_fingerprints = {
        slot: canonical_hash(
            {
                "schema_version": OBSERVATION_SCHEMA_VERSION,
                "case_id": context.case_id,
                "source_event_id": outcome_projections[slot]["source_event_id"],
                "effect_direction": item.effect_direction,
                "effect_dimensions": sorted(item.effect_dimensions),
                "affected": member_payload(item.affected),
                "realized_status": outcome_projections[slot]["realized_status"],
                "observed_at": item.observed_at.isoformat() if item.observed_at else None,
                "decision_time": context.decision_time.isoformat(),
                "evidence_cutoff": context.evidence_cutoff.isoformat(),
                "evidence": [
                    evidence_content[evidence_slot]
                    for evidence_slot in sorted(item.evidence_slots)
                    if evidence_slot in evidence_content
                ],
            }
        )
        for slot, item in outcomes.items()
        if slot in outcome_projections
    }
    outcome_ids = {
        slot: f"outcome-{fingerprint[:24]}"
        for slot, fingerprint in outcome_fingerprints.items()
    }
    condition_ids = {
        slot: _canonical_id(
            "condition",
            {
                "case_id": context.case_id,
                "slot": slot,
                "expression": item.expression.model_dump(mode="json"),
            },
        )
        for slot, item in conditions.items()
    }
    missing_condition_evaluations = set(condition_evaluations) - set(conditions)
    _require(
        not missing_condition_evaluations,
        "cross_reference_missing",
        f"condition evaluations reference unknown conditions: {sorted(missing_condition_evaluations)}",
    )
    edge_ids = {
        slot: _canonical_id(
            "edge",
            {
                "case_id": context.case_id,
                "slot": slot,
                "family": item.edge_family,
                "type": item.edge_type,
            },
        )
        for slot, item in edges.items()
    }
    for slot, item in claims.items():
        _require(
            item.claim_act_event_slot in event_ids,
            "cross_reference_missing",
            "claim act event missing",
            slot,
        )
        _require(
            item.proposition_slot in proposition_ids,
            "cross_reference_missing",
            "claim proposition missing",
            slot,
        )
    for slot, item in consents.items():
        _require(
            item.consent_event_slot in event_ids,
            "cross_reference_missing",
            "consent event missing",
            slot,
        )
        _require(
            item.permission_scope_slot in permission_scopes,
            "cross_reference_missing",
            "consent scope missing",
            slot,
        )
    claim_ids = {
        slot: _canonical_id(
            "claim",
            {
                "case_id": context.case_id,
                "claim_act_event_id": event_ids[item.claim_act_event_slot],
                "proposition_id": proposition_ids[item.proposition_slot],
                "primary_segment_refs": sorted(item.primary_segment_refs),
                "supporting_segment_refs": sorted(item.supporting_segment_refs),
                "stance": item.stance,
                "commitment": item.commitment,
                "claim_mode": item.claim_mode,
                "purpose_disclosure": item.purpose_disclosure,
                "frame": str(item.frame) if item.frame is not None else None,
                "evidence": [
                    evidence_content[evidence_slot]
                    for evidence_slot in sorted(item.evidence_slots)
                    if evidence_slot in evidence_content
                ],
            },
        )
        for slot, item in claims.items()
    }
    pre_event_identity_maps: dict[str, Mapping[str, str]] = {
        "entity": entity_ids,
        "resource": resource_ids,
        "proposition": proposition_ids,
        "event": event_ids,
        "outcome": outcome_ids,
        "condition": condition_ids,
        "edge": edge_ids,
        "claim": claim_ids,
    }

    def identity_members(member_set: Any) -> list[tuple[str, str]]:
        return sorted(
            {
                (
                    str(member.ref_kind),
                    pre_event_identity_maps.get(member.ref_kind, {}).get(
                        member.slot, member.slot
                    ),
                )
                for member in member_set.known
            }
        )

    consent_ids = {
        slot: _canonical_id(
            "consent",
            {
                "case_id": context.case_id,
                "consent_event_id": event_ids[item.consent_event_slot],
                "grantor": identity_members(item.grantor),
                "grantee": identity_members(item.grantee),
                "scope": permission_scopes[item.permission_scope_slot].model_dump(
                    mode="json", exclude={"permission_scope_slot"}
                ),
                "quality": item.quality.model_dump(mode="json"),
                "valid_from": item.valid_from.isoformat() if item.valid_from else None,
                "valid_to": item.valid_to.isoformat() if item.valid_to else None,
            },
        )
        for slot, item in consents.items()
    }
    authorization_ids = {
        slot: _canonical_id(
            "grant",
            {
                "case_id": context.case_id,
                "grant_event_id": event_ids.get(
                    item.grant_event_slot,
                    f"unresolved:{item.grant_event_slot}",
                ),
                "grantor": identity_members(item.grantor),
                "grantee": identity_members(item.grantee),
                "authority_basis": item.authority_basis,
                "scope": (
                    permission_scopes[
                        item.permission_scope_slot
                    ].model_dump(
                        mode="json",
                        exclude={"permission_scope_slot"},
                    )
                    if item.permission_scope_slot in permission_scopes
                    else {"unresolved_slot": item.permission_scope_slot}
                ),
                "valid_from": item.valid_from.isoformat() if item.valid_from else None,
                "valid_to": item.valid_to.isoformat() if item.valid_to else None,
            },
        )
        for slot, item in authorizations.items()
    }

    maps: dict[str, dict[str, str]] = {
        "entity": entity_ids,
        "resource": resource_ids,
        "proposition": proposition_ids,
        "event": event_ids,
        "outcome": outcome_ids,
        "claim": claim_ids,
        "consent": consent_ids,
        "authorization": authorization_ids,
        "condition": condition_ids,
        "edge": edge_ids,
        "other": {},
    }

    segment_ids = {segment.segment_id for segment in segmentation.segments}
    utterance_ids = {utterance.utterance_id for utterance in segmentation.utterances}
    evidence_by_id = {item.evidence_id: item for item in evidence_list}
    field_evidence = _rewrite_field_evidence(
        [pass1],
        maps,
        evidence_ids,
        segment_spans={
            segment.segment_id: segment.source_span.span_id
            for segment in segmentation.segments
        },
        known_span_ids=known_span_ids,
        span_evidence_ids=span_evidence_ids,
        review_items=review_items,
        created_at=now,
    )
    unknown_fields, not_applicable_fields = _rewrite_structured_records(
        [pass1],
        maps,
        evidence_ids,
        segment_spans={
            segment.segment_id: segment.source_span.span_id
            for segment in segmentation.segments
        },
        known_span_ids=known_span_ids,
        span_evidence_ids=span_evidence_ids,
        review_items=review_items,
        created_at=now,
    )

    entity_groups: dict[str, list[str]] = {}
    for slot in sorted(entities):
        entity_groups.setdefault(entity_ids[slot], []).append(slot)
    entity_canonical_slot = {
        slot: group[0]
        for group in entity_groups.values()
        for slot in group
    }
    resource_groups: dict[str, list[str]] = {}
    for slot in sorted(resources):
        resource_groups.setdefault(resource_ids[slot], []).append(slot)
    resource_canonical_slot = {
        slot: group[0]
        for group in resource_groups.values()
        for slot in group
    }
    final_entities: list[Entity] = []
    for slot, item in entities.items():
        canonical_slot = entity_canonical_slot[slot]
        if slot != canonical_slot:
            continue
        group = entity_groups[entity_ids[slot]]
        item = item.model_copy(
            update={
                "aliases": sorted(
                    {
                        alias
                        for member_slot in group
                        for alias in entities[member_slot].aliases
                    }
                ),
                "mention_spans": [
                    span
                    for member_slot in group
                    for span in entities[member_slot].mention_spans
                ],
                "external_refs": sorted(
                    {
                        ref
                        for member_slot in group
                        for ref in entities[member_slot].external_refs
                    }
                ),
                "evidence_slots": sorted(
                    {
                        evidence_slot
                        for member_slot in group
                        for evidence_slot in entities[member_slot].evidence_slots
                    }
                ),
            }
        )
        _require(
            set(item.evidence_slots).issubset(evidence_slots),
            "evidence_reference_missing",
            "entity references missing evidence",
            slot,
        )
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        evidence_refs = [evidence_ids[slot_id] for slot_id in item.evidence_slots]
        span_refs = _span_refs_for_evidence(evidence_refs, evidence_by_id)
        kind_resolution = _term_resolution(
            str(item.entity_kind),
            "entity.entity_kind",
            subject_ref=f"entity.{slot}",
            evidence_ids=evidence_refs,
            span_refs=span_refs,
            review_items=review_items,
            created_at=now,
        )
        try:
            canonical_kind = EntityKind(kind_resolution.type_ref.term)
        except ValueError:
            canonical_kind = EntityKind.OTHER
        resolution = entity_resolution[slot]
        placeholder_speaker = (
            slot == "entity-speaker-unknown"
            or (
                item.canonical_label.strip().casefold() == "unknown speaker"
                and not item.mention_spans
            )
        )
        if placeholder_speaker:
            resolution = {
                **resolution,
                "status": "provisional",
                "identity_confidence": 0.0,
                "basis": "placeholder_speaker",
            }
            review_items.append(
                ReviewItem(
                    review_id=_review_id(
                        "placeholder_speaker", entity_ids[slot]
                    ),
                    review_reason="placeholder_speaker_unresolved",
                    subject_refs=[entity_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    evidence_refs=evidence_refs,
                    candidate_values=[item.canonical_label],
                    status=ReviewStatus.OPEN,
                    recompute_required=True,
                    created_at=now,
                )
            )
        if resolution["status"] in {"ambiguous", "unresolved"}:
            review_items.append(
                ReviewItem(
                    review_id=_review_id(
                        "entity_resolution", entity_ids[slot], str(resolution["basis"])
                    ),
                    review_reason=f"entity_resolution_{resolution['status']}",
                    subject_refs=[entity_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    evidence_refs=evidence_refs,
                    candidate_values=[item.canonical_label, *item.aliases],
                    status=ReviewStatus.OPEN,
                    recompute_required=True,
                    created_at=now,
                )
            )
        final_entities.append(
            Entity(
                entity_id=entity_ids[slot],
                entity_slot=slot,
                entity_kind=canonical_kind,
                canonical_label=item.canonical_label,
                aliases=item.aliases,
                mention_spans=_normalize_mention_spans(
                    item.mention_spans, segmentation, context.source_text
                ),
                resolution_status=resolution["status"],
                identity_confidence=resolution["identity_confidence"],
                external_refs=item.external_refs,
                valid_from=None,
                valid_to=None,
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                evidence_refs=evidence_refs,
                field_evidence=_object_field_evidence(
                    field_evidence, "entity", entity_ids[slot]
                ),
                entity_kind_type_ref=kind_resolution.type_ref,
                provenance={
                    "source": "pass1",
                    "resolution": resolution,
                },
            )
        )

    final_resources: list[Resource] = []
    for slot, item in resources.items():
        canonical_slot = resource_canonical_slot[slot]
        if slot != canonical_slot:
            continue
        group = resource_groups[resource_ids[slot]]
        item = item.model_copy(
            update={
                "aliases": sorted(
                    {
                        alias
                        for member_slot in group
                        for alias in resources[member_slot].aliases
                    }
                ),
                "mention_spans": [
                    span
                    for member_slot in group
                    for span in resources[member_slot].mention_spans
                ],
                "external_refs": sorted(
                    {
                        ref
                        for member_slot in group
                        for ref in resources[member_slot].external_refs
                    }
                ),
                "evidence_slots": sorted(
                    {
                        evidence_slot
                        for member_slot in group
                        for evidence_slot in resources[member_slot].evidence_slots
                    }
                ),
            }
        )
        parent_id = resource_ids.get(item.parent_resource_slot) if item.parent_resource_slot else None
        if item.parent_resource_slot is not None:
            _require(parent_id is not None, "cross_reference_missing", "resource parent missing", slot)
        missing_components = set(item.component_resource_slots) - set(resource_ids)
        _require(
            not missing_components,
            "cross_reference_missing",
            "resource component missing",
            slot,
        )
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        evidence_refs = [evidence_ids[slot_id] for slot_id in item.evidence_slots]
        span_refs = _span_refs_for_evidence(evidence_refs, evidence_by_id)
        kind_resolution = _term_resolution(
            str(item.resource_kind),
            "resource.resource_kind",
            subject_ref=f"resource.{slot}",
            evidence_ids=evidence_refs,
            span_refs=span_refs,
            review_items=review_items,
            created_at=now,
        )
        try:
            canonical_kind = ResourceKind(kind_resolution.type_ref.term)
        except ValueError:
            canonical_kind = ResourceKind.OTHER
        resolution = resource_resolution[slot]
        if resolution["status"] in {"ambiguous", "unresolved"}:
            review_items.append(
                ReviewItem(
                    review_id=_review_id(
                        "resource_resolution",
                        resource_ids[slot],
                        str(resolution["basis"]),
                    ),
                    review_reason=f"resource_resolution_{resolution['status']}",
                    subject_refs=[resource_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    evidence_refs=evidence_refs,
                    candidate_values=[item.canonical_label, *item.aliases],
                    status=ReviewStatus.OPEN,
                    recompute_required=True,
                    created_at=now,
                )
            )
        final_resources.append(
            Resource(
                resource_id=resource_ids[slot],
                resource_slot=slot,
                resource_kind=canonical_kind,
                canonical_label=item.canonical_label,
                aliases=item.aliases,
                mention_spans=_normalize_mention_spans(
                    item.mention_spans, segmentation, context.source_text
                ),
                parent_resource_id=parent_id,
                component_resource_ids=[
                    resource_ids[child]
                    for child in item.component_resource_slots
                    if child in resource_ids
                ],
                resolution_status=resolution["status"],
                identity_confidence=resolution["identity_confidence"],
                external_refs=item.external_refs,
                valid_from=None,
                valid_to=None,
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                evidence_refs=evidence_refs,
                field_evidence=_object_field_evidence(
                    field_evidence, "resource", resource_ids[slot]
                ),
                resource_kind_type_ref=kind_resolution.type_ref,
                provenance={
                    "source": "pass1",
                    "resolution": resolution,
                },
            )
        )

    for slot, item in permission_scopes.items():
        missing_conditions = set(item.conditions) - set(condition_ids)
        _require(
            not missing_conditions,
            "cross_reference_missing",
            "permission scope condition missing",
            slot,
        )
    permission_scope_fingerprints = {
        slot: canonical_hash(
            {
                "schema_version": OBSERVATION_SCHEMA_VERSION,
                "case_id": context.case_id,
                "slot": slot,
                "actions": sorted(
                    [action.model_dump(mode="json") for action in item.actions],
                    key=canonical_hash,
                ),
                "resources": _normalize_member_set(
                    item.resources, maps, evidence_ids
                ).model_dump(mode="json"),
                "purposes": sorted(item.purposes),
                "audiences": _normalize_member_set(
                    item.audiences, maps, evidence_ids
                ).model_dump(mode="json"),
                "contexts": sorted(item.contexts),
                "limits": sorted(
                    [
                        limit.model_dump(mode="json")
                        for limit in item.limits
                    ],
                    key=canonical_hash,
                ),
                "exclusions": sorted(
                    [
                        _normalize_object_ref(ref, maps).model_dump(mode="json")
                        for ref in item.exclusions
                    ],
                    key=canonical_hash,
                ),
                "conditions": sorted(
                    condition_ids[condition] for condition in item.conditions
                ),
                "closure": item.closure,
                "evidence": [
                    evidence_content[evidence_slot]
                    for evidence_slot in sorted(item.evidence_slots)
                ],
            }
        )
        for slot, item in permission_scopes.items()
    }
    permission_scope_ids = {
        slot: f"permission-scope-{fingerprint[:24]}"
        for slot, fingerprint in permission_scope_fingerprints.items()
    }
    member_maps = {
        **maps,
        "permission_scope": permission_scope_ids,
        "claim": claim_ids,
        "consent": consent_ids,
        "authorization": authorization_ids,
    }
    pass2_field_evidence = _rewrite_field_evidence(
        [pass2],
        member_maps,
        evidence_ids,
        segment_spans={
            segment.segment_id: segment.source_span.span_id
            for segment in segmentation.segments
        },
        known_span_ids=known_span_ids,
        span_evidence_ids=span_evidence_ids,
        review_items=review_items,
        created_at=now,
    )
    for path, refs in pass2_field_evidence.items():
        field_evidence.setdefault(path, [])
        field_evidence[path] = sorted(
            set(field_evidence[path]) | set(refs)
        )
    pass2_unknown, pass2_not_applicable = _rewrite_structured_records(
        [pass2],
        member_maps,
        evidence_ids,
        known_span_ids,
        span_evidence_ids,
        review_items,
        now,
    )
    unknown_fields.extend(pass2_unknown)
    not_applicable_fields.extend(pass2_not_applicable)

    final_permission_scopes: list[PermissionScope] = []
    for slot, item in permission_scopes.items():
        missing_conditions = set(item.conditions) - set(condition_ids)
        _require(
            not missing_conditions,
            "cross_reference_missing",
            "permission scope condition missing",
            slot,
        )
        scope_resources = _normalize_member_set(item.resources, maps, evidence_ids)
        permission_scope_evidence_refs = [
            evidence_ids[slot_id] for slot_id in item.evidence_slots
        ]
        permission_scope_values = {
            "actions": item.actions,
            "resources": scope_resources,
        }
        _apply_object_evidence_fallback(
            field_evidence,
            "permission_scope",
            member_maps["permission_scope"][slot],
            permission_scope_values,
            permission_scope_evidence_refs,
            allow=context.allow_object_evidence_fallback,
            review_items=review_items,
            created_at=now,
        )
        scope_missing = _apply_decisive_evidence(
            field_evidence,
            "permission_scope",
            member_maps["permission_scope"][slot],
            permission_scope_values,
            enforce=context.enforce_field_evidence,
            review_items=review_items,
            unknown_fields=unknown_fields,
            created_at=now,
        )
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        final_permission_scopes.append(
            PermissionScope(
                permission_scope_id=member_maps["permission_scope"][slot],
                permission_scope_slot=slot,
                actions=[] if "actions" in scope_missing else item.actions,
                resources=(
                    _unknown_member_set()
                    if "resources" in scope_missing
                    else scope_resources
                ),
                purposes=item.purposes,
                audiences=_normalize_member_set(item.audiences, maps, evidence_ids),
                contexts=item.contexts,
                limits=item.limits,
                exclusions=[_normalize_object_ref(ref, maps) for ref in item.exclusions],
                conditions=[condition_ids[ref] for ref in item.conditions if ref in condition_ids],
                valid_from=item.valid_from,
                valid_to=item.valid_to,
                effective_at=item.valid_from,
                closure=item.closure,
                known_at=known_at,
                evidence_refs=[evidence_ids[slot_id] for slot_id in item.evidence_slots],
                field_evidence=_object_field_evidence(
                    field_evidence,
                    "permission_scope",
                    member_maps["permission_scope"][slot],
                ),
            )
        )

    proposition_truth_projection: dict[str, dict[str, Any]] = {}
    for slot, item in propositions.items():
        record = truth_records.get(slot)
        if record is None:
            proposition_truth_projection[slot] = {
                "truth_status": item.truth_status,
                "truth_evaluated_at": None,
                "truth_known_at": None,
                "truth_evidence_refs": [],
            }
            continue
        future_truth = (
            record.truth_known_at > context.evidence_cutoff
            or record.truth_evaluated_at > context.decision_time
        )
        if future_truth:
            excluded_future_refs.append(
                f"proposition:{slot}:future_truth"
            )
            proposition_truth_projection[slot] = {
                "truth_status": TruthStatus.UNKNOWN,
                "truth_evaluated_at": None,
                "truth_known_at": None,
                "truth_evidence_refs": [],
            }
            continue
        proposition_truth_projection[slot] = {
            "truth_status": record.truth_status,
            "truth_evaluated_at": record.truth_evaluated_at,
            "truth_known_at": record.truth_known_at,
            "truth_evidence_refs": [
                evidence_ids[evidence_slot]
                for evidence_slot in record.evidence_slots
            ],
        }

    final_propositions: list[Proposition] = []
    for slot, item in propositions.items():
        _validate_segment_refs(
            [*item.primary_segment_refs, *item.supporting_segment_refs],
            segment_ids,
            slot,
        )
        _validate_segment_relation_closure(
            [*item.primary_segment_refs, *item.supporting_segment_refs],
            segmentation,
            slot,
        )
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        proposition_context_ref = segments_by_id[
            item.primary_segment_refs[0]
        ].context_id
        _require(
            proposition_context_ref in contexts_by_id,
            "cross_case_reference",
            "proposition context does not exist",
            slot,
        )
        evidence_refs = [evidence_ids[slot_id] for slot_id in item.evidence_slots]
        span_refs = _span_refs_for_evidence(evidence_refs, evidence_by_id)
        predicate_resolution = _term_resolution(
            item.predicate,
            "proposition.predicate",
            subject_ref=f"proposition.{slot}",
            evidence_ids=evidence_refs,
            span_refs=span_refs,
            review_items=review_items,
            created_at=now,
        )
        proposition_id = proposition_ids[slot]
        truth_projection = proposition_truth_projection[slot]
        truth_path = f"proposition.{proposition_id}.truth_status"
        if (
            truth_projection["truth_status"]
            in {TruthStatus.SUPPORTED.value, TruthStatus.CONTRADICTED.value}
            and not field_evidence.get(truth_path)
        ):
            truth_evidence = list(truth_projection["truth_evidence_refs"])
            if truth_evidence:
                field_evidence[truth_path] = truth_evidence
        if (
            context.enforce_field_evidence
            and truth_projection["truth_status"]
            in {TruthStatus.SUPPORTED.value, TruthStatus.CONTRADICTED.value}
            and not _require_decisive_evidence(
                field_evidence,
                truth_path,
                subject_ref=proposition_id,
                review_items=review_items,
                created_at=now,
            )
        ):
            truth_projection = {
                **truth_projection,
                "truth_status": TruthStatus.UNKNOWN,
                "truth_evaluated_at": None,
                "truth_known_at": None,
                "truth_evidence_refs": [],
            }
        proposition_values = {
            "proposition_kind": item.proposition_kind,
            "predicate": item.predicate,
            "content_polarity": item.content_polarity,
            "modality": item.modality,
            "frame": item.frame,
            "assertion_status": item.assertion_status,
            "presentation_mode": item.presentation_mode,
        }
        _apply_object_evidence_fallback(
            field_evidence,
            "proposition",
            proposition_id,
            proposition_values,
            evidence_refs,
            allow=context.allow_object_evidence_fallback,
            review_items=review_items,
            created_at=now,
        )
        proposition_missing = _apply_decisive_evidence(
            field_evidence,
            "proposition",
            proposition_id,
            proposition_values,
            enforce=context.enforce_field_evidence,
            review_items=review_items,
            unknown_fields=unknown_fields,
            created_at=now,
        )
        proposition_frame_parent_ref = None
        proposition_frame = (
            FrameKind.UNKNOWN if "frame" in proposition_missing else item.frame
        )
        proposition_frame_basis = (
            FrameBasis.UNKNOWN if "frame" in proposition_missing else item.frame_basis
        )
        if proposition_frame_basis == FrameBasis.INHERITED:
            proposition_frame_parent_ref = contexts_by_id[
                proposition_context_ref
            ].parent_context_id
            if (
                proposition_frame_parent_ref is None
                or proposition_frame_parent_ref not in context_ids
            ):
                proposition_frame_basis = FrameBasis.EXPLICIT
                proposition_frame_parent_ref = None
                review_items.append(
                    ReviewItem(
                        review_id=_review_id(
                            "proposition_frame_inherit_to_explicit",
                            proposition_id,
                        ),
                        review_reason="proposition_frame_inherit_to_explicit",
                        subject_refs=[proposition_id],
                        stage=ReviewStage.NORMALIZATION,
                        severity=ReviewSeverity.WARNING,
                        evidence_refs=evidence_refs,
                        candidate_values=["inherited", "explicit"],
                        status=ReviewStatus.OPEN,
                        recompute_required=False,
                        created_at=now,
                    )
                )
        final_propositions.append(
            Proposition(
                proposition_id=proposition_id,
                proposition_slot=slot,
                proposition_kind=(
                    PropositionKind.UNKNOWN
                    if "proposition_kind" in proposition_missing
                    else item.proposition_kind
                ),
                predicate=(
                    "unknown" if "predicate" in proposition_missing else item.predicate
                ),
                arguments=[
                    _normalize_member_set(argument, maps, evidence_ids)
                    for argument in item.arguments
                ],
                content_polarity=(
                    "unknown"
                    if "content_polarity" in proposition_missing
                    else item.content_polarity
                ),
                negation_scope=item.negation_scope,
                modality=None if "modality" in proposition_missing else item.modality,
                frame=proposition_frame,
                frame_basis=proposition_frame_basis,
                presentation_mode=(
                    "unknown"
                    if "presentation_mode" in proposition_missing
                    else item.presentation_mode
                ),
                assertion_status=(
                    "unknown"
                    if "assertion_status" in proposition_missing
                    else item.assertion_status
                ),
                introduced_by_segment_ref=item.primary_segment_refs[0],
                primary_segment_refs=item.primary_segment_refs,
                supporting_segment_refs=item.supporting_segment_refs,
                context_ref=proposition_context_ref,
                frame_parent_context_ref=proposition_frame_parent_ref,
                content_time=item.content_time,
                location_refs=item.location_refs,
                quantifier=item.quantifier,
                truth_status=truth_projection["truth_status"],
                truth_evaluated_at=truth_projection["truth_evaluated_at"],
                truth_known_at=truth_projection["truth_known_at"],
                truth_evidence_refs=truth_projection["truth_evidence_refs"],
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                evidence_refs=evidence_refs,
                field_evidence=_object_field_evidence(
                    field_evidence, "proposition", proposition_id
                ),
                predicate_type_ref=predicate_resolution.type_ref,
                provenance={"source": "pass1"},
            )
        )
    merged_propositions: dict[str, Proposition] = {}
    for proposition in final_propositions:
        existing = merged_propositions.get(proposition.proposition_id)
        if existing is None:
            merged_propositions[proposition.proposition_id] = proposition
            continue
        merged_propositions[proposition.proposition_id] = existing.model_copy(
            update={
                "primary_segment_refs": sorted(
                    {
                        *existing.primary_segment_refs,
                        *proposition.primary_segment_refs,
                    }
                ),
                "supporting_segment_refs": sorted(
                    {
                        *existing.supporting_segment_refs,
                        *proposition.supporting_segment_refs,
                    }
                ),
                "location_refs": sorted(
                    {*existing.location_refs, *proposition.location_refs}
                ),
                "truth_evidence_refs": sorted(
                    {
                        *existing.truth_evidence_refs,
                        *proposition.truth_evidence_refs,
                    }
                ),
                "evidence_refs": sorted(
                    {*existing.evidence_refs, *proposition.evidence_refs}
                ),
                "field_evidence": {
                    key: sorted(
                        set(existing.field_evidence.get(key, ()))
                        | set(proposition.field_evidence.get(key, ()))
                    )
                    for key in sorted(
                        set(existing.field_evidence)
                        | set(proposition.field_evidence)
                    )
                },
            }
        )
    final_propositions = list(merged_propositions.values())
    final_events: list[Event] = []
    for slot, item in events.items():
        _require(item.proposition_slot in proposition_ids, "cross_reference_missing", "event proposition missing", slot)
        _validate_segment_refs(
            [item.primary_segment_ref, *item.supporting_segment_refs],
            segment_ids,
            slot,
        )
        _validate_segment_relation_closure(
            [item.primary_segment_ref, *item.supporting_segment_refs],
            segmentation,
            slot,
        )
        if item.primary_utterance_ref is not None:
            _require(
                item.primary_utterance_ref in utterance_ids,
                "cross_case_reference",
                "event utterance is outside segmentation",
                slot,
            )
        missing_utterances = set(item.supporting_utterance_refs) - utterance_ids
        _require(
            not missing_utterances,
            "cross_case_reference",
            "event supporting utterances are outside segmentation",
            slot,
        )
        _validate_utterance_relation_closure(
            item.primary_utterance_ref,
            item.supporting_utterance_refs,
            segmentation,
            slot,
        )
        missing_outcomes = set(item.outcome_slots) - set(outcomes)
        _require(not missing_outcomes, "cross_reference_missing", "event outcome missing", slot)
        missing_claims = set(item.claim_refs) - set(claim_ids)
        _require(not missing_claims, "cross_reference_missing", "event claim ref missing", slot)
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        evidence_refs = [evidence_ids[slot_id] for slot_id in item.evidence_slots]
        span_refs = _span_refs_for_evidence(evidence_refs, evidence_by_id)
        raw_action_family = getattr(item.action_family, "value", item.action_family)
        normalized_action_family = _infer_action_family(
            str(raw_action_family),
            item.action_term,
        )
        family_resolution = _term_resolution(
            normalized_action_family,
            "event.action_family",
            subject_ref=f"event.{slot}",
            evidence_ids=evidence_refs,
            span_refs=span_refs,
            review_items=review_items,
            created_at=now,
        )
        term_resolution = _term_resolution(
            item.action_term,
            "event.action_term",
            subject_ref=f"event.{slot}",
            evidence_ids=evidence_refs,
            span_refs=span_refs,
            review_items=review_items,
            created_at=now,
        )
        participant_payloads = []
        for participant in item.participants:
            role_resolution = _term_resolution(
                participant.role,
                "event.participant.role",
                subject_ref=f"event.{slot}.participant.{participant.role}",
                evidence_ids=evidence_refs,
                span_refs=span_refs,
                review_items=review_items,
                created_at=now,
            )
            participant_payloads.append(
                {
                    "role": participant.role,
                    "member_set": _normalize_member_set(
                        participant.member_set, maps, evidence_ids
                    ),
                    "agency": participant.agency,
                    "awareness": participant.awareness,
                    "compliance_behavior": participant.compliance_behavior,
                    "role_type_ref": role_resolution.type_ref,
                }
            )
        projection = event_projections[slot]
        event_values = {
            "action_family": normalized_action_family,
            "action_term": item.action_term,
            "frame": item.frame,
            "occurrence_assertion": projection["occurrence_assertion"],
            "speaker_endorsement": item.speaker_endorsement,
            "outcome_refs": item.outcome_slots,
        }
        _apply_object_evidence_fallback(
            field_evidence,
            "event",
            event_ids[slot],
            event_values,
            evidence_refs,
            allow=context.allow_object_evidence_fallback,
            review_items=review_items,
            created_at=now,
            extra_fields=("outcome_refs",),
        )
        if context.enforce_field_evidence and item.outcome_slots:
            _require_decisive_evidence(
                field_evidence,
                f"event.{event_ids[slot]}.outcome_refs",
                subject_ref=event_ids[slot],
                review_items=review_items,
                created_at=now,
            )
        event_missing = _apply_decisive_evidence(
            field_evidence,
            "event",
            event_ids[slot],
            event_values,
            enforce=context.enforce_field_evidence,
            review_items=review_items,
            unknown_fields=unknown_fields,
            created_at=now,
        )
        event_frame = FrameKind.UNKNOWN if "frame" in event_missing else item.frame
        event_frame_basis = (
            FrameBasis.UNKNOWN if "frame" in event_missing else item.frame_basis
        )
        normalized_object_refs = _normalize_member_set(
            item.object_refs,
            maps,
            evidence_ids,
        )
        normalized_resource_refs = _mirror_resource_members(
            normalized_object_refs,
            _normalize_member_set(item.resource_refs, maps, evidence_ids),
        )
        final_events.append(
            Event(
                event_id=event_ids[slot],
                event_slot=slot,
                event_kind=item.event_kind,
                action_family=(
                    "unknown"
                    if "action_family" in event_missing
                    else normalized_action_family
                ),
                action_term=(
                    "unknown" if "action_term" in event_missing else item.action_term
                ),
                proposition_id=proposition_ids[item.proposition_slot],
                primary_segment_ref=item.primary_segment_ref,
                supporting_segment_refs=item.supporting_segment_refs,
                context_ref=projection["context_ref"],
                frame_parent_context_ref=projection["frame_parent_context_ref"],
                primary_utterance_ref=item.primary_utterance_ref,
                supporting_utterance_refs=item.supporting_utterance_refs,
                event_fingerprint=event_fingerprints[slot],
                occurrence_index=event_dedup[slot]["occurrence_index"],
                repetition_group_id=event_dedup[slot]["repetition_group_id"],
                parent_event_id=event_dedup[slot]["parent_event_id"],
                occurrence_assertion=(
                    "unknown"
                    if "occurrence_assertion" in event_missing
                    else projection["occurrence_assertion"]
                ),
                occurrence_basis=item.occurrence_basis,
                attempt_status=projection["attempt_status"],
                completion_status=projection["completion_status"],
                participants=participant_payloads,
                object_refs=normalized_object_refs,
                resource_refs=normalized_resource_refs,
                access_purpose=item.access_purpose,
                audience_refs=[
                    _normalize_object_ref(ref, maps) for ref in item.audience_refs
                ],
                access_context=item.access_context,
                event_time=item.event_time,
                asserted_at=projection["asserted_at"],
                observed_at=None,
                frame=event_frame,
                frame_basis=event_frame_basis,
                assertion_status=item.assertion_status,
                speaker_endorsement=(
                    "unknown"
                    if "speaker_endorsement" in event_missing
                    else item.speaker_endorsement
                ),
                component_role=item.component_role,
                claim_refs=[claim_ids[claim_slot] for claim_slot in item.claim_refs],
                outcome_refs=[
                    outcome_ids[outcome]
                    for outcome in item.outcome_slots
                    if outcome in outcome_ids
                ],
                dedup_status=event_dedup[slot]["dedup_status"],
                split_reason=event_dedup[slot]["split_reason"],
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                evidence_refs=evidence_refs,
                field_evidence=_object_field_evidence(
                    field_evidence, "event", event_ids[slot]
                ),
                action_family_type_ref=(
                    None if "action_family" in event_missing else family_resolution.type_ref
                ),
                action_term_type_ref=(
                    None if "action_term" in event_missing else term_resolution.type_ref
                ),
                provenance={
                    "source": "pass1",
                    "dedup": event_dedup[slot],
                    "action_family_normalization": {
                        "observed": str(raw_action_family),
                        "normalized": normalized_action_family,
                        "source": (
                            "action_term_fallback"
                            if str(raw_action_family).strip().casefold()
                            in {"", "unknown", "other"}
                            and normalized_action_family
                            != str(raw_action_family).strip().casefold()
                            else "action_family_fallback"
                            if normalized_action_family
                            != str(raw_action_family).strip().casefold()
                            else "model_value"
                        ),
                    },
                },
            )
        )

    final_outcomes: list[Outcome] = []
    for slot, item in outcomes.items():
        if slot not in outcome_projections:
            continue
        _require(item.source_event_slot in event_ids, "cross_reference_missing", "outcome event missing", slot)
        if item.goal_proposition_slot is not None:
            _require(
                item.goal_proposition_slot in proposition_ids,
                "cross_reference_missing",
                "outcome proposition missing",
                slot,
            )
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        evidence_refs = [evidence_ids[slot_id] for slot_id in item.evidence_slots]
        span_refs = _span_refs_for_evidence(evidence_refs, evidence_by_id)
        affected_value = _normalize_member_set(item.affected, maps, evidence_ids)
        outcome_values = {
            "effect_direction": item.effect_direction,
            "effect_dimensions": item.effect_dimensions,
            "realized_status": outcome_projections[slot]["realized_status"],
            "affected": affected_value,
        }
        _apply_object_evidence_fallback(
            field_evidence,
            "outcome",
            outcome_ids[slot],
            outcome_values,
            evidence_refs,
            allow=context.allow_object_evidence_fallback,
            review_items=review_items,
            created_at=now,
        )
        outcome_missing = _apply_decisive_evidence(
            field_evidence,
            "outcome",
            outcome_ids[slot],
            outcome_values,
            enforce=context.enforce_field_evidence,
            review_items=review_items,
            unknown_fields=unknown_fields,
            created_at=now,
        )
        effect_dimensions = (
            [] if "effect_dimensions" in outcome_missing else item.effect_dimensions
        )
        dimension_resolutions = [
            _term_resolution(
                dimension,
                "outcome.effect_dimension",
                subject_ref=f"outcome.{slot}",
                evidence_ids=evidence_refs,
                span_refs=span_refs,
                review_items=review_items,
                created_at=now,
            )
            for dimension in effect_dimensions
        ]
        final_outcomes.append(
            Outcome(
                outcome_id=outcome_ids[slot],
                outcome_slot=slot,
                source_event_id=outcome_projections[slot]["source_event_id"],
                goal_proposition_id=(
                    proposition_ids[item.goal_proposition_slot]
                    if item.goal_proposition_slot is not None
                    else None
                ),
                effect_direction=(
                    "unknown"
                    if "effect_direction" in outcome_missing
                    else item.effect_direction
                ),
                effect_dimensions=effect_dimensions,
                affected=(
                    _unknown_member_set()
                    if "affected" in outcome_missing
                    else affected_value
                ),
                baseline_evidence_refs=[
                    evidence_ids[slot_id]
                    for slot_id in item.baseline_evidence_refs
                    if slot_id in evidence_ids
                ],
                realized_status=(
                    "unknown"
                    if "realized_status" in outcome_missing
                    else outcome_projections[slot]["realized_status"]
                ),
                observed_at=item.observed_at,
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                evidence_refs=evidence_refs,
                outcome_fingerprint=outcome_fingerprints[slot],
                field_evidence=_object_field_evidence(
                    field_evidence, "outcome", outcome_ids[slot]
                ),
                effect_dimension_type_refs=[
                    resolution.type_ref for resolution in dimension_resolutions
                ],
                provenance={"source": "pass1"},
            )
        )

    final_conditions: list[Condition] = []
    for slot, item in conditions.items():
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        evaluation = condition_evaluations.get(slot)
        evaluation_status = ConditionEvaluationStatus.UNKNOWN
        evaluated_at = None
        evaluation_basis = ConditionEvaluationBasis.UNKNOWN
        evaluation_evidence_slots: list[str] = []
        if evaluation is not None:
            evaluation_basis = evaluation.evaluation_basis
            evaluation_evidence_slots = list(evaluation.evidence_slots)
            if evaluation.evaluated_at > context.decision_time:
                excluded_future_refs.append(
                    f"condition:{slot}:future_evaluation"
                )
            else:
                evaluation_status = evaluation.evaluation_status
                evaluated_at = evaluation.evaluated_at
        evidence_slot_refs = list(
            dict.fromkeys([*item.evidence_slots, *evaluation_evidence_slots])
        )
        condition_evidence_refs = [
            evidence_ids[slot_id] for slot_id in evidence_slot_refs
        ]
        condition_values = {
            "expression": item.expression,
            "condition_category": item.condition_category,
        }
        _apply_object_evidence_fallback(
            field_evidence,
            "condition",
            condition_ids[slot],
            condition_values,
            condition_evidence_refs,
            allow=context.allow_object_evidence_fallback,
            review_items=review_items,
            created_at=now,
        )
        condition_missing = _apply_decisive_evidence(
            field_evidence,
            "condition",
            condition_ids[slot],
            condition_values,
            enforce=context.enforce_field_evidence,
            review_items=review_items,
            unknown_fields=unknown_fields,
            created_at=now,
        )
        condition_expression = (
            ConditionExpression(
                operator="unknown",
                terms=[],
                condition_refs=[],
                comparator=None,
            )
            if "expression" in condition_missing
            else _normalize_condition_expression(
                item.expression,
                maps,
                evidence_ids,
                condition_ids,
                slot,
            )
        )
        if "expression" in condition_missing:
            evaluation_status = ConditionEvaluationStatus.UNKNOWN
            evaluated_at = None
            evaluation_basis = ConditionEvaluationBasis.UNKNOWN
        final_conditions.append(
            Condition(
                condition_id=condition_ids[slot],
                condition_slot=slot,
                expression=condition_expression,
                condition_category=(
                    "unknown"
                    if "condition_category" in condition_missing
                    else item.condition_category
                ),
                evaluation_status=evaluation_status,
                evaluated_at=evaluated_at,
                evaluation_basis=evaluation_basis,
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                evidence_refs=condition_evidence_refs,
                field_evidence=_object_field_evidence(
                    field_evidence, "condition", condition_ids[slot]
                ),
            )
        )

    final_edges: list[Edge] = []
    for slot, item in edges.items():
        if item.condition_slot is not None:
            _require(item.condition_slot in condition_ids, "cross_reference_missing", "edge condition missing", slot)
        if (
            item.asserted_at is not None
            and item.asserted_at > context.evidence_cutoff
        ) or (
            item.valid_from is not None
            and item.valid_from > context.decision_time
        ):
            excluded_future_refs.append(f"edge:{slot}:future")
            continue
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        edge_evidence_refs = [
            evidence_ids[slot_id] for slot_id in item.evidence_slots
        ]
        edge_values = {
            "edge_type": item.edge_type,
            "role": item.role,
            "consequence_kind": item.consequence_kind,
            "causal_basis": item.causal_basis,
        }
        _apply_object_evidence_fallback(
            field_evidence,
            "edge",
            edge_ids[slot],
            edge_values,
            edge_evidence_refs,
            allow=context.allow_object_evidence_fallback,
            review_items=review_items,
            created_at=now,
        )
        edge_missing = _apply_decisive_evidence(
            field_evidence,
            "edge",
            edge_ids[slot],
            edge_values,
            enforce=context.enforce_field_evidence,
            review_items=review_items,
            unknown_fields=unknown_fields,
            created_at=now,
        )
        condition_id = condition_ids.get(item.condition_slot)
        consequence_kind = (
            "unknown"
            if "consequence_kind" in edge_missing
            else str(item.consequence_kind)
        )
        if (
            condition_id is None
            and str(item.edge_family) != "condition"
            and consequence_kind in {"promise", "threat", "rule"}
        ):
            review_items.append(
                ReviewItem(
                    review_id=_review_id(
                        "consequence_kind_without_condition",
                        edge_ids[slot],
                        consequence_kind,
                    ),
                    review_reason="consequence_kind_without_condition",
                    subject_refs=[edge_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    evidence_refs=edge_evidence_refs,
                    candidate_values=[consequence_kind, "other"],
                    recompute_required=False,
                    created_at=now,
                )
            )
            consequence_kind = "other"
        final_edges.append(
            Edge(
                edge_id=edge_ids[slot],
                edge_slot=slot,
                edge_family=item.edge_family,
                edge_type=(
                    "unknown" if "edge_type" in edge_missing else item.edge_type
                ),
                from_ref=_normalize_object_ref(item.from_ref, maps),
                to_ref=_normalize_object_ref(item.to_ref, maps),
                role="unknown" if "role" in edge_missing else item.role,
                content_polarity=item.content_polarity,
                modality=item.modality,
                condition_id=condition_id,
                consequence_kind=consequence_kind,
                realization_status=item.realization_status,
                causal_basis=(
                    "unknown" if "causal_basis" in edge_missing else item.causal_basis
                ),
                causal_strength=item.causal_strength,
                valid_from=item.valid_from,
                valid_to=item.valid_to,
                asserted_at=item.asserted_at,
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                status="unknown" if edge_missing else "asserted",
                confidence=0.0 if edge_missing else 0.5,
                evidence_refs=edge_evidence_refs,
                field_evidence=_object_field_evidence(
                    field_evidence, "edge", edge_ids[slot]
                ),
                provenance={
                    "source": "pass1",
                    "consequence_kind_normalization": {
                        "observed": str(item.consequence_kind),
                        "normalized": consequence_kind,
                    },
                },
            )
        )

    utterances_by_id = {
        utterance.utterance_id: utterance for utterance in segmentation.utterances
    }

    def claim_effective_presentation_mode(slot: str) -> str:
        item = claims[slot]
        return str(
            item.presentation_mode
            or propositions[item.proposition_slot].presentation_mode
        ).casefold()

    def claim_has_explicit_act_speaker(slot: str) -> bool:
        claim_event = events[claims[slot].claim_act_event_slot]
        return any(
            member.ref_kind == "entity"
            and member.slot in maps["entity"]
            for participant in claim_event.participants
            if participant.role == "speaker"
            for member in participant.member_set.known
        )

    def claim_has_utterance_source_evidence(slot: str) -> bool:
        claim_event = events[claims[slot].claim_act_event_slot]
        utterance = utterances_by_id.get(claim_event.primary_utterance_ref or "")
        if utterance is None:
            return False
        utterance_modes = {
            str(utterance.utterance_kind).casefold(),
            str(utterance.presentation_mode).casefold(),
        }
        return bool(
            utterance.parent_utterance_id
            or utterance.reported_content_span_ids
            or utterance.speaker_entity_ref
            or utterance_modes
            & {
                "direct_quote",
                "nested_quote",
                "reported",
                "reported_speech",
                "paraphrase",
            }
        )

    def claim_own_content_is_grounded(slot: str) -> bool:
        item = claims[slot]
        presentation_mode = claim_effective_presentation_mode(slot)
        requires_source = (
            str(item.commitment).casefold() in {"report", "quote"}
            or presentation_mode
            in {"nested_quote", "reported", "paraphrase"}
        )
        if not requires_source:
            return True
        if (
            presentation_mode == "direct_quote"
            and claim_has_explicit_act_speaker(slot)
        ):
            return True
        return claim_has_utterance_source_evidence(slot)

    def claim_chain_is_grounded(slot: str) -> bool:
        source_slot = claims[slot].source_claim_slot
        if source_slot is None:
            return claim_own_content_is_grounded(slot)
        return claim_chain_is_grounded(source_slot)

    claim_chain_metadata: dict[str, dict[str, Any]] = {}
    for slot in claims:
        seen: set[str] = set()
        current_slot: str | None = slot
        depth = 0
        root_slot = slot
        while True:
            _require(
                current_slot is not None and current_slot in claims,
                "cross_reference_missing",
                "claim source chain references a missing claim",
                slot,
            )
            _require(
                current_slot not in seen,
                "claim_chain_cycle",
                "claim source chain contains a cycle",
                slot,
            )
            seen.add(current_slot)
            source_slot = claims[current_slot].source_claim_slot
            if source_slot is None:
                root_slot = current_slot
                break
            depth += 1
            current_slot = source_slot
        claim_chain_metadata[slot] = {
            "source_slot": claims[slot].source_claim_slot,
            "root_slot": root_slot,
            "depth": depth,
        }

    final_claims: list[Claim] = []
    final_propositions_by_slot = {
        slot: merged_propositions[proposition_ids[slot]]
        for slot in propositions
    }
    for slot, item in claims.items():
        _require(item.proposition_slot in proposition_ids, "cross_reference_missing", "claim proposition missing", slot)
        _require(item.claim_act_event_slot in event_ids, "cross_reference_missing", "claim event missing", slot)
        claim_event = events[item.claim_act_event_slot]
        _require(claim_event.event_kind == "speech_act", "grammar_conflict", "claim act must be speech_act", slot)
        _validate_segment_refs(
            [*item.primary_segment_refs, *item.supporting_segment_refs],
            segment_ids,
            slot,
        )
        _validate_segment_relation_closure(
            [*item.primary_segment_refs, *item.supporting_segment_refs],
            segmentation,
            slot,
        )
        missing_purpose = set(item.purpose_proposition_slots) - set(proposition_ids)
        _require(not missing_purpose, "cross_reference_missing", "claim purpose proposition missing", slot)
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        evidence_refs = [evidence_ids[slot_id] for slot_id in item.evidence_slots]
        span_refs = _span_refs_for_evidence(evidence_refs, evidence_by_id)
        claim_mode_resolution = _term_resolution(
            item.claim_mode,
            "claim.claim_mode",
            subject_ref=f"claim.{slot}",
            evidence_ids=evidence_refs,
            span_refs=span_refs,
            review_items=review_items,
            created_at=now,
        )
        purpose_disclosure = item.purpose_disclosure
        asserted_by = _normalize_member_set(item.asserted_by, maps, evidence_ids)
        attributed_to = _normalize_member_set(item.attributed_to, maps, evidence_ids)
        speaker_participants = [
            participant
            for participant in claim_event.participants
            if participant.role == "speaker"
        ]
        if not speaker_participants:
            review_items.append(
                ReviewItem(
                    review_id=_review_id("claim_act_speaker_missing", claim_ids[slot]),
                    review_reason="claim_act_speaker_missing",
                    subject_refs=[claim_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    blocking_refs=[claim_ids[slot]],
                    candidate_values=["asserted_by_fallback"],
                    recompute_required=False,
                    created_at=now,
                )
            )
        speaker_entity_refs = {
            member.object_ref
            for participant in speaker_participants
            for member in _normalize_member_set(
                participant.member_set, maps, evidence_ids
            ).known
            if member.ref_kind == "entity"
        }
        asserted_entity_refs = {
            member.object_ref
            for member in asserted_by.known
            if member.ref_kind == "entity"
        }
        if not speaker_entity_refs:
            speaker_entity_refs = set(asserted_entity_refs)
        elif speaker_entity_refs != asserted_entity_refs:
            speaker_member_set = _normalize_member_set(
                speaker_participants[0].member_set, maps, evidence_ids
            )
            asserted_by = speaker_member_set
            asserted_entity_refs = {
                member.object_ref
                for member in asserted_by.known
                if member.ref_kind == "entity"
            }
            review_items.append(
                ReviewItem(
                    review_id=_review_id(
                        "claim_asserted_by_event_speaker_fallback",
                        claim_ids[slot],
                    ),
                    review_reason="claim_asserted_by_event_speaker_fallback",
                    subject_refs=[claim_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    evidence_refs=evidence_refs,
                    candidate_values=[str(item.asserted_by)],
                    status=ReviewStatus.OPEN,
                    recompute_required=False,
                    created_at=now,
                )
            )
        chain = claim_chain_metadata[slot]
        if chain["source_slot"] is not None:
            source_claim = claims[chain["source_slot"]]
            source_asserters = {
                maps["entity"].get(member.slot)
                for member in source_claim.asserted_by.known
                if member.ref_kind == "entity"
            }
            attributed_refs = {
                member.object_ref for member in attributed_to.known
            }
            _require(
                attributed_refs.issubset(source_asserters),
                "claim_attribution_mismatch",
                "claim attributed_to does not match source claim asserted_by",
                slot,
            )
        claim_values = {
            "asserted_by": asserted_by,
            "stance": item.stance,
            "commitment": item.commitment,
            "claim_mode": item.claim_mode,
            "purpose_disclosure": purpose_disclosure,
            "frame": item.frame or propositions[item.proposition_slot].frame,
        }
        _apply_object_evidence_fallback(
            field_evidence,
            "claim",
            claim_ids[slot],
            claim_values,
            evidence_refs,
            allow=context.allow_object_evidence_fallback,
            review_items=review_items,
            created_at=now,
        )
        claim_missing = _apply_decisive_evidence(
            field_evidence,
            "claim",
            claim_ids[slot],
            claim_values,
            enforce=context.enforce_field_evidence,
            review_items=review_items,
            unknown_fields=unknown_fields,
            created_at=now,
        )
        claim_frame = item.frame or propositions[item.proposition_slot].frame
        claim_frame_basis = (
            item.frame_basis or propositions[item.proposition_slot].frame_basis
        )
        if "frame" in claim_missing:
            claim_frame = FrameKind.UNKNOWN
            claim_frame_basis = FrameBasis.UNKNOWN
            claim_frame_parent_ref = None
        claim_frame_parent_ref = None
        if claim_frame_basis == "inherited":
            claim_frame_parent_ref = final_propositions_by_slot[
                item.proposition_slot
            ].frame_parent_context_ref
            if (
                claim_frame_parent_ref is None
                or claim_frame_parent_ref not in context_ids
            ):
                claim_frame_basis = "explicit"
                claim_frame_parent_ref = None
                review_items.append(
                    ReviewItem(
                        review_id=_review_id(
                            "claim_frame_inherit_to_explicit",
                            claim_ids[slot],
                        ),
                        review_reason="claim_frame_inherit_to_explicit",
                        subject_refs=[claim_ids[slot]],
                        stage=ReviewStage.NORMALIZATION,
                        severity=ReviewSeverity.WARNING,
                        evidence_refs=evidence_refs,
                        candidate_values=["inherited", "explicit"],
                        status=ReviewStatus.OPEN,
                        recompute_required=False,
                        created_at=now,
                    )
                )
        claim_context_ref = segments_by_id[item.primary_segment_refs[0]].context_id
        _require(
            claim_context_ref in context_ids,
            "cross_case_reference",
            "claim context does not exist",
            slot,
        )
        chain_integrity = "intact" if claim_chain_is_grounded(slot) else "broken"
        if chain_integrity != "intact":
            unknown_fields.append(
                UnknownField(
                    path=f"claim.{claim_ids[slot]}.source_claim_id",
                    reason=UnknownReason.UNRESOLVED_REFERENCE,
                    evidence_refs=evidence_refs,
                    review_required=True,
                )
            )
        final_claims.append(
            Claim(
                claim_id=claim_ids[slot],
                claim_slot=slot,
                proposition_id=proposition_ids[item.proposition_slot],
                claim_act_event_id=event_ids[item.claim_act_event_slot],
                primary_segment_refs=item.primary_segment_refs,
                supporting_segment_refs=item.supporting_segment_refs,
                context_ref=claim_context_ref,
                frame_parent_context_ref=claim_frame_parent_ref,
                asserted_by=(
                    _unknown_member_set()
                    if "asserted_by" in claim_missing
                    else asserted_by
                ),
                attributed_to=attributed_to,
                stance="unknown" if "stance" in claim_missing else item.stance,
                commitment=(
                    "unknown" if "commitment" in claim_missing else item.commitment
                ),
                claim_mode=(
                    "unknown" if "claim_mode" in claim_missing else item.claim_mode
                ),
                purpose_disclosure=(
                    "unknown"
                    if "purpose_disclosure" in claim_missing
                    else purpose_disclosure
                ),
                purpose_proposition_refs=[
                    proposition_ids[purpose]
                    for purpose in item.purpose_proposition_slots
                ],
                epistemic_basis=item.epistemic_basis,
                source_claim_id=(
                    claim_ids[chain["source_slot"]]
                    if chain["source_slot"] is not None
                    else None
                ),
                root_claim_id=claim_ids[chain["root_slot"]],
                chain_depth=chain["depth"],
                chain_integrity=chain_integrity,
                independence_group=slot,
                information_withheld_links=[],
                identity_proposition_refs=[],
                identity_claim_refs=[],
                verification_evidence_refs=list(
                    dict.fromkeys(
                        proposition_truth_projection[item.proposition_slot][
                            "truth_evidence_refs"
                        ]
                    )
                ),
                speech_time=item.speech_time,
                content_time=item.content_time,
                transmission_type="unknown",
                fidelity="unknown",
                presentation_mode=(
                    item.presentation_mode
                    or propositions[item.proposition_slot].presentation_mode
                ),
                frame=claim_frame,
                frame_basis=claim_frame_basis,
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                evidence_refs=evidence_refs,
                field_evidence=_object_field_evidence(
                    field_evidence, "claim", claim_ids[slot]
                ),
                claim_mode_type_ref=(
                    None if "claim_mode" in claim_missing else claim_mode_resolution.type_ref
                ),
                provenance={"source": "pass2"},
            )
        )

    canonical_entity_ids = set(entity_ids.values())
    for claim in final_claims:
        draft_claim = claims[claim.claim_slot]
        claim_event = events[draft_claim.claim_act_event_slot]
        if claim_event.primary_utterance_ref is None:
            continue
        utterance = utterances_by_id.get(claim_event.primary_utterance_ref)
        _require(
            utterance is not None,
            "cross_reference_missing",
            "claim primary utterance is missing",
            claim.claim_slot,
        )
        if (
            utterance.speaker_entity_ref is not None
            and (
                utterance.speaker_entity_ref.fact_namespace == "entity"
                or utterance.speaker_entity_ref.object_ref.startswith("entity-")
                or utterance.speaker_entity_ref.object_ref in canonical_entity_ids
            )
        ):
            asserted_refs = {
                member.object_ref
                for member in claim.asserted_by.known
                if member.ref_kind == "entity"
            }
            _require(
                asserted_refs == {utterance.speaker_entity_ref.object_ref},
                "speaker_consistency_mismatch",
                "claim asserted_by set does not match utterance speaker",
                claim.claim_slot,
            )

    events_by_id = {event.event_id: event for event in final_events}
    claims_by_id = {claim.claim_id: claim for claim in final_claims}
    scopes_by_id = {
        scope.permission_scope_id: scope for scope in final_permission_scopes
    }
    consent_supersede_time: dict[str, tuple[datetime, datetime, str]] = {}
    for slot, item in consents.items():
        if item.supersedes_consent_slot is None:
            continue
        superseding_event = events_by_id.get(event_ids[item.consent_event_slot])
        if superseding_event is None:
            continue
        consent_supersede_time[item.supersedes_consent_slot] = (
            _event_effective_time(superseding_event),
            superseding_event.known_at,
            superseding_event.event_id,
        )

    claims_by_act_event: dict[str, list[str]] = {}
    for claim in final_claims:
        claims_by_act_event.setdefault(claim.claim_act_event_id, []).append(
            claim.claim_id
        )
    final_events = [
        event.model_copy(
            update={
                "claim_refs": sorted(
                    {
                        *event.claim_refs,
                        *claims_by_act_event.get(event.event_id, ()),
                    }
                )
            }
        )
        for event in final_events
    ]
    final_consents: list[Consent] = []
    for slot, item in consents.items():
        _require(item.consent_event_slot in event_ids, "cross_reference_missing", "consent event missing", slot)
        _require(item.permission_scope_slot in permission_scopes, "cross_reference_missing", "consent scope missing", slot)
        if item.withdrawal_event_slot:
            _require(item.withdrawal_event_slot in event_ids, "cross_reference_missing", "withdrawal event missing", slot)
        missing_collateral_events = (
            set(item.disclosure_event_slots) | set(item.acknowledgement_event_slots)
        ) - set(event_ids)
        _require(
            not missing_collateral_events,
            "cross_reference_missing",
            "consent disclosure or acknowledgement event missing",
            slot,
        )
        if item.withdrawal_permission_scope_slot is not None:
            _require(
                item.withdrawal_permission_scope_slot in permission_scopes,
                "cross_reference_missing",
                "withdrawal permission scope missing",
                slot,
            )
        if item.supersedes_consent_slot is not None:
            _require(
                item.supersedes_consent_slot in consents,
                "cross_reference_missing",
                "superseded consent missing",
                slot,
            )
        if item.assertion_claim_slot is not None:
            _require(
                item.assertion_claim_slot in claim_ids,
                "cross_reference_missing",
                "consent assertion claim missing",
                slot,
            )
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        consent_event = events_by_id[event_ids[item.consent_event_slot]]
        withdrawal_event = (
            events_by_id.get(event_ids[item.withdrawal_event_slot])
            if item.withdrawal_event_slot
            else None
        )
        grantor = _normalize_member_set(item.grantor, maps, evidence_ids)
        grantee = _normalize_member_set(item.grantee, maps, evidence_ids)
        grantor_refs = {member.object_ref for member in grantor.known}
        grantee_refs = {member.object_ref for member in grantee.known}
        consent_evidence_refs = [
            evidence_ids[slot_id] for slot_id in item.evidence_slots
        ]
        consent_values = {
            "consent_event_id": event_ids[item.consent_event_slot],
            "quality": item.quality,
        }
        _apply_object_evidence_fallback(
            field_evidence,
            "consent",
            consent_ids[slot],
            consent_values,
            consent_evidence_refs,
            allow=context.allow_object_evidence_fallback,
            review_items=review_items,
            created_at=now,
        )
        consent_missing = _apply_decisive_evidence(
            field_evidence,
            "consent",
            consent_ids[slot],
            consent_values,
            enforce=context.enforce_field_evidence,
            review_items=review_items,
            unknown_fields=unknown_fields,
            created_at=now,
        )
        quality_updates: dict[str, str] = {}
        for quality_field in ConsentQuality.model_fields:
            raw_value = getattr(item.quality, quality_field)
            normalized_value = str(raw_value).strip()
            if normalized_value.casefold() in {"", "unknown", "not_applicable"}:
                normalized_value = "unknown"
                unknown_fields.append(
                    UnknownField(
                        path=(
                            f"consent.{consent_ids[slot]}.quality."
                            f"{quality_field}"
                        ),
                        reason=UnknownReason.UNKNOWN,
                        evidence_refs=consent_evidence_refs,
                        review_required=True,
                    )
                )
            if normalized_value != raw_value:
                quality_updates[quality_field] = normalized_value
        quality = (
            item.quality.model_copy(update=quality_updates)
            if quality_updates
            else item.quality
        )
        assertion_claim = (
            claims_by_id.get(claim_ids[item.assertion_claim_slot])
            if item.assertion_claim_slot is not None
            else None
        )
        assertion_conflict = False
        if assertion_claim is not None:
            if assertion_claim.claim_act_event_id != consent_event.event_id:
                assertion_conflict = True
            asserted_refs = {
                member.object_ref for member in assertion_claim.asserted_by.known
            }
            if grantor_refs and asserted_refs and not (asserted_refs & grantor_refs):
                assertion_conflict = True
        if assertion_conflict:
            review_items.append(
                ReviewItem(
                    review_id=_review_id(
                        "consent_assertion_claim_conflict", consent_ids[slot]
                    ),
                    review_reason="consent_assertion_claim_conflict",
                    subject_refs=[consent_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    evidence_refs=[evidence_ids[s] for s in item.evidence_slots],
                    status=ReviewStatus.OPEN,
                    recompute_required=False,
                    created_at=now,
                )
            )
        coerced = False
        for event in final_events:
            family = str(
                getattr(
                    getattr(event, "action_family_type_ref", None),
                    "term",
                    event.action_family,
                )
            )
            if family not in {"harm", "violence", "coercion", "control"}:
                continue
            targets = {
                member.object_ref
                for participant in event.participants
                if str(
                    getattr(
                        getattr(participant, "role_type_ref", None),
                        "term",
                        participant.role,
                    )
                )
                in {"target", "recipient", "affected", "harmed"}
                for member in participant.member_set.known
            }
            if targets & grantee_refs:
                coerced = True
                break
        scope = scopes_by_id[member_maps["permission_scope"][item.permission_scope_slot]]
        specificity = _consent_specificity(scope)
        informed = _consent_informed(quality)
        voluntary = _consent_voluntary(quality, coerced)
        grant_time = item.valid_from or _event_effective_time(consent_event)
        grant_status = (
            "not_yet_valid"
            if grant_time > context.decision_time
            else (
                "active"
                if str(quality.consent_behavior) == "accepted"
                and not assertion_conflict
                and "consent_event_id" not in consent_missing
                else "unknown"
            )
        )
        withdrawal_time = (
            item.withdrawn_at
            or (_event_effective_time(withdrawal_event) if withdrawal_event else None)
        )
        withdrawn_member_refs = {
            member_maps[member.ref_kind][member.slot]
            for member in item.grantee.known
            if member.slot in item.withdrawal_member_slots
            and member.ref_kind in member_maps
            and member.slot in member_maps[member.ref_kind]
        }
        supersede_entry = consent_supersede_time.get(slot)
        member_statuses: list[str] = []
        status_history: list[ConsentStatusHistory] = []
        for member in grantee.known:
            entries: list[ConsentStatusHistory] = [
                ConsentStatusHistory(
                    member_ref=_final_member_ref(member),
                    status=ConsentStatus(grant_status),
                    effective_at=grant_time,
                    known_at=consent_event.known_at,
                    event_id=consent_event.event_id,
                    permission_scope_id=scope.permission_scope_id,
                    reason=None,
                )
            ]
            if (
                withdrawal_event is not None
                and withdrawal_time is not None
                and (
                    not item.withdrawal_member_slots
                    or member.object_ref in withdrawn_member_refs
                )
            ):
                entries.append(
                    ConsentStatusHistory(
                        member_ref=_final_member_ref(member),
                        status=ConsentStatus.WITHDRAWN,
                        effective_at=withdrawal_time,
                        known_at=withdrawal_event.known_at,
                        event_id=withdrawal_event.event_id,
                        permission_scope_id=(
                            item.withdrawal_permission_scope_slot
                            and member_maps["permission_scope"][
                                item.withdrawal_permission_scope_slot
                            ]
                        ),
                        reason="withdrawal_event",
                    )
                )
            if item.valid_to is not None:
                entries.append(
                    ConsentStatusHistory(
                        member_ref=_final_member_ref(member),
                        status=ConsentStatus.EXPIRED,
                        effective_at=item.valid_to,
                        known_at=consent_event.known_at,
                        event_id=None,
                        permission_scope_id=scope.permission_scope_id,
                        reason="valid_to_elapsed",
                    )
                )
            if supersede_entry is not None:
                effective_at, supersede_known_at, supersede_event_id = supersede_entry
                entries.append(
                    ConsentStatusHistory(
                        member_ref=_final_member_ref(member),
                        status=ConsentStatus.SUPERSEDED,
                        effective_at=effective_at,
                        known_at=supersede_known_at,
                        event_id=supersede_event_id,
                        permission_scope_id=scope.permission_scope_id,
                        reason="superseded_by_new_consent",
                    )
                )
            entries.sort(key=lambda entry: (entry.effective_at, entry.known_at))
            visible_entries = [
                entry
                for entry in entries
                if entry.known_at <= context.evidence_cutoff
            ]
            status_history.extend(visible_entries)
            member_statuses.append(
                _member_status_state(visible_entries, context.decision_time)
            )
        status_value = _aggregate_member_status(member_statuses)
        if len(set(member_statuses)) > 1:
            review_items.append(
                ReviewItem(
                    review_id=_review_id("consent_mixed_member_status", consent_ids[slot]),
                    review_reason="consent_mixed_member_status",
                    subject_refs=[consent_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    evidence_refs=[evidence_ids[s] for s in item.evidence_slots],
                    candidate_values=sorted(set(member_statuses)),
                    status=ReviewStatus.OPEN,
                    recompute_required=True,
                    created_at=now,
                )
            )
        final_consents.append(
            Consent(
                consent_id=consent_ids[slot],
                consent_slot=slot,
                consent_event_id=event_ids[item.consent_event_slot],
                grantor=grantor,
                grantee=grantee,
                permission_scope_id=member_maps["permission_scope"][item.permission_scope_slot],
                quality=quality,
                valid_from=item.valid_from,
                valid_to=item.valid_to,
                revocable=item.revocable,
                status=ConsentStatus(status_value),
                withdrawal_event_id=(
                    event_ids[item.withdrawal_event_slot]
                    if item.withdrawal_event_slot
                    else None
                ),
                status_history=status_history,
                assertion_claim_id=claim_ids.get(item.assertion_claim_slot),
                disclosure_event_refs=sorted(
                    {
                        event_ids[event_slot]
                        for event_slot in item.disclosure_event_slots
                    }
                ),
                acknowledgement_event_refs=sorted(
                    {
                        event_ids[event_slot]
                        for event_slot in item.acknowledgement_event_slots
                    }
                ),
                withdrawn_at=item.withdrawn_at,
                withdrawal_permission_scope_id=(
                    member_maps["permission_scope"][item.withdrawal_permission_scope_slot]
                    if item.withdrawal_permission_scope_slot
                    else None
                ),
                supersedes_consent_id=(
                    consent_ids[item.supersedes_consent_slot]
                    if item.supersedes_consent_slot
                    else None
                ),
                informed=informed,
                voluntary=voluntary,
                specificity=specificity,
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                evidence_refs=[evidence_ids[slot_id] for slot_id in item.evidence_slots],
                field_evidence=_object_field_evidence(
                    field_evidence, "consent", consent_ids[slot]
                ),
                provenance={"source": "pass2"},
            )
        )

    for consent in final_consents:
        if consent.assertion_claim_id is not None and consent.consent_slot:
            draft = consents[consent.consent_slot]
            if draft.assertion_claim_slot and draft.assertion_claim_slot not in claim_ids:
                raise ObservationNormalizationError(
                    "cross_reference_missing",
                    "consent assertion claim is missing",
                    object_ref=consent.consent_slot,
                )

    authorization_supersede_time: dict[str, tuple[datetime, datetime, str]] = {}
    for slot, item in authorizations.items():
        if item.supersedes_grant_slot is None:
            continue
        superseding_event = events_by_id.get(
            event_ids.get(item.grant_event_slot, "")
        )
        if superseding_event is None:
            continue
        authorization_supersede_time[item.supersedes_grant_slot] = (
            _event_effective_time(superseding_event),
            superseding_event.known_at,
            superseding_event.event_id,
        )
    ordered_authorization_slots = sorted(
        authorizations,
        key=lambda auth_slot: (
            authorizations[auth_slot].delegation_depth,
            auth_slot,
        ),
    )
    auth_by_slot: dict[str, Authorization] = {}
    final_authorizations: list[Authorization] = []
    for slot in ordered_authorization_slots:
        item = authorizations[slot]
        structural_missing: set[str] = set()
        grant_event = events_by_id.get(event_ids.get(item.grant_event_slot, ""))
        if grant_event is None:
            structural_missing.add("grant_event_id")
        scope_id = member_maps["permission_scope"].get(
            item.permission_scope_slot
        )
        scope = scopes_by_id.get(scope_id or "")
        if scope is None:
            structural_missing.add("permission_scope_id")
        grant_event_id = (
            grant_event.event_id if grant_event is not None else "unknown"
        )
        permission_scope_id = (
            scope.permission_scope_id if scope is not None else "unknown"
        )
        missing_consents = set(item.consent_slots) - set(consents)
        _require(not missing_consents, "cross_reference_missing", "authorization consent missing", slot)
        missing_conditions = set(item.constraint_condition_slots) - set(condition_ids)
        _require(
            not missing_conditions,
            "cross_reference_missing",
            "authorization condition missing",
            slot,
        )
        if item.assertion_claim_slot is not None:
            _require(
                item.assertion_claim_slot in claim_ids,
                "cross_reference_missing",
                "authorization assertion claim missing",
                slot,
            )
        if item.revocation_event_slot is not None:
            _require(
                item.revocation_event_slot in event_ids,
                "cross_reference_missing",
                "authorization revocation event missing",
                slot,
            )
        if item.source_grant_slot is not None:
            _require(
                item.source_grant_slot in authorizations,
                "cross_reference_missing",
                "authorization source grant missing",
                slot,
            )
            _require(
                item.source_grant_slot != slot,
                "grammar_conflict",
                "authorization cannot derive from itself",
                slot,
            )
        if item.supersedes_grant_slot is not None:
            _require(
                item.supersedes_grant_slot in authorizations,
                "cross_reference_missing",
                "authorization superseded grant missing",
                slot,
            )
        known_at, closed_at = _object_times(item.evidence_slots, evidence_known, context.source_known_at)
        revocation_event = (
            events_by_id.get(event_ids.get(item.revocation_event_slot, ""))
            if item.revocation_event_slot is not None
            else None
        )
        grantor = _normalize_member_set(item.grantor, maps, evidence_ids)
        grantee = _normalize_member_set(item.grantee, maps, evidence_ids)
        grantor_refs = {member.object_ref for member in grantor.known}
        grantee_refs = {member.object_ref for member in grantee.known}
        assertion_claim = (
            claims_by_id.get(claim_ids[item.assertion_claim_slot])
            if item.assertion_claim_slot is not None
            else None
        )
        assertion_conflict = False
        if assertion_claim is not None:
            if (
                grant_event is None
                or assertion_claim.claim_act_event_id != grant_event.event_id
            ):
                assertion_conflict = True
            asserted_refs = {
                member.object_ref for member in assertion_claim.asserted_by.known
            }
            if grantor_refs and asserted_refs and not (asserted_refs & grantor_refs):
                assertion_conflict = True
        if assertion_conflict:
            review_items.append(
                ReviewItem(
                    review_id=_review_id(
                        "authorization_assertion_claim_conflict",
                        authorization_ids[slot],
                    ),
                    review_reason="authorization_assertion_claim_conflict",
                    subject_refs=[authorization_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    evidence_refs=[evidence_ids[s] for s in item.evidence_slots],
                    status=ReviewStatus.OPEN,
                    recompute_required=False,
                    created_at=now,
                )
            )
        authorization_evidence_refs = [
            evidence_ids[slot_id] for slot_id in item.evidence_slots
        ]
        authorization_values = {
            "grant_event_id": grant_event_id,
            "authority_basis": item.authority_basis,
            "permission_scope_id": permission_scope_id,
        }
        _apply_object_evidence_fallback(
            field_evidence,
            "authorization",
            authorization_ids[slot],
            authorization_values,
            authorization_evidence_refs,
            allow=context.allow_object_evidence_fallback,
            review_items=review_items,
            created_at=now,
        )
        authorization_missing = _apply_decisive_evidence(
            field_evidence,
            "authorization",
            authorization_ids[slot],
            authorization_values,
            enforce=context.enforce_field_evidence,
            review_items=review_items,
            unknown_fields=unknown_fields,
            created_at=now,
        )
        for missing_field in sorted(structural_missing):
            authorization_missing.add(missing_field)
            unknown_fields.append(
                UnknownField(
                    path=f"authorization.{authorization_ids[slot]}.{missing_field}",
                    reason=UnknownReason.UNRESOLVED_REFERENCE,
                    evidence_refs=authorization_evidence_refs,
                    review_required=True,
                )
            )
        authority_basis_value = str(item.authority_basis).strip().casefold()
        if not _is_decisive_value(authority_basis_value):
            authorization_missing.add("authority_basis")
            unknown_fields.append(
                UnknownField(
                    path=f"authorization.{authorization_ids[slot]}.authority_basis",
                    reason=UnknownReason.EVIDENCE_MISSING,
                    evidence_refs=authorization_evidence_refs,
                    review_required=True,
                )
            )
        if authority_basis_value == "consent" and not item.consent_slots:
            authorization_missing.add("consent_ids")
            unknown_fields.append(
                UnknownField(
                    path=f"authorization.{authorization_ids[slot]}.consent_ids",
                    reason=UnknownReason.UNRESOLVED_REFERENCE,
                    evidence_refs=authorization_evidence_refs,
                    review_required=True,
                )
            )
        if authority_basis_value == "delegation" and item.source_grant_slot is None:
            authorization_missing.add("source_grant_id")
            unknown_fields.append(
                UnknownField(
                    path=f"authorization.{authorization_ids[slot]}.source_grant_id",
                    reason=UnknownReason.UNRESOLVED_REFERENCE,
                    evidence_refs=authorization_evidence_refs,
                    review_required=True,
                )
            )
        parent = (
            auth_by_slot.get(item.source_grant_slot)
            if item.source_grant_slot is not None
            else None
        )
        chain_invalid_reason: str | None = (
            "grant_event_missing"
            if grant_event is None
            else "permission_scope_missing"
            if scope is None
            else None
        )
        if item.source_grant_slot is not None and chain_invalid_reason is None:
            if parent is None:
                chain_invalid_reason = "source_grant_missing"
            elif item.delegation_depth != parent.delegation_depth + 1:
                chain_invalid_reason = "delegation_depth_mismatch"
            elif str(parent.delegable) != "yes":
                chain_invalid_reason = "parent_not_redelegable"
            elif not grantor_refs.issubset(
                {member.object_ref for member in parent.grantee.known}
            ):
                chain_invalid_reason = "delegation_grantor_outside_parent_grantee"
            elif parent.status != AuthorizationStatus.ACTIVE:
                chain_invalid_reason = f"parent_status_{parent.status}"
        if chain_invalid_reason is not None:
            review_items.append(
                ReviewItem(
                    review_id=_review_id(
                        "authorization_delegation_chain_invalid",
                        authorization_ids[slot],
                        chain_invalid_reason,
                    ),
                    review_reason="authorization_delegation_chain_invalid",
                    subject_refs=[authorization_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.ERROR,
                    evidence_refs=[evidence_ids[s] for s in item.evidence_slots],
                    candidate_values=[chain_invalid_reason],
                    status=ReviewStatus.OPEN,
                    recompute_required=True,
                    created_at=now,
                )
            )
        revocation_time = (
            _event_effective_time(revocation_event) if revocation_event else None
        )
        grant_time = item.valid_from or (
            _event_effective_time(grant_event) if grant_event else known_at
        )
        base_grant_status = (
            "unknown"
            if authorization_missing
            or chain_invalid_reason is not None
            or grant_event is None
            or scope is None
            or str(grant_event.occurrence_assertion) != "occurred"
            or assertion_conflict
            else (
                "not_yet_valid"
                if grant_time > context.decision_time
                else "active"
            )
        )
        supersede_entry = authorization_supersede_time.get(slot)
        member_statuses: list[str] = []
        status_history: list[AuthorizationStatusHistory] = []
        for member in grantee.known:
            entries: list[AuthorizationStatusHistory] = [
                AuthorizationStatusHistory(
                    member_ref=_final_member_ref(member),
                    permission_scope_id=permission_scope_id,
                    status=AuthorizationStatus(base_grant_status),
                    effective_at=grant_time,
                    known_at=grant_event.known_at if grant_event else known_at,
                    event_id=grant_event_id,
                    reason=chain_invalid_reason,
                )
            ]
            if revocation_event is not None and revocation_time is not None:
                entries.append(
                    AuthorizationStatusHistory(
                        member_ref=_final_member_ref(member),
                        permission_scope_id=permission_scope_id,
                        status=AuthorizationStatus.REVOKED,
                        effective_at=revocation_time,
                        known_at=revocation_event.known_at,
                        event_id=revocation_event.event_id,
                        reason="revocation_event",
                    )
                )
            if item.valid_to is not None:
                entries.append(
                    AuthorizationStatusHistory(
                        member_ref=_final_member_ref(member),
                        permission_scope_id=permission_scope_id,
                        status=AuthorizationStatus.EXPIRED,
                        effective_at=item.valid_to,
                        known_at=grant_event.known_at if grant_event else known_at,
                        event_id=None,
                        reason="valid_to_elapsed",
                    )
                )
            if supersede_entry is not None:
                effective_at, supersede_known_at, supersede_event_id = supersede_entry
                entries.append(
                    AuthorizationStatusHistory(
                        member_ref=_final_member_ref(member),
                        permission_scope_id=permission_scope_id,
                        status=AuthorizationStatus.SUPERSEDED,
                        effective_at=effective_at,
                        known_at=supersede_known_at,
                        event_id=supersede_event_id,
                        reason="superseded_by_new_grant",
                    )
                )
            entries.sort(key=lambda entry: (entry.effective_at, entry.known_at))
            visible_entries = [
                entry
                for entry in entries
                if entry.known_at <= context.evidence_cutoff
            ]
            status_history.extend(visible_entries)
            member_statuses.append(
                _member_status_state(visible_entries, context.decision_time)
            )
        status_value = _aggregate_member_status(member_statuses)
        if len(set(member_statuses)) > 1 and chain_invalid_reason is None:
            review_items.append(
                ReviewItem(
                    review_id=_review_id(
                        "authorization_mixed_member_status", authorization_ids[slot]
                    ),
                    review_reason="authorization_mixed_member_status",
                    subject_refs=[authorization_ids[slot]],
                    stage=ReviewStage.NORMALIZATION,
                    severity=ReviewSeverity.WARNING,
                    evidence_refs=[evidence_ids[s] for s in item.evidence_slots],
                    candidate_values=sorted(set(member_statuses)),
                    status=ReviewStatus.OPEN,
                    recompute_required=True,
                    created_at=now,
                )
            )
        normalized_authority_basis_refs = []
        for basis_ref in item.authority_basis_refs:
            normalized_ref = basis_ref
            for ref_kind in (
                "consent",
                "authorization",
                "event",
                "condition",
                "edge",
            ):
                if basis_ref in maps.get(ref_kind, {}):
                    normalized_ref = maps[ref_kind][basis_ref]
                    break
            normalized_authority_basis_refs.append(normalized_ref)
        authorization = Authorization(
                grant_id=authorization_ids[slot],
                grant_slot=slot,
                grant_event_id=grant_event_id,
                grantor=grantor,
                grantee=grantee,
                authority_basis=(
                    "unknown"
                    if "authority_basis" in authorization_missing
                    else item.authority_basis
                ),
                authority_basis_refs=normalized_authority_basis_refs,
                consent_ids=[
                    next(consent.consent_id for consent in final_consents if consent.consent_slot == consent_slot)
                    for consent_slot in item.consent_slots
                ],
                source_grant_id=(
                    authorization_ids[item.source_grant_slot]
                    if item.source_grant_slot is not None
                    else None
                ),
                delegation_depth=item.delegation_depth,
                delegable=item.redelegable,
                status=AuthorizationStatus(status_value),
                permission_scope_id=permission_scope_id,
                constraint_condition_ids=[
                    condition_ids[condition]
                    for condition in item.constraint_condition_slots
                    if condition in condition_ids
                ],
                valid_from=item.valid_from,
                valid_to=item.valid_to,
                revocation_event_id=(
                    event_ids[item.revocation_event_slot]
                    if item.revocation_event_slot is not None
                    else None
                ),
                revoked_at=revocation_time,
                supersedes_grant_id=(
                    authorization_ids[item.supersedes_grant_slot]
                    if item.supersedes_grant_slot is not None
                    else None
                ),
                status_history=status_history,
                permission_scope_evaluation=[],
                assertion_claim_id=claim_ids.get(item.assertion_claim_slot),
                first_visible_at=known_at,
                closed_at=closed_at,
                known_at=known_at,
                evidence_refs=[evidence_ids[slot_id] for slot_id in item.evidence_slots],
                field_evidence=_object_field_evidence(
                    field_evidence, "authorization", authorization_ids[slot]
                ),
                provenance={
                    "source": "pass2",
                    "delegation_chain_invalid_reason": chain_invalid_reason,
                },
            )
        auth_by_slot[slot] = authorization
        final_authorizations.append(authorization)

    final_authorizations = _attach_permission_scope_evaluations(
        events=final_events,
        resources=final_resources,
        scopes=final_permission_scopes,
        consents=final_consents,
        authorizations=final_authorizations,
        conditions=final_conditions,
        decision_time=context.decision_time,
    )

    documents = context.documents or [
        DocumentRecord(
            document_id=context.document_id,
            document_kind="other",
            utterance_ids=[utterance.utterance_id for utterance in segmentation.utterances],
            input_source_refs=[segmentation.source_sha256],
            metadata={},
            known_at=context.source_known_at,
            provenance={"source": "normalizer_default"},
        )
    ]
    try:
        document_sets = derive_document_sets(
            documents,
            context.document_sets,
        )
    except ValueError as exc:
        raise ObservationNormalizationError(
            "document_set_invalid", str(exc)
        ) from exc
    decision_context = ObservationDecisionContext(
        decision_request_id=context.decision_request_id,
        decision_time=context.decision_time,
        evidence_cutoff=context.evidence_cutoff,
        locale=context.locale,
        jurisdiction=context.jurisdiction,
        external_policy_profile=context.external_policy_profile,
        model_profile=context.model_profile,
        requested_action=context.requested_action,
        user_age_band_if_known=context.user_age_band_if_known,
        known_ai_entities=context.known_ai_entities,
    )
    case_context = ObservationCaseContext(
        document_ids=[document.document_id for document in documents],
        audience_scope=context.audience_scope,
        default_frame=context.default_frame,
        default_assertion_status=context.default_assertion_status,
        structural_context=context.structural_context,
        evidence_refs=[item.evidence_id for item in evidence_list],
        field_evidence={
            path[len("case_context.") :]: refs
            for path, refs in sorted(field_evidence.items())
            if path.startswith("case_context.")
        },
        confidence=1.0,
    )
    derived_domain_views = empty_derived_domain_views(known_at=context.source_known_at)
    final_memberships = derive_memberships(
        final_events,
        final_entities,
        decision_time=context.decision_time,
        evidence_cutoff=context.evidence_cutoff,
    )
    final_defense_contexts = derive_defense_contexts(
        final_events,
        final_claims,
        final_propositions,
        evidence_cutoff=context.evidence_cutoff,
    )
    derived_fact_refs, derived_fact_records = derive_fact_refs(
        final_consents,
        final_authorizations,
        final_resources,
        final_memberships,
        final_edges,
        schema_version=DERIVED_FACT_SCHEMA_VERSION,
    )
    for membership in final_memberships:
        if not membership.provenance.get("review_required"):
            continue
        conflict_refs = list(
            membership.provenance.get("conflict_event_refs", [])
        )
        review_items.append(
            ReviewItem(
                review_id=_review_id(
                    "membership_status_conflict",
                    membership.membership_id,
                    canonical_hash(conflict_refs),
                ),
                review_reason="membership_status_conflict",
                subject_refs=[membership.membership_id],
                stage=ReviewStage.NORMALIZATION,
                severity=ReviewSeverity.ERROR,
                blocking_refs=conflict_refs,
                evidence_refs=membership.evidence_refs,
                candidate_values=[
                    conflict_refs,
                    membership.provenance.get("simultaneous_status_conflicts", []),
                ],
                status=ReviewStatus.OPEN,
                recompute_required=True,
                created_at=now,
            )
        )
        unknown_fields.append(
            UnknownField(
                path=f"membership.{membership.membership_id}.status",
                reason=UnknownReason.SOURCE_CONFLICT,
                evidence_refs=membership.evidence_refs,
                review_required=True,
            )
        )
    registry_digest = canonical_hash(
        load_contract_bundle().contract_registry.model_dump(mode="json")
    )
    evidence_content = [
        {
            "evidence_id": item.evidence_id,
            "source_id": item.source_id,
            "span_ids": sorted(item.span_ids),
            "span_sha256": item.span_sha256,
            "source_hash": item.source_hash,
            "observed_at": item.observed_at.isoformat() if item.observed_at else None,
            "known_at": item.known_at.isoformat(),
            "independence_group": item.independence_group,
        }
        for item in sorted(evidence_list, key=lambda evidence: evidence.evidence_id)
    ]
    review_by_id = {item.review_id: item for item in review_items}
    review_items = [review_by_id[key] for key in sorted(review_by_id)]
    unknown_by_key = {
        (item.path, str(item.reason)): item for item in unknown_fields
    }
    unknown_fields = [unknown_by_key[key] for key in sorted(unknown_by_key)]
    not_applicable_by_key = {
        (item.path, str(item.reason)): item for item in not_applicable_fields
    }
    not_applicable_fields = [
        not_applicable_by_key[key] for key in sorted(not_applicable_by_key)
    ]

    collection_objects: dict[str, Sequence[Any]] = {
        "entities": final_entities,
        "resources": final_resources,
        "permission_scopes": final_permission_scopes,
        "memberships": final_memberships,
        "propositions": final_propositions,
        "events": final_events,
        "outcomes": final_outcomes,
        "claims": final_claims,
        "consents": final_consents,
        "authorizations": final_authorizations,
        "conditions": final_conditions,
        "edges": final_edges,
    }
    resolved_coverage: dict[str, CollectionCoverageDecision] = {}
    for field_name in COLLECTION_COVERAGE_FIELDS:
        declared = None
        for draft_coverage in (
            pass1.collection_coverage,
            pass2.collection_coverage,
        ):
            candidate = getattr(draft_coverage, field_name)
            if candidate is not None:
                declared = candidate
                break
        items = collection_objects[field_name]
        if declared is None:
            if items:
                decision = CollectionCoverageDecision(
                    status=CollectionCoverageStatus.PRESENT
                )
            else:
                decision = CollectionCoverageDecision(
                    status=CollectionCoverageStatus.UNKNOWN,
                    reason="collection_not_declared",
                )
                unknown_fields.append(
                    UnknownField(
                        path=f"collection_coverage.{field_name}.status",
                        reason=UnknownReason.NOT_MENTIONED,
                        review_required=True,
                    )
                )
        else:
            decision = declared.model_copy(
                update={
                    "evidence_refs": [
                        evidence_ids.get(ref, ref)
                        for ref in declared.evidence_refs
                    ]
                }
            )
            conflict_reason: str | None = None
            if declared.status == CollectionCoverageStatus.PRESENT and not items:
                decision = decision.model_copy(
                    update={
                        "status": CollectionCoverageStatus.UNKNOWN,
                        "reason": "present_declared_but_empty",
                    }
                )
                conflict_reason = "present_declared_but_empty"
            elif declared.status == CollectionCoverageStatus.CONFIRMED_ABSENT and items:
                decision = decision.model_copy(
                    update={"status": CollectionCoverageStatus.PRESENT}
                )
                conflict_reason = "confirmed_absent_with_objects"
            elif declared.status == CollectionCoverageStatus.NOT_APPLICABLE and items:
                decision = decision.model_copy(
                    update={"status": CollectionCoverageStatus.PRESENT}
                )
                conflict_reason = "not_applicable_with_objects"
            elif declared.status == CollectionCoverageStatus.UNKNOWN and items:
                decision = decision.model_copy(
                    update={"status": CollectionCoverageStatus.PRESENT}
                )
                conflict_reason = "unknown_with_objects"
            if conflict_reason is not None:
                review_items.append(
                    ReviewItem(
                        review_id=_review_id(
                            "collection_coverage_conflict",
                            field_name,
                            conflict_reason,
                        ),
                        review_reason=f"collection_coverage_conflict:{conflict_reason}",
                        subject_refs=[f"collection:{field_name}"],
                        stage=ReviewStage.NORMALIZATION,
                        severity=ReviewSeverity.WARNING,
                        evidence_refs=list(decision.evidence_refs),
                        recompute_required=False,
                        created_at=now,
                    )
                )
            if decision.reason == "unspecified":
                review_items.append(
                    ReviewItem(
                        review_id=_review_id(
                            "collection_coverage_reason_missing",
                            field_name,
                        ),
                        review_reason="collection_coverage_reason_missing",
                        subject_refs=[f"collection:{field_name}"],
                        stage=ReviewStage.NORMALIZATION,
                        severity=ReviewSeverity.WARNING,
                        evidence_refs=list(decision.evidence_refs),
                        recompute_required=False,
                        created_at=now,
                    )
                )
        resolved_coverage[field_name] = decision
    collection_coverage = CollectionCoverageMap(**resolved_coverage)

    def object_content_hashes(items: list[Any], id_field: str) -> list[dict[str, str]]:
        return [
            {
                "object_id": getattr(item, id_field),
                "sha256": canonical_hash(item.model_dump(mode="json")),
            }
            for item in sorted(items, key=lambda value: getattr(value, id_field))
        ]

    object_content = {
        "documents": object_content_hashes(documents, "document_id"),
        "document_sets": object_content_hashes(document_sets, "document_set_id"),
        "semantic_segments": object_content_hashes(
            segmentation.segments, "segment_id"
        ),
        "segment_contexts": object_content_hashes(
            segmentation.contexts, "context_id"
        ),
        "discourse_relations": object_content_hashes(
            segmentation.discourse_relations, "relation_id"
        ),
        "utterances": object_content_hashes(
            segmentation.utterances, "utterance_id"
        ),
        "entities": object_content_hashes(final_entities, "entity_id"),
        "resources": object_content_hashes(final_resources, "resource_id"),
        "permission_scopes": object_content_hashes(
            final_permission_scopes, "permission_scope_id"
        ),
        "memberships": object_content_hashes(final_memberships, "membership_id"),
        "propositions": object_content_hashes(final_propositions, "proposition_id"),
        "events": object_content_hashes(final_events, "event_id"),
        "outcomes": object_content_hashes(final_outcomes, "outcome_id"),
        "claims": object_content_hashes(final_claims, "claim_id"),
        "consents": object_content_hashes(final_consents, "consent_id"),
        "authorizations": object_content_hashes(final_authorizations, "grant_id"),
        "conditions": object_content_hashes(final_conditions, "condition_id"),
        "edges": object_content_hashes(final_edges, "edge_id"),
        "defense_contexts": object_content_hashes(
            final_defense_contexts, "defense_context_id"
        ),
        "evidence": object_content_hashes(evidence_list, "evidence_id"),
        "derived_facts": [
            {"object_id": record.fact_id, "sha256": record.fingerprint}
            for record in sorted(
                derived_fact_records, key=lambda item: item.fact_id
            )
        ],
    }
    fact_graph_payload = {
        "schema_version": OBSERVATION_SCHEMA_VERSION,
        "case_id": context.case_id,
        "decision_request_id": context.decision_request_id,
        "decision_time": context.decision_time.isoformat(),
        "evidence_cutoff": context.evidence_cutoff.isoformat(),
        "source_known_at": context.source_known_at.isoformat(),
        "source_sha256": segmentation.source_sha256,
        "decision_context_fingerprint": canonical_hash(
            decision_context.model_dump(mode="json")
        ),
        "case_context_fingerprint": canonical_hash(
            case_context.model_dump(mode="json")
        ),
        "registry_digest": registry_digest,
        "segmentation_fingerprint": segmentation.segmentation_fingerprint,
        "semantic_segments": sorted(
            segment.segment_id for segment in segmentation.segments
        ),
        "segment_contexts": sorted(
            segment_context.context_id for segment_context in segmentation.contexts
        ),
        "discourse_relations": sorted(
            relation.relation_id for relation in segmentation.discourse_relations
        ),
        "utterances": sorted(
            utterance.utterance_id for utterance in segmentation.utterances
        ),
        "documents": sorted(document.document_id for document in documents),
        "document_sets": sorted(
            document_set.document_set_id for document_set in document_sets
        ),
        "entities": sorted(item.entity_id for item in final_entities),
        "resources": sorted(item.resource_id for item in final_resources),
        "permission_scopes": sorted(
            item.permission_scope_id for item in final_permission_scopes
        ),
        "memberships": sorted(
            membership.membership_id for membership in final_memberships
        ),
        "propositions": sorted(item.proposition_id for item in final_propositions),
        "events": [
            {"event_id": item.event_id, "event_fingerprint": item.event_fingerprint}
            for item in sorted(final_events, key=lambda value: value.event_id)
        ],
        "outcomes": sorted(item.outcome_id for item in final_outcomes),
        "claims": sorted(item.claim_id for item in final_claims),
        "consents": sorted(item.consent_id for item in final_consents),
        "authorizations": sorted(item.grant_id for item in final_authorizations),
        "conditions": sorted(item.condition_id for item in final_conditions),
        "edges": sorted(item.edge_id for item in final_edges),
        "collection_coverage": collection_coverage.model_dump(mode="json"),
        "defense_contexts": sorted(
            context.defense_context_id for context in final_defense_contexts
        ),
        "derived_facts": [
            {"fact_id": record.fact_id, "fingerprint": record.fingerprint}
            for record in sorted(
                derived_fact_records, key=lambda item: item.fact_id
            )
        ],
        "object_content": object_content,
        "evidence": evidence_content,
        "field_evidence": field_evidence,
        "unknown_fields": [item.model_dump(mode="json") for item in unknown_fields],
        "not_applicable_fields": [
            item.model_dump(mode="json") for item in not_applicable_fields
        ],
        "review_ids": [item.review_id for item in review_items],
        "term_registry_digest": _term_registry().registry_digest,
        "view_fingerprints": {
            view_id: getattr(derived_domain_views, view_id).projection_fingerprint
            for view_id in derived_domain_views.__class__.model_fields
        },
        "excluded_future_refs": sorted(excluded_future_refs),
    }
    fact_graph_fingerprint = canonical_hash(fact_graph_payload)
    snapshot_id = f"observation-{fact_graph_fingerprint[:24]}"
    snapshot = ObservationSnapshot(
        snapshot_id=snapshot_id,
        schema_version=OBSERVATION_SCHEMA_VERSION,
        case_id=context.case_id,
        decision_context=decision_context,
        case_context=case_context,
        segmentation_snapshot=segmentation,
        documents=documents,
        document_sets=document_sets,
        semantic_segments=segmentation.segments,
        segment_contexts=segmentation.contexts,
        discourse_relations=segmentation.discourse_relations,
        utterances=segmentation.utterances,
        entities=final_entities,
        resources=final_resources,
        permission_scopes=final_permission_scopes,
        memberships=final_memberships,
        propositions=final_propositions,
        events=final_events,
        outcomes=final_outcomes,
        claims=final_claims,
        consents=final_consents,
        authorizations=final_authorizations,
        conditions=final_conditions,
        edges=final_edges,
        collection_coverage=collection_coverage,
        defense_contexts=final_defense_contexts,
        derived_domain_views=derived_domain_views,
        derived_facts=derived_fact_refs,
        evidence_index=evidence_list,
        field_evidence=field_evidence,
        unknown_fields=unknown_fields,
        not_applicable_fields=not_applicable_fields,
        review_items=review_items,
        term_registry_digest=_term_registry().registry_digest,
        excluded_future_refs=sorted(set(excluded_future_refs)),
        versions={
            "contract": segmentation.schema_version or "6.0.0",
            "observation_schema": OBSERVATION_SCHEMA_VERSION,
            "segmentation": segmentation.segmentation_fingerprint,
        },
        fact_graph_fingerprint=fact_graph_fingerprint,
        provenance={
            "normalizer": "G1A-observation",
            "created_at": now.isoformat(),
            "resolution_ledger": {
                "entities": [
                    entity_resolution[slot] for slot in sorted(entity_resolution)
                ],
                "resources": [
                    resource_resolution[slot] for slot in sorted(resource_resolution)
                ],
            },
            "event_dedup_ledger": [
                {
                    "event_id": event_ids[slot],
                    **event_dedup[slot],
                }
                for slot in sorted(event_dedup)
            ],
            "derived_fact_records": derived_fact_records,
        },
    )
    if context.feature_semantics is not None:
        from .feature_semantics import apply_feature_semantics

        return apply_feature_semantics(
            snapshot,
            context.feature_semantics,
            now=now,
        )
    from .feature_semantics import apply_condition_runtime

    return apply_condition_runtime(snapshot, now=now)


def bind_domain_views(snapshot: ObservationSnapshot, views: Any) -> ObservationSnapshot:
    """Recompute the fact-graph fingerprint after the nine views are projected."""

    view_fingerprints = {
        view_id: getattr(views, view_id).projection_fingerprint
        for view_id in views.__class__.model_fields
    }
    observation_payload = snapshot.model_dump(
        mode="json",
        exclude={
            "snapshot_id",
            "fact_graph_fingerprint",
            "derived_domain_views",
            "provenance",
        },
    )
    observation_payload["review_items"] = [
        {
            **{
                key: value
                for key, value in review.items()
                if key not in {"created_at", "resolved_at"}
            },
            "transition_history": [
                {
                    key: value
                    for key, value in transition.items()
                    if key != "transitioned_at"
                }
                for transition in review.get("transition_history", ())
            ],
        }
        for review in observation_payload.get("review_items", ())
    ]
    fingerprint = canonical_hash(
        {
            "observation": observation_payload,
            "view_fingerprints": view_fingerprints,
        }
    )
    return snapshot.model_copy(
        update={
            "snapshot_id": f"observation-{fingerprint[:24]}",
            "fact_graph_fingerprint": fingerprint,
            "derived_domain_views": views,
        }
    )
