"""The Neewer BLE Lights integration."""

from __future__ import annotations

import logging
from pathlib import Path

from homeassistant.components.bluetooth import (
    BluetoothScanningMode,
    async_ble_device_from_address,
    async_last_service_info,
    async_register_callback,
    async_track_unavailable,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryError, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.typing import ConfigType

from .bridge import BRIDGE, CARD, other_owns
from .const import (
    CONF_ADVERTISED_NAME,
    CONF_DEFAULT_BRIGHTNESS,
    CONF_IDLE_SECONDS,
    CONF_PAUSED,
    CONF_POWER_OFF_WITH_BRIGHTNESS_ZERO,
    CONF_RESTART_FX,
    DEFAULT_BRIGHTNESS,
    DOMAIN,
)
from .device import NeewerLightDevice
from .models import (
    UNKNOWN_MODEL,
    default_color_temp_for_options,
    detect_model,
    model_from_options,
)

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
CONFIG_ENTRY_VERSION = 3

PRIMARY_CONTROL_SUFFIXES = {
    "connection",
    "reconnect",
}

ADVANCED_OPTION_SUFFIXES = {
    "cct_max_kelvin",
    "cct_min_kelvin",
    "cct_only",
    "default_brightness",
    "default_color_temp",
    "light_type",
    "model_override",
    "power_off_with_brightness_zero",
    "supports_rgb",
}

PLATFORMS: list[Platform] = [
    Platform.LIGHT,
    Platform.BUTTON,
    Platform.SWITCH,
    Platform.BINARY_SENSOR,
    Platform.SENSOR,
    Platform.NUMBER,
    Platform.SELECT,
]


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Offer the live slider once per frontend, independently of lamp reloads."""
    if (
        CARD in hass.data
        or "frontend" not in hass.config.components
        or not hasattr(hass.http, "async_register_static_paths")
    ):
        return True

    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    path = Path(__file__).with_name("neewer-live-brightness.js")
    url = f"/{DOMAIN}/{path.name}"
    try:
        hass.data[CARD] = DOMAIN
        await hass.http.async_register_static_paths(
            [StaticPathConfig(url, str(path), False)]
        )
        add_extra_js_url(hass, url)
    except (OSError, RuntimeError, ValueError):
        hass.data.pop(CARD, None)
        _LOGGER.exception("Could not register the optional Neewer brightness card")
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Neewer BLE Lights from a config entry."""
    address = entry.data[CONF_ADDRESS].upper()
    if other_owns(hass, address):
        raise ConfigEntryError(translation_domain=DOMAIN, translation_key="other_owner")

    def resolve():
        return async_ble_device_from_address(hass, address, connectable=True)

    ble_device = resolve()
    if ble_device is None:
        raise ConfigEntryNotReady(
            translation_domain=DOMAIN,
            translation_key="not_ready",
            translation_placeholders={"name": entry.title},
        )

    info = async_last_service_info(hass, address, connectable=True)
    live_name = (info.name if info else None) or ble_device.name
    stored_name = entry.data.get(CONF_ADVERTISED_NAME) or entry.data.get("name", "")
    name = stored_name
    if live_name and (
        detect_model(live_name) != UNKNOWN_MODEL
        or detect_model(stored_name) == UNKNOWN_MODEL
    ):
        name = live_name
    if name != entry.data.get(CONF_ADVERTISED_NAME) or entry.data.get(BRIDGE) != 1:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, CONF_ADVERTISED_NAME: name, BRIDGE: 1}
        )

    device = NeewerLightDevice(
        ble_device,
        model_info=model_from_options(name, entry.options),
        default_brightness=entry.options.get(
            CONF_DEFAULT_BRIGHTNESS, DEFAULT_BRIGHTNESS
        ),
        default_color_temp=default_color_temp_for_options(name, entry.options),
        power_off_with_brightness_zero=entry.options.get(
            CONF_POWER_OFF_WITH_BRIGHTNESS_ZERO, False
        ),
        resolve=resolve,
        paused=entry.options.get(CONF_PAUSED, False),
        restart_fx=entry.options.get(CONF_RESTART_FX, False),
        idle_seconds=entry.options.get(CONF_IDLE_SECONDS, 0),
    )
    if info is not None:
        device.update_ble_device(ble_device, info.rssi)

    entry.runtime_data = device

    @callback
    def on_advertisement(service_info, _change):
        device.update_ble_device(service_info.device, service_info.rssi)
        device.set_presence(True)

    @callback
    def on_unavailable(_info):
        device.set_presence(False)

    entry.async_on_unload(
        async_register_callback(
            hass,
            on_advertisement,
            {"address": address, "connectable": True},
            BluetoothScanningMode.PASSIVE,
        )
    )
    entry.async_on_unload(
        async_track_unavailable(hass, on_unavailable, address, connectable=True)
    )
    # Restore any fallback settings before scheduling the authoritative lamp read.
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await device.close()
        raise

    if not device.paused:
        initial_connect = hass.async_create_task(device.connect())

        @callback
        def cancel_connect() -> None:
            initial_connect.cancel()

        entry.async_on_unload(cancel_connect)
    entry.async_on_unload(entry.add_update_listener(async_update_options))
    return True


