"""Age bands, floor grouping, and record precedence (C-057-C-059, C-494).

A missing age is never rendered as an empty badge: the API returns the
fallback band plus the approved warning sentence.
"""

from __future__ import annotations

# --------------------------------------------------------------------------
# Age suitability (C-055–C-069, C-494–C-496)
# --------------------------------------------------------------------------
AGE_BANDS = ("0+", "6+", "12+", "16+", "18+")
FALLBACK_BAND = "12+"
FALLBACK_WARNING = "ممکن است رده‌بندی سنی دقیق نباشد"


def band_for_age(age: int | None) -> str | None:
    """Floor grouping by the greatest cutoff ≤ age (C-059)."""
    if age is None:
        return None
    if age < 0:
        return None
    if age <= 5:
        return "0+"
    if age <= 11:
        return "6+"
    if age <= 15:
        return "12+"
    if age <= 17:
        return "16+"
    return "18+"


#: §16.12 user feature: `age_user:<bucket>` when the account has an age.
USER_AGE_BUCKETS = ("13-17", "18-24", "25-34", "35-44", "45+")


def age_user_bucket(age: int | None) -> str | None:
    """The stage-1 user feature for an age, or `None` when unset (C-478).

    The five buckets are the approved ones and are *not* the display age bands:
    a 17-year-old is `13-17` here and `16+` for the age gate, and the two must
    not be conflated.
    """
    if age is None:
        return None
    if 13 <= age <= 17:
        return "13-17"
    if 18 <= age <= 24:
        return "18-24"
    if 25 <= age <= 34:
        return "25-34"
    if 35 <= age <= 44:
        return "35-44"
    if age >= 45:
        return "45+"
    return None                       # below the approved registration floor


def is_missing_intensity(intensity) -> bool:
    """Return whether an intensity is unknown rather than an assessed zero.

    JSON/CSV exports variously represent an unknown value as ``None`` or an
    empty string.  Both are missing; numeric zero is deliberately *not*
    missing because it is an explicit assessment (C-009/C-472).
    """
    return intensity is None or (
        isinstance(intensity, str) and not intensity.strip()
    )


def intensity_bucket(intensity: int | float | str | None) -> str | None:
    """Model bucket for a 1–10 intensity; 0 and unknown produce no feature.

    Catalogue JSON and offline CSV inputs can contain numeric strings.  Keep
    coercion here, next to the single bucket definition, so Stage-1, Stage-2,
    and the live runtime all make the same zero/null decision.
    """
    if is_missing_intensity(intensity):
        return None
    try:
        value = float(intensity)
    except (TypeError, ValueError):
        return None
    if value != value or value in (float("inf"), float("-inf")) or value <= 0:
        return None
    if value <= 3:
        return "low"
    if value <= 6:
        return "mid"
    if value <= 9:
        return "high"
    return "top"

#: Chosen-record precedence for the title-level summary (C-494). The first
#: entry that exists wins; ties inside one authority go to the newest
#: `source_version`. `internal` is an authority value, not a region.
AUTHORITY_PRECEDENCE = ("internal", "origin_country", "mpa", "bbfc", "acb", "eirin")
AUTHORITIES = ("internal", "tajikistan", "mpa", "bbfc", "acb", "eirin")
AGE_REVIEW_DATE = "2026-12-01"


def choose_record(records, origin_country: str | None):
    """Pick the title-level age record from `(authority, region, version)` rows.

    `records` is an iterable of mappings with `authority`, `region`, and
    `source_version`. Nothing is inferred: when no record matches, the caller
    applies the fallback band and the fallback flag, which is a visible state.
    """
    best = None
    rank = {name: index for index, name in enumerate(AUTHORITY_PRECEDENCE)}
    for record in records:
        authority = record["authority"]
        if authority == "internal":
            key = ("internal",)
        elif origin_country and record.get("region") == origin_country:
            key = ("origin_country",)
        else:
            key = (authority,)
        order = rank.get(key[0], len(AUTHORITY_PRECEDENCE))
        sort_key = (order, _negative_version(record.get("source_version")))
        if best is None or sort_key < best[0]:
            best = (sort_key, record)
    return None if best is None else best[1]


def _negative_version(value) -> tuple:
    """Newest-first ordering for an ISO date/version string; missing sorts last."""
    if not value:
        return (1, "")
    return (0, tuple(-ord(ch) for ch in str(value)))


def is_stale(source_version: str | None, review_date: str = AGE_REVIEW_DATE) -> bool:
    """True when a crosswalk row predates the project review date (C-494)."""
    if not source_version:
        return True
    return str(source_version) < review_date
