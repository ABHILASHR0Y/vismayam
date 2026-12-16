"""FastAPI application entrypoint for SafeRoute Phase 1 (v3.0 API Setup & Groq)."""

from contextlib import asynccontextmanager
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from app.config import (
    CONFIGURABLE_NON_SECRET_KEYS,
    SECRET_KEYS,
    SecretStore,
    Settings,
    get_active_settings,
    get_settings,
)
from app.models import (
    AiExplainRequest,
    AiExplainResponse,
    CompareRoutesRequest,
    CompareRoutesResponse,
    GeocodeResult,
    ProviderSetupItem,
    SavedPlaceCreate,
    SavedPlaceRecord,
    ServiceStatus,
    SetupKeysUpdate,
    SetupTestRequest,
    SetupTestResponse,
    UserPreferences,
)
from app.services.geocoding import (
    GeocodingServiceError,
    reverse_geocode,
    search_places,
)
from app.services.groq_explainer import explain_route_with_groq
from app.services.opening_hours import parse_departure_datetime
from app.services.places import CorridorEvidence, fetch_corridor_evidence
from app.services.provider_health import (
    SetupStatusValue,
    build_provider_setup_list,
    test_provider_connection,
)
from app.services.routing import (
    RoutingServiceError,
    build_demo_routes,
    fetch_routes,
)
from app.services.scoring import (
    MODE_WEIGHT_PROFILES,
    NIGHT_SCORE_DISCLAIMER,
    score_and_classify_routes,
)
from app.storage import LocalStore

