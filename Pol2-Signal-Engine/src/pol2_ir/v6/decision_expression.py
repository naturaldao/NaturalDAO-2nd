from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Mapping, Sequence

from .contracts import ExpressionAST, ExpressionOperator


class TruthValue(StrEnum):
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"


class UnknownValue(StrEnum):
    UNKNOWN = "unknown"


UNKNOWN = UnknownValue.UNKNOWN


class ExpressionValidationError(ValueError):
    pass


@dataclass(frozen=True)
class FactResolution:
    found: bool
    value: Any
    path: str

    @property
    def unknown(self) -> bool:
        return not self.found or is_unknown_value(self.value)


@dataclass(frozen=True)
class ExpressionResult:
    value: TruthValue
    referenced_facts: tuple[str, ...]
    missing_facts: tuple[str, ...]


@dataclass(frozen=True)
class ExpressionRuntimeContext:
    """Runtime graph needed by scope and discourse predicates.

    The expression AST is deliberately small.  Facts identify the candidate or
    relation request; this context supplies the current evaluation scope and
    the graph that the predicate is allowed to search.
    """

    evaluation_scope_kind: str | None = None
    evaluation_scope_id: str | None = None
    object_ref: str | None = None
    segment_ids: frozenset[str] = frozenset()
    discourse_relation_ids: frozenset[str] | None = None
    discourse_relations: tuple[Any, ...] = ()


_FACT_PATH_PATTERN = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_.-]*(?:\[\d+\])*(?:\.[A-Za-z_][A-Za-z0-9_.-]*(?:\[\d+\])*)*$"
)


def is_unknown_value(value: Any) -> bool:
    return value is None or value == UNKNOWN or value == "unknown"


def to_truth(value: Any) -> TruthValue:
    if isinstance(value, TruthValue):
        return value
    if is_unknown_value(value):
        return TruthValue.UNKNOWN
    if isinstance(value, bool):
        return TruthValue.TRUE if value else TruthValue.FALSE
    return TruthValue.TRUE if bool(value) else TruthValue.FALSE


def _path_tokens(path: str) -> list[str | int]:
    tokens: list[str | int] = []
    for segment in path.split("."):
        if not segment:
            raise ExpressionValidationError("fact path contains an empty segment")
        matches = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_-]*)((?:\[\d+\])*)", segment)
        if matches is None:
            raise ExpressionValidationError(f"invalid fact path segment: {segment!r}")
        tokens.append(matches.group(1))
        tokens.extend(int(value) for value in re.findall(r"\[(\d+)\]", matches.group(2)))
    return tokens


def resolve_fact_path(path: str, facts: Mapping[str, Any]) -> FactResolution:
    if not _FACT_PATH_PATTERN.fullmatch(path):
        raise ExpressionValidationError(f"invalid fact path: {path!r}")
    if path in facts:
        return FactResolution(found=True, value=facts[path], path=path)
    current: Any = facts
    for token in _path_tokens(path):
        if isinstance(token, int):
            if not isinstance(current, Sequence) or isinstance(current, (str, bytes)):
                return FactResolution(found=False, value=None, path=path)
            if token >= len(current):
                return FactResolution(found=False, value=None, path=path)
            current = current[token]
            continue
        if isinstance(current, Mapping):
            if token not in current:
                return FactResolution(found=False, value=None, path=path)
            current = current[token]
            continue
        if hasattr(current, token):
            current = getattr(current, token)
            continue
        return FactResolution(found=False, value=None, path=path)
    return FactResolution(found=True, value=current, path=path)


def _expect_args(expression: ExpressionAST, count: int | None = None) -> None:
    if count is not None and len(expression.args) != count:
        raise ExpressionValidationError(
            f"{expression.op} requires exactly {count} argument(s)"
        )
    if count is None and len(expression.args) < 2:
        raise ExpressionValidationError(f"{expression.op} requires at least two arguments")
    if expression.fact is not None or expression.value is not None or expression.threshold is not None:
        raise ExpressionValidationError(
            f"{expression.op} cannot define fact, value, or threshold"
        )
    for argument in expression.args:
        validate_expression_ast(argument)


