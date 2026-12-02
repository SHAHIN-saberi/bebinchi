#!/usr/bin/env bash
# Guided first run for the local demo (§16.3, C-395–C-402, C-499).
#
#   ./scripts/dev_up.sh
#
# In order: create `.env` with fresh random secrets (never printed, never
# committed); build and start the single container; wait for `/health/ready`
# bounded at 180 s (C-450); optionally create the first administrator by
# piping the email (C-398) and a `read -s` password to `bootstrap_admin`
# through stdin, so neither value reaches argv, `.env`, or a log.
#
# A rerun never overwrites an existing `.env`, and `bootstrap_admin` refuses
# when an administrator already exists (C-402).

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$ROOT/infra/compose/compose.yaml"
ENV_FILE="$ROOT/.env"
APP_PORT="${APP_PORT:-8000}"

say()  { printf '\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*" >&2; }
die()  { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "docker is not installed or not on PATH."
docker compose version >/dev/null 2>&1 || die "the docker compose plugin is not available."

if [[ -f "$ENV_FILE" ]]; then
  say "Using the existing .env (not overwritten)."
else
  say "Creating .env with fresh secrets."
  secret_key="$(python3 -c 'import secrets; print(secrets.token_urlsafe(50))')"
  graph_password="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
  python3 - "$ROOT/.env.example" "$ENV_FILE" "$secret_key" "$graph_password" <<'PY'
import sys
from pathlib import Path

template, target, secret_key, graph_password = sys.argv[1:5]
lines = []
for line in Path(template).read_text(encoding="utf-8").splitlines():
    if line.startswith("BBCHI_SECRET_KEY="):
        line = f"BBCHI_SECRET_KEY={secret_key}"
    elif line.startswith("BBCHI_NEO4J_PASSWORD="):
        line = f"BBCHI_NEO4J_PASSWORD={graph_password}"
    lines.append(line)
Path(target).write_text("\n".join(lines) + "\n", encoding="utf-8")
PY
  chmod 600 "$ENV_FILE"
  say ".env written with mode 600."
fi

say "Building and starting the container (the first build downloads images)."
docker compose -f "$COMPOSE_FILE" up -d --build

say "Waiting for /health/ready (up to 180 s)."
deadline=$((SECONDS + 180))
ready=0
while (( SECONDS < deadline )); do
  body="$(curl -fsS "http://127.0.0.1:${APP_PORT}/health/ready" 2>/dev/null || true)"
  if [[ "$body" == *'"status": "ready"'* || "$body" == *'"status":"ready"'* ]]; then
    ready=1
    break
  fi
  sleep 2
done

if (( ready == 0 )); then
  warn "The service did not become ready in 180 s. Last container logs:"
  docker compose -f "$COMPOSE_FILE" logs --tail 40 app || true
  die "Startup failed. Fix the cause above and rerun this script."
fi
say "Ready: http://127.0.0.1:${APP_PORT}/"

say ""
printf 'Create the first application administrator now? [y/N] '
read -r answer || answer="n"
case "$answer" in
  y|Y)
    printf 'Initial administrator email: '
    read -r admin_email || die "No email was read."
    printf 'Password (not echoed, at least 10 characters): '
    read -rs admin_password || die "No password was read."
    printf '\n'
    printf '%s\n%s\n' "$admin_email" "$admin_password" \
      | docker compose -f "$COMPOSE_FILE" exec -T app \
          python apps/api/manage.py bootstrap_admin
    unset admin_password
    ;;
  *)
    say "Skipped. Rerun this script later to create it."
    ;;
esac

say ""
say "Open http://127.0.0.1:${APP_PORT}/ and sign in."
