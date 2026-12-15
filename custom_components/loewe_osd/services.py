"""Action registration for Loewe OSD."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv

from .const import DOMAIN
from .protocol import ProtocolError
from .runtime import LoeweRuntime


def _runtime(hass: HomeAssistant) -> LoeweRuntime:
    """Return the loaded runtime or report why the action cannot run."""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="integration_not_loaded",
        )
    return entries[0].runtime_data


@callback
def async_setup_services(hass: HomeAssistant) -> None:
    """Register Loewe OSD actions."""

    async def handle(call: ServiceCall) -> None:
        runtime = _runtime(hass)
        try:
            match call.service:
                case "show_message":
                    await runtime.show_message(call.data["message"])
                case "clear_message":
                    await runtime.clear_message()
                case "show_menu":
                    await runtime.show_menu(call.data["title"], call.data["items"])
                case "show_entity_menu":
                    await runtime.show_entity_menu(
                        call.data["title"], call.data["entity_ids"]
                    )
                case "show_dialog":
                    await runtime.show_dialog(
                        call.data["title"],
                        call.data["message"],
                        call.data.get("ok_label", "OK"),
                    )
                case "close_menu":
                    await runtime.close_menu()
                case "set_entry_point":
                    await runtime.set_entry_point(
                        call.data["entry_id"],
                        call.data.get("name") or None,
                        call.data.get("description", ""),
                    )
        except (OSError, TimeoutError, ProtocolError, ValueError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="command_failed",
                translation_placeholders={"error": str(err)},
            ) from err

    schemas = {
        "show_message": vol.Schema(
            {vol.Required("message"): vol.All(cv.string, vol.Length(min=1))}
        ),
        "clear_message": vol.Schema({}),
        "show_menu": vol.Schema(
            {
                vol.Required("title"): cv.string,
                vol.Required("items"): vol.All(
                    [vol.All([cv.string], vol.Length(min=3, max=3))],
                    vol.Length(min=1, max=10),
                ),
            }
        ),
        "show_entity_menu": vol.Schema(
            {
                vol.Required("title", default="Home Assistant"): cv.string,
                vol.Required("entity_ids"): vol.All(
                    cv.entity_ids, vol.Length(min=1, max=10)
                ),
            }
        ),
        "show_dialog": vol.Schema(
            {
                vol.Required("title"): cv.string,
                vol.Required("message"): vol.All(cv.string, vol.Length(min=1)),
                vol.Optional("ok_label", default="OK"): cv.string,
            }
        ),
        "close_menu": vol.Schema({}),
        "set_entry_point": vol.Schema(
            {
                vol.Required("entry_id"): vol.In([0, 1]),
                vol.Optional("name"): vol.Any(None, cv.string),
                vol.Optional("description", default=""): cv.string,
            }
        ),
    }
    for action, schema in schemas.items():
        hass.services.async_register(DOMAIN, action, handle, schema=schema)
