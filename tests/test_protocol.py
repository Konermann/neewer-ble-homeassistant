"""Unit tests for Neewer BLE protocol helpers."""

from __future__ import annotations

import importlib.util
import sys
import types
import unittest
from pathlib import Path

COMPONENT_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "neewer_ble"
PACKAGE_NAME = "neewer_ble"


def load_component_module(name: str):
    """Load one integration module without importing Home Assistant platforms."""
    package = sys.modules.setdefault(PACKAGE_NAME, types.ModuleType(PACKAGE_NAME))
    package.__path__ = [str(COMPONENT_DIR)]

    full_name = f"{PACKAGE_NAME}.{name}"
    if full_name in sys.modules:
        return sys.modules[full_name]

    spec = importlib.util.spec_from_file_location(
        full_name,
        COMPONENT_DIR / f"{name}.py",
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[full_name] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


const = load_component_module("const")
models = load_component_module("models")
performance = load_component_module("performance")
protocol = load_component_module("protocol")


class NeewerProtocolTest(unittest.TestCase):
    """Verify generated Neewer BLE command bytes."""

    def test_addressed_power_read(self):
        mac = [1, 2, 3, 4, 5, 6]
        p = protocol.NeewerProtocol(models.detect_model("NW-20220051"), lambda: mac)
        query = p.build_infinity_state_query()
        self.assertEqual(query, [0x78, 0x8E, 7, *mac, 0x85, 0xA7])
        for mode, flag, expected in ((2, 1, True), (1, 0, False), (1, 2, False)):
            reply = bytes(protocol.add_checksum([0x78, 4, 8, *mac, mode, flag]))
            self.assertIs(protocol.parse_power_reply(query, reply), expected)
            self.assertIsNone(
                protocol.parse_power_reply(const.CMD_GET_POWER_STATUS, reply)
            )
            self.assertIsNone(protocol.parse_power_reply(query, reply[:-1]))
            self.assertIsNone(protocol.parse_power_reply(query, reply + b"\x00"))
            self.assertIsNone(
                protocol.parse_power_reply(query, bytes([*reply[:-1], reply[-1] ^ 1]))
            )
        for payload in ([*mac, 1], [*mac, 1, 3], [*mac[::-1], 0, 1]):
            reply = bytes(protocol.add_checksum([0x78, 4, len(payload), *payload]))
            self.assertIsNone(protocol.parse_power_reply(query, reply))

    def test_direct_power_compatibility(self):
        query = const.CMD_GET_POWER_STATUS
        self.assertIs(
            protocol.parse_power_reply(query, bytes.fromhex("78 02 01 00 7b")), False
        )
        self.assertIs(
            protocol.parse_power_reply(query, bytes.fromhex("78 02 01 01")), True
        )
        for frame in (
            "78 02 01 01 00",
            "78 02 00 01",
            "78 01 01 01",
            "78 02",
            "78 02 01 ff",
        ):
            self.assertIsNone(protocol.parse_power_reply(query, bytes.fromhex(frame)))

    def test_specific_model_aliases(self):
        for code, model in models.SUPPORTED_MODELS.items():
            for name in (f"NW-{code}&FFFFFFFF", f"NEEWER-{model.name}"):
                with self.subTest(name=name):
                    self.assertEqual(models.detect_model(name), model)
        self.assertEqual(models.detect_model("NEEWER-RGB"), models.UNKNOWN_MODEL)
        self.assertTrue(models.detect_model("NEEWER-GL1 Pro").cct_only)
        self.assertEqual(models.detect_model("NW-20220001").light_type, 1)

    def test_advertised_profiles_and_discovery(self):
        import fnmatch
        import json

        matchers = json.loads((COMPONENT_DIR / "manifest.json").read_text())[
            "bluetooth"
        ]
        for advertised, name, protocol_type in [
            ("NW-20250031&1234", "MS150C", 1),
            ("NW-20200015&1234", "RGB1", 1),
            ("NW-20220014&1234", "CB60B", 0),
            ("NW-20220016&1234", "PL60C", 1),
            ("NW-20240075&1234", "AP150C", 1),
            ("NEEWER-RGB168", "RGB168", 2),
            ("NEEWER-SNL-1320", "SNL-1320", 0),
            ("MS150B-123456", "MS150B", 1),
        ]:
            with self.subTest(advertised):
                self.assertTrue(models.is_neewer_device(advertised))
                self.assertTrue(
                    any(
                        fnmatch.fnmatchcase(advertised, m["local_name"])
                        for m in matchers
                    )
                )
                detected = models.detect_model(advertised)
                self.assertEqual(
                    (detected.name, detected.light_type), (name, protocol_type)
                )
        for name in ("NEEWER-RGB169", "NW-202000151", "NW-999&RGB1"):
            self.assertEqual(models.detect_model(name), models.UNKNOWN_MODEL)

    def test_cb60b_uses_independent_scene_and_white_formats(self):
        p = protocol.NeewerProtocol(models.detect_model("NW-20220014"), list)
        self.assertEqual(p.build_cct_command(60, 2700)[:-1], [0x78, 0x87, 2, 60, 27])
        scene = p.build_effect_commands(17, 60, 2700, 0, 0, strength=4)[0]
        self.assertEqual(scene[:-1], [0x78, 0x8B, 5, 16, 60, 0, 5, 4])
        self.assertEqual(p.parse_state_payload(scene)["effect_strength"], 4)

    def test_all_representable_temperatures(self):
        for model in models.SUPPORTED_MODELS.values():
            p = protocol.NeewerProtocol(model, lambda: [0] * 6)
            low, high = model.cct_range
            self.assertEqual(p.normalize_kelvin(low - 100), low)
            self.assertEqual(p.normalize_kelvin(high + 100), high)
            self.assertEqual(p.normalize_kelvin(low + 50), low + 100)
            for k in range(low, high + 1, 100):
                with self.subTest(model=model.name, kelvin=k):
                    cmd = p.build_cct_command(60, k)
                    self.assertEqual(cmd[11 if model.light_type == 1 else 4], k // 100)
                    self.assertEqual(p.build_temp_only_command(k)[3], k // 100)
                    self.assertEqual(p.normalize_kelvin(k), k)

    def test_tl97c_hybrid(self):
        model = models.model_from_options(
            "Unknown", {const.CONF_MODEL_OVERRIDE: "TL97C"}
        )
        self.assertEqual(model, models.detect_model("NEEWER-TL97C"))
        self.assertEqual(
            models.default_color_temp_for_options("NEEWER-TL97C", {}), 2500
        )
        self.assertTrue(model.rgb)
        p = protocol.NeewerProtocol(model, list)
        self.assertEqual(
            p.build_cct_command(60, 8500, -20), [120, 135, 3, 60, 85, 30, 177]
        )
        self.assertEqual(
            p.build_hsi_command(300, 90, 75)[:-1], [120, 134, 4, 44, 1, 90, 75]
        )
        self.assertEqual(p.build_effect_commands(1, 60, 5500, 0, 0)[0][1], 0x8B)

    def test_extended_scene_round_trip(self):
        for code in ("TL97C", "20220051"):
            p = protocol.NeewerProtocol(
                models.SUPPORTED_MODELS[code], lambda: [139, 2, 3, 4, 5, 6]
            )
            for effect in range(1, 19):
                with self.subTest(model=code, effect=effect):
                    frame = p.build_effect_commands(effect, 60, 5500, 300, 90, 0, 3, 4)[
                        -1
                    ]
                    state = p.parse_state_payload(frame)
                    self.assertEqual(state["effect_id"], effect)
                    self.assertEqual(state["brightness"], 60)
                    self.assertEqual(state["effect_speed"], 3)
                    self.assertIn(state.get("effect_strength"), (None, 4))

    def test_infinity_standby(self):
        p = protocol.NeewerProtocol(
            models.SUPPORTED_MODELS["20220051"], lambda: [1] * 6
        )
        self.assertEqual(p.build_power_command(False)[-3:-1], [0x81, 2])

    def test_checksum_wraps_to_single_byte(self) -> None:
        """Checksum is the low byte of the command sum."""
        self.assertEqual(protocol.calculate_checksum([0x78, 0x81, 0x01, 0x02]), 0xFC)

    def test_standard_power_off_command(self) -> None:
        """Standard protocol sends the known power-off payload."""
        model = models.ModelInfo("Test", False, (2700, 6500), False, 0)
        neewer_protocol = protocol.NeewerProtocol(model, lambda: [1, 2, 3, 4, 5, 6])

        self.assertEqual(
            neewer_protocol.build_power_command(False),
            [0x78, 0x81, 0x01, 0x02, 0xFC],
        )

    def test_infinity_cct_maps_full_kelvin_range(self) -> None:
        """Infinity CCT commands use model Kelvin limits for protocol temperature."""
        model = models.ModelInfo("MS150B", False, (2700, 6500), False, 1)
        neewer_protocol = protocol.NeewerProtocol(model, lambda: [1, 2, 3, 4, 5, 6])

        warm = neewer_protocol.build_cct_command(50, 2700)
        cool = neewer_protocol.build_cct_command(50, 6500)

        self.assertEqual(warm[11], 27)
        self.assertEqual(cool[11], 65)

    def test_cct_command_uses_green_magenta_compensation(self) -> None:
        """CCT commands include G/M compensation on capable protocols."""
        model = models.ModelInfo("CB100C", True, (2700, 6500), False, 1)
        neewer_protocol = protocol.NeewerProtocol(model, lambda: [1, 2, 3, 4, 5, 6])

        command = neewer_protocol.build_cct_command(
            50,
            2700,
            green_magenta=-10,
        )

        self.assertEqual(command[12], 40)

    def test_standard_effect_command_uses_classic_scene_layout(self) -> None:
        """Classic lights put brightness before the converted effect id."""
        model = models.ModelInfo("Test", True, (3200, 5600), False, 0)
        neewer_protocol = protocol.NeewerProtocol(model, lambda: [1, 2, 3, 4, 5, 6])

        self.assertEqual(
            neewer_protocol.build_effect_commands(21, 50, 0, 240, 100),
            [[0x78, 0x88, 0x02, 50, 1, 0x35]],
        )

    def test_infinity_effect_command_wraps_scene_payload(self) -> None:
        """Infinity lights wrap FX payloads with MAC and scene mode bytes."""
        model = models.ModelInfo("CB100C", True, (2700, 6500), False, 1)
        neewer_protocol = protocol.NeewerProtocol(model, lambda: [1, 2, 3, 4, 5, 6])

        commands = neewer_protocol.build_effect_commands(
            6,
            50,
            2700,
            240,
            100,
        )

        self.assertEqual(len(commands), 3)
        self.assertEqual(commands[0][:3], [0x78, 0x8D, 0x08])
        self.assertEqual(commands[1][:3], [0x78, 0x8D, 0x08])
        self.assertEqual(
            commands[2][:12],
            [0x78, 0x91, 12, 1, 2, 3, 4, 5, 6, 0x8B, 6, 50],
        )
        self.assertEqual(commands[2][12:15], [27, 50, 5])

    def test_infinity_effect_command_uses_tuning_parameters(self) -> None:
        """Extended FX payloads include CCT G/M, speed, and strength values."""
        model = models.ModelInfo("CB100C", True, (2700, 6500), False, 1)
        neewer_protocol = protocol.NeewerProtocol(model, lambda: [1, 2, 3, 4, 5, 6])

        commands = neewer_protocol.build_effect_commands(
            4,
            80,
            2700,
            240,
            100,
            green_magenta=-5,
            speed=7,
            strength=3,
        )

        self.assertEqual(commands[2][11:16], [80, 27, 45, 7, 3])

    def test_parse_cct_state_payload(self) -> None:
        """CCT status payloads update brightness and color temperature."""
        model = models.ModelInfo("CB100C", True, (2700, 6500), False, 1)
        neewer_protocol = protocol.NeewerProtocol(model, lambda: [1, 2, 3, 4, 5, 6])

        state = neewer_protocol.parse_state_payload(
            [0x78, 0x87, 0x02, 50, 27, 50],
        )

        self.assertEqual(
            state,
            {
                "mode": "cct",
                "brightness": 50,
                "color_temp": 2700,
                "green_magenta": 0,
            },
        )

    def test_parse_hs_state_payload(self) -> None:
        """HSI status payloads update hue, saturation, and brightness."""
        model = models.ModelInfo("CB100C", True, (2700, 6500), False, 1)
        neewer_protocol = protocol.NeewerProtocol(model, lambda: [1, 2, 3, 4, 5, 6])

        state = neewer_protocol.parse_state_payload(
            [0x78, 0x86, 0x04, 240, 0, 80, 50],
        )

        self.assertEqual(
            state,
            {
                "mode": "hs",
                "hue": 240,
                "saturation": 80,
                "brightness": 50,
            },
        )

    def test_parse_embedded_channel_status_payload(self) -> None:
        """Channel status responses can contain an embedded state command."""
        model = models.ModelInfo("CB100C", True, (2700, 6500), False, 1)
        neewer_protocol = protocol.NeewerProtocol(model, lambda: [1, 2, 3, 4, 5, 6])

        frame = bytes([0x78, 0x01, 0x00, 0x87, 0x02, 75, 65, 50])
        self.assertIsNone(
            protocol.status_reply_error(const.CMD_GET_CHANNEL_STATUS, frame)
        )
        state = neewer_protocol.parse_state_payload(frame)

        self.assertEqual(
            state,
            {
                "mode": "cct",
                "brightness": 75,
                "color_temp": 6500,
                "green_magenta": 0,
            },
        )

    def test_model_options_override_capabilities(self) -> None:
        """Options can override detected model parameters."""
        model = models.model_from_options(
            "Unknown",
            {
                const.CONF_MODEL_OVERRIDE: "20220035",
                const.CONF_CCT_MIN_KELVIN: 2600,
                const.CONF_CCT_MAX_KELVIN: 7000,
                const.CONF_SUPPORTS_RGB: True,
                const.CONF_CCT_ONLY: True,
                const.CONF_LIGHT_TYPE: 2,
            },
        )

        self.assertEqual(model.name, "MS150B")
        self.assertTrue(model.rgb)
        self.assertEqual(model.cct_range, (2600, 7000))
        self.assertTrue(model.cct_only)
        self.assertEqual(model.light_type, 2)

    def test_default_color_temp_uses_model_minimum(self) -> None:
        """The implicit default CCT is the warmest supported model value."""
        self.assertEqual(
            models.default_color_temp_for_options("NW-20220051&FFFFFFFF", {}),
            2700,
        )

    def test_default_color_temp_uses_overridden_minimum(self) -> None:
        """The implicit default follows configured CCT range overrides."""
        self.assertEqual(
            models.default_color_temp_for_options(
                "NW-20220051&FFFFFFFF",
                {const.CONF_CCT_MIN_KELVIN: 2600},
            ),
            2600,
        )

    def test_default_color_temp_allows_explicit_override(self) -> None:
        """A configured default CCT still wins over the implicit model minimum."""
        self.assertEqual(
            models.default_color_temp_for_options(
                "NW-20220051&FFFFFFFF",
                {const.CONF_DEFAULT_COLOR_TEMP: 3200},
            ),
            3200,
        )

    def test_friendly_name_uses_detected_model_name(self) -> None:
        """Discovered devices get a user-facing model name."""
        self.assertEqual(
            models.friendly_name("NW-20220051&FFFFFFFF"),
            "Neewer CB100C",
        )
        self.assertEqual(
            models.detect_model("Neewer CB100C").name,
            "CB100C",
        )


class NeewerPerformanceTest(unittest.TestCase):
    """Verify adaptive BLE performance helper behavior."""

    def test_command_delay_tracks_signal_quality(self) -> None:
        """Weak RSSI gets safer command spacing than strong RSSI."""
        self.assertEqual(performance.command_delay_for_rssi(-65), 0.02)
        self.assertEqual(performance.command_delay_for_rssi(-88), 0.04)
        self.assertEqual(performance.command_delay_for_rssi(None), 0.05)

    def test_command_delay_moves_toward_signal_baseline(self) -> None:
        """Successful writes reduce delay while failures increase it."""
        self.assertEqual(performance.next_command_delay(0.06, -88, True), 0.055)
        self.assertEqual(performance.next_command_delay(0.04, -88, True), 0.04)
        self.assertEqual(performance.next_command_delay(0.04, -88, False), 0.06)

    def test_poll_backoff_starts_after_repeated_query_failures(self) -> None:
        """Polling backs off only after several consecutive misses."""
        self.assertEqual(performance.poll_backoff_seconds(2), 0)
        self.assertEqual(performance.poll_backoff_seconds(3), 30)
        self.assertEqual(performance.poll_backoff_seconds(4), 60)

    def test_query_timeout_accounts_for_weak_signal(self) -> None:
        """Weak links get a little more time without blocking indefinitely."""
        self.assertEqual(performance.query_timeout_for_failures(0, -70), 0.5)
        self.assertEqual(performance.query_timeout_for_failures(0, -88), 0.65)
        self.assertEqual(performance.query_timeout_for_failures(2, -88), 0.75)
        self.assertEqual(performance.query_timeout_for_failures(10, -88), 0.75)


if __name__ == "__main__":
    unittest.main()
