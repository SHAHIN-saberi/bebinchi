"""Catalog serializers — the exact list/detail shapes of §16.10.

Field names and nullability are copied from the approved contract:

    list item: id, title_fa, title_en, content_type, animation_subtype,
               release_year, age_band, age_rating_is_fallback,
               genres[].key, genres[].label_fa, poster_url(null)
    detail:    + synopsis_fa, runtime_minutes, directors[], cast[],
                 moods[], advisories[], series{...}, similar[]

`poster_url` is permanently `null` in V1 (no approved image source), so the
serializer returns `None` rather than inventing a placeholder URL.
"""

from __future__ import annotations

from rest_framework import serializers

from .models import AdvisoryLink, GenreLink, MoodLink, TitleRecord
from .taxonomy import advisories as advisory_vocab
from .taxonomy import age as age_vocab
from .taxonomy import genres as genre_vocab
from .taxonomy import moods as mood_vocab


class GenreField(serializers.Field):
    """`{key, label_fa}` pairs; a key without a label keeps its own key."""

    def to_representation(self, value: list[GenreLink]) -> list[dict]:
        labels = genre_vocab.all_labels()
        return [
            {"key": link.key, "label_fa": labels.get(link.key, link.key)}
            for link in value
            if link.layer in ("genre", "subgenre")
        ]


from pathlib import Path

from django.conf import settings

_REPO_POSTER_DIR = Path(__file__).resolve().parents[3] / "data" / "posters"
_POSTER_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")


def poster_file_for(title_id: str) -> Path | None:
    """Return local cached poster path if present on disk, else None (§16.10)."""
    candidates: list[Path] = []
    data_root = getattr(settings, "DATA_ROOT", None)
    if data_root:
        candidates.append(Path(data_root) / "posters")
    candidates.append(_REPO_POSTER_DIR)
    for folder in candidates:
        for ext in _POSTER_EXTENSIONS:
            path = folder / f"{title_id}{ext}"
            if path.is_file() and path.stat().st_size > 0:
                return path
    return None


class TitleListSerializer(serializers.Serializer):
    id = serializers.CharField()
    title_fa = serializers.CharField(allow_null=True)
    title_original = serializers.CharField()
    title_en = serializers.CharField(allow_null=True)
    content_type = serializers.CharField()
    animation_subtype = serializers.CharField(allow_null=True)
    release_year = serializers.IntegerField(allow_null=True)
    age_band = serializers.SerializerMethodField()
    age_rating_is_fallback = serializers.SerializerMethodField()
    genres = GenreField(source="feature_genres")
    poster_url = serializers.SerializerMethodField()

    def get_age_band(self, obj: TitleRecord) -> str:
        return obj.effective_age_band

    def get_age_rating_is_fallback(self, obj: TitleRecord) -> bool:
        return obj.age_band is None or obj.age_is_fallback

    def get_poster_url(self, obj: TitleRecord) -> str | None:
        if poster_file_for(obj.id) is not None:
            return f"/api/titles/{obj.id}/poster/"
        return None


class MoodField(serializers.Field):
    def to_representation(self, value: list[MoodLink]) -> list[dict]:
        return [
            {"key": link.key, "label_fa": mood_vocab.MOODS.get(link.key, link.key),
             "intensity": link.intensity}
            for link in value
        ]


class AdvisoryField(serializers.Field):
    def to_representation(self, value: list[AdvisoryLink]) -> list[dict]:
        return [
            {
                "key": link.key,
                "label_fa": advisory_vocab.ADVISORIES.get(link.key, link.key),
                "presence": link.presence,
                "presence_label_fa": advisory_vocab.PRESENCE_LABELS.get(
                    link.presence, "نامشخص"
                ),
                "severity": link.severity,
            }
            for link in value
        ]


class TitleDetailSerializer(TitleListSerializer):
    synopsis_fa = serializers.CharField(allow_null=True)
    synopsis_en = serializers.CharField(allow_null=True)
    runtime_minutes = serializers.IntegerField(allow_null=True)
    directors = serializers.SerializerMethodField()
    cast = serializers.SerializerMethodField()
    moods = MoodField()
    advisories = AdvisoryField()
    series = serializers.SerializerMethodField()
    similar = serializers.SerializerMethodField()

    def get_directors(self, obj: TitleRecord) -> list[dict]:
        return [
            {"person_id": credit.person_id, "name": credit.name}
            for credit in obj.credits
            if credit.role == "director"
        ]

    def get_cast(self, obj: TitleRecord) -> list[dict]:
        ordered = [c for c in obj.credits if c.role in ("actor", "voice_actor")]
        ordered.sort(key=lambda c: (c.billing_order is None, c.billing_order or 0, c.name))
        return [
            {"person_id": c.person_id, "name": c.name,
             "role": "voice_actor" if c.role == "voice_actor" else "actor"}
            for c in ordered
        ]

    def get_series(self, obj: TitleRecord) -> dict | None:
        parent = next(
            (rel for rel in obj.relations if rel.relation == "part_of_series"), None
        )
        if parent is None:
            return None
        return {
            "series_id": parent.target_id,
            "series_title": parent.target_title,
            "season_count": obj.season_count,
            "episode_count": obj.episode_count,
        }

    def get_similar(self, obj: TitleRecord) -> list[dict]:  # populated by the view
        return self.context.get("similar_payload", [])


def detail_context(record: TitleRecord, similar: list[TitleRecord]) -> dict:
    """Build the `similar[]` payload in the view, once, without a second query."""
    return {
        "similar_payload": [
            {
                "id": item.id,
                "title_fa": item.title_fa,
                "title_original": item.title_original,
                "release_year": item.release_year,
                "age_band": item.effective_age_band,
                "poster_url": (
                    f"/api/titles/{item.id}/poster/"
                    if poster_file_for(item.id) is not None else None
                ),
            }
            for item in similar
        ]
    }


def age_warning_for(record: TitleRecord) -> str:
    return age_vocab.FALLBACK_WARNING if (
        record.age_band is None or record.age_is_fallback
    ) else ""
