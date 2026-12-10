"""SMART_HOME_PENDING_FIX_V1: WIPRO_MAC_DHCP_REDISCOVERY_V1: Tuya LAN discovery and authenticated control.

The last-known IP is only a cache. The stable Tuya device ID plus a successful
authenticated status request is the identity check after DHCP changes.
"""

import asyncio
import ipaddress
import json
import logging
import re
import socket
from pathlib import Path
from typing import Any

import tinytuya

from app.core.config import Settings

logger = logging.getLogger(__name__)
TUYA_PORT = 6668
SUPPORTED_VERSIONS = ("3.5", "3.4", "3.3", "3.2", "3.1")


class SmartHomeError(RuntimeError):
    pass


class SmartHomeTimeoutError(SmartHomeError):
    """Raised when bounded LAN discovery exceeds its configured deadline."""


def _configure_tuya_client(device: Any) -> None:
    """Apply short, single-attempt network settings to TinyTuya 1.21.x."""
    device.set_socketTimeout(2)
    device.set_socketRetryLimit(1)
    device.set_socketRetryDelay(0)
    device.set_sendRetryLimit(0)
    device.set_retry(False)


def normalize_mac(value: str | None) -> str | None:
    """Normalize a Wi-Fi MAC address to lower-case colon notation."""
    if value is None or not str(value).strip():
        return None
    raw = str(value).strip().casefold()
    if re.fullmatch(r"[0-9a-f]{12}", raw):
        compact = raw
    elif re.fullmatch(r"(?:[0-9a-f]{2}[:-]){5}[0-9a-f]{2}", raw):
        compact = re.sub(r"[:-]", "", raw)
    else:
        raise SmartHomeError(
            "SMART_HOME_DEVICE_MAC must be a 6-octet Wi-Fi MAC address."
        )
    return ":".join(compact[index:index + 2] for index in range(0, 12, 2))


def load_credentials(
    path: Path | None,
    *,
    mac_address: str | None = None,
) -> dict[str, str]:
    if path is None:
        raise SmartHomeError("SMART_HOME_CREDENTIALS_FILE is not configured.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SmartHomeError(
            f"Cannot read smart-home credentials file: {path}"
        ) from exc

    if not isinstance(data, dict):
        raise SmartHomeError("Smart-home credentials must be a JSON object.")

    device_id = data.get("device_id")
    local_key = data.get("local_key")
    if not isinstance(device_id, str) or not device_id:
        raise SmartHomeError("Credentials file has no device_id.")
    if not isinstance(local_key, str) or not local_key:
        raise SmartHomeError("Credentials file has no local_key.")

    result = {
        "device_id": device_id,
        "local_key": local_key,
        "name": str(data.get("name") or "Wipro Smart Bulb"),
        "product_id": str(data.get("product_id") or ""),
    }
    # An explicit .env value wins; otherwise a mac_address in the external
    # credentials JSON is accepted. MAC is an address hint, never auth.
    configured_mac = normalize_mac(mac_address or data.get("mac_address"))
    if configured_mac:
        result["mac_address"] = configured_mac
    return result


def get_local_networks() -> list[ipaddress.IPv4Network]:
    """Read connected IPv4 networks from Linux iproute2 output."""
    import subprocess

    try:
        route = subprocess.run(
            ["ip", "-j", "route", "get", "1.1.1.1"],
            check=True, capture_output=True, text=True, timeout=3,
        )
        route_data = json.loads(route.stdout)
        interface = route_data[0]["dev"]
        addresses = subprocess.run(
            ["ip", "-j", "-4", "addr", "show", "dev", interface],
            check=True, capture_output=True, text=True, timeout=3,
        )
        address_data = json.loads(addresses.stdout)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, IndexError) as exc:
        raise SmartHomeError(
            "Could not determine the server's local IPv4 subnet using iproute2."
        ) from exc

    networks: list[ipaddress.IPv4Network] = []
    for interface_data in address_data:
        for info in interface_data.get("addr_info", []):
            if info.get("family") != "inet" or info.get("scope") != "global":
                continue
            try:
                network = ipaddress.ip_interface(
                    f"{info['local']}/{info['prefixlen']}"
                ).network
            except (KeyError, ValueError):
                continue
            # Avoid accidental broad scans. Typical home LANs are /24.
            if network.num_addresses <= 1024:
                networks.append(network)
    if not networks:
        raise SmartHomeError(
            "No suitable directly connected IPv4 subnet found (maximum /22)."
        )
    return networks


