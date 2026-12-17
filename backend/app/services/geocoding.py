"""Multi-provider geocoding & POI search with Kerala location bias and match honesty."""

import logging
import re
import time
from typing import Any
import httpx

from app.config import Settings, redact_secrets
from app.models import GeocodeResult, GeocodeSearchResponse
from app.services.geo import haversine_m
from app.services.http_retry import request_with_retry
from app.services.rate_limiter import api_cache, rate_limiter

logger = logging.getLogger(__name__)

STOPWORDS = {"near", "in", "at", "of", "the", "and", "to", "for", "kerala", "india"}
POI_CATEGORY_KEYWORDS = {
    "cinema": ("cinema", "theatre", "theater", "multiplex"),
    "cinemas": ("cinema", "theatre", "theater", "multiplex"),
    "theatre": ("cinema", "theatre", "theater"),
    "hospital": ("hospital", "clinic", "medical"),
    "pharmacy": ("pharmacy", "chemist", "medical"),
    "police": ("police",),
    "cafe": ("cafe", "coffee", "tea"),
    "tea": ("tea", "cafe", "coffee", "bakery"),
    "fuel": ("fuel", "petrol", "gas"),
}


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


def _normalize_query(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip())


def _score_candidate(query: str, cand: GeocodeResult) -> tuple[bool, str]:
    """Return (is_plausible_match, confidence) without silently replacing missing POIs."""
    q_tokens = [
        t
        for t in re.findall(r"[a-z0-9]+", query.lower())
        if t not in STOPWORDS and len(t) >= 2
    ]
    if not q_tokens:
        return True, "medium"

    haystack_name = f"{cand.short_name} {cand.place_type} {cand.category}".lower()
    haystack_full = f"{cand.short_name} {cand.display_name} {cand.place_type} {cand.category}".lower()

    # Check if query asks for a specific POI category (e.g. cinema/cinemas/hospital)
    cat_tokens = [t for t in q_tokens if t in POI_CATEGORY_KEYWORDS]
    non_cat_tokens = [t for t in q_tokens if t not in POI_CATEGORY_KEYWORDS]

    if cat_tokens:
        synonyms = set()
        for ct in cat_tokens:
            synonyms.update(POI_CATEGORY_KEYWORDS[ct])
        cat_matched = any(syn in haystack_full for syn in synonyms)
        if not cat_matched:
            # e.g. Photon returned a school or street for "Kalady St Cinemas" -> reject false match!
            return False, "low"

    name_hits = sum(1 for t in q_tokens if t in haystack_name)
    full_hits = sum(1 for t in q_tokens if t in haystack_full)

    # Require at least one non-locality / non-category distinguishing token match when >1 token
    if non_cat_tokens and len(q_tokens) >= 2:
        # e.g. "Kalady St Cinemas" -> non_cat_tokens = ["kalady", "st"]
        distinct_hits = sum(1 for t in non_cat_tokens if t in haystack_full)
        if distinct_hits == 0 and not (cat_tokens and "near" in query.lower()):
            return False, "low"

    ratio = full_hits / len(q_tokens)
    if ratio >= 0.85 or (name_hits >= len(q_tokens)):
        return True, "high"
    if ratio >= 0.5:
        return True, "medium"
    return (full_hits >= 1 and len(q_tokens) == 1), "low"


def _deduplicate_geocode_results(items: list[GeocodeResult]) -> list[GeocodeResult]:
    deduped: list[GeocodeResult] = []
    for cand in items:
        merged = False
        for idx, ex in enumerate(deduped):
            if (
                cand.short_name.lower() == ex.short_name.lower()
                and haversine_m(cand.lat, cand.lng, ex.lat, ex.lng) < 120.0
            ):
                if cand.match_confidence == "high" and ex.match_confidence != "high":
                    deduped[idx] = cand
                merged = True
                break
        if not merged:
            deduped.append(cand)
    return deduped


async def _search_graphhopper(
    query: str,
    limit: int,
    bias_lat: float,
    bias_lng: float,
    settings: Settings,
    http: httpx.AsyncClient,
) -> list[GeocodeResult]:
    t0 = time.monotonic()
    resp = await request_with_retry(
        http,
        "GET",
        f"{settings.graphhopper_base_url}/geocode",
        params={
            "q": query,
            "limit": limit,
            "locale": "en",
            "point": f"{bias_lat:.4f},{bias_lng:.4f}",
            "key": settings.graphhopper_api_key,
        },
        max_retries=settings.max_retries,
        secrets=settings.all_secrets(),
    )
    logger.info(
        "geocode provider=graphhopper q=%r status=%s duration_ms=%.0f",
        query,
        resp.status_code,
        (time.monotonic() - t0) * 1000,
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
                category=str(hit.get("osm_key") or "place"),
                source="GraphHopper Geocoding",
            )
        )
    return results


