"""Tests for the unified data update coordinator.

Tests the REAL coordinator API: ``OntarioEnergyPricingCoordinator(hass,
entry, admin_fee, location=None)`` and ``_async_update_data``. The coordinator
fetches LMP + GA (required) and predispatch forecasts + 6 supplementary feeds
(best-effort); supplementary failures must degrade to last known data or
``None`` rather than fail the update.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from zoneinfo import ZoneInfo

import pytest
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.ontario_energy_pricing.const import UPDATE_INTERVAL_LMP
from custom_components.ontario_energy_pricing.coordinator import (
    OntarioEnergyPricingCoordinator,
    OntarioEnergyPricingData,
)
from custom_components.ontario_energy_pricing.exceptions import (
    IESOLMPError,
    IESOPredispatchError,
    IESOXMLParseError,
)
from custom_components.ontario_energy_pricing.ieso_gen_output_capability import (
    GenOutputCapabilityData,
    HourlyFuelTotals,
)
from custom_components.ontario_energy_pricing.ieso_tx_limits import IESOTxLimitsData
from custom_components.ontario_energy_pricing.ieso_tx_outages import IESOTxOutagesData
from custom_components.ontario_energy_pricing.models import FuelMixData


def _mock_entry() -> MagicMock:
    """A minimal mock ConfigEntry (required by the coordinator constructor)."""
    entry = MagicMock()
    entry.entry_id = "test_entry"
    entry.title = "Test Ontario Energy Pricing"
    return entry


def _mock_lmp(data: OntarioEnergyPricingData) -> MagicMock:
    """A mock IESOLMPClient returning canned LMP data."""
    interval = MagicMock(
        interval=1,
        lmp_kwh=data.current_lmp_kwh,
        lmp_mwh=data.current_lmp_mwh,
        flag="DSO-RD",
    )
    mock_lmp_data = MagicMock(
        current_lmp_kwh=data.current_lmp_kwh,
        hour_average_kwh=data.hour_average_lmp_kwh,
        delivery_hour=data.delivery_hour,
        delivery_date=data.delivery_date,
        intervals=[interval],
        latest_interval=interval,
    )
    client = MagicMock()
    client.async_get_current_lmp = AsyncMock(return_value=mock_lmp_data)
    return client


def _mock_ga(rate: float, trade_month: str) -> MagicMock:
    """A mock IESOGlobalAdjustmentClient returning a canned GA rate ($/kWh)."""
    mock_ga = MagicMock(rate=rate, trade_month=trade_month)
    client = MagicMock()
    client.async_get_current_rate = AsyncMock(return_value=mock_ga)
    return client


def _make_coordinator(
    mock_hass: MagicMock,
    lmp_client: MagicMock,
    ga_client: MagicMock,
    predisp_client: MagicMock | None = None,
    *,
    admin_fee: float = 1.45,
    location: str | None = None,
) -> OntarioEnergyPricingCoordinator:
    """Build a coordinator with pre-wired clients (skips _async_setup)."""
    coordinator = OntarioEnergyPricingCoordinator(
        mock_hass, _mock_entry(), admin_fee, location
    )
    coordinator._lmp_client = lmp_client
    coordinator._ga_client = ga_client
    coordinator._predisp_client = predisp_client or MagicMock(
        async_get_predispatch=AsyncMock(return_value=None),
        async_get_day_ahead=AsyncMock(return_value=None),
    )
    # Supplementary clients: default to returning None so attributes degrade.
    for attr in (
        "_gen_output_client",
        "_tx_outages_client",
        "_tx_limits_client",
        "_shadow_prices_client",
        "_intertie_lmp_client",
        "_demand_zonal_client",
    ):
        setattr(coordinator, attr, MagicMock(fetch=AsyncMock(return_value=None)))
    return coordinator


@pytest.mark.asyncio
async def test_coordinator_update_success(mock_hass, sample_coordinator_data) -> None:
    """Coordinator fetches LMP + GA and returns unified data."""
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    result = await coord._async_update_data()

    assert isinstance(result, OntarioEnergyPricingData)
    assert result.current_lmp_kwh == sample_coordinator_data.current_lmp_kwh
    assert result.global_adjustment == sample_coordinator_data.global_adjustment
    assert result.admin_fee == 1.45
    # Supplementary feeds degrade to None when their client returns None.
    assert result.fuel_mix is None
    assert result.tx_outages is None
    assert result.tx_limits is None


@pytest.mark.asyncio
async def test_coordinator_lmp_failure(mock_hass) -> None:
    """Coordinator raises UpdateFailed on LMP error."""
    lmp = MagicMock()
    lmp.async_get_current_lmp = AsyncMock(side_effect=IESOLMPError("Failed LMP"))
    coord = _make_coordinator(mock_hass, lmp, _mock_ga(0.06, "2026-04"))

    with pytest.raises(UpdateFailed) as exc_info:
        await coord._async_update_data()
    assert "LMP" in str(exc_info.value)


@pytest.mark.asyncio
async def test_coordinator_ga_failure(mock_hass) -> None:
    """Coordinator raises UpdateFailed on GA error."""
    ga = MagicMock()
    ga.async_get_current_rate = AsyncMock(side_effect=IESOXMLParseError("Invalid GA"))
    coord = _make_coordinator(mock_hass, _mock_lmp(_basic_data()), ga)

    with pytest.raises(UpdateFailed) as exc_info:
        await coord._async_update_data()
    assert "GA" in str(exc_info.value) or "IESO" in str(exc_info.value)


def test_coordinator_update_interval(mock_hass) -> None:
    """Coordinator has the configured LMP update interval."""
    coord = OntarioEnergyPricingCoordinator(mock_hass, _mock_entry(), admin_fee=1.45)
    assert coord.update_interval is not None
    assert coord.update_interval.total_seconds() == UPDATE_INTERVAL_LMP


@pytest.mark.asyncio
async def test_coordinator_calculated_rates(mock_hass) -> None:
    """Coordinator calculates total_rate = LMP + GA + admin_fee (¢/kWh)."""
    data = _basic_data(current_lmp_kwh=5.0, hour_average=5.5, current_lmp_mwh=50.0)
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(data),
        _mock_ga(rate=0.06, trade_month="2026-04"),  # 0.06 $/kWh
        admin_fee=1.45,
    )
    result = await coord._async_update_data()

    assert result.current_lmp_kwh == 5.0
    assert result.global_adjustment == 6.0  # 0.06 * 100 ¢/kWh
    assert result.admin_fee == 1.45
    assert result.total_rate == 12.45  # 5.0 + 6.0 + 1.45


@pytest.mark.asyncio
async def test_coordinator_location_propagated(mock_hass) -> None:
    """Location is stored on the coordinator for the LMP client."""
    coord = OntarioEnergyPricingCoordinator(
        mock_hass, _mock_entry(), admin_fee=1.45, location="Ottawa"
    )
    assert coord._location == "Ottawa"


@pytest.mark.asyncio
async def test_coordinator_rolling_price_history(
    mock_hass, sample_coordinator_data
) -> None:
    """Coordinator owns a rolling price history populated on each update."""
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    # deque is initialized in __init__ and is populated during updates.
    assert hasattr(coord, "recent_prices")
    before = len(coord.recent_prices)
    await coord._async_update_data()
    assert len(coord.recent_prices) == before + 1
    assert coord.recent_prices[-1] == sample_coordinator_data.current_lmp_kwh


@pytest.mark.asyncio
async def test_coordinator_keeps_previous_tx_limits_on_failure(
    mock_hass, sample_coordinator_data
) -> None:
    """A failed transmission-limits feed keeps the last good snapshot."""
    previous = replace(sample_coordinator_data, tx_limits=IESOTxLimitsData())
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    coord.data = previous
    coord._tx_limits_client = MagicMock(
        fetch=AsyncMock(side_effect=ConnectionResetError("connection reset by peer"))
    )

    result = await coord._async_update_data()

    assert result.tx_limits is previous.tx_limits


@pytest.mark.asyncio
async def test_coordinator_clears_tx_limits_when_feed_succeeds_empty(
    mock_hass, sample_coordinator_data
) -> None:
    """A successful empty feed clears stale limits instead of preserving them."""
    previous = replace(sample_coordinator_data, tx_limits=IESOTxLimitsData())
    empty = IESOTxLimitsData()
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    coord.data = previous
    coord._tx_limits_client = MagicMock(fetch=AsyncMock(return_value=empty))

    result = await coord._async_update_data()

    assert result.tx_limits is empty


@pytest.mark.asyncio
async def test_coordinator_keeps_previous_forecast_on_failure(
    mock_hass, sample_coordinator_data
) -> None:
    """A failed forecast fetch keeps the last known forecast."""
    previous_forecast = MagicMock()
    predispatch = MagicMock(
        async_get_predispatch=AsyncMock(
            side_effect=IESOPredispatchError("forecast down")
        ),
        async_get_day_ahead=AsyncMock(return_value=None),
    )
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
        predispatch,
    )
    coord.data = replace(sample_coordinator_data, forecast_today=previous_forecast)

    result = await coord._async_update_data()

    assert result.forecast_today is previous_forecast


@pytest.mark.asyncio
async def test_coordinator_keeps_previous_fuel_mix_on_failure(
    mock_hass, sample_coordinator_data
) -> None:
    """A failed generator-output fetch keeps the last fuel mix."""
    previous_mix = MagicMock()
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    coord.data = replace(sample_coordinator_data, fuel_mix=previous_mix)
    coord._gen_output_client = MagicMock(
        fetch=AsyncMock(side_effect=ConnectionResetError("connection reset by peer"))
    )

    result = await coord._async_update_data()

    assert result.fuel_mix is previous_mix


@pytest.mark.asyncio
async def test_coordinator_required_failure_keeps_previous_data_for_three_refreshes(
    mock_hass, sample_coordinator_data
) -> None:
    """LMP failures keep prior data for three refreshes, then raise."""
    lmp = MagicMock()
    lmp.async_get_current_lmp = AsyncMock(
        side_effect=IESOLMPError("Failed to fetch IESO LMP: ConnectionResetError")
    )
    coord = _make_coordinator(mock_hass, lmp, _mock_ga(0.06, "2026-04"))
    coord.data = sample_coordinator_data

    for _ in range(3):
        assert await coord._async_update_data() is sample_coordinator_data

    with pytest.raises(UpdateFailed):
        await coord._async_update_data()


@pytest.mark.asyncio
async def test_coordinator_ga_failure_keeps_previous_data_within_grace(
    mock_hass, sample_coordinator_data
) -> None:
    """A required GA failure also retains the last good data."""
    ga = MagicMock()
    ga.async_get_current_rate = AsyncMock(side_effect=IESOXMLParseError("Invalid GA"))
    coord = _make_coordinator(mock_hass, _mock_lmp(sample_coordinator_data), ga)
    coord.data = sample_coordinator_data

    result = await coord._async_update_data()

    assert result is sample_coordinator_data
    assert len(coord.recent_prices) == 0


@pytest.mark.asyncio
async def test_coordinator_required_failure_counter_resets_after_success(
    mock_hass, sample_coordinator_data
) -> None:
    """A successful refresh resets the required-feed failure count."""
    lmp_failure = MagicMock()
    lmp_failure.async_get_current_lmp = AsyncMock(
        side_effect=IESOLMPError("Failed to fetch IESO LMP: ConnectionResetError")
    )
    coord = _make_coordinator(mock_hass, lmp_failure, _mock_ga(0.06, "2026-04"))
    coord.data = sample_coordinator_data
    assert await coord._async_update_data() is sample_coordinator_data

    coord._lmp_client = _mock_lmp(sample_coordinator_data)
    fresh = await coord._async_update_data()
    coord.data = fresh
    coord._lmp_client = lmp_failure
    # Let the fast pricing slot elapse so the failure path runs again.
    _expire_cadence(coord, "lmp")

    assert await coord._async_update_data() is fresh


def _basic_data(
    current_lmp_kwh: float = 5.0,
    hour_average: float = 5.5,
    current_lmp_mwh: float = 50.0,
) -> OntarioEnergyPricingData:
    """Minimal OntarioEnergyPricingData for tests."""
    return OntarioEnergyPricingData(
        current_lmp_kwh=current_lmp_kwh,
        hour_average_lmp_kwh=hour_average,
        current_lmp_mwh=current_lmp_mwh,
        delivery_hour=14,
        delivery_date="2026-04-12",
        global_adjustment=6.0,
        trade_month="2026-04",
        admin_fee=1.45,
    )


TORONTO = ZoneInfo("America/Toronto")


def _capability_snapshot(
    *,
    feed_date: date | None = None,
    fuels_by_hour: dict[int, dict[str, float]] | None = None,
) -> GenOutputCapabilityData:
    """GenOutputCapability snapshot for *feed_date* with the given hours.

    Defaults mirror the live feed shape: today's date with one completed
    hour carrying 1000 MW of gas generation.
    """
    if feed_date is None:
        feed_date = datetime.now(TORONTO).date()
    if fuels_by_hour is None:
        fuels_by_hour = {13: {"GAS": 1000.0}}
    data = GenOutputCapabilityData(date=feed_date)
    for hour, fuels in fuels_by_hour.items():
        data.hours[hour] = HourlyFuelTotals(hour=hour, fuels=dict(fuels))
    return data


def _tx_outages_snapshot() -> IESOTxOutagesData:
    """Minimal outage snapshot carrying a fixed delivery timestamp."""
    return IESOTxOutagesData(
        delivery_date="2026-04-12",
        created_at=datetime(2026, 4, 12, 13, 0, tzinfo=UTC),
        outages=[],
    )


@pytest.mark.asyncio
async def test_coordinator_records_feed_last_updated_for_fresh_feeds(
    mock_hass, sample_coordinator_data
) -> None:
    """Fresh supplementary feeds stamp feed_last_updated with aware timestamps."""
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    outages = _tx_outages_snapshot()
    coord._tx_outages_client = MagicMock(fetch=AsyncMock(return_value=outages))
    coord._gen_output_client = MagicMock(
        fetch=AsyncMock(return_value=_capability_snapshot())
    )

    result = await coord._async_update_data()

    assert isinstance(result.feed_last_updated, dict)
    assert result.tx_outages is outages
    assert result.feed_last_updated["tx_outages"].tzinfo is not None
    assert result.feed_last_updated["gen_output"].tzinfo is not None
    # Feeds whose client returned None are not marked freshly delivered.
    assert "shadow_prices" not in result.feed_last_updated
    # The latest completed delivery hour builds the fuel mix.
    assert result.fuel_mix is not None
    assert result.fuel_mix.gas_mw == 1000.0


@pytest.mark.asyncio
async def test_coordinator_keeps_feed_stamp_when_feed_fails(
    mock_hass, sample_coordinator_data
) -> None:
    """A failed feed keeps its older feed_last_updated entry."""
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    outages = _tx_outages_snapshot()
    coord._tx_outages_client = MagicMock(fetch=AsyncMock(return_value=outages))
    first = await coord._async_update_data()
    first_stamp = first.feed_last_updated["tx_outages"]

    coord.data = first
    coord._tx_outages_client = MagicMock(
        fetch=AsyncMock(side_effect=ConnectionResetError("connection reset by peer"))
    )
    # Let the outage feed's cadence elapse so the failure path runs again.
    _expire_cadence(coord, "tx_outages")
    second = await coord._async_update_data()

    assert second.tx_outages is outages
    assert second.feed_last_updated["tx_outages"] == first_stamp


@pytest.mark.asyncio
async def test_coordinator_keeps_previous_on_none_supplementary_result(
    mock_hass, sample_coordinator_data
) -> None:
    """A best-effort feed returning None keeps the last known snapshot."""
    previous_limits = IESOTxLimitsData()
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    coord.data = replace(sample_coordinator_data, tx_limits=previous_limits)

    result = await coord._async_update_data()

    assert result.tx_limits is previous_limits


@pytest.mark.asyncio
async def test_coordinator_empty_capability_snapshot_keeps_previous_fuel_mix(
    mock_hass, sample_coordinator_data
) -> None:
    """A snapshot without completed hours must not replace the fuel mix."""
    previous_mix = FuelMixData(
        timestamp=datetime(2026, 4, 11, 13, 0, tzinfo=UTC), gas_mw=4242.0
    )
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    coord.data = replace(sample_coordinator_data, fuel_mix=previous_mix)
    coord._gen_output_client = MagicMock(
        fetch=AsyncMock(return_value=_capability_snapshot(fuels_by_hour={}))
    )

    result = await coord._async_update_data()

    assert result.fuel_mix is previous_mix


@pytest.mark.asyncio
async def test_coordinator_fuel_mix_from_latest_delivery_hour(
    mock_hass, sample_coordinator_data
) -> None:
    """The latest completed delivery hour wins, with an hour-precise stamp."""
    snapshot = _capability_snapshot(
        feed_date=date(2026, 4, 12),
        fuels_by_hour={9: {"GAS": 500.0}, 14: {"GAS": 1000.0, "NUCLEAR": 2000.0}},
    )
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    coord._gen_output_client = MagicMock(fetch=AsyncMock(return_value=snapshot))

    result = await coord._async_update_data()

    assert result.fuel_mix is not None
    assert result.fuel_mix.gas_mw == 1000.0
    assert result.fuel_mix.nuclear_mw == 2000.0
    # Delivery hour 14 covers [13:00, 14:00) Eastern: the timestamp marks the
    # top of hour 14, timezone-aware in the Home Assistant configured zone.
    assert result.fuel_mix.timestamp.tzinfo is not None
    assert result.fuel_mix.timestamp == datetime(2026, 4, 12, 14, 0, tzinfo=TORONTO)


def _expire_cadence(coord: OntarioEnergyPricingCoordinator, feed: str) -> None:
    """Make one feed's cadence elapsed by rewinding its fetch timestamp."""
    assert feed in coord._feed_fetched_at, f"{feed} was never recorded as fetched"
    coord._feed_fetched_at[feed] -= 100_000.0


