"""Tests for sensor entities."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
from unittest.mock import MagicMock

import pytest

from custom_components.ontario_energy_pricing.ieso_predispatch import (
    IESOForecastData,
    IESOForecastHour,
)
from custom_components.ontario_energy_pricing.sensor import (
    OntarioCurrentLMPSensor,
    OntarioForecastTodaySensor,
    OntarioForecastTomorrowSensor,
    OntarioGlobalAdjustmentSensor,
    OntarioHourAverageLMPSensor,
    OntarioTotalRateSensor,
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
        created_at=datetime(2026, 4, 12, 6, 0, tzinfo=timezone.utc),
        hours=hours,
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
        assert sensor.unit_of_measurement == "¢/kWh"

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
        assert sensor.unit_of_measurement == "¢/kWh"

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

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns None and empty attributes without forecast data."""
        sensor = OntarioForecastTodaySensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}

    def test_sensor_device_class_and_unit(self, mock_coordinator) -> None:
        """Test forecast sensor keeps ¢/kWh unit without MONETARY device class."""
        sensor = OntarioForecastTodaySensor(mock_coordinator)
        assert sensor.device_class is None
        assert sensor.unit_of_measurement == "¢/kWh"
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

    def test_sensor_missing_data(self, mock_coordinator) -> None:
        """Test sensor returns None and empty attributes when tomorrow is absent."""
        sensor = OntarioForecastTomorrowSensor(mock_coordinator)
        assert sensor.native_value is None
        assert sensor.extra_state_attributes == {}

    def test_sensor_device_class_and_unit(self, mock_coordinator) -> None:
        """Test forecast sensor keeps ¢/kWh unit without MONETARY device class."""
        sensor = OntarioForecastTomorrowSensor(mock_coordinator)
        assert sensor.device_class is None
        assert sensor.unit_of_measurement == "¢/kWh"
        assert sensor._attr_icon == "mdi:weather-partly-cloudy"

    def test_sensor_unique_id(self, mock_coordinator) -> None:
        """Test sensor has correct unique_id."""
        sensor = OntarioForecastTomorrowSensor(mock_coordinator)
        assert sensor.unique_id == "ontario_energy_pricing_forecast_tomorrow"


@pytest.mark.asyncio
async def test_async_setup_entry_adds_six_sensors(
    mock_hass, mock_config_entry, mock_coordinator
) -> None:
    """Test sensor platform registers all six sensors including forecasts."""
    mock_config_entry.runtime_data = mock_coordinator
    added: list[object] = []
    async_add_entities = MagicMock(side_effect=lambda entities: added.extend(entities))

    await async_setup_entry(mock_hass, mock_config_entry, async_add_entities)

    async_add_entities.assert_called_once()
    assert len(added) == 6
    assert [type(entity) for entity in added] == [
        OntarioCurrentLMPSensor,
        OntarioHourAverageLMPSensor,
        OntarioGlobalAdjustmentSensor,
        OntarioTotalRateSensor,
        OntarioForecastTodaySensor,
        OntarioForecastTomorrowSensor,
    ]
    assert all(entity.coordinator is mock_coordinator for entity in added)
    assert {entity.unique_id for entity in added} == {
        "ontario_energy_pricing_current_lmp",
        "ontario_energy_pricing_hour_average_lmp",
        "ontario_energy_pricing_global_adjustment",
        "ontario_energy_pricing_total_rate",
        "ontario_energy_pricing_forecast_today",
        "ontario_energy_pricing_forecast_tomorrow",
    }
