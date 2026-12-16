"""Mode-aware multi-route retrieval adapters (openrouteservice, GraphHopper, OSRM)."""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Any
import httpx

from app.config import Settings, redact_secrets
from app.models import LatLng, NavigationStep, TravelMode
from app.services.geo import haversine_m
from app.services.http_retry import request_with_retry
from app.services.rate_limiter import api_cache, rate_limiter


class RoutingServiceError(Exception):
    """Raised when route retrieval fails or returns invalid data."""


@dataclass
class RawRoute:
    """Normalized route returned by ORS, GraphHopper, or OSRM."""

    id: str
    travel_mode: TravelMode
    geometry: list[list[float]]  # [[lng, lat], ...]
    distance_m: float
    duration_s: float
    steps: list[NavigationStep]
    road_classes: list[str]
    provider: str
    fetched_at: str


def _format_osrm_instruction(step: dict[str, Any]) -> str:
    """Build a concise human-readable navigation instruction from an OSRM step."""
    maneuver = step.get("maneuver") or {}
    m_type = str(maneuver.get("type") or "continue").replace("_", " ")
    modifier = str(maneuver.get("modifier") or "").replace("_", " ").strip()
    road = str(step.get("name") or "").strip()

    if m_type == "depart":
        base = f"Head {modifier}" if modifier else "Depart"
    elif m_type == "arrive":
        return "Arrive at destination"
    elif m_type == "turn":
        base = f"Turn {modifier}" if modifier else "Turn"
    elif m_type in ("new name", "continue"):
        base = f"Continue {modifier}" if modifier else "Continue"
    elif m_type == "roundabout":
        exit_num = maneuver.get("exit")
        base = f"Take exit {exit_num} at roundabout" if exit_num else "Enter roundabout"
    elif m_type == "merge":
        base = f"Merge {modifier}" if modifier else "Merge"
    elif m_type == "fork":
        base = f"Keep {modifier} at fork" if modifier else "Keep at fork"
    else:
        base = f"{m_type.capitalize()} {modifier}".strip()

    return f"{base} onto {road}" if road else base


def _parse_ors_routes(
    payload: dict[str, Any],
    travel_mode: TravelMode,
    fetched_at: str,
) -> list[RawRoute]:
    """Parse openrouteservice /v2/directions/{profile}/geojson response."""
    features = payload.get("features") or []
    parsed: list[RawRoute] = []

    for idx, feat in enumerate(features):
        geom = feat.get("geometry") or {}
        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue

        props = feat.get("properties") or {}
        summary = props.get("summary") or {}
        extras = props.get("extras") or {}
        road_classes: list[str] = []
        waytypes = (extras.get("waytype") or {}).get("values") or []
        waycategory = (extras.get("waycategory") or {}).get("values") or []
        for entry in waytypes + waycategory:
            if len(entry) >= 3:
                tag = str(entry[2])
                if tag not in road_classes:
                    road_classes.append(tag)

        steps: list[NavigationStep] = []
        for seg in props.get("segments") or []:
            for st in seg.get("steps") or []:
                wp = st.get("way_points") or [0, 0]
                pt_idx = min(max(int(wp[0]), 0), len(coords) - 1)
                loc = coords[pt_idx]
                steps.append(
                    NavigationStep(
                        instruction=str(st.get("instruction") or "Continue"),
                        distance_m=float(st.get("distance") or 0.0),
                        duration_s=float(st.get("duration") or 0.0),
                        road_name=str(st.get("name") or ""),
                        road_class=", ".join(road_classes[:2]) if road_classes else "",
                        maneuver_type=str(st.get("type") or "continue"),
                        location=LatLng(lat=float(loc[1]), lng=float(loc[0])),
                    )
                )

        parsed.append(
            RawRoute(
                id=f"route-{idx + 1}",
                travel_mode=travel_mode,
                geometry=[[float(c[0]), float(c[1])] for c in coords],
                distance_m=float(summary.get("distance") or 0.0),
                duration_s=float(summary.get("duration") or 0.0),
                steps=steps,
                road_classes=road_classes,
                provider="openrouteservice Directions API",
                fetched_at=fetched_at,
            )
        )
    return parsed


