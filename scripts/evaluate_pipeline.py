#!/usr/bin/env python3
"""Reproducible, leakage-free ablation evaluation for the recommendation pipeline.

The CLI deliberately uses :func:`apps.api.ml.split.three_way_split` as the only
split implementation.  ``train_base`` is the only collection used to fit the
candidate models; ``val_ranker`` is used for ranker fitting and the optional
validation-only graph variants; ``test_final`` is read only by the final
metric/example stage.  No model or report is written outside ``--output-dir``.

Examples
--------
    python scripts/evaluate_pipeline.py \
        --interactions data/raw/interactions.csv \
        --catalogue data/derived/catalogue.json \
        --output-dir reports --seed 20261019

    python scripts/evaluate_pipeline.py --from-neo4j --output-dir /tmp/ablation

The optional ``--label synthetic/smoke`` is recommended for fixtures.  It is a
provenance label, not a switch that changes metrics or model behaviour.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT / "scripts"))

from apps.api.ml.graph_data import (  # noqa: E402
    Interaction,
    load_catalogue,
    load_interactions,
)
from apps.api.ml.split import (  # noqa: E402
    assert_no_leakage,
    classify_users,
    pair_set,
    three_way_split,
)


VARIANTS = (
    ("popularity", "Popularity Baseline"),
    ("lightfm_warp", "LightFM Hybrid (WARP)"),
    ("lightgcn", "Heterogeneous LightGCN (Upgraded)"),
    ("linear", "Two-Stage + Linear Ranker"),
    ("hist_gbdt_no_mmr", "Two-Stage + HistGBDT Ranker (No MMR)"),
    ("hist_gbdt_mmr", "Two-Stage + HistGBDT Ranker + MMR (lambda_rel=0.85)"),
)
VARIANT_NAMES = {key: name for key, name in VARIANTS}
COHORTS = ("cold_start", "warm")


# ---------------------------------------------------------------------------
# Pure metric helpers.  These are intentionally independent of Django, Neo4j,
# LightFM and the trained artefacts so they can be tested on tiny fixtures.
# ---------------------------------------------------------------------------


def _unique_top(items: Iterable[str], k: int) -> list[str]:
    """Deduplicate while preserving order, then apply the top-k cut."""
    result = []
    for value in items:
        if isinstance(value, Mapping):
            value = value.get("title_id", value.get("id", value.get("item_id")))
        if value is None:
            continue
        result.append(str(value))
    return list(dict.fromkeys(result))[:k]


def _user_mapping(value: Any) -> tuple[dict[str, Any], bool]:
    """Accept either one user's list or a user -> list mapping."""
    if isinstance(value, Mapping):
        return {str(user): items for user, items in value.items()}, True
    return {"__user__": value}, False


def recall_at_k(
    recommendations: Mapping[str, Sequence[str]] | Sequence[str],
    relevant: Mapping[str, set[str]] | set[str],
    k: int = 10,
) -> float:
    """Mean per-user recall at k over users with non-empty relevance."""
    if k <= 0:
        raise ValueError("k must be positive")
    recs, _ = _user_mapping(recommendations)
    truth, _ = _user_mapping(relevant)
    users = [user for user, items in truth.items() if items]
    if not users:
        return 0.0
    values = []
    for user in users:
        relevant_items = {str(item) for item in truth[user]}
        top = _unique_top(recs.get(user, ()), k)
        values.append(sum(item in relevant_items for item in top) / len(relevant_items))
    return float(sum(values) / len(values))


def ndcg_at_k(
    recommendations: Mapping[str, Sequence[str]] | Sequence[str],
    relevant: Mapping[str, set[str]] | set[str],
    k: int = 10,
) -> float:
    """Mean binary-gain NDCG at k, normalized by each user's ideal list."""
    if k <= 0:
        raise ValueError("k must be positive")
    recs, _ = _user_mapping(recommendations)
    truth, _ = _user_mapping(relevant)
    users = [user for user, items in truth.items() if items]
    if not users:
        return 0.0
    values = []
    for user in users:
        relevant_items = {str(item) for item in truth[user]}
        top = _unique_top(recs.get(user, ()), k)
        hits = [index for index, item in enumerate(top) if item in relevant_items]
        ideal = sum(1.0 / math.log2(index + 2) for index in range(min(k, len(relevant_items))))
        values.append(
            sum(1.0 / math.log2(index + 2) for index in hits) / ideal
            if ideal else 0.0
        )
    return float(sum(values) / len(values))


def catalogue_coverage_at_10(
    recommendations: Mapping[str, Sequence[str]] | Sequence[str],
    eligible_catalogue: Iterable[str],
) -> float:
    """Distinct Top-10 titles as a percentage of the eligible catalogue."""
    eligible = {
        str(title.get("title_id", title.get("id", title.get("item_id"))))
        if isinstance(title, Mapping) else str(title)
        for title in eligible_catalogue
    }
    if not eligible:
        return 0.0
    recs, _ = _user_mapping(recommendations)
    covered: set[str] = set()
    for items in recs.values():
        covered.update(_unique_top(items, 10))
    return float(100.0 * len(covered & eligible) / len(eligible))


def _cosine(left: Any, right: Any) -> float:
    """Cosine for numeric vectors, weighted mappings, or feature sets."""
    import numpy as np

    if isinstance(left, Mapping) or isinstance(right, Mapping):
        left_keys = set(left) if isinstance(left, Mapping) else set(left)
        right_keys = set(right) if isinstance(right, Mapping) else set(right)
        vocabulary = sorted(left_keys | right_keys, key=str)

        def values(source: Any) -> list[float]:
            if not isinstance(source, Mapping):
                return [1.0 if key in source else 0.0 for key in vocabulary]
            result = []
            for key in vocabulary:
                value = source.get(key, 0.0)
                if value is None:
                    value = 0.0
                try:
                    result.append(float(value))
                except (TypeError, ValueError):
                    # A non-numeric mapping value is a presence indicator;
                    # numeric feature weights always take the numeric path.
                    result.append(1.0 if key in source else 0.0)
            return result

        a = np.asarray(values(left), dtype=np.float64)
        b = np.asarray(values(right), dtype=np.float64)
    else:
        try:
            a = np.asarray(left, dtype=np.float64).reshape(-1)
            b = np.asarray(right, dtype=np.float64).reshape(-1)
            if a.shape != b.shape:
                raise ValueError("cosine vectors must have the same shape")
        except (TypeError, ValueError):
            left_keys = set(left)
            right_keys = set(right)
            vocabulary = sorted(left_keys | right_keys, key=str)
            a = np.asarray([1.0 if key in left_keys else 0.0 for key in vocabulary])
            b = np.asarray([1.0 if key in right_keys else 0.0 for key in vocabulary])
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denominator) if denominator else 0.0


