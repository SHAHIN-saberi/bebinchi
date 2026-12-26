#!/usr/bin/env python3
"""Load canonical catalogue JSON into the Neo4j graph.

    python scripts/load_catalogue.py --catalogue data/derived/catalogue.json

The importer and loader share one identity contract: ``id`` is a canonical
UUID, source identifiers are ``ExternalAlias`` nodes, and credits use
``DIRECTED``, ``ACTED_IN`` and ``VOICE_ACTED_IN``.  The queries intentionally
use the same labels and relationship names as ``catalog.repository``.

The loader is idempotent.  ``--reset`` removes content titles; it never
intentionally deletes account nodes.  A dry run performs no Django or Neo4j
initialisation and writes nothing.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

BATCH = 200
TYPE_LABELS = ("Film", "Series", "Animation")


def configure_django() -> None:
    """Configure Django only after arguments and the input file are valid."""
    import os

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "apps.api.config.settings")
    import django

    django.setup()


def _optional_int(value) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _clean_person(value) -> str | None:
    if value is None or value == "":
        return None
    return str(value)


def _credits(record: dict) -> list[dict]:
    """Return role-specific credits without losing actor/voice distinctions."""
    names = {
        str(alias.get("id")): alias
        for alias in (record.get("person_aliases") or [])
        if alias.get("id")
    }
    role_values = {
        "director": record.get("director_ids"),
        "actor": record.get("actor_ids"),
        "voice_actor": record.get("voice_actor_ids"),
    }
    # Legacy fixtures have only directors/cast.  New importer records always
    # have the three canonical fields, including empty lists.
    if role_values["director"] is None:
        role_values["director"] = record.get("directors") or []
    if role_values["actor"] is None:
        role_values["actor"] = record.get("cast") or []
    if role_values["voice_actor"] is None:
        role_values["voice_actor"] = record.get("voice_actors") or []

    credits: list[dict] = []
    for role, values in role_values.items():
        for index, value in enumerate(values or []):
            person_id = _clean_person(value)
            if person_id is None:
                continue
            alias = names.get(person_id, {})
            credits.append({
                "person_id": person_id,
                "role": role,
                "billing_order": index if role in ("actor", "voice_actor") else None,
                "name_en": (alias.get("name_en") or "").strip() or None,
                "name_fa": (alias.get("name_fa") or "").strip() or None,
                "source": alias.get("source") or "wikidata",
                "confidence": "verified",
            })
    return credits


def _aliases(record: dict) -> list[dict]:
    """Materialize every supported external identifier exactly once.

    Imported records normally already have ``aliases``, but reviewed and
    hand-authored catalogues may instead contain scalar ``<source>_id`` or
    plural ``<source>_ids`` fields.  The loader must not silently drop those
    identifiers when it creates ``ExternalAlias`` nodes.
    """
    aliases: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(source, source_id, match_method: str) -> None:
        if not source or source_id is None or not str(source_id):
            return
        key = (str(source), str(source_id))
        if key in seen:
            return
        seen.add(key)
        aliases.append({
            "source": key[0],
            "source_id": key[1],
            "match_method": match_method,
        })

    for alias in record.get("aliases") or []:
        source = alias.get("source")
        source_id = alias.get("source_id")
        default_method = "exact_id" if source == "wikidata" else "reviewed"
        add(source, source_id, alias.get("match_method") or default_method)

    # The legacy source_id is a Wikidata QID, not a reason to discard other
    # aliases when both representations occur in the same record.
    if record.get("source_id"):
        add("wikidata", record["source_id"], "exact_id")

    for source in ("imdb", "tmdb", "movielens", "myanimelist", "anilist", "tvmaze"):
        scalar = record.get(f"{source}_id")
        if scalar not in (None, ""):
            add(source, scalar, "reviewed")
        plural = record.get(f"{source}_ids")
        if isinstance(plural, (list, tuple, set)):
            values = sorted((str(value) for value in plural if value not in (None, "")))
        elif plural not in (None, ""):
            values = [str(plural)]
        else:
            values = []
        for value in values:
            add(source, value, "exact_id")
    return aliases


def load_payload(catalogue: list[dict]) -> list[dict]:
    """Flatten records while preserving canonical IDs and all graph roles."""
    rows: list[dict] = []
    for record in catalogue:
        genres = []
        for link in record.get("genres") or []:
            key = link.get("key")
            if not key:
                continue
            layer = link.get("layer") or "genre"
            if layer not in ("genre", "subgenre", "audience"):
                layer = "genre"
            genres.append({
                "key": str(key),
                "layer": layer,
                "intensity": _optional_int(link.get("intensity")),
                "confidence": link.get("confidence"),
                "source": link.get("source") or "wikidata",
                "method": link.get("method") or "source_label",
                "source_label": link.get("source_label"),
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
        credits = _credits(record)
        people: list[dict] = []
        seen_people: set[str] = set()
        for alias in record.get("person_aliases") or []:
            person_id = _clean_person(alias.get("id"))
            if person_id is None or person_id in seen_people:
                continue
            seen_people.add(person_id)
            people.append({
                "id": person_id,
                "name_en": (alias.get("name_en") or "").strip() or None,
                "name_fa": (alias.get("name_fa") or "").strip() or None,
                "source_primary": "wikidata",
                "aliases": [{
                    "source": alias.get("source") or "wikidata",
                    "source_id": str(alias.get("source_id") or ""),
                    "match_method": alias.get("match_method") or "exact_id",
                }] if alias.get("source_id") else [],
            })
        # Credits can refer to a person omitted from person_aliases in an old
        # fixture; create a minimal person row rather than dropping the credit.
        known_people = {person["id"] for person in people}
        for credit in credits:
            if credit["person_id"] not in known_people:
                people.append({
                    "id": credit["person_id"], "name_en": credit.get("name_en"),
                    "name_fa": credit.get("name_fa"), "source_primary": "wikidata",
                    "aliases": [],
                })
                known_people.add(credit["person_id"])

        series_refs = []
        for ref in record.get("series_refs") or []:
            if ref.get("id"):
                series_refs.append({
                    "id": str(ref["id"]),
                    "source_id": ref.get("source_id"),
                    "title_en": ref.get("title_en"),
                })
        if not series_refs and record.get("series_id"):
            series_refs.append({
                "id": str(record["series_id"]),
                "source_id": record.get("series_source_id"),
                "title_en": record.get("series_title_en"),
            })

        age_band = record.get("age_band")
        rows.append({
            "id": str(record["id"]),
            "title_fa": record.get("title_fa"),
            "title_original": record.get("title_original") or record.get("title_en") or str(record["id"]),
            "title_en": record.get("title_en"),
            "content_type": record.get("content_type") or "film",
            "animation_subtype": record.get("animation_subtype"),
            "release_year": _optional_int(record.get("release_year")),
            "release_date": record.get("release_date"),
            "release_date_precision": record.get("release_date_precision"),
            "runtime_minutes": _optional_int(record.get("runtime_minutes")),
            "synopsis_fa": record.get("synopsis_fa"),
            "synopsis_en": record.get("synopsis_en"),
            "season_count": _optional_int(record.get("season_count")),
            "episode_count": _optional_int(record.get("episode_count")),
            # Null remains null in the graph; the API applies the visible 12+
            # fallback and warning from this flag.
            "age_band": age_band,
            "age_numeric": _optional_int(record.get("age_numeric")),
            "age_is_fallback": bool(record.get("age_is_fallback", age_band is None)),
            "series_id": record.get("series_id"),
            "source_primary": record.get("source_primary") or "wikidata",
            "source_version": record.get("source_version"),
            "genres": genres,
            "moods": moods,
            "credits": credits,
            "people": people,
            "aliases": _aliases(record),
            "series_refs": series_refs,
            # Flat lists remain useful to dry-run operators and old fixtures.
            "directors": [c["person_id"] for c in credits if c["role"] == "director"],
            "cast": [c["person_id"] for c in credits if c["role"] in ("actor", "voice_actor")],
            "voice_actors": [c["person_id"] for c in credits if c["role"] == "voice_actor"],
            "languages": [str(v) for v in (record.get("languages") or []) if v],
            "countries": [str(v) for v in (record.get("countries") or []) if v],
        })
    return rows


TITLE_QUERY = """
UNWIND $rows AS row
MERGE (t:Title {id: row.id})
ON CREATE SET t.created_at_utc = $now
SET t.title_fa = row.title_fa,
    t.title_original = row.title_original,
    t.title_en = row.title_en,
    t.content_type = row.content_type,
    t.animation_subtype = row.animation_subtype,
    t.release_year = row.release_year,
    t.release_date = row.release_date,
    t.release_date_precision = row.release_date_precision,
    t.runtime_minutes = row.runtime_minutes,
    t.synopsis_fa = row.synopsis_fa,
    t.synopsis_en = row.synopsis_en,
    t.season_count = row.season_count,
    t.episode_count = row.episode_count,
    t.age_band = row.age_band,
    t.age_numeric = row.age_numeric,
    t.age_is_fallback = row.age_is_fallback,
    t.series_id = row.series_id,
    t.source_primary = row.source_primary,
    t.source_version = row.source_version,
    t.updated_at_utc = $now
