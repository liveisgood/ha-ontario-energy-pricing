# Repository guide

This repository contains the Ontario Energy Pricing custom integration for Home Assistant. It reads public IESO data feeds for Ontario electricity prices, forecasts, and grid conditions.

`README.md` is the user-facing document. Keep it aligned with the code when entities, options, services, or feeds change.

## Working in DeepSeek Harness

In a DeepSeek Harness PTC session, `run_code` is the only top-level tool. Call the other tools from inside it, for example `await tools.read({ file_path: "..." })` or `await tools.apply_patch({ input: "..." })`.

Prefer `read`, `grep`, and `glob` over shell equivalents. Use `apply_patch` for multi-file or multi-region edits. Give `bash` both a `description` and a `command` every time.

Delegates and teammates do not run git. The lead owns staging, commits, and final verification. If a team is used, keep write scopes disjoint and agree on which files each member owns before editing.

## Clean tree rules

- Never commit `__pycache__`, `.pyc`, `.pytest_cache`, or `.ruff_cache` contents.
- Set `PYTHONDONTWRITEBYTECODE=1` for local Python commands.
- Do not vendor test stubs or local virtual environments into the repository.
- Keep `strings.json` and `translations/en.json` in sync when changing user-facing text.

## Tests

The full test environment needs the packages in `tests/requirements-test.txt`:

```bash
pip install -r tests/requirements-test.txt
ruff check .
ruff format --check .
PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/ -q
```

Expected baseline on the current code in the full test environment: 409 passed, 0 failed, 0 errors. `tests/requirements-test.txt` pins `pycares<4.9` because 4.9+ starts a background channel-shutdown thread that the pytest-homeassistant cleanup check flags. The same suite and Ruff checks run in `.github/workflows/tests.yml` on Python 3.12. Ruff is pinned in `tests/requirements-test.txt` so CI uses a known ruleset.

The old minimal Home Assistant stub outside the repository is no longer sufficient to collect or run the full suite: `tests/test_config_flow.py` imports real-HA `InvalidData` and needs the `hass` fixture, and the sensor metadata tests use `native_unit_of_measurement`. Do not add fake fixtures to make flow tests pass. Report the exact command and result; do not claim a passing suite when errors remain. `mypy.ini` exists, but a local mypy run is only valid if mypy is actually installed and you ran it.

## Code conventions

- The sensor metadata matrix in `tests/test_entity_metadata.py` must be updated whenever sensor or binary sensor metadata changes.
- Price sensors use `¢/kWh` with the measurement state class and no device class.
- Grid-condition sensors subclass `OntarioGridDataSensor` rather than the price base class and declare their own unit, display precision, icon, and optional device class. Only the MW demand and outage-capacity sensors use `SensorDeviceClass.POWER`.
- Binary sensors use `BinarySensorDeviceClass.PROBLEM` only for genuine problem alerts.
- Binary sensors currently override `name` with literal English text to keep entity IDs stable. Do not remove those overrides casually; it needs an entity registry migration first, and `quality_scale.yaml` records this as an open item.
- Sensor unique IDs use their `translation_key`. Cheapest-hours binary sensors include the configured window name in their unique ID.
- Preserve timezone-aware delivery-hour and data-staleness behaviour when touching the coordinator or feed clients.
- Each IESO feed client lives in its own `ieso_*.py` module. The coordinator owns polling and shared state.
- Keep `custom_components/ontario_energy_pricing/quality_scale.yaml` honest. Do not mark a quality rule done when the implementation does not meet it.

## Product constraints

- There is no reserve feed. Fuel mix, carbon, shadow prices, intertie prices, demand, and outage data are exposed as standalone grid-condition sensors and also feed the advisory binary sensors.
- The advisory binary-sensor thresholds are configurable through the options flow. `const.py` `THRESHOLD_DEFAULTS` and `THRESHOLD_BOUNDS` are the source of truth: every option needs a label in both `strings.json` and `translations/en.json` and is checked by `tests/test_translations.py`.
- There is no dedicated price-threshold binary sensor; users combine `sensor.current_lmp` or `sensor.total_rate` with a `numeric_state` trigger.
- The integration is a single config entry. One location maps to one IESO zone.
- The total rate includes LMP, Global Adjustment, and the configured admin fee only. Taxes, delivery, and other bill charges are excluded.
- Cheapest-hours sensors select the next-N cheapest hours across today's predispatch and tomorrow's day-ahead forecast, timezone-aware against Home Assistant's configured timezone, skipping elapsed hours. They expose `selected_hours`, `cheapest_windows`, and `next_window_start`/`next_window_end` attributes and update when either forecast updates. Unique IDs stay `ontario_energy_pricing_cheapest_hours_{name}` with literal English names.
