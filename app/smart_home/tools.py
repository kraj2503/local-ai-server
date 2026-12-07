"""LangChain tools for the registered, locally controlled smart-home devices."""

from datetime import datetime, timezone
from typing import Any

from langchain_core.tools import StructuredTool
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.db.models.smart_home_device import SmartHomeDevice
from app.smart_home.tuya_lan import (
    SmartHomeError,
    discover_device,
    load_credentials,
    read_status,
    set_datapoint,
)


class DeviceIdInput(BaseModel):
    device_id: str = Field(
        description="The exact device_id returned by list_smart_home_devices.",
        min_length=1,
        max_length=64,
    )


class ControlDeviceInput(DeviceIdInput):
    command: str = Field(
        description="Supported commands: power or brightness."
    )
    value: bool | int = Field(
        description="Power requires true/false. Brightness requires an integer from 10 to 1000."
    )


def _status_value(status: dict[str, Any], datapoint: str) -> Any:
    dps = status.get("dps")
    if not isinstance(dps, dict) or datapoint not in dps:
        raise SmartHomeError(
            f"The device status did not include datapoint {datapoint}."
        )
    return dps[datapoint]


def _matches(actual: Any, expected: Any) -> bool:
    if isinstance(expected, bool):
        if isinstance(actual, str):
            return actual.casefold() in (
                {"true", "1", "on"} if expected else {"false", "0", "off"}
            )
        return actual is expected
    if isinstance(expected, int) and not isinstance(expected, bool):
        try:
            return int(actual) == expected
        except (TypeError, ValueError):
            return False
    return actual == expected


def build_smart_home_tools(session, settings):
    """Build tools bound to the request's DB session; never scan when listing."""

    async def list_smart_home_devices() -> str:
        result = await session.scalars(
            select(SmartHomeDevice).order_by(SmartHomeDevice.created_at)
        )
        devices = result.all()
        if not devices:
            return (
                "No smart-home devices are registered. Ask the user to run "
                "Smart Home device discovery in the Home AI interface first."
            )
        return "\n".join(
            (
                f"device_id={item.device_id}; name={item.name}; "
                f"type={item.device_type}; online={item.is_online}; "
                f"cached_ip={item.last_ip or 'not set'}"
            )
            for item in devices
        )

    async def _registered_device(device_id: str):
        device = await session.get(SmartHomeDevice, device_id)
        if device is None:
            raise SmartHomeError(
                "That device is not registered. List registered devices first; "
                "do not scan the LAN from a chat tool."
            )
        credentials = load_credentials(settings.smart_home_credentials_file)
        if credentials["device_id"] != device.device_id:
            raise SmartHomeError(
                "The configured local credentials do not belong to that device."
            )
        return device, credentials

    async def _read_registered(device, credentials):
        try:
            if not device.last_ip:
                raise SmartHomeError("No cached device address is available.")
            status = await read_status(
                device.last_ip, device.protocol_version or "3.3", credentials
            )
            ip = device.last_ip
            version = device.protocol_version or "3.3"
        except SmartHomeError:
            ip, version, status, _ = await discover_device(
                settings, last_ip=device.last_ip
            )
        device.last_ip = ip
        device.protocol_version = version
        device.is_online = True
        device.last_seen_at = datetime.now(timezone.utc)
        await session.commit()
        return status

    async def get_smart_home_status(device_id: str) -> str:
        try:
            device, credentials = await _registered_device(device_id)
            status = await _read_registered(device, credentials)
            dps = status.get("dps", {})
            power = dps.get("20")
            brightness = dps.get("22")
            return (
                f"{device.name} status: power={power}; brightness={brightness}; "
                f"online=true; datapoints={dps}"
            )
        except SmartHomeError as exc:
            await session.rollback()
            return f"Could not read smart-home status: {exc}"

    async def control_smart_home_device(
        device_id: str, command: str, value: bool | int
    ) -> str:
        mapping = {"power": "20", "brightness": "22"}
        if command not in mapping:
            return "Unsupported command. Use power or brightness."
        if command == "power" and not isinstance(value, bool):
            return "Invalid value: power must be true or false."
        if command == "brightness":
            if isinstance(value, bool) or not isinstance(value, int):
                return "Invalid value: brightness must be an integer."
            if not 10 <= value <= 1000:
                return "Invalid value: brightness must be between 10 and 1000."

        try:
            device, credentials = await _registered_device(device_id)
            # Validate the cached endpoint before issuing the write. If stale,
            # rediscovery updates the persisted endpoint exactly once.
            try:
                if not device.last_ip:
                    raise SmartHomeError("No cached device address is available.")
                await read_status(
                    device.last_ip, device.protocol_version or "3.3", credentials
                )
                ip = device.last_ip
                version = device.protocol_version or "3.3"
            except SmartHomeError:
                ip, version, _, _ = await discover_device(
                    settings, last_ip=device.last_ip
                )

            await set_datapoint(
                ip, version, credentials, mapping[command], value
            )
            # A Tuya write acknowledgement is not proof that the bulb changed.
            verified = await read_status(ip, version, credentials)
            actual = _status_value(verified, mapping[command])
            if not _matches(actual, value):
                raise SmartHomeError(
                    f"The device did not confirm {command}={value}; "
                    f"reported value was {actual!r}."
                )

            device.last_ip = ip
            device.protocol_version = version
            device.is_online = True
            device.last_seen_at = datetime.now(timezone.utc)
            await session.commit()
            return (
                f"Verified: {device.name} {command} is now {actual}. "
                "The device status confirmed the requested value."
            )
        except SmartHomeError as exc:
            await session.rollback()
            return f"Smart-home command was not verified: {exc}"

    return [
        StructuredTool.from_function(
            name="list_smart_home_devices",
            description=(
                "List devices already registered in Home AI. This tool does not "
                "scan the network. Use it to obtain the exact device_id."
            ),
            coroutine=list_smart_home_devices,
        ),
        StructuredTool.from_function(
            name="get_smart_home_status",
            description=(
                "Read the current status of a registered smart-home device. "
                "Use the exact device_id from list_smart_home_devices."
            ),
            coroutine=get_smart_home_status,
            args_schema=DeviceIdInput,
        ),
        StructuredTool.from_function(
            name="control_smart_home_device",
            description=(
                "Control a registered Wipro Tuya LAN light. Supports power "
                "(boolean) and brightness (integer 10-1000). Always use the "
                "exact device_id from list_smart_home_devices. The tool reads "
                "status after writing and reports success only when verified."
            ),
            coroutine=control_smart_home_device,
            args_schema=ControlDeviceInput,
        ),
    ]
