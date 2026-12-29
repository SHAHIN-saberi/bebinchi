#!/usr/bin/env python3
"""Fit heterogeneous LightGCN and the Stage-2 ranking artifacts.

    python scripts/train_stage2.py --interactions data/raw/interactions.csv \
        --catalogue data/derived/catalogue.json

The artifact retains the legacy five-parameter head for rollback and, when
validation data is available, adds the ten-feature Linear/HistGBDT ranker and
parallel LightGCN/LightFM metadata.  Legacy head negatives are sampled from
each user's real Stage-1 Top-200 pool.  Ranker negatives use the validation-only
50% hard / 50% random protocol.  No TMDB or IMDb field is read by this script,
and no test_final labels are used for training or tuning.
"""

from __future__ import annotations

import argparse
import csv
import inspect
import json
import pickle
import sys
from collections import defaultdict
from pathlib import Path
from typing import Callable, Mapping, Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

from apps.api.ml.graph_data import Interaction, load_interactions  # noqa: E402
from apps.api.ml.ranking import (  # noqa: E402
    DEFAULT_LAMBDA_REL, MONOTONIC_CST, RANKER_FEATURES,
)

MODELS_DIR = REPO_ROOT / "models"
REGISTRY_NAME = "registry.json"
STAGE2_NAME = "stage2.pkl"
LEGACY_FEATURES = ["gcn_affinity", "stage1_norm", "genre_overlap", "mood_alignment"]
FEATURES = list(RANKER_FEATURES)
POOL_SIZE = 200
NEGATIVES_PER_USER = 20
GRAPH_DIMENSIONS = 64
GRAPH_LAYERS = 2
GRAPH_LEARNING_RATE = 1e-3
GRAPH_EPOCHS = 40
# The specification fixes Adam at 1e-3; do not silently add a warmup/decay
# schedule to the production default.  Ablations can still request one.
GRAPH_WARMUP_EPOCHS = 0
GRAPH_MIN_LR = GRAPH_LEARNING_RATE
GRAPH_PATIENCE = 5
# None selects the uniform mean over all five relation groups in LightGCN.
DEFAULT_RELATION_WEIGHTS = None
ALLOWED_EVENT_SOURCES = {"first_party", "movielens", "anime"}


def load_registry() -> dict:
    path = MODELS_DIR / REGISTRY_NAME
    if not path.is_file():
        raise SystemExit(f"no registry at {path}; run build_models.py first")
    return json.loads(path.read_text(encoding="utf-8"))


def item_features_by_title(registry: dict) -> dict[str, list[str]]:
    catalogue = registry["catalogue"]
    by_position: dict[int, list[str]] = {index: [] for index in range(len(catalogue))}
    for feature, positions in registry["stage1"]["item_features"].items():
        for position in positions:
            if position in by_position:
                by_position[position].append(feature)
    return {catalogue[index]: features for index, features in by_position.items()}


def genres_of(features: list[str]) -> list[str]:
    """Reduce both intensity buckets and `:present` to a genre key."""
    keys: list[str] = []
    for feature in features:
        parts = feature.split(":")
        if len(parts) == 3 and parts[0] == "genre" and parts[1] not in keys:
            keys.append(parts[1])
    return keys


def moods_of(features: list[str]) -> dict[str, int]:
    """Decode Stage-1 mood features with the serving-side shared conversion."""
    from apps.api.ml.mood_features import moods_from_features

    return moods_from_features(features)


def read_interactions(path: Path) -> list[tuple[str, str, float]]:
    rows: list[tuple[str, str, float]] = []
    for line, interaction in enumerate(load_interactions(path), start=2):
        source = interaction.source.strip().lower()
        source = {"ml25m": "movielens", "first-party": "first_party"}.get(source, source)
        if source and source not in ALLOWED_EVENT_SOURCES:
            raise SystemExit(f"{path}:{line}: disallowed training source {source!r}")
        rows.append(interaction.as_tuple())
    return rows


def read_interaction_records(path: Path) -> list[Interaction]:
    """Read timestamps/event metadata as well as the legacy numeric weight."""
    records = load_interactions(path)
    for line, interaction in enumerate(records, start=2):
        source = interaction.source.strip().lower()
        source = {"ml25m": "movielens", "first-party": "first_party"}.get(source, source)
        if source and source not in ALLOWED_EVENT_SOURCES:
            raise SystemExit(f"{path}:{line}: disallowed training source {source!r}")
    return records


def read_catalogue(path: Path | None) -> list[dict]:
    if path is None:
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise SystemExit("catalogue must be a JSON array")
    return payload


