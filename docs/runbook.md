# Runbook — local V1

Everything here is for the single-machine Docker Compose deployment that V1
is scoped to (C-456). There is no hosted environment, no public ingress and no
scheduled job outside the container.

Commands assume the repository root and a `bash` shell (WSL, Git Bash or any
Linux/macOS terminal). `APP_PORT` defaults to `8000`.

---

## 1. First run

```bash
git clone <repo> bebinchi && cd bebinchi
./scripts/dev_up.sh
```

The script does five things, in order:

1. creates `.env` with a random `BBCHI_SECRET_KEY` and `BBCHI_NEO4J_PASSWORD`
   (mode 600, never printed, never committed) from `.env.example`;
2. `docker compose -f infra/compose/compose.yaml up -d --build`;
3. polls `http://127.0.0.1:${APP_PORT}/health/ready` for up to 180 s;
4. on timeout, prints the last 40 container log lines and stops with an error;
5. offers to create the first application administrator — the email is read
   normally, the password with `read -s`, and both go to
   `manage.py bootstrap_admin` through **stdin**, so neither appears in `ps`,
   `.env`, or a log.

First build is the slow part: it compiles LightFM from the pinned commit
(C-130, C-182) and downloads the Neo4j and Node images. Expect several
minutes; later starts are seconds.

**Host requirement (C-463):** 4 GB RAM, 2 vCPU, 2 GB free disk for data plus
1.5 GB for the image. The measured values from your first run belong in
section 8 below — the numbers in the specification are targets, not results.

### Why readiness can take a while

`/health/ready` is 200 only when SQLite is writable, `RETURN 1` succeeds on
Neo4j, and the maintenance flag is absent (C-464). On a first run the
supervisor sets the graph password, starts Neo4j, waits for Bolt, then runs
`collectstatic` and `migrate` before starting Django. Neo4j initialising its
store is the 20–60 s part; until Django is up there is nothing to poll, so a
slow first boot shows as connection refused on `${APP_PORT}`, not as a crash.

On a **fresh volume only**, the password is handed to
`neo4j-admin dbms set-initial-password` as a positional argument, because
Neo4j 5.26 has no stdin or `@file` form and explicitly disables picocli's
`@file` expansion. The value therefore appears in that short-lived child's
argv — visible only inside this single-user container — and every line the
command prints is redacted by the supervisor before it is logged. That is the
narrowest form Neo4j permits; the alternative, presigning `dbms/auth.ini`, is
fragile because Neo4j only applies it while the system graph still has the
default user.

### If it never becomes ready

| Last log says | Meaning | What to do |
|---|---|---|
| `set-initial-password failed` | the value is shorter than 8 characters, or the data volume is not writable by uid 7474 | fix `.env` and `docker compose ... down -v` to start from a fresh volume |
| `neo4j` never prints `Started` | JVM memory or volume permissions | `docker compose ... logs app`; check free RAM (512 MiB heap + 512 MiB page cache are reserved) |
| `supervisor: neo4j exited` | Neo4j refused to start | the line above it has the reason; a corrupt store needs section 6 |
| `migrate failed` | SQLite volume mounted read-only or full | `docker compose ... down`, check disk, start again |
| `not_ready reason=db` but Neo4j is up | data volume permission | the runtime user is uid 10001; a volume created by another user must be recreated |
| `address already in use` | `APP_PORT` taken | `APP_PORT=8010 ./scripts/dev_up.sh` |
| `collectstatic failed` | the data volume is read-only or full | `docker compose ... down`, check disk, start again |

---

## 2. Everyday commands

```bash
# start / stop without losing data
docker compose -f infra/compose/compose.yaml up -d
docker compose -f infra/compose/compose.yaml stop

# follow logs (one line per event: timestamp, level, component, message)
docker compose -f infra/compose/compose.yaml logs -f app

# a single health probe, exactly as the container healthcheck does it
docker compose -f infra/compose/compose.yaml exec app \
  python infra/runtime/healthcheck.py

# open a Django shell in the running container
docker compose -f infra/compose/compose.yaml exec app \
  python apps/api/manage.py shell
```

Container stop is ordered: SIGTERM → Django gets 10 s → Neo4j gets 30 s →
exit 0, and `stop_grace_period` is 45 s, so Docker never SIGKILLs a tidy
shutdown. `docker compose down` (no `-v`) keeps the three volumes:
`bbchi_neo4j_data`, `bbchi_sqlite`, `bbchi_profile_photos`.

