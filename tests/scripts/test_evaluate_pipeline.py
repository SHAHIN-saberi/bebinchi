"""Bundle-3 evaluation/reporting contracts without optional model runtimes."""

from __future__ import annotations

import json
import math
from collections import Counter
from pathlib import Path

import pytest

from apps.api.ml.graph_data import Interaction
from apps.api.ml.split import AntiLeakageSplit, pair_set, three_way_split
from scripts import evaluate_pipeline as evaluation


def _row(
    user: str, item: str, timestamp: int, *, weight: float = 1.0,
    source: str = "first_party",
) -> Interaction:
    return Interaction(user, item, weight, timestamp, source=source)


def test_canonical_split_and_audit_have_zero_pair_overlap():
    rows = [
        _row(
            f"u{index % 4}", f"i{index}", 1_700_000_000 + index * 60,
            source="first_party" if index % 2 == 0 else "movielens",
        )
        for index in range(40)
    ]
    # Unique user/item pairs and timestamps keep the split pair-atomic.
    split = three_way_split(rows, random_state=20261019)
    windows = [pair_set(split.train_base), pair_set(split.val_ranker), pair_set(split.test_final)]
    assert windows[0].isdisjoint(windows[1])
    assert windows[0].isdisjoint(windows[2])
    assert windows[1].isdisjoint(windows[2])
    audit = evaluation.split_audit(split, 20261019)
    assert audit["zero_overlap"] is True
    assert set(audit["pair_overlaps"].values()) == {0}
    assert audit["test_final_evaluated"] is True
    assert audit["test_final_used_for_training"] is False


def test_recall_ndcg_coverage_and_ild_match_their_mathematical_definitions():
    recommendations = {"u": ["a", "b", "c"]}
    relevant = {"u": {"a", "b"}}
    assert evaluation.recall_at_10(recommendations, relevant) == pytest.approx(1.0)
    expected_ndcg = (1.0 + 1.0 / math.log2(3)) / (1.0 + 1.0 / math.log2(3))
    assert evaluation.ndcg_at_10(recommendations, relevant) == pytest.approx(expected_ndcg)

    # Coverage is distinct catalogue titles over all users' unique Top-10
    # lists, not a mean of per-user coverage and not a count of duplicates.
    ranked = {
        "u1": ["a", "a", "b"] + [f"x{i}" for i in range(12)],
        "u2": ["c", "d"],
    }
    assert evaluation.coverage_at_10(ranked, {"a", "b", "c", "d"}) == pytest.approx(100.0)
    assert evaluation.coverage_at_10({"u1": ["a", "b"]}, {"a", "b", "c", "d"}) == pytest.approx(50.0)

    vectors = {"a": [1.0, 0.0], "b": [1.0, 1.0], "c": [0.0, 1.0]}
    expected_ild = (
        (1.0 - 1.0 / math.sqrt(2.0))
        + 1.0
        + (1.0 - 1.0 / math.sqrt(2.0))
    ) / 3.0
    assert evaluation.ild_at_10({"u": ["a", "b", "c"]}, vectors) == pytest.approx(expected_ild)
    # Weighted mappings use values, rather than reducing them to key presence.
    weighted = {"a": {"x": 1.0, "y": 0.0}, "b": {"x": 1.0, "y": 1.0}}
    assert evaluation.ild_at_10({"u": ["a", "b"]}, weighted) == pytest.approx(1.0 - 1.0 / math.sqrt(2.0))


def test_cold_warm_classification_uses_distinct_positive_train_pairs():
    train = [
        _row("cold", "a", 1), _row("cold", "b", 2),
        _row("cold", "a", 3),  # duplicate pair cannot make this user warm
        _row("warm", "a", 1), _row("warm", "b", 2), _row("warm", "c", 3),
    ]
    held_out = [_row("cold", "d", 4), _row("warm", "d", 4)]
    cohorts = evaluation.classify_cohorts(train, held_out)
    assert cohorts == {"cold": "cold_start", "warm": "warm"}


