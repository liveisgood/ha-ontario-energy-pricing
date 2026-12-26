# Ontario Energy Pricing

Track Ontario wholesale electricity prices in Home Assistant using the public data feeds published by IESO (the Independent Electricity System Operator). No API key is needed.

The integration started as a small way to run a pool pump during Ontario's cheapest hours. It now provides current prices, forecasts, and a few advisory sensors that are useful for scheduling flexible loads like EV charging, pool pumps, and heating or cooling.

LMP (Locational Marginal Price) replaced HOEP on 1 May 2025 under Ontario's Market Renewal Program. This integration follows the LMP market.

## What you get

- Current LMP, hourly average LMP, Global Adjustment, and a combined total rate in ¢/kWh, plus a CAD/kWh total-rate sibling for the Home Assistant Energy Dashboard
- A location-to-IESO-zone mapping for cities across Ontario
- Today's predispatch price forecast and tomorrow's day-ahead forecast
- Grid-condition sensors for renewable generation share, carbon intensity, constraint shadow prices, binding constraints, intertie LMP, total and zonal demand, and outage count
- Binary sensors that switch on during the next-N cheapest hours across today's and tomorrow's forecasts
- Advisory binary sensors for negative prices, grid stress, transmission outages, congestion, intertie spreads, and unusual demand
- Configurable advisory thresholds for the grid-stress, congestion, intertie-arbitrage, and demand-anomaly signals
- Local polling with no cloud account and no API key

## Requirements

- Home Assistant 2026.1 or newer
- Internet access to the public IESO report endpoints
- One integration entry per Home Assistant instance (the integration is configured as a single entry)

## Installation

### HACS

1. Open HACS, then **Integrations**.
2. Open the menu and choose **Custom repositories**.
3. Add `https://github.com/liveisgood/ha-ontario-energy-pricing` as an Integration repository.
4. Install **Ontario Energy Pricing**.
5. Restart Home Assistant.

### Manual

Copy `custom_components/ontario_energy_pricing/` into your Home Assistant `config/custom_components/` directory, then restart Home Assistant.

## Configuration

1. Go to **Settings > Devices & services**.
2. Choose **Add integration** and search for **Ontario Energy Pricing**.
3. Pick the municipality closest to you from the location list. The integration maps it to an IESO pricing zone.
4. Enter the admin fee from your retailer bill in ¢/kWh. It must be zero or greater. Zero is fine if you do not want to include a retailer fee in the total rate.
5. Continue through the optional cheapest-hours step. You can add one window per load, or skip it and add windows later.

The total rate sensor calculates LMP + Global Adjustment + your admin fee. It does not include HST, delivery charges, or other line items from your bill.

Use **Configure** on the integration card to change the location, admin fee, cheapest-hours windows, or advisory thresholds. The **Reconfigure** button also edits the location and admin fee. Saving changes reloads the integration.

### Advisory thresholds

The **Configure** flow also exposes the thresholds behind the advisory binary sensors. A value left at its default keeps the original behaviour. The form rejects out-of-range values, and a missing or invalid stored value falls back to the default.

| Option | Default | Range | Affects |
| --- | --- | --- | --- |
| Outage Count Threshold | 5 | 0-100 | Grid Stressed |
| Average Shadow Price Threshold | 10 $/MWh | 0-1000 $/MWh | Grid Stressed, Congestion Pricing |
| Maximum Shadow Price Threshold | 20 $/MWh | 0-1000 $/MWh | Congestion Pricing |
| Binding Constraints Threshold | 3 | 0-100 | Congestion Pricing |
| Arbitrage Spread Threshold | 15 $/MWh | 0-500 $/MWh | Grid Stressed, Intertie Arbitrage Opportunity |
| Demand Anomaly Threshold | 20% | 0-500% | Demand Anomaly |
| Demand History Size | 27 intervals | 5-288 intervals | Demand Anomaly |

Defaults and ranges live in `const.py` as the `DEFAULT_*` constants, the `THRESHOLD_DEFAULTS` map, and the `THRESHOLD_BOUNDS` map. Demand history size is the number of 5-minute intervals retained for the rolling median; 27 intervals is about two hours.

## Sensors

Sensor entity IDs below are the IDs you get on a fresh install. Older installs can keep IDs with an `ontario_energy_pricing_` prefix. Check **Developer tools > States** if an ID does not match.

