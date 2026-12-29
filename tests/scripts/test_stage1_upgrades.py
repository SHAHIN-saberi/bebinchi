"""Stage-1 WARP, sample-weight, identity and early-stopping contracts."""

from __future__ import annotations

import numpy as np
import pytest
from types import SimpleNamespace

from apps.api.ml.graph_data import Interaction
from apps.api.ml.stage2.lightgcn import build_graph
from scripts.train_stage1 import (
    assert_identity_mappings,
    fit_lightfm,
)


class FakeDataset:
    _user_id_mapping = {"neo4j-user": 0}
    _item_id_mapping = {0: 0}
    _user_feature_mapping = {"user:neo4j-user": 0}
    _item_feature_mapping = {"item:0": 0}


def test_training_features_use_exact_production_index_and_top_three_cast():
    from scripts.build_models import build_index
    from scripts.train_stage1 import item_feature_lists

    record = {
        "id": "t", "content_type": "film", "languages": ["fa"],
        "genres": [{"key": "drama", "intensity": None},
                   {"key": "children", "intensity": 4, "layer": "audience"}],
        "directors": ["p1", "p2"], "cast": ["c1", "c2", "c3", "c4"],
    }
    order, index = build_index([record])
    registry = {"catalogue": order, "stage1": {"item_features": index}}
    features = dict(item_feature_lists(registry, ["t"], [record]))[0]
    assert "genre:drama:present" in features
    assert "lang:fa" in features
    assert "dir:p1" in features and "dir:p2" in features
    assert {"cast:c1", "cast:c2", "cast:c3"} <= set(features)
    assert "cast:c4" not in features
    assert not any("children" in feature for feature in features)


def test_registry_catalogue_mismatch_fails_closed_instead_of_merging_features():
    from scripts.train_stage1 import item_feature_lists

    registry = {
        "catalogue": ["t"],
        "stage1": {"item_features": {"type:film": [0]}},
    }
    with pytest.raises(ValueError, match="does not match the catalogue"):
        item_feature_lists(
            registry, ["t"], [{"id": "t", "content_type": "film", "languages": ["fa"]}]
        )


def test_identity_mapping_covers_neo4j_lightfm_and_lightgcn():
    graph = build_graph(
        ["neo4j-user"], ["neo4j-item"],
        [("neo4j-user", "INTERACTED", "neo4j-item", 1.0)],
    )
    report = assert_identity_mappings(
        FakeDataset(), ["neo4j-user"], ["neo4j-item"], graph=graph
    )
    assert report["users"]["neo4j-user"]["lightgcn_node"] == "user:neo4j-user"
    assert report["items"]["neo4j-item"]["lightgcn_node"] == "title:neo4j-item"
    assert report["items"]["neo4j-item"]["lightfm_identity_feature"] == "item:0"


class FitDouble:
    def __init__(self):
        self.fit_calls = []
        self.partial_calls = []

    def fit(self, matrix, **kwargs):
        self.fit_calls.append((matrix, kwargs))
        return self

    def fit_partial(self, matrix, **kwargs):
        self.partial_calls.append((matrix, kwargs))
        return self


def test_fit_lightfm_passes_the_exact_sample_weight_matrix():
    model = FitDouble()
    matrix = object()
    weights = object()
    fit_lightfm(
        model,
        matrix,
        user_features=object(),
        item_features=object(),
        sample_weight=weights,
        epochs=2,
    )
    assert len(model.fit_calls) == 1
    assert model.fit_calls[0][1]["sample_weight"] is weights
    assert model.fit_calls[0][1]["epochs"] == 2


def test_early_stopping_restores_best_state_and_keeps_weight_on_every_epoch():
    model = FitDouble()
    calls = []

    def validation(_model, epoch):
        calls.append(epoch)
        return [0.1, 0.4, 0.2, 0.1, 0.0][epoch]

    weights = object()
    fit_lightfm(
        model,
        object(),
        user_features=object(),
        item_features=object(),
        sample_weight=weights,
        epochs=5,
        validation_callback=validation,
        patience=2,
    )
    assert calls == [0, 1, 2, 3]
    assert model.best_epoch == 1
    assert model.early_stopped_epoch == 3
    assert len(model.partial_calls) == 4
    assert all(call[1]["sample_weight"] is weights for call in model.partial_calls)