@pytest.mark.asyncio
async def test_per_feed_cadence_skips_undue_feeds_on_immediate_reread(
    mock_hass, sample_coordinator_data
) -> None:
    """An immediate second update serves the previous snapshot without any fetch."""
    outages = _tx_outages_snapshot()
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    coord._tx_outages_client = MagicMock(fetch=AsyncMock(return_value=outages))

    first = await coord._async_update_data()
    lmp_calls_after_first = coord._lmp_client.async_get_current_lmp.await_count
    outages_calls_after_first = coord._tx_outages_client.fetch.await_count
    assert lmp_calls_after_first == 1
    assert outages_calls_after_first == 1

    # Mirror DataUpdateCoordinator._async_refresh, which stores the result.
    coord.data = first
    second = await coord._async_update_data()

    # No cadence elapsed: nothing is refetched and the last snapshot is reused.
    assert second is first
    assert coord._lmp_client.async_get_current_lmp.await_count == 1
    assert coord._tx_outages_client.fetch.await_count == 1
    assert coord._gen_output_client.fetch.await_count == 1


@pytest.mark.asyncio
async def test_per_feed_cadence_refetches_only_elapsed_feed(
    mock_hass, sample_coordinator_data
) -> None:
    """A single feed whose cadence elapsed is refetched; the others stay put."""
    snapshots = [_tx_outages_snapshot(), _tx_outages_snapshot()]
    outages_client = MagicMock(
        fetch=AsyncMock(side_effect=[snapshots[0], snapshots[1]])
    )
    gen_output = _capability_snapshot()
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    coord._tx_outages_client = outages_client
    coord._gen_output_client = MagicMock(fetch=AsyncMock(return_value=gen_output))

    first = await coord._async_update_data()
    assert first.tx_outages is snapshots[0]
    gen_stamp = first.feed_last_updated["gen_output"]

    coord.data = first
    _expire_cadence(coord, "tx_outages")
    second = await coord._async_update_data()

    # Only the outage feed crossed its cadence: it advances, everything else
    # (including the required price slot) keeps the last known values/stamps.
    assert second.tx_outages is snapshots[1]
    assert outages_client.fetch.await_count == 2
    assert coord._gen_output_client.fetch.await_count == 1
    assert coord._lmp_client.async_get_current_lmp.await_count == 1
    assert second.fuel_mix is not None
    assert second.feed_last_updated["gen_output"] == gen_stamp
    assert (
        second.feed_last_updated["tx_outages"] > first.feed_last_updated["tx_outages"]
    )


