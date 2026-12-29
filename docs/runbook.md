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
./scripts/dev_up.sh          # Linux, macOS, WSL
```

On Windows, from `cmd` or PowerShell in the repository root:

```bat
scripts\dev_up.bat
```

Use `scripts\dev_up.bat` rather than the `.sh` under Git Bash. The launcher
runs `scripts/docker-wizard.ps1`, which handles Windows paths and the
credential staging natively. WSL users should follow the POSIX path.

The script does five things, in order:

1. creates `.env` with a random `BBCHI_SECRET_KEY` and `BBCHI_NEO4J_PASSWORD`
   (mode 600, never printed, never committed) from `.env.example`; an existing
   file is preserved and checked for both non-empty values (Neo4j password: at
   least 8 characters) before Compose runs;
2. `docker compose -f infra/compose/compose.yaml up -d --build`;
3. polls `http://127.0.0.1:${APP_PORT}/health/ready` for up to 180 s;
4. on timeout, prints the last 40 container log lines and stops with an error;
5. offers to create the first application administrator — the email is read
   normally, the password with `read -s`, and both go to
   `manage.py bootstrap_admin` through **stdin**, so neither appears in `ps`,
   `.env`, or a log;
6. offers the data menu below.

### Choosing what the wizard does

Both wizards open with the same question, and `1` reproduces the old behaviour
of running everything:

| | |
|---|---|
| 1 | Full setup — build, wait for readiness, create the administrator |
| 2 | Start only — reuse the image already built, no compile, no `--build` |
| 3 | Rebuild — re-run the build, then start and wait |
| 4 | Data menu — download/verify work offline; other steps need a running container |
| 5 | Status and logs — `ps` plus the last 40 log lines; writes no `.env` |
| 6 | Quit |

`scripts/dev_up.sh 2` and `scripts\dev_up.bat 2` skip the prompt. The shell
wizard reads `$1`; `dev_up.bat` forwards its arguments to
`scripts/docker-wizard.ps1`, which reads them as `-Stage` and `-Data`.

`dev_up.bat` is a launcher; the logic is in `docker-wizard.ps1`. The launcher
exists because a double-clicked console closes the instant the script ends,
and a syntax error inside the `.ps1` means nothing in it runs — including any
pause it contains. Only the `.bat` can catch that, so it checks the exit code
and pauses on failure.

A rebuild is cheap after the first one: `RUN` steps use cache mounts for apt,
pip and npm, so changing `requirements.txt` refetches only what changed
instead of every wheel.

### Windows specifics

**PowerShell, not batch.** The wizard was 992 lines of batch and 59 labels,
and each feature cost a fight with `cmd`'s parser rather than the problem
being solved. `docker-wizard.ps1` is the same wizard in a language with real
functions, typed variables and `Read-Host -AsSecureString`.

Nothing about C-395–C-402 or C-499 moved with it: the administrator's email
and password still reach `bootstrap_admin` on stdin, still never appear in a
command line, `.env`, or the transcript, and the staging file is overwritten
with zeroes before it is deleted.

If PowerShell is missing — a stripped-down or Server Core install — the
launcher says so and stops. Every supported Windows desktop has it.

There is no `pwsh` in the environment where this repository is developed, so
the `.ps1` is covered by static tests only. The `2>&1` trap above is exactly
the class of bug those tests missed and a single real run caught; treat a
Windows failure report as more authoritative than a green test run here.

**`2>&1` under `$ErrorActionPreference = 'Stop'` is a trap.** This is worth a
paragraph because it cost a real first run. On **Windows PowerShell 5.1** — and
5.1 is what `powershell.exe` is on every Windows that ships it — redirecting a
native command's stderr inside a script raises an `ErrorRecord` with
`NativeCommandError`, and `Stop` turns the first one into a terminating error.
`& docker info 2>&1` therefore killed the wizard on the line meant to *check*
Docker, printing Docker's raw `npipe:////./pipe/dockerDesktopLinuxEngine` text
instead of the sentence written for a stopped engine. The `-ne 0` test below
it never ran.

Every native command now goes through `Invoke-Native`, which relaxes the
preference around the call, restores it in a `finally`, reads `$LASTEXITCODE`
in its own scope, and flattens stderr to plain strings before returning. A
test enforces that it is the *only* place in the file that redirects `2>&1`.
PowerShell 7 does not need this, but the launcher calls `powershell`, not
`pwsh`, so 5.1 is what actually runs.

