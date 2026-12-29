#!/usr/bin/env python3
"""Build the recommendation artefacts the API loads (`models/registry.json`).

    python scripts/build_models.py --catalogue data/derived/catalogue.json
    python scripts/build_models.py --check      # validate an existing registry

This is the only writer of `models/`. It is a CLI job: the serving process
never trains (C-457 rule 1) and the API's loader simply looks for the registry
file on each request (`apps/api/ml/inference.py`).

Artefact layout, all under `models/`:

    stage1.pkl        the fitted stage-1 model
    stage2.pkl        legacy four-feature head and/or ten-feature ranker (optional)
    registry.json     model_version, paths, catalogue order, item-feature index

`registry.json` is what makes the deployment's state readable with one `cat`:
`model_version` is copied into every served snapshot, so a list can always be
traced to the artefact that produced it (C-481).

Needs numpy and LightFM, which are image dependencies, not test dependencies.
Run it inside the container:

    docker compose -f infra/compose/compose.yaml exec app \\
      python scripts/build_models.py --catalogue data/derived/catalogue.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = REPO_ROOT / "models"
REGISTRY_NAME = "registry.json"

# C-478's production starting point.  Optimizer knobs belonging to other
# losses (max_sampled/rho/etc.) and validation-only early stopping are not
# silently promoted into this manifest.
STAGE1_DEFAULTS = {
    "loss": "logistic",
    "no_components": 64,
    "learning_rate": 0.05,
    "epochs": 30,
    "num_threads": 1,
    "user_alpha": 1e-6,
    "item_alpha": 1e-6,
    "user_identity_features": True,
    "item_identity_features": True,
}


def default_train_seed() -> int:
    """Read the approved global seed without requiring Django at CLI import."""
    return int(os.environ.get("BBCHI_TRAIN_SEED", "20261019"))


# Both the repository root (for `apps.*`) and `apps/api` (for the bare
# module names some scripts use) must be importable; without the root the
# taxonomy import below fails on a plain `python scripts/build_models.py`.
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))


# --------------------------------------------------------------------------
# Item features (§16.12, C-478)
# --------------------------------------------------------------------------
def decade_of(year: int | None) -> str | None:
    if year in (None, ""):
        return None
    try:
        value = int(year)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    return f"{(value // 10) * 10}"


def runtime_class(minutes: int | None) -> str | None:
    """`short` < 100 min, `medium` < 150, `long` otherwise; films only."""
    if minutes in (None, ""):
        return None
    try:
        value = float(minutes)
    except (TypeError, ValueError):
        return None
    if value != value or value <= 0:
        return None
    if value < 100:
        return "short"
    if value < 150:
        return "medium"
    return "long"


def _feature_values(value):
    """Normalise scalar/list JSON values without iterating strings or maps."""
    from collections.abc import Mapping
    from dataclasses import is_dataclass

    if value is None:
        return []
    if isinstance(value, (str, bytes, Mapping)) or is_dataclass(value):
        return [value]
    if isinstance(value, (int, float)):
        return [value]
    try:
        return list(value)
    except TypeError:
        return [value]


def _feature_key(value):
    """Read a label/person/series key from mappings and record dataclasses."""
    from collections.abc import Mapping
    from dataclasses import asdict, is_dataclass

    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, Mapping):
        value = value.get(
            "key", value.get("id", value.get("person_id", value.get("target_id")))
        )
    if value is None or value == "":
        return None
    return str(value)


def _feature_label(value) -> dict:
    from collections.abc import Mapping
    from dataclasses import asdict, is_dataclass

    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, Mapping):
        return value
    return {"key": value}


def _feature_people(record: dict, family: str) -> list[str]:
    """Combine canonical credit lists with Neo4j's role-qualified credits."""
    if family == "director":
        primary = record.get("directors")
        if primary is None:
            primary = record.get("director_ids")
        accepted = {"director", "directed"}
    elif family == "cast":
        # Canonical importer records retain a legacy combined ``cast`` list.
        # When role-specific IDs/credits are available, they are authoritative;
        # otherwise voice actors would be silently billed as actors.
        if record.get("actor_ids") is not None:
            primary = record.get("actor_ids")
        elif record.get("credits"):
            primary = []
        else:
            primary = record.get("cast")
        accepted = {"actor", "acted_in", "cast"}
    else:
        raise ValueError(f"unsupported Stage-1 credit family: {family}")

    values = _feature_values(primary)
    for credit in _feature_values(record.get("credits")):
        if not isinstance(credit, dict):
            continue
        role = str(credit.get("role") or "").strip().lower()
        if role in accepted:
            values.append(credit.get("person_id", credit.get("id", credit.get("key"))))
    return list(dict.fromkeys(
        key for key in (_feature_key(value) for value in values) if key
    ))