def _one_user_ild(items: Sequence[str], item_vectors: Mapping[str, Any]) -> float:
    top = _unique_top(items, 10)
    if len(top) < 2:
        return 0.0
    distances = []
    for left in range(len(top)):
        for right in range(left + 1, len(top)):
            left_vector = item_vectors.get(top[left], ())
            right_vector = item_vectors.get(top[right], ())
            distances.append(1.0 - _cosine(left_vector, right_vector))
    return float(sum(distances) / len(distances)) if distances else 0.0


def ild_at_10(
    recommendations: Mapping[str, Sequence[str]] | Sequence[str],
    item_vectors: Mapping[str, Any],
) -> float:
    """Mean per-user intra-list distance over unique Top-10 items.

    ``item_vectors`` may contain numeric vectors or binary feature mappings.
    A user with fewer than two recommended titles contributes zero, matching
    the serving MMR diversity helper.
    """
    recs, _ = _user_mapping(recommendations)
    if not recs:
        return 0.0
    values = [_one_user_ild(items, item_vectors) for items in recs.values()]
    return float(sum(values) / len(values)) if values else 0.0


# Friendly aliases for callers that use the shorter metric names.
coverage_at_10 = catalogue_coverage_at_10
intra_list_diversity_at_10 = ild_at_10
recall_at_10 = recall_at_k
ndcg_at_10 = ndcg_at_k


def classify_cohorts(
    train_base: Iterable[Interaction],
    evaluation_interactions: Iterable[Interaction],
) -> dict[str, str]:
    """Return ``user -> cold_start/warm`` using distinct positive train pairs."""
    cold, warm, _counts = classify_users(train_base, evaluation_interactions)
    return {
        **{user: "cold_start" for user in sorted(cold)},
        **{user: "warm" for user in sorted(warm)},
    }


def cohort_metrics(
    recommendations: Mapping[str, Sequence[str]],
    relevant: Mapping[str, set[str]],
    cohorts: Mapping[str, str],
) -> dict[str, dict[str, float | int]]:
    """Return overall and cold/warm Recall/NDCG metrics on one test window."""
    users = [user for user, items in relevant.items() if items]
    result: dict[str, dict[str, float | int]] = {}
    for cohort in ("all", *COHORTS):
        selected = [
            user for user in users
            if cohort == "all" or cohorts.get(user) == cohort
        ]
        subset_recs = {user: recommendations.get(user, ()) for user in selected}
        subset_truth = {user: relevant[user] for user in selected}
        result[cohort] = {
            "recall@10": recall_at_k(subset_recs, subset_truth, 10),
            "ndcg@10": ndcg_at_k(subset_recs, subset_truth, 10),
            "users": len(selected),
        }
    return result


# ---------------------------------------------------------------------------
# Split and evaluation population.
# ---------------------------------------------------------------------------


def split_audit(split: Any, seed: int) -> dict[str, Any]:
    """Serializable proof that the three canonical windows are pair-disjoint."""
    windows = {
        "train_base": pair_set(split.train_base),
        "val_ranker": pair_set(split.val_ranker),
        "test_final": pair_set(split.test_final),
    }
    overlaps = {}
    names = list(windows)
    for left_index, left in enumerate(names):
        for right in names[left_index + 1:]:
            overlaps[f"{left}__{right}"] = len(windows[left] & windows[right])
    return {
        "mode": split.mode,
        "seed": seed,
        "counts": {
            "train_base": len(split.train_base),
            "val_ranker": len(split.val_ranker),
            "test_final": len(split.test_final),
        },
        "pair_overlaps": overlaps,
        "zero_overlap": all(value == 0 for value in overlaps.values()),
        "test_final_evaluated": True,
        "test_final_used_for_training": False,
        "test_final_used_for_tuning": False,
    }


def _catalogue_ids(records: Sequence[dict]) -> list[str]:
    ids = [str(record.get("id") or "") for record in records]
    if not ids or any(not value for value in ids):
        raise ValueError("catalogue records need unique, non-empty ids")
    if len(set(ids)) != len(ids):
        raise ValueError("catalogue ids must be unique")
    return ids


def prepare_evaluation(
    split: Any,
    records: Sequence[dict],
    *,
    max_test_users: int | None = None,
) -> dict[str, Any]:
    """Build relevant labels, cohorts and train history without fitting on test."""
    catalogue = _catalogue_ids(records)
    known = set(catalogue)
    unknown = {
        row.item_id for row in (*split.train_base, *split.val_ranker, *split.test_final)
        if row.item_id not in known
    }
    if unknown:
        raise ValueError(
            "interaction title ids are not in the verified catalogue "
            f"(first: {sorted(unknown)[:5]})"
        )
    if max_test_users is not None and max_test_users < 1:
        raise ValueError("max_test_users must be positive or None")

    train_by_user: dict[str, list[Interaction]] = defaultdict(list)
    history_by_user: dict[str, list[Interaction]] = defaultdict(list)
    positive_by_user: dict[str, set[str]] = defaultdict(set)
    seen_by_user: dict[str, set[str]] = defaultdict(set)
    popularity: Counter[str] = Counter()
    for row in split.train_base:
        train_by_user[row.user_id].append(row)
        history_by_user[row.user_id].append(row)
        seen_by_user[row.user_id].add(row.item_id)
        if row.weight > 0:
            positive_by_user[row.user_id].add(row.item_id)
            popularity[row.item_id] += 1
    # Validation labels are never fitted into candidate models.  They are,
    # however, pre-test observations: at the final inference cut they make
    # their titles ineligible and may enrich the user's content features.
    for row in split.val_ranker:
        history_by_user[row.user_id].append(row)
        seen_by_user[row.user_id].add(row.item_id)

    relevant: dict[str, set[str]] = defaultdict(set)
    for row in split.test_final:
        if row.weight > 0 and row.item_id not in seen_by_user[row.user_id]:
            relevant[row.user_id].add(row.item_id)
    relevant = {user: items for user, items in relevant.items() if items}
    # ``None`` means the complete test_final user population, including a
    # user whose held-out rows are all negative/neutral.  Such users remain
    # visible for cohort/latency reporting; metric averages skip empty truth.
    all_users = sorted({row.user_id for row in split.test_final})
    cold, warm, counts = classify_users(split.train_base, split.test_final)
    cohorts = {
        user: ("cold_start" if user in cold else "warm")
        for user in all_users
    }
    users = all_users if max_test_users is None else all_users[:max_test_users]
    evaluated_relevant = {user: relevant.get(user, set()) for user in users}
    return {
        "catalogue": catalogue,
        "eligible_catalogue": set(catalogue),
        "records": {str(record["id"]): record for record in records},
        "relevant": evaluated_relevant,
        "all_relevant": relevant,
        "all_users": all_users,
        "users": users,
        "cohorts": cohorts,
        "cold_start_users": sorted(cold),
        "warm_users": sorted(warm),
        "evaluated_cold_start_users": sorted(user for user in users if user in cold),
        "evaluated_warm_users": sorted(user for user in users if user in warm),
        "positive_train_counts": counts,
        "train_by_user": dict(train_by_user),
        "history_by_user": dict(history_by_user),
        "positive_by_user": {user: set(items) for user, items in positive_by_user.items()},
        "seen_by_user": {user: set(items) for user, items in seen_by_user.items()},
        "popularity_counts": dict(popularity),
    }


