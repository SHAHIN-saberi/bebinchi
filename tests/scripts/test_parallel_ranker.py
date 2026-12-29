"""Contract tests for parallel retrieval, ten features, MMR and rankers."""

from __future__ import annotations

import math

import numpy as np
import pytest

from apps.api.ml.ranking import (
    MONOTONIC_CST,
    RANKER_FEATURES,
    build_ranker_features,
    fit_rankers,
    make_hist_gbdt_ranker,
    merge_and_normalise_candidate_pools,
    merge_candidate_pools,
    mmr_rerank,
    mmr_sweep,
    normalise_scores,
    rank_reciprocal,
    recall_at_10,
    rerank_with_ranker,
)
from apps.api.recommendations.explain import (
    explain_recommendation_details,
    explain_recommendations,
)
from scripts.train_stage2 import (
    balanced_negative_sampling,
    build_ranker_dataset,
    fit_and_compare_rankers,
)


def test_parallel_union_is_top_200_gcn_plus_top_100_lightfm_before_exclusions():
    catalogue = [f"t{index:03d}" for index in range(400)]
    gcn = {title: float(400 - index) for index, title in enumerate(catalogue)}
    # LightFM's best hundred are disjoint from GCN's best two hundred.
    ml = {title: float(index) for index, title in enumerate(catalogue)}
    # This title is in both top lists but must occur only once.
    rows = merge_candidate_pools(gcn, ml, eligible_ids=set(catalogue[1:]))
    assert len(rows) == 300
    assert len({row["title_id"] for row in rows}) == 300
    assert "t000" not in {row["title_id"] for row in rows}
    assert rows[0]["title_id"] == "t001"
    assert rows[0]["rank_gcn"] == 0  # rank is within the eligible catalogue
    assert all(row["gcn_score"] is not None for row in rows)
    assert all(row["ml_score"] is not None for row in rows)


def test_duplicate_title_keeps_best_score_and_one_rank():
    rows = merge_candidate_pools(
        [
            {"title_id": "a", "gcn_score": 1.0},
            {"title_id": "a", "gcn_score": 3.0},
            {"title_id": "b", "gcn_score": 2.0},
        ],
        {},
        gcn_limit=3,
        ml_limit=0,
    )
    assert [row["title_id"] for row in rows] == ["a", "b"]
    assert rows[0]["gcn_score"] == 3.0
    assert rows[0]["rank_gcn"] == 0
    assert rows[1]["rank_gcn"] == 1


def test_normalisation_is_per_user_and_ties_are_neutral():
    rows = merge_and_normalise_candidate_pools(
        {"a": 4.0, "b": 4.0, "c": 1.0},
        {"a": 9.0, "b": 3.0, "c": 3.0},
        gcn_limit=3,
        ml_limit=3,
    )
    by_id = {row["title_id"]: row for row in rows}
    assert by_id["a"]["gcn_score_norm"] == 1.0
    assert by_id["b"]["gcn_score_norm"] == 1.0
    assert by_id["c"]["gcn_score_norm"] == 0.0
    assert by_id["b"]["ml_score_norm"] == 0.0
    assert by_id["c"]["ml_score_norm"] == 0.0
    assert normalise_scores([2.0, 2.0]) == [0.5, 0.5]
    assert normalise_scores([None, 2.0]) == [0.5, 0.5]


def test_pool_reads_explicit_missing_branch_scores_and_breaks_ties_by_id():
    rows = merge_candidate_pools(
        [{"title_id": "b", "gcn_score": 1.0}, {"title_id": "a", "gcn_score": 1.0}],
        [{"title_id": "a", "ml_score": None, "stage1_score": 99.0}],
        gcn_limit=2,
        ml_limit=1,
    )
    by_id = {row["title_id"]: row for row in rows}
    assert [row["title_id"] for row in rows[:2]] == ["a", "b"]
    assert by_id["a"]["ml_score"] is None
    assert by_id["a"]["rank_ml"] is None


