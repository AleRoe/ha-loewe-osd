"""Check install metadata and translated action coverage."""

import ast
import json
import re
import struct
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "loewe_osd"


class MetadataTest(unittest.TestCase):
    def test_json_files_are_valid(self):
        for path in [
            ROOT / "hacs.json",
            COMPONENT / "manifest.json",
            COMPONENT / "translations" / "en.json",
            COMPONENT / "icons.json",
        ]:
            with self.subTest(path=path):
                json.loads(path.read_text(encoding="utf-8"))

    def test_hacs_and_manifest_identity(self):
        manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
        hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["domain"], "loewe_osd")
        self.assertTrue(manifest["config_flow"])
        self.assertTrue(manifest["single_config_entry"])
        self.assertEqual(manifest["categories"], ["media_entertainment.tv_streaming"])
        self.assertEqual(manifest["codeowners"], ["@AleRoe"])
        self.assertEqual(manifest["iot_class"], "local_push")
        self.assertIn("usb", manifest["dependencies"])
        self.assertEqual(manifest["requirements"], ["serialx>=1.15.1"])
        self.assertEqual(hacs["name"], manifest["name"])
        self.assertNotIn("content_in_root", hacs)
        self.assertEqual(hacs["homeassistant"], "2026.12.1")

    def test_local_brand_assets(self):
        """Provide transparent standard- and high-resolution brand artwork."""
        brand = COMPONENT / "brand"
        for filename, expected_size in {
            "icon.png": (256, 256),
            "icon@2x.png": (512, 512),
            "logo.png": (512, 163),
            "logo@2x.png": (1024, 326),
            "dark_icon.png": (256, 256),
            "dark_icon@2x.png": (512, 512),
            "dark_logo.png": (512, 163),
            "dark_logo@2x.png": (1024, 326),
        }.items():
            with self.subTest(filename=filename):
                data = (brand / filename).read_bytes()
                self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
                self.assertEqual(struct.unpack(">II", data[16:24]), expected_size)
                color_type = data[25]
                self.assertIn(color_type, {3, 6})
                if color_type == 3:
                    self.assertIn(b"tRNS", data, "indexed PNG must be transparent")

    def test_device_metadata_uses_compatible_interface_name(self):
        """Avoid presenting the tested chassis as a detected model."""
        entity_text = (COMPONENT / "entity.py").read_text(encoding="utf-8")
        self.assertIn('manufacturer="Loewe"', entity_text)
        self.assertIn('model="Control Interface"', entity_text)
        self.assertIn('name="Loewe TV"', entity_text)
        self.assertNotIn('model="SL420"', entity_text)

    def test_every_action_has_translation_and_icon(self):
        services_text = (COMPONENT / "services.yaml").read_text(encoding="utf-8")
        actions = set(re.findall(r"^([a-z][a-z0-9_]*):", services_text, re.MULTILINE))
        translations = json.loads(
            (COMPONENT / "translations" / "en.json").read_text(encoding="utf-8")
        )
        icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
        self.assertEqual(actions, set(translations["services"]))
        self.assertEqual(actions, set(icons["services"]))

        init_text = (COMPONENT / "__init__.py").read_text(encoding="utf-8")
        services_text = (COMPONENT / "services.py").read_text(encoding="utf-8")
        self.assertIn("CONFIG_SCHEMA = cv.config_entry_only_config_schema", init_text)
        self.assertIn("async_setup_services(hass)", init_text)
        self.assertIn("def async_setup_services", services_text)
        self.assertIn("@callback", services_text)
        self.assertIn("ServiceValidationError", services_text)
        self.assertNotIn("async_register", init_text)

    def test_choice_lists_use_dropdowns(self):
        """Use dropdowns for serial settings and remote-key choices."""
        config_flow_text = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
        tree = ast.parse(config_flow_text)
        selector_configs = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "SelectSelectorConfig"
        ]
        self.assertEqual(len(selector_configs), 4)
        for config in selector_configs:
            mode = next(
                keyword.value for keyword in config.keywords if keyword.arg == "mode"
            )
            self.assertIsInstance(mode, ast.Attribute)
            self.assertEqual(mode.attr, "DROPDOWN")

        self.assertIn('"label": key.name', config_flow_text)
        self.assertIn("if key.subsystem == 0", config_flow_text)
        self.assertIn('{"value": "N", "label": "None (N)"}', config_flow_text)
        self.assertIn('{"value": "E", "label": "Even (E)"}', config_flow_text)
        self.assertIn('{"value": "O", "label": "Odd (O)"}', config_flow_text)

    def test_local_serial_uses_available_connection_selector(self):
        """Offer and accept only serial connections currently known to HA."""
        config_flow_text = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
        self.assertNotIn("SerialPortSelector", config_flow_text)
        self.assertIn("schema = _serial_schema(available_devices)", config_flow_text)
        self.assertIn("await async_scan_serial_ports(self.hass)", config_flow_text)
        self.assertIn(
            "return await self.async_step_serial(user_input)", config_flow_text
        )
        self.assertIn(
            'errors={CONF_DEVICE: "serial_connection_unavailable"}',
            config_flow_text,
        )
        self.assertNotIn("async_step_esphome", config_flow_text)
        self.assertNotIn("async_step_global_cache", config_flow_text)
        self.assertNotIn("CONF_TRANSPORT", config_flow_text)
        self.assertNotIn('default="/dev/ttyAMA10"', config_flow_text)

        translations = json.loads(
            (COMPONENT / "translations" / "en.json").read_text(encoding="utf-8")
        )
        descriptions = translations["config"]["step"]["serial"]["data_description"]
        self.assertEqual(
            set(descriptions), {"device", "baudrate", "parity", "stopbits"}
        )

    def test_legacy_transports_are_removed(self):
        """Keep the integration limited to current serial inventory entries."""
        source = "\n".join(
            path.read_text(encoding="utf-8") for path in COMPONENT.glob("*.py")
        ).lower()
        self.assertNotIn("esphome", source)
        self.assertNotIn("global_cache", source)
        self.assertNotIn("tcptransport", source)

    def test_osd_menus_use_native_multi_step_options(self):
        """Configure two fixed slots with native options and entity selectors."""
        config_flow_text = (COMPONENT / "config_flow.py").read_text(encoding="utf-8")
        runtime_text = (COMPONENT / "runtime.py").read_text(encoding="utf-8")
        init_text = (COMPONENT / "__init__.py").read_text(encoding="utf-8")
        translations = json.loads(
            (COMPONENT / "translations" / "en.json").read_text(encoding="utf-8")
        )
        self.assertIn("EntitySelectorConfig(multiple=True)", config_flow_text)
        self.assertIn("class LoeweOptionsFlow(OptionsFlow)", config_flow_text)
        self.assertIn("async_get_options_flow", config_flow_text)
        self.assertIn(
            "async_invalidate_translations(self.hass, [DOMAIN])", config_flow_text
        )
        self.assertIn("self.async_show_menu(", config_flow_text)
        self.assertIn("len(entity_ids) > 10", config_flow_text)
        self.assertIn("apply_options", init_text)
        self.assertIn('notification.kind == "onEntry"', runtime_text)
        self.assertIn("self._async_open_configured_menu(entry_point_id)", runtime_text)
        self.assertIn('notification.kind == "onClose"', runtime_text)
        self.assertIn("IR_RECEIVER_DISABLE_COMMAND", runtime_text)
        self.assertIn("IR_RECEIVER_ENABLE_COMMAND", runtime_text)
        self.assertIn("menu_ir_passthrough(ir_event)", runtime_text)
        self.assertIn("er.async_get_effective_area_id", runtime_text)
        self.assertIn("entity_menu_row(", runtime_text)
        self.assertIn("async_translate_state(", runtime_text)
        self.assertIn("state.domain", runtime_text)
        self.assertIn("entity_entry.translation_key", runtime_text)
        self.assertEqual(
            set(translations["options"]["step"]["init"]["menu_options"]),
            {"menu_slot_0", "menu_slot_1"},
        )

    def test_native_notify_entity_is_available_without_a_menu(self):
        """Expose simple OSD messages through Home Assistant's notify platform."""
        const_text = (COMPONENT / "const.py").read_text(encoding="utf-8")
        notify_text = (COMPONENT / "notify.py").read_text(encoding="utf-8")
        self.assertIn('"notify"', const_text)
        self.assertIn("NotifyEntity", notify_text)
        self.assertIn("await self._runtime.show_message(message)", notify_text)

    def test_state_writing_dispatcher_handlers_are_callbacks(self):
        """Prevent dispatcher handlers from running in executor threads."""
        for filename in ("entity.py", "event.py"):
            tree = ast.parse((COMPONENT / filename).read_text(encoding="utf-8"))
            state_writers = [
                node
                for node in ast.walk(tree)
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and any(
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)
                    and call.func.attr == "async_write_ha_state"
                    for call in ast.walk(node)
                )
            ]
            for function in state_writers:
                decorators = {
                    decorator.id
                    for decorator in function.decorator_list
                    if isinstance(decorator, ast.Name)
                }
                with self.subTest(filename=filename, function=function.name):
                    self.assertIn("callback", decorators)


if __name__ == "__main__":
    unittest.main()
