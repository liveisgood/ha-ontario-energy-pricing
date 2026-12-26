"""Metadata declaration audit for sensor and binary_sensor entities.

These tests are independent of a real Home Assistant install: they assert
the declarative entity attributes (unit, state class, device class,
precision, icon, translation metadata and unique ids) that Home Assistant
uses when it registers the entities.
"""

from __future__ import annotations

import json
from pathlib import Path
from string import Formatter
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)

from custom_components.ontario_energy_pricing import binary_sensor, sensor
from custom_components.ontario_energy_pricing.const import (
    CONF_CHEAPEST_WINDOWS,
    DEFAULT_WINDOW_HOURS,
    DOMAIN,
)

COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent
    / "custom_components"
    / "ontario_energy_pricing"
)
STRINGS_JSON = COMPONENT_DIR / "strings.json"
EN_JSON = COMPONENT_DIR / "translations" / "en.json"

PRICE_UNIT = "¢/kWh"
CAD_PRICE_UNIT = "CAD/kWh"
PERCENT_UNIT = "%"
CARBON_INTENSITY_UNIT = "gCO2/kWh"
SHADOW_PRICE_UNIT = "$/MWh"
POWER_UNIT = "MW"
EXPECTED_DISPLAY_PRECISION = 2
CHEAPEST_WINDOW = {"name": "Pool Pump", "window_hours": 8}