def test_ranker_has_exactly_ten_features_in_contract_order():
    candidates = [
        {
            "title_id": "a", "gcn_score": 10.0, "ml_score": 20.0,
            "rank_gcn": 0, "rank_ml": 1, "genre_keys": ["drama", "comedy"],
            "moods": {"warm": 8}, "creator_ids": ("p1", "p2"),
            "release_year": 2000, "interaction_count": 3,
        },
        {
            "title_id": "b", "gcn_score": 0.0, "ml_score": 10.0,
            "rank_gcn": 1, "rank_ml": 0, "genre_keys": ["crime"],
            "moods": {"dark": 2}, "creator_ids": ("p3",),
            "release_year": 1970, "interaction_count": 0,
        },
    ]
    history = {
        "id": "h", "genres": [{"key": "drama"}],
        "moods": [{"key": "warm", "intensity": 8}],
        "credits": [{"person_id": "p1", "role": "director"}],
        "release_year": 1990,
    }
    rows = build_ranker_features(
        candidates,
        user_genres=["drama"], user_moods={"warm": 8},
        positive_history=["h"], title_records={"h": history},
        history_records={"h": history}, popularity_counts={"a": 3, "b": 0},
        positive_history_count=2,
    )
    assert len(rows) == 2
    assert all(len(row) == 10 for row in rows)
    first, second = rows
    assert first[:4] == [1.0, 1.0, 0.1, 1.0 / 11.0]
    assert second[:4] == [0.0, 0.0, 1.0 / 11.0, 0.1]
    assert first[4] == pytest.approx(0.5)
    assert first[5] == 1.0
    assert first[6] == pytest.approx(0.5)
    assert first[7] == 1.0 and second[7] == 0.0
    assert first[8] == pytest.approx(0.9)
    assert second[8] == pytest.approx(0.8)
    assert first[9] == pytest.approx(math.log1p(2))
    assert second[9] == first[9]
    assert tuple(RANKER_FEATURES) == (
        "gcn_score_norm", "ml_score_norm", "gcn_rank_recip", "ml_rank_recip",
        "genre_jaccard", "mood_alignment", "creator_overlap", "log_popularity",
        "decade_match", "user_history_len",
    )
    assert rank_reciprocal(0) == 0.1


def test_ranker_tie_break_preserves_zero_rank():
    class FixedModel:
        def predict_proba(self, rows):
            return np.asarray([[0.5, 0.5] for _row in rows])

    items = [
        {"title_id": "rank-zero", "rank": 0},
        {"title_id": "rank-one", "rank": 1},
        {"title_id": "missing-rank"},
    ]
    ranked = rerank_with_ranker(FixedModel(), items, apply_mmr=False)
    assert [item["title_id"] for item in ranked] == [
        "rank-zero", "rank-one", "missing-rank"
    ]


def test_hist_gbdt_configuration_and_monotonic_constraints():
    model = make_hist_gbdt_ranker()
    params = model.get_params()
    assert params["max_iter"] == 200
    assert params["max_depth"] == 4
    assert params["learning_rate"] == 0.05
    assert params["min_samples_leaf"] == 50
    assert params["l2_regularization"] == 1.0
    assert params["early_stopping"] is True
    assert params["random_state"] == 42
    assert tuple(params["monotonic_cst"]) == MONOTONIC_CST == (1, 1, 1, 1, 0, 0, 0, 0, 0, 0)


def test_fit_rankers_returns_both_models_scaler_and_feature_metadata():
    rng = np.random.default_rng(4)
    X = rng.normal(size=(80, 10))
    y = (X[:, 0] + X[:, 1] + 0.1 * rng.normal(size=80) > 0).astype(int)
    artifact = fit_rankers(X, y)
    assert set(("linear", "hist_gbdt", "scaler", "features", "monotonic_cst")) <= set(artifact)
    assert artifact["features"] == list(RANKER_FEATURES)
    assert artifact["scaler"] is artifact["linear"].named_steps["scaler"]
    assert artifact["linear"].predict_proba(X).shape == (80, 2)
    assert artifact["hist_gbdt"].predict_proba(X).shape == (80, 2)


