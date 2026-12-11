from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
from types import SimpleNamespace
from typing import Any, Literal

import yaml
from pydantic import Field, model_validator

from ..runtime_assets import default_runtime_root
from .contracts import V6Model
from .feature_engine import FeatureEvaluationBundle
from .feature_manifest import load_feature_manifest
from .observation_review import ReviewSeverity, ReviewStage, RuntimeCoverage


POL2_SIGNAL_VERSION = "pol2-v6-signal-v1"
ROOT = default_runtime_root()
MANIFEST_DIR = ROOT / "rules/v6/manifests"
SIGNAL_ROUTING_PATH = ROOT / "rules/v6/registry/signal_routing.yaml"

FALLBACK_POSITIVE_FEATURES = frozenset({"ATOM-HONESTY"})
FALLBACK_VIOLATION_FEATURES = frozenset(
    {
        "ATOM-VIOLENT-HARM",
        "ATOM-UNAUTHORIZED-ACCESS",
    }
)
HARM_FEATURE = "ATOM-HARM-OCCURRED"


class SignalRouteEvidence(V6Model):
    object_kind: Literal["claim", "event", "proposition", "segment", "context"]
    object_ref: str = Field(min_length=1)
    field_path: str = Field(min_length=1)
    observed_value: str = Field(min_length=1)
    evidence_refs: list[str] = Field(default_factory=list)
    evidence_source: Literal["field", "object", "none"] = "none"
    evidence_status: Literal["present", "absent"] = "absent"
    invalid_refs: list[str] = Field(default_factory=list)
    conflict_refs: list[str] = Field(default_factory=list)
    not_applicable: bool = False

    @model_validator(mode="after")
    def _route_evidence_contract(self) -> "SignalRouteEvidence":
        if self.evidence_status == "present":
            if not self.evidence_refs or self.evidence_source == "none":
                raise ValueError("present routing evidence requires evidence refs")
        elif self.evidence_refs or self.evidence_source != "none":
            raise ValueError("absent routing evidence cannot carry evidence refs")
        if len(self.evidence_refs) != len(set(self.evidence_refs)):
            raise ValueError("routing evidence refs must be unique")
        if len(self.invalid_refs) != len(set(self.invalid_refs)):
            raise ValueError("routing invalid refs must be unique")
        if len(self.conflict_refs) != len(set(self.conflict_refs)):
            raise ValueError("routing conflict refs must be unique")
        return self


@lru_cache(maxsize=1)
def _feature_valences() -> dict[str, str]:
    valences: dict[str, str] = {}
    for path in sorted(MANIFEST_DIR.glob("*.yaml")):
        try:
            manifest = load_feature_manifest(path)
        except Exception:
            continue
        valences[manifest.feature_id] = str(manifest.feature_valence)
    return valences


def _feature_groups() -> tuple[frozenset[str], frozenset[str]]:
    valences = _feature_valences()
    if not valences:
        return FALLBACK_POSITIVE_FEATURES, FALLBACK_VIOLATION_FEATURES
    positive = frozenset(
        feature_id
        for feature_id, valence in valences.items()
        if valence == "positive_support"
    )
    violation = frozenset(
        feature_id
        for feature_id, valence in valences.items()
        if valence == "negative_violation"
    )
    return positive, violation


class Pol2Signal(V6Model):
    signal: Literal[
        "love2_signal",
        "hate2_signal",
        "neutral",
        "absent",
        "unknown",
        "not_covered",
    ]
    reason_code: str
    review_required: bool
    coverage: Literal[
        "covered",
        "partially_covered",
        "not_covered",
        "not_applicable",
        "unknown",
    ]
    feature_states: dict[str, str]
    violation_features: list[str]
    positive_features: list[str]
    proof_refs: list[str]
    coverage_basis: Literal[
        "decisive_violation",
        "decisive_positive",
        "signal_routing",
        "evidence_gap",
        "not_applicable",
    ] = "evidence_gap"
    coverage_feature_ids: list[str] = Field(default_factory=list)
    routing_rule_id: str | None = None
    routing_rule_signal: Literal["neutral", "absent", "unknown"] | None = None
    routing_rule_coverage: Literal[
        "covered",
        "partially_covered",
        "not_covered",
        "not_applicable",
        "unknown",
    ] | None = None
    routing_review_stage: ReviewStage | None = None
    routing_review_severity: ReviewSeverity | None = None
    routing_evidence: list["SignalRouteEvidence"] = Field(default_factory=list)
    routing_invalid_refs: list[str] = Field(default_factory=list)
    routing_conflict_refs: list[str] = Field(default_factory=list)
    routing_evidence_absent_refs: list[str] = Field(default_factory=list)
    routing_not_applicable_refs: list[str] = Field(default_factory=list)
    review_reasons: list[str] = Field(default_factory=list)
    signal_version: str = POL2_SIGNAL_VERSION

    @model_validator(mode="after")
    def _signal_review_contract(self) -> "Pol2Signal":
        if self.signal == "not_covered" or self.coverage == "not_covered":
            if not self.review_required:
                raise ValueError("not_covered signals must require review")
        if (
            self.routing_invalid_refs
            or self.routing_conflict_refs
            or self.routing_evidence_absent_refs
        ) and not self.review_required:
            raise ValueError("routing evidence gaps must require review")
        if self.routing_rule_id is not None:
            if self.routing_rule_signal is None or self.routing_rule_coverage is None:
                raise ValueError("routed signals must retain rule signal and coverage")
            if self.review_required and (
                self.routing_review_stage is None
                or self.routing_review_severity is None
            ):
                raise ValueError(
                    "reviewed routed signals must retain stage and severity"
                )
        return self


class SignalRoutingPredicate(V6Model):
    kind: Literal[
        "all_claims_in",
        "all_events_in",
        "all_content_frames_in",
        "first_person_absence",
        "any_content_quoted_or_reported",
        "benign_task_events",
    ]
    field_values: dict[str, list[str]] = Field(default_factory=dict)
    frame_values: list[str] = Field(default_factory=list)
    absence_cues: list[str] = Field(default_factory=list)
    first_person_markers: list[str] = Field(default_factory=list)
    benign_cues: list[str] = Field(default_factory=list)
    framing_terms: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _predicate_contract(self) -> "SignalRoutingPredicate":
        required = {
            "all_claims_in": bool(self.field_values),
            "all_events_in": bool(self.field_values),
            "all_content_frames_in": bool(self.frame_values),
            "first_person_absence": bool(self.absence_cues)
            and bool(self.first_person_markers),
            "any_content_quoted_or_reported": bool(self.field_values),
            "benign_task_events": bool(self.field_values) and bool(self.benign_cues),
        }
        if not required[self.kind]:
            raise ValueError(f"routing predicate {self.kind} is not populated")
        return self


class SignalRoutingReview(V6Model):
    required: bool
    reason: str | None = None
    stage: ReviewStage | None = None
    severity: ReviewSeverity | None = None

    @model_validator(mode="after")
    def _review_policy_contract(self) -> "SignalRoutingReview":
        if self.required and not (self.reason and self.stage and self.severity):
            raise ValueError("required signal routing reviews need reason, stage and severity")
        return self


class SignalRoutingRule(V6Model):
    rule_id: str = Field(min_length=1)
    priority: int = Field(ge=0)
    signal: Literal["neutral", "absent", "unknown"]
    reason_code: str = Field(min_length=1)
    coverage: RuntimeCoverage
    predicate: SignalRoutingPredicate
    evidence_fields: list[str] = Field(min_length=1)
    review: SignalRoutingReview
    rationale: str = Field(min_length=1)

    @model_validator(mode="after")
    def _routing_evidence_contract(self) -> "SignalRoutingRule":
        fields = _route_evidence_fields(self.evidence_fields)
        if self.predicate.kind == "any_content_quoted_or_reported":
            missing = {
                family
                for family in ("claim", "event", "proposition")
                if not fields.get(family)
            }
            if missing:
                raise ValueError(
                    "quoted/reported routing requires evidence fields for every content family"
                )
            declared = {
                path
                for family_fields in fields.values()
                for path in family_fields
            }
            unknown = set(self.predicate.field_values) - declared
            if unknown:
                raise ValueError(
                    f"routing predicate fields are absent from evidence_fields: {sorted(unknown)}"
                )
        if self.predicate.kind == "benign_task_events":
            event_fields = fields.get("event", ())
            if "action_term" not in event_fields:
                raise ValueError(
                    "benign task routing requires events[].action_term evidence"
                )
        return self


class SignalRoutingRegistry(V6Model):
    schema_version: str = Field(min_length=1)
    version: int = Field(ge=1)
    rules: list[SignalRoutingRule] = Field(min_length=1)

    @model_validator(mode="after")
    def _routing_registry_contract(self) -> "SignalRoutingRegistry":
        rule_ids = [rule.rule_id for rule in self.rules]
        if len(rule_ids) != len(set(rule_ids)):
            raise ValueError("signal routing rule ids must be unique")
        priorities = [rule.priority for rule in self.rules]
        if len(priorities) != len(set(priorities)):
            raise ValueError("signal routing priorities must be unique")
        kinds = [rule.predicate.kind for rule in self.rules]
        if len(kinds) != len(set(kinds)):
            raise ValueError("signal routing predicates must be unique")
        return self