SENSOR_SPECS = [
    {
        "key": "current_lmp",
        "cls": sensor.OntarioCurrentLMPSensor,
        "icon": "mdi:lightning-bolt",
        "unique_id": f"{DOMAIN}_current_lmp",
        "unit": PRICE_UNIT,
        "device_class": None,
        "precision": EXPECTED_DISPLAY_PRECISION,
    },
    {
        "key": "hour_average_lmp",
        "cls": sensor.OntarioHourAverageLMPSensor,
        "icon": "mdi:chart-line",
        "unique_id": f"{DOMAIN}_hour_average_lmp",
        "unit": PRICE_UNIT,
        "device_class": None,
        "precision": EXPECTED_DISPLAY_PRECISION,
    },
    {
        "key": "global_adjustment",
        "cls": sensor.OntarioGlobalAdjustmentSensor,
        "icon": "mdi:cash",
        "unique_id": f"{DOMAIN}_global_adjustment",
        "unit": PRICE_UNIT,
        "device_class": None,
        "precision": EXPECTED_DISPLAY_PRECISION,
    },
    {
        "key": "total_rate",
        "cls": sensor.OntarioTotalRateSensor,
        "icon": "mdi:scale-balance",
        "unique_id": f"{DOMAIN}_total_rate",
        "unit": PRICE_UNIT,
        "device_class": None,
        "precision": EXPECTED_DISPLAY_PRECISION,
    },
    {
        "key": "total_rate_cad_per_kwh",
        "cls": sensor.OntarioTotalRateCADSensor,
        "icon": "mdi:scale-balance",
        "unique_id": f"{DOMAIN}_total_rate_cad_per_kwh",
        "unit": CAD_PRICE_UNIT,
        "device_class": None,
        "precision": 4,
    },
    {
        "key": "forecast_today",
        "cls": sensor.OntarioForecastTodaySensor,
        "icon": "mdi:weather-sunny",
        "unique_id": f"{DOMAIN}_forecast_today",
        "unit": PRICE_UNIT,
        "device_class": None,
        "precision": EXPECTED_DISPLAY_PRECISION,
    },
    {
        "key": "forecast_tomorrow",
        "cls": sensor.OntarioForecastTomorrowSensor,
        "icon": "mdi:weather-partly-cloudy",
        "unique_id": f"{DOMAIN}_forecast_tomorrow",
        "unit": PRICE_UNIT,
        "device_class": None,
        "precision": EXPECTED_DISPLAY_PRECISION,
    },
    {
        "key": "renewable_percentage",
        "cls": sensor.OntarioRenewablePercentageSensor,
        "icon": "mdi:leaf",
        "unique_id": f"{DOMAIN}_renewable_percentage",
        "unit": PERCENT_UNIT,
        "device_class": None,
        "precision": 1,
    },
    {
        "key": "carbon_intensity",
        "cls": sensor.OntarioCarbonIntensitySensor,
        "icon": "mdi:molecule-co2",
        "unique_id": f"{DOMAIN}_carbon_intensity",
        "unit": CARBON_INTENSITY_UNIT,
        "device_class": None,
        "precision": 1,
    },
    {
        "key": "nuclear_generation",
        "cls": sensor.OntarioNuclearGenerationSensor,
        "icon": "mdi:atom",
        "unique_id": f"{DOMAIN}_nuclear_generation",
        "unit": POWER_UNIT,
        "device_class": None,
        "precision": 1,
    },
    {
        "key": "hydro_generation",
        "cls": sensor.OntarioHydroGenerationSensor,
        "icon": "mdi:water",
        "unique_id": f"{DOMAIN}_hydro_generation",
        "unit": POWER_UNIT,
        "device_class": None,
        "precision": 1,
    },
    {
        "key": "wind_generation",
        "cls": sensor.OntarioWindGenerationSensor,
        "icon": "mdi:wind",
        "unique_id": f"{DOMAIN}_wind_generation",
        "unit": POWER_UNIT,
        "device_class": None,
        "precision": 1,
    },
    {
        "key": "solar_generation",
        "cls": sensor.OntarioSolarGenerationSensor,
        "icon": "mdi:solar-power",
        "unique_id": f"{DOMAIN}_solar_generation",
        "unit": POWER_UNIT,
        "device_class": None,
        "precision": 1,
    },
    {
        "key": "gas_generation",
        "cls": sensor.OntarioGasGenerationSensor,
        "icon": "mdi:fire",
        "unique_id": f"{DOMAIN}_gas_generation",
        "unit": POWER_UNIT,
        "device_class": None,
        "precision": 1,
    },
    {
        "key": "biofuel_generation",
        "cls": sensor.OntarioBiofuelGenerationSensor,
        "icon": "mdi:sprout",
        "unique_id": f"{DOMAIN}_biofuel_generation",
        "unit": POWER_UNIT,
        "device_class": None,
        "precision": 1,
    },
    {
        "key": "other_generation",
        "cls": sensor.OntarioOtherGenerationSensor,
        "icon": "mdi:flash",
        "unique_id": f"{DOMAIN}_other_generation",
        "unit": POWER_UNIT,
        "device_class": None,
        "precision": 1,
    },
    {
        "key": "shadow_price_max",
        "cls": sensor.OntarioShadowPriceMaxSensor,
        "icon": "mdi:cash-multiple",
        "unique_id": f"{DOMAIN}_shadow_price_max",
        "unit": SHADOW_PRICE_UNIT,
        "device_class": None,
        "precision": 2,
    },
    {
        "key": "shadow_price_avg",
        "cls": sensor.OntarioShadowPriceAvgSensor,
        "icon": "mdi:chart-line-variant",
        "unique_id": f"{DOMAIN}_shadow_price_avg",
        "unit": SHADOW_PRICE_UNIT,
        "device_class": None,
        "precision": 2,
    },
    {
        "key": "binding_constraints",
        "cls": sensor.OntarioBindingConstraintsSensor,
        "icon": "mdi:transmission-tower",
        "unique_id": f"{DOMAIN}_binding_constraints",
        "unit": None,
        "device_class": None,
        "precision": 0,
    },
    {
        "key": "intertie_lmp",
        "cls": sensor.OntarioIntertieLMPSensor,
        "icon": "mdi:swap-horizontal",
        "unique_id": f"{DOMAIN}_intertie_lmp",
        "unit": SHADOW_PRICE_UNIT,
        "device_class": None,
        "precision": 2,
    },
    {
        "key": "total_demand",
        "cls": sensor.OntarioTotalDemandSensor,
        "icon": "mdi:gauge",
        "unique_id": f"{DOMAIN}_total_demand",
        "unit": POWER_UNIT,
        "device_class": SensorDeviceClass.POWER,
        "precision": 1,
    },
    {
        "key": "zonal_demand",
        "cls": sensor.OntarioZonalDemandSensor,
        "icon": "mdi:map-marker-radius",
        "unique_id": f"{DOMAIN}_zonal_demand",
        "unit": POWER_UNIT,
        "device_class": SensorDeviceClass.POWER,
        "precision": 1,
    },
    {
        "key": "outage_count",
        "cls": sensor.OntarioOutageCountSensor,
        "icon": "mdi:power-plug-off",
        "unique_id": f"{DOMAIN}_outage_count",
        "unit": None,
        "device_class": None,
        "precision": 0,
    },
]

