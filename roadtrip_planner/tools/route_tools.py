"""Route calculation and EV/fuel station lookup tools with explicit schemas and guided recovery."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from roadtrip_planner.data.synthetic_catalog import (
    CORRIDORS,
    ENERGY_STOPS,
    list_supported_corridors,
    resolve_corridor,
)
from roadtrip_planner.observability.tracing import traced_span
from roadtrip_planner.schemas import (
    ChargingOrFuelStop,
    EnergyStopSearchInput,
    EnergyStopSearchResult,
    GuidedToolError,
    RouteCalculationResult,
    RouteRequestInput,
    RouteSegment,
)


def calculate_scenic_route_segments(
    origin_city: str,
    destination_city: str,
    days: int = 3,
    vehicle_type: str = "gas",
    route_preference: str = "scenic",
) -> dict[str, Any]:
    """Calculate day-by-day scenic roadtrip driving segments between two US cities.

    Validates all arguments against `RouteRequestInput`, resolves the matching
    synthetic scenic corridor, evaluates daily driving pace against safety limits,
    and returns a structured `RouteCalculationResult` payload. On invalid input or
    unsupported routes, returns a `GuidedToolError` with concrete recovery steps.

    Args:
        origin_city: Starting city for the roadtrip (e.g., "San Francisco, CA").
        destination_city: Ending city for the roadtrip (e.g., "Los Angeles, CA").
        days: Total trip duration in days (must be between 1 and 21).
        vehicle_type: Powertrain type — one of "ev", "hybrid", or "gas".
        route_preference: Routing style — one of "scenic", "fastest", "coastal",
            "mountain", or "national_parks".

    Returns:
        Dictionary adhering to `RouteCalculationResult` on success, or
        `GuidedToolError` with recovery instructions if validation or lookup fails.
    """
    with traced_span(
        "tool.calculate_scenic_route_segments",
        {
            "roadtrip.origin": origin_city,
            "roadtrip.destination": destination_city,
            "roadtrip.days": days,
            "roadtrip.vehicle_type": vehicle_type,
        },
    ):
        try:
            validated = RouteRequestInput(
                origin_city=origin_city,
                destination_city=destination_city,
                days=days,
                vehicle_type=vehicle_type.lower().strip(),  # type: ignore[arg-type]
                route_preference=route_preference.lower().strip(),  # type: ignore[arg-type]
            )
        except ValidationError as exc:
            invalid_fields = [
                ".".join(str(loc) for loc in err["loc"]) for err in exc.errors()
            ]
            return GuidedToolError(
                error_code="INVALID_ROUTE_PARAMETERS",
                message=f"Route input validation failed: {exc.errors()[0]['msg']}",
                invalid_fields=invalid_fields,
                valid_options_hint=[
                    "days: integer 1..21",
                    "vehicle_type: ev | hybrid | gas",
                    "route_preference: scenic | fastest | coastal | mountain | national_parks",
                ],
                recovery_instructions=(
                    "Fix the invalid argument(s) listed in `invalid_fields` using the allowed "
                    "values in `valid_options_hint` and call `calculate_scenic_route_segments` again."
                ),
            ).model_dump()

        corridor = resolve_corridor(validated.origin_city, validated.destination_city)
        if corridor is None:
            return GuidedToolError(
                error_code="CORRIDOR_NOT_FOUND",
                message=(
                    f"No synthetic scenic corridor found between '{validated.origin_city}' "
                    f"and '{validated.destination_city}'."
                ),
                invalid_fields=["origin_city", "destination_city"],
                valid_options_hint=list_supported_corridors(),
                recovery_instructions=(
                    "Explain to the user that this demo uses a curated synthetic corridor catalog, "
                    "present the supported corridors from `valid_options_hint`, and ask which "
                    "corridor they would like to explore instead."
                ),
            ).model_dump()

        segments = [
            RouteSegment(day=idx + 1, **seg)
            for idx, seg in enumerate(corridor["base_segments"])
        ]
        recommended_days = corridor["recommended_days"]
        avg_hours_per_day = round(corridor["total_drive_hours"] / validated.days, 1)

        if validated.days < recommended_days:
            pacing = (
                f"Aggressive pace ({avg_hours_per_day} hrs/day vs recommended "
                f"{recommended_days} days). Consider adding {recommended_days - validated.days} "
                "extra day(s) for scenic stops and charging breaks."
            )
        elif validated.days > recommended_days:
            pacing = (
                f"Relaxed pace ({avg_hours_per_day} hrs/day avg). You have "
                f"{validated.days - recommended_days} bonus day(s) ideal for deeper hikes or a rest day."
            )
        else:
            pacing = (
                f"Optimal pace ({avg_hours_per_day} hrs/day avg) matching the recommended "
                f"{recommended_days}-day corridor rhythm."
            )

        if validated.vehicle_type == "ev":
            pacing += " Plan a 25-35 minute DC fast-charging stop roughly every 150-180 miles."

        return RouteCalculationResult(
            corridor_id=corridor["corridor_id"],
            corridor_name=corridor["corridor_name"],
            origin_city=corridor["origin_city"],
            destination_city=corridor["destination_city"],
            total_distance_miles=corridor["total_distance_miles"],
            total_drive_hours=corridor["total_drive_hours"],
            recommended_days=recommended_days,
            requested_days=validated.days,
            pacing_advisory=pacing,
            segments=segments,
        ).model_dump()


def find_ev_and_fuel_stops(
    corridor_id: str,
    vehicle_type: str = "ev",
    min_charger_kw: int = 150,
) -> dict[str, Any]:
    """Find DC fast-charging stations or gas plazas along a roadtrip corridor.

    Filters the synthetic station catalog for a specific `corridor_id` based on
    `vehicle_type` and minimum DC charging power (`min_charger_kw`). Returns
    actionable recovery guidance if the corridor is unrecognized or no chargers
    meet the requested power threshold.

    Args:
        corridor_id: Corridor identifier returned by `calculate_scenic_route_segments`
            (e.g., "pacific_coast_highway", "southwest_mighty_five",
            "blue_ridge_parkway", "pacific_northwest_loop").
        vehicle_type: Powertrain type — one of "ev", "hybrid", or "gas".
        min_charger_kw: Minimum fast-charger power in kW (50-350) when searching
            for EV stations. Ignored for gas vehicles.

    Returns:
        Dictionary adhering to `EnergyStopSearchResult` on success, or
        `GuidedToolError` with recovery instructions on failure.
    """
    with traced_span(
        "tool.find_ev_and_fuel_stops",
        {
            "roadtrip.corridor_id": corridor_id,
            "roadtrip.vehicle_type": vehicle_type,
            "roadtrip.min_charger_kw": min_charger_kw,
        },
    ):
        try:
            validated = EnergyStopSearchInput(
                corridor_id=corridor_id.lower().strip(),
                vehicle_type=vehicle_type.lower().strip(),  # type: ignore[arg-type]
                min_charger_kw=min_charger_kw,
            )
        except ValidationError as exc:
            invalid_fields = [
                ".".join(str(loc) for loc in err["loc"]) for err in exc.errors()
            ]
            return GuidedToolError(
                error_code="INVALID_ENERGY_STOP_PARAMETERS",
                message=f"Energy stop query validation failed: {exc.errors()[0]['msg']}",
                invalid_fields=invalid_fields,
                valid_options_hint=[
                    "vehicle_type: ev | hybrid | gas",
                    "min_charger_kw: integer 50..350",
                    *list_supported_corridors(),
                ],
                recovery_instructions=(
                    "Correct the invalid parameter(s) and retry `find_ev_and_fuel_stops`."
                ),
            ).model_dump()

        if validated.corridor_id not in CORRIDORS:
            return GuidedToolError(
                error_code="UNKNOWN_CORRIDOR_ID",
                message=f"Corridor '{validated.corridor_id}' does not exist in the catalog.",
                invalid_fields=["corridor_id"],
                valid_options_hint=list_supported_corridors(),
                recovery_instructions=(
                    "Call `calculate_scenic_route_segments` first or retry with one of the "
                    "valid corridor IDs listed in `valid_options_hint`."
                ),
            ).model_dump()

        raw_stops = ENERGY_STOPS.get(validated.corridor_id, [])
        matched: list[ChargingOrFuelStop] = []
        for stop in raw_stops:
            station_type = stop["station_type"]
            if validated.vehicle_type == "ev":
                if station_type in {"ev_fast_charger", "dual_ev_and_gas"} and (
                    (stop["max_kw"] or 0) >= validated.min_charger_kw
                ):
                    matched.append(ChargingOrFuelStop(**stop))
            elif validated.vehicle_type == "gas":
                if station_type in {"gas_plaza", "dual_ev_and_gas"}:
                    matched.append(ChargingOrFuelStop(**stop))
            else:
                matched.append(ChargingOrFuelStop(**stop))

        if not matched and validated.vehicle_type == "ev":
            return GuidedToolError(
                error_code="NO_CHARGERS_AT_REQUESTED_KW",
                message=(
                    f"No EV fast chargers >= {validated.min_charger_kw} kW found along "
                    f"'{validated.corridor_id}'."
                ),
                invalid_fields=["min_charger_kw"],
                valid_options_hint=["min_charger_kw=150", "min_charger_kw=100"],
                recovery_instructions=(
                    "Retry `find_ev_and_fuel_stops` with a lower `min_charger_kw` (e.g., 150) "
                    "and advise the traveler to allow slightly longer charging breaks."
                ),
            ).model_dump()

        tip = (
            "Charge to 80% before remote mountain or coastal stretches (such as Big Sur or UT-12)."
            if validated.vehicle_type == "ev"
            else "Top off fuel before entering parkways or desert canyons where stations are sparse."
        )

        return EnergyStopSearchResult(
            corridor_id=validated.corridor_id,
            vehicle_type=validated.vehicle_type,
            stops_found=len(matched),
            stops=matched,
            range_planning_tip=tip,
        ).model_dump()
