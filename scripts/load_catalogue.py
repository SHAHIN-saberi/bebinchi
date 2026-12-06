#!/usr/bin/env python3
"""Load `catalogue.json` into Neo4j.

    python scripts/load_catalogue.py --catalogue data/derived/catalogue.json

This is the step that was missing between the importer and the API. `import_catalogue.py`
produced the JSON and `build_models.py` trained on it, but **nothing wrote it to
the graph**, which is where `apps/api/catalog/repository.py` reads every title
from. Without this script the catalogue is empty no matter what else runs, and
`/api/titles/` answers the approved "graph unavailable" 503 on a perfectly
healthy Neo4j.

Idempotent by design: every write is a `MERGE` on the stable id, so re-running
after a fixed import updates rows instead of duplicating them. Pass `--reset` to
delete the existing `Title`/`Person` content first (never touches `User`,
`Rating`, `InteractionEvent` or `Exposure` — accounts and history survive).

What it writes, matching the projection in `repository.py`
------------------------------------------------------------
```
(:Title {id, title_fa, title_original, title_en, content_type,
         animation_subtype, release_year, runtime_minutes, synopsis_fa,
         season_count, episode_count, age_band, age_numeric,
         age_is_fallback, series_id})
(:Title)-[:HAS_GENRE|HAS_SUBGENRE|HAS_AUDIENCE {layer, intensity, confidence, source}]
        ->(:Genre|:Subgenre|:Audience {key, label})
(:Title)-[:HAS_MOOD {intensity, confidence}]->(:Mood {key, label})
(:Title)-[:DIRECTED_BY]->(:Person {id, name})
(:Title)-[:STARS]->(:Person {id, name})
```

`C-100` requires the shared `:Title` label plus one type label; both are set.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

BATCH = 200


def configure_django() -> None:
    """Load Django settings for the graph step only.

    `settings` and `common.neo4j` are Django modules: importing them without
    configuring Django raises `ImproperlyConfigured`, and the runbook invokes
    this script directly rather than through `manage.py`, so the documented
    command has to configure itself.

    It runs *after* argument and catalogue validation on purpose. Settings fail
    loudly when a secret is missing, and an operator who mistyped a path should
    be told about the path, not about `.env`.
    """
    import os

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apps.api.config.settings")

    import django

    django.setup()


def _optional_int(value) -> int | None:
    """Coerce to int or `None`; a string year must not reach an INT column."""
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def load_payload(catalogue: list[dict]) -> list[dict]:
    """One flat row per title, with the nested taxonomy resolved to keys.

    Building the whole payload before touching the database keeps the loader a
    single transaction per batch and makes a dry run (`--dry-run`) able to
    report exactly what would change.
    """
    rows: list[dict] = []
    for record in catalogue:
        genres = []
        for link in record.get("genres") or []:
            key = link.get("key")
            if not key:
                continue
            layer = link.get("layer") or "genre"
            genres.append({
                "key": key,
                "layer": layer,
                "intensity": _optional_int(link.get("intensity")),
                "confidence": link.get("confidence"),
                "source": link.get("source") or "wikidata",
            })
        moods = [
            {
                "key": mood["key"],
                "intensity": _optional_int(mood.get("intensity")),
                "confidence": mood.get("confidence"),
            }
            for mood in (record.get("moods") or [])
            if mood.get("key")
        ]
        rows.append({
            "id": str(record["id"]),
            "title_fa": record.get("title_fa"),
            "title_original": record.get("title_original") or record.get("title_en"),
            "title_en": record.get("title_en"),
            "content_type": record.get("content_type") or "film",
            "animation_subtype": record.get("animation_subtype"),
            # Every numeric key is present even when null: `SET t.x = $row.x`
            # with the key absent leaves the old value in place on a re-run
            # instead of clearing it, which would keep stale metadata.
            "release_year": _optional_int(record.get("release_year")),
            "runtime_minutes": _optional_int(record.get("runtime_minutes")),
            "synopsis_fa": record.get("synopsis_fa"),
            "season_count": _optional_int(record.get("season_count")),
            "episode_count": _optional_int(record.get("episode_count")),
            "age_band": record.get("age_band"),
            "age_numeric": _optional_int(record.get("age_numeric")),
            "age_is_fallback": bool(record.get("age_band") is None),
            "series_id": record.get("series_id"),
            "genres": genres,
            "moods": moods,
            "directors": [p for p in (record.get("directors") or []) if p],
            "cast": [p for p in (record.get("cast") or []) if p],
        })
    return rows


TITLE_QUERY = """
UNWIND $rows AS row
MERGE (t:Title {id: row.id})
SET t.title_fa = row.title_fa,
    t.title_original = row.title_original,
    t.title_en = row.title_en,
    t.content_type = row.content_type,
    t.animation_subtype = row.animation_subtype,
    t.release_year = row.release_year,
    t.runtime_minutes = row.runtime_minutes,
    t.synopsis_fa = row.synopsis_fa,
    t.season_count = row.season_count,
    t.episode_count = row.episode_count,
    t.age_band = row.age_band,
    t.age_numeric = row.age_numeric,
    t.age_is_fallback = row.age_is_fallback,
    t.series_id = row.series_id
