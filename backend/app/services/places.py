"""Nearby places, publicly mapped CCTV, road tags, deduplication & spatial distribution."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import re
from typing import Any, Literal
import httpx

from app.config import Settings
from app.models import (
    DistributionMetrics,
    PlaceCategory,
    PlaceItem,
    ServiceStatus,
    TravelMode,
)
from app.services.geo import (
    bounding_box_for_geometries,
    haversine_m,
    project_point_onto_polyline,
)
from app.services.http_retry import request_with_retry
from app.services.opening_hours import evaluate_opening_hours_at
from app.services.rate_limiter import api_cache, rate_limiter

CCTV_CAVEAT = (
    "Publicly mapped camera location — does not prove the camera is operational, "
    "recording, actively monitored, or covering the route."
)


@dataclass
class CorridorEvidence:
    """Facilities, publicly mapped CCTV, and mapped road attributes for a corridor."""

    places: list[PlaceItem]
    lit_yes_count: int
    lit_no_count: int
    pedestrian_way_count: int
    sidewalk_way_count: int
    status: ServiceStatus
    fetched_at: str


_stale_overpass_cache: dict[str, CorridorEvidence] = {}


def _normalize_name(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _categorize_osm_tags(tags: dict[str, Any]) -> PlaceCategory | None:
    amenity = str(tags.get("amenity") or "").lower()
    shop = str(tags.get("shop") or "").lower()
    railway = str(tags.get("railway") or "").lower()
    man_made = str(tags.get("man_made") or "").lower()

    if amenity in ("hospital", "clinic", "doctors"):
        return "hospital"
    if amenity == "police":
        return "police"
    if amenity == "pharmacy":
        return "pharmacy"
    if amenity == "fuel":
        return "fuel"
    if amenity in ("cafe", "restaurant", "fast_food", "food_court") or shop in (
        "supermarket",
        "convenience",
        "bakery",
        "department_store",
        "mall",
    ):
        return "shop_restaurant"
    if amenity in ("fire_station", "bus_station", "toilets", "community_centre") or railway in (
        "station",
        "subway_entrance",
        "tram_stop",
    ):
        return "public_facility"

    # Publicly mapped surveillance camera ONLY when type/zone is explicitly public/outdoor/traffic
    if man_made == "surveillance":
        surv_type = str(tags.get("surveillance:type") or "").lower()
        surv_scope = str(tags.get("surveillance") or "").lower()
        access = str(tags.get("access") or "").lower()
        if access == "private" or surv_scope in ("indoor", "private"):
            return None
        if surv_type == "camera" or surv_scope in ("public", "outdoor", "traffic"):
            return "cctv"
    return None


def _mode_relevance(
    category: PlaceCategory,
    travel_mode: TravelMode,
) -> Literal["high", "moderate", "low"]:
    if travel_mode == "walking":
        if category in ("shop_restaurant", "pharmacy", "hospital", "police", "public_facility"):
            return "high"
        if category == "cctv":
            return "moderate"
        return "low"  # fuel stations are lower relevance for walkers
    # driving
    if category in ("fuel", "hospital", "police", "shop_restaurant"):
        return "high"
    if category in ("pharmacy", "public_facility", "cctv"):
        return "moderate"
    return "moderate"


def _parse_overpass_elements(
    elements: list[dict[str, Any]],
    fetched_at: str,
) -> tuple[list[PlaceItem], int, int, int, int]:
    """Extract PlaceItems, lit counts, and pedestrian-tag counts from Overpass elements."""
    places: list[PlaceItem] = []
    lit_yes = 0
    lit_no = 0
    pedestrian_ways = 0
    sidewalk_ways = 0

    for el in elements:
        tags = el.get("tags") or {}
        if el.get("type") == "way" and "highway" in tags:
            hw = str(tags.get("highway") or "").lower()
            if hw in ("footway", "pedestrian", "path", "living_street", "steps"):
                pedestrian_ways += 1
            sw = str(tags.get("sidewalk") or "").lower()
            if sw in ("both", "left", "right", "yes", "separate"):
                sidewalk_ways += 1
            lit_val = str(tags.get("lit") or "").lower()
            if lit_val == "yes":
                lit_yes += 1
            elif lit_val == "no":
                lit_no += 1
            continue

        category = _categorize_osm_tags(tags)
        if category is None:
            continue

        lat = el.get("lat")
        lng = el.get("lon")
        if (lat is None or lng is None) and isinstance(el.get("center"), dict):
            lat = el["center"].get("lat")
            lng = el["center"].get("lon")
        if lat is None or lng is None:
            continue

        default_name = (
            "Publicly mapped camera"
            if category == "cctv"
            else category.replace("_", " ").title()
        )
        name = str(tags.get("name") or tags.get("brand") or tags.get("operator") or default_name)
        raw_hours = tags.get("opening_hours")

        places.append(
            PlaceItem(
                id=f"osm-{el.get('type', 'n')}-{el.get('id', len(places))}",
                name=name,
                category=category,
                lat=float(lat),
                lng=float(lng),
                distance_to_route_m=0.0,
                opening_status="unknown",
                is_24_7=False,
                opening_hours_raw=str(raw_hours) if raw_hours else None,
                cctv_caveat=CCTV_CAVEAT if category == "cctv" else None,
                source="OpenStreetMap Overpass",
                fetched_at=fetched_at,
            )
        )

    return places, lit_yes, lit_no, pedestrian_ways, sidewalk_ways


def deduplicate_places(
    places: list[PlaceItem],
    dedup_distance_m: float = 25.0,
) -> list[PlaceItem]:
    """Deduplicate multiple records representing the same physical business/facility."""
    deduped: list[PlaceItem] = []
    for cand in places:
        cand_norm = _normalize_name(cand.name)
        is_dup = False
        for existing in deduped:
            if existing.category != cand.category:
                continue
            if haversine_m(existing.lat, existing.lng, cand.lat, cand.lng) > dedup_distance_m:
                continue
            ex_norm = _normalize_name(existing.name)
            if not cand_norm or not ex_norm or cand_norm == ex_norm or (
                len(cand_norm) >= 4 and (cand_norm in ex_norm or ex_norm in cand_norm)
            ):
                # Keep the record that carries opening_hours if existing lacked them
                if not existing.opening_hours_raw and cand.opening_hours_raw:
                    deduped[deduped.index(existing)] = cand
                is_dup = True
                break
        if not is_dup:
            deduped.append(cand)
    return deduped


def evaluate_places_and_distribution(
    places: list[PlaceItem],
    geometry: list[list[float]],
    route_distance_m: float,
    route_duration_s: float,
    departure_dt: datetime,
    timezone_name: str,
    travel_mode: TravelMode,
    corridor_width_m: float,
    segment_length_m: float,
    distance_decay_m: float,
    max_per_segment_cap: float = 3.0,
    dedup_distance_m: float = 25.0,
) -> tuple[list[PlaceItem], DistributionMetrics]:
    """Filter, deduplicate, evaluate time-aware opening hours, and score spatial distribution."""
    segment_count = max(1, math.ceil(max(1.0, route_distance_m) / max(50.0, segment_length_m)))
    actual_seg_len = route_distance_m / segment_count if route_distance_m > 0 else segment_length_m

    corridor_matches: list[PlaceItem] = []
    for p in places:
        dist_m, progress = project_point_onto_polyline(p.lat, p.lng, geometry)
        if dist_m <= corridor_width_m:
            seg_idx = min(segment_count - 1, int(progress * segment_count))
            passage_dt = departure_dt + timedelta(seconds=progress * route_duration_s)
            if p.category == "cctv":
                status: Literal["open", "closed", "unknown"] = "unknown"
                is_24_7 = False
            else:
                status, is_24_7 = evaluate_opening_hours_at(
                    p.opening_hours_raw, passage_dt, timezone_name
                )

            corridor_matches.append(
                p.model_copy(
                    update={
                        "distance_to_route_m": round(dist_m, 1),
                        "segment_index": seg_idx,
                        "route_progress_fraction": round(progress, 3),
                        "estimated_passage_time": passage_dt.isoformat(),
                        "opening_status": status,
                        "is_24_7": is_24_7,
                        "mode_relevance": _mode_relevance(p.category, travel_mode),
                    }
                )
            )

    raw_count = len(corridor_matches)
    deduped = deduplicate_places(corridor_matches, dedup_distance_m=dedup_distance_m)
    deduped.sort(key=lambda item: (item.segment_index, item.distance_to_route_m, item.name))

    # Distribution scoring uses facilities that are actively supporting at passage time
    # (confirmed open commercial/fuel/pharmacy OR essential hospital/police/public hub).
    # Closed places are excluded from support; unknown-hours businesses get 0.25 modest
    # mapped-presence credit only when not confirmed closed.
    segment_weights = [0.0] * segment_count
    raw_support_sum = 0.0

    for item in deduped:
        if item.category == "cctv":
            continue
        if item.opening_status == "closed":
            continue

        decay = math.exp(-item.distance_to_route_m / max(20.0, distance_decay_m))
        rel_mult = (
            1.0
            if item.mode_relevance == "high"
            else 0.7
            if item.mode_relevance == "moderate"
            else 0.35
        )
        if item.category in ("hospital", "police"):
            status_mult = 1.0
        elif item.opening_status == "open":
            status_mult = 1.15 if item.is_24_7 else 1.0
        else:
            # Unknown hours: never treat as confirmed open! Give minimal presence weight
            # only so unmapped-hours areas don't look identical to empty wilderness.
            status_mult = 0.25

        contrib = decay * rel_mult * status_mult
        raw_support_sum += contrib
        segment_weights[item.segment_index] += contrib

    capped_weights = [min(max_per_segment_cap, w) for w in segment_weights]
    capped_sum = sum(capped_weights)

    covered_segments = sum(1 for w in segment_weights if w >= 0.35)
    coverage_ratio = covered_segments / segment_count

    # Measure longest consecutive stretch of unsupported segments
    max_gap_segs = 0
    cur_gap = 0
    for w in segment_weights:
        if w < 0.35:
            cur_gap += 1
            max_gap_segs = max(max_gap_segs, cur_gap)
        else:
            cur_gap = 0
    max_gap_m = round(max_gap_segs * actual_seg_len, 1)

    if raw_support_sum > 0:
        clustering_penalty = max(0.0, min(1.0, 1.0 - (capped_sum / raw_support_sum)))
    else:
        clustering_penalty = 0.0

    target_capped = max(1.0, segment_count * 1.4)
    density_component = min(1.0, capped_sum / target_capped)
    effective_score = max(
        0.0,
        min(
            1.0,
            0.60 * coverage_ratio
            + 0.25 * density_component
            + 0.15 * (1.0 - clustering_penalty) * (1.0 if covered_segments > 0 else 0.0),
        ),
    )

    metrics = DistributionMetrics(
        corridor_width_m=round(corridor_width_m, 1),
        segment_length_m=round(actual_seg_len, 1),
        segment_count=segment_count,
        covered_segments=covered_segments,
        segment_coverage_ratio=round(coverage_ratio, 3),
        max_unsupported_gap_m=max_gap_m,
        clustering_penalty=round(clustering_penalty, 3),
        effective_distributed_score=round(effective_score, 3),
        raw_facility_count=raw_count,
        deduplicated_facility_count=len(deduped),
    )
    return deduped, metrics


async def fetch_corridor_evidence(
    geometries: list[list[list[float]]],
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> CorridorEvidence:
    """Fetch POIs, public surveillance nodes, and road tags inside route union bbox."""
    fetched_at = datetime.now(timezone.utc).isoformat()
    bbox = bounding_box_for_geometries(geometries, padding_deg=0.004)
    if bbox is None:
        return CorridorEvidence(
            places=[],
            lit_yes_count=0,
            lit_no_count=0,
            pedestrian_way_count=0,
            sidewalk_way_count=0,
            status=ServiceStatus(
                name="Nearby Places (Overpass)",
                status="unavailable",
                message="Route geometry was empty; cannot query nearby facilities.",
            ),
            fetched_at=fetched_at,
        )

    south, west, north, east = bbox
    if (north - south) > 0.25 or (east - west) > 0.25:
        return CorridorEvidence(
            places=[],
            lit_yes_count=0,
            lit_no_count=0,
            pedestrian_way_count=0,
            sidewalk_way_count=0,
            status=ServiceStatus(
                name="Nearby Places (Overpass)",
                status="degraded",
                message="Route spans a wide regional area; nearby POI lookup skipped to respect public Overpass limits.",
                attribution="© OpenStreetMap contributors",
            ),
            fetched_at=fetched_at,
        )

    cache_key = f"overpass-v2:{south:.3f},{west:.3f},{north:.3f},{east:.3f}"
    cached = api_cache.get(cache_key)
    if cached is not None:
        return cached

    query = (
        f"[out:json][timeout:10];("
        f'node["amenity"~"hospital|clinic|doctors|police|pharmacy|fuel|cafe|restaurant|fast_food|fire_station|bus_station"]({south},{west},{north},{east});'
        f'way["amenity"~"hospital|clinic|doctors|police|pharmacy|fuel|cafe|restaurant|fast_food|fire_station|bus_station"]({south},{west},{north},{east});'
        f'node["shop"~"supermarket|convenience|bakery|mall"]({south},{west},{north},{east});'
        f'node["man_made"="surveillance"]["surveillance:type"="camera"]({south},{west},{north},{east});'
        f'way["highway"~"footway|pedestrian|living_street|primary|secondary|tertiary|residential"]["lit"]({south},{west},{north},{east});'
        f");out center 300;"
    )

    await rate_limiter.wait("overpass")
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=settings.overpass_timeout_seconds)
    endpoints = settings.parsed_overpass_endpoints()

    payload: dict[str, Any] | None = None
    last_error = "Overpass request failed"
    try:
        for endpoint in endpoints:
            try:
                resp = await request_with_retry(
                    http,
                    "POST",
                    endpoint,
                    data={"data": query},
                    headers={"User-Agent": settings.user_agent},
                    max_retries=1,
                    secrets=settings.all_secrets(),
                )
                if resp.status_code in (429, 502, 503, 504):
                    last_error = f"Overpass returned HTTP {resp.status_code}"
                    continue
                resp.raise_for_status()
                payload = resp.json()
                break
            except (httpx.HTTPError, ValueError) as exc:
                last_error = str(exc)
                continue
    finally:
        if owns_client:
            await http.aclose()

    if payload is None:
        stale = _stale_overpass_cache.get(cache_key)
        if stale is not None:
            return CorridorEvidence(
                places=stale.places,
                lit_yes_count=stale.lit_yes_count,
                lit_no_count=stale.lit_no_count,
                pedestrian_way_count=stale.pedestrian_way_count,
                sidewalk_way_count=stale.sidewalk_way_count,
                status=ServiceStatus(
                    name="Nearby Places (Overpass)",
                    status="degraded",
                    message=(
                        f"Overpass unavailable ({last_error}); serving cached data from "
                        f"{stale.fetched_at} (stale — not live)."
                    ),
                    attribution="© OpenStreetMap contributors",
                ),
                fetched_at=stale.fetched_at,
            )
        return CorridorEvidence(
            places=[],
            lit_yes_count=0,
            lit_no_count=0,
            pedestrian_way_count=0,
            sidewalk_way_count=0,
            status=ServiceStatus(
                name="Nearby Places (Overpass)",
                status="unavailable",
                message=f"Could not reach Overpass API ({last_error}); nearby facilities and lighting marked unknown.",
                attribution="© OpenStreetMap contributors",
            ),
            fetched_at=fetched_at,
        )

    elements = payload.get("elements") or []
    places, lit_yes, lit_no, ped_ways, sw_ways = _parse_overpass_elements(
        elements,
        fetched_at,
    )

    if len(elements) == 0:
        return CorridorEvidence(
            places=[],
            lit_yes_count=0,
            lit_no_count=0,
            pedestrian_way_count=0,
            sidewalk_way_count=0,
            status=ServiceStatus(
                name="Nearby Places (Overpass)",
                status="degraded",
                message="Overpass returned zero mapped elements for this corridor; facility coverage marked unknown.",
                attribution="© OpenStreetMap contributors",
            ),
            fetched_at=fetched_at,
        )

    evidence = CorridorEvidence(
        places=places,
        lit_yes_count=lit_yes,
        lit_no_count=lit_no,
        pedestrian_way_count=ped_ways,
        sidewalk_way_count=sw_ways,
        status=ServiceStatus(
            name="Nearby Places (Overpass)",
            status="ok",
            message=f"Loaded {len(places)} mapped facilities from OpenStreetMap Overpass.",
            attribution="© OpenStreetMap contributors",
        ),
        fetched_at=fetched_at,
    )
    api_cache.set(cache_key, evidence, ttl_seconds=settings.cache_ttl_seconds)
    _stale_overpass_cache[cache_key] = evidence
    return evidence
