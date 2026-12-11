"""Check install metadata and translated action coverage."""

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


if __name__ == "__main__":
    unittest.main()
