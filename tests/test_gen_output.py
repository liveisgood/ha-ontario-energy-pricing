"""Tests for IESO generator-output current-hour selection and staleness guard.

The GenOutputbyFuelHourly feed labels delivery hour H as covering the clock
hour interval [H-1, H). A local hour h is therefore served by delivery hour
h+1, and a snapshot whose <Day> is not the local today must be rejected so a
stale feed cannot masquerade as the current hour.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from custom_components.ontario_energy_pricing.ieso_gen_output import (
    FuelOutput,
    HourlyFuelOutput,
    IESOGenOutputData,
)

TORONTO = ZoneInfo("America/Toronto")


def _full_day_data(date: datetime) -> IESOGenOutputData:
    """Generator-output snapshot dated *date* with every delivery hour filled."""
    data = IESOGenOutputData(date=date)
    for hour in range(1, 25):
        data.hours[hour] = HourlyFuelOutput(
            hour=hour,
            fuels={"GAS": FuelOutput(fuel_type="GAS", mw=float(hour * 100), quality=0)},
        )
    return data


class TestCurrentHourOutput:
    """TZ-aware delivery-hour mapping and stale-date rejection."""

    def test_local_hour_maps_to_ieso_hour_plus_one(self) -> None:
        """Local hour 13 is served by IESO delivery hour 14 ([13, 14))."""
        now = datetime(2026, 4, 12, 13, 30, tzinfo=TORONTO)
        output = _full_day_data(now).current_hour_output(now)
        assert output is not None
        assert output.hour == 14
        assert output.get_fuel("GAS") is not None
        assert output.get_fuel("GAS").mw == 1400.0

    def test_midnight_maps_to_ieso_hour_one(self) -> None:
        """Local hour 0 is served by IESO delivery hour 1 ([00, 01))."""
        now = datetime(2026, 4, 12, 0, 5, tzinfo=TORONTO)
        output = _full_day_data(now).current_hour_output(now)
        assert output is not None
        assert output.hour == 1

    def test_last_local_hour_maps_to_ieso_hour_24(self) -> None:
        """Local hour 23 is served by IESO delivery hour 24 ([23, 24))."""
        now = datetime(2026, 4, 12, 23, 59, tzinfo=TORONTO)
        output = _full_day_data(now).current_hour_output(now)
        assert output is not None
        assert output.hour == 24

    def test_stale_delivery_date_is_rejected(self) -> None:
        """A snapshot dated yesterday returns None instead of fake current data."""
        now = datetime(2026, 4, 12, 9, 0, tzinfo=TORONTO)
        stale = _full_day_data(datetime(2026, 4, 11, 0, 0, tzinfo=TORONTO))
        assert stale.current_hour_output(now) is None

    def test_future_delivery_date_is_rejected(self) -> None:
        """Tomorrow's snapshot is not yet authoritative for the current hour."""
        now = datetime(2026, 4, 12, 9, 0, tzinfo=TORONTO)
        future = _full_day_data(datetime(2026, 4, 13, 0, 0, tzinfo=TORONTO))
        assert future.current_hour_output(now) is None

    def test_naive_snapshot_date_matches_local_today(self) -> None:
        """Feed dates parsed naive (wall clock) still match the local date."""
        now = datetime(2026, 4, 12, 9, 0, tzinfo=TORONTO)
        data = _full_day_data(datetime(2026, 4, 12, 0, 0))  # naive fromisoformat
        output = data.current_hour_output(now)
        assert output is not None
        assert output.hour == 10

    def test_missing_hour_returns_none(self) -> None:
        """A same-day snapshot without the requested hour degrades to None."""
        now = datetime(2026, 4, 12, 13, 30, tzinfo=TORONTO)
        partial = IESOGenOutputData(date=now)
        partial.hours[10] = HourlyFuelOutput(hour=10)
        assert partial.current_hour_output(now) is None

    def test_current_hour_output_requires_reference_time(self) -> None:
        """The method no longer reads the naive wall clock implicitly."""
        with pytest.raises(TypeError):
            IESOGenOutputData(date=datetime(2026, 4, 12)).current_hour_output()


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-q"]))