| Entity ID | Name | What it reports |
| --- | --- | --- |
| `sensor.current_lmp` | Current LMP | Latest zonal LMP in ¢/kWh. Attributes include `lmp_mwh`, `delivery_hour`, `delivery_date`, and `trade_month`. |
| `sensor.hour_average_lmp` | Hour Average LMP | Average LMP for the current delivery hour. |
| `sensor.global_adjustment` | Global Adjustment | Current trade-month Global Adjustment in ¢/kWh. Attribute: `trade_month`. |
| `sensor.total_rate` | Total Rate | LMP + Global Adjustment + admin fee in ¢/kWh. Attributes: `lmp_rate`, `ga_rate`, `admin_fee`. |
| `sensor.total_rate_cad_kwh` | Total Rate (CAD/kWh) | The same total rate in CAD/kWh (`total_rate` divided by 100), for the Home Assistant Energy Dashboard. |
| `sensor.forecast_today` | Forecast Today | Average predispatch price for today in ¢/kWh. Attributes include minimum and maximum price hours, the cheapest 4, 8, and 16 hours, and the per-hour prices in `hourly_prices`. |
| `sensor.forecast_tomorrow` | Forecast Tomorrow | Average day-ahead price for tomorrow in ¢/kWh. Attributes follow the same shape as today's forecast. |

All price sensors use the measurement state class and deliberately have no device class: Home Assistant has no suitable energy-price device class, and `¢/kWh` is not an ISO 4217 currency. The ¢/kWh sensors use two decimal places; the CAD/kWh sibling uses four decimal places to keep cent-level resolution (0.0001 CAD/kWh = 0.01 ¢/kWh).

### Energy Dashboard

Select `sensor.total_rate_cad_kwh` as the **Entity with current price** for your electricity grid source. It reports CAD/kWh with the measurement state class and no device class, which the Energy Dashboard accepts as an energy-price unit. Do not use `sensor.total_rate` there: its numeric value is in cents, and the Energy Dashboard reads the value as currency per kWh, which makes calculated costs 100 times too high.

### Grid-condition sensors

These sensors expose the supplementary IESO feeds that also drive the advisory binary sensors. Entity IDs are the IDs you get on a fresh install.

| Entity ID | Name | What it reports |
| --- | --- | --- |
| `sensor.renewable_percentage` | Renewable Percentage | Zero-carbon share of current generator output in %. Attributes: `renewable_mw`, `total_mw`, `gas_mw`, `timestamp`. |
| `sensor.carbon_intensity` | Carbon Intensity | Estimated grid carbon intensity from the fuel mix in gCO2/kWh. Attributes: `gas_mw`, `total_mw`, `timestamp`. |
| `sensor.<fuel>_generation` | Nuclear, Hydro, Wind, Solar, Gas, Biofuel, Other Generation | Current generation output for one fuel type in MW (`<fuel>` is one of nuclear, hydro, wind, solar, gas, biofuel, other). Attributes: `share_percent`, `total_mw`, `timestamp`. |
| `sensor.shadow_price_max` | Shadow Price Max | Highest constraint shadow price across constraints and intervals in $/MWh. Attributes: `constraint_count`, `binding_constraint_count`, `binding_interval_count`. |
| `sensor.shadow_price_avg` | Shadow Price Avg | Mean constraint shadow price across constraints and intervals in $/MWh. Attributes: `interval_count`, `constraint_count`. |
| `sensor.binding_constraints` | Binding Constraints | Number of distinct constraints with a positive shadow price. Attributes: `binding_constraint_names`, `binding_interval_count`, `constraint_count`. |
| `sensor.intertie_lmp` | Intertie LMP | Mean of each intertie point's latest LMP in $/MWh. Attributes include `latest_prices`, `intertie_points`, `intertie_lmp_max`, `intertie_lmp_min`, `intertie_lmp_spread`, `delivery_date`, and `delivery_hour`. |
| `sensor.total_demand` | Total Demand | Total Ontario demand summed across IESO zones in MW. Attributes: `zone_count`, `demand_by_zone`, `interval_timestamp`. |
| `sensor.zonal_demand` | Zonal Demand | Latest demand for the configured zone in MW. Attributes: `zone`, `interval_timestamp`; falls back to `available_zones` when the zone is missing from the feed. |
| `sensor.outage_count` | Outage Count | Number of active IESO transmission outages. Attributes: `total_outages`, `zone`, `zone_outage_count`. |

The grid-condition sensors declare their own units and display precision: %, gCO2/kWh, $/MWh, MW, or a unitless count. `total_demand` and `zonal_demand` use the `power` device class; the other grid-condition sensors have no device class.

## Binary sensors