# ---------------------------------------------------------------------------
# In-memory model training.  Nothing in this section writes models/ or a
# registry; the caller receives fitted objects directly.
# ---------------------------------------------------------------------------


@dataclass
class TrainedPipeline:
    registry: dict
    records: dict[str, dict]
    catalogue: list[str]
    stage1_bundle: Any = None
    graph_model: Any = None
    graph: Any = None
    ranker: dict[str, Any] | None = None
    gcn_scores: dict[str, dict[str, float]] = field(default_factory=dict)
    ml_scores: dict[str, dict[str, float]] = field(default_factory=dict)
    popularity_counts: dict[str, int] = field(default_factory=dict)
    item_vectors: dict[str, set[str]] = field(default_factory=dict)
    errors: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    variant_report: list[dict[str, Any]] = field(default_factory=list)

    def rank(self, key: str, context: dict[str, Any]) -> list[str] | None:
        """Rank one already-prepared user context for one ablation variant."""
        if key in self.errors:
            return None
        if key == "popularity":
            return _popularity_rank(context, self.popularity_counts)
        if not context.get("has_positive_history"):
            context["fallback"] = True
            return _popularity_rank(context, self.popularity_counts)
        if key == "lightfm_warp":
            if self.stage1_bundle is None:
                return None
            return _score_rank(context, "ml_score", self.popularity_counts)
        if key == "lightgcn":
            if self.graph_model is None:
                return None
            return _score_rank(context, "gcn_score", self.popularity_counts)
        if key in {"linear", "hist_gbdt_no_mmr", "hist_gbdt_mmr"}:
            model_name = "linear" if key == "linear" else "hist_gbdt"
            if self.ranker is None or self.ranker.get(model_name) is None:
                return None
            if not context.get("has_branch_scores") or not context.get("items"):
                context["fallback"] = True
                return _popularity_rank(context, self.popularity_counts)
            return _ranker_rank(key, context, self.ranker[model_name])
        raise ValueError(f"unknown ablation variant: {key}")


def _popularity_rank(context: Mapping[str, Any], counts: Mapping[str, int]) -> list[str]:
    # Popularity is a full-catalogue baseline, not a second retrieval model.
    pool = list(context.get("eligible_ids") or context.get("pool_ids") or ())
    return sorted(pool, key=lambda title: (-int(counts.get(title, 0)), title))


def _score_rank(
    context: Mapping[str, Any], score_key: str, counts: Mapping[str, int]
) -> list[str]:
    # Standalone LightFM/LightGCN score the whole eligible catalogue.  The
    # merged Top-200/Top-100 union is only for the two-stage ranker.
    items = list(context.get("score_items") or context.get("items") or ())
    if not any(item.get(score_key) is not None for item in items):
        # A missing branch is not a zero score.  Use the explicit popularity
        # fallback and let the evaluation row record the fallback user count.
        context["fallback"] = True
        return _popularity_rank(context, counts)
    ordered = sorted(
        items,
        key=lambda item: (
            item.get(score_key) is None,
            -float(item[score_key]) if item.get(score_key) is not None else 0.0,
            item["title_id"],
        ),
    )
    return [item["title_id"] for item in ordered]


def _ranker_rank(key: str, context: dict[str, Any], model: Any) -> list[str]:
    import numpy as np

    from apps.api.ml.ranking import mmr_rerank

    items = list(context["items"])
    features = context["features"]
    probabilities = np.asarray(model.predict_proba(features), dtype=np.float64)[:, 1]
    scored = []
    for item, probability in zip(items, probabilities):
        scored_item = dict(item)
        scored_item["probability"] = float(probability)
        scored.append(scored_item)
    scored.sort(key=lambda item: (-item["probability"], item["title_id"]))
    if key == "hist_gbdt_mmr":
        scored = mmr_rerank(scored, lambda_rel=0.85, return_all=False)
    return [item["title_id"] for item in scored]


def _feature_vectors(registry: dict, catalogue: Sequence[str]) -> dict[str, set[str]]:
    vectors = {title: set() for title in catalogue}
    for feature, positions in registry["stage1"]["item_features"].items():
        for position in positions:
            if 0 <= position < len(catalogue):
                vectors[catalogue[position]].add(str(feature))
    return vectors


def _fit_graph_variant(
    registry: dict,
    train: Sequence[Interaction],
    records: Sequence[dict],
    catalogue: Sequence[str],
    *,
    seed: int,
    epochs: int,
    loss_type: str = "bpr",
    edge_dropout: float = 0.0,
    graph: Any = None,
    validation: Sequence[Interaction] = (),
):
    from apps.api.ml.stage2.lightgcn import LightGCN, build_graph
    from scripts.train_stage2 import (
        graph_edges,
        make_graph_validation_callback,
    )

    if graph is None:
        users = sorted({row.user_id for row in train if row.weight > 0})
        if not users:
            raise ValueError("LightGCN requires at least one positive train_base interaction")
        edges = graph_edges(registry, [row.as_tuple() for row in train], list(records))
        graph = build_graph(users, list(catalogue), edges)
    callback = (
        make_graph_validation_callback(train, validation, list(catalogue))
        if validation else None
    )
    model = LightGCN(
        graph,
        dimensions=64,
        layers=2,
        learning_rate=1e-3,
        batch_size=4096,
        epochs=epochs,
        l2=1e-4,
        seed=seed,
        loss_type=loss_type,
        num_negatives=8 if loss_type == "infonce" else 3,
        temperature=0.2,
        use_edge_weights=True,
        edge_dropout=edge_dropout,
    ).fit(
        validation_callback=callback,
        epochs=epochs,
        excluded_interactions=validation,
    )
    return model, graph


