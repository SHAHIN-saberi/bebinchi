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
COMPOSE_MIRROR="$ROOT/infra/compose/compose.mirror.yaml"
ENV_FILE="$ROOT/.env"
APP_PORT="${APP_PORT:-8000}"

say()  { printf '\033[1m%s\033[0m\n' "$*"; }
warn() { printf '\033[33m%s\033[0m\n' "$*" >&2; }
die()  { printf '\033[31m%s\033[0m\n' "$*" >&2; exit 1; }

# Host-only MovieLens download/verification steps can run before there is a
# container and only need python3. Everything else is checked here, once.
needs_docker() {
  [[ "${2:-}" == "download" || "${2:-}" == "verify" ]] && return 1
  [[ "${1:-}" == "4" && ( "${2:-}" == "download" || "${2:-}" == "verify" ) ]] && return 1
  return 0
}
if needs_docker "${1:-}" "${2:-}"; then
  command -v docker >/dev/null 2>&1 || die "docker is not installed or not on PATH."
  docker compose version >/dev/null 2>&1 || die "the docker compose plugin is not available."
fi

validate_required_env() {
  local missing=()
  if ! awk -F= '$1 == "BBCHI_SECRET_KEY" { sub(/^[^=]*=/, ""); gsub(/^[[:space:]]+|[[:space:]]+$/, ""); value=$0 } END { exit (value == "") }' "$ENV_FILE"; then
    missing+=("BBCHI_SECRET_KEY")
  fi
  if ! awk -F= '$1 == "BBCHI_NEO4J_PASSWORD" { sub(/^[^=]*=/, ""); gsub(/^[[:space:]]+|[[:space:]]+$/, ""); value=$0 } END { exit (length(value) < 8) }' "$ENV_FILE"; then
    missing+=("BBCHI_NEO4J_PASSWORD (at least 8 characters)")
  fi
  if ((${#missing[@]})); then
    warn "The existing .env is missing required values: ${missing[*]}"
    say "Edit $ENV_FILE and fill them in; the wizard will not replace your existing .env."
    say "Use a unique Neo4j password of at least 8 characters. Do not paste secrets into chat or logs."
    die "Required .env settings are incomplete; no container was started."
  fi
}

prepare_build() {
  if [[ -f "$ENV_FILE" ]]; then
    say "Using the existing .env (not overwritten)."
  else
    say "Creating .env with fresh secrets."
    python3 "$ROOT/scripts/_write_env.py" "$ROOT/.env.example" "$ENV_FILE" \
      || die "Could not write .env."
    say ".env written with mode 600."
  fi
  validate_required_env
}

# --- Base images -------------------------------------------------------------
#
# Docker Hub answers 403 to a large part of the world, and a 403 from the
# *anonymous* token endpoint stops every `FROM`. The Windows wizard grew a
# mirror chain for this; this one never did, so the same repository failed here
# and succeeded there. Same chain, same references.
#
# Order is by what serves these pinned tags:
#   docker.iranserver.com   full proxy, has every tag
#   docker.arvancloud.ir    lazy cache: has python, lags on node/neo4j patches
#   mirror.gcr.io           accurate, but filtered from Iran
#
# All three take `library/`. `<host>/v2/library/node/manifests/<tag>` is the
# path a registry serves; `/v2/node/...` is a 404 on GCR too, so there is no
# special case for it.
MIRRORS=("docker.iranserver.com" "docker.arvancloud.ir" "mirror.gcr.io")
PROBE_IMAGES=("library/node 26.13.0-bookworm" "library/python 3.12.16-bookworm"
              "library/neo4j 5.26.32-community")

# A mirror is usable only when it serves *all three*. One with node but not
# neo4j fails minutes into the build, on the third FROM, with a manifest
# unknown that names no host. Prints the first missing repository and fails.
mirror_serves_all() {
  local host="$1" repo tag status
  for image in "${PROBE_IMAGES[@]}"; do
    read -r repo tag <<<"$image"
    status="$(curl -s -I -o /dev/null -w '%{http_code}' --max-time 15 \
      "https://${host}/v2/${repo}/manifests/${tag}" 2>/dev/null || true)"
    # 200 is an index, 401 is a token challenge: both healthy. A registry that
    # refuses HEAD (405) is retried with GET rather than thrown away.
    if [[ "$status" == "405" ]]; then
      status="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 \
        -H 'Accept: application/vnd.oci.image.index.v1+json' \
        "https://${host}/v2/${repo}/manifests/${tag}" 2>/dev/null || true)"
    fi
    if [[ "$status" != "200" && "$status" != "401" ]]; then
      printf '%s' "$repo"
      return 1
    fi
  done
  return 0
}

compose_args=(-f "$COMPOSE_FILE")

resolve_images() {
  local chosen="" host missing hub
  if [[ -n "${BBCHI_MIRROR:-}" ]]; then
    say "BBCHI_MIRROR is set; using $BBCHI_MIRROR as given."
    chosen="${BBCHI_MIRROR#https://}"
    chosen="${chosen#http://}"
    chosen="${chosen%/}"
  else
    hub="$(curl -s -o /dev/null -w '%{http_code}' --max-time 12 \
      'https://auth.docker.io/token?scope=repository%3Adocker%2Fdockerfile%3Apull&service=registry.docker.io' \
      2>/dev/null || true)"
    if [[ "$hub" != "200" ]]; then
      say "Docker Hub refused the anonymous token (status ${hub:-none}). Checking mirrors."
      for host in "${MIRRORS[@]}"; do
        if missing="$(mirror_serves_all "$host")"; then
          chosen="$host"
          say "  $host serves all three base images."
          break
        fi
        say "  $host is missing: $missing"
      done
    fi
  fi

  if [[ -n "$chosen" ]]; then
    say "Base images will come from $chosen"
    export BBCHI_MIRROR_NODE="${chosen}/library/node:26.13.0-bookworm"
    export BBCHI_MIRROR_PYTHON="${chosen}/library/python:3.12.16-bookworm"
    export BBCHI_MIRROR_NEO4J="${chosen}/library/neo4j:5.26.32-community"
    compose_args+=(-f "$COMPOSE_MIRROR")
  else
    say "No mirror answered; building against Docker Hub as before."
  fi
}

wait_ready() {
  local deadline=$((SECONDS + 180)) body
  while (( SECONDS < deadline )); do
    body="$(curl -fsS "http://127.0.0.1:${APP_PORT}/health/ready" 2>/dev/null || true)"
    if [[ "$body" == *'"status": "ready"'* || "$body" == *'"status":"ready"'* ]]; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# The same first question the Windows wizard asks. A full run refetches images
# and recompiles LightFM; someone who ran this yesterday and only wants the
# container up should not pay for that. `dev_up.sh 2` skips the prompt.
stage="${1:-}"
if [[ -z "$stage" ]]; then
  say ""
  say "What do you want to do?"
  say "  1) Full setup      build, wait for ready, create the admin"
  say "  2) Start only      use the image already built, wait for ready"
  say "  3) Rebuild         re-run the build, then start and wait"
  say "  4) Data menu       the app is already running"
  say "  5) Status and logs show what is running and why it is not ready"
  say "  6) Quit"
  printf 'Choice [1]: '
  read -r stage || stage="1"
  stage="${stage:-1}"
fi

case "$stage" in
  1|3)
    prepare_build
    resolve_images
    say "Building and starting the container (the first build downloads images)."
    docker compose "${compose_args[@]}" up -d --build || die "docker compose failed."
    say "Waiting for /health/ready (up to 180 s)."
    wait_ready || { warn "Not ready in 180 s. Last container logs:"; docker compose "${compose_args[@]}" logs --tail 40 app || true; exit 1; }
    ;;
  2)
    prepare_build
    say "Starting the existing image without rebuilding."
    docker compose "${compose_args[@]}" up -d || die "docker compose failed."
    say "Waiting for /health/ready (up to 180 s)."
    wait_ready || { warn "Not ready in 180 s. Last container logs:"; docker compose "${compose_args[@]}" logs --tail 40 app || true; exit 1; }
    ;;
  4)
    # The menu includes host-only download/verification steps. Container-backed
    # actions perform their own liveness check after the operator selects them.
    ;;
  5)
    docker compose "${compose_args[@]}" ps || true
    docker compose "${compose_args[@]}" logs --tail 40 app || true
    exit 0
    ;;
  6) say "Nothing was done."; exit 0 ;;
  *) warn "Not a menu option; nothing was run."; exit 1 ;;
