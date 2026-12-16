"""Config flow for Neewer BLE Lights integration."""

from __future__ import annotations

import logging
import re
from typing import Any

try:
    import probatio as vol
except ImportError:  # Older Home Assistant releases
    import voluptuous as vol

from homeassistant import config_entries
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
    async_discovered_service_info,
    async_last_service_info,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.data_entry_flow import FlowResult
from homeassistant.helpers.translation import async_get_translations

from .bridge import other_owns
from .const import (
    CONF_ADVERTISED_NAME,
    CONF_CCT_MAX_KELVIN,
    CONF_CCT_MIN_KELVIN,
    CONF_CCT_ONLY,
    CONF_DEFAULT_BRIGHTNESS,
    CONF_DEFAULT_COLOR_TEMP,
    CONF_IDLE_SECONDS,
    CONF_LIGHT_TYPE,
    CONF_MODEL_OVERRIDE,
    CONF_PAUSED,
    CONF_POWER_OFF_WITH_BRIGHTNESS_ZERO,
    CONF_RESTART_FX,
    CONF_RESTORE,
    CONF_SUPPORTS_RGB,
    DEFAULT_BRIGHTNESS,
    DOMAIN,
    LIGHT_TYPE_OPTIONS,
    MODEL_AUTO,
)
from .models import (
    base_model_for_options,
    default_color_temp_for_options,
    friendly_name,
    is_neewer_device,
    model_from_options,
    model_options,
)
from .options import validation_error

_LOGGER = logging.getLogger(__name__)


class NeewerBLEConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Neewer BLE Lights."""

    VERSION = 3

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._discovered_devices: dict[str, str] = {}
        self._discovery_info: BluetoothServiceInfoBleak | None = None

    @staticmethod
    def async_get_options_flow(
        config_entry: config_entries.ConfigEntry,
    ) -> config_entries.OptionsFlow:
        """Get the options flow for this handler."""
        return NeewerBLEOptionsFlow(config_entry)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> FlowResult:
        """Handle the bluetooth discovery step."""
        _LOGGER.debug("Bluetooth discovery: %s", discovery_info)

        if other_owns(self.hass, discovery_info.address):
            return self.async_abort(reason="other_owner")
        await self.async_set_unique_id(discovery_info.address.upper())
        self._abort_if_unique_id_configured()

        self._discovery_info = discovery_info

        # Check if this looks like a Neewer device
        advertised_name = discovery_info.name or ""
        if not is_neewer_device(advertised_name):
            return self.async_abort(reason="not_neewer_device")

        self.context["title_placeholders"] = {
            "name": friendly_name(advertised_name),
        }

        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Confirm discovery of a Neewer device."""
        if user_input is not None:
            if other_owns(self.hass, self._discovery_info.address):
                return self.async_abort(reason="other_owner")
            advertised_name = self._discovery_info.name or ""
            name = friendly_name(advertised_name)
            return self.async_create_entry(
                title=name,
                data={
                    CONF_ADDRESS: self._discovery_info.address,
                    CONF_NAME: name,
                    CONF_ADVERTISED_NAME: advertised_name,
                },
            )

        return self.async_show_form(
            step_id="bluetooth_confirm",
            description_placeholders={
                "name": friendly_name(self._discovery_info.name),
                "address": self._discovery_info.address,
            },
        )

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle the initial step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            address = user_input.get(CONF_ADDRESS)

            # Check if user selected manual entry
            if address == "manual":
                return await self.async_step_manual()

            if address == "refresh":
                return await self.async_step_user()
            if address in self._discovered_devices:
                advertised_name = self._discovered_devices[address]
                name = friendly_name(advertised_name)
                if other_owns(self.hass, address):
                    return self.async_abort(reason="other_owner")
                await self.async_set_unique_id(address.upper())
                self._abort_if_unique_id_configured()

                return self.async_create_entry(
                    title=name,
                    data={
                        CONF_ADDRESS: address,
                        CONF_NAME: name,
                        CONF_ADVERTISED_NAME: advertised_name,
                    },
                )
            else:
                errors["base"] = "device_not_found"

        # Scan for devices
        self._discovered_devices = {
            info.address: info.name
            for info in async_discovered_service_info(self.hass, connectable=True)
            if is_neewer_device(info.name) and not other_owns(self.hass, info.address)
        }

        # Build the selection schema - always include manual option
        device_options = {
            address: f"{friendly_name(advertisement)} ({address})"
            for address, advertisement in self._discovered_devices.items()
        }
        labels = await async_get_translations(
            self.hass, self.hass.config.language, "selector", [DOMAIN]
        )
        for key, fallback in (
            ("refresh", "Refresh discovered lights"),
            ("manual", "Enter address manually…"),
        ):
            device_options[key] = labels.get(
                f"component.{DOMAIN}.selector.discovery.options.{key}", fallback
            )

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): vol.In(device_options),
                }
            ),
            errors=errors,
        )

    async def async_step_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        """Handle manual address entry."""
        errors: dict[str, str] = {}

        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper()
            name = user_input.get(CONF_NAME, "Neewer Light")

            if not re.fullmatch(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}", address):
                errors["base"] = "invalid_address"
            else:
                if other_owns(self.hass, address):
                    return self.async_abort(reason="other_owner")
                await self.async_set_unique_id(address.upper())
                self._abort_if_unique_id_configured()

                info = async_last_service_info(self.hass, address, connectable=True)
                return self.async_create_entry(
                    title=name,
                    data={
                        CONF_ADDRESS: address,
                        CONF_NAME: name,
                        CONF_ADVERTISED_NAME: info.name if info else "",
                    },
                )

        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): str,
                    vol.Optional(CONF_NAME, default="Neewer Light"): str,
                }
            ),
            errors=errors,
        )


