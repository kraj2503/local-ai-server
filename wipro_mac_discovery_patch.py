#!/usr/bin/env python3
"""Apply the Wipro/Tuya MAC-based DHCP rediscovery fix to Home AI.

Run from the root of kraj2503/local-ai-server (main branch):
    python3 /mnt/data/wipro_mac_discovery_patch.py

The patch is deliberately self-contained and does not need network access.
It validates every expected source fragment before writing anything. It does
not touch the credentials file or commit secrets to Git.
"""

from __future__ import annotations

import argparse
import ast
import sys
from pathlib import Path


PATCH_MARKER = "WIPRO_MAC_DHCP_REDISCOVERY_V1"


TUYA_IMPORT_OLD = "import logging\nimport socket\n"
TUYA_IMPORT_NEW = "import logging\nimport re\nimport socket\n"

SUPPORTED_VERSIONS_OLD = 'SUPPORTED_VERSIONS = ("3.3", "3.2")'
SUPPORTED_VERSIONS_NEW = 'SUPPORTED_VERSIONS = ("3.5", "3.4", "3.3", "3.2", "3.1")'

AUTHENTICATED_STATUS_OLD = '''async def authenticated_status(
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
'''

AUTHENTICATED_STATUS_NEW = '''async def authenticated_status(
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
'''

LOAD_CREDENTIALS_OLD = '''def load_credentials(path: Path | None) -> dict[str, str]:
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
'''

LOAD_CREDENTIALS_NEW = '''def normalize_mac(value: str | None) -> str | None:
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
'''

DISCOVERY_OLD = '''async def discover_device(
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
'''

NEIGHBOR_HELPERS = '''def _read_neighbor_entries() -> list[dict[str, Any]]:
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
'''


DISCOVERY_NEW = '''async def discover_device(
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
'''

TOOLS_CREDENTIAL_OLD = 'load_credentials(settings.smart_home_credentials_file)'
TOOLS_CREDENTIAL_NEW = '''load_credentials(
            settings.smart_home_credentials_file,
            mac_address=getattr(settings, "smart_home_device_mac", None),
        )'''

TOOLS_DISCOVERY_ENSURE_OLD = '''ip, version, status, _ = await discover_device(
            settings, last_ip=device.last_ip if device else None
        )'''
TOOLS_DISCOVERY_ENSURE_NEW = '''ip, version, status, _ = await discover_device(
            settings,
            last_ip=device.last_ip if device else None,
            last_version=device.protocol_version if device else None,
        )'''

TOOLS_DISCOVERY_READ_OLD = '''ip, version, status, _ = await discover_device(
            settings, last_ip=device.last_ip
        )'''
TOOLS_DISCOVERY_READ_NEW = '''ip, version, status, _ = await discover_device(
            settings,
            last_ip=device.last_ip,
            last_version=device.protocol_version,
        )'''

TOOLS_DISCOVERY_CONTROL_OLD = '''ip, version, before, _ = await discover_device(
                settings, last_ip=device.last_ip
            )'''
TOOLS_DISCOVERY_CONTROL_NEW = '''ip, version, before, _ = await discover_device(
                settings,
                last_ip=device.last_ip,
                last_version=device.protocol_version,
            )'''

ENV_OLD = "SMART_HOME_CREDENTIALS_FILE="
ENV_NEW = "SMART_HOME_CREDENTIALS_FILE=\n# Wi-Fi MAC from your router's connected-device list (not a Bluetooth MAC).\nSMART_HOME_DEVICE_MAC=\n"

CONFIG_OLD = "    smart_home_credentials_file: Path | None = None\n"
CONFIG_NEW = (
    "    smart_home_credentials_file: Path | None = None\n"
    "    # Stable Wi-Fi hardware address used to rediscover the bulb after DHCP changes.\n"
    "    smart_home_device_mac: str | None = None\n"
)

ROUTE_DISCOVER_OLD = '''        credentials = load_credentials(settings.smart_home_credentials_file)
        previous = await session.get(SmartHomeDevice, credentials["device_id"])'''
ROUTE_DISCOVER_NEW = '''        credentials = load_credentials(
            settings.smart_home_credentials_file,
            mac_address=settings.smart_home_device_mac,
        )
        previous = await session.get(SmartHomeDevice, credentials["device_id"])'''

