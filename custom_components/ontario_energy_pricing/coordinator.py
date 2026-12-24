"""DataUpdateCoordinators for Ontario Energy Pricing."""

from __future__ import annotations

import asyncio
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

from .const import (
    DOMAIN,
    LOGGER,
    UPDATE_INTERVAL_LMP,
    get_zone_from_location,
    resolve_thresholds,
)
from .exceptions import IESOLMPError, IESOPredispatchError, IESOXMLParseError
from .ieso_demand_zonal import IESODemandZonalClient, IESODemandZonalData
from .ieso_ga import IESOGlobalAdjustmentClient
from .ieso_gen_output import IESOGenOutputClient, IESOGenOutputData
from .ieso_http import describe_error
from .ieso_intertie_lmp import IESOIntertieLMPClient, IESOIntertieLMPData
from .ieso_lmp import IESOLMPClient
from .ieso_predispatch import IESOForecastData, IESOPredispatchClient
from .ieso_shadow_prices import IESOShadowPricesClient, IESOShadowPricesData
from .ieso_tx_limits import IESOTxLimitsClient, IESOTxLimitsData
from .ieso_tx_outages import IESOTxOutagesClient, IESOTxOutagesData
from .models import FuelMixData


async def _async_none() -> None:
    """Return None asynchronously; placeholder for disabled optional clients."""
    return None


def _unwrap(result: object, label: str) -> Any:
    """Unwrap a best-effort fetch result, logging failures and returning None.

    ``asyncio.gather(..., return_exceptions=True)`` may return a ``BaseException``
    for a failed coroutine; we surface the failure as a warning and degrade to
    ``None`` so the integration keeps working without that supplementary feed.
    """
    if isinstance(result, BaseException):
        if isinstance(result, IESOPredispatchError):
            LOGGER.warning(
                "Failed to fetch IESO %s: %s", label, describe_error(result)
            )
        else:
            LOGGER.warning(
                "Unexpected error fetching IESO %s: %s",
                label,
                describe_error(result),
            )
        return None
    return result


