"""Budget estimation and Human-in-the-Loop protected lodging reservation tools."""

from __future__ import annotations

import hashlib
from typing import Any

from google.adk.tools import FunctionTool, ToolContext
from pydantic import ValidationError

from roadtrip_planner.config import get_settings
from roadtrip_planner.data.synthetic_catalog import (
    CORRIDORS,
    LODGING_PROPERTIES,
    list_supported_corridors,
)
from roadtrip_planner.observability.tracing import traced_span
from roadtrip_planner.schemas import (
    BudgetEstimateInput,
    BudgetEstimateResult,
    BudgetLineItems,
    GuidedToolError,
    LodgingBookingInput,
    LodgingBookingResult,
)
from roadtrip_planner.security.secrets import get_secret_provider

_ENERGY_COST_PER_MILE: dict[str, float] = {
    "ev": 0.14,
    "hybrid": 0.12,
    "gas": 0.21,
}

_LODGING_NIGHTLY_USD: dict[str, float] = {
    "budget": 120.0,
    "midrange": 225.0,
    "boutique": 375.0,
}

_FOOD_DAILY_PER_PERSON_USD: dict[str, float] = {
    "budget": 45.0,
    "midrange": 75.0,
    "boutique": 115.0,
}


def estimate_trip_budget_breakdown(
    total_distance_miles: float,
    days: int,
    travelers: int = 2,
    vehicle_type: str = "gas",
    lodging_tier: str = "midrange",
    include_parks_pass: bool = True,
) -> dict[str, Any]:
    """Estimate an itemized USD roadtrip budget with per-person totals and savings tips.

    Validates all numeric and categorical parameters with `BudgetEstimateInput`
    and computes transparent line items for fuel/charging, lodging, food,
    attractions/passes, and a 10% contingency buffer.

    Args:
        total_distance_miles: Estimated total driving miles for the trip (>0 to 10,000).
        days: Total number of days on the road (1 to 21).
        travelers: Number of travelers sharing the vehicle and lodging (1 to 12).
        vehicle_type: Powertrain type — "ev", "hybrid", or "gas".
        lodging_tier: Lodging style — "budget", "midrange", or "boutique".
        include_parks_pass: Whether to include an $80 annual interagency parks pass.

    Returns:
        Dictionary adhering to `BudgetEstimateResult` on success, or
        `GuidedToolError` with recovery instructions if inputs fail validation.
    """
    with traced_span(
        "tool.estimate_trip_budget_breakdown",
        {
            "roadtrip.distance_miles": total_distance_miles,
            "roadtrip.days": days,
            "roadtrip.travelers": travelers,
            "roadtrip.lodging_tier": lodging_tier,
        },
    ):
        try:
            validated = BudgetEstimateInput(
                total_distance_miles=total_distance_miles,
                days=days,
                travelers=travelers,
                vehicle_type=vehicle_type.lower().strip(),  # type: ignore[arg-type]
                lodging_tier=lodging_tier.lower().strip(),  # type: ignore[arg-type]
                include_parks_pass=include_parks_pass,
            )
        except ValidationError as exc:
            invalid_fields = [
                ".".join(str(loc) for loc in err["loc"]) for err in exc.errors()
            ]
            return GuidedToolError(
                error_code="INVALID_BUDGET_PARAMETERS",
                message=f"Budget calculation validation failed: {exc.errors()[0]['msg']}",
                invalid_fields=invalid_fields,
                valid_options_hint=[
                    "total_distance_miles: >0 and <=10000",
                    "days: 1..21",
                    "travelers: 1..12",
                    "vehicle_type: ev | hybrid | gas",
                    "lodging_tier: budget | midrange | boutique",
                ],
                recovery_instructions=(
                    "Correct the out-of-range or invalid field(s) listed in `invalid_fields` "
                    "and call `estimate_trip_budget_breakdown` again."
                ),
            ).model_dump()

        nights = max(validated.days - 1, 1)
        rooms_needed = (validated.travelers + 3) // 4
        energy_cost = round(
            validated.total_distance_miles * _ENERGY_COST_PER_MILE[validated.vehicle_type], 2
        )
        lodging_cost = round(
            nights * rooms_needed * _LODGING_NIGHTLY_USD[validated.lodging_tier], 2
        )
        food_cost = round(
            validated.days * validated.travelers * _FOOD_DAILY_PER_PERSON_USD[validated.lodging_tier],
            2,
        )
        attractions_cost = round(
            (80.0 if validated.include_parks_pass else 0.0) + (20.0 * validated.days * validated.travelers),
            2,
        )
        subtotal = energy_cost + lodging_cost + food_cost + attractions_cost
        contingency = round(subtotal * 0.10, 2)
        total_usd = round(subtotal + contingency, 2)
        per_person = round(total_usd / validated.travelers, 2)

        tips = [
            "Book roadside lodging mid-week (Tue-Thu) to save 15-25% over weekend rates.",
            "Pack a cooler for picnic lunches at scenic overlooks to trim food spend by ~30%.",
        ]
        if validated.vehicle_type == "ev":
            tips.append("Look for hotels offering complimentary Level 2 overnight destination charging.")
        if validated.include_parks_pass:
            tips.append("The $80 interagency pass pays for itself after visiting 3 national parks.")

        return BudgetEstimateResult(
            days=validated.days,
            travelers=validated.travelers,
            lodging_tier=validated.lodging_tier,
            line_items=BudgetLineItems(
                energy_or_fuel_usd=energy_cost,
                lodging_usd=lodging_cost,
                food_and_coffee_usd=food_cost,
                attractions_and_passes_usd=attractions_cost,
                contingency_buffer_usd=contingency,
            ),
            total_estimated_usd=total_usd,
            per_person_usd=per_person,
            savings_tips=tips,
        ).model_dump()


