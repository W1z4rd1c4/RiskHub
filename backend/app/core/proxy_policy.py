"""Dependency-free proxy trust policy shared by runtime and installer validation."""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Iterable

logger = logging.getLogger("core.client_ip")

DEFAULT_TRUSTED_PROXIES: tuple[str, ...] = (
    "127.0.0.1",
    "::1",
)

_BROAD_TRUSTED_PROXY_WARNINGS: tuple[str, ...] = (
    "0.0.0.0/0",
    "::/0",
    "10.0.0.0/8",
    "100.64.0.0/10",
    "172.16.0.0/12",
    "192.168.0.0/16",
    "fc00::/7",
    "fd00::/8",
)

# Any IPv4 CIDR shorter than /20 (> 4,096 addresses) or IPv6 CIDR shorter than /64
# exceeds a safe narrow proxy-hop trust boundary.
_MIN_NARROW_IPV4_PREFIXLEN = 20
_MIN_NARROW_IPV6_PREFIXLEN = 64
_IPV4_MAPPED_IPV6_NETWORK = ipaddress.IPv6Network("::ffff:0:0/96")


def parse_trusted_networks(
    trusted_proxies: Iterable[str],
) -> list[ipaddress.IPv4Network | ipaddress.IPv6Network]:
    networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network] = []
    for entry in trusted_proxies:
        token = entry.strip()
        if not token:
            continue
        try:
            if "/" in token:
                network = ipaddress.ip_network(token, strict=False)
            else:
                address = ipaddress.ip_address(token)
                prefix = 32 if address.version == 4 else 128
                network = ipaddress.ip_network(f"{address}/{prefix}", strict=False)
            networks.append(network)
        except ValueError as exc:
            logger.warning("invalid_trusted_proxy_config entry=%s error=%s", entry, exc)
    return networks


def _is_broad_trusted_network(
    network: ipaddress.IPv4Network | ipaddress.IPv6Network,
    broad_networks: list[ipaddress.IPv4Network | ipaddress.IPv6Network],
) -> bool:
    if isinstance(network, ipaddress.IPv6Network) and network.overlaps(_IPV4_MAPPED_IPV6_NETWORK):
        if network.prefixlen < _IPV4_MAPPED_IPV6_NETWORK.prefixlen:
            return True
        mapped_ipv4 = network.network_address.ipv4_mapped
        if mapped_ipv4 is not None:
            network = ipaddress.IPv4Network(f"{mapped_ipv4}/{network.prefixlen - 96}", strict=False)
    if isinstance(network, ipaddress.IPv4Network) and network.prefixlen < _MIN_NARROW_IPV4_PREFIXLEN:
        return True
    if isinstance(network, ipaddress.IPv6Network) and network.prefixlen < _MIN_NARROW_IPV6_PREFIXLEN:
        return True
    for broad in broad_networks:
        if network.version == broad.version and network.prefixlen <= broad.prefixlen and network.overlaps(broad):
            return True
    return False


def find_broad_trusted_proxy_entries(trusted_proxies: Iterable[str]) -> list[str]:
    broad_networks = parse_trusted_networks(_BROAD_TRUSTED_PROXY_WARNINGS)
    flagged: list[str] = []
    for entry in trusted_proxies:
        networks = parse_trusted_networks([entry])
        if not networks:
            continue
        network = networks[0]
        if _is_broad_trusted_network(network, broad_networks):
            flagged.append(entry.strip())
    return flagged