| Thing | Why it matters |
|---|---|
| Docker Desktop must be **running** | Checked before anything else. A stopped Desktop makes every later `docker compose` call hang for about a minute and then fail with a socket error that never mentions Docker Desktop. If the engine is installed but not listening, the wizard offers to start it and polls for up to 90 s, because that is the failure most first runs hit. |
| `curl.exe` | Ships with Windows 10 1803+; used for the readiness poll. If it is missing, the poll fails and you get the log dump instead of a false success. |
| No Python or bash on the host | Every pipeline step runs inside the container. Nothing is installed on Windows. |
| `.gitattributes` | Pins `.bat` to CRLF and `.sh` to LF, so `core.autocrlf=true` (the Windows default) cannot break either one. |
| `.env` permissions | Tightened with `icacls` to the current user. A plain copy would inherit the folder's ACL, which commonly lets every local account read the two secrets. |
| Paths in prompts | Type Windows paths (`C:\Users\you\Downloads\ratings.csv`). The wizard converts nothing: it copies the file into the container, so host and container paths never have to match. |

### The data menu

Setup alone gives you a working app and an empty catalogue. The menu is what
fills it, and it exists so the first run does not require reading section 7 to
find out that four separate scripts need running in a specific order:

| Option | Runs | Needs |
|---|---|---|
| 1 — download | `scripts/fetch_data.py` on the host | internet; ~1 MB or ~250 MB |
| 2 — collect | `google_drive/collect_wikidata_seed.py` | internet |
| 3 — import | `scripts/import_catalogue.py` | the seed; writes `data/derived/` and `data/review/` |
| 4 — load | `scripts/load_catalogue.py` | `catalogue.json` |
| 5 — train | `prepare_movielens.py`, `build_models.py`, `train_stage1.py`, `train_stage2.py`, `--check` | a downloaded `ratings.csv` |
| 6 | all of the above in order | |
| 7 — verify manual files | `scripts/verify_movielens.py` | a MovieLens ZIP or extracted folder |
| 8 | nothing | |

The download is first because everything after it can run unattended once it
is done. It offers two sizes:

| Dataset | Ratings | Titles | Size | Use |
|---|---|---|---|---|
| `ml-latest-small` | 100k | 9k | ~1 MB | proves the whole pipeline in seconds |
| `ml-25m` | 25M | 62k | ~250 MB | what the specification's numbers assume |

Small is the default: a first run that takes 20 minutes on a hotel wifi before
the operator has seen anything work is a failed first run. The 25M set is one
keypress away when the machine and the link can take it.

The download runs **on the host**, not in the container, and writes to
`data/raw/ml-25m/` or `data/raw/ml-latest-small/`. It is resumable: a dropped
connection leaves a `.part` file, and running the step again continues from the
byte it reached instead of starting the 250 MB over. An archive that is already
unpacked is not downloaded again. The wizard also asks for an optional trusted
CA PEM path; leave it blank on a normal connection, or provide the administrator-issued
CA bundle if a TLS-inspecting proxy causes `CERTIFICATE_VERIFY_FAILED`.

If the network download is blocked, get the official archives manually:

