#!/usr/bin/env bash
# Start Rubban locally for manual testing.
#
#   scripts/dev.sh                 demo: a seeded, throwaway service with stand-in agents (no claude)
#   scripts/dev.sh demo --port N   same, on another port (default 8432)
#   scripts/dev.sh real [-w NAME]  your real workspace: `rub up` (sessions, lead and service)
#   scripts/dev.sh down [-w NAME]  stop the real workspace
#
# Options: --build forces a board rebuild (it is built automatically when missing).
# Demo extras are passed through: --composer, --answer, --terminal, --console, --host private.
# Settings come from .env (ignored by git; copy .env.example), e.g. UV_PROJECT_ENVIRONMENT.
set -euo pipefail

cd "$(dirname "$0")/.."

if [[ -f .env ]]; then
  while IFS='=' read -r key value; do
    [[ "$key" =~ ^[A-Z_][A-Z0-9_]*$ && -n "$value" ]] || continue
    export "$key=${value/#\~/$HOME}"
  done < <(grep -vE '^\s*(#|$)' .env)
fi

mode="${1:-demo}"
[[ $# -gt 0 ]] && shift

build=0
args=()
for a in "$@"; do
  if [[ "$a" == "--build" ]]; then build=1; else args+=("$a"); fi
done

if [[ $build -eq 1 || ! -f src/rubban/service/static/index.html ]]; then
  echo "› building the board"
  (cd board && { [[ -d node_modules ]] || npm ci; } && npm run build)
fi

uv sync --quiet

case "$mode" in
  demo)
    port=8432
    for ((i = 0; i < ${#args[@]}; i++)); do
      [[ "${args[$i]}" == "--port" ]] && port="${args[$((i + 1))]}"
    done
    if [[ -n "${RUBBAN_HOST:-}" && " ${args[*]-} " != *" --host "* ]]; then
      args+=(--host "$RUBBAN_HOST")
    fi
    echo "› demo board: http://127.0.0.1:${port}  (users: owner / brother, password: demo-password-123)"
    [[ -n "${RUBBAN_HOST:-}" ]] && echo "› listening on: ${RUBBAN_HOST} (port ${port})"
    echo "› Ctrl-C stops it; everything lives in a temp folder and a private tmux server"
    exec uv run python tests/fixtures/board_demo.py --composer ${args[@]+"${args[@]}"}
    ;;
  real)
    if ! uv run rub user list >/dev/null 2>&1 || [[ -z "$(uv run rub user list 2>/dev/null)" ]]; then
      echo "› no board user yet: run 'uv run rub user add owner' first" >&2
      exit 1
    fi
    if [[ -n "${RUBBAN_HOST:-}" ]]; then
      # Apply RUBBAN_HOST to the service config (listen.host), creating it when missing.
      uv run python - "$RUBBAN_HOST" <<'PY'
import json, sys, tomllib
from rubban import paths
host = sys.argv[1].split(",")
want = host[0] if len(host) == 1 else host
cfg = paths.resolve().service_config
data = tomllib.loads(cfg.read_text("utf-8")) if cfg.exists() else {}
have = data.get("listen", {}).get("host")
if have == want:
    sys.exit(0)
if not cfg.exists():
    cfg.parent.mkdir(parents=True, exist_ok=True)
    paths.write_private_file(cfg, f"[listen]\nhost = {json.dumps(want)}\n".encode())
    print(f"› wrote listen.host = {json.dumps(want)} to {cfg}")
else:
    print(f"› note: {cfg} has listen.host = {json.dumps(have)}; RUBBAN_HOST={sys.argv[1]} "
          "not applied (edit the file to change it)", file=sys.stderr)
PY
    fi
    uv run rub up ${args[@]+"${args[@]}"}
    echo "› board: http://127.0.0.1:8420 (or your listen.host); 'scripts/dev.sh down' stops it"
    ;;
  down)
    exec uv run rub down ${args[@]+"${args[@]}"}
    ;;
  *)
    sed -n '2,11p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