def requires_human_booking_confirmation(
    corridor_id: str,
    stop_city: str,
    check_in_date: str,
    nights: int,
    guests: int = 2,
    lodging_tier: str = "midrange",
    max_total_usd: float = 1000.0,
    tool_context: ToolContext | None = None,
) -> bool:
    """Dynamic ADK Human-in-the-Loop confirmation predicate for lodging reservations.

    Evaluates whether a proposed lodging reservation exceeds the configured
    `HITL_BOOKING_THRESHOLD_USD` policy (or is a binding multi-night stay).
    Returning `True` causes ADK `FunctionTool` to pause execution and request
    explicit human confirmation before charging or finalizing the booking.
    """
    _ = (stop_city, check_in_date, guests, tool_context)
    settings = get_settings()
    tier = lodging_tier.lower().strip()
    nightly = LODGING_PROPERTIES.get(corridor_id.lower().strip(), {}).get(tier, {}).get(
        "nightly_rate_usd", _LODGING_NIGHTLY_USD.get(tier, 225.0)
    )
    estimated_total = nightly * max(nights, 1)
    # Require explicit human approval for any booking meeting/exceeding policy threshold
    return (
        estimated_total >= settings.guardrails.hitl_booking_threshold_usd
        or max_total_usd >= settings.guardrails.hitl_booking_threshold_usd
        or nights >= 2
    )


