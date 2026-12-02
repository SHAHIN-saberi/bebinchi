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
| `docs/` (planned) | data dictionary, architecture, evaluation results, runbook, thesis source. |
| `google_drive/` | The supplied source material: proposal PDF/DOCX, university template, dataset and workspace bundles. |

## Status

Design closed on 2026-12-02: 0 V1-blocking OPENs, 3 deferred post-V1 (branding, production persistence, hosting). No application code exists yet — by design, coding starts only after the user approves the Persian summary file.

## What V1 will be

- One container: Django + DRF serving the built React app, plus Neo4j Community, supervised by a small standard-library PID-1 script.
- Catalogue: 1,784 Wikidata works with mapped media type, genres, moods, and age bands; MovieLens 25M and anime ratings used as training data only.
- Two-stage recommender, full-catalogue offline evaluation with bootstrap confidence intervals, ten-item infinite-scroll batches over an immutable snapshot.
- Accounts with consent-gated personalisation, ratings, behavioural events, comments and moderation, profile photos, and a manual archive/restore.

## Run (once implemented)

```bash
cp .env.example .env      # fill BBCHI_SECRET_KEY and BBCHI_NEO4J_PASSWORD
docker compose -f infra/compose/compose.yaml up --build
# → http://localhost:8000  (APP_PORT overrides)
```

Tests: `python apps/api/manage.py test tests/api/`, `node --import=tsx --test "tests/web/**/*.test.ts?(x)"`, `node tests/run-e2e.mjs`.

## Source terms

MovieLens data is research-only, acknowledged, never redistributed raw. Wikidata structured data is CC0. TVmaze requires attribution and ShareAlike; its `Anime` genre label is provenance only. OMDb is optional, key-gated, and never bulk-archived. The project name is a working name only (OPEN-001).
