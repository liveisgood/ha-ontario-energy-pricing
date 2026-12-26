"""Tests for the configuration flow.

Drives the REAL multi-step flow (user -> setup_windows -> create_entry) using
a real Home Assistant instance from pytest-homeassistant-custom-component, so
HA's unique-id machinery (``async_set_unique_id`` /
``_abort_if_unique_id_configured``) works correctly.

The config flow collects:
  - CONF_ADMIN_FEE  (float ¢/kWh)
  - CONF_LOCATION   (one of LOCATION_OPTIONS, lowercase city keys)
  - CONF_CHEAPEST_WINDOWS (list of {name, window_hours}, optional)

The options-flow tests drive the real options flow and assert that threshold
settings persist, reject out-of-range input, and survive cheapest-hours
window add/remove steps.
"""

from __future__ import annotations

import logging
from typing import Any, cast
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData

from custom_components.ontario_energy_pricing.const import (
    CONF_ADMIN_FEE,
    CONF_ARBITRAGE_SPREAD_THRESHOLD,
    CONF_BINDING_CONSTRAINTS_THRESHOLD,
    CONF_CHEAPEST_WINDOWS,
    CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT,
    CONF_DEMAND_HISTORY_SIZE,
    CONF_LOCATION,
    CONF_OUTAGE_COUNT_THRESHOLD,
    CONF_SHADOW_PRICE_AVERAGE_THRESHOLD,
    CONF_SHADOW_PRICE_MAX_THRESHOLD,
    CONF_WINDOW_HOURS,
    DOMAIN,
    THRESHOLD_DEFAULTS,
)

LOCATION = "oakville"  # a key in LOCATION_TO_ZONE / LOCATION_OPTIONS

# Distinct custom values that are inside THRESHOLD_BOUNDS for every threshold.
CUSTOM_THRESHOLDS: dict[str, float | int] = {
    CONF_OUTAGE_COUNT_THRESHOLD: 11,
    CONF_SHADOW_PRICE_AVERAGE_THRESHOLD: 18.5,
    CONF_SHADOW_PRICE_MAX_THRESHOLD: 42.0,
    CONF_BINDING_CONSTRAINTS_THRESHOLD: 6,
    CONF_ARBITRAGE_SPREAD_THRESHOLD: 22.5,
    CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT: 33.0,
    CONF_DEMAND_HISTORY_SIZE: 48,
}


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


async def _create_entry(hass: HomeAssistant) -> ConfigEntry:
    """Create a config entry through the real user flow and return it."""
    result = await _start_user_flow(hass)
    result = await _complete_user_step(
        hass, result, {CONF_ADMIN_FEE: 1.45, CONF_LOCATION: LOCATION}
    )
    result = await _finish_setup_windows(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return cast(ConfigEntry, result["result"])


async def _open_options_flow(hass: HomeAssistant, entry: ConfigEntry) -> FlowResultDict:
    """Open the options flow and return the init form result."""
    result = cast(
        FlowResultDict,
        await hass.config_entries.options.async_init(entry.entry_id),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    return result


async def _save_custom_thresholds_and_add_window(
    hass: HomeAssistant, entry: ConfigEntry
) -> FlowResultDict:
    """Save CUSTOM_THRESHOLDS and add an 'Evening' window via the options flow."""
    options = await _open_options_flow(hass, entry)
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": True,
                **CUSTOM_THRESHOLDS,
            },
        ),
    )
    assert options["type"] is FlowResultType.FORM
    assert options["step_id"] == "add_window"
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {"name": "Evening", CONF_WINDOW_HOURS: 4},
        ),
    )
    assert options["type"] is FlowResultType.FORM
    assert options["step_id"] == "init"
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": False,
                "remove_window": "",
                **CUSTOM_THRESHOLDS,
            },
        ),
    )
    assert options["type"] is FlowResultType.CREATE_ENTRY
    return options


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


