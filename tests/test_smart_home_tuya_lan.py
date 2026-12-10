"""Regression tests for Wipro/Tuya MAC-based DHCP rediscovery."""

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



def test_status_client_disables_tinytuya_retry_sleep(monkeypatch):
    calls = []

    class FakeDevice:
        def __init__(self, **kwargs):
            calls.append(("init", kwargs))

        def set_socketTimeout(self, value):
            calls.append(("timeout", value))

        def set_socketRetryLimit(self, value):
            calls.append(("retry_limit", value))

        def set_socketRetryDelay(self, value):
            calls.append(("retry_delay", value))

        def set_sendRetryLimit(self, value):
            calls.append(("send_retry_limit", value))

        def set_retry(self, value):
            calls.append(("retry", value))

        def status(self):
            return {"dps": {"20": True}}

    monkeypatch.setattr(tuya_lan.tinytuya, "Device", FakeDevice)
    result = tuya_lan._status_at("192.168.1.7", "device-id", "0123456789abcdef", "3.3")

    assert result == {"dps": {"20": True}}
    assert ("timeout", 2) in calls
    assert ("retry_limit", 1) in calls
    assert ("retry_delay", 0) in calls
    assert ("send_retry_limit", 0) in calls
    assert ("retry", False) in calls


def test_known_mac_auth_failure_does_not_scan_entire_subnet(monkeypatch, tmp_path):
    network = ipaddress.ip_network("192.168.1.0/24")
    monkeypatch.setattr(tuya_lan, "load_credentials", _credentials)
    monkeypatch.setattr(tuya_lan, "get_local_networks", lambda: [network])
    monkeypatch.setattr(tuya_lan, "find_ips_by_mac", lambda mac, networks: ["192.168.1.7"])
    monkeypatch.setattr(
        tuya_lan,
        "authenticated_status",
        AsyncMock(return_value=None),
    )
    monkeypatch.setattr(
        tuya_lan,
        "find_tuya_hosts",
        AsyncMock(side_effect=AssertionError("known MAC auth failure must not launch a subnet scan")),
    )

    with pytest.raises(tuya_lan.SmartHomeError, match="currently maps to 192.168.1.7"):
        asyncio.run(
            tuya_lan.discover_device(_settings(tmp_path, "aa:bb:cc:dd:ee:ff"))
        )


def test_discovery_has_a_hard_deadline(monkeypatch, tmp_path):
    async def slow_discovery(*args, **kwargs):
        await asyncio.sleep(1)

    monkeypatch.setattr(tuya_lan, "_discover_device_impl", slow_discovery)
    settings = _settings(tmp_path)
    settings.smart_home_discovery_timeout_seconds = 0.01

    with pytest.raises(tuya_lan.SmartHomeTimeoutError, match="0.01-second deadline"):
        asyncio.run(tuya_lan.discover_device(settings))
