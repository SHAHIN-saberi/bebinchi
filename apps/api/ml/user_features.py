"""Live user profile for ranking: positive genres, moods, age (§16.12).

The stage-2 head needs the *user's* side of two features, and the API cannot
wait for the next training run to answer:

* `genre_overlap` — Jaccard between the user's positively-rated genre set and
  the title's genre keys;
* `mood_alignment` — `1 − mean |Δ|/10` over shared moods.

Both are read from what the user has already told us: ratings first, because a
rating is an opinion, then the positive behavioural events (liked, saved,
completed, watched) as weaker evidence. Anything negative removes a genre from
the positive set — a title the user disliked must not make its genre look
liked.

The mood intensities are a compromise that is written down rather than hidden:
titles carry 0–10 mood intensities (§16.6), users do not rate moods directly.
A user's mood value for a mood they have engaged with is the **mean of the
shared Stage-2 bucket values across their engaged titles**, rounded to an
integer, so `mood_alignment` measures "how much of this mood do the user's own
titles carry" rather than an invented preference.  The same conversion is used
by offline training and evaluation.

Everything here is a single graph round-trip; a failure degrades the two
features to neutral (`0.0`) rather than failing the recommendation request,
because a popularity-ordered list is better than a 503.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .mood_features import average_moods, title_moods

logger = logging.getLogger("bbchi")

#: Engagement events that count as positive evidence for genre overlap.
POSITIVE_EVENTS = ("CLICKED", "WATCH_STARTED", "COMPLETED", "SAVED", "LIKED")
NEGATIVE_EVENTS = ("DISLIKED", "SKIPPED")
RATING_POSITIVE = 6          # §16.7: value ≥ 6 is a positive example
RATING_NEGATIVE = 4          # value ≤ 4 is a negative example


@dataclass(slots=True)
class UserTaste:
    genres: list[str] = field(default_factory=list)
    moods: dict[str, int] = field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not self.genres and not self.moods


_TASTE_QUERY = """
MATCH (u:User {id: $user_id})
OPTIONAL MATCH (u)-[:SUBMITTED]->(r:Rating)-[:FOR]->(rt:Title)
WITH u, collect({title: rt, value: r.value,
                 superseded: r.superseded_at_utc}) AS ratings
OPTIONAL MATCH (u)-[:PERFORMED]->(e:InteractionEvent)-[:ABOUT]->(et:Title)
RETURN ratings, collect({title: et, event: e.event_type}) AS events
"""

_MOOD_QUERY = """
MATCH (t:Title) WHERE t.id IN $title_ids
MATCH (t)-[hm:HAS_MOOD]->(m:Mood)
RETURN t.id AS title_id, m.key AS mood, hm.intensity AS intensity
"""

_GENRE_QUERY = """
MATCH (t:Title) WHERE t.id IN $title_ids
MATCH (t)-[hg:HAS_GENRE|HAS_SUBGENRE]->(g)
RETURN t.id AS title_id, g.key AS genre
"""


def _node_id(node) -> str | None:
    """Neo4j returns a node object or `None`; only the id travels onward."""
    if node is None:
        return None
    try:
        return str(node.get("id"))
    except AttributeError:                       # pragma: no cover - defensive
        return None


def build_taste(user_id: str, graph_module=None) -> UserTaste:
    """Read the user's positive genres and mood intensities from the graph."""
    if graph_module is None:
        from apps.api.interactions import graph as _graph

        graph_module = _graph

    try:
        with graph_module._driver_session() as session:
            record = session.run(
                _TASTE_QUERY,
                user_id=str(user_id),
            ).single()
            if record is None:
                return UserTaste()

            positive: dict[str, None] = {}
            negative: dict[str, None] = {}
            for row in record["ratings"] or []:
                # Rating history is audit data, not current preference.  Keep
                # the query's OPTIONAL MATCH from dropping users with no
                # ratings, then apply the current-rating rule explicitly.
                if row.get("superseded") is not None:
                    continue
                title_id = _node_id(row.get("title"))
                value = row.get("value")
                if title_id is None or value is None:
                    continue
                if value >= RATING_POSITIVE:
                    positive[title_id] = None
                elif value <= RATING_NEGATIVE:
                    negative[title_id] = None

            for row in record["events"] or []:
                title_id = _node_id(row.get("title"))
                kind = row.get("event")
                if title_id is None or kind not in POSITIVE_EVENTS + NEGATIVE_EVENTS:
                    continue  # SHOWN is exposure history, not taste evidence
                if kind in NEGATIVE_EVENTS:
                    negative[title_id] = None
                else:
                    positive[title_id] = None

            for title_id in negative:
                positive.pop(title_id, None)

            if not positive:
                return UserTaste()

            title_ids = list(positive)
            genres = {
                row["genre"] for row in session.run(_GENRE_QUERY, title_ids=title_ids)
                if row.get("genre")
            }
            by_title: dict[str, dict[str, int]] = {}
            for row in session.run(_MOOD_QUERY, title_ids=title_ids):
                title_id = row.get("title_id")
                mood = row.get("mood")
                value = title_moods([{
                    "key": mood,
                    "intensity": row.get("intensity"),
                }])
                if title_id and value:
                    by_title.setdefault(title_id, {}).update(value)

            return UserTaste(
                genres=sorted(genres),
                moods=average_moods(by_title.values()),
            )
    except Exception:                            # pragma: no cover - graph down
        logger.warning("user_taste_unavailable", exc_info=True)
        return UserTaste()


def neutral(taste: UserTaste | None) -> UserTaste:
    """The value the reranker receives when taste is unknown."""
    return taste if taste is not None else UserTaste()
