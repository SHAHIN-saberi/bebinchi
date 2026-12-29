#!/usr/bin/env python3
"""Fit the Stage-1 LightFM candidate model without leaking validation data.

Examples
--------
    python scripts/train_stage1.py \
        --interactions data/raw/interactions.csv \
        --catalogue data/derived/catalogue.json

The default ``--split auto`` mode creates the anti-leakage 70/15/15 partition.
Only ``train_base`` is fitted; ``val_ranker`` is used for NDCG@10 early
stopping and ``test_final`` is deliberately not read by this script.  Use
``--no-split`` only for a legacy training run with an explicitly disjoint
``--validation-interactions`` file.

The fitted payload is a :class:`apps.api.ml.bundle.Bundle`, not a bare model.
It stores the fitted Dataset mappings and feature matrices so Neo4j identifiers,
LightFM rows and LightGCN node identifiers can be audited together.
"""

from __future__ import annotations

import argparse
import copy
import inspect
import json
import pickle
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Callable, Iterable, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

MODELS_DIR = REPO_ROOT / "models"
REGISTRY_NAME = "registry.json"

# §16.12 fixed Stage-1 operating point (C-478).  WARP and the other
# settings remain available as explicit ablation options, but logistic is the
# production default because it consumes the approved signed interactions.
LOSS = "logistic"
NO_COMPONENTS = 64
MAX_SAMPLED = 30
LEARNING_SCHEDULE = "adadelta"
RHO = 0.95
EPSILON = 1e-6
LEARNING_RATE = 0.05
EPOCHS = 30
PATIENCE = 5
NUM_THREADS = 1
USER_ALPHA = 1e-6
ITEM_ALPHA = 1e-6
FOLD_IN_NEGATIVE_PENALTY = 0.35
ALLOWED_EVENT_SOURCES = {"first_party", "movielens", "anime"}

# The payload class lives in `apps/api/ml/bundle.py`, not here: pickle records
# a class by import path and the API must be able to unpickle it in a new process.
from apps.api.ml.bundle import Bundle  # noqa: E402
from apps.api.ml.graph_data import (  # noqa: E402
    Interaction,
    load_interactions,
    load_catalogue,
)


