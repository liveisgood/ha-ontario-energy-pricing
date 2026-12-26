"""Unit tests for const.py - location to zone mapping."""

import logging

logging.basicConfig(level=logging.WARNING)

# Load the const module directly
with open("custom_components/ontario_energy_pricing/const.py", "r") as f:
    code = f.read()

namespace = {"logging": logging}
exec(code, namespace)  # noqa: S102 - load module source without package imports

get_zone_from_location = namespace["get_zone_from_location"]
LOCATION_TO_ZONE = namespace["LOCATION_TO_ZONE"]
LOCATION_OPTIONS = namespace["LOCATION_OPTIONS"]


def test_known_locations_map_to_correct_zone():
    """Test that known Ontario cities map to their correct IESO zones."""
    test_cases = {
        # TORONTO zone
        "oakville": "TORONTO",
        "oakville, ontario": "TORONTO",
        "Oakville, Ontario": "TORONTO",
        "toronto": "TORONTO",
        "Toronto": "TORONTO",
        "mississauga": "TORONTO",
        "brampton": "TORONTO",
        "markham": "TORONTO",
        "vaughan": "TORONTO",
        "richmond hill": "TORONTO",
        "ajax": "TORONTO",
        "pickering": "TORONTO",
        "whitby": "TORONTO",
        "oshawa": "TORONTO",
        "burlington": "TORONTO",
        "hamilton": "TORONTO",
        "caledon": "TORONTO",
        "king": "TORONTO",
        "aurora": "TORONTO",
        "newmarket": "TORONTO",
        "east guilimbury": "TORONTO",
        "georgina": "TORONTO",
        # OTTAWA zone
        "ottawa": "OTTAWA",
        "kanata": "OTTAWA",
        "orleans": "OTTAWA",
        "nepean": "OTTAWA",
        "barrhaven": "OTTAWA",
        "stittsville": "OTTAWA",
        # NIAGARA zone
        "niagara falls": "NIAGARA",
        "st. catharines": "NIAGARA",
        "welland": "NIAGARA",
        "fort erie": "NIAGARA",
        "niagara-on-the-lake": "NIAGARA",
        "grimsby": "NIAGARA",
        # SOUTHWEST zone
        "london": "SOUTHWEST",
        "London": "SOUTHWEST",
        "kitchener": "SOUTHWEST",
        "waterloo": "SOUTHWEST",
        "cambridge": "SOUTHWEST",
        "guelph": "SOUTHWEST",
        "windsor": "SOUTHWEST",
        "sarnia": "SOUTHWEST",
        "stratford": "SOUTHWEST",
        "woodstock": "SOUTHWEST",
        "chatham": "SOUTHWEST",
        "leamington": "SOUTHWEST",
        # EAST zone
        "kingston": "EAST",
        "belleville": "EAST",
        "peterborough": "EAST",
        "cobourg": "EAST",
        "port hope": "EAST",
        "brockville": "EAST",
        "cornwall": "EAST",
        # ESSA zone
        "barrie": "ESSA",
        "orillia": "ESSA",
        "midland": "ESSA",
        "collingwood": "ESSA",
        "wasaga beach": "ESSA",
        "innisfil": "ESSA",
        # NORTHEAST zone
        "sudbury": "NORTHEAST",
        "north bay": "NORTHEAST",
        "timmins": "NORTHEAST",
        "sault ste. marie": "NORTHEAST",
        # NORTHWEST zone
        "thunder bay": "NORTHWEST",
        "kenora": "NORTHWEST",
        "dryden": "NORTHWEST",
        # WEST zone
        "owen sound": "WEST",
        "blue mountains": "WEST",
        "meaford": "WEST",
    }

    for location, expected_zone in test_cases.items():
        result = get_zone_from_location(location)
        assert result == expected_zone, (
            f"Failed for '{location}': expected {expected_zone}, got {result}"
        )


def test_additional_ontario_towns_map_to_correct_zone():
    """Towns added by the demand-zone mapping extension resolve, not default."""
    test_cases = {
        # NORTHWEST zone (northwestern Ontario hydro/rail towns)
        "fort frances": "NORTHWEST",
        "Fort Frances, Ontario": "NORTHWEST",
        "sioux lookout": "NORTHWEST",
        # NORTHEAST zone
        "elliot lake": "NORTHEAST",
        # NIAGARA zone
        "port colborne": "NIAGARA",
    }
    for location, expected_zone in test_cases.items():
        result = get_zone_from_location(location)
        assert result == expected_zone, (
            f"Failed for '{location}': expected {expected_zone}, got {result}"
        )


