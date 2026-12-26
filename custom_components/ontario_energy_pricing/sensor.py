"""Sensor platform for Ontario Energy Pricing."""

from __future__ import annotations

import traceback
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, LOGGER
from .coordinator import OntarioEnergyPricingCoordinator, OntarioEnergyPricingData
from .ieso_intertie_lmp import IESOIntertieLMPData
from .ieso_predispatch import IESOForecastData
from .ieso_shadow_prices import IESOShadowPricesData


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Ontario Energy Pricing sensors from a config entry."""
    LOGGER.debug(
        # Field-limited on purpose: entry.data carries the user's location,
        # which diagnostics redacts (TO_REDACT), so logs must not dump it.
        "[SENSOR] async_setup_entry called: entry_id=%s",
        entry.entry_id,
    )
    try:
        coordinator: OntarioEnergyPricingCoordinator = entry.runtime_data
        LOGGER.debug(
            "[SENSOR] Got coordinator from runtime_data: type=%s, last_success=%s",
            type(coordinator).__name__,
            coordinator.last_update_success,
        )
    except Exception as err:  # noqa: BLE001 - setup boundary logs and skips
        LOGGER.error(
            "[SENSOR] FAILED to get coordinator from runtime_data: %s\n%s",
            err,
            traceback.format_exc(),
        )
        return

    try:
        entities: list[SensorEntity] = [
            OntarioCurrentLMPSensor(coordinator),
            OntarioHourAverageLMPSensor(coordinator),
            OntarioGlobalAdjustmentSensor(coordinator),
            OntarioTotalRateSensor(coordinator),
            OntarioTotalRateCADSensor(coordinator),
            OntarioForecastTodaySensor(coordinator),
            OntarioForecastTomorrowSensor(coordinator),
            OntarioRenewablePercentageSensor(coordinator),
            OntarioCarbonIntensitySensor(coordinator),
            OntarioNuclearGenerationSensor(coordinator),
            OntarioHydroGenerationSensor(coordinator),
            OntarioWindGenerationSensor(coordinator),
            OntarioSolarGenerationSensor(coordinator),
            OntarioGasGenerationSensor(coordinator),
            OntarioBiofuelGenerationSensor(coordinator),
            OntarioOtherGenerationSensor(coordinator),
            OntarioShadowPriceMaxSensor(coordinator),
            OntarioShadowPriceAvgSensor(coordinator),
            OntarioBindingConstraintsSensor(coordinator),
            OntarioIntertieLMPSensor(coordinator),
            OntarioTotalDemandSensor(coordinator),
            OntarioZonalDemandSensor(coordinator),
            OntarioOutageCountSensor(coordinator),
        ]
        LOGGER.debug(
            "[SENSOR] Created %d entities: %s",
            len(entities),
            [type(e).__name__ for e in entities],
        )
    except Exception as err:  # noqa: BLE001 - setup boundary logs and skips
        LOGGER.error(
            "[SENSOR] FAILED to create entity instances: %s\n%s",
            err,
            traceback.format_exc(),
        )
        return

    try:
        async_add_entities(entities)
        LOGGER.debug("[SENSOR] async_add_entities called successfully")
    except Exception as err:  # noqa: BLE001 - setup boundary logs and skips
        LOGGER.error(
            "[SENSOR] FAILED in async_add_entities: %s\n%s",
            err,
            traceback.format_exc(),
        )


def _feed_age_attributes(
    data: OntarioEnergyPricingData | None, feed_key: str
) -> dict[str, Any]:
    """Return ``{"feed_last_updated": ISO-8601}`` when a feed is stamped.

    The coordinator stamps ``feed_last_updated`` per feed key whenever a
    feed delivers fresh data; feeds degraded to their previous snapshot
    keep their older stamp, so the exposed age honestly reflects how
    stale the source is while a feed is failing.
    """
    if not data:
        return {}
    stamps = getattr(data, "feed_last_updated", None) or {}
    timestamp = stamps.get(feed_key)
    if timestamp is None:
        return {}
    return {"feed_last_updated": timestamp.isoformat()}


class OntarioEnergyPricingSensor(CoordinatorEntity, SensorEntity):
    """Base class for Ontario Energy Pricing sensors."""

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT
    # ¢/kWh is not an ISO 4217 currency and HA has no energy-price device
    # class, so these sensors intentionally declare no device_class. An
    # arbitrary unit is valid without a device class.
    _attr_native_unit_of_measurement = "¢/kWh"
    # Prices are shown with two decimals (e.g. 5.24 ¢/kWh).
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: OntarioEnergyPricingCoordinator,
        translation_key: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"{DOMAIN}_{translation_key}"
        LOGGER.debug(
            "[SENSOR] Initialized %s: unique_id=%s, translation_key=%s",
            type(self).__name__,
            self._attr_unique_id,
            translation_key,
        )

    def _feed_age_attributes(self, feed_key: str) -> dict[str, Any]:
        """Return the recorded last-fetch time for the price feed, when known.

        Price sensors expose ``feed_last_updated`` (ISO-8601) so dashboards
        can see how stale the price source is while a feed is degraded.
        """
        return _feed_age_attributes(self.coordinator.data, feed_key)


class OntarioCurrentLMPSensor(OntarioEnergyPricingSensor):
    """Sensor for current LMP price (latest 5-min interval)."""

    _attr_icon = "mdi:lightning-bolt"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the current LMP sensor."""
        super().__init__(coordinator, "current_lmp")

    @property
    def native_value(self) -> float | None:
        """Return the current LMP price in ¢/kWh."""
        if self.coordinator.data:
            return self.coordinator.data.current_lmp_kwh
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return sensor attributes."""
        if not self.coordinator.data:
            return None
        attributes: dict[str, Any] = {
            "lmp_mwh": self.coordinator.data.current_lmp_mwh,
            "delivery_hour": self.coordinator.data.delivery_hour,
            "delivery_date": self.coordinator.data.delivery_date,
            "trade_month": self.coordinator.data.trade_month,
        }
        attributes.update(self._feed_age_attributes("lmp"))
        return attributes


class OntarioHourAverageLMPSensor(OntarioEnergyPricingSensor):
    """Sensor for hourly average LMP."""

    _attr_icon = "mdi:chart-line"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the hour average LMP sensor."""
        super().__init__(coordinator, "hour_average_lmp")

    @property
    def native_value(self) -> float | None:
        """Return the hour average LMP price in ¢/kWh."""
        if self.coordinator.data:
            return self.coordinator.data.hour_average_lmp_kwh
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return sensor attributes."""
        return self._feed_age_attributes("lmp")


class OntarioGlobalAdjustmentSensor(OntarioEnergyPricingSensor):
    """Sensor for Global Adjustment rate."""

    _attr_icon = "mdi:cash"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the GA sensor."""
        super().__init__(coordinator, "global_adjustment")

    @property
    def native_value(self) -> float | None:
        """Return the Global Adjustment rate in ¢/kWh."""
        if self.coordinator.data:
            return self.coordinator.data.global_adjustment
        return None

    @property
    def extra_state_attributes(self) -> dict[str, str | None]:
        """Return sensor attributes."""
        if not self.coordinator.data:
            return {}
        attributes: dict[str, str | None] = {
            "trade_month": self.coordinator.data.trade_month
        }
        attributes.update(self._feed_age_attributes("ga"))
        return attributes


