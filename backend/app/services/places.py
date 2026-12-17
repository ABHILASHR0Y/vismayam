"""Nearby places, tea shops, publicly mapped CCTV, deduplication & segment support."""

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
    TeaStopItem,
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

TEA_KEYWORDS = ("tea", "chai", "chaya", "cafe", "café", "coffee", "teashop", "chaikada")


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


def _is_tea_or_cafe(tags: dict[str, Any]) -> bool:
    amenity = str(tags.get("amenity") or "").lower()
    shop = str(tags.get("shop") or "").lower()
    cuisine = str(tags.get("cuisine") or "").lower()
    name = str(tags.get("name") or "").lower()
    if shop == "tea" or amenity == "cafe":
        return True
    if any(k in cuisine for k in ("tea", "coffee", "chai")):
        return True
    if (amenity in ("restaurant", "fast_food") or shop == "bakery") and any(
        k in name for k in TEA_KEYWORDS
    ):
        return True
    return False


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
    if _is_tea_or_cafe(tags):
        return "tea_shop"
    if amenity in ("restaurant", "fast_food", "food_court") or shop in (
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
    has_shop: bool = False,
) -> Literal["high", "moderate", "low"]:
    if travel_mode == "walking":
        if category in ("shop_restaurant", "tea_shop", "pharmacy", "hospital", "police", "public_facility"):
            return "high"
        if category == "cctv":
            return "moderate"
        return "moderate" if has_shop else "low"  # fuel stations low/zero relevance for walkers
    if travel_mode == "motorbike":
        if category in ("fuel", "hospital", "police", "shop_restaurant", "tea_shop"):
            return "high"
        return "moderate"
    # car
    if category in ("fuel", "hospital", "police", "shop_restaurant", "tea_shop"):
        return "high"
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

        has_explicit_name = bool(tags.get("name") or tags.get("brand") or tags.get("operator"))
        default_name = (
            "Publicly mapped camera"
            if category == "cctv"
            else category.replace("_", " ").title()
        )
        name = str(tags.get("name") or tags.get("brand") or tags.get("operator") or default_name)
        raw_hours = tags.get("opening_hours")
        source_id = f"osm-{el.get('type', 'n')}-{el.get('id', len(places))}"

        data_conf: Literal["high", "medium", "low"] = (
            "high"
            if (has_explicit_name and raw_hours)
            else "medium"
            if has_explicit_name
            else "low"
        )

        places.append(
            PlaceItem(
                id=source_id,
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
                source_id=source_id,
                fetched_at=fetched_at,
                data_confidence=data_conf,
            )
        )

    return places, lit_yes, lit_no, pedestrian_ways, sidewalk_ways


