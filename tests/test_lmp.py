"""Tests for IESO zonal LMP client robustness gaps.

Focus: a feed whose target zone carries no usable interval prices must
raise (explicit unavailable) instead of parsing into an empty result
that the coordinator would render as a plausible 0.0 price; malformed
header values must surface as typed IESOLMPError, not raw ValueError.
"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from custom_components.ontario_energy_pricing.exceptions import IESOLMPError
from custom_components.ontario_energy_pricing.ieso_lmp import IESOLMPClient

NS = 'xmlns="http://www.ieso.ca/schema"'


def _zone_block(zone_name: str | None, intervals: str) -> str:
    """Build one TransactionZone block."""
    name_elem = ""
    if zone_name is not None:
        name_elem = f"<ZoneName>{zone_name}</ZoneName>"
    return f"<TransactionZone>{name_elem}{intervals}</TransactionZone>"


def _interval(interval: int | str, price: str | None) -> str:
    """Build one IntervalPrice row."""
    price_elem = "" if price is None else f"<ZonalPrice>{price}</ZonalPrice>"
    return (
        f"<IntervalPrice><Interval>{interval}</Interval>{price_elem}"
        "<FlagNo>0</FlagNo></IntervalPrice>"
    )


def _doc(body: str, *, created_at: str = "2026-04-12T13:22:48") -> str:
    """Wrap body in a valid RealtimeZonalEnergyPrices document."""
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>\n'
        f"<Document {NS}>\n"
        f"<DocHeader><CreatedAt>{created_at}</CreatedAt></DocHeader>\n"
        "<DocBody>\n"
        "<DELIVERYDATE>2026-04-12</DELIVERYDATE>\n"
        "<DELIVERYHOUR>14</DELIVERYHOUR>\n"
        f"{body}\n"
        "</DocBody>\n"
        "</Document>"
    )


def _client() -> IESOLMPClient:
    """Default-zone client for direct parser calls."""
    return IESOLMPClient(session=MagicMock())


class TestUnavailableFeeds:
    """Empty or malformed zone data must raise, never yield 0.0."""

    def test_zone_with_no_intervals_raises(self) -> None:
        """A zone block without any IntervalPrice is unavailable."""
        doc = _doc(_zone_block("TORONTO:HUB", ""))
        with pytest.raises(IESOLMPError, match="no usable interval"):
            _client()._parse_lmp_xml(doc)

    def test_zone_with_only_empty_prices_raises(self) -> None:
        """All rows blanked out is still an unavailable feed."""
        rows = _interval(1, "") + _interval(2, None)
        doc = _doc(_zone_block("TORONTO:HUB", rows))
        with pytest.raises(IESOLMPError, match="no usable interval"):
            _client()._parse_lmp_xml(doc)

    def test_unknown_zone_raises_not_found(self) -> None:
        """A feed lacking the configured zone raises, not empty data."""
        doc = _doc(_zone_block("MOOSE:I2", _interval(1, "50.0")))
        with pytest.raises(IESOLMPError, match="not found"):
            _client()._parse_lmp_xml(doc)

    def test_malformed_delivery_hour_raises_typed_error(self) -> None:
        """Non-numeric DELIVERYHOUR is wrapped, never a raw ValueError."""
        doc = _doc(
            _zone_block("TORONTO:HUB", _interval(1, "50.0")),
        ).replace("<DELIVERYHOUR>14</DELIVERYHOUR>", "<DELIVERYHOUR>abc</DELIVERYHOUR>")
        with pytest.raises(IESOLMPError, match="DELIVERYHOUR"):
            _client()._parse_lmp_xml(doc)

    def test_malformed_created_at_raises_typed_error(self) -> None:
        """Non-ISO CreatedAt is wrapped, never a raw ValueError."""
        doc = _doc(
            _zone_block("TORONTO:HUB", _interval(1, "50.0")),
            created_at="yesterday",
        )
        with pytest.raises(IESOLMPError, match="CreatedAt"):
            _client()._parse_lmp_xml(doc)


class TestPartialParsing:
    """Usable rows survive while malformed siblings are skipped."""

    def test_malformed_interval_rows_are_skipped(self) -> None:
        """Bad price text drops only its own row."""
        rows = _interval(1, "56.55") + _interval(2, "oops") + _interval(3, "51.23")
        data = _client()._parse_lmp_xml(_doc(_zone_block("TORONTO:HUB", rows)))

        assert [i.interval for i in data.intervals] == [1, 3]
        assert data.intervals[0].lmp_kwh == pytest.approx(5.655)

    def test_zone_without_name_is_skipped(self) -> None:
        """A nameless TransactionZone cannot match and is ignored."""
        good = _zone_block("TORONTO:HUB", _interval(1, "40.0"))
        nameless = _zone_block(None, _interval(9, "99.0"))
        data = _client()._parse_lmp_xml(_doc(nameless + good))

        assert [i.interval for i in data.intervals] == [1]

    def test_configured_zone_selected_among_many(self) -> None:
        """Other zones do not leak into the result even when first."""
        other = _zone_block("OTTAWA:RIVER", _interval(1, "11.0") + _interval(2, "12.0"))
        mine = _zone_block("TORONTO:HUB", _interval(1, "44.0"))
        data = _client()._parse_lmp_xml(_doc(other + mine))

        assert data.zone == "TORONTO"
        assert len(data.intervals) == 1
        assert data.intervals[0].lmp_mwh == 44.0

    def test_intervals_sorted_by_interval_number(self) -> None:
        """Out-of-order rows are sorted by interval number."""
        rows = _interval(3, "30.0") + _interval(1, "10.0") + _interval(2, "20.0")
        data = _client()._parse_lmp_xml(_doc(_zone_block("TORONTO:HUB", rows)))

        assert [i.interval for i in data.intervals] == [1, 2, 3]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