@pytest.mark.asyncio
async def test_per_feed_cadence_refetches_required_feeds_when_elapsed(
    mock_hass, sample_coordinator_data
) -> None:
    """The fast LMP/GA slot is refetched once its cadence elapses."""
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )

    await coord._async_update_data()
    _expire_cadence(coord, "lmp")

    second = await coord._async_update_data()

    assert coord._lmp_client.async_get_current_lmp.await_count == 2
    assert isinstance(second, OntarioEnergyPricingData)
    assert len(coord.recent_prices) == 2


@pytest.mark.asyncio
async def test_feed_cadences_cover_every_polled_feed(mock_hass) -> None:
    """Every feed key the coordinator gates on exists in const.py."""
    from custom_components.ontario_energy_pricing.const import FEED_UPDATE_CADENCES

    coord = OntarioEnergyPricingCoordinator(mock_hass, _mock_entry(), admin_fee=1.45)
    expected = {
        "lmp",
        "ga",
        "predispatch",
        "gen_output",
        "tx_outages",
        "tx_limits",
        "shadow_prices",
        "intertie_lmp",
        "demand_zonal",
    }
    assert expected <= set(FEED_UPDATE_CADENCES)
    for feed in expected:
        assert coord._feed_due(feed, 1_000_000.0), f"{feed} must be due initially"