def deduplicate_places(
    places: list[PlaceItem],
    dedup_distance_m: float = 25.0,
) -> list[PlaceItem]:
    """Deduplicate by source_id first, then normalized name + category + proximity.

    Never merges two distinct businesses solely because they are close together.
    """
    deduped: list[PlaceItem] = []
    seen_source_ids: set[str] = set()

    for cand in places:
        if cand.source_id and cand.source_id in seen_source_ids:
            continue

        cand_norm = _normalize_name(cand.name)
        is_dup = False
        for idx, existing in enumerate(deduped):
            if existing.category != cand.category:
                continue
            if haversine_m(existing.lat, existing.lng, cand.lat, cand.lng) > dedup_distance_m:
                continue
            ex_norm = _normalize_name(existing.name)
            same_name = bool(
                cand_norm
                and ex_norm
                and (
                    cand_norm == ex_norm
                    or (len(cand_norm) >= 5 and (cand_norm in ex_norm or ex_norm in cand_norm))
                )
            )
            if same_name:
                if not existing.opening_hours_raw and cand.opening_hours_raw:
                    deduped[idx] = cand
                is_dup = True
                break

        if not is_dup:
            deduped.append(cand)
            if cand.source_id:
                seen_source_ids.add(cand.source_id)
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
    dedup_distance_m: float = 25.0,
) -> tuple[list[PlaceItem], DistributionMetrics]:
    """Segment route, evaluate passage-time hours, and compute probabilistic segment support."""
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

    # Section 9.4: segment_support_i = 1 - product(1 - facility_effect_j)
    # where facility_effect_j = category_weight * exp(-dist / decay) * opening_factor * confidence_factor.
    # Unknown opening status is excluded from open-business coverage (0.0); hospitals/police
    # contribute unless explicitly closed.
    segment_effects: list[list[float]] = [[] for _ in range(segment_count)]
    raw_effect_sum = 0.0

    for item in deduped:
        if item.category == "cctv":
            continue
        if item.category == "fuel" and travel_mode == "walking":
            continue  # Section 5.3: petrol stations carry zero weight for walking unless shop attached

        if item.category in ("hospital", "police"):
            opening_factor = 0.0 if item.opening_status == "closed" else 1.0
            cat_weight = 0.85
        elif item.opening_status == "open":
            opening_factor = 1.0
            cat_weight = 0.72 if item.mode_relevance == "high" else 0.55
        else:
            # Section 9.4: Unknown or closed opening status -> 0.0 for open-business support!
            continue

        dist_factor = math.exp(-item.distance_to_route_m / max(15.0, distance_decay_m))
        conf_factor = (
            1.0
            if item.data_confidence == "high"
            else 0.8
            if item.data_confidence == "medium"
            else 0.55
        )
        effect = max(0.0, min(0.95, cat_weight * dist_factor * opening_factor * conf_factor))
        if effect > 0.01:
            raw_effect_sum += effect
            segment_effects[item.segment_index].append(effect)

    seg_supports: list[float] = []
    for effects in segment_effects:
        if not effects:
            seg_supports.append(0.0)
        else:
            prod_miss = 1.0
            for eff in effects:
                prod_miss *= (1.0 - eff)
            seg_supports.append(max(0.0, min(1.0, 1.0 - prod_miss)))

    covered_segments = sum(1 for s in seg_supports if s >= 0.25)
    coverage_ratio = covered_segments / segment_count
    avg_support = sum(seg_supports) / segment_count

    # Route thirds distribution [start, middle, end]
    thirds_coverage: list[float] = []
    for t_idx in range(3):
        start_i = (t_idx * segment_count) // 3
        end_i = ((t_idx + 1) * segment_count) // 3
        if end_i <= start_i:
            thirds_coverage.append(round(coverage_ratio, 3))
        else:
            sub = seg_supports[start_i:end_i]
            thirds_coverage.append(round(sum(1 for s in sub if s >= 0.25) / len(sub), 3))

    # Longest continuous unsupported stretch
    max_gap_segs = 0
    cur_gap = 0
    for s in seg_supports:
        if s < 0.25:
            cur_gap += 1
            max_gap_segs = max(max_gap_segs, cur_gap)
        else:
            cur_gap = 0
    max_gap_m = round(max_gap_segs * actual_seg_len, 1)

    # Clustering penalty: if raw_effect_sum concentrates in a small fraction of segments, penalize!
    if raw_effect_sum > 0:
        capped_sum = sum(seg_supports)
        clustering_penalty = max(0.0, min(1.0, 1.0 - (capped_sum / raw_effect_sum)))
    else:
        clustering_penalty = 0.0

    # Reward both segment coverage, average support, and balance across all 3 route thirds
    thirds_balance = min(thirds_coverage) if thirds_coverage else 0.0
    effective_score = max(
        0.0,
        min(
            1.0,
            0.50 * coverage_ratio
            + 0.25 * avg_support
            + 0.15 * thirds_balance
            + 0.10 * (1.0 - clustering_penalty) * (1.0 if covered_segments > 0 else 0.0),
        ),
    )

    metrics = DistributionMetrics(
        corridor_width_m=round(corridor_width_m, 1),
        segment_length_m=round(actual_seg_len, 1),
        segment_count=segment_count,
        covered_segments=covered_segments,
        segment_coverage_ratio=round(coverage_ratio, 3),
        average_segment_support=round(avg_support, 3),
        thirds_coverage=thirds_coverage,
        max_unsupported_gap_m=max_gap_m,
        clustering_penalty=round(clustering_penalty, 3),
        effective_distributed_score=round(effective_score, 3),
        raw_facility_count=raw_count,
        deduplicated_facility_count=len(deduped),
    )
    return deduped, metrics


