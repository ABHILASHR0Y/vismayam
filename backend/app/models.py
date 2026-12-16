"""Pydantic schemas for SafeRoute Phase 1 (v2.0 Night Score & Mode-Specific Scoring)."""

from typing import Literal
from pydantic import BaseModel, Field

TravelMode = Literal["walking", "driving"]
PlaceCategory = Literal[
    "shop_restaurant",
    "pharmacy",
    "fuel",
    "hospital",
    "police",
    "public_facility",
    "cctv",
]


class LatLng(BaseModel):
    """WGS84 geographic coordinate."""

    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)


class GeocodeResult(BaseModel):
    """Geocoded address or point of interest."""

    display_name: str
    short_name: str
    lat: float
    lng: float
    place_type: str = "place"
    source: str = "OpenStreetMap Nominatim"


class NavigationStep(BaseModel):
    """Single turn-by-turn navigation instruction."""

    instruction: str
    distance_m: float
    duration_s: float
    road_name: str = ""
    road_class: str = ""
    maneuver_type: str = "continue"
    location: LatLng


class PlaceItem(BaseModel):
    """Nearby facility, business, or publicly mapped CCTV camera along a route."""

    id: str
    name: str
    category: PlaceCategory
    lat: float
    lng: float
    distance_to_route_m: float
    segment_index: int = 0
    route_progress_fraction: float = 0.0
    estimated_passage_time: str = ""
    opening_status: Literal["open", "closed", "unknown"] = "unknown"
    is_24_7: bool = False
    opening_hours_raw: str | None = None
    mode_relevance: Literal["high", "moderate", "low"] = "moderate"
    cctv_caveat: str | None = None
    source: str
    fetched_at: str


class DistributionMetrics(BaseModel):
    """Spatial segmentation & facility distribution metrics along a route."""

    corridor_width_m: float
    segment_length_m: float
    segment_count: int
    covered_segments: int
    segment_coverage_ratio: float = Field(..., ge=0.0, le=1.0)
    max_unsupported_gap_m: float
    clustering_penalty: float = Field(..., ge=0.0, le=1.0)
    effective_distributed_score: float = Field(..., ge=0.0, le=1.0)
    raw_facility_count: int
    deduplicated_facility_count: int


class FactorEvaluation(BaseModel):
    """Transparent Night Score factor breakdown for a single route."""

    key: str
    label: str
    weight: float
    raw_value_label: str
    normalized_score: float | None = Field(
        default=None,
        description="Score from 0.0 to 1.0 when reliable data is available; None when unknown.",
    )
    status: Literal["known", "unknown"]
    explanation: str
    source: str
    fetched_at: str | None = None


class RouteComparisonItem(BaseModel):
    """Scored route alternative returned to the route explorer and comparison views."""

    id: str
    role: Literal["fastest", "safety_preferred", "alternative"]
    color_hex: str
    label: str
    travel_mode: TravelMode
    departure_time: str
    estimated_arrival_time: str
    geometry: list[list[float]] = Field(
        ...,
        description="Polyline coordinates as [[lng, lat], ...] in WGS84.",
    )
    distance_m: float
    duration_s: float
    detour_ratio: float
    detour_minutes: float
    exceeds_detour_limit: bool
    is_eligible: bool = True
    ineligibility_reason: str | None = None
    night_score: float | None = Field(
        default=None,
        description="0-100 Night Score when sufficient evidence exists; None if insufficient data.",
    )
    provisional_score: float | None = Field(
        default=None,
        description="Provisional estimate from sparse known factors when evidence is below threshold.",
    )
    score_status: Literal["scored", "insufficient_data"] = "scored"
    score_display: str = "Not enough data"
    data_completeness: float = Field(..., ge=0.0, le=1.0)
    confidence_label: str
    distribution: DistributionMetrics
    factors: list[FactorEvaluation]
    unknown_factors: list[str]
    nearby_places: list[PlaceItem]
    place_counts: dict[str, int]
    open_at_passage_count: int
    verified_24_7_count: int
    unknown_hours_count: int
    cctv_count: int
    steps: list[NavigationStep]
    provider: str
    data_sources: list[str]
    calculated_at: str
    summary: str


