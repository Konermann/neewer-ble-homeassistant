"""Shareable Home Assistant diagnostics without names, addresses or raw frames."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict:
    """Export the same allowlisted values as the diagnostic dump button."""
    return entry.runtime_data.diagnostic_dump()