---

## 3. Environment

`.env` is generated on first run and read by Compose (`env_file`). Every key
is documented in `.env.example`; the ones an operator actually touches:

| Variable | Default | Effect |
|---|---|---|
| `BBCHI_SECRET_KEY` | — (required) | Django secret; changing it invalidates sessions, not password hashes |
| `BBCHI_NEO4J_PASSWORD` | — (required) | Neo4j `neo4j` password. Applied **once**, on the first start of a fresh data volume; changing it later does not change an existing graph password |
| `APP_PORT` | `8000` | the only published port |
| `BBCHI_ALLOWED_HOSTS` | `*` | host header allow-list; `*` is the local demo default |
| `BBCHI_DEBUG` | `0` | must stay `0` for the built app: `DEBUG=1` switches off the hashed-static manifest |
| `BBCHI_WHITENOISE` | `1` in the image | serve the collected bundle with the manifest storage. The supervisor sets it for its children, so a missing value in `.env` cannot ship an unstyled app |
| `BBCHI_RECOMMENDER_ENABLED` | `1` | kill switch: `0` makes the recommendation route answer the approved 503 |
| `BBCHI_ALLOW_RETENTION` | `1` | retains de-identified history after account deletion; allowed only on the local-only boundary (C-460). Set `0` to delete |
| `BBCHI_COOKIE_SECURE`, `BBCHI_SSL_REDIRECT` | `0` | only for a future HTTPS proxy; leave `0` locally |
| `BBCHI_TRUST_PROXY` | `0` | honour `X-Forwarded-For`; leave `0` unless a trusted proxy sets it, otherwise throttles can be bypassed |

Nothing in `.env` is ever printed by the application or the supervisor. The
supervisor's log lines carry component, level and message only.

---

## 4. Accounts and roles

- The first administrator comes from `manage.py bootstrap_admin` (stdin email,
  stdin password). It refuses if an administrator already exists (C-402).
- Four roles: `admin` > `operator` > `moderator` > `user` (C-497). A route with
  no explicit permission is denied to a plain user.
- Moderators see their own moderation history; operators read all audit
  history; only administrators edit another account's display name.
- Account deletion is a two-step, typed confirmation in the UI. On this
  local-only boundary the de-identified history is kept (C-460); switching
  `BBCHI_ALLOW_RETENTION=0` makes deletion purge instead.

---

## 5. The recommendation route

`GET /api/recommendations/` serves 10 titles per batch from one immutable
snapshot, with an opaque cursor for the next batch (C-481). Three states are
possible, and they look different on purpose:

| State | API | UI |
|---|---|---|
| both model stages present | 200, cascade order | cards with reason phrases |
| stage 2 missing | 200, stage-1 order, `reason_codes: ["stage1_only"]` | same cards, no probabilities |
| no model artefact | 503, `سامانه‌ی پیشنهاد هنوز آماده نیست.` | error state with the approved sentence, never an empty list |

A brand-new account with zero events gets the popularity fallback flagged
`reason_codes: ["popular"]`. `models/registry.json` is what the loader looks
for; training it is section 7. The catalogue, accounts, comments and
moderation work with no model at all — only the recommendation route degrades.

---

## 6. Backup, restore, and the maintenance window (C-465, C-437)

The maintenance flag makes every **write** route answer 503 while reads keep
working, so a backup is taken from a consistent store.

```bash
# 1. close the write window by hand (the export raises the flag itself, so this
#    is only needed when you want writes paused before the export starts)
docker compose -f infra/compose/compose.yaml exec app \
  python apps/api/manage.py maintenance on

# 2. export (SQLite backup API, offline Neo4j dump, photo volume, manifest last)
docker compose -f infra/compose/compose.yaml exec app \
  python scripts/export_archive.py

# 3. copy the archive out of the container before it is cleaned up
docker compose -f infra/compose/compose.yaml cp app:/var/lib/bbchi/archives ./archives

# 4. reopen
docker compose -f infra/compose/compose.yaml exec app \
  python apps/api/manage.py maintenance off
```

- The archive is staged under `/var/lib/bbchi/archives/<id>/`; the directory is
  **not** a volume, and the finished `.tar` is deleted one hour after creation
  by the supervisor's idle tick and again at startup (C-438). Copy it out in
  step 3 or it is gone. An administrator can also download it through
  `GET /api/management/archive/{id}/`, which is the only route that reaches
  the staging area.
