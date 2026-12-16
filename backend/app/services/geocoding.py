"""Switchable geocoding adapter: GraphHopper Geocoding, Photon, and OSM Nominatim."""

from typing import Any
import httpx

from app.config import Settings, redact_secrets
from app.models import GeocodeResult
from app.services.http_retry import request_with_retry
from app.services.rate_limiter import api_cache, rate_limiter


class GeocodingServiceError(Exception):
    """Raised when geocoding fails due to network, auth, rate-limit, or upstream issues."""


def _short_label(item: dict[str, Any]) -> str:
    namedetails = item.get("namedetails") or {}
    if isinstance(namedetails, dict) and namedetails.get("name"):
        return str(namedetails["name"])
    name = item.get("name")
    if name:
        return str(name)
    display_name = str(item.get("display_name") or "Selected location")
    parts = [p.strip() for p in display_name.split(",") if p.strip()]
    return ", ".join(parts[:2]) if parts else display_name


async def _search_graphhopper(
    query: str, limit: int, settings: Settings, http: httpx.AsyncClient
) -> list[GeocodeResult]:
    resp = await request_with_retry(
        http,
        "GET",
        f"{settings.graphhopper_base_url}/geocode",
        params={"q": query, "limit": limit, "locale": "en", "key": settings.graphhopper_api_key},
        max_retries=settings.max_retries,
        secrets=settings.all_secrets(),
    )
    if resp.status_code in (401, 403):
        raise GeocodingServiceError(
            "GraphHopper Geocoding key was rejected (401/403). Check GRAPHHOPPER_API_KEY."
        )
    if resp.status_code == 429:
        raise GeocodingServiceError("GraphHopper Geocoding rate limit reached.")
    resp.raise_for_status()
    hits = resp.json().get("hits") or []
    results: list[GeocodeResult] = []
    for hit in hits:
        pt = hit.get("point") or {}
        if "lat" not in pt or "lng" not in pt:
            continue
        name = str(hit.get("name") or hit.get("street") or "Place")
        parts = [
            str(hit[k])
            for k in ("name", "street", "city", "state", "country")
            if hit.get(k)
        ]
        results.append(
            GeocodeResult(
                display_name=", ".join(dict.fromkeys(parts)) or name,
                short_name=name,
                lat=float(pt["lat"]),
                lng=float(pt["lng"]),
                place_type=str(hit.get("osm_value") or hit.get("osm_key") or "place"),
                source="GraphHopper Geocoding",
            )
        )
    return results


async def _search_photon(
    query: str, limit: int, settings: Settings, http: httpx.AsyncClient
) -> list[GeocodeResult]:
    await rate_limiter.wait("photon")
    resp = await request_with_retry(
        http,
        "GET",
        f"{settings.photon_base_url}/api",
        params={"q": query, "limit": limit, "lang": "en"},
        headers={"User-Agent": settings.user_agent},
        max_retries=settings.max_retries,
        secrets=settings.all_secrets(),
    )
    if resp.status_code == 429:
        raise GeocodingServiceError("Photon geocoder is temporarily rate-limited.")
    resp.raise_for_status()
    features = resp.json().get("features") or []
    results: list[GeocodeResult] = []
    for feat in features:
        coords = (feat.get("geometry") or {}).get("coordinates") or []
        props = feat.get("properties") or {}
        if len(coords) < 2:
            continue
        name = str(props.get("name") or props.get("street") or props.get("city") or "Place")
        parts = [
            str(props[k])
            for k in ("name", "street", "city", "state", "country")
            if props.get(k)
        ]
        results.append(
            GeocodeResult(
                display_name=", ".join(dict.fromkeys(parts)) or name,
                short_name=name,
                lat=float(coords[1]),
                lng=float(coords[0]),
                place_type=str(props.get("osm_value") or "place"),
                source="Photon (OpenStreetMap)",
            )
        )
    return results


async def _search_nominatim(
    query: str, limit: int, settings: Settings, http: httpx.AsyncClient
) -> list[GeocodeResult]:
    await rate_limiter.wait("nominatim")
    resp = await request_with_retry(
        http,
        "GET",
        f"{settings.nominatim_base_url}/search",
        params={
            "q": query,
            "format": "jsonv2",
            "limit": limit,
            "addressdetails": 1,
            "namedetails": 1,
        },
        headers={"User-Agent": settings.user_agent, "Accept-Language": "en"},
        max_retries=1,
        secrets=settings.all_secrets(),
    )
    if resp.status_code == 429:
        raise GeocodingServiceError(
            "Place search is temporarily rate-limited by OpenStreetMap Nominatim. Please wait and retry."
        )
    resp.raise_for_status()
    payload = resp.json()
    results: list[GeocodeResult] = []
    for item in payload:
        try:
            results.append(
                GeocodeResult(
                    display_name=str(item["display_name"]),
                    short_name=_short_label(item),
                    lat=float(item["lat"]),
                    lng=float(item["lon"]),
                    place_type=str(item.get("type") or item.get("category") or "place"),
                    source="OpenStreetMap Nominatim",
                )
            )
        except (KeyError, ValueError, TypeError):
            continue
    return results


