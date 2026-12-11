from pathlib import Path
import re

import yaml


ROOT = Path(__file__).resolve().parents[1]


def test_ci_runs_the_public_test_whitelist_and_wheel_build():
    workflow = yaml.safe_load(
        (ROOT / ".github" / "workflows" / "test.yml").read_text(encoding="utf-8")
    )
    steps = workflow["jobs"]["test"]["steps"]
    commands = [step.get("run") for step in steps if isinstance(step, dict)]
    command_text = "\n".join(command for command in commands if isinstance(command, str))

    assert "uv lock --check" in commands
    assert "uv run python scripts/build_sbom.py --out /tmp/sbom.cdx.json" in commands
    assert "uv build --wheel" in commands
    assert (
        "uv run python scripts/audit_wheel_assets.py dist/pol2_ir-*.whl"
        in commands
    )
    assert all(command.strip() != "uv run pytest -q" for command in commands if command)

    listed_tests = set(re.findall(r"tests/test_[A-Za-z0-9_]+\.py", command_text))
    assert {
        "tests/test_ci_workflow.py",
        "tests/test_runtime_assets.py",
        "tests/test_wheel_assets.py",
        "tests/test_v6_demo_server.py",
    } <= listed_tests
    assert listed_tests.isdisjoint(
        {
            "tests/test_v6_holdout_gate.py",
            "tests/test_v6_real_batch_audit.py",
            "tests/test_v6_release_holdout_v2.py",
        }
    )
    for forbidden in ("fixtures/v6/real_batch", "release_dataset", "logs/", "/Users/", "/home/"):
        assert forbidden not in command_text
    assert "swipl" not in command_text
    assert "pol2ir theory validate" not in command_text

    action_uses = [
        step.get("uses")
        for step in steps
        if isinstance(step, dict) and step.get("uses")
    ]
    assert action_uses
    for use in action_uses:
        assert re.search(r"@[0-9a-f]{40}(?:\s|$)", use), use
