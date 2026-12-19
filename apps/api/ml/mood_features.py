"""Shared mood values for Stage-2 training, evaluation, and serving.

Stage 1 stores moods as ``mood:<key>:<bucket>`` features.  Stage 2 uses the
representative value of that same bucket rather than silently substituting a
constant for every title.  This module is deliberately dependency-free so the
CLI and the API cannot drift into different feature definitions.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Iterable, Mapping

from apps.api.catalog.taxonomy.age import intensity_bucket

MOOD_CENTRES = {"low": 2, "mid": 5, "high": 8, "top": 10}


def mood_bucket_value(bucket: str | None) -> int | None:
    """Return the representative value for a Stage-1 mood bucket."""
    return MOOD_CENTRES.get(bucket) if bucket else None


def mood_value(intensity: int | None) -> int | None:
    """Return the Stage-2 value represented by a 0–10 intensity.

    Zero and unknown values have no model feature and therefore no Stage-2
    value.  Valid values use the bucket centres already used by
    ``scripts/train_stage2.py`` (2, 5, 8, 10).
    """
    if intensity is None:
        return None
    try:
        numeric = int(intensity)
    except (TypeError, ValueError):
        return None
    return mood_bucket_value(intensity_bucket(numeric))


def moods_from_features(features: Iterable[str] | None) -> dict[str, int]:
    """Decode the exact ``mood:<key>:<bucket>`` strings used by Stage 1.

    This is the training-side counterpart of :func:`title_moods`; keeping the
    parser here prevents the trainer and server from maintaining separate
    bucket-centre tables.
    """
    values: dict[str, int] = {}
    for feature in features or ():
        parts = str(feature).split(":")
        if len(parts) != 3 or parts[0] != "mood" or not parts[1]:
            continue
        value = mood_bucket_value(parts[2])
        if value is not None:
            values[parts[1]] = value
    return values


def title_moods(moods: Iterable | None) -> dict[str, int]:
    """Convert title mood links/mappings to the shared Stage-2 values."""
    values: dict[str, int] = {}
    for mood in moods or ():
        if isinstance(mood, Mapping):
            key = mood.get("key")
            intensity = mood.get("intensity")
        else:
            key = getattr(mood, "key", None)
            intensity = getattr(mood, "intensity", None)
        value = mood_value(intensity)
        if key and value is not None:
            values[str(key)] = value
    return values


def average_moods(title_values: Iterable[Mapping[str, int]]) -> dict[str, int]:
    """Average each mood over the engaged titles that actually carry it."""
    values: dict[str, list[int]] = defaultdict(list)
    for mapping in title_values:
        for key, value in mapping.items():
            if value is not None:
                values[key].append(value)
    return {
        key: round(sum(items) / len(items))
        for key, items in values.items()
        if items
    }
