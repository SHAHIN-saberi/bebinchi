"""Leakage-free 70/15/15 partitions for offline candidate training.

Two different inputs are supported deliberately:

* when every interaction has a valid timestamp, a global temporal split is
  used.  Timestamp groups are atomic, so no instant is cut in half;
* otherwise the split fails closed by default.  A deterministic per-user
  random split is available only as an explicit legacy fallback
  (``allow_random_fallback=True``); it is not the §16.13 evaluation protocol.

A pair ``(user_id, item_id)`` is also atomic.  Duplicate pairs are collapsed
by signed summation (clipped to [-3, 3]) before splitting.  Temporal pairs
use their latest event timestamp so all of their events stay on one side of
the boundary; random inputs use the same pair-level collapse.  This prevents
both weight loss and validation/test pair leakage.
"""

from __future__ import annotations

import hashlib
import math
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Iterator, Mapping, Sequence

from .graph_data import Interaction, coerce_interaction, coerce_interactions


TRAIN_FRACTION = 0.70
VAL_FRACTION = 0.15
TEST_FRACTION = 0.15


@dataclass
class AntiLeakageSplit:
    train_base: list[Interaction]
    val_ranker: list[Interaction]
    test_final: list[Interaction]
    mode: str = "temporal"
    random_state: int = 42
    duplicate_pairs_removed: int = 0
    cold_start_users: set[str] = field(default_factory=set)
    warm_users: set[str] = field(default_factory=set)
    user_positive_counts: dict[str, int] = field(default_factory=dict)
    empty_pairs_dropped: int = 0
    train_users: set[str] = field(default_factory=set)
    validation_users: set[str] = field(default_factory=set)
    test_users: set[str] = field(default_factory=set)
    validation_only_users: set[str] = field(default_factory=set)
    test_only_users: set[str] = field(default_factory=set)
    shown_rows_excluded: int = 0
    zero_weight_rows_excluded: int = 0

    @property
    def train(self) -> list[Interaction]:
        return self.train_base

    @property
    def validation(self) -> list[Interaction]:
        return self.val_ranker

    @property
    def test(self) -> list[Interaction]:
        return self.test_final

    @property
    def t1(self) -> float | None:
        return self.val_ranker[0].timestamp if self.val_ranker else None

    @property
    def t2(self) -> float | None:
        return self.test_final[0].timestamp if self.test_final else None

    @property
    def user_cohorts(self) -> dict[str, str]:
        return {
            **{user: "cold_start" for user in self.cold_start_users},
            **{user: "warm" for user in self.warm_users},
        }

    @property
    def validation_eligible_users(self) -> set[str]:
        """Validation users with at least one positive training pair.

        These are the only users for which a history-based ranking metric is
        defined without reading validation labels as user history.  Other
        validation users remain visible in cohort counts, not silently scored
        as if they had training history.
        """
        validation_users = self.validation_users or {
            row.user_id for row in self.val_ranker
        }
        counts = self.user_positive_counts or Counter(
            user for user, _item in {
                _pair(row) for row in self.train_base if row.weight > 0
            }
        )
        return {
            user for user in validation_users
            if counts.get(user, 0) > 0
        }

    def source_window_counts(self) -> dict[str, dict[str, int]]:
        """Return per-source row counts for train/validation/test auditing."""
        result = {
            window: {"train": 0, "validation": 0, "test": 0}
            for window in ("first_party", "movielens", "anime", "other")
        }
        for window_name, rows in (
            ("train", self.train_base),
            ("validation", self.val_ranker),
            ("test", self.test_final),
        ):
            for row in rows:
                source = _source_name(row.source)
                if source not in {"first_party", "movielens", "anime"}:
                    source = "other"
                result[source][window_name] += 1
        return result

    def __iter__(self) -> Iterator[list[Interaction]]:
        # Convenient for ``train, val, test = three_way_split(...)`` while the
        # named attributes remain the preferred API.
        yield self.train_base
        yield self.val_ranker
        yield self.test_final


# A shorter name is useful to callers and keeps the public API discoverable.
Split = AntiLeakageSplit


