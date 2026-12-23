"""Strict Pydantic JSON schemas for tool inputs, outputs, errors, and structured evaluations.

Explicit schemas constrain LLM tool calls, enforce domain invariants at runtime,
and guarantee machine-readable guided recovery payloads whenever validation or
lookup errors occur.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# ---------------------------------------------------------------------------
# Shared Guided Error Envelope
# ---------------------------------------------------------------------------


class GuidedToolError(BaseModel):
    """Structured error response giving the LLM actionable recovery guidance."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["error"] = "error"
    error_code: str = Field(..., description="Stable machine-readable error identifier.")
    message: str = Field(..., description="Human-readable explanation of what failed.")
    invalid_fields: list[str] = Field(
        default_factory=list,
        description="Input parameters that caused the validation or lookup failure.",
    )
    valid_options_hint: list[str] = Field(
        default_factory=list,
        description="Known valid values or corridors the agent can suggest to the user.",
    )
    recovery_instructions: str = Field(
        ...,
        description="Concrete step-by-step instructions for how the LLM should recover without crashing.",
    )


# ---------------------------------------------------------------------------
# Route & Charging/Fuel Schemas
# ---------------------------------------------------------------------------


VehiclePowertrain = Literal["ev", "hybrid", "gas"]
RoutePreference = Literal["scenic", "fastest", "coastal", "mountain", "national_parks"]
TravelSeason = Literal["spring", "summer", "fall", "winter"]


