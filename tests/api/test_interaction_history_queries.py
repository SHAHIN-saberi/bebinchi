"""Direct query contracts for positive/negative live history."""

from __future__ import annotations

from apps.api.interactions import graph


class Result:
    def __init__(self, value):
        self.value = value

    def single(self):
        return self.value


class Session:
    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def run(self, query, **params):
        self.calls.append(query)
        if "r.value >= 6" in query:
            return Result({"ids": ["rated-positive"]})
        if "r.value <= 4" in query:
            return Result({"ids": ["rated-negative"]})
        if "'DISLIKED'" in query and "'SKIPPED'" in query:
            return Result({"ids": ["event-negative", "skipped"]})
        if "'WATCH_STARTED'" in query:
            return Result({"ids": ["event-positive"]})
        if "collect(DISTINCT t.id)" in query:
            return Result({"ids": []})
        return Result(None)


class Driver:
    def __init__(self, calls):
        self.calls = calls

    def session(self):
        return Session(self.calls)


def test_positive_and_negative_history_use_current_ratings_and_skips(monkeypatch):
    calls = []
    monkeypatch.setattr(graph, "_driver_session", lambda: Driver(calls).session())
    positive = graph.positive_preference_title_ids("u")
    negative = graph.negative_preference_title_ids("u")
    engaged = graph.engagement_title_ids("u")
    assert positive == {"rated-positive", "event-positive"}
    assert negative == {"rated-negative", "event-negative", "skipped"}
    assert engaged == {"event-negative", "skipped"}
    rating_queries = [query for query in calls if "r.value" in query]
    assert rating_queries
    assert all("superseded_at_utc IS NULL" in query for query in rating_queries)
    assert any("'SKIPPED'" in query for query in calls)
    engagement_rating = next(
        query for query in calls
        if "SUBMITTED" in query and "r.value" not in query
    )
    assert "superseded_at_utc IS NULL" in engagement_rating
    assert any("'CLICKED'" in query for query in calls)


def test_engagement_includes_skipped_without_treating_it_as_positive(monkeypatch):
    calls = []

    class EngagementSession(Session):
        def run(self, query, **params):
            calls.append(query)
            if "e.event_type IN" in query:
                if "'CLICKED'" in query:
                    return Result({"ids": ["skipped-title", "clicked-title"]})
                return Result({"ids": ["skipped-title"]})
            return Result({"ids": []})

    monkeypatch.setattr(
        graph, "_driver_session", lambda: EngagementSession(calls)
    )
    assert graph.engagement_title_ids("u") == {"skipped-title", "clicked-title"}
    assert any("'SKIPPED'" in query for query in calls)
    assert any("'CLICKED'" in query for query in calls)