class OntarioTotalRateSensor(OntarioEnergyPricingSensor):
    """Sensor for total rate (LMP + GA + Admin Fee)."""

    _attr_icon = "mdi:scale-balance"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the total rate sensor."""
        super().__init__(coordinator, "total_rate")

    @property
    def native_value(self) -> float | None:
        """Calculate total rate from LMP + GA + Admin Fee."""
        if self.coordinator.data:
            return self.coordinator.data.total_rate
        return None

    @property
    def extra_state_attributes(self) -> dict[str, float]:
        """Return sensor attributes with component values."""
        if not self.coordinator.data:
            return {}
        attributes: dict[str, Any] = {
            "lmp_rate": self.coordinator.data.current_lmp_kwh,
            "ga_rate": self.coordinator.data.global_adjustment,
            "admin_fee": self.coordinator.data.admin_fee,
        }
        # LMP and GA share one required fetch slot, so one stamp covers
        # both components of the total rate.
        attributes.update(self._feed_age_attributes("lmp"))
        return attributes


class OntarioTotalRateCADSensor(OntarioEnergyPricingSensor):
    """Sensor for total rate in CAD/kWh for the HA Energy Dashboard."""

    _attr_icon = "mdi:scale-balance"
    _attr_native_unit_of_measurement = "CAD/kWh"
    # Four decimals keep cent-level resolution: 0.0001 CAD/kWh = 0.01 ¢/kWh.
    _attr_suggested_display_precision = 4

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the CAD total rate sensor."""
        super().__init__(coordinator, "total_rate_cad_per_kwh")

    @property
    def native_value(self) -> float | None:
        """Return the total rate in CAD/kWh (total_rate is in ¢/kWh)."""
        if self.coordinator.data:
            return self.coordinator.data.total_rate / 100
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return sensor attributes."""
        return self._feed_age_attributes("lmp")


# =============================================================================
# Forecast Sensors
# =============================================================================


def _hourly_prices_attribute(
    forecast: IESOForecastData,
) -> list[dict[str, object]]:
    """Per-hour zonal prices ordered by delivery hour, for dashboard charting."""
    return [
        {"hour": h.hour, "price_mwh": round(h.zonal_price_mwh, 2)}
        for h in sorted(forecast.hours, key=lambda h: h.hour)
    ]


class OntarioForecastTodaySensor(OntarioEnergyPricingSensor):
    """Sensor for today's predispatch forecast average price."""

    _attr_icon = "mdi:weather-sunny"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the today's forecast sensor."""
        super().__init__(coordinator, "forecast_today")

    @property
    def native_value(self) -> float | None:
        """Return today's forecast average price in ¢/kWh."""
        if self.coordinator.data and self.coordinator.data.forecast_today:
            return round(self.coordinator.data.forecast_today.average_price_kwh, 2)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Return sensor attributes."""
        if not self.coordinator.data or not self.coordinator.data.forecast_today:
            return {}
        f = self.coordinator.data.forecast_today
        attributes: dict[str, object] = {
            "delivery_date": f.delivery_date,
            "avg_price_mwh": round(f.average_price_mwh, 2),
            "min_price_hour": f.min_price_hour.hour if f.min_price_hour else None,
            "min_price_mwh": round(f.min_price_hour.zonal_price_mwh, 2)
            if f.min_price_hour
            else None,
            "max_price_hour": f.max_price_hour.hour if f.max_price_hour else None,
            "max_price_mwh": round(f.max_price_hour.zonal_price_mwh, 2)
            if f.max_price_hour
            else None,
            "cheapest_4_hours": sorted(f.cheapest_hours(4)),
            "cheapest_8_hours": sorted(f.cheapest_hours(8)),
            "cheapest_16_hours": sorted(f.cheapest_hours(16)),
            "hourly_prices": _hourly_prices_attribute(f),
        }
        attributes.update(self._feed_age_attributes("forecast_today"))
        return attributes


class OntarioForecastTomorrowSensor(OntarioEnergyPricingSensor):
    """Sensor for tomorrow's day-ahead forecast average price."""

    _attr_icon = "mdi:weather-partly-cloudy"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the tomorrow's forecast sensor."""
        super().__init__(coordinator, "forecast_tomorrow")

    @property
    def native_value(self) -> float | None:
        """Return tomorrow's forecast average price in ¢/kWh."""
        if self.coordinator.data and self.coordinator.data.forecast_tomorrow:
            return round(self.coordinator.data.forecast_tomorrow.average_price_kwh, 2)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, object]:
        """Return sensor attributes."""
        if not self.coordinator.data or not self.coordinator.data.forecast_tomorrow:
            return {}
        f = self.coordinator.data.forecast_tomorrow
        attributes: dict[str, object] = {
            "delivery_date": f.delivery_date,
            "avg_price_mwh": round(f.average_price_mwh, 2),
            "min_price_hour": f.min_price_hour.hour if f.min_price_hour else None,
            "min_price_mwh": round(f.min_price_hour.zonal_price_mwh, 2)
            if f.min_price_hour
            else None,
            "max_price_hour": f.max_price_hour.hour if f.max_price_hour else None,
            "max_price_mwh": round(f.max_price_hour.zonal_price_mwh, 2)
            if f.max_price_hour
            else None,
            "cheapest_4_hours": sorted(f.cheapest_hours(4)),
            "cheapest_8_hours": sorted(f.cheapest_hours(8)),
            "cheapest_16_hours": sorted(f.cheapest_hours(16)),
            "hourly_prices": _hourly_prices_attribute(f),
        }
        attributes.update(self._feed_age_attributes("forecast_tomorrow"))
        return attributes


