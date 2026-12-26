"""Tests for the IESO Transmission Facility Outage Limits client.

Tests parsing of the TxLimitsOutage feed against the real IESO schema,
including: active-now filtering, outage-induced filtering (O/S vs normal
conditions), deduplication across feeds, and zonal interface mapping.
"""

from datetime import datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest

from custom_components.ontario_energy_pricing import ieso_tx_limits as tx_limits_module
from custom_components.ontario_energy_pricing.ieso_tx_limits import (
    IESOTxLimit,
    IESOTxLimitsClient,
    IESOTxLimitsData,
    _is_active_now,
    _map_interface_to_zones,
)

# Sample XML matching the real TxLimitsOutage0to2Days feed structure.
# Includes: internal outage-induced (active), internal non-outage ("Internal
# System Conditions"), intertie outage-induced (active), and an expired limit.
SAMPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema">
<DocHeader>
<DocTitle>Transmission Facility Outage Limits Report</DocTitle>
<CreatedAt>2026-08-27T11:45:12</CreatedAt>
</DocHeader>
<DocBody>
<DateRangeStart>2026-08-27</DateRangeStart>
<DateRangeEnd>2026-08-29</DateRangeEnd>
<TransmissionFacilityData>
<TransmissionFacility>Internal</TransmissionFacility>
<InterfaceData>
<InterfaceName>Flow Into Ottawa [FIO]</InterfaceName>
<OperatingLimit>2750</OperatingLimit>
<StartDate>2026-06-03T15:00:00</StartDate>
<EndDate>2026-09-27T16:00:00</EndDate>
<Comments>Hawthorne T2 O/S</Comments>
</InterfaceData>
<InterfaceData>
<InterfaceName>East-West Transfer East [EWTE]</InterfaceName>
<OperatingLimit>475</OperatingLimit>
<StartDate>2026-04-02T20:43:00</StartDate>
<EndDate>2027-12-30T16:00:00</EndDate>
<Comments>K21W O/S</Comments>
</InterfaceData>
<InterfaceData>
<InterfaceName>Ontario-Manitoba Export</InterfaceName>
<OperatingLimit>50</OperatingLimit>
<StartDate>2026-04-02T20:43:00</StartDate>
<EndDate>2027-12-30T16:00:00</EndDate>
<Comments>Internal System Conditions</Comments>
</InterfaceData>
<InterfaceData>
<InterfaceName>East-West Transfer West [EWTW]</InterfaceName>
<OperatingLimit>350</OperatingLimit>
<StartDate>2025-01-01T00:00:00</StartDate>
<EndDate>2025-06-01T00:00:00</EndDate>
<Comments>P25W O/S</Comments>
</InterfaceData>
</TransmissionFacilityData>
<TransmissionFacilityData>
<TransmissionFacility>Intertie</TransmissionFacility>
<InterfaceData>
<InterfaceName>Ontario-New York Export</InterfaceName>
<OperatingLimit>1200</OperatingLimit>
<StartDate>2026-08-24T06:00:00</StartDate>
<EndDate>2026-09-04T15:00:00</EndDate>
<Comments>Beck 2 K1K2 O/S</Comments>
</InterfaceData>
</TransmissionFacilityData>
</DocBody>
</Document>
"""

# A second feed that duplicates the FIO limit (should be deduplicated) and
# adds a new EWTE limit with a different MW value (should be kept separately).
SAMPLE_XML_2 = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>2026-08-27T08:45:12</CreatedAt></DocHeader>
<DocBody>
<DateRangeStart>2026-08-30</DateRangeStart>
<DateRangeEnd>2026-09-30</DateRangeEnd>
<TransmissionFacilityData>
<TransmissionFacility>Internal</TransmissionFacility>
<InterfaceData>
<InterfaceName>Flow Into Ottawa [FIO]</InterfaceName>
<OperatingLimit>2750</OperatingLimit>
<StartDate>2026-06-03T15:00:00</StartDate>
<EndDate>2026-09-27T16:00:00</EndDate>
<Comments>Hawthorne T2 O/S</Comments>
</InterfaceData>
<InterfaceData>
<InterfaceName>East-West Transfer East [EWTE]</InterfaceName>
<OperatingLimit>325</OperatingLimit>
<StartDate>2026-08-24T12:00:00</StartDate>
<EndDate>2026-08-28T16:00:00</EndDate>
<Comments>K7K O/S</Comments>
</InterfaceData>
</TransmissionFacilityData>
</DocBody>
</Document>
"""

