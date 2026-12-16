"""Neewer BLE protocol command builders."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .const import CMD_GET_CHANNEL_STATUS, CMD_GET_POWER_STATUS
from .models import ModelInfo

# Standard protocol command bytes
STD_POWER_CMD = 0x81
STD_BRI_CMD = 0x82
STD_TEMP_CMD = 0x83
STD_HSI_CMD = 0x86
STD_CCT_CMD = 0x87
STD_SCENE_CMD = 0x88

# Infinity protocol command bytes
INF_POWER_CMD = 0x8D
INF_STATE_QUERY = 0x8E
INF_HSI_CMD = 0x8F
INF_CCT_CMD = 0x90
INF_SCENE_CMD = 0x91
INF_SCENE_PAYLOAD_CMD = 0x8B

GM_NEUTRAL = 50
DEFAULT_SCENE_SPEED = 5
DEFAULT_SCENE_SPECIAL = 1
_STATE_MODE_BYTES = {
    STD_POWER_CMD,
    STD_HSI_CMD,
    STD_CCT_CMD,
    STD_SCENE_CMD,
    INF_SCENE_CMD,
    INF_SCENE_PAYLOAD_CMD,
}


def status_reply_error(command: list[int], frame: bytes) -> str | None:
    """Match a notification to the active read before waking its waiter."""
    if len(frame) < 4 or frame[0] != 0x78:
        return "invalid_header"
    opcode, size = frame[1:3]
    addressed = command[1] == INF_STATE_QUERY
    if addressed:
        if opcode != 0x04:
            return "unexpected_opcode"
        if size < 8 or len(frame) != size + 4:
            return "invalid_length"
        if frame[3:9] != bytes(command[3:9]):
            return "different_device"
    else:
        if command == CMD_GET_POWER_STATUS:
            if opcode != 0x02:
                return "unexpected_opcode"
        elif command != CMD_GET_CHANNEL_STATUS or (
            opcode != 0x01 and opcode not in _STATE_MODE_BYTES
        ):
            return "unexpected_opcode"
        # Older channel envelopes put a channel number in the length slot.
        if (
            opcode == 0x01
            and size == 0
            and len(frame) >= 5
            and (
                frame[3] in _STATE_MODE_BYTES
                or (frame[3] == 0x78 and frame[4] in _STATE_MODE_BYTES)
            )
        ):
            return None
        # Older direct notifications can omit the trailing checksum.
        if size < 1 or len(frame) not in (size + 3, size + 4):
            return "invalid_length"
    if len(frame) == size + 4 and sum(frame[:-1]) & 0xFF != frame[-1]:
        return "invalid_checksum"
    if opcode in (0x02, 0x04) and frame[10 if addressed else 3] not in (0, 1, 2):
        return "invalid_power"
    return None


def parse_power_reply(command: list[int], frame: bytes) -> bool | None:
    """Decode only the documented power byte. Mode is not brightness."""
    if status_reply_error(command, frame) or frame[1] not in (0x02, 0x04):
        return None
    return frame[10 if frame[1] == 0x04 else 3] == 1


class NeewerProtocol:
    """Build byte commands for one Neewer light protocol variant."""

    def __init__(
        self,
        model_info: ModelInfo,
        mac_bytes_provider: Callable[[], list[int]],
    ) -> None:
        """Initialize the protocol helper."""
        self._model_info = model_info
        self._mac_bytes_provider = mac_bytes_provider

    @property
    def light_type(self) -> int:
        """Return the light type (0=standard, 1=infinity, 2=infinity-hybrid)."""
        return self._model_info.light_type

    @property
    def uses_infinity_protocol(self) -> bool:
        """Return true if this model uses the full Infinity protocol."""
        return self.light_type == 1

    def build_cct_command(
        self,
        brightness: int,
        color_temp: int,
        green_magenta: int = 0,
    ) -> list[int]:
        """Build a CCT command."""
        temp_protocol = self._temperature_byte(color_temp)
        gm_protocol = green_magenta_to_protocol(green_magenta)

        if self.light_type == 1:
            cmd = [0x78, INF_CCT_CMD, 0x0B]
            cmd.extend(self._mac_bytes_provider())
            cmd.extend([STD_CCT_CMD, brightness, temp_protocol, gm_protocol, 0x04])
        elif self.light_type == 2:
            cmd = [0x78, STD_CCT_CMD, 0x03, brightness, temp_protocol, gm_protocol]
        else:
            cmd = [0x78, STD_CCT_CMD, 0x02, brightness, temp_protocol]

        return add_checksum(cmd)

    def build_hsi_command(self, hue: int, saturation: int, intensity: int) -> list[int]:
        """Build an HSI command for RGB lights."""
        hue_low = hue & 0xFF
        hue_high = (hue >> 8) & 0xFF

        if self.uses_infinity_protocol:
            cmd = [0x78, INF_HSI_CMD, 0x0B]
            cmd.extend(self._mac_bytes_provider())
            cmd.extend([STD_HSI_CMD, hue_low, hue_high, saturation, intensity])
        else:
            cmd = [0x78, STD_HSI_CMD, 0x04, hue_low, hue_high, saturation, intensity]

        return add_checksum(cmd)

    def build_power_command(self, on: bool) -> list[int]:
        """Build a power command."""
        if self.uses_infinity_protocol:
            cmd = [0x78, INF_POWER_CMD, 0x08]
            cmd.extend(self._mac_bytes_provider())
            cmd.extend([STD_POWER_CMD, 1 if on else 2])
        else:
            cmd = [0x78, STD_POWER_CMD, 0x01, 1 if on else 2]

        return add_checksum(cmd)

    def build_infinity_state_query(self) -> list[int]:
        """Address the same lamp as an Infinity power write."""
        return add_checksum(
            [
                0x78,
                INF_STATE_QUERY,
                0x07,
                *self._mac_bytes_provider(),
                CMD_GET_POWER_STATUS[1],
            ]
        )

    def build_effect_commands(
        self,
        effect_id: int,
        brightness: int,
        color_temp: int,
        hue: int,
        saturation: int,
        green_magenta: int = 0,
        speed: int = DEFAULT_SCENE_SPEED,
        strength: int = DEFAULT_SCENE_SPECIAL,
        *,
        restart: bool = True,
    ) -> list[list[int]]:
        """Build scene/FX command sequence."""
        if self._model_info.fx_type == 0:
            return [self._build_standard_effect_command(effect_id, brightness)]

        base_command = self._build_extended_effect_base_command(
            effect_id,
            brightness,
            color_temp,
            hue,
            saturation,
            green_magenta,
            speed,
            strength,
        )

        if self._model_info.fx_type == 2:
            command = list(base_command)
            command[1] = INF_SCENE_PAYLOAD_CMD
            command[2] = len(command) - 3
            return [add_checksum(command)]

        command = [0x78, INF_SCENE_CMD, 6 + (len(base_command) - 2)]
        command.extend(self._mac_bytes_provider())
        command.extend(
            [
                INF_SCENE_PAYLOAD_CMD,
                convert_effect_id_for_protocol(self.light_type, effect_id),
            ]
        )
        command.extend(base_command[4:])

        if not restart:
            return [add_checksum(command)]
        return [
            self.build_power_command(False),
            self.build_power_command(True),
            add_checksum(command),
        ]

    def build_brightness_only_command(self, brightness: int) -> list[int]:
        """Build a brightness-only command for older CCT-only lights."""
        return add_checksum([0x78, STD_BRI_CMD, 0x01, brightness])

    def build_temp_only_command(self, color_temp: int) -> list[int]:
        """Build a temperature-only command for older CCT-only lights."""
        temp_protocol = self._temperature_byte(color_temp)
        return add_checksum([0x78, STD_TEMP_CMD, 0x01, temp_protocol])

    def normalize_kelvin(self, kelvin: int) -> int:
        """Return the closest temperature the lamp can represent."""
        low, high = self._protocol_temp_range()
        return 100 * max(low, min(high, (kelvin + 50) // 100))

    def _temperature_byte(self, kelvin: int) -> int:
        return self.normalize_kelvin(kelvin) // 100

    def _kelvin(self, value: int) -> int:
        return self.normalize_kelvin(value * 100)

    def parse_state_payload(self, data: bytes | list[int]) -> dict[str, Any] | None:
        """Parse a light state payload from a status/query response."""
        command = self._extract_state_command(data)
        if command is None or len(command) < 4:
            return None

        mode = command[1]
        if mode == STD_POWER_CMD and len(command) >= 4:
            return {"mode": "power", "is_on": command[3] == 1}

        if mode == STD_HSI_CMD and len(command) >= 7:
            return {
                "mode": "hs",
                "hue": command[3] + (256 * command[4]),
                "saturation": command[5],
                "brightness": command[6],
            }

        if mode == STD_CCT_CMD and len(command) >= 5:
            state = {
                "mode": "cct",
                "brightness": command[3],
                "color_temp": self._kelvin(command[4]),
            }
            if len(command) > 5 and (
                command[2] >= 3 or command[5] != calculate_checksum(command[:5])
            ):
                state["green_magenta"] = command[5] - GM_NEUTRAL
            return state

        if mode in (STD_SCENE_CMD, INF_SCENE_PAYLOAD_CMD) and len(command) >= 5:
            return self._parse_effect_state(command)

        if mode == INF_SCENE_CMD:
            nested_command = self._extract_infinity_scene_payload(command)
            if nested_command is not None:
                return self._parse_effect_state(nested_command, wrapped=True)

        return None

    def _build_standard_effect_command(
        self,
        effect_id: int,
        brightness: int,
    ) -> list[int]:
        """Build a classic scene command."""
        brightness = max(0, min(100, brightness))
        effect_id = convert_effect_id_for_protocol(self.light_type, effect_id)

        if self.light_type == 0:
            return add_checksum([0x78, STD_SCENE_CMD, 0x02, brightness, effect_id])

        return add_checksum([0x78, STD_SCENE_CMD, 0x02, effect_id, brightness])

    def _build_extended_effect_base_command(
        self,
        effect_id: int,
        brightness: int,
        color_temp: int,
        hue: int,
        saturation: int,
        green_magenta: int,
        speed: int,
        strength: int,
    ) -> list[int]:
        """Build the model-independent extended scene payload."""
        brightness = max(0, min(100, brightness))
        speed = max(1, min(10, speed))
        strength = max(0, min(10, strength))
        bright_min = max(0, brightness - (strength * 10))
        bright_max = max(1, brightness)
        temp = self._temperature_byte(color_temp)
        temp_min, temp_max = self._protocol_temp_range()
        hue_low, hue_high = _split_hue(hue)
        saturation = max(0, min(100, saturation))
        gm_protocol = green_magenta_to_protocol(green_magenta)
        sparks = strength
        special = strength

        payload = [effect_id]
        if effect_id == 1:
            payload.extend([brightness, temp, speed])
        elif effect_id in (2, 3, 6, 8):
            payload.extend([brightness, temp, gm_protocol, speed])
        elif effect_id == 4:
            payload.extend([brightness, temp, gm_protocol, speed, sparks])
        elif effect_id == 5:
            payload.extend([bright_min, bright_max, temp, gm_protocol, speed])
        elif effect_id in (7, 9):
            payload.extend([brightness, hue_low, hue_high, saturation, speed])
        elif effect_id == 10:
            payload.extend([brightness, special, speed])
        elif effect_id == 11:
            payload.extend([bright_min, bright_max, temp, gm_protocol, speed, sparks])
        elif effect_id == 12:
            payload.extend([brightness, 0, 0, 104, 1, speed])
        elif effect_id == 13:
            payload.extend([brightness, temp_min, temp_max, speed])
        elif effect_id == 14:
            payload = [14, 0, bright_min, bright_max, 0, 0, temp, speed]
        elif effect_id == 15:
            payload = [14, 1, bright_min, bright_max, hue_low, hue_high, 0, speed]
        elif effect_id == 16:
            payload = [15, bright_min, bright_max, temp, gm_protocol, speed]
        elif effect_id == 17:
            payload = [
                16,
                brightness,
                special if self._model_info.rgb else 0,
                speed,
                sparks,
            ]
        elif effect_id == 18:
            payload = [17, brightness, special, speed]
        else:
            payload.extend([brightness])

        return [0x78, STD_SCENE_CMD, len(payload), *payload]

    def _protocol_temp_range(self) -> tuple[int, int]:
        """Return min/max color temperature values in protocol units."""
        min_k, max_k = self._model_info.cct_range
        return (min_k + 99) // 100, max_k // 100

    def _extract_state_command(self, data: bytes | list[int]) -> list[int] | None:
        """Return an embedded Neewer command from a status response."""
        payload = list(data)
        if len(payload) < 2 or payload[0] != 0x78:
            return None

        if payload[1] in _STATE_MODE_BYTES:
            return payload

        if payload[1] != 0x01:
            return None

        for index in range(2, min(len(payload), 8)):
            if payload[index] == 0x78 and _has_state_mode_at(payload, index + 1):
                return payload[index:]

            if payload[index] in _STATE_MODE_BYTES:
                return [0x78, *payload[index:]]

        return None

    def _extract_infinity_scene_payload(
        self,
        command: list[int],
    ) -> list[int] | None:
        """Return the nested scene payload from a wrapped Infinity scene command."""
        # Six address bytes precede the nested opcode. An address byte
        # can itself be 0x8B, so do not scan the MAC for the opcode.
        if len(command) < 12 or command[9] != INF_SCENE_PAYLOAD_CMD:
            return None
        return [0x78, INF_SCENE_PAYLOAD_CMD, command[2] - 7, *command[10:]]

    def _parse_effect_state(
        self, command: list[int], *, wrapped: bool = False
    ) -> dict[str, Any] | None:
        """Decode only payload bytes, never the trailing checksum."""
        data = command[3 : 3 + command[2]]
        if len(data) < 2:
            return None
        if self.light_type == 0 and command[1] == STD_SCENE_CMD:
            return {"mode": "effect", "brightness": data[0], "effect_id": data[1]}

        effect = data[0]
        if not wrapped and command[1] == INF_SCENE_PAYLOAD_CMD:
            # Hybrid firmware shares ID 14 between CCT and HSI loops.
            if effect == 14:
                effect = 15 if data[1] == 1 else 14
            elif 15 <= effect <= 17:
                effect += 1
        state = {"mode": "effect", "effect_id": effect, "brightness": data[1]}
        if effect in (1, 2, 3, 4, 6, 8) and len(data) >= 4:
            state["color_temp"] = self._kelvin(data[2])
            if effect == 1:
                state["effect_speed"] = data[3]
            elif len(data) >= 5:
                state.update(green_magenta=data[3] - GM_NEUTRAL, effect_speed=data[4])
                if effect == 4 and len(data) >= 6:
                    state["effect_strength"] = data[5]
        elif effect in (5, 11, 16) and len(data) >= 6:
            state.update(
                brightness=data[2],
                color_temp=self._kelvin(data[3]),
                green_magenta=data[4] - GM_NEUTRAL,
                effect_speed=data[5],
            )
            if effect == 11 and len(data) >= 7:
                state["effect_strength"] = data[6]
        elif effect in (7, 9) and len(data) >= 6:
            state.update(
                hue=data[2] + 256 * data[3], saturation=data[4], effect_speed=data[5]
            )
        elif effect in (10, 17, 18) and len(data) >= 4:
            state.update(effect_strength=data[2], effect_speed=data[3])
            if effect == 17 and len(data) >= 5 and not self._model_info.rgb:
                state["effect_strength"] = data[4]
        elif effect == 12 and len(data) >= 7:
            state["effect_speed"] = data[6]
        elif effect == 13 and len(data) >= 5:
            state["effect_speed"] = data[4]
        elif effect in (14, 15) and len(data) >= 8:
            state.update(brightness=data[3], effect_speed=data[7])
            if effect == 14:
                state["color_temp"] = self._kelvin(data[6])
            else:
                state["hue"] = data[4] + 256 * data[5]
        return state


def calculate_checksum(data: list[int]) -> int:
    """Calculate protocol checksum."""
    checksum = 0
    for byte in data:
        checksum += byte + 256 if byte < 0 else byte
    return checksum & 0xFF


def add_checksum(cmd: list[int]) -> list[int]:
    """Return command bytes with checksum appended."""
    return cmd + [calculate_checksum(cmd)]


def green_magenta_to_protocol(green_magenta: int) -> int:
    """Convert user-facing G/M compensation (-50..50) to protocol units."""
    return max(0, min(100, green_magenta + GM_NEUTRAL))


def convert_effect_id_for_protocol(light_type: int, effect_id: int) -> int:
    """Convert effect ids between classic and Infinity protocol variants."""
    if light_type > 0:
        if effect_id > 20:
            return {
                21: 10,
                22: 8,
                23: 12,
                24: 12,
                25: 17,
                26: 11,
                27: 1,
                28: 2,
                29: 15,
            }.get(effect_id, effect_id)
        return effect_id

    if effect_id < 20:
        return {
            10: 1,
            16: 4,
            17: 5,
            11: 6,
            1: 7,
            2: 8,
            15: 9,
        }.get(effect_id, 10)

    return effect_id - 20


def _split_hue(hue: int) -> tuple[int, int]:
    """Split a 0-360 hue into low/high protocol bytes."""
    hue = max(0, min(360, hue))
    return hue & 0xFF, (hue >> 8) & 0xFF


def _has_state_mode_at(payload: list[int], index: int) -> bool:
    """Return true if an index points at a known state command byte."""
    return index < len(payload) and payload[index] in _STATE_MODE_BYTES
