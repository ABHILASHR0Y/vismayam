"""Comprehensive unit tests for SafeRoute v2.0 Night Score, distribution, hours & modes."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.config import Settings
from app.models import LatLng, NavigationStep, PlaceItem, ServiceStatus
from app.services.opening_hours import evaluate_opening_hours_at
from app.services.places import (
    CorridorEvidence,
    _categorize_osm_tags,
    deduplicate_places,
    evaluate_places_and_distribution,
)
from app.services.routing import RawRoute
from app.services.scoring import score_and_classify_routes


def _make_straight_route(
    rid: str,
    lng_offset: float,
    distance_m: float = 3000.0,
    duration_s: float = 1800.0,
    travel_mode: str = "walking",
    road_classes: list[str] | None = None,
) -> RawRoute:
    # ~3km north-south corridor along lat 9.9312..9.9582 at lng 76.2673 + offset
    lng = 76.2673 + lng_offset
    return RawRoute(
        id=rid,
        travel_mode=travel_mode,  # type: ignore[arg-type]
        geometry=[
            [lng, 9.9312],
            [lng, 9.9402],
            [lng, 9.9492],
            [lng, 9.9582],
        ],
        distance_m=distance_m,
        duration_s=duration_s,
        steps=[
            NavigationStep(
                instruction="Continue",
                distance_m=distance_m,
                duration_s=duration_s,
                road_name="Corridor Road",
                road_class=", ".join(road_classes) if road_classes else "footway",
                maneuver_type="depart",
                location=LatLng(lat=9.9312, lng=lng),
            )
        ],
        road_classes=road_classes if road_classes is not None else ["footway"],
        provider="FOSSGIS OSRM Foot (OpenStreetMap)" if travel_mode == "walking" else "OSRM Driving",
        fetched_at=datetime.now(timezone.utc).isoformat(),
    )


def _make_place(
    pid: str,
    name: str,
    category: str,
    lat: float,
    lng: float,
    hours: str | None = "24/7",
) -> PlaceItem:
    return PlaceItem(
        id=pid,
        name=name,
        category=category,  # type: ignore[arg-type]
        lat=lat,
        lng=lng,
        distance_to_route_m=0.0,
        opening_status="unknown",
        opening_hours_raw=hours,
        source="OpenStreetMap Overpass",
        fetched_at="2026-12-16T12:00:00Z",
    )


def test_time_aware_opening_hours_overnight_24_7_and_passage_closing() -> None:
    tz = "Asia/Kolkata"
    tz_obj = ZoneInfo(tz)

    # 1. Open at departure (20:50), closed by passage time (21:15)
    assert evaluate_opening_hours_at("Mo-Su 09:00-21:00", datetime(2026, 12, 16, 20, 50, tzinfo=tz_obj), tz) == ("open", False)
    assert evaluate_opening_hours_at("Mo-Su 09:00-21:00", datetime(2026, 12, 16, 21, 15, tzinfo=tz_obj), tz) == ("closed", False)

    # 2. Overnight shift crossing midnight: Fr-Sa 22:00-04:00 evaluated on Sunday 01:30
    sunday_0130 = datetime(2026, 12, 20, 1, 30, tzinfo=tz_obj)
    assert evaluate_opening_hours_at("Fr-Sa 22:00-04:00", sunday_0130, tz) == ("open", False)

    # 3. 24/7 verified
    assert evaluate_opening_hours_at("24/7", sunday_0130, tz) == ("open", True)

    # 4. Missing or ambiguous hours -> unknown
    assert evaluate_opening_hours_at(None, sunday_0130, tz) == ("unknown", False)
    assert evaluate_opening_hours_at("sunrise-sunset", sunday_0130, tz) == ("unknown", False)
    assert evaluate_opening_hours_at("Mo-Fr 09:00-18:00; PH off", sunday_0130, tz) == ("unknown", False)


def test_facility_open_at_departure_but_closed_at_passage_time_on_route() -> None:
    # 40-minute walking trip departing 20:40; shop near end (9.958) closes at 21:00 -> passage ~21:20
    route = _make_straight_route("r1", 0.0, distance_m=3000.0, duration_s=2400.0, travel_mode="walking")
    dep = datetime(2026, 12, 16, 20, 40, tzinfo=ZoneInfo("Asia/Kolkata"))
    early_shop = _make_place("p1", "Early Stop", "shop_restaurant", 9.9320, 76.2673, "Mo-Su 08:00-21:00")
    late_shop = _make_place("p2", "Destination Bakery", "shop_restaurant", 9.9580, 76.2673, "Mo-Su 08:00-21:00")

    matched, _ = evaluate_places_and_distribution(
        places=[early_shop, late_shop],
        geometry=route.geometry,
        route_distance_m=route.distance_m,
        route_duration_s=route.duration_s,
        departure_dt=dep,
        timezone_name="Asia/Kolkata",
        travel_mode="walking",
        corridor_width_m=130.0,
        segment_length_m=300.0,
        distance_decay_m=85.0,
    )
    by_id = {m.id: m for m in matched}
    assert by_id["p1"].opening_status == "open"     # ~20:41 passage
    assert by_id["p2"].opening_status == "closed"   # ~21:19 passage


def test_distributed_fewer_shops_beats_many_clustered_shops() -> None:
    settings = Settings()
    dep = datetime(2026, 12, 16, 22, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    r_clustered = _make_straight_route("r-clustered", 0.0, distance_m=3000.0, duration_s=2000.0)
    r_distributed = _make_straight_route("r-dist", 0.02, distance_m=3000.0, duration_s=2100.0)

    # 10 shops ALL clustered in the very first 200m of r_clustered (around lat 9.9315)
    clustered_places = [
        _make_place(f"c{i}", f"Cluster Cafe {i}", "shop_restaurant", 9.9313 + i * 0.00015, 76.2673 + i * 0.00025, "24/7")
        for i in range(10)
    ]
    # Only 6 shops evenly spread across the entire 3 km length of r_distributed
    distributed_places = [
        _make_place(f"d{i}", f"Spread Shop {i}", "shop_restaurant", 9.9325 + i * 0.0048, 76.2873, "24/7")
        for i in range(6)
    ]

    ev = CorridorEvidence(
        places=clustered_places + distributed_places,
        lit_yes_count=0,
        lit_no_count=0,
        pedestrian_way_count=2,
        sidewalk_way_count=2,
        status=ServiceStatus(name="Overpass", status="ok", message="OK"),
        fetched_at="2026-12-16T12:00:00Z",
    )

    routes, rec_id, fast_id, _ = score_and_classify_routes(
        [r_clustered, r_distributed],
        corridor_evidence=ev,
        travel_mode="walking",
        departure_dt=dep,
        timezone_name="Asia/Kolkata",
        settings=settings,
    )

    assert fast_id == "r-clustered"
    assert rec_id == "r-dist"
    by_id = {r.id: r for r in routes}
    assert by_id["r-dist"].night_score is not None and by_id["r-clustered"].night_score is not None
    assert by_id["r-dist"].night_score > by_id["r-clustered"].night_score
    assert by_id["r-dist"].distribution.segment_coverage_ratio > by_id["r-clustered"].distribution.segment_coverage_ratio
    assert by_id["r-clustered"].distribution.max_unsupported_gap_m > by_id["r-dist"].distribution.max_unsupported_gap_m


def test_deduplication_and_cctv_privacy_caveat() -> None:
    p1 = _make_place("1", "Apollo Pharmacy", "pharmacy", 9.9400, 76.2673, None)
    p2 = _make_place("2", "Apollo Pharmacy MG Road", "pharmacy", 9.94008, 76.26735, "24/7")
    deduped = deduplicate_places([p1, p2], dedup_distance_m=25.0)
    assert len(deduped) == 1
    assert deduped[0].opening_hours_raw == "24/7"

    # Private surveillance must be excluded; public camera gets cctv category
    assert _categorize_osm_tags({"man_made": "surveillance", "access": "private"}) is None
    assert _categorize_osm_tags({"man_made": "surveillance", "surveillance:type": "camera"}) == "cctv"


def test_walking_vs_driving_fuel_relevance_and_legality() -> None:
    settings = Settings()
    dep = datetime(2026, 12, 16, 22, 30, tzinfo=ZoneInfo("Asia/Kolkata"))

    r_walk_bad = _make_straight_route("r-hwy", 0.0, travel_mode="walking", road_classes=["motorway"])
    r_walk_ok = _make_straight_route("r-ped", 0.02, duration_s=2100.0, travel_mode="walking", road_classes=["footway"])

    # Place open fuel stations along r_walk_bad / driving route
    fuel_places = [
        _make_place(f"f{i}", f"Petrol Pump {i}", "fuel", 9.933 + i * 0.006, 76.2673, "24/7")
        for i in range(4)
    ]
    ev = CorridorEvidence(
        places=fuel_places,
        lit_yes_count=0,
        lit_no_count=0,
        pedestrian_way_count=1,
        sidewalk_way_count=1,
        status=ServiceStatus(name="Overpass", status="ok", message="OK"),
        fetched_at="2026-12-16T12:00:00Z",
    )

    walk_routes, walk_rec, _, _ = score_and_classify_routes(
        [r_walk_bad, r_walk_ok],
        corridor_evidence=ev,
        travel_mode="walking",
        departure_dt=dep,
        timezone_name="Asia/Kolkata",
        settings=settings,
    )
    walk_map = {r.id: r for r in walk_routes}
    assert walk_map["r-hwy"].is_eligible is False  # motorway ineligible for walking
    assert walk_rec == "r-ped"
    assert all(p.mode_relevance == "low" for p in walk_map["r-hwy"].nearby_places if p.category == "fuel")

    # Now evaluate driving on same corridor -> fuel relevance is high and motorway is eligible
    r_drv_1 = _make_straight_route("r-drv-1", 0.0, duration_s=300.0, travel_mode="driving", road_classes=["motorway"])
    r_drv_2 = _make_straight_route("r-drv-2", 0.02, duration_s=360.0, travel_mode="driving", road_classes=["secondary"])
    drv_routes, drv_rec, _, _ = score_and_classify_routes(
        [r_drv_1, r_drv_2],
        corridor_evidence=ev,
        travel_mode="driving",
        departure_dt=dep,
        timezone_name="Asia/Kolkata",
        settings=settings,
    )
    drv_map = {r.id: r for r in drv_routes}
    assert drv_map["r-drv-1"].is_eligible is True
    assert drv_rec == "r-drv-1"
    assert all(p.mode_relevance == "high" for p in drv_map["r-drv-1"].nearby_places if p.category == "fuel")


def test_fastest_blue_stays_recommended_when_it_scores_highest() -> None:
    settings = Settings()
    dep = datetime(2026, 12, 16, 22, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    r_fast = _make_straight_route("r-fast", 0.0, duration_s=1500.0, travel_mode="walking")
    r_alt = _make_straight_route("r-alt", 0.02, duration_s=1800.0, travel_mode="walking")

    places = [
        _make_place(f"s{i}", f"Night Shop {i}", "shop_restaurant", 9.933 + i * 0.005, 76.2673, "24/7")
        for i in range(5)
    ] + [_make_place("h1", "General Hospital", "hospital", 9.945, 76.2673, "24/7")]

    ev = CorridorEvidence(
        places=places,
        lit_yes_count=5,
        lit_no_count=0,
        pedestrian_way_count=3,
        sidewalk_way_count=3,
        status=ServiceStatus(name="Overpass", status="ok", message="OK"),
        fetched_at="2026-12-16T12:00:00Z",
    )

    routes, rec_id, fast_id, _ = score_and_classify_routes(
        [r_fast, r_alt],
        corridor_evidence=ev,
        travel_mode="walking",
        departure_dt=dep,
        timezone_name="Asia/Kolkata",
        settings=settings,
    )
    assert fast_id == "r-fast"
    assert rec_id == "r-fast"
    blue = next(r for r in routes if r.id == "r-fast")
    assert blue.role == "fastest"
    assert blue.color_hex == "#2563EB"
    assert blue.night_score is not None


def test_detour_limit_blocks_slow_safety_candidate() -> None:
    settings = Settings()
    dep = datetime(2026, 12, 16, 22, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    r_fast = _make_straight_route("r-fast", 0.0, duration_s=1000.0, travel_mode="walking")
    r_slow = _make_straight_route("r-slow", 0.02, duration_s=1800.0, travel_mode="walking")  # 1.8x > 1.35x

    places = [
        _make_place(f"s{i}", f"Shop {i}", "shop_restaurant", 9.933 + i * 0.005, 76.2873, "24/7")
        for i in range(5)
    ]
    ev = CorridorEvidence(
        places=places,
        lit_yes_count=0,
        lit_no_count=0,
        pedestrian_way_count=2,
        sidewalk_way_count=2,
        status=ServiceStatus(name="Overpass", status="ok", message="OK"),
        fetched_at="2026-12-16T12:00:00Z",
    )

    routes, rec_id, _, _ = score_and_classify_routes(
        [r_fast, r_slow],
        corridor_evidence=ev,
        travel_mode="walking",
        departure_dt=dep,
        timezone_name="Asia/Kolkata",
        settings=settings,
        max_detour_ratio=1.35,
    )
    assert rec_id == "r-fast"
    slow_item = next(r for r in routes if r.id == "r-slow")
    assert slow_item.exceeds_detour_limit is True
    assert slow_item.is_eligible is False


def test_insufficient_data_shows_not_enough_data() -> None:
    settings = Settings()
    dep = datetime(2026, 12, 16, 22, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    r1 = _make_straight_route("r1", 0.0, road_classes=[])
    ev = CorridorEvidence(
        places=[],
        lit_yes_count=0,
        lit_no_count=0,
        pedestrian_way_count=0,
        sidewalk_way_count=0,
        status=ServiceStatus(name="Overpass", status="unavailable", message="502"),
        fetched_at="2026-12-16T12:00:00Z",
    )
    routes, _, _, _ = score_and_classify_routes(
        [r1],
        corridor_evidence=ev,
        travel_mode="walking",
        departure_dt=dep,
        timezone_name="Asia/Kolkata",
        settings=settings,
    )
    assert routes[0].score_status == "insufficient_data"
    assert routes[0].night_score is None
    assert routes[0].score_display == "Not enough data"


def test_segmentation_sensitivity_to_corridor_and_segment_settings() -> None:
    route = _make_straight_route("r1", 0.0, distance_m=3000.0, duration_s=1800.0)
    dep = datetime(2026, 12, 16, 22, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    # Place 170m away from route: excluded by 120m corridor, included by 250m corridor
    far_place = _make_place("pfar", "Side Street Pharmacy", "pharmacy", 9.940, 76.2673 + 0.00155, "24/7")

    _, m_narrow = evaluate_places_and_distribution(
        [far_place],
        route.geometry,
        route.distance_m,
        route.duration_s,
        dep,
        "Asia/Kolkata",
        "walking",
        corridor_width_m=120.0,
        segment_length_m=300.0,
        distance_decay_m=85.0,
    )
    _, m_wide = evaluate_places_and_distribution(
        [far_place],
        route.geometry,
        route.distance_m,
        route.duration_s,
        dep,
        "Asia/Kolkata",
        "walking",
        corridor_width_m=250.0,
        segment_length_m=600.0,
        distance_decay_m=85.0,
    )
    assert m_narrow.deduplicated_facility_count == 0
    assert m_wide.deduplicated_facility_count == 1
    assert m_narrow.segment_count > m_wide.segment_count
