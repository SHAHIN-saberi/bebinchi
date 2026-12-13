#
# One image, one container, three child processes (§16.3, C-386/C-462).
# Build context is the repository root (C-184).
#
#   docker compose -f infra/compose/compose.yaml build
#
# Stage order is deliberate: the frontend and the LightFM wheel are built in
# throwaway stages and only their artefacts reach the runtime image, so the
# final image carries no Node, no compiler, and no pip cache.

# ---------------------------------------------------------------------------
# Registry base, empty by default
#
# `BBCHI_BASE_REGISTRY` prefixes every `FROM`. Empty means the four images come
# from Docker Hub exactly as written, which is the normal case and the one this
# file is reviewed against.
#
# It exists because Docker Hub can refuse the anonymous token request with 403
# or 429, and then no `FROM` can resolve at all:
#
#   failed to solve: failed to fetch anonymous token: ... 403 Forbidden
#   >>> FROM ${NODE_IMAGE} AS web
#
# A mirror is set with `docker compose -f ... -f compose.registry.yaml`, which
# passes this argument. See `infra/compose/compose.registry.yaml` for why the
# daemon's `registry-mirrors` setting is not enough for `docker build`.
#
# Each base image is a separate ARG holding the *whole* reference, because a
# shared prefix cannot express the difference between registries:
#
#   Docker Hub / ArvanCloud / most pull-through caches:  registry/library/node:tag
#   Google's mirror.gcr.io:                              mirror.gcr.io/node:tag
#
# `node:26.13.0-bookworm` is shorthand for `docker.io/library/node:...`; the
# `library/` namespace is dropped by some mirrors and required by others. A
# prefix that appended itself to `node:...` produced `.../node:...` and failed
# on ArvanCloud with a manifest-not-found, while appending `library/` to it
# produced `.../library/node:...` and failed on GCR.
#
# The defaults are the exact Docker Hub references this file always used, so a
# normal build is unchanged.
ARG NODE_IMAGE="node:26.13.0-bookworm"
ARG PYTHON_IMAGE="python:3.12.16-bookworm"
ARG NEO4J_IMAGE="neo4j:5.26.32-community"
#
# ---------------------------------------------------------------------------
# There is deliberately no `# syntax=docker/dockerfile:1.7` line.
#
# It used to be here, and it was the first thing to break a real Windows build:
#
#   failed to solve: failed to fetch anonymous token: unexpected status from
#   GET request to https://auth.docker.io/token?...: 403 Forbidden
#
# The directive makes BuildKit pull `docker/dockerfile` -- a *frontend image*
# -- before it reads a single line of this file. That is an extra Docker Hub
# dependency on top of the four base images, and it is the one that fails
# first, so the error points at a line of the Dockerfile that is not the
# problem. On a network where Docker Hub is filtered, rate-limited, or behind
# a proxy, a build that would otherwise work dies on this line.
#
# Nothing in this file needs it: there are no `RUN --mount`, no
# `COPY --link`, no `--network`, and the one heredoc (the LightFM fetch) is
# handled by BuildKit itself. Removing the directive removes the requirement.
#
# The four `FROM` lines below still need Docker Hub, which is unavoidable for
# any image. `docs/runbook.md` covers what to do when those are blocked.

# --------------------------------------------------------------------------
# 1. Frontend bundle (C-128, C-131)
# --------------------------------------------------------------------------
FROM ${NODE_IMAGE} AS web
WORKDIR /app/apps/web

# `npm ci` needs both files and refuses to run without the lock (C-131).
COPY apps/web/package.json apps/web/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --no-audit --no-fund

COPY apps/web/ ./
RUN npm run build

# --------------------------------------------------------------------------
# 2. LightFM wheel from the pinned upstream commit (C-130, C-180–C-183)
# --------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS pybuild

