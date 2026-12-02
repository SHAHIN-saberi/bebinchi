"""Shared fixtures for the API contract tests (§16.2)."""

from __future__ import annotations

import pytest
from django.test import Client


@pytest.fixture
def client():
    """A client that sends the CSRF token the SPA sends (C-136/C-139).

    `enforce_csrf_checks=True` is the production behaviour; leaving it off is
    the default in Django's test client and would let a missing-token
    regression pass unnoticed.
    """
    return Client(enforce_csrf_checks=True)


@pytest.fixture
def api(client):
    """The CSRF-carrying helper; `api.inner.force_login` bypasses CSRF."""

    """POST/PATCH/DELETE helper that fetches and attaches `X-CSRFToken`."""

    class Api:
        def __init__(self, inner: Client):
            self.inner = inner

        def _headers(self):
            token = self.inner.cookies.get("csrftoken")
            return {"HTTP_X_CSRFTOKEN": token.value} if token else {}

        def get(self, url, **kwargs):
            return self.inner.get(url, **kwargs)

        def post(self, url, data=None, **kwargs):
            # An upload is the one route that is not JSON (§16.9 C-198).
            if isinstance(data, dict) and any(hasattr(v, "read") for v in data.values()):
                return self.inner.post(url, data, **self._headers(), **kwargs)
            return self.inner.post(url, data, content_type="application/json",
                                   **self._headers(), **kwargs)

        def patch(self, url, data=None, **kwargs):
            return self.inner.patch(url, data, content_type="application/json",
                                    **self._headers(), **kwargs)

        def delete(self, url, **kwargs):
            return self.inner.delete(url, **self._headers(), **kwargs)

        def prime_csrf(self):
            """Load the SPA shell exactly as a browser does (C-139)."""
            return self.inner.get("/")

        def login(self, email, password):
            self.prime_csrf()
            return self.post("/api/auth/login/", {"email": email, "password": password})

    return Api(client)


@pytest.fixture
def graph(monkeypatch):
    """Route every repository call to an in-memory graph (see `fake_graph.py`)."""
    from apps.api.catalog import repository
    from apps.api.interactions import graph as interactions_graph
    from tests.api.fake_graph import FakeGraph

    fake = FakeGraph()

    for name in (
        "count_titles", "list_titles", "get_title", "titles_by_ids",
        "similar_titles",
    ):
        monkeypatch.setattr(repository, name, getattr(fake, name))

    monkeypatch.setattr(interactions_graph, "ensure_user_node", fake.ensure_user_node)
    monkeypatch.setattr(interactions_graph, "create_exposure", fake.create_exposure)
    monkeypatch.setattr(interactions_graph, "write_events", fake.write_events)
    monkeypatch.setattr(interactions_graph, "write_rating", fake.write_rating)
    monkeypatch.setattr(
        interactions_graph, "engagement_title_ids", fake.engagement_title_ids
    )
    return fake


@pytest.fixture
def user_factory(db):
    from apps.api.accounts.models import ROLE_ADMIN, ROLE_MODERATOR, ROLE_OPERATOR, User

    roles = {"admin": ROLE_ADMIN, "operator": ROLE_OPERATOR, "moderator": ROLE_MODERATOR}

    def make(role: str = "user", **extra):
        email = extra.pop("email", f"{role}-{User.objects.count()}@example.com")
        return User.objects.create_user(
            email=email, password="correct-horse-battery-9", role=roles.get(role, role),
            **extra,
        )

    return make
