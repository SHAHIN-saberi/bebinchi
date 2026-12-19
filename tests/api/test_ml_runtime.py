"""The stage-1 serving path against a real fitted model.

`FakeEngine` in `test_recommendations.py` exercises the *contract* without
LightFM, which is why the `predict` bug below was never caught: the fake had a
`stage1_pool` method of its own and never called the real one. These tests use
a small deliberately-fitted model so the actual prediction path executes.

LightFM is a build-stage artefact, not a test dependency, so the module skips
cleanly wherever it is absent (the plain `requirements.txt` suite).
"""

from __future__ import annotations

import pytest

# numpy is imported before LightFM so the module skips rather than erroring:
# `importorskip` must run before anything in the test body touches it.
np = pytest.importorskip("numpy", reason="numpy is an image dependency")
pytest.importorskip("lightfm", reason="LightFM is built in the image (C-130)")

from apps.api.ml.bundle import Bundle            # noqa: E402
from apps.api.ml.inference import Engine         # noqa: E402

pytestmark = pytest.mark.django_db


def fitted_bundle():
    """A 3-item model fitted on two users, with the approved feature families."""
    from lightfm import LightFM
    from lightfm.data import Dataset

    dataset = Dataset(user_identity_features=False, item_identity_features=False)
    dataset.fit(
        users=["a", "b"],
        items=[0, 1, 2],
        user_features=["age_user:18-24"],
        item_features=["type:film", "type:series", "genre:drama:high"],
    )
    interactions, _ = dataset.build_interactions(
        [("a", 0, 1.0), ("a", 1, 1.0), ("b", 2, 1.0)]
    )
    user_features = dataset.build_user_features(
        [("a", ["age_user:18-24"]), ("b", [])], normalize=False
    )
    item_features = dataset.build_item_features(
        [(0, ["type:film", "genre:drama:high"]), (1, ["type:film"]),
         (2, ["type:series"])],
        normalize=False,
    )
    model = LightFM(loss="logistic", no_components=4, learning_rate=0.05,
                    random_state=20261019)
    model.fit(interactions, user_features=user_features,
              item_features=item_features, epochs=5, num_threads=1)
    return Bundle(
        model=model,
        item_features_matrix=item_features,
        catalogue=["Q1", "Q2", "Q3"],
        item_feature_index={"type:film": [0, 1], "type:series": [2],
                            "genre:drama:high": [0]},
    )


class StubEngine(Engine):
    """`TrainedEngine` with only the two collaborators replaced.

    Subclassing the real `Engine` keeps `model_version`/`has_stage2` real while
    `_user_feature_matrix` is stubbed out — it needs a database row, and the
    point of these tests is the prediction call itself.
    """

    def __init__(self, bundle):
        from apps.api.ml.runtime import TrainedEngine

        self._impl = TrainedEngine.__new__(TrainedEngine)
        Engine.__init__(self, {"model_version": "test", "cat": []})
        self.bundle = bundle

    def _user_feature_matrix(self, user_ids):
        from scipy import sparse

        return sparse.csr_matrix(np.zeros((len(user_ids), 1), dtype=np.float32))


def test_predict_scores_the_whole_catalogue_for_one_user(monkeypatch) -> None:
    """Regression: `predict` scores pairs, so a single user id is a ValueError.

    The shipped code passed `user_ids=np.zeros(1)` with one item id per
    catalogue title. LightFM requires the arrays to be the same length, so the
    first real request would have failed with "Expected the number of user IDs
    (1) to equal the number of item IDs (3)".
    """
    from apps.api.catalog import repository
    from apps.api.ml.runtime import TrainedEngine

    bundle = fitted_bundle()
    engine = TrainedEngine.__new__(TrainedEngine)
    Engine.__init__(engine, registry_for(bundle))
    engine._stage1 = bundle
    engine._stage2 = None
    engine._feature_index = bundle.item_feature_index
    engine._user_feature_index = {"age_user:18-24": 0}
    engine._catalogue = bundle.catalogue

    monkeypatch.setattr(engine, "_user_feature_matrix",
                        StubEngine._user_feature_matrix.__get__(engine))
    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {})
    monkeypatch.setattr(engine, "_user_history", lambda user_id: set())

    pool = engine.stage1_pool("a", set(), 3)
    assert [candidate.title_id for candidate in pool] == ["Q3", "Q2", "Q1"] or \
           sorted(c.title_id for c in pool) == ["Q1", "Q2", "Q3"]
    assert all(np.isfinite(candidate.stage1_score) for candidate in pool)
    assert [candidate.rank for candidate in pool] == list(range(len(pool)))


def test_exclusions_and_limit_are_respected(monkeypatch) -> None:
    from apps.api.catalog import repository
    from apps.api.ml.runtime import TrainedEngine

    bundle = fitted_bundle()
    engine = TrainedEngine.__new__(TrainedEngine)
    Engine.__init__(engine, registry_for(bundle))
    engine._stage1 = bundle
    engine._stage2 = None
    engine._feature_index = bundle.item_feature_index
    engine._user_feature_index = {"age_user:18-24": 0}
    engine._catalogue = bundle.catalogue
    monkeypatch.setattr(engine, "_user_feature_matrix",
                        StubEngine._user_feature_matrix.__get__(engine))
    monkeypatch.setattr(repository, "titles_by_ids", lambda ids: {})
    monkeypatch.setattr(engine, "_user_history", lambda user_id: set())

    pool = engine.stage1_pool("a", {"Q2"}, 3)
    assert "Q2" not in {candidate.title_id for candidate in pool}
    assert len(engine.stage1_pool("a", set(), 2)) == 2


def registry_for(bundle) -> dict:
    return {
        "model_version": "test",
        "catalogue": bundle.catalogue,
        "stage1": {
            "path": "stage1.pkl",
            "item_features": bundle.item_feature_index,
            "user_features": {"age_user:18-24": 0},
        },
        "stage2": None,
    }