def test_unknown_location_defaults_to_toronto():
    """Test that unknown locations default to TORONTO zone."""
    result = get_zone_from_location("Somewhere Unknown")
    assert result == "TORONTO"


def test_empty_location_defaults_to_toronto():
    """Test that empty/None location defaults to TORONTO."""
    assert get_zone_from_location("") == "TORONTO"
    assert get_zone_from_location(None) == "TORONTO"


def test_case_insensitive():
    """Test that location matching is case-insensitive."""
    assert get_zone_from_location("TORONTO") == "TORONTO"
    assert get_zone_from_location("toronto") == "TORONTO"
    assert get_zone_from_location("Toronto") == "TORONTO"
    assert get_zone_from_location("ToRoNtO") == "TORONTO"


def test_whitespace_handling():
    """Test that extra whitespace is handled."""
    assert get_zone_from_location("  oakville  ") == "TORONTO"
    assert get_zone_from_location("oakville , ontario") == "TORONTO"


def test_location_options_includes_all_mapped():
    """Test that LOCATION_OPTIONS includes all keys from LOCATION_TO_ZONE."""
    assert set(LOCATION_OPTIONS) == set(LOCATION_TO_ZONE.keys())
    assert LOCATION_OPTIONS == sorted(LOCATION_TO_ZONE.keys())


def test_no_ontario_on_substring_bug():
    """Regression test for the 'on' substring bug.

    Previously 'Toronto' -> 'Tronto' -> unknown -> TORONTO (wrong zone logic)
    and 'London' -> 'Ldon' -> unknown -> TORONTO (wrong zone).
    """
    # These cities contain "on" as substring but should NOT be corrupted
    assert get_zone_from_location("Toronto") == "TORONTO"
    assert get_zone_from_location("London") == "SOUTHWEST"
    assert get_zone_from_location("Hamilton") == "TORONTO"
    assert get_zone_from_location("Kingston") == "EAST"
    # Simcoe not in mapping, just verify it doesn't crash
    get_zone_from_location("Simcoe")


def test_niagara_on_the_lake_spaces_and_hyphens():
    """Both space- and hyphen-separated Niagara-on-the-Lake forms map to NIAGARA."""
    assert get_zone_from_location("niagara on the lake") == "NIAGARA"
    assert get_zone_from_location("niagara-on-the-lake") == "NIAGARA"
    assert get_zone_from_location("Niagara on the Lake, Ontario") == "NIAGARA"
    assert get_zone_from_location("Niagara-on-the-Lake, ON") == "NIAGARA"


def test_hyphen_and_extra_whitespace_normalization():
    """Hyphens act as spaces and extra whitespace is collapsed."""
    assert get_zone_from_location("niagara  on  the  lake") == "NIAGARA"
    assert get_zone_from_location("  niagara - on - the - lake  ") == "NIAGARA"
    assert get_zone_from_location("wasaga-beach") == "ESSA"
    assert get_zone_from_location("blue-mountains") == "WEST"


THRESHOLD_KEY_TO_DEFAULT = {
    "CONF_OUTAGE_COUNT_THRESHOLD": "DEFAULT_OUTAGE_COUNT_THRESHOLD",
    "CONF_SHADOW_PRICE_AVERAGE_THRESHOLD": "DEFAULT_SHADOW_PRICE_AVERAGE_THRESHOLD",
    "CONF_SHADOW_PRICE_MAX_THRESHOLD": "DEFAULT_SHADOW_PRICE_MAX_THRESHOLD",
    "CONF_BINDING_CONSTRAINTS_THRESHOLD": "DEFAULT_BINDING_CONSTRAINTS_THRESHOLD",
    "CONF_ARBITRAGE_SPREAD_THRESHOLD": "DEFAULT_ARBITRAGE_SPREAD_THRESHOLD",
    "CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT": "DEFAULT_DEMAND_ANOMALY_THRESHOLD_PERCENT",
    "CONF_DEMAND_HISTORY_SIZE": "DEFAULT_DEMAND_HISTORY_SIZE",
}