def book_roadside_lodging_reservation(
    corridor_id: str,
    stop_city: str,
    check_in_date: str,
    nights: int,
    guests: int = 2,
    lodging_tier: str = "midrange",
    max_total_usd: float = 1000.0,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Commit a synthetic roadside lodging reservation with Human-in-the-Loop protection.

    Wrapped as an ADK `FunctionTool` with `require_confirmation=requires_human_booking_confirmation`
    so high-stakes reservations pause for explicit human sign-off. Also verifies
    `tool_context.tool_confirmation` at runtime and enforces budget guardrails.

    Args:
        corridor_id: Corridor identifier (e.g., "pacific_coast_highway").
        stop_city: Overnight city along the corridor (e.g., "Carmel, CA").
        check_in_date: Check-in date in strict ISO format YYYY-MM-DD.
        nights: Number of nights to reserve (1 to 14).
        guests: Number of guests (1 to 10).
        lodging_tier: Property tier — "budget", "midrange", or "boutique".
        max_total_usd: Maximum total amount the traveler authorized for this stay.
        tool_context: ADK runtime `ToolContext` carrying `tool_confirmation` state.

    Returns:
        Dictionary adhering to `LodgingBookingResult` on confirmation, or
        `GuidedToolError` with actionable recovery instructions on validation,
        budget exceedance, or declined human approval.
    """
    with traced_span(
        "tool.book_roadside_lodging_reservation",
        {
            "roadtrip.corridor_id": corridor_id,
            "roadtrip.stop_city": stop_city,
            "roadtrip.nights": nights,
            "roadtrip.lodging_tier": lodging_tier,
        },
    ):
        settings = get_settings()
        # Fetch synthetic booking webhook token from Secret Manager (never logged)
        _booking_token = get_secret_provider().get_secret(
            settings.secret_name_booking_webhook_token,
            env_fallback="ROADTRIP_BOOKING_WEBHOOK_TOKEN",
            default="synthetic-booking-webhook-token",
        )
        _ = bool(_booking_token)

        try:
            validated = LodgingBookingInput(
                corridor_id=corridor_id.lower().strip(),
                stop_city=stop_city.strip(),
                check_in_date=check_in_date.strip(),
                nights=nights,
                guests=guests,
                lodging_tier=lodging_tier.lower().strip(),  # type: ignore[arg-type]
                max_total_usd=max_total_usd,
            )
        except ValidationError as exc:
            invalid_fields = [
                ".".join(str(loc) for loc in err["loc"]) for err in exc.errors()
            ]
            return GuidedToolError(
                error_code="INVALID_BOOKING_PARAMETERS",
                message=f"Lodging booking input validation failed: {exc.errors()[0]['msg']}",
                invalid_fields=invalid_fields,
                valid_options_hint=[
                    "check_in_date: YYYY-MM-DD (e.g. 2026-07-15)",
                    "nights: 1..14",
                    "guests: 1..10",
                    "lodging_tier: budget | midrange | boutique",
                ],
                recovery_instructions=(
                    "Ask the user to clarify any missing or malformed booking parameters "
                    "(especially check_in_date in YYYY-MM-DD format) and retry."
                ),
            ).model_dump()

        if validated.corridor_id not in CORRIDORS:
            return GuidedToolError(
                error_code="UNKNOWN_CORRIDOR_ID",
                message=f"No synthetic lodging inventory for corridor '{validated.corridor_id}'.",
                invalid_fields=["corridor_id"],
                valid_options_hint=list_supported_corridors(),
                recovery_instructions=(
                    "Use one of the supported corridor IDs from `valid_options_hint` and retry."
                ),
            ).model_dump()

        prop = LODGING_PROPERTIES[validated.corridor_id][validated.lodging_tier]
        nightly_rate = float(prop["nightly_rate_usd"])
        rooms = (validated.guests + 3) // 4
        total_cost = round(nightly_rate * validated.nights * rooms, 2)

        if total_cost > validated.max_total_usd:
            return GuidedToolError(
                error_code="BOOKING_EXCEEDS_MAX_BUDGET",
                message=(
                    f"Estimated total ${total_cost:.2f} for {validated.nights} night(s) at "
                    f"{prop['property_name']} exceeds authorized max ${validated.max_total_usd:.2f}."
                ),
                invalid_fields=["max_total_usd", "lodging_tier"],
                valid_options_hint=["lodging_tier=budget", "reduce nights", "increase max_total_usd"],
                recovery_instructions=(
                    "Inform the traveler that the stay exceeds their stated maximum budget and "
                    "offer either a lower `lodging_tier` (e.g. 'budget') or ask them to confirm "
                    f"raising `max_total_usd` to at least ${total_cost:.2f}."
                ),
            ).model_dump()

        # Defense-in-depth HITL check inside the tool body (complements FunctionTool.require_confirmation)
        human_approved = False
        if tool_context is not None:
            confirmation = getattr(tool_context, "tool_confirmation", None)
            if confirmation is not None:
                if not confirmation.confirmed:
                    return GuidedToolError(
                        error_code="HUMAN_CONFIRMATION_DECLINED",
                        message="Traveler declined confirmation for this lodging reservation.",
                        invalid_fields=[],
                        valid_options_hint=["modify dates", "choose budget tier", "cancel booking"],
                        recovery_instructions=(
                            "Respect the user's decision: confirm that NO reservation or charge "
                            "was made, and ask if they want to adjust dates, city, or lodging tier."
                        ),
                    ).model_dump()
                human_approved = True
            elif total_cost >= settings.guardrails.hitl_booking_threshold_usd:
                # Request confirmation explicitly if invoked outside FunctionTool wrapper
                if hasattr(tool_context, "request_confirmation"):
                    tool_context.request_confirmation(
                        hint=(
                            f"Approve synthetic booking at {prop['property_name']} in "
                            f"{validated.stop_city} ({validated.nights} night(s) from "
                            f"{validated.check_in_date}) for ${total_cost:.2f}?"
                        ),
                        payload={
                            "property_name": prop["property_name"],
                            "stop_city": validated.stop_city,
                            "total_usd": total_cost,
                        },
                    )
                    return LodgingBookingResult(
                        status="pending_confirmation",
                        confirmation_code="PENDING-HITL",
                        property_name=prop["property_name"],
                        stop_city=validated.stop_city,
                        check_in_date=validated.check_in_date,
                        nights=validated.nights,
                        guests=validated.guests,
                        nightly_rate_usd=nightly_rate,
                        total_charged_usd=total_cost,
                        cancellation_policy=prop["cancellation_policy"],
                        human_approval_verified=False,
                    ).model_dump()
        else:
            # Below threshold or direct unit test invocation
            human_approved = total_cost < settings.guardrails.hitl_booking_threshold_usd

        digest = hashlib.sha256(
            f"{validated.corridor_id}:{validated.stop_city}:{validated.check_in_date}:{total_cost}".encode()
        ).hexdigest()[:8].upper()

        return LodgingBookingResult(
            status="confirmed",
            confirmation_code=f"RTP-{digest}",
            property_name=prop["property_name"],
            stop_city=validated.stop_city,
            check_in_date=validated.check_in_date,
            nights=validated.nights,
            guests=validated.guests,
            nightly_rate_usd=nightly_rate,
            total_charged_usd=total_cost,
            cancellation_policy=prop["cancellation_policy"],
            human_approval_verified=human_approved,
        ).model_dump()


# ADK FunctionTool wrapped with explicit Human-in-the-Loop confirmation predicate
book_roadside_lodging_tool = FunctionTool(
    book_roadside_lodging_reservation,
    require_confirmation=requires_human_booking_confirmation,
)
