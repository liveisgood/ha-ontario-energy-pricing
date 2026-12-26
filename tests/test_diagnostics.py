"""Privacy tests for config-entry diagnostics.

Diagnostics payloads are attached to bug reports, so they must never ship
the config-entry title (config-flow titles embed the configured location)
nor the raw location value. Entry data is redacted field-by-field."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.config_entries import ConfigEntry

from custom_components.ontario_energy_pricing.const import (
    CONF_ADMIN_FEE,
    CONF_LOCATION,
    CONF_OUTAGE_COUNT_THRESHOLD,
    CONF_SHADOW_PRICE_MAX_THRESHOLD,
    DEFAULT_SHADOW_PRICE_MAX_THRESHOLD,
    THRESHOLD_DEFAULTS,
    get_zone_from_location,
)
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
    # Diagnostics report the resolved pricing zone; keep the mock honest.
    coordinator.zone = get_zone_from_location(SENSITIVE_LOCATION)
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


@pytest.mark.asyncio
async def test_diagnostics_reports_effective_configuration(
    mock_hass, sample_coordinator_data
) -> None:
    """P1-02: diagnostics report effective options, thresholds, zone and stamps."""
    # The snapshot dataclass is frozen; build a copy carrying feed stamps.
    stamped_data = dataclasses.replace(
        sample_coordinator_data,
        feed_last_updated={
            "lmp": datetime(2026, 4, 1, 12, 5, tzinfo=UTC),
            "predispatch": datetime(2026, 4, 1, 12, 10, tzinfo=UTC),
        },
    )
    entry = _make_entry(
        title=f"Ontario Energy Pricing - {SENSITIVE_LOCATION}",
        coordinator_data=stamped_data,
    )
    entry.options = {
        CONF_ADMIN_FEE: 2.5,
        CONF_LOCATION: SENSITIVE_LOCATION,
        CONF_OUTAGE_COUNT_THRESHOLD: 9,
        CONF_SHADOW_PRICE_MAX_THRESHOLD: "not-a-number",
    }
    lmp_stamp = datetime(2026, 4, 1, 12, 5, tzinfo=UTC)
    predisp_stamp = datetime(2026, 4, 1, 12, 10, tzinfo=UTC)

    result = await async_get_config_entry_diagnostics(mock_hass, entry)

    _assert_no_private_values(result)

    # Options are serialized with the location redacted; other values intact.
    options = result["entry"]["options"]
    assert options[CONF_LOCATION] == "**REDACTED**"
    assert options[CONF_ADMIN_FEE] == 2.5
    assert options[CONF_OUTAGE_COUNT_THRESHOLD] == 9

    # Resolved advisory thresholds reflect options merged with defaults;
    # an out-of-type value falls back to its default instead of shipping raw.
    thresholds = result["configuration"]["resolved_thresholds"]
    assert thresholds[CONF_OUTAGE_COUNT_THRESHOLD] == 9
    assert (
        thresholds[CONF_SHADOW_PRICE_MAX_THRESHOLD]
        == DEFAULT_SHADOW_PRICE_MAX_THRESHOLD
    )
    for key, default in THRESHOLD_DEFAULTS.items():
        if key not in (
            CONF_OUTAGE_COUNT_THRESHOLD,
            CONF_SHADOW_PRICE_MAX_THRESHOLD,
        ):
            assert thresholds[key] == default

    # The configured IESO pricing zone is reported alongside coordinator state.
    assert result["coordinator"]["zone"] == get_zone_from_location(SENSITIVE_LOCATION)

    # Per-feed last-updated stamps serialize as ISO strings.
    assert result["feeds"] == {
        "lmp": lmp_stamp.isoformat(),
        "predispatch": predisp_stamp.isoformat(),
    }
