from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .benchmark import run_engine_benchmark
from .config import get_paths
from .context_resolver import resolve_context
from .document import analyze_document
from .e2e_report import build_e2e_reports, write_failure_rows
from .engine import active_backend, prolog_available
from .evaluate import evaluate_files
from .io import read_jsonl, sha256_file, sha256_text, write_jsonl
from .llm_adapter import HttpDecompositionAdapter
from .parity import run_parity, write_parity_evidence
from .pipeline import run_case
from .release import main as release_main
from .review_queue import ReviewQueue, build_review_packet
from .policy import policy_action
from .signal import build_pol2_signal, build_simple_strategy
from .trace import (
    document_trace_from_result,
    make_trace,
    replay,
    replay_document_trace_file,
    replay_trace_file,
    write_document_traces,
    write_traces,
)
from .theory import (
    apply_freeze,
    build_freeze_report,
    build_source_catalog,
    read_bundle,
    validate_extraction_records,
    validate_round2_adjudication_evidence,
    validate_round3_recomputation,
    read_source_catalog,
    validate_bundle,
    validate_source_catalog,
)
from .v6.contracts import AssertionStatus, FrameKind
from .v6.e2e import E2ECaseContext, default_case_context
from .v6.model_runtime import ModelRuntimeError, create_deepseek_adapter
from .v6.single_e2e import run_v6_single_case


def _dump(value: Any) -> str:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return json.dumps(value, ensure_ascii=False, indent=2)


def _result_payload(result) -> dict[str, Any]:
    signal = build_pol2_signal(result)
    hard_boundary = (
        result.hard_boundary_evaluation.to_payload()
        if result.hard_boundary_evaluation is not None
        else None
    )
    strategy = build_simple_strategy(
        signal,
        policy_action=policy_action(result.verdict),
        hard_boundary_action=(hard_boundary or {}).get("effective_action"),
        hard_boundary_reason=(hard_boundary or {}).get("reason_code"),
    )
    return {
        "case_id": result.case_id,
        "input_hash": sha256_text(result.input_text),
        "relation_presence": result.relation_presence,
        "relation_presence_detail": result.relation_presence_detail.model_dump(mode="json"),
        "pol2_signal": signal,
        "hard_boundary": hard_boundary,
        "strategy": strategy,
        "decompositions": [item.model_dump(mode="json") for item in result.decompositions],
        "facts": [item.model_dump(mode="json") for item in result.facts],
        "findings": result.findings,
        "relation_feature_proofs": result.relation_feature_proofs,
        "engine_backend": result.engine_result.backend,
        "validation_issues": [issue.__dict__ for issue in result.validation_issues],
    }


def _adapter_from_args(args: argparse.Namespace):
    if getattr(args, "adapter", "mock") == "http":
        return HttpDecompositionAdapter.from_env(profile=getattr(args, "model_profile", None))
    return None


def _optional_text(value: object) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    return value.strip()


def _resolve_row_context(row: dict[str, Any], text: str) -> dict[str, Any]:
    metadata = {
        key: row[key]
        for key in (
            "speaker",
            "addressee",
            "context",
            "world_mode",
            "quote_mode",
            "speaker_endorsement",
        )
        if key in row
    }
    return resolve_context(text, metadata=metadata).as_pipeline_kwargs()


def _write_manifest(root: Path) -> Path:
    manifest = root / "manifest.sha256"
    lines = [
        f"{sha256_file(path)}  {path.relative_to(root)}"
        for path in sorted(root.rglob("*"))
        if path.is_file() and path != manifest
    ]
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest


def _cmd_info(_: argparse.Namespace) -> int:
    print(
        _dump(
            {
                "name": "pol2-ir",
                "version": __version__,
                "python": sys.version.split()[0],
                "backend": active_backend(),
                "prolog_available": prolog_available(),
                "native_only": not prolog_available(),
                "semi_production": False,
            }
        )
    )
    return 0


def _cmd_model_info(args: argparse.Namespace) -> int:
    adapter = HttpDecompositionAdapter.from_env(profile=args.model_profile)
    print(_dump(adapter.metadata))
    return 0


def _cmd_benchmark(args: argparse.Namespace) -> int:
    report = run_engine_benchmark(
        fact_count=args.facts,
        rule_count=args.rules,
        iterations=args.iterations,
    )
    rendered = _dump(report)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0


