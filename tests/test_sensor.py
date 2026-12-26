"""Tests for sensor entities."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass

from custom_components.ontario_energy_pricing import sensor as sensor_module
from custom_components.ontario_energy_pricing.ieso_demand_zonal import (
    IESODemandZonalData,
    IESODemandZoneData,
)
from custom_components.ontario_energy_pricing.ieso_intertie_lmp import (
    IESOIntertieLMP,
    IESOIntertieLMPData,
)
from custom_components.ontario_energy_pricing.ieso_predispatch import (
    IESOForecastData,
    IESOForecastHour,
)
from custom_components.ontario_energy_pricing.ieso_shadow_prices import (
    IESOConstraintShadowPrice,
    IESOHourlyShadowPrice,
    IESOShadowPricesData,
)
from custom_components.ontario_energy_pricing.ieso_tx_outages import (
    IESOTxOutage,
    IESOTxOutagesData,
)
from custom_components.ontario_energy_pricing.models import FuelMixData
from custom_components.ontario_energy_pricing.sensor import (
    OntarioBindingConstraintsSensor,
    OntarioBiofuelGenerationSensor,
    OntarioCarbonIntensitySensor,
    OntarioCurrentLMPSensor,
    OntarioForecastTodaySensor,
    OntarioForecastTomorrowSensor,
    OntarioGasGenerationSensor,
    OntarioGlobalAdjustmentSensor,
    OntarioHourAverageLMPSensor,
    OntarioHydroGenerationSensor,
    OntarioIntertieLMPSensor,
    OntarioNuclearGenerationSensor,
    OntarioOtherGenerationSensor,
    OntarioOutageCountSensor,
    OntarioRenewablePercentageSensor,
    OntarioShadowPriceAvgSensor,
    OntarioShadowPriceMaxSensor,
    OntarioSolarGenerationSensor,
    OntarioTotalDemandSensor,
    OntarioTotalRateSensor,
    OntarioWindGenerationSensor,
    OntarioZonalDemandSensor,
    async_setup_entry,
)


def _make_forecast(delivery_date: str = "2026-04-12") -> IESOForecastData:
    """Build forecast data with predictable prices for hours 1-8."""
    prices_mwh = [20.0, 40.0, 10.0, 30.0, 50.0, 60.0, 70.0, 80.0]
    hours = [
        IESOForecastHour(
            hour=index + 1,
            zonal_price_mwh=price,
            zonal_price_kwh=price / 10,
            loss_price_mwh=0.5,
            congestion_price_mwh=0.25,
            flag="",
        )
        for index, price in enumerate(prices_mwh)
    ]
    return IESOForecastData(
        delivery_date=delivery_date,
        created_at=datetime(2026, 4, 12, 6, 0, tzinfo=UTC),
        hours=hours,
    )


def _make_fuel_mix() -> FuelMixData:
    """Build fuel mix data with known totals for sensor assertions."""
    return FuelMixData(
        timestamp=datetime(2026, 4, 12, 13, 0, tzinfo=UTC),
        nuclear_mw=8000.0,
        hydro_mw=2000.0,
        wind_mw=500.0,
        solar_mw=100.0,
        gas_mw=3000.0,
        biofuel_mw=50.0,
        other_mw=50.0,
    )


def _make_shadow_data(
    constraint_intervals: dict[str, dict[int, float]] | None = None,
) -> IESOShadowPricesData:
    """Build shadow price data for hour 1 from {constraint: {interval: price}}."""
    if constraint_intervals is None:
        constraint_intervals = {
            "C1": {1: 0.0, 2: 12.5, 3: 25.0},
            "C2": {1: 0.0, 2: 5.0, 3: 0.0},
            "C3": {1: 0.0, 2: 0.0, 3: 0.0},
        }
    constraints = {
        name: IESOConstraintShadowPrice(
            constraint_name=name,
            hourly_prices={1: IESOHourlyShadowPrice(hour=1, intervals=intervals)},
        )
        for name, intervals in constraint_intervals.items()
    }
    return IESOShadowPricesData(
        delivery_date="2026-04-12",
        created_at=datetime(2026, 4, 12, 13, 0, tzinfo=UTC),
        constraints=constraints,
    )


def _make_intertie_data() -> IESOIntertieLMPData:
    """Build intertie LMP data with two points across two intervals."""

    def point(name: str, interval: int, lmp_mwh: float) -> IESOIntertieLMP:
        return IESOIntertieLMP(
            intertie_point=name,
            delivery_date="2026-04-12",
            delivery_hour=14,
            interval=interval,
            lmp_mwh=lmp_mwh,
            flag="",
        )

    return IESOIntertieLMPData(
        delivery_date="2026-04-12",
        delivery_hour=14,
        created_at=datetime(2026, 4, 12, 13, 0, tzinfo=UTC),
        lmp_data=[
            point("EC.MARITIMES_NYSI:LMP", 1, 30.0),
            point("EC.MARITIMES_NYSI:LMP", 2, 40.0),
            point("EC.QUEBEC:LMP", 1, 20.0),
            point("EC.QUEBEC:LMP", 2, 22.0),
        ],
    )


def _make_demand_data() -> IESODemandZonalData:
    """Build zonal demand data for one interval across three zones."""
    ts = datetime(2026, 4, 12, 13, 5, tzinfo=UTC)
    return IESODemandZonalData(
        demand_data=[
            IESODemandZoneData(zone="TORONTO", timestamp=ts, demand_mw=5200.5),
            IESODemandZoneData(zone="OTTAWA", timestamp=ts, demand_mw=1500.0),
            IESODemandZoneData(zone="NORTHWEST", timestamp=ts, demand_mw=400.0),
        ]
    )


def _make_outages_data() -> IESOTxOutagesData:
    """Build transmission outage data with mixed statuses and zones."""

    def outage(name: str, zone: str, status: str) -> IESOTxOutage:
        return IESOTxOutage(
            equipment_name=name,
            equipment_type="Line",
            zone=zone,
            start_date="2026-04-12",
            start_time="08:00:00",
            end_date="2026-04-12",
            end_time="18:00:00",
            status=status,
            reason="Scheduled",
        )

    return IESOTxOutagesData(
        delivery_date="2026-04-12",
        created_at=datetime(2026, 4, 12, 13, 0, tzinfo=UTC),
        outages=[
            outage("FORT WILLIAM", "NORTHWEST", "IMPL"),
            outage("TORONTO NORTH", "TORONTO", "IMPL"),
            outage("TORONTO SOUTH", "TORONTO", "APPROVED"),
            outage("OTTAWA EAST", "EAST", "IMPL"),
        ],
    )


class TestCurrentLMPSensor:
    """Tests for current LMP sensor."""

    def test_sensor_state(self, mock_coordinator) -> None:
        """Test sensor returns current LMP price."""
        sensor = OntarioCurrentLMPSensor(mock_coordinator)
        assert sensor.native_value == 5.241

    def test_sensor_unit(self, mock_coordinator) -> None:
        """Test sensor keeps ¢/kWh unit without a MONETARY device class."""
        sensor = OntarioCurrentLMPSensor(mock_coordinator)
        assert sensor.device_class is None
        assert sensor.native_unit_of_measurement == "¢/kWh"

    def test_sensor_attributes(self, mock_coordinator) -> None:
        """Test sensor includes required attributes."""
        sensor = OntarioCurrentLMPSensor(mock_coordinator)
        attrs = sensor.extra_state_attributes

        assert "lmp_mwh" in attrs
        assert attrs["lmp_mwh"] == 53.88
        assert attrs["delivery_hour"] == 14
        assert attrs["delivery_date"] == "2026-04-12"
        assert attrs["trade_month"] == "2026-04"

    def test_sensor_unique_id(self, mock_coordinator) -> None:
        """Test sensor has correct unique_id."""
        sensor = OntarioCurrentLMPSensor(mock_coordinator)
        assert "current_lmp" in sensor.unique_id

    def test_sensor_icon(self, mock_coordinator) -> None:
        """Test sensor has correct icon."""
        sensor = OntarioCurrentLMPSensor(mock_coordinator)
        assert sensor._attr_icon == "mdi:lightning-bolt"


class TestHourAverageLMPSensor:
    """Tests for hour average LMP sensor."""

    def test_sensor_state(self, mock_coordinator) -> None:
        """Test sensor returns hour average LMP."""
        sensor = OntarioHourAverageLMPSensor(mock_coordinator)
        assert sensor.native_value == 5.388

    def test_sensor_device_class(self, mock_coordinator) -> None:
        """Test sensor has no device class (non-ISO composite unit)."""
        sensor = OntarioHourAverageLMPSensor(mock_coordinator)
        assert sensor.device_class is None
        assert sensor.native_unit_of_measurement == "¢/kWh"

    def test_sensor_icon(self, mock_coordinator) -> None:
        """Test sensor has correct icon."""
        sensor = OntarioHourAverageLMPSensor(mock_coordinator)
        assert sensor._attr_icon == "mdi:chart-line"


class TestGlobalAdjustmentSensor:
    """Tests for GA sensor."""

    def test_sensor_state(self, mock_coordinator) -> None:
        """Test sensor returns GA rate in cents."""
        sensor = OntarioGlobalAdjustmentSensor(mock_coordinator)
        # GA rate is 0.06 $/kWh * 100 = 6.0 ¢/kWh
        assert sensor.native_value == 6.0

    def test_sensor_attributes(self, mock_coordinator) -> None:
        """Test sensor includes trade_month attribute."""
        sensor = OntarioGlobalAdjustmentSensor(mock_coordinator)
        attrs = sensor.extra_state_attributes

        assert attrs.get("trade_month") == "2026-04"

    def test_sensor_icon(self, mock_coordinator) -> None:
        """Test sensor has correct icon."""
        sensor = OntarioGlobalAdjustmentSensor(mock_coordinator)
        assert sensor._attr_icon == "mdi:cash"


class TestTotalRateSensor:
    """Tests for total rate sensor."""

    def test_sensor_calculation(self, mock_coordinator) -> None:
        """Test sensor calculates LMP + GA + Admin Fee correctly."""
        sensor = OntarioTotalRateSensor(mock_coordinator)

        # 5.241 + 6.0 + 1.45 = 12.691
        expected = 5.241 + 6.0 + 1.45
        assert abs(sensor.native_value - expected) < 0.001

    def test_sensor_attributes(self, mock_coordinator) -> None:
        """Test sensor attributes show component values."""
        sensor = OntarioTotalRateSensor(mock_coordinator)
        attrs = sensor.extra_state_attributes

        assert attrs.get("lmp_rate") == 5.241
        assert attrs.get("ga_rate") == 6.0
        assert attrs.get("admin_fee") == 1.45

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns None when coordinator data is missing."""
        mock_coordinator.data = None
        sensor = OntarioTotalRateSensor(mock_coordinator)
        assert sensor.native_value is None

    def test_sensor_empty_attributes(self, mock_coordinator) -> None:
        """Test sensor returns empty attributes when data is missing."""
        mock_coordinator.data = None
        sensor = OntarioTotalRateSensor(mock_coordinator)
        attrs = sensor.extra_state_attributes
        assert attrs == {}

    def test_sensor_icon(self, mock_coordinator) -> None:
        """Test sensor has correct icon."""
        sensor = OntarioTotalRateSensor(mock_coordinator)
        assert sensor._attr_icon == "mdi:scale-balance"


