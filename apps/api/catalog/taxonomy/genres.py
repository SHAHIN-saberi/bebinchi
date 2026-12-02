"""Genre and subgenre vocabulary plus the source crosswalks (C-469).

Three layers stay strictly separate: `genre`, `subgenre`, and `audience`.
An anime audience tag is never promoted to a genre, and `animation` is only a
genre when a source marks the animation *tradition*, never the medium.
"""

from __future__ import annotations

GENRES: dict[str, str] = {
    "action": "اکشن",
    "adventure": "ماجراجویی",
    "animation": "انیمیشن",
    "comedy": "کمدی",
    "crime": "جنایی",
    "documentary": "مستند",
    "drama": "درام",
    "fantasy": "فانتزی",
    "horror": "ترسناک",
    "mystery": "معمایی",
    "romance": "عاشقانه",
    "science_fiction": "علمی‑تخیلی",
    "thriller": "هیجانی",
    "supernatural": "فراطبیعی",
    "psychological": "روان‌شناختی",
    "sports": "ورزشی",
    "musical": "موزیکال",
    "war": "جنگی",
    "western": "وسترن",
}

#: The 18-item core is the approved list; `animation` is allowed as a genre
#: only when independently marked, never derived from the medium (C-040).
CORE_GENRE_COUNT = 18

#: MovieLens genre strings -> project genre keys (C-469). `Animation` is
#: dropped for animation-type titles by the importer, not here.
MOVIELENS_GENRE_MAP: dict[str, str] = {
    "Action": "action",
    "Adventure": "adventure",
    "Animation": "animation",
    "Children": "family",            # optional discovery facet, see FACETS
    "Comedy": "comedy",
    "Crime": "crime",
    "Documentary": "documentary",
    "Drama": "drama",
    "Fantasy": "fantasy",
    "Film-Noir": "noir",             # optional facet
    "Horror": "horror",
    "Musical": "musical",
    "Mystery": "mystery",
    "Romance": "romance",
    "Sci-Fi": "science_fiction",
    "Thriller": "thriller",
    "War": "war",
    "Western": "western",
    # `IMAX` is a format, not a genre: recorded as unmapped (C-469).
}

#: Anime dataset genre strings -> (project key, layer). `audience` is a facet,
#: never a genre (C-469/C-505).
ANIME_GENRE_MAP: dict[str, tuple[str, str]] = {
    "Action": ("action", "genre"),
    "Adventure": ("adventure", "genre"),
    "Comedy": ("comedy", "genre"),
    "Drama": ("drama", "genre"),
    "Fantasy": ("fantasy", "genre"),
    "Horror": ("horror", "genre"),
    "Mystery": ("mystery", "genre"),
    "Romance": ("romance", "genre"),
    "Sci-Fi": ("science_fiction", "genre"),
    "Slice of Life": ("slice_of_life", "subgenre"),
    "Sports": ("sports", "genre"),
    "Supernatural": ("supernatural", "genre"),
    "Military": ("military", "subgenre"),
    "Music": ("musical", "genre"),
    "Mecha": ("mecha", "subgenre"),
    "Space": ("space", "subgenre"),
    "Psychological": ("psychological", "genre"),
    "Thriller": ("thriller", "genre"),
    "Martial Arts": ("martial_arts", "subgenre"),
    # Audience tags (never genres):
    "Shounen": ("shounen", "audience"),
    "Seinen": ("seinen", "audience"),
    "Shoujo": ("shoujo", "audience"),
    "Josei": ("josei", "audience"),
    "Kids": ("kids", "audience"),
}

#: Optional discovery facets — browsable, but not part of the 18 core genres.
FACETS: dict[str, str] = {
    "family": "خانوادگی",
    "noir": "نوآر",
    "historical": "تاریخی",
    "biographical": "زندگی‌نامه‌ای",
}

#: Explicitly rejected anime labels, kept so the review file can explain why.
REJECTED_ANIME_LABELS = frozenset({"Hentai", "Ecchi", "Yaoi", "Yuri", "Game", "Parody",
                                   "School", "Demons", "Magic", "Super Power"})

SUBGENRE_LABELS: dict[str, str] = {
    "slice_of_life": "برش زندگی",
    "military": "نظامی",
    "mecha": "مکا",
    "space": "فضایی",
    "martial_arts": "هنرهای رزمی",
    "historical": "تاریخی",
}

#: Audience facet labels — browsable, never a genre and never a model feature.
AUDIENCE_LABELS: dict[str, str] = {
    "shounen": "شونن",
    "seinen": "سینن",
    "shoujo": "شوجو",
    "josei": "جوسی",
    "kids": "کودکان",
}


def all_labels() -> dict[str, str]:
    """One lookup for every genre-family label the UI can print."""
    merged: dict[str, str] = {}
    merged.update(GENRES)
    merged.update(FACETS)
    merged.update(SUBGENRE_LABELS)
    merged.update(AUDIENCE_LABELS)
    return merged


def layer_for(key: str) -> str | None:
    """Which layer a key belongs to, or `None` when it is not approved."""
    if key in GENRES:
        return "genre"
    if key in FACETS or key in SUBGENRE_LABELS:
        return "subgenre"
    if key in AUDIENCE_LABELS:
        return "audience"
    return None