async def _port_is_open(
    host: str, timeout: float, semaphore: asyncio.Semaphore
) -> bool:
    async with semaphore:
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, TUYA_PORT), timeout=timeout
            )
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), timeout=timeout)
            return True
        except (OSError, asyncio.TimeoutError):
            return False


async def find_tuya_hosts(
    networks: list[ipaddress.IPv4Network],
    *,
    timeout: float,
    concurrency: int,
) -> list[str]:
    semaphore = asyncio.Semaphore(concurrency)
    hosts = [
        str(address)
        for network in networks
        for address in network.hosts()
    ]
    results = await asyncio.gather(
        *(_port_is_open(host, timeout, semaphore) for host in hosts)
    )
    return [host for host, is_open in zip(hosts, results) if is_open]


def _status_at(
    host: str, device_id: str, local_key: str, version: str
) -> dict[str, Any] | None:
    device = tinytuya.Device(
        dev_id=device_id,
        address=host,
        local_key=local_key,
        version=float(version),
    )
    # TinyTuya defaults to five connection retries with a five-second delay.
    # That is unacceptable for a request/response UI path. Use one bounded
    # attempt per protocol, no delayed reconnects, and no payload retransmits.
    _configure_tuya_client(device)
    try:
        result = device.status()
    except Exception:
        logger.debug("Tuya status attempt failed for %s", host, exc_info=True)
        return None
    if isinstance(result, dict) and isinstance(result.get("dps"), dict):
        return result
    return None


async def authenticated_status(
    host: str,
    credentials: dict[str, str],
    *,
    preferred_version: str | None = None,
) -> tuple[str, dict[str, Any]] | None:
    """Authenticate a host, trying the previously successful version first."""
    versions = (
        ([preferred_version] if preferred_version in SUPPORTED_VERSIONS else [])
        + [version for version in SUPPORTED_VERSIONS if version != preferred_version]
    )
    for version in versions:
        result = await asyncio.to_thread(
            _status_at, host, credentials["device_id"],
            credentials["local_key"], version,
        )
        if result is not None:
            return version, result
    return None


def _read_neighbor_entries() -> list[dict[str, Any]]:
    """Read the Linux IPv4 neighbour/ARP cache, with /proc fallback."""
    import subprocess

    try:
        result = subprocess.run(
            ["ip", "-j", "neigh", "show"],
            check=True,
            capture_output=True,
            text=True,
            timeout=2,
        )
        entries = json.loads(result.stdout)
        if isinstance(entries, list) and entries:
            return [entry for entry in entries if isinstance(entry, dict)]
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        logger.debug("Could not read iproute2 neighbour table", exc_info=True)

    # This is useful on minimal Linux images where `ip -j` is unavailable.
    try:
        lines = Path("/proc/net/arp").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []

    entries: list[dict[str, Any]] = []
    for line in lines[1:]:
        fields = line.split()
        if len(fields) < 4 or fields[2] in {"0x0", "0x00"}:
            continue
        entries.append({"dst": fields[0], "lladdr": fields[3], "state": "STALE"})
    return entries