def _fit_stage1_warp(
    registry: dict,
    train: Sequence[Interaction],
    records: Sequence[dict],
    *,
    seed: int,
    epochs: int,
    validation: Sequence[Interaction] = (),
):
    try:
        from lightfm import LightFM
        from lightfm.data import Dataset
    except ImportError as exc:
        raise RuntimeError(f"LightFM unavailable: {exc}") from exc

    from apps.api.ml.bundle import Bundle
    from scripts.train_stage1 import (
        EPSILON,
        FOLD_IN_NEGATIVE_PENALTY,
        LEARNING_SCHEDULE,
        MAX_SAMPLED,
        RHO,
        fit_lightfm,
        item_feature_lists,
        make_validation_callback,
    )

    positive = [row for row in train if row.weight > 0]
    if not positive:
        raise ValueError("LightFM WARP requires positive train_base interactions")
    catalogue = list(registry["catalogue"])
    position = {title: index for index, title in enumerate(catalogue)}
    users = sorted({row.user_id for row in positive})
    feature_rows = item_feature_lists(registry, catalogue, list(records))
    item_vocabulary = sorted({feature for _position, features in feature_rows for feature in features})
    dataset = Dataset(user_identity_features=True, item_identity_features=True)
    dataset.fit(
        users=users,
        items=list(range(len(catalogue))),
        user_features=list(registry["stage1"]["user_features"]),
        item_features=item_vocabulary,
    )
    matrix, weights = dataset.build_interactions([
        (row.user_id, position[row.item_id], row.weight) for row in positive
    ])
    user_rows = [(user, []) for user in users]
    user_features = dataset.build_user_features(user_rows, normalize=False)
    item_features = dataset.build_item_features(feature_rows, normalize=False)
    model = LightFM(
        loss="warp",
        no_components=64,
        learning_rate=0.05,
        max_sampled=MAX_SAMPLED,
        learning_schedule=LEARNING_SCHEDULE,
        rho=RHO,
        epsilon=EPSILON,
        user_alpha=1e-6,
        item_alpha=1e-6,
        random_state=seed,
    )
    callback = (
        make_validation_callback(
            dataset,
            user_features,
            item_features,
            list(train),
            list(validation),
            catalogue,
            negative_penalty=FOLD_IN_NEGATIVE_PENALTY,
        )
        if validation else None
    )
    fit_lightfm(
        model,
        matrix,
        user_features=user_features,
        item_features=item_features,
        sample_weight=weights,
        epochs=epochs,
        num_threads=1,
        validation_callback=callback,
    )
    bundle = Bundle(
        model,
        item_features,
        catalogue,
        registry["stage1"]["item_features"],
    )
    bundle.dataset = dataset
    bundle.user_feature_lists = user_rows
    bundle.user_feature_matrix = user_features
    bundle.fold_in_negative_penalty = FOLD_IN_NEGATIVE_PENALTY
    bundle.training_split = {"mode": "train_base_only_warp"}
    bundle.interactions_matrix = matrix
    bundle.weights_matrix = weights
    bundle.validation_history = getattr(model, "validation_history", [])
    return bundle


def _lightfm_score_maps(registry: dict, train: Sequence[Interaction], bundle: Any):
    from scripts.train_stage2 import _score_matrix

    users = sorted({row.user_id for row in train if row.weight > 0})
    if not users:
        return {}
    matrix = _score_matrix(registry, users, bundle)
    catalogue = list(registry["catalogue"])
    return {
        user: {
            title: float(matrix[row_index, title_index])
            for title_index, title in enumerate(catalogue)
        }
        for row_index, user in enumerate(users)
    }


def _graph_score_maps(
    registry: dict,
    train: Sequence[Interaction],
    graph_model: Any,
):
    from scripts.train_stage2 import _graph_affinity_with_optional_negatives

    catalogue = list(registry["catalogue"])
    by_user: dict[str, list[Interaction]] = defaultdict(list)
    for row in train:
        by_user[row.user_id].append(row)
    result = {}
    for user in sorted(by_user):
        positive = {row.item_id for row in by_user[user] if row.weight > 0}
        if not positive:
            continue
        negative = {row.item_id for row in by_user[user] if row.weight < 0}
        values = _graph_affinity_with_optional_negatives(
            graph_model, user, catalogue, positive, negative
        )
        result[user] = {
            title: float(values[index]) for index, title in enumerate(catalogue)
        }
    return result


def _validation_graph_metrics(
    model: Any,
    train: Sequence[Interaction],
    validation: Sequence[Interaction],
    catalogue: Sequence[str],
) -> dict[str, Any]:
    """Graph-only validation metrics; never receives test_final rows."""
    train_by_user: dict[str, list[Interaction]] = defaultdict(list)
    for row in train:
        train_by_user[row.user_id].append(row)
    relevant: dict[str, set[str]] = defaultdict(set)
    for row in validation:
        if row.weight > 0:
            relevant[row.user_id].add(row.item_id)
    recommendations = {}
    truth = {}
    for user in sorted(relevant):
        history_rows = train_by_user.get(user, [])
        positive = {row.item_id for row in history_rows if row.weight > 0}
        if not positive:
            continue
        seen = {row.item_id for row in history_rows}
        candidates = [title for title in catalogue if title not in seen]
        if not candidates:
            continue
        values = model.affinity(user, candidates, history=positive)
        ranked = [
            title for title, _value in sorted(
                zip(candidates, values), key=lambda pair: (-float(pair[1]), pair[0])
            )
        ]
        recommendations[user] = ranked
        truth[user] = relevant[user] - seen
    truth = {user: items for user, items in truth.items() if items}
    return {
        "val_recall@10": recall_at_k(recommendations, truth, 10),
        "val_ndcg@10": ndcg_at_k(recommendations, truth, 10),
        "users": len(truth),
    }


