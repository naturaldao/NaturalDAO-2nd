from __future__ import annotations

import shutil

import pytest

from scripts.run_v6_parity import run_parity


pytestmark = pytest.mark.skipif(
    shutil.which("swipl") is None,
    reason="SWI-Prolog is optional and required only for parity checks",
)


def test_native_python_and_swi_row_semantics_match_for_36_active_atoms() -> None:
    report = run_parity()
    assert report["status"] == "passed", report
    assert report["activated_atoms"] == 36
    assert report["fixture_count"] == 328
    assert report["python_true_rows"] == report["swipl_true_rows"]
    assert report["missing_in_swipl"] == []
    assert report["extra_in_swipl"] == []
