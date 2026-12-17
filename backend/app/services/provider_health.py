"""Provider catalog, startup health check & harmless connection tests for API Setup."""

from typing import Literal
import httpx

from app.config import Settings, mask_secret, redact_secrets
from app.models import ProviderSetupItem
from app.services.groq_explainer import test_groq_key
from app.services.http_retry import request_with_retry

SetupStatusValue = Literal[
    "Connected",
    "Missing key",
    "Invalid key",
    "Rate limited",
    "Temporarily unavailable",
    "Not tested",
]


def build_provider_setup_list(
    settings: Settings,
    tested_statuses: dict[str, tuple[SetupStatusValue, str, list[str]]] | None = None,
) -> list[ProviderSetupItem]:
    """Build current API Setup status list without exposing any raw secret values."""
    tested = tested_statuses or {}

    def _status_for(
        pid: str,
        key_val: str | None,
        requires_key: bool,
        fallback_note: str,
    ) -> tuple[SetupStatusValue, str, list[str]]:
        if pid in tested:
            return tested[pid]
        if requires_key and not (key_val or "").strip():
            return ("Missing key", fallback_note, [])
        if requires_key:
            return ("Not tested", "API key saved. Click 'Test connection' to verify.", [])
        return ("Not tested", fallback_note, [])

    mt_status, mt_msg, _ = _status_for(
        "maptiler",
        settings.maptiler_api_key,
        False,
        (
            "MapTiler key saved; click Test connection to verify."
            if settings.maptiler_api_key
            else "Using OpenFreeMap fallback style until MapTiler key is added."
        ),
    )
    ors_status, ors_msg, _ = _status_for(
        "ors",
        settings.ors_api_key,
        True,
        "Optional primary routing key missing; using zero-key OSRM fallback.",
    )
    gh_status, gh_msg, _ = _status_for(
        "graphhopper",
        settings.graphhopper_api_key,
        True,
        "Optional routing & geocoding key not set.",
    )
    ov_status, ov_msg, _ = _status_for(
        "overpass",
        None,
        False,
        f"Configured endpoints: {', '.join(settings.parsed_overpass_endpoints())}",
    )
    gr_status, gr_msg, gr_models = _status_for(
        "groq",
        settings.groq_api_key,
        True,
        "Optional AI summary key not set. SafeRoute works fully without Groq.",
    )

    return [
        ProviderSetupItem(
            id="maptiler",
            name="MapTiler (Map Styles & Tiles)",
            purpose="Hosted vector map styles/tiles rendered with MapLibre (OpenFreeMap fallback when unset).",
            key_name="maptiler_api_key",
            key_required=False,
            configured=bool(settings.maptiler_api_key.strip()),
            masked_key=mask_secret(settings.maptiler_api_key),
            status=mt_status,
            status_message=mt_msg,
            docs_url="https://docs.maptiler.com/",
            extra_config={
                "maptiler_style_url": settings.maptiler_style_url or settings.resolved_map_style_url()
            },
        ),
        ProviderSetupItem(
            id="ors",
            name="openrouteservice (Directions)",
            purpose="Primary hosted walking & driving route alternatives API.",
            key_name="ors_api_key",
            key_required=False,
            configured=bool(settings.ors_api_key.strip()),
            masked_key=mask_secret(settings.ors_api_key),
            status=ors_status,
            status_message=ors_msg,
            docs_url="https://giscience.github.io/openrouteservice/",
        ),
        ProviderSetupItem(
            id="graphhopper",
            name="GraphHopper (Routing & Geocoding)",
            purpose="Hosted alternative routing & autocomplete geocoding.",
            key_name="graphhopper_api_key",
            key_required=False,
            configured=bool(settings.graphhopper_api_key.strip()),
            masked_key=mask_secret(settings.graphhopper_api_key),
            status=gh_status,
            status_message=gh_msg,
            docs_url="https://docs.graphhopper.com/openapi",
        ),
        ProviderSetupItem(
            id="overpass",
            name="OpenStreetMap Overpass (POIs & Facilities)",
            purpose="Bounded corridor queries for open shops, pharmacies, fuel, hospitals, police & public CCTV.",
            key_name=None,
            key_required=False,
            configured=True,
            masked_key=None,
            status=ov_status,
            status_message=ov_msg,
            docs_url="https://wiki.openstreetmap.org/wiki/Overpass_API",
        ),
        ProviderSetupItem(
            id="groq",
            name="Groq AI Assistant (Optional)",
            purpose="Optional read-only plain-language summary of already-computed route facts. Never alters Night Score.",
            key_name="groq_api_key",
            key_required=False,
            configured=bool(settings.groq_api_key.strip()),
            masked_key=mask_secret(settings.groq_api_key),
            status=gr_status,
            status_message=gr_msg,
            docs_url="https://console.groq.com/docs/quickstart",
            extra_config={
                "groq_model_id": settings.groq_model_id,
                "available_models": gr_models,
            },
        ),
    ]


