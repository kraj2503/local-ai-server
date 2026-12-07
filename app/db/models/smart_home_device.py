from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class SmartHomeDevice(Base):
    """Non-secret registry data for locally controlled devices."""

    __tablename__ = "smart_home_devices"

    # Tuya device IDs are stable across DHCP address changes.
    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    manufacturer: Mapped[str] = mapped_column(
        String(80), nullable=False, default="Tuya"
    )
    device_type: Mapped[str] = mapped_column(
        String(40), nullable=False, default="unknown"
    )
    protocol: Mapped[str] = mapped_column(
        String(40), nullable=False, default="tuya_lan"
    )
    last_ip: Mapped[str | None] = mapped_column(String(45), nullable=True)
    protocol_version: Mapped[str | None] = mapped_column(
        String(8), nullable=True
    )
    is_online: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )
