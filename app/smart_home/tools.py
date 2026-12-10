"""LangChain tools for locally controlled smart-home devices."""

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


_COLOR_HUES = {
    "red": 0,
    "orange": 30,
    "yellow": 60,
    "green": 120,
    "cyan": 180,
    "blue": 240,
    "purple": 270,
    "magenta": 300,
}


class DeviceIdInput(BaseModel):
    device_id: str = Field(
        description="The exact device_id returned by list_smart_home_devices.",
        min_length=1,
        max_length=64,
    )


class ControlDeviceInput(DeviceIdInput):
    command: str = Field(
        description="Supported commands: power, brightness, or color."
    )
    value: bool | int | str = Field(
        description=(
            "Power: true/false. Brightness: integer 10-1000. "
            "Color: a named color such as red, green, blue, or purple."
        )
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


def _encode_color(name: str) -> tuple[int, str]:
    """Encode a named hue as Tuya colour_data_v2 HHHHSSSSVVVV."""
    hue = _COLOR_HUES.get(name.strip().casefold())
    if hue is None:
        raise SmartHomeError(
            "Unsupported color. Choose red, orange, yellow, green, cyan, "
            "blue, purple, or magenta."
        )
    # Tuya colour_data_v2 uses 0-360 hue and 0-1000 saturation/value.
    encoded = f"{hue:04x}{1000:04x}{1000:04x}"
    return hue, encoded


def build_smart_home_tools(session, settings):
    """Build request-scoped tools; discover and register the configured bulb."""

    async def _ensure_registered_device():
        credentials = load_credentials(
            settings.smart_home_credentials_file,
            mac_address=getattr(settings, "smart_home_device_mac", None),
        )
        device = await session.get(SmartHomeDevice, credentials["device_id"])
        ip, version, status, _ = await discover_device(
            settings,
            last_ip=device.last_ip if device else None,
            last_version=device.protocol_version if device else None,
        )
        now = datetime.now(timezone.utc)
        if device is None:
            device = SmartHomeDevice(
                device_id=credentials["device_id"],
                name=credentials["name"],
                manufacturer="Wipro",
                device_type="light",
                protocol="tuya_lan",
            )
            session.add(device)
        device.name = credentials["name"]
        device.last_ip = ip
        device.protocol_version = version
        device.is_online = True
        device.last_seen_at = now
        await session.commit()
        return device, credentials, status

    async def list_smart_home_devices() -> str:
        try:
            # The credentials file is the allow-listed device identity. On first
            # use this discovers it; later calls authenticate its cached IP first.
            await _ensure_registered_device()
            result = await session.scalars(
                select(SmartHomeDevice).order_by(SmartHomeDevice.created_at)
            )
            devices = result.all()
            return "\n".join(
                (
                    f"device_id={item.device_id}; name={item.name}; "
                    f"type={item.device_type}; online={item.is_online}; "
                    f"cached_ip={item.last_ip or 'not set'}"
                )
                for item in devices
            ) or "No smart-home devices are registered."
        except SmartHomeError as exc:
            await session.rollback()
            return f"Could not discover/register the configured smart-home device: {exc}"

    async def _registered_device(device_id: str):
        credentials = load_credentials(
            settings.smart_home_credentials_file,
            mac_address=getattr(settings, "smart_home_device_mac", None),
        )
        if credentials["device_id"] != device_id:
            raise SmartHomeError(
                "The requested device does not match the configured local credentials."
            )
        device = await session.get(SmartHomeDevice, device_id)
        if device is None:
            device, credentials, _ = await _ensure_registered_device()
        return device, credentials

    async def _read_registered(device, credentials):
        ip, version, status, _ = await discover_device(
            settings,
            last_ip=device.last_ip,
            last_version=device.protocol_version,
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
            return (
                f"{device.name} status: power={dps.get('20')}; "
                f"brightness={dps.get('22')}; mode={dps.get('21')}; "
                f"color_data={dps.get('24')}; online=true; datapoints={dps}"
            )
        except SmartHomeError as exc:
            await session.rollback()
            return f"Could not read smart-home status: {exc}"

    async def control_smart_home_device(
        device_id: str, command: str, value: bool | int | str
    ) -> str:
        mapping = {"power": "20", "brightness": "22"}

        if command not in {*mapping, "color"}:
            return "Unsupported command. Use power, brightness, or color."

        if command == "power":
            if isinstance(value, str):
                normalized = value.strip().casefold()
                if normalized in {"true", "1", "on"}:
                    value = True
                elif normalized in {"false", "0", "off"}:
                    value = False
                else:
                    return "Invalid value: power must be true or false."
            elif not isinstance(value, bool):
                return "Invalid value: power must be true or false."

        if command == "brightness":
            if isinstance(value, bool) or not isinstance(value, int):
                return "Invalid value: brightness must be an integer."
            if not 10 <= value <= 1000:
                return "Invalid value: brightness must be between 10 and 1000."

        if command == "color" and not isinstance(value, str):
            return "Invalid value: color must be a named color string."

        try:
            device, credentials = await _registered_device(device_id)
            ip, version, before, _ = await discover_device(
                settings,
                last_ip=device.last_ip,
                last_version=device.protocol_version,
            )

            if command == "color":
                _, color_data = _encode_color(value)
                # DP21 selects colour mode; DP24 is HSV colour_data_v2.
                await set_datapoint(ip, version, credentials, "21", "colour")
                await set_datapoint(ip, version, credentials, "24", color_data)
                verified = await read_status(ip, version, credentials)
                mode = _status_value(verified, "21")
                actual_color = _status_value(verified, "24")
                if (
                    str(mode).casefold() != "colour"
                    or str(actual_color).casefold() != color_data
                ):
                    raise SmartHomeError(
                        "The bulb did not confirm the requested colour mode/data "
                        f"(mode={mode!r}, color_data={actual_color!r})."
                    )
                actual = value.strip().casefold()
            else:
                datapoint = mapping[command]
                await set_datapoint(ip, version, credentials, datapoint, value)
                verified = await read_status(ip, version, credentials)
                actual = _status_value(verified, datapoint)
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
                "Discover and list the locally configured Wipro Tuya LAN light. "
                "Automatically register it in Home AI if it is not registered."
            ),
            coroutine=list_smart_home_devices,
        ),
        StructuredTool.from_function(
            name="get_smart_home_status",
            description=(
                "Read current power, brightness, mode, and colour status of the "
                "configured Wipro Tuya LAN light. Use its exact device_id."
            ),
            coroutine=get_smart_home_status,
            args_schema=DeviceIdInput,
        ),
        StructuredTool.from_function(
            name="control_smart_home_device",
            description=(
                "Control the configured Wipro Tuya LAN light. Supports power "
                "(boolean), brightness (integer 10-1000), and named colour "
                "(red, orange, yellow, green, cyan, blue, purple, magenta). "
                "The tool reads status after writing and reports success only "
                "when the requested state is confirmed."
            ),
            coroutine=control_smart_home_device,
            args_schema=ControlDeviceInput,
        ),
    ]
