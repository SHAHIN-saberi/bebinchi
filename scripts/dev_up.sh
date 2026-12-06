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


# ---------------------------------------------------------------------------
# Data pipeline steps.
#
# Everything below runs *inside* the container, because that is where Neo4j,
# the pinned LightFM build and the absolute paths in the scripts line up. The
# container does not get the repository's `data/` or `datasets/` (they are
# git-ignored and not in the image), so a file the operator names on the host
# is copied in with `docker cp` and copied back out at the end, otherwise it
# would die with the container.
# ---------------------------------------------------------------------------

APP_SERVICE="app"
IN_CONTAINER_DATA="/var/lib/bbchi"

in_container() {
  docker compose -f "$COMPOSE_FILE" exec -T "$APP_SERVICE" "$@"
}

# Push a host file into the container and echo the path it landed on.
#
# The caller captures stdout, so *only* the path may go there. Everything else
# in this script prints to stdout, which is why the mkdir below is silenced
# rather than left to print its container name.
push_in() {
  local host_path="$1" name="$2"
  [[ -f "$host_path" ]] || die "Not found: $host_path"
  in_container mkdir -p "$IN_CONTAINER_DATA/incoming" >/dev/null
  docker compose -f "$COMPOSE_FILE" cp \
    "$host_path" "$APP_SERVICE:$IN_CONTAINER_DATA/incoming/$name" >/dev/null
  printf '%s\n' "$IN_CONTAINER_DATA/incoming/$name"
}

# Pull a container path back to the host, replacing whatever is there.
pull_out() {
  local container_path="$1" host_path="$2"
  rm -rf "$host_path"
  mkdir -p "$(dirname "$host_path")"
  docker compose -f "$COMPOSE_FILE" cp \
    "$APP_SERVICE:$container_path" "$host_path" >/dev/null 2>&1 \
    || warn "Could not copy back $container_path (it may not have been written)."
}

# Ask for a path that must exist, with a default the operator can accept.
# The prompt goes to stderr; stdout carries only the answer, because callers
# capture it into a variable.
ask_path() {
  local prompt="$1" default="$2" answer
  if [[ -n "$default" ]]; then
    printf '%s [%s]: ' "$prompt" "$default" >&2
  else
    printf '%s: ' "$prompt" >&2
  fi
  read -r answer || answer=""
  printf '%s\n' "${answer:-$default}"
}

step_wikidata() {
  say "Collecting the Wikidata seed."
  say "  Writes $IN_CONTAINER_DATA/datasets/raw/wikidata/ (capped pilot sample, CC0)."
  say "  This talks to query.wikidata.org and takes a few minutes."
  if ! in_container python google_drive/collect_wikidata_seed.py; then
    die "The collector failed. Check the container's network access and rerun."
  fi
  pull_out "$IN_CONTAINER_DATA/datasets/raw/wikidata" "$ROOT/datasets/raw/wikidata"
  say "Seed copied to $ROOT/datasets/raw/wikidata/"
}

# A default that does not exist is worse than no default: pressing Enter would
# hand the script a path it already knows is absent, and the failure reads as a
# bug rather than as "run the collect step first".
default_if_exists() {
  [[ -f "$1" ]] && printf '%s\n' "$1" || printf '\n'
}

