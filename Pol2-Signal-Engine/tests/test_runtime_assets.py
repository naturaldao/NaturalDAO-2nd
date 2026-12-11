from __future__ import annotations

import shutil
from pathlib import Path

from pol2_ir import runtime_assets
from pol2_ir.coverage_resolver import load_coverage_registry
from pol2_ir.hard_boundary import load_hard_boundary_pack
from pol2_ir.production_scope import load_production_scope
from pol2_ir.review_queue import ReviewQueuePolicy


ROOT = Path(__file__).resolve().parents[1]


def test_source_checkout_runtime_root_is_repository_root() -> None:
    assert not runtime_assets.PACKAGED_RUNTIME_ROOT.is_dir()
    assert runtime_assets.default_runtime_root() == ROOT


def test_default_runtime_loaders_use_packaged_asset_layout(tmp_path, monkeypatch) -> None:
    packaged_root = tmp_path / "runtime_assets"
    for directory in ("config", "rules", "fixtures"):
        shutil.copytree(ROOT / directory, packaged_root / directory)
    monkeypatch.setattr(runtime_assets, "PACKAGED_RUNTIME_ROOT", packaged_root)

    scope = load_production_scope()
    registry = load_coverage_registry()
    hard_boundary = load_hard_boundary_pack()
    review_policy = ReviewQueuePolicy.load()

    assert runtime_assets.default_runtime_root() == packaged_root
    assert scope.rule_registry_path == "rules/v0_7/rule_registry_v5_runtime.yaml"
    assert len(registry.rules) == 30
    assert not registry.errors
    assert hard_boundary.pack.version == "1.1.0"
    assert review_policy.sla_minutes["critical"] > 0


def test_runtime_asset_resolution_preserves_absolute_paths(tmp_path) -> None:
    requested = tmp_path / "config" / "example.json"

    assert runtime_assets.resolve_runtime_path(requested) == requested
    assert runtime_assets.resolve_runtime_path("config/example.json", root=tmp_path) == requested
