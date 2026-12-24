"""Tests aligning entity translation keys in code with translation files."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from custom_components.ontario_energy_pricing.const import THRESHOLD_DEFAULTS

COMPONENT_DIR = (
    Path(__file__).resolve().parent.parent / "custom_components" / "ontario_energy_pricing"
)
SENSOR_PY = COMPONENT_DIR / "sensor.py"
BINARY_SENSOR_PY = COMPONENT_DIR / "binary_sensor.py"
STRINGS_JSON = COMPONENT_DIR / "strings.json"
EN_JSON = COMPONENT_DIR / "translations" / "en.json"

EXPECTED_SENSOR_KEYS = {
    "current_lmp",
    "hour_average_lmp",
    "global_adjustment",
    "total_rate",
    "forecast_today",
    "forecast_tomorrow",
    "renewable_percentage",
    "carbon_intensity",
    "shadow_price_max",
    "shadow_price_avg",
    "binding_constraints",
    "intertie_lmp",
    "total_demand",
    "zonal_demand",
    "outage_count",
    "outage_capacity_impact",
}

EXPECTED_BINARY_SENSOR_KEYS = {
    "cheapest_hours",
    "negative_price",
    "grid_stressed",
    "outage_risk",
    "congestion_pricing",
    "intertie_arbitrage",
    "demand_anomaly",
}

STALE_KEYS = {"price_below", "price_above", "price_negative"}

# Every field shown in the options flow init step must have a label. The
# threshold keys come from const.py so a new configurable threshold cannot be
# added without its options-flow label.
EXPECTED_OPTIONS_INIT_FIELD_KEYS = {
    "admin_fee",
    "location",
    "add_window",
    "remove_window",
} | set(THRESHOLD_DEFAULTS)


def _literal_str(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _extract_translation_keys(py_path: Path) -> set[str]:
    """Collect translation keys from AST: literal _attr_translation_key and super().__init__ key arg."""
    tree = ast.parse(py_path.read_text(encoding="utf-8"))
    keys: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Attribute)
                    and target.attr == "_attr_translation_key"
                ):
                    key = _literal_str(node.value)
                    if key is not None:
                        keys.add(key)
        elif isinstance(node, ast.Call):
            func = node.func
            if (
                isinstance(func, ast.Attribute)
                and func.attr == "__init__"
                and isinstance(func.value, ast.Call)
                and isinstance(func.value.func, ast.Name)
                and func.value.func.id == "super"
                and len(node.args) >= 2
            ):
                key = _literal_str(node.args[1])
                if key is not None:
                    keys.add(key)
    return keys


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


SENSOR_KEYS = _extract_translation_keys(SENSOR_PY)
BINARY_SENSOR_KEYS = _extract_translation_keys(BINARY_SENSOR_PY)


class TestTranslationKeysInCode:
    """Verify the translation keys present in entity code."""

    def test_sensor_keys_match_expected(self) -> None:
        assert SENSOR_KEYS == EXPECTED_SENSOR_KEYS

    def test_binary_sensor_keys_match_expected(self) -> None:
        assert BINARY_SENSOR_KEYS == EXPECTED_BINARY_SENSOR_KEYS


@pytest.mark.parametrize("json_path", [STRINGS_JSON, EN_JSON], ids=["strings", "en"])
class TestTranslationsMatchCode:
    """Every translation key used by entity code has a name entry in both files."""

    def test_json_is_valid(self, json_path: Path) -> None:
        data = _load_json(json_path)
        assert isinstance(data, dict)

    def test_sensor_keys_have_names(self, json_path: Path) -> None:
        entity = _load_json(json_path).get("entity", {}).get("sensor", {})
        missing = sorted(k for k in SENSOR_KEYS if k not in entity)
        assert not missing, f"{json_path.name} missing sensor keys: {missing}"
        for key in SENSOR_KEYS:
            name = entity[key].get("name")
            assert isinstance(name, str) and name.strip(), f"empty name for sensor.{key}"

    def test_binary_sensor_keys_have_names(self, json_path: Path) -> None:
        entity = _load_json(json_path).get("entity", {}).get("binary_sensor", {})
        missing = sorted(k for k in BINARY_SENSOR_KEYS if k not in entity)
        assert not missing, f"{json_path.name} missing binary_sensor keys: {missing}"
        for key in BINARY_SENSOR_KEYS:
            name = entity[key].get("name")
            assert isinstance(name, str) and name.strip(), (
                f"empty name for binary_sensor.{key}"
            )

    def test_no_stale_entity_keys(self, json_path: Path) -> None:
        entity = _load_json(json_path).get("entity", {})
        all_keys = set(entity.get("sensor", {})) | set(entity.get("binary_sensor", {}))
        stale = sorted(all_keys & STALE_KEYS)
        assert not stale, f"{json_path.name} still has stale keys: {stale}"


def test_strings_and_en_entity_sections_match() -> None:
    strings_entity = _load_json(STRINGS_JSON).get("entity", {})
    en_entity = _load_json(EN_JSON).get("entity", {})
    assert strings_entity == en_entity


@pytest.mark.parametrize("json_path", [STRINGS_JSON, EN_JSON], ids=["strings", "en"])
def test_options_init_labels_present(json_path: Path) -> None:
    data = (
        _load_json(json_path)
        .get("options", {})
        .get("step", {})
        .get("init", {})
        .get("data", {})
    )
    missing = sorted(k for k in EXPECTED_OPTIONS_INIT_FIELD_KEYS if k not in data)
    assert not missing, f"{json_path.name} missing options labels: {missing}"
    for key in sorted(EXPECTED_OPTIONS_INIT_FIELD_KEYS):
        label = data[key]
        assert isinstance(label, str) and label.strip(), (
            f"empty options label for {key}"
        )


def test_strings_and_en_files_match() -> None:
    assert _load_json(STRINGS_JSON) == _load_json(EN_JSON)
