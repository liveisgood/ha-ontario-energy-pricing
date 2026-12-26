"""Tests for Transmission Outages client - IESO TxOutagesTodayAll."""

from unittest.mock import MagicMock

import pytest

from custom_components.ontario_energy_pricing.ieso_tx_outages import (
    IESOTxOutagesClient,
)


def make_outage_xml(outage_requests: list[dict]) -> str:
    """Build an XML string matching the real IESO TxOutagesTodayAll format."""
    parts = []
    for req in outage_requests:
        equip_parts = []
        for equip in req.get("equipment", [{"name": "UNKNOWN", "type": "LINE"}]):
            equip_parts.append(f"""      <EquipmentRequested>
        <EquipmentName>{equip["name"]}</EquipmentName>
        <EquipmentType>{equip["type"]}</EquipmentType>
      </EquipmentRequested>""")
        equip_xml = "\n".join(equip_parts)

        parts.append(f"""    <OutageRequest>
      <OutageID>{req.get("id", "1-00000001")}</OutageID>
      <PlannedStart>{req.get("planned_start", "2026-06-14T06:00:00")}</PlannedStart>
      <PlannedEnd>{req.get("planned_end", "2026-06-14T18:00:00")}</PlannedEnd>
      <Priority>{req.get("priority", "F")}</Priority>
{equip_xml}
      <OutageRequestStatus>{req.get("status", "IMPL")}</OutageRequestStatus>
    </OutageRequest>""")

    body_xml = "\n".join(parts)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Document docID="TxOutagesTodayAll" xmlns="http://www.ieso.ca/schema">
