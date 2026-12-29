"""Cypher queries for the catalog (§16.5, §16.10).

All access goes through `common.neo4j.get_driver()`. Read queries return flat
dicts; `models.record_from_node` turns them into `TitleRecord`s. Filtering and
sorting happen in Cypher so the 20-per-page envelope is computed by the
database, not by slicing a full in-memory list, and `page beyond range`
becomes an empty result rather than an error.

The approved list fields of §16.10 are exactly what the projection below
returns. Nothing here invents a property that §16.5 does not define.
"""

from __future__ import annotations

import logging
from typing import Any

from apps.api.common import neo4j

from .models import TitleRecord, record_from_node

logger = logging.getLogger("bbchi")

BASE_PROJECTION = """
    t.id AS id,
    t.title_fa AS title_fa,
    t.title_original AS title_original,
    t.title_en AS title_en,
    t.content_type AS content_type,
    t.animation_subtype AS animation_subtype,
    t.release_year AS release_year,
    t.runtime_minutes AS runtime_minutes,
    t.synopsis_fa AS synopsis_fa,
    t.synopsis_en AS synopsis_en,
    t.season_count AS season_count,
    t.episode_count AS episode_count,
    t.age_band AS age_band,
    t.age_numeric AS age_numeric,
    t.age_is_fallback AS age_is_fallback
"""

SORT_EXPRESSIONS = {
    "title": "coalesce(t.title_fa, t.title_original)",
    "year_desc": "t.release_year DESC",
    "year_asc": "t.release_year ASC",
    "added_desc": "t.created_at_utc DESC",
}

#: Approved sort chain (§16.10, C-149-C-159): the tie-break is always the id,
#: so the same page can never reorder between two identical requests.
DEFAULT_SORT = "title"

#: Relationship direction varies by relation type; the detail query reads
#: outgoing `PART_OF_SERIES`/`SPIN_OFF_OF` and symmetric `ADAPTATION_OF`.


class GraphUnavailable(RuntimeError):
    """Raised when Neo4j cannot answer; the view turns it into a 503."""


def _session():
    driver = neo4j.get_driver()
    if driver is None:
        raise GraphUnavailable("neo4j driver unavailable")
    return driver.session()


def _run(query: str, **params) -> list[dict[str, Any]]:
    try:
        with _session() as session:
            return [record.data() for record in session.run(query, **params)]
    except GraphUnavailable:
        raise
    except Exception as exc:                    # pragma: no cover - driver errors
        logger.exception("catalog_query_failed")
        raise GraphUnavailable(str(exc)) from exc


