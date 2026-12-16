"""Button platform for Neewer BLE Lights."""

from __future__ import annotations

import json
import logging

from homeassistant.components import persistent_notification
from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity import EntityCategory
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CONF_PRESET_SLOT, CONF_PRESETS, DOMAIN, PRESET_SLOTS
from .device import NeewerLightDevice
from .entity import NeewerEntityMixin
from .notifications import (
    clear_connection_notification,
    create_connection_failure_notification,
)

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Neewer BLE buttons from a config entry."""
    device: NeewerLightDevice = entry.runtime_data

    async_add_entities(
        [
            NeewerReconnectButton(device, entry),
            *(NeewerControlButton(device, entry, key) for key in CONTROLS),
            NeewerDiagnosticDumpButton(device, entry),
            NeewerBenchmarkButton(device, entry),
        ]
    )


CONTROLS = {
    "refresh_state": ("Refresh state", "mdi:refresh"),
    "identify": ("Identify", "mdi:lightbulb-alert"),
    "save_preset": ("Save preset", "mdi:content-save"),
    "apply_preset": ("Apply preset", "mdi:bookmark-check"),
}


class NeewerControlButton(NeewerEntityMixin, ButtonEntity):
    """Expose lamp actions without separate polling entities."""

    _attr_has_entity_name = True

    def __init__(self, device, entry, key: str) -> None:
        self._entry = entry
        self._key = key
        self._attr_name, self._attr_icon = CONTROLS[key]
        self._setup_neewer_entity(device, entry, key)

    async def async_press(self) -> None:
        entry = self._entry
        device = self._device
        slot = entry.options.get(CONF_PRESET_SLOT, PRESET_SLOTS[0])
        presets = entry.data.get(CONF_PRESETS, {})
        if self._key == "save_preset":
            self.hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    CONF_PRESETS: {**presets, slot: device.saved_settings()},
                },
            )
            return
        if self._key == "apply_preset":
            if slot not in presets:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="empty_preset"
                )
            success = await device.apply_preset(presets[slot])
        elif self._key == "identify":
            if device.is_on is None or device.effect:
                raise HomeAssistantError(
                    translation_domain=DOMAIN, translation_key="identify_state"
                )
            success = await device.identify()
        else:
            success = await device.refresh_state()
        if not success:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="action_failed"
            )


class NeewerReconnectButton(NeewerEntityMixin, ButtonEntity):
    """Button that refreshes the active BLE connection."""

    _attr_has_entity_name = True
    _attr_name = "Reconnect"
    _attr_icon = "mdi:bluetooth-transfer"

    def __init__(self, device: NeewerLightDevice, entry: ConfigEntry) -> None:
        """Initialize the button."""
        self._setup_neewer_entity(device, entry, "reconnect")

    async def async_press(self) -> None:
        """Refresh the light's BLE connection."""
        _LOGGER.info("Reconnecting %s via button entity", self._device.name)

        if self._device.is_connected:
            success = await self._device.reconnect()
            action = "Reconnect"
        else:
            success = await self._device.connect()
            action = "Connect"

        if success:
            clear_connection_notification(self.hass, self._device)
        else:
            create_connection_failure_notification(self.hass, self._device, action)


class NeewerDiagnosticDumpButton(NeewerEntityMixin, ButtonEntity):
    """Button that creates a diagnostic dump for troubleshooting."""

    _attr_has_entity_name = True
    _attr_name = "Diagnostic Dump"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:clipboard-text-search"

    def __init__(self, device: NeewerLightDevice, entry: ConfigEntry) -> None:
        """Initialize the button."""
        self._setup_neewer_entity(device, entry, "diagnostic_dump")

    async def async_press(self) -> None:
        """Create a diagnostic dump notification."""
        dump = self._device.diagnostic_dump()
        dump_text = json.dumps(dump, indent=2, sort_keys=True)

        persistent_notification.async_create(
            self.hass,
            f"```json\n{dump_text}\n```",
            title=f"Neewer BLE diagnostics · {self._device.model_name}",
            notification_id=(
                "neewer_ble_diagnostics_"
                f"{self._device.address.replace(':', '_').lower()}"
            ),
        )


class NeewerBenchmarkButton(NeewerEntityMixin, ButtonEntity):
    """Button that runs a lightweight BLE benchmark."""

    _attr_has_entity_name = True
    _attr_name = "BLE Benchmark"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:speedometer"

    def __init__(self, device: NeewerLightDevice, entry: ConfigEntry) -> None:
        """Initialize the button."""
        self._setup_neewer_entity(device, entry, "ble_benchmark")

    async def async_press(self) -> None:
        """Run a BLE benchmark and show the result."""
        benchmark = await self._device.async_benchmark()
        benchmark_text = json.dumps(benchmark, indent=2, sort_keys=True)

        persistent_notification.async_create(
            self.hass,
            f"```json\n{benchmark_text}\n```",
            title=f"Neewer BLE benchmark · {self._device.model_name}",
            notification_id=(
                f"neewer_ble_benchmark_{self._device.address.replace(':', '_').lower()}"
            ),
        )