def validate_expression_ast(expression: ExpressionAST) -> None:
    op = ExpressionOperator(expression.op)
    if op in {ExpressionOperator.AND, ExpressionOperator.OR}:
        _expect_args(expression)
        return
    if op == ExpressionOperator.NOT:
        _expect_args(expression, 1)
        return
    if not expression.fact:
        raise ExpressionValidationError(f"{op} requires a fact path")
    if expression.args:
        raise ExpressionValidationError(f"{op} cannot contain nested args")
    if not _FACT_PATH_PATTERN.fullmatch(expression.fact):
        raise ExpressionValidationError(f"invalid fact path: {expression.fact!r}")
    if op in {
        ExpressionOperator.EQ,
        ExpressionOperator.NEQ,
        ExpressionOperator.IN,
        ExpressionOperator.GT,
        ExpressionOperator.GTE,
        ExpressionOperator.LT,
        ExpressionOperator.LTE,
        ExpressionOperator.MEMBER,
        ExpressionOperator.TIME_BEFORE,
        ExpressionOperator.TIME_AFTER,
    } and expression.value is None:
        raise ExpressionValidationError(f"{op} requires a comparison value")
    if op == ExpressionOperator.IN and not isinstance(expression.value, list):
        raise ExpressionValidationError("in requires a list value")
    if op in {ExpressionOperator.COUNT_EQ, ExpressionOperator.COUNT_GE, ExpressionOperator.COUNT_LE}:
        if expression.threshold is None:
            raise ExpressionValidationError(f"{op} requires a threshold")
    elif expression.threshold is not None:
        raise ExpressionValidationError(f"{op} cannot define a threshold")
    if op in {
        ExpressionOperator.EXISTS,
        ExpressionOperator.ABSENT,
        ExpressionOperator.SAME_SCOPE,
        ExpressionOperator.RELATION_EXISTS,
    } and expression.value is not None:
        raise ExpressionValidationError(f"{op} cannot define a comparison value")


def _merge_result(
    value: TruthValue,
    children: Sequence[ExpressionResult],
) -> ExpressionResult:
    facts: list[str] = []
    missing: list[str] = []
    for child in children:
        for fact in child.referenced_facts:
            if fact not in facts:
                facts.append(fact)
        for fact in child.missing_facts:
            if fact not in missing:
                missing.append(fact)
    return ExpressionResult(
        value=value,
        referenced_facts=tuple(facts),
        missing_facts=tuple(missing),
    )


def _safe_equal(left: Any, right: Any) -> TruthValue:
    if is_unknown_value(left) or is_unknown_value(right):
        return TruthValue.UNKNOWN
    return TruthValue.TRUE if left == right else TruthValue.FALSE


def _safe_compare(left: Any, right: Any, op: ExpressionOperator) -> TruthValue:
    if is_unknown_value(left) or is_unknown_value(right):
        return TruthValue.UNKNOWN
    try:
        if op == ExpressionOperator.GT:
            return TruthValue.TRUE if left > right else TruthValue.FALSE
        if op == ExpressionOperator.GTE:
            return TruthValue.TRUE if left >= right else TruthValue.FALSE
        if op == ExpressionOperator.LT:
            return TruthValue.TRUE if left < right else TruthValue.FALSE
        if op == ExpressionOperator.LTE:
            return TruthValue.TRUE if left <= right else TruthValue.FALSE
    except TypeError as exc:
        raise ExpressionValidationError(
            f"comparison types are incompatible: {type(left).__name__}, {type(right).__name__}"
        ) from exc
    raise ExpressionValidationError(f"unsupported comparison operator: {op}")


def _plain_value(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="python")
    return value


def _scope_identifiers(value: Any) -> list[str]:
    value = _plain_value(value)
    if isinstance(value, Mapping):
        for key in (
            "evaluation_scope_id",
            "scope_id",
            "object_ref",
        ):
            candidate = value.get(key)
            if isinstance(candidate, str) and candidate and candidate != "unknown":
                return [candidate]
        for key in ("evaluation_scope", "scope", "candidate"):
            if key in value:
                nested = _scope_identifiers(value[key])
                if nested:
                    return nested
        return []
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        identifiers: list[str] = []
        for item in value:
            identifiers.extend(_scope_identifiers(item))
        return identifiers
    if isinstance(value, str) and value and value != "unknown":
        return [value]
    return []


