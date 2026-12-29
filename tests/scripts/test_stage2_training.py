"""Stage-2 dataset wiring: real Top-200 negatives and graph affinity."""

from __future__ import annotations

import numpy as np
import pytest
from scipy import sparse

from apps.api.ml.mood_features import title_moods
from apps.api.ml.stage2.lightgcn import LightGCN, build_graph
from scripts import train_stage2


class FakeDataset:
    def __init__(self, users):
        self._user_id_mapping = {user: index for index, user in enumerate(users)}

    def build_user_features(self, rows, normalize=False):
        return sparse.csr_matrix(np.eye(len(rows), dtype=np.float32))


class FakeModel:
    def get_user_representations(self, features):
        count = features.shape[0]
        return np.zeros(count), np.arange(count * 2, dtype=float).reshape(count, 2) + 1

    def get_item_representations(self, features):
        count = features.shape[0]
        return np.zeros(count), np.arange(count * 2, dtype=float).reshape(count, 2) + 2


class FakeBundle:
    def __init__(self, users):
        self.model = FakeModel()
        self.dataset = FakeDataset(users)
        self.user_feature_matrix = None
        self.user_feature_lists = [(user, []) for user in users]
        self.item_features_matrix = sparse.eye(6, format="csr")


def test_mood_feature_conversion_matches_serving():
    features = ["mood:tense:low", "mood:warm:mid", "mood:dark:top", "mood:missing:present"]
    assert train_stage2.moods_of(features) == title_moods([
        {"key": "tense", "intensity": 2},
        {"key": "warm", "intensity": 5},
        {"key": "dark", "intensity": 10},
        {"key": "missing", "intensity": None},
    ])


def test_dataset_uses_graph_affinity_and_top_pool_negatives():
    catalogue = [f"i{index}" for index in range(6)]
    registry = {
        "catalogue": catalogue,
        "stage1": {
            "item_features": {
                "type:film": list(range(6)),
                "genre:drama:high": [0, 1],
                "genre:comedy:present": [2, 3],
            },
            "user_features": {},
        },
    }
    interactions = [
        ("u1", "i0", 1.0), ("u1", "i1", -1.0),
        ("u2", "i2", 1.0), ("u2", "i3", 1.0),
    ]
    edges = [(user, "INTERACTED", title, 1.0) for user, title, weight in interactions if weight > 0]
    edges += [("i0", "HAS_GENRE", "drama", 1.0), ("i1", "HAS_GENRE", "comedy", 1.0)]
    graph = build_graph(["u1", "u2"], catalogue, edges)
    graph_model = LightGCN(graph, dimensions=4, epochs=1, batch_size=2, seed=3).fit()
    metadata = {}
    rows, labels = train_stage2.build_dataset(
        registry, interactions, FakeBundle(["u1", "u2"]), graph_model=graph_model,
        metadata=metadata, seed=4,
    )
    assert rows and labels
    assert len(rows) == len(labels)
    assert all(len(row) == 4 for row in rows)
    assert metadata["affinity_source"] == "heterogeneous_lightgcn"
    assert metadata["negative_counts"] == [4, 4]
    assert set(labels) == {0, 1}


def test_graph_training_signature_accepts_legacy_negative_history_omission():
    class LegacyGraph:
        def affinity(self, user_id, title_ids, history=None):
            return [float(len(history)) for _title in title_ids]

    values = train_stage2._graph_affinity_with_optional_negatives(
        LegacyGraph(), "u", ["a", "b"], {"p"}, {"n"}
    )
    assert values == [1.0, 1.0]


def test_graph_edges_require_non_null_intensity_but_keep_zero():
    catalogue = [
        {
            "id": "t1",
            "content_type": "film",
            "release_year": 2013,
            "genres": [
                {"key": "drama", "intensity": None},
                {"key": "comedy", "intensity": 0},
                {"key": "children", "intensity": 4, "layer": "audience"},
            ],
            "moods": [{"key": "dark", "intensity": None}],
            "age_band": "12+",
        }
    ]
    edges = train_stage2.graph_edges(
        {"catalogue": ["t1"], "stage1": {"item_features": {}}},
        [("u1", "t1", 1.0)],
        catalogue,
    )
    assert ("t1", "HAS_GENRE", "drama", 1.0) not in edges
    assert ("t1", "HAS_MOOD", "dark", 1.0) not in edges
    # Zero is a real, non-null graph annotation even though it has no bucket.
    assert ("t1", "HAS_GENRE", "comedy", 1.0) in edges
    assert not any(edge[2] == "children" for edge in edges)
    assert ("t1", "HAS_AGE", "12+", 1.0) in edges
    assert not any(edge[1] in {"HAS_TYPE", "HAS_DECADE"} for edge in edges)


def test_graph_rejects_unapproved_stage1_only_relations():
    for relation in ("HAS_TYPE", "HAS_DECADE"):
        with pytest.raises(ValueError, match="unsupported relation"):
            build_graph(
                ["u"], ["t"], [("t", relation, "film", 1.0)]
            )


def test_registry_only_present_features_do_not_create_graph_edges():
    registry = {
        "catalogue": ["t1"],
        "stage1": {"item_features": {
            "genre:drama:present": [0], "mood:dark:present": [0],
            "genre:comedy:low": [0],
        }},
    }
    edges = train_stage2.graph_edges(registry, [], [])
    assert ("t1", "HAS_GENRE", "drama", 1.0) not in edges
    assert ("t1", "HAS_MOOD", "dark", 1.0) not in edges
    assert ("t1", "HAS_GENRE", "comedy", 1.0) in edges


def test_validation_pairs_are_masked_from_cascade_negative_pool(monkeypatch):
    monkeypatch.setattr(train_stage2, "POOL_SIZE", 6)
    catalogue = [f"i{index}" for index in range(6)]
    registry = {
        "catalogue": catalogue,
        "stage1": {"item_features": {"type:film": list(range(6))}, "user_features": {}},
    }
    interactions = [
        ("u1", "i0", 1.0), ("u1", "i1", -1.0),
        ("u2", "i2", 1.0), ("u2", "i3", 1.0),
    ]
    edges = [(user, "INTERACTED", title, 1.0)
             for user, title, weight in interactions if weight > 0]
    graph = build_graph(["u1", "u2"], catalogue, edges)
    graph_model = LightGCN(graph, dimensions=4, epochs=1, seed=3).fit()
    metadata = {}
    _rows, _labels = train_stage2.build_dataset(
        registry, interactions, FakeBundle(["u1", "u2"]),
        graph_model=graph_model, metadata=metadata,
        excluded_interactions=[("u1", "i4")],
    )
    assert metadata["stage1_pool_sizes"] == [3, 4]
    assert metadata["excluded_validation_counts"] == [1, 0]
