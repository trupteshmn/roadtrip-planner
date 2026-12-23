"""Highway weather advisory and roadside attraction discovery tools."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from roadtrip_planner.config import get_settings
from roadtrip_planner.data.synthetic_catalog import (
    ATTRACTIONS,
    CORRIDORS,
    WEATHER_ADVISORIES,
    list_supported_corridors,
)
from roadtrip_planner.observability.tracing import traced_span
from roadtrip_planner.schemas import (
    AttractionSearchInput,
    AttractionSearchResult,
    GuidedToolError,
    RoadsideAttraction,
    WeatherAdvisoryInput,
    WeatherAdvisoryResult,
)
from roadtrip_planner.security.secrets import get_secret_provider


def check_highway_weather_advisories(
    corridor_id: str,
    season: str = "summer",
) -> dict[str, Any]:
    """Check seasonal highway weather conditions, hazards, and packing guidance.

    Retrieves the weather feed credentials via `SecretProvider` (Google Cloud
    Secret Manager in production; synthetic stub locally) and returns structured
    seasonal weather & road-safety guidance for the requested corridor.

    Args:
        corridor_id: Valid corridor identifier (e.g., "pacific_coast_highway",
            "southwest_mighty_five", "blue_ridge_parkway", "pacific_northwest_loop").
        season: Travel season — one of "spring", "summer", "fall", or "winter".

    Returns:
        Dictionary adhering to `WeatherAdvisoryResult` on success, or
        `GuidedToolError` with recovery instructions if inputs are invalid.
    """
    with traced_span(
        "tool.check_highway_weather_advisories",
        {"roadtrip.corridor_id": corridor_id, "roadtrip.season": season},
    ):
        settings = get_settings()
        # Demonstrate runtime Secret Manager integration without ever logging secret values
        _weather_token = get_secret_provider().get_secret(
            settings.secret_name_weather_api_key,
            env_fallback="ROADTRIP_WEATHER_API_KEY",
            default="synthetic-weather-feed-token",
        )
        _ = bool(_weather_token)

        try:
            validated = WeatherAdvisoryInput(
                corridor_id=corridor_id.lower().strip(),
                season=season.lower().strip(),  # type: ignore[arg-type]
            )
        except ValidationError as exc:
            invalid_fields = [
                ".".join(str(loc) for loc in err["loc"]) for err in exc.errors()
            ]
            return GuidedToolError(
                error_code="INVALID_WEATHER_PARAMETERS",
                message=f"Weather advisory input validation failed: {exc.errors()[0]['msg']}",
                invalid_fields=invalid_fields,
                valid_options_hint=[
                    "season: spring | summer | fall | winter",
                    *list_supported_corridors(),
                ],
                recovery_instructions=(
                    "Map any month name to its meteorological season (spring, summer, fall, winter) "
                    "and retry `check_highway_weather_advisories`."
                ),
            ).model_dump()

        if validated.corridor_id not in WEATHER_ADVISORIES:
            return GuidedToolError(
                error_code="UNKNOWN_CORRIDOR_ID",
                message=f"No weather advisories available for corridor '{validated.corridor_id}'.",
                invalid_fields=["corridor_id"],
                valid_options_hint=list_supported_corridors(),
                recovery_instructions=(
                    "Retry `check_highway_weather_advisories` using one of the valid corridor IDs "
                    "listed in `valid_options_hint`."
                ),
            ).model_dump()

        advisory = WEATHER_ADVISORIES[validated.corridor_id][validated.season]
        return WeatherAdvisoryResult(
            corridor_id=validated.corridor_id,
            season=validated.season,
            **advisory,
        ).model_dump()


def search_roadside_attractions(
    corridor_id: str,
    interests: list[str] | None = None,
    max_results: int = 6,
) -> dict[str, Any]:
    """Search curated roadside overlooks, hikes, landmarks, and local eateries.

    Filters synthetic points of interest along `corridor_id` matching the
    requested interest tags and returns validated attraction metadata including
    recommended stop duration and estimated cost.

    Args:
        corridor_id: Valid corridor identifier (e.g., "pacific_coast_highway").
        interests: Optional list of interest tags drawn from:
            "scenic_overlook", "national_park", "local_food",
            "historic_landmark", "family_friendly", "hiking".
            Defaults to ["scenic_overlook", "local_food"].
        max_results: Maximum number of stops to return (1-15, default 6).

    Returns:
        Dictionary adhering to `AttractionSearchResult` on success, or
        `GuidedToolError` with recovery guidance on invalid input.
    """
    normalized_interests = (
        [item.lower().strip() for item in interests]
        if interests
        else ["scenic_overlook", "local_food"]
    )
    with traced_span(
        "tool.search_roadside_attractions",
        {
            "roadtrip.corridor_id": corridor_id,
            "roadtrip.interests": ",".join(normalized_interests),
            "roadtrip.max_results": max_results,
        },
    ):
        try:
            validated = AttractionSearchInput(
                corridor_id=corridor_id.lower().strip(),
                interests=normalized_interests,  # type: ignore[arg-type]
                max_results=max_results,
            )
        except ValidationError as exc:
            invalid_fields = [
                ".".join(str(loc) for loc in err["loc"]) for err in exc.errors()
            ]
            return GuidedToolError(
                error_code="INVALID_ATTRACTION_FILTERS",
                message=f"Attraction search validation failed: {exc.errors()[0]['msg']}",
                invalid_fields=invalid_fields,
                valid_options_hint=[
                    "scenic_overlook",
                    "national_park",
                    "local_food",
                    "historic_landmark",
                    "family_friendly",
                    "hiking",
                ],
                recovery_instructions=(
                    "Map user interests to the supported enum values in `valid_options_hint` "
                    "(e.g., 'restaurants' -> 'local_food', 'views' -> 'scenic_overlook') and retry."
                ),
            ).model_dump()

        if validated.corridor_id not in CORRIDORS:
            return GuidedToolError(
                error_code="UNKNOWN_CORRIDOR_ID",
                message=f"No attractions catalog found for corridor '{validated.corridor_id}'.",
                invalid_fields=["corridor_id"],
                valid_options_hint=list_supported_corridors(),
                recovery_instructions=(
                    "Retry `search_roadside_attractions` using a supported `corridor_id`."
                ),
            ).model_dump()

        all_pois = ATTRACTIONS.get(validated.corridor_id, [])
        filtered = [poi for poi in all_pois if poi["category"] in validated.interests]
        if not filtered:
            # Graceful broadening: return top highlights along the corridor so the user isn't stuck
            filtered = all_pois

        selected = [RoadsideAttraction(**poi) for poi in filtered[: validated.max_results]]
        return AttractionSearchResult(
            corridor_id=validated.corridor_id,
            total_matches=len(selected),
            attractions=selected,
        ).model_dump()