- `manifest.json` is written last and lists every entry with `path`, `bytes`
  and `sha256`, plus `format_version`, `created_at_utc`, `app_version` and
  counts. A restore validates **every** digest before touching data; one
  mismatch rejects the whole archive with no partial write.
- The archive never contains `BBCHI_SECRET_KEY`, the Neo4j password, database
  users/sessions, or session rows (C-435).

### Restoring

```bash
# 1. validate + swap SQLite and photos; the archive id is the tar's stem
docker compose -f infra/compose/compose.yaml exec app \
  python scripts/restore_archive.py 20261202T160000Z-a1b2c3

# 2. reload the graph: the restore leaves the maintenance flag raised and needs
#    the Neo4j child stopped, which happens during a container restart
docker compose -f infra/compose/compose.yaml restart app

# 3. clear the write window only once readiness reports both stores healthy
docker compose -f infra/compose/compose.yaml exec app \
  python apps/api/manage.py maintenance status
docker compose -f infra/compose/compose.yaml exec app \
  python apps/api/manage.py maintenance off
```

`restore_archive.py` refuses an archive whose manifest does not validate and
prints the failing entry. It also keeps a copy of the replaced database as
`db.sqlite3.pre-restore.sqlite3`, so a bad restore is not a one-way door.

After a restore from a database created with a **different** `BBCHI_SECRET_KEY`,
password hashes still verify (Django hashes are key-independent) but every
session is invalid: users sign in again. The Neo4j `neo4j` user password is
re-established from `.env` by the supervisor on the next start.

---

## 7. Training the models

Training never runs inside the serving process. It is a CLI job with an
advisory lock so two runs cannot overlap.

```bash
docker compose -f infra/compose/compose.yaml exec app \
  python scripts/build_models.py --snapshot 2026-12-02
```

Outputs land in `models/` (git-ignored): stage-1 LightFM pickle, the
four-feature stage-2 head, the catalogue and item-feature index, and
`registry.json` with `model_version`, which is copied into every served
snapshot. The grid search and the five-baseline comparison write
`docs/evaluation.md`; the numbers in the thesis come from there and from a
commit, never from a hand-typed table.

Restart the container after a new model is registered — the engine is loaded
once per process.

---

## 8. Resource envelope, measured

Fill this in from the first real run; the specification's numbers are targets
(C-463). `docker stats --no-stream` while the app is idle, then again during a
recommendation request.

| Measurement | Target | Measured |
|---|---|---|
| container RSS, idle | — | |
| container RSS, serving | — | |
| first `up` to `/health/ready` 200 | ≤ 180 s | |
| image size | ~1.5 GB | |
| `bbchi_neo4j_data` after import | — | |
| `bbchi_sqlite` | — | |

---

## 9. Tests

```bash
# backend/API contract tests (102 + 9 tests)
BBCHI_ALLOW_INSECURE_DEV=1 python -m pytest tests/api -q

# frontend suites: 54 pure-logic + 18 component tests (node:test + tsx + JSDOM)
./tests/web/run.sh            # both layers
./tests/web/run.sh unit       # pure logic only
./tests/web/run.sh components # React DOM only

# type-check and build the SPA
cd apps/web && npm run typecheck && npm run build
```

`tests/web/run.sh` copies each layer into `apps/web/.web-tests/` before running
it, because `node --test` resolves imports from the test file's own directory
and `tests/web/` cannot see `apps/web/node_modules`. The copy is removed
afterwards, including on failure; `apps/web/npm test` delegates to the same
script.

Component suites start with `import React from "react"`. `tsx` compiles TSX
through the app's compiler configuration, which does not inject the automatic
runtime, so without the binding the first `render` throws `React is not
defined`. The runner's header explains this; the unit layer is the part that
`npm run typecheck` covers.

E2E (`tests/run-e2e.mjs`, Playwright) is the C-445 gate and needs a Docker
daemon; it is not run from this runbook's other sections.

---

## 10. Known limits

- **No model artefacts ship with the repository.** Until section 7 runs, the
  recommendation route answers 503 by design. The rest of the app is complete.
- **No poster images.** V1 has no approved image source; the UI renders an
  accessible monogram tile instead (`poster_url: null`).
- **A single catalog import path.** `scripts/import_catalog.py` is the only
  way data enters Neo4j; it is CLI-only and never reachable from a route.
- **One published port, one container.** Neo4j's HTTP connectors are off and
  Bolt listens on loopback inside the container only, so nothing else is
  reachable from the host.
