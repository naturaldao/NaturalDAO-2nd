from __future__ import annotations

import math
import time
from typing import Any

from .engine import EuclidEngine, prolog_available
from .ir import compile_case_ir


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    if not ordered:
        raise ValueError("at least one measurement is required")
    index = max(0, min(len(ordered) - 1, math.ceil(percentile * len(ordered)) - 1))
    return round(ordered[index], 6)


def _measure_backend(compiled, backend: str, iterations: int) -> dict[str, Any]:
    engine = EuclidEngine(backend)
    check = engine.check(compiled)
    if not check.valid:
        return {
            "executed": False,
            "error_codes": [item.get("type") for item in check.errors],
        }
    engine.reason(compiled)
    samples: list[float] = []
    for _ in range(iterations):
        started = time.perf_counter()
        result = engine.reason(compiled)
        samples.append((time.perf_counter() - started) * 1000)
    return {
        "executed": True,
        "solutions": len(result.solutions),
        "iterations": iterations,
        "p50_ms": _percentile(samples, 0.50),
        "p95_ms": _percentile(samples, 0.95),
        "max_ms": round(max(samples), 6),
        "meets_100ms_target": _percentile(samples, 0.95) < 100.0,
    }


def run_engine_benchmark(
    *,
    fact_count: int = 500,
    rule_count: int = 100,
    iterations: int = 20,
) -> dict[str, Any]:
    if fact_count < 1 or rule_count < 1 or iterations < 1:
        raise ValueError("fact_count, rule_count and iterations must be positive")
    facts = [f"item_0(v{index})" for index in range(fact_count)]
    rules = [
        f"derived_{index}($x) IF item_0($x) # rule: BENCH-{index:03d}"
        for index in range(rule_count)
    ]
    compiled = compile_case_ir(
        case_id="benchmark",
        relation_presence="present",
        facts=[],
        extra_facts=facts,
        rules=rules,
        query=f"derived_{rule_count - 1}(v0)",
    )
    return {
        "schema_version": "engine-benchmark-v1",
        "fact_count": fact_count,
        "rule_count": rule_count,
        "compiled_bytes": len(compiled.source.encode("utf-8")),
        "target_p95_ms": 100.0,
        "backends": {
            "native": _measure_backend(compiled, "native", iterations),
            "prolog": (
                _measure_backend(compiled, "prolog", iterations)
                if prolog_available()
                else {
                    "executed": False,
                    "error_codes": ["E_PROLOG_UNAVAILABLE"],
                }
            ),
        },
    }
