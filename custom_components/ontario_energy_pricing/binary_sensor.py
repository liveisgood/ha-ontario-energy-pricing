"""Binary sensor platform for Ontario Energy Pricing."""

from __future__ import annotations

import logging
from collections import deque
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

try:
    from homeassistant.util import dt as dt_util
except ImportError:  # pragma: no cover - minimal test stubs lack util.dt
    dt_util = None

from .const import (
    CONF_ARBITRAGE_SPREAD_THRESHOLD,
    CONF_BINDING_CONSTRAINTS_THRESHOLD,
    CONF_CHEAPEST_WINDOWS,
    CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT,
    CONF_DEMAND_HISTORY_SIZE,
    CONF_OUTAGE_CAPACITY_THRESHOLD,
    CONF_OUTAGE_COUNT_THRESHOLD,
    CONF_SHADOW_PRICE_AVERAGE_THRESHOLD,
    CONF_SHADOW_PRICE_MAX_THRESHOLD,
    DOMAIN,
    resolve_thresholds,
)
from .coordinator import (
    OntarioEnergyPricingCoordinator,
    OntarioEnergyPricingData,
)
from .ieso_predispatch import select_next_cheapest_hours

LOGGER = logging.getLogger(__name__)


def _threshold(coordinator: Any, key: str) -> float | int:
    """Return a configured threshold with backward-compatible defaults."""
    return resolve_thresholds(getattr(coordinator, "thresholds", None))[key]


def _local_now(hass: HomeAssistant | None) -> datetime:
    """Return the current time in Home Assistant's configured timezone."""
    if dt_util is not None:
        return dt_util.now()
    tz_name = getattr(getattr(hass, "config", None), "time_zone", None)
    if isinstance(tz_name, str) and tz_name:
        try:
            return datetime.now(ZoneInfo(tz_name))
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return datetime.now().astimezone()


def _cheapest_window_view(
    data: Any,
    hass: HomeAssistant | None,
    num_hours: int,
) -> dict[str, object] | None:
    """Build the rolling next-N cheapest-hours view across today+tomorrow.

    Selection spans today's predispatch and tomorrow's day-ahead report,
    timezone-aware against Home Assistant's configured timezone: hours that
    have already elapsed are skipped, and a day-ahead report whose delivery
    date is not local tomorrow is ignored. Returns None when no fresh today
    forecast exists so the sensor reports unknown.
    """
    now = _local_now(hass)
    today = now.date().isoformat()
    tomorrow = (now.date() + timedelta(days=1)).isoformat()

    forecast_today = getattr(data, "forecast_today", None)
    delivery_date = getattr(forecast_today, "delivery_date", None)
    if not isinstance(delivery_date, str) or delivery_date != today:
        return None

    forecasts: list[Any] = [forecast_today]
    forecast_tomorrow = getattr(data, "forecast_tomorrow", None)
    tomorrow_delivery = getattr(forecast_tomorrow, "delivery_date", None)
    if isinstance(tomorrow_delivery, str) and tomorrow_delivery == tomorrow:
        forecasts.append(forecast_tomorrow)

    current_hour = _current_ieso_hour(data, hass)
    selected = select_next_cheapest_hours(forecasts, num_hours, today, current_hour)

    tz = now.tzinfo
    midnight = datetime(now.year, now.month, now.day, tzinfo=tz)

    def slot_index(ref: Any) -> int:
        """Absolute hour slot of a selection, counted from local midnight."""
        ref_date = date.fromisoformat(str(ref.delivery_date))
        day_offset = (ref_date - now.date()).days
        return day_offset * 24 + (int(ref.hour) - 1)

    windows: list[tuple[int, int]] = []
    for ref in selected:
        index = slot_index(ref)
        if windows and index == windows[-1][1] + 1:
            windows[-1] = (windows[-1][0], index)
        else:
            windows.append((index, index))

    def bound(index: int) -> str:
        return (midnight + timedelta(hours=index)).isoformat()

    window_bounds: list[dict[str, str]] = [
        {"start": bound(start), "end": bound(end + 1)} for start, end in windows
    ]
    on = any(
        ref.delivery_date == today and int(ref.hour) == current_hour for ref in selected
    )
    average_kwh = getattr(forecast_today, "average_price_kwh", 0.0)
    return {
        "on": on,
        "cheapest_hours": sorted({int(ref.hour) for ref in selected}),
        "num_cheapest_hours": num_hours,
        "current_hour": current_hour,
        "forecast_price_cents_per_kwh": round(float(average_kwh), 2),
        "selected_hours": [
            {
                "delivery_date": str(ref.delivery_date),
                "hour": int(ref.hour),
                "price_cents_per_kwh": round(float(ref.zonal_price_mwh) / 10, 2),
            }
            for ref in selected
        ],
        "cheapest_windows": window_bounds,
        "next_window_start": window_bounds[0]["start"] if window_bounds else None,
        "next_window_end": window_bounds[0]["end"] if window_bounds else None,
    }