- [`ml-25m.zip`](https://files.grouplens.org/datasets/movielens/ml-25m.zip)
- [`ml-latest-small.zip`](https://files.grouplens.org/datasets/movielens/ml-latest-small.zip)

In the data menu choose **7 — Verify manually downloaded MovieLens files**. Give it the ZIP path or the extracted folder. It checks the ZIP/CSV integrity, validates the required `ratings.csv`, `links.csv`, and `movies.csv` headers and rows, then installs only those files under `data/raw/<dataset>/` for the existing train step. No manual file renaming is needed.

#### If MovieLens download reports `CERTIFICATE_VERIFY_FAILED`

This is a host-side HTTPS trust problem, not a Docker daemon problem. A VPN,
security product, or corporate proxy may replace the site's TLS certificate
with one signed by its own root CA, or the Python installation may not have an
up-to-date trusted root. Do **not** turn off certificate verification. Obtain
the trusted root CA from the machine/security administrator and use the PEM
bundle explicitly:

```powershell
python scripts/fetch_data.py --set ml-25m --ca-bundle "C:\\path\\to\\proxy-root.pem"
```

The `.part` file is kept, so this resumes the interrupted transfer. The same
flag works with `ml-latest-small`. Alternatively, install the trusted root in
Windows' **Trusted Root Certification Authorities** store or set
`$env:SSL_CERT_FILE` to a PEM bundle before starting the wizard; Python's
normal system trust remains enabled. Never use an unverified TLS context or
`curl -k` for this download.

Options 3–5 accept a path and fall back to the documented default, so a run
that used option 1 can be finished by pressing Enter. The trainer checks both
dataset folders itself, so a downloaded file is used without being asked for.
The default is only offered when the file is actually there, so pressing Enter
cannot hand the script a path it already knows is missing.

Everything runs **inside the container**, where Neo4j and the pinned LightFM
build live. The image does not contain `data/` or `datasets/` (they are
git-ignored), so a host file you name is `docker cp`-ed in, and the outputs —
`catalogue.json`, the review file, `interactions.csv`, the seed — are copied
back to the same host paths before the step ends. Anything a step writes stays
on your machine.

Option 4 writes to `models/` inside the container, because that is where the
API resolves `BASE_DIR/models`. That path is the `bbchi_models` volume, so the
artefacts survive `up --build` and a restart. Without the volume a rebuild
would quietly return the app to "no model yet" and `/api/recommendations/`
would answer the approved 503 again with nothing obviously changed.

First build is the slow part: it compiles LightFM from the pinned commit
(C-130, C-182) and downloads the Neo4j and Node images. Expect several
minutes; later starts are seconds.

**Host requirement (C-463):** 4 GB RAM, 2 vCPU, 2 GB free disk for data plus
1.5 GB for the image. The measured values from your first run belong in
section 8 below — the numbers in the specification are targets, not results.

### If the build fails on `auth.docker.io` with 403 or 429

The build needs four base images from Docker Hub (`node`, `python`, `neo4j`,
`python`). The failure looks like this and it is **not** a problem with the
repository:

```
failed to solve: failed to fetch anonymous token: unexpected status from
GET request to https://auth.docker.io/token?...: 403 Forbidden
```

`403 Forbidden` comes from the anonymous token endpoint. `429` comes from the
anonymous pull rate limit. Both mean Docker Hub refused the request before it
ever looked at the Dockerfile.

In order of what usually works:

1. **Sign in to Docker Hub in Docker Desktop.** Anonymous pulls are the ones
   that are limited and filtered; an account raises the ceiling. Settings →
   Docker account.
2. **Turn off the VPN or corporate proxy** for this build. A TLS-inspecting
   proxy is the most common cause of a 403 from the *token* endpoint, because
   it intercepts the request and Docker Hub sees something it will not serve.
3. **Let the wizard use a mirror.** It does this by itself: when the probe
   fails it walks a list, checks each with a real manifest request, and builds
   through the first that answers.

   | Mirror | What it is | Has the pinned tags? |
   |---|---|---|
   | `docker.iranserver.com` | full Docker Hub proxy | yes |
   | `docker.arvancloud.ir` | lazy pull-through cache | behind on recent patch tags |
   | `mirror.gcr.io` | Google's cache | yes, but filtered from Iran |

   ```
   Trying mirrors automatically. Each one is checked with a real image request.
     docker.iranserver.com serves all three base images.
   Using mirror: docker.iranserver.com
   ```

   To pin one yourself:

   ```bat
   set BBCHI_MIRROR=docker.iranserver.com
   scripts\dev_up.bat
   ```

   **Why ArvanCloud alone is not enough.** It is a *lazy* cache: it holds a
   tag only after someone has pulled it through. It had
   `library/python:3.12.16-bookworm` but answered `404` for
   `library/node:26.13.0-bookworm` and `library/neo4j:5.26.32-community`,
   because those patch tags were days old. It does have `node:26`,
   `node:latest` and `neo4j:5.26-community`, so it is a healthy mirror that
   is simply behind. That is why the chain starts with a full proxy.

   **The `library/` trap.**

   Every mirror takes the namespace written out:

   | Mirror | Node image |
   |---|---|
   | `docker.iranserver.com` | `docker.iranserver.com/library/node:26.13.0-bookworm` |
   | `docker.arvancloud.ir` | `docker.arvancloud.ir/library/node:26.13.0-bookworm` |
   | `mirror.gcr.io` | `mirror.gcr.io/library/node:26.13.0-bookworm` |

   The probe asks for all three base images, not just node. One mirror can
   carry `node` and not `neo4j`, and the build would then fail on the second or
   third `FROM` after several minutes, with a `manifest unknown` naming no
   mirror. A mirror that is missing any of the three is skipped.

   `node:26.13.0-bookworm` is shorthand for `docker.io/library/node:...`, and
   a mirror is addressed by repository path, so it expects the namespace.
   `mirror.gcr.io` is no exception, whatever older notes here said:
   `/v2/library/node/manifests/<tag>` returns a real index and `/v2/node/...`
   returns `404`.

   Because the references differ per mirror, the Dockerfile takes three
   separate arguments — `NODE_IMAGE`, `PYTHON_IMAGE`,
   `NEO4J_IMAGE` — holding whole references, each defaulting to the exact
   Docker Hub name the project always used. With no mirror set, the build is
   unchanged byte for byte.

   **About `registry-mirrors`.**

   Docker Desktop → Settings → Docker Engine → `registry-mirrors` affects
   `docker pull`. It does **not** affect `docker build`: BuildKit resolves
   `FROM` through its own path. Setting it and rebuilding sends you in a
   circle, which is why the wizard passes the override file instead.

4. **Build somewhere else and move the image.** If nothing on this machine can
   reach a registry at all, use a machine that can:

   ```bat
   :: on the machine with access
   docker save bbchi:0.1.0 -o bbchi.tar

   :: on this machine
   docker load -i bbchi.tar
   docker compose -f infra\compose\compose.yaml up -d
   ```

   The compose file has `image: bbchi:0.1.0` and a working `docker load`
   satisfies it, so no build is attempted.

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
| `is owned by uid 10001; expected 7474` | Docker seeded the volume from the image directory, which was owned by the runtime user | fixed: the three Neo4j directories are handed back to `root` in the image, and the supervisor repairs the app's own uid. On an older image, `docker compose ... down -v` recreates the volume |
| `not_ready reason=db` but Neo4j is up | data volume permission | the runtime user is uid 10001; a volume created by another user must be recreated |
| `address already in use` | `APP_PORT` taken | `APP_PORT=8010 ./scripts/dev_up.sh` |
| `collectstatic failed` | the data volume is read-only or full | `docker compose ... down`, check disk, start again |

---

## Parallel ranker validation (package 2)

The bundle-2 validation-only script never reads `test_final`:

```bash
PYTHONPATH=. BBCHI_SECRET_KEY=test-only BBCHI_NEO4J_PASSWORD=test-only \
python scripts/validate_ranker.py \
  --interactions data/derived/interactions.csv \
  --catalogue data/derived/catalogue.json \
  --scores /path/to/fitted-scores.json \
  --split-seed 42 \
  --output /tmp/bbchi-rank-validation.json
```

`--scores` accepts `{"gcn": {user: {title: score}}, "ml": {user: {title: score}}}`.
Use the same `--split-seed` for training and validation; if omitted here, the
script falls back to `--seed` for backward compatibility. Omitting `--scores`
uses a deterministic fixture and is labelled
`not_model_acceptance`; it cannot be used as quality evidence. Results are
written to the JSON artifact and stdout.

The 100-user latency diagnostic is separate from quality validation and uses
synthetic scores/content only:

```bash
PYTHONPATH=. python scripts/benchmark_ranking.py \
  --users 100 --catalogue-size 320 --ranker hist_gbdt \
  --output /tmp/bbchi-latency.json
```

It reports p50/p95 in milliseconds and `test_final_evaluated=false`. No hosted
deployment or new dependency is required. See `docs/evaluation.md` for the
current smoke-result provenance and limits.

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

# 4. verify the export and readiness, then reopen
docker compose -f infra/compose/compose.yaml exec app \
  python apps/api/manage.py maintenance status
# `maintenance off` currently only writes the flag; readiness must be checked separately.
```

- The archive is staged under `/var/lib/bbchi/archives/<id>/`; the directory is
  **not** a volume, and the finished `.tar` is deleted one hour after creation
  by the supervisor's idle tick and again at startup (C-438). Copy it out in
  step 3 or it is gone. An administrator can also download it through
  `GET /api/management/archive/{id}/`, which is the only route that reaches
  the staging area.
- `manifest.json` is written last and lists every entry with `path`, `bytes`
  and `sha256`, plus `format_version`, `archive_id` and SQLite/photo counts.
  A restore validates **every** digest and SQLite row count before touching
  data; one mismatch rejects the whole archive with no partial write.
- The archive contains no `BBCHI_SECRET_KEY`, Neo4j password or Django session
  rows (C-435). SQL session rows are removed from the SQLite **copy**, never
  from the live database.
- **Graph and merge limitation:** the exporter attempts an offline Neo4j dump,
  but the restore path currently swaps only SQLite/photos. It does not load
  the graph dump or verify post-load graph counts. The C-388 account/comment/
  rating/event merge rules are also not implemented; this is not a complete
  restore. A real offline dump/load remains unvalidated.

### Restoring

```bash
# 1. validate + swap SQLite and photos; the archive id is the tar's stem.
#    Missing archived account ids require both the global and per-account
#    deletion confirmations; use the management API for that typed flow.
docker compose -f infra/compose/compose.yaml exec app \
  python scripts/restore_archive.py 20261202T160000Z-a1b2c3

# 2. Graph restore is NOT implemented by this command. It leaves the
#    maintenance flag raised; do not reopen writes expecting a restored graph.
#    An offline neo4j-admin dump/load and post-load counts still need implementation.

# 3. Inspect status, but do NOT run `maintenance off` for a complete restore
#    until graph loading and post-load counts are implemented and readiness is
#    genuinely healthy. The flag command alone does not enforce readiness.
docker compose -f infra/compose/compose.yaml exec app \
  python apps/api/manage.py maintenance status
```

`restore_archive.py` refuses an archive whose manifest, entries, digests,
SQLite counts or account-deletion confirmations do not validate. It also keeps
a copy of the replaced database as `db.sqlite3.pre-restore.sqlite3`. Validation
happens before the live database or photo directory is changed. Validation
refusals before the window starts leave its previous state unchanged; an
export failure or a failure after the window starts leaves maintenance raised.

After a restore from a database created with a **different** `BBCHI_SECRET_KEY`,
password hashes still verify (Django hashes are key-independent) but every
session is invalid: users sign in again. The Neo4j `neo4j` user password is
re-established from `.env` by the supervisor on the next start.

---

## 7. Training the models

Training never runs inside the serving process (C-457 rule 1). It is a
four-step CLI job, and each step's output is the next step's input.

### Quick path — prove the pipeline with sample data

If you want to see the four steps work before fetching a real catalogue:

```bash
python scripts/sample_catalogue.py --out /tmp/bbchi-sample
# then steps 1b-4 with /tmp/bbchi-sample/catalogue.json and interactions.csv
```

Twelve **invented** works with intensities set, so every feature family gets
exercised. It exists to make the pipeline runnable and testable offline; it is
never data.

### Step 0 — get the inputs

Read [Data provenance and use gates](data-provenance.md) before downloading or
redistributing MovieLens data. Dataset rights and reviewer-approved aliases
are separate gates from CSV/schema verification.

Two inputs are not in the repository, and both are deliberate:

| Input | Where | Why not committed |
|---|---|---|
| the Wikidata seed | `datasets/raw/wikidata/catalog_seed.csv` | collected, not authored; CC0 but large |
| interaction data | `data/raw/interactions.csv` | MovieLens's terms forbid redistribution |

```bash
# the seed, if you do not already have it (writes ~1,800 works)
python google_drive/collect_wikidata_seed.py

# ratings.csv, movies.csv and links.csv (menu option 1 downloads all of them)
python scripts/fetch_data.py --set ml-25m
```

`prepare_movielens.py` first maps the 0.5–5.0 star scale onto the project's
0–10 scale with `(r − 0.5) × 10 / 4.5`, then applies the approved linear
rating map. Thus 5 stars has weight `1`, 4 stars has weight `5/9`, 2.3 stars
has weight `-0.2`, and converted values strictly between 4 and 6 are neutral
and dropped. The source `value`/`rating` remains available for audit; the
`weight` column is the derived model input. MovieLens `movieId`s are not
project title IDs. The converter joins `links.csv` only through exact,
unambiguous `movielens` aliases in the catalogue; IMDb and TMDb IDs are never
fallback join keys. Conflicting or unmapped IDs are skipped and reported, and
if there are no matches training stops before writing an interactions file.
Dataset users use the namespaced `ml25m:u<id>` key. Repeated source rows are
preserved for the common signed/clipped per-pair collapse in the splitter;
the old per-user 20/10 caps are not applied by default.

### Step 1 — catalogue

```bash
python scripts/import_catalogue.py \
  --seed datasets/raw/wikidata/catalog_seed.csv \
  --labels datasets/raw/wikidata/entity_labels.csv \
  --out data/derived/catalogue.json
```

Nothing is guessed (C-468). A media type, genre, or mood label the taxonomy
does not know is written to `data/review/catalogue_unmapped.csv` and left out
of that title's features. Two fields stay empty on purpose: **intensity**
(Wikidata states presence only, and C-472 makes a missing intensity produce no
feature) and **age_band** (a rating is a review decision, not a statement).

Expect the first run to produce a substantial review file — that is the
taxonomy telling you which crosswalk entries to add, one at a time.

Once both inputs exist, create interactions using the exact external-ID
crosswalk before training:

```bash
python scripts/prepare_movielens.py \\
  --ratings data/raw/ml-25m/ratings.csv \\
  --links data/raw/ml-25m/links.csv \\
  --catalogue data/derived/catalogue.json \\
  --out data/raw/interactions.csv
```

The Windows and shell wizards run this same command and copy the files into
the container for you. Re-collect and re-import the Wikidata seed after
updating the project so the catalogue includes the IMDb/TMDb identifiers.

### Step 1b — load the catalogue into the graph

**This step was missing and it is the one that decides whether the app has any
content.** `catalogue.json` is what the trainer reads, but the API reads every
title out of **Neo4j** (`apps/api/catalog/repository.py`). Without this load the
graph is empty and `/api/titles/` answers the approved "graph unavailable" 503
on a perfectly healthy database.

```bash
docker compose -f infra/compose/compose.yaml exec app \
  python scripts/load_catalogue.py --catalogue data/derived/catalogue.json
```

It is idempotent: every write is a `MERGE` on the stable id, so re-running after
a corrected import updates rows instead of duplicating them. `--reset` deletes
existing `:Title` nodes first and **keeps** accounts, ratings, events and
exposures — it never touches `:User`. `--dry-run` reports the payload and writes
nothing.

At the end it reads the catalogue back through the same repository the API uses
and prints `repository.count_titles()`, so a shape mismatch fails loudly here
rather than as an empty catalogue page.

### Step 2 — registry

```bash
python scripts/build_models.py --catalogue data/derived/catalogue.json
```

This writes `models/registry.json`: the catalogue order, the item-feature
index, the fixed hyperparameters, and `model_version`. It does **not** write
the model.

### Step 3 — stage 1

```bash
python scripts/train_stage1.py --interactions data/raw/interactions.csv
# optional, to give accounts an age feature:
python scripts/train_stage1.py --interactions ... --ages data/raw/user_ages.csv
```

Fits LightFM (logistic, 64 components, lr 0.05, 30 epochs, `num_threads=1`,
seed 20261019) and writes `models/stage1.pkl`. The pickle holds a `Bundle` —
the model **plus** the item-feature matrix it was fitted against — because
rebuilding that matrix at serve time is the failure mode where every
prediction drifts with no error.

Served accounts have no trained embedding: they are matched through their
`age_user:` feature, which is the approved cold-start path.

### Step 4 — stage 2 (optional, better ordering)

```bash
python scripts/train_stage2.py --interactions data/raw/interactions.csv
```

Fits the four-feature logistic head and **registers it** in `registry.json`,
so `has_stage2` becomes true and the API stops returning `stage1_only`. It
imports the serving helpers (`_min_max`, `jaccard`, `mood_alignment`) rather
than re-implementing them, so training and serving cannot diverge.

### Verify

```bash
python scripts/build_models.py --check
# registry ok: v1-..., 1784 titles, stage2=yes
```

**Restart the container** after registering a new model: the engine is loaded
once per process, so a running container keeps serving the old artefacts.

### What the three states look like

| After | `/api/recommendations/` |
|---|---|
| step 2 only | 503 `سامانه‌ی پیشنهاد هنوز آماده نیست.` |
| step 3 | 200, stage-1 order, `reason_codes: ["stage1_only"]` |
| step 4 | 200, cascade order with probabilities |

The catalogue, accounts, comments and moderation work in every one of those
states — only the recommendation route degrades.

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
# backend/API + available infrastructure/ML tests; synthetic test secrets only
# PYTHONPATH=. is sufficient when conftest.py supplies the test-only BBCHI_* values.
PYTHONPATH=. python -m pytest tests/api -q

# frontend suites (run them to get the current counts; do not treat these as E2E)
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
