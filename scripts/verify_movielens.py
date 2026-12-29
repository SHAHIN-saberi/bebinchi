#!/usr/bin/env python3
"""Verify MovieLens CSV schemas and stage files in ``data/raw/``.

Examples:
    python scripts/verify_movielens.py --set ml-25m --source C:/Downloads/ml-25m.zip
    python scripts/verify_movielens.py --set ml-latest-small --source C:/Downloads/ml-latest-small

ZIPs and already-extracted directories are accepted. Only the three CSVs the
training pipeline needs are copied: ratings.csv, links.csv, and movies.csv.
This is a schema/integrity check, **not** a rights approval, official-source
checksum verification, or catalogue-crosswalk review; see
``docs/data-provenance.md`` before training or redistribution.
"""
from __future__ import annotations

import argparse
import csv
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import TextIO

ROOT = Path(__file__).resolve().parents[1]
DEST_ROOT = ROOT / "data" / "raw"
REQUIRED_COLUMNS = {
    "ratings.csv": {"userId", "movieId", "rating", "timestamp"},
    "links.csv": {"movieId", "imdbId", "tmdbId"},
    "movies.csv": {"movieId", "title", "genres"},
}


def _validate_csv(name: str, stream: TextIO) -> int:
    reader = csv.DictReader(stream)
    fields = set(reader.fieldnames or [])
    missing = REQUIRED_COLUMNS[name] - fields
    if missing:
        raise ValueError(f"{name} is missing columns: {', '.join(sorted(missing))}")

    rows = 0
    for line, row in enumerate(reader, start=2):
        try:
            movie_id = int(row["movieId"])
            if movie_id <= 0:
                raise ValueError("movieId must be positive")
            if name == "ratings.csv":
                user_id = int(row["userId"])
                rating = float(row["rating"])
                int(row["timestamp"])
                if user_id <= 0 or not 0.5 <= rating <= 5:
                    raise ValueError("userId/rating is outside MovieLens bounds")
                if (rating * 2) != int(rating * 2):
                    raise ValueError("rating must use half-star increments")
            elif name == "movies.csv" and not (row.get("title") or "").strip():
                raise ValueError("title is empty")
        except (TypeError, ValueError, KeyError) as exc:
            raise ValueError(f"{name}, row {line}: invalid value ({exc})") from exc
        rows += 1
    if rows == 0:
        raise ValueError(f"{name} contains no data rows")
    return rows


def _open_dir_member(directory: Path, name: str) -> Path:
    matches = [path for path in directory.rglob(name) if path.is_file()]
    if len(matches) != 1:
        raise ValueError(f"expected exactly one {name} under {directory}, found {len(matches)}")
    return matches[0]


def _copy_and_verify(source: Path, destination: Path) -> dict[str, int]:
    """Stage and validate inputs first; install only after all core files pass."""
    destination.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    with tempfile.TemporaryDirectory(prefix="movielens-verify-", dir=destination.parent) as temporary:
        staging = Path(temporary)
        if source.is_dir():
            for name in REQUIRED_COLUMNS:
                input_path = _open_dir_member(source, name)
                staged = staging / name
                shutil.copyfile(input_path, staged)
                with staged.open("r", encoding="utf-8-sig", newline="") as handle:
                    counts[name] = _validate_csv(name, handle)
        elif zipfile.is_zipfile(source):
            with zipfile.ZipFile(source) as archive:
                for name in REQUIRED_COLUMNS:
                    members = [item for item in archive.infolist()
                               if Path(item.filename).name.casefold() == name.casefold()]
                    if len(members) != 1:
                        raise ValueError(
                            f"expected exactly one {name} in {source.name}, found {len(members)}"
                        )
                    staged = staging / name
                    with archive.open(members[0]) as input_handle, staged.open("wb") as output_handle:
                        shutil.copyfileobj(input_handle, output_handle)
                    with staged.open("r", encoding="utf-8-sig", newline="") as handle:
                        counts[name] = _validate_csv(name, handle)
        else:
            raise ValueError(f"source must be a MovieLens ZIP or extracted directory: {source}")

        # No destination file is changed unless every required source CSV passed.
        # The staging directory shares the destination filesystem, so atomic
        # replacement avoids doubling the size of the large ratings CSV.
        for name in REQUIRED_COLUMNS:
            (staging / name).replace(destination / name)
    return counts


def _default_source(dataset: str) -> Path:
    candidates = [
        DEST_ROOT / f"{dataset}.zip",
        DEST_ROOT / dataset / f"{dataset}.zip",
        DEST_ROOT / dataset,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return candidates[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--set", required=True, choices=("ml-latest-small", "ml-25m"))
    parser.add_argument("--source", type=Path, help="downloaded ZIP or extracted dataset folder")
    parser.add_argument("--dest", type=Path, help="verified destination; defaults to data/raw/<set>")
    args = parser.parse_args(argv)

    source = args.source or _default_source(args.set)
    destination = args.dest or DEST_ROOT / args.set
    if not source.exists():
        print(f"MovieLens file/folder not found: {source}", file=sys.stderr)
        print("Download the official ZIP, then run this verification step again.", file=sys.stderr)
        return 1
    try:
        counts = _copy_and_verify(source, destination)
    except (OSError, zipfile.BadZipFile, ValueError) as exc:
        print(f"MovieLens verification failed: {exc}", file=sys.stderr)
        return 1

    print(f"Schema-verified {args.set}; staged files in {destination}")
    for name, count in counts.items():
        print(f"  {name}: {count:,} valid rows")
    print(
        "Rights, official-source checksum, and reviewed catalogue aliases "
        "are still required; see docs/data-provenance.md."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
