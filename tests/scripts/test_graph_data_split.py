"""Neo4j/offline adapter and anti-leakage split contract tests."""

from __future__ import annotations

import csv
from itertools import combinations

import pytest
from scipy import sparse

from apps.api.ml.graph_data import (
    Interaction,
    coerce_interaction,
    interaction_weight,
    item_feature_families,
    lightfm_feature_strings,
    load_catalogue,
    load_interactions,
    read_interactions_csv,
)
from apps.api.ml.split import (
    AntiLeakageSplit,
    assert_no_leakage,
    classify_users,
    collapse_interactions,
    cohort_report,
    pair_set,
    three_way_split,
)
from apps.api.ml.stage2.lightgcn import build_graph


def test_raw_relation_families_and_approved_lightfm_features_are_extracted():
    record = {
        "id": "title-1",
        "content_type": "film",
        "release_year": 2013,
        "genres": [{"key": "drama", "intensity": 8}],
        "moods": [{"key": "warm", "intensity": 4}],
        "credits": [
            {"person_id": "director-1", "role": "director"},
            {"person_id": "actor-1", "role": "actor"},
            {"person_id": "voice-1", "role": "voice_actor"},
        ],
        "age_band": "12+",
        "series_id": "series-1",
    }
    families = item_feature_families(record)
    assert set(families) == {
        "type", "genre", "mood", "director", "cast", "voice_actor",
        "age_band", "decade", "series",
    }
    assert families["decade"] == ["2010"]
    assert families["voice_actor"] == ["voice-1"]
    features = lightfm_feature_strings(record)
    assert {
        "type:film", "genre:drama:high", "mood:warm:mid", "dir:director-1",
        "cast:actor-1", "age:12+", "decade:2010", "series_flag",
    } <= set(features)
    # C-478/C-507: voice and series targets belong to the graph relations,
    # not to two extra Stage-1 feature families.
    assert "voice_actor:voice-1" not in features
    assert "series:series-1" not in features


def test_offline_csv_derives_event_and_rating_weights(tmp_path):
    path = tmp_path / "interactions.csv"
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=["user_id", "title_id", "event_type", "rating", "created_at_utc", "source"],
        )
        writer.writeheader()
        writer.writerow({
            "user_id": "u1", "title_id": "i1", "event_type": "LIKED",
            "rating": "", "created_at_utc": "2026-01-01T00:00:00Z", "source": "first_party",
        })
        writer.writerow({
            "user_id": "u1", "title_id": "i2", "event_type": "",
            "rating": "8", "created_at_utc": "2026-01-02T00:00:00Z", "source": "first_party",
        })
    rows = read_interactions_csv(path)
    assert [row.weight for row in rows] == [3.0, 0.6]
    assert rows[0].timestamp < rows[1].timestamp
    assert rows[1].rating == 8.0


def test_rating_weights_follow_approved_scale_and_movielens_is_not_thresholded_directly():
    assert interaction_weight(rating=0) == -1.0
    assert interaction_weight(rating=4) == pytest.approx(-0.2)
    assert interaction_weight(rating=5) == 0.0
    assert interaction_weight(rating=6) == pytest.approx(0.2)
    assert interaction_weight(rating=10) == 1.0
    row = coerce_interaction({
        "user_id": "ml-u", "title_id": "ml-i", "rating": 5,
        "source": "movielens", "timestamp": 100,
    })
    assert row.rating == 5.0
    assert row.weight == pytest.approx(1.0)
    assert coerce_interaction({
        "user_id": "u", "item_id": "i", "rating": 0.5,
        "source": "movielens",
    }).weight == pytest.approx(-1.0)


def test_spec_csv_aliases_and_source_weight_consistency():
    row = coerce_interaction({
        "user_key": "ml25m:u7", "title_id": "title-7", "source": "movielens",
        "event_type": "", "value": "4", "weight": str(5 / 9),
        "ts_utc": "2020-01-01T00:00:00Z",
    })
    assert row.user_key == "ml25m:u7"
    assert row.rating == 4
    assert row.weight == pytest.approx(5 / 9)
    assert row.timestamp is not None
    with pytest.raises(ValueError, match="does not match"):
        coerce_interaction({
            "user_key": "ml25m:u7", "title_id": "title-7", "source": "movielens",
            "value": "4", "weight": "-1",
        })


