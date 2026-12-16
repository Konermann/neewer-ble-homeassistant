"""High-level Neewer BLE light device API."""

from __future__ import annotations

import asyncio
import logging
import platform
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import Any

from bleak.backends.device import BLEDevice

from .connection import NeewerBLEConnection
from .const import CMD_GET_CHANNEL_STATUS, CMD_GET_POWER_STATUS
from .effects import EFFECT_OFF, effect_id_for_name, effect_name_for_id, model_effects
from .models import ModelInfo, detect_model, normalize_model_info
from .performance import (
    QuerySupport,
    poll_backoff_seconds,
    query_timeout_for_failures,
    signal_quality_label,
)
from .protocol import NeewerProtocol, parse_power_reply

_LOGGER = logging.getLogger(__name__)

CONNECT_STATE_SYNC_TIMEOUT = 0.75


@dataclass
class _State:
    brightness: int
    color_temp: int
    is_on: bool | None = None
    hue: int = 0
    saturation: int = 100
    green_magenta: int = 0
    effect_speed: int = 5
    effect_strength: int = 5
    color_mode: str = "cct"
    effect: str | None = None


@dataclass
class _Request:
    kind: str
    changes: dict[str, Any]
    result: asyncio.Future[bool]


class NeewerLightDevice:
    """Represents a Neewer BLE light device."""

    def __init__(
        self,
        ble_device: BLEDevice,
        model_info: ModelInfo | dict[str, Any] | None = None,
        default_brightness: int = 100,
        default_color_temp: int | None = None,
        power_off_with_brightness_zero: bool = False,
        resolve: Callable[[], BLEDevice | None] | None = None,
        paused: bool = False,
        idle_seconds: int = 0,
        restart_fx: bool = False,
    ) -> None:
        """Initialize the Neewer light device."""
        self._connection = NeewerBLEConnection(
            ble_device,
            ble_device.name or "Unknown Neewer Light",
            resolve,
        )
        self._address = ble_device.address
        self._name = ble_device.name or "Unknown Neewer Light"
        self._model_info = normalize_model_info(model_info) or detect_model(self._name)
        self._protocol = NeewerProtocol(self._model_info, self._get_mac_bytes)
        if default_color_temp is None:
            default_color_temp = self._model_info.cct_range[0]

        self._hw_mac_address: str | None = None
        self._default_brightness = default_brightness
        self._default_color_temp = self._protocol.normalize_kelvin(default_color_temp)
        self._power_off_with_brightness_zero = power_off_with_brightness_zero

        self._state = _State(default_brightness, default_color_temp)
        self._normalize(self._state)
        self._has_settings = False
        self._actions = asyncio.Lock()
        self._revision = 0
        self._stop_fade: asyncio.Event | None = None
        self._coalesced = 0
        self._pending: _Request | None = None
        self.restart_fx = restart_fx
        self._closed = False
        self._heard = True
        self._grace: asyncio.TimerHandle | None = None
        self._paused = paused
        self._idle_seconds = idle_seconds
        self._idle_handle: asyncio.TimerHandle | None = None
        self._idle_task: asyncio.Task | None = None
        self._mac_retry_at = 0.0
        self._last_poll_success = False
        self._poll_failures = 0
        self._poll_backoff_until = 0.0
        self._last_poll_skip_reason: str | None = None
        self._preferred_power: str | None = None
        self._power_attempts: list[dict] = []
        self._read_support = {key: QuerySupport() for key in ("standard", "channel")}
        if self.uses_infinity_protocol:
            self._read_support["infinity"] = QuerySupport()

    @property
    def address(self) -> str:
        """Return the BLE address."""
        return self._address

    @property
    def name(self) -> str:
        """Return the device name."""
        return self._name

    @property
    def model_info(self) -> ModelInfo:
        return self._model_info

    @property
    def model_name(self) -> str:
        """Return the model name."""
        return self._model_info.name

    @property
    def supports_rgb(self) -> bool:
        """Return true if device supports RGB."""
        return self._model_info.rgb

    @property
    def light_type(self) -> int:
        """Return the light type (0=standard, 1=infinity, 2=infinity-hybrid)."""
        return self._model_info.light_type

    @property
    def uses_infinity_protocol(self) -> bool:
        """Return true if device uses the full Infinity protocol."""
        return self._protocol.uses_infinity_protocol

    @property
    def is_cct_only(self) -> bool:
        """Return true if device needs separate brightness/temp commands."""
        return self._model_info.cct_only

    @property
    def supports_green_magenta(self) -> bool:
        """Return true if CCT G/M compensation can be sent to the device."""
        return not self.is_cct_only and self.light_type in (1, 2)

    @property
    def supports_effect_tuning(self) -> bool:
        """Return true if FX speed/strength parameters can be sent."""
        return bool(self.effect_list) and self.model_info.fx_type in (1, 2)

    @property
    def color_temp_range(self) -> tuple[int, int]:
        """Return the color temperature range in Kelvin."""
        return self._model_info.cct_range

    @property
    def is_on(self) -> bool | None:
        """Return true if light is on."""
        return self._state.is_on

    @property
    def brightness(self) -> int:
        """Return brightness (0-100)."""
        return self._state.brightness

    @property
    def hue(self) -> int:
        """Return the cached hue."""
        return self._state.hue

    @property
    def saturation(self) -> int:
        """Return the cached saturation."""
        return self._state.saturation

    @property
    def green_magenta(self) -> int:
        """Return cached CCT green/magenta compensation (-50..50)."""
        return self._state.green_magenta

    @property
    def effect_speed(self) -> int:
        """Return cached FX speed (1..10)."""
        return self._state.effect_speed

    @property
    def effect_strength(self) -> int:
        """Return cached FX strength (0..10)."""
        return self._state.effect_strength

    @property
    def color_mode(self) -> str:
        """Return the cached direct light color mode."""
        return self._state.color_mode

    @property
    def color_temp_kelvin(self) -> int:
        """Return color temperature in Kelvin."""
        return self._state.color_temp

    @property
    def effect(self) -> str | None:
        """Return the active cached FX effect."""
        return self._state.effect

    @property
    def effect_list(self) -> list[str]:
        """Return supported FX effects for this device."""
        return model_effects(
            self.model_info.fx_type, self.supports_rgb, self.is_cct_only
        )

    @property
    def is_connected(self) -> bool:
        """Return true if connected."""
        return self._connection.is_connected

    @property
    def rssi(self) -> int | None:
        """Return the latest known Bluetooth RSSI in dBm."""
        return self._connection.rssi

    @property
    def connection_status(self) -> str:
        """Return a concise BLE connection status."""
        return "Paused" if self._paused else self._connection.connection_status

    @property
    def last_connection_operation(self) -> str | None:
        """Return the last BLE connection operation."""
        return self._connection.last_operation

    @property
    def last_connection_error(self) -> str | None:
        """Return the last BLE connection error."""
        return (
            "Bluetooth control is paused"
            if self._paused
            else self._connection.last_error
        )

    @property
    def last_connection_timing(self) -> dict | None:
        """Return timing details for the last BLE operation."""
        return self._connection.last_timing

    def add_update_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Add a callback for connection or signal updates."""
        return self._connection.add_update_callback(callback)

    def notify_update_callbacks(self) -> None:
        """Notify Home Assistant entities that cached state changed."""
        self._connection.notify_update_callbacks()

    def update_ble_device(self, ble_device: BLEDevice, rssi: int | None = None) -> None:
        """Update the cached BLE device details from Home Assistant."""
        self._connection.update_ble_device(ble_device, rssi)

    @property
    def available(self) -> bool:
        return self.is_connected or self._heard or self._grace is not None

    @property
    def connection_health(self) -> dict:
        return self._connection.health

    def set_presence(self, heard: bool) -> None:
        """Connected peripherals may stop advertising until the slot is released."""
        before = self.available
        self._heard = heard
        if heard:
            self._cancel_grace()
        if self.available != before:
            self.notify_update_callbacks()

    def _cancel_grace(self) -> None:
        if self._grace is not None:
            self._grace.cancel()
            self._grace = None

    def _expire_grace(self) -> None:
        self._grace = None
        self.notify_update_callbacks()

    async def _release_connection(self) -> None:
        if self.is_connected and not self._closed:
            self._cancel_grace()
            self._grace = asyncio.get_running_loop().call_later(30, self._expire_grace)
        await self._connection.disconnect()

    def _interrupt(self) -> int:
        """End the current group of slider updates and preempt optional reads."""
        if self._stop_fade is not None:
            self._stop_fade.set()
        self._pending = None
        self._revision += 1
        self._connection.interrupt_query()
        self._cancel_idle()
        return self._revision

    def _cancel_idle(self) -> None:
        if self._idle_handle is not None:
            self._idle_handle.cancel()
            self._idle_handle = None

    def _schedule_idle(self) -> None:
        self._cancel_idle()
        if self._idle_seconds and self.is_connected and not self._closed:
            self._idle_handle = asyncio.get_running_loop().call_later(
                self._idle_seconds, self._start_idle_disconnect, self._revision
            )

    def _start_idle_disconnect(self, revision: int) -> None:
        self._idle_handle = None
        self._idle_task = asyncio.create_task(self._disconnect_if_idle(revision))

    async def _disconnect_if_idle(self, revision: int) -> None:
        async with self._actions:
            if revision == self._revision and not self._closed:
                await self._release_connection()

    @property
    def paused(self) -> bool:
        return self._paused

    async def configure_connection(self, paused: bool, idle_seconds: int) -> None:
        """Apply connection preferences without reloading HA platforms."""
        resume = self._paused and not paused
        self._paused = paused
        self._idle_seconds = idle_seconds
        if paused:
            await self.disconnect()
        elif resume:
            await self.connect()
        else:
            self._schedule_idle()
        self.notify_update_callbacks()

    async def connect(self, sync_state: bool = True, *, fresh: bool = False) -> bool:
        """Connect and read state only while there is no newer user request."""
        revision = self._interrupt()
        async with self._actions:
            if self._closed or self._paused:
                return False
            was_connected = self.is_connected
            if fresh:
                connected = await self._connection.reconnect()
            else:
                connected = await self._connection.connect()
            if (
                connected
                and sync_state
                and (fresh or not was_connected)
                and revision == self._revision
            ):
                await self.async_sync_state_after_connect()
            self._schedule_idle()
            return self.is_connected

    async def disconnect(self) -> None:
        self._interrupt()
        async with self._actions:
            self._cancel_idle()
            await self._release_connection()

    async def close(self) -> None:
        """Prevent queued work from reopening a device during unload."""
        self._closed = True
        self._cancel_grace()
        await self.disconnect()
        if self._idle_task is not None:
            await self._idle_task

    async def reconnect(self) -> bool:
        return await self.connect(fresh=True)

    async def refresh_state(self) -> bool:
        """Read power and mode on demand without tearing down a healthy session."""
        revision = self._interrupt()
        async with self._actions:
            if self._closed or self._paused or revision != self._revision:
                return False
            try:
                if not await self._connection.connect() or revision != self._revision:
                    return False
                return await self.async_sync_state_after_connect(force=True)
            finally:
                self._schedule_idle()

    async def apply_preset(self, settings: dict[str, Any]) -> bool:
        """Recall one complete, compatible snapshot as a single operation."""
        if set(settings) != self.saved_settings().keys():
            return False
        if settings["color_mode"] == "hs" and not self.supports_rgb:
            return False
        if settings["effect"] and settings["effect"] not in self.effect_list:
            return False
        return await self._submit(
            "preset", **{**settings, "effect": settings["effect"] or EFFECT_OFF}
        )

    async def identify(self) -> bool:
        """Briefly change output, then restore it before accepting queued commands."""
        self._interrupt()
        async with self._actions:
            if self._paused or self._closed or self.is_on is None or self.effect:
                return False
            original = self._state
            level = 15 if not original.is_on or original.brightness >= 40 else 55
            try:
                if not await self._apply(
                    "brightness", {"brightness": level}, time.perf_counter()
                ):
                    return False
                try:
                    await asyncio.sleep(0.65)
                finally:
                    restored = await self._apply(
                        "brightness" if original.is_on else "off",
                        {"brightness": original.brightness},
                        time.perf_counter(),
                    )
                return restored
            finally:
                self._schedule_idle()

    async def transition(
        self,
        duration: float,
        brightness: int | None = None,
        kelvin: int | None = None,
        hs: tuple[float, float] | None = None,
    ) -> bool:
        """Fade at a bounded rate. A new command wakes the fade immediately."""
        revision = self._interrupt()
        async with self._actions:
            if self._closed or self._paused or (hs and not self.supports_rgb):
                return False
            if revision != self._revision:
                return True
            stop = self._stop_fade = asyncio.Event()
            try:
                return await self._fade(stop, duration, brightness, kelvin, hs)
            finally:
                self._stop_fade = None
                self._schedule_idle()

    async def _fade(
        self,
        stop: asyncio.Event,
        duration: float,
        brightness: int | None,
        kelvin: int | None,
        hs: tuple[float, float] | None,
    ) -> bool:
        start = self._state
        off = brightness == 0
        if off and start.is_on is not True:
            # Never light up an unknown or already dark lamp for a fade-out.
            return await self._apply("off", {}, time.perf_counter())
        kind = "hs" if hs else "cct" if kelvin is not None else "brightness"
        initial = start.brightness if start.is_on is True else 1
        target = 1 if off else brightness or start.brightness
        # Avoid restarting a scene on every step on compatibility firmware.
        if start.effect and kind == "brightness" and self.restart_fx:
            return await self._apply(
                "off" if off else kind,
                {} if off else {"brightness": target},
                time.perf_counter(),
            )

        loop = asyncio.get_running_loop()
        began = loop.time()
        previous = None
        while not stop.is_set():
            fraction = (
                min(1.0, (loop.time() - began) / duration) if duration > 0 else 1.0
            )

            def blend(a: float, b: float, t: float = fraction) -> int:
                return round(a + (b - a) * t)

            changes = {"brightness": blend(initial, target)}
            if hs:
                hue, sat = hs
                if start.color_mode == "hs":
                    arc = (hue - start.hue + 180) % 360 - 180
                    hue = blend(start.hue, start.hue + arc) % 360
                    sat = blend(start.saturation, sat)
                changes.update(hue=round(hue), saturation=round(sat))
            elif kelvin is not None:
                changes["color_temp"] = self._protocol.normalize_kelvin(
                    blend(start.color_temp, kelvin)
                )
            if changes != previous:
                if not await self._apply(kind, changes, time.perf_counter()):
                    return False
                previous = changes
            if fraction >= 1:
                if off and not stop.is_set():
                    return await self._apply(
                        "off", {"brightness": start.brightness}, time.perf_counter()
                    )
                return True
            # Schedule by elapsed time, skipping missed steps on a slow proxy.
            remaining = began + duration - loop.time()
            if remaining > 0:
                try:
                    await asyncio.wait_for(
                        stop.wait(), min(remaining, max(0.1, duration / 120))
                    )
                except TimeoutError:
                    pass
        return True

    async def turn_on(
        self,
        brightness: int | None = None,
        color_temp_kelvin: int | None = None,
        hue: int | None = None,
        saturation: int | None = None,
    ) -> bool:
        if brightness == 0:
            return await self.turn_off()
        if hue is not None:
            return await self.set_rgb(
                hue, self.saturation if saturation is None else saturation, brightness
            )
        if color_temp_kelvin is not None:
            return await self._submit(
                "cct", brightness=brightness, color_temp=color_temp_kelvin
            )
        if brightness is not None:
            return await self.set_brightness(brightness)
        return await self._submit("on")

    async def turn_off(self) -> bool:
        return await self._submit("off")

    async def set_brightness(self, brightness: int) -> bool:
        if brightness <= 0:
            return await self.turn_off()
        return await self._submit("brightness", brightness=brightness)

    async def set_color_temp(self, kelvin: int) -> bool:
        return await self._submit("temperature", color_temp=kelvin)

    async def set_green_magenta(self, value: int) -> bool:
        return await self._submit("tint", green_magenta=value)

    async def set_rgb(
        self, hue: int, saturation: int, brightness: int | None = None
    ) -> bool:
        if not self.supports_rgb:
            return False
        if brightness == 0:
            return await self.turn_off()
        return await self._submit(
            "hs", hue=hue, saturation=saturation, brightness=brightness
        )

    async def set_effect(self, effect: str, brightness: int | None = None) -> bool:
        if effect not in self.effect_list:
            return False
        if brightness == 0:
            return await self.turn_off()
        return await self._submit("effect", effect=effect, brightness=brightness)

    async def set_effect_speed(self, value: int) -> bool:
        return await self._submit("tuning", effect_speed=value)

    async def set_effect_strength(self, value: int) -> bool:
        return await self._submit("tuning", effect_strength=value)

    async def _submit(self, kind: str, **fields: Any) -> bool:
        """Merge compatible waiting slider requests and share the actual write result."""
        if self._closed or self._paused:
            return False
        changes = {key: value for key, value in fields.items() if value is not None}
        pending = self._pending
        if pending and (
            (kind == pending.kind and kind not in ("on", "off", "effect", "preset"))
            or {kind, pending.kind} == {"cct", "brightness"}
        ):
            if kind == "cct":
                pending.kind = "cct"
            pending.changes.update(changes)
            self._coalesced += 1
            return await asyncio.shield(pending.result)

        self._interrupt()
        queued_at = time.perf_counter()
        request = self._pending = _Request(
            kind, changes, asyncio.get_running_loop().create_future()
        )
        try:
            async with self._actions:
                if self._pending is request:
                    self._pending = None
                if self._closed or self._paused:
                    return False
                self._cancel_idle()
                try:
                    result = await self._apply(request.kind, changes, queued_at)
                    request.result.set_result(result)
                    return result
                finally:
                    self._schedule_idle()
        finally:
            if self._pending is request:
                self._pending = None
            if not request.result.done():
                request.result.set_result(False)

    def _normalize(self, state: _State) -> None:
        state.brightness = max(1, min(100, state.brightness))
        state.color_temp = self._protocol.normalize_kelvin(state.color_temp)
        state.hue = max(0, min(360, state.hue))
        state.saturation = max(0, min(100, state.saturation))
        state.green_magenta = max(-50, min(50, state.green_magenta))
        state.effect_speed = max(1, min(10, state.effect_speed))
        state.effect_strength = max(0, min(10, state.effect_strength))

    async def _apply(
        self, kind: str, changes: dict[str, Any], queued_at: float
    ) -> bool:
        # Decide whether to send wake *after* all preceding power changes.
        state = replace(self._state, **changes)
        self._normalize(state)
        if state.effect == EFFECT_OFF:
            state.effect = None
        if kind in ("cct", "temperature", "hs"):
            state.color_mode = "hs" if kind == "hs" else "cct"
            state.effect = None
        if kind == "off":
            state.is_on = False
            state.effect = None
        elif kind not in ("tuning", "tint", "temperature"):
            state.is_on = True
        local_only = (
            (kind == "tuning" and not state.effect)
            or (kind == "tint" and not state.effect and state.color_mode != "cct")
            or (kind in ("temperature", "tint", "tuning") and state.is_on is False)
        )
        if not local_only:
            if not await self._prepare_mac():
                return False
            warm = self.is_connected
            revision = self._revision
            commands = self._commands(kind, state)
            try:
                success = await self._connection.write_commands(commands, queued_at)
                if (
                    not success
                    and warm
                    and not state.effect
                    and not self._closed
                    and not self._paused
                    and revision == self._revision
                    and self._connection.retry_stale_write()
                ):
                    # Rebuild after disconnect so a fresh session gets a wake packet.
                    success = await self._connection.write_commands(
                        self._commands(kind, state), queued_at
                    )
            except asyncio.CancelledError:
                self._state.is_on = None
                self.notify_update_callbacks()
                raise
            if not success:
                if self._connection.sent_count:
                    self._state.is_on = None
                self.notify_update_callbacks()
                return False
        self._state = state
        if kind != "off":
            self._has_settings = True
        self.notify_update_callbacks()
        return True

    def _commands(self, kind: str, state: _State) -> list[list[int]]:
        p = self._protocol
        if kind == "off":
            if not self._power_off_with_brightness_zero:
                return [p.build_power_command(False)]
            if self.is_cct_only:
                return [p.build_brightness_only_command(0)]
            return [p.build_cct_command(0, state.color_temp, state.green_magenta)]

        if state.effect:
            effect_id = effect_id_for_name(self.model_info.fx_type, state.effect)
            assert effect_id is not None
            commands = p.build_effect_commands(
                effect_id,
                state.brightness,
                state.color_temp,
                state.hue,
                state.saturation,
                state.green_magenta,
                state.effect_speed,
                state.effect_strength,
                restart=(
                    self.restart_fx
                    or self.effect != state.effect
                    or self.is_on is not True
                    or not self.is_connected
                ),
            )
            if self.uses_infinity_protocol:
                return commands
        elif state.color_mode == "hs":
            commands = [
                p.build_hsi_command(state.hue, state.saturation, state.brightness)
            ]
        elif self.is_cct_only:
            commands = []
            if kind != "temperature":
                commands.append(p.build_brightness_only_command(state.brightness))
            if kind != "brightness" or self.is_on is not True:
                commands.append(p.build_temp_only_command(state.color_temp))
        else:
            commands = [
                p.build_cct_command(
                    state.brightness, state.color_temp, state.green_magenta
                )
            ]
        if state.is_on is True and (self.is_on is not True or not self.is_connected):
            commands.insert(0, p.build_power_command(True))
        return commands

    async def async_get_power_status(
        self, timeout: float | None = None, *, force: bool = True
    ) -> bool | None:
        """Prefer the last verified read format, independent of the write profile."""
        if timeout is None:
            timeout = query_timeout_for_failures(self._poll_failures, self.rssi)

        revision, generation = self._revision, self._connection.generation
        methods = ["standard"]
        if self.uses_infinity_protocol:
            methods.insert(1 if self._preferred_power == "standard" else 0, "infinity")
        self._power_attempts = []
        for method in methods:
            support = self._read_support[method]
            if not force and support.suspended:
                continue
            command = CMD_GET_POWER_STATUS
            if method == "infinity":
                if not await self._prepare_mac():
                    self._power_attempts.append(
                        {"protocol": method, "result": "no_address"}
                    )
                    continue
                command = self._protocol.build_infinity_state_query()
            if (
                revision != self._revision
                or generation != self._connection.generation
                or not self.is_connected
            ):
                return None
            response = await self._connection.query(command, timeout=timeout)
            trace = self._connection.last_query
            self._power_attempts.append({"protocol": method, **trace})
            if (
                revision != self._revision
                or generation != self._connection.generation
                or not self.is_connected
            ):
                return None
            support.record(trace)
            if response is not None:
                power = parse_power_reply(command, response)
                if power is not None:
                    self._preferred_power = method
                    return power
            # A transport failure or interrupted read is not a protocol mismatch.
            if trace.get("stage") != "reply":
                break
        return None

    async def async_get_channel_status(
        self,
        timeout: float | None = None,
        *,
        force: bool = True,
    ) -> dict | None:
        """Query the device channel/mode status."""
        support = self._read_support["channel"]
        if not force and support.suspended:
            return None
        if timeout is None:
            timeout = query_timeout_for_failures(self._poll_failures, self.rssi)

        response = await self._connection.query(CMD_GET_CHANNEL_STATUS, timeout=timeout)
        support.record(self._connection.last_query)
        if response is None:
            return None

        parsed_state = self._protocol.parse_state_payload(response)
        if response[0] == 0x78 and response[1] == 0x01:
            channel = response[3] if len(response) > 3 else 0
            _LOGGER.debug("Channel status for %s: channel=%d", self._name, channel)
            return {
                "channel": channel,
                "raw": list(response),
                "state": parsed_state,
            }

        if parsed_state is not None:
            return {
                "channel": None,
                "raw": list(response),
                "state": parsed_state,
            }

        return None

    async def async_update(self) -> bool:
        """Manually query the device for current state."""
        try:
            revision = self._revision
            backoff_remaining = self._poll_backoff_remaining()
            if backoff_remaining > 0:
                self._last_poll_success = False
                self._last_poll_skip_reason = "query_backoff"
                _LOGGER.debug(
                    "Skipping poll for %s for %.1fs after repeated query failures",
                    self._name,
                    backoff_remaining,
                )
                return False

            if self._connection.wrote_within(2.0):
                _LOGGER.debug("Skipping poll for %s after recent command", self._name)
                self._last_poll_skip_reason = "recent_write"
                return False

            power_status = await self.async_get_power_status()
            if revision != self._revision or not self.is_connected:
                return False
            if power_status is not None:
                self._apply_power_status(power_status)
                self._last_poll_success = True
                self._record_poll_result(True)
                _LOGGER.debug(
                    "Updated state for %s: is_on=%s", self._name, self._state.is_on
                )
                return True

            self._last_poll_success = False
            self._record_poll_result(False)
            return False
        except (OSError, ValueError) as err:
            _LOGGER.debug("Error polling %s: %s", self._name, err)
            self._last_poll_success = False
            self._record_poll_result(False)
            return False

    async def async_sync_state_after_connect(self, *, force: bool = False) -> bool:
        """Try once to sync power and color state after a new BLE connection."""
        if (
            (not force and self._poll_backoff_remaining())
            or self._pending is not None
            or self._closed
            or self._paused
        ):
            return False
        if not force and all(item.suspended for item in self._read_support.values()):
            self._last_poll_skip_reason = "no_status_reply"
            return False
        revision, generation = self._revision, self._connection.generation

        def stale():
            return (
                revision != self._revision
                or generation != self._connection.generation
                or not self.is_connected
            )

        power_status = await self.async_get_power_status(
            timeout=CONNECT_STATE_SYNC_TIMEOUT, force=force
        )

        if stale():
            return False
        channel_status = await self.async_get_channel_status(
            timeout=CONNECT_STATE_SYNC_TIMEOUT, force=force
        )
        if stale():
            return False
        synced = False

        if power_status is not None:
            self._apply_power_status(power_status)
            synced = True

        if channel_status is not None:
            parsed_state = channel_status.get("state")
            if parsed_state is not None:
                if (
                    self._power_off_with_brightness_zero
                    and power_status
                    and parsed_state.get("brightness", 0) > 0
                ):
                    self._state.is_on = True
                self._apply_synced_state(parsed_state)
                synced = True

        self._last_poll_success = synced
        self._record_poll_result(synced)
        self._connection.notify_update_callbacks()
        return synced

    @property
    def last_poll_success(self) -> bool:
        """Return true if the last poll was successful."""
        return self._last_poll_success

    def set_defaults(
        self, brightness: int, color_temp_kelvin: int, soft_off: bool = False
    ) -> None:
        """Apply defaults to unused settings without changing an active lamp."""
        self._default_brightness = brightness
        self._default_color_temp = self._protocol.normalize_kelvin(color_temp_kelvin)
        self._power_off_with_brightness_zero = soft_off
        if not self._has_settings:
            self._state.brightness = brightness
            self._state.color_temp = self._default_color_temp

    def saved_settings(self) -> dict[str, Any]:
        """Remember last settings independently of HA's off-state attributes."""
        return {
            key: getattr(self._state, key)
            for key in (
                "brightness",
                "color_temp",
                "hue",
                "saturation",
                "green_magenta",
                "effect_speed",
                "effect_strength",
                "color_mode",
                "effect",
            )
        }

    def restore_settings(self, data: dict[str, Any]) -> None:
        """Restore fallback settings only, never infer live power from disk."""
        if self._has_settings or self._revision:
            return
        values = {
            key: data[key]
            for key in self.saved_settings()
            if key not in ("effect", "color_mode") and isinstance(data.get(key), int)
        }
        if values.get("brightness", 1) <= 0:
            values.pop("brightness")
        state = replace(self._state, **values)
        if self.supports_rgb and data.get("color_mode") == "hs":
            state.color_mode = "hs"
        if data.get("effect") in self.effect_list and data["effect"] != EFFECT_OFF:
            state.effect = data["effect"]
        self._normalize(state)
        self._state = state
        self._has_settings = True

    def diagnostic_dump(self) -> dict[str, Any]:
        """Return diagnostic details for troubleshooting."""
        return {
            "coalesced_updates": self._coalesced,
            "power_attempts": self._power_attempts,
            "paused": self._paused,
            "idle_seconds": self._idle_seconds,
            "model": {
                "name": self.model_name,
                "supports_rgb": self.supports_rgb,
                "cct_range": list(self.color_temp_range),
                "cct_only": self.is_cct_only,
                "light_type": self.light_type,
                "uses_infinity_protocol": self.uses_infinity_protocol,
            },
            "state": {
                "is_on": self.is_on,
                "brightness": self.brightness,
                "color_temp_kelvin": self.color_temp_kelvin,
                "hue": self.hue,
                "saturation": self.saturation,
                "green_magenta": self.green_magenta,
                "effect": self.effect,
                "effect_speed": self.effect_speed,
                "effect_strength": self.effect_strength,
                "last_poll_success": self.last_poll_success,
            },
            "defaults": {
                "brightness": self._default_brightness,
                "color_temp_kelvin": self._default_color_temp,
            },
            "options": {
                "power_off_with_brightness_zero": self._power_off_with_brightness_zero,
            },
            "adaptive": self.adaptive_performance,
            "connection": self._connection.diagnostic_dump(),
        }

    @property
    def adaptive_performance(self) -> dict[str, Any]:
        """Return adaptive performance settings and current backoff state."""
        return {
            "signal_quality": signal_quality_label(self.rssi),
            "inter_command_delay_ms": round(
                self._connection.command_delay_for(2) * 1000,
                1,
            ),
            "poll_query_timeout_ms": round(
                query_timeout_for_failures(self._poll_failures, self.rssi) * 1000,
                1,
            ),
            "status_query_mode": "connect_and_manual",
            "power_protocol": self._preferred_power,
            "suspended_auto_reads": [
                key for key, support in self._read_support.items() if support.suspended
            ],
            "poll_failures": self._poll_failures,
            "poll_backoff_remaining_s": self._poll_backoff_remaining(),
            "last_poll_skip_reason": self._last_poll_skip_reason,
        }

    async def async_benchmark(self) -> dict[str, Any]:
        """Run a lightweight BLE benchmark without changing light output."""
        started = time.perf_counter()
        revision = self._revision
        async with self._actions:
            self._cancel_idle()
            warm = self.is_connected
            connect_start = time.perf_counter()
            connected = (
                not self._closed
                and not self._paused
                and revision == self._revision
                and await self._connection.connect()
            )
            connect_ms = _elapsed_ms(connect_start)
            power_status = query_ms = None
            attempts = []
            try:
                if connected and revision == self._revision:
                    query_start = time.perf_counter()
                    power_status = await self.async_get_power_status()
                    query_ms = _elapsed_ms(query_start)
                    attempts = self._power_attempts
                    if revision == self._revision:
                        self._record_poll_result(power_status is not None)
            finally:
                self._schedule_idle()

            diagnostics = self._connection.diagnostic_dump()
            return {
                "connected": connected and self.is_connected,
                "connection_start": "warm" if warm else "cold",
                "connect_ms": connect_ms,
                "power_status": power_status,
                "power_query_ms": query_ms,
                "power_attempts": attempts,
                "total_ms": _elapsed_ms(started),
                "control_writes": {
                    "successes": diagnostics["adaptive"]["write_successes"],
                    "failures": diagnostics["adaptive"]["write_failures"],
                    "timing": diagnostics["timing_stats"].get("write"),
                },
                "adaptive": self.adaptive_performance,
                "recommendations": self._benchmark_recommendations(
                    connected and self.is_connected,
                    power_status is not None,
                    revision != self._revision,
                ),
                "connection": diagnostics,
            }

    def _apply_power_status(self, power_status: bool) -> None:
        # Soft off leaves the lamp powered. A power-only response cannot
        # distinguish it from a lit lamp without a brightness reading.
        if (
            self._power_off_with_brightness_zero
            and power_status
            and self.is_on is False
        ):
            return
        self._state.is_on = power_status

    def _apply_synced_state(self, state: dict[str, Any]) -> None:
        """Apply parsed status data from the light without writing to it."""
        mode = state.get("mode")

        changes = {
            key: state[key]
            for key in (
                "brightness",
                "color_temp",
                "hue",
                "saturation",
                "green_magenta",
                "effect_speed",
                "effect_strength",
            )
            if key in state
        }
        if changes.get("brightness") == 0:
            changes.pop("brightness")
            if self._power_off_with_brightness_zero:
                changes["is_on"] = False
        elif (
            self._power_off_with_brightness_zero
            and changes.get("brightness", 0) > 0
            and self.is_on is not False
        ):
            changes["is_on"] = True
        if mode == "power":
            self._apply_power_status(state["is_on"])
        elif mode in ("cct", "hs"):
            changes.update(color_mode=mode if self.supports_rgb else "cct", effect=None)
        elif mode == "effect":
            effect = effect_name_for_id(self.model_info.fx_type, state["effect_id"])
            changes["effect"] = effect if effect in self.effect_list else None
        self._state = replace(self._state, **changes)
        self._normalize(self._state)
        if mode != "power":
            self._has_settings = True

    def _record_poll_result(self, success: bool) -> None:
        """Update adaptive polling state from a status-query result."""
        if success:
            self._poll_failures = 0
            self._poll_backoff_until = 0.0
            self._last_poll_skip_reason = None
            return

        self._poll_failures += 1
        backoff = poll_backoff_seconds(self._poll_failures)
        if backoff:
            self._poll_backoff_until = time.monotonic() + backoff
            self._last_poll_skip_reason = "query_backoff"
            _LOGGER.debug(
                "Backing off status polls for %s by %ds after %d failures",
                self._name,
                backoff,
                self._poll_failures,
            )
        else:
            self._last_poll_skip_reason = "query_failed"

    def _poll_backoff_remaining(self) -> float:
        """Return remaining adaptive poll backoff in seconds."""
        return round(max(0.0, self._poll_backoff_until - time.monotonic()), 1)

    def _benchmark_recommendations(
        self, connected: bool, query_success: bool, interrupted: bool
    ) -> list[str]:
        """Return message keys for translation by the notification button."""
        if interrupted:
            return ["interrupted"]
        if self.paused:
            return ["paused"]
        if not connected:
            return ["connection"]
        tips = []
        if self.rssi is not None and self.rssi < -85:
            tips.append("weak_signal")
        if not query_success:
            tips.append("no_reply")
        elif self.uses_infinity_protocol and self._preferred_power == "standard":
            tips.append("fallback")
        return tips or ["success"]

    def _get_hardware_mac_macos(self) -> str | None:
        """Get hardware MAC address on macOS using system_profiler."""
        try:
            result = subprocess.run(
                ["system_profiler", "SPBluetoothDataType"],
                check=True,
                capture_output=True,
                text=True,
                timeout=10,
            )
            output = result.stdout
            name_offset = output.find(self._name)
            if name_offset == -1:
                _LOGGER.debug(
                    "Device %s not found in system_profiler output", self._name
                )
                return None

            address_offset = output.find("Address:", name_offset)
            if address_offset == -1:
                _LOGGER.debug("Address not found for %s", self._name)
                return None

            mac_start = address_offset + 9
            mac_str = output[mac_start : mac_start + 17].strip()
            mac_clean = mac_str.replace("-", ":").upper()
            parts = mac_clean.split(":")
            if len(parts) == 6 and all(len(p) == 2 and int(p, 16) >= 0 for p in parts):
                _LOGGER.debug("Found hardware MAC for %s: %s", self._name, mac_clean)
                return mac_clean

            _LOGGER.debug("Invalid MAC format found: %s", mac_str)
            return None
        except subprocess.TimeoutExpired:
            _LOGGER.warning("system_profiler timed out")
            return None
        except (OSError, ValueError, subprocess.SubprocessError) as err:
            _LOGGER.debug("Error getting hardware MAC: %s", err)
            return None

    async def _prepare_mac(self) -> bool:
        """Resolve macOS UUIDs outside HA's event loop, with bounded retries."""
        if not self.uses_infinity_protocol:
            return True
        if len(self._address.replace("-", ":").split(":")) == 6:
            try:
                return len(self._get_mac_bytes()) == 6
            except ValueError:
                return False
        if (
            platform.system() == "Darwin"
            and not self._hw_mac_address
            and time.monotonic() >= self._mac_retry_at
        ):
            self._hw_mac_address = await asyncio.to_thread(self._get_hardware_mac_macos)
            self._mac_retry_at = time.monotonic() + 60
        return bool(self._hw_mac_address)

    def _get_mac_bytes(self) -> list[int]:
        address = self._hw_mac_address or self._address
        return list(bytes.fromhex(address.replace("-", "").replace(":", "")))


def _elapsed_ms(started_at: float) -> float:
    """Return elapsed milliseconds rounded for diagnostics."""
    return round((time.perf_counter() - started_at) * 1000, 1)
