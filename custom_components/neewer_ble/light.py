"""Light platform for Neewer BLE Lights."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.light import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_EFFECT,
    ATTR_HS_COLOR,
    ATTR_TRANSITION,
    ColorMode,
    LightEntity,
    LightEntityFeature,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.restore_state import RestoredExtraData, RestoreEntity

from .const import CONF_RESTORE
from .device import NeewerLightDevice
from .entity import NeewerEntityMixin

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Neewer BLE light from a config entry."""
    _LOGGER.debug("Setting up light entity for entry: %s", entry.entry_id)

    device: NeewerLightDevice = entry.runtime_data

    _LOGGER.debug(
        "Creating light entity - Name: %s, Model: %s, RGB: %s, Infinity: %s",
        device.name,
        device.model_name,
        device.supports_rgb,
        device.uses_infinity_protocol,
    )

    async_add_entities([NeewerBLELight(device, entry)])


class NeewerBLELight(NeewerEntityMixin, LightEntity, RestoreEntity):
    """Representation of a Neewer BLE Light."""

    _attr_has_entity_name = True
    _attr_name = None  # Use device name
    _attr_should_poll = False

    def __init__(self, device: NeewerLightDevice, entry: ConfigEntry) -> None:
        """Initialize the light."""
        self._entry = entry
        self._setup_neewer_entity(device, entry)

        self._attr_supported_color_modes = {ColorMode.COLOR_TEMP}
        if device.supports_rgb:
            self._attr_supported_color_modes.add(ColorMode.HS)

        # Color temperature range
        min_kelvin, max_kelvin = device.color_temp_range
        self._attr_min_color_temp_kelvin = min_kelvin
        self._attr_max_color_temp_kelvin = max_kelvin

        self._attr_supported_features = LightEntityFeature.TRANSITION
        if device.effect_list:
            self._attr_supported_features |= LightEntityFeature.EFFECT
            self._attr_effect_list = device.effect_list

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self._entry.options.get(CONF_RESTORE, False):
            stored = await self.async_get_last_extra_data()
            if stored is not None:
                self._device.restore_settings(stored.as_dict())
                self._device.notify_update_callbacks()

    @property
    def extra_restore_state_data(self) -> RestoredExtraData:
        return RestoredExtraData(self._device.saved_settings())

    @property
    def available(self) -> bool:
        """Keep idle, reachable lamps available to automations."""
        return self._device.available

    @property
    def is_on(self) -> bool | None:
        """Return true if light is on."""
        return self._device.is_on

    @property
    def brightness(self) -> int | None:
        """Return the brightness of this light between 0..255."""
        # Convert 0-100 to 0-255
        return round(self._device.brightness * 255 / 100)

    @property
    def color_mode(self) -> ColorMode:
        """Return the current color mode."""
        if self._device.effect is not None:
            return ColorMode.BRIGHTNESS

        if self._device.color_mode == "hs" and self._device.supports_rgb:
            return ColorMode.HS

        return ColorMode.COLOR_TEMP

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        """Return supported color modes."""
        return self._attr_supported_color_modes

    @property
    def supported_features(self) -> LightEntityFeature:
        """Return supported light features."""
        return self._attr_supported_features

    @property
    def color_temp_kelvin(self) -> int | None:
        """Return the color temperature in Kelvin."""
        return self._device.color_temp_kelvin

    @property
    def hs_color(self) -> tuple[float, float] | None:
        """Return the hue and saturation color value."""
        if self._device.supports_rgb:
            return (self._device.hue, self._device.saturation)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, int]:
        """Return Neewer-specific light tuning values."""
        attributes = {}
        if self._device.supports_green_magenta:
            attributes["cct_green_magenta"] = self._device.green_magenta
        if self._device.supports_effect_tuning:
            attributes["fx_speed"] = self._device.effect_speed
            attributes["fx_strength"] = self._device.effect_strength

        return attributes

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on the light."""
        brightness = kwargs.get(ATTR_BRIGHTNESS)
        percent = None if brightness is None else max(1, round(brightness * 100 / 255))
        duration = kwargs.get(ATTR_TRANSITION, 0)
        if duration and ATTR_EFFECT not in kwargs:
            success = await self._device.transition(
                duration,
                0 if brightness == 0 else percent,
                kwargs.get(ATTR_COLOR_TEMP_KELVIN),
                kwargs.get(ATTR_HS_COLOR),
            )
        elif brightness == 0:
            success = await self._device.turn_off()
        elif (effect := kwargs.get(ATTR_EFFECT)) is not None:
            success = await self._device.set_effect(effect, percent)
        elif (hs := kwargs.get(ATTR_HS_COLOR)) is not None:
            success = await self._device.set_rgb(round(hs[0]), round(hs[1]), percent)
        else:
            success = await self._device.turn_on(
                percent, kwargs.get(ATTR_COLOR_TEMP_KELVIN)
            )
        self._check_result(success)

    def _check_result(self, success: bool) -> None:
        if not success:
            reason = self._device.last_connection_error or "Command could not be sent"
            raise HomeAssistantError(f"{self._device.model_name}: {reason}")

    @property
    def effect(self) -> str | None:
        """Return the active FX effect."""
        return self._device.effect

    @property
    def effect_list(self) -> list[str]:
        """Return supported FX effects."""
        return self._device.effect_list

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off the light."""
        if duration := kwargs.get(ATTR_TRANSITION):
            self._check_result(await self._device.transition(duration, 0))
        else:
            self._check_result(await self._device.turn_off())

    async def async_update(self) -> None:
        """Manually fetch current power state from the light."""
        if not self._device.is_connected:
            return

        _LOGGER.debug("Manually syncing state for %s", self._device.name)
        await self._device.async_update()
