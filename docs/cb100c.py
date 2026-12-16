"""Run one checkout per process with a simulated, connected CB100C. See benchmark.md."""

import asyncio
import importlib
import inspect
import json
import statistics
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ADDRESS = "AA:BB:CC:DD:EE:FF"
LEVELS = range(10, 100, 10)
REPEATS = 7


class Radio:
    """Capture writes without radio delay. Power queries never get a reply."""

    def __init__(self):
        self.is_connected = True
        self.frames = []
        self.started = asyncio.Event()
        self.ready = asyncio.Event()
        self.ready.set()

    async def write_gatt_char(self, uuid, data, response):
        self.frames.append((time.perf_counter_ns(), bytes(data)))
        self.started.set()
        await self.ready.wait()

    async def start_notify(self, uuid, callback):
        pass

    async def stop_notify(self, uuid):
        pass

    async def disconnect(self):
        self.is_connected = False


def decode(frame):
    """Check and decode a CB100C Infinity brightness frame."""
    assert frame[0] == 0x78 and frame[2] == len(frame) - 4
    assert frame[3:9] == bytes.fromhex(ADDRESS.replace(":", ""))
    assert frame[-1] == sum(frame[:-1]) % 256
    if (frame[1], frame[9]) == (0x90, 0x87):
        return frame[10], f"{frame[11] * 100} K"
    if (frame[1], frame[9]) == (0x8F, 0x86):
        hue = int.from_bytes(frame[10:12], "little")
        return frame[13], f"HS {hue}/{frame[12]}"
    raise ValueError(f"Unexpected control frame {frame.hex()}")


async def delay(device, entity, client, pending):
    """Measure from entry into the light entity to the brightness write."""
    query = None
    if pending:
        if not hasattr(device, "async_get_power_status"):
            return None
        query = asyncio.create_task(device.async_get_power_status())
        await client.started.wait()
        assert len(client.frames) == 1 and not query.done()
        assert client.frames[0][1][1] in (0x8E, 0x85)
        client.frames.clear()
    start = time.perf_counter_ns()
    await entity.async_turn_on(brightness=204)
    assert len(client.frames) == 1
    sent, frame = client.frames[0]
    assert decode(frame) == (80, "3200 K")
    if query is not None:
        answer = await query
        assert answer is None
    return (sent - start) / 1e6


async def dim(entity, client, scenario):
    """Send nine brightness levels, sequentially or behind a blocked first write."""
    calls = [{"brightness": round(level * 255 / 100)} for level in LEVELS]
    if scenario == "kelvin":
        calls[4]["color_temp_kelvin"] = 5600
    if scenario == "serial":
        for args in calls:
            await entity.async_turn_on(**args)
    else:
        client.ready.clear()
        first = asyncio.create_task(entity.async_turn_on(**calls[0]))
        await client.started.wait()
        pending = [
            asyncio.create_task(entity.async_turn_on(**args)) for args in calls[1:]
        ]
        await asyncio.sleep(0)  # Let each waiting request reach the integration.
        client.ready.set()
        await asyncio.gather(first, *pending)
    return [decode(frame) for _, frame in client.frames]


async def measure(scenario):
    from custom_components.neewer_ble import light

    ble = SimpleNamespace(name="NW-20220051&FFFFFFFF", address=ADDRESS, rssi=-61)
    params = inspect.signature(light.NeewerLightDevice).parameters
    options = {"keep_connected": True} if "keep_connected" in params else {}
    device = light.NeewerLightDevice(ble, **options)
    assert device.model_name == "CB100C", device.model_name
    device._hw_mac_address = ADDRESS
    client = Radio()
    transport = getattr(device, "_connection", device)
    transport._client = client
    if hasattr(transport, "_connected"):
        transport._connected = True
    assert device.is_connected
    entity = light.NeewerBLELight(device, SimpleNamespace(data={}, options={}))
    mode = (
        {"hs_color": (120, 80)} if scenario == "color" else {"color_temp_kelvin": 3200}
    )
    module = importlib.import_module(type(transport).__module__)
    with (
        patch.object(
            module,
            "establish_connection",
            side_effect=AssertionError("Unexpected reconnect"),
        ),
        patch.object(light.NeewerBLELight, "async_write_ha_state"),
    ):
        try:
            await entity.async_turn_on(brightness=255, **mode)
            assert decode(client.frames[-1][1]) == (
                100,
                "HS 120/80" if scenario == "color" else "3200 K",
            )
            client.frames.clear()
            client.started.clear()
            if scenario in ("idle", "pending"):
                return await delay(device, entity, client, scenario == "pending")
            return await dim(entity, client, scenario)
        finally:
            await device.disconnect()


def main():
    if len(sys.argv) != 2 or not __debug__:
        raise SystemExit("Run python -I -B docs/cb100c.py PATH_TO_CHECKOUT without -O")
    checkout = Path(sys.argv[1]).resolve()
    sys.path.insert(0, str(checkout))
    manifest = json.loads(
        (checkout / "custom_components/neewer_ble/manifest.json").read_text()
    )
    revision = subprocess.check_output(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
    ).strip()
    result = {
        "source": manifest["documentation"],
        "commit": revision,
        "version": manifest["version"],
    }
    asyncio.run(benchmark(result))
    print(json.dumps(result))


async def benchmark(result):
    for scenario in ("serial", "white", "color", "kelvin", "idle", "pending"):
        samples = [
            await asyncio.wait_for(measure(scenario), timeout=5) for _ in range(REPEATS)
        ]
        if scenario in ("idle", "pending") and samples[0] is not None:
            result[scenario] = {
                "ms": [round(x, 3) for x in samples],
                "median_ms": round(statistics.median(samples), 3),
            }
        else:
            assert all(x == samples[0] for x in samples)
            result[scenario] = samples[0]


if __name__ == "__main__":
    main()
