from __future__ import annotations

import copy
import json
import subprocess
import tomllib
import zipfile
from pathlib import Path
from typing import Any, Callable, Mapping

import pytest

import pol2_ir.v6.release_evidence as release_evidence
from pol2_ir.io import canonical_json, sha256_file, sha256_text
from pol2_ir.v6.release_evidence import (
    CandidateBuildError,
    ReleaseEvidenceError,
    build_candidate_manifest,
    build_hold_release_manifest,
    collect_tree_binding,
    read_git_state,
    require_clean_worktree,
    validate_hold_release_manifest,
    validate_tree_binding,
    verify_candidate_manifest,
)
from scripts.build_v6_wp10_release_report import _six_state_coverage


ROOT = Path(__file__).resolve().parents[1]


def test_every_decision_table_covers_six_states_with_fixtures() -> None:
    report = _six_state_coverage(ROOT)
    assert report["status"] == "PASS"
    assert report["table_count"] == 38
    assert report["row_count"] == 342
    assert report["all_tables_cover_all_six_states"] is True
    assert report["all_rows_have_fixture"] is True


def _git(root: Path, *arguments: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *arguments],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def _init_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(root, "config", "user.email", "wp10@example.invalid")
    _git(root, "config", "user.name", "WP10 Test")
    (root / "README.md").write_text("clean\n", encoding="utf-8")
    _git(root, "add", "README.md")
    _git(root, "commit", "-q", "-m", "clean")
    return root


def _write_wheel(path: Path) -> None:
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "pol2_ir-0.1.0.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: pol2-ir\nVersion: 0.1.0\n",
        )
        for relative in (
            "src/pol2_ir/v6/policy_adapter.py",
            "src/pol2_ir/v6/release_evidence.py",
        ):
            member = relative.removeprefix("src/")
            archive.write(ROOT / relative, member)


