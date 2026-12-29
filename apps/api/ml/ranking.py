"""Dependency-light ranking primitives for the parallel Stage-2 pipeline.

This module deliberately has no Django or model import at module import time.
It contains the pure contract used by training, offline validation and serving:

* ``top_200(LightGCN) ∪ top_100(LightFM)`` candidate merging;
* per-user min--max normalisation with a neutral ``0.5`` tie value;
* the ten ranker features and their monotonic constraints;
* greedy MMR and intra-list diversity.

Ranks are zero based, matching :class:`apps.api.ml.inference.Candidate`.
The functions accept mappings, small dictionaries and Candidate-like objects so
offline tests do not need to construct Django or Neo4j objects.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping, Sequence
from typing import Any


RANKER_FEATURES = (
    "gcn_score_norm",
    "ml_score_norm",
    "gcn_rank_recip",
    "ml_rank_recip",
    "genre_jaccard",
    "mood_alignment",
    "creator_overlap",
    "log_popularity",
    "decade_match",
    "user_history_len",
)
# HistGradientBoostingClassifier uses +1 for non-decreasing and -1 for
# non-increasing constraints.  Content/history features are not forced to be
# monotone; only the two model scores and their rank reciprocal signals are.
MONOTONIC_CST = (1, 1, 1, 1, 0, 0, 0, 0, 0, 0)
RANKER_FEATURE_NAMES = RANKER_FEATURES
MONOTONIC_CONSTRAINTS = MONOTONIC_CST
DEFAULT_LAMBDA_REL = 0.85
MMR_POOL_SIZE = 50


def _first(item: Any, *names: str, default=None):
    for name in names:
        if isinstance(item, Mapping):
            if name in item and item[name] is not None:
                return item[name]
        elif hasattr(item, name):
            value = getattr(item, name)
            if value is not None:
                return value
    return default


def _title_id(item: Any) -> str:
    value = _first(item, "title_id", "id", "item_id")
    if value is None and isinstance(item, str):
        value = item
    if value is None:
        raise ValueError(f"ranking item has no title id: {item!r}")
    return str(value)


def _stream_value(item: Any, primary: str, legacy: str):
    """Read a score stream without turning an explicit missing value into a score.

    ``_first`` is intentionally useful for optional metadata, but score fields
    need different semantics: a present ``ml_score=None`` means that the
    LightFM branch is absent, not permission to reuse the GCN/stage-1 score.
    The legacy field is consulted only when the primary field is absent.
    """
    if isinstance(item, Mapping):
        if primary in item:
            return item[primary]
        if legacy in item:
            return item[legacy]
        return None
    if hasattr(item, primary):
        return getattr(item, primary)
    if hasattr(item, legacy):
        return getattr(item, legacy)
    return None


def _min_max(values: Sequence[float | None]) -> list[float]:
    """Normalise known values and use neutral 0.5 for missing/tied values."""
    known = [float(value) for value in values if value is not None]
    if not known:
        return [0.5 for _ in values]
    low, high = min(known), max(known)
    if low == high:
        return [0.5 for _ in values]
    result: list[float] = []
    for value in values:
        if value is None:
            result.append(0.5)
        else:
            result.append((float(value) - low) / (high - low))
    return result


def normalise_scores(values: Sequence[float | None]) -> list[float]:
    """Per-user min--max normalisation; equal scores are neutral ``0.5``."""
    return _min_max(list(values))


# American spelling is useful to callers while the project uses British
# ``normalised`` in prose.
normalize_scores = normalise_scores


def _score_rows(scores: Any, *, fields: Sequence[str] | None = None) -> list[dict[str, Any]]:
    """Accept a mapping, ``(id, score)`` pairs, IDs, or Candidate objects.

    ``fields`` lets the two retrieval branches preserve an explicit missing
    score instead of falling through to the other branch's legacy field.
    """
    if scores is None:
        return []
    if isinstance(scores, Mapping):
        return [
            {
                "title_id": str(title),
                "score": None if score is None else float(score),
                "input_rank": index,
            }
            for index, (title, score) in enumerate(scores.items())
        ]
    fields = fields or ("score", "gcn_score", "ml_score", "stage1_score", "gcn_affinity")
    rows: list[dict[str, Any]] = []
    for index, entry in enumerate(scores):
        if isinstance(entry, str):
            # An ordered ID list is also accepted.  Its order is retained by
            # using decreasing synthetic scores; callers needing raw scores
            # should pass a mapping or pairs.
            rows.append({"title_id": entry, "score": -float(index), "input_rank": index})
            continue
        if isinstance(entry, Mapping) or hasattr(entry, "title_id"):
            title = _title_id(entry)
            value = None
            for field in fields:
                if isinstance(entry, Mapping) and field in entry:
                    value = entry[field]
                    break
                if not isinstance(entry, Mapping) and hasattr(entry, field):
                    value = getattr(entry, field)
                    break
            rows.append({
                "title_id": title,
                "score": None if value is None else float(value),
                "input_rank": index,
            })
            continue
        if isinstance(entry, Sequence) and len(entry) >= 2:
            title, value = entry[0], entry[1]
            rows.append({
                "title_id": str(title),
                "score": None if value is None else float(value),
                "input_rank": index,
            })
            continue
        raise TypeError(f"unsupported score entry: {entry!r}")
    return rows


def _ordered_score_rows(rows: list[dict[str, Any]], eligible_ids: set[str] | None):
    # A missing branch score is not a retrieval rank.  Keep the title eligible
    # through the other branch, but do not assign a fabricated rank here.
    rows = [row for row in rows if row["score"] is not None]
    if eligible_ids is not None:
        rows = [row for row in rows if row["title_id"] in eligible_ids]
    # Title id is the deterministic tie-break.  Ordered ID lists receive
    # finite synthetic scores above, so their order is retained by score.
    ordered = sorted(
        rows,
        key=lambda row: (
            -(row["score"] if row["score"] is not None else -float("inf")),
            row["title_id"],
            row["input_rank"],
        ),
    )
    # A list may contain the same title more than once.  Keep the best-scored
    # occurrence so rank and raw score cannot come from different duplicates.
    deduplicated: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in ordered:
        if row["title_id"] not in seen:
            seen.add(row["title_id"])
            deduplicated.append(row)
    return deduplicated


def merge_candidate_pools(
    gcn_scores: Any,
    ml_scores: Any,
    *,
    gcn_limit: int = 200,
    ml_limit: int = 100,
    eligible_ids: Iterable[str] | None = None,
) -> list[dict[str, Any]]:
    """Return ``top_200(GCN) ∪ top_100(LightFM)`` with full-catalogue ranks.

    Eligibility is applied *before* either top-k cut.  A title occurring in
    both branches occurs once.  The returned dictionaries contain raw scores
    and zero-based ranks for both branches; a missing branch is represented by
    ``None``, never by a fabricated zero score.
    """
    if gcn_limit < 0 or ml_limit < 0:
        raise ValueError("candidate limits must be non-negative")
    allowed = None if eligible_ids is None else {str(value) for value in eligible_ids}
    gcn_rows = _ordered_score_rows(
        _score_rows(gcn_scores, fields=("gcn_score", "gcn_affinity", "score")), allowed
    )
    ml_rows = _ordered_score_rows(
        _score_rows(ml_scores, fields=("ml_score", "stage1_score", "score")), allowed
    )
    gcn_rank = {row["title_id"]: index for index, row in enumerate(gcn_rows)}
    ml_rank = {row["title_id"]: index for index, row in enumerate(ml_rows)}
    gcn_values = {row["title_id"]: row["score"] for row in gcn_rows}
    ml_values = {row["title_id"]: row["score"] for row in ml_rows}
    union: list[str] = []
    seen: set[str] = set()
    for row in [*gcn_rows[:gcn_limit], *ml_rows[:ml_limit]]:
        title = row["title_id"]
        if title not in seen:
            seen.add(title)
            union.append(title)
    return [
        {
            "title_id": title,
            "gcn_score": gcn_values.get(title),
            "ml_score": ml_values.get(title),
            "rank_gcn": gcn_rank.get(title),
            "rank_ml": ml_rank.get(title),
            # Aliases make the dictionaries convenient for Candidate-like
            # callers and keep the feature formula's terminology visible.
            "gcn_rank": gcn_rank.get(title),
            "ml_rank": ml_rank.get(title),
        }
        for title in union
    ]


def normalise_candidate_scores(rows: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Add ``gcn_score_norm`` and ``ml_score_norm`` to merged candidate rows."""
    result = [dict(row) for row in rows]
    gcn_norm = _min_max([row.get("gcn_score") for row in result])
    ml_norm = _min_max([row.get("ml_score") for row in result])
    for row, gcn_value, ml_value in zip(result, gcn_norm, ml_norm):
        row["gcn_score_norm"] = gcn_value
        row["ml_score_norm"] = ml_value
    return result