esac

# Stages 1-3 started (or found) the app, so they can offer the admin and then
# the banner. Stage 4 is the data menu: it may have been reached without a
# container at all, and stage 5 already printed what it came to print.
if [[ "$stage" != "4" && "$stage" != "5" ]]; then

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
        | docker compose "${compose_args[@]}" exec -T app \
            python apps/api/manage.py bootstrap_admin
      unset admin_password
      ;;
    *)
      say "Skipped. Rerun this script later to create it."
      ;;
  esac
fi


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
  docker compose "${compose_args[@]}" exec -T "$APP_SERVICE" "$@"
}

require_app() {
  if docker compose "${compose_args[@]}" exec -T "$APP_SERVICE" true >/dev/null 2>&1; then
    return 0
  fi
  warn "The app container is stopped, so this data step cannot run."
  say "Return to the first menu and choose 2) Start only, then reopen the Data menu."
  return 1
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
  docker compose "${compose_args[@]}" cp \
    "$host_path" "$APP_SERVICE:$IN_CONTAINER_DATA/incoming/$name" >/dev/null
  printf '%s\n' "$IN_CONTAINER_DATA/incoming/$name"
}

# Pull through a sibling staging path so missing parents are created first,
# and a failed Docker copy never deletes the host's existing data.
pull_out() {
  local container_path="$1" host_path="$2" parent staged backup
  parent="$(dirname "$host_path")"
  mkdir -p "$parent"
  staged="$parent/.bbchi-copy-$(basename "$host_path")-$$-$RANDOM"
  backup="$parent/.bbchi-backup-$(basename "$host_path")-$$-$RANDOM"
  if ! docker compose "${compose_args[@]}" cp \
    "$APP_SERVICE:$container_path" "$staged" >/dev/null 2>&1; then
    rm -rf "$staged"
    warn "Could not copy back $container_path; existing host files were left untouched."
    return 1
  fi
  if [[ ! -e "$staged" ]]; then
    warn "Docker reported success but no staged output exists for $container_path."
    return 1
  fi
  if [[ -e "$host_path" ]]; then
    mv "$host_path" "$backup" || { rm -rf "$staged"; warn "Could not preserve existing $host_path."; return 1; }
  fi
  if mv "$staged" "$host_path"; then
    rm -rf "$backup"
    return 0
  fi
  [[ -e "$backup" ]] && mv "$backup" "$host_path"
  rm -rf "$staged"
  warn "Could not install copied output at $host_path."
  return 1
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

step_download() {
  # On the host, not in the container: the file is up to 250 MB and the
  # trainers read it from data/raw after it has been copied in.
  local which set ca_bundle retry
  local -a download_args
  say ""
  say "Which MovieLens data do you want?"
  say "  1) ml-latest-small   100k ratings,   9k titles,  ~1 MB   seconds"
  say "  2) ml-25m            25M ratings,   62k titles,  ~250 MB  slow"
  say "  3) Cancel"
  printf 'Choice [1]: '
  read -r which || which="1"
  case "${which:-1}" in
    1) set="ml-latest-small" ;;
    2) set="ml-25m" ;;
    *) say "Nothing downloaded."; return 0 ;;
  esac
  printf 'Trusted CA bundle PEM path (Enter if not needed): '
  read -r ca_bundle || ca_bundle=""
  download_args=(--set "$set")
  if [[ -n "$ca_bundle" ]]; then
    download_args+=(--ca-bundle "$ca_bundle")
  fi
  say "Downloading $set. A dropped connection resumes where it stopped."
  if ! python3 "$ROOT/scripts/fetch_data.py" "${download_args[@]}"; then
    warn "The download did not finish."
    say "Run this step again and it continues from the byte it reached."
    printf -v retry '%q ' python3 "$ROOT/scripts/fetch_data.py" "${download_args[@]}"
    say "  ${retry% }"
    say "If the error says CERTIFICATE_VERIFY_FAILED, use your trusted proxy CA bundle or install its root CA."
    say "You can also set SSL_CERT_FILE to the PEM bundle; do not disable TLS verification."
    return 1
  fi
  say ""
  say "The train step finds this file without being asked."
}

