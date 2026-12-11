from __future__ import annotations

import tomllib
import zipfile
from pathlib import Path

from scripts.audit_wheel_assets import audit_wheel_assets


def test_wheel_asset_audit_checks_every_packaged_runtime_file(tmp_path) -> None:
    source = tmp_path / "source"
    (source / "config").mkdir(parents=True)
    (source / "rules" / "schemas").mkdir(parents=True)
    (source / "fixtures" / "theory").mkdir(parents=True)
    (source / "config" / "production_scope.json").write_text("{}\n", encoding="utf-8")
    (source / "rules" / "schemas" / "example.json").write_text("{}\n", encoding="utf-8")
    (source / "fixtures" / "theory" / "cases.jsonl").write_text("{}\n", encoding="utf-8")

    wheel = tmp_path / "pol2_ir-test.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        for relative in (
            "config/production_scope.json",
            "rules/schemas/example.json",
            "fixtures/theory/cases.jsonl",
        ):
            archive.write(source / relative, f"pol2_ir/runtime_assets/{relative}")

    report = audit_wheel_assets(wheel, root=source)

    assert report["ok"] is True
    assert report["expected_asset_count"] == 3
    assert report["missing"] == []
    assert report["mismatched"] == []
    assert report["forbidden"] == []


def test_wheel_asset_audit_rejects_missing_and_changed_assets(tmp_path) -> None:
    source = tmp_path / "source"
    (source / "config").mkdir(parents=True)
    (source / "config" / "one.json").write_text("{}\n", encoding="utf-8")
    (source / "config" / "two.json").write_text("{}\n", encoding="utf-8")

    wheel = tmp_path / "pol2_ir-test.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("pol2_ir/runtime_assets/config/one.json", "changed\n")

    report = audit_wheel_assets(wheel, root=source)

    assert report["ok"] is False
    assert report["mismatched"] == ["pol2_ir/runtime_assets/config/one.json"]
    assert report["missing"] == ["pol2_ir/runtime_assets/config/two.json"]


def test_wheel_asset_audit_rejects_holdout_and_release_datasets(tmp_path) -> None:
    source = tmp_path / "source"
    (source / "config").mkdir(parents=True)
    (source / "fixtures" / "v6" / "release_dataset_v2").mkdir(parents=True)
    (source / "config" / "safe.json").write_text("{}\n", encoding="utf-8")
    (source / "fixtures" / "v6" / "release_dataset_v2" / "holdout.jsonl").write_text(
        '{"secret": true}\n',
        encoding="utf-8",
    )

    wheel = tmp_path / "pol2_ir-test.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.write(source / "config" / "safe.json", "pol2_ir/runtime_assets/config/safe.json")
        archive.write(
            source / "fixtures" / "v6" / "release_dataset_v2" / "holdout.jsonl",
            "pol2_ir/runtime_assets/fixtures/v6/release_dataset_v2/holdout.jsonl",
        )

    report = audit_wheel_assets(wheel, root=source)

    assert report["ok"] is False
    assert report["expected_asset_count"] == 1
    assert report["missing"] == []
    assert report["mismatched"] == []
    assert report["forbidden"] == [
        "pol2_ir/runtime_assets/fixtures/v6/release_dataset_v2/holdout.jsonl"
    ]
    assert report["errors"] == ["wheel contains 1 forbidden holdout assets"]


def test_wheel_asset_audit_does_not_require_internal_reports(tmp_path) -> None:
    source = tmp_path / "source"
    (source / "config").mkdir(parents=True)
    (source / "reports" / "v6").mkdir(parents=True)
    (source / "config" / "safe.json").write_text("{}\n", encoding="utf-8")
    (source / "reports" / "v6" / "internal.md").write_text(
        "internal report\n", encoding="utf-8"
    )

    wheel = tmp_path / "pol2_ir-test.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.write(
            source / "config" / "safe.json",
            "pol2_ir/runtime_assets/config/safe.json",
        )

    report = audit_wheel_assets(wheel, root=source)

    assert report["ok"] is True
    assert report["expected_asset_count"] == 1
    assert report["missing"] == []


def test_wheel_force_include_contains_only_contract_reports() -> None:
    project = tomllib.loads(
        (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(
            encoding="utf-8"
        )
    )
    force_include = project["tool"]["hatch"]["build"]["targets"]["wheel"][
        "force-include"
    ]

    assert {
        source for source in force_include if source.startswith("reports/")
    } == {
        "reports/v6/G2A_04R_PROJECTION_RUNTIME_REPORT.md",
        "reports/v6/G3B_THREE_SLICE_CLOSURE_REPORT.md",
        "reports/v6/G6_END_TO_END_REPORT.md",
    }