class ServiceStatus(BaseModel):
    """Availability status of an upstream map, routing, or places service."""

    name: str
    status: Literal["ok", "degraded", "unavailable", "not_configured"]
    message: str
    attribution: str | None = None


class CompareRoutesRequest(BaseModel):
    """Request payload for mode-specific, time-aware Night Score route comparison."""

    origin: LatLng
    destination: LatLng
    origin_label: str | None = None
    destination_label: str | None = None
    travel_mode: TravelMode = "walking"
    departure_time: str | None = Field(
        default=None,
        description="ISO 8601 departure timestamp; None means leave now.",
    )
    timezone_name: str = "UTC"
    max_detour_ratio: float = Field(default=1.35, ge=1.0, le=2.5)
    corridor_width_m: float | None = Field(default=None, ge=30.0, le=1000.0)
    segment_length_m: float | None = Field(default=None, ge=50.0, le=5000.0)
    include_places: bool = True
    demo_mode: bool = False


class CompareRoutesResponse(BaseModel):
    """Response payload for route comparison."""

    routes: list[RouteComparisonItem]
    recommended_route_id: str | None
    fastest_route_id: str | None
    travel_mode: TravelMode
    departure_time: str
    timezone_name: str
    recommendation_explanation: str
    disclaimer: str
    is_demo_data: bool = False
    services: list[ServiceStatus]
    attributions: list[str]


class SavedPlaceCreate(BaseModel):
    """Request to save a recent destination or favourite location."""

    label: str = Field(..., min_length=1, max_length=120)
    display_name: str = Field(..., min_length=1, max_length=300)
    lat: float = Field(..., ge=-90.0, le=90.0)
    lng: float = Field(..., ge=-180.0, le=180.0)
    kind: Literal["recent", "favourite"] = "recent"


class SavedPlaceRecord(SavedPlaceCreate):
    """Persisted recent or favourite place."""

    id: int
    created_at: str


class UserPreferences(BaseModel):
    """Basic Phase 1 travel preferences."""

    max_detour_ratio: float = Field(default=1.35, ge=1.0, le=2.5)
    travel_mode: TravelMode = "walking"
    include_places: bool = True


class ProviderSetupItem(BaseModel):
    """Non-secret configuration & connection status for API Setup screen."""

    id: str
    name: str
    purpose: str
    key_name: str | None = None
    key_required: bool = False
    configured: bool
    masked_key: str | None = None
    status: Literal[
        "Connected",
        "Missing key",
        "Invalid key",
        "Rate limited",
        "Temporarily unavailable",
        "Not tested",
    ]
    status_message: str
    docs_url: str
    extra_config: dict = Field(default_factory=dict)


class SetupKeysUpdate(BaseModel):
    """Payload to save or replace API keys and optional style/model config on backend."""

    maptiler_api_key: str | None = None
    maptiler_style_url: str | None = None
    ors_api_key: str | None = None
    graphhopper_api_key: str | None = None
    google_places_api_key: str | None = None
    groq_api_key: str | None = None
    groq_model_id: str | None = None


class SetupTestRequest(BaseModel):
    """Optional unsaved key override when clicking 'Test key' before saving."""

    api_key: str | None = None


class SetupTestResponse(BaseModel):
    """Result of testing a provider connection."""

    provider_id: str
    status: str
    message: str
    models: list[str] = Field(default_factory=list)


class AiExplainRequest(BaseModel):
    """Request for optional Groq plain-language explanation of deterministic route facts."""

    route: RouteComparisonItem
    recommendation_explanation: str
    question: str | None = Field(default=None, max_length=300)


class AiExplainResponse(BaseModel):
    """Grounded explanation response."""

    explanation: str
    used_ai: bool
    model_used: str | None = None
    notice: str | None = None