async def test_provider_connection(
    provider_id: str,
    settings: Settings,
    candidate_key: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> tuple[SetupStatusValue, str, list[str]]:
    """Run a harmless, non-destructive provider connection check."""
    secrets = settings.all_secrets() + ([candidate_key] if candidate_key else [])
    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    try:
        if provider_id == "groq":
            key = (candidate_key if candidate_key is not None else settings.groq_api_key).strip()
            res = await test_groq_key(key, settings, client=http)
            return res.status, res.message, res.models  # type: ignore[return-value]

        if provider_id == "maptiler":
            key = (candidate_key if candidate_key is not None else settings.maptiler_api_key).strip()
            if not key:
                resp = await request_with_retry(
                    http, "GET", settings.openfreemap_style_url, max_retries=1, secrets=secrets
                )
                if resp.status_code == 200:
                    return ("Connected", "OpenFreeMap fallback style reachable (no MapTiler key set).", [])
                return ("Temporarily unavailable", f"OpenFreeMap returned HTTP {resp.status_code}.", [])
            url = settings.maptiler_style_url or f"https://api.maptiler.com/maps/streets-v2/style.json?key={key}"
            if "{key}" in url:
                url = url.replace("{key}", key)
            resp = await request_with_retry(http, "GET", url, max_retries=1, secrets=secrets)
            if resp.status_code in (401, 403):
                return ("Invalid key", "MapTiler rejected the API key (401/403).", [])
            if resp.status_code == 429:
                return ("Rate limited", "MapTiler rate limit reached.", [])
            if resp.status_code == 200:
                return ("Connected", "MapTiler style endpoint verified.", [])
            return ("Temporarily unavailable", f"MapTiler returned HTTP {resp.status_code}.", [])

        if provider_id == "ors":
            key = (candidate_key if candidate_key is not None else settings.ors_api_key).strip()
            if not key:
                return ("Missing key", "Enter an openrouteservice API key to test.", [])
            resp = await request_with_retry(
                http,
                "POST",
                f"{settings.ors_base_url}/v2/directions/foot-walking/geojson",
                json={"coordinates": [[76.2880, 9.9720], [76.2905, 9.9750]]},
                headers={"Authorization": key, "Content-Type": "application/json"},
                max_retries=1,
                secrets=secrets,
            )
            if resp.status_code in (401, 403):
                return ("Invalid key", "openrouteservice rejected the API key (401/403).", [])
            if resp.status_code == 429:
                return ("Rate limited", "openrouteservice rate limit reached.", [])
            if resp.status_code == 200:
                return ("Connected", "openrouteservice Directions API verified.", [])
            return ("Temporarily unavailable", f"openrouteservice returned HTTP {resp.status_code}.", [])

        if provider_id == "graphhopper":
            key = (candidate_key if candidate_key is not None else settings.graphhopper_api_key).strip()
            if not key:
                return ("Missing key", "Enter a GraphHopper API key to test.", [])
            resp = await request_with_retry(
                http,
                "GET",
                f"{settings.graphhopper_base_url}/geocode",
                params={"q": "Kochi", "limit": 1, "key": key},
                max_retries=1,
                secrets=secrets,
            )
            if resp.status_code in (401, 403):
                return ("Invalid key", "GraphHopper rejected the API key (401/403).", [])
            if resp.status_code == 429:
                return ("Rate limited", "GraphHopper credit or rate limit reached.", [])
            if resp.status_code == 200:
                return ("Connected", "GraphHopper API key verified.", [])
            return ("Temporarily unavailable", f"GraphHopper returned HTTP {resp.status_code}.", [])

        if provider_id == "overpass":
            last_status: SetupStatusValue = "Temporarily unavailable"
            last_msg = "No Overpass endpoints configured."
            for endpoint in settings.parsed_overpass_endpoints():
                try:
                    resp = await request_with_retry(
                        http,
                        "POST",
                        endpoint,
                        data={"data": "[out:json][timeout:5];node(9.97,76.28,9.975,76.29);out 1;"},
                        headers={"User-Agent": settings.user_agent},
                        max_retries=0,
                        secrets=secrets,
                    )
                except httpx.HTTPError as exc:
                    last_status = "Temporarily unavailable"
                    last_msg = redact_secrets(f"Overpass ({endpoint}) failed: {exc}", secrets)
                    continue
                if resp.status_code == 200:
                    try:
                        resp.json()
                        return ("Connected", f"Overpass ({endpoint}) responded with valid JSON.", [])
                    except ValueError:
                        last_status = "Temporarily unavailable"
                        last_msg = f"Overpass ({endpoint}) returned non-JSON response."
                        continue
                if resp.status_code == 429:
                    last_status = "Rate limited"
                    last_msg = f"Overpass ({endpoint}) rate limit reached."
                    continue
                last_status = "Temporarily unavailable"
                last_msg = f"Overpass ({endpoint}) returned HTTP {resp.status_code}."
            return (last_status, last_msg, [])

        return ("Temporarily unavailable", f"Unknown provider '{provider_id}'.", [])
    except httpx.HTTPError as exc:
        return (
            "Temporarily unavailable",
            redact_secrets(f"Connection test failed: {exc}", secrets),
            [],
        )
    finally:
        if owns_client:
            await http.aclose()