def _pair(interaction: Interaction) -> tuple[str, str]:
    return (interaction.user_id, interaction.item_id)


def _deduplicate(
    interactions: Sequence[Interaction], *, temporal: bool
) -> tuple[list[Interaction], int, int]:
    """Collapse each pair to one signed, clipped training observation.

    The approved training view sums event/rating weights and clips them to
    [-3, 3]; a zero sum is dropped rather than presented as a preference.
    In a temporal input the representative timestamp is the *latest* event for
    that pair.  Consequently every source event for the pair is assigned to
    the same window and no later event can leak into an earlier training
    window.  The original per-event collection remains available to callers.
    """
    grouped: dict[tuple[str, str], list[tuple[int, Interaction]]] = defaultdict(list)
    for index, interaction in enumerate(interactions):
        grouped[_pair(interaction)].append((index, interaction))
    result: list[Interaction] = []
    removed = 0
    empty = 0
    for entries in grouped.values():
        removed += len(entries) - 1
        weight = sum(row.weight for _index, row in entries)
        weight = max(-3.0, min(3.0, weight))
        if weight == 0:
            empty += 1
            continue
        # Temporal ordering is explicit; random mode retains the first source
        # row as metadata while still collapsing its weights.
        ordered = sorted(
            entries,
            key=lambda pair: (
                pair[1].timestamp if pair[1].timestamp is not None else float("inf"),
                pair[0],
            ),
        ) if temporal else entries
        representative = ordered[-1][1] if temporal else ordered[0][1]
        result.append(Interaction(
            user_id=representative.user_id,
            item_id=representative.item_id,
            weight=weight,
            timestamp=representative.timestamp,
            event_type=representative.event_type,
            rating=representative.rating,
            source=representative.source,
            created_at_utc=representative.created_at_utc,
        ))
    if temporal:
        result.sort(key=lambda item: (item.timestamp, item.user_id, item.item_id))
    return result, removed, empty


def preference_interactions(interactions: Iterable[Interaction | dict | Sequence]) -> list[Interaction]:
    """Return the non-exposure, non-neutral rows used to fit a model.

    ``SHOWN`` is exposure/context only.  A zero weight can also be a neutral
    current rating (or an explicitly supplied zero); neither is a preference
    example and neither may influence a temporal pair boundary.  The original
    rows can still be read through :func:`graph_data.load_interactions` for
    audit/history, while this training view is deliberately narrow.
    """
    rows = coerce_interactions(interactions)
    return [
        row for row in rows
        if row.event_type != "SHOWN" and row.weight != 0
    ]


def preference_pairs(interactions: Iterable[Interaction | dict | Sequence]) -> set[tuple[str, str]]:
    """Pairs with at least one non-neutral preference row."""
    return {_pair(row) for row in preference_interactions(interactions)}


def collapse_interactions(
    interactions: Iterable[Interaction | dict | Sequence], *, temporal: bool = False
) -> tuple[list[Interaction], int, int]:
    """Apply the approved signed/clipped pair collapse outside automatic splitting.

    Returns ``(rows, duplicate_pairs_removed, zero_sum_pairs_dropped)``.  The
    same function is used by ``--no-split`` and external-validation paths so
    they cannot accidentally train on repeated matrix cells or neutral rows.
    """
    rows = preference_interactions(interactions)
    if temporal and any(row.timestamp is None for row in rows):
        raise ValueError("temporal pair collapse requires a timestamp on every row")
    return _deduplicate(rows, temporal=temporal)


def _timestamp_groups(interactions: Sequence[Interaction]) -> list[list[Interaction]]:
    groups: list[list[Interaction]] = []
    for interaction in interactions:
        if not groups or groups[-1][0].timestamp != interaction.timestamp:
            groups.append([interaction])
        else:
            groups[-1].append(interaction)
    return groups


def _source_name(source: str | None) -> str:
    value = (source or "other").strip().lower()
    return {"ml25m": "movielens", "first-party": "first_party"}.get(value, value)