def test_mmr_uses_lambda_rel_085_and_greedy_formula():
    items = [
        {"title_id": "a", "probability": 0.9, "genre_keys": ["x"]},
        {"title_id": "b", "probability": 0.8, "genre_keys": ["x"]},
        {"title_id": "c", "probability": 0.7, "genre_keys": ["y"]},
    ]
    similarity = {
        ("a", "b"): 1.0, ("a", "c"): 0.0, ("b", "c"): 0.0,
    }
    # a is selected first.  b then pays 0.15 for its similarity to a, while c
    # pays nothing, so c is selected before b.
    selected = mmr_rerank(items, lambda_rel=0.85, relevance=[0.9, 0.8, 0.7],
                          similarity=similarity, return_all=False)
    assert [item["title_id"] for item in selected] == ["a", "c", "b"]
    assert isinstance(mmr_rerank(items, lambda_rel=0.85), list)
    with pytest.raises(ValueError):
        mmr_rerank(items, lambda_rel=1.1)


def test_recall_at_10_counts_relevant_titles_only_inside_top_ten():
    ranked = [f"t{index}" for index in range(11)]
    assert recall_at_10(ranked, {"t0", "t10"}) == 0.5
    assert recall_at_10(ranked, set()) == 0.0


def test_mmr_sweep_reports_all_requested_lambdas_without_test_final():
    items = [
        {"title_id": "a", "probability": 0.9, "genre_keys": ["x"]},
        {"title_id": "b", "probability": 0.8, "genre_keys": ["y"]},
    ]
    report = mmr_sweep({"u": items}, {"u": {"a"}})
    assert [row["lambda_rel"] for row in report] == [1.0, 0.90, 0.85, 0.75]
    assert all(set(row) >= {"ndcg@10", "ild@10", "users"} for row in report)


def test_balanced_negative_sampling_is_half_hard_half_random_and_excludes_positives():
    sampled = balanced_negative_sampling(
        ["positive"], ["hard1", "hard2", "positive"], ["positive", "hard1", "hard2", "random1", "random2"],
        excluded_ids={"seen"}, seed=42,
    )
    assert sampled[0] == ("positive", 1, "positive")
    negatives = [row for row in sampled if row[1] == 0]
    assert len(negatives) == 2
    assert {row[2] for row in negatives} == {"hard_negative", "random_negative"}
    assert all(row[0] != "seen" for row in sampled)
    assert all(row[0] != "positive" for row in negatives)


def test_ranker_dataset_uses_val_labels_and_ten_features():
    records = [
        {"id": f"t{index}", "genres": [{"key": "drama"}], "release_year": 2000}
        for index in range(8)
    ]
    registry = {"catalogue": [record["id"] for record in records]}
    train = [("u", "t0", 1.0), ("u", "t1", -1.0)]
    validation = [("u", "t2", 1.0)]
    metadata = {}
    rows, labels = build_ranker_dataset(
        registry, train, validation, records,
        gcn_scores={"u": {record["id"]: float(8 - index) for index, record in enumerate(records)}},
        ml_scores={"u": {record["id"]: float(index) for index, record in enumerate(records)}},
        metadata=metadata,
    )
    assert rows and len(rows[0]) == 10
    assert len(rows) == len(labels) == len(metadata["row_users"])
    assert labels.count(1) == 1
    assert metadata["hard_negative_counts"] == [1]
    assert metadata["random_negative_counts"] == [1]
    assert metadata["test_final_evaluated"] is False


def test_ranker_dataset_handles_explicit_missing_branch_scores():
    records = [{"id": f"t{index}", "genres": []} for index in range(8)]
    gcn = {record["id"]: float(8 - index) for index, record in enumerate(records)}
    ml = {record["id"]: float(index) for index, record in enumerate(records)}
    gcn["t2"] = None
    ml["t1"] = None
    metadata = {}
    rows, labels = build_ranker_dataset(
        {"catalogue": [record["id"] for record in records]},
        [("u", "t0", 1.0), ("u", "t1", -1.0)],
        [("u", "t2", 1.0)],
        records,
        gcn_scores={"u": gcn},
        ml_scores={"u": ml},
        metadata=metadata,
    )
    assert rows and len(rows[0]) == 10
    assert labels.count(1) == 1
    assert metadata["test_final_evaluated"] is False