class TestTotalRateCADPerKwhSensor:
    """Tests for the CAD/kWh total-rate sibling used by the Energy Dashboard."""

    def test_sensor_value_is_total_rate_in_cad(self, mock_coordinator) -> None:
        """Test the CAD value is the cents value divided by 100."""
        sensor = sensor_module.OntarioTotalRateCADSensor(mock_coordinator)
        # 5.241 + 6.0 + 1.45 = 12.691 ¢/kWh = 0.12691 CAD/kWh
        assert sensor.native_value == pytest.approx(12.691 / 100)

    def test_sensor_metadata(self, mock_coordinator) -> None:
        """Test unit, state class, device class, precision and unique id."""
        sensor = sensor_module.OntarioTotalRateCADSensor(mock_coordinator)
        assert sensor.native_unit_of_measurement == "CAD/kWh"
        assert sensor.device_class is None
        assert sensor.state_class == SensorStateClass.MEASUREMENT
        assert sensor._attr_suggested_display_precision == 4
        assert sensor._attr_icon == "mdi:scale-balance"
        assert sensor.translation_key == "total_rate_cad_per_kwh"
        assert sensor.unique_id == "ontario_energy_pricing_total_rate_cad_per_kwh"

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns None when coordinator data is missing."""
        mock_coordinator.data = None
        sensor = sensor_module.OntarioTotalRateCADSensor(mock_coordinator)
        assert sensor.native_value is None

    def test_energy_dashboard_accepts_price_unit(self, mock_coordinator) -> None:
        """Test the unit matches the HA Energy Dashboard price-entity contract.

        homeassistant/components/energy/validate.py validates a price entity's
        unit with unit.endswith(ENERGY_PRICE_UNITS); the energy cost code then
        reads the suffix after "/" as the usage unit.
        """
        from homeassistant.components.energy.validate import ENERGY_PRICE_UNITS

        sensor = sensor_module.OntarioTotalRateCADSensor(mock_coordinator)
        unit = sensor.native_unit_of_measurement
        assert unit == "CAD/kWh"
        assert unit.endswith(ENERGY_PRICE_UNITS)
        assert unit.rpartition("/")[2] == "kWh"


class TestSensorUnitConversion:
    """Tests for unit conversion verification."""

    def test_lmp_cents_per_kwh(self, mock_coordinator) -> None:
        """Verify LMP is in cents per kWh."""
        sensor = OntarioCurrentLMPSensor(mock_coordinator)
        # 53.88 $/MWh / 10 = 5.388 ¢/kWh
        assert 0 < sensor.native_value < 50  # Reasonable cents range

    def test_ga_cents_per_kwh(self, mock_coordinator) -> None:
        """Verify GA is converted to cents per kWh."""
        sensor = OntarioGlobalAdjustmentSensor(mock_coordinator)
        # 0.06 $/kWh * 100 = 6.0 ¢/kWh
        assert 0 < sensor.native_value < 20  # Reasonable GA range


class TestForecastTodaySensor:
    """Tests for today's predispatch forecast sensor."""

    def test_sensor_state_and_attributes(self, mock_coordinator) -> None:
        """Test sensor exposes today's forecast average and hourly detail."""
        mock_coordinator.data = replace(
            mock_coordinator.data, forecast_today=_make_forecast("2026-04-12")
        )
        sensor = OntarioForecastTodaySensor(mock_coordinator)

        assert sensor.native_value == 4.5
        attrs = sensor.extra_state_attributes
        assert attrs["delivery_date"] == "2026-04-12"
        assert attrs["avg_price_mwh"] == 45.0
        assert attrs["min_price_hour"] == 3
        assert attrs["min_price_mwh"] == 10.0
        assert attrs["max_price_hour"] == 8
        assert attrs["max_price_mwh"] == 80.0
        assert attrs["cheapest_4_hours"] == [1, 2, 3, 4]
        assert attrs["cheapest_8_hours"] == [1, 2, 3, 4, 5, 6, 7, 8]
        assert attrs["cheapest_16_hours"] == [1, 2, 3, 4, 5, 6, 7, 8]

    def test_sensor_hourly_prices_attribute(self, mock_coordinator) -> None:
        """Test the forecast exposes per-hour zonal prices for charting."""
        mock_coordinator.data = replace(
            mock_coordinator.data, forecast_today=_make_forecast("2026-04-12")
        )
        sensor = OntarioForecastTodaySensor(mock_coordinator)

        attrs = sensor.extra_state_attributes
        assert attrs["hourly_prices"] == [
            {"hour": 1, "price_mwh": 20.0},
            {"hour": 2, "price_mwh": 40.0},
            {"hour": 3, "price_mwh": 10.0},
            {"hour": 4, "price_mwh": 30.0},
            {"hour": 5, "price_mwh": 50.0},
            {"hour": 6, "price_mwh": 60.0},
            {"hour": 7, "price_mwh": 70.0},
            {"hour": 8, "price_mwh": 80.0},
        ]

    def test_sensor_hourly_prices_sorted_by_hour(self, mock_coordinator) -> None:
        """Test hourly prices are ordered by delivery hour even if the feed is not."""
        forecast = _make_forecast("2026-04-12")
        shuffled = replace(forecast, hours=list(reversed(forecast.hours)))
        mock_coordinator.data = replace(mock_coordinator.data, forecast_today=shuffled)
        sensor = OntarioForecastTodaySensor(mock_coordinator)

        attrs = sensor.extra_state_attributes
        prices = attrs["hourly_prices"]
        assert [p["hour"] for p in prices] == [1, 2, 3, 4, 5, 6, 7, 8]
        assert prices[0]["price_mwh"] == 20.0
        assert prices[-1]["price_mwh"] == 80.0

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns None and empty attributes without forecast data."""
        sensor = OntarioForecastTodaySensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}

    def test_sensor_device_class_and_unit(self, mock_coordinator) -> None:
        """Test forecast sensor keeps ¢/kWh unit without MONETARY device class."""
        sensor = OntarioForecastTodaySensor(mock_coordinator)
        assert sensor.device_class is None
        assert sensor.native_unit_of_measurement == "¢/kWh"
        assert sensor._attr_icon == "mdi:weather-sunny"

    def test_sensor_unique_id(self, mock_coordinator) -> None:
        """Test sensor has correct unique_id."""
        sensor = OntarioForecastTodaySensor(mock_coordinator)
        assert sensor.unique_id == "ontario_energy_pricing_forecast_today"


class TestForecastTomorrowSensor:
    """Tests for tomorrow's day-ahead forecast sensor."""

    def test_sensor_state_and_attributes(self, mock_coordinator) -> None:
        """Test sensor exposes tomorrow's forecast average and hourly detail."""
        mock_coordinator.data = replace(
            mock_coordinator.data, forecast_tomorrow=_make_forecast("2026-04-13")
        )
        sensor = OntarioForecastTomorrowSensor(mock_coordinator)

        assert sensor.native_value == 4.5
        attrs = sensor.extra_state_attributes
        assert attrs["delivery_date"] == "2026-04-13"
        assert attrs["avg_price_mwh"] == 45.0
        assert attrs["min_price_hour"] == 3
        assert attrs["max_price_hour"] == 8
        assert attrs["cheapest_4_hours"] == [1, 2, 3, 4]

    def test_sensor_hourly_prices_attribute(self, mock_coordinator) -> None:
        """Test tomorrow's forecast exposes per-hour zonal prices too."""
        mock_coordinator.data = replace(
            mock_coordinator.data, forecast_tomorrow=_make_forecast("2026-04-13")
        )
        sensor = OntarioForecastTomorrowSensor(mock_coordinator)

        attrs = sensor.extra_state_attributes
        assert attrs["hourly_prices"][0] == {"hour": 1, "price_mwh": 20.0}
        assert attrs["hourly_prices"][-1] == {"hour": 8, "price_mwh": 80.0}
        assert len(attrs["hourly_prices"]) == 8

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns None and empty attributes when tomorrow is absent."""
        sensor = OntarioForecastTomorrowSensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}

    def test_sensor_device_class_and_unit(self, mock_coordinator) -> None:
        """Test forecast sensor keeps ¢/kWh unit without MONETARY device class."""
        sensor = OntarioForecastTomorrowSensor(mock_coordinator)
        assert sensor.device_class is None
        assert sensor.native_unit_of_measurement == "¢/kWh"
        assert sensor._attr_icon == "mdi:weather-partly-cloudy"

    def test_sensor_unique_id(self, mock_coordinator) -> None:
        """Test sensor has correct unique_id."""
        sensor = OntarioForecastTomorrowSensor(mock_coordinator)
        assert sensor.unique_id == "ontario_energy_pricing_forecast_tomorrow"


class TestRenewablePercentageSensor:
    """Tests for the renewable percentage sensor."""

    def test_sensor_state_and_attributes(self, mock_coordinator) -> None:
        """Test sensor reports zero-carbon share plus fuel-mix attributes."""
        mock_coordinator.data = replace(
            mock_coordinator.data, fuel_mix=_make_fuel_mix()
        )
        sensor = OntarioRenewablePercentageSensor(mock_coordinator)
        assert sensor.native_value == 77.7
        attrs = sensor.extra_state_attributes
        assert attrs["renewable_mw"] == 10650.0
        assert attrs["total_mw"] == 13700.0
        assert attrs["gas_mw"] == 3000.0
        assert attrs["timestamp"] == "2026-04-12T13:00:00+00:00"

    def test_sensor_metadata(self, mock_coordinator) -> None:
        """Test sensor unit, state class, precision, icon and unique id."""
        sensor = OntarioRenewablePercentageSensor(mock_coordinator)
        assert sensor.native_unit_of_measurement == "%"
        assert sensor.device_class is None
        assert sensor.state_class == SensorStateClass.MEASUREMENT
        assert sensor._attr_suggested_display_precision == 1
        assert sensor._attr_icon == "mdi:leaf"
        assert sensor.unique_id == "ontario_energy_pricing_renewable_percentage"

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns no value and no attributes without a fuel mix."""
        sensor = OntarioRenewablePercentageSensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}


