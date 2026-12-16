"""Constants for the Neewer BLE integration."""

DOMAIN = "neewer_ble"

# BLE Characteristic UUIDs
NEEWER_WRITE_CHARACTERISTIC_UUID = "69400002-b5a3-f393-e0a9-e50e24dcca99"
NEEWER_NOTIFY_CHARACTERISTIC_UUID = "69400003-b5a3-f393-e0a9-e50e24dcca99"

# Status query commands (per NeewerLite-Python)
CMD_GET_POWER_STATUS = [0x78, 0x85, 0x00, 0xFD]
CMD_GET_CHANNEL_STATUS = [0x78, 0x84, 0x00, 0xFC]

# Default values
DEFAULT_BRIGHTNESS = 100

# Options flow config keys
CONF_DEFAULT_BRIGHTNESS = "default_brightness"
CONF_DEFAULT_COLOR_TEMP = "default_color_temp"
CONF_POWER_OFF_WITH_BRIGHTNESS_ZERO = "power_off_with_brightness_zero"
CONF_MODEL_OVERRIDE = "model_override"
CONF_CCT_MIN_KELVIN = "cct_min_kelvin"
CONF_CCT_MAX_KELVIN = "cct_max_kelvin"
CONF_SUPPORTS_RGB = "supports_rgb"
CONF_CCT_ONLY = "cct_only"
CONF_LIGHT_TYPE = "light_type"
CONF_ADVERTISED_NAME = "advertised_name"

MODEL_AUTO = "auto"

LIGHT_TYPE_OPTIONS = {
    0: "Standard",
    1: "Infinity",
    2: "Infinity hybrid",
}

CONF_PAUSED = "pause_bluetooth"
CONF_IDLE_SECONDS = "idle_disconnect_seconds"
CONF_RESTART_FX = "restart_effect_on_adjustment"
CONF_RESTORE = "restore_settings"

CONF_PRESETS = "presets"
CONF_PRESET_SLOT = "preset_slot"
PRESET_SLOTS = ("1", "2", "3")

# Connection retry settings
MAX_CONNECTION_RETRIES = 3
