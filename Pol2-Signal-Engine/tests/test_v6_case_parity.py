from __future__ import annotations

import shutil

import pytest

from scripts.run_v6_case_parity import run_case_parity


pytestmark = pytest.mark.skipif(
    shutil.which("swipl") is None,
    reason="SWI-Prolog is optional and required only for parity checks",
)


def test_native_python_and_swi_case_aggregation_match() -> None:
    report = run_case_parity()
    assert report["status"] == "passed", report
    assert report["features"] == 3
    assert report["scenarios_per_feature"] == 15
    assert report["comparisons"] == 45
    assert report["mismatches"] == []
