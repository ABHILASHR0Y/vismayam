"""Mode-specific (car, motorbike, walking), time-aware Night Score v4.0 engine."""

from datetime import datetime, timedelta, timezone
from typing import Literal

from app.config import Settings
from app.models import (
    DistributionMetrics,
    FactorEvaluation,
    PlaceItem,
    RouteComparisonItem,
    TeaStopItem,
    TravelMode,
)
from app.services.places import (
    CorridorEvidence,
    discover_tea_stops_for_route,
    evaluate_places_and_distribution,
)
from app.services.routing import RawRoute

ROUTE_COLORS = {
    "fastest": "#2563EB",
    "safety_preferred": "#2E9E6B",
    "alternative": "#F59E0B",
}

# Section 9.3 configurable mode-specific weights (hypotheses for prototyping & tuning).
MODE_WEIGHT_PROFILES: dict[TravelMode, dict[str, float]] = {
    "car": {
        "distributed_open_businesses": 0.20,
        "useful_facilities": 0.20,
        "route_continuity": 0.20,
        "mode_infrastructure": 0.20,
        "cctv_mapped": 0.05,
        "data_freshness": 0.15,
    },
    "motorbike": {
        "distributed_open_businesses": 0.20,
        "useful_facilities": 0.20,
        "route_continuity": 0.20,
        "mode_infrastructure": 0.20,
        "cctv_mapped": 0.05,
        "data_freshness": 0.15,
    },
    "walking": {
        "distributed_open_businesses": 0.25,
        "useful_facilities": 0.20,
        "route_continuity": 0.20,
        "mode_infrastructure": 0.20,
        "cctv_mapped": 0.05,
        "data_freshness": 0.10,
    },
}

NIGHT_SCORE_DISCLAIMER = (
    "The Night Score estimates the availability and distribution of selected facilities "
    "and infrastructure based on available data. It is not a crime probability, a guarantee "
    "of safety, or proof that a place is being monitored. Missing data is shown as unknown."
)


def _clamp01(value: float) -> float:
    return max(0.0, min(1.0, value))


def _confidence_label(completeness: float, min_threshold: float) -> str:
    if completeness < min_threshold:
        return "Insufficient"
    if completeness >= 0.80:
        return "High"
    if completeness >= 0.55:
        return "Medium"
    return "Low"


def _mode_corridor_and_segments(
    travel_mode: TravelMode, settings: Settings
) -> tuple[float, float, float]:
    if travel_mode == "car":
        return (
            settings.car_corridor_width_m,
            settings.car_segment_length_m,
            settings.car_distance_decay_m,
        )
    if travel_mode == "motorbike":
        return (
            settings.motorbike_corridor_width_m,
            settings.motorbike_segment_length_m,
            settings.motorbike_distance_decay_m,
        )
    return (
        settings.walking_corridor_width_m,
        settings.walking_segment_length_m,
        settings.walking_distance_decay_m,
    )


