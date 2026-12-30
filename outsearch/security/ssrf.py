"""SSRF protection for every outbound HTTP request.

Defence in depth:
1. Syntax validation (http/https only, no credentials, no control characters).
2. DNS resolution followed by IP classification (RFC1918, loopback, link-local,
   CGNAT, multicast, reserved, IPv4-mapped IPv6, cloud metadata).
3. A filtering aiohttp resolver re-checks the exact addresses the socket layer
   will connect to, which also mitigates DNS rebinding between validation and use.
4. Redirects are validated hop-by-hop in :mod:`outsearch.fetch`.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit

from ..errors import UnsafeURLError

_BLOCKED_NETWORKS_V4 = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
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
        "255.255.255.255/32",
    )
)
_BLOCKED_NETWORKS_V6 = tuple(
    ipaddress.ip_network(cidr)
    for cidr in (
        "::/128",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
        "2001:db8::/32",
    )
)
_BLOCKED_SUFFIXES = (".local", ".internal", ".localhost", ".home.arpa", ".lan")
_BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain", "ip6-localhost", "metadata.google.internal"}


def is_ip_blocked(ip_text: str) -> bool:
    """Return True when an IP literal must not be contacted by default."""
    try:
        ip = ipaddress.ip_address(ip_text.strip("[]"))
    except ValueError:
        return True
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_ip_blocked(str(ip.ipv4_mapped))
        if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            return True
        return any(ip in net for net in _BLOCKED_NETWORKS_V6)
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
        return True
    return any(ip in net for net in _BLOCKED_NETWORKS_V4)


def validate_url_syntax(url: str) -> str:
    """Validate and normalise the URL shape. Raises :class:`UnsafeURLError`."""
    if not isinstance(url, str) or not url.strip():
        raise UnsafeURLError("URL is empty")
    if len(url) > 4096:
        raise UnsafeURLError("URL is too long")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in url):
        raise UnsafeURLError("URL contains control characters")
    if "\\" in url:
        raise UnsafeURLError("Backslashes are not allowed in URLs")
    try:
        parts = urlsplit(url.strip())
    except ValueError as exc:
        raise UnsafeURLError(f"Malformed URL: {exc}") from exc
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"}:
        raise UnsafeURLError(f"Unsupported URL scheme: {scheme or '(none)'}")
    if parts.username or parts.password:
        raise UnsafeURLError("URLs with embedded credentials are not allowed")
    host = (parts.hostname or "").lower().rstrip(".")
    if not host:
        raise UnsafeURLError("URL has no hostname")
    if any(ch.isspace() for ch in host):
        raise UnsafeURLError("URL hostname contains whitespace")
    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError(f"Invalid URL port: {exc}") from exc
    if port is not None and not (1 <= port <= 65535):
        raise UnsafeURLError("URL port out of range")
    # Normalise hostname to ASCII for DNS comparison.
    try:
        host.encode("idna")
    except UnicodeError as exc:
        raise UnsafeURLError(f"Invalid international hostname: {exc}") from exc
    return url.strip()


class SSRFGuard:
    """Policy object shared by the fetcher, resolver and headless browser."""

    def __init__(
        self,
        *,
        allow_private_networks: bool = False,
        allowed_private_hosts: tuple[str, ...] | list[str] = (),
    ) -> None:
        self.allow_private_networks = allow_private_networks
        self.allowed_private_hosts = tuple(h.lower().lstrip(".") for h in allowed_private_hosts if h)

    def _host_explicitly_allowed(self, host: str) -> bool:
        host = host.lower().rstrip(".")
        return any(host == allowed or host.endswith("." + allowed) for allowed in self.allowed_private_hosts)

    def _hostname_policy(self, host: str) -> None:
        host = host.lower().rstrip(".")
        if self.allow_private_networks or self._host_explicitly_allowed(host):
            return
        if host in _BLOCKED_HOSTNAMES or any(host.endswith(s) for s in _BLOCKED_SUFFIXES):
            raise UnsafeURLError(f"Hostname is not routable on the public Internet: {host}")
        # Single-label hostnames (e.g. "intranet") are internal by convention.
        if "." not in host and ":" not in host:
            raise UnsafeURLError(f"Single-label hostnames are not allowed: {host}")

    def ip_allowed(self, ip_text: str, host: str | None = None) -> bool:
        if self.allow_private_networks:
            return True
        if host and self._host_explicitly_allowed(host):
            return True
        return not is_ip_blocked(ip_text)

    async def validate_url(self, url: str) -> str:
        """Validate URL syntax and every resolved address."""
        cleaned = validate_url_syntax(url)
        parts = urlsplit(cleaned)
        host = (parts.hostname or "").lower().rstrip(".")
        self._hostname_policy(host)
        if self.allow_private_networks or self._host_explicitly_allowed(host):
            return cleaned
        # Literal IP?
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if is_ip_blocked(host):
                raise UnsafeURLError(f"IP address is blocked: {host}")
            return cleaned
        try:
            infos = await asyncio.to_thread(
                socket.getaddrinfo, host, parts.port or (443 if parts.scheme == "https" else 80),
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror as exc:
            raise UnsafeURLError(f"DNS resolution failed for {host}: {exc}") from exc
        if not infos:
            raise UnsafeURLError(f"DNS resolution returned no address for {host}")
        blocked: list[str] = []
        for info in infos:
            ip = info[4][0]
            if not self.ip_allowed(ip, host):
                blocked.append(ip)
        if blocked:
            raise UnsafeURLError(
                f"Hostname {host} resolves to blocked address(es): {', '.join(sorted(set(blocked)))}"
            )
        return cleaned

    async def validate_urls(self, urls: list[str]) -> dict[str, str]:
        """Validate many URLs concurrently; returns valid ones and raises on first failure."""
        results = await asyncio.gather(*(self.validate_url(u) for u in urls), return_exceptions=True)
        valid: dict[str, str] = {}
        for original, result in zip(urls, results, strict=True):
            if isinstance(result, Exception):
                raise result
            valid[original] = result
        return valid


class SafeResolver:
    """aiohttp-compatible resolver that filters DNS answers at connect time."""

    def __init__(self, guard: SSRFGuard) -> None:
        from aiohttp.resolver import ThreadedResolver

        self._guard = guard
        self._inner = ThreadedResolver()

    async def resolve(
        self, host: str, port: int = 0, family: int = socket.AF_INET
    ) -> list[dict]:
        infos = await self._inner.resolve(host, port, family)
        safe = []
        for info in infos:
            # aiohttp 3.14+ uses "host"; older/alternate resolvers may use "sockaddr".
            address = info.get("host") if isinstance(info, dict) else None
            if address is None and isinstance(info, dict) and "sockaddr" in info:
                address = info["sockaddr"][0]
            if address is None:
                continue
            if self._guard.ip_allowed(str(address), host):
                safe.append(info)
        if not safe:
            raise OSError(f"Blocked by SSRF policy: {host} resolved only to disallowed addresses")
        return safe

    async def close(self) -> None:
        await self._inner.close()