def train_pipeline(
    train: Sequence[Interaction],
    validation: Sequence[Interaction],
    catalogue_records: Sequence[dict],
    *,
    seed: int = 20261019,
    lightfm_epochs: int = 30,
    graph_epochs: int = 40,
    compare_variants: bool = False,
) -> TrainedPipeline:
    """Fit all serving objects in memory using train_base and val_ranker only."""
    from scripts.build_models import build_index
    from scripts.train_stage1 import _registry_from_catalogue
    from scripts.train_stage2 import (
        build_ranker_dataset,
        full_catalogue_score_maps,
    )
    from apps.api.ml.ranking import fit_rankers

    registry = _registry_from_catalogue(list(catalogue_records))
    registry["stage1"]["random_state"] = seed
    # build_index is the same registry projection used by the training scripts.
    order, index = build_index(list(catalogue_records))
    if order != registry["catalogue"] or index != registry["stage1"]["item_features"]:
        raise ValueError("catalogue projection changed while training")
    catalogue = list(order)
    records = {str(record["id"]): record for record in catalogue_records}
    pipeline = TrainedPipeline(
        registry=registry,
        records=records,
        catalogue=catalogue,
        popularity_counts=dict(Counter(
            row.item_id for row in train if row.weight > 0
        )),
        item_vectors=_feature_vectors(registry, catalogue),
    )

    graph_model = None
    graph = None
    try:
        graph_model, graph = _fit_graph_variant(
            registry,
            train,
            list(catalogue_records),
            catalogue,
            seed=seed,
            epochs=graph_epochs,
            validation=validation,
        )
        pipeline.graph_model = graph_model
        pipeline.graph = graph
    except Exception as exc:  # report the failed baseline, do not hide it
        pipeline.errors["lightgcn"] = f"LightGCN training failed: {exc}"
        pipeline.warnings.append(pipeline.errors["lightgcn"])

    try:
        pipeline.stage1_bundle = _fit_stage1_warp(
            registry, train, list(catalogue_records), seed=seed, epochs=lightfm_epochs,
            validation=validation,
        )
    except Exception as exc:
        pipeline.errors["lightfm_warp"] = f"LightFM WARP training failed: {exc}"
        pipeline.warnings.append(pipeline.errors["lightfm_warp"])

    # Score maps are fitted only from train_base.  The combined helper also
    # applies the same positive/negative history fold-in as serving.
    if pipeline.stage1_bundle is not None and graph_model is not None:
        try:
            pipeline.gcn_scores, pipeline.ml_scores = full_catalogue_score_maps(
                registry, train, pipeline.stage1_bundle, graph_model
            )
        except Exception as exc:
            pipeline.warnings.append(f"combined score maps failed: {exc}")
            pipeline.gcn_scores = (
                _graph_score_maps(registry, train, graph_model)
                if graph_model is not None else {}
            )
            pipeline.ml_scores = (
                _lightfm_score_maps(registry, train, pipeline.stage1_bundle)
                if pipeline.stage1_bundle is not None else {}
            )
    elif graph_model is not None:
        pipeline.gcn_scores = _graph_score_maps(registry, train, graph_model)
    elif pipeline.stage1_bundle is not None:
        pipeline.ml_scores = _lightfm_score_maps(registry, train, pipeline.stage1_bundle)

    if pipeline.stage1_bundle is None:
        pipeline.warnings.append("LightFM branch unavailable; graph-only degradation is explicit")
    if graph_model is None:
        pipeline.warnings.append("LightGCN branch unavailable; LightFM-only degradation is explicit")

    if pipeline.gcn_scores or pipeline.ml_scores:
        try:
            metadata: dict[str, Any] = {}
            rows, labels = build_ranker_dataset(
                registry,
                train,
                validation,
                list(catalogue_records),
                gcn_scores=pipeline.gcn_scores,
                ml_scores=pipeline.ml_scores,
                seed=seed,
                metadata=metadata,
            )
            if not rows or len(set(labels)) != 2:
                raise ValueError("val_ranker did not produce both ranker classes")
            pipeline.ranker = fit_rankers(rows, labels, random_state=seed)
            pipeline.ranker["validation_metadata"] = metadata
        except Exception as exc:
            message = f"ranker fitting failed: {exc}"
            pipeline.errors["linear"] = message
            pipeline.errors["hist_gbdt_no_mmr"] = message
            pipeline.errors["hist_gbdt_mmr"] = message
            pipeline.warnings.append(message)
    else:
        message = "ranker fitting unavailable: neither retrieval branch produced scores"
        pipeline.errors["linear"] = message
        pipeline.errors["hist_gbdt_no_mmr"] = message
        pipeline.errors["hist_gbdt_mmr"] = message
        pipeline.warnings.append(message)

    if compare_variants:
        pipeline.variant_report = _compare_graph_variants(
            pipeline,
            train,
            validation,
            catalogue_records,
            seed=seed,
            graph_epochs=graph_epochs,
        )
    return pipeline


def _compare_graph_variants(
    pipeline: TrainedPipeline,
    train: Sequence[Interaction],
    validation: Sequence[Interaction],
    records: Sequence[dict],
    *,
    seed: int,
    graph_epochs: int,
) -> list[dict[str, Any]]:
    configurations = (
        ("bpr", 0.0),
        ("bpr", 0.1),
        ("infonce", 0.0),
        ("infonce", 0.1),
    )
    report = []
    for loss_type, dropout in configurations:
        row: dict[str, Any] = {
            "loss": loss_type,
            "edge_dropout": dropout,
            "scope": "val_ranker_graph_only",
            "test_final_evaluated": False,
        }
        try:
            if loss_type == "bpr" and dropout == 0.0 and pipeline.graph_model is not None:
                model = pipeline.graph_model
            else:
                model, _graph = _fit_graph_variant(
                    pipeline.registry,
                    train,
                    list(records),
                    pipeline.catalogue,
                    seed=seed,
                    epochs=graph_epochs,
                    loss_type=loss_type,
                    edge_dropout=dropout,
                    graph=pipeline.graph,
                    validation=validation,
                )
            row.update(_validation_graph_metrics(
                model, train, validation, pipeline.catalogue
            ))
            row["status"] = "ok"
        except Exception as exc:
            row.update({
                "status": "unavailable",
                "error": str(exc),
                "val_recall@10": None,
                "val_ndcg@10": None,
                "users": 0,
            })
        report.append(row)
    return report


# ---------------------------------------------------------------------------
# User contexts and final test evaluation.
# ---------------------------------------------------------------------------


def build_user_context(
    pipeline: TrainedPipeline,
    evaluation: Mapping[str, Any],
    user: str,
) -> dict[str, Any]:
    """Build the same merged pool and ten features used by bundle-2 serving."""
    from apps.api.ml.mood_features import average_moods
    from apps.api.ml.ranking import (
        _record_genres,
        _record_moods,
        build_ranker_features,
        merge_candidate_pools,
        normalise_parallel_score_maps,
    )

    train_rows = evaluation["history_by_user"].get(user, [])
    seen = {row.item_id for row in train_rows}
    positive = {row.item_id for row in train_rows if row.weight > 0}
    eligible = [title for title in pipeline.catalogue if title not in seen]
    gcn_user = pipeline.gcn_scores.get(user, {}) or {}
    ml_user = pipeline.ml_scores.get(user, {}) or {}
    has_branch_scores = bool(gcn_user or ml_user)
    if has_branch_scores:
        merged = merge_candidate_pools(
            gcn_user, ml_user, eligible_ids=eligible
        )
    else:
        merged = []
    if not merged and eligible:
        # No branch score is not permission to invent a zero.  These neutral
        # rows are used only by the explicit popularity fallback.
        merged = [
            {
                "title_id": title,
                "gcn_score": None,
                "ml_score": None,
                "rank_gcn": None,
                "rank_ml": None,
            }
            for title in eligible
        ]
    normalised = normalise_parallel_score_maps(gcn_user, ml_user, eligible)
    # Keep a full-catalogue score projection for the two standalone models.
    # Its rows deliberately include titles outside the retrieval union.
    score_items = [
        {
            "title_id": title,
            "gcn_score": gcn_user.get(title),
            "ml_score": ml_user.get(title),
            "gcn_score_norm": normalised.get(title, (0.5, 0.5))[0],
            "ml_score_norm": normalised.get(title, (0.5, 0.5))[1],
        }
        for title in eligible
    ]
    records = pipeline.records
    items = []
    for row in merged:
        title = row["title_id"]
        item = dict(records.get(title, {"id": title}))
        item.update(row)
        item["gcn_score_norm"], item["ml_score_norm"] = normalised.get(
            title, (0.5, 0.5)
        )
        item["interaction_count"] = evaluation["popularity_counts"].get(title, 0)
        items.append(item)
    history_records = {
        title: records[title] for title in positive if title in records
    }
    user_genres: set[str] = set()
    for record in history_records.values():
        user_genres.update(_record_genres(record))
    user_moods = average_moods(
        _record_moods(record) for record in history_records.values()
    )
    features = build_ranker_features(
        items,
        user_genres=user_genres,
        user_moods=user_moods,
        positive_history=positive,
        title_records=records,
        history_records=history_records,
        popularity_counts=evaluation["popularity_counts"],
        positive_history_count=len(positive),
    )
    return {
        "user_id": user,
        "eligible_ids": eligible,
        "pool_ids": [item["title_id"] for item in items],
        "items": items,
        "score_items": score_items,
        "features": features,
        "positive_history": positive,
        "history_records": history_records,
        "has_positive_history": bool(positive),
        "has_branch_scores": has_branch_scores,
        "fallback": False,
    }


