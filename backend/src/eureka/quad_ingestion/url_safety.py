"""Public-destination validation for URLs fetched by QUAD ingestion."""

import ipaddress
import socket
from urllib.parse import urlsplit

_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")


def _is_public_ip(address: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True only when an IP (and any IPv4-mapped form) is strictly globally routable."""
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if isinstance(address, ipaddress.IPv4Address) and address in _CGNAT_NETWORK:
        return False
    return (
        address.is_global
        and not address.is_private
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_reserved
        and not address.is_unspecified
    )


def validate_public_http_url(url: str) -> str:
    """Reject non-HTTP URLs and any hostname resolving to a non-public IP address."""
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Invalid scrape URL.") from exc

    if parsed.scheme.lower() not in {"http", "https"} or not hostname or parsed.username or parsed.password:
        raise ValueError("Scrape URL must use HTTP(S) and must not contain credentials.")

    host = hostname.rstrip(".").lower()
    if host in {"localhost", "metadata", "metadata.google.internal", "instance-data"} or host.endswith(
        (".localhost", ".local", ".internal")
    ):
        raise ValueError("Scrape URL targets a reserved hostname.")

    try:
        literal = ipaddress.ip_address(host.split("%", 1)[0])
        addresses = [literal]
    except ValueError:
        try:
            resolved = socket.getaddrinfo(host, port or (443 if parsed.scheme.lower() == "https" else 80), type=socket.SOCK_STREAM)
        except OSError as exc:
            raise ValueError("Scrape URL hostname could not be resolved.") from exc
        addresses = [ipaddress.ip_address(item[4][0].split("%", 1)[0]) for item in resolved]

    if not addresses or any(not _is_public_ip(address) for address in addresses):
        raise ValueError("Scrape URL must resolve exclusively to public IP addresses.")
    return url