class NeewerBLEOptionsFlow(config_entries.OptionsFlow):
    """Keep model overrides separate from everyday preferences."""

    def __init__(self, entry: config_entries.ConfigEntry) -> None:
        self._name = entry.data.get(CONF_ADVERTISED_NAME, entry.data.get(CONF_NAME, ""))
        self._options = dict(entry.options)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        errors = {}
        options = self._options
        if user_input is not None:
            values = dict(user_input)
            advanced = values.pop("advanced", False)
            options.update(values)
            if (
                options.get(CONF_DEFAULT_COLOR_TEMP)
                == model_from_options(self._name, options).cct_range[0]
            ):
                options.pop(CONF_DEFAULT_COLOR_TEMP, None)
            if advanced:
                return await self.async_step_advanced()
            if error := validation_error(self._name, options):
                errors["base"] = error
            else:
                return self.async_create_entry(title="", data=options)

        return self.async_show_form(
            step_id="init",
            description_placeholders={
                "migration_url": "https://github.com/Konermann/neewer-ble-homeassistant#migration"
            },
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_DEFAULT_BRIGHTNESS,
                        default=options.get(
                            CONF_DEFAULT_BRIGHTNESS, DEFAULT_BRIGHTNESS
                        ),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
                    vol.Optional(
                        CONF_DEFAULT_COLOR_TEMP,
                        default=default_color_temp_for_options(self._name, options),
                    ): vol.All(vol.Coerce(int), vol.Range(min=1000, max=10000)),
                    vol.Optional(
                        CONF_POWER_OFF_WITH_BRIGHTNESS_ZERO,
                        default=options.get(CONF_POWER_OFF_WITH_BRIGHTNESS_ZERO, False),
                    ): bool,
                    vol.Optional(
                        CONF_RESTORE, default=options.get(CONF_RESTORE, False)
                    ): bool,
                    vol.Optional(
                        CONF_PAUSED, default=options.get(CONF_PAUSED, False)
                    ): bool,
                    vol.Optional(
                        CONF_IDLE_SECONDS, default=options.get(CONF_IDLE_SECONDS, 0)
                    ): vol.All(vol.Coerce(int), vol.Range(min=0, max=3600)),
                    vol.Optional("advanced", default=False): bool,
                }
            ),
            errors=errors,
        )

    async def async_step_advanced(
        self, user_input: dict[str, Any] | None = None
    ) -> FlowResult:
        options = self._options
        errors = {}
        if user_input is not None:
            values = dict(user_input)
            reset = values.pop("reset_overrides", False)
            options = self._normalize_user_options(
                self._name, {**self._options, **values}, self._options
            )
            if reset:
                for key in (
                    CONF_CCT_MIN_KELVIN,
                    CONF_CCT_MAX_KELVIN,
                    CONF_CCT_ONLY,
                    CONF_SUPPORTS_RGB,
                    CONF_LIGHT_TYPE,
                    CONF_DEFAULT_COLOR_TEMP,
                ):
                    options.pop(key, None)
            if error := validation_error(self._name, options):
                errors["base"] = error
            else:
                return self.async_create_entry(title="", data=options)

        model = model_from_options(self._name, options)
        low, high = model.cct_range
        return self.async_show_form(
            step_id="advanced",
            data_schema=vol.Schema(
                {
                    vol.Optional(
                        CONF_MODEL_OVERRIDE,
                        default=options.get(CONF_MODEL_OVERRIDE, MODEL_AUTO),
                    ): vol.In(model_options()),
                    vol.Optional(CONF_CCT_MIN_KELVIN, default=low): vol.All(
                        vol.Coerce(int), vol.Range(min=1000, max=10000)
                    ),
                    vol.Optional(CONF_CCT_MAX_KELVIN, default=high): vol.All(
                        vol.Coerce(int), vol.Range(min=1000, max=10000)
                    ),
                    vol.Optional(CONF_SUPPORTS_RGB, default=model.rgb): bool,
                    vol.Optional(CONF_CCT_ONLY, default=model.cct_only): bool,
                    vol.Optional(CONF_LIGHT_TYPE, default=model.light_type): vol.In(
                        LIGHT_TYPE_OPTIONS
                    ),
                    vol.Optional(
                        CONF_RESTART_FX, default=options.get(CONF_RESTART_FX, False)
                    ): bool,
                    vol.Optional("reset_overrides", default=False): bool,
                }
            ),
            errors=errors,
        )

    @staticmethod
    def _normalize_user_options(
        device_name: str,
        user_input: dict[str, Any],
        stored_options: dict[str, Any],
    ) -> dict[str, Any]:
        """Avoid saving unchanged detected model defaults as explicit overrides."""
        previous_base_model = base_model_for_options(device_name, stored_options)
        previous_min_kelvin, previous_max_kelvin = previous_base_model.cct_range
        previous_defaults = {
            CONF_CCT_MIN_KELVIN: previous_min_kelvin,
            CONF_CCT_MAX_KELVIN: previous_max_kelvin,
            CONF_SUPPORTS_RGB: previous_base_model.rgb,
            CONF_CCT_ONLY: previous_base_model.cct_only,
            CONF_LIGHT_TYPE: previous_base_model.light_type,
        }

        for key, previous_value in previous_defaults.items():
            if key not in stored_options and user_input.get(key) == previous_value:
                user_input.pop(key, None)

        return user_input
