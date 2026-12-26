"""Shared HTTP helpers for IESO clients.

Centralizes bounded retry with short exponential backoff for transient
network failures so every IESO feed client behaves consistently, and adds
conditional GET support (ETag / Last-Modified validators) so unchanged
IESO feeds answer ``304 Not Modified`` instead of resending payloads.
"""

from __future__ import annotations

import asyncio
import weakref
from collections.abc import Mapping
from typing import Any, Final

import aiohttp

# 3 total attempts: initial request + 2 retries.
DEFAULT_MAX_ATTEMPTS: Final = 3
# Exponential backoff delays: 1s, then 2s.
DEFAULT_BACKOFF_BASE: Final = 1.0

# Transient network failures worth retrying. ``aiohttp.ClientError`` covers
# connection failures and response status errors (we exclude HTTP 4xx below).
# ``asyncio.TimeoutError`` and ``OSError`` cover timeouts and connection
# resets/refusals.
TRANSIENT_ERRORS: Final = (aiohttp.ClientError, asyncio.TimeoutError, OSError)

# Conditional-GET state keyed by the HTTP session via weak references:
# ``{url: (etag, last_modified, body)}``. The cache lives and dies with the
# aiohttp session, so validators never leak across sessions or restarts,
# and only one cached body per URL is ever held in memory.
_ConditionalEntry = tuple[str | None, str | None, str]
_CONDITIONAL_CACHE: Final[
    weakref.WeakKeyDictionary[Any, dict[str, _ConditionalEntry]]
] = weakref.WeakKeyDictionary()


def _conditional_cache_for(session: Any) -> dict[str, _ConditionalEntry]:
    """Return (creating if needed) the validator cache for ``session``."""
    cache = _CONDITIONAL_CACHE.get(session)
    if cache is None:
        cache = {}
        try:
            _CONDITIONAL_CACHE[session] = cache
        except TypeError:
            # Session does not support weak references: fall back to an
            # ephemeral cache so conditional requests stay inactive.
            pass
    return cache


def is_transient_error(err: BaseException) -> bool:
    """Return True when ``err`` is a retryable transient network failure."""
    if isinstance(err, aiohttp.ClientResponseError):
        status = err.status
        # HTTP 4xx are client errors (bad request, not found, ...): never retry.
        if 400 <= status < 500:
            return False
    return isinstance(err, TRANSIENT_ERRORS)


def describe_error(err: BaseException) -> str:
    """Return a diagnosable error description that includes the exception class.

    Some aiohttp/timeout errors carry an empty message, which previously
    produced logs like ``Failed to fetch IESO LMP: `` with no detail. Always
    include the exception class name so those failures are diagnosable.
    """
    detail = str(err).strip()
    name = type(err).__name__
    if not detail:
        return name
    if name in detail:
        return detail
    return f"{name}: {detail}"


async def fetch_text(
    session: aiohttp.ClientSession,
    url: str,
    *,
    timeout: aiohttp.ClientTimeout | None = None,
    total_timeout: float | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    backoff_base: float = DEFAULT_BACKOFF_BASE,
    headers: dict[str, str] | None = None,
) -> str:
    """GET ``url`` and return the response text, retrying transient failures.

    Transient failures (``aiohttp.ClientError``, timeouts, ``OSError`` such as
    connection resets) are retried with exponential backoff up to
    ``max_attempts`` total attempts. Non-transient failures, including HTTP
    4xx responses, are raised immediately without retrying.

    ``timeout`` is passed through to ``session.get``; ``total_timeout`` wraps
    the whole request in ``asyncio.timeout``.

    Conditional GET: once a URL has answered with an ``ETag`` or
    ``Last-Modified`` header, later fetches of the same URL send them as
    ``If-None-Match`` / ``If-Modified-Since``. On ``304 Not Modified`` the
    cached body from the previous successful fetch is returned directly,
    so no payload is downloaded and ``response.text()`` is never called.
    Caller-supplied ``headers`` always win over the conditional ones.
    """
    attempts = max(1, max_attempts)
    cache = _conditional_cache_for(session)

    request_kwargs: dict[str, Any] = {}
    if timeout is not None:
        request_kwargs["timeout"] = timeout
    merged_headers: dict[str, str] = {}
    cached = cache.get(url)
    if cached is not None:
        etag, last_modified, _cached_body = cached
        if etag is not None:
            merged_headers["If-None-Match"] = etag
        if last_modified is not None:
            merged_headers["If-Modified-Since"] = last_modified
    if headers is not None:
        merged_headers.update(headers)
    if merged_headers:
        request_kwargs["headers"] = merged_headers

    async def _do_request() -> str:
        async with session.get(url, **request_kwargs) as response:
            if getattr(response, "status", 200) == 304:
                # Server confirmed the cached body is still current:
                # reuse it without downloading or reading any content.
                current = cache.get(url)
                if current is not None:
                    return current[2]
            response.raise_for_status()
            text = await response.text()
            # Only real header mappings are inspected: exotic mocks stay
            # untouched so they cannot misbehave, and aiohttp's CIMultiDict
            # (a Mapping) is covered.
            response_headers = getattr(response, "headers", None)
            if isinstance(response_headers, Mapping):
                next_etag = response_headers.get("ETag")
                next_last_modified = response_headers.get("Last-Modified")
                if not isinstance(next_etag, str):
                    next_etag = None
                if not isinstance(next_last_modified, str):
                    next_last_modified = None
                if next_etag is not None or next_last_modified is not None:
                    cache[url] = (next_etag, next_last_modified, text)
                else:
                    # No validators delivered: stop sending stale ones later.
                    cache.pop(url, None)
            return text

    for attempt in range(attempts):
        try:
            if total_timeout is not None:
                async with asyncio.timeout(total_timeout):
                    return await _do_request()
            return await _do_request()
        except Exception as err:
            if attempt >= attempts - 1 or not is_transient_error(err):
                raise
            await asyncio.sleep(backoff_base * (2**attempt))
    raise RuntimeError("unreachable")  # pragma: no cover