RETURN count(t) AS touched
"""

CLEAR_TYPE_LABELS_QUERY = """
UNWIND $rows AS row
MATCH (t:Title {id: row.id})
REMOVE t:Film, t:Series, t:Animation
"""


def _type_label_query(label: str, content_type: str) -> str:
    # Both values are constants from TYPE_LABELS, never request input.
    return f"""
UNWIND $rows AS row
MATCH (t:Title {{id: row.id}})
WHERE row.content_type = '{content_type}'
SET t:{label}
RETURN count(t) AS touched
"""


TYPE_LABEL_QUERIES = {
    label: _type_label_query(label, label.lower()) for label in TYPE_LABELS
}
# Kept as a named constant for callers that inspect the film query directly.
TYPE_LABEL_QUERY = TYPE_LABEL_QUERIES["Film"]


def _taxonomy_query(layer: str, node_label: str, relationship: str) -> str:
    return f"""
UNWIND $rows AS row
MATCH (t:Title {{id: row.id}})
UNWIND row.genres AS g
WITH row, g WHERE g.layer = '{layer}'
MERGE (node:{node_label} {{key: g.key}})
ON CREATE SET node.label_en = g.key, node.label_fa = g.key
MERGE (t)-[r:{relationship}]->(node)
SET r.layer = g.layer, r.intensity = g.intensity,
    r.confidence = g.confidence, r.source = g.source, r.method = g.method