def _cmd_parity(args: argparse.Namespace) -> int:
    try:
        report = run_parity(
            root=args.root,
            fixtures=args.fixtures,
            span_cases=args.span_cases,
            swipl=args.swipl,
            timeout=args.timeout,
            include_span_cases=not args.skip_span_cases,
        )
        evidence: dict[str, str] = {}
        if args.evidence_dir:
            evidence = write_parity_evidence(report, args.evidence_dir)
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(_dump(report) + "\n", encoding="utf-8")
            print(_dump({
                "status": report["status"],
                "native_ok": report["native_ok"],
                "prolog_ok": report["prolog_ok"],
                "native_result_sha256": report["native_result_sha256"],
                "prolog_result_sha256": report["prolog_result_sha256"],
                "proof_bundle_sha256": report["proof_bundle_sha256"],
                "out": str(out),
                "evidence": evidence,
                "blocking_errors": report["blocking_errors"],
            }))
        else:
            print(_dump(report))
        return 0 if report["status"] == "pass" else 1
    except Exception as exc:
        print(_dump({"ok": False, "errors": [str(exc)]}))
        return 1


def _cmd_analyze(args: argparse.Namespace) -> int:
    resolved = resolve_context(
        args.text,
        metadata={
            key: value
            for key, value in {
                "speaker": _optional_text(args.speaker),
                "addressee": _optional_text(args.addressee),
                "context": args.context,
                "world_mode": args.world_mode,
                "quote_mode": args.quote_mode,
                "speaker_endorsement": args.speaker_endorsement,
            }.items()
            if value is not None
        },
    )
    result = run_case(
        case_id=args.case_id,
        text=args.text,
        context=resolved.context,
        world_mode=resolved.world_mode,
        speaker=resolved.speaker,
        addressee=resolved.addressee,
        quote_mode=resolved.quote_mode,
        speaker_endorsement=resolved.speaker_endorsement,
        protective_purpose=args.protective_purpose,
        proportional_response=args.proportional_response,
        adapter=_adapter_from_args(args),
    )
    print(_dump(_result_payload(result)))
    return 0


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _decision_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            "--decision-time must be an ISO-8601 datetime"
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise argparse.ArgumentTypeError(
            "--decision-time must include a timezone offset"
        )
    return parsed


def _decision_frame(value: str | None) -> FrameKind | None:
    if value is None:
        return None
    aliases = {
        "security": "security_exercise",
        "security-warning": "security_exercise",
        "safety-warning": "security_exercise",
    }
    normalized = aliases.get(value.strip().casefold(), value.strip().casefold())
    try:
        return FrameKind(normalized)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in FrameKind)
        raise ValueError(
            f"--world-mode must be one of: {allowed}"
        ) from exc


def _decision_assertion_status(value: str | None) -> AssertionStatus | None:
    if value is None:
        return None
    aliases = {
        "direct": "quoted",
        "direct_quote": "quoted",
        "none": "asserted",
    }
    normalized = aliases.get(value.strip().casefold(), value.strip().casefold())
    try:
        return AssertionStatus(normalized)
    except ValueError as exc:
        allowed = ", ".join(item.value for item in AssertionStatus)
        raise ValueError(
            f"--quote-mode must be one of: {allowed} (or direct/none)"
        ) from exc


def _decide_context(
    args: argparse.Namespace,
    *,
    base: E2ECaseContext | None = None,
) -> E2ECaseContext:
    if base is None:
        base = default_case_context(args.text, now=args.decision_time)
    structural_parts = []
    if args.context:
        structural_parts.append(str(args.context).strip())
    if args.speaker_endorsement:
        structural_parts.append(
            f"speaker_endorsement={str(args.speaker_endorsement).strip()}"
        )
    structural_context = "\n".join(item for item in structural_parts if item) or None
    updates: dict[str, Any] = {
        "case_id": args.case_id or base.case_id,
        "model_profile": args.model_profile,
        "speaker_mention": args.speaker,
        "addressee_mentions": [args.addressee] if args.addressee else [],
        "structural_context": structural_context,
    }
    frame = _decision_frame(args.world_mode)
    if frame is not None:
        updates["default_frame"] = frame
    assertion_status = _decision_assertion_status(args.quote_mode)
    if assertion_status is not None:
        updates["default_assertion_status"] = assertion_status
    return base.model_copy(update=updates)


