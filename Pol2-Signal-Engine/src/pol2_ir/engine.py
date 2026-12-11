from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

from euclid_mcp.engine import execute
from euclid_mcp.language import parse
from euclid_mcp.models import KB
from euclid_mcp.validation import run_check_kb

from .ir import CompiledKB


@dataclass(frozen=True)
class EngineResult:
    backend: str
    query: str
    solutions: list[dict]
    valid: bool
    errors: list[dict]


def active_backend() -> str:
    requested = os.environ.get("EUCLID_BACKEND", "auto").strip().lower()
    if requested == "auto":
        return "prolog" if shutil.which("swipl") else "native"
    return requested


def prolog_available() -> bool:
    return shutil.which("swipl") is not None


class EuclidEngine:
    def __init__(self, backend: str | None = None, *, timeout: int = 30):
        self.backend = backend or active_backend()
        self.timeout = max(1, int(timeout))
        if self.backend == "prolog" and not prolog_available():
            raise RuntimeError("EUCLID_BACKEND=prolog requested, but swipl is not on PATH")

    def check(self, compiled: CompiledKB) -> EngineResult:
        source = compiled.source
        if compiled.query:
            source = f"{source}\n? {compiled.query}"
        result = run_check_kb(source)
        errors = [e.model_dump() for e in result.errors]
        return EngineResult(
            backend=self.backend,
            query=compiled.query or "",
            solutions=[],
            valid=bool(result.valid),
            errors=errors,
        )

    def reason(self, compiled: CompiledKB, query: str | None = None) -> EngineResult:
        query = query or compiled.query
        if not query:
            raise ValueError("query is required")
        kb = parse(compiled.source)
        kb.query = query
        old = os.environ.get("EUCLID_BACKEND")
        os.environ["EUCLID_BACKEND"] = self.backend
        try:
            solutions = execute(compiled.source, kb, timeout=self.timeout)
        finally:
            if old is None:
                os.environ.pop("EUCLID_BACKEND", None)
            else:
                os.environ["EUCLID_BACKEND"] = old
        return EngineResult(
            backend=self.backend,
            query=query,
            solutions=[solution.model_dump() for solution in solutions],
            valid=True,
            errors=[],
        )


def parse_solution_case_types(result: EngineResult) -> list[str]:
    values: list[str] = []
    for solution in result.solutions:
        substitutions = solution.get("substitutions", {})
        if "$type" in substitutions:
            values.append(str(substitutions["$type"]))
        elif "type" in substitutions:
            values.append(str(substitutions["type"]))
    return list(dict.fromkeys(values))
