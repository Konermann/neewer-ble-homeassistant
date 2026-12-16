# Neewer BLE Lights Extended has moved

**[Go to Neewer BLE Lights Extended →](https://github.com/Konermann/neewer-ble-extended)** for installation, updates and [support](https://github.com/Konermann/neewer-ble-extended/issues).

## Migration

Already using Extended? **Keep the existing integration and its lights installed.** You can stay on [0.4.1 (Legacy)](https://github.com/Konermann/neewer-ble-homeassistant/releases/tag/0.4.1) while the new integration is in beta. The move requires **Home Assistant 2026.12.2 or newer**.

1. Back up Home Assistant. Update this installation to **0.4.1**, restart and check that your lights are available under **Neewer BLE Lights Extended (Legacy)**.
2. [Open the new integration in Marketplace](https://my.home-assistant.io/redirect/marketplace_repository/?owner=Konermann&repository=neewer-ble-extended&category=integration). Enable **Pre-release**, install **0.5.0b1** alongside Legacy and restart.
3. Go to **Settings → Devices & services → Add integration → Neewer BLE Lights Extended**. Choose **Move** (**Übernehmen**) for the lamp and confirm. Repeat for each light. Use **Add integration** even if a discovery notification appears.
4. Restart and check your lights, presets and a saved automation. **Device and entity IDs stay the same.** Leave the disabled Legacy entries in place while testing.

The new configuration entry has a different ID. Update any direct references to it or to the `neewer_ble` domain. [Migration checks and troubleshooting](docs/guide.md#migration-checks)

**To undo the move**, use **Add integration → Neewer BLE Lights Extended → Return to Legacy** (**Zurück zu Legacy**) and confirm. Keep both packages installed until the light works again. Deleting the beta entry directly can remove your entities.

[Legacy guide](docs/guide.md) · [MIT license](LICENSE)
