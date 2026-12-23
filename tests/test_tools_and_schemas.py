"""Unit tests for Tool & Interface Design (docstrings, naming, JSON schemas, guided errors)."""

from __future__ import annotations

import inspect

from roadtrip_planner.schemas import (
    AttractionSearchResult,
    BudgetEstimateResult,
    EnergyStopSearchResult,
    GuidedToolError,
    RouteCalculationResult,
    WeatherAdvisoryResult,
)
from roadtrip_planner.tools.budget_and_booking_tools import (
    book_roadside_lodging_reservation,
    estimate_trip_budget_breakdown,
)
from roadtrip_planner.tools.memory_tools import (
    recall_traveler_preferences,
    schedule_traveler_preference_save,
)
from roadtrip_planner.tools.route_tools import (
    calculate_scenic_route_segments,
    find_ev_and_fuel_stops,
)
from roadtrip_planner.tools.weather_and_poi_tools import (
    check_highway_weather_advisories,
    search_roadside_attractions,
)

ALL_TOOL_FUNCTIONS = [
    calculate_scenic_route_segments,
    find_ev_and_fuel_stops,
    check_highway_weather_advisories,
    search_roadside_attractions,
    estimate_trip_budget_breakdown,
    book_roadside_lodging_reservation,
    recall_traveler_preferences,
    schedule_traveler_preference_save,
]


def test_all_tools_have_comprehensive_docstrings_and_descriptive_names() -> None:
    """Every tool must have descriptive snake_case naming and Args/Returns documentation."""
    for fn in ALL_TOOL_FUNCTIONS:
        assert "_" in fn.__name__, f"Tool '{fn.__name__}' should use descriptive verb_noun naming"
        doc = inspect.getdoc(fn) or ""
        assert len(doc) >= 120, f"Tool '{fn.__name__}' docstring is too short"
        assert "Args:" in doc, f"Tool '{fn.__name__}' missing Args section"
        assert "Returns:" in doc, f"Tool '{fn.__name__}' missing Returns section"


def test_calculate_scenic_route_segments_valid_schema() -> None:
    res = calculate_scenic_route_segments(
        origin_city="San Francisco",
        destination_city="Los Angeles",
        days=3,
        vehicle_type="ev",
        route_preference="coastal",
    )
    validated = RouteCalculationResult.model_validate(res)
    assert validated.corridor_id == "pacific_coast_highway"
    assert validated.total_distance_miles == 455.0
    assert len(validated.segments) == 3
    assert "DC fast-charging" in validated.pacing_advisory


def test_calculate_scenic_route_segments_guided_error_on_unsupported_route() -> None:
    res = calculate_scenic_route_segments("Miami", "Anchorage", days=5)
    err = GuidedToolError.model_validate(res)
    assert err.error_code == "CORRIDOR_NOT_FOUND"
    assert len(err.valid_options_hint) >= 4
    assert "valid_options_hint" in err.recovery_instructions


def test_calculate_scenic_route_segments_guided_error_on_invalid_days() -> None:
    res = calculate_scenic_route_segments("San Francisco", "Los Angeles", days=99)
    err = GuidedToolError.model_validate(res)
    assert err.error_code == "INVALID_ROUTE_PARAMETERS"
    assert "days" in err.invalid_fields
    assert err.recovery_instructions


def test_find_ev_and_fuel_stops_filtering_and_recovery() -> None:
    res = find_ev_and_fuel_stops("pacific_coast_highway", vehicle_type="ev", min_charger_kw=250)
    validated = EnergyStopSearchResult.model_validate(res)
    assert validated.stops_found >= 4
    assert all((s.max_kw or 0) >= 250 for s in validated.stops)

    # Guided error when requesting impossible speed for a corridor with max 150-250kW
    err_res = find_ev_and_fuel_stops("pacific_coast_highway", vehicle_type="ev", min_charger_kw=999)
    err = GuidedToolError.model_validate(err_res)
    assert err.error_code == "INVALID_ENERGY_STOP_PARAMETERS"


def test_weather_and_attractions_valid_and_guided_recovery() -> None:
    weather = check_highway_weather_advisories("blue_ridge_parkway", season="winter")
    parsed_weather = WeatherAdvisoryResult.model_validate(weather)
    assert parsed_weather.risk_level == "high"

    bad_weather = check_highway_weather_advisories("blue_ridge_parkway", season="january")
    err = GuidedToolError.model_validate(bad_weather)
    assert err.error_code == "INVALID_WEATHER_PARAMETERS"
    assert "season" in err.invalid_fields

    pois = search_roadside_attractions(
        "southwest_mighty_five", interests=["hiking", "local_food"], max_results=4
    )
    parsed_pois = AttractionSearchResult.model_validate(pois)
    assert parsed_pois.total_matches >= 2


def test_budget_estimate_math_and_schema() -> None:
    res = estimate_trip_budget_breakdown(
        total_distance_miles=520,
        days=4,
        travelers=2,
        vehicle_type="hybrid",
        lodging_tier="midrange",
        include_parks_pass=True,
    )
    parsed = BudgetEstimateResult.model_validate(res)
    expected_subtotal = (
        parsed.line_items.energy_or_fuel_usd
        + parsed.line_items.lodging_usd
        + parsed.line_items.food_and_coffee_usd
        + parsed.line_items.attractions_and_passes_usd
    )
    assert round(expected_subtotal + parsed.line_items.contingency_buffer_usd, 2) == parsed.total_estimated_usd
    assert round(parsed.total_estimated_usd / 2, 2) == parsed.per_person_usd
