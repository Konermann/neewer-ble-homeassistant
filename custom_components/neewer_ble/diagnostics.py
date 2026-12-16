"""Shareable Home Assistant diagnostics without names, addresses or raw frames."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import DOMAIN


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict:
    """Export the same allowlisted values as the diagnostic dump button."""
    return hass.data[DOMAIN][entry.entry_id].diagnostic_dump()