def normalise_parallel_score_maps(
    gcn_scores: Mapping[str, float | None],
    ml_scores: Mapping[str, float | None],
    eligible_ids: Iterable[str] | None = None,
) -> dict[str, tuple[float, float]]:
    """Return the shared per-user normalization population for both branches.

    Retrieval cuts and feature normalization are deliberately separate.  The
    union selects candidates, while normalization uses the eligible full
    catalogue (or the supplied score-map population).  Training and serving
    therefore see the same scale even when a random negative lies outside the
    retrieval union.  Missing branches remain neutral ``0.5``.
    """
    if eligible_ids is None:
        titles = list(dict.fromkeys([*gcn_scores.keys(), *ml_scores.keys()]))
    else:
        titles = [str(title) for title in eligible_ids]
    rows = [
        {
            "title_id": title,
            "gcn_score": gcn_scores.get(title),
            "ml_score": ml_scores.get(title),
        }
        for title in titles
    ]
    normalised = normalise_candidate_scores(rows)
    return {
        row["title_id"]: (float(row["gcn_score_norm"]), float(row["ml_score_norm"]))
        for row in normalised
    }


# A descriptive alias for callers that want both operations in one step.
def merge_and_normalise_candidate_pools(gcn_scores: Any, ml_scores: Any, **kwargs):
    return normalise_candidate_scores(merge_candidate_pools(gcn_scores, ml_scores, **kwargs))


