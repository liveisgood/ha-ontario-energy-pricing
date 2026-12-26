"""IESO Demand Zonal Client.

Provides real-time demand data by zone from IESO.
Real feed format: CSV with columns Date,Hour,Interval,Ontario Demand,NORTHWEST,NORTHEAST,...
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

import aiohttp

from .exceptions import IESOPredispatchError
from .ieso_http import describe_error, fetch_text

IESO_DEMAND_ZONAL_URL: Final = (
    "https://reports-public.ieso.ca/public/RealtimeDemandZonal/"
    "PUB_RealtimeDemandZonal.csv"
)

# Known IESO zones from the CSV column headers
IESO_ZONE_COLUMNS: Final = [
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
]

# " CREATED AT YYYY/MM/DD HH:MM:SS " metadata line; both dash and slash
# date separators occur in the wild, so accept either.
_CREATED_AT_PATTERN: Final = re.compile(
    r"^\s*CREATED\s+AT\s+(\d{4})[-/](\d{1,2})[-/](\d{1,2})"
    r"\s+(\d{1,2}):(\d{2})(?::(\d{2}))?",
    re.IGNORECASE,
)


def _parse_created_at(lines: list[str]) -> datetime | None:
    """Extract the feed creation timestamp from the CSV header lines."""
    for line in lines[:6]:
        match = _CREATED_AT_PATTERN.match(line.strip())
        if match is None:
            continue
        year, month, day, hour, minute, second = match.groups()
        try:
            return datetime(
                int(year),
                int(month),
                int(day),
                int(hour),
                int(minute),
                int(second) if second else 0,
            )
        except ValueError:
            return None
    return None


@dataclass(frozen=True, slots=True)
class IESODemandZoneData:
    """Demand data for a specific zone."""

    zone: str
    timestamp: datetime
    demand_mw: float


@dataclass(frozen=True, slots=True)
class IESODemandZonalData:
    """Complete demand zonal data."""

    demand_data: list[IESODemandZoneData] = field(default_factory=list)
    # Wall-clock time the IESO report was generated (" CREATED AT ..." line).
    created_at: datetime | None = None

    def get_demand_by_zone(self, zone: str) -> list[IESODemandZoneData]:
        """Get demand data for a specific zone."""
        return [d for d in self.demand_data if d.zone.upper() == zone.upper()]

    def get_latest_demand_by_zone(self, zone: str) -> IESODemandZoneData | None:
        """Get the most recent demand data for a specific zone."""
        zone_data = self.get_demand_by_zone(zone)
        if not zone_data:
            return None
        return max(zone_data, key=lambda x: x.timestamp)

    def get_zones(self) -> list[str]:
        """Get list of zones available."""
        return list({d.zone for d in self.demand_data})


class IESODemandZonalClient:
    """Client for fetching IESO Demand Zonal data."""

    def __init__(self, session: aiohttp.ClientSession, timeout: int = 30) -> None:
        """Initialize the client."""
        self._session = session
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    async def fetch(self) -> IESODemandZonalData:
        """Fetch and parse demand zonal data."""
        try:
            content = await fetch_text(
                self._session, IESO_DEMAND_ZONAL_URL, timeout=self._timeout
            )
        except Exception as err:
            raise IESOPredispatchError(
                f"Failed to fetch demand zonal data: {describe_error(err)}"
            ) from err

        return self._parse_csv(content)

    def _parse_csv(self, csv_content: str) -> IESODemandZonalData:
        """Parse demand zonal CSV.

        Real IESO format (first 4 lines are header):
          Line 0: "Ontario Real-Time 5 Minute Zonal Demand Report"
          Line 1: " CREATED AT YYYY/MM/DD HH:MM:SS "
          Line 2: "FOR YYYY"
          Line 3: "Date,Hour,Interval,Ontario Demand,NORTHWEST,NORTHEAST,..."
          Line 4+: data rows (chronological, full-year cumulative)

        The IESO CSV is a **cumulative year-to-date** file (~9 MB, hundreds of
        thousands of rows). Consumers (the Demand Anomaly binary sensor) only
        need the **latest 5-minute interval** — the sensor keeps its own rolling
        history deque for trend detection. Parsing every row would allocate
        hundreds of thousands of dataclass objects every update cycle (memory
        explosion) and the downstream ``sum(demand_mw ...)`` would total the
        entire year instead of the current interval. We therefore scan from the
        end and keep only the most recent valid data row (one entry per zone).
        """
        demand_data: list[IESODemandZoneData] = []

        lines = csv_content.strip().split("\n")
        created_at = _parse_created_at(lines)
        if len(lines) < 5:  # Need at least 4 header lines + 1 data row
            return IESODemandZonalData(demand_data=demand_data, created_at=created_at)

        # Line 3 is the CSV column header
        header_line = lines[3].strip().replace("\r", "")
        columns = [c.strip() for c in header_line.split(",")]

        # Find which column indices correspond to zone columns
        zone_column_indices: dict[str, int] = {}
        known_zones = {z.upper() for z in IESO_ZONE_COLUMNS}
        for idx, col in enumerate(columns):
            col_upper = col.upper()
            if col_upper in known_zones:
                zone_column_indices[col_upper] = idx

        if not zone_column_indices:
            return IESODemandZonalData(demand_data=demand_data, created_at=created_at)

        max_col = max(zone_column_indices.values())

        # Scan from the end for the most recent valid data row. The file is
        # chronological so the last valid row is the latest interval.
        latest_parts: list[str] | None = None
        for line in reversed(lines[4:]):
            line = line.strip().replace("\r", "")
            if not line:
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) <= max_col:
                continue
            # Validate date/hour/interval columns parse correctly.
            try:
                int(parts[1])
                int(parts[2])
                datetime.strptime(parts[0], "%Y-%m-%d")
            except (ValueError, IndexError):
                continue
            latest_parts = parts
            break

        if latest_parts is None:
            return IESODemandZonalData(demand_data=demand_data, created_at=created_at)

        date_str = latest_parts[0]
        hour = int(latest_parts[1])
        interval = int(latest_parts[2])
        base_date = datetime.strptime(date_str, "%Y-%m-%d")
        # IESO hours are 1-24, subtract 1 to get 0-23; interval 1-12 -> 5-min
        from datetime import timedelta

        minutes = (hour - 1) * 60 + (interval - 1) * 5
        timestamp = base_date + timedelta(minutes=minutes)

        # Extract demand for each zone for this latest interval only.
        # NOTE: The IESO RealtimeDemandZonal CSV publishes demand in units of
        # 0.1 MW (verified against IESO RealtimeTotals XML which reports
        # Ontario Demand ~18,900 MW while this CSV's matching peak is ~2,150).
        # Multiply by 10 to convert to true MW so downstream attributes are
        # labelled correctly. The Demand Anomaly sensor is relative
        # (median comparison) so it is unaffected by the scale, but the
        # published `total_demand_mw` / `demand_by_zone` attributes must be MW.
        for zone_name_upper, col_idx in zone_column_indices.items():
            try:
                demand_str = latest_parts[col_idx].strip()
                if not demand_str:
                    continue
                demand_mw = float(demand_str) * 10.0
            except (ValueError, IndexError):
                continue
            demand_data.append(
                IESODemandZoneData(
                    zone=zone_name_upper,
                    timestamp=timestamp,
                    demand_mw=demand_mw,
                )
            )

        return IESODemandZonalData(demand_data=demand_data, created_at=created_at)
