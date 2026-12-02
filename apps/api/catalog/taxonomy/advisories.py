"""Eight content advisories with three-state presence (C-493).

`unknown` is a real answer and is rendered as such. Advisories are never
model features in V1 and are never collapsed to a boolean.
"""

from __future__ import annotations

ADVISORIES: dict[str, str] = {
    "violence": "خشونت",
    "gore": "خون و جراحت",
    "fear": "ترس و دلهره",
    "substances": "مواد و مشروبات",
    "sexuality": "محتوای جنسی",
    "language": "گفتار نامناسب",
    "distress": "آزار و رنج",
    "flashing": "نور و تصویر آزاردهنده",
}

ADVISORY_PRESENCE = ("present", "absent", "unknown")
ADVISORY_SEVERITY_RANGE = (0, 4)

#: Persian presence words; `unknown` is deliberate, never blank (§16.8).
PRESENCE_LABELS = {"present": "دارد", "absent": "ندارد", "unknown": "نامشخص"}


def severity_valid(presence: str, severity: int | None) -> bool:
    """Severity exists only for `present`, and only in 0-4 (C-493)."""
    if presence != "present":
        return severity is None
    return severity is not None and 0 <= severity <= 4