| Entity ID | Default name | Turns on when |
| --- | --- | --- |
| `binary_sensor.cheapest_hours_<name>` | Cheapest Hours: `<name>` | The current hour is one of the configured next-N cheapest upcoming hours across today's predispatch and tomorrow's day-ahead forecasts, skipping hours that have already elapsed. |
| `binary_sensor.negative_price` | Negative Price | Current LMP is below zero. |
| `binary_sensor.grid_stressed_high_prices_likely` | Grid Stressed (High Prices Likely) | A combination of renewable share, carbon intensity, price-trend, or configured outage-count, shadow-price, or intertie-spread signals suggests tight supply. |
| `binary_sensor.transmission_outage_risk` | Transmission Outage Risk | Transmission limits or internal zonal constraints indicate an elevated outage risk. Intertie constraints are reported in attributes but do not turn this sensor on by themselves. |
| `binary_sensor.congestion_pricing` | Congestion Pricing | Shadow prices exceed the configured average or maximum threshold, or binding constraints exceed their configured threshold. |
| `binary_sensor.intertie_arbitrage_opportunity` | Intertie Arbitrage Opportunity | The intertie price spread exceeds the configured arbitrage spread threshold. |
| `binary_sensor.demand_anomaly` | Demand Anomaly | Total Ontario demand rises more than the configured percentage above its rolling median. It starts comparing after five 5-minute intervals and uses the configured history size (default 27 intervals, about two hours). |

Cheapest-hours sensors are created from the window name. For example, a window called `Pool Pump` normally gets `binary_sensor.cheapest_hours_pool_pump`. A name already in use is rejected.

> [!NOTE]
> Sensor names are translated through Home Assistant's translation files. Binary sensor names are still literal English text (for example, `Cheapest Hours: Pool Pump`) because changing them would change existing entity IDs. If you use a non-English interface, binary sensor names will remain in English until a future registry migration.

