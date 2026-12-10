from datetime import datetime, timezone
import re
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.pwa_auth import require_pwa_session, verify_same_origin
from app.db.models.smart_home_device import SmartHomeDevice
from app.db.session import get_db_session
from app.smart_home.tuya_lan import (
    SmartHomeError,
    SmartHomeTimeoutError,
    discover_device,
    load_credentials,
    read_status,
    set_datapoint,
)

router = APIRouter(
    prefix="/pwa/smart-home",
    tags=["Smart Home"],
    dependencies=[Depends(require_pwa_session)],
)


class DeviceCommand(BaseModel):
    # Only datapoints with known, validated semantics are exposed initially.
    command: str
    value: Any


def _device_payload(device: SmartHomeDevice) -> dict[str, Any]:
    return {
        "device_id": device.device_id,
        "name": device.name,
        "manufacturer": device.manufacturer,
        "device_type": device.device_type,
        "protocol": device.protocol,
        "ip_address": device.last_ip,
        "protocol_version": device.protocol_version,
        "is_online": device.is_online,
        "last_seen_at": (
            device.last_seen_at.isoformat() if device.last_seen_at else None
        ),
    }


async def _get_or_create_registry_entry(
    session: AsyncSession,
    device_id: str,
    name: str,
    ip: str,
    version: str,
) -> SmartHomeDevice:
    device = await session.get(SmartHomeDevice, device_id)
    if device is None:
        device = SmartHomeDevice(
            device_id=device_id,
            name=name,
            manufacturer="Wipro",
            device_type="light",
            protocol="tuya_lan",
        )
        session.add(device)
    device.last_ip = ip
    device.protocol_version = version
    device.is_online = True
    device.last_seen_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(device)
    return device


@router.get("/devices")
async def list_devices(session: AsyncSession = Depends(get_db_session)):
    result = await session.scalars(
        select(SmartHomeDevice).order_by(SmartHomeDevice.created_at)
    )
    return {"devices": [_device_payload(item) for item in result.all()]}


@router.post("/discover")
async def discover(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    settings = get_settings()
    if not settings.smart_home_enabled:
        raise HTTPException(status_code=503, detail="Smart Home is disabled.")
    try:
        credentials = load_credentials(
            settings.smart_home_credentials_file,
            mac_address=settings.smart_home_device_mac,
        )
        previous = await session.get(SmartHomeDevice, credentials["device_id"])
        previous_ip = previous.last_ip if previous else None
        previous_version = previous.protocol_version if previous else None
        # Release the pooled connection before LAN discovery/authentication.
        await session.close()
        ip, version, status, credentials = await discover_device(
            settings, last_ip=previous_ip, last_version=previous_version
        )
        device = await _get_or_create_registry_entry(
            session, credentials["device_id"], credentials["name"],
            ip, version,
        )
    except SmartHomeTimeoutError as exc:
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except SmartHomeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {"device": _device_payload(device), "status": status}


@router.get("/devices/{device_id}/status")
async def device_status(
    device_id: str,
    session: AsyncSession = Depends(get_db_session),
):
    settings = get_settings()
    device = await session.get(SmartHomeDevice, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not registered.")

    # Copy primitive values before closing the session; ORM instances may be
    # detached after close. Routine status checks never initiate subnet scans.
    ip = device.last_ip or ""
    version = device.protocol_version or "3.3"
    await session.close()

    try:
        # Resolve again on every status request; last_ip is only a cache and may
        # have expired after the router assigned a new DHCP lease.
        ip, version, status, credentials = await discover_device(
            settings, last_ip=ip, last_version=version
        )
        if credentials["device_id"] != device_id:
            raise SmartHomeError(
                "The requested registry device does not match the configured bulb."
            )
    except SmartHomeTimeoutError as exc:
        device = await session.get(SmartHomeDevice, device_id)
        if device is not None:
            device.is_online = False
            await session.commit()
        raise HTTPException(status_code=504, detail=str(exc)) from exc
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
    device.is_online = True
    device.last_seen_at = datetime.now(timezone.utc)
    await session.commit()
    return {"device": _device_payload(device), "status": status}


@router.post("/devices/{device_id}/commands")
async def command_device(
    device_id: str,
    payload: DeviceCommand,
    request: Request,
    session: AsyncSession = Depends(get_db_session),
):
    verify_same_origin(request)
    settings = get_settings()
    device = await session.get(SmartHomeDevice, device_id)
    if device is None:
        raise HTTPException(status_code=404, detail="Device not registered.")

    # Validate before releasing the DB connection or contacting the bulb.
    mapping = {"power": "20", "brightness": "22"}
    if payload.command not in {*mapping, "color"}:
        raise HTTPException(status_code=422, detail="Unsupported command.")
    if payload.command == "power" and not isinstance(payload.value, bool):
        raise HTTPException(status_code=422, detail="Power requires a boolean.")
    if payload.command == "brightness":
        if isinstance(payload.value, bool) or not isinstance(payload.value, int):
            raise HTTPException(status_code=422, detail="Brightness requires an integer.")
        if not 10 <= payload.value <= 1000:
            raise HTTPException(status_code=422, detail="Brightness must be 10–1000.")
    if payload.command == "color":
        if not isinstance(payload.value, str) or not re.fullmatch(r"[0-9a-fA-F]{12}", payload.value):
            raise HTTPException(
                status_code=422,
                detail="Colour requires a 12-character Tuya HSV hex value.",
            )

    ip = device.last_ip or ""
    version = device.protocol_version or "3.3"
    await session.close()

    try:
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
            # Tuya colour mode must be selected before colour_data_v2.
            await set_datapoint(ip, version, credentials, "21", 1)
            response = await set_datapoint(
                ip, version, credentials, "24", payload.value.upper()
            )
        else:
            response = await set_datapoint(
                ip, version, credentials, mapping[payload.command], payload.value,
            )

        # A successful write remains successful if its optional readback fails.
        try:
            status = await read_status(ip, version, credentials)
            readback_error = None
        except SmartHomeError as exc:
            status = None
            readback_error = str(exc)
    except SmartHomeTimeoutError as exc:
        device = await session.get(SmartHomeDevice, device_id)
        if device is not None:
            device.is_online = False
            await session.commit()
        raise HTTPException(status_code=504, detail=str(exc)) from exc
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
    device.is_online = True
    device.last_seen_at = datetime.now(timezone.utc)
    await session.commit()
    return {
        "status": "command_sent",
        "response": response,
        "device_status": status,
        "readback_error": readback_error,
    }
