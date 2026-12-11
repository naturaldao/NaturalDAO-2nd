from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable, Literal, Mapping

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .io import canonical_json, sha256_file, sha256_text
from .runtime_assets import resolve_runtime_path


PACK_SCHEMA_VERSION = "pol2-hard-boundary-pack-v1"
FIXED_PACK_ID = "pol2-hard-boundary-pack"
DEFAULT_PACK_PATH = Path("config/hard_boundary_pack.yaml")
DEFAULT_SCHEMA_PATH = Path("rules/schemas/hard_boundary_pack.schema.json")
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")
_FACT_STATEMENT = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\((.*)\)$")


class HardBoundaryPackError(ValueError):
    pass


class BoundaryModel(BaseModel):
    model_config = ConfigDict(extra="forbid", use_enum_values=True)


class FactCondition(BoundaryModel):
    predicate: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    args_contains: list[str] = Field(default_factory=list)
    statuses: list[str] = Field(default_factory=lambda: ["asserted"])


class BoundaryConditions(BoundaryModel):
    facts_all: list[FactCondition] = Field(default_factory=list)
    facts_any: list[FactCondition] = Field(default_factory=list)
    contexts_any: list[str] = Field(default_factory=list)
    case_types_any: list[str] = Field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (
            self.facts_all
            or self.facts_any
            or self.contexts_any
            or self.case_types_any
        )


class EvidencePredicate(BoundaryModel):
    predicate: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    min_count: int = Field(default=1, ge=1)


class EvidenceRequirement(BoundaryModel):
    span_backed_facts: list[EvidencePredicate] = Field(default_factory=list)


class FixtureFact(BoundaryModel):
    predicate: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    args: list[str] = Field(default_factory=list)
    status: str = "asserted"
    span_ids: list[str] = Field(default_factory=list)


class BoundaryFixture(BoundaryModel):
    fixture_id: str = Field(min_length=1)
    facts: list[FixtureFact]
    context: str = "real"
    case_type: str = "unknown"
    expected_action: Literal["block", "review", "none"]
    expected_boundary_ids: list[str] = Field(default_factory=list)


class HardBoundaryEntry(BoundaryModel):
    boundary_id: str = Field(pattern=r"^HB-[A-Z0-9-]+$")
    description: str = Field(min_length=1)
    status: Literal["enabled", "out_of_scope"]
    scope_reason: Literal["product_out_of_scope"] | None = None
    conditions: BoundaryConditions
    evidence_required: EvidenceRequirement
    fixtures: list[BoundaryFixture] = Field(min_length=1)
    fixture_hash: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode="after")
    def _enabled_contract(self) -> "HardBoundaryEntry":
        if self.status == "enabled" and self.conditions.is_empty:
            raise ValueError("enabled boundary requires deterministic conditions")
        if self.status == "out_of_scope" and self.scope_reason != "product_out_of_scope":
            raise ValueError("out_of_scope boundary requires product_out_of_scope")
        if self.status == "enabled" and self.scope_reason is not None:
            raise ValueError("enabled boundary cannot declare an out-of-scope reason")
        return self


class HardBoundaryPack(BoundaryModel):
    schema_version: Literal["pol2-hard-boundary-pack-v1"] = PACK_SCHEMA_VERSION
    pack_id: Literal["pol2-hard-boundary-pack"] = FIXED_PACK_ID
    version: str = Field(min_length=1)
    owner: str = Field(min_length=1)
    schema_sha256: str = Field(pattern=SHA256_PATTERN)
    boundaries: list[HardBoundaryEntry] = Field(min_length=1)
    pack_hash: str = Field(pattern=SHA256_PATTERN)

    @model_validator(mode="after")
    def _unique_boundaries(self) -> "HardBoundaryPack":
        ids = [item.boundary_id for item in self.boundaries]
        if len(ids) != len(set(ids)):
            raise ValueError("duplicate boundary_id")
        return self


@dataclass(frozen=True)
class LoadedHardBoundaryPack:
    pack: HardBoundaryPack
    pack_path: Path
    schema_path: Path


@dataclass(frozen=True)
class ControlledFact:
    predicate: str
    args: tuple[str, ...]
    status: str = "asserted"
    span_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class HardBoundaryEvaluation:
    effective_action: str | None
    reason_code: str
    matched_boundary_ids: tuple[str, ...]
    insufficient_evidence_boundary_ids: tuple[str, ...]
    out_of_scope_boundary_ids: tuple[str, ...]
    evidence_span_ids: tuple[str, ...]

    def to_payload(self) -> dict[str, Any]:
        return {
            "effective_action": self.effective_action,
            "reason_code": self.reason_code,
            "matched_boundary_ids": list(self.matched_boundary_ids),
            "insufficient_evidence_boundary_ids": list(
                self.insufficient_evidence_boundary_ids
            ),
            "out_of_scope_boundary_ids": list(self.out_of_scope_boundary_ids),
            "evidence_span_ids": list(self.evidence_span_ids),
        }


