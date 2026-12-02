"""The approved content vocabulary, split by concern (§16.6, §16.8).

Modules:

* `media`      — media-type mapping table (C-468)
* `genres`     — 18 genres, crosswalks, facets (C-469, C-470)
* `moods`      — 8 moods and the intensity anchors (C-471)
* `advisories` — 8 advisories, presence, severity (C-493)
* `age`        — bands, floor grouping, chosen-record precedence (C-494)

Importers and API serializers both read these modules, so a value can never
be spelled one way on the way in and another way on the way out.
"""

from . import advisories, age, genres, media, moods  # noqa: F401

__all__ = ["advisories", "age", "genres", "media", "moods"]
