"""Stage-2 cascade head: four features, one logistic probability (§16.12).

Feature contract, exactly as trained:

* `gcn_affinity`  — dot product of final embeddings, min–max normalised
  inside the pool;
* `stage1_norm`   — the stage-1 score, min–max normalised inside the pool;
* `genre_overlap` — Jaccard between the user's positively-rated genre set and
  the title's;
* `mood_alignment`— `1 − mean |Δ|` over shared moods, `0` when none are shared.

The final order is `p` descending, then `stage1_rank` ascending, then
`title_id` ascending. That last tie-break is what makes two identical runs
produce identical lists, which the reproducibility requirement depends on.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    from .inference import Candidate


def _min_max(values: list[float]) -> list[float]:
    if not values:
        return []
    low, high = min(values), max(values)
    if math.isclose(low, high):
        return [0.5 for _ in values]        # neutral, not 1.0 or 0.0
    return [(value - low) / (high - low) for value in values]


def jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    a, b = set(left), set(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def mood_alignment(user_moods: dict[str, int], title_moods: dict[str, int]) -> float:
    shared = {
        key for key in set(user_moods) & set(title_moods)
        if user_moods[key] is not None and title_moods[key] is not None
    }
    if not shared:
        return 0.0
    mean_delta = sum(abs(user_moods[key] - title_moods[key]) for key in shared) / len(shared)
    return max(0.0, 1.0 - mean_delta / 10.0)


def rerank_candidates(head, user_id: str, candidates: list[Candidate],
                      user_genres: Iterable[str] = (),
                      user_moods: dict[str, int] | None = None) -> list[Candidate]:
    """Apply the fitted five-parameter head and sort deterministically."""
    user_moods = user_moods or {}
    if not candidates:
        return []

    if any(candidate.gcn_affinity is None for candidate in candidates):
        raise ValueError("Stage-2 reranking requires a genuine LightGCN affinity for every candidate")
    try:
        affinities = [float(candidate.gcn_affinity) for candidate in candidates]
    except (TypeError, ValueError) as exc:
        raise ValueError("Stage-2 affinity must be numeric") from exc
    if not all(math.isfinite(value) for value in affinities):
        raise ValueError("Stage-2 affinity must be finite")
    normalised_affinity = _min_max(affinities)
    normalised_stage1 = _min_max([candidate.stage1_score for candidate in candidates])

    for index, candidate in enumerate(candidates):
        features = [
            normalised_affinity[index],
            normalised_stage1[index],
            jaccard(user_genres, candidate.genre_keys),
            mood_alignment(user_moods, candidate.moods),
        ]
        candidate.probability = float(head.predict_proba([features])[0][1])

    return sorted(
        candidates,
        key=lambda c: (-(c.probability or 0.0), c.rank, c.title_id),
    )


class MonotoneLogisticHead:
    """Five-parameter logistic head constrained to non-negative feature weights.

    All four Stage-2 inputs (``gcn_affinity``, ``stage1_norm``,
    ``genre_overlap``, ``mood_alignment``) represent positive preference
    signals.  Constraining ``w >= 0`` keeps hard Top-200 negative sampling
    from inverting the Stage-1/LightGCN rankings while learning optimal blend
    weights and intercept.
    """

    def __init__(
        self,
        l2: float = 1e-2,
        min_signal_weight: float = 0.05,
        monotonic_cst=None,
    ) -> None:
        self.l2 = l2
        self.min_signal_weight = min_signal_weight
        self.monotonic_cst = tuple(monotonic_cst) if monotonic_cst is not None else None
        self.coef_ = None
        self.intercept_ = None

    def fit(self, X, y):
        import numpy as np
        from scipy.optimize import minimize

        X_arr = np.asarray(X, dtype=np.float64)
        y_arr = np.asarray(y, dtype=np.float64)
        n_features = X_arr.shape[1]
        init = np.zeros(n_features + 1, dtype=np.float64)
        init[:2] = 1.0

        def loss_and_grad(params: np.ndarray):
            w = params[:n_features]
            b = params[n_features]
            logits = np.clip(X_arr @ w + b, -40.0, 40.0)
            probs = 1.0 / (1.0 + np.exp(-logits))
            eps = 1e-12
            loss = -np.mean(y_arr * np.log(probs + eps) + (1.0 - y_arr) * np.log(1.0 - probs + eps))
            loss += 0.5 * self.l2 * float(np.sum(w * w))
            diff = (probs - y_arr) / len(y_arr)
            grad_w = X_arr.T @ diff + self.l2 * w
            grad_b = float(np.sum(diff))
            return float(loss), np.concatenate([grad_w, [grad_b]])

        if self.monotonic_cst is not None:
            if len(self.monotonic_cst) != n_features:
                raise ValueError("monotonic_cst must align with feature columns")
            bounds = []
            for index, constraint in enumerate(self.monotonic_cst):
                if constraint == 1:
                    lower = self.min_signal_weight if index < 2 else 0.0
                    bounds.append((lower, 15.0))
                elif constraint == -1:
                    bounds.append((-15.0, 0.0))
                elif constraint == 0:
                    bounds.append((-15.0, 15.0))
                else:
                    raise ValueError("monotonic constraints must be -1, 0 or +1")
        elif n_features == 10:
            # The parallel ranker's four retrieval signals are non-decreasing;
            # the six content/history signals remain unconstrained.
            bounds = [
                (self.min_signal_weight if index < 2 else 0.0, 15.0)
                if index < 4 else (-15.0, 15.0)
                for index in range(n_features)
            ]
        else:
            # Preserve the original four-feature monotone-head contract.
            bounds = [(self.min_signal_weight, 15.0) if i < 2 else (0.0, 15.0) for i in range(n_features)]
        bounds.append((-15.0, 15.0))
        res = minimize(loss_and_grad, init, jac=True, method="L-BFGS-B", bounds=bounds)
        self.coef_ = res.x[:n_features].reshape(1, n_features)
        self.intercept_ = np.array([res.x[n_features]], dtype=np.float64)
        return self

    def predict_proba(self, X):
        import numpy as np

        X_arr = np.asarray(X, dtype=np.float64)
        logits = np.clip(X_arr @ self.coef_[0] + self.intercept_[0], -40.0, 40.0)
        p1 = 1.0 / (1.0 + np.exp(-logits))
        return np.column_stack([1.0 - p1, p1])


# The parallel ranker lives in a dependency-light module so it can be used by
# offline CLIs without configuring Django.  Re-export its public contract here
# as well: existing Stage-2 callers and new ranker tests share one import path.
from .ranking import (  # noqa: E402
    DEFAULT_LAMBDA_REL,
    MMR_POOL_SIZE,
    MONOTONIC_CST,
    MONOTONIC_CONSTRAINTS,
    RANKER_FEATURES,
    RANKER_FEATURE_NAMES,
    build_ranker_features,
    compute_ranker_features,
    extract_ranker_features,
    content_similarity_matrix,
    cosine_similarity,
    creator_overlap,
    decade_match,
    fit_rankers,
    fit_ranker_models,
    HistGBDRanker,
    LinearRanker,
    gcn_rank_recip,
    ild_at_10,
    intra_list_diversity_at_10,
    jaccard as ranking_jaccard,
    log_popularity,
    make_hist_gbdt_ranker,
    make_linear_ranker,
    ml_rank_recip,
    merge_and_normalise_candidate_pools,
    merge_and_normalize_candidate_pools,
    merge_candidate_pools,
    merge_parallel_candidates,
    mmr_rerank,
    mmr_sweep,
    mood_alignment as ranking_mood_alignment,
    normalise_candidate_scores,
    normalise_scores,
    normalize_scores,
    normalized_log_popularity,
    normalised_log_popularity,
    rank_reciprocal,
    rerank_with_ranker,
    user_history_len,
)