@pytest.mark.asyncio
async def test_options_flow_saves_all_custom_thresholds(hass: HomeAssistant) -> None:
    """Saving all eight custom threshold values persists them in entry options."""
    assert set(CUSTOM_THRESHOLDS) == set(THRESHOLD_DEFAULTS)
    entry = await _create_entry(hass)

    options = await _open_options_flow(hass, entry)
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": False,
                **CUSTOM_THRESHOLDS,
            },
        ),
    )
    assert options["type"] is FlowResultType.CREATE_ENTRY
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert options["data"][key] == expected
        assert type(options["data"][key]) is type(expected)

    stored = hass.config_entries.async_get_entry(entry.entry_id)
    assert stored is not None
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert stored.options[key] == expected
        assert type(stored.options[key]) is type(expected)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("key", "invalid_value"),
    [
        (CONF_DEMAND_HISTORY_SIZE, 4),
        (CONF_DEMAND_HISTORY_SIZE, 289),
    ],
)
async def test_options_flow_rejects_out_of_range_thresholds(
    hass: HomeAssistant, key: str, invalid_value: float
) -> None:
    """Out-of-range thresholds are rejected and never persisted."""
    entry = await _create_entry(hass)
    options = await _open_options_flow(hass, entry)

    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": False,
                **CUSTOM_THRESHOLDS,
                key: invalid_value,
            },
        )

    stored = hass.config_entries.async_get_entry(entry.entry_id)
    assert stored is not None
    assert stored.options[CONF_ADMIN_FEE] == 1.45
    assert stored.options[CONF_LOCATION] == LOCATION
    assert stored.options[CONF_CHEAPEST_WINDOWS] == []
    assert key not in stored.options

    # The flow is still usable: a corrected submission saves valid values.
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": False,
                **CUSTOM_THRESHOLDS,
            },
        ),
    )
    assert options["type"] is FlowResultType.CREATE_ENTRY
    assert options["data"][key] == CUSTOM_THRESHOLDS[key]


@pytest.mark.asyncio
async def test_options_flow_add_window_preserves_custom_thresholds(
    hass: HomeAssistant,
) -> None:
    """Adding a cheapest-hours window keeps previously saved custom thresholds."""
    entry = await _create_entry(hass)
    options = await _open_options_flow(hass, entry)
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": False,
                **CUSTOM_THRESHOLDS,
            },
        ),
    )
    assert options["type"] is FlowResultType.CREATE_ENTRY

    # Reopen the options flow and add a window without resubmitting thresholds.
    options = await _open_options_flow(hass, entry)
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": True,
            },
        ),
    )
    assert options["type"] is FlowResultType.FORM
    assert options["step_id"] == "add_window"

    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {"name": "Evening", CONF_WINDOW_HOURS: 4},
        ),
    )
    assert options["type"] is FlowResultType.FORM
    assert options["step_id"] == "init"
    # The init form still offers the saved custom thresholds as defaults.
    defaults = options["data_schema"]({})
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert defaults[key] == expected

    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": False,
                "remove_window": "",
            },
        ),
    )
    assert options["type"] is FlowResultType.CREATE_ENTRY
    expected_windows = [{"name": "Evening", CONF_WINDOW_HOURS: 4}]
    assert options["data"][CONF_CHEAPEST_WINDOWS] == expected_windows
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert options["data"][key] == expected

    stored = hass.config_entries.async_get_entry(entry.entry_id)
    assert stored is not None
    assert stored.options[CONF_CHEAPEST_WINDOWS] == expected_windows
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert stored.options[key] == expected


@pytest.mark.asyncio
async def test_options_flow_remove_window_preserves_custom_thresholds(
    hass: HomeAssistant,
) -> None:
    """Removing a cheapest-hours window keeps previously saved custom thresholds."""
    entry = await _create_entry(hass)
    options = await _save_custom_thresholds_and_add_window(hass, entry)
    assert options["data"][CONF_CHEAPEST_WINDOWS] == [
        {"name": "Evening", CONF_WINDOW_HOURS: 4}
    ]

    # Reopen the options flow and remove the window without resubmitting thresholds.
    options = await _open_options_flow(hass, entry)
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": False,
                "remove_window": "Evening",
            },
        ),
    )
    assert options["type"] is FlowResultType.FORM
    assert options["step_id"] == "remove_window"

    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"], {"confirm_remove": True}
        ),
    )
    assert options["type"] is FlowResultType.FORM
    assert options["step_id"] == "init"
    # The init form still offers the saved custom thresholds as defaults.
    defaults = options["data_schema"]({})
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert defaults[key] == expected

    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": False,
            },
        ),
    )
    assert options["type"] is FlowResultType.CREATE_ENTRY
    assert options["data"][CONF_CHEAPEST_WINDOWS] == []
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert options["data"][key] == expected

    stored = hass.config_entries.async_get_entry(entry.entry_id)
    assert stored is not None
    assert stored.options[CONF_CHEAPEST_WINDOWS] == []
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert stored.options[key] == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("key", "boundary_value"),
    [
        (CONF_DEMAND_HISTORY_SIZE, 5),
        (CONF_DEMAND_HISTORY_SIZE, 288),
    ],
)
async def test_options_flow_accepts_threshold_bounds(
    hass: HomeAssistant, key: str, boundary_value: float
) -> None:
    """Threshold bounds are inclusive for demand history."""
    entry = await _create_entry(hass)
    options = await _open_options_flow(hass, entry)
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 1.45,
                CONF_LOCATION: LOCATION,
                "add_window": False,
                **CUSTOM_THRESHOLDS,
                key: boundary_value,
            },
        ),
    )
    assert options["type"] is FlowResultType.CREATE_ENTRY
    assert options["data"][key] == boundary_value
    stored = hass.config_entries.async_get_entry(entry.entry_id)
    assert stored is not None
    assert stored.options[key] == boundary_value