def _temporal_cut_points(groups: Sequence[Sequence[Interaction]]) -> tuple[int, int]:
    """Choose atomic global boundaries satisfying §16.13 source minima.

    The objective remains close to 70/15/15, but validation and test must each
    contain at least 20% of first-party rows and 10% of MovieLens rows.  All
    searches are over timestamp-group boundaries, never individual rows.  A
    snapshot that cannot satisfy those minima fails closed rather than silently
    producing an incomparable evaluation window.
    """
    group_count = len(groups)
    if group_count < 3:
        raise ValueError("a temporal three-way split needs at least three distinct timestamps")
    total = sum(len(group) for group in groups)
    if total < 3:
        raise ValueError("at least three interactions are required for a three-way split")

    prefix_all = [0]
    for group in groups:
        prefix_all.append(prefix_all[-1] + len(group))
    sources = ("first_party", "movielens")
    prefix = {source: [0] * (group_count + 1) for source in sources}
    for index, group in enumerate(groups, start=1):
        for source in sources:
            prefix[source][index] = prefix[source][index - 1] + sum(
                _source_name(row.source) == source for row in group
            )
    totals = {source: prefix[source][group_count] for source in sources}
    required_validation = {
        "first_party": int(math.ceil(0.20 * totals["first_party"])),
        "movielens": int(math.ceil(0.10 * totals["movielens"])),
    }
    required_test = {
        "first_party": int(math.ceil(0.20 * totals["first_party"])),
        "movielens": int(math.ceil(0.10 * totals["movielens"])),
    }

    def meets(start: int, end: int, required: dict[str, int]) -> bool:
        return all(
            prefix[source][end] - prefix[source][start] >= required[source]
            for source in sources
        )

    # For each possible T1, find the earliest T2 that gives validation enough
    # source rows.  Prefix counts are monotone, so binary search is sufficient.
    def earliest_validation_end(left: int) -> int:
        end = left + 1
        for source in sources:
            target = prefix[source][left] + required_validation[source]
            end = max(
                end,
                bisect_left(prefix[source], target, left + 1, group_count),
            )
        return end

    # A test window [right, group_count) must retain its source minima.  The
    # latest permissible right boundary is the minimum over both sources.
    test_limit = group_count - 1
    for source in sources:
        allowed_prefix = totals[source] - required_test[source]
        if allowed_prefix < 0:
            raise ValueError("timestamp groups cannot satisfy source minima")
        test_limit = min(
            test_limit,
            bisect_right(prefix[source], allowed_prefix, 0, group_count) - 1,
        )

    best: tuple[float, int, int] | None = None
    for left in range(1, group_count - 1):
        earliest = earliest_validation_end(left)
        if earliest <= left or earliest > test_limit or earliest >= group_count:
            continue
        # Start near the requested 85% boundary, then clamp to the feasible
        # interval.  Larger right boundaries only increase validation and
        # reduce test, so test_limit already guarantees the test minima.
        target = bisect_left(
            prefix_all, int(round((TRAIN_FRACTION + VAL_FRACTION) * total)),
            left + 1, test_limit + 1,
        )
        right = min(max(earliest, target), test_limit)
        if right <= left or right >= group_count:
            continue
        if not meets(left, right, required_validation) or not meets(
            right, group_count, required_test
        ):
            continue
        train_count = prefix_all[left]
        val_count = prefix_all[right] - prefix_all[left]
        test_count = total - prefix_all[right]
        if min(train_count, val_count, test_count) <= 0:
            continue
        score = (
            abs(train_count - TRAIN_FRACTION * total)
            + abs(val_count - VAL_FRACTION * total)
            + abs(test_count - TEST_FRACTION * total),
            left,
            right,
        )
        if best is None or score < best:
            best = score
    if best is None:
        raise ValueError(
            "cannot satisfy global temporal split source minima "
            f"(first_party={totals['first_party']}, movielens={totals['movielens']}; "
            f"distinct_timestamps={group_count})"
        )
    return best[1], best[2]


def _stable_user_seed(random_state: int, user_id: str) -> int:
    digest = hashlib.sha256(f"{random_state}:{user_id}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big")