# Both dataset folders are checked: the small one is what the download step
# offers first, and the 25M path is what the runbook documents.
step_verify() {
  say "Verify manually downloaded MovieLens files."
  say "The verifier accepts the ZIP or an extracted folder and installs the needed CSVs under data/raw/."
  local set source_default source
  printf 'Dataset: 1) ml-latest-small  2) ml-25m [2]: '
  read -r set || set="2"
  set="${set:-2}"
  case "$set" in
    1) set="ml-latest-small" ;;
    2) set="ml-25m" ;;
    *) warn "Unknown dataset selection; nothing verified."; return 1 ;;
  esac
  say "Official ZIP: https://files.grouplens.org/datasets/movielens/$set.zip"
  source_default="$ROOT/data/raw/$set.zip"
  if [[ ! -f "$source_default" && -f "$ROOT/data/raw/$set/$set.zip" ]]; then
    source_default="$ROOT/data/raw/$set/$set.zip"
  elif [[ ! -f "$source_default" && -d "$ROOT/data/raw/$set" ]]; then
    source_default="$ROOT/data/raw/$set"
  fi
  source="$(ask_path 'Path to the MovieLens ZIP or extracted folder' "$source_default")"
  [[ -e "$source" ]] || { warn "Not found: $source"; return 1; }
  python3 "$ROOT/scripts/verify_movielens.py" --set "$set" --source "$source" || {
    warn "Verification failed; no training files were installed."
    return 1
  }
}