def graph_edges(
    registry: dict,
    interactions: list[tuple[str, str, float]],
    catalogue_records: list[dict],
) -> list[tuple[str, str, str, float]]:
    """Translate approved catalogue relations into the five LightGCN groups.

    Interaction edges are positive-only.  Genre/mood edges follow §16.12:
    their weight is 1.0 when intensity is not null/blank, and the edge is
    absent otherwise.  The separate Stage-1 ``genre:<key>:present`` feature
    (C-513) remains available to the cascade reader; it does not create a
    LightGCN edge.  An explicit numeric zero is non-null and therefore keeps
    the graph relation while still producing no intensity feature.
    """
    from apps.api.ml.split import collapse_interactions

    collapsed, _removed, _empty = collapse_interactions(interactions)
    interactions = [row.as_tuple() for row in collapsed]
    edges: list[tuple[str, str, str, float]] = []
    seen: set[tuple[str, str, str]] = set()

    def add(source: str, relation: str, target: str, weight: float = 1.0) -> None:
        if not source or not target or weight <= 0:
            return
        key = (source, relation, target)
        if key not in seen:
            seen.add(key)
            edges.append((source, relation, target, float(weight)))

    for user_id, title_id, weight in interactions:
        if weight > 0:
            add(user_id, "INTERACTED", title_id, min(weight, 3.0))

    from apps.api.ml.graph_data import item_feature_families

    by_title = {record.get("id"): record for record in catalogue_records if record.get("id")}
    for title_id in registry["catalogue"]:
        record = by_title.get(title_id, {})
        # §16.12/C-507 permits only the five catalogue relation groups below.
        # Stage-1 content_type/release_year features must not create extra
        # LightGCN node/edge families or their default relation weights.
        families = item_feature_families(record)
        for genre in record.get("genres") or []:
            if not isinstance(genre, Mapping):
                continue
            layer = genre.get("layer")
            if layer not in (None, "", "genre", "subgenre"):
                continue  # audience/editorial facets are not narrative genres
            if genre.get("key") and genre.get("intensity") not in (None, ""):
                add(title_id, "HAS_GENRE", str(genre["key"]))
        for mood in record.get("moods") or []:
            if not isinstance(mood, Mapping):
                continue
            if mood.get("key") and mood.get("intensity") not in (None, ""):
                add(title_id, "HAS_MOOD", str(mood["key"]))
        for person in families["director"]:
            add(title_id, "DIRECTED", person)
        for person in families["cast"]:
            add(title_id, "ACTED_IN", person)
        for person in families["voice_actor"]:
            add(title_id, "VOICE_ACTED_IN", person)
        if record.get("age_band"):
            add(title_id, "HAS_AGE", str(record["age_band"]))
        for series_id in families["series"]:
            add(title_id, "IN_SERIES", series_id)

    # A registry-only run still gets the relation groups represented by the
    # feature index.  It cannot invent a series target from `series_flag`.
    if not catalogue_records:
        features_by_title = item_features_by_title(registry)
        for title_id, features in features_by_title.items():
            for feature in features:
                parts = feature.split(":")
                if len(parts) == 2:
                    family, key = parts
                    bucket = None
                elif len(parts) == 3:
                    family, key, bucket = parts
                else:
                    continue
                if family == "genre" and bucket in {"low", "mid", "high", "top"}:
                    add(title_id, "HAS_GENRE", key)
                elif family == "mood" and bucket in {"low", "mid", "high", "top"}:
                    add(title_id, "HAS_MOOD", key)
                elif family == "dir":
                    add(title_id, "DIRECTED", key)
                elif family == "cast":
                    add(title_id, "ACTED_IN", key)
                elif family == "age":
                    add(title_id, "HAS_AGE", key)
                elif family == "voice_actor":
                    add(title_id, "VOICE_ACTED_IN", key)
                elif family == "series":
                    add(title_id, "IN_SERIES", key)
    return edges


def _score_matrix(registry: dict, users: list[str], bundle):
    """Compute every user/catalogue score before the candidate loop.

    LightFM representations make this one matrix multiplication.  The fallback
    uses its documented pair API and is kept for small test doubles/old bundles.
    """
    import numpy as np
    from scipy import sparse

    catalogue = registry["catalogue"]
    dataset = getattr(bundle, "dataset", None)
    mapping = getattr(dataset, "_user_id_mapping", {}) if dataset is not None else {}
    stored = getattr(bundle, "user_feature_matrix", None)
    if stored is not None and all(user in mapping for user in users):
        user_matrix = stored[[mapping[user] for user in users]]
    elif dataset is not None:
        lists = getattr(bundle, "user_feature_lists", None)
        if lists is None:
            lists = [(user, []) for user in users]
        else:
            by_user = dict(lists)
            lists = [(user, by_user.get(user, [])) for user in users]
        user_matrix = dataset.build_user_features(lists, normalize=False)
    else:
        # Old bundles have no dataset.  Their predict path remains usable with
        # a profile-only row; new training bundles always take the branch above.
        user_matrix = sparse.csr_matrix((len(users), max(1, len(registry["stage1"].get("user_features", {})))))

    model = getattr(bundle, "model", None)
    if model is not None and hasattr(model, "get_user_representations"):
        user_biases, user_vectors = model.get_user_representations(features=user_matrix)
        item_biases, item_vectors = model.get_item_representations(
            features=bundle.item_features_matrix
        )
        return np.asarray(
            user_vectors @ item_vectors.T + user_biases[:, None] + item_biases[None, :],
            dtype=np.float32,
        )

    # Compatibility fallback: compute the complete matrix before build_dataset
    # enters its per-user candidate loop.
    scores = np.zeros((len(users), len(catalogue)), dtype=np.float32)
    for row, _user in enumerate(users):
        features = sparse.csr_matrix(np.tile(user_matrix[row].toarray(), (len(catalogue), 1)))
        scores[row] = bundle.predict(
            user_ids=np.zeros(len(catalogue), dtype=np.int32),
            item_ids=np.arange(len(catalogue), dtype=np.int32),
            user_features=features,
            item_features=bundle.item_features_matrix,
        )
    return scores


