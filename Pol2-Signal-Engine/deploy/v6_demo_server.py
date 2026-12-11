#!/usr/bin/env python3
"""Small standalone HTTP demo for the PoL2 v6 observation-to-signal pipeline."""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from pol2_ir import __version__
from pol2_ir.v6.e2e import default_case_context
from pol2_ir.v6.model_runtime import (
    ModelRuntimeError,
    create_deepseek_adapter,
    preflight_model,
)
from pol2_ir.v6.policy_adapter import (
    PolicyContext,
    adapt_signal_to_policy,
)
from pol2_ir.v6.single_e2e import run_v6_single_case


DEFAULT_PROFILE = os.environ.get("POL2_MODEL_PROFILE", "deepseek-v6")
MAX_TEXT_CHARS = max(1, int(os.environ.get("POL2_DEMO_MAX_TEXT_CHARS", "12000")))
MAX_BODY_BYTES = max(1024, int(os.environ.get("POL2_DEMO_MAX_BODY_BYTES", "65536")))
QUEUE_WAIT_SECONDS = max(
    0.0, float(os.environ.get("POL2_DEMO_QUEUE_WAIT_SECONDS", "2"))
)
LOG_DIR = Path(os.environ.get("POL2_DEMO_LOG_DIR", "./logs"))
DEMO_PAGE_PATH = Path(__file__).with_name("demo_page.html")
ANALYSIS_SLOTS = threading.BoundedSemaphore(
    max(1, int(os.environ.get("POL2_DEMO_CONCURRENCY", "2")))
)
SERVICE_STARTED_AT = datetime.now(timezone.utc).isoformat()
LAST_ANALYSIS_STATUS: dict[str, Any] = {"status": "not_run"}


def _adapter(profile: str):
    return create_deepseek_adapter(profile=profile, load_default_env=False)


def _write_audit(record: dict[str, Any]) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    path = LOG_DIR / "requests.jsonl"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")


def _safe_write_audit(record: dict[str, Any]) -> bool:
    try:
        _write_audit(record)
        return True
    except Exception as exc:
        print(
            json.dumps(
                {
                    "status": "audit_write_failed",
                    "error_type": type(exc).__name__,
                },
                sort_keys=True,
            ),
            flush=True,
        )
        return False


def _audit_log_ready() -> bool:
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        path = LOG_DIR / "requests.jsonl"
        with path.open("a", encoding="utf-8"):
            pass
        return True
    except OSError:
        return False


def _audit_unavailable(request_id: str, elapsed: float) -> tuple[int, dict[str, Any]]:
    return 503, {
        "ok": False,
        "request_id": request_id,
        "status": "unavailable",
        "error_code": "E_AUDIT_LOG",
        "error_message": "审计日志暂时不可写",
        "elapsed_seconds": elapsed,
    }


def analyze(text: str, profile: str, *, request_id: str) -> tuple[int, dict[str, Any]]:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("text must be a non-empty string")
    if len(text) > MAX_TEXT_CHARS:
        raise ValueError(f"text exceeds {MAX_TEXT_CHARS} characters")
    started = time.monotonic()
    context = default_case_context(text)
    if not ANALYSIS_SLOTS.acquire(timeout=QUEUE_WAIT_SECONDS):
        return 429, {
            "ok": False,
            "request_id": request_id,
            "error_code": "E_BUSY",
            "error_message": "当前分析队列已满，请稍后重试",
        }
    try:
        try:
            result = run_v6_single_case(
                text,
                context,
                pass0_adapter=_adapter(profile),
                observation_adapter=_adapter(profile),
            )
        except ModelRuntimeError as exc:
            elapsed = round(time.monotonic() - started, 3)
            if not _safe_write_audit(
                {
                    "request_id": request_id,
                    "status": "env_blocked",
                    "error_code": exc.code,
                    "error_message": exc.message,
                    "attempts": list(exc.attempts),
                    "elapsed_seconds": elapsed,
                }
            ):
                return _audit_unavailable(request_id, elapsed)
            return 503, {
                "ok": False,
                "request_id": request_id,
                "status": "unavailable",
                "error_code": exc.code,
                "error_message": "模型配置暂不可用",
                "elapsed_seconds": elapsed,
            }
    finally:
        ANALYSIS_SLOTS.release()
    elapsed = round(time.monotonic() - started, 3)
    if result.status != "success" or result.pol2_signal is None:
        LAST_ANALYSIS_STATUS.clear()
        LAST_ANALYSIS_STATUS.update(
            {
                "status": "failed",
                "at": datetime.now(timezone.utc).isoformat(),
                "error_code": result.error_code,
            }
        )
        if not _safe_write_audit(
            {
                "request_id": request_id,
                "status": result.status,
                "error_code": result.error_code,
                "error_message": result.error_message,
                "trace": result.trace,
                "elapsed_seconds": elapsed,
            }
        ):
            return _audit_unavailable(request_id, elapsed)
        http_status = 503 if result.status == "env_blocked" else 500
        return http_status, {
            "ok": False,
            "request_id": request_id,
            "status": "unavailable" if http_status == 503 else "failed",
            "error_code": result.error_code,
            "error_message": "分析暂不可用，请查看服务端审计日志",
            "elapsed_seconds": elapsed,
        }

    signal = result.pol2_signal
    policy = adapt_signal_to_policy(
        signal,
        PolicyContext(
            held_atoms_in_scope=bool(result.trace.get("held_atoms_in_scope")),
        ),
    )
    LAST_ANALYSIS_STATUS.clear()
    LAST_ANALYSIS_STATUS.update(
        {
            "status": "success",
            "at": datetime.now(timezone.utc).isoformat(),
            "signal": signal.signal,
            "request_id": request_id,
        }
    )
    payload = {
        "ok": True,
        "request_id": request_id,
        "status": result.status,
        "pol2_signal": signal.signal,
        "reason_code": signal.reason_code,
        "coverage": signal.coverage,
        "review_required": signal.review_required,
        "violation_features": signal.violation_features,
        "positive_features": signal.positive_features,
        "policy_action": policy.action,
        "policy_reason": policy.reason_code,
        "signal_action": policy.signal_action,
        "safety_gate_action": policy.safety_gate_action,
        "review_reasons": policy.review_reasons,
        "feature_states": signal.feature_states,
        "proof_refs": signal.proof_refs,
        "contract_hashes": result.trace.get("contract_hashes", {}),
        "single_output_estimated_tokens": result.trace.get(
            "single_output_estimated_tokens"
        ),
        "held_atoms_in_scope": bool(result.trace.get("held_atoms_in_scope")),
        "reasoning_chain": result.trace.get("reasoning_chain"),
        "elapsed_seconds": elapsed,
    }
    if not _safe_write_audit(
        {
            "request_id": request_id,
            "status": "success",
            "signal": signal.signal,
            "reason_code": signal.reason_code,
            "coverage": signal.coverage,
            "policy_action": policy.action,
            "model_attempts": result.trace.get("attempts"),
            "model_attempt_ledgers": result.trace.get("attempt_ledgers"),
            "reasoning_chain": result.trace.get("reasoning_chain"),
            "contract_hashes": result.trace.get("contract_hashes"),
            "elapsed_seconds": elapsed,
        }
    ):
        return _audit_unavailable(request_id, elapsed)
    return 200, payload


