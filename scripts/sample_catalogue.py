#!/usr/bin/env python3
"""Write a tiny, clearly-labelled sample catalogue to exercise the ML path.

    python scripts/sample_catalogue.py --out /tmp/sample

The real catalogue needs a Wikidata fetch, which this helper deliberately does
not do: it exists so a reader can run the four training steps end-to-end
before they have a seed, and so a test can assert the pipeline works without
network access.

**It is not a catalogue.** 12 invented works, no real QIDs, no ratings. Source
QIDs are retained only as aliases; canonical IDs use the C-512 UUIDv5 rule.
It is written to `/tmp` by default and must never be shipped as data.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

try:
    # Direct execution puts `scripts/` on sys.path.
    from import_catalogue import canonical_id
except ModuleNotFoundError:
    # Package/import-based callers use the repository root instead.
    from scripts.import_catalogue import canonical_id

SAMPLE = [
    # id, title, type, subtype, year, runtime, genres, moods, age, langs, countries, director, cast
    ("Q9000001", "نمونه یک", "film", None, 1994, 142, ["drama", "crime"], ["dark", "tense"], "16+", "fa", "IR", "Q9100", ["Q9200", "Q9201"]),
    ("Q9000002", "Sample Two", "film", None, 2003, 98, ["comedy", "romance"], ["warm", "playful"], "12+", "en", "US", "Q9101", ["Q9202"]),
    ("Q9000003", "Sample Three", "animation", "feature", 2010, 101, ["adventure", "fantasy"], ["hopeful"], "6+", "en", "JP", "Q9102", ["Q9203", "Q9204"]),
    ("Q9000004", "Sample Four", "series", None, 2015, 45, ["thriller", "mystery"], ["tense", "dark"], "16+", "en", "US", "Q9103", ["Q9205"]),
    ("Q9000005", "Sample Five", "animation", "series", 2018, 24, ["action", "science_fiction"], ["visceral"], "12+", "ja", "JP", "Q9104", ["Q9206"]),
    ("Q9000006", "Sample Six", "film", None, 1979, 117, ["war", "drama"], ["melancholic"], "16+", "en", "GB", "Q9105", ["Q9207"]),
    ("Q9000007", "Sample Seven", "film", None, 2021, 133, ["science_fiction", "thriller"], ["dreamlike"], "12+", "en", "US", "Q9106", ["Q9208", "Q9209"]),
    ("Q9000008", "Sample Eight", "series", None, 2012, 52, ["crime", "drama"], ["dark"], "18+", "en", "US", "Q9107", ["Q9210"]),
    ("Q9000009", "Sample Nine", "film", None, 1999, 88, ["comedy"], ["playful"], "0+", "fa", "IR", "Q9108", ["Q9211"]),
    ("Q9000010", "Sample Ten", "film", None, 2016, 108, ["horror", "supernatural"], ["dark", "visceral"], "18+", "en", "US", "Q9109", ["Q9212"]),
    ("Q9000011", "Sample Eleven", "animation", "feature", 2008, 96, ["comedy", "adventure"], ["warm", "hopeful"], "0+", "en", "US", "Q9110", ["Q9213"]),
    ("Q9000012", "Sample Twelve", "series", None, 2020, 38, ["documentary"], ["hopeful"], "6+", "en", "GB", "Q9111", []),
]

#: A small deterministic interaction set: each user likes a coherent slice of
#: the catalogue and dislikes one title, which is enough for both stages to
#: fit and for the cascade to reorder the pool.
INTERACTIONS = [
    ("sample-1", "Q9000001", 1.0), ("sample-1", "Q9000008", 1.0),
    ("sample-1", "Q9000006", 1.0), ("sample-1", "Q9000011", -1.0),
    ("sample-2", "Q9000002", 1.0), ("sample-2", "Q9000009", 1.0),
    ("sample-2", "Q9000011", 1.0), ("sample-2", "Q9000010", -1.0),
    ("sample-3", "Q9000003", 1.0), ("sample-3", "Q9000005", 1.0),
    ("sample-3", "Q9000011", 1.0), ("sample-3", "Q9000006", -1.0),
    ("sample-4", "Q9000004", 1.0), ("sample-4", "Q9000007", 1.0),
    ("sample-4", "Q9000010", 1.0), ("sample-4", "Q9000009", -1.0),
    ("sample-5", "Q9000007", 1.0), ("sample-5", "Q9000005", 1.0),
    ("sample-5", "Q9000006", 1.0), ("sample-5", "Q9000002", -1.0),
]

AGES = [("sample-1", 30), ("sample-2", 22), ("sample-3", 41),
        ("sample-4", 19), ("sample-5", 50)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("/tmp/bbchi-sample"))
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)

    records = []
    for (qid, title, ctype, subtype, year, runtime, genres, moods,
         band, lang, country, director, cast) in SAMPLE:
        director_id = canonical_id(director)
        actor_ids = [canonical_id(person) for person in cast]
        person_qids = [director, *cast]
        records.append({
            "id": canonical_id(qid),
            "source_id": qid,
            "aliases": [{
                "source": "wikidata", "source_id": qid, "match_method": "exact_id",
            }],
            "title_en": title,
            "title_original": title,
            "title_fa": title if any("\u0600" <= ch <= "\u06ff" for ch in title) else None,
            "content_type": ctype,
            "animation_subtype": subtype,
            "release_year": year,
            "runtime_minutes": runtime,
            # Intensities are set here (unlike a real import) so the bucketed
            # mood/genre features exist and the cascade has something to rank.
            "genres": [{"key": key, "intensity": 8} for key in genres],
            "moods": [{"key": key, "intensity": 7} for key in moods],
            "age_band": band,
            "languages": [lang],
            "countries": [country],
            "directors": [director_id],
            "cast": actor_ids,
            "director_ids": [director_id],
            "actor_ids": actor_ids,
            "voice_actor_ids": [],
            "person_aliases": [{
                "id": canonical_id(person),
                "source": "wikidata",
                "source_id": person,
                "name_en": None,
                "name_fa": None,
                "match_method": "exact_id",
            } for person in person_qids],
            "series_id": None,
        })

    (args.out / "catalogue.json").write_text(
        json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
    with (args.out / "interactions.csv").open("w", encoding="utf-8", newline="") as handle:
        handle.write("user_id,title_id,weight\n")
        for user, title, weight in INTERACTIONS:
            handle.write(f"{user},{canonical_id(title)},{weight}\n")
    with (args.out / "ages.csv").open("w", encoding="utf-8", newline="") as handle:
        handle.write("user_id,age\n")
        for user, age in AGES:
            handle.write(f"{user},{age}\n")

    print(f"wrote {args.out}/catalogue.json   ({len(records)} invented works)")
    print(f"wrote {args.out}/interactions.csv ({len(INTERACTIONS)} rows)")
    print(f"wrote {args.out}/ages.csv         ({len(AGES)} users)")
    print("\nThese are NOT real works. Use them to test the pipeline, never as data.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
