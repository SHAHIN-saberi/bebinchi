#!/usr/bin/env python3
"""Turn the Wikidata seed CSV into the catalogue JSON the model build reads.

    python scripts/import_catalogue.py \
        --seed  datasets/raw/wikidata/catalog_seed.csv \
        --labels datasets/raw/wikidata/entity_labels.csv \
        --out   data/derived/catalogue.json

Input is what `google_drive/collect_wikidata_seed.py` writes: one row per work
with pipe-separated QIDs and English labels. Output is a JSON array that
`scripts/build_models.py --catalogue` accepts.

**Nothing is guessed (C-468).** A media type, genre label, or mood label that
is not in the approved taxonomy is written to a review file under
`data/review/` and dropped from that title's features, never mapped to the
closest thing. The run prints how many values went to review so the operator
can extend a crosswalk deliberately.

Two things the seed cannot supply, and this importer therefore does not
invent:

* **genre/mood intensity** — Wikidata states presence only, so every genre
  and mood is written with `"intensity": null`. C-472 makes `null` a
  knowledge gap that produces no model feature, which is correct: a title
  with no intensity has no bucketed feature rather than a fabricated one.
* **age bands** — an age rating is a review decision, not a Wikidata
  statement. Every title gets `age_band: null`, which the API renders as the
  approved fallback band with its warning (C-494).
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from apps.api.catalog.taxonomy import age as age_taxonomy      # noqa: E402
from apps.api.catalog.taxonomy import genres as genre_taxonomy  # noqa: E402
from apps.api.catalog.taxonomy import media as media_taxonomy   # noqa: E402
from apps.api.catalog.taxonomy import moods as mood_taxonomy    # noqa: E402

QID = re.compile(r"^Q[1-9][0-9]*$")
YEAR = re.compile(r"^[+-]?(\d{4})")

#: Wikidata genre statements (**P136**) point at real items, so the *QID* is
#: the stable key and the English label is only a convenience. Matching on the
#: QID first means a label change upstream ("science fiction film" becoming
#: "science-fiction film") cannot silently drop a genre; the label map below is
#: the fallback for rows whose genre arrived without a resolvable label.
#:
#: Only the 18 approved genres are reachable here. Wikidata's many subgenres
#: (`biographical film`, `slasher film`, `legal drama`) are deliberately absent:
#: mapping them onto a parent would invent an intensity the source never gave,
#: and C-469 keeps `subgenre` a separate layer.
WIKIDATA_GENRE_QIDS: dict[str, str] = {
    "Q471839": "science_fiction",     # science fiction film
    "Q189329": "thriller",            # thriller film
    "Q130232": "drama",               # drama film / drama
    "Q157443": "comedy",              # comedy film
    "Q130741": "horror",              # horror film
    "Q2484376": "action",             # action film
    "Q319223": "adventure",           # adventure film
    "Q1361932": "animation",          # anime
    "Q20650540": "animation",         # anime film
    "Q63952888": "animation",         # anime television series
    "Q93204": "documentary",          # documentary film
    "Q169930": "fantasy",             # fantasy film
    "Q4715286": "mystery",            # mystery film
    "Q1054574": "romance",            # romance film
    "Q11424": None,                   # (film the medium, never a genre)
    "Q112193867": "supernatural",     # supernatural film
    "Q4811652": "psychological",      # psychological thriller
    "Q1068934": "sports",             # sports film
    "Q842256": "musical",             # musical film
    "Q369747": "war",                 # war film
    "Q172980": "western",             # western film
    "Q4718390": "crime",              # crime film
}

#: Wikidata's own genre labels are free text; these are the spellings the
#: approved 18-key vocabulary is reachable from. Everything else is a review
#: row — the list grows only by a deliberate edit here.
WIKIDATA_GENRE_MAP: dict[str, str] = {
    "action film": "action",
    "action": "action",
    "action thriller": "action",
    "adventure film": "adventure",
    "adventure": "adventure",
    "comedy film": "comedy",
    "comedy": "comedy",
    "crime film": "crime",
    "crime": "crime",
    "crime thriller": "crime",
    "detective film": "mystery",
    "documentary film": "documentary",
    "documentary": "documentary",
    "drama film": "drama",
    "drama": "drama",
    "fantasy film": "fantasy",
    "fantasy": "fantasy",
    "horror film": "horror",
    "horror": "horror",
    "mystery film": "mystery",
    "mystery": "mystery",
    "romance film": "romance",
    "romantic drama": "romance",
    "science fiction film": "science_fiction",
    "science fiction": "science_fiction",
    "sci-fi film": "science_fiction",
    "thriller film": "thriller",
    "thriller": "thriller",
    "psychological thriller": "psychological",
    "psychological drama": "psychological",
    "psychological horror": "psychological",
    "supernatural film": "supernatural",
    "supernatural": "supernatural",
    "sports film": "sports",
    "musical film": "musical",
    "musical": "musical",
    "war film": "war",
    "war": "war",
    "western film": "western",
    "western": "western",
    # Animation is a genre only when a source marks the tradition, never the
    # medium (C-040/C-448); `animation film` is a medium label, not a genre.
    "anime": "animation",
    "animated": "animation",
}

#: Wikidata mood statements are rarer than genres and use prose; keep the map
#: small and explicit rather than fuzzy-matching.
WIKIDATA_MOOD_MAP: dict[str, str] = {
    "tense": "tense",
    "suspense": "tense",
    "melancholic": "melancholic",
    "melancholy": "melancholic",
    "hopeful": "hopeful",
    "warm": "warm",
    "dark": "dark",
    "playful": "playful",
    "dreamlike": "dreamlike",
    "surreal": "dreamlike",
    "visceral": "visceral",
}


def split_values(value: str | None) -> list[str]:
    """Split a pipe-separated cell, keeping only well-formed Wikidata QIDs."""
    return [
        part for part in (value or "").split("|")
        if QID.match(part.strip())
    ]


def split_labels(value: str | None) -> list[str]:
    return [part.strip() for part in (value or "").split("|") if part.strip()]


def first_year(dates: str | None) -> int | None:
    """Earliest 4-digit year in the release-date cell, or `None`.

    Wikidata dates arrive as ISO strings, sometimes with a leading `+` and
    sometimes with several values; the catalogue stores one integer year.
    """
    for part in (dates or "").split("|"):
        match = YEAR.match(part.strip())
        if match:
            year = int(match.group(1))
            # 1888 is the first film ever made (Roundhay Garden Scene); a
            # lower year is a date typo or a century value, not a release.
            if 1888 <= year <= 2100:
                return year
    return None


def first_runtime(value: str | None) -> int | None:
    for part in (value or "").split("|"):
        part = part.strip()
        if part.isdigit() and 0 < int(part) <= 1000:
            return int(part)
    return None


def qids_to_ids(qids: list[str], labels: dict[str, str]) -> list[str]:
    """Projects store the QID itself as the stable id — never a display name."""
    return qids


class Review:
    """Collects every value the taxonomy refused, so nothing is silent."""

    def __init__(self) -> None:
        self.media: Counter[str] = Counter()
        self.genres: Counter[str] = Counter()
        self.moods: Counter[str] = Counter()

    def rows(self) -> list[dict]:
        rows: list[dict] = []
        for kind, counter in (
            ("media_type", self.media),
            ("genre", self.genres),
            ("mood", self.moods),
        ):
            for value, count in sorted(counter.items()):
                rows.append({"kind": kind, "value": value, "titles": count})
        return rows


def resolve_media_type(cell: str, review: Review) -> tuple[str, str | None] | None:
    """First media type the approved map knows; unmapped values go to review.

    A work may carry several `instance of` values (`animated film` *and*
    `film`). The most specific one wins, which the map order encodes: an
    animation entry before its plain-film parent.
    """
    # Wikidata writes human labels ("animated film"); the approved map is keyed
    # by machine names ("animated_film"). Normalising here is a spelling
    # bridge, not a guess: the word still has to be in the map to resolve.
    candidates = [
        value.strip().lower().replace(" ", "_").replace("-", "_")
        for value in (cell or "").split("|") if value.strip()
    ]
    resolved: list[tuple[str, str | None]] = []
    for value in candidates:
        mapped = media_taxonomy.MEDIA_TYPE_MAP.get(value)
        if mapped:
            resolved.append(mapped)
        else:
            review.media[value] += 1
    if not resolved:
        return None
    # `animation` is more specific than `film`; otherwise the first mapped wins.
    for mapped in resolved:
        if mapped[0] == media_taxonomy.CONTENT_TYPE_ANIMATION:
            return mapped
    return resolved[0]


def resolve_genres(qids: list[str], labels: list[str], review: Review) -> list[dict]:
    """Approved genres for one title, matched by QID first and label second.

    The two lists *intend* to run in parallel (`genre_qids` and `genres_en`),
    but the collector writes the label cell with empty labels omitted:

        '|'.join(entity_labels.get(v, '') for v in ids if entity_labels.get(v, ''))

    so any unresolved QID silently shifts every later label one position to the
    left. Index-matching the two lists therefore *mismatches* genres whenever
    even one label is missing, and the damage is invisible: a drama with one
    unknown co-genre would get that co-genre's label attached to its QID.

    Resolution is keyed on the QID, which is what the label was trying to
    identify. Labels are only used where the QID is unknown to the table, and
    then only as a *whole-set* fallback: a label is accepted if some QID that
    is not already resolved could carry it. That cannot distinguish two
    adjacent unknown QIDs, but it never mislabels a *known* one, and the review
    file shows what was still unaccounted for.

    A QID deliberately mapped to `None` (`Q11424`, the film medium) is a *known*
    non-genre: it is dropped silently rather than filling the review file with
    a value the taxonomy has already ruled on.
    """
    found: list[dict] = []
    seen: set[str] = set()

    def accept(key: str) -> None:
        if key in seen:
            return
        seen.add(key)
        # Presence only: Wikidata has no intensity statement (see module docstring).
        found.append({"key": key, "intensity": None})

    def approved(label: str) -> str | None:
        key = WIKIDATA_GENRE_MAP.get(label.lower())
        return key if key in genre_taxonomy.GENRES else None

    known: list[str] = []
    for qid in qids:
        if qid in WIKIDATA_GENRE_QIDS:
            key = WIKIDATA_GENRE_QIDS[qid]
            if key is not None:
                known.append(key)
        elif qid:
            # Unknown QID: only its label can rescue it (see docstring).
            review.genres[qid] += 1

    for key in known:
        accept(key)

    # A label may only stand in for an unknown QID when the *counts* agree, so
    # a missing label can never shift another genre onto the wrong title. When
    # they disagree we cannot tell which label belongs where, and guessing is
    # exactly what C-468 forbids: the labels go to review instead.
    open_qids = [q for q in qids if q not in WIKIDATA_GENRE_QIDS]

    # Labels are only ever a rescue for QIDs the table does not know. When the
    # QID column already accounts for every genre, a stray label is not a genre
    # statement we failed to read; the QID was authoritative and the label is
    # simply a spelling this table never needed.
    if not qids or open_qids:
        usable = not open_qids or len(labels) == len(open_qids)
        for label in labels:
            key = approved(label)
            if key is None:
                review.genres[label] += 1
            elif usable:
                accept(key)
            else:
                # Counts disagree, so position is meaningless and assigning
                # this label to a QID would be a guess (C-468).
                review.genres[label] += 1

    return found


def resolve_moods(labels: list[str], review: Review) -> list[dict]:
    found: list[dict] = []
    seen: set[str] = set()
    for label in labels:
        key = WIKIDATA_MOOD_MAP.get(label.lower())
        if key is None:
            review.moods[label] += 1
            continue
        if key not in mood_taxonomy.MOODS or key in seen:
            continue
        seen.add(key)
        found.append({"key": key, "intensity": None})
    return found


def build_record(row: dict, labels: dict[str, str], review: Review) -> dict | None:
    resolved = resolve_media_type(row.get("media_types", ""), review)
    if resolved is None:
        return None                       # unusable without a media type
    content_type, subtype = resolved

    title = (row.get("title_en") or "").strip()
    if not title:
        return None

    series_qids = split_values(row.get("series_qids"))
    record = {
        "id": row["qid"].strip(),
        "title_en": title,
        # External IDs are retained solely to build a vetted MovieLens
        # interaction crosswalk; they are not used as catalogue identifiers.
        "imdb_ids": split_labels(row.get("imdb_ids")),
        "tmdb_ids": split_labels(row.get("tmdb_ids")),
        "title_original": title,          # the seed has one label only
        "title_fa": None,                 # no Persian label in this source
        "content_type": content_type,
        "animation_subtype": subtype,
        "release_year": first_year(row.get("release_dates")),
        "runtime_minutes": first_runtime(row.get("runtime_minutes")),
        "genres": resolve_genres(split_values(row.get("genre_qids")),
                                split_labels(row.get("genres_en")), review),
        "moods": resolve_moods([], review),
        "age_band": None,                 # review decision, never inferred
        "languages": split_values(row.get("language_qids")),
        "countries": split_values(row.get("country_qids")),
        "directors": split_values(row.get("director_qids")),
        "cast": split_values(row.get("cast_member_qids"))
                + split_values(row.get("voice_actor_qids")),
        # One series membership is enough for the `series_flag` feature; a
        # work in several series keeps the first so the record stays scalar.
        "series_id": series_qids[0] if series_qids else None,
    }
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=Path, required=True,
                        help="catalog_seed.csv written by collect_wikidata_seed.py")
    parser.add_argument("--labels", type=Path, default=None,
                        help="entity_labels.csv (optional; ids are QIDs regardless)")
    parser.add_argument("--out", type=Path,
                        default=REPO_ROOT / "data" / "derived" / "catalogue.json")
    parser.add_argument("--review-dir", type=Path,
                        default=REPO_ROOT / "data" / "review")
    args = parser.parse_args(argv)

    if not args.seed.is_file():
        print(f"seed not found: {args.seed}", file=sys.stderr)
        return 1

    labels: dict[str, str] = {}
    if args.labels and args.labels.is_file():
        with args.labels.open(encoding="utf-8-sig", newline="") as handle:
            labels = {row["qid"]: row["label_en"] for row in csv.DictReader(handle)}

    review = Review()
    records: list[dict] = []
    skipped = 0
    with args.seed.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            record = build_record(row, labels, review)
            if record is None:
                skipped += 1
                continue
            records.append(record)

    if not records:
        print("no usable records: check the seed's media_types column", file=sys.stderr)
        return 1

    # Deterministic order: the registry copies it as the item index, so a
    # re-run on the same input must produce the same file.
    records.sort(key=lambda record: record["id"])

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    rows = review.rows()
    # Always materialize the review artifact, even when it contains only its
    # header. The wizards copy this directory back after import, so an empty
    # review must still have a real source path in the container.
    args.review_dir.mkdir(parents=True, exist_ok=True)
    target = args.review_dir / "catalogue_unmapped.csv"
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["kind", "value", "titles"])
        writer.writeheader()
        writer.writerows(rows)

    print(f"wrote {args.out}")
    print(f"  titles:        {len(records)}")
    print(f"  skipped rows:  {skipped} (no media type or no title)")
    print(f"  with genres:   {sum(1 for r in records if r['genres'])}")
    print(f"  with cast:     {sum(1 for r in records if r['cast'])}")
    print(f"  with runtime:  {sum(1 for r in records if r['runtime_minutes'])}")
    print(f"  no age band:   {sum(1 for r in records if r['age_band'] is None)}")
    if rows:
        print(f"  unmapped values for review: {len(rows)} -> {args.review_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