def _evaluate_mode_infrastructure(
    route: RawRoute,
    corridor_evidence: CorridorEvidence | None,
    travel_mode: TravelMode,
    weights: dict[str, float],
    places_available: bool,
) -> tuple[FactorEvaluation, bool, str | None]:
    """Assess mode-specific road/pedestrian infrastructure and legal access eligibility."""
    classes = [c.lower() for c in route.road_classes if c]
    is_eligible = True
    ineligible_reason: str | None = None

    if travel_mode == "walking":
        if any("motorway" in c for c in classes):
            is_eligible = False
            ineligible_reason = "Includes motorway segments prohibited/unsuitable for walking."
        elif any(c in ("restricted", "private") for c in classes):
            is_eligible = False
            ineligible_reason = "Includes restricted/private segments with unclear pedestrian access."

        lit_total = (
            (corridor_evidence.lit_yes_count + corridor_evidence.lit_no_count)
            if (corridor_evidence and places_available)
            else 0
        )
        ped_ways = corridor_evidence.pedestrian_way_count if (corridor_evidence and places_available) else 0
        sw_ways = corridor_evidence.sidewalk_way_count if (corridor_evidence and places_available) else 0

        if not classes and lit_total < 3 and ped_ways == 0 and sw_ways == 0:
            return (
                FactorEvaluation(
                    key="mode_infrastructure",
                    label="Pedestrian paths, sidewalks & lighting",
                    weight=weights["mode_infrastructure"],
                    raw_value_label="Unknown",
                    normalized_score=None,
                    status="unknown",
                    explanation="No pedestrian path, sidewalk, or mapped lighting metadata was returned.",
                    source=route.provider,
                    fetched_at=route.fetched_at,
                ),
                is_eligible,
                ineligible_reason,
            )

        score = 0.62
        notes: list[str] = []
        if any(c in ("foot", "footway", "pedestrian", "path", "living_street") for c in classes):
            score += 0.16
            notes.append("uses pedestrian/footway segments")
        if ped_ways > 0 or sw_ways > 0:
            score += min(0.14, 0.04 * (ped_ways + sw_ways))
            notes.append(f"{ped_ways} mapped footways, {sw_ways} sidewalk tags in corridor")
        if lit_total >= 3 and corridor_evidence is not None:
            lit_ratio = corridor_evidence.lit_yes_count / lit_total
            score = 0.65 * score + 0.35 * lit_ratio
            notes.append(f"{corridor_evidence.lit_yes_count}/{lit_total} lit-tagged ways")
        else:
            notes.append("street-lighting tags unavailable/unmapped")
        if not is_eligible:
            score = min(score, 0.2)

        return (
            FactorEvaluation(
                key="mode_infrastructure",
                label="Pedestrian paths, sidewalks & lighting",
                weight=weights["mode_infrastructure"],
                raw_value_label=", ".join(sorted(set(classes))[:3]) or "Mapped pedestrian corridor",
                normalized_score=round(_clamp01(score), 3),
                status="known",
                explanation="; ".join(notes).capitalize() + ".",
                source=f"{route.provider} + OSM tags",
                fetched_at=route.fetched_at,
            ),
            is_eligible,
            ineligible_reason,
        )

    # Motorbike & Car infrastructure
    if any(c in ("restricted", "private") for c in classes):
        is_eligible = False
        ineligible_reason = f"Includes restricted/private segments unsuitable for {travel_mode}."
    if travel_mode == "motorbike" and any(c in ("footway", "pedestrian", "cycleway") for c in classes):
        is_eligible = False
        ineligible_reason = "Includes pedestrian/bicycle-only paths prohibited for motorbikes."

    if not classes:
        return (
            FactorEvaluation(
                key="mode_infrastructure",
                label=f"{'Motorbike' if travel_mode == 'motorbike' else 'Car'} road suitability & access",
                weight=weights["mode_infrastructure"],
                raw_value_label="Unknown",
                normalized_score=None,
                status="unknown",
                explanation=f"Routing provider did not return {travel_mode} road-class metadata.",
                source=route.provider,
                fetched_at=route.fetched_at,
            ),
            is_eligible,
            ineligible_reason,
        )

    score = 0.74
    notes = []
    if any(c in ("primary", "secondary", "trunk", "motorway", "motorcycle") for c in classes):
        score += 0.16
        notes.append("uses arterial/motor-suitable roads")
    if any(c in ("ferry",) for c in classes):
        score -= 0.25
        notes.append("includes ferry crossing")
    if any(c in ("tunnel",) for c in classes):
        score -= 0.08
        notes.append("includes tunnel segment")
    if not is_eligible:
        score = min(score, 0.2)

    label = ", ".join(sorted(set(classes))[:3])
    return (
        FactorEvaluation(
            key="mode_infrastructure",
            label=f"{'Motorbike' if travel_mode == 'motorbike' else 'Car'} road suitability & access",
            weight=weights["mode_infrastructure"],
            raw_value_label=label,
            normalized_score=round(_clamp01(score), 3),
            status="known",
            explanation=(
                f"{travel_mode.capitalize()} road attributes: {label}"
                + (f" ({'; '.join(notes)})." if notes else ".")
            ),
            source=route.provider,
            fetched_at=route.fetched_at,
        ),
        is_eligible,
        ineligible_reason,
    )