step_import() {
  say "Importing the seed into catalogue.json."
  local seed labels
  seed="$(ask_path 'Seed CSV' \
    "$(default_if_exists "$ROOT/datasets/raw/wikidata/catalog_seed.csv")")"
  if [[ -z "$seed" ]]; then
    die "A seed CSV is required. Run the collect step (menu option 1) first."
  fi
  labels="$(ask_path 'Entity-labels CSV (blank to skip)' \
    "$(default_if_exists "$ROOT/datasets/raw/wikidata/entity_labels.csv")")"
  local seed_in labels_in=()
  seed_in="$(push_in "$seed" catalog_seed.csv)"
  if [[ -n "$labels" && -f "$labels" ]]; then
    labels_in=(--labels "$(push_in "$labels" entity_labels.csv)")
  else
    warn "No labels file; QIDs carry the genres and unnamed values go to review."
  fi
  in_container python scripts/import_catalogue.py \
    --seed "$seed_in" "${labels_in[@]}" \
    --out "$IN_CONTAINER_DATA/data/derived/catalogue.json" || die "Import failed."
  pull_out "$IN_CONTAINER_DATA/data/derived" "$ROOT/data/derived"
  pull_out "$IN_CONTAINER_DATA/data/review" "$ROOT/data/review"
  say "catalogue.json -> $ROOT/data/derived/"
  say "Review file -> $ROOT/data/review/ (values the taxonomy does not approve yet)."
}

step_load() {
  say "Loading catalogue.json into the graph."
  local catalogue
  catalogue="$(ask_path 'catalogue.json' \
    "$(default_if_exists "$ROOT/data/derived/catalogue.json")")"
  if [[ -z "$catalogue" ]]; then
    die "A catalogue is required. Run the import step (menu option 2) first."
  fi
  local inside
  inside="$(push_in "$catalogue" catalogue.json)"
  in_container python scripts/load_catalogue.py --catalogue "$inside" \
    || die "The load failed; nothing was written."
  say "Titles are now readable through the same query the API uses."
}

step_train() {
  say "Training the models."
  local ratings interactions
  ratings="$(ask_path 'MovieLens ratings.csv (blank to skip stage-1 data)' \
    "$(default_if_exists "$ROOT/data/raw/ml-25m/ratings.csv")")"
  if [[ -n "$ratings" && -f "$ratings" ]]; then
    local inside
    inside="$(push_in "$ratings" ratings.csv)"
    in_container python scripts/prepare_movielens.py --ratings "$inside" \
      --out "$IN_CONTAINER_DATA/data/raw/interactions.csv" || die "Preparation failed."
    pull_out "$IN_CONTAINER_DATA/data/raw/interactions.csv" "$ROOT/data/raw/interactions.csv"
  else
    warn "No ratings.csv, so there is nothing to train on. Skipping the trainers."
    return 0
  fi
  local catalogue="$ROOT/data/derived/catalogue.json"
  [[ -f "$catalogue" ]] || die "Run the import step first: there is no catalogue."
  in_container python scripts/build_models.py \
    --catalogue "$IN_CONTAINER_DATA/data/derived/catalogue.json" || die "Build failed."
  in_container python scripts/train_stage1.py \
    --interactions "$IN_CONTAINER_DATA/data/raw/interactions.csv" || die "Stage 1 failed."
  in_container python scripts/train_stage2.py \
    --interactions "$IN_CONTAINER_DATA/data/raw/interactions.csv" || die "Stage 2 failed."
  in_container python scripts/build_models.py --check
  say "Trained. Note: \`models/\` lives inside the container. A rebuild of the"
  say "image discards it — rerun this step, or copy it out, if that matters."
}

# The menu. Each entry is a label plus the function it runs.
run_menu() {
  local choice
  say ""
  say "What would you like to do?"
  say "  1) Collect the Wikidata seed          (needs internet)"
  say "  2) Import the seed into catalogue.json (writes data/review/)"
  say "  3) Load catalogue.json into the graph  (required before the app shows titles)"
  say "  4) Train the models                   (needs MovieLens ratings.csv)"
  say "  5) All of the above, in order"
  say "  6) Nothing — just finish setup"
  printf 'Choice [6]: '
  read -r choice || choice="6"
  case "${choice:-6}" in
    1) step_wikidata ;;
    2) step_import ;;
    3) step_load ;;
    4) step_train ;;
    5) step_wikidata; step_import; step_load; step_train ;;
    6) say "Nothing else to do." ;;
    *) warn "Not a menu option; nothing was run." ;;
  esac
}

run_menu

say ""
say "Open http://127.0.0.1:${APP_PORT}/ and sign in."