def _runtime_scope_id(
    facts: Mapping[str, Any], runtime: ExpressionRuntimeContext | None
) -> str | None:
    if runtime is not None and runtime.evaluation_scope_id:
        return runtime.evaluation_scope_id
    for path in (
        "__scope__.evaluation_scope_id",
        "scope.evaluation_scope_id",
        "scope.current_id",
        "evaluation_scope_id",
    ):
        resolution = resolve_fact_path(path, facts)
        if resolution.found and isinstance(resolution.value, str) and resolution.value:
            return resolution.value
    return None


def _relation_tokens(value: Any) -> tuple[set[str], set[str]]:
    value = _plain_value(value)
    relation_types: set[str] = set()
    relation_ids: set[str] = set()
    if isinstance(value, Mapping):
        for key in ("relation_type", "relation_types", "types"):
            item = value.get(key)
            if isinstance(item, str):
                relation_types.add(item)
            elif isinstance(item, Sequence) and not isinstance(item, (str, bytes)):
                relation_types.update(str(child) for child in item)
        for key in ("relation_id", "relation_ids", "ids"):
            item = value.get(key)
            if isinstance(item, str):
                relation_ids.add(item)
            elif isinstance(item, Sequence) and not isinstance(item, (str, bytes)):
                relation_ids.update(str(child) for child in item)
        if not relation_types and not relation_ids and "value" in value:
            return _relation_tokens(value["value"])
        return relation_types, relation_ids
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, set)):
        for item in value:
            child_types, child_ids = _relation_tokens(item)
            relation_types.update(child_types)
            relation_ids.update(child_ids)
        return relation_types, relation_ids
    if isinstance(value, (set, frozenset)):
        return _relation_tokens(list(value))
    if isinstance(value, str) and value and value != "unknown":
        # A bare string may be a relation type or a relation ID.  Matching both
        # against the graph is deterministic and still requires an actual edge.
        return {value}, {value}
    return set(), set()


def _relation_matches_scope(
    relation: Any,
    runtime: ExpressionRuntimeContext,
) -> bool:
    relation_id = getattr(relation, "relation_id", None)
    if runtime.discourse_relation_ids is not None:
        return bool(
            relation_id
            and relation_id in runtime.discourse_relation_ids
        )
    scope_refs = {
        value
        for value in (runtime.object_ref, runtime.evaluation_scope_id)
        if value
    }
    segment_ids = {str(value) for value in runtime.segment_ids if value}
    if not scope_refs and not segment_ids:
        return True
    endpoint_refs: set[str] = set()
    for attribute in ("from_fact_ref", "to_fact_ref"):
        endpoint = getattr(relation, attribute, None)
        object_ref = getattr(endpoint, "object_ref", None)
        if object_ref:
            endpoint_refs.add(str(object_ref))
    for attribute in ("from_ref", "to_ref"):
        endpoint = getattr(relation, attribute, None) or {}
        if isinstance(endpoint, Mapping) and endpoint.get("object_ref"):
            endpoint_refs.add(str(endpoint["object_ref"]))
    span_refs = {
        str(value)
        for value in getattr(relation, "relation_scope_span_refs", ())
    }
    return bool(
        scope_refs.intersection(endpoint_refs)
        or segment_ids.intersection(span_refs)
    )


def _evaluate_same_scope(
    resolution: FactResolution,
    facts: Mapping[str, Any],
    runtime: ExpressionRuntimeContext | None,
) -> tuple[TruthValue, tuple[str, ...]]:
    if resolution.unknown:
        return TruthValue.UNKNOWN, ()
    scope_id = _runtime_scope_id(facts, runtime)
    if scope_id is None:
        return TruthValue.UNKNOWN, ("__scope__.evaluation_scope_id",)
    identifiers = _scope_identifiers(resolution.value)
    if not identifiers:
        return TruthValue.UNKNOWN, ()
    return (
        TruthValue.TRUE
        if all(identifier == scope_id for identifier in identifiers)
        else TruthValue.FALSE,
        (),
    )


