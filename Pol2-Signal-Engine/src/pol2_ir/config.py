from dataclasses import dataclass
from pathlib import Path
import os


@dataclass(frozen=True)
class Paths:
    root: Path
    theory: Path
    matrices: Path
    extraction: Path
    pilot: Path
    gold: Path
    rules: Path
    schemas: Path
    artifacts: Path


def get_paths(root: str | Path | None = None) -> Paths:
    root_path = Path(root or os.environ.get("POL2IR_ROOT", Path.cwd())).resolve()
    return Paths(
        root=root_path,
        theory=root_path / "data" / "theory",
        matrices=root_path / "data" / "theory" / "matrices",
        extraction=root_path / "data" / "theory" / "extraction",
        pilot=root_path / "data" / "pilot",
        gold=root_path / "data" / "gold",
        rules=root_path / "rules",
        schemas=root_path / "rules" / "schemas",
        artifacts=root_path / "artifacts" / "theory",
    )


THEORY_VERSION = "v0.5"
CASE_TYPE_RULE_IDS = ("POL2-NEUTRAL-001", "POL2-RELUNKNOWN-001")
