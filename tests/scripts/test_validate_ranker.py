from __future__ import annotations

import numpy as np

from scripts import validate_ranker


def _record(title: str) -> dict:
    return {"id": title, "genres": [], "credits": [], "release_year": 2000}


def test_candidate_pool_ndcg_keeps_retrieval_misses_in_relevant():
    train = [("u", "seen", 1.0)]
    validation = [("u", "returned", 1.0), ("u", "missed", 1.0)]
    catalogue = [_record(title) for title in ("seen", "returned", "missed")]
    scores = {"u": {"returned": 0.9}}

    predictions = validate_ranker._candidate_predictions(
        train, validation, catalogue, scores, scores, artifact=None
    )

    assert set(predictions["u"]["items"][0]) >= {"title_id"}
    assert [item["title_id"] for item in predictions["u"]["items"]] == ["returned"]
    assert predictions["u"]["relevant"] == {"returned", "missed"}


class _Model:
    def __init__(self, probabilities):
        self.probabilities = probabilities

    def predict_proba(self, _features):
        values = np.asarray(self.probabilities, dtype=float)
        return np.column_stack((1.0 - values, values))


def test_candidate_pool_metrics_do_not_overwrite_sampled_row_metrics(monkeypatch):
    metadata = {
        "row_users": ["train-user"],
        "row_titles": ["a", "b"],
        "score_source": "test_fixture",
    }
    def builder(*args, **kwargs):
        kwargs["metadata"].update(metadata)
        return [[0.0] * 10, [1.0] * 10], [0, 1]

    monkeypatch.setattr(validate_ranker, "build_ranker_dataset", builder)
    comparison = {
        "evaluation_users": ["held-out"],
        "linear": {"ndcg@10": 0.25, "users": 1},
        "hist_gbdt": {"ndcg@10": 0.75, "users": 1},
        "test_final_evaluated": False,
    }
    artifact = {
        "linear": _Model([0.9, 0.8, 0.1]),
        "hist_gbdt": _Model([0.1, 0.9, 0.8]),
        "early_stopping_fallback": False,
    }
    monkeypatch.setattr(
        validate_ranker, "fit_and_compare_rankers",
        lambda *args, **kwargs: (artifact, comparison),
    )
    monkeypatch.setattr(
        validate_ranker, "_candidate_predictions",
        lambda *args, **kwargs: {
            "held-out": {
                "items": [{"title_id": title} for title in ("p1", "p2", "other")],
                "features": [[0.0] * 10] * 3,
                "relevant": {"p1"},
            }
        },
    )
    monkeypatch.setattr("apps.api.ml.ranking.mmr_sweep", lambda *_args: [])

    report = validate_ranker.evaluate_validation([], [], [_record("p1")])
    result = report["ranker_comparison"]

    assert result["sampled_row_ndcg@10"] == {"linear": 0.25, "hist_gbdt": 0.75}
    assert result["linear"]["ndcg@10"] == 1.0
    assert result["hist_gbdt"]["ndcg@10"] == 0.5
    assert result["linear"]["recall@10"] == 1.0
    assert result["hist_gbdt"]["recall@10"] == 1.0
    assert result["metric_scope"] == "merged_candidate_pool"
    assert result["test_final_evaluated"] is False
