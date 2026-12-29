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
from datetime import datetime, timezone
import re
import sys
import uuid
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
        part.strip() for part in (value or "").split("|")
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


# C-512: canonical catalogue IDs are deterministic UUIDv5 values.  The
# source-qualified URN keeps titles and people in the Wikidata namespace while
# the QID itself remains an ExternalAlias, never the API identifier.
CATALOG_ID_NAMESPACE = uuid.NAMESPACE_URL
_STANDALONE_IDS: dict[str, str] = {}


def _is_uuid(value: object) -> bool:
    """Return whether *value* is a lowercase RFC 4122 UUID string."""
    try:
        parsed = uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return False
    return str(parsed) == str(value).lower()


def canonical_id(source_id: str) -> str:
    """Return the stable UUIDv5 for a source-qualified Wikidata identifier."""
    return str(uuid.uuid5(CATALOG_ID_NAMESPACE, f"urn:wikidata:{source_id}"))


def qids_to_ids(
    qids: list[str], labels: dict[str, str], id_map: dict[str, str] | None = None,
) -> list[str]:
    """Return deterministic UUIDv5 IDs, retaining the old call signature.

    ``labels`` is retained for compatibility with the old crosswalk caller;
    labels are display values and are never used as identifiers.  An explicit
    map is updated with the canonical values, including when it contains a
    legacy random UUID, so an old map cannot defeat determinism.
    """
    del labels
    mapping = id_map if id_map is not None else _STANDALONE_IDS
    return [_new_id(mapping, qid) for qid in qids]


def _new_id(mapping: dict[str, str] | None, source_id: str) -> str:
    """Allocate and retain the canonical UUIDv5 for a source entity.

    Mutating a supplied map is intentional: a title and a series reference,
    or several credits to one person, must use the same value.  Existing
    values are replaced when necessary so legacy UUIDv4 maps migrate to the
    deterministic contract instead of being reused.
    """
    target = mapping if mapping is not None else _STANDALONE_IDS
    allocated = canonical_id(source_id)
    target[source_id] = allocated
    return allocated


class Review:
    """Collects every value the taxonomy refused, so nothing is silent."""

    def __init__(self) -> None:
        self.media: Counter[str] = Counter()
        self.genres: Counter[str] = Counter()
        self.moods: Counter[str] = Counter()
        self.media_details: list[dict] = []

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

    def media_review(self, row: dict, reason: str) -> None:
        """Keep a row-level reason for the operator's media review queue."""
        self.media_details.append({
            "qid": (row.get("qid") or "").strip(),
            "title_en": (row.get("title_en") or "").strip(),
            "media_types": row.get("media_types") or "",
            "reason": reason,
        })


def resolve_media_type(
    cell: str, review: Review, row: dict | None = None,
) -> tuple[str, str | None] | None:
    """Resolve exactly one native type, or send the row to review (C-468).

    Precedence is deliberately not used: ``film|animated film`` and every
    other multi-type row are ambiguous source data, not an instruction to
    choose a preferred label.  Unknown values are reviewed as well.
    """
    def normalise(value: str) -> str:
        return value.strip().lower().replace("-", "_").replace(" ", "_")

    # TVmaze uses ``Talk Show`` while the approved map contains that spelling;
    # normalise both sides rather than accidentally rejecting a valid value.
    media_map = {normalise(key): value for key, value in media_taxonomy.MEDIA_TYPE_MAP.items()}
    candidates = [normalise(value) for value in (cell or "").split("|") if value.strip()]
    resolved: list[tuple[str, str | None]] = []
    unknown: list[str] = []
    for value in candidates:
        mapped = media_map.get(value)
        if mapped:
            if mapped not in resolved:
                resolved.append(mapped)
        else:
            unknown.append(value)
    if unknown or len(resolved) != 1:
        reason = (
            "multiple native media types"
            if len(resolved) > 1 else "unmapped native media type"
        )
        # Count one review row per source cell.  In particular, a single
        # unknown value must not be counted once as a value and again as the
        # whole cell.
        review.media["|".join(candidates) or "(empty)"] += 1
        if row is not None:
            review.media_review(row, reason)
        return None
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

    def accept(key: str, raw_label: str | None = None) -> None:
        if key in seen:
            return
        seen.add(key)
        # Presence only: Wikidata has no intensity statement (see module docstring).
        found.append({
            "key": key,
            "intensity": None,
            "confidence": "low",
            "source": "wikidata",
            "method": "source_label",
            "layer": genre_taxonomy.layer_for(key) or "genre",
            "source_label": raw_label,
        })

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
                accept(key, label)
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
        if key not in mood_taxonomy.MOODS:
            review.moods[label] += 1
            continue
        if key in seen:
            continue
        seen.add(key)
        found.append({
            "key": key,
            "intensity": None,
            "confidence": "low",
            "source": "wikidata",
            "method": "source_label",
            "source_label": label,
        })
    return found