def build_dataset(
    registry: dict,
    interactions,
    bundle,
    *,
    graph_model=None,
    catalogue_records: list[dict] | None = None,
    seed: int = 20261019,
    metadata: dict | None = None,
    excluded_interactions=None,
):
    """Build positive/negative rows with real Top-200 pools and GCN affinity.

    ``metadata`` is optional and receives pool/negative counts for CLI reporting
    and tests.  A trained heterogeneous graph model is required: Stage-1
    representations are never relabelled as ``gcn_affinity``.
    """
    import numpy as np

    from apps.api.ml.mood_features import average_moods
    from apps.api.ml.stage2_rerank import _min_max, jaccard, mood_alignment
    from apps.api.ml.split import collapse_interactions

    collapsed, _removed, _empty = collapse_interactions(interactions)
    interactions = [row.as_tuple() for row in collapsed]
    if excluded_interactions is not None:
        excluded_rows, _excluded_removed, _excluded_empty = collapse_interactions(
            excluded_interactions
        )
        excluded_interactions = [row.as_tuple() for row in excluded_rows]

    features_by_title = item_features_by_title(registry)
    catalogue = registry["catalogue"]
    position_of = {title_id: index for index, title_id in enumerate(catalogue)}
    by_user: dict[str, list[tuple[str, float]]] = {}
    for user_id, title_id, weight in interactions:
        if title_id in position_of:
            by_user.setdefault(user_id, []).append((title_id, weight))
    excluded_by_user: dict[str, set[str]] = defaultdict(set)
    for row in excluded_interactions or []:
        if hasattr(row, "user_id") and hasattr(row, "item_id"):
            user_id, title_id = row.user_id, row.item_id
        elif isinstance(row, dict):
            user_id = row.get("user_id", row.get("user_key"))
            title_id = row.get("item_id", row.get("title_id"))
        else:
            user_id, title_id = row[0], row[1]
        if user_id is not None and title_id is not None:
            excluded_by_user[str(user_id)].add(str(title_id))

    users = sorted(by_user)
    if not users:
        return [], []

    # This is deliberately outside the per-user candidate/negative loop.
    all_scores = _score_matrix(registry, users, bundle)
    rng = np.random.default_rng(seed)
    rows: list[list[float]] = []
    labels: list[int] = []
    pool_counts: list[int] = []
    negative_counts: list[int] = []
    excluded_counts: list[int] = []
    item_user_offset = len(graph_model.graph.user_ids) if hasattr(graph_model, "graph") else None
    item_index_map = graph_model.graph.node_index if hasattr(graph_model, "graph") else None
    catalogue_graph_indices = (
        [item_index_map[f"title:{tid}"] for tid in catalogue]
        if item_index_map is not None and all(f"title:{tid}" in item_index_map for tid in catalogue)
        else None
    )
    user_index_map = graph_model.graph.node_index if hasattr(graph_model, "graph") else None
    for user_row, user_id in enumerate(users):
        pairs = by_user[user_id]
        positive_titles = list(dict.fromkeys(
            title for title, weight in pairs if weight > 0
        ))
        if not positive_titles:
            continue
        interacted = {title for title, _weight in pairs}
        # Validation pairs are known for early stopping but are never fitted.
        # Exclude them from the head's negative pool as well; test pairs are
        # intentionally not supplied by the caller.
        interacted.update(excluded_by_user.get(user_id, set()))
        positive_history = {title for title, weight in pairs if weight > 0}
        negative_history = {title for title, weight in pairs if weight < 0}
        # Eligibility is applied before the Top-200 cut.  Slicing first and
        # filtering afterwards would silently shorten the pool and change the
        # negative distribution.
        ranked_positions = [
            int(position) for position in np.argsort(-all_scores[user_row], kind="stable")
            if catalogue[int(position)] not in interacted
        ][:POOL_SIZE]
        negative_pool = [catalogue[position] for position in ranked_positions]
        if not negative_pool:
            continue
        sample_size = min(NEGATIVES_PER_USER, len(negative_pool))
        selected = set(rng.choice(negative_pool, size=sample_size, replace=False).tolist())
        negative_titles = [title for title in negative_pool if title in selected]
        # Normalise over the complete real pool (plus the positive training
        # titles), not over only the 20 sampled negatives.  Otherwise the
        # head sees a different feature scale at training and inference.
        normalisation_titles = list(dict.fromkeys(negative_pool + positive_titles))
        normalisation_positions = [position_of[title] for title in normalisation_titles]

        if graph_model is None:
            raise ValueError("real gcn_affinity requires a trained heterogeneous LightGCN")
        if catalogue_graph_indices is not None and user_index_map is not None and f"user:{user_id}" in user_index_map:
            u_vec = graph_model.embeddings[user_index_map[f"user:{user_id}"]].copy()
            negative_positions = [
                item_index_map[f"title:{title}"]
                for title in negative_history
                if f"title:{title}" in item_index_map
            ]
            if negative_positions:
                u_vec -= getattr(graph_model, "fold_in_negative_penalty", 0.35) * (
                    graph_model.embeddings[negative_positions].mean(axis=0)
                )
            g_indices = [catalogue_graph_indices[pos] for pos in normalisation_positions]
            affinities = graph_model.embeddings[g_indices] @ u_vec
        else:
            affinities = np.asarray(
                graph_model.affinity(
                    user_id, normalisation_titles, history=positive_history,
                    negative_history=negative_history,
                ), dtype=np.float64
            )
        if affinities.shape != (len(normalisation_titles),):
            raise ValueError("graph affinity returned the wrong candidate count")

        stage1_scores = [
            float(all_scores[user_row][position]) for position in normalisation_positions
        ]
        norm_affinity = _min_max(affinities.tolist())
        norm_stage1 = _min_max(stage1_scores)
        affinity_by_title = dict(zip(normalisation_titles, norm_affinity))
        stage1_by_title = dict(zip(normalisation_titles, norm_stage1))
        user_genres: list[str] = []
        for title in positive_titles:
            for key in genres_of(features_by_title[title]):
                if key not in user_genres:
                    user_genres.append(key)
        # Use the same per-title bucket values and per-mood averaging as the
        # live graph reader and the evaluation harness.
        user_moods = average_moods(
            moods_of(features_by_title[title]) for title in positive_titles
        )

        for title, label in (
            [(title, 1) for title in positive_titles]
            + [(title, 0) for title in negative_titles]
        ):
            title_features = features_by_title[title]
            rows.append([
                affinity_by_title[title],
                stage1_by_title[title],
                jaccard(user_genres, genres_of(title_features)),
                mood_alignment(user_moods, moods_of(title_features)),
            ])
            labels.append(label)
        pool_counts.append(len(negative_pool))
        negative_counts.append(len(negative_titles))
        excluded_counts.append(len(excluded_by_user.get(user_id, set())))

    if metadata is not None:
        metadata.update({
            "users": len(pool_counts),
            "stage1_pool_sizes": pool_counts,
            "negative_counts": negative_counts,
            "excluded_validation_counts": excluded_counts,
            "affinity_source": "heterogeneous_lightgcn",
        })
    return rows, labels