def _random_counts(count: int) -> tuple[int, int, int]:
    """Largest-remainder allocation with non-empty windows when possible."""
    if count <= 0:
        return (0, 0, 0)
    if count == 1:
        return (1, 0, 0)
    if count == 2:
        return (1, 0, 1)
    raw = [count * TRAIN_FRACTION, count * VAL_FRACTION, count * TEST_FRACTION]
    counts = [int(value) for value in raw]
    # Give every window one row first when the user has enough observations.
    for index in range(3):
        if counts[index] == 0:
            counts[index] = 1
    while sum(counts) > count:
        # Remove from the largest allocation, retaining at least one where the
        # user has enough rows for all three windows.
        removable = [i for i in range(3) if counts[i] > (1 if count >= 3 else 0)]
        if not removable:
            break
        index = max(removable, key=lambda i: counts[i])
        counts[index] -= 1
    while sum(counts) < count:
        index = max(range(3), key=lambda i: raw[i] - counts[i])
        counts[index] += 1
    return tuple(counts)  # type: ignore[return-value]


def _random_per_user(
    interactions: Sequence[Interaction], random_state: int
) -> tuple[list[Interaction], list[Interaction], list[Interaction]]:
    import numpy as np

    by_user: dict[str, list[Interaction]] = defaultdict(list)
    for interaction in interactions:
        by_user[interaction.user_id].append(interaction)
    train: list[Interaction] = []
    validation: list[Interaction] = []
    test: list[Interaction] = []
    for user in sorted(by_user):
        rows = list(by_user[user])
        rng = np.random.default_rng(_stable_user_seed(random_state, user))
        order = rng.permutation(len(rows))
        rows = [rows[int(index)] for index in order]
        n_train, n_val, _n_test = _random_counts(len(rows))
        train.extend(rows[:n_train])
        validation.extend(rows[n_train : n_train + n_val])
        test.extend(rows[n_train + n_val :])
    # Very small fixtures can legitimately leave a window empty for one user.
    # Fill a globally empty window from a user's training rows, never by
    # moving a pair between windows (pairs are unique after deduplication).
    for destination_name, destination in (("val", validation), ("test", test)):
        if destination:
            continue
        source = train
        movable = [
            (index, row)
            for index, row in enumerate(source)
            if sum(item.user_id == row.user_id for item in source) > 1
        ]
        if not movable:
            continue
        index, row = movable[-1]
        source.pop(index)
        destination.append(row)
    return train, validation, test


def classify_users(
    train_base: Iterable[Interaction],
    evaluation_interactions: Iterable[Interaction],
) -> tuple[set[str], set[str], dict[str, int]]:
    """Classify evaluation users by positive training interactions.

    Counts are distinct user/item pairs, so repeated events cannot inflate a
    user's warm-start status.  Users with fewer than three positives are cold.
    """
    positive_pairs = {
        _pair(row) for row in train_base if row.weight > 0
    }
    counts: Counter[str] = Counter(user for user, _item in positive_pairs)
    evaluation_users = {row.user_id for row in evaluation_interactions}
    cold = {user for user in evaluation_users if counts[user] < 3}
    warm = {user for user in evaluation_users if counts[user] >= 3}
    return cold, warm, dict(counts)


def _cohorts(
    split: AntiLeakageSplit,
) -> None:
    # The requested cohort is specifically the final-test population.  Keep
    # validation users out of these sets: they are used for model selection,
    # not for the final cold/warm test classification.
    cold, warm, counts = classify_users(
        split.train_base, split.test_final
    )
    split.user_positive_counts = counts
    split.cold_start_users = cold
    split.warm_users = warm
    split.train_users = {row.user_id for row in split.train_base}
    split.validation_users = {row.user_id for row in split.val_ranker}
    split.test_users = {row.user_id for row in split.test_final}
    # A user whose first observed row is after a cut has no training history.
    # Keep that cohort visible; do not treat it as a warm validation user or
    # silently include it in a history-based metric.
    split.validation_only_users = split.validation_users - split.train_users
    split.test_only_users = split.test_users - split.train_users


