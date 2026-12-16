# Neewer BLE Lights Extended for Home Assistant

> **Existing installations** · 0.4.1 prepares your lights for [the new Extended integration](https://github.com/Konermann/neewer-ble-extended#migration). Update and restart before migrating. Keep this integration installed until you have tested the move.

Control Neewer lights locally over Bluetooth or an ESPHome Bluetooth proxy.
Tested on **CB100C** and **MS150B**. [See other models](docs/guide.md#supported-devices)

- **Dim while you drag** with the [Neewer Live Brightness card](docs/guide.md#live-brightness-while-dragging). Keep your color or effect as brightness changes.
- **Save three presets per light** and recall brightness, color, tint and effects from an automation.
- **Control the light during status checks.** New commands interrupt slow reads. Pause Bluetooth to use the Neewer app.

<!-- ha-marketplace:exclude-start -->
## Install

- **Home Assistant 2026.11+** · [Install Extended in Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Konermann&repository=neewer-ble-homeassistant&category=integration). No HACS needed. Find updates under **Settings → Updates**.
- **2024.5–2026.10** · Add [this repository](https://github.com/Konermann/neewer-ble-homeassistant) to HACS as an **Integration**, install and restart.
<!-- ha-marketplace:exclude-end -->

Turn on your light and confirm discovery under **Settings → Devices & services**.
Extended and its upstream project [Neewer BLE Lights](https://github.com/darinlarimore/neewer-ble-homeassistant) share `neewer_ble`. Install only one and update it in place.

## CB100C benchmark

With a power query pending, Extended and phtg submitted a brightness command in **under 1 ms**.
All four did so on an idle connection. We measured software delay with simulated Bluetooth.
Actual lamp response depends on your Bluetooth connection.

![CB100C write delay, color and white point for four integrations. All four sent two writes for nine queued brightness changes.](docs/cb100c.svg)

[Results and method](docs/benchmark.md) · [Setup and controls](docs/guide.md) · [Troubleshooting](docs/guide.md#troubleshooting) · [Credits](docs/guide.md#credits)

Unofficial community integration · [MIT license](LICENSE)
