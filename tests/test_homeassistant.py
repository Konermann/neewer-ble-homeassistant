"""Load all platforms in an isolated Home Assistant Core instance without a radio."""

import json
import tempfile
import unittest
from importlib.util import find_spec
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

if find_spec("homeassistant") is None:
    raise unittest.SkipTest("Install requirements-test.txt for Home Assistant tests")

from homeassistant import bootstrap, config_entries, core, loader
from homeassistant.exceptions import ConfigEntryNotReady
from test_device import Client

from custom_components import neewer_ble as integration
from custom_components.neewer_ble import config_flow, connection, diagnostics
from custom_components.neewer_ble.const import DOMAIN

ADDRESS = "AA:BB:CC:DD:EE:FF"


class HomeAssistantTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        path = self.enterContext(tempfile.TemporaryDirectory())
        self.hass = hass = core.HomeAssistant(path)
        loader.async_setup(hass)
        hass.config.skip_pip = True
        hass.config_entries = config_entries.ConfigEntries(hass, {})
        await loader.async_get_custom_components(hass)
        await bootstrap.async_load_base_functionality(hass)
        hass.config.components.update({"bluetooth_adapters", "bluetooth", DOMAIN})
        self.ble = SimpleNamespace(name="NEEWER-TL97C", address=ADDRESS)
        self.info = SimpleNamespace(
            device=self.ble, name=self.ble.name, address=ADDRESS, rssi=-61
        )
        for module in (integration, config_flow):
            self.enterContext(
                patch.object(module, "async_last_service_info", return_value=self.info)
            )
        self.resolve = self.enterContext(
            patch.object(
                integration, "async_ble_device_from_address", return_value=self.ble
            )
        )
        self.listen = self.enterContext(
            patch.object(integration, "async_register_callback")
        )
        self.lost = self.enterContext(
            patch.object(integration, "async_track_unavailable")
        )
        self.listen.return_value.return_value = None
        self.lost.return_value.return_value = None
        self.client = Client()
        self.connect = self.enterContext(
            patch.object(connection, "establish_connection", return_value=self.client)
        )
        self.entry = config_entries.ConfigEntry(
            data={
                "address": ADDRESS,
                "name": "Studio Key",
                "advertised_name": "Studio Key",
            },
            domain=DOMAIN,
            version=3,
            minor_version=1,
            title="Studio Key",
            unique_id=ADDRESS,
            options={"pause_bluetooth": True},
            source="user",
            discovery_keys={},
            subentries_data=None,
        )

    async def asyncTearDown(self):
        await self.hass.async_stop(force=True)

    async def test_live_card_registers_only_its_bundled_script(self):
        hass = self.hass
        hass.http = SimpleNamespace(async_register_static_paths=AsyncMock())
        with patch("homeassistant.components.frontend.add_extra_js_url") as register:
            self.assertTrue(await integration.async_setup(hass, {}))
            register.assert_not_called()
            hass.config.components.add("frontend")
            self.assertTrue(await integration.async_setup(hass, {}))
            url = "/neewer_ble/neewer-live-brightness.js"
            register.assert_called_once_with(hass, url)
            (path,) = hass.http.async_register_static_paths.await_args.args[0]
            self.assertEqual(path.url_path, url)
            self.assertTrue(path.path.endswith(url))
            self.assertFalse(path.cache_headers)
            await integration.async_setup(hass, {})
            register.assert_called_once()

    async def test_bridge_marker_and_cross_domain_guards(self):
        hass = self.hass
        await hass.config_entries.async_add(self.entry)
        self.assertEqual(self.entry.data["neewer_extended_bridge"], 1)
        await hass.config_entries.async_unload(self.entry.entry_id)
        other = SimpleNamespace(source="user", unique_id=ADDRESS.lower(), data={})
        entries = hass.config_entries.async_entries

        def by_domain(domain=None, *args, **kwargs):
            if domain == "neewer_ble_extended":
                return [other]
            return entries(domain, *args, **kwargs)

        with patch.object(hass.config_entries, "async_entries", side_effect=by_domain):
            flow = config_flow.NeewerBLEConfigFlow()
            flow.hass = hass
            for result in (
                await flow.async_step_bluetooth(self.info),
                await flow.async_step_manual({"address": ADDRESS}),
            ):
                self.assertEqual(result["reason"], "other_owner")
            with self.assertRaises(integration.ConfigEntryError):
                await integration.async_setup_entry(hass, self.entry)
            other.data["neewer_migration"] = {"phase": "returned"}
            self.assertTrue(await hass.config_entries.async_setup(self.entry.entry_id))
        await hass.config_entries.async_unload(self.entry.entry_id)

    async def test_passive_availability_and_unsubscribe(self):
        await self.hass.config_entries.async_add(self.entry)
        lamp = self.entry.runtime_data
        light = self.hass.states.async_entity_ids("light")[0]
        self.lost.call_args.args[1](self.info)
        self.assertEqual(self.hass.states.get(light).state, "unavailable")
        self.listen.call_args.args[1](self.info, None)
        self.assertNotEqual(self.hass.states.get(light).state, "unavailable")
        self.connect.assert_not_awaited()
        self.assertTrue(lamp.available)
        await self.hass.config_entries.async_unload(self.entry.entry_id)
        self.lost.return_value.assert_called_once()
        self.listen.return_value.assert_called_once()

    async def test_presets_through_services_persist_across_reload(self):
        hass = self.hass
        await hass.config_entries.async_add(self.entry)

        async def call(domain, action, suffix, **args):
            target = next(
                e for e in hass.states.async_entity_ids(domain) if e.endswith(suffix)
            )
            await hass.services.async_call(
                domain, action, {"entity_id": target, **args}, blocking=True
            )
            await hass.async_block_till_done()

        await call("select", "select_option", "preset_slot", option="2")
        lamp = self.entry.runtime_data
        with patch.object(lamp, "async_sync_state_after_connect", return_value=True):
            await lamp.configure_connection(False, 0)
        await call(
            "light",
            "turn_on",
            "studio_key",
            brightness=102,
            color_temp_kelvin=5400,
            transition=0.05,
        )
        await call("button", "press", "save_preset")
        self.assertEqual(self.entry.data["presets"]["2"]["brightness"], 40)
        await hass.config_entries.async_reload(self.entry.entry_id)
        lamp = self.entry.runtime_data
        self.client.is_connected = True
        with patch.object(lamp, "async_sync_state_after_connect", return_value=True):
            await lamp.configure_connection(False, 0)
        await call("button", "press", "apply_preset")
        self.assertEqual((lamp.brightness, lamp.color_temp_kelvin), (40, 5400))
        self.assertTrue(lamp.is_on)
        await hass.config_entries.async_unload(self.entry.entry_id)

    async def test_german_names_and_discovery(self):
        hass = self.hass
        hass.config.language = "de"
        await hass.config_entries.async_add(self.entry)
        names = {state.name for state in hass.states.async_all()}
        for name in (
            "Status aktualisieren",
            "Identifizieren",
            "Bluetooth-Steuerung pausieren",
            "Speicherplatz",
        ):
            self.assertTrue(any(label.endswith(name) for label in names), names)
        flow = config_flow.NeewerBLEConfigFlow()
        flow.hass = hass
        with patch.object(
            config_flow, "async_discovered_service_info", return_value=[]
        ):
            result = await flow.async_step_user()
            schema = result["data_schema"]
            self.assertIn(
                "Gefundene Leuchten aktualisieren",
                next(iter(schema.schema.values())).container.values(),
            )
        await hass.config_entries.async_unload(self.entry.entry_id)

    async def test_benchmark_recommendations_use_home_assistant_language(self):
        hass = self.hass
        hass.config.language = "de"
        await hass.config_entries.async_add(self.entry)
        button = next(
            e
            for e in hass.states.async_entity_ids("button")
            if e.endswith(("bluetooth_leistungstest", "ble_benchmark"))
        )
        with patch(
            "custom_components.neewer_ble.button.persistent_notification.async_create"
        ) as create:
            await hass.services.async_call(
                "button", "press", {"entity_id": button}, blocking=True
            )
            self.assertIn("Setze die Bluetooth-Steuerung", create.call_args.args[1])
        await hass.config_entries.async_unload(self.entry.entry_id)

    async def test_unavailable_setup(self):
        self.resolve.return_value = None
        with self.assertRaises(ConfigEntryNotReady):
            await integration.async_setup_entry(self.hass, self.entry)
        self.connect.assert_not_awaited()

    async def test_discovery_and_invalid_address(self):
        flow = config_flow.NeewerBLEConfigFlow()
        flow.hass = self.hass
        with patch.object(
            config_flow, "async_discovered_service_info", return_value=[self.info]
        ) as discover:
            result = await flow.async_step_user()
            self.assertEqual(
                result["data_schema"]({"address": ADDRESS})["address"], ADDRESS
            )
            discover.assert_called_once_with(self.hass, connectable=True)
        invalid = await flow.async_step_manual({"address": "ZZ:BB:CC:DD:EE:FF"})
        self.assertEqual(invalid["errors"]["base"], "invalid_address")

    async def test_advanced_options_and_model_reload(self):
        hass = self.hass
        await hass.config_entries.async_add(self.entry)
        original = self.entry.runtime_data
        flow = await hass.config_entries.options.async_init(self.entry.entry_id)
        self.assertIn(
            "neewer-ble-homeassistant#migration",
            flow["description_placeholders"]["migration_url"],
        )
        configure = hass.config_entries.options.async_configure
        advanced = await configure(flow["flow_id"], user_input={"advanced": True})
        self.assertEqual(advanced["step_id"], "advanced")
        invalid = await configure(
            flow["flow_id"], user_input={"cct_min_kelvin": 8401, "cct_max_kelvin": 8499}
        )
        self.assertEqual(invalid["errors"]["base"], "invalid_cct_range")
        result = await configure(
            flow["flow_id"],
            user_input={"model_override": "GL1PRO", "reset_overrides": True},
        )
        self.assertEqual(result["type"], "create_entry")
        await hass.async_block_till_done()
        lamp = self.entry.runtime_data
        self.assertIsNot(lamp, original)
        self.assertFalse(lamp.supports_rgb)
        self.assertEqual(lamp.color_temp_range, (2900, 7000))
        self.assertTrue(lamp.is_cct_only)
        self.assertTrue(await hass.config_entries.async_unload(self.entry.entry_id))

    async def test_platforms_and_options(self):
        hass = self.hass
        await hass.config_entries.async_add(self.entry)
        await hass.async_block_till_done()
        self.assertEqual(self.entry.state, config_entries.ConfigEntryState.LOADED)
        self.connect.assert_not_awaited()
        self.assertEqual(self.entry.data["advertised_name"], "NEEWER-TL97C")
        self.assertEqual(self.entry.data["name"], "Studio Key")
        lamp = self.entry.runtime_data
        self.assertTrue(lamp.paused)
        self.assertEqual(lamp.model_name, "TL97C RGB")
        lights = hass.states.async_entity_ids("light")
        self.assertEqual(len(lights), 1)
        flow = await hass.config_entries.options.async_init(self.entry.entry_id)
        self.assertEqual(flow["step_id"], "init")
        with patch.object(lamp, "async_sync_state_after_connect", return_value=True):
            result = await hass.config_entries.options.async_configure(
                flow["flow_id"],
                user_input={"pause_bluetooth": False, "idle_disconnect_seconds": 30},
            )
            self.assertEqual(result["type"], "create_entry")
            await hass.async_block_till_done()
        self.assertIs(lamp, self.entry.runtime_data)
        self.assertTrue(lamp.is_connected)
        await hass.services.async_call(
            "light",
            "turn_on",
            {"entity_id": lights[0], "brightness": 255, "color_temp_kelvin": 5600},
            blocking=True,
        )
        await hass.async_block_till_done()
        self.assertEqual(hass.states.get(lights[0]).state, "on")
        self.assertEqual(hass.states.get(lights[0]).attributes["brightness"], 255)
        self.assertEqual(
            hass.states.get(lights[0]).attributes["color_temp_kelvin"], 5600
        )
        slider = next(
            x
            for x in hass.states.async_entity_ids("number")
            if "cct_color_temperature" in x
        )
        self.assertEqual(float(hass.states.get(slider).state), 5600)
        await hass.services.async_call(
            "light",
            "turn_on",
            {"entity_id": lights[0], "hs_color": [240, 70]},
            blocking=True,
        )
        self.assertEqual(hass.states.get(lights[0]).attributes["color_mode"], "hs")
        await hass.services.async_call(
            "light",
            "turn_on",
            {"entity_id": lights[0], "effect": "Party"},
            blocking=True,
        )
        self.assertEqual(hass.states.get(lights[0]).attributes["effect"], "Party")
        await hass.services.async_call(
            "number", "set_value", {"entity_id": slider, "value": 5600}, blocking=True
        )
        self.assertEqual(
            hass.states.get(lights[0]).attributes["color_mode"], "color_temp"
        )
        dump = json.dumps(
            await diagnostics.async_get_config_entry_diagnostics(hass, self.entry)
        )
        for value in (ADDRESS, "Studio Key", "NEEWER-TL97C", "last_commands"):
            self.assertNotIn(value, dump)
        pause = next(
            x for x in hass.states.async_entity_ids("switch") if "pause_bluetooth" in x
        )
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": pause}, blocking=True
        )
        await hass.async_block_till_done()
        self.assertTrue(lamp.paused)
        self.assertFalse(lamp.is_connected)
        hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, "restore_settings": True}
        )
        await hass.async_block_till_done()
        self.assertTrue(await hass.config_entries.async_reload(self.entry.entry_id))
        await hass.async_block_till_done()
        restored = self.entry.runtime_data
        self.assertEqual(restored.color_temp_kelvin, 5600)
        self.assertIsNone(restored.is_on)
        self.assertEqual(hass.states.async_entity_ids("light"), lights)
        self.assertTrue(await hass.config_entries.async_unload(self.entry.entry_id))
        self.assertFalse(restored.is_connected)
