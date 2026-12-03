"""URL safety guards for server-side fetching (SSRF protection).

Every outbound HTTP fetch made by processing tools must pass through
`assert_safe_url` first: scheme check, hostname check, DNS resolution
and a block on private/loopback/link-local/reserved addresses. Redirect
hops are re-validated individually, so an attacker cannot bounce the
crawler from a public host to 169.254.169.254 or localhost.

`ALLOW_PRIVATE_FETCH=true` (tests / local fixtures only) relaxes the
private-IP rule — it must never be enabled in production.
"""
from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from app.core.config import settings


class UnsafeURLError(ValueError):
    """Raised when a URL targets a blocked scheme, host or address."""


# Explicit deny-list — includes ranges `ipaddress` does not always flag
# (carrier-grade NAT, benchmarking, IPv6 ULA, IPv4-mapped, ...).
_BLOCKED_NETWORKS = [
    ipaddress.ip_network(net)
    for net in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.0.2.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "198.51.100.0/24",
        "203.0.113.0/24",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "64:ff9b::/96",
        "100::/64",
        "2001:db8::/32",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
]

_BLOCKED_HOST_SUFFIXES = (
    ".localhost",
    ".local",
    ".internal",
    ".home.arpa",
    ".intranet",
    ".corp",
)
_BLOCKED_HOSTS = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"}


def _ip_is_blocked(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if ip.version == 6 and ip.ipv4_mapped is not None:  # ::ffff:127.0.0.1
        ip = ip.ipv4_mapped
    if any(ip in net for net in _BLOCKED_NETWORKS):
        return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
        or ip.is_unspecified
    )


def resolve_host(host: str) -> list[str]:
    """Resolve a hostname to its IP addresses (raises UnsafeURLError)."""
    try:
        infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Cannot resolve host '{host}'.") from exc
    ips: set[str] = set()
    for info in infos:
        addr = info[4][0]
        try:
            ips.add(str(ipaddress.ip_address(addr)))
        except ValueError:
            continue
    if not ips:
        raise UnsafeURLError(f"Cannot resolve host '{host}'.")
    return sorted(ips)


def assert_safe_url(url: str) -> None:
    """Validate a URL before fetching it. Raises UnsafeURLError."""
    if not url or not isinstance(url, str):
        raise UnsafeURLError("Empty URL.")
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError(f"Scheme '{parsed.scheme or '(none)'}' is not allowed.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURLError("URL has no hostname.")
    if host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise UnsafeURLError(f"Host '{host}' is blocked.")
    # Literal IP in the URL — check it directly.
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        if _ip_is_blocked(literal) and not settings.ALLOW_PRIVATE_FETCH:
            raise UnsafeURLError(f"Address {host} is blocked (private/reserved).")
        return
    # Hostname: resolve and check every answer (defeats DNS round-robin tricks).
    if settings.ALLOW_PRIVATE_FETCH:
        return
    for ip in resolve_host(host):
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if _ip_is_blocked(addr):
            raise UnsafeURLError(f"Host '{host}' resolves to blocked address {ip}.")