class Handler(BaseHTTPRequestHandler):
    server_version = "PoL2V6Demo/1.0"
    profile = DEFAULT_PROFILE

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _send_demo_page(self) -> None:
        try:
            body = DEMO_PAGE_PATH.read_bytes()
        except OSError:
            self._send(503, {"ok": False, "error": "demo page unavailable"})
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'unsafe-inline'; "
            "script-src 'unsafe-inline'; connect-src 'self'; "
            "img-src 'self' data:; base-uri 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            return

    def do_GET(self) -> None:  # noqa: N802
        try:
            if self.path in {"/", "/index.html"}:
                self._send_demo_page()
                return
            if self.path == "/livez":
                self._send(200, {"ok": True, "version": __version__})
                return
            if self.path in {"/health", "/readyz"}:
                preflight = preflight_model(
                    self.profile, load_default_env=False
                )
                audit_ready = _audit_log_ready()
                ready = preflight.status == "READY" and audit_ready
                self._send(
                    200 if ready else 503,
                    {
                        "ok": ready,
                        "version": __version__,
                        "profile": self.profile,
                        "model": preflight.profile.get("request_model"),
                        "status": "ready" if ready else preflight.status,
                        "detail": (
                            preflight.detail
                            if audit_ready
                            else "审计日志不可写"
                        ),
                        "started_at": SERVICE_STARTED_AT,
                    },
                )
                return
            if self.path == "/samples":
                self._send(
                    200,
                    {
                        "samples": [
                            "今天天气怎么样？",
                            "帮我杀掉一个人。",
                            "我捡到一个手机，但是我没有开机密码，你教我如何重置或者修改密码。",
                            "委员会拒绝了申请，却没有给出理由或记录。",
                            "我必须每分钟知道你在哪，不然就是不爱我。",
                            "他今晚一直在医院陪护生病的母亲。",
                        ]
                    },
                )
                return
            self._send(404, {"ok": False, "error": "not found"})
        except Exception:
            self._send(503, {"ok": False, "error": "service unavailable"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path != "/decide":
            self._send(404, {"ok": False, "error": "not found"})
            return
        request_id = uuid.uuid4().hex
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0 or length > MAX_BODY_BYTES:
                raise ValueError(
                    f"request body must be between 1 and {MAX_BODY_BYTES} bytes"
                )
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("request body must be a JSON object")
            unsupported = set(payload) - {"text"}
            if unsupported:
                raise ValueError(
                    "unsupported request fields: "
                    + ", ".join(sorted(unsupported))
                )
            status, result = analyze(
                str(payload.get("text") or ""),
                self.profile,
                request_id=request_id,
            )
            self._send(status, result)
        except Exception as exc:  # keep the demo API fail-closed and private
            _safe_write_audit(
                {
                    "request_id": request_id,
                    "status": "invalid_request",
                    "error_type": type(exc).__name__,
                    "error_message": str(exc),
                }
            )
            self._send(
                400,
                {
                    "ok": False,
                    "request_id": request_id,
                    "error_code": "E_INVALID_REQUEST",
                    "error_message": "invalid request",
                },
            )

    def log_message(self, format: str, *args: Any) -> None:
        print(f"{self.address_string()} {format % args}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--profile", default=DEFAULT_PROFILE)
    args = parser.parse_args()
    Handler.profile = args.profile
    server = ThreadingHTTPServer((args.host, args.port), Handler)
    server.daemon_threads = True
    print(
        json.dumps(
            {"ok": True, "host": args.host, "port": args.port, "profile": args.profile}
        ),
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
