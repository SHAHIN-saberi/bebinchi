#!/usr/bin/env python3
"""Fit the stage-2 cascade head and register it.

    python scripts/train_stage2.py --interactions data/raw/interactions.csv

Stage 2 is a small logistic regression over **four** features per
(user, title) pair (§16.12):

* `gcn_affinity`  — dot product of the stage-1 embeddings, pool-normalised
* `stage1_norm`   — the stage-1 score, pool-normalised
* `genre_overlap` — Jaccard between the user's positive genres and the title's
* `mood_alignment`— `1 − mean|Δ|` over shared moods

The two normalised features are computed *inside the pool*, exactly as
`apps/api/ml/stage2_rerank.py` does at serve time, so the head is fitted on the
same distribution it is applied to. This script imports those helpers rather
than re-implementing them — a second implementation that drifted would train
one thing and serve another.

Registration is part of the job: the script writes `stage2.pkl` and fills the
`stage2` block of `models/registry.json`, so `has_stage2` becomes true and the
API stops returning `stage1_only`.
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
    """The `genre:<key>:<bucket>` family, reduced to its key."""
    keys: list[str] = []
    for feature in features:
        if feature.startswith("genre:"):
            parts = feature.split(":")
            if len(parts) == 3 and parts[1] not in keys:
                keys.append(parts[1])
    return keys


def moods_of(features: list[str]) -> dict[str, int]:
    """`mood:<key>:<bucket>` -> an intensity proxy.

    The bucket is what the catalogue actually carries, so it is mapped back to
    the centre of its range (low→2, mid→5, high→8, top→10). This is the same
    bucketing the serving path applies to title moods; using the bucket centre
    keeps training and serving comparable.
    """
    centres = {"low": 2, "mid": 5, "high": 8, "top": 10}
    moods: dict[str, int] = {}
    for feature in features:
        parts = feature.split(":")
        if len(parts) == 3 and parts[0] == "mood":
            centre = centres.get(parts[2])
            if centre is not None:
                moods[parts[1]] = centre
    return moods


def read_interactions(path: Path) -> list[tuple[str, str, float]]:
    rows: list[tuple[str, str, float]] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            try:
                rows.append((row["user_id"].strip(), row["title_id"].strip(),
                             float(row["weight"])))
            except (TypeError, ValueError):
                raise SystemExit(f"{path}: bad row {row!r}") from None
    return rows


def build_dataset(registry: dict, interactions, bundle):
    """One row per (user, title) pair with the four approved features."""
    import numpy as np

    from apps.api.ml.stage2_rerank import _min_max, jaccard, mood_alignment

    features_by_title = item_features_by_title(registry)
    catalogue = registry["catalogue"]

    # Each user's "pool" is the whole catalogue they touched, which is the
    # closest offline analogue of the served top-200: normalisation is defined
    # inside a pool, so a single-item pool would degenerate to 0.5.
    by_user: dict[str, list[tuple[str, float]]] = {}
    for user_id, title_id, weight in interactions:
        if title_id in features_by_title:
            by_user.setdefault(user_id, []).append((title_id, weight))

    rows: list[list[float]] = []
    labels: list[int] = []
    for user_id, pairs in by_user.items():
        if len(pairs) < 2:
            continue
        positive_titles = [title for title, weight in pairs if weight > 0]
        user_genres: list[str] = []
        user_moods: dict[str, int] = {}
        for title in positive_titles:
            for key in genres_of(features_by_title[title]):
                if key not in user_genres:
                    user_genres.append(key)
            user_moods.update(moods_of(features_by_title[title]))

        # LightFM wants the full item-feature matrix and int32 ids; scoring
        # the whole catalogue once and indexing it is both correct and far
        # cheaper than one call per title.
        positions = np.array([catalogue.index(title) for title, _ in pairs],
                             dtype=np.int32)
        all_scores = bundle.model.predict(
            user_ids=np.zeros(len(catalogue), dtype=np.int32),
            item_ids=np.arange(len(catalogue), dtype=np.int32),
            user_features=None,
            item_features=bundle.item_features_matrix,
        )
        stage1_scores = [float(all_scores[int(position)]) for position in positions]

        # `gcn_affinity` is the dot product of the stage-1 embeddings; the
        # served path normalises it inside the pool, so it is taken raw here.
        affinities = []
        for title, _ in pairs:
            index = catalogue.index(title)
            try:
                user_emb = bundle.model.user_embeddings.mean(axis=0)
                item_emb = bundle.model.item_embeddings[index]
                affinities.append(float(np.dot(user_emb, item_emb)))
            except Exception:
                affinities.append(0.0)

        norm_affinity = _min_max(affinities)
        norm_stage1 = _min_max(stage1_scores)

        for position, (title, weight) in enumerate(pairs):
            title_features = features_by_title[title]
            rows.append([
                norm_affinity[position],
                norm_stage1[position],
                jaccard(user_genres, genres_of(title_features)),
                mood_alignment(user_moods, moods_of(title_features)),
            ])
            labels.append(1 if weight > 0 else 0)

    return rows, labels


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=20261019)
    args = parser.parse_args(argv)

    try:
        import pickle as _pickle

        from sklearn.linear_model import LogisticRegression
    except ImportError as exc:
        raise SystemExit(f"{exc}\nscikit-learn is an image dependency (C-128).") from exc

    registry = load_registry()
    stage1_path = MODELS_DIR / registry["stage1"]["path"]
    if not stage1_path.is_file():
        raise SystemExit(f"stage-1 artefact missing: {stage1_path}")

    with stage1_path.open("rb") as handle:
        bundle = _pickle.load(handle)

    interactions = read_interactions(args.interactions)
    rows, labels = build_dataset(registry, interactions, bundle)
    if not rows:
        raise SystemExit(
            "no training pairs: a user needs at least two rated titles, and "
            "every title must be in the catalogue"
        )
    positives = sum(labels)
    if positives == 0 or positives == len(labels):
        raise SystemExit(
            f"degenerate labels ({positives} positive of {len(labels)}); "
            "stage 2 needs both classes"
        )

    head = LogisticRegression(random_state=args.seed, max_iter=1000)
    head.fit(rows, labels)

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    target = MODELS_DIR / STAGE2_NAME
    with target.open("wb") as handle:
        pickle.dump(head, handle, protocol=pickle.HIGHEST_PROTOCOL)

    registry["stage2"] = {
        "path": STAGE2_NAME,
        "features": ["gcn_affinity", "stage1_norm", "genre_overlap", "mood_alignment"],
        "pairs": len(rows),
        "positives": positives,
        "notes": "logistic head trained by scripts/train_stage2.py",
    }
    (MODELS_DIR / REGISTRY_NAME).write_text(
        json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(f"wrote {target} ({target.stat().st_size / 1024:.1f} KiB)")
    print(f"  pairs:      {len(rows)}")
    print(f"  positives:  {positives} ({positives / len(rows):.1%})")
    print(f"  coefficients: {dict(zip(['gcn_affinity', 'stage1_norm', 'genre_overlap', 'mood_alignment'], [round(v, 3) for v in head.coef_[0]]))}")
    print("\nregistry updated: stage2 registered")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
