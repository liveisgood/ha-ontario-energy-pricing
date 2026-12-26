"""Tests for the IESO Predispatch/Day-Ahead forecast client.

Covers three areas:
1. Multi-block re-verification: the December audit claimed only the
   first EquipmentRequested-style block was parsed. The rewritten
   parser scans every HourlyPriceComponents element, so payloads with
   multiple sibling containers must parse fully (characterization).
2. Malformed/empty feeds surface as IESOPredispatchError (explicit
   unavailable) instead of parsing into a plausible-zero empty result.
3. Behavioral coverage of the selection helpers and dataclass guards.
"""

from __future__ import annotations

from datetime import datetime
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest

from custom_components.ontario_energy_pricing import ieso_http
from custom_components.ontario_energy_pricing.exceptions import (
    IESOPredispatchError,
)
from custom_components.ontario_energy_pricing.ieso_predispatch import (
    IESOForecastData,
    IESOForecastHour,
    IESOPredispatchClient,
    select_next_cheapest_hours,
    upcoming_forecast_hours,
)

NS = 'xmlns="http://www.ieso.ca/schema"'


def _hour_block(
    hour: int | str,
    zonal: str | None,
    *,
    loss: str | None = "0.0",
    congestion: str | None = "0.0",
    flag: str | None = None,
) -> str:
    """Build one HourlyPriceComponents row from raw text values."""
    parts = [f"<PricingHour>{hour}</PricingHour>"]
    if zonal is not None:
        parts.append(f"<ZonalPrice>{zonal}</ZonalPrice>")
    if loss is not None:
        parts.append(f"<LossPriceCapped>{loss}</LossPriceCapped>")
    if congestion is not None:
        parts.append(f"<CongestionPriceCapped>{congestion}</CongestionPriceCapped>")
    if flag is not None:
        parts.append(f"<Flag>{flag}</Flag>")
    return "<HourlyPriceComponents>" + "".join(parts) + "</HourlyPriceComponents>"


def _doc(body: str, *, created_at: str = "2026-06-14T08:01:25") -> str:
    """Wrap body rows in a valid Predispatch document header."""
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f"<Document {NS}>\n"
        f"<DocHeader><CreatedAt>{created_at}</CreatedAt></DocHeader>\n"
        "<DocBody>\n"
        "<DeliveryDate>2026-06-14</DeliveryDate>\n"
        f"{body}\n"
        "</DocBody>\n"
        "</Document>"
    )


class FakeResponse:
    """Minimal aiohttp response async context manager."""

    def __init__(self, text: str) -> None:
        self._text = text
        self.status = 200
        self.headers: dict = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return None

    def raise_for_status(self) -> None:
        return None

    async def text(self) -> str:
        return self._text


class FakeSession:
    """Session whose get() pops recorded outcomes in order."""

    def __init__(self, outcomes: list) -> None:
        self._outcomes = list(outcomes)
        self.calls = 0

    def get(self, url: str, **kwargs):
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _client() -> IESOPredispatchClient:
    """Client instance for direct _parse_forecast_xml calls."""
    return IESOPredispatchClient(session=MagicMock())


class TestMultiBlockParsing:
    """Re-verification of the December audit finding.

    The old parser only consumed the first EquipmentRequested-style
    block. The current parser iterates every HourlyPriceComponents
    element anywhere in the document, so multi-container payloads
    must parse fully and remain sorted by hour.
    """

    def test_multi_container_payload_parses_fully(self) -> None:
        """Rows spread across two sibling containers all parse."""
        section_a = (
            "<ReportSectionA>"
            + "".join([_hour_block(h, f"{h}.5") for h in (3, 1, 2)])
            + "</ReportSectionA>"
        )
        section_b = (
            "<ReportSectionB>"
            + "".join([_hour_block(h, f"{h}0.25") for h in (5, 4)])
            + "</ReportSectionB>"
        )
        data = _client()._parse_forecast_xml(_doc(section_a + section_b), "predispatch")

        assert [h.hour for h in data.hours] == [1, 2, 3, 4, 5]
        assert data.hours[0].zonal_price_mwh == pytest.approx(1.5)
        assert data.hours[3].zonal_price_mwh == pytest.approx(40.25)
        assert data.hours[4].zonal_price_mwh == pytest.approx(50.25)

    def test_flat_multi_row_payload_parses_every_row(self) -> None:
        """A full 24-row feed parses end to end."""
        body = "".join(_hour_block(h, "30.0") for h in range(1, 25))
        data = _client()._parse_forecast_xml(_doc(body), "predispatch")

        assert len(data.hours) == 24
        assert [h.hour for h in data.hours] == list(range(1, 25))
        assert data.delivery_date == "2026-06-14"
        assert data.created_at == datetime(2026, 6, 14, 8, 1, 25)

    def test_duplicate_hours_are_all_retained_and_sorted(self) -> None:
        """Duplicate hour rows are not dropped; ordering stays stable."""
        body = _hour_block(7, "10.0") + _hour_block(2, "20.0") + _hour_block(7, "99.0")
        data = _client()._parse_forecast_xml(_doc(body), "predispatch")

        assert [h.hour for h in data.hours] == [2, 7, 7]


