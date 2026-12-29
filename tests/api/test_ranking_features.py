"""Pure ranking maths: the stage-2 head, its features, and the user profile.

None of these need Neo4j, numpy or a trained model: the four features, the
deterministic sort and the taste reader are plain functions, which is exactly
why they are worth pinning. A quiet change here would not fail a single
contract test — it would just serve worse recommendations.
"""

from __future__ import annotations

import pytest

from apps.api.catalog.taxonomy.age import age_user_bucket
from apps.api.ml.inference import Candidate
from apps.api.ml.stage2_rerank import (
    _min_max,
    jaccard,
    mood_alignment,
    rerank_candidates,
)
from apps.api.ml.user_features import UserTaste, build_taste


class FakeHead:
    """Stands in for the fitted logistic head: p = sigmoid(w·x)."""

    def __init__(self, weights):
        self.weights = weights
        self.seen: list[list[float]] = []

    def predict_proba(self, rows):
        import math

        out = []
        for features in rows:
            self.seen.append(list(features))
            z = sum(w * x for w, x in zip(self.weights, features))
            p = 1.0 / (1.0 + math.exp(-z))
            out.append([1.0 - p, p])
        return out


def candidate(title_id: str, score: float, rank: int, **kwargs) -> Candidate:
    return Candidate(
        title_id=title_id,
        stage1_score=score,
        rank=rank,
        genre_keys=kwargs.get("genre_keys", []),
        mood_keys=kwargs.get("mood_keys", []),
        age_band=kwargs.get("age_band", "12+"),
        gcn_affinity=kwargs.get("gcn_affinity", 0.0),
        moods=kwargs.get("moods", {}),
    )


# --------------------------------------------------------------------------
# Feature maths
# --------------------------------------------------------------------------
def test_min_max_bounds_and_neutral_degenerate_case():
    assert _min_max([1.0, 2.0, 3.0]) == [0.0, 0.5, 1.0]
    # A pool where every candidate ties must not all become 1.0 or 0.0: the
    # feature then carries no information, and 0.5 says so.
    assert _min_max([2.0, 2.0]) == [0.5, 0.5]
    assert _min_max([]) == []


def test_jaccard_handles_empty_sets_without_dividing_by_zero():
    assert jaccard([], ["drama"]) == 0.0
    assert jaccard(["drama"], []) == 0.0
    assert jaccard(["drama", "crime"], ["crime", "drama"]) == 1.0
    assert jaccard(["drama", "crime"], ["crime"]) == pytest.approx(0.5)
    assert jaccard(["drama"], ["crime"]) == 0.0


def test_mood_alignment_is_one_minus_scaled_mean_delta():
    assert mood_alignment({"tense": 8}, {"tense": 8}) == 1.0
    assert mood_alignment({"tense": 4}, {"tense": 8}) == pytest.approx(0.6)
    # No shared mood is 0, not 1: an unrelated mood must not read as a match.
    assert mood_alignment({"tense": 8}, {"warm": 8}) == 0.0
    assert mood_alignment({}, {}) == 0.0


def test_mood_alignment_averages_over_shared_moods_only():
    # shared: tense (delta 0), warm (delta 2) → mean 1 → 1 - 0.1 = 0.9
    assert mood_alignment(
        {"tense": 5, "warm": 7}, {"tense": 5, "warm": 9, "dark": 1}
    ) == pytest.approx(0.9)


# --------------------------------------------------------------------------
# The head and the deterministic order
# --------------------------------------------------------------------------
def test_rerank_sorts_by_probability_then_rank_then_id():
    head = FakeHead([1.0, 1.0, 1.0, 1.0])
    pool = [
        candidate("b", 0.9, 1, gcn_affinity=1.0),
        candidate("a", 0.9, 1, gcn_affinity=1.0),   # same features ⇒ same p
        candidate("c", 0.1, 2, gcn_affinity=0.0),
    ]
    ranked = rerank_candidates(head, "user", pool)
    # `a` and `b` tie on p and rank, so the id breaks the tie; `c` is last.
    assert [item.title_id for item in ranked] == ["a", "b", "c"]


def test_rerank_feeds_the_four_approved_features_in_order():
    head = FakeHead([0.0, 0.0, 0.0, 0.0])
    pool = [
        candidate("t1", 1.0, 0, genre_keys=["drama"], mood_keys=["tense"],
                  moods={"tense": 5}, gcn_affinity=1.0),
        candidate("t2", 0.0, 1, genre_keys=["crime"], mood_keys=["warm"],
                  moods={"warm": 5}, gcn_affinity=0.0),
    ]
    rerank_candidates(
        head, "user", pool,
        user_genres=["drama"], user_moods={"tense": 5},
    )
    first = head.seen[0]
    assert len(first) == 4
    # gcn_affinity and stage1_norm are min–max inside the pool.
    assert first[0] == 1.0 and first[1] == 1.0
    assert first[2] == 1.0                      # drama ∩ drama / union
    assert first[3] == pytest.approx(1.0)       # same mood, same-ish value


def test_rerank_rejects_a_missing_affinity_instead_of_using_zero():
    head = FakeHead([1.0, 1.0, 1.0, 1.0])
    pool = [candidate("t1", 1.0, 0)]
    pool[0].gcn_affinity = None
    with pytest.raises(ValueError, match="genuine LightGCN affinity"):
        rerank_candidates(head, "user", pool)