# Device-class decisions: PROBLEM only where ON signals a problem/alert;
# opportunity/informational sensors stay None. The icon entry is the fixed
# class icon where one is declared; None means the icon is state-dependent.
BINARY_SPECS = [
    {
        "key": "cheapest_hours",
        "cls": binary_sensor.OntarioCheapestHoursBinarySensor,
        "device_class": None,
        "icon": "mdi:timer-outline",
        "unique_id": f"{DOMAIN}_cheapest_hours_Pool Pump",
    },
    {
        "key": "negative_price",
        "cls": binary_sensor.OntarioNegativePriceSensor,
        "device_class": None,
        "icon": None,
        "unique_id": f"{DOMAIN}_negative_price",
    },
    {
        "key": "grid_stressed",
        "cls": binary_sensor.OntarioGridStressedSensor,
        "device_class": BinarySensorDeviceClass.PROBLEM,
        "icon": None,
        "unique_id": f"{DOMAIN}_grid_stressed",
    },
    {
        "key": "outage_risk",
        "cls": binary_sensor.OntarioOutageRiskBinarySensor,
        "device_class": BinarySensorDeviceClass.PROBLEM,
        "icon": None,
        "unique_id": f"{DOMAIN}_outage_risk",
    },
    {
        "key": "congestion_pricing",
        "cls": binary_sensor.OntarioCongestionPricingBinarySensor,
        "device_class": BinarySensorDeviceClass.PROBLEM,
        "icon": None,
        "unique_id": f"{DOMAIN}_congestion_pricing",
    },
    {
        "key": "intertie_arbitrage",
        "cls": binary_sensor.OntarioIntertieArbitrageBinarySensor,
        "device_class": None,
        "icon": None,
        "unique_id": f"{DOMAIN}_intertie_arbitrage",
    },
    {
        "key": "demand_anomaly",
        "cls": binary_sensor.OntarioDemandAnomalyBinarySensor,
        "device_class": None,
        "icon": None,
        "unique_id": f"{DOMAIN}_demand_anomaly",
    },
]


def _make_coordinator() -> SimpleNamespace:
    """Minimal coordinator stub: no data, valid HA timezone."""
    hass = SimpleNamespace(config=SimpleNamespace(time_zone="America/Toronto"))
    return SimpleNamespace(
        data=None,
        hass=hass,
        last_update_success=True,
        zone="TORONTO",
    )


def _instantiate(spec: dict[str, Any]) -> Any:
    """Instantiate an entity class from its metadata spec."""
    coordinator = _make_coordinator()
    if spec["cls"] is binary_sensor.OntarioCheapestHoursBinarySensor:
        return spec["cls"](coordinator, dict(CHEAPEST_WINDOW))
    return spec["cls"](coordinator)


def _entity_attr(entity: Any, name: str) -> Any:
    """Read an Entity property, falling back to the _attr_ declaration."""
    if hasattr(type(entity), name):
        return getattr(entity, name)
    return getattr(entity, f"_attr_{name}", None)


