#!/usr/bin/env python3
"""Build a deterministic CycloneDX inventory from uv.lock."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import tomllib
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
HASH_ALGORITHMS = {
    "md5": "MD5",
    "sha1": "SHA-1",
    "sha256": "SHA-256",
    "sha384": "SHA-384",
    "sha512": "SHA-512",
    "sha3_256": "SHA3-256",
    "sha3_384": "SHA3-384",
    "sha3_512": "SHA3-512",
    "blake2b_256": "BLAKE2b-256",
    "blake2b_384": "BLAKE2b-384",
    "blake2b_512": "BLAKE2b-512",
    "blake3": "BLAKE3",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _purl_name(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _package_hashes(package: dict[str, Any]) -> list[dict[str, str]]:
    values: dict[str, str] = {}
    source = package.get("sdist")
    if isinstance(source, dict) and isinstance(source.get("hash"), str):
        algorithm, _, digest = source["hash"].partition(":")
        if algorithm and digest:
            values[digest] = HASH_ALGORITHMS.get(algorithm.lower().replace("-", "_"), algorithm.upper())
    wheels = package.get("wheels")
    if isinstance(wheels, list):
        for wheel in wheels:
            if not isinstance(wheel, dict) or not isinstance(wheel.get("hash"), str):
                continue
            algorithm, _, digest = wheel["hash"].partition(":")
            if algorithm and digest:
                values[digest] = HASH_ALGORITHMS.get(algorithm.lower().replace("-", "_"), algorithm.upper())
    return [
        {"alg": algorithm, "content": digest}
        for digest, algorithm in sorted(values.items())
    ]


def build_sbom(lock_path: Path, *, project_name: str = "pol2-ir") -> dict[str, Any]:
    with lock_path.open("rb") as handle:
        lock = tomllib.load(handle)
    raw_packages = lock.get("package", [])
    if not isinstance(raw_packages, list):
        raise ValueError("uv.lock package entry must be an array")

    components: list[dict[str, Any]] = []
    dependencies: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    versions_by_name: dict[str, set[str]] = {}
    for raw in raw_packages:
        if isinstance(raw, dict) and isinstance(raw.get("name"), str) and isinstance(raw.get("version"), str):
            versions_by_name.setdefault(raw["name"], set()).add(raw["version"])
    for raw in raw_packages:
        if not isinstance(raw, dict):
            raise ValueError("uv.lock contains a non-object package entry")
        name = raw.get("name")
        version = raw.get("version")
        if not isinstance(name, str) or not isinstance(version, str):
            raise ValueError("uv.lock package is missing name or version")
        identity = (name, version)
        if identity in seen:
            raise ValueError(f"duplicate uv.lock package: {name}=={version}")
        seen.add(identity)
        bom_ref = f"pkg:pypi/{_purl_name(name)}@{version}"
        source = raw.get("source")
        component: dict[str, Any] = {
            "type": "library",
            "bom-ref": bom_ref,
            "name": name,
            "version": version,
            "purl": bom_ref,
            "properties": [
                {
                    "name": "uv:registry",
                    "value": str(source.get("registry")) if isinstance(source, dict) and source.get("registry") else "unknown",
                }
            ],
        }
        hashes = _package_hashes(raw)
        if hashes:
            component["hashes"] = hashes
        components.append(component)
        package_dependencies = raw.get("dependencies")
        if isinstance(package_dependencies, list):
            depends_on = []
            for dependency in package_dependencies:
                if not isinstance(dependency, dict) or not isinstance(dependency.get("name"), str):
                    continue
                dependency_name = dependency["name"]
                matches = sorted(
                    f"pkg:pypi/{_purl_name(dependency_name)}@{candidate_version}"
                    for candidate_version in versions_by_name.get(dependency_name, set())
                )
                depends_on.extend(matches)
            if depends_on:
                dependencies.append({"ref": bom_ref, "dependsOn": sorted(set(depends_on))})

    lock_sha256 = _sha256(lock_path)
    bom = {
        "bomFormat": "CycloneDX",
        "specVersion": "1.5",
        "version": 1,
        "metadata": {
            "component": {
                "type": "application",
                "bom-ref": f"application:{project_name}",
                "name": project_name,
            },
            "properties": [
                {"name": "uv-lock:path", "value": str(lock_path.name)},
                {"name": "uv-lock:sha256", "value": lock_sha256},
            ],
            "tools": [{"vendor": "pol2-ir", "name": "build_sbom.py"}],
        },
        "components": sorted(components, key=lambda item: (item["name"], item["version"])),
        "dependencies": sorted(dependencies, key=lambda item: item["ref"]),
    }
    return bom


def main() -> None:
    parser = argparse.ArgumentParser(description="Build CycloneDX SBOM from uv.lock")
    parser.add_argument("--lock", type=Path, default=ROOT / "uv.lock")
    parser.add_argument("--out", type=Path, default=ROOT / "reports" / "sbom.cdx.json")
    args = parser.parse_args()
    payload = build_sbom(args.lock)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        json.dumps(
            {
                "out": str(args.out),
                "components": len(payload["components"]),
                "sha256": _sha256(args.out),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