def test_feed_due_unrecorded_is_boot_time_independent(mock_hass) -> None:
    """Unrecorded feeds are due even when monotonic time is tiny.

    ``time.monotonic()`` counts from boot on Linux, so on a freshly started
    host it is far below every feed cadence. The old ``0.0`` baseline treated
    that as "inside the cadence window" and broke the very first update.
    """
    coord = _make_coordinator(
        mock_hass, _mock_lmp(_basic_data()), _mock_ga(0.06, "2026-04")
    )
    assert coord._feed_due("lmp", 30.0) is True
    coord._record_fetch("lmp", 30.0)
    assert coord._feed_due("lmp", 30.0 + UPDATE_INTERVAL_LMP - 1) is False
    assert coord._feed_due("lmp", 30.0 + UPDATE_INTERVAL_LMP) is True


@pytest.mark.asyncio
async def test_first_update_fetches_at_low_monotonic_time(
    mock_hass, sample_coordinator_data, monkeypatch
) -> None:
    """A freshly booted host (small time.monotonic) still fetches on update 1.

    Regression for the CI failure: on a runner that just started, monotonic()
    is tens of seconds - below every cadence - and the old baseline made the
    coordinator believe no feed was due, crashing on the missing snapshot.
    """
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )
    # coordinator.py reads time.monotonic() only; patch the module binding.
    monkeypatch.setattr(
        "custom_components.ontario_energy_pricing.coordinator.time",
        SimpleNamespace(monotonic=lambda: 30.0),
    )

    result = await coord._async_update_data()

    assert coord._lmp_client.async_get_current_lmp.await_count == 1
    assert result.current_lmp_kwh == sample_coordinator_data.current_lmp_kwh
    assert "lmp" in coord._feed_fetched_at
    # Feeds that returned None are still cadence-stamped (not re-hit).
    assert "tx_outages" in coord._feed_fetched_at


