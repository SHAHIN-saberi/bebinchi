#!/usr/bin/env python3
"""Fit the stage-1 LightFM model that `models/registry.json` names.

    python scripts/train_stage1.py \
        --catalogue data/derived/catalogue.json \
        --interactions data/raw/interactions.csv

Run this **after** `scripts/import_catalogue.py` and
`scripts/build_models.py`; it appends the fitted artefact the registry points
at (`stage1.pkl`) and fills in nothing else, so the item order in the registry
and the item order in the model can never disagree.

What goes into the pickle
-------------------------
A `Bundle`, not a bare `LightFM`: the fitted model, the item-feature matrix it
was fitted against, the catalogue order, and the feature->column index. The
loader (`apps/api/ml/runtime.py`) reads `item_features_matrix` off the artefact,
so storing it beside the model removes the possibility of rebuilding it
differently at serve time.

Input format
------------
`--interactions` is a CSV with a header and three columns:

    user_id,title_id,weight

`weight` follows the approved positive/negative scheme (§16.12): a rating of 6
or more and a positive event are `1.0`, a rating of 4 or less is `-1.0`.
MovieLens ratings can be converted with `scripts/prepare_movielens.py`.

**Identity and history.** Stage 1 enables both user and item identity features
with the approved `1e-6` L2 values. A served account with real Neo4j history
uses its fitted identity/profile row when it was a training user; a new local
account with history is represented from its actual interacted-item
representations. Only an account with no history uses the profile-only cold
path. The runtime reads the fitted Dataset mappings so identity columns cannot
be confused with age-feature columns.

Determinism
-----------
The model is seeded, `num_threads=1`, and the catalogue order comes from the
registry. Two runs on the same inputs produce byte-identical scores.
"""

from __future__ import annotations

import argparse
import csv
import json
import pickle
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

MODELS_DIR = REPO_ROOT / "models"
REGISTRY_NAME = "registry.json"

# §16.12 fixed hyperparameters (C-478). The grid searches *around* these; V1
# ships the approved point, not a searched winner, because a search needs the
# evaluation set that only exists once real ratings are loaded.
LOSS = "logistic"
NO_COMPONENTS = 64
LEARNING_RATE = 0.05
EPOCHS = 30
NUM_THREADS = 1
USER_ALPHA = 1e-6
ITEM_ALPHA = 1e-6


#: The payload class lives in `apps/api/ml/bundle.py`, not here: `pickle`
#: records a class by import path, so a class defined in `__main__` unpickles
#: only in the process that wrote it and the API would fail to load it.
from apps.api.ml.bundle import Bundle  # noqa: E402


def load_registry() -> dict:
    path = MODELS_DIR / REGISTRY_NAME
    if not path.is_file():
        raise SystemExit(
            f"no registry at {path}\n"
            "Run scripts/build_models.py --catalogue ... first."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def item_feature_lists(registry: dict, catalogue: list[dict]) -> list[tuple[int, list[str]]]:
    """`(position, [feature, ...])` for every catalogue item.

    Read from the registry's postings rather than recomputed: the registry is
    what `build_models.py` derived, including its frequency pruning of
    directors and cast, and a second derivation here could differ.
    """
    by_position: dict[int, list[str]] = {index: [] for index in range(len(catalogue))}
    for feature, positions in registry["stage1"]["item_features"].items():
        for position in positions:
            if position in by_position:
                by_position[position].append(feature)
    return sorted(by_position.items())


def user_feature_lists(registry: dict, user_ages: dict[str, int | None]
                       ) -> list[tuple[str, list[str]]]:
    """`(user_id, [age_user:<bucket>])` using the registry's own vocabulary."""
    from apps.api.catalog.taxonomy.age import age_user_bucket

    rows: list[tuple[str, list[str]]] = []
    for user_id, age in user_ages.items():
        bucket = age_user_bucket(age)
        features: list[str] = []
        if bucket and f"age_user:{bucket}" in registry["stage1"]["user_features"]:
            features.append(f"age_user:{bucket}")
        rows.append((user_id, features))
    return rows


def read_interactions(path: Path) -> list[tuple[str, str, float]]:
    """`(user_id, title_id, weight)`.

    `title_id` stays a **string**: canonical catalogue ids are UUID strings
    (C-512), not integers, and parsing them as `int` would reject every real
    row. Legacy fixtures may still contain source-qualified string IDs.
    """
    rows: list[tuple[str, str, float]] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"user_id", "title_id", "weight"} - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f"{path} is missing columns: {sorted(missing)}")
        for line, row in enumerate(reader, start=2):
            source = (row.get("source") or "").strip().lower()
            source = {"ml25m": "movielens", "first-party": "first_party"}.get(source, source)
            if source and source not in {"first_party", "movielens", "anime"}:
                raise SystemExit(f"{path}:{line}: disallowed training source {source!r}")
            try:
                rows.append((
                    row["user_id"].strip(),
                    row["title_id"].strip(),
                    float(row["weight"]),
                ))
            except (TypeError, ValueError):
                raise SystemExit(f"{path}:{line}: bad row {row!r}") from None
    return rows


