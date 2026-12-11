#!/usr/bin/env bash
set -euo pipefail

bundle_dir="$(cd "$(dirname "$0")" && pwd)"
target_dir="${1:-/opt/pol2-v6}"
service_user="${POL2_SERVICE_USER:-pol2demo}"
service_group="${POL2_SERVICE_GROUP:-}"
wheel_count="$(find "$bundle_dir" -maxdepth 1 -name 'pol2_ir-*.whl' -print | wc -l | tr -d ' ')"

if [[ "$wheel_count" != "1" ]]; then
  echo "expected exactly one pol2_ir wheel in $bundle_dir, found $wheel_count" >&2
  exit 1
fi
if [[ ! -f "$bundle_dir/SHA256SUMS" ]]; then
  echo "SHA256SUMS is missing from $bundle_dir" >&2
  exit 1
fi
if command -v sha256sum >/dev/null 2>&1; then
  (
    cd "$bundle_dir"
    sha256sum --check SHA256SUMS
  )
elif command -v shasum >/dev/null 2>&1; then
  (
    cd "$bundle_dir"
    shasum -a 256 --check SHA256SUMS
  )
else
  echo "sha256sum or shasum is required to verify SHA256SUMS" >&2
  exit 1
fi

if ! id -u "$service_user" >/dev/null 2>&1; then
  echo "service user does not exist: $service_user" >&2
  exit 1
fi
if [[ -z "$service_group" ]]; then
  service_group="$(id -gn "$service_user")"
elif ! id -Gn "$service_user" | tr ' ' '\n' | grep -Fxq "$service_group"; then
  echo "service user $service_user is not a member of group $service_group" >&2
  exit 1
fi

if [[ "$target_dir" == "/" ]]; then
  echo "refusing to install into the filesystem root" >&2
  exit 1
fi
install -d -m 0755 "$target_dir"
target_dir="$(cd "$target_dir" && pwd -P)"
wheel="$(find "$bundle_dir" -maxdepth 1 -name 'pol2_ir-*.whl' -print -quit)"

install -d -m 0750 "$target_dir/logs"
if [[ "$(id -u)" -eq 0 ]]; then
  chown "$service_user:$service_group" "$target_dir/logs"
fi

python3 -m venv "$target_dir/.venv"
"$target_dir/.venv/bin/python" -m pip install --upgrade pip
"$target_dir/.venv/bin/python" -m pip install "$wheel"

install -m 0644 "$bundle_dir/v6_demo_server.py" "$target_dir/v6_demo_server.py"
install -m 0644 "$bundle_dir/demo_page.html" "$target_dir/demo_page.html"
install -m 0644 "$bundle_dir/pol2-v6-demo.service" "$target_dir/pol2-v6-demo.service"
install -m 0644 "$bundle_dir/README.md" "$target_dir/README.md"
install -m 0644 "$bundle_dir/service.env.example" "$target_dir/service.env.example"
install -m 0644 "$bundle_dir/model.env.example" "$target_dir/model.env.example"

if [[ ! -f "$target_dir/service.env" ]]; then
  if [[ "$(id -u)" -eq 0 ]]; then
    install -m 0600 -o "$service_user" -g "$service_group" \
      "$bundle_dir/service.env.example" "$target_dir/service.env"
  else
    install -m 0600 "$bundle_dir/service.env.example" "$target_dir/service.env"
  fi
fi

if [[ ! -f "$target_dir/model.env" ]]; then
  if [[ "$(id -u)" -eq 0 ]]; then
    install -m 0600 -o "$service_user" -g "$service_group" \
      "$bundle_dir/model.env.example" "$target_dir/model.env"
  else
    install -m 0600 "$bundle_dir/model.env.example" "$target_dir/model.env"
  fi
fi

python3 - "$target_dir/service.env" "$target_dir" <<'PY'
import re
import sys
from pathlib import Path

env_path = Path(sys.argv[1])
target_dir = Path(sys.argv[2])
content = env_path.read_text(encoding="utf-8")
log_setting = f"POL2_DEMO_LOG_DIR={target_dir / 'logs'}"
if re.search(r"(?m)^POL2_DEMO_LOG_DIR=.*$", content):
    content = re.sub(r"(?m)^POL2_DEMO_LOG_DIR=.*$", log_setting, content)
else:
    content = content.rstrip("\n") + "\n" + log_setting + "\n"
env_path.write_text(content, encoding="utf-8")
PY

python3 - "$target_dir/pol2-v6-demo.service" "$target_dir" "$service_user" "$service_group" <<'PY'
import re
import sys
from pathlib import Path

unit_path = Path(sys.argv[1])
target_dir = sys.argv[2]
service_user = sys.argv[3]
service_group = sys.argv[4]
unit = unit_path.read_text(encoding="utf-8").replace("/opt/pol2-v6", target_dir)
for setting, value in (
    ("User", service_user),
    ("Group", service_group),
):
    unit, count = re.subn(
        rf"(?m)^{setting}=.*$",
        f"{setting}={value}",
        unit,
    )
    if count != 1:
        raise SystemExit(f"expected one {setting}= line in service unit")
unit_path.write_text(unit, encoding="utf-8")
PY

chmod 0600 "$target_dir/service.env" "$target_dir/model.env"
chmod 0644 "$target_dir/pol2-v6-demo.service"
if [[ "$(id -u)" -eq 0 ]]; then
  chown "$service_user:$service_group" "$target_dir/service.env" "$target_dir/model.env"
  chown -R "$service_user:$service_group" "$target_dir/logs"
fi

echo "installed to $target_dir"
echo "edit $target_dir/model.env, then install and start pol2-v6-demo.service"