EXPECTED_THRESHOLD_OPTION_KEYS = {
    "CONF_OUTAGE_COUNT_THRESHOLD": "outage_count_threshold",
    "CONF_SHADOW_PRICE_AVERAGE_THRESHOLD": "shadow_price_average_threshold",
    "CONF_SHADOW_PRICE_MAX_THRESHOLD": "shadow_price_max_threshold",
    "CONF_BINDING_CONSTRAINTS_THRESHOLD": "binding_constraints_threshold",
    "CONF_ARBITRAGE_SPREAD_THRESHOLD": "arbitrage_spread_threshold",
    "CONF_DEMAND_ANOMALY_THRESHOLD_PERCENT": "demand_anomaly_threshold_percent",
    "CONF_DEMAND_HISTORY_SIZE": "demand_history_size",
}


def test_threshold_option_keys_are_stable():
    """Every threshold default has a stable, documented option key."""
    for name, expected in EXPECTED_THRESHOLD_OPTION_KEYS.items():
        assert name in namespace, f"{name} is missing from const.py"
        assert namespace[name] == expected


def test_all_threshold_defaults_are_exposed_and_bounded():
    """Every DEFAULT_* threshold has an option key, a default entry and bounds."""
    defaults = namespace.get("THRESHOLD_DEFAULTS")
    bounds = namespace.get("THRESHOLD_BOUNDS")
    assert isinstance(defaults, dict)
    assert isinstance(bounds, dict)
    for conf_name, default_name in THRESHOLD_KEY_TO_DEFAULT.items():
        assert conf_name in namespace, f"{conf_name} is missing from const.py"
        assert default_name in namespace, f"{default_name} is missing from const.py"
        key = namespace[conf_name]
        default = namespace[default_name]
        assert key in defaults, f"{key} missing from THRESHOLD_DEFAULTS"
        assert defaults[key] == default, f"{key} default mismatch"
        assert key in bounds, f"{key} missing from THRESHOLD_BOUNDS"
        low, high = bounds[key]
        assert low < high, f"{key} bounds must be ordered"
        assert low <= default <= high, f"{key} default outside its bounds"


def test_resolve_thresholds_falls_back_to_defaults():
    """Missing options preserve the backward-compatible defaults."""
    resolve_thresholds = namespace["resolve_thresholds"]
    defaults = namespace["THRESHOLD_DEFAULTS"]
    assert resolve_thresholds(None) == defaults
    assert resolve_thresholds({}) == defaults
    # An unknown/legacy option key must not disturb the resolved defaults.
    assert resolve_thresholds({"legacy_unknown_option": 123}) == defaults


def test_resolve_thresholds_uses_configured_values():
    """Configured option values override the defaults and keep their types."""
    resolve_thresholds = namespace["resolve_thresholds"]
    options = {key: 1 for key in namespace["THRESHOLD_DEFAULTS"]}
    options["shadow_price_average_threshold"] = 72.5
    options["demand_history_size"] = 36
    resolved = resolve_thresholds(options)
    assert resolved["shadow_price_average_threshold"] == 72.5
    assert resolved["demand_history_size"] == 36
    assert isinstance(resolved["demand_history_size"], int)
    assert resolved["outage_count_threshold"] == 1


def test_resolve_thresholds_rejects_invalid_values():
    """Out-of-range or non-numeric stored values fall back to the default."""
    resolve_thresholds = namespace["resolve_thresholds"]
    defaults = namespace["THRESHOLD_DEFAULTS"]
    resolved = resolve_thresholds(
        {
            "shadow_price_average_threshold": -5.0,
            "arbitrage_spread_threshold": "not-a-number",
            "demand_history_size": 1,
        }
    )
    assert (
        resolved["shadow_price_average_threshold"]
        == defaults["shadow_price_average_threshold"]
    )
    assert (
        resolved["arbitrage_spread_threshold"] == defaults["arbitrage_spread_threshold"]
    )
    assert resolved["demand_history_size"] == defaults["demand_history_size"]


def test_outage_capacity_option_is_removed():
    """The dead capacity option must not resurface (P1 fake-capacity cleanup)."""
    for name in (
        "CONF_OUTAGE_CAPACITY_THRESHOLD",
        "DEFAULT_OUTAGE_CAPACITY_THRESHOLD",
        "MIN_OUTAGE_CAPACITY_THRESHOLD",
        "MAX_OUTAGE_CAPACITY_THRESHOLD",
    ):
        assert name not in namespace, f"{name} resurfaced in const.py"