def test_logistic_fit_converts_signed_weights_to_labels_and_positive_magnitudes():
    pytest.importorskip("lightfm")
    from lightfm.data import Dataset

    dataset = Dataset(user_identity_features=True, item_identity_features=True)
    dataset.fit(users=["u"], items=[0, 1], user_features=[], item_features=[])
    matrix, weights = dataset.build_interactions([("u", 0, 2.0), ("u", 1, -3.0)])
    model = FitDouble()
    model.loss = "logistic"
    fit_lightfm(
        model, matrix, user_features=object(), item_features=object(),
        sample_weight=weights, epochs=1,
    )
    fitted_matrix, kwargs = model.fit_calls[0]
    assert set(fitted_matrix.data.tolist()) == {-1.0, 1.0}
    assert set(kwargs["sample_weight"].data.tolist()) == {2.0, 3.0}
    # The caller's matrices remain available for audit/reuse.
    assert set(matrix.data.tolist()) == {1.0}
    assert set(weights.data.tolist()) == {2.0, -3.0}


def test_logistic_input_conversion_is_shared_and_does_not_mutate_signed_matrices():
    from scipy import sparse
    from scripts.train_stage1 import _lightfm_training_inputs

    matrix = sparse.coo_matrix(([1.0, 1.0], ([0, 0], [0, 1])), shape=(1, 2))
    weights = sparse.coo_matrix(([2.0, -3.0], ([0, 0], [0, 1])), shape=(1, 2))
    converted, converted_weights = _lightfm_training_inputs(
        SimpleNamespace(loss="logistic"), matrix, weights
    )
    assert set(converted.data) == {-1.0, 1.0}
    assert set(converted_weights.data) == {2.0, 3.0}
    assert set(matrix.data) == {1.0}
    assert set(weights.data) == {2.0, -3.0}


def test_real_lightfm_warp_fit_accepts_explicit_weights():
    pytest.importorskip("lightfm")
    from lightfm import LightFM
    from lightfm.data import Dataset

    dataset = Dataset(user_identity_features=True, item_identity_features=True)
    dataset.fit(
        users=["u1", "u2"], items=[0, 1, 2],
        user_features=[], item_features=["type:film", "genre:drama:high"],
    )
    matrix, weights = dataset.build_interactions([
        ("u1", 0, 3.0), ("u1", 1, 1.0),
        ("u2", 1, 2.0), ("u2", 2, 1.0),
    ])
    user_features = dataset.build_user_features([("u1", []), ("u2", [])], normalize=False)
    item_features = dataset.build_item_features(
        [(0, ["type:film"]), (1, ["genre:drama:high"]), (2, [])], normalize=False
    )
    model = LightFM(
        loss="warp", no_components=4, max_sampled=30,
        learning_schedule="adadelta", rho=0.95, epsilon=1e-6,
        user_alpha=1e-5, item_alpha=1e-5, random_state=7,
    )
    fit_lightfm(
        model, matrix, user_features=user_features, item_features=item_features,
        sample_weight=weights, epochs=2,
    )
    assert model.loss == "warp"
    assert weights.nnz == 4
    assert np.all(np.isfinite(model.predict(np.array([0]), np.array([0]))))


def test_validation_wrapper_applies_the_same_negative_fold_in_as_runtime():
    from scripts.validate_candidates import LightFMValidationModel

    item_vectors = np.eye(3, 2, dtype=float)
    model = SimpleNamespace(
        get_item_representations=lambda features: (np.zeros(3), item_vectors),
        get_user_representations=lambda features: (np.zeros(1), np.ones((1, 2))),
    )
    dataset = SimpleNamespace(_user_id_mapping={"u": 0})
    baseline = LightFMValidationModel(
        model, dataset, np.eye(2), np.eye(3), ["i0", "i1", "i2"]
    )
    folded = LightFMValidationModel(
        model, dataset, np.eye(2), np.eye(3), ["i0", "i1", "i2"],
        negative_by_user={"u": {"i1"}}, negative_penalty=0.35,
    )
    before = baseline.scores("u")
    after = folded.scores("u")
    expected = np.asarray([before[title] for title in baseline.catalogue]) - 0.35 * (
        item_vectors @ item_vectors[1]
    )
    assert np.allclose([after[title] for title in baseline.catalogue], expected)
