"""Identify the two Extended packages without importing the other integration."""

from homeassistant.const import CONF_ADDRESS

from .const import DOMAIN

LEGACY = "neewer_ble"
EXTENDED = "neewer_ble_extended"
BRIDGE = "neewer_extended_bridge"
MIGRATION = "neewer_migration"
CARD = "neewer_live_brightness_provider"


def matches(hass, domain, address):
    """Include disabled and ignored records when checking for collisions."""
    address = address.upper()
    return [
        entry
        for entry in hass.config_entries.async_entries(domain)
        if address
        in (
            (entry.unique_id or "").upper(),
            (entry.data.get(CONF_ADDRESS) or "").upper(),
        )
    ]


def other_owns(hass, address):
    """A second domain must never open the same Bluetooth session."""
    other = EXTENDED if DOMAIN == LEGACY else LEGACY
    return any(
        entry.source != "ignore"
        and entry.data.get(MIGRATION, {}).get("phase") != "returned"
        for entry in matches(hass, other, address)
    )