# In-memory last test results keyed by provider id (never contains secrets)
_last_provider_tests: dict[str, tuple[SetupStatusValue, str, list[str]]] = {}


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Run startup configuration audit without blocking app boot."""
    cfg = get_settings().effective_settings()
    application.state.startup_summary = {
        "routing_provider": cfg.resolved_routing_provider(),
        "geocoding_provider": cfg.resolved_geocoding_provider(),
        "tile_provider": "MapTiler" if cfg.maptiler_api_key else "OpenFreeMap",
        "groq_configured": bool(cfg.groq_api_key.strip()),
    }
    yield


app = FastAPI(
    title="SafeRoute Phase 1 API (v3.0)",
    version="0.3.0",
    description="Mode-specific, time-aware Night Score API with pluggable adapters & optional Groq explainer.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


def get_store(settings: Settings = Depends(get_active_settings)) -> LocalStore:
    """Dependency providing local SQLite store."""
    return LocalStore(settings.sqlite_db_path)


@app.get("/api/health")
async def health(settings: Settings = Depends(get_active_settings)) -> dict:
    """Healthcheck endpoint reporting active integration summary (no secrets)."""
    return {
        "status": "ok",
        "phase": "1",
        "version": "3.0",
        "routing_provider": settings.resolved_routing_provider(),
        "geocoding_provider": settings.resolved_geocoding_provider(),
        "tile_provider": "MapTiler" if settings.maptiler_api_key else "OpenFreeMap",
        "groq_configured": bool(settings.groq_api_key.strip()),
    }


@app.get("/api/config/providers")
async def provider_config(settings: Settings = Depends(get_active_settings)) -> dict:
    """Expose active non-secret provider metadata, map style URL, and mode weight profiles."""
    routing_active = settings.resolved_routing_provider()
    tile_provider = "MapTiler" if settings.maptiler_api_key else "OpenFreeMap"
    routing_label = {
        "ors": "openrouteservice API",
        "graphhopper": "GraphHopper API",
        "osrm": "OSRM / FOSSGIS",
    }[routing_active]
    attributions = [
        "© OpenStreetMap contributors (ODbL)",
        f"Map tiles: {tile_provider} / OpenMapTiles",
        f"Routing: {routing_label}",
        "Fix map data: openstreetmap.org/fixthemap",
    ]
    return {
        "map_style_url": settings.resolved_map_style_url(),
        "tile_provider": tile_provider,
        "routing_provider": routing_active,
        "geocoding_provider": settings.resolved_geocoding_provider(),
        "ors_configured": bool(settings.ors_api_key),
        "graphhopper_configured": bool(settings.graphhopper_api_key),
        "google_places_configured": bool(settings.google_places_api_key),
        "maptiler_configured": bool(settings.maptiler_api_key),
        "groq_configured": bool(settings.groq_api_key),
        "groq_model_id": settings.groq_model_id,
        "default_max_detour_ratio": settings.default_max_detour_ratio,
        "mode_weight_profiles": MODE_WEIGHT_PROFILES,
        "attributions": attributions,
    }


@app.get("/api/setup/status", response_model=list[ProviderSetupItem])
async def setup_status(
    settings: Settings = Depends(get_active_settings),
) -> list[ProviderSetupItem]:
    """Return provider configuration & masked secret status for API Setup screen."""
    return build_provider_setup_list(settings, _last_provider_tests)


@app.post("/api/setup/keys", response_model=list[ProviderSetupItem])
async def save_setup_keys(
    body: SetupKeysUpdate,
    base_settings: Settings = Depends(get_settings),
) -> list[ProviderSetupItem]:
    """Save or replace API keys in backend secret store (chmod 0600, git-ignored)."""
    updates: dict[str, str] = {}
    for k, v in body.model_dump(exclude_none=True).items():
        if k in SECRET_KEYS or k in CONFIGURABLE_NON_SECRET_KEYS:
            updates[k] = str(v)
    SecretStore(base_settings.secrets_file_path).save_updates(updates)
    # Clear stale test cache for updated providers
    if "maptiler_api_key" in updates or "maptiler_style_url" in updates:
        _last_provider_tests.pop("maptiler", None)
    if "ors_api_key" in updates:
        _last_provider_tests.pop("ors", None)
    if "graphhopper_api_key" in updates:
        _last_provider_tests.pop("graphhopper", None)
    if "groq_api_key" in updates:
        _last_provider_tests.pop("groq", None)

    active = base_settings.effective_settings()
    return build_provider_setup_list(active, _last_provider_tests)


@app.delete("/api/setup/keys/{key_name}", response_model=list[ProviderSetupItem])
async def delete_setup_key(
    key_name: str,
    base_settings: Settings = Depends(get_settings),
) -> list[ProviderSetupItem]:
    """Remove a saved API key from the backend secret store."""
    if key_name not in SECRET_KEYS and key_name not in CONFIGURABLE_NON_SECRET_KEYS:
        raise HTTPException(status_code=400, detail="Unsupported key name.")
    SecretStore(base_settings.secrets_file_path).remove_key(key_name)
    for pid in ("maptiler", "ors", "graphhopper", "groq"):
        if pid in key_name:
            _last_provider_tests.pop(pid, None)
    active = base_settings.effective_settings()
    return build_provider_setup_list(active, _last_provider_tests)


@app.post("/api/setup/test/{provider_id}", response_model=SetupTestResponse)
async def test_setup_provider(
    provider_id: str,
    body: SetupTestRequest | None = None,
    settings: Settings = Depends(get_active_settings),
) -> SetupTestResponse:
    """Perform a harmless connection test for a provider (returns Groq models when applicable)."""
    candidate = body.api_key if body else None
    status, message, models = await test_provider_connection(
        provider_id=provider_id,
        settings=settings,
        candidate_key=candidate,
    )
    if candidate is None:
        _last_provider_tests[provider_id] = (status, message, models)
    return SetupTestResponse(
        provider_id=provider_id,
        status=status,
        message=message,
        models=models,
    )


@app.post("/api/ai/explain", response_model=AiExplainResponse)
async def ai_explain_endpoint(
    body: AiExplainRequest,
    settings: Settings = Depends(get_active_settings),
) -> AiExplainResponse:
    """Optional read-only plain-language summary via Groq, grounded in backend facts only."""
    res = await explain_route_with_groq(
        route=body.route,
        recommendation_explanation=body.recommendation_explanation,
        settings=settings,
        question=body.question,
    )
    return AiExplainResponse(
        explanation=res.explanation,
        used_ai=res.used_ai,
        model_used=res.model_used,
        notice=res.notice,
    )


@app.get("/api/geocode", response_model=list[GeocodeResult])
async def geocode_endpoint(
    q: str = Query(..., min_length=2, max_length=200),
    limit: int = Query(5, ge=1, le=8),
    settings: Settings = Depends(get_active_settings),
) -> list[GeocodeResult]:
    """Forward geocode a search query via active geocoding adapter."""
    try:
        return await search_places(q, settings=settings, limit=limit)
    except GeocodingServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/reverse-geocode", response_model=GeocodeResult)
async def reverse_geocode_endpoint(
    lat: float = Query(..., ge=-90.0, le=90.0),
    lng: float = Query(..., ge=-180.0, le=180.0),
    settings: Settings = Depends(get_active_settings),
) -> GeocodeResult:
    """Reverse geocode coordinates via active geocoding adapter."""
    try:
        return await reverse_geocode(lat=lat, lng=lng, settings=settings)
    except GeocodingServiceError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/routes/compare", response_model=CompareRoutesResponse)
async def compare_routes_endpoint(
    body: CompareRoutesRequest,
    settings: Settings = Depends(get_active_settings),
) -> CompareRoutesResponse:
    """Retrieve mode-specific routes, evaluate time-aware places & Night Scores."""
    try:
        departure_dt = parse_departure_datetime(body.departure_time, body.timezone_name)
    except ValueError as exc:
        raise HTTPException(
            status_code=400, detail=f"Invalid departure_time format: {exc}"
        ) from exc

    services: list[ServiceStatus] = []
    attributions = [
        "© OpenStreetMap contributors (ODbL)",
        f"Map tiles: {'MapTiler' if settings.maptiler_api_key else 'OpenFreeMap'}",
        "Fix map data: openstreetmap.org/fixthemap",
    ]

    if body.demo_mode:
        raw_routes = build_demo_routes(
            body.origin, body.destination, travel_mode=body.travel_mode
        )
        services.append(
            ServiceStatus(
                name="Routing (Simulated Demo Mode)",
                status="degraded",
                message="Showing simulated demo routes for offline UI preview only — not live routing.",
            )
        )
        corridor_evidence = CorridorEvidence(
            places=[],
            lit_yes_count=0,
            lit_no_count=0,
            pedestrian_way_count=0,
            sidewalk_way_count=0,
            status=ServiceStatus(
                name="Nearby Places",
                status="not_configured",
                message="Nearby live facilities are disabled in Simulated Demo Mode.",
            ),
            fetched_at=raw_routes[0].fetched_at,
        )
        services.append(corridor_evidence.status)
    else:
        try:
            raw_routes = await fetch_routes(
                origin=body.origin,
                destination=body.destination,
                travel_mode=body.travel_mode,
                settings=settings,
            )
        except RoutingServiceError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        provider_label = raw_routes[0].provider
        services.append(
            ServiceStatus(
                name=f"Routing ({provider_label})",
                status="ok",
                message=(
                    f"Retrieved {len(raw_routes)} {body.travel_mode} route option(s) from {provider_label}."
                    + (
                        " Only 1 viable road path was returned by the provider."
                        if len(raw_routes) == 1
                        else ""
                    )
                ),
                attribution=provider_label,
            )
        )
        attributions.append(f"Routing: {provider_label}")

        if body.include_places:
            corridor_evidence = await fetch_corridor_evidence(
                [r.geometry for r in raw_routes],
                settings=settings,
            )
            services.append(corridor_evidence.status)
        else:
            corridor_evidence = CorridorEvidence(
                places=[],
                lit_yes_count=0,
                lit_no_count=0,
                pedestrian_way_count=0,
                sidewalk_way_count=0,
                status=ServiceStatus(
                    name="Nearby Places (Overpass)",
                    status="not_configured",
                    message="Nearby places lookup disabled in preferences.",
                ),
                fetched_at=raw_routes[0].fetched_at,
            )
            services.append(corridor_evidence.status)

    routes, recommended_id, fastest_id, explanation = score_and_classify_routes(
        raw_routes=raw_routes,
        corridor_evidence=corridor_evidence,
        travel_mode=body.travel_mode,
        departure_dt=departure_dt,
        timezone_name=body.timezone_name,
        settings=settings,
        max_detour_ratio=body.max_detour_ratio,
        corridor_width_m=body.corridor_width_m,
        segment_length_m=body.segment_length_m,
        is_demo_data=body.demo_mode,
    )

    return CompareRoutesResponse(
        routes=routes,
        recommended_route_id=recommended_id,
        fastest_route_id=fastest_id,
        travel_mode=body.travel_mode,
        departure_time=departure_dt.isoformat(),
        timezone_name=body.timezone_name,
        recommendation_explanation=explanation,
        disclaimer=NIGHT_SCORE_DISCLAIMER,
        is_demo_data=body.demo_mode,
        services=services,
        attributions=attributions,
    )


@app.get("/api/saved-places", response_model=list[SavedPlaceRecord])
async def list_saved_places(
    store: LocalStore = Depends(get_store),
) -> list[SavedPlaceRecord]:
    """List saved recent destinations and favourite places."""
    return store.list_places()


@app.post("/api/saved-places", response_model=SavedPlaceRecord)
async def create_saved_place(
    item: SavedPlaceCreate,
    store: LocalStore = Depends(get_store),
) -> SavedPlaceRecord:
    """Save a recent destination or favourite location."""
    return store.save_place(item)


@app.delete("/api/saved-places/{place_id}")
async def remove_saved_place(
    place_id: int,
    store: LocalStore = Depends(get_store),
) -> dict[str, bool]:
    """Delete a saved place by ID."""
    deleted = store.delete_place(place_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Saved place not found.")
    return {"deleted": True}


@app.get("/api/preferences", response_model=UserPreferences)
async def get_preferences(
    store: LocalStore = Depends(get_store),
) -> UserPreferences:
    """Fetch persisted Phase 1 travel preferences."""
    return store.get_preferences()


@app.put("/api/preferences", response_model=UserPreferences)
async def put_preferences(
    prefs: UserPreferences,
    store: LocalStore = Depends(get_store),
) -> UserPreferences:
    """Update Phase 1 travel preferences."""
    return store.update_preferences(prefs)