def _write_sbom(path: Path, lockfile: Path) -> None:
    payload = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {"type": "application", "name": "pol2-ir"},
            "properties": [
                {"name": "uv-lock:sha256", "value": sha256_file(lockfile)},
            ],
        },
        "components": [
            {
                "type": "library",
                "bom-ref": "pkg:pypi/pydantic@2.12.5",
                "name": "pydantic",
                "version": "2.12.5",
            }
        ],
    }
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _write_mini_holdout(
    tmp_path: Path,
    candidate_id: str,
    *,
    holdout_case_ids: tuple[str, ...] = ("hold-1",),
) -> Path:
    data_dir = tmp_path / "holdout"
    data_dir.mkdir()
    development = data_dir / "development.jsonl"
    holdout = data_dir / "holdout.jsonl"
    development.write_text('{"case_id":"dev-1","split":"development"}\n', encoding="utf-8")
    holdout.write_text(
        "".join(
            json.dumps({"case_id": case_id, "split": "holdout"}) + "\n"
            for case_id in holdout_case_ids
        ),
        encoding="utf-8",
    )
    files = {
        "development.jsonl": {
            "sha256": sha256_file(development),
            "bytes": development.stat().st_size,
        },
        "holdout.jsonl": {
            "sha256": sha256_file(holdout),
            "bytes": holdout.stat().st_size,
        },
    }
    dataset_hash = sha256_text(canonical_json(files))
    scorer_contract = release_evidence.collect_scorer_contract(ROOT)
    split = data_dir / "split_manifest.json"
    split.write_text(
        json.dumps(
            {
                "dataset_id": "v6-wp10-test",
                "dataset_kind": "v6_release_holdout",
                "release_eligible": True,
                "status": "sealed_ready_for_once",
                "dataset_hash": dataset_hash,
                "files": files,
                "scorer_contract": scorer_contract,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    (data_dir / "pre_registration.json").write_text(
        json.dumps(
            {
                "dataset_id": "v6-wp10-test",
                "dataset_kind": "v6_release_holdout",
                "release_eligible": True,
                "candidate_id": candidate_id,
                "dataset_hash": dataset_hash,
                "holdout_sha256": sha256_file(holdout),
                "split_manifest_sha256": sha256_file(split),
                "holdout_consumed": False,
                "model_called": False,
                "authorized_for_consumption": True,
                "scorer_contract": scorer_contract,
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    (data_dir / "holdout_consumption.json").write_text(
        json.dumps(
            {
                "candidate_id": candidate_id,
                "consumed": True,
                "status": "consumed",
                "model_called": True,
                "dataset_hash": dataset_hash,
                "holdout_sha256": sha256_file(holdout),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return data_dir


def _mini_case(case_id: str) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "status": "success",
        "match": True,
        "proof_replay_ok": True,
        "proof_issue_count": 0,
        "future_reference_count": 0,
        "error_code": None,
        "model_audit": {
            "case_call_id": f"call-{case_id}",
            "mode": "live_model_calls_only",
            "saved_snapshot_replay": False,
            "case_local_adapters": True,
            "passes": {
                "pass0": {"verified": True, "attempt_count": 1},
                "pass1": {"verified": True, "attempt_count": 1},
                "pass2": {"verified": True, "attempt_count": 1},
            },
            "actual_attempt_count": 3,
            "verified": True,
            "errors": [],
        },
    }


def _case_artifact(case_id: str) -> dict[str, Any]:
    return {
        "case_id": case_id,
        "status": "success",
        "signal": "neutral",
    }


def _write_mini_holdout_run(
    data_dir: Path,
    candidate_id: str,
    *,
    strict_pass: bool = True,
    summary_mutator: Callable[[dict[str, Any]], None] | None = None,
) -> Path:
    split = json.loads((data_dir / "split_manifest.json").read_text(encoding="utf-8"))
    consumption = json.loads(
        (data_dir / "holdout_consumption.json").read_text(encoding="utf-8")
    )
    holdout_path = data_dir / "holdout.jsonl"
    holdout_sha256 = sha256_file(holdout_path)
    case_ids = [
        str(row["case_id"])
        for row in (
            json.loads(line)
            for line in holdout_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        )
    ]
    summary_path = data_dir / "run" / "summary.json"
    summary_path.parent.mkdir()
    summary_cases = []
    for case_id in case_ids:
        artifact = _case_artifact(case_id)
        (summary_path.parent / f"{case_id}.json").write_text(
            json.dumps(artifact),
            encoding="utf-8",
        )
        case = _mini_case(case_id)
        case["case_artifact_sha256"] = sha256_text(canonical_json(artifact))
        summary_cases.append(case)
    summary = {
        "strict_pass": strict_pass,
        "model_contract_ok": True,
        "runtime_contract_stable": True,
        "total": len(case_ids),
        "status_success": len(case_ids),
        "signal_match": len(case_ids),
        "actual_model_attempts": 3 * len(case_ids),
        "freshness": {
            "require_fresh": True,
            "live_call_mode": True,
            "case_local_adapter_instances": True,
            "all_calls_model_verified": True,
            "saved_snapshot_replay_used": False,
            "case_call_ids_unique": True,
            "runtime_contract_stable": True,
        },
        "source_bindings": {
            "case_file": str(holdout_path.resolve()),
            "case_file_sha256": holdout_sha256,
            "runtime_contract": {
                key: collect_tree_binding(ROOT, release_evidence.COLLECTION_ROOTS[key])
                for key in release_evidence.RUNTIME_CONTRACT_KEYS
            },
            "runner_sha256": "b" * 64,
            "profile_config_sha256": "c" * 64,
        },
        "cases": summary_cases,
    }
    if summary_mutator is not None:
        summary_mutator(summary)
    summary["summary_fingerprint"] = sha256_text(canonical_json(summary))
    summary_path.write_text(
        json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    run_path = data_dir / "run_manifest.json"
    scorer_contract = release_evidence.collect_scorer_contract(ROOT)
    run_path.write_text(
        json.dumps(
            {
                "candidate_id": candidate_id,
                "dataset_hash": split["dataset_hash"],
                "holdout_sha256": consumption["holdout_sha256"],
                "status": "completed",
                "holdout_consumed": True,
                "holdout_hash_changed": False,
                "runner_changed": False,
                "model_profile_changed": False,
                "scorer_contract_changed": False,
                "scorer_contract": scorer_contract,
                "exit_code": 0,
                "runner_sha256": "b" * 64,
                "model_profile_sha256": "c" * 64,
                "fresh_summary_path": str(summary_path.resolve()),
                "fresh_summary_fingerprint": summary["summary_fingerprint"],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        encoding="utf-8",
    )
    return run_path


def test_clean_git_state_is_accepted(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    state = read_git_state(root)
    assert state["dirty"] is False
    assert state["commit"]
    assert state["tree"]
    assert require_clean_worktree(root)["dirty"] is False


def test_dirty_git_state_is_rejected_before_artifact_collection(tmp_path: Path) -> None:
    root = _init_repo(tmp_path)
    (root / "dirty.txt").write_text("untracked\n", encoding="utf-8")
    assert read_git_state(root)["dirty"] is True
    with pytest.raises(CandidateBuildError, match="dirty"):
        require_clean_worktree(root)
    with pytest.raises(CandidateBuildError, match="dirty"):
        build_candidate_manifest(
            root,
            candidate_id="dirty-candidate",
            wheel=root / "missing.whl",
            sbom=root / "missing-sbom.json",
            hold_release_manifest=root / "missing-hold.json",
            model_profile="deepseek-opencodex",
        )


def test_tree_binding_detects_content_drift(tmp_path: Path) -> None:
    root = tmp_path / "binding-root"
    target = root / "docs" / "one.txt"
    target.parent.mkdir(parents=True)
    target.write_text("v1\n", encoding="utf-8")
    binding = collect_tree_binding(root, "docs")
    assert validate_tree_binding(root, binding, "docs") == []
    target.write_text("v2\n", encoding="utf-8")
    errors = validate_tree_binding(root, binding, "docs")
    assert "docs: files mismatch" in errors
    assert "docs: digest mismatch" in errors


def test_hold_release_manifest_has_two_explicit_exclusions() -> None:
    payload = build_hold_release_manifest(ROOT, generated_at="2026-12-05T00:00:00+00:00")
    assert payload["hold_atom_count"] == 2
    assert set(payload["hold_feature_ids"]) == {
        "ATOM-STRUCTURAL-OPPRESSION",
        "ATOM-AI-DEPENDENCY-EXPLOITATION",
    }
    assert payload["strategy_layer_review"]["required"] is True
    assert payload["strategy_layer_review"]["status"] == "pending"
    assert payload["strategy_layer_review"]["neutral_clears_hold"] is False
    for atom in payload["atoms"]:
        assert atom["disposition"] == "not_assessable"
        assert atom["release_included"] is False
        assert atom["active_bundle_member"] is False
        assert atom["required_strategy_action"] == "review"
        assert atom["truth_table_status"] == "blocked"
    assert validate_hold_release_manifest(payload, root=ROOT) == []


def test_hold_release_manifest_rejects_neutral_clearance() -> None:
    payload = build_hold_release_manifest(ROOT, generated_at="2026-12-05T00:00:00+00:00")
    tampered = copy.deepcopy(payload)
    tampered["atoms"][0]["release_included"] = True
    unsigned = {key: value for key, value in tampered.items() if key != "manifest_digest"}
    tampered["manifest_digest"] = sha256_text(canonical_json(unsigned))
    errors = validate_hold_release_manifest(tampered, root=ROOT)
    assert any("release_included" in item for item in errors)


def _build_rehearsal_candidate(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    gold_paths: tuple[Path, ...] = (),
    holdout_dataset_dir: Path | None = None,
    holdout_run_manifest: Path | None = None,
    target_deployment_status: str = "DEFERRED_TARGET_ENV",
    target_fingerprint: str | None = None,
    target_smoke_evidence_paths: tuple[Path, ...] = (),
    external_approval: Path | None = None,
    signature_attestation: Path | None = None,
) -> dict[str, object]:
    wheel = tmp_path / "pol2_ir-0.1.0-py3-none-any.whl"
    _write_wheel(wheel)
    sbom = tmp_path / "sbom.cdx.json"
    _write_sbom(sbom, ROOT / "uv.lock")
    hold = tmp_path / "hold_release_manifest.json"
    hold_payload = build_hold_release_manifest(
        ROOT,
        generated_at="2026-12-05T00:00:00+00:00",
    )
    hold.write_text(json.dumps(hold_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    monkeypatch.setattr(
        release_evidence,
        "require_clean_worktree",
        lambda root: {
            "commit": "a" * 40,
            "tree": "b" * 40,
            "branch": "codex/test",
            "dirty": False,
            "status_entry_count": 0,
            "status_sha256": sha256_text(""),
            "status_preview": [],
        },
    )
    return build_candidate_manifest(
        ROOT,
        candidate_id="v6-wp10-rehearsal",
        wheel=wheel,
        lockfile=ROOT / "uv.lock",
        sbom=sbom,
        hold_release_manifest=hold,
        model_profile="deepseek-opencodex",
        gold_paths=gold_paths,
        holdout_dataset_dir=holdout_dataset_dir,
        holdout_run_manifest=holdout_run_manifest,
        target_deployment_status=target_deployment_status,
        target_fingerprint=target_fingerprint,
        target_smoke_evidence_paths=target_smoke_evidence_paths,
        external_approval=external_approval,
        signature_attestation=signature_attestation,
        generated_at="2026-12-05T00:00:00+00:00",
        require_runtime_assets=False,
    )


def test_candidate_manifest_roundtrip_is_valid_hold(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest = _build_rehearsal_candidate(tmp_path, monkeypatch)
    manifest_path = tmp_path / "candidate_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    report = verify_candidate_manifest(manifest_path, root=ROOT, check_git=False)
    assert report["valid"] is True, report["integrity_errors"]
    assert report["release_ready"] is False
    assert report["production_ready"] is False
    assert report["status"] == "VALID_HOLD"
    assert "strategy_layer_review.pending" in report["release_blockers"]
    assert "data.holdout_missing" in report["release_blockers"]


def test_candidate_manifest_hash_tamper_is_rejected(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manifest = _build_rehearsal_candidate(tmp_path, monkeypatch)
    tampered = copy.deepcopy(manifest)
    tampered["build"]["wheel"]["sha256"] = "0" * 64
    unsigned = {key: value for key, value in tampered.items() if key != "manifest_digest"}
    tampered["manifest_digest"] = sha256_text(canonical_json(unsigned))
    manifest_path = tmp_path / "tampered_candidate_manifest.json"
    manifest_path.write_text(json.dumps(tampered, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    report = verify_candidate_manifest(manifest_path, root=ROOT, check_git=False)
    assert report["valid"] is False
    assert any("build.wheel: sha256 mismatch" in item for item in report["integrity_errors"])


def test_candidate_manifest_binds_gold_and_consumed_holdout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    gold = tmp_path / "gold.jsonl"
    gold.write_text('{"case_id":"gold-1"}\n', encoding="utf-8")
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")
    run_manifest = _write_mini_holdout_run(data_dir, "v6-wp10-rehearsal")
    manifest = _build_rehearsal_candidate(
        tmp_path,
        monkeypatch,
        gold_paths=(gold,),
        holdout_dataset_dir=data_dir,
        holdout_run_manifest=run_manifest,
    )
    assert manifest["data"]["gold"]["file_count"] == 1
    assert manifest["data"]["holdout"]["consumed"] is True
    assert "data.gold_missing" not in manifest["blockers"]
    assert "data.holdout_missing" not in manifest["blockers"]
    assert "data.holdout_unconsumed" not in manifest["blockers"]
    assert "data.holdout_run_manifest_missing" not in manifest["blockers"]

    manifest_path = tmp_path / "candidate_manifest_with_data.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    report = verify_candidate_manifest(manifest_path, root=ROOT, check_git=False)
    assert report["valid"] is True, report["integrity_errors"]


def test_candidate_manifest_binds_successful_holdout_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")
    run_manifest = _write_mini_holdout_run(data_dir, "v6-wp10-rehearsal")
    manifest = _build_rehearsal_candidate(
        tmp_path,
        monkeypatch,
        holdout_dataset_dir=data_dir,
        holdout_run_manifest=run_manifest,
    )
    holdout = manifest["data"]["holdout"]
    assert "data.holdout_run_manifest_missing" not in manifest["blockers"]
    assert holdout["run_summary_validation"]["strict_pass"] is True
    assert holdout["run_summary_validation"]["total"] == 1


def test_candidate_manifest_rejects_failed_holdout_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")
    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        strict_pass=False,
    )
    with pytest.raises(ReleaseEvidenceError, match="strict_pass"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_smoke_target_requires_fingerprint_and_evidence_and_signoffs_clear(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    no_evidence = _build_rehearsal_candidate(
        tmp_path,
        monkeypatch,
        target_deployment_status="SMOKE_TESTED",
    )
    assert "target.smoke_evidence_missing" in no_evidence["blockers"]

    smoke = tmp_path / "smoke.json"
    smoke.write_text('{"health":"ok"}\n', encoding="utf-8")
    approval = tmp_path / "approval.json"
    approval.write_text('{"approved":true}\n', encoding="utf-8")
    signature = tmp_path / "signature.json"
    signature.write_text('{"signed":true}\n', encoding="utf-8")
    bound = _build_rehearsal_candidate(
        tmp_path,
        monkeypatch,
        target_deployment_status="SMOKE_TESTED",
        target_fingerprint="target-machine-1",
        target_smoke_evidence_paths=(smoke,),
        external_approval=approval,
        signature_attestation=signature,
    )
    assert "target.smoke_evidence_missing" not in bound["blockers"]
    assert "external.production_approval_missing" not in bound["blockers"]
    assert "production.signature_missing" not in bound["blockers"]
    assert bound["approvals"]["external_approval"]["sha256"]
    assert bound["approvals"]["signature_attestation"]["sha256"]


def _refresh_manifest_digest(manifest: dict[str, Any]) -> None:
    manifest["manifest_digest"] = sha256_text(
        canonical_json(
            {key: value for key, value in manifest.items() if key != "manifest_digest"}
        )
    )


def test_holdout_summary_rejects_case_id_set_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(
        tmp_path,
        "v6-wp10-rehearsal",
        holdout_case_ids=("hold-1", "hold-2"),
    )

    def mutate(summary: dict[str, Any]) -> None:
        summary["cases"][1]["case_id"] = "hold-3"
        summary["cases"][1]["model_audit"]["case_call_id"] = "call-hold-3"

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(ReleaseEvidenceError, match="case IDs do not match the holdout"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_holdout_summary_accepts_multiple_holdout_case_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(
        tmp_path,
        "v6-wp10-rehearsal",
        holdout_case_ids=("hold-1", "hold-2"),
    )
    run_manifest = _write_mini_holdout_run(data_dir, "v6-wp10-rehearsal")
    manifest = _build_rehearsal_candidate(
        tmp_path,
        monkeypatch,
        holdout_dataset_dir=data_dir,
        holdout_run_manifest=run_manifest,
    )
    holdout = manifest["data"]["holdout"]
    assert holdout["holdout_rows"] == 2
    assert holdout["run_summary_validation"]["total"] == 2


def test_holdout_summary_rejects_case_count_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")

    def mutate(summary: dict[str, Any]) -> None:
        summary["total"] = 2
        summary["status_success"] = 2
        summary["signal_match"] = 2

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(
        ReleaseEvidenceError,
        match="total does not match the number of holdout cases",
    ):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_holdout_summary_rejects_duplicate_case_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(
        tmp_path,
        "v6-wp10-rehearsal",
        holdout_case_ids=("hold-1", "hold-2"),
    )

    def mutate(summary: dict[str, Any]) -> None:
        summary["cases"][1]["case_id"] = "hold-1"
        summary["cases"][1]["model_audit"]["case_call_id"] = "call-hold-1"

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(ReleaseEvidenceError, match="case IDs are not unique"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_holdout_summary_requires_complete_runtime_contract(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")

    def mutate(summary: dict[str, Any]) -> None:
        summary["source_bindings"]["runtime_contract"].pop("table")

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(
        ReleaseEvidenceError,
        match="runtime contract is incomplete: table",
    ):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_holdout_summary_rejects_runtime_contract_digest_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")

    def mutate(summary: dict[str, Any]) -> None:
        summary["source_bindings"]["runtime_contract"]["dictionary"][
            "digest"
        ] = "0" * 64

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(
        ReleaseEvidenceError,
        match="runtime contract digest mismatch: dictionary",
    ):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_holdout_binding_rejects_complete_scorer_stack_drift(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")
    split_path = data_dir / "split_manifest.json"
    split = json.loads(split_path.read_text(encoding="utf-8"))
    split["scorer_contract"]["components"]["signal_routing"]["digest"] = "0" * 64
    split_path.write_text(
        json.dumps(split, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    prereg_path = data_dir / "pre_registration.json"
    preregistration = json.loads(prereg_path.read_text(encoding="utf-8"))
    preregistration["split_manifest_sha256"] = sha256_file(split_path)
    prereg_path.write_text(
        json.dumps(preregistration, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    run_manifest = _write_mini_holdout_run(data_dir, "v6-wp10-rehearsal")

    with pytest.raises(ReleaseEvidenceError, match="complete scorer stack"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_holdout_summary_requires_case_file_hash_equal_to_holdout(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")

    def mutate(summary: dict[str, Any]) -> None:
        summary["source_bindings"]["case_file_sha256"] = "0" * 64

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(
        ReleaseEvidenceError,
        match="case file hash does not match the holdout hash",
    ):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_holdout_summary_rejects_case_artifact_hash_mismatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")
    run_manifest = _write_mini_holdout_run(data_dir, "v6-wp10-rehearsal")
    artifact_path = data_dir / "run" / "hold-1.json"
    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
    artifact["signal"] = "hate2_signal"
    artifact_path.write_text(json.dumps(artifact), encoding="utf-8")

    with pytest.raises(ReleaseEvidenceError, match="case artifact hash mismatch"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_holdout_summary_rejects_missing_case_artifact(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")
    run_manifest = _write_mini_holdout_run(data_dir, "v6-wp10-rehearsal")
    (data_dir / "run" / "hold-1.json").unlink()

    with pytest.raises(ReleaseEvidenceError, match="case artifact is missing"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_holdout_summary_rejects_invalid_case_artifact_hash_field(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")

    def mutate(summary: dict[str, Any]) -> None:
        summary["cases"][0]["case_artifact_sha256"] = "not-a-sha256"

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(
        ReleaseEvidenceError,
        match="case artifact hash is missing or invalid",
    ):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_case_artifact_path_cannot_escape_summary_directory(tmp_path: Path) -> None:
    errors = release_evidence.holdout_case_artifact_errors(
        {"case_id": "../escape", "case_artifact_sha256": "a" * 64},
        artifact_dir=tmp_path,
    )
    assert errors == [
        "case ../escape: case artifact path escapes the summary directory"
    ]


def test_holdout_summary_requires_all_three_passes_verified(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")

    def mutate(summary: dict[str, Any]) -> None:
        summary["cases"][0]["model_audit"]["passes"]["pass1"]["verified"] = False

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(ReleaseEvidenceError, match="pass1 is unverified"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("mode", "replay", "not live-call-only"),
        ("saved_snapshot_replay", True, "used saved snapshot replay"),
        ("case_local_adapters", False, "no case-local adapters"),
    ],
)
def test_holdout_summary_rejects_case_audit_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: Any,
    match: str,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")

    def mutate(summary: dict[str, Any]) -> None:
        summary["cases"][0]["model_audit"][field] = value

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(ReleaseEvidenceError, match=match):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


@pytest.mark.parametrize(
    ("actual_attempt_count", "match"),
    [
        (2, "actual_attempt_count does not match pass attempts"),
        (0, "actual_attempt_count must be positive"),
    ],
)
def test_holdout_summary_requires_consistent_attempt_counts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    actual_attempt_count: int,
    match: str,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")

    def mutate(summary: dict[str, Any]) -> None:
        summary["cases"][0]["model_audit"][
            "actual_attempt_count"
        ] = actual_attempt_count

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(ReleaseEvidenceError, match=match):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("require_fresh", False),
        ("live_call_mode", False),
        ("case_local_adapter_instances", False),
        ("saved_snapshot_replay_used", True),
        ("case_call_ids_unique", False),
        ("all_calls_model_verified", False),
        ("runtime_contract_stable", False),
    ],
)
def test_holdout_summary_rejects_freshness_regression(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    field: str,
    value: bool,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")

    def mutate(summary: dict[str, Any]) -> None:
        summary["freshness"][field] = value

    run_manifest = _write_mini_holdout_run(
        data_dir,
        "v6-wp10-rehearsal",
        summary_mutator=mutate,
    )
    with pytest.raises(ReleaseEvidenceError, match=f"freshness.{field}"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_build_rejects_consumed_holdout_without_run_manifest(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")
    with pytest.raises(CandidateBuildError, match="without a completed run manifest"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
        )


def test_build_rejects_consumed_holdout_without_summary_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")
    run_manifest = _write_mini_holdout_run(data_dir, "v6-wp10-rehearsal")
    payload = json.loads(run_manifest.read_text(encoding="utf-8"))
    payload.pop("fresh_summary_path")
    run_manifest.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(ReleaseEvidenceError, match="lacks fresh summary path"):
        _build_rehearsal_candidate(
            tmp_path,
            monkeypatch,
            holdout_dataset_dir=data_dir,
            holdout_run_manifest=run_manifest,
        )


def test_verify_candidate_manifest_reruns_holdout_summary_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = _write_mini_holdout(tmp_path, "v6-wp10-rehearsal")
    run_manifest = _write_mini_holdout_run(data_dir, "v6-wp10-rehearsal")
    manifest = _build_rehearsal_candidate(
        tmp_path,
        monkeypatch,
        holdout_dataset_dir=data_dir,
        holdout_run_manifest=run_manifest,
    )

    summary_path = data_dir / "run" / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    summary["cases"][0]["model_audit"]["passes"]["pass2"]["verified"] = False
    summary["summary_fingerprint"] = sha256_text(
        canonical_json(
            {key: value for key, value in summary.items() if key != "summary_fingerprint"}
        )
    )
    summary_path.write_text(json.dumps(summary), encoding="utf-8")

    run_payload = json.loads(run_manifest.read_text(encoding="utf-8"))
    run_payload["fresh_summary_fingerprint"] = summary["summary_fingerprint"]
    run_manifest.write_text(json.dumps(run_payload), encoding="utf-8")

    manifest["data"]["holdout"]["run_summary"] = release_evidence._artifact_ref(
        ROOT, summary_path
    )
    manifest["data"]["holdout"]["run_manifest"] = release_evidence._artifact_ref(
        ROOT, run_manifest
    )
    _refresh_manifest_digest(manifest)
    manifest_path = tmp_path / "tampered_but_rehashed_manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    report = verify_candidate_manifest(manifest_path, root=ROOT, check_git=False)
    assert report["valid"] is False
    assert any("pass2 is unverified" in item for item in report["integrity_errors"])


def _make_runtime_asset_root(tmp_path: Path) -> Path:
    root = tmp_path / "runtime-root"
    files = {
        "config/production_scope.json": "{}\n",
        "rules/v6/example.yaml": "example: true\n",
        "fixtures/theory/rule_cases.jsonl": "{}\n",
        "fixtures/v6/feature_fixtures/example.jsonl": "{}\n",
        "fixtures/v6/unauthorized-access/example.json": "{}\n",
        "reports/v6/G2A_04R_PROJECTION_RUNTIME_REPORT.md": "# G2A\n",
        "reports/v6/G3B_THREE_SLICE_CLOSURE_REPORT.md": "# G3B\n",
        "reports/v6/G6_END_TO_END_REPORT.md": "# G6\n",
    }
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


def _write_runtime_asset_wheel(
    root: Path,
    wheel: Path,
    *,
    omit: tuple[str, ...] = (),
    extra_members: Mapping[str, str] | None = None,
) -> None:
    with zipfile.ZipFile(wheel, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "pol2_ir-0.1.0.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: pol2-ir\nVersion: 0.1.0\n",
        )
        for directory in release_evidence.RUNTIME_ASSET_DIRECTORIES:
            source_root = root / directory
            if source_root.is_file():
                relative = source_root.relative_to(root).as_posix()
                if relative not in omit:
                    archive.write(
                        source_root,
                        f"{release_evidence.RUNTIME_ASSET_WHEEL_PREFIX}/{relative}",
                    )
                continue
            if not source_root.is_dir():
                continue
            for path in sorted(source_root.rglob("*")):
                if not path.is_file() or release_evidence._should_skip(path):
                    continue
                relative = path.relative_to(root).as_posix()
                if relative in omit:
                    continue
                archive.write(
                    path,
                    f"{release_evidence.RUNTIME_ASSET_WHEEL_PREFIX}/{relative}",
                )
        for name, content in (extra_members or {}).items():
            archive.writestr(name, content)


def test_runtime_asset_whitelist_matches_packaging_configuration() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    force_include = project["tool"]["hatch"]["build"]["targets"]["wheel"][
        "force-include"
    ]
    assert set(force_include) == set(release_evidence.RUNTIME_ASSET_DIRECTORIES)
    assert set(release_evidence.RUNTIME_CONTRACT_KEYS) == {
        "prompt",
        "schema",
        "registry",
        "dictionary",
        "table",
        "rule_groups",
        "source",
    }

    from scripts.audit_wheel_assets import (
        ASSET_DIRECTORIES,
        FORBIDDEN_WHEEL_DIRECTORIES,
        FORBIDDEN_WHEEL_FILENAMES,
    )

    assert tuple(ASSET_DIRECTORIES) == release_evidence.RUNTIME_ASSET_DIRECTORIES
    assert set(FORBIDDEN_WHEEL_DIRECTORIES) == (
        release_evidence.FORBIDDEN_WHEEL_DIRECTORY_NAMES
    )
    assert set(FORBIDDEN_WHEEL_FILENAMES) == release_evidence.FORBIDDEN_WHEEL_FILE_NAMES


def test_validate_wheel_uses_exact_runtime_asset_whitelist(tmp_path: Path) -> None:
    root = _make_runtime_asset_root(tmp_path)
    excluded = root / "fixtures/v6/release_dataset_v2/holdout.jsonl"
    excluded.parent.mkdir(parents=True)
    excluded.write_text('{"case_id":"hold-1"}\n', encoding="utf-8")
    wheel = tmp_path / "pol2_ir-0.1.0-py3-none-any.whl"
    _write_runtime_asset_wheel(root, wheel)

    metadata = release_evidence._validate_wheel(
        root,
        wheel,
        require_current_source_parity=False,
    )
    assert metadata["runtime_asset_count"] == 8


def test_validate_wheel_requires_all_runtime_directories(
    tmp_path: Path,
) -> None:
    root = _make_runtime_asset_root(tmp_path)
    (root / "fixtures/v6/unauthorized-access/example.json").unlink()
    (root / "fixtures/v6/unauthorized-access").rmdir()
    wheel = tmp_path / "pol2_ir-0.1.0-py3-none-any.whl"
    _write_runtime_asset_wheel(root, wheel)
    with pytest.raises(CandidateBuildError) as captured:
        release_evidence._validate_wheel(
            root,
            wheel,
            require_current_source_parity=False,
        )
    assert "wheel.runtime_source_missing:fixtures/v6/unauthorized-access" in (
        captured.value.errors
    )


def test_validate_wheel_rejects_missing_and_unexpected_runtime_assets(
    tmp_path: Path,
) -> None:
    root = _make_runtime_asset_root(tmp_path)
    wheel = tmp_path / "pol2_ir-0.1.0-py3-none-any.whl"
    _write_runtime_asset_wheel(
        root,
        wheel,
        omit=("config/production_scope.json",),
        extra_members={
            "pol2_ir/runtime_assets/fixtures/other.json": "{}\n",
        },
    )
    with pytest.raises(CandidateBuildError) as captured:
        release_evidence._validate_wheel(
            root,
            wheel,
            require_current_source_parity=False,
        )
    assert (
        "wheel.runtime_asset_missing:pol2_ir/runtime_assets/config/production_scope.json"
        in captured.value.errors
    )
    assert (
        "wheel.runtime_asset_unexpected:pol2_ir/runtime_assets/fixtures/other.json"
        in captured.value.errors
    )


@pytest.mark.parametrize(
    "member",
    [
        "pol2_ir/runtime_assets/fixtures/release_cases/case.json",
        "pol2_ir/runtime_assets/fixtures/v6/release_dataset_v1/case.json",
        "pol2_ir/runtime_assets/fixtures/v6/release_dataset_v2/case.json",
        "pol2_ir/runtime_assets/fixtures/v6/real_batch/case.json",
        "pol2_ir/runtime_assets/fixtures/v6/wp9_release_dataset/case.json",
        "pol2_ir/runtime_assets/config/holdout.jsonl",
        "pol2_ir/data/holdout_consumption.json",
        "pol2_ir/data/pre_registration.json",
    ],
)
def test_validate_wheel_rejects_forbidden_holdout_members(
    tmp_path: Path,
    member: str,
) -> None:
    wheel = tmp_path / "pol2_ir-0.1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr(
            "pol2_ir-0.1.0.dist-info/METADATA",
            "Metadata-Version: 2.1\nName: pol2-ir\nVersion: 0.1.0\n",
        )
        archive.writestr(member, "{}\n")
    with pytest.raises(CandidateBuildError, match="forbidden") as captured:
        release_evidence._validate_wheel(
            tmp_path,
            wheel,
            require_current_source_parity=False,
            require_runtime_assets=False,
        )
    assert f"wheel.forbidden_member:{member}" in captured.value.errors