<DocHeader>
<DocTitle>All Transmission Outages Occurring Today</DocTitle>
<CreatedAt>{outage_requests[0].get("created_at", "2026-06-14T20:03:00") if outage_requests else "2026-06-14T20:03:00"}</CreatedAt>
</DocHeader>
<DocBody>
{body_xml}
</DocBody>
</Document>"""


SAMPLE_XML = make_outage_xml(
    [
        {
            "id": "1-00123456",
            "planned_start": "2026-06-14T06:00:00",
            "planned_end": "2026-06-14T18:00:00",
            "priority": "F",
            "equipment": [{"name": "B5G", "type": "LINE"}],
            "status": "IMPL",
        },
        {
            "id": "1-00123457",
            "planned_start": "2026-06-14T08:00:00",
            "planned_end": "2026-06-16T20:00:00",
            "priority": "E",
            "equipment": [{"name": "T21R", "type": "TRANSFORMER"}],
            "status": "IMPL",
        },
    ]
)

THREE_OUTAGE_XML = make_outage_xml(
    [
        {
            "id": "1-00123456",
            "planned_start": "2026-06-14T06:00:00",
            "planned_end": "2026-06-14T18:00:00",
            "priority": "F",
            "equipment": [{"name": "B5G", "type": "LINE"}],
            "status": "IMPL",
        },
        {
            "id": "1-00123457",
            "planned_start": "2026-06-14T08:00:00",
            "planned_end": "2026-06-16T20:00:00",
            "priority": "E",
            "equipment": [{"name": "T21R", "type": "TRANSFORMER"}],
            "status": "IMPL",
        },
        {
            "id": "1-00123458",
            "planned_start": "2026-06-15T00:00:00",
            "planned_end": "2026-06-17T23:59:00",
            "priority": "F",
            "equipment": [{"name": "K2K", "type": "LINE"}],
            "status": "PLANNED",
        },
    ]
)

EMPTY_XML = make_outage_xml([])


# One outage per documented IESO lifecycle status (report help:
# https://reports-public.ieso.ca/docrefs/helpfile/TxOutagesTodayAll_h1.pdf).
# FORT WILLIAM / FORT FRANCES / FORT ERIE / THUNDER map to NORTHWEST,
# HURON to WEST, BRUCE to BRUCE, B5G to UNKNOWN.
LIFECYCLE_OUTAGE_XML = make_outage_xml(
    [
        {
            "id": "1-00000001",
            "planned_start": "2026-06-14T06:00:00",
            "planned_end": "2026-06-14T18:00:00",
            "priority": "F",
            "equipment": [{"name": "FORT WILLIAM", "type": "LINE"}],
            "status": "IMPL",
        },
        {
            "id": "1-00000002",
            "planned_start": "2026-06-14T06:00:00",
            "planned_end": "2026-06-14T18:00:00",
            "priority": "F",
            "equipment": [{"name": "FORT FRANCES", "type": "TRANSFORMER"}],
            "status": "AA",
        },
        {
            "id": "1-00000003",
            "planned_start": "2026-06-14T06:00:00",
            "planned_end": "2026-06-14T18:00:00",
            "priority": "F",
            "equipment": [{"name": "FORT ERIE", "type": "LINE"}],
            "status": "FA",
        },
        {
            "id": "1-00000004",
            "planned_start": "2026-06-14T06:00:00",
            "planned_end": "2026-06-14T18:00:00",
            "priority": "F",
            "equipment": [{"name": "THUNDER", "type": "LINE"}],
            "status": "SUB",
        },
        {
            "id": "1-00000005",
            "planned_start": "2026-06-14T06:00:00",
            "planned_end": "2026-06-14T18:00:00",
            "priority": "F",
            "equipment": [{"name": "HURON", "type": "LINE"}],
            "status": "STDY",
        },
        {
            "id": "1-00000006",
            "planned_start": "2026-06-14T06:00:00",
            "planned_end": "2026-06-14T18:00:00",
            "priority": "F",
            "equipment": [{"name": "BRUCE", "type": "GENERATOR"}],
            "status": "RISK",
        },
        {
            "id": "1-00000007",
            "planned_start": "2026-06-14T06:00:00",
            "planned_end": "2026-06-14T18:00:00",
            "priority": "F",
            "equipment": [{"name": "B5G", "type": "LINE"}],
            "status": "IMPL",
        },
    ]
)

# Equipment names observed in the live TxOutagesTodayAll feed that resolved
# UNKNOWN before this increment. Each name carries an unambiguous municipal/
# regional geography, so every addition is pinned here.
EQUIPMENT_ZONE_PINS: dict[str, str] = {
    # Allanburg sits on the Welland Canal between Port Colborne and Thorold.
    "ALLANBURG TS A8-D2": "NIAGARA",
    # Bowmanville is Durham Region (same convention as Ajax/Pickering/Oshawa).
    "BOWMANVILLE SS H2_BUS": "TORONTO",
    "BOWMANVILLE SS R56-X520B": "TORONTO",
    # Brantford is a south-west Ontario city.
    "BRANTFORD TS SC3": "SOUTHWEST",
    # Dofasco steel works: Bayfront and Kenilworth plants, Hamilton waterfront.
    "DOFASCO BAYFRONT CTS 1X7DRA_SW": "TORONTO",
    "DOFASCO KENILWORTH CTS 7Y6DRA": "TORONTO",
    # Elora is in Wellington County beside Guelph.
    "ELORA JCT 656D6V-MSO": "SOUTHWEST",
    # Erindale and Meadowvale are Mississauga neighbourhoods.
    "ERINDALE TS SC6": "TORONTO",
    "MEADOWVALE TS SC2": "TORONTO",
    # The town of Essa is the ESSA zone itself.
    "ESSA TS SC21": "ESSA",
    # Galt is the Cambridge district of Waterloo Region.
    "GALT TS SC1": "SOUTHWEST",
    # Gerrard is an east-Toronto street corridor.
    "GERRARD TS JA2": "TORONTO",
    # Kenora is the NORTHWEST zone hub (previously missing despite t4 usage).
    "KENORA TS 34-K21W": "NORTHWEST",
    # McMaster University campus load, West Hamilton.
    "MCMASTER CTS T1_LF_DRA_SW": "TORONTO",
    # Napanee is a Lennox & Addington town beside Kingston.
    "NAPANEE GENERATING STATION D1D2": "EAST",
    # Rexdale (Etobicoke) and Runnymede (Toronto) are Toronto districts.
    "REXDALE TS SC1": "TORONTO",
    "RUNNYMEDE TS SC1J": "TORONTO",
    # The Nanticoke coking plant sits in Haldimand next to Niagara Falls.
    "U.S. STEEL NANTICOKE CTS T1_LF_DRA_SW": "NIAGARA",
    # Wallaceburg is a Chatham-Kent town.
    "WALLACEBURG TS L35C-TEMP1": "SOUTHWEST",
    # The Weyerhaeuser mill referenced here is the Dryden pulp/paper site.
    "WEYERHAEUSER DRYDEN CTS T1_LF_DRA_SW": "NORTHWEST",
}

# Opaque EMS device codes, MISO wave bookings and empty/garbage names must
# keep resolving to UNKNOWN - never guessed or silently dropped.
OPAQUE_OR_UNMAPPED_EQUIPMENT = [
    "A6C.ADXAJ",
    "AK TS 659T1-A6C",
    "BASIN RVSC 52",
    "D3A.THXGI",
    "MISO WAVE E0STAFFD-110.B2",
    "X520B.BOXLE",
    "",
    "   ",
    "Totally Unknown Thing",
]


@pytest.mark.parametrize("name,expected_zone", sorted(EQUIPMENT_ZONE_PINS.items()))
def test_extended_equipment_names_resolve_to_their_zone(name, expected_zone):
    """Every equipment-name added to the prefix map resolves to its zone."""
    client = IESOTxOutagesClient(MagicMock())
    assert client._derive_zone_from_equipment(name) == expected_zone


@pytest.mark.parametrize("name", OPAQUE_OR_UNMAPPED_EQUIPMENT)
def test_opaque_and_unmapped_equipment_keeps_honest_unknown(name):
    """Codes without published geography still resolve UNKNOWN honestly."""
    client = IESOTxOutagesClient(MagicMock())
    assert client._derive_zone_from_equipment(name) == "UNKNOWN"


def test_existing_known_prefix_mappings_are_not_regressed():
    """Pre-existing pins keep resolving after the map extension."""
    client = IESOTxOutagesClient(MagicMock())
    derive = client._derive_zone_from_equipment
    assert derive("FORT WILLIAM") == "NORTHWEST"
    assert derive("FORT FRANCES") == "NORTHWEST"
    assert derive("THUNDER BAY") == "NORTHWEST"
    assert derive("HURON") == "WEST"
    assert derive("BRUCE") == "BRUCE"
    assert derive("TRAFALGAR") == "TORONTO"
    assert derive("SUDBURY") == "NORTHEAST"
    assert derive("B5G") == "UNKNOWN"


def test_parse_tx_outages_xml():
    client = IESOTxOutagesClient(MagicMock())
    data = client._parse_xml(SAMPLE_XML)

    assert data is not None
    assert data.delivery_date == "2026-06-14"
    assert len(data.outages) == 2

    outage1 = data.outages[0]
    assert outage1.equipment_name == "B5G"
    assert outage1.equipment_type == "LINE"
    # Zone derived from equipment name prefix mapping
    assert outage1.status == "IMPL"


def test_outages_by_zone():
    client = IESOTxOutagesClient(MagicMock())
    data = client._parse_xml(THREE_OUTAGE_XML)

    assert len(data.outages) == 3

    # Test getting outages by zone (zones derived from equipment name)
    ne_outages = data.get_outages_by_zone("NORTHEAST")
    assert ne_outages == []
    # B5G doesn't match a known prefix -> UNKNOWN
    unknown_outages = data.get_outages_by_zone("UNKNOWN")
    assert len(unknown_outages) > 0

    # K2K doesn't match a known prefix -> UNKNOWN
    k2k_outages = [o for o in data.outages if o.equipment_name == "K2K"]
    assert len(k2k_outages) == 1


def test_active_outages():
    client = IESOTxOutagesClient(MagicMock())
    data = client._parse_xml(THREE_OUTAGE_XML)

    # Active outages are those with status in (IMPL, ACTIVE, IN_PROGRESS)
    active = data.get_active_outages()
    assert len(active) == 2  # Two IMPL outages
    for o in active:
        assert o.status in ("IMPL", "ACTIVE", "IN_PROGRESS")


def test_capacity_impact_is_not_exposed():
    """The IESO feed carries no MW capacity, so no capacity API exists."""
    client = IESOTxOutagesClient(MagicMock())
    data = client._parse_xml(SAMPLE_XML)

    assert not hasattr(data, "get_total_capacity_impact")
    assert all(not hasattr(o, "capacity_mw") for o in data.outages)


def test_empty_outages():
    client = IESOTxOutagesClient(MagicMock())
    data = client._parse_xml(EMPTY_XML)

    assert len(data.outages) == 0
    assert data.get_active_outages() == []
    print("✅ test_empty_outages passed")


def test_active_status_constant_is_single_source_of_truth():
    """One constant defines 'active'; both counting paths filter through it."""
    from custom_components.ontario_energy_pricing.ieso_tx_outages import (
        ACTIVE_OUTAGE_STATUSES,
    )

    # IESO documents the lifecycle SUB -> STDY -> NEG -> AA -> RISK -> FA ->
    # IMPL; only IMPL means the equipment is actually out of service.
    # ACTIVE/IN_PROGRESS are defensive aliases this feed does not document.
    assert ACTIVE_OUTAGE_STATUSES == frozenset({"IMPL", "ACTIVE", "IN_PROGRESS"})

    client = IESOTxOutagesClient(MagicMock())
    data = client._parse_xml(LIFECYCLE_OUTAGE_XML)

    active = data.get_active_outages()
    assert len(active) == 2  # Both IMPL rows
    assert all(o.status in ACTIVE_OUTAGE_STATUSES for o in active)

    # The zone path must filter by the same constant instead of counting
    # every status recorded for the zone.
    northwest = data.get_outages_by_zone("NORTHWEST")
    assert len(northwest) == 4  # IMPL, AA, FA, SUB all in the zone
    northwest_active = data.get_active_outages_by_zone("NORTHWEST")
    assert len(northwest_active) == 1
    assert northwest_active[0].status == "IMPL"


def test_pre_implementation_statuses_are_not_active():
    """AA/FA/STDY/SUB/RISK/NEG are approval or study states, not active."""
    from custom_components.ontario_energy_pricing.ieso_tx_outages import (
        ACTIVE_OUTAGE_STATUSES,
    )

    for status in ("SUB", "STDY", "NEG", "AA", "RISK", "FA"):
        assert status not in ACTIVE_OUTAGE_STATUSES


if __name__ == "__main__":
    test_parse_tx_outages_xml()
    test_outages_by_zone()
    test_active_outages()
    test_capacity_impact_is_not_exposed()
    test_empty_outages()
    print("\n🎉 All TxOutages tests passed!")
