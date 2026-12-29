"""Runtime history and real-affinity tests without a LightFM installation."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest
from scipy import sparse

from apps.api.accounts.models import User
from apps.api.catalog import repository
from apps.api.interactions import graph as interaction_graph
from apps.api.ml.inference import Candidate, Engine
from apps.api.ml.runtime import TrainedEngine


class FakeDataset:
    _user_id_mapping = {"known": 0}
    _user_feature_mapping = {"user:known": 0, "age_user:18-24": 1}

    def features_shape(self):
        return (1, 2)


class FakeModel:
    def __init__(self):
        self.predict_calls = 0
        self.item_calls = 0
        self.user_embeddings = np.zeros((2, 2))

    def get_item_representations(self, features):
        self.item_calls += 1
        count = features.shape[0]
        return np.zeros(count), np.eye(count, 2, dtype=float)

    def get_user_representations(self, features):
        count = features.shape[0]
        return np.zeros(count), np.ones((count, 2), dtype=float)

    def predict(self, *, item_ids, **kwargs):
        self.predict_calls += 1
        return np.arange(len(item_ids), dtype=np.float32)


class FakeBundle:
    def __init__(self):
        self.model = FakeModel()
        self.dataset = FakeDataset()
        self.user_feature_matrix = sparse.csr_matrix([[1.0, 0.0]])
        self.user_feature_lists = [("known", [])]
        self.item_features_matrix = sparse.eye(3, format="csr")

    def predict(self, *args, **kwargs):
        return self.model.predict(*args, **kwargs)


def make_engine(monkeypatch, history):
    bundle = FakeBundle()
    engine = TrainedEngine.__new__(TrainedEngine)
    Engine.__init__(engine, {
        "model_version": "test", "catalogue": ["i0", "i1", "i2"],
        "stage1": {"item_features": {}, "user_features": {"age_user:18-24": 1}},
        "stage2": None,
    })
    engine._stage1 = bundle
    engine._stage2 = None
    engine._feature_index = {}
    engine._user_feature_index = {"age_user:18-24": 1}
    engine._catalogue = ["i0", "i1", "i2"]
    engine._user_feature_matrix = lambda ids: sparse.csr_matrix([[0.0, 1.0]])
    engine._user_history = lambda user_id: history
    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {})
    return engine, bundle


def test_user_feature_fallback_uses_fitted_width_and_profile_offset(monkeypatch):
    class Ages:
        def values_list(self, *args):
            return [("new-local", 20)]

    monkeypatch.setattr(User.objects, "filter", lambda **kwargs: Ages())
    registry = {
        "model_version": "test", "catalogue": [],
        "stage1": {
            "item_features": {}, "user_features": {"age_user:18-24": 0},
            "user_identity_features": True,
        },
        "stage2": None,
    }
    engine = TrainedEngine.__new__(TrainedEngine)
    Engine.__init__(engine, registry)
    # Two training-user identity columns precede the one profile column.  The
    # legacy item-width helper must not replace this fitted user width.
    engine._stage1 = SimpleNamespace(
        model=SimpleNamespace(user_embeddings=np.zeros((3, 2))),
        dataset=SimpleNamespace(features_shape=lambda: (1, 99)),
        user_feature_matrix=None,
    )
    engine._user_feature_index = {"age_user:18-24": 0}
    matrix = engine._user_feature_matrix(["new-local"])
    assert matrix.shape == (1, 3)
    assert matrix.toarray().tolist() == [[0.0, 0.0, 1.0]]

    # The stored fitted matrix is the fallback when no model object is
    # available; the dataset's item width (99) is still irrelevant.
    engine._stage1 = SimpleNamespace(
        model=None,
        dataset=SimpleNamespace(features_shape=lambda: (1, 99)),
        user_feature_matrix=sparse.csr_matrix(np.zeros((1, 3))),
    )
    matrix = engine._user_feature_matrix(["new-local"])
    assert matrix.shape == (1, 3)
    assert matrix.toarray().tolist() == [[0.0, 0.0, 1.0]]


def test_known_history_user_uses_fitted_identity_row(monkeypatch):
    engine, bundle = make_engine(monkeypatch, {"i0"})
    pool = engine.stage1_pool("known", set(), 2)
    assert len(pool) == 2
    assert bundle.model.predict_calls == 1
    assert bundle.model.item_calls == 0


def test_new_history_user_uses_real_item_representations(monkeypatch):
    engine, bundle = make_engine(monkeypatch, {"i0", "i1"})
    pool = engine.stage1_pool("new-local", set(), 2)
    assert len(pool) == 2
    assert bundle.model.predict_calls == 0
    assert bundle.model.item_calls == 1


def test_only_empty_history_uses_cold_predict_path(monkeypatch):
    engine, bundle = make_engine(monkeypatch, set())
    engine.stage1_pool("new-local", set(), 2)
    assert bundle.model.predict_calls == 1
    assert bundle.model.item_calls == 0


def test_neutral_engagement_without_preference_uses_profile_cold_path(monkeypatch):
    engine, bundle = make_engine(monkeypatch, set())
    # Use the real graph-backed history methods rather than the test stub.
    del engine._user_history
    monkeypatch.setattr(interaction_graph, "engagement_title_ids", lambda _uid: {"neutral"})
    monkeypatch.setattr(interaction_graph, "positive_preference_title_ids", lambda _uid: set())
    monkeypatch.setattr(interaction_graph, "negative_preference_title_ids", lambda _uid: set())
    engine.stage1_pool("new-local", set(), 2)
    assert bundle.model.predict_calls == 1
    assert bundle.model.item_calls == 0


def test_unavailable_history_is_not_treated_as_empty_history(monkeypatch):
    engine, bundle = make_engine(monkeypatch, set())
    engine._user_history = lambda user_id: None
    with pytest.raises(RuntimeError, match="history unavailable"):
        engine.stage1_pool("new-local", set(), 2)
    assert bundle.model.predict_calls == 0


def test_live_positive_history_failure_does_not_turn_negatives_into_positives(monkeypatch):
    engine, bundle = make_engine(monkeypatch, {"negative"})
    del engine._user_history
    monkeypatch.setattr(interaction_graph, "engagement_title_ids", lambda _uid: {"negative"})

    def broken(_uid):
        raise RuntimeError("bolt unavailable")

    monkeypatch.setattr(interaction_graph, "positive_preference_title_ids", broken)
    with pytest.raises(RuntimeError, match="positive preference history unavailable"):
        engine.stage1_pool("new-local", set(), 2)
    assert bundle.model.predict_calls == 0


def test_live_negative_history_failure_is_not_silently_empty(monkeypatch):
    engine, bundle = make_engine(monkeypatch, {"positive", "negative"})
    del engine._user_history
    monkeypatch.setattr(interaction_graph, "engagement_title_ids", lambda _uid: {"positive", "negative"})
    monkeypatch.setattr(interaction_graph, "positive_preference_title_ids", lambda _uid: {"positive"})

    def broken(_uid):
        raise RuntimeError("bolt unavailable")

    monkeypatch.setattr(interaction_graph, "negative_preference_title_ids", broken)
    with pytest.raises(RuntimeError, match="negative preference history unavailable"):
        engine.stage1_pool("new-local", set(), 2)
    assert bundle.model.predict_calls == 0


def test_missing_graph_affinity_is_rejected(monkeypatch):
    engine, _bundle = make_engine(monkeypatch, {"i0"})
    engine._stage2 = {"head": object()}
    candidates = [Candidate(title_id="i0", stage1_score=1.0, rank=0,
                            genre_keys=[], mood_keys=[], age_band="12+")]
    with pytest.raises(NotImplementedError):
        engine._fill_gcn_affinity("known", candidates)
    assert candidates[0].gcn_affinity is None


def test_registered_graph_model_fills_candidate_affinities(monkeypatch):
    engine, _bundle = make_engine(monkeypatch, {"i0"})

    class Graph:
        def affinity(self, user_id, title_ids, history=None):
            return np.asarray([0.25, 0.5, 0.75])

    engine._stage2 = {"model": Graph(), "head": object()}
    candidates = [
        Candidate(title_id=title, stage1_score=1.0, rank=index,
                  genre_keys=[], mood_keys=[], age_band="12+")
        for index, title in enumerate(["i0", "i1", "i2"])
    ]
    engine._fill_gcn_affinity("new-local", candidates)
    assert [candidate.gcn_affinity for candidate in candidates] == [0.25, 0.5, 0.75]


def test_legacy_graph_signature_remains_readable_with_negative_history(monkeypatch):
    engine, _bundle = make_engine(monkeypatch, {"positive", "negative"})
    del engine._user_history
    monkeypatch.setattr(interaction_graph, "engagement_title_ids", lambda _uid: {"positive", "negative"})
    monkeypatch.setattr(interaction_graph, "positive_preference_title_ids", lambda _uid: {"positive"})
    monkeypatch.setattr(interaction_graph, "negative_preference_title_ids", lambda _uid: {"negative"})

    class LegacyGraph:
        def affinity(self, user_id, title_ids, history=None):
            return np.asarray([0.25 for _title in title_ids])

    engine._stage2 = {"model": LegacyGraph(), "head": object()}
    candidates = [Candidate(title_id="i0", stage1_score=1.0, rank=0,
                            genre_keys=[], mood_keys=[], age_band="12+")]
    engine._fill_gcn_affinity("new-local", candidates)
    assert candidates[0].gcn_affinity == 0.25


def test_current_graph_type_error_is_not_retried_without_negative_fold_in(monkeypatch):
    engine, _bundle = make_engine(monkeypatch, {"positive", "negative"})
    del engine._user_history
    monkeypatch.setattr(interaction_graph, "engagement_title_ids", lambda _uid: {"positive", "negative"})
    monkeypatch.setattr(interaction_graph, "positive_preference_title_ids", lambda _uid: {"positive"})
    monkeypatch.setattr(interaction_graph, "negative_preference_title_ids", lambda _uid: {"negative"})

    class BrokenGraph:
        def affinity(self, user_id, title_ids, history=None, negative_history=None):
            raise TypeError("internal graph failure")

    engine._stage2 = {"model": BrokenGraph(), "head": object()}
    candidates = [Candidate(title_id="i0", stage1_score=1.0, rank=0,
                            genre_keys=[], mood_keys=[], age_band="12+")]
    with pytest.raises(TypeError, match="internal graph failure"):
        engine._fill_gcn_affinity("new-local", candidates)


def test_negative_history_is_subtracted_for_unseen_user(monkeypatch):
    engine, _bundle = make_engine(monkeypatch, {"i0"})
    one_row = sparse.csr_matrix([[0.0, 1.0]])
    baseline = engine._history_scores("new-local", {"i0"}, one_row)
    folded = engine._history_scores(
        "new-local", {"i0"}, one_row, negative_history={"i1"}
    )
    assert not np.allclose(baseline, folded)
    # The penalty is exactly 0.35 times the negative item representation.
    expected = baseline - 0.35 * (np.eye(3, 2) @ np.eye(3, 2)[1])
    assert np.allclose(folded, expected)