def balanced_negative_sampling(
    positive_title_ids: Sequence[str],
    candidate_pool: Sequence[str],
    catalogue: Sequence[str],
    *,
    excluded_ids: set[str] | None = None,
    seed: int = 42,
    negatives_per_positive: int = 2,
) -> list[tuple[str, int, str]]:
    """Sample one hard and one random negative per positive by default.

    The returned tuples are ``(title_id, label, kind)``.  Hard negatives come
    from the user's candidate pool; random negatives come from the full
    catalogue.  Known positive/excluded pairs are removed before either cut.
    Sampling is without replacement and hard/random rows are disjoint.  If a
    pool cannot supply the requested half, the partial result is returned so
    the caller can record that positive as skipped rather than silently
    changing the 50/50 ratio or inventing a negative.
    """
    import numpy as np

    if negatives_per_positive < 1:
        raise ValueError("negatives_per_positive must be positive")
    positives = list(dict.fromkeys(str(value) for value in positive_title_ids))
    catalogue = list(dict.fromkeys(str(value) for value in catalogue))
    pool = list(dict.fromkeys(str(value) for value in candidate_pool))
    excluded = {str(value) for value in (excluded_ids or set())} | set(positives)
    rng = np.random.default_rng(seed)
    hard_count = negatives_per_positive // 2
    random_count = negatives_per_positive - hard_count
    result: list[tuple[str, int, str]] = []

    def choose(values: list[str], count: int, forbidden: set[str]) -> list[str]:
        eligible = [value for value in values if value not in forbidden]
        if not eligible or count <= 0:
            return []
        size = min(count, len(eligible))
        chosen = rng.choice(eligible, size=size, replace=False).tolist()
        return [str(value) for value in chosen]

    for positive in positives:
        forbidden = excluded | {positive}
        hard = choose(pool, hard_count, forbidden)
        random = choose(catalogue, random_count, forbidden | set(hard))
        result.append((positive, 1, "positive"))
        result.extend((title, 0, "hard_negative") for title in hard)
        result.extend((title, 0, "random_negative") for title in random)
    return result


def _interaction_tuple(row) -> tuple[str, str, float]:
    if hasattr(row, "user_id") and hasattr(row, "item_id"):
        return str(row.user_id), str(row.item_id), float(row.weight)
    if isinstance(row, Mapping):
        user = row.get("user_id", row.get("user_key"))
        title = row.get("item_id", row.get("title_id"))
        return str(user), str(title), float(row.get("weight", 1.0))
    return str(row[0]), str(row[1]), float(row[2]) if len(row) > 2 else 1.0


def build_ranker_dataset(
    registry: dict,
    train_interactions: Sequence,
    validation_interactions: Sequence,
    catalogue_records: Sequence[dict],
    *,
    gcn_scores: Mapping[str, Mapping[str, float | None]] | None = None,
    ml_scores: Mapping[str, Mapping[str, float | None]] | None = None,
    candidate_pools: Mapping[str, Sequence[str]] | None = None,
    seed: int = 42,
    metadata: dict | None = None,
):
    """Build out-of-sample ranker rows using only train history and val labels.

    ``gcn_scores``/``ml_scores`` are mappings ``user -> title -> raw score``.
    They may be omitted for a deterministic unit-test fixture; production
    callers should pass the two fitted full-catalogue score matrices.  The
    function never reads a test_final interaction collection.
    """
    from apps.api.ml.mood_features import average_moods
    from apps.api.ml.ranking import (
        _record_genres,
        _record_moods,
        build_ranker_features,
        merge_candidate_pools,
        normalise_parallel_score_maps,
    )
    from apps.api.ml.split import collapse_interactions

    train = [_interaction_tuple(row) for row in collapse_interactions(train_interactions)[0]]
    validation = [
        _interaction_tuple(row) for row in collapse_interactions(validation_interactions)[0]
    ]
    catalogue = [str(record["id"]) for record in catalogue_records]
    if not catalogue:
        catalogue = list(registry["catalogue"])
    records = {str(record["id"]): record for record in catalogue_records}
    for title in catalogue:
        records.setdefault(title, {"id": title})
    gcn_scores = gcn_scores or {}
    ml_scores = ml_scores or {}
    candidate_pools = candidate_pools or {}

    train_by_user: dict[str, list[tuple[str, float]]] = defaultdict(list)
    validation_by_user: dict[str, list[tuple[str, float]]] = defaultdict(list)
    popularity: dict[str, int] = defaultdict(int)
    for user, title, weight in train:
        train_by_user[user].append((title, weight))
        popularity[title] += 1
    for user, title, weight in validation:
        validation_by_user[user].append((title, weight))

    rows: list[list[float]] = []
    labels: list[int] = []
    row_users: list[str] = []
    row_titles: list[str] = []
    row_kinds: list[str] = []
    hard_counts: list[int] = []
    random_counts: list[int] = []
    skipped: list[dict] = []
    for user in sorted(validation_by_user):
        train_pairs = train_by_user.get(user, [])
        positive_history = {title for title, weight in train_pairs if weight > 0}
        if not positive_history:
            skipped.append({"user_id": user, "reason": "no_train_positive"})
            continue
        train_seen = {title for title, _weight in train_pairs}
        validation_seen = {title for title, _weight in validation_by_user[user]}
        validation_positives = [
            title for title, weight in validation_by_user[user]
            if weight > 0 and title not in train_seen
        ]
        if not validation_positives:
            skipped.append({"user_id": user, "reason": "no_new_validation_positive"})
            continue
        # Ranks and normalization use the same eligible full catalogue as
        # serving.  In particular, seen titles cannot consume a pool slot.
        eligible = [title for title in catalogue if title not in train_seen]
        eligible_set = set(eligible)
        gcn_user = gcn_scores.get(user, {})
        ml_user = ml_scores.get(user, {})

        def ordered_scores(score_map):
            known = [
                (str(title), score) for title, score in score_map.items()
                if score is not None
            ]
            return sorted(known, key=lambda pair: (-float(pair[1]), pair[0]))

        if not gcn_user and not ml_user:
            # Explicit deterministic fallback for pure unit tests; production
            # metadata marks this rather than presenting it as model evidence.
            gcn_user = {title: -float(index) for index, title in enumerate(catalogue)}
            ml_user = {title: -float(index) for index, title in enumerate(catalogue)}
        # Normalize over the eligible full catalogue, not over only the sampled
        # rows.  This is the same population used by the serving runtime.
        normalised_scores = normalise_parallel_score_maps(gcn_user, ml_user, eligible)
        if user in candidate_pools:
            pool = [title for title in candidate_pools[user] if title in eligible_set]
        elif not gcn_user:
            pool = [title for title, _score in ordered_scores(ml_user)
                    if title in eligible_set][:100]
        elif not ml_user:
            pool = [title for title, _score in ordered_scores(gcn_user)
                    if title in eligible_set][:200]
        else:
            pool = [
                row["title_id"] for row in merge_candidate_pools(
                    gcn_user, ml_user, eligible_ids=eligible
                )
            ]
        # Keep held-out positives available for feature construction, while
        # the sampler below still excludes every validation label as a
        # negative.  Normalization remains over the eligible full catalogue,
        # not over this three-row sampled training subset.
        pool = list(dict.fromkeys([*pool, *validation_positives]))
        gcn_order = [title for title, _score in ordered_scores(gcn_user)
                     if title in eligible_set]
        ml_order = [title for title, _score in ordered_scores(ml_user)
                    if title in eligible_set]
        gcn_rank = {title: index for index, title in enumerate(gcn_order)}
        ml_rank = {title: index for index, title in enumerate(ml_order)}
        history_records = {title: records[title] for title in positive_history if title in records}
        user_genres: set[str] = set()
        for record in history_records.values():
            user_genres |= _record_genres(record)
        user_moods = average_moods(_record_moods(record) for record in history_records.values())
        user_row_hard = 0
        user_row_random = 0
        user_sampled: list[tuple[str, int, str]] = []
        for positive_index, positive in enumerate(validation_positives):
            sampled = balanced_negative_sampling(
                [positive], pool, catalogue,
                excluded_ids=train_seen | validation_seen,
                seed=seed + len(row_users) + positive_index,
                negatives_per_positive=2,
            )
            if len(sampled) < 3:
                skipped.append({
                    "user_id": user, "title_id": positive,
                    "reason": "insufficient_negative_pool",
                })
                continue
            user_sampled.extend(sampled)
        if user_sampled:
            # Build one full-pool feature matrix per user, then select the
            # positive/hard/random rows.  Normalization therefore uses the
            # same candidate population at training and inference.
            feature_titles = list(dict.fromkeys([
                *pool, *(title for title, _label, _kind in user_sampled)
            ]))
            items = []
            for title in feature_titles:
                raw_gcn = gcn_user.get(title)
                raw_ml = ml_user.get(title)
                gcn_norm, ml_norm = normalised_scores.get(title, (0.5, 0.5))
                items.append({
                    "title_id": title,
                    "gcn_score": raw_gcn,
                    "gcn_affinity": raw_gcn,
                    "ml_score": raw_ml,
                    "gcn_score_norm": gcn_norm,
                    "ml_score_norm": ml_norm,
                    "stage1_score": raw_ml if raw_ml is not None else (raw_gcn or 0.0),
                    "rank_gcn": gcn_rank.get(title),
                    "rank_ml": ml_rank.get(title),
                    "rank": ml_rank.get(title, gcn_rank.get(title, 0)),
                    "interaction_count": popularity.get(title, 0),
                })
            features = build_ranker_features(
                items,
                user_genres=user_genres,
                user_moods=user_moods,
                positive_history=positive_history,
                title_records=records,
                history_records=history_records,
                popularity_counts=popularity,
                positive_history_count=len(positive_history),
            )
            features_by_title = dict(zip(feature_titles, features))
            for title, label, kind in user_sampled:
                rows.append(features_by_title[title])
                labels.append(label)
                row_users.append(user)
                row_titles.append(title)
                row_kinds.append(kind)
                if kind == "hard_negative":
                    user_row_hard += 1
                elif kind == "random_negative":
                    user_row_random += 1
        hard_counts.append(user_row_hard)
        random_counts.append(user_row_random)

    if metadata is not None:
        metadata.update({
            "users": len(hard_counts),
            "validation_positives": sum(label for label in labels),
            "hard_negative_counts": hard_counts,
            "random_negative_counts": random_counts,
            "row_users": row_users,
            "row_titles": row_titles,
            "row_kinds": row_kinds,
            "skipped": skipped,
            "test_final_evaluated": False,
            "score_source": "fitted_full_catalogue" if gcn_scores or ml_scores else "deterministic_fixture",
        })
    return rows, labels