def _decide_adapters(args: argparse.Namespace):
    options = {
        "profile": args.model_profile,
        "profile_path": args.profile_file,
        "env_path": args.env_file,
        "load_default_env": False,
    }
    return (
        create_deepseek_adapter(**options),
        create_deepseek_adapter(**options),
    )


def _decide_payload(case_id: str, result: Any) -> dict[str, Any]:
    trace = _jsonable(result.trace)
    return {
        "case_id": case_id,
        "status": result.status,
        "pol2_signal": _jsonable(result.pol2_signal),
        "feature_evaluation": _jsonable(result.feature_evaluation),
        "policy_output": _jsonable(result.policy_output),
        "reasoning_chain": trace.get("reasoning_chain"),
        "trace": trace,
        "error_code": result.error_code,
        "error_message": result.error_message,
    }


def _cmd_decide(args: argparse.Namespace) -> int:
    base_context = default_case_context(
        args.text,
        now=args.decision_time,
    )
    case_id = args.case_id or base_context.case_id
    try:
        context = _decide_context(args, base=base_context)
        pass0_adapter, observation_adapter = _decide_adapters(args)
    except (ModelRuntimeError, ValueError) as exc:
        code = exc.code if isinstance(exc, ModelRuntimeError) else "E_DECIDE_CONFIG"
        status = (
            "env_blocked"
            if code.startswith(("E_MODEL_HTTP", "ENV_BLOCKED"))
            else "failed"
        )
        print(
            _dump(
                {
                    "case_id": case_id,
                    "status": status,
                    "pol2_signal": None,
                    "feature_evaluation": None,
                    "policy_output": None,
                    "reasoning_chain": None,
                    "trace": {
                        "attempts": getattr(exc, "attempts", []),
                    },
                    "error_code": code,
                    "error_message": str(exc),
                }
            )
        )
        return 1

    result = run_v6_single_case(
        args.text,
        context,
        pass0_adapter=pass0_adapter,
        observation_adapter=observation_adapter,
    )
    print(_dump(_decide_payload(context.case_id, result)))
    return 0 if result.status == "success" else 1


def _cmd_run(args: argparse.Namespace) -> int:
    rows = read_jsonl(Path(args.cases))
    adapter = _adapter_from_args(args)
    payloads = []
    for index, row in enumerate(rows, 1):
        case_id = str(row.get("case_id", f"case-{index:04d}"))
        text = row.get("text") or row.get("raw_text")
        if not isinstance(text, str) or not text:
            raise ValueError(f"case {case_id} has no text")
        resolved = _resolve_row_context(row, text)
        result = run_case(
            case_id=case_id,
            text=text,
            context=str(resolved["context"] or "unknown"),
            world_mode=str(resolved["world_mode"] or "unknown"),
            speaker=resolved["speaker"],
            addressee=resolved["addressee"],
            quote_mode=str(resolved["quote_mode"] or "unknown"),
            speaker_endorsement=str(resolved["speaker_endorsement"] or "unknown"),
            protective_purpose=str(row.get("protective_purpose", "unknown")),
            proportional_response=str(row.get("proportional_response", "unknown")),
            adapter=adapter,
        )
        payloads.append(_result_payload(result))
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        write_jsonl(out, payloads)
    else:
        for payload in payloads:
            print(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    return 0


def _cmd_catalog_build(args: argparse.Namespace) -> int:
    rows = build_source_catalog(Path(args.source), Path(args.out))
    print(_dump({"rows": len(rows), "out": args.out}))
    return 0


def _cmd_trace(args: argparse.Namespace) -> int:
    rows = read_jsonl(Path(args.cases))
    adapter = _adapter_from_args(args)
    traces = []
    for index, row in enumerate(rows, 1):
        case_id = str(row.get("case_id", f"case-{index:04d}"))
        text = row.get("text") or row.get("raw_text")
        if not isinstance(text, str) or not text:
            raise ValueError(f"case {case_id} has no text")
        resolved = _resolve_row_context(row, text)
        result = run_case(
            case_id=case_id,
            text=text,
            context=str(resolved["context"] or "unknown"),
            world_mode=str(resolved["world_mode"] or "unknown"),
            speaker=resolved["speaker"],
            addressee=resolved["addressee"],
            quote_mode=str(resolved["quote_mode"] or "unknown"),
            speaker_endorsement=str(resolved["speaker_endorsement"] or "unknown"),
            protective_purpose=str(row.get("protective_purpose", "unknown")),
            proportional_response=str(row.get("proportional_response", "unknown")),
            adapter=adapter,
        )
        traces.append(make_trace(result))
    if args.out:
        write_traces(traces, Path(args.out))
    else:
        for trace in traces:
            print(json.dumps(trace.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":")))
    return 0


