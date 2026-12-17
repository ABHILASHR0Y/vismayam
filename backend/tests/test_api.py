"""API integration tests for SafeRoute v2.0 endpoints and failure handling."""

from pathlib import Path
from fastapi.testclient import TestClient

from app.config import Settings, get_active_settings
from app.main import app
from app.models import LatLng, NavigationStep, ServiceStatus
from app.services.geocoding import GeocodingServiceError
from app.services.places import CorridorEvidence
from app.services.routing import RawRoute, RoutingServiceError


def _override_settings(tmp_path: Path) -> Settings:
    return Settings(sqlite_db_path=str(tmp_path / "test_saferoute_v2.db"))


def test_health_and_provider_config(tmp_path: Path) -> None:
    app.dependency_overrides[get_active_settings] = lambda: _override_settings(tmp_path)
    try:
        client = TestClient(app)
        res = client.get("/api/health")
        assert res.status_code == 200
        assert res.json()["version"] == "4.0"

        cfg = client.get("/api/config/providers")
        assert cfg.status_code == 200
        data = cfg.json()
        assert "walking" in data["mode_weight_profiles"]
        assert "car" in data["mode_weight_profiles"]
        assert "motorbike" in data["mode_weight_profiles"]
    finally:
        app.dependency_overrides.clear()


def test_compare_routes_returns_502_when_routing_fails(
    tmp_path: Path, monkeypatch
) -> None:
    async def mock_fetch_routes(*args, **kwargs):
        raise RoutingServiceError("Routing service unavailable")

    monkeypatch.setattr("app.main.fetch_routes", mock_fetch_routes)
    app.dependency_overrides[get_active_settings] = lambda: _override_settings(tmp_path)
    try:
        client = TestClient(app)
        res = client.post(
            "/api/routes/compare",
            json={
                "origin": {"lat": 9.9312, "lng": 76.2673},
                "destination": {"lat": 9.9816, "lng": 76.2999},
                "travel_mode": "walking",
                "timezone_name": "Asia/Kolkata",
            },
        )
        assert res.status_code == 502
        assert "Routing service unavailable" in res.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_compare_routes_handles_places_failure_with_not_enough_data(
    tmp_path: Path, monkeypatch
) -> None:
    async def mock_fetch_routes(*args, **kwargs):
        return [
            RawRoute(
                id="route-1",
                travel_mode="walking",
                geometry=[[76.2673, 9.9312], [76.2999, 9.9816]],
                distance_m=6200.0,
                duration_s=4800.0,
                steps=[
                    NavigationStep(
                        instruction="Head north",
                        distance_m=6200.0,
                        duration_s=4800.0,
                        location=LatLng(lat=9.9312, lng=76.2673),
                    )
                ],
                road_classes=[],
                provider="FOSSGIS OSRM Foot (OpenStreetMap)",
                fetched_at="2026-12-16T06:00:00Z",
            )
        ]

    async def mock_fetch_places(*args, **kwargs):
        return CorridorEvidence(
            places=[],
            lit_yes_count=0,
            lit_no_count=0,
            pedestrian_way_count=0,
            sidewalk_way_count=0,
            status=ServiceStatus(
                name="Nearby Places (Overpass)",
                status="unavailable",
                message="Overpass timed out",
            ),
            fetched_at="2026-12-16T06:00:00Z",
        )

    monkeypatch.setattr("app.main.fetch_routes", mock_fetch_routes)
    monkeypatch.setattr("app.main.fetch_corridor_evidence", mock_fetch_places)
    app.dependency_overrides[get_active_settings] = lambda: _override_settings(tmp_path)
    try:
        client = TestClient(app)
        res = client.post(
            "/api/routes/compare",
            json={
                "origin": {"lat": 9.9312, "lng": 76.2673},
                "destination": {"lat": 9.9816, "lng": 76.2999},
                "travel_mode": "walking",
                "departure_time": "2026-12-16T22:15:00",
                "timezone_name": "Asia/Kolkata",
            },
        )
        assert res.status_code == 200
        payload = res.json()
        assert payload["travel_mode"] == "walking"
        assert payload["routes"][0]["score_display"] == "Not enough data"
        assert payload["routes"][0]["night_score"] is None
        assert any(s["status"] == "unavailable" for s in payload["services"])
    finally:
        app.dependency_overrides.clear()


def test_geocode_error_returns_502(tmp_path: Path, monkeypatch) -> None:
    async def mock_search(*args, **kwargs):
        raise GeocodingServiceError("Rate limited by Nominatim")

    monkeypatch.setattr("app.main.search_places_structured", mock_search)
    app.dependency_overrides[get_active_settings] = lambda: _override_settings(tmp_path)
    try:
        client = TestClient(app)
        res = client.get("/api/geocode", params={"q": "MG Road"})
        assert res.status_code == 502
        assert "Rate limited" in res.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_saved_places_and_preferences_crud(tmp_path: Path) -> None:
    app.dependency_overrides[get_active_settings] = lambda: _override_settings(tmp_path)
    try:
        client = TestClient(app)
        create_res = client.post(
            "/api/saved-places",
            json={
                "label": "Central Library",
                "display_name": "Central Public Library, Kochi",
                "lat": 9.967,
                "lng": 76.288,
                "kind": "favourite",
            },
        )
        assert create_res.status_code == 200
        created = create_res.json()

        del_res = client.delete(f"/api/saved-places/{created['id']}")
        assert del_res.status_code == 200

        pref_put = client.put(
            "/api/preferences",
            json={
                "max_detour_ratio": 1.25,
                "travel_mode": "car",
                "include_places": True,
                "tea_stop_discovery": True,
            },
        )
        assert pref_put.status_code == 200
        pref_get = client.get("/api/preferences")
        assert pref_get.status_code == 200
        assert pref_get.json()["travel_mode"] == "car"
        assert pref_get.json()["tea_stop_discovery"] is True
        assert pref_get.json()["max_detour_ratio"] == 1.25
    finally:
        app.dependency_overrides.clear()
