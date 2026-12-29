#!/usr/bin/env python3
"""Offline, global-temporal evaluation harness (§16.13/C-485–C-487).

The pure split, metric and bootstrap functions are usable without Django or a
trained artefact.  The CLI reads an interactions CSV and a catalogue JSON,
trains the requested configurations on the training window, and writes a
Markdown report.  ``--grid`` performs the approved validation-only hyperparameter
search before the final retrain.  Missing optional LightFM/runtime dependencies are reported as
``unavailable``; no synthetic metric is presented as a production result.

Interaction CSV columns: ``user_id,title_id,weight,ts_utc,source``.  ``source``
must be first_party, movielens or anime.  TMDB/IMDb metadata is not an accepted
training source.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, Mapping, Sequence

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

ALLOWED_EVENT_SOURCES = {"first_party", "movielens", "anime"}
MODEL_NAMES = ("popularity", "content_lightfm", "lightfm", "lightgcn", "cascade")


@dataclass(frozen=True)
class Event:
    user_id: str
    title_id: str
    weight: float
    ts_utc: str
    source: str = "first_party"


@dataclass
class TemporalSplit:
    train: list[Event]
    validation: list[Event]
    test: list[Event]
    t1: str
    t2: str


def read_events(path: Path) -> list[Event]:
    events: list[Event] = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"user_id", "title_id", "weight"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"missing interaction columns: {sorted(missing)}")
        for line, row in enumerate(reader, start=2):
            source = (row.get("source") or "first_party").strip().lower()
            source = {"ml25m": "movielens", "first-party": "first_party"}.get(source, source)
            if source not in ALLOWED_EVENT_SOURCES:
                raise ValueError(f"line {line}: disallowed training source {source!r}")
            timestamp = (row.get("ts_utc") or row.get("timestamp") or "").strip()
            if not timestamp:
                raise ValueError(f"line {line}: ts_utc/timestamp is required")
            # ISO timestamps sort chronologically when normalized to UTC.  Keep
            # the original string in the event for audit and parse for ordering.
            try:
                parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                normalized = parsed.astimezone(timezone.utc).isoformat()
            except ValueError as exc:
                raise ValueError(f"line {line}: invalid timestamp {timestamp!r}") from exc
            events.append(Event(
                user_id=row["user_id"].strip(), title_id=row["title_id"].strip(),
                weight=float(row["weight"]), ts_utc=normalized, source=source,
            ))
    return events


def temporal_split(events: Sequence[Event], *, validation_fraction: float = 0.2,
                   test_fraction: float = 0.2) -> TemporalSplit:
    """One global chronological split with source-aware minimum windows.

    The first-party minima are 20% in each of validation and test by default;
    MovieLens minima are 10% in each.  The cut points are chosen globally, not
    independently per user.  If the snapshot does not contain enough events
    to satisfy those minima, the split fails closed instead of silently
    reporting metrics from an incomparable window.
    """
    if not events:
        raise ValueError("no events to split")
    if (validation_fraction <= 0 or test_fraction <= 0
            or validation_fraction + test_fraction >= 1):
        raise ValueError("validation/test fractions must leave a non-empty training window")
    def timestamp_key(event: Event) -> str:
        try:
            parsed = datetime.fromisoformat(event.ts_utc.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc).isoformat()
        except (AttributeError, ValueError) as exc:
            raise ValueError(f"invalid event timestamp {event.ts_utc!r}") from exc

    ordered = sorted(
        events, key=lambda event: (timestamp_key(event), event.user_id, event.title_id)
    )
    n = len(ordered)
    if n < 3:
        raise ValueError("at least three events are required for a temporal split")

    # T1 and T2 are instants, not row positions.  Keep all events with the same
    # UTC instant in one window; otherwise a tie can put an event at T1 in
    # both ``train`` (before T1) and ``validation`` (at/after T1).
    groups: list[list[Event]] = []
    group_keys: list[str] = []
    for event in ordered:
        key = timestamp_key(event)
        if not groups or group_keys[-1] != key:
            groups.append([event])
            group_keys.append(key)
        else:
            groups[-1].append(event)
    group_count = len(groups)
    if group_count < 3:
        raise ValueError("at least three distinct timestamps are required for a temporal split")
    bounds = [0]
    for group in groups:
        bounds.append(bounds[-1] + len(group))

    # Prefix counts are at timestamp-group boundaries, so the search remains
    # linear in the number of groups rather than quadratic in the event rows.
    sources = ("first_party", "movielens")
    prefix = {source: [0] * (group_count + 1) for source in sources}
    for index, group in enumerate(groups, start=1):
        for source in sources:
            prefix[source][index] = prefix[source][index - 1] + sum(
                event.source == source for event in group
            )
    totals = {source: prefix[source][group_count] for source in sources}
    required = {
        "validation": {
            "first_party": int(math.ceil(validation_fraction * totals["first_party"])),
            "movielens": int(math.ceil(0.10 * totals["movielens"])),
        },
        "test": {
            "first_party": int(math.ceil(test_fraction * totals["first_party"])),
            "movielens": int(math.ceil(0.10 * totals["movielens"])),
        },
    }

    def meets(window_start: int, window_end: int, window: str) -> bool:
        return all(
            prefix[source][window_end] - prefix[source][window_start] >= required[window][source]
            for source in sources
        )

    # earliest_end[start] is the first validation group end that satisfies both
    # source minima for a validation window beginning at start.  It is monotone.
    earliest_end = [group_count] * (group_count + 1)
    end = 1
    for start in range(1, group_count - 1):
        end = max(end, start + 1)
        while end < group_count and not meets(start, end, "validation"):
            end += 1
        earliest_end[start] = end

    # A test window [end, group_count) loses events as end increases.  Reserve
    # at least one complete timestamp group for a non-empty test window.
    from bisect import bisect_right

    test_limit = group_count - 1
    for source in sources:
        allowed_prefix = totals[source] - required["test"][source]
        test_limit = min(
            test_limit,
            bisect_right(prefix[source], allowed_prefix, 0, group_count) - 1,
        )

    # Maximising the training prefix is deterministic and avoids making the
    # validation window unnecessarily large when several cuts are valid.
    for start in range(group_count - 2, 0, -1):
        end = earliest_end[start]
        if end <= start or end > test_limit or end >= group_count:
            continue
        if not meets(start, end, "validation") or not meets(end, group_count, "test"):
            continue
        train = list(ordered[:bounds[start]])
        validation = list(ordered[bounds[start]:bounds[end]])
        test = list(ordered[bounds[end]:])
        return TemporalSplit(train, validation, test, validation[0].ts_utc, test[0].ts_utc)

    raise ValueError(
        "cannot satisfy global temporal split source minima "
        f"(first_party={totals['first_party']}, movielens={totals['movielens']}; "
        f"distinct_timestamps={group_count})"
    )


def anti_leakage_temporal_split(
    events: Sequence[Event], *, random_state: int = 42
) -> TemporalSplit:
    """Convert events to the new 70/15/15 anti-leakage partition.

    This is an adapter for offline validation experiments; it does not run the
    legacy final-test evaluation.  The original ``temporal_split`` function is
    retained unchanged for compatibility with existing source-minimum tests.
    """
    from apps.api.ml.graph_data import Interaction
    from apps.api.ml.split import three_way_split

    interactions = [
        Interaction(
            event.user_id,
            event.title_id,
            event.weight,
            timestamp=event.ts_utc,
            source=event.source,
            created_at_utc=event.ts_utc,
        )
        for event in events
    ]
    split = three_way_split(interactions, random_state=random_state)

    def convert(rows) -> list[Event]:
        return [
            Event(
                row.user_id,
                row.item_id,
                row.weight,
                row.created_at_utc or datetime.fromtimestamp(
                    row.timestamp, tz=timezone.utc
                ).isoformat(),
                row.source,
            )
            for row in rows
        ]

    train = convert(split.train_base)
    validation = convert(split.val_ranker)
    test = convert(split.test_final)
    return TemporalSplit(
        train,
        validation,
        test,
        validation[0].ts_utc if validation else "",
        test[0].ts_utc if test else "",
    )


# Explicit aliases for callers that prefer the fraction in the function name.
split_70_15_15 = anti_leakage_temporal_split
temporal_split_70_15_15 = anti_leakage_temporal_split


def _discount(rank: int) -> float:
    return 1.0 / math.log2(rank + 2)  # rank is zero-based


def ranking_metrics(
    recommendations: Mapping[str, Sequence[str]],
    relevant: Mapping[str, set[str]],
    *,
    catalogue: Iterable[str] | None = None,
    popularity_order: Sequence[str] = (),
) -> dict[str, float]:
    """Recall/NDCG at 10 and 20 plus test-title catalogue coverage."""
    users = [user for user, items in relevant.items() if items]
    if not users:
        return {key: 0.0 for key in ("recall@10", "ndcg@10", "recall@20", "ndcg@20", "coverage", "mean_popularity_rank")}
    totals = defaultdict(float)
    recommended_titles: set[str] = set()
    popularity_positions = {title: index for index, title in enumerate(popularity_order)}
    popularity_ranks: list[float] = []
    for user in users:
        truth = set(relevant[user])
        ranked = list(dict.fromkeys(recommendations.get(user, [])))
        # Coverage is the share of test titles surfaced in the first UI batch,
        # not the share that happens to occur somewhere in a full ranking.
        recommended_titles.update(ranked[:10])
        for k in (10, 20):
            top = ranked[:k]
            hits = [index for index, title in enumerate(top) if title in truth]
            totals[f"recall@{k}"] += len(hits) / len(truth)
            ideal = sum(_discount(index) for index in range(min(len(truth), k)))
            totals[f"ndcg@{k}"] += sum(_discount(index) for index in hits) / ideal if ideal else 0.0
        if ranked:
            # Novelty proxy: mean popularity position of the recommended list;
            # unseen titles receive the catalogue length as a explicit penalty.
            fallback = len(popularity_positions)
            popularity_ranks.extend(popularity_positions.get(title, fallback) for title in ranked[:10])
    test_titles = set().union(*(set(items) for items in relevant.values()))
    totals["coverage"] = len(recommended_titles & test_titles) / len(test_titles) if test_titles else 0.0
    totals["mean_popularity_rank"] = sum(popularity_ranks) / len(popularity_ranks) if popularity_ranks else 0.0
    return {
        "recall@10": totals["recall@10"] / len(users),
        "ndcg@10": totals["ndcg@10"] / len(users),
        "recall@20": totals["recall@20"] / len(users),
        "ndcg@20": totals["ndcg@20"] / len(users),
        "coverage": totals["coverage"],
        "mean_popularity_rank": (
            sum(popularity_ranks) / len(popularity_ranks) if popularity_ranks else 0.0
        ),
    }


def per_user_recall_ndcg(
    recommendations: Mapping[str, Sequence[str]], relevant: Mapping[str, set[str]], k: int = 10,
) -> dict[str, dict[str, float]]:
    """Per-user values used for paired bootstrap, separated by model."""
    result: dict[str, dict[str, float]] = {}
    for user, truth in relevant.items():
        if not truth:
            continue
        ranked = list(dict.fromkeys(recommendations.get(user, [])))[:k]
        hits = [index for index, title in enumerate(ranked) if title in truth]
        ideal = sum(_discount(index) for index in range(min(len(truth), k)))
        result[user] = {
            "recall": len(hits) / len(truth),
            "ndcg": sum(_discount(index) for index in hits) / ideal if ideal else 0.0,
        }
    return result


def paired_bootstrap(
    values: Mapping[str, Mapping[str, Mapping[str, float]]],
    *,
    metric: str = "ndcg",
    repetitions: int = 1000,
    seeds: Sequence[int] = (20261019, 20261020, 20261021),
    values_by_seed: Mapping[int, Mapping[str, Mapping[str, Mapping[str, float]]]] | None = None,
) -> dict:
    """Paired percentile CIs with identical user resamples for every model.

    ``values[model][user][metric]`` is the input shape.  The returned pair
    differences are ``left - right``; a CI excluding zero is the only reported
    significance signal.
    """
    if repetitions <= 0 or not seeds:
        raise ValueError("bootstrap needs repetitions and seeds")
    import numpy as np

    models = list(values)
    users = (
        sorted(set.intersection(*(set(values[model]) for model in models)))
        if models else []
    )
    pair_names = [
        (left_index, left, right)
        for left_index, left in enumerate(models)
        for right in models[left_index + 1:]
    ]
    output: dict[str, dict] = {
        "repetitions": repetitions, "seeds": list(seeds), "users": len(users),
        "users_by_seed": {}, "unavailable_seeds": [], "pairs": {},
    }
    for _left_index, left, right in pair_names:
        output["pairs"][f"{left} - {right}"] = {
            "metric": metric, "seed_results": [],
        }

    if not models:
        return output

    for seed in seeds:
        current_values = (
            values_by_seed.get(seed, values) if values_by_seed is not None else values
        )
        # A missing model/user/metric is not a zero observation.  Skip this
        # seed for the paired analysis and leave its threshold verdict unknown.
        if any(not current_values.get(model) for model in models):
            output["unavailable_seeds"].append(seed)
            continue
        current_users = sorted(set.intersection(*(set(current_values[model]) for model in models)))
        if any(
            metric not in current_values[model].get(user, {})
            for model in models for user in current_users
        ):
            output["unavailable_seeds"].append(seed)
            continue
        output["users_by_seed"][str(seed)] = len(current_users)
        if not current_users:
            output["unavailable_seeds"].append(seed)
            continue
        matrices = {
            model: np.asarray([
                current_values[model][user][metric] for user in current_users
            ], dtype=np.float64)
            for model in models
        }
        differences = {
            (left, right): np.zeros(repetitions, dtype=np.float64)
            for _index, left, right in pair_names
        }
        rng = np.random.default_rng(seed)
        for repetition in range(repetitions):
            # Draw once per repetition and reuse this exact index vector for
            # every model pair in this seed.
            sampled = rng.integers(0, len(current_users), size=len(current_users))
            for _index, left, right in pair_names:
                differences[(left, right)][repetition] = (
                    matrices[left][sampled].mean() - matrices[right][sampled].mean()
                )
        for _index, left, right in pair_names:
            values_for_pair = differences[(left, right)]
            low, high = np.percentile(values_for_pair, [2.5, 97.5])
            output["pairs"][f"{left} - {right}"]["seed_results"].append({
                "seed": seed,
                "mean_difference": float(values_for_pair.mean()),
                "ci95": [float(low), float(high)],
            })

    for pair in output["pairs"].values():
        rows = pair["seed_results"]
        directions = [
            1 if row["ci95"][0] > 0 else -1 if row["ci95"][1] < 0 else 0
            for row in rows
        ]
        # A model effect requires every requested seed, a complete cohort, and
        # the same direction in every seed.  Missing seeds never become a pass.
        pair["complete_seeds"] = len(rows)
        pair["different"] = bool(
            len(rows) == len(seeds) and directions
            and all(direction != 0 for direction in directions)
            and len(set(directions)) == 1
        )
        pair["different_any_seed"] = any(direction != 0 for direction in directions)
    return output


def _item_features(record: dict) -> list[str]:
    from build_models import item_features

    return item_features(record)


def _registry_for_catalogue(catalogue: list[dict]) -> dict:
    from build_models import build_index

    order, index = build_index(catalogue)
    return {"catalogue": order, "stage1": {"item_features": index, "user_features": {}}}


def _graph_edges(events: Sequence[Event], catalogue: list[dict]) -> list[tuple[str, str, str, float]]:
    registry = _registry_for_catalogue(catalogue)
    from train_stage2 import graph_edges

    interactions = [(event.user_id, event.title_id, event.weight) for event in events]
    return graph_edges(registry, interactions, catalogue)


class PopularityModel:
    name = "popularity"

    def __init__(self, events: Sequence[Event], catalogue: list[dict]) -> None:
        self.catalogue = [record["id"] for record in catalogue]
        counts = Counter(event.title_id for event in events if event.weight > 0)
        self.order = sorted(self.catalogue, key=lambda title: (-counts[title], title))
        self.counts = counts

    def rank(self, user_id: str, candidates: Sequence[str], history: set[str]) -> list[str]:
        return [title for title in self.order if title in set(candidates) and title not in history]


class LightFMModel:
    name = "lightfm"

    def __init__(self, events: Sequence[Event], catalogue: list[dict], *, content_only: bool = False,
                 seed: int = 20261019, epochs: int = 30, dimensions: int = 64,
                 learning_rate: float = 0.05) -> None:
        try:
            import numpy as np
            from lightfm import LightFM
            from lightfm.data import Dataset
        except ImportError as exc:
            raise RuntimeError(f"LightFM unavailable: {exc}") from exc
        self.catalogue = [record["id"] for record in catalogue]
        self.position = {title: index for index, title in enumerate(self.catalogue)}
        if not events:
            raise ValueError("LightFM requires at least one training interaction")
        from scripts.build_models import build_index
        from scripts.train_stage1 import fit_lightfm

        users = sorted({event.user_id for event in events})
        user_features = ["user:content"] if content_only else ["user:content"]
        # Use the same frequency-pruned registry projection as production;
        # calling item_features(record) directly would create rare columns that
        # the registered serving matrix does not contain.
        order, feature_index = build_index(list(catalogue))
        if order != self.catalogue:
            raise ValueError("evaluation catalogue order differs from the registry projection")
        item_feature_lists = [[] for _ in self.catalogue]
        for feature, positions in feature_index.items():
            for index in positions:
                if 0 <= index < len(item_feature_lists):
                    item_feature_lists[index].append(feature)
        item_vocabulary = sorted(feature_index)
        dataset = Dataset(user_identity_features=not content_only, item_identity_features=not content_only)
        dataset.fit(users=users, items=list(range(len(self.catalogue))),
                    user_features=user_features, item_features=item_vocabulary)
        interactions = [(event.user_id, self.position[event.title_id], event.weight)
                        for event in events if event.title_id in self.position]
        matrix, weights = dataset.build_interactions(interactions)
        user_matrix = dataset.build_user_features(
            [(user, ["user:content"]) for user in users], normalize=False
        )
        item_matrix = dataset.build_item_features(
            [(index, features) for index, features in enumerate(item_feature_lists)], normalize=False
        )
        self.model = LightFM(loss="logistic", no_components=dimensions, learning_rate=learning_rate,
                             user_alpha=1e-6, item_alpha=1e-6, random_state=seed)
        # LightFM logistic consumes +/-1 labels and positive sample weights;
        # reuse Stage 1's conversion instead of fitting signed weights as labels.
        fit_lightfm(self.model, matrix, user_features=user_matrix, item_features=item_matrix,
                    sample_weight=weights, epochs=epochs, num_threads=1)
        self.users = set(users)
        self._user_index = {user: index for index, user in enumerate(users)}
        self.user_matrix = user_matrix
        self.item_matrix = item_matrix
        self.content_only = content_only
        self._item_biases, self._item_vectors = self.model.get_item_representations(
            features=self.item_matrix
        )

    def scores(self, user_id: str) -> dict[str, float]:
        import numpy as np

        row = self._user_index.get(user_id)
        if row is None:
            raise KeyError(user_id)
        user_biases, user_vectors = self.model.get_user_representations(
            features=self.user_matrix[[row]]
        )
        values = self._item_vectors @ user_vectors[0] + self._item_biases + user_biases[0]
        return {title: float(values[index]) for index, title in enumerate(self.catalogue)}

    def rank(self, user_id: str, candidates: Sequence[str], history: set[str]) -> list[str]:
        scores = self.scores(user_id)
        return sorted((title for title in candidates if title not in history),
                      key=lambda title: (-scores[title], title))


class GraphModel:
    name = "lightgcn"

    def __init__(self, events: Sequence[Event], catalogue: list[dict], *, seed: int = 20261019,
                 epochs: int = 40, dimensions: int = 64, layers: int = 2) -> None:
        from apps.api.ml.stage2.lightgcn import LightGCN, build_graph

        self.catalogue = [record["id"] for record in catalogue]
        users = sorted({event.user_id for event in events if event.weight > 0})
        if not users:
            raise ValueError("LightGCN requires at least one positive interaction")
        graph = build_graph(users, self.catalogue, _graph_edges(events, catalogue))
        self.model = LightGCN(graph, dimensions=dimensions, layers=layers, learning_rate=1e-3,
                              batch_size=4096, epochs=epochs, l2=1e-4, seed=seed).fit()

    def rank(self, user_id: str, candidates: Sequence[str], history: set[str]) -> list[str]:
        values = self.model.affinity(user_id, list(candidates), history=history)
        return [title for title, _value in sorted(zip(candidates, values), key=lambda pair: (-pair[1], pair[0]))
                if title not in history]


class CascadeModel:
    """Stage-1 Top-200 followed by a validation-fitted five-parameter head."""

    name = "cascade"

    def __init__(self, stage1: LightFMModel, graph: GraphModel, validation: Sequence[Event],
                 catalogue: list[dict], *, seed: int = 20261019,
                 history_events: Sequence[Event] | None = None,
                 available_titles: set[str] | None = None,
                 head_history_events: Sequence[Event] | None = None,
                 rank_available_titles: set[str] | None = None) -> None:
        from apps.api.ml.mood_features import average_moods, title_moods
        from apps.api.ml.stage2_rerank import MonotoneLogisticHead, _min_max, jaccard, mood_alignment

        self.stage1 = stage1
        self.graph = graph
        self.catalogue = [record["id"] for record in catalogue]
        self.position = {title: index for index, title in enumerate(self.catalogue)}
        self.records = {record["id"]: record for record in catalogue}
        self.available_titles = available_titles
        self.rank_available_titles = (
            available_titles if rank_available_titles is None else rank_available_titles
        )
        self._jaccard = jaccard
        self._mood_alignment = mood_alignment
        self._title_moods = title_moods

        def taste_for(events: Sequence[Event]):
            grouped: dict[str, list[Event]] = defaultdict(list)
            for event in events:
                if event.weight > 0:
                    grouped[event.user_id].append(event)
            taste: dict[str, tuple[set[str], dict[str, int]]] = {}
            for user_id, positive in grouped.items():
                genres: set[str] = set()
                positive_titles = list(dict.fromkeys(
                    event.title_id for event in positive
                ))
                for title_id in positive_titles:
                    record = self.records.get(title_id, {})
                    genres.update(
                        genre.get("key") for genre in record.get("genres") or []
                        if genre.get("key")
                    )
                taste[user_id] = (
                    genres,
                    average_moods(
                        title_moods(self.records.get(title_id, {}).get("moods"))
                        for title_id in positive_titles
                    ),
                )
            return taste

        # The head is fitted using only information available before the
        # validation window.  The test-time taste may additionally include
        # validation positives, but those must not leak into head fitting.
        if head_history_events is None:
            if validation:
                head_history_events = [
                    event for event in (history_events or [])
                    if event.ts_utc < validation[0].ts_utc
                ]
            else:
                head_history_events = list(history_events or [])
        self.taste = taste_for(history_events or validation)
        self.head_taste = taste_for(head_history_events)
        rows: list[list[float]] = []
        labels: list[int] = []
        rng = __import__("numpy").random.default_rng(seed)
        by_user: dict[str, list[Event]] = defaultdict(list)
        for event in validation:
            by_user[event.user_id].append(event)
        prior_by_user: dict[str, list[Event]] = defaultdict(list)
        for event in head_history_events:
            prior_by_user[event.user_id].append(event)
        for user_id, events in by_user.items():
            prior_events = prior_by_user.get(user_id, [])
            prior_seen = {event.title_id for event in prior_events}
            validation_seen = {event.title_id for event in events}
            positives = list(dict.fromkeys(
                event.title_id for event in events
                if event.weight > 0 and event.title_id not in prior_seen
                and (self.available_titles is None or event.title_id in self.available_titles)
            ))
            if not positives or user_id not in stage1.users:
                continue
            scores = stage1.scores(user_id)
            positive_history = {
                event.title_id for event in prior_events if event.weight > 0
            }
            # Validation targets are not negative examples, and titles seen in
            # the training window are not eligible negatives either.
            excluded = prior_seen | validation_seen
            pool = sorted((title for title in self.catalogue
                           if title not in excluded
                           and (self.available_titles is None or title in self.available_titles)),
                          key=lambda title: (-scores[title], title))[:200]
            if not pool:
                continue
            negatives = list(rng.choice(pool, size=min(20, len(pool)), replace=False))
            normalisation_titles = list(dict.fromkeys(pool + positives))
            affinity = self.graph.model.affinity(
                user_id, normalisation_titles, history=positive_history
            )
            stage1_values = [scores[title] for title in normalisation_titles]
            norm_affinity = _min_max(affinity.tolist())
            norm_stage1 = _min_max(stage1_values)
            affinity_by_title = dict(zip(normalisation_titles, norm_affinity))
            stage1_by_title = dict(zip(normalisation_titles, norm_stage1))
            user_genres, user_moods = self.head_taste.get(user_id, (set(), {}))
            titles = positives + negatives
            for title in titles:
                record = self.records[title]
                genres = {genre.get("key") for genre in record.get("genres") or [] if genre.get("key")}
                title_mood_values = self._title_moods(record.get("moods"))
                rows.append([
                    affinity_by_title[title], stage1_by_title[title],
                    self._jaccard(user_genres, genres),
                    self._mood_alignment(user_moods, title_mood_values),
                ])
                labels.append(1 if title in positives else 0)
        if not rows or len(set(labels)) < 2:
            raise RuntimeError("cascade head needs both classes in validation")
        self.head = MonotoneLogisticHead().fit(rows, labels)

    def rank(self, user_id: str, candidates: Sequence[str], history: set[str]) -> list[str]:
        import numpy as np
        from apps.api.ml.stage2_rerank import _min_max

        if user_id not in self.stage1.users:
            return self.graph.rank(user_id, candidates, history)
        scores = self.stage1.scores(user_id)
        pool = sorted((title for title in candidates
                       if title not in history
                       and (self.rank_available_titles is None
                            or title in self.rank_available_titles)),
                      key=lambda title: (-scores[title], title))[:200]
        if not pool:
            return []
        affinity = self.graph.model.affinity(user_id, pool, history=history)
        norm_affinity = _min_max(affinity.tolist())
        norm_stage1 = _min_max([scores[title] for title in pool])
        user_genres, user_moods = self.taste.get(user_id, (set(), {}))
        features = []
        for index, title in enumerate(pool):
            record = self.records[title]
            genres = {genre.get("key") for genre in record.get("genres") or [] if genre.get("key")}
            title_mood_values = self._title_moods(record.get("moods"))
            features.append([
                norm_affinity[index], norm_stage1[index],
                self._jaccard(user_genres, genres),
                self._mood_alignment(user_moods, title_mood_values),
            ])
        probabilities = self.head.predict_proba(features)[:, 1]
        return [title for title, _p in sorted(zip(pool, probabilities), key=lambda pair: (-pair[1], pair[0]))]


BASE_MODEL_NAMES = ("popularity", "content_lightfm", "lightfm", "lightgcn")


def _build_model(name: str, events: Sequence[Event], catalogue: list[dict], *,
                 seed: int, lightfm_epochs: int, graph_epochs: int,
                 lightfm_dimensions: int = 64, lightfm_learning_rate: float = 0.05,
                 graph_dimensions: int = 64, graph_layers: int = 2):
    """Construct one of the four non-cascade configurations."""
    if name == "popularity":
        return PopularityModel(events, catalogue)
    if name == "content_lightfm":
        model = LightFMModel(events, catalogue, content_only=True, seed=seed,
                             epochs=lightfm_epochs, dimensions=lightfm_dimensions,
                             learning_rate=lightfm_learning_rate)
        model.name = name
        return model
    if name == "lightfm":
        return LightFMModel(events, catalogue, seed=seed, epochs=lightfm_epochs,
                            dimensions=lightfm_dimensions,
                            learning_rate=lightfm_learning_rate)
    if name == "lightgcn":
        return GraphModel(events, catalogue, seed=seed, epochs=graph_epochs,
                          dimensions=graph_dimensions, layers=graph_layers)
    raise ValueError(f"unknown evaluation model: {name}")


def _history(events: Sequence[Event]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for event in events:
        if event.weight > 0:
            result[event.user_id].add(event.title_id)
    return result


def _relevant(events: Sequence[Event]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for event in events:
        if event.weight > 0:
            result[event.user_id].add(event.title_id)
    return result


def _catalogue_ids(catalogue: list[dict], events: Sequence[Event]) -> list[str]:
    ids = [str(record["id"]) for record in catalogue]
    known = set(ids)
    unknown = sorted({event.title_id for event in events if event.title_id not in known})
    if unknown:
        # Never turn a raw MovieLens/IMDb/TMDB identifier into a new catalogue
        # item merely because it occurs in an interaction export.
        raise ValueError(
            "interaction title ids are not in the verified catalogue "
            f"(first: {unknown[:5]})"
        )
    return ids


def _first_seen(events: Sequence[Event]) -> dict[str, str]:
    result: dict[str, str] = {}
    for event in sorted(events, key=lambda item: item.ts_utc):
        result.setdefault(event.title_id, event.ts_utc)
    return result


def _grid_validation_context(split: TemporalSplit, catalogue: list[dict]):
    """Build the leakage-free validation cohort shared by both grids."""
    catalogue_ids = [str(record["id"]) for record in catalogue]
    all_events = split.train + split.validation + split.test
    first_seen = _first_seen(all_events)
    validation_titles = {
        title for title in catalogue_ids if first_seen.get(title, "") < split.t1
    }
    validation_events = [
        event for event in split.validation if event.title_id in validation_titles
    ]
    all_seen: dict[str, set[str]] = defaultdict(set)
    for event in split.train:
        all_seen[event.user_id].add(event.title_id)
    training_users = {event.user_id for event in split.train}
    relevant = _relevant([
        event for event in validation_events
        if event.title_id not in all_seen[event.user_id]
    ])
    relevant = {user: items for user, items in relevant.items() if user in training_users}
    candidates = {
        user: [
            title for title in validation_titles
            if title not in all_seen[user]
        ]
        for user in sorted(relevant)
    }
    return catalogue_ids, relevant, candidates, _history(split.train)


def _run_grid(model_name: str, configurations: Sequence[dict], split: TemporalSplit,
              catalogue: list[dict], seeds: Sequence[int], lightfm_epochs: int,
              graph_epochs: int) -> dict:
    """Run one validation-only grid and select by mean NDCG@10."""
    catalogue_ids, relevant, candidates, history = _grid_validation_context(split, catalogue)
    rows: list[dict] = []
    for configuration in configurations:
        seed_metrics: list[dict] = []
        errors: list[str] = []
        for seed in seeds:
            try:
                kwargs = {
                    "seed": seed,
                    "lightfm_epochs": lightfm_epochs,
                    "graph_epochs": graph_epochs,
                }
                if model_name == "lightfm":
                    kwargs.update({
                        "lightfm_dimensions": configuration["dimensions"],
                        "lightfm_learning_rate": configuration["learning_rate"],
                    })
                else:
                    kwargs.update({
                        "graph_dimensions": configuration["dimensions"],
                        "graph_layers": configuration["layers"],
                    })
                model = _build_model(model_name, split.train, catalogue, **kwargs)
                recommendations = {
                    user: model.rank(user, titles, history.get(user, set()))
                    for user, titles in candidates.items()
                }
                metrics = ranking_metrics(
                    recommendations, relevant, catalogue=catalogue_ids,
                )
                seed_metrics.append({
                    "seed": seed, "ndcg@10": metrics["ndcg@10"],
                    "recall@10": metrics["recall@10"],
                })
            except (ImportError, RuntimeError, KeyError, ValueError) as exc:
                errors.append(f"seed {seed}: {exc}")
        complete = len(seed_metrics) == len(seeds)
        row = {
            **configuration,
            "status": "ok" if complete else "unavailable",
            "seed_metrics": seed_metrics,
            "mean_ndcg@10": (
                sum(item["ndcg@10"] for item in seed_metrics) / len(seed_metrics)
                if complete and seed_metrics else None
            ),
            "errors": errors,
        }
        rows.append(row)
    complete_rows = [row for row in rows if row["status"] == "ok"]
    selected = max(complete_rows, key=lambda row: row["mean_ndcg@10"]) if complete_rows else None
    return {
        "metric": "validation_ndcg@10",
        "seeds": list(seeds),
        "status": "ok" if len(complete_rows) == len(rows) else "partial" if complete_rows else "unavailable",
        "configurations": rows,
        "selected": selected,
        "validation_users": len(relevant),
    }


def run_validation_grid(split: TemporalSplit, catalogue: list[dict], seeds: Sequence[int],
                        *, lightfm_epochs: int, graph_epochs: int) -> dict:
    """Run the approved LightFM 3×3 grid and LightGCN K×d ablation."""
    lightfm_configurations = [
        {"dimensions": dimensions, "learning_rate": learning_rate}
        for dimensions in (32, 64, 128)
        for learning_rate in (0.01, 0.05, 0.1)
    ]
    graph_configurations = [
        {"dimensions": dimensions, "layers": layers}
        for layers in (1, 2, 3)
        for dimensions in (32, 64, 128)
    ]
    return {
        "lightfm": _run_grid(
            "lightfm", lightfm_configurations, split, catalogue, seeds,
            lightfm_epochs, graph_epochs,
        ),
        "lightgcn": _run_grid(
            "lightgcn", graph_configurations, split, catalogue, seeds,
            lightfm_epochs, graph_epochs,
        ),
    }


def _oriented_seed_rows(bootstrap: Mapping, left: str, right: str) -> list[dict]:
    """Return ``left - right`` rows regardless of pair insertion order."""
    pair = bootstrap.get("pairs", {}).get(f"{left} - {right}")
    sign = 1
    if pair is None:
        pair = bootstrap.get("pairs", {}).get(f"{right} - {left}")
        sign = -1
    if pair is None:
        return []
    rows = []
    for row in pair.get("seed_results", []):
        low, high = row["ci95"]
        rows.append({
            "seed": row["seed"],
            "mean_difference": sign * row["mean_difference"],
            "ci95": [sign * low, sign * high] if sign == 1 else [-high, -low],
        })
    return rows


def _threshold_verdicts(
    seed_results: Mapping[int, Mapping[str, dict]],
    bootstrap_ndcg: Mapping,
    bootstrap_recall: Mapping,
) -> dict:
    """Evaluate C-487 thresholds without hiding unavailable configurations."""
    def mean_metric(name: str, key: str):
        values = []
        for seed_result in seed_results.values():
            result = seed_result.get(name, {})
            if result.get("status") == "ok" and key in result:
                values.append(result[key])
        return sum(values) / len(values) if len(values) == len(seed_results) and values else None

    def complete_rows(rows: list[dict], bootstrap: Mapping) -> bool:
        expected = len(bootstrap.get("seeds", []))
        return expected > 0 and len(rows) == expected

    def positive_rows(rows: list[dict], bootstrap: Mapping):
        if not complete_rows(rows, bootstrap):
            return None
        return all(row["ci95"][0] > 0 for row in rows)

    def not_negative_rows(rows: list[dict], bootstrap: Mapping):
        if not complete_rows(rows, bootstrap):
            return None
        # A CI wholly below zero is evidence that the single stage is better;
        # an interval containing zero is explicitly not a failure.
        return all(row["ci95"][1] >= 0 for row in rows)

    recall_popularity = positive_rows(
        _oriented_seed_rows(bootstrap_recall, "cascade", "popularity"), bootstrap_recall
    )
    ndcg_popularity = positive_rows(
        _oriented_seed_rows(bootstrap_ndcg, "cascade", "popularity"), bootstrap_ndcg
    )
    single_stage = {
        stage: not_negative_rows(
            _oriented_seed_rows(bootstrap_ndcg, "cascade", stage), bootstrap_ndcg
        )
        for stage in ("lightfm", "lightgcn")
    }
    coverage = {
        name: mean_metric(name, "coverage") for name in MODEL_NAMES
    }
    coverage_verdict = {
        name: (value >= 0.40 if value is not None else None)
        for name, value in coverage.items()
    }
    return {
        "cascade_beats_popularity": {
            "recall@10": recall_popularity, "ndcg@10": ndcg_popularity,
        },
        "cascade_not_worse_than_single_stage": single_stage,
        "coverage_at_least_40_percent": coverage_verdict,
        "mean_coverage": coverage,
    }


def _cold_start_check(
    events: Sequence[Event], prior_events: Sequence[Event],
    catalogue_ids: Sequence[str], test_titles: set[str], models: Mapping,
    cascade_model,
) -> dict:
    counts = Counter(event.user_id for event in events)
    cold_users = sorted(user for user, count in counts.items() if count <= 3)
    if not cold_users:
        return {"status": "not_run", "reason": "no users with at most three events", "users": 0}
    if cascade_model is None or "popularity" not in models:
        return {"status": "not_run", "reason": "cascade or popularity unavailable", "users": len(cold_users)}
    prior_by_user: dict[str, list[Event]] = defaultdict(list)
    for event in prior_events:
        prior_by_user[event.user_id].append(event)
    different = 0
    for user in cold_users:
        prior = prior_by_user.get(user, [])
        seen = {event.title_id for event in prior}
        positive = {event.title_id for event in prior if event.weight > 0}
        candidates = [
            title for title in catalogue_ids
            if title in test_titles and title not in seen
        ]
        popularity = models["popularity"].rank(user, candidates, positive)
        cascade = cascade_model.rank(user, candidates, positive)
        different += int(cascade[:10] != popularity[:10])
    fraction = different / len(cold_users)
    return {
        "status": "ok", "users": len(cold_users),
        "different_from_popularity": different, "fraction": fraction,
        "threshold": 0.5, "passed": fraction >= 0.5,
    }


def write_report(path: Path, split: TemporalSplit, results: Mapping[str, dict], bootstrap: dict,
                 *, environment_hash: str = "", seed_results: Mapping[int, dict] | None = None,
                 thresholds: Mapping | None = None, cold_start: Mapping | None = None,
                 grid: Mapping | None = None, bootstrap_recall: Mapping | None = None) -> None:
    split_sources = {
        name: Counter(event.source for event in window)
        for name, window in (("train", split.train), ("validation", split.validation),
                             ("test", split.test))
    }
    lines = [
        "# Offline evaluation", "",
        "Generated by `scripts/evaluate.py`. Numbers below come only from the supplied interaction snapshot.", "",
        "## Split", "", f"- Train events: {len(split.train)}", f"- Validation events: {len(split.validation)}",
        f"- Test events: {len(split.test)}", f"- T1: `{split.t1}`", f"- T2: `{split.t2}`",
        f"- Source minima: validation/test first-party >= ceil(20%), MovieLens >= ceil(10%); "
        f"train FP={split_sources['train']['first_party']}, ML={split_sources['train']['movielens']}; "
        f"validation FP={split_sources['validation']['first_party']}, ML={split_sources['validation']['movielens']}; "
        f"test FP={split_sources['test']['first_party']}, ML={split_sources['test']['movielens']}", "",
        "## Metrics", "", "| Configuration | Recall@10 | NDCG@10 | Recall@20 | NDCG@20 | Coverage | Status |",
        "|---|---:|---:|---:|---:|---:|---|",
    ]
    for name in MODEL_NAMES:
        result = results.get(name, {"status": "not_run"})
        if result.get("status") == "ok":
            lines.append(f"| {name} | {result['recall@10']:.6f} | {result['ndcg@10']:.6f} | "
                         f"{result['recall@20']:.6f} | {result['ndcg@20']:.6f} | {result['coverage']:.6f} | ok |")
        else:
            lines.append(f"| {name} | — | — | — | — | — | {result.get('status', 'not_run')} |")
    lines += ["", "## Paired bootstrap", "",
              f"{bootstrap.get('repetitions', 0)} resamples per seed; identical user indices for every model pair.", "",
              "```json", json.dumps(bootstrap, ensure_ascii=False, indent=2), "```", "",
              "## Paired bootstrap — Recall@10", "",
              "```json", json.dumps(bootstrap_recall or {"status": "not_run"}, ensure_ascii=False, indent=2), "```", "",
              "## Acceptance thresholds", "",
              "Thresholds are evaluated from the supplied split; `null` means not run or unavailable.", "",
              "```json", json.dumps(thresholds or {"status": "not_run"}, ensure_ascii=False, indent=2), "```", "",
              "## Cold-start check", "",
              "```json", json.dumps(cold_start or {"status": "not_run"}, ensure_ascii=False, indent=2), "```", "",
              "## Validation grid / ablation", "",
              "```json", json.dumps(grid or {"status": "not_run"}, ensure_ascii=False, indent=2), "```", "",
              "## Seed metrics", "", "```json",
              json.dumps(seed_results or {}, ensure_ascii=False, indent=2), "```", "",
              "## Reproducibility", "", f"Environment hash: `{environment_hash or 'not supplied'}`", "",
              "No threshold is hidden: a missing model or a failed acceptance threshold is reported as such.", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--interactions", type=Path, required=True)
    parser.add_argument("--catalogue", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=ROOT / "docs/evaluation.md")
    parser.add_argument("--seeds", default="20261019,20261020,20261021")
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--graph-epochs", type=int, default=40)
    parser.add_argument("--lightfm-epochs", type=int, default=30)
    parser.add_argument("--grid", action="store_true",
                        help="run the LightFM 3x3 validation grid and LightGCN 3x3 ablation")
    args = parser.parse_args(argv)
    try:
        events = read_events(args.interactions)
        catalogue = json.loads(args.catalogue.read_text(encoding="utf-8"))
        if not isinstance(catalogue, list):
            raise ValueError("catalogue must be a JSON array")
        split = temporal_split(events)
        catalogue_ids = _catalogue_ids(catalogue, events)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    try:
        seeds = [int(value) for value in args.seeds.split(",") if value.strip()]
        if not seeds:
            raise ValueError("at least one seed is required")
        if len(set(seeds)) != len(seeds):
            raise ValueError("seeds must be unique")
        if args.bootstrap <= 0:
            raise ValueError("bootstrap repetitions must be positive")
    except ValueError as exc:
        parser.error(str(exc))
    first_seen = _first_seen(events)
    validation_titles = {title for title in catalogue_ids if first_seen.get(title, "") < split.t1}
    test_titles = {title for title in catalogue_ids if first_seen.get(title, "") < split.t2}
    validation_events = [event for event in split.validation if event.title_id in validation_titles]
    # At the test cut, both training and validation interactions are history.
    # ``seen`` is positive-only for graph/taste representations; ``all_seen``
    # also contains negative events and is used for leave-out exclusion.
    prior_test_events = split.train + split.validation
    seen = _history(prior_test_events)
    all_seen: dict[str, set[str]] = defaultdict(set)
    for event in prior_test_events:
        all_seen[event.user_id].add(event.title_id)
    training_users = {event.user_id for event in split.train}
    relevant_events = [
        event for event in split.test
        if event.title_id in test_titles
        and event.title_id not in all_seen[event.user_id]
    ]
    relevant = _relevant(relevant_events)
    # Users whose first event is after T1 are a cold-start cohort, not training
    # metric users.  In particular, a validation-only user is not allowed to
    # leak into the training-user metric.
    relevant = {user: items for user, items in relevant.items() if user in training_users}
    candidates_by_user = {
        user: [
            title for title in catalogue_ids
            if title in test_titles and title not in all_seen[user]
        ]
        for user in sorted(relevant)
    }
    results: dict[str, dict] = {}
    all_seed_results: dict[int, dict[str, dict]] = {}
    values_by_seed: dict[int, dict[str, dict[str, dict[str, float]]]] = {}
    cold_by_seed: dict[int, dict] = {}

    # Select hyperparameters on validation before either final training phase.
    # The selected values are then used for the train+validation retrain; the
    # grid is not a reporting-only side experiment.
    grid: dict = {
        "status": "not_run",
        "reason": "pass --grid to run the LightFM 3x3 grid and LightGCN 3x3 ablation",
    }
    model_options: dict = {}
    grid_errors: dict[str, str] = {}
    if args.grid:
        try:
            grid = run_validation_grid(
                split, catalogue, seeds,
                lightfm_epochs=args.lightfm_epochs, graph_epochs=args.graph_epochs,
            )
            lightfm_selected = grid.get("lightfm", {}).get("selected")
            if lightfm_selected:
                model_options.update({
                    "lightfm_dimensions": lightfm_selected["dimensions"],
                    "lightfm_learning_rate": lightfm_selected["learning_rate"],
                })
            else:
                grid_errors["lightfm"] = "no complete LightFM validation configuration"
            graph_selected = grid.get("lightgcn", {}).get("selected")
            if graph_selected:
                model_options.update({
                    "graph_dimensions": graph_selected["dimensions"],
                    "graph_layers": graph_selected["layers"],
                })
            else:
                grid_errors["lightgcn"] = "no complete LightGCN validation configuration"
        except (ImportError, RuntimeError, KeyError, ValueError) as exc:
            grid = {"status": "error", "reason": str(exc)}
            grid_errors = {
                "lightfm": f"validation grid failed: {exc}",
                "lightgcn": f"validation grid failed: {exc}",
            }

    for seed in seeds:
        seed_results: dict[str, dict] = {}
        seed_recommendations: dict[str, dict[str, list[str]]] = defaultdict(dict)

        # Phase 1: fit only on the training window.  The validation window is
        # used to fit the cascade head, never to fit its input representations.
        validation_models = {}
        validation_errors: dict[str, str] = dict(grid_errors)
        for name in BASE_MODEL_NAMES:
            try:
                validation_models[name] = _build_model(
                    name, split.train, catalogue, seed=seed,
                    lightfm_epochs=args.lightfm_epochs, graph_epochs=args.graph_epochs,
                    **model_options,
                )
            except (ImportError, RuntimeError, KeyError, ValueError) as exc:
                validation_errors[name] = str(exc)

        cascade_model = None
        cascade_error = None
        if "lightfm" not in validation_models or "lightgcn" not in validation_models:
            cascade_error = "cascade requires both single-stage models"
        else:
            try:
                cascade_model = CascadeModel(
                    validation_models["lightfm"], validation_models["lightgcn"],
                    validation_events, catalogue, seed=seed,
                    history_events=split.train + validation_events,
                    available_titles=validation_titles,
                    head_history_events=split.train,
                    rank_available_titles=test_titles,
                )
            except (ImportError, RuntimeError, KeyError, ValueError) as exc:
                cascade_error = str(exc)

        # Phase 2: retrain the base configurations on train+validation and
        # evaluate once on the untouched test window.  The already-fitted head
        # is retained; only its two input models are refreshed.
        models = {}
        model_errors = dict(validation_errors)
        for name in BASE_MODEL_NAMES:
            if name in model_errors:
                continue
            try:
                models[name] = _build_model(
                    name, prior_test_events, catalogue, seed=seed,
                    lightfm_epochs=args.lightfm_epochs, graph_epochs=args.graph_epochs,
                    **model_options,
                )
            except (ImportError, RuntimeError, KeyError, ValueError) as exc:
                model_errors[name] = str(exc)
        if cascade_model is not None:
            if "lightfm" not in models or "lightgcn" not in models:
                cascade_error = "cascade requires both retrained single-stage models"
            else:
                cascade_model.stage1 = models["lightfm"]
                cascade_model.graph = models["lightgcn"]

        for name in MODEL_NAMES:
            try:
                if name == "cascade":
                    if cascade_error or cascade_model is None:
                        raise RuntimeError(cascade_error or "cascade was not fitted")
                    model = cascade_model
                else:
                    if name in model_errors:
                        raise RuntimeError(model_errors[name])
                    model = models[name]
                for user, candidates in candidates_by_user.items():
                    seed_recommendations[name][user] = model.rank(
                        user, candidates, seen.get(user, set())
                    )
                popularity_order = getattr(models.get("popularity"), "order", ())
                metrics = ranking_metrics(
                    seed_recommendations[name], relevant, catalogue=catalogue_ids,
                    popularity_order=popularity_order,
                )
                seed_results[name] = {"status": "ok", **metrics}
            except (ImportError, RuntimeError, KeyError, ValueError) as exc:
                seed_results[name] = {"status": f"unavailable: {exc}"}
        cold_by_seed[seed] = _cold_start_check(
            events, prior_test_events, catalogue_ids, test_titles, models,
            cascade_model if cascade_error is None else None,
        )
        all_seed_results[seed] = seed_results
        if seed == seeds[0]:
            results = seed_results
        values_by_seed[seed] = {
            name: (
                per_user_recall_ndcg(seed_recommendations.get(name, {}), relevant)
                if seed_results[name].get("status") == "ok" else {}
            )
            for name in MODEL_NAMES
        }
    # Bootstrap only configurations that produced genuine per-user values in
    # every requested seed.  A failed seed remains visible in seed_results and
    # makes the affected threshold verdict unknown rather than zero.
    available = [
        name for name in MODEL_NAMES
        if all(values_by_seed[seed].get(name) for seed in seeds)
    ]
    first_values = {name: values_by_seed[seeds[0]][name] for name in available}
    seed_values: dict[int, dict] = {}
    for seed in seeds:
        seed_values[seed] = {
            name: values_by_seed[seed][name]
            for name in available if values_by_seed[seed].get(name)
        }
    bootstrap_ndcg = paired_bootstrap(
        first_values, repetitions=args.bootstrap, seeds=seeds, values_by_seed=seed_values,
        metric="ndcg",
    )
    bootstrap_recall = paired_bootstrap(
        first_values, repetitions=args.bootstrap, seeds=seeds, values_by_seed=seed_values,
        metric="recall",
    )
    thresholds = _threshold_verdicts(all_seed_results, bootstrap_ndcg, bootstrap_recall)
    cold_start = {
        "seeds": cold_by_seed,
        "passed": all(
            row.get("passed") is True for row in cold_by_seed.values()
        ) if cold_by_seed and all(row.get("status") == "ok" for row in cold_by_seed.values()) else None,
    }
    environment_hash = hashlib.sha256(
        (args.interactions.read_bytes() + args.catalogue.read_bytes())
    ).hexdigest()
    write_report(
        args.output, split, results, bootstrap_ndcg, environment_hash=environment_hash,
        seed_results=all_seed_results, thresholds=thresholds, cold_start=cold_start,
        grid=grid, bootstrap_recall=bootstrap_recall,
    )
    print(f"wrote {args.output}")
    for name in MODEL_NAMES:
        print(f"{name}: {results.get(name, {}).get('status', 'not_run')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