def _empty_metrics() -> dict[str, Any]:
    return {
        "recall@10": None,
        "ndcg@10": None,
        "cold_start": {"recall@10": None, "ndcg@10": None, "users": 0},
        "warm": {"recall@10": None, "ndcg@10": None, "users": 0},
        "catalog_coverage@10_percent": None,
        "ild@10": None,
        "users": 0,
    }


def _metrics_row(
    key: str,
    recommendations: Mapping[str, Sequence[str]],
    evaluation: Mapping[str, Any],
    item_vectors: Mapping[str, Any],
    latencies: Sequence[float],
    fallback_users: int,
) -> dict[str, Any]:
    metrics = cohort_metrics(
        recommendations, evaluation["relevant"], evaluation["cohorts"]
    )
    values = {
        "configuration": VARIANT_NAMES[key],
        "key": key,
        "status": "ok",
        **metrics["all"],
        "cold_start": metrics["cold_start"],
        "warm": metrics["warm"],
        "catalog_coverage@10_percent": catalogue_coverage_at_10(
            recommendations, evaluation["eligible_catalogue"]
        ),
        "ild@10": ild_at_10(recommendations, item_vectors),
        "inference_latency_ms": {
            "p50": float(__import__("numpy").percentile(latencies, 50)) if latencies else 0.0,
            "p95": float(__import__("numpy").percentile(latencies, 95)) if latencies else 0.0,
            "users": len(latencies),
        },
        "fallback_users": fallback_users,
        "users_total": len(evaluation["users"]),
    }
    # Keep the overall users field from cohort_metrics (the eligible test
    # population), while users_total makes a capped smoke run explicit.
    return values


def _unavailable_row(key: str, message: str, latencies: Sequence[float]) -> dict[str, Any]:
    row = {
        "configuration": VARIANT_NAMES[key],
        "key": key,
        "status": "unavailable",
        "error": message,
        **_empty_metrics(),
        "inference_latency_ms": {
            "p50": float(__import__("numpy").percentile(latencies, 50)) if latencies else None,
            "p95": float(__import__("numpy").percentile(latencies, 95)) if latencies else None,
            "users": len(latencies),
        },
        "fallback_users": 0,
        "users_total": 0,
    }
    return row


def evaluate_pipeline(
    split: Any,
    records: Sequence[dict],
    pipeline: TrainedPipeline,
    *,
    seed: int = 20261019,
    lightfm_epochs: int = 30,
    graph_epochs: int = 40,
    max_test_users: int | None = None,
    compare_variants: bool = False,
    label: str = "real",
) -> dict[str, Any]:
    """Evaluate six variants on one identical, pair-disjoint test_final."""
    evaluation = prepare_evaluation(split, records, max_test_users=max_test_users)
    users = evaluation["users"]
    # Use a seeded sample, capped at 100 users, for the latency diagnostic.
    # The sample is rebuilt inside the timer so candidate/feature work is
    # included rather than hidden in setup.
    latency_users = set(random.Random(seed).sample(users, min(100, len(users))))
    cached_contexts: dict[str, dict[str, Any]] = {}
    rows = []
    recommendations_by_variant: dict[str, dict[str, list[str]]] = {}
    for key, _name in VARIANTS:
        global_error = pipeline.errors.get(key)
        recommendations: dict[str, list[str]] = {}
        latencies: list[float] = []
        fallback_users = 0
        per_user_errors = []
        if global_error is None:
            for user in users:
                timed = user in latency_users
                started = time.perf_counter() if timed else 0.0
                try:
                    if timed:
                        context = build_user_context(pipeline, evaluation, user)
                    else:
                        if user not in cached_contexts:
                            cached_contexts[user] = build_user_context(
                                pipeline, evaluation, user
                            )
                        context = cached_contexts[user]
                    context["fallback"] = False
                    titles = pipeline.rank(key, context)
                except Exception as exc:
                    per_user_errors.append(f"{user}: {exc}")
                    continue
                elapsed = (time.perf_counter() - started) * 1000.0 if timed else 0.0
                if titles is None:
                    per_user_errors.append(f"{user}: ranker returned no result")
                    continue
                recommendations[user] = list(dict.fromkeys(titles))
                fallback_users += int(bool(context.get("fallback")))
                if timed:
                    latencies.append(elapsed)
        if global_error is not None or per_user_errors:
            message = global_error or "; ".join(per_user_errors[:3])
            rows.append(_unavailable_row(key, message, latencies))
            recommendations_by_variant[key] = {}
            continue
        rows.append(_metrics_row(
            key,
            recommendations,
            evaluation,
            pipeline.item_vectors,
            latencies,
            fallback_users,
        ))
        recommendations_by_variant[key] = recommendations

    examples, example_warnings = _build_examples(
        pipeline, evaluation, recommendations_by_variant
    )
    audit = split_audit(split, seed)
    payload = {
        "schema_version": 1,
        "label": label,
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "config": {
            "seed": seed,
            "lightfm_epochs": lightfm_epochs,
            "graph_epochs": graph_epochs,
            "max_test_users": max_test_users,
            "compare_variants": compare_variants,
        },
        "split": audit,
        "zero_overlap": audit["zero_overlap"],
        "cohorts": {
            "cold_start_users": evaluation["evaluated_cold_start_users"],
            "warm_users": evaluation["evaluated_warm_users"],
            "evaluated_users": users,
            "positive_train_counts": evaluation["positive_train_counts"],
        },
        "latency_users": sorted(latency_users),
        "catalogue": {
            "size": len(evaluation["catalogue"]),
            "eligible_size": len(evaluation["eligible_catalogue"]),
        },
        "ablation": rows,
        "variant_comparison": pipeline.variant_report if compare_variants else [],
        "examples": examples,
        "example_warnings": example_warnings,
        "errors": pipeline.errors,
        "warnings": pipeline.warnings,
        "metrics_definition": {
            "recall_ndcg": "binary gain; mean over eligible users with positive test_final items; train+val seen titles excluded",
            "cold_start": "fewer than 3 distinct positive train_base user/item pairs",
            "warm": "at least 3 distinct positive train_base user/item pairs",
            "catalog_coverage@10_percent": "distinct Top-10 titles / all eligible catalogue titles * 100",
            "ild@10": "mean per-user mean(1 - cosine) over unique Top-10 item feature vectors",
            "latency": "per-user candidate merge + feature extraction + ranker/MMR; fitted score maps precomputed",
        },
        "test_final_evaluated": True,
        "test_final_used_for_training": False,
        "test_final_used_for_tuning": False,
    }
    return payload


# ---------------------------------------------------------------------------
# Readable defense examples and report serialization.
# ---------------------------------------------------------------------------