def _template_placeholders(template: str) -> set[str]:
    """Return field names used by a translation template."""
    return {
        field_name
        for _, field_name, _, _ in Formatter().parse(template)
        if field_name is not None
    }


def _entity_translations(path: Path) -> dict[str, Any]:
    """Load the entity section of a translation file."""
    return json.loads(path.read_text(encoding="utf-8"))["entity"]


class TestSensorMetadata:
    """Declarations for every sensor entity class."""

    @pytest.mark.parametrize("spec", SENSOR_SPECS, ids=lambda spec: spec["key"])
    def test_platform_type(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        assert isinstance(entity, SensorEntity)
        assert not isinstance(entity, BinarySensorEntity)

    @pytest.mark.parametrize("spec", SENSOR_SPECS, ids=lambda spec: spec["key"])
    def test_unit_and_state_class(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        assert getattr(entity, "_attr_native_unit_of_measurement", None) == spec["unit"]
        assert entity.native_unit_of_measurement == spec["unit"]
        assert entity.state_class == SensorStateClass.MEASUREMENT

    @pytest.mark.parametrize("spec", SENSOR_SPECS, ids=lambda spec: spec["key"])
    def test_device_class(self, spec: dict[str, Any]) -> None:
        # ¢/kWh is not an ISO 4217 currency, and composite units such as
        # "$/MWh" or "gCO2/kWh" have no device class; only the MW demand and
        # MW zonal-demand sensors declare SensorDeviceClass.POWER.
        entity = _instantiate(spec)
        assert entity.device_class == spec["device_class"]
        assert getattr(entity, "_attr_device_class", None) == spec["device_class"]
        if spec["device_class"] is not None:
            assert isinstance(entity.device_class, SensorDeviceClass)

    @pytest.mark.parametrize("spec", SENSOR_SPECS, ids=lambda spec: spec["key"])
    def test_suggested_display_precision(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        precision = _entity_attr(entity, "suggested_display_precision")
        assert isinstance(precision, int)
        assert precision == spec["precision"]

    def test_price_sensors_keep_price_metadata(self) -> None:
        """The original six price/forecast sensors keep their ¢/kWh metadata."""
        price_keys = {
            "current_lmp",
            "hour_average_lmp",
            "global_adjustment",
            "total_rate",
            "forecast_today",
            "forecast_tomorrow",
        }
        for spec in SENSOR_SPECS:
            if spec["key"] not in price_keys:
                continue
            entity = _instantiate(spec)
            assert entity.native_unit_of_measurement == PRICE_UNIT
            assert entity.device_class is None
            assert (
                _entity_attr(entity, "suggested_display_precision")
                == EXPECTED_DISPLAY_PRECISION
            )

    def test_cad_total_rate_sensor_keeps_cad_metadata(self) -> None:
        """The CAD/kWh sibling is not one of the six cents-denominated sensors."""
        spec = next(
            spec for spec in SENSOR_SPECS if spec["key"] == "total_rate_cad_per_kwh"
        )
        entity = _instantiate(spec)
        assert entity.native_unit_of_measurement == CAD_PRICE_UNIT
        assert entity.device_class is None
        assert entity.state_class is SensorStateClass.MEASUREMENT

    @pytest.mark.parametrize("spec", SENSOR_SPECS, ids=lambda spec: spec["key"])
    def test_icon(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        assert isinstance(entity.icon, str) and entity.icon
        assert entity.icon == spec["icon"]

    @pytest.mark.parametrize("spec", SENSOR_SPECS, ids=lambda spec: spec["key"])
    def test_entity_identity_metadata(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        assert _entity_attr(entity, "has_entity_name") is True
        assert _entity_attr(entity, "translation_key") == spec["key"]
        assert _entity_attr(entity, "entity_category") is None
        assert _entity_attr(entity, "device_info") is None
        assert entity.unique_id == spec["unique_id"]

    def test_unique_ids_are_unique_and_stable(self) -> None:
        first = [_instantiate(spec).unique_id for spec in SENSOR_SPECS]
        second = [_instantiate(spec).unique_id for spec in SENSOR_SPECS]
        assert first == [spec["unique_id"] for spec in SENSOR_SPECS]
        assert len(set(first)) == len(SENSOR_SPECS)
        assert first == second


class TestBinarySensorMetadata:
    """Declarations for every binary sensor entity class."""

    @pytest.mark.parametrize("spec", BINARY_SPECS, ids=lambda spec: spec["key"])
    def test_platform_type(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        assert isinstance(entity, BinarySensorEntity)
        assert not isinstance(entity, SensorEntity)

    @pytest.mark.parametrize("spec", BINARY_SPECS, ids=lambda spec: spec["key"])
    def test_no_unit_or_state_class(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        for attribute in (
            "unit_of_measurement",
            "state_class",
            "_attr_native_unit_of_measurement",
            "_attr_state_class",
            "_attr_suggested_display_precision",
        ):
            assert getattr(entity, attribute, None) is None, attribute

    @pytest.mark.parametrize("spec", BINARY_SPECS, ids=lambda spec: spec["key"])
    def test_device_class(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        device_class = entity.device_class
        assert device_class == spec["device_class"]
        if device_class is not None:
            assert isinstance(device_class, BinarySensorDeviceClass)

    def test_device_class_semantics_by_entity(self) -> None:
        by_key = {spec["key"]: _instantiate(spec).device_class for spec in BINARY_SPECS}
        # PROBLEM is used only where ON means a problem/alert.
        assert {
            key
            for key, device_class in by_key.items()
            if device_class is BinarySensorDeviceClass.PROBLEM
        } == {"grid_stressed", "outage_risk", "congestion_pricing"}
        for key in (
            "cheapest_hours",
            "negative_price",
            "intertie_arbitrage",
            "demand_anomaly",
        ):
            assert by_key[key] is None, key
        for key, device_class in by_key.items():
            assert device_class is None or isinstance(
                device_class, BinarySensorDeviceClass
            ), key

    @pytest.mark.parametrize("spec", BINARY_SPECS, ids=lambda spec: spec["key"])
    def test_icon(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        icon = entity.icon
        assert isinstance(icon, str) and icon.startswith("mdi:")
        if spec["icon"] is not None:
            assert icon == spec["icon"]

    @pytest.mark.parametrize("spec", BINARY_SPECS, ids=lambda spec: spec["key"])
    def test_entity_identity_metadata(self, spec: dict[str, Any]) -> None:
        entity = _instantiate(spec)
        assert _entity_attr(entity, "has_entity_name") is True
        assert _entity_attr(entity, "translation_key") == spec["key"]
        assert _entity_attr(entity, "entity_category") is None
        assert _entity_attr(entity, "device_info") is None
        assert entity.unique_id == spec["unique_id"]

    def test_unique_ids_are_unique_and_stable(self) -> None:
        first = [_instantiate(spec).unique_id for spec in BINARY_SPECS]
        second = [_instantiate(spec).unique_id for spec in BINARY_SPECS]
        assert first == [spec["unique_id"] for spec in BINARY_SPECS]
        assert len(set(first)) == len(BINARY_SPECS)
        assert first == second

    def test_cheapest_hours_unique_ids_distinct_per_window(self) -> None:
        coordinator = _make_coordinator()
        pool = binary_sensor.OntarioCheapestHoursBinarySensor(
            coordinator, {"name": "Pool Pump", "window_hours": 8}
        )
        ev = binary_sensor.OntarioCheapestHoursBinarySensor(
            coordinator, {"name": "EV Charger", "window_hours": 4}
        )
        assert pool.unique_id != ev.unique_id
        assert pool.unique_id == f"{DOMAIN}_cheapest_hours_Pool Pump"
        assert ev.unique_id == f"{DOMAIN}_cheapest_hours_EV Charger"

    def test_cheapest_hours_placeholders_track_window_config(self) -> None:
        entity = binary_sensor.OntarioCheapestHoursBinarySensor(
            _make_coordinator(), {"name": "EV Charger", "window_hours": 4}
        )
        assert _entity_attr(entity, "translation_placeholders") == {
            "name": "EV Charger",
            "hours": "4",
        }
        defaulted = binary_sensor.OntarioCheapestHoursBinarySensor(
            _make_coordinator(), {"name": "Pool Pump"}
        )
        assert _entity_attr(defaulted, "translation_placeholders") == {
            "name": "Pool Pump",
            "hours": str(DEFAULT_WINDOW_HOURS),
        }


@pytest.mark.parametrize("json_path", [STRINGS_JSON, EN_JSON], ids=["strings", "en"])
class TestTranslationMetadata:
    """Translation names and placeholders for every entity class."""

    def test_sensor_translations(self, json_path: Path) -> None:
        entity_section = _entity_translations(json_path)["sensor"]
        assert set(entity_section) == {spec["key"] for spec in SENSOR_SPECS}
        for spec in SENSOR_SPECS:
            template = entity_section[spec["key"]]["name"]
            assert isinstance(template, str) and template.strip()
            entity = _instantiate(spec)
            provided = _entity_attr(entity, "translation_placeholders") or {}
            assert isinstance(provided, dict)
            assert all(isinstance(value, str) and value for value in provided.values())
            assert _template_placeholders(template) == set(provided), spec["key"]
            assert template.format(**provided).strip()

    def test_binary_sensor_translations(self, json_path: Path) -> None:
        entity_section = _entity_translations(json_path)["binary_sensor"]
        assert set(entity_section) == {spec["key"] for spec in BINARY_SPECS}
        for spec in BINARY_SPECS:
            template = entity_section[spec["key"]]["name"]
            assert isinstance(template, str) and template.strip()
            entity = _instantiate(spec)
            provided = _entity_attr(entity, "translation_placeholders") or {}
            assert isinstance(provided, dict)
            assert all(isinstance(value, str) and value for value in provided.values())
            assert _template_placeholders(template) == set(provided), spec["key"]
            rendered = template.format(**provided).strip()
            assert rendered
            if spec["key"] == "cheapest_hours":
                assert rendered == "Cheapest 8h (Pool Pump)"

    def test_total_rate_cad_translation_name(self, json_path: Path) -> None:
        """The CAD/kWh sibling has the documented user-facing name."""
        entity_section = _entity_translations(json_path)["sensor"]
        assert (
            entity_section["total_rate_cad_per_kwh"]["name"] == "Total Rate (CAD/kWh)"
        )

    def test_config_section_has_no_title(self, json_path: Path) -> None:
        """The config flow translation section must not define a title key."""
        data = json.loads(json_path.read_text(encoding="utf-8"))
        assert "title" not in data["config"]


class TestRegistration:
    """The setup entry points register every audited entity class."""

    @pytest.mark.asyncio
    async def test_sensor_setup_registers_all_entities(self) -> None:
        coordinator = _make_coordinator()
        entry = SimpleNamespace(
            entry_id="test_entry", data={}, runtime_data=coordinator
        )
        added: list[Any] = []
        await sensor.async_setup_entry(SimpleNamespace(), entry, added.extend)
        assert [type(entity) for entity in added] == [
            spec["cls"] for spec in SENSOR_SPECS
        ]

    @pytest.mark.asyncio
    async def test_binary_sensor_setup_registers_all_seven_entities(self) -> None:
        coordinator = _make_coordinator()
        entry = SimpleNamespace(
            runtime_data=coordinator,
            options={CONF_CHEAPEST_WINDOWS: [dict(CHEAPEST_WINDOW)]},
        )
        added: list[Any] = []
        await binary_sensor.async_setup_entry(SimpleNamespace(), entry, added.extend)
        assert [type(entity) for entity in added] == [
            spec["cls"] for spec in BINARY_SPECS
        ]