def test_rerank_of_an_empty_pool_is_empty_and_calls_nothing():
    head = FakeHead([1.0, 1.0, 1.0, 1.0])
    assert rerank_candidates(head, "user", []) == []
    assert head.seen == []


def test_rerank_never_moves_a_title_out_of_the_pool():
    """The cascade contract: re-ranking happens inside the stage-1 pool."""
    head = FakeHead([0.0, 1.0, 0.0, 0.0])
    pool = [candidate(f"t{i}", 1.0 - i / 10, i) for i in range(20)]
    ranked = rerank_candidates(head, "user", pool)
    assert {item.title_id for item in ranked} == {item.title_id for item in pool}


# --------------------------------------------------------------------------
# User age bucket (training == inference)
# --------------------------------------------------------------------------
@pytest.mark.parametrize(
    "age,bucket",
    [(13, "13-17"), (17, "13-17"), (18, "18-24"), (24, "18-24"),
     (25, "25-34"), (34, "25-34"), (35, "35-44"), (44, "35-44"),
     (45, "45+"), (120, "45+")],
)
def test_age_user_bucket_matches_the_approved_five(age, bucket):
    assert age_user_bucket(age) == bucket


def test_age_user_bucket_is_not_the_display_band():
    # A 17-year-old is `13-17` for the model and `16+` for the age gate.
    assert age_user_bucket(17) == "13-17"
    assert age_user_bucket(None) is None


# --------------------------------------------------------------------------
# Taste reader (graph replaced by a fake)
# --------------------------------------------------------------------------
class FakeSession:
    def __init__(self, record, genres, moods):
        self.record = record
        self.genres = genres
        self.moods = moods
        self.calls: list[str] = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def run(self, query, **params):
        self.calls.append(query.split("MATCH")[1].split()[0] if "MATCH" in query else "?")
        if "InteractionEvent" in query:
            return _One(self.record)
        # The real queries filter on `title_ids`; the fake has to do the same,
        # or a disliked title's genre would look like a positive signal.
        wanted = set(params.get("title_ids") or [])
        rows = self.moods if "HAS_MOOD" in query else self.genres
        return [row for row in rows if row["title_id"] in wanted]


class _One:
    def __init__(self, value):
        self.value = value

    def single(self):
        return self.value


class FakeGraph:
    def __init__(self, session):
        self.session = session

    def _driver_session(self):
        return self.session


def node(title_id: str):
    return {"id": title_id}


def test_taste_keeps_positively_rated_titles_and_drops_disliked_ones():
    record = {
        "ratings": [
            {"title": node("t1"), "value": 9},   # positive
            {"title": node("t2"), "value": 3},   # negative
            {"title": node("t3"), "value": 5},   # neutral, ignored
        ],
        "events": [
            {"title": node("t4"), "event": "LIKED"},
            {"title": node("t5"), "event": "SKIPPED"},
        ],
    }
    session = FakeSession(
        record,
        genres=[{"title_id": "t1", "genre": "drama"},
                {"title_id": "t4", "genre": "crime"},
                {"title_id": "t2", "genre": "comedy"}],
        moods=[{"title_id": "t1", "mood": "tense", "intensity": 8},
               {"title_id": "t4", "mood": "tense", "intensity": 6}],
    )
    taste = build_taste("user", graph_module=FakeGraph(session))
    # comedy only arrived through the disliked title.
    assert taste.genres == ["crime", "drama"]
    # Stage 2 uses bucket centres: 8 -> high/8 and 6 -> mid/5; their mean
    # is 6.5, which follows the existing Python round-half-even convention.
    assert taste.moods == {"tense": 6}


def test_taste_is_empty_without_any_positive_signal():
    record = {"ratings": [{"title": node("t1"), "value": 2}], "events": []}
    taste = build_taste("user", graph_module=FakeGraph(FakeSession(record, [], [])))
    assert taste.is_empty
    assert taste.genres == [] and taste.moods == {}


def test_taste_uses_current_ratings_and_clicked_but_not_shown_or_superseded():
    record = {
        "ratings": [
            {"title": node("current"), "value": 9},
            {"title": node("old"), "value": 10, "superseded": "2026-01-01"},
        ],
        "events": [
            {"title": node("clicked"), "event": "CLICKED"},
            {"title": node("shown"), "event": "SHOWN"},
        ],
    }
    session = FakeSession(
        record,
        genres=[
            {"title_id": "current", "genre": "drama"},
            {"title_id": "old", "genre": "comedy"},
            {"title_id": "clicked", "genre": "crime"},
            {"title_id": "shown", "genre": "horror"},
        ],
        moods=[],
    )
    taste = build_taste("user", graph_module=FakeGraph(session))
    assert taste.genres == ["crime", "drama"]


def test_taste_degrades_to_empty_when_the_graph_raises():
    class Broken:
        def _driver_session(self):
            raise RuntimeError("bolt unreachable")

    assert build_taste("user", graph_module=Broken()).is_empty


def test_user_taste_default_is_neutral():
    assert UserTaste().is_empty