def fit_and_compare_rankers(
    rows: Sequence[Sequence[float]],
    labels: Sequence[int],
    *,
    users: Sequence[str] | None = None,
    titles: Sequence[str] | None = None,
    seed: int = 42,
    fit_final: bool = True,
):
    """Compare Linear/HistGBDT on val_ranker and return a serving artifact.

    When at least two users are available, every fifth sorted user is held out
    for comparison.  By default the returned models are then refit on all
    ``val_ranker`` rows for serving; ``fit_final=False`` retains the holdout
    models for an honest validation-only evaluation.  Tiny fixtures are marked
    ``in_sample_diagnostic`` rather than presented as out-of-sample evidence.
    No test_final labels are accepted by this helper.
    """
    import numpy as np

    from apps.api.ml.ranking import fit_rankers, recall_at_10

    values = np.asarray(rows, dtype=np.float64)
    target = np.asarray(labels, dtype=np.int64).reshape(-1)
    users = list(users) if users is not None else []
    titles = list(titles) if titles is not None else [str(index) for index in range(len(target))]
    if users and len(users) != len(target):
        raise ValueError("users must align with ranker rows")
    if len(titles) != len(target):
        raise ValueError("titles must align with ranker rows")
    fit_users = sorted(set(users)) if users else []
    eval_users: set[str] = set()
    if len(fit_users) >= 2:
        eval_users = set(fit_users[::5])
        if len(eval_users) == len(fit_users):
            eval_users = {fit_users[-1]}
    train_mask = np.asarray([user not in eval_users for user in users], dtype=bool) if users else np.ones(len(target), dtype=bool)
    if len(set(target[train_mask].tolist())) != 2 or not np.any(~train_mask):
        train_mask = np.ones(len(target), dtype=bool)
        eval_users = set()
    comparison_artifact = fit_rankers(
        values[train_mask], target[train_mask], random_state=seed
    )
    # The comparison models never see the held-out users.  The serving models
    # may use all validation-ranker rows only after those measurements, never
    # test_final rows.
    if eval_users and fit_final:
        artifact = fit_rankers(values, target, random_state=seed)
    else:
        artifact = comparison_artifact
    artifact["fit_rows"] = int(len(target) if eval_users and fit_final else train_mask.sum())
    evaluation_mask = ~train_mask if np.any(~train_mask) else train_mask
    comparison: dict = {
        "evaluation_mode": "user_holdout_val_ranker" if eval_users else "in_sample_diagnostic",
        "evaluation_users": sorted(eval_users),
        "metric_scope": "sampled_val_ranker_rows",
        "test_final_evaluated": False,
        "comparison_early_stopping_fallback": bool(
            comparison_artifact.get("early_stopping_fallback", False)
        ),
    }
    for name in ("linear", "hist_gbdt"):
        probabilities = np.asarray(
            comparison_artifact[name].predict_proba(values[evaluation_mask])
        )[:, 1]
        eval_indices = np.asarray(np.flatnonzero(evaluation_mask))
        by_user: dict[str, list[int]] = defaultdict(list)
        for row_index, probability in zip(eval_indices, probabilities):
            user = users[row_index] if users else "all"
            by_user[user].append((row_index, float(probability)))
        scores = []
        recalls = []
        for user, indexed in by_user.items():
            ordered = sorted(indexed, key=lambda pair: (-pair[1], titles[pair[0]]))
            ranked = [titles[index] for index, _probability in ordered]
            relevant = {
                titles[index] for index, _probability in indexed if target[index] == 1
            }
            scores.append(_ndcg_at_10(ranked, relevant))
            recalls.append(recall_at_10(ranked, relevant))
        comparison[name] = {
            "ndcg@10": float(np.mean(scores)) if scores else 0.0,
            "recall@10": float(np.mean(recalls)) if recalls else 0.0,
            "users": len(scores),
        }
    comparison["serving_early_stopping_fallback"] = bool(
        artifact.get("early_stopping_fallback", False)
    )
    artifact["comparison"] = comparison
    return artifact, comparison