def _current_ieso_hour(data: Any, hass: HomeAssistant | None) -> int:
    """Return the current IESO delivery hour (1-24).

    Prefer the delivery hour carried by the feed payload so the sensor aligns
    with IESO's hour numbering instead of racing it with system time.  Fall
    back to a timezone-aware local hour when the payload does not provide a
    usable delivery hour.
    """
    delivery_hour = getattr(data, "delivery_hour", None)
    if not isinstance(delivery_hour, bool):
        try:
            hour = int(delivery_hour)
        except (TypeError, ValueError):
            hour = None
        if hour is not None and 1 <= hour <= 24:
            return hour
    return _local_now(hass).hour + 1


def _shadow_price_summary(shadow_prices: Any) -> dict[str, Any]:
    """Summarize IESO shadow price data.

    Binding constraints are counted as distinct constraints with at least one
    positive shadow-price interval (not as a count of binding intervals).
    """
    total_price = 0.0
    interval_count = 0
    max_price = 0.0
    binding_interval_count = 0
    binding_constraint_names: list[str] = []
    constraint_details: list[dict[str, Any]] = []
    for constraint_name, constraint in shadow_prices.constraints.items():
        constraint_total = 0.0
        constraint_count = 0
        constraint_max = 0.0
        constraint_binding = False
        for hour_data in constraint.hourly_prices.values():
            for price in hour_data.intervals.values():
                constraint_total += price
                constraint_count += 1
                total_price += price
                interval_count += 1
                if price > 0:
                    constraint_binding = True
                    binding_interval_count += 1
                constraint_max = max(constraint_max, price)
                max_price = max(max_price, price)
        if constraint_binding:
            binding_constraint_names.append(constraint_name)
        constraint_avg = (
            constraint_total / constraint_count if constraint_count > 0 else 0.0
        )
        constraint_details.append(
            {
                "constraint": constraint_name,
                "avg_price": round(constraint_avg, 2),
                "max_price": round(constraint_max, 2),
                "binding": constraint_binding,
            }
        )
    constraint_details.sort(key=lambda item: item["max_price"], reverse=True)
    return {
        "avg_price": total_price / interval_count if interval_count > 0 else 0.0,
        "max_price": max_price,
        "binding_constraint_names": sorted(binding_constraint_names),
        "binding_interval_count": binding_interval_count,
        "constraint_details": constraint_details,
    }


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Ontario Energy Pricing binary sensors from a config entry."""
    coordinator: OntarioEnergyPricingCoordinator = entry.runtime_data

    # Initialize rolling price history for grid stress detection
    if not hasattr(coordinator, "recent_prices"):
        coordinator.recent_prices = deque(maxlen=27)  # ~2 hours at 4.5 min intervals

    # Read cheapest window configs from options (list of dicts with name/hours)
    windows: list[dict] = entry.options.get(CONF_CHEAPEST_WINDOWS, [])

    entities: list[BinarySensorEntity] = []

    # Cheapest hours binary sensors (user-configured)
    for window_config in windows:
        entities.append(OntarioCheapestHoursBinarySensor(coordinator, window_config))

    # Special binary sensors (always available)
    entities.extend(
        [
            OntarioNegativePriceSensor(coordinator),
            OntarioGridStressedSensor(coordinator),
            OntarioOutageRiskBinarySensor(coordinator),
            OntarioCongestionPricingBinarySensor(coordinator),
            OntarioIntertieArbitrageBinarySensor(coordinator),
            OntarioDemandAnomalyBinarySensor(coordinator),
        ]
    )

    async_add_entities(entities)


class OntarioCheapestHoursBinarySensor(
    CoordinatorEntity[OntarioEnergyPricingCoordinator], BinarySensorEntity
):
    """Binary sensor: ON when current hour is in cheapest window."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:timer-outline"

    def __init__(
        self,
        coordinator: OntarioEnergyPricingCoordinator,
        window_config: dict[str, Any],
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._window_config = window_config
        self._attr_unique_id = f"{DOMAIN}_cheapest_hours_{window_config['name']}"
        self._attr_translation_key = "cheapest_hours"
        self._attr_translation_placeholders = {
            "name": window_config["name"],
            "hours": str(window_config.get("window_hours", 16)),
        }

    @property
    def name(self) -> str:
        """Return the name of the sensor."""
        return f"Cheapest Hours: {self._window_config['name']}"

    @property
    def is_on(self) -> bool | None:
        """Return True if the current hour is among the next-cheapest hours."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data:
            return None
        view = _cheapest_window_view(
            data,
            getattr(self.coordinator, "hass", None),
            self._window_config.get("window_hours", 16),
        )
        if view is None:
            return None
        return bool(view["on"])

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Return entity specific state attributes."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data:
            return None
        view = _cheapest_window_view(
            data,
            getattr(self.coordinator, "hass", None),
            self._window_config.get("window_hours", 16),
        )
        if view is None:
            return None
        return {key: value for key, value in view.items() if key != "on"}


class OntarioNegativePriceSensor(
    CoordinatorEntity[OntarioEnergyPricingCoordinator], BinarySensorEntity
):
    """Binary sensor: ON when LMP price is negative.

    A negative price is an *opportunity* to consume (you get paid to use
    electricity), not a problem — so this sensor uses no device class and
    shows as plain On/Off rather than OK/Problem.
    """

    _attr_has_entity_name = True

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_negative_price"
        self._attr_translation_key = "negative_price"

    @property
    def name(self) -> str:
        """Return the name of the sensor."""
        return "Negative Price"

    @property
    def is_on(self) -> bool | None:
        """Return True if LMP price is negative."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data:
            return None
        return data.current_lmp_kwh < 0

    @property
    def icon(self) -> str:
        """Return the icon of the sensor."""
        return "mdi:flash-alert" if self.is_on else "mdi:flash-off"

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Return entity specific state attributes."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data:
            return None
        return {
            "current_price_cents_per_kwh": round(data.current_lmp_kwh, 2),
            "current_price_dollars_per_mwh": round(data.current_lmp_mwh, 2),
        }


class OntarioGridStressedSensor(
    CoordinatorEntity[OntarioEnergyPricingCoordinator], BinarySensorEntity
):
    """Binary sensor: ON when grid stress indicators suggest sustained high prices.

    Uses RELATIVE signals (no fixed thresholds) that work year-round:
    - Gas is the marginal price setter (>50% of total = gas-dominated pricing)
    - Low renewables (<20%) = less zero-carbon competition for gas
    - Price trending up vs recent history (rolling percentile)
    - High carbon intensity (>300 gCO2/kWh = gas-heavy grid)
    - High outage capacity impact (>500 MW)
    - High shadow prices (>10 $/MWh average)
    - High demand anomaly (>20% above recent median)
    - High intertie spread (>15 $/MWh max spread)

    ON signals a grid stress / sustained high-price alert, so this sensor
    uses BinarySensorDeviceClass.PROBLEM.
    """

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_grid_stressed"
        self._attr_translation_key = "grid_stressed"

    @property
    def name(self) -> str:
        """Return the name of the sensor."""
        return "Grid Stressed (High Prices Likely)"

    @property
    def is_on(self) -> bool | None:
        """Return True if grid is stressed."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data:
            return None

        # Signal 1: Gas is dominant marginal setter (>50% of generation)
        gas_dominant = (
            data.fuel_mix and data.fuel_mix.gas_mw > (data.fuel_mix.total_mw * 0.5)
            if data.fuel_mix and data.fuel_mix.total_mw > 0
            else False
        )

        # Signal 2: Low renewable competition for gas (<20% zero-carbon)
        renewable_low = (
            data.fuel_mix and data.fuel_mix.renewable_percentage < 20
            if data.fuel_mix
            else False
        )

        # Signal 3: High carbon intensity (>300 gCO2/kWh = gas-heavy)
        carbon_high = (
            data.fuel_mix and data.fuel_mix.carbon_intensity_gco2_per_kwh > 300
            if data.fuel_mix
            else False
        )

        # Signal 4: Price trending up vs recent history (coordinator rolling avg)
        price_trending_up = self._is_price_trending_up(data)

        # Signal 5: High outage capacity impact (configured threshold)
        outage_capacity_high = False
        if data.tx_outages:
            total_capacity = data.tx_outages.get_total_capacity_impact()
            outage_capacity_high = total_capacity > _threshold(
                self.coordinator, CONF_OUTAGE_CAPACITY_THRESHOLD
            )

        # Signal 6: High outage count (configured threshold)
        outage_count_high = False
        if data.tx_outages:
            outage_count_high = len(data.tx_outages.get_active_outages()) > _threshold(
                self.coordinator, CONF_OUTAGE_COUNT_THRESHOLD
            )

        # Signal 7: High shadow prices (configured average threshold)
        shadow_price_high = False
        if data.shadow_prices:
            avg_shadow_price = _shadow_price_summary(data.shadow_prices)["avg_price"]
            shadow_price_high = avg_shadow_price > _threshold(
                self.coordinator, CONF_SHADOW_PRICE_AVERAGE_THRESHOLD
            )

        # Signal 8: High intertie spread (configured threshold)
        intertie_spread_high = False
        intertie_spread = 0.0
        if data.intertie_lmp:
            lmp_values = [
                lmp.lmp_mwh
                for lmp in data.intertie_lmp.lmp_data
                if lmp.lmp_mwh is not None
            ]
            if lmp_values:
                intertie_spread = max(lmp_values) - min(lmp_values)
                intertie_spread_high = intertie_spread > _threshold(
                    self.coordinator, CONF_ARBITRAGE_SPREAD_THRESHOLD
                )

        # Grid stressed if: (gas dominant OR high carbon) AND (low renewable OR price trending up)
        # OR any of the new stress signals are high
        original_condition = (gas_dominant or carbon_high) and (
            renewable_low or price_trending_up
        )
        new_condition = (
            outage_capacity_high
            or outage_count_high
            or shadow_price_high
            or intertie_spread_high
        )

        is_stressed = original_condition or new_condition

        # Debug logging
        LOGGER.debug(
            "Grid stressed check: price=%.2fc gas=%.0fMW (%.1f%%) dominant=%s "
            "renewable=%.1f%% low=%s carbon=%.0f high=%s trending=%s "
            "outage_cap=%.1fMW high=%s shadow_price_high=%s "
            "intertie_spread=%.2f high=%s -> stressed=%s",
            data.current_lmp_kwh if data else 0,
            data.fuel_mix.gas_mw if data.fuel_mix else 0,
            (data.fuel_mix.gas_mw / data.fuel_mix.total_mw * 100)
            if data.fuel_mix and data.fuel_mix.total_mw > 0
            else 0,
            gas_dominant,
            data.fuel_mix.renewable_percentage if data.fuel_mix else 0,
            renewable_low,
            data.fuel_mix.carbon_intensity_gco2_per_kwh if data.fuel_mix else 0,
            carbon_high,
            price_trending_up,
            data.tx_outages.get_total_capacity_impact() if data.tx_outages else 0,
            outage_capacity_high,
            shadow_price_high,
            intertie_spread,
            intertie_spread_high,
            is_stressed,
        )

        return is_stressed

    def _is_price_trending_up(self, data: OntarioEnergyPricingData) -> bool:
        """Check if price is trending up vs recent coordinator history."""
        # Use coordinator's rolling price history (last ~2 hours = ~27 intervals)
        recent_prices = getattr(self.coordinator, "recent_prices", None)
        if not recent_prices or len(recent_prices) < 10:
            return False

        # Compare current price to median of recent
        median_recent = sorted(recent_prices)[len(recent_prices) // 2]
        return data.current_lmp_kwh > median_recent * 1.2  # 20% above median

    @property
    def icon(self) -> str:
        """Return the icon of the sensor."""
        return "mdi:flash-alert" if self.is_on else "mdi:flash-off"

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Return entity specific state attributes."""
        data = self.coordinator.data
        if not data:
            return None
        attrs = {
            "current_price_cents_per_kwh": round(data.current_lmp_kwh, 2),
            "gas_generation_mw": round(data.fuel_mix.gas_mw, 0) if data.fuel_mix else 0,
            "gas_percentage": round(
                data.fuel_mix.gas_mw / data.fuel_mix.total_mw * 100, 1
            )
            if data.fuel_mix and data.fuel_mix.total_mw > 0
            else 0,
            "renewable_percentage": round(data.fuel_mix.renewable_percentage, 1)
            if data.fuel_mix
            else 0,
            "carbon_intensity_gco2_per_kwh": round(
                data.fuel_mix.carbon_intensity_gco2_per_kwh, 1
            )
            if data.fuel_mix
            else 0,
            "total_generation_mw": round(data.fuel_mix.total_mw, 0)
            if data.fuel_mix
            else 0,
            "gas_dominant": data.fuel_mix.gas_mw > (data.fuel_mix.total_mw * 0.5)
            if data.fuel_mix and data.fuel_mix.total_mw > 0
            else False,
            "carbon_high": data.fuel_mix.carbon_intensity_gco2_per_kwh > 300
            if data.fuel_mix
            else False,
            "renewable_low": data.fuel_mix.renewable_percentage < 20
            if data.fuel_mix
            else False,
            "price_trending_up": self._is_price_trending_up(data) if data else False,
        }
        # Add outage attributes if available
        if data.tx_outages:
            attrs.update(
                {
                    "tx_outage_total_capacity_mw": round(
                        data.tx_outages.get_total_capacity_impact(), 1
                    ),
                    "tx_outage_active_count": len(data.tx_outages.get_active_outages()),
                    "tx_outage_total_count": len(data.tx_outages.outages),
                }
            )
        # Add shadow prices attributes if available
        if data.shadow_prices:
            shadow_summary = _shadow_price_summary(data.shadow_prices)
            binding_constraint_names = shadow_summary["binding_constraint_names"]
            attrs.update(
                {
                    "shadow_price_avg": round(shadow_summary["avg_price"], 2),
                    "shadow_price_max": round(shadow_summary["max_price"], 2),
                    "shadow_price_binding_constraints": len(binding_constraint_names),
                    "shadow_price_binding_intervals": shadow_summary[
                        "binding_interval_count"
                    ],
                }
            )
        # Add intertie LMP attributes if available
        if data.intertie_lmp:
            lmp_values = [
                lmp.lmp_mwh
                for lmp in data.intertie_lmp.lmp_data
                if lmp.lmp_mwh is not None
            ]
            if lmp_values:
                attrs.update(
                    {
                        "intertie_lmp_max": round(max(lmp_values), 2),
                        "intertie_lmp_min": round(min(lmp_values), 2),
                        "intertie_lmp_spread": round(
                            max(lmp_values) - min(lmp_values), 2
                        ),
                        "intertie_points": list(
                            data.intertie_lmp.get_intertie_points()
                        ),
                    }
                )
        return attrs


class OntarioOutageRiskBinarySensor(
    CoordinatorEntity[OntarioEnergyPricingCoordinator], BinarySensorEntity
):
    """Binary sensor: ON when IESO has flagged active transmission outage
    constraints affecting the user's zone.

    Uses IESO's own Transmission Facility Outage Limits assessment rather
    than counting raw outage requests. Only **internal** (zonal) constraints
    serving the user's zone trigger the sensor; intertie constraints
    (provincial import/export) are reported as informational attributes but
    do not alone trigger the zone-specific sensor.

    Active zone outage constraints are a problem/alert for the zone, so
    this sensor uses BinarySensorDeviceClass.PROBLEM.
    """

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_outage_risk"
        self._attr_translation_key = "outage_risk"

    @property
    def name(self) -> str:
        """Return the name of the sensor."""
        return "Transmission Outage Risk"

    @property
    def is_on(self) -> bool | None:
        """Return True if IESO has active internal outage limits for the user's zone."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data or not data.tx_limits:
            return None
        zone = self.coordinator.zone
        zone_constraints = data.tx_limits.get_internal_for_zone(zone)
        return len(zone_constraints) > 0

    @property
    def icon(self) -> str:
        """Return the icon of the sensor."""
        return (
            "mdi:transmission-tower-alert" if self.is_on else "mdi:transmission-tower"
        )

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Return zone-specific outage-limit attributes."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data or not data.tx_limits:
            return None
        zone = self.coordinator.zone
        internal = data.tx_limits.get_internal_for_zone(zone)
        intertie = data.tx_limits.get_intertie_limits()
        return {
            "zone": zone,
            "internal_constraint_count": len(internal),
            "internal_constraints": [
                {
                    "interface": c.interface_name,
                    "limit_mw": round(c.operating_limit_mw, 0),
                    "cause": c.comments,
                    "start": c.start_date.isoformat(),
                    "end": c.end_date.isoformat(),
                }
                for c in internal
            ],
            "intertie_constraint_count": len(intertie),
            "intertie_constraints": [
                {
                    "interface": c.interface_name,
                    "limit_mw": round(c.operating_limit_mw, 0),
                    "cause": c.comments,
                }
                for c in intertie
            ],
            "total_active_limits": len(data.tx_limits.limits),
        }


class OntarioCongestionPricingBinarySensor(
    CoordinatorEntity[OntarioEnergyPricingCoordinator], BinarySensorEntity
):
    """Binary sensor: ON when congestion pricing is high (transmission constraints).

    High congestion/shadow pricing is a cost and constraint alert, so this
    sensor uses BinarySensorDeviceClass.PROBLEM.
    """

    _attr_has_entity_name = True
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_congestion_pricing"
        self._attr_translation_key = "congestion_pricing"

    @property
    def name(self) -> str:
        """Return the name of the sensor."""
        return "Congestion Pricing"

    @property
    def is_on(self) -> bool | None:
        """Return True if congestion pricing is high."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data or not data.shadow_prices:
            return None

        shadow_summary = _shadow_price_summary(data.shadow_prices)
        binding_constraints = len(shadow_summary["binding_constraint_names"])

        is_high = (
            shadow_summary["avg_price"]
            > _threshold(self.coordinator, CONF_SHADOW_PRICE_AVERAGE_THRESHOLD)
            or shadow_summary["max_price"]
            > _threshold(self.coordinator, CONF_SHADOW_PRICE_MAX_THRESHOLD)
            or binding_constraints
            > _threshold(self.coordinator, CONF_BINDING_CONSTRAINTS_THRESHOLD)
        )

        return is_high

    @property
    def icon(self) -> str:
        """Return the icon of the sensor."""
        return "mdi:alert-circle-outline" if self.is_on else "mdi:alert-circle"

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Return entity specific state attributes."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data or not data.shadow_prices:
            return None
        shadow_summary = _shadow_price_summary(data.shadow_prices)
        binding_constraint_names = shadow_summary["binding_constraint_names"]
        return {
            "shadow_price_avg": round(shadow_summary["avg_price"], 2),
            "shadow_price_max": round(shadow_summary["max_price"], 2),
            "shadow_price_binding_constraints": len(binding_constraint_names),
            "shadow_price_binding_intervals": shadow_summary["binding_interval_count"],
            "binding_constraint_names": binding_constraint_names,
            "top_constraints": shadow_summary["constraint_details"][:5],
        }


class OntarioIntertieArbitrageBinarySensor(
    CoordinatorEntity[OntarioEnergyPricingCoordinator], BinarySensorEntity
):
    """Binary sensor: ON when an intertie arbitrage opportunity exists.

    A price spread between interties is an *opportunity*, not a problem —
    so this sensor uses no device class and shows as plain On/Off.
    """

    _attr_has_entity_name = True

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_intertie_arbitrage"
        self._attr_translation_key = "intertie_arbitrage"

    @property
    def name(self) -> str:
        """Return the name of the sensor."""
        return "Intertie Arbitrage Opportunity"

    @property
    def is_on(self) -> bool | None:
        """Return True if intertie arbitrage opportunity exists."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data or not data.intertie_lmp:
            return None

        lmp_values = [
            lmp.lmp_mwh for lmp in data.intertie_lmp.lmp_data if lmp.lmp_mwh is not None
        ]
        if not lmp_values or len(lmp_values) < 2:
            return False

        max_spread = max(lmp_values) - min(lmp_values)
        return max_spread > _threshold(
            self.coordinator, CONF_ARBITRAGE_SPREAD_THRESHOLD
        )

    @property
    def icon(self) -> str:
        """Return the icon of the sensor."""
        return "mdi:swap-horizontal" if self.is_on else "mdi:swap-horizontal-variant"

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Return entity specific state attributes."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data or not data.intertie_lmp:
            return None
        lmp_values = [
            lmp.lmp_mwh for lmp in data.intertie_lmp.lmp_data if lmp.lmp_mwh is not None
        ]
        if not lmp_values:
            return None
        # Get latest LMP for each intertie point (use interval as recency proxy)
        latest_by_point: dict[str, tuple[int, float]] = {}
        for lmp in data.intertie_lmp.lmp_data:
            point = lmp.intertie_point.upper()
            sort_key = lmp.delivery_hour * 12 + lmp.interval
            if point not in latest_by_point or sort_key > latest_by_point[point][0]:
                latest_by_point[point] = (sort_key, lmp.lmp_mwh)
        # Create a dict of latest prices
        latest_prices = {point: price for point, (_, price) in latest_by_point.items()}
        return {
            "intertie_lmp_max": round(max(lmp_values), 2),
            "intertie_lmp_min": round(min(lmp_values), 2),
            "intertie_lmp_spread": round(max(lmp_values) - min(lmp_values), 2),
            "arbitrage_spread_threshold": _threshold(
                self.coordinator, CONF_ARBITRAGE_SPREAD_THRESHOLD
            ),
            "intertie_points": list(latest_prices.keys()),
            "latest_prices": {
                point: round(price, 2) for point, price in latest_prices.items()
            },
        }


class OntarioDemandAnomalyBinarySensor(
    CoordinatorEntity[OntarioEnergyPricingCoordinator], BinarySensorEntity
):
    """Binary sensor: ON when a demand anomaly is detected (unexpected high demand).

    This is an observation/condition alert, not a problem with the user's
    setup — so it uses no device class and shows as plain On/Off.
    """

    _attr_has_entity_name = True

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{DOMAIN}_demand_anomaly"
        self._attr_translation_key = "demand_anomaly"
        # Rolling demand history (total Ontario demand, one entry per IESO
        # 5-minute interval) used for anomaly detection.
        self._recent_total_demand: deque[float] = deque(
            maxlen=int(_threshold(coordinator, CONF_DEMAND_HISTORY_SIZE))
        )
        # Timestamp of the interval currently held in the history tail / cached
        # result. ``is_on`` is invoked several times per HA state write (state,
        # icon, attributes) so we must append at most once per new interval and
        # cache the computed result to avoid polluting the rolling median.
        self._last_demand_ts: datetime | None = None
        self._last_anomaly_result: bool = False

    @property
    def name(self) -> str:
        """Return the name of the sensor."""
        return "Demand Anomaly"

    @property
    def is_on(self) -> bool | None:
        """Return True if demand anomaly is detected."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data or not data.demand_zonal:
            return None

        # All zone entries for the latest interval share the same timestamp.
        demand_data = data.demand_zonal.demand_data
        latest_ts = demand_data[0].timestamp if demand_data else None

        # Return the cached result for the interval we already evaluated, so
        # repeated calls (state, icon, attributes) don't re-append duplicates.
        if latest_ts is not None and latest_ts == self._last_demand_ts:
            return self._last_anomaly_result

        # Calculate total demand across all zones for this new interval.
        total_demand = sum(z.demand_mw for z in demand_data)

        if len(self._recent_total_demand) < 5:
            # Not enough history yet: record this interval and report no anomaly.
            self._recent_total_demand.append(total_demand)
            self._last_demand_ts = latest_ts
            self._last_anomaly_result = False
            return False

        # Median of previous intervals (current not yet in history).
        sorted_previous = sorted(self._recent_total_demand)
        median_previous = sorted_previous[len(sorted_previous) // 2]

        anomaly_threshold_percent = _threshold(
            self.coordinator, CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT
        )
        is_anomaly = total_demand > median_previous * (
            1 + anomaly_threshold_percent / 100.0
        )

        # Record this interval for future comparisons.
        self._recent_total_demand.append(total_demand)
        self._last_demand_ts = latest_ts
        self._last_anomaly_result = is_anomaly
        return is_anomaly

    @property
    def icon(self) -> str:
        """Return the icon of the sensor."""
        return "mdi:chart-line-variant" if self.is_on else "mdi:chart-line"

    @property
    def extra_state_attributes(self) -> dict[str, object] | None:
        """Return entity specific state attributes."""
        data: OntarioEnergyPricingData | None = self.coordinator.data
        if not data or not data.demand_zonal:
            return {
                "demand_anomaly_threshold_percent": _threshold(
                    self.coordinator, CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT
                )
            }
        total_demand = sum(
            zone_data.demand_mw for zone_data in data.demand_zonal.demand_data
        )
        latest_ts = (
            data.demand_zonal.demand_data[0].timestamp
            if data.demand_zonal.demand_data
            else None
        )
        history_list = list(self._recent_total_demand)
        # Detection compares the current interval against *previous* intervals.
        # If is_on has already recorded the current interval at the deque tail,
        # exclude it so the reported median matches the detection baseline.
        if history_list and latest_ts is not None and self._last_demand_ts == latest_ts:
            history_list = history_list[:-1]
        if not history_list:
            median_demand = 0.0
        else:
            sorted_history = sorted(history_list)
            median_demand = sorted_history[len(sorted_history) // 2]
        return {
            "total_demand_mw": round(total_demand, 1),
            "recent_median_demand_mw": round(median_demand, 1),
            "demand_anomaly_threshold_percent": _threshold(
                self.coordinator, CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT
            ),
            "zones": list(data.demand_zonal.get_zones()),
            "demand_by_zone": {
                zone.zone: round(zone.demand_mw, 1)
                for zone in data.demand_zonal.demand_data
            },
        }