def build_record(
    row: dict,
    labels: dict[str, str],
    review: Review,
    *,
    title_ids: dict[str, str] | None = None,
    person_ids: dict[str, str] | None = None,
    persian_labels: dict[str, str] | None = None,
    persian_descriptions: dict[str, str] | None = None,
    english_descriptions: dict[str, str] | None = None,
) -> dict | None:
    """Build one canonical record without inventing source facts.

    ``title_ids`` and ``person_ids`` are populated by ``main`` in a first
    pass.  They make the deterministic UUIDv5 stable across all rows and
    credits; standalone callers get the same canonical values.  Raw QIDs are
    retained in ``aliases``/``person_aliases`` for verified crosswalk joins
    only.
    """
    persian_labels = persian_labels or {}
    persian_descriptions = persian_descriptions or {}
    english_descriptions = english_descriptions or {}
    resolved = resolve_media_type(row.get("media_types", ""), review, row)
    if resolved is None:
        return None                       # unusable/ambiguous without one type
    content_type, subtype = resolved

    source_qid = (row.get("qid") or "").strip()
    title = (row.get("title_en") or labels.get(source_qid) or "").strip()
    title_fa = (row.get("title_fa") or persian_labels.get(source_qid) or "").strip()
    # A Wikidata item can have a Persian label without an English label.  Keep
    # the two fields distinct instead of discarding that real work or copying
    # Persian text into title_en.
    if (not title and not title_fa) or not QID.match(source_qid):
        return None

    series_qids = split_values(row.get("series_qids"))
    director_qids = split_values(row.get("director_qids"))
    actor_qids = split_values(row.get("cast_member_qids"))
    voice_qids = split_values(row.get("voice_actor_qids"))

    # Credits and series references use the same canonical ID allocator as the
    # title.  In particular, a person appearing as both actor and voice actor
    # has one Person node, while the two relationships retain distinct roles.
    def person(qid: str) -> str:
        return _new_id(person_ids, qid)

    director_ids = [person(qid) for qid in director_qids]
    actor_ids = [person(qid) for qid in actor_qids]
    voice_actor_ids = [person(qid) for qid in voice_qids]
    person_aliases: list[dict] = []
    seen_people: set[str] = set()
    for qid in director_qids + actor_qids + voice_qids:
        if qid in seen_people:
            continue
        seen_people.add(qid)
        person_aliases.append({
            "id": person(qid),
            "source": "wikidata",
            "source_id": qid,
            "name_en": labels.get(qid) or None,
            "name_fa": persian_labels.get(qid) or None,
            "match_method": "exact_id",
        })

    genres = resolve_genres(
        split_values(row.get("genre_qids")),
        split_labels(row.get("genres_en")), review,
    )
    if content_type == media_taxonomy.CONTENT_TYPE_ANIMATION:
        # A medium is not independent evidence of the animation tradition.
        genres = [genre for genre in genres if genre.get("key") != "animation"]

    mood_labels = split_labels(row.get("moods_en") or row.get("mood_labels"))
    if not mood_labels:
        for qid in split_values(row.get("mood_qids")):
            label = labels.get(qid)
            if label:
                mood_labels.append(label)
            else:
                review.moods[qid] += 1

    aliases = [{
        "source": "wikidata", "source_id": source_qid, "match_method": "exact_id",
    }]
    for source, field in (("imdb", "imdb_ids"), ("tmdb", "tmdb_ids"),
                          ("myanimelist", "myanimelist_ids"),
                          ("anilist", "anilist_ids"),
                          ("tvmaze", "tvmaze_ids")):
        aliases.extend(
            {"source": source, "source_id": value, "match_method": "exact_id"}
            for value in split_labels(row.get(field))
        )
    # Raw plural enrichment values are candidates, not verified crosswalk
    # evidence.  Keep them visible for review without granting training-use
    # provenance.  The singular curated field below remains the explicit
    # reviewed path used by existing hand-authored catalogues.
    aliases.extend(
        {"source": "movielens", "source_id": value, "match_method": "unreviewed"}
        for value in split_labels(row.get("movielens_ids"))
    )
    # The curated singular field is explicit operator input.  It becomes an
    # auditable reviewed alias at the same boundary; plural candidates above
    # remain unreviewed and can never become training join keys implicitly.
    if row.get("movielens_id"):
        aliases.append({
            "source": "movielens", "source_id": str(row["movielens_id"]),
            "match_method": "reviewed", "reviewed_by": "catalogue_importer",
            "reviewed_at": datetime.now(timezone.utc).isoformat(),
        })

    series_refs = [
        {
            "id": _new_id(title_ids, qid),
            "source": "wikidata",
            "source_id": qid,
            "title_en": labels.get(qid),
            "title_fa": persian_labels.get(qid),
            "description_fa": persian_descriptions.get(qid),
            "description_en": english_descriptions.get(qid),
        }
        for qid in series_qids
    ]
    record = {
        "id": _new_id(title_ids, source_qid),
        "source_id": source_qid,
        "aliases": aliases,
        "title_en": title or None,
        "title_original": (row.get("title_original") or title or title_fa).strip(),
        "title_fa": title_fa or None,
        "synopsis_fa": (row.get("description_fa") or row.get("synopsis_fa")
                        or persian_descriptions.get(source_qid) or None),
        "synopsis_en": (row.get("description_en") or row.get("synopsis_en")
                        or english_descriptions.get(source_qid) or None),
        "imdb_ids": split_labels(row.get("imdb_ids")),
        "tmdb_ids": split_labels(row.get("tmdb_ids")),
        "movielens_id": str(row["movielens_id"]).strip() if row.get("movielens_id") else None,
        "movielens_ids": split_labels(row.get("movielens_ids")),
        "myanimelist_ids": split_labels(row.get("myanimelist_ids")),
        "anilist_ids": split_labels(row.get("anilist_ids")),
        "tvmaze_ids": split_labels(row.get("tvmaze_ids")),
        "content_type": content_type,
        "animation_subtype": subtype,
        "release_year": first_year(row.get("release_dates")),
        "runtime_minutes": first_runtime(row.get("runtime_minutes")),
        "genres": genres,
        "moods": resolve_moods(mood_labels, review),
        "age_band": row.get("age_band") or None,
        "languages": split_values(row.get("language_qids")),
        "countries": split_values(row.get("country_qids")),
        "source_primary": "wikidata",
        "source_version": row.get("snapshot_date") or None,
        # Canonical lists are what the model feature builder and loader consume.
        "directors": director_ids,
        "cast": actor_ids + voice_actor_ids,
        "director_ids": director_ids,
        "actor_ids": actor_ids,
        "voice_actor_ids": voice_actor_ids,
        # Keep source-qualified QIDs separately for audit and verified joins;
        # never put them back into the canonical credit/list fields.
        "director_qids": director_qids,
        "cast_member_qids": actor_qids,
        "voice_actor_qids": voice_qids,
        "person_aliases": person_aliases,
        "series_id": series_refs[0]["id"] if series_refs else None,
        "series_refs": series_refs,
    }
    return record


