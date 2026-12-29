#!/usr/bin/env python3
"""Validation-only ten-feature ranker and MMR evaluation.

No ``test_final`` collection is read or evaluated.  By default this is an
explicit deterministic fixture for pipeline testing.  For model acceptance,
pass ``--scores`` containing fitted full-catalogue scores in the form::

    {"gcn": {"user": {"title": 0.1}}, "ml": {"user": {"title": 0.2}}}

The fixture fallback is never presented as real-data/model acceptance evidence.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "apps" / "api"))
sys.path.insert(0, str(ROOT / "scripts"))

from apps.api.ml.graph_data import load_catalogue, load_interactions  # noqa: E402
from apps.api.ml.split import assert_no_leakage, three_way_split  # noqa: E402
from scripts.train_stage2 import (  # noqa: E402
    _interaction_tuple,
    build_ranker_dataset,
    fit_and_compare_rankers,
)


def _fixture_scores(train, catalogue: Sequence[str]):
    """Stable, explicitly synthetic scores for offline pipeline smoke tests."""
    users = sorted({_interaction_tuple(row)[0] for row in train if _interaction_tuple(row)[2] > 0})
    gcn: dict[str, dict[str, float]] = {}
    ml: dict[str, dict[str, float]] = {}
    for user in users:
        gcn[user] = {}
        ml[user] = {}
        for title in catalogue:
            digest = hashlib.sha256(f"{user}:{title}:gcn".encode()).digest()
            other = hashlib.sha256(f"{user}:{title}:ml".encode()).digest()
            gcn[user][title] = int.from_bytes(digest[:4], "big") / 2**32
            ml[user][title] = int.from_bytes(other[:4], "big") / 2**32
    return gcn, ml


def _read_scores(path: Path):
    payload = json.loads(path.read_text(encoding="utf-8"))
    return payload.get("gcn", {}), payload.get("ml", {})


def _candidate_predictions(
    train: Sequence,
    validation: Sequence,
    catalogue_records: Sequence[dict],
    gcn_scores,
    ml_scores,
    artifact,
):
    """Score the actual merged candidate pool for each validation user."""
    import numpy as np

    from apps.api.ml.mood_features import average_moods
    from apps.api.ml.ranking import (
        _record_genres,
        _record_moods,
        build_ranker_features,
        merge_candidate_pools,
        normalise_parallel_score_maps,
    )
    from apps.api.ml.split import collapse_interactions

    train_rows = [_interaction_tuple(row) for row in collapse_interactions(train)[0]]
    validation_rows = [_interaction_tuple(row) for row in collapse_interactions(validation)[0]]
    catalogue = [str(record["id"]) for record in catalogue_records]
    records = {str(record["id"]): record for record in catalogue_records}
    train_by_user: dict[str, list[tuple[str, float]]] = defaultdict(list)
    validation_by_user: dict[str, list[tuple[str, float]]] = defaultdict(list)
    popularity: dict[str, int] = defaultdict(int)
    for user, title, weight in train_rows:
        train_by_user[user].append((title, weight))
        popularity[title] += 1
    for user, title, weight in validation_rows:
        validation_by_user[user].append((title, weight))
    result = {}
    for user in sorted(validation_by_user):
        train_pairs = train_by_user.get(user, [])
        positive_history = {title for title, weight in train_pairs if weight > 0}
        if not positive_history:
            continue
        train_seen = {title for title, _weight in train_pairs}
        eligible = [title for title in catalogue if title not in train_seen]
        gcn_user = gcn_scores.get(user, {})
        ml_user = ml_scores.get(user, {})
        if not gcn_user and not ml_user:
            continue
        if not gcn_user:
            merged = merge_candidate_pools(
                {}, ml_user, gcn_limit=0, ml_limit=100, eligible_ids=eligible
            )
        elif not ml_user:
            merged = merge_candidate_pools(
                gcn_user, {}, gcn_limit=200, ml_limit=0, eligible_ids=eligible
            )
        else:
            merged = merge_candidate_pools(gcn_user, ml_user, eligible_ids=eligible)
        # Keep evaluation features on the same full-catalogue scale as the
        # training dataset and serving runtime.
        normalised_scores = normalise_parallel_score_maps(gcn_user, ml_user, eligible)
        items = []
        for row in merged:
            title = row["title_id"]
            # Catalogue metadata must not overwrite either branch's raw score,
            # rank, or precomputed normalization fields.
            item = dict(records.get(title, {"id": title}))
            item.update(row)
            item["gcn_score_norm"], item["ml_score_norm"] = normalised_scores.get(
                title, (0.5, 0.5)
            )
            item["title_id"] = title
            item["interaction_count"] = popularity.get(title, 0)
            items.append(item)
        if not items:
            continue
        history_records = {title: records[title] for title in positive_history if title in records}
        user_genres: set[str] = set()
        for record in history_records.values():
            user_genres |= _record_genres(record)
        user_moods = average_moods(_record_moods(record) for record in history_records.values())
        features = build_ranker_features(
            items,
            user_genres=user_genres,
            user_moods=user_moods,
            positive_history=positive_history,
            title_records=records,
            history_records=history_records,
            popularity_counts=popularity,
            positive_history_count=len(positive_history),
        )
        # Retrieval misses must reduce NDCG.  The ideal ranking includes every
        # new validation positive, even when neither retrieval branch returned
        # that title; restricting ``relevant`` to the pool would hide misses.
        relevant = {
            title for title, weight in validation_by_user[user]
            if weight > 0 and title not in train_seen
        }
        result[user] = {
            "items": items,
            "features": features,
            "relevant": relevant,
        }
    return result


def _ndcg_at_10(ranked: Sequence[str], relevant: set[str]) -> float:
    import math

    if not relevant:
        return 0.0
    hits = [index for index, title in enumerate(ranked[:10]) if title in relevant]
    ideal = sum(1.0 / math.log2(index + 2) for index in range(min(10, len(relevant))))
    return sum(1.0 / math.log2(index + 2) for index in hits) / ideal if ideal else 0.0


def evaluate_validation(
    train: Sequence,
    validation: Sequence,
    catalogue_records: Sequence[dict],
    *,
    gcn_scores=None,
    ml_scores=None,
    seed: int = 42,
    split_seed: int = 42,
) -> dict:
    """Fit/compare rankers and run MMR sweep using validation rows only."""
    import numpy as np

    from apps.api.ml.ranking import mmr_sweep, recall_at_10

    registry = {"catalogue": [str(record["id"]) for record in catalogue_records]}
    metadata: dict = {}
    rows, labels = build_ranker_dataset(
        registry,
        train,
        validation,
        catalogue_records,
        gcn_scores=gcn_scores,
        ml_scores=ml_scores,
        seed=seed,
        metadata=metadata,
    )
    if not rows or len(set(labels)) != 2:
        raise ValueError("val_ranker did not produce both ranker classes")
    artifact, comparison = fit_and_compare_rankers(
        rows,
        labels,
        users=metadata.get("row_users"),
        titles=metadata.get("row_titles"),
        seed=seed,
        fit_final=False,
    )
    # Evaluate both rankers on the actual merged candidate pool, not just the
    # three rows used for negative-sample fitting.  This makes NDCG@10 and the
    # subsequent top-50 MMR sweep measure the serving ranking problem.
    predictions = _candidate_predictions(
        train, validation, catalogue_records, gcn_scores, ml_scores, artifact
    )
    held_out = set(comparison.get("evaluation_users") or [])
    selected_users = held_out or set(predictions)
    sampled_row_metrics = {
        name: comparison[name]["ndcg@10"] for name in ("linear", "hist_gbdt")
    }
    sampled_row_recalls = {
        name: comparison[name]["recall@10"]
        for name in ("linear", "hist_gbdt") if "recall@10" in comparison[name]
    }
    by_user: dict[str, list[dict]] = defaultdict(list)
    relevant: dict[str, set[str]] = defaultdict(set)
    for name in ("linear", "hist_gbdt"):
        scores = []
        recalls = []
        model = artifact[name]
        for user in sorted(selected_users):
            data = predictions.get(user)
            if not data:
                continue
            probabilities = np.asarray(model.predict_proba(data["features"]))[:, 1]
            items = []
            for item, probability in zip(data["items"], probabilities):
                ranked_item = dict(item)
                ranked_item["probability"] = float(probability)
                items.append(ranked_item)
            items.sort(key=lambda item: (-item["probability"], item["title_id"]))
            ranked = [item["title_id"] for item in items]
            scores.append(_ndcg_at_10(ranked, data["relevant"]))
            recalls.append(recall_at_10(ranked, data["relevant"]))
            if name == "hist_gbdt":
                by_user[user] = items
                relevant[user] = data["relevant"]
        comparison[name] = {
            "ndcg@10": float(np.mean(scores)) if scores else 0.0,
            "recall@10": float(np.mean(recalls)) if recalls else 0.0,
            "users": len(scores),
        }
    comparison["sampled_row_ndcg@10"] = sampled_row_metrics
    if sampled_row_recalls:
        comparison["sampled_row_recall@10"] = sampled_row_recalls
    comparison["candidate_pool_evaluation"] = True
    comparison["metric_scope"] = "merged_candidate_pool"
    comparison["early_stopping_fallback"] = bool(artifact.get("early_stopping_fallback", False))
    sweep = mmr_sweep(by_user, relevant)
    return {
        "split": {
            "mode": "val_ranker_only",
            "split_seed": split_seed,
            "train_base": len(train),
            "val_ranker": len(validation),
            "test_final_evaluated": False,
        },
        "score_source": metadata.get("score_source", "unknown"),
        "negative_sampling": {
            "hard_negative_counts": metadata.get("hard_negative_counts", []),
            "random_negative_counts": metadata.get("random_negative_counts", []),
            "ratio": "50% hard / 50% random per positive when pools are available",
            "skipped": metadata.get("skipped", []),
        },
        "ranker_comparison": comparison,
        "mmr_sweep": sweep,
        "evaluation_users": sorted(by_user),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, required=True)
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--scores", type=Path, default=None,
                        help="optional fitted gcn/ml score JSON; otherwise explicit fixture")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument(
        "--split-seed", type=int, default=None,
        help="split seed (default: the value of --seed)",
    )
    args = parser.parse_args(argv)
    split_seed = args.split_seed if args.split_seed is not None else args.seed

    catalogue_records = load_catalogue(args.catalogue)
    interactions = load_interactions(args.interactions)
    split = three_way_split(interactions, random_state=split_seed)
    assert_no_leakage(split)
    train = list(split.train_base)
    validation = list(split.val_ranker)
    if args.scores:
        gcn_scores, ml_scores = _read_scores(args.scores)
        source = "fitted_score_json"
    else:
        gcn_scores, ml_scores = _fixture_scores(train, [record["id"] for record in catalogue_records])
        source = "deterministic_fixture_not_model_acceptance"
    report = evaluate_validation(
        train, validation, catalogue_records,
        gcn_scores=gcn_scores, ml_scores=ml_scores, seed=args.seed,
        split_seed=split_seed,
    )
    report["score_source"] = source
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"wrote {args.output}; test_final was not evaluated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