class TestCarbonIntensitySensor:
    """Tests for the carbon intensity sensor."""

    def test_sensor_state_and_attributes(self, mock_coordinator) -> None:
        """Test sensor reports estimated grid carbon intensity."""
        mock_coordinator.data = replace(
            mock_coordinator.data, fuel_mix=_make_fuel_mix()
        )
        sensor = OntarioCarbonIntensitySensor(mock_coordinator)
        assert sensor.native_value == 101.5
        attrs = sensor.extra_state_attributes
        assert attrs["gas_mw"] == 3000.0
        assert attrs["total_mw"] == 13700.0
        assert attrs["timestamp"] == "2026-04-12T13:00:00+00:00"

    def test_sensor_metadata(self, mock_coordinator) -> None:
        """Test sensor unit, state class, precision, icon and unique id."""
        sensor = OntarioCarbonIntensitySensor(mock_coordinator)
        assert sensor.native_unit_of_measurement == "gCO2/kWh"
        assert sensor.device_class is None
        assert sensor.state_class == SensorStateClass.MEASUREMENT
        assert sensor._attr_suggested_display_precision == 1
        assert sensor._attr_icon == "mdi:molecule-co2"
        assert sensor.unique_id == "ontario_energy_pricing_carbon_intensity"

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns no value and no attributes without a fuel mix."""
        sensor = OntarioCarbonIntensitySensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}


# (sensor class, expected MW, expected share %, icon, translation key) for the
# _make_fuel_mix() fixture: total 13700 MW (nuclear 8000, hydro 2000, wind 500,
# solar 100, gas 3000, biofuel 50, other 50).
_FUEL_SENSOR_SPECS = (
    (OntarioNuclearGenerationSensor, 8000.0, 58.4, "mdi:atom", "nuclear_generation"),
    (OntarioHydroGenerationSensor, 2000.0, 14.6, "mdi:water", "hydro_generation"),
    (OntarioWindGenerationSensor, 500.0, 3.6, "mdi:wind", "wind_generation"),
    (OntarioSolarGenerationSensor, 100.0, 0.7, "mdi:solar-power", "solar_generation"),
    (OntarioGasGenerationSensor, 3000.0, 21.9, "mdi:fire", "gas_generation"),
    (OntarioBiofuelGenerationSensor, 50.0, 0.4, "mdi:sprout", "biofuel_generation"),
    (OntarioOtherGenerationSensor, 50.0, 0.4, "mdi:flash", "other_generation"),
)


class TestFuelGenerationSensors:
    """Per-fuel generation output sensors: MW state plus share attributes."""

    @pytest.mark.parametrize(
        ("sensor_cls", "expected_mw", "expected_share", "icon", "fuel_key"),
        _FUEL_SENSOR_SPECS,
    )
    def test_sensor_state_and_share(
        self, mock_coordinator, sensor_cls, expected_mw, expected_share, icon, fuel_key
    ) -> None:
        """Each fuel sensor reports its MW output and share of total generation."""
        mock_coordinator.data = replace(
            mock_coordinator.data, fuel_mix=_make_fuel_mix()
        )
        sensor = sensor_cls(mock_coordinator)
        assert sensor.native_value == expected_mw
        attrs = sensor.extra_state_attributes
        assert attrs["share_percent"] == expected_share
        assert attrs["total_mw"] == 13700.0
        assert attrs["timestamp"] == "2026-04-12T13:00:00+00:00"

    @pytest.mark.parametrize(
        ("sensor_cls", "expected_mw", "expected_share", "icon", "fuel_key"),
        _FUEL_SENSOR_SPECS,
    )
    def test_sensor_metadata(
        self, mock_coordinator, sensor_cls, expected_mw, expected_share, icon, fuel_key
    ) -> None:
        """Fuel sensors declare MW units, measurement class, precision, unique IDs."""
        sensor = sensor_cls(mock_coordinator)
        assert sensor.native_unit_of_measurement == "MW"
        assert sensor.device_class is None
        assert sensor.state_class == SensorStateClass.MEASUREMENT
        assert sensor._attr_suggested_display_precision == 1
        assert sensor._attr_icon == icon
        assert sensor.unique_id == f"ontario_energy_pricing_{fuel_key}"

    def test_missing_fuel_mix(self, mock_coordinator) -> None:
        """Fuel sensors report unavailable without a fuel mix."""
        sensor = OntarioNuclearGenerationSensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}

    def test_zero_total_share_is_none(self, mock_coordinator) -> None:
        """A zero-total mix reports 0.0 MW and no share instead of dividing by zero."""
        mock_coordinator.data = replace(
            mock_coordinator.data,
            fuel_mix=FuelMixData(timestamp=datetime(2026, 4, 12, 13, 0, tzinfo=UTC)),
        )
        sensor = OntarioGasGenerationSensor(mock_coordinator)
        assert sensor.native_value == 0.0
        assert sensor.extra_state_attributes["share_percent"] is None

    def test_fuel_sensors_expose_gen_output_age(self, mock_coordinator) -> None:
        """Fuel sensors report when the generator-output feed last updated."""
        mock_coordinator.data = replace(
            mock_coordinator.data,
            fuel_mix=_make_fuel_mix(),
            feed_last_updated={"gen_output": _FEED_STAMP},
        )
        sensor = OntarioSolarGenerationSensor(mock_coordinator)
        assert (
            sensor.extra_state_attributes["feed_last_updated"]
            == _FEED_STAMP.isoformat()
        )


class TestShadowPriceSensors:
    """Tests for shadow-price max/avg and binding-constraint sensors."""

    def test_max_price_state_and_attributes(self, mock_coordinator) -> None:
        """Test max shadow price across all constraints and intervals."""
        mock_coordinator.data = replace(
            mock_coordinator.data, shadow_prices=_make_shadow_data()
        )
        sensor = OntarioShadowPriceMaxSensor(mock_coordinator)
        assert sensor.native_value == 25.0
        attrs = sensor.extra_state_attributes
        assert attrs["binding_constraint_count"] == 2
        assert attrs["binding_interval_count"] == 3
        assert attrs["constraint_count"] == 3
        assert sensor.native_unit_of_measurement == "$/MWh"
        assert sensor.state_class == SensorStateClass.MEASUREMENT
        assert sensor._attr_suggested_display_precision == 2
        assert sensor._attr_icon == "mdi:cash-multiple"
        assert sensor.unique_id == "ontario_energy_pricing_shadow_price_max"

    def test_avg_price_state_and_attributes(self, mock_coordinator) -> None:
        """Test average shadow price across all constraints and intervals."""
        mock_coordinator.data = replace(
            mock_coordinator.data, shadow_prices=_make_shadow_data()
        )
        sensor = OntarioShadowPriceAvgSensor(mock_coordinator)
        assert sensor.native_value == 4.72
        attrs = sensor.extra_state_attributes
        assert attrs["interval_count"] == 9
        assert attrs["constraint_count"] == 3
        assert sensor.native_unit_of_measurement == "$/MWh"
        assert sensor._attr_suggested_display_precision == 2
        assert sensor._attr_icon == "mdi:chart-line-variant"
        assert sensor.unique_id == "ontario_energy_pricing_shadow_price_avg"

    def test_binding_constraints_state_and_attributes(self, mock_coordinator) -> None:
        """Test binding constraint count counts distinct constraints."""
        mock_coordinator.data = replace(
            mock_coordinator.data, shadow_prices=_make_shadow_data()
        )
        sensor = OntarioBindingConstraintsSensor(mock_coordinator)
        assert sensor.native_value == 2
        attrs = sensor.extra_state_attributes
        assert attrs["binding_constraint_names"] == ["C1", "C2"]
        assert attrs["binding_interval_count"] == 3
        assert attrs["constraint_count"] == 3
        assert sensor.native_unit_of_measurement is None
        assert sensor._attr_suggested_display_precision == 0
        assert sensor._attr_icon == "mdi:transmission-tower"
        assert sensor.unique_id == "ontario_energy_pricing_binding_constraints"

    def test_sensors_missing_data(self, mock_coordinator) -> None:
        """Test all shadow-price sensors are empty without shadow price data."""
        for cls in (
            OntarioShadowPriceMaxSensor,
            OntarioShadowPriceAvgSensor,
            OntarioBindingConstraintsSensor,
        ):
            sensor = cls(mock_coordinator)
            assert sensor.native_value is None
            assert sensor.extra_state_attributes == {}

    def test_empty_constraints_report_zero(self, mock_coordinator) -> None:
        """Test an empty feed reports 0.0 prices and zero binding constraints."""
        mock_coordinator.data = replace(
            mock_coordinator.data, shadow_prices=_make_shadow_data({})
        )
        assert OntarioShadowPriceMaxSensor(mock_coordinator).native_value == 0.0
        assert OntarioShadowPriceAvgSensor(mock_coordinator).native_value == 0.0
        assert OntarioBindingConstraintsSensor(mock_coordinator).native_value == 0


class TestIntertieLMPSensor:
    """Tests for the intertie LMP sensor."""

    def test_sensor_state_and_attributes(self, mock_coordinator) -> None:
        """Test sensor averages latest intertie LMPs and lists each point."""
        mock_coordinator.data = replace(
            mock_coordinator.data, intertie_lmp=_make_intertie_data()
        )
        sensor = OntarioIntertieLMPSensor(mock_coordinator)
        assert sensor.native_value == 31.0
        attrs = sensor.extra_state_attributes
        assert attrs["latest_prices"] == {
            "EC.MARITIMES_NYSI:LMP": 40.0,
            "EC.QUEBEC:LMP": 22.0,
        }
        assert attrs["intertie_points"] == [
            "EC.MARITIMES_NYSI:LMP",
            "EC.QUEBEC:LMP",
        ]
        assert attrs["intertie_lmp_max"] == 40.0
        assert attrs["intertie_lmp_min"] == 22.0
        assert attrs["intertie_lmp_spread"] == 18.0
        assert attrs["delivery_date"] == "2026-04-12"
        assert attrs["delivery_hour"] == 14
        assert sensor.native_unit_of_measurement == "$/MWh"
        assert sensor._attr_suggested_display_precision == 2
        assert sensor._attr_icon == "mdi:swap-horizontal"
        assert sensor.unique_id == "ontario_energy_pricing_intertie_lmp"

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns no value and no attributes without intertie data."""
        sensor = OntarioIntertieLMPSensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}

    def test_sensor_empty_lmp_data(self, mock_coordinator) -> None:
        """Test sensor is empty when the feed has no intertie rows."""
        mock_coordinator.data = replace(
            mock_coordinator.data,
            intertie_lmp=IESOIntertieLMPData(
                delivery_date="2026-04-12",
                delivery_hour=14,
                created_at=datetime(2026, 4, 12, 13, 0, tzinfo=UTC),
                lmp_data=[],
            ),
        )
        sensor = OntarioIntertieLMPSensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}

    def test_latest_price_per_point_across_hours_and_order(
        self, mock_coordinator
    ) -> None:
        """Latest-per-point picks max (hour, interval) regardless of row order."""

        def point(
            name: str, hour: int, interval: int, lmp_mwh: float
        ) -> IESOIntertieLMP:
            return IESOIntertieLMP(
                intertie_point=name,
                delivery_date="2026-04-12",
                delivery_hour=hour,
                interval=interval,
                lmp_mwh=lmp_mwh,
                flag="",
            )

        mock_coordinator.data = replace(
            mock_coordinator.data,
            intertie_lmp=IESOIntertieLMPData(
                delivery_date="2026-04-12",
                delivery_hour=15,
                created_at=datetime(2026, 4, 12, 13, 0, tzinfo=UTC),
                lmp_data=[
                    point("EC.QUEBEC:LMP", 14, 3, 20.0),
                    point("EC.MARITIMES_NYSI:LMP", 15, 2, 45.0),
                    point("EC.QUEBEC:LMP", 15, 1, 60.0),
                    point("EC.MARITIMES_NYSI:LMP", 14, 12, 35.0),
                ],
            ),
        )
        sensor = OntarioIntertieLMPSensor(mock_coordinator)
        assert sensor.native_value == 52.5
        attrs = sensor.extra_state_attributes
        assert attrs["latest_prices"] == {
            "EC.MARITIMES_NYSI:LMP": 45.0,
            "EC.QUEBEC:LMP": 60.0,
        }
        assert attrs["intertie_lmp_max"] == 60.0
        assert attrs["intertie_lmp_min"] == 45.0
        assert attrs["intertie_lmp_spread"] == 15.0


