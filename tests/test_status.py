"""Simulate direct and addressed reads on the same connection as light control."""

import asyncio
import json
import unittest
from importlib.util import find_spec
from unittest.mock import patch

if find_spec("homeassistant") is None:
    raise unittest.SkipTest("Install requirements-test.txt for Home Assistant tests")

from test_device import lamp

from custom_components.neewer_ble import device
from custom_components.neewer_ble.protocol import add_checksum


def frame(opcode, *payload):
    return bytes(add_checksum([0x78, opcode, len(payload), *payload]))


MAC = (1, 2, 3, 4, 5, 6)
ON = frame(4, *MAC, 2, 1)
OFF = frame(4, *MAC, 1, 2)
DIRECT = frame(2, 1)
CCT = frame(0x87, 47, 42, 51)


class StatusTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.d, self.client = lamp("NW-20220051&FFFFFFFF")
        self.addAsyncCleanup(self.d.close)
        self.replies = {}
        write = self.client.write_gatt_char

        async def respond(uuid, data, response):
            await write(uuid, data, response)
            for reply in self.replies.get(data[1], []):
                self.client.receive(0, bytearray(reply))

        self.client.write_gatt_char = respond
        self.enterContext(patch.object(device, "CONNECT_STATE_SYNC_TIMEOUT", 0.02))

    def opcodes(self):
        return [f[1] for f in self.client.frames]

    async def test_warm_benchmark_separates_read_stages_from_real_writes(self):
        self.replies[0x8E] = [OFF]
        report = await self.d.async_benchmark()
        self.assertEqual(self.opcodes(), [0x8E])
        self.assertEqual(report["connection_start"], "warm")
        self.assertIs(report["power_status"], False)
        self.assertIsNone(self.d.is_on)
        self.assertIsNone(report["control_writes"]["timing"])
        self.assertEqual(report["control_writes"]["successes"], 0)
        (attempt,) = report["power_attempts"]
        self.assertEqual(attempt["mode_code"], 1)
        for field in ("subscribe_ms", "request_write_ms", "reply_wait_ms"):
            self.assertGreaterEqual(attempt[field], 0)
        await self.d.turn_on(45)
        after = await self.d.async_benchmark()
        self.assertEqual(after["control_writes"]["successes"], 1)
        self.assertEqual(after["control_writes"]["timing"]["count"], 1)
        self.assertNotIn("write", report["connection"]["timing_stats"])
        self.assertTrue(self.d.is_on)
        self.assertEqual(self.d.brightness, 45)

    async def test_user_action_preempts_benchmark_without_backoff(self):
        task = asyncio.create_task(self.d.async_benchmark())
        await self.client.ready.wait()
        await asyncio.wait_for(self.d.turn_on(50), 0.4)
        report = await task
        self.assertEqual(report["recommendations"], ["interrupted"])
        self.assertEqual(report["adaptive"]["poll_failures"], 0)
        self.assertTrue(self.d.is_on)

    async def test_only_matching_power_and_channel_notifications_sync(self):
        self.replies[0x8E] = [
            DIRECT,
            frame(4, *reversed(MAC), 2, 1),
            OFF[:-1] + b"\x00",
            ON[:5],
            ON[5:],
        ]
        self.replies[0x84] = [OFF, DIRECT, frame(5, *MAC, 55), CCT]
        self.assertTrue(await self.d.refresh_state())
        self.assertTrue(self.d.is_on)
        self.assertEqual(self.d.brightness, 47)
        self.assertEqual(self.d.color_temp_kelvin, 4200)
        self.assertEqual(self.opcodes(), [0x8E, 0x84])
        self.assertEqual(self.d.adaptive_performance["power_protocol"], "infinity")
        self.assertFalse(self.client.subscribed)
        self.replies[0x8E] = [OFF]
        self.replies[0x84] = []
        self.assertTrue(await self.d.refresh_state())
        self.assertFalse(self.d.is_on)
        self.assertEqual(self.d.brightness, 47)

    async def test_cache_fallback_recovers_without_changing_writes(self):
        self.replies[0x85] = [DIRECT]
        self.assertTrue(await self.d.async_get_power_status(0.02))
        self.assertTrue(await self.d.async_get_power_status(0.02))
        self.assertEqual(self.opcodes(), [0x8E, 0x85, 0x85])
        self.assertEqual(self.d.adaptive_performance["power_protocol"], "standard")
        await self.d.turn_on(35)
        self.assertEqual(self.opcodes()[-2:], [0x8D, 0x90])
        self.replies = {0x8E: [OFF]}
        self.assertIs(await self.d.async_get_power_status(0.02), False)
        self.assertEqual(self.opcodes()[-2:], [0x85, 0x8E])
        self.assertEqual(self.d.adaptive_performance["power_protocol"], "infinity")

    async def test_missing_address_only_uses_standard(self):
        with patch.object(self.d, "_prepare_mac", return_value=False):
            self.replies[0x85] = [DIRECT]
            self.assertTrue(await self.d.async_get_power_status(0.02))
            self.assertEqual(self.opcodes(), [0x85])

    async def test_unanswered_reads_suspend_independently_and_recover(self):
        self.replies[0x8E] = [ON]
        for _ in range(3):
            self.assertTrue(await self.d.async_sync_state_after_connect())
        self.assertEqual(self.opcodes(), [0x8E, 0x84, 0x8E, 0x84, 0x8E])
        self.assertEqual(
            self.d.adaptive_performance["suspended_auto_reads"], ["channel"]
        )
        self.replies[0x84] = [CCT]
        self.assertTrue(await self.d.refresh_state())
        self.assertEqual(self.d.brightness, 47)
        self.assertEqual(self.d.adaptive_performance["suspended_auto_reads"], [])

    async def test_no_readback_skips_automatic_work_but_manual_retry_is_available(self):
        for _ in range(3):
            self.assertFalse(await self.d.async_sync_state_after_connect())
        self.assertEqual(self.opcodes(), [0x8E, 0x85, 0x84] * 2)
        self.assertIsNone(self.d.is_on)
        self.assertTrue(await self.d.turn_on(55))
        self.replies = {0x8E: [ON], 0x84: [CCT]}
        self.assertTrue(await self.d.refresh_state())
        self.assertEqual(self.d.brightness, 47)

    async def test_write_interrupts_read_without_fallback_or_false_miss(self):
        task = asyncio.create_task(self.d.refresh_state())
        await self.client.ready.wait()
        await self.d.turn_on(55)
        self.assertFalse(await task)
        self.assertEqual(self.opcodes(), [0x8E, 0x8D, 0x90])
        self.assertEqual(self.d.adaptive_performance["poll_failures"], 0)
        self.assertFalse(self.client.subscribed)

    async def test_bad_reply_diagnostics_redacted(self):
        self.replies[0x8E] = [frame(4, *reversed(MAC), 2, 1)]
        self.assertIsNone(await self.d.async_get_power_status(0.02))
        dump = self.d.diagnostic_dump()
        trace, fallback = dump["power_attempts"]
        self.assertEqual(trace["rejected"], "different_device")
        self.assertEqual(trace["reply_length"], len(ON))
        self.assertEqual(trace["reply_opcode"], 4)
        self.assertEqual(fallback["stage"], "reply")
        self.assertEqual(fallback["notifications"], 0)
        self.assertNotIn(self.d.address, json.dumps(dump))
        self.assertNotIn("1, 2, 3, 4, 5, 6", json.dumps(dump))

    async def test_transport_timeout_does_not_trigger_protocol_fallback(self):
        async def hang(*args, **kwargs):
            await asyncio.Event().wait()

        for func, stage in (
            ("start_notify", "subscribe"),
            ("write_gatt_char", "write"),
        ):
            with patch.object(self.client, func, side_effect=hang):
                self.assertIsNone(await self.d.async_get_power_status(0.02))
                attempts = self.d.diagnostic_dump()["power_attempts"]
                self.assertEqual(len(attempts), 1)
                self.assertEqual(attempts[0]["stage"], stage)
                self.assertFalse(self.client.subscribed)
        self.assertEqual(self.d.adaptive_performance["suspended_auto_reads"], [])
