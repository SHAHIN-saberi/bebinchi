# syntax=docker/dockerfile:1.7
#
# One image, one container, three child processes (§16.3, C-386/C-462).
# Build context is the repository root (C-184).
#
#   docker compose -f infra/compose/compose.yaml build
#
# Stage order is deliberate: the frontend and the LightFM wheel are built in
# throwaway stages and only their artefacts reach the runtime image, so the
# final image carries no Node, no compiler, and no pip cache.

# --------------------------------------------------------------------------
# 1. Frontend bundle (C-128, C-131)
# --------------------------------------------------------------------------
FROM node:26.13.0-bookworm AS web
WORKDIR /app/apps/web

# `npm ci` needs both files and refuses to run without the lock (C-131).
COPY apps/web/package.json apps/web/package-lock.json ./
RUN npm ci --no-audit --no-fund

COPY apps/web/ ./
RUN npm run build

# --------------------------------------------------------------------------
# 2. LightFM wheel from the pinned upstream commit (C-130, C-180–C-183)
# --------------------------------------------------------------------------
FROM python:3.12.16-bookworm AS pybuild

# build-essential is a C-181 authorisation and exists only in this stage.
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /build
COPY infra/compose/requirements-build.txt ./
RUN pip install --no-cache-dir -r requirements-build.txt

# C-182: fetch the 1.17 release archive pinned to its commit with **Python's
# standard library** — no `git`, no `curl`, and no new package for the fetch.
# C-183: HTTPS with normal TLS validation; the commit pin is the integrity
# anchor, so no separate checksum file is added.
ARG LIGHTFM_COMMIT=688feded0717f289933b95a0134bad6fbe547331
RUN python - <<PY
import tarfile, urllib.request

commit = "${LIGHTFM_COMMIT}"
url = f"https://github.com/lyst/lightfm/archive/{commit}.tar.gz"
with urllib.request.urlopen(url, timeout=120) as response:   # TLS verified
    payload = response.read()
with open("/build/lightfm.tar.gz", "wb") as handle:
    handle.write(payload)
with tarfile.open("/build/lightfm.tar.gz") as archive:
    archive.extractall("/build/src", filter="data")
print(f"fetched {len(payload)} bytes for commit {commit}")
PY

WORKDIR /build/src
# Upstream is Cythonised before the wheel is built; the source is not modified,
# which is what C-130 requires (no fork, patch, or replacement).
RUN ROOT=$(ls -d /build/src/lightfm-*) \
 && cd "$ROOT" \
 && python setup.py cythonize \
 && LIGHTFM_NO_CFLAGS=1 python setup.py bdist_wheel \
 && mkdir -p /build/wheel \
 && cp dist/*.whl /build/wheel/

# --------------------------------------------------------------------------
# 3. Neo4j distribution source (C-088)
# --------------------------------------------------------------------------
FROM neo4j:5.26.32-community AS neo4j-src

# --------------------------------------------------------------------------
# 4. Runtime image
# --------------------------------------------------------------------------
FROM python:3.12.16-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    BBCHI_DATA_ROOT=/var/lib/bbchi \
    BBCHI_WHITENOISE=1 \
    JAVA_HOME=/usr/lib/jvm/java-17-openjdk-amd64 \
    NEO4J_HOME=/opt/neo4j

# Java 17 is what Neo4j 5.26 needs and Debian Bookworm ships it (C-463), so no
# external JDK download is involved. The Neo4j tree itself comes from the
# official image below, keeping the exact 5.26.32 distribution C-088 pinned.
RUN apt-get update \
 && apt-get install -y --no-install-recommends openjdk-17-jre-headless \
 && rm -rf /var/lib/apt/lists/* \
 && groupadd --gid 10001 bbchi \
 && useradd --uid 10001 --gid 10001 --create-home --home-dir /var/lib/bbchi bbchi

# Neo4j at an immutable path; only its data and log directories are writable.
COPY --from=neo4j-src /var/lib/neo4j /opt/neo4j

# Neo4j binds loopback only and its HTTP connectors are off (§16.3).
RUN mkdir -p /var/lib/bbchi/neo4j/data /var/lib/bbchi/neo4j/logs \
             /var/lib/bbchi/db /var/lib/bbchi/profile-photos /var/lib/bbchi/archives \
 && printf '%s\n' \
      'server.default_listen_address=127.0.0.1' \
      'server.bolt.enabled=true' \
      'server.http.enabled=false' \
      'server.https.enabled=false' \
      'server.memory.heap.initial_size=512m' \
      'server.memory.heap.max_size=512m' \
      'server.memory.pagecache.size=512m' \
      'server.memory.transaction.max=256m' \
      'dbms.logs.http.enabled=false' \
      'dbms.security.auth_enabled=true' \
      'server.directories.data=/var/lib/bbchi/neo4j/data' \
      'server.directories.logs=/var/lib/bbchi/neo4j/logs' \
      >> /opt/neo4j/conf/neo4j.conf \
 && chown -R bbchi:bbchi /var/lib/bbchi

WORKDIR /app

COPY infra/compose/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --from=pybuild /build/wheel/*.whl /tmp/wheels/
RUN pip install --no-cache-dir /tmp/wheels/*.whl && rm -rf /tmp/wheels

COPY apps/api ./apps/api
COPY --from=web /app/apps/web/dist ./apps/web/dist

# Collect static while the settings can see the built bundle (C-094).
RUN BBCHI_SECRET_KEY=build-only-not-a-secret \
    BBCHI_NEO4J_PASSWORD=build-only-not-a-secret \
    python apps/api/manage.py collectstatic --noinput

COPY infra/runtime ./infra/runtime
COPY scripts ./scripts
COPY VERSION ./VERSION

RUN chmod +x infra/runtime/supervisor.py infra/runtime/healthcheck.py \
 && chown -R bbchi:bbchi /var/lib/bbchi /app

# Only the application port is published (§16.3). Bolt stays on loopback.
EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=60s --retries=5 \
  CMD ["python", "infra/runtime/healthcheck.py"]

# The supervisor starts as root only long enough to repair volume ownership,
# then drops privileges per child; Django never runs as root (§16.3).
ENTRYPOINT ["python", "infra/runtime/supervisor.py"]