# C-181 permits `build-essential` here and nowhere else. It is all that is
# needed: the full `python:3.12.16-bookworm` variant already ships the CPython
# headers (`Python.h`) that a Cython extension compiles against, and its `gcc`
# pulls in `libgomp` for the OpenMP extension.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
     rm -f /etc/apt/apt.conf.d/docker-clean \
 && printf 'Binary::apt::APT::Keep-Downloaded-Packages "true";' > /etc/apt/apt.conf.d/keep-cache \
 && apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY infra/compose/requirements-build.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements-build.txt

# C-182: fetch the 1.17 release archive pinned to its commit with **Python's
# standard library** — no `git`, no `curl`, and no new package for the fetch.
# C-183: HTTPS with normal TLS validation; the commit pin is the integrity
# anchor, so no separate checksum file is added.
ARG LIGHTFM_COMMIT=688feded0717f289933b95a0134bad6fbe547331
# A plain COPY plus a plain RUN, not a heredoc: a heredoc needs a build
# frontend, and needing one is what made this stage fetch an extra Docker Hub
# image before the build could start. See `fetch_lightfm.py`.
COPY infra/compose/fetch_lightfm.py /build/fetch_lightfm.py
RUN python /build/fetch_lightfm.py "${LIGHTFM_COMMIT}" /build/lightfm.tar.gz /build/src

