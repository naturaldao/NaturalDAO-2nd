from __future__ import annotations

from pathlib import Path


SOURCE_TREE_ROOT = Path(__file__).resolve().parents[2]
PACKAGED_RUNTIME_ROOT = Path(__file__).resolve().with_name("runtime_assets")


def default_runtime_root() -> Path:
    """Return the root that owns packaged runtime config, rules, and fixtures."""

    if PACKAGED_RUNTIME_ROOT.is_dir():
        return PACKAGED_RUNTIME_ROOT
    return SOURCE_TREE_ROOT


def is_packaged_runtime() -> bool:
    """Return whether code is running from an installed runtime asset bundle."""

    return PACKAGED_RUNTIME_ROOT.is_dir()


def resolve_runtime_path(
    path: str | Path,
    *,
    root: str | Path | None = None,
) -> Path:
    """Resolve a runtime asset path against an explicit or default asset root."""

    requested = Path(path).expanduser()
    if requested.is_absolute():
        return requested
    base = Path(root).expanduser() if root is not None else default_runtime_root()
    return (base / requested).resolve()
