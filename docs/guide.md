# Neewer BLE Lights Extended (Legacy) guide

[Migration](../README.md#migration) · [Live dimming](#live-brightness-while-dragging) · [Options](#options) · [Troubleshooting](#troubleshooting) · [CB100C benchmark](https://github.com/Konermann/neewer-ble-extended/blob/main/docs/benchmark.md)

## Supported Devices

| Status | Models |
| --- | --- |
| Tested | **MS150B**, **CB100C** |
| Reported working by contributors | TL97C RGB, GL1 Pro |
| Reported working in other integrations or forks | CB60B, MS150C, PL60C, RGB1 |
| Experimental | AP150C (intermittent response reported), RGB168, SNL-1320 |
| Expected to work | GL1C, MS60C, RGB660 / RGB660 PRO, RGB480 / RGB530, SL-80, SNL-660, GL1, CB300B, TL60 RGB |

Unknown Neewer BLE lights may still work with model/capability overrides.

## Requirements

- Home Assistant 2024.5.0 or newer (uses config entry runtime data)
- A Bluetooth adapter on the Home Assistant host, or an ESPHome Bluetooth Proxy
- A Neewer light with Bluetooth control enabled

## Installation

For a new installation, [use Neewer BLE Lights Extended](https://github.com/Konermann/neewer-ble-extended). Existing users can [move their lights](../README.md#migration) or continue with Legacy.

### Migration checks

- **Move is missing.** After a restart, check that 0.4.1 is loaded and the entry is enabled. Choose **Add integration → Neewer BLE Lights Extended** (German **Integration hinzufügen → Neewer BLE Lights Extended → Übernehmen**). Only installations marked by this Extended release qualify. Other forks are unaffected.
- **The light is offline or in conflict.** Check power and Bluetooth range. Close the Neewer app. Keep both packages and all entries in place, check the logs and restore the backup if needed. Avoid deleting and rediscovering the light.
- **After moving.** Check custom names, presets, the Live Brightness card and a saved device action. Check reload actions for a hard-coded configuration entry ID, change templates such as `integration_entities('neewer_ble')` to `integration_entities('neewer_ble_extended')` and update any cards filtering by platform. The Marketplace update entity also changes.
- **Rollback.** A failed move tries to return ownership to Legacy. Confirm that the original light works before removing any empty entry in the new integration. After a successful move, use [Return to Legacy](../README.md#migration) while both packages are installed. Removing the disabled Legacy entry permanently removes that option.

### Updating from a beta or an earlier release

Make a backup before updating. In Marketplace, open **Neewer BLE Lights
Extended (Legacy)**. From the repository menu choose **Install another version**,
select the latest stable release and restart. If the version is missing, refresh the repository
information from that menu. To stay on stable releases, turn off the
repository's **Pre-release** switch if you enabled it. See
[Marketplace versions](https://contributors.home-assistant.io/marketplace/guides/releases/).

### Home Assistant before 2026.11

In HACS, add `https://github.com/Konermann/neewer-ble-homeassistant` under
**Custom repositories** as an **Integration**. Install **Neewer BLE Lights
Extended** and restart Home Assistant.

### Manual installation

Copy only `custom_components/neewer_ble` from the chosen release into the
Home Assistant `config/custom_components/` directory, then restart Home Assistant.
Use one installation method at a time.

## Setup

### Automatic discovery

If the light is powered on and in range, Home Assistant should discover it.
Open the discovery notification and confirm the device.

### Manual setup

1. Go to **Settings → Devices & services**.
2. Select **Add Integration**.
3. Search for **Neewer BLE Lights Extended**.
4. Select a discovered light or enter the Bluetooth address manually.

Home Assistant handles discovery and adapter selection. Use **Refresh discovered
lights** if you just switched the light on. If a lamp is out of range at startup,
Home Assistant retries setup until a connectable adapter sees it.

## Light controls

Use the light entity for power, brightness, color temperature, RGB and effects.
The available controls depend on the lamp. The interface supports English and
German. Effect names and diagnostic keys stay the same in both languages.

- **White light** adjusts in 100 K steps. Use green/magenta compensation to fine-tune the tint.
- **Brightness** keeps the active color or effect. Any positive setting sends at least 1%.
- **Effects** can expose speed and strength. Choose **off** in the effects list to return to steady light. Starting an Infinity effect cycles the lamp's power. If the lamp ignores subsequent adjustments, enable **Restart Infinity effects on every adjustment**.
- **RGB1** uses Infinity by default. Choose **Standard** under the protocol override for older firmware that requires it.

### Live brightness while dragging

The [built-in light slider](https://github.com/home-assistant/frontend/blob/20261125.4/src/components/ha-control-slider.ts#L222-L239)
sends its final value when you release it. For live dimming, use the optional
**Neewer Live Brightness** card. The integration registers it with the Home
Assistant frontend on startup on versions supporting asynchronous static paths
(2024.7 and newer). It leaves existing dashboards unchanged.

1. Restart Home Assistant after updating, then reload the browser or app.
2. Open a dashboard you created. If you only have the built-in Overview, go to
   **Settings → Dashboards → Add dashboard → New dashboard from scratch**.
   The [automatic Overview](https://www.home-assistant.io/dashboards/dashboards/)
   only lets you choose favorites and other preset sections.
3. Edit the new dashboard, choose **Add card** in a section and search for
   **Neewer Live Brightness**. Check the light entity in the code editor.
   You can also add a manual card with the following YAML, substituting your light ID.

```yaml
type: custom:neewer-live-brightness
entity: light.neewer
```

Drag slowly to see the light change before you lift your finger. The card sends
1–100% brightness through `light.turn_on` at roughly 100 ms intervals during
a drag. If Bluetooth is busy, only the newest waiting value is kept. Releasing
the slider submits the final level as soon as the current call finishes.
Use the normal power control for off. Moving the slider on an off light turns it on.

### Studio controls

- **Preset slot** selects one of three slots for this light. **Save preset**
  overwrites that slot with the current brightness, color, tint and FX settings.
  **Apply preset** turns the light on with the saved settings. Slots survive
  restarts independently of the restore option.
- **Refresh state** reads power and available settings without dropping a live
  connection. Full Infinity models such as the CB100C try an addressed power
  read first and fall back to a standard read if the lamp doesn't answer.
  The integration remembers the working format for each lamp until reload.
  Standard and hybrid profiles keep their direct power query.
- The [Infinity reply](https://github.com/verygeeky/neewer-hardware/blob/main/protocol.md#reply--notification-reference)
  supplies power and a mode code. Brightness, colour and FX settings only
  change when the lamp returns a separate, recognizable state payload.
  After two unanswered requests of the same kind, automatic reads of that
  kind pause for 15 minutes. **Refresh state** retries immediately.
- **Identify** briefly changes brightness and restores the previous output.
  Set a known power state first and stop any running effect. An off lamp will
  briefly light up at 15%.
- Add `transition: 2` to a Home Assistant `light.turn_on` or `light.turn_off`
  action for a two-second software fade. Brightness, Kelvin and hue/saturation
  within the same mode can fade. Mode and effect changes take effect directly.
  A new command interrupts the fade. A fade-out remembers the previous level.

## Options

You can adjust settings in either location.

- **Settings** → **Devices & Services** → the integration's options dialog
- The Home Assistant device page, as hidden-by-default advanced config entities

The everyday Bluetooth connection switch and reconnect button are primary device
controls. Model and default-value overrides are hidden by default to keep the
device page focused on normal light control. Select **Edit model and protocol
settings** in the options dialog to change them. Changing capabilities reloads
the device. Defaults and connection settings apply without a reload.

| Option | Use |
| --- | --- |
| Default brightness | Initial level before the lamp reports settings or a command sets them. Turning off preserves the last nonzero level. |
| Restore previous settings | Optional fallback across restarts and reloads. Fresh lamp readings take precedence. Restoring settings sends no commands. |
| Pause Bluetooth control | Release the session and block commands until resumed. Also available as a switch on the device. |
| Disconnect after inactivity | Set to 0 for persistent control (default) or 1–3600 seconds to release the adapter slot when idle. The next command reconnects. |
| Default color temperature | Initial color temperature. Uses the lowest configured CCT if unset. |
| Brightness `0` off mode | Sends zero brightness instead of the Neewer power-off command |
| Model override | Forces a known model profile when auto-detection is wrong |
| Lowest/highest CCT | Overrides the model Kelvin range, for example `2700` to `6500` |
| Supports RGB / HS color | Enables or disables RGB color support |
| Separate CCT commands | Uses separate brightness and temperature commands for older CCT lights |
| Protocol type | Selects standard, Infinity, or Infinity-hybrid command format |

## Example Automations

```yaml
automation:
  - alias: "Studio Light On When Recording"
    trigger:
      - platform: state
        entity_id: binary_sensor.camera_active
        to: "on"
    action:
      - service: light.turn_on
        target:
          entity_id: light.neewer_ms150b
        data:
          brightness_pct: 80
          color_temp_kelvin: 5600
```

```yaml
script:
  video_call_lighting:
    sequence:
      - service: light.turn_on
        target:
          entity_id: light.neewer_ms150b
        data:
          brightness_pct: 60
          color_temp_kelvin: 4500
```

## Troubleshooting

Bluetooth writes are unacknowledged. A successful write means the command was submitted. If a sequence fails partway through and power shows as unknown, use **Refresh state**. The integration retries a stale connection once if it has yet to send any part of an ordinary command. It never replays effects or partial sequences.

### Light is not discovered

- Make sure the light is powered on and in range.
- Check that Bluetooth is enabled on the Home Assistant host.
- Check that no other app is already connected to the light.
- Try manual setup with the Bluetooth address.

### Another Bluetooth app cannot connect

Enable **Pause Bluetooth control** to release the lamp and keep automations
from reconnecting. Close the other app before turning pause off. The regular
**Connection** switch releases the session only until the next command.

### Light stops responding

After a deliberate disconnect the light gets 30 seconds to resume advertising. **Connection Status** shows signal, reconnects, write timing and failures since setup, including attempts recovered by a retry.

- Press the **Reconnect** button.
- Restart the light if the BLE stack is stuck.
- Check RSSI on the device page. A weak signal can delay commands.
- Download diagnostics from the integration menu or use **Diagnostic Dump**.
  Both omit device names, addresses, raw BLE frames and error details.
- **BLE Benchmark** indicates whether it reused an open connection (warm) or
  opened a new one (cold). It queries power without changing the light.
  `power_attempts` shows each protocol, subscription time, request write time
  and reply wait. A timeout includes its stage. Rejected notifications show
  a reason, length and opcode without the raw bytes or Bluetooth address.
  `power_status: null` means no verified reply. It does not mean off.
- `control_writes` summarizes actual control attempts since setup. Timing is
  empty until you send a command. `connection.first_write_ms` includes the
  queue wait up to the first submitted frame of the last control operation.
  `total_ms` measures the benchmark itself, including any fallback read.

### Color temperature looks wrong

Check these settings under the integration options or on the device page.

- Model override
- Lowest/highest CCT values
- Protocol type

For an MS150B or CB100C, the expected CCT range is `2700` to `6500`.

## Development

GitHub Actions runs the Home Assistant tests, translation and Marketplace
metadata checks, Ruff and Hassfest on pushes and pull requests. The
[light report form](../.github/ISSUE_TEMPLATE/light_report.yml) lists the details
to include with hardware feedback in a pull request. Omit serial numbers,
addresses and device-specific suffixes.

Model definitions live in `custom_components/neewer_ble/models.py`.

From the repository root, run the lightweight unit tests.

```bash
python3 -m unittest discover -s tests
```

To also exercise the seven Home Assistant platforms, discovery, options, reload
and simulated BLE failures, use Python 3.14.2+ in an isolated environment.

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements-test.txt
.venv/bin/python -m unittest discover -s tests
node --test tests/live-brightness.test.mjs
```

These tests use Home Assistant Core 2026.12.2 and a simulated Bluetooth client.
The client tests and Core tests are skipped when Home Assistant is absent.

## Credits

The integration draws on the following projects.

- [Darin Larimore and contributors](https://github.com/darinlarimore/neewer-ble-homeassistant/pulls) for CB60B, MS150C and RGB1 hardware reports and protocol details
- [phtg’s fork](https://github.com/phtg/neewer-ble-homeassistant) for MS150B discovery and PL60C, AP150C, RGB168 and SNL-1320 profiles
- [Yurij Mikhalevich’s integration](https://github.com/yurijmikhalevich/neewer-ble-homeassistant) for GL1 profiles and ideas for Kelvin handling, state updates and discovery
- [NeewerLite](https://github.com/keefo/NeewerLite)
- [NeewerLite-Python](https://github.com/taburineagle/NeewerLite-Python)