merge_and_normalize_candidate_pools = merge_and_normalise_candidate_pools
merge_parallel_candidates = merge_candidate_pools


def rank_reciprocal(rank: int | float | None) -> float:
    """``1 / (rank + 10)`` for a zero-based rank; missing rank has no signal."""
    if rank is None:
        return 0.0
    value = float(rank)
    if not math.isfinite(value) or value < 0:
        raise ValueError("rank must be a finite non-negative number")
    return 1.0 / (value + 10.0)


# Short aliases used by feature-unit tests and older callers.
gcn_rank_recip = rank_reciprocal
ml_rank_recip = rank_reciprocal


def jaccard(left: Iterable[str], right: Iterable[str]) -> float:
    a, b = {str(value) for value in left}, {str(value) for value in right}
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def mood_alignment(user_moods: Mapping[str, int] | None, title_moods: Mapping[str, int] | None) -> float:
    user_moods = user_moods or {}
    title_moods = title_moods or {}
    shared = {
        key for key in set(user_moods) & set(title_moods)
        if user_moods[key] is not None and title_moods[key] is not None
    }
    if not shared:
        return 0.0
    mean_delta = sum(abs(user_moods[key] - title_moods[key]) for key in shared) / len(shared)
    return max(0.0, 1.0 - mean_delta / 10.0)


def _creator_id(value: Any) -> str | None:
    if isinstance(value, Mapping):
        value = _first(value, "person_id", "id", "key", "name")
    elif not isinstance(value, (str, int)):
        value = _first(value, "person_id", "id", "key", "name")
    if value in (None, ""):
        return None
    return str(value)


def _creator_set(values: Any) -> set[str]:
    if values is None:
        return set()
    if isinstance(values, Mapping):
        # Role -> iterable mappings are flattened; role is deliberately not
        # part of identity overlap.
        flattened: list[Any] = []
        for value in values.values():
            if isinstance(value, (list, tuple, set, frozenset)):
                flattened.extend(value)
            else:
                flattened.append(value)
        values = flattened
    elif isinstance(values, (str, bytes)):
        values = [values]
    result = set()
    try:
        iterator = iter(values)
    except TypeError:
        iterator = iter([values])
    for value in iterator:
        key = _creator_id(value)
        if key:
            result.add(key)
    return result


def creator_overlap(candidate_creators: Any, history_creators: Any) -> float:
    """Fraction of a title's credits shared with positive history.

    The denominator is the candidate's credited people.  Thus an item with no
    credits has no overlap, while one shared credit out of four is ``0.25``.
    Director, actor and voice-actor identities are all included.
    """
    candidate = _creator_set(candidate_creators)
    if not candidate:
        return 0.0
    return len(candidate & _creator_set(history_creators)) / len(candidate)


