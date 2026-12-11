# ببین‌چی — BebinChi

A Persian-language recommender for films, series and animation. LightFM proposes candidates; a customized heterogeneous LightGCN reranks them; Neo4j holds the content graph, SQLite holds accounts, consent, sessions and comments. V1 runs locally with Docker Compose.

## Documents

| File | What it is |
|---|---|
| `PROJECT_SPEC.md` | Canonical specification. **§16 is the complete V1 design** (C-457–C-511); §14 is the historical question register, every entry annotated with its resolution. |
| `AGENTS.md` | Agent/implementation guard rails. §9 is the post-closure guard. |
| `PROJECT_REVIEW_FINDINGS.md` | The 2026-10-13 review, with a resolution table at the top and a Resolution line per finding. |
| `GENRE_V1_TAXONOMY.md` | Approved 18 broad genres + subgenre bank. |
| `GENRE_TAXONOMY_SURVEY.md` | Historical research notes only — not normative. |
| `AGE_RATING_CROSSWALK_PROPOSAL.md` | Age mapping table and the per-title fallback rule. |
| `طرح_نهایی_V1_فارسی_برای_تأیید.md` | Plain Persian summary for the user's approval — **the gate to start coding**. |
| `docs/runbook.md` | First run, everyday commands, environment table, roles, the three recommender states, backup/restore, training, test commands, known limits. |
| `docs/` (planned) | data dictionary, architecture, evaluation results, thesis source. |
| `google_drive/` | The supplied source material: proposal PDF/DOCX, university template, dataset and workspace bundles. |

## Status

Design closed on 2026-12-02: 0 V1-blocking OPENs, 3 deferred post-V1 (branding, production persistence, hosting).

| Layer | State |
|---|---|
| Backend (Django + DRF) | implemented; 173 tests green with LightFM installed, 171 + 1 skip without it |
| Frontend (React 19 + Vite + Tailwind 4) | implemented, RTL, self-hosted Vazirmatn; 54 unit + 18 component tests green |
| Deploy (one image, PID-1 supervisor, Compose) | written; the Neo4j password bootstrap, static-file pipeline and `.dockerignore` were corrected and the static pipeline was verified end-to-end against WhiteNoise. The image itself is **not yet built** — the authoring environment has no Docker daemon, so the Dockerfile is unexecuted |
| Model pipeline | importer, MovieLens converter, stage-1 trainer and stage-2 head all written and **verified end-to-end** with a real fitted LightFM model; `models/` is not committed, so a clone still answers the approved 503 until you run section 7 |
| E2E (Playwright, `tests/run-e2e.mjs`) | not written |

## What V1 will be

- One container: Django + DRF serving the built React app, plus Neo4j Community, supervised by a small standard-library PID-1 script.
- Catalogue: 1,784 Wikidata works with mapped media type, genres, moods, and age bands; MovieLens 25M and anime ratings used as training data only.
- Two-stage recommender, full-catalogue offline evaluation with bootstrap confidence intervals, ten-item infinite-scroll batches over an immutable snapshot.
- Accounts with consent-gated personalisation, ratings, behavioural events, comments and moderation, profile photos, and a manual archive/restore.

## Run

```bash
./scripts/dev_up.sh          # Linux, macOS, WSL
```

```bat
scripts\dev_up.bat            :: Windows, in cmd or PowerShell
```

Either wizard creates `.env` with fresh secrets (never printed), builds and
starts the single container, polls `/health/ready` for up to 180 s, offers to
create the first administrator with the password read from a non-echoing
prompt and passed through stdin, and then offers the data menu: collect the
Wikidata seed, import it, load it into the graph, train, or all of them.

`docs/runbook.md` covers the first-run failure modes, everyday commands,
backup/restore and training.

The wizard's first data option downloads the MovieLens ratings itself, in two
sizes: `ml-latest-small` (~1 MB, proves the whole pipeline in seconds) and
`ml-25m` (~250 MB, what the specification's numbers assume). The download runs
on the host, resumes a dropped connection instead of restarting, and skips
anything already unpacked. No manual trip to grouplens.org is needed.

**Windows notes.** Docker Desktop is required and must be running; the wizard
checks that before doing anything, because a stopped Docker Desktop turns every
later command into a one-minute timeout. `curl.exe` ships with Windows 10 1803
and later and is used for the readiness poll. The repository is Docker-first on
Windows too: the scripts run *inside* the container, so no local Python, bash,
or LightFM build is needed.

Line endings are pinned in `.gitattributes`. A `.bat` checked out with LF
breaks `goto` in a way that looks like a corrupted file, and a `.sh` checked
out with CRLF fails with `bad interpreter: /bin/bash^M`.

## Tests

```bash
# backend/API + supervisor + scripts + ML path: 285 (+1 skipped without LightFM)
BBCHI_ALLOW_INSECURE_DEV=1 python -m pytest tests -q

# frontend: 54 unit + 18 component tests
./tests/web/run.sh

# type-check and build
cd apps/web && npm run typecheck && npm run build
```

`BBCHI_ALLOW_INSECURE_DEV=1` is needed only outside the container, where the
settings refuse to start with a development secret or an insecure cookie.

## Source terms

MovieLens data is research-only, acknowledged, never redistributed raw. Wikidata structured data is CC0. TVmaze requires attribution and ShareAlike; its `Anime` genre label is provenance only. OMDb is optional, key-gated, and never bulk-archived. The project name is a working name only (OPEN-001).