RETURN count(r) AS touched
"""


GENRE_QUERY = _taxonomy_query("genre", "Genre", "HAS_GENRE")
SUBGENRE_QUERY = _taxonomy_query("subgenre", "Subgenre", "HAS_SUBGENRE")
AUDIENCE_QUERY = _taxonomy_query("audience", "Audience", "HAS_AUDIENCE")

MOOD_QUERY = """
UNWIND $rows AS row
MATCH (t:Title {id: row.id})
UNWIND row.moods AS m
MERGE (node:Mood {key: m.key})
ON CREATE SET node.label_fa = m.key
MERGE (t)-[r:HAS_MOOD]->(node)
SET r.intensity = m.intensity, r.confidence = m.confidence,
    r.source = 'wikidata', r.method = 'source_label'
RETURN count(r) AS touched
"""


def _credit_query(relationship: str, role: str) -> str:
    return f"""
UNWIND $rows AS row
UNWIND row.credits AS credit
WITH row, credit WHERE credit.role = '{role}'
MATCH (t:Title {{id: row.id}})
MERGE (p:Person {{id: credit.person_id}})
ON CREATE SET p.name_en = credit.name_en, p.name_fa = credit.name_fa,
              p.source_primary = 'wikidata'
SET p.name_en = coalesce(credit.name_en, p.name_en),
    p.name_fa = coalesce(credit.name_fa, p.name_fa)
MERGE (t)-[r:{relationship}]->(p)
SET r.billing_order = credit.billing_order,
    r.source = credit.source, r.confidence = credit.confidence
RETURN count(r) AS touched
"""


DIRECTOR_QUERY = _credit_query("DIRECTED", "director")
CAST_QUERY = _credit_query("ACTED_IN", "actor")
VOICE_QUERY = _credit_query("VOICE_ACTED_IN", "voice_actor")

PERSON_QUERY = """
UNWIND $rows AS row
UNWIND row.people AS person
MERGE (p:Person {id: person.id})
SET p.name_en = coalesce(person.name_en, p.name_en),
    p.name_fa = coalesce(person.name_fa, p.name_fa),
    p.source_primary = coalesce(person.source_primary, p.source_primary)
