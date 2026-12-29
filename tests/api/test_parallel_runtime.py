"""Runtime wiring for parallel retrieval and the ten-feature artifact."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from apps.api.ml.inference import Candidate, Engine
from apps.api.ml.runtime import TrainedEngine
from apps.api.ml.user_features import UserTaste
from apps.api.recommendations import service


def candidate(title, gcn, ml, rank=0, **kwargs):
    return Candidate(
        title_id=title, stage1_score=ml, rank=rank,
        genre_keys=kwargs.get("genre_keys", []),
        mood_keys=kwargs.get("mood_keys", []),
        age_band=kwargs.get("age_band", "12+"),
        gcn_affinity=gcn, gcn_score=gcn, ml_score=ml,
        rank_gcn=kwargs.get("rank_gcn", rank), rank_ml=kwargs.get("rank_ml", rank),
        gcn_rank=kwargs.get("rank_gcn", rank), ml_rank=kwargs.get("rank_ml", rank),
        moods=kwargs.get("moods", {}), creator_ids=kwargs.get("creator_ids", ()),
        release_year=kwargs.get("release_year"), interaction_count=kwargs.get("interaction_count", 0),
    )


class Graph:
    def __init__(self, scores):
        self.scores = scores
        self.calls = 0

    def affinity(self, user_id, title_ids, history=None, negative_history=None):
        self.calls += 1
        return np.asarray([self.scores[title] for title in title_ids], dtype=float)


def make_engine(monkeypatch, graph, catalogue):
    engine = TrainedEngine.__new__(TrainedEngine)
    Engine.__init__(engine, {
        "model_version": "parallel-test", "catalogue": catalogue,
        "stage1": {"item_features": {}, "user_features": {}},
        "stage2": {"path": "stage2.pkl"},
    })
    engine._stage1 = object()
    engine._stage2 = {"model": graph, "head": object()}
    engine._feature_index = {}
    engine._user_feature_index = {}
    engine._catalogue = list(catalogue)
    engine._user_history = lambda user_id: {"h"}
    engine._positive_history = lambda user_id, fallback: {"h"}
    engine._negative_history = lambda user_id, fallback: set()
    return engine


def test_parallel_pool_scores_both_branches_and_normalises_union(monkeypatch):
    from apps.api.catalog import repository

    catalogue = ["a", "b", "c", "d"]
    graph = Graph({"a": 0.0, "b": 4.0, "c": 3.0, "d": 2.0})
    engine = make_engine(monkeypatch, graph, catalogue)
    ml = {"a": 4.0, "b": 3.0, "c": 2.0, "d": 1.0}

    def lightfm_pool(user_id, exclude_ids, limit):
        return [candidate(title, 0.0, ml[title], index) for index, title in enumerate(catalogue)]

    engine._lightfm_pool = lightfm_pool
    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {})
    pool = engine.parallel_candidate_pool("u", set(), 200)
    assert {item.title_id for item in pool} == set(catalogue)
    assert graph.calls == 1
    by_id = {item.title_id: item for item in pool}
    assert by_id["b"].gcn_score_norm == 1.0
    assert by_id["a"].gcn_score_norm == 0.0
    assert by_id["a"].ml_score_norm == 1.0
    assert by_id["d"].ml_score_norm == 0.0
    assert by_id["b"].rank_gcn == 0
    assert by_id["a"].rank_ml == 0


def test_lightfm_pool_zero_limit_is_empty(monkeypatch):
    engine = make_engine(monkeypatch, Graph({"a": 1.0}), ["a"])
    assert engine._lightfm_pool("u", set(), 0) == []


def test_stage1_pool_falls_back_to_existing_lightfm_branch(monkeypatch):
    catalogue = ["a", "b", "c"]
    engine = make_engine(monkeypatch, Graph({title: 1.0 for title in catalogue}), catalogue)
    engine._stage2 = {"head": object()}  # no graph branch
    calls = []

    def lightfm_pool(user_id, exclude_ids, limit):
        calls.append(limit)
        return [candidate(title, 0.0, 1.0, index) for index, title in enumerate(catalogue[:limit])]

    engine._lightfm_pool = lightfm_pool
    pool = engine.stage1_pool("u", set(), 2)
    assert calls == [2]
    assert len(pool) == 2


def test_ten_feature_rerank_loads_and_attaches_bounded_explanations(monkeypatch):
    from apps.api.catalog import repository
    import apps.api.ml.user_features as user_features

    catalogue = ["a", "b"]
    graph = Graph({"a": 1.0, "b": 2.0, "h": 0.0})
    engine = make_engine(monkeypatch, graph, catalogue)

    class Head:
        def __init__(self):
            self.rows = []

        def predict_proba(self, rows):
            self.rows.extend(rows)
            return np.asarray([[0.2, 0.8] for _row in rows])

    head = Head()
    engine._stage2 = {
        "model": graph,
        "ranker": {"hist_gbdt": head, "popularity_counts": {"a": 2, "b": 0}},
    }
    records = {
        "a": {
            "id": "a", "genres": [{"key": "drama"}],
            "moods": [{"key": "warm", "intensity": 8}],
            "credits": [{"person_id": "p", "role": "director"}],
            "release_year": 2000,
        },
        "b": {"id": "b", "genres": [{"key": "crime"}], "release_year": 1980},
        "h": {
            "id": "h", "genres": [{"key": "drama"}],
            "moods": [{"key": "warm", "intensity": 8}],
            "credits": [{"person_id": "p", "role": "director"}],
            "release_year": 2000,
        },
    }
    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {key: records[key] for key in ids if key in records})
    monkeypatch.setattr(user_features, "build_taste", lambda user_id: UserTaste(genres=["drama"], moods={"warm": 8}))
    pool = [candidate("a", 1.0, 3.0, 0, rank_gcn=1, rank_ml=0), candidate("b", 2.0, 1.0, 1, rank_gcn=0, rank_ml=1)]
    ranked = engine.rerank("u", pool)
    assert len(head.rows) == 2
    assert all(len(row) == 10 for row in head.rows)
    assert all(item.probability is not None for item in ranked)
    assert all(item.reason_codes is None or len(item.reason_codes) <= 3 for item in ranked)
    assert next(item for item in ranked if item.title_id == "a").reason_codes[0] == "shared_director"


def test_legacy_candidates_with_parallel_artifact_fill_graph_affinity(monkeypatch):
    from apps.api.catalog import repository
    import apps.api.ml.user_features as user_features

    graph = Graph({"a": 1.0, "b": 2.0, "h": 0.0})
    engine = make_engine(monkeypatch, graph, ["a", "b"])

    class Head:
        def predict_proba(self, rows):
            return np.asarray([[0.5, 0.5] for _row in rows])

    engine._stage2 = {"model": graph, "ranker": {"linear": Head()}}
    pool = [candidate("a", None, None, 0), candidate("b", None, None, 1)]
    for index, item in enumerate(pool):
        item.stage1_score = float(index + 1)
        item.rank_gcn = item.gcn_rank = None
        item.rank_ml = item.ml_rank = None
    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {})
    monkeypatch.setattr(user_features, "build_taste", lambda user_id: UserTaste())

    ranked = engine.rerank("u", pool)
    assert graph.calls == 1
    assert all(item.gcn_affinity is not None for item in ranked)
    assert all(item.gcn_score is not None for item in ranked)


def test_service_reason_code_helper_never_exceeds_three():
    item = SimpleNamespace(
        reason_codes=["shared_director", "shared_actor", "shared_series", "shared_genre:drama"],
        genre_keys=[], mood_keys=[],
    )
    assert service._candidate_reason_codes(item) == [
        "shared_director", "shared_actor", "shared_series"
    ]


def test_parallel_rerank_keeps_missing_branch_neutral(monkeypatch):
    from apps.api.catalog import repository
    import apps.api.ml.user_features as user_features

    engine = make_engine(monkeypatch, Graph({"a": 1.0, "b": 2.0}), ["a", "b"])

    class Head:
        def __init__(self):
            self.rows = []

        def predict_proba(self, rows):
            self.rows.extend(rows)
            return np.asarray([[0.5, 0.5] for _row in rows])

    head = Head()
    engine._stage2 = {"model": Graph({"a": 1.0, "b": 2.0}), "ranker": {"hist_gbdt": head}}
    candidates = [
        candidate("a", 1.0, 1.0, 0, rank_gcn=0),
        candidate("b", None, 2.0, 1, rank_gcn=None, rank_ml=0),
    ]
    # Simulate the union's missing-LightFM branch without inventing a score.
    candidates[0].ml_score = None
    candidates[0].rank_ml = None
    candidates[0].ml_rank = None
    candidates[0].stage1_score = 1.0
    candidates[0].gcn_score_norm = 0.8
    candidates[0].ml_score_norm = 0.5
    candidates[1].gcn_score = None
    candidates[1].gcn_affinity = None
    candidates[1].gcn_score_norm = 0.5
    candidates[1].ml_score_norm = 1.0
    candidates[1].rank_gcn = None
    candidates[1].gcn_rank = None
    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {})
    monkeypatch.setattr(user_features, "build_taste", lambda user_id: UserTaste())
    ranked = engine.rerank("u", candidates)
    assert len(ranked) == 2
    assert head.rows[0][:2] == [0.8, 0.5]
    assert head.rows[0][3] == 0.0  # missing LightFM rank is not the GCN rank
    assert head.rows[1][:2] == [0.5, 1.0]
    assert head.rows[1][2] == 0.0  # missing GCN rank is neutral/no signal


def test_legacy_graph_head_keeps_original_stage1_pool(monkeypatch):
    catalogue = ["a", "b", "c"]
    graph = Graph({title: 1.0 for title in catalogue})
    engine = make_engine(monkeypatch, graph, catalogue)
    engine._stage2 = {"model": graph, "head": object()}
    calls = []

    def lightfm_pool(user_id, exclude_ids, limit):
        calls.append(limit)
        return [candidate(title, 0.0, 1.0, index) for index, title in enumerate(catalogue[:limit])]

    engine._lightfm_pool = lightfm_pool
    pool = engine.stage1_pool("u", set(), 2)
    assert calls == [2]
    assert len(pool) == 2
    assert graph.calls == 0


def test_lightfm_only_parallel_fallback_caps_at_one_hundred(monkeypatch):
    from apps.api.catalog import repository

    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {})

    class MissingGraph:
        def affinity(self, *args, **kwargs):
            raise NotImplementedError("graph branch unavailable")

    catalogue = [f"t{index}" for index in range(150)]
    engine = make_engine(monkeypatch, MissingGraph(), catalogue)
    engine._stage2 = {"model": MissingGraph(), "ranker": {"linear": object()}}
    engine._lightfm_pool = lambda user_id, exclude_ids, limit: [
        candidate(title, None, 1.0, index) for index, title in enumerate(catalogue[:limit])
    ]
    pool = engine.parallel_candidate_pool("u", set(), 200)
    assert len(pool) == 100


def test_lightfm_only_fallback_normalises_over_full_eligible_catalogue(monkeypatch):
    from apps.api.catalog import repository

    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {})

    class MissingGraph:
        def affinity(self, *args, **kwargs):
            raise NotImplementedError("graph branch unavailable")

    catalogue = ["a", "b", "c"]
    engine = make_engine(monkeypatch, MissingGraph(), catalogue)
    engine._stage2 = {"model": MissingGraph(), "ranker": {"linear": object()}}
    scores = {"a": 0.0, "b": 10.0, "c": 20.0}
    engine._lightfm_pool = lambda user_id, exclude_ids, limit: [
        candidate(title, None, scores[title], index)
        for index, title in enumerate(catalogue[:limit])
    ]

    pool = engine.parallel_candidate_pool("u", set(), 2)
    by_id = {item.title_id: item for item in pool}
    assert set(by_id) == {"b", "c"}
    assert by_id["c"].ml_score_norm == 1.0
    assert by_id["b"].ml_score_norm == 0.5
    assert by_id["b"].gcn_score_norm == 0.5


def test_parallel_fallback_preserves_requested_limit(monkeypatch):
    from apps.api.catalog import repository
    import apps.api.ml.user_features as user_features

    catalogue = ["a", "b", "c"]

    class MissingGraph:
        def affinity(self, *args, **kwargs):
            raise NotImplementedError("graph branch unavailable")

    class Head:
        def __init__(self):
            self.rows = []

        def predict_proba(self, rows):
            self.rows.extend(rows)
            return np.asarray([[0.5, 0.5] for _row in rows])

    head = Head()
    engine = make_engine(monkeypatch, MissingGraph(), catalogue)
    engine._stage2 = {"model": MissingGraph(), "ranker": {"linear": head}}
    calls = []

    def lightfm_pool(user_id, exclude_ids, limit):
        calls.append(limit)
        result = [candidate(title, None, 1.0, index) for index, title in enumerate(catalogue[:limit])]
        for item in result:
            item.ml_score = None  # the real LightFM-only fallback has no second stream
        return result

    engine._lightfm_pool = lightfm_pool
    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {})
    monkeypatch.setattr(user_features, "build_taste", lambda user_id: UserTaste())
    pool = engine.parallel_candidate_pool("u", set(), 2)
    assert calls == [len(catalogue)]
    assert len(pool) == 2
    ranked = engine.rerank("u", pool)
    assert len(ranked) == 2
    assert all(row[0] == 0.5 for row in head.rows)
