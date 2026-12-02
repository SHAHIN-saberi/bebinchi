"""HTTP surface tests: the pieces the API contract does not pin to a route.

Three behaviours are covered here because they decide what a client sees at
the edges of the route table, and each of them was observed failing during the
first end-to-end smoke run of the built app:

1. An unreachable graph must answer **503**, not a 500 with the generic
   internal-error sentence. A catalogue that is down is a temporary state the
   UI can retry; a 500 tells the user something broke permanently.
2. An unmatched `/api/…` path must answer the governed JSON body, because the
   SPA's error parser cannot read Django's HTML 404 page.
3. `/health/live` must stay 200 while `/health/ready` refuses, which is the
   whole point of having two probes (C-464).
"""

from __future__ import annotations

import pytest

from apps.api.catalog import repository


@pytest.fixture
def graph_down(monkeypatch):
    """Make every catalogue query raise `GraphUnavailable`."""

    def _fail(*args, **kwargs):
        raise repository.GraphUnavailable("smoke: neo4j unreachable")

    monkeypatch.setattr(repository, "count_titles", _fail)
    monkeypatch.setattr(repository, "list_titles", _fail)
    monkeypatch.setattr(repository, "get_title", _fail)


def test_title_list_without_graph_is_503_with_persian_detail(api, graph_down):
    response = api.get("/api/titles/")
    assert response.status_code == 503
    body = response.json()
    assert "کاتالوگ" in body["detail"]
    # The generic internal-error sentence would mean the exception escaped.
    assert "خطای داخلی" not in body["detail"]


def test_title_list_paging_is_accepted_before_the_graph_is_consulted(api, graph_down):
    """A malformed page is still the view's 400, not a graph error."""
    response = api.get("/api/titles/?page=0")
    assert response.status_code == 400


def test_title_detail_without_graph_is_503(api, graph_down):
    response = api.get("/api/titles/7d9d4a54-0000-4000-8000-000000000000/")
    assert response.status_code == 503
    assert "کاتالوگ" in response.json()["detail"]


def test_unknown_api_path_is_governed_json(api):
    response = api.get("/api/nope/")
    assert response.status_code == 404
    assert response["Content-Type"].startswith("application/json")
    assert response.json() == {"detail": "موردی پیدا نشد."}


def test_unknown_api_path_is_json_for_writes_too(api):
    api.prime_csrf()
    response = api.post("/api/nope/", {"x": 1})
    assert response.status_code == 404
    assert response.json() == {"detail": "موردی پیدا نشد."}


def test_unknown_title_id_is_not_a_route(api):
    """A non-UUID id cannot match the route; the answer is still JSON 404."""
    response = api.get("/api/titles/not-a-uuid/")
    assert response.status_code == 404
    assert response.json() == {"detail": "موردی پیدا نشد."}


def test_non_api_path_still_serves_the_spa_shell(api):
    response = api.get("/catalog")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("text/html")
    assert b'id="root"' in response.content


def test_live_is_200_while_ready_refuses_without_graph(api):
    """C-464: liveness answers, readiness names the missing component."""
    live = api.get("/health/live")
    assert live.status_code == 200
    assert live.json() == {"status": "live"}

    ready = api.get("/health/ready")
    assert ready.status_code == 503
    body = ready.json()
    assert body["status"] == "not_ready"
    assert body["reason"] in {"graph", "db", "maintenance"}


def test_health_bodies_carry_no_version_or_configuration(api):
    for path in ("/health/live", "/health/ready"):
        body = api.get(path).json()
        assert set(body) <= {"status", "reason"}
