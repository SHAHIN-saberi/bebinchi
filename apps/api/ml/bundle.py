"""The stage-1 pickle payload.

`scripts/train_stage1.py` writes a `Bundle`, and `apps/api/ml/runtime.py`
reads `.predict` and `.item_features_matrix` off it. The class lives **here**,
not in the script, because `pickle` records a class by its import path: a
class defined in `__main__` unpickles only in the process that created it, and
the API would fail with `Can't get attribute 'Bundle'` on every request.

Keeping the item-feature matrix beside the model is deliberate. Serving used
to rebuild that matrix, and a rebuild that ordered features differently would
change every prediction without any error — the silent-degradation failure the
specification warns about for feature strings.
"""

from __future__ import annotations


class Bundle:
    """A fitted `LightFM` model plus the item matrix and order it assumes."""

    def __init__(self, model, item_features_matrix, catalogue: list[str],
                 item_feature_index: dict[str, list[int]]) -> None:
        self.model = model
        self.item_features_matrix = item_features_matrix
        self.catalogue = catalogue
        self.item_feature_index = item_feature_index

    # The loader treats the artefact as the model, so the one method it calls
    # is forwarded instead of forcing every caller to know about `bundle.model`.
    def predict(self, *args, **kwargs):
        return self.model.predict(*args, **kwargs)

    def __getattr__(self, name):
        # `model` is assigned in `__init__`, so this only fires for the model's
        # own attributes; it must not recurse before that assignment exists.
        if name == "model":
            raise AttributeError(name)
        return getattr(object.__getattribute__(self, "model"), name)

    def __repr__(self) -> str:
        return (
            f"Bundle(items={len(self.catalogue)}, "
            f"features={len(self.item_feature_index)})"
        )
