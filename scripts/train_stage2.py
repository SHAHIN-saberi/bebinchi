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
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "apps" / "api"))

MODELS_DIR = REPO_ROOT / "models"
REGISTRY_NAME = "registry.json"
STAGE2_NAME = "stage2.pkl"
FEATURES = ["gcn_affinity", "stage1_norm", "genre_overlap", "mood_alignment"]
POOL_SIZE = 200
NEGATIVES_PER_USER = 20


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
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = {"user_id", "title_id", "weight"} - set(reader.fieldnames or [])
        if missing:
            raise SystemExit(f"{path} is missing columns: {sorted(missing)}")
        for line, row in enumerate(reader, start=2):
            source = (row.get("source") or "").strip().lower()
            source = {"ml25m": "movielens", "first-party": "first_party"}.get(source, source)
            if source and source not in {"first_party", "movielens", "anime"}:
                raise SystemExit(f"{path}:{line}: disallowed training source {source!r}")
            try:
                rows.append((row["user_id"].strip(), row["title_id"].strip(), float(row["weight"])))
            except (TypeError, ValueError):
                raise SystemExit(f"{path}:{line}: bad row {row!r}") from None
    return rows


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

    Interaction edges are positive-only.  Genre/mood edges follow §16.12 and
    require an intensity; the separate `:present` Stage-1 feature remains in
    the registry even when it is not an intensity-bearing graph edge.
    """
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

    by_title = {record.get("id"): record for record in catalogue_records if record.get("id")}
    for title_id in registry["catalogue"]:
        record = by_title.get(title_id, {})
        for genre in record.get("genres") or []:
            if genre.get("key"):
                add(title_id, "HAS_GENRE", str(genre["key"]))
        for mood in record.get("moods") or []:
            if mood.get("key"):
                add(title_id, "HAS_MOOD", str(mood["key"]))
        for person in record.get("directors") or []:
            add(title_id, "DIRECTED", str(person))
        actors = record.get("actor_ids") if record.get("actor_ids") is not None else record.get("cast")
        for person in actors or []:
            add(title_id, "ACTED_IN", str(person))
        for person in (record.get("voice_actor_ids") or record.get("voice_actors") or []):
            add(title_id, "VOICE_ACTED_IN", str(person))
        if record.get("age_band"):
            add(title_id, "HAS_AGE", str(record["age_band"]))
        if record.get("series_id"):
            add(title_id, "IN_SERIES", str(record["series_id"]))

    # A registry-only run still gets the relation groups represented by the
    # feature index.  It cannot invent a series target from `series_flag`.
    if not catalogue_records:
        features_by_title = item_features_by_title(registry)
        for title_id, features in features_by_title.items():
            for feature in features:
                parts = feature.split(":")
                if len(parts) != 3:
                    continue
                family, key, bucket = parts
                if family == "genre":
                    add(title_id, "HAS_GENRE", key)
                elif family == "mood":
                    add(title_id, "HAS_MOOD", key)
                elif family == "dir":
                    add(title_id, "DIRECTED", key)
                elif family == "cast":
                    add(title_id, "ACTED_IN", key)
                elif family == "age":
                    add(title_id, "HAS_AGE", key)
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
):
    """Build positive/negative rows with real Top-200 pools and GCN affinity.

    ``metadata`` is optional and receives pool/negative counts for CLI reporting
    and tests.  A trained heterogeneous graph model is required: Stage-1
    representations are never relabelled as ``gcn_affinity``.
    """
    import numpy as np

    from apps.api.ml.mood_features import average_moods
    from apps.api.ml.stage2_rerank import _min_max, jaccard, mood_alignment

    features_by_title = item_features_by_title(registry)
    catalogue = registry["catalogue"]
    position_of = {title_id: index for index, title_id in enumerate(catalogue)}
    by_user: dict[str, list[tuple[str, float]]] = {}
    for user_id, title_id, weight in interactions:
        if title_id in position_of:
            by_user.setdefault(user_id, []).append((title_id, weight))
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
        positive_history = {title for title, weight in pairs if weight > 0}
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
            u_vec = graph_model.embeddings[user_index_map[f"user:{user_id}"]]
            g_indices = [catalogue_graph_indices[pos] for pos in normalisation_positions]
            affinities = graph_model.embeddings[g_indices] @ u_vec
        else:
            affinities = np.asarray(
                graph_model.affinity(
                    user_id, normalisation_titles, history=positive_history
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

    if metadata is not None:
        metadata.update({
            "users": len(pool_counts),
            "stage1_pool_sizes": pool_counts,
            "negative_counts": negative_counts,
            "affinity_source": "heterogeneous_lightgcn",
        })
    return rows, labels


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, required=True)
    parser.add_argument("--catalogue", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=20261019)
    parser.add_argument("--graph-epochs", type=int, default=40)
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

    interactions = read_interactions(args.interactions)
    catalogue_records = read_catalogue(args.catalogue)
    edges = graph_edges(registry, interactions, catalogue_records)
    users = sorted({user_id for user_id, _title_id, weight in interactions if weight > 0})
    graph = build_graph(users, registry["catalogue"], edges)
    graph_model = LightGCN(
        graph,
        dimensions=64,
        layers=2,
        learning_rate=1e-3,
        batch_size=4096,
        epochs=args.graph_epochs,
        l2=1e-4,
        seed=args.seed,
    ).fit()

    metadata: dict = {}
    rows, labels = build_dataset(
        registry,
        interactions,
        bundle,
        graph_model=graph_model,
        catalogue_records=catalogue_records,
        seed=args.seed,
        metadata=metadata,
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
            "dimensions": 64, "layers": 2, "learning_rate": 1e-3,
            "batch_size": 4096, "epochs": args.graph_epochs, "l2": 1e-4,
        },
        "notes": "LightGCN + five-parameter logistic head; Top-200 negatives",
    }
    (MODELS_DIR / REGISTRY_NAME).write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print(f"wrote {target} ({target.stat().st_size / 1024:.1f} KiB)")
    print(f"  pairs:      {len(rows)}")
    print(f"  positives:  {positives} ({positives / len(rows):.1%})")
    print(f"  users:      {metadata.get('users', 0)}")
    print(f"  affinity:   {metadata.get('affinity_source', 'heterogeneous_lightgcn')}")
    print(f"  coefficients: {dict(zip(FEATURES, [round(v, 3) for v in head.coef_[0]]))}")
    print("\nregistry updated: heterogeneous LightGCN + cascade head registered")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