def _forecast_stub() -> MagicMock:
    """Minimal forecast payload for staleness-attribute tests."""
    forecast = MagicMock()
    forecast.delivery_date = "2026-04-13"
    forecast.average_price_mwh = 50.0
    forecast.average_price_kwh = 5.0
    forecast.min_price_hour = None
    forecast.max_price_hour = None
    forecast.hours = []
    forecast.cheapest_hours.return_value = [1, 2]
    return forecast


@pytest.mark.asyncio
async def test_day_ahead_only_failure_retries_on_next_tick(
    mock_hass, sample_coordinator_data
) -> None:
    """A transient day-ahead failure is retried on the very next tick.

    The two forecast endpoints are stamped independently: a day-ahead
    failure must not freeze that endpoint for the whole predispatch report
    cadence just because the sibling predispatch fetch succeeded.
    """
    day_ahead_payload = _forecast_stub()
    predisp = MagicMock(
        async_get_predispatch=AsyncMock(return_value=None),
        async_get_day_ahead=AsyncMock(
            side_effect=[
                IESOPredispatchError("day-ahead report down"),
                day_ahead_payload,
            ]
        ),
    )
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
        predisp,
    )

    first = await coord._async_update_data()
    assert predisp.async_get_day_ahead.await_count == 1
    # A failed endpoint is not cadence-stamped, so it stays due.
    assert "day_ahead" not in coord._feed_fetched_at

    coord.data = first
    second = await coord._async_update_data()

    # The next tick retries the failed day-ahead endpoint only; the
    # successful predispatch sibling is not re-hit inside its window.
    assert predisp.async_get_day_ahead.await_count == 2
    assert predisp.async_get_predispatch.await_count == 1
    assert second.forecast_tomorrow is day_ahead_payload