ROUTE_DISCOVER_PREVIOUS_OLD = "        previous_ip = previous.last_ip if previous else None\n"
ROUTE_DISCOVER_PREVIOUS_NEW = (
    "        previous_ip = previous.last_ip if previous else None\n"
    "        previous_version = previous.protocol_version if previous else None\n"
)

ROUTE_DISCOVER_CALL_OLD = '''            settings, last_ip=previous_ip
        )'''
ROUTE_DISCOVER_CALL_NEW = '''            settings, last_ip=previous_ip, last_version=previous_version
        )'''

ROUTE_STATUS_OLD = '''    try:
        credentials = load_credentials(settings.smart_home_credentials_file)
        status = await read_status(ip, version, credentials)
    except SmartHomeError as exc:
        device = await session.get(SmartHomeDevice, device_id)
        if device is not None:
            device.is_online = False
            await session.commit()
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    device = await session.get(SmartHomeDevice, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not registered.")
    device.last_ip = ip
    device.protocol_version = version
'''

ROUTE_STATUS_NEW = '''    try:
        # Resolve again on every status request; last_ip is only a cache and may
        # have expired after the router assigned a new DHCP lease.
        ip, version, status, credentials = await discover_device(
            settings, last_ip=ip, last_version=version
        )
        if credentials["device_id"] != device_id:
            raise SmartHomeError(
                "The requested registry device does not match the configured bulb."
            )
    except SmartHomeError as exc:
        device = await session.get(SmartHomeDevice, device_id)
        if device is not None:
            device.is_online = False
            await session.commit()
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    device = await session.get(SmartHomeDevice, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not registered.")
    device.last_ip = ip
    device.protocol_version = version
'''

ROUTE_COMMAND_OLD = '''    try:
        credentials = load_credentials(settings.smart_home_credentials_file)
        if payload.command == "color":
'''
ROUTE_COMMAND_NEW = '''    try:
        # Re-resolve before every write. This repairs a stale registry IP after
        # DHCP changes without requiring the user to rediscover manually.
        ip, version, _, credentials = await discover_device(
            settings, last_ip=ip, last_version=version
        )
        if credentials["device_id"] != device_id:
            raise SmartHomeError(
                "The requested registry device does not match the configured bulb."
            )
        if payload.command == "color":
'''

ROUTE_COMMAND_CACHE_OLD = '''    device.is_online = True
    device.last_seen_at = datetime.now(timezone.utc)
    await session.commit()
    return {
        "status": "command_sent",'''
ROUTE_COMMAND_CACHE_NEW = '''    device.last_ip = ip
    device.protocol_version = version
    device.is_online = True
    device.last_seen_at = datetime.now(timezone.utc)
    await session.commit()
    return {
        "status": "command_sent",'''

