"""Rate limiting for login and registration (§16.9, C-394–C-432).

The approved behaviour is not plain DRF throttling: the counter is
**rolling-window**, the block lasts a fixed 15 minutes from the moment the
threshold is crossed, further attempts during the block do not extend it, the
counter resets when the block expires, and a success clears the counter.

This module implements exactly that with the cache backend and returns the
approved 429 body and headers:

    Retry-After: <seconds, rounded up, 0 only after expiry>
    X-RateLimit-Limit / X-RateLimit-Remaining / X-RateLimit-Reset
    {"detail": "درخواست شما موقتاً محدود شده است. ..."}      (C-413/C-414)

Only the three legacy headers are sent, and only on 429 (C-423/C-424).
"""

from __future__ import annotations

import math
import time

from django.conf import settings
from django.core.cache import cache

from apps.api.common.errors import MSG_RATE_LIMITED

THROTTLE_BLOCK_SECONDS = 15 * 60           # C-405: fixed 15-minute block


class Throttled(Exception):
    """Raised when a request is blocked; carries the approved payload."""

    def __init__(self, retry_after: int, limit: int, reset_epoch: int):
        self.retry_after = retry_after
        self.limit = limit
        self.reset_epoch = reset_epoch
        super().__init__(MSG_RATE_LIMITED)

    def as_response(self, ResponseClass):
        headers = {
            "Retry-After": str(self.retry_after),
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": str(self.reset_epoch),
        }
        return ResponseClass({"detail": MSG_RATE_LIMITED}, status=429, headers=headers)


def _now() -> float:
    return time.time()


def _block_key(bucket: str, scope: str) -> str:
    return f"throttle:block:{bucket}:{scope}"


def _hit_key(bucket: str, scope: str) -> str:
    return f"throttle:hits:{bucket}:{scope}"


def check_blocked(bucket: str, scopes: list[str], limit: int) -> None:
    """Raise `Throttled` if any scope is inside its block window.

    When several scopes are blocked, the **latest expiry** wins and the
    headers describe that same throttle (C-415/C-418). `limit` is the
    threshold of the scope named by the request, which is the value C-422
    requires in `X-RateLimit-Limit`.
    """
    now = _now()
    active: list[tuple[int, int]] = []         # (reset_epoch, limit)
    for scope in scopes:
        expires_at = cache.get(_block_key(bucket, scope))
        if expires_at and expires_at > now:
            scope_limit = limit if scope.startswith("email:") else None
            active.append((math.ceil(expires_at), scope_limit or limit))
    if active:
        reset_epoch, active_limit = max(active, key=lambda pair: pair[0])
        retry_after = max(1, math.ceil(reset_epoch - now))
        raise Throttled(retry_after=retry_after, limit=active_limit,
                        reset_epoch=reset_epoch)


def register_failure(bucket: str, scopes: list[str], limit: int,
                     window_seconds: int) -> None:
    """Count one failed attempt and start the block when the threshold is hit.

    A block that is already active is left untouched (C-406/C-409): the
    expiry is never pushed forward by further attempts.
    """
    now = _now()
    for scope in scopes:
        hit_key = _hit_key(bucket, scope)
        hits = cache.get(hit_key) or []
        # Rolling window: drop attempts older than the window.
        hits = [t for t in hits if now - t < window_seconds]
        hits.append(now)
        cache.set(hit_key, hits, timeout=window_seconds + 1)
        if len(hits) >= limit:
            block_key = _block_key(bucket, scope)
            if not cache.get(block_key):
                cache.set(block_key, now + THROTTLE_BLOCK_SECONDS,
                          timeout=THROTTLE_BLOCK_SECONDS)
                # C-407/C-410: the counter resets when the block expires.
                cache.delete(hit_key)


def clear(bucket: str, scopes: list[str]) -> None:
    """Successful login/registration clears the relevant counters (C-425/C-426)."""
    for scope in scopes:
        cache.delete(_hit_key(bucket, scope))


def seconds_until(epoch: int) -> int:
    return max(0, math.ceil(epoch - _now()))


def login_scopes(email_key: str, ip: str) -> list[str]:
    """Both the account/email and the source-IP scope apply (C-430/C-431)."""
    scopes = [f"ip:{ip}"]
    if email_key:
        scopes.append(f"email:{email_key}")
    return scopes