class _FakePipeline:
    """Small serving-shaped double; no LightFM/LightGCN artifact is needed."""

    def __init__(self, records):
        self.records = {record["id"]: record for record in records}
        self.catalogue = [record["id"] for record in records]
        self.registry = {"catalogue": self.catalogue, "stage1": {"item_features": {}}}
        self.gcn_scores = {}
        self.ml_scores = {}
        self.popularity_counts = dict(Counter(record["id"] for record in records))
        self.item_vectors = {
            record["id"]: {f"genre:{record['genres'][0]['key']}"}
            for record in records
        }
        self.errors = {}
        self.warnings = []
        self.variant_report = []

    def rank(self, key, context):
        # Every variant receives the same eligible full-catalogue population;
        # this keeps the report integration test focused on aggregation.
        return list(context["eligible_ids"])


def _report_fixture():
    records = [
        {
            "id": f"i{index}",
            "title_fa": f"فیلم {index}",
            "genres": [{"key": "drama", "layer": "genre", "intensity": 1}],
            "moods": [{"key": "calm", "intensity": 1}],
            "credits": [{"person_id": "director-1", "role": "director"}],
        }
        for index in range(16)
    ]
    train = [
        _row("warm", "i0", 1), _row("warm", "i1", 2), _row("warm", "i2", 3),
        _row("cold", "i6", 1), _row("cold", "i7", 2),
    ]
    validation = [_row("warm", "i3", 4), _row("cold", "i8", 4)]
    test = [
        _row("warm", "i4", 5), _row("warm", "i5", 6),
        _row("cold", "i9", 5), _row("cold", "i10", 6),
    ]
    split = AntiLeakageSplit(train, validation, test, mode="temporal-global", random_state=20261019)
    return split, records


def test_reports_contain_six_rows_both_cohorts_and_both_final_examples(tmp_path: Path):
    split, records = _report_fixture()
    pipeline = _FakePipeline(records)
    payload = evaluation.evaluate_pipeline(
        split,
        records,
        pipeline,
        seed=20261019,
        max_test_users=None,
        label="synthetic/smoke",
    )
    assert payload["zero_overlap"] is True
    assert len(payload["ablation"]) == 6
    assert {row["key"] for row in payload["ablation"]} == {
        key for key, _name in evaluation.VARIANTS
    }
    assert all(row["status"] == "ok" for row in payload["ablation"])
    assert all(row["cold_start"]["users"] == 1 for row in payload["ablation"])
    assert all(row["warm"]["users"] == 1 for row in payload["ablation"])
    assert len(payload["latency_users"]) <= 100
    assert {example["cohort"] for example in payload["examples"]} == {"warm", "cold_start"}
    assert all(len(example["top10"]) == 10 for example in payload["examples"])
    assert all(
        len(item["steps"]) == 2
        for example in payload["examples"] for item in example["top10"]
    )

    json_path, markdown_path = evaluation.write_reports(tmp_path, payload)
    assert json_path == tmp_path / "ablation_results.json"
    assert markdown_path == tmp_path / "ablation_report.md"
    assert json.loads(json_path.read_text(encoding="utf-8"))["label"] == "synthetic/smoke"
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "### Warm user" in markdown
    assert "### Cold-Start user" in markdown
    assert markdown.index("### Warm user") < markdown.index("### Cold-Start user")
    # The Cold-Start example is the final section, not followed by warnings.
    assert markdown.rstrip().splitlines()[-1].strip().startswith("2.")


def test_max_test_users_none_covers_all_test_users_and_cap_is_explicit():
    split, records = _report_fixture()
    split.test_final.append(_row("negative-only", "i11", 7, weight=-1.0))
    uncapped = evaluation.prepare_evaluation(split, records, max_test_users=None)
    assert set(uncapped["users"]) == {"warm", "cold", "negative-only"}
    assert uncapped["relevant"]["negative-only"] == set()
    capped = evaluation.prepare_evaluation(split, records, max_test_users=1)
    assert len(capped["users"]) == 1


def test_cli_defaults_and_optional_flags_are_explicit():
    parser = evaluation.build_parser()
    args = parser.parse_args([])
    assert args.seed == 20261019
    assert args.lightfm_epochs == 30
    assert args.graph_epochs == 40
    assert args.max_test_users is None
    args = parser.parse_args([
        "--interactions", "in.csv", "--catalogue", "cat.json",
        "--output-dir", "out", "--max-test-users", "100", "--compare-variants",
    ])
    assert args.max_test_users == 100
    assert args.compare_variants is True