def _build_filters(filters: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Compose the WHERE clause from allow-listed filter keys.

    An unknown filter value is ignored rather than rejected (§16.10), so the
    only way to get a 400 here is a malformed `page`/`page_size`, which is
    validated in the view before this function runs.
    """
    clauses: list[str] = []
    params: dict[str, Any] = {}

    search = (filters.get("q") or "").strip()
    if search:
        clauses.append(
            "(toLower(coalesce(t.title_fa, '')) CONTAINS toLower($q) "
            "OR toLower(coalesce(t.title_en, '')) CONTAINS toLower($q))"
        )
        params["q"] = search

    content_type = filters.get("content_type")
    if content_type in ("film", "series", "animation"):
        clauses.append("t.content_type = $content_type")
        params["content_type"] = content_type

    if filters.get("genre"):
        clauses.append(
            "EXISTS { MATCH (t)-[hg:HAS_GENRE|HAS_SUBGENRE]->(:Genre|Subgenre {key: $genre}) }"
        )
        params["genre"] = filters["genre"]

    if filters.get("mood"):
        clauses.append("EXISTS { MATCH (t)-[:HAS_MOOD]->(:Mood {key: $mood}) }")
        params["mood"] = filters["mood"]

    bands = filters.get("age_bands")
    if bands:
        clauses.append("t.age_band IN $age_bands")
        params["age_bands"] = bands

    year_min = filters.get("year_min")
    if isinstance(year_min, int):
        clauses.append("t.release_year >= $year_min")
        params["year_min"] = year_min

    year_max = filters.get("year_max")
    if isinstance(year_max, int):
        clauses.append("t.release_year <= $year_max")
        params["year_max"] = year_max

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    return where, params


def count_titles(filters: dict[str, Any]) -> int:
    where, params = _build_filters(filters)
    query = f"MATCH (t:Title) {where} RETURN count(t) AS total"
    rows = _run(query, **params)
    return int(rows[0]["total"]) if rows else 0


def list_titles(filters: dict[str, Any], sort: str, skip: int, limit: int) -> list[TitleRecord]:
    where, params = _build_filters(filters)
    order = SORT_EXPRESSIONS.get(sort, SORT_EXPRESSIONS[DEFAULT_SORT])
    query = f"""
        MATCH (t:Title)
        {where}
        WITH t ORDER BY {order}, t.id
        SKIP $skip LIMIT $limit
        OPTIONAL MATCH (t)-[hg:HAS_GENRE|HAS_SUBGENRE|HAS_AUDIENCE]->(g)
        WITH t, collect(DISTINCT {{
            key: g.key,
            layer: hg.layer,
            intensity: hg.intensity,
            confidence: hg.confidence,
            source: hg.source
        }}) AS genres
        RETURN {BASE_PROJECTION}, genres
        ORDER BY {order}, t.id
    """
    params.update({"skip": skip, "limit": limit})
    return [record_from_node(row) for row in _run(query, **params)]


def get_title(title_id: str) -> TitleRecord | None:
    """Return one complete internal record for detail and recommendation reads."""
    query = f"""
        MATCH (t:Title {{id: $title_id}})
        OPTIONAL MATCH (t)-[hg:HAS_GENRE|HAS_SUBGENRE|HAS_AUDIENCE]->(g)
        WITH t, collect(DISTINCT {{
            key: g.key, layer: hg.layer, intensity: hg.intensity,
            confidence: hg.confidence, source: hg.source
        }}) AS genres
        OPTIONAL MATCH (t)-[hm:HAS_MOOD]->(m:Mood)
        WITH t, genres, collect(DISTINCT {{
            key: m.key, intensity: hm.intensity, confidence: hm.confidence
        }}) AS moods
        OPTIONAL MATCH (t)-[ha:HAS_ADVISORY]->(a:Advisory)
        WITH t, genres, moods, collect(DISTINCT {{
            key: a.key, presence: ha.presence, severity: ha.severity
        }}) AS advisories
        OPTIONAL MATCH (t)-[c:DIRECTED|ACTED_IN|VOICE_ACTED_IN]->(p:Person)
        WITH t, genres, moods, advisories, collect(DISTINCT {{
            person_id: p.id,
            name: CASE
                WHEN p.name_fa IS NOT NULL AND p.name_fa <> '' THEN p.name_fa
                ELSE coalesce(p.name_en, '')
            END,
            role: CASE type(c)
                    WHEN 'DIRECTED' THEN 'director'
                    WHEN 'ACTED_IN' THEN 'actor'
                    ELSE 'voice_actor' END,
            billing_order: c.billing_order
        }}) AS credits
        OPTIONAL MATCH (t)-[rel:PART_OF_SERIES|ADAPTATION_OF|SPIN_OFF_OF]->(other:Title)
        WITH t, genres, moods, advisories, credits, collect(DISTINCT {{
            relation: CASE type(rel)
                       WHEN 'PART_OF_SERIES' THEN 'part_of_series'
                       WHEN 'ADAPTATION_OF' THEN 'adaptation_of'
                       ELSE 'spin_off_of' END,
            target_id: other.id,
            target_title: coalesce(other.title_fa, other.title_original)
        }}) AS relations
        OPTIONAL MATCH (t)-[:IN_LANGUAGE]->(language:Language)
        WITH t, genres, moods, advisories, credits, relations,
             collect(DISTINCT language.key) AS languages
        OPTIONAL MATCH (t)-[:FROM_COUNTRY]->(country:Country)
        WITH t, genres, moods, advisories, credits, relations, languages,
             collect(DISTINCT country.key) AS countries
        RETURN {BASE_PROJECTION},
               [x IN genres WHERE x.key IS NOT NULL] AS genres,
               [x IN moods WHERE x.key IS NOT NULL] AS moods,
               [x IN advisories WHERE x.key IS NOT NULL] AS advisories,
               [x IN credits WHERE x.person_id IS NOT NULL] AS credits,
               [x IN relations WHERE x.target_id IS NOT NULL] AS relations,
               [x IN languages WHERE x IS NOT NULL] AS languages,
               [x IN countries WHERE x IS NOT NULL] AS countries
    """
    rows = _run(query, title_id=title_id)
    if not rows or rows[0].get("id") is None:
        return None
    return record_from_node(rows[0])


def similar_titles(title_id: str, limit: int = 6) -> list[TitleRecord]:
    """Precomputed `SIMILAR_TO` neighbours (C-492), best score first."""
    query = f"""
        MATCH (:Title {{id: $title_id}})-[s:SIMILAR_TO]-(t:Title)
        WITH t, s.score AS score ORDER BY score DESC, t.id
        LIMIT $limit
        OPTIONAL MATCH (t)-[hg:HAS_GENRE|HAS_SUBGENRE]->(g)
        WITH t, collect(DISTINCT {{key: g.key, layer: hg.layer}}) AS genres
        RETURN {BASE_PROJECTION}, genres
    """
    return [record_from_node(row) for row in _run(query, title_id=title_id, limit=limit)]


def titles_by_ids(title_ids: list[str]) -> dict[str, TitleRecord]:
    """Batch fetch the complete internal record used by recommendations.

    The public catalogue list intentionally has a smaller projection.  This
    batch read must not silently drop mood intensities, credit roles, series
    references, languages, or countries: those values feed Stage-1/Stage-2
    features and reason codes.  No additional HTTP response field is exposed.
    """
    if not title_ids:
        return {}
    query = f"""
        MATCH (t:Title) WHERE t.id IN $ids
        OPTIONAL MATCH (t)-[hg:HAS_GENRE|HAS_SUBGENRE|HAS_AUDIENCE]->(g)
        WITH t, collect(DISTINCT {{
            key: g.key, layer: hg.layer, intensity: hg.intensity,
            confidence: hg.confidence, source: hg.source
        }}) AS genres
        OPTIONAL MATCH (t)-[hm:HAS_MOOD]->(m:Mood)
        WITH t, genres, collect(DISTINCT {{
            key: m.key, intensity: hm.intensity, confidence: hm.confidence
        }}) AS moods
        OPTIONAL MATCH (t)-[ha:HAS_ADVISORY]->(a:Advisory)
        WITH t, genres, moods, collect(DISTINCT {{
            key: a.key, presence: ha.presence, severity: ha.severity
        }}) AS advisories
        OPTIONAL MATCH (t)-[c:DIRECTED|ACTED_IN|VOICE_ACTED_IN]->(p:Person)
        WITH t, genres, moods, advisories, collect(DISTINCT {{
            person_id: p.id,
            name: CASE
                WHEN p.name_fa IS NOT NULL AND p.name_fa <> '' THEN p.name_fa
                ELSE coalesce(p.name_en, '')
            END,
            role: CASE type(c)
                    WHEN 'DIRECTED' THEN 'director'
                    WHEN 'ACTED_IN' THEN 'actor'
                    ELSE 'voice_actor' END,
            billing_order: c.billing_order
        }}) AS credits
        OPTIONAL MATCH (t)-[rel:PART_OF_SERIES|ADAPTATION_OF|SPIN_OFF_OF]->(other:Title)
        WITH t, genres, moods, advisories, credits, collect(DISTINCT {{
            relation: CASE type(rel)
                       WHEN 'PART_OF_SERIES' THEN 'part_of_series'
                       WHEN 'ADAPTATION_OF' THEN 'adaptation_of'
                       ELSE 'spin_off_of' END,
            target_id: other.id,
            target_title: coalesce(other.title_fa, other.title_original)
        }}) AS relations
        OPTIONAL MATCH (t)-[:IN_LANGUAGE]->(language:Language)
        WITH t, genres, moods, advisories, credits, relations,
             collect(DISTINCT language.key) AS languages
        OPTIONAL MATCH (t)-[:FROM_COUNTRY]->(country:Country)
        WITH t, genres, moods, advisories, credits, relations, languages,
             collect(DISTINCT country.key) AS countries
        RETURN {BASE_PROJECTION},
               [x IN genres WHERE x.key IS NOT NULL] AS genres,
               [x IN moods WHERE x.key IS NOT NULL] AS moods,
               [x IN advisories WHERE x.key IS NOT NULL] AS advisories,
               [x IN credits WHERE x.person_id IS NOT NULL] AS credits,
               [x IN relations WHERE x.target_id IS NOT NULL] AS relations,
               [x IN languages WHERE x IS NOT NULL] AS languages,
               [x IN countries WHERE x IS NOT NULL] AS countries
    """
    return {
        row["id"]: record_from_node(row)
        for row in _run(query, ids=list(title_ids))
    }


def is_eligible_for_user(title_id: str, max_band: str | None) -> bool:
    """Age gate used before a title enters a recommendation snapshot."""
    row = _run(
        "MATCH (t:Title {id: $title_id}) RETURN t.age_band AS band, "
        "t.age_is_fallback AS fallback",
        title_id=title_id,
    )
    if not row:
        return False
    band = row[0].get("band") or "12+"     # unknown ages use the fallback band
    if max_band is None:
        return True
    return _band_rank(band) <= _band_rank(max_band)


_BAND_ORDER = {"0+": 0, "6+": 1, "12+": 2, "16+": 3, "18+": 4}


def _band_rank(band: str) -> int:
    return _BAND_ORDER.get(band, _BAND_ORDER["12+"])
