"""Data models for the Ontario Energy Pricing integration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class GlobalAdjustment:
    """Global Adjustment rate from IESO."""

    rate: float  # $/kWh - converted from IESO XML FirstEstimateRate ($/MWh) by dividing by 1000
    trade_month: str  # YYYY-MM
    last_updated: datetime

    def __post_init__(self) -> None:
        """Validate the global adjustment data."""
        if self.rate < 0:
            raise ValueError(f"Rate cannot be negative: {self.rate}")
        if self.last_updated.tzinfo is None:
            raise ValueError("last_updated must be timezone-aware")
        # Validate trade_month format (YYYY-MM)
        try:
            year, month = self.trade_month.split("-")
            if len(year) != 4 or len(month) != 2:
                raise ValueError("Invalid format")
            int(year)
        except ValueError as err:
            raise ValueError(
                f"Invalid trade_month format: {self.trade_month}. "
                f"Expected YYYY-MM, e.g., 2026-04"
            ) from err


@dataclass(frozen=True, slots=True)
class AdminFeeConfig:
    """Administrative fee config."""

    rate: float  # ¢/kWh

    def __post_init__(self) -> None:
        """Validate the admin fee."""
        if self.rate < 0:
            raise ValueError(f"Admin fee cannot be negative: {self.rate}")


@dataclass(frozen=True, slots=True)
class FuelMixData:
    """Real-time generator output by fuel type."""

    timestamp: datetime
    nuclear_mw: float = 0.0
    hydro_mw: float = 0.0
    wind_mw: float = 0.0
    solar_mw: float = 0.0
    gas_mw: float = 0.0
    biofuel_mw: float = 0.0
    other_mw: float = 0.0

    @property
    def total_mw(self) -> float:
        """Total generation (MW)."""
        return (
            self.nuclear_mw
            + self.hydro_mw
            + self.wind_mw
            + self.solar_mw
            + self.gas_mw
            + self.biofuel_mw
            + self.other_mw
        )

    @property
    def renewable_mw(self) -> float:
        """Zero-carbon generation (MW)."""
        return (
            self.nuclear_mw
            + self.hydro_mw
            + self.wind_mw
            + self.solar_mw
            + self.biofuel_mw
        )

    @property
    def thermal_mw(self) -> float:
        """Thermal generation (MW)."""
        return self.gas_mw + self.other_mw

    @property
    def renewable_percentage(self) -> float:
        """Percentage from zero-carbon sources."""
        if self.total_mw == 0:
            return 0.0
        return (self.renewable_mw / self.total_mw) * 100

    @property
    def carbon_intensity_gco2_per_kwh(self) -> float:
        """Estimated grid carbon intensity (gCO2/kWh)."""
        emission_factors = {
            "nuclear": 12,
            "hydro": 24,
            "wind": 11,
            "solar": 41,
            "biofuel": 230,
            "gas": 400,
            "other": 500,
        }
        if self.total_mw == 0:
            return 0.0
        total_gco2 = (
            self.nuclear_mw * emission_factors["nuclear"]
            + self.hydro_mw * emission_factors["hydro"]
            + self.wind_mw * emission_factors["wind"]
            + self.solar_mw * emission_factors["solar"]
            + self.biofuel_mw * emission_factors["biofuel"]
            + self.gas_mw * emission_factors["gas"]
            + self.other_mw * emission_factors["other"]
        )
        return total_gco2 / self.total_mw
