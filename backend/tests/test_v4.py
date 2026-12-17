"""v4.0 acceptance tests: Car/Motorbike/Walking modes, Kalady search honesty, & tea stops."""

from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_active_settings, get_settings
from app.main import app
from app.models import LatLng, PlaceItem, ServiceStatus, TeaStopItem
from app.services.geocoding import search_places_structured
from app.services.places import CorridorEvidence, discover_tea_stops_for_route
from app.services.routing import decode_polyline, fetch_routes
from app.services.scoring import score_and_classify_routes


def _settings(tmp_path: Path, **overrides) -> Settings:
    return Settings(
        sqlite_db_path=str(tmp_path / "v4.db"),
        secrets_file_path=str(tmp_path / "secrets.json"),
        **overrides,
    )


@pytest.mark.asyncio
async def test_search_honesty_rejects_false_school_match_for_kalady_st_cinemas(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)

    def mock_transport(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        q = req.url.params.get("q", "")
        if "nominatim" in url:
            if "angamaly" in q.lower():
                return httpx.Response(
                    200,
                    json=[
                        {
                            "display_name": "Angamaly, Ernakulam, Kerala, India",
                            "name": "Angamaly",
                            "lat": "10.1910",
                            "lon": "76.3874",
                            "type": "town",
                            "category": "place",
                        }
                    ],
                )
            return httpx.Response(200, json=[])
        if "photon" in url:
            # Simulate Photon returning an unrelated school on "Kalady St Cinemas"
            return httpx.Response(
                200,
                json={
                    "features": [
                        {
                            "geometry": {"coordinates": [76.4357, 10.1629]},
                            "properties": {
                                "name": "St Joseph's Girls High School Chengal Kalady",
                                "city": "Aluva",
                                "osm_value": "school",
                                "osm_key": "amenity",
                            },
                        }
                    ]
                },
            )
        return httpx.Response(404, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(mock_transport)) as client:
        ok_res = await search_places_structured("Angamaly", settings, client=client)
        assert ok_res.exact_match_found is True
        assert ok_res.results[0].short_name == "Angamaly"

        miss_res = await search_places_structured("Kalady St Cinemas", settings, client=client)
        assert miss_res.exact_match_found is False
        assert miss_res.results == []
        assert "Could not find" in (miss_res.notice or "")


@pytest.mark.asyncio
async def test_motorbike_uses_valhalla_motorcycle_and_decodes_polyline6(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    # Two-point polyline6 around (10.191, 76.3874) -> (10.1687, 76.4429)
    # Build via simple encoder inline
    def encode6(pts):
        out = []
        plat = plng = 0
        for lat, lng in pts:
            ilat, ilng = round(lat * 1e6), round(lng * 1e6)
            for v in (ilat - plat, ilng - plng):
                v = ~(v << 1) if v < 0 else (v << 1)
                while v >= 0x20:
                    out.append(chr((0x20 | (v & 0x1F)) + 63))
                    v >>= 5
                out.append(chr(v + 63))
            plat, plng = ilat, ilng
        return "".join(out)

    shape = encode6([(10.191, 76.3874), (10.1687, 76.4429)])
    decoded = decode_polyline(shape, precision=6)
    assert len(decoded) == 2
    assert abs(decoded[0][1] - 10.191) < 1e-4

    def valhalla_handler(req: httpx.Request) -> httpx.Response:
        import json as _json

        body = _json.loads(req.content.decode())
        assert body["costing"] == "motorcycle"
        return httpx.Response(
            200,
            json={
                "trip": {
                    "summary": {"length": 7.14, "time": 1044.0},
                    "legs": [
                        {
                            "shape": shape,
                            "maneuvers": [
                                {
                                    "instruction": "Ride east toward Kalady.",
                                    "length": 7.14,
                                    "time": 1044.0,
                                    "begin_shape_index": 0,
                                    "street_names": ["MC Road"],
                                    "type": 1,
                                }
                            ],
                        }
                    ],
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(valhalla_handler)) as client:
        routes = await fetch_routes(
            LatLng(lat=10.191, lng=76.3874),
            LatLng(lat=10.1687, lng=76.4429),
            travel_mode="motorbike",
            settings=settings,
            client=client,
        )
        assert len(routes) == 1
        assert routes[0].travel_mode == "motorbike"
        assert "Motorcycle" in routes[0].provider
        assert routes[0].steps[0].instruction == "Ride east toward Kalady."


def test_tea_stop_discovery_toggle_and_waypoint_recalculation(
    tmp_path: Path, monkeypatch
) -> None:
    base = _settings(tmp_path)
    app.dependency_overrides[get_settings] = lambda: base
    app.dependency_overrides[get_active_settings] = lambda: base

    from app.services.routing import RawRoute
    from app.models import NavigationStep

    async def mock_fetch_routes(origin, destination, travel_mode, settings, waypoints=None, client=None):
        wp = waypoints or []
        if wp:
            geom = [
                [origin.lng, origin.lat],
                [wp[0].lng, wp[0].lat],
                [destination.lng, destination.lat],
            ]
            return [
                RawRoute(
                    id="route-wp-1",
                    travel_mode=travel_mode,
                    geometry=geom,
                    distance_m=3600.0,
                    duration_s=1500.0,
                    steps=[
                        NavigationStep(
                            instruction="Stop at Kalady Tea Stall then continue",
                            distance_m=3600.0,
                            duration_s=1500.0,
                            location=origin,
                        )
                    ],
                    road_classes=["primary"],
                    provider="Valhalla Motorcycle",
                    fetched_at="2026-12-17T04:00:00Z",
                )
            ]
        return [
            RawRoute(
                id="route-base-1",
                travel_mode=travel_mode,
                geometry=[[76.3874, 10.1910], [76.4429, 10.1687]],
                distance_m=3200.0,
                duration_s=1200.0,
                steps=[],
                road_classes=["primary"],
                provider="Valhalla Motorcycle",
                fetched_at="2026-12-17T04:00:00Z",
            )
        ]

    async def mock_corridor(geoms, settings, client=None):
        return CorridorEvidence(
            places=[
                PlaceItem(
                    id="osm-node-99",
                    name="Kalady Tea Stall",
                    category="tea_shop",
                    lat=10.1798,
                    lng=76.4150,
                    distance_to_route_m=0.0,
                    opening_status="unknown",
                    opening_hours_raw=None,
                    source="OpenStreetMap Overpass",
                    source_id="osm-node-99",
                    fetched_at="2026-12-17T04:00:00Z",
                    data_confidence="medium",
                )
            ],
            lit_yes_count=0,
            lit_no_count=0,
            pedestrian_way_count=0,
            sidewalk_way_count=0,
            status=ServiceStatus(name="Overpass", status="ok", message="OK"),
            fetched_at="2026-12-17T04:00:00Z",
        )

    monkeypatch.setattr("app.main.fetch_routes", mock_fetch_routes)
    monkeypatch.setattr("app.main.fetch_corridor_evidence", mock_corridor)

    try:
        client = TestClient(app)
        # 1. Tea discovery OFF -> no tea stops returned
        off_res = client.post(
            "/api/routes",
            json={
                "origin": {"lat": 10.1910, "lng": 76.3874},
                "destination": {"lat": 10.1687, "lng": 76.4429},
                "travel_mode": "motorbike",
                "tea_stop_discovery": False,
            },
        )
        assert off_res.status_code == 200
        assert off_res.json()["tea_stops_available"] is False
        assert off_res.json()["routes"][0]["tea_stops"] == []

        # 2. Tea discovery ON -> discovers tea shop with Hours unknown
        on_res = client.post(
            "/api/routes",
            json={
                "origin": {"lat": 10.1910, "lng": 76.3874},
                "destination": {"lat": 10.1687, "lng": 76.4429},
                "travel_mode": "motorbike",
                "tea_stop_discovery": True,
            },
        )
        assert on_res.status_code == 200
        on_data = on_res.json()
        assert on_data["tea_stops_available"] is True
        stops = on_data["routes"][0]["tea_stops"]
        assert len(stops) == 1
        assert stops[0]["marker"] == "🫖"
        assert stops[0]["opening_status"] == "unknown"

        # 3. Add tea stop -> recalculates genuine waypoint route & Night Score
        add_res = client.post(
            "/api/routes/route-base-1/add-stop",
            json={
                "origin": {"lat": 10.1910, "lng": 76.3874},
                "destination": {"lat": 10.1687, "lng": 76.4429},
                "travel_mode": "motorbike",
                "tea_stop": stops[0],
            },
        )
        assert add_res.status_code == 200
        added = add_res.json()
        assert added["active_tea_stop"]["name"] == "Kalady Tea Stall"
        assert len(added["routes"][0]["geometry"]) == 3
        assert "Kalady Tea Stall" in added["routes"][0]["label"]
    finally:
        app.dependency_overrides.clear()


def test_corridor_defaults_and_route_thirds_distribution(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    dep = datetime(2026, 12, 17, 21, 0, tzinfo=ZoneInfo("Asia/Kolkata"))
    from app.services.routing import RawRoute

    # Straight 3km walking route with shops only in the first third (0..1km)
    r_clustered = RawRoute(
        id="r-cluster",
        travel_mode="walking",
        geometry=[[76.3874, 10.160], [76.3874, 10.187]],
        distance_m=3000.0,
        duration_s=2200.0,
        steps=[],
        road_classes=["footway"],
        provider="FOSSGIS OSRM Foot",
        fetched_at="2026-12-17T04:00:00Z",
    )
    places = [
        PlaceItem(
            id=f"p{i}",
            name=f"Origin Shop {i}",
            category="shop_restaurant",
            lat=10.161 + i * 0.001,
            lng=76.3874,
            distance_to_route_m=0.0,
            opening_hours_raw="24/7",
            source="OpenStreetMap Overpass",
            source_id=f"p{i}",
            fetched_at="2026-12-17T04:00:00Z",
            data_confidence="high",
        )
        for i in range(4)
    ]
    ev = CorridorEvidence(
        places=places,
        lit_yes_count=0,
        lit_no_count=0,
        pedestrian_way_count=2,
        sidewalk_way_count=2,
        status=ServiceStatus(name="Overpass", status="ok", message="OK"),
        fetched_at="2026-12-17T04:00:00Z",
    )
    routes, _, _, _ = score_and_classify_routes(
        [r_clustered],
        corridor_evidence=ev,
        travel_mode="walking",
        departure_dt=dep,
        timezone_name="Asia/Kolkata",
        settings=settings,
    )
    thirds = routes[0].distribution.thirds_coverage
    assert thirds[0] > 0.0
    assert thirds[2] == 0.0  # Last third has zero support