class TestFieldDefaults:
    """Optional components default when the zonal price is present."""

    def test_missing_loss_congestion_flag_defaults(self) -> None:
        """Missing optional elements do not fabricate beyond defaults."""
        body = _hour_block(1, "31.58", loss=None, congestion=None, flag=None)
        data = _client()._parse_forecast_xml(_doc(body), "predispatch")

        hour = data.hours[0]
        assert hour.zonal_price_mwh == 31.58
        assert hour.loss_price_mwh == 0.0
        assert hour.congestion_price_mwh == 0.0
        assert hour.flag == ""

    def test_zonal_to_kwh_conversion_rounded(self) -> None:
        """$/MWh / 10 with 4-decimal rounding."""
        body = _hour_block(1, "31.58", flag="DSO-RD")
        data = _client()._parse_forecast_xml(_doc(body), "predispatch")

        assert data.hours[0].zonal_price_kwh == 3.158
        assert data.hours[0].flag == "DSO-RD"

    def test_negative_prices_parse(self) -> None:
        """Negative zonal prices are legitimate and preserved."""
        body = _hour_block(1, "-2.75", loss="-0.5", congestion="-1.25")
        data = _client()._parse_forecast_xml(_doc(body), "predispatch")

        assert data.hours[0].zonal_price_mwh == -2.75
        assert data.hours[0].loss_price_mwh == -0.5

    def test_malformed_rows_are_skipped_not_zero_filled(self) -> None:
        """Rows without a usable zonal price are dropped entirely."""
        good = _hour_block(2, "40.0")
        no_zonal = _hour_block(3, None)
        blank_zonal = _hour_block(4, "  ")
        bad_hour = _hour_block("abc", "10.0")
        bad_price = _hour_block(6, "not-a-number")
        data = _client()._parse_forecast_xml(
            _doc(good + no_zonal + blank_zonal + bad_hour + bad_price), "predispatch"
        )

        assert [h.hour for h in data.hours] == [2]


class TestUnavailableFeeds:
    """Malformed or empty feeds raise instead of yielding fake zeros.

    The coordinator keeps last-known data on these errors, so an
    explicit raise is the only safe signal for a truncated payload.
    """

    def test_header_only_feed_raises_unavailable(self) -> None:
        """A feed with zero hourly rows must not parse to empty data."""
        with pytest.raises(IESOPredispatchError, match="no usable hourly"):
            _client()._parse_forecast_xml(_doc(""), "predispatch")

    def test_all_rows_malformed_raises_unavailable(self) -> None:
        """Every row unparseable is an unavailable feed, not zeros."""
        body = _hour_block(1, None) + _hour_block(2, "")
        with pytest.raises(IESOPredispatchError, match="no usable hourly"):
            _client()._parse_forecast_xml(_doc(body), "predispatch")

    def test_invalid_created_at_raises_typed_error(self) -> None:
        """A malformed CreatedAt is wrapped, never a raw ValueError."""
        body = _hour_block(1, "30.0")
        with pytest.raises(IESOPredispatchError, match="CreatedAt"):
            _client()._parse_forecast_xml(
                _doc(body, created_at="not-a-time"), "predispatch"
            )

    def test_missing_header_elements_raise(self) -> None:
        """Missing DeliveryDate/CreatedAt stay hard failures."""
        doc = (
            f'<?xml version="1.0" encoding="UTF-8"?>\n'
            f"<Document {NS}>\n"
            "<DocHeader><CreatedAt>2026-06-14T08:01:25</CreatedAt></DocHeader>\n"
            "<DocBody></DocBody>\n"
            "</Document>"
        )
        with pytest.raises(IESOPredispatchError, match="Required header"):
            _client()._parse_forecast_xml(doc, "day-ahead")

    def test_invalid_xml_raises(self) -> None:
        """Broken XML is reported per feed name."""
        with pytest.raises(IESOPredispatchError, match="Invalid XML from day-ahead"):
            _client()._parse_forecast_xml("<broken>", "day-ahead")


