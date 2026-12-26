"""IESO GenOutputCapability (near-real-time fuel mix) client.

Parses the live PUB_GenOutputCapability.xml feed: a single live file (no
date in the filename) rewritten roughly hourly, carrying the current day's
COMPLETED delivery hours. Each publication holds about 190 <Generator> rows
with per-hour <EnergyMW> actual output and, optionally, <Capabilities>
available-capacity rows.

Delivery hour H covers wall-clock [H-1, H) Eastern -- the same convention as
the GenOutputbyFuelHourly history feed parsed by ieso_gen_output.py.

Design choices (deliberate, tested in tests/test_gen_output_capability.py):

- <Capabilities>/<AvailCapacity> values are NOT parsed: the fuel-mix sensors
  consume generation MW only, available capacity is a different quantity,
  and skipping it keeps the model small. Capability <Hour> values therefore
  never leak into the parsed hour keys.
- Unknown <FuelType> values are aggregated under OTHER instead of dropped.
  The live feed currently emits exactly BIOFUEL, GAS, HYDRO, NUCLEAR, OTHER,
  SOLAR and WIND (1:1 with the integration's fuel sensors), but folding
  unknown types into OTHER guarantees the per-hour total never silently
  loses MW if IESO introduces a new type.
- Rows with missing, empty or non-numeric <EnergyMW> are skipped: missing
  data is never fabricated as a plausible 0 MW. A <Generator> without a
  usable <FuelType> is skipped entirely (no fuel attribution possible).
- <Date> is required (the snapshot cannot be placed in time without it);
  <CreatedAt> is informational metadata and its absence only yields None.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Final

import aiohttp

from .exceptions import IESOPredispatchError, OntarioEnergyPricingError
from .ieso_http import describe_error, fetch_text

IESO_GEN_OUTPUT_CAPABILITY_URL: Final = "https://reports-public.ieso.ca/public/GenOutputCapability/PUB_GenOutputCapability.xml"

# This feed is published under the IMO schema namespace, NOT the ieso.ca
# namespace the other IESO clients use (IESO_LMP_NAMESPACE). ElementTree
# matches on the fully-qualified name, so the prefix must be mapped here.
IMO_GEN_OUTPUT_NAMESPACE: Final = "http://www.theIMO.com/schema"

# Fuel types the integration's sensors model. Anything else folds into OTHER.
KNOWN_FUEL_TYPES: Final = frozenset(
    {"BIOFUEL", "GAS", "HYDRO", "NUCLEAR", "OTHER", "SOLAR", "WIND"}
)


@dataclass
class HourlyFuelTotals:
    """Aggregated generation MW per fuel for one delivery hour."""

    hour: int  # 1-24, covering wall-clock [hour-1, hour) Eastern
    fuels: dict[str, float] = field(default_factory=dict)

    def get_fuel(self, fuel_type: str) -> float | None:
        """Return aggregated MW for one fuel type, or None if absent."""
        return self.fuels.get(fuel_type.strip().upper())

    def total_mw(self) -> float:
        """Total generation across all fuels (MW)."""
        return sum(self.fuels.values())


@dataclass
class GenOutputCapabilityData:
    """GenOutputCapability snapshot: the current day's completed hours."""

    date: date
    created_at: datetime | None = None
    hours: dict[int, HourlyFuelTotals] = field(default_factory=dict)

    def get_hour(self, hour: int) -> HourlyFuelTotals | None:
        """Get fuel totals for a specific delivery hour (1-24)."""
        return self.hours.get(hour)

    def latest_hour_number(self) -> int | None:
        """Highest completed delivery hour in the snapshot, or None."""
        return max(self.hours, default=None)

    def latest_totals(self) -> HourlyFuelTotals | None:
        """Coordinator API: fuel totals for the latest available hour."""
        latest = self.latest_hour_number()
        if latest is None:
            return None
        return self.hours.get(latest)