class RouteRequestInput(BaseModel):
    """Validated input schema for calculating scenic roadtrip route segments."""

    model_config = ConfigDict(extra="forbid")

    origin_city: str = Field(..., min_length=2, max_length=80, description="Starting city name.")
    destination_city: str = Field(
        ..., min_length=2, max_length=80, description="Ending city name."
    )
    days: int = Field(..., ge=1, le=21, description="Total number of roadtrip days (1-21).")
    vehicle_type: VehiclePowertrain = Field(
        default="gas", description="Vehicle powertrain type: 'ev', 'hybrid', or 'gas'."
    )
    route_preference: RoutePreference = Field(
        default="scenic",
        description="Routing style: 'scenic', 'fastest', 'coastal', 'mountain', or 'national_parks'.",
    )

    @field_validator("origin_city", "destination_city")
    @classmethod
    def strip_city(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("City name must not be blank.")
        return cleaned


class RouteSegment(BaseModel):
    """Single day's driving leg along a roadtrip corridor."""

    model_config = ConfigDict(extra="forbid")

    day: int = Field(..., ge=1)
    start_point: str
    end_point: str
    highway: str
    distance_miles: float = Field(..., gt=0)
    estimated_drive_hours: float = Field(..., gt=0)
    scenic_highlights: list[str] = Field(default_factory=list)
    safety_note: str = Field(default="")


class RouteCalculationResult(BaseModel):
    """Validated output schema returned by `calculate_scenic_route_segments`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    corridor_id: str
    corridor_name: str
    origin_city: str
    destination_city: str
    total_distance_miles: float
    total_drive_hours: float
    recommended_days: int
    requested_days: int
    pacing_advisory: str
    segments: list[RouteSegment]


class ChargingOrFuelStop(BaseModel):
    """Individual EV charger or fuel plaza along a corridor."""

    model_config = ConfigDict(extra="forbid")

    stop_id: str
    name: str
    city: str
    corridor_id: str
    mile_marker: int
    station_type: Literal["ev_fast_charger", "gas_plaza", "dual_ev_and_gas"]
    connector_types: list[str] = Field(default_factory=list)
    max_kw: int | None = None
    estimated_price_label: str
    amenities: list[str] = Field(default_factory=list)


class EnergyStopSearchInput(BaseModel):
    """Validated input schema for locating EV fast-charging or fuel stops."""

    model_config = ConfigDict(extra="forbid")

    corridor_id: str = Field(
        ..., min_length=2, max_length=60, description="Corridor identifier from route calculation."
    )
    vehicle_type: VehiclePowertrain = Field(default="ev")
    min_charger_kw: int = Field(
        default=150,
        ge=50,
        le=350,
        description="Minimum DC fast-charging speed in kW (ignored for gas vehicles).",
    )


class EnergyStopSearchResult(BaseModel):
    """Validated output schema for `find_ev_and_fuel_stops`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    corridor_id: str
    vehicle_type: VehiclePowertrain
    stops_found: int
    stops: list[ChargingOrFuelStop]
    range_planning_tip: str


# ---------------------------------------------------------------------------
# Weather & Safety Schemas
# ---------------------------------------------------------------------------


class WeatherAdvisoryInput(BaseModel):
    """Validated input schema for highway weather & seasonal road closure advisories."""

    model_config = ConfigDict(extra="forbid")

    corridor_id: str = Field(..., min_length=2, max_length=60)
    season: TravelSeason = Field(..., description="Season of travel: spring, summer, fall, winter.")


class WeatherAdvisoryResult(BaseModel):
    """Validated output schema for `check_highway_weather_advisories`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    corridor_id: str
    season: TravelSeason
    avg_temp_high_f: int
    avg_temp_low_f: int
    risk_level: Literal["low", "moderate", "high"]
    road_conditions: str
    hazards: list[str]
    packing_recommendations: list[str]


# ---------------------------------------------------------------------------
# Points of Interest & Dining Schemas
# ---------------------------------------------------------------------------


InterestCategory = Literal[
    "scenic_overlook",
    "national_park",
    "local_food",
    "historic_landmark",
    "family_friendly",
    "hiking",
]


class AttractionSearchInput(BaseModel):
    """Validated input schema for discovering attractions and local dining."""

    model_config = ConfigDict(extra="forbid")

    corridor_id: str = Field(..., min_length=2, max_length=60)
    interests: list[InterestCategory] = Field(
        default_factory=lambda: ["scenic_overlook", "local_food"],
        min_length=1,
        max_length=6,
    )
    max_results: int = Field(default=6, ge=1, le=15)


class RoadsideAttraction(BaseModel):
    """Single point of interest or restaurant stop."""

    model_config = ConfigDict(extra="forbid")

    poi_id: str
    name: str
    city: str
    category: InterestCategory
    stop_duration_minutes: int
    estimated_cost_usd: float
    highlights: str


class AttractionSearchResult(BaseModel):
    """Validated output schema for `search_roadside_attractions`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    corridor_id: str
    total_matches: int
    attractions: list[RoadsideAttraction]


# ---------------------------------------------------------------------------
# Budget Estimation Schemas
# ---------------------------------------------------------------------------


LodgingTier = Literal["budget", "midrange", "boutique"]


class BudgetEstimateInput(BaseModel):
    """Validated input schema for estimating full roadtrip cost breakdown."""

    model_config = ConfigDict(extra="forbid")

    total_distance_miles: float = Field(..., gt=0, le=10000)
    days: int = Field(..., ge=1, le=21)
    travelers: int = Field(..., ge=1, le=12)
    vehicle_type: VehiclePowertrain = Field(default="gas")
    lodging_tier: LodgingTier = Field(default="midrange")
    include_parks_pass: bool = Field(default=True)


class BudgetLineItems(BaseModel):
    """Itemized USD cost categories for a roadtrip."""

    model_config = ConfigDict(extra="forbid")

    energy_or_fuel_usd: float
    lodging_usd: float
    food_and_coffee_usd: float
    attractions_and_passes_usd: float
    contingency_buffer_usd: float


class BudgetEstimateResult(BaseModel):
    """Validated output schema for `estimate_trip_budget_breakdown`."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    currency: Literal["USD"] = "USD"
    days: int
    travelers: int
    lodging_tier: LodgingTier
    line_items: BudgetLineItems
    total_estimated_usd: float
    per_person_usd: float
    savings_tips: list[str]


# ---------------------------------------------------------------------------
# High-Stakes Lodging Reservation (Human-in-the-Loop) Schemas
# ---------------------------------------------------------------------------


class LodgingBookingInput(BaseModel):
    """Validated input schema for booking synthetic roadside lodging (HITL-protected)."""

    model_config = ConfigDict(extra="forbid")

    corridor_id: str = Field(..., min_length=2, max_length=60)
    stop_city: str = Field(..., min_length=2, max_length=80)
    check_in_date: str = Field(
        ...,
        pattern=r"^\d{4}-\d{2}-\d{2}$",
        description="ISO date string YYYY-MM-DD.",
    )
    nights: int = Field(..., ge=1, le=14)
    guests: int = Field(..., ge=1, le=10)
    lodging_tier: LodgingTier = Field(default="midrange")
    max_total_usd: float = Field(..., gt=0, le=15000)


class LodgingBookingResult(BaseModel):
    """Validated output schema returned after human confirmation of a lodging booking."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["confirmed", "pending_confirmation"]
    confirmation_code: str
    property_name: str
    stop_city: str
    check_in_date: str
    nights: int
    guests: int
    nightly_rate_usd: float
    total_charged_usd: float
    cancellation_policy: str
    human_approval_verified: bool


# ---------------------------------------------------------------------------
# Traveler Memory Schemas
# ---------------------------------------------------------------------------


class TravelerPreferenceRecord(BaseModel):
    """Redacted long-term traveler preference persisted across sessions."""

    model_config = ConfigDict(extra="forbid")

    memory_id: str
    user_id: str
    category: Literal["vehicle", "dietary", "pacing", "budget", "interests", "past_trip"]
    summary: str
    confidence: float = Field(default=0.9, ge=0.0, le=1.0)


# ---------------------------------------------------------------------------
# Self-Evaluation Quality Gate Schema
# ---------------------------------------------------------------------------


class ItinerarySelfEvalReport(BaseModel):
    """Structured rubric report produced by the Quality Self-Eval agent."""

    model_config = ConfigDict(extra="forbid")

    passed: bool
    overall_score: int = Field(..., ge=0, le=100)
    daily_driving_safe: bool
    budget_consistent: bool
    weather_and_energy_covered: bool
    hallucination_risk: Literal["low", "medium", "high"]
    revision_notes: list[str] = Field(default_factory=list)