def _decade(value: Any) -> int | None:
    if value in (None, ""):
        return None
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    if year <= 0:
        return None
    # Both release years (1987) and already-computed decades (1980) are
    # accepted.  The latter remains unchanged after floor division by ten.
    return (year // 10) * 10


def decade_match(release_year: Any, user_decades: Any) -> float:
    """Closeness to the user's preferred release decades.

    Each preferred decade contributes ``max(0, 1 - distance_in_decades / 10)``;
    thus the same decade is 1, an adjacent decade is about 0.9, and ten
    decades away is 0.  The maximum is used, so a user who likes both 1980s
    and 2000s films is not penalised for being between two favourite decades.
    Missing year/history produces ``0.0`` rather than an invented neutral
    preference.
    """
    title_decade = _decade(release_year)
    if title_decade is None or user_decades is None:
        return 0.0
    if isinstance(user_decades, Mapping):
        user_decades = list(user_decades)
    elif isinstance(user_decades, (str, int, float)):
        user_decades = [user_decades]
    references = {_decade(value) for value in user_decades}
    references.discard(None)
    if not references:
        return 0.0
    return max(max(0.0, 1.0 - abs(title_decade - reference) / 100.0) for reference in references)


def log_popularity(interaction_count: int | float, max_count: int | float | None = None) -> float:
    """``log1p(count)``, optionally divided by ``log1p(max_count)``.

    Training passes the train-base maximum so the feature is in ``[0, 1]``.
    Omitting ``max_count`` is useful for a raw-log unit test.
    """
    count = max(0.0, float(interaction_count))
    value = math.log1p(count)
    if max_count is None:
        return value
    denominator = math.log1p(max(0.0, float(max_count)))
    return value / denominator if denominator > 0 else 0.0


normalised_log_popularity = log_popularity
normalized_log_popularity = log_popularity


def user_history_len(positive_interactions: int | float) -> float:
    """``log1p`` of the unique positive-history count used by the contract."""
    return math.log1p(max(0.0, float(positive_interactions)))


def _record_map(records: Any) -> dict[str, Any]:
    if records is None:
        return {}
    if isinstance(records, Mapping):
        return {str(key): value for key, value in records.items()}
    result: dict[str, Any] = {}
    for record in records:
        try:
            result[_title_id(record)] = record
        except (TypeError, ValueError):
            continue
    return result


def _record_genres(record: Any) -> set[str]:
    direct = _first(record, "genre_keys")
    if direct is not None:
        return {str(value) for value in direct}
    genres = _first(record, "feature_genres", "genres", default=[]) or []
    result = set()
    for genre in genres:
        if isinstance(genre, str):
            result.add(genre)
            continue
        layer = _first(genre, "layer", default=None)
        if layer not in (None, "", "genre", "subgenre"):
            continue
        # C-513: missing intensity is retained as a presence signal, while an
        # explicit zero is not a genre feature.  Direct ``genre_keys`` have no
        # intensity and retain the legacy presence semantics.
        intensity = _first(genre, "intensity", default=None)
        try:
            explicit_zero = intensity not in (None, "") and float(intensity) == 0.0
        except (TypeError, ValueError):
            explicit_zero = False
        if explicit_zero:
            continue
        key = _first(genre, "key", "id")
        if key:
            result.add(str(key))
    return result


def _record_moods(record: Any) -> dict[str, int]:
    direct = _first(record, "moods")
    if isinstance(direct, Mapping) and direct and all(
        isinstance(value, (int, float)) or value is None for value in direct.values()
    ):
        return {str(key): int(value) for key, value in direct.items() if value is not None}
    # Candidate.mood_keys is a list, whereas TitleRecord.moods contains links.
    keys = _first(record, "mood_keys")
    if keys is not None and direct is None:
        return {}
    from .mood_features import title_moods

    return title_moods(direct or [])


def _record_creators(record: Any) -> set[str]:
    direct = _first(record, "creator_ids", "creators")
    if direct is not None:
        return _creator_set(direct)
    credits = _first(record, "credits", default=[]) or []
    return _creator_set(credits)


def _record_series(record: Any) -> set[str]:
    direct = _first(record, "series_ids")
    if direct is not None:
        return {str(value) for value in direct}
    relations = _first(record, "relations", default=[]) or []
    result = set()
    for relation in relations:
        kind = str(_first(relation, "relation", default="") or "").lower()
        if kind not in {"part_of_series", "in_series", "series"}:
            continue
        target = _first(relation, "target_id", "id", "key")
        if target:
            result.add(str(target))
    return result


def _record_year(record: Any) -> int | None:
    value = _first(record, "release_year", "year")
    try:
        return None if value in (None, "") else int(value)
    except (TypeError, ValueError):
        return None


def _history_parts(
    positive_history: Any,
    history_records: Any,
    title_records: Any,
) -> tuple[list[str], dict[str, Any]]:
    records = _record_map(history_records)
    if not records:
        # Title records enrich explicitly named history; they are not history
        # themselves.  In particular, an empty positive set must stay empty.
        records = _record_map(title_records)
    ids: list[str] = []
    if positive_history is None:
        # A caller may supply only a history-record mapping.  Never infer
        # positive history from the candidate/title collection.
        if history_records is not None:
            ids = list(records)
    else:
        if isinstance(positive_history, (str, bytes)):
            positive_history = [positive_history]
        for item in positive_history:
            if isinstance(item, str):
                title = item
            else:
                try:
                    title = _title_id(item)
                except (TypeError, ValueError):
                    continue
            ids.append(title)
            if title not in records:
                records[title] = item
    return list(dict.fromkeys(ids)), records


def build_ranker_features(
    candidates: Sequence[Any],
    *,
    user_genres: Iterable[str] = (),
    user_moods: Mapping[str, int] | None = None,
    positive_history: Any = None,
    title_records: Any = None,
    history_records: Any = None,
    popularity_counts: Mapping[str, int | float] | None = None,
    positive_history_count: int | None = None,
    user_decades: Any = None,
) -> list[list[float]]:
    """Build exactly the ten Stage-2 ranker features in contract order.

    ``title_records`` and ``history_records`` may be mappings or iterables of
    TitleRecord/dict objects.  Model scores are normalised over the supplied
    per-user candidate collection, not independently per title.
    """
    items = list(candidates)
    if not items:
        return []
    records = _record_map(title_records)
    history_ids, history_by_id = _history_parts(positive_history, history_records, title_records)
    if not history_ids:
        history_by_id = {}
    elif not history_by_id:
        history_by_id = records
    user_genres = {str(value) for value in (user_genres or ())}
    user_moods = user_moods or {}

    raw_gcn = [_stream_value(item, "gcn_score", "gcn_affinity") for item in items]
    raw_ml = [_stream_value(item, "ml_score", "stage1_score") for item in items]
    gcn_norm = _min_max(raw_gcn)
    ml_norm = _min_max(raw_ml)

    if popularity_counts is None:
        popularity_counts = {
            _title_id(item): _first(item, "interaction_count", "popularity", default=0) or 0
            for item in items
        }
    max_popularity = max((float(value) for value in popularity_counts.values()), default=0.0)
    if user_decades is None:
        user_decades = [
            _record_year(history_by_id[title])
            for title in history_ids
            if title in history_by_id
        ]
    history_creators: set[str] = set()
    for title in history_ids:
        history_creators |= _record_creators(history_by_id.get(title))
    if positive_history_count is None:
        positive_history_count = len(history_ids)

    rows: list[list[float]] = []
    for index, item in enumerate(items):
        title = _title_id(item)
        record = records.get(title, item)
        gcn_value = raw_gcn[index]
        ml_value = raw_ml[index]
        # Retrieval already normalised over its per-user eligible population.
        # Preserve those values when supplied; recompute only for callers that
        # provide raw scores without the merged normalisation fields.
        gcn_norm_value = _first(item, "gcn_score_norm", default=None)
        ml_norm_value = _first(item, "ml_score_norm", default=None)
        if gcn_norm_value is None:
            gcn_norm_value = gcn_norm[index] if gcn_value is not None else 0.5
        if ml_norm_value is None:
            ml_norm_value = ml_norm[index] if ml_value is not None else 0.5
        rank_gcn = _first(item, "rank_gcn", "gcn_rank")
        rank_ml = _first(item, "rank_ml", "ml_rank")
        # A legacy Candidate has only its Stage-1 rank.  It is a valid ML rank
        # but must not be relabelled as a LightGCN rank.
        if rank_ml is None and ml_value is not None:
            rank_ml = _first(item, "rank", default=None)
        genres = _record_genres(item) | _record_genres(record)
        moods = _record_moods(item) or _record_moods(record)
        creators = _record_creators(item) | _record_creators(record)
        year = _record_year(item) or _record_year(record)
        count = _first(item, "interaction_count", "popularity", default=None)
        if count is None:
            count = _first(record, "interaction_count", "popularity", default=0)
        if title in popularity_counts:
            count = popularity_counts[title]
        rows.append([
            float(gcn_norm_value),
            float(ml_norm_value),
            rank_reciprocal(rank_gcn),
            rank_reciprocal(rank_ml),
            jaccard(user_genres, genres),
            mood_alignment(user_moods, moods),
            creator_overlap(creators, history_creators),
            log_popularity(count or 0, max_popularity),
            decade_match(year, user_decades),
            user_history_len(positive_history_count),
        ])
    return rows


# Explicit names for callers that prefer a verb.
compute_ranker_features = build_ranker_features
extract_ranker_features = build_ranker_features


def make_linear_ranker(random_state: int = 42):
    """StandardScaler + LogisticRegression baseline (no new dependency)."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import Pipeline
    from sklearn.preprocessing import StandardScaler

    return Pipeline([
        ("scaler", StandardScaler()),
        ("classifier", LogisticRegression(max_iter=1000, random_state=random_state)),
    ])


def make_hist_gbdt_ranker(random_state: int = 42):
    """The requested monotone HistGradientBoostingClassifier configuration."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(
        max_iter=200,
        max_depth=4,
        learning_rate=0.05,
        min_samples_leaf=50,
        l2_regularization=1.0,
        early_stopping=True,
        random_state=random_state,
        monotonic_cst=list(MONOTONIC_CST),
    )