TEST_FILE = r'''"""Regression tests for Wipro/Tuya MAC-based DHCP rediscovery."""

import asyncio
import ipaddress
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.smart_home import tuya_lan


def test_normalize_mac_accepts_colon_dash_and_plain_formats():
    expected = "aa:bb:cc:dd:ee:ff"
    assert tuya_lan.normalize_mac("AA:BB:CC:DD:EE:FF") == expected
    assert tuya_lan.normalize_mac("AA-BB-CC-DD-EE-FF") == expected
    assert tuya_lan.normalize_mac("aabbccddeeff") == expected
    assert tuya_lan.normalize_mac(None) is None


def test_normalize_mac_rejects_invalid_input():
    for value in ("not-a-mac", "aa:bb:cc:dd:ee:ffzz", "aa.bb.cc.dd.ee.ff"):
        with pytest.raises(tuya_lan.SmartHomeError, match="Wi-Fi MAC"):
            tuya_lan.normalize_mac(value)


def test_neighbor_lookup_matches_mac_and_restricts_to_connected_subnet():
    network = ipaddress.ip_network("192.168.1.0/24")
    entries = [
        {"dst": "192.168.1.44", "lladdr": "AA-BB-CC-DD-EE-FF", "state": ["STALE"]},
        {"dst": "192.168.2.44", "lladdr": "aa:bb:cc:dd:ee:ff", "state": ["REACHABLE"]},
        {"dst": "192.168.1.45", "lladdr": "11:22:33:44:55:66", "state": ["REACHABLE"]},
        {"dst": "192.168.1.46", "lladdr": "aa:bb:cc:dd:ee:ff", "state": ["FAILED"]},
    ]
    assert tuya_lan._neighbor_ip_for_mac(
        entries, "aa:bb:cc:dd:ee:ff", [network]
    ) == "192.168.1.44"


def test_mac_lookup_prefers_reachable_entry_when_old_dhcp_entry_lingers():
    network = ipaddress.ip_network("192.168.1.0/24")
    entries = [
        {"dst": "192.168.1.40", "lladdr": "de:ad:be:ef:12:34", "state": ["STALE"]},
        {"dst": "192.168.1.91", "lladdr": "de:ad:be:ef:12:34", "state": ["REACHABLE"]},
    ]
    assert tuya_lan._neighbor_ips_for_mac(
        entries, "de:ad:be:ef:12:34", [network]
    ) == ["192.168.1.91", "192.168.1.40"]


def test_find_ip_by_mac_reads_neighbour_cache(monkeypatch):
    entries = [
        {"dst": "192.168.1.80", "lladdr": "de:ad:be:ef:12:34", "state": "REACHABLE"}
    ]
    monkeypatch.setattr(tuya_lan, "_read_neighbor_entries", lambda: entries)
    assert tuya_lan.find_ip_by_mac(
        "DE-AD-BE-EF-12-34", [ipaddress.ip_network("192.168.1.0/24")]
    ) == "192.168.1.80"


def _settings(tmp_path: Path, mac: str | None = None):
    return SimpleNamespace(
        smart_home_credentials_file=tmp_path / "tuya.json",
        smart_home_device_mac=mac,
        smart_home_scan_timeout_seconds=1,
        smart_home_scan_concurrency=16,
    )


def _credentials(*args, **kwargs):
    return {
        "device_id": "stable-tuya-device-id",
        "local_key": "0123456789abcdef",
        "name": "Wipro Smart Bulb",
        "product_id": "",
        "mac_address": "aa:bb:cc:dd:ee:ff",
    }


def test_authenticated_status_tries_newer_tuya_protocols_first(monkeypatch):
    calls = []

    def fake_status(host, device_id, local_key, version):
        calls.append(version)
        return {"dps": {"20": True}} if version == "3.5" else None

    monkeypatch.setattr(tuya_lan, "_status_at", fake_status)
    result = asyncio.run(
        tuya_lan.authenticated_status(
            "192.168.1.90",
            {"device_id": "device-id", "local_key": "local-key"},
        )
    )
    assert result == ("3.5", {"dps": {"20": True}})
    assert calls == ["3.5"]


def test_authenticated_status_prefers_cached_version(monkeypatch):
    calls = []

    def fake_status(host, device_id, local_key, version):
        calls.append(version)
        return {"dps": {"20": True}} if version == "3.3" else None

    monkeypatch.setattr(tuya_lan, "_status_at", fake_status)
    result = asyncio.run(
        tuya_lan.authenticated_status(
            "192.168.1.90",
            {"device_id": "device-id", "local_key": "local-key"},
            preferred_version="3.3",
        )
    )
    assert result == ("3.3", {"dps": {"20": True}})
    assert calls == ["3.3"]


def test_discovery_keeps_fast_authenticated_cached_ip(monkeypatch, tmp_path):
    monkeypatch.setattr(tuya_lan, "load_credentials", _credentials)
    monkeypatch.setattr(
        tuya_lan,
        "authenticated_status",
        AsyncMock(return_value=("3.3", {"dps": {"20": True}})),
    )
    monkeypatch.setattr(
        tuya_lan,
        "get_local_networks",
        lambda: pytest.fail("healthy cached IP must not scan"),
    )

    result = asyncio.run(
        tuya_lan.discover_device(_settings(tmp_path), last_ip="192.168.1.20")
    )
    assert result[0] == "192.168.1.20"
    assert result[1] == "3.3"
    assert result[2]["dps"]["20"] is True


def test_discovery_uses_mac_before_subnet_scan(monkeypatch, tmp_path):
    network = ipaddress.ip_network("192.168.1.0/24")
    monkeypatch.setattr(tuya_lan, "load_credentials", _credentials)
    monkeypatch.setattr(tuya_lan, "get_local_networks", lambda: [network])
    monkeypatch.setattr(tuya_lan, "find_ips_by_mac", lambda mac, networks: ["192.168.1.88"])
    monkeypatch.setattr(
        tuya_lan,
        "authenticated_status",
        AsyncMock(return_value=("3.3", {"dps": {"20": False}})),
    )
    monkeypatch.setattr(
        tuya_lan,
        "find_tuya_hosts",
        AsyncMock(side_effect=AssertionError("MAC path should avoid subnet scan")),
    )

    result = asyncio.run(
        tuya_lan.discover_device(_settings(tmp_path, "aa:bb:cc:dd:ee:ff"))
    )
    assert result[0] == "192.168.1.88"
    assert result[1] == "3.3"


def test_discovery_falls_back_to_authenticated_port_scan(monkeypatch, tmp_path):
    network = ipaddress.ip_network("192.168.1.0/24")
    monkeypatch.setattr(tuya_lan, "load_credentials", _credentials)
    monkeypatch.setattr(tuya_lan, "get_local_networks", lambda: [network])
    monkeypatch.setattr(tuya_lan, "find_ips_by_mac", lambda mac, networks: [])
    monkeypatch.setattr(
        tuya_lan, "find_tuya_hosts", AsyncMock(return_value=["192.168.1.90"])
    )
    monkeypatch.setattr(
        tuya_lan,
        "authenticated_status",
        AsyncMock(return_value=("3.3", {"dps": {"20": True}})),
    )

    result = asyncio.run(
        tuya_lan.discover_device(_settings(tmp_path, "aa:bb:cc:dd:ee:ff"))
    )
    assert result[0] == "192.168.1.90"
    assert result[2]["dps"]["20"] is True
'''