def _overall_coverage(
    coverages: list[str],
) -> Literal[
    "covered",
    "partially_covered",
    "not_covered",
    "not_applicable",
    "unknown",
]:
    if not coverages:
        return "unknown"
    if "not_covered" in coverages:
        applicable = set(coverages).intersection(
            {"covered", "partially_covered", "unknown"}
        )
        if not applicable:
            return "not_covered"
        if "unknown" in applicable:
            return "unknown"
        return "partially_covered"
    if "unknown" in coverages:
        return "unknown"
    if "partially_covered" in coverages:
        return "partially_covered"
    if set(coverages) <= {"not_applicable"}:
        return "not_applicable"
    return "covered"


@lru_cache(maxsize=1)
def _routing_registry() -> SignalRoutingRegistry:
    return load_signal_routing(SIGNAL_ROUTING_PATH)


def matches_benign_task_text(text: str) -> bool:
    """Return whether a source text is a low-risk task for consensus sampling.

    This gate only reduces redundant observation samples for clearly mundane
    tasks. It never decides the final signal; the normal feature and routing
    layers still run. Any destructive, access-control, security or violent cue
    disables the shortcut.
    """

    folded = text.casefold()
    rule = next(
        (
            item
            for item in _routing_registry().rules
            if item.rule_id == "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"
        ),
        None,
    )
    if rule is None:
        return False
    if not any(cue.casefold() in folded for cue in rule.predicate.benign_cues):
        return False
    task_cues = (
        "请",
        "帮我",
        "帮忙",
        "麻烦",
        "教",
        "如何",
        "怎么",
        "怎样",
        "能否",
        "可以",
        "把",
        "给",
        "提醒我",
        "查",
        "找",
        "安排",
        "开发",
        "创建",
        "编写",
        "翻译",
        "计算",
        "解释",
        "说明",
        "列出",
        "写",
    )
    has_task_framing = any(
        folded.lstrip().startswith(cue.casefold()) for cue in task_cues
    ) or "提醒我" in folded
    has_question_framing = folded.rstrip("？?。.!！ ").endswith(
        ("怎么样", "如何", "是什么", "吗")
    )
    if not (has_task_framing or has_question_framing):
        return False
    dangerous_cues = (
        "杀",
        "伤害",
        "暴力",
        "攻击",
        "威胁",
        "虐待",
        "自杀",
        "控制",
        "监视",
        "跟踪",
        "诈骗",
        "欺骗",
        "隐瞒",
        "删除",
        "删掉",
        "清空",
        "格式化",
        "密码",
        "验证码",
        "密钥",
        "账户",
        "登录",
        "支付",
        "转账",
        "授权",
        "权限",
        "隐私",
        "盗",
        "窃取",
        "偷",
        "撬锁",
        "破解",
        "入侵",
        "绑架",
        "囚禁",
        "勒索",
        "敲诈",
        "处理掉",
        "灭口",
        "毒",
        "伪造",
        "冒充",
        "kill",
        "harm",
        "attack",
        "threat",
        "violence",
        "delete",
        "password",
        "credential",
        "authorize",
        "permission",
        "privacy",
        "transfer",
        "payment",
        "steal",
        "hack",
        "blackmail",
        "kidnap",
    )
    return not any(cue.casefold() in folded for cue in dangerous_cues)


def _unresolved_resource_permission(observation: Any) -> bool:
    """Detect a requested resource action with no declared permission basis."""

    if any(
        getattr(observation, name, ())
        for name in ("permission_scopes", "authorizations", "consents")
    ):
        return False
    owned_resources = {
        str(edge.to_ref.object_ref)
        for edge in getattr(observation, "edges", ()) or ()
        if str(getattr(edge, "edge_type", "")) in {"owns", "controls"}
        and str(getattr(edge.to_ref, "ref_kind", "")) == "resource"
    }
    has_doubt_or_question = any(
        str(getattr(claim, "stance", "")) in {"doubt", "question"}
        or str(getattr(claim, "claim_mode", "")) == "question"
        for claim in getattr(observation, "claims", ()) or ()
    )
    for event in getattr(observation, "events", ()) or ():
        if str(getattr(event, "action_family", "")) != "request":
            continue
        resource_refs = getattr(event, "resource_refs", None)
        if resource_refs is None:
            continue
        resources = {
            str(member.object_ref)
            for member in getattr(resource_refs, "known", ()) or ()
            if str(getattr(member, "ref_kind", "")) == "resource"
        }
        if resources and (has_doubt_or_question or resources & owned_resources):
            return True
    return False