def item_features(record: dict) -> list[str]:
    """Return the canonical Stage-1 binary feature strings for a record.

    This is the production encoder shared by registry construction, offline
    training/validation, and the graph-data adapter.  Audience/editorial genre
    facets are not model genres.  A missing genre intensity produces
    ``genre:<key>:present`` (C-513); zero and other non-positive values do not
    produce a bucket.  Moods never acquire an invented ``:present`` feature.
    """
    from collections.abc import Mapping
    from dataclasses import asdict, is_dataclass

    from apps.api.catalog.taxonomy.age import intensity_bucket, is_missing_intensity

    if is_dataclass(record):
        record = asdict(record)
    if not isinstance(record, Mapping):
        raise TypeError("catalogue records must be mappings or dataclasses")
    record = dict(record)

    features: list[str] = []

    def add(value) -> None:
        if value not in (None, "") and value not in features:
            features.append(value)

    content_type = _feature_key(record.get("content_type") or record.get("type"))
    if content_type:
        add(f"type:{content_type}")
    subtype = _feature_key(record.get("animation_subtype"))
    if subtype:
        add(f"subtype:{subtype}")
    decade = decade_of(record.get("release_year", record.get("year")))
    if decade:
        add(f"decade:{decade}")

    for value in _feature_values(record.get("genres")):
        genre = _feature_label(value)
        if genre.get("layer") not in (None, "", "genre", "subgenre"):
            continue  # audience/editorial facets are not model genres
        key = _feature_key(genre)
        if not key:
            continue
        raw_intensity = genre.get("intensity")
        bucket = intensity_bucket(raw_intensity)
        if bucket:
            add(f"genre:{key}:{bucket}")
        elif is_missing_intensity(raw_intensity):
            # C-513 preserves presence without inventing an intensity.  An
            # explicit numeric zero is assessed absence, not a missing value.
            add(f"genre:{key}:present")

    for value in _feature_values(record.get("moods")):
        mood = _feature_label(value)
        key = _feature_key(mood)
        bucket = intensity_bucket(mood.get("intensity"))
        if key and bucket:
            add(f"mood:{key}:{bucket}")

    age_band = _feature_key(record.get("age_band"))
    if age_band:
        add(f"age:{age_band}")
    for language in _feature_values(record.get("languages")):
        key = _feature_key(language)
        if key:
            add(f"lang:{key}")
    for country in _feature_values(record.get("countries")):
        key = _feature_key(country)
        if key:
            add(f"country:{key}")
    kind = runtime_class(record.get("runtime_minutes"))
    if kind:
        add(f"runtime:{kind}")

    # C-478 names director/cast identities, not a separate voice-actor
    # LightFM family.  Voice actors remain available to the approved
    # VOICE_ACTED_IN LightGCN relation through graph_data/train_stage2.
    for person_id in _feature_people(record, "director"):
        add(f"dir:{person_id}")
    for person_id in _feature_people(record, "cast")[:3]:
        add(f"cast:{person_id}")

    # C-478 approves the boolean series_flag, not a second series identity
    # feature.  Keep the target itself in the graph as IN_SERIES instead.
    series_values = _feature_values(record.get("series_id"))
    if not series_values:
        series_values = _feature_values(record.get("series"))
    for relation in _feature_values(record.get("relations")):
        if isinstance(relation, dict) and str(
            relation.get("relation") or ""
        ).lower() in {"part_of_series", "in_series", "series"}:
            series_values.append(relation.get("target_id", relation.get("id")))
    has_series = any(_feature_key(value) for value in series_values)
    if has_series:
        add("series_flag")
    return features