EMPTY_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="http://www.ieso.ca/schema">
<DocHeader><CreatedAt>2026-08-27T11:45:12</CreatedAt></DocHeader>
<DocBody>
<DateRangeStart>2026-08-27</DateRangeStart>
<DateRangeEnd>2026-08-29</DateRangeEnd>
</DocBody>
</Document>"""


def _parse_feed(xml: str, now: datetime) -> list[IESOTxLimit]:
    """Helper: parse a single feed's XML and return limits."""
    client = IESOTxLimitsClient(MagicMock())
    return client._parse_xml(xml, now)


NOW = datetime(2026, 8, 27, 12, 0, 0)


def test_parse_active_outage_induced_limits():
    """Only active + outage-induced limits are retained."""
    limits = _parse_feed(SAMPLE_XML, NOW)

    # Should keep: FIO (active, O/S), EWTE 475 (active, O/S), NY Export (active, O/S)
    # Should drop: Manitoba Export (not O/S = "Internal System Conditions"),
    #              EWTW 350 (expired — ended 2025-06-01)
    assert len(limits) == 3

    interfaces = {l.interface_name for l in limits}
    assert "Flow Into Ottawa [FIO]" in interfaces
    assert "East-West Transfer East [EWTE]" in interfaces
    assert "Ontario-New York Export" in interfaces
    assert "Ontario-Manitoba Export" not in interfaces  # not outage-induced
    assert "East-West Transfer West [EWTW]" not in interfaces  # expired


def test_outage_induced_filtering():
    """'Internal System Conditions' limits are NOT outage-induced."""
    limits = _parse_feed(SAMPLE_XML, NOW)
    for l in limits:
        assert "O/S" in l.comments.upper(), (
            f"{l.interface_name} should be outage-induced"
        )


def test_expired_limit_excluded():
    """Limits whose date range doesn't cover 'now' are excluded."""
    limits = _parse_feed(SAMPLE_XML, NOW)
    for l in limits:
        assert l.start_date <= NOW <= l.end_date


def test_internal_vs_intertie():
    """Facility type (Internal vs Intertie) is preserved."""
    limits = _parse_feed(SAMPLE_XML, NOW)
    internal = [l for l in limits if l.is_internal]
    intertie = [l for l in limits if not l.is_internal]
    assert len(internal) == 2  # FIO + EWTE
    assert len(intertie) == 1  # NY Export


def test_zone_mapping():
    """Internal interfaces are mapped to the zones they serve."""
    limits = _parse_feed(SAMPLE_XML, NOW)
    fio = next(l for l in limits if "Ottawa" in l.interface_name)
    assert "OTTAWA" in fio.zones

    ewte = next(
        l for l in limits if "EAST-WEST TRANSFER EAST" in l.interface_name.upper()
    )
    assert "TORONTO" in ewte.zones
    assert "EAST" in ewte.zones

    # Intertie has no zone mapping (provincial).
    ny = next(l for l in limits if "NEW YORK" in l.interface_name.upper())
    assert "UNKNOWN" in ny.zones


def test_get_internal_for_zone():
    """get_internal_for_zone returns only internal constraints for that zone."""
    data = IESOTxLimitsData(limits=_parse_feed(SAMPLE_XML, NOW))
    ottawa = data.get_internal_for_zone("OTTAWA")
    assert len(ottawa) == 1
    assert "Ottawa" in ottawa[0].interface_name

    toronto = data.get_internal_for_zone("TORONTO")
    assert len(toronto) == 1  # EWTE maps to TORONTO
    assert "EAST-WEST TRANSFER EAST" in toronto[0].interface_name.upper()

    niagara = data.get_internal_for_zone("NIAGARA")
    assert len(niagara) == 0  # no internal constraints for Niagara


def test_get_intertie_limits():
    """get_intertie_limits returns only intertie constraints."""
    data = IESOTxLimitsData(limits=_parse_feed(SAMPLE_XML, NOW))
    intertie = data.get_intertie_limits()
    assert len(intertie) == 1
    assert "New York" in intertie[0].interface_name