RETURN count(p) AS touched
"""

ALIAS_QUERY = """
UNWIND $rows AS row
UNWIND row.aliases AS alias
MATCH (t:Title {id: row.id})
MERGE (a:ExternalAlias {source: alias.source, source_id: alias.source_id})
ON CREATE SET a.attached_at_utc = $now, a.match_method = alias.match_method
SET a.match_method = alias.match_method
MERGE (t)-[:HAS_ALIAS]->(a)
RETURN count(a) AS touched
"""

PERSON_ALIAS_QUERY = """
UNWIND $rows AS row
UNWIND row.people AS person
UNWIND person.aliases AS alias
WITH row, person, alias WHERE alias.source_id IS NOT NULL AND alias.source_id <> ''
MATCH (p:Person {id: person.id})
MERGE (a:ExternalAlias {source: alias.source, source_id: alias.source_id})
ON CREATE SET a.attached_at_utc = $now, a.match_method = alias.match_method
SET a.match_method = alias.match_method
MERGE (p)-[:HAS_ALIAS]->(a)
RETURN count(a) AS touched
"""

LANGUAGE_QUERY = """
UNWIND $rows AS row
UNWIND row.languages AS code
MATCH (t:Title {id: row.id})
MERGE (node:Language {key: code})
MERGE (t)-[:IN_LANGUAGE]->(node)
"""
COUNTRY_QUERY = """
UNWIND $rows AS row
UNWIND row.countries AS code
MATCH (t:Title {id: row.id})
MERGE (node:Country {key: code})
MERGE (t)-[:FROM_COUNTRY]->(node)
"""
SIMILAR_TO_QUERY = """
UNWIND $rows AS rel
MATCH (a:Title {id: rel.source}), (b:Title {id: rel.target})
MERGE (a)-[s:SIMILAR_TO]->(b)
SET s.score = rel.score
"""


def _build_similar_edges(rows: list[dict], top_k: int = 6) -> list[dict]:
    """Compute top-k symmetric content-similarity candidates per title."""
    from collections import defaultdict
    import math

    features: dict[str, dict[str, float]] = {}
    inverted: dict[str, list[str]] = defaultdict(list)
    norms: dict[str, float] = {}
    for row in rows:
        tid = row["id"]
        vec: dict[str, float] = {}
        vec[f"type:{row['content_type']}"] = 1.0
        for g in row.get("genres") or []:
            vec[f"g:{g['key']}"] = 2.0
        for m in row.get("moods") or []:
            vec[f"m:{m['key']}"] = 1.2
        for c in row.get("credits") or []:
            w = 2.5 if c.get("role") == "director" else 1.5
            vec[f"p:{c['person_id']}"] = w
        features[tid] = vec
        norms[tid] = math.sqrt(sum(v * v for v in vec.values())) or 1.0
        for feat in vec:
            if not feat.startswith("type:"):
                inverted[feat].append(tid)

    edges: list[dict] = []
    for tid, vec in features.items():
        scores: dict[str, float] = defaultdict(float)
        for feat, w in vec.items():
            if feat.startswith("type:"):
                continue
            postings = inverted.get(feat, [])
            if len(postings) > 600:
                continue
            for other in postings:
                if other != tid:
                    scores[other] += w * features[other].get(feat, 0.0)
        if not scores:
            continue
        scored = [
            (round(dot / (norms[tid] * norms[other]), 4), other)
            for other, dot in scores.items()
        ]
        scored.sort(key=lambda item: (-item[0], item[1]))
        for sim, other in scored[:top_k]:
            if sim > 0.05:
                edges.append({"source": tid, "target": other, "score": sim})
    return edges
SERIES_QUERY = """
UNWIND $rows AS row
UNWIND row.series_refs AS ref
WITH row, ref WHERE ref.id IS NOT NULL AND ref.id <> row.id
MATCH (t:Title {id: row.id})
MERGE (parent:Title {id: ref.id})
SET parent.content_type = 'series',
    parent.title_original = coalesce(parent.title_original, ref.title_en, ref.source_id, ref.id),
    parent.source_primary = coalesce(parent.source_primary, 'wikidata')
