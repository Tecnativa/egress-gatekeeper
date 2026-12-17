#!/usr/bin/env python3
import ipaddress
import logging
import os
import re
import subprocess
import time

from dns.inet import is_address
from dns.resolver import NXDOMAIN, LifetimeTimeout, NoAnswer, NoNameservers, Resolver

logging.basicConfig(
    level=os.getenv("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(message)s",
)


def env_flag(key: str, default: bool = False) -> bool:
    raw = os.getenv(key, "").strip().lower()
    return default if not raw else raw in {"true", "1", "yes", "on", "enabled"}


def env_int(key: str, default: int = 0) -> int:
    return int(os.getenv(key) or default)


logger = logging.getLogger("gateway")
REFRESH_INTERVAL = env_int("REFRESH_INTERVAL", 60)
FAILURE_INTERVAL = min(REFRESH_INTERVAL, env_int("FAILURE_INTERVAL", 5))
RETRY_INTERVAL = min(REFRESH_INTERVAL, env_int("RETRY_INTERVAL_ANY", 15))
IP_TTL = max(REFRESH_INTERVAL, env_int("IP_TTL", 900))
enable_ipv4 = env_flag("ENABLE_IPV4", True)
enable_ipv6 = env_flag("ENABLE_IPV6", False)
oneshot = env_flag("ONESHOT", False)
raw_hosts = [
    host
    for key, value in os.environ.items()
    if key.startswith("ALLOWED_HOSTS")
    for host in value.split()
]

logger.info(f"Allowing connection to {raw_hosts}")

# Respect the runtime-provided dns resolver configuration.
resolver = Resolver()
allowed_hosts = set()
allowed_ipv4 = set()
allowed_ipv6 = set()
for host in raw_hosts:
    try:
        ip_addr = ipaddress.ip_address(host)
        if ip_addr.version == 4:
            allowed_ipv4.add(str(ip_addr))
        else:
            allowed_ipv6.add(str(ip_addr))
    except ValueError:
        allowed_hosts.add(host)

# Allow DNS queries to every IP address found in resolv.conf.
with open("/etc/resolv.conf") as fd:
    words = re.split(r"[\s\[\]()]+", fd.read())
for ip in sorted(set(filter(is_address, words))):
    logger.info(f"Allowing DNS queries to {ip}")
    dns_set = "dns6" if ":" in ip else "dns4"
    subprocess.run(
        ["nft", "add", "element", "inet", "gateway", dns_set, "{", ip, "}"],
        check=True,
    )
# Allow static IPs
for ip in sorted(allowed_ipv4 | allowed_ipv6):
    nft_set = "allowed6" if ":" in ip else "allowed4"
    subprocess.run(
        ["nft", "add", "element", "inet", "gateway", nft_set, "{", ip, "}"],
        check=True,
    )
while True:
    failed = 0
    resolved = set()
    # Resolve domains
    for host in allowed_hosts:
        try:
            answer4 = resolver.resolve(host, "A") if enable_ipv4 else []
            answer6 = resolver.resolve(host, "AAAA") if enable_ipv6 else []
        except (NXDOMAIN, NoAnswer, LifetimeTimeout, NoNameservers) as e:
            logger.warning(f"Could not resolve {host}: {e}")
            failed += 1
            continue
        resolved.update(str(ip) for ip in [*answer4, *answer6])
    # Allow resolved domain IPs for IP_TTL
    script = ""
    for ip in sorted(resolved - allowed_ipv4 - allowed_ipv6):
        nft_set = "allowed6" if ":" in ip else "allowed4"
        # Re-adding an element doesn't reset its timeout before kernel 6.12
        # change to just add when we drop support for debian 12 and ubuntu 24.04 hosts
        script += (
            f"add element inet gateway {nft_set} {{ {ip} }}\n"
            f"delete element inet gateway {nft_set} {{ {ip} }}\n"
            f"add element inet gateway {nft_set} {{ {ip} timeout {IP_TTL}s }}\n"
        )
    if script:
        subprocess.run(["nft", "-f", "-"], input=script, text=True, check=True)
    if oneshot:
        raise SystemExit(0)
    delay = REFRESH_INTERVAL
    if failed:
        all_failed = failed == len(allowed_hosts)
        delay = FAILURE_INTERVAL if all_failed else RETRY_INTERVAL
        logger.info(f"{failed}/{len(allowed_hosts)} lookups failed, retry in {delay}s")
    time.sleep(delay)
