"""Tests for the IESO GenOutputCapability near-real-time fuel-mix client.

The GenOutputCapability feed publishes the current day's completed delivery
hours and is rewritten roughly hourly. Delivery hour H covers wall-clock
[H-1, H) Eastern -- the same convention as the GenOutputbyFuelHourly history
feed parsed by ieso_gen_output.py.

Fixture payloads exercise multi-generator/multi-fuel aggregation, missing or
invalid EnergyMW rows that must be skipped without fabricating zeros, unknown
FuelType folding into OTHER, capability rows never leaking into hour keys,
and the latest-hour coordinator API.
"""

from datetime import date, datetime
from unittest.mock import MagicMock

import aiohttp
import pytest

from custom_components.ontario_energy_pricing.exceptions import IESOPredispatchError
from custom_components.ontario_energy_pricing.ieso_gen_output_capability import (
    GenOutputCapabilityClient,
)

IMO_NS = "http://www.theIMO.com/schema"


def _outputs(*rows: tuple[str, str | None]) -> str:
    """Build an <Outputs> block; each row is (hour_text, energy_mw_text | None)."""
    parts = []
    for hour, mw in rows:
        if mw is None:
            parts.append(f"<Output><Hour>{hour}</Hour></Output>")
        else:
            parts.append(
                f"<Output><Hour>{hour}</Hour><EnergyMW>{mw}</EnergyMW></Output>"
            )
    return f"<Outputs>{''.join(parts)}</Outputs>"


def _generator(name: str, fuel: str | None, outputs_xml: str) -> str:
    """Build one <Generator> row; fuel=None omits the FuelType element."""
    fuel_xml = f"<FuelType>{fuel}</FuelType>" if fuel is not None else ""
    return f"<Generator><GeneratorName>{name}</GeneratorName>{fuel_xml}{outputs_xml}</Generator>"


def _capability(hour: str, capacity: str) -> str:
    """Build one <Capability> row (available capacity: intentionally unused)."""
    return f"<Capability><Hour>{hour}</Hour><AvailCapacity>{capacity}</AvailCapacity></Capability>"


def _doc(generators_xml: str) -> str:
    """Wrap generator rows in a live-shape GenOutputCapability document."""
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<Document xmlns="{IMO_NS}">'
        "<IMODocHeader>"
        "<CreatedAt>2026-12-25T21:16:05</CreatedAt><Date>2026-12-25</Date>"
        "</IMODocHeader>"
        f"<Generators>{generators_xml}</Generators>"
        "</Document>"
    )


def _main_generators() -> str:
    """Multi-generator, multi-fuel, multi-hour fixture plus malformed rows."""
    caps = "<Capabilities>" + _capability("5", "9999") + "</Capabilities>"
    parts = [
        # Two nuclear generators must aggregate within the same hour.
        _generator(
            "Bruce A", "NUCLEAR", _outputs(("1", "4800"), ("2", "4900"), ("3", "4700"))
        ),
        # Lowercase fuel type must normalize to the uppercase sensor key.
        _generator("Bruce B", "nuclear", _outputs(("1", "200"))),
        _generator("Lambton", "GAS", _outputs(("1", "3000"))),
        _generator("Static Lake", "HYDRO", _outputs(("2", "1500"))),
        _generator("Chatham", "WIND", _outputs(("3", "800"))),
        # Malformed rows in hour 1: empty, missing and non-numeric EnergyMW.
        _generator("Empty One", "GAS", _outputs(("1", ""))),
        _generator("Missing One", "HYDRO", _outputs(("1", None))),
        _generator("Bad One", "SOLAR", _outputs(("1", "abc"))),
        # Unknown fuel types fold into OTHER; OTHER generator also lands there.
        _generator("Mystery", "COAL", _outputs(("1", "100"))),
        _generator("Mixed Other", "OTHER", _outputs(("1", "50"))),
        # Capabilities must not leak into the parsed hours (hour 5 below).
        _generator("With Caps", "OTHER", _outputs(("1", "5")) + caps),
        # Generator without a FuelType element contributes nothing.
        _generator("No Fuel", None, _outputs(("1", "777"))),
    ]
    return "".join(parts)


def _client() -> GenOutputCapabilityClient:
    """Client instance for direct parser calls."""
    return GenOutputCapabilityClient(session=MagicMock())


