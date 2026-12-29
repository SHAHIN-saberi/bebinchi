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

import inspect
import logging
import pickle
from pathlib import Path

from django.conf import settings

from apps.api.catalog.taxonomy.age import intensity_bucket, is_missing_intensity

from .mood_features import title_moods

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
    """`genre:<key>:<bucket>` or `genre:<key>:present` without intensity.

    Wikidata genre statements are presence-only (C-513).  Dropping
    those rows removed 1,150 catalogue genres from the model; a presence
    feature preserves the graph relation without inventing an intensity.
    """
    if is_missing_intensity(intensity):
        return f"genre:{key}:present"
    bucket = intensity_bucket(intensity)
    return f"genre:{key}:{bucket}" if bucket else None


def mood_feature(key: str, intensity: int | None) -> str | None:
    if is_missing_intensity(intensity):
        return None
    bucket = intensity_bucket(intensity)
    return f"mood:{key}:{bucket}" if bucket else None


def fold_in_negative_representation(
    positive_representation,
    negative_representation,
    penalty: float = 0.35,
):
    """Subtract the negative-history vector effect from a positive vector.

    The helper is intentionally NumPy-only and accepts either one vector or a
    batch of vectors.  It is kept separate from scoring so the penalty can be
    unit-tested without a Django or LightFM installation.
    """
    import numpy as np

    positive = np.asarray(positive_representation, dtype=np.float64)
    negative = np.asarray(negative_representation, dtype=np.float64)
    if negative.size == 0:
        return positive
    return positive - float(penalty) * negative


