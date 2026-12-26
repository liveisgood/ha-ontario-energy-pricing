"""Tests for IESO generator-output current-hour selection and staleness guard.

The GenOutputbyFuelHourly feed labels delivery hour H as covering the clock
hour interval [H-1, H). A local hour h is therefore served by delivery hour
h+1, and a snapshot whose <Day> is not the local today must be rejected so a
stale feed cannot masquerade as the current hour.

Parser-level tests below use fixture payloads: malformed rows are skipped,
missing Output/empty values never fabricate a plausible 0 MW, and typed
parse failures surface without double wrapping.
"""

from datetime import datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import aiohttp
import pytest

from custom_components.ontario_energy_pricing.exceptions import IESOPredispatchError
from custom_components.ontario_energy_pricing.ieso_gen_output import (
    FuelOutput,
    HourlyFuelOutput,
    IESOGenOutputClient,
    IESOGenOutputData,
)

TORONTO = ZoneInfo("America/Toronto")


def _full_day_data(date: datetime) -> IESOGenOutputData:
    """Generator-output snapshot dated *date* with every delivery hour filled."""
    data = IESOGenOutputData(date=date)
    for hour in range(1, 25):
        data.hours[hour] = HourlyFuelOutput(
            hour=hour,
            fuels={"GAS": FuelOutput(fuel_type="GAS", mw=float(hour * 100), quality=0)},
        )
    return data


class TestCurrentHourOutput:
    """TZ-aware delivery-hour mapping and stale-date rejection."""

    def test_local_hour_maps_to_ieso_hour_plus_one(self) -> None:
        """Local hour 13 is served by IESO delivery hour 14 ([13, 14))."""
        now = datetime(2026, 4, 12, 13, 30, tzinfo=TORONTO)
        output = _full_day_data(now).current_hour_output(now)
        assert output is not None
        assert output.hour == 14
        assert output.get_fuel("GAS") is not None
        assert output.get_fuel("GAS").mw == 1400.0

    def test_midnight_maps_to_ieso_hour_one(self) -> None:
        """Local hour 0 is served by IESO delivery hour 1 ([00, 01))."""
        now = datetime(2026, 4, 12, 0, 5, tzinfo=TORONTO)
        output = _full_day_data(now).current_hour_output(now)
        assert output is not None
        assert output.hour == 1

    def test_last_local_hour_maps_to_ieso_hour_24(self) -> None:
        """Local hour 23 is served by IESO delivery hour 24 ([23, 24))."""
        now = datetime(2026, 4, 12, 23, 59, tzinfo=TORONTO)
        output = _full_day_data(now).current_hour_output(now)
        assert output is not None
        assert output.hour == 24

    def test_stale_delivery_date_is_rejected(self) -> None:
        """A snapshot dated yesterday returns None instead of fake current data."""
        now = datetime(2026, 4, 12, 9, 0, tzinfo=TORONTO)
        stale = _full_day_data(datetime(2026, 4, 11, 0, 0, tzinfo=TORONTO))
        assert stale.current_hour_output(now) is None

    def test_future_delivery_date_is_rejected(self) -> None:
        """Tomorrow's snapshot is not yet authoritative for the current hour."""
        now = datetime(2026, 4, 12, 9, 0, tzinfo=TORONTO)
        future = _full_day_data(datetime(2026, 4, 13, 0, 0, tzinfo=TORONTO))
        assert future.current_hour_output(now) is None

    def test_naive_snapshot_date_matches_local_today(self) -> None:
        """Feed dates parsed naive (wall clock) still match the local date."""
        now = datetime(2026, 4, 12, 9, 0, tzinfo=TORONTO)
        data = _full_day_data(datetime(2026, 4, 12, 0, 0))  # naive fromisoformat
        output = data.current_hour_output(now)
        assert output is not None
        assert output.hour == 10

    def test_missing_hour_returns_none(self) -> None:
        """A same-day snapshot without the requested hour degrades to None."""
        now = datetime(2026, 4, 12, 13, 30, tzinfo=TORONTO)
        partial = IESOGenOutputData(date=now)
        partial.hours[10] = HourlyFuelOutput(hour=10)
        assert partial.current_hour_output(now) is None

    def test_current_hour_output_requires_reference_time(self) -> None:
        """The method no longer reads the naive wall clock implicitly."""
        with pytest.raises(TypeError):
            IESOGenOutputData(date=datetime(2026, 4, 12)).current_hour_output()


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


def _fuel_block(fuel: str, output: str | None, quality: str | None = "0") -> str:
    """Build one FuelTotal row from raw text values."""
    inner = ""
    if output is not None:
        qual = f"<OutputQuality>{quality}</OutputQuality>" if quality else ""
        inner = f"<Output>{output}</Output>{qual}"
    return (
        f"<FuelTotal><Fuel>{fuel}</Fuel><EnergyValue>{inner}</EnergyValue></FuelTotal>"
    )


def _hour_block(hour: str, fuels: str) -> str:
    """Build one HourlyData row."""
    return f"<HourlyData><Hour>{hour}</Hour>{fuels}</HourlyData>"


NO_DAY_DOC = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Document xmlns="http://www.ieso.ca/schema">\n'
    "  <DeliveryYear>2026</DeliveryYear>\n"
    "  <DailyData></DailyData>\n</Document>"
)

NO_DAILY_DATA_DOC = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<Document xmlns="http://www.ieso.ca/schema">\n'
    "  <DeliveryYear>2026</DeliveryYear>\n</Document>"
)


def _gen_doc(latest_hours: str, *, drop_year: bool = False) -> str:
    """Generator-output doc: a stale day plus the latest day with hours."""
    year = "" if drop_year else "<DeliveryYear>2026</DeliveryYear>"
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Document xmlns="http://www.ieso.ca/schema">\n'
        f"  {year}\n"
        "  <DailyData><Day>2026-06-13</Day></DailyData>\n"
        "  <DailyData>\n"
        "    <Day>2026-06-14</Day>\n"
        f"    {latest_hours}\n"
        "  </DailyData>\n</Document>"
    )


def _client() -> IESOGenOutputClient:
    """Client instance for direct parser calls."""
    return IESOGenOutputClient(session=MagicMock())


class TestParser:
    """Behavioral coverage of _parse_xml against fixture payloads."""

    def test_parses_latest_daily_data(self) -> None:
        """The most recent DailyData wins; earlier days are ignored."""
        hours = _hour_block(
            "9", _fuel_block("GAS", "5000") + _fuel_block("NUCLEAR", "3000", "-1")
        )
        data = _client()._parse_xml(_gen_doc(hours))

        assert data.date == datetime(2026, 6, 14)
        assert set(data.hours) == {9}
        hour = data.hours[9]
        assert hour.get_fuel("GAS").mw == 5000.0
        assert hour.get_fuel("GAS").quality == 0
        assert hour.get_fuel("NUCLEAR").quality == -1

    def test_fuel_names_normalized_to_uppercase(self) -> None:
        """Whitespace-padded lowercase fuel names normalize."""
        hours = _hour_block("1", _fuel_block("  wind ", "1200"))
        data = _client()._parse_xml(_gen_doc(hours))

        assert data.hours[1].get_fuel("WIND").mw == 1200.0

    def test_missing_delivery_year_raises_clean_message(self) -> None:
        """Internal parse errors surface without double wrapping."""
        with pytest.raises(IESOPredispatchError) as exc_info:
            _client()._parse_xml(_gen_doc("", drop_year=True))
        assert "Missing DeliveryYear" in str(exc_info.value)
        assert "Unexpected error" not in str(exc_info.value)

    def test_no_daily_data_raises(self) -> None:
        """A document without DailyData is unavailable."""
        with pytest.raises(IESOPredispatchError, match="No DailyData"):
            _client()._parse_xml(NO_DAILY_DATA_DOC)

    def test_missing_day_raises(self) -> None:
        """DailyData without Day is unavailable."""
        with pytest.raises(IESOPredispatchError, match="Missing Day"):
            _client()._parse_xml(NO_DAY_DOC)

    def test_invalid_day_date_raises(self) -> None:
        """A non-ISO Day value is a typed parse failure."""
        doc = _gen_doc("").replace(
            "<Day>2026-06-14</Day>",
            "<Day>yesterday</Day>",
        )
        with pytest.raises(IESOPredispatchError, match="Invalid date format"):
            _client()._parse_xml(doc)

    def test_malformed_xml_raises(self) -> None:
        """Broken XML is reported as a parse failure."""
        with pytest.raises(
            IESOPredispatchError, match="Failed to parse gen output XML"
        ):
            _client()._parse_xml("<not xml>")

    def test_bad_hour_rows_skipped(self) -> None:
        """Non-numeric and out-of-range hours are dropped."""
        hours = (
            _hour_block("abc", _fuel_block("GAS", "1"))
            + _hour_block("25", _fuel_block("GAS", "2"))
            + _hour_block("0", _fuel_block("GAS", "3"))
            + _hour_block("7", _fuel_block("GAS", "4"))
        )
        data = _client()._parse_xml(_gen_doc(hours))
        assert set(data.hours) == {7}

    def test_fuel_total_without_output_skipped(self) -> None:
        """A FuelTotal missing Output cannot fabricate 0 MW."""
        hours = _hour_block("5", _fuel_block("GAS", None) + _fuel_block("HYDRO", "900"))
        data = _client()._parse_xml(_gen_doc(hours))

        hour = data.hours[5]
        assert hour.get_fuel("GAS") is None
        assert hour.get_fuel("HYDRO").mw == 900.0

    def test_empty_output_text_skipped(self) -> None:
        """Empty Output text is missing data, never a plausible 0."""
        hours = _hour_block("5", _fuel_block("GAS", "") + _fuel_block("WIND", "300"))
        data = _client()._parse_xml(_gen_doc(hours))

        hour = data.hours[5]
        assert hour.get_fuel("GAS") is None
        assert hour.get_fuel("WIND").mw == 300.0

    def test_unparseable_output_skipped(self) -> None:
        """Non-numeric Output drops only its own fuel row."""
        hours = _hour_block("6", _fuel_block("GAS", "abc") + _fuel_block("SOLAR", "50"))
        data = _client()._parse_xml(_gen_doc(hours))

        assert data.hours[6].get_fuel("GAS") is None
        assert data.hours[6].get_fuel("SOLAR").mw == 50.0

    def test_incomplete_fuel_totals_skipped(self) -> None:
        """Rows missing Fuel or EnergyValue are ignored."""
        partial = (
            "<FuelTotal><EnergyValue><Output>10</Output></EnergyValue></FuelTotal>"
            + "<FuelTotal><Fuel>COAL</Fuel></FuelTotal>"
            + _fuel_block("BIOFUEL", "77")
        )
        data = _client()._parse_xml(_gen_doc(_hour_block("8", partial)))

        assert set(data.hours[8].fuels) == {"BIOFUEL"}

    def test_blank_fuel_name_skipped(self) -> None:
        """Whitespace-only fuel names are dropped."""
        hours = _hour_block("2", _fuel_block("   ", "10") + _fuel_block("GAS", "20"))
        data = _client()._parse_xml(_gen_doc(hours))

        assert set(data.hours[2].fuels) == {"GAS"}


