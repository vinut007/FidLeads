"""Best-effort IP -> "City, Region, Country" lookup for the admin users page.

Keyless, free endpoint (ipwho.is, HTTPS, no account). Only called from a
post-login background task with a short timeout, so login never waits on it
and any failure simply leaves the location blank.

Loopback/private/test addresses are rejected locally — that also keeps the
test suite from ever touching the network (TestClient's peer is
"testclient", which is not even a valid IP).
"""
from __future__ import annotations

import ipaddress
import logging
import threading

import httpx

logger = logging.getLogger(__name__)

_TIMEOUT = 3.0
_cache: dict[str, str | None] = {}
_lock = threading.Lock()


def lookup_location(ip: str | None) -> str | None:
    """Return "City, Region, Country" for a public IP, else None."""
    if not ip:
        return None
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return None  # "testclient" / "unknown" / malformed
    if not addr.is_global:
        return None  # loopback / private / reserved — no public location

    with _lock:
        if ip in _cache:
            return _cache[ip]

    label: str | None = None
    try:
        res = httpx.get(f"https://ipwho.is/{ip}", timeout=_TIMEOUT, follow_redirects=True)
        if res.status_code == 200:
            data = res.json()
            if data.get("success", True):
                parts = [data.get("city"), data.get("region"), data.get("country")]
                label = ", ".join(p for p in parts if p) or None
    except Exception:  # noqa: BLE001 - geo lookup is never critical
        logger.debug("geoip lookup failed for %s", ip, exc_info=True)

    with _lock:
        _cache[ip] = label
    return label