def _title_label(record: Mapping[str, Any], title: str) -> str:
    return str(
        record.get("title_fa")
        or record.get("title_original")
        or record.get("title_en")
        or title
    )


def _explanation_steps(
    user: str,
    title: str,
    records: Mapping[str, Any],
    positive_history: set[str],
) -> tuple[list[dict[str, Any]], list[str], str]:
    from apps.api.recommendations.explain import explain_recommendation_details

    history_records = {
        source: records[source] for source in positive_history if source in records
    }
    details = explain_recommendation_details(
        user,
        [title],
        records=records,
        positive_title_ids=positive_history,
        history_records=history_records,
    ).get(title, [])
    codes = [explanation.code for explanation in details]
    if not details:
        # The approved explainer covers shared people/series/genre/mood.  If
        # those joins are empty, use a real item-feature similarity hop rather
        # than inventing a personalised reason.  Generic type/age features are
        # excluded so a merely common catalogue feature is not presented as
        # taste evidence.
        if positive_history and title in records:
            from apps.api.ml.graph_data import lightfm_feature_strings

            def narrative_features(record: Mapping[str, Any]) -> set[str]:
                return {
                    feature for feature in lightfm_feature_strings(record)
                    if feature.startswith((
                        "genre:", "mood:", "dir:", "cast:",
                        "voice_actor:", "series:",
                    ))
                }

            candidate_features = narrative_features(records[title])
            source_features = {
                source: narrative_features(records[source])
                for source in sorted(positive_history) if source in records
            }
            similarities = {
                source: _cosine(candidate_features, features)
                for source, features in source_features.items()
            }
            if similarities:
                source = max(similarities, key=lambda key: (similarities[key], key))
                similarity = similarities[source]
                if similarity > 0:
                    return [
                        {
                            "step": 1,
                            "text": (
                                f"content_feature_similarity: {similarity:.3f} shared "
                                "narrative item features with positive train_base history"
                            ),
                            "codes": ["content_feature_similarity"],
                        },
                        {
                            "step": 2,
                            "text": f"candidate -> shared item features -> {source}",
                            "source_title_id": source,
                        },
                    ], ["content_feature_similarity"], "two_hop"
        if positive_history:
            return [
                {
                    "step": 1,
                    "text": "No shared two-hop item-feature relation with positive train_base history.",
                    "code": None,
                },
                {
                    "step": 2,
                    "text": "The learned ranking score is the fallback; no personalised relation is claimed.",
                    "source_title_id": None,
                },
            ], codes, "score_fallback"
        return [
            {
                "step": 1,
                "text": "No positive train_base history; the popularity fallback was used.",
                "code": None,
            },
            {
                "step": 2,
                "text": "Recommended by global train_base interaction frequency; no personalised two-hop claim.",
                "source_title_id": None,
            },
        ], codes, "popularity_fallback"
    sources = sorted({
        explanation.source_title_id
        for explanation in details if explanation.source_title_id
    })
    return [
        {
            "step": 1,
            "text": "; ".join(
                f"{explanation.code}: {explanation.text}" for explanation in details
            ),
            "codes": codes,
        },
        {
            "step": 2,
            "text": (
                "Shared evidence from positive train_base title(s): "
                + (", ".join(sources) if sources else "positive history")
            ),
            "source_title_ids": sources,
        },
    ], codes, "two_hop"


def _build_examples(
    pipeline: TrainedPipeline,
    evaluation: Mapping[str, Any],
    recommendations: Mapping[str, Mapping[str, Sequence[str]]],
) -> tuple[list[dict[str, Any]], list[str]]:
    # Prefer the full HistGBDT+MMR pipeline, but retain readable examples when
    # an optional model is unavailable by using the best available baseline.
    variant = next(
        (key for key in ("hist_gbdt_mmr", "hist_gbdt_no_mmr", "linear", "lightgcn", "lightfm_warp", "popularity")
         if recommendations.get(key)),
        None,
    )
    if variant is None:
        return [], ["No variant produced recommendations; defense examples are unavailable."]
    warnings = []
    examples = []
    for cohort in ("warm", "cold_start"):
        candidates = [
            user for user in evaluation["users"]
            if evaluation["cohorts"].get(user) == cohort
        ]
        # A cold user with one or two positive train items gives a genuine
        # two-hop explanation; prefer such users over zero-history fallbacks.
        candidates.sort(key=lambda user: (
            not bool(evaluation["relevant"].get(user)),
            not bool(evaluation["positive_by_user"].get(user)),
            -len(evaluation["positive_by_user"].get(user, set())),
            user,
        ))
        if not candidates:
            warnings.append(f"No evaluated {cohort} user is available for an example.")
            continue
        user = candidates[0]
        top = list(recommendations[variant].get(user, ()))[:10]
        positive = set(evaluation["positive_by_user"].get(user, set()))
        entries = []
        for rank, title in enumerate(top, start=1):
            steps, codes, status = _explanation_steps(
                user, title, pipeline.records, positive
            )
            entries.append({
                "rank": rank,
                "title_id": title,
                "title": _title_label(pipeline.records.get(title, {}), title),
                "reason_codes": codes,
                "explanation_status": status,
                "steps": steps,
            })
        examples.append({
            "cohort": cohort,
            "user_id": user,
            "variant": variant,
            "top10": entries,
        })
    return examples, warnings


def _format(value: Any, digits: int = 6) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return str(value).lower()
    if isinstance(value, (int, float)):
        return f"{float(value):.{digits}f}"
    return str(value)