@pytest.mark.asyncio
async def test_config_flow_initial_windows_persist_in_options(
    hass: HomeAssistant,
) -> None:
    """Initial cheapest-hours windows are stored where the runtime reads them."""
    result = await _start_user_flow(hass)
    result = await _complete_user_step(
        hass, result, {CONF_ADMIN_FEE: 1.45, CONF_LOCATION: LOCATION}
    )
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"add_window": True}
        ),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "add_window"
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"name": "Evening", CONF_WINDOW_HOURS: 4},
        ),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "setup_windows"
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(result["flow_id"], {}),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.options[CONF_ADMIN_FEE] == 1.45
    assert entry.options[CONF_LOCATION] == LOCATION
    assert entry.options[CONF_CHEAPEST_WINDOWS] == [
        {"name": "Evening", CONF_WINDOW_HOURS: 4}
    ]


@pytest.mark.asyncio
async def test_config_flow_can_remove_window_before_create(
    hass: HomeAssistant,
) -> None:
    """The initial setup flow can add and remove a window before creating."""
    result = await _start_user_flow(hass)
    result = await _complete_user_step(
        hass, result, {CONF_ADMIN_FEE: 1.45, CONF_LOCATION: LOCATION}
    )
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"add_window": True}
        ),
    )
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {"name": "Evening", CONF_WINDOW_HOURS: 4},
        ),
    )
    assert result["step_id"] == "setup_windows"
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"remove_window": "Evening"}
        ),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "remove_window"
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {"confirm_remove": True}
        ),
    )
    assert result["step_id"] == "setup_windows"
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_configure(result["flow_id"], {}),
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.options[CONF_CHEAPEST_WINDOWS] == []


@pytest.mark.asyncio
async def test_options_flow_preserves_edited_fields_across_add_window(
    hass: HomeAssistant,
) -> None:
    """Edited fee, location, and thresholds survive the Add Window detour."""
    entry = await _create_entry(hass)
    options = await _open_options_flow(hass, entry)
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {
                CONF_ADMIN_FEE: 2.75,
                CONF_LOCATION: LOCATION,
                "add_window": True,
                **CUSTOM_THRESHOLDS,
            },
        ),
    )
    assert options["type"] is FlowResultType.FORM
    assert options["step_id"] == "add_window"
    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {"name": "Evening", CONF_WINDOW_HOURS: 4},
        ),
    )
    assert options["type"] is FlowResultType.FORM
    assert options["step_id"] == "init"

    defaults = options["data_schema"]({})
    assert defaults[CONF_ADMIN_FEE] == 2.75
    assert defaults[CONF_LOCATION] == LOCATION
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert defaults[key] == expected

    options = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(
            options["flow_id"],
            {**defaults, "add_window": False, "remove_window": ""},
        ),
    )
    assert options["type"] is FlowResultType.CREATE_ENTRY
    assert options["data"][CONF_ADMIN_FEE] == 2.75
    assert options["data"][CONF_LOCATION] == LOCATION
    assert options["data"][CONF_CHEAPEST_WINDOWS] == [
        {"name": "Evening", CONF_WINDOW_HOURS: 4}
    ]
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert options["data"][key] == expected

    stored = hass.config_entries.async_get_entry(entry.entry_id)
    assert stored is not None
    assert stored.options[CONF_ADMIN_FEE] == 2.75
    assert stored.options[CONF_LOCATION] == LOCATION
    assert stored.options[CONF_CHEAPEST_WINDOWS] == [
        {"name": "Evening", CONF_WINDOW_HOURS: 4}
    ]
    for key, expected in CUSTOM_THRESHOLDS.items():
        assert stored.options[key] == expected


