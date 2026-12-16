"""Helpers for Home Assistant option entities."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .const import CONF_ADVERTISED_NAME, DOMAIN
from .models import default_color_temp_for_options, model_from_options


def validation_error(name: str, options: dict[str, Any]) -> str | None:
    """Check all related values together before saving an option change."""
    low, high = model_from_options(name, options).cct_range
    if low >= high or (low + 99) // 100 >= high // 100:
        return "invalid_cct_range"
    if not low <= default_color_temp_for_options(name, options) <= high:
        return "default_color_temp_out_of_range"
    return None


def update_entry_option(
    hass: HomeAssistant,
    entry: ConfigEntry,
    key: str,
    value: Any,
) -> None:
    """Update one config entry option and notify the integration."""
    if entry.options.get(key) == value:
        return

    options = dict(entry.options)
    options[key] = value
    name = entry.data.get(CONF_ADVERTISED_NAME, entry.data.get(CONF_NAME, ""))
    if validation_error(name, options):
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="invalid_settings"
        )
    hass.config_entries.async_update_entry(entry, options=options)
