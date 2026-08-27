"""Tests for Intertie LMP client - IESO RealtimeIntertieLMP.

The sample XML mirrors the real IESO feed schema:

    <Document xmlns="http://www.ieso.ca/schema">
      <DocHeader><CreatedAt>...</CreatedAt></DocHeader>
      <DocBody>
        <DeliveryDate>...</DeliveryDate>
        <DeliveryHour>...</DeliveryHour>
        <IntertieLMPrice>
          <IntertiePLName>EC.MARITIMES_NYSI:LMP</IntertiePLName>
          <Components>
            <LMPComponent>Intertie LMP</LMPComponent>
            <IntervalLMP>
              <Interval>1</Interval><LMP>93.23</LMP><Flag>DSO-RD</Flag>
            </IntervalLMP>
            ...
          </Components>
        </IntertieLMPrice>
        ...
      </DocBody>
    </Document>

The parser keeps, per intertie point, a flat list of ``IESOIntertieLMP``
records keyed by (hour, interval). ``get_latest_lmp_by_intertie`` selects the
record with the highest interval number.
"""

from unittest.mock import MagicMock

from custom_components.ontario_energy_pricing.ieso_intertie_lmp import (
    IESOIntertieLMP,
    IESOIntertieLMPClient,
    IESOIntertieLMPData,
)

SAMPLE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeIntertieLMP" xmlns="http://www.ieso.ca/schema">
<DocHeader>
<DocTitle>Realtime 5-Min Intertie Energy LMP Report</DocTitle>
<CreatedAt>2026-06-14T08:01:25</CreatedAt>
</DocHeader>
<DocBody>
<DeliveryDate>2026-06-14</DeliveryDate>
<DeliveryHour>9</DeliveryHour>
<IntertieLMPrice>
<IntertiePLName>EC.MARITIMES_NYSI:LMP</IntertiePLName>
<Components>
<LMPComponent>Intertie LMP</LMPComponent>
<IntervalLMP><Interval>1</Interval><LMP>25.50</LMP><Flag>DSO-RD</Flag></IntervalLMP>
<IntervalLMP><Interval>2</Interval><LMP>26.00</LMP><Flag>DSO-RD</Flag></IntervalLMP>
</Components>
</IntertieLMPrice>
<IntertieLMPrice>
<IntertiePLName>MB.SEVENSISTERS_MBSK:LMP</IntertiePLName>
<Components>
<LMPComponent>Intertie LMP</LMPComponent>
<IntervalLMP><Interval>1</Interval><LMP>24.75</LMP><Flag>DSO-RD</Flag></IntervalLMP>
</Components>
</IntertieLMPrice>
<IntertieLMPrice>
<IntertiePLName>PQ.QUEBEC_INT:LMP</IntertiePLName>
<Components>
<LMPComponent>Intertie LMP</LMPComponent>
<IntervalLMP><Interval>1</Interval><LMP>23.20</LMP><Flag>DSO-RD</Flag></IntervalLMP>
</Components>
</IntertieLMPrice>
</DocBody>
</Document>
"""

EMPTY_XML = """<?xml version="1.0" encoding="UTF-8"?>
<Document docID="RealtimeIntertieLMP" xmlns="http://www.ieso.ca/schema">
<DocHeader>
<CreatedAt>2026-06-14T08:01:25</CreatedAt>
</DocHeader>
<DocBody>
<DeliveryDate>2026-06-14</DeliveryDate>
<DeliveryHour>9</DeliveryHour>
</DocBody>
</Document>
"""


def test_parse_intertie_lmp_xml():
    """Test parsing of intertie LMP XML against the real IESO schema."""
    client = IESOIntertieLMPClient(MagicMock())
    data = client._parse_xml(SAMPLE_XML)

    assert isinstance(data, IESOIntertieLMPData)
    assert data.delivery_date == "2026-06-14"
    assert data.delivery_hour == 9
    # 3 points: MARITIMES_NYSI (2 intervals) + SEVENSISTERS (1) + QUEBEC (1) = 4 records
    assert len(data.lmp_data) == 4

    points = data.get_intertie_points()
    assert set(points) == {
        "EC.MARITIMES_NYSI:LMP",
        "MB.SEVENSISTERS_MBSK:LMP",
        "PQ.QUEBEC_INT:LMP",
    }

    # Spot-check a record's fields.
    rec = next(
        r
        for r in data.lmp_data
        if r.intertie_point == "EC.MARITIMES_NYSI:LMP" and r.interval == 1
    )
    assert rec.delivery_hour == 9
    assert rec.lmp_mwh == 25.50
    assert rec.flag == "DSO-RD"
    assert isinstance(rec, IESOIntertieLMP)


def test_get_lmp_by_intertie():
    """Test getting all LMP records for a specific intertie point."""
    client = IESOIntertieLMPClient(MagicMock())
    data = client._parse_xml(SAMPLE_XML)

    maritimes = data.get_lmp_by_intertie("EC.MARITIMES_NYSI:LMP")
    assert len(maritimes) == 2  # two intervals
    assert {r.interval for r in maritimes} == {1, 2}

    # Case-insensitive lookup
    assert len(data.get_lmp_by_intertie("ec.maritimes_nysi:lmp")) == 2

    # Non-existent point returns empty list
    assert data.get_lmp_by_intertie("NOPE") == []


def test_get_latest_lmp_by_intertie():
    """Test getting the most recent (highest interval) LMP by intertie point."""
    client = IESOIntertieLMPClient(MagicMock())
    data = client._parse_xml(SAMPLE_XML)

    latest = data.get_latest_lmp_by_intertie("EC.MARITIMES_NYSI:LMP")
    assert latest is not None
    assert latest.interval == 2  # highest interval
    assert latest.lmp_mwh == 26.00

    # Single-interval point: latest is the only record.
    latest_single = data.get_latest_lmp_by_intertie("MB.SEVENSISTERS_MBSK:LMP")
    assert latest_single is not None
    assert latest_single.interval == 1
    assert latest_single.lmp_mwh == 24.75


def test_get_current_interval_lmp():
    """Test convenience accessor for the current interval LMP."""
    client = IESOIntertieLMPClient(MagicMock())
    data = client._parse_xml(SAMPLE_XML)

    assert data.get_current_interval_lmp("EC.MARITIMES_NYSI:LMP") == 26.00
    assert data.get_current_interval_lmp("PQ.QUEBEC_INT:LMP") == 23.20
    # Unknown point -> None
    assert data.get_current_interval_lmp("NOPE") is None


def test_empty_intertie_lmp():
    """Test parsing of intertie LMP XML with no IntertieLMPrice entries."""
    client = IESOIntertieLMPClient(MagicMock())
    data = client._parse_xml(EMPTY_XML)

    assert data.delivery_date == "2026-06-14"
    assert data.delivery_hour == 9
    assert len(data.lmp_data) == 0
    assert data.get_intertie_points() == []


def test_get_latest_lmp_by_intertie_empty():
    """Test getting latest LMP from empty data returns None."""
    client = IESOIntertieLMPClient(MagicMock())
    data = client._parse_xml(EMPTY_XML)

    assert data.get_latest_lmp_by_intertie("EC.MARITIMES_NYSI:LMP") is None


if __name__ == "__main__":
    test_parse_intertie_lmp_xml()
    test_get_lmp_by_intertie()
    test_get_latest_lmp_by_intertie()
    test_get_current_interval_lmp()
    test_empty_intertie_lmp()
    test_get_latest_lmp_by_intertie_empty()
    print("✅ All Intertie LMP tests passed!")