def _ndcg_at_10(ranked: Sequence[str], relevant: set[str]) -> float:
    import math

    if not relevant:
        return 0.0
    hits = [index for index, title in enumerate(ranked[:10]) if title in relevant]
    ideal = sum(1.0 / math.log2(index + 2) for index in range(min(10, len(relevant))))
    return sum(1.0 / math.log2(index + 2) for index in hits) / ideal if ideal else 0.0


def _graph_affinity_with_optional_negatives(
    model,
    user_id: str,
    title_ids: Sequence[str],
    positive_history: set[str],
    negative_history: set[str],
):
    """Call current/legacy graph signatures without retrying internal errors."""
    kwargs = {"history": positive_history}
    if negative_history:
        try:
            signature = inspect.signature(model.affinity)
        except (TypeError, ValueError):
            signature = None
        accepts_negative = signature is None or any(
            parameter.name == "negative_history"
            and parameter.kind in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            )
            or parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in signature.parameters.values()
        )
        if accepts_negative:
            kwargs["negative_history"] = negative_history
    return model.affinity(user_id, title_ids, **kwargs)


def make_graph_validation_callback(
    train_interactions: Sequence[Interaction],
    validation_interactions: Sequence[Interaction],
    catalogue: Sequence[str],
) -> Callable[[object, int], float | None]:
    """Return a NDCG@10 callback that reads validation interactions only."""
    import numpy as np

    from apps.api.ml.split import collapse_interactions

    train_interactions = collapse_interactions(train_interactions)[0]
    validation_interactions = collapse_interactions(validation_interactions)[0]
    train_by_user: dict[str, set[str]] = {}
    positive_by_user: dict[str, set[str]] = {}
    negative_by_user: dict[str, set[str]] = {}
    validation_by_user: dict[str, set[str]] = {}
    for row in train_interactions:
        # All engaged titles are excluded from candidates; positive-only history
        # is kept separately for the graph user representation.
        train_by_user.setdefault(row.user_id, set()).add(row.item_id)
        if row.weight > 0:
            positive_by_user.setdefault(row.user_id, set()).add(row.item_id)
        elif row.weight < 0:
            negative_by_user.setdefault(row.user_id, set()).add(row.item_id)
    for row in validation_interactions:
        if row.weight > 0 and row.item_id in catalogue:
            validation_by_user.setdefault(row.user_id, set()).add(row.item_id)

    def callback(model, _epoch: int) -> float | None:
        values = []
        for user, relevant in validation_by_user.items():
            if not positive_by_user.get(user):
                # Do not use validation labels to invent a cold user vector.
                continue
            seen = train_by_user.get(user, set())
            truth = relevant - seen
            if not truth:
                continue
            candidates = [title for title in catalogue if title not in seen]
            if not candidates:
                continue
            scores = _graph_affinity_with_optional_negatives(
                model,
                user,
                candidates,
                positive_by_user.get(user, set()),
                negative_by_user.get(user, set()),
            )
            ranked = [
                title for title, _score in sorted(
                    zip(candidates, scores), key=lambda pair: (-pair[1], pair[0])
                )
            ]
            values.append(_ndcg_at_10(ranked, truth))
        return float(np.mean(values)) if values else None

    return callback


def _comma_floats(value: str | None) -> list[float] | None:
    if value is None:
        return None
    return [float(part.strip()) for part in value.split(",") if part.strip()]


