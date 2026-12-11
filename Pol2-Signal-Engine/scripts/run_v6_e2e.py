from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml

from pol2_ir.v6.e2e import (
    E2ECaseContext,
    E2EResult,
    V6Adapters,
    default_case_context,
    mock_adapters,
    run_v6_case,
)
from pol2_ir.v6.model_runtime import (
    create_deepseek_adapter,
    preflight_model,
)


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT_DIR = ROOT / "outputs/v6/e2e"


def _load_case_file(path: Path) -> tuple[str, dict[str, Any]]:
    raw = path.read_text(encoding="utf-8")
    data = json.loads(raw) if path.suffix == ".json" else yaml.safe_load(raw)
    if not isinstance(data, dict):
        raise ValueError("case file root must be an object")
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("case file requires non-empty text")
    context = data.get("context") or {}
    if not isinstance(context, dict):
        raise ValueError("case file context must be an object")
    return text, context


def _write_output(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Run PoL2 v6 semantics-to-feature e2e")
    parser.add_argument("--text", type=str)
    parser.add_argument("--case-file", type=Path)
    parser.add_argument("--profile", type=str, default="deepseek-v6")
    parser.add_argument("--profile-config", type=Path, default=None)
    parser.add_argument("--env-file", type=Path, default=None)
    parser.add_argument("--mock", action="store_true")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--max-window-chars", type=int, default=12_000)
    parser.add_argument("--context-overlap-chars", type=int, default=200)
    args = parser.parse_args()

    if args.case_file is not None:
        text, context_payload = _load_case_file(args.case_file)
    elif args.text:
        text = args.text
        context_payload = {}
    else:
        parser.error("supply --text or --case-file")

    default_context = default_case_context(text).model_dump(mode="json")
    default_context.update(context_payload)
    context = E2ECaseContext.model_validate(default_context)

    if args.mock:
        adapters = mock_adapters()
        result = run_v6_case(
            text,
            context,
            adapters,
            max_window_chars=args.max_window_chars,
            context_overlap_chars=args.context_overlap_chars,
        )
    else:
        preflight = preflight_model(
            args.profile,
            profile_path=args.profile_config,
            env_path=args.env_file,
        )
        if preflight.status != "READY":
            result = E2EResult(
                status="env_blocked",
                trace={
                    "engine_version": "pol2-v6-e2e-v1",
                    "preflight": {
                        "status": preflight.status,
                        "profile": preflight.profile,
                        "api_key_source": preflight.api_key_source,
                        "detail": preflight.detail,
                    },
                    "policy_output": None,
                },
                error_code="ENV_BLOCKED",
                error_message=preflight.detail,
            )
        else:
            pass0_adapter = create_deepseek_adapter(
                profile=args.profile,
                profile_path=args.profile_config,
                env_path=args.env_file,
            )
            pass1_adapter = create_deepseek_adapter(
                profile=args.profile,
                profile_path=args.profile_config,
                env_path=args.env_file,
            )
            pass2_adapter = create_deepseek_adapter(
                profile=args.profile,
                profile_path=args.profile_config,
                env_path=args.env_file,
            )
            adapters = V6Adapters(
                pass0=pass0_adapter,
                pass1=pass1_adapter,
                pass2=pass2_adapter,
            )
            result = run_v6_case(
                text,
                context,
                adapters,
                max_window_chars=args.max_window_chars,
                context_overlap_chars=args.context_overlap_chars,
            )

    payload = result.as_dict()
    out_path = args.out or (
        DEFAULT_OUTPUT_DIR / f"run-{payload.get('trace', {}).get('input_sha256', 'unknown')[:16]}.json"
    )
    _write_output(out_path, payload)
    print(
        json.dumps(
            {
                "status": payload["status"],
                "error_code": payload.get("error_code"),
                "pol2_signal": payload.get("pol2_signal"),
                "output": str(out_path),
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
