"""Retry policy per docs: backoff+jitter on 429/5xx, never on 4xx auth/validation."""
from __future__ import annotations

import random
import time
from typing import Callable, TypeVar

import httpx
import openai

T = TypeVar("T")

RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_RETRIES = 4
BASE_DELAY = 1.0
MAX_DELAY = 30.0


def _status_of(exc: Exception) -> int | None:
    if isinstance(exc, openai.APIStatusError):
        return exc.status_code
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code
    return None


def _retry_after(exc: Exception) -> float | None:
    headers = getattr(getattr(exc, "response", None), "headers", None)
    if not headers:
        return None
    for name in ("Retry-After", "X-RateLimit-Reset"):
        value = headers.get(name)
        if value:
            try:
                return min(float(value), MAX_DELAY)
            except ValueError:
                return None
    return None


# Transport-level faults (no HTTP status): connection resets, and crucially the
# mid-response "peer closed connection without sending complete message body
# (incomplete chunked read)" that the hosted router throws on long streams. The
# openai SDK surfaces these as APIConnectionError on the initial request, but a
# *streamed* read raises the raw httpx.TransportError (e.g. RemoteProtocolError)
# straight out of the iterator — so we must treat both as retryable.
RETRYABLE_TRANSPORT = (openai.APIConnectionError, httpx.TransportError)


def is_retryable(exc: Exception) -> bool:
    if isinstance(exc, RETRYABLE_TRANSPORT):
        return True
    return _status_of(exc) in RETRYABLE_STATUS


def with_retries(fn: Callable[[], T]) -> T:
    for attempt in range(MAX_RETRIES + 1):
        try:
            return fn()
        except (
            openai.APIStatusError,
            httpx.HTTPStatusError,
            *RETRYABLE_TRANSPORT,
        ) as exc:
            if not is_retryable(exc) or attempt == MAX_RETRIES:
                raise
            delay = _retry_after(exc) or min(BASE_DELAY * 2**attempt, MAX_DELAY)
            time.sleep(delay + random.uniform(0, delay / 2))
    raise RuntimeError("unreachable")
