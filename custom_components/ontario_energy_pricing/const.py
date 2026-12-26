"""Constants for the Ontario Energy Pricing integration."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Final

DOMAIN: Final = "ontario_energy_pricing"
LOGGER = logging.getLogger(__name__)

# IESO LMP (Real-Time Ontario Zonal Price) Configuration
IESO_LMP_NAMESPACE: Final = "http://www.ieso.ca/schema"

# IESO Global Adjustment Configuration
IESO_GA_NAMESPACE: Final = "http://www.ieso.ca/schema"
IESO_DEFAULT_TIMEOUT: Final = 30  # seconds

# Update Intervals (seconds)
UPDATE_INTERVAL_LMP: Final = 270  # 4 minutes 30 seconds

# Per-feed polling cadences (seconds). The DataUpdateCoordinator still ticks
# at UPDATE_INTERVAL_LMP, but each feed is only re-fetched once its own
# cadence has elapsed; feeds inside their window reuse the last known value.
# IESO publishes the feeds at different native rates, so the best-effort
# supplementary feeds refresh far less often than the price feeds.
CADENCE_FAST: Final = UPDATE_INTERVAL_LMP  # LMP / Global Adjustment (~5-min feeds)

FEED_UPDATE_CADENCES: Final[dict[str, int]] = {
    "lmp": CADENCE_FAST,
    "ga": CADENCE_FAST,
    "predispatch": 1800,  # day-ahead / hour-ahead reports: refreshed roughly hourly
    "gen_output": 1800,  # actual fuel-mix generation: hourly actuals
    "shadow_prices": 1800,  # shadow-price report cadence
    "tx_limits": 1800,  # zonal transfer-limit report cadence
    "intertie_lmp": 900,  # intertie zonal prices; underlying data updates ~5-minutely
    "demand_zonal": 900,  # zonal demand; underlying data updates ~5-minutely
    "tx_outages": 3600,  # outage-status report: refreshed a few times a day
}

# Default Values
DEFAULT_ADMIN_FEE: Final = 0.0

# Configuration Keys
CONF_ADMIN_FEE: Final = "admin_fee"
CONF_LOCATION: Final = "location"
CONF_WINDOW_HOURS: Final = "window_hours"
CONF_CHEAPEST_WINDOWS: Final = "cheapest_windows"

# Threshold defaults used by binary_sensor.py
DEFAULT_OUTAGE_COUNT_THRESHOLD: Final = 5  # count
DEFAULT_SHADOW_PRICE_AVERAGE_THRESHOLD: Final = 10.0  # $/MWh
DEFAULT_SHADOW_PRICE_MAX_THRESHOLD: Final = 20.0  # $/MWh
DEFAULT_BINDING_CONSTRAINTS_THRESHOLD: Final = 3  # count
DEFAULT_ARBITRAGE_SPREAD_THRESHOLD: Final = 15.0  # $/MWh
DEFAULT_DEMAND_ANOMALY_THRESHOLD_PERCENT: Final = 20.0  # %
DEFAULT_DEMAND_HISTORY_SIZE: Final = 27  # intervals (~2 hours at 5-min intervals)

# Stable option-flow keys for the configurable thresholds
CONF_OUTAGE_COUNT_THRESHOLD: Final = "outage_count_threshold"
CONF_SHADOW_PRICE_AVERAGE_THRESHOLD: Final = "shadow_price_average_threshold"
CONF_SHADOW_PRICE_MAX_THRESHOLD: Final = "shadow_price_max_threshold"
CONF_BINDING_CONSTRAINTS_THRESHOLD: Final = "binding_constraints_threshold"
CONF_ARBITRAGE_SPREAD_THRESHOLD: Final = "arbitrage_spread_threshold"
CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT: Final = "demand_anomaly_threshold_percent"
CONF_DEMAND_HISTORY_SIZE: Final = "demand_history_size"

# Validation bounds for each threshold option
MIN_OUTAGE_COUNT_THRESHOLD: Final = 0  # count
MAX_OUTAGE_COUNT_THRESHOLD: Final = 100  # count
MIN_SHADOW_PRICE_AVERAGE_THRESHOLD: Final = 0.0  # $/MWh
MAX_SHADOW_PRICE_AVERAGE_THRESHOLD: Final = 1000.0  # $/MWh
MIN_SHADOW_PRICE_MAX_THRESHOLD: Final = 0.0  # $/MWh
MAX_SHADOW_PRICE_MAX_THRESHOLD: Final = 1000.0  # $/MWh
MIN_BINDING_CONSTRAINTS_THRESHOLD: Final = 0  # count
MAX_BINDING_CONSTRAINTS_THRESHOLD: Final = 100  # count
MIN_ARBITRAGE_SPREAD_THRESHOLD: Final = 0.0  # $/MWh
MAX_ARBITRAGE_SPREAD_THRESHOLD: Final = 500.0  # $/MWh
MIN_DEMAND_ANOMALY_THRESHOLD_PERCENT: Final = 0.0  # %
MAX_DEMAND_ANOMALY_THRESHOLD_PERCENT: Final = 500.0  # %
MIN_DEMAND_HISTORY_SIZE: Final = 5  # intervals (minimum needed for anomaly detection)
MAX_DEMAND_HISTORY_SIZE: Final = 288  # intervals (24 hours at 5-min intervals)

# Default value and validation bounds per threshold option key
THRESHOLD_DEFAULTS: Final = {
    CONF_OUTAGE_COUNT_THRESHOLD: DEFAULT_OUTAGE_COUNT_THRESHOLD,
    CONF_SHADOW_PRICE_AVERAGE_THRESHOLD: DEFAULT_SHADOW_PRICE_AVERAGE_THRESHOLD,
    CONF_SHADOW_PRICE_MAX_THRESHOLD: DEFAULT_SHADOW_PRICE_MAX_THRESHOLD,
    CONF_BINDING_CONSTRAINTS_THRESHOLD: DEFAULT_BINDING_CONSTRAINTS_THRESHOLD,
    CONF_ARBITRAGE_SPREAD_THRESHOLD: DEFAULT_ARBITRAGE_SPREAD_THRESHOLD,
    CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT: DEFAULT_DEMAND_ANOMALY_THRESHOLD_PERCENT,
    CONF_DEMAND_HISTORY_SIZE: DEFAULT_DEMAND_HISTORY_SIZE,
}

THRESHOLD_BOUNDS: Final = {
    CONF_OUTAGE_COUNT_THRESHOLD: (
        MIN_OUTAGE_COUNT_THRESHOLD,
        MAX_OUTAGE_COUNT_THRESHOLD,
    ),
    CONF_SHADOW_PRICE_AVERAGE_THRESHOLD: (
        MIN_SHADOW_PRICE_AVERAGE_THRESHOLD,
        MAX_SHADOW_PRICE_AVERAGE_THRESHOLD,
    ),
    CONF_SHADOW_PRICE_MAX_THRESHOLD: (
        MIN_SHADOW_PRICE_MAX_THRESHOLD,
        MAX_SHADOW_PRICE_MAX_THRESHOLD,
    ),
    CONF_BINDING_CONSTRAINTS_THRESHOLD: (
        MIN_BINDING_CONSTRAINTS_THRESHOLD,
        MAX_BINDING_CONSTRAINTS_THRESHOLD,
    ),
    CONF_ARBITRAGE_SPREAD_THRESHOLD: (
        MIN_ARBITRAGE_SPREAD_THRESHOLD,
        MAX_ARBITRAGE_SPREAD_THRESHOLD,
    ),
    CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT: (
        MIN_DEMAND_ANOMALY_THRESHOLD_PERCENT,
        MAX_DEMAND_ANOMALY_THRESHOLD_PERCENT,
    ),
    CONF_DEMAND_HISTORY_SIZE: (
        MIN_DEMAND_HISTORY_SIZE,
        MAX_DEMAND_HISTORY_SIZE,
    ),
}


def resolve_thresholds(
    options: Mapping[str, Any] | None,
) -> dict[str, float | int]:
    """Resolve configured threshold options with backward-compatible defaults.

    Missing, non-numeric or out-of-range values fall back to the default for
    that option so existing config entries keep their previous behaviour.
    """
    resolved: dict[str, float | int] = {}
    for key, default in THRESHOLD_DEFAULTS.items():
        raw = options.get(key) if isinstance(options, Mapping) else None
        if raw is None or isinstance(raw, bool):
            value: float | int = default
        elif isinstance(default, int):
            try:
                value = int(raw)
            except (TypeError, ValueError):
                value = default
        else:
            try:
                value = float(raw)
            except (TypeError, ValueError):
                value = default
        low, high = THRESHOLD_BOUNDS[key]
        if not low <= value <= high:
            value = default
        resolved[key] = value
    return resolved


def get_threshold(options: Mapping[str, Any] | None, key: str) -> float | int:
    """Return one resolved threshold value for an option key."""
    return resolve_thresholds(options)[key]


# Entity IDs
SENSOR_CURRENT_LMP: Final = "current_lmp"
SENSOR_HOUR_AVG_LMP: Final = "hour_average_lmp"
SENSOR_GLOBAL_ADJUSTMENT: Final = "global_adjustment"
SENSOR_TOTAL_RATE: Final = "total_rate"

# Cheapest window defaults
DEFAULT_WINDOW_HOURS: Final = 3
MIN_WINDOW_HOURS: Final = 1
MAX_WINDOW_HOURS: Final = 24


def resolve_window_hours(window: Mapping[str, Any] | None) -> int:
    """Resolve a cheapest-hours window's hours with a backward-compatible default.

    Missing windows, missing keys, non-numeric, boolean or out-of-range values
    fall back to DEFAULT_WINDOW_HOURS so legacy stored windows keep working.
    """
    raw = window.get(CONF_WINDOW_HOURS) if isinstance(window, Mapping) else None
    if raw is None or isinstance(raw, bool):
        return DEFAULT_WINDOW_HOURS
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_WINDOW_HOURS
    if not MIN_WINDOW_HOURS <= value <= MAX_WINDOW_HOURS:
        return DEFAULT_WINDOW_HOURS
    return value


# IESO Zone Mapping - Map Ontario locations to IESO zones
# Zones from: RealtimeZonalEnergyPrices feed
IESO_ZONES: Final = [
    "EAST",
    "ESSA",
    "NIAGARA",
    "NORTHEAST",
    "NORTHWEST",
    "OTTAWA",
    "SOUTHWEST",
    "TORONTO",
    "WEST",
]

# Location to zone mapping (simplified - city -> zone)
# For more precise mapping, would need postal code / address lookup
LOCATION_TO_ZONE: Final = {
    # TORONTO zone
    "toronto": "TORONTO",
    "oakville": "TORONTO",
    "mississauga": "TORONTO",
    "brampton": "TORONTO",
    "markham": "TORONTO",
    "vaughan": "TORONTO",
    "richmond hill": "TORONTO",
    "ajax": "TORONTO",
    "pickering": "TORONTO",
    "whitby": "TORONTO",
    "oshawa": "TORONTO",
    "burlington": "TORONTO",
    "hamilton": "TORONTO",
    "caledon": "TORONTO",
    "king": "TORONTO",
    "aurora": "TORONTO",
    "newmarket": "TORONTO",
    "east guilimbury": "TORONTO",
    "georgina": "TORONTO",
    # OTTAWA zone
    "ottawa": "OTTAWA",
    "kanata": "OTTAWA",
    "orleans": "OTTAWA",
    "nepean": "OTTAWA",
    "barrhaven": "OTTAWA",
    "stittsville": "OTTAWA",
    # NIAGARA zone
    "niagara falls": "NIAGARA",
    "st. catharines": "NIAGARA",
    "welland": "NIAGARA",
    "fort erie": "NIAGARA",
    "niagara-on-the-lake": "NIAGARA",
    "grimsby": "NIAGARA",
    # SOUTHWEST zone
    "london": "SOUTHWEST",
    "kitchener": "SOUTHWEST",
    "waterloo": "SOUTHWEST",
    "cambridge": "SOUTHWEST",
    "guelph": "SOUTHWEST",
    "windsor": "SOUTHWEST",
    "sarnia": "SOUTHWEST",
    "stratford": "SOUTHWEST",
    "woodstock": "SOUTHWEST",
    "chatham": "SOUTHWEST",
    "leamington": "SOUTHWEST",
    # EAST zone
    "kingston": "EAST",
    "belleville": "EAST",
    "peterborough": "EAST",
    "cobourg": "EAST",
    "port hope": "EAST",
    "brockville": "EAST",
    "cornwall": "EAST",
    # ESSA zone
    "barrie": "ESSA",
    "orillia": "ESSA",
    "midland": "ESSA",
    "collingwood": "ESSA",
    "wasaga beach": "ESSA",
    "innisfil": "ESSA",
    # NORTHEAST zone
    "sudbury": "NORTHEAST",
    "north bay": "NORTHEAST",
    "timmins": "NORTHEAST",
    "sault ste. marie": "NORTHEAST",
    # NORTHWEST zone
    "thunder bay": "NORTHWEST",
    "kenora": "NORTHWEST",
    "dryden": "NORTHWEST",
    "fort frances": "NORTHWEST",
    "sioux lookout": "NORTHWEST",
    # WEST zone
    "owen sound": "WEST",
    "blue mountains": "WEST",
    "meaford": "WEST",
    # Additional towns pinned by tests/test_const.py (zone-mapping extension).
    "elliot lake": "NORTHEAST",
    "port colborne": "NIAGARA",
}

# Sorted unique location names for dropdown
LOCATION_OPTIONS: Final = sorted(LOCATION_TO_ZONE.keys())


def _normalize_location(location: str) -> str:
    """Normalize a location for lookup.

    Lowercases, treats hyphens as spaces, collapses whitespace, and strips
    trailing province tokens ("ontario" / "on") as whole words.
    """
    normalized = " ".join(location.lower().replace("-", " ").split())
    tokens = normalized.split()
    while tokens and tokens[-1] in {"ontario", "on"}:
        tokens.pop()
    return " ".join(tokens)


def get_zone_from_location(location: str) -> str:
    """
    Map a location string to an IESO zone.

    Args:
        location: User-provided location (e.g., "Oakville, Ontario")

    Returns:
        IESO zone name (e.g., "TORONTO"), defaults to "TORONTO" if unknown
    """
    if not location:
        return "TORONTO"

    normalized = _normalize_location(location)

    # Try exact match first (normalizing both sides so hyphen/space variants
    # such as "niagara-on-the-lake" and "niagara on the lake" are equivalent)
    for city, zone in LOCATION_TO_ZONE.items():
        if _normalize_location(city) == normalized:
            return zone

    # Try partial match (e.g., "oakville, ontario" -> "oakville")
    for city, zone in LOCATION_TO_ZONE.items():
        if _normalize_location(city) in normalized:
            return zone

    # Default to Toronto (most populous). Never log the raw location: it is
    # user-supplied and may embed personal information, so the warning reports
    # only the zone-resolution outcome.
    LOGGER.warning("Location did not match any known city; defaulting to TORONTO zone")
    return "TORONTO"
