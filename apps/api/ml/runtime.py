"""Runtime scoring against trained artefacts (§16.12).

Deliberately narrow: this module loads what `train_stage1.py` and
`train_stage2.py` wrote and answers two questions — "what is the stage-1
top-200 for this user" and "what is the cascade probability for these
candidates". Training, feature assembly, and evaluation live in `data/`,
`stage1/`, `stage2/`, and `eval/`; nothing here trains.

Feature strings are the approved ones from §16.12, so a feature built at
inference time is identical to the one built at training time — a mismatch
here would silently degrade quality without any test failing.
"""

from __future__ import annotations

import logging
import pickle
from pathlib import Path

from django.conf import settings

from .inference import MODELS_DIR, Candidate, Engine

logger = logging.getLogger("bbchi")

BUCKETS = ("low", "mid", "high", "top")
RUNTIME_BUCKETS = {  # approved 0-10 intensity → feature bucket (§16.6)
    **{value: "low" for value in (1, 2, 3)},
    **{value: "mid" for value in (4, 5, 6)},
    **{value: "high" for value in (7, 8, 9)},
    10: "top",
}


def genre_feature(key: str, intensity: int | None) -> str | None:
    """`genre:<key>:<bucket>` or `None` when intensity is 0/missing."""
    if intensity is None:
        return None
    bucket = RUNTIME_BUCKETS.get(intensity)
    return f"genre:{key}:{bucket}" if bucket else None


def mood_feature(key: str, intensity: int | None) -> str | None:
    if intensity is None:
        return None
    bucket = RUNTIME_BUCKETS.get(intensity)
    return f"mood:{key}:{bucket}" if bucket else None


class TrainedEngine(Engine):
    """Loads the pickled stage-1 model and the stage-2 head if registered."""

    def __init__(self, registry: dict):
        super().__init__(registry)
        self._stage1 = self._load_pickle(registry["stage1"]["path"])
        self._stage2 = (
            self._load_pickle(registry["stage2"]["path"])
            if registry.get("stage2") else None
        )
        self._feature_index: dict[str, list[int]] = registry["stage1"]["item_features"]
        self._catalogue: list[str] = registry["catalogue"]

    @staticmethod
    def _load_pickle(relative: str):
        path = MODELS_DIR / relative
        if not path.is_file():
            raise FileNotFoundError(path)
        with path.open("rb") as handle:
            return pickle.load(handle)                # noqa: S301 - local artefact

    # -- stage 1 ------------------------------------------------------------
    def stage1_pool(self, user_id: str, exclude_ids: set[str],
                    limit: int) -> list[Candidate]:
        import numpy as np

        from apps.api.catalog import repository

        user_features = self._user_feature_rows(user_id)
        scores = self._stage1.predict(  # type: ignore[attr-defined]
            user_ids=np.zeros(1, dtype=np.int32),
            item_ids=np.arange(len(self._catalogue), dtype=np.int32),
            user_features=user_features,
            item_features=self._stage1.item_features_matrix,  # type: ignore[attr-defined]
        )
        order = np.argsort(-scores)
        picked: list[Candidate] = []
        for index in order:
            title_id = self._catalogue[int(index)]
            if title_id in exclude_ids:
                continue
            picked.append(Candidate(
                title_id=title_id,
                stage1_score=float(scores[int(index)]),
                rank=len(picked),
                genre_keys=[],          # filled below from the record
                mood_keys=[],
                age_band=None,
            ))
            if len(picked) >= limit:
                break

        records = repository.titles_by_ids([c.title_id for c in picked])
        for candidate in picked:
            record = records.get(candidate.title_id)
            if record is None:
                continue
            candidate.genre_keys = [g.key for g in record.feature_genres]
            candidate.mood_keys = [m.key for m in record.moods]
            candidate.age_band = record.age_band
        return picked

    def _user_feature_rows(self, user_id: str):
        """Placeholder: user-feature matrix comes from the training pipeline.

        Kept explicit rather than silently returning zeros, because a silent
        zero matrix would look like a working personalisation to a reader of
        the report while serving popularity.
        """
        raise NotImplementedError(
            "user-feature matrix is produced by scripts/build_models.py"
        )

    # -- stage 2 ------------------------------------------------------------
    def rerank(self, user_id: str, candidates: list[Candidate]) -> list[Candidate]:
        if self._stage2 is None:
            raise NotImplementedError("stage 2 artefact is not registered")
        from .stage2_rerank import rerank_candidates

        return rerank_candidates(self._stage2, user_id, candidates)
