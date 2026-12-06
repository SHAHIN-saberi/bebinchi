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

# `MODELS_DIR` is imported as a *module reference*, not a copied value: the
# loader resolves it at load time, so tests (and a relocated models directory)
# that rebind `inference.MODELS_DIR` actually take effect. A `from ... import
# MODELS_DIR` here would freeze the path at import time and silently read the
# original directory.
from . import inference as _inference
from .inference import Candidate, Engine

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
        # Feature → column index for the *user* matrix; absent in a registry
        # written before user features existed, which degrades to no age
        # feature rather than to a crash.
        self._user_feature_index: dict[str, int] = registry["stage1"].get(
            "user_features", {}
        )
        self._catalogue: list[str] = registry["catalogue"]

    @staticmethod
    def _load_pickle(relative: str):
        path = _inference.MODELS_DIR / relative
        if not path.is_file():
            raise FileNotFoundError(path)
        with path.open("rb") as handle:
            return pickle.load(handle)                # noqa: S301 - local artefact

    # -- stage 1 ------------------------------------------------------------
    def stage1_pool(self, user_id: str, exclude_ids: set[str],
                    limit: int) -> list[Candidate]:
        import numpy as np

        from apps.api.catalog import repository

        from scipy import sparse

        # `LightFM.predict` scores **pairs**, not a user against many items: the
        # i-th output is `(user_ids[i], item_ids[i])`, and the two arrays must
        # be the same length. Passing one user id with the whole catalogue is a
        # `ValueError` ("Expected the number of user IDs (1) to equal the
        # number of item IDs (N)"). So the single user's feature row is tiled
        # once per catalogue item and every pair names that same user — which
        # is exactly the shape the model documents for "score many items".
        count = len(self._catalogue)
        one_row = self._user_feature_matrix([user_id])
        user_features = sparse.csr_matrix(
            np.tile(np.asarray(one_row.todense()), (count, 1))
        )
        scores = self._stage1.predict(  # type: ignore[attr-defined]
            user_ids=np.zeros(count, dtype=np.int32),
            item_ids=np.arange(count, dtype=np.int32),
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

    def _user_feature_matrix(self, user_ids: list[str]):
        """`csr_matrix` over the approved user features (§16.12, C-478).

        Stage 1 has exactly **one** user feature family, `age_user:<bucket>`,
        and it exists only when the account has an age. Everything else about
        a user reaches the model through their interaction row, not through
        features. Building this at inference time from the stored profile is
        therefore the whole job — and it must match training exactly, which is
        why the bucket helper comes from the taxonomy module rather than being
        re-implemented here.

        An account with no age gets an all-zero row, which is what a
        zero-feature user looked like during training. That is a legitimate
        state, unlike a silently zero matrix for *every* user: rows are only
        ever built for the user being scored.
        """
        import numpy as np
        from scipy import sparse

        from apps.api.accounts.models import User
        from apps.api.catalog.taxonomy.age import age_user_bucket

        wanted = [str(value) for value in user_ids]
        ages = {
            str(key): value
            for key, value in User.objects.filter(id__in=wanted).values_list(
                "id", "age_years"
            )
        }

        rows: list[int] = []
        columns: list[int] = []
        for row, user_id in enumerate(wanted):
            bucket = age_user_bucket(ages.get(user_id))
            if bucket is None:
                continue
            index = self._user_feature_index.get(f"age_user:{bucket}")
            if index is None:
                # A registry written before this feature existed is not a
                # crash: the row has no age feature, like an account without
                # an age.
                continue
            rows.append(row)
            columns.append(index)

        width = max(1, len(self._user_feature_index))
        values = np.ones(len(rows), dtype=np.float32)
        return sparse.csr_matrix((values, (rows, columns)), shape=(len(wanted), width))

    # -- stage 2 ------------------------------------------------------------
    def rerank(self, user_id: str, candidates: list[Candidate]) -> list[Candidate]:
        if self._stage2 is None:
            raise NotImplementedError("stage 2 artefact is not registered")
        from .stage2_rerank import rerank_candidates
        from .user_features import build_taste

        # Without the user's own genres and moods, `genre_overlap` and
        # `mood_alignment` would both be 0 for everyone, and the head would
        # order the pool by stage-1 score with extra steps. `build_taste`
        # degrades to an empty taste when the graph is unavailable, which is
        # the same neutral state — but it is *read*, not assumed.
        taste = build_taste(user_id)
        if taste.is_empty:
            logger.info("rerank_without_user_taste user=%s", user_id)
        return rerank_candidates(
            self._stage2,
            user_id,
            candidates,
            user_genres=taste.genres,
            user_moods=taste.moods,
        )
