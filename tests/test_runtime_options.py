"""Dependency-light tests for OSD menu option parsing."""

import unittest

from custom_components.loewe_osd.const import (
    CONF_ENTRY_POINT_DESCRIPTION,
    CONF_ENTRY_POINT_NAME,
    CONF_ENTRY_POINT_REMOTE_KEY,
    CONF_MENU_ENABLED,
    CONF_MENU_ENTITY_IDS,
    CONF_MENU_TITLE,
    CONF_MENUS,
)
from custom_components.loewe_osd.runtime import _menu_configs


def _menu(enabled: bool, name: str) -> dict[str, object]:
    """Build one stored runtime menu."""
    return {
        CONF_MENU_ENABLED: enabled,
        CONF_ENTRY_POINT_NAME: name,
        CONF_ENTRY_POINT_DESCRIPTION: "Living room",
        CONF_ENTRY_POINT_REMOTE_KEY: "",
        CONF_MENU_TITLE: name,
        CONF_MENU_ENTITY_IDS: ["light.living_room"],
    }


class RuntimeOptionsTest(unittest.TestCase):
    """Verify the fixed-slot runtime representation."""

    def test_only_enabled_slots_become_runtime_menus(self) -> None:
        menus = _menu_configs(
            {
                CONF_MENUS: {
                    "0": _menu(True, "Home Assistant"),
                    "1": _menu(False, "Disabled menu"),
                }
            }
        )

        self.assertEqual(list(menus), [0])
        self.assertEqual(menus[0].name, "Home Assistant")
        self.assertEqual(menus[0].entity_ids, ("light.living_room",))

    def test_missing_or_invalid_options_mean_no_menus(self) -> None:
        self.assertEqual(_menu_configs({}), {})
        self.assertEqual(_menu_configs({CONF_MENUS: "invalid"}), {})
        self.assertEqual(_menu_configs({CONF_MENUS: {"0": "invalid"}}), {})


if __name__ == "__main__":
    unittest.main()