def _main_impl(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=Path, required=True,
                        help="catalog_seed.csv written by collect_wikidata_seed.py")
    parser.add_argument("--labels", type=Path, default=None,
                        help="entity_labels.csv (optional; ids are QIDs regardless)")
    parser.add_argument("--out", type=Path,
                        default=REPO_ROOT / "data" / "derived" / "catalogue.json")
    parser.add_argument("--review-dir", type=Path,
                        default=REPO_ROOT / "data" / "review")
    parser.add_argument(
        "--id-map", type=Path, default=None,
        help="persistent source-QID to canonical-UUID map (default: beside --out)",
    )
    parser.add_argument("--lock", type=Path, default=REPO_ROOT / "data/.import.lock",
                        help="advisory lock shared with metadata enrichment")
    args = parser.parse_args(argv)
    id_map_path = args.id_map or args.out.parent / "id_map.json"

    if not args.seed.is_file():
        print(f"seed not found: {args.seed}", file=sys.stderr)
        return 1

    labels: dict[str, str] = {}
    persian_labels: dict[str, str] = {}
    persian_descriptions: dict[str, str] = {}
    english_descriptions: dict[str, str] = {}
    if args.labels and args.labels.is_file():
        with args.labels.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                entity = row.get("qid") or ""
                if not entity:
                    continue
                labels[entity] = row.get("label_en") or ""
                persian_labels[entity] = row.get("label_fa") or ""
                persian_descriptions[entity] = row.get("description_fa") or ""
                english_descriptions[entity] = row.get("description_en") or ""

    review = Review()
    with args.seed.open(encoding="utf-8-sig", newline="") as handle:
        seed_rows = list(csv.DictReader(handle))

    # C-512 derives canonical IDs from the source-qualified URN.  Persist the
    # crosswalk for audit/legacy migration, not as a substitute for derivation:
    # a legacy random UUID is overwritten rather than silently reusing a new
    # value on every import.
    stored_ids: dict[str, str] = {}
    if id_map_path.is_file():
        try:
            stored_ids = json.loads(id_map_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            print(f"could not read id map {id_map_path}: {exc}", file=sys.stderr)
            return 1
        if not isinstance(stored_ids, dict) or any(
            not isinstance(key, str) or not _is_uuid(value)
            for key, value in stored_ids.items()
        ):
            print(f"id map must map source QIDs to UUID strings: {id_map_path}", file=sys.stderr)
            return 1

    source_qids: set[str] = set()
    person_qids: set[str] = set()
    for row in seed_rows:
        qid = (row.get("qid") or "").strip()
        if QID.match(qid):
            source_qids.add(qid)
        source_qids.update(split_values(row.get("series_qids")))
        for field in ("director_qids", "cast_member_qids", "voice_actor_qids"):
            person_qids.update(split_values(row.get(field)))
    for qid in sorted(source_qids | person_qids):
        stored_ids[qid] = canonical_id(qid)
    title_ids = {qid: stored_ids[qid] for qid in source_qids}
    person_ids = {qid: stored_ids[qid] for qid in person_qids}

    records: list[dict] = []
    skipped = 0
    for row in seed_rows:
        record = build_record(
            row, labels, review, title_ids=title_ids, person_ids=person_ids,
            persian_labels=persian_labels,
            persian_descriptions=persian_descriptions,
            english_descriptions=english_descriptions,
        )
        if record is None:
            skipped += 1
            continue
        records.append(record)

    if not records:
        print("no usable records: check the seed's media_types column", file=sys.stderr)
        return 1

    # Deterministic order: the registry copies it as the item index, so a
    # re-run on the same input must produce the same file.
    # Sort by the stable source key, not by a freshly allocated UUID.  The
    # output order therefore remains reproducible even on the first run.
    records.sort(key=lambda record: record["source_id"])

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    id_map_path.parent.mkdir(parents=True, exist_ok=True)
    id_map_path.write_text(
        json.dumps(stored_ids, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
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
    # The media queue is a required artifact even when it has only a header;
    # operators can then distinguish "nothing to review" from "not generated".
    media_target = args.review_dir / "media_type_review.csv"
    with media_target.open("w", encoding="utf-8", newline="") as handle:
        fields = ["qid", "title_en", "media_types", "reason"]
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(review.media_details)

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


def main(argv: list[str] | None = None) -> int:
    """Serialize catalogue writes with the enrichment review commands."""
    import sys as _sys

    arguments = list(_sys.argv[1:] if argv is None else argv)
    if "-h" in arguments or "--help" in arguments:
        return _main_impl(arguments)
    lock_parser = argparse.ArgumentParser(add_help=False)
    lock_parser.add_argument("--lock", type=Path, default=REPO_ROOT / "data/.import.lock")
    lock_args, _unknown = lock_parser.parse_known_args(arguments)
    from scripts.enrich_metadata import import_lock

    try:
        with import_lock(lock_args.lock):
            return _main_impl(arguments)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
