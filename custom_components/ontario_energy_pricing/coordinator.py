"""DataUpdateCoordinators for Ontario Energy Pricing."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final
from zoneinfo import ZoneInfo

from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

from .const import (
    DOMAIN,
    FEED_UPDATE_CADENCES,
    LOGGER,
    UPDATE_INTERVAL_LMP,
    get_zone_from_location,
    resolve_thresholds,
)
from .exceptions import IESOLMPError, IESOPredispatchError, IESOXMLParseError
from .ieso_demand_zonal import IESODemandZonalClient, IESODemandZonalData
from .ieso_ga import IESOGlobalAdjustmentClient
from .ieso_gen_output_capability import (
    GenOutputCapabilityClient,
    GenOutputCapabilityData,
)
from .ieso_http import describe_error
from .ieso_intertie_lmp import IESOIntertieLMPClient, IESOIntertieLMPData
from .ieso_lmp import IESOLMPClient
from .ieso_predispatch import IESOForecastData, IESOPredispatchClient
from .ieso_shadow_prices import IESOShadowPricesClient, IESOShadowPricesData
from .ieso_tx_limits import IESOTxLimitsClient, IESOTxLimitsData
from .ieso_tx_outages import IESOTxOutagesClient, IESOTxOutagesData
from .models import FuelMixData

# Consecutive failed refreshes of the required LMP/GA feeds that are tolerated
# before entities are marked unavailable. At the 4.5-minute update interval
# this is roughly 13.5 minutes of transient network trouble.
REQUIRED_FEED_GRACE_UPDATES: Final = 3


def _local_now(hass: HomeAssistant) -> datetime:
    """Return the current time in the Home Assistant configured timezone."""
    tz_name = getattr(getattr(hass, "config", None), "time_zone", None)
    if tz_name:
        try:
            return datetime.now(ZoneInfo(str(tz_name)))
        except (KeyError, ValueError, OSError):
            # Unknown or invalid zone name: fall back to UTC rather than fail
            # the refresh cycle over a cosmetic setting.
            pass
    return datetime.now(UTC)


async def _async_none() -> None:
    """Return None asynchronously; placeholder for disabled optional clients."""
    return


def _unwrap(result: object, label: str, previous: Any = None) -> Any:
    """Unwrap a best-effort fetch result, keeping the last known value on failure.

    ``asyncio.gather(..., return_exceptions=True)`` may return a ``BaseException``
    for a failed coroutine; we surface the failure as a warning and return
    ``previous`` when available so dependent sensors do not flap. Without a
    previous value the result degrades to ``None``.
    """
    if isinstance(result, BaseException):
        if isinstance(result, IESOPredispatchError):
            log_message = "Failed to fetch IESO %s: %s"
        else:
            log_message = "Unexpected error fetching IESO %s: %s"
        if previous is not None:
            LOGGER.warning(
                log_message + "; keeping last known data",
                label,
                describe_error(result),
            )
            return previous
        LOGGER.warning(log_message, label, describe_error(result))
        return None
    if result is None and previous is not None:
        # The feed succeeded but delivered nothing (e.g. an empty report):
        # keep the last known snapshot instead of flapping entities to None.
        LOGGER.debug("IESO %s returned no data; keeping last known", label)
        return previous
    return result


def _to_fuel_mix(
    result: object,
    previous: FuelMixData | None = None,
    now: datetime | None = None,
) -> FuelMixData | None:
    """Convert an IESO GenOutputCapability snapshot into a FuelMixData model.

    The binary sensor reads ``fuel_mix.gas_mw``, ``total_mw``,
    ``renewable_percentage`` and ``carbon_intensity_gco2_per_kwh``. The
    near-real-time GenOutputCapability feed carries today's COMPLETED delivery
    hours, so the LATEST available hour is consumed instead of the same-day
    current-hour lookup the retired daily GenOutputbyFuelHourly feed needed
    (that feed always lagged one day and made every fuel sensor unknown each
    morning). On a fetch failure or a snapshot without completed hours the
    last known ``previous`` fuel mix is returned so transient errors do not
    flap the sensor.

    ``FuelMixData.timestamp`` marks the top of the covered delivery hour --
    hour H covers Eastern wall-clock [H-1, H) -- localized to *now*'s
    timezone (the Home Assistant configured timezone supplied by the
    coordinator), so the sensors' timestamp attribute honestly says which
    hour the data covers. Defaults to UTC when *now* is omitted.
    """
    if isinstance(result, BaseException):
        return _unwrap(result, "generator output capability (fuel mix)", previous)
    if result is None:
        # Empty feed: keep the last known mix instead of flapping to None.
        return previous
    data = result
    if not isinstance(data, GenOutputCapabilityData):
        return None
    totals = data.latest_totals()
    if totals is None:
        # Snapshot carries no completed delivery hours yet: keep the last
        # known mix instead of reporting an empty grid.
        return previous
    reference = now if now is not None else datetime.now(UTC)
    midnight_local = datetime(
        data.date.year, data.date.month, data.date.day, tzinfo=reference.tzinfo
    )

    def _mw(fuel: str) -> float:
        value = totals.get_fuel(fuel)
        return value if value is not None else 0.0

    return FuelMixData(
        timestamp=midnight_local + timedelta(hours=totals.hour),
        nuclear_mw=_mw("NUCLEAR"),
        hydro_mw=_mw("HYDRO"),
        wind_mw=_mw("WIND"),
        solar_mw=_mw("SOLAR"),
        gas_mw=_mw("GAS"),
        biofuel_mw=_mw("BIOFUEL"),
        other_mw=_mw("OTHER"),
    )


@dataclass(frozen=True)
class OntarioEnergyPricingData:
    """Unified energy pricing data from IESO."""

    current_lmp_kwh: float
    hour_average_lmp_kwh: float
    current_lmp_mwh: float
    delivery_hour: int
    delivery_date: str
    global_adjustment: float
    trade_month: str
    admin_fee: float
    intervals: list[dict[str, Any]] = field(default_factory=list)
    forecast_today: IESOForecastData | None = None
    forecast_tomorrow: IESOForecastData | None = None
    # Optional supplementary data sources (best-effort fetches)
    fuel_mix: FuelMixData | None = None
    tx_outages: IESOTxOutagesData | None = None
    tx_limits: IESOTxLimitsData | None = None
    shadow_prices: IESOShadowPricesData | None = None
    intertie_lmp: IESOIntertieLMPData | None = None
    demand_zonal: IESODemandZonalData | None = None
    # Last successful-fetch time (UTC) per feed key. Feeds that degrade to
    # their previous value keep their older timestamp across updates.
    feed_last_updated: dict[str, datetime] = field(default_factory=dict)

    @property
    def total_rate(self) -> float:
        """Total rate in c/kWh."""
        return self.current_lmp_kwh + self.global_adjustment + self.admin_fee


class OntarioEnergyPricingCoordinator(DataUpdateCoordinator[OntarioEnergyPricingData]):
    """Unified coordinator for Ontario Energy Pricing data."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        admin_fee: float,
        location: str | None = None,
        thresholds: Mapping[str, Any] | None = None,
    ) -> None:
        """Initialize the coordinator."""
        self._admin_fee = admin_fee
        # User-configured location (city) used to select the IESO pricing zone.
        # Falls back to the Toronto zone if unset/unknown.
        self._location = location
        # Configurable advisory thresholds (options flow). Missing options fall
        # back to the backward-compatible constants in const.py.
        if thresholds is None:
            entry_options = getattr(entry, "options", None)
            thresholds = entry_options if isinstance(entry_options, Mapping) else None
        self.thresholds: dict[str, float | int] = resolve_thresholds(thresholds)
        # Rolling recent LMP history (¢/kWh) for grid-stress price-trend
        # detection; ~2 hours at the 4.5-minute update interval.
        self.recent_prices: deque[float] = deque(maxlen=27)
        # Consecutive refreshes where a required feed failed but the previous
        # snapshot is being served (capped by REQUIRED_FEED_GRACE_UPDATES).
        self._required_failures = 0
        # Monotonic timestamp of each feed's last completed fetch. A feed is
        # only re-fetched once its per-feed cadence (const.py
        # FEED_UPDATE_CADENCES) has elapsed; feeds inside their window reuse
        # the last known value.
        self._feed_fetched_at: dict[str, float] = {}
        self._lmp_client: IESOLMPClient | None = None
        self._ga_client: IESOGlobalAdjustmentClient | None = None
        self._predisp_client: IESOPredispatchClient | None = None
        # Supplementary (best-effort) data clients
        # Fuel mix comes from the near-real-time hourly GenOutputCapability
        # feed; the "gen_output" key/attribute names stay historical.
        self._gen_output_client: GenOutputCapabilityClient | None = None
        self._tx_outages_client: IESOTxOutagesClient | None = None
        self._tx_limits_client: IESOTxLimitsClient | None = None
        self._shadow_prices_client: IESOShadowPricesClient | None = None
        self._intertie_lmp_client: IESOIntertieLMPClient | None = None
        self._demand_zonal_client: IESODemandZonalClient | None = None
        super().__init__(
            hass=hass,
            logger=LOGGER,
            name=f"{DOMAIN}_unified",
            config_entry=entry,
            update_interval=timedelta(seconds=UPDATE_INTERVAL_LMP),
            always_update=False,
        )

    @property
    def zone(self) -> str:
        """The IESO pricing zone resolved from the user's configured location.

        Used by the Transmission Outage Risk sensor to filter IESO's own
        outage-limit assessment to the user's region. Falls back to the
        Toronto zone if the location is unset or unrecognized.
        """
        return get_zone_from_location(self._location or "")

    def _feed_cadence(self, feed: str) -> float:
        """Return the polling cadence in seconds for *feed*.

        Feeds missing from ``FEED_UPDATE_CADENCES`` default to zero,
        which keeps them due on every update (backward-compatible).
        """
        # The day-ahead endpoint shares the predispatch report cadence:
        # both are IESO forecast reports published on the same hourly
        # schedule. Keeping them as separate stamp keys lets one
        # endpoint's transient failure retry next tick without freezing
        # the sibling for the whole window.
        if feed == "day_ahead":
            feed = "predispatch"
        return float(FEED_UPDATE_CADENCES.get(feed, 0))

    def _feed_due(self, feed: str, now: float) -> bool:
        """Return True when *feed* is due: never fetched, or cadence elapsed."""
        fetched = self._feed_fetched_at.get(feed)
        if fetched is None:
            # Never fetched: due regardless of host uptime. time.monotonic()
            # counts from boot on Linux and is small on a freshly started
            # host; a 0.0 baseline would place every feed inside its
            # cadence window and break the very first update.
            return True
        return (now - fetched) >= self._feed_cadence(feed)

    def _record_fetch(self, feed: str, now: float) -> None:
        """Record *feed* as completed at monotonic time *now*."""
        self._feed_fetched_at[feed] = now

    async def _async_setup(self) -> None:
        """Set up clients after Home Assistant is ready.

        This is called automatically during async_config_entry_first_refresh.
        """
        session = async_get_clientsession(self.hass)
        self._lmp_client = IESOLMPClient(session, self._location)
        self._ga_client = IESOGlobalAdjustmentClient(session)
        self._predisp_client = IESOPredispatchClient(session)
        self._gen_output_client = GenOutputCapabilityClient(session)
        self._tx_outages_client = IESOTxOutagesClient(session)
        self._tx_limits_client = IESOTxLimitsClient(session)
        self._shadow_prices_client = IESOShadowPricesClient(session)
        self._intertie_lmp_client = IESOIntertieLMPClient(session)
        self._demand_zonal_client = IESODemandZonalClient(session)

    async def _async_update_data(self) -> OntarioEnergyPricingData:
        """Fetch pricing data from IESO, honouring per-feed poll cadences."""
        if (
            self._lmp_client is None
            or self._ga_client is None
            or self._predisp_client is None
        ):
            raise UpdateFailed("IESO clients are not initialized")

        previous = self.data
        now = time.monotonic()
        lmp_due = self._feed_due("lmp", now)
        # Each forecast endpoint is gated and stamped independently so a
        # transient failure of one does not freeze the sibling for the
        # whole report cadence.
        predisp_due = self._feed_due("predispatch", now)
        day_ahead_due = self._feed_due("day_ahead", now)
        forecast_due = predisp_due or day_ahead_due
        supp_feeds = (
            "gen_output",
            "tx_outages",
            "tx_limits",
            "shadow_prices",
            "intertie_lmp",
            "demand_zonal",
        )
        supp_due = {feed: self._feed_due(feed, now) for feed in supp_feeds}
        if (
            previous is not None
            and not lmp_due
            and not forecast_due
            and not any(supp_due.values())
        ):
            # Every feed is still inside its cadence window: serve the last
            # known snapshot instead of re-hitting every IESO endpoint.
            LOGGER.debug("No IESO feed cadence elapsed; serving last known data")
            return previous

        lmp_data: Any = None
        ga_data: Any = None
        if lmp_due:
            # Fetch required data (LMP and GA) in parallel once the fast
            # pricing slot is due.
            required_results = await asyncio.gather(
                self._lmp_client.async_get_current_lmp(),
                self._ga_client.async_get_current_rate(),
                return_exceptions=True,
            )
            lmp_result, ga_result = required_results

            required_failed = isinstance(lmp_result, BaseException) or isinstance(
                ga_result, BaseException
            )
            if required_failed:
                self._required_failures += 1
                if (
                    previous is not None
                    and self._required_failures <= REQUIRED_FEED_GRACE_UPDATES
                ):
                    failures: list[str] = []
                    if isinstance(lmp_result, BaseException):
                        failures.append(f"LMP: {describe_error(lmp_result)}")
                    if isinstance(ga_result, BaseException):
                        failures.append(f"GA: {describe_error(ga_result)}")
                    LOGGER.warning(
                        "IESO required feed failure %d/%d; keeping last known data (%s)",
                        self._required_failures,
                        REQUIRED_FEED_GRACE_UPDATES,
                        "; ".join(failures),
                    )
                    return previous

            # Check if LMP or GA failed
            if isinstance(lmp_result, BaseException):
                if isinstance(lmp_result, (IESOXMLParseError, IESOLMPError)):
                    raise UpdateFailed(
                        f"Error fetching IESO LMP data: {describe_error(lmp_result)}"
                    ) from lmp_result
                else:
                    raise UpdateFailed(
                        "Unexpected error fetching IESO LMP data: "
                        f"{describe_error(lmp_result)}"
                    ) from lmp_result
            if isinstance(ga_result, BaseException):
                if isinstance(ga_result, (IESOXMLParseError, IESOLMPError)):
                    raise UpdateFailed(
                        f"Error fetching IESO GA data: {describe_error(ga_result)}"
                    ) from ga_result
                else:
                    raise UpdateFailed(
                        "Unexpected error fetching IESO GA data: "
                        f"{describe_error(ga_result)}"
                    ) from ga_result

            # Both required feeds succeeded; clear the stale-data grace counter.
            self._required_failures = 0
            lmp_data = lmp_result
            ga_data = ga_result
            self._record_fetch("lmp", now)
            self._record_fetch("ga", now)

            # Track rolling price history for trend / grid-stress detection.
            self.recent_prices.append(lmp_data.current_lmp_kwh)

        if lmp_data is not None:
            required_fields: dict[str, Any] = {
                "current_lmp_kwh": lmp_data.current_lmp_kwh,
                "hour_average_lmp_kwh": lmp_data.hour_average_kwh,
                "current_lmp_mwh": (
                    lmp_data.latest_interval.lmp_mwh
                    if lmp_data.latest_interval
                    else 0.0
                ),
                "delivery_hour": lmp_data.delivery_hour,
                "delivery_date": lmp_data.delivery_date,
                # ga_data.rate is in $/kWh (converted from $/MWh in ieso_ga.py)
                # Convert $/kWh to cents/kWh: multiply by 100
                "global_adjustment": ga_data.rate * 100,
                "trade_month": ga_data.trade_month,
                "admin_fee": self._admin_fee,
                "intervals": [
                    {
                        "interval": i.interval,
                        "lmp_kwh": i.lmp_kwh,
                        "lmp_mwh": i.lmp_mwh,
                        "flag": i.flag,
                    }
                    for i in lmp_data.intervals
                ],
            }
        else:
            # The fast pricing slot has not elapsed: reuse the last snapshot's
            # price fields. ``previous`` is guaranteed here — an unrecorded
            # feed is always due, so a missing stamp can only happen on the
            # first update, when every feed is due anyway.
            required_fields = {
                "current_lmp_kwh": previous.current_lmp_kwh,
                "hour_average_lmp_kwh": previous.hour_average_lmp_kwh,
                "current_lmp_mwh": previous.current_lmp_mwh,
                "delivery_hour": previous.delivery_hour,
                "delivery_date": previous.delivery_date,
                "global_adjustment": previous.global_adjustment,
                "trade_month": previous.trade_month,
                "admin_fee": previous.admin_fee,
                "intervals": list(previous.intervals),
            }

        # Fetch forecast data per endpoint, but allow failures. Each due
        # endpoint is fetched and stamped on its own cadence: a failed
        # endpoint stays unstamped and retries on the next tick, while a
        # graceful ``None`` (e.g. a not-yet-published report) or a success
        # is stamped and waits for its cadence. Endpoints inside their
        # window are skipped and degrade to their last known values via
        # _unwrap below.
        if forecast_due:
            endpoints: list[tuple[str, Any]] = []
            if predisp_due:
                endpoints.append(
                    ("predispatch", self._predisp_client.async_get_predispatch())
                )
            if day_ahead_due:
                endpoints.append(
                    ("day_ahead", self._predisp_client.async_get_day_ahead())
                )
            results = await asyncio.gather(
                *(coroutine for _, coroutine in endpoints),
                return_exceptions=True,
            )
            forecast_raw: dict[str, object] = {}
            for (name, _coroutine), result in zip(endpoints, results):
                forecast_raw[name] = result
                if not isinstance(result, BaseException):
                    self._record_fetch(name, now)
        else:
            forecast_raw = {}
        forecast_today_result = forecast_raw.get("predispatch")
        forecast_tomorrow_result = forecast_raw.get("day_ahead")

        forecast_today = _unwrap(
            forecast_today_result,
            "predispatch forecast",
            previous.forecast_today if previous is not None else None,
        )
        forecast_tomorrow = _unwrap(
            forecast_tomorrow_result,
            "day-ahead forecast",
            previous.forecast_tomorrow if previous is not None else None,
        )

        # Fetch supplementary data (fuel mix, outages, shadow prices, intertie
        # LMP, zonal demand) in parallel. These are best-effort: any failure is
        # logged and the attribute keeps its last known value (or None before
        # any successful fetch) so binary sensors degrade gracefully instead of
        # crashing the whole update. A feed whose per-feed cadence has not
        # elapsed is skipped entirely and also degrades to its last value.
        # The "gen_output" feed key keeps its historical name (the cadence
        # gate in const.py and the sensors' feed-age attributes read it); it
        # now maps to the near-real-time GenOutputCapability client.
        supp_clients: dict[str, Any] = {
            "gen_output": self._gen_output_client,
            "tx_outages": self._tx_outages_client,
            "tx_limits": self._tx_limits_client,
            "shadow_prices": self._shadow_prices_client,
            "intertie_lmp": self._intertie_lmp_client,
            "demand_zonal": self._demand_zonal_client,
        }

        async def _poll_supplement(feed: str) -> object:
            """Fetch one supplementary feed unless its cadence has elapsed."""
            client = supp_clients[feed]
            if client is None or not supp_due[feed]:
                return None
            result = await client.fetch()
            if not isinstance(result, BaseException):
                self._record_fetch(feed, now)
            return result

        supp_results = await asyncio.gather(
            *(_poll_supplement(feed) for feed in supp_feeds),
            return_exceptions=True,
        )
        (
            gen_output_result,
            tx_outages_result,
            tx_limits_result,
            shadow_prices_result,
            intertie_lmp_result,
            demand_zonal_result,
        ) = supp_results

        reference_now = _local_now(self.hass)
        fetched_at = datetime.now(UTC)
        fuel_mix = _to_fuel_mix(
            gen_output_result,
            previous.fuel_mix if previous is not None else None,
            now=reference_now,
        )
        tx_outages = _unwrap(
            tx_outages_result,
            "transmission outages",
            previous.tx_outages if previous is not None else None,
        )
        tx_limits = _unwrap(
            tx_limits_result,
            "transmission limits",
            previous.tx_limits if previous is not None else None,
        )
        shadow_prices = _unwrap(
            shadow_prices_result,
            "shadow prices",
            previous.shadow_prices if previous is not None else None,
        )
        intertie_lmp = _unwrap(
            intertie_lmp_result,
            "intertie LMP",
            previous.intertie_lmp if previous is not None else None,
        )
        demand_zonal = _unwrap(
            demand_zonal_result,
            "zonal demand",
            previous.demand_zonal if previous is not None else None,
        )
        # Record when each feed last delivered fresh data so grid sensors can
        # expose the age of their source. A feed that degraded to its previous
        # value (exception or empty result) keeps its older timestamp; stamps
        # are carried forward across updates.
        feed_stamps: dict[str, datetime] = (
            dict(previous.feed_last_updated) if previous is not None else {}
        )

        def _stamp(
            feed: str, raw: object, final: object, previous_final: object
        ) -> None:
            """Stamp *feed* as freshly delivered when its value advanced."""
            if (
                not isinstance(raw, BaseException)
                and raw is not None
                and final is not previous_final
            ):
                feed_stamps[feed] = fetched_at

        _stamp(
            "forecast_today",
            forecast_today_result,
            forecast_today,
            previous.forecast_today if previous is not None else None,
        )
        _stamp(
            "forecast_tomorrow",
            forecast_tomorrow_result,
            forecast_tomorrow,
            previous.forecast_tomorrow if previous is not None else None,
        )
        _stamp(
            "gen_output",
            gen_output_result,
            fuel_mix,
            previous.fuel_mix if previous is not None else None,
        )
        _stamp(
            "tx_outages",
            tx_outages_result,
            tx_outages,
            previous.tx_outages if previous is not None else None,
        )
        _stamp(
            "tx_limits",
            tx_limits_result,
            tx_limits,
            previous.tx_limits if previous is not None else None,
        )
        _stamp(
            "shadow_prices",
            shadow_prices_result,
            shadow_prices,
            previous.shadow_prices if previous is not None else None,
        )
        _stamp(
            "intertie_lmp",
            intertie_lmp_result,
            intertie_lmp,
            previous.intertie_lmp if previous is not None else None,
        )
        _stamp(
            "demand_zonal",
            demand_zonal_result,
            demand_zonal,
            previous.demand_zonal if previous is not None else None,
        )
        # The required LMP/GA slot succeeds or degrades as a unit: stamp
        # both price endpoints when fresh pricing data was fetched, so the
        # price sensors can expose how current their source is.
        if lmp_data is not None:
            feed_stamps["lmp"] = fetched_at
            feed_stamps["ga"] = fetched_at

        try:
            return OntarioEnergyPricingData(
                **required_fields,
                forecast_today=forecast_today,
                forecast_tomorrow=forecast_tomorrow,
                fuel_mix=fuel_mix,
                tx_outages=tx_outages,
                tx_limits=tx_limits,
                shadow_prices=shadow_prices,
                intertie_lmp=intertie_lmp,
                demand_zonal=demand_zonal,
                feed_last_updated=feed_stamps,
            )
        except Exception as err:
            raise UpdateFailed(f"Error processing IESO data: {err}") from err