def test_fit_and_compare_rankers_has_linear_and_hist_metrics():
    rng = np.random.default_rng(8)
    rows = rng.normal(size=(60, 10))
    labels = (rows[:, 0] > 0).astype(int)
    users = [f"u{index // 12}" for index in range(60)]
    titles = [f"t{index}" for index in range(60)]
    artifact, comparison = fit_and_compare_rankers(rows, labels, users=users, titles=titles)
    assert "linear" in artifact and "hist_gbdt" in artifact
    assert set(comparison) >= {"linear", "hist_gbdt", "test_final_evaluated"}
    assert all("recall@10" in comparison[name] for name in ("linear", "hist_gbdt"))
    assert comparison["test_final_evaluated"] is False


def test_two_hop_offline_explanations_are_stable_and_readable():
    records = {
        "candidate": {
            "id": "candidate",
            "genres": [{"key": "drama"}],
            "moods": [{"key": "warm", "intensity": 8}],
            "credits": [
                {"person_id": "director-1", "role": "director"},
                {"person_id": "actor-1", "role": "actor"},
                {"person_id": "voice-1", "role": "voice_actor"},
            ],
            "relations": [{"relation": "part_of_series", "target_id": "series-1"}],
        },
        "positive": {
            "id": "positive",
            "genres": [{"key": "drama"}],
            "moods": [{"key": "warm", "intensity": 8}],
            "credits": [
                {"person_id": "director-1", "role": "director"},
                {"person_id": "actor-1", "role": "actor"},
                {"person_id": "voice-1", "role": "voice_actor"},
            ],
            "relations": [{"relation": "part_of_series", "target_id": "series-1"}],
        },
    }
    codes = explain_recommendations(
        "u", ["candidate"], records=records, positive_title_ids={"positive"}
    )
    assert codes["candidate"][:3] == [
        "shared_director", "shared_actor", "shared_voice_actor"
    ]
    assert len(codes["candidate"]) == 6  # service applies its stricter cap of 3
    details = explain_recommendation_details(
        "u", ["candidate"], records=records, positive_title_ids={"positive"}
    )
    assert details["candidate"][0].text
    assert details["candidate"][0].source_title_id == "positive"
    assert "shared_series" in {item.code for item in details["candidate"]}


def test_history_length_uses_unique_positive_interactions():
    records = {
        title: {"id": title, "genres": [], "credits": [], "release_year": 2000}
        for title in ("candidate", "positive-1", "positive-2")
    }
    row = build_ranker_features(
        [{"title_id": "candidate", "gcn_score": 1.0, "ml_score": 1.0}],
        positive_history=["positive-1", "positive-1", "positive-2"],
        title_records=records,
    )[0]
    assert row[9] == math.log1p(2)


def test_empty_positive_history_does_not_become_candidate_history():
    record = {
        "id": "a",
        "genres": [{"key": "drama"}],
        "credits": [{"person_id": "p1", "role": "director"}],
        "release_year": 2000,
    }
    row = build_ranker_features(
        [{"title_id": "a", "gcn_score": 1.0, "ml_score": 1.0}],
        user_genres=["drama"],
        positive_history=set(),
        history_records={},
        title_records={"a": record},
        positive_history_count=0,
    )[0]
    assert row[6] == 0.0  # no creator overlap without positive history
    assert row[8] == 0.0  # no preferred decade without positive history
    assert row[9] == 0.0


def test_precomputed_norms_and_explicit_zero_genre_semantics():
    item = {
        "title_id": "a", "gcn_score": 10.0, "ml_score": 20.0,
        "gcn_score_norm": 0.25, "ml_score_norm": 0.75,
        "rank_gcn": 0, "rank_ml": 0,
        "genres": [
            {"key": "zero", "intensity": 0},
            {"key": "drama", "intensity": None},
        ],
    }
    row = build_ranker_features(
        [item], user_genres=["drama"], positive_history_count=1,
        title_records={"a": item},
    )[0]
    assert row[:2] == [0.25, 0.75]
    assert row[4] == 1.0  # explicit zero is not a genre feature
    assert normalise_scores([1.0, 1.000000000001]) == [0.0, 1.0]
