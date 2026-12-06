#!/usr/bin/env python3
"""Convert MovieLens 25M ratings into the trainer's interaction CSV.

    python scripts/prepare_movielens.py --ratings data/raw/ml-25m/ratings.csv \
        --out data/raw/interactions.csv

The mapping is the approved one (§16.12): a rating of **6 or more** is a
positive signal (`1.0`), **4 or less** is negative (`-1.0`), and 5 is neutral
and dropped. MovieLens uses a 0.5–5.0 half-star scale, so it is stretched onto
the project's 1–10 scale first; without that stretch every 5-star rating would
be 5/10 and nothing would clear the positive threshold.

MovieLens ids are used as training-only user keys — the file carries no
account data, and no served user is ever matched to one (see
`scripts/train_stage1.py`). The movie id is NOT a project title id; a
`--catalogue` file can supply the crosswalk, and without one every rating is
reported as unmapped rather than silently mis-joined.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

#: 0.5–5.0 stars -> 1–10. A half star is 1, five stars is 10.
STAR_TO_TEN = 2.0
POSITIVE_AT = 6.0
NEGATIVE_AT = 4.0


def project_weight(stars: float) -> float | None:
    scaled = stars * STAR_TO_TEN
    if scaled >= POSITIVE_AT:
        return 1.0
    if scaled <= NEGATIVE_AT:
        return -1.0
    return None                      # 4.5 stars -> 5.0 is deliberately neutral


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ratings", type=Path, required=True,
                        help="MovieLens ratings.csv (userId,movieId,rating,timestamp)")
    parser.add_argument("--out", type=Path,
                        default=Path("data/raw/interactions.csv"))
    parser.add_argument("--catalogue", type=Path, default=None,
                        help="optional catalogue.json providing a movieId crosswalk")
    parser.add_argument("--positive-per-user", type=int, default=20,
                        help="cap positive rows per user to limit MovieLens dominance")
    parser.add_argument("--negative-per-user", type=int, default=10,
                        help="cap negative rows per user (sampled evenly)")
    args = parser.parse_args(argv)

    if not args.ratings.is_file():
        print(f"ratings not found: {args.ratings}", file=sys.stderr)
        return 1

    # An optional `movielens_id` property on a catalogue record builds the
    # crosswalk; without it the movieId is kept as-is and flagged unmapped.
    crosswalk: dict[str, str] = {}
    if args.catalogue and args.catalogue.is_file():
        import json

        for record in json.loads(args.catalogue.read_text(encoding="utf-8")):
            source_id = record.get("movielens_id")
            if source_id:
                crosswalk[str(source_id)] = str(record["id"])

    positives: dict[str, list[str]] = {}
    negatives: dict[str, list[str]] = {}
    skipped_neutral = 0
    skipped_unmapped = 0
    seen_pairs: set[tuple[str, str]] = set()

    with args.ratings.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"userId", "movieId", "rating"} - set(reader.fieldnames or [])
        if missing:
            print(f"{args.ratings} is missing columns: {sorted(missing)}", file=sys.stderr)
            return 1
        for row in reader:
            try:
                stars = float(row["rating"])
            except ValueError:
                continue
            weight = project_weight(stars)
            if weight is None:
                skipped_neutral += 1
                continue

            if crosswalk:
                title_id = crosswalk.get(str(row["movieId"]))
                if title_id is None:
                    skipped_unmapped += 1
                    continue
            else:
                title_id = str(row["movieId"])

            user_id = f"ml-{row['userId']}"
            pair = (user_id, title_id)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            (positives if weight > 0 else negatives).setdefault(user_id, []).append(title_id)

    rows: list[tuple[str, str, float]] = []
    for user_id, title_ids in positives.items():
        for title_id in title_ids[: args.positive_per_user]:
            rows.append((user_id, title_id, 1.0))
    for user_id, title_ids in negatives.items():
        # Evenly spaced sample rather than the first N, so the negatives are
        # not systematically the user's earliest (lowest-id) ratings.
        cap = args.negative_per_user
        stride = max(1, len(title_ids) // cap) if cap else 1
        for title_id in title_ids[::stride][:cap]:
            rows.append((user_id, title_id, -1.0))

    if not rows:
        print("no usable interactions produced", file=sys.stderr)
        return 1

    rows.sort()                       # deterministic file for a deterministic fit
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["user_id", "title_id", "weight"])
        writer.writerows(rows)

    per_user = Counter(user_id for user_id, _, _ in rows)
    print(f"wrote {args.out}")
    print(f"  rows:            {len(rows)}")
    print(f"  users:           {len(per_user)}")
    print(f"  positives:       {sum(1 for _, _, w in rows if w > 0)}")
    print(f"  negatives:       {sum(1 for _, _, w in rows if w < 0)}")
    print(f"  neutral (dropped): {skipped_neutral}")
    if crosswalk:
        print(f"  unmapped movieIds: {skipped_unmapped}")
    else:
        print("  no --catalogue crosswalk: title ids are raw MovieLens ids,")
        print("  so train_stage1.py will reject them against the real catalogue.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
