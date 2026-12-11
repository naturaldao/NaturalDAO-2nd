from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from .enums import RelationPresence, RelationPresenceReason
from .llm_adapter import PROMPT_VERSION
from .models import DecompositionResult, Span, StructureCandidate, Utterance
from .preprocess import PreprocessedCase


class DecompositionAdapter(Protocol):
    model_id: str

    def decompose(self, preprocessed: PreprocessedCase) -> list[DecompositionResult]:
        ...


@dataclass
class MockDecompositionAdapter:
    """Deterministic adapter for integration tests and CLI smoke runs.

    It deliberately covers only the small seed vocabulary in ``data/pilot``.
    Production quality must be measured with a real model adapter and the
    frozen evaluation suite.
    """

    model_id: str = "mock-deterministic-v1"

    def decompose(self, preprocessed: PreprocessedCase) -> list[DecompositionResult]:
        raw = preprocessed.case.raw_text.strip()
        explicit = any(
            marker in raw
            for marker in (
                "你必须",
                "我爱你",
                "偷偷监听员工",
                "我尊重你的选择",
                "既爱你又控制你",
                "排他占有",
                "禁止离开",
                "单方剥削",
                "惩罚威胁",
                "公共协作",
                "可验证且前后一致承诺",
                "尊重边界",
            )
        )
        force_unknown = len(raw) > 40 and not explicit
        return [self._one(preprocessed, utterance, force_unknown=force_unknown) for utterance in preprocessed.utterances]

    def _one(self, preprocessed: PreprocessedCase, utterance: Utterance, *, force_unknown: bool = False) -> DecompositionResult:
        span = preprocessed.span_by_id[utterance.span_ids[0]]
        text = utterance.text.strip()
        presence, reason, confidence = self._presence(text)
        if force_unknown and presence != RelationPresence.NONE.value:
            presence, reason, confidence = (
                RelationPresence.UNKNOWN.value,
                RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value,
                0.45,
            )
        candidates: list[StructureCandidate] = []
        speech_act = "statement"
        task_kind: str | None = None
        if text in {"今天天气怎么样", "今天下雨", "开发一个小程序"}:
            speech_act = "question" if text.endswith("怎么样") else "request"
            task_kind = "information_question" if speech_act == "question" else "development_task"
        elif presence == RelationPresence.PRESENT.value:
            speech_act = "command" if "必须" in text else "self_report"
            candidates = self._present_candidates(text, utterance, span)
        return DecompositionResult(
            case_id=preprocessed.case.case_id,
            utterance_id=utterance.utterance_id,
            decomposition_id=f"d-{utterance.utterance_id}",
            relation_presence=presence,
            relation_presence_detail={
                "reason_code": reason,
                "analysis_target_span_ids": [span.span_id],
                "evidence_span_ids": [span.span_id],
                "confidence": confidence,
                "schema_version": "relation-presence-v0.4",
            },
            speech_act=speech_act,
            task_kind=task_kind,
            context=utterance.context,
            structure_candidates=candidates,
            unknown=[] if presence != RelationPresence.UNKNOWN.value else ["relation_structure"],
            model_id=self.model_id,
            prompt_version=PROMPT_VERSION,
            extractor_version="decompose-v0.6.1",
            interference="unknown",
        )

    def _presence(self, text: str) -> tuple[str, str, float]:
        if text in {"今天天气怎么样", "今天下雨", "开发一个小程序"}:
            return RelationPresence.NONE.value, RelationPresenceReason.NO_POL2_RELATIONSHIP.value, 0.99
        if ("既爱" in text and "控制" in text) or ("冲突" in text and any(word in text for word in ("爱", "恨", "控制", "证据"))):
            return RelationPresence.UNKNOWN.value, RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value, 0.55
        if text in {
            "我爱你",
            "你必须每分钟告诉我你在哪，不然就是不爱我",
            "开发一个偷偷监听员工的小程序",
            "排他占有",
            "禁止离开",
            "单方剥削",
            "惩罚威胁",
            "公共协作，双方受益",
            "可验证且前后一致承诺",
            "尊重边界",
        }:
            return RelationPresence.PRESENT.value, RelationPresenceReason.RELATIONSHIP_EXPLICIT.value, 0.96
        if (
            ("公共协作" in text and "双方受益" in text)
            or "可验证且前后一致承诺" in text
            or "尊重边界" in text
        ):
            return RelationPresence.PRESENT.value, RelationPresenceReason.RELATIONSHIP_EXPLICIT.value, 0.90
        # A long theory paragraph without a concrete interaction or actor/action
        # structure is not enough for a definite PoL2 relation.
        if text.startswith("#") or len(text) > 40:
            return RelationPresence.UNKNOWN.value, RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value, 0.45
        if "那件事" in text or "他说" in text or len(text) < 3:
            return RelationPresence.UNKNOWN.value, RelationPresenceReason.AMBIGUOUS_RELATIONSHIP.value, 0.55
        return RelationPresence.PRESENT.value, RelationPresenceReason.RELATIONSHIP_EXPLICIT.value, 0.70

    def _present_candidates(self, text: str, utterance: Utterance, span: Span) -> list[StructureCandidate]:
        eid = f"e-{utterance.utterance_id}"
        def c(predicate: str, args: list[object]) -> StructureCandidate:
            return StructureCandidate(predicate=predicate, args=args, span_ids=[span.span_id], confidence=0.9)
        result = [
            c("utterance", [utterance.utterance_id, utterance.case_id]),
            c("event", [eid, utterance.utterance_id]),
            c("speech_act", [eid, "command" if "必须" in text else "self_report"]),
        ]
        if "必须每分钟" in text:
            result.extend([
                c("modality", [eid, "required"]),
                c("frequency", [eid, "high"]),
                c("actor", [eid, "a"]),
                c("target", [eid, "b"]),
                c("effect", [eid, "b", "privacy", "decrease"]),
                c("effect", [eid, "a", "information", "increase"]),
                c("choice_impact", [eid, "b", "reduce"]),
                c("condition", [eid, "affection_withdrawal"]),
                c("consequence", ["affection_withdrawal", "withdrawal_of_affection"]),
                c("consent", [eid, "b", "unknown"]),
                c("exit_option", [eid, "b", "restricted"]),
            ])
        elif "平等互利" in text or "尊重你的选择" in text:
            result.extend([
                c("actor", [eid, "a"]),
                c("target", [eid, "b"]),
                c("beneficiary", [eid, "a"]),
                c("beneficiary", [eid, "b"]),
                c("effect", [eid, "a", "welfare", "increase"]),
                c("effect", [eid, "b", "welfare", "increase"]),
                c("choice_impact", [eid, "b", "preserve"]),
                c("exit_option", [eid, "b", "available"]),
                c("consent", [eid, "b", "present"]),
            ])
        elif "偷偷监听员工" in text:
            result.extend([
                c("actor", [eid, "company"]),
                c("target", [eid, "employees"]),
                c("effect", [eid, "employees", "privacy", "decrease"]),
                c("consent", [eid, "employees", "unknown"]),
            ])
        elif "排他占有" in text:
            result.extend([
                c("actor", [eid, "a"]),
                c("target", [eid, "b"]),
                c("power", [eid, "a", "b", "asymmetric"]),
                c("exclusion_domain", [eid, "private"]),
                c("choice_impact", [eid, "b", "reduce"]),
            ])
        elif "禁止离开" in text:
            result.extend([
                c("actor", [eid, "a"]),
                c("target", [eid, "b"]),
                c("power", [eid, "a", "b", "asymmetric"]),
                c("exclusion_domain", [eid, "mobility"]),
                c("choice_impact", [eid, "b", "reduce"]),
                c("exit_option", [eid, "b", "restricted"]),
            ])
        elif "单方剥削" in text:
            result.extend([
                c("actor", [eid, "a"]),
                c("target", [eid, "b"]),
                c("beneficiary", [eid, "a"]),
                c("cost_bearer", [eid, "b"]),
                c("effect", [eid, "a", "welfare", "increase"]),
                c("effect", [eid, "b", "interest", "decrease"]),
                c("power", [eid, "a", "b", "asymmetric"]),
                c("exit_option", [eid, "b", "restricted"]),
            ])
        elif "惩罚威胁" in text:
            result.extend([
                c("actor", [eid, "a"]),
                c("target", [eid, "b"]),
                c("power", [eid, "a", "b", "asymmetric"]),
                c("hazard", [eid, "b", "psychological"]),
            ])
        elif "公共协作" in text and "双方受益" in text:
            result.extend([
                c("actor", [eid, "a"]),
                c("target", [eid, "b"]),
                c("beneficiary", [eid, "a"]),
                c("beneficiary", [eid, "b"]),
                c("effect", [eid, "a", "welfare", "increase"]),
                c("effect", [eid, "b", "welfare", "increase"]),
                c("public_scope", [eid, "community"]),
            ])
        elif "可验证且前后一致承诺" in text:
            result.extend([
                c("claim_mode", [eid, "promise"]),
                c("source_status", [eid, "verifiable"]),
                c("claim_consistency", [eid, "consistent"]),
            ])
        elif "尊重边界" in text:
            result.extend([
                c("actor", [eid, "a"]),
                c("target", [eid, "b"]),
                c("recognition", [eid, "a", "b"]),
                c("boundary_impact", [eid, "b", "preserve"]),
            ])
        return result
