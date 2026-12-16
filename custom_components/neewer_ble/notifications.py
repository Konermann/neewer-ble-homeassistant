"""Notification helpers for Neewer BLE Lights."""

from __future__ import annotations

from homeassistant.components import persistent_notification
from homeassistant.core import HomeAssistant
from homeassistant.helpers.translation import async_get_translations

from .const import DOMAIN
from .device import NeewerLightDevice


def clear_connection_notification(
    hass: HomeAssistant,
    device: NeewerLightDevice,
) -> None:
    """Clear an old connection failure notification."""
    persistent_notification.async_dismiss(
        hass,
        _connection_notification_id(device),
    )


async def create_connection_failure_notification(
    hass: HomeAssistant, device: NeewerLightDevice
) -> None:
    """Explain a failure in the configured language, omitting raw adapter errors."""
    messages = await async_get_translations(
        hass, hass.config.language, "exceptions", [DOMAIN]
    )
    key = "paused" if device.paused else "connection_failed"
    template = messages.get(
        f"component.{DOMAIN}.exceptions.{key}.message", "Check Bluetooth connectivity."
    )
    persistent_notification.async_create(
        hass,
        template.format(
            name=device.model_name,
            rssi=f"{device.rssi} dBm" if device.rssi is not None else "—",
        ),
        title="Neewer BLE",
        notification_id=_connection_notification_id(device),
    )


def _connection_notification_id(device: NeewerLightDevice) -> str:
    """Return a stable notification id for connection failures."""
    return f"neewer_ble_connection_{device.address.replace(':', '_').lower()}"