def fit_rankers(X, y, *, random_state: int = 42) -> dict[str, Any]:
    """Fit and return both rankers plus their explicit feature/scaler metadata."""
    import numpy as np

    values = np.asarray(X, dtype=np.float64)
    labels = np.asarray(y, dtype=np.int64).reshape(-1)
    if values.ndim != 2 or values.shape[1] != len(RANKER_FEATURES):
        raise ValueError(f"ranker input must have {len(RANKER_FEATURES)} features")
    if len(values) != len(labels) or not len(labels):
        raise ValueError("ranker rows and labels must be non-empty and aligned")
    if len(set(labels.tolist())) != 2:
        raise ValueError("ranker fitting needs both positive and negative labels")
    linear = make_linear_ranker(random_state=random_state)
    hist = make_hist_gbdt_ranker(random_state=random_state)
    linear.fit(values, labels)
    early_stopping_fallback = False
    try:
        hist.fit(values, labels)
    except ValueError as exc:
        # sklearn's internal early-stopping split can request a one-row test
        # set on tiny validation fixtures, which cannot contain both classes.
        # Keep the requested estimator/configuration visible, but make the
        # unavoidable small-fixture degradation explicit instead of hiding it.
        message = str(exc)
        if "test_size" not in message and "number of classes" not in message:
            raise
        hist.set_params(early_stopping=False)
        hist.fit(values, labels)
        early_stopping_fallback = True
    return {
        "linear": linear,
        "hist_gbdt": hist,
        "scaler": linear.named_steps["scaler"],
        "features": list(RANKER_FEATURES),
        "monotonic_cst": list(MONOTONIC_CST),
        "linear_coefficients": linear.named_steps["classifier"].coef_[0].tolist(),
        "linear_intercept": float(linear.named_steps["classifier"].intercept_[0]),
        "early_stopping_fallback": early_stopping_fallback,
        "requested_hist_params": {
            "max_iter": 200, "max_depth": 4, "learning_rate": 0.05,
            "min_samples_leaf": 50, "l2_regularization": 1.0,
            "early_stopping": True, "random_state": random_state,
            "monotonic_cst": list(MONOTONIC_CST),
        },
    }


