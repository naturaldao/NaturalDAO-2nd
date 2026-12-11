from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, model_validator

from ..runtime_assets import default_runtime_root
from .contracts import (
    EvaluationScopeKind,
    V6Model,
)
from .feature_manifest import (
    CrossScopeAggregationMode,
    ExpressionAST,
    FeatureValence,
)


ROOT = default_runtime_root()
ATOM_SPEC_DIR = ROOT / "rules/v6/atom_specs"


class AtomFactSpec(V6Model):
    fact_id: str = Field(min_length=1)
    extractor: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)


class AtomRowSpec(V6Model):
    row_id: str = Field(min_length=1)
    row_type: Literal["NA", "P", "N", "U", "C", "D"]
    when: ExpressionAST
    outcome: Literal[
        "present",
        "not_present",
        "unknown",
        "not_applicable",
        "not_covered",
    ]
    review: bool
    conflict_code: str | None = None

    @model_validator(mode="after")
    def _row_consistency(self) -> "AtomRowSpec":
        expected = {
            "NA": "not_applicable",
            "P": "present",
            "N": "not_present",
            "U": "unknown",
            "C": "unknown",
            "D": "not_covered",
        }[self.row_type]
        if self.outcome != expected:
            raise ValueError("row_type and outcome are inconsistent")
        if self.row_type == "C":
            if not self.review or not self.conflict_code:
                raise ValueError("conflict rows require review and conflict_code")
        return self


class AtomSpec(V6Model):
    feature_id: str = Field(pattern=r"^ATOM-[A-Z0-9-]+$")
    family_id: str = Field(pattern=r"^FAMILY-[A-Z0-9-]+$")
    scope: EvaluationScopeKind
    aggregation: CrossScopeAggregationMode
    valence: FeatureValence
    definition: str = Field(min_length=1)
    not_judged: list[str] = Field(min_length=1)
    boundary_conditions: list[str] = Field(min_length=3)
    theory_anchor: str = Field(min_length=1)
    hold: bool = False
    hold_scope_facts: list[str] = Field(default_factory=list)
    hold_scope_terms: list[str] = Field(default_factory=list)
    facts: list[AtomFactSpec] = Field(min_length=1)
    rows: list[AtomRowSpec] = Field(min_length=6)

    @model_validator(mode="after")
    def _unique_ids(self) -> "AtomSpec":
        fact_ids = [item.fact_id for item in self.facts]
        row_ids = [item.row_id for item in self.rows]
        if len(fact_ids) != len(set(fact_ids)):
            raise ValueError("atom fact ids must be unique")
        scope_fact_ids = self.hold_scope_facts
        if len(scope_fact_ids) != len(set(scope_fact_ids)):
            raise ValueError("atom hold scope fact ids must be unique")
        unknown_scope_facts = sorted(set(scope_fact_ids) - set(fact_ids))
        if unknown_scope_facts:
            raise ValueError(
                "atom hold scope facts must be declared atom facts: "
                + ", ".join(unknown_scope_facts)
            )
        scope_terms = [item.strip().casefold() for item in self.hold_scope_terms]
        if any(not item for item in scope_terms):
            raise ValueError("atom hold scope terms must not be blank")
        if len(scope_terms) != len(set(scope_terms)):
            raise ValueError("atom hold scope terms must be unique")
        if len(row_ids) != len(set(row_ids)):
            raise ValueError("atom row ids must be unique")
        return self


class AtomSpecDocument(V6Model):
    schema_version: Literal["pol2-v6-atom-spec-v1"]
    atoms: list[AtomSpec] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_features(self) -> "AtomSpecDocument":
        feature_ids = [item.feature_id for item in self.atoms]
        if len(feature_ids) != len(set(feature_ids)):
            raise ValueError("atom feature ids must be unique")
        return self


def _facts_in_expression(expression: ExpressionAST) -> set[str]:
    facts = {expression.fact} if expression.fact else set()
    for argument in expression.args:
        facts.update(_facts_in_expression(argument))
    return facts


def _normalize_atom(atom: AtomSpec) -> AtomSpec:
    prefix = atom.facts[0].fact_id.split(".", 1)[0]
    out_of_domain_fact = f"{prefix}.out_of_domain"
    uses_out_of_domain = any(
        "out_of_domain" in _facts_in_expression(row.when)
        for row in atom.rows
    )
    facts = list(atom.facts)
    if uses_out_of_domain and not any(
        fact.fact_id == out_of_domain_fact for fact in facts
    ):
        facts.append(
            AtomFactSpec(
                fact_id=out_of_domain_fact,
                extractor="out_of_domain",
                params={},
            )
        )

    def rewrite(expression: ExpressionAST) -> ExpressionAST:
        fact = expression.fact
        if fact == "out_of_domain":
            fact = out_of_domain_fact
        if str(expression.op) == "not" and fact:
            return expression.model_copy(
                update={
                    "fact": None,
                    "args": [ExpressionAST(op="exists", fact=fact)],
                }
            )
        return expression.model_copy(
            update={
                "fact": fact,
                "args": [
                    rewrite(argument) for argument in expression.args
                ],
            }
        )

    return atom.model_copy(
        update={
            "facts": facts,
            "rows": [
                row.model_copy(update={"when": rewrite(row.when)})
                for row in atom.rows
            ],
        }
    )


def load_atom_specs(
    directory: str | Path | None = None,
) -> dict[str, AtomSpec]:
    spec_dir = Path(directory or ATOM_SPEC_DIR)
    specs: dict[str, AtomSpec] = {}
    for path in sorted(spec_dir.glob("*.yaml")):
        document = AtomSpecDocument.model_validate(
            yaml.safe_load(path.read_text(encoding="utf-8"))
        )
        for atom in document.atoms:
            atom = _normalize_atom(atom)
            if atom.feature_id in specs:
                raise ValueError(
                    f"duplicate atom feature_id across spec files: {atom.feature_id}"
                )
            specs[atom.feature_id] = atom
    if not specs:
        raise ValueError(f"no atom specs found in {spec_dir}")
    return specs


def active_atom_feature_ids(
    directory: str | Path | None = None,
) -> frozenset[str]:
    return frozenset(
        feature_id
        for feature_id, spec in load_atom_specs(directory).items()
        if not spec.hold
    )


def held_atom_feature_ids(
    directory: str | Path | None = None,
) -> frozenset[str]:
    return frozenset(
        feature_id
        for feature_id, spec in load_atom_specs(directory).items()
        if spec.hold
    )