def three_way_split(
    interactions: Iterable[Interaction | dict | Sequence],
    *,
    random_state: int = 42,
    deduplicate: bool = True,
    allow_random_fallback: bool = False,
) -> AntiLeakageSplit:
    """Split interactions into ``train_base``, ``val_ranker``, ``test_final``.

    The default fractions are fixed at 70/15/15, subject to the §16.13 source
    minima.  ``deduplicate=False`` is available for callers that want to inspect
    duplicate pairs; it fails closed for any repeated pair rather than allowing
    a split-window leak.  Missing timestamps are rejected unless the caller
    explicitly opts into the legacy random fallback.
    """
    source_rows = coerce_interactions(interactions)
    if not source_rows:
        raise ValueError("no interactions to split")
    shown_rows_excluded = sum(row.event_type == "SHOWN" for row in source_rows)
    zero_weight_rows_excluded = sum(
        row.event_type != "SHOWN" and row.weight == 0 for row in source_rows
    )
    rows = preference_interactions(source_rows)
    if not rows:
        raise ValueError("no non-neutral preference interactions to split")
    temporal = all(row.timestamp is not None for row in rows)
    removed = 0
    empty = 0
    if deduplicate:
        rows, removed, empty = _deduplicate(rows, temporal=temporal)
        if not rows:
            raise ValueError("all interactions collapsed to zero-weight pairs")
    else:
        pairs = Counter(_pair(row) for row in rows)
        if any(count > 1 for count in pairs.values()):
            raise ValueError(
                "duplicate user/item pairs can cross split windows; "
                "enable deduplication or provide unique pairs"
            )
    if temporal:
        rows.sort(key=lambda row: (row.timestamp, row.user_id, row.item_id))
        groups = _timestamp_groups(rows)
        left, right = _temporal_cut_points(groups)
        bounds = [0]
        for group in groups:
            bounds.append(bounds[-1] + len(group))
        train = [row for group in groups[:left] for row in group]
        validation = [row for group in groups[left:right] for row in group]
        test = [row for group in groups[right:] for row in group]
        mode = "temporal-global"
        # Keep this assertion close to the cut construction: it is a guard
        # against future changes to the timestamp grouping logic.
        assert {row.timestamp for row in train}.isdisjoint(
            {row.timestamp for row in validation}
        )
        assert {row.timestamp for row in validation}.isdisjoint(
            {row.timestamp for row in test}
        )
        # ``bounds`` is intentionally computed above as an audit of the atomic
        # group sizes; using it also protects against accidental list slicing
        # by individual rows in future refactors.
        assert bounds[left] == len(train) and bounds[right] == len(train) + len(validation)
    else:
        if not allow_random_fallback:
            raise ValueError(
                "a global temporal split requires a valid timestamp on every "
                "interaction; use allow_random_fallback=True only for legacy "
                "non-evaluation experiments"
            )
        train, validation, test = _random_per_user(rows, random_state)
        mode = "random-per-user-legacy"
    result = AntiLeakageSplit(
        train_base=train,
        val_ranker=validation,
        test_final=test,
        mode=mode,
        random_state=random_state,
        duplicate_pairs_removed=removed,
        empty_pairs_dropped=empty,
        shown_rows_excluded=shown_rows_excluded,
        zero_weight_rows_excluded=zero_weight_rows_excluded,
    )
    _cohorts(result)
    assert_no_leakage(result)
    return result


def pair_set(interactions: Iterable[Interaction | dict | Sequence]) -> set[tuple[str, str]]:
    return {_pair(coerce_interaction(row)) for row in interactions}


