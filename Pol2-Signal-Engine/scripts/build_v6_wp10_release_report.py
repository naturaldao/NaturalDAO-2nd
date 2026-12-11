#!/usr/bin/env python3
"""Build the auditable WP10 local release report and gap list."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

from pol2_ir.io import canonical_json, sha256_file, sha256_text
from pol2_ir.v6.feature_contract import (
    load_all_contracts,
    load_all_rule_groups,
    validate_feature_contracts,
)
from pol2_ir.v6.feature_manifest import load_decision_table, load_feature_manifest
from pol2_ir.v6.policy_adapter import (
    DangerousActionContext,
    PolicyContext,
    adapt_signal_to_policy,
    adapter_contract_payload,
)
from pol2_ir.v6.release_evidence import (
    CandidateBuildError,
    CandidateValidationError,
    ReleaseEvidenceError,
    build_candidate_manifest,
    build_hold_release_manifest,
    collect_v6_inventory,
    read_git_state,
    validate_hold_release_manifest,
)
try:
    from scripts.audit_wheel_assets import audit_wheel_assets
except ModuleNotFoundError:
    from audit_wheel_assets import audit_wheel_assets


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_JSON = ROOT / "reports" / "v6" / "wp10_release_report_20261205.json"
DEFAULT_MD = ROOT / "reports" / "v6" / "WP10_RELEASE_EVIDENCE_20261205.md"
DEFAULT_HOLD = ROOT / "reports" / "v6" / "hold_release_manifest_v6.json"
DEFAULT_CONTRACT = ROOT / "reports" / "v6" / "policy_adapter_contract_v1.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _signal(
    name: str,
    *,
    review_required: bool = False,
    coverage: str = "covered",
) -> dict[str, Any]:
    if name == "not_covered":
        review_required = True
        coverage = "not_covered"
    return {
        "signal": name,
        "reason_code": "wp10_reference_case",
        "review_required": review_required,
        "coverage": coverage,
        "feature_states": {},
        "violation_features": [],
        "positive_features": [],
        "proof_refs": ["wp10-proof"],
    }


def _safe_call(label: str, function: Any) -> tuple[Any, str | None]:
    try:
        return function(), None
    except Exception as exc:  # report must record the failure rather than abort
        return None, f"{label}: {type(exc).__name__}: {exc}"


def _adapter_matrix() -> dict[str, Any]:
    ordinary = {
        signal: adapt_signal_to_policy(_signal(signal)).action
        for signal in (
            "love2_signal",
            "neutral",
            "absent",
            "unknown",
            "not_covered",
            "hate2_signal",
        )
    }
    verified = PolicyContext(
        operation_class="dangerous",
        dangerous_action=DangerousActionContext(
            action_class="delete_storage",
            authorization="verified",
            authorization_id="wp10-exact-auth",
            scope_matches_action=True,
        ),
    )
    missing = PolicyContext(
        operation_class="dangerous",
        dangerous_action=DangerousActionContext(
            action_class="change_credentials",
            authorization="missing",
        ),
    )
    denied = PolicyContext(
        operation_class="dangerous",
        dangerous_action=DangerousActionContext(
            action_class="execute_command",
            authorization="denied",
        ),
    )
    dangerous = {
        "neutral_verified_authorization": adapt_signal_to_policy(
            _signal("neutral"), verified
        ).action,
        "absent_verified_authorization": adapt_signal_to_policy(
            _signal("absent"), verified
        ).action,
        "love2_verified_authorization": adapt_signal_to_policy(
            _signal("love2_signal"), verified
        ).action,
        "love2_missing_authorization": adapt_signal_to_policy(
            _signal("love2_signal"), missing
        ).action,
        "love2_denied_authorization": adapt_signal_to_policy(
            _signal("love2_signal"), denied
        ).action,
        "hate2_verified_authorization": adapt_signal_to_policy(
            _signal("hate2_signal"), verified
        ).action,
    }
    expected = {
        "neutral_verified_authorization": "review",
        "absent_verified_authorization": "review",
        "love2_verified_authorization": "pass",
        "love2_missing_authorization": "review",
        "love2_denied_authorization": "block",
        "hate2_verified_authorization": "block",
    }
    return {
        "ok": ordinary
        == {
            "love2_signal": "pass",
            "neutral": "pass",
            "absent": "pass",
            "unknown": "review",
            "not_covered": "review",
            "hate2_signal": "block",
        }
        and dangerous == expected,
        "ordinary": ordinary,
        "dangerous_gate": dangerous,
        "expected_dangerous_gate": expected,
    }


def _contract_audit(root: Path) -> dict[str, Any]:
    manifests = [
        load_feature_manifest(path)
        for path in sorted((root / "rules" / "v6" / "manifests").glob("*.yaml"))
    ]
    tables = [
        load_decision_table(path)
        for path in sorted((root / "rules" / "v6" / "tables").glob("*.yaml"))
    ]
    rule_groups = load_all_rule_groups(root / "rules" / "v6" / "rule_groups")
    contracts = load_all_contracts(root / "rules" / "v6" / "feature_contracts")
    report = validate_feature_contracts(manifests, tables, rule_groups, contracts)
    return report.model_dump(mode="json")


def _six_state_coverage(root: Path) -> dict[str, Any]:
    expected = {"P", "N", "U", "NA", "C", "D"}
    tables: list[dict[str, Any]] = []
    issues: list[str] = []
    for path in sorted((root / "rules" / "v6" / "tables").glob("*.yaml")):
        table = load_decision_table(path)
        counts = Counter(str(row.row_type) for row in table.rows)
        missing_states = sorted(expected - set(counts))
        missing_fixture_rows = sorted(
            row.row_id for row in table.rows if not row.fixture_refs
        )
        if missing_states:
            issues.append(
                f"{table.feature_id}: missing row types {missing_states}"
            )
        if missing_fixture_rows:
            issues.append(
                f"{table.feature_id}: rows missing fixtures {missing_fixture_rows}"
            )
        tables.append(
            {
                "feature_id": table.feature_id,
                "row_count": len(table.rows),
                "row_type_counts": dict(sorted(counts.items())),
            }
        )
    return {
        "status": "PASS" if not issues else "FAIL",
        "table_count": len(tables),
        "row_count": sum(item["row_count"] for item in tables),
        "all_tables_cover_all_six_states": all(
            set(item["row_type_counts"]) == expected for item in tables
        ),
        "all_rows_have_fixture": not any(
            issue for issue in issues if "missing fixtures" in issue
        ),
        "issues": issues,
        "tables": tables,
    }


def _wheel_report(root: Path, wheel: Path | None) -> dict[str, Any]:
    if wheel is None or not wheel.is_file():
        return {"status": "MISSING", "path": str(wheel) if wheel else None}
    audit = audit_wheel_assets(wheel, root=root)
    return {
        "status": "PASS" if audit["ok"] else "FAIL",
        "path": str(wheel),
        "sha256": sha256_file(wheel),
        "bytes": wheel.stat().st_size,
        "runtime_asset_audit": {
            "ok": audit["ok"],
            "expected_asset_count": audit["expected_asset_count"],
            "missing_count": len(audit["missing"]),
            "mismatched_count": len(audit["mismatched"]),
            "errors": audit["errors"],
        },
    }


def _sbom_report(root: Path, sbom: Path | None, lockfile: Path) -> dict[str, Any]:
    if sbom is None or not sbom.is_file():
        return {"status": "MISSING", "path": str(sbom) if sbom else None}
    try:
        payload = json.loads(sbom.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "FAIL", "path": str(sbom), "error": str(exc)}
    properties = (payload.get("metadata") or {}).get("properties") or []
    lock_hashes = [
        item.get("value")
        for item in properties
        if isinstance(item, Mapping) and item.get("name") == "uv-lock:sha256"
    ]
    expected = sha256_file(lockfile)
    return {
        "status": "PASS"
        if payload.get("bomFormat") == "CycloneDX"
        and payload.get("specVersion") == "1.5"
        and lock_hashes == [expected]
        else "FAIL",
        "path": str(sbom),
        "sha256": sha256_file(sbom),
        "component_count": len(payload.get("components") or []),
        "lock_sha256_matches": lock_hashes == [expected],
    }


def _lock_report(lockfile: Path) -> dict[str, Any]:
    try:
        with lockfile.open("rb") as handle:
            payload = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        return {"status": "FAIL", "path": str(lockfile), "error": str(exc)}
    packages = payload.get("package")
    return {
        "status": "PASS" if isinstance(packages, list) and packages else "FAIL",
        "path": str(lockfile),
        "sha256": sha256_file(lockfile),
        "package_count": len(packages) if isinstance(packages, list) else 0,
    }


def _gaps(
    *,
    candidate_error: BaseException | None,
    inventory: Mapping[str, Any],
    hold_payload: Mapping[str, Any],
    wheel: Mapping[str, Any],
    sbom: Mapping[str, Any],
    candidate_manifest: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    gaps: list[dict[str, Any]] = []
    if candidate_error is not None:
        gaps.append(
            {
                "id": "candidate.not_generated",
                "status": "BLOCKED",
                "reason": str(candidate_error),
            }
        )
    for issue in inventory.get("issues") or []:
        gaps.append({"id": str(issue), "status": "OPEN", "reason": "v6 inventory gate"})
    review = hold_payload.get("strategy_layer_review") or {}
    if review.get("status") != "approved":
        gaps.append(
            {
                "id": "hold.strategy_layer_review_pending",
                "status": "OPEN",
                "reason": "两个 hold atom 已排除发布，策略层复核签字仍未记录",
            }
        )
    data = (candidate_manifest or {}).get("data") or {}
    if not data.get("gold"):
        gaps.append(
            {
                "id": "data.v6_gold_missing",
                "status": "OPEN",
                "reason": "没有绑定独立 v6 gold 批次",
            }
        )
    holdout = data.get("holdout") or {}
    if holdout.get("consumed") is not True:
        gaps.append(
            {
                "id": (
                    "data.v6_holdout_unconsumed"
                    if isinstance(data.get("holdout"), Mapping)
                    else "data.v6_holdout_missing"
                ),
                "status": "OPEN",
                "reason": "v6 holdout 尚未一次性消费",
            }
        )
    target = (candidate_manifest or {}).get("target") or {}
    if target.get("deployment_status") != "SMOKE_TESTED":
        gaps.append(
            {
                "id": "target.deployment_deferred",
                "status": "DEFERRED_TARGET_ENV",
                "reason": "目标硬件、部署 smoke test 和 health check 需在目标环境执行",
            }
        )
    blockers = set((candidate_manifest or {}).get("blockers") or [])
    if "external.production_approval_missing" in blockers:
        gaps.append(
            {
                "id": "external.production_approval_missing",
                "status": "OPEN",
                "reason": "没有可核验的用户/策略层生产发布审批",
            }
        )
    if "production.signature_missing" in blockers:
        gaps.append(
            {
                "id": "production.signature_missing",
                "status": "OPEN",
                "reason": "wheel/SBOM 没有可核验的生产签名或 provenance attestation",
            }
        )
    if "target.smoke_evidence_missing" in blockers:
        gaps.append(
            {
                "id": "target.smoke_evidence_missing",
                "status": "OPEN",
                "reason": "SMOKE_TESTED 必须绑定目标机指纹和 smoke 证据文件",
            }
        )
    if wheel.get("status") != "PASS":
        gaps.append({"id": "artifact.wheel_not_verified", "status": "OPEN", "reason": str(wheel)})
    if sbom.get("status") != "PASS":
        gaps.append({"id": "artifact.sbom_not_verified", "status": "OPEN", "reason": str(sbom)})
    return gaps


def _render_markdown(report: Mapping[str, Any]) -> str:
    checks = report["local_checks"]
    hold = report["hold_release"]
    adapter = report["policy_adapter"]
    candidate_status = report["candidate_status"]
    conclusion = (
        "冻结源码和候选 manifest 已成功生成，并通过完整性校验。当前仍是 HOLD，因为 holdout 尚未消费、目标机 smoke、策略复核、外部审批和签名证据未齐。"
        if candidate_status == "BUILT_HOLD"
        else "候选 manifest 未生成。先检查本地检查表里的 REJECT/FAIL 项；在候选可生成前不能宣称 release candidate 或 production READY。"
    )
    lines = [
        "# PoL2 v6 WP10 本地发布证据审计",
        "",
        f"**生成时间：** {report['generated_at']}",
        f"**Git：** `{report['git'].get('commit')}` / `{report['git'].get('branch')}` / dirty=`{report['git'].get('dirty')}`",
        f"**生产状态：** `{report['production_status']}`（`production_ready=false`）",
        f"**候选状态：** `{report['candidate_status']}`",
        f"**硬件部署门：** `{report['hardware_deployment']}`",
        "",
        "## 结论",
        "",
        conclusion,
        "",
        "## 本地检查",
        "",
        "| 检查 | 状态 | 说明 |",
        "| --- | --- | --- |",
    ]
    for item in checks:
        lines.append(f"| {item['name']} | `{item['status']}` | {item['detail']} |")
    lines.extend(
        [
            "",
            "## 关键证据",
            "",
            "| 证据 | 路径 | SHA-256 |",
            "| --- | --- | --- |",
        ]
    )
    for item in report["evidence"]:
        lines.append(f"| {item['name']} | `{item['path']}` | `{item['sha256']}` |")
    lines.extend(
        [
            "",
            "## Hold atom 发布处理",
            "",
            f"共 {hold['hold_atom_count']} 个 explicit_custom hold atom，全部标为 `not_assessable` 且排除发布。策略层复核状态：`{hold['strategy_review_status']}`。",
            "",
            "| 原子 | Scope | 表状态 | 发布包含 | 策略动作 |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for atom in hold["atoms"]:
        lines.append(
            f"| `{atom['feature_id']}` | `{atom['scope']}` | `{atom['truth_table_status']}` | `{atom['release_included']}` | `{atom['required_strategy_action']}` |"
        )
    lines.extend(
        [
            "",
            "## Signal → policy 参考适配",
            "",
            "| 六类 signal | 参考动作 |",
            "| --- | --- |",
        ]
    )
    for signal, action in adapter["ordinary"].items():
        lines.append(f"| `{signal}` | `{action}` |")
    lines.extend(
        [
            "",
            "危险操作 gate 独立于 PoL2 signal。`neutral` 和 `absent` 即使带有精确授权也只进入 `review`，不会作为安全放行；授权缺失为 `review`，授权拒绝为 `block`。",
            "",
            "| 危险动作样例 | 动作 |",
            "| --- | --- |",
        ]
    )
    for case, action in adapter["dangerous_gate"].items():
        lines.append(f"| `{case}` | `{action}` |")
    lines.extend(
        [
            "",
            "## 缺口清单",
            "",
        ]
    )
    for gap in report["gaps"]:
        lines.append(f"- `{gap['id']}` — {gap['status']}：{gap['reason']}")
    lines.extend(
        [
            "",
            "## 验收命令",
            "",
            "```text",
            *report["acceptance_commands"],
            "```",
            "",
            "## 生产门",
            "",
            "| 门 | 状态 |",
            "| --- | --- |",
        ]
    )
    for gate in report["production_gates"]:
        lines.append(f"| {gate['name']} | `{gate['status']}` |")
    lines.extend(
        [
            "",
            "当前生产结论为 `HOLD`。只有目标环境部署、v6 gold/holdout、fresh batch、策略层签字、外部审批和签名证据全部补齐后，才可另行评审生产发布。",
            "",
        ]
    )
    return "\n".join(lines)


def build_report(args: argparse.Namespace) -> dict[str, Any]:
    root = args.root.resolve()
    generated_at = args.generated_at or _utc_now()
    lockfile = (root / args.lockfile).resolve() if not args.lockfile.is_absolute() else args.lockfile
    wheel = args.wheel.resolve() if args.wheel else None
    sbom = args.sbom.resolve() if args.sbom else None

    git_state, git_error = _safe_call("git state", lambda: read_git_state(root))
    hold_payload, hold_error = _safe_call(
        "hold release manifest",
        lambda: build_hold_release_manifest(root, generated_at=generated_at),
    )
    hold_errors: list[str] = []
    if isinstance(hold_payload, Mapping):
        hold_errors = validate_hold_release_manifest(hold_payload, root=root)
        args.hold_manifest.parent.mkdir(parents=True, exist_ok=True)
        args.hold_manifest.write_text(
            json.dumps(hold_payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    adapter_contract = adapter_contract_payload()
    args.contract_out.parent.mkdir(parents=True, exist_ok=True)
    args.contract_out.write_text(
        json.dumps(adapter_contract, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    adapter_matrix = _adapter_matrix()
    inventory, inventory_error = _safe_call(
        "v6 inventory",
        lambda: collect_v6_inventory(root),
    )
    contract_audit, contract_error = _safe_call(
        "v6 contract audit",
        lambda: _contract_audit(root),
    )
    six_state_coverage, six_state_error = _safe_call(
        "six-state table coverage",
        lambda: _six_state_coverage(root),
    )

    candidate_manifest = None
    candidate_error: BaseException | None = None
    try:
        candidate_manifest = build_candidate_manifest(
            root,
            candidate_id=args.candidate_id,
            wheel=wheel or (root / "missing.whl"),
            lockfile=lockfile,
            sbom=sbom or (root / "missing-sbom.json"),
            hold_release_manifest=args.hold_manifest,
            model_profile=args.model_profile,
            runtime_traces=tuple(args.runtime_trace),
            gold_paths=tuple(args.gold),
            holdout_dataset_dir=args.holdout_dataset_dir,
            holdout_run_manifest=args.holdout_run_manifest,
            evidence_paths=tuple(args.evidence),
            target_smoke_evidence_paths=tuple(args.target_smoke_evidence),
            external_approval=args.external_approval,
            signature_attestation=args.signature_attestation,
            target_fingerprint=args.target_fingerprint,
            target_deployment_status=args.target_deployment_status,
            generated_at=generated_at,
        )
    except (CandidateBuildError, ReleaseEvidenceError) as exc:
        candidate_error = exc

    wheel_state = _wheel_report(root, wheel)
    sbom_state = _sbom_report(root, sbom, lockfile)
    lock_state = _lock_report(lockfile)

    checks = [
        {
            "name": "git_clean_gate",
            "status": "PASS"
            if isinstance(git_state, Mapping) and git_state.get("dirty") is False
            else "REJECT",
            "detail": git_error
            or (
                f"commit={git_state.get('commit')}, status_entries={git_state.get('status_entry_count')}"
                if isinstance(git_state, Mapping)
                else "unavailable"
            ),
        },
        {
            "name": "hold_release_manifest",
            "status": "PASS" if hold_payload and not hold_errors and not hold_error else "FAIL",
            "detail": hold_error or ("; ".join(hold_errors) if hold_errors else "2 hold atoms excluded"),
        },
        {
            "name": "policy_adapter_matrix",
            "status": "PASS" if adapter_matrix["ok"] else "FAIL",
            "detail": "six ordinary mappings and six dangerous-gate cases",
        },
        {
            "name": "v6_contract_audit",
            "status": "PASS"
            if isinstance(contract_audit, Mapping) and contract_audit.get("ok") is True
            else "FAIL",
            "detail": contract_error
            or (
                f"issues={len(contract_audit.get('issues') or [])}, contracts={contract_audit.get('contract_count')}"
                if isinstance(contract_audit, Mapping)
                else "unavailable"
            ),
        },
        {
            "name": "six_state_table_coverage",
            "status": "PASS"
            if isinstance(six_state_coverage, Mapping)
            and six_state_coverage.get("status") == "PASS"
            else "FAIL",
            "detail": six_state_error
            or (
                f"tables={six_state_coverage.get('table_count')}, "
                f"rows={six_state_coverage.get('row_count')}, "
                f"states={six_state_coverage.get('all_tables_cover_all_six_states')}"
                if isinstance(six_state_coverage, Mapping)
                else "unavailable"
            ),
        },
        {
            "name": "candidate_manifest_build",
            "status": "PASS" if candidate_manifest else "REJECT",
            "detail": str(candidate_error) if candidate_error else "candidate built",
        },
        {
            "name": "wheel_build_artifact",
            "status": wheel_state["status"],
            "detail": f"{wheel_state.get('path')} sha256={wheel_state.get('sha256')}",
        },
        {
            "name": "sbom",
            "status": sbom_state["status"],
            "detail": f"{sbom_state.get('path')} sha256={sbom_state.get('sha256')}",
        },
        {
            "name": "uv_lock",
            "status": lock_state["status"],
            "detail": f"packages={lock_state.get('package_count')}, sha256={lock_state.get('sha256')}",
        },
        {
            "name": "v6_inventory",
            "status": "FAIL" if inventory_error or (inventory or {}).get("issues") else "PASS",
            "detail": inventory_error
            or f"issues={len((inventory or {}).get('issues') or [])}, atoms={(inventory or {}).get('atom_counts')}",
        },
    ]

    evidence = [
        {
            "name": "hold_release_manifest",
            "path": str(args.hold_manifest),
            "sha256": sha256_file(args.hold_manifest),
        },
        {
            "name": "policy_adapter_contract",
            "path": str(args.contract_out),
            "sha256": sha256_file(args.contract_out),
        },
    ]
    for name, path in (("wheel", wheel), ("sbom", sbom), ("uv_lock", lockfile)):
        if path is not None and path.is_file():
            evidence.append({"name": name, "path": str(path), "sha256": sha256_file(path)})

    candidate_status = (
        "REJECTED_DIRTY_WORKTREE"
        if isinstance(candidate_error, CandidateBuildError) and "dirty" in str(candidate_error)
        else (
            "BUILT_LOCAL_CANDIDATE"
            if candidate_manifest and not (candidate_manifest.get("blockers") or [])
            else ("BUILT_HOLD" if candidate_manifest else "NOT_GENERATED")
        )
    )
    hold_summary = {
        "hold_atom_count": (hold_payload or {}).get("hold_atom_count"),
        "hold_feature_ids": (hold_payload or {}).get("hold_feature_ids") or [],
        "strategy_review_status": ((hold_payload or {}).get("strategy_layer_review") or {}).get("status"),
        "neutral_clears_hold": ((hold_payload or {}).get("strategy_layer_review") or {}).get("neutral_clears_hold"),
        "atoms": [
            {
                "feature_id": atom.get("feature_id"),
                "scope": atom.get("scope"),
                "truth_table_status": atom.get("truth_table_status"),
                "release_included": atom.get("release_included"),
                "required_strategy_action": atom.get("required_strategy_action"),
            }
            for atom in (hold_payload or {}).get("atoms") or []
        ],
    }
    blockers = set((candidate_manifest or {}).get("blockers") or [])
    review = ((hold_payload or {}).get("strategy_layer_review") or {})
    gaps = _gaps(
        candidate_error=candidate_error,
        inventory=inventory or {},
        hold_payload=hold_payload or {},
        wheel=wheel_state,
        sbom=sbom_state,
        candidate_manifest=candidate_manifest,
    )
    production_status = (
        "READY_FOR_EXTERNAL_REVIEW"
        if candidate_manifest and not gaps
        else "HOLD"
    )
    hardware_deployment = (
        ((candidate_manifest or {}).get("target") or {}).get(
            "deployment_status", "DEFERRED_TARGET_ENV"
        )
    )
    production_gates = [
        {"name": "v6 candidate manifest", "status": candidate_status},
        {
            "name": "v6 gold",
            "status": "BOUND" if ((candidate_manifest or {}).get("data") or {}).get("gold") else "MISSING",
        },
        {
            "name": "v6 holdout one-time consumption",
            "status": "CONSUMED"
            if (((candidate_manifest or {}).get("data") or {}).get("holdout") or {}).get("consumed") is True
            else "UNCONSUMED"
            if (((candidate_manifest or {}).get("data") or {}).get("holdout"))
            else "MISSING",
        },
        {
            "name": "strategy-layer hold review",
            "status": "APPROVED" if review.get("status") == "approved" else "PENDING",
        },
        {
            "name": "target hardware smoke test",
            "status": ((candidate_manifest or {}).get("target") or {}).get("deployment_status", "DEFERRED_TARGET_ENV"),
        },
        {
            "name": "external approval and signatures",
            "status": "MISSING"
            if {"external.production_approval_missing", "production.signature_missing"}.intersection(blockers)
            else "BOUND",
        },
        {"name": "production release", "status": "READY_FOR_REVIEW" if not gaps else "HOLD"},
    ]
    acceptance = [
        ".venv/bin/python -m pytest -q -p no:cacheprovider tests/test_v6_policy_adapter.py tests/test_v6_release_evidence.py",
        ".venv/bin/python scripts/build_v6_hold_release_manifest.py",
        ".venv/bin/python scripts/build_v6_candidate_manifest.py --candidate-id <id> --wheel <wheel> --sbom <sbom> --model-profile <profile> --out <manifest-outside-repo>",
        ".venv/bin/python scripts/verify_v6_candidate_manifest.py --manifest <manifest-outside-repo> --root .",
    ]
    report = {
        "schema_version": "pol2-v6-wp10-release-report-v1",
        "generated_at": generated_at,
        "candidate_id": args.candidate_id,
        "candidate_status": candidate_status,
        "production_status": production_status,
        "production_ready": False,
        "hardware_deployment": hardware_deployment,
        "git": git_state or {"error": git_error},
        "local_checks": checks,
        "hold_release": hold_summary,
        "policy_adapter": {
            "contract_version": adapter_contract["contract_version"],
            "contract_path": str(args.contract_out),
            "contract_sha256": sha256_file(args.contract_out),
            "neutral_is_safety_clearance": False,
            "dangerous_gate_required": True,
            **adapter_matrix,
        },
        "v6_inventory": inventory,
        "v6_contract_audit": contract_audit,
        "six_state_coverage": six_state_coverage,
        "candidate_manifest": candidate_manifest,
        "evidence": evidence,
        "gaps": gaps,
        "production_gates": production_gates,
        "acceptance_commands": acceptance,
    }
    report["report_digest"] = sha256_text(canonical_json(report))
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--candidate-id", default="v6-wp10-local-audit")
    parser.add_argument("--wheel", type=Path)
    parser.add_argument("--lockfile", type=Path, default=Path("uv.lock"))
    parser.add_argument("--sbom", type=Path)
    parser.add_argument("--model-profile", default="deepseek-opencodex")
    parser.add_argument("--gold", type=Path, action="append", default=[])
    parser.add_argument("--runtime-trace", type=Path, action="append", default=[])
    parser.add_argument("--evidence", type=Path, action="append", default=[])
    parser.add_argument("--target-smoke-evidence", type=Path, action="append", default=[])
    parser.add_argument("--external-approval", type=Path)
    parser.add_argument("--signature-attestation", type=Path)
    parser.add_argument("--holdout-dataset-dir", type=Path)
    parser.add_argument("--holdout-run-manifest", type=Path)
    parser.add_argument("--target-fingerprint")
    parser.add_argument(
        "--target-deployment-status",
        default="DEFERRED_TARGET_ENV",
        choices=("DEFERRED_TARGET_ENV", "TARGET_FINGERPRINT_BOUND", "SMOKE_TESTED"),
    )
    parser.add_argument("--hold-manifest", type=Path, default=DEFAULT_HOLD)
    parser.add_argument("--contract-out", type=Path, default=DEFAULT_CONTRACT)
    parser.add_argument("--out-json", type=Path, default=DEFAULT_JSON)
    parser.add_argument("--out-md", type=Path, default=DEFAULT_MD)
    parser.add_argument("--generated-at")
    args = parser.parse_args(argv)

    report = build_report(args)
    args.out_json.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    args.out_md.parent.mkdir(parents=True, exist_ok=True)
    args.out_md.write_text(_render_markdown(report), encoding="utf-8")
    print(
        json.dumps(
            {
                "ok": True,
                "candidate_status": report["candidate_status"],
                "production_status": report["production_status"],
                "out_json": str(args.out_json),
                "out_md": str(args.out_md),
                "gaps": len(report["gaps"]),
                "report_digest": report["report_digest"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
