"""IESO Transmission Facility Outage Limits Client.

Parses IESO's own assessment of which transmission interfaces have
outage-induced capacity reductions. This is the grid operator's engineers
saying "this outage matters" — far more meaningful than counting raw
outage requests.

Two feeds cover different horizons:
  - TxLimitsOutage0to2Days:  near-term (next 0-2 days) — actionable
  - TxLimitsOutage3to34Days:  medium-term (3-34 days) — planning

Both are merged and deduplicated. Only limits that are **active now**
(start <= now <= end) and **outage-induced** (Comments contain "O/S",
excluding "Internal System Conditions") are retained.

Both feeds are required for a complete snapshot. A fetch or parse failure is
raised instead of being treated as "no active limits", so the coordinator can
keep the previous snapshot rather than turn the outage-risk sensor off.

Internal interfaces are mapped to the IESO zone(s) they affect so the
Outage Risk binary sensor can report zone-specific risk. Intertie limits
(provincial import/export) are kept as informational attributes but do
not trigger the zone-specific sensor.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final
from zoneinfo import ZoneInfo

import aiohttp

from .exceptions import IESOPredispatchError
from .ieso_http import fetch_text

IESO_TX_LIMITS_URLS: Final = (
    (
        "https://reports-public.ieso.ca/public/TxLimitsOutage0to2Days/"
        "PUB_TxLimitsOutage0to2Days.xml"
    ),
    (
        "https://reports-public.ieso.ca/public/TxLimitsOutage3to34Days/"
        "PUB_TxLimitsOutage3to34Days.xml"
    ),
)

IESO_LMP_NAMESPACE: Final = "http://www.ieso.ca/schema"

# Map interface-name keywords -> IESO zones the interface serves.
# Based on IESO interface definitions and Ontario transmission geography.
INTERFACE_ZONE_MAP: Final = {
    "OTTAWA": ("OTTAWA",),
    "KENORA": ("NORTHWEST",),
    "WAWA": ("NORTHEAST",),
    "MACKAY": ("NORTHEAST",),
    # Northern hydro corridor: Fort Frances / Whitedog Falls (Winnipeg River)
    # generation north of Dryden) sits in the NORTHWEST zone.
    "FORT FRANCES": ("NORTHWEST",),
    "WHITEDOG": ("NORTHWEST",),
    # St. Lawrence / Madawaska eastern river corridor interfaces serve the
    # EAST zone (Cornwall-Brockville-Renfrew side of the tie lines).
    "ST. LAWRENCE WEST": ("EAST",),
    "MADAWASKA": ("EAST",),
    # Chatham and the Dobbin Creek station area (Sarnia-Lambton) are
    # SOUTHWEST-zone load/export corridors.
    "CHATHAM": ("SOUTHWEST",),
    "DOBBIN": ("SOUTHWEST",),
    # Mississagi / Sudbury transfers separate the NORTHEAST from the rest.
    "MISSISSAGI": ("NORTHEAST",),
    "SUDBURY": ("NORTHEAST",),
    # Explicit Toronto-bounded flow interface.
    "FLOW EAST TO TORONTO": ("TORONTO",),
    # Virtual trading zonal limits are named after the zone they constrain.
    "VIRTUAL TRADING ZONAL LIMIT - NORTHEAST": ("NORTHEAST",),
    # Outaouais 230 kV ties and Chats Falls sit on the Ottawa River corridor.
    "OUTAOUAIS": ("OTTAWA",),
    "CHATS FALLS": ("OTTAWA",),
    # East-West Transfer East carries power into eastern load centres
    # including Toronto and Essa.
    "EAST-WEST TRANSFER EAST": ("EAST", "NORTHEAST", "TORONTO", "ESSA"),
    # East-West Transfer West affects western zones.
    "EAST-WEST TRANSFER WEST": ("NORTHWEST", "WEST"),
}


def _map_interface_to_zones(name: str) -> tuple[str, ...]:
    """Map an interface name to the zone(s) it affects.

    Names without a published geographic keyword (device codes like P502X,
    generic directions such as 'Flow South', or interties) honestly resolve
    to UNKNOWN instead of being guessed.
    """
    upper = name.upper()
    for key, zones in INTERFACE_ZONE_MAP.items():
        if key in upper:
            return zones
    return ("UNKNOWN",)


def _is_outage_induced(comments: str) -> bool:
    """Check if a limit is caused by an outage (O/S) vs normal conditions.

    IESO marks outage-induced limits with "O/S" (out of service) in Comments.
    "Internal System Conditions" = a normal operating limit, not an outage.
    """
    return "O/S" in comments.upper()


# IESO publishes outage-limit windows as naive local (Eastern) wall-clock
# stamps. Evaluating "active now" against a timezone-aware clock requires
# normalizing both sides into the report timezone first.
IESO_REPORT_TZ: Final = ZoneInfo("America/Toronto")


def _as_report_tz(value: datetime) -> datetime:
    """Return *value* as an aware America/Toronto timestamp.

    Naive feed stamps are IESO local wall-clock time, so the report timezone
    is attached to them; already-aware values are converted into it.
    """
    if value.tzinfo is None:
        return value.replace(tzinfo=IESO_REPORT_TZ)
    return value.astimezone(IESO_REPORT_TZ)


def _is_active_now(start_str: str, end_str: str, now: datetime) -> bool:
    """Check if a limit's date range covers *now*."""
    try:
        start = _as_report_tz(datetime.fromisoformat(start_str.strip()))
        end = _as_report_tz(datetime.fromisoformat(end_str.strip()))
        reference = _as_report_tz(now)
    except (ValueError, TypeError):
        return False
    return start <= reference <= end


