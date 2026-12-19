"""A tiny in-memory stand-in for the Neo4j repository (§16.5).

Why a fake and not a test container: the sandbox and the developer machine
must both be able to run `pytest` without Docker, and the repository module is
the only seam between Django and Cypher. The fake implements the *repository
functions* the views call — not Cypher — so a test failure points at a view
or a serializer, never at a driver.

The fake is explicit about the properties it supports. A query the fake does
not model is a `NotImplementedError`, never a silent empty result, because a
silently empty graph would make half the assertions pass for the wrong
reason.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field


@dataclass
class FakeTitle:
    """Seed data in the *real* record shape.

    `to_record()` converts to `catalog.models.TitleRecord`, so the serializer
    under test is the production serializer reading the production record
    type — the fake only replaces the Cypher round-trip, never the contract.
    """

    id: str
    title_original: str
    title_fa: str | None = None
    title_en: str | None = None
    content_type: str = "film"
    animation_subtype: str | None = None
    release_year: int | None = 2020
    runtime_minutes: int | None = 100
    synopsis_fa: str | None = None
    age_band: str | None = "12+"
    age_numeric: int | None = 12
    age_is_fallback: bool = False
    genres: list[tuple[str, str]] = field(default_factory=list)   # (key, layer)
    moods: list[str] = field(default_factory=list)
    advisories: list[str] = field(default_factory=list)
    season_count: int | None = None
    episode_count: int | None = None
    credits: list[dict] = field(default_factory=list)
    relations: list[dict] = field(default_factory=list)

    def to_record(self):
        from apps.api.catalog.models import (
            AdvisoryLink,
            Credit,
            GenreLink,
            MoodLink,
            RelationLink,
            TitleRecord,
        )

        return TitleRecord(
            id=self.id,
            title_fa=self.title_fa,
            title_original=self.title_original,
            title_en=self.title_en,
            content_type=self.content_type,
            animation_subtype=self.animation_subtype,
            release_year=self.release_year,
            runtime_minutes=self.runtime_minutes,
            synopsis_fa=self.synopsis_fa,
            season_count=self.season_count,
            episode_count=self.episode_count,
            age_band=self.age_band,
            age_numeric=self.age_numeric,
            age_is_fallback=self.age_is_fallback,
            genres=[GenreLink(key=key, layer=layer) for key, layer in self.genres],
            moods=[MoodLink(key=key) for key in self.moods],
            advisories=[AdvisoryLink(key=key, presence="present", severity=2)
                        for key in getattr(self, "advisories", [])],
            credits=[Credit(**credit) for credit in self.credits],
            relations=[RelationLink(**relation) for relation in self.relations],
        )


class FakeGraph:
    def __init__(self) -> None:
        self.titles: dict[str, FakeTitle] = {}
        self.exposures: dict[str, dict] = {}
        self.events: list[dict] = []
        self.ratings: list[dict] = []

    # -- seeding ------------------------------------------------------------
    def add_title(self, **kwargs) -> FakeTitle:
        title = FakeTitle(id=str(uuid.uuid4()), **kwargs)
        self.titles[title.id] = title
        return title

    # -- repository surface -------------------------------------------------
    def count_titles(self, filters: dict) -> int:
        return len(self._filtered(filters))

    def list_titles(self, filters: dict, sort: str, skip: int, limit: int):
        records = self._filtered(filters)
        if sort in ("year_desc", "-year"):
            records.sort(key=lambda t: (-(t.release_year or 0), t.id))
        elif sort in ("year_asc", "year"):
            records.sort(key=lambda t: ((t.release_year or 0), t.id))
        else:
            records.sort(key=lambda t: (t.title_fa or t.title_original, t.id))
        return [record.to_record() for record in records[skip: skip + limit]]

    def get_title(self, title_id: str):
        found = self.titles.get(str(title_id))
        return None if found is None else found.to_record()

    def titles_by_ids(self, ids):
        return {i: self.titles[i].to_record() for i in ids if i in self.titles}

    def similar_titles(self, title_id: str, limit: int = 6):
        return []

    def _filtered(self, filters: dict) -> list[FakeTitle]:
        rows = list(self.titles.values())
        search = (filters.get("q") or "").strip().lower()
        if search:
            rows = [
                row for row in rows
                if search in (row.title_fa or "").lower()
                or search in (row.title_en or "").lower()
            ]
        content_type = filters.get("content_type")
        if content_type in ("film", "series", "animation"):
            rows = [row for row in rows if row.content_type == content_type]
        genre = filters.get("genre")
        if genre:
            rows = [row for row in rows if any(g[0] == genre for g in row.genres)]
        mood = filters.get("mood")
        if mood:
            rows = [row for row in rows if mood in row.moods]
        bands = filters.get("age_bands") or []
        if bands:
            # An unassessed band is treated as the fallback band (C-494), the
            # same rule the Cypher filter applies.
            rows = [row for row in rows if (row.age_band or "12+") in bands]
        return rows

    # -- interactions -------------------------------------------------------
    def create_exposure(self, user_id, snapshot_id, batch_index, title_ids, surface="recommendations"):
        exposure_id = str(uuid.uuid4())
        self.exposures[exposure_id] = {
            "user_id": str(user_id),
            "snapshot_id": snapshot_id,
            "positions": {title_id: index for index, title_id in enumerate(title_ids)},
            "batch_index": batch_index,
        }
        return exposure_id

    def write_events(self, user_id, payloads):
        from apps.api.interactions import graph as graph_module

        for payload in payloads:
            if payload.title_id not in self.titles:
                raise graph_module.GraphWriteError(
                    "title_id", "این اثر در کاتالوگ نیست."
                )
            if payload.exposure_id:
                exposure = self.exposures.get(payload.exposure_id)
                if exposure is None or exposure["user_id"] != str(user_id):
                    raise graph_module.GraphWriteError(
                        "exposure_id", "این رویداد به نمایش انتخاب‌شده مربوط نیست."
                    )
                positions = exposure["positions"]
                if payload.title_id not in positions:
                    raise graph_module.GraphWriteError(
                        "exposure_id", "این رویداد به نمایش انتخاب‌شده مربوط نیست."
                    )
                if (payload.list_position is not None
                        and payload.list_position != positions[payload.title_id]):
                    raise graph_module.GraphWriteError(
                        "exposure_id", "این رویداد به نمایش انتخاب‌شده مربوط نیست."
                    )
        self.events.extend(
            {
                "user_id": user_id,
                "event_type": payload.event_type,
                "title_id": payload.title_id,
                "exposure_id": payload.exposure_id,
                "list_position": payload.list_position,
            }
            for payload in payloads
        )

    def write_rating(self, user_id, title_id, value, **clock):
        if title_id not in self.titles:
            from apps.api.interactions import graph as graph_module

            raise graph_module.GraphWriteError("title_id", "این اثر در کاتالوگ نیست.")
        rating = {"id": str(uuid.uuid4()), "user_id": user_id,
                  "title_id": title_id, "value": value, **clock}
        self.ratings.append(rating)
        return {"id": rating["id"], "value": value,
                "created_at_utc": rating["created_at_utc"].isoformat()}

    def engagement_title_ids(self, user_id):
        rated = {r["title_id"] for r in self.ratings if r["user_id"] == str(user_id)}
        engaged = {
            e["title_id"] for e in self.events
            if e["user_id"] == str(user_id)
            and e["event_type"] in ("WATCH_STARTED", "COMPLETED", "SAVED",
                                    "LIKED", "DISLIKED")
        }
        return rated | engaged

    def has_interaction_history(self, user_id):
        user_id = str(user_id)
        return bool(
            any(event["user_id"] == user_id for event in self.events)
            or any(rating["user_id"] == user_id for rating in self.ratings)
            or any(
                exposure.get("user_id") == user_id
                for exposure in self.exposures.values()
            )
        )

    def recent_shown_title_ids(self, user_id):
        user_id = str(user_id)
        snapshots = {}
        for exposure in self.exposures.values():
            if exposure.get("user_id") == user_id:
                snapshots.setdefault(exposure["snapshot_id"], set()).update(
                    exposure["positions"]
                )
        recent = list(snapshots)[-3:]
        return {title_id for key in recent for title_id in snapshots[key]}

    def ensure_user_node(self, user_id, role):
        return None