async def search_places(
    query: str,
    settings: Settings,
    limit: int = 5,
    client: httpx.AsyncClient | None = None,
) -> list[GeocodeResult]:
    """Search places using configured geocoding adapter (GraphHopper / Photon / Nominatim)."""
    cleaned = query.strip()
    if len(cleaned) < 2:
        return []

    provider = settings.resolved_geocoding_provider()
    bounded_limit = min(max(limit, 1), 8)
    cache_key = f"geocode-v3:{provider}:{cleaned.lower()}:{bounded_limit}"
    cached = api_cache.get(cache_key)
    if cached is not None:
        return cached

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    try:
        if provider == "graphhopper":
            results = await _search_graphhopper(cleaned, bounded_limit, settings, http)
        elif provider == "photon":
            try:
                results = await _search_photon(cleaned, bounded_limit, settings, http)
            except (GeocodingServiceError, httpx.HTTPError, ValueError):
                results = await _search_nominatim(cleaned, bounded_limit, settings, http)
        else:
            results = await _search_nominatim(cleaned, bounded_limit, settings, http)
    except GeocodingServiceError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise GeocodingServiceError(
            redact_secrets(
                f"Unable to reach geocoding service ({provider}): {exc}",
                settings.all_secrets(),
            )
        ) from exc
    finally:
        if owns_client:
            await http.aclose()

    api_cache.set(cache_key, results, ttl_seconds=settings.cache_ttl_seconds)
    return results


async def reverse_geocode(
    lat: float,
    lng: float,
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> GeocodeResult:
    """Reverse geocode coordinates via GraphHopper (if configured) or Nominatim."""
    provider = settings.resolved_geocoding_provider()
    cache_key = f"reverse-v3:{provider}:{lat:.4f},{lng:.4f}"
    cached = api_cache.get(cache_key)
    if cached is not None:
        return cached

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    try:
        if provider == "graphhopper" and settings.graphhopper_api_key:
            resp = await request_with_retry(
                http,
                "GET",
                f"{settings.graphhopper_base_url}/geocode",
                params={
                    "reverse": "true",
                    "point": f"{lat:.6f},{lng:.6f}",
                    "limit": 1,
                    "key": settings.graphhopper_api_key,
                },
                max_retries=1,
                secrets=settings.all_secrets(),
            )
            if resp.status_code == 200:
                hits = resp.json().get("hits") or []
                if hits:
                    hit = hits[0]
                    name = str(hit.get("name") or hit.get("street") or f"{lat:.4f}, {lng:.4f}")
                    result = GeocodeResult(
                        display_name=", ".join(
                            str(hit[k])
                            for k in ("name", "street", "city", "country")
                            if hit.get(k)
                        )
                        or name,
                        short_name=name,
                        lat=lat,
                        lng=lng,
                        place_type=str(hit.get("osm_value") or "place"),
                        source="GraphHopper Geocoding",
                    )
                    api_cache.set(cache_key, result, ttl_seconds=settings.cache_ttl_seconds)
                    return result

        await rate_limiter.wait("nominatim")
        resp = await request_with_retry(
            http,
            "GET",
            f"{settings.nominatim_base_url}/reverse",
            params={"lat": f"{lat:.6f}", "lon": f"{lng:.6f}", "format": "jsonv2", "namedetails": 1},
            headers={"User-Agent": settings.user_agent, "Accept-Language": "en"},
            max_retries=1,
            secrets=settings.all_secrets(),
        )
        if resp.status_code == 429:
            raise GeocodingServiceError(
                "Reverse geocoding is temporarily rate-limited by Nominatim."
            )
        resp.raise_for_status()
        item = resp.json()
    except GeocodingServiceError:
        raise
    except (httpx.HTTPError, ValueError) as exc:
        raise GeocodingServiceError(
            redact_secrets(f"Unable to reverse geocode coordinates: {exc}", settings.all_secrets())
        ) from exc
    finally:
        if owns_client:
            await http.aclose()

    if "error" in item or "display_name" not in item:
        return GeocodeResult(
            display_name=f"{lat:.5f}, {lng:.5f}",
            short_name=f"{lat:.4f}, {lng:.4f}",
            lat=lat,
            lng=lng,
            place_type="coordinates",
            source="Coordinates",
        )

    result = GeocodeResult(
        display_name=str(item["display_name"]),
        short_name=_short_label(item),
        lat=lat,
        lng=lng,
        place_type=str(item.get("type") or item.get("category") or "place"),
        source="OpenStreetMap Nominatim",
    )
    api_cache.set(cache_key, result, ttl_seconds=settings.cache_ttl_seconds)
    return result