class TrainedEngine(Engine):
    """Loads the pickled stage-1 model and the stage-2 head if registered."""

    def __init__(self, registry: dict):
        super().__init__(registry)
        self._stage1 = self._load_pickle(registry["stage1"]["path"])
        try:
            self._stage2 = (
                self._load_pickle(registry["stage2"]["path"])
                if registry.get("stage2") else None
            )
        except FileNotFoundError:
            # A registry can outlive a deleted/retrained Stage-2 artefact.  The
            # approved degradation is Stage-1-only, not a 503 for Stage 1 too.
            # Other pickle errors remain visible rather than being hidden as a
            # missing model.
            self._stage2 = None
            self.has_stage2 = False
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
    def _user_history(self, user_id: str) -> set[str] | None:
        """Read real ratings/events, or return ``None`` if the graph is down.

        The recommendation service checks the graph before calling this method.
        Keeping the direct-engine call safe for offline tests is useful, but an
        unavailable graph must never be silently interpreted as proof that a
        user has no history; the caller can therefore distinguish ``None`` from
        an actual empty set.
        """
        from apps.api.interactions import graph

        try:
            return graph.engagement_title_ids(str(user_id))
        except Exception:  # pragma: no cover - depends on the deployment graph
            logger.warning("stage1_history_unavailable user=%s", user_id, exc_info=True)
            return None

    def _positive_history(self, user_id: str, fallback: set[str]) -> set[str]:
        """Prefer strictly positive ratings/events when Neo4j is live.

        An overridden history method is a test/offline stub and retains the
        legacy fallback behavior.  On a live graph an empty positive set is
        authoritative; it must not turn negative-only history into positives.
        """
        from apps.api.interactions import graph

        if type(self)._user_history is not TrainedEngine._user_history or "_user_history" in self.__dict__:
            return fallback
        fn = getattr(graph, "positive_preference_title_ids", None)
        if fn is None:
            return fallback
        try:
            return fn(str(user_id))
        except Exception as exc:
            # Broad engagement history contains dislikes and neutral ratings;
            # using it after a failed preference query would turn negatives
            # into positive evidence.  Fail closed instead.
            logger.warning("stage1_positive_history_unavailable user=%s", user_id, exc_info=True)
            raise RuntimeError("positive preference history unavailable") from exc

    def _negative_history(self, user_id: str, fallback: set[str]) -> set[str]:
        """Read DISLIKED/SKIPPED/low-rating history without changing test stubs."""
        if type(self)._user_history is not TrainedEngine._user_history or "_user_history" in self.__dict__:
            return set()
        from apps.api.interactions import graph

        fn = getattr(graph, "negative_preference_title_ids", None)
        if fn is None:
            return set()
        try:
            return fn(str(user_id))
        except Exception as exc:
            logger.warning("stage1_negative_history_unavailable user=%s", user_id, exc_info=True)
            raise RuntimeError("negative preference history unavailable") from exc

    def _negative_penalty(self) -> float:
        bundle_value = getattr(self._stage1, "fold_in_negative_penalty", None)
        if bundle_value is None:
            bundle_value = self.registry.get("stage1", {}).get(
                "fold_in_negative_penalty", 0.35
            )
        return float(bundle_value)

    def _apply_negative_fold_in(self, scores, negative_history: set[str]):
        """Subtract negative item-vector effects from known-user scores."""
        if not negative_history:
            return scores
        model = self._stage1.model
        _item_biases, item_representations = model.get_item_representations(
            features=self._stage1.item_features_matrix
        )
        positions = {title: index for index, title in enumerate(self._catalogue)}
        negative_positions = [positions[title] for title in negative_history if title in positions]
        if not negative_positions:
            return scores
        negative_vector = item_representations[negative_positions].mean(axis=0)
        # If scores = I @ u + biases, replacing u by u-penalty*n gives
        # exactly this adjustment and leaves both bias terms unchanged.
        return scores - self._negative_penalty() * (item_representations @ negative_vector)

    def _trained_user_row(self, user_id: str):
        """Return the fitted identity+profile row for a training user, if any."""
        bundle = self._stage1
        dataset = getattr(bundle, "dataset", None)
        mapping = getattr(dataset, "_user_id_mapping", {}) if dataset is not None else {}
        if user_id not in mapping:
            return None
        matrix = getattr(bundle, "user_feature_matrix", None)
        if matrix is not None:
            return matrix[mapping[user_id]]
        lists = getattr(bundle, "user_feature_lists", None)
        if lists is not None and hasattr(dataset, "build_user_features"):
            matrix = dataset.build_user_features(lists, normalize=False)
            bundle.user_feature_matrix = matrix
            return matrix[mapping[user_id]]
        return None

    def _history_scores(
        self,
        user_id: str,
        history: set[str],
        one_row,
        negative_history: set[str] | None = None,
    ):
        """Score a local user from positive and explicit negative history.

        LightFM represents a user as a weighted sum of user-feature vectors.
        For an unseen local account there is no identity row to look up, so the
        mean positive item representation is combined with the profile row;
        ``fold_in_negative_penalty`` subtracts the mean DISLIKED/SKIPPED/low
        rating item representation before scoring.
        """
        import numpy as np

        model = self._stage1.model  # type: ignore[attr-defined]
        item_biases, item_representations = model.get_item_representations(
            features=self._stage1.item_features_matrix  # type: ignore[attr-defined]
        )
        user_biases, user_representations = model.get_user_representations(features=one_row)
        positions = {
            title_id: index for index, title_id in enumerate(self._catalogue)
        }
        history_positions = [positions[title] for title in history if title in positions]
        negative_positions = [
            positions[title] for title in (negative_history or set()) if title in positions
        ]
        if not history_positions and not negative_positions:
            return np.zeros(len(self._catalogue), dtype=np.float32)
        history_representation = (
            item_representations[history_positions].mean(axis=0)
            if history_positions
            else np.zeros(item_representations.shape[1], dtype=np.float64)
        )
        if negative_positions:
            negative_representation = item_representations[negative_positions].mean(axis=0)
            history_representation = fold_in_negative_representation(
                history_representation, negative_representation, self._negative_penalty()
            )
        user_representation = history_representation + user_representations[0]
        return (
            item_representations @ user_representation
            + item_biases
            + user_biases[0]
        )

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
        history = self._user_history(user_id)
        if history is None:
            # An unavailable graph is not evidence of an empty history.  The
            # service's popularity fallback is the only explicit zero-event
            # path; silently taking the cold branch here would hide an outage.
            raise RuntimeError("Neo4j history unavailable; refusing cold-start fallback")
        trained_row = self._trained_user_row(user_id) if history else None
        pos_history = self._positive_history(user_id, history) if history else set()
        negative_history = self._negative_history(user_id, history) if history else set()
        if history and trained_row is not None:
            # A training user retains both its identity feature and profile
            # features; this is the real-history path, not the cold path.
            user_features = sparse.csr_matrix(
                np.tile(np.asarray(trained_row.todense()), (count, 1))
            )
            scores = self._stage1.predict(  # type: ignore[attr-defined]
                user_ids=np.zeros(count, dtype=np.int32),
                item_ids=np.arange(count, dtype=np.int32),
                user_features=user_features,
                item_features=self._stage1.item_features_matrix,  # type: ignore[attr-defined]
            )
            scores = self._apply_negative_fold_in(scores, negative_history)
        elif history and (pos_history or negative_history):
            if negative_history:
                scores = self._history_scores(
                    user_id, pos_history, one_row, negative_history=negative_history
                )
            else:
                # Keep the original three-argument call for lightweight test
                # doubles and older bundled models.
                scores = self._history_scores(user_id, pos_history, one_row)
        else:
            # An actually empty preference history uses the profile-only cold
            # path.  A neutral rating can make engagement non-empty without
            # providing a positive or negative preference vector.
            user_features = sparse.csr_matrix(
                np.tile(np.asarray(one_row.todense()), (count, 1))
            )
            scores = self._stage1.predict(  # type: ignore[attr-defined]
                user_ids=np.zeros(count, dtype=np.int32),
                item_ids=np.arange(count, dtype=np.int32),
                user_features=user_features,
                item_features=self._stage1.item_features_matrix,  # type: ignore[attr-defined]
            )
        order = np.argsort(-scores, kind="stable")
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
                moods={},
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
            candidate.moods = title_moods(record.moods)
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
        dataset = getattr(self._stage1, "dataset", None)
        dataset_mapping = getattr(dataset, "_user_feature_mapping", {}) if dataset is not None else {}
        stored_matrix = getattr(self._stage1, "user_feature_matrix", None)
        model = getattr(self._stage1, "model", None)
        embeddings = getattr(model, "user_embeddings", None)
        model_width = (
            int(embeddings.shape[0])
            if embeddings is not None and hasattr(embeddings, "shape") else None
        )
        if model_width is not None:
            # LightFM stores user_embeddings as [n_user_features, n_components].
            # This is the fitted input width, not the latent component count.
            width = model_width
        elif stored_matrix is not None and hasattr(stored_matrix, "shape"):
            # The fitted matrix includes LightFM's identity columns as well as
            # the profile columns when the model itself is unavailable.
            width = int(stored_matrix.shape[1])
        elif dataset is not None and hasattr(dataset, "user_features_shape"):
            # LightFM 1.17 exposes user_features_shape().  Its legacy
            # features_shape() belongs to the *item* matrix and must not be
            # used as a user-feature width.
            width = int(dataset.user_features_shape()[1])
        else:
            # Last-resort legacy registry fallback.  A real fitted artefact
            # always has one of the authoritative widths above.
            width = max(self._user_feature_index.values(), default=-1) + 1

        # build_models.py stores age-bucket positions in the profile-only
        # registry.  LightFM Dataset inserts one identity column per training
        # user before those profile columns.  When the Dataset mapping is not
        # available, recover that offset from the fitted width and registry
        # vocabulary; using the registry position directly would activate the
        # first training user's identity instead of the account's age.
        profile_offset = 0
        identity_features = bool(
            getattr(self, "registry", {}).get("stage1", {}).get("user_identity_features", False)
        )
        if not dataset_mapping and identity_features and self._user_feature_index:
            profile_offset = max(0, width - len(self._user_feature_index))
        for row, user_id in enumerate(wanted):
            bucket = age_user_bucket(ages.get(user_id))
            if bucket is None:
                continue
            feature = f"age_user:{bucket}"
            if dataset_mapping:
                # A fitted Dataset is authoritative; a missing feature means
                # that it was not present in training, not permission to use a
                # different registry column.
                index = dataset_mapping.get(feature)
            else:
                index = self._user_feature_index.get(feature)
                if index is not None:
                    index += profile_offset
            if index is None or index >= width:
                continue
            rows.append(row)
            columns.append(index)

        width = max(1, width)
        values = np.ones(len(rows), dtype=np.float32)
        return sparse.csr_matrix((values, (rows, columns)), shape=(len(wanted), width))

    # -- stage 2 ------------------------------------------------------------
    def _fill_gcn_affinity(self, user_id: str, candidates: list[Candidate]) -> None:
        """Populate candidate affinities from the registered Stage-2 model.

        New artefacts contain a :class:`LightGCN` instance (or a dictionary
        wrapping one).  The small embedding-dict form is also accepted so an
        offline export does not need to pickle a SciPy graph.  A legacy
        logistic-head-only artefact is rejected rather than silently injecting
        a constant zero or mislabelling a Stage-1 dot product as GCN.
        """
        if not candidates:
            return
        artifact = self._stage2
        model = artifact.get("model") if isinstance(artifact, dict) else artifact
        if model is None and isinstance(artifact, dict):
            model = artifact.get("lightgcn")
        title_ids = [candidate.title_id for candidate in candidates]
        history = self._user_history(user_id)
        if history is None:
            raise RuntimeError("Neo4j history unavailable; cannot compute Stage-2 affinity")
        pos_history = self._positive_history(user_id, history) if history else history
        negative_history = self._negative_history(user_id, history) if history else set()
        values = None
        if model is not None and hasattr(model, "affinity"):
            if negative_history:
                # Only a genuine legacy signature may omit the penalty.  Do
                # not catch TypeError from inside a current model and silently
                # retry without negative fold-in.
                try:
                    signature = inspect.signature(model.affinity)
                except (TypeError, ValueError):
                    signature = None
                accepts_negative = signature is None or any(
                    (
                        parameter.name == "negative_history"
                        and parameter.kind in (
                            inspect.Parameter.POSITIONAL_OR_KEYWORD,
                            inspect.Parameter.KEYWORD_ONLY,
                        )
                    )
                    or parameter.kind == inspect.Parameter.VAR_KEYWORD
                    for parameter in signature.parameters.values()
                )
                if accepts_negative:
                    values = model.affinity(
                        user_id,
                        title_ids,
                        history=pos_history,
                        negative_history=negative_history,
                    )
                else:
                    values = model.affinity(user_id, title_ids, history=pos_history)
            else:
                values = model.affinity(user_id, title_ids, history=pos_history)
        elif isinstance(artifact, dict) and "user_embeddings" in artifact:
            values = self._embedding_dict_affinity(
                artifact, user_id, title_ids, pos_history, negative_history
            )
        if values is None:
            # A logistic-head-only artefact is not a heterogeneous LightGCN.
            # Fail explicitly rather than renaming a Stage-1 dot product as
            # gcn_affinity or silently filling the feature with zero.
            raise NotImplementedError(
                "registered Stage-2 artefact does not contain LightGCN affinities; "
                "retrain with scripts/train_stage2.py"
            )
        import numpy as np

        values = np.asarray(values, dtype=np.float64).reshape(-1)
        if len(values) != len(candidates):
            raise ValueError("Stage-2 affinity count does not match candidate pool")
        if not np.all(np.isfinite(values)):
            raise ValueError("Stage-2 affinity contains a non-finite value")
        for candidate, value in zip(candidates, values):
            candidate.gcn_affinity = float(value)

    def _embedding_dict_affinity(
        self,
        artifact: dict,
        user_id: str,
        title_ids: list[str],
        history: set[str],
        negative_history: set[str] | None = None,
    ):
        import numpy as np

        user_embeddings = np.asarray(artifact["user_embeddings"], dtype=np.float64)
        item_embeddings = np.asarray(artifact["item_embeddings"], dtype=np.float64)
        catalogue = list(artifact.get("catalogue", self._catalogue))
        user_index = artifact.get("user_index", {})
        item_index = artifact.get("item_index", {title: i for i, title in enumerate(catalogue)})
        key = str(user_id)
        if key in user_index:
            user_vector = user_embeddings[int(user_index[key])].copy()
        else:
            positions = [int(item_index[title]) for title in history if title in item_index]
            if not positions and not negative_history:
                return None
            user_vector = (
                item_embeddings[positions].mean(axis=0)
                if positions
                else np.zeros(item_embeddings.shape[1], dtype=np.float64)
            )
        if negative_history:
            negative_positions = [
                int(item_index[title]) for title in negative_history if title in item_index
            ]
            if negative_positions:
                user_vector -= self._negative_penalty() * item_embeddings[negative_positions].mean(axis=0)
        positions = [int(item_index[title]) for title in title_ids if title in item_index]
        if len(positions) != len(title_ids):
            return None
        return item_embeddings[positions] @ user_vector

    def rerank(self, user_id: str, candidates: list[Candidate]) -> list[Candidate]:
        if self._stage2 is None:
            raise NotImplementedError("stage 2 artefact is not registered")
        from .stage2_rerank import rerank_candidates
        from .user_features import build_taste

        self._fill_gcn_affinity(user_id, candidates)
        # Without the user's own genres and moods, `genre_overlap` and
        # `mood_alignment` would both be 0 for everyone, and the head would
        # order the pool by stage-1 score with extra steps. `build_taste`
        # degrades to an empty taste when the graph is unavailable, which is
        # the same neutral state — but it is *read*, not assumed.
        taste = build_taste(user_id)
        if taste.is_empty:
            logger.info("rerank_without_user_taste user=%s", user_id)
        head = self._stage2.get("head") if isinstance(self._stage2, dict) else self._stage2
        if head is None and isinstance(self._stage2, dict):
            head = self._stage2.get("logistic_head")
        if head is None or not hasattr(head, "predict_proba"):
            raise NotImplementedError("registered Stage-2 artefact has no fitted logistic head")
        return rerank_candidates(
            head,
            user_id,
            candidates,
            user_genres=taste.genres,
            user_moods=taste.moods,
        )
