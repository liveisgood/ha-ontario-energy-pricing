"""Tests for component lifecycle."""

from __future__ import annotations

import logging
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

import custom_components.ontario_energy_pricing as integration
from custom_components.ontario_energy_pricing import (
    async_setup_entry,
    async_unload_entry,
)
from custom_components.ontario_energy_pricing.const import (
    CONF_ADMIN_FEE,
    CONF_CHEAPEST_WINDOWS,
    CONF_LOCATION,
    CONF_WINDOW_HOURS,
    DOMAIN,
)
from custom_components.ontario_energy_pricing.coordinator import (
    OntarioEnergyPricingCoordinator,
)


@pytest.mark.asyncio
async def test_async_setup_entry_success(mock_hass, mock_config_entry) -> None:
    """Test successful setup of config entry."""
    mock_hass.data = {}
    mock_hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=None)

    with patch.object(
        OntarioEnergyPricingCoordinator,
        "async_config_entry_first_refresh",
        new_callable=AsyncMock,
    ) as mock_refresh:
        mock_refresh.return_value = None
        result = await async_setup_entry(mock_hass, mock_config_entry)

        assert result is True
        assert hasattr(mock_config_entry, "runtime_data")
        assert isinstance(
            mock_config_entry.runtime_data, OntarioEnergyPricingCoordinator
        )
        mock_refresh.assert_called_once()
        mock_hass.config_entries.async_forward_entry_setups.assert_called_once()


@pytest.mark.asyncio
async def test_async_setup_entry_stores_data(mock_hass, mock_config_entry) -> None:
    """Test that setup stores entry data correctly."""
    mock_hass.data = {}
    mock_hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=None)

    with patch.object(
        OntarioEnergyPricingCoordinator,
        "async_config_entry_first_refresh",
        new_callable=AsyncMock,
    ):
        await async_setup_entry(mock_hass, mock_config_entry)

        assert hasattr(mock_config_entry, "runtime_data")
        coordinator = mock_config_entry.runtime_data
        assert isinstance(coordinator, OntarioEnergyPricingCoordinator)
        # In c8c3d2f, admin_fee is stored as _admin_fee and not exposed as property


@pytest.mark.asyncio
async def test_async_setup_entry_no_api_key(mock_hass, mock_config_entry) -> None:
    """Test setup without API key (new simplified architecture)."""
    mock_hass.data = {}
    mock_hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=None)
    # Ensure no api_key in config
    mock_config_entry.data.pop("api_key", None)

    with patch.object(
        OntarioEnergyPricingCoordinator,
        "async_config_entry_first_refresh",
        new_callable=AsyncMock,
    ):
        result = await async_setup_entry(mock_hass, mock_config_entry)

        assert result is True


@pytest.mark.asyncio
async def test_async_unload_entry_success(mock_hass, mock_config_entry) -> None:
    """Test successful unload of config entry."""
    mock_hass.data = {DOMAIN: {mock_config_entry.entry_id: {}}}

    with patch.object(
        mock_hass.config_entries, "async_unload_platforms", new_callable=AsyncMock
    ) as mock_unload:
        mock_unload.return_value = True
        result = await async_unload_entry(mock_hass, mock_config_entry)

        assert result is True
        mock_unload.assert_called_once_with(
            mock_config_entry, [Platform.SENSOR, Platform.BINARY_SENSOR]
        )


@pytest.mark.asyncio
async def test_async_migrate_entry_moves_legacy_data_to_options(
    hass: HomeAssistant,
) -> None:
    """A v1 data-only entry moves its settings into options."""
    window = {"name": "Evening", CONF_WINDOW_HOURS: 4}
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        data={
            CONF_ADMIN_FEE: 1.45,
            CONF_LOCATION: "oakville",
            CONF_CHEAPEST_WINDOWS: [window],
        },
        options={},
    )
    entry.add_to_hass(hass)

    assert await integration.async_migrate_entry(hass, entry) is True

    assert entry.version == 2
    assert entry.options[CONF_ADMIN_FEE] == 1.45
    assert entry.options[CONF_LOCATION] == "oakville"
    assert entry.options[CONF_CHEAPEST_WINDOWS] == [window]


@pytest.mark.asyncio
async def test_async_migrate_entry_preserves_existing_options(
    hass: HomeAssistant,
) -> None:
    """Options already present win over legacy data values."""
    window = {"name": "Evening", CONF_WINDOW_HOURS: 4}
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=1,
        data={
            CONF_ADMIN_FEE: 1.45,
            CONF_LOCATION: "oakville",
            CONF_CHEAPEST_WINDOWS: [window],
        },
        options={
            CONF_ADMIN_FEE: 2.75,
            CONF_LOCATION: "oakville",
            CONF_CHEAPEST_WINDOWS: [],
        },
    )
    entry.add_to_hass(hass)

    assert await integration.async_migrate_entry(hass, entry) is True

    assert entry.version == 2
    assert entry.options[CONF_ADMIN_FEE] == 2.75
    assert entry.options[CONF_LOCATION] == "oakville"
    assert entry.options[CONF_CHEAPEST_WINDOWS] == []


@pytest.mark.asyncio
async def test_async_setup_entry_debug_logs_exclude_private_values(
    mock_hass, mock_config_entry, caplog: pytest.LogCaptureFixture
) -> None:
    """Setup debug logs must not dump entry data/options with the location."""
    caplog.set_level(
        logging.DEBUG, logger="custom_components.ontario_energy_pricing.const"
    )
    mock_hass.data = {}
    mock_hass.config_entries.async_forward_entry_setups = AsyncMock(return_value=None)

    sensitive_location = mock_config_entry.data[CONF_LOCATION]

    with patch.object(
        OntarioEnergyPricingCoordinator,
        "async_config_entry_first_refresh",
        new_callable=AsyncMock,
    ):
        assert await async_setup_entry(mock_hass, mock_config_entry) is True

    scoped = [
        record
        for record in caplog.records
        if record.name.startswith("custom_components.ontario_energy_pricing")
    ]
    assert scoped, "setup should emit debug logging"
    for record in scoped:
        message = record.getMessage()
        assert sensitive_location not in message
        assert "'location'" not in message, f"raw mapping dumped: {message}"
        assert "'admin_fee'" not in message, f"raw mapping dumped: {message}"