def discover_tea_stops_for_route(
    places: list[PlaceItem],
    geometry: list[list[float]],
    route_duration_s: float,
    departure_dt: datetime,
    timezone_name: str,
    travel_mode: TravelMode,
    near_route_meters: float = 300.0,
    max_detour_minutes: float = 10.0,
) -> list[TeaStopItem]:
    """Discover tea shops and cafés near a route without fabricating opening status."""
    mode_speed_mps = 1.35 if travel_mode == "walking" else 7.5 if travel_mode == "motorbike" else 9.0
    access_overhead_min = 0.5 if travel_mode == "walking" else 1.5

    candidates: list[PlaceItem] = []
    for p in places:
        if p.category != "tea_shop":
            continue
        dist_m, progress = project_point_onto_polyline(p.lat, p.lng, geometry)
        if dist_m <= near_route_meters:
            passage_dt = departure_dt + timedelta(seconds=progress * route_duration_s)
            status, is_24_7 = evaluate_opening_hours_at(
                p.opening_hours_raw, passage_dt, timezone_name
            )
            candidates.append(
                p.model_copy(
                    update={
                        "distance_to_route_m": round(dist_m, 1),
                        "estimated_passage_time": passage_dt.isoformat(),
                        "opening_status": status,
                        "is_24_7": is_24_7,
                    }
                )
            )

    deduped = deduplicate_places(candidates, dedup_distance_m=25.0)
    stops: list[TeaStopItem] = []
    for item in deduped:
        detour_min = round(((2.0 * item.distance_to_route_m) / mode_speed_mps) / 60.0 + access_overhead_min, 1)
        if detour_min > max_detour_minutes:
            continue
        is_explicit_tea = any(k in item.name.lower() for k in ("tea", "chai", "chaya"))
        stops.append(
            TeaStopItem(
                place_id=item.id,
                name=item.name,
                category="tea_shop" if is_explicit_tea else "cafe",
                latitude=item.lat,
                longitude=item.lng,
                route_distance_meters=item.distance_to_route_m,
                detour_minutes=detour_min,
                opening_status=item.opening_status,
                is_24_7=item.is_24_7,
                opening_hours_raw=item.opening_hours_raw,
                estimated_passage_time=item.estimated_passage_time,
                marker="🫖" if is_explicit_tea else "☕",
                source=item.source,
                confidence=item.data_confidence,
            )
        )

    status_rank = {"open": 0, "unknown": 1, "closed": 2}
    stops.sort(
        key=lambda s: (
            status_rank[s.opening_status],
            0 if s.category == "tea_shop" else 1,
            s.detour_minutes,
            s.route_distance_meters,
        )
    )
    return stops[:25]


async def fetch_corridor_evidence(
    geometries: list[list[list[float]]],
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> CorridorEvidence:
    """Fetch POIs, tea shops, public surveillance nodes, and road tags in route bbox."""
    fetched_at = datetime.now(timezone.utc).isoformat()
    bbox = bounding_box_for_geometries(geometries, padding_deg=0.0045)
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
    if (north - south) > 0.28 or (east - west) > 0.28:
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

    cache_key = f"overpass-v4:{south:.3f},{west:.3f},{north:.3f},{east:.3f}"
    cached = api_cache.get(cache_key)
    if cached is not None:
        return cached

    query = (
        f"[out:json][timeout:10];("
        f'node["amenity"~"hospital|clinic|doctors|police|pharmacy|fuel|cafe|restaurant|fast_food|fire_station|bus_station"]({south},{west},{north},{east});'
        f'way["amenity"~"hospital|clinic|doctors|police|pharmacy|fuel|cafe|restaurant|fast_food|fire_station|bus_station"]({south},{west},{north},{east});'
        f'node["shop"~"supermarket|convenience|bakery|mall|tea"]({south},{west},{north},{east});'
        f'node["man_made"="surveillance"]["surveillance:type"="camera"]({south},{west},{north},{east});'
        f'way["highway"~"footway|pedestrian|living_street|primary|secondary|tertiary|residential"]["lit"]({south},{west},{north},{east});'
        f");out center 350;"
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