def _evaluate_route_factors(
    route: RawRoute,
    route_places: list[PlaceItem],
    distribution: DistributionMetrics,
    corridor_evidence: CorridorEvidence | None,
    travel_mode: TravelMode,
    weights: dict[str, float],
    is_demo_data: bool,
) -> tuple[list[FactorEvaluation], list[str], dict[str, int], int, int, int, int, bool, str | None]:
    """Evaluate all 6 Night Score categories transparently."""
    places_available = (
        corridor_evidence is not None
        and corridor_evidence.status.status == "ok"
        and not is_demo_data
    )

    counts = {
        "shop_restaurant": 0,
        "tea_shop": 0,
        "pharmacy": 0,
        "fuel": 0,
        "hospital": 0,
        "police": 0,
        "public_facility": 0,
        "cctv": 0,
    }
    open_at_passage_count = 0
    verified_24_7_count = 0
    unknown_hours_count = 0

    for p in route_places:
        counts[p.category] = counts.get(p.category, 0) + 1
        if p.category == "cctv":
            continue
        if p.opening_status == "open":
            open_at_passage_count += 1
        elif p.opening_status == "unknown":
            unknown_hours_count += 1
        if p.is_24_7:
            verified_24_7_count += 1

    factors: list[FactorEvaluation] = []
    unknown_factors: list[str] = []

    # 1. Distributed open public-facing businesses (evaluated at passage time)
    commercial = [
        p
        for p in route_places
        if p.category in ("shop_restaurant", "tea_shop", "pharmacy")
        or (p.category == "fuel" and travel_mode != "walking")
    ]
    known_commercial = [p for p in commercial if p.opening_status != "unknown"]
    open_commercial = [p for p in commercial if p.opening_status == "open"]

    if not places_available:
        factors.append(
            FactorEvaluation(
                key="distributed_open_businesses",
                label="Distributed open businesses (at passage time)",
                weight=weights["distributed_open_businesses"],
                raw_value_label="Unknown",
                normalized_score=None,
                status="unknown",
                explanation="Nearby business data is unavailable; distributed coverage is unknown.",
                source="OpenStreetMap Overpass",
                fetched_at=corridor_evidence.fetched_at if corridor_evidence else None,
            )
        )
        unknown_factors.append("Nearby open businesses & opening hours (Overpass unavailable)")
    elif len(commercial) > 0 and len(known_commercial) == 0:
        factors.append(
            FactorEvaluation(
                key="distributed_open_businesses",
                label="Distributed open businesses (at passage time)",
                weight=weights["distributed_open_businesses"],
                raw_value_label=f"{len(commercial)} mapped, hours unknown",
                normalized_score=None,
                status="unknown",
                explanation=(
                    f"{len(commercial)} mapped businesses exist along the route, "
                    "but none have reliable opening_hours metadata; excluded from open-business coverage."
                ),
                source="OpenStreetMap Overpass",
                fetched_at=corridor_evidence.fetched_at,
            )
        )
        unknown_factors.append("Opening hours at estimated passage time for mapped businesses")
    else:
        thirds_pct = "/".join(f"{round(t * 100)}%" for t in distribution.thirds_coverage)
        factors.append(
            FactorEvaluation(
                key="distributed_open_businesses",
                label="Distributed open businesses (at passage time)",
                weight=weights["distributed_open_businesses"],
                raw_value_label=(
                    f"{len(open_commercial)} open · {distribution.covered_segments}/"
                    f"{distribution.segment_count} segs ({thirds_pct})"
                ),
                normalized_score=distribution.effective_distributed_score,
                status="known",
                explanation=(
                    f"{len(open_commercial)} businesses expected open at passage time "
                    f"({verified_24_7_count} verified 24/7). Route-thirds coverage: {thirds_pct}; "
                    f"clustering penalty {round(distribution.clustering_penalty * 100)}%."
                ),
                source="OpenStreetMap Overpass",
                fetched_at=corridor_evidence.fetched_at,
            )
        )

    # 2. Useful mode-relevant facilities
    if not places_available:
        factors.append(
            FactorEvaluation(
                key="useful_facilities",
                label="Useful facilities (medical, pharmacy, police"
                + (", fuel)" if travel_mode in ("car", "motorbike") else ")"),
                weight=weights["useful_facilities"],
                raw_value_label="Unknown",
                normalized_score=None,
                status="unknown",
                explanation="Facility records unavailable for this corridor.",
                source="OpenStreetMap Overpass",
                fetched_at=corridor_evidence.fetched_at if corridor_evidence else None,
            )
        )
        unknown_factors.append("Hospitals, police, pharmacies & petrol stations")
    else:
        open_pharm = sum(1 for p in route_places if p.category == "pharmacy" and p.opening_status == "open")
        open_fuel = sum(1 for p in route_places if p.category == "fuel" and p.opening_status == "open")
        distance_km = max(0.5, route.distance_m / 1000.0)

        if travel_mode == "walking":
            weighted_fac = (
                counts["hospital"] * 1.1
                + counts["police"] * 1.3
                + open_pharm * 1.2
                + (counts["pharmacy"] - open_pharm) * 0.25
                + counts["public_facility"] * 0.65
            )
            fac_label = (
                f"{counts['hospital']} hospitals, {counts['police']} police, "
                f"{open_pharm}/{counts['pharmacy']} open pharmacies"
            )
            fac_exp = (
                f"Walking profile weights healthcare, police, open pharmacies & transit hubs "
                f"({counts['fuel']} fuel stations carry zero walking weight)."
            )
        else:
            weighted_fac = (
                counts["hospital"] * 1.1
                + counts["police"] * 1.2
                + open_fuel * 1.3
                + (counts["fuel"] - open_fuel) * 0.3
                + counts["pharmacy"] * 0.45
                + counts["public_facility"] * 0.4
            )
            fac_label = (
                f"{open_fuel}/{counts['fuel']} open fuel, {counts['hospital']} hospitals, "
                f"{counts['police']} police"
            )
            fac_exp = (
                f"{travel_mode.capitalize()} profile weights open petrol stations and vehicle-accessible "
                "hospitals/police along the route corridor."
            )

        fac_density = weighted_fac / max(1.0, distance_km * 0.7)
        fac_score = _clamp01(fac_density / 2.4)
        factors.append(
            FactorEvaluation(
                key="useful_facilities",
                label="Useful facilities",
                weight=weights["useful_facilities"],
                raw_value_label=fac_label,
                normalized_score=round(fac_score, 3),
                status="known",
                explanation=fac_exp,
                source="OpenStreetMap Overpass",
                fetched_at=corridor_evidence.fetched_at,
            )
        )

    # 3. Route continuity / maximum unsupported gap
    if not places_available:
        factors.append(
            FactorEvaluation(
                key="route_continuity",
                label="Route continuity & max unsupported gap",
                weight=weights["route_continuity"],
                raw_value_label="Unknown",
                normalized_score=None,
                status="unknown",
                explanation="Facility gap lengths cannot be measured without nearby place data.",
                source="Spatial segmentation",
                fetched_at=corridor_evidence.fetched_at if corridor_evidence else None,
            )
        )
        unknown_factors.append("Unsupported gap length along route")
    else:
        max_tolerable_gap = (
            900.0 if travel_mode == "walking" else 2000.0 if travel_mode == "motorbike" else 2500.0
        )
        gap_score = _clamp01(1.0 - (distribution.max_unsupported_gap_m / max_tolerable_gap))
        factors.append(
            FactorEvaluation(
                key="route_continuity",
                label="Route continuity & max unsupported gap",
                weight=weights["route_continuity"],
                raw_value_label=f"Max gap {round(distribution.max_unsupported_gap_m)} m",
                normalized_score=round(gap_score, 3),
                status="known",
                explanation=(
                    f"Longest continuous stretch without supporting facilities is "
                    f"{round(distribution.max_unsupported_gap_m)} m ({travel_mode} benchmark {int(max_tolerable_gap)} m)."
                ),
                source="Spatial segmentation",
                fetched_at=corridor_evidence.fetched_at,
            )
        )

    # 4. Mode-relevant road / access infrastructure
    infra_factor, is_eligible, ineligible_reason = _evaluate_mode_infrastructure(
        route=route,
        corridor_evidence=corridor_evidence,
        travel_mode=travel_mode,
        weights=weights,
        places_available=places_available,
    )
    factors.append(infra_factor)
    if infra_factor.status == "unknown":
        unknown_factors.append("Road/pedestrian infrastructure metadata")

    # 5. Verified public CCTV evidence (5% weight; excluded when unmapped/unavailable)
    if not places_available or counts["cctv"] == 0:
        factors.append(
            FactorEvaluation(
                key="cctv_mapped",
                label="Publicly mapped CCTV locations",
                weight=weights["cctv_mapped"],
                raw_value_label="Unknown / unmapped" if places_available else "Unknown",
                normalized_score=None,
                status="unknown",
                explanation=(
                    "No reliable public CCTV dataset/OSM camera nodes found along this corridor; "
                    "excluded from Night Score."
                ),
                source="OpenStreetMap Overpass",
                fetched_at=corridor_evidence.fetched_at if corridor_evidence else None,
            )
        )
        unknown_factors.append("Publicly mapped CCTV locations (unmapped or unavailable)")
    else:
        distance_km = max(0.5, route.distance_m / 1000.0)
        cctv_score = _clamp01((counts["cctv"] / distance_km) / 3.0)
        factors.append(
            FactorEvaluation(
                key="cctv_mapped",
                label="Publicly mapped CCTV locations",
                weight=weights["cctv_mapped"],
                raw_value_label=f"{counts['cctv']} publicly mapped camera(s)",
                normalized_score=round(cctv_score, 3),
                status="known",
                explanation=(
                    "Publicly mapped CCTV location only — unknown operational status; does not prove "
                    "recording or active monitoring."
                ),
                source="OpenStreetMap Overpass (public surveillance tags)",
                fetched_at=corridor_evidence.fetched_at,
            )
        )

    # 6. Data freshness & source reliability
    if is_demo_data:
        fresh_score = 0.2
        fresh_label = "Simulated preview"
        fresh_exp = "Simulated demo routes used for offline UI preview only."
    elif places_available:
        fresh_score = 1.0
        fresh_label = "Live routing & live OSM places"
        fresh_exp = "Freshly retrieved mode-specific routing and OSM facility data."
    else:
        fresh_score = 0.5
        fresh_label = "Live routing, places unavailable"
        fresh_exp = "Routing geometry is live; nearby facility & lighting data unavailable."

    factors.append(
        FactorEvaluation(
            key="data_freshness",
            label="Data freshness & source reliability",
            weight=weights["data_freshness"],
            raw_value_label=fresh_label,
            normalized_score=fresh_score,
            status="known",
            explanation=fresh_exp,
            source=f"{route.provider} + Overpass",
            fetched_at=route.fetched_at,
        )
    )

    return (
        factors,
        unknown_factors,
        counts,
        open_at_passage_count,
        verified_24_7_count,
        unknown_hours_count,
        counts["cctv"],
        is_eligible,
        ineligible_reason,
    )