REMOVE parent:Film, parent:Animation
SET parent:Series
MERGE (t)-[:PART_OF_SERIES]->(parent)
RETURN count(t) AS touched
"""

# Remove relationships from the old, incompatible loader contract when an
# existing graph is upgraded.  They are never used by repository.py.
LEGACY_RELATIONSHIP_CLEANUP = """
UNWIND $rows AS row
MATCH (t:Title {id: row.id})-[old:DIRECTED_BY|STARS]->(:Person)
DELETE old
"""
RESET_QUERY = "MATCH (t:Title) DETACH DELETE t"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--reset", action="store_true",
                        help="delete existing :Title nodes first (keeps account nodes)")
    parser.add_argument("--dry-run", action="store_true",
                        help="validate and report, write nothing")
    args = parser.parse_args(argv)

    if not args.catalogue.is_file():
        print(f"catalogue not found: {args.catalogue}", file=sys.stderr)
        return 1
    try:
        catalogue = json.loads(args.catalogue.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"could not read catalogue: {exc}", file=sys.stderr)
        return 1
    if not isinstance(catalogue, list) or not catalogue:
        print("catalogue must be a non-empty JSON array", file=sys.stderr)
        return 1

    try:
        rows = load_payload(catalogue)
    except (KeyError, TypeError, ValueError) as exc:
        print(f"invalid catalogue record: {exc}", file=sys.stderr)
        return 1
    print(f"catalogue: {len(rows)} titles")
    print(f"  genres:    {sum(len(r['genres']) for r in rows)}")
    print(f"  moods:     {sum(len(r['moods']) for r in rows)}")
    print(f"  directors: {sum(len(r['directors']) for r in rows)}")
    print(f"  cast:      {sum(len(r['cast']) for r in rows)}")
    print(f"  voice:     {sum(len(r['voice_actors']) for r in rows)}")
    print(f"  no age band: {sum(1 for r in rows if r['age_is_fallback'])}")
    if args.dry_run:
        print("\n--dry-run: nothing was written")
        return 0

    configure_django()
    from django.conf import settings
    from apps.api.common import neo4j as graph_module

    driver = graph_module.get_driver()
    if driver is None:
        print(f"Neo4j is not reachable at {settings.NEO4J_URI}.\n"
              "Start the container (or set BBCHI_NEO4J_URI) and try again.", file=sys.stderr)
        return 1
    if graph_module.ensure_schema() is False:
        print("could not initialise/verify the Neo4j schema", file=sys.stderr)
        return 1

    now = datetime.now(timezone.utc).isoformat()
    written = 0
    with driver.session() as session:
        if args.reset:
            session.run(RESET_QUERY).consume()
        for start in range(0, len(rows), BATCH):
            batch = rows[start:start + BATCH]
            session.run(TITLE_QUERY, rows=batch, now=now).consume()
            session.run(CLEAR_TYPE_LABELS_QUERY, rows=batch).consume()
            for query in TYPE_LABEL_QUERIES.values():
                session.run(query, rows=batch).consume()
            for query in (GENRE_QUERY, SUBGENRE_QUERY, AUDIENCE_QUERY, MOOD_QUERY,
                          PERSON_QUERY, DIRECTOR_QUERY, CAST_QUERY, VOICE_QUERY,
                          ALIAS_QUERY, PERSON_ALIAS_QUERY, LANGUAGE_QUERY,
                          COUNTRY_QUERY, SERIES_QUERY, LEGACY_RELATIONSHIP_CLEANUP):
                session.run(query, rows=batch, now=now).consume()
            written += len(batch)
            print(f"  loaded {min(start + BATCH, len(rows))}/{len(rows)}")
        similar_rows = _build_similar_edges(rows)
        if similar_rows:
            session.run("MATCH ()-[s:SIMILAR_TO]->() DELETE s").consume()
            for start in range(0, len(similar_rows), BATCH * 4):
                session.run(SIMILAR_TO_QUERY, rows=similar_rows[start : start + BATCH * 4]).consume()
            print(f"  loaded {len(similar_rows)} SIMILAR_TO edges")

    # Read back through the same repository the API uses.  Check the imported
    # IDs rather than total graph count: a missing series parent may be a
    # legitimate additional placeholder Title.
    from apps.api.catalog import repository
    loaded = repository.titles_by_ids([row["id"] for row in rows])
    missing = [row["id"] for row in rows if row["id"] not in loaded]
    total = repository.count_titles({})
    print(f"\nwrote {written} titles")
    print(f"repository.count_titles() -> {total}")
    if loaded:
        first = loaded[rows[0]["id"]] if rows[0]["id"] in loaded else next(iter(loaded.values()))
        print(f"first title: {first.id} / {first.display_title} / {first.content_type}")
    if missing:
        print(f"warning: {len(missing)} imported titles were not readable", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