fit_ranker_models = fit_rankers
LinearRanker = make_linear_ranker
HistGBDRanker = make_hist_gbdt_ranker


def _select_ranker(ranker: Any, model: str | None = None):
    if isinstance(ranker, Mapping):
        if model == "linear" or (model is None and "hist_gbdt" not in ranker):
            selected = ranker.get("linear") or ranker.get("logistic")
        else:
            selected = ranker.get("hist_gbdt") or ranker.get("hist") or ranker.get("linear")
        if selected is None and "ranker" in ranker:
            return _select_ranker(ranker["ranker"], model=model)
        if selected is None:
            raise ValueError("registered ranker has no fitted model")
        return selected
    return ranker


def _probabilities(model: Any, rows: Sequence[Sequence[float]]):
    import numpy as np

    probabilities = np.asarray(model.predict_proba(rows), dtype=np.float64)
    if probabilities.ndim != 2 or probabilities.shape[1] < 2:
        raise ValueError("ranker predict_proba must return two class columns")
    return probabilities[:, 1]


def rerank_with_ranker(
    ranker: Any,
    candidates: Sequence[Any],
    *,
    model: str | None = None,
    apply_mmr: bool = True,
    lambda_rel: float = DEFAULT_LAMBDA_REL,
    **feature_kwargs,
) -> list[Any]:
    """Score ten-feature rows, deterministically sort, then apply MMR."""
    items = list(candidates)
    if not items:
        return []
    rows = build_ranker_features(items, **feature_kwargs)
    selected = _select_ranker(ranker, model=model)
    probabilities = _probabilities(selected, rows)
    for item, probability in zip(items, probabilities):
        if isinstance(item, dict):
            item["probability"] = float(probability)
        else:
            setattr(item, "probability", float(probability))
    def ranker_sort_key(item):
        rank = _first(item, "rank", default=None)
        return (
            -float(_first(item, "probability", default=0.0)),
            10**9 if rank is None else float(rank),
            _title_id(item),
        )

    ranked = sorted(items, key=ranker_sort_key)
    if not apply_mmr:
        return ranked
    ranked_probabilities = [float(_first(item, "probability", default=0.0)) for item in ranked]
    return mmr_rerank(
        ranked,
        lambda_rel=lambda_rel,
        relevance=ranked_probabilities,
        return_all=True,
    )


def _content_keys(item: Any) -> set[str]:
    record = item
    keys: set[str] = set()
    keys.update(f"genre:{value}" for value in _record_genres(record))
    moods = _record_moods(record)
    keys.update(f"mood:{value}" for value in moods)
    keys.update(f"creator:{value}" for value in _record_creators(record))
    keys.update(f"series:{value}" for value in _record_series(record))
    content_type = _first(record, "content_type", "type")
    if content_type:
        keys.add(f"type:{content_type}")
    year = _record_year(record)
    decade = _decade(year)
    if decade is not None:
        keys.add(f"decade:{decade}")
    return keys