def score_and_classify_routes(
    raw_routes: list[RawRoute],
    corridor_evidence: CorridorEvidence | None,
    travel_mode: TravelMode,
    departure_dt: datetime,
    timezone_name: str,
    settings: Settings,
    max_detour_ratio: float = 1.35,
    corridor_width_m: float | None = None,
    segment_length_m: float | None = None,
    tea_stop_discovery: bool = False,
    selected_tea_stop: TeaStopItem | None = None,
    is_demo_data: bool = False,
) -> tuple[list[RouteComparisonItem], str | None, str | None, str]:
    """Score candidate routes with mode-specific, time-aware Night Score and assign roles."""
    if not raw_routes:
        return [], None, None, "No routes available to compare."

    weights = MODE_WEIGHT_PROFILES[travel_mode]
    total_weight = sum(weights.values())
    fastest_duration = min(r.duration_s for r in raw_routes)
    fastest_route = min(raw_routes, key=lambda r: r.duration_s)

    def_corridor, def_segment, eff_decay = _mode_corridor_and_segments(travel_mode, settings)
    eff_corridor = corridor_width_m or def_corridor
    eff_segment = segment_length_m or def_segment
    calculated_at = datetime.now(timezone.utc).isoformat()

    staged: list[dict] = []
    for r in raw_routes:
        places_input = corridor_evidence.places if corridor_evidence else []
        route_places, distribution = evaluate_places_and_distribution(
            places=places_input,
            geometry=r.geometry,
            route_distance_m=r.distance_m,
            route_duration_s=r.duration_s,
            departure_dt=departure_dt,
            timezone_name=timezone_name,
            travel_mode=travel_mode,
            corridor_width_m=eff_corridor,
            segment_length_m=eff_segment,
            distance_decay_m=eff_decay,
            dedup_distance_m=settings.dedup_distance_m,
        )

        tea_stops: list[TeaStopItem] = []
        if tea_stop_discovery and places_input:
            tea_stops = discover_tea_stops_for_route(
                places=places_input,
                geometry=r.geometry,
                route_duration_s=r.duration_s,
                departure_dt=departure_dt,
                timezone_name=timezone_name,
                travel_mode=travel_mode,
                near_route_meters=settings.tea_near_route_meters,
                max_detour_minutes=settings.tea_max_detour_minutes,
            )

        (
            factors,
            unknown_factors,
            counts,
            open_at_passage,
            verified_24_7,
            unknown_hours,
            cctv_count,
            infra_eligible,
            infra_reason,
        ) = _evaluate_route_factors(
            route=r,
            route_places=route_places,
            distribution=distribution,
            corridor_evidence=corridor_evidence,
            travel_mode=travel_mode,
            weights=weights,
            is_demo_data=is_demo_data,
        )

        known_weight_sum = sum(
            f.weight for f in factors if f.status == "known" and f.normalized_score is not None
        )
        weighted_known_score = sum(
            f.weight * f.normalized_score
            for f in factors
            if f.status == "known" and f.normalized_score is not None
        )
        completeness = round(_clamp01(known_weight_sum / total_weight), 2)
        raw_numeric = (
            round((weighted_known_score / known_weight_sum) * 100.0, 1)
            if known_weight_sum > 0
            else None
        )

        if completeness >= settings.min_confidence_for_numeric_score and raw_numeric is not None:
            night_score = raw_numeric
            provisional_score = None
            score_status: Literal["scored", "insufficient_data"] = "scored"
            score_display = f"{round(night_score)} / 100"
        else:
            night_score = None
            provisional_score = raw_numeric
            score_status = "insufficient_data"
            score_display = "Not enough data"

        detour_ratio = round(r.duration_s / max(1.0, fastest_duration), 3)
        detour_minutes = round((r.duration_s - fastest_duration) / 60.0, 1)
        exceeds_limit = detour_ratio > max_detour_ratio

        is_eligible = infra_eligible and not exceeds_limit
        ineligible_reason = infra_reason
        if exceeds_limit and not ineligible_reason:
            ineligible_reason = (
                f"Exceeds max detour tolerance ({detour_ratio:.2f}x > {max_detour_ratio:.2f}x fastest)."
            )

        arrival_dt = departure_dt + timedelta(seconds=r.duration_s)
        sources = [r.provider]
        if corridor_evidence and corridor_evidence.status.status == "ok" and not is_demo_data:
            sources.append("OpenStreetMap Overpass")

        staged.append(
            {
                "raw": r,
                "places": route_places,
                "tea_stops": tea_stops,
                "distribution": distribution,
                "factors": factors,
                "unknown": unknown_factors,
                "counts": counts,
                "open_at_passage": open_at_passage,
                "verified_24_7": verified_24_7,
                "unknown_hours": unknown_hours,
                "cctv_count": cctv_count,
                "night_score": night_score,
                "provisional_score": provisional_score,
                "score_status": score_status,
                "score_display": score_display,
                "completeness": completeness,
                "detour_ratio": detour_ratio,
                "detour_minutes": detour_minutes,
                "exceeds_limit": exceeds_limit,
                "is_eligible": is_eligible,
                "ineligible_reason": ineligible_reason,
                "arrival_dt": arrival_dt,
                "sources": sources,
            }
        )

    eligible = [item for item in staged if item["is_eligible"]]
    if not eligible:
        eligible = staged

    winner = max(
        eligible,
        key=lambda item: (
            1 if item["night_score"] is not None else 0,
            item["night_score"]
            if item["night_score"] is not None
            else (item["provisional_score"] or -1.0),
            item["completeness"],
            -item["raw"].duration_s,
        ),
    )
    recommended_id = winner["raw"].id
    fastest_id = fastest_route.id

    comparison_items: list[RouteComparisonItem] = []
    for item in staged:
        r: RawRoute = item["raw"]
        is_rec = r.id == recommended_id
        is_fastest = r.id == fastest_id

        if is_fastest:
            role: Literal["fastest", "safety_preferred", "alternative"] = "fastest"
            label = (
                f"Via {selected_tea_stop.name}"
                if selected_tea_stop
                else "Conventional Route · Recommended"
                if is_rec
                else "Conventional Fastest Route"
            )
        elif is_rec:
            role = "safety_preferred"
            label = "Safety-Preferred Route"
        else:
            role = "alternative"
            label = "Alternative Route"

        dist_m: DistributionMetrics = item["distribution"]
        summary = (
            f"{item['open_at_passage']} open at passage · "
            f"{dist_m.covered_segments}/{dist_m.segment_count} segments covered · "
            f"max gap {round(dist_m.max_unsupported_gap_m)} m"
        )

        comparison_items.append(
            RouteComparisonItem(
                id=r.id,
                role=role,
                color_hex=ROUTE_COLORS[role],
                label=label,
                travel_mode=travel_mode,
                mode_experimental_notice=r.mode_experimental_notice,
                departure_time=departure_dt.isoformat(),
                estimated_arrival_time=item["arrival_dt"].isoformat(),
                geometry=r.geometry,
                distance_m=round(r.distance_m, 1),
                duration_s=round(r.duration_s, 1),
                detour_ratio=item["detour_ratio"],
                detour_minutes=item["detour_minutes"],
                exceeds_detour_limit=item["exceeds_limit"],
                is_eligible=item["is_eligible"],
                ineligibility_reason=item["ineligible_reason"],
                night_score=item["night_score"],
                provisional_score=item["provisional_score"],
                score_status=item["score_status"],
                score_display=item["score_display"],
                data_completeness=item["completeness"],
                confidence_label=_confidence_label(
                    item["completeness"], settings.min_confidence_for_numeric_score
                ),
                distribution=dist_m,
                factors=item["factors"],
                unknown_factors=item["unknown"],
                nearby_places=item["places"],
                tea_stops=item["tea_stops"],
                selected_tea_stop=selected_tea_stop,
                place_counts=item["counts"],
                open_at_passage_count=item["open_at_passage"],
                verified_24_7_count=item["verified_24_7"],
                unknown_hours_count=item["unknown_hours"],
                cctv_count=item["cctv_count"],
                steps=r.steps,
                provider=r.provider,
                data_sources=item["sources"],
                calculated_at=calculated_at,
                summary=summary,
            )
        )

    comparison_items.sort(
        key=lambda c: (
            0 if c.id == recommended_id else (1 if c.id == fastest_id else 2),
            c.duration_s,
        )
    )

    win_dist: DistributionMetrics = winner["distribution"]
    stop_prefix = f"Route includes tea stop '{selected_tea_stop.name}'. " if selected_tea_stop else ""
    if winner["score_status"] == "insufficient_data":
        explanation = (
            f"{stop_prefix}Not enough facility/lighting evidence is currently available "
            f"({round(winner['completeness'] * 100)}% completeness) to compute a definitive Night Score for {travel_mode}. "
            f"Showing the fastest eligible route ({round(winner['raw'].duration_s / 60.0, 1)} min)."
        )
    elif recommended_id == fastest_id:
        explanation = (
            f"{stop_prefix}The conventional {travel_mode} route scored highest ({winner['score_display']}, "
            f"{_confidence_label(winner['completeness'], settings.min_confidence_for_numeric_score)} confidence), "
            f"with {winner['open_at_passage']} businesses open at passage time across "
            f"{win_dist.covered_segments}/{win_dist.segment_count} segments "
            f"(max gap {round(win_dist.max_unsupported_gap_m)} m)."
        )
    else:
        explanation = (
            f"{stop_prefix}Recommended over the conventional {travel_mode} route (+{winner['detour_minutes']} min "
            f"within your {int((max_detour_ratio - 1.0) * 100)}% detour limit) with a Night Score of {winner['score_display']}: "
            f"{winner['open_at_passage']} businesses open at passage time across "
            f"{win_dist.covered_segments}/{win_dist.segment_count} segments "
            f"(max unsupported gap {round(win_dist.max_unsupported_gap_m)} m)."
        )

    return comparison_items, recommended_id, fastest_id, explanation