def test_neo4j_credit_roles_and_series_aliases_are_normalized():
    record = {
        "id": "i", "series_id": None, "series": ["s1"],
        "credits": [
            {"person_id": "d", "role": "DIRECTED"},
            {"person_id": "a", "role": "ACTED_IN"},
            {"person_id": "v", "role": "VOICE_ACTED_IN"},
        ],
    }
    families = item_feature_families(record)
    assert families["director"] == ["d"]
    assert families["cast"] == ["a"]
    assert families["voice_actor"] == ["v"]
    assert families["series"] == ["s1"]


def test_neo4j_event_and_rating_rows_share_one_format():
    class Record:
        def __init__(self, value):
            self.value = value

        def data(self):
            return self.value

    class Session:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def run(self, query, **params):
            if "PERFORMED" in query:
                return [Record({
                    "user_id": "u", "item_id": "i", "event_type": "SAVED",
                    "created_at_utc": "2026-01-01T00:00:00Z",
                })]
            return [Record({
                "user_id": "u", "item_id": "j", "rating": 10,
                "created_at_utc": "2026-01-02T00:00:00Z",
            })]

    class Driver:
        def session(self):
            return Session()

    rows = load_interactions(driver=Driver())
    assert [(row.item_id, row.weight) for row in rows] == [("i", 2.0), ("j", 1.0)]
    assert all(row.timestamp is not None for row in rows)


def test_temporal_split_meets_source_minima_and_is_atomic_for_times_and_pairs():
    rows = [
        Interaction(f"u{index % 4}", f"i{index}", 1.0, 1_700_000_000 + index * 60)
        for index in range(20)
    ]
    split = three_way_split(rows)
    # Each validation/test window has 20% of the 20 first-party rows.
    assert [len(split.train_base), len(split.val_ranker), len(split.test_final)] == [12, 4, 4]
    assert all(
        sum(row.source == "first_party" for row in window) >= 4
        for window in (split.val_ranker, split.test_final)
    )
    windows = [pair_set(split.train_base), pair_set(split.val_ranker), pair_set(split.test_final)]
    for left, right in combinations(windows, 2):
        assert left.isdisjoint(right)
    assert {row.timestamp for row in split.train_base}.isdisjoint(
        {row.timestamp for row in split.val_ranker}
    )
    assert {row.timestamp for row in split.val_ranker}.isdisjoint(
        {row.timestamp for row in split.test_final}
    )
    assert_no_leakage(split)
    report = cohort_report(split)
    assert report["validation_users"] == len(split.validation_users)
    assert report["test_users"] == len(split.test_users)
    assert report["validation_eligible_users"] == len(split.validation_eligible_users)
    assert split.validation_only_users.isdisjoint(split.train_users)
    assert split.test_only_users.isdisjoint(split.train_users)
    assert split.validation_eligible_users <= split.validation_users


def test_temporal_split_enforces_mixed_source_minima_and_fails_closed():
    rows = [
        Interaction(f"u{index % 4}", f"i{index}", 1.0, index, source=source)
        for index, source in enumerate(["first_party", "movielens"] * 10)
    ]
    split = three_way_split(rows)
    for window in (split.val_ranker, split.test_final):
        assert sum(row.source == "first_party" for row in window) >= 2
        assert sum(row.source == "movielens" for row in window) >= 1

    impossible = [
        Interaction(f"u{index}", f"i{index}", 1.0, index, source=source)
        for index, source in enumerate(["first_party"] * 5 + ["movielens"] * 5)
    ]
    with pytest.raises(ValueError, match="source minima"):
        three_way_split(impossible)


def test_duplicate_pair_cannot_cross_temporal_boundary():
    rows = [
        Interaction("u", "i", 1.0, 1),
        Interaction("u", "i", 3.0, 2),
        Interaction("u", "j", 1.0, 3),
        Interaction("u", "k", 1.0, 4),
        Interaction("u", "l", 1.0, 5),
    ]
    split = three_way_split(rows)
    assert split.duplicate_pairs_removed == 1
    assert_no_leakage(split)


def test_duplicate_pairs_are_signed_clipped_and_zero_pairs_are_dropped():
    rows = [
        Interaction("u", "i", 2.0, 1),
        Interaction("u", "i", 3.0, 2),
        Interaction("u", "j", 2.0, 3),
        Interaction("u", "j", -2.0, 4),
        Interaction("u", "k", 1.0, 5),
        Interaction("u", "l", 1.0, 6),
        Interaction("u", "m", 1.0, 7),
        Interaction("u", "n", 1.0, 8),
    ]
    split = three_way_split(rows)
    assert split.duplicate_pairs_removed == 2
    assert split.empty_pairs_dropped == 1
    collapsed = {row.item_id: row for row in split.train_base + split.val_ranker + split.test_final}
    assert collapsed["i"].weight == 3.0  # clipped from +5
    assert "j" not in collapsed
    assert collapsed["i"].timestamp == 2
    with pytest.raises(ValueError, match="duplicate"):
        three_way_split(rows, deduplicate=False)