def _parse_osrm_routes(
    payload: dict[str, Any],
    travel_mode: TravelMode,
    provider_label: str,
    fetched_at: str,
) -> list[RawRoute]:
    """Parse OSRM /route response into normalized RawRoute items."""
    routes_data = payload.get("routes") or []
    parsed: list[RawRoute] = []

    for idx, route in enumerate(routes_data):
        geom = route.get("geometry") or {}
        coords = geom.get("coordinates") or []
        if len(coords) < 2:
            continue

        steps: list[NavigationStep] = []
        road_classes: list[str] = []
        for leg in route.get("legs") or []:
            for step in leg.get("steps") or []:
                maneuver = step.get("maneuver") or {}
                loc = maneuver.get("location") or coords[0]
                step_classes: list[str] = []
                for inter in step.get("intersections") or []:
                    for cls in inter.get("classes") or []:
                        cls_str = str(cls)
                        if cls_str not in step_classes:
                            step_classes.append(cls_str)
                        if cls_str not in road_classes:
                            road_classes.append(cls_str)

                mode_val = str(step.get("mode") or "")
                if mode_val and mode_val not in road_classes:
                    road_classes.append(mode_val)

                steps.append(
                    NavigationStep(
                        instruction=_format_osrm_instruction(step),
                        distance_m=float(step.get("distance") or 0.0),
                        duration_s=float(step.get("duration") or 0.0),
                        road_name=str(step.get("name") or ""),
                        road_class=", ".join(step_classes) if step_classes else mode_val,
                        maneuver_type=str(maneuver.get("type") or "continue"),
                        location=LatLng(lat=float(loc[1]), lng=float(loc[0])),
                    )
                )

        parsed.append(
            RawRoute(
                id=f"route-{idx + 1}",
                travel_mode=travel_mode,
                geometry=[[float(c[0]), float(c[1])] for c in coords],
                distance_m=float(route.get("distance") or 0.0),
                duration_s=float(route.get("duration") or 0.0),
                steps=steps,
                road_classes=road_classes,
                provider=provider_label,
                fetched_at=fetched_at,
            )
        )
    return parsed


def _parse_graphhopper_routes(
    payload: dict[str, Any],
    travel_mode: TravelMode,
    fetched_at: str,
) -> list[RawRoute]:
    """Parse GraphHopper /route response into normalized RawRoute items."""
    paths = payload.get("paths") or []
    parsed: list[RawRoute] = []

    for idx, path in enumerate(paths):
        points = path.get("points") or {}
        coords = points.get("coordinates") or []
        if len(coords) < 2:
            continue

        road_classes: list[str] = []
        details = path.get("details") or {}
        for item in details.get("road_class") or []:
            if len(item) >= 3 and item[2] not in road_classes:
                road_classes.append(str(item[2]))

        steps: list[NavigationStep] = []
        for instr in path.get("instructions") or []:
            interval = instr.get("interval") or [0, 0]
            pt_idx = min(max(int(interval[0]), 0), len(coords) - 1)
            loc = coords[pt_idx]
            steps.append(
                NavigationStep(
                    instruction=str(instr.get("text") or "Continue"),
                    distance_m=float(instr.get("distance") or 0.0),
                    duration_s=float(instr.get("time") or 0.0) / 1000.0,
                    road_name=str(instr.get("street_name") or ""),
                    road_class=", ".join(road_classes[:2]) if road_classes else "",
                    maneuver_type=str(instr.get("sign") or "continue"),
                    location=LatLng(lat=float(loc[1]), lng=float(loc[0])),
                )
            )

        parsed.append(
            RawRoute(
                id=f"route-{idx + 1}",
                travel_mode=travel_mode,
                geometry=[[float(c[0]), float(c[1])] for c in coords],
                distance_m=float(path.get("distance") or 0.0),
                duration_s=float(path.get("time") or 0.0) / 1000.0,
                steps=steps,
                road_classes=road_classes,
                provider="GraphHopper Directions API",
                fetched_at=fetched_at,
            )
        )
    return parsed