def _evaluate_relation_exists(
    resolution: FactResolution,
    runtime: ExpressionRuntimeContext | None,
) -> TruthValue:
    if resolution.unknown or runtime is None or not runtime.discourse_relations:
        return TruthValue.UNKNOWN
    relation_types, relation_ids = _relation_tokens(resolution.value)
    if not relation_types and not relation_ids:
        return TruthValue.UNKNOWN
    for relation in runtime.discourse_relations:
        if not _relation_matches_scope(relation, runtime):
            continue
        relation_type = str(getattr(relation, "relation_type", ""))
        relation_id = str(getattr(relation, "relation_id", ""))
        if relation_type in relation_types or relation_id in relation_ids:
            return TruthValue.TRUE
    return TruthValue.FALSE


def _collection_count(value: Any) -> int | None:
    if is_unknown_value(value):
        return None
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return len(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return int(value)
    raise ExpressionValidationError("count operators require an array or number fact")


def _as_datetime(value: Any) -> datetime | None:
    if is_unknown_value(value):
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ExpressionValidationError(f"invalid datetime value: {value!r}") from exc
    raise ExpressionValidationError("time operators require datetime or ISO string values")


def evaluate_expression(
    expression: ExpressionAST,
    facts: Mapping[str, Any],
    *,
    runtime: ExpressionRuntimeContext | None = None,
) -> ExpressionResult:
    validate_expression_ast(expression)
    op = ExpressionOperator(expression.op)
    if op in {ExpressionOperator.AND, ExpressionOperator.OR}:
        children = [
            evaluate_expression(argument, facts, runtime=runtime)
            for argument in expression.args
        ]
        if op == ExpressionOperator.AND:
            if any(child.value == TruthValue.FALSE for child in children):
                value = TruthValue.FALSE
            elif any(child.value == TruthValue.UNKNOWN for child in children):
                value = TruthValue.UNKNOWN
            else:
                value = TruthValue.TRUE
        else:
            if any(child.value == TruthValue.TRUE for child in children):
                value = TruthValue.TRUE
            elif any(child.value == TruthValue.UNKNOWN for child in children):
                value = TruthValue.UNKNOWN
            else:
                value = TruthValue.FALSE
        return _merge_result(value, children)
    if op == ExpressionOperator.NOT:
        child = evaluate_expression(expression.args[0], facts, runtime=runtime)
        value = {
            TruthValue.TRUE: TruthValue.FALSE,
            TruthValue.FALSE: TruthValue.TRUE,
            TruthValue.UNKNOWN: TruthValue.UNKNOWN,
        }[child.value]
        return _merge_result(value, [child])

    assert expression.fact is not None
    resolution = resolve_fact_path(expression.fact, facts)
    missing = (
        (expression.fact,)
        if not resolution.found or resolution.unknown
        else ()
    )
    if op == ExpressionOperator.SAME_SCOPE:
        value, scope_missing = _evaluate_same_scope(
            resolution, facts, runtime
        )
        return ExpressionResult(
            value=value,
            referenced_facts=(expression.fact,),
            missing_facts=tuple(sorted({*missing, *scope_missing})),
        )
    if op == ExpressionOperator.RELATION_EXISTS:
        return ExpressionResult(
            value=_evaluate_relation_exists(resolution, runtime),
            referenced_facts=(expression.fact,),
            missing_facts=missing,
        )
    if op == ExpressionOperator.EXISTS:
        if resolution.unknown:
            value = TruthValue.UNKNOWN
        elif isinstance(resolution.value, (list, tuple, set, dict, str)):
            value = TruthValue.TRUE if bool(resolution.value) else TruthValue.FALSE
        else:
            value = to_truth(resolution.value)
        return ExpressionResult(
            value=value,
            referenced_facts=(expression.fact,),
            missing_facts=missing,
        )
    if op == ExpressionOperator.ABSENT:
        if not resolution.found or resolution.unknown:
            value = TruthValue.UNKNOWN
        else:
            value = (
                TruthValue.TRUE
                if is_unknown_value(resolution.value)
                or resolution.value is False
                or resolution.value == ""
                or resolution.value in (None, [], {}, ())
                else TruthValue.FALSE
            )
        return ExpressionResult(
            value=value,
            referenced_facts=(expression.fact,),
            missing_facts=missing,
        )
    if op in {ExpressionOperator.EQ, ExpressionOperator.NEQ}:
        value = _safe_equal(resolution.value, expression.value)
        if resolution.unknown:
            value = TruthValue.UNKNOWN
        elif op == ExpressionOperator.NEQ and value != TruthValue.UNKNOWN:
            value = TruthValue.TRUE if value == TruthValue.FALSE else TruthValue.FALSE
        return ExpressionResult(
            value=value,
            referenced_facts=(expression.fact,),
            missing_facts=missing,
        )
    if op == ExpressionOperator.IN:
        assert isinstance(expression.value, list)
        if resolution.unknown:
            value = TruthValue.UNKNOWN
        elif isinstance(resolution.value, Sequence) and not isinstance(
            resolution.value, (str, bytes)
        ):
            value = (
                TruthValue.TRUE
                if any(item in expression.value for item in resolution.value)
                else TruthValue.FALSE
            )
        else:
            value = TruthValue.TRUE if resolution.value in expression.value else TruthValue.FALSE
        return ExpressionResult(
            value=value,
            referenced_facts=(expression.fact,),
            missing_facts=missing,
        )
    if op == ExpressionOperator.MEMBER:
        if resolution.unknown:
            value = TruthValue.UNKNOWN
        elif not isinstance(resolution.value, Sequence) or isinstance(
            resolution.value, (str, bytes)
        ):
            raise ExpressionValidationError("member requires an array fact")
        else:
            value = (
                TruthValue.TRUE
                if expression.value in resolution.value
                else TruthValue.FALSE
            )
        return ExpressionResult(
            value=value,
            referenced_facts=(expression.fact,),
            missing_facts=missing,
        )
    if op in {
        ExpressionOperator.GT,
        ExpressionOperator.GTE,
        ExpressionOperator.LT,
        ExpressionOperator.LTE,
    }:
        value = _safe_compare(resolution.value, expression.value, op)
        if resolution.unknown:
            value = TruthValue.UNKNOWN
        return ExpressionResult(
            value=value,
            referenced_facts=(expression.fact,),
            missing_facts=missing,
        )
    if op in {
        ExpressionOperator.COUNT_EQ,
        ExpressionOperator.COUNT_GE,
        ExpressionOperator.COUNT_LE,
    }:
        count = _collection_count(resolution.value)
        if count is None or expression.threshold is None:
            value = TruthValue.UNKNOWN
        elif op == ExpressionOperator.COUNT_EQ:
            value = TruthValue.TRUE if count == expression.threshold else TruthValue.FALSE
        elif op == ExpressionOperator.COUNT_GE:
            value = TruthValue.TRUE if count >= expression.threshold else TruthValue.FALSE
        else:
            value = TruthValue.TRUE if count <= expression.threshold else TruthValue.FALSE
        return ExpressionResult(
            value=value,
            referenced_facts=(expression.fact,),
            missing_facts=missing,
        )
    if op in {ExpressionOperator.TIME_BEFORE, ExpressionOperator.TIME_AFTER}:
        left = _as_datetime(resolution.value)
        right = _as_datetime(expression.value)
        if left is None or right is None:
            value = TruthValue.UNKNOWN
        elif op == ExpressionOperator.TIME_BEFORE:
            value = TruthValue.TRUE if left < right else TruthValue.FALSE
        else:
            value = TruthValue.TRUE if left > right else TruthValue.FALSE
        return ExpressionResult(
            value=value,
            referenced_facts=(expression.fact,),
            missing_facts=missing,
        )
    raise ExpressionValidationError(f"unsupported expression operator: {op}")


def row_matches(
    expression: ExpressionAST,
    facts: Mapping[str, Any],
    *,
    runtime: ExpressionRuntimeContext | None = None,
) -> bool:
    return (
        evaluate_expression(expression, facts, runtime=runtime).value
        == TruthValue.TRUE
    )


def build_expression_schema() -> dict[str, Any]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "pol2-v6-expression-v1",
        **ExpressionAST.model_json_schema(mode="serialization"),
    }

