"""Tests for Demand Zonal client - IESO RealtimeDemandZonal."""

from datetime import datetime
from unittest.mock import MagicMock

from custom_components.ontario_energy_pricing.ieso_demand_zonal import (
    IESODemandZonalClient,
)

# Real IESO format: 3 metadata lines, then header, then data rows
SAMPLE_CSV = """Ontario Real-Time 5 Minute Zonal Demand Report
 CREATED AT 2026/06/14 08:30:00 
FOR 2026
Date,Hour,Interval,Ontario Demand,NORTHWEST,NORTHEAST,OTTAWA,EAST,TORONTO,ESSA,BRUCE,SOUTHWEST,NIAGARA,WEST,Zones Total,DIFF
2026-06-14,1,1,     1386,       57,      123,      89,      93,     471,     103,       8,     254,      49,     159,    1407,      21
2026-06-14,1,2,     1385,       57,      123,      89,      92,     469,     103,       8,     253,      48,     160,    1403,      17
2026-06-14,1,3,     1392,       57,      122,      88,      91,     468,     103,       8,     251,      48,     160,    1396,       4
2026-06-14,1,4,     1384,       58,      121,      88,      90,     466,     102,       8,     249,      48,     159,    1388,       4
2026-06-14,1,5,     1384,       58,      124,      87,      90,     465,     102,       8,     253,      47,     159,    1393,       9
2026-06-14,1,6,     1379,       57,      125,      87,      89,     464,     102,       8,     252,      47,     162,    1394,      14
"""

EMPTY_CSV = """Ontario Real-Time 5 Minute Zonal Demand Report
 CREATED AT 2026/06/14 08:30:00 
FOR 2026
Date,Hour,Interval,Ontario Demand,NORTHWEST,NORTHEAST,OTTAWA,EAST,TORONTO,ESSA,BRUCE,SOUTHWEST,NIAGARA,WEST,Zones Total,DIFF
"""


def test_parse_demand_zonal_csv():
    """Test parsing of demand zonal CSV.

    The IESO RealtimeDemandZonal CSV is a cumulative year-to-date file. The
    parser keeps only the **latest 5-minute interval** (one entry per zone) to
    avoid loading hundreds of thousands of rows every update, and scales values
    x10 because the feed publishes demand in units of 0.1 MW (verified against
    IESO RealtimeTotals XML which reports Ontario Demand ~18,900 MW).
    """
    client = IESODemandZonalClient(MagicMock())
    data = client._parse_csv(SAMPLE_CSV)

    # Only the latest interval (last data row) is retained: 10 zones x 1 = 10.
    assert len(data.demand_data) == 10

    # Latest row is hour=1, interval=6 -> Toronto=464 (raw) -> 4640 MW.
    toronto_entries = data.get_demand_by_zone("TORONTO")
    assert len(toronto_entries) == 1
    assert toronto_entries[0].demand_mw == 4640.0

    # Latest row Ottawa=87 (raw) -> 870 MW.
    ottawa_entries = data.get_demand_by_zone("OTTAWA")
    assert len(ottawa_entries) == 1
    assert ottawa_entries[0].demand_mw == 870.0

    # Check zones available
    zones = data.get_zones()
    expected_zones = {
        "NORTHWEST",
        "NORTHEAST",
        "OTTAWA",
        "EAST",
        "TORONTO",
        "ESSA",
        "BRUCE",
        "SOUTHWEST",
        "NIAGARA",
        "WEST",
    }
    assert set(zones) == expected_zones


def test_get_demand_by_zone():
    """Test getting demand data by zone (latest interval only)."""
    client = IESODemandZonalClient(MagicMock())
    data = client._parse_csv(SAMPLE_CSV)

    toronto_data = data.get_demand_by_zone("TORONTO")
    assert len(toronto_data) == 1  # latest interval only
    # Timestamp for hour=1, interval=6 -> 00:25
    assert toronto_data[0].timestamp.minute == 25


def test_get_latest_demand_by_zone():
    """Test getting the most recent demand data by zone (scaled to MW)."""
    client = IESODemandZonalClient(MagicMock())
    data = client._parse_csv(SAMPLE_CSV)

    latest_toronto = data.get_latest_demand_by_zone("TORONTO")
    assert latest_toronto is not None
    assert latest_toronto.zone == "TORONTO"
    # Last row Toronto=464 (raw, 0.1 MW units) -> 4640.0 MW
    assert latest_toronto.demand_mw == 4640.0

    latest_ottawa = data.get_latest_demand_by_zone("OTTAWA")
    assert latest_ottawa is not None
    assert latest_ottawa.zone == "OTTAWA"
    # Last row Ottawa=87 (raw) -> 870.0 MW
    assert latest_ottawa.demand_mw == 870.0


def test_empty_demand_zonal():
    """Test parsing of empty demand zonal CSV."""
    client = IESODemandZonalClient(MagicMock())
    data = client._parse_csv(EMPTY_CSV)

    assert len(data.demand_data) == 0
    assert data.get_zones() == []


def test_get_latest_demand_by_zone_empty():
    """Test getting latest demand from empty data returns None."""
    client = IESODemandZonalClient(MagicMock())
    data = client._parse_csv(EMPTY_CSV)

    result = data.get_latest_demand_by_zone("TORONTO")
    assert result is None


def test_created_at_parsed_from_header():
    """The ' CREATED AT ...' metadata line is exposed as created_at."""
    client = IESODemandZonalClient(MagicMock())
    data = client._parse_csv(SAMPLE_CSV)
    assert data.created_at == datetime(2026, 6, 14, 8, 30, 0)


def test_created_at_accepts_slash_separator():
    """The real-feed slash date parses; the hyphen variant parses too."""
    dash_variant = SAMPLE_CSV.replace("2026/06/14", "2026-06-14")
    # Sanity: the derived variant really differs from the fixture.
    assert dash_variant != SAMPLE_CSV
    client = IESODemandZonalClient(MagicMock())
    assert client._parse_csv(SAMPLE_CSV).created_at == datetime(2026, 6, 14, 8, 30, 0)
    assert client._parse_csv(dash_variant).created_at == datetime(2026, 6, 14, 8, 30, 0)


def test_created_at_parsed_without_data_rows():
    """created_at is exposed even when the CSV carries no data rows."""
    client = IESODemandZonalClient(MagicMock())
    data = client._parse_csv(EMPTY_CSV)
    assert data.created_at == datetime(2026, 6, 14, 8, 30, 0)
    assert data.demand_data == []


def test_created_at_invalid_header_degrades_to_none():
    """An unparseable timestamp yields None, not a crash or a wrong date."""
    broken = SAMPLE_CSV.replace("2026/06/14 08:30:00 ", "not-a-timestamp ")
    # Sanity: the header timestamp really was corrupted.
    assert broken != SAMPLE_CSV
    client = IESODemandZonalClient(MagicMock())
    data = client._parse_csv(broken)
    assert data.created_at is None
    assert len(data.demand_data) == 10


if __name__ == "__main__":
    test_parse_demand_zonal_csv()
    test_get_demand_by_zone()
    test_get_latest_demand_by_zone()
    test_empty_demand_zonal()
    test_get_latest_demand_by_zone_empty()
    print("✅ All Demand Zonal tests passed!")
