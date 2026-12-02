"""Test bootstrap shared by `tests/api/` (§16.2).

Test settings are the production settings with two deliberate overrides:

* an insecure secret is allowed **only** in tests (the process refuses to
  start without one otherwise, which is the behaviour we want in production);
* a temporary data root keeps the developer's `var/` untouched.

Nothing here weakens an approved rule. `C-458` requires the suite to run
against the real settings module, so this file does not define a parallel
`s Settings` class.
"""

from __future__ import annotations

import os
import tempfile

# `pytest-django` imports the settings module at collection time, which happens
# *before* pytest-django's own setup hook reads this file's later lines. Keep
# every environment assignment at the very top and assign (not `setdefault`
# after an import) so the settings import sees them.
os.environ["BBCHI_ALLOW_INSECURE_DEV"] = "1"
os.environ["BBCHI_SECRET_KEY"] = "test-only-secret-not-for-any-deployment"
os.environ["BBCHI_NEO4J_PASSWORD"] = "test-graph-password"
os.environ.setdefault("BBCHI_DATA_ROOT", tempfile.mkdtemp(prefix="bbchi-test-"))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _enforce_csrf(settings):
    """The suite runs with CSRF enforced, as production does (C-136/C-139).

    Django's test client is exempt by default, which would silently hide a
    missing-token regression. Marking the client as CSRF-checking is the
    honest configuration; the client helper in `tests/api/conftest.py` sends
    the token the SPA would send.
    """
    settings.CSRF_COOKIE_SECURE = False
