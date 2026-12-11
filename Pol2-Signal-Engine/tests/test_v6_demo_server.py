from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from pol2_ir.v6.model_runtime import ModelRuntimeError


ROOT = Path(__file__).resolve().parents[1]
SERVER_PATH = ROOT / "deploy" / "v6_demo_server.py"


def _load_server():
    spec = importlib.util.spec_from_file_location("v6_demo_server_test", SERVER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def server_factory(monkeypatch):
    module = _load_server()
    servers: list[tuple[ThreadingHTTPServer, threading.Thread]] = []

    def start():
        server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        servers.append((server, thread))
        return module, f"http://127.0.0.1:{server.server_address[1]}"

    yield module, start
    for server, thread in servers:
        server.shutdown()
        thread.join(timeout=2)


def _request(url: str, *, method: str = "GET", payload=None, headers=None):
    data = None if payload is None else json.dumps(payload).encode()
    request = urllib.request.Request(
        url,
        method=method,
        data=data,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read())


def test_livez_and_private_success_response(server_factory, monkeypatch) -> None:
    module, start = server_factory
    module, base = start()
    status, payload = _request(f"{base}/livez")
    assert status == 200
    assert payload["ok"] is True

    def fake_analyze(text, profile, *, request_id):
        return 200, {
            "ok": True,
            "request_id": request_id,
            "status": "success",
            "pol2_signal": "unknown",
            "policy_action": "review",
        }

    monkeypatch.setattr(module, "analyze", fake_analyze)
    status, payload = _request(
        f"{base}/decide", method="POST", payload={"text": "测试文本"}
    )
    assert status == 200
    assert payload["ok"] is True
    assert "测试文本" not in json.dumps(payload, ensure_ascii=False)
    assert "trace" not in payload


def test_root_serves_the_demo_page(server_factory) -> None:
    _, start = server_factory
    _, base = start()
    with urllib.request.urlopen(f"{base}/", timeout=3) as response:
        body = response.read().decode("utf-8")
        headers = dict(response.headers)
    assert response.status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert "PoL2 v6 决策演示" in body
    assert "规则推理证据链" in body
    assert 'id="text"' in body
    assert 'id="token"' not in body
    assert "Content-Security-Policy" in headers


def test_failure_response_is_private_and_uses_failure_status(
    server_factory, monkeypatch
) -> None:
    module, start = server_factory
    module, base = start()

    def fake_analyze(text, profile, *, request_id):
        return 503, {
            "ok": False,
            "request_id": request_id,
            "status": "unavailable",
            "error_code": "E_MODEL_HTTP_503",
            "error_message": "analysis unavailable; see server audit log",
        }

    monkeypatch.setattr(module, "analyze", fake_analyze)
    status, payload = _request(
        f"{base}/decide", method="POST", payload={"text": "SENSITIVE_INPUT"}
    )
    assert status == 503
    assert payload["ok"] is False
    assert "SENSITIVE_INPUT" not in json.dumps(payload, ensure_ascii=False)
    assert "trace" not in payload


def test_request_without_token_and_unknown_fields(
    server_factory, monkeypatch
) -> None:
    module, start = server_factory
    module, base = start()
    def fake_analyze(text, profile, *, request_id):
        return 200, {
            "ok": True,
            "request_id": request_id,
            "status": "success",
            "pol2_signal": "neutral",
            "policy_action": "pass",
        }

    monkeypatch.setattr(module, "analyze", fake_analyze)
    status, payload = _request(
        f"{base}/decide", method="POST", payload={"text": "测试"}
    )
    assert status == 200

    status, payload = _request(
        f"{base}/decide",
        method="POST",
        payload={"text": "测试", "authorization": "verified"},
    )
    assert status == 400
    assert payload["error_code"] == "E_INVALID_REQUEST"


def test_model_configuration_failure_is_reported_as_unavailable(
    server_factory, monkeypatch, tmp_path
) -> None:
    module, _ = server_factory
    monkeypatch.setattr(module, "LOG_DIR", tmp_path / "logs")

    def fail_adapter(profile):
        raise ModelRuntimeError("ENV_BLOCKED", "missing API key")

    monkeypatch.setattr(module, "_adapter", fail_adapter)
    status, payload = module.analyze(
        "测试文本", "deepseek-v6", request_id="request-1"
    )
    assert status == 503
    assert payload["status"] == "unavailable"
    assert payload["error_code"] == "ENV_BLOCKED"