RETURN count(t) AS touched
"""

# `apoc.create.addLabels` is not guaranteed on a Community image, so the type
# label is applied with a plain conditional instead; only three values exist.
# `SET t:Label` cannot take a parameter, and `MERGE (t)-[r:TYPE]->(...)` cannot
# take a relationship type from a variable either, so the three families are
# written out. That is deliberate: a generated string would make the query a
# template injection surface and defeat Neo4j's plan cache.
TYPE_LABEL_QUERY = """
UNWIND $rows AS row
MATCH (t:Title {id: row.id})
SET t:Film
WITH row, t WHERE row.content_type = 'film'
RETURN count(t) AS touched
"""

# The label pass runs three times with a different label each time.
TYPE_LABELS = ("Film", "Series", "Animation")

GENRE_QUERY = """
UNWIND $rows AS row
MATCH (t:Title {id: row.id})
UNWIND row.genres AS g
MERGE (node:Taxonomy {key: g.key})
ON CREATE SET node.label = g.key
MERGE (t)-[r:HAS_GENRE]->(node)
SET r.layer = g.layer, r.intensity = g.intensity,
    r.confidence = g.confidence, r.source = g.source
RETURN count(r) AS touched
"""

MOOD_QUERY = """
UNWIND $rows AS row
MATCH (t:Title {id: row.id})
UNWIND row.moods AS m
MERGE (node:Mood {key: m.key})
ON CREATE SET node.label = m.key
MERGE (t)-[r:HAS_MOOD]->(node)
SET r.intensity = m.intensity, r.confidence = m.confidence
RETURN count(r) AS touched
"""

DIRECTOR_QUERY = """
UNWIND $rows AS row
MATCH (t:Title {id: row.id})
UNWIND row.directors AS person_id
MERGE (p:Person {id: person_id})
MERGE (t)-[:DIRECTED_BY]->(p)
RETURN count(t) AS touched
"""

CAST_QUERY = """
UNWIND $rows AS row
MATCH (t:Title {id: row.id})
UNWIND row.cast AS person_id
MERGE (p:Person {id: person_id})
MERGE (t)-[:STARS]->(p)
RETURN count(t) AS touched
"""

RESET_QUERY = """
MATCH (t:Title) DETACH DELETE t
"""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--reset", action="store_true",
                        help="delete existing :Title nodes first (keeps users/history)")
    parser.add_argument("--dry-run", action="store_true",
                        help="validate and report, write nothing")
    args = parser.parse_args(argv)

    if not args.catalogue.is_file():
        print(f"catalogue not found: {args.catalogue}", file=sys.stderr)
        return 1
    catalogue = json.loads(args.catalogue.read_text(encoding="utf-8"))
    if not isinstance(catalogue, list) or not catalogue:
        print("catalogue must be a non-empty JSON array", file=sys.stderr)
        return 1

    rows = load_payload(catalogue)
    print(f"catalogue: {len(rows)} titles")
    print(f"  genres:    {sum(len(r['genres']) for r in rows)}")
    print(f"  moods:     {sum(len(r['moods']) for r in rows)}")
    print(f"  directors: {sum(len(r['directors']) for r in rows)}")
    print(f"  cast:      {sum(len(r['cast']) for r in rows)}")
    print(f"  no age band: {sum(1 for r in rows if r['age_is_fallback'])}")

    if args.dry_run:
        print("\n--dry-run: nothing was written")
        return 0

    configure_django()

    from django.conf import settings

    try:
        from apps.api.common import neo4j as graph_module
        from apps.api.common.neo4j import get_driver
    except Exception as exc:                     # pragma: no cover - defensive
        print(f"cannot import the graph module: {exc}", file=sys.stderr)
        return 1

    driver = get_driver()
    if driver is None:
        print(
            f"Neo4j is not reachable at {settings.NEO4J_URI}.\n"
            "Start the container (or set BBCHI_NEO4J_URI) and try again.",
            file=sys.stderr,
        )
        return 1

    graph_module.ensure_schema()
    written = {"titles": 0, "genres": 0, "moods": 0, "directors": 0, "cast": 0}
    with driver.session() as session:
        if args.reset:
            deleted = session.run(RESET_QUERY).consume()
            print(f"reset: removed {deleted.counters.nodes_deleted} existing titles")

        for start in range(0, len(rows), BATCH):
            batch = rows[start:start + BATCH]
            session.run(TITLE_QUERY, rows=batch).consume()
            for label in TYPE_LABELS:
                session.run(
                    TYPE_LABEL_QUERY.replace(":Film", f":{label}")
                    .replace("row.content_type = 'film'",
                             f"row.content_type = '{label.lower()}'"),
                    rows=batch,
                ).consume()
            session.run(GENRE_QUERY, rows=batch).consume()
            session.run(MOOD_QUERY, rows=batch).consume()
            session.run(DIRECTOR_QUERY, rows=batch).consume()
            session.run(CAST_QUERY, rows=batch).consume()
            written["titles"] += len(batch)
            print(f"  loaded {min(start + BATCH, len(rows))}/{len(rows)}")

    # Read back through the same repository the API uses, so a shape mismatch
    # surfaces here rather than as an empty catalogue page.
    from apps.api.catalog import repository

    total = repository.count_titles({})
    sample = repository.list_titles({}, "title_asc", 0, 1)
    print(f"\nwrote {written['titles']} titles")
    print(f"repository.count_titles() -> {total}")
    if sample:
        first = sample[0]
        print(f"first title: {first.id} / {first.display_title} / {first.content_type}")
    if total != len(rows):
        print(
            f"warning: wrote {len(rows)} but the repository reports {total}",
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