@dataclass(frozen=True, slots=True)
class IESOTxLimit:
    """A single outage-induced transmission limit on an interface."""

    interface_name: str
    facility_type: str  # "Internal" or "Intertie"
    operating_limit_mw: float
    start_date: datetime
    end_date: datetime
    comments: str  # outage cause (e.g. "K21W O/S")
    zones: tuple[str, ...]  # zones affected ("UNKNOWN" if unmapped)

    @property
    def is_internal(self) -> bool:
        """True if this is an internal (zonal) interface, not an intertie."""
        return self.facility_type == "Internal"


@dataclass(frozen=True, slots=True)
class IESOTxLimitsData:
    """All active outage-induced transmission limits (deduplicated)."""

    limits: list[IESOTxLimit] = field(default_factory=list)

    def get_internal_for_zone(self, zone: str) -> list[IESOTxLimit]:
        """Get internal constraints affecting a specific zone."""
        zone_u = zone.upper()
        return [l for l in self.limits if l.is_internal and zone_u in l.zones]

    def get_intertie_limits(self) -> list[IESOTxLimit]:
        """Get intertie constraints (provincial import/export, informational)."""
        return [l for l in self.limits if not l.is_internal]


class IESOTxLimitsClient:
    """Client for fetching IESO Transmission Facility Outage Limits."""

    def __init__(self, session: aiohttp.ClientSession, timeout: int = 30) -> None:
        """Initialize the client."""
        self._session = session
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    async def fetch(self) -> IESOTxLimitsData:
        """Fetch and parse both TxLimitsOutage feeds, merge and deduplicate.

        Both feeds are required: a fetch or parse failure is propagated so the
        coordinator can keep its previous snapshot instead of seeing an empty one.
        """
        now = datetime.now(IESO_REPORT_TZ)
        seen: set[tuple] = set()
        limits: list[IESOTxLimit] = []

        for url in IESO_TX_LIMITS_URLS:
            content = await fetch_text(self._session, url, timeout=self._timeout)
            feed_limits = self._parse_xml(content, now)

            for limit in feed_limits:
                key = (
                    limit.interface_name,
                    limit.operating_limit_mw,
                    limit.start_date.isoformat(),
                    limit.end_date.isoformat(),
                )
                if key in seen:
                    continue
                seen.add(key)
                limits.append(limit)

        return IESOTxLimitsData(limits=limits)

    def _parse_xml(self, xml_content: str, now: datetime) -> list[IESOTxLimit]:
        """Parse a single TxLimitsOutage feed, returning active outage-induced limits."""
        try:
            root = ET.fromstring(xml_content)
        except ET.ParseError as err:
            raise IESOPredispatchError(f"Invalid XML: {err}") from err

        ns = {"ieso": IESO_LMP_NAMESPACE}
        limits: list[IESOTxLimit] = []

        for tfd in root.findall(".//ieso:TransmissionFacilityData", ns):
            tf_elem = tfd.find("ieso:TransmissionFacility", ns)
            facility = (
                tf_elem.text.strip() if tf_elem is not None and tf_elem.text else ""
            )

            for iface in tfd.findall("ieso:InterfaceData", ns):
                iname_elem = iface.find("ieso:InterfaceName", ns)
                limit_elem = iface.find("ieso:OperatingLimit", ns)
                start_elem = iface.find("ieso:StartDate", ns)
                end_elem = iface.find("ieso:EndDate", ns)
                comments_elem = iface.find("ieso:Comments", ns)

                if not all(
                    e is not None and e.text and e.text.strip()
                    for e in [iname_elem, limit_elem, start_elem, end_elem]
                ):
                    continue

                # Narrow for pyright (the all() guard above verified non-None).
                assert iname_elem is not None and iname_elem.text
                assert limit_elem is not None and limit_elem.text
                assert start_elem is not None and start_elem.text
                assert end_elem is not None and end_elem.text

                iname = iname_elem.text.strip()
                comments = (
                    comments_elem.text.strip()
                    if comments_elem is not None and comments_elem.text
                    else ""
                )

                # Only outage-induced limits (not "Internal System Conditions").
                if not _is_outage_induced(comments):
                    continue

                # Only limits active right now.
                if not _is_active_now(start_elem.text, end_elem.text, now):
                    continue

                try:
                    limit_mw = float(limit_elem.text)
                    start_dt = datetime.fromisoformat(start_elem.text.strip())
                    end_dt = datetime.fromisoformat(end_elem.text.strip())
                except (ValueError, TypeError):
                    continue

                limits.append(
                    IESOTxLimit(
                        interface_name=iname,
                        facility_type=facility,
                        operating_limit_mw=limit_mw,
                        start_date=start_dt,
                        end_date=end_dt,
                        comments=comments,
                        zones=_map_interface_to_zones(iname),
                    )
                )

        return limits
