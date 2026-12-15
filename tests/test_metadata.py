"""Check install metadata and translated action coverage."""

import ast
import json
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "loewe_osd"


class MetadataTest(unittest.TestCase):
    def test_json_files_are_valid(self):
        for path in [
            ROOT / "hacs.json",
            COMPONENT / "manifest.json",
            COMPONENT / "strings.json",
            COMPONENT / "translations" / "en.json",
            COMPONENT / "icons.json",
        ]:
            with self.subTest(path=path):
                json.loads(path.read_text(encoding="utf-8"))

    def test_hacs_and_manifest_identity(self):
        manifest = json.loads(
            (COMPONENT / "manifest.json").read_text(encoding="utf-8")
        )
        hacs = json.loads((ROOT / "hacs.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["domain"], "loewe_osd")
        self.assertTrue(manifest["config_flow"])
        self.assertTrue(manifest["single_config_entry"])
        self.assertEqual(manifest["iot_class"], "local_push")
        self.assertIn("usb", manifest["dependencies"])
        self.assertEqual(hacs["homeassistant"], "2026.12.1")

    def test_every_action_has_translation_and_icon(self):
        services_text = (COMPONENT / "services.yaml").read_text(encoding="utf-8")
        actions = set(re.findall(r"^([a-z][a-z0-9_]*):", services_text, re.MULTILINE))
        translations = json.loads(
            (COMPONENT / "translations" / "en.json").read_text(encoding="utf-8")
        )
        icons = json.loads(
            (COMPONENT / "icons.json").read_text(encoding="utf-8")
        )
        self.assertEqual(actions, set(translations["services"]))
        self.assertEqual(actions, set(icons["services"]))

    def test_config_error_translations_match_strings(self):
        strings = json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))
        translations = json.loads(
            (COMPONENT / "translations" / "en.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            strings["config"]["error"], translations["config"]["error"]
        )
        self.assertEqual(strings["options"], translations["options"])

    def test_choice_lists_use_dropdowns(self):
        """Use dropdowns for serial, slot, and remote-key choices."""
        config_flow_text = (COMPONENT / "config_flow.py").read_text(
            encoding="utf-8"
        )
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

    def test_local_serial_uses_available_connection_selector(self):
        """Offer and accept only serial connections currently known to HA."""
        config_flow_text = (COMPONENT / "config_flow.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("SerialPortSelector()", config_flow_text)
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
        self.assertNotIn('default="/dev/ttyAMA10"', config_flow_text)

    def test_automatic_menu_uses_native_entity_selector(self):
        """Configure the automatic menu with a native multi-entity selector."""
        config_flow_text = (COMPONENT / "config_flow.py").read_text(
            encoding="utf-8"
        )
        runtime_text = (COMPONENT / "runtime.py").read_text(encoding="utf-8")
        self.assertIn("EntitySelectorConfig(multiple=True)", config_flow_text)
        self.assertIn("len(menu_entity_ids) > 10", config_flow_text)
        self.assertIn('notification.kind == "onEntry"', runtime_text)
        self.assertIn("self._async_open_configured_menu()", runtime_text)
        self.assertIn('notification.kind == "onClose"', runtime_text)
        self.assertIn("IR_RECEIVER_DISABLE_COMMAND", runtime_text)
        self.assertIn("IR_RECEIVER_ENABLE_COMMAND", runtime_text)
        self.assertIn("menu_ir_passthrough(ir_event)", runtime_text)
        self.assertIn("er.async_get_effective_area_id", runtime_text)
        self.assertIn("entity_menu_row(", runtime_text)
        self.assertIn("async_translate_state(", runtime_text)
        self.assertIn("state.domain", runtime_text)
        self.assertIn("entity_entry.translation_key", runtime_text)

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
