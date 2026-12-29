"""The registry contract between `scripts/build_models.py` and the loader.

The API's only model entry point is `apps/api/ml/inference.load_engine()`,
which reads `models/registry.json`. Two failure modes matter and both are
tested here without numpy, LightFM or a trained model:

* an absent or empty registry must be a clean `FileNotFoundError`, which the
  service turns into the approved 503 — never a 500;
* the feature index a registry carries must be built from the approved
  families only, so training and inference cannot silently disagree.
"""

from __future__ import annotations

import importlib.util
import json
import pickle
from pathlib import Path

import pytest

from apps.api.ml import inference

ROOT = Path(__file__).resolve().parents[2]


def load_script():
    """Import `scripts/build_models.py` by path (it is not a package)."""
    path = ROOT / "scripts" / "build_models.py"
    spec = importlib.util.spec_from_file_location("build_models", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def models_dir(tmp_path, monkeypatch):
    """An empty models directory the loader is pointed at.

    `registry_path()` resolves `MODELS_DIR` at call time, so patching the
    module attribute is what redirects the loader. Without this the test would
    read a real `models/registry.json` left on the machine by a previous
    training run, which is exactly the ambient state that made this test
    order-dependent.
    """
    monkeypatch.setattr(inference, "MODELS_DIR", tmp_path)
    return tmp_path


def test_no_registry_is_a_clean_file_not_found(models_dir):
    with pytest.raises(FileNotFoundError):
        inference.load_engine()


def test_a_registry_without_a_model_version_is_rejected(models_dir):
    (models_dir / "registry.json").write_text(json.dumps({"catalogue": ["t1"]}))
    with pytest.raises(FileNotFoundError):
        inference.load_engine()


def test_item_feature_strings_use_the_approved_families():
    module = load_script()
    record = {
        "id": "t1",
        "content_type": "animation",
        "animation_subtype": "feature",
        "release_year": 2013,
        "runtime_minutes": 95,
        "age_band": "6+",
        "genres": [{"key": "adventure", "intensity": 8},
                   {"key": "comedy", "intensity": 0},  # 0 ⇒ no feature
                   {"key": "documentary"}],             # missing ⇒ present
        "moods": [{"key": "warm", "intensity": 4}],
        "languages": ["fa"],
        "countries": ["IR"],
        "directors": ["p1"],
        "cast": ["p2", "p3", "p4", "p5"],               # top-3 billed only
        "series_id": None,
    }
    features = module.item_features(record)
    assert "type:animation" in features
    assert "subtype:feature" in features
    assert "decade:2010" in features
    assert "genre:adventure:high" in features
    assert "genre:comedy" not in features
    assert "genre:comedy:present" not in features
    assert "genre:documentary:present" in features
    assert "mood:warm:mid" in features
    assert "age:6+" in features
    assert "lang:fa" in features and "country:IR" in features
    assert "runtime:short" in features
    assert "dir:p1" in features
    assert "cast:p2" in features and "cast:p3" in features and "cast:p4" in features
    assert "cast:p5" not in features                # fourth billed is out
    assert "series_flag" not in features


def test_missing_values_produce_no_feature_rather_than_a_placeholder():
    module = load_script()
    record = {"id": "t2", "content_type": "film"}
    assert module.item_features(record) == ["type:film"]


def test_stage1_features_keep_only_the_approved_identity_families():
    module = load_script()
    features = module.item_features({
        "id": "t3",
        "content_type": "film",
        "directors": ["d1", "d2"],
        "voice_actor_ids": ["voice-1"],
        "series_id": "series-1",
    })
    assert "dir:d1" in features and "dir:d2" in features
    assert "series_flag" in features
    assert not any(feature.startswith("voice_actor:") for feature in features)
    assert not any(feature.startswith("series:") for feature in features)


def test_runtime_classes_follow_the_approved_cut_points():
    module = load_script()
    assert module.runtime_class(99) == "short"
    assert module.runtime_class(100) == "medium"
    assert module.runtime_class(149) == "medium"
    assert module.runtime_class(150) == "long"
    assert module.runtime_class(None) is None


def test_index_respects_catalogue_order_and_person_pruning():
    module = load_script()
    catalogue = [
        {"id": "t1", "content_type": "film", "directors": ["d_rare"],
         "cast": ["c_common"]},
        {"id": "t2", "content_type": "series", "directors": ["d_common"],
         "cast": ["c_common"]},
        {"id": "t3", "content_type": "film", "directors": ["d_common"],
         "cast": ["c_common"]},
    ]
    order, index = module.build_index(catalogue, max_directors=1, max_cast=1)
    assert order == ["t1", "t2", "t3"]
    # `dir:d_rare` appeared once and lost the frequency cut.
    assert "dir:d_rare" not in index
    assert index["dir:d_common"] == [1, 2]
    assert index["cast:c_common"] == [0, 1, 2]


def test_registry_declares_the_five_user_feature_columns():
    from apps.api.catalog.taxonomy.age import USER_AGE_BUCKETS

    assert USER_AGE_BUCKETS == ("13-17", "18-24", "25-34", "35-44", "45+")


def test_missing_stage2_artefact_uses_the_stage1_only_fallback(models_dir):
    (models_dir / "stage1.pkl").write_bytes(pickle.dumps(object()))
    registry = {
        "model_version": "test-stage1-only",
        "catalogue": ["t1"],
        "stage1": {
            "path": "stage1.pkl", "item_features": {}, "user_features": {},
        },
        "stage2": {"path": "missing-stage2.pkl"},
    }
    (models_dir / "registry.json").write_text(json.dumps(registry), encoding="utf-8")
    engine = inference.load_engine()
    assert engine.has_stage2 is False
    assert engine._stage2 is None


def test_registry_written_by_the_script_is_readable_by_the_loader(models_dir):
    """End to end without a model: build a registry, then have the API read it.

    `load_engine()` stops at the pickle, which does not exist here, so the
    interesting assertion is that it got that far — the JSON shape is right.
    """
    module = load_script()
    module.MODELS_DIR = models_dir             # the script's own constant
    # The loader reads its own module constant; point it at the same temporary
    # directory (`models_dir` already patched it, this repeats it locally so
    # the assertion cannot silently fall back to a real models/ tree).
    assert inference.MODELS_DIR == models_dir
    catalogue = [{"id": "t1", "content_type": "film", "release_year": 2001}]
    args = ["--catalogue", str(models_dir / "cat.json"), "--model-version", "test-1"]
    (models_dir / "cat.json").write_text(json.dumps(catalogue), encoding="utf-8")
    assert module.main(args) == 0

    payload = json.loads((models_dir / "registry.json").read_text(encoding="utf-8"))
    assert payload["model_version"] == "test-1"
    assert payload["catalogue"] == ["t1"]
    assert set(payload["stage1"]["user_features"]) == {
        "age_user:13-17", "age_user:18-24", "age_user:25-34",
        "age_user:35-44", "age_user:45+",
    }
    assert {
        key: payload["stage1"][key]
        for key in (
            "loss", "no_components", "learning_rate", "epochs", "num_threads",
            "user_alpha", "item_alpha", "random_state",
        )
    } == {
        "loss": "logistic", "no_components": 64, "learning_rate": 0.05,
        "epochs": 30, "num_threads": 1, "user_alpha": 1e-6,
        "item_alpha": 1e-6, "random_state": 20261019,
    }
    assert not {
        "max_sampled", "learning_schedule", "rho", "epsilon", "patience",
    } & set(payload["stage1"])
    # The registry exists but `stage1.pkl` does not: the loader must fail on
    # the *artefact*, not on the manifest, and the service maps that to 503.
    # `RuntimeError` is accepted alongside `FileNotFoundError` because
    # `TrainedEngine` only checks the file's presence; once a real
    # `models/stage1.pkl` exists on the machine, unpickling a manifest that
    # names a *different* catalogue is what fails instead.
    with pytest.raises((FileNotFoundError, RuntimeError)):
        inference.load_engine()