class TestParser:
    """Behavioral coverage of _parse_xml against fixture payloads."""

    def test_parses_date_and_created_at(self) -> None:
        """Feed <Date> and header <CreatedAt> parse as date/datetime."""
        data = _client()._parse_xml(_doc(_main_generators()))

        assert data.date == date(2026, 12, 25)
        assert data.created_at == datetime(2026, 12, 25, 21, 16, 5)

    def test_per_hour_fuel_aggregation(self) -> None:
        """MW from multiple generators sum per fuel within each hour."""
        data = _client()._parse_xml(_doc(_main_generators()))

        assert data.hours[1].fuels == {
            "NUCLEAR": 5000.0,
            "GAS": 3000.0,
            "OTHER": 155.0,
        }
        assert data.hours[2].fuels == {"NUCLEAR": 4900.0, "HYDRO": 1500.0}
        assert data.hours[3].fuels == {"NUCLEAR": 4700.0, "WIND": 800.0}
        assert data.hours[1].total_mw() == pytest.approx(8155.0)

    def test_missing_empty_and_invalid_energy_mw_skipped(self) -> None:
        """Rows without usable EnergyMW are dropped, never fabricated as 0."""
        data = _client()._parse_xml(_doc(_main_generators()))

        hour1 = data.hours[1]
        # Empty/missing/invalid rows must not add GAS, HYDRO or SOLAR keys.
        assert hour1.get_fuel("SOLAR") is None
        # GAS keeps only the valid Lambton row (3000, not fabricated 0s).
        assert hour1.get_fuel("GAS") == 3000.0
        assert hour1.get_fuel("HYDRO") is None

    def test_unknown_fueltype_aggregates_under_other(self) -> None:
        """Unknown fuel types fold into OTHER instead of vanishing."""
        data = _client()._parse_xml(_doc(_main_generators()))

        # COAL 100 + OTHER 50 + With Caps 5 all land under OTHER.
        assert data.hours[1].get_fuel("OTHER") == 155.0
        assert "COAL" not in data.hours[1].fuels

    def test_generator_without_fuel_type_skipped(self) -> None:
        """A generator with no FuelType element contributes no MW."""
        data = _client()._parse_xml(_doc(_main_generators()))

        # Total excludes the 777 MW of the FuelType-less generator.
        assert data.hours[1].total_mw() == pytest.approx(8155.0)

    def test_capability_hours_not_parsed(self) -> None:
        """<Capabilities> rows are skipped: only delivery hours are exposed."""
        data = _client()._parse_xml(_doc(_main_generators()))

        assert set(data.hours) == {1, 2, 3}
        assert data.get_hour(5) is None

    def test_invalid_hour_rows_skipped(self) -> None:
        """Non-numeric and out-of-range hours are dropped without crashing."""
        generators = _generator(
            "Odd", "GAS", _outputs(("abc", "1"), ("0", "2"), ("25", "3"))
        ) + _generator("Fine", "GAS", _outputs(("7", "4")))
        data = _client()._parse_xml(_doc(generators))

        assert set(data.hours) == {7}
        assert data.hours[7].get_fuel("GAS") == 4.0

    def test_latest_hour_selection(self) -> None:
        """latest_hour_number/latest_totals expose the newest completed hour."""
        data = _client()._parse_xml(_doc(_main_generators()))

        assert data.latest_hour_number() == 3
        latest = data.latest_totals()
        assert latest is not None
        assert latest.hour == 3
        assert latest.fuels == {"NUCLEAR": 4700.0, "WIND": 800.0}
        assert latest.total_mw() == pytest.approx(5500.0)

    def test_latest_totals_none_when_empty(self) -> None:
        """A snapshot without parseable hours degrades to None."""
        data = _client()._parse_xml(_doc(""))

        assert data.hours == {}
        assert data.latest_hour_number() is None
        assert data.latest_totals() is None

    def test_missing_date_raises_typed_error(self) -> None:
        """A document without <Date> is a typed parse failure."""
        doc = _doc(_main_generators()).replace("<Date>2026-12-25</Date>", "")
        with pytest.raises(IESOPredispatchError, match="Missing Date"):
            _client()._parse_xml(doc)

    def test_invalid_date_raises_typed_error(self) -> None:
        """A non-ISO <Date> value is a typed parse failure."""
        doc = _doc(_main_generators()).replace(
            "<Date>2026-12-25</Date>", "<Date>yesterday</Date>"
        )
        with pytest.raises(IESOPredispatchError, match="Invalid Date"):
            _client()._parse_xml(doc)

    def test_missing_created_at_tolerated(self) -> None:
        """CreatedAt is metadata: its absence must not fail the feed."""
        doc = _doc(_main_generators()).replace(
            "<CreatedAt>2026-12-25T21:16:05</CreatedAt>", ""
        )
        data = _client()._parse_xml(doc)

        assert data.created_at is None
        assert data.date == date(2026, 12, 25)

    def test_malformed_xml_raises(self) -> None:
        """Broken XML is reported as a parse failure."""
        with pytest.raises(
            IESOPredispatchError, match="Failed to parse gen output capability XML"
        ):
            _client()._parse_xml("<not xml")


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


class TestFetch:
    """Async fetch wrapping through the shared HTTP helper."""

    @pytest.mark.asyncio
    async def test_fetch_success_parses_feed(self) -> None:
        """fetch() returns parsed fuel-mix data on 200."""
        session = FakeSession([FakeResponse(_doc(_main_generators()))])
        client = GenOutputCapabilityClient(session=session)  # type: ignore[arg-type]

        data = await client.fetch()

        assert data.hours[1].get_fuel("GAS") == 3000.0
        assert session.calls == 1

    @pytest.mark.asyncio
    async def test_fetch_failure_wrapped_with_detail(self) -> None:
        """Transport errors become IESOPredispatchError with class detail."""
        err = aiohttp.ClientResponseError(MagicMock(), (), status=404, message="Nope")
        session = FakeSession([err])
        client = GenOutputCapabilityClient(session=session)  # type: ignore[arg-type]

        with pytest.raises(IESOPredispatchError) as exc_info:
            await client.fetch()

        assert "Failed to fetch gen output capability" in str(exc_info.value)
        assert "ClientResponseError" in str(exc_info.value)
        assert session.calls == 1  # 4xx is permanent: never retried


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