def test_deduplication_across_feeds():
    """Deduplication: identical limits across feeds are merged; different MW kept."""
    feed1 = _parse_feed(SAMPLE_XML, NOW)
    feed2 = _parse_feed(SAMPLE_XML_2, NOW)

    # Manually replicate fetch()'s dedup logic.
    seen: set = set()
    merged: list[IESOTxLimit] = []
    for limit in feed1 + feed2:
        key = (
            limit.interface_name,
            limit.operating_limit_mw,
            limit.start_date.isoformat(),
            limit.end_date.isoformat(),
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(limit)

    # FIO appears in both feeds with identical values -> deduplicated to 1.
    fio = [l for l in merged if "Ottawa" in l.interface_name]
    assert len(fio) == 1

    # EWTE 475 (feed 1) and EWTE 325 (feed 2) have different MW -> both kept.
    ewte = [l for l in merged if "EAST-WEST TRANSFER EAST" in l.interface_name.upper()]
    assert len(ewte) == 2

    # NY Export only in feed 1.
    assert len(merged) == 4  # FIO(1) + EWTE(2) + NY(1)


def test_empty_feed():
    """An empty feed (no TransmissionFacilityData) returns no limits."""
    limits = _parse_feed(EMPTY_XML, NOW)
    assert len(limits) == 0


# Interface names observed in the real IESO TxLimitsOutage0to2Days /
# TxLimitsOutage3to34Days feeds (archived snapshots 2025-03 .. 2026-07).
# Every INTERNAL name below must resolve to a concrete IESO zone except the
# code-name / generic-direction names pinned as honestly UNKNOWN.
HISTORICAL_INTERNAL_INTERFACES: dict[str, set[str]] = {
    # Already mapped before this increment (regression pins).
    "East-West Transfer East [EWTE]": {"EAST", "NORTHEAST", "TORONTO", "ESSA"},
    "East-West Transfer West [EWTW]": {"NORTHWEST", "WEST"},
    "Flow Into Ottawa [FIO]": {"OTTAWA"},
    "Wawa MacKay Flow East-230 [WMFE-230]": {"NORTHEAST"},
    "Transfer East of Kenora [TEK]": {"NORTHWEST"},
    "Kenora Area Outflow [KAO]": {"NORTHWEST"},
    # New mappings pinned by this increment.
    "Chatham Input [CHIP]": {"SOUTHWEST"},
    "St. Lawrence West (SLW)": {"EAST"},
    "St. Lawrence West [SLW]": {"EAST"},
    "Madawaska Generation": {"EAST"},
    "Fort Frances Area Inflow [FAI]": {"NORTHWEST"},
    "Transfer East of Mississagi [MissE]": {"NORTHEAST"},
    "Transfer West of Mississagi [MissW]": {"NORTHEAST"},
    "Sudbury Flow West [SFW]": {"NORTHEAST"},
    "115 kV Dobbin Area Load": {"SOUTHWEST"},
    "Flow into Dobbin [FID]": {"SOUTHWEST"},
    "X1P Flow Into Dobbin": {"SOUTHWEST"},
    "Flow Away from Whitedog Falls [FAWF]": {"NORTHWEST"},
    "Flow East To Toronto [FETT]": {"TORONTO"},
    "Virtual Trading Zonal Limit - Northeast": {"NORTHEAST"},
    "Ontario-Quebec Outaouais 230kV Import": {"OTTAWA"},
    "Ontario-Quebec Outaouais 230kV Export": {"OTTAWA"},
    "P33C Chats Falls Inflow": {"OTTAWA"},
}

UNMAPPABLE_INTERNAL_INTERFACES = frozenset(
    {
        "Canyon 115kV Output",
        "Transfer East of Mackenzie [TEM]",
        "P502X",
        "Flow South [FS]",
        "Negative Buchanan Longwood Input [NBLIP]",
        "Transfer West of Mackenzie [TWM]",
        "Flow North [FN]",
        "Mackenzie Moose Lake Flow West [MMW]",
    }
)


@pytest.mark.parametrize(
    "name,expected", sorted(HISTORICAL_INTERNAL_INTERFACES.items())
)
def test_historical_internal_interfaces_resolve_to_zones(name, expected):
    """Each named internal interface maps to its authoritative IESO zone(s)."""
    assert set(_map_interface_to_zones(name)) == expected


def test_internal_corpus_unknown_count_reduced():
    """Measurement guard: only code-name/generic interfaces stay UNKNOWN.

    Before this increment 25/31 historical internal interfaces were UNKNOWN;
    the mapping extension must bring it down to the 8 genuinely unmappable
    names above (no silent dropping, no guessing).
    """
    corpus = set(HISTORICAL_INTERNAL_INTERFACES) | UNMAPPABLE_INTERNAL_INTERFACES
    assert len(corpus) == 31
    unknown = {n for n in corpus if _map_interface_to_zones(n) == ("UNKNOWN",)}
    assert unknown == set(UNMAPPABLE_INTERNAL_INTERFACES)


@pytest.mark.parametrize(
    "name",
    sorted(UNMAPPABLE_INTERNAL_INTERFACES) + ["", "   ", "Totally Unknown Thing"],
)
def test_unmappable_and_empty_names_keep_honest_unknown(name):
    """Unmapped names still resolve to UNKNOWN - never dropped or guessed."""
    assert _map_interface_to_zones(name) == ("UNKNOWN",)


@pytest.mark.parametrize(
    "name",
    [
        "Ontario-New York Export",
        "Ontario-Manitoba Import",
        "Ontario-Quebec Bryson 115 kV Import Winter or Summer",
        "Ontario-Michigan Export Summer",
    ],
)
def test_intertie_names_keep_provincial_unknown_fallback(name):
    """Intertie limits are provincial/informational and stay UNKNOWN."""
    assert _map_interface_to_zones(name) == ("UNKNOWN",)


def _async_return(value):
    async def _ret():
        return value

    return _ret


AWARE_NOW = datetime(2026, 8, 27, 12, 0, tzinfo=ZoneInfo("America/Toronto"))


class _FakeResponse:
    """Minimal aiohttp response async context manager."""

    def __init__(self, text: str) -> None:
        self._text = text

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return None

    def raise_for_status(self) -> None:
        return None

    async def text(self) -> str:
        return self._text


class _FakeSession:
    """Session serving canned feed texts in request order."""

    def __init__(self, texts: list[str]) -> None:
        self._texts = list(texts)
        self.calls = 0

    def get(self, url: str, **kwargs):
        self.calls += 1
        return _FakeResponse(self._texts.pop(0))


def test_is_active_now_accepts_timezone_aware_reference():
    """Naive feed stamps compare against an aware clock without TypeError."""
    assert (
        _is_active_now("2026-06-03T15:00:00", "2026-09-27T16:00:00", AWARE_NOW) is True
    )
    assert (
        _is_active_now("2025-01-01T00:00:00", "2025-06-01T00:00:00", AWARE_NOW) is False
    )


@pytest.mark.asyncio
async def test_fetch_uses_timezone_aware_reference_time(monkeypatch) -> None:
    """fetch() evaluates 'now' in the IESO report timezone, never naive."""
    recorded_tzs: list = []

    class _RecordingDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            recorded_tzs.append(tz)
            return AWARE_NOW

    monkeypatch.setattr(tx_limits_module, "datetime", _RecordingDatetime)
    session = _FakeSession([SAMPLE_XML, SAMPLE_XML])
    client = IESOTxLimitsClient(session)  # type: ignore[arg-type]

    data = await client.fetch()

    assert recorded_tzs, "fetch() must call datetime.now()"
    assert all(tz is not None for tz in recorded_tzs), (
        "fetch() must pass a timezone to datetime.now()"
    )
    # AWARE_NOW covers FIO, EWTE 475 and the NY export; the expired EWTW and
    # the non-outage Manitoba limit stay filtered. Identical feeds dedupe.
    assert len(data.limits) == 3


if __name__ == "__main__":
    test_parse_active_outage_induced_limits()
    test_outage_induced_filtering()
    test_expired_limit_excluded()
    test_internal_vs_intertie()
    test_zone_mapping()
    test_get_internal_for_zone()
    test_get_intertie_limits()
    test_empty_feed()
    print("✅ All TxLimits tests passed!")