class TestTotalDemandSensor:
    """Tests for the total demand sensor."""

    def test_sensor_state_and_attributes(self, mock_coordinator) -> None:
        """Test sensor sums demand across all zones."""
        mock_coordinator.data = replace(
            mock_coordinator.data, demand_zonal=_make_demand_data()
        )
        sensor = OntarioTotalDemandSensor(mock_coordinator)
        assert sensor.native_value == 7100.5
        attrs = sensor.extra_state_attributes
        assert attrs["zone_count"] == 3
        assert attrs["demand_by_zone"] == {
            "TORONTO": 5200.5,
            "OTTAWA": 1500.0,
            "NORTHWEST": 400.0,
        }
        assert attrs["interval_timestamp"] == "2026-04-12T13:05:00+00:00"
        assert sensor.native_unit_of_measurement == "MW"
        assert sensor.device_class == SensorDeviceClass.POWER
        assert sensor._attr_suggested_display_precision == 1
        assert sensor._attr_icon == "mdi:gauge"
        assert sensor.unique_id == "ontario_energy_pricing_total_demand"

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns no value and no attributes without demand data."""
        sensor = OntarioTotalDemandSensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}

    def test_sensor_empty_demand_data(self, mock_coordinator) -> None:
        """Test sensor is empty when the demand feed has no rows."""
        mock_coordinator.data = replace(
            mock_coordinator.data, demand_zonal=IESODemandZonalData(demand_data=[])
        )
        sensor = OntarioTotalDemandSensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}


class TestZonalDemandSensor:
    """Tests for the configured-zone demand sensor."""

    def test_sensor_state_and_attributes(self, mock_coordinator) -> None:
        """Test sensor reports demand for the coordinator's zone."""
        mock_coordinator.zone = "TORONTO"
        mock_coordinator.data = replace(
            mock_coordinator.data, demand_zonal=_make_demand_data()
        )
        sensor = OntarioZonalDemandSensor(mock_coordinator)
        assert sensor.native_value == 5200.5
        attrs = sensor.extra_state_attributes
        assert attrs["zone"] == "TORONTO"
        assert attrs["interval_timestamp"] == "2026-04-12T13:05:00+00:00"
        assert sensor.native_unit_of_measurement == "MW"
        assert sensor.device_class == SensorDeviceClass.POWER
        assert sensor._attr_suggested_display_precision == 1
        assert sensor._attr_icon == "mdi:map-marker-radius"
        assert sensor.unique_id == "ontario_energy_pricing_zonal_demand"

    def test_sensor_uses_coordinator_zone(self, mock_coordinator) -> None:
        """Test sensor follows the coordinator's resolved zone."""
        mock_coordinator.zone = "OTTAWA"
        mock_coordinator.data = replace(
            mock_coordinator.data, demand_zonal=_make_demand_data()
        )
        sensor = OntarioZonalDemandSensor(mock_coordinator)
        assert sensor.native_value == 1500.0

    def test_sensor_unknown_zone(self, mock_coordinator) -> None:
        """Test an unknown zone returns no value and lists available zones."""
        mock_coordinator.zone = "UNKNOWN"
        mock_coordinator.data = replace(
            mock_coordinator.data, demand_zonal=_make_demand_data()
        )
        sensor = OntarioZonalDemandSensor(mock_coordinator)
        assert sensor.native_value is None
        attrs = sensor.extra_state_attributes
        assert attrs["zone"] == "UNKNOWN"
        assert attrs["available_zones"] == ["NORTHWEST", "OTTAWA", "TORONTO"]

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns no value and no attributes without demand data."""
        mock_coordinator.zone = "TORONTO"
        sensor = OntarioZonalDemandSensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}


class TestOutageSensors:
    """Tests for the transmission outage count sensor."""

    def test_outage_count_state_and_attributes(self, mock_coordinator) -> None:
        """Test sensor counts active outages; zone count filters statuses too."""
        mock_coordinator.zone = "TORONTO"
        mock_coordinator.data = replace(
            mock_coordinator.data, tx_outages=_make_outages_data()
        )
        sensor = OntarioOutageCountSensor(mock_coordinator)
        assert sensor.native_value == 3
        attrs = sensor.extra_state_attributes
        assert attrs["total_outages"] == 4
        assert attrs["zone"] == "TORONTO"
        # TORONTO has IMPL + APPROVED rows; only the IMPL row is active.
        assert attrs["zone_outage_count"] == 1
        assert sensor.native_unit_of_measurement is None
        assert sensor._attr_suggested_display_precision == 0
        assert sensor._attr_icon == "mdi:power-plug-off"
        assert sensor.unique_id == "ontario_energy_pricing_outage_count"

    def test_zone_count_filters_non_active_statuses(self, mock_coordinator) -> None:
        """zone_outage_count counts only active outages, like the state."""
        mock_coordinator.zone = "TORONTO"
        mock_coordinator.data = replace(
            mock_coordinator.data,
            tx_outages=IESOTxOutagesData(
                delivery_date="2026-04-12",
                created_at=datetime(2026, 4, 12, 13, 0, tzinfo=UTC),
                outages=[
                    IESOTxOutage(
                        equipment_name="TORONTO NORTH",
                        equipment_type="Line",
                        zone="TORONTO",
                        start_date="2026-04-12",
                        start_time="08:00:00",
                        end_date="2026-04-12",
                        end_time="18:00:00",
                        status="AA",
                        reason="Scheduled",
                    ),
                    IESOTxOutage(
                        equipment_name="TORONTO SOUTH",
                        equipment_type="Line",
                        zone="TORONTO",
                        start_date="2026-04-12",
                        start_time="08:00:00",
                        end_date="2026-04-12",
                        end_time="18:00:00",
                        status="FA",
                        reason="Scheduled",
                    ),
                ],
            ),
        )
        sensor = OntarioOutageCountSensor(mock_coordinator)
        assert sensor.native_value == 0
        attrs = sensor.extra_state_attributes
        assert attrs["total_outages"] == 2
        assert attrs["zone_outage_count"] == 0

    def test_outage_sensor_missing_data(self, mock_coordinator) -> None:
        """Test the outage sensor is empty without outage data."""
        count = OntarioOutageCountSensor(mock_coordinator)
        assert count.native_value is None
        assert count.extra_state_attributes == {}


@pytest.mark.asyncio
async def test_async_setup_entry_adds_all_sensors(
    mock_hass, mock_config_entry, mock_coordinator
) -> None:
    """Test sensor platform registers price, forecast and grid-data sensors."""
    mock_config_entry.runtime_data = mock_coordinator
    added: list[object] = []
    async_add_entities = MagicMock(side_effect=lambda entities: added.extend(entities))

    await async_setup_entry(mock_hass, mock_config_entry, async_add_entities)

    async_add_entities.assert_called_once()
    assert len(added) == 23
    assert [type(entity) for entity in added] == [
        OntarioCurrentLMPSensor,
        OntarioHourAverageLMPSensor,
        OntarioGlobalAdjustmentSensor,
        OntarioTotalRateSensor,
        sensor_module.OntarioTotalRateCADSensor,
        OntarioForecastTodaySensor,
        OntarioForecastTomorrowSensor,
        OntarioRenewablePercentageSensor,
        OntarioCarbonIntensitySensor,
        OntarioNuclearGenerationSensor,
        OntarioHydroGenerationSensor,
        OntarioWindGenerationSensor,
        OntarioSolarGenerationSensor,
        OntarioGasGenerationSensor,
        OntarioBiofuelGenerationSensor,
        OntarioOtherGenerationSensor,
        OntarioShadowPriceMaxSensor,
        OntarioShadowPriceAvgSensor,
        OntarioBindingConstraintsSensor,
        OntarioIntertieLMPSensor,
        OntarioTotalDemandSensor,
        OntarioZonalDemandSensor,
        OntarioOutageCountSensor,
    ]
    assert all(entity.coordinator is mock_coordinator for entity in added)
    # The fake capacity-impact sensor must stay removed.
    assert not hasattr(sensor_module, "OntarioOutageCapacityImpactSensor")
    assert {entity.unique_id for entity in added} == {
        "ontario_energy_pricing_current_lmp",
        "ontario_energy_pricing_hour_average_lmp",
        "ontario_energy_pricing_global_adjustment",
        "ontario_energy_pricing_total_rate",
        "ontario_energy_pricing_total_rate_cad_per_kwh",
        "ontario_energy_pricing_forecast_today",
        "ontario_energy_pricing_forecast_tomorrow",
        "ontario_energy_pricing_renewable_percentage",
        "ontario_energy_pricing_carbon_intensity",
        "ontario_energy_pricing_nuclear_generation",
        "ontario_energy_pricing_hydro_generation",
        "ontario_energy_pricing_wind_generation",
        "ontario_energy_pricing_solar_generation",
        "ontario_energy_pricing_gas_generation",
        "ontario_energy_pricing_biofuel_generation",
        "ontario_energy_pricing_other_generation",
        "ontario_energy_pricing_shadow_price_max",
        "ontario_energy_pricing_shadow_price_avg",
        "ontario_energy_pricing_binding_constraints",
        "ontario_energy_pricing_intertie_lmp",
        "ontario_energy_pricing_total_demand",
        "ontario_energy_pricing_zonal_demand",
        "ontario_energy_pricing_outage_count",
    }


_FEED_STAMP = datetime(2026, 4, 12, 13, 0, tzinfo=UTC)


class TestGridSensorFeedAgeAttributes:
    """Grid value sensors expose their feed's last successful-fetch time."""

    def test_renewable_and_carbon_expose_gen_output_age(self, mock_coordinator) -> None:
        """Fuel-mix sensors report when the generator-output feed last updated."""
        mock_coordinator.data = replace(
            mock_coordinator.data,
            fuel_mix=_make_fuel_mix(),
            feed_last_updated={"gen_output": _FEED_STAMP},
        )
        renewable = OntarioRenewablePercentageSensor(mock_coordinator)
        carbon = OntarioCarbonIntensitySensor(mock_coordinator)
        assert (
            renewable.extra_state_attributes["feed_last_updated"]
            == _FEED_STAMP.isoformat()
        )
        assert (
            carbon.extra_state_attributes["feed_last_updated"]
            == _FEED_STAMP.isoformat()
        )

    def test_shadow_sensors_expose_shadow_prices_age(self, mock_coordinator) -> None:
        """Shadow-price sensors report when that feed last updated."""
        mock_coordinator.data = replace(
            mock_coordinator.data,
            shadow_prices=_make_shadow_data(),
            feed_last_updated={"shadow_prices": _FEED_STAMP},
        )
        for sensor in (
            OntarioShadowPriceMaxSensor(mock_coordinator),
            OntarioShadowPriceAvgSensor(mock_coordinator),
            OntarioBindingConstraintsSensor(mock_coordinator),
        ):
            assert (
                sensor.extra_state_attributes["feed_last_updated"]
                == _FEED_STAMP.isoformat()
            )

    def test_demand_sensors_expose_demand_zonal_age(self, mock_coordinator) -> None:
        """Demand sensors report when the zonal-demand feed last updated."""
        mock_coordinator.zone = "TORONTO"
        mock_coordinator.data = replace(
            mock_coordinator.data,
            demand_zonal=_make_demand_data(),
            feed_last_updated={"demand_zonal": _FEED_STAMP},
        )
        for sensor in (
            OntarioTotalDemandSensor(mock_coordinator),
            OntarioZonalDemandSensor(mock_coordinator),
        ):
            assert (
                sensor.extra_state_attributes["feed_last_updated"]
                == _FEED_STAMP.isoformat()
            )

    def test_outage_sensor_exposes_tx_outages_age(self, mock_coordinator) -> None:
        """The outage sensor reports when the transmission-outage feed updated."""
        mock_coordinator.zone = "TORONTO"
        mock_coordinator.data = replace(
            mock_coordinator.data,
            tx_outages=_make_outages_data(),
            feed_last_updated={"tx_outages": _FEED_STAMP},
        )
        for sensor in (OntarioOutageCountSensor(mock_coordinator),):
            assert (
                sensor.extra_state_attributes["feed_last_updated"]
                == _FEED_STAMP.isoformat()
            )

    def test_no_stamp_means_no_feed_age_attribute(self, mock_coordinator) -> None:
        """Without a recorded fetch time the attribute stays absent."""
        mock_coordinator.data = replace(
            mock_coordinator.data, fuel_mix=_make_fuel_mix()
        )
        sensor = OntarioRenewablePercentageSensor(mock_coordinator)
        assert "feed_last_updated" not in sensor.extra_state_attributes


@pytest.mark.asyncio
async def test_async_setup_entry_debug_log_does_not_dump_entry_data(
    mock_hass, mock_config_entry, mock_coordinator, caplog
) -> None:
    """Setup debug logging must not dump raw entry data (location is private)."""
    mock_config_entry.runtime_data = mock_coordinator
    added: list[object] = []
    with caplog.at_level(logging.DEBUG):
        await async_setup_entry(
            mock_hass, mock_config_entry, lambda entities: added.extend(entities)
        )
    assert len(added) == 23
    messages = " ".join(record.getMessage() for record in caplog.records)
    assert "Oakville" not in messages
