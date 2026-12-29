"""Temporal split, ranking metrics and paired-bootstrap tests."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from scripts.evaluate import (
    Event,
    _catalogue_ids,
    _threshold_verdicts,
    paired_bootstrap,
    read_events,
    ranking_metrics,
    temporal_split,
)


def events(count: int = 12):
    return [
        Event("u1" if i % 2 else "u2", f"i{i}", 1.0,
              f"2026-01-{i + 1:02d}T00:00:00+00:00", "first_party")
        for i in range(count)
    ]


def test_global_temporal_split_has_three_ordered_windows():
    split = temporal_split(events())
    assert len(split.train) + len(split.validation) + len(split.test) == 12
    assert split.train[-1].ts_utc < split.validation[0].ts_utc
    assert split.validation[-1].ts_utc < split.test[0].ts_utc
    assert split.t1 == split.validation[0].ts_utc
    assert split.t2 == split.test[0].ts_utc


def test_temporal_split_enforces_first_party_and_movielens_minima():
    source_events = [
        Event(f"u{index % 4}", f"i{index}", 1.0,
              f"2026-01-{index + 1:02d}T00:00:00Z", source)
        for index, source in enumerate(["first_party", "movielens"] * 10)
    ]
    split = temporal_split(source_events)
    for window in (split.validation, split.test):
        first_party = sum(event.source == "first_party" for event in window)
        movielens = sum(event.source == "movielens" for event in window)
        assert first_party >= 2  # ceil(20% of 10 first-party events)
        assert movielens >= 1    # ceil(10% of 10 MovieLens events)


def test_temporal_split_fails_closed_when_a_source_cannot_reach_both_windows():
    source_events = [
        Event(f"u{index}", f"i{index}", 1.0,
              f"2026-01-{index + 1:02d}T00:00:00Z", source)
        for index, source in enumerate(["first_party"] * 5 + ["movielens"] * 5)
    ]
    with pytest.raises(ValueError, match="source minima"):
        temporal_split(source_events)


def test_temporal_split_never_splits_an_instant_between_windows():
    source_events = [
        Event(f"u{index}", f"i{index}", 1.0,
              f"2026-01-{index // 2 + 1:02d}T00:00:00Z",
              "first_party" if index % 2 == 0 else "movielens")
        for index in range(12)
    ]
    split = temporal_split(source_events)
    assert split.train[-1].ts_utc < split.validation[0].ts_utc
    assert split.validation[-1].ts_utc < split.test[0].ts_utc
    assert {event.ts_utc for event in split.train}.isdisjoint(
        event.ts_utc for event in split.validation
    )
    assert {event.ts_utc for event in split.validation}.isdisjoint(
        event.ts_utc for event in split.test
    )


def test_metrics_use_binary_gain_and_test_title_coverage():
    metrics = ranking_metrics(
        {"u": ["i1", "i2", "i3"]},
        {"u": {"i1", "i3"}},
        popularity_order=["i1", "i2", "i3"],
    )
    assert metrics["recall@10"] == 1.0
    import math
    assert metrics["ndcg@10"] == pytest.approx(
        (1.0 + 1.0 / math.log2(4)) / (1.0 + 1.0 / math.log2(3))
    )
    assert metrics["coverage"] == 1.0


def test_coverage_counts_only_the_first_ten_recommendations():
    ranked = [f"i{index}" for index in range(12)]
    metrics = ranking_metrics(
        {"u": ranked}, {"u": {"i11"}}, popularity_order=ranked,
    )
    assert metrics["recall@10"] == 0.0
    assert metrics["coverage"] == 0.0


def test_unknown_interaction_ids_cannot_extend_the_catalogue():
    with pytest.raises(ValueError, match="verified catalogue"):
        _catalogue_ids([{"id": "Q1"}], [Event("u", "raw-movie-id", 1.0, "2026-01-01T00:00:00Z")])


def test_duplicate_recommendations_do_not_consume_the_top_k_cut():
    metrics = ranking_metrics(
        {"u": ["i1"] * 10 + ["i2"]},
        {"u": {"i2"}},
        popularity_order=["i1", "i2"],
    )
    assert metrics["recall@10"] == 1.0
    assert metrics["coverage"] == 1.0


def test_mean_popularity_rank_is_a_mean_not_a_total():
    metrics = ranking_metrics(
        {"u1": ["i1"], "u2": ["i3"]},
        {"u1": {"i1"}, "u2": {"i3"}},
        popularity_order=["i1", "i2", "i3"],
    )
    # zero-based positions 0 and 2 have mean 1 (the old total was 2).
    assert metrics["mean_popularity_rank"] == pytest.approx(1.0)


def test_paired_bootstrap_uses_same_resamples_and_reports_ci():
    values = {
        "a": {"u1": {"ndcg": 1.0}, "u2": {"ndcg": 0.0}},
        "b": {"u1": {"ndcg": 0.0}, "u2": {"ndcg": 1.0}},
    }
    result = paired_bootstrap(values, repetitions=100, seeds=[4, 5])
    pair = result["pairs"]["a - b"]
    assert len(pair["seed_results"]) == 2
    assert all("ci95" in row for row in pair["seed_results"])


def test_bootstrap_does_not_invent_values_for_a_failed_seed():
    values = {
        "a": {"u1": {"ndcg": 1.0}, "u2": {"ndcg": 0.0}},
        "b": {"u1": {"ndcg": 0.0}, "u2": {"ndcg": 1.0}},
    }
    result = paired_bootstrap(
        values, repetitions=20, seeds=[4, 5],
        values_by_seed={4: values, 5: {"a": values["a"]}},
    )
    pair = result["pairs"]["a - b"]
    assert len(pair["seed_results"]) == 1
    assert result["unavailable_seeds"] == [5]
    assert pair["different"] is False


def test_failed_seed_makes_coverage_verdict_unavailable_not_zero():
    verdicts = _threshold_verdicts(
        {
            1: {"popularity": {"status": "ok", "coverage": 0.5}},
            2: {"popularity": {"status": "unavailable: failed"}},
        },
        {"seeds": [1, 2], "pairs": {}},
        {"seeds": [1, 2], "pairs": {}},
    )
    assert verdicts["mean_coverage"]["popularity"] is None
    assert verdicts["coverage_at_least_40_percent"]["popularity"] is None


def test_cli_does_not_turn_a_failed_model_into_zero_metrics(tmp_path: Path, monkeypatch):
    from scripts import evaluate as evaluate_module

    interactions = tmp_path / "interactions.csv"
    with interactions.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["user_id", "title_id", "weight", "ts_utc", "source"])
        for index, event in enumerate(events()):
            writer.writerow([
                event.user_id, event.title_id, event.weight, event.ts_utc,
                "first_party" if index % 2 == 0 else "movielens",
            ])
    catalogue = tmp_path / "catalogue.json"
    catalogue.write_text(json.dumps([{"id": f"i{index}"} for index in range(12)]), encoding="utf-8")

    class FakeModel:
        def __init__(self, name):
            self.name = name
            self.order = [f"i{index}" for index in range(12)]

        def rank(self, user_id, candidates, history):
            return [title for title in candidates if title not in history]

    def build(name, *args, **kwargs):
        if name == "lightgcn":
            raise RuntimeError("synthetic graph failure")
        return FakeModel(name)

    monkeypatch.setattr(evaluate_module, "_build_model", build)
    output = tmp_path / "evaluation.md"
    assert evaluate_module.main([
        "--interactions", str(interactions), "--catalogue", str(catalogue),
        "--output", str(output), "--seeds", "1", "--bootstrap", "5",
        "--graph-epochs", "1", "--lightfm-epochs", "1",
    ]) == 0
    report = output.read_text(encoding="utf-8")
    assert "| lightgcn | — | — | — | — | — | unavailable: synthetic graph failure |" in report
    assert "| cascade | — | — | — | — | — | unavailable:" in report
    assert '"lightgcn": null' in report


def test_evaluation_lightfm_uses_the_shared_signed_label_conversion(monkeypatch):
    import sys
    import types

    import numpy as np
    from scipy import sparse

    from scripts.evaluate import Event, LightFMModel

    class FakeDataset:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        def fit(self, **kwargs):
            return None

        def build_interactions(self, rows):
            columns = [row[1] for row in rows]
            coordinates = ([0] * len(rows), columns)
            matrix = sparse.coo_matrix(
                ([1.0] * len(rows), coordinates), shape=(1, 2)
            )
            weights = sparse.coo_matrix(
                ([row[2] for row in rows], coordinates), shape=(1, 2)
            )
            return matrix, weights

        def build_user_features(self, rows, normalize=False):
            return sparse.csr_matrix(np.ones((1, 1)))

        def build_item_features(self, rows, normalize=False):
            return sparse.csr_matrix(np.ones((2, 1)))

    class FakeLightFM:
        def __init__(self, loss, **kwargs):
            self.loss = loss
            self.fit_calls = []

        def fit(self, matrix, **kwargs):
            self.fit_calls.append((matrix, kwargs))
            return self

        def get_item_representations(self, features):
            return np.zeros(2), np.eye(2)

    lightfm_module = types.ModuleType("lightfm")
    lightfm_module.LightFM = FakeLightFM
    data_module = types.ModuleType("lightfm.data")
    data_module.Dataset = FakeDataset
    monkeypatch.setitem(sys.modules, "lightfm", lightfm_module)
    monkeypatch.setitem(sys.modules, "lightfm.data", data_module)

    model = LightFMModel(
        [
            Event("u", "i0", 2.0, "2026-01-01T00:00:00Z"),
            Event("u", "i1", -3.0, "2026-01-02T00:00:00Z"),
        ],
        [{"id": "i0"}, {"id": "i1"}],
        epochs=1,
    )
    fitted, kwargs = model.model.fit_calls[0]
    assert set(fitted.data) == {-1.0, 1.0}
    assert set(kwargs["sample_weight"].data) == {2.0, 3.0}


def test_disallowed_training_source_is_rejected(tmp_path: Path):
    path = tmp_path / "interactions.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["user_id", "title_id", "weight", "ts_utc", "source"])
        writer.writerow(["u", "i", "1", "2026-01-01T00:00:00Z", "imdb"])
    with pytest.raises(ValueError, match="disallowed"):
        read_events(path)
