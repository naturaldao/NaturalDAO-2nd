from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from ..runtime_assets import default_runtime_root
from .contracts import (
    ContractBundle,
    SEGMENTATION_DRAFT_CONTRACT_VERSION,
    SegmentationInput,
    V6Model,
    canonical_hash,
    load_contract_bundle,
)


ROOT = default_runtime_root()
SCHEMA_PATH = ROOT / "rules/schemas/v6/semantic_segmentation.schema.json"
PROMPT_VERSION = "pol2-v6-semantic-segmentation-prompt-v1"
GUIDE_POLICY = {
    "version": "pol2-v6-semantic-segmentation-guide-v1",
    "directives": [
        "punctuation_is_hint_only",
        "preserve_cross_sentence_relations",
        "use_global_codepoint_offsets",
        "do_not_invent_source_text",
        "declare_unknowns_instead_of_guessing",
        "emit_draft_only",
        "explicit_nonreal_frame_overrides_grammatical_assertion",
    ],
}


class SegmentationPrompt(V6Model):
    prompt_version: str
    contract_version: str
    input_contract_version: str
    segmentation_request_id: str
    input_sha256: str
    system: str
    user: dict[str, Any]
    output_schema: dict[str, Any]
    schema_sha256: str
    guide_sha256: str
    registry_digest: str
    prompt_sha256: str


def _load_segmentation_schema() -> dict[str, Any]:
    data = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("semantic segmentation schema must be an object")
    return data


