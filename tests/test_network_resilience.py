"""Tests for transient-error resilience and exception hygiene."""

from __future__ import annotations

import logging
from typing import ClassVar
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.ontario_energy_pricing import ieso_http
from custom_components.ontario_energy_pricing.coordinator import _unwrap
from custom_components.ontario_energy_pricing.exceptions import (
    IESOLMPError,
    IESOPredispatchError,
    OntarioEnergyPricingError,
)
from custom_components.ontario_energy_pricing.ieso_lmp import IESOLMPClient
from custom_components.ontario_energy_pricing.ieso_predispatch import (
    IESOPredispatchClient,
)
from custom_components.ontario_energy_pricing.ieso_predispatch import (
    IESOPredispatchError as PredispatchModuleError,
)
from custom_components.ontario_energy_pricing.ieso_tx_limits import IESOTxLimitsClient

SAMPLE_LMP_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema">
  <DocHeader>
    <CreatedAt>2026-04-12T13:22:48</CreatedAt>
  </DocHeader>
  <DocBody>
    <DELIVERYDATE>2026-04-12</DELIVERYDATE>
    <DELIVERYHOUR>14</DELIVERYHOUR>
    <ZonalPrices>
      <TransactionZone>
        <ZoneName>TORONTO:HUB</ZoneName>
        <IntervalPrice>
          <Interval>1</Interval>
          <ZonalPrice>50.00</ZonalPrice>
          <FlagNo>0</FlagNo>
        </IntervalPrice>
      </TransactionZone>
    </ZonalPrices>
  </DocBody>