class TestFetch:
    """Async fetch wrapping through the shared HTTP helper."""

    @pytest.mark.asyncio
    async def test_fetch_success_parses_feed(self) -> None:
        """fetch() returns parsed generator output on 200."""
        hours = _hour_block("9", _fuel_block("GAS", "5000"))
        session = FakeSession([FakeResponse(_gen_doc(hours))])
        client = IESOGenOutputClient(session=session)  # type: ignore[arg-type]

        data = await client.fetch()

        assert data.hours[9].get_fuel("GAS").mw == 5000.0
        assert session.calls == 1

    @pytest.mark.asyncio
    async def test_fetch_failure_wrapped_with_detail(self) -> None:
        """Transport errors become IESOPredispatchError with class detail."""
        err = aiohttp.ClientResponseError(MagicMock(), (), status=404, message="Nope")
        session = FakeSession([err])
        client = IESOGenOutputClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(IESOPredispatchError) as exc_info:
            await client.fetch()

        assert "Failed to fetch gen output" in str(exc_info.value)
        assert "ClientResponseError" in str(exc_info.value)
        assert session.calls == 1  # 4xx is permanent: never retried


class TestAggregates:
    """Subtotal, percentage and carbon-intensity calculations."""

    @staticmethod
    def _mix() -> HourlyFuelOutput:
        return HourlyFuelOutput(
            hour=9,
            fuels={
                "NUCLEAR": FuelOutput("NUCLEAR", 1000.0, 0),
                "HYDRO": FuelOutput("HYDRO", 500.0, 0),
                "WIND": FuelOutput("WIND", 300.0, 0),
                "GAS": FuelOutput("GAS", 1000.0, 0),
                "MYSTERY": FuelOutput("MYSTERY", 100.0, 0),
            },
        )

    def test_subtotals(self) -> None:
        """Renewable and thermal buckets split correctly."""
        mix = self._mix()
        assert mix.total_mw() == 2900.0
        assert mix.renewable_mw() == 1800.0
        assert mix.thermal_mw() == 1000.0
        assert mix.renewable_percentage() == pytest.approx(1800 / 2900 * 100)

    def test_carbon_intensity_uses_documented_factors(self) -> None:
        """Emission factors applied per fuel, unknown fuels at 500."""
        expected = (1000 * 12 + 500 * 24 + 300 * 11 + 1000 * 400 + 100 * 500) / 2900
        assert self._mix().carbon_intensity_gco2_per_kwh() == pytest.approx(expected)

    def test_zero_generation_guards(self) -> None:
        """Zero totals degrade to 0.0 instead of dividing by zero."""
        empty = HourlyFuelOutput(hour=9)
        assert empty.total_mw() == 0.0
        assert empty.renewable_percentage() == 0.0
        assert empty.carbon_intensity_gco2_per_kwh() == 0.0


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
