"""Shared HTTP helpers for IESO clients.

Centralizes bounded retry with short exponential backoff for transient
network failures so every IESO feed client behaves consistently.
"""

from __future__ import annotations

import asyncio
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
    """
    attempts = max(1, max_attempts)
    request_kwargs: dict[str, Any] = {}
    if timeout is not None:
        request_kwargs["timeout"] = timeout
    if headers is not None:
        request_kwargs["headers"] = headers

    async def _do_request() -> str:
        async with session.get(url, **request_kwargs) as response:
            response.raise_for_status()
            return await response.text()

    for attempt in range(attempts):
        try:
            if total_timeout is not None:
                async with asyncio.timeout(total_timeout):
                    return await _do_request()
            return await _do_request()
        except Exception as err:
            if attempt >= attempts - 1 or not is_transient_error(err):
                raise
            await asyncio.sleep(backoff_base * (2 ** attempt))
    raise RuntimeError("unreachable")  # pragma: no cover