async def _search_google_places(
    query: str,
    limit: int,
    bias_lat: float,
    bias_lng: float,
    settings: Settings,
    http: httpx.AsyncClient,
) -> list[GeocodeResult]:
    if not settings.google_places_api_key:
        return []
    t0 = time.monotonic()
    resp = await request_with_retry(
        http,
        "POST",
        "https://places.googleapis.com/v1/places:searchText",
        json={
            "textQuery": query,
            "maxResultCount": limit,
            "locationBias": {
                "circle": {
                    "center": {"latitude": bias_lat, "longitude": bias_lng},
                    "radius": 50000.0,
                }
            },
        },
        headers={
            "X-Goog-Api-Key": settings.google_places_api_key,
            "X-Goog-FieldMask": "places.id,places.displayName,places.formattedAddress,places.location,places.types",
            "Content-Type": "application/json",
        },
        max_retries=1,
        secrets=settings.all_secrets(),
    )
    logger.info(
        "geocode provider=google_places q=%r status=%s duration_ms=%.0f",
        query,
        resp.status_code,
        (time.monotonic() - t0) * 1000,
    )
    if resp.status_code >= 400:
        return []
    places = resp.json().get("places") or []
    results: list[GeocodeResult] = []
    for p in places:
        loc = p.get("location") or {}
        if "latitude" not in loc or "longitude" not in loc:
            continue
        name = str((p.get("displayName") or {}).get("text") or "Place")
        addr = str(p.get("formattedAddress") or name)
        types = p.get("types") or ["place"]
        results.append(
            GeocodeResult(
                display_name=f"{name}, {addr}",
                short_name=name,
                lat=float(loc["latitude"]),
                lng=float(loc["longitude"]),
                place_type=str(types[0]),
                category=str(types[0]),
                source="Google Places",
            )
        )
    return results


async def _search_photon(
    query: str,
    limit: int,
    bias_lat: float,
    bias_lng: float,
    settings: Settings,
    http: httpx.AsyncClient,
) -> list[GeocodeResult]:
    await rate_limiter.wait("photon")
    t0 = time.monotonic()
    resp = await request_with_retry(
        http,
        "GET",
        f"{settings.photon_base_url}/api",
        params={"q": query, "limit": limit, "lang": "en", "lat": bias_lat, "lon": bias_lng},
        headers={"User-Agent": settings.user_agent},
        max_retries=settings.max_retries,
        secrets=settings.all_secrets(),
    )
    logger.info(
        "geocode provider=photon q=%r status=%s duration_ms=%.0f",
        query,
        resp.status_code,
        (time.monotonic() - t0) * 1000,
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
                category=str(props.get("osm_key") or "place"),
                source="Photon (OpenStreetMap)",
            )
        )
    return results


async def _search_nominatim(
    query: str,
    limit: int,
    settings: Settings,
    http: httpx.AsyncClient,
) -> list[GeocodeResult]:
    await rate_limiter.wait("nominatim")
    t0 = time.monotonic()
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
            "countrycodes": "in",
        },
        headers={"User-Agent": settings.user_agent, "Accept-Language": "en"},
        max_retries=1,
        secrets=settings.all_secrets(),
    )
    logger.info(
        "geocode provider=nominatim q=%r status=%s duration_ms=%.0f",
        query,
        resp.status_code,
        (time.monotonic() - t0) * 1000,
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
                    category=str(item.get("category") or "place"),
                    source="OpenStreetMap Nominatim",
                )
            )
        except (KeyError, ValueError, TypeError):
            continue
    return results


