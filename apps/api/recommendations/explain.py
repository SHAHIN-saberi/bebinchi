"""Two-hop, stable recommendation explanations.

The explainer never adds fields to the public recommendation payload.  It
returns machine ``reason_codes`` keyed by title id; a second function exposes
readable text for offline callers.  Neo4j is read through the existing catalogue
projection, which already contains the person, series, genre and mood relations
needed for a two-hop join against positive user history.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence


EXPLANATION_TEXT = {
    "shared_director": "کارگردان مشترک با یکی از آثار مثبت شما",
    "shared_actor": "بازیگر مشترک با یکی از آثار مثبت شما",
    "shared_voice_actor": "صداپیشهٔ مشترک با یکی از آثار مثبت شما",
    "shared_series": "همان مجموعه با یکی از آثار مثبت شما",
    "shared_genre": "ژانر مشترک با یکی از آثار مثبت شما",
    "shared_mood": "حال‌وهوای مشترک با یکی از آثار مثبت شما",
}


@dataclass(frozen=True, slots=True)
class Explanation:
    code: str
    text: str
    source_title_id: str | None = None


def _value(record: Any, *names: str, default=None):
    for name in names:
        if isinstance(record, Mapping):
            if name in record and record[name] is not None:
                return record[name]
        elif hasattr(record, name):
            value = getattr(record, name)
            if value is not None:
                return value
    return default


def _id(record: Any) -> str | None:
    if isinstance(record, str):
        return record
    value = _value(record, "id", "title_id")
    return None if value is None else str(value)


def _records(records: Any) -> dict[str, Any]:
    if records is None:
        return {}
    if isinstance(records, Mapping):
        return {str(key): value for key, value in records.items()}
    result = {}
    for record in records:
        title = _id(record)
        if title is not None:
            result[title] = record
    return result


def _genres(record: Any) -> set[str]:
    direct = _value(record, "genre_keys")
    if direct is not None:
        return {str(value) for value in direct}
    result = set()
    for genre in _value(record, "feature_genres", "genres", default=[]) or []:
        if isinstance(genre, str):
            result.add(genre)
            continue
        layer = _value(genre, "layer")
        if layer not in (None, "", "genre", "subgenre"):
            continue
        key = _value(genre, "key", "id")
        if key:
            result.add(str(key))
    return result


def _moods(record: Any) -> set[str]:
    direct = _value(record, "mood_keys")
    if direct is not None:
        return {str(value) for value in direct}
    values = _value(record, "moods", default=[]) or []
    if isinstance(values, Mapping):
        return {str(key) for key, value in values.items() if value is not None}
    result = set()
    for mood in values:
        key = _value(mood, "key", "id") if not isinstance(mood, str) else mood
        if key:
            result.add(str(key))
    return result


def _credits(record: Any) -> dict[str, set[str]]:
    direct = _value(record, "creator_ids")
    if direct is not None:
        return {"other": {str(value) for value in direct}}
    result: dict[str, set[str]] = {"director": set(), "actor": set(), "voice_actor": set()}
    for credit in _value(record, "credits", default=[]) or []:
        role = str(_value(credit, "role", default="") or "").lower().replace("-", "_")
        if role in {"director", "directed", "directed_by"}:
            role = "director"
        elif role in {"actor", "acted_in", "cast"}:
            role = "actor"
        elif role in {"voice_actor", "voice_acted_in"}:
            role = "voice_actor"
        person = _value(credit, "person_id", "id", "key")
        if person and role in result:
            result[role].add(str(person))
    return result


def _series(record: Any) -> set[str]:
    direct = _value(record, "series_ids")
    if direct is not None:
        return {str(value) for value in direct}
    result = set()
    for relation in _value(record, "relations", default=[]) or []:
        kind = str(_value(relation, "relation", default="") or "").lower()
        if kind not in {"part_of_series", "in_series", "series"}:
            continue
        target = _value(relation, "target_id", "id", "key")
        if target:
            result.add(str(target))
    return result


def _positive_ids(
    user_id: str,
    positive_title_ids: Iterable[str] | None,
    history_records: Any,
    graph_module: Any,
) -> set[str]:
    if positive_title_ids is not None:
        return {str(value) for value in positive_title_ids}
    records = _records(history_records)
    if records:
        return set(records)
    if graph_module is None:
        from apps.api.interactions import graph as graph_module
    try:
        return {str(value) for value in graph_module.positive_preference_title_ids(str(user_id))}
    except Exception:
        # Explanation is additive.  A graph outage must not turn a successful
        # ranked response into a 503; the service retains its stable fallback
        # genre/mood codes instead.
        return set()


def explain_recommendation_details(
    user_id: str,
    title_ids: Sequence[str],
    *,
    records: Any = None,
    positive_title_ids: Iterable[str] | None = None,
    positive_history: Iterable[str] | None = None,
    history_records: Any = None,
    graph_module: Any = None,
) -> dict[str, list[Explanation]]:
    """Return readable two-hop explanations for each requested title.

    ``records`` is the offline/Test-double path.  With no records, the function
    reads current positive preference IDs and complete Title records from
    Neo4j; the shared-person/series/genre/mood joins are then evaluated against
    those positive titles.  No superseded rating or SHOWN exposure is treated
    as positive evidence because the graph preference reader owns that rule.
    """
    if positive_title_ids is None and positive_history is not None:
        positive_title_ids = positive_history
    catalogue = _records(records)
    positive = _positive_ids(user_id, positive_title_ids, history_records, graph_module)
    if not catalogue and (title_ids or positive):
        # Live Neo4j path: use the established batch projection rather than a
        # second, subtly different relationship schema.
        from apps.api.catalog import repository

        catalogue = repository.titles_by_ids(list(dict.fromkeys([*title_ids, *sorted(positive)])))
    history = _records(history_records)
    for title in positive:
        if title in catalogue and title not in history:
            history[title] = catalogue[title]
    if not history:
        history = {title: catalogue[title] for title in positive if title in catalogue}

    history_genres: set[str] = set()
    history_moods: set[str] = set()
    history_series: set[str] = set()
    history_credits: dict[str, set[str]] = {"director": set(), "actor": set(), "voice_actor": set()}
    # Keep a deterministic source title for each shared relation.  This is the
    # second hop of the explanation: candidate -> shared relation -> positive
    # title, rather than an unsupported generic reason string.
    genre_sources: dict[str, str] = {}
    mood_sources: dict[str, str] = {}
    series_sources: dict[str, str] = {}
    credit_sources: dict[str, dict[str, str]] = {
        "director": {}, "actor": {}, "voice_actor": {},
    }
    for source_id in sorted(history):
        record = history[source_id]
        for key in _genres(record):
            history_genres.add(key)
            genre_sources.setdefault(key, source_id)
        for key in _moods(record):
            history_moods.add(key)
            mood_sources.setdefault(key, source_id)
        for key in _series(record):
            history_series.add(key)
            series_sources.setdefault(key, source_id)
        credits = _credits(record)
        for role in history_credits:
            for person in credits.get(role, set()):
                history_credits[role].add(person)
                credit_sources[role].setdefault(person, source_id)

    result: dict[str, list[Explanation]] = {}
    for title in title_ids:
        title = str(title)
        record = catalogue.get(title)
        if record is None:
            result[title] = []
            continue
        explanations: list[Explanation] = []
        credits = _credits(record)
        for role, code in (
            ("director", "shared_director"),
            ("actor", "shared_actor"),
            ("voice_actor", "shared_voice_actor"),
        ):
            shared = sorted(credits.get(role, set()) & history_credits.get(role, set()))
            if shared:
                source = credit_sources[role].get(shared[0])
                explanations.append(Explanation(
                    code, EXPLANATION_TEXT[code], source_title_id=source
                ))
        shared_series = sorted(_series(record) & history_series)
        if shared_series:
            explanations.append(Explanation(
                "shared_series", EXPLANATION_TEXT["shared_series"],
                source_title_id=series_sources.get(shared_series[0]),
            ))
        shared_genres = sorted(_genres(record) & history_genres)
        if shared_genres:
            key = shared_genres[0]
            explanations.append(Explanation(
                f"shared_genre:{key}", EXPLANATION_TEXT["shared_genre"],
                source_title_id=genre_sources.get(key),
            ))
        shared_moods = sorted(_moods(record) & history_moods)
        if shared_moods:
            key = shared_moods[0]
            explanations.append(Explanation(
                f"shared_mood:{key}", EXPLANATION_TEXT["shared_mood"],
                source_title_id=mood_sources.get(key),
            ))
        result[title] = explanations
    return result


def explain_recommendations(
    user_id: str,
    title_ids: Sequence[str],
    **kwargs,
) -> dict[str, list[str]]:
    """Return stable ``reason_codes`` for the service's existing wire contract."""
    details = explain_recommendation_details(user_id, title_ids, **kwargs)
    return {
        title: list(dict.fromkeys(explanation.code for explanation in explanations))
        for title, explanations in details.items()
    }


__all__ = [
    "EXPLANATION_TEXT", "Explanation", "explain_recommendation_details",
    "explain_recommendations",
]