def read_user_ages(path: Path | None) -> dict[str, int | None]:
    """Optional `user_id,age` CSV; without it every user row is featureless."""
    if path is None:
        return {}
    ages: dict[str, int | None] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            raw = (row.get("age") or "").strip()
            ages[row["user_id"].strip()] = int(raw) if raw.isdigit() else None
    return ages


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, required=True,
                        help="CSV: user_id,title_id,weight")
    parser.add_argument("--ages", type=Path, default=None,
                        help="optional CSV: user_id,age (for the age_user feature)")
    parser.add_argument("--epochs", type=int, default=EPOCHS)
    parser.add_argument("--seed", type=int, default=20261019,
                        help="training seed (documented default, C-478)")
    args = parser.parse_args(argv)

    try:
        import numpy as np
        from lightfm import LightFM
        from lightfm.data import Dataset
    except ImportError as exc:
        raise SystemExit(
            f"{exc}\n\nLightFM is built in the image (C-130). Inside the container:\n"
            "  docker compose -f infra/compose/compose.yaml exec app \\\n"
            "    python scripts/train_stage1.py --interactions data/raw/interactions.csv"
        ) from exc

    registry = load_registry()
    catalogue = registry["catalogue"]
    position_of = {title_id: index for index, title_id in enumerate(catalogue)}

    interactions = read_interactions(args.interactions)
    if not interactions:
        raise SystemExit("no interaction rows")
    unknown = {title_id for _, title_id, _ in interactions if title_id not in position_of}
    if unknown:
        raise SystemExit(
            f"{len(unknown)} interaction title ids are not in the catalogue "
            f"(first: {sorted(unknown)[:5]}). Re-run build_models.py on the same catalogue."
        )

    users = sorted({user_id for user_id, _, _ in interactions})
    # The age file may contain the whole account table, while this artefact is
    # fitted only on interaction users.  Ignore unrelated accounts and emit an
    # explicit featureless row for every training user without an age.
    supplied_ages = read_user_ages(args.ages)
    user_ages = {user_id: supplied_ages.get(user_id) for user_id in users}

    started = time.time()
    dataset = Dataset(
        user_identity_features=True,
        item_identity_features=True,
    )
    dataset.fit(
        users=users,
        items=list(range(len(catalogue))),
        user_features=list(registry["stage1"]["user_features"]),
        item_features=sorted(registry["stage1"]["item_features"]),
    )

    (interactions_matrix, _weights) = dataset.build_interactions(
        [(user_id, position_of[title_id], weight)
         for user_id, title_id, weight in interactions]
    )
    user_features = dataset.build_user_features(
        user_feature_lists(registry, user_ages), normalize=False
    )
    item_features = dataset.build_item_features(
        item_feature_lists(registry, catalogue), normalize=False
    )

    print(f"catalogue items: {len(catalogue)}")
    print(f"users:           {len(users)}")
    print(f"interactions:    {len(interactions)}")
    print(f"user features:   {dataset.user_features_shape()}")
    print(f"item features:   {dataset.item_features_shape()}")

    model = LightFM(
        loss=LOSS,
        no_components=NO_COMPONENTS,
        learning_rate=LEARNING_RATE,
        user_alpha=USER_ALPHA,
        item_alpha=ITEM_ALPHA,
        random_state=args.seed,
    )
    model.fit(
        interactions_matrix,
        user_features=user_features,
        item_features=item_features,
        epochs=args.epochs,
        num_threads=NUM_THREADS,
        verbose=False,
    )

    # The serving path needs these mappings to turn a trained local user into
    # its LightFM feature row and item identity features into item vectors.
    bundle = Bundle(model, item_features, catalogue, registry["stage1"]["item_features"])
    bundle.user_feature_lists = user_feature_lists(registry, user_ages)
    bundle.user_feature_matrix = user_features
    bundle.dataset = dataset
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    target = MODELS_DIR / registry["stage1"]["path"]
    with target.open("wb") as handle:
        pickle.dump(bundle, handle, protocol=pickle.HIGHEST_PROTOCOL)

    print(f"\nwrote {target} ({target.stat().st_size / 1024:.0f} KiB)")
    print(f"trained in {time.time() - started:.1f}s, seed {args.seed}")
    print("\nverify with:  python scripts/build_models.py --check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