def full_catalogue_score_maps(
    registry: dict,
    train_interactions: Sequence,
    bundle,
    graph_model,
) -> tuple[dict[str, dict[str, float]], dict[str, dict[str, float]]]:
    """Score every train user against the whole catalogue for ranker features."""
    import numpy as np

    from apps.api.ml.split import collapse_interactions

    rows = [_interaction_tuple(row) for row in collapse_interactions(train_interactions)[0]]
    users = sorted({user for user, _title, weight in rows if weight > 0})
    if not users:
        return {}, {}
    matrix = _score_matrix(registry, users, bundle)
    catalogue = list(registry["catalogue"])
    ml_maps: dict[str, dict[str, float]] = {}
    gcn_maps: dict[str, dict[str, float]] = {}
    for row_index, user in enumerate(users):
        ml_maps[user] = {
            title: float(matrix[row_index, index]) for index, title in enumerate(catalogue)
        }
        positive = {title for title_user, title, weight in rows if title_user == user and weight > 0}
        negative = {title for title_user, title, weight in rows if title_user == user and weight < 0}
        values = _graph_affinity_with_optional_negatives(
            graph_model, user, catalogue, positive, negative
        )
        gcn_maps[user] = {
            title: float(values[index]) for index, title in enumerate(catalogue)
        }
    return gcn_maps, ml_maps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, required=True)
    parser.add_argument("--catalogue", type=Path, default=None)
    parser.add_argument(
        "--validation-interactions", "--val-interactions", type=Path, default=None
    )
    parser.add_argument("--no-split", action="store_true")
    parser.add_argument("--seed", type=int, default=20261019)
    parser.add_argument(
        "--split-seed", type=int, default=None,
        help="seed for the shared train_base/val_ranker/test_final split (default: 42)",
    )
    parser.add_argument("--graph-epochs", "--epochs", type=int, default=GRAPH_EPOCHS)
    parser.add_argument("--dimensions", type=int, default=GRAPH_DIMENSIONS)
    parser.add_argument("--layers", type=int, choices=(1, 2, 3), default=GRAPH_LAYERS)
    parser.add_argument("--learning-rate", "--lr", type=float, default=GRAPH_LEARNING_RATE)
    parser.add_argument("--min-lr", type=float, default=GRAPH_MIN_LR)
    parser.add_argument("--warmup-epochs", type=int, default=GRAPH_WARMUP_EPOCHS)
    parser.add_argument("--patience", type=int, default=GRAPH_PATIENCE)
    parser.add_argument("--batch-size", type=int, default=4096)
    parser.add_argument("--l2", type=float, default=1e-4)
    parser.add_argument("--loss-type", "--loss", choices=("bpr", "infonce"), default="bpr")
    parser.add_argument("--num-negatives", type=int, default=None)
    parser.add_argument("--temperature", type=float, default=0.2)
    parser.add_argument("--edge-dropout", type=float, default=0.0)
    parser.add_argument("--no-edge-weights", dest="use_edge_weights", action="store_false")
    parser.add_argument(
        "--legacy-only", action="store_true",
        help="retain only the legacy four-feature head (for reproducible old artefacts)",
    )
    parser.set_defaults(use_edge_weights=True)
    parser.add_argument(
        "--relation-weights", default=None,
        help="comma-separated ablation weights; default is uniform over all five groups",
    )
    parser.add_argument("--layer-weights", default=None)
    args = parser.parse_args(argv)
    split_seed = args.split_seed if args.split_seed is not None else 42

    try:
        from apps.api.ml.stage2.lightgcn import LightGCN, build_graph
    except ImportError as exc:
        raise SystemExit(f"{exc}\nNumPy, SciPy and scikit-learn are image dependencies.") from exc

    registry = load_registry()
    stage1_path = MODELS_DIR / registry["stage1"]["path"]
    if not stage1_path.is_file():
        raise SystemExit(f"stage-1 artefact missing: {stage1_path}")
    with stage1_path.open("rb") as handle:
        bundle = pickle.load(handle)

    all_interactions = read_interaction_records(args.interactions)
    catalogue_records = read_catalogue(args.catalogue)
    split = None
    if args.validation_interactions:
        from apps.api.ml.split import collapse_interactions, preference_pairs

        validation = read_interaction_records(args.validation_interactions)
        validation_pairs = preference_pairs(validation)
        interactions = [
            row for row in all_interactions
            if (row.user_id, row.item_id) not in validation_pairs
        ]
        interactions, train_removed, train_empty = collapse_interactions(interactions)
        validation, val_removed, val_empty = collapse_interactions(validation)
        assert all(
            (row.user_id, row.item_id) not in validation_pairs for row in interactions
        ), "validation pair entered Stage-2 training data"
        split_metadata = {
            "mode": "external-validation",
            "validation_pairs": len(validation_pairs),
            "train_duplicate_pairs_removed": train_removed,
            "train_zero_sum_pairs_dropped": train_empty,
            "validation_duplicate_pairs_removed": val_removed,
            "validation_zero_sum_pairs_dropped": val_empty,
        }
    elif args.no_split:
        from apps.api.ml.split import collapse_interactions

        interactions, removed, empty = collapse_interactions(all_interactions)
        validation = []
        split_metadata = {
            "mode": "none",
            "duplicate_pairs_removed": removed,
            "zero_sum_pairs_dropped": empty,
        }
    else:
        from apps.api.ml.split import assert_no_leakage, three_way_split

        split = three_way_split(all_interactions, random_state=split_seed)
        interactions = list(split.train_base)
        validation = list(split.val_ranker)
        split_metadata = {
            "mode": split.mode,
            "split_seed": split_seed,
            "train_base": len(split.train_base),
            "val_ranker": len(split.val_ranker),
            "duplicate_pairs_removed": split.duplicate_pairs_removed,
            "zero_sum_pairs_dropped": split.empty_pairs_dropped,
            "shown_rows_excluded": split.shown_rows_excluded,
            "zero_weight_rows_excluded": split.zero_weight_rows_excluded,
        }

    interaction_tuples = [row.as_tuple() for row in interactions]
    edges = graph_edges(registry, interaction_tuples, catalogue_records)
    users = sorted({row.user_id for row in interactions if row.weight > 0})
    graph = build_graph(users, registry["catalogue"], edges)
    if split is not None:
        # This executable assertion proves that no validation/test interaction
        # edge was supplied to the graph constructor.
        assert_no_leakage(split, graph=graph)

    num_negatives = args.num_negatives
    if num_negatives is None:
        num_negatives = 8 if args.loss_type == "infonce" else 3
    relation_weights = _comma_floats(args.relation_weights)
    layer_weights = _comma_floats(args.layer_weights)
    validation_callback = None
    if validation:
        validation_callback = make_graph_validation_callback(
            interactions, validation, registry["catalogue"]
        )
    graph_model = LightGCN(
        graph,
        dimensions=args.dimensions,
        layers=args.layers,
        learning_rate=args.learning_rate,
        batch_size=args.batch_size,
        epochs=args.graph_epochs,
        l2=args.l2,
        seed=args.seed,
        loss_type=args.loss_type,
        num_negatives=num_negatives,
        temperature=args.temperature,
        use_edge_weights=args.use_edge_weights,
        relation_weights=relation_weights,
        layer_weights=layer_weights,
        edge_dropout=args.edge_dropout,
        warmup_epochs=args.warmup_epochs,
        min_lr=args.min_lr,
        patience=args.patience,
    ).fit(
        validation_callback=validation_callback,
        epochs=args.graph_epochs,
        patience=args.patience,
        excluded_interactions=validation,
    )

    metadata: dict = {"split": split_metadata}
    rows, labels = build_dataset(
        registry,
        interaction_tuples,
        bundle,
        graph_model=graph_model,
        catalogue_records=catalogue_records,
        seed=args.seed,
        metadata=metadata,
        excluded_interactions=validation,
    )
    if not rows:
        raise SystemExit("no training pairs: each user needs a positive and a Top-200 negative")
    positives = sum(labels)
    if positives == 0 or positives == len(labels):
        raise SystemExit(f"degenerate labels ({positives} positive of {len(labels)})")

    from apps.api.ml.stage2_rerank import MonotoneLogisticHead

    # Keep the legacy head in the artifact for old registries and rollbacks.
    head = MonotoneLogisticHead().fit(rows, labels)
    ranker_payload = None
    ranker_comparison = None
    ranker_error = None
    popularity_counts: dict[str, int] = defaultdict(int)
    for _user, title, _weight in interaction_tuples:
        popularity_counts[title] += 1
    if validation and not args.legacy_only:
        try:
            gcn_maps, ml_maps = full_catalogue_score_maps(
                registry, interactions, bundle, graph_model
            )
            ranker_metadata: dict = {}
            ranker_rows, ranker_labels = build_ranker_dataset(
                registry,
                interactions,
                validation,
                catalogue_records,
                gcn_scores=gcn_maps,
                ml_scores=ml_maps,
                seed=42,
                metadata=ranker_metadata,
            )
            if ranker_rows and len(set(ranker_labels)) == 2:
                ranker_payload, ranker_comparison = fit_and_compare_rankers(
                    ranker_rows,
                    ranker_labels,
                    users=ranker_metadata.get("row_users"),
                    titles=ranker_metadata.get("row_titles"),
                    seed=42,
                )
                ranker_payload["popularity_counts"] = dict(popularity_counts)
                ranker_payload["lambda_rel"] = DEFAULT_LAMBDA_REL
                ranker_payload["training_split"] = split_metadata
            else:
                ranker_error = "validation did not produce both ranker classes"
        except (ValueError, RuntimeError) as exc:
            # The legacy artifact remains usable, but the CLI explicitly reports
            # that the requested ten-feature artifact was not produced.
            ranker_error = str(exc)
    artifact_features = FEATURES if ranker_payload is not None else LEGACY_FEATURES
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    target = MODELS_DIR / STAGE2_NAME
    payload = {
        "model": graph_model,
        "head": head,
        "catalogue": registry["catalogue"],
        "features": artifact_features,
        "legacy_features": LEGACY_FEATURES,
        "affinity": "heterogeneous_lightgcn",
        "training_split": split_metadata,
    }
    if ranker_payload is not None:
        payload["ranker"] = ranker_payload
        payload["popularity_counts"] = dict(popularity_counts)
        payload["lambda_rel"] = DEFAULT_LAMBDA_REL
    with target.open("wb") as handle:
        pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)

    registry["stage2"] = {
        "path": STAGE2_NAME,
        "model": "parallel_lightgcn_lightfm_hybrid" if ranker_payload is not None else "heterogeneous_lightgcn",
        "features": artifact_features,
        "legacy_features": LEGACY_FEATURES,
        "pairs": len(rows),
        "positives": positives,
        "hyperparameters": {
            "dimensions": args.dimensions,
            "layers": args.layers,
            "learning_rate": args.learning_rate,
            "min_lr": args.min_lr,
            "warmup_epochs": args.warmup_epochs,
            "batch_size": args.batch_size,
            "epochs": args.graph_epochs,
            "l2": args.l2,
            "loss_type": args.loss_type,
            "num_negatives": num_negatives,
            "temperature": args.temperature,
            "use_edge_weights": args.use_edge_weights,
            "relation_weights": graph_model.relation_weights,
            "layer_weights": graph_model.layer_weights,
            "edge_dropout": args.edge_dropout,
            "patience": args.patience,
            "best_epoch": graph_model.best_epoch,
        },
        "notes": "NumPy/SciPy parallel LightGCN + LightFM; validation-only ranker/MMR",
    }
    if ranker_payload is not None:
        registry["stage2"]["ranker"] = {
            "linear": "StandardScaler+LogisticRegression",
            "hist_gbdt": "HistGradientBoostingClassifier",
            "scaler": "StandardScaler",
            "features": FEATURES,
            "monotonic_cst": list(MONOTONIC_CST),
            "lambda_rel": DEFAULT_LAMBDA_REL,
            "early_stopping_fallback": ranker_payload.get("early_stopping_fallback", False),
            "comparison": ranker_comparison,
        }
    elif ranker_error:
        registry["stage2"]["ranker_error"] = ranker_error
    (MODELS_DIR / REGISTRY_NAME).write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"wrote {target} ({target.stat().st_size / 1024:.1f} KiB)")
    print(f"  pairs:      {len(rows)}")
    print(f"  positives:  {positives} ({positives / len(rows):.1%})")
    print(f"  users:      {metadata.get('users', 0)}")
    print(f"  affinity:   {metadata.get('affinity_source', 'heterogeneous_lightgcn')}")
    print(f"  split:      {split_metadata}")
    print(f"  loss:       {args.loss_type}, negatives={num_negatives}, dropout={args.edge_dropout}")
    if graph_model.best_epoch is not None:
        print(f"  best epoch: {graph_model.best_epoch}; NDCG@10={graph_model.best_validation_ndcg_at_10:.6f}")
    print(f"  legacy coefficients: {dict(zip(LEGACY_FEATURES, [round(v, 3) for v in head.coef_[0]]))}")
    if ranker_comparison is not None:
        print(f"  val_ranker comparison: {ranker_comparison}")
    elif ranker_error:
        print(f"  ten-feature ranker not fitted: {ranker_error}")
    print("\nregistry updated: parallel retrieval + ranker artifact registered")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
