"""Eight moods and the 0-10 intensity anchors (C-471, C-472).

The scale is ordinal. `0` is an assessment of absence, `null` is a gap in
our knowledge; only the latter is silently dropped from model features.
"""

from __future__ import annotations

MOODS: dict[str, str] = {
    "tense": "تنش",
    "melancholic": "مالیخولیایی",
    "hopeful": "امیدوار",
    "warm": "گرم و صمیمی",
    "dark": "تاریک",
    "playful": "بازیگوش",
    "dreamlike": "رؤیاگون",
    "visceral": "تکان‌دهنده",
}