find_ratings() {
  local name
  for name in ml-25m ml-latest-small; do
    if [[ -f "$ROOT/data/raw/$name/ratings.csv" ]]; then
      printf '%s' "$ROOT/data/raw/$name/ratings.csv"
      return 0
    fi
  done
  return 1
}

step_wikidata() {
  say "Collecting the Wikidata seed."
  say "  Writes $IN_CONTAINER_DATA/datasets/raw/wikidata/ (capped pilot sample, CC0)."
  say "  This talks to query.wikidata.org and takes a few minutes."
  if ! in_container python google_drive/collect_wikidata_seed.py; then
    die "The collector failed. Check the container's network access and rerun."
  fi
  pull_out "/app/datasets/raw/wikidata" "$ROOT/datasets/raw/wikidata" \
    || die "Collector succeeded, but the seed could not be copied to the repository."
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
    --out "$IN_CONTAINER_DATA/data/derived/catalogue.json" \
    --review-dir "$IN_CONTAINER_DATA/data/review" || die "Import failed."
  pull_out "$IN_CONTAINER_DATA/data/derived" "$ROOT/data/derived" \
    || die "Could not copy catalogue.json back to the repository."
  pull_out "$IN_CONTAINER_DATA/data/review" "$ROOT/data/review" \
    || die "Could not copy the review file back to the repository."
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
  # The interactive menu can reach this with no container, where every command
  # below would fail one at a time with a Docker error rather than one sentence.
  if ! docker compose "${compose_args[@]}" exec -T app true >/dev/null 2>&1; then
    warn "The container is not running; the trainers cannot reach it."
    say "Start it with option 1 or 2 from the first menu, then come back."
    return 1
  fi
  say "Training the models."
  local ratings links catalogue ratings_in links_in catalogue_in
  ratings="$(ask_path 'MovieLens ratings.csv (blank to skip stage-1 data)' \
    "$(default_if_exists "$(find_ratings)")")"
  if [[ -z "$ratings" || ! -f "$ratings" ]]; then
    warn "No ratings.csv, so there is nothing to train on. Skipping the trainers."
    return 0
  fi

  catalogue="$ROOT/data/derived/catalogue.json"
  [[ -f "$catalogue" ]] || die "Run the import step first: there is no catalogue."
  links="$(dirname "$ratings")/links.csv"
  if [[ ! -f "$links" ]]; then
    links="$(ask_path 'MovieLens links.csv (required to match ratings to catalogue titles)' "")"
  fi
  [[ -f "$links" ]] || die "links.csv is required. Download a MovieLens dataset from the data menu."

  ratings_in="$(push_in "$ratings" ratings.csv)"
  links_in="$(push_in "$links" links.csv)"
  catalogue_in="$(push_in "$catalogue" catalogue.json)"
  in_container python scripts/prepare_movielens.py \
    --ratings "$ratings_in" --links "$links_in" --catalogue "$catalogue_in" \
    --out "$IN_CONTAINER_DATA/data/raw/interactions.csv" || die "Preparation failed."
  pull_out "$IN_CONTAINER_DATA/data/raw/interactions.csv" "$ROOT/data/raw/interactions.csv" \
    || die "Could not copy prepared interactions back to the repository."
  in_container python scripts/build_models.py \
    --catalogue "$catalogue_in" || die "Build failed."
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
  # An optional preset skips the prompt, mirroring `-Data download` on the
  # Windows side: `dev_up.sh 4 download` is the non-interactive form.
  local choice="${1:-}"
  if [[ -z "$choice" ]]; then
    say ""
    say "What would you like to do?"
    say "  1) Download the MovieLens ratings     (needed before training)"
    say "  2) Collect the Wikidata seed          (needs internet)"
    say "  3) Import the seed into catalogue.json (writes data/review/)"
    say "  4) Load catalogue.json into the graph  (required before the app shows titles)"
    say "  5) Train the models                   (needs option 1 done)"
    say "  6) All of the above, in order"
    say "  7) Verify manually downloaded MovieLens files"
    say "  8) Nothing — just finish setup"
    printf 'Choice [8]: '
    read -r choice || choice="8"
    choice="${choice:-8}"
  fi
  case "$choice" in
    1) step_download ;;
    2) require_app && step_wikidata ;;
    3) require_app && step_import ;;
    4) require_app && step_load ;;
    5) require_app && step_train ;;
    6) require_app && { step_download; step_wikidata; step_import; step_load; step_train; } ;;
    7) step_verify ;;
    8) say "Nothing else to do." ;;
    download) step_download ;;
    verify) step_verify ;;
    collect) step_wikidata ;;
    import) step_import ;;
    load) step_load ;;
    train) step_train ;;
    *) warn "Not a menu option; nothing was run." ;;
  esac
}

if [[ "$stage" == "4" && ( "${2:-}" == "download" || "${2:-}" == "verify" ) ]]; then
  # Host-only MovieLens actions can run even before the app container exists.
  run_menu "${2}"
  exit 0
fi

run_menu "${2:-}" || exit 1

say "Ready: http://127.0.0.1:${APP_PORT}/"
say ""
say "Open http://127.0.0.1:${APP_PORT}/ and sign in."
