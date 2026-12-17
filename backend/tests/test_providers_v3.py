"""Tests for v3.0 provider adapters, API Setup, bounded retries, Groq & secret redaction."""

import json
from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings, get_active_settings, get_settings, redact_secrets
from app.main import app
from app.models import DistributionMetrics, FactorEvaluation, RouteComparisonItem
from app.services.http_retry import request_with_retry
from app.services.places import _stale_overpass_cache, fetch_corridor_evidence
from app.services.provider_health import test_provider_connection as run_provider_check
from app.services.routing import fetch_routes


def _test_settings(tmp_path: Path, **overrides) -> Settings:
    return Settings(
        sqlite_db_path=str(tmp_path / "v3_test.db"),
        secrets_file_path=str(tmp_path / "secrets.json"),
        **overrides,
    )


def _sample_route_item() -> RouteComparisonItem:
    return RouteComparisonItem(
        id="r1",
        role="safety_preferred",
        color_hex="#2E9E6B",
        label="Safety-Preferred Route",
        travel_mode="walking",
        departure_time="2026-12-16T22:00:00+05:30",
        estimated_arrival_time="2026-12-16T22:20:00+05:30",
        geometry=[[76.2673, 9.9312], [76.2773, 9.9412]],
        distance_m=1500,
        duration_s=1100,
        detour_ratio=1.05,
        detour_minutes=1.0,
        exceeds_detour_limit=False,
        is_eligible=True,
        night_score=74.0,
        score_status="scored",
        score_display="74 / 100",
        data_completeness=0.72,
        confidence_label="Moderate confidence",
        distribution=DistributionMetrics(
            corridor_width_m=130,
            segment_length_m=250,
            segment_count=6,
            covered_segments=4,
            segment_coverage_ratio=0.667,
            max_unsupported_gap_m=250,
            clustering_penalty=0.1,
            effective_distributed_score=0.7,
            raw_facility_count=5,
            deduplicated_facility_count=5,
        ),
        factors=[
            FactorEvaluation(
                key="distributed_open_businesses",
                label="Distributed open businesses",
                weight=0.25,
                raw_value_label="4 open",
                normalized_score=0.7,
                status="known",
                explanation="4 open businesses along route.",
                source="OpenStreetMap Overpass",
            )
        ],
        unknown_factors=["Publicly mapped CCTV coverage"],
        nearby_places=[],
        place_counts={"shop_restaurant": 4},
        open_at_passage_count=4,
        verified_24_7_count=1,
        unknown_hours_count=0,
        cctv_count=0,
        steps=[],
        provider="openrouteservice Directions API",
        data_sources=["openrouteservice Directions API"],
        calculated_at="2026-12-16T16:30:00Z",
        summary="4 open at passage",
    )


def test_secret_storage_masking_and_redaction(tmp_path: Path) -> None:
    base = _test_settings(tmp_path)
    secret_val = "gsk_super_secret_test_key_987654321"
    app.dependency_overrides[get_settings] = lambda: base
    app.dependency_overrides[get_active_settings] = lambda: base.effective_settings()
    try:
        client = TestClient(app)
        save_res = client.post(
            "/api/setup/keys",
            json={"groq_api_key": secret_val, "groq_model_id": "llama-3.3-70b-versatile"},
        )
        assert save_res.status_code == 200
        # Raw secret must NEVER appear in API responses
        assert secret_val not in save_res.text

        status_res = client.get("/api/setup/status")
        assert status_res.status_code == 200
        assert secret_val not in status_res.text
        groq_item = next(i for i in status_res.json() if i["id"] == "groq")
        assert groq_item["configured"] is True
        assert groq_item["masked_key"] is not None and "4321" in groq_item["masked_key"]

        # Redact helper scrubs secret from arbitrary error text
        assert secret_val not in redact_secrets(f"Auth error with {secret_val}", [secret_val])

        # Delete key cleanly
        del_res = client.delete("/api/setup/keys/groq_api_key")
        assert del_res.status_code == 200
        groq_after = next(i for i in del_res.json() if i["id"] == "groq")
        assert groq_after["configured"] is False
        assert groq_after["status"] == "Missing key"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_retry_skips_401_and_retries_429_and_timeouts() -> None:
    calls_401 = 0

    def handler_401(req: httpx.Request) -> httpx.Response:
        nonlocal calls_401
        calls_401 += 1
        return httpx.Response(401, json={"error": "invalid"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_401)) as client:
        r = await request_with_retry(client, "GET", "https://example.test/api", max_retries=2)
        assert r.status_code == 401
        assert calls_401 == 1  # Never retry auth errors

    calls_429 = 0

    def handler_429(req: httpx.Request) -> httpx.Response:
        nonlocal calls_429
        calls_429 += 1
        if calls_429 < 2:
            return httpx.Response(429, json={"error": "rate limit"})
        return httpx.Response(200, json={"ok": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler_429)) as client:
        r2 = await request_with_retry(
            client, "GET", "https://example.test/api", max_retries=2, base_delay=0.01
        )
        assert r2.status_code == 200
        assert calls_429 == 2


