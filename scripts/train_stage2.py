#!/usr/bin/env python3
"""Fit heterogeneous LightGCN and the five-parameter cascade head.

    python scripts/train_stage2.py --interactions data/raw/interactions.csv \
        --catalogue data/derived/catalogue.json

The Stage-2 artefact contains both the graph model and the logistic head.  The
head has four features plus a bias (five parameters).  Its negative examples
are sampled from each user's real Stage-1 Top-200 pool; they are not random
catalogue rows.  No TMDB or IMDb field is read by this script.
"""

from __future__ import annotations

import argparse
import csv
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

MODELS_DIR = REPO_ROOT / "models"
REGISTRY_NAME = "registry.json"
STAGE2_NAME = "stage2.pkl"
FEATURES = ["gcn_affinity", "stage1_norm", "genre_overlap", "mood_alignment"]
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


def _ndcg_at_10(ranked: Sequence[str], relevant: set[str]) -> float:
    import math

    if not relevant:
        return 0.0
    hits = [index for index, title in enumerate(ranked[:10]) if title in relevant]
    ideal = sum(1.0 / math.log2(index + 2) for index in range(min(10, len(relevant))))
    return sum(1.0 / math.log2(index + 2) for index in hits) / ideal if ideal else 0.0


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
            scores = model.affinity(
                user,
                candidates,
                history=positive_by_user.get(user, set()),
                negative_history=negative_by_user.get(user, set()),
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


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, required=True)
    parser.add_argument("--catalogue", type=Path, default=None)
    parser.add_argument(
        "--validation-interactions", "--val-interactions", type=Path, default=None
    )
    parser.add_argument("--no-split", action="store_true")
    parser.add_argument("--seed", type=int, default=20261019)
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
    parser.set_defaults(use_edge_weights=True)
    parser.add_argument(
        "--relation-weights", default=None,
        help="comma-separated ablation weights; default is uniform over all five groups",
    )
    parser.add_argument("--layer-weights", default=None)
    args = parser.parse_args(argv)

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

        split = three_way_split(all_interactions)
        interactions = list(split.train_base)
        validation = list(split.val_ranker)
        split_metadata = {
            "mode": split.mode,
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

    head = MonotoneLogisticHead().fit(rows, labels)
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    target = MODELS_DIR / STAGE2_NAME
    payload = {
        "model": graph_model,
        "head": head,
        "catalogue": registry["catalogue"],
        "features": FEATURES,
        "affinity": "heterogeneous_lightgcn",
        "training_split": split_metadata,
    }
    with target.open("wb") as handle:
        pickle.dump(payload, handle, protocol=pickle.HIGHEST_PROTOCOL)

    registry["stage2"] = {
        "path": STAGE2_NAME,
        "model": "heterogeneous_lightgcn",
        "features": FEATURES,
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
        "notes": "NumPy/SciPy LightGCN + existing logistic head; validation-only early stopping",
    }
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
    print(f"  coefficients: {dict(zip(FEATURES, [round(v, 3) for v in head.coef_[0]]))}")
    print("\nregistry updated: heterogeneous LightGCN + cascade head registered")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
