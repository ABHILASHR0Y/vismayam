"""Optional Groq API plain-language route explainer (read-only, strictly grounded)."""

from dataclasses import dataclass
import json
from typing import Any
import httpx

from app.config import Settings, redact_secrets
from app.models import RouteComparisonItem
from app.services.http_retry import request_with_retry


@dataclass
class GroqTestResult:
    """Result of testing a Groq API key against /models."""

    status: str  # Connected | Invalid key | Rate limited | Temporarily unavailable | Missing key
    message: str
    models: list[str]


@dataclass
class GroqExplainResult:
    """Grounded explanation response (with deterministic fallback)."""

    explanation: str
    used_ai: bool
    model_used: str | None
    notice: str | None = None


def _build_deterministic_summary(
    route: RouteComparisonItem,
    recommendation_explanation: str,
    question: str | None = None,
) -> str:
    known = [f for f in route.factors if f.status == "known"]
    unknown = route.unknown_factors
    parts = [
        f"{route.label} ({route.travel_mode}): Night Score is {route.score_display} "
        f"({route.confidence_label}, {round(route.data_completeness * 100)}% evidence completeness).",
        recommendation_explanation,
    ]
    if known:
        top = "; ".join(f"{f.label}: {f.raw_value_label}" for f in known[:3])
        parts.append(f"Observed supporting inputs: {top}.")
    if unknown:
        parts.append(f"Missing or unknown inputs: {', '.join(unknown[:4])}.")
    if question:
        parts.append(
            "Note: AI explanation is unavailable, so this summary reflects only the deterministic backend metrics above."
        )
    return " ".join(parts)


async def test_groq_key(
    api_key: str,
    settings: Settings,
    client: httpx.AsyncClient | None = None,
) -> GroqTestResult:
    """Validate Groq API key using /models and return available model IDs."""
    cleaned = api_key.strip()
    if not cleaned:
        return GroqTestResult(
            status="Missing key",
            message="No Groq API key saved. AI explanations are optional.",
            models=[],
        )

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    try:
        resp = await request_with_retry(
            http,
            "GET",
            f"{settings.groq_base_url}/models",
            headers={"Authorization": f"Bearer {cleaned}"},
            max_retries=1,
            secrets=[cleaned],
        )
        if resp.status_code in (401, 403):
            return GroqTestResult(
                status="Invalid key",
                message="Groq rejected this API key (401/403). Check or replace the key.",
                models=[],
            )
        if resp.status_code == 429:
            return GroqTestResult(
                status="Rate limited",
                message="Groq rate limit reached while testing connection.",
                models=[],
            )
        if resp.status_code >= 400:
            return GroqTestResult(
                status="Temporarily unavailable",
                message=f"Groq returned HTTP {resp.status_code}.",
                models=[],
            )
        payload = resp.json()
        models = sorted(
            str(m["id"])
            for m in (payload.get("data") or [])
            if isinstance(m, dict) and m.get("id")
        )
        return GroqTestResult(
            status="Connected",
            message=f"Connected to Groq ({len(models)} model(s) available).",
            models=models,
        )
    except (httpx.HTTPError, ValueError) as exc:
        return GroqTestResult(
            status="Temporarily unavailable",
            message=redact_secrets(f"Unable to reach Groq API: {exc}", [cleaned]),
            models=[],
        )
    finally:
        if owns_client:
            await http.aclose()


