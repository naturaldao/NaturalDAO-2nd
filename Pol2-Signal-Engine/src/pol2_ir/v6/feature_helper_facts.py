from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from ..runtime_assets import default_runtime_root
from .feature_manifest import load_decision_table


ROOT = default_runtime_root()
TABLE_DIR = ROOT / "rules/v6/tables"

EXTRA_HELPER_FACT_TYPES = {
    "coercive.repeated_pattern": "integer",
    "harm.event_asserted": "boolean",
    "harm.harmful_outcome_exists": "boolean",
    "harm.harmful_outcome_count": "integer",
    "harm.visible_outcome_count": "integer",
    "harm.harmful_outcomes_all": "boolean",
    "harm.harmful_outcomes_count_ge_one": "boolean",
    "harm.view_unknown": "boolean",
    "honesty.view_unknown": "boolean",
    "violent.dependency_unknown": "boolean",
    "violent.defense_partial": "boolean",
    "violent.defense_unknown": "boolean",
    "violent.legal_boundary_unknown": "boolean",
}


def collect_table_helper_facts() -> list[str]:
    facts: set[str] = set()
    for path in sorted(TABLE_DIR.glob("*.yaml")):
        table = load_decision_table(path)
        for row in table.rows:
            assert row.when is not None

            def walk(expression) -> None:
                if expression.fact:
                    facts.add(expression.fact)
                for argument in expression.args:
                    walk(argument)

            walk(row.when)
    return sorted(facts)


def collect_helper_facts() -> list[str]:
    return sorted({*collect_table_helper_facts(), *EXTRA_HELPER_FACT_TYPES})


def helper_fact_type(fact: str) -> str:
    return EXTRA_HELPER_FACT_TYPES.get(fact, "boolean")


def build_helper_fact_schema(helper_facts: list[str]) -> dict[str, Any]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for fact in helper_facts:
        namespace, field = fact.split(".", 1)
        grouped[namespace].append(field)
    definitions: dict[str, Any] = {
        "date_time": {"type": "string", "format": "date-time"},
        "feature_helper_facts": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                **{
                    namespace: {"$ref": f"#/$defs/{namespace}_helpers"}
                    for namespace in sorted(grouped)
                },
                "known_at": {"$ref": "#/$defs/date_time"},
                "evidence_refs": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": [*sorted(grouped), "known_at", "evidence_refs"],
        },
    }
    for namespace, fields in sorted(grouped.items()):
        definitions[f"{namespace}_helpers"] = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                **{
                    field: {
                        "type": helper_fact_type(f"{namespace}.{field}")
                    }
                    for field in sorted(fields)
                },
                "known_at": {"$ref": "#/$defs/date_time"},
                "evidence_refs": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": [*sorted(fields), "known_at", "evidence_refs"],
        }
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$id": "pol2-v6-feature-helper-facts-v1",
        "$ref": "#/$defs/feature_helper_facts",
        "$defs": definitions,
    }


def helper_fact_dictionary_entries(helper_facts: list[str]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for fact in helper_facts:
        namespace = fact.split(".", 1)[0]
        count_fact = fact == "coercive.repeated_pattern"
        entries.append(
            {
                "fact_id": f"derived.helper.{fact}",
                "selector": f"ref(feature_helper_facts, field=$.{fact})",
                "type": helper_fact_type(fact),
                "cardinality": "one",
                "quantifier": "count_ge" if count_fact else "exists",
                **({"count_threshold": 2} if count_fact else {}),
                "source_layer": "auxiliary_derivation",
                "required": True,
                "missing_policy": "unknown",
                "conflict_policy": "to_unknown",
                "evidence_threshold": "present",
                "known_at_gate": "evidence_cutoff",
                "known_at_selector": (
                    f"ref(feature_helper_facts, field=$.{namespace}.known_at)"
                ),
                "effective_at_selector": (
                    f"ref(feature_helper_facts, field=$.{namespace}.known_at)"
                ),
                "effective_at_null_fallback": "unknown",
                "legal_stages": [
                    "normalization",
                    "projection",
                    "feature_evaluation",
                ],
                "supported_stages": ["feature_evaluation"],
                "description": (
                    f"Derived G5 helper fact {fact}; generated deterministically "
                    "from gated typed observations."
                ),
            }
        )
    return entries
