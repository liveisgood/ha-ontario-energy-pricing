"""Tests for the configuration flow.

Drives the REAL multi-step flow (user -> setup_windows -> create_entry) using
a real Home Assistant instance from pytest-homeassistant-custom-component, so
HA's unique-id machinery (``async_set_unique_id`` /
``_abort_if_unique_id_configured``) works correctly.

The config flow collects:
  - CONF_ADMIN_FEE  (float ¢/kWh)
  - CONF_LOCATION   (one of LOCATION_OPTIONS, lowercase city keys)
  - CONF_CHEAPEST_WINDOWS (list of {name, window_hours}, optional)
"""

from __future__ import annotations

from typing import Any, cast

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.ontario_energy_pricing.const import (
    CONF_ADMIN_FEE,
    CONF_CHEAPEST_WINDOWS,
    CONF_LOCATION,
    DOMAIN,
)

LOCATION = "oakville"  # a key in LOCATION_TO_ZONE / LOCATION_OPTIONS


type FlowResultDict = dict[str, Any]


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations):
    """Enable loading of the custom integration under test."""


async def _start_user_flow(hass: HomeAssistant) -> FlowResultDict:
    """Start the config flow at the user step and return the form result."""
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"}),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    return result


async def _complete_user_step(
    hass: HomeAssistant, result: FlowResultDict, user_input: dict
) -> FlowResultDict:
    """Submit the user step; the real flow advances to setup_windows."""
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(result["flow_id"], user_input),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "setup_windows"
    return result


async def _finish_setup_windows(
    hass: HomeAssistant, result: FlowResultDict
) -> FlowResultDict:
    """Submit the setup_windows step with no add/remove -> create_entry."""
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(result["flow_id"], {}),
    )
    return result


@pytest.mark.asyncio
async def test_config_flow_user_step(hass: HomeAssistant) -> None:
    """The user step shows an input form."""
    await _start_user_flow(hass)


@pytest.mark.asyncio
async def test_config_flow_full_creates_entry(hass: HomeAssistant) -> None:
    """Valid input flows through both steps and creates a config entry."""
    result = await _start_user_flow(hass)
    result = await _complete_user_step(
        hass, result, {CONF_ADMIN_FEE: 1.45, CONF_LOCATION: LOCATION}
    )
    result = await _finish_setup_windows(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ADMIN_FEE] == 1.45
    assert result["data"][CONF_LOCATION] == LOCATION
    assert result["data"][CONF_CHEAPEST_WINDOWS] == []
    # No GridStatus-specific fields.
    assert "api_key" not in result["data"]
    assert "zone" not in result["data"]


@pytest.mark.asyncio
async def test_config_flow_zero_admin_fee(hass: HomeAssistant) -> None:
    """Config flow accepts a zero admin fee."""
    result = await _start_user_flow(hass)
    result = await _complete_user_step(
        hass, result, {CONF_ADMIN_FEE: 0.0, CONF_LOCATION: LOCATION}
    )
    result = await _finish_setup_windows(hass, result)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_ADMIN_FEE] == 0.0


@pytest.mark.asyncio
async def test_config_flow_already_configured(hass: HomeAssistant) -> None:
    """A second flow aborts because the integration is single-config (unique id)."""
    result = await _start_user_flow(hass)
    result = await _complete_user_step(
        hass, result, {CONF_ADMIN_FEE: 1.45, CONF_LOCATION: LOCATION}
    )
    result = await _finish_setup_windows(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY

    # Starting another flow should abort (unique id already configured).
    second = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"}),
    )
    assert second["type"] is FlowResultType.ABORT


@pytest.mark.asyncio
async def test_config_entry_structure(hass: HomeAssistant) -> None:
    """The created config entry exposes the required data fields."""
    result = await _start_user_flow(hass)
    result = await _complete_user_step(
        hass, result, {CONF_ADMIN_FEE: 1.45, CONF_LOCATION: LOCATION}
    )
    result = await _finish_setup_windows(hass, result)

    data = result["data"]
    assert CONF_ADMIN_FEE in data
    assert CONF_LOCATION in data
    assert "api_key" not in data
    assert "zone" not in data


@pytest.mark.asyncio
async def test_options_flow_update_admin_fee(hass: HomeAssistant) -> None:
    """The options flow updates admin fee and location and persists options."""
    # Create an entry first.
    result = await _start_user_flow(hass)
    result = await _complete_user_step(
        hass, result, {CONF_ADMIN_FEE: 1.45, CONF_LOCATION: LOCATION}
    )
    result = await _finish_setup_windows(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]

    # Open the options flow and update admin fee (location is required too).
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_init(entry.entry_id),
    )
    assert options["type"] is FlowResultType.FORM
    assert options["step_id"] == "init"

    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {CONF_ADMIN_FEE: 2.50, CONF_LOCATION: LOCATION, "add_window": False},
        ),
    )
    assert options["type"] is FlowResultType.CREATE_ENTRY
    assert options["data"][CONF_ADMIN_FEE] == 2.50
    assert options["data"][CONF_LOCATION] == LOCATION