async def explain_route_with_groq(
    route: RouteComparisonItem,
    recommendation_explanation: str,
    settings: Settings,
    question: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> GroqExplainResult:
    """Produce a short plain-language summary grounded strictly in deterministic route facts.

    Never alters scores, invents facts, or claims a route is guaranteed safe.
    Falls back to deterministic explanation if Groq is unconfigured or fails.
    """
    fallback = _build_deterministic_summary(route, recommendation_explanation, question)
    api_key = settings.groq_api_key.strip()
    if not api_key:
        return GroqExplainResult(
            explanation=fallback,
            used_ai=False,
            model_used=None,
            notice="Groq API key not configured; showing deterministic explanation.",
        )

    model_id = settings.groq_model_id.strip()
    if not model_id:
        # Discover first available chat model dynamically rather than hard-coding an unverified ID
        probe = await test_groq_key(api_key, settings, client=client)
        if probe.status != "Connected" or not probe.models:
            return GroqExplainResult(
                explanation=fallback,
                used_ai=False,
                model_used=None,
                notice=f"Groq unavailable ({probe.message}); showing deterministic explanation.",
            )
        preferred = next(
            (m for m in probe.models if "llama" in m.lower() or "mixtral" in m.lower() or "gemma" in m.lower()),
            probe.models[0],
        )
        model_id = preferred

    facts: dict[str, Any] = {
        "route_label": route.label,
        "travel_mode": route.travel_mode,
        "duration_minutes": round(route.duration_s / 60.0, 1),
        "distance_km": round(route.distance_m / 1000.0, 2),
        "night_score": route.night_score,
        "score_display": route.score_display,
        "confidence_label": route.confidence_label,
        "data_completeness_pct": round(route.data_completeness * 100),
        "distribution": route.distribution.model_dump(),
        "open_at_passage_count": route.open_at_passage_count,
        "verified_24_7_count": route.verified_24_7_count,
        "cctv_count": route.cctv_count,
        "factors": [
            {
                "label": f.label,
                "status": f.status,
                "raw_value": f.raw_value_label,
                "score": f.normalized_score,
            }
            for f in route.factors
        ],
        "unknown_factors": route.unknown_factors,
        "recommendation_summary": recommendation_explanation,
    }

    system_prompt = (
        "You are a concise, transparent travel-information assistant for SafeRoute. "
        "Explain ONLY the structured route facts provided in JSON. "
        "Strict rules: "
        "1) Never invent crime rates, lighting, CCTV coverage, open businesses, or incident data. "
        "2) Never change or recalculate the Night Score or route ranking. "
        "3) Explicitly preserve uncertainty and mention unknown factors if relevant. "
        "4) Never claim a route is safe, guaranteed safe, or risk-free. "
        "Keep the answer to 2-4 clear sentences."
    )
    user_content = f"Structured route facts:\n{json.dumps(facts)}\n"
    if question:
        user_content += f"\nUser question: {question.strip()[:300]}"
    else:
        user_content += "\nTask: Summarize why this route scored as shown, its facility distribution, and its data limitations."

    owns_client = client is None
    http = client or httpx.AsyncClient(timeout=settings.http_timeout_seconds)
    try:
        resp = await request_with_retry(
            http,
            "POST",
            f"{settings.groq_base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model_id,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.2,
                "max_tokens": 220,
            },
            max_retries=1,
            secrets=[api_key],
        )
        if resp.status_code >= 400:
            return GroqExplainResult(
                explanation=fallback,
                used_ai=False,
                model_used=model_id,
                notice=f"Groq returned HTTP {resp.status_code}; showing deterministic explanation.",
            )
        data = resp.json()
        content = (
            ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        ).strip()
        if not content:
            return GroqExplainResult(
                explanation=fallback,
                used_ai=False,
                model_used=model_id,
                notice="Groq returned an empty response; showing deterministic explanation.",
            )
        return GroqExplainResult(
            explanation=redact_secrets(content, [api_key]),
            used_ai=True,
            model_used=model_id,
        )
    except (httpx.HTTPError, ValueError, KeyError, IndexError) as exc:
        return GroqExplainResult(
            explanation=fallback,
            used_ai=False,
            model_used=model_id,
            notice=redact_secrets(
                f"Groq unavailable ({exc}); showing deterministic explanation.", [api_key]
            ),
        )
    finally:
        if owns_client:
            await http.aclose()