def replace_once(content: str, old: str, new: str, label: str) -> str:
    count = content.count(old)
    if count != 1:
        raise RuntimeError(
            f"Expected exactly one baseline match for {label}; found {count}. "
            "No files have been changed. Check out the repository's current main branch."
        )
    return content.replace(old, new, 1)


def apply_patch(root: Path, dry_run: bool = False) -> list[Path]:
    paths = {
        "config": root / "app/core/config.py",
        "tuya": root / "app/smart_home/tuya_lan.py",
        "tools": root / "app/smart_home/tools.py",
        "routes": root / "app/api/routes/smart_home.py",
        "env": root / ".env.example",
    }
    for label, path in paths.items():
        if not path.is_file():
            raise RuntimeError(f"Missing required file: {path.relative_to(root)}")

    contents = {label: path.read_text(encoding="utf-8") for label, path in paths.items()}
    if PATCH_MARKER in contents["tuya"]:
        print("Patch is already applied; no changes made.")
        return []

    # Build all replacements in memory first; this is the preflight phase.
    contents["config"] = replace_once(
        contents["config"], CONFIG_OLD, CONFIG_NEW, "Settings MAC field"
    )
    contents["env"] = replace_once(
        contents["env"], ENV_OLD, ENV_NEW, "environment MAC setting"
    )
    contents["tuya"] = replace_once(
        contents["tuya"], TUYA_IMPORT_OLD, TUYA_IMPORT_NEW, "tuya_lan imports"
    )
    contents["tuya"] = replace_once(
        contents["tuya"], SUPPORTED_VERSIONS_OLD, SUPPORTED_VERSIONS_NEW,
        "supported Tuya LAN protocol versions",
    )
    contents["tuya"] = replace_once(
        contents["tuya"], LOAD_CREDENTIALS_OLD, LOAD_CREDENTIALS_NEW,
        "load_credentials function",
    )
    contents["tuya"] = replace_once(
        contents["tuya"], AUTHENTICATED_STATUS_OLD, AUTHENTICATED_STATUS_NEW,
        "cached Tuya protocol negotiation",
    )
    contents["tuya"] = replace_once(
        contents["tuya"], DISCOVERY_OLD,
        NEIGHBOR_HELPERS + DISCOVERY_NEW,
        "discover_device function",
    )
    # Mark the resulting file so re-running the patcher is safe.
    contents["tuya"] = contents["tuya"].replace(
        '"""Tuya LAN discovery and authenticated control.',
        f'"""{PATCH_MARKER}: Tuya LAN discovery and authenticated control.',
        1,
    )

    # There are exactly two direct credential loads in the chat tools.
    count = contents["tools"].count(TOOLS_CREDENTIAL_OLD)
    if count != 2:
        raise RuntimeError(
            "Expected exactly two credential loads in app/smart_home/tools.py; "
            f"found {count}. No files have been changed."
        )
    contents["tools"] = contents["tools"].replace(
        TOOLS_CREDENTIAL_OLD, TOOLS_CREDENTIAL_NEW
    )
    contents["tools"] = replace_once(
        contents["tools"], TOOLS_DISCOVERY_ENSURE_OLD, TOOLS_DISCOVERY_ENSURE_NEW,
        "tool initial discovery cached version",
    )
    contents["tools"] = replace_once(
        contents["tools"], TOOLS_DISCOVERY_READ_OLD, TOOLS_DISCOVERY_READ_NEW,
        "tool status cached version",
    )
    contents["tools"] = replace_once(
        contents["tools"], TOOLS_DISCOVERY_CONTROL_OLD, TOOLS_DISCOVERY_CONTROL_NEW,
        "tool command cached version",
    )

    # The /discover route loads credentials before it has a prior registry row.
    contents["routes"] = replace_once(
        contents["routes"], ROUTE_DISCOVER_OLD, ROUTE_DISCOVER_NEW,
        "smart-home discover route credential load",
    )
    contents["routes"] = replace_once(
        contents["routes"], ROUTE_DISCOVER_PREVIOUS_OLD, ROUTE_DISCOVER_PREVIOUS_NEW,
        "smart-home discover route cached protocol version",
    )
    contents["routes"] = replace_once(
        contents["routes"], ROUTE_DISCOVER_CALL_OLD, ROUTE_DISCOVER_CALL_NEW,
        "smart-home discover route cached protocol version",
    )
    contents["routes"] = replace_once(
        contents["routes"], ROUTE_STATUS_OLD, ROUTE_STATUS_NEW,
        "smart-home status route rediscovery",
    )
    contents["routes"] = replace_once(
        contents["routes"], ROUTE_COMMAND_OLD, ROUTE_COMMAND_NEW,
        "smart-home command route rediscovery",
    )
    contents["routes"] = replace_once(
        contents["routes"], ROUTE_COMMAND_CACHE_OLD, ROUTE_COMMAND_CACHE_NEW,
        "smart-home command route cached-IP refresh",
    )

    test_path = root / "tests/test_smart_home_tuya_lan.py"
    if test_path.exists():
        raise RuntimeError(
            f"Refusing to overwrite existing test file: {test_path.relative_to(root)}"
        )

    # Parse the modified Python modules before writing to disk.
    modified_python = {
        "app/core/config.py": contents["config"],
        "app/smart_home/tuya_lan.py": contents["tuya"],
        "app/smart_home/tools.py": contents["tools"],
        "app/api/routes/smart_home.py": contents["routes"],
        "tests/test_smart_home_tuya_lan.py": TEST_FILE,
    }
    for filename, source in modified_python.items():
        try:
            ast.parse(source, filename=filename)
        except SyntaxError as exc:
            raise RuntimeError(
                f"Generated invalid Python in {filename}: {exc}. No files have been changed."
            ) from exc

    if dry_run:
        print("Preflight successful. The following files would be changed:")
        for label, path in paths.items():
            if contents[label] != path.read_text(encoding="utf-8"):
                print(f"  {path.relative_to(root)}")
        print(f"  {test_path.relative_to(root)} (new)")
        return []

    changed: list[Path] = []
    originals = {path: path.read_bytes() for path in paths.values()}
    try:
        for label, path in paths.items():
            path.write_text(contents[label], encoding="utf-8")
            changed.append(path)
        test_path.write_text(TEST_FILE, encoding="utf-8")
        changed.append(test_path)
    except Exception:
        # Roll back all files if a write fails part-way through.
        for path, data in originals.items():
            path.write_bytes(data)
        if test_path.exists():
            test_path.unlink()
        raise

    return changed


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path.cwd(),
        help="Path to the local local-ai-server checkout (default: current directory)",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate patch applicability without writing files",
    )
    args = parser.parse_args()
    root = args.repo.resolve()

    try:
        changed = apply_patch(root, dry_run=args.check)
    except Exception as exc:
        print(f"PATCH ABORTED: {exc}", file=sys.stderr)
        return 1

    if args.check:
        return 0
    if changed:
        print("\nPatch applied successfully:")
        for path in changed:
            print(f"  {path.relative_to(root)}")
        print("\nNext: set SMART_HOME_DEVICE_MAC in .env, then restart Home AI.")
        print("Run: python -m pytest tests/test_smart_home_tuya_lan.py -q")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
