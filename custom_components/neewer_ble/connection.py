"""BLE connection management for Neewer lights."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak.exc import BleakError
from bleak_retry_connector import BleakClientWithServiceCache, establish_connection

from .const import (
    MAX_CONNECTION_RETRIES,
    NEEWER_NOTIFY_CHARACTERISTIC_UUID,
    NEEWER_WRITE_CHARACTERISTIC_UUID,
)
from .performance import (
    MAX_INTER_COMMAND_DELAY,
    command_delay_for_rssi,
    next_command_delay,
)
from .protocol import INF_STATE_QUERY, status_reply_error

_LOGGER = logging.getLogger(__name__)

CONNECT_TIMEOUT = 20.0
GATT_TIMEOUT = 5.0


class NeewerBLEConnection:
    """Owns one persistent BLE connection to a Neewer light."""

    def __init__(
        self,
        ble_device: BLEDevice,
        name: str,
        resolve: Callable[[], BLEDevice | None] | None = None,
    ) -> None:
        """Initialize the connection."""
        self._ble_device = ble_device
        self._name = name
        self._resolve = resolve
        self._client: BleakClient | None = None
        self._lock = asyncio.Lock()
        self._command_lock = asyncio.Lock()
        self._disconnect_requested = False
        self._update_callbacks: set[Callable[[], None]] = set()
        self._reply: asyncio.Future[bytes | None] | None = None
        self._generation = 0
        self.sent_count = 0
        self.first_write_ms: float | None = None
        self._last_operation: str | None = None
        self._last_opcodes: list[int] = []
        self._last_error: str | None = None
        self._rssi: int | None = getattr(ble_device, "rssi", None)
        self._last_timing: dict | None = None
        self.last_query: dict = {}
        self._timing_stats: dict[str, dict[str, float | int]] = {}
        self._last_write_monotonic = 0.0
        self._adaptive_command_delay = command_delay_for_rssi(self._rssi)
        self._last_effective_command_delay = 0.0
        self._write_successes = 0
        self._write_failures = 0
        self._connections = 0
        self._retries = 0

    @property
    def address(self) -> str:
        """Return the BLE address."""
        return self._ble_device.address

    @property
    def ble_device(self) -> BLEDevice:
        """Return the cached BLE device."""
        return self._ble_device

    @property
    def is_connected(self) -> bool:
        """Return true if the BLE client is connected."""
        return self._client is not None and self._client.is_connected

    @property
    def rssi(self) -> int | None:
        """Return the latest known RSSI."""
        return self._rssi

    @property
    def last_operation(self) -> str | None:
        """Return the last BLE operation."""
        return self._last_operation

    @property
    def last_error(self) -> str | None:
        """Return the last BLE error."""
        return self._last_error

    @property
    def last_timing(self) -> dict | None:
        """Return timing details for the last BLE operation."""
        return self._last_timing

    @property
    def connection_status(self) -> str:
        """Return a concise connection status for Home Assistant."""
        if self.is_connected:
            return "Connected"

        if self._last_operation in ("connect", "reconnect"):
            if self._last_error:
                return "Connection failed"
            return "Connecting"

        if self._last_operation == "unexpected_disconnect":
            return "Unexpectedly disconnected"

        if self._last_operation == "disconnect" and self._last_error:
            return "Disconnect failed"

        return "Disconnected"

    def wrote_within(self, seconds: float) -> bool:
        """Return true if a write completed recently."""
        if self._last_write_monotonic == 0.0:
            return False

        return time.monotonic() - self._last_write_monotonic < seconds

    def command_delay_for(self, command_count: int) -> float:
        """Return the adaptive delay between commands in a sequence."""
        if command_count <= 1:
            return 0.0

        return self._adaptive_command_delay

    def add_update_callback(self, callback: Callable[[], None]) -> Callable[[], None]:
        """Add a callback for connection or signal updates."""
        self._update_callbacks.add(callback)

        def remove_callback() -> None:
            self._update_callbacks.discard(callback)

        return remove_callback

    def notify_update_callbacks(self) -> None:
        """Notify listeners that connection state changed."""
        for callback in list(self._update_callbacks):
            callback()

    def update_ble_device(self, ble_device: BLEDevice, rssi: int | None = None) -> None:
        """Update cached BLE device details."""
        old_rssi = self.rssi
        self._ble_device = ble_device
        if rssi is not None:
            self._rssi = rssi
        else:
            self._rssi = getattr(ble_device, "rssi", None)

        if self.rssi != old_rssi:
            self._adaptive_command_delay = max(
                command_delay_for_rssi(self.rssi),
                min(self._adaptive_command_delay, MAX_INTER_COMMAND_DELAY),
            )

        if self.rssi != old_rssi:
            self.notify_update_callbacks()

    def _current_device(self) -> BLEDevice:
        """Let the retry connector switch proxies between attempts."""
        return (self._resolve and self._resolve()) or self._ble_device

    @property
    def health(self) -> dict:
        attempts = self._write_successes + self._write_failures
        return {
            "reconnects": max(0, self._connections - 1),
            "stale_retries": self._retries,
            "write_failure_percent": round(100 * self._write_failures / attempts, 1)
            if attempts
            else None,
            "last_write_ms": self._timing_stats.get("write", {}).get("last_ms"),
        }

    def retry_stale_write(self) -> bool:
        """HA can re-resolve a stale connection only before the first frame."""
        if self._resolve is None or self.sent_count or self.is_connected:
            return False
        self._retries += 1
        return True

    async def connect(self) -> bool:
        """Connect to the device using bleak-retry-connector."""
        if self.is_connected:
            self._last_error = None
            return True

        queued_at = time.perf_counter()
        async with self._lock:
            started_at = time.perf_counter()
            queue_wait_ms = _elapsed_ms(queued_at, started_at)
            if self.is_connected:
                self._last_error = None
                self._record_timing("connect", _elapsed_ms(started_at), queue_wait_ms)
                return True

            try:
                if self._client is not None and not self._client.is_connected:
                    self._client = None

                _LOGGER.debug("Connecting to %s", self.address)
                self._last_operation = "connect"
                self._last_error = None
                self.notify_update_callbacks()
                if self._resolve is not None:
                    device = self._resolve()
                    if device is None:
                        raise BleakError(
                            "No connectable Bluetooth adapter can see the light"
                        )
                    self._ble_device = device
                async with asyncio.timeout(CONNECT_TIMEOUT):
                    self._client = await establish_connection(
                        BleakClientWithServiceCache,
                        self._ble_device,
                        self._name,
                        self._handle_disconnect,
                        max_attempts=MAX_CONNECTION_RETRIES,
                        ble_device_callback=self._current_device,
                    )
                self._connections += 1
                self._generation += 1
                _LOGGER.info("Connected to %s", self._name)
                self._record_timing("connect", _elapsed_ms(started_at), queue_wait_ms)
                self.notify_update_callbacks()
                return True
            except TimeoutError:
                self._last_error = "timeout"
            except BleakError as err:
                _LOGGER.error("Failed to connect to %s: %s", self._name, err)
                self._last_error = str(err)
            except (OSError, EOFError, ValueError, RuntimeError) as err:
                _LOGGER.error("Unexpected error connecting to %s: %s", self._name, err)
                self._last_error = str(err)

            self._client = None
            self._record_timing("connect", _elapsed_ms(started_at), queue_wait_ms)
            self.notify_update_callbacks()
            return False

    async def disconnect(self) -> None:
        """Disconnect from the device."""
        async with self._command_lock:
            await self._disconnect()

    async def reconnect(self) -> bool:
        """Disconnect, if needed, and establish a fresh BLE connection."""
        self._last_operation = "reconnect"
        self._last_error = None
        self.notify_update_callbacks()
        async with self._command_lock:
            if self.is_connected:
                await self._disconnect()
            return await self.connect()

    async def write_commands(
        self,
        commands: list[list[int]],
        queued_at: float | None = None,
    ) -> bool:
        """Write one or more commands as one serialized BLE operation."""
        self.interrupt_query()
        self.sent_count = 0
        self.first_write_ms = None
        queued_at = queued_at or time.perf_counter()
        async with self._command_lock:
            started_at = time.perf_counter()
            queue_wait_ms = _elapsed_ms(queued_at, started_at)
            if not await self.connect():
                self._record_timing("write", _elapsed_ms(started_at), queue_wait_ms)
                self._record_write_result(False, len(commands))
                return False

            success = False
            effective_delay = self.command_delay_for(len(commands))
            self._last_effective_command_delay = effective_delay
            self._last_operation = "write"
            self._last_opcodes = [command[1] for command in commands]
            self._last_error = None
            client = self._client
            try:
                for index, command in enumerate(commands):
                    if (
                        client is None
                        or client is not self._client
                        or not client.is_connected
                    ):
                        raise BleakError("Connection lost during command sequence")
                    async with asyncio.timeout(GATT_TIMEOUT):
                        await client.write_gatt_char(
                            NEEWER_WRITE_CHARACTERISTIC_UUID,
                            bytes(command),
                            response=False,
                        )
                    self.sent_count += 1
                    if index == 0:
                        self.first_write_ms = _elapsed_ms(queued_at)
                    if client is not self._client or not client.is_connected:
                        raise BleakError("Connection lost during write")
                    if effective_delay and index < len(commands) - 1:
                        await asyncio.sleep(effective_delay)

                success = True
                self._last_write_monotonic = time.monotonic()
                self._record_timing("write", _elapsed_ms(started_at), queue_wait_ms)
                self._record_write_result(True, len(commands))
                return True
            except (BleakError, OSError, EOFError, RuntimeError) as err:
                _LOGGER.error("Failed to send command: %s", err)
                self._last_error = str(err) or type(err).__name__
                self._record_timing("write", _elapsed_ms(started_at), queue_wait_ms)
                self._record_write_result(False, len(commands))
                return False
            finally:
                if not success:
                    await self._disconnect(preserve_error=True)

    @property
    def generation(self) -> int:
        return self._generation

    def interrupt_query(self) -> None:
        """Wake a pending status reader so that a user command can proceed."""
        if self._reply is not None and not self._reply.done():
            self._reply.set_result(None)

    async def query(self, command: list[int], timeout: float = 2.0) -> bytes | None:
        """Use a per-query future so delayed notifications cannot complete a later read."""
        queued_at = time.perf_counter()
        async with self._command_lock:
            started = time.perf_counter()
            client = self._client
            if client is None or not client.is_connected:
                return None
            self._last_operation = "query"
            self._last_opcodes = [command[1]]
            self._last_error = None
            reply = self._reply = asyncio.get_running_loop().create_future()
            trace = {"request_opcode": command[1], "notifications": 0}
            partial = bytearray()
            stage = "subscribe"

            def receive(sender, data: bytearray) -> None:
                if reply.done() or client is not self._client or stage == "subscribe":
                    return
                trace["notifications"] += 1
                # Addressed replies can cross the ATT notification boundary.
                # A new complete, valid frame can supersede an incomplete one.
                if partial and status_reply_error(command, data) is None:
                    partial.clear()
                partial.extend(data)
                frame = bytes(partial)
                trace["reply_length"] = len(frame)
                if frame.startswith(b"\x78") and len(frame) >= 2:
                    trace["reply_opcode"] = frame[1]
                if (
                    command[1] == INF_STATE_QUERY
                    and (frame == b"\x78" or frame.startswith(b"\x78\x04"))
                    and (len(frame) < 3 or len(frame) < frame[2] + 4)
                ):
                    trace["rejected"] = "incomplete"
                    return
                partial.clear()
                if reason := status_reply_error(command, frame):
                    trace["rejected"] = reason
                    return
                trace.pop("rejected", None)
                if command[1] == INF_STATE_QUERY:
                    trace["mode_code"] = frame[9]
                reply.set_result(frame)

            subscribed = False
            try:
                async with asyncio.timeout(timeout):
                    await client.start_notify(
                        NEEWER_NOTIFY_CHARACTERISTIC_UUID, receive
                    )
                    subscribed = True
                    trace["subscribe_ms"] = _elapsed_ms(started)
                    if not reply.done():
                        stage = "write"
                        write_start = time.perf_counter()
                        await client.write_gatt_char(
                            NEEWER_WRITE_CHARACTERISTIC_UUID,
                            bytes(command),
                            response=False,
                        )
                        trace["request_write_ms"] = _elapsed_ms(write_start)
                    stage = "reply"
                    wait_start = time.perf_counter()
                    result = await reply
                    trace["result"] = "ok" if result is not None else "interrupted"
                    return result
            except TimeoutError:
                trace.update(result="timeout", stage=stage)
                self._last_error = "timeout"
                return None
            except (BleakError, OSError, EOFError, RuntimeError) as err:
                trace.update(result="error", stage=stage)
                self._last_error = str(err)
                return None
            finally:
                if stage == "reply":
                    trace["reply_wait_ms"] = _elapsed_ms(wait_start)
                self._reply = None
                reply.cancel()
                if subscribed and client.is_connected:
                    try:
                        async with asyncio.timeout(timeout):
                            await client.stop_notify(NEEWER_NOTIFY_CHARACTERISTIC_UUID)
                    except (BleakError, OSError, EOFError, RuntimeError) as err:
                        trace["unsubscribe_failed"] = True
                        _LOGGER.debug("Could not stop status notifications: %s", err)
                trace["duration_ms"] = _elapsed_ms(started)
                self.last_query = trace
                self._record_timing(
                    "query", _elapsed_ms(started), _elapsed_ms(queued_at, started)
                )

    async def _disconnect(self, *, preserve_error: bool = False) -> None:
        """Disconnect without acquiring the command lock."""
        queued_at = time.perf_counter()
        async with self._lock:
            started_at = time.perf_counter()
            queue_wait_ms = _elapsed_ms(queued_at, started_at)
            if not preserve_error:
                self._last_operation = "disconnect"
                self._last_error = None
            self.notify_update_callbacks()
            client = self._client
            if client is None:
                self._record_timing(
                    "disconnect",
                    _elapsed_ms(started_at),
                    queue_wait_ms,
                )
                self.notify_update_callbacks()
                return

            if not client.is_connected:
                self._client = None
                self._record_timing(
                    "disconnect",
                    _elapsed_ms(started_at),
                    queue_wait_ms,
                )
                self.notify_update_callbacks()
                return

            try:
                self._disconnect_requested = True
                await asyncio.wait_for(client.disconnect(), timeout=5.0)
            except TimeoutError:
                _LOGGER.warning(
                    "Timeout disconnecting from %s, forcing cleanup", self._name
                )
                self._last_error = self._last_error or "disconnect timeout"
            except (BleakError, OSError, EOFError, RuntimeError) as err:
                _LOGGER.debug("Error disconnecting from %s: %s", self._name, err)
                self._last_error = self._last_error or str(err)
            finally:
                if self._client is client:
                    self._client = None
                self._disconnect_requested = False
                self._record_timing(
                    "disconnect",
                    _elapsed_ms(started_at),
                    queue_wait_ms,
                )
                self.notify_update_callbacks()

    def _handle_disconnect(self, client: BleakClient) -> None:
        """Handle an unexpected BLE disconnect."""
        if client is not self._client:
            return
        self._client = None
        self.interrupt_query()
        if not self._disconnect_requested:
            self._last_operation = "unexpected_disconnect"
            self.notify_update_callbacks()
            _LOGGER.warning("Disconnected from %s", self._name)

    def diagnostic_dump(self) -> dict:
        """Return diagnostic details for the BLE connection."""
        return {
            "connected": self.is_connected,
            **self.health,
            "rssi": self.rssi,
            "last_operation": self._last_operation,
            "last_opcodes": self._last_opcodes,
            "first_write_ms": self.first_write_ms,
            "last_error": "timeout"
            if self._last_error == "timeout"
            else bool(self._last_error),
            "last_timing": self._last_timing,
            "last_query": self.last_query,
            "timing_stats": {
                key: stats.copy() for key, stats in self._timing_stats.items()
            },
            "adaptive": {
                "inter_command_delay_ms": round(
                    self._adaptive_command_delay * 1000,
                    1,
                ),
                "last_effective_command_delay_ms": round(
                    self._last_effective_command_delay * 1000,
                    1,
                ),
                "write_successes": self._write_successes,
                "write_failures": self._write_failures,
            },
        }

    def _record_write_result(self, success: bool, command_count: int) -> None:
        """Update adaptive write tuning from the latest write result."""
        if success:
            self._write_successes += 1
        else:
            self._write_failures += 1

        if command_count <= 1:
            return

        self._adaptive_command_delay = next_command_delay(
            self._adaptive_command_delay,
            self.rssi,
            success,
        )

    def _record_timing(
        self,
        operation: str,
        duration_ms: float,
        queue_wait_ms: float,
    ) -> None:
        """Record operation timing for diagnostics."""
        duration_ms = round(duration_ms, 1)
        queue_wait_ms = round(queue_wait_ms, 1)
        self._last_timing = {
            "operation": operation,
            "duration_ms": duration_ms,
            "queue_wait_ms": queue_wait_ms,
        }

        stats = self._timing_stats.setdefault(
            operation,
            {
                "count": 0,
                "avg_ms": 0.0,
                "last_ms": 0.0,
                "max_ms": 0.0,
            },
        )
        count = int(stats["count"]) + 1
        previous_avg = float(stats["avg_ms"])
        stats["count"] = count
        stats["last_ms"] = duration_ms
        stats["avg_ms"] = round(
            previous_avg + ((duration_ms - previous_avg) / count),
            1,
        )
        stats["max_ms"] = max(float(stats["max_ms"]), duration_ms)


def _elapsed_ms(started_at: float, ended_at: float | None = None) -> float:
    """Return elapsed milliseconds."""
    ended_at = ended_at or time.perf_counter()
    return (ended_at - started_at) * 1000