async def _fetch_ors_routes(
    http: httpx.AsyncClient,
    origin: LatLng,
    destination: LatLng,
    travel_mode: TravelMode,
    settings: Settings,
    fetched_at: str,
) -> list[RawRoute]:
    """Fetch alternatives via openrouteservice Directions API."""
    profile = "foot-walking" if travel_mode == "walking" else "driving-car"
    url = f"{settings.ors_base_url}/v2/directions/{profile}/geojson"
    span_m = haversine_m(origin.lat, origin.lng, destination.lat, destination.lng)
    body: dict[str, Any] = {
        "coordinates": [[origin.lng, origin.lat], [destination.lng, destination.lat]],
        "instructions": True,
        "extra_info": ["waytype", "waycategory"],
    }
    # ORS alternative_routes only supports shorter routes (<100 km)
    if span_m < 95_000.0:
        body["alternative_routes"] = {
            "target_count": 3,
            "weight_factor": 1.4,
            "share_factor": 0.6,
        }

    resp = await request_with_retry(
        http,
        "POST",
        url,
        json=body,
        headers={
            "Authorization": settings.ors_api_key,
            "Content-Type": "application/json",
            "User-Agent": settings.user_agent,
        },
        max_retries=settings.max_retries,
        secrets=settings.all_secrets(),
    )
    if resp.status_code in (401, 403):
        raise RoutingServiceError(
            "openrouteservice API key was rejected (401/403). Check ORS_API_KEY in API Setup."
        )
    if resp.status_code == 429:
        raise RoutingServiceError(
            "openrouteservice rate or quota limit reached. Please retry shortly."
        )
    if resp.status_code == 400 and "alternative_routes" in body:
        # Retry once without alternative_routes if ORS rejects alternatives for this geometry
        body.pop("alternative_routes", None)
        resp = await request_with_retry(
            http,
            "POST",
            url,
            json=body,
            headers={
                "Authorization": settings.ors_api_key,
                "Content-Type": "application/json",
                "User-Agent": settings.user_agent,
            },
            max_retries=1,
            secrets=settings.all_secrets(),
        )
    resp.raise_for_status()
    return _parse_ors_routes(resp.json(), travel_mode=travel_mode, fetched_at=fetched_at)


async def _osrm_query(
    http: httpx.AsyncClient,
    coords_str: str,
    travel_mode: TravelMode,
    settings: Settings,
    alternatives: bool,
) -> list[RawRoute]:
    """Execute a single polite rate-limited mode-specific OSRM /route call."""
    if travel_mode == "walking":
        await rate_limiter.wait("osrm-foot")
        base_url = settings.osrm_walking_base_url
        profile = "foot"
        provider_label = "FOSSGIS OSRM Foot (OpenStreetMap)"
    else:
        await rate_limiter.wait("osrm-driving")
        base_url = settings.osrm_driving_base_url
        profile = "driving"
        provider_label = "OSRM Driving (OpenStreetMap)"

    url = f"{base_url}/route/v1/{profile}/{coords_str}"
    params_dict = {
        "alternatives": "3" if alternatives else "false",
        "steps": "true",
        "geometries": "geojson",
        "overview": "full",
    }
    resp = await request_with_retry(
        http,
        "GET",
        url,
        params=params_dict,
        headers={"User-Agent": settings.user_agent},
        max_retries=settings.max_retries,
        secrets=settings.all_secrets(),
    )
    if resp.status_code == 429:
        raise RoutingServiceError(
            "Routing server is temporarily rate-limited. Please wait a moment and retry."
        )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("code") != "Ok":
        msg = payload.get("message") or payload.get("code") or "Unknown routing error"
        raise RoutingServiceError(f"No {travel_mode} route found: {msg}")
    return _parse_osrm_routes(
        payload,
        travel_mode=travel_mode,
        provider_label=provider_label,
        fetched_at=datetime.now(timezone.utc).isoformat(),
    )