def load_registry() -> dict:
    path = MODELS_DIR / REGISTRY_NAME
    if not path.is_file():
        raise SystemExit(
            f"no registry at {path}\n"
            "Run scripts/build_models.py --catalogue ... first."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def item_feature_lists(
    registry: dict,
    catalogue: list[str],
    catalogue_records: Sequence[dict] | None = None,
) -> list[tuple[int, list[str]]]:
    """Return registry feature rows after an optional source-parity check.

    The registry is the sole source of the fitted matrix.  Supplying the full
    catalogue rebuilds the production index, including its one director/cast
    frequency-pruning pass, and requires exact parity.  Features are never
    unioned into the fitted matrix: that would create columns absent from the
    serving registry and make training and inference disagree.
    """
    from scripts.build_models import build_index

    by_position: dict[int, list[str]] = {index: [] for index in range(len(catalogue))}
    registry_features = registry["stage1"]["item_features"]
    for feature, positions in registry_features.items():
        for position in positions:
            if not isinstance(position, int) or isinstance(position, bool) or not 0 <= position < len(catalogue):
                raise ValueError(
                    f"registry feature {feature!r} has invalid catalogue position {position!r}"
                )
            by_position[position].append(feature)
    if catalogue_records is not None:
        by_title: dict[str, dict] = {}
        for record in catalogue_records:
            title_id = str(record.get("id") or "")
            if not title_id or title_id in by_title:
                raise ValueError("catalogue records need unique, non-empty ids")
            by_title[title_id] = record
        missing = [title for title in catalogue if title not in by_title]
        if missing or len(by_title) != len(catalogue):
            raise ValueError(
                "catalogue records must contain exactly the registry catalogue; "
                f"missing={missing[:3]}, extra={sorted(set(by_title) - set(catalogue))[:3]}"
            )
        ordered_records = [by_title[title_id] for title_id in catalogue]
        expected_order, expected_index = build_index(ordered_records)
        if expected_order != catalogue or expected_index != registry_features:
            raise ValueError(
                "registry feature index does not match the catalogue; "
                "run scripts/build_models.py again before training"
            )
    return sorted(
        (position, list(dict.fromkeys(features)))
        for position, features in by_position.items()
    )


def user_feature_lists(
    registry: dict, user_ages: dict[str, int | None]
) -> list[tuple[str, list[str]]]:
    """Return ``(user_id, [age_user:<bucket>])`` using registry vocabulary."""
    from apps.api.catalog.taxonomy.age import age_user_bucket

    rows: list[tuple[str, list[str]]] = []
    for user_id, age in user_ages.items():
        bucket = age_user_bucket(age)
        features: list[str] = []
        if bucket and f"age_user:{bucket}" in registry["stage1"]["user_features"]:
            features.append(f"age_user:{bucket}")
        rows.append((user_id, features))
    return rows


def _validate_source(source: str, path: Path, line: int | None = None) -> None:
    normalized = (source or "").strip().lower()
    normalized = {"ml25m": "movielens", "first-party": "first_party"}.get(
        normalized, normalized
    )
    if normalized and normalized not in ALLOWED_EVENT_SOURCES:
        location = f"{path}:{line}" if line is not None else str(path)
        raise SystemExit(f"{location}: disallowed training source {source!r}")


def read_interactions(path: Path) -> list[tuple[str, str, float]]:
    """Read legacy ``(user_id, title_id, weight)`` tuples from a CSV file."""
    rows: list[tuple[str, str, float]] = []
    for index, interaction in enumerate(load_interactions(path), start=2):
        _validate_source(interaction.source, path, index)
        rows.append(interaction.as_tuple())
    return rows


def read_user_ages(path: Path | None) -> dict[str, int | None]:
    """Optional ``user_id,age`` CSV; missing ages produce featureless rows."""
    if path is None:
        return {}
    import csv

    ages: dict[str, int | None] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for row in csv.DictReader(handle):
            raw = (row.get("age") or "").strip()
            ages[row["user_id"].strip()] = int(raw) if raw.isdigit() else None
    return ages


def assert_identity_mappings(
    dataset,
    users: Sequence[str],
    items: Sequence[str | int],
    *,
    graph=None,
) -> dict:
    """Assert Neo4j <-> LightFM <-> LightGCN identifier alignment.

    LightFM item IDs in this project are catalogue positions; LightGCN uses
    ``title:<id>`` nodes.  The returned report makes that conversion explicit
    instead of relying on two independently ordered arrays.
    """
    user_mapping = getattr(dataset, "_user_id_mapping", {})
    item_mapping = getattr(dataset, "_item_id_mapping", {})
    user_features = getattr(dataset, "_user_feature_mapping", {})
    item_features = getattr(dataset, "_item_feature_mapping", {})
    report: dict[str, dict] = {"users": {}, "items": {}}
    for user in users:
        user = str(user)
        assert user in user_mapping, f"missing LightFM user mapping for {user}"
        # Dataset.fit(..., user_features=...) supplies metadata for
        # build_user_features; it does not add per-user identity columns.
        # build_user_features creates those columns itself when enabled.
        identity = f"user:{user}"
        entry = {
            "lightfm_user_row": user_mapping[user],
            "lightfm_identity_feature": identity,
        }
        if graph is not None:
            node = f"user:{user}"
            assert node in graph.node_index, f"missing LightGCN user node {node}"
            entry["lightgcn_node"] = node
            entry["lightgcn_node_index"] = graph.node_index[node]
        report["users"][user] = entry
    for position, item in enumerate(items):
        # ``items`` is normally a list of catalogue IDs.  Accept an already
        # mapped integer as well for small unit-test datasets.
        item_id = str(item)
        lightfm_item = position if not isinstance(item, int) else item
        assert lightfm_item in item_mapping, f"missing LightFM item mapping for {item_id}"
        identity = f"item:{lightfm_item}"
        entry = {
            "neo4j_item_id": item_id,
            "lightfm_item_row": item_mapping[lightfm_item],
            "lightfm_identity_feature": identity,
        }
        if graph is not None:
            node = f"title:{item_id}"
            assert node in graph.node_index, f"missing LightGCN item node {node}"
            entry["lightgcn_node"] = node
            entry["lightgcn_node_index"] = graph.node_index[node]
        report["items"][item_id] = entry
    return report


# Alternative descriptive name used by integration tests.
validate_identity_mappings = assert_identity_mappings


def _preference_rows(
    interactions: Iterable[Interaction], *, loss: str
) -> list[Interaction]:
    rows = [row for row in interactions if row.weight != 0]
    if loss == "warp":
        # WARP samples a positive for each user.  Negative events are handled
        # by the explicit negative fold-in path, not mislabelled as positives.
        rows = [row for row in rows if row.weight > 0]
    return rows


def _ndcg_at_10(ranked: Sequence[str], relevant: set[str]) -> float:
    import math

    if not relevant:
        return 0.0
    hits = [index for index, title in enumerate(ranked[:10]) if title in relevant]
    ideal = sum(1.0 / math.log2(index + 2) for index in range(min(10, len(relevant))))
    return sum(1.0 / math.log2(index + 2) for index in hits) / ideal if ideal else 0.0


def make_validation_callback(
    dataset,
    user_features,
    item_features,
    train_interactions: Sequence[Interaction],
    validation_interactions: Sequence[Interaction],
    catalogue: Sequence[str],
    *,
    negative_penalty: float = 0.0,
) -> Callable[[object, int], float | None]:
    """Build a validation-only NDCG@10 callback for LightFM early stopping."""
    import numpy as np

    from apps.api.ml.split import collapse_interactions

    train_interactions = collapse_interactions(train_interactions)[0]
    validation_interactions = collapse_interactions(validation_interactions)[0]
    position = {title: index for index, title in enumerate(catalogue)}
    train_by_user: dict[str, set[str]] = defaultdict(set)
    positive_by_user: dict[str, set[str]] = defaultdict(set)
    validation_by_user: dict[str, set[str]] = defaultdict(set)
    for row in train_interactions:
        train_by_user[row.user_id].add(row.item_id)
        if row.weight > 0:
            positive_by_user[row.user_id].add(row.item_id)
    negative_by_user: dict[str, set[str]] = defaultdict(set)
    for row in train_interactions:
        if row.weight < 0:
            negative_by_user[row.user_id].add(row.item_id)
    for row in validation_interactions:
        if row.weight > 0 and row.item_id in position:
            validation_by_user[row.user_id].add(row.item_id)
    user_mapping = getattr(dataset, "_user_id_mapping", {})

    def callback(model, _epoch: int) -> float | None:
        if not validation_by_user:
            return None
        item_biases, item_vectors = model.get_item_representations(features=item_features)
        values = []
        for user, relevant in validation_by_user.items():
            if user not in user_mapping or not relevant or not positive_by_user.get(user):
                continue
            row = user_mapping[user]
            user_biases, user_vectors = model.get_user_representations(
                features=user_features[[row]]
            )
            scores = (
                item_vectors @ user_vectors[0]
                + item_biases
                + user_biases[0]
            )
            negative_positions = [
                position[title] for title in negative_by_user.get(user, set())
                if title in position
            ]
            if negative_positions and negative_penalty:
                negative_vector = item_vectors[negative_positions].mean(axis=0)
                scores = scores - float(negative_penalty) * (item_vectors @ negative_vector)
            seen = train_by_user.get(user, set())
            candidates = [title for title in catalogue if title not in seen]
            ranked = sorted(
                candidates,
                key=lambda title: (-float(scores[position[title]]), title),
            )
            truth = relevant - seen
            if truth:
                values.append(_ndcg_at_10(ranked, truth))
        return float(np.mean(values)) if values else None

    return callback


def _call_validation(callback: Callable, model, epoch: int):
    """Support both ``callback(model, epoch)`` and ``callback(model)``."""
    try:
        signature = inspect.signature(callback)
        positional = [
            parameter
            for parameter in signature.parameters.values()
            if parameter.kind in (
                inspect.Parameter.POSITIONAL_ONLY,
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
            )
        ]
        if len(positional) == 1:
            return callback(model)
    except (TypeError, ValueError):
        pass
    return callback(model, epoch)


def _lightfm_training_inputs(model, interactions_matrix, sample_weight):
    """Translate signed project weights into LightFM's logistic convention.

    LightFM 1.17's logistic kernel reads the label from ``interactions.data``
    (``Y[row] <= 0`` means negative) and uses ``sample_weight`` as a multiplier.
    ``Dataset.build_interactions`` instead stores ones in the first matrix and
    signed project weights in the second.  Passing those matrices unchanged
    would train negative events as positive examples.  Convert labels to +1/-1
    and sample weights to their absolute magnitude, without mutating caller
    matrices.  WARP/BPR inputs are left untouched; their callers already supply
    positive-only interactions.
    """
    if getattr(model, "loss", None) != "logistic" or not hasattr(
        interactions_matrix, "tocoo"
    ):
        return interactions_matrix, sample_weight
    import numpy as np

    interactions = interactions_matrix.tocoo().copy()
    weights = (
        sample_weight.tocoo().copy()
        if sample_weight is not None and hasattr(sample_weight, "tocoo")
        else sample_weight
    )
    interaction_values = np.asarray(interactions.data, dtype=np.float64)
    weight_values = (
        np.asarray(weights.data, dtype=np.float64)
        if weights is not None and hasattr(weights, "data")
        else interaction_values
    )
    if interaction_values.size != weight_values.size:
        # Let LightFM's own shape/order validation produce the error rather
        # than silently pairing labels with the wrong coordinates.
        return interactions_matrix, sample_weight
    if np.any(interaction_values <= 0):
        labels = np.where(interaction_values > 0, 1.0, -1.0)
    elif np.any(weight_values <= 0):
        labels = np.where(weight_values > 0, 1.0, -1.0)
    else:
        labels = np.ones_like(interaction_values)
    interactions.data = labels.astype(interactions.data.dtype, copy=False)
    if weights is not None and hasattr(weights, "data"):
        weights.data = np.abs(weight_values).astype(weights.data.dtype, copy=False)
    return interactions, weights


def fit_lightfm(
    model,
    interactions_matrix,
    *,
    user_features,
    item_features,
    sample_weight,
    epochs: int = EPOCHS,
    num_threads: int = NUM_THREADS,
    validation_callback: Callable | None = None,
    patience: int = PATIENCE,
):
    """Fit LightFM with explicit sample weights and optional early stopping.

    ``fit_partial`` is used only when a validation callback is present, because
    unlike ``fit`` it resumes the current model instead of resetting it every
    epoch.  The best model state is restored before returning.
    """
    interactions_matrix, sample_weight = _lightfm_training_inputs(
        model, interactions_matrix, sample_weight
    )
    if validation_callback is None:
        model.fit(
            interactions_matrix,
            user_features=user_features,
            item_features=item_features,
            sample_weight=sample_weight,
            epochs=epochs,
            num_threads=num_threads,
            verbose=False,
        )
        model.validation_history = []
        model.best_epoch = None
        return model

    history: list[float | None] = []
    best_score = -float("inf")
    best_state = None
    best_epoch = None
    stale = 0
    early_stopped = None
    for epoch in range(epochs):
        model.fit_partial(
            interactions_matrix,
            user_features=user_features,
            item_features=item_features,
            sample_weight=sample_weight,
            epochs=1,
            num_threads=num_threads,
            verbose=False,
        )
        value = _call_validation(validation_callback, model, epoch)
        value = None if value is None else float(value)
        history.append(value)
        if value is not None and np_isfinite(value):
            if value > best_score + 1e-12:
                best_score = value
                best_epoch = epoch
                # Restore learned parameters and RNG state, not test doubles'
                # call logs or evaluation metadata.  LightFM's complete state
                # lives in this dictionary; the excluded names are bookkeeping.
                best_state = {
                    key: copy.deepcopy(value)
                    for key, value in model.__dict__.items()
                    if key not in {
                        "fit_calls", "partial_calls", "validation_history",
                        "best_epoch", "best_validation_ndcg_at_10",
                        "early_stopped_epoch",
                    }
                }
                stale = 0
            else:
                stale += 1
            if patience and stale >= patience:
                early_stopped = epoch
                break
    if best_state is not None:
        for key, value in best_state.items():
            setattr(model, key, value)
    model.validation_history = history
    model.best_epoch = best_epoch
    model.best_validation_ndcg_at_10 = best_score if best_epoch is not None else None
    model.early_stopped_epoch = early_stopped
    return model


def np_isfinite(value: float) -> bool:
    return value == value and abs(value) != float("inf")


def _registry_from_catalogue(records: Sequence[dict]) -> dict:
    from scripts.build_models import STAGE1_DEFAULTS, build_index, default_train_seed

    order, index = build_index(list(records))
    from apps.api.catalog.taxonomy.age import USER_AGE_BUCKETS

    return {
        "model_version": "offline-stage1",
        "catalogue": order,
        "stage1": {
            "path": "stage1.pkl",
            "item_features": index,
            "user_features": {
                f"age_user:{bucket}": position
                for position, bucket in enumerate(USER_AGE_BUCKETS)
            },
            **STAGE1_DEFAULTS,
            "random_state": default_train_seed(),
        },
        "stage2": None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, required=True)
    parser.add_argument("--catalogue", type=Path, default=None)
    parser.add_argument("--ages", type=Path, default=None)
    parser.add_argument(
        "--validation-interactions", "--val-interactions", type=Path, default=None,
        help="optional explicitly disjoint validation CSV",
    )
    parser.add_argument("--no-split", action="store_true", help="disable automatic 70/15/15 split")
    # None means "use the registry's approved starting point".  Explicit
    # values remain available for the validation grid; they are never inferred
    # from an unrelated WARP default.
    parser.add_argument("--epochs", type=int, default=None)
    parser.add_argument("--patience", type=int, default=PATIENCE)
    parser.add_argument("--loss", choices=("warp", "logistic", "bpr"), default=None)
    parser.add_argument("--no-components", type=int, default=None)
    parser.add_argument("--max-sampled", type=int, default=None)
    parser.add_argument(
        "--learning-schedule", choices=("adadelta", "adagrad"), default=None
    )
    parser.add_argument("--learning-rate", type=float, default=None)
    parser.add_argument("--rho", type=float, default=None)
    parser.add_argument("--epsilon", type=float, default=None)
    parser.add_argument("--user-alpha", type=float, default=None)
    parser.add_argument("--item-alpha", type=float, default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--num-threads", type=int, default=None)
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

    catalogue_records = load_catalogue(args.catalogue) if args.catalogue else None
    registry_path = MODELS_DIR / REGISTRY_NAME
    if registry_path.is_file():
        registry = load_registry()
    elif catalogue_records:
        registry = _registry_from_catalogue(catalogue_records)
    else:
        raise SystemExit(f"no registry at {registry_path}; supply --catalogue")

    # Resolve production defaults from the manifest, while allowing an
    # explicit CLI grid value.  In particular, a stale WARP manifest must not
    # silently turn the next production run into WARP.
    from scripts.build_models import default_train_seed

    stage1_settings = registry["stage1"]
    cli_options = {
        name: getattr(args, name)
        for name in (
            "loss", "no_components", "learning_rate", "epochs",
            "user_alpha", "item_alpha", "num_threads", "seed",
        )
    }

    def resolve(name, fallback):
        value = cli_options[name]
        if value is not None:
            return value
        return stage1_settings.get(name, fallback)

    args.loss = resolve("loss", LOSS)
    args.no_components = resolve("no_components", NO_COMPONENTS)
    args.learning_rate = resolve("learning_rate", LEARNING_RATE)
    args.epochs = resolve("epochs", EPOCHS)
    args.user_alpha = resolve("user_alpha", USER_ALPHA)
    args.item_alpha = resolve("item_alpha", ITEM_ALPHA)
    args.num_threads = resolve("num_threads", NUM_THREADS)
    if args.seed is None:
        args.seed = stage1_settings.get(
            "random_state", stage1_settings.get("seed", default_train_seed())
        )
    if cli_options["loss"] is None and args.loss != LOSS:
        raise SystemExit(
            f"registry stage1 loss is {args.loss!r}; rebuild with build_models.py "
            "or pass an explicit validation-only --loss"
        )
    for name, approved in (
        ("user_alpha", USER_ALPHA),
        ("item_alpha", ITEM_ALPHA),
        ("num_threads", NUM_THREADS),
    ):
        # These are fixed C-478 values, not grid dimensions.  Refuse a stale
        # manifest instead of silently training with different regularisation
        # or nondeterministic threading; an explicit CLI ablation is allowed.
        if (
            name in stage1_settings
            and stage1_settings[name] != approved
            and cli_options[name] is None
        ):
            raise SystemExit(
                f"registry stage1 {name}={stage1_settings[name]!r} does not "
                f"match the approved {approved!r}; rebuild the registry"
            )
    catalogue = [str(value) for value in registry["catalogue"]]
    position_of = {title_id: index for index, title_id in enumerate(catalogue)}

    all_interactions = load_interactions(args.interactions)
    for index, row in enumerate(all_interactions, start=2):
        _validate_source(row.source, args.interactions, index)
    unknown = {
        row.item_id for row in all_interactions if row.item_id not in position_of
    }
    if unknown:
        raise SystemExit(
            f"{len(unknown)} interaction title ids are not in the catalogue "
            f"(first: {sorted(unknown)[:5]}). Re-run build_models.py on the same catalogue."
        )

    split_metadata = {"mode": "none"}
    if args.validation_interactions:
        from apps.api.ml.split import collapse_interactions, preference_pairs

        validation = load_interactions(args.validation_interactions)
        validation_pairs = preference_pairs(validation)
        # An external validation file is also a hard boundary: no preference
        # pair from it is allowed to remain in the training collection.
        interactions = [
            row for row in all_interactions
            if (row.user_id, row.item_id) not in validation_pairs
        ]
        interactions, train_removed, train_empty = collapse_interactions(interactions)
        validation, val_removed, val_empty = collapse_interactions(validation)
        split_metadata = {
            "mode": "external-validation",
            "validation_pairs": len(validation_pairs),
            "train_duplicate_pairs_removed": train_removed,
            "train_zero_sum_pairs_dropped": train_empty,
            "validation_duplicate_pairs_removed": val_removed,
            "validation_zero_sum_pairs_dropped": val_empty,
        }
    elif args.no_split:
        from apps.api.ml.split import collapse_interactions

        interactions, removed, empty = collapse_interactions(all_interactions)
        validation = []
        split_metadata = {
            "mode": "none",
            "duplicate_pairs_removed": removed,
            "zero_sum_pairs_dropped": empty,
        }
    else:
        from apps.api.ml.split import assert_no_leakage, three_way_split

        split = three_way_split(all_interactions)
        assert_no_leakage(split)
        interactions = list(split.train_base)
        validation = list(split.val_ranker)
        # split.test_final is intentionally never assigned to a training or
        # validation variable in this script.
        split_metadata = {
            "mode": split.mode,
            "train_base": len(split.train_base),
            "val_ranker": len(split.val_ranker),
            "test_final_untouched": len(split.test_final),
            "duplicate_pairs_removed": split.duplicate_pairs_removed,
            "zero_sum_pairs_dropped": split.empty_pairs_dropped,
            "shown_rows_excluded": split.shown_rows_excluded,
            "zero_weight_rows_excluded": split.zero_weight_rows_excluded,
        }
    # Keep the unfiltered training window for validation history.  In
    # particular, filtering negative rows out of a WARP fit must not erase the
    # negative evidence used by the early-stopping fold-in penalty.
    training_history = list(interactions)
    interactions = _preference_rows(interactions, loss=args.loss)
    if not interactions:
        raise SystemExit("no positive/preference interaction rows for training")

    users = sorted({row.user_id for row in interactions})
    supplied_ages = read_user_ages(args.ages)
    user_ages = {user: supplied_ages.get(user) for user in users}
    started = time.time()
    dataset = Dataset(user_identity_features=True, item_identity_features=True)
    try:
        feature_rows = item_feature_lists(registry, catalogue, catalogue_records)
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    item_vocabulary = sorted({feature for _position, features in feature_rows for feature in features})
    dataset.fit(
        users=users,
        items=list(range(len(catalogue))),
        user_features=list(registry["stage1"]["user_features"]),
        item_features=item_vocabulary,
    )
    identity_report = assert_identity_mappings(dataset, users, catalogue)

    interactions_matrix, weights = dataset.build_interactions(
        [(row.user_id, position_of[row.item_id], row.weight) for row in interactions]
    )
    user_rows = user_feature_lists(registry, user_ages)
    user_features = dataset.build_user_features(user_rows, normalize=False)
    item_features = dataset.build_item_features(feature_rows, normalize=False)

    print(f"catalogue items: {len(catalogue)}")
    print(f"users:           {len(users)}")
    print(f"interactions:    {len(interactions)}")
    print(f"sample weights:  {weights.nnz} explicit entries")
    print(f"user features:   {dataset.user_features_shape()}")
    print(f"item features:   {dataset.item_features_shape()}")
    print(f"split:           {split_metadata}")

    model_kwargs = {
        "loss": args.loss,
        "no_components": args.no_components,
        "learning_rate": args.learning_rate,
        "user_alpha": args.user_alpha,
        "item_alpha": args.item_alpha,
        "random_state": args.seed,
    }
    # These are WARP/other-loss ablation knobs, not extra C-478 logistic
    # defaults.  Omit them unless the operator explicitly supplied one.
    for name in ("max_sampled", "learning_schedule", "rho", "epsilon"):
        value = getattr(args, name)
        if value is not None:
            model_kwargs[name] = value
    model = LightFM(**model_kwargs)
    validation_callback = None
    if validation:
        validation_callback = make_validation_callback(
            dataset, user_features, item_features, training_history, validation, catalogue,
            negative_penalty=FOLD_IN_NEGATIVE_PENALTY,
        )
    fit_lightfm(
        model,
        interactions_matrix,
        user_features=user_features,
        item_features=item_features,
        sample_weight=weights,
        epochs=args.epochs,
        num_threads=args.num_threads,
        validation_callback=validation_callback,
        patience=args.patience,
    )

    feature_index: dict[str, list[int]] = {}
    for position, features in feature_rows:
        for feature in features:
            feature_index.setdefault(feature, []).append(position)
    bundle = Bundle(model, item_features, catalogue, feature_index)
    bundle.user_feature_lists = user_rows
    bundle.user_feature_matrix = user_features
    bundle.dataset = dataset
    bundle.identity_mapping = identity_report
    bundle.fold_in_negative_penalty = FOLD_IN_NEGATIVE_PENALTY
    bundle.training_split = split_metadata
    bundle.validation_history = getattr(model, "validation_history", [])
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    target = MODELS_DIR / registry["stage1"]["path"]
    with target.open("wb") as handle:
        pickle.dump(bundle, handle, protocol=pickle.HIGHEST_PROTOCOL)

    stage1_registry = registry.setdefault("stage1", {})
    stage1_registry.update({
        "loss": args.loss,
        "no_components": args.no_components,
        "learning_rate": args.learning_rate,
        "epochs": args.epochs,
        "num_threads": args.num_threads,
        "random_state": args.seed,
        "user_alpha": args.user_alpha,
        "item_alpha": args.item_alpha,
        "user_identity_features": True,
        "item_identity_features": True,
        "fold_in_negative_penalty": FOLD_IN_NEGATIVE_PENALTY,
    })
    # Do not reintroduce WARP-only optimizer knobs or validation-only
    # early-stopping settings into the production manifest.
    for name in ("max_sampled", "learning_schedule", "rho", "epsilon", "patience"):
        stage1_registry.pop(name, None)
    # A catalogue-only bootstrap has no pre-existing manifest to update.  Write
    # it in both cases so the resulting pickle is immediately loadable by the
    # API instead of leaving an orphaned stage1.pkl.
    (MODELS_DIR / REGISTRY_NAME).write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"\nwrote {target} ({target.stat().st_size / 1024:.0f} KiB)")
    print(f"trained in {time.time() - started:.1f}s, seed {args.seed}")
    if getattr(model, "best_epoch", None) is not None:
        print(f"best epoch: {model.best_epoch}; validation NDCG@10: {model.best_validation_ndcg_at_10:.6f}")
    print("\nverify with:  python scripts/build_models.py --check")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