def _markdown_escape(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(payload: Mapping[str, Any]) -> str:
    """Render the complete ablation report, ending with two defense examples."""
    lines = [
        "# Ablation Study",
        "",
        f"> **Label:** `{_markdown_escape(payload.get('label', 'real'))}`",
        "",
        "This report is generated by `scripts/evaluate_pipeline.py`; it is not the repository's `docs/evaluation.md`.",
        "",
        "## Split and leakage audit",
        "",
        f"- Mode: `{payload['split']['mode']}`; seed: `{payload['split']['seed']}`",
        f"- train_base: {payload['split']['counts']['train_base']}",
        f"- val_ranker: {payload['split']['counts']['val_ranker']}",
        f"- test_final: {payload['split']['counts']['test_final']}",
        f"- Zero `(user_id, item_id)` overlap: **{str(payload['zero_overlap']).lower()}**",
        f"- test_final used for training/tuning: **false**",
        "",
        "## Six-configuration ablation on one test_final",
        "",
        "| Configuration | Recall@10 | NDCG@10 | Cold Recall@10 | Cold NDCG@10 | Warm Recall@10 | Warm NDCG@10 | Coverage@10 (%) | ILD@10 | p50 ms | p95 ms | Status |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in payload["ablation"]:
        latency = row.get("inference_latency_ms") or {}
        lines.append(
            "| {configuration} | {recall} | {ndcg} | {cold_recall} | {cold_ndcg} | {warm_recall} | {warm_ndcg} | {coverage} | {ild} | {p50} | {p95} | {status} |".format(
                configuration=_markdown_escape(row["configuration"]),
                recall=_format(row.get("recall@10")),
                ndcg=_format(row.get("ndcg@10")),
                cold_recall=_format((row.get("cold_start") or {}).get("recall@10")),
                cold_ndcg=_format((row.get("cold_start") or {}).get("ndcg@10")),
                warm_recall=_format((row.get("warm") or {}).get("recall@10")),
                warm_ndcg=_format((row.get("warm") or {}).get("ndcg@10")),
                coverage=_format(row.get("catalog_coverage@10_percent")),
                ild=_format(row.get("ild@10")),
                p50=_format((latency or {}).get("p50"), 3),
                p95=_format((latency or {}).get("p95"), 3),
                status=_markdown_escape(row.get("status", "ok")),
            )
        )
    lines.extend(["", "### Cohort sizes and fallback", ""])
    for row in payload["ablation"]:
        lines.append(
            f"- **{row['configuration']}**: users={row.get('users', 0)}, "
            f"cold={row.get('cold_start', {}).get('users', 0)}, "
            f"warm={row.get('warm', {}).get('users', 0)}, "
            f"popularity-fallback users={row.get('fallback_users', 0)}"
            + (f"; error: {_markdown_escape(row['error'])}" if row.get("error") else "")
        )
    if payload.get("variant_comparison"):
        lines.extend([
            "",
            "## Validation-only graph variants",
            "",
            "These rows use `val_ranker` only; `test_final` is not used for variant selection.",
            "",
            "| Loss | edge_dropout | val Recall@10 | val NDCG@10 | Users | Status |",
            "|---|---:|---:|---:|---:|---|",
        ])
        for row in payload["variant_comparison"]:
            lines.append(
                f"| {row['loss']} | {row['edge_dropout']} | {_format(row.get('val_recall@10'))} | "
                f"{_format(row.get('val_ndcg@10'))} | {row.get('users', 0)} | {row.get('status', 'ok')} |"
            )
    if payload.get("example_warnings"):
        lines.extend(["", "## Example warnings", ""])
        lines.extend(f"- {_markdown_escape(warning)}" for warning in payload["example_warnings"])
    # Keep the two requested examples as the final report sections.  In
    # particular, do not append warnings or footnotes after the Cold-Start
    # example: slide consumers expect the examples to be the report's ending.
    lines.extend(["", "## Defense examples — Top-10 and two-step explanations", ""])
    for example in payload.get("examples", []):
        cohort_label = {"warm": "Warm", "cold_start": "Cold-Start"}.get(
            example["cohort"], example["cohort"]
        )
        lines.extend([
            f"### {cohort_label} user `{example['user_id']}`",
            "",
            f"Variant: `{example['variant']}`",
            "",
        ])
        for item in example["top10"]:
            lines.extend([
                f"{item['rank']}. **{_markdown_escape(item['title'])}** (`{item['title_id']}`)",
                "",
            ])
            for step in item["steps"]:
                source = step.get("source_title_id") or step.get("source_title_ids")
                suffix = f" — `{source}`" if source else ""
                lines.append(f"   {step['step']}. {_markdown_escape(step['text'])}{suffix}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def write_reports(output_dir: Path, payload: Mapping[str, Any]) -> tuple[Path, Path]:
    """Write only the two requested generated report files."""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "ablation_results.json"
    markdown_path = output_dir / "ablation_report.md"
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    markdown_path.write_text(render_markdown(payload), encoding="utf-8")
    return json_path, markdown_path


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, help="interaction CSV")
    parser.add_argument("--catalogue", type=Path, help="catalogue JSON")
    parser.add_argument("--from-neo4j", action="store_true", help="read interactions and catalogue from Neo4j")
    parser.add_argument("--output-dir", type=Path, default=Path("reports"))
    parser.add_argument("--seed", type=int, default=20261019)
    parser.add_argument("--lightfm-epochs", type=int, default=30)
    parser.add_argument("--graph-epochs", type=int, default=40)
    parser.add_argument("--max-test-users", type=int, default=None)
    parser.add_argument("--compare-variants", action="store_true")
    parser.add_argument("--label", default="real", help="provenance label, e.g. synthetic/smoke")
    return parser


def _read_inputs(args: argparse.Namespace):
    if args.from_neo4j:
        if args.interactions is not None or args.catalogue is not None:
            raise ValueError("--from-neo4j cannot be combined with --interactions/--catalogue")
        # The project Neo4j driver is initialized by the configured Django
        # environment.  Keep this import lazy for offline CSV/JSON usage.
        interactions = load_interactions()
        records = load_catalogue()
        return interactions, records
    if args.interactions is None or args.catalogue is None:
        raise ValueError("supply --interactions and --catalogue, or use --from-neo4j")
    return load_interactions(args.interactions), load_catalogue(args.catalogue)


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.lightfm_epochs < 0 or args.graph_epochs < 0:
        parser.error("epoch counts must be non-negative")
    if args.max_test_users is not None and args.max_test_users < 1:
        parser.error("--max-test-users must be positive")
    try:
        interactions, records = _read_inputs(args)
        # This is the sole split implementation used by the CLI.
        split = three_way_split(interactions, random_state=args.seed)
        assert_no_leakage(split)
        pipeline = train_pipeline(
            split.train_base,
            split.val_ranker,
            records,
            seed=args.seed,
            lightfm_epochs=args.lightfm_epochs,
            graph_epochs=args.graph_epochs,
            compare_variants=args.compare_variants,
        )
        # Prove that the fitted graph contains no held-out interaction edge.
        if pipeline.graph is not None:
            assert_no_leakage(split, graph=pipeline.graph)
        if pipeline.stage1_bundle is not None:
            bundle = pipeline.stage1_bundle
            dataset = bundle.dataset
            user_mapping = dataset._user_id_mapping
            # LightFM's item mapping uses catalogue positions internally;
            # translate it back to the public title IDs before checking the
            # held-out pairs.  Users who occur only in held-out windows are
            # legitimately absent from the fitted matrix.
            item_mapping = {
                title: dataset._item_id_mapping[position]
                for position, title in enumerate(pipeline.catalogue)
            }
            assert_no_leakage(
                split,
                lightfm_interactions=(
                    bundle.interactions_matrix, user_mapping, item_mapping
                ),
                require_complete_mappings=False,
            )
        payload = evaluate_pipeline(
            split,
            records,
            pipeline,
            seed=args.seed,
            lightfm_epochs=args.lightfm_epochs,
            graph_epochs=args.graph_epochs,
            max_test_users=args.max_test_users,
            compare_variants=args.compare_variants,
            label=args.label,
        )
        json_path, markdown_path = write_reports(args.output_dir, payload)
    except (ValueError, RuntimeError, AssertionError) as exc:
        parser.exit(2, f"evaluation failed: {exc}\n")
    print(json.dumps({
        "output_json": str(json_path),
        "output_markdown": str(markdown_path),
        "label": args.label,
        "zero_overlap": payload["zero_overlap"],
        "variants": len(payload["ablation"]),
        "examples": len(payload["examples"]),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
