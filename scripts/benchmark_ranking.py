#!/usr/bin/env python3
"""Lightweight in-memory End-to-End ranking latency benchmark.

This measures retrieval/merge + ten-feature extraction + ranker inference + MMR
for a sample of users.  It uses deterministic synthetic content and scores, so
it is a latency diagnostic only; it does not evaluate test_final or establish
model quality.  No Neo4j, LightFM, torch, or new package is required.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from apps.api.ml.ranking import (
    make_hist_gbdt_ranker,
    make_linear_ranker,
    merge_candidate_pools,
    normalise_parallel_score_maps,
    rerank_with_ranker,
)


def _records(count: int) -> list[dict]:
    genres = ["drama", "comedy", "crime", "romance", "thriller"]
    moods = ["warm", "dark", "tense", "hopeful"]
    records = []
    for index in range(count):
        records.append({
            "id": f"title-{index:04d}",
            "content_type": "film" if index % 3 else "series",
            "release_year": 1970 + (index * 7) % 55,
            "genres": [{"key": genres[index % len(genres)], "intensity": 5}],
            "moods": [{"key": moods[index % len(moods)], "intensity": 5}],
            "credits": [{"person_id": f"person-{index % 37}", "role": "director"}],
            "relations": [{"relation": "part_of_series", "target_id": f"series-{index % 11}"}],
            "interaction_count": index % 23,
        })
    return records


def _user_context(user_index: int, records: list[dict]):
    positive = list(dict.fromkeys(
        records[(user_index * 13 + offset * 17) % len(records)]["id"]
        for offset in range(3)
    ))
    history = {title: next(record for record in records if record["id"] == title) for title in positive}
    user_genres = sorted({genre["key"] for record in history.values() for genre in record["genres"]})
    user_moods = {
        mood["key"]: mood["intensity"]
        for record in history.values() for mood in record["moods"]
    }
    return positive, history, user_genres, user_moods


def _fit_benchmark_ranker(name: str, seed: int):
    rng = np.random.default_rng(seed)
    X = rng.normal(size=(800, 10))
    y = (X[:, 0] + 0.4 * X[:, 1] + rng.normal(scale=0.2, size=800) > 0).astype(int)
    model = make_hist_gbdt_ranker(random_state=seed) if name == "hist_gbdt" else make_linear_ranker(random_state=seed)
    model.fit(X, y)
    return model


def benchmark(users: int, catalogue_size: int, ranker_name: str, seed: int) -> dict:
    if users < 1 or catalogue_size < 10:
        raise ValueError("users must be positive and catalogue_size at least 10")
    records = _records(catalogue_size)
    by_id = {record["id"]: record for record in records}
    catalogue = list(by_id)
    popularity = {record["id"]: record["interaction_count"] for record in records}
    model = _fit_benchmark_ranker(ranker_name, seed)
    latencies = []
    for user_index in range(users):
        positive, history, user_genres, user_moods = _user_context(user_index, records)
        started = time.perf_counter()
        # Score generation is inside the measured retrieval section.  The
        # deterministic generator stands in for the two fitted model calls.
        rng = np.random.default_rng(seed + user_index)
        gcn = {title: float(rng.random()) for title in catalogue}
        ml = {title: float(rng.random()) for title in catalogue}
        merged = merge_candidate_pools(gcn, ml)
        normalised = normalise_parallel_score_maps(gcn, ml, catalogue)
        candidates = []
        for row in merged:
            item = dict(by_id[row["title_id"]])
            item.update(row)
            item["gcn_score_norm"], item["ml_score_norm"] = normalised.get(
                row["title_id"], (0.5, 0.5)
            )
            candidates.append(item)
        rerank_with_ranker(
            model,
            candidates,
            apply_mmr=True,
            lambda_rel=0.85,
            user_genres=user_genres,
            user_moods=user_moods,
            positive_history=positive,
            title_records=by_id,
            history_records=history,
            popularity_counts=popularity,
            positive_history_count=len(positive),
        )
        latencies.append((time.perf_counter() - started) * 1000.0)
    values = np.asarray(latencies, dtype=float)
    return {
        "users": users,
        "catalogue_size": catalogue_size,
        "ranker": ranker_name,
        "score_source": "deterministic_fixture_latency_only",
        "test_final_evaluated": False,
        "latency_ms": {
            "p50": float(np.percentile(values, 50)),
            "p95": float(np.percentile(values, 95)),
            "mean": float(values.mean()),
            "min": float(values.min()),
            "max": float(values.max()),
        },
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--users", type=int, default=100)
    parser.add_argument("--catalogue-size", type=int, default=320)
    parser.add_argument("--ranker", choices=("hist_gbdt", "linear"), default="hist_gbdt")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    report = benchmark(args.users, args.catalogue_size, args.ranker, args.seed)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