def content_similarity_matrix(items: Sequence[Any]):
    """Cosine similarity of binary content/genre/credit/series vectors."""
    import numpy as np

    keys = [_content_keys(item) for item in items]
    vocabulary = sorted(set().union(*keys)) if keys else []
    position = {key: index for index, key in enumerate(vocabulary)}
    matrix = np.zeros((len(items), len(vocabulary)), dtype=np.float64)
    for row, values in enumerate(keys):
        for value in values:
            matrix[row, position[value]] = 1.0
    norms = np.linalg.norm(matrix, axis=1)
    denominator = norms[:, None] * norms[None, :]
    similarity = np.zeros((len(items), len(items)), dtype=np.float64)
    nonzero = denominator > 0
    similarity[nonzero] = (matrix @ matrix.T)[nonzero] / denominator[nonzero]
    return similarity


def cosine_similarity(left: Any, right: Any) -> float:
    """Cosine similarity for numeric vectors or content-key iterables."""
    import numpy as np

    if isinstance(left, Mapping) or isinstance(right, Mapping):
        left_keys, right_keys = set(left), set(right)
        vocabulary = sorted(left_keys | right_keys)
        a = np.asarray([1.0 if key in left_keys else 0.0 for key in vocabulary])
        b = np.asarray([1.0 if key in right_keys else 0.0 for key in vocabulary])
    else:
        try:
            a = np.asarray(left, dtype=np.float64).reshape(-1)
            b = np.asarray(right, dtype=np.float64).reshape(-1)
            if a.shape != b.shape:
                raise ValueError("cosine vectors must have the same shape")
        except (TypeError, ValueError):
            a_keys, b_keys = set(left), set(right)
            vocabulary = sorted(a_keys | b_keys)
            a = np.asarray([1.0 if key in a_keys else 0.0 for key in vocabulary])
            b = np.asarray([1.0 if key in b_keys else 0.0 for key in vocabulary])
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    return float(np.dot(a, b) / denominator) if denominator else 0.0


def _item_relevance(item: Any) -> float | None:
    value = _first(item, "probability", "relevance", "score", "stage1_score", "gcn_score", "ml_score")
    return None if value is None else float(value)


def mmr_rerank(
    candidates: Sequence[Any],
    lambda_rel: float = DEFAULT_LAMBDA_REL,
    *,
    limit: int | None = MMR_POOL_SIZE,
    relevance: Any = None,
    similarity: Any = None,
    return_all: bool = True,
) -> list[Any]:
    """Greedily apply ``λ·Rel - (1-λ)·max Sim`` to the top-50 pool.

    ``lambda_rel=0.85`` therefore penalises diversity by ``0.15`` (not the
    reverse).  By default the diversified top pool is followed by the untouched
    remainder, so serving never loses candidates.  Pass ``return_all=False``
    when exactly the selected MMR list is wanted.
    """
    if not 0.0 <= float(lambda_rel) <= 1.0:
        raise ValueError("lambda_rel must be between 0 and 1")
    items = list(candidates)
    if not items:
        return []
    pool = items if limit is None else items[:max(0, int(limit))]
    if not pool:
        return list(items) if return_all else []
    lam = float(lambda_rel)

    if relevance is None:
        raw = [_item_relevance(item) for item in pool]
        if any(_first(item, "probability") is not None for item in pool):
            rel = [min(1.0, max(0.0, value)) if value is not None else 0.5 for value in raw]
        else:
            rel = _min_max(raw)
    elif callable(relevance):
        rel = [float(relevance(item)) for item in pool]
    elif isinstance(relevance, Mapping):
        rel = [float(relevance.get(_title_id(item), 0.0)) for item in pool]
    else:
        rel = [float(value) for value in relevance]
        # Callers commonly pass relevance for the complete ranked list while
        # MMR intentionally looks only at its top-50 pool.
        if len(rel) == len(items) and len(pool) != len(items):
            rel = rel[:len(pool)]
        if len(rel) != len(pool):
            raise ValueError("relevance sequence must align with candidates or their MMR pool")
    # Explicit relevance is normally already normalized.  Values outside the
    # unit interval are min--max normalised for convenience.
    if any(value < 0.0 or value > 1.0 for value in rel):
        rel = _min_max(rel)

    if similarity is None:
        sim_matrix = content_similarity_matrix(pool)
    elif callable(similarity):
        sim_matrix = None
    elif isinstance(similarity, Mapping):
        sim_matrix = None
    else:
        sim_matrix = similarity

    def sim(left_index: int, right_index: int) -> float:
        if callable(similarity):
            return float(similarity(pool[left_index], pool[right_index]))
        if isinstance(similarity, Mapping):
            left, right = _title_id(pool[left_index]), _title_id(pool[right_index])
            value = similarity.get((left, right), similarity.get((right, left)))
            if value is None and left in similarity:
                value = similarity[left].get(right, 0.0) if isinstance(similarity[left], Mapping) else 0.0
            return float(value or 0.0)
        return float(sim_matrix[left_index][right_index])

    remaining = list(range(len(pool)))
    selected: list[int] = []
    while remaining:
        best_index = None
        best_key = None
        for index in remaining:
            max_similarity = max((sim(index, chosen) for chosen in selected), default=0.0)
            score = lam * rel[index] - (1.0 - lam) * max_similarity
            # Original order is the stable tie-break; no random MMR order.
            key = (score, -index)
            if best_key is None or key > best_key:
                best_key = key
                best_index = index
        selected.append(best_index)
        remaining.remove(best_index)
    selected_items = [pool[index] for index in selected]
    if not return_all:
        return selected_items
    selected_set = set(selected)
    return selected_items + [pool[index] for index in range(len(pool)) if index not in selected_set] + items[len(pool):]


