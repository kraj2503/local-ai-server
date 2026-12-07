"""Tuya LAN discovery and authenticated control.

The last-known IP is only a cache. The stable Tuya device ID plus a successful
authenticated status request is the identity check after DHCP changes.
"""

import asyncio
import ipaddress
import json
import logging
import socket
from pathlib import Path
from typing import Any

import tinytuya

from app.core.config import Settings

logger = logging.getLogger(__name__)
TUYA_PORT = 6668
SUPPORTED_VERSIONS = ("3.3", "3.2")


class SmartHomeError(RuntimeError):
    pass


def load_credentials(path: Path | None) -> dict[str, str]:
    if path is None:
        raise SmartHomeError("SMART_HOME_CREDENTIALS_FILE is not configured.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SmartHomeError(
            f"Cannot read smart-home credentials file: {path}"
        ) from exc

    device_id = data.get("device_id")
    local_key = data.get("local_key")
    if not isinstance(device_id, str) or not device_id:
        raise SmartHomeError("Credentials file has no device_id.")
    if not isinstance(local_key, str) or not local_key:
        raise SmartHomeError("Credentials file has no local_key.")

    return {
        "device_id": device_id,
        "local_key": local_key,
        "name": str(data.get("name") or "Wipro Smart Bulb"),
        "product_id": str(data.get("product_id") or ""),
    }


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
            await writer.wait_closed()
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
    device.set_socketTimeout(3)
    try:
        result = device.status()
    except Exception:
        logger.debug("Tuya status attempt failed for %s", host, exc_info=True)
        return None
    if isinstance(result, dict) and isinstance(result.get("dps"), dict):
        return result
    return None


async def authenticated_status(
    host: str, credentials: dict[str, str]
) -> tuple[str, dict[str, Any]] | None:
    for version in SUPPORTED_VERSIONS:
        result = await asyncio.to_thread(
            _status_at, host, credentials["device_id"],
            credentials["local_key"], version,
        )
        if result is not None:
            return version, result
    return None


async def discover_device(
    settings: Settings,
    *,
    last_ip: str | None = None,
) -> tuple[str, str, dict[str, Any], dict[str, str]]:
    """Resolve the device's current DHCP address by authenticated identity."""
    credentials = load_credentials(settings.smart_home_credentials_file)

    # Authenticate the cached endpoint first. A healthy cached address must
    # never trigger a subnet scan.
    if last_ip:
        authenticated = await authenticated_status(last_ip, credentials)
        if authenticated is not None:
            version, status = authenticated
            return last_ip, version, status, credentials

    # Only scan when there is no cached endpoint or its identity check failed.
    networks = get_local_networks()
    candidates = await find_tuya_hosts(
        networks,
        timeout=settings.smart_home_scan_timeout_seconds,
        concurrency=settings.smart_home_scan_concurrency,
    )

    seen: set[str] = set()
    for host in candidates:
        if host == last_ip or host in seen:
            continue
        seen.add(host)
        authenticated = await authenticated_status(host, credentials)
        if authenticated is not None:
            version, status = authenticated
            return host, version, status, credentials

    raise SmartHomeError(
        "Wipro device not found. Check that it is powered on and connected "
        "to the same LAN as Home AI."
    )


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
        device.set_socketTimeout(3)
        response = device.set_value(datapoint, value)
        if isinstance(response, dict) and response.get("Error"):
            raise SmartHomeError("Tuya rejected the requested device command.")
        return response if isinstance(response, dict) else {"result": response}

    return await asyncio.to_thread(_write)