The advisory binary sensors are heuristics based on live market data. They are useful signals for automations, not predictions or guarantees. Each sensor exposes its inputs in attributes so you can inspect why it is on. The thresholds behind Grid Stressed, Congestion Pricing, Intertie Arbitrage Opportunity, and Demand Anomaly are configurable in the options flow; see [Advisory thresholds](#advisory-thresholds).

## Cheapest hours windows

A cheapest-hours window is a named load and a number of hours between 1 and 24. The default is 3 hours.

- Add a window from the initial setup flow or from **Configure** on the integration card.
- Window names must be unique.
- The sensor rolls forward continuously: it picks the next-N cheapest hours across today's predispatch and tomorrow's day-ahead forecast, skips hours that have already elapsed in Home Assistant's timezone, and turns on while the current hour is in that set.
- A day-ahead report whose delivery date is not local tomorrow is ignored until it is fresh; the sensor stays unknown only while today's forecast itself is missing or stale.
- Attributes expose the selection: `selected_hours` (delivery date, hour, and price per selected hour), `cheapest_windows`, and `next_window_start` / `next_window_end` for the upcoming window.
- When either forecast updates, the selected hours can move. The sensor follows the latest forecast rather than locking in a morning selection.

There is no dedicated price-threshold binary sensor. Use `sensor.current_lmp` or `sensor.total_rate` with a `numeric_state` trigger when you want to switch at a specific price.

## Automation examples

This example runs a pool pump while its cheapest-hours sensor is on. It uses current Home Assistant trigger and service syntax.

```yaml
alias: Run pool pump in cheapest hours
trigger:
  - platform: state
    entity_id: binary_sensor.cheapest_hours_pool_pump
    to: "on"
action:
  - service: switch.turn_on
    target:
      entity_id: switch.pool_pump
```

Turn it off when the window ends with a second automation using `to: "off"` and `switch.turn_off`.

This example starts a charger when the total rate drops below 5 ¢/kWh:

```yaml
alias: Start EV charger below price threshold
trigger:
  - platform: numeric_state
    entity_id: sensor.total_rate
    below: 5
action:
  - service: switch.turn_on
    target:
      entity_id: switch.ev_charger
```

Pick a threshold that makes sense for your bill. The total rate is based on wholesale components plus the admin fee you entered, so it is not a complete delivered price.

## Data sources and refresh

All data comes from public IESO report files. There is no reserve feed and no standalone fuel-mix entity. Renewable generation share and carbon intensity come from the near-real-time GenOutputCapability feed, which is rewritten roughly hourly with the current day's completed delivery hours: the fuel sensors reflect the latest completed delivery hour, typically 15-75 minutes old, not yesterday's completed day. Shadow prices, intertie prices, demand, and outage data feed both the standalone grid-condition sensors and the advisory binary sensors.

| IESO feed | Used for | Update behaviour |
| --- | --- | --- |
| Realtime Ontario Zonal Price | Current LMP, hourly average LMP | Polled about every 4.5 minutes |
| Global Adjustment | Monthly Global Adjustment | Changes monthly |
| Predispatch | Today's forecast and cheapest-hours windows | Updated hourly |
| Day-ahead | Tomorrow's forecast | Updated hourly |
| GenOutputCapability | Per-fuel generation (MW), Renewable Percentage, Carbon Intensity, and grid-stress signals | Updated hourly; the live file (no date in its filename) carries the current day's per-generator actual output (`EnergyMW`) plus available capacity (`AvailCapacity`) for completed delivery hours, so fuel sensors reflect the latest completed hour, typically 15-75 min old. Dated `YYYYMMDD` archive files retain about 90 days of per-generator detail. |
| Shadow prices | Shadow Price Max, Shadow Price Avg, Binding Constraints, congestion, and grid stress | Polled with the coordinator |
| Transmission outages | Outage Count, transmission outage risk, and grid stress | Polled with the coordinator |
| Transmission limits | Transmission outage risk | Polled with the coordinator |
| Intertie LMP | Intertie LMP, intertie arbitrage, and grid stress | Polled with the coordinator |
| Zonal demand | Total Demand, Zonal Demand, and demand anomaly | Polled with the coordinator |

The coordinator schedules the polling and keeps the entities on one shared update. Transient feed failures are retried. If a supplementary feed still fails, its dependent sensors keep the last known value instead of flapping. If the required LMP or Global Adjustment feed fails after a successful refresh, the coordinator keeps the previous data for up to three refreshes before the entities become unavailable.

## Service

`ontario_energy_pricing.refresh` requests an immediate refresh from IESO. It takes no fields. You can call it from **Developer tools > Actions** or from an automation. Because the integration allows only one entry, the service refreshes that entry's coordinator.

## Troubleshooting

### Entities are unavailable after setup

The first refresh has to reach IESO. If Home Assistant cannot connect, the config entry waits for Home Assistant to retry and the entities stay unavailable in the meantime. Check the Home Assistant log for IESO connection or XML parsing errors, then verify that Home Assistant can reach `reports-public.ieso.ca`.

### Global Adjustment shows unknown

The Global Adjustment feed is monthly and can be missing or delayed around a trade-month change. The sensor stays unknown until a valid value is parsed.

### Forecast sensors show unknown

The predispatch and day-ahead feeds are occasionally late or unavailable. The forecast sensors return unknown when their feed has no usable data, and the cheapest-hours sensors cannot select hours until today's forecast is available.

### A negative price sensor is on, but the total rate is positive

Negative LMP is possible. Global Adjustment and your admin fee are added to LMP in the total rate, so the total can stay above zero while LMP is negative.

### An entity ID is different from the table

Entity IDs can differ on existing installs, especially if they were created by an earlier version. Search for the entity's name in **Developer tools > States** and use the ID shown there in your automations. Renaming or re-adding a window can also create a new entity ID.

### A cheapest-hours sensor is missing

Open the integration's **Configure** flow and check that the window still exists. Windows are stored in the config entry options. If you remove a window, its binary sensor is not recreated by the integration; remove the stale entity from the entity registry if you no longer need it.

### Names are in English

Sensor display names use translations, but binary sensor names are literal English strings in this release. See the note in the binary sensors section.

## Known limitations

- The integration reports wholesale price components, not a full electricity bill. HST, delivery, and other charges are out of scope.
- One config entry and one location per Home Assistant instance.
- The advisory binary sensors ship with thresholds tuned for Ontario conditions. You can change them in the options flow, but the signals remain heuristics and should not be treated as operational advice.
- There is no reserve feed; reserve margin and reserve prices are not part of this integration.
- Demand anomaly detection needs a warm-up period after Home Assistant starts.
- IESO can change report formats or URLs. A feed change can break parsing until the integration is updated.
- Binary sensor names are kept in English for entity-ID compatibility.

## Removal

1. Go to **Settings > Devices & services**, open **Ontario Energy Pricing**, and delete the integration.
2. If you installed it manually, delete `custom_components/ontario_energy_pricing/`.
3. If you installed it through HACS, uninstall it from HACS and restart Home Assistant.

## Development

The integration lives in `custom_components/ontario_energy_pricing/`:

- `config_flow.py` handles setup, reconfiguration, and the options flow
- `coordinator.py` polls IESO and computes the sensor values
- `const.py` defines defaults, the zone mapping, and the threshold defaults and bounds
- `sensor.py` and `binary_sensor.py` define the entities
- `ieso_*.py` files contain one client per IESO feed
- `models.py` holds the data models used by the coordinator and clients
- `diagnostics.py` provides config-entry diagnostics
- `strings.json` and `translations/en.json` hold the user-facing text
- `tests/` contains the test suite

Run the tests and lint checks in a Home Assistant test environment with the test requirements installed:

```bash
pip install -r tests/requirements-test.txt
ruff check .
ruff format --check .
PYTHONDONTWRITEBYTECODE=1 python -m pytest tests/ -q
```

The config-flow tests need Home Assistant's own test fixtures, so install the full test requirements rather than running them against a stub. Agent-facing conventions for this repository, including the DeepSeek Harness baseline and verification commands, are in [AGENTS.md](AGENTS.md).