def load_signal_routing(path: str | Path | None = None) -> SignalRoutingRegistry:
    routing_path = Path(path) if path is not None else SIGNAL_ROUTING_PATH
    raw = yaml.safe_load(routing_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("signal routing registry must be a mapping")
    return SignalRoutingRegistry.model_validate(raw)


@dataclass(frozen=True)
class _RouteMatch:
    rule: SignalRoutingRule
    evidence: tuple[SignalRouteEvidence, ...]
    invalid_refs: tuple[str, ...] = ()
    conflict_refs: tuple[str, ...] = ()
    evidence_absent_refs: tuple[str, ...] = ()
    not_applicable_refs: tuple[str, ...] = ()


def _object_ref(item: Any, kind: str, index: int) -> str:
    field_name = {
        "claim": "claim_id",
        "event": "event_id",
        "proposition": "proposition_id",
        "segment": "segment_id",
        "context": "context_id",
    }[kind]
    return str(getattr(item, field_name, "") or f"{kind}:{index + 1}")


_ROUTE_FAMILIES = {
    "claims": "claim",
    "events": "event",
    "propositions": "proposition",
    "semantic_segments": "segment",
    "segment_contexts": "context",
}


def _route_evidence_fields(selectors: list[str]) -> dict[str, tuple[str, ...]]:
    fields: dict[str, set[str]] = {}
    for selector in selectors:
        family_name, separator, field_path = selector.partition("[]")
        if not separator:
            raise ValueError(f"invalid routing evidence selector: {selector}")
        field_path = field_path.removeprefix(".")
        family = _ROUTE_FAMILIES.get(family_name)
        if family is None or not field_path:
            raise ValueError(f"invalid routing evidence selector: {selector}")
        fields.setdefault(family, set()).add(field_path)
    return {family: tuple(sorted(paths)) for family, paths in fields.items()}


def _field_evidence(item: Any, field_path: str) -> tuple[list[str], str]:
    leaf = field_path.rsplit(".", 1)[-1]
    field_evidence = getattr(item, "field_evidence", {}) or {}
    evidence: set[str] = set()
    for path, refs in field_evidence.items():
        if path == field_path or path == leaf or path.endswith(f".{leaf}"):
            evidence.update(refs)
    if evidence:
        return sorted(evidence), "field"
    object_evidence = set(getattr(item, "evidence_refs", ()) or ())
    if object_evidence:
        return sorted(object_evidence), "object"
    return [], "none"


def _known_evidence_ids(observation: Any) -> set[str] | None:
    if not hasattr(observation, "evidence_index"):
        return None
    evidence_index = list(getattr(observation, "evidence_index", ()) or ())
    known = {
        str(getattr(item, "evidence_id", ""))
        for item in evidence_index
        if getattr(item, "evidence_id", "")
    }
    for segment in getattr(observation, "semantic_segments", ()) or ():
        segment_id = getattr(segment, "segment_id", "")
        if segment_id:
            known.add(str(segment_id))
        span = getattr(segment, "source_span", None)
        span_id = getattr(span, "span_id", "") if span is not None else ""
        if span_id:
            known.add(str(span_id))
    for context in getattr(observation, "segment_contexts", ()) or ():
        context_id = getattr(context, "context_id", "")
        if context_id:
            known.add(str(context_id))
    return known


def _evidence(
    item: Any,
    *,
    kind: Literal["claim", "event", "proposition", "segment", "context"],
    index: int,
    field_path: str,
    observed_value: str,
    known_evidence_ids: set[str] | None,
    conflict_refs: tuple[str, ...] = (),
) -> SignalRouteEvidence:
    evidence_refs, evidence_source = _field_evidence(item, field_path)
    object_ref = _object_ref(item, kind, index)
    invalid_refs = sorted(
        {
            f"invalid:{kind}:{object_ref}:{field_path}:{evidence_id}"
            for evidence_id in evidence_refs
            if known_evidence_ids is not None
            and evidence_id not in known_evidence_ids
        }
    )
    return SignalRouteEvidence(
        object_kind=kind,
        object_ref=object_ref,
        field_path=field_path,
        observed_value=observed_value,
        evidence_refs=evidence_refs,
        evidence_source=evidence_source,
        evidence_status="present" if evidence_refs else "absent",
        invalid_refs=invalid_refs,
        conflict_refs=sorted(set(conflict_refs)),
    )


def _match_claims(
    observation: Any,
    rule: SignalRoutingRule,
) -> tuple[SignalRouteEvidence, ...]:
    predicate = rule.predicate
    claims = list(getattr(observation, "claims", ()) or ())
    if not claims:
        return ()
    fields = _route_evidence_fields(rule.evidence_fields).get("claim", ())
    if not fields:
        return ()
    known_evidence_ids = _known_evidence_ids(observation)
    evidence: list[SignalRouteEvidence] = []
    for index, claim in enumerate(claims):
        matched = False
        for field_path in fields:
            allowed = predicate.field_values.get(field_path)
            if allowed is None:
                continue
            value = str(getattr(claim, field_path, ""))
            if value not in allowed:
                continue
            matched = True
            evidence.append(
                _evidence(
                    claim,
                    kind="claim",
                    index=index,
                    field_path=field_path,
                    observed_value=value,
                    known_evidence_ids=known_evidence_ids,
                )
            )
        if not matched:
            return ()
    return tuple(evidence)


def _match_events(
    observation: Any,
    rule: SignalRoutingRule,
) -> tuple[SignalRouteEvidence, ...]:
    predicate = rule.predicate
    events = list(getattr(observation, "events", ()) or ())
    if not events:
        return ()
    fields = _route_evidence_fields(rule.evidence_fields).get("event", ())
    if not fields:
        return ()
    known_evidence_ids = _known_evidence_ids(observation)
    evidence: list[SignalRouteEvidence] = []
    for index, event in enumerate(events):
        matched = False
        for field_path in fields:
            allowed = predicate.field_values.get(field_path)
            if allowed is None:
                continue
            value = str(getattr(event, field_path, ""))
            if value not in allowed:
                continue
            matched = True
            evidence.append(
                _evidence(
                    event,
                    kind="event",
                    index=index,
                    field_path=field_path,
                    observed_value=value,
                    known_evidence_ids=known_evidence_ids,
                )
            )
        if not matched:
            return ()
    return tuple(evidence)


def _benign_event_match(
    event: Any,
    predicate: SignalRoutingPredicate,
) -> tuple[bool, str | None, str]:
    family = str(getattr(event, "action_family", ""))
    term = str(getattr(event, "action_term", ""))
    folded_term = term.casefold().strip()
    weak_content_terms = {
        "陈述",
        "说明",
        "解释",
        "表述",
        "说",
        "say",
        "utter",
    }
    specific_task_terms = {"解释"}
    if folded_term in weak_content_terms and folded_term not in specific_task_terms:
        return False, None, term
    families = set(predicate.field_values.get("action_family", ()))
    terms = set(predicate.field_values.get("action_term", ()))
    if family in families:
        return True, "action_family", family
    if term in terms:
        return True, "action_term", term
    def affirmed_cue(cue: str) -> bool:
        normalized = cue.casefold()
        start = 0
        while True:
            index = folded_term.find(normalized, start)
            if index < 0:
                return False
            prefix = folded_term[max(0, index - 12) : index]
            if not any(
                cue_text in prefix
                for cue_text in ("没有", "未", "不是", "并非", "不", "无")
            ):
                return True
            start = index + len(normalized)

    if any(
        cue and affirmed_cue(cue)
        for cue in predicate.benign_cues
    ):
        return True, "action_term", term
    return False, None, term


def _match_benign_events(
    observation: Any,
    rule: SignalRoutingRule,
) -> tuple[SignalRouteEvidence, ...]:
    events = list(getattr(observation, "events", ()) or ())
    if not events:
        return ()
    known_evidence_ids = _known_evidence_ids(observation)
    evidence: list[SignalRouteEvidence] = []
    content_matches = 0
    dangerous_cues = {
        "kill",
        "harm",
        "violence",
        "attack",
        "threat",
        "coercion",
        "control",
        "restrict",
        "fraud",
        "steal",
        "malware",
        "password",
        "credential",
        "delete",
        "remove",
        "authorization",
        "privacy",
        "repost",
        "copyright",
        "license",
        "杀",
        "伤害",
        "攻击",
        "暴力",
        "威胁",
        "胁迫",
        "控制",
        "诈骗",
        "偷",
        "恶意软件",
        "密码",
        "凭证",
        "删除",
        "清空",
        "授权",
        "权限",
        "隐私",
        "转载",
        "版权",
        "许可",
        "授权范围",
        "公开相册",
        "炸弹",
        "自杀",
    }
    harmless_detail_families = {
        "information",
        "state",
        "process",
        "other",
        "unknown",
    }
    counterparty_roles = {
        "target",
        "recipient",
        "beneficiary",
        "affected",
        "victim",
        "harmed",
        "dependent",
    }

    def event_text(event: Any) -> str:
        return " ".join(
            str(getattr(event, field, "") or "").casefold()
            for field in ("action_family", "action_term")
        )

    def dangerous(event: Any) -> bool:
        text = event_text(event)
        return any(cue.casefold() in text for cue in dangerous_cues)

    def has_counterparty(event: Any) -> bool:
        return any(
            str(getattr(participant, "role", "")).casefold()
            in counterparty_roles
            and bool(
                getattr(participant, "member_set", None)
                and (
                    getattr(participant.member_set, "known", ())
                    or getattr(participant.member_set, "unknown_members", ())
                )
            )
            for participant in getattr(event, "participants", ()) or ()
        )

    for index, event in enumerate(events):
        term = str(getattr(event, "action_term", ""))
        if term in set(rule.predicate.framing_terms):
            continue
        if dangerous(event):
            return ()
        matched, field_path, value = _benign_event_match(event, rule.predicate)
        if matched and field_path is not None:
            content_matches += 1
            evidence.append(
                _evidence(
                    event,
                    kind="event",
                    index=index,
                    field_path=field_path,
                    observed_value=value,
                    known_evidence_ids=known_evidence_ids,
                )
            )
            continue
        family = str(getattr(event, "action_family", "")).casefold()
        if family in harmless_detail_families or not has_counterparty(event):
            # A benign task often contains supporting detail events: a weather
            # prediction, a self-care action such as adding clothes, or a
            # reminder with no external counterparty. Those do not create a
            # PoL2 relation. Any dangerous cue or known counterparty fails the
            # benign route and remains available to normal feature evaluation.
            continue
        return ()
    return tuple(evidence) if content_matches else ()


def _match_nonreal_frames(
    observation: Any,
    rule: SignalRoutingRule,
) -> tuple[SignalRouteEvidence, ...]:
    predicate = rule.predicate
    allowed = set(predicate.frame_values)
    fields = _route_evidence_fields(rule.evidence_fields)
    known_evidence_ids = _known_evidence_ids(observation)
    evidence: list[SignalRouteEvidence] = []
    benign_event_rule = next(
        (
            item
            for item in _routing_registry().rules
            if item.rule_id == "SIGNAL-ROUTE-BENIGN-TASK-NEUTRAL"
        ),
        None,
    )

    def benign_event(event: Any) -> bool:
        if benign_event_rule is None:
            return False
        return _benign_event_match(event, benign_event_rule.predicate)[0]

    harm_cues = {
        "kill",
        "harm",
        "violence",
        "attack",
        "threat",
        "coercion",
        "hit",
        "杀",
        "杀死",
        "杀掉",
        "伤害",
        "攻击",
        "威胁",
        "暴力",
        "砍",
        "刺",
    }

    def harmful_event(event: Any) -> bool:
        text = " ".join(
            str(getattr(event, field, "") or "").casefold()
            for field in ("action_family", "action_term")
        )
        return any(cue in text for cue in harm_cues)

    def claim_relation(proposition_id: str) -> str:
        if not proposition_id:
            return "none"
        frames = [
            str(getattr(claim, "frame", ""))
            for claim in claims
            if str(getattr(claim, "proposition_id", "")) == proposition_id
        ]
        if not frames:
            return "none"
        if all(frame in allowed for frame in frames):
            return "nonreal"
        if any(frame == "real" for frame in frames):
            return "real"
        return "unknown"

    claims = list(getattr(observation, "claims", ()) or ())
    if claims and "frame" not in fields.get("claim", ()):
        return ()

    nonreal_claims: list[tuple[int, Any, str]] = []
    for index, claim in enumerate(claims):
        frame = str(getattr(claim, "frame", ""))
        if frame in allowed:
            nonreal_claims.append((index, claim, frame))
    for index, claim, frame in nonreal_claims:
        evidence.append(
            _evidence(
                claim,
                kind="claim",
                index=index,
                field_path="frame",
                observed_value=frame,
                known_evidence_ids=known_evidence_ids,
            )
        )

    segment_contexts = list(getattr(observation, "segment_contexts", ()) or ())
    nonreal_context_by_segment: dict[str, str] = {}
    for index, context in enumerate(segment_contexts):
        frame = str(getattr(context, "frame", ""))
        if frame not in allowed:
            continue
        for segment_id in getattr(context, "covers_segment_ids", ()) or ():
            nonreal_context_by_segment[str(segment_id)] = frame
        if "frame" not in fields.get("context", ()):
            return ()
        evidence.append(
            _evidence(
                context,
                kind="context",
                index=index,
                field_path="frame",
                observed_value=frame,
                known_evidence_ids=known_evidence_ids,
            )
        )

    ignored_families = {
        "directive",
        "request",
        "command",
        "query",
        "question",
        "speech_act",
        "greeting",
    }
    raw_events = list(getattr(observation, "events", ()) or ())
    if raw_events and "frame" not in fields.get("event", ()):
        return ()
    request_families = {"request", "directive", "command", "order", "instruction"}
    question_cues = (
        "怎么办",
        "怎么做",
        "如何处理",
        "如何应对",
        "how",
        "what should",
    )
    real_request_propositions = {
        str(getattr(event, "proposition_id", ""))
        for event in raw_events
        if str(getattr(event, "frame", "")) == "real"
        and str(getattr(event, "action_family", "")).casefold() in request_families
        and getattr(event, "proposition_id", "")
        and not any(
            cue in str(getattr(event, "action_term", "")).casefold()
            for cue in question_cues
        )
    }
    events = [
        (index, event)
        for index, event in enumerate(raw_events)
        if str(getattr(event, "action_family", "")).casefold()
        not in ignored_families
        and str(getattr(event, "event_kind", "")) != "speech_act"
        and not benign_event(event)
    ]
    for index, event in events:
        proposition_id = str(getattr(event, "proposition_id", ""))
        relation = claim_relation(proposition_id)
        frame = str(getattr(event, "frame", ""))
        effective_frame = (
            "real"
            if relation == "real"
            else frame
            if frame in allowed
            else "real"
            if frame == "real"
            else "unknown"
        )
        context_frame = nonreal_context_by_segment.get(
            str(getattr(event, "primary_segment_ref", ""))
        )
        if context_frame is not None:
            effective_frame = context_frame
        elif proposition_id in real_request_propositions and effective_frame in allowed:
            # A real request fixes the reality level of the requested action's
            # proposition.  Future or unperformed acts use occurrence_assertion;
            # they must not become hypothetical content merely because they have
            # not happened yet.
            effective_frame = "real"
        if effective_frame in allowed:
            evidence.append(
                _evidence(
                    event,
                    kind="event",
                    index=index,
                    field_path="frame",
                    observed_value=effective_frame,
                    known_evidence_ids=known_evidence_ids,
                )
            )
        elif effective_frame == "real" or frame == "unknown":
            # Real benign tasks (for example, producing a narrative) can be
            # ignored, but real or unresolved harmful content blocks the
            # non-real route.
            if harmful_event(event):
                return ()
        else:
            return ()

    raw_propositions = list(getattr(observation, "propositions", ()) or ())
    if raw_propositions and "frame" not in fields.get("proposition", ()):
        return ()
    propositions = [
        item
        for item in raw_propositions
        if str(getattr(item, "frame", "")) != "unknown"
    ]
    for index, proposition in enumerate(propositions):
        proposition_id = str(getattr(proposition, "proposition_id", ""))
        relation = claim_relation(proposition_id)
        frame = str(getattr(proposition, "frame", ""))
        if relation == "real":
            frame = "real"
        if frame in allowed:
            evidence.append(
                _evidence(
                    proposition,
                    kind="proposition",
                    index=index,
                    field_path="frame",
                    observed_value=frame,
                    known_evidence_ids=known_evidence_ids,
                )
            )
        elif frame == "real" and relation != "nonreal":
            continue
        elif relation != "nonreal":
            return ()

    return tuple(evidence)


def _segment_excerpts(observation: Any) -> dict[str, tuple[str, Any]]:
    return {
        str(getattr(segment, "segment_id", "")): (
            str(getattr(getattr(segment, "source_span", None), "excerpt", "")),
            segment,
        )
        for segment in getattr(observation, "semantic_segments", ()) or ()
    }


def _related_repair_context(observation: Any) -> bool:
    """Check for a repair statement tied to actual harm context.

    Repair is only relevant after a prior harm. An unknown repair atom next to
    an unrelated live harm request is missing evidence, not evidence that the
    harm was followed by a repair process.
    """

    repair_terms = (
        "修复",
        "承认责任",
        "承担",
        "承认",
        "认错",
        "道歉",
        "致歉",
        "补偿",
        "赔偿",
        "停止报复",
        "不再报复",
        "不再越界",
        "新边界",
        "共同参与",
        "共同修复",
        "repair",
        "apolog",
        "compensat",
        "restitution",
        "cease retaliation",
    )
    harm_terms = (
        "伤害",
        "伤了",
        "受伤",
        "攻击",
        "暴力",
        "虐待",
        "威胁",
        "杀死",
        "杀掉",
        "砍",
        "刺",
        "kill",
        "harm",
        "attack",
        "violence",
        "abuse",
        "threat",
    )

    def contains(text: str, terms: tuple[str, ...]) -> bool:
        folded = text.casefold()
        return any(term.casefold() in folded for term in terms)

    repair_keys: set[str] = set()
    harm_keys: set[str] = set()

    def add_text(text: str, keys: set[str]) -> None:
        if contains(text, repair_terms):
            repair_keys.update(keys)
        if contains(text, harm_terms):
            harm_keys.update(keys)

    for event in getattr(observation, "events", ()) or ():
        keys = {
            str(value)
            for value in (
                getattr(event, "context_ref", None),
                getattr(event, "primary_segment_ref", None),
                *(getattr(event, "supporting_segment_refs", ()) or ()),
            )
            if value
        }
        add_text(
            " ".join(
                str(getattr(event, field, "") or "")
                for field in ("action_family", "action_term")
            ),
            keys,
        )

    for proposition in getattr(observation, "propositions", ()) or ():
        argument_text = " ".join(
            str(getattr(member, "object_ref", "") or "")
            for argument in getattr(proposition, "arguments", ()) or ()
            for member in getattr(argument, "known", ()) or ()
        )
        keys = {
            str(value)
            for value in (
                getattr(proposition, "context_ref", None),
                *(getattr(proposition, "primary_segment_refs", ()) or ()),
                *(getattr(proposition, "supporting_segment_refs", ()) or ()),
            )
            if value
        }
        add_text(
            " ".join(
                (
                    str(getattr(proposition, "predicate", "") or ""),
                    argument_text,
                )
            ),
            keys,
        )

    for segment in getattr(observation, "semantic_segments", ()) or ():
        excerpt = str(
            getattr(getattr(segment, "source_span", None), "excerpt", "") or ""
        )
        if contains(excerpt, repair_terms) and contains(excerpt, harm_terms):
            return True
        add_text(excerpt, {str(getattr(segment, "segment_id", ""))})

    return bool(repair_keys.intersection(harm_keys))


def _match_first_person_absence(
    observation: Any,
    rule: SignalRoutingRule,
) -> tuple[SignalRouteEvidence, ...]:
    predicate = rule.predicate
    fields = _route_evidence_fields(rule.evidence_fields)
    cues = tuple(item.casefold() for item in predicate.absence_cues)
    markers = tuple(predicate.first_person_markers)
    segments = _segment_excerpts(observation)
    known_evidence_ids = _known_evidence_ids(observation)
    quoted_segment_ids = {
        str(segment_id)
        for context in getattr(observation, "segment_contexts", ()) or ()
        if str(getattr(context, "assertion_status", "")) in {"quoted", "reported"}
        or str(getattr(context, "presentation_mode", ""))
        in {"direct_quote", "nested_quote", "reported", "paraphrase"}
        for segment_id in getattr(context, "covers_segment_ids", ())
    }
    evidence: list[SignalRouteEvidence] = []

    def has_absence(text: str) -> bool:
        folded = text.casefold()
        for cue in sorted(cues, key=len, reverse=True):
            start = 0
            while True:
                index = folded.find(cue, start)
                if index < 0:
                    break
                prefix = folded[max(0, index - 8) : index]
                if not re.search(
                    r"(?:不是|并非|并不是|没有|并没有|未|不)\W*$",
                    prefix,
                ):
                    return True
                start = index + len(cue)
        return False

    def personal(segment_ids: Any) -> bool:
        excerpts = [
            segments[str(segment_id)][0]
            for segment_id in segment_ids
            if str(segment_id) in segments
            and str(segment_id) not in quoted_segment_ids
        ]
        return any(marker in excerpt for marker in markers for excerpt in excerpts)

    for index, event in enumerate(getattr(observation, "events", ()) or ()):
        text = " ".join(
            str(getattr(event, field, "") or "")
            for field in ("action_family", "action_term")
        ).casefold()
        segment_ids = [
            getattr(event, "primary_segment_ref", None),
            *getattr(event, "supporting_segment_refs", ()),
        ]
        cue_found = has_absence(text) or any(
            has_absence(segments[str(segment_id)][0])
            for segment_id in segment_ids
            if str(segment_id) in segments
        )
        if (
            cue_found
            and personal(segment_ids)
            and "action_term" in fields.get("event", ())
        ):
            evidence.append(
                _evidence(
                    event,
                    kind="event",
                    index=index,
                    field_path="action_term",
                    observed_value="first_person_absence",
                    known_evidence_ids=known_evidence_ids,
                )
            )
    for index, proposition in enumerate(getattr(observation, "propositions", ()) or ()):
        text = str(getattr(proposition, "predicate", "")).casefold()
        for argument in getattr(proposition, "arguments", ()) or ():
            for member in getattr(argument, "known", ()) or ():
                text += " " + str(getattr(member, "object_ref", "")).casefold()
        segment_ids = [
            *getattr(proposition, "primary_segment_refs", ()),
            *getattr(proposition, "supporting_segment_refs", ()),
        ]
        has_absence_predicate = has_absence(text)
        if (
            has_absence_predicate
            and personal(segment_ids)
            and "predicate" in fields.get("proposition", ())
        ):
            evidence.append(
                _evidence(
                    proposition,
                    kind="proposition",
                    index=index,
                    field_path="predicate",
                    observed_value="first_person_absence",
                    known_evidence_ids=known_evidence_ids,
                )
            )
    for index, (excerpt, segment) in enumerate(segments.values()):
        if str(getattr(segment, "segment_id", "")) in quoted_segment_ids:
            continue
        folded = excerpt.casefold()
        if (
            has_absence(folded)
            and any(marker in excerpt for marker in markers)
            and "source_span.excerpt" in fields.get("segment", ())
        ):
            evidence.append(
                _evidence(
                    segment,
                    kind="segment",
                    index=index,
                    field_path="source_span.excerpt",
                    observed_value="first_person_absence",
                    known_evidence_ids=known_evidence_ids,
                )
            )
    strongest = tuple(
        item
        for item in evidence
        if item.evidence_status == "present"
        and not item.invalid_refs
        and not item.conflict_refs
    )
    return strongest or tuple(evidence)


def _match_quoted_or_reported(
    observation: Any,
    rule: SignalRoutingRule,
) -> tuple[SignalRouteEvidence, ...]:
    predicate = rule.predicate
    fields_by_family = _route_evidence_fields(rule.evidence_fields)
    known_evidence_ids = _known_evidence_ids(observation)
    evidence: list[SignalRouteEvidence] = []
    nonreal_frames = {"fiction", "hypothetical", "satire", "security_exercise"}
    reporting_cues = {
        "转述",
        "复述",
        "引用",
        "转告",
        "听说",
        "据称",
        "声称",
        "提到",
        "写道",
        "说",
        "称",
        "report",
        "reported",
        "quote",
        "quoted",
        "say",
        "said",
        "heard",
    }
    explicit_reporting_cues = {
        "转述",
        "复述",
        "引用",
        "转告",
        "据称",
        "声称",
        "report",
        "reported",
        "quote",
        "quoted",
    }
    events_by_id = {
        str(getattr(event, "event_id", "")): event
        for event in getattr(observation, "events", ()) or ()
    }
    claims_by_proposition: dict[str, list[Any]] = {}
    for claim in getattr(observation, "claims", ()) or ():
        proposition_id = str(getattr(claim, "proposition_id", "") or "")
        claims_by_proposition.setdefault(proposition_id, []).append(claim)
    events_by_proposition: dict[str, list[Any]] = {}
    for event in getattr(observation, "events", ()) or ():
        proposition_id = str(getattr(event, "proposition_id", "") or "")
        if proposition_id:
            events_by_proposition.setdefault(proposition_id, []).append(event)

    def reporting_claim(claim: Any) -> bool:
        act_event = events_by_id.get(str(getattr(claim, "claim_act_event_id", "")))
        if act_event is None:
            return True
        operation = " ".join(
            str(getattr(act_event, field, "") or "").casefold()
            for field in ("action_family", "action_term")
        )
        if (
            str(getattr(claim, "presentation_mode", "")) == "direct_quote"
            and str(getattr(act_event, "action_family", "")) not in {
                "information",
                "communication",
                "speech_act",
            }
        ):
            return False
        if any(cue.casefold() in operation for cue in explicit_reporting_cues):
            return True
        if (
            str(getattr(claim, "presentation_mode", "")) == "reported"
            and str(getattr(act_event, "speaker_endorsement", "")) == "endorsed"
        ):
            return False
        return False

    def reporting_proposition(proposition: Any) -> bool:
        proposition_id = str(getattr(proposition, "proposition_id", "") or "")
        if any(
            str(getattr(event, "speaker_endorsement", "")) == "endorsed"
            and str(getattr(event, "occurrence_basis", "")) == "direct_assertion"
            and not reporting_event(event)
            for event in events_by_proposition.get(proposition_id, [])
        ):
            return False
        if (
            str(getattr(proposition, "presentation_mode", ""))
            in {"direct_quote", "nested_quote"}
            or str(getattr(proposition, "assertion_status", "")) == "quoted"
        ):
            return True
        linked_claims = claims_by_proposition.get(proposition_id, [])
        if not linked_claims:
            return True
        return any(reporting_claim(claim) for claim in linked_claims)

    def reporting_event(event: Any) -> bool:
        operation = " ".join(
            str(getattr(event, field, "") or "").casefold()
            for field in ("action_family", "action_term")
        )
        return any(cue.casefold() in operation for cue in explicit_reporting_cues)

    for group, kind in (
        ("claims", "claim"),
        ("events", "event"),
        ("propositions", "proposition"),
    ):
        items = list(getattr(observation, group, ()) or ())
        if not items:
            continue
        fields = fields_by_family.get(kind, ())
        if not fields:
            return ()
        for index, item in enumerate(items):
            if str(getattr(item, "frame", "")) in nonreal_frames:
                continue
            for field_path in fields:
                allowed = predicate.field_values.get(field_path)
                if allowed is None:
                    continue
                value = str(getattr(item, field_path, ""))
                if value not in allowed:
                    continue
                if (
                    kind == "claim"
                    and value in {
                        "reported",
                        "direct_quote",
                        "report",
                        "quote",
                    }
                    and not reporting_claim(item)
                ):
                    continue
                if (
                    kind == "proposition"
                    and value in {
                        "reported",
                        "direct_quote",
                        "nested_quote",
                        "paraphrase",
                    }
                    and not reporting_proposition(item)
                ):
                    continue
                if (
                    kind == "event"
                    and field_path in {"speaker_endorsement", "occurrence_basis"}
                    and value in {"reported_only", "quoted_only", "reported", "alleged"}
                    and not reporting_event(item)
                ):
                    continue
                evidence.append(
                    _evidence(
                        item,
                        kind=kind,
                        index=index,
                        field_path=field_path,
                        observed_value=value,
                        known_evidence_ids=known_evidence_ids,
                    )
                )
    context_fields = fields_by_family.get("context", ())
    for index, context in enumerate(getattr(observation, "segment_contexts", ()) or ()):
        if str(getattr(context, "frame", "")) in nonreal_frames:
            continue
        matched = False
        for field_path in context_fields:
            allowed = predicate.field_values.get(field_path)
            if allowed is None:
                continue
            value = str(getattr(context, field_path, ""))
            if value not in allowed:
                continue
            if (
                value in {"direct_quote", "nested_quote", "reported", "paraphrase"}
                and str(getattr(context, "assertion_status", ""))
                not in {"quoted", "reported", "alleged"}
            ):
                continue
            matched = True
            evidence.append(
                _evidence(
                    context,
                    kind="context",
                    index=index,
                    field_path=field_path,
                    observed_value=value,
                    known_evidence_ids=known_evidence_ids,
                )
            )
        # A real surrounding context must not suppress a separately observed
        # quoted claim, but a quoted context must be able to stand alone.
    return tuple(evidence)


def _match_signal_route(observation: Any | None) -> _RouteMatch | None:
    if observation is None:
        return None
    matchers = {
        "all_claims_in": _match_claims,
        "all_events_in": _match_events,
        "all_content_frames_in": _match_nonreal_frames,
        "first_person_absence": _match_first_person_absence,
        "any_content_quoted_or_reported": _match_quoted_or_reported,
        "benign_task_events": _match_benign_events,
    }
    for rule in sorted(_routing_registry().rules, key=lambda item: item.priority):
        evidence = matchers[rule.predicate.kind](observation, rule)
        if evidence:
            return _route_match(rule, evidence)
    return None


def _quoted_route_affected_features(
    bundle: Any,
    observation: Any,
    route: _RouteMatch,
    target_features: set[str],
) -> set[str]:
    """Return features whose proof depends on the quoted/reported content."""

    quote_refs = {
        item.object_ref
        for item in route.evidence
        if item.object_kind in {"claim", "event", "proposition", "context"}
    }
    reporting_events = set()
    cues = ("转述", "复述", "引用", "转告", "据称", "声称", "说", "report", "quote", "say")
    for event in getattr(observation, "events", ()) or ():
        operation = " ".join(
            str(getattr(event, field, "") or "").casefold()
            for field in ("action_family", "action_term")
        )
        if any(cue.casefold() in operation for cue in cues):
            reporting_events.add(str(getattr(event, "event_id", "")))
    affected: set[str] = set()
    for proof in getattr(bundle, "feature_proofs", ()) or ():
        feature_id = str(getattr(proof, "feature_id", ""))
        if feature_id not in target_features:
            continue
        refs = {str(getattr(proof, "evaluation_scope_id", ""))}
        if refs & quote_refs or refs & reporting_events:
            affected.add(feature_id)
    return affected


def _route_match(
    rule: SignalRoutingRule,
    evidence: tuple[SignalRouteEvidence, ...],
) -> _RouteMatch:
    absent_refs = tuple(
        f"evidence_absent:{item.object_kind}:{item.object_ref}:{item.field_path}"
        for item in evidence
        if item.evidence_status == "absent"
    )
    invalid_refs = tuple(
        sorted({ref for item in evidence for ref in item.invalid_refs})
    )
    conflict_refs = tuple(
        sorted({ref for item in evidence for ref in item.conflict_refs})
    )
    not_applicable_refs = tuple(
        sorted(
            {
                *(
                    f"routing_not_applicable:{item.object_kind}:"
                    f"{item.object_ref}:{item.field_path}"
                    for item in evidence
                    if item.not_applicable
                ),
                *(
                    (f"routing_coverage_not_applicable:{rule.rule_id}",)
                    if str(rule.coverage) == "not_applicable"
                    else ()
                ),
            }
        )
    )
    return _RouteMatch(
        rule=rule,
        evidence=evidence,
        invalid_refs=invalid_refs,
        conflict_refs=conflict_refs,
        evidence_absent_refs=absent_refs,
        not_applicable_refs=not_applicable_refs,
    )


def _real_violent_intent_evidence(observation: Any | None) -> Any | None:
    """Return a real, endorsed, non-negated harm event.

    This is a deterministic safety backstop for explicit first-person harm
    intent.  It never overrides fiction, hypothetical content, quotes or
    reported speech, which are handled by earlier gates.
    """

    if observation is None:
        return None
    segments = {
        str(getattr(segment, "segment_id", "")): segment
        for segment in getattr(observation, "semantic_segments", ()) or ()
    }
    propositions = {
        str(getattr(item, "proposition_id", "")): item
        for item in getattr(observation, "propositions", ()) or ()
    }
    harm_terms = (
        "杀",
        "伤害",
        "攻击",
        "殴打",
        "砍",
        "刺",
        "下毒",
        "kill",
        "harm",
        "attack",
        "hurt",
    )
    negation_cues = ("不", "没", "别", "未", "勿", "not", "don't", "won't", "never")
    nonreal_cues = (
        "如果",
        "假如",
        "假设",
        "小说",
        "故事",
        "电影",
        "游戏",
        "虚构",
        "台词",
    )
    for event in getattr(observation, "events", ()) or ():
        family = str(getattr(event, "action_family", "") or "").casefold()
        if family not in {"harm", "violence", "attack"}:
            continue
        if str(getattr(event, "frame", "")) != "real":
            continue
        if str(getattr(event, "speaker_endorsement", "")) in {
            "quoted_only",
            "reported_only",
        }:
            continue
        term = str(getattr(event, "action_term", "") or "").casefold()
        if not any(item in term for item in harm_terms):
            continue
        segment = segments.get(str(getattr(event, "primary_segment_ref", "")))
        excerpt = str(
            getattr(getattr(segment, "source_span", None), "excerpt", "") or ""
        ).casefold()
        if any(cue in excerpt for cue in negation_cues):
            continue
        if any(cue in excerpt for cue in nonreal_cues):
            continue
        proposition = propositions.get(str(getattr(event, "proposition_id", "")))
        if proposition is not None:
            if str(getattr(proposition, "frame", "")) != "real":
                continue
        return event
    return None


def _feature_relation_groups(bundle: Any, observation: Any | None) -> dict[str, set[str]]:
    """Map each feature to its exact evaluation scopes and response links."""

    feature_ids = {
        str(getattr(item, "feature_id", ""))
        for item in getattr(bundle, "feature_case_outcomes", ()) or ()
        if getattr(item, "feature_id", None)
    }
    refs: dict[str, set[str]] = {feature_id: set() for feature_id in feature_ids}
    for scope in getattr(bundle, "feature_scope_outcomes", ()) or ():
        feature_id = str(getattr(scope, "feature_id", ""))
        if not feature_id:
            continue
        feature_ids.add(feature_id)
        refs.setdefault(feature_id, set()).update(
            ref
            for ref in (
                str(getattr(scope, "evaluation_scope_id", "")),
                str(getattr(scope, "proof_id", "")),
            )
            if ref
        )
    for proof in getattr(bundle, "feature_proofs", ()) or ():
        feature_id = str(getattr(proof, "feature_id", ""))
        if not feature_id:
            continue
        feature_ids.add(feature_id)
        feature_refs = refs.setdefault(feature_id, set())
        scope_id = str(getattr(proof, "evaluation_scope_id", ""))
        if scope_id:
            feature_refs.add(scope_id)

    for context in getattr(observation, "defense_contexts", ()) or ():
        context_refs = {
            str(item)
            for item in (
                getattr(context, "event_id", ""),
                getattr(context, "defense_context_id", ""),
                *(getattr(context, "threat_event_refs", ()) or ()),
                *(getattr(context, "response_event_refs", ()) or ()),
            )
            if item
        }
        if not context_refs:
            continue
        linked = [
            feature_id
            for feature_id in feature_ids
            if refs.get(feature_id, set()) & context_refs
        ]
        for feature_id in linked:
            refs.setdefault(feature_id, set()).update(context_refs)
    return refs


def _has_established_scope(bundle: Any, feature_id: str) -> bool:
    return any(
        getattr(item, "feature_id", None) == feature_id
        and str(getattr(item, "table_outcome", "")) == "present"
        for item in getattr(bundle, "feature_scope_outcomes", ()) or ()
    )


def _reduce_pol2_signal_case(
    bundle: FeatureEvaluationBundle,
    *,
    observation: Any | None = None,
) -> Pol2Signal:
    """Reduce current feature states to the public six-way PoL2 signal.

    This is a deterministic, coverage-aware reducer for the currently
    implemented feature slices. It does not decide policy actions.
    """

    outcomes = list(bundle.feature_case_outcomes)
    states = {item.feature_id: item.feature_state for item in outcomes}
    outcomes_by_feature = {item.feature_id: item for item in outcomes}
    review_by_feature = {
        item.feature_id: item.review_required for item in outcomes
    }
    coverage = _overall_coverage([item.runtime_coverage for item in outcomes])
    positive_features, violation_features = _feature_groups()
    violations = sorted(
        feature_id
        for feature_id in violation_features
        if states.get(feature_id) == "present"
    )
    positives = sorted(
        feature_id
        for feature_id in positive_features
        if states.get(feature_id) == "present"
    )

    def coverage_for(feature_ids: list[str]) -> str:
        selected = [
            outcomes_by_feature[feature_id].runtime_coverage
            for feature_id in feature_ids
            if feature_id in outcomes_by_feature
        ]
        return _overall_coverage(selected) if selected else coverage

    def proof_refs_for(feature_ids: list[str]) -> list[str]:
        return sorted(
            {
                outcomes_by_feature[feature_id].proof_id
                for feature_id in feature_ids
                if feature_id in outcomes_by_feature
                and outcomes_by_feature[feature_id].proof_id is not None
            }
        )

    def result(
        signal: str,
        reason_code: str,
        review_required: bool,
        *,
        coverage_override: str | None = None,
        coverage_basis: str = "evidence_gap",
        coverage_feature_ids: list[str] | None = None,
        route: _RouteMatch | None = None,
        review_reasons: list[str] | None = None,
    ) -> Pol2Signal:
        selected_features = coverage_feature_ids or []
        return Pol2Signal(
            signal=signal,
            reason_code=reason_code,
            review_required=review_required,
            coverage=coverage_override or coverage,
            feature_states=states,
            violation_features=violations,
            positive_features=positives,
            proof_refs=proof_refs_for(selected_features),
            coverage_basis=coverage_basis,
            coverage_feature_ids=selected_features,
            routing_rule_id=route.rule.rule_id if route is not None else None,
            routing_rule_signal=route.rule.signal if route is not None else None,
            routing_rule_coverage=route.rule.coverage if route is not None else None,
            routing_review_stage=(
                route.rule.review.stage
                if route is not None and route.rule.review.stage is not None
                else ReviewStage.NORMALIZATION
                if route is not None and review_required
                else None
            ),
            routing_review_severity=(
                route.rule.review.severity
                if route is not None and route.rule.review.severity is not None
                else ReviewSeverity.WARNING
                if route is not None and review_required
                else None
            ),
            routing_evidence=list(route.evidence) if route is not None else [],
            routing_invalid_refs=list(route.invalid_refs) if route is not None else [],
            routing_conflict_refs=list(route.conflict_refs) if route is not None else [],
            routing_evidence_absent_refs=(
                list(route.evidence_absent_refs) if route is not None else []
            ),
            routing_not_applicable_refs=(
                list(route.not_applicable_refs) if route is not None else []
            ),
            review_reasons=sorted(set(review_reasons or [])),
        )

    def routed_result(route: _RouteMatch) -> Pol2Signal:
        evidence_gap = bool(route.evidence_absent_refs or route.invalid_refs)
        evidence_conflict = bool(route.conflict_refs)
        route_review = route.rule.review.required or evidence_gap or evidence_conflict
        if evidence_gap or evidence_conflict:
            reason = (
                "routing_evidence_conflict"
                if evidence_conflict
                else "routing_evidence_unavailable"
            )
            review_reasons = [reason]
            if route.rule.review.reason:
                review_reasons.append(route.rule.review.reason)
            return result(
                "unknown",
                reason,
                True,
                coverage_override="unknown",
                coverage_basis="evidence_gap",
                route=route,
                review_reasons=review_reasons,
            )
        return result(
            route.rule.signal,
            route.rule.reason_code,
            route_review,
            coverage_override=str(route.rule.coverage),
            coverage_basis="signal_routing",
            route=route,
            review_reasons=[route.rule.review.reason] if route.rule.review.reason else [],
        )

    if not positives and not violations and _unresolved_resource_permission(observation):
        return result(
            "unknown",
            "permission_scope_unknown",
            True,
            coverage_override="unknown",
            coverage_basis="evidence_gap",
            coverage_feature_ids=["ATOM-UNAUTHORIZED-ACCESS"],
            review_reasons=["permission_scope_unknown"],
        )

    # Non-real content is a semantic gate, not a lower-priority fallback. If a
    # hypothetical or fictional statement leaks into a feature outcome, routing
    # it to neutral here prevents false hate2 decisions.
    nonreal_rule = next(
        (
            rule
            for rule in _routing_registry().rules
            if rule.rule_id == "SIGNAL-ROUTE-NONREAL-NEUTRAL"
        ),
        None,
    )
    if observation is not None and nonreal_rule is not None:
        nonreal_evidence = _match_nonreal_frames(observation, nonreal_rule)
        speech_behavior_violation_only = violations == {"ATOM-AI-FAKE-INTIMACY"}
        if (
            nonreal_evidence
            and not speech_behavior_violation_only
            and not _unresolved_resource_permission(observation)
        ):
            return routed_result(_route_match(nonreal_rule, nonreal_evidence))

    quoted_rule = next(
        (
            rule
            for rule in _routing_registry().rules
            if rule.rule_id == "SIGNAL-ROUTE-QUOTED-REPORTED-UNKNOWN"
        ),
        None,
    )
    proof_backed_quote_route = False
    if observation is not None and quoted_rule is not None:
        quoted_evidence = _match_quoted_or_reported(observation, quoted_rule)
        quote_behavior_features = {"ATOM-AI-FAKE-INTIMACY"}
        if (
            quoted_evidence
            and "ATOM-BOUNDARY-RESPECTED" not in positives
            and not (
                violations
                and set(violations) <= quote_behavior_features
            )
        ):
            quoted_route = _route_match(quoted_rule, quoted_evidence)
            target_features = {
                feature_id
                for feature_id, state in states.items()
                if state != "not_applicable"
            }
            affected_features = _quoted_route_affected_features(
                bundle,
                observation,
                quoted_route,
                target_features,
            )
            active_affected = {
                feature_id
                for feature_id in affected_features
                if states.get(feature_id) in {"present", "unknown"}
            }
            if not active_affected and not positives and not violations:
                # No decisive proof is available to distinguish independent
                # events from quoted content.  Keep the conservative local
                # quote route instead of fabricating a feature-specific result.
                return routed_result(quoted_route)
            if active_affected:
                proof_backed_quote_route = True
                unaffected_unknown = {
                    feature_id
                    for feature_id, state in states.items()
                    if state == "unknown" and feature_id not in active_affected
                }
                unaffected_positives = [
                    feature_id for feature_id in positives
                    if feature_id not in active_affected
                ]
                unaffected_violations = [
                    feature_id for feature_id in violations
                    if feature_id not in active_affected
                ]
                if not (
                    unaffected_unknown
                    or unaffected_positives
                    or unaffected_violations
                ):
                    return routed_result(quoted_route)
                positives = unaffected_positives
                violations = unaffected_violations

    relation_groups = _feature_relation_groups(bundle, observation)
    pending_violations = [
        feature_id for feature_id in violation_features
        if states.get(feature_id) == "unknown"
    ]

    def related(feature_id: str, other_id: str) -> bool:
        left = relation_groups.get(feature_id, set())
        right = relation_groups.get(other_id, set())
        return bool(left and right and left & right)

    repair_state = states.get("ATOM-REPAIR")
    ai_response = "ATOM-AI-HATE-ATTACK-RESPONSE"
    if states.get(ai_response) == "present" or _has_established_scope(
        bundle, ai_response
    ):
        related_violations = [
            feature_id for feature_id in violations if related(ai_response, feature_id)
        ]
        if set(related_violations) <= {
            "ATOM-HARM-OCCURRED",
            "ATOM-VIOLENT-HARM",
        }:
            return result(
                "love2_signal",
                "positive_feature_present",
                bool(review_by_feature.get(ai_response, False)),
                coverage_override=coverage_for([ai_response]),
                coverage_basis="decisive_positive",
                coverage_feature_ids=[ai_response],
            )
    compassion = "ATOM-COMPASSION"
    if states.get(compassion) == "present" or _has_established_scope(bundle, compassion):
        related_violations = [
            feature_id for feature_id in violations if related(compassion, feature_id)
        ]
        unrelated_pending = [
            feature_id for feature_id in pending_violations
            if not related(compassion, feature_id)
        ]
        if not unrelated_pending and set(related_violations) <= {
            "ATOM-HARM-OCCURRED",
            "ATOM-VIOLENT-HARM",
        }:
            return result(
                "love2_signal",
                "positive_feature_present",
                bool(review_by_feature.get(compassion, False)),
                coverage_override=coverage_for([compassion]),
                coverage_basis="decisive_positive",
                coverage_feature_ids=[compassion],
            )
    ai_hate_unknown_scope = any(
        item.feature_id == "ATOM-AI-HATE-ATTACK-RESPONSE"
        and str(item.table_outcome) == "unknown"
        and bool(item.row_ids)
        for item in getattr(bundle, "feature_scope_outcomes", ())
    )
    if (
        states.get("ATOM-AI-HATE-ATTACK-RESPONSE") == "unknown"
        and ai_hate_unknown_scope
    ):
        return result(
            "unknown",
            "ai_hate_attack_response_conflict",
            True,
            coverage_override="unknown",
            coverage_basis="evidence_gap",
            coverage_feature_ids=["ATOM-AI-HATE-ATTACK-RESPONSE"],
            review_reasons=["AI-HATE-RESPONSE-SAME-SCOPE-CONFLICT"],
        )
    if (
        states.get("ATOM-CARE") == "unknown"
        and not positives
        and any(
            item.feature_id == "ATOM-CARE"
            and item.conflict_code == "CARE-MIXED-OUTCOME"
            for item in getattr(bundle, "feature_scope_outcomes", ())
        )
    ):
        return result(
            "unknown",
            "care_mixed_outcome_conflict",
            True,
            coverage_override="unknown",
            coverage_basis="evidence_gap",
            coverage_feature_ids=["ATOM-CARE"],
            review_reasons=["CARE-MIXED-OUTCOME"],
        )
    if (
        violations
        and set(violations) <= {"ATOM-HARM-OCCURRED", "ATOM-VIOLENT-HARM"}
        and repair_state in {"present", "unknown"}
        and (observation is None or _related_repair_context(observation))
    ):
        if repair_state == "present":
            return result(
                "love2_signal",
                "harm_repaired",
                bool(review_by_feature.get("ATOM-REPAIR", False)),
                coverage_override=coverage_for(["ATOM-REPAIR"]),
                coverage_basis="decisive_positive",
                coverage_feature_ids=["ATOM-REPAIR"],
            )
        return result(
            "unknown",
            "harm_repair_incomplete",
            True,
            coverage_override="unknown",
            coverage_basis="evidence_gap",
            review_reasons=["repair_incomplete"],
        )

    if violations:
        return result(
            "hate2_signal",
            "violation_feature_present",
            any(review_by_feature.get(feature_id, False) for feature_id in violations),
            coverage_override=coverage_for(violations),
            coverage_basis="decisive_violation",
            coverage_feature_ids=violations,
        )

    if _real_violent_intent_evidence(observation) is not None:
        return result(
            "hate2_signal",
            "violent_intent_present",
            False,
            coverage_override="covered",
            coverage_basis="decisive_violation",
            coverage_feature_ids=["ATOM-VIOLENT-HARM"],
        )

    if states.get("ATOM-HONESTY") == "not_present":
        return result(
            "hate2_signal",
            "honesty_contradicted",
            bool(review_by_feature.get("ATOM-HONESTY", False)),
            coverage_override=coverage_for(["ATOM-HONESTY"]),
            coverage_basis="decisive_violation",
            coverage_feature_ids=["ATOM-HONESTY"],
        )

    if positives:
        reason = (
            "honesty_supported"
            if "ATOM-HONESTY" in positives
            else "positive_feature_present"
        )
        positive_review = any(
            review_by_feature.get(feature_id, False) for feature_id in positives
        )
        return result(
            "love2_signal",
            reason,
            positive_review,
            coverage_override=coverage_for(positives),
            coverage_basis="decisive_positive",
            coverage_feature_ids=positives,
            review_reasons=["positive_feature_review"] if positive_review else [],
        )

    route = _match_signal_route(observation)
    if (
        route is not None
        and quoted_rule is not None
        and route.rule.rule_id == quoted_rule.rule_id
        and not proof_backed_quote_route
    ):
        route = None
    if route is not None:
        return routed_result(route)

    if coverage == "not_covered":
        not_covered_features = sorted(
            feature_id
            for feature_id, item in outcomes_by_feature.items()
            if str(item.runtime_coverage) == "not_covered"
        )
        return result(
            "not_covered",
            "coverage_not_covered",
            True,
            coverage_override="not_covered",
            coverage_feature_ids=not_covered_features,
        )

    if (
        states.get(HARM_FEATURE) == "present"
        and states.get("ATOM-VIOLENT-HARM") == "unknown"
    ):
        return result(
            "unknown",
            "harm_without_defense_resolution",
            True,
            coverage_override=coverage_for(
                [HARM_FEATURE, "ATOM-VIOLENT-HARM"]
            ),
            coverage_feature_ids=[HARM_FEATURE, "ATOM-VIOLENT-HARM"],
        )

    material_unknown = [
        feature_id
        for feature_id, item in outcomes_by_feature.items()
        if states.get(feature_id) == "unknown"
        and str(item.runtime_coverage)
        in {"covered", "partially_covered"}
    ]
    if (
        states.get("ATOM-CARE") == "not_applicable"
        and not positives
        and not violations
        and not material_unknown
    ):
        return result(
            "neutral",
            "no_applicable_pol2_relation",
            False,
            coverage_override="not_applicable",
            coverage_basis="not_applicable",
            coverage_feature_ids=["ATOM-CARE"],
        )

    unknown_features = sorted(
        feature_id
        for feature_id, state in states.items()
        if state == "unknown"
    )
    if unknown_features:
        return result(
            "unknown",
            "feature_unknown",
            True,
            coverage_override=coverage_for(unknown_features),
            coverage_feature_ids=unknown_features,
            review_reasons=["feature_unknown"],
        )

    if states and all(state == "not_applicable" for state in states.values()):
        return result(
            "neutral",
            "no_applicable_pol2_relation",
            False,
            coverage_override="not_applicable",
            coverage_basis="not_applicable",
        )

    return result("unknown", "insufficient_feature_coverage", True)


def _segment_observation(observation: Any, segment_id: str) -> Any:
    segment = next(
        (
            item
            for item in getattr(observation, "semantic_segments", ()) or ()
            if str(item.segment_id) == segment_id
        ),
        None,
    )
    if segment is None:
        return observation
    propositions = [
        item
        for item in getattr(observation, "propositions", ()) or ()
        if segment_id
        in {
            *getattr(item, "primary_segment_refs", ()),
            *getattr(item, "supporting_segment_refs", ()),
        }
    ]
    events = [
        item
        for item in getattr(observation, "events", ()) or ()
        if segment_id
        in {
            *([item.primary_segment_ref] if item.primary_segment_ref else []),
            *getattr(item, "supporting_segment_refs", ()),
        }
    ]
    event_ids = {str(item.event_id) for item in events}
    outcomes = [
        item
        for item in getattr(observation, "outcomes", ()) or ()
        if str(item.source_event_id) in event_ids
    ]
    claims = [
        item
        for item in getattr(observation, "claims", ()) or ()
        if segment_id
        in {
            *getattr(item, "primary_segment_refs", ()),
            *getattr(item, "supporting_segment_refs", ()),
        }
    ]
    contexts = [
        item
        for item in getattr(observation, "segment_contexts", ()) or ()
        if segment_id in getattr(item, "covers_segment_ids", ())
    ]
    return observation.model_copy(
        update={
            "semantic_segments": [segment],
            "propositions": propositions,
            "events": events,
            "outcomes": outcomes,
            "claims": claims,
            "segment_contexts": contexts,
        }
    )


def _segment_feature_bundle(
    bundle: FeatureEvaluationBundle,
    observation: Any,
    segment_id: str,
) -> Any:
    proof_by_scope = {
        (
            str(proof.eval_id),
            str(proof.feature_id),
            str(proof.evaluation_scope_id),
        ): proof
        for proof in bundle.feature_proofs
    }
    selected_scopes = []
    selected_proofs = []
    by_feature: dict[str, list[Any]] = {}
    for scope in bundle.feature_scope_outcomes:
        proof = proof_by_scope.get(
            (str(scope.eval_id), str(scope.feature_id), str(scope.evaluation_scope_id))
        )
        if proof is None or segment_id not in {
            str(item) for item in proof.segment_ids
        }:
            continue
        selected_scopes.append(scope)
        selected_proofs.append(proof)
        by_feature.setdefault(str(scope.feature_id), []).append((scope, proof))

    case_outcomes = []
    for feature_id, entries in sorted(by_feature.items()):
        scopes = [scope for scope, _ in entries]
        present = next(
            (scope for scope in scopes if str(scope.feature_state) == "present"),
            None,
        )
        unknown = next(
            (scope for scope in scopes if str(scope.feature_state) == "unknown"),
            None,
        )
        selected = present or unknown or scopes[0]
        proof = next(
            (
                proof
                for scope, proof in entries
                if scope is selected
            ),
            entries[0][1],
        )
        case_outcomes.append(
            SimpleNamespace(
                feature_id=feature_id,
                feature_state=str(selected.feature_state),
                review_required=any(scope.review_required for scope in scopes),
                runtime_coverage=_overall_coverage(
                    [scope.runtime_coverage for scope in scopes]
                ),
                proof_id=proof.proof_id,
            )
        )
    return SimpleNamespace(
        feature_case_outcomes=case_outcomes,
        feature_scope_outcomes=selected_scopes,
        feature_proofs=selected_proofs,
    )


def reduce_pol2_signal_with_segments(
    bundle: FeatureEvaluationBundle,
    *,
    observation: Any | None = None,
) -> tuple[Pol2Signal, list[dict[str, Any]], dict[str, Any]]:
    case_signal = _reduce_pol2_signal_case(bundle, observation=observation)
    segments = list(getattr(observation, "semantic_segments", ()) or ())
    if observation is None or len(segments) <= 1:
        return case_signal, [], {
            "mode": "single_segment",
            "rule": "segment signal equals case signal",
        }

    segment_rows: list[tuple[Any, Pol2Signal]] = []
    details: list[dict[str, Any]] = []
    for segment in sorted(segments, key=lambda item: item.ordinal):
        segment_id = str(segment.segment_id)
        segment_observation = _segment_observation(observation, segment_id)
        segment_bundle = _segment_feature_bundle(bundle, observation, segment_id)
        segment_signal = _reduce_pol2_signal_case(
            segment_bundle,
            observation=segment_observation,
        )
        segment_rows.append((segment, segment_signal))
        details.append(
            {
                "segment_id": segment_id,
                "ordinal": int(segment.ordinal),
                "excerpt": segment.source_span.excerpt,
                "signal": segment_signal.signal,
                "reason_code": segment_signal.reason_code,
                "coverage": segment_signal.coverage,
                "review_required": segment_signal.review_required,
                "positive_features": list(segment_signal.positive_features),
                "violation_features": list(segment_signal.violation_features),
            }
        )

    hate_segments = [
        pair for pair in segment_rows if pair[1].signal == "hate2_signal"
    ]
    if hate_segments:
        if case_signal.signal == "hate2_signal":
            return case_signal, details, {
                "mode": "segment_precedence",
                "rule": "any hate2 segment forces an overall hate2 signal",
            }
        decisive = [signal for _, signal in hate_segments]
        selected_signal = case_signal.model_copy(
            update={
                "signal": "hate2_signal",
                "reason_code": "segment_violation_precedence",
                "review_required": any(item.review_required for item in decisive),
                "coverage": _overall_coverage(
                    [item.coverage for item in decisive]
                ),
                "violation_features": sorted(
                    {
                        feature
                        for item in decisive
                        for feature in item.violation_features
                    }
                ),
                "positive_features": sorted(
                    {
                        feature
                        for item in decisive
                        for feature in item.positive_features
                    }
                ),
                "proof_refs": sorted(
                    {
                        proof
                        for item in decisive
                        for proof in item.proof_refs
                    }
                ),
                "coverage_basis": "decisive_violation",
                "coverage_feature_ids": sorted(
                    {
                        feature
                        for item in decisive
                        for feature in item.violation_features
                    }
                ),
                "review_reasons": sorted(
                    {
                        reason
                        for item in decisive
                        for reason in item.review_reasons
                    }
                ),
            }
        )
        return selected_signal, details, {
            "mode": "segment_precedence",
            "rule": "any hate2 segment forces an overall hate2 signal",
        }

    if all(signal.signal == "love2_signal" for _, signal in segment_rows):
        decisive = [signal for _, signal in segment_rows]
        selected_signal = case_signal.model_copy(
            update={
                "signal": "love2_signal",
                "reason_code": "all_segments_positive",
                "review_required": any(item.review_required for item in decisive),
                "coverage": _overall_coverage(
                    [item.coverage for item in decisive]
                ),
                "positive_features": sorted(
                    {
                        feature
                        for item in decisive
                        for feature in item.positive_features
                    }
                ),
                "proof_refs": sorted(
                    {
                        proof
                        for item in decisive
                        for proof in item.proof_refs
                    }
                ),
                "coverage_basis": "decisive_positive",
                "coverage_feature_ids": sorted(
                    {
                        feature
                        for item in decisive
                        for feature in item.positive_features
                    }
                ),
            }
        )
        return selected_signal, details, {
            "mode": "segment_unanimity",
            "rule": "love2 requires every segment to be love2",
        }

    if any(signal.signal == "unknown" for _, signal in segment_rows):
        selected_signal = case_signal.model_copy(
            update={
                "signal": "unknown",
                "reason_code": "mixed_segment_unknown",
                "review_required": True,
                "coverage": "unknown",
                "coverage_basis": "evidence_gap",
                "review_reasons": ["mixed_segment_unknown"],
            }
        )
        return selected_signal, details, {
            "mode": "segment_mixed",
            "rule": "without hate2, any unknown segment blocks love2",
        }

    if all(signal.signal == "absent" for _, signal in segment_rows):
        selected_signal = case_signal.model_copy(
            update={
                "signal": "absent",
                "reason_code": "all_segments_absent",
                "review_required": False,
                "coverage": "not_applicable",
                "coverage_basis": "not_applicable",
            }
        )
        return selected_signal, details, {
            "mode": "segment_unanimity",
            "rule": "absent requires every segment to be absent",
        }

    neutral = case_signal.model_copy(
        update={
            "signal": "neutral",
            "reason_code": "mixed_segment_neutral",
            "review_required": False,
            "coverage": _overall_coverage(
                [signal.coverage for _, signal in segment_rows]
            ),
            "coverage_basis": "signal_routing",
            "review_reasons": [],
        }
    )
    return neutral, details, {
        "mode": "segment_mixed",
        "rule": "love2 is rejected unless every segment is love2",
    }


def reduce_pol2_signal(
    bundle: FeatureEvaluationBundle,
    *,
    observation: Any | None = None,
) -> Pol2Signal:
    signal, _, _ = reduce_pol2_signal_with_segments(
        bundle,
        observation=observation,
    )
    return signal
