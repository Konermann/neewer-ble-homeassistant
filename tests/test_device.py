"""Integration logic tests using Home Assistant classes and a simulated GATT client."""

import asyncio
import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import patch

if find_spec("homeassistant") is None:
    raise unittest.SkipTest("Install requirements-test.txt for Home Assistant tests")

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError

from custom_components.neewer_ble import connection, device, light


class Client:
    def __init__(self):
        self.frames = []
        self.failure = None
        self.is_connected = True
        self.ready = asyncio.Event()
        self.gate = asyncio.Event()
        self.gate.set()
        self.subscribed = False

    async def write_gatt_char(self, uuid, data, response):
        self.ready.set()
        await self.gate.wait()
        if len(self.frames) == self.failure:
            raise BleakError("simulated failure")
        self.frames.append(data)

    async def start_notify(self, uuid, callback):
        self.subscribed = True
        self.receive = callback

    async def stop_notify(self, uuid):
        self.subscribed = False

    async def disconnect(self):
        self.is_connected = False


def lamp(name="NEEWER-TL97C", **kwargs):
    ble = SimpleNamespace(name=name, address="01:02:03:04:05:06", rssi=-61)
    d = device.NeewerLightDevice(ble, **kwargs)
    client = Client()
    d._connection._client = client
    d._connection._adaptive_command_delay = 0
    return d, client


class DeviceTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.d, self.client = lamp()
        self.light = light.NeewerBLELight(self.d, SimpleNamespace(data={}))

    async def asyncTearDown(self):
        await self.d.close()

    async def test_retry_rebuilds_wake_for_stale_session(self):
        d, old = lamp(resolve=lambda: self.d._connection.ble_device)
        await d.turn_on(50)
        old.failure = len(old.frames)
        new = Client()
        with (
            patch.object(connection, "establish_connection", return_value=new) as retry,
            self.assertLogs(connection.__name__),
        ):
            self.assertTrue(await d.set_brightness(72))
            retry.assert_awaited_once()
        self.assertEqual([frame[1] for frame in new.frames], [0x81, 0x87])
        self.assertEqual(d.brightness, 72)
        self.assertEqual(d.connection_health["stale_retries"], 1)
        await d.close()

    async def test_never_retry_partial_or_fx_commands(self):
        for fx in (False, True):
            d, client = lamp(resolve=lambda: self.d._connection.ble_device)
            client.failure = 0 if fx else 1
            with (
                patch.object(connection, "establish_connection") as retry,
                self.assertLogs(connection.__name__),
            ):
                self.assertFalse(await (d.set_effect("Party") if fx else d.turn_on(50)))
                retry.assert_not_awaited()
            self.assertIsNone(d.is_on)
            await d.close()

    async def test_connection_deadline(self):
        async def block(*args, **kwargs):
            await asyncio.Event().wait()

        await self.d.disconnect()
        with (
            patch.object(connection, "CONNECT_TIMEOUT", 0.02),
            patch.object(connection, "establish_connection", side_effect=block),
        ):
            self.assertFalse(await asyncio.wait_for(self.d.connect(), 0.4))
            self.assertEqual(self.d.last_connection_error, "timeout")

    async def test_availability_while_idle(self):
        self.d.set_presence(False)
        self.assertTrue(self.d.available)
        await self.d.disconnect()
        self.assertTrue(self.d.available)
        self.d._cancel_grace()
        self.assertFalse(self.d.available)
        self.d.set_presence(True)
        self.assertTrue(self.d.available)

    async def test_fades_and_restore_after_off(self):
        await self.d.turn_on(20, 3000)
        self.client.frames.clear()
        await self.light.async_turn_on(
            transition=0.24, brightness=204, color_temp_kelvin=5500
        )
        frames = self.client.frames
        self.assertGreaterEqual(len(frames), 2)
        self.assertEqual([f[3] for f in frames], sorted(f[3] for f in frames))
        self.assertEqual((self.d.brightness, self.d.color_temp_kelvin), (80, 5500))
        await self.light.async_turn_off(transition=0.05)
        self.assertFalse(self.d.is_on)
        self.assertEqual(self.d.brightness, 80)
        await self.light.async_turn_on(transition=0.05)
        self.assertEqual(self.client.frames[-2][3], 1)
        self.assertEqual(self.client.frames[-1][3], 80)

    async def test_unknown_fade_off_never_lights_lamp(self):
        await self.light.async_turn_off(transition=5)
        self.assertEqual([f[1] for f in self.client.frames], [0x81])

    async def test_new_action_interrupts_fade(self):
        fade = asyncio.create_task(self.d.transition(90, 80))
        await self.client.ready.wait()
        await asyncio.wait_for(self.d.set_rgb(80, 30, 60), timeout=0.5)
        self.assertTrue(await asyncio.wait_for(fade, 0.5))
        self.assertEqual((self.d.brightness, self.d.color_mode), (60, "hs"))
        self.assertIsNone(self.d._stop_fade)

    async def test_identify_restores_output_and_refuses_unknown(self):
        self.assertFalse(await self.d.identify())
        await self.d.set_rgb(250, 70, 80)
        original = self.d.saved_settings()
        with patch.object(asyncio, "sleep"):
            self.assertTrue(await self.d.identify())
            self.assertEqual(self.d.saved_settings(), original)
            self.assertTrue(self.d.is_on)
            await self.d.turn_off()
            self.assertTrue(await self.d.identify())
            self.assertFalse(self.d.is_on)
            self.assertEqual(self.d.saved_settings(), original)
            await self.d.set_effect("Party")
            self.assertFalse(await self.d.identify())

    async def test_recall_full_preset_in_one_write(self):
        await self.d.set_green_magenta(17)
        await self.d.set_effect_speed(8)
        await self.d.set_effect_strength(4)
        await self.d.set_effect("Explosion", 48)
        settings = self.d.saved_settings()
        await self.d.set_color_temp(4400)
        await self.d.set_green_magenta(0)
        await self.d.set_effect_strength(6)
        steady = self.d.saved_settings()
        self.client.frames.clear()
        self.assertTrue(await self.d.apply_preset(settings))
        self.assertEqual(len(self.client.frames), 1)
        self.assertEqual(self.d.saved_settings(), settings)
        self.assertTrue(await self.d.apply_preset(steady))
        self.assertEqual(self.d.saved_settings(), steady)
        self.assertIsNone(self.d.effect)
        self.assertFalse(await self.d.apply_preset({}))

    async def test_refresh_reuses_session_and_ignores_backoff(self):
        self.d._poll_backoff_until = float("inf")
        with (
            patch.object(self.d, "async_get_power_status", return_value=True),
            patch.object(
                self.d,
                "async_get_channel_status",
                return_value={
                    "state": {"mode": "cct", "brightness": 53, "color_temp": 4300}
                },
            ),
            patch.object(connection, "establish_connection") as make,
        ):
            self.assertTrue(await self.d.refresh_state())
            make.assert_not_called()
        self.assertTrue(self.client.is_connected)
        self.assertEqual((self.d.brightness, self.d.color_temp_kelvin), (53, 4300))
        self.assertFalse(self.client.frames)

    async def test_preserve_state_and_error_on_failed_write(self):
        await self.light.async_turn_on(brightness=255)
        self.client.failure = len(self.client.frames)
        with (
            self.assertLogs(connection.__name__, "ERROR"),
            self.assertRaisesRegex(HomeAssistantError, "simulated failure"),
        ):
            await self.light.async_turn_on(brightness=51, hs_color=(120, 75))
        self.assertEqual(self.d.brightness, 100)
        self.assertEqual(self.d.color_mode, "cct")
        self.assertEqual(self.d.last_connection_error, "simulated failure")
        self.assertFalse(self.d.is_connected)

    async def test_partial_sequence_is_uncertain(self):
        for failure in range(3):
            with (
                self.subTest(failure=failure),
                self.assertLogs(connection.__name__, "ERROR"),
            ):
                d, client = lamp("NEEWER-GL1 PRO")
                client.failure = failure
                self.assertFalse(await d.turn_on(50, 5500))
                self.assertIsNone(d.is_on)
                self.assertEqual(d.brightness, 100)
                self.assertEqual(d.color_temp_kelvin, 2900)

    async def test_brightness_extremes_and_resume(self):
        await self.light.async_turn_on(brightness=255)
        self.assertEqual(self.light.brightness, 255)
        await self.light.async_turn_on(brightness=1)
        self.assertEqual(self.d.brightness, 1)
        self.assertTrue(self.d.is_on)
        await self.light.async_turn_on(brightness=0)
        self.assertFalse(self.d.is_on)
        await self.light.async_turn_on()
        self.assertEqual(self.client.frames[-1][3], 1)

    async def test_brightness_preserves_mode(self):
        await self.d.set_rgb(250, 70, 80)
        await self.d.set_brightness(34)
        self.assertEqual(self.client.frames[-1][1], 0x86)
        await self.d.set_effect("Party")
        await self.d.set_brightness(65)
        self.assertEqual(self.client.frames[-1][1], 0x8B)
        self.assertEqual(self.d.effect, "Party")

    async def test_infinity_tuning_and_steady_mode(self):
        d, c = lamp("NEEWER-CB100C")
        await d.set_rgb(250, 70, 80)
        await d.set_effect("Lightning")
        self.assertEqual([frame[1] for frame in c.frames[-3:]], [0x8D, 0x8D, 0x91])
        c.frames.clear()
        await d.set_brightness(44)
        await d.set_effect_speed(3)
        self.assertEqual([frame[1] for frame in c.frames], [0x91, 0x91])
        d.restart_fx = True
        await d.set_brightness(45)
        self.assertEqual([frame[1] for frame in c.frames[-3:]], [0x8D, 0x8D, 0x91])
        self.assertTrue(await d.set_effect("off"))
        self.assertEqual(c.frames[-1][1], 0x8F)
        self.assertIsNone(d.effect)
        self.assertTrue(d.is_on)
        await d.close()

    async def test_white_effects(self):
        for model in ("NEEWER-MS150B", "NW-20220014"):
            d, client = lamp(model)
            self.assertIn("Lightning", d.effect_list)
            self.assertNotIn("HUE Loop", d.effect_list)
            self.assertFalse(await d.set_effect("Party"))
            self.assertFalse(client.frames)
            if model == "NW-20220014":
                self.assertEqual(len(d.effect_list), 13)  # 12 plus off
                self.assertTrue(d.supports_effect_tuning)
                self.assertFalse(d.supports_green_magenta)
            await d.close()

    async def test_notify_sibling_and_stage_while_off(self):
        await self.d.turn_off()
        events = []
        self.d.add_update_callback(lambda: events.append(self.d.color_temp_kelvin))
        await self.d.set_color_temp(5600)
        self.assertEqual(len(self.client.frames), 1)
        await self.light.async_turn_on(color_temp_kelvin=4500)
        self.assertEqual(events, [5600, 4500])

    async def test_queued_slider_burst(self):
        await self.d.turn_on()
        self.client.frames.clear()
        self.client.gate.clear()
        tasks = [
            asyncio.create_task(self.d.set_brightness(i)) for i in range(10, 100, 10)
        ]
        await asyncio.sleep(0)
        self.client.gate.set()
        self.assertTrue(all(await asyncio.gather(*tasks)))
        self.assertEqual([frame[3] for frame in self.client.frames], [10, 90])
        self.assertEqual(self.d.brightness, 90)

    async def test_merged_failure_does_not_commit_intermediate_value(self):
        self.client.failure = 0
        async with self.d._actions:
            calls = [asyncio.create_task(self.d.set_brightness(i)) for i in (20, 70)]
            await asyncio.sleep(0)
        with self.assertLogs(connection.__name__, "ERROR"):
            self.assertEqual(await asyncio.gather(*calls), [False, False])
        self.assertEqual(self.d.brightness, 100)

    async def test_temperature_and_brightness_merge(self):
        await self.d.turn_on()
        self.client.frames.clear()
        async with self.d._actions:
            calls = [
                asyncio.create_task(self.d.set_brightness(20)),
                asyncio.create_task(self.d.turn_on(color_temp_kelvin=5600)),
                asyncio.create_task(self.d.set_brightness(70)),
            ]
            await asyncio.sleep(0)
        self.assertTrue(all(await asyncio.gather(*calls)))
        self.assertEqual(len(self.client.frames), 1)
        self.assertEqual(self.client.frames[0][3:5], bytes([70, 56]))

    async def test_wake_decided_after_off(self):
        await self.d.turn_on()
        self.client.frames.clear()
        self.client.gate.clear()
        off = asyncio.create_task(self.d.turn_off())
        on = asyncio.create_task(self.d.set_brightness(50))
        await asyncio.sleep(0)
        self.client.gate.set()
        await asyncio.gather(off, on)
        self.assertEqual([f[1] for f in self.client.frames], [0x81, 0x81, 0x87])
        self.assertTrue(self.d.is_on)

    async def test_user_command_interrupts_stale_sync(self):
        for old_response in (True, False):
            with self.subTest(old_response=old_response):
                d, c = lamp()
                sync = asyncio.create_task(d.async_sync_state_after_connect())
                await c.ready.wait()
                callback = c.receive
                if old_response:
                    callback(0, bytearray([0x78, 2, 1, 2]))
                await asyncio.wait_for(d.turn_on(70), timeout=0.4)
                self.assertFalse(await sync)
                callback(0, bytearray([0x78, 2, 1, 2]))
                self.assertTrue(d.is_on)
                self.assertFalse(c.subscribed)
                self.assertNotIn(0x84, [f[1] for f in c.frames])

    async def test_refresh_proxy_and_ignore_old_client_disconnect(self):
        proxy = SimpleNamespace(address=self.d.address)
        d, old = lamp(resolve=lambda: proxy)
        await d.disconnect()
        with patch.object(
            connection, "establish_connection", return_value=Client()
        ) as connect:
            self.assertTrue(await d.turn_on())
            self.assertIs(connect.call_args.args[1], proxy)
        d._connection._handle_disconnect(old)
        self.assertTrue(d.is_connected)
        self.assertEqual(d.last_connection_operation, "write")
        await d.close()

    async def test_pause_idle_and_close(self):
        await self.d.configure_connection(True, 0)
        with self.assertRaisesRegex(HomeAssistantError, "paused"):
            await self.light.async_turn_on()
        with (
            patch.object(connection, "establish_connection", return_value=Client()),
            patch.object(self.d, "async_sync_state_after_connect", return_value=True),
        ):
            await self.d.configure_connection(False, 0.01)
            self.assertTrue(self.d.is_connected)
            await asyncio.sleep(0.05)
            self.assertFalse(self.d.is_connected)
            await self.d.close()
            self.assertFalse(await self.d.turn_on())

    async def test_soft_off_retains_brightness_when_power_still_on(self):
        d, client = lamp(power_off_with_brightness_zero=True)
        await d.turn_on(63, 5600)
        await d.turn_off()
        self.assertEqual(client.frames[-1][3], 0)
        self.assertFalse(d.is_on)
        d._apply_power_status(True)
        self.assertFalse(d.is_on)
        d._apply_synced_state({"mode": "cct", "brightness": 0})
        await d.turn_on()
        self.assertTrue(d.is_on)
        self.assertEqual(client.frames[-1][3], 63)

    async def test_live_status_wins_over_restored_settings(self):
        self.d.restore_settings({"brightness": 36, "color_temp": 4100})
        self.assertEqual(self.d.brightness, 36)
        self.assertIsNone(self.d.is_on)
        write = self.client.write_gatt_char

        async def respond(uuid, data, response):
            await write(uuid, data, response)
            if data[1] == 0x85:
                self.client.receive(0, bytearray([0x78, 2, 1, 1]))
            else:
                self.client.receive(0, bytearray([0x78, 0x87, 3, 80, 54, 49]))

        self.client.write_gatt_char = respond
        self.assertTrue(await self.d.async_sync_state_after_connect())
        self.d.restore_settings({"brightness": 23})
        self.assertTrue(self.d.is_on)
        self.assertEqual(self.d.brightness, 80)
        self.assertEqual(self.d.color_temp_kelvin, 5400)
        self.assertEqual(self.d.green_magenta, -1)

    async def test_reconnect_after_adapter_disappears(self):
        d, client = lamp(resolve=lambda: None)
        await d.disconnect()
        with self.assertLogs(connection.__name__, "ERROR"):
            self.assertFalse(await d.set_brightness(21))
        self.assertEqual(d.brightness, 100)
        self.assertIn("adapter", d.last_connection_error)
        self.assertFalse(client.frames)

    async def test_cancelled_write_releases_connection(self):
        self.client.gate.clear()
        task = asyncio.create_task(self.d.turn_on(50))
        await self.client.ready.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(self.d.is_connected)
        self.assertIsNone(self.d.is_on)
        self.assertEqual(self.d.brightness, 100)

    async def test_diagnostics_drop_sensitive_frame_and_failure(self):
        d, client = lamp("NW-20220051&FFFFFFFF")
        await d.turn_on(80, 5600)
        self.assertIn(bytes([1, 2, 3, 4, 5, 6]), client.frames[-1])
        d._connection._last_error = "Failed connection to 01:02:03:04:05:06"
        report = str(d.diagnostic_dump())
        for data in (d.address, d.name, "1, 2, 3, 4, 5, 6", "Failed connection"):
            self.assertNotIn(data, report)

    async def test_interrupted_sync_on_unload(self):
        await self.d.disconnect()
        client = Client()
        with patch.object(connection, "establish_connection", return_value=client):
            task = asyncio.create_task(self.d.connect())
            await client.ready.wait()
            await asyncio.wait_for(self.d.close(), 0.4)
            await task
        self.assertFalse(client.subscribed)
        self.assertFalse(client.is_connected)