if __name__ == "__main__":
    # Run tests
    test_known_locations_map_to_correct_zone()
    print("✅ test_known_locations_map_to_correct_zone passed")

    test_unknown_location_defaults_to_toronto()
    print("✅ test_unknown_location_defaults_to_toronto passed")

    test_empty_location_defaults_to_toronto()
    print("✅ test_empty_location_defaults_to_toronto passed")

    test_case_insensitive()
    print("✅ test_case_insensitive passed")

    test_whitespace_handling()
    print("✅ test_whitespace_handling passed")

    test_location_options_includes_all_mapped()
    print("✅ test_location_options_includes_all_mapped passed")

    test_no_ontario_on_substring_bug()
    print("✅ test_no_ontario_on_substring_bug passed")

    test_niagara_on_the_lake_spaces_and_hyphens()
    print("✅ test_niagara_on_the_lake_spaces_and_hyphens passed")

    test_hyphen_and_extra_whitespace_normalization()
    print("✅ test_hyphen_and_extra_whitespace_normalization passed")

    print("\n🎉 All tests passed!")


FEED_UPDATE_CADENCES = namespace["FEED_UPDATE_CADENCES"]
CADENCE_FAST = namespace["CADENCE_FAST"]


def test_feed_update_cadences_are_positive_ints():
    """Every per-feed cadence is a positive whole number of seconds."""
    assert FEED_UPDATE_CADENCES, "cadence mapping must not be empty"
    for feed, seconds in FEED_UPDATE_CADENCES.items():
        assert isinstance(seconds, int), feed
        assert seconds > 0, feed


def test_fast_cadence_matches_legacy_update_interval():
    """The fast (LMP/GA) cadence stays at the legacy UPDATE_INTERVAL_LMP."""
    assert CADENCE_FAST == namespace["UPDATE_INTERVAL_LMP"] == 270
    assert FEED_UPDATE_CADENCES["lmp"] == CADENCE_FAST
    assert FEED_UPDATE_CADENCES["ga"] == CADENCE_FAST


def test_slow_feeds_poll_less_often_than_fast_cadence():
    """Best-effort feeds refresh far less often than the price feeds."""
    slow = {
        "predispatch",
        "gen_output",
        "shadow_prices",
        "tx_limits",
        "intertie_lmp",
        "demand_zonal",
        "tx_outages",
    }
    assert slow <= set(FEED_UPDATE_CADENCES)
    for feed in slow:
        assert FEED_UPDATE_CADENCES[feed] >= 900, feed


def test_unknown_location_warning_does_not_log_raw_location(caplog):
    """The fallback WARNING must report the outcome, never the input value."""
    sensitive_location = "Zanzibar Falls, Ontario"
    caplog.set_level(logging.WARNING)

    zone = get_zone_from_location(sensitive_location)

    assert zone == "TORONTO"
    warnings = [
        record for record in caplog.records if record.levelno >= logging.WARNING
    ]
    assert any("TORONTO" in record.getMessage() for record in warnings), (
        "expected a warning when falling back to the default zone",
    )
    for record in warnings:
        message = record.getMessage()
        assert sensitive_location not in message, f"raw location leaked: {message}"
        assert "zanzibar" not in message.lower(), f"raw location leaked: {message}"


def test_dead_url_constants_are_removed():
    """P2-03 cleanup: the dead IESO URL constants must not resurface."""
    for name in ("IESO_LMP_URL", "IESO_GA_URL"):
        assert name not in namespace, f"{name} resurfaced in const.py"


def test_resolve_window_hours_defaults_to_default_window_hours():
    """P2-04: the shared resolver defaults window_hours to DEFAULT_WINDOW_HOURS."""
    resolve_window_hours = namespace["resolve_window_hours"]
    assert namespace["DEFAULT_WINDOW_HOURS"] == 3
    # Missing windows and missing keys fall back to the default.
    assert resolve_window_hours({"name": "Evening"}) == 3
    assert resolve_window_hours({}) == 3
    assert resolve_window_hours(None) == 3
    # Non-numeric, boolean and out-of-range stored values fall back too.
    assert resolve_window_hours({"window_hours": True}) == 3
    assert resolve_window_hours({"window_hours": "not-a-number"}) == 3
    assert resolve_window_hours({"window_hours": 0}) == 3
    assert resolve_window_hours({"window_hours": 99}) == 3


def test_resolve_window_hours_uses_configured_value():
    """Configured window hours pass through unchanged; numeric strings coerce."""
    resolve_window_hours = namespace["resolve_window_hours"]
    assert resolve_window_hours({"name": "Evening", "window_hours": 8}) == 8
    assert resolve_window_hours({"window_hours": "6"}) == 6
