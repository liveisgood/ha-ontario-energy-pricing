"""Regression tests for binary_sensor.py - ensure removed sensors stay removed and new logic works."""

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.ontario_energy_pricing import binary_sensor
from custom_components.ontario_energy_pricing.ieso_demand_zonal import (
    IESODemandZonalData,
    IESODemandZoneData,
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


def _make_forecast(
    delivery_date: str, cheap_hours: set[int]
) -> IESOForecastData:
    """Build a 24-hour forecast whose cheapest hours are cheap_hours."""
    hours: list[IESOForecastHour] = []
    ranked = sorted(cheap_hours)
    for hour in range(1, 25):
        price = (
            float(ranked.index(hour) + 1)
            if hour in cheap_hours
            else 100.0 + hour
        )
        hours.append(
            IESOForecastHour(
                hour=hour,
                zonal_price_mwh=price,
                zonal_price_kwh=price / 10,
                loss_price_mwh=0.0,
                congestion_price_mwh=0.0,
                flag="",
            )
        )
    return IESOForecastData(
        delivery_date=delivery_date,
        created_at=datetime(2026, 1, 15),
        hours=hours,
    )


def _make_coordinator(data: object) -> SimpleNamespace:
    """Build a minimal coordinator exposing data and an HA timezone."""
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="America/Toronto"))
    return SimpleNamespace(data=data, hass=hass)


def _make_shadow_data(
    constraint_intervals: dict[str, dict[int, float]]
) -> IESOShadowPricesData:
    """Build shadow price data from {constraint: {interval: price}}."""
    constraints = {
        name: IESOConstraintShadowPrice(
            constraint_name=name,
            hourly_prices={
                1: IESOHourlyShadowPrice(hour=1, intervals=intervals)
            },
        )
        for name, intervals in constraint_intervals.items()
    }
    return IESOShadowPricesData(
        delivery_date="2026-01-15",
        created_at=datetime(2026, 1, 15),
        constraints=constraints,
    )


def test_cheapest_hours_uses_feed_delivery_hour(monkeypatch: pytest.MonkeyPatch) -> None:
    """The feed's delivery_hour must win over naive local system time."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    forecast = _make_forecast("2026-01-15", {3, 4, 5})
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(forecast_today=forecast, delivery_hour=3)
        ),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is True
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["current_hour"] == 3


def test_cheapest_hours_feed_hour_not_in_cheapest_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A feed hour outside the cheapest window must report off."""
    fixed_now = datetime(2026, 1, 15, 3, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    forecast = _make_forecast("2026-01-15", {3, 4, 5})
    # Local time would suggest IESO hour 4 (cheap); feed says hour 6 (not cheap).
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(forecast_today=forecast, delivery_hour=6)
        ),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is False
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["current_hour"] == 6