def assert_no_leakage(
    split: AntiLeakageSplit,
    *,
    graph=None,
    lightfm_interactions=None,
    user_mapping=None,
    item_mapping=None,
    require_complete_mappings: bool = True,
) -> None:
    """Assert pair disjointness and, optionally, training-only model inputs.

    ``graph`` may be a :class:`HeterogeneousGraph`; its interaction endpoints
    are checked against the three pair sets.  ``lightfm_interactions`` may be a
    SciPy matrix plus ``user_mapping``/``item_mapping`` attributes (or the two
    mappings passed explicitly), ``(matrix, users, items)``, or a mapping of
    ``(user_id, item_id)`` pairs to a non-zero value.  Missing mappings fail
    closed by default; partial cold-user matrices must explicitly opt out with
    ``require_complete_mappings=False``.
    """
    windows = (split.train_base, split.val_ranker, split.test_final)
    pair_windows = [pair_set(window) for window in windows]
    for left in range(3):
        for right in range(left + 1, 3):
            assert pair_windows[left].isdisjoint(pair_windows[right]), (
                f"leakage between windows {left} and {right}: "
                f"{sorted(pair_windows[left] & pair_windows[right])[:5]}"
            )
    train_pairs = pair_windows[0]
    held_out_pairs = pair_windows[1] | pair_windows[2]
    if graph is not None:
        node_index = getattr(graph, "node_index", {})
        inverse_nodes = {index: key for key, index in node_index.items()}
        user_ids = getattr(graph, "user_ids", [])
        item_ids = getattr(graph, "item_ids", [])
        graph_pairs: set[tuple[str, str]] = set()
        for user_node, item_node in getattr(graph, "positive_interactions", []):
            user_key = inverse_nodes.get(user_node)
            item_key = inverse_nodes.get(item_node)
            if user_key and item_key:
                graph_pairs.add(
                    (user_key.removeprefix("user:"), item_key.removeprefix("title:"))
                )
        assert graph_pairs <= train_pairs, "validation/test edge entered LightGCN graph"
        assert len(user_ids) == len(set(user_ids))
        assert len(item_ids) == len(set(item_ids))
    if lightfm_interactions is not None:
        if isinstance(lightfm_interactions, Mapping):
            for pair in held_out_pairs:
                assert not lightfm_interactions.get(pair, 0), (
                    f"validation/test pair entered LightFM matrix: {pair}"
                )
            return
        if isinstance(lightfm_interactions, tuple) and len(lightfm_interactions) == 3:
            lightfm_interactions, user_mapping, item_mapping = lightfm_interactions
        user_mapping = (
            user_mapping
            if user_mapping is not None
            else getattr(lightfm_interactions, "user_mapping", None)
        )
        item_mapping = (
            item_mapping
            if item_mapping is not None
            else getattr(lightfm_interactions, "item_mapping", None)
        )
        assert user_mapping is not None and item_mapping is not None, (
            "LightFM user/item mappings are required for the leakage check"
        )
        matrix = lightfm_interactions
        if hasattr(matrix, "tocsr"):
            matrix = matrix.tocsr()
        for user, item in held_out_pairs:
            if user not in user_mapping or item not in item_mapping:
                if require_complete_mappings:
                    raise AssertionError(
                        f"missing LightFM mapping for held-out pair {(user, item)}"
                    )
                continue
            assert matrix[user_mapping[user], item_mapping[item]] == 0, (
                f"validation/test pair entered LightFM matrix: {(user, item)}"
            )


def training_interactions(split: AntiLeakageSplit) -> list[Interaction]:
    """The only interaction collection allowed into candidate-model fitting."""
    return list(split.train_base)


def training_pairs(split: AntiLeakageSplit) -> set[tuple[str, str]]:
    return pair_set(split.train_base)


def cohort_report(split: AntiLeakageSplit) -> dict:
    """Serializable cohort/window audit used by validation-only runners."""
    train_users = set(split.train_users) or {row.user_id for row in split.train_base}
    validation_users = set(split.validation_users) or {row.user_id for row in split.val_ranker}
    test_users = set(split.test_users) or {row.user_id for row in split.test_final}
    validation_only = set(split.validation_only_users) or validation_users - train_users
    test_only = set(split.test_only_users) or test_users - train_users
    return {
        "train_users": len(train_users),
        "validation_users": len(validation_users),
        "test_users": len(test_users),
        "validation_only_users": len(validation_only),
        "test_only_users": len(test_only),
        "validation_eligible_users": len(split.validation_eligible_users),
        "validation_without_train_positive": len(
            validation_users - split.validation_eligible_users
        ),
        "test_cold_start_users": len(split.cold_start_users),
        "test_warm_users": len(split.warm_users),
        "source_window_counts": split.source_window_counts(),
    }


# Descriptive aliases for integration tests and offline CLI code.
anti_leakage_split = three_way_split
split_interactions = three_way_split
assert_anti_leakage = assert_no_leakage