def _neighbor_ips_for_mac(
    entries: list[dict[str, Any]],
    mac_address: str,
    networks: list[ipaddress.IPv4Network],
) -> list[str]:
    """Return all same-subnet IPv4 neighbours matching a Wi-Fi MAC.

    Try REACHABLE/PERMANENT entries before STALE entries. Multiple entries can
    temporarily survive a DHCP move; each candidate is still authenticated.
    """
    expected_mac = normalize_mac(mac_address)
    if expected_mac is None:
        return []

    priorities: dict[str, int] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            actual_mac = normalize_mac(entry.get("lladdr") or entry.get("hwaddr"))
        except SmartHomeError:
            continue
        if actual_mac != expected_mac:
            continue

        state = entry.get("state", [])
        states = [state] if isinstance(state, str) else state
        state_names = {str(item).upper() for item in states}
        if state_names.intersection({"FAILED", "INCOMPLETE"}):
            continue

        try:
            address = ipaddress.IPv4Address(str(entry.get("dst") or entry.get("ip")))
        except ipaddress.AddressValueError:
            continue
        if not any(address in network for network in networks):
            continue

        priority = 0 if state_names.intersection({"REACHABLE", "PERMANENT", "NOARP"}) else (
            1 if state_names.intersection({"DELAY", "PROBE"}) else 2
        )
        ip = str(address)
        priorities[ip] = min(priority, priorities.get(ip, priority))

    return sorted(
        priorities,
        key=lambda value: (priorities[value], int(ipaddress.IPv4Address(value))),
    )


def _neighbor_ip_for_mac(
    entries: list[dict[str, Any]],
    mac_address: str,
    networks: list[ipaddress.IPv4Network],
) -> str | None:
    """Return the best current neighbour candidate for the configured MAC."""
    matches = _neighbor_ips_for_mac(entries, mac_address, networks)
    return matches[0] if matches else None


def find_ips_by_mac(
    mac_address: str,
    networks: list[ipaddress.IPv4Network],
) -> list[str]:
    """Look up every configured Wi-Fi MAC candidate in the local ARP cache."""
    return _neighbor_ips_for_mac(_read_neighbor_entries(), mac_address, networks)


def find_ip_by_mac(
    mac_address: str,
    networks: list[ipaddress.IPv4Network],
) -> str | None:
    """Compatibility helper returning the highest-priority candidate only."""
    matches = find_ips_by_mac(mac_address, networks)
    return matches[0] if matches else None