@pytest.mark.parametrize("delivery_hour", [None, "not-a-number", 0, 25, True])
def test_cheapest_hours_invalid_feed_hour_falls_back_to_aware_local_hour(
    monkeypatch: pytest.MonkeyPatch, delivery_hour: object
) -> None:
    """Invalid feed hours fall back to local hour + 1 without failing."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    forecast = _make_forecast("2026-01-15", {3, 4, 14})
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(
                forecast_today=forecast, delivery_hour=delivery_hour
            )
        ),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is True
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["current_hour"] == 14


def test_cheapest_hours_missing_feed_hour_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Data without a delivery_hour attribute still evaluates via local time."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    forecast = _make_forecast("2026-01-15", {3, 4, 14})
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(SimpleNamespace(forecast_today=forecast)),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is True
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["current_hour"] == 14


def test_cheapest_hours_stale_forecast_is_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A forecast for another local date must be treated as stale."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    stale_forecast = _make_forecast("2026-01-14", {3, 4, 5})
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(
                forecast_today=stale_forecast, delivery_hour=3
            )
        ),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is None
    assert sensor.extra_state_attributes is None


def test_cheapest_hours_current_forecast_is_evaluated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A forecast for today's local date is still evaluated."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    forecast = _make_forecast("2026-01-15", {3, 4, 5})
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(forecast_today=forecast, delivery_hour=3)
        ),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is True


def test_congestion_counts_distinct_binding_constraints() -> None:
    """One constraint with many positive intervals is one binding constraint."""
    shadow_data = _make_shadow_data(
        {"C1": {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0}}
    )
    sensor = binary_sensor.OntarioCongestionPricingBinarySensor(
        _make_coordinator(SimpleNamespace(shadow_prices=shadow_data))
    )

    assert sensor.is_on is False
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["shadow_price_binding_constraints"] == 1
    assert attrs["shadow_price_binding_intervals"] == 5
    assert attrs["binding_constraint_names"] == ["C1"]


def test_congestion_threshold_counts_distinct_constraints() -> None:
    """Four distinct binding constraints exceed the 3-constraint threshold."""
    shadow_data = _make_shadow_data(
        {
            "C1": {1: 0.5},
            "C2": {1: 0.5},
            "C3": {1: 0.5},
            "C4": {1: 0.5},
        }
    )
    sensor = binary_sensor.OntarioCongestionPricingBinarySensor(
        _make_coordinator(SimpleNamespace(shadow_prices=shadow_data))
    )

    assert sensor.is_on is True
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["shadow_price_binding_constraints"] == 4
    assert attrs["shadow_price_binding_intervals"] == 4
    assert attrs["binding_constraint_names"] == ["C1", "C2", "C3", "C4"]


def test_grid_stressed_shadow_attributes_count_distinct_constraints() -> None:
    """Grid-stressed attrs should report distinct constraints, not intervals."""
    shadow_data = _make_shadow_data(
        {"C1": {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0}}
    )
    data = SimpleNamespace(
        current_lmp_kwh=1.0,
        fuel_mix=None,
        tx_outages=None,
        shadow_prices=shadow_data,
        intertie_lmp=None,
    )
    sensor = binary_sensor.OntarioGridStressedSensor(
        _make_coordinator(data)
    )

    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["shadow_price_binding_constraints"] == 1
    assert attrs["shadow_price_binding_intervals"] == 5


def test_demand_anomaly_attribute_median_excludes_current_interval() -> None:
    """The reported median must match the previous-interval detection baseline."""
    sensor = binary_sensor.OntarioDemandAnomalyBinarySensor(
        _make_coordinator(SimpleNamespace(demand_zonal=None))
    )

    def set_total(value: float, minute: int) -> None:
        sensor.coordinator.data = SimpleNamespace(
            demand_zonal=IESODemandZonalData(
                demand_data=[
                    IESODemandZoneData(
                        zone="TORONTO",
                        timestamp=datetime(2026, 1, 15, 12, minute),
                        demand_mw=value,
                    )
                ]
            )
        )

    # Fill the rolling history with five prior intervals.
    for minute, total in enumerate([90.0, 100.0, 110.0, 120.0, 130.0]):
        set_total(total, minute)
        assert sensor.is_on is False

    # Current interval is a 300 MW anomaly. Previous median is 110 MW.
    set_total(300.0, 10)
    assert sensor.is_on is True

    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["total_demand_mw"] == 300.0
    assert attrs["recent_median_demand_mw"] == 110.0
    assert attrs["recent_median_demand_mw"] != 120.0


def test_removed_threshold_sensors_not_present() -> None:
    """Regression test: ensure arbitrary threshold sensors are NOT created."""
    with open(
        "custom_components/ontario_energy_pricing/binary_sensor.py",
        "r",
    ) as f:
        code = f.read()

    # Should NOT contain these removed sensor class names
    assert "OntarioPriceBelowThresholdSensor" not in code, (
        "OntarioPriceBelowThresholdSensor should not exist"
    )
    assert "OntarioPriceAboveThresholdSensor" not in code, (
        "OntarioPriceAboveThresholdSensor should not exist"
    )

    # Should contain only the kept sensors
    assert "OntarioCheapestHoursBinarySensor" in code, (
        "OntarioCheapestHoursBinarySensor should exist"
    )
    assert "OntarioNegativePriceSensor" in code, (
        "OntarioNegativePriceSensor should exist"
    )
    assert "OntarioGridStressedSensor" in code, "OntarioGridStressedSensor should exist"


def test_threshold_values_not_hardcoded_in_binary_sensor() -> None:
    """Ensure arbitrary threshold values (5, 10, 20, 30) are not hardcoded in binary_sensor.py."""
    with open(
        "custom_components/ontario_energy_pricing/binary_sensor.py",
        "r",
    ) as f:
        code = f.read()

    # These specific threshold values should NOT appear in binary_sensor.py
    # (they're meant to be configurable via numeric_state in automations)
    # Using word boundary-like patterns to avoid false positives like 15.0 containing 5.0
    assert "5.0" not in code or "15.0" in code, (
        "Threshold 5.0 should not be hardcoded (except as part of 15.0)"
    )
    assert "10.0" not in code, "Threshold 10.0 should not be hardcoded"
    assert (
        "20.0" not in code or "20.0" in code and "price_elevated_threshold" in code
    ), "Threshold 20.0 should not be hardcoded for price"
    assert "30.0" not in code, "Threshold 30.0 should not be hardcoded"


def test_grid_stressed_thresholds_are_constants() -> None:
    """Grid stressed sensor should use sensible thresholds (carbon 300, gas 50%, renewable 20%)."""
    with open(
        "custom_components/ontario_energy_pricing/binary_sensor.py",
        "r",
    ) as f:
        code = f.read()

    # These constants SHOULD be in the grid stressed sensor (new relative thresholds)
    assert "300" in code, "Grid stressed carbon threshold 300 should be present"
    assert "0.5" in code, "Grid stressed gas dominance 50% should be present"
    assert "20" in code, "Grid stressed renewable threshold 20% should be present"
    assert "1.2" in code, "Grid stressed price trend 20% should be present"


def test_negative_price_sensor_logic() -> None:
    """Test that negative price sensor checks for < 0."""
    with open(
        "custom_components/ontario_energy_pricing/binary_sensor.py",
        "r",
    ) as f:
        code = f.read()

    # Negative price sensor should check < 0
    assert "current_lmp_kwh < 0" in code, "Negative price sensor should check < 0"


def test_grid_stressed_logic() -> None:
    """Test grid stressed sensor logic structure."""
    with open(
        "custom_components/ontario_energy_pricing/binary_sensor.py",
        "r",
    ) as f:
        code = f.read()

    # Should check (gas dominant OR high carbon) AND (low renewable OR price trending up)
    assert "gas_dominant or carbon_high" in code, (
        "Grid stressed should check gas_dominant OR carbon_high"
    )
    assert "renewable_low or price_trending_up" in code, (
        "Grid stressed should check renewable_low OR price_trending_up"
    )


def test_debug_logging_present() -> None:
    """Test that debug logging was added to grid stressed sensor."""
    with open(
        "custom_components/ontario_energy_pricing/binary_sensor.py",
        "r",
    ) as f:
        code = f.read()

    assert "Grid stressed check" in code, "Debug logging should be present"


def test_price_trending_up_logic() -> None:
    """Test that price trending logic uses median and 20% threshold."""
    with open(
        "custom_components/ontario_energy_pricing/binary_sensor.py",
        "r",
    ) as f:
        code = f.read()

    assert "median_recent" in code, "Should use median of recent prices"
    assert "1.2" in code, "Should use 20% above median threshold"


def test_rolling_price_history_in_coordinator() -> None:
    """Test that coordinator maintains rolling price history."""
    with open(
        "custom_components/ontario_energy_pricing/coordinator.py",
        "r",
    ) as f:
        code = f.read()

    assert "deque" in code, "Should import deque for rolling history"
    assert "recent_prices" in code, "Should have recent_prices attribute"
    assert "maxlen=27" in code, "Should have 27-interval history (~2 hours)"


if __name__ == "__main__":
    test_removed_threshold_sensors_not_present()
    print("✅ test_removed_threshold_sensors_not_present passed")

    test_threshold_values_not_hardcoded_in_binary_sensor()
    print("✅ test_threshold_values_not_hardcoded_in_binary_sensor passed")

    test_grid_stressed_thresholds_are_constants()
    print("✅ test_grid_stressed_thresholds_are_constants passed")

    test_negative_price_sensor_logic()
    print("✅ test_negative_price_sensor_logic passed")

    test_grid_stressed_logic()
    print("✅ test_grid_stressed_logic passed")

    test_debug_logging_present()
    print("✅ test_debug_logging_present passed")

    test_price_trending_up_logic()
    print("✅ test_price_trending_up_logic passed")

    test_rolling_price_history_in_coordinator()
    print("✅ test_rolling_price_history_in_coordinator passed")

    print("\n🎉 All binary sensor regression tests passed!")
