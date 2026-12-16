"""Bounded HTTP retry helper with exponential backoff, jitter & secret redaction."""

import asyncio
import random
from typing import Any
import httpx

from app.config import redact_secrets

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
NON_RETRYABLE_STATUS_CODES = {400, 401, 403, 404, 422}


async def request_with_retry(
    http: httpx.AsyncClient,
    method: str,
    url: str,
    *,
    max_retries: int = 2,
    base_delay: float = 0.35,
    secrets: list[str] | None = None,
    **kwargs: Any,
) -> httpx.Response:
    """Execute an HTTP request with bounded retries on transient failures only.

    Never retries authentication or invalid-request errors (400, 401, 403, 404, 422).
    Scrubs any secret values from error messages.
    """
    last_exc: Exception | None = None
    secret_list = secrets or []

    for attempt in range(max_retries + 1):
        try:
            resp = await http.request(method, url, **kwargs)
            if resp.status_code in NON_RETRYABLE_STATUS_CODES:
                return resp
            if resp.status_code in RETRYABLE_STATUS_CODES and attempt < max_retries:
                delay = base_delay * (2**attempt) + random.uniform(0.05, 0.2)
                await asyncio.sleep(delay)
                continue
            return resp
        except (httpx.TimeoutException, httpx.ConnectError, httpx.RemoteProtocolError) as exc:
            last_exc = exc
            if attempt < max_retries:
                delay = base_delay * (2**attempt) + random.uniform(0.05, 0.2)
                await asyncio.sleep(delay)
                continue
            cleaned_msg = redact_secrets(str(exc), secret_list)
            raise httpx.HTTPError(cleaned_msg) from exc

    if last_exc is not None:
        raise httpx.HTTPError(redact_secrets(str(last_exc), secret_list)) from last_exc
    raise httpx.HTTPError("HTTP request failed after bounded retries.")