</Document>"""


class FakeResponse:
    """Minimal aiohttp response async context manager."""

    def __init__(
        self, text: str, *, status: int = 200, headers: dict | None = None
    ) -> None:
        self._text = text
        self.status = status
        self.headers = headers if headers is not None else {}
        self.text_calls = 0

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return None

    def raise_for_status(self) -> None:
        return None

    async def text(self) -> str:
        self.text_calls += 1
        return self._text


class FakeSession:
    """Session whose get() pops recorded outcomes in order."""

    def __init__(self, outcomes: list) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0
        self.last_url: str | None = None
        self.last_kwargs: dict = {}

    def get(self, url: str, **kwargs):
        self.calls += 1
        self.last_url = url
        self.last_kwargs = kwargs
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _response_error(status: int, message: str = "error") -> aiohttp.ClientResponseError:
    """Build a realistic ClientResponseError with a status code."""
    return aiohttp.ClientResponseError(MagicMock(), (), status=status, message=message)


def _patch_sleep(monkeypatch) -> AsyncMock:
    """Replace asyncio.sleep so retry backoff does not slow tests."""
    sleep = AsyncMock()
    monkeypatch.setattr(ieso_http.asyncio, "sleep", sleep)
    return sleep


class TestTransientRetry:
    """Bounded retry behavior of the shared IESO HTTP helper."""

    @pytest.mark.asyncio
    async def test_retries_transient_errors_then_succeeds(self, monkeypatch) -> None:
        """Two transient failures are retried; the third attempt succeeds."""
        sleep = _patch_sleep(monkeypatch)
        session = FakeSession(
            [
                aiohttp.ClientConnectionError("connection lost"),
                TimeoutError(),
                FakeResponse(SAMPLE_LMP_XML),
            ]
        )
        client = IESOLMPClient(session=session)  # type: ignore[arg-type]

        result = await client.async_get_current_lmp()

        assert result.delivery_date == "2026-04-12"
        assert session.calls == 3
        delays = [call.args[0] for call in sleep.await_args_list]
        assert delays == [1.0, 2.0]

    @pytest.mark.asyncio
    async def test_retries_oserror_connection_reset(self, monkeypatch) -> None:
        """OSError connection resets are treated as transient and retried."""
        sleep = _patch_sleep(monkeypatch)
        session = FakeSession(
            [
                ConnectionResetError("connection reset by peer"),
                FakeResponse(SAMPLE_LMP_XML),
            ]
        )
        client = IESOLMPClient(session=session)  # type: ignore[arg-type]

        result = await client.async_get_current_lmp()

        assert result.delivery_date == "2026-04-12"
        assert session.calls == 2
        assert [call.args[0] for call in sleep.await_args_list] == [1.0]

    @pytest.mark.asyncio
    async def test_gives_up_after_three_attempts(self, monkeypatch) -> None:
        """Persistent transient failures stop after 3 total attempts."""
        sleep = _patch_sleep(monkeypatch)
        session = FakeSession(
            [
                _response_error(503, "Service Unavailable"),
                _response_error(503, "Service Unavailable"),
                _response_error(503, "Service Unavailable"),
                FakeResponse(SAMPLE_LMP_XML),
            ]
        )
        client = IESOLMPClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(IESOLMPError) as exc_info:
            await client.async_get_current_lmp()

        assert session.calls == 3
        assert [call.args[0] for call in sleep.await_args_list] == [1.0, 2.0]
        assert "ClientResponseError" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_no_retry_on_http_4xx(self, monkeypatch) -> None:
        """HTTP 4xx responses are permanent errors and are never retried."""
        sleep = _patch_sleep(monkeypatch)
        session = FakeSession(
            [_response_error(404, "Not Found"), FakeResponse(SAMPLE_LMP_XML)]
        )
        client = IESOLMPClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(IESOLMPError) as exc_info:
            await client.async_get_current_lmp()

        assert session.calls == 1
        assert sleep.await_count == 0
        assert isinstance(exc_info.value.__cause__, aiohttp.ClientResponseError)
        assert "ClientResponseError" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_predispatch_day_ahead_returns_none_on_4xx(self, monkeypatch) -> None:
        """Day-ahead 4xx (report not ready) is not retried and degrades to None."""
        sleep = _patch_sleep(monkeypatch)
        session = FakeSession([_response_error(404, "Not Found")])
        client = IESOPredispatchClient(session=session)  # type: ignore[arg-type]

        result = await client.async_get_day_ahead()

        assert result is None
        assert session.calls == 1
        assert sleep.await_count == 0


class TestTxLimitsFeedFailures:
    """Failures in either TxLimits feed must not become an empty limit set."""

    @pytest.mark.asyncio
    async def test_fetch_raises_after_retries_when_a_feed_fails(
        self, monkeypatch
    ) -> None:
        """Exhaust retries, then let the network error propagate."""
        sleep = _patch_sleep(monkeypatch)
        session = FakeSession([ConnectionResetError("connection reset by peer")] * 6)
        client = IESOTxLimitsClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(ConnectionResetError):
            await client.fetch()

        assert session.calls == 3
        assert sleep.await_count == 2

    @pytest.mark.asyncio
    async def test_fetch_raises_when_a_feed_is_malformed(self) -> None:
        """A malformed feed is not silently treated as zero active limits."""
        session = FakeSession([FakeResponse("not XML"), FakeResponse("not XML")])
        client = IESOTxLimitsClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(IESOPredispatchError):
            await client.fetch()

        assert session.calls == 1


class TestExceptionUnification:
    """IESOPredispatchError is one shared class from exceptions.py."""

    def test_predispatch_module_uses_shared_exception_class(self) -> None:
        """ieso_predispatch must not define a duplicate error class."""
        assert PredispatchModuleError is IESOPredispatchError
        assert issubclass(IESOPredispatchError, OntarioEnergyPricingError)

    @pytest.mark.asyncio
    async def test_predispatch_fetch_raises_shared_error(self, monkeypatch) -> None:
        """Predispatch fetch errors are catchable as the shared class."""
        sleep = _patch_sleep(monkeypatch)
        session = FakeSession(
            [
                aiohttp.ClientConnectionError("down"),
                aiohttp.ClientConnectionError("down"),
                aiohttp.ClientConnectionError("down"),
            ]
        )
        client = IESOPredispatchClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(IESOPredispatchError) as exc_info:
            await client.async_get_predispatch()

        assert session.calls == 3
        assert "Failed to fetch IESO forecast" in str(exc_info.value)
        assert "ClientConnectionError" in str(exc_info.value)
        assert sleep.await_count == 2


class TestErrorDescriptions:
    """Fetch error messages include the exception class name."""

    def test_describe_error_includes_class_name(self) -> None:
        """Empty-message errors still produce a diagnosable description."""
        assert ieso_http.describe_error(TimeoutError()) == "TimeoutError"
        assert ieso_http.describe_error(aiohttp.ClientError()) == "ClientError"
        assert (
            ieso_http.describe_error(aiohttp.ClientError("boom")) == "ClientError: boom"
        )

    @pytest.mark.asyncio
    async def test_empty_message_fetch_error_is_not_blank(self, monkeypatch) -> None:
        """A bare TimeoutError does not produce a blank error detail."""
        _patch_sleep(monkeypatch)
        session = FakeSession([TimeoutError(), TimeoutError(), TimeoutError()])
        client = IESOLMPClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(IESOLMPError) as exc_info:
            await client.async_get_current_lmp()

        message = str(exc_info.value)
        assert message == "Failed to fetch IESO LMP: TimeoutError"

    def test_unwrap_logs_exception_class_for_empty_message(self, caplog) -> None:
        """Coordinator degradation logs include the exception class name."""
        with caplog.at_level(logging.WARNING):
            assert _unwrap(RuntimeError(), "test feed") is None
            assert _unwrap(IESOPredispatchError(""), "other feed") is None

        messages = [record.getMessage() for record in caplog.records]
        assert any(
            "Unexpected error fetching IESO test feed: RuntimeError" == m
            for m in messages
        )
        assert any(
            "Failed to fetch IESO other feed: IESOPredispatchError" == m
            for m in messages
        )


class TestUnwrapRetention:
    """Optional feed failures keep the previous value."""

    def test_unwrap_retains_previous_value_on_failure(self, caplog) -> None:
        """A failed supplementary feed keeps the last known value."""
        previous = object()
        with caplog.at_level(logging.WARNING):
            result = _unwrap(
                ConnectionResetError("connection reset by peer"),
                "test feed",
                previous=previous,
            )
        assert result is previous
        assert any(
            "keeping last known data" in record.getMessage()
            for record in caplog.records
        )

    def test_unwrap_retains_previous_on_none_result(self) -> None:
        """A best-effort feed returning None keeps the last known value."""
        previous = object()
        assert _unwrap(None, "test feed", previous=previous) is previous
        assert _unwrap(None, "test feed") is None


class TestTransientClassification:
    """is_transient_error classifies retryable versus permanent errors."""

    @pytest.mark.parametrize(
        ("err", "expected"),
        [
            (_response_error(400, "Bad Request"), False),
            (_response_error(404, "Not Found"), False),
            (_response_error(429, "Too Many Requests"), False),
            (_response_error(500, "Server Error"), True),
            (_response_error(503, "Unavailable"), True),
            (aiohttp.ClientConnectionError("reset"), True),
            (TimeoutError(), True),
            (ConnectionResetError("reset"), True),
            (ValueError("bad"), False),
        ],
    )
    def test_is_transient_error(self, err, expected: bool) -> None:
        """4xx is permanent; 5xx and network/OS errors are transient."""
        assert ieso_http.is_transient_error(err) is expected


class TestCoordinatorClientGuard:
    """Coordinator guards missing clients with UpdateFailed instead of assert."""

    @pytest.mark.asyncio
    async def test_missing_clients_raise_update_failed(self, mock_hass) -> None:
        """Uninitialized coordinator raises UpdateFailed, not AssertionError."""
        from homeassistant.helpers.update_coordinator import UpdateFailed

        from custom_components.ontario_energy_pricing.coordinator import (
            OntarioEnergyPricingCoordinator,
        )

        entry = MagicMock()
        entry.entry_id = "test_entry"
        entry.title = "Test Ontario Energy Pricing"
        coord = OntarioEnergyPricingCoordinator(mock_hass, entry, 1.45)

        with pytest.raises(UpdateFailed):
            await coord._async_update_data()


class TestConditionalGet:
    """fetch_text sends ETag/Last-Modified validators and honours 304."""

    URL = "https://reports-public.ieso.ca/public/feed.xml"
    VALIDATORS: ClassVar[dict[str, str]] = {
        "ETag": 'W/"v1"',
        "Last-Modified": "Sat, 12 Apr 2026 13:00:00 GMT",
    }

    @pytest.mark.asyncio
    async def test_first_fetch_has_no_conditional_headers_and_caches_validators(
        self,
    ) -> None:
        """The initial request carries no validators; they are cached after 200."""
        session = FakeSession(
            [FakeResponse(SAMPLE_LMP_XML, headers=dict(self.VALIDATORS))]
        )

        result = await ieso_http.fetch_text(session, self.URL)

        assert result == SAMPLE_LMP_XML
        sent = session.last_kwargs.get("headers") or {}
        assert "If-None-Match" not in sent
        assert "If-Modified-Since" not in sent
        # Validators must now be cached for this session+URL pair.
        cache = ieso_http._conditional_cache_for(session)
        assert cache[self.URL][0] == 'W/"v1"'
        assert cache[self.URL][1] == "Sat, 12 Apr 2026 13:00:00 GMT"

    @pytest.mark.asyncio
    async def test_304_returns_cached_body_without_reading_response(self) -> None:
        """A 304 reuses the cached body; response.text() is never called."""
        first = FakeResponse(SAMPLE_LMP_XML, headers=dict(self.VALIDATORS))
        not_modified = FakeResponse("", status=304)
        session = FakeSession([first, not_modified])

        await ieso_http.fetch_text(session, self.URL)
        result = await ieso_http.fetch_text(session, self.URL)

        assert result == SAMPLE_LMP_XML
        assert not_modified.text_calls == 0
        sent = session.last_kwargs.get("headers") or {}
        assert sent["If-None-Match"] == 'W/"v1"'
        assert sent["If-Modified-Since"] == "Sat, 12 Apr 2026 13:00:00 GMT"

    @pytest.mark.asyncio
    async def test_refreshed_etag_replaces_cached_validator(self) -> None:
        """A fresh 200 with a new ETag updates the cached validator pair."""
        v1 = FakeResponse("<a/>", headers={"ETag": 'W/"v1"'})
        v2 = FakeResponse("<ab/>", headers={"ETag": 'W/"v2"'})
        not_modified = FakeResponse("", status=304)
        session = FakeSession([v1, v2, not_modified])

        await ieso_http.fetch_text(session, self.URL)
        result = await ieso_http.fetch_text(session, self.URL)
        assert result == "<ab/>"
        result304 = await ieso_http.fetch_text(session, self.URL)
        assert result304 == "<ab/>"
        sent = session.last_kwargs.get("headers") or {}
        assert sent["If-None-Match"] == 'W/"v2"'

    @pytest.mark.asyncio
    async def test_last_modified_only_sends_if_modified_since(self) -> None:
        """Without an ETag only If-Modified-Since is sent."""
        lm = FakeResponse(
            "<a/>", headers={"Last-Modified": "Sat, 12 Apr 2026 13:00:00 GMT"}
        )
        session = FakeSession([lm, FakeResponse("", status=304)])

        await ieso_http.fetch_text(session, self.URL)
        result = await ieso_http.fetch_text(session, self.URL)

        assert result == "<a/>"
        sent = session.last_kwargs.get("headers") or {}
        assert "If-None-Match" not in sent
        assert sent["If-Modified-Since"] == "Sat, 12 Apr 2026 13:00:00 GMT"

    @pytest.mark.asyncio
    async def test_separate_sessions_do_not_share_validators(self) -> None:
        """The validator cache is per session, so a new session starts clean."""
        session_a = FakeSession([FakeResponse("<a/>", headers=dict(self.VALIDATORS))])
        session_b = FakeSession([FakeResponse("<b/>")])

        await ieso_http.fetch_text(session_a, self.URL)
        await ieso_http.fetch_text(session_b, self.URL)

        sent = session_b.last_kwargs.get("headers") or {}
        assert "If-None-Match" not in sent
        assert "If-Modified-Since" not in sent

    @pytest.mark.asyncio
    async def test_conditional_request_still_retries_transient_errors(
        self, monkeypatch
    ) -> None:
        """Retry/backoff keeps working on the conditional path."""
        sleep = _patch_sleep(monkeypatch)
        first = FakeResponse(SAMPLE_LMP_XML, headers=dict(self.VALIDATORS))
        session = FakeSession(
            [
                first,
                aiohttp.ClientConnectionError("connection lost"),
                FakeResponse("", status=304),
            ]
        )

        await ieso_http.fetch_text(session, self.URL)
        result = await ieso_http.fetch_text(session, self.URL)

        assert result == SAMPLE_LMP_XML
        assert session.calls == 3
        assert [call.args[0] for call in sleep.await_args_list] == [1.0]

    @pytest.mark.asyncio
    async def test_plain_response_without_validators_drops_stale_entry(self) -> None:
        """A 200 without validators clears the cached entry afterwards."""
        stale = FakeResponse("<a/>", headers={"ETag": 'W/"old"'})
        plain = FakeResponse("<b/>")
        session = FakeSession([stale, plain, FakeResponse("<c/>")])

        await ieso_http.fetch_text(session, self.URL)
        result = await ieso_http.fetch_text(session, self.URL)
        third = await ieso_http.fetch_text(session, self.URL)

        assert result == "<b/>"
        assert third == "<c/>"
        sent = session.last_kwargs.get("headers") or {}
        assert "If-None-Match" not in sent
