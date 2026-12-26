"""Diagnostics support for Ontario Energy Pricing."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import resolve_thresholds

# ``async_redact_data`` moved between HA versions: historically in
# ``homeassistant.helpers.diagnostics``, relocated to
# ``homeassistant.helpers.redact`` in newer HA (2026.x). Support both so the
# integration loads regardless of the HA version running in production.
try:  # pragma: no cover - depends on HA version
    from homeassistant.helpers.redact import async_redact_data
except ImportError:  # pragma: no cover - older HA
    from homeassistant.helpers.diagnostics import (  # type: ignore[import-not-found,no-redef]
        async_redact_data,
    )

if TYPE_CHECKING:  # pragma: no cover - typing-only import
    from .coordinator import OntarioEnergyPricingCoordinator

# Redact user's location for privacy
TO_REDACT: Final = {"location"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    coordinator: OntarioEnergyPricingCoordinator = entry.runtime_data

    diagnostics: dict[str, Any] = {
        "entry": {
            "entry_id": entry.entry_id,
            "domain": entry.domain,
            "version": entry.version,
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            # Effective user options (advisory thresholds, admin fee, windows);
            # the location stays redacted like entry data.
            "options": async_redact_data(dict(entry.options or {}), TO_REDACT),
        },
        "coordinator": {
            "last_update_success": coordinator.last_update_success,
            "update_interval": str(coordinator.update_interval),
            "zone": coordinator.zone,
        },
        "configuration": {
            # Resolved advisory thresholds actually in effect (options merged
            # with backward-compatible defaults, same resolver as __init__.py).
            "resolved_thresholds": resolve_thresholds(entry.options),
        },
    }

    if coordinator.data:
        data = coordinator.data
        diagnostics["data"] = {
            "current_lmp_kwh": data.current_lmp_kwh,
            "hour_average_lmp_kwh": data.hour_average_lmp_kwh,
            "global_adjustment": data.global_adjustment,
            "total_rate": data.total_rate,
            "admin_fee": data.admin_fee,
            "delivery_date": data.delivery_date,
            "delivery_hour": data.delivery_hour,
            "trade_month": data.trade_month,
            "interval_count": len(data.intervals),
        }
    else:
        diagnostics["data"] = None

    # Per-feed last successful-fetch stamps (UTC datetimes on the snapshot)
    # serialized as ISO-8601 strings; feeds that never succeeded are absent.
    feed_stamps: dict[str, str] = {}
    if coordinator.data:
        stamps = getattr(coordinator.data, "feed_last_updated", None) or {}
        feed_stamps = {feed: stamp.isoformat() for feed, stamp in stamps.items()}
    diagnostics["feeds"] = feed_stamps

    return diagnostics
