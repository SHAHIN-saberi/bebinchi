"""Interaction models — SQLite holds nothing for events §16.5.

Events, ratings and exposures are `:InteractionEvent`, `:Rating` and
`:Exposure` nodes in Neo4j; the SQLite schema in §16.5 is closed to
accounts, comments, and management records. What lives here is the
**vocabulary**: the eight approved event types and their weights, imported by
`ml/data/registry.py` so the weight table has exactly one definition.
"""

from __future__ import annotations

#: §16.7 / C-474. The order is the display order of the event dictionary.
EVENT_WEIGHTS: dict[str, float] = {
    "SHOWN": 0.0,
    "CLICKED": 0.5,
    "WATCH_STARTED": 1.0,
    "COMPLETED": 1.5,
    "SAVED": 2.0,
    "SKIPPED": -0.5,
    "LIKED": 3.0,
    "DISLIKED": -3.0,
}

SURFACES = ("recommendations", "catalog")

#: The four clock fields every event carries (C-476).
CLOCK_FIELDS = ("created_at_utc", "local_date", "local_time", "utc_offset_minutes")
