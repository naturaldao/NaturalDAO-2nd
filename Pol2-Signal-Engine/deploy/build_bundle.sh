#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
bundle="$root/dist/v6-demo-bundle-$stamp"

cd "$root"
uv build --wheel
wheel="$(find dist -maxdepth 1 -name 'pol2_ir-*.whl' -print | sort | tail -1)"
if [[ -z "$wheel" ]]; then
  echo "pol2_ir wheel was not produced under dist/" >&2
  exit 1
fi
mkdir -p "$bundle"
cp "$wheel" "$bundle/"
cp deploy/v6_demo_server.py "$bundle/"
cp deploy/demo_page.html "$bundle/"
cp deploy/pol2-v6-demo.service "$bundle/"
cp deploy/service.env.example "$bundle/"
cp deploy/model.env.example "$bundle/"
cp deploy/install.sh "$bundle/"
cp deploy/README.md "$bundle/"
chmod 0755 "$bundle/install.sh"

(
  cd "$bundle"
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum ./* > SHA256SUMS
  else
    shasum -a 256 ./* > SHA256SUMS
  fi
)
tar -C "$root/dist" -czf "$bundle.tar.gz" "$(basename "$bundle")"
printf '%s\n' "$bundle"