async def async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Only changed capabilities require rebuilding the entities."""
    device = entry.runtime_data
    name = entry.data[CONF_ADVERTISED_NAME]
    options = entry.options
    if device.model_info != model_from_options(name, options):
        await hass.config_entries.async_reload(entry.entry_id)
        return
    device.set_defaults(
        options.get(CONF_DEFAULT_BRIGHTNESS, DEFAULT_BRIGHTNESS),
        default_color_temp_for_options(name, options),
        options.get(CONF_POWER_OFF_WITH_BRIGHTNESS_ZERO, False),
    )
    device.restart_fx = options.get(CONF_RESTART_FX, False)
    await device.configure_connection(
        options.get(CONF_PAUSED, False), options.get(CONF_IDLE_SECONDS, 0)
    )


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    _LOGGER.debug("Unloading Neewer BLE device: %s", entry.data.get(CONF_ADDRESS))

    # Unload platforms
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    if unload_ok:
        # Disconnect and clean up
        device: NeewerLightDevice = entry.runtime_data
        await device.close()

    return unload_ok


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate old entry."""
    _LOGGER.debug("Migrating from version %s", entry.version)

    if entry.version < 2:
        _migrate_entity_registry(hass, entry, hide_advanced=True)
    elif entry.version < 3:
        _migrate_entity_registry(hass, entry, hide_advanced=False)

    if entry.version < CONFIG_ENTRY_VERSION:
        hass.config_entries.async_update_entry(entry, version=CONFIG_ENTRY_VERSION)

    return True


def _migrate_entity_registry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    *,
    hide_advanced: bool,
) -> None:
    """Move primary controls and tuck advanced option entities away once."""
    address = entry.data.get(CONF_ADDRESS)
    if not address:
        return

    base_unique_id = address.replace(":", "_").lower()
    entity_registry = er.async_get(hass)

    for registry_entry in er.async_entries_for_config_entry(
        entity_registry,
        entry.entry_id,
    ):
        suffix = _registry_entry_suffix(registry_entry.unique_id, base_unique_id)
        if suffix in PRIMARY_CONTROL_SUFFIXES:
            if registry_entry.entity_category is not None:
                entity_registry.async_update_entity(
                    registry_entry.entity_id,
                    entity_category=None,
                )
            continue

        if suffix in ADVANCED_OPTION_SUFFIXES:
            update_kwargs = {}
            should_hide = hide_advanced and registry_entry.hidden_by is None
            if should_hide:
                update_kwargs["hidden_by"] = er.RegistryEntryHider.INTEGRATION

            if registry_entry.disabled_by is None and (
                should_hide
                or registry_entry.hidden_by == er.RegistryEntryHider.INTEGRATION
            ):
                update_kwargs["disabled_by"] = er.RegistryEntryDisabler.INTEGRATION

            if update_kwargs:
                entity_registry.async_update_entity(
                    registry_entry.entity_id,
                    **update_kwargs,
                )


def _registry_entry_suffix(unique_id: str, base_unique_id: str) -> str | None:
    """Return the entity-specific unique-id suffix for this device."""
    prefix = f"{base_unique_id}_"
    if not unique_id.startswith(prefix):
        return None

    return unique_id[len(prefix) :]