def _to_fuel_mix(result: object) -> FuelMixData | None:
    """Convert IESO generator output data into a FuelMixData model.

    The binary sensor reads ``fuel_mix.gas_mw``, ``total_mw``,
    ``renewable_percentage`` and ``carbon_intensity_gco2_per_kwh``. We map the
    latest available hour from the IESO GenOutputbyFuelHourly feed into the
    frozen :class:`FuelMixData` model used downstream.
    """
    data = _unwrap(result, "generator output (fuel mix)")
    if data is None or not isinstance(data, IESOGenOutputData):
        return None
    hour_output = data.current_hour_output()
    if hour_output is None:
        return None

    def _mw(fuel: str) -> float:
        out = hour_output.get_fuel(fuel)
        return out.mw if out is not None else 0.0

    return FuelMixData(
        timestamp=data.date,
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
        self._lmp_client: IESOLMPClient | None = None
        self._ga_client: IESOGlobalAdjustmentClient | None = None
        self._predisp_client: IESOPredispatchClient | None = None
        # Supplementary (best-effort) data clients
        self._gen_output_client: IESOGenOutputClient | None = None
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

    async def _async_setup(self) -> None:
        """Set up clients after Home Assistant is ready.

        This is called automatically during async_config_entry_first_refresh.
        """
        session = async_get_clientsession(self.hass)
        self._lmp_client = IESOLMPClient(session, self._location)
        self._ga_client = IESOGlobalAdjustmentClient(session)
        self._predisp_client = IESOPredispatchClient(session)
        self._gen_output_client = IESOGenOutputClient(session)
        self._tx_outages_client = IESOTxOutagesClient(session)
        self._tx_limits_client = IESOTxLimitsClient(session)
        self._shadow_prices_client = IESOShadowPricesClient(session)
        self._intertie_lmp_client = IESOIntertieLMPClient(session)
        self._demand_zonal_client = IESODemandZonalClient(session)

    async def _async_update_data(self) -> OntarioEnergyPricingData:
        """Fetch all pricing data from IESO."""
        if (
            self._lmp_client is None
            or self._ga_client is None
            or self._predisp_client is None
        ):
            raise UpdateFailed("IESO clients are not initialized")

        # Fetch required data (LMP and GA) in parallel
        required_results = await asyncio.gather(
            self._lmp_client.async_get_current_lmp(),
            self._ga_client.async_get_current_rate(),
            return_exceptions=True,
        )
        lmp_result, ga_result = required_results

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

        lmp_data = lmp_result
        ga_data = ga_result

        # Track rolling price history for trend / grid-stress detection.
        self.recent_prices.append(lmp_data.current_lmp_kwh)

        # Fetch forecast data in parallel, but allow failures
        forecast_results = await asyncio.gather(
            self._predisp_client.async_get_predispatch(),
            self._predisp_client.async_get_day_ahead(),
            return_exceptions=True,
        )
        forecast_today_result, forecast_tomorrow_result = forecast_results

        forecast_today: IESOForecastData | None = None
        forecast_tomorrow: IESOForecastData | None = None

        if not isinstance(forecast_today_result, BaseException):
            forecast_today = forecast_today_result
        else:
            if isinstance(forecast_today_result, IESOPredispatchError):
                LOGGER.warning(
                    "Failed to fetch IESO predispatch forecast: %s",
                    describe_error(forecast_today_result),
                )
            else:
                LOGGER.warning(
                    "Unexpected error fetching IESO predispatch forecast: %s",
                    describe_error(forecast_today_result),
                )

        if not isinstance(forecast_tomorrow_result, BaseException):
            forecast_tomorrow = forecast_tomorrow_result
        else:
            if isinstance(forecast_tomorrow_result, IESOPredispatchError):
                LOGGER.warning(
                    "Failed to fetch IESO day-ahead forecast: %s",
                    describe_error(forecast_tomorrow_result),
                )
            else:
                LOGGER.warning(
                    "Unexpected error fetching IESO day-ahead forecast: %s",
                    describe_error(forecast_tomorrow_result),
                )

        # Fetch supplementary data (fuel mix, outages, shadow prices, intertie
        # LMP, zonal demand) in parallel. These are best-effort: any failure is
        # logged and the corresponding attribute stays None so binary sensors
        # degrade gracefully instead of crashing the whole update.
        supp_results = await asyncio.gather(
            self._gen_output_client.fetch()
            if self._gen_output_client
            else _async_none(),
            self._tx_outages_client.fetch()
            if self._tx_outages_client
            else _async_none(),
            self._tx_limits_client.fetch()
            if self._tx_limits_client
            else _async_none(),
            self._shadow_prices_client.fetch()
            if self._shadow_prices_client
            else _async_none(),
            self._intertie_lmp_client.fetch()
            if self._intertie_lmp_client
            else _async_none(),
            self._demand_zonal_client.fetch()
            if self._demand_zonal_client
            else _async_none(),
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

        fuel_mix = _to_fuel_mix(gen_output_result)
        tx_outages = _unwrap(tx_outages_result, "transmission outages")
        tx_limits = _unwrap(tx_limits_result, "transmission limits")
        shadow_prices = _unwrap(shadow_prices_result, "shadow prices")
        intertie_lmp = _unwrap(intertie_lmp_result, "intertie LMP")
        demand_zonal = _unwrap(demand_zonal_result, "zonal demand")

        try:
            return OntarioEnergyPricingData(
                current_lmp_kwh=lmp_data.current_lmp_kwh,
                hour_average_lmp_kwh=lmp_data.hour_average_kwh,
                current_lmp_mwh=(
                    lmp_data.latest_interval.lmp_mwh
                    if lmp_data.latest_interval
                    else 0.0
                ),
                delivery_hour=lmp_data.delivery_hour,
                delivery_date=lmp_data.delivery_date,
                # ga_data.rate is in $/kWh (converted from $/MWh in ieso_ga.py)
                # Convert $/kWh to cents/kWh: multiply by 100
                global_adjustment=ga_data.rate * 100,
                trade_month=ga_data.trade_month,
                admin_fee=self._admin_fee,
                intervals=[
                    {
                        "interval": i.interval,
                        "lmp_kwh": i.lmp_kwh,
                        "lmp_mwh": i.lmp_mwh,
                        "flag": i.flag,
                    }
                    for i in lmp_data.intervals
                ],
                forecast_today=forecast_today,
                forecast_tomorrow=forecast_tomorrow,
                fuel_mix=fuel_mix,
                tx_outages=tx_outages,
                tx_limits=tx_limits,
                shadow_prices=shadow_prices,
                intertie_lmp=intertie_lmp,
                demand_zonal=demand_zonal,
            )
        except Exception as err:
            raise UpdateFailed(f"Error processing IESO data: {err}") from err
