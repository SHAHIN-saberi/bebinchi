"""Read model for a graph title.

The catalog is stored in Neo4j (§16.5). A `TitleRecord` is the flat, typed
view the serializers and the recommender's feature builder consume, so no
other module needs to know Cypher. Missing data stays `None`; a `None` age is
not `0+`, and a `None` intensity is not `0`.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(slots=True)
class GenreLink:
    key: str
    layer: str                      # genre | subgenre | audience
    intensity: int | None = None
    confidence: str | None = None
    source: str | None = None


@dataclass(slots=True)
class MoodLink:
    key: str
    intensity: int | None = None
    confidence: str | None = None


@dataclass(slots=True)
class AdvisoryLink:
    key: str
    presence: str = "unknown"       # present | absent | unknown
    severity: int | None = None


@dataclass(slots=True)
class Credit:
    person_id: str
    name: str
    role: str                       # director | actor | voice_actor
    billing_order: int | None = None


@dataclass(slots=True)
class RelationLink:
    relation: str                   # part_of_series | adaptation_of | spin_off_of
    target_id: str
    target_title: str


@dataclass(slots=True)
class TitleRecord:
    id: str
    title_fa: str | None
    title_original: str
    title_en: str | None
    content_type: str
    animation_subtype: str | None = None
    release_year: int | None = None
    runtime_minutes: int | None = None
    synopsis_fa: str | None = None
    synopsis_en: str | None = None
    season_count: int | None = None
    episode_count: int | None = None
    age_band: str | None = None
    age_numeric: int | None = None
    age_is_fallback: bool = False
    genres: list[GenreLink] = field(default_factory=list)
    moods: list[MoodLink] = field(default_factory=list)
    advisories: list[AdvisoryLink] = field(default_factory=list)
    credits: list[Credit] = field(default_factory=list)
    relations: list[RelationLink] = field(default_factory=list)
    # Controlled-vocabulary keys used by the approved Stage-1 lang:/country:
    # features.  They are internal read-model data, not new API response fields.
    languages: list[str] = field(default_factory=list)
    countries: list[str] = field(default_factory=list)

    @property
    def display_title(self) -> str:
        return self.title_fa or self.title_original

    @property
    def effective_age_band(self) -> str:
        from .taxonomy.age import FALLBACK_BAND

        return self.age_band or FALLBACK_BAND

    @property
    def age_warning(self) -> str:
        from .taxonomy.age import FALLBACK_WARNING

        if self.age_band is None or self.age_is_fallback:
            return FALLBACK_WARNING
        return ""

    @property
    def feature_genres(self) -> list[GenreLink]:
        """Genres/subgenres only — the audience facet never rides here."""
        return [g for g in self.genres if g.layer in ("genre", "subgenre")]


def record_from_node(row: dict) -> TitleRecord:
    """Build a `TitleRecord` from the flat mapping the repository returns.

    The repository collects one dict per title with list-valued relationship
    fields; this function is the single place that knows the column names, so
    a Cypher change touches one file.
    """
    return TitleRecord(
        id=row["id"],
        title_fa=row.get("title_fa"),
        title_original=row["title_original"],
        title_en=row.get("title_en"),
        content_type=row["content_type"],
        animation_subtype=row.get("animation_subtype"),
        release_year=row.get("release_year"),
        runtime_minutes=row.get("runtime_minutes"),
        synopsis_fa=row.get("synopsis_fa"),
        synopsis_en=row.get("synopsis_en"),
        season_count=row.get("season_count"),
        episode_count=row.get("episode_count"),
        age_band=row.get("age_band"),
        age_numeric=row.get("age_numeric"),
        age_is_fallback=bool(row.get("age_is_fallback") or False),
        genres=[GenreLink(**item) for item in row.get("genres") or []],
        moods=[MoodLink(**item) for item in row.get("moods") or []],
        advisories=[AdvisoryLink(**item) for item in row.get("advisories") or []],
        credits=[Credit(**item) for item in row.get("credits") or []],
        relations=[RelationLink(**item) for item in row.get("relations") or []],
        languages=[str(item) for item in row.get("languages") or [] if item],
        countries=[str(item) for item in row.get("countries") or [] if item],
    )