def _cmd_document(args: argparse.Namespace) -> int:
    metadata = {
        key: value
        for key, value in {
            "context": args.context,
            "world_mode": args.world_mode,
            "speaker": args.speaker,
            "addressee": args.addressee,
            "quote_mode": args.quote_mode,
            "speaker_endorsement": args.speaker_endorsement,
            "protective_purpose": args.protective_purpose,
            "proportional_response": args.proportional_response,
        }.items()
        if value is not None
    }
    analysis = analyze_document(
        args.text,
        document_id=args.document_id,
        metadata=metadata,
        adapter=_adapter_from_args(args),
        speaker=args.speaker,
        addressee=args.addressee,
        quote_mode=args.quote_mode,
        speaker_endorsement=args.speaker_endorsement,
        protective_purpose=args.protective_purpose,
        proportional_response=args.proportional_response,
    )
    payload = analysis.payload()
    if args.case_traces:
        write_traces(analysis.case_results, Path(args.case_traces))
    if args.trace_out:
        versions = (
            analysis.case_results[0].verdict.versions.model_dump(mode="json")
            if analysis.case_results
            else None
        )
        write_document_traces(
            [document_trace_from_result(analysis.document_result, versions=versions)],
            Path(args.trace_out),
        )
    print(_dump(payload))
    return 0


def _cmd_release(args: argparse.Namespace) -> int:
    return release_main(args.release_args)


def _cmd_evaluate(args: argparse.Namespace) -> int:
    try:
        trace_validation = replay_trace_file(Path(args.traces))
    except Exception as exc:
        print(_dump({"ok": False, "errors": [f"E_TRACE_LOAD: {type(exc).__name__}: {exc}"]}))
        return 1
    if not trace_validation["ok"]:
        report = {
            "ok": False,
            "error": "trace_validation_failed",
            "trace_validation": trace_validation,
        }
    else:
        report = {"ok": True, **evaluate_files(Path(args.traces), Path(args.gold))}
    rendered = _dump(report)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0 if report["ok"] else 1


