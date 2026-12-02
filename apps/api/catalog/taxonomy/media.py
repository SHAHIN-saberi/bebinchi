"""Media-type mapping (C-468): native source value to project type.

Every permitted source value appears exactly once. A native value that is
missing here goes to `data/review/media_type_review.csv` and is never guessed.
"""

from __future__ import annotations

CONTENT_TYPE_FILM = "film"
CONTENT_TYPE_SERIES = "series"
CONTENT_TYPE_ANIMATION = "animation"
CONTENT_TYPES = (CONTENT_TYPE_FILM, CONTENT_TYPE_SERIES, CONTENT_TYPE_ANIMATION)

ANIMATION_SUBTYPE_FEATURE = "feature"
ANIMATION_SUBTYPE_SERIES = "series"
ANIMATION_SUBTYPES = (ANIMATION_SUBTYPE_FEATURE, ANIMATION_SUBTYPE_SERIES)

#: Native source value -> (content_type, animation_subtype). Anything absent is
#: routed to the review queue, never guessed (C-468).
MEDIA_TYPE_MAP: dict[str, tuple[str, str | None]] = {
    # Wikidata snapshot 2026-10-19
    "film": (CONTENT_TYPE_FILM, None),
    "short_film": (CONTENT_TYPE_FILM, None),
    "television_film": (CONTENT_TYPE_FILM, None),
    "miniseries": (CONTENT_TYPE_SERIES, None),
    "television_series": (CONTENT_TYPE_SERIES, None),
    "animated_film": (CONTENT_TYPE_ANIMATION, ANIMATION_SUBTYPE_FEATURE),
    "anime_film": (CONTENT_TYPE_ANIMATION, ANIMATION_SUBTYPE_FEATURE),
    "animated_series": (CONTENT_TYPE_ANIMATION, ANIMATION_SUBTYPE_SERIES),
    "anime_television_series": (CONTENT_TYPE_ANIMATION, ANIMATION_SUBTYPE_SERIES),
    # TVmaze show types
    "scripted": (CONTENT_TYPE_SERIES, None),
    "documentary": (CONTENT_TYPE_SERIES, None),
    "reality": (CONTENT_TYPE_SERIES, None),
    "talk show": (CONTENT_TYPE_SERIES, None),
    "news": (CONTENT_TYPE_SERIES, None),
    "animation": (CONTENT_TYPE_ANIMATION, ANIMATION_SUBTYPE_SERIES),
}

#: Provenance-only labels that must never become a project genre (C-448/C-505).
PROVENANCE_ONLY_GENRES = frozenset({"anime"})