def _is_distinct_route(candidate: RawRoute, existing: list[RawRoute]) -> bool:
    """Return True if candidate differs meaningfully from existing routes."""
    cand_mid = candidate.geometry[len(candidate.geometry) // 2]
    for prev in existing:
        dist_diff = abs(candidate.distance_m - prev.distance_m) / max(1.0, prev.distance_m)
        dur_diff = abs(candidate.duration_s - prev.duration_s) / max(1.0, prev.duration_s)
        prev_mid = prev.geometry[len(prev.geometry) // 2]
        mid_sep = haversine_m(cand_mid[1], cand_mid[0], prev_mid[1], prev_mid[0])
        if dist_diff < 0.03 and dur_diff < 0.03 and mid_sep < 120.0:
            return False
    return True


async def fetch_routes(
    origin: LatLng,
    destination: LatLng,
    travel_mode: TravelMode,
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> list[RawRoute]:
    """Fetch real mode-specific route alternatives from ORS, GraphHopper, or OSRM."""
    provider = settings.resolved_routing_provider()
    cache_key = (
        f"routes-v3:{provider}:{travel_mode}:{origin.lat:.5f},{origin.lng:.5f}:"
        f"{destination.lat:.5f},{destination.lng:.5f}"
    )
    cached = api_cache.get(cache_key)
    if cached is not None:
        return cached

    fetched_at = datetime.now(timezone.utc).isoformat()
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=settings.http_timeout_seconds)

    try:
        if provider == "ors":
            routes = await _fetch_ors_routes(
                http, origin, destination, travel_mode, settings, fetched_at
            )
        elif provider == "graphhopper":
            url = f"{settings.graphhopper_base_url}/route"
            gh_profile = "foot" if travel_mode == "walking" else "car"
            params: list[tuple[str, str]] = [
                ("point", f"{origin.lat},{origin.lng}"),
                ("point", f"{destination.lat},{destination.lng}"),
                ("profile", gh_profile),
                ("algorithm", "alternative_route"),
                ("alternative_route.max_paths", "3"),
                ("points_encoded", "false"),
                ("instructions", "true"),
                ("details", "road_class"),
                ("key", settings.graphhopper_api_key),
            ]
            resp = await request_with_retry(
                http,
                "GET",
                url,
                params=params,
                max_retries=settings.max_retries,
                secrets=settings.all_secrets(),
            )
            if resp.status_code in (401, 403):
                raise RoutingServiceError(
                    "GraphHopper API key was rejected (401/403). Check GRAPHHOPPER_API_KEY in API Setup."
                )
            if resp.status_code == 429:
                raise RoutingServiceError(
                    "GraphHopper daily credit or rate limit reached. Try again later."
                )
            resp.raise_for_status()
            routes = _parse_graphhopper_routes(
                resp.json(), travel_mode=travel_mode, fetched_at=fetched_at
            )
        else:
            direct_coords = f"{origin.lng},{origin.lat};{destination.lng},{destination.lat}"
            routes = await _osrm_query(
                http, direct_coords, travel_mode=travel_mode, settings=settings, alternatives=True
            )

            direct_span_m = haversine_m(
                origin.lat, origin.lng, destination.lat, destination.lng
            )
            min_span = 300.0 if travel_mode == "walking" else 600.0
            if len(routes) < 3 and direct_span_m >= min_span:
                mid_lat = (origin.lat + destination.lat) * 0.5
                mid_lng = (origin.lng + destination.lng) * 0.5
                d_lat = destination.lat - origin.lat
                d_lng = destination.lng - origin.lng
                cos_lat = max(0.2, math.cos(math.radians(mid_lat)))
                dx_m = d_lng * 111_320.0 * cos_lat
                dy_m = d_lat * 111_320.0
                for side in (0.15, -0.15):
                    if len(routes) >= 3:
                        break
                    off_x_m = -dy_m * side
                    off_y_m = dx_m * side
                    wp_lat = mid_lat + off_y_m / 111_320.0
                    wp_lng = mid_lng + off_x_m / (111_320.0 * cos_lat)
                    via_coords = (
                        f"{origin.lng},{origin.lat};"
                        f"{wp_lng:.6f},{wp_lat:.6f};"
                        f"{destination.lng},{destination.lat}"
                    )
                    try:
                        alt_candidates = await _osrm_query(
                            http,
                            via_coords,
                            travel_mode=travel_mode,
                            settings=settings,
                            alternatives=False,
                        )
                    except RoutingServiceError:
                        continue
                    for cand in alt_candidates:
                        if cand.duration_s > routes[0].duration_s * 2.2:
                            continue
                        if _is_distinct_route(cand, routes):
                            cand.id = f"route-{len(routes) + 1}"
                            routes.append(cand)
                            break
    except RoutingServiceError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        msg = redact_secrets(
            f"Unable to reach {travel_mode} routing service ({provider}): {exc}",
            settings.all_secrets(),
        )
        raise RoutingServiceError(msg) from exc
    finally:
        if owns_client:
            await http.aclose()

    if not routes:
        raise RoutingServiceError("Routing service returned no usable route geometry.")

    api_cache.set(cache_key, routes, ttl_seconds=settings.cache_ttl_seconds)
    return routes


def build_demo_routes(
    origin: LatLng,
    destination: LatLng,
    travel_mode: TravelMode = "walking",
) -> list[RawRoute]:
    """Build explicitly labelled simulated routes ONLY when demo_mode=True is requested."""
    fetched_at = datetime.now(timezone.utc).isoformat()
    direct_m = max(600.0, haversine_m(origin.lat, origin.lng, destination.lat, destination.lng))
    mid_lat = (origin.lat + destination.lat) * 0.5
    mid_lng = (origin.lng + destination.lng) * 0.5
    d_lat = destination.lat - origin.lat
    d_lng = destination.lng - origin.lng
    perp_lat = -d_lng * 0.20
    perp_lng = d_lat * 0.20

    speed_mps = 1.35 if travel_mode == "walking" else 9.2
    specs = [
        ("demo-1", 0.05, 1.06, 1.0, ["foot" if travel_mode == "walking" else "primary"]),
        ("demo-2", 0.90, 1.22, 1.16, ["footway" if travel_mode == "walking" else "secondary"]),
        ("demo-3", -0.82, 1.30, 1.26, ["residential"]),
    ]
    routes: list[RawRoute] = []
    for rid, scale, dist_mult, time_mult, road_classes in specs:
        wp1 = [
            origin.lng + d_lng * 0.33 + perp_lng * scale * 0.65,
            origin.lat + d_lat * 0.33 + perp_lat * scale * 0.65,
        ]
        wp2 = [mid_lng + perp_lng * scale, mid_lat + perp_lat * scale]
        wp3 = [
            origin.lng + d_lng * 0.68 + perp_lng * scale * 0.65,
            origin.lat + d_lat * 0.68 + perp_lat * scale * 0.65,
        ]
        geom = [[origin.lng, origin.lat], wp1, wp2, wp3, [destination.lng, destination.lat]]
        dist = direct_m * dist_mult
        dur = (dist / speed_mps) * time_mult
        routes.append(
            RawRoute(
                id=rid,
                travel_mode=travel_mode,
                geometry=geom,
                distance_m=dist,
                duration_s=dur,
                steps=[
                    NavigationStep(
                        instruction=f"Simulated {travel_mode} demo: depart toward destination",
                        distance_m=dist * 0.5,
                        duration_s=dur * 0.5,
                        road_name="Simulated Corridor",
                        road_class=", ".join(road_classes),
                        maneuver_type="depart",
                        location=origin,
                    ),
                    NavigationStep(
                        instruction="Arrive at destination",
                        distance_m=dist * 0.5,
                        duration_s=dur * 0.5,
                        road_name="Simulated Corridor",
                        road_class=", ".join(road_classes),
                        maneuver_type="arrive",
                        location=destination,
                    ),
                ],
                road_classes=road_classes,
                provider=f"Simulated Demo Mode ({travel_mode}, offline preview)",
                fetched_at=fetched_at,
            )
        )
    return routes