class GenOutputCapabilityClient:
    """Client for fetching IESO GenOutputCapability fuel-mix data."""

    def __init__(self, session: aiohttp.ClientSession, timeout: int = 30) -> None:
        """Initialize the client."""
        self._session = session
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    async def fetch(self) -> GenOutputCapabilityData:
        """Fetch and parse the GenOutputCapability feed."""
        try:
            content = await fetch_text(
                self._session,
                IESO_GEN_OUTPUT_CAPABILITY_URL,
                timeout=self._timeout,
            )
        except Exception as err:
            raise IESOPredispatchError(
                f"Failed to fetch gen output capability: {describe_error(err)}"
            ) from err

        return self._parse_xml(content)

    def _parse_xml(self, xml_content: str) -> GenOutputCapabilityData:
        """Parse the GenOutputCapability XML into per-hour fuel totals."""
        try:
            root = ET.fromstring(xml_content)
            ns = {"ns": IMO_GEN_OUTPUT_NAMESPACE}

            # Parse feed date (required: without it the snapshot cannot be
            # placed in time, so a missing Date is a typed failure).
            date_elem = root.find(".//ns:Date", ns)
            if date_elem is None or not date_elem.text or not date_elem.text.strip():
                raise IESOPredispatchError("Missing Date in gen output capability")
            try:
                feed_date = date.fromisoformat(date_elem.text.strip())
            except ValueError as err:
                raise IESOPredispatchError(f"Invalid Date format: {err}") from err

            # CreatedAt is informational metadata: tolerate absence/garbage.
            created_elem = root.find(".//ns:CreatedAt", ns)
            created_at: datetime | None = None
            if (
                created_elem is not None
                and created_elem.text
                and created_elem.text.strip()
            ):
                try:
                    created_at = datetime.fromisoformat(created_elem.text.strip())
                except ValueError:
                    created_at = None

            data = GenOutputCapabilityData(date=feed_date, created_at=created_at)

            for generator in root.findall(".//ns:Generators/ns:Generator", ns):
                fuel_elem = generator.find("ns:FuelType", ns)
                if (
                    fuel_elem is None
                    or not fuel_elem.text
                    or not fuel_elem.text.strip()
                ):
                    # No fuel attribution possible: skip the whole generator.
                    continue
                fuel = fuel_elem.text.strip().upper()
                if fuel not in KNOWN_FUEL_TYPES:
                    # Unknown types fold into OTHER so totals never lose MW.
                    fuel = "OTHER"

                outputs = generator.find("ns:Outputs", ns)
                if outputs is None:
                    continue

                for output in outputs.findall("ns:Output", ns):
                    hour_elem = output.find("ns:Hour", ns)
                    if hour_elem is None or not hour_elem.text:
                        continue
                    try:
                        hour = int(hour_elem.text)
                    except ValueError:
                        continue
                    if not 1 <= hour <= 24:
                        continue

                    energy_elem = output.find("ns:EnergyMW", ns)
                    # A row without usable EnergyMW text is malformed: skip it
                    # instead of crashing or inventing a 0 MW generation entry.
                    if (
                        energy_elem is None
                        or not energy_elem.text
                        or not energy_elem.text.strip()
                    ):
                        continue
                    try:
                        mw = float(energy_elem.text)
                    except ValueError:
                        continue

                    totals = data.hours.get(hour)
                    if totals is None:
                        totals = HourlyFuelTotals(hour=hour)
                        data.hours[hour] = totals
                    totals.fuels[fuel] = totals.fuels.get(fuel, 0.0) + mw

            return data

        except ET.ParseError as err:
            raise IESOPredispatchError(
                f"Failed to parse gen output capability XML: {err}"
            ) from err
        except OntarioEnergyPricingError:
            # Internal typed failures must stay typed; never re-wrap them
            # behind the generic "Unexpected error" message.
            raise
        except Exception as err:
            raise IESOPredispatchError(
                f"Unexpected error parsing gen output capability: {err}"
            ) from err