async def _discover_device_impl(
    settings: Settings,
    *,
    last_ip: str | None = None,
    last_version: str | None = None,
) -> tuple[str, str, dict[str, Any], dict[str, str]]:
    """Resolve the current DHCP address and verify it with Tuya credentials.

    Resolution order:
      1. Authenticated last-known IP (fast path).
      2. Configured Wi-Fi MAC in the local ARP/neighbour cache.
      3. Bounded TCP/6668 subnet scan, then MAC lookup again. The scan itself
         causes neighbour discovery for active hosts even when their Tuya port
         is closed, so the MAC can still identify the right host.

    The MAC is only a locator. A candidate is accepted only after TinyTuya
    authenticates the configured device_id/local_key and returns datapoints.
    """
    credentials = load_credentials(
        settings.smart_home_credentials_file,
        mac_address=getattr(settings, "smart_home_device_mac", None),
    )

    # The cached endpoint avoids discovery when DHCP has not changed.
    if last_ip:
        authenticated = await authenticated_status(
            last_ip, credentials, preferred_version=last_version
        )
        if authenticated is not None:
            version, status = authenticated
            return last_ip, version, status, credentials

    networks = get_local_networks()
    mac_address = credentials.get("mac_address")

    # Prefer the stable hardware address before scanning the subnet.
    if mac_address:
        mac_ips = await asyncio.to_thread(find_ips_by_mac, mac_address, networks)
        for mac_ip in mac_ips:
            if mac_ip == last_ip:
                continue
            authenticated = await authenticated_status(
                mac_ip, credentials, preferred_version=last_version
            )
            if authenticated is not None:
                version, status = authenticated
                logger.info("Resolved Wipro bulb by configured MAC at %s", mac_ip)
                return mac_ip, version, status, credentials
        if mac_ips:
            # A MAC match is a much stronger locator than a generic open port.
            # Do not silently spend minutes scanning the rest of the subnet if
            # the exact MAC candidate rejects the configured Tuya credentials.
            raise SmartHomeError(
                "The configured Wi-Fi MAC "
                f"{mac_address} currently maps to {', '.join(mac_ips)}, but "
                "the bulb did not return authenticated Tuya status there. "
                "The subnet scan was skipped. Check the Tuya device_id/local_key, "
                "confirm this is the bulb's Wi-Fi MAC, and verify that local "
                "Tuya control is enabled for this bulb model."
            )

    # Keep the existing bounded fallback for routers/OSes whose neighbour
    # cache has not learned the bulb yet.
    candidates = await find_tuya_hosts(
        networks,
        timeout=settings.smart_home_scan_timeout_seconds,
        concurrency=settings.smart_home_scan_concurrency,
    )

    if mac_address:
        # Probing the subnet above refreshes ARP entries. Prioritize every IP
        # whose link-layer address matches, even if TCP/6668 was closed.
        mac_ips = await asyncio.to_thread(find_ips_by_mac, mac_address, networks)
        candidates = [*mac_ips, *candidates]

    seen: set[str] = set()
    for host in candidates:
        if host == last_ip or host in seen:
            continue
        seen.add(host)
        authenticated = await authenticated_status(
            host, credentials, preferred_version=last_version
        )
        if authenticated is not None:
            version, status = authenticated
            return host, version, status, credentials

    raise SmartHomeError(
        "Wipro bulb was not found on the Home AI LAN. Confirm it is powered on, "
        "uses the same Wi-Fi/LAN, and that SMART_HOME_DEVICE_MAC is its Wi-Fi "
        "MAC (not a Bluetooth address). If the bulb does not expose Tuya LAN "
        "control on TCP/6668, this Wi-Fi integration cannot control that model."
    )


async def discover_device(
    settings: Settings,
    *,
    last_ip: str | None = None,
    last_version: str | None = None,
) -> tuple[str, str, dict[str, Any], dict[str, str]]:
    """Run discovery with a hard wall-clock deadline for API and agent callers."""
    timeout = float(getattr(settings, "smart_home_discovery_timeout_seconds", 18))
    try:
        return await asyncio.wait_for(
            _discover_device_impl(
                settings, last_ip=last_ip, last_version=last_version
            ),
            timeout=timeout,
        )
    except asyncio.TimeoutError as exc:
        raise SmartHomeTimeoutError(
            f"Wipro discovery exceeded its {timeout:g}-second deadline. "
            "The request was stopped; check the server log for the last discovery stage."
        ) from exc


async def read_status(
    host: str, version: str, credentials: dict[str, str]
) -> dict[str, Any]:
    result = await asyncio.to_thread(
        _status_at, host, credentials["device_id"],
        credentials["local_key"], version,
    )
    if result is None:
        raise SmartHomeError("The device did not return an authenticated status.")
    return result


async def set_datapoint(
    host: str,
    version: str,
    credentials: dict[str, str],
    datapoint: str,
    value: Any,
) -> dict[str, Any]:
    def _write() -> dict[str, Any]:
        device = tinytuya.Device(
            dev_id=credentials["device_id"],
            address=host,
            local_key=credentials["local_key"],
            version=float(version),
        )
        # Never resend a control command automatically after an ambiguous ACK.
        _configure_tuya_client(device)
        response = device.set_value(datapoint, value)
        if isinstance(response, dict) and response.get("Error"):
            raise SmartHomeError("Tuya rejected the requested device command.")
        return response if isinstance(response, dict) else {"result": response}

    return await asyncio.to_thread(_write)