def ild_at_10(items: Sequence[Any], *, similarity: Any = None) -> float:
    """Mean pairwise content distance in the top ten (0 for fewer than two)."""
    top = list(items)[:10]
    if len(top) < 2:
        return 0.0
    if similarity is None:
        matrix = content_similarity_matrix(top)
    elif callable(similarity):
        matrix = None
    else:
        matrix = similarity
    distances = []
    for left in range(len(top)):
        for right in range(left + 1, len(top)):
            if callable(similarity):
                value = float(similarity(top[left], top[right]))
            elif isinstance(similarity, Mapping):
                a, b = _title_id(top[left]), _title_id(top[right])
                value = similarity.get((a, b), similarity.get((b, a)))
                if value is None and a in similarity:
                    nested = similarity[a]
                    value = nested.get(b, 0.0) if isinstance(nested, Mapping) else 0.0
                value = float(value or 0.0)
            else:
                value = float(matrix[left][right])
            distances.append(1.0 - value)
    return float(sum(distances) / len(distances)) if distances else 0.0


intra_list_diversity_at_10 = ild_at_10


def _ndcg_at_10(ranked: Sequence[str], relevant: set[str]) -> float:
    if not relevant:
        return 0.0
    hits = [index for index, title in enumerate(ranked[:10]) if title in relevant]
    ideal = sum(1.0 / math.log2(index + 2) for index in range(min(10, len(relevant))))
    return sum(1.0 / math.log2(index + 2) for index in hits) / ideal if ideal else 0.0


def recall_at_10(ranked: Sequence[str], relevant: set[str]) -> float:
    """Fraction of relevant titles retrieved in the top ten for one user."""
    if not relevant:
        return 0.0
    hits = sum(title in relevant for title in ranked[:10])
    return float(hits / len(relevant))


def mmr_sweep(
    ranked_by_user: Mapping[str, Sequence[Any]],
    relevant_by_user: Mapping[str, Iterable[str]],
    lambdas: Sequence[float] = (1.0, 0.90, 0.85, 0.75),
    *,
    similarity: Any = None,
) -> list[dict[str, float]]:
    """Validation-only NDCG@10/ILD@10 sweep; never reads test_final."""
    import numpy as np

    report = []
    for lambda_rel in lambdas:
        recommendations: dict[str, list[str]] = {}
        relevant: dict[str, set[str]] = {}
        diversities = []
        for user, items in ranked_by_user.items():
            diverse = mmr_rerank(
                items, lambda_rel=lambda_rel, similarity=similarity, return_all=True
            )
            recommendations[user] = [_title_id(item) for item in diverse]
            relevant[user] = {str(value) for value in relevant_by_user.get(user, ())}
            diversities.append(ild_at_10(diverse, similarity=similarity))
        ndcg = [_ndcg_at_10(recommendations[user], relevant[user]) for user in recommendations]
        report.append({
            "lambda_rel": float(lambda_rel),
            "ndcg@10": float(np.mean(ndcg)) if ndcg else 0.0,
            "ild@10": float(np.mean(diversities)) if diversities else 0.0,
            "users": len(recommendations),
        })
    return report


__all__ = [
    "RANKER_FEATURES", "RANKER_FEATURE_NAMES", "MONOTONIC_CST", "MONOTONIC_CONSTRAINTS",
    "DEFAULT_LAMBDA_REL", "MMR_POOL_SIZE",
    "normalise_scores", "normalize_scores", "merge_candidate_pools",
    "normalise_candidate_scores", "normalise_parallel_score_maps",
    "merge_and_normalise_candidate_pools",
    "merge_and_normalize_candidate_pools", "merge_parallel_candidates", "rank_reciprocal", "jaccard",
    "mood_alignment", "creator_overlap", "decade_match", "log_popularity",
    "normalised_log_popularity", "normalized_log_popularity", "user_history_len",
    "build_ranker_features", "compute_ranker_features", "extract_ranker_features",
    "make_linear_ranker", "make_hist_gbdt_ranker", "LinearRanker", "HistGBDRanker",
    "fit_rankers", "fit_ranker_models", "rerank_with_ranker", "mmr_rerank",
    "content_similarity_matrix", "cosine_similarity", "ild_at_10", "recall_at_10",
    "intra_list_diversity_at_10", "mmr_sweep",
]
