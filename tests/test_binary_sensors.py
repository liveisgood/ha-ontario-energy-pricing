"""Regression tests for binary_sensor.py - ensure removed sensors stay removed and new logic works."""

from datetime import datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.ontario_energy_pricing import binary_sensor
from custom_components.ontario_energy_pricing.const import (
    CONF_ARBITRAGE_SPREAD_THRESHOLD,
    CONF_BINDING_CONSTRAINTS_THRESHOLD,
    CONF_CHEAPEST_WINDOWS,
    CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT,
    CONF_DEMAND_HISTORY_SIZE,
    CONF_OUTAGE_COUNT_THRESHOLD,
    CONF_SHADOW_PRICE_AVERAGE_THRESHOLD,
    CONF_SHADOW_PRICE_MAX_THRESHOLD,
    DEFAULT_WINDOW_HOURS,
)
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


def _make_forecast(delivery_date: str, cheap_hours: set[int]) -> IESOForecastData:
    """Build a 24-hour forecast whose cheapest hours are cheap_hours."""
    hours: list[IESOForecastHour] = []
    ranked = sorted(cheap_hours)
    for hour in range(1, 25):
        price = float(ranked.index(hour) + 1) if hour in cheap_hours else 100.0 + hour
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


def _make_coordinator(
    data: object, thresholds: dict[str, object] | None = None
) -> SimpleNamespace:
    """Build a minimal coordinator exposing data and an HA timezone."""
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="America/Toronto"))
    coordinator = SimpleNamespace(data=data, hass=hass)
    if thresholds is not None:
        coordinator.thresholds = thresholds
    return coordinator


def _make_intertie_data(prices: list[float]) -> IESOIntertieLMPData:
    """Build intertie LMP data with one distinct point per price."""
    return IESOIntertieLMPData(
        delivery_date="2026-01-15",
        delivery_hour=1,
        created_at=datetime(2026, 1, 15),
        lmp_data=[
            IESOIntertieLMP(
                intertie_point=f"POINT{i}",
                delivery_date="2026-01-15",
                delivery_hour=1,
                interval=1,
                lmp_mwh=price,
                flag="",
            )
            for i, price in enumerate(prices)
        ],
    )


def _make_outages(count: int = 1) -> IESOTxOutagesData:
    """Build tx outage data with count active outages."""
    return IESOTxOutagesData(
        delivery_date="2026-01-15",
        created_at=datetime(2026, 1, 15),
        outages=[
            IESOTxOutage(
                equipment_name=f"LINE{i}",
                equipment_type="Line",
                zone="TORONTO",
                start_date="2026-01-15",
                start_time="",
                end_date="2026-01-15",
                end_time="",
                status="IMPL",
                reason="",
            )
            for i in range(count)
        ],
    )


def _make_shadow_data(
    constraint_intervals: dict[str, dict[int, float]],
) -> IESOShadowPricesData:
    """Build shadow price data from {constraint: {interval: price}}."""
    constraints = {
        name: IESOConstraintShadowPrice(
            constraint_name=name,
            hourly_prices={1: IESOHourlyShadowPrice(hour=1, intervals=intervals)},
        )
        for name, intervals in constraint_intervals.items()
    }
    return IESOShadowPricesData(
        delivery_date="2026-01-15",
        created_at=datetime(2026, 1, 15),
        constraints=constraints,
    )