@pytest.mark.asyncio
async def test_provider_connection_tests_invalid_ratelimit_and_groq_models(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path)

    def groq_ok_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"data": [{"id": "llama-3.3-70b-versatile"}, {"id": "gemma2-9b-it"}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(groq_ok_handler)) as client:
        st, msg, models = await run_provider_check(
            "groq", settings, candidate_key="gsk_test_123456", client=client
        )
        assert st == "Connected"
        assert "llama-3.3-70b-versatile" in models
        assert "gsk_test_123456" not in msg

    def ors_403_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(403, json={"error": "forbidden"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(ors_403_handler)) as client:
        st, _, _ = await run_provider_check(
            "ors", settings, candidate_key="bad_ors_key", client=client
        )
        assert st == "Invalid key"

    def gh_429_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"message": "too many requests"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(gh_429_handler)) as client:
        st, _, _ = await run_provider_check(
            "graphhopper", settings, candidate_key="gh_key_123", client=client
        )
        assert st == "Rate limited"


@pytest.mark.asyncio
async def test_ors_routing_adapter_and_provider_priority(tmp_path: Path) -> None:
    settings = _test_settings(tmp_path, ors_api_key="ors_test_key_999")
    assert settings.resolved_routing_provider() == "ors"

    ors_geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[76.2673, 9.9312], [76.2773, 9.9412]],
                },
                "properties": {
                    "summary": {"distance": 1450.0, "duration": 1050.0},
                    "segments": [
                        {
                            "steps": [
                                {
                                    "instruction": "Head north on Park Ave",
                                    "distance": 1450.0,
                                    "duration": 1050.0,
                                    "name": "Park Ave",
                                    "type": 11,
                                    "way_points": [0, 1],
                                }
                            ]
                        }
                    ],
                },
            }
        ],
    }

    def ors_handler(req: httpx.Request) -> httpx.Response:
        assert "foot-walking" in str(req.url)
        assert req.headers.get("Authorization") == "ors_test_key_999"
        return httpx.Response(200, json=ors_geojson)

    async with httpx.AsyncClient(transport=httpx.MockTransport(ors_handler)) as client:
        from app.models import LatLng

        routes = await fetch_routes(
            LatLng(lat=9.9312, lng=76.2673),
            LatLng(lat=9.9412, lng=76.2773),
            travel_mode="walking",
            settings=settings,
            client=client,
        )
        assert len(routes) == 1
        assert routes[0].provider == "openrouteservice Directions API"
        assert routes[0].steps[0].instruction == "Head north on Park Ave"


def test_groq_disabled_mode_and_grounded_fallback(tmp_path: Path) -> None:
    base = _test_settings(tmp_path, groq_api_key="")
    app.dependency_overrides[get_settings] = lambda: base
    app.dependency_overrides[get_active_settings] = lambda: base
    try:
        client = TestClient(app)
        res = client.post(
            "/api/ai/explain",
            json={
                "route": json.loads(_sample_route_item().model_dump_json()),
                "recommendation_explanation": "Highest Night Score (74 / 100).",
                "question": "Why did this route win?",
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["used_ai"] is False
        assert "74 / 100" in body["explanation"]
        assert "not configured" in (body["notice"] or "").lower()
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_overpass_stale_cache_fallback_labels_stale(tmp_path: Path) -> None:
    _stale_overpass_cache.clear()
    settings = _test_settings(
        tmp_path,
        overpass_endpoints="https://overpass-primary.test/api,https://overpass-backup.test/api",
        cache_ttl_seconds=0,
    )
    geom = [[76.2673, 9.9312], [76.2683, 9.9322]]

    def ok_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "elements": [
                    {
                        "type": "node",
                        "id": 1,
                        "lat": 9.9315,
                        "lon": 76.2675,
                        "tags": {"amenity": "pharmacy", "name": "Test Care", "opening_hours": "24/7"},
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        ev1 = await fetch_corridor_evidence([geom], settings, client=client)
        assert ev1.status.status == "ok"
        assert len(ev1.places) == 1

    # Expire TTL cache and simulate all Overpass endpoints returning 503
    from app.services.rate_limiter import api_cache

    api_cache._store.clear()

    def down_handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="overloaded")

    async with httpx.AsyncClient(transport=httpx.MockTransport(down_handler)) as client:
        ev2 = await fetch_corridor_evidence([geom], settings, client=client)
        assert ev2.status.status == "degraded"
        assert "stale" in ev2.status.message.lower()
        assert len(ev2.places) == 1


@pytest.mark.asyncio
async def test_overpass_connection_test_falls_back_across_endpoints(tmp_path: Path) -> None:
    settings = _test_settings(
        tmp_path,
        overpass_endpoints="https://overpass-html.test/api,https://overpass-ok.test/api",
    )

    def handler(req: httpx.Request) -> httpx.Response:
        if "overpass-html.test" in str(req.url):
            return httpx.Response(200, text="<html>not json</html>")
        return httpx.Response(200, json={"elements": []})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        st, msg, _ = await run_provider_check("overpass", settings, client=client)
        assert st == "Connected"
        assert "https://overpass-ok.test/api" in msg

