"""SafeRoute backend configuration, runtime secret store & redaction utilities."""

from functools import lru_cache
import json
import os
from pathlib import Path
from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict

SECRET_KEYS = (
    "maptiler_api_key",
    "ors_api_key",
    "graphhopper_api_key",
    "google_places_api_key",
    "groq_api_key",
)

CONFIGURABLE_NON_SECRET_KEYS = (
    "maptiler_style_url",
    "groq_model_id",
)


def mask_secret(value: str | None) -> str | None:
    """Return a masked hint (never the full key) or None when empty."""
    if not value:
        return None
    cleaned = value.strip()
    if not cleaned:
        return None
    if len(cleaned) <= 8:
        return "••••" + cleaned[-2:]
    return f"{cleaned[:4]}••••{cleaned[-4:]}"


def redact_secrets(text: str, secrets: list[str]) -> str:
    """Scrub any configured secret values from error strings or logs."""
    result = text
    for sec in secrets:
        s = (sec or "").strip()
        if s and len(s) >= 6:
            result = result.replace(s, "[REDACTED]")
    return result


class SecretStore:
    """File-backed backend secret store (chmod 0600, git-ignored) for API Setup wizard."""

    def __init__(self, path: str) -> None:
        self._path = Path(path)

    def load(self) -> dict[str, str]:
        if not self._path.exists():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items() if v is not None}
        except (OSError, ValueError):
            pass
        return {}

    def save_updates(self, updates: dict[str, str]) -> dict[str, str]:
        current = self.load()
        for k, v in updates.items():
            if k in SECRET_KEYS or k in CONFIGURABLE_NON_SECRET_KEYS:
                cleaned = v.strip()
                if cleaned:
                    current[k] = cleaned
                else:
                    current.pop(k, None)
        self._write(current)
        return current

    def remove_key(self, key_name: str) -> bool:
        current = self.load()
        if key_name in current:
            current.pop(key_name, None)
            self._write(current)
            return True
        return False

    def _write(self, data: dict[str, str]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(self._path, 0o600)
        except OSError:
            pass


class Settings(BaseSettings):
    """Application settings with safe defaults and optional runtime secret overrides."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    database_url: str = "sqlite:///./saferoute_phase1.db"

    routing_provider: Literal["auto", "ors", "graphhopper", "valhalla", "osrm"] = "auto"
    geocoding_provider: Literal["auto", "graphhopper", "photon", "nominatim"] = "auto"

    maptiler_api_key: str = ""
    maptiler_style_url: str = ""
    ors_api_key: str = ""
    graphhopper_api_key: str = ""
    google_places_api_key: str = ""
    groq_api_key: str = ""
    groq_model_id: str = ""

    user_agent: str = "SafeRoutePhase1/0.4 (local-development)"
    default_max_detour_ratio: float = 1.35

    ors_base_url: str = "https://api.heigit.org/openrouteservice"
    valhalla_base_url: str = "https://valhalla1.openstreetmap.de"
    osrm_driving_base_url: str = "https://router.project-osrm.org"
    osrm_walking_base_url: str = "https://routing.openstreetmap.de/routed-foot"
    graphhopper_base_url: str = "https://graphhopper.com/api/1"
    photon_base_url: str = "https://photon.komoot.io"
    nominatim_base_url: str = "https://nominatim.openstreetmap.org"
    overpass_endpoints: str = (
        "https://overpass-api.de/api/interpreter,https://lz4.overpass-api.de/api/interpreter,https://maps.mail.ru/osm/tools/overpass/api/interpreter,https://overpass.private.coffee/api/interpreter"
    )
    openfreemap_style_url: str = "https://tiles.openfreemap.org/styles/liberty"
    groq_base_url: str = "https://api.groq.com/openai/v1"

    sqlite_db_path: str = "./saferoute_phase1.db"
    secrets_file_path: str = "./.saferoute_secrets.json"

    # Default location bias (Kerala / Kochi-Angamaly region when user hasn't picked origin yet)
    default_bias_lat: float = 10.15
    default_bias_lng: float = 76.43

    # Configurable spatial segmentation, corridor & scoring parameters (v4.0 defaults)
    car_corridor_width_m: float = 100.0
    motorbike_corridor_width_m: float = 80.0
    walking_corridor_width_m: float = 50.0
    car_segment_length_m: float = 500.0
    motorbike_segment_length_m: float = 400.0
    walking_segment_length_m: float = 250.0
    car_distance_decay_m: float = 75.0
    motorbike_distance_decay_m: float = 60.0
    walking_distance_decay_m: float = 40.0
    min_confidence_for_numeric_score: float = 0.35
    dedup_distance_m: float = 25.0
    tea_near_route_meters: float = 300.0
    tea_max_detour_minutes: float = 10.0

    http_timeout_seconds: float = 12.0
    overpass_timeout_seconds: float = 14.0
    cache_ttl_seconds: int = 300
    max_retries: int = 2

    def effective_settings(self) -> "Settings":
        """Return a copy overlaid with saved runtime API Setup secrets."""
        overrides = SecretStore(self.secrets_file_path).load()
        if not overrides:
            return self
        valid = {
            k: v
            for k, v in overrides.items()
            if k in SECRET_KEYS or k in CONFIGURABLE_NON_SECRET_KEYS
        }
        return self.model_copy(update=valid)

    def all_secrets(self) -> list[str]:
        """Return non-empty secret strings for log/error redaction."""
        return [
            getattr(self, k)
            for k in SECRET_KEYS
            if getattr(self, k, "")
        ]

    def parsed_overpass_endpoints(self) -> list[str]:
        """Return configured Overpass endpoints in priority order."""
        items = [u.strip() for u in self.overpass_endpoints.split(",") if u.strip()]
        return items or ["https://overpass-api.de/api/interpreter"]

    def resolved_routing_provider(self) -> Literal["ors", "graphhopper", "valhalla", "osrm"]:
        """Select active routing adapter: ORS primary if key set, GraphHopper, Valhalla, or OSRM."""
        if self.routing_provider == "ors" and self.ors_api_key:
            return "ors"
        if self.routing_provider == "graphhopper" and self.graphhopper_api_key:
            return "graphhopper"
        if self.routing_provider == "valhalla":
            return "valhalla"
        if self.routing_provider == "osrm":
            return "osrm"
        if self.ors_api_key:
            return "ors"
        if self.graphhopper_api_key:
            return "graphhopper"
        return "osrm"

    def resolved_geocoding_provider(self) -> Literal["graphhopper", "photon", "nominatim"]:
        """Select active geocoding adapter."""
        if self.geocoding_provider == "graphhopper" and self.graphhopper_api_key:
            return "graphhopper"
        if self.geocoding_provider == "photon":
            return "photon"
        if self.geocoding_provider == "nominatim":
            return "nominatim"
        if self.graphhopper_api_key:
            return "graphhopper"
        return "nominatim"

    def resolved_map_style_url(self) -> str:
        """Return MapLibre vector style URL (MapTiler if configured, else OpenFreeMap)."""
        if self.maptiler_style_url:
            if "{key}" in self.maptiler_style_url and self.maptiler_api_key:
                return self.maptiler_style_url.replace("{key}", self.maptiler_api_key)
            return self.maptiler_style_url
        if self.maptiler_api_key:
            return (
                f"https://api.maptiler.com/maps/streets-v2/style.json"
                f"?key={self.maptiler_api_key}"
            )
        return self.openfreemap_style_url


@lru_cache
def get_settings() -> Settings:
    """Return cached base settings instance."""
    return Settings()


def get_active_settings() -> Settings:
    """FastAPI dependency returning settings overlaid with saved API Setup keys."""
    return get_settings().effective_settings()
