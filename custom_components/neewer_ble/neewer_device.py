"""Legacy API for standalone clients. HA discovery uses its Bluetooth manager."""

import asyncio
import logging

from bleak import BleakScanner
from bleak.backends.device import BLEDevice

from .device import NeewerLightDevice
from .models import is_neewer_device

__all__ = ["NeewerLightDevice", "discover_neewer_lights"]

_LOGGER = logging.getLogger(__name__)


async def discover_neewer_lights(timeout: float = 10.0) -> list[BLEDevice]:
    """Discover Neewer BLE lights."""
    _LOGGER.debug("Scanning for Neewer lights...")
    devices = []

    def detection_callback(device: BLEDevice, advertisement_data) -> None:
        if is_neewer_device(device.name):
            _LOGGER.debug("Found Neewer device: %s (%s)", device.name, device.address)
            devices.append(device)

    scanner = BleakScanner(detection_callback=detection_callback)
    await scanner.start()
    try:
        await asyncio.sleep(timeout)
    finally:
        await scanner.stop()

    _LOGGER.info("Found %d Neewer device(s)", len(devices))
    return devices
