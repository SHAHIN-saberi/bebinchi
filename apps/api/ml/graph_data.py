"""Offline graph/catalogue adapter shared by the two candidate models.

The web application and the offline trainers deliberately use different data
paths.  This module is the *only* adapter that turns Neo4j rows (or an offline
JSON/CSV export) into the same small records used by the trainers.  It never
writes to Neo4j and it never copies MovieLens interactions into the web
``User`` table.

The functions accept either a live driver/session, a path, or an in-memory
sequence.  That makes the adapter useful in unit tests without a Neo4j server
while keeping the production path explicit.
"""

from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from apps.api.interactions.models import EVENT_WEIGHTS


FEATURE_FAMILIES = (
    "type",
    "genre",
    "mood",
    "director",
    "cast",
    "voice_actor",
    "age_band",
    "decade",
    "series",
)

# EVENT_WEIGHTS is imported from the interaction vocabulary so the adapter
# cannot drift from the eight approved event types. Negative events remain
# signed interactions for LightFM and negative history for fold-in; they are
# never turned into LightGCN edges.


def decade_of(year: Any) -> str | None:
    """Return the LightFM/Graph decade label for a release year."""
    if year is None or year == "":
        return None
    try:
        value = int(year)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return str((value // 10) * 10)


def parse_timestamp(value: Any) -> float | None:
    """Parse an ISO-8601 or Unix timestamp to a UTC Unix value.

    ``None`` and an empty string mean that no reliable timestamp was supplied.
    Invalid non-empty values are treated as missing by ``coerce_interaction``;
    callers that need strict validation can call this function directly.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).timestamp()
    if isinstance(value, (int, float)):
        # Unix timestamps are the only numeric representation accepted here.
        # Very large values are almost certainly nanoseconds/milliseconds from
        # an export; normalise those rather than silently ordering them wrong.
        number = float(value)
        if not np_isfinite(number):
            return None
        if abs(number) > 1e17:  # nanoseconds
            number /= 1e9
        elif abs(number) > 1e11:  # milliseconds
            number /= 1e3
        return number
    text = str(value).strip()
    if not text:
        return None
    try:
        return parse_timestamp(float(text))
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).timestamp()


def np_isfinite(value: float) -> bool:
    """Small local finite check, avoiding a NumPy dependency in this adapter."""
    return value == value and abs(value) != float("inf")


def np_isclose(left: float, right: float) -> bool:
    """Dependency-free numeric equality for source/derived-weight checks."""
    return abs(left - right) <= 1e-9 * max(1.0, abs(left), abs(right))


def interaction_weight(
    event_type: str | None = None,
    rating: Any = None,
    *,
    normalized_rating: bool = False,
) -> float:
    """Return the direct interaction weight for an event or a rating.

    Project ratings use the approved 0--10 scale: values 6--10 have signed
    weight ``(value - 5) / 5``, values 0--4 have the corresponding negative
    weight ``-(5 - value) / 5``, and 5 is neutral.  ``normalized_rating=True``
    accepts a 0--1 rating and rescales it to 0--10 first.  MovieLens source
    rows are rescaled by ``coerce_interaction`` before reaching this function.
    """
    if rating is not None and rating != "":
        try:
            value = float(rating)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"invalid rating: {rating!r}") from exc
        if not np_isfinite(value):
            raise ValueError(f"invalid rating: {rating!r}")
        if normalized_rating:
            if not 0.0 <= value <= 1.0:
                raise ValueError("a normalized rating must be between 0 and 1")
            value *= 10.0
        if not 0.0 <= value <= 10.0:
            raise ValueError("a project rating must be between 0 and 10")
        if value >= 6:
            return (value - 5.0) / 5.0
        if value <= 4:
            return -(5.0 - value) / 5.0
        return 0.0
    kind = str(event_type or "").strip().upper()
    if not kind:
        raise ValueError("an event_type, rating, or explicit weight is required")
    if kind not in EVENT_WEIGHTS:
        raise ValueError(f"unsupported interaction event type: {kind}")
    return EVENT_WEIGHTS[kind]


@dataclass(frozen=True, init=False)
class Interaction:
    """Canonical offline interaction.

    Both ``item_id`` and the legacy ``title_id`` spelling are accepted by the
    constructor.  ``timestamp`` is always a UTC Unix value when available;
    ``created_at_utc`` retains the source representation for audit reports.
    """

    user_id: str
    item_id: str
    weight: float
    timestamp: float | None
    event_type: str | None
    rating: float | None
    source: str
    created_at_utc: str | None

    def __init__(
        self,
        user_id: str,
        item_id: str | None = None,
        weight: float = 1.0,
        timestamp: Any = None,
        event_type: str | None = None,
        rating: Any = None,
        source: str = "first_party",
        created_at_utc: Any = None,
        *,
        title_id: str | None = None,
        ts_utc: Any = None,
    ) -> None:
        item = item_id if item_id is not None else title_id
        if item is None:
            raise ValueError("item_id/title_id is required")
        raw_time = timestamp if timestamp is not None else (
            ts_utc if ts_utc is not None else created_at_utc
        )
        parsed_time = parse_timestamp(raw_time)
        parsed_rating = float(rating) if rating not in (None, "") else None
        weight_value = float(weight)
        if not np_isfinite(weight_value):
            raise ValueError("interaction weight must be finite")
        if parsed_rating is not None and not np_isfinite(parsed_rating):
            raise ValueError("interaction rating must be finite")
        event_name = str(event_type).strip().upper() if event_type else None
        if event_name is not None and event_name not in EVENT_WEIGHTS:
            raise ValueError(f"unsupported interaction event type: {event_name}")
        object.__setattr__(self, "user_id", str(user_id))
        object.__setattr__(self, "item_id", str(item))
        object.__setattr__(self, "weight", weight_value)
        object.__setattr__(self, "timestamp", parsed_time)
        object.__setattr__(self, "event_type", event_name)
        object.__setattr__(self, "rating", parsed_rating)
        object.__setattr__(self, "source", str(source or "first_party"))
        object.__setattr__(
            self,
            "created_at_utc",
            str(created_at_utc) if created_at_utc is not None else (
                str(raw_time) if raw_time is not None else None
            ),
        )

    @property
    def title_id(self) -> str:
        return self.item_id

    @property
    def user_key(self) -> str:
        """Spec-compatible alias for the canonical user identifier."""
        return self.user_id

    @property
    def ts_utc(self) -> str | None:
        return self.created_at_utc

    @property
    def pair(self) -> tuple[str, str]:
        return (self.user_id, self.item_id)

    def as_tuple(self) -> tuple[str, str, float]:
        return (self.user_id, self.item_id, self.weight)

    def as_dict(self) -> dict[str, Any]:
        return {
            "user_id": self.user_id,
            "user_key": self.user_id,
            "item_id": self.item_id,
            "title_id": self.item_id,
            "value": self.rating,
            "weight": self.weight,
            "timestamp": self.timestamp,
            "created_at_utc": self.created_at_utc,
            "event_type": self.event_type,
            "rating": self.rating,
            "source": self.source,
        }


# A descriptive alias for callers that prefer the graph-node terminology.
GraphInteraction = Interaction


def coerce_interaction(value: Any) -> Interaction:
    """Convert a mapping, tuple, dataclass, or ``Interaction`` to one record."""
    if isinstance(value, Interaction):
        return value
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, Mapping):
        def first_present(*keys: str) -> Any:
            for key in keys:
                candidate = value.get(key)
                if candidate not in (None, ""):
                    return candidate
            return None

        user = first_present("user_id", "user_key", "user", "userKey")
        item = first_present("item_id", "title_id", "item", "title")
        if user is None or item is None:
            raise ValueError(
                f"interaction needs user_id/user_key and item_id/title_id: {value!r}"
            )
        event_type = first_present("event_type", "event", "type")
        rating = first_present("rating", "value", "value_raw")
        raw_weight = first_present("weight", "sample_weight")
        source = str(first_present("source") or "first_party")
        source_name = source.strip().lower()
        derived_weight = None
        if rating is not None:
            # MovieLens ratings remain source-preserving in ``rating``/``value``.
            # Only the derived model weight uses the approved C-153 linear map.
            try:
                numeric_rating = float(rating)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid interaction rating: {rating!r}") from exc
            if not np_isfinite(numeric_rating):
                raise ValueError(f"invalid interaction rating: {rating!r}")
            if source_name in {"movielens", "ml25m"}:
                if not 0.5 <= numeric_rating <= 5.0:
                    raise ValueError(
                        f"MovieLens rating must be between 0.5 and 5: {rating!r}"
                    )
                derived_weight = interaction_weight(
                    rating=(numeric_rating - 0.5) * 10.0 / 4.5
                )
            else:
                derived_weight = interaction_weight(event_type, numeric_rating)
        if raw_weight in (None, "") and derived_weight is not None:
            raw_weight = derived_weight
        elif raw_weight in (None, ""):
            raw_weight = interaction_weight(event_type, rating)
        elif derived_weight is not None:
            # A derived CSV may carry both the source value and its weight.  A
            # mismatch usually means an old ±1 MovieLens converter was used;
            # fail closed rather than silently training with the wrong label.
            try:
                supplied_weight = float(raw_weight)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid interaction weight: {raw_weight!r}") from exc
            if not np_isfinite(supplied_weight) or not np_isclose(
                supplied_weight, derived_weight
            ):
                raise ValueError(
                    "interaction weight does not match its source rating: "
                    f"rating={rating!r}, weight={raw_weight!r}, "
                    f"expected={derived_weight!r}"
                )
            raw_weight = supplied_weight
        raw_time = first_present(
            "timestamp", "ts_utc", "created_at_utc", "created_at"
        )
        return Interaction(
            user_id=str(user),
            item_id=str(item),
            weight=float(raw_weight),
            timestamp=raw_time,
            event_type=event_type,
            rating=rating,
            source=source,
            created_at_utc=value.get("created_at_utc", raw_time),
        )
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        if len(value) < 2:
            raise ValueError(f"interaction tuple is too short: {value!r}")
        user, item = value[0], value[1]
        weight = value[2] if len(value) > 2 else 1.0
        timestamp = value[3] if len(value) > 3 else None
        return Interaction(user, item, weight, timestamp)
    raise TypeError(f"unsupported interaction record: {type(value)!r}")


def coerce_interactions(values: Iterable[Any]) -> list[Interaction]:
    return [coerce_interaction(value) for value in values]


def _values(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (str, int, float)):
        return [value]
    return list(value)


def _key(value: Any) -> str | None:
    if isinstance(value, Mapping):
        raw = value.get("key", value.get("id", value.get("person_id")))
    elif is_dataclass(value):
        raw = getattr(value, "key", None) or getattr(value, "id", None) or getattr(
            value, "person_id", None
        )
    else:
        raw = value
    if raw is None or raw == "":
        return None
    return str(raw)


def _credit_values(record: Mapping[str, Any], role: str) -> list[str]:
    result: list[str] = []
    for credit in _values(record.get("credits")):
        if isinstance(credit, Mapping):
            credit_role = str(credit.get("role") or "").strip().lower()
            value = credit.get("person_id", credit.get("id", credit.get("key")))
        elif is_dataclass(credit):
            credit_role = str(getattr(credit, "role", "")).strip().lower()
            value = getattr(credit, "person_id", None) or getattr(credit, "id", None)
        else:
            credit_role, value = "", credit
        # Neo4j's type(c) returns DIRECTED/ACTED_IN/VOICE_ACTED_IN,
        # while hand-written exports commonly use director/actor/voice_actor.
        role_aliases = {
            "director": {"director", "directed"},
            "actor": {"actor", "acted_in", "cast"},
            "voice_actor": {"voice_actor", "voice_acted_in"},
        }
        if credit_role in role_aliases.get(role, {role}):
            key = _key(value)
            if key:
                result.append(key)
    return result


def item_feature_families(record: Any) -> dict[str, list[str]]:
    """Extract all nine item feature families from a flat/TitleRecord mapping.

    Values are raw identifiers, not LightFM feature strings.  The adapter
    accepts both the repository's ``credits`` representation and the simpler
    JSON fields produced by ``scripts/import_catalogue.py``.
    """
    if is_dataclass(record):
        record = asdict(record)
    if not isinstance(record, Mapping):
        raise TypeError("catalogue records must be mappings or dataclasses")

    genres = [_key(value) for value in _model_label_values(record, "genre")]
    moods = [_key(value) for value in _model_label_values(record, "mood")]
    directors = [_key(value) for value in _values(record.get("directors"))]
    if record.get("credits"):
        # Role-qualified credits disambiguate the legacy combined cast list;
        # voice actors must not become ACTED_IN/cast graph edges.
        cast = []
    else:
        cast = [
            _key(value)
            for value in _values(
                record.get("actor_ids")
                if record.get("actor_ids") is not None
                else record.get("cast")
            )
        ]
    voice = [
        _key(value)
        for value in _values(
            record.get("voice_actor_ids")
            if record.get("voice_actor_ids") is not None
            else record.get("voice_actors", record.get("voice_actor"))
        )
    ]
    directors += _credit_values(record, "director")
    cast += _credit_values(record, "actor")
    voice += _credit_values(record, "voice_actor")

    series_value = record.get("series_id")
    if series_value in (None, "", []):
        series_value = record.get("series")
    series_values = _values(series_value)
    for relation in _values(record.get("relations")):
        if isinstance(relation, Mapping):
            relation_name = str(relation.get("relation") or "").lower()
            if relation_name in {"part_of_series", "in_series", "series"}:
                series_values.append(relation.get("target_id", relation.get("id")))
        elif is_dataclass(relation):
            relation_name = str(getattr(relation, "relation", "")).lower()
            if relation_name in {"part_of_series", "in_series", "series"}:
                series_values.append(getattr(relation, "target_id", None))

    def clean(values: Iterable[Any]) -> list[str]:
        return list(dict.fromkeys(key for key in (_key(value) for value in values) if key))

    release_year = record.get("release_year", record.get("year"))
    decade = decade_of(release_year)
    return {
        "type": clean(_values(record.get("content_type", record.get("type")))),
        "genre": clean(genres),
        "mood": clean(moods),
        "director": clean(directors),
        "cast": clean(cast),
        "voice_actor": clean(voice),
        "age_band": clean(_values(record.get("age_band", record.get("age")))),
        "decade": [decade] if decade else [],
        "series": clean(series_values),
    }


def _intensity_bucket(value: Any) -> str | None:
    from apps.api.catalog.taxonomy.age import intensity_bucket

    return intensity_bucket(value)


def _label_values(record: Mapping[str, Any], family: str) -> list[Mapping[str, Any]]:
    plural = "genres" if family == "genre" else "moods" if family == "mood" else family
    values = _values(record.get(plural, record.get(family)))
    result = []
    for value in values:
        if isinstance(value, Mapping):
            result.append(value)
        elif is_dataclass(value):
            result.append(asdict(value))
        else:
            result.append({"key": value, "intensity": None})
    return result


def _model_label_values(record: Mapping[str, Any], family: str) -> list[Mapping[str, Any]]:
    """Return labels eligible for model features, excluding audience facets."""
    result = []
    for value in _label_values(record, family):
        layer = value.get("layer")
        if family == "genre" and layer not in (None, "", "genre", "subgenre"):
            continue
        result.append(value)
    return result


def lightfm_feature_strings(record: Any) -> list[str]:
    """Return the same canonical features used by ``build_models``.

    Keep this adapter as a thin compatibility wrapper.  A second implementation
    here previously drifted on subtype/language/country/runtime features and on
    C-513 genre presence, which made offline and live feature matrices differ.
    """
    from scripts.build_models import item_features

    return item_features(record)


def _read_json_records(source: str | Path) -> list[dict]:
    path = Path(source)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(payload, Mapping):
        payload = payload.get("catalogue", payload.get("titles", payload.get("items")))
    if not isinstance(payload, list):
        raise ValueError("catalogue JSON must be an array or contain catalogue/titles")
    return [dict(record) if isinstance(record, Mapping) else asdict(record) for record in payload]


def _session_for(driver: Any = None):
    if driver is not None:
        return driver.session()
    from apps.api.common import neo4j

    active = neo4j.get_driver()
    if active is None:
        raise RuntimeError("Neo4j driver unavailable; supply an offline JSON/CSV source")
    return active.session()


def _rows(session: Any, query: str, **params: Any) -> list[dict]:
    result = session.run(query, **params)
    rows = []
    for record in result:
        rows.append(record.data() if hasattr(record, "data") else dict(record))
    return rows


def load_catalogue(
    source: Any = None,
    *,
    driver: Any = None,
) -> list[dict]:
    """Load catalogue records from JSON, an in-memory sequence, or Neo4j."""
    if source is None:
        query = """
            MATCH (t:Title)
            OPTIONAL MATCH (t)-[hg:HAS_GENRE|HAS_SUBGENRE|HAS_AUDIENCE]->(g)
            WITH t, collect(DISTINCT {
                key: g.key, layer: hg.layer, intensity: hg.intensity,
                confidence: hg.confidence, source: hg.source
            }) AS genres
            OPTIONAL MATCH (t)-[hm:HAS_MOOD]->(m:Mood)
            WITH t, genres, collect(DISTINCT {
                key: m.key, intensity: hm.intensity, confidence: hm.confidence
            }) AS moods
            OPTIONAL MATCH (t)-[c:DIRECTED|ACTED_IN|VOICE_ACTED_IN]->(p:Person)
            WITH t, genres, moods, collect(DISTINCT {
                person_id: p.id,
                role: CASE type(c)
                        WHEN 'DIRECTED' THEN 'director'
                        WHEN 'ACTED_IN' THEN 'actor'
                        ELSE 'voice_actor' END,
                billing_order: c.billing_order
            }) AS credits
            OPTIONAL MATCH (t)-[:PART_OF_SERIES]->(s:Title)
            WITH t, genres, moods, credits, collect(DISTINCT s.id) AS series
            OPTIONAL MATCH (t)-[:IN_LANGUAGE]->(language:Language)
            WITH t, genres, moods, credits, series,
                 collect(DISTINCT language.key) AS languages
            OPTIONAL MATCH (t)-[:FROM_COUNTRY]->(country:Country)
            WITH t, genres, moods, credits, series, languages,
                 collect(DISTINCT country.key) AS countries
            RETURN t.id AS id, t.content_type AS content_type,
                   t.animation_subtype AS animation_subtype,
                   t.release_year AS release_year,
                   t.runtime_minutes AS runtime_minutes,
                   t.age_band AS age_band, t.series_id AS series_id,
                   genres, moods, credits, series, languages, countries
        """
        with _session_for(driver) as session:
            return _rows(session, query)
    if isinstance(source, (str, Path)):
        return _read_json_records(source)
    records = []
    for record in source:
        if is_dataclass(record):
            records.append(asdict(record))
        elif isinstance(record, Mapping):
            records.append(dict(record))
        else:
            raise TypeError(f"unsupported catalogue record: {type(record)!r}")
    return records


def _exclude_exposure_events(rows: Iterable[Interaction]) -> list[Interaction]:
    """Keep preference history, never exposure-only ``SHOWN`` rows.

    ``SHOWN`` is useful in the graph for exposure auditing, but it is not a
    training observation.  Filtering here also prevents its timestamp from
    becoming the representative timestamp of a collapsed user/item pair.
    Neutral ratings remain available to history readers; the training split
    removes their zero weights separately.
    """
    return [row for row in rows if row.event_type != "SHOWN"]


def read_interactions_csv(path: str | Path) -> list[Interaction]:
    """Read preference events/ratings, excluding exposure-only ``SHOWN`` rows."""
    result: list[Interaction] = []
    with Path(path).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        fields = set(reader.fieldnames or [])
        if not ({"user_id", "user_key"} & fields) or not ({"title_id", "item_id"} & fields):
            raise ValueError("interaction CSV needs user_id/user_key and title_id/item_id")
        for line, row in enumerate(reader, start=2):
            try:
                result.append(coerce_interaction(row))
            except (TypeError, ValueError) as exc:
                raise ValueError(f"{path}:{line}: {exc}") from exc
    return _exclude_exposure_events(result)


def load_interactions(
    source: Any = None,
    *,
    driver: Any = None,
) -> list[Interaction]:
    """Load events and current ratings from CSV, memory, or Neo4j.

    Neo4j events and ratings are queried separately to avoid an optional-match
    Cartesian product.  Superseded ratings and exposure-only ``SHOWN`` events
    are excluded; preference history carries its own ``created_at_utc``
    timestamp.  Neutral current ratings remain available for graph history,
    but have zero training weight.
    """
    if source is None:
        event_query = """
            MATCH (u:User)-[:PERFORMED]->(e:InteractionEvent)-[:ABOUT]->(t:Title)
            RETURN u.id AS user_id, t.id AS item_id, e.event_type AS event_type,
                   e.created_at_utc AS created_at_utc, e.created_at_utc AS timestamp
        """
        rating_query = """
            MATCH (u:User)-[:SUBMITTED]->(r:Rating)-[:FOR]->(t:Title)
            WHERE r.superseded_at_utc IS NULL
            RETURN u.id AS user_id, t.id AS item_id, r.value AS rating,
                   r.created_at_utc AS created_at_utc, r.created_at_utc AS timestamp
        """
        with _session_for(driver) as session:
            rows = _rows(session, event_query) + _rows(session, rating_query)
        return _exclude_exposure_events(coerce_interactions(rows))
    if isinstance(source, (str, Path)):
        return read_interactions_csv(source)
    return _exclude_exposure_events(coerce_interactions(source))


@dataclass
class GraphData:
    catalogue: list[dict]
    interactions: list[Interaction]

    @property
    def user_ids(self) -> list[str]:
        return sorted({interaction.user_id for interaction in self.interactions})

    @property
    def item_ids(self) -> list[str]:
        return [str(record["id"]) for record in self.catalogue]


def load_graph_data(
    catalogue_source: Any = None,
    interactions_source: Any = None,
    *,
    driver: Any = None,
) -> GraphData:
    """Load both sides of the offline adapter with one consistent format."""
    return GraphData(
        catalogue=load_catalogue(catalogue_source, driver=driver),
        interactions=load_interactions(interactions_source, driver=driver),
    )


# Short aliases used by offline scripts and older integration code.
load_catalog = load_catalogue
read_interactions = read_interactions_csv
