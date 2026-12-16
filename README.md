# Neewer BLE Lights Extended for Home Assistant

<p align="center">
  <img
    src="https://raw.githubusercontent.com/Konermann/neewer-ble-homeassistant/main/custom_components/neewer_ble/brand/logo.png"
    alt="Neewer BLE Lights Extended"
    width="720"
  >
</p>

<!-- ha-marketplace:exclude-start -->
[![Open Neewer BLE Lights Extended in Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Konermann&repository=neewer-ble-homeassistant&category=integration)
<!-- ha-marketplace:exclude-end -->
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Control Neewer LED lights from Home Assistant over Bluetooth Low Energy (BLE).

This repository is a fork of
[darinlarimore/neewer-ble-homeassistant](https://github.com/darinlarimore/neewer-ble-homeassistant).

This fork adds model overrides, connection controls, studio presets, effects
and Bluetooth diagnostics. **Neewer BLE Lights** and **Neewer BLE Lights
Extended** both use the `neewer_ble` domain. Marketplace allows only one of
them to be installed at a time. If you already use Extended, update the
existing repository and keep your lamp configuration.

**Home Assistant 2026.11 and newer includes Marketplace.** You can install and
update this integration there without installing HACS.

## Highlights

| Area | Included |
| --- | --- |
| Light control | Power, fades, presets, brightness, color temperature, tint, RGB/HS color and effects on supported models |
| Bluetooth | Persistent or idle-release connection, pause switch, reconnect button, connect-time state sync |
| Diagnostics | Connection status, failure notifications, RSSI, adaptive timing, dump and benchmark buttons |
| Model tuning | Model override, protocol override, CCT min/max, RGB/CCT capability flags |
| Off behavior | Choose real Neewer power-off command or brightness `0` off mode |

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

<!-- ha-marketplace:exclude-start -->
## Installation

### Home Assistant 2026.11 or newer

1. [Open Neewer BLE Lights Extended in Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Konermann&repository=neewer-ble-homeassistant&category=integration).
   You can also use **Settings → Marketplace → Add from link** and enter
   `Konermann/neewer-ble-homeassistant`. Connect GitHub if prompted and select
   **Integration**. Check that the repository owner is **Konermann**.
2. Select **Install** and restart Home Assistant if prompted. For a first
   installation, add your lamp under **Settings → Devices & services**.
3. Future updates appear under **Settings → Updates**. Restart after updating.

If **Get HACS** stops because Marketplace replaced HACS, you can leave the
installer stopped. Marketplace still reads this project's `hacs.json` metadata.
See [Home Assistant Marketplace](https://www.home-assistant.io/integrations/marketplace/)
and [migration from HACS](https://contributors.home-assistant.io/marketplace/how-it-works/).

### Updating from a beta or an earlier release

Make a backup before updating. In Marketplace, open **Neewer BLE Lights
Extended**. From the repository menu choose **Install another version**,
select `0.4.0` and restart. If the version is missing, refresh the repository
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
<!-- ha-marketplace:exclude-end -->

<details>
<summary><strong>Setup</strong></summary>

### Automatic discovery

If the light is powered on and in range, Home Assistant should discover it.
Open the discovery notification and confirm the device.

### Manual setup

1. Go to **Settings** -> **Devices & Services**.
2. Select **Add Integration**.
3. Search for **Neewer BLE Lights Extended**.
4. Select a discovered light or enter the Bluetooth address manually.

Home Assistant handles discovery and adapter selection. Use **Refresh discovered
lights** if you just switched the light on. If a lamp is out of range at startup,
Home Assistant retries setup until a connectable adapter sees it.

</details>

## Usage

Setup, entity names, options and action errors are available in English and German.
Effect names and diagnostic keys stay the same across languages for automations.

After setup, the light appears as a normal Home Assistant light entity.

- Turn the light on and off.
- Set brightness and color temperature in 100 K steps. Positive brightness always sends at least 1%.
- Fine-tune CCT mode with a visible color-temperature control and
  green/magenta compensation.
- Set RGB/HS color on supported lights.
- Select FX effects from the light entity's effect control on supported lights.
- Select **off** in the effects list to return to steady light. This keeps the light on.
- Adjust FX speed and strength on supported lights. Infinity lamps start an effect
  with a power cycle and adjust the same effect in place. If changes are ignored,
  enable **Restart Infinity effects on every adjustment** in advanced settings.
- RGB1 now uses Infinity commands. For older firmware requiring standard commands,
  choose **Standard** under the protocol override.
- Disconnect Home Assistant from the light so another Bluetooth app can connect.
- An ordinary command on a stale session gets one reconnect attempt if no frame
  was submitted. An effect or partially sent sequence is never replayed.
- Bluetooth advertisements and live connections determine availability. After
  intentional disconnects, a 30-second grace period lets advertising resume.
- Connection Status includes reconnects, write timing, retries and the percentage
  of failed write attempts since setup, including attempts recovered by a retry.
- Reconnect a stale BLE session.
- Create a diagnostic dump from the device page.
- Run a BLE benchmark and let the integration adapt polling/command timing.
- Read lamp state on setup and explicit reconnect. New commands interrupt pending
  status reads. Normal slider use does not poll the lamp.
- Adjust brightness without leaving an active RGB or FX mode. While a write is
  running, compatible waiting slider changes share one final write.

A failed command raises a Home Assistant error. If a multi-command sequence
partly succeeds, power may show as unknown. Use **Refresh state** to read it again.
Writes use BLE without a response, so a successful submission cannot confirm
that the lamp physically changed.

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

Options are available in two places:

- **Settings** -> **Devices & Services** -> the integration's options dialog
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

<details>
<summary><strong>Example Automations</strong></summary>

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

</details>

<details>
<summary><strong>Troubleshooting</strong></summary>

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

- Press the **Reconnect** button.
- Restart the light if the BLE stack is stuck.
- Check RSSI on the device page; weak signal can cause delayed commands.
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

Open the options or device config entities and check:

- Model override
- Lowest/highest CCT values
- Protocol type

For an MS150B or CB100C, the expected CCT range is `2700` to `6500`.

</details>

<details>
<summary><strong>Development</strong></summary>

GitHub Actions runs the Home Assistant tests, translation and Marketplace
metadata checks, Ruff and Hassfest on pushes and pull requests. The
[light report form](.github/ISSUE_TEMPLATE/light_report.yml) lists the details
to include with hardware feedback in a pull request. Omit serial numbers,
addresses and device-specific suffixes.

Model definitions live in `custom_components/neewer_ble/models.py`.

Run the lightweight unit tests with:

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

</details>

## Credits

The integration draws on the following projects.

- [Darin Larimore and contributors](https://github.com/darinlarimore/neewer-ble-homeassistant/pulls) for CB60B, MS150C and RGB1 hardware reports and protocol details
- [phtg’s fork](https://github.com/phtg/neewer-ble-homeassistant) for MS150B discovery and PL60C, AP150C, RGB168 and SNL-1320 profiles
- [Yurij Mikhalevich’s integration](https://github.com/yurijmikhalevich/neewer-ble-homeassistant) for GL1 profiles and ideas for Kelvin handling, state updates and discovery
- [NeewerLite](https://github.com/keefo/NeewerLite)
- [NeewerLite-Python](https://github.com/taburineagle/NeewerLite-Python)

## License

MIT License. See [LICENSE](LICENSE).

## Disclaimer

This is an unofficial integration and is not affiliated with or endorsed by Neewer.