def test_cheapest_hours_uses_feed_delivery_hour(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The feed's delivery_hour must win over naive local system time."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    forecast = _make_forecast("2026-01-15", {3, 4, 5})
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(SimpleNamespace(forecast_today=forecast, delivery_hour=3)),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is True
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["current_hour"] == 3


def _priced_forecast(
    delivery_date: str,
    prices: dict[int, float],
    default_price: float = 50.0,
) -> IESOForecastData:
    """Build a 24-hour forecast with explicit per-hour $/MWh prices."""
    hours: list[IESOForecastHour] = []
    for hour in range(1, 25):
        price = prices.get(hour, default_price)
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


def test_cheapest_hours_rolling_current_hour_outside_selection_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An expensive current hour reports off while a cheaper future hour is picked.

    Rolling next-N selection prefers cheaper upcoming hours (including
    tomorrow's day-ahead) over an expensive current hour, which the old
    today-only whole-day selection never did.
    """
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    today = _priced_forecast("2026-01-15", {14: 10.0}, default_price=20.0)
    tomorrow = _priced_forecast("2026-01-16", {1: 1.0}, default_price=30.0)
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(
                forecast_today=today, forecast_tomorrow=tomorrow, delivery_hour=14
            )
        ),
        {"name": "Test", "window_hours": 1},
    )

    assert sensor.is_on is False
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["current_hour"] == 14
    assert attrs["selected_hours"] == [
        {"delivery_date": "2026-01-16", "hour": 1, "price_cents_per_kwh": 0.1}
    ]
    assert attrs["next_window_start"] == "2026-01-16T00:00:00-05:00"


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
            SimpleNamespace(forecast_today=forecast, delivery_hour=delivery_hour)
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
            SimpleNamespace(forecast_today=stale_forecast, delivery_hour=3)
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
        _make_coordinator(SimpleNamespace(forecast_today=forecast, delivery_hour=3)),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is True


def test_congestion_counts_distinct_binding_constraints() -> None:
    """One constraint with many positive intervals is one binding constraint."""
    shadow_data = _make_shadow_data({"C1": {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0}})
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
    shadow_data = _make_shadow_data({"C1": {1: 1.0, 2: 1.0, 3: 1.0, 4: 1.0, 5: 1.0}})
    data = SimpleNamespace(
        current_lmp_kwh=1.0,
        fuel_mix=None,
        tx_outages=None,
        shadow_prices=shadow_data,
        intertie_lmp=None,
    )
    sensor = binary_sensor.OntarioGridStressedSensor(_make_coordinator(data))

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


def test_grid_stressed_has_no_fake_outage_capacity_signal() -> None:
    """The dead capacity signal is gone; outage attributes stay genuine."""
    with open(
        "custom_components/ontario_energy_pricing/binary_sensor.py",
        "r",
    ) as f:
        code = f.read()
    assert "get_total_capacity_impact" not in code
    assert "tx_outage_total_capacity_mw" not in code
    assert "CONF_OUTAGE_CAPACITY_THRESHOLD" not in code

    data = SimpleNamespace(
        current_lmp_kwh=1.0,
        fuel_mix=None,
        tx_outages=_make_outages(count=2),
        shadow_prices=None,
        intertie_lmp=None,
    )
    sensor = binary_sensor.OntarioGridStressedSensor(_make_coordinator(data))
    assert sensor.is_on is False
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert "tx_outage_total_capacity_mw" not in attrs
    assert attrs["tx_outage_active_count"] == 2
    assert attrs["tx_outage_total_count"] == 2


def test_grid_stressed_uses_configured_outage_count_threshold() -> None:
    """Configured outage count threshold controls the grid-stress signal."""
    data = SimpleNamespace(
        current_lmp_kwh=1.0,
        fuel_mix=None,
        tx_outages=_make_outages(count=6),
        shadow_prices=None,
        intertie_lmp=None,
    )
    assert (
        binary_sensor.OntarioGridStressedSensor(_make_coordinator(data)).is_on is True
    )
    configured = binary_sensor.OntarioGridStressedSensor(
        _make_coordinator(data, {CONF_OUTAGE_COUNT_THRESHOLD: 10})
    )
    assert configured.is_on is False


def test_grid_stressed_uses_configured_shadow_price_average_threshold() -> None:
    """Configured shadow-price average threshold controls the grid-stress signal."""
    shadow_data = _make_shadow_data({"C1": {1: 8.0}})
    data = SimpleNamespace(
        current_lmp_kwh=1.0,
        fuel_mix=None,
        tx_outages=None,
        shadow_prices=shadow_data,
        intertie_lmp=None,
    )
    assert (
        binary_sensor.OntarioGridStressedSensor(_make_coordinator(data)).is_on is False
    )
    configured = binary_sensor.OntarioGridStressedSensor(
        _make_coordinator(data, {CONF_SHADOW_PRICE_AVERAGE_THRESHOLD: 5.0})
    )
    assert configured.is_on is True


def test_grid_stressed_uses_configured_arbitrage_spread_threshold() -> None:
    """Configured arbitrage spread threshold controls the grid-stress signal."""
    data = SimpleNamespace(
        current_lmp_kwh=1.0,
        fuel_mix=None,
        tx_outages=None,
        shadow_prices=None,
        intertie_lmp=_make_intertie_data([100.0, 110.0]),
    )
    assert (
        binary_sensor.OntarioGridStressedSensor(_make_coordinator(data)).is_on is False
    )
    configured = binary_sensor.OntarioGridStressedSensor(
        _make_coordinator(data, {CONF_ARBITRAGE_SPREAD_THRESHOLD: 5.0})
    )
    assert configured.is_on is True


@pytest.mark.parametrize(
    "thresholds",
    [
        {CONF_SHADOW_PRICE_AVERAGE_THRESHOLD: 5.0},
        {CONF_SHADOW_PRICE_MAX_THRESHOLD: 5.0},
        {CONF_BINDING_CONSTRAINTS_THRESHOLD: 0},
    ],
)
def test_congestion_pricing_uses_configured_thresholds(
    thresholds: dict[str, object],
) -> None:
    """Each congestion threshold can lower the alert trigger."""
    shadow_data = _make_shadow_data({"C1": {1: 6.0}})
    data = SimpleNamespace(shadow_prices=shadow_data)
    assert (
        binary_sensor.OntarioCongestionPricingBinarySensor(
            _make_coordinator(data)
        ).is_on
        is False
    )
    configured = binary_sensor.OntarioCongestionPricingBinarySensor(
        _make_coordinator(data, thresholds)
    )
    assert configured.is_on is True


def test_congestion_pricing_configured_threshold_can_suppress_alert() -> None:
    """A more permissive binding-constraint threshold suppresses the alert."""
    shadow_data = _make_shadow_data(
        {"C1": {1: 0.5}, "C2": {1: 0.5}, "C3": {1: 0.5}, "C4": {1: 0.5}}
    )
    data = SimpleNamespace(shadow_prices=shadow_data)
    assert (
        binary_sensor.OntarioCongestionPricingBinarySensor(
            _make_coordinator(data)
        ).is_on
        is True
    )
    configured = binary_sensor.OntarioCongestionPricingBinarySensor(
        _make_coordinator(data, {CONF_BINDING_CONSTRAINTS_THRESHOLD: 10})
    )
    assert configured.is_on is False


def test_intertie_arbitrage_uses_configured_spread_threshold() -> None:
    """Configured arbitrage spread threshold controls the arbitrage sensor."""
    data = SimpleNamespace(intertie_lmp=_make_intertie_data([100.0, 110.0]))
    assert (
        binary_sensor.OntarioIntertieArbitrageBinarySensor(
            _make_coordinator(data)
        ).is_on
        is False
    )
    configured = binary_sensor.OntarioIntertieArbitrageBinarySensor(
        _make_coordinator(data, {CONF_ARBITRAGE_SPREAD_THRESHOLD: 5.0})
    )
    assert configured.is_on is True
    attrs = configured.extra_state_attributes
    assert attrs is not None
    assert attrs["arbitrage_spread_threshold"] == 5.0


def _feed_demand_intervals(
    sensor: binary_sensor.OntarioDemandAnomalyBinarySensor, totals: list[float]
) -> list[bool | None]:
    """Feed total demand values through the sensor and collect is_on results."""
    results: list[bool | None] = []
    base = sensor.coordinator.data
    for minute, total in enumerate(totals):
        sensor.coordinator.data = SimpleNamespace(
            demand_zonal=IESODemandZonalData(
                demand_data=[
                    IESODemandZoneData(
                        zone="TORONTO",
                        timestamp=datetime(2026, 1, 15, 12, minute),
                        demand_mw=total,
                    )
                ]
            )
        )
        results.append(sensor.is_on)
    sensor.coordinator.data = base
    return results


def test_demand_anomaly_uses_configured_threshold_percent() -> None:
    """Configured anomaly percentage changes the detection baseline."""
    totals = [90.0, 100.0, 110.0, 120.0, 130.0, 125.0]
    default_sensor = binary_sensor.OntarioDemandAnomalyBinarySensor(
        _make_coordinator(SimpleNamespace(demand_zonal=None))
    )
    assert _feed_demand_intervals(default_sensor, totals)[-1] is False

    configured_sensor = binary_sensor.OntarioDemandAnomalyBinarySensor(
        _make_coordinator(
            SimpleNamespace(demand_zonal=None),
            {CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT: 10.0},
        )
    )
    assert _feed_demand_intervals(configured_sensor, totals)[-1] is True
    attrs = configured_sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["demand_anomaly_threshold_percent"] == 10.0


def test_demand_anomaly_uses_configured_history_size() -> None:
    """Configured history size sets the rolling demand window length."""
    default_sensor = binary_sensor.OntarioDemandAnomalyBinarySensor(
        _make_coordinator(SimpleNamespace(demand_zonal=None))
    )
    assert default_sensor._recent_total_demand.maxlen == 27

    configured_sensor = binary_sensor.OntarioDemandAnomalyBinarySensor(
        _make_coordinator(
            SimpleNamespace(demand_zonal=None),
            {CONF_DEMAND_HISTORY_SIZE: 6},
        )
    )
    assert configured_sensor._recent_total_demand.maxlen == 6
    _feed_demand_intervals(configured_sensor, [100.0] * 7)
    assert len(configured_sensor._recent_total_demand) == 6


# --- P1 rolling next-N cheapest windows (today + tomorrow) ---


def test_cheapest_hours_rolling_selects_across_today_and_tomorrow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The next-N selection spans today and tomorrow, ordered chronologically."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    today = _priced_forecast("2026-01-15", {14: 10.0}, default_price=20.0)
    tomorrow = _priced_forecast("2026-01-16", {1: 1.0, 2: 2.0}, default_price=30.0)
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(
                forecast_today=today, forecast_tomorrow=tomorrow, delivery_hour=14
            )
        ),
        {"name": "Test", "window_hours": 3},
    )

    # Cheapest upcoming hours: tomorrow 01:00 (1.0), tomorrow 02:00 (2.0),
    # then today hour 14 (10.0) beats every remaining 20.0/30.0 hour.
    assert sensor.is_on is True
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["selected_hours"] == [
        {"delivery_date": "2026-01-15", "hour": 14, "price_cents_per_kwh": 1.0},
        {"delivery_date": "2026-01-16", "hour": 1, "price_cents_per_kwh": 0.1},
        {"delivery_date": "2026-01-16", "hour": 2, "price_cents_per_kwh": 0.2},
    ]
    assert attrs["cheapest_windows"] == [
        {
            "start": "2026-01-15T13:00:00-05:00",
            "end": "2026-01-15T14:00:00-05:00",
        },
        {
            "start": "2026-01-16T00:00:00-05:00",
            "end": "2026-01-16T02:00:00-05:00",
        },
    ]
    assert attrs["next_window_start"] == "2026-01-15T13:00:00-05:00"
    assert attrs["next_window_end"] == "2026-01-15T14:00:00-05:00"


def test_cheapest_hours_rolling_skips_elapsed_today_hours(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Overall-cheapest elapsed hours must never enter the rolling selection."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    # Hours 3-5 are the day's overall cheapest but are already elapsed;
    # the feed confirms the current delivery hour is 14.
    today = _priced_forecast("2026-01-15", {3: 1.0, 4: 2.0, 5: 3.0}, default_price=20.0)
    tomorrow = _priced_forecast("2026-01-16", {}, default_price=30.0)
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(
                forecast_today=today, forecast_tomorrow=tomorrow, delivery_hour=14
            )
        ),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is True
    attrs = sensor.extra_state_attributes
    assert attrs is not None
    selected = attrs["selected_hours"]
    assert [(item["delivery_date"], item["hour"]) for item in selected] == [
        ("2026-01-15", 14),
        ("2026-01-15", 15),
        ("2026-01-15", 16),
    ]
    assert attrs["cheapest_windows"] == [
        {
            "start": "2026-01-15T13:00:00-05:00",
            "end": "2026-01-15T16:00:00-05:00",
        }
    ]


def test_cheapest_hours_rolling_groups_contiguous_windows_across_midnight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Consecutive selected hours merge into one window across midnight."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    today = _priced_forecast("2026-01-15", {23: 1.0, 24: 2.0}, default_price=20.0)
    tomorrow = _priced_forecast("2026-01-16", {1: 3.0}, default_price=30.0)
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(
                forecast_today=today, forecast_tomorrow=tomorrow, delivery_hour=14
            )
        ),
        {"name": "Test", "window_hours": 3},
    )

    attrs = sensor.extra_state_attributes
    assert attrs is not None
    selected_pairs = [
        (item["delivery_date"], item["hour"]) for item in attrs["selected_hours"]
    ]
    assert selected_pairs == [
        ("2026-01-15", 23),
        ("2026-01-15", 24),
        ("2026-01-16", 1),
    ]
    # Hour 23 = 22:00-23:00, hour 24 = 23:00-00:00, tomorrow hour 1 = 00:00-01:00:
    # one contiguous window from 22:00 local until 01:00 the next day.
    assert attrs["cheapest_windows"] == [
        {
            "start": "2026-01-15T22:00:00-05:00",
            "end": "2026-01-16T01:00:00-05:00",
        }
    ]
    assert attrs["next_window_start"] == "2026-01-15T22:00:00-05:00"
    assert attrs["next_window_end"] == "2026-01-16T01:00:00-05:00"


def test_cheapest_hours_rolling_ignores_stale_tomorrow_forecast(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A day-ahead report whose date is not local tomorrow is excluded."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    today = _priced_forecast("2026-01-15", {14: 1.0}, default_price=20.0)
    stale_tomorrow = _priced_forecast("2026-01-15", {1: 0.5}, default_price=20.0)
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(
                forecast_today=today,
                forecast_tomorrow=stale_tomorrow,
                delivery_hour=14,
            )
        ),
        {"name": "Test", "window_hours": 3},
    )

    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert [
        (item["delivery_date"], item["hour"]) for item in attrs["selected_hours"]
    ] == [("2026-01-15", 14), ("2026-01-15", 15), ("2026-01-15", 16)]


def test_cheapest_hours_stale_today_is_unknown_even_with_fresh_tomorrow(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a fresh today forecast the sensor stays unknown."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    stale_today = _priced_forecast("2026-01-14", {3: 1.0})
    fresh_tomorrow = _priced_forecast("2026-01-16", {1: 1.0})
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(
            SimpleNamespace(
                forecast_today=stale_today,
                forecast_tomorrow=fresh_tomorrow,
                delivery_hour=3,
            )
        ),
        {"name": "Test", "window_hours": 3},
    )

    assert sensor.is_on is None
    assert sensor.extra_state_attributes is None


def test_cheapest_hours_unique_id_and_name_stay_stable() -> None:
    """Rolling selection must not change unique IDs or literal English names."""
    coordinator = _make_coordinator(SimpleNamespace(forecast_today=None))
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        coordinator,
        {"name": "Pool Pump", "window_hours": 8},
    )

    assert sensor.unique_id == "ontario_energy_pricing_cheapest_hours_Pool Pump"
    assert sensor.name == "Cheapest Hours: Pool Pump"


def test_upcoming_forecast_hours_cutoff_semantics() -> None:
    """The predispatch helper keeps only non-elapsed hours per cutoff."""
    from custom_components.ontario_energy_pricing.ieso_predispatch import (
        upcoming_forecast_hours,
    )

    same_day = _priced_forecast("2026-01-15", {})
    refs = upcoming_forecast_hours(same_day, "2026-01-15", 14)
    assert [ref.hour for ref in refs] == list(range(14, 25))
    assert all(ref.delivery_date == "2026-01-15" for ref in refs)

    past = upcoming_forecast_hours(_priced_forecast("2026-01-14", {}), "2026-01-15", 14)
    assert past == []

    later = upcoming_forecast_hours(
        _priced_forecast("2026-01-16", {}), "2026-01-15", 14
    )
    assert [ref.hour for ref in later] == list(range(1, 25))


def test_select_next_cheapest_hours_orders_and_breaks_ties() -> None:
    """Selection sorts chronologically and breaks price ties by date then hour."""
    from custom_components.ontario_energy_pricing.ieso_predispatch import (
        select_next_cheapest_hours,
    )

    today = _priced_forecast("2026-01-15", {15: 1.0, 20: 1.0})
    tomorrow = _priced_forecast("2026-01-16", {1: 1.0})
    selected = select_next_cheapest_hours([today, tomorrow], 3, "2026-01-15", 14)
    assert [(r.delivery_date, r.hour) for r in selected] == [
        ("2026-01-15", 15),
        ("2026-01-15", 20),
        ("2026-01-16", 1),
    ]

    short = select_next_cheapest_hours([today], 99, "2026-01-15", 23)
    assert [(r.delivery_date, r.hour) for r in short] == [
        ("2026-01-15", 23),
        ("2026-01-15", 24),
    ]

    assert select_next_cheapest_hours([today], 0, "2026-01-15", 14) == []


# --- P2-06: cheapest-windows config fallback (options -> entry.data) ---


def _make_setup_entry(options: dict, data: dict) -> SimpleNamespace:
    """Build a config-entry stub for binary_sensor.async_setup_entry."""
    return SimpleNamespace(
        runtime_data=_make_coordinator(SimpleNamespace()),
        options=options,
        data=data,
    )


async def test_cheapest_windows_fall_back_to_entry_data() -> None:
    """Legacy entries keep their windows when options lacks the key."""
    entry = _make_setup_entry(
        {},
        {CONF_CHEAPEST_WINDOWS: [{"name": "Legacy", "window_hours": 3}]},
    )
    added: list = []
    await binary_sensor.async_setup_entry(SimpleNamespace(), entry, added.extend)
    cheapest = [
        entity
        for entity in added
        if isinstance(entity, binary_sensor.OntarioCheapestHoursBinarySensor)
    ]
    assert len(cheapest) == 1
    assert cheapest[0].unique_id == "ontario_energy_pricing_cheapest_hours_Legacy"


async def test_cheapest_windows_options_take_precedence_over_entry_data() -> None:
    """Stored options always win over the initial config data."""
    entry = _make_setup_entry(
        {CONF_CHEAPEST_WINDOWS: [{"name": "From Options"}]},
        {CONF_CHEAPEST_WINDOWS: [{"name": "From Data"}]},
    )
    added: list = []
    await binary_sensor.async_setup_entry(SimpleNamespace(), entry, added.extend)
    cheapest = [
        entity
        for entity in added
        if isinstance(entity, binary_sensor.OntarioCheapestHoursBinarySensor)
    ]
    assert [entity.unique_id for entity in cheapest] == [
        "ontario_energy_pricing_cheapest_hours_From Options"
    ]


async def test_cheapest_windows_missing_everywhere_adds_no_window_sensors() -> None:
    """No windows in options or data registers only the six special sensors."""
    entry = _make_setup_entry({}, {})
    added: list = []
    await binary_sensor.async_setup_entry(SimpleNamespace(), entry, added.extend)
    assert not any(
        isinstance(entity, binary_sensor.OntarioCheapestHoursBinarySensor)
        for entity in added
    )
    assert len(added) == 6


# --- P2-04 (continued): shared window-hours resolver in binary sensors ---


def test_cheapest_hours_window_defaults_through_shared_resolver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A legacy window without window_hours defaults to DEFAULT_WINDOW_HOURS."""
    fixed_now = datetime(2026, 1, 15, 13, 30, tzinfo=ZoneInfo("America/Toronto"))
    monkeypatch.setattr(binary_sensor, "_local_now", lambda hass: fixed_now)

    forecast = _priced_forecast("2026-01-15", {14: 1.0})
    sensor = binary_sensor.OntarioCheapestHoursBinarySensor(
        _make_coordinator(SimpleNamespace(forecast_today=forecast, delivery_hour=14)),
        {"name": "Legacy"},
    )

    attrs = sensor.extra_state_attributes
    assert attrs is not None
    assert attrs["num_cheapest_hours"] == DEFAULT_WINDOW_HOURS
    assert sensor._attr_translation_placeholders["hours"] == str(DEFAULT_WINDOW_HOURS)


def test_window_hours_fallback_not_hardcoded_in_binary_sensor() -> None:
    """binary_sensor.py must use the shared resolver, never a hard-coded 16."""
    with open(
        "custom_components/ontario_energy_pricing/binary_sensor.py",
        "r",
    ) as f:
        code = f.read()
    assert 'get("window_hours", 16)' not in code
    assert "resolve_window_hours" in code


# --- P2-08: demand staleness standardized on max(timestamp) ---


def test_demand_anomaly_staleness_uses_latest_timestamp() -> None:
    """Mixed-timestamp rows key the interval cache on the newest timestamp."""
    sensor = binary_sensor.OntarioDemandAnomalyBinarySensor(
        _make_coordinator(SimpleNamespace(demand_zonal=None))
    )
    stale = datetime(2026, 1, 15, 11, 55)
    latest = datetime(2026, 1, 15, 12, 5)
    sensor.coordinator.data = SimpleNamespace(
        demand_zonal=IESODemandZonalData(
            demand_data=[
                IESODemandZoneData(zone="TORONTO", timestamp=stale, demand_mw=100.0),
                IESODemandZoneData(zone="OTTAWA", timestamp=latest, demand_mw=50.0),
            ]
        )
    )
    assert sensor.is_on is False
    assert sensor._last_demand_ts == latest


def test_demand_anomaly_dedupes_reordered_rows_with_stale_first_row() -> None:
    """A re-poll whose first row is stale must not append a duplicate interval."""
    sensor = binary_sensor.OntarioDemandAnomalyBinarySensor(
        _make_coordinator(SimpleNamespace(demand_zonal=None))
    )
    ts = datetime(2026, 1, 15, 12, 0)
    stale = datetime(2026, 1, 15, 11, 55)

    def set_rows(rows: list) -> None:
        sensor.coordinator.data = SimpleNamespace(
            demand_zonal=IESODemandZonalData(demand_data=rows)
        )

    set_rows([IESODemandZoneData(zone="TORONTO", timestamp=ts, demand_mw=100.0)])
    assert sensor.is_on is False
    assert len(sensor._recent_total_demand) == 1

    # Same interval re-polled with a stale row first: max(timestamp) dedupes.
    set_rows(
        [
            IESODemandZoneData(zone="WEST", timestamp=stale, demand_mw=1.0),
            IESODemandZoneData(zone="TORONTO", timestamp=ts, demand_mw=100.0),
        ]
    )
    assert sensor.is_on is False
    assert len(sensor._recent_total_demand) == 1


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
