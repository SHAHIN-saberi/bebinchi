#!/usr/bin/env python3
"""Build the recommendation artefacts the API loads (`models/registry.json`).

    python scripts/build_models.py --catalogue data/derived/catalogue.json
    python scripts/build_models.py --check      # validate an existing registry

This is the only writer of `models/`. It is a CLI job: the serving process
never trains (C-457 rule 1) and the API's loader simply looks for the registry
file on each request (`apps/api/ml/inference.py`).

Artefact layout, all under `models/`:

    stage1.pkl        the fitted stage-1 model
    stage2.pkl        the four-feature logistic head (optional)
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
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
MODELS_DIR = REPO_ROOT / "models"
REGISTRY_NAME = "registry.json"

# Both the repository root (for `apps.*`) and `apps/api` (for the bare
# module names some scripts use) must be importable; without the root the
# taxonomy import below fails on a plain `python scripts/build_models.py`.
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))


# --------------------------------------------------------------------------
# Item features (§16.12, C-478)
# --------------------------------------------------------------------------
def decade_of(year: int | None) -> str | None:
    if not year:
        return None
    return f"{(year // 10) * 10}"


def runtime_class(minutes: int | None) -> str | None:
    """`short` < 100 min, `medium` < 150, `long` otherwise; films only."""
    if not minutes:
        return None
    if minutes < 100:
        return "short"
    if minutes < 150:
        return "medium"
    return "long"


def item_features(record: dict) -> list[str]:
    """The approved binary feature strings for one catalogue record.

    Every family is optional: a missing value produces no feature, never a
    placeholder (C-472). Persians are `type:`, `subtype:`, `decade:`,
    `genre:<key>:<bucket>`, `mood:<key>:<bucket>`, `age:<band>`, `lang:`,
    `country:`, `runtime:`, `dir:`, `cast:`, `series_flag`.
    """
    from apps.api.catalog.taxonomy.age import intensity_bucket

    features: list[str] = []
    content_type = record.get("content_type")
    if content_type:
        features.append(f"type:{content_type}")
    if record.get("animation_subtype"):
        features.append(f"subtype:{record['animation_subtype']}")
    decade = decade_of(record.get("release_year"))
    if decade:
        features.append(f"decade:{decade}")
    for genre in record.get("genres") or []:
        raw_intensity = genre.get("intensity")
        bucket = intensity_bucket(raw_intensity)
        if bucket:
            features.append(f"genre:{genre['key']}:{bucket}")
        elif raw_intensity is None:
            # C-512 change record: a genre with no intensity is still present
            # in the graph and must not silently disappear from model input.
            # An explicit zero remains the approved "no feature" value.
            features.append(f"genre:{genre['key']}:present")
    for mood in record.get("moods") or []:
        bucket = intensity_bucket(mood.get("intensity"))
        if bucket:
            features.append(f"mood:{mood['key']}:{bucket}")
    if record.get("age_band"):
        features.append(f"age:{record['age_band']}")
    for language in record.get("languages") or []:
        features.append(f"lang:{language}")
    for country in record.get("countries") or []:
        features.append(f"country:{country}")
    kind = runtime_class(record.get("runtime_minutes"))
    if kind:
        features.append(f"runtime:{kind}")
    for person_id in (record.get("directors") or [])[:1]:
        features.append(f"dir:{person_id}")
    for person_id in (record.get("cast") or [])[:3]:
        features.append(f"cast:{person_id}")
    if record.get("series_id"):
        features.append("series_flag")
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

    director_counts: Counter[str] = Counter()
    cast_counts: Counter[str] = Counter()
    for record in catalogue:
        for person_id in record.get("directors") or []:
            director_counts[person_id] += 1
        for person_id in (record.get("cast") or [])[:3]:
            cast_counts[person_id] += 1

    directors = {key for key, _ in director_counts.most_common(max_directors)}
    cast = {key for key, _ in cast_counts.most_common(max_cast)}

    order = [record["id"] for record in catalogue]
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
            "loss": "logistic",
            "no_components": 64,
            "learning_rate": 0.05,
            "user_alpha": 1e-6,
            "item_alpha": 1e-6,
            "user_identity_features": True,
            "item_identity_features": True,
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