class OntarioGridDataSensor(CoordinatorEntity, SensorEntity):
    """Base class for grid-condition sensors backed by supplementary IESO feeds.

    Subclasses declare their own unit, display precision, icon and optional
    device class because these sensors are not ¢/kWh price sensors.
    """

    _attr_has_entity_name = True
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(
        self,
        coordinator: OntarioEnergyPricingCoordinator,
        translation_key: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_translation_key = translation_key
        self._attr_unique_id = f"{DOMAIN}_{translation_key}"
        LOGGER.debug(
            "[SENSOR] Initialized %s: unique_id=%s, translation_key=%s",
            type(self).__name__,
            self._attr_unique_id,
            translation_key,
        )

    def _feed_age_attributes(self, feed_key: str) -> dict[str, Any]:
        """Return the recorded last-fetch time for one feed, when known.

        The coordinator stamps ``feed_last_updated`` per feed key whenever a
        feed delivers fresh data; feeds degraded to their previous snapshot
        keep their older stamp. Sensors expose it as ``feed_last_updated``
        (ISO-8601) so dashboards can show how current the source is.
        """
        return _feed_age_attributes(self.coordinator.data, feed_key)


def _shadow_price_summary(shadow_prices: IESOShadowPricesData) -> dict[str, Any]:
    """Summarize shadow prices across every constraint, hour and interval.

    Mirrors the advisory binary-sensor summary so the exposed sensors and the
    threshold-driven signals read the same numbers. A binding constraint has
    at least one positive shadow-price interval.
    """
    total_price = 0.0
    interval_count = 0
    max_price = 0.0
    binding_interval_count = 0
    binding_constraint_names: list[str] = []
    for constraint_name, constraint in shadow_prices.constraints.items():
        binding = False
        for hour_data in constraint.hourly_prices.values():
            for price in hour_data.intervals.values():
                total_price += price
                interval_count += 1
                if price > 0:
                    binding = True
                    binding_interval_count += 1
                max_price = max(max_price, price)
        if binding:
            binding_constraint_names.append(constraint_name)
    return {
        "avg_price": total_price / interval_count if interval_count else 0.0,
        "max_price": max_price,
        "binding_constraint_names": sorted(binding_constraint_names),
        "binding_interval_count": binding_interval_count,
        "constraint_count": len(shadow_prices.constraints),
        "interval_count": interval_count,
    }


def _latest_intertie_prices(intertie: IESOIntertieLMPData) -> dict[str, float]:
    """Return the most recent LMP for each intertie point."""
    latest: dict[str, tuple[int, float]] = {}
    for lmp in intertie.lmp_data:
        if lmp.lmp_mwh is None:
            continue
        point = lmp.intertie_point.upper()
        order = lmp.delivery_hour * 12 + lmp.interval
        if point not in latest or order > latest[point][0]:
            latest[point] = (order, lmp.lmp_mwh)
    return {point: price for point, (_, price) in latest.items()}


class OntarioRenewablePercentageSensor(OntarioGridDataSensor):
    """Sensor for the zero-carbon share of current generator output."""

    _attr_icon = "mdi:leaf"
    _attr_native_unit_of_measurement = "%"
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the renewable percentage sensor."""
        super().__init__(coordinator, "renewable_percentage")

    @property
    def native_value(self) -> float | None:
        """Return the renewable share of generation in percent."""
        data = self.coordinator.data
        if not data or data.fuel_mix is None:
            return None
        return round(data.fuel_mix.renewable_percentage, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return fuel-mix context for the percentage."""
        data = self.coordinator.data
        if not data or data.fuel_mix is None:
            return {}
        fuel_mix = data.fuel_mix
        attributes = {
            "renewable_mw": round(fuel_mix.renewable_mw, 1),
            "total_mw": round(fuel_mix.total_mw, 1),
            "gas_mw": round(fuel_mix.gas_mw, 1),
            "timestamp": fuel_mix.timestamp.isoformat(),
        }
        attributes.update(self._feed_age_attributes("gen_output"))
        return attributes


class OntarioCarbonIntensitySensor(OntarioGridDataSensor):
    """Sensor for estimated grid carbon intensity from the fuel mix."""

    _attr_icon = "mdi:molecule-co2"
    _attr_native_unit_of_measurement = "gCO2/kWh"
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the carbon intensity sensor."""
        super().__init__(coordinator, "carbon_intensity")

    @property
    def native_value(self) -> float | None:
        """Return estimated carbon intensity in gCO2/kWh."""
        data = self.coordinator.data
        if not data or data.fuel_mix is None:
            return None
        return round(data.fuel_mix.carbon_intensity_gco2_per_kwh, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return fuel-mix context for carbon intensity."""
        data = self.coordinator.data
        if not data or data.fuel_mix is None:
            return {}
        fuel_mix = data.fuel_mix
        attributes = {
            "gas_mw": round(fuel_mix.gas_mw, 1),
            "total_mw": round(fuel_mix.total_mw, 1),
            "timestamp": fuel_mix.timestamp.isoformat(),
        }
        attributes.update(self._feed_age_attributes("gen_output"))
        return attributes


class OntarioFuelGenerationSensor(OntarioGridDataSensor):
    """Base for a per-fuel generation output sensor.

    The state is the fuel's output in MW. The share of total generation is
    an attribute because the feed reports each fuel independently and a
    zero total must not divide by zero.
    """

    _fuel_attr: str = ""  # FuelMixData field name, e.g. "nuclear_mw"

    _attr_native_unit_of_measurement = "MW"
    _attr_suggested_display_precision = 1

    @property
    def native_value(self) -> float | None:
        """Return this fuel's generation output in MW."""
        data = self.coordinator.data
        if not data or data.fuel_mix is None:
            return None
        return round(getattr(data.fuel_mix, self._fuel_attr), 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return this fuel's share of total generation and mix context."""
        data = self.coordinator.data
        if not data or data.fuel_mix is None:
            return {}
        fuel_mix = data.fuel_mix
        mw = getattr(fuel_mix, self._fuel_attr)
        total = fuel_mix.total_mw
        share = round(mw / total * 100, 1) if total > 0 else None
        attributes = {
            "share_percent": share,
            "total_mw": round(total, 1),
            "timestamp": fuel_mix.timestamp.isoformat(),
        }
        attributes.update(self._feed_age_attributes("gen_output"))
        return attributes


class OntarioNuclearGenerationSensor(OntarioFuelGenerationSensor):
    """Sensor for nuclear generation output in MW."""

    _fuel_attr = "nuclear_mw"
    _attr_icon = "mdi:atom"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the nuclear generation sensor."""
        super().__init__(coordinator, "nuclear_generation")


class OntarioHydroGenerationSensor(OntarioFuelGenerationSensor):
    """Sensor for hydro generation output in MW."""

    _fuel_attr = "hydro_mw"
    _attr_icon = "mdi:water"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the hydro generation sensor."""
        super().__init__(coordinator, "hydro_generation")


class OntarioWindGenerationSensor(OntarioFuelGenerationSensor):
    """Sensor for wind generation output in MW."""

    _fuel_attr = "wind_mw"
    _attr_icon = "mdi:wind"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the wind generation sensor."""
        super().__init__(coordinator, "wind_generation")


class OntarioSolarGenerationSensor(OntarioFuelGenerationSensor):
    """Sensor for solar generation output in MW."""

    _fuel_attr = "solar_mw"
    _attr_icon = "mdi:solar-power"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the solar generation sensor."""
        super().__init__(coordinator, "solar_generation")


class OntarioGasGenerationSensor(OntarioFuelGenerationSensor):
    """Sensor for gas generation output in MW."""

    _fuel_attr = "gas_mw"
    _attr_icon = "mdi:fire"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the gas generation sensor."""
        super().__init__(coordinator, "gas_generation")


class OntarioBiofuelGenerationSensor(OntarioFuelGenerationSensor):
    """Sensor for biofuel generation output in MW."""

    _fuel_attr = "biofuel_mw"
    _attr_icon = "mdi:sprout"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the biofuel generation sensor."""
        super().__init__(coordinator, "biofuel_generation")


class OntarioOtherGenerationSensor(OntarioFuelGenerationSensor):
    """Sensor for other generation output in MW."""

    _fuel_attr = "other_mw"
    _attr_icon = "mdi:flash"

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the other generation sensor."""
        super().__init__(coordinator, "other_generation")


class OntarioShadowPriceMaxSensor(OntarioGridDataSensor):
    """Sensor for the maximum IESO constraint shadow price."""

    _attr_icon = "mdi:cash-multiple"
    _attr_native_unit_of_measurement = "$/MWh"
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the max shadow price sensor."""
        super().__init__(coordinator, "shadow_price_max")

    @property
    def native_value(self) -> float | None:
        """Return the highest shadow price across constraints and intervals."""
        data = self.coordinator.data
        if not data or data.shadow_prices is None:
            return None
        return round(_shadow_price_summary(data.shadow_prices)["max_price"], 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return constraint counts behind the maximum price."""
        data = self.coordinator.data
        if not data or data.shadow_prices is None:
            return {}
        summary = _shadow_price_summary(data.shadow_prices)
        attributes = {
            "constraint_count": summary["constraint_count"],
            "binding_constraint_count": len(summary["binding_constraint_names"]),
            "binding_interval_count": summary["binding_interval_count"],
        }
        attributes.update(self._feed_age_attributes("shadow_prices"))
        return attributes


class OntarioShadowPriceAvgSensor(OntarioGridDataSensor):
    """Sensor for the average IESO constraint shadow price."""

    _attr_icon = "mdi:chart-line-variant"
    _attr_native_unit_of_measurement = "$/MWh"
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the average shadow price sensor."""
        super().__init__(coordinator, "shadow_price_avg")

    @property
    def native_value(self) -> float | None:
        """Return the mean shadow price across constraints and intervals."""
        data = self.coordinator.data
        if not data or data.shadow_prices is None:
            return None
        return round(_shadow_price_summary(data.shadow_prices)["avg_price"], 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return counts behind the average price."""
        data = self.coordinator.data
        if not data or data.shadow_prices is None:
            return {}
        summary = _shadow_price_summary(data.shadow_prices)
        attributes = {
            "interval_count": summary["interval_count"],
            "constraint_count": summary["constraint_count"],
        }
        attributes.update(self._feed_age_attributes("shadow_prices"))
        return attributes


class OntarioBindingConstraintsSensor(OntarioGridDataSensor):
    """Sensor counting binding IESO transmission constraints."""

    _attr_icon = "mdi:transmission-tower"
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the binding constraints sensor."""
        super().__init__(coordinator, "binding_constraints")

    @property
    def native_value(self) -> int | None:
        """Return the number of distinct constraints with a positive price."""
        data = self.coordinator.data
        if not data or data.shadow_prices is None:
            return None
        summary = _shadow_price_summary(data.shadow_prices)
        return len(summary["binding_constraint_names"])

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return which constraints are binding and how many intervals bind."""
        data = self.coordinator.data
        if not data or data.shadow_prices is None:
            return {}
        summary = _shadow_price_summary(data.shadow_prices)
        attributes = {
            "binding_constraint_names": summary["binding_constraint_names"],
            "binding_interval_count": summary["binding_interval_count"],
            "constraint_count": summary["constraint_count"],
        }
        attributes.update(self._feed_age_attributes("shadow_prices"))
        return attributes


class OntarioIntertieLMPSensor(OntarioGridDataSensor):
    """Sensor for the average latest LMP across IESO intertie points."""

    _attr_icon = "mdi:swap-horizontal"
    _attr_native_unit_of_measurement = "$/MWh"
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the intertie LMP sensor."""
        super().__init__(coordinator, "intertie_lmp")

    @property
    def native_value(self) -> float | None:
        """Return the mean of each intertie point's latest LMP."""
        data = self.coordinator.data
        if not data or data.intertie_lmp is None:
            return None
        prices = _latest_intertie_prices(data.intertie_lmp)
        if not prices:
            return None
        return round(sum(prices.values()) / len(prices), 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the latest LMP for each intertie point and the spread."""
        data = self.coordinator.data
        if not data or data.intertie_lmp is None:
            return {}
        prices = _latest_intertie_prices(data.intertie_lmp)
        if not prices:
            return {}
        maximum = max(prices.values())
        minimum = min(prices.values())
        return {
            "latest_prices": {
                point: round(price, 2) for point, price in sorted(prices.items())
            },
            "intertie_points": sorted(prices),
            "intertie_lmp_max": round(maximum, 2),
            "intertie_lmp_min": round(minimum, 2),
            "intertie_lmp_spread": round(maximum - minimum, 2),
            "delivery_date": data.intertie_lmp.delivery_date,
            "delivery_hour": data.intertie_lmp.delivery_hour,
        }


class OntarioTotalDemandSensor(OntarioGridDataSensor):
    """Sensor for total Ontario demand across all IESO zones."""

    _attr_icon = "mdi:gauge"
    _attr_native_unit_of_measurement = "MW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the total demand sensor."""
        super().__init__(coordinator, "total_demand")

    @property
    def native_value(self) -> float | None:
        """Return the sum of demand across all zones in MW."""
        data = self.coordinator.data
        if not data or data.demand_zonal is None:
            return None
        demand = data.demand_zonal.demand_data
        if not demand:
            return None
        return round(sum(zone.demand_mw for zone in demand), 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the per-zone breakdown and interval timestamp."""
        data = self.coordinator.data
        if not data or data.demand_zonal is None:
            return {}
        demand = data.demand_zonal.demand_data
        if not demand:
            return {}
        attributes = {
            "zone_count": len(demand),
            "demand_by_zone": {zone.zone: round(zone.demand_mw, 1) for zone in demand},
            "interval_timestamp": max(zone.timestamp for zone in demand).isoformat(),
        }
        attributes.update(self._feed_age_attributes("demand_zonal"))
        return attributes


class OntarioZonalDemandSensor(OntarioGridDataSensor):
    """Sensor for demand in the coordinator's resolved IESO zone."""

    _attr_icon = "mdi:map-marker-radius"
    _attr_native_unit_of_measurement = "MW"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_suggested_display_precision = 1

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the zonal demand sensor."""
        super().__init__(coordinator, "zonal_demand")

    @property
    def native_value(self) -> float | None:
        """Return the latest demand for the configured zone in MW."""
        data = self.coordinator.data
        if not data or data.demand_zonal is None:
            return None
        latest = data.demand_zonal.get_latest_demand_by_zone(self.coordinator.zone)
        if latest is None:
            return None
        return round(latest.demand_mw, 1)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the zone and interval timestamp, or available zones."""
        data = self.coordinator.data
        if not data or data.demand_zonal is None:
            return {}
        zone = self.coordinator.zone
        latest = data.demand_zonal.get_latest_demand_by_zone(zone)
        if latest is None:
            attributes = {
                "zone": zone,
                "available_zones": sorted(data.demand_zonal.get_zones()),
            }
            attributes.update(self._feed_age_attributes("demand_zonal"))
            return attributes
        attributes = {
            "zone": zone,
            "interval_timestamp": latest.timestamp.isoformat(),
        }
        attributes.update(self._feed_age_attributes("demand_zonal"))
        return attributes


class OntarioOutageCountSensor(OntarioGridDataSensor):
    """Sensor counting active IESO transmission outages."""

    _attr_icon = "mdi:power-plug-off"
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: OntarioEnergyPricingCoordinator) -> None:
        """Initialize the outage count sensor."""
        super().__init__(coordinator, "outage_count")

    @property
    def native_value(self) -> int | None:
        """Return the number of active transmission outages."""
        data = self.coordinator.data
        if not data or data.tx_outages is None:
            return None
        return len(data.tx_outages.get_active_outages())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return total, zone-filtered and configured-zone identities."""
        data = self.coordinator.data
        if not data or data.tx_outages is None:
            return {}
        outages = data.tx_outages
        zone = self.coordinator.zone
        attributes = {
            "total_outages": len(outages.outages),
            "zone": zone,
            "zone_outage_count": len(outages.get_active_outages_by_zone(zone)),
        }
        attributes.update(self._feed_age_attributes("tx_outages"))
        return attributes