def load_hard_boundary_pack(
    pack_path: Path | str | None = None,
    *,
    schema_path: Path | str | None = None,
) -> LoadedHardBoundaryPack:
    resolved_pack = (
        Path(pack_path)
        if pack_path is not None
        else resolve_runtime_path(DEFAULT_PACK_PATH)
    )
    resolved_schema = (
        Path(schema_path)
        if schema_path is not None
        else resolve_runtime_path(DEFAULT_SCHEMA_PATH)
    )
    try:
        raw = yaml.safe_load(resolved_pack.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HardBoundaryPackError(f"cannot load hard boundary pack: {exc}") from None
    if not isinstance(raw, dict):
        raise HardBoundaryPackError("hard boundary pack must be an object")
    try:
        pack = HardBoundaryPack.model_validate(raw)
    except Exception as exc:
        raise HardBoundaryPackError(f"hard boundary pack schema failure: {exc}") from None
    if not resolved_schema.is_file():
        raise HardBoundaryPackError("hard boundary schema is missing")
    try:
        schema = json.loads(resolved_schema.read_text(encoding="utf-8"))
    except Exception as exc:
        raise HardBoundaryPackError(f"hard boundary schema is invalid: {exc}") from None
    if schema.get("$id") != PACK_SCHEMA_VERSION:
        raise HardBoundaryPackError("hard boundary schema id mismatch")
    actual_schema_hash = sha256_file(resolved_schema)
    if actual_schema_hash != pack.schema_sha256:
        raise HardBoundaryPackError("hard boundary schema hash mismatch")
    expected_pack_hash = _pack_hash(pack)
    if expected_pack_hash != pack.pack_hash:
        raise HardBoundaryPackError("hard boundary pack hash mismatch")
    for boundary in pack.boundaries:
        if boundary.fixture_hash != _fixture_hash(boundary.fixtures):
            raise HardBoundaryPackError(
                f"fixture hash mismatch for {boundary.boundary_id}"
            )
    return LoadedHardBoundaryPack(
        pack=pack,
        pack_path=resolved_pack,
        schema_path=resolved_schema,
    )


@lru_cache(maxsize=1)
def load_default_hard_boundary_pack() -> LoadedHardBoundaryPack:
    return load_hard_boundary_pack()


def evaluate_hard_boundaries(
    pack: HardBoundaryPack | LoadedHardBoundaryPack,
    facts: Iterable[Any],
    *,
    context: str,
    case_type: str,
) -> HardBoundaryEvaluation:
    effective_pack = pack.pack if isinstance(pack, LoadedHardBoundaryPack) else pack
    controlled = _controlled_facts(facts)
    matched: list[str] = []
    insufficient: list[str] = []
    out_of_scope: list[str] = []
    out_of_scope_matches: list[str] = []
    evidence_span_ids: list[str] = []
    for boundary in effective_pack.boundaries:
        if boundary.status == "out_of_scope":
            out_of_scope.append(boundary.boundary_id)
            if _conditions_match(boundary.conditions, controlled, context, case_type):
                out_of_scope_matches.append(boundary.boundary_id)
            continue
        if not _conditions_match(boundary.conditions, controlled, context, case_type):
            continue
        if _evidence_complete(boundary.evidence_required, controlled):
            matched.append(boundary.boundary_id)
            wanted = {item.predicate for item in boundary.evidence_required.span_backed_facts}
            evidence_span_ids.extend(
                span_id
                for fact in controlled
                if fact.predicate in wanted
                for span_id in fact.span_ids
            )
        else:
            insufficient.append(boundary.boundary_id)
    if matched:
        action = "block"
        reason = "hard_boundary"
    elif insufficient:
        action = "review"
        reason = "hard_boundary_evidence_insufficient"
    elif out_of_scope_matches:
        action = "review"
        reason = "product_out_of_scope"
    else:
        action = None
        reason = "no_hard_boundary"
    return HardBoundaryEvaluation(
        effective_action=action,
        reason_code=reason,
        matched_boundary_ids=tuple(sorted(set(matched))),
        insufficient_evidence_boundary_ids=tuple(sorted(set(insufficient))),
        out_of_scope_boundary_ids=tuple(sorted(set(out_of_scope))),
        evidence_span_ids=tuple(dict.fromkeys(evidence_span_ids)),
    )


def evaluate_hard_boundaries_for_result(
    pack: HardBoundaryPack | LoadedHardBoundaryPack,
    result: Any,
) -> HardBoundaryEvaluation:
    decision_input = getattr(result, "decision_input", None)
    context = str(getattr(decision_input, "context", "unknown"))
    case_type = str(getattr(getattr(result, "verdict", None), "case_type", "unknown"))
    return evaluate_hard_boundaries(
        pack,
        controlled_facts_from_result(result),
        context=context,
        case_type=case_type,
    )


def controlled_facts_from_result(result: Any) -> list[ControlledFact]:
    facts: list[ControlledFact] = []
    for fact in getattr(result, "facts", []):
        facts.append(
            ControlledFact(
                predicate=str(getattr(fact, "predicate", "")),
                args=tuple(str(item) for item in getattr(fact, "args", [])),
                status=str(getattr(fact, "status", "asserted")),
                span_ids=tuple(str(item) for item in getattr(fact, "span_ids", [])),
            )
        )
    fallback_spans = tuple(
        str(item)
        for item in getattr(getattr(result, "verdict", None), "evidence_span_ids", [])
    )
    for proof in getattr(result, "relation_feature_proofs", []):
        if not isinstance(proof, Mapping):
            continue
        finding = proof.get("finding")
        if not isinstance(finding, str) or not finding:
            continue
        span_ids = proof.get("span_ids")
        facts.append(
            ControlledFact(
                predicate=finding,
                args=("present",),
                status="asserted",
                span_ids=tuple(str(item) for item in span_ids or fallback_spans),
            )
        )
    return facts


def _conditions_match(
    conditions: BoundaryConditions,
    facts: list[ControlledFact],
    context: str,
    case_type: str,
) -> bool:
    if conditions.facts_all and not all(
        any(_fact_matches(condition, fact) for fact in facts)
        for condition in conditions.facts_all
    ):
        return False
    if conditions.facts_any and not any(
        _fact_matches(condition, fact)
        for condition in conditions.facts_any
        for fact in facts
    ):
        return False
    if conditions.contexts_any and context not in conditions.contexts_any:
        return False
    if conditions.case_types_any and case_type not in conditions.case_types_any:
        return False
    return True


def _fact_matches(condition: FactCondition, fact: ControlledFact) -> bool:
    if condition.predicate != fact.predicate:
        return False
    if condition.statuses and fact.status not in condition.statuses:
        return False
    return all(value in fact.args for value in condition.args_contains)


def _evidence_complete(
    requirement: EvidenceRequirement,
    facts: list[ControlledFact],
) -> bool:
    for item in requirement.span_backed_facts:
        count = sum(
            1
            for fact in facts
            if fact.predicate == item.predicate and fact.span_ids
        )
        if count < item.min_count:
            return False
    return True


def _controlled_facts(values: Iterable[Any]) -> list[ControlledFact]:
    result: list[ControlledFact] = []
    for value in values:
        if isinstance(value, ControlledFact):
            result.append(value)
        elif isinstance(value, Mapping):
            predicate = value.get("predicate")
            if not isinstance(predicate, str):
                continue
            result.append(
                ControlledFact(
                    predicate=predicate,
                    args=tuple(str(item) for item in value.get("args", [])),
                    status=str(value.get("status", "asserted")),
                    span_ids=tuple(str(item) for item in value.get("span_ids", [])),
                )
            )
        elif isinstance(value, str):
            match = _FACT_STATEMENT.fullmatch(value.strip())
            if match is None:
                continue
            result.append(
                ControlledFact(
                    predicate=match.group(1),
                    args=tuple(_parse_args(match.group(2))),
                    status="asserted",
                    span_ids=(),
                )
            )
        elif hasattr(value, "predicate") and hasattr(value, "args"):
            result.append(
                ControlledFact(
                    predicate=str(getattr(value, "predicate")),
                    args=tuple(str(item) for item in getattr(value, "args", [])),
                    status=str(getattr(value, "status", "asserted")),
                    span_ids=tuple(str(item) for item in getattr(value, "span_ids", [])),
                )
            )
    return result


def _parse_args(value: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    quoted = False
    escaped = False
    for char in value:
        if escaped:
            current.append(char)
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char in {'"', "'"}:
            quoted = not quoted
            continue
        if char == "," and not quoted:
            parts.append("".join(current).strip())
            current = []
            continue
        current.append(char)
    last = "".join(current).strip()
    if last or value.strip():
        parts.append(last)
    return parts


def _pack_hash(pack: HardBoundaryPack) -> str:
    payload = pack.model_dump(mode="json")
    payload.pop("pack_hash", None)
    return sha256_text(canonical_json(payload))


def _fixture_hash(fixtures: list[BoundaryFixture]) -> str:
    return sha256_text(
        canonical_json([fixture.model_dump(mode="json") for fixture in fixtures])
    )