@pytest.mark.asyncio
async def test_forecast_endpoints_are_cadence_gated_independently(
    mock_hass, sample_coordinator_data
) -> None:
    """Each forecast endpoint keeps its own cadence stamp after success."""
    today_payload = _forecast_stub()
    tomorrow_payload = _forecast_stub()
    predisp = MagicMock(
        async_get_predispatch=AsyncMock(return_value=today_payload),
        async_get_day_ahead=AsyncMock(return_value=tomorrow_payload),
    )
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
        predisp,
    )

    first = await coord._async_update_data()
    assert predisp.async_get_predispatch.await_count == 1
    assert predisp.async_get_day_ahead.await_count == 1

    coord.data = first
    second = await coord._async_update_data()
    # Both endpoints are inside their cadence window: nothing is re-fetched.
    assert second is first
    assert predisp.async_get_predispatch.await_count == 1
    assert predisp.async_get_day_ahead.await_count == 1

    # Only the day-ahead endpoint's cadence elapses: it alone is refetched.
    _expire_cadence(coord, "day_ahead")
    third = await coord._async_update_data()
    assert predisp.async_get_day_ahead.await_count == 2
    assert predisp.async_get_predispatch.await_count == 1
    assert third.forecast_today is today_payload
    assert third.forecast_tomorrow is tomorrow_payload


