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


def _scope_limit(scope: str, default: int,
                 limits: dict[str, int] | None) -> int:
    if limits is None:
        return int(default)
    kind = scope.split(":", 1)[0]
    return int(limits.get(kind, default))


def check_blocked(bucket: str, scopes: list[str], limit: int,
                  limits: dict[str, int] | None = None) -> None:
    """Raise `Throttled` if any scope is inside its block window.

    ``limits`` maps scope kinds (``email``/``ip``) to their configured
    thresholds.  The selected scope's threshold, not the request's first
    scope, is used in the headers when several blocks are active.
    """
    now = _now()
    active: list[tuple[int, int, float]] = []  # (reset_epoch, limit, expiry)
    for scope in scopes:
        block_key = _block_key(bucket, scope)
        expires_at = cache.get(block_key)
        if expires_at is not None and expires_at <= now:
            cache.delete(block_key)
            cache.delete(_hit_key(bucket, scope))
            expires_at = None
        if expires_at is not None:
            active.append((
                math.ceil(expires_at), _scope_limit(scope, limit, limits), expires_at,
            ))
    if active:
        reset_epoch, active_limit, expiry = max(active, key=lambda row: row[2])
        retry_after = max(1, math.ceil(expiry - now))
        raise Throttled(retry_after=retry_after, limit=active_limit,
                        reset_epoch=reset_epoch)


def register_failure(bucket: str, scopes: list[str], limit: int,
                     window_seconds: int,
                     limits: dict[str, int] | None = None) -> None:
    """Count one failed attempt and start each scope's own fixed block.

    An active block is left untouched, and an expired block clears its old
    rolling counter so the next attempt starts a fresh window (C-406–C-410).
    """
    now = _now()
    for scope in scopes:
        hit_key = _hit_key(bucket, scope)
        block_key = _block_key(bucket, scope)
        block_expiry = cache.get(block_key)
        if block_expiry is not None and block_expiry > now:
            continue
        if block_expiry is not None:
            cache.delete(block_key)
            cache.delete(hit_key)
        scope_limit = _scope_limit(scope, limit, limits)
        hits = cache.get(hit_key) or []
        hits = [t for t in hits if now - t < window_seconds]
        hits.append(now)
        cache.set(hit_key, hits, timeout=window_seconds + 1)
        if len(hits) >= scope_limit:
            cache.set(block_key, now + THROTTLE_BLOCK_SECONDS,
                      timeout=THROTTLE_BLOCK_SECONDS)
            # C-407/C-410: reset when the block expires, not at threshold.
            cache.delete(hit_key)


def clear(bucket: str, scopes: list[str]) -> None:
    """Successful login/registration clears the relevant counters (C-425/C-426)."""
    for scope in scopes:
        cache.delete(_hit_key(bucket, scope))
        cache.delete(_block_key(bucket, scope))


def seconds_until(epoch: int) -> int:
    return max(0, math.ceil(epoch - _now()))


def login_scopes(email_key: str, ip: str) -> list[str]:
    """Both the account/email and the source-IP scope apply (C-430/C-431)."""
    scopes = [f"ip:{ip}"]
    if email_key:
        scopes.append(f"email:{email_key}")
    return scopes
