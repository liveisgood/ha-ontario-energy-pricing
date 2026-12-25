"""Unit tests for models.py - FuelMixData."""

import logging
from datetime import datetime

logging.basicConfig(level=logging.WARNING)

# Load models module
with open("custom_components/ontario_energy_pricing/models.py", "r") as f:
    code = f.read()

namespace = {"logging": logging}
exec(code, namespace)  # noqa: S102 - load module source without package imports

FuelMixData = namespace["FuelMixData"]


def test_fuel_mix_totals():
    """Test fuel mix total calculations."""
    mix = FuelMixData(
        timestamp=datetime.now(),
        nuclear_mw=9000.0,
        hydro_mw=3000.0,
        wind_mw=2000.0,
        solar_mw=500.0,
        gas_mw=4000.0,
        biofuel_mw=100.0,
        other_mw=50.0,
    )

    assert mix.total_mw == 18650.0
    assert mix.renewable_mw == 14600.0  # nuclear + hydro + wind + solar + biofuel
    assert mix.thermal_mw == 4050.0  # gas + other
    assert abs(mix.renewable_percentage - (14600 / 18650 * 100)) < 0.01


def test_fuel_mix_carbon_intensity():
    """Test carbon intensity calculation."""
    # Pure nuclear - very low carbon
    nuclear_only = FuelMixData(
        timestamp=datetime.now(),
        nuclear_mw=10000.0,
    )
    assert nuclear_only.carbon_intensity_gco2_per_kwh == 12.0

    # Pure gas - high carbon
    gas_only = FuelMixData(
        timestamp=datetime.now(),
        gas_mw=5000.0,
    )
    assert gas_only.carbon_intensity_gco2_per_kwh == 400.0

    # Mixed - weighted average
    mixed = FuelMixData(
        timestamp=datetime.now(),
        nuclear_mw=5000.0,  # 12 gCO2
        gas_mw=5000.0,  # 400 gCO2
    )
    # (5000*12 + 5000*400) / 10000 = 206 gCO2/kWh
    assert abs(mixed.carbon_intensity_gco2_per_kwh - 206.0) < 0.01


def test_fuel_mix_zero_generation():
    """Test edge case with zero generation."""
    empty = FuelMixData(timestamp=datetime.now())
    assert empty.total_mw == 0.0
    assert empty.renewable_mw == 0.0
    assert empty.thermal_mw == 0.0
    assert empty.renewable_percentage == 0.0
    assert empty.carbon_intensity_gco2_per_kwh == 0.0


if __name__ == "__main__":
    test_fuel_mix_totals()
    print("✅ test_fuel_mix_totals passed")

    test_fuel_mix_carbon_intensity()
    print("✅ test_fuel_mix_carbon_intensity passed")

    test_fuel_mix_zero_generation()
    print("✅ test_fuel_mix_zero_generation passed")

    print("\n🎉 All model tests passed!")