WORKDIR /build/src
# The exact C-130 workflow, unmodified: regenerate the C sources with Cython
# 0.29.37, then build the wheel with LIGHTFM_NO_CFLAGS=1. No source change, no
# fork, no patch (C-106/C-180).
RUN ROOT=$(ls -d /build/src/lightfm-*) \
 && cd "$ROOT" \
 && python setup.py cythonize \
 && LIGHTFM_NO_CFLAGS=1 python setup.py bdist_wheel \
 && mkdir -p /build/wheel \
 && cp dist/*.whl /build/wheel/

# --------------------------------------------------------------------------
# 3. Neo4j distribution source (C-088)
# --------------------------------------------------------------------------
FROM ${NEO4J_IMAGE} AS neo4j-src

# --------------------------------------------------------------------------
# 4. Runtime image
# --------------------------------------------------------------------------
FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BBCHI_DATA_ROOT=/var/lib/bbchi \
    BBCHI_WHITENOISE=1 \
    JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 \
    NEO4J_HOME=/opt/neo4j

# Java 17 is what Neo4j 5.26 needs and Debian Bookworm ships it (C-463), so no
# external JDK download is involved. The Neo4j tree itself comes from the
# official image below, keeping the exact 5.26.32 distribution C-088 pinned.
#
# `/var/lib/bbchi` is created **before** the Neo4j copy and owned by `bbchi`:
# the official image puts `/var/lib/neo4j/data` and `/logs` there, and a
# read-only copy of them must not be writable by the runtime user.
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
     rm -f /etc/apt/apt.conf.d/docker-clean \
 && printf 'Binary::apt::APT::Keep-Downloaded-Packages "true";' > /etc/apt/apt.conf.d/keep-cache \
 && apt-get update \
 && apt-get install -y --no-install-recommends openjdk-17-jre-headless \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 bbchi \
 && useradd --uid 10001 --gid 10001 --create-home --home-dir /var/lib/bbchi bbchi \
 && mkdir -p /var/lib/bbchi/neo4j/data /var/lib/bbchi/neo4j/logs \
             /var/lib/bbchi/neo4j/run /var/lib/bbchi/static \
             /var/lib/bbchi/db /var/lib/bbchi/profile-photos /var/lib/bbchi/archives

# Neo4j at an immutable path; only its data and log directories are writable.
# The official image symlinks `data` and `logs` to `/data` and `/logs`, which
# would leave writes outside the mounted volumes; the links are replaced with
# real directories the supervisor chowns to uid 7474 at every start.
COPY --from=neo4j-src /var/lib/neo4j /opt/neo4j
RUN rm -f /opt/neo4j/data /opt/neo4j/logs \
 && mkdir -p /opt/neo4j/data /opt/neo4j/logs

# Neo4j binds loopback only and its HTTP connectors are off (§16.3).
# `server.memory.transaction.max` does not exist in 5.26 — the setting is
# `db.memory.transaction.max` — and 5.26 validates unknown keys strictly, so
# the wrong name would stop the database from starting.
# The upstream Neo4j image may ship active defaults for settings we need to
# override. Neo4j 5.26 rejects duplicate active keys instead of applying the
# last value, so remove our managed keys before writing the hardened config.
RUN sed -i -E '/^[[:space:]]*(server\.(default_listen_address|bolt\.(enabled|listen_address)|http\.enabled|https\.enabled|memory\.heap\.(initial_size|max_size)|memory\.pagecache\.size|directories\.(data|logs|run))|db\.memory\.transaction\.max|dbms\.logs\.http\.enabled)[[:space:]]*=/d' /opt/neo4j/conf/neo4j.conf \
 && printf '%s\n' \
      'server.default_listen_address=127.0.0.1' \
      'server.bolt.enabled=true' \
      'server.bolt.listen_address=127.0.0.1:7687' \
      'server.http.enabled=false' \
      'server.https.enabled=false' \
      'server.memory.heap.initial_size=512m' \
      'server.memory.heap.max_size=512m' \
      'server.memory.pagecache.size=512m' \
      'db.memory.transaction.max=256m' \
      'dbms.logs.http.enabled=false' \
      'server.directories.data=/var/lib/bbchi/neo4j/data' \
      'server.directories.logs=/var/lib/bbchi/neo4j/logs' \
      'server.directories.run=/var/lib/bbchi/neo4j/run' \
      >> /opt/neo4j/conf/neo4j.conf

WORKDIR /app

COPY infra/compose/requirements.txt ./
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install -r requirements.txt

# numpy/scipy/scikit-learn arrive as wheels from `requirements.txt` above;
# LightFM is built against those same pinned versions in the pybuild stage.
COPY --from=pybuild /build/wheel/*.whl /tmp/wheels/
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --no-deps /tmp/wheels/*.whl && rm -rf /tmp/wheels

COPY apps/api ./apps/api
COPY scripts ./scripts
# The wizard's "collect the seed" step runs this inside the container, and the
# container has no network-independent copy of the repository to fall back on.
COPY google_drive/collect_wikidata_seed.py ./google_drive/collect_wikidata_seed.py
COPY VERSION ./VERSION
COPY infra/runtime ./infra/runtime

# The SPA bundle stays at `apps/web/dist`; `STATIC_ROOT` is under the data
# volume, which is empty at build time, so the supervisor runs `collectstatic`
# on start (see supervisor.py). Keeping the bundle here also means the settings
# can see it, exactly as they do on a developer's machine.
COPY --from=web /app/apps/web/dist ./apps/web/dist

# `/var/lib/bbchi` must be writable by the runtime user because the wizard's
# data steps run *as that user* through `docker compose exec`, and they write
# the seed, catalogue and review files under it. The image default is root, so
# without this the collector dies with EACCES on its own output directory.
RUN chmod +x infra/runtime/supervisor.py infra/runtime/healthcheck.py \
 && chown -R bbchi:bbchi /var/lib/bbchi /app \
 && chown root:root /var/lib/bbchi/neo4j/data /var/lib/bbchi/neo4j/logs /var/lib/bbchi/neo4j/run

# The three Neo4j directories are handed back to root on purpose. Docker seeds
# an empty named volume from the image directory's contents *and ownership*;
# leaving them owned by bbchi handed the volume to uid 10001, and the
# supervisor then refused to start with "owned by uid 10001; expected 7474".
# Root is the one owner it repairs without asking, so the volume arrives as
# root and is chowned to 7474 at startup, which is the documented path.

# Only the application port is published (§16.3). Bolt stays on loopback.
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=5 \
  CMD ["python", "infra/runtime/healthcheck.py"]

# The supervisor starts as root only long enough to repair volume ownership,
# then drops privileges per child; Django never runs as root (§16.3).
ENTRYPOINT ["python", "infra/runtime/supervisor.py"]
