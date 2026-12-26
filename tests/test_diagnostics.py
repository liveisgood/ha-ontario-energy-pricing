"""Privacy tests for config-entry diagnostics.

Diagnostics payloads are attached to bug reports, so they must never ship
the config-entry title (config-flow titles embed the configured location)
nor the raw location value. Entry data is redacted field-by-field."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntry

from custom_components.ontario_energy_pricing.const import CONF_ADMIN_FEE
from custom_components.ontario_energy_pricing.coordinator import (
    OntarioEnergyPricingCoordinator,
)
from custom_components.ontario_energy_pricing.diagnostics import (
    async_get_config_entry_diagnostics,
)

# The conftest fixtures use "Oakville, ON" as the configured location; entry
# titles created by the config flow embed it ("Ontario Energy Pricing - ...").
SENSITIVE_LOCATION = "Oakville, ON"


def _make_entry(*, title: str, coordinator_data: Any) -> MagicMock:
    """Build a mock config entry wired to a mock coordinator."""
    entry = MagicMock(spec=ConfigEntry)
    entry.entry_id = "diagnostics-test-entry"
    entry.domain = "ontario_energy_pricing"
    entry.title = title
    entry.version = 2
    entry.data = {CONF_ADMIN_FEE: 1.45, "location": SENSITIVE_LOCATION}
    entry.options = {}

    coordinator = MagicMock(spec=OntarioEnergyPricingCoordinator)
    coordinator.last_update_success = True
    coordinator.update_interval = timedelta(hours=1)
    coordinator.data = coordinator_data
    entry.runtime_data = coordinator
    return entry


def _assert_no_private_values(payload: dict[str, Any]) -> None:
    """Serialized diagnostics must not contain the location or any title."""
    serialized = json.dumps(payload).lower()
    assert SENSITIVE_LOCATION.lower() not in serialized
    assert "title" not in payload["entry"]


@pytest.mark.asyncio
async def test_diagnostics_omits_title_and_redacts_location(mock_hass) -> None:
    """Without coordinator data, diagnostics still hide title/location."""
    entry = _make_entry(
        title=f"Ontario Energy Pricing - {SENSITIVE_LOCATION}",
        coordinator_data=None,
    )

    result = await async_get_config_entry_diagnostics(mock_hass, entry)

    _assert_no_private_values(result)
    assert result["entry"]["data"]["location"] == "**REDACTED**"
    assert result["entry"]["data"][CONF_ADMIN_FEE] == 1.45
    assert result["entry"]["entry_id"] == "diagnostics-test-entry"
    assert result["entry"]["version"] == 2
    assert result["coordinator"]["last_update_success"] is True
    assert result["coordinator"]["update_interval"] == str(timedelta(hours=1))
    assert result["data"] is None


@pytest.mark.asyncio
async def test_diagnostics_includes_price_snapshot_without_private_values(
    mock_hass, sample_coordinator_data
) -> None:
    """With fresh coordinator data the price snapshot is shipped safely."""
    entry = _make_entry(
        title=f"Ontario Energy Pricing - {SENSITIVE_LOCATION}",
        coordinator_data=sample_coordinator_data,
    )

    result = await async_get_config_entry_diagnostics(mock_hass, entry)

    _assert_no_private_values(result)
    assert result["data"]["current_lmp_kwh"] == sample_coordinator_data.current_lmp_kwh
    assert result["data"]["interval_count"] == len(sample_coordinator_data.intervals)
    assert result["data"]["trade_month"] == sample_coordinator_data.trade_month
