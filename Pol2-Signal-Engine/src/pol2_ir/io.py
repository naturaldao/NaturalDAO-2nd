from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable, TypeVar

from pydantic import BaseModel

from .errors import MatrixError

T = TypeVar("T", bound=BaseModel)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(data: str) -> str:
    return sha256_bytes(data.encode("utf-8"))


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def write_csv(path: Path, fieldnames: list[str], rows: Iterable[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            data = row.model_dump(mode="json") if isinstance(row, BaseModel) else dict(row)
            writer.writerow({field: _encode_cell(data.get(field, "")) for field in fieldnames})


def _encode_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, dict, tuple)):
        return canonical_json(value)
    return str(value)


def read_csv_raw(path: Path, fieldnames: list[str]) -> list[dict[str, str]]:
    if not path.exists():
        raise MatrixError(f"matrix file missing: {path}")
    with path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != fieldnames:
            raise MatrixError(f"header mismatch for {path.name}: {reader.fieldnames}")
        rows = list(reader)
    return rows


def decode_list(value: str) -> list[str]:
    if value == "":
        return []
    try:
        data = json.loads(value)
    except json.JSONDecodeError as exc:
        raise MatrixError(f"list cell is not canonical JSON: {value!r}") from exc
    if not isinstance(data, list) or not all(isinstance(item, str) for item in data):
        raise MatrixError("list cell must be a JSON string array")
    return data


def decode_object(value: str) -> dict[str, Any]:
    if value == "":
        return {}
    try:
        data = json.loads(value)
    except json.JSONDecodeError as exc:
        raise MatrixError(f"object cell is not canonical JSON: {value!r}") from exc
    if not isinstance(data, dict):
        raise MatrixError("object cell must be a JSON object")
    return data


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"JSONL input does not exist: {path}")
    records = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise MatrixError(f"invalid JSONL at {path}:{line_number}") from exc
            if not isinstance(item, dict):
                raise MatrixError(f"JSONL record must be object at {path}:{line_number}")
            records.append(item)
    return records


def write_jsonl(path: Path, records: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.",
        suffix=".tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            for record in records:
                handle.write(canonical_json(record) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def read_model_rows(path: Path, fieldnames: list[str], model: type[T], list_fields: set[str] | None = None) -> list[T]:
    rows = read_csv_raw(path, fieldnames)
    list_fields = list_fields or set()
    result: list[T] = []
    for row in rows:
        data = {key: (decode_list(value) if key in list_fields else value) for key, value in row.items()}
        if "proof_requirement" in data:
            data["proof_requirement"] = decode_object(data["proof_requirement"])
        result.append(model.model_validate(data))
    return result