def test_day_ahead_endpoint_shares_predispatch_cadence(mock_hass) -> None:
    """The day-ahead endpoint is gated by the predispatch report cadence."""
    coord = OntarioEnergyPricingCoordinator(mock_hass, _mock_entry(), admin_fee=1.45)
    assert coord._feed_cadence("day_ahead") == coord._feed_cadence("predispatch")
    assert coord._feed_cadence("day_ahead") > 0
    assert coord._feed_due("day_ahead", 1_000_000.0) is True


@pytest.mark.asyncio
async def test_coordinator_stamps_price_feed_last_updated(
    mock_hass, sample_coordinator_data
) -> None:
    """Fresh LMP/GA data stamps feed_last_updated for both price endpoints."""
    coord = _make_coordinator(
        mock_hass,
        _mock_lmp(sample_coordinator_data),
        _mock_ga(
            rate=sample_coordinator_data.global_adjustment / 100,
            trade_month=sample_coordinator_data.trade_month,
        ),
    )

    result = await coord._async_update_data()

    assert result.feed_last_updated["lmp"].tzinfo is not None
    assert result.feed_last_updated["ga"].tzinfo is not None


def test_price_sensors_expose_source_staleness_attribute(
    sample_coordinator_data,
) -> None:
    """Price sensors expose feed_last_updated so stale prices stay visible."""
    from custom_components.ontario_energy_pricing import sensor as sensor_module

    lmp_stamp = datetime(2026, 4, 12, 13, 0, tzinfo=UTC)
    ga_stamp = datetime(2026, 4, 12, 12, 0, tzinfo=UTC)
    today_stamp = datetime(2026, 4, 12, 11, 0, tzinfo=UTC)
    tomorrow_stamp = datetime(2026, 4, 12, 10, 0, tzinfo=UTC)
    data = replace(
        sample_coordinator_data,
        forecast_today=_forecast_stub(),
        forecast_tomorrow=_forecast_stub(),
        feed_last_updated={
            "lmp": lmp_stamp,
            "ga": ga_stamp,
            "forecast_today": today_stamp,
            "forecast_tomorrow": tomorrow_stamp,
        },
    )
    coordinator = MagicMock(spec=OntarioEnergyPricingCoordinator)
    coordinator.data = data

    def _stamped(sensor, expected: datetime) -> None:
        attrs = sensor.extra_state_attributes
        assert attrs is not None, type(sensor).__name__
        assert attrs["feed_last_updated"] == expected.isoformat()

    _stamped(sensor_module.OntarioCurrentLMPSensor(coordinator), lmp_stamp)
    _stamped(sensor_module.OntarioHourAverageLMPSensor(coordinator), lmp_stamp)
    _stamped(sensor_module.OntarioGlobalAdjustmentSensor(coordinator), ga_stamp)
    _stamped(sensor_module.OntarioTotalRateSensor(coordinator), lmp_stamp)
    _stamped(sensor_module.OntarioTotalRateCADSensor(coordinator), lmp_stamp)
    _stamped(sensor_module.OntarioForecastTodaySensor(coordinator), today_stamp)
    _stamped(sensor_module.OntarioForecastTomorrowSensor(coordinator), tomorrow_stamp)


def test_price_sensors_omit_staleness_attribute_without_stamp(
    sample_coordinator_data,
) -> None:
    """Without a recorded stamp, price sensors expose no staleness key."""
    from custom_components.ontario_energy_pricing import sensor as sensor_module

    data = replace(sample_coordinator_data, feed_last_updated={})
    coordinator = MagicMock(spec=OntarioEnergyPricingCoordinator)
    coordinator.data = data

    attrs = sensor_module.OntarioCurrentLMPSensor(coordinator).extra_state_attributes
    assert attrs is not None
    assert "feed_last_updated" not in attrs