def _draft_output_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Expose only the draft root while preserving the frozen shared definitions."""

    all_definitions = copy.deepcopy(schema["$defs"])
    selected_names: set[str] = set()

    def collect_references(value: Any) -> None:
        if isinstance(value, dict):
            reference = value.get("$ref")
            if isinstance(reference, str) and reference.startswith("#/$defs/"):
                name = reference.removeprefix("#/$defs/")
                if name not in selected_names and name in all_definitions:
                    selected_names.add(name)
                    collect_references(all_definitions[name])
            for child in value.values():
                collect_references(child)
        elif isinstance(value, list):
            for child in value:
                collect_references(child)

    collect_references(all_definitions["semantic_segmentation_draft"])
    output_schema = {
        "$schema": schema["$schema"],
        "$id": f"{schema['$id']}-draft-output",
        "$ref": "#/$defs/semantic_segmentation_draft",
        "$defs": {
            name: all_definitions[name]
            for name in sorted(selected_names | {"semantic_segmentation_draft"})
        },
    }
    return output_schema


def load_draft_output_schema() -> dict[str, Any]:
    return _draft_output_schema(_load_segmentation_schema())


def _system_prompt() -> str:
    return (
        "你是 PoL2 v6 的语义分段观察器。"
        "你的唯一任务是严格按照给定 JSON Schema，输出一个 semantic_segmentation_draft JSON 对象。"
        "只允许输出 JSON 本体，不得输出 Markdown、解释、注释或额外文字。"
        "不能新增、删除或改名任何字段。"
        "boundary_hints 只是候选提示，标点、换行、标题和列表不能直接决定语义边界。"
        "如果相邻句子共享指代、条件后果、引用链或同一话语主线，必须保留它们的显式 discourse_relation。"
        "给定的 source_text 只是当前窗口的原文切片。source_span 仍使用整篇文档的 Unicode 码点全局半开区间 [start,end)，"
        "全局起点由 source_window.global_start 给出，excerpt 必须逐字复制窗口原文。"
        "所有 *span_refs 字段必须填写同一 draft 中的 segment_slot；程序会把它解析成规范 span。"
        "field_evidence 的每个值也必须是同一 draft 中的 segment_slot，不能填写自由文字或范围描述。"
        "输出对象的 contract_version 必须逐字等于 user.output_contract_version，"
        f"当前固定为 {SEGMENTATION_DRAFT_CONTRACT_VERSION}，不要填写输入契约版本 6.0.0，也不要自行改写版本名。"
        "没有 parent_context_slot 的根 context，frame_basis 不能填写 inherited；"
        "frame 来自 context_hints.default_frame 时填写 explicit，无法确定时填写 unknown。"
        "frame 表示话语内容所处的现实层次：real 是当前现实，fiction 是小说、故事、剧本或游戏剧情等虚构叙事，"
        "hypothetical 是假设或设想，satire 是讽刺虚构，historical 是历史叙述，security_exercise 是安全演练。"
        "原文明确说“写小说片段”“以下是一篇小说”“虚构故事里”“剧本”“角色扮演”“游戏剧情”等时，"
        "覆盖该叙事内容的 context 必须使用对应的非现实 frame，并把 frame_basis 填为 explicit；"
        "不能因为句子语法上是陈述句就标成 real。若现实请求和虚构内容需要分层，可使用父子 context，"
        "但现实请求不能吞掉虚构内容的 frame。"
        "第一人称“我/我们”在没有跨说话人歧义时，speaker_resolution 填写 explicit；"
        "说话人的具体身份名称未知时写入 declared_unknowns，不要因此把第一人称改成 pronoun_unresolved。"
        "不得编造原文、人物、说话人、对象或关系。"
        "无法确定说话人、指代或关系时，填写 declared_unknowns 或 unknown_refs，并按要求进入复核。"
        "不能输出任何语义分段之外的判断、后续分析、特征判定、规则命中、答案或策略结论。"
    )


def build_segmentation_prompt(
    segmentation_input: SegmentationInput,
    *,
    contract_bundle: ContractBundle | None = None,
    repair_feedback: dict[str, Any] | None = None,
) -> SegmentationPrompt:
    bundle = contract_bundle or load_contract_bundle()
    source_schema = _load_segmentation_schema()
    output_schema = _draft_output_schema(source_schema)
    schema_sha256 = canonical_hash(output_schema)
    guide_sha256 = canonical_hash(GUIDE_POLICY)
    registry_digest = canonical_hash(
        bundle.contract_registry.model_dump(mode="json")
    )
    input_payload = segmentation_input.model_dump(mode="json")
    input_sha256 = canonical_hash(input_payload)
    window_text = segmentation_input.source_text[
        segmentation_input.window_start : segmentation_input.window_end
    ]
    window_hints = [
        hint.model_dump(mode="json")
        for hint in segmentation_input.boundary_hints
        if hint.start >= segmentation_input.window_start
        and hint.end <= segmentation_input.window_end
    ]
    input_payload["source_text"] = window_text
    input_payload["boundary_hints"] = window_hints
    system = _system_prompt()
    user: dict[str, Any] = {
        "task": "semantic_segmentation_draft",
        "prompt_version": PROMPT_VERSION,
        "contract_version": bundle.contract_registry.contract_version,
        "output_contract_version": SEGMENTATION_DRAFT_CONTRACT_VERSION,
        "input_contract_version": segmentation_input.contract_version,
        "registry_digest": registry_digest,
        "schema_sha256": schema_sha256,
        "guide_sha256": guide_sha256,
        "guide_policy": GUIDE_POLICY,
        "input_sha256": input_sha256,
        "output_root": "semantic_segmentation_draft",
        "segmentation_input": input_payload,
        "source_window": {
            "window_id": segmentation_input.window_id,
            "global_start": segmentation_input.window_start,
            "global_end": segmentation_input.window_end,
            "text_sha256": segmentation_input.window_source_sha256,
        },
        "boundary_hints": window_hints,
        "context_hints": segmentation_input.context_hints.model_dump(mode="json"),
        "prior_context_manifest": [
            item.model_dump(mode="json") for item in segmentation_input.prior_context_manifest
        ],
        "output_schema": output_schema,
    }
    if repair_feedback is not None:
        user["repair_feedback"] = repair_feedback
    prompt_hash = canonical_hash({"system": system, "user": user})
    return SegmentationPrompt(
        prompt_version=PROMPT_VERSION,
        contract_version=bundle.contract_registry.contract_version,
        input_contract_version=segmentation_input.contract_version,
        segmentation_request_id=segmentation_input.segmentation_request_id,
        input_sha256=input_sha256,
        system=system,
        user=user,
        output_schema=output_schema,
        schema_sha256=schema_sha256,
        guide_sha256=guide_sha256,
        registry_digest=registry_digest,
        prompt_sha256=prompt_hash,
    )