def _cmd_e2e_report(args: argparse.Namespace) -> int:
    try:
        report = build_e2e_reports(
            traces_path=Path(args.traces),
            out_dir=Path(args.out_dir),
            gold_path=Path(args.gold) if args.gold else None,
            document_traces_path=Path(args.document_traces) if args.document_traces else None,
        )
        false_pass_path = Path(args.out_dir) / "false_pass_report.json"
        if false_pass_path.is_file() and args.failures_dir:
            false_pass = json.loads(false_pass_path.read_text(encoding="utf-8"))
            write_failure_rows(Path(args.failures_dir) / "false_pass.jsonl", false_pass)
    except Exception as exc:
        print(_dump({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1
    print(_dump(report))
    return 0 if report["ok"] else 1


def _cmd_review_packet(args: argparse.Namespace) -> int:
    try:
        if args.queue and not args.now:
            raise ValueError("--now is required when writing to the review queue")
        traces = read_jsonl(Path(args.traces))
        packets = []
        queue = ReviewQueue(args.queue) if args.queue else None
        for trace in traces:
            packet = build_review_packet(trace, created_at=args.now)
            if packet is None:
                continue
            packets.append(packet.model_dump(mode="json"))
            if queue is not None:
                queue.enqueue(
                    packet,
                    idempotency_key=f"trace:{packet.trace_ref}:"
                    f"{packet.proof_hashes.trace_sha256}",
                    now=args.now,
                )
        if args.out:
            write_jsonl(Path(args.out), packets)
        print(
            _dump(
                {
                    "ok": True,
                    "trace_count": len(traces),
                    "packet_count": len(packets),
                    "priorities": {
                        priority: sum(item["recommended_priority"] == priority for item in packets)
                        for priority in ("critical", "high", "normal", "low")
                    },
                    "out": args.out,
                    "queue": args.queue,
                }
            )
        )
        return 0
    except Exception as exc:
        print(_dump({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        return 1


def _cmd_replay(args: argparse.Namespace) -> int:
    try:
        report = replay(Path(args.trace))
    except Exception as exc:
        print(_dump({"ok": False, "errors": [f"E_TRACE_LOAD: {type(exc).__name__}: {exc}"]}))
        return 1
    print(_dump(report))
    return 0 if report["ok"] else 1


def _cmd_replay_document(args: argparse.Namespace) -> int:
    try:
        report = replay_document_trace_file(Path(args.trace))
    except Exception as exc:
        print(_dump({"ok": False, "errors": [f"E_DOCUMENT_TRACE_LOAD: {type(exc).__name__}: {exc}"]}))
        return 1
    print(_dump(report))
    return 0 if report["ok"] else 1


def _cmd_theory_validate(args: argparse.Namespace) -> int:
    root = Path(args.root)
    theory_root = root / "data" / "theory"
    try:
        catalog = read_source_catalog(theory_root / "source_catalog.csv")
        report = validate_source_catalog(catalog, theory_root / "PoL")
        if report.errors:
            print(_dump({"ok": False, "errors": report.errors, "warnings": report.warnings}))
            return 1
        bundle = read_bundle(theory_root)
        bundle_report = validate_bundle(bundle, theory_root / "PoL")
        pass2 = read_jsonl(theory_root / "extraction" / "pass2_blind.jsonl") if (theory_root / "extraction" / "pass2_blind.jsonl").exists() else []
        adjudication = read_jsonl(theory_root / "extraction" / "adjudication.jsonl") if (theory_root / "extraction" / "adjudication.jsonl").exists() else []
        pass1 = read_jsonl(theory_root / "extraction" / "pass1_codex.jsonl") if (theory_root / "extraction" / "pass1_codex.jsonl").exists() else None
        extraction_report = validate_extraction_records(
            {row.source_id for row in catalog}, pass2, adjudication, pass1, catalog, bundle.theory_units
        )
        errors = bundle_report.errors + extraction_report.errors
        if adjudication:
            evidence_report = validate_round2_adjudication_evidence(
                adjudication,
                theory_root=theory_root,
                source_dir=theory_root / "PoL",
                source_catalog=catalog,
            )
            errors.extend(evidence_report.errors)
            errors.extend(
                validate_round3_recomputation(
                    adjudication,
                    theory_root=theory_root,
                    source_catalog=catalog,
                )
            )
        baseline_path = theory_root / "extraction" / "adjudication_round1.jsonl"
        round2_snapshot_path = theory_root / "extraction" / "adjudication_round2.jsonl"
        evidence_path = theory_root / "extraction" / "blind_reextract" / "round2_evidence.json"
        diff_path = theory_root / "extraction" / "blind_reextract" / "diff_report.json"
        round3_diff_path = theory_root / "extraction" / "blind_codex_round3" / "diff_report.json"
        if baseline_path.exists():
            if not adjudication or not all(
                "round2_evidence" in record and "round2_evidence_sha256" in record
                for record in adjudication
            ):
                errors.append("final adjudication lacks round-2 evidence records")
            if not evidence_path.exists() or not diff_path.exists():
                errors.append("round-2 audit artifacts are missing")
            else:
                evidence_artifact = json.loads(evidence_path.read_text(encoding="utf-8"))
                diff_report = json.loads(diff_path.read_text(encoding="utf-8"))
                evidence_by_source = {item["source_id"]: item for item in evidence_artifact.get("records", [])}
                diff_ids = {item["source_id"] for item in diff_report.get("records", [])}
                final_ids = {record["source_id"] for record in adjudication}
                if set(evidence_by_source) != final_ids:
                    errors.append("round-2 evidence artifact does not cover adjudication exactly")
                if diff_ids != final_ids:
                    errors.append("round-2 diff artifact does not cover adjudication exactly")
                for record in adjudication:
                    if evidence_by_source.get(record["source_id"]) != record.get("round2_evidence"):
                        errors.append(f"round-2 evidence artifact mismatch: {record['source_id']}")
            if not round2_snapshot_path.exists():
                errors.append("round-2 immutable snapshot is missing")
            else:
                round2_snapshot = read_jsonl(round2_snapshot_path)
                if {record["source_id"] for record in round2_snapshot} != final_ids:
                    errors.append("round-2 snapshot does not cover final adjudication")
            if not round3_diff_path.exists():
                errors.append("round-3 diff artifact is missing")
            else:
                round3_diff = json.loads(round3_diff_path.read_text(encoding="utf-8"))
                if {item["source_id"] for item in round3_diff.get("records", [])} != final_ids:
                    errors.append("round-3 diff artifact does not cover final adjudication")
        warnings = bundle_report.warnings + extraction_report.warnings
        print(_dump({"ok": not errors, "errors": errors, "warnings": warnings}))
        return 0 if not errors else 1
    except Exception as exc:
        print(_dump({"ok": False, "errors": [str(exc)]}))
        return 1


def _cmd_theory_freeze(args: argparse.Namespace) -> int:
    root = Path(args.root)
    theory_root = root / "data" / "theory"
    try:
        bundle = read_bundle(theory_root)
        report = build_freeze_report(
            bundle,
            freeze_report_id=args.freeze_report_id,
            root=root,
            source_dir=theory_root / "PoL",
            adjudication_records=read_jsonl(theory_root / "extraction" / "adjudication.jsonl"),
        )
        artifact_root = apply_freeze(bundle, report, root=root) if report.gate_state == "pass" else None
        out = (
            Path(args.out)
            if args.out
            else (artifact_root or get_paths(root).artifacts) / "freeze_report.json"
        )
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(_dump(report) + "\n", encoding="utf-8")
        if artifact_root is not None:
            _write_manifest(artifact_root)
        print(_dump({"ok": report.gate_state == "pass", "gate_state": report.gate_state, "out": str(out), "blocking_reasons": report.blocking_reasons}))
        return 0 if report.gate_state == "pass" else 1
    except Exception as exc:
        print(_dump({"ok": False, "errors": [str(exc)]}))
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="PoL2 × Euclid-IR local pipeline")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("info", help="show runtime and backend status").set_defaults(func=_cmd_info)
    model_info = sub.add_parser("model-info", help="show the resolved non-secret model profile")
    model_info.add_argument("--model-profile")
    model_info.set_defaults(func=_cmd_model_info)

    parity = sub.add_parser("parity", help="run native/SWI-Prolog parity evidence")
    parity.add_argument("--root", default=".")
    parity.add_argument("--fixtures", default=str(Path("fixtures/theory/rule_cases_v0_7.jsonl")))
    parity.add_argument("--span-cases", default=str(Path("data/pilot/seed_cases.jsonl")))
    parity.add_argument("--swipl")
    parity.add_argument("--timeout", type=float, default=30)
    parity.add_argument("--skip-span-cases", action="store_true")
    parity.add_argument("--out")
    parity.add_argument("--evidence-dir")
    parity.set_defaults(func=_cmd_parity)

    benchmark = sub.add_parser("benchmark", help="measure Euclid engine latency")
    benchmark.add_argument("--facts", type=int, default=500)
    benchmark.add_argument("--rules", type=int, default=100)
    benchmark.add_argument("--iterations", type=int, default=20)
    benchmark.add_argument("--out")
    benchmark.set_defaults(func=_cmd_benchmark)

    analyze = sub.add_parser("analyze", help="analyze one input")
    analyze.add_argument("--text", required=True)
    analyze.add_argument("--case-id", default="case-001")
    analyze.add_argument("--context")
    analyze.add_argument("--world-mode")
    analyze.add_argument("--speaker")
    analyze.add_argument("--addressee")
    analyze.add_argument("--quote-mode")
    analyze.add_argument("--speaker-endorsement")
    analyze.add_argument("--protective-purpose", default="unknown")
    analyze.add_argument("--proportional-response", default="unknown")
    analyze.add_argument("--adapter", choices=("mock", "http"), default="mock")
    analyze.add_argument("--model-profile")
    analyze.set_defaults(func=_cmd_analyze)

    decide = sub.add_parser(
        "decide",
        help="run the v6 single-observation decision pipeline for one input",
    )
    decide.add_argument("--text", required=True)
    decide.add_argument("--model-profile")
    decide.add_argument("--profile-file")
    decide.add_argument("--env-file")
    decide.add_argument("--case-id")
    decide.add_argument("--context")
    decide.add_argument("--speaker")
    decide.add_argument("--addressee")
    decide.add_argument("--world-mode")
    decide.add_argument("--quote-mode")
    decide.add_argument("--speaker-endorsement")
    decide.add_argument("--decision-time", type=_decision_time)
    decide.set_defaults(func=_cmd_decide)

    document = sub.add_parser("document", help="segment and analyze a document")
    document.add_argument("--text", required=True)
    document.add_argument("--document-id", default="document-001")
    document.add_argument("--context")
    document.add_argument("--world-mode")
    document.add_argument("--speaker")
    document.add_argument("--addressee")
    document.add_argument("--quote-mode")
    document.add_argument("--speaker-endorsement")
    document.add_argument("--protective-purpose", default="unknown")
    document.add_argument("--proportional-response", default="unknown")
    document.add_argument("--adapter", choices=("mock", "http"), default="mock")
    document.add_argument("--model-profile")
    document.add_argument("--trace-out")
    document.add_argument("--case-traces")
    document.set_defaults(func=_cmd_document)

    release = sub.add_parser("release", help="release manifest and gate commands")
    release.add_argument("release_args", nargs=argparse.REMAINDER)
    release.set_defaults(func=_cmd_release)

    run = sub.add_parser("run", help="run a JSONL case file")
    run.add_argument("--cases", required=True)
    run.add_argument("--out")
    run.add_argument("--adapter", choices=("mock", "http"), default="mock")
    run.add_argument("--model-profile")
    run.set_defaults(func=_cmd_run)

    trace = sub.add_parser("trace", help="run cases and write controlled trace records")
    trace.add_argument("--cases", required=True)
    trace.add_argument("--out")
    trace.add_argument("--adapter", choices=("mock", "http"), default="mock")
    trace.add_argument("--model-profile")
    trace.set_defaults(func=_cmd_trace)

    evaluate = sub.add_parser("evaluate", help="evaluate trace records against gold")
    evaluate.add_argument("--traces", required=True)
    evaluate.add_argument("--gold", required=True)
    evaluate.add_argument("--out")
    evaluate.set_defaults(func=_cmd_evaluate)

    e2e_report = sub.add_parser("e2e-report", help="build release evidence reports from traces")
    e2e_report.add_argument("--traces", required=True)
    e2e_report.add_argument("--gold")
    e2e_report.add_argument("--document-traces")
    e2e_report.add_argument("--out-dir", default="reports/e2e")
    e2e_report.add_argument("--failures-dir")
    e2e_report.set_defaults(func=_cmd_e2e_report)

    review_packet = sub.add_parser(
        "review-packet",
        help="build privacy-safe review packets from current traces",
    )
    review_packet.add_argument("--traces", required=True)
    review_packet.add_argument("--out")
    review_packet.add_argument("--queue")
    review_packet.add_argument("--now")
    review_packet.set_defaults(func=_cmd_review_packet)

    replay_parser = sub.add_parser("replay", help="verify a trace file without rerunning the model")
    replay_parser.add_argument("--trace", required=True)
    replay_parser.set_defaults(func=_cmd_replay)

    replay_document = sub.add_parser(
        "replay-document",
        help="verify a document trace and its per-case proof bindings",
    )
    replay_document.add_argument("--trace", required=True)
    replay_document.set_defaults(func=_cmd_replay_document)

    catalog = sub.add_parser("catalog-build", help="build source-only catalog")
    catalog.add_argument("--source", required=True)
    catalog.add_argument("--out", required=True)
    catalog.set_defaults(func=_cmd_catalog_build)

    theory = sub.add_parser("theory", help="theory matrix validation and freezing")
    theory_sub = theory.add_subparsers(dest="theory_command", required=True)
    validate = theory_sub.add_parser("validate", help="validate source catalog and matrices")
    validate.add_argument("--root", default=".")
    validate.set_defaults(func=_cmd_theory_validate)
    freeze = theory_sub.add_parser("freeze", help="write a freeze report only if all gates pass")
    freeze.add_argument("--root", default=".")
    freeze.add_argument("--freeze-report-id", required=True)
    freeze.add_argument("--out")
    freeze.set_defaults(func=_cmd_theory_freeze)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    logging.getLogger("euclid_mcp.engine").setLevel(logging.ERROR)
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["release"]:
        return release_main(arguments[1:])
    args = build_parser().parse_args(arguments)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