@pytest.mark.asyncio
async def test_config_flow_reconfigure_updates_options(hass: HomeAssistant) -> None:
    """Reconfigure writes the runtime source of truth, not just legacy data."""
    entry = await _create_entry(hass)
    result = cast(
        FlowResultDict,
        await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": "reconfigure", "entry_id": entry.entry_id},
        ),
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    with (
        patch(
            "custom_components.ontario_energy_pricing.async_setup_entry",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.ontario_energy_pricing.async_unload_entry",
            new=AsyncMock(return_value=True),
        ),
    ):
        result = cast(
            FlowResultDict,
            await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_ADMIN_FEE: 2.75, CONF_LOCATION: LOCATION},
            ),
        )
        assert result["type"] is FlowResultType.ABORT
        assert result.get("reason") == "reconfigure_successful"
        await hass.async_block_till_done()

    stored = hass.config_entries.async_get_entry(entry.entry_id)
    assert stored is not None
    assert stored.options[CONF_ADMIN_FEE] == 2.75
    assert stored.options[CONF_LOCATION] == LOCATION
    assert stored.options[CONF_CHEAPEST_WINDOWS] == []


@pytest.mark.asyncio
async def test_debug_logs_do_not_leak_location_or_full_dumps(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Flow debug logs must never contain the configured location verbatim."""
    caplog.set_level(
        logging.DEBUG, logger="custom_components.ontario_energy_pricing.const"
    )

    with (
        patch(
            "custom_components.ontario_energy_pricing.async_setup_entry",
            new=AsyncMock(return_value=True),
        ),
        patch(
            "custom_components.ontario_energy_pricing.async_unload_entry",
            new=AsyncMock(return_value=True),
        ),
    ):
        result = await _start_user_flow(hass)
        result = await _complete_user_step(
            hass, result, {CONF_ADMIN_FEE: 1.45, CONF_LOCATION: LOCATION}
        )
        result = await _finish_setup_windows(hass, result)
        assert result["type"] is FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()

    scoped = [
        record
        for record in caplog.records
        if record.name.startswith("custom_components.ontario_energy_pricing")
    ]
    assert scoped, "expected scoped debug logging during the flow"
    for record in scoped:
        message = record.getMessage()
        assert LOCATION not in message, f"location leaked into log: {message}"
        assert "'location'" not in message, f"raw mapping dumped: {message}"


@pytest.mark.asyncio
async def test_options_flow_debug_logs_do_not_leak(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Opening/completing the options flow must not dump entry data/options."""
    caplog.set_level(
        logging.DEBUG, logger="custom_components.ontario_energy_pricing.const"
    )

    entry = await _create_entry(hass)
    form = await _open_options_flow(hass, entry)
    defaults = form["data_schema"]({})
    completed = cast(
        FlowResultDict,
        await hass.config_entries.options.async_configure(form["flow_id"], defaults),
    )
    assert completed["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()

    scoped = [
        record
        for record in caplog.records
        if record.name.startswith("custom_components.ontario_energy_pricing")
    ]
    assert scoped, "expected scoped debug logging around the options flow"
    for record in scoped:
        message = record.getMessage()
        assert LOCATION not in message, f"location leaked into log: {message}"
        assert "'location'" not in message, f"raw mapping dumped: {message}"


@pytest.mark.asyncio
async def test_options_flow_describes_legacy_window_without_hours(
    hass: HomeAssistant,
) -> None:
    """P2-04: a legacy window lacking window_hours renders the shared default."""
    entry = await _create_entry(hass)
    hass.config_entries.async_update_entry(
        entry,
        options={**entry.options, CONF_CHEAPEST_WINDOWS: [{"name": "Legacy"}]},
    )
    form = await _open_options_flow(hass, entry)
    description = cast(FlowResultDict, form)["description_placeholders"][
        "existing_windows"
    ]
    assert "Legacy: 3 cheapest hours" in description