async def search_places_structured(
    query: str,
    settings: Settings,
    limit: int = 5,
    bias_lat: float | None = None,
    bias_lng: float | None = None,
    client: httpx.AsyncClient | None = None,
) -> GeocodeSearchResponse:
    """Search localities, landmarks & POIs with Kerala bias, context expansion & honest misses."""
    cleaned = _normalize_query(query)
    if len(cleaned) < 2:
        return GeocodeSearchResponse(
            query=cleaned,
            exact_match_found=False,
            notice="Enter at least 2 characters to search.",
            results=[],
        )

    b_lat = bias_lat if bias_lat is not None else settings.default_bias_lat
    b_lng = bias_lng if bias_lng is not None else settings.default_bias_lng
    provider = settings.resolved_geocoding_provider()
    bounded_limit = min(max(limit, 1), 8)
    cache_key = f"search-v4:{provider}:{cleaned.lower()}:{bounded_limit}:{b_lat:.2f},{b_lng:.2f}"
    cached = api_cache.get(cache_key)
    if cached is not None:
        return cached

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    raw_candidates: list[GeocodeResult] = []
    had_provider_error = False
    last_err: Exception | None = None

    try:
        # Step 1: Primary geocoder (GraphHopper or Nominatim)
        try:
            if provider == "graphhopper":
                raw_candidates.extend(
                    await _search_graphhopper(cleaned, bounded_limit, b_lat, b_lng, settings, http)
                )
            elif provider == "photon":
                raw_candidates.extend(
                    await _search_photon(cleaned, bounded_limit, b_lat, b_lng, settings, http)
                )
            else:
                raw_candidates.extend(await _search_nominatim(cleaned, bounded_limit, settings, http))
        except GeocodingServiceError as exc:
            had_provider_error = True
            last_err = exc
        except (httpx.HTTPError, ValueError) as exc:
            had_provider_error = True
            last_err = exc

        # Step 2: Retry with context expansion (append Kerala if missing) or Photon fallback if sparse
        if not raw_candidates and provider != "photon":
            try:
                raw_candidates.extend(
                    await _search_photon(cleaned, bounded_limit, b_lat, b_lng, settings, http)
                )
            except (GeocodingServiceError, httpx.HTTPError, ValueError):
                pass

        if not raw_candidates and "kerala" not in cleaned.lower():
            expanded = f"{cleaned}, Kerala"
            try:
                raw_candidates.extend(
                    await _search_nominatim(expanded, bounded_limit, settings, http)
                )
            except (GeocodingServiceError, httpx.HTTPError, ValueError):
                pass

        # Step 3: Optional dedicated POI provider (Google Places) if configured
        if settings.google_places_api_key:
            raw_candidates.extend(
                await _search_google_places(cleaned, bounded_limit, b_lat, b_lng, settings, http)
            )
    finally:
        if owns_client:
            await http.aclose()

    if had_provider_error and not raw_candidates and last_err is not None:
        if isinstance(last_err, GeocodingServiceError):
            raise last_err
        raise GeocodingServiceError(
            redact_secrets(
                f"Unable to reach geocoding service ({provider}): {last_err}",
                settings.all_secrets(),
            )
        ) from last_err

    # Step 4: Score match confidence & reject false-positive mismatches (never substitute town/school!)
    scored: list[GeocodeResult] = []
    for cand in _deduplicate_geocode_results(raw_candidates):
        plausible, conf = _score_candidate(cleaned, cand)
        if plausible:
            scored.append(cand.model_copy(update={"match_confidence": conf}))

    conf_order = {"high": 0, "medium": 1, "low": 2}
    scored.sort(key=lambda r: conf_order[r.match_confidence])
    final_results = scored[:bounded_limit]

    if not final_results:
        notice = (
            f"Could not find a matching place for '{cleaned}' in configured OpenStreetMap sources. "
            "It may not be mapped in OSM yet — try searching a nearby landmark or adding a Places API key in API Setup."
        )
        res_obj = GeocodeSearchResponse(
            query=cleaned,
            exact_match_found=False,
            notice=notice,
            results=[],
        )
    else:
        res_obj = GeocodeSearchResponse(
            query=cleaned,
            exact_match_found=True,
            notice=None if len(final_results) == 1 else "Multiple plausible matches found — please select one.",
            results=final_results,
        )

    api_cache.set(cache_key, res_obj, ttl_seconds=settings.cache_ttl_seconds)
    return res_obj


async def search_places(
    query: str,
    settings: Settings,
    limit: int = 5,
    client: httpx.AsyncClient | None = None,
) -> list[GeocodeResult]:
    """Backward-compatible wrapper returning GeocodeResult list."""
    res = await search_places_structured(query, settings=settings, limit=limit, client=client)
    return res.results


async def reverse_geocode(
    lat: float,
    lng: float,
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> GeocodeResult:
    """Reverse geocode coordinates via GraphHopper (if configured) or Nominatim."""
    provider = settings.resolved_geocoding_provider()
    cache_key = f"reverse-v4:{provider}:{lat:.4f},{lng:.4f}"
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
