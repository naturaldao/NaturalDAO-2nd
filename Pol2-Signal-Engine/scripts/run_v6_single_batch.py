#!/usr/bin/env python3
"""Run a small visible single-observation batch with one sample by default."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import importlib.util
import json
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping

from pol2_ir.v6.model_runtime import create_deepseek_adapter, preflight_model
from pol2_ir.v6.single_e2e import run_v6_single_case


ROOT = Path(__file__).resolve().parents[1]
RUNNER_PATH = ROOT / "scripts/run_v6_real_batch.py"


def _load_runner():
    spec = importlib.util.spec_from_file_location("v6_real_batch_runner", RUNNER_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load v6 real batch runner")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_cases(path: Path) -> list[dict[str, Any]]:
    runner = _load_runner()
    return runner._load_cases(path)


def _case_payload(result: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": result.status,
        "error_code": result.error_code,
        "error_message": result.error_message,
        "trace": result.trace,
        "pol2_signal": (
            result.pol2_signal.model_dump(mode="json")
            if result.pol2_signal is not None
            else None
        ),
        "feature_evaluation": (
            result.feature_evaluation.model_dump(mode="json")
            if result.feature_evaluation is not None
            else None
        ),
        "policy_output": (
            result.policy_output.model_dump(mode="json")
            if result.policy_output is not None
            else None
        ),
        "observation_snapshot": (
            result.observation_snapshot.model_dump(mode="json")
            if result.observation_snapshot is not None
            else None
        ),
    }
    return payload


def _reject_consumed_holdout_path(path: Path) -> None:
    resolved = path.resolve()
    visible_root = (ROOT / "fixtures/v6/real_batch").resolve()
    try:
        resolved.relative_to(visible_root)
    except ValueError:
        raise SystemExit(
            "single-observation batches accept only explicitly visible files "
            f"under {visible_root}"
        ) from None
    lowered = [part.casefold() for part in resolved.parts]
    if "holdout" in lowered or "holdout.jsonl" in lowered:
        raise SystemExit(
            "v6 holdout is sealed and consumed; the single-observation batch "
            "runner accepts only visible non-holdout cases"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--case-id", action="append", default=None)
    parser.add_argument("--max-cases", type=int, default=3)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--profile", default="deepseek-opencodex")
    parser.add_argument(
        "--env-file",
        default=None,
        help="optional explicit environment file; process variables are otherwise used",
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    _reject_consumed_holdout_path(args.cases)
    cases = _load_cases(args.cases)
    if args.case_id:
        wanted = set(args.case_id)
        cases = [item for item in cases if item["case_id"] in wanted]
    cases = cases[: max(args.max_cases, 1)]
    preflight = preflight_model(
        args.profile,
        env_path=args.env_file,
        load_default_env=False,
    )
    if preflight.status != "READY":
        raise SystemExit(json.dumps(asdict(preflight), ensure_ascii=False))
    run_dir = args.output_dir / datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    runner = _load_runner()
    def run_one(case: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
        pass0 = create_deepseek_adapter(
            profile=args.profile,
            env_path=args.env_file,
            load_default_env=False,
        )
        observation = create_deepseek_adapter(
            profile=args.profile,
            env_path=args.env_file,
            load_default_env=False,
        )
        result = run_v6_single_case(
            case["text"],
            runner._case_context(case),
            pass0_adapter=pass0,
            observation_adapter=observation,
        )
        payload = _case_payload(result)
        payload["model_raw_outputs"] = {
            "pass0": list(getattr(pass0, "raw_outputs", [])),
            "observation": list(getattr(observation, "raw_outputs", [])),
        }
        comparison: dict[str, Any] = {
            "field_match": False,
            "field_mismatches": [
                {
                    "code": "single_case_failed",
                    "assertion": "case",
                    "field": "status",
                    "expected": "success",
                    "actual": result.status,
                }
            ],
        }
        if result.status == "success" and result.feature_evaluation is not None:
            comparison = runner.compare_case_fields(
                case,
                {
                    "pol2_signal": payload["pol2_signal"],
                    "feature_evaluation": payload["feature_evaluation"],
                },
            )
        payload["comparison"] = comparison
        payload["model_attempts"] = {
            "pass0": len(getattr(pass0, "attempts", [])),
            "observation": len(getattr(observation, "attempts", [])),
            "total": len(getattr(pass0, "attempts", []))
            + len(getattr(observation, "attempts", [])),
        }
        (run_dir / f"{case['case_id']}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        signal = payload.get("pol2_signal") or {}
        row = {
                "case_id": case["case_id"],
                "status": result.status,
                "signal": signal.get("signal"),
                "expected_signal": case.get("expected_signal"),
                "signal_match": signal.get("signal") in (case.get("allowed_signals") or [case.get("expected_signal")]),
                "field_match": comparison.get("field_match"),
                "model_attempts": payload["model_attempts"]["total"],
                "error_code": result.error_code,
                "error_message": result.error_message,
        }
        return case["case_id"], row

    row_by_case: dict[str, dict[str, Any]] = {}
    workers = min(max(args.workers, 1), len(cases))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(run_one, case): case for case in cases}
        for future in as_completed(futures):
            case_id, row = future.result()
            row_by_case[case_id] = row
            print(
                f"{case_id}\t{row['status']}\t{row['signal']}\t"
                f"{row['expected_signal']}\t{row['field_match']}\t"
                f"calls={row['model_attempts']}",
                flush=True,
            )
    rows = [row_by_case[case["case_id"]] for case in cases]
    summary = {
        "schema_version": "pol2-v6-single-batch-summary-v1",
        "run_dir": str(run_dir.resolve()),
        "total": len(rows),
        "success": sum(row["status"] == "success" for row in rows),
        "signal_match": sum(bool(row["signal_match"]) for row in rows),
        "field_match": sum(bool(row["field_match"]) for row in rows),
        "rows": rows,
    }
    (run_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({"summary": str(run_dir / "summary.json"), **{k: summary[k] for k in ("total", "success", "signal_match", "field_match")}}, ensure_ascii=False))


if __name__ == "__main__":
    main()
