"""Pull a bounded CSV export from the administrator's configured ERP feed."""

import asyncio
import os
import re

import httpx
from fastapi import HTTPException

from factory_import import parse_timestamp

MAX_ERP_CSV_BYTES = 5 * 1024 * 1024
ERP_FEED_TIMEOUT_SECONDS = 15


def configured_erp_sync_interval(feed_configured: bool) -> int | None:
    interval = os.getenv("INDOFLOW_ERP_SYNC_INTERVAL_MINUTES", "")
    if not interval:
        return None
    if not (interval.isascii() and interval.isdecimal() and len(interval) <= 4 and 1 <= int(interval) <= 1440):
        raise RuntimeError("INDOFLOW_ERP_SYNC_INTERVAL_MINUTES must be between 1 and 1440")
    if not feed_configured:
        raise RuntimeError("Scheduled ERP sync requires a configured ERP feed")
    return int(interval)


def configured_erp_feed() -> tuple[httpx.URL, str] | None:
    url = os.getenv("INDOFLOW_ERP_FEED_URL", "")
    token = os.getenv("INDOFLOW_ERP_FEED_TOKEN", "")
    if not url and not token:
        return None
    try:
        endpoint = httpx.URL(url)
        if (
            endpoint.scheme != "https" or not endpoint.host or endpoint.userinfo
            or endpoint.query or endpoint.fragment or any(ord(char) <= 32 or ord(char) == 127 for char in url)
            or not re.fullmatch(r"[A-Za-z0-9._~+/\-]+=*", token)
        ):
            raise ValueError
    except (httpx.InvalidURL, ValueError):
        raise RuntimeError("The ERP feed requires an HTTPS URL and a bearer credential") from None
    return endpoint, token


async def fetch_erp_csv() -> tuple[bytes, str]:
    config = configured_erp_feed()
    if config is None:
        raise HTTPException(404, "Direct ERP feed is not configured")
    endpoint, token = config
    headers = {"Authorization": f"Bearer {token}", "Accept": "text/csv", "Accept-Encoding": "identity"}
    try:
        async with asyncio.timeout(ERP_FEED_TIMEOUT_SECONDS), httpx.AsyncClient(
            trust_env=False, follow_redirects=False, timeout=ERP_FEED_TIMEOUT_SECONDS,
        ) as client:
            async with client.stream("GET", endpoint, headers=headers) as response:
                media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                if response.status_code != 200 or media_type != "text/csv":
                    raise HTTPException(502, "ERP feed did not return a CSV export")
                if response.headers.get("content-encoding", "identity").lower() != "identity":
                    raise HTTPException(502, "ERP feed must return an uncompressed CSV export")
                timestamp = response.headers.get("x-source-timestamp", "")
                try:
                    if not parse_timestamp(timestamp):
                        raise ValueError
                except (HTTPException, ValueError):
                    raise HTTPException(502, "ERP feed returned an invalid or missing source timestamp") from None
                length = response.headers.get("content-length")
                if length is not None and (not length.isascii() or not length.isdecimal()):
                    raise HTTPException(502, "ERP feed returned an invalid content length")
                if length is not None and (len(length) > 10 or int(length) > MAX_ERP_CSV_BYTES):
                    raise HTTPException(502, "ERP feed exceeds the 5 MiB import limit")
                body = bytearray()
                async for chunk in response.aiter_raw():
                    if len(body) + len(chunk) > MAX_ERP_CSV_BYTES:
                        raise HTTPException(502, "ERP feed exceeds the 5 MiB import limit")
                    body.extend(chunk)
                return bytes(body), timestamp
    except (TimeoutError, httpx.TimeoutException):
        raise HTTPException(504, "ERP feed timed out") from None
    except httpx.RequestError:
        raise HTTPException(502, "Could not reach the ERP feed") from None
