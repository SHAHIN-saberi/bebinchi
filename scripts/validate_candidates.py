#!/usr/bin/env python3
"""Validation-only ablations for the Stage-1/Stage-2 candidates.

This script intentionally has no ``test_final`` evaluation path.  It reads an
offline interactions CSV and catalogue JSON, creates the 70/15/15 split, fits
only on ``train_base`` and reports NDCG@10/Recall@10 on ``val_ranker``.
It is not the final Ranker/MMR/evaluate_pipeline work belonging to PR #2/#3.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Sequence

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
    cohort_report,
    three_way_split,
)


def _metrics(model, users: Sequence[str] | None, catalogue: Sequence[str], train, validation):
    """Rank validation users and return metrics plus explicit cohort counts.

    A user with no positive training interaction cannot be fold-in represented
    without reading validation labels, so that user is reported separately and
    never silently contributes an all-zero ranking.  Users with one or two
    training positives remain in the cold-start cohort and are evaluated.
    """
    from scripts.evaluate import ranking_metrics

    position = {title: index for index, title in enumerate(catalogue)}
    train_by_user: dict[str, set[str]] = defaultdict(set)
    positive_by_user: dict[str, set[str]] = defaultdict(set)
    relevant_by_user: dict[str, set[str]] = defaultdict(set)
    for row in train:
        train_by_user[row.user_id].add(row.item_id)
        if row.weight > 0:
            positive_by_user[row.user_id].add(row.item_id)
    for row in validation:
        if row.weight > 0 and row.item_id in position:
            relevant_by_user[row.user_id].add(row.item_id)
    validation_users = sorted(relevant_by_user)
    eligible_users = [user for user in validation_users if positive_by_user.get(user)]
    if users is None:
        users = eligible_users
    else:
        allowed = set(users)
        users = [user for user in eligible_users if user in allowed]
    recommendations = {}
    relevant = {}
    for user in users:
        seen = train_by_user.get(user, set())
        truth = relevant_by_user.get(user, set()) - seen
        if not truth:
            continue
        candidates = [title for title in catalogue if title not in seen]
        if hasattr(model, "rank"):
            ranked = model.rank(user, candidates, seen)
        else:
            scores = model.scores(user)
            ranked = sorted(candidates, key=lambda title: (-scores[title], title))
        recommendations[user] = ranked
        relevant[user] = truth
    values = ranking_metrics(recommendations, relevant, catalogue=catalogue)
    counts = {user: len(positive_by_user.get(user, set())) for user in validation_users}
    return {
        "ndcg@10": values["ndcg@10"],
        "recall@10": values["recall@10"],
        "users": len(relevant),
        "validation_users": len(validation_users),
        "eligible_users": len(eligible_users),
        "cold_start_users": sum(0 < counts[user] < 3 for user in relevant),
        "warm_users": sum(counts[user] >= 3 for user in relevant),
        "no_train_positive_users": sum(not counts[user] for user in validation_users),
    }


class LightFMValidationModel:
    def __init__(
        self, model, dataset, user_features, item_features, catalogue,
        negative_by_user=None, negative_penalty: float = 0.0,
    ):
        self.model = model
        self.dataset = dataset
        self.user_features = user_features
        self.item_features = item_features
        self.catalogue = list(catalogue)
        self.position = {title: index for index, title in enumerate(catalogue)}
        self.user_mapping = dataset._user_id_mapping
        self.negative_by_user = negative_by_user or {}
        self.negative_penalty = float(negative_penalty)

    def scores(self, user_id: str) -> dict[str, float]:
        row = self.user_mapping[user_id]
        item_biases, item_vectors = self.model.get_item_representations(
            features=self.item_features
        )
        user_biases, user_vectors = self.model.get_user_representations(
            features=self.user_features[[row]]
        )
        values = item_vectors @ user_vectors[0] + item_biases + user_biases[0]
        negative_positions = [
            self.position[title] for title in self.negative_by_user.get(user_id, set())
            if title in self.position
        ]
        if negative_positions and self.negative_penalty:
            negative_vector = item_vectors[negative_positions].mean(axis=0)
            values = values - self.negative_penalty * (item_vectors @ negative_vector)
        return {title: float(values[index]) for index, title in enumerate(self.catalogue)}

    def rank(self, user_id: str, candidates: Sequence[str], history: set[str]):
        scores = self.scores(user_id)
        return sorted(
            (title for title in candidates if title not in history),
            key=lambda title: (-scores[title], title),
        )


def run_lightfm_configuration(
    name: str,
    config: dict,
    train: Sequence[Interaction],
    validation: Sequence[Interaction],
    catalogue_records: Sequence[dict],
    *,
    seed: int,
    epochs: int,
    patience: int,
) -> dict:
    try:
        import numpy as np
        from lightfm import LightFM
        from lightfm.data import Dataset

        from scripts.build_models import build_index
        from scripts.train_stage1 import (
            FOLD_IN_NEGATIVE_PENALTY,
            _preference_rows,
            fit_lightfm,
            make_validation_callback,
        )

        # Build the same frequency-pruned feature index as the production
        # registry.  Using the unpruned encoder here would give validation a
        # different model (and would retain rare director/cast columns).
        order, feature_index = build_index(list(catalogue_records))
        catalogue = [str(value) for value in order]
        position = {title: index for index, title in enumerate(catalogue)}
        rows = _preference_rows(train, loss=config["loss"])
        users = sorted({row.user_id for row in rows})
        if not users:
            raise ValueError("no training users")
        features_by_position = [[] for _ in catalogue]
        for feature, positions in feature_index.items():
            for index in positions:
                if 0 <= index < len(features_by_position):
                    features_by_position[index].append(feature)
        feature_rows = list(enumerate(features_by_position))
        vocabulary = sorted(feature_index)
        from apps.api.catalog.taxonomy.age import USER_AGE_BUCKETS

        user_feature_vocabulary = [
            f"age_user:{bucket}" for bucket in USER_AGE_BUCKETS
        ]
        dataset = Dataset(user_identity_features=True, item_identity_features=True)
        dataset.fit(
            users=users,
            items=list(range(len(catalogue))),
            user_features=user_feature_vocabulary,
            item_features=vocabulary,
        )
        # Identity features are enabled above; no synthetic constant user
        # feature is invented for users who have no profile age.
        user_features = dataset.build_user_features(
            [(user, []) for user in users], normalize=False
        )
        item_features = dataset.build_item_features(feature_rows, normalize=False)
        matrix, weights = dataset.build_interactions(
            [(row.user_id, position[row.item_id], row.weight) for row in rows]
        )
        use_sample_weight = config.get("use_sample_weight", True)
        model = LightFM(
            loss=config["loss"],
            no_components=config["dimensions"],
            max_sampled=config.get("max_sampled", 30),
            learning_schedule=config["schedule"],
            learning_rate=config["learning_rate"],
            rho=config.get("rho", 0.95),
            epsilon=config.get("epsilon", 1e-6),
            user_alpha=config.get("user_alpha", 1e-5),
            item_alpha=config.get("item_alpha", 1e-5),
            random_state=seed,
        )
        negative_by_user = defaultdict(set)
        for row in train:
            if row.weight < 0:
                negative_by_user[row.user_id].add(row.item_id)
        negative_penalty = (
            FOLD_IN_NEGATIVE_PENALTY if config.get("fold_in_negative", True) else 0.0
        )
        early_stopping = config.get("early_stopping", True)
        callback = (
            make_validation_callback(
                dataset, user_features, item_features, train, validation, catalogue,
                negative_penalty=negative_penalty,
            )
            if early_stopping else None
        )
        fit_matrix = matrix
        fit_weights = weights if use_sample_weight else None
        if not use_sample_weight and config["loss"] == "logistic":
            # The signed weights still carry the labels even when the caller
            # requests unit sample weights.  Put them in the label matrix;
            # fit_lightfm will derive +1/-1 labels and unit weights.
            fit_matrix = matrix.copy()
            fit_matrix.data = weights.data.copy()
        fit_lightfm(
            model,
            fit_matrix,
            user_features=user_features,
            item_features=item_features,
            sample_weight=fit_weights,
            epochs=config.get("epochs", epochs),
            num_threads=1,
            validation_callback=callback,
            patience=patience if early_stopping else 0,
        )
        wrapped = LightFMValidationModel(
            model, dataset, user_features, item_features, catalogue,
            negative_by_user=negative_by_user,
            negative_penalty=negative_penalty,
        )
        result = _metrics(wrapped, None, catalogue, train, validation)
        return {
            "name": name,
            "status": "ok",
            "config": config,
            **result,
            "best_epoch": getattr(model, "best_epoch", None),
            "sample_weight_entries": int(weights.nnz) if use_sample_weight else 0,
        }
    except Exception as exc:  # report unavailable configurations, never invent metrics
        return {"name": name, "status": "unavailable", "config": config, "error": str(exc)}


def run_graph_configuration(
    name: str,
    config: dict,
    train: Sequence[Interaction],
    validation: Sequence[Interaction],
    catalogue_records: Sequence[dict],
    *,
    seed: int,
    epochs: int,
    patience: int,
    split,
) -> dict:
    try:
        from apps.api.ml.stage2.lightgcn import LightGCN, build_graph
        from scripts.train_stage2 import (
            graph_edges,
            make_graph_validation_callback,
        )
        from scripts.build_models import build_index

        catalogue = [str(record["id"]) for record in catalogue_records]
        _order, feature_index = build_index(list(catalogue_records))
        registry = {
            "catalogue": catalogue,
            "stage1": {"item_features": feature_index},
        }
        tuples = [row.as_tuple() for row in train]
        edges = graph_edges(registry, tuples, list(catalogue_records))
        users = sorted({row.user_id for row in train if row.weight > 0})
        graph = build_graph(users, catalogue, edges)
        assert_no_leakage(split, graph=graph)
        model = LightGCN(
            graph,
            dimensions=config["dimensions"],
            layers=2,
            learning_rate=0.003,
            min_lr=1e-4,
            warmup_epochs=3,
            batch_size=4096,
            epochs=epochs,
            l2=1e-4,
            seed=seed,
            loss_type=config["loss_type"],
            num_negatives=config["num_negatives"],
            temperature=0.2,
            relation_weights=(0.45, 0.25, 0.15, 0.08, 0.07),
            layer_weights=(0.2, 0.4, 0.4),
            edge_dropout=config["edge_dropout"],
            patience=patience,
        )
        callback = make_graph_validation_callback(train, validation, catalogue)
        model.fit(
            validation_callback=callback,
            epochs=epochs,
            patience=patience,
            # Validation labels may guide early stopping, but are never graph
            # edges or weighted training rows.  Test labels are not supplied.
            excluded_interactions=list(validation),
        )

        negative_by_user = defaultdict(set)
        positive_by_user = defaultdict(set)
        for row in train:
            if row.weight > 0:
                positive_by_user[row.user_id].add(row.item_id)
            elif row.weight < 0:
                negative_by_user[row.user_id].add(row.item_id)

        class GraphWrapper:
            def rank(self, user_id, candidates, history):
                values = model.affinity(
                    user_id,
                    list(candidates),
                    history=positive_by_user.get(user_id, set()),
                    negative_history=negative_by_user.get(user_id, set()),
                )
                return [
                    title for title, _value in sorted(
                        zip(candidates, values), key=lambda pair: (-pair[1], pair[0])
                    )
                    if title not in history
                ]

        result = _metrics(GraphWrapper(), None, catalogue, train, validation)
        return {
            "name": name,
            "status": "ok",
            "config": config,
            **result,
            "best_epoch": model.best_epoch,
            "best_ndcg@10": model.best_validation_ndcg_at_10,
            "negative_sampling": {
                "validation_pairs_excluded": len(validation),
                "test_pairs_used": False,
            },
        }
    except Exception as exc:
        return {"name": name, "status": "unavailable", "config": config, "error": str(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, required=True)
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("docs/validation_ablations.json"))
    parser.add_argument("--seed", type=int, default=20261019)
    parser.add_argument("--lightfm-epochs", type=int, default=40)
    parser.add_argument("--graph-epochs", type=int, default=40)
    parser.add_argument("--patience", type=int, default=5)
    parser.add_argument("--skip-lightfm", action="store_true")
    parser.add_argument("--skip-lightgcn", action="store_true")
    args = parser.parse_args(argv)

    catalogue_records = load_catalogue(args.catalogue)
    interactions = load_interactions(args.interactions)
    split = three_way_split(interactions, random_state=42)
    assert_no_leakage(split)
    train = list(split.train_base)
    validation = list(split.val_ranker)
    report = {
        "split": {
            "mode": split.mode,
            "train_base": len(train),
            "val_ranker": len(validation),
            "test_final_evaluated": False,
            "duplicate_pairs_removed": split.duplicate_pairs_removed,
            "empty_pairs_dropped": split.empty_pairs_dropped,
            **cohort_report(split),
        },
        "lightfm": [],
        "lightgcn": [],
    }
    if not args.skip_lightfm:
        configurations = [
            (
                "historical_logistic",
                {
                    "loss": "logistic", "dimensions": 64, "schedule": "adagrad",
                    "learning_rate": 0.05, "user_alpha": 1e-6, "item_alpha": 1e-6,
                    "use_sample_weight": False, "early_stopping": False,
                    "fold_in_negative": False,
                    "epochs": 30, "max_sampled": 10,
                },
            ),
            ("logistic", {"loss": "logistic", "dimensions": 64, "schedule": "adadelta", "learning_rate": 0.04}),
            ("warp", {"loss": "warp", "dimensions": 64, "schedule": "adadelta", "learning_rate": 0.04}),
            ("warp_128", {"loss": "warp", "dimensions": 128, "schedule": "adadelta", "learning_rate": 0.04}),
            ("warp_adagrad", {"loss": "warp", "dimensions": 64, "schedule": "adagrad", "learning_rate": 0.04}),
        ]
        for name, config in configurations:
            report["lightfm"].append(
                run_lightfm_configuration(
                    name, config, train, validation, catalogue_records,
                    seed=args.seed, epochs=args.lightfm_epochs, patience=args.patience,
                )
            )
    if not args.skip_lightgcn:
        configurations = [
            ("bpr_neg4_dropout0", {"loss_type": "bpr", "num_negatives": 4, "edge_dropout": 0.0, "dimensions": 128}),
            ("infonce_neg8_dropout0", {"loss_type": "infonce", "num_negatives": 8, "edge_dropout": 0.0, "dimensions": 128}),
            ("bpr_neg4_dropout0.1", {"loss_type": "bpr", "num_negatives": 4, "edge_dropout": 0.1, "dimensions": 128}),
            ("infonce_neg8_dropout0.1", {"loss_type": "infonce", "num_negatives": 8, "edge_dropout": 0.1, "dimensions": 128}),
        ]
        for name, config in configurations:
            report["lightgcn"].append(
                run_graph_configuration(
                    name, config, train, validation, catalogue_records,
                    seed=args.seed, epochs=args.graph_epochs, patience=args.patience,
                    split=split,
                )
            )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"wrote {args.output}; test_final was not evaluated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