class TestFetchPaths:
    """Async fetch behavior through the shared HTTP helper."""

    @pytest.mark.asyncio
    async def test_fetch_success_parses_feed(self) -> None:
        """async_get_predispatch returns parsed data on 200."""
        body = "".join(_hour_block(h, "25.0") for h in range(1, 25))
        session = FakeSession([FakeResponse(_doc(body))])
        client = IESOPredispatchClient(session=session)  # type: ignore[arg-type]

        data = await client.async_get_predispatch()

        assert len(data.hours) == 24
        assert session.calls == 1

    @pytest.mark.asyncio
    async def test_fetch_failure_wrapped_with_detail(self, monkeypatch) -> None:
        """Transport errors become IESOPredispatchError with class detail."""
        sleep = AsyncMock()
        monkeypatch.setattr(ieso_http.asyncio, "sleep", sleep)
        session = FakeSession(
            [
                aiohttp.ClientConnectionError("reset"),
                ConnectionResetError("gone"),
                TimeoutError("timed out"),
            ]
        )
        client = IESOPredispatchClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(IESOPredispatchError) as exc_info:
            await client.async_get_predispatch()

        assert "Failed to fetch IESO forecast" in str(exc_info.value)
        assert "TimeoutError" in str(exc_info.value)
        assert session.calls == 3  # bounded retry: 3 total attempts
        assert sleep.await_count == 2

    @pytest.mark.asyncio
    async def test_day_ahead_parse_error_degrades_to_none(self) -> None:
        """A malformed day-ahead report degrades to None, not zeros."""
        session = FakeSession([FakeResponse("<broken>")])
        client = IESOPredispatchClient(session=session)  # type: ignore[arg-type]

        result = await client.async_get_day_ahead()

        assert result is None


class TestSelectionHelpers:
    """Behavioral coverage of cutoff and cheapest-hour selection."""

    @staticmethod
    def _forecast(date: str, prices: dict[int, float]) -> IESOForecastData:
        hours = [
            IESOForecastHour(
                hour=h,
                zonal_price_mwh=price,
                zonal_price_kwh=price / 10,
                loss_price_mwh=0.0,
                congestion_price_mwh=0.0,
                flag="",
            )
            for h, price in prices.items()
        ]
        return IESOForecastData(
            delivery_date=date, created_at=datetime(2026, 6, 14), hours=hours
        )

    def test_upcoming_forecast_cutoff_semantics(self) -> None:
        """Earlier dates drop; cutoff-day hours >= cutoff survive."""
        today = self._forecast("2026-06-14", {13: 10.0, 14: 20.0})
        later = self._forecast("2026-06-15", {1: 5.0})
        past = self._forecast("2026-06-13", {24: 1.0})

        assert [r.hour for r in upcoming_forecast_hours(today, "2026-06-14", 14)] == [
            14
        ]
        assert [r.hour for r in upcoming_forecast_hours(later, "2026-06-14", 14)] == [1]
        assert upcoming_forecast_hours(past, "2026-06-14", 14) == []

    def test_select_next_cheapest_orders_and_breaks_ties(self) -> None:
        """Cheapest first; ties break by earlier date then lower hour."""
        # Cutoff keeps hour >= 15, so 16/17 today and 2 tomorrow remain.
        today = self._forecast("2026-06-14", {16: 10.0, 17: 20.0})
        tomorrow = self._forecast("2026-06-15", {2: 10.0})

        selected = select_next_cheapest_hours([today, tomorrow], 3, "2026-06-14", 15)

        # Selection ranks cheapest-first (ties: earlier date, lower hour)...
        assert [(r.delivery_date, r.hour) for r in selected] == [
            ("2026-06-14", 16),
            ("2026-06-14", 17),
            ("2026-06-15", 2),
        ]

        # ...and with a single slot the 10.0 tie goes to the earlier date.
        single = select_next_cheapest_hours([today, tomorrow], 1, "2026-06-14", 15)
        assert [(r.delivery_date, r.hour) for r in single] == [("2026-06-14", 16)]

    def test_select_fewer_candidates_than_requested(self) -> None:
        """Result may be shorter than num_hours."""
        today = self._forecast("2026-06-14", {20: 12.0, 21: 13.0})
        selected = select_next_cheapest_hours([today], 5, "2026-06-14", 20)
        assert len(selected) == 2

    def test_select_nonpositive_num_returns_empty(self) -> None:
        """num_hours < 1 selects nothing."""
        today = self._forecast("2026-06-14", {20: 12.0})
        assert select_next_cheapest_hours([today], 0, "2026-06-14", 20) == []


class TestDataclassGuards:
    """Aggregation guards on hand-built (possibly empty) forecasts."""

    def test_empty_forecast_guards(self) -> None:
        """Empty forecasts report guarded aggregates, never fake minima."""
        empty = IESOForecastData(
            delivery_date="2026-06-14", created_at=datetime(2026, 6, 14)
        )

        assert empty.average_price_mwh == 0.0
        assert empty.average_price_kwh == 0.0
        assert empty.min_price_hour is None
        assert empty.max_price_hour is None
        assert empty.cheapest_hours(4) == set()
        assert empty.is_in_cheapest_hours(5, 4) is False

    def test_cheapest_hours_window_and_bounds(self) -> None:
        """Windows larger than the day clamp to available hours."""
        forecast = TestSelectionHelpers._forecast(
            "2026-06-14", {1: 5.0, 2: 1.0, 3: 3.0}
        )

        assert forecast.cheapest_hours(2) == {2, 3}
        assert forecast.cheapest_hours(99) == {1, 2, 3}
        assert forecast.cheapest_hours(0) == set()
        assert forecast.is_in_cheapest_hours(2, 1) is True
        assert forecast.min_price_hour.hour == 2
        assert forecast.max_price_hour.hour == 1


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