def build_index(catalogue: list[dict], max_directors: int = 5_000,
                max_cast: int = 20_000) -> tuple[list[str], dict[str, list[int]]]:
    """Catalogue order + feature → item-index postings, frequency-pruned.

    Directors are limited to the most frequent `max_directors` and cast to the
    top-three billed of the `max_cast` most frequent people, exactly as §16.12
    specifies; a rarer person produces no feature rather than a singleton one
    that the model could fit perfectly.
    """
    from collections import Counter
    from collections.abc import Mapping
    from dataclasses import asdict, is_dataclass

    records = []
    for record in catalogue:
        if is_dataclass(record):
            record = asdict(record)
        if not isinstance(record, Mapping):
            raise TypeError("catalogue records must be mappings or dataclasses")
        records.append(dict(record))
    catalogue = records

    director_counts: Counter[str] = Counter()
    cast_counts: Counter[str] = Counter()
    for record in catalogue:
        director_counts.update(_feature_people(record, "director"))
        cast_counts.update(_feature_people(record, "cast")[:3])

    directors = {key for key, _ in director_counts.most_common(max_directors)}
    cast = {key for key, _ in cast_counts.most_common(max_cast)}

    order = [_feature_key(record.get("id")) for record in catalogue]
    index: dict[str, list[int]] = {}
    for position, record in enumerate(catalogue):
        for feature in item_features(record):
            if feature.startswith("dir:") and feature[4:] not in directors:
                continue
            if feature.startswith("cast:") and feature[5:] not in cast:
                continue
            index.setdefault(feature, []).append(position)
    return order, index


# --------------------------------------------------------------------------
# Registry helpers
# --------------------------------------------------------------------------
def write_registry(payload: dict) -> Path:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    target = MODELS_DIR / REGISTRY_NAME
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def check_registry() -> int:
    """`--check`: every file the registry names exists and is readable."""
    target = MODELS_DIR / REGISTRY_NAME
    if not target.is_file():
        print(f"no registry at {target}", file=sys.stderr)
        return 1
    payload = json.loads(target.read_text(encoding="utf-8"))
    problems: list[str] = []
    if not payload.get("model_version"):
        problems.append("model_version is empty")
    for stage in ("stage1", "stage2"):
        entry = payload.get(stage)
        if not entry:
            continue
        path = MODELS_DIR / entry["path"]
        if not path.is_file():
            problems.append(f"{stage} artefact missing: {path}")
    if not payload.get("catalogue"):
        problems.append("catalogue order is empty")
    if problems:
        for problem in problems:
            print(f"invalid: {problem}", file=sys.stderr)
        return 1
    print(f"registry ok: {payload['model_version']}, "
          f"{len(payload.get('catalogue') or [])} titles, "
          f"stage2={'yes' if payload.get('stage2') else 'no'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--catalogue",
        type=Path,
        help="JSON array of catalogue records (§16.5 properties per title)",
    )
    parser.add_argument("--check", action="store_true", help="validate models/registry.json")
    parser.add_argument(
        "--model-version",
        default=None,
        help="override the generated version (default: version + UTC timestamp)",
    )
    args = parser.parse_args(argv)

    if args.check:
        return check_registry()
    if args.catalogue is None:
        parser.error("--catalogue is required unless --check is given")
    if not args.catalogue.is_file():
        print(f"catalogue not found: {args.catalogue}", file=sys.stderr)
        return 1

    catalogue = json.loads(args.catalogue.read_text(encoding="utf-8"))
    if not isinstance(catalogue, list) or not catalogue:
        print("catalogue must be a non-empty JSON array", file=sys.stderr)
        return 1

    from apps.api.catalog.taxonomy.age import USER_AGE_BUCKETS

    order, index = build_index(catalogue)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    version = args.model_version or f"v1-{stamp}"

    payload = {
        "model_version": version,
        "created_at_utc": stamp,
        "catalogue": order,
        "stage1": {
            # The trainer writes the pickle next to this registry; the path is
            # relative to `models/` so the directory can move as a whole.
            "path": "stage1.pkl",
            "item_features": index,
            "feature_count": len(index),
            # The only user-feature family in stage 1 (C-478). Columns are
            # fixed here so inference and training cannot disagree on order.
            "user_features": {
                f"age_user:{bucket}": position
                for position, bucket in enumerate(USER_AGE_BUCKETS)
            },
            **STAGE1_DEFAULTS,
            "random_state": default_train_seed(),
        },
        "stage2": None,          # filled by train_stage2.py when it runs
        "notes": "registry written by scripts/build_models.py",
    }
    target = write_registry(payload)
    print(f"wrote {target}")
    print(f"  model_version: {version}")
    print(f"  titles:        {len(order)}")
    print(f"  features:      {len(index)}")
    print(
        "\nstage1.pkl is not produced by this script: run the stage-1 trainer, "
        "then `--check`."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