def test_shown_and_neutral_rows_cannot_change_pair_window_assignment():
    rows = [
        Interaction("u", "shown", 0.0, 0, event_type="SHOWN"),
        Interaction("u", "neutral", 0.0, 1, rating=5),
        *[
            Interaction(f"u{index % 4}", f"i{index}", 1.0, 100 + index * 60)
            for index in range(20)
        ],
    ]
    loaded = load_interactions(rows)
    assert "shown" not in {row.item_id for row in loaded}
    split = three_way_split(rows)
    assert [len(split.train_base), len(split.val_ranker), len(split.test_final)] == [12, 4, 4]
    assert split.shown_rows_excluded == 1
    assert split.zero_weight_rows_excluded == 1
    assert "shown" not in {row.item_id for row in split.train_base + split.val_ranker + split.test_final}
    assert "neutral" not in {row.item_id for row in split.train_base + split.val_ranker + split.test_final}


def test_external_pair_collapse_uses_signed_clipped_weights_and_drops_zero_sums():
    rows = [
        Interaction("u", "i", 2.0, 1),
        Interaction("u", "i", 3.0, 2),
        Interaction("u", "j", 2.0, 3),
        Interaction("u", "j", -2.0, 4),
        Interaction("u", "neutral", 0.0, 5, rating=5),
    ]
    collapsed, removed, empty = collapse_interactions(rows)
    assert [(row.item_id, row.weight) for row in collapsed] == [("i", 3.0)]
    assert removed == 2
    assert empty == 1


def test_random_per_user_split_is_reproducible_and_cohorts_use_three_positive_pairs():
    rows = [Interaction(f"u{index % 2}", f"i{index}", 1.0) for index in range(20)]
    with pytest.raises(ValueError, match="timestamp"):
        three_way_split(rows)
    first = three_way_split(rows, random_state=42, allow_random_fallback=True)
    second = three_way_split(rows, random_state=42, allow_random_fallback=True)
    assert pair_set(first.train_base) == pair_set(second.train_base)
    assert pair_set(first.val_ranker) == pair_set(second.val_ranker)
    assert pair_set(first.test_final) == pair_set(second.test_final)
    assert first.mode == "random-per-user-legacy"
    cold, warm, counts = classify_users(
        [Interaction("cold", "a", 1), Interaction("cold", "b", 1),
         Interaction("warm", "a", 1), Interaction("warm", "b", 1),
         Interaction("warm", "c", 1)],
        [Interaction("cold", "z", 1), Interaction("warm", "z", 1)],
    )
    assert cold == {"cold"}
    assert warm == {"warm"}
    assert counts == {"cold": 2, "warm": 3}


def test_graph_and_lightfm_matrix_assertions_fail_closed_on_held_out_edge():
    split = AntiLeakageSplit(
        train_base=[Interaction("u", "i", 1)],
        val_ranker=[Interaction("u", "j", 1)],
        test_final=[Interaction("u", "k", 1)],
    )
    graph = build_graph(["u"], ["i", "j", "k"], [("u", "INTERACTED", "i", 1)])
    assert_no_leakage(split, graph=graph)
    leaking_graph = build_graph(
        ["u"], ["i", "j", "k"], [("u", "INTERACTED", "i", 1), ("u", "INTERACTED", "j", 1)]
    )
    with pytest.raises(AssertionError, match="LightGCN"):
        assert_no_leakage(split, graph=leaking_graph)

    matrix = sparse.csr_matrix([[1.0, 1.0, 0.0]])
    matrix.user_mapping = {"u": 0}
    matrix.item_mapping = {"i": 0, "j": 1, "k": 2}
    with pytest.raises(AssertionError, match="LightFM"):
        assert_no_leakage(split, lightfm_interactions=matrix)
    matrix[0, 1] = 0
    assert_no_leakage(split, lightfm_interactions=matrix)
    with pytest.raises(AssertionError, match="missing LightFM mapping"):
        assert_no_leakage(
            split, lightfm_interactions=matrix,
            user_mapping={}, item_mapping={"i": 0, "j": 1, "k": 2},
        )
    assert_no_leakage(
        split, lightfm_interactions=matrix,
        user_mapping={}, item_mapping={"i": 0, "j": 1, "k": 2},
        require_complete_mappings=False,
    )
